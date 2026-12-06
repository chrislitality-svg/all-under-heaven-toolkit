#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""t2_ppd.py - Total War: Attila pathfinding.ppd reader / writer / generator.

Python port (stdlib only) of CAIME's PathfindingExporter pipeline
(CAIME/Classes/Exporters/Pathfinding/**, CampaignMapToolkit), targeting the
Attila main_attila_map format (map.hex minor 0x0F).

File layout (per FileFormatDefinitions/010_hex_editor_pathfinding_ppd_template.bt
and PathfindingExporter.WriteProcessedData), all little-endian:

    PPD_HEADER            u64 magic 0x0A1A0A0D44505089, u32 version=2,
                          i32 landRegionsCount, { i32 len + ascii }*  (LAND_REGIONS_ARRAY)
    HEX_MAP_DATA          u16 width, u16 height, then width*height HEX_CELL_DATA
                          (8 B: 6 edge bytes [7-bit move-cost index | nav bit],
                          u8 tile-group low bits, u8 [hextype<<4 | tile-group high 4 bits])
    MOVEMENT_COSTS_ARRAY  i32 count, u16[count]
    TILE_GROUPS_ARRAY     u16 count, (u16 hlci, u16 region)[count]
    PASSABLE_HEX_EDGES    per land region: u16 count, (u16 q, u16 r, u8 mask)[]
    BEACHES_ARRAY         u16 connections; per: u16 enter, u16 leave,
                          u16 + (u16 q, u16 r, u8 mask)* land-to-sea,
                          u16 + (...) sea-to-land
    HLCI_CONNECTIONS      u16 count, (u16, u16)[count] (written min-first)
    BRIDGES_ARRAY         u16 count; per: u16 + (u16 q, u16 r)* side0, u16 + (...) side1
    HEURISTIC_CACHE       u32 [tileGroups * tileGroups], NO count prefix
    PASSABLE_BORDER_HEXES i32 count, (u16 q, u16 r)[count]
    CUMULATIVE_BORDER_HEXES  i32 per tile group, no prefix
    ROAD_SEGMENTS         u16 count; per: i32 dirCount + (u16 src+1, u16 dst+1)*,
                          u16 hexCount + (u16 q, u16 r, u8 mask)*
    RESTRICTION_LEVELS    u8 levelCount; per: i32 hexCount + (u16 q, u16 r, u8 mask)*
                          (omitted entirely for pre-Attila maps / absent sections)
    CRC32                 zlib CRC-32 of everything above, LE

CLI:
    python3 t2_ppd.py parse     --ppd X [--stats]
    python3 t2_ppd.py roundtrip --ppd X --out Y
    python3 t2_ppd.py generate  --map MAP.HEX --db DIR_OR_XML --out Z [--baseline W]

Generator pipeline order mirrors PathfindingExporter.ExportSequential:
    Bridges -> HLCI -> Roads -> TileGroups -> Borders -> MovementCosts ->
    RegionEdges -> Beaches -> HeuristicCache -> BordersCount -> Restrictions(v>0x0D)
Serialization order mirrors WriteProcessedData (see above).
"""

import argparse
import os
import struct
import sys
import zlib
from array import array
from collections import deque

PPD_MAGIC = 0x0A1A0A0D44505089
PPD_VERSION = 2

# HexType enum (MapHexFile.cs)
HT_LAND, HT_SEA, HT_IMPASSABLE, HT_BEACH, HT_SETTLEMENT_LAND, \
    HT_BRIDGE_CLIFF, HT_RIVER, HT_SETTLEMENT_BEACH, HT_SETTLEMENT_SEA, \
    HT_SETTLEMENT_RIVER = range(10)

# HexGridUtility.Directions_FlatTop[Q & 1, dir] as (dQ, dR)
DIRS = (
    ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)),   # even column
    ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)),     # odd column
)

INVALID_REGION_INDEX = -1
INVALID_GROUND_TYPE_INDEX = -1
INVALID_SLOT_INDEX = -1
MAIN_SLOT_INDEX = 0
MAX_RESTRICTIONS_COUNT = 16
MAX_BRIDGES = 127          # BridgeUtility.MAX_BRIDGES (7-bit encoded index+1)
MAX_HLCI_AREAS = 255       # hlci data is one byte, index 0 == impassable

TILE_GROUP_CAP = 4095      # 12-bit field
MOVE_COST_INDEX_CAP = 127  # 7-bit field


class T2Error(Exception):
    """Fatal, user-facing error (format violation, cap exceeded, bad input)."""


def pack_bits(value, width, name):
    """Bits.Pack: range-checked packing; silent truncation corrupts shared bytes."""
    max_value = (1 << width) - 1
    if value < 0 or value > max_value:
        raise T2Error(
            "%s is %d, which does not fit in the %d bit(s) the file format "
            "reserves for it (valid range 0..%d)." % (name, value, width, max_value))
    return value


def inverse_dir(direction):
    return (direction + 3) % 6


def crc32_append(data):
    """Force.Crc32 Crc32Algorithm.ComputeAndWriteToEnd == zlib CRC-32, LE."""
    return data + struct.pack('<I', zlib.crc32(data) & 0xFFFFFFFF)


# ---------------------------------------------------------------------------
# map.hex (source format)
# ---------------------------------------------------------------------------

class Hex(object):
    __slots__ = (
        'q', 'r', 'index', 'region_id', 'is_beach', 'is_passable', 'is_bridge',
        'is_river', 'is_road', 'ground_type_index', 'town_slot_index',
        'restriction_lvl', 'is_town_sprawl', 'is_sea', 'is_cliff', 'is_border',
        'is_bridge_cliff', 'road_edge_mask', 'river_edge_mask', 'region_edge_mask',
        'trade_route_mask', 'hex_type',
    )

    def __init__(self, q, r, index):
        self.q, self.r, self.index = q, r, index
        self.region_id = INVALID_REGION_INDEX
        self.is_beach = False
        self.is_passable = True
        self.is_bridge = False
        self.is_river = False
        self.is_road = False
        self.ground_type_index = INVALID_GROUND_TYPE_INDEX
        self.town_slot_index = INVALID_SLOT_INDEX
        self.restriction_lvl = 0
        self.is_town_sprawl = False
        self.is_sea = False
        self.is_cliff = False
        self.is_border = False
        self.is_bridge_cliff = False
        self.road_edge_mask = 0
        self.river_edge_mask = 0
        self.region_edge_mask = 0
        self.trade_route_mask = 0
        self.hex_type = HT_LAND

    # derived properties (Hex.cs)
    @property
    def is_land(self):
        return not self.is_sea

    @property
    def is_impassable(self):
        return not self.is_passable

    @property
    def is_coast(self):
        return self.is_cliff or self.is_beach

    @property
    def is_passable_land(self):
        return self.is_passable and self.is_land

    @property
    def is_passable_sea(self):
        return self.is_passable and self.is_sea

    def update_hex_type(self):
        if self.is_impassable:
            self.hex_type = HT_IMPASSABLE
        elif self.is_bridge_cliff:
            self.hex_type = HT_BRIDGE_CLIFF
        elif self.is_river:
            self.hex_type = HT_RIVER
        elif self.is_cliff:
            self.hex_type = HT_IMPASSABLE
        elif self.is_beach:
            self.hex_type = HT_BEACH
        elif self.is_sea:
            self.hex_type = HT_SEA
        else:
            self.hex_type = HT_LAND


class MapHexFile(object):
    """Reader for CAIME map.hex (all header variants; 16-byte records for >=0x0F)."""

    def __init__(self, path):
        self.path = path
        data = open(path, 'rb').read()
        pos = 0

        def i32():
            nonlocal pos
            v = struct.unpack_from('<i', data, pos)[0]
            pos += 4
            return v

        def u32():
            nonlocal pos
            v = struct.unpack_from('<I', data, pos)[0]
            pos += 4
            return v

        def rstring():  # raw byte string (MapHexFile keeps decoded ascii; we keep bytes)
            nonlocal pos
            n = i32()
            v = data[pos:pos + n]
            pos += n
            return v

        def rsarray():
            return [rstring() for _ in range(i32())]

        def rsarray_text():
            # ground-type / climate names are DB keys: keep them as str
            return [s.decode('ascii') for s in rsarray()]

        self.major = i32()
        self.minor = i32()
        if self.minor >= 0x12:
            pos += 8  # timestamp
        self.game = rstring()
        self.campaign = rstring()

        if self.game == b'phar' and self.minor == 0x14:
            raise T2Error('Pharaoh Dynasties combined-region layout is not supported')
        if self.minor not in (0x0D, 0x0F, 0x12, 0x13, 0x14):
            raise T2Error('Unsupported map.hex minor version: 0x%X' % self.minor)

        self.land_regions = rsarray()          # bytes: written verbatim into the ppd header
        self.sea_regions = rsarray()
        self.land_ground_types = rsarray_text()  # str: used as DB lookup keys
        self.sea_ground_types = rsarray_text()
        self.climates = rsarray_text()
        self.attritions = rsarray_text()
        self.areas_of_interest = rsarray() if self.minor in (0x13, 0x14) else []
        if self.minor in (0x12, 0x14):
            for _ in range(i32()):
                rstring()
                u32()
        for _ in range(2):  # land / sea colour tables
            n = i32()
            pos += 4 * n

        self.width = u32()
        self.height = u32()
        self.capacity = self.width * self.height
        self.hexes = [None] * self.capacity

        if self.minor == 0x0D:
            self._read_hex_data8(data, pos)
        else:
            self._read_hex_data16(data, pos)

        self._nbr = None
        self.update_bridge_cliffs()  # MapHexFile.Load does this

    # -- record decoding ----------------------------------------------------
    def _read_hex_data16(self, data, pos):
        width = self.width
        for idx in range(self.capacity):
            b = data[pos:pos + 16]
            pos += 16
            hex_ = Hex(idx % width, idx // width, idx)
            hex_.is_sea = (b[0] & 3) == 1
            hex_.is_beach = (b[0] & 3) == 2
            hex_.is_cliff = (b[0] & 3) == 3
            hex_.region_id = ((b[1] << 5) | (b[0] >> 3)) - 1
            hex_.is_passable = (b[2] & 0x08) == 0
            hex_.town_slot_index = (b[2] >> 4) - 1
            hex_.is_town_sprawl = (b[3] & 0x01) == 1
            hex_.is_bridge = (b[3] & 0x80) != 0
            hex_.road_edge_mask = (b[3] & 0x7E) >> 1
            hex_.is_road = hex_.road_edge_mask > 0
            hex_.river_edge_mask = b[4] & 0x3F
            hex_.is_river = hex_.river_edge_mask > 0
            hex_.trade_route_mask = ((b[5] & 0x0F) << 2) | ((b[4] & 0xC0) >> 6)
            hex_.ground_type_index = (((b[6] & 0x07) << 4) | (b[5] >> 4)) - 1
            hex_.restriction_lvl = b[8] & 0x07
            hex_.region_edge_mask = b[15] >> 2
            hex_.is_border = hex_.region_edge_mask > 0
            self.hexes[idx] = hex_

    def _read_hex_data8(self, data, pos):
        width = self.width
        for idx in range(self.capacity):
            b = data[pos:pos + 8]
            pos += 8
            hex_ = Hex(idx % width, idx // width, idx)
            hex_.is_sea = (b[0] & 3) == 1
            hex_.is_beach = (b[0] & 3) == 2
            hex_.is_cliff = (b[0] & 3) == 3
            hex_.region_id = ((b[1] << 5) | (b[0] >> 3)) - 1
            hex_.is_passable = (b[2] & 0x08) == 0
            hex_.town_slot_index = (b[2] >> 4) - 1
            hex_.is_town_sprawl = (b[3] & 0x01) == 1
            hex_.is_bridge = (b[3] & 0x80) != 0
            hex_.road_edge_mask = (b[3] & 0x7E) >> 1
            hex_.is_road = hex_.road_edge_mask > 0
            hex_.river_edge_mask = b[4] & 0x3F
            hex_.is_river = hex_.river_edge_mask > 0
            hex_.trade_route_mask = ((b[5] & 0x0F) << 2) | ((b[4] & 0xC0) >> 6)
            hex_.ground_type_index = (((b[6] & 0x07) << 4) | (b[5] >> 4)) - 1
            self.hexes[idx] = hex_

    # -- derived state (MapHexFile region) -----------------------------------
    def is_sea_ground_type(self, ground_type_index):
        if ground_type_index == INVALID_GROUND_TYPE_INDEX:
            return False
        return ground_type_index >= len(self.land_ground_types)

    def update_land_sea(self):
        land_count = len(self.land_ground_types)
        for hex_ in self.hexes:
            if hex_.region_id == INVALID_REGION_INDEX:
                continue
            hex_.is_sea = (hex_.ground_type_index != INVALID_GROUND_TYPE_INDEX
                           and hex_.ground_type_index >= land_count)

    def update_cliffs(self):
        nbr = self.nbr_table()
        for idx, hex_ in enumerate(self.hexes):
            hex_.is_cliff = False
            if hex_.is_beach:
                continue
            base = idx * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1:
                    continue
                if hex_.is_land and self.hexes[n].is_sea:
                    hex_.is_cliff = True
                    break

    def update_bridge_cliffs(self):
        nbr = self.nbr_table()
        for idx, hex_ in enumerate(self.hexes):
            hex_.is_bridge_cliff = False
            if hex_.is_sea:
                continue  # only land hexes can be bridge cliffs
            base = idx * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1:
                    continue
                neighbour = self.hexes[n]
                if neighbour.is_sea and neighbour.is_bridge:
                    hex_.is_bridge_cliff = True
                    break

    def update_hex_types(self):
        self.update_land_sea()
        self.update_cliffs()
        self.update_bridge_cliffs()
        for hex_ in self.hexes:
            hex_.update_hex_type()

    # -- neighbour table ------------------------------------------------------
    def nbr_table(self):
        """Flat neighbour index table: [hex * 6 + dir] -> index or -1 (off-grid)."""
        if self._nbr is None:
            width, height = self.width, self.height
            table = array('i', bytes(4 * self.capacity * 6))
            even, odd = DIRS[0], DIRS[1]
            for idx in range(self.capacity):
                q = idx % width
                base = idx * 6
                r = idx // width
                dirs = even if (q & 1) == 0 else odd
                for d in range(6):
                    dq, dr = dirs[d]
                    nq, nr = q + dq, r + dr
                    table[base + d] = nr * width + nq if 0 <= nq < width and 0 <= nr < height else -1
            self._nbr = table
        return self._nbr

    def nbr_index(self, hex_index, direction):
        return self._nbr[hex_index * 6 + direction] if self._nbr is not None else \
            self.nbr_table()[hex_index * 6 + direction]


# ---------------------------------------------------------------------------
# database (campaign_ground_types.xml / campaign_map_roads.xml)
# ---------------------------------------------------------------------------

class Database(object):
    def __init__(self, ground_types, cost_by_key, max_road_move_cost, road_costs):
        # CachedGroundTypes: land rows first (document order), then sea rows.
        self.cached_ground_types = ground_types  # list of (key, move_cost, is_sea)
        self.cost_by_key = cost_by_key            # first occurrence wins
        self.max_road_move_cost = max_road_move_cost
        self.road_costs = road_costs

    def lookup_cost(self, ground_type_name):
        try:
            return self.cost_by_key[ground_type_name]
        except KeyError:
            raise T2Error(
                "Ground type '%s' has no row in campaign_ground_types, so its "
                "movement cost is unknown." % ground_type_name)


def load_database(db_path, campaign_name=None):
    """Loads campaign_ground_types.xml (+ optional campaign_map_roads.xml).

    `db_path` may be the ground-types XML itself or a directory containing it.
    Roads, when the table is present, are filtered by campaign name (mirrors
    DatabaseViewModel.CacheRoadCosts / the test harness RoadsDb.Load). Without
    the table CachedRoads is empty and the best-case road cost falls back to 50
    (BestCaseCostTable.MoveCostWithoutRoadTable).
    """
    import xml.etree.ElementTree as ET

    db_path = os.path.abspath(db_path)
    if os.path.isdir(db_path):
        gt_path = os.path.join(db_path, 'campaign_ground_types.xml')
        roads_path = os.path.join(db_path, 'campaign_map_roads.xml')
    else:
        gt_path = db_path
        roads_path = os.path.join(os.path.dirname(db_path), 'campaign_map_roads.xml')
    if not os.path.isfile(gt_path):
        raise T2Error('campaign_ground_types.xml not found at %s' % gt_path)

    root = ET.parse(gt_path).getroot()
    land, sea = [], []
    for record in root.findall('campaign_ground_types'):
        key = record.findtext('type')
        cost = int(record.findtext('movement_cost'))
        is_sea = record.findtext('is_sea') == '1'
        (sea if is_sea else land).append((key, cost, is_sea))
    ground_types = land + sea
    cost_by_key = {}
    for key, cost, _ in ground_types:  # first occurrence wins
        if key is not None and key not in cost_by_key:
            cost_by_key[key] = cost

    road_costs = []
    if os.path.isfile(roads_path):
        rroot = ET.parse(roads_path).getroot()
        for record in rroot.findall('campaign_map_roads'):
            if campaign_name is not None and record.findtext('campaign') != campaign_name:
                continue
            road_costs.append(int(record.findtext('movement_cost')))
    # HeuristicCacheGenerator reads CachedRoads.Last().MoveCost; empty -> 50.
    max_road = road_costs[-1] if road_costs else 50
    return Database(ground_types, cost_by_key, max_road, road_costs)


# ---------------------------------------------------------------------------
# Bridges (BridgesGenerator.cs)
# ---------------------------------------------------------------------------

class BridgesData(object):
    def __init__(self, edges, data):
        self.bridge_edges = edges   # list of (part0_indices, part1_indices)
        self.data = data            # bytearray, per-hex encoded bridge info


def encode_bridge_info(bridge_index, side_index):
    return (pack_bits(side_index, 1, 'Bridge side index') << 7) | \
        pack_bits(bridge_index + 1, 7, 'Bridge index')


def decode_bridge_info(encoded):
    return (encoded & 127) - 1, encoded >> 7


def generate_bridges(map_hex):
    """Locate bridges (BFS over IsBridge), split their coastal hexes into two
    sides via a deterministic land flood order, and encode per-hex bridge info."""
    hexes = map_hex.hexes
    width, height, capacity = map_hex.width, map_hex.height, map_hex.capacity
    nbr = map_hex.nbr_table()

    # Step 1: locate all bridges (contiguous IsBridge components, scan order).
    visited = bytearray(capacity)
    bridges = []
    for start in range(capacity):
        if visited[start]:
            continue
        if not hexes[start].is_bridge:
            continue
        bridge = []
        queue = deque((start,))
        visited[start] = 1
        while queue:
            idx = queue.popleft()
            bridge.append(idx)
            base = idx * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1 or visited[n]:
                    continue
                visited[n] = 1
                if hexes[n].is_bridge:
                    queue.append(n)
        bridges.append(bridge)

    # Step 2: land flood order (bridges crossed, coastal far-side hexes flooded).
    flood_order = [0x7FFFFFFF] * capacity
    flooded = bytearray(capacity)
    bridge_walked = bytearray(capacity)
    counter = 0
    for seed in range(capacity):
        if flooded[seed]:
            continue
        seed_hex = hexes[seed]
        if not (seed_hex.is_passable_land or seed_hex.is_bridge_cliff):
            continue
        flooded[seed] = 1
        flood_order[seed] = counter
        counter += 1
        frontier = deque((seed,))
        while frontier:
            hex_ = hexes[frontier.popleft()]
            base = hex_.index * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1:
                    continue
                neighbour = hexes[n]
                if neighbour.is_passable_land or neighbour.is_bridge_cliff:
                    if flooded[n]:
                        continue
                    flooded[n] = 1
                    flood_order[n] = counter
                    counter += 1
                    frontier.append(n)
                elif neighbour.is_bridge and not bridge_walked[n]:
                    # Cross the whole bridge; flood coast hexes on the far side.
                    bridge_queue = deque((n,))
                    bridge_walked[n] = 1
                    while bridge_queue:
                        bhex = hexes[bridge_queue.popleft()]
                        bbase = bhex.index * 6
                        for bd in range(6):
                            bn = nbr[bbase + bd]
                            if bn == -1:
                                continue
                            bnbr = hexes[bn]
                            if bnbr.is_bridge:
                                if not bridge_walked[bn]:
                                    bridge_walked[bn] = 1
                                    bridge_queue.append(bn)
                            elif (bnbr.is_coast or bnbr.is_bridge_cliff) and not flooded[bn]:
                                flooded[bn] = 1
                                flood_order[bn] = counter
                                counter += 1
                                frontier.append(bn)

    # Step 3: per bridge, find seed coastal hex, walk the coast, split in two.
    def find_seed_edge(bridge_indices):
        best, best_order = -1, 0x7FFFFFFF
        for idx in bridge_indices:
            base = idx * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1:
                    continue
                if hexes[n].is_coast and flood_order[n] < best_order:
                    best_order = flood_order[n]
                    best = n
        return best

    def build_beach_walk(seed_edge):
        # Anchor at the seed's first bridge neighbour (direction order 0..5).
        land_bridge = []
        in_land_bridge = set()
        base = seed_edge * 6
        for d in range(6):
            n = nbr[base + d]
            if n != -1 and hexes[n].is_bridge:
                land_bridge.append(n)
                in_land_bridge.add(n)
                break
        beach = [seed_edge]
        in_beach = {seed_edge}
        i = 0
        while i < len(land_bridge):
            bbase = land_bridge[i] * 6
            i += 1
            for d in range(6):
                n = nbr[bbase + d]
                if n == -1:
                    continue
                neighbour = hexes[n]
                if neighbour.is_bridge:
                    if n not in in_land_bridge:
                        in_land_bridge.add(n)
                        land_bridge.append(n)
                elif neighbour.is_coast:
                    if n not in in_beach:
                        in_beach.add(n)
                        beach.append(n)
        return beach

    def grow_edge(edge, pool):
        """Absorb the highest-positioned adjacent pool hex until none remain."""
        if not pool:
            return
        position_in_pool = {hex_index: pos for pos, hex_index in enumerate(pool)}
        absorbed = [False] * len(pool)
        candidates = []  # max-heap via negated positions (unique keys)

        import heapq

        def add_candidates(hex_index):
            base = hex_index * 6
            for d in range(6):
                n = nbr[base + d]
                pos = position_in_pool.get(n)
                if pos is not None and not absorbed[pos]:
                    heapq.heappush(candidates, -pos)

        for hex_index in edge:
            add_candidates(hex_index)
        while candidates:
            pos = -heapq.heappop(candidates)
            absorbed[pos] = True
            edge.append(pool[pos])
            add_candidates(pool[pos])
        remaining = [pool[p] for p in range(len(pool)) if not absorbed[p]]
        pool[:] = remaining

    def split_edges(beach):
        if not beach:
            return ([], [])
        to_classify = beach[:-1]
        first = [beach[-1]]
        grow_edge(first, to_classify)
        second = []
        if to_classify:
            second.append(to_classify[-1])
            del to_classify[-1]
            grow_edge(second, to_classify)
        return first, second

    bridge_edges = []
    for bridge_indices in bridges:
        seed_edge = find_seed_edge(bridge_indices)
        if seed_edge == -1:
            bridge_edges.append(([], []))
            continue
        first, second = split_edges(build_beach_walk(seed_edge))
        bridge_edges.append((first, second))

    if len(bridge_edges) > MAX_BRIDGES:
        raise T2Error(
            'The map has %d bridges, but the pathfinding format can address at '
            'most %d. Remove the excess bridges before exporting.'
            % (len(bridge_edges), MAX_BRIDGES))

    data = bytearray(capacity)
    for bridge_index, (part0, part1) in enumerate(bridge_edges):
        for side_index, part in ((0, part0), (1, part1)):
            for hex_index in part:
                data[hex_index] = encode_bridge_info(bridge_index, side_index)

    return BridgesData(bridge_edges, data)


def bridge_edge_on_another_side(map_hex, bridges_data, hex_index):
    """BridgeUtility.GetBridgeEdgeOnAnotherSide: first hex of the other side."""
    bridge_index, side_index = decode_bridge_info(bridges_data.data[hex_index])
    if bridge_index < 0 or bridge_index >= len(bridges_data.bridge_edges):
        raise T2Error(
            'Hex %d is flagged as a bridge cliff but is not part of any '
            'generated bridge edge.' % hex_index)
    other = (side_index + 1) % 2
    return bridges_data.bridge_edges[bridge_index][other][0]


# ---------------------------------------------------------------------------
# HLCI areas (HLCIGenerator.cs)
# ---------------------------------------------------------------------------

F_PASSABLE_SEA, F_PASSABLE_LAND, F_BRIDGE_CLIFF, F_SEA, F_PASSABLE, F_COAST = \
    1, 2, 4, 8, 16, 32


class HLCIResult(object):
    def __init__(self, areas, areas_count, pairs):
        self.areas = areas          # bytearray per hex, 0 == impassable
        self.areas_count = areas_count
        self.pairs = pairs          # list of (enter, leave) in discovery order


def generate_hlci(map_hex, bridges_data):
    """BFS flood-fill of passable contiguous land / sea areas (bridges connect
    land), then the unique land/sea coastline pairs."""
    hexes = map_hex.hexes
    capacity = map_hex.capacity
    nbr = map_hex.nbr_table()

    hlci = bytearray(capacity)
    visited = bytearray(capacity)
    flags = bytearray(capacity)
    for idx, hex_ in enumerate(hexes):
        f = 0
        if hex_.is_passable_sea:
            f |= F_PASSABLE_SEA
        if hex_.is_passable_land:
            f |= F_PASSABLE_LAND
        if hex_.is_bridge_cliff:
            f |= F_BRIDGE_CLIFF
        if hex_.is_sea:
            f |= F_SEA
        if hex_.is_passable:
            f |= F_PASSABLE
        if hex_.is_coast:
            f |= F_COAST
        flags[idx] = f

    def is_contiguous(hex_index, nbr_index):
        hf, nf = flags[hex_index], flags[nbr_index]
        both_sea = (hf & F_PASSABLE_SEA) and (nf & F_PASSABLE_SEA)
        both_land = ((hf & F_PASSABLE_LAND) or (hf & F_BRIDGE_CLIFF)) and \
                    ((nf & F_PASSABLE_LAND) or (nf & F_BRIDGE_CLIFF))
        return both_sea or both_land

    # 11-23 (天下大同 1.0, crash C / stack overflow): label EVERY contiguous area first, then give the 255 ids to the areas that matter.
    # The old loop numbered areas in scan order and stopped at 255: on the 2040 x 880 map that left the whole western sea (120,778
    # cells: North Sea, Atlantic, Mediterranean), Japan, the Caspian, Taiwan ... at 0 ("impassable") while 1,200 enclosed specks of
    # 1-21 cells got ids. The AI then plans moves the high level cannot follow (endless join-garrison re-planning). Now: areas holding
    # a town slot and all water areas first, then by size; ids are still handed out in scan order among the kept areas. Opt-in: XIYU_HLCI_RANK=1 (the map pipeline belongs to the map-fix session; default output is unchanged).
    label = [0] * capacity
    comp_size, comp_first, comp_slot = [0], [0], [False]
    cursor = 0
    while cursor < capacity:
        if not (flags[cursor] & F_PASSABLE) or label[cursor]:
            cursor += 1
            continue
        k = len(comp_size)
        comp_size.append(0); comp_first.append(cursor); comp_slot.append(False)
        label[cursor] = k
        frontier = deque((cursor,))
        while frontier:
            idx = frontier.popleft()
            comp_size[k] += 1
            if hexes[idx].town_slot_index != INVALID_SLOT_INDEX or (flags[idx] & F_PASSABLE_SEA):
                comp_slot[k] = True      # town slots, and every water area (29 on our map: port anchors can sit in small lakes)
            base = idx * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1 or label[n]:
                    continue
                if is_contiguous(idx, n):
                    frontier.append(n)
                    label[n] = k
            if flags[idx] & F_BRIDGE_CLIFF:
                con = bridge_edge_on_another_side(map_hex, bridges_data, idx)
                if not label[con]:
                    frontier.append(con)
                    label[con] = k
        cursor += 1
    ncomp = len(comp_size) - 1
    if os.environ.get('XIYU_HLCI_RANK') != '1':
        keep = list(range(1, min(ncomp, MAX_HLCI_AREAS) + 1))
    else:
        keep = sorted(range(1, ncomp + 1), key=lambda k: (not comp_slot[k], -comp_size[k], comp_first[k]))[:MAX_HLCI_AREAS]
    keep.sort(key=lambda k: comp_first[k])
    new_id = [0] * (ncomp + 1)
    for j, k in enumerate(keep):
        new_id[k] = j + 1
    total_areas = len(keep)
    for idx in range(capacity):
        k = label[idx]
        if k:
            hlci[idx] = new_id[k]
    dropped = [k for k in range(1, ncomp + 1) if not new_id[k]]
    if dropped:
        big = max(comp_size[k] for k in dropped)
        slots = [k for k in dropped if comp_slot[k]]
        sys.stderr.write('HLCIGenerator: %d contiguous areas, %d numbered, %d left at 0 (%d cells, largest %d, %d with a town slot)\n'
                         % (ncomp, total_areas, len(dropped), sum(comp_size[k] for k in dropped), big, len(slots)))
        if os.environ.get('XIYU_HLCI_RANK') == '1' and (slots or big > int(os.environ.get('XIYU_HLCI_MAX_DROPPED', '64'))):
            raise T2Error('HLCI: %d areas cannot all get one of the %d ids: an area of %d cells or one with a town slot would be left '
                          'impassable; merge or remove map fragments' % (ncomp, MAX_HLCI_AREAS, big))

    # Unique land/sea coastline pairs (canonicalised for dedup only).
    pairs = []
    seen = set()
    for idx in range(capacity):
        own = hlci[idx]
        if own == 0 or not (flags[idx] & F_COAST):
            continue
        hex_is_sea = bool(flags[idx] & F_SEA)
        base = idx * 6
        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            other = hlci[n]
            if other == 0 or other == own:
                continue
            if hex_is_sea != bool(flags[n] & F_SEA):
                key = (own, other) if own < other else (other, own)
                if key not in seen:
                    seen.add(key)
                    pairs.append((own, other))  # stored in discovery orientation
    return HLCIResult(hlci, total_areas, pairs)


# ---------------------------------------------------------------------------
# Roads (Roads/*)
# ---------------------------------------------------------------------------

def trace_town_routes(map_hex):
    """TownRouteTracer: walk the painted road network out of every town,
    branching at junctions; register settlement-to-settlement routes."""
    hexes = map_hex.hexes
    width, height = map_hex.width, map_hex.height
    nbr = map_hex.nbr_table()

    registered = []          # (src, dst, [half_edge ids])
    chain = []               # [departure_hex, direction, entered_hex, entered_sprawl, unexplored]
    half_edges_per_hex = [0] * len(hexes)
    origin_region = INVALID_REGION_INDEX

    def register(one_region, other_region):
        src, dst = (one_region, other_region) if one_region <= other_region else (other_region, one_region)
        if src == dst and not chain_runs_entirely_through_sprawl():
            return
        registered.append((src, dst, [step[0] * 6 + step[1] for step in chain]))

    def chain_runs_entirely_through_sprawl():
        return all(hexes[step[0]].is_town_sprawl for step in chain)

    def enter(departure_index, direction, departure_sprawl):
        nonlocal origin_region
        entered_index = nbr[departure_index * 6 + direction]
        if entered_index < 0:
            raise T2Error(
                'Road edge mask of hex %d points off-grid in direction %d.'
                % (departure_index, direction))
        entered = hexes[entered_index]
        entered_sprawl = entered.region_id if entered.is_town_sprawl else INVALID_REGION_INDEX
        chain.append([departure_index, direction, entered_index, entered_sprawl, 0])
        half_edges_per_hex[departure_index] += 1

        # A walk that wandered into a foreign sprawl may not leave that sprawl.
        if (departure_sprawl != INVALID_REGION_INDEX
                and departure_sprawl != origin_region
                and entered_sprawl != departure_sprawl):
            return
        if entered.town_slot_index == MAIN_SLOT_INDEX:
            register(origin_region, entered.region_id)
            return
        onward = entered.road_edge_mask & ~(1 << inverse_dir(direction)) & 0xFF
        if onward == 0:
            if origin_region != INVALID_REGION_INDEX:
                register(origin_region, origin_region)
            return
        if half_edges_per_hex[entered_index] > 0:
            return
        chain[-1][4] = onward

    def walk_out_of_town(town_index, direction, origin):
        nonlocal origin_region
        origin_region = origin
        enter(town_index, direction, origin)
        while chain:
            step = chain[-1]
            if step[4] == 0:
                half_edges_per_hex[step[0]] -= 1
                chain.pop()
                continue
            branch = 0
            dirs = step[4]
            while (dirs & 1) == 0:
                dirs >>= 1
                branch += 1
            step[4] &= ~(1 << branch)
            enter(step[2], branch, step[3])

    for index, town in enumerate(hexes):
        if not town.is_road or town.town_slot_index != MAIN_SLOT_INDEX:
            continue
        for direction in range(6):
            if town.road_edge_mask & (1 << direction):
                walk_out_of_town(index, direction, town.region_id)

    # Required order: ascending region pair, most-recently-registered first.
    order = sorted(range(len(registered)),
                   key=lambda i: (registered[i][0], registered[i][1], -i))
    return [registered[i] for i in order]


class RegionPairSets(object):
    """Distinct sets of region-pair ordinals, appended on first use (position 0 = empty)."""

    def __init__(self):
        self._sets = [()]
        self._positions = {(): 0}
        self._unions = {}

    @property
    def count(self):
        return len(self._sets)

    def pairs_in(self, pair_set):
        return self._sets[pair_set]

    def union(self, pair_set, pair):
        request = (pair_set << 32) | pair
        cached = self._unions.get(request)
        if cached is not None:
            return cached
        current = self._sets[pair_set]
        # binary search for the insertion slot
        lo, hi = 0, len(current)
        while lo < hi:
            mid = (lo + hi) // 2
            if current[mid] < pair:
                lo = mid + 1
            else:
                hi = mid
        if lo < len(current) and current[lo] == pair:
            result = pair_set
        else:
            grown = current[:lo] + (pair,) + current[lo:]
            result = self._positions.get(grown)
            if result is None:
                result = len(self._sets)
                self._sets.append(grown)
                self._positions[grown] = result
        self._unions[request] = result
        return result


def generate_roads(map_hex):
    """RoadsGenerator: trace routes, label half-edges with their region-pair
    sets, and emit one segment per set the network actually uses."""
    hexes = map_hex.hexes
    nbr = map_hex.nbr_table()
    routes = trace_town_routes(map_hex)

    distinct = sorted({(src, dst) for src, dst, _ in routes})
    ordinals = {pair: i for i, pair in enumerate(distinct)}
    pair_sets = RegionPairSets()
    half_edge_count = len(hexes) * 6
    label_of_half_edge = [0] * half_edge_count
    for src, dst, half_edges in routes:
        pair_ordinal = ordinals[(src, dst)]
        for half_edge in half_edges:
            label_of_half_edge[half_edge] = pair_sets.union(label_of_half_edge[half_edge], pair_ordinal)

    # One Road per pair set; hexes in ascending-half-edge first-reach order.
    roads = [None] * pair_sets.count
    position_of_hex = {}
    half_edge = 0
    for hex_index, hex_ in enumerate(hexes):
        for direction in range(6):
            label = label_of_half_edge[half_edge]
            half_edge += 1
            if label == 0:
                continue
            road = roads[label]
            if road is None:
                road = roads[label] = ([], {})  # (list of (hex_index, mask), pos map)
            hexes_list, pos_map = road
            pos = pos_map.get(hex_index)
            if pos is None:
                pos_map[hex_index] = len(hexes_list)
                hexes_list.append([hex_index, 1 << direction])
            else:
                hexes_list[pos][1] |= 1 << direction
            n = nbr[hex_index * 6 + direction]
            bit = 1 << inverse_dir(direction)
            pos = pos_map.get(n)
            if pos is None:
                pos_map[n] = len(hexes_list)
                hexes_list.append([n, bit])
            else:
                hexes_list[pos][1] |= bit

    segments = []
    for pair_set in range(1, pair_sets.count):
        if roads[pair_set] is None:
            continue
        pairs = [distinct[ordinal] for ordinal in pair_sets.pairs_in(pair_set)]
        segments.append((pairs, roads[pair_set][0]))
    return segments


# ---------------------------------------------------------------------------
# Tile groups (TileGroupsGenerator.cs)
# ---------------------------------------------------------------------------

def generate_tile_groups(map_hex, edges, hlci_areas):
    """First-seen (hlci, region+1) table in scan order; 12-bit index packed into
    bytes 6 (low 8) and 7 (high 4, below the HexType nibble)."""
    hexes = map_hex.hexes
    pair_to_index = {}
    tile_groups = []
    indices = [0] * map_hex.capacity

    for idx, hex_ in enumerate(hexes):
        edges[idx * 8 + 7] = hex_.hex_type << 4
        key = (hlci_areas[idx], hex_.region_id + 1)
        index = pair_to_index.get(key)
        if index is None:
            index = len(tile_groups)
            tile_groups.append(key)
            pair_to_index[key] = index
        indices[idx] = index

    for idx in range(map_hex.capacity):
        index = pack_bits(indices[idx], 12, 'Tile group index')
        edges[idx * 8 + 6] = index & 0xFF
        edges[idx * 8 + 7] |= index >> 8
    return tile_groups, indices


def extract_tile_group_indices(edges):
    capacity = len(edges) // 8
    return [((edges[i * 8 + 7] & 0x0F) << 8) | edges[i * 8 + 6] for i in range(capacity)]


def extract_tile_group_index(hex_index, edges):
    return ((edges[hex_index * 8 + 7] & 0x0F) << 8) | edges[hex_index * 8 + 6]


# ---------------------------------------------------------------------------
# Borders (BordersGenerator.cs)
# ---------------------------------------------------------------------------

class BordersResult(object):
    def __init__(self, land_borders, border_hex_indices):
        self.land_borders = land_borders        # per land region: [nbr hex indices]
        self.border_hex_indices = border_hex_indices  # all-borders, sorted by tile group


def generate_borders(map_hex, tile_group_indices):
    """Land-region border lists (foreign passable-land neighbours of border
    hexes) plus the all-borders passable hex list ordered by tile group."""
    hexes = map_hex.hexes
    capacity = map_hex.capacity
    nbr = map_hex.nbr_table()
    flags = bytearray(capacity)
    F_BORDER, F_PLAND, F_COAST, F_PASS, F_CLIFF = 1, 2, 4, 8, 16
    for idx, hex_ in enumerate(hexes):
        f = 0
        if hex_.is_border:
            f |= F_BORDER
        if hex_.is_passable_land:
            f |= F_PLAND
        if hex_.is_coast:
            f |= F_COAST
        if hex_.is_passable:
            f |= F_PASS
        if hex_.is_cliff:
            f |= F_CLIFF
        flags[idx] = f

    def is_passable_land_border(idx):
        f = flags[idx]
        return (f & F_BORDER) and (f & F_PLAND) and not (f & F_COAST)

    def has_passable_neighbours(idx):
        f = flags[idx]
        if f & F_COAST:
            return False
        if f & F_PASS:
            return True
        base = idx * 6
        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            nf = flags[n]
            if not (nf & F_COAST) and (nf & F_PLAND):
                return True
        return False

    land_count = len(map_hex.land_regions)
    borders = [[] for _ in range(land_count)]
    seen = [set() for _ in range(land_count)]
    for idx in range(capacity):
        if not is_passable_land_border(idx):
            continue
        hex_region = hexes[idx].region_id
        if not 0 <= hex_region < land_count:
            continue
        base = idx * 6
        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            if not is_passable_land_border(n) and not has_passable_neighbours(n):
                continue
            if hex_region == hexes[n].region_id:
                continue
            if n in seen[hex_region]:
                continue
            seen[hex_region].add(n)
            borders[hex_region].append(n)

    border_hex_indices = []
    for idx in range(capacity):
        f = flags[idx]
        if not (f & F_PASS) or (f & F_CLIFF):
            continue
        own_group = tile_group_indices[idx]
        base = idx * 6
        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            nf = flags[n]
            if not (nf & F_PASS) or (nf & F_CLIFF):
                continue
            if tile_group_indices[n] == own_group:
                continue
            border_hex_indices.append(idx)
            break
    # OrderBy(tile group) is stable in LINQ; sorted() is stable in Python.
    border_hex_indices.sort(key=lambda idx: tile_group_indices[idx])
    return BordersResult(borders, border_hex_indices)


# ---------------------------------------------------------------------------
# Movement costs (MovementCostsGenerator.cs)
# ---------------------------------------------------------------------------

class MovementCostsResult(object):
    def __init__(self, move_costs):
        self.move_costs = move_costs  # u16 pool, [0]=true zero, [1]=beach-land, [2]=beach-sea


TRUE_ZERO_COST_INDEX = 0
BEACH_TO_LAND_COST_INDEX = 0
BEACH_TO_SEA_COST_INDEX = 0
LAND_TO_BEACH_COST_INDEX = 1
SEA_TO_BEACH_COST_INDEX = 2


def generate_movement_costs(map_hex, db, edges):
    """Per-hex 6-direction edge bytes: (navigable << 7) | move-cost index.
    Pool starts [0, 0, 0]; new costs appended in first-seen scan order (dedup);
    cost indices are capped at 7 bits (<=127 pool entries)."""
    hexes = map_hex.hexes
    capacity = map_hex.capacity
    nbr = map_hex.nbr_table()

    # costs[]: land ground types, sea ground types, river appended last.
    costs = [0] * (len(map_hex.land_ground_types) + len(map_hex.sea_ground_types) + 1)
    river_cost_index = len(costs) - 1
    ground_type_count = river_cost_index
    for i, name in enumerate(map_hex.land_ground_types):
        costs[i] = db.lookup_cost(name)
    for i, name in enumerate(map_hex.sea_ground_types):
        costs[i + len(map_hex.land_ground_types)] = db.lookup_cost(name)
    costs[river_cost_index] = db.lookup_cost('river')

    move_costs = [0, 0, 0]  # true zero, beach-land, beach-sea
    cost_index = {0: 0}

    def get_cost_index(edge_cost):
        index = cost_index.get(edge_cost)
        if index is not None:
            return index
        move_costs.append(edge_cost)
        index = len(move_costs) - 1
        cost_index[edge_cost] = index
        # Bit 7 of the edge byte is the navigability flag: 7 bits for the index.
        return pack_bits(index, 7, 'Movement cost index')

    # Per-hex packed attributes (HexData in MovementCostsGenerator).
    attributes = bytearray(capacity)
    hex_types = bytearray(capacity)
    ground_types = [0] * capacity
    for idx, hex_ in enumerate(hexes):
        a = 0
        if hex_.is_land:
            a |= 1
        if hex_.is_beach:
            a |= 2
        if hex_.is_cliff:
            a |= 4
        if hex_.is_bridge_cliff:
            a |= 8
        if hex_.is_river:
            a |= 16
        if hex_.is_passable:
            a |= 32
        attributes[idx] = a
        hex_types[idx] = hex_.hex_type
        ground_types[idx] = hex_.ground_type_index

    def ground_cost(idx):
        ground_type_index = ground_types[idx]
        if ground_type_index == INVALID_GROUND_TYPE_INDEX:
            q, r = idx % map_hex.width, idx // map_hex.width
            raise T2Error(
                'The hex at (%d, %d) has no ground type assigned, so its '
                'movement cost is undefined.' % (q, r))
        if ground_type_index >= ground_type_count:
            q, r = idx % map_hex.width, idx // map_hex.width
            raise T2Error(
                'The hex at (%d, %d) references ground type index %d, but the '
                'map only declares %d ground types.'
                % (q, r, ground_type_index, ground_type_count))
        return costs[ground_type_index]

    def get_avg_cost(idx, n):
        return get_cost_index((ground_cost(idx) + ground_cost(n)) // 2)

    def calc_river_cost(idx, n):
        if hex_types[n] == HT_LAND:
            return TRUE_ZERO_COST_INDEX
        return get_avg_cost(idx, n)

    def calc_beach_cost(idx, n):
        if hex_types[n] == HT_LAND:
            return BEACH_TO_LAND_COST_INDEX
        if hex_types[n] == HT_SEA:
            return BEACH_TO_SEA_COST_INDEX
        return get_avg_cost(idx, n)

    def calc_sea_cost(idx, n):
        if (attributes[n] & 0x02) and not (attributes[n] & 0x10):  # beach & !river
            return SEA_TO_BEACH_COST_INDEX
        return get_avg_cost(idx, n)

    def calc_land_cost(idx, n):
        if attributes[n] & 0x02:  # beach
            return LAND_TO_BEACH_COST_INDEX
        if attributes[n] & 0x10:  # river
            return get_cost_index(costs[river_cost_index])
        return get_avg_cost(idx, n)

    A_LAND, A_BEACH, A_CLIFF, A_BRIDGE_CLIFF, A_RIVER, A_PASSABLE = 1, 2, 4, 8, 16, 32

    def calculate_edge_cost(idx, n):
        if not (attributes[idx] & A_PASSABLE):
            return TRUE_ZERO_COST_INDEX
        if not (attributes[n] & A_PASSABLE):
            return get_cost_index(ground_cost(idx))
        if not (attributes[idx] & A_CLIFF) and not (attributes[n] & A_CLIFF):
            if attributes[idx] & A_RIVER:
                return calc_river_cost(idx, n)
            if attributes[idx] & A_BEACH:
                return calc_beach_cost(idx, n)
            if attributes[idx] & A_LAND:
                return calc_land_cost(idx, n)
            if not (attributes[idx] & A_LAND):
                return calc_sea_cost(idx, n)
        return get_avg_cost(idx, n)

    def calc_bridge_navigability(n):
        return 1 if hex_types[n] == HT_LAND else 0

    def calc_land_navigability(n):
        a = attributes[n]
        if (a & 0x02) or (a & 0x10) or (a & 0x08) or (a & 0x01):
            return 1
        return 0

    def calc_sea_navigability(n):
        if (attributes[n] & 0x02) and not (attributes[n] & 0x10):
            return 1
        if hex_types[n] == HT_SEA:
            return 1
        return 0

    def calc_beach_navigability(n):
        if hex_types[n] == HT_LAND or hex_types[n] == HT_SEA:
            return 1
        return 0

    def calc_river_navigability(n):
        return 1 if hex_types[n] == HT_LAND else 0

    def calculate_navigability(idx, n):
        if not (attributes[idx] & 0x20) or not (attributes[n] & 0x20):
            return 0
        if (attributes[idx] & 0x04) and not (attributes[idx] & 0x08):
            return 0
        if (attributes[n] & 0x04) and not (attributes[n] & 0x08):
            return 0
        if attributes[idx] & 0x10:
            return calc_river_navigability(n)
        if attributes[idx] & 0x02:
            return calc_beach_navigability(n)
        if attributes[idx] & 0x08:
            return calc_bridge_navigability(n)
        if attributes[idx] & 0x01:  # land
            return calc_land_navigability(n)
        if not (attributes[idx] & 0x01):  # sea
            return calc_sea_navigability(n)
        return 0

    for idx in range(capacity):
        nbr_base = idx * 6
        edge_base = idx * 8
        for d in range(6):
            n = nbr[nbr_base + d]
            if n == -1:
                continue
            value = (calculate_navigability(idx, n) << 7) | calculate_edge_cost(idx, n)
            edges[edge_base + d] = value
    return MovementCostsResult(move_costs)


# ---------------------------------------------------------------------------
# Region edges (RegionEdgesGenerator.cs)
# ---------------------------------------------------------------------------

def generate_region_edges(map_hex, land_borders):
    """Per land region: the foreign passable-land hexes facing its border, with
    the edge mask pointing back toward the border."""
    hexes = map_hex.hexes
    nbr = map_hex.nbr_table()
    region_edges = []
    for region_index, border in enumerate(land_borders):
        border_set = set(border)
        entries = []          # (hex_index, mask)
        position = {}
        for hex_index in border:
            base = hex_index * 6
            for d in range(6):
                n = nbr[base + d]
                if n == -1:
                    continue
                neighbour = hexes[n]
                if neighbour.region_id == region_index:
                    continue
                if n in border_set:
                    continue
                if neighbour.is_passable_land and not neighbour.is_coast:
                    bit = 1 << inverse_dir(d)
                    pos = position.get(n)
                    if pos is None:
                        position[n] = len(entries)
                        entries.append([n, bit])
                    else:
                        entries[pos][1] |= bit
        region_edges.append(entries)
    return region_edges


# ---------------------------------------------------------------------------
# Beaches (BeachesGenerator.cs)
# ---------------------------------------------------------------------------

def generate_beaches(map_hex, hlci_areas, hlci_pairs):
    """Per (land, sea) HLCI pair: land-side and sea-side beach hexes with edge
    masks, grouped from beach (or bridge-adjacent coast) hex scans."""
    hexes = map_hex.hexes
    nbr = map_hex.nbr_table()

    containers = []                       # [enter, leave, enter_hexes, leave_hexes]
    container_lookup = {}
    enter_maps, leave_maps = [], []
    for enter, leave in hlci_pairs:
        idx = len(containers)
        containers.append([enter, leave, [], []])
        container_lookup[(enter, leave)] = idx
        enter_maps.append({})
        leave_maps.append({})

    for hex_index, hex_ in enumerate(hexes):
        if not hex_.is_coast:
            continue

        land_hlcis, sea_hlcis = [], []
        land_set, sea_set = set(), set()
        has_bridge_nbr = False
        base = hex_index * 6
        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            neighbour = hexes[n]
            if neighbour.is_impassable:
                continue
            area = hlci_areas[n]
            if neighbour.is_land and not neighbour.is_coast:
                if area not in land_set:
                    land_set.add(area)
                    land_hlcis.append(area)
            elif neighbour.is_sea:
                if area not in sea_set:
                    sea_set.add(area)
                    sea_hlcis.append(area)
                if neighbour.is_bridge:
                    has_bridge_nbr = True

        if not hex_.is_beach and not has_bridge_nbr:
            continue

        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            neighbour = hexes[n]
            if neighbour.is_impassable:
                continue
            is_land = neighbour.is_land and not neighbour.is_coast
            is_sea = neighbour.is_sea
            if not (is_sea or (is_land and not has_bridge_nbr)):
                continue
            nbr_hlci = hlci_areas[n]
            other_areas = sea_hlcis if is_land else land_hlcis
            for area in other_areas:
                pair_key = (nbr_hlci, area) if is_land else (area, nbr_hlci)
                group_index = container_lookup.get(pair_key)
                if group_index is None:
                    continue
                container = containers[group_index]
                if is_land:
                    enter_list, leave_list = container[2], container[3]
                    enter_map, leave_map = enter_maps[group_index], leave_maps[group_index]
                else:
                    enter_list, leave_list = container[3], container[2]
                    enter_map, leave_map = leave_maps[group_index], enter_maps[group_index]
                pos = enter_map.get(n)
                if pos is None:
                    enter_map[n] = len(enter_list)
                    enter_list.append([n, 1 << inverse_dir(d)])
                else:
                    enter_list[pos][1] |= 1 << inverse_dir(d)
                pos = leave_map.get(hex_index)
                if pos is None:
                    leave_map[hex_index] = len(leave_list)
                    leave_list.append([hex_index, 1 << d])
                else:
                    leave_list[pos][1] |= 1 << d

    containers.sort(key=lambda c: (c[0], c[1]))  # OrderBy(enter).ThenBy(leave)
    return containers


# ---------------------------------------------------------------------------
# Heuristic cache (Heuristic/*)
# ---------------------------------------------------------------------------

TRAVEL_LAND, TRAVEL_SEA, TRAVEL_BOTH = 1, 2, 3
LABEL_QUEUED = 1 << 31
LABEL_MEDIUM_SHIFT = 28
LABEL_DISTANCE_MASK = (1 << LABEL_MEDIUM_SHIFT) - 1
LABEL_UNREACHABLE = 65535
MATRIX_UNREACHABLE = 0x7FFFFFFF
BRIDGE_CROSSING_COST = 500
OPEN_GROUND_STEP_COST = 325
MINIMUM_RIVER_STEP_COST = 65
TOWN_SPRAWL_STEP_COST = 0


class BestCaseCostTable(object):
    MOVE_COST_WITHOUT_ROAD_TABLE = 50

    def __init__(self, map_hex, db):
        cost_by_key = {}
        for key, cost, _is_sea in db.cached_ground_types:
            if key is not None and key not in cost_by_key:
                cost_by_key[key] = cost
        names = list(map_hex.land_ground_types) + list(map_hex.sea_ground_types)
        # NOTE: unlike MovementCostsGenerator this table has NO river entry and
        # missing keys silently map to cost 0 (TryGetValue default).
        self._costs = [cost_by_key.get(name, 0) for name in names]
        self.max_road_move_cost = db.max_road_move_cost

    def ground_cost(self, ground_type_index):
        if 0 <= ground_type_index < len(self._costs):
            return self._costs[ground_type_index]
        return 0


def build_step_costs(map_hex, cost_table):
    """StepCostGrid: best-case price of every step, decided by the hex stepped
    onto (sprawl 0 / road max / river max(avg,65) / open ground 325)."""
    hexes = map_hex.hexes
    nbr = map_hex.nbr_table()
    capacity = map_hex.capacity
    road_step_cost = cost_table.max_road_move_cost
    ground_costs = [cost_table.ground_cost(h.ground_type_index) for h in hexes]
    costs = array('H', [65535]) * (capacity * 6)

    def can_be_stood_on(hex_):
        return hex_.is_passable and (not hex_.is_cliff or hex_.is_bridge_cliff)

    standable = bytearray(capacity)
    for idx, hex_ in enumerate(hexes):
        standable[idx] = 1 if can_be_stood_on(hex_) else 0

    for idx in range(capacity):
        if not standable[idx]:
            continue
        base = idx * 6
        hex_ground_cost = ground_costs[idx]
        for d in range(6):
            n = nbr[base + d]
            if n < 0 or not standable[n]:
                continue
            neighbour = hexes[n]
            if neighbour.is_town_sprawl:
                step = TOWN_SPRAWL_STEP_COST
            elif neighbour.is_road:
                step = road_step_cost
            elif neighbour.is_river:
                crossing = (hex_ground_cost + ground_costs[n] + 1) // 2
                step = crossing if crossing > MINIMUM_RIVER_STEP_COST else MINIMUM_RIVER_STEP_COST
            else:
                step = OPEN_GROUND_STEP_COST
            costs[base + d] = step
    return costs


def build_tile_group_borders(map_hex, tile_group_indices, tile_groups_count):
    """Per tile group: passable non-cliff hexes with a passable non-cliff
    neighbour in a different tile group (ascending index), plus the medium of
    the first such hex."""
    hexes = map_hex.hexes
    nbr = map_hex.nbr_table()
    capacity = map_hex.capacity
    collected = [[] for _ in range(tile_groups_count)]
    medium_of_hex = bytearray(capacity)
    for idx, hex_ in enumerate(hexes):
        medium_of_hex[idx] = TRAVEL_SEA if hex_.is_sea else TRAVEL_LAND
    for idx, hex_ in enumerate(hexes):
        if not hex_.is_passable or hex_.is_cliff:
            continue
        own_group = tile_group_indices[idx]
        base = idx * 6
        for d in range(6):
            n = nbr[base + d]
            if n < 0:
                continue
            neighbour = hexes[n]
            if neighbour.is_passable and not neighbour.is_cliff and \
                    tile_group_indices[n] != own_group:
                collected[own_group].append(idx)
                break
    hexes_by_group = [tuple(group) for group in collected]
    initial_medium = [medium_of_hex[group[0]] if group else 0 for group in hexes_by_group]
    return hexes_by_group, initial_medium, medium_of_hex


def build_bridge_landings(map_hex, bridges_data):
    """BridgeCrossings: per bridge-cliff hex, the hex indices on the opposite
    bank of its bridge."""
    sides = []
    for part0, part1 in bridges_data.bridge_edges:
        sides.append((tuple(part0), tuple(part1)))
    landings = [None] * map_hex.capacity
    data = bridges_data.data
    for idx, hex_ in enumerate(map_hex.hexes):
        if not hex_.is_bridge_cliff:
            continue
        bridge_index, side_index = decode_bridge_info(data[idx])
        if not 0 <= bridge_index < len(sides):
            continue
        landings[idx] = sides[bridge_index][(side_index + 1) % 2]
    return landings


class SearchFrontier(object):
    """Exact port of the C# binary min-heap: sift-up stops when parent <=
    priority; sift-down prefers the left child on ties and stops when the child
    is >= the sifted value. Tie behaviour is observable in the output."""

    __slots__ = ('_priorities', '_hexes', '_count')

    def __init__(self):
        self._priorities = [0] * 1024
        self._hexes = [0] * 1024
        self._count = 0

    def add(self, priority, hex_index):
        if self._count == len(self._priorities):
            self._priorities.extend([0] * self._count)
            self._hexes.extend([0] * self._count)
        priorities, hexes = self._priorities, self._hexes
        child = self._count
        self._count += 1
        while child > 0:
            parent = (child - 1) // 2
            if priorities[parent] <= priority:
                break
            priorities[child] = priorities[parent]
            hexes[child] = hexes[parent]
            child = parent
        priorities[child] = priority
        hexes[child] = hex_index

    def try_take(self):
        if self._count == 0:
            return False, -1
        hex_index = self._hexes[0]
        self._count -= 1
        count = self._count
        last_priority = self._priorities[count]
        last_hex = self._hexes[count]
        if count > 0:
            priorities, hexes = self._priorities, self._hexes
            parent = 0
            while True:
                left = parent * 2 + 1
                if left >= count:
                    break
                right = left + 1
                child = right if right < count and priorities[right] < priorities[left] else left
                if priorities[child] >= last_priority:
                    break
                priorities[parent] = priorities[child]
                hexes[parent] = hexes[child]
                parent = child
            priorities[parent] = last_priority
            hexes[parent] = last_hex
        return True, hex_index


class _SearchContext(object):
    """Read-only structures shared by every tile-group row search."""

    def __init__(self, map_hex, edges, bridges_data, tile_group_indices,
                 tile_groups_count, cost_table):
        self.nbr = map_hex.nbr_table()
        self.step_costs = build_step_costs(map_hex, cost_table)
        self.tile_group_of_hex = tile_group_indices
        self.hexes_by_group, self.initial_medium, self.medium_of_hex = \
            build_tile_group_borders(map_hex, tile_group_indices, tile_groups_count)
        self.bridge_landings = build_bridge_landings(map_hex, bridges_data)
        self.capacity = map_hex.capacity
        self.unreachable_labels = [LABEL_UNREACHABLE] * self.capacity


def _search_row(context, source_tile_group, tile_groups_count):
    """One row of the heuristic cache (TileGroupDistanceSearch.Run)."""
    labels = list(context.unreachable_labels)
    frontier = SearchFrontier()
    border_hexes = context.hexes_by_group[source_tile_group] if source_tile_group < len(context.hexes_by_group) else ()
    row = [MATRIX_UNREACHABLE] * tile_groups_count
    if not border_hexes:
        return row  # walled-in tile group: row stays unreachable (incl. diagonal)

    medium_of_hex = context.medium_of_hex
    for hex_index in border_hexes:
        label = medium_of_hex[hex_index] << LABEL_MEDIUM_SHIFT
        labels[hex_index] = label
        frontier.add(label, hex_index)
    row[source_tile_group] = 0
    initial_medium = context.initial_medium[source_tile_group]

    nbr = context.nbr
    step_costs = context.step_costs
    tile_group_of_hex = context.tile_group_of_hex
    bridge_landings = context.bridge_landings

    while True:
        ok, current_hex = frontier.try_take()
        if not ok:
            break
        current_label = labels[current_hex] & ~LABEL_QUEUED
        labels[current_hex] = current_label
        distance = current_label & LABEL_DISTANCE_MASK
        medium = current_label >> LABEL_MEDIUM_SHIFT
        base = current_hex * 6
        for d in range(6):
            step_cost = step_costs[base + d]
            if step_cost == 65535:
                continue
            candidate = distance + step_cost
            n = nbr[base + d]
            neighbour_label = labels[n]
            if candidate >= (neighbour_label & LABEL_DISTANCE_MASK):
                continue
            neighbour_medium = medium_of_hex[n]
            if medium == TRAVEL_BOTH and neighbour_medium == initial_medium:
                continue
            # Reach()
            new_label = ((medium | neighbour_medium) << LABEL_MEDIUM_SHIFT) | candidate | LABEL_QUEUED
            labels[n] = new_label
            if (neighbour_label & LABEL_QUEUED) == 0:
                frontier.add(new_label, n)
            destination = tile_group_of_hex[n]
            if candidate < row[destination]:
                row[destination] = candidate
        landings = bridge_landings[current_hex]
        if landings is not None:
            candidate = distance + BRIDGE_CROSSING_COST
            for landing in landings:
                landing_label = labels[landing]
                if candidate >= (landing_label & LABEL_DISTANCE_MASK):
                    continue
                new_label = (medium << LABEL_MEDIUM_SHIFT) | candidate | LABEL_QUEUED
                labels[landing] = new_label
                if (landing_label & LABEL_QUEUED) == 0:
                    frontier.add(new_label, landing)
                destination = tile_group_of_hex[landing]
                if candidate < row[destination]:
                    row[destination] = candidate
    return row


# ---- multiprocessing plumbing (rows are independent; stdlib only) ----------

_HC_CONTEXT = None


def _hc_worker(args):
    start, stop, tile_groups_count = args
    rows = []
    for source in range(start, stop):
        rows.append((source, _search_row(_HC_CONTEXT, source, tile_groups_count)))
    return rows


def generate_heuristic_cache(map_hex, db, edges, tile_group_indices, tile_groups, bridges_data):
    """HEURISTIC_CACHE: for every ordered tile-group pair the cheapest best-case
    cost of leaving one and arriving anywhere in the other (row-major)."""
    tile_groups_count = len(tile_groups)
    if tile_groups_count == 0:
        return []
    cost_table = BestCaseCostTable(map_hex, db)
    context = _SearchContext(map_hex, edges, bridges_data, tile_group_indices,
                             tile_groups_count, cost_table)

    matrix = [[MATRIX_UNREACHABLE] * tile_groups_count for _ in range(tile_groups_count)]
    workers = max(1, min((os.cpu_count() or 2) - 1, tile_groups_count))
    if workers > 1:
        global _HC_CONTEXT
        _HC_CONTEXT = context
        try:
            import multiprocessing
            ctx = multiprocessing.get_context('fork')
            step = max(1, (tile_groups_count + workers * 4 - 1) // (workers * 4))
            ranges = [(s, min(s + step, tile_groups_count), tile_groups_count)
                      for s in range(0, tile_groups_count, step)]
            with ctx.Pool(processes=workers) as pool:
                for rows in pool.map(_hc_worker, ranges):
                    for source, row in rows:
                        matrix[source] = row
            _HC_CONTEXT = None
            return matrix
        except Exception as exc:  # pragma: no cover - fall back to sequential
            sys.stderr.write('heuristic cache: multiprocessing unavailable (%s), '
                             'running single-threaded\n' % exc)
            _HC_CONTEXT = None

    for source in range(tile_groups_count):
        matrix[source] = _search_row(context, source, tile_groups_count)
    return matrix


# ---------------------------------------------------------------------------
# Cumulative border hexes / restrictions
# ---------------------------------------------------------------------------

def generate_cumulative_border_hexes(map_hex, edges, tile_groups, border_hex_indices):
    """Exclusive prefix sum over per-tile-group counts of the all-borders list."""
    counts = [0] * len(tile_groups)
    for hex_index in border_hex_indices:
        counts[extract_tile_group_index(hex_index, edges)] += 1
    cumulative = []
    running = 0
    for count in counts:
        cumulative.append(running)
        running += count
    return cumulative


def generate_restrictions(map_hex):
    """RestrictionsGenerator: per level lvl, the edges where restriction level
    rises from hex (<= lvl) to neighbour (> lvl); 16 levels, empty ones skipped."""
    hexes = map_hex.hexes
    nbr = map_hex.nbr_table()
    levels = [[] for _ in range(MAX_RESTRICTIONS_COUNT)]  # (hex_index, mask)
    restriction_lvls = [h.restriction_lvl for h in hexes]
    for hex_index, hex_lvl in enumerate(restriction_lvls):
        masks = [0] * MAX_RESTRICTIONS_COUNT
        base = hex_index * 6
        for d in range(6):
            n = nbr[base + d]
            if n == -1:
                continue
            nbr_lvl = restriction_lvls[n]
            if hex_lvl < nbr_lvl:
                for lvl in range(hex_lvl, nbr_lvl):
                    masks[lvl] |= 1 << d
        for lvl in range(MAX_RESTRICTIONS_COUNT):
            if masks[lvl]:
                levels[lvl].append((hex_index, masks[lvl]))
    return levels


# ---------------------------------------------------------------------------
# PPD reader
# ---------------------------------------------------------------------------

class Ppd(object):
    """Fully parsed pathfinding.ppd. Names/cell bytes are kept raw so a
    round-trip write is byte-faithful even for non-ASCII bytes."""

    def __init__(self):
        self.path = None
        self.magic = 0
        self.version = 0
        self.land_region_names = []      # list[bytes]
        self.width = 0
        self.height = 0
        self.cell_data = b''             # width*height*8
        self.move_costs = []             # u16 list
        self.tile_groups = []            # (hlci, region) list
        self.region_edges = []           # per land region: [(q, r, mask)]
        self.beaches = []                # (enter, leave, [(q,r,mask)], [(q,r,mask)])
        self.hlci_pairs = []             # (a, b) raw order
        self.bridges = []                # ([(q,r)], [(q,r)])
        self.heuristic_cache = None      # list[list[u32]] row-major
        self.passable_border_hexes = []  # [(q, r)]
        self.cumulative_border_hexes = []  # i32 list
        self.roads = []                  # ([(src,dst)], [(q,r,mask)])
        self.restrictions = None         # None or [[(q,r,mask)]]
        self.stored_crc = None
        self.section_spans = {}          # name -> (start, end)

    # -- stats ---------------------------------------------------------------
    def stats(self):
        groups = self.tile_groups
        distinct_hlci = len({g[0] for g in groups})
        cache_bytes = len(groups) * len(groups) * 4
        region_edge_hexes = sum(len(r) for r in self.region_edges)
        beach_enter = sum(len(b[2]) for b in self.beaches)
        beach_leave = sum(len(b[3]) for b in self.beaches)
        res = None if self.restrictions is None else [len(l) for l in self.restrictions]
        body = self.section_spans['__body__'][1]
        return {
            'magic': '0x%016X' % self.magic,
            'version': self.version,
            'land_regions': len(self.land_region_names),
            'width': self.width,
            'height': self.height,
            'move_costs': len(self.move_costs),
            'tile_groups': len(groups),
            'distinct_hlci': distinct_hlci,
            'heuristic_cache_bytes': cache_bytes,
            'region_edges_nonempty': sum(1 for r in self.region_edges if r),
            'region_edges_hexes': region_edge_hexes,
            'beach_connections': len(self.beaches),
            'beach_enter_hexes': beach_enter,
            'beach_leave_hexes': beach_leave,
            'hlci_connections': len(self.hlci_pairs),
            'bridges': len(self.bridges),
            'passable_border_hexes': len(self.passable_border_hexes),
            'road_segments': len(self.roads),
            'restriction_levels': res,
            'crc32_stored': '0x%08X' % self.stored_crc if self.stored_crc is not None else None,
            'crc32_body': '0x%08X' % (zlib.crc32(self.bytes_upto_crc()) & 0xFFFFFFFF),
            'total_bytes': body + 4,
        }

    def bytes_upto_crc(self):
        start = 0
        end = self.section_spans['__body__'][1]
        with open(self.path, 'rb') as fh:
            fh.seek(start)
            return fh.read(end)


def read_ppd(path):
    data = open(path, 'rb').read()
    ppd = Ppd()
    ppd.path = path
    pos = 0
    spans = ppd.section_spans

    def need(n):
        nonlocal pos
        if pos + n > len(data):
            raise T2Error('Truncated pathfinding.ppd at offset %d (need %d bytes)' % (pos, n))

    def u8():
        nonlocal pos
        need(1)
        v = data[pos]
        pos += 1
        return v

    def u16():
        nonlocal pos
        need(2)
        v = struct.unpack_from('<H', data, pos)[0]
        pos += 2
        return v

    def u32():
        nonlocal pos
        need(4)
        v = struct.unpack_from('<I', data, pos)[0]
        pos += 4
        return v

    def i32():
        nonlocal pos
        need(4)
        v = struct.unpack_from('<i', data, pos)[0]
        pos += 4
        return v

    def hex_with_masks(count):
        out = []
        for _ in range(count):
            q = u16()
            r = u16()
            mask = u8()
            out.append((q, r, mask))
        return out

    # PPD_HEADER + LAND_REGIONS_ARRAY
    ppd.magic = struct.unpack_from('<Q', data, 0)[0]
    pos = 8
    ppd.version = u32()
    if ppd.magic != PPD_MAGIC:
        raise T2Error('Bad pathfinding.ppd magic: 0x%016X' % ppd.magic)
    if ppd.version != PPD_VERSION:
        raise T2Error('Unsupported pathfinding.ppd version: %d' % ppd.version)
    land_count = i32()
    for _ in range(land_count):
        name_len = i32()
        need(name_len)
        ppd.land_region_names.append(data[pos:pos + name_len])
        pos += name_len
    spans['header'] = (0, pos)

    # HEX_MAP_DATA
    ppd.width = u16()
    ppd.height = u16()
    cell_bytes = ppd.width * ppd.height * 8
    need(cell_bytes)
    ppd.cell_data = data[pos:pos + cell_bytes]
    pos += cell_bytes
    spans['hex_cell_data'] = (spans['header'][1], pos)

    # MOVEMENT_COSTS_ARRAY
    move_costs_count = i32()
    ppd.move_costs = [u16() for _ in range(move_costs_count)]
    spans['movement_costs'] = (spans['hex_cell_data'][1], pos)

    # TILE_GROUPS_ARRAY
    start = pos
    tile_groups_count = u16()
    for _ in range(tile_groups_count):
        hlci = u16()
        region = u16()
        ppd.tile_groups.append((hlci, region))
    spans['tile_groups'] = (start, pos)

    # PASSABLE_HEX_EDGES_ARRAY (one per land region)
    start = pos
    for _ in range(land_count):
        count = u16()
        ppd.region_edges.append(hex_with_masks(count))
    spans['region_edges'] = (start, pos)

    # BEACHES_ARRAY
    start = pos
    beach_count = u16()
    for _ in range(beach_count):
        enter = u16()
        leave = u16()
        n_enter = u16()
        enter_hexes = hex_with_masks(n_enter)
        n_leave = u16()
        leave_hexes = hex_with_masks(n_leave)
        ppd.beaches.append((enter, leave, enter_hexes, leave_hexes))
    spans['beaches'] = (start, pos)

    # HLCI_CONNECTIONS
    start = pos
    hlci_count = u16()
    for _ in range(hlci_count):
        a = u16()
        b = u16()
        ppd.hlci_pairs.append((a, b))
    spans['hlci_connections'] = (start, pos)

    # BRIDGES_ARRAY
    start = pos
    bridge_count = u16()
    for _ in range(bridge_count):
        side0 = [(u16(), u16()) for _ in range(u16())]
        side1 = [(u16(), u16()) for _ in range(u16())]
        ppd.bridges.append((side0, side1))
    spans['bridges'] = (start, pos)

    # HEURISTIC_CACHE (no count prefix)
    start = pos
    n = len(ppd.tile_groups)
    cache = []
    for _ in range(n):
        row = [u32() for _ in range(n)]
        cache.append(row)
    ppd.heuristic_cache = cache
    spans['heuristic_cache'] = (start, pos)

    # PASSABLE_BORDER_HEXES
    start = pos
    border_count = i32()
    ppd.passable_border_hexes = [(u16(), u16()) for _ in range(border_count)]
    spans['passable_border_hexes'] = (start, pos)

    # CUMULATIVE_BORDER_HEXES (one i32 per tile group, no prefix)
    start = pos
    ppd.cumulative_border_hexes = [i32() for _ in range(n)]
    spans['cumulative_border_hexes'] = (start, pos)

    # ROAD_SEGMENTS
    start = pos
    road_count = u16()
    for _ in range(road_count):
        dir_count = i32()
        pairs = [(u16(), u16()) for _ in range(dir_count)]
        hex_count = u16()
        hexes_ = hex_with_masks(hex_count)
        ppd.roads.append((pairs, hexes_))
    spans['road_segments'] = (start, pos)

    # RESTRICTION_LEVELS (optional)
    ppd.restrictions = None
    if len(data) - pos > 4:
        start = pos
        level_count = u8()
        levels = []
        for _ in range(level_count):
            hex_count = i32()
            levels.append(hex_with_masks(hex_count))
        ppd.restrictions = levels
        spans['restrictions'] = (start, pos)

    spans['__body__'] = (0, pos)
    ppd.stored_crc = struct.unpack_from('<I', data, pos)[0] if len(data) - pos == 4 else None
    if len(data) - pos != 4:
        raise T2Error('Expected exactly 4 trailing CRC bytes, found %d' % (len(data) - pos))
    return ppd


# ---------------------------------------------------------------------------
# PPD writer (PathfindingExporter.WriteProcessedData order, byte-faithful)
# ---------------------------------------------------------------------------

def write_ppd(ppd, path):
    """Serialises in WriteProcessedData order and appends the CRC32.
    Returns {section name: (start_offset, end_offset)}."""
    out = bytearray()
    spans = {}

    # PPD_HEADER + LAND_REGIONS_ARRAY
    start = len(out)
    out += struct.pack('<QI', PPD_MAGIC, PPD_VERSION)
    out += struct.pack('<i', len(ppd.land_region_names))
    for name in ppd.land_region_names:
        out += struct.pack('<i', len(name))
        out += name
    spans['header'] = (start, len(out))

    # HEX_MAP_DATA
    out += struct.pack('<HH', ppd.width, ppd.height)
    out += ppd.cell_data
    spans['hex_cell_data'] = (spans['header'][1], len(out))

    # MOVEMENT_COSTS_ARRAY
    start = len(out)
    out += struct.pack('<i', len(ppd.move_costs))
    for cost in ppd.move_costs:
        out += struct.pack('<H', pack_bits(cost, 16, 'Movement cost'))
    spans['movement_costs'] = (start, len(out))

    # TILE_GROUPS_ARRAY
    if len(ppd.tile_groups) > TILE_GROUP_CAP + 1:
        raise T2Error('Tile group count %d exceeds the 12-bit index cap (%d).'
                      % (len(ppd.tile_groups), TILE_GROUP_CAP))
    start = len(out)
    out += struct.pack('<H', len(ppd.tile_groups))
    for hlci, region in ppd.tile_groups:
        out += struct.pack('<HH', hlci, region)
    spans['tile_groups'] = (start, len(out))

    # PASSABLE_HEX_EDGES_ARRAY
    start = len(out)
    for entries in ppd.region_edges:
        out += struct.pack('<H', len(entries))
        for q, r, mask in entries:
            out += struct.pack('<HHB', q, r, mask)
    spans['region_edges'] = (start, len(out))

    # BEACHES_ARRAY
    start = len(out)
    out += struct.pack('<H', len(ppd.beaches))
    for enter, leave, enter_hexes, leave_hexes in ppd.beaches:
        out += struct.pack('<HHH', enter, leave, len(enter_hexes))
        for q, r, mask in enter_hexes:
            out += struct.pack('<HHB', q, r, mask)
        out += struct.pack('<H', len(leave_hexes))
        for q, r, mask in leave_hexes:
            out += struct.pack('<HHB', q, r, mask)
    spans['beaches'] = (start, len(out))

    # HLCI_CONNECTIONS (written min-first, as PathfindingExporter does)
    start = len(out)
    out += struct.pack('<H', len(ppd.hlci_pairs))
    for a, b in ppd.hlci_pairs:
        lo, hi = (a, b) if a < b else (b, a)
        out += struct.pack('<HH', lo, hi)
    spans['hlci_connections'] = (start, len(out))

    # BRIDGES_ARRAY
    start = len(out)
    out += struct.pack('<H', len(ppd.bridges))
    for side0, side1 in ppd.bridges:
        out += struct.pack('<H', len(side0))
        for q, r in side0:
            out += struct.pack('<HH', q, r)
        out += struct.pack('<H', len(side1))
        for q, r in side1:
            out += struct.pack('<HH', q, r)
    spans['bridges'] = (start, len(out))

    # HEURISTIC_CACHE (no prefix)
    start = len(out)
    for row in ppd.heuristic_cache:
        out += struct.pack('<%dI' % len(row), *row)
    spans['heuristic_cache'] = (start, len(out))

    # PASSABLE_BORDER_HEXES
    start = len(out)
    out += struct.pack('<i', len(ppd.passable_border_hexes))
    for q, r in ppd.passable_border_hexes:
        out += struct.pack('<HH', q, r)
    spans['passable_border_hexes'] = (start, len(out))

    # CUMULATIVE_BORDER_HEXES
    start = len(out)
    for value in ppd.cumulative_border_hexes:
        out += struct.pack('<i', value)
    spans['cumulative_border_hexes'] = (start, len(out))

    # ROAD_SEGMENTS
    start = len(out)
    out += struct.pack('<H', len(ppd.roads))
    for pairs, hexes_ in ppd.roads:
        out += struct.pack('<i', len(pairs))
        for src, dst in pairs:
            out += struct.pack('<HH', src, dst)
        out += struct.pack('<H', len(hexes_))
        for q, r, mask in hexes_:
            out += struct.pack('<HHB', q, r, mask)
    spans['road_segments'] = (start, len(out))

    # RESTRICTION_LEVELS (absent section writes nothing)
    if ppd.restrictions is not None:
        start = len(out)
        out += struct.pack('<B', len(ppd.restrictions))
        for level in ppd.restrictions:
            out += struct.pack('<i', len(level))
            for q, r, mask in level:
                out += struct.pack('<HHB', q, r, mask)
        spans['restrictions'] = (start, len(out))
    spans['__body__'] = (0, len(out))

    body = bytes(out)
    with open(path, 'wb') as fh:
        fh.write(crc32_append(body))
    return spans


# ---------------------------------------------------------------------------
# Export pipeline (PathfindingExporter.Export)
# ---------------------------------------------------------------------------

def generate_ppd_structure(map_hex_path, db_path, verbose=False):
    """Runs the full generator pipeline and returns a serialisable Ppd."""
    map_hex = MapHexFile(map_hex_path)
    if verbose:
        print('map.hex: %dx%d v0x%02X game=%s campaign=%s land=%d sea=%d' % (
            map_hex.width, map_hex.height, map_hex.minor, map_hex.game,
            map_hex.campaign, len(map_hex.land_regions), len(map_hex.sea_regions)),
            file=sys.stderr)

    campaign = map_hex.campaign.decode('ascii', 'replace')
    campaign_name = campaign[:-len('_map')] if campaign.endswith('_map') else campaign
    db = load_database(db_path, campaign_name)
    if verbose:
        print('db: %d ground types (%s), road costs %s -> best-case road step %d' % (
            len(db.cached_ground_types), db_path, db.road_costs, db.max_road_move_cost),
            file=sys.stderr)

    # ExportSequential, in order.
    map_hex.update_hex_types()
    # EnsureRegionEdgeMasks / EnsureRoadEdgeMasks are no-ops on a freshly loaded
    # map: authored masks from the source map.hex are used verbatim.

    edges = bytearray(map_hex.capacity * 8)

    bridges_data = generate_bridges(map_hex)
    if verbose:
        print('bridges: %d' % len(bridges_data.bridge_edges), file=sys.stderr)

    hlci = generate_hlci(map_hex, bridges_data)
    if verbose:
        print('hlci: %d areas, %d pairs' % (hlci.areas_count, len(hlci.pairs)), file=sys.stderr)

    road_segments = generate_roads(map_hex)
    if verbose:
        print('roads: %d segments' % len(road_segments), file=sys.stderr)

    tile_groups, tile_group_indices = generate_tile_groups(map_hex, edges, hlci.areas)
    if len(tile_groups) > TILE_GROUP_CAP + 1:
        raise T2Error('Tile group count %d exceeds the 12-bit index cap (%d max).'
                      % (len(tile_groups), TILE_GROUP_CAP + 1))
    if verbose:
        print('tile groups: %d' % len(tile_groups), file=sys.stderr)

    borders = generate_borders(map_hex, tile_group_indices)
    if verbose:
        print('borders: %d passable border hexes, %d land borders non-empty' % (
            len(borders.border_hex_indices),
            sum(1 for b in borders.land_borders if b)), file=sys.stderr)

    move_costs = generate_movement_costs(map_hex, db, edges).move_costs
    if verbose:
        print('movement costs: %d entries %s' % (len(move_costs), move_costs), file=sys.stderr)

    region_edges = generate_region_edges(map_hex, borders.land_borders)
    beaches = generate_beaches(map_hex, hlci.areas, hlci.pairs)
    # 11-23 (天下大同 1.0): a land/sea area pair whose coast has no beach hex on either side is not a crossing. Retail data never has
    # one (8 pairs, all with beaches); the widened map had 44-140. The high level would offer a landing the low level cannot make.
    # Drop such pairs from both lists (beaches[i] stays aligned with hlci_pairs[i]). Only with XIYU_HLCI_RANK=1.
    if os.environ.get('XIYU_HLCI_RANK') == '1':
        kept = [k for k, b in enumerate(beaches) if b[2] or b[3]]
        if len(kept) != len(beaches):
            sys.stderr.write('beaches: %d of %d land/sea pairs have no beach hex on either side, dropped\n' % (len(beaches) - len(kept), len(beaches)))
        beaches = [beaches[k] for k in kept]
        hlci.pairs = [hlci.pairs[k] for k in kept]
    if verbose:
        print('beaches: %d connections' % len(beaches), file=sys.stderr)

    heuristic_cache = generate_heuristic_cache(
        map_hex, db, edges, tile_group_indices, tile_groups, bridges_data)
    if verbose:
        print('heuristic cache: %d rows' % len(heuristic_cache), file=sys.stderr)

    cumulative = generate_cumulative_border_hexes(
        map_hex, edges, tile_groups, borders.border_hex_indices)
    restrictions = generate_restrictions(map_hex) if map_hex.minor > 0x0D else None
    if verbose and restrictions is not None:
        print('restrictions: %d non-empty levels %s' % (
            sum(1 for lvl in restrictions if lvl),
            [len(lvl) for lvl in restrictions if lvl]), file=sys.stderr)

    # Assemble the Ppd in WriteProcessedData order.
    ppd = Ppd()
    ppd.magic, ppd.version = PPD_MAGIC, PPD_VERSION
    ppd.land_region_names = list(map_hex.land_regions)
    ppd.width, ppd.height = map_hex.width, map_hex.height
    ppd.cell_data = bytes(edges)
    ppd.move_costs = move_costs
    ppd.tile_groups = list(tile_groups)
    ppd.region_edges = [[(map_hex.hexes[i].q, map_hex.hexes[i].r, mask)
                         for i, mask in entries] for entries in region_edges]
    ppd.beaches = []
    for enter, leave, enter_hexes, leave_hexes in beaches:
        ppd.beaches.append((
            enter, leave,
            [(map_hex.hexes[i].q, map_hex.hexes[i].r, m) for i, m in enter_hexes],
            [(map_hex.hexes[i].q, map_hex.hexes[i].r, m) for i, m in leave_hexes]))
    ppd.hlci_pairs = list(hlci.pairs)
    ppd.bridges = [([(map_hex.hexes[i].q, map_hex.hexes[i].r) for i in part0],
                    [(map_hex.hexes[i].q, map_hex.hexes[i].r) for i in part1])
                   for part0, part1 in bridges_data.bridge_edges]
    ppd.heuristic_cache = heuristic_cache
    ppd.passable_border_hexes = [(map_hex.hexes[i].q, map_hex.hexes[i].r)
                                 for i in borders.border_hex_indices]
    ppd.cumulative_border_hexes = cumulative
    ppd.roads = [([(src + 1, dst + 1) for src, dst in pairs],   # writer emits RegionId+1
                  [(map_hex.hexes[i].q, map_hex.hexes[i].r, m) for i, m in hexes_])
                 for pairs, hexes_ in road_segments]
    if restrictions is not None:
        ppd.restrictions = [[(map_hex.hexes[i].q, map_hex.hexes[i].r, m)
                             for i, m in level] for level in restrictions if level]
    else:
        ppd.restrictions = None
    return ppd


# ---------------------------------------------------------------------------
# byte-level diff helpers
# ---------------------------------------------------------------------------

def diff_files(path_a, path_b, spans_a=None):
    """Byte diff of two files. Returns (diff_count, first_offset, histogram,
    len_a, len_b); the histogram attributes each differing byte of file A to
    the section it falls in (spans_a: name -> (start, end))."""
    a = open(path_a, 'rb').read()
    b = open(path_b, 'rb').read()
    limit = min(len(a), len(b))
    diffs = 0
    first = -1
    histogram = {}
    if spans_a:
        ordered = sorted(((s, e, name) for name, (s, e) in spans_a.items()
                          if name != '__body__'), reverse=True)
        for i in range(limit):
            if a[i] != b[i]:
                diffs += 1
                if first < 0:
                    first = i
                for s, e, name in ordered:
                    if s <= i < e:
                        histogram[name] = histogram.get(name, 0) + 1
                        break
    else:
        for i in range(limit):
            if a[i] != b[i]:
                diffs += 1
                if first < 0:
                    first = i
    if len(a) != len(b):
        diffs += abs(len(a) - len(b))
        if first < 0:
            first = limit
    return diffs, first, histogram, len(a), len(b)


def section_at(spans, offset):
    """Name of the section covering `offset` (latest-starting section wins)."""
    name = '?'
    best_start = -1
    for key, (start, end) in spans.items():
        if key == '__body__' or not start <= offset < end:
            continue
        if start > best_start:
            best_start, name = start, key
    return name


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_parse(args):
    ppd = read_ppd(args.ppd)
    stats = ppd.stats()
    if args.stats:
        print('pathfinding.ppd: %s' % args.ppd)
        for key in ('magic', 'version', 'land_regions', 'width', 'height',
                    'move_costs', 'tile_groups', 'distinct_hlci',
                    'heuristic_cache_bytes', 'region_edges_nonempty',
                    'region_edges_hexes', 'beach_connections', 'beach_enter_hexes',
                    'beach_leave_hexes', 'hlci_connections', 'bridges',
                    'passable_border_hexes', 'road_segments', 'restriction_levels',
                    'crc32_stored', 'crc32_body', 'total_bytes'):
            print('  %-24s %s' % (key, stats[key]))
    return 0


def cmd_roundtrip(args):
    ppd = read_ppd(args.ppd)
    spans = write_ppd(ppd, args.out)
    diffs, first, histogram, len_a, len_b = diff_files(args.ppd, args.out, ppd.section_spans)
    print('roundtrip: %s -> %s' % (args.ppd, args.out))
    print('  original %d B, rewritten %d B, differing bytes: %d' % (len_a, len_b, diffs))
    if diffs:
        print('  first differing offset: %d (section %s)' % (first, section_at(ppd.section_spans, first)))
        for name in sorted(histogram, key=lambda k: -histogram[k]):
            print('    %-24s %d differing bytes' % (name, histogram[name]))
    else:
        print('  byte-identical (CRC32 verified: %s)' % ppd.stats()['crc32_body'])
    return 0 if diffs == 0 else 1


def cmd_generate(args):
    ppd = generate_ppd_structure(args.map, args.db, verbose=True)
    spans = write_ppd(ppd, args.out)
    print('generate: %s + %s -> %s' % (args.map, args.db, args.out))
    if args.baseline:
        diffs, first, histogram, len_a, len_b = diff_files(args.out, args.baseline, spans)
        print('  generated %d B, baseline %d B, differing bytes: %d' % (len_a, len_b, diffs))
        if diffs:
            print('  first differing offset: %d (generated-file section %s)'
                  % (first, section_at(spans, first)))
            for name in sorted(histogram, key=lambda k: -histogram[k]):
                print('    %-24s %d differing bytes' % (name, histogram[name]))
        else:
            print('  byte-identical to baseline')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Total War: Attila pathfinding.ppd reader / writer / generator '
                    '(Python port of CAIME PathfindingExporter).')
    sub = parser.add_subparsers(dest='command', required=True)

    p = sub.add_parser('parse', help='parse a pathfinding.ppd')
    p.add_argument('--ppd', required=True)
    p.add_argument('--stats', action='store_true')
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser('roundtrip', help='parse a ppd and re-serialize it byte-faithfully')
    p.add_argument('--ppd', required=True)
    p.add_argument('--out', required=True)
    p.set_defaults(func=cmd_roundtrip)

    p = sub.add_parser('generate', help='generate a ppd from map.hex + ground-types DB')
    p.add_argument('--map', required=True, help='source map.hex')
    p.add_argument('--db', required=True,
                   help='campaign_ground_types.xml or a directory containing it '
                        '(campaign_map_roads.xml picked up from the same place)')
    p.add_argument('--out', required=True)
    p.add_argument('--baseline', help='optional ppd to byte-diff the result against')
    p.set_defaults(func=cmd_generate)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except T2Error as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

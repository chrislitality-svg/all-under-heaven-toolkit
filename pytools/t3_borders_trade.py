#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T3 — borders.pbd + trade_routes.ptd for Total War: Attila (main_attila_map).

Python port of CAIME's BordersExporter (borders.pbd) and TradeRoutesProcessor /
TradeRoutesWriter (trade_routes.ptd), commit-20a83512-era sources under
CAIME/Classes/Exporters/{Borders,TradeNetwork}. Pure standard library.

Subcommands
-----------
  parse-pbd      <file> [--map map.hex]     structural stats (+region-kind matrix if map given)
  roundtrip-pbd  <file> [-o out.pbd]        parse -> re-serialize -> byte compare (byte goal)
  generate-pbd   --map map.hex [-o out.pbd] [--matrix attila|attila-noseasea|all|none]
                                             recompute geometry from the painted map (CAIME parity)
  parse-ptd      <file>                     decode splines/routes to a readable summary
  roundtrip-ptd  <file> [-o out.ptd]        parse -> re-serialize -> byte compare (byte goal)
  generate-ptd   --map map.hex [-o out.ptd] full trade-network pipeline (golden byte goal)
  compare-pbd    A.pbd B.pbd [--map M]      semantic delta between two pbd files
  compare-ptd    A.ptd B.ptd                structural delta between two ptd files

Ported file layouts
-------------------
pbd: i32 magic 19529729; i32 totalRegionsCount; region names (i32 len + ASCII,
     land then sea); i32 distinctFromRegionCount; per from-region {i32 regFrom,
     i32 pairCount; per pair {i32 regTo, i32 partCount; per part {i32 pointCount,
     pointCount x (i16 x, i16 y)}}}; u32 CRC32 of everything before it.
ptd: magic 89 50 54 44 0D 0A 1A 0A; u32 version=1; u32 landRegionCount; names
     (u32 len + ASCII); u32 splineCount; per spline {u8 isLand, u8 isLandBridge,
     u8 terminatesAtStart, u8 terminatesAtEnd, u32 curveCount, curveCount x 16B
     (8 x u16: start xy, start-control xy, end-control xy, end xy)}; u32 land
     route count; per route {u32 src, u32 dst, u32 refCount, u32 refs}; sea
     routes likewise; u32 CRC32 of the whole body.
"""

import argparse
import hashlib
import math
import struct
import sys
import zlib
from array import array

PBD_MAGIC = 19529729  # 0x012A0001, BordersExporter.Write
PTD_MAGIC = bytes([0x89, 0x50, 0x54, 0x44, 0x0D, 0x0A, 0x1A, 0x0A])
PTD_VERSION = 1

# Hex.Directions_FlatTop[parity][dir] as (dQ, dR); Q = column, R = row.
DIRS = (
    ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)),   # even column
    ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)),     # odd column
)
NEIGHBOURS_COUNT = 6


def f32(x):
    """Round a Python float to IEEE-754 binary32 (C# float)."""
    return struct.unpack('<f', struct.pack('<f', x))[0]


def wrap16(v):
    """C# unchecked (short) cast."""
    return ((v + 0x8000) & 0xFFFF) - 0x8000


def i32wrap(v):
    """C# unchecked int32 arithmetic wrap."""
    return ((v + 0x80000000) & 0xFFFFFFFF) - 0x80000000


def c_div(a, b):
    """C# integer division: truncation toward zero."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


# ---------------------------------------------------------------------------
# map.hex reader (read-only, matches MapHexFile.Load for minor 0x0D..0x14)
# ---------------------------------------------------------------------------

class MapHex(object):
    def __init__(self, path):
        with open(path, 'rb') as fh:
            d = fh.read()
        self._d = d
        p = 0

        def i32():
            nonlocal p
            v = struct.unpack_from('<i', d, p)[0]
            p += 4
            return v

        def u32():
            nonlocal p
            v = struct.unpack_from('<I', d, p)[0]
            p += 4
            return v

        def s():
            nonlocal p
            n = i32()
            v = d[p:p + n].decode('ascii')
            p += n
            return v

        def sarr():
            return [s() for _ in range(i32())]

        def skip_iarr():
            nonlocal p
            n = i32()
            p += 4 * n

        self.major = i32()
        self.minor = i32()
        if self.minor >= 0x12:
            p += 8  # timestamp
        self.game = s()
        self.campaign = s()
        if self.game == 'phar' and self.minor == 0x14:
            raise ValueError('Pharaoh Dynasties combined-region maps are not supported')
        self.land_regions = sarr()
        self.sea_regions = sarr()
        for _ in range(4):          # ground types land/sea, climates, attritions
            sarr()
        if self.minor in (0x13, 0x14):
            sarr()                  # areas of interest
        if self.minor in (0x12, 0x14):
            for _ in range(i32()):  # unknown entries
                s()
                u32()
        skip_iarr()                 # land colours
        skip_iarr()                 # sea colours
        self.width = u32()
        self.height = u32()
        self.capacity = self.width * self.height
        if self.minor == 0x0D:
            raise ValueError('8-byte hex records (minor 0x0D) are not supported')

        # Per-hex arrays, decoded once.
        n = self.capacity
        self.region = array('i', bytes(4 * n))
        self.is_sea = bytearray(n)
        self.is_beach = bytearray(n)
        self.is_cliff = bytearray(n)
        self.is_passable = bytearray(n)
        self.town_slot = array('b', bytes(n))
        self.is_sprawl = bytearray(n)
        self.is_bridge = bytearray(n)
        self.trade_mask = bytearray(n)

        hs = p
        for idx in range(n):
            o = hs + 16 * idx
            b0 = d[o]
            low = b0 & 3
            self.is_sea[idx] = 1 if low == 1 else 0
            self.is_beach[idx] = 1 if low == 2 else 0
            self.is_cliff[idx] = 1 if low == 3 else 0
            self.region[idx] = ((d[o + 1] << 5) | (b0 >> 3)) - 1
            self.is_passable[idx] = 0 if (d[o + 2] & 0x08) else 1
            self.town_slot[idx] = (d[o + 2] >> 4) - 1
            self.is_sprawl[idx] = 1 if (d[o + 3] & 0x01) else 0
            self.is_bridge[idx] = 1 if (d[o + 3] & 0x80) else 0
            # TradeRouteMask = ((b5 & 0xF) << 2) | (b4 >> 6): the writer puts the
            # mask's low 2 bits into byte4's top bits and its high 4 bits into
            # byte5's low nibble (ReadHexData16 offsets are 1-based byte ordinals).
            self.trade_mask[idx] = ((d[o + 5] & 0x0F) << 2) | (d[o + 4] >> 6)

        self.crc_ok = (struct.unpack_from('<I', d, len(d) - 4)[0]
                       == (zlib.crc32(d[:-4]) & 0xFFFFFFFF))

    # -- hex-neighbour math (HexGridUtility.GetNeighbourIndexFast) ------------
    def neighbour(self, idx, direction):
        w = self.width
        col = idx % w
        dq, dr = DIRS[col & 1][direction]
        nc = col + dq
        if nc < 0 or nc >= w:
            return -1
        j = idx + dq + dr * w
        if j < 0 or j >= self.capacity:
            return -1
        return j

    def regions(self):
        return self.land_regions + self.sea_regions


# ---------------------------------------------------------------------------
# borders.pbd container (parse / write)
# ---------------------------------------------------------------------------

def parse_pbd(data):
    if len(data) < 12:
        raise ValueError('pbd too short')
    magic, = struct.unpack_from('<i', data, 0)
    if magic != PBD_MAGIC:
        raise ValueError('bad pbd magic %d (expected %d)' % (magic, PBD_MAGIC))
    p = 4
    name_count, = struct.unpack_from('<i', data, p)
    p += 4
    names = []
    for _ in range(name_count):
        l, = struct.unpack_from('<i', data, p)
        p += 4
        names.append(data[p:p + l].decode('ascii'))
        p += l
    dfc, = struct.unpack_from('<i', data, p)
    p += 4
    groups = []  # [(regFrom, [(regTo, [part, ...]), ...])]
    for _ in range(dfc):
        reg_from, pair_count = struct.unpack_from('<ii', data, p)
        p += 8
        pairs = []
        for _ in range(pair_count):
            reg_to, part_count = struct.unpack_from('<ii', data, p)
            p += 8
            parts = []
            for _ in range(part_count):
                cnt, = struct.unpack_from('<i', data, p)
                p += 4
                pts = []
                for _ in range(cnt):
                    x, y = struct.unpack_from('<hh', data, p)
                    p += 4
                    pts.append((x, y))
                parts.append(pts)
            pairs.append((reg_to, parts))
        groups.append((reg_from, pairs))
    if p != len(data) - 4:
        raise ValueError('pbd body length mismatch: consumed to %d, file %d' % (p, len(data)))
    crc_stored, = struct.unpack_from('<I', data, len(data) - 4)
    crc_calc = zlib.crc32(data[:-4]) & 0xFFFFFFFF
    return {'magic': magic, 'names': names, 'groups': groups,
            'crc_ok': crc_stored == crc_calc, 'crc': crc_stored}


def write_pbd(model):
    out = bytearray()
    out += struct.pack('<i', PBD_MAGIC)
    out += struct.pack('<i', len(model['names']))
    for name in model['names']:
        b = name.encode('ascii')
        out += struct.pack('<i', len(b))
        out += b
    groups = model['groups']
    out += struct.pack('<i', len(groups))
    for reg_from, pairs in groups:
        out += struct.pack('<ii', reg_from, len(pairs))
        for reg_to, parts in pairs:
            out += struct.pack('<ii', reg_to, len(parts))
            for pts in parts:
                out += struct.pack('<i', len(pts))
                for (x, y) in pts:
                    out += struct.pack('<hh', x, y)
    out += struct.pack('<I', zlib.crc32(bytes(out)) & 0xFFFFFFFF)
    return bytes(out)


def pbd_stats(model, map_hex=None):
    groups = parts = points = 0
    xs = []
    ys = []
    for reg_from, pairs in model['groups']:
        groups += len(pairs)
        for reg_to, plist in pairs:
            parts += len(plist)
            for pts in plist:
                points += len(pts)
                for (x, y) in pts:
                    xs.append(x)
                    ys.append(y)
    lines = []
    lines.append('magic: %d (0x%08x)' % (model['magic'], model['magic'] & 0xFFFFFFFF))
    lines.append('region names: %d%s' % (
        len(model['names']),
        (' (land %d + sea %d)' % (len(map_hex.land_regions), len(map_hex.sea_regions)))
        if map_hex else ''))
    lines.append('first/last names: %s / %s' % (model['names'][0], model['names'][-1]))
    lines.append('distinctFromRegionCount: %d' % len(model['groups']))
    lines.append('groups (from-to pairs): %d' % groups)
    lines.append('parts (polylines): %d' % parts)
    lines.append('points: %d' % points)
    if xs:
        lines.append('point coord ranges: x %d..%d  y %d..%d' % (min(xs), max(xs), min(ys), max(ys)))
    lines.append('crc32: %s' % ('OK' if model['crc_ok'] else 'MISMATCH'))
    if map_hex is not None:
        kinds = region_kinds(map_hex)
        total = len(map_hex.land_regions) + len(map_hex.sea_regions)
        counts = {}
        for reg_from, pairs in model['groups']:
            for reg_to, plist in pairs:
                key = '%s-%s' % (kinds[reg_from] if 0 <= reg_from < total else '?',
                                 kinds[reg_to] if 0 <= reg_to < total else '?')
                counts[key] = counts.get(key, 0) + len(plist)
        lines.append('parts by region-kind pair: ' + ', '.join(
            '%s=%d' % kv for kv in sorted(counts.items())))
    return lines


# ---------------------------------------------------------------------------
# borders geometry generation (port of BordersExporter)
# ---------------------------------------------------------------------------

LAND, TI, SEA, MI = 0, 1, 2, 3

ATTILA_MATRIX = {
    (LAND, LAND): True, (LAND, TI): False, (LAND, SEA): False, (LAND, MI): False,
    (TI, LAND): False, (TI, TI): False, (TI, SEA): False, (TI, MI): False,
    (SEA, LAND): False, (SEA, TI): False, (SEA, SEA): True, (SEA, MI): True,
    (MI, LAND): False, (MI, TI): False, (MI, SEA): False, (MI, MI): False,
}

ATTILA_NOSEASEA_MATRIX = dict(ATTILA_MATRIX)
ATTILA_NOSEASEA_MATRIX[(SEA, SEA)] = False

MATRICES = {
    'attila': ATTILA_MATRIX,
    'attila-noseasea': ATTILA_NOSEASEA_MATRIX,
    'all': {(a, b): True for a in (LAND, TI, SEA, MI) for b in (LAND, TI, SEA, MI)},
    'none': {(a, b): False for a in (LAND, TI, SEA, MI) for b in (LAND, TI, SEA, MI)},
}


def region_kinds(map_hex):
    """FilterBorders classification: sprawl-carrying land = Land, sprawl-less land = TI,
    sprawl-carrying sea = Sea, sprawl-less sea = MI."""
    total = len(map_hex.land_regions) + len(map_hex.sea_regions)
    has_sprawl = [False] * total
    is_sea_region = [False] * total
    region = map_hex.region
    for idx in range(map_hex.capacity):
        rid = region[idx]
        if 0 <= rid < total:
            if map_hex.is_sprawl[idx]:
                has_sprawl[rid] = True
            if map_hex.is_sea[idx]:
                is_sea_region[rid] = True
    kinds = []
    for rid in range(total):
        kinds.append((SEA if has_sprawl[rid] else MI) if is_sea_region[rid]
                     else (LAND if has_sprawl[rid] else TI))
    return kinds


class BorderPart(object):
    __slots__ = ('reg_from', 'reg_to', 'points')

    def __init__(self, reg_from, reg_to):
        self.reg_from = reg_from
        self.reg_to = reg_to
        self.points = []


class BordersGenerator(object):
    def __init__(self, map_hex, matrix, log=None):
        self.map = map_hex
        self.matrix = matrix
        self.log = log or (lambda msg: None)
        self.width = map_hex.width
        self.capacity = map_hex.capacity
        self.region = map_hex.region
        self.borders = []
        self.used = [None] * self.capacity
        self.is_border = bytearray(self.capacity)

    # BordersExporter.GenerateRegionEdges
    def generate_region_edges(self):
        region = self.region
        is_border = self.is_border
        for idx in range(self.capacity):
            rid = region[idx]
            border = False
            for d in range(NEIGHBOURS_COUNT):
                n = self.map.neighbour(idx, d)
                if n >= 0 and region[n] != rid:
                    border = True
                    break
            is_border[idx] = 1 if border else 0

    # BordersExporter.GenerateBorders
    def generate_borders(self):
        region = self.region
        is_border = self.is_border
        for idx in range(self.capacity):
            if not is_border[idx]:
                continue
            adj_regions = set()
            adj_hexes = []
            for d in range(NEIGHBOURS_COUNT):
                n = self.map.neighbour(idx, d)
                if n >= 0 and region[n] != region[idx]:
                    adj_regions.add(region[n])
                    adj_hexes.append(n)
            if len(adj_regions) < 2:
                continue

            starting_points = []
            adj_set = set(adj_hexes)
            for cand in adj_hexes:
                for d in range(NEIGHBOURS_COUNT):
                    n = self.map.neighbour(cand, d)
                    if n >= 0 and region[cand] != region[n] and n in adj_set:
                        starting_points.append(cand)
            for sp in starting_points:
                got = self.used[sp]
                if got is not None and idx in got:
                    continue
                self._calculate_border(sp, idx)

        # Circular borders
        for idx in range(self.capacity):
            if not is_border[idx] or self.used[idx] is not None:
                continue
            neighbour = -1
            for d in range(NEIGHBOURS_COUNT):
                n = self.map.neighbour(idx, d)
                if n >= 0 and region[n] != region[idx]:
                    neighbour = n
                    break
            if neighbour < 0:
                continue
            self._calculate_border(idx, neighbour)

    def _neighbours_split(self, hex_idx, region1, region2):
        """GetNeighbours: hexes around hex_idx belonging to region1 / region2, in
        direction order."""
        reg1 = []
        reg2 = []
        region = self.region
        for d in range(NEIGHBOURS_COUNT):
            n = self.map.neighbour(hex_idx, d)
            if n < 0:
                continue
            rn = region[n]
            if rn == region1:
                reg1.append(n)
            elif rn == region2:
                reg2.append(n)
        return reg1, reg2

    # BordersExporter.CalculateBorder — the hex-boundary walk
    def _calculate_border(self, starting_point, first_complementary):
        region = self.region
        region_from = region[starting_point]
        region_to = region[first_complementary]
        part = BorderPart(region_from, region_to)
        comp = BorderPart(region_to, region_from)

        hex1 = starting_point
        hex2 = first_complementary
        prev1 = None
        prev2 = None

        points1 = part.points
        points2 = comp.points

        used = self.used
        steps_remaining = self.capacity * NEIGHBOURS_COUNT
        reached_end = False

        while not reached_end:
            steps_remaining -= 1
            if steps_remaining < 0:
                self.log('borders walk between regions %d and %d failed to close; '
                         'exported parts for this pair are incomplete'
                         % (region_from, region_to))
                break

            h1r1, h1r2 = self._neighbours_split(hex1, region[hex1], region[hex2])
            h2r1, h2r2 = self._neighbours_split(hex2, region[hex1], region[hex2])

            set2r1 = set(h2r1)
            shared1 = [h for h in h1r1 if h in set2r1]
            if prev1 is not None and prev1 in shared1:
                shared1.remove(prev1)

            if used[hex1] is None:
                used[hex1] = []
            used[hex1].append(hex2)
            if used[hex2] is None:
                used[hex2] = []
            used[hex2].append(hex1)

            if points1 and points2 and points1[0] == hex1 and points2[0] == hex2:
                if points1[-1] == hex1 and len(points1) > 1:
                    points1.pop()
                if points2[-1] == hex2 and len(points2) > 1:
                    points2.pop()
                reached_end = True
            elif not shared1:
                set2r2 = set(h2r2)
                shared2 = [h for h in h1r2 if h in set2r2]
                if prev2 is not None and prev2 in shared2:
                    shared2.remove(prev2)

                points2.append(hex2)
                if shared2:
                    if len(used[hex1]) > 5:
                        if len(set(used[hex1])) == 6:
                            # end of a circular border part around a single hex
                            points1.append(hex1)
                            break
                    prev2 = hex2
                    hex2 = shared2[0]
                else:
                    points1.append(hex1)
                    reached_end = True
            else:
                points1.append(hex1)
                prev2 = hex1
                hex1 = hex2
                prev1 = prev2
                hex2 = shared1[0]
                points1, points2 = points2, points1

        self._determine_facing(part, comp)
        if len(part.points) > 1:
            self.borders.append(part)
        if len(comp.points) > 1:
            self.borders.append(comp)

    # BordersExporter.DetermineFacing
    def _determine_facing(self, part1, part2):
        width = self.width

        def xy(idx):
            return idx % width, idx // width

        p1 = part1.points
        p2 = part2.points
        distance_a = 0.0
        distance_b = 0.0
        if len(p1) == 1:
            if len(p2) == 1:
                return
            x1, y1 = xy(p1[0])
            ax, ay = xy(p2[0])
            bx, by = xy(p2[1])
            vx, vy = ax - bx, ay - by
            rx, ry = vy, -vx
            px, py = ax + 5 * rx, ay + 5 * ry
            distance_a = math.sqrt((x1 - px) ** 2 + (y1 - py) ** 2)
            rx, ry = -rx, -ry
            px, py = bx + 5 * rx, by + 5 * ry
            distance_b = math.sqrt((x1 - px) ** 2 + (y1 - py) ** 2)
        elif len(p2) == 1:
            x2, y2 = xy(p2[0])
            ax, ay = xy(p1[0])
            bx, by = xy(p1[1])
            vx, vy = ax - bx, ay - by
            rx, ry = vy, -vx
            px, py = ax + 5 * rx, ay + 5 * ry
            distance_a = math.sqrt((px - x2) ** 2 + (py - y2) ** 2)
            rx, ry = -rx, -ry
            px, py = bx + 5 * rx, by + 5 * ry
            distance_b = math.sqrt((px - x2) ** 2 + (py - y2) ** 2)
        else:
            a0x, a0y = xy(p1[0])
            a1x, a1y = xy(p1[1])
            b0x, b0y = xy(p2[0])
            b1x, b1y = xy(p2[1])
            v1x, v1y = a1x - a0x, a1y - a0y
            r1x, r1y = v1y, -v1x
            pax, pay = a1x + 5 * r1x, a1y + 5 * r1y
            v2x, v2y = b0x - b1x, b0y - b1y
            r2x, r2y = v2y, -v2x
            pbx, pby = b0x + 5 * r2x, b0y + 5 * r2y
            distance_a = math.sqrt((pax - pbx) ** 2 + (pay - pby) ** 2)
            r1x, r1y = -r1x, -r1y
            pax, pay = a0x + 5 * r1x, a0y + 5 * r1y
            r2x, r2y = -r2x, -r2y
            pbx, pby = b1x + 5 * r2x, b1y + 5 * r2y
            distance_b = math.sqrt((pax - pbx) ** 2 + (pay - pby) ** 2)

        if distance_a > distance_b:
            p2.reverse()
        else:
            p1.reverse()

    # BordersExporter.FilterBorders
    def filter_borders(self):
        kinds = region_kinds(self.map)
        matrix = self.matrix
        kept = []
        skipped = 0
        for part in self.borders:
            if not (0 <= part.reg_from < len(kinds)) or not (0 <= part.reg_to < len(kinds)):
                skipped += 1
                continue
            if matrix[(kinds[part.reg_from], kinds[part.reg_to])]:
                kept.append(part)
        if skipped:
            self.log('filter_borders: skipped %d part(s) with region index outside '
                     'the region list' % skipped)
        self.borders = kept

    def export(self):
        self.generate_region_edges()
        self.generate_borders()
        self.filter_borders()
        # OrderBy(regFrom).ThenBy(regTo) — stable
        self.borders.sort(key=lambda bp: (bp.reg_from, bp.reg_to))
        groups = []
        for bp in self.borders:
            if not groups or groups[-1][0] != bp.reg_from:
                groups.append((bp.reg_from, []))
            pairs = groups[-1][1]
            if not pairs or pairs[-1][0] != bp.reg_to:
                pairs.append((bp.reg_to, []))
            width = self.width
            pairs[-1][1].append([(idx % width, idx // width) for idx in bp.points])
        names = self.map.land_regions + self.map.sea_regions
        return {'magic': PBD_MAGIC, 'names': names, 'groups': groups, 'crc_ok': True}


# ---------------------------------------------------------------------------
# trade_routes.ptd container (parse / write)
# ---------------------------------------------------------------------------

def parse_ptd(data):
    if data[:8] != PTD_MAGIC:
        raise ValueError('bad ptd magic %s' % data[:8].hex())
    version, = struct.unpack_from('<I', data, 8)
    if version != PTD_VERSION:
        raise ValueError('unsupported ptd version %d' % version)
    p = 12
    n, = struct.unpack_from('<I', data, p)
    p += 4
    names = []
    for _ in range(n):
        l, = struct.unpack_from('<I', data, p)
        p += 4
        names.append(data[p:p + l].decode('ascii'))
        p += l
    ns, = struct.unpack_from('<I', data, p)
    p += 4
    splines = []
    for _ in range(ns):
        flags = (data[p], data[p + 1], data[p + 2], data[p + 3])
        for f in flags:
            if f not in (0, 1):
                raise ValueError('non-boolean spline flag byte %d' % f)
        p += 4
        cc, = struct.unpack_from('<I', data, p)
        p += 4
        curves = []
        for _ in range(cc):
            curves.append(struct.unpack_from('<HHhhhhHH', data, p))
            p += 16
        splines.append((flags, curves))

    def read_routes():
        nonlocal p
        cnt, = struct.unpack_from('<I', data, p)
        p += 4
        routes = []
        for _ in range(cnt):
            src, dst, rc = struct.unpack_from('<III', data, p)
            p += 12
            refs = list(struct.unpack_from('<%dI' % rc, data, p))
            p += 4 * rc
            routes.append((src, dst, refs))
        return routes

    land_routes = read_routes()
    sea_routes = read_routes()
    if p != len(data) - 4:
        raise ValueError('ptd body length mismatch: consumed to %d, file %d' % (p, len(data)))
    crc_stored, = struct.unpack_from('<I', data, len(data) - 4)
    crc_calc = zlib.crc32(data[:-4]) & 0xFFFFFFFF
    return {'version': version, 'names': names, 'splines': splines,
            'land_routes': land_routes, 'sea_routes': sea_routes,
            'crc_ok': crc_stored == crc_calc, 'crc': crc_stored}


def write_ptd(model):
    out = bytearray()
    out += PTD_MAGIC
    out += struct.pack('<I', PTD_VERSION)
    out += struct.pack('<I', len(model['names']))
    for name in model['names']:
        b = name.encode('ascii')
        out += struct.pack('<I', len(b))
        out += b
    out += struct.pack('<I', len(model['splines']))
    for flags, curves in model['splines']:
        out += bytes(flags)
        out += struct.pack('<I', len(curves))
        for c in curves:
            out += struct.pack('<HHhhhhHH', *c)
    for key in ('land_routes', 'sea_routes'):
        out += struct.pack('<I', len(model[key]))
        for src, dst, refs in model[key]:
            out += struct.pack('<III', src, dst, len(refs))
            for r in refs:
                out += struct.pack('<I', r)
    out += struct.pack('<I', zlib.crc32(bytes(out)) & 0xFFFFFFFF)
    return bytes(out)


def ptd_stats(model, limit=12):
    splines = model['splines']
    curves = sum(len(c) for _, c in splines)
    land = model['land_routes']
    sea = model['sea_routes']
    refs = sum(len(r[2]) for r in land) + sum(len(r[2]) for r in sea)
    empty = sum(1 for r in land + sea if not r[2])
    reversed_refs = sum(1 for r in land + sea for x in r[2] if x & 1)
    max_ref = max((x for r in land + sea for x in r[2]), default=-1)
    bad_ref = sum(1 for r in land + sea for x in r[2] if (x >> 1) >= len(splines))
    anchors = [c for _, cs in splines for c in cs]
    flag_dist = {}
    for flags, _ in splines:
        flag_dist[flags] = flag_dist.get(flags, 0) + 1
    lines = []
    lines.append('magic/version: %s / v%d' % (PTD_MAGIC.hex(), model['version']))
    lines.append('land region names: %d (first %s, last %s)'
                 % (len(model['names']), model['names'][0], model['names'][-1]))
    lines.append('splines: %d   total curves: %d' % (len(splines), curves))
    lines.append('land routes: %d   sea routes: %d   total refs: %d   empty routes: %d'
                 % (len(land), len(sea), refs, empty))
    lines.append('crc32: %s' % ('OK' if model['crc_ok'] else 'MISMATCH'))
    if bad_ref:
        lines.append('INVALID refs: %d point past the spline table' % bad_ref)
    else:
        lines.append('ref validity: all %d refs index splines 0..%d (max used %d)'
                     % (refs, len(splines) - 1, max_ref >> 1))
    lines.append('refs walking a spline backwards (bit0=1): %d' % reversed_refs)
    lines.append('spline flag tuples (isLand,isLandBridge,termStart,termEnd):')
    for flags, cnt in sorted(flag_dist.items(), key=lambda kv: -kv[1])[:6]:
        lines.append('  %s : %d' % (flags, cnt))
    if anchors:
        sxs = [c[0] for c in anchors]
        sys_ = [c[1] for c in anchors]
        exs = [c[6] for c in anchors]
        eys = [c[7] for c in anchors]
        cs = [max(abs(c[2]), abs(c[3]), abs(c[4]), abs(c[5])) for c in anchors]
        lines.append('curve anchors: start x %d..%d y %d..%d   end x %d..%d y %d..%d'
                     % (min(sxs), max(sxs), min(sys_), max(sys_),
                        min(exs), max(exs), min(eys), max(eys)))
        lines.append('control offsets |max| = %d (hundredths units)' % max(cs))
    lines.append('first land routes:')
    for src, dst, r in land[:limit]:
        lines.append('  %d -> %d  %d refs %s' % (src, dst, len(r), r[:6]))
    lines.append('first sea routes:')
    for src, dst, r in sea[:limit]:
        lines.append('  %d -> %d  %d refs %s' % (src, dst, len(r), r[:6]))
    return lines


# ---------------------------------------------------------------------------
# trade network generation (port of TradeGridBuilder -> ConnectivityScanner ->
# RoutePlanner/PathSearcher -> PathSegmenter/CurveFitter/SplinePool -> writer)
# ---------------------------------------------------------------------------

MAIN_SLOT = 0
PORT_SLOT = 1


class TradeGrid(object):
    """TradeGridBuilder.FromMap: the eight attributes the exporter reads."""

    def __init__(self, map_hex):
        self.width = map_hex.width
        self.height = map_hex.height
        self.count = map_hex.capacity
        self.region_index = map_hex.region
        self.is_sea = map_hex.is_sea
        # IsInland = IsLand && !IsCoast, IsCoast = IsCliff || IsBeach
        self.is_inland = bytearray(
            1 if (not map_hex.is_sea[i] and not map_hex.is_cliff[i] and not map_hex.is_beach[i])
            else 0 for i in range(map_hex.capacity))
        self.is_passable = map_hex.is_passable
        self.is_bridge = map_hex.is_bridge
        self.town_slot = map_hex.town_slot
        self.trade_mask = map_hex.trade_mask

    def neighbour(self, index, direction):
        w = self.width
        col = index % w
        dq, dr = DIRS[col & 1][direction]
        nc = col + dq
        if nc < 0 or nc >= w:
            return -1
        j = index + dq + dr * w
        if j < 0 or j >= self.count:
            return -1
        return j

    def fill_neighbours(self, index, buffer):
        for d in range(NEIGHBOURS_COUNT):
            buffer[d] = self.neighbour(index, d)

    def trade_edges_meet(self, index, neighbour):
        nm = self.trade_mask[neighbour]
        rotated = ((nm & 0x07) << 3) | (nm >> 3)
        return (rotated & self.trade_mask[index]) != 0

    def centre(self, index):
        col = index % self.width
        row = index // self.width
        return col * 6 + 4, (row * 2 + (col & 1)) * 4 + 4


class LandDomain(object):
    is_land = True

    def contains(self, grid, hex_idx):
        return bool(grid.is_inland[hex_idx])

    def terminates(self, grid, hex_idx):
        if grid.town_slot[hex_idx] == MAIN_SLOT:
            return True
        return bool(grid.is_sea[hex_idx]) and not grid.is_bridge[hex_idx]


class SeaDomain(object):
    is_land = False

    def contains(self, grid, hex_idx):
        return bool(grid.is_sea[hex_idx])

    def terminates(self, grid, hex_idx):
        if grid.town_slot[hex_idx] == PORT_SLOT:
            return True
        return bool(grid.is_inland[hex_idx])


LAND_DOMAIN = LandDomain()
SEA_DOMAIN = SeaDomain()


class TradeConnectivity(object):
    def __init__(self, has_settlement, endpoints, land_borders, sea_body_regions):
        self._has_settlement = has_settlement
        self._endpoints = endpoints
        self._land_borders = land_borders
        self._sea_body_regions = sea_body_regions

    @property
    def region_slot_count(self):
        return len(self._has_settlement)

    @property
    def sea_body_count(self):
        return len(self._sea_body_regions)

    def has_settlement(self, region):
        return self._has_settlement[region + 1]

    def endpoints(self, region):
        return self._endpoints[region + 1]

    def land_borders(self, region):
        return self._land_borders[region + 1]

    def sea_body_regions(self, sea_body):
        return self._sea_body_regions[sea_body]


class ConnectivityScanner(object):
    def __init__(self, grid, region_slot_count):
        self._grid = grid
        self._has_settlement = [False] * region_slot_count
        self._endpoints = [[] for _ in range(region_slot_count)]
        self._land_borders = [[] for _ in range(region_slot_count)]
        self._sea_body_regions = []
        self._sea_body_of = [-1] * grid.count
        self._bridge_visited = bytearray(grid.count)
        # Shared on purpose, mirroring ConnectivityScanner._neighbours: a sea
        # flood fill triggered mid-walk overwrites the buffer the coastal-port
        # walk is still iterating over, which changes which region/body pairs
        # get recorded.
        self._neighbours = [-1] * NEIGHBOURS_COUNT

    def scan(self):
        self._find_settlements()
        self._scan_hexes()
        self._sort_adjacency()
        return TradeConnectivity(self._has_settlement, self._endpoints,
                                 self._land_borders, self._sea_body_regions)

    def _find_settlements(self):
        grid = self._grid
        town_slot = grid.town_slot
        region = grid.region_index
        has = self._has_settlement
        for idx in range(grid.count):
            if town_slot[idx] == MAIN_SLOT:
                has[region[idx] + 1] = True

    def _scan_hexes(self):
        grid = self._grid
        for idx in range(grid.count):
            self._register_endpoints(idx)
            self._register_domain(idx)
            if grid.is_bridge[idx] and not self._bridge_visited[idx]:
                self._register_bridge_group(idx)

    def _register_endpoints(self, index):
        grid = self._grid
        if grid.trade_mask[index] == 0:
            return
        is_sea = grid.is_sea[index]
        is_land_start = grid.is_inland[index] and grid.town_slot[index] == MAIN_SLOT
        is_sea_start = is_sea and grid.town_slot[index] == PORT_SLOT
        if not is_land_start and not is_sea_start:
            return
        owner = grid.region_index[index] if is_land_start else self._owning_port_region(index)
        excluded = MAIN_SLOT if is_land_start else PORT_SLOT
        lst = self._endpoints[owner + 1]
        for d in range(NEIGHBOURS_COUNT):
            nb = grid.neighbour(index, d)
            if nb < 0:
                continue
            if grid.town_slot[nb] == excluded:
                continue
            if not grid.trade_edges_meet(index, nb):
                continue
            if nb not in lst:
                lst.append(nb)

    def _owning_port_region(self, index):
        grid = self._grid
        owner = -1
        for d in range(NEIGHBOURS_COUNT):
            nb = grid.neighbour(index, d)
            if nb < 0:
                continue
            if grid.town_slot[nb] == PORT_SLOT and not grid.is_sea[nb]:
                owner = grid.region_index[nb]
        return owner

    def _register_domain(self, index):
        grid = self._grid
        region = grid.region_index[index]
        if grid.is_inland[index] and self._has_settlement[region + 1]:
            if grid.is_passable[index]:
                self._register_land_borders(index, region)
        elif grid.is_sea[index]:
            if self._sea_body_of[index] < 0:
                self._flood_fill_sea_body(index)
        elif grid.town_slot[index] == PORT_SLOT:
            self._register_sea_borders(index, region)

    def _register_land_borders(self, index, region):
        grid = self._grid
        for d in range(NEIGHBOURS_COUNT):
            nb = grid.neighbour(index, d)
            if nb < 0 or grid.is_sea[nb] or not grid.is_passable[nb]:
                continue
            nb_region = grid.region_index[nb]
            if nb_region != region and self._has_settlement[nb_region + 1]:
                self._add_land_border(region, nb_region)

    def _register_sea_borders(self, index, region):
        grid = self._grid
        grid.fill_neighbours(index, self._neighbours)
        for d in range(NEIGHBOURS_COUNT):
            neighbour = self._neighbours[d]  # may have been overwritten by a fill
            if neighbour < 0 or not grid.is_sea[neighbour]:
                continue
            if self._sea_body_of[neighbour] < 0:
                self._flood_fill_sea_body(neighbour)
            self._sea_body_regions[self._sea_body_of[neighbour]].append(region)

    def _flood_fill_sea_body(self, seed):
        grid = self._grid
        sea_body = len(self._sea_body_regions)
        self._sea_body_regions.append([])
        stack = [seed]
        sea_body_of = self._sea_body_of
        neighbours = self._neighbours
        is_sea = grid.is_sea
        while stack:
            hex_idx = stack.pop()  # claimed when popped, not when pushed
            sea_body_of[hex_idx] = sea_body
            grid.fill_neighbours(hex_idx, neighbours)
            for d in range(NEIGHBOURS_COUNT):
                nb = neighbours[d]
                if nb >= 0 and is_sea[nb] and sea_body_of[nb] < 0:
                    stack.append(nb)

    def _register_bridge_group(self, seed):
        grid = self._grid
        bridge_group = [seed]
        bridge_regions = []
        self._bridge_visited[seed] = 1
        position = 0
        while position < len(bridge_group):
            hex_idx = bridge_group[position]
            for d in range(NEIGHBOURS_COUNT):
                nb = grid.neighbour(hex_idx, d)
                if nb < 0:
                    continue
                if grid.is_bridge[nb] and not self._bridge_visited[nb]:
                    self._bridge_visited[nb] = 1
                    bridge_group.append(nb)
                if not grid.is_sea[nb]:
                    region = grid.region_index[nb]
                    if region not in bridge_regions:
                        bridge_regions.append(region)
            position += 1
        for i in range(len(bridge_regions)):
            for j in range(i + 1, len(bridge_regions)):
                self._add_land_border(bridge_regions[i], bridge_regions[j])

    def _add_land_border(self, first, second):
        if first < second:
            key, value = first, second
        else:
            key, value = second, first
        self._land_borders[key + 1].append(value)

    def _sort_adjacency(self):
        for lst in self._land_borders:
            self._sort_distinct(lst)
        for lst in self._sea_body_regions:
            self._sort_distinct(lst)

    @staticmethod
    def _sort_distinct(values):
        if len(values) <= 1:
            return
        values.sort()
        dedup = []
        for v in values:
            if not dedup or v != dedup[-1]:
                dedup.append(v)
        values[:] = dedup


class RouteCandidate(object):
    __slots__ = ('destination_region', 'endpoints', 'endpoint_set', 'path')

    def __init__(self, destination_region, endpoints):
        self.destination_region = destination_region
        self.endpoints = endpoints
        self.endpoint_set = set(endpoints)
        self.path = None


class PathSearcher(object):
    def __init__(self, grid):
        self._grid = grid
        self._visited = bytearray(grid.count)
        self._visited_log = []

    def resolve(self, domain, source_endpoints, candidates):
        for endpoint in source_endpoints:
            if domain.contains(self._grid, endpoint):
                self._search(domain, endpoint, candidates)

    def _search(self, domain, start_endpoint, candidates):
        grid = self._grid
        self._clear_visited()
        node_hex = []
        node_parent = []
        node_depth = []
        frontier = []

        def add_node(hex_idx, parent, depth):
            node_hex.append(hex_idx)
            node_parent.append(parent)
            node_depth.append(depth)
            return len(node_hex) - 1

        frontier.append(add_node(start_endpoint, -1, 1))

        while frontier:
            level_count = len(frontier)
            position = 0
            while position < level_count:
                node = frontier[position]
                tail = node_hex[node]
                self._mark_visited(tail)
                drop = (domain.terminates(grid, tail)
                        or not self._offer(node, tail, candidates, node_depth, node_hex, node_parent)
                        or not self._extend_and_fork(position, node, tail, node_depth,
                                                     node_hex, node_parent, frontier,
                                                     add_node))
                if drop:
                    frontier.pop(position)
                    level_count -= 1
                else:
                    position += 1

    def _offer(self, node, tail, candidates, node_depth, node_hex, node_parent):
        length = node_depth[node]
        can_improve = False
        for cand in candidates:
            if cand.path is not None and len(cand.path) <= length:
                continue
            if tail in cand.endpoint_set:
                cand.path = self._materialise_path(node, length, node_hex, node_parent)
                return False
            can_improve = True
        return can_improve

    def _extend_and_fork(self, position, node, tail, node_depth, node_hex,
                         node_parent, frontier, add_node):
        grid = self._grid
        mask = grid.trade_mask[tail]
        if mask == 0:
            return False
        depth = node_depth[node] + 1
        extended = -1
        w = grid.width
        count = grid.count
        trade_mask = grid.trade_mask
        visited = self._visited
        col = tail % w
        dirs = DIRS[col & 1]

        for direction in range(NEIGHBOURS_COUNT):
            bit = 1 << direction
            if not (mask & bit):
                continue
            dq, dr = dirs[direction]
            nc = col + dq
            if nc < 0 or nc >= w:
                neighbour = -1
            else:
                neighbour = tail + dq + dr * w
                if neighbour < 0 or neighbour >= count:
                    neighbour = -1
            mask &= ~bit
            if neighbour >= 0 and not visited[neighbour]:
                extended = add_node(neighbour, node, depth)
                frontier[position] = extended
                break
            if mask == 0:
                return False

        while mask:
            direction = 0
            m = mask
            while not (m & 1):
                m >>= 1
                direction += 1
            mask &= mask - 1
            dq, dr = dirs[direction]
            nc = col + dq
            if nc < 0 or nc >= w:
                continue
            neighbour = tail + dq + dr * w
            if neighbour < 0 or neighbour >= count:
                continue
            if not self._is_on_path(extended, neighbour, node_hex, node_parent):
                frontier.append(add_node(neighbour, node, depth))
        return True

    @staticmethod
    def _is_on_path(node, hex_idx, node_hex, node_parent):
        walk = node
        while walk >= 0:
            if node_hex[walk] == hex_idx:
                return True
            walk = node_parent[walk]
        return False

    @staticmethod
    def _materialise_path(node, length, node_hex, node_parent):
        path = [0] * length
        slot = length - 1
        walk = node
        while walk >= 0:
            path[slot] = node_hex[walk]
            walk = node_parent[walk]
            slot -= 1
        return path

    def _mark_visited(self, hex_idx):
        if self._visited[hex_idx]:
            return
        self._visited[hex_idx] = 1
        self._visited_log.append(hex_idx)

    def _clear_visited(self):
        for h in self._visited_log:
            self._visited[h] = 0
        self._visited_log = []


class RoutePlanner(object):
    def __init__(self, grid, connectivity):
        self._grid = grid
        self._conn = connectivity

    def plan(self):
        land_requests = self._build_land_requests()
        sea_requests = self._build_sea_requests()
        searcher = PathSearcher(self._grid)
        for domain, source, candidates in land_requests + sea_requests:
            searcher.resolve(domain, self._conn.endpoints(source), candidates)
        return (self._collect(land_requests), self._collect(sea_requests))

    def _build_land_requests(self):
        conn = self._conn
        requests = []
        for slot in range(conn.region_slot_count):
            source = slot - 1
            destinations = conn.land_borders(source)
            if not destinations:
                continue
            requests.append((LAND_DOMAIN, source,
                             [RouteCandidate(dest, conn.endpoints(dest))
                              for dest in destinations]))
        return requests

    def _build_sea_requests(self):
        conn = self._conn
        requests = []
        for body in range(conn.sea_body_count):
            regions = conn.sea_body_regions(body)
            for i in range(len(regions) - 1):
                requests.append((SEA_DOMAIN, regions[i],
                                 [RouteCandidate(regions[j], conn.endpoints(regions[j]))
                                  for j in range(i + 1, len(regions))]))
        return requests

    @staticmethod
    def _collect(requests):
        resolved = []
        unreachable = []
        for domain, source, candidates in requests:
            for cand in candidates:
                route = (source, cand.destination_region, cand.path)
                if cand.path is not None:
                    resolved.append(route)
                else:
                    unreachable.append(route)
        return resolved + unreachable


class RoutePiece(object):
    __slots__ = ('start_index', 'end_index', 'is_corner', 'is_land',
                 'is_land_bridge', 'terminates_at_start', 'terminates_at_end')

    def __init__(self, start_index, end_index, is_corner, is_land, is_land_bridge,
                 terminates_at_start, terminates_at_end):
        self.start_index = start_index
        self.end_index = end_index
        self.is_corner = is_corner
        self.is_land = is_land
        self.is_land_bridge = is_land_bridge
        self.terminates_at_start = terminates_at_start
        self.terminates_at_end = terminates_at_end


def popcount8(v):
    c = 0
    while v:
        v &= v - 1
        c += 1
    return c


class PathSegmenter(object):
    def __init__(self, grid):
        self._grid = grid

    def segment(self, path, domain, pieces):
        pieces.clear()
        grid = self._grid
        last = len(path) - 1
        span_start = 0
        nothing_emitted = True
        water = not domain.is_land

        for i in range(last + 1):
            next_is_water = (not grid.is_inland[path[i]]
                             or (i != last and not grid.is_inland[path[i + 1]]))
            if popcount8(grid.trade_mask[path[i]]) >= 3 or next_is_water != water:
                if i > span_start:
                    pieces.append(RoutePiece(span_start, i - 1, False, domain.is_land,
                                             domain.is_land and water, nothing_emitted,
                                             i == last))
                    nothing_emitted = False
                if i != 0 and i != last:
                    pieces.append(RoutePiece(i - 1, i + 1, True, domain.is_land,
                                             domain.is_land and water, nothing_emitted,
                                             False))
                    nothing_emitted = False
                span_start = i + 1
            water = next_is_water

        if span_start <= last:
            pieces.append(RoutePiece(span_start, last, False, domain.is_land,
                                     domain.is_land and water, nothing_emitted, True))


class CurveEndpoint(object):
    __slots__ = ('x', 'y', 'direction_x', 'direction_y', 'control_length')

    def __init__(self, x=0, y=0, direction_x=0, direction_y=0, control_length=0):
        self.x = x
        self.y = y
        self.direction_x = direction_x
        self.direction_y = direction_y
        self.control_length = control_length

    @property
    def control_x(self):
        return wrap16(self.direction_x * self.control_length)

    @property
    def control_y(self):
        return wrap16(self.direction_y * self.control_length)

    @property
    def length(self):
        return f32(math.sqrt(self.direction_x * self.direction_x
                             + self.direction_y * self.direction_y))


class Curve(object):
    __slots__ = ('start_x', 'start_y', 'start_control_x', 'start_control_y',
                 'end_control_x', 'end_control_y', 'end_x', 'end_y')

    def __init__(self, sx, sy, scx, scy, ecx, ecy, ex, ey):
        self.start_x = sx
        self.start_y = sy
        self.start_control_x = scx
        self.start_control_y = scy
        self.end_control_x = ecx
        self.end_control_y = ecy
        self.end_x = ex
        self.end_y = ey

    @property
    def first_control_x(self):
        return f32(f32(self.start_x) + f32(f32(self.start_control_x) / 100.0))

    @property
    def first_control_y(self):
        return f32(f32(self.start_y) + f32(f32(self.start_control_y) / 100.0))

    @property
    def second_control_x(self):
        return f32(f32(self.end_x) + f32(f32(self.end_control_x) / 100.0))

    @property
    def second_control_y(self):
        return f32(f32(self.end_y) + f32(f32(self.end_control_y) / 100.0))

    def evaluate(self, t):
        """Curve.Evaluate — float32 accumulation from the far anchor back."""
        t2 = f32(t * t)
        t3 = f32(t2 * t)
        d_w = t3
        c_w = f32(3.0 * f32(t2 - t3))
        b_w = f32(3.0 * f32(f32(t3 + t) - f32(2.0 * t2)))
        a_w = f32(f32(f32(3.0 * f32(t2 - t)) + 1.0) - t3)

        x = f32(d_w * self.end_x)
        x = f32(x + f32(c_w * self.second_control_x))
        x = f32(x + f32(b_w * self.first_control_x))
        x = f32(x + f32(a_w * self.start_x))

        y = f32(d_w * self.end_y)
        y = f32(y + f32(c_w * self.second_control_y))
        y = f32(y + f32(b_w * self.first_control_y))
        y = f32(y + f32(a_w * self.start_y))
        return x, y


EDGE_OFFSET_X = (0, 3, 3, 0, -3, -3)
EDGE_OFFSET_Y = (4, 2, -2, -4, -2, 2)
CONTROL_DIRECTION_X = (0, -30, -30, 0, 30, 30)
CONTROL_DIRECTION_Y = (-40, -20, 20, 40, 20, -20)
DEFAULT_CONTROL_LENGTH = 10
CORNER_CONTROL_LENGTH = 5


def hex_edge(grid, hex_idx, direction, control_length):
    cx, cy = grid.centre(hex_idx)
    ep = CurveEndpoint()
    ep.x = cx + EDGE_OFFSET_X[direction]
    ep.y = cy + EDGE_OFFSET_Y[direction]
    ep.direction_x = CONTROL_DIRECTION_X[direction]
    ep.direction_y = CONTROL_DIRECTION_Y[direction]
    ep.control_length = control_length
    return ep


def hex_edge_point(grid, hex_idx, direction):
    cx, cy = grid.centre(hex_idx)
    return cx + EDGE_OFFSET_X[direction], cy + EDGE_OFFSET_Y[direction]


def outbound_edge(grid, hex_idx, excluded, control_length):
    for d in range(NEIGHBOURS_COUNT):
        nb = grid.neighbour(hex_idx, d)
        if nb < 0 or nb == excluded:
            continue
        if grid.trade_edges_meet(hex_idx, nb):
            return hex_edge(grid, hex_idx, d, control_length)
    raise ValueError('hex %d has no outbound trade edge away from hex %d'
                     % (hex_idx, excluded))


def direction_facing(grid, hex_idx, neighbour):
    for d in range(NEIGHBOURS_COUNT):
        if grid.neighbour(hex_idx, d) == neighbour:
            return d
    raise ValueError('hex %d is not a neighbour of hex %d' % (neighbour, hex_idx))


def edge_facing(grid, hex_idx, neighbour, control_length):
    return hex_edge(grid, hex_idx, direction_facing(grid, hex_idx, neighbour),
                    control_length)


def build_curve(start, end):
    return Curve(start.x & 0xFFFF, start.y & 0xFFFF, start.control_x, start.control_y,
                 end.control_x, end.control_y, end.x & 0xFFFF, end.y & 0xFFFF)


class CurveFitter(object):
    DEVIATION_THRESHOLD = 100.0  # float32-exact constant

    def __init__(self, grid):
        self._grid = grid
        self._curves = []

    def fit(self, path, piece):
        del self._curves[:]
        if piece.is_corner:
            self._fit_corner(path, piece)
        elif piece.start_index == piece.end_index:
            self._fit_single_hex_span(path[piece.start_index])
        else:
            self._fit_span(path, piece.start_index, piece.end_index)
        return list(self._curves)

    def _fit_corner(self, path, piece):
        middle = path[piece.start_index + 1]
        start = edge_facing(self._grid, middle, path[piece.start_index],
                            CORNER_CONTROL_LENGTH)
        end = edge_facing(self._grid, middle, path[piece.end_index],
                          CORNER_CONTROL_LENGTH)
        self._curves.append(build_curve(start, end))

    def _fit_single_hex_span(self, hex_idx):
        grid = self._grid
        entry = (0, 0)
        exit_ = (0, 0)
        found = 0
        for d in range(NEIGHBOURS_COUNT):
            nb = grid.neighbour(hex_idx, d)
            if nb < 0 or not grid.trade_edges_meet(hex_idx, nb):
                continue
            if found == 0:
                entry = hex_edge_point(grid, hex_idx, d)
            else:
                exit_ = hex_edge_point(grid, hex_idx, d)
            found += 1
            if found == 2:
                break
        if found < 2:
            raise ValueError('hex %d carries a single-hex trade route span but has '
                             'fewer than two trade edges' % hex_idx)
        control_x = wrap16((exit_[0] - entry[0]) * 50)
        control_y = wrap16((exit_[1] - entry[1]) * 50)
        self._curves.append(Curve(entry[0] & 0xFFFF, entry[1] & 0xFFFF,
                                  control_x, control_y,
                                  wrap16(-control_x), wrap16(-control_y),
                                  exit_[0] & 0xFFFF, exit_[1] & 0xFFFF))

    def _fit_span(self, path, first, last):
        start = outbound_edge(self._grid, path[first], path[first + 1],
                              DEFAULT_CONTROL_LENGTH)
        end = outbound_edge(self._grid, path[last], path[last - 1],
                            DEFAULT_CONTROL_LENGTH)
        self._fit_range(path, first, last, start, end)

    def _fit_range(self, path, first, last, start, end):
        count = last - first + 1
        if count <= 2:
            self._curves.append(build_curve(start, end))
            return

        target = self._target_midpoint(path, first, count)
        trial = build_curve(start, end)

        midpoint_x = f32(f32(f32(f32(f32(trial.start_x)
                                      + f32(3.0 * trial.first_control_x))
                                    + f32(3.0 * trial.second_control_x))
                             + f32(trial.end_x)) / 8.0)
        midpoint_y = f32(f32(f32(f32(f32(trial.start_y)
                                      + f32(3.0 * trial.first_control_y))
                                    + f32(3.0 * trial.second_control_y))
                             + f32(trial.end_y)) / 8.0)

        start_dir_x = f32(f32(trial.start_control_x) / 100.0)
        start_dir_y = f32(f32(trial.start_control_y) / 100.0)
        end_dir_x = f32(f32(trial.end_control_x) / 100.0)
        end_dir_y = f32(f32(trial.end_control_y) / 100.0)

        diff_x = f32(target[0] - midpoint_x)
        diff_y = f32(target[1] - midpoint_y)

        numerator = f32(f32(start_dir_y * diff_x) - f32(start_dir_x * diff_y))
        denominator = f32(f32(start_dir_y * end_dir_x) - f32(start_dir_x * end_dir_y))

        if denominator != 0.0:
            along_end = f32(numerator / denominator)
            if start_dir_x != 0.0:
                along_start = f32(f32(diff_x - f32(end_dir_x * along_end)) / start_dir_x)
            elif start_dir_y != 0.0:
                along_start = f32(f32(diff_y - f32(end_dir_y * along_end)) / start_dir_y)
            else:
                self._final_check(path, first, last, trial, start, end)
                return

            if along_start < 0.0:
                along_start = 0.0
            if along_end < 0.0:
                along_end = 0.0
            along_start = f32(along_start * 10.0)
            along_end = f32(along_end * 10.0)

            chord = self._chord(trial)

            start.control_length = self._clamp_to_chord(
                f32(f32(f32(along_start * 8.0) / 3.0) + 10.5), chord, start.length)
            end.control_length = self._clamp_to_chord(
                f32(f32(f32(along_end * 8.0) / 3.0) + 10.5), chord, end.length)

            fitted = build_curve(start, end)
            deviation, worst_hex = self._worst_deviation(path, first, last, fitted)
            if deviation <= self.DEVIATION_THRESHOLD:
                self._curves.append(fitted)
            else:
                self._split(path, first, last, worst_hex, start, end)
            return

        straight_chord = self._chord(trial)
        start.control_length = self._at_least_minimum(
            f32(f32(straight_chord * 30.0) / start.length))
        end.control_length = self._at_least_minimum(
            f32(f32(straight_chord * 30.0) / end.length))
        self._final_check(path, first, last, build_curve(start, end), start, end)

    def _final_check(self, path, first, last, trial, start, end):
        deviation, worst_hex = self._worst_deviation(path, first, last, trial)
        if deviation >= self.DEVIATION_THRESHOLD:
            self._split(path, first, last, worst_hex, start, end)
        else:
            self._curves.append(trial)

    def _split(self, path, first, last, worst_hex, start, end):
        start.control_length = DEFAULT_CONTROL_LENGTH
        end.control_length = DEFAULT_CONTROL_LENGTH

        middle = first
        while path[middle] != worst_hex:
            middle += 1

        back = edge_facing(self._grid, path[middle], path[middle - 1],
                           DEFAULT_CONTROL_LENGTH)
        forward = edge_facing(self._grid, path[middle], path[middle + 1],
                              DEFAULT_CONTROL_LENGTH)

        tangent_x = c_div((forward.control_x - back.control_x) + 10, 20)
        tangent_y = c_div((forward.control_y - back.control_y) + 10, 20)

        cx, cy = self._grid.centre(path[middle])

        join = CurveEndpoint(cx, cy, tangent_x, tangent_y, DEFAULT_CONTROL_LENGTH)
        resume = CurveEndpoint(cx, cy, -tangent_x, -tangent_y, DEFAULT_CONTROL_LENGTH)

        self._fit_range(path, first, middle, start, join)
        self._fit_range(path, middle, last, resume, end)

    def _target_midpoint(self, path, first, count):
        if count & 1:
            return self._grid.centre(path[first + count // 2])
        bx, by = self._grid.centre(path[first + count // 2 - 1])
        ax, ay = self._grid.centre(path[first + count // 2])
        return (bx + ax) // 2, (by + ay) // 2

    def _worst_deviation(self, path, first, last, curve):
        worst_hex = path[first + 1]
        worst = 0.0
        for i in range(first + 1, last):
            deviation = self._deviation(path[i], curve)
            if deviation > worst:
                worst = deviation
                worst_hex = path[i]
        return worst, worst_hex

    def _deviation(self, hex_idx, curve):
        px, py = self._grid.centre(hex_idx)
        chord_x = curve.end_x - curve.start_x
        chord_y = curve.end_y - curve.start_y
        numerator = i32wrap(px * chord_x + py * chord_y
                            - (curve.start_x * chord_x + curve.start_y * chord_y))
        denominator = i32wrap(chord_x * chord_x + chord_y * chord_y)
        if denominator == 0:
            raise ValueError('a trade-route curve has coincident anchors')
        t = f32(f32(numerator) / f32(denominator))
        curve_x, curve_y = curve.evaluate(t)
        offset_x = f32(px - curve_x)
        offset_y = f32(py - curve_y)
        return f32(f32(offset_x * offset_x) + f32(offset_y * offset_y))

    @staticmethod
    def _chord(curve):
        dx = curve.end_x - curve.start_x
        dy = curve.end_y - curve.start_y
        return f32(math.sqrt(dx * dx + dy * dy))

    @staticmethod
    def _clamp_to_chord(value, chord, direction_length):
        lowest = f32(f32(chord * 20.0) / direction_length)
        highest = f32(f32(chord * 40.0) / direction_length)
        if value < lowest:
            value = lowest
        if value > highest:
            value = highest
        return int(value)  # C# (uint)float truncates toward zero

    @staticmethod
    def _at_least_minimum(value):
        return int(10.5 if value < 10.5 else value)


class SplinePool(object):
    def __init__(self):
        self.splines = []       # (flags tuple, curves)
        self._first_hexes = []
        self._by_end_hexes = {}

    def try_find(self, first_hex, last_hex):
        low, high = (first_hex, last_hex) if first_hex < last_hex else (last_hex, first_hex)
        return self._by_end_hexes.get((low << 32) | high, -1)

    def reference(self, index, first_hex):
        reversed_ = 0 if self._first_hexes[index] == first_hex else 1
        return (index << 1) | reversed_

    def add(self, first_hex, last_hex, piece, curves):
        index = len(self.splines)
        self.splines.append(((1 if piece.is_land else 0,
                              1 if piece.is_land_bridge else 0,
                              1 if piece.terminates_at_start else 0,
                              1 if piece.terminates_at_end else 0), curves))
        self._first_hexes.append(first_hex)
        low, high = (first_hex, last_hex) if first_hex < last_hex else (last_hex, first_hex)
        self._by_end_hexes[(low << 32) | high] = index
        return index << 1


class TradeRoutesGeometryBuilder(object):
    def __init__(self, grid):
        self._segmenter = PathSegmenter(grid)
        self._fitter = CurveFitter(grid)
        self._pool = SplinePool()
        self._pieces = []

    def build(self, land_routes, sea_routes):
        land = self._build_routes(land_routes, LAND_DOMAIN)
        sea = self._build_routes(sea_routes, SEA_DOMAIN)
        return self._pool.splines, land, sea

    def _build_routes(self, routes, domain):
        built = []
        for source, dest, path in routes:
            if path is None:
                built.append((source, dest, []))
                continue
            self._segmenter.segment(path, domain, self._pieces)
            refs = [self._reference_for(path, piece) for piece in self._pieces]
            built.append((source, dest, refs))
        return built

    def _reference_for(self, path, piece):
        first_hex = path[piece.start_index]
        last_hex = path[piece.end_index]
        existing = self._pool.try_find(first_hex, last_hex)
        if existing >= 0:
            return self._pool.reference(existing, first_hex)
        return self._pool.add(first_hex, last_hex, piece,
                              self._fitter.fit(path, piece))


def generate_ptd_model(map_hex, log=lambda msg: None):
    grid = TradeGrid(map_hex)
    region_slots = len(map_hex.land_regions) + len(map_hex.sea_regions) + 1
    connectivity = ConnectivityScanner(grid, region_slots).scan()
    planner = RoutePlanner(grid, connectivity)
    land_routes, sea_routes = planner.plan()
    geometry = TradeRoutesGeometryBuilder(grid)
    splines, land, sea = geometry.build(land_routes, sea_routes)
    log('trade network: %d land routes, %d sea routes, %d splines over %d sea bodies'
        % (len(land), len(sea), len(splines), connectivity.sea_body_count))
    # writer packs curves as 8 x u16 raw fields
    def pack_curve(c):
        return (c.start_x & 0xFFFF, c.start_y & 0xFFFF, c.start_control_x,
                c.start_control_y, c.end_control_x, c.end_control_y,
                c.end_x & 0xFFFF, c.end_y & 0xFFFF)
    packed = [(flags, [pack_curve(c) for c in curves]) for flags, curves in splines]
    return {'version': PTD_VERSION, 'names': list(map_hex.land_regions),
            'splines': packed, 'land_routes': land, 'sea_routes': sea,
            'crc_ok': True}


# ---------------------------------------------------------------------------
# compare helpers
# ---------------------------------------------------------------------------

def compare_pbd(a_path, b_path, map_hex=None):
    ma = parse_pbd(open(a_path, 'rb').read())
    mb = parse_pbd(open(b_path, 'rb').read())
    lines = []
    lines.append('names: %s' % ('identical' if ma['names'] == mb['names'] else 'DIFFER'))
    ga = {(f, t): parts for f, pairs in ma['groups'] for t, parts in pairs}
    gb = {(f, t): parts for f, pairs in mb['groups'] for t, parts in pairs}
    lines.append('groups: A=%d B=%d' % (len(ga), len(gb)))

    def rname(rid):
        if map_hex:
            regs = map_hex.regions()
            return regs[rid] if 0 <= rid < len(regs) else '?%d' % rid
        return str(rid)

    only_a = sorted(set(ga) - set(gb))
    only_b = sorted(set(gb) - set(ga))
    for key in only_a:
        lines.append('  only in A: %d->%d (%s -> %s) parts=%d pts=%s'
                     % (key[0], key[1], rname(key[0]), rname(key[1]),
                        len(ga[key]), [len(p) for p in ga[key]]))
    for key in only_b:
        lines.append('  only in B: %d->%d (%s -> %s) parts=%d pts=%s'
                     % (key[0], key[1], rname(key[0]), rname(key[1]),
                        len(gb[key]), [len(p) for p in gb[key]]))
    diff_pts = 0
    same_pts = 0
    for key in sorted(set(ga) & set(gb)):
        if ga[key] == gb[key]:
            same_pts += 1
        else:
            diff_pts += 1
            lines.append('  differs:   %d->%d (%s -> %s) A parts=%d pts=%s | B parts=%d pts=%s'
                         % (key[0], key[1], rname(key[0]), rname(key[1]),
                            len(ga[key]), [len(p) for p in ga[key]],
                            len(gb[key]), [len(p) for p in gb[key]]))
    lines.append('common groups: %d identical, %d with differing part/point lists'
                 % (same_pts, diff_pts))
    return lines


def compare_ptd(a_path, b_path):
    da = open(a_path, 'rb').read()
    db = open(b_path, 'rb').read()
    ma = parse_ptd(da)
    mb = parse_ptd(db)
    lines = []
    lines.append('sizes: A=%d B=%d' % (len(da), len(db)))
    if da == db:
        lines.append('bytes: IDENTICAL')
        return lines
    off = next(i for i in range(min(len(da), len(db))) if da[i] != db[i])
    lines.append('bytes: differ first at offset %d (0x%x)' % (off, off))
    lines.append('names: %s' % ('identical' if ma['names'] == mb['names'] else 'DIFFER '
                                '(%d vs %d)' % (len(ma['names']), len(mb['names']))))
    lines.append('splines: A=%d B=%d' % (len(ma['splines']), len(mb['splines'])))
    n = min(len(ma['splines']), len(mb['splines']))
    spline_diff = [i for i in range(n) if ma['splines'][i] != mb['splines'][i]]
    lines.append('spline content: %d of %d common differ%s'
                 % (len(spline_diff), n, (' (first at %d)' % spline_diff[0]) if spline_diff else ''))
    for label, key in (('land', 'land_routes'), ('sea', 'sea_routes')):
        ra = {(s, d): refs for s, d, refs in ma[key]}
        rb = {(s, d): refs for s, d, refs in mb[key]}
        lines.append('%s routes: A=%d B=%d; only-A=%d only-B=%d both-diff=%d'
                     % (label, len(ra), len(rb), len(set(ra) - set(rb)),
                        len(set(rb) - set(ra)),
                        sum(1 for k in set(ra) & set(rb) if ra[k] != rb[k])))
    return lines


def sha256(data):
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_parse_pbd(args):
    data = open(args.file, 'rb').read()
    model = parse_pbd(data)
    map_hex = MapHex(args.map) if args.map else None
    for line in pbd_stats(model, map_hex):
        print(line)
    print('sha256: %s (%d bytes)' % (sha256(data), len(data)))
    return 0 if model['crc_ok'] else 1


def cmd_roundtrip_pbd(args):
    data = open(args.file, 'rb').read()
    model = parse_pbd(data)
    out = write_pbd(model)
    if args.output:
        with open(args.output, 'wb') as fh:
            fh.write(out)
    ok = out == data
    print('original : %d bytes sha256 %s' % (len(data), sha256(data)))
    print('rewritten: %d bytes sha256 %s' % (len(out), sha256(out)))
    print('roundtrip: %s' % ('BYTE-IDENTICAL' if ok else 'MISMATCH'))
    if not ok:
        off = next(i for i in range(min(len(data), len(out)))
                   if data[i] != out[i]) if len(data) == len(out) else 0
        print('first difference at offset %d (lengths %d vs %d)'
              % (off, len(data), len(out)))
    return 0 if ok else 1


def cmd_generate_pbd(args):
    map_hex = MapHex(args.map)
    matrix = MATRICES[args.matrix]
    gen = BordersGenerator(map_hex, matrix, log=lambda m: print('note: ' + m, file=sys.stderr))
    model = gen.export()
    out = write_pbd(model)
    if args.output:
        with open(args.output, 'wb') as fh:
            fh.write(out)
    print('generated borders.pbd from %s (%dx%d, matrix=%s)'
          % (args.map, map_hex.width, map_hex.height, args.matrix))
    for line in pbd_stats(model, map_hex):
        print(line)
    print('sha256: %s (%d bytes)' % (sha256(out), len(out)))
    if args.output:
        print('written: %s' % args.output)
    return 0


def cmd_parse_ptd(args):
    data = open(args.file, 'rb').read()
    model = parse_ptd(data)
    for line in ptd_stats(model):
        print(line)
    print('sha256: %s (%d bytes)' % (sha256(data), len(data)))
    return 0 if model['crc_ok'] else 1


def cmd_roundtrip_ptd(args):
    data = open(args.file, 'rb').read()
    model = parse_ptd(data)
    out = write_ptd(model)
    if args.output:
        with open(args.output, 'wb') as fh:
            fh.write(out)
    ok = out == data
    print('original : %d bytes sha256 %s' % (len(data), sha256(data)))
    print('rewritten: %d bytes sha256 %s' % (len(out), sha256(out)))
    print('roundtrip: %s' % ('BYTE-IDENTICAL' if ok else 'MISMATCH'))
    return 0 if ok else 1


def cmd_generate_ptd(args):
    map_hex = MapHex(args.map)
    model = generate_ptd_model(map_hex)
    out = write_ptd(model)
    if args.output:
        with open(args.output, 'wb') as fh:
            fh.write(out)
    print('generated trade_routes.ptd from %s (%dx%d)'
          % (args.map, map_hex.width, map_hex.height))
    for line in ptd_stats(model):
        print(line)
    print('sha256: %s (%d bytes)' % (sha256(out), len(out)))
    if args.output:
        print('written: %s' % args.output)
    return 0


def cmd_compare_pbd(args):
    map_hex = MapHex(args.map) if args.map else None
    for line in compare_pbd(args.file_a, args.file_b, map_hex):
        print(line)
    return 0


def cmd_compare_ptd(args):
    for line in compare_ptd(args.file_a, args.file_b):
        print(line)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('parse-pbd', help='structural stats for a borders.pbd')
    p.add_argument('file')
    p.add_argument('--map', help='optional map.hex for land/sea split + kind matrix')
    p.set_defaults(func=cmd_parse_pbd)

    p = sub.add_parser('roundtrip-pbd', help='parse -> re-serialize -> byte compare')
    p.add_argument('file')
    p.add_argument('-o', '--output', help='write the re-serialized file here')
    p.set_defaults(func=cmd_roundtrip_pbd)

    p = sub.add_parser('generate-pbd', help='recompute borders from a painted map.hex')
    p.add_argument('--map', required=True)
    p.add_argument('-o', '--output')
    p.add_argument('--matrix', default='attila', choices=sorted(MATRICES),
                   help="export-option matrix (default: attila = Land-Land, Sea-Sea, "
                        "Sea-MI true, per GameExportDefaults; 'attila-noseasea' "
                        "matches the S0-stated Land-Land + Sea-MI only)")
    p.set_defaults(func=cmd_generate_pbd)

    p = sub.add_parser('parse-ptd', help='readable summary of a trade_routes.ptd')
    p.add_argument('file')
    p.set_defaults(func=cmd_parse_ptd)

    p = sub.add_parser('roundtrip-ptd', help='parse -> re-serialize -> byte compare')
    p.add_argument('file')
    p.add_argument('-o', '--output')
    p.set_defaults(func=cmd_roundtrip_ptd)

    p = sub.add_parser('generate-ptd', help='full trade network pipeline from map.hex')
    p.add_argument('--map', required=True)
    p.add_argument('-o', '--output')
    p.set_defaults(func=cmd_generate_ptd)

    p = sub.add_parser('compare-pbd', help='semantic delta between two pbd files')
    p.add_argument('file_a')
    p.add_argument('file_b')
    p.add_argument('--map', help='optional map.hex to resolve region names')
    p.set_defaults(func=cmd_compare_pbd)

    p = sub.add_parser('compare-ptd', help='structural delta between two ptd files')
    p.add_argument('file_a')
    p.add_argument('file_b')
    p.set_defaults(func=cmd_compare_ptd)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())

#!/usr/bin/env python3
"""Read-only Attila campaign settlement and placed-building water audit."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import perf_counter

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p / 'pytools/t1_mapdata.py').is_file())
TASKS = ROOT / 'out/codex_tasks'
sys.path[:0] = [str(ROOT / 'pytools'), str(TASKS / 'e20_map_precheck/out')]
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi
from scipy.spatial import ConvexHull, QhullError, cKDTree

from map_precheck import (GAME, WATER_FLOOR, bilinear, check_disk, decode_markers,
                          pack_index, payload, raster, water_depth, BUILDING,
                          DB_NAME, ROTATION, parse_database, parse_tile_list)
from save_probe import child, esftree, find, inner_root, vals
from t1_mapdata import MapDataModel, hex_neighbours, parse_esf
from t2_ppd import HT_BEACH, HT_SEA, HT_SETTLEMENT_SEA, HT_RIVER, HT_SETTLEMENT_RIVER, PPD_MAGIC, PPD_VERSION

CAMP = ROOT / 'out/build/east_geo/w23/campmodels'
MODEL_TOOL = CAMP / '../../w21/c16_pilot/tools/rmv2tool/target/release/rmv2tool'
SHIPPED_MODELS = ROOT / 'out/release/v10/packs/zz_xiyu_y_campmodels.pack'
RELEASE_NAMES = ROOT / 'out/release/v10/packs/zz_xiyu_east_v8.pack'
VAN_START = GAME / 'campaigns/main_attila/startpos.esf'
VAN_DATA = GAME / 'data.pack'
VAN_TERRAIN = GAME / 'terrain.pack'
VAN_LOC = GAME / 'localisation/en/local_en.pack'
MAP_PACK = 'zz_xiyu_x_east_v8.pack'
LAKE_PACK = 'zz_xiyu_y_lakes09.pack'
RIVER_KEYS = {'att_sea_danuvius', 'att_sea_nilos', 'att_sea_rhenus', 'att_sea_changjiang'}
LAKE_KEYS = {'att_sea_mare_caspium', 'att_sea_lake'}
WATER_NAMES = ('dry', 'sea', 'lake', 'river', 'unclassified')
WATER_COLORS = np.array([[0, 0, 0], [25, 107, 203], [38, 165, 218], [41, 190, 176], [72, 114, 192]])
HEX = 8
WEST_EDGE = 1023


@dataclass
class Site:
    id: str
    region: str
    kind: str
    positions: tuple
    area: tuple = ()
    active: tuple = ()
    building: str = ''
    source: str = ''
    model: str = ''
    link: str = ''
    center: tuple | None = None
    polygon: np.ndarray | None = None
    world_y: float | None = None
    status: str = ''
    absolute: str = ''
    rule: str = ''
    regression: str = ''
    name: str = ''
    metrics: dict = field(default_factory=dict)
    signature: dict = field(default_factory=dict)


@lru_cache(maxsize=28)
def index(path):
    return pack_index(path)


def resolve(path):
    if str(path) == 'vanilla' and not path.exists():
        path = VAN_TERRAIN
    files = sorted(path.glob('*.pack'), key=lambda p: p.name.casefold()) if path.is_dir() else [path]
    if path.is_file() and path.name == MAP_PACK and path.with_name(LAKE_PACK).is_file():
        files.append(path.with_name(LAKE_PACK))
    entries = {}
    for file in files:
        pack, ent = index(file.resolve())
        entries.update({key: (pack, value) for key, value in ent.items()})
    end = '\\lf_height_map.dds'
    campaigns = [key.split('\\')[2] for key in entries
                 if key.startswith('terrain\\campaigns\\') and key.endswith(end)]
    campaigns = [key for key in campaigns if key != 'main_attila_map'] or campaigns
    if len(campaigns) != 1:
        raise ValueError(f'Expected one campaign terrain in {path}, found {campaigns}')
    return path, campaigns[0], entries


def ppd_cells(raw):
    magic, version, count = struct.unpack_from('<QIi', raw)
    if (magic, version) != (PPD_MAGIC, PPD_VERSION) or count < 0:
        raise ValueError(f'Unknown pathfinding.ppd header: {magic:#x}, {version}')
    offset = 16
    for _ in range(count):
        length, = struct.unpack_from('<i', raw, offset)
        if length < 0:
            raise ValueError('Invalid PPD land name')
        offset += 4 + length
    w, h = struct.unpack_from('<HH', raw, offset)
    cells = np.frombuffer(raw, dtype='u1', offset=offset+4, count=w*h*8)
    return (cells[7::8] >> 4).reshape(h, w)


def cell_groups(record):
    return tuple(tuple(int(node.value) for node in group[1]) for group in record.groups)


def game_groups(record):
    return tuple(tuple(v[2] for v in group if v[0] == 'V') for group in record[4]) if record else ()


def get_vals(node):
    return vals(node) if node and node[4] else []


@lru_cache(maxsize=6)
def read_start(raw):
    # A terrain-only candidate often reuses the exact same startpos. Keep
    # only the small slot inventory, keyed by the entire source payload.
    cache_dir = safe_output(HERE / '.cache')
    key = hashlib.sha256(raw).hexdigest()
    cache_file = safe_output(cache_dir/f'startpos-v1-{key}.json', '.json')
    if cache_file.is_file():
        try:
            stored = json.loads(cache_file.read_text())
            return {
                region: ({int(i): tuple(v) for i, v in buildings.items()},
                         {int(i): (tuple(pos), tuple(map(tuple, cells)))
                          for i, (pos, cells) in footprints.items()}, loc)
                for region, (buildings, footprints, loc) in stored.items()
            }
        except (ValueError, TypeError, AttributeError, OSError):
            pass
    root, _ = inner_root(esftree.ESF(data=raw))
    found = {}
    for region in find(root, 'REGION'):
        rv = get_vals(region)
        if len(rv) < 2 or not isinstance(rv[1], str):
            continue
        key = rv[1]
        settlement = child(region, 'SETTLEMENT')
        manager = child(region, 'REGION_SLOT_MANAGER')
        if not settlement or not manager:
            continue
        buildings = {}
        for slot in find(manager, 'REGION_SLOT'):
            sv = get_vals(slot)
            if len(sv) < 3 or not isinstance(sv[1], str) or not sv[1].startswith(key+':'):
                continue
            bv = get_vals(child(child(slot, 'REGION_BUILDING_MANAGER'), 'BUILDING_BASE'))
            buildings[int(sv[1].rsplit(':', 1)[1])] = (
                sv[2], bv[1] if len(bv) > 1 else '', sv[3] if len(sv) > 3 else '')
        if not any(role == 'port' for _, _, role in buildings.values()):
            buildings = {(i+1 if i else 0): value for i, value in buildings.items()}
        buildings = {i: value[:2] for i, value in buildings.items()}
        footprints = {}
        for slot in find(settlement, 'SLOT_MAP_DATA'):
            sv = get_vals(slot)
            if len(sv) < 3:
                continue
            footprint = game_groups(child(slot, 'SLOT_FOOTPRINT_ARRAY'))
            walls = game_groups(child(slot, 'SLOT_WALL_ARRAY'))
            slot_id, c, r = sv[:3]
            footprints[slot_id] = ((c, r), tuple(p[:2] for p in footprint + walls if len(p) >= 2))
        loc = get_vals(child(settlement, 'CAMPAIGN_LOCALISATION'))
        found[key] = (buildings, footprints, loc[0] if loc else '')
    if not found:
        raise ValueError('No region settlements decoded from startpos')
    check_disk()
    cache_dir.mkdir(exist_ok=True)
    with NamedTemporaryFile(mode='w', dir=cache_dir, encoding='utf-8', delete=False) as temp:
        try:
            json.dump(found, temp, ensure_ascii=False, separators=(',', ':'))
            temp.close()
            Path(temp.name).replace(cache_file)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    return found


def localisation(entries, loc_keys, needed):
    names = {}
    packs = []
    for path in (VAN_LOC, RELEASE_NAMES):
        if path.is_file() and (path == VAN_LOC or needed):
            pk, ent = index(path)
            packs.append({k: (pk, v) for k, v in ent.items()})
    packs.append(entries)
    exact = {v.lower(): k for k, v in loc_keys.items() if v}
    for table in packs:
        for path, source in table.items():
            if not path.endswith('.loc'):
                continue
            raw = payload(source)
            if not raw.startswith(b'\xff\xfeLOC\0') or not any(
                    token in raw for token in (b's\0e\0t\0t\0l\0e\0m\0e\0n\0t\0:', b'r\0e\0g\0i\0o\0n\0s\0_\0')):
                continue
            count, = struct.unpack_from('<I', raw, 10)
            offset = 14
            for _ in range(count):
                size, = struct.unpack_from('<H', raw, offset)
                offset += 2
                key = raw[offset:offset+2*size].decode('utf-16-le').lower()
                offset += 2*size
                size, = struct.unpack_from('<H', raw, offset)
                offset += 2
                region = exact.get(key)
                if not region:
                    match = re.search(r'(?:onscreen_name_(?:settlement:)?)(att_reg_[a-z0-9_]+?)(?:\d{6,})?$', key)
                    region = match.group(1) if match else None
                if region in loc_keys:
                    value = raw[offset:offset+2*size].decode('utf-16-le').strip()
                    if value and '\n' not in value:
                        names[region] = value
                offset += 2*size+1
    return {key: re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])', '', value)
            for key, value in names.items()}


@lru_cache(maxsize=1)
def retail_models():
    result = {}
    with (CAMP / 'vanilla_index.tsv').open(encoding='latin1') as file:
        for line in file:
            pack, name, size, offset = line.rstrip('\n').split('\t')
            key = name.lower().replace('/', '\\')
            if key.endswith('.rigid_model_v2') and key.startswith('rigidmodels\\campaign\\'):
                result[key] = (GAME / pack, int(size), int(offset))
    return result


def model_bytes(key, entries, vanilla):
    if key in entries:
        return payload(entries[key])
    if not vanilla and key.startswith('rigidmodels\\campaign\\settlements\\xiyu_') and SHIPPED_MODELS.is_file():
        pk, ent = index(SHIPPED_MODELS)
        if key in ent:
            return payload((pk, ent[key]))
    if key in retail_models():
        pack, size, offset = retail_models()[key]
        with pack.open('rb') as file:
            if file.read(4) != b'PFH4':
                raise ValueError(f'Retail model pack is not PFH4: {pack}')
            file.seek(offset)
            raw = file.read(size)
        if raw.startswith(b'RMV2'):
            return raw
    return None


@lru_cache(maxsize=192)
def mesh_points(raw):
    with TemporaryDirectory(dir=HERE, prefix='.model-') as tmp:
        src, dst = Path(tmp)/'model.rigid_model_v2', Path(tmp)/'model.json'
        src.write_bytes(raw)
        result = subprocess.run([str(MODEL_TOOL), 'dump', str(src), str(dst)],
                                capture_output=True, check=False)
        if result.returncode or not dst.is_file():
            return None
        model = json.loads(dst.read_text())
    points = []
    for block in model['lods'][0]['mesh_blocks']:
        vertices = block['mesh']['vertices']
        if not vertices:
            continue
        pivot = block['material'].get('v_pivot') or (0., 0., 0.)
        points.extend((*[v+p for v, p in zip(vertex['position'][:3], pivot)], 1.)
                      for vertex in vertices)
    return np.asarray(points, dtype='f8') if points else None


def marker_role(path):
    leaf = path.rsplit('\\', 1)[-1]
    if not ('\\settlements\\' in path or BUILDING.search(leaf) or '\\wonders\\' in path):
        return ''
    if any(token in leaf for token in ('boat_anim', '_boats_', 'fishing_boat')):
        return 'boat_prop'
    if re.search(r'_port_(?:jetty|base|stairs|wall)_', leaf):
        return 'quay_prop'
    if '\\land_bridge\\' in path:
        return 'harbour_building_prop'
    if '\\wonders\\' in path:
        return 'landmark_prop'
    return 'building_prop'


class Audit:
    def __init__(self, path):
        self.path, self.campaign, self.entries = resolve(path)
        self.stock_layout = self.campaign == 'main_attila_map'
        self.retail = self.stock_layout and self.path.resolve() == VAN_TERRAIN.resolve()
        self.sources = {}
        self.sites = []
        self.main = {}
        self.missing_mesh = set()
        self.coverage = Counter()
        self.meta = {}
        self.height = raster(self.entry('terrain', 'lf_height_map.dds'))
        self.surface = raster(self.entry('terrain', 'lf_sea_height_map.dds'))
        md = MapDataModel(parse_esf(self.read('logic', 'map_data.esf')))
        self.width, self.rows = md.w, md.h
        if self.height.shape != (self.rows*8+4, self.width*8) or self.surface.shape != tuple(v//2 for v in self.height.shape):
            raise ValueError(f'Unexpected raster/grid dimensions: {self.height.shape}, {self.surface.shape}, {(md.w, md.h)}')
        self.ppd = ppd_cells(self.read('logic', 'pathfinding.ppd'))
        if self.ppd.shape != (md.h, md.w):
            raise ValueError(f'PPD and map_data dimensions differ: {self.ppd.shape}')
        raw = np.frombuffer(md.grid, dtype='u1').reshape(md.h, md.w, 7)
        self.regions = raw[..., 0].astype('u2') | ((raw[..., 1] & 1).astype('u2') << 8)
        self.keys = md.keys()
        self.cell_ids = np.arange(md.h*md.w, dtype='i4').reshape(md.h, md.w)
        rk = np.zeros(512, dtype='u1')
        for i, rec in enumerate(md.region_records()):
            key, sea = rec.kids()[:2]
            if sea.value or key.value == 'att_sea_lake':
                rk[i] = self.water_key(key.value)
        self.reg_water = rk[self.regions]
        self.logic = self.reg_water.copy()
        sea = (self.ppd == HT_SEA) | (self.ppd == HT_SETTLEMENT_SEA)
        river = (self.ppd == HT_RIVER) | (self.ppd == HT_SETTLEMENT_RIVER)
        self.ppd_water = sea | river
        self.logic[(self.logic == 0)&sea] = 1
        self.logic[river] = 3
        tile_db = self.entries.get(DB_NAME)
        if tile_db is None:
            pk, ix = index(GAME/'tiles.pack')
            tile_db = pk, ix[DB_NAME]
        self.sources['tile_database.bin'] = str(tile_db[0].path)
        self.water_tiles = tile_water_masks(self.read('terrain', 'terrain.tile_list'),
                                            payload(tile_db), self.height.shape)
        start_key = 'campaigns\\main_attila\\startpos.esf'
        start = self.entries.get(start_key)
        if start:
            self.sources['startpos.esf'] = str(start[0].path)
            start = read_start(payload(start))
        elif self.stock_layout:
            self.sources['startpos.esf'] = str(VAN_START)
            start = read_start(VAN_START.read_bytes())
        else:
            raise ValueError('Missing campaigns/main_attila/startpos.esf')
        self.names = localisation(self.entries, {key: val[2] for key, val in start.items()}, not self.stock_layout)
        self.load_slots(md, start)
        self.load_markers()
        self.coverage['regions_named'] = sum(k in self.names for k in self.main)
        self.coverage['main_regions'] = len(self.main)
        for site in self.sites:
            site.name = self.names.get(site.region, site.region.removeprefix('att_reg_').replace('_', ' '))
            self.measure(site)
        self.meta.update(sources=self.sources, coverage=dict(self.coverage), missing_mesh=sorted(self.missing_mesh))

    @staticmethod
    def water_key(key):
        return 3 if key in RIVER_KEYS or 'river' in key else 2 if key in LAKE_KEYS or 'lake' in key else 1

    def entry(self, family, name):
        prefix = 'terrain\\campaigns' if family == 'terrain' else 'campaign_maps'
        key = f'{prefix}\\{self.campaign}\\{name}'
        source = self.entries.get(key)
        if source is None and self.stock_layout:
            source_pack = VAN_TERRAIN if family == 'terrain' else VAN_DATA
            pack, entries = index(source_pack)
            source = pack, entries[key]
        if source is None:
            raise ValueError(f'Missing campaign resource {key}')
        self.sources[name] = str(source[0].path)
        return source

    def read(self, family, name):
        return payload(self.entry(family, name))

    def valid(self, pos):
        c, r = pos
        return 0 <= c < self.width and 0 <= r < self.rows

    def pixel(self, pos):
        c, r = pos
        return (HEX*c+4, HEX*(self.rows-r))

    def nearest_cell(self, xy):
        x, y = xy
        return (int(np.clip(np.floor(x/8), 0, self.width-1)),
                int(np.clip(self.rows-np.floor((y+4)/8), 0, self.rows-1)))

    def load_slots(self, md, start):
        for record in md.region_records():
            data = record.kids()
            key = data[0].value
            if data[15].value is not True:
                continue
            blocks = data[16].kids()
            buildings, footprint, _ = start.get(key, ({}, {}, ''))
            if key not in start:
                self.coverage['map_only_regions'] += 1
            groups = [(i if i == 0 else i+1, cell_groups(nodes[0]), cell_groups(nodes[1]))
                      for i, (_, nodes) in enumerate(blocks[1].groups)]
            if blocks[2].groups or blocks[3].groups or 1 in footprint:
                groups.append((1, cell_groups(blocks[2]), cell_groups(blocks[3])))
            present = {i for i, *_ in groups}
            groups.extend((i, (), ()) for i in sorted(set(footprint)-present))
            if not groups or groups[0][0] != 0 or not groups[0][1]:
                raise ValueError(f'Missing main settlement position: {key}')
            self.main[key] = groups[0][1][0]
            for i, positions, area in groups:
                played = footprint.get(i)
                template, building = buildings.get(i, ('', ''))
                kind = ('port' if i == 1 else 'reserve' if i > 1 and i in buildings and not building
                        else 'village' if i > 1 else 'capital' if 'major' in template or '_city_major_' in building
                        else 'town')
                link_idx = data[18].value
                link = self.keys[link_idx] if i == 1 and 0 <= link_idx < len(self.keys) else ''
                if played and self.valid(played[0]):
                    anchor, active = played
                    self.coverage['startpos_slot_footprints'] += bool(active)
                    if positions and anchor not in positions:
                        self.coverage['startpos_anchor_outside_map_positions'] += 1
                elif positions:
                    anchor, active = positions[0], area
                    self.coverage['map_only_slots'] += 1
                else:
                    raise ValueError(f'Missing slot anchor: {key}:{i}')
                all_positions = tuple(dict.fromkeys((anchor, *positions)))
                all_area = tuple(sorted(set(area) | set(active) | set(all_positions)))
                active = tuple(sorted(set(active) | {anchor}))
                if not all(self.valid(x) for x in all_area):
                    raise ValueError(f'Out-of-bounds slot cell: {key}:{i}')
                self.sites.append(Site(f'{key}:{i}', key, kind, all_positions, all_area, active,
                                       building, 'startpos_cells+map_area' if played and self.valid(played[0]) else 'map_area',
                                       link=link, center=self.pixel(anchor)))
            if 1 in {i for i, *_ in groups}:
                idx, c, r = [n.value for n in data[18:21]]
                if 0 <= idx < len(self.keys) and self.valid((c, r)):
                    self.sites.append(Site(f'{key}:berth', key, 'berth', ((c, r),), ((c, r),),
                                           ((c, r),), source='map_data_sea_anchor',
                                           link=self.keys[idx], center=self.pixel((c, r))))

    def project(self, world):
        # Keep the same affine map as Rule C in e20 and campmodels/prop_reheight.
        origin = 2*self.rows + (.94 if self.stock_layout else .35)
        return np.stack((world[..., 0]*(2.99487*4)+1.5,
                         (origin-world[..., 2]*2.99511)*4+1.5), axis=-1)

    def load_markers(self):
        _, records, models = decode_markers(self.read('terrain', 'prop_marker.markers'))
        self.coverage['all_prop_marker_records'] = len(records)
        towns = list(self.main)
        nearest = cKDTree([self.pixel(self.main[key]) for key in towns])
        seen = set()
        for _, path, indices in models:
            model = path.lower().replace('/', '\\')
            role = marker_role(model)
            if not role or not len(indices):
                continue
            raw = model_bytes(model, self.entries, self.stock_layout)
            geometry = mesh_points(raw) if raw is not None else None
            if geometry is None:
                self.missing_mesh.add(model)
            for marker_idx in indices:
                i = int(marker_idx)
                if i in seen:
                    raise ValueError(f'Duplicate building marker reference: {i}')
                seen.add(i)
                matrix = records['m'][i].astype('f8')
                center = tuple(self.project(matrix[3]))
                c, r = self.nearest_cell(center)
                region_id = self.regions[r, c]
                region = self.keys[region_id] if region_id < len(self.keys) else ''
                if region not in self.main:
                    region = towns[nearest.query(center)[1]]
                polygon = None
                if geometry is not None:
                    coords = self.project(geometry @ matrix)
                    try:
                        polygon = coords[ConvexHull(coords).vertices]
                    except QhullError:
                        pass
                self.sites.append(Site(f'prop:{i}', region, role, ((c, r),),
                                       source='rmv2_lod0_hull' if polygon is not None else 'marker_anchor_px',
                                       model=model, center=center, polygon=polygon, world_y=float(matrix[3, 1])))
        self.coverage['building_prop_markers'] = len(seen)

    def bounds(self, site, pad=0):
        if site.area:
            xy = np.array([self.pixel(p) for p in site.area])
            lo, hi = xy.min(axis=0)-4, xy.max(axis=0)+4
        elif site.polygon is not None:
            lo, hi = np.floor(site.polygon.min(axis=0)), np.ceil(site.polygon.max(axis=0))+1
        else:
            lo = np.round(site.center)
            hi = lo+1
        x0, y0 = np.clip(lo.astype(int)-pad, 0, (self.height.shape[1]-1, self.height.shape[0]-1))
        x1, y1 = np.clip(hi.astype(int)+pad, (x0+1, y0+1), (self.height.shape[1], self.height.shape[0]))
        return int(y0), int(y1), int(x0), int(x1)

    def masks(self, site, box):
        y0, y1, x0, x1 = box
        shape = y1-y0, x1-x0
        if site.area:
            outer, active = np.zeros(shape, bool), np.zeros(shape, bool)
            for c, r in site.area:
                x, y = self.pixel((c, r))
                ys, xs = slice(max(0, y-y0-4), y-y0+4), slice(max(0, x-x0-4), x-x0+4)
                outer[ys, xs] = True
                if (c, r) in site.active:
                    active[ys, xs] = True
            return outer, active
        mask = np.ones(shape, bool)
        if site.polygon is not None:
            yy, xx = np.ogrid[y0:y1, x0:x1]
            poly = site.polygon
            for (ax, ay), (bx, by) in zip(poly, np.roll(poly, -1, axis=0)):
                mask &= (bx-ax)*(yy-ay)-(by-ay)*(xx-ax) >= 0
        if not mask.any():
            xx, yy = np.rint(site.center).astype(int)
            mask[np.clip(yy-y0, 0, shape[0]-1), np.clip(xx-x0, 0, shape[1]-1)] = True
        return mask, mask

    def layer(self, layer, box):
        y0, y1, x0, x1 = box
        rows = np.clip(self.rows - (np.arange(y0, y1)+4)//HEX, 0, self.rows-1)
        cols = np.arange(x0, x1)//HEX
        return layer[np.ix_(rows, cols)]

    def tile_water(self, box):
        y0, y1, x0, x1 = box
        return self.water_tiles[np.ix_(np.arange(y0, y1)//4, np.arange(x0, x1)//4)]

    def wet_types(self, wet, logic, box):
        hints = np.where(logic > 0, logic, self.tile_water(box))
        result = np.where(wet, np.where(hints > 0, hints, 4), 0).astype('u1')
        labels, n = ndi.label(wet)
        if n and np.any(wet & (hints != 0)):
            # Pick the largest classified overlap for each connected wet
            # patch. Pixels whose logic already names a water type retain it.
            pairs = np.bincount((labels[wet]*4 + hints[wet]), minlength=(n+1)*4).reshape(-1, 4)
            hints = np.where(pairs[:, 1:].max(axis=1) > 0, pairs[:, 1:].argmax(axis=1)+1, 4)
            unknown = result == 4
            result[unknown] = hints[labels[unknown]]
        return result

    def sample(self, xy):
        x, y = xy
        depth = WATER_FLOOR
        xx, yy = np.array([x]), np.array([y])
        sx = (self.surface.shape[1]-1)/(self.height.shape[1]-1)
        sy = (self.surface.shape[0]-1)/(self.height.shape[0]-1)
        depth = max(depth, 4*bilinear(self.surface, yy*sy, xx*sx)[0])
        return float(depth-bilinear(self.height, yy, xx)[0]), float(depth)

    def measure(self, site):
        box = self.bounds(site, 12)
        outer, active = self.masks(site, box)
        depth = water_depth(self.height, self.surface, box)
        logic = self.layer(self.logic, box)
        wet_types = self.wet_types(depth > 0, logic, box)
        wet, wet_active = outer & (depth > 0), active & (depth > 0)
        logic_px, logic_active = outer & (logic > 0), active & (logic > 0)
        issue = wet | logic_px
        y0, _, x0, _ = box
        cx, cy = self.pixel(self.main[site.region])
        wy, wx = np.where(issue)
        distances = np.hypot(wx+x0-cx, wy+y0-cy)
        c, r = site.positions[0]
        cells = self.layer(self.cell_ids, box)
        hex_area = np.unique(cells[outer])
        touched = np.unique(cells[wet])
        active_wet_cells = np.unique(cells[wet_active])
        active_cells = np.unique(cells[active])
        anchor_depth, level = self.sample(site.center)
        anchors_wet = {pos for pos in site.positions if self.sample(
            site.center if pos == site.positions[0] else self.pixel(pos))[0] > 0}
        anchors_logic = {pos for pos in site.positions if self.logic[pos[1], pos[0]]}
        outside = not (0 <= site.center[0] < self.height.shape[1] and 0 <= site.center[1] < self.height.shape[0])
        by_wet = np.bincount(wet_types[wet], minlength=5)
        by_logic = np.bincount(logic[logic_px], minlength=5)
        site.metrics.update(
            footprint_px=int(outer.sum()), wet_px=int(wet.sum()),
            footprint_cells=len(hex_area), wet_cells=len(touched), logic_px=int(logic_px.sum()),
            logic_cells=int(np.count_nonzero(self.logic.ravel()[hex_area])),
            ppd_water_cells=int(np.count_nonzero(self.ppd_water.ravel()[hex_area])),
            map_water_cells=int(np.count_nonzero(self.reg_water.ravel()[hex_area])),
            active_cells=len(active_cells), active_wet_cells=len(active_wet_cells),
            active_logic_cells=int(np.count_nonzero(self.logic.ravel()[active_cells])),
            wet_or_logic_px=int(issue.sum()), active_px=int(active.sum()), active_wet_px=int(wet_active.sum()),
            active_logic_px=int(logic_active.sum()), active_issue_px=int((wet_active|logic_active).sum()),
            max_depth=round(float(depth[wet].max(initial=0)), 2),
            mean_depth=round(float(depth[wet].mean()), 2) if wet.any() else 0.,
            active_max_depth=round(float(depth[wet_active].max(initial=0)), 2),
            active_dry_land_px=int((active & (depth <= 0) & (logic == 0)).sum()),
            active_mean_depth=round(float(depth[wet_active].mean()), 2) if wet_active.any() else 0.,
            anchor_depth=round(anchor_depth, 2), anchor_height=round(level-anchor_depth, 2),
            anchor_surface=round(level, 2),
            fixed_floor_wet_px=int((outer & (self.height[y0:box[1], x0:box[3]] < WATER_FLOOR)).sum()),
            active_fixed_floor_wet_px=int((active & (self.height[y0:box[1], x0:box[3]] < WATER_FLOOR)).sum()),
            anchor_ppd_type=int(self.ppd[r,c]),
            anchor_logic=WATER_NAMES[self.logic[r,c]], wet_anchors=len(anchors_wet),
            logic_anchors=len(anchors_logic), outside_map=outside,
            anchor_link_matches=(self.regions[r,c] < len(self.keys) and self.keys[self.regions[r,c]] == site.link),
            water_types=';'.join(WATER_NAMES[k] for k in range(1, 5) if by_wet[k] or by_logic[k]),
            **{f'wet_{WATER_NAMES[k]}_px': int(by_wet[k]) for k in range(1,5)},
            **{f'active_wet_{WATER_NAMES[k]}_px': int((wet_active & (wet_types == k)).sum()) for k in range(1,5)},
            **{f'logic_{WATER_NAMES[k]}_px': int(by_logic[k]) for k in range(1,4)},
            core_distance_px=round(float(np.hypot(site.center[0]-cx, site.center[1]-cy)), 2),
            nearest_wet_or_logic_to_core_px=round(float(distances.min()), 2) if len(distances) else None,
            farthest_wet_or_logic_from_core_px=round(float(distances.max()), 2) if len(distances) else None,
            marker_origin_above_water_world=round(site.world_y-(1.4161e-4*level-.4987), 4) if site.world_y is not None else None,
        )
        # Store footprint-relative location and depth for regression. Pixels
        # that become wet in a different location count even at the same total.
        ay, ax = int(round(site.center[1])), int(round(site.center[0]))
        yy, xx = np.nonzero(issue)
        site.signature = {(int(x+x0-ax), int(y+y0-ay)):
                          (float(max(0, depth[y, x])), int(logic[y, x]))
                          for y, x in zip(yy, xx)}


@lru_cache(maxsize=6)
def tile_water_masks(raw_tiles, raw_db, shape):
    """Art hints only. Navigation types and h < S are measured independently."""
    names, _, records = parse_tile_list(raw_tiles)
    definitions = parse_database(raw_db)[2]
    out = np.zeros((shape[0]//4, shape[1]//4), np.uint8)
    types = {}
    for k, name in enumerate(names):
        key = name.rsplit('\\', 1)[0]
        family = key.split('\\')[-2] if key.count('\\') > 3 else ''
        if family.startswith(('lake', 'lakalp')):
            types[k] = (2, key)
        elif family in ('river', 'river_start', 'river_mouth', 'river_crossing'):
            types[k] = (3, key)
    selected = records[np.isin(records['s'], list(types))]
    variants = selected['s'].astype('i4')*256 + selected['f']
    for v in np.unique(variants):
        k, flags = divmod(int(v), 256)
        water, key = types[k]
        d = definitions.get(key)
        if d is None or flags & ~4 not in ROTATION:
            raise ValueError(f'Unknown water tile definition or orientation: {key}, {flags}')
        mask = d.mask or '1'*(d.height*d.width)
        cells = np.fromiter((c == '1' for c in mask), bool).reshape(d.height,d.width)
        if flags & 4:
            cells = cells[:, ::-1]
        dy, dx = np.nonzero(np.rot90(cells, ROTATION[flags & ~4]))
        at = selected['pos'][variants == v]
        yy, xx = (at >> 16).astype('i4'), (at & 65535).astype('i4')
        for j, i in zip(dy, dx):
            y, x = yy+j, xx+i
            valid = (y < out.shape[0]) & (x < out.shape[1])
            out[y[valid], x[valid]] = water
    return out


def marker_indexes(audit):
    pieces = defaultdict(list)
    for site in audit.sites:
        if site.model:
            pieces[site.model].append(site)
    return {key: (cKDTree([s.center for s in sites]), sites) for key, sites in pieces.items()}


def match_site(site, by_id, by_model, max_distance, used=None):
    if not site.model:
        return by_id.get(site.id)
    group = by_model.get(site.model)
    if group:
        tree, options = group
        candidates = tree.query_ball_point(site.center, max_distance)
        candidates.sort(key=lambda i: (np.hypot(*(np.asarray(options[i].center)-site.center)),
                                       options[i].id != site.id, options[i].id))
        for i in candidates:
            if used is None or options[i].id not in used:
                if used is not None:
                    used.add(options[i].id)
                return options[i]
    return None


def stock_receipt(audit, site, vanilla, original):
    """Compare only the flagged western pixels with unchanged stock inputs."""
    if original is None or site.kind != original.kind or site.source != original.source:
        return False
    if site.model:
        if abs(site.center[0]-original.center[0]) > .06 or abs(site.center[1]-original.center[1]) > 2.5:
            return False
        if site.world_y < original.world_y-.005:
            return False
        cy, cx = round(site.center[1]), round(site.center[0])
        oy, ox = round(original.center[1]), round(original.center[0])
        oy -= cy
        ox -= cx
    else:
        if site.center != original.center or site.building != original.building:
            return False
        cx, cy = site.center
        ox = oy = 0
    if not site.signature:
        return True
    coords = np.array([(x+cx, y+cy) for x, y in site.signature])
    xx, yy = coords.T
    to_x, to_y = xx+ox, yy+oy
    y0, y1, x0, x1 = vanilla.bounds(original)
    inside = (to_y >= y0) & (to_y < y1) & (to_x >= x0) & (to_x < x1)
    if not inside.all():
        return False
    om, _ = vanilla.masks(original, (y0, y1, x0, x1))
    # Independent rasterization can move a mesh's boundary by one sample.
    if site.model:
        om = ndi.binary_dilation(om)
    if not om[to_y-y0, to_x-x0].all():
        return False
    vr = np.clip(vanilla.rows - (yy+4)//8, 0, vanilla.rows-1)
    ar = np.clip(audit.rows - (yy+4)//8, 0, audit.rows-1)
    vl = vanilla.logic[vr, xx//8]
    al = audit.logic[ar, xx//8]
    if ((al != 0) & (vl != al)).any():
        return False
    same = (audit.height[yy, xx] == vanilla.height[yy, xx])
    # Resize changes interpolation fractions. Require the actual ground and
    # all neighbouring sea-height texels to agree, including stock mip0.
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            sy = np.clip(yy//2+dy, 0, vanilla.surface.shape[0]-1)
            sx = np.clip(xx//2+dx, 0, vanilla.surface.shape[1]-1)
            same &= audit.surface[sy, sx] == vanilla.surface[sy, sx]
    return bool(same.all())


def port_profile(audit, site, berth):
    m = site.metrics
    if (berth is None or not berth.metrics['anchor_link_matches']
            or berth.metrics['anchor_logic'] == 'dry' or m['anchor_ppd_type'] != HT_BEACH
            or m['anchor_logic'] != 'dry' or not site.building):
        return False
    # A modelled port must touch the named navigation water and a dry apron.
    # In stock, the near-shore sea-height texture can disagree with the actual
    # preview. Use only the same-port stock comparison for those cases.
    water_cells = set(site.area)
    for pos in site.area:
        water_cells.update(hex_neighbours(*pos, audit.width, audit.rows))
    return berth.positions[0] in water_cells


def profiles(vanilla):
    port_caps = defaultdict(list)
    prop_caps = defaultdict(list)
    by_id = {site.id: site for site in vanilla.sites}
    for site in vanilla.sites:
        m = site.metrics
        if site.kind == 'port' and port_profile(vanilla, site, by_id.get(site.region+':berth')):
            port_caps[site.building].append((m['wet_px'], m['logic_px'], m['max_depth']))
        elif site.kind in ('quay_prop', 'boat_prop') and site.signature:
            prop_caps[site.model].append((m['wet_px'], m['logic_px'], m['max_depth']))
    return ({key: tuple(map(max, zip(*values))) for key, values in port_caps.items()},
            {key: tuple(map(max, zip(*values))) for key, values in prop_caps.items()})


def judge(audit, vanilla, calibration):
    port_caps, prop_caps = calibration
    stock_ids = {site.id: site for site in vanilla.sites}
    stock_models = marker_indexes(vanilla)
    by_id = {site.id: site for site in audit.sites}
    used = set()
    for site in audit.sites:
        m = site.metrics
        flagged = site.signature or m['wet_anchors'] or m['logic_anchors']
        status = 'PASS'
        if m['outside_map']:
            status, rule = 'FAIL', 'anchor_outside_map'
        elif site.model and site.polygon is None:
            status, rule = 'FAIL', 'prop_footprint_unavailable'
        elif not flagged:
            rule = 'dry'
        elif site.kind == 'reserve':
            rule = 'empty_at_start'
        elif site.kind == 'berth' and m['anchor_link_matches'] and m['anchor_logic'] != 'dry':
            rule = 'linked_navigation_berth'
        elif (site.kind == 'port' and port_profile(audit, site, by_id.get(site.region+':berth'))
              and m['active_dry_land_px'] > 0 and m['wet_unclassified_px'] == 0
              and site.building in port_caps and within_caps(m, port_caps[site.building])):
            rule = 'stock_harbour_model_littoral_overlap'
        elif (site.kind in ('quay_prop', 'boat_prop') and site.model in prop_caps and
              m['wet_unclassified_px'] == 0 and within_caps(m, prop_caps[site.model])):
            rule = 'stock_quay_or_boat_model_limit'
        elif audit.retail:
            # Keep every raw overlap in the CSV. The retail control uses its
            # own original position, footprint and two terrain inputs.
            rule = 'retail_control_overlap'
        elif (site.positions[0][0] < WEST_EDGE and
              stock_receipt(audit, site, vanilla, match_site(site, stock_ids, stock_models, 2.51, used))):
            rule = 'unchanged_retail_overlap'
        else:
            status = 'FAIL'
            if site.kind == 'port':
                berth = by_id.get(site.region+':berth')
                if not port_profile(audit, site, berth):
                    rule = 'harbour_missing_stock_shore_or_water_link'
                elif not m['active_dry_land_px']:
                    rule = 'harbour_footprint_has_no_dry_land'
                elif m['wet_unclassified_px']:
                    rule = 'harbour_has_unclassified_water'
                else:
                    rule = 'harbour_exceeds_stock_model_limit'
            elif m['logic_anchors'] or m['wet_anchors']:
                rule = 'building_anchor_in_water'
            elif m['active_issue_px']:
                rule = 'building_footprint_overlaps_water'
            else:
                rule = 'map_slot_area_overlaps_water'
        site.absolute = site.status = status
        site.rule = rule


def within_caps(m, caps):
    return all(m[key] <= limit for key, limit in zip(('wet_px', 'logic_px', 'max_depth'), caps))


def regressions(audit, base):
    ids = {site.id: site for site in base.sites}
    models = marker_indexes(base)
    used = set()
    for site in audit.sites:
        if site.absolute != 'FAIL':
            continue
        old = match_site(site, ids, models, 0.55, used)
        if old is None or old.absolute == 'PASS':
            site.regression = 'new_failure'
            continue
        if np.hypot(*(np.asarray(site.center)-old.center)) > .55:
            site.regression = 'moved_failing_anchor'
            continue
        if site.metrics['anchor_depth'] > max(0, old.metrics['anchor_depth']) + .01:
            site.regression = 'deeper_anchor'
            continue
        if (site.metrics['logic_anchors'] > old.metrics['logic_anchors']
                or site.metrics['wet_anchors'] > old.metrics['wet_anchors']
                or site.metrics['active_issue_px'] > old.metrics['active_issue_px']):
            site.regression = 'more_water_at_occupied_anchors_or_footprint'
            continue
        if any((x, y) not in old.signature or d > old.signature[x, y][0] + .01
               or (t and not old.signature[x, y][1]) for (x, y), (d, t) in site.signature.items()):
            site.regression = 'new_or_deeper_footprint_water'
        else:
            site.status = 'PASS'
            site.regression = 'existing_failure_no_worse'


def draw_crop(audit, site, destination):
    box = audit.bounds(site, 24)
    y0, y1, x0, x1 = box
    outer, active = audit.masks(site, box)
    height = audit.height[y0:y1, x0:x1].astype('f4')
    depth = water_depth(audit.height, audit.surface, box)
    logic = audit.layer(audit.logic, box)
    wet = depth > 0
    types = audit.wet_types(wet, logic, box)
    gy, gx = np.gradient(height)
    shade = np.clip(1 + .0012*(gx + gy), .54, 1.30)
    relief = np.clip((height-WATER_FLOOR)/16000, 0, 1)
    rgb = (np.array([117, 137, 98])+relief[..., None]*np.array([90, 70, 80]))*shade[..., None]
    rgb[wet] = .18*rgb[wet]+.82*WATER_COLORS[types[wet]]
    logic_only = (logic > 0) & ~wet
    yy, xx = np.indices(outer.shape)
    hatch = logic_only & ((yy+xx)%4 == 0)
    rgb[hatch] = [193, 79, 213]
    rgb[outer & wet] = .28*rgb[outer & wet]+.72*np.array([244, 65, 53])
    rgb[outer & logic_only] = .4*rgb[outer & logic_only]+.6*np.array([201, 77, 221])
    rgb[outer & ~ndi.binary_erosion(outer)] = [255, 205, 81]
    if np.any(active != outer):
        rgb[active & ~ndi.binary_erosion(active)] = [249, 245, 226]
    im = Image.fromarray(np.clip(rgb, 0, 255).astype('u1'))
    scale = max(1, min(5, 575//max(im.size)))
    im = im.resize((im.width*scale, im.height*scale), Image.Resampling.NEAREST)
    canvas = Image.new('RGB', (max(im.width, 620), im.height+84), '#1a2329')
    canvas.paste(im, (0, 61))
    draw = ImageDraw.Draw(canvas)
    c, r = site.positions[0]
    m = site.metrics
    draw.text((10, 8), f'{site.id}  |  {site.kind}  |  hex {c},{r}', fill='white', font_size=13)
    draw.text((10, 30), (f'Wet {m["wet_px"]}/{m["footprint_px"]} px  |  max {m["max_depth"]:g}  |  '
                        f'anchor {m["anchor_depth"]:+g}  |  logic {m["logic_cells"]} cell(s)'),
              fill='#d4e0e5', font_size=12)
    draw.text((10, canvas.height-18), 'Blue water    Red wet footprint    Purple logic only    Gold map area    White start footprint',
              fill='#d4e0e5', font_size=11)
    x, y = site.center
    x, y = (x-x0)*scale, (y-y0)*scale+61
    draw.line((x-6, y, x+6, y), fill='#191c20', width=3)
    draw.line((x, y-6, x, y+6), fill='#191c20', width=3)
    draw.point((x,y), fill='white')
    canvas.save(destination, compress_level=3)


def draw_overview(audit, failed, destination, title):
    step = max(1, (audit.height.shape[1]+1439)//1440)
    height = audit.height[::step, ::step].astype('f4')
    y, x = np.indices(height.shape, dtype='f4')
    y *= step*(audit.surface.shape[0]-1)/(audit.height.shape[0]-1)
    x *= step*(audit.surface.shape[1]-1)/(audit.height.shape[1]-1)
    wet = height < np.maximum(WATER_FLOOR, 4*bilinear(audit.surface, y, x))
    gy, gx = np.gradient(height)
    shade = np.clip(1 + .0006*(gx+gy), .5, 1.35)
    relief = np.clip((height-WATER_FLOOR)/24000, 0, 1)
    rgb = (np.array([116, 138, 100])+relief[..., None]*np.array([105, 85, 84]))*shade[..., None]
    rgb[wet] = .17*rgb[wet]+.83*np.array([35, 91, 144])
    if not audit.stock_layout:
        unused = (np.arange(len(height))[:, None]*step >= 5764) & (
            np.arange(height.shape[1])[None, :]*step < 8128)
        rgb[unused] = [27, 41, 56]
    panel = Image.new('RGB', (rgb.shape[1], rgb.shape[0]+46), '#1a2329')
    panel.paste(Image.fromarray(np.clip(rgb, 0, 255).astype('u1')), (0, 46))
    draw = ImageDraw.Draw(panel)
    draw.text((10, 8), f'{title}  |  {len(failed)} failed rows  |  gold: region seats', fill='white', font_size=15)
    for pos in audit.main.values():
        x, y = audit.pixel(pos)
        x, y = x/step, y/step+46
        draw.ellipse((x-1.2, y-1.2, x+1.2, y+1.2), fill='#ffdd82')
    for site in failed:
        x, y = site.center
        x, y = x/step, y/step+46
        draw.ellipse((x-3.5, y-3.5, x+3.5, y+3.5), fill='#d93a37', outline='white')
    panel.save(destination, compress_level=3)


def safe_output(path, suffix=None):
    path = path.resolve()
    if not path.is_relative_to(HERE) or (suffix and path.suffix.lower() != suffix):
        raise ValueError(f'Output must stay below {HERE}' + (f' and end in {suffix}' if suffix else ''))
    return path


def write_crops(audit, sites, label):
    directory = safe_output(HERE/'views'/label)
    directory.mkdir(parents=True, exist_ok=True)
    results = {}
    failed = [s for s in sites if s.status == 'FAIL']
    for i, site in enumerate(failed):
        if i%16 == 0:
            check_disk()
        c, r = site.positions[0]
        image_name = re.sub(r'[^A-Za-z0-9_.-]+', '_', f'{site.id}_{c}_{r}.png')
        destination = safe_output(directory/image_name, '.png')
        draw_crop(audit, site, destination)
        results[site.id] = str(destination.relative_to(HERE))
    manifest = safe_output(directory/'index.json', '.json')
    if manifest.is_file():
        old_paths = set(json.loads(manifest.read_text()).values())
        for stale in old_paths - set(results.values()):
            path = safe_output(HERE/stale, '.png')
            if path.parent == directory:
                path.unlink(missing_ok=True)
    manifest.write_text(json.dumps(results, ensure_ascii=False, indent=2)+'\n')
    return results


def serialise(audit, site, pictures, vanilla):
    x, y = site.center
    c, r = site.positions[0]
    core = audit.main[site.region]
    scope = 'west' if site.region in vanilla.main and c < WEST_EDGE else 'east'
    return dict(status=site.status, absolute_status=site.absolute, reason=site.rule, regression=site.regression,
                scope=scope, id=site.id, region=site.region, region_name=site.name, kind=site.kind,
                col=c, row=r, hex=f'{c},{r}', core_hex=f'{core[0]},{core[1]}',
                x_px=round(x, 2), y_px=round(y, 2), positions=';'.join(f'{a},{b}' for a,b in site.positions),
                footprint_source=site.source, building=site.building, model=site.model, port_link=site.link,
                **site.metrics, crop=pictures.get(site.id, ''))


def run(path, base=None, csv_path=None, json_path=None, png_path=None, quiet=False):
    check_disk()
    start = perf_counter()
    audit = Audit(path)
    vanilla = audit if audit.retail else Audit(VAN_TERRAIN)
    calibration = profiles(vanilla)
    judge(audit, vanilla, calibration)
    old = None
    if base:
        resolved_base = VAN_TERRAIN if str(base) == 'vanilla' else base
        old = audit if resolved_base.resolve() == audit.path.resolve() else Audit(base)
        if old is not audit:
            judge(old, vanilla, calibration)
        regressions(audit, old)
    sites = sorted(audit.sites, key=lambda s: (s.status != 'FAIL', not bool(s.signature), s.region, s.kind, s.id))
    failed = [s for s in sites if s.status == 'FAIL']
    set_name = audit.path.parent.name if audit.path.name == MAP_PACK else audit.path.stem
    label = 'vanilla' if audit.retail else set_name.removeprefix('p11_')
    label = re.sub(r'[^a-zA-Z0-9_.-]', '_', label)
    if label == 'c16r10':
        label = 'r10'
    if old:
        label += '_vs_' + re.sub(r'[^a-zA-Z0-9_.-]', '_', old.path.stem)
    if png_path:
        check_disk()
        png_path.parent.mkdir(parents=True, exist_ok=True)
        draw_overview(audit, failed, png_path, label)
    pictures = write_crops(audit, sites, label)
    rows = [serialise(audit, site, pictures, vanilla) for site in sites]
    if csv_path:
        check_disk()
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with csv_path.open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
    if json_path:
        check_disk()
        json_path.parent.mkdir(parents=True, exist_ok=True)
        result = dict(set=str(audit.path.resolve()), base=str(old.path.resolve()) if old else None,
                      status='FAIL' if failed else 'PASS', n=len(failed), audited=len(sites),
                      comparisons=dict(Counter(r['reason'] for r in rows)), **audit.meta,
                      control=str(vanilla.path.resolve()),
                      whitelist=dict(port_buildings=calibration[0], quay_or_boat_models=calibration[1],
                                     cap_columns=['wet_px', 'logic_px', 'max_depth']),
                      elapsed_seconds=round(perf_counter()-start, 3), sites=rows)
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    if not quiet:
        for row in rows:
            print('{status} {region_name} {hex} {kind} {id} wet={wet_px}/{footprint_px}px '
                  'logic={logic_cells} depth_max={max_depth:g} depth_mean={mean_depth:g} '
                  'anchor={anchor_depth:+g} water={water_types} rule={reason} {regression}'.format(**row))
    print(f'SETTLEMENT_WATER_GATE {"FAIL" if failed else "PASS"} n={len(failed)}')
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('set', type=Path, help='pack, directory of packs, or vanilla')
    parser.add_argument('--base', type=Path, help='only fail on new or worse water overlap')
    parser.add_argument('--csv', type=Path, help='full site table')
    parser.add_argument('--json', type=Path, help='full site table, limits and source paths')
    parser.add_argument('--png', type=Path, help='map overview PNG, in addition to the failure crops')
    args = parser.parse_args()
    try:
        return run(args.set, args.base,
                   safe_output(args.csv, '.csv') if args.csv else None,
                   safe_output(args.json, '.json') if args.json else None,
                   safe_output(args.png, '.png') if args.png else None)
    except (OSError, ValueError, KeyError, IndexError, AssertionError, struct.error) as error:
        print(f'SETTLEMENT_WATER_GATE ERROR {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

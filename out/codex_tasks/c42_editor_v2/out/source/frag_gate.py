#!/usr/bin/env python3
"""Offline fragmentation checks for Attila's campaign grid and height waterline."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import blake2s
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
from time import perf_counter

sys.dont_write_bytecode = True
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

EAST = 1023
PX = 4
FLOOR = 3522
SETTLEMENT_ISLANDS = {
    'att_reg_tsushima': '對馬', 'att_reg_iki': '壹岐',
    'att_reg_india_anuradhapura': '師子國',
}
EAST_REGION_NAMES = {
    'att_reg_terra_incognita': '未命名區',
    'att_sea_bohai': '渤海', 'att_sea_canghai': '滄海',
    'att_sea_donghai': '東海', 'att_sea_kuaiji': '會稽海域',
    'att_sea_dongye': '東冶海域', 'att_sea_nanhai': '南海',
    'att_sea_hepu': '合浦海域', 'att_sea_duima': '對馬海域',
    'att_sea_woju': '沃沮海域', 'att_sea_naniwa': '難波海域',
    'att_sea_sinus_gangeticus': '孟加拉灣', 'att_sea_mare_indicum': '印度洋',
    'att_sea_changjiang': '長江', 'att_sea_lake': '湖泊區', 'att_sea_mare_caspium': '裏海',
}
LAKES = {'att_sea_lake', 'att_sea_mare_caspium'}
RIVERS = {'att_sea_danuvius', 'att_sea_nilos', 'att_sea_rhenus', 'att_sea_changjiang'}
THRESHOLDS = {
    'logic': dict(islet_min=1, islet_N=12, pond_min=1, pond_N=12,
                  bay_min=2, bay_N=24, bay_reach=3.2, bay_one=.80,
                  channel_min=3, channel_length=3, channel_reach=1.4, channel_one=.64,
                  spur_min=3, spur_reach=3.0, spur_one=.25),
    'visible': dict(islet_min=1, islet_N=12, islet_gap=2, islet_width=1.5,
                    pond_min=.625, pond_N=12, pond_width=.5, pond_length=5,
                    bay_min=1, bay_N=24, bay_reach=2.5, bay_width=1.34,
                    channel_min=2, channel_length=3, channel_reach=2.0,
                    spur_min=2, spur_reach=4.0),
}
VANILLA_ALLOW = {
    ('visible', 'bay', 125, 486): ('0076ebbdfd2d569e', 1.331, '圖爾附近，原版河口的單側內彎。'),
    ('visible', 'peninsula', 355, 215): ('f28017d7ec19dfda', 1.553, '小蘇爾特灣沿岸，海水和內側水面之間的窄陸帶。'),
    ('visible', 'peninsula', 650, 75): ('c99dc82fa56c6ad7', 1.164, '紅海沿岸，連續岸帶上的窄地岬。'),
    ('visible', 'channel', 70, 276): ('59088153d9e5f74a', 1.553, 'Hispalis 沿岸，原版相鄰兩段水面的細連口。'),
    ('visible', 'channel', 516, 390): ('76bfe8ac4f454c6e', 1.164, '君士坦丁堡附近，原版兩段水面之間的細連口。'),
    ('visible', 'islet', 909, 158): ('774bb36172663daf', 1.25, '原版印度洋海區，灣內沿岸的細小離島。'),
    ('logic', 'islet', 331, 315): ('148472e11c0ce534', 3.0, '原版未命名岸區中，外形緊湊的十格陸塊。'),
    ('visible', 'pond', 240, 567): ('9eb379a6fd582889', 0.457, '萊茵河邊，原版水線留有一小段分離水點。'),
    ('visible', 'islet', 452, 683): ('2e41727d3e496fde', 0.868, '原版薩爾馬提亞水域，水口中的細小乾地。'),
    ('visible', 'islet', 516, 285): ('2ae26cfc46b8b54c', 0.457, '奇里乞亞外海，原版岸邊細小乾地。'),
    ('visible', 'pond', 690, 402): ('315aca17ad7a356f', 0.457, 'Kotais 附近，原版河湖水面旁的小水點。'),
    ('visible', 'islet', 63, 261): ('25d8d6907b7b83c9', 1.331, '伊比利亞外海，原版沿岸小島。'),
    ('visible', 'pond', 60, 286): ('b1e38fc50b82b523', 0.457, '伊比利亞水域，原版灣口和內側水面之間的小水點。'),
    ('visible', 'pond', 298, 295): ('de39e4ec500e1d80', 0.457, '非洲海域，原版內側水面旁的細小水點。'),
    ('logic', 'bay', 285, 622): ('d4579cdd50800ae8', 1.0, '原版波羅的海區的窄海入灣。'),
    ('logic', 'bay', 117, 621): ('b08835d147b59fb9', 1.0, '不列顛西部，原版岸上細小入海口。'),
    ('logic', 'bay', 69, 624): ('9d724d8debf10e80', 1.0, '愛爾蘭北岸，原版景觀的窄入灣。'),
    ('logic', 'bay', 33, 558): ('a80a8a737f665227', 1.0, '愛爾蘭外側岸，原版一格寬岸凹。'),
    ('logic', 'channel', 82, 648): ('80960957b92cb65d', 1.0, '愛爾蘭北側，原版沿岸群島間的窄水道。'),
    ('logic', 'channel', 119, 690): ('ecfcd58d9dd94b4c', 1.0, '不列顛北端外海，原版島岸之間的短水道。'),
    ('logic', 'bay', 232, 700): ('633d5d7e27da1dbf', 1.0, '原版北海北側岸形的窄入灣。'),
}
SIZE_EDGES = (0, .25, 1, 2, 4, 8, 16, 32, 64, 128, 512, 2048, float('inf'))
KINDS = ('islet', 'pond', 'bay', 'channel', 'peninsula')
COLORS = dict(islet='#e57bff', pond='#28dbe7', bay='#ffaf54',
              channel='#f9e86d', peninsula='#ff665e')
YY, XX = np.ogrid[-PX:PX+1, -PX:PX+1]
DISK = YY*YY + XX*XX <= PX*PX
CROSS = ndi.generate_binary_structure(2, 1)
HEX_PITCH = np.sqrt(3)/2


@lru_cache(maxsize=16)
def index(path):
    from pack import Pack
    pack = Pack(path)
    if not pack.coherent:
        raise ValueError(f'Incomplete pack: {path}')
    return {e['name'].lower(): (pack, e) for e in pack.entries}


def payload(src):
    return src[0].read(src[1])


def entries_at(path):
    files = sorted(path.glob('*.pack'), key=lambda p: p.name.lower()) if path.is_dir() else [path]
    entries = {}
    for file in files:
        entries.update(index(file.resolve()))
    return entries


def raster(src):
    pack, ent = src
    pack.fh.seek(ent['offset'])
    header = pack.fh.read(128)
    rows, cols = struct.unpack_from('<II', header, 12)
    if (header[:4] != b'DDS ' or struct.unpack_from('<II', header, 84) != (0, 16)
            or not rows or not cols or 128 + 2 * rows * cols > ent['size']):
        raise ValueError(f'Invalid uncompressed 16-bit height map: {ent["name"]}')
    return np.memmap(pack.path, '<u2', 'r', ent['offset'] + 128, (rows, cols))


def ppd_grid(src, capture_bridges=False):
    """Read the t2_ppd layout, skipping directly over the large heuristic matrix."""
    from t2_ppd import PPD_MAGIC, PPD_VERSION
    pack, ent = src
    data = np.memmap(pack.path, 'u1', 'r', ent['offset'], ent['size'])
    magic, version, lands = struct.unpack_from('<QIi', data)
    if (magic, version) != (PPD_MAGIC, PPD_VERSION) or not 0 < lands <= 512:
        raise ValueError('Invalid PPD header')
    pos = 16
    for _ in range(lands):
        length, = struct.unpack_from('<i', data, pos)
        if length < 0:
            raise ValueError('Invalid PPD land-region name length')
        pos += 4 + length

    def read(fmt):
        nonlocal pos
        out = struct.unpack_from('<'+fmt, data, pos)
        pos += struct.calcsize('<'+fmt)
        return out

    w, h = read('HH')
    grid = (data[pos+7:pos+w*h*8:8] >> 4).reshape(h, w)
    pos += w*h*8
    movements, = read('i')
    pos += 2*movements
    groups, = read('H')
    pos += 4*groups
    for _ in range(lands):
        n, = read('H')
        pos += 5*n
    routes = []

    def coords(n):
        nonlocal pos
        rec = np.ndarray(n, dtype=[('c','<u2'), ('r','<u2'), ('mask','u1')], buffer=data, offset=pos)
        if n:
            routes.append(np.column_stack((rec['c'], rec['r'])))
        pos += 5*n

    beaches, = read('H')
    for _ in range(beaches):
        _, _, entering = read('HHH')
        coords(entering)
        leaving, = read('H')
        coords(leaving)
    n, = read('H')
    pos += 4*n
    bridges, = read('H')
    crossings = []
    for _ in range(bridges):
        pair = []
        for _ in range(2):
            n, = read('H')
            if capture_bridges:
                points = np.ndarray((n,2), dtype='<u2', buffer=data, offset=pos)
                pair.append(points.tolist())
            pos += 4*n
        if capture_bridges:
            crossings.append(pair)
    pos += 4*groups*groups
    n, = read('i')
    pos += 4*n + 4*groups
    roads, = read('H')
    for _ in range(roads):
        n, = read('i')
        pos += 4*n
        n, = read('H')
        coords(n)
    points = np.unique(np.concatenate(routes), axis=0) if routes else np.empty((0, 2), int)
    if len(points) and ((points[:,0] >= w).any() or (points[:,1] >= h).any()):
        raise ValueError('PPD route coordinates exceed the map dimensions')
    return (grid, points, crossings) if capture_bridges else (grid, points)


def slots_from_map(records, shape):
    """The e27 map_data slot anchors, reserved alternatives and occupied cells."""
    rows, width = shape
    slots = defaultdict(set)
    anchors = {}
    for record in records:
        items = record.kids()
        key = items[0].value
        if items[15].value is not True:
            continue
        blocks = items[16].kids()
        groups = [(i if i == 0 else i+1, nodes[0].groups, nodes[1].groups)
                  for i, (_, nodes) in enumerate(blocks[1].groups)]
        groups.append((1, blocks[2].groups, blocks[3].groups))
        for number, positions, area in groups:
            for _, nodes in positions + area:
                c, r = (int(node.value) for node in nodes[:2])
                if 0 <= c < width and 0 <= r < rows:
                    slots[(c,r)].add(f'{key}:{number}')
            if positions:
                anchors[f'{key}:{number}'] = tuple(int(node.value) for node in positions[0][1][:2])
    return slots, anchors


def region_names(tables, keys):
    results = {}
    wanted = set(keys)
    pattern = re.compile(r'onscreen_name_(?:settlement:)?(att_(?:reg|sea)_[a-z0-9_]+?)(?:\d{6,})?$')
    for table in tables:
        for path, source in table.items():
            if not path.endswith('.loc'):
                continue
            raw = payload(source)
            if not raw.startswith(b'\xff\xfeLOC\0') or b'o\0n\0s\0c\0r\0e\0e\0n\0_\0n\0a\0m\0e\0' not in raw:
                continue
            count, = struct.unpack_from('<I', raw, 10)
            pos = 14
            for _ in range(count):
                n, = struct.unpack_from('<H', raw, pos)
                key = raw[pos+2:pos+2+2*n].decode('utf-16-le').lower()
                pos += 2+2*n
                n, = struct.unpack_from('<H', raw, pos)
                match = pattern.search(key)
                if match and match[1] in wanted:
                    value = raw[pos+2:pos+2+2*n].decode('utf-16-le').strip()
                    if value and '\n' not in value:
                        results[match[1]] = re.sub(r'(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])', '', value)
                pos += 3+2*n
    results.update(SETTLEMENT_ISLANDS)
    return results


@lru_cache(maxsize=4)
def logic_data(md_bytes, ppd_source_path, ppd_name):
    from t1_mapdata import MapDataModel, parse_esf
    from t2_ppd import HT_RIVER, HT_SEA, HT_SETTLEMENT_RIVER, HT_SETTLEMENT_SEA
    md = MapDataModel(parse_esf(md_bytes))
    grid, routes = ppd_grid(index(ppd_source_path)[ppd_name])
    if grid.shape != (md.h, md.w):
        raise ValueError('map_data.esf and PPD dimensions disagree')
    records = md.region_records()
    keys = [a.kids()[0].value for a in records]
    water_kind = np.array([
        2 if key in LAKES else 3 if key in RIVERS else 1 if rec.kids()[1].value else 0
        for key, rec in zip(keys, records)], dtype='u1')
    raw = np.frombuffer(md.grid, 'u1').reshape(md.h, md.w, 7)
    region = raw[..., 0].astype('u2') | ((raw[..., 1] & 1).astype('u2') << 8)
    mapped = water_kind[region]
    ppd_sea = (grid == HT_SEA) | (grid == HT_SETTLEMENT_SEA)
    ppd_river = (grid == HT_RIVER) | (grid == HT_SETTLEMENT_RIVER)
    sea = ((mapped == 1) | ppd_sea) & (mapped != 2) & (mapped != 3) & ~ppd_river
    lake = mapped == 2
    river = ((mapped == 3) | ppd_river) & ~lake
    slots, anchors = slots_from_map(records, grid.shape)
    return region, keys, sea, lake, river, slots, anchors, routes, grid, mapped


class SurveyMap:
    def __init__(self, root, value, game):
        self.value = value
        self.retail = value == 'vanilla'
        stock_terrain = game/'terrain.pack'
        if self.retail:
            entries = entries_at(stock_terrain)
            campaign = 'main_attila_map'
        else:
            entries = entries_at(Path(value).expanduser())
            suffix = '\\lf_height_map.dds'
            campaigns = sorted({k.split('\\')[2] for k in entries
                                if k.startswith('terrain\\campaigns\\') and k.endswith(suffix)})
            chosen = [n for n in campaigns if n != 'main_attila_map'] or campaigns
            if len(chosen) != 1:
                raise ValueError(f'Expected one campaign terrain in {value}, found {campaigns}')
            campaign = chosen[0]
            self.retail = campaign == 'main_attila_map'

        def resource(prefix, leaf):
            key = f'{prefix}\\{campaign}\\{leaf}'
            source = entries.get(key)
            if source is None and self.retail:
                path = stock_terrain if prefix.startswith('terrain') else game/'data.pack'
                source = index(path).get(key)
            if source is None:
                raise ValueError(f'Missing campaign resource {key}')
            return source

        md = resource('campaign_maps', 'map_data.esf')
        ppd = resource('campaign_maps', 'pathfinding.ppd')
        self.height_src = resource('terrain\\campaigns', 'lf_height_map.dds')
        self.surface_src = resource('terrain\\campaigns', 'lf_sea_height_map.dds')
        (self.region, self.keys, self.sea, self.lake, self.river, self.slots,
         self.anchors, routes, self.ppd, self.mapped) = logic_data(
             payload(md), ppd[0].path, ppd[1]['name'].lower())
        self.logic = self.sea | self.lake | self.river
        self.coastal = ndi.maximum_filter(self.sea, size=11)
        self.shore = ndi.maximum_filter(self.sea | self.lake, size=11)
        self.rows, self.cols = self.logic.shape
        self.campaign = campaign
        self.routes = routes
        self.slot_coords = np.array(list(self.slots), dtype='i4').reshape(-1,2)
        self.names = None
        self.name_sources = ([game/'localisation/en/local_en.pack'] if self.retail else
                             [root/'out/release/v10/packs/zz_xiyu_east_v8.pack'])
        self.entries = entries
        self.sources = {n: str(source[0].path) for n, source in (
            ('map_data', md), ('pathfinding', ppd), ('height', self.height_src),
            ('surface', self.surface_src))}

    def waterline(self):
        h, s = raster(self.height_src), raster(self.surface_src)
        shape = (self.rows*8+4, self.cols*8)
        if h.shape != shape or s.shape != tuple(n//2 for n in shape):
            raise ValueError(f'Height and sea raster dimensions disagree with logic: {h.shape} {s.shape}')
        # coastlib.wet_mask on native sea samples. Chunking keeps peak memory small.
        # Use floor(3522/4) only after the h<3522 check; integer multiply stays exact.
        wet = np.empty((self.rows*PX, self.cols*PX), 'bool')
        for y in range(0, wet.shape[0], 128):
            stop = min(y+128, wet.shape[0])
            terrain = h[2*(len(s)-stop):2*(len(s)-y):2, ::2][::-1]
            surface = s[len(s)-stop:len(s)-y][::-1].astype('i4') * 4
            wet[y:stop] = terrain < np.maximum(surface, FLOOR)
        return wet

    def name(self, key):
        if self.names is None:
            self.names = region_names([index(p) for p in self.name_sources if p.is_file()] +
                                      [self.entries], self.keys)
            if not self.retail:
                self.names = EAST_REGION_NAMES | self.names
        return self.names.get(key, key.removeprefix('att_reg_').removeprefix('att_sea_').replace('_', ' '))


def hex_shift(mask, dc, dr_even, dr_odd):
    padded = np.pad(mask, 1, constant_values=False)
    h, w = mask.shape
    out = np.empty_like(mask)
    if dr_even == dr_odd:
        return padded[1+dr_even:1+dr_even+h, 1+dc:1+dc+w]
    for p, dr in enumerate((dr_even, dr_odd)):
        out[:,p::2] = padded[1+dr:1+dr+h, 1+dc+p:1+dc+w:2]
    return out


HEX_STEPS = ((0,1,1), (1,0,1), (1,-1,0), (0,-1,-1), (-1,-1,0), (-1,0,1))


def label(mask, unit):
    if unit != 1:
        return ndi.label(mask, CROSS)
    # Two vertical samples per hex. On odd columns, offset by one sample.
    # Quad adjacency on the staggered image is exactly flat-top six-neighbour.
    rows, cols = mask.shape
    expanded = np.zeros((2*rows+1, cols), 'bool')
    expanded[0:-1:2,::2] = expanded[1::2,::2] = mask[:,::2]
    expanded[1::2,1::2] = expanded[2::2,1::2] = mask[:,1::2]
    ids, n = ndi.label(expanded, CROSS)
    return ids[1::2].copy(), n


def shore_parts(phase, unit):
    """Threshold the capped distance transform, then restore each wide core."""
    if unit != 1:
        core = ndi.binary_erosion(phase, DISK, border_value=1)
        opened = ndi.binary_dilation(core, DISK) & phase
    else:
        core = phase.copy()
        for step in HEX_STEPS:
            core &= hex_shift(phase, *step)
        opened = core.copy()
        for step in HEX_STEPS:
            opened |= hex_shift(core, *step)
        opened &= phase
    return core, opened


def crop_with_margin(box, shape, pad, even=False):
    y, x = box
    y0, y1 = max(0,y.start-pad), min(shape[0],y.stop+pad)
    x0, x1 = max(0,x.start-pad), min(shape[1],x.stop+pad)
    if even:
        x0 -= x0 % 2
    return np.s_[y0:y1,x0:x1]


def count_sizes(labels, n):
    return np.bincount(labels.ravel(), minlength=n+1)


def strength(unit, component):
    if unit != 1:
        d = ndi.distance_transform_edt(np.pad(component, 1))
        return float((2*d.max()-1)/unit)
    # Distance in hex rings up to the size of a small candidate. A one-hex
    # bank-to-bank span is also tested on the three exact lattice axes below.
    interior = component.copy()
    distance = 0
    while interior.any():
        distance += 1
        old = interior
        interior = old.copy()
        for step in HEX_STEPS:
            interior &= hex_shift(old, *step)
    return float(2*distance-1)


def world_points(coords):
    coords = np.asarray(coords)
    c, r = coords.T
    return np.column_stack((HEX_PITCH*c, r + .5*(c.astype('i4') % 2)))


def geographic_area(key, c, r):
    if c < EAST:
        return '原版西部'
    if 1785 <= c < 1916 and 395 <= r < 461:
        return '對馬海峽'
    if r < 25 or r < 126 and c >= 1430:
        return '南緣外海'
    if c >= 1930 and r < 540 and key != 'att_sea_woju':
        return '倭'
    if key.startswith('att_sea_'):
        return {
            'bohai':'渤海', 'canghai':'渤海', 'donghai':'江南', 'kuaiji':'江南',
            'dongye':'東南沿海', 'nanhai':'南海', 'hepu':'交州', 'duima':'對馬海峽',
            'woju':'朝鮮半島', 'naniwa':'倭', 'sinus_gangeticus':'印度與孟加拉灣',
            'mare_indicum':'印度與孟加拉灣', 'changjiang':'江南',
        }.get(key.removeprefix('att_sea_'), '內陸湖區')
    if key.startswith(('att_reg_henan_', 'att_reg_guanzhong_')):
        return '中原與華北'
    if key.startswith(('att_reg_jinan_', 'att_reg_jianan_', 'att_reg_dongye_')):
        return '東南沿海'
    if key.startswith(('att_reg_liaodong_', 'att_reg_goguryeo_')):
        return '朝鮮半島與東北'
    if c >= 1830 and r < 550:
        return '倭'
    if c >= 1740 and r >= 422:
        return '朝鮮半島與東北' if r >= 470 else '朝鮮半島'
    if c >= 1645 and 438 <= r < 510:
        return '渤海'
    if c >= 1590 and 315 <= r < 438:
        return '江南'
    if c >= 1500 and r < 305:
        return '交州' if c < 1720 else '東南沿海'
    if c < 1445 and r < 395:
        return '印度與孟加拉灣'
    if r >= 530:
        return '漠北與東北'
    if r < 425 and c < 1560:
        return '青藏與西南內陸'
    if c < 1470:
        return '西域與中亞'
    return '中原與華北'


def within_box(box, area):
    c0, r0, c1, r1 = box
    return c0 < area[2] and c1 > area[0] and r0 < area[3] and r1 > area[1]


def in_scope(flag, box):
    return within_box(flag['box'],box) and any(
        box[0] <= c < box[2] and box[1] <= r < box[3] for c,r in flag['cells'])


def comp_bins(sizes):
    counts, _ = np.histogram(sizes, bins=SIZE_EDGES)
    return [int(n) for n in counts]


def anchor_labels(labels, coords, unit):
    if len(coords):
        c, r = coords.T
        return labels[r*unit + (unit-1)//2, c*unit + unit//2]
    return np.empty(0, dtype='i4')


def sample_mapped_centres(labels, logic_mask, unit):
    return labels[(unit-1)//2::unit, unit//2::unit][logic_mask]


def phase_components(m, phase, wet, layer, unit, box, profile):
    labels, n = label(phase, unit)
    sizes = count_sizes(labels, n)
    objects = ndi.find_objects(labels, n)
    c0, r0, c1, r1 = box
    selected = np.unique(labels[r0*unit:r1*unit,c0*unit:c1*unit])
    selected = selected[selected > 0]
    largest = 1 + int(np.argmax(sizes[1:])) if n else 0
    phase_stats = dict(samples_in_scope=int(phase[r0*unit:r1*unit,c0*unit:c1*unit].sum()),
                       total_components=int(len(selected)), size_hist=comp_bins(sizes[selected]/unit**2))
    parent = np.zeros(n+1, dtype='u1')
    occupied = defaultdict(set)
    if wet:
        edge = np.unique(np.concatenate((labels[0],labels[-1],labels[:,0],labels[:,-1])))
        marine = np.bincount(sample_mapped_centres(labels, m.sea, unit), minlength=n+1)
        parent[(sizes >= 256*unit**2)&(marine >= 16)] = 1
        lake = np.bincount(sample_mapped_centres(labels, m.lake, unit), minlength=n+1)
        river = np.bincount(sample_mapped_centres(labels, m.river, unit), minlength=n+1)
        parent[(lake > 0)&(lake >= sizes/unit**2*.35)&(parent == 0)] = 2
        parent[(river > 0)&(river >= sizes/unit**2*.35)&(parent == 0)] = 3
        parent[edge[parent[edge] == 0]] = 1
        parent[0] = 0
        phase_stats['water_classes'] = {
            k: {'count':int(len(ids)), 'size_hist':comp_bins(sizes[ids]/unit**2)}
            for i,k in enumerate(('inland','sea_connected','lake','river'))
            for ids in [selected[parent[selected] == i]]
        }
    else:
        # Every settlement footprint cell is checked at its centre; named islands
        # also fall back to the largest dry component of the named region.
        for pos, idx in zip(m.slots, anchor_labels(labels, m.slot_coords, unit)):
            if idx:
                occupied[int(idx)].update(m.slots[pos])
        for key in SETTLEMENT_ISLANDS:
            if key in m.keys:
                ids = sample_mapped_centres(labels, m.region == m.keys.index(key), unit)
                counts = np.bincount(ids, minlength=n+1)
                counts[0] = 0
                if counts.any():
                    occupied[int(np.argmax(counts))].add(key)
        if occupied:
            parent[list(occupied)] = 4
        phase_stats['largest_land_component_hexes'] = sizes[largest].item()/unit**2
        phase_stats['other_settled_components'] = sum(int(idx != largest and idx in occupied) for idx in selected)
    found, protected = [], []
    kind = 'pond' if wet else 'islet'
    for idx in selected:
        sy, sx = objects[idx-1]
        size = sizes[idx].item()/unit**2
        if not wet and idx in occupied and idx != largest:
            protected.append(dict(layer=layer, size_hexes=size,
                                  box=[sx.start//unit,sy.start//unit,
                                       (sx.stop+unit-1)//unit,(sy.stop+unit-1)//unit],
                                  settlement_slots=sorted(occupied[idx]),
                                  named_islands=sorted(SETTLEMENT_ISLANDS[k] for k in occupied[idx]
                                                       if k in SETTLEMENT_ISLANDS)))
        if parent[idx] or (not wet and idx == largest):
            continue
        if size >= 128 and not profile:
            continue
        if size < min(THRESHOLDS[layer][f'{kind}_min'], .25 if profile else float('inf')):
            continue
        if size >= 128:
            continue
        local = labels[sy,sx] == idx
        span = crop_with_margin((sy,sx), labels.shape, 1, even=unit == 1)
        width = strength(unit, labels[span] == idx)
        extras = {}
        if not wet:
            around = crop_with_margin((sy,sx), phase.shape, 6*unit, even=unit == 1)
            other_ids = labels[around]
            near = other_ids == 0
            near |= sizes[other_ids] < 32*unit**2
            if (~near).any():
                gap = ndi.distance_transform_edt(near)[other_ids == idx].min()/unit
            else:
                gap = 6.
            extras['mainland_gap_hexes'] = round(float(gap),3)
        found.append(feature(kind, layer, sy, sx, local, unit, size, width, **extras))
    return labels, sizes, parent, phase_stats, found, protected


def feature(kind, layer, sy, sx, local, unit, size, width, **extra):
    ys,xs = np.nonzero(local)
    xs += sx.start
    ys += sy.start
    c0,c1,r0,r1 = xs.min(),xs.max()+1,ys.min(),ys.max()+1
    coords = np.unique(np.column_stack((xs//unit,ys//unit)), axis=0)
    c, r = coords[np.argmin((coords[:,0]-xs.mean()/unit)**2 + (coords[:,1]-ys.mean()/unit)**2)]
    separate = np.flatnonzero((np.diff(ys) != 0) | (np.diff(xs) != 1)) + 1
    starts, stops = np.r_[0,separate], np.r_[separate-1,len(xs)-1]
    runs = np.column_stack((ys[starts],xs[starts],xs[stops]+1))
    return dict(kind=kind, layer=layer, size_hexes=round(size,4), width_hexes=round(width,3),
                length_hexes=round(max((c1-c0)/unit,(r1-r0)/unit),3),
                box=[int(c0//unit),int(r0//unit),int((c1+unit-1)//unit),int((r1+unit-1)//unit)],
                col=int(c), row=int(r), cells=coords.tolist(), sample_runs=runs.tolist(), **extra)


def fringe(mask, unit):
    if unit != 1:
        return ndi.binary_dilation(mask, CROSS)
    near = mask.copy()
    for step in HEX_STEPS:
        near |= hex_shift(mask, *step)
    return near


def cut_lobe(phase, fragments, idx, box, unit, maximum):
    """Find a contained lobe cut off by this neck, retaining its full area."""
    span = crop_with_margin(box, phase.shape, 2*int(np.ceil(np.sqrt(maximum)))*unit, even=unit == 1)
    member = fragments[span] == idx
    cut, n = label(phase[span] & ~member, unit)
    near = np.unique(cut[fringe(member, unit) & (cut > 0)])
    edge = set(np.r_[cut[0],cut[-1],cut[:,0],cut[:,-1]])
    counts = count_sizes(cut, n)
    neck_area = np.count_nonzero(member)
    small = [i for i in near if i not in edge and counts[i] >= unit**2
             and counts[i] + neck_area < maximum*unit**2]
    if len(near) < 2 or not small:
        return None
    # If a neck opens into a minor lobe and another major side, it is a bay.
    # Multiple equally closed lobes in this crop give no credible sea-side anchor.
    if len(small) == len(near):
        return None
    body = member | (cut == max(small,key=lambda i: counts[i]))
    return span, body


def small_parts(m, phase, labels, sizes, classes, layer, unit, box, wet):
    _, opened = shore_parts(phase, unit)
    fragments, count = label(phase & ~opened, unit)
    objects = ndi.find_objects(fragments, count)
    x0, y0, x1, y1 = (v*unit for v in box)
    if wet:
        halo = 2 * int(np.ceil(np.sqrt(THRESHOLDS[layer]['bay_N']))) * unit
        x0,y0 = max(0,x0-halo),max(0,y0-halo)
        x1,y1 = min(phase.shape[1],x1+halo),min(phase.shape[0],y1+halo)
    selection = np.unique(fragments[y0:y1,x0:x1])
    areas = count_sizes(fragments, count)
    found = []
    for idx in selection:
        if idx == 0:
            continue
        size = areas[idx].item()/unit**2
        if size < .25:
            continue
        sy,sx = objects[idx-1]
        if (max(sy.stop-sy.start,sx.stop-sx.start) < unit*2 or
                sy.start == 0 or sx.start == 0 or sy.stop == phase.shape[0] or sx.stop == phase.shape[1]):
            continue
        local = fragments[sy,sx] == idx
        y,x = np.unravel_index(np.argmax(local),local.shape)
        pid = labels[sy.start+y,sx.start+x]
        if wet and classes[pid] != 1:
            continue
        # Skip the appendages of already-small islands. A distant mainland can
        # still have an island-sized spur attached by a narrow stem.
        if not wet and sizes[pid] < 32*unit**2:
            continue
        span = crop_with_margin((sy,sx), phase.shape, 2*unit, even=unit == 1)
        member = fragments[span] == idx
        yy,xx = np.nonzero(member)
        rr,cc = (yy+span[0].start)//unit,(xx+span[1].start)//unit
        coast_share = float((m.coastal if wet else m.shore)[rr,cc].mean())
        if coast_share < .25:
            continue
        neighbours = fringe(member, unit)
        opposite_fraction = None
        if unit == 1:
            material = phase[span]
            opposite = sum((~hex_shift(material,*HEX_STEPS[i]) &
                            ~hex_shift(material,*HEX_STEPS[i+3])).astype('u1') for i in range(3))
            one = member & (opposite > 0)
            if not one.any():
                continue
            width = 1.0
            opposite_fraction = float(one.sum()/len(yy))
        else:
            dist = ndi.distance_transform_edt(np.pad(phase[span], 1))[1:-1,1:-1][member]
            width = float((2*np.max(dist)-1)/unit)
            if width >= 2:
                continue
        mouths, _ = label(opened[span], unit)
        contact = np.unique(mouths[neighbours & opened[span]])
        if not len(contact):
            continue
        reach = float(ndi.distance_transform_edt(~opened[span])[member].max()/unit)
        if wet:
            river_support = float(m.river[rr,cc].mean())
            if river_support >= .50:
                continue
            kind = 'channel' if len(contact) >= 2 else 'bay'
            if kind == 'channel' and size < THRESHOLDS[layer]['bay_N']:
                lobe = cut_lobe(phase, fragments, idx, (sy,sx), unit, THRESHOLDS[layer]['bay_N'])
                if lobe:
                    (sy,sx), local = lobe
                    size = np.count_nonzero(local)/unit**2
                    kind = 'bay'
        else:
            # A narrow land bridge and a dead-end spur are both narrow land.
            kind = 'peninsula'
        candidate = feature(kind, layer, sy, sx, local, unit, size, width,
                            attachments=int(len(contact)), reach_hexes=round(reach,3),
                            one_hex_fraction=opposite_fraction)
        if in_scope(candidate,box):
            found.append(candidate)
    return found


def rule(f, settings):
    size, length = f['size_hexes'], f['length_hexes']
    width = f['width_hexes']
    kind = f['kind']
    if kind == 'islet':
        return (settings['islet_min'] <= size < settings['islet_N'] and
                f['mainland_gap_hexes'] >= settings.get('islet_gap',0) and
                width <= settings.get('islet_width',float('inf')))
    if kind == 'pond':
        return (settings['pond_min'] <= size < settings['pond_N'] and
                width <= settings.get('pond_width',float('inf')) and
                length <= settings.get('pond_length',float('inf')))
    reach = f['reach_hexes']
    one = f['one_hex_fraction'] or 0
    if kind == 'channel':
        return (size >= settings['channel_min'] and length >= settings['channel_length'] and
                reach >= settings['channel_reach'] and one >= settings.get('channel_one',0))
    if kind == 'bay':
        return (settings['bay_min'] <= size < settings['bay_N'] and reach >= settings['bay_reach']
                and one >= settings.get('bay_one',0) and width <= settings.get('bay_width',2))
    return size >= settings['spur_min'] and reach >= settings['spur_reach'] and one >= settings.get('spur_one',0)


def detail(m, f, slots, routes, nearest_land):
    coords = np.array(f['cells'])
    cc,rr = coords.T
    vals = np.bincount(m.region[rr,cc], minlength=len(m.keys))
    key = m.keys[int(np.argmax(vals))]
    p = world_points(coords)
    ds = float(slots.query(p)[0].min()) if slots else None
    dr = float(routes.query(p)[0].min()) if routes else None
    proximity = min(v for v in (ds,dr,float('inf')) if v is not None)
    size = f['size_hexes']
    severity = 3 if ((size >= 7 and proximity <= 6) or
                     (size >= 2 and proximity <= 2) or (size >= 24 and proximity <= 18)) else (
        2 if size >= 4 or proximity <= 6 else 1)
    nearest_key = None
    nearby = coords[(~m.logic[rr,cc])]
    if nearest_land and (key == 'att_reg_terra_incognita' or key.startswith('att_sea_') and not len(nearby)):
        _, i = nearest_land[0].query(world_points([[f['col'],f['row']]]))
        nearest_key = nearest_land[1][int(i[0])].rsplit(':',1)[0]
    return dict(f, region_key=key, region_name=m.name(key),
                nearby_land_region_key=nearest_key,
                nearby_land_region_name=m.name(nearest_key) if nearest_key else None,
                area=geographic_area(key, f['col'], f['row']), severity=severity,
                settlement_distance_hexes=round(ds,2) if ds is not None else None,
                route_distance_hexes=round(dr,2) if dr is not None else None,
                logical_water_share=round(float(m.logic[rr,cc].mean()),3))


def fingerprint(flag):
    encoded = json.dumps(flag['sample_runs'],separators=(',',':')).encode()
    return blake2s(encoded,digest_size=8).hexdigest()


def sort_key(flag):
    ds, dr = flag['settlement_distance_hexes'], flag['route_distance_hexes']
    near = min(v for v in (ds,dr,float('inf')) if v is not None)
    return (-flag['severity'],float('inf') if near>18 else near,-flag['size_hexes'],
            flag['layer'],flag['kind'],flag['row'],flag['col'])


def audit(m, box, profile=False, wet=None):
    timings = {}
    land_hexes = {}
    stats, measurements, flags, allowances, settled = {}, [], [], [], []
    slots = cKDTree(world_points(m.slot_coords)) if len(m.slot_coords) else None
    routes = cKDTree(world_points(m.routes)) if len(m.routes) else None
    mains = [(key,value) for key,value in m.anchors.items() if key.endswith(':0')]
    nearest = (cKDTree(world_points([pos for _,pos in mains])),[key for key,_ in mains]) if mains else None
    c0,r0,c1,r1 = box
    for layer, water, unit in (('logic',m.logic,1),('visible',m.waterline() if wet is None else wet,PX)):
        start = perf_counter()
        scope_px = water[r0*unit:r1*unit,c0*unit:c1*unit]
        land_hexes[layer] = int(scope_px.size-np.count_nonzero(scope_px))/unit**2
        stats[layer] = {}
        for is_water in (False,True):
            phase = water if is_water else ~water
            labels, sizes, classes, st, found, protected = phase_components(
                m, phase, is_water, layer, unit, box, profile)
            settled.extend(protected)
            stats[layer]['water' if is_water else 'land'] = st
            found.extend(small_parts(m,phase,labels,sizes,classes,layer,unit,box,is_water))
            del labels, sizes, classes
            settings = THRESHOLDS[layer]
            for f in found:
                if profile:
                    measurements.append(f)
                if not rule(f, settings):
                    continue
                f = detail(m, f, slots, routes, nearest)
                key = (layer,f['kind'],f['col'],f['row'])
                allow = VANILLA_ALLOW.get(key) if m.retail else None
                if allow is not None and (fingerprint(f),f['width_hexes']) == allow[:2]:
                    allowances.append(dict(f, reason=allow[2], fingerprint=allow[0]))
                else:
                    flags.append(f)
        timings[layer] = round(perf_counter()-start,3)
    flags.sort(key=sort_key)
    for i,f in enumerate(flags,1):
        f['id'] = f'F{i:04d}'
    return dict(set=m.value, campaign=m.campaign, box=box, sources=m.sources,
                land_hexes=land_hexes, components=stats, protected_settlement_islands=settled,
                flags=flags, vanilla_allowances=allowances, timings=timings), measurements


def box_arg(values):
    fields = [part for value in values for part in re.split(r'[, :]+',value) if part]
    if len(fields) != 4:
        raise ValueError('Use --box C0,R0,C1,R1 (west,south,east,north; upper bounds excluded)')
    c0,r0,c1,r1 = map(int,fields)
    if min(c0,r0) < 0 or c1 <= c0 or r1 <= r0:
        raise ValueError('Box must have positive width and height and nonnegative coordinates')
    return c0,r0,c1,r1


def scope(m, requested):
    if requested is None:
        return [0 if m.retail else EAST,0,m.cols,m.rows]
    c0,r0,c1,r1 = requested
    if c0 >= m.cols or r0 >= m.rows or c1 > m.cols or r1 > m.rows:
        raise ValueError(f'Box is outside the campaign grid ({m.cols} columns by {m.rows} rows)')
    return list(requested)


def regression(now, before, box=None):
    def samples(flag):
        return { (r,c) for r,c0,c1 in flag['sample_runs'] for c in range(c0,c1) }
    found = defaultdict(list)
    base_cells = [samples(f) for f in before]
    for i,f in enumerate(before):
        c,r = f['col'],f['row']
        for y in range(r//8-1,r//8+2):
            for x in range(c//8-1,c//8+2):
                found[f['layer'],f['kind'],x,y].append(i)
    pairs = []
    for j,f in enumerate(now):
        a = samples(f)
        c,r = f['col'],f['row']
        for i in found[f['layer'],f['kind'],c//8,r//8]:
            prior = before[i]
            b = base_cells[i]
            share = len(a & b) / min(len(a),len(b))
            move = np.hypot(c-prior['col'],r-prior['row'])
            ratio = min(f['size_hexes'],prior['size_hexes'])/max(f['size_hexes'],prior['size_hexes'])
            if share >= .40 or (move <= 2 and ratio >= .45):
                pairs.append((-share,move,-ratio,j,i))
    matched, used = {}, set()
    for _,_,_,j,i in sorted(pairs):
        if j not in matched and i not in used:
            matched[j] = before[i]
            used.add(i)
    new, worse = [], []
    for j,f in enumerate(now):
        prior = matched.get(j)
        if prior is None:
            new.append(f)
            continue
        reasons = []
        if f['severity'] > prior['severity']:
            reasons.append('severity_increased')
        grew = f['size_hexes'] > prior['size_hexes'] + .001
        if grew:
            reasons.append('area_grew')
        if f['kind'] in ('bay','channel','peninsula'):
            if f['length_hexes'] > prior['length_hexes'] + .001:
                reasons.append('length_grew')
            if (f['width_hexes'] < prior['width_hexes'] - .001 and
                    (f['kind'] == 'channel' or
                     f['size_hexes'] >= prior['size_hexes'] and f['length_hexes'] >= prior['length_hexes'])):
                reasons.append('neck_narrowed')
        if reasons:
            worse.append(dict(f, regression_reasons=reasons, previous_id=prior['id'],
                              previous_size_hexes=prior['size_hexes'],
                              previous_width_hexes=prior['width_hexes'],
                              previous_length_hexes=prior['length_hexes'],
                              previous_severity=prior['severity']))
    resolved = sum(i not in used and (box is None or in_scope(flag,box))
                   for i,flag in enumerate(before))
    return dict(new=new,worse=worse,resolved=resolved,matched=len(used))


def summarise(report, diff=None):
    flags = report['flags']
    failed = flags if diff is None else diff['new'] + diff['worse']
    report['status'] = 'FAIL' if failed else 'PASS'
    report['counts'] = {
        'total':len(flags), 'blocking':len(failed),
        'by_kind':{kind:sum(f['kind']==kind for f in flags) for kind in KINDS},
        'by_layer':dict(Counter(f['layer'] for f in flags)),
        'by_area':dict(Counter(f['area'] for f in flags)),
        'by_severity':dict(Counter(f['severity'] for f in flags)),
    }
    if diff is not None:
        report['regression'] = diff


def setup(root):
    if not root:
        raise ValueError('Set R to the project root or supply --root PATH')
    root = Path(root).expanduser().resolve()
    if not (root/'pytools/t1_mapdata.py').is_file():
        raise ValueError(f'Invalid project root: {root}')
    if shutil.disk_usage(Path(__file__).resolve().parent).free < 40*1024**3:
        raise ValueError('Less than 40 GiB available on the output volume')
    sys.path[:0] = [str(root/'tools'),str(root/'pytools')]
    game = Path(os.environ.get('ATTILA_GAME_DATA',
        str(Path.home()/'Library/Application Support/Steam/steamapps/common/Total War Attila/TotalWarAttilaData/data')))
    return root, game


def baseline_flags(m, box):
    c0,r0,c1,r1 = box
    overlap = [max(0,c0-2),max(0,r0-2),min(m.cols,c1+2),min(m.rows,r1+2)]
    if overlap[0] >= overlap[2] or overlap[1] >= overlap[3]:
        return []
    report, _ = audit(m,overlap)
    return report['flags']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('set', help='Map .pack, directory of .packs, or vanilla')
    parser.add_argument('--base', help='Only new or worse findings fail')
    parser.add_argument('--box', nargs='+', metavar='HEX',
                        help='C0,R0,C1,R1 (west,south,east,north; upper bounds excluded)')
    parser.add_argument('--json', action='store_true', help='Write the report to stdout as JSON')
    parser.add_argument('--root', default=os.environ.get('R'), help='Project root, also accepted via R')
    args = parser.parse_args()
    start = perf_counter()
    try:
        root, game = setup(args.root)
        m = SurveyMap(root,args.set,game)
        box = scope(m,box_arg(args.box) if args.box else None)
        report, _ = audit(m,box)
        diff = None
        if args.base:
            if args.base == args.set or (args.base != 'vanilla' and args.set != 'vanilla' and
                                        Path(args.base).resolve() == Path(args.set).resolve()):
                prior_flags = report['flags']
            else:
                baseline = SurveyMap(root,args.base,game)
                prior_flags = baseline_flags(baseline,box)
            diff = regression(report['flags'],prior_flags,box)
            diff['base'] = args.base
        summarise(report,diff)
    except (OSError, KeyError, ValueError, IndexError, struct.error, AssertionError, TypeError) as err:
        print(f'FRAG_GATE ERROR {err}',file=sys.stderr)
        return 2
    report['elapsed_seconds'] = round(perf_counter()-start,3)
    print(f'FRAG_GATE {report["status"]} flags={report["counts"]["total"]} '
          f'blocking={report["counts"]["blocking"]} '
          + ' '.join(f'{kind}={n}' for kind,n in report['counts']['by_kind'].items())
          + (f' new={len(diff["new"])} worse={len(diff["worse"])}' if diff else '')
          + f' elapsed={report["elapsed_seconds"]:.3f}s',file=sys.stderr if args.json else sys.stdout)
    if args.json:
        json.dump(report,sys.stdout,ensure_ascii=False,separators=(',',':'))
        print()
    return 1 if report['status'] == 'FAIL' else 0


if __name__ == '__main__':
    sys.exit(main())

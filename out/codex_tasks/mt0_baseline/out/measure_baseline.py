"""Read-only regional measurements of retail Attila and the pinned v18b map."""
from collections import Counter, defaultdict
from functools import lru_cache
import io
import json
from hashlib import sha256
from pathlib import Path
import re
import struct
import sys

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from PIL import Image

from mt_lib import ROOT, Campaign, Packs, base_paths, stock_paths, tile_family, tile_shape
import t1_mapdata as md_format
from t2_ppd import DIRS, PPD_MAGIC, PPD_VERSION

OUT = Path(__file__).resolve().parent
R6 = ROOT / 'out/build/east_geo_r6'
sys.path[:0] = [str(ROOT / 'out/codex_tasks/r2c_road_art_gate/out/tools'),
                str(R6 / 'w21/v12/rivers'), str(R6 / 'tiles')]
from road_art_gate import place, road_graph, road_runs, shape_info, stroke
from river_chain import learn
from build_alpha_lakes import DB_NAME, parse_database

FITTED = json.loads((R6 / 'tiles/fitted_sizes.json').read_text())
FLAGS = {int(k): tuple(v) for k, v in json.loads(
    (R6 / 'w23/world/r8/data/road_flag_map.json').read_text()).items()}
RIVER = ['river', 'river_start', 'river_mouth', 'river_crossing']
WATER_MATERIALS = ['sea', 'water29', 'lake09']
LAKES = ROOT / ('out/channel/runtime-home/Library/Application Support/Feral Interactive/'
                'Total War ATTILA/VFS/Local/mods/zz_xiyu_y_lakes09.pack')

# The box bounds are (west, east, south, north), inclusive hex coordinates.
STOCK_SITES = {
    'thrace_coast': ('色雷斯海岸', 'coast', (458, 522, 336, 373), (493, 345)),
    'aegean': ('爱琴海群岛', 'coast', (450, 505, 298, 344), (474, 316)),
    'danube': ('多瑙河·维米纳齐乌姆', 'river', (405, 470, 413, 447), (444, 430)),
    'nile_delta': ('尼罗河三角洲', 'river', (532, 559, 183, 210), (544, 201)),
    'van': ('凡湖', 'lake', (699, 730, 322, 347), (713, 333)),
    'caucasus': ('高加索', 'mountain', (675, 747, 388, 428), None),
    'alps': ('阿尔卑斯', 'mountain', (261, 345, 443, 498), None),
    'sirmium': ('西尔米乌姆·潘诺尼亚平原', 'plain', (406, 449, 430, 458), None),
    'thrace_plain': ('色雷斯平原', 'plain', (461, 512, 372, 398), None),
    'black_sea_steppe': ('黑海北岸草原', 'steppe', (530, 619, 458, 499), None),
    'syria': ('叙利亚干旱区', 'arid', (640, 703, 235, 288), None),
    'egypt': ('埃及干旱区', 'arid', (521, 576, 153, 190), None),
}
EAST_SITES = {
    'bohai': ('渤海', 'coast', (1654, 1718, 479, 521), (1690, 499)),
    'yangtze_mouth': ('长江口', 'coast', (1697, 1750, 371, 413), (1735, 399)),
    'taiwan_strait': ('台湾海峡', 'coast', (1672, 1742, 262, 319), (1718, 293)),
    'korea': ('朝鲜西岸', 'coast', (1762, 1814, 433, 490), (1777, 455)),
    'seto': ('濑户内海', 'coast', (1865, 1950, 398, 450), (1900, 425)),
    'yellow': ('洛阳至延津·黄河', 'river', (1577, 1640, 420, 455), (1598, 437)),
    'yangtze': ('建康至京口·长江', 'river', (1678, 1707, 378, 399), (1691, 388)),
    'huai': ('寿阳·淮河', 'river', (1635, 1685, 386, 420), (1645, 396)),
    'han': ('襄阳·汉水', 'river', (1569, 1618, 368, 405), (1591, 389)),
    'taihu': ('太湖', 'lake', (1700, 1731, 366, 386), (1712, 374)),
    'qinghai': ('青海湖', 'lake', (1398, 1449, 445, 486), (1416, 465)),
    'qinling': ('秦岭', 'mountain', (1496, 1573, 385, 426), None),
    'sichuan_rim': ('四川盆地西北山缘', 'mountain', (1433, 1490, 364, 408), None),
    'juyong': ('居庸关与燕山', 'mountain', (1626, 1673, 499, 535), None),
    'huabei': ('华北·邺城平原', 'plain', (1620, 1672, 429, 470), None),
    'yingchuan': ('颍川平原', 'plain', (1604, 1653, 399, 435), None),
    'guanzhong': ('关中平原', 'plain', (1515, 1578, 420, 453), None),
    'jiangnan': ('江南低地', 'plain', (1660, 1712, 352, 385), None),
    'sichuan': ('四川盆地', 'plain', (1463, 1512, 337, 375), None),
    'lingnan': ('岭南·珠江低地', 'plain', (1583, 1635, 246, 279), None),
    'korea_plain': ('朝鲜西部低地', 'plain', (1794, 1824, 438, 481), None),
    'japan_plain': ('近畿及濑户沿岸低地', 'plain', (1893, 1956, 411, 447), None),
    'mobei': ('漠北草原', 'steppe', (1455, 1528, 612, 677), None),
    'dongbei': ('辽东东北林地', 'steppe', (1712, 1775, 504, 548), None),
    'hexi': ('河西走廊', 'arid', (1380, 1455, 464, 516), None),
    'gobi': ('戈壁', 'arid', (1460, 1550, 500, 548), None),
    'tibet': ('青藏高地', 'arid', (1400, 1461, 334, 396), None),
    'xiyu': ('西域·塔里木盆地', 'arid', (1175, 1340, 464, 548), None),
}

METHODS = {
    'water_rule': '原版海岸复用 COAST1 的 3522 岸线，两框的远岸海面图×4众数为 0；原版内河和东部同时检查 3522、4×邻近水材质支持的双线性海面。',
    'depth': '从选中水体到干岸的欧氏距离按 1–10 高精度像素分桶，每桶取原始高度和相对本地水面的水深四分位。',
    'surf': '以离岸 32 高精度像素内的湿区为分母，统计海面图乘四后高于本框远岸水位 96 的比例，另列占全部湿区比例和原有非零比例。',
    'shore': '在有至少 1 干 1 湿的岸段计原始水平、垂直像素边数，除以 σ3 高斯模糊再过半阈值后的对应边数，框边不计入岸长。',
    'coast_tile': '岸线 1 地块格以内相交的贴花按放置记录计；密度使用岸长÷8 为六角格，另列原门禁使用的地块格近邻与 2.25 阈值。',
    'sand_square': '在离岸不超过 8 像素的浅沙族和 sbank 上找完整 2×2 地块格，同层向四边连通的 2×2 命中合并为一处；这是材质加形状计数。',
    'river_width': '在独立或走廊内的河水掩码做欧氏距离变换，取沿估计主流方向每条横截面最深处的岸距两倍并减去 1 像素。',
    'terrain': '六角格中心读高度，半径 12 格方窗内陆地第 20 分位作谷底（高度以 256 为一档），坡度取六个实际邻格中心的最大绝对高度差除以对应像素间距。',
    'H': '高加索和阿尔卑斯不可行走陆格中，先取四分之一格以上被山体模型覆盖的岩山样本；相对高度和坡度各取第 25 分位。两项均达到门槛，或有山体贴花且两项均达到门槛的 75%，记为明显高山。',
    'plain': '高精度高度图 33×33 像素窗口标准差，在可通行且无水的六角中心取中位，标准差小于 150 的格算平地。',
    'treeline': '每个山框在陆地表面按 1000 高度值分带统计树密度；以 10000 以上最后一个至少 100 格陆地且每千格不少于 10 树的带上界为林线估算，另列树高第 95 分位。',
    'palette': '地面第 6 层优先落较小地块，按干地六角格中心统计色族和气候号；相邻地块格异色边去重，以第 6 层覆盖的陆地地块格为分母。',
    'farms': '在第 6 层农田地块的中心量到最近城镇主槽中心的欧氏距离，以 0–3、3–6、6–9、9 格外计数。',
    'forest': '在树表中按树种计记录，并用真实树坐标到道路贴花中心线和城心分别量 1.5、3 六角格；一个记录可能代表一簇树。',
    'roads': '第 7 层区分原版 roads_climate 和旧 roads，按原模型名尺寸及气候号计；逻辑路网在路口、城、端点切段，沿段就近采集道路贴花气候码。',
    'small_rivers': '数第 7 层 river 系列；沿用 river_chain 从原版学习首尾接法，普通贴花的失接端扣除邻近可见水体及跨框接头；平行近邻对是疑似双线，另报完全重复。',
    'sea_colour': '海色图最高档 BGRA 直接取水域对应色格；报告 BGR 通道均值、分位数和和基线差。',
    'settlements': '由同包 map_data 取城镇主槽逻辑坐标，用 map11 校准查城心水面、最近水岸距离和半径 16 像素方框水占比。',
    'markers': '逐条将路径标记换算到高精度高度，再按 reground11 的线性比例换算高度；原版道具相对高度按类型保留，未立体核验前仅给贴地审计统计。',
}


def describe(a, pct=(10, 25, 50, 75, 90)):
    a = np.asarray(a)
    return dict(n=int(a.size), **({f'p{p}': round(float(v), 3)
                                  for p, v in zip(pct, np.percentile(a, pct))} if a.size else {}))


def divide(n, d):
    return round(float(n / d), 5) if d else None


def counts(a):
    keys, values = np.unique(a, return_counts=True)
    return {str(k): int(v) for k, v in zip(keys, values)}


def shares(c):
    return {k: divide(v, sum(c.values())) for k, v in c.items()}


def ppd_types(raw):
    magic, ver, names = struct.unpack_from('<QIi', raw)
    if (magic, ver) != (PPD_MAGIC, PPD_VERSION):
        raise ValueError('Unexpected pathfinding header')
    pos = 16
    for _ in range(names):
        pos += 4 + struct.unpack_from('<i', raw, pos)[0]
    w, h = struct.unpack_from('<HH', raw, pos)
    return np.frombuffer(raw, np.uint8, (w*h)*8, pos+4)[7::8].reshape(h, w) >> 4


def town_records(model):
    cities = {}
    for rec in model.region_records():
        kids = rec.kids()
        if kids[1].value or not kids[15].value:
            continue
        slot = kids[16].kids()[1].groups
        if slot:
            cities[kids[0].value] = [int(c.value) for c in slot[0][1][0].kids()[:2]]
    return cities


def edge_length(mask):
    return int(np.count_nonzero(mask[:, 1:] != mask[:, :-1])
               + np.count_nonzero(mask[1:] != mask[:-1]))


def roughness(mask, pad):
    core = np.s_[pad:-pad, pad:-pad]
    length = edge_length(mask[core])
    smooth = edge_length((ndi.gaussian_filter(mask.astype(np.float32), 3) > .5)[core])
    return {'px': length, 'sigma3_px': smooth, 'ratio': divide(length, smooth)}


def nearest_water_component(mask, s, radius):
    labels, n = ndi.label(mask)
    if not n:
        return np.zeros_like(mask), None
    if s is None:
        chosen = np.bincount(labels.ravel())[1:].argmax()+1
        return labels == chosen, None
    y, x = s
    yt, xt = max(0, y-radius), max(0, x-radius)
    a, b = np.nonzero(mask[yt:y+radius+1, xt:x+radius+1])
    if not len(a):
        return np.zeros_like(mask), None
    a, b = a+yt, b+xt
    i = np.argmin((a-y)**2+(b-x)**2)
    return labels == labels[a[i], b[i]], [int(b[i]), int(a[i])]


def stretch(mask, factor):
    return mask.repeat(factor, 0).repeat(factor, 1)


class Map:
    def __init__(self, campaign, stock):
        self.stock = stock
        self.campaign = campaign
        self.coords = campaign.coords
        self.height, self.surface, self.colour = campaign.height(), campaign.surface(), campaign.sea_colour()
        tiles = campaign.tiles()
        self.tw, self.th, self.w, self.h = tiles.dimensions
        self.names = np.asarray(tiles.names)
        fs = [tile_family(s) for s in tiles.names]
        self.families, family = np.unique(fs, return_inverse=True)
        self.records = tiles.records
        self.r, self.c = tiles.rc
        self.s = tiles.records['s']
        self.f = family[self.s]
        self.layer = tiles.records['a']
        self.flags = tiles.records['f']
        self.climate = tiles.records['b']
        self.sizes = np.asarray([FITTED.get(s) or max(tile_shape(s)) for s in tiles.names])
        self.k = self.sizes[self.s]
        self.model = md_format.MapDataModel(md_format.parse_esf(campaign.packs.read(campaign.map+'map_data.esf')))
        self.grid = np.frombuffer(self.model.grid, np.uint8).reshape(self.h, self.w, 7)
        self.city = town_records(self.model)
        self.city_tree = cKDTree(list(self.city.values()))
        self.ht = ppd_types(campaign.packs.read(campaign.map+'pathfinding.ppd'))
        assert self.ht.shape == (self.h, self.w)
        self.land_region = (self.grid[:, :, 0].astype(np.uint16) +
                            256*(self.grid[:, :, 1] & 1).astype(np.uint16)) < self.model.land_prefix()
        self.ground1, self.ground6 = self.ground(1), self.ground(6)
        self.wbase = np.isin(self.ground1, self.family_ids(WATER_MATERIALS))
        self.peaks = (self.layer == 7) & np.isin(self.f, self.family_ids([f for f in self.families if f.endswith('_mountains')]))
        self.peak_area = self.cover(self.peaks, (0, self.th, 0, self.tw))
        tree_header, tree_models = campaign.trees()
        self.tx, self.ty = self.coords.tree_to_pixel(tree_header,
                        np.concatenate([a['x'] for _, a in tree_models]), np.concatenate([a['z'] for _, a in tree_models]))
        self.tree_c, self.tree_r = self.coords.pixel_to_hex(self.tx, self.ty)
        self.tree_family = np.repeat([re.split(r'[\\/]', n)[3] for n, _ in tree_models],
                                     [len(a) for _, a in tree_models])
        self.cast_centres()
        self.road_map()

    def family_ids(self, names):
        return np.flatnonzero(np.isin(self.families, names))

    def ground(self, layer):
        result = np.full((self.th, self.tw), -1, np.int16)
        indices = np.flatnonzero(self.layer == layer)
        one = indices[self.k[indices]==1]
        for k in sorted(np.unique(self.k[indices]), reverse=True):
            if k > 1:
                for i in indices[self.k[indices]==k]:
                    r, c = self.r[i], self.c[i]
                    result[r:r+k, c:c+k] = self.f[i]
        result[self.r[one], self.c[one]] = self.f[one]
        return result

    def cover(self, select, box):
        r0, r1, c0, c1 = box
        result = np.zeros((r1-r0, c1-c0), bool)
        inside = select & (self.r < r1) & (self.r+self.k > r0) & (self.c < c1) & (self.c+self.k > c0)
        for i in np.flatnonzero(inside):
            r, c, k = self.r[i], self.c[i], self.k[i]
            result[max(0,r-r0):r+k-r0, max(0,c-c0):c+k-c0] = True
        return result

    def surface_box(self, y0, y1, x0, x1):
        ys, xs = (np.arange(y0, y1)-.5)/2, (np.arange(x0, x1)-.5)/2
        j, i = max(0, int(ys[0])), max(0, int(xs[0]))
        surface = self.surface[j:int(np.ceil(ys[-1]))+1, i:int(np.ceil(xs[-1]))+1].astype('f4')
        return 4 * ndi.map_coordinates(surface, np.broadcast_arrays(ys[:, None]-j, xs[None, :]-i), order=1, mode='nearest')

    def water_box(self, y0, y1, x0, x1):
        h = self.height[y0:y1, x0:x1]
        surface = self.surface_box(y0, y1, x0, x1)
        yy, xx = np.arange(y0,y1)//4, np.arange(x0,x1)//4
        support = self.wbase[np.ix_(yy,xx)]
        near_support = self.wbase
        # Allow the next ground cell for shore transitions under the shoreline decals.
        window = near_support[max(0, yy[0]-1):yy[-1]+2, max(0, xx[0]-1):xx[-1]+2]
        adjacent = ndi.maximum_filter(window, 3)[np.ix_(yy-max(0, yy[0]-1), xx-max(0, xx[0]-1))]
        raw = h < surface
        floor = h < np.maximum(3522, surface)
        wet = (h < 3522) | (raw & (support if self.stock else adjacent))
        return h, surface, wet, raw, floor, support

    def cast_centres(self):
        y = (self.h-np.arange(self.h))*8
        x = 8*np.arange(self.w)+4
        self.z = self.height[np.ix_(y,x)].astype('f4')[::-1]
        ty, tx = y//4, x//4
        support = ndi.maximum_filter(self.wbase,3)[np.ix_(ty,tx)][::-1]
        raw = self.surface[np.ix_(y//2,x//2)].astype('f4')[::-1]*4
        self.wet_centres = (self.z < raw) & support
        # Height 0 around the active east raster can lie on land-class hexes.
        # Keep land for movement analysis according to the PPD and exclude
        # visible water only when the terrain carries its material.
        self.wet_centres |= (self.z < 3522) & support
        self.land = self.land_region & ~self.wet_centres & ~np.isin(self.ht, (1, 8))
        self.imp = self.land & np.isin(self.ht, (2, 5))
        self.walk = self.land & np.isin(self.ht, (0, 3, 4, 7))
        self.coverage = np.zeros_like(self.z)
        for dy in (-1,0):
            for dx in (-1,0):
                self.coverage += self.peak_area[np.ix_(ty+dy,tx+dx)][::-1] * .25
        tmp = np.where(self.land, self.z, 65535).astype('u2')
        # 20% quantile of a 25x25 neighbourhood; use fixed-bin integral counts
        # with a binary refinement by bin, to avoid a large full-map rank filter.
        self.relief = self.z - valley_floor(tmp, self.land)
        self.slope = hex_slopes(self.z)

    def road_map(self):
        self.road_mask = (self.layer == 7) & np.isin(self.f, self.family_ids(['roads', 'roads_climate']))
        self.river_mask = (self.layer == 7) & np.isin(self.f, self.family_ids(RIVER))
        all_lines, line_idx = [], []
        for i in np.flatnonzero(self.road_mask):
            path = self.names[self.s[i]]
            family, name = path.split('\\')[3:5]
            w, h = tile_shape(path)
            kind, opens = shape_info(family, name, w, h)
            ends, (rh, rw) = place(opens, self.r[i], self.c[i], w, h, int(self.flags[i]), FLAGS)
            if kind in ('junction', 'end'):
                centre = (*np.mean(np.asarray(ends)[:, :2], axis=0),0,0) if kind=='junction' else (
                    self.r[i]+rh/2,self.c[i]+rw/2,0,0)
                line = np.concatenate([stroke(centre, end)[::3] for end in ends])
            else:
                line = stroke(*ends)[::3]
            all_lines.append(line)
            line_idx.extend([i]*len(line))
        y, x = np.concatenate(all_lines).T
        self.road_tree = cKDTree(np.c_[x/2, self.h-y/2])
        self.road_indices = np.asarray(line_idx)
        self.runs = []
        cities = {tuple(pos) for pos in self.city.values()}
        for chain in road_runs(road_graph(self.grid, 0, self.w)):
            cuts = [0] + [i for i in range(1,len(chain)-1) if chain[i] in cities] + [len(chain)-1]
            for a,b in zip(cuts,cuts[1:]):
                segment = np.asarray(chain[a:b+1])
                d, ix = self.road_tree.query(segment + [0.5,0])
                self.runs.append((segment, self.climate[self.road_indices[ix[d<=1.0]]], int((d<=1.0).sum())))

    def selected(self, box, at_centre=False):
        west, east, south, north = box
        r, c = self.r, self.c
        if at_centre:
            r, c = r+self.k/2, c+self.k/2
        x, y = self.coords.pixel_to_hex(c*4, r*4)
        return (x>=west)&(x<=east)&(y>=south)&(y<=north)

    def hist_parts(self, pick):
        parts = Counter()
        for l, f in zip(self.layer[pick], self.f[pick]):
            parts[f'a={l} {self.families[f]}'] += 1
        return dict(parts.most_common())


def hex_slopes(height):
    slopes = np.zeros_like(height)
    h,w = height.shape
    for parity, directions in enumerate(DIRS):
        cc = np.arange(parity,w,2)
        for dc,dr in directions:
            keep = (cc+dc>=0)&(cc+dc<w)
            c = cc[keep]
            rows = slice(max(0,-dr),min(h,h-dr))
            neighbours = slice(max(0,dr),min(h,h+dr))
            delta = np.abs(height[neighbours,c+dc]-height[rows,c])/(8*np.hypot(dc,dr))
            slopes[rows,c] = np.maximum(slopes[rows,c],delta)
    return slopes


def valley_floor(height, land):
    # Approximate the local valley quantile in 256-unit bands, over land pixels only.
    total = ndi.uniform_filter(land.astype('f4'), size=25)
    floor = np.full(height.shape, 65535, 'f4')
    for upper in range(256, int(height[land].max())+256, 256):
        fraction = ndi.uniform_filter((height < upper).astype('f4'), size=25)
        take = (floor==65535) & (total>0) & (fraction >= .2*total)
        floor[take] = upper-128
        if np.all(floor[land] != 65535):
            break
    return floor


def map_window(m, box, pad=24):
    c0,c1,r0,r1 = box
    y0, y1 = (m.h-r1)*8-4, (m.h-r0)*8+4
    x0, x1 = 8*c0, 8*(c1+1)
    return y0-pad,y1+pad,x0-pad,x1+pad


def lake_material(m, box):
    y0,y1,x0,x1=box
    retail = stock_paths()[0].parent
    retail_assets = [retail/f for f in ('tiles.pack','tiles2.pack','tiles3.pack','tiles4.pack','terrain.pack','terrain2.pack')]
    paths = retail_assets if m.stock else [LAKES, *retail_assets]
    family = ['lakes'] if m.stock else ['lake09','water29']
    select = ((m.layer == (7 if m.stock else 1)) &
              np.isin(m.f,m.family_ids(family)) & (4*m.r < y1) &
              (4*(m.r+m.k) > y0) & (4*m.c < x1) & (4*(m.c+m.k) > x0))
    mask = np.zeros((y1-y0,x1-x0),bool)
    sources = Counter()
    with Packs(paths) as p:
        _, _, definitions = parse_database(p.read(DB_NAME))

        @lru_cache(maxsize=64)
        def stamped(name, flag):
            d = definitions[name]
            if d.alpha and d.alpha in p._index:
                with Image.open(io.BytesIO(p.read(d.alpha))) as img:
                    channel = img.convert('RGBA').getchannel('B')
                    if not m.stock:
                        u = channel.width//3
                        channel = channel.crop((u,u,channel.width-u,channel.height-u))
                    channel = channel.resize((4*d.width,4*d.height), Image.Resampling.BILINEAR)
                    a = np.asarray(channel)[::-1] >= 128
                label = 'painted_alpha'
            elif d.mask:
                a = stretch(np.array(list(d.mask)).reshape(d.height,d.width)=='1',4)
                label = 'tile_db_occupancy'
            else:
                a = np.ones((d.height*4,d.width*4),bool)
                label = 'solid_model'
            angle,mirrored = FLAGS[flag & ~4]
            if mirrored ^ bool(flag & 4):
                a = a[:,::-1]
            return np.rot90(a,-angle),label

        for i in np.flatnonzero(select):
            key = m.names[m.s[i]].rsplit('\\',1)[0]
            if key not in definitions:
                continue
            a,label = stamped(key,int(m.flags[i]))
            dy,dx = int(m.r[i])*4-y0,int(m.c[i])*4-x0
            r0,r1 = max(dy,0),min(dy+a.shape[0],mask.shape[0])
            c0,c1 = max(dx,0),min(dx+a.shape[1],mask.shape[1])
            if r0<r1 and c0<c1:
                mask[r0:r1,c0:c1] |= a[r0-dy:r1-dy,c0-dx:c1-dx]
                sources[label] += 1
    return mask,dict(sources)


def water_site(m, name, kind, box, seed):
    pad = 32
    y0,y1,x0,x1 = map_window(m, box, pad)
    h, s, wet, raw, floor, support = m.water_box(y0,y1,x0,x1)
    lake_sources = None
    if name in ('van','qinghai'):
        lake, lake_sources = lake_material(m, (y0,y1,x0,x1))
        wet |= lake
    if kind == 'coast' and m.stock:
        # Match the coast tiles of the stock main campaign. High local
        # values near the shore belong to the surf data.
        wet = h < 3522
    if kind == 'river':
        # Remove the open-ocean shelf in the Nile delta by cutting off the
        # north of this registered inland cross-section.
        if name == 'nile_delta':
            wet[:pad] = False
    sample = None
    if seed is not None:
        a,b = m.coords.hex_to_pixel(*seed)
        sample = int(b-y0), int(a-x0)
    body, used = nearest_water_component(wet, sample, 64)
    if kind=='coast' and m.stock:
        # One marine frame can contain several pieces separated by peninsulas
        # or the box boundary. Retain substantial water pieces with sea floor.
        labels, _ = ndi.label(wet)
        area = np.bincount(labels.ravel())
        exposed = np.bincount(labels[support],minlength=len(area))
        sea_parts = (area>=64) & (exposed>=.15*area)
        sea_parts[0] = False
        body = sea_parts[labels]
    # Count interrupted river channels too if separated by a dry bridge/ford:
    # keep components that approach the selected branch within 16 HQ pixels.
    if kind=='river' and body.any():
        nearby = ndi.maximum_filter(body, 33)
        labels, _ = ndi.label(wet)
        connected = np.unique(labels[nearby & wet])
        body = np.isin(labels, connected[connected!=0])
    core = np.s_[pad:-pad,pad:-pad]
    r = {'shoreline': roughness(body,pad), 'wet_px': int(body[core].sum()),
         'water_seed_hex': seed, 'matched_water_seed_hq_xy': [used[0]+x0, used[1]+y0] if used else None}
    if lake_sources is not None:
        r['lake_mask_source_records'] = lake_sources
    if not body[core].any() or not r['shoreline']['px']:
        return r | {'status': 'no_selected_shore_in_box'}
    distance = (ndi.distance_transform_edt(wet)-.5)[core]
    bd = body[core]
    shore_px = r['shoreline']['px']
    level = np.maximum(3522,s) if not m.stock or kind!='coast' else np.full(s.shape,3522)
    depth = (level-h)[core]
    hc, sc = h[core], s[core]
    r['water_evidence_candidates_px'] = {
        'raw_4x_wet_px': int(raw[core].sum()),
        'floor_only_added': int((floor & ~raw)[core].sum()),
        'raised_over_3522': int((raw & (h>=3522))[core].sum()),
        'raw_without_layer1_water': int((raw & ~support)[core].sum()),
    }
    if kind in ('coast','lake'):
        r['profile_1_to_10_hq_px'] = {}
        for d in range(1,11):
            sel = bd & (distance>=d-1) & (distance<d)
            r['profile_1_to_10_hq_px'][str(d)] = {
                'bed_height':describe(hc[sel],(25,50,75)), 'depth':describe(depth[sel],(25,50,75)) if lake_sources is None else None}
        near = bd & (distance <= 32)
        far = bd & (distance > 48)
        if not far.any():
            far = bd & (distance >= np.quantile(distance[bd], .9))
        mode = Counter(np.rint(sc[far]/4).astype('i4')).most_common(1)
        level_far = mode[0][0]*4 if mode else None
        r['surf'] = {'far_surface_mode_x4': level_far, 'far_wet_px':int(far.sum()), 'near_wet_px': int(near.sum()),
                     'near_surface_nonzero_share': divide((near & (sc>0)).sum(),near.sum()),
                     'high_share_near_wet': divide((near & (sc>level_far+96)).sum(), near.sum()) if mode else None,
                     'high_share_all_wet': divide((near & (sc>level_far+96)).sum(), bd.sum()) if mode else None,
                     'near_surface_x4': describe(sc[near])}
    if kind=='river':
        horizontal = box[1]-box[0] >= box[3]-box[2] and name != 'nile_delta'
        width = (2*np.where(bd,distance,0).max(axis=0 if horizontal else 1))
        r['width_hq_px'] = describe(width[width>0])
        r['width_hq_px']['nonempty_sections'] = int((width>0).sum())
    tc0,tc1 = (x0+pad)//4,(x1-pad)//4
    tr0,tr1 = (y0+pad)//4,(y1-pad)//4
    rr, cc = np.indices((tr1-tr0,tc1-tc0))
    maps = (rr*4+pad+2, cc*4+pad+2)
    ring = (ndi.distance_transform_edt(body)+ndi.distance_transform_edt(~body))[maps] <= 5
    footprint = [(i,int(m.r[i]-tr0),int(m.c[i]-tc0),int(m.k[i])) for i in np.flatnonzero(
        (m.r < tr1) & (m.r+m.k > tr0) & (m.c < tc1) & (m.c+m.k > tc0))]
    parts = np.zeros(len(m.s),bool)
    for i, yy, xx, k in footprint:
        parts[i] = ring[max(yy,0):yy+k,max(xx,0):xx+k].any()
    r['shore_tiles'] = m.hist_parts(parts)
    r['all_tiles_with_centre_in_box'] = m.hist_parts(m.selected(box,True))
    r['a1_water_mat_cover_wet'] = divide((bd & support[core]).sum(), bd.sum())
    r['cliff_per_100_hex_shore'] = divide(800*r['shore_tiles'].get('a=7 cliff_custom',0),shore_px)
    coast = parts & (m.layer==7) & np.isin(m.f,m.family_ids(['sea_coast']))
    xy = np.c_[m.c[coast],m.r[coast]]
    nn = cKDTree(xy).query(xy,k=2)[0][:,1] if len(xy)>1 else np.array([])
    footprint_states = Counter()
    for i in np.flatnonzero(coast):
        dy,dx=4*m.r[i]-y0,4*m.c[i]-x0
        k=4*m.k[i]
        pix=wet[max(0,dy):dy+k,max(0,dx):dx+k]
        footprint_states['pure_water' if pix.all() else 'mixed' if pix.any() else 'pure_dry'] += 1
    r['sea_coast'] = {'count':int(coast.sum()),'per_100_hex_shore':divide(800*coast.sum(),shore_px),
                      'model':counts(m.names[m.s[coast]]),'flags':counts(m.flags[coast]),
                      'climate':counts(m.climate[coast]),
                      'nearest_tile_cells':describe(nn), 'nearest_hex':describe(nn/2),
                      'isolated_gt_2_25_tile_cells':int((nn>2.25).sum()) if len(nn) else len(xy),
                      'footprint_vs_water':dict(footprint_states), 'odd_col':int((m.c[coast]%2).sum())}
    box_tile = tr0,tr1,tc0,tc1
    a3=m.cover((m.layer==3)&np.isin(m.f,m.family_ids(['sea'])),box_tile)
    art=m.cover(m.layer==7,box_tile)
    r['bare_a3_tiles_near_shore'] = int((a3 & ring & ~art).sum())
    shore_range = (ndi.distance_transform_edt(body)+ndi.distance_transform_edt(~body))[maps] <= 8
    sand_names = [i for i in m.families if i.startswith('sbank') or i in ('sand_01','sand_02','sand_03','sand_04')]
    z6 = m.ground6[tr0:tr1,tc0:tc1]
    z1 = m.ground1[tr0:tr1,tc0:tc1]
    shallow = np.isin(z6,m.family_ids(sand_names)) | np.isin(z1,m.family_ids([f for f in m.families if f.startswith('sbank')]))
    sq = shallow & shore_range
    sq22 = sq[:-1,:-1] & sq[1:,:-1] & sq[:-1,1:] & sq[1:,1:]
    r['light_square_candidates'] = int(ndi.label(sq22)[1])
    r['land_tile_centres_over_deep_water'] = int((body[maps] & ((level-h)[maps]>2000) & (z6>=0)
                      & ~np.isin(z6,m.family_ids(WATER_MATERIALS+['rock09']))).sum())
    rgb = m.colour[(y0+pad)//8:(y1-pad)//8,(x0+pad)//8:(x1-pad)//8,:3]
    wet_colour = ndi.maximum_filter(body, size=8)[y0%8+pad:-pad-3:8,pad:-pad:8]
    if wet_colour.shape != rgb.shape[:2]:
        # The colour raster begins on north-down 8 px boundaries.
        ay,ax=(y0+pad)//8,(x0+pad)//8
        rr1=(8*np.arange(ay,ay+rgb.shape[0])+4-y0)
        cc1=(8*np.arange(ax,ax+rgb.shape[1])+4-x0)
        wet_colour = body[np.ix_(rr1,cc1)]
    r['sea_colour_BGR'] = [describe(rgb[:,:,i][wet_colour],(10,50,90)) |
                    {'mean': round(float(rgb[:,:,i][wet_colour].mean()),3) if wet_colour.any() else None} for i in range(3)]
    return r


def terrain_site(m, local, y0, y1, x0, x1, kind):
    imp, land, walk = m.imp[local], m.land[local], m.walk[local]
    z, relief, slope, coverage = (grid[local] for grid in (m.z,m.relief,m.slope,m.coverage))
    metrics = {
        'impassable_land': int(imp.sum()), 'passable_land': int(walk.sum()),
        'impassable_relative_height': describe(relief[imp]),
        'impassable_slope_height_per_px': describe(slope[imp]),
        'impassable_mountain_footprint_share_any': divide((imp & (coverage>0)).sum(),imp.sum()),
        'impassable_mountain_footprint_fraction': describe(coverage[imp]),
        'altitude_of_land': describe(z[land]),
    }
    if kind in ('plain','mountain'):
        # Height filter in raster space, with enough margin for the full 33 px kernel.
        a,b = (m.h-(y1-1))*8-16,(m.h-y0)*8+17
        c,d = x0*8+4-16,(x1-1)*8+4+17
        rim = m.height[a:b,c:d].astype('f8')
        avg = ndi.uniform_filter(rim,33)
        sd = np.sqrt(np.maximum(0,ndi.uniform_filter(rim*rim,33)-avg*avg))
        sd = sd[16:-16:8,16:-16:8][::-1]
        assert sd.shape==land.shape
        maximum = np.percentile(z[walk],50) if walk.any() else 0
        low = walk & (z<=maximum)
        for label,mask in [('walkable',walk),('lower_half_walkable',low)]:
            vals = sd[mask]
            metrics[f'local_relief_33px_{label}'] = {
                'height_sd':describe(vals), 'fraction_sd_lt150':divide((vals<150).sum(),len(vals))}
    if kind=='mountain':
        metrics['mountain_minus_walkable_median_height'] = (
            round(float(np.median(z[imp])-np.median(z[walk])),3) if imp.any() and walk.any() else None)
    return metrics


def palette_site(m, box, local, n_land):
    x0,x1,y0,y1=box
    ht = m.h
    ground = m.ground6[2*(ht-y1):2*(ht-y0)+1:2,2*x0+1:2*x1+2:2][::-1]
    land = m.land[local] & (ground>=0)
    g = m.ground6[2*(ht-y1)-1:2*(ht-y0)+1,2*x0:2*x1+2]
    ll = stretch(m.land[local][::-1],2) & (g>=0)
    ll &= ~np.isin(g,m.family_ids(WATER_MATERIALS))
    edges = int(((g[:,1:]!=g[:,:-1]) & ll[:,1:] & ll[:,:-1]).sum()
                + ((g[1:]!=g[:-1]) & ll[1:] & ll[:-1]).sum())
    fam = counts(m.families[ground[land]])
    m6 = (m.layer==6) & m.selected(box,True)
    farms = m6 & np.char.startswith(m.families[m.f],'farmland_')
    c,r = (m.c[farms]+m.k[farms]/2)/2, m.h-(m.r[farms]+m.k[farms]/2)/2
    fd = m.city_tree.query(np.c_[c-.5,r])[0]
    return {'count_at_land_hex_centres':fam, 'shares_at_land_hex_centres':shares(fam),
            'b_on_layer6_records':shares(counts(m.climate[m6 & ~np.isin(m.f,m.family_ids(WATER_MATERIALS))])),
            'edges_per_1000_land_tile_cells':divide(edges*1000,ll.sum()),
            'edge_count':edges, 'covered_land_tile_cells':int(ll.sum()),
            'farm_records':int(farms.sum()), 'farm_distance_hex':describe(fd),
            'farm_distance_bands':dict(zip(('0..3','>3..6','>6..9','>9'),
                          [int(a.sum()) for a in (fd<=3,(fd>3)&(fd<=6),(fd>6)&(fd<=9),fd>9)]))}


def trees_site(m, box, local, kind, land):
    x0,x1,y0,y1=box
    pick = (m.tree_c>=x0)&(m.tree_c<=x1)&(m.tree_r>=y0)&(m.tree_r<=y1)
    n = int(pick.sum())
    fam = counts(m.tree_family[pick])
    pts = np.c_[m.tx[pick]/8,m.h-m.ty[pick]/8]
    dr = m.road_tree.query(pts)[0]
    dc = m.city_tree.query(pts-[.5,0])[0]
    result = {'trees':n,'trees_per_1000_land_hex':divide(n*1000,land),'species_count':fam,
              'species_share':shares(fam),
              'dark_conifer_share':divide(sum(fam.get(k,0) for k in ('spruce_dense','light_spruce_deciduous_mix')),n),
              'within_1_5_hex_road':int((dr<=1.5).sum()),'within_3_hex_town':int((dc<=3).sum())}
    if kind=='mountain':
        yy,xx = m.ty[pick].astype('i4'), m.tx[pick].astype('i4')
        z = m.height[yy,xx]
        h = m.z[local][m.land[local]]
        heights = np.arange(0,67000,1000)
        land_bands, tree_bands = np.histogram(h,heights)[0],np.histogram(z,heights)[0]
        band_table = {}
        for bottom, nl, nt in zip(heights,land_bands,tree_bands):
            if nl or nt:
                band_table[str(bottom)] = {'land_hex':int(nl),'trees':int(nt),'per_1000':divide(1000*nt,nl)}
        upper = heights[:-1][(heights[:-1]>=10000)&(land_bands>=100)&(100*tree_bands>=land_bands)]
        result['tree_surface_height'] = describe(z,(50,90,95,99))
        result['treeline_upper_band'] = int(upper[-1]+1000) if len(upper) else None
        result['treeline_bands'] = band_table
    return result


def roads_site(m, selected, box, land):
    road = m.road_mask & selected
    d = {}
    for fam in ('roads_climate','roads'):
        ids = road & np.isin(m.f,m.family_ids([fam]))
        sizes = counts([re.match(r'\d+x\d+', m.names[s].split('\\')[4])[0] for s in m.s[ids]])
        n = int(ids.sum())
        d[fam] = {'count':n,'per_1000_land_hex':divide(n*1000,land),'model_size_share':shares(sizes),
                  'model_share':shares(counts(m.names[m.s[ids]])),
                  'narrow_2x2_share':divide(sizes.get('2x2',0),n),
                  'uses_4_length_share':divide(sum(v for k,v in sizes.items() if k.startswith('4x')),n),
                  'wide_8x3_8x5_share':divide(sizes.get('8x3',0)+sizes.get('8x5',0),n),
                  'climate_share':shares(counts(m.climate[ids])),
                  'b5_share':divide((m.climate[ids]==5).sum(),n)}
    x0,x1,y0,y1 = box
    observed = []
    observed_full = 0
    intersecting = 0
    for p, codes, n in m.runs:
        mid = p[len(p)//2]
        if x0<=mid[0]<=x1 and y0<=mid[1]<=y1 and len(p)>=2:
            intersecting += 1
            if n>=2 and n/len(p)>=.5:
                observed.append(len(set(codes))==1)
                observed_full += n==len(p)
    d['one_code_per_logic_run'] = {'runs':intersecting,'sampled_runs':len(observed),
                                   'fully_sampled_runs':observed_full,'one_code':int(sum(observed)),
                                   'one_code_share':divide(sum(observed),len(observed))}
    return d


def marker_stats(campaign, x0):
    results = {}
    height = campaign.height()
    rows, width = (height.shape[0]-4)//8, height.shape[1]//8
    for mask in (False,True):
        _, records, models = campaign.markers(particle=mask)
        px, elevation, pz = records['m'][:,3,:3].astype('f8').T
        x,y = campaign.coords.world_to_pixel(px,pz)
        # Match reground11's integer sampling and height conversion.
        yy = np.clip(y.astype(int),0,height.shape[0]-1)
        xx = np.clip(x.astype(int),0,height.shape[1]-1)
        z = height[yy,xx].astype('f8')
        delta = elevation-(z*.00014161-.4987)
        keep = (x>=x0*8)&(x<width*8)&(y>=0)&(y<rows*8)
        joined = defaultdict(list)
        for _, model, refs in models:
            names = re.split(r'[\\/]',model)
            kind = 'great_wall' if 'xiyu_gw' in model.lower() else names[-1]
            jj = np.asarray(refs,dtype='i4')
            joined[kind].extend(jj[keep[jj]])
        results['particle' if mask else 'prop'] = {
            'records':int(keep.sum()), 'vertical_delta_all':describe(delta[keep]),
            'abs_delta_gt_0_05':int((np.abs(delta[keep])>.05).sum()),
            'families':{k:{'vertical_delta':describe(delta[v]),'abs_delta_gt_0_05':int((np.abs(delta[v])>.05).sum())}
                        for k,v in joined.items() if len(v)}}
    return results


def city_water(m, start):
    results = {}
    for city, (x,y) in m.city.items():
        if x<start:
            continue
        cx,cy = (int(a) for a in m.coords.hex_to_pixel(x,y))
        rad = 48
        h0,h1,w0,w1=max(0,cy-rad),min(m.h*8+4,cy+rad+1),max(0,cx-rad),min(m.w*8,cx+rad+1)
        wet = m.water_box(h0,h1,w0,w1)[2]
        j,i=cy-h0,cx-w0
        dd,xx = np.nonzero(wet)
        d = np.hypot(dd-j,xx-i).min() if len(dd) else None
        half = wet[max(0,j-16):j+17,max(0,i-16):i+17]
        results[city] = {'hex':[x,y],'wet_centre':bool(wet[j,i]),'nearest_wet_hq_px':round(float(d),3) if d is not None else None,
                         'wet_fraction_16px_half_box':round(float(half.mean()),5)}
    return {'towns':len(results),'wet_centre_count':sum(i['wet_centre'] for i in results.values()),
            'water_lt_10px_count':sum(1 for i in results.values()
                                    if i['nearest_wet_hq_px'] is not None and i['nearest_wet_hq_px']<10),
            'fraction_gt_0_25_count':sum(i['wet_fraction_16px_half_box']>.25 for i in results.values()),
            'search_radius_hq_px':48, 'by_town':results}


def river_links(m, learned):
    picks = np.flatnonzero(m.river_mask)
    r,c,k = m.r[picks],m.c[picks],m.k[picks]
    names = m.names[m.s[picks]]
    flags = m.flags[picks]
    fam = m.families[m.f[picks]]
    xy = np.c_[(c+k/2)/2,m.h-(r+k/2)/2]
    trees = cKDTree(xy)
    joins = [[] for _ in picks]
    near = trees.query_pairs(8,output_type='ndarray')
    repeats = []
    for i,j in near:
        if max(r[i]-r[j]-k[j],r[j]-r[i]-k[i],c[i]-c[j]-k[j],c[j]-c[i]-k[i])>0:
            continue
        off = int(r[j]-r[i]),int(c[j]-c[i])
        if off==(0,0) and names[i]==names[j] and flags[i]==flags[j]:
            repeats.append((int(i),int(j)))
            continue
        a,b = (names[i],int(flags[i])),(names[j],int(flags[j]))
        if (*a,*b,*off) in learned or (*b,*a,-off[0],-off[1]) in learned:
            joins[i].append(j)
            joins[j].append(i)
    # Use nearest link on each side to infer a local tangent for repeated-nearby lines.
    tangent = np.zeros_like(xy)
    for i, js in enumerate(joins):
        if not js:
            continue
        v = xy[js]-xy[i]
        keep = np.hypot(v[:,0],v[:,1])>0
        if not keep.any():
            continue
        v = v[keep]
        t = v[np.argmin(np.linalg.norm(v,axis=1))]
        same_end = v @ t
        if len(v)>1 and same_end.min()<0:
            t = t-v[np.argmin(same_end)]
        tangent[i] = t/np.linalg.norm(t)
    parallel = []
    for i,j in trees.query_pairs(2.75,output_type='ndarray'):
        if j in joins[i] or set(joins[i]).intersection(joins[j]):
            continue
        a,b = tangent[i],tangent[j]
        if abs(a@b)<.94:
            continue
        offset = xy[i]-xy[j]
        along = abs(offset@a)
        across = abs(offset[0]*a[1]-offset[1]*a[0])
        if .6<=across<=2.25 and along<=.8:
            parallel.append((int(i),int(j)))
    def end_gap(i):
        # No gap at a deliberately marked source/mouth's free end. For
        # an ordinary tile with multiple joins on one side, count the opposite end.
        required = 1 if fam[i] in ('river_start','river_mouth') else 2
        if len(joins[i])>=2:
            v = xy[joins[i]]-xy[i]
            matched = 2 if (v@v.T).min(initial=0)<-.25 else 1
        else:
            matched = len(joins[i])
        return max(0,required-matched)
    candidates = np.array([end_gap(i) for i in range(len(picks))])
    suppressed = 0
    for i in np.flatnonzero(candidates):
        xp,yp=round(8*xy[i,0]),round(8*(m.h-xy[i,1]))
        d=max(12,2*k[i])
        y0,y1,x0,x1=max(0,yp-d),min(m.h*8+4,yp+d+1),max(0,xp-d),min(m.w*8,xp+d+1)
        if y0<y1 and x0<x1 and (m.water_box(y0,y1,x0,x1)[2]).mean()>.08:
            suppressed += int(candidates[i])
            candidates[i]=0
    print(m.campaign.name,'river joins',sum(map(len,joins))//2,'water outlets',suppressed,flush=True)
    return xy, candidates, parallel, repeats


def river_site(m, river, box, land, selected):
    xy, gaps, parallel, repeats = river
    a,b,c,d=box
    inside=(xy[:,0]>=a)&(xy[:,0]<b+1)&(xy[:,1]>=c)&(xy[:,1]<d+1)
    return {'decal_counts':counts(m.families[m.f[selected & m.river_mask]]),
            'decal_count':int((selected & m.river_mask).sum()),
            'decal_per_1000_land_hex':divide(1000*(selected & m.river_mask).sum(),land),
            'suspected_open_ends':int(gaps[inside].sum()),
            'suspected_parallel_pairs':sum(1 for i,j in parallel if inside[i] and inside[j]),
            'exact_duplicate_pairs':sum(1 for i,j in repeats if inside[i] and inside[j])}


def learn_joins(m):
    picks = np.flatnonzero(m.river_mask)
    joined, _ = learn(m.names, m.records[picks])
    return {(m.names[a],fa,m.names[b],fb,r,c) for (a,fa,b,fb,r,c),n in joined.items() if n>=2}


def measure_sites(m, sites, river):
    results = {}
    for name, (title,kind,box,seed) in sites.items():
        x0,x1,y0,y1=box
        local=np.s_[y0:y1+1,x0:x1+1]
        core_land = int(m.land[local].sum())
        chosen=m.selected(box,True)
        peaks=chosen & m.peaks
        v = {
            'name':title, 'kind':kind, 'box_hex_wens':box, 'land_hex':core_land,
            'terrain':terrain_site(m,local,y0,y1+1,x0,x1+1,kind),
            'mountain_models':counts(m.names[m.s[peaks]]),
            'mountain_model_density_per_1000_land_hex':divide(1000*peaks.sum(),core_land),
            'palette':palette_site(m,box,local,core_land),
            'forest':trees_site(m,box,local,kind,core_land),
            'roads':roads_site(m,chosen,box,core_land),
            'small_rivers':river_site(m,river,box,core_land,chosen),
        }
        if kind in ('coast','lake','river'):
            v['water'] = water_site(m,name,kind,box,seed)
        v['height_6732_datum'] = area_datum(m, box, v)
        results[name]=v
        print(m.campaign.name,name,core_land,'land',
              (v['water']['wet_px'],v['water']['shoreline']['ratio']) if 'water' in v else '',flush=True)
    return results


def set_hash(path):
    with path.open('rb') as f:
        return sha256_file(f)


def sha256_file(f):
    h = sha256()
    for block in iter(lambda:f.read(1024*1024),b''):
        h.update(block)
    return h.hexdigest()


def main():
    result = {'schema':1,'methods':METHODS, 'reference':{}, 'baseline':{},
              'input':{'baseline_map_sha256':set_hash(base_paths()[0]),
                       'baseline_east_sha256':set_hash(base_paths()[1]),
                       'lakes_reference_sha256':'9f4e2436eeb6e7d8e19c25e77332f57a58b92ec042eccb5bfc82fefc9fc647d4',
                       'lakes_role':'湖面形状由正式图的摆放记录与湖泊包的透明度图重建；湖材质不提供真实水深。',
                       'reference_member_sha256':{}}}
    assert result['input']['baseline_map_sha256']=='77986d2c3c00d2d5874017c0d328cff708d9ed28d76e330b1cf2d6ff45748115'
    assert result['input']['baseline_east_sha256']=='ea086cab3841ea4157864f8951d831ca5f8e25a5f0905ee2ab37bb9ae3204324'
    with Packs(stock_paths()) as p:
        m = Map(Campaign(p,'main_attila_map'),True)
        for mark in ('terrain.tile_list','lf_height_map.dds','lf_sea_height_map.dds','lf_sea_colour.dds'):
            result['input']['reference_member_sha256'][mark]=sha256(p.read(m.campaign.terrain+mark)).hexdigest()
        for mark in ('map_data.esf','pathfinding.ppd','display/trees/trees.campaign_tree_list'):
            result['input']['reference_member_sha256'][mark]=sha256(p.read(m.campaign.map+mark)).hexdigest()
        joins = learn_joins(m)
        river = river_links(m,joins)
        sites = measure_sites(m,STOCK_SITES,river)
        sample = np.zeros_like(m.land)
        for n in ('caucasus','alps'):
            a,b,c,d=STOCK_SITES[n][2]
            sample[c:d+1,a:b+1] = m.imp[c:d+1,a:b+1]
        rock_sample = sample & (m.coverage>=.25)
        H = dict(relative_height_p25=float(np.percentile(m.relief[rock_sample],25)),
                 slope_hq_height_per_px_p25=float(np.percentile(m.slope[rock_sample],25)),
                 peak_footprint_min_share=.25, footprint_height_slope_factor=.75,
                 training_impassable_hex=int(sample.sum()), training_with_mountain_model_hex=int(rock_sample.sum()))
        result['mountain_H']=H
        result['reference']['sites']=sites
        result['reference']['mountain_classification']=mountains(m,H,0)
        result['reference']['mountain_classification_in_calibration_boxes']=mountains(m,H,0,sample)
        a,b,c,d=STOCK_SITES['sirmium'][2]
        plains = np.zeros_like(m.land)
        plains[c:d+1,a:b+1]=m.walk[c:d+1,a:b+1]
        plain_height = float(np.median(m.z[plains]))
        a,b,c,d=STOCK_SITES['caucasus'][2]
        sample &= False
        sample[c:d+1,a:b+1]=m.imp[c:d+1,a:b+1]
        result['reference']['caucasus_minus_sirmium_median_height'] = round(float(np.median(m.z[sample])-plain_height),3)
        result['reference']['settlements']=city_water(m,0)
        result['reference']['markers']=marker_stats(m.campaign,0)
        summary(m,result['reference'],river,0)
        del m
    with Packs(base_paths()) as p:
        m = Map(Campaign(p,'xiyu_attila_map'),False)
        river=river_links(m,joins)
        result['baseline']['sites']=measure_sites(m,EAST_SITES,river)
        for n,start in (('east_asia',1400),('east',1016)):
            region = result['baseline'][n] = {'hex_col_start':start,'hex_col_end':m.w-1,
                      'mountain_classification':mountains(m,H,start),'settlements':city_water(m,start),
                      'markers':marker_stats(m.campaign,start)}
            summary(m,region,river,start)
    result['screenshots'] = {'water_rule':{'status':'pending_discriminating_frame_calibration','reference':None,'baseline':None},
                             'road_contrast':{'status':'pending_frame_sampling','reference':None,'baseline':None}}
    output = OUT/'numbers_offline.json'
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False, default=lambda a: a.item())+'\n')
    print('MT0_MEASURE_OFFLINE_OK',flush=True)


def mountains(m,H,start,mask=None):
    h,s,p=[a[:,start:] for a in (m.relief,m.slope,m.coverage)]
    imp,walk=m.imp[:,start:].copy(),m.walk[:,start:].copy()
    if mask is not None:
        imp &= mask[:,start:]
        walk &= mask[:,start:]
    ah,bh = H['relative_height_p25'],H['slope_hq_height_per_px_p25']
    t=H['footprint_height_slope_factor']
    high=((h>=ah)&(s>=bh))|((p>=H['peak_footprint_min_share'])&(h>=ah*t)&(s>=bh*t))
    return {'impassable_land':int(imp.sum()),'passable_land':int(walk.sum()),
            'impassable_below_H':int((imp&~high).sum()),'passable_at_or_above_H':int((walk&high).sum()),
            'impassable_with_mountain_art_share':divide((imp&(p>0)).sum(),imp.sum()),
            'impassable_relief':describe(h[imp]),'impassable_slope':describe(s[imp])}


def area_datum(m, box, data):
    y0,y1,x0,x1=map_window(m,box,0)
    dry_px = 0
    for y in range(max(y0,0),min(y1,m.h*8+4),128):
        dry_px += np.count_nonzero(m.height[y:min(y+128,y1),x0:x1]>=6732)
    tiles = dry_px / 16
    return {'land_area_4x4_tile_equivalents':tiles,
            'trees_per_1000_tile_area':divide(data['forest']['trees']*1000,tiles),
            'rivers_per_1000_tile_area':divide(data['small_rivers']['decal_count']*1000,tiles),
            'roads_climate_per_1000_tile_area':divide(data['roads']['roads_climate']['count']*1000,tiles)}


def summary(m, region, river, start):
    box=(start,m.w-1,0,m.h-1)
    land = int(m.land[:,start:].sum())
    selected=m.selected(box,True)
    region['land_hex']=land
    region['palette']=palette_site(m,box,np.s_[:,start:],land)
    region['forest']=trees_site(m,box,np.s_[:,start:],'all',land)
    region['roads']=roads_site(m,selected,box,land)
    region['small_rivers']=river_site(m,river,box,land,selected)
    region['height_6732_datum'] = area_datum(m,box,region)


if __name__ == '__main__':
    main()

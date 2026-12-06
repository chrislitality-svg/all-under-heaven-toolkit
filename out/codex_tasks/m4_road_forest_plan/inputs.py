"""Read the fixed planning inputs. Coordinates are (col, row), south first."""
import csv
import json
import struct
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage

from readers import t1_mapdata
from readers.pack import Pack

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GEO = 'out/build/east_geo'
W23 = GEO + '/w23'
BUILD = W23 + '/chain09/world09i'
DIV = W23 + '/div09'
LOOK = 'out/build/east_geo_r6/w23/content/v12_look34b/zz_xiyu_x_east_v8.pack'
W, H, SEAM = 2040, 880, 1016
SAMPLE = (1575, 1705, 360, 485)  # half-open, like layer box
EAST = (SEAM, W, 0, H)
EVEN = ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0))
ODD = ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1))
IMP = (1, 2, 5, 6, 10, 11, 12)
RIVER_NAMES = {
    'r_changjiang': '长江', 'r_huanghe': '黄河', 'r_huaihe': '淮河',
    'r_hanshui': '汉水', 'r_weishui': '渭水', 'r_nakdonggang': '洛东江',
}


def rows(path):
    with path.open(encoding='utf-8-sig', newline='') as file:
        return list(csv.DictReader(file))


def nbr(p):
    x, y = p
    for dx, dy in ODD if x & 1 else EVEN:
        yield x + dx, y + dy


def hd(p, q):
    x, y = p
    a, b = q
    dx = x - a
    dr = y - b - (x // 2 - a // 2)
    return max(abs(dx), abs(dr), abs(dx + dr))


def physical(x, y):
    return np.asarray(x) * (3 ** .5 / 2), np.asarray(y) + (np.asarray(x) % 2) * .5


def cut(box):
    x0, x1, y0, y1 = box
    return np.s_[y0:y1, x0:x1]


def inside(p, box):
    x, y = p
    x0, x1, y0, y1 = box
    return x0 <= x < x1 and y0 <= y < y1


def mask_at(points):
    mask = np.zeros((H, W), dtype=bool)
    if len(points):
        x, y = np.asarray(list(points), dtype=int).T
        mask[y, x] = True
    return mask


def grow(mask):
    """One ring of actual hex neighbours, including the original."""
    out = mask.copy()
    out[1:] |= mask[:-1]
    out[:-1] |= mask[1:]
    out[:, 1:] |= mask[:, :-1]
    out[:, :-1] |= mask[:, 1:]
    out[:-1, 1::2] |= mask[1:, :-1:2]
    out[:-1, 1:-1:2] |= mask[1:, 2::2]
    out[1:, 2::2] |= mask[:-1, 1:-1:2]
    out[1:, ::2] |= mask[:-1, 1::2]
    return out


def hex_disk(p, radius):
    cx, cy = p
    for x in range(max(0, cx - radius), min(W, cx + radius + 1)):
        for y in range(max(0, cy - radius), min(H, cy + radius + 1)):
            if hd((x, y), p) <= radius:
                yield x, y


@dataclass(frozen=True)
class Town:
    key: str
    name: str
    pos: tuple
    region: int


def hex_data(path):
    """Attila v15 grid header, after pytools/t2_ppd.py MapHexFile."""
    data = path.read_bytes()
    assert struct.unpack_from('<ii', data)[1] == 15
    offset = 8

    def integer():
        nonlocal offset
        value, = struct.unpack_from('<I', data, offset)
        offset += 4
        return value

    def string():
        nonlocal offset
        n = integer()
        value = data[offset:offset + n].decode('ascii')
        offset += n
        return value

    string()
    string()
    regions, _, ground, *_ = [[string() for _ in range(integer())] for _ in range(6)]
    for _ in range(2):
        count = integer()
        offset += 4 * count
    width, height = integer(), integer()
    assert (width, height) == (W, H)
    g = np.frombuffer(data, np.uint8, W * H * 16, offset).reshape(H, W, 16)
    return {
        'regions': regions, 'ground_names': ground,
        'reg': ((g[:, :, 1].astype(np.int16) << 5) | (g[:, :, 0] >> 3)) - 1,
        'sea': (g[:, :, 0] & 3) == 1,
        'imp': (g[:, :, 2] & 8) != 0,
        'slot': (g[:, :, 2] >> 4).astype(np.int8) - 1,
        'sprawl': (g[:, :, 3] & 1) != 0,
        'bridge': (g[:, :, 3] & 128) != 0,
        'road': (g[:, :, 3] >> 1) & 63,
        'river': g[:, :, 4] & 63,
        'ground': (((g[:, :, 6] & 7) << 4) | (g[:, :, 5] >> 4)).astype(np.int8) - 1,
    }


def tree_counts(blob):
    _, _, _, width, depth, models = struct.unpack_from('<IIIffI', blob)
    dtype = np.dtype([('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('flags', 'V3')])
    offset = 24
    counts = np.zeros(H * W, dtype=np.int32)
    for _ in range(models):
        size, = struct.unpack_from('<H', blob, offset)
        offset += 2 + size
        n, = struct.unpack_from('<I', blob, offset)
        offset += 4
        rec = np.frombuffer(blob, dtype, n, offset)
        offset += 15 * n
        x = np.clip((rec['x'] / width * W).astype(int), 0, W - 1)
        y = np.clip((rec['z'] / depth * H).astype(int), 0, H - 1)
        np.add.at(counts, y * W + x, 1)
    assert offset == len(blob)
    return counts.reshape(H, W)


def tile_decor(blob):
    """Layer-7 decal coverage and layer-6 surface families from terrain.tile_list."""
    version, n = struct.unpack_from('<II', blob)
    tw, th, hw, hh = struct.unpack_from('<4I', blob, 36)
    assert version == 11 and blob[76] == 1 and (tw, th, hw, hh) == (2 * W, 2 * H + 1, W, H)
    size, = struct.unpack_from('<I', blob, 77)
    offset = 81
    names = []
    for _ in range(size):
        size, = struct.unpack_from('<H', blob, offset)
        names.append(blob[offset + 2:offset + 2 + size].decode('ascii'))
        offset += size + 2
    dtype = np.dtype([('s', '<i4'), ('pos', '<u4'), ('flags', 'u1'), ('layer', 'u1'),
                      ('climate', 'u1'), ('hmin', '<f4'), ('hmax', '<f4')])
    rec = np.frombuffer(blob, dtype, n, offset)
    assert offset + n * 19 == len(blob)
    masks = {k: np.zeros((H, W), bool) for k in ('forest_decal', 'forest_surface', 'mountain', 'farmland')}
    families = Counter()
    for idx in np.unique(rec['s']):
        path = names[idx].split('\\')
        family = path[3]
        if 'forest' in family or 'wood' in family:
            group, layers = 'forest_decal', (7,)
            extra = True
        elif family.endswith('_mountains'):
            group, layers, extra = 'mountain', (7,), False
        elif family.startswith('farmland'):
            group, layers, extra = 'farmland', (6, 7), False
        else:
            continue
        dims = path[4].split('_', 1)[0].split('x')
        dims = tuple(int(v) for v in dims) if len(dims) == 2 and all(v.isdigit() for v in dims) else (2, 2)
        for layer, key in [(layer, group) for layer in layers] + ([(6, 'forest_surface')] if extra else []):
            pos = rec['pos'][(rec['s'] == idx) & (rec['layer'] == layer)]
            families[(layer, family)] += len(pos)
            r, c = pos >> 16, pos & 65535
            for dy in range(dims[1]):
                hy = (th - 1 - r.astype(np.int32) - dy) // 2
                for dx in range(dims[0]):
                    hx = (c + dx) // 2
                    valid = (hy >= 0) & (hy < H) & (hx < W)
                    masks[key][hy[valid], hx[valid]] = True
    return masks, {f'{k[0]}:{k[1]}': v for k, v in sorted(families.items()) if v}


def load(root):
    g = hex_data(root / BUILD / 'world09.hex')
    census = {r['region_key']: r['name_zh'] for r in rows(root / DIV / 's12/attack_precheck_v20c.csv')}
    esf = (root / BUILD / 'world09_map_data.esf').read_bytes()
    md = t1_mapdata.MapDataModel(t1_mapdata.parse_esf(esf))
    region_index = {key: idx for idx, key in enumerate(g['regions'])}
    towns = []
    for rec in md.region_records():
        children = rec.kids()
        key = children[0].value
        if key not in region_index:
            continue
        try:
            location = children[16].kids()[1].groups[0][1][0]
        except (AttributeError, IndexError):
            continue
        p = tuple(int(v.value) for v in location.groups[0][1])
        towns.append(Town(key, census.get(key, key.removeprefix('att_reg_')), p, region_index[key]))
    towns.sort(key=lambda t: t.key)
    assert len({t.pos for t in towns}) == len(towns)
    cls = np.full((H, W), 255, np.uint8)
    with np.load(root / DIV / 's9/east_v20c.npz') as file:
        assert tuple(file['box']) == EAST
        cls[cut(EAST)] = file['cls']
    pack = Pack(root / LOOK)
    try:
        trees = tree_counts(pack.read(next(e for e in pack.entries if e['name'].endswith('.campaign_tree_list'))))
        decor, families = tile_decor(pack.read(next(e for e in pack.entries if e['name'].endswith('terrain.tile_list'))))
    finally:
        pack.fh.close()
    g.update(cls=cls, towns=towns, trees=trees, decor=decor, families=families)
    g['wood'] = ndimage.uniform_filter(trees.astype(float), size=3, mode='constant') >= .67
    g['old'] = mask_at(np.load(root / DIV / 'n11/final_v20e/road_cells_09.npy'))
    g['land'] = (~g['sea']) & (g['reg'] >= 0) & (g['reg'] < len(g['regions']))
    return g

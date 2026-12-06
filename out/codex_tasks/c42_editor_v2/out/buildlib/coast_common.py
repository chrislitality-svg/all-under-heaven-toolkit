"""Pinned inputs and coordinate helpers for the 101V coast build."""
import hashlib
import os
from pathlib import Path
import sys

R = next(p for p in Path(__file__).resolve().parents if (p/'tools/pack.py').is_file())
OUT = Path(__file__).resolve().parent
TASKS = R / 'out/codex_tasks'
W = R / 'out/build/east_geo_r6/w23'
MAIN = R / 'out/build/east_geo/w23'
ORIGINAL = W / 'content/p11_101T_u'
E33_OUT = TASKS / 'e33_strait_defrag/out'
E33B_OUT = TASKS / 'e33b_strait_user_marks/out'
E36_OUT = TASKS / 'e36_v2strait_touchup/out'
BASE = Path(os.environ.get('C42_BASE_SET', W / 'content/p11_101V3')).resolve()
BASE_HEX = TASKS / 'e38_strait_logic2/out/hex_101V3.hex'
NEW_HEX = 'hex_101W.hex'
GROW = TASKS / 'isl101_grow/out'
E31 = OUT
E32 = TASKS / 'e32_frag_audit/out'
RV = TASKS / 'rv2_river_r3/out'
X = 'zz_xiyu_x_east_v8.pack'
Y = 'zz_xiyu_y_lakes09.pack'
CM = 'campaign_maps\\xiyu_attila_map\\'
TX = 'terrain\\campaigns\\xiyu_attila_map\\'
FROZEN = ('att_reg_tsushima', 'att_reg_iki', 'att_reg_india_anuradhapura')
FROZEN_NODES = (116, 117, 162)
# In raster coordinates each edit is feathered inward from these bounds.
ROIS = {
    'korea_west': (1775, 1829, 416, 464),
    'korea_west_chip_survey': (1775, 1814, 463, 487),
    'korea_south': (1801, 1852, 408, 459),
    'silla_pond': (1836, 1844, 455, 463),
    'kyushu': (1838, 1919, 373, 446),
    'kyushu_south_shelf': (1838, 1858, 369, 377),
    'kyushu_east_bay': (1916, 1936, 407, 442),
    'yamato_north': (1889, 1905, 448, 461),
}
FRAG_BOX = (1775, 368, 1939, 487)
for folder in (R/'tools/map11lib', R/'tools', R/'pytools', R/'out/build/v1_14',
               E31, E32, GROW, TASKS/'isl101_portals/out'):
    sys.path.append(str(folder))

import numpy as np
from t1_mapdata import hex_neighbours

WIDTH, ROWS = 2040, 880


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with Path(path).open('rb') as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(4 << 20), b''):
            digest.update(chunk)
        return digest.hexdigest()


def neighbours(cell):
    return set(hex_neighbours(*cell, WIDTH, ROWS))


def ring(cells):
    return set().union(*(neighbours(c) for c in cells)) - set(cells)


def in_rois(q, r):
    return any(x0 <= q < x1 and y0 <= r < y1 for x0,x1,y0,y1 in ROIS.values())


def packed_grid(model):
    return np.frombuffer(model.grid, 'u1').reshape(model.h, model.w, 7)


def region_areas(grid):
    return grid[...,0].astype('u2') | (grid[...,1].astype('u2') << 8)

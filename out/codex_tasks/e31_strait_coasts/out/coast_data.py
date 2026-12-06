"""Inputs and coordinate helpers for the strait coast edit."""
from pathlib import Path
import sys

OUT = Path(__file__).resolve().parent
R = OUT.parents[3]
TASKS = R / 'out/codex_tasks'
W = R / 'out/build/east_geo_r6/w23'
MAIN = R / 'out/build/east_geo/w23'
BASE = W / 'content/p11_101S'
E15 = TASKS / 'e15_jiangnan_water_tiles/out'
E19 = TASKS / 'e19_101_art_final/out'
E28 = TASKS / 'e28_settlement_pads/out'
E30 = TASKS / 'e30_hepu_curve_101L/out'
sys.path[:0] = [str(d) for d in (E15, E19, E28, E30, TASKS/'e22_terrain_polish/out')]
from jiangnan_data import (DB_NAME, X, Y, TX, Pack, digest, make_tile_list,
                           overlap, parse_database, parse_tile_list, raster, tile_inventory)
from scene import terrain, project, contour, xy_world, mark, title, SX, SY
import numpy as np

CAPTURE = W.parent / 'w21/caps/m8d_isl101st_isl_tsushima_town_c_h0_ours.png'
SCENE = (1775, 1940, 371, 505)
ISLANDS = (1825, 1862, 403, 442)  # Half-open; inclusive requested range plus 1 hex.
TILE = r'terrain\tiles\campaign'


def pixels(box):
    c0, c1, r0, r1 = box
    return (880-r1)*8, (880-r0)*8, c0*8, c1*8


def crop(box):
    y0, y1, x0, x1 = pixels(box)
    return np.s_[y0:y1, x0:x1]


def inputs(base):
    p, lakes = (Pack(base/name) for name in (X, Y))
    defs = parse_database(lakes.read(lakes.get(DB_NAME)))[2]
    return p, lakes, defs, raster(p, 'lf_height_map.dds'), raster(p, 'lf_sea_height_map.dds')

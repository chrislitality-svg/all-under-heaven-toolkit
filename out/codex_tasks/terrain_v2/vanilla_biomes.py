"""Vanilla main tree density per biome window (radius 25 hex around named settlements). Same measure as gate_look:
non-grass trees per 1000 land tile cells, dark conifer share, share of land hexes with a tree, clumps per tree hex.
usage: vanilla_biomes.py [OUT.json]  (also measures an x pack's East Asia windows with --x PACK)"""
import sys, json, struct
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from look_common import *

VAN = {"gaul": [(216, 453), (169, 481), (186, 460)], "balkans": [(426, 433), (455, 397), (439, 415)],
       "italy": [(314, 379), (297, 408)], "anatolia": [(584, 354), (548, 338)], "germania": [(285, 527), (382, 552), (343, 556)],
       "britain": [(154, 559), (128, 552)], "taiga_baltic": [(454, 677), (535, 616)], "taiga_russia": [(716, 623), (804, 614)],
       "scandinavia": [(305, 690), (288, 659)], "steppe": [(661, 517), (821, 483), (553, 466)], "desert": [(324, 170), (420, 168)],
       "iran_plateau": [(769, 283), (819, 251)], "caucasus": [(732, 387), (703, 391)]}
DARK = ("spruce_dense", "light_spruce_deciduous_mix"); GRASS = ("northern_grass",)


def grids(trees, header, wet, hr, hc):
    _, a, b, c, d = struct.unpack("<I4f", header)
    cnt = {k: np.zeros((hr, hc), np.int32) for k in ("all", "grass", "dark")}
    for n, r in trees:
        if not len(r): continue
        hx = ((r["x"] - a) / (c - a) * hc).astype(int).clip(0, hc - 1); hy = ((r["z"] - b) / (d - b) * hr).astype(int).clip(0, hr - 1)
        f = tree_family(n)
        np.add.at(cnt["all"], (hy, hx), 1)
        if f in GRASS: np.add.at(cnt["grass"], (hy, hx), 1)
        if f in DARK: np.add.at(cnt["dark"], (hy, hx), 1)
    dry = (~wet).reshape(hr, 8, hc, 8).mean((1, 3))[::-1] * 4
    return cnt, dry


def window_stats(cnt, dry, centres, rad=25):
    hr, hc = dry.shape
    yy, xx = np.indices((hr, hc)); m = np.zeros((hr, hc), bool)
    for cx, cy in centres: m |= (xx - cx) ** 2 + (yy - cy) ** 2 <= rad * rad
    land = dry[m].sum(); allc = cnt["all"][m].sum(); g = cnt["grass"][m].sum(); dk = cnt["dark"][m].sum()
    ng = cnt["all"] - cnt["grass"]; landhex = (dry > 2) & m
    return dict(nongrass_per_1k=round(1000 * (allc - g) / land, 1), grass_per_1k=round(1000 * g / land, 1),
                dark_pct_nongrass=round(100 * dk / max(allc - g, 1), 1), tree_hex_share=round(float((ng[landhex] > 0).mean()), 3),
                clumps_per_tree_hex=round(float(ng[landhex & (ng > 0)].mean()), 2) if (landhex & (ng > 0)).any() else 0)


def vanilla():
    with Packs(stock_paths()) as p:
        ca = Campaign(p, "main_attila_map"); hq = np.array(ca.height()); sh = np.array(ca.surface()); header, trees = ca.trees()
    hr, hc = 720, 1016
    h = hq[:8 * hr, :8 * hc]; shu = np.repeat(np.repeat(sh[:4 * hr, :4 * hc], 2, 0), 2, 1).astype(np.int32)
    wet = (h < SEA_LEVEL_FLOOR) | (h < 4 * shu)
    cnt, dry = grids(trees, header, wet, hr, hc)
    return {k: window_stats(cnt, dry, v) for k, v in VAN.items()}


if __name__ == "__main__":
    res = vanilla()
    for k, v in res.items(): print(f"{k:14s} {v}")
    if len(sys.argv) > 1: dump(sys.argv[1], res)

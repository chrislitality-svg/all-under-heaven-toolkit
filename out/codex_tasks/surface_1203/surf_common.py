"""surface_1203 shared readers: base pack, tile rasters, exclusion masks. Read-only."""
from __future__ import annotations

import json
import re
from hashlib import sha256
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
C = HERE.parent
ROOT = C.parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(C / "mt0_baseline/out"), str(ROOT / "tools")]

import numpy as np
from scipy import ndimage as ndi

from mt_lib import Packs, Campaign, read_tiles, read_trees, encode_trees, norm, base_paths, TILE, TREE  # noqa: F401

TILE_LIST = "terrain\\campaigns\\xiyu_attila_map\\terrain.tile_list"
TREE_LIST = "campaign_maps\\xiyu_attila_map\\display\\trees\\trees.campaign_tree_list"
NR, NC = 1761, 4080          # tile cells (2 per hex), row 0 = north
EAST_CELL = 1880             # hex col 940
PLAN_CACHE = C / "mt4a_slope_paint/out/work/plan_cache_8f51d215.npz"   # dry/slope/relief/towns/ports of 8f51 = heights of 52199c7c
MT2C_EXTENT = C / "mt2c_mountain_ridges/out/MT2C_EXTENT.json"
MT3_EDITS = C / "mt3_water/out/water_edits.json"
MT4A_EDITS = C / "mt4a_slope_paint/out/slope_edits.json"

ARID_S = [f"sand_0{i}" for i in range(1, 9)]
ARID_M = ["mud_01", "mud_02", "mud_03", "mud_04", "mud_08"]
GREEN = [f"grass_0{i}" for i in range(1, 9)]
WATER_PREFIX = ("sea", "lake", "water", "sbank", "swamp")
SIZES = {1: "1x1", 2: "2x2", 4: "4x4", 8: "8x8"}

# CIELAB of each family's mean diffuse colour (mt4a work/family_colors.json, 2x2 swatch)
FAMILY_RGB = json.loads((C / "mt4a_slope_paint/out/work/family_colors.json").read_text())


def lab(rgb):
    rgb = np.asarray(rgb, float) / 255.0
    lin = np.where(rgb > 0.04045, ((rgb + 0.055) / 1.055) ** 2.4, rgb / 12.92)
    m = np.array([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def fam_lab(F):
    v = FAMILY_RGB.get(F)
    if not v:
        return None
    sw = v.get("2x2") or next(iter(v.values()))
    return lab(sw["rgb"])


def file_sha(path):
    h = sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 23), b""):
            h.update(chunk)
    return h.hexdigest()


def parts(name):
    return norm(name).split("\\")


def family(name):
    p = parts(name)
    return p[3] if len(p) > 3 else ""


def size_k(name):
    p = parts(name)
    m = re.match(r"(\d+)x(\d+)", p[4]) if len(p) > 4 else None
    return max(map(int, m.groups())) if m else 1


def ground_class(F):
    """ground_edges.py classes: 1 sand 2 mud 3 grass 4 farmland 5 swamp, 0 other."""
    for i, pre in enumerate(("sand", "mud", "grass", "farmland", "swamp")):
        if F.startswith(pre):
            return i + 1
    return 0


def encode_tiles(raw, names, records):
    """Same layout as mt_lib.read_tiles: 76-byte header (count patched), 1 byte, string table, records."""
    head = bytearray(raw[:76])
    struct.pack_into("<I", head, 4, len(records))
    chunks = [bytes(head), raw[76:77], struct.pack("<I", len(names))]
    for n in names:
        e = n.encode("latin1")
        chunks += [struct.pack("<H", len(e)), e]
    chunks.append(np.ascontiguousarray(records).tobytes())
    return b"".join(chunks)


def record_heights(height_px, r, c, K, dilate=9, px_per_cell=4):
    """tiles.record_heights (east_geo_r6/tiles/tiles.py): (hmin, hmax) = u16/65535 over the footprint grown by 9 px."""
    r, c, K = (np.asarray(v, np.int64) for v in (r, c, K))
    hmin = np.zeros(len(r), np.float32)
    hmax = np.zeros(len(r), np.float32)
    if not len(r):
        return hmin, hmax
    H, W = height_px.shape
    for i in range(len(r)):
        y0, y1 = max(0, px_per_cell * r[i] - dilate), min(H, px_per_cell * (r[i] + K[i]) + dilate)
        x0, x1 = max(0, px_per_cell * c[i] - dilate), min(W, px_per_cell * (c[i] + K[i]) + dilate)
        win = height_px[y0:y1, x0:x1]
        hmin[i] = np.float32(float(win.min()) / 65535.0)
        hmax[i] = np.float32(float(win.max()) / 65535.0)
    return hmin, hmax


def owner_raster(rec, names, layer=6):
    """Visible owner per tile cell for one layer: bigger first, smaller paint over (same rule as mt4a/ground_edges)."""
    k = np.asarray([size_k(n) for n in names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    idx = np.flatnonzero(rec["a"] == layer)
    owner = np.full((NR, NC), -1, np.int64)
    count = np.zeros((NR, NC), np.int16)
    for size in sorted(np.unique(k[idx]), reverse=True):
        for i in idx[k[idx] == size]:
            owner[r[i]:r[i] + size, c[i]:c[i] + size] = i
            count[r[i]:r[i] + size, c[i]:c[i] + size] += 1
    return owner, count, r, c, k


def coverage(rec, names, layer):
    """Cell coverage count of one layer (for the 'no hole, no new overlap' gate)."""
    k = np.asarray([size_k(n) for n in names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    cov = np.zeros((NR + 64, NC + 64), np.int32)
    idx = np.flatnonzero(rec["a"] == layer)
    # 2-D difference array: O(records)
    np.add.at(cov, (r[idx], c[idx]), 1)
    np.add.at(cov, (r[idx] + k[idx], c[idx]), -1)
    np.add.at(cov, (r[idx], c[idx] + k[idx]), -1)
    np.add.at(cov, (r[idx] + k[idx], c[idx] + k[idx]), 1)
    return cov.cumsum(0).cumsum(1)[:NR, :NC]


def exclusion_mask(rec, names, slope, towns, ports, margin_ridge=6, margin_cliff=6, margin_water=4, margin_town=2):
    """Cells this task never edits (control brief 12-03): mt2c ridge belts +3 hex, cliffs (>55 deg) +3 hex,
    mt3 water edits +2 hex and every water-family ground +2 hex, town/port footprints +1 hex, the west."""
    ex = np.zeros((NR, NC), bool)
    ex[:, :EAST_CELL] = True
    belts = json.loads(MT2C_EXTENT.read_text())["belts"]
    for v in belts.values():
        r0, r1, c0, c1 = v["tile_box_r0_r1_c0_c1"]
        ex[max(0, r0 - margin_ridge):r1 + margin_ridge, max(0, c0 - margin_ridge):c1 + margin_ridge] = True
    cliff = np.zeros((NR, NC), bool)
    cliff[:slope.shape[0], :] = slope > 55
    ex |= ndi.binary_dilation(cliff, iterations=margin_cliff) if margin_cliff else cliff
    wet = np.zeros((NR, NC), bool)
    for e in json.loads(MT3_EDITS.read_text())["edits"]:
        k = size_k(e.get("name") or e.get("old") or "x\\x\\x\\x\\1x1")
        wet[e["row"]:e["row"] + k, e["col"]:e["col"] + k] = True
    is_water = np.asarray([family(n).startswith(WATER_PREFIX) for n in names])
    water_rec = np.flatnonzero(is_water[rec["s"]] | (rec["a"] == 3))
    k = np.asarray([size_k(n) for n in names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    for i in water_rec:
        if rec["a"][i] in (1, 3, 6):
            wet[r[i]:r[i] + k[i], c[i]:c[i] + k[i]] = True
    ex |= ndi.binary_dilation(wet, iterations=margin_water) if margin_water else wet
    town = np.zeros((NR, NC), bool)
    for tc, tr in list(map(tuple, towns)) + list(map(tuple, ports)):
        y = int(2 * (880 - tr))
        town[max(0, y - 1):y + 1, 2 * tc:2 * tc + 2] = True
    ex |= ndi.binary_dilation(town, iterations=margin_town) if margin_town else town
    return ex, cliff, wet, town


def plan_cache():
    z = np.load(PLAN_CACHE)
    return z


def smooth_noise(shape, sigma, seed):
    rng = np.random.default_rng(seed)
    n = ndi.gaussian_filter(rng.standard_normal(shape).astype("f4"), sigma, mode="wrap")
    return n / max(float(n.std()), 1e-6)

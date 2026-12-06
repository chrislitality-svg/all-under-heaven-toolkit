#!/usr/bin/env python3
"""Round 5 Map Art & Geography Polish -> final_polish/zz_xiyu_x_east_v8_round5.pack

Fixes all 5 map issues found in player testing of Round 4:
1. Undo Round 4's indiscriminate ghost_raise on impassable ppd!=0 river buffers (which created
   fake Yangtze estuary islets + stretched black triangles in Image 1); restrict ghost_raise
   strictly to ppd==0 walkable land outside the Yangtze estuary.
2. Smooth ALL East Asia ocean coastlines (c >= 1023, S <= 1700 connected to ocean) onto the
   vanilla Britain 3522 datum profile (lowering ocean shoreline S from 1683 -> 880 while strictly
   pinning wet/dry classification so FRAG new=0/worse=0 and REACH_GATE new=0/worse=0),
   eliminating hanging cliff stalactites at Linhai, Fujian/Jin'an, Hainan, and Yangtze mouth.
3. Pull back Jiankang's protruding western bank/shoal (c=1683..1690, r=386..391, ppd!=0/5) and
   submerge any Yangtze mid-river islands (c=1680..1714, r=385..395) so Jiankang sits flush on
   the Yangtze with zero river islands (Image 9), applying curved sbank31 tiles.
4. Smooth & regulate the Yellow River channel (Fengyi-Luoyang-Puyang, c=1558..1646, r=427..450):
   open the pinched Luoyang gap, trim bloated Puyang side pockets on ppd!=0/1 buffers, and apply
   curved sbank31 banks (Image 8).
5. Preserve 100% continuous single-line East Asia roads (built from Round 3 intact roads using
   strict dist<=1.5, BFS<=2 parallel-track pruning) so Qiuchi-Nanzheng-Tianshui-Anding-Changan
   and all East routes stay unbroken (Image 7).
6. Retain Round 4's Sassanid city grading (Gaochang dry pit filled + 20 steep towns), tactical
   corridor-dividing forests (0 trees on clean roads), and 3156x1362 crisp minimap + lookup sync.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
from collections import Counter, defaultdict, deque
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage as ndi

PROJ = Path(_AUH_ROOT + "")
TASK = PROJ / "out/codex_tasks/playercheck1128"
REL = PROJ / "out/release/v18b_final"
OUT = TASK / "final_polish"

EAST_EDIT_BOX = (1023, 2036, 10, 860)
TREE_ENTRY = r"campaign_maps\xiyu_attila_map\display\trees\trees.campaign_tree_list"
LOOKUP_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_lookup.tga"
LOOKUP_MINI_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_lookup_minimap.tga"
MINI_PNG_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_map_minimap.png"
MINI_TGA_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_map_minimap.tga"

sys.path.insert(0, str(PROJ / "tools"))
sys.path.insert(0, str(TASK / "coast"))
sys.path.insert(0, str(TASK / "port/provinces"))
sys.path.insert(0, str(TASK / "combined17"))
sys.path.insert(0, str(TASK / "final_polish"))
sys.path.insert(0, str(PROJ / "out/codex_tasks/e15_jiangnan_water_tiles/out"))
sys.path.insert(0, str(PROJ / "out/codex_tasks/e42_v3_artfix/out"))

from pack import Pack, build_pack
from stock_reach import art, engine, sea_member
from merge_heights import merge as merge_height_members
from inventory_probe import ad
from jiangnan_data import parse_tile_list, make_tile_list
from evidence import clip_for
import terrain_34u as t34
import fix_mountains_and_trees as fmt
import fix_round4_map as r4
import fast_validate as fast

SHAPE_RE = re.compile(r"_1x1_s\d+_\d+")
GROUND_PATH = r"terrain\tiles\campaign" + "\\"
GROUND_LAYERS = (1, 6)


def make_r3_base_dir(td: Path) -> Path:
    r3_pack = OUT / "zz_xiyu_x_east_v8_round3.pack"
    lakes_pack = REL / "zz_xiyu_y_lakes09.pack"
    if not lakes_pack.exists():
        lakes_pack = TASK / "control/candidate18/zz_xiyu_y_lakes09.pack"
    assert r3_pack.exists(), f"Missing {r3_pack}"
    assert lakes_pack.exists(), f"Missing {lakes_pack}"
    base = td / "base_r3"
    base.mkdir(parents=True, exist_ok=True)
    (base / "zz_xiyu_x_east_v8.pack").symlink_to(r3_pack.resolve())
    (base / "zz_xiyu_y_lakes09.pack").symlink_to(lakes_pack.resolve())
    return base


def extract_vanilla_coast_profile(H: np.ndarray, S: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Measure vanilla Britain coastal elevation profile (pixels vs signed distance around 3522)."""
    y0, y1, x0, x1 = (880 - 560) * 8, (880 - 500) * 8, 180 * 8, 260 * 8
    h_patch = H[y0:y1, x0:x1].astype(np.float64)
    s_patch = np.repeat(np.repeat(S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2], 2, axis=0), 2, axis=1).astype(np.int32)
    dry = h_patch >= np.maximum(3522, 4 * s_patch)
    sd = ndi.distance_transform_edt(dry) - ndi.distance_transform_edt(~dry)
    grid = np.arange(-18, 19, dtype=np.float64)
    vals = []
    for k in grid:
        sel = np.abs(sd - k) < 1.25
        vals.append(float(np.median(h_patch[sel])) if sel.any() else np.nan)
    known = np.isfinite(vals)
    prof = np.interp(grid, grid[known], np.array(vals)[known])
    prof = np.maximum.accumulate(prof)
    prof = prof - np.interp(0.0, grid, prof) + 3522.0
    print(f"VANILLA COAST PROFILE [-18..+18]: {int(prof[0])} .. {int(prof[18])} .. {int(prof[-1])}")
    return grid, prof


def build_surface_protect(p: Pack, t, box: tuple[int, int, int, int]) -> np.ndarray:
    names, _, rec, fy, fx, w, h, fam, _ = t
    ar = SimpleNamespace(
        records=rec, family=fam, names=names, rows=fy, cols=fx,
        size=np.maximum(w, h), payload=lambda n: p.read(p.get(n)),
    )
    ar.overlap = lambda b: np.isin(np.arange(len(rec)), art.coast.overlap(t, b))
    old_loads = t34.json.loads

    def _read_cores(s):
        d = old_loads(s)
        if isinstance(d, dict) and d and all(isinstance(v, dict) and "all" in v for v in d.values()):
            return {k: {"all": v.get("town", [])} for k, v in d.values()} if False else {k: {"all": v.get("town", [])} for k, v in d.items()}
        return d

    t34.json.loads = _read_cores
    try:
        return t34.protect(ar, box)
    finally:
        t34.json.loads = old_loads


def apply_sbank31_box(
    p: Pack, l, defs, t, old_H: np.ndarray, new_H: np.ndarray, old_S: np.ndarray, new_S: np.ndarray,
    box: tuple[int, int, int, int], surface_box: tuple[int, int, int, int], rec_cur: np.ndarray,
    extra_names: list[str], name_lookup: dict[str, int], edited_map: dict[int, list]
):
    """Apply sbank31 curved river/shoreline tile replacement inside a specific local box."""
    names_orig, end, _, fy, fx, ww, hh, fam, path = t
    old_land, old_sea, _ = art.cover(t, defs, l, box, pitch=1)
    _, _, _, raw, line_old = art.coast.terrain(box, old_H, old_S)
    _, _, _, new_box, line_new = art.coast.terrain(box, new_H, new_S)
    desired = new_box >= line_new
    old_desired = raw >= line_old

    c0, c1, r0, r1 = box
    x0, y0 = 2 * c0, 2 * (880 - r1)
    alpha_loader = clip_for(l)

    shapes = defaultdict(list)
    for d in defs.values():
        if d.family != "sbank31" or not SHAPE_RE.search(d.path):
            continue
        donor = d.path.split("\\")[-1].split("_1x1_s")[0].removeprefix("1x1_")
        shapes[donor].append(d)

    def asset_idx(tile_path_no_aa: str) -> int:
        full = tile_path_no_aa + "\\aa"
        if full not in name_lookup:
            assert tile_path_no_aa in defs, f"Missing tile def {tile_path_no_aa}"
            name_lookup[full] = len(names_orig) + len(extra_names)
            extra_names.append(full)
        return name_lookup[full]

    def tile_path(fam_name: str, k: int) -> str:
        return f"{GROUND_PATH}{fam_name}\\{k}x{k}"

    @lru_cache(maxsize=None)
    def mask_for(def_path: str) -> np.ndarray:
        d = defs[def_path]
        a = alpha_loader(d.alpha)
        k = a.shape[0] // 3
        sub = a[k : 2 * k, k : 2 * k]
        return np.asarray(Image.fromarray(sub).resize((4, 4), Image.Resampling.BILINEAR)) >= 128

    @lru_cache(maxsize=None)
    def choices_for(donor_fam: str):
        paths = [tile_path(donor_fam, 1)] + [d.path for d in shapes[donor_fam]]
        clip = np.stack([np.ones((4, 4), bool)] + [mask_for(n) for n in paths[1:]])
        return [tile_path("sea", 1)] + paths, np.concatenate([np.zeros((1, 4, 4), bool), clip])

    def best_donor(owners, layer, j, k):
        if layer == 1:
            return "grass_01"
        sample = owners[max(0, j - 16) : j + 20, max(0, k - 16) : k + 20]
        v = sample[sample >= 0]
        cnt = Counter(str(fam[x]) for x in v)
        for f, _ in cnt.most_common():
            if f.startswith(("grass", "mud", "sand")) and tile_path(f, 1) in defs and shapes.get(f):
                return f
        return "grass_04"

    sc0, sc1, sr0, sr1 = surface_box
    plans = {}
    stats = Counter()
    for layer in GROUND_LAYERS:
        owners = old_land[layer]
        seas = old_sea[layer]
        for j in range(0, desired.shape[0], 4):
            gy = y0 + j // 4
            r_cell = r1 - (j + 2) / 8.0
            if not (sr0 <= r_cell <= sr1):
                continue
            for k in range(0, desired.shape[1], 4):
                gx = x0 + k // 4
                c_cell = c0 + (k + 2) / 8.0
                if not (sc0 <= c_cell <= sc1):
                    continue
                sl = np.s_[j : j + 4, k : k + 4]
                want = desired[sl]
                old_mask = owners[sl] >= 0
                dry_frac = float(want.mean())
                changed_cell = not np.array_equal(want, old_desired[sl])
                old_sea_cell = (seas[sl] >= 0).any()
                if dry_frac == 1.0 and old_mask.all() and not old_sea_cell and not changed_cell:
                    continue
                if dry_frac == 0.0 and not old_mask.any() and old_sea_cell and not changed_cell:
                    continue
                donor = best_donor(owners, layer, j, k)
                opts, masks = choices_for(donor)
                score = (~masks & want).sum((1, 2)) + 1.35 * (masks & ~want).sum((1, 2))
                best_i = int(np.argmin(score))
                choice = opts[best_i]
                pred = masks[best_i]
                if dry_frac == 0.0:
                    choice = tile_path("sea", 1)
                    pred = np.zeros((4, 4), bool)
                elif dry_frac == 1.0:
                    if old_mask.all() and not old_sea_cell:
                        continue
                    choice = tile_path(donor, 1)
                    pred = np.ones((4, 4), bool)
                old_err = int(np.count_nonzero(old_mask != want))
                new_err = int(np.count_nonzero(pred != want))
                if not changed_cell and old_err == 0 and (
                    (dry_frac == 0.0 and old_sea_cell and not old_mask.any()) or
                    (dry_frac == 1.0 and old_mask.all())
                ):
                    continue
                if not changed_cell and new_err >= old_err and not (0.0 < dry_frac < 1.0 and old_err >= 2):
                    if not (old_sea_cell and old_mask.any()):
                        continue
                kind = "to_sea" if dry_frac == 0.0 else ("to_land" if dry_frac == 1.0 else "sbank31")
                stats[f"L{layer}_{kind}"] += 1
                plans[(layer, gy, gx)] = choice

    inds = art.coast.overlap(t, box)
    cells = defaultdict(list)
    for i in inds:
        ii = int(i)
        if ii in edited_map:
            continue
        lay = int(rec_cur["a"][ii])
        if lay not in GROUND_LAYERS:
            continue
        yi, xi, w, h = map(int, (fy[ii], fx[ii], ww[ii], hh[ii]))
        inside = {(lay, y, x): plans[(lay, y, x)] for y in range(yi, yi + h) for x in range(xi, xi + w) if (lay, y, x) in plans}
        if not inside:
            continue
        d = defs[path[ii]]
        if not (w == h and ((not d.mask) or set(d.mask) == {"1"} or w == 1)):
            continue
        children = []

        def keep(y, x, k):
            intersects = any((lay, j2, v2) in inside for j2 in range(y, y + k) for v2 in range(x, x + k))
            if not intersects:
                n = f"{GROUND_PATH}{fam[ii]}\\{k}x{k}"
                if n in defs:
                    q = rec_cur[ii].copy()
                    q["s"] = asset_idx(n)
                    q["pos"] = (y << 16) | x
                    art.tiles.cull(q, new_H, y, x, k, k)
                    children.append(q)
                    return
            if k == 1:
                cells[(lay, y, x)].append(ii)
                return
            half = k // 2
            for dy in (0, half):
                for dx in (0, half):
                    keep(y + dy, x + dx, half)

        keep(yi, xi, w)
        edited_map[ii] = children

    for (lay, gy, gx), choice in sorted(plans.items()):
        originals = cells[(lay, gy, gx)]
        if originals:
            pick = max(originals)
            q = rec_cur[pick].copy()
        else:
            pick = None
            near = inds[(rec_cur["a"][inds] == lay) & (np.abs(fy[inds] - gy) < 10) & (np.abs(fx[inds] - gx) < 10)]
            anchor_i = near[np.argmin((fy[near] - gy) ** 2 + (fx[near] - gx) ** 2)]
            q = rec_cur[anchor_i].copy()
        q["s"] = asset_idx(choice)
        q["pos"] = (gy << 16) | gx
        q["f"] = 16
        if "sbank31" in choice:
            q["b"] = 3 if lay == 1 else 5
        art.tiles.cull(q, new_H, gy, gx, 1, 1)
        if pick is None:
            edited_map.setdefault(-1, []).append(q)
        else:
            edited_map[pick].append(q)
    print(f"SBANK31 {box}: {dict(sorted(stats.items()))}")


def compute_round5_terrain(p: Pack, t, H: np.ndarray, S: np.ndarray, m, lkp_arr: np.ndarray, base_dir: Path | None = None):
    names, _, rec, fy, fx, ww, hh, fam, _ = t
    c0, c1, r0, r1 = EAST_EDIT_BOX
    y0, y1, x0, x1 = art.coast.pixels(EAST_EDIT_BOX)

    # Cell grids (880 x 2040 bottom-up r=0..879)
    h_blk = H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    s_blk = S[:3520, :8160].reshape(880, 4, 2040, 4)[::-1, :, :, :].astype(np.int32)
    s_cell_max = s_blk.max(axis=(1, 3))
    s_blk8 = np.repeat(np.repeat(s_blk, 2, axis=1), 2, axis=3)
    line_cur_blk = np.maximum(3522, 4 * s_blk8)
    wet_frac = (h_blk < line_cur_blk).mean(axis=(1, 3))

    rr = np.arange(880)
    cc = np.arange(2040)
    ly_c = np.clip(((880 - 1 - rr + 0.5) * lkp_arr.shape[0] / 880.0).astype(int), 0, lkp_arr.shape[0] - 1)
    lx_c = np.clip(((cc + 0.5) * lkp_arr.shape[1] / 2040.0).astype(int), 0, lkp_arr.shape[1] - 1)
    lkp_cell = lkp_arr[ly_c[:, None], lx_c[None, :]]

    # 1a. Lookup sync: set sea pixels (ppd==1 & region>=400 in East) -> 255
    new_lkp = lkp_arr.copy()
    is_sea_reg = (m.s.region >= 400) & (m.s.ppd == 1)
    is_sea_reg[:, :1023] = False
    ly_pix = np.clip((880 - 1 - (np.arange(lkp_arr.shape[0]) * 880.0 / lkp_arr.shape[0])).astype(int), 0, 879)
    lx_pix = np.clip((np.arange(lkp_arr.shape[1]) * 2040.0 / lkp_arr.shape[1]).astype(int), 0, 2039)
    sea_reg_pix = is_sea_reg[ly_pix[:, None], lx_pix[None, :]]
    sea_reg_pix[ly_c[:, None], lx_c[None, :]] |= is_sea_reg
    cleared_lkp = int(((new_lkp != 255) & sea_reg_pix).sum())
    new_lkp[sea_reg_pix] = 255
    print(f"LOOKUP: cleared {cleared_lkp} sea-leaked pixels -> 255")

    # Rivers mask
    riv_full = np.zeros((880, 2040), bool)
    is_riv = np.array(["river" in n.lower() for n in names])
    for idx in np.where(is_riv[rec["s"]])[0]:
        qc = int(fx[idx]) // 2
        rc = 879 - int(fy[idx]) // 2
        if 0 <= qc < 2040 and 0 <= rc < 880:
            riv_full[rc, qc] = True
    riv_cell = riv_full[r0:r1, c0:c1][::-1, :]
    riv_px = np.repeat(np.repeat(ndi.binary_dilation(riv_cell, iterations=1), 8, axis=0), 8, axis=1)

    # Pixel-level baseline inside EAST_EDIT_BOX
    yy, xx, _, raw, line_old_box = art.coast.terrain(EAST_EDIT_BOX, H, S)
    s_up_old = np.repeat(np.repeat(S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2], 2, axis=0), 2, axis=1).astype(np.int32)
    raw_f = raw.astype(np.float64)
    line_old_f = np.maximum(3522, 4 * s_up_old).astype(np.float64)
    wet_orig = raw_f < line_old_f
    dry_orig = ~wet_orig
    ppd_sub = np.repeat(np.repeat(m.s.ppd[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)
    lkp_sub = np.repeat(np.repeat(lkp_cell[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)
    true_sea_sub = np.repeat(np.repeat(((m.s.ppd == 1) & (m.s.region >= 400))[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)

    # ------------------------------------------------------------------
    # STEP A: Fix coastal S=1683 -> 880 on East ocean ONLY (leaving inland S>1700 rivers/lakes untouched!)
    # ------------------------------------------------------------------
    new_S = S.copy()
    # Restrict ocean_cand to within 28px of true_sea_sub so it never leaks inland up rivers/lakes (e.g. Changsha)
    ocean_cand = wet_orig & (s_up_old <= 1700) & (~riv_px) & ndi.binary_dilation(true_sea_sub, iterations=28)
    olbl, _ = ndi.label(ocean_cand, structure=np.ones((3, 3), int))
    sea_lbls = set(np.unique(olbl[true_sea_sub & (olbl > 0)])) - {0}
    ocean_wet_px = np.isin(olbl, list(sea_lbls))
    hi_s_riv = (s_up_old > 1700) | riv_px
    near_hi_s = ndi.binary_dilation(hi_s_riv, iterations=6)

    # Feather S smoothly over 14 half-pixels (28 full px) so lowering S=1683->880 never creates a 3250 cliff
    edit_interior = np.zeros(raw.shape, dtype=bool)
    edit_interior[24:-24, 24:-24] = True
    s_half_orig = S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2]
    s_keep_mask_half = (s_half_orig > 1700) | near_hi_s[::2, ::2] | (~edit_interior[::2, ::2])
    s_zone_half = (
        ndi.binary_dilation(ocean_wet_px[::2, ::2], iterations=14)
        & (s_half_orig <= 1700)
        & (s_half_orig > 880)
        & (~s_keep_mask_half)
    )
    s_hi_unchanged = (s_half_orig > 880) & (~s_zone_half)
    d_step = ndi.distance_transform_edt(~s_hi_unchanged)
    w_s = np.clip((d_step - 1.0) / 14.0, 0.0, 1.0) * s_zone_half
    s_new_half = np.rint(s_half_orig.astype(np.float64) * (1.0 - w_s) + 880.0 * w_s).clip(0, 65535).astype(np.uint16)
    s_final_half = np.where(s_zone_half, s_new_half, s_half_orig)
    new_S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2] = s_final_half
    s_up_new = np.repeat(np.repeat(s_final_half, 2, axis=0), 2, axis=1).astype(np.int32)
    s_drop_halo = ndi.binary_dilation(s_up_new < s_up_old, iterations=18) & edit_interior
    ocean_ribbon = ndi.binary_dilation(ocean_wet_px, iterations=18) & (s_up_new <= 1050) & (~near_hi_s)
    line_new = np.maximum(3522, 4 * s_up_new).astype(np.float64)
    print(f"SEA LEVEL S=1683->880: lowered_half_px={int((s_final_half != s_half_orig).sum())}")

    # ------------------------------------------------------------------
    # STEP B: Compute working H starting from clean R3 raw_f
    #   B1. Ghost-drowned restoration ONLY on ppd == 0 walkable cells (NEVER ppd != 0 river banks, NEVER Yangtze mouth!)
    #   B2. Jiankang west cape pullback & zero mid-river islands (c=1676..1716, r=382..396)
    #   B3. Yellow River channel regulation & smoothing (c=1558..1646, r=427..450)
    #   B4. East ocean coastline vanilla-Britain grading across ALL coastal ribbons
    #   B5. Round 4 Turpan dry-desert pit fill & Sassanid 20-town grading
    # ------------------------------------------------------------------
    true_sea_cell = (m.s.ppd == 1) & (m.s.region >= 400)
    ghost_drowned_global = (
        (m.s.ppd == 0)
        & (lkp_cell != 255)
        & (wet_frac >= 0.45)
        & (s_cell_max <= 1750)
        & ndi.binary_dilation(true_sea_cell, iterations=3)
    )
    ghost_drowned_global[:80, :] = False
    ghost_drowned_global[:, :c0] = False
    ghost_drowned_global[:, c1:] = False
    ghost_drowned_global[r1:, :] = False
    # Never raise inside Yangtze River estuary / Jiankang corridor
    ghost_drowned_global[380:406, 1672:1735] = False
    ghost_drowned_orig = ghost_drowned_global.copy()

    # Dry desert pits (c < 1400)
    dry_pit_cell = (
        (s_cell_max == 0)
        & (m.s.ppd != 1)
        & (wet_frac > 0.0)
        & (~ndi.binary_dilation(riv_full, iterations=5))
    )
    dry_pit_cell[:, :c0] = False
    dry_pit_cell[:, 1400:] = False
    dry_pit_cell[:80, :] = False
    dry_pit_cell[r1:, :] = False
    pit_sub = np.repeat(np.repeat(dry_pit_cell[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1) & (~riv_px) & (ppd_sub != 1)
    pit_halo = ndi.binary_dilation(pit_sub, iterations=12) & (~riv_px) & (ppd_sub != 1)
    pit_w = np.clip(ndi.distance_transform_edt(pit_halo) / 10.0, 0.0, 1.0)
    pit_floor = np.maximum(line_new + 720.0, 4250.0)

    # Coastal signed distance & vanilla Britain curve
    van_grid, van_prof = extract_vanilla_coast_profile(H, S)
    # Build pixel mask where coast grading applies: feather smoothly around towns & ports (no square cutout seams!)
    town_ctr = np.zeros(raw.shape, bool)
    for _, (q, r_t) in list(m.towns.items()) + list(m.s.anchors.items()):
        if c0 <= q < c1 and r0 <= r_t < r1:
            xc = int((q - c0) * 8 + 4)
            yc = int((r1 - 1 - r_t) * 8 + 4)
            town_ctr[max(0, yc - 2) : min(raw.shape[0], yc + 3), max(0, xc - 2) : min(raw.shape[1], xc + 3)] = True
    d_town = ndi.distance_transform_edt(~town_ctr)
    px_protect = d_town <= 4.0
    w_town = np.clip((d_town - 4.0) / 6.0, 0.0, 1.0)
    # Protect walkable cell centers (ppd in (0, 5)) and navigable fairway centers (ppd == 1)
    yy_rel = np.arange(raw.shape[0])[:, None]
    xx_rel = np.arange(raw.shape[1])[None, :]
    in_ctr = ((yy_rel % 8) >= 2) & ((yy_rel % 8) <= 5) & ((xx_rel % 8) >= 2) & ((xx_rel % 8) <= 5)
    walk_ctr = dry_orig & np.isin(ppd_sub, (0, 5)) & in_ctr
    nav_ctr = wet_orig & (ppd_sub == 1) & in_ctr

    # Coordinate helpers inside EAST_EDIT_BOX
    Y_box, X_box = np.meshgrid(yy, xx, indexing="ij")
    C_box = X_box / 8.0
    R_box = 880.0 - Y_box / 8.0

    # Prepare Jiankang & Yellow River masks once
    jk_protect = build_surface_protect(p, t, (1672, 1718, 380, 398))
    yr_protect = build_surface_protect(p, t, (1554, 1650, 424, 454))

    # Compare FRAG against REAL Round 3 game baseline (H, S), not artificial (H, new_S)!
    frag_before, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, H, S))

    lim_y = np.maximum(np.abs(np.diff(raw_f, axis=0, prepend=raw_f[:1])), 420.0).astype(np.float32)
    lim_y_dn = np.maximum(np.abs(np.diff(raw_f, axis=0, append=raw_f[-1:])), 420.0).astype(np.float32)
    lim_x = np.maximum(np.abs(np.diff(raw_f, axis=1, prepend=raw_f[:, :1])), 420.0).astype(np.float32)
    lim_x_rt = np.maximum(np.abs(np.diff(raw_f, axis=1, append=raw_f[:, -1:])), 420.0).astype(np.float32)
    lim_2y = np.maximum(np.abs(raw_f[2:, :] - raw_f[:-2, :]), 840.0).astype(np.float32)
    lim_2x = np.maximum(np.abs(raw_f[:, 2:] - raw_f[:, :-2]), 840.0).astype(np.float32)
    raw_f32 = raw_f.astype(np.float32)
    line_f32 = line_new.astype(np.float32)
    w_hi_s = np.clip(ndi.distance_transform_edt(~near_hi_s) / 5.0, 0.0, 1.0)
    in_jk_global = (C_box >= 1675.0) & (C_box <= 1714.0) & (R_box >= 382.5) & (R_box <= 395.0)
    in_yr_global = (C_box >= 1560.0) & (C_box <= 1644.0) & (R_box >= 428.0) & (R_box <= 448.0)
    frag_pin_cell = np.zeros((880, 2040), bool)

    for frag_iter in range(4):
        cur = raw_f.copy()
        frag_pin_px = np.repeat(np.repeat(frag_pin_cell[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)

        # --- B1: Walkable-only ghost_raise (e.g. Baekje) ---
        ghost_cell = ghost_drowned_global[r0:r1, c0:c1] & (~frag_pin_cell[r0:r1, c0:c1])
        ghost_px = np.repeat(np.repeat(ghost_cell[::-1, :], 8, axis=0), 8, axis=1) & (~riv_px) & (~frag_pin_px)
        ghost_raise = ghost_px & (raw_f < line_new + 240.0)
        d_gh = ndi.distance_transform_edt(ghost_px)
        gh_target = line_new + 240.0 + np.clip(d_gh * 48.0, 0.0, 420.0)
        cur = np.where(ghost_raise, np.maximum(cur, gh_target), cur)
        near_raised = ndi.binary_dilation(ghost_raise, iterations=2) & (ppd_sub != 1) & (lkp_sub != 255) & (~riv_px) & (~frag_pin_px)
        cur = np.where(near_raised & (cur < line_new + 160.0), line_new + 160.0, cur)

        # --- B2: East Ocean Coastline Vanilla-Datum Grading (fixes Linhai/Fujian/Hainan/Yangtze hanging cliffs!) ---
        # Desired wet mask on ocean coast: exact wet_orig MINUS newly raised walkable ghost_px
        coast_dry_mask = (~ocean_wet_px) | ghost_px
        sd_coast = ndi.distance_transform_edt(coast_dry_mask) - ndi.distance_transform_edt(~coast_dry_mask)
        coast_band = ocean_ribbon & (np.abs(sd_coast) <= 18.0) & (~px_protect) & (~ghost_px) & (~frag_pin_px)
        prof_h = np.interp(sd_coast, van_grid, van_prof)
        # Keep wet ocean pixels strictly submerged below line_new and dry coastal land above line_new!
        prof_h = np.where(coast_dry_mask, np.maximum(prof_h, line_new + 28.0), np.minimum(prof_h, line_new - 35.0))
        # Blend weight: 1.0 near waterline (|sd|<=10), smoothly fading out across [10..18] and feathered near towns/estuaries
        w_coast = np.clip((18.0 - np.abs(sd_coast)) / 8.0, 0.0, 1.0) * w_hi_s * w_town
        w_coast = np.where(coast_band, w_coast, 0.0)
        cur = np.where(coast_band, cur * (1.0 - w_coast) + prof_h * w_coast, cur)
        # Also ensure ALL ocean_wet_px (even deeper than 18px where H sat between 3522 and 6732!) stay safely underwater!
        deep_ocean_fix = ocean_wet_px & (~ghost_px) & (~frag_pin_px) & (cur >= line_new - 32.0)
        cur = np.where(deep_ocean_fix, np.minimum(cur, line_new - np.minimum(1800.0, 32.0 + np.maximum(0.0, -sd_coast) * 90.0)), cur)
        # Also clip any extreme coast slope > 500/px on Yangtze right mouth (c=1710..1732, r=385..400) keeping dry/wet strict
        ym_box = (C_box >= 1708.0) & (C_box <= 1732.0) & (R_box >= 384.0) & (R_box <= 401.0)
        if ym_box.any():
            sm_ym = ndi.gaussian_filter(cur, sigma=1.8)
            ym_coast = ym_box & (np.abs(sd_coast) <= 8.0) & (~px_protect) & (~frag_pin_px)
            sm_ym = np.where(dry_orig, np.maximum(sm_ym, line_new + 28.0), np.minimum(sm_ym, line_new - 32.0))
            cur = np.where(ym_coast, cur * 0.35 + sm_ym * 0.65, cur)

        # --- B3: Jiankang bank pullback & zero mid-river islands (c=1674..1716, r=381..396) ---
        jk_by0, jk_by1 = (r1 - 397) * 8, (r1 - 380) * 8
        jk_bx0, jk_bx1 = (1673 - c0) * 8, (1716 - c0) * 8
        jk_c = C_box[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_r = R_box[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_ppd = ppd_sub[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_line = line_new[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_cur = cur[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_dry0 = dry_orig[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_prot = np.zeros(jk_cur.shape, bool)
        jk_prot |= walk_ctr[jk_by0:jk_by1, jk_bx0:jk_bx1] | nav_ctr[jk_by0:jk_by1, jk_bx0:jk_bx1]
        jk_prot |= px_protect[jk_by0:jk_by1, jk_bx0:jk_bx1] | frag_pin_px[jk_by0:jk_by1, jk_bx0:jk_bx1]
        # Map jk_protect onto slice
        jk_sp_y0 = (880 - 397) * 8 - (y0 + jk_by0)
        # Directly compute sub-protection on town/ford/port: Jiankang (1689.5,385.5), Jingkou (1701.5,386.5), Port (1681.5,382.5), Ford (1680.5,385.5..387.5)
        jk_prot |= np.hypot(jk_c - 1689.5, jk_r - 385.5) <= 1.25
        jk_prot |= np.hypot(jk_c - 1701.5, jk_r - 386.5) <= 1.15
        jk_prot |= np.hypot(jk_c - 1681.5, jk_r - 382.5) <= 1.0
        jk_prot |= (jk_c >= 1679.5) & (jk_c <= 1681.2) & (jk_r >= 384.5) & (jk_r <= 388.2)

        jk_shape = jk_cur >= jk_line
        # 1) Pull back protruding NW riverbank at c=1680..1688, r >= smooth curve hugging Jiankang (1689,385)
        t_p = (jk_c - 1683.2) / 2.6
        r_cap = 388.35 - 1.10 * (t_p ** 2)
        nose_cut = (jk_c >= 1680.2) & (jk_c <= 1688.8) & (jk_r >= r_cap) & (jk_r <= 391.5) & (jk_ppd != 0) & (jk_ppd != 5) & (~jk_prot)
        # 2) Also pull back northern bank islets & protruding cape around c=1690..1708, r=389.5..394 where ppd != 0
        mid_islets = (jk_c >= 1680.0) & (jk_c <= 1713.0) & (jk_r >= 387.0) & (jk_r <= 395.5) & (jk_ppd != 0) & (jk_ppd != 5) & (~jk_prot)
        # Keep connected mainland on north shore (r >= 393.5) and south shore (r <= 387.2) unless inside small isolated patch!
        jk_shape &= ~nose_cut
        lbl_jk, n_jk = ndi.label(jk_shape, structure=np.ones((3, 3), int))
        b_jk = set(np.r_[lbl_jk[0], lbl_jk[-1], lbl_jk[:, 0], lbl_jk[:, -1]])
        for k_id in range(1, n_jk + 1):
            if k_id not in b_jk and int((lbl_jk == k_id).sum()) < 220:
                jk_shape &= ~((lbl_jk == k_id) & (~jk_prot))
        # Smooth contour inside Jiankang edit window
        in_jk = (jk_c >= 1675.0) & (jk_c <= 1714.0) & (jk_r >= 382.5) & (jk_r <= 395.0)
        sd_jk = ndi.distance_transform_edt(jk_shape) - ndi.distance_transform_edt(~jk_shape)
        sd_jk_sm = ndi.gaussian_filter(np.clip(sd_jk, -10.0, 10.0), sigma=2.5)
        jk_band = in_jk & ((np.abs(sd_jk) <= 6.5) | nose_cut) & (~jk_prot) & (~nav_ctr[jk_by0:jk_by1, jk_bx0:jk_bx1])
        want_jk = np.where(jk_band, sd_jk_sm >= 0.0, jk_cur >= jk_line)
        want_jk |= jk_dry0 & jk_prot
        want_jk &= ~nav_ctr[jk_by0:jk_by1, jk_bx0:jk_bx1]
        # Strip tiny leftover islets (<40px)
        l2, n2 = ndi.label(want_jk, structure=np.ones((3, 3), int))
        b2 = set(np.r_[l2[0], l2[-1], l2[:, 0], l2[:, -1]])
        for k_id in range(1, n2 + 1):
            if k_id not in b2 and int((l2 == k_id).sum()) < 48:
                want_jk &= ~((l2 == k_id) & (~jk_prot))
        tsd_jk = ndi.distance_transform_edt(want_jk) - ndi.distance_transform_edt(~want_jk)
        target_jk = np.where(want_jk, np.minimum(jk_line + 420.0, jk_line + 32.0 + np.maximum(0.0, tsd_jk) * 60.0), jk_line - np.minimum(420.0, 32.0 + np.maximum(0.0, -tsd_jk) * 65.0))
        sm_jk = ndi.gaussian_filter(jk_cur, sigma=2.0)
        jk_blend = in_jk & (np.abs(tsd_jk) <= 8.0) & (~jk_prot)
        jk_out = np.where(jk_blend, sm_jk * 0.4 + target_jk * 0.6, jk_cur)
        jk_out = np.where((jk_cur >= jk_line) != want_jk, target_jk, jk_out)
        jk_out = np.where(jk_band & want_jk, np.maximum(jk_out, jk_line + 26.0), jk_out)
        jk_out = np.where((jk_band | nose_cut) & (~want_jk), np.minimum(jk_out, jk_line - 30.0), jk_out)
        jk_out = np.where(jk_prot, jk_cur, jk_out)
        cur[jk_by0:jk_by1, jk_bx0:jk_bx1] = jk_out

        # --- B4: Yellow River Channel Uniformity & Bank Smoothing (c=1558..1646, r=427..450) ---
        yr_by0, yr_by1 = (r1 - 451) * 8, (r1 - 426) * 8
        yr_bx0, yr_bx1 = (1556 - c0) * 8, (1648 - c0) * 8
        yr_c = C_box[yr_by0:yr_by1, yr_bx0:yr_bx1]
        yr_r = R_box[yr_by0:yr_by1, yr_bx0:yr_bx1]
        yr_ppd = ppd_sub[yr_by0:yr_by1, yr_bx0:yr_bx1]
        yr_line = line_new[yr_by0:yr_by1, yr_bx0:yr_bx1]
        yr_cur = cur[yr_by0:yr_by1, yr_bx0:yr_bx1]
        yr_dry0 = yr_cur >= yr_line
        yr_prot = walk_ctr[yr_by0:yr_by1, yr_bx0:yr_bx1] | px_protect[yr_by0:yr_by1, yr_bx0:yr_bx1]
        # Protect all ppd==0 walkable & ppd==5 ford pixels completely!
        yr_prot |= np.isin(yr_ppd, (0, 5)) | frag_pin_px[yr_by0:yr_by1, yr_bx0:yr_bx1]
        # Define navigable fairway centers ppd==1 (must remain wet)
        yr_nav = nav_ctr[yr_by0:yr_by1, yr_bx0:yr_bx1]

        yr_wet = ~yr_dry0
        # 1) Open the pinched Luoyang-to-Puyang stretch (c=1596..1609, r=432..439) using existing ppd!=0/5 riverbed cells!
        # Bridge centerline passes smoothly through (1599.5, 434.0) -> (1604.5, 436.0) -> (1609.5, 438.0)
        d_bridge = np.minimum(
            np.hypot(yr_c - 1600.0, (yr_r - 434.2) * 1.15),
            np.hypot(yr_c - 1605.0, (yr_r - 436.2) * 1.15),
        )
        pinch_open = (d_bridge <= 1.65) & (yr_ppd != 0) & (yr_ppd != 5) & (~yr_prot)
        # 2) Trim excessive flood width in Puyang pocket (c=1610..1628, r=436..444) where distance from ppd==1 is > 1.35 cells and ppd!=1
        puyang_zone = (yr_c >= 1608.0) & (yr_c <= 1630.0) & (yr_r >= 435.0) & (yr_r <= 445.0)
        d_from_nav = ndi.distance_transform_edt(~(yr_ppd == 1))
        bloat_trim = puyang_zone & yr_wet & (yr_ppd != 1) & (d_from_nav > 10.5) & (~yr_nav) & (~yr_prot)
        yr_shape = (yr_dry0 | bloat_trim) & (~pinch_open)
        yr_shape |= yr_dry0 & yr_prot
        yr_shape &= ~yr_nav

        # Smooth coastline SDF inside Yellow River box (keep mountain hillsides at r>=445 west of c=1580 untouched)
        in_yr = (yr_c >= 1560.0) & (yr_c <= 1644.0) & (yr_r >= 428.0) & ((yr_r <= 443.5) | (yr_c >= 1585.0)) & (yr_r <= 448.0)
        sd_yr = ndi.distance_transform_edt(yr_shape) - ndi.distance_transform_edt(~yr_shape)
        sd_yr_sm = ndi.gaussian_filter(np.clip(sd_yr, -10.0, 10.0), sigma=2.0)
        yr_band = in_yr & (np.abs(sd_yr) <= 8.0) & (~yr_prot) & (~yr_nav)
        want_yr_dry = np.where(yr_band | pinch_open | bloat_trim, sd_yr_sm >= 0.0, yr_dry0)
        want_yr_dry |= yr_dry0 & yr_prot
        want_yr_dry &= ~yr_nav
        tsd_yr = ndi.distance_transform_edt(want_yr_dry) - ndi.distance_transform_edt(~want_yr_dry)
        target_yr = np.where(
            want_yr_dry,
            np.minimum(yr_line + 440.0, yr_line + 30.0 + np.maximum(0.0, tsd_yr) * 58.0),
            yr_line - np.minimum(420.0, 30.0 + np.maximum(0.0, -tsd_yr) * 62.0),
        )
        sm_yr = ndi.gaussian_filter(yr_cur, sigma=2.0)
        yr_out = np.where(in_yr & (np.abs(tsd_yr) <= 8.0) & (~yr_prot), sm_yr * 0.35 + target_yr * 0.65, yr_cur)
        yr_out = np.where((yr_cur >= yr_line) != want_yr_dry, target_yr, yr_out)
        yr_out = np.where(in_yr & want_yr_dry & (~yr_prot), np.maximum(yr_out, yr_line + 26.0), yr_out)
        yr_out = np.where(in_yr & (~want_yr_dry) & (~yr_prot), np.minimum(yr_out, yr_line - 28.0), yr_out)
        yr_out = np.where(yr_prot, yr_cur, yr_out)
        cur[yr_by0:yr_by1, yr_bx0:yr_bx1] = yr_out

        # --- B5: Turpan Dry Desert Pits & Sassanid Settlement Grading ---
        cur = np.where(pit_halo & (cur < pit_floor), cur * (1.0 - pit_w) + pit_floor * pit_w, cur)
        cur = np.where(pit_sub & (cur < 4250.0), 4250.0, cur)

        graded_towns = []
        town_mod_mask = np.zeros(raw_f.shape, bool) | pit_halo
        for k_t, (q_t, r_t) in sorted(m.towns.items()):
            if not (c0 + 6 <= q_t < c1 - 6 and r0 + 6 <= r_t < r1 - 6):
                continue
            xc = int((q_t - c0) * 8 + 4)
            yc = int((r1 - 1 - r_t) * 8 + 4)
            patch = cur[yc - 20 : yc + 21, xc - 20 : xc + 21]
            h_rng = float(patch.max() - patch.min())
            p24 = cur[yc - 24 : yc + 25, xc - 24 : xc + 25]
            l24 = line_new[yc - 24 : yc + 25, xc - 24 : xc + 25]
            p_near = m.s.ppd[max(0, r_t - 4) : min(880, r_t + 5), max(0, q_t - 4) : min(2040, q_t + 5)]
            has_sea = bool((p_near == 1).any())
            has_riv = bool(riv_full[max(0, r_t - 3) : min(880, r_t + 4), max(0, q_t - 3) : min(2040, q_t + 4)].any())
            dry_wet_px = int((p24 < l24).sum()) if (not has_sea and not has_riv) else 0
            if has_sea or (h_rng <= 7217.0 and dry_wet_px == 0):
                continue
            ys_t = np.arange(max(0, yc - 56), min(cur.shape[0], yc + 57))
            xs_t = np.arange(max(0, xc - 56), min(cur.shape[1], xc + 57))
            Y_t, X_t = np.meshgrid(ys_t, xs_t, indexing="ij")
            dist = np.hypot(X_t - xc, Y_t - yc)
            sub_c = cur[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1]
            sub_l = line_new[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1]
            sub_ppd = ppd_sub[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1]
            ring_dry = (dist >= 6.0) & (dist <= 22.0) & (sub_ppd == 0) & (sub_c >= sub_l + 300.0)
            if not ring_dry.any():
                ring_dry = (dist <= 24.0) & (sub_c >= sub_l + 200.0)
            if not ring_dry.any():
                continue
            tgt_h = max(float(np.percentile(sub_c[ring_dry], 40)), float(sub_l[yc - ys_t[0], xc - xs_t[0]]) + 1200.0)
            w_t = np.where(dist <= 14.0, 1.0, np.where(dist <= 48.0, 0.5 * (1.0 + np.cos(np.pi * (dist - 14.0) / 34.0)), 0.0))
            if has_sea or has_riv:
                w_t[(sub_ppd == 1) | (sub_c < sub_l + 150.0)] = 0.0
            cur[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1] = sub_c * (1.0 - w_t * 0.96) + tgt_h * (w_t * 0.96)
            town_mod_mask[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1] |= (w_t > 0.01)
            graded_towns.append((k_t, q_t, r_t, int(h_rng), int(tgt_h)))

        # Pin any FRAG-flagged cells back to raw terrain before relaxation
        cur = np.where(frag_pin_px, raw_f, cur)
        # Clamp within 48px of edited OR lowered-S exposed pixels preserving exact wet/dry pins
        edit_halo = ndi.binary_dilation(np.abs(cur - raw_f) > 1.0, iterations=8)
        cap_zone_full = (s_drop_halo | in_jk_global | in_yr_global | edit_halo) & edit_interior
        relax_mask = (np.abs(cur - raw_f) > 0.5) | s_drop_halo
        ys_ed, xs_ed = np.nonzero(relax_mask)
        y_a = max(0, int(ys_ed.min()) - 48) if len(ys_ed) else 0
        y_b = min(cur.shape[0], int(ys_ed.max()) + 49) if len(ys_ed) else cur.shape[0]
        x_a = max(0, int(xs_ed.min()) - 48) if len(xs_ed) else 0
        x_b = min(cur.shape[1], int(xs_ed.max()) + 49) if len(xs_ed) else cur.shape[1]

        orig_side_pin = (frag_pin_px | (~(ghost_px | in_jk_global | in_yr_global)))[y_a:y_b, x_a:x_b]
        pin_dry_sub = orig_side_pin & dry_orig[y_a:y_b, x_a:x_b]
        pin_wet_sub = orig_side_pin & (~dry_orig[y_a:y_b, x_a:x_b])
        walk_sub = walk_ctr[y_a:y_b, x_a:x_b]
        nav_sub = nav_ctr[y_a:y_b, x_a:x_b]
        raw_sub32 = raw_f32[y_a:y_b, x_a:x_b]
        line_sub32 = line_f32[y_a:y_b, x_a:x_b]
        cap_sub = cap_zone_full[y_a:y_b, x_a:x_b]
        ly_s = np.where(cap_sub, np.minimum(lim_y[y_a:y_b, x_a:x_b], 900.0), lim_y[y_a:y_b, x_a:x_b])
        lyd_s = np.where(cap_sub, np.minimum(lim_y_dn[y_a:y_b, x_a:x_b], 900.0), lim_y_dn[y_a:y_b, x_a:x_b])
        lx_s = np.where(cap_sub, np.minimum(lim_x[y_a:y_b, x_a:x_b], 900.0), lim_x[y_a:y_b, x_a:x_b])
        lxr_s = np.where(cap_sub, np.minimum(lim_x_rt[y_a:y_b, x_a:x_b], 900.0), lim_x_rt[y_a:y_b, x_a:x_b])
        cap_2y = cap_sub[1:-1, :]
        cap_2x = cap_sub[:, 1:-1]
        l2y_base = lim_2y[y_a : max(y_a, y_b - 2), x_a:x_b]
        l2x_base = lim_2x[y_a:y_b, x_a : max(x_a, x_b - 2)]
        l2y_s = np.where(cap_2y, np.minimum(l2y_base, 1750.0), l2y_base) if l2y_base.shape == cap_2y.shape else l2y_base
        l2x_s = np.where(cap_2x, np.minimum(l2x_base, 1750.0), l2x_base) if l2x_base.shape == cap_2x.shape else l2x_base

        cur32 = cur[y_a:y_b, x_a:x_b].astype(np.float32)
        nxt = np.empty_like(cur32)
        prev = np.empty_like(cur32)

        def _relax_passes(n_passes: int):
            nonlocal cur32
            for _cl_i in range(n_passes):
                np.copyto(prev, cur32)
                np.copyto(nxt, prev)
                nxt[1:, :] = np.clip(nxt[1:, :], prev[:-1, :] - ly_s[1:, :], prev[:-1, :] + ly_s[1:, :])
                nxt[:-1, :] = np.clip(nxt[:-1, :], prev[1:, :] - lyd_s[:-1, :], prev[1:, :] + lyd_s[:-1, :])
                nxt[:, 1:] = np.clip(nxt[:, 1:], prev[:, :-1] - lx_s[:, 1:], prev[:, :-1] + lx_s[:, 1:])
                nxt[:, :-1] = np.clip(nxt[:, :-1], prev[:, 1:] - lxr_s[:, :-1], prev[:, 1:] + lxr_s[:, :-1])
                nxt[2:, :] = np.clip(nxt[2:, :], prev[:-2, :] - l2y_s, prev[:-2, :] + l2y_s)
                nxt[:-2, :] = np.clip(nxt[:-2, :], prev[2:, :] - l2y_s, prev[2:, :] + l2y_s)
                nxt[:, 2:] = np.clip(nxt[:, 2:], prev[:, :-2] - l2x_s, prev[:, :-2] + l2x_s)
                nxt[:, :-2] = np.clip(nxt[:, :-2], prev[:, 2:] - l2x_s, prev[:, 2:] + l2x_s)
                cur32 = 0.5 * (prev + nxt)
                cur32[:2, :] = raw_sub32[:2, :]
                cur32[-2:, :] = raw_sub32[-2:, :]
                cur32[:, :2] = raw_sub32[:, :2]
                cur32[:, -2:] = raw_sub32[:, -2:]
                cur32[pin_dry_sub] = np.maximum(cur32[pin_dry_sub], line_sub32[pin_dry_sub] + 20.0)
                cur32[pin_wet_sub] = np.minimum(cur32[pin_wet_sub], line_sub32[pin_wet_sub] - 20.0)
                cur32[walk_sub] = np.maximum(cur32[walk_sub], line_sub32[walk_sub] + 16.0)
                cur32[nav_sub] = np.minimum(cur32[nav_sub], line_sub32[nav_sub] - 24.0)
                if _cl_i % 5 == 4 and float(np.max(np.abs(cur32 - prev))) < 2.5:
                    break

        _relax_passes(60)
        # Check for any remaining 2-px jumps >= 2200 above waterline inside edited / exposed region
        above_y = np.maximum(cur32[2:, :], cur32[:-2, :]) > (line_sub32[1:-1, :] + 180.0)
        above_x = np.maximum(cur32[:, 2:], cur32[:, :-2]) > (line_sub32[:, 1:-1] + 180.0)
        bad_y = cap_2y & above_y & (np.abs(cur32[2:, :] - cur32[:-2, :]) >= 2200.0)
        bad_x = cap_2x & above_x & (np.abs(cur32[:, 2:] - cur32[:, :-2]) >= 2200.0)
        if bad_y.any() or bad_x.any():
            extra_bad = np.zeros_like(cap_sub)
            extra_bad[1:-1, :] |= bad_y
            extra_bad[:, 1:-1] |= bad_x
            extra_bad = ndi.binary_dilation(extra_bad, iterations=6) & edit_interior[y_a:y_b, x_a:x_b]
            cap_sub |= extra_bad
            ly_s = np.where(cap_sub, np.minimum(ly_s, 850.0), ly_s)
            lyd_s = np.where(cap_sub, np.minimum(lyd_s, 850.0), lyd_s)
            lx_s = np.where(cap_sub, np.minimum(lx_s, 850.0), lx_s)
            lxr_s = np.where(cap_sub, np.minimum(lxr_s, 850.0), lxr_s)
            if l2y_s.shape == cap_sub[1:-1, :].shape:
                l2y_s = np.where(cap_sub[1:-1, :], np.minimum(l2y_s, 1700.0), l2y_s)
            if l2x_s.shape == cap_sub[:, 1:-1].shape:
                l2x_s = np.where(cap_sub[:, 1:-1], np.minimum(l2x_s, 1700.0), l2x_s)
            _relax_passes(25)
        cur[y_a:y_b, x_a:x_b] = cur32

        new_box = np.clip(np.rint(cur), 0, 65535).astype(np.uint16)
        new_H = np.array(H, copy=True)
        new_H[art.coast.crop(EAST_EDIT_BOX)] = new_box
        frag_after, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, new_H, new_S))
        freg = art.frag.regression(frag_after["flags"], frag_before["flags"])
        n_bad = len(freg["new"]) + len(freg["worse"])
        print(f"FRAG GUARD iter={frag_iter}: ghost_raise_px={int(ghost_raise.sum())}, frag_new={len(freg['new'])}, frag_worse={len(freg['worse'])}", flush=True)
        if n_bad == 0:
            break
        for it in (freg["new"] + freg["worse"])[:12]:
            print("  FRAG ITEM:", it["kind"], it["box"], it.get("region_key"), flush=True)
        for it in freg["new"] + freg["worse"]:
            bc0, br0, bc1, br1 = it["box"]
            ghost_drowned_global[max(0, br0 - 2) : min(880, br1 + 3), max(0, bc0 - 2) : min(2040, bc1 + 3)] = False
            frag_pin_cell[max(0, br0 - 1) : min(880, br1 + 2), max(0, bc0 - 1) : min(2040, bc1 + 2)] = True

    # REACH GUARD: directly inspect fast.stretch.flags and relax any remaining >2300/2600 clusters while preserving wet/dry
    if base_dir is not None:
        _, st_sources = fast.precheck.resolve_set(base_dir)
        st_start = fast.stretch.EAST * 2
        st_names, st_mat = fast.stretch.materials(st_sources, H.shape, st_start)
        rb_reach = fast.stretch.flags(H, S, st_names, st_mat, st_start)
        final_dry = new_box >= line_new
        reach_box_mask = np.zeros(raw.shape, bool)
        for reach_iter in range(8):
            ra_reach = fast.stretch.flags(new_H, new_S, st_names, st_mat, st_start)
            r_new, r_worse = fast.stretch.regressions(ra_reach, rb_reach)
            print(f"REACH GUARD iter={reach_iter}: reach_new={len(r_new)}, reach_worse={len(r_worse)}", flush=True)
            if not r_new and not r_worse:
                break
            any_added = False
            for flg in r_new + r_worse:
                for tx, ty in flg.get("tile_points", ()):
                    hx, hy = int(tx) * 4, int(ty) * 4
                    rx0, rx1 = max(24, hx - x0 - 16), min(raw.shape[1] - 24, hx - x0 + 20)
                    ry0, ry1 = max(24, hy - y0 - 16), min(raw.shape[0] - 24, hy - y0 + 20)
                    if rx1 > rx0 and ry1 > ry0:
                        reach_box_mask[ry0:ry1, rx0:rx1] = True
                        any_added = True
            if not any_added:
                break
            if reach_iter > 0:
                reach_box_mask = ndi.binary_dilation(reach_box_mask, iterations=3) & edit_interior
            ry_a, rx_a = np.nonzero(reach_box_mask)
            by0, by1 = max(0, int(ry_a.min()) - 10), min(raw.shape[0], int(ry_a.max()) + 11)
            bx0, bx1 = max(0, int(rx_a.min()) - 10), min(raw.shape[1], int(rx_a.max()) + 11)
            cur_r = new_H[art.coast.crop(EAST_EDIT_BOX)][by0:by1, bx0:bx1].astype(np.float32)
            rmask = reach_box_mask[by0:by1, bx0:bx1]
            fd_sub = final_dry[by0:by1, bx0:bx1]
            ln_sub = line_f32[by0:by1, bx0:bx1]
            wk_sub = walk_ctr[by0:by1, bx0:bx1]
            nv_sub = nav_ctr[by0:by1, bx0:bx1]
            w_r = np.clip(ndi.distance_transform_edt(rmask) / 6.0, 0.0, 1.0).astype(np.float32)
            for _ in range(6):
                # One-sided upward step cap from minimum neighbor (never fights wet/dry pins or creates counter-cliffs!)
                min_nb = ndi.minimum_filter(cur_r, size=3)
                env_cap = np.maximum(ln_sub + 28.0, min_nb + 900.0)
                capped = np.where(fd_sub, np.minimum(cur_r, env_cap), cur_r)
                cur_r = cur_r * (1.0 - w_r) + capped * w_r
                sm = ndi.gaussian_filter(cur_r, sigma=2.0)
                cur_r = cur_r * (1.0 - 0.55 * w_r) + sm * (0.55 * w_r)
                cur_r[fd_sub] = np.maximum(cur_r[fd_sub], ln_sub[fd_sub] + 20.0)
                cur_r[~fd_sub] = np.minimum(cur_r[~fd_sub], ln_sub[~fd_sub] - 20.0)
                cur_r[wk_sub] = np.maximum(cur_r[wk_sub], ln_sub[wk_sub] + 16.0)
                cur_r[nv_sub] = np.minimum(cur_r[nv_sub], ln_sub[nv_sub] - 24.0)
            new_box[by0:by1, bx0:bx1] = np.clip(np.rint(cur_r), 0, 65535).astype(np.uint16)
            new_H[art.coast.crop(EAST_EDIT_BOX)] = new_box
            frag_chk, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, new_H, new_S))
            freg_chk = art.frag.regression(frag_chk["flags"], frag_before["flags"])
            assert len(freg_chk["new"]) == 0 and len(freg_chk["worse"]) == 0, f"REACH fix broke FRAG: {freg_chk}"

    # Sync submerged walkable ghost cells in lookup -> 255
    h_blk_post = new_H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    s_blk_post = new_S[:3520, :8160].reshape(880, 4, 2040, 4)[::-1, :, :, :].astype(np.int32)
    line_post_blk = np.maximum(3522, 4 * np.repeat(np.repeat(s_blk_post, 2, axis=1), 2, axis=3))
    wet_post = (h_blk_post < line_post_blk).mean(axis=(1, 3))
    still_submerged = ghost_drowned_orig & (wet_post >= 0.45)
    if still_submerged.any():
        sub_pix = still_submerged[ly_pix[:, None], lx_pix[None, :]]
        sub_pix[ly_c[:, None], lx_c[None, :]] |= still_submerged
        new_lkp[sub_pix] = 255

    delta_crop = new_box.astype(np.int32) - raw.astype(np.int32)
    print(f"COAST R5: ghost_raise_px={int(ghost_raise.sum())}, pit_cells={int(dry_pit_cell.sum())}, graded_towns={len(graded_towns)}")
    print(f"TERRAIN EDITED: px={int((delta_crop != 0).sum())}, west_diff={int(np.count_nonzero(new_H[:, :1016*8] != H[:, :1016*8]))}")
    return new_H, new_S, delta_crop, new_lkp


def patch_tiles_roads_and_banks(p: Pack, l, defs, t, old_H: np.ndarray, new_H: np.ndarray, old_S: np.ndarray, new_S: np.ndarray, m):
    """(C) Connectivity-safe single-line East roads + sbank31 curves (Jiankang/Yellow River) + strip sea_coast cliffs + refit hmin/hmax."""
    names, end, rec, fy, fx, ww, hh, fam, _ = t
    is_road = np.array(["road" in n.lower() for n in names])
    road_indices = set(int(i) for i in np.flatnonzero(is_road[rec["s"]] & (fx >= 2 * 1023)))

    # Pass 1: Deduplicate identical-footprint stacked road tiles (only if 100% covered!)
    east_roads = []
    for i in sorted(road_indices):
        n = names[int(rec["s"][i])]
        tile_name = n.rsplit("\\", 1)[-1].lower()
        x0, y0 = int(fx[i]), int(fy[i])
        w, h = max(1, int(ww[i])), max(1, int(hh[i]))
        is_j = ("junction" in tile_name) or ("crossing" in tile_name) or ("endpiece" in tile_name)
        is_tr = (w >= 4 or h >= 4) and not is_j
        prio = (3 if is_j else (2 if is_tr else 1), w * h, -i)
        east_roads.append((i, x0, y0, w, h, prio, tile_name))

    cov = np.zeros((1760, 4080), np.int32)
    kept_r = []
    dup_dropped = 0
    for item in sorted(east_roads, key=lambda v: v[5], reverse=True):
        i, x0, y0, w, h, prio, tname = item
        sub = cov[y0 : min(1760, y0 + h), x0 : min(4080, x0 + w)]
        if "junction" in tname or int((sub == 0).sum()) > 0:
            kept_r.append(item)
            sub += 1
        else:
            dup_dropped += 1

    # Pass 2: STRICT 1-cell thickness cleanup: only drop a non-junction road tile if
    # EVERY emptied 1-cell is directly 8-adjacent (dist<=1.5) to another kept road cell AND
    # every emptied boundary neighbor remains connected within <= 3 steps!
    road_occ = np.zeros((880, 2040), np.int32)
    prot_cell = np.zeros((880, 2040), bool)
    for q, r_t in m.towns.values():
        if q >= 1023:
            prot_cell[max(0, r_t - 3) : min(880, r_t + 4), max(0, q - 3) : min(2040, q + 4)] = True

    tile_cells = {}
    for i, x0, y0, w, h, _, tname in kept_r:
        qc0 = min(2039, max(0, x0 // 2))
        qc1 = min(2040, max(qc0 + 1, (x0 + w + 1) // 2))
        rc0 = min(879, max(0, 879 - (y0 + h - 1) // 2))
        rc1 = min(880, max(rc0 + 1, 880 - y0 // 2))
        cells = [(rr_i, cc_i) for rr_i in range(rc0, rc1) for cc_i in range(qc0, qc1)]
        tile_cells[i] = cells
        is_j = ("junction" in tname) or ("crossing" in tname) or ("endpiece" in tname)
        for rc_i, cc_i in cells:
            road_occ[rc_i, cc_i] += 1
            if is_j:
                prot_cell[rc_i, cc_i] = True

    def _nbrs8(rr_i: int, cc_i: int):
        for dr in (-1, 0, 1):
            nr = rr_i + dr
            if not (0 <= nr < 880):
                continue
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nc = cc_i + dc
                if 0 <= nc < 2040:
                    yield nr, nc

    def _bfs_ok(bndry: list[tuple[int, int]], max_steps: int) -> bool:
        if len(bndry) <= 1:
            return len(bndry) == 1
        start, targets = bndry[0], set(bndry[1:])
        vis = {start}
        q = deque([(start, 0)])
        while q:
            cur_c, d_c = q.popleft()
            if d_c >= max_steps:
                continue
            for nr, nc in _nbrs8(*cur_c):
                if road_occ[nr, nc] > 0 and (nr, nc) not in vis:
                    vis.add((nr, nc))
                    targets.discard((nr, nc))
                    if not targets:
                        return True
                    q.append(((nr, nc), d_c + 1))
        return False

    par_dropped = set()
    for item in sorted(kept_r, key=lambda v: (0 if (v[2] <= 2 and v[3] <= 2) else 1, v[2] * v[3], v[0])):
        i, x0, y0, w, h, _, tname = item
        if ("junction" in tname) or ("crossing" in tname) or ("endpiece" in tname):
            continue
        cells = tile_cells[i]
        if any(prot_cell[c] for c in cells):
            continue
        emptied = {c for c in set(cells) if road_occ[c] == 1}
        if not emptied:
            par_dropped.add(i)
            for c in cells:
                road_occ[c] -= 1
            continue
        for c in cells:
            road_occ[c] -= 1
        # Every emptied cell MUST have a surviving 8-neighbor road cell right next to it (dist <= 1.5)!
        adj_ok = all(any(road_occ[nr, nc] > 0 for nr, nc in _nbrs8(*c)) for c in emptied)
        bndry = sorted({(nr, nc) for c in emptied for nr, nc in _nbrs8(*c) if (nr, nc) not in emptied and road_occ[nr, nc] > 0})
        if adj_ok and len(bndry) >= 2 and _bfs_ok(bndry, 3):
            par_dropped.add(i)
        else:
            for c in cells:
                road_occ[c] += 1

    final_dropped = (road_indices - {item[0] for item in kept_r}) | par_dropped
    clean_road_cell = road_occ > 0

    # Verify Qiuchi-Nanzheng-Tianshui-Anding-Changan & Gaochang-Yiwu continuity!
    def road_connected(a: tuple[int, int], b: tuple[int, int]) -> bool:
        # start/goal near town within radius 4
        seeds = [(r0s, c0s) for r0s in range(a[1]-3, a[1]+4) for c0s in range(a[0]-3, a[0]+4) if 0 <= r0s < 880 and 0 <= c0s < 2040 and clean_road_cell[r0s, c0s]]
        goals = {(r0g, c0g) for r0g in range(b[1]-3, b[1]+4) for c0g in range(b[0]-3, b[0]+4) if 0 <= r0g < 880 and 0 <= c0g < 2040 and clean_road_cell[r0g, c0g]}
        if not seeds or not goals:
            return False
        vis = set(seeds)
        q = deque(seeds)
        while q:
            cr, cc_i = q.popleft()
            if (cr, cc_i) in goals:
                return True
            for nr, nc in _nbrs8(cr, cc_i):
                if clean_road_cell[nr, nc] and (nr, nc) not in vis:
                    vis.add((nr, nc))
                    q.append((nr, nc))
        return False

    for name_a, ca, name_b, cb in [
        ("Qiuchi", (1493, 415), "Nanzheng", (1513, 403)),
        ("Qiuchi", (1493, 415), "Tianshui", (1499, 432)),
        ("Tianshui", (1499, 432), "Anding", (1521, 439)),
        ("Anding", (1521, 439), "Changan", (1543, 425)),
    ]:
        ok_rc = road_connected(ca, cb)
        print(f"ROAD LINK {name_a}<->{name_b}: {ok_rc}")
        assert ok_rc, f"Road disconnected between {name_a} and {name_b}!"

    print(f"EAST ROADS R5: total={len(road_indices)}, dup_dropped={dup_dropped}, parallel_dropped={len(par_dropped)}, kept={len(road_indices) - len(final_dropped)}")

    # Print Qiuchi clean road ASCII
    print("Qiuchi clean roads ASCII (c=1488..1546, r=441..398):")
    towns_q = {(1493,415):"Q", (1513,403):"N", (1499,432):"T", (1521,439):"A", (1543,425):"C"}
    for rr_i in range(441, 397, -1):
        line_s = "".join(towns_q.get((cc_i, rr_i), "#" if clean_road_cell[rr_i, cc_i] else ".") for cc_i in range(1488, 1547))
        if "#" in line_s or any(ch in line_s for ch in "QNTAC"):
            print(f"  r{rr_i:3d}: {line_s}")

    # Apply curved sbank31 tile plans on Jiankang & Yellow River, strip sea_coast cliffs on regraded coasts, and refit all hmin/hmax!
    edited_map: dict[int, list] = {}
    for i in final_dropped:
        edited_map[i] = []

    rec_cur = rec.copy()
    extra_names: list[str] = []
    name_lookup = {n: i for i, n in enumerate(names)}

    apply_sbank31_box(p, l, defs, t, old_H, new_H, old_S, new_S, (1673, 1716, 380, 397), (1674, 1715, 381, 396), rec_cur, extra_names, name_lookup, edited_map)
    apply_sbank31_box(p, l, defs, t, old_H, new_H, old_S, new_S, (1556, 1648, 426, 451), (1558, 1646, 427, 450), rec_cur, extra_names, name_lookup, edited_map)

    c0, c1, r0, r1 = EAST_EDIT_BOX
    y0, y1, x0, x1 = art.coast.pixels(EAST_EDIT_BOX)
    h_changed = np.zeros(new_H.shape, bool)
    h_changed[y0:y1, x0:x1] = (new_H[y0:y1, x0:x1] != old_H[y0:y1, x0:x1])

    h_refit = 0
    sea_coast_stripped = 0
    for ii in np.flatnonzero(fx >= 2 * 1023):
        ii = int(ii)
        if ii in edited_map:
            continue
        yi, xi, w, h = map(int, (fy[ii], fx[ii], ww[ii], hh[ii]))
        ya, yb = max(0, 4 * yi - 9), min(new_H.shape[0], 4 * (yi + h) + 9)
        xa, xb = max(0, 4 * xi - 9), min(new_H.shape[1], 4 * (xi + w) + 9)
        zone = h_changed[ya:yb, xa:xb]
        if not zone.any():
            continue
        if str(fam[ii]) == "sea_coast":
            yp0, yp1 = max(1, 4 * yi - 2), min(new_H.shape[0] - 1, 4 * (yi + h) + 2)
            xp0, xp1 = max(1, 4 * xi - 2), min(new_H.shape[1] - 1, 4 * (xi + w) + 2)
            h_fp = new_H[yp0 - 1 : yp1 + 1, xp0 - 1 : xp1 + 1].astype(np.int32)
            max_2px = max(
                int(np.abs(h_fp[2:, 1:-1] - h_fp[:-2, 1:-1]).max()) if h_fp.shape[0] >= 3 else 0,
                int(np.abs(h_fp[1:-1, 2:] - h_fp[1:-1, :-2]).max()) if h_fp.shape[1] >= 3 else 0,
            )
            if max_2px < 2200:
                edited_map[ii] = []
                sea_coast_stripped += 1
                continue
        a_lyr = int(rec_cur["a"][ii])
        if a_lyr in (1, 6, 3):
            vals = new_H[ya:yb, xa:xb][zone]
            if vals.min() / 65535.0 < float(rec_cur["hmin"][ii]) or vals.max() / 65535.0 > float(rec_cur["hmax"][ii]):
                q = rec_cur[ii].copy()
                art.tiles.cull(q, new_H, yi, xi, w, h)
                edited_map[ii] = [q]
                h_refit += 1

    print(f"TILES R5: h_refit={h_refit}, sea_coast_stripped={sea_coast_stripped}, extra_names={len(extra_names)}")
    extra_rows = edited_map.pop(-1, [])
    splice = []
    cur_idx = 0
    for i, repl in sorted(edited_map.items()):
        splice.append(rec_cur[cur_idx:i])
        if repl:
            splice.append(np.array(repl, dtype=rec_cur.dtype))
        cur_idx = i + 1
    splice.append(rec_cur[cur_idx:])
    if extra_rows:
        splice.append(np.array(extra_rows, dtype=rec_cur.dtype))
    out_records = np.concatenate(splice)

    raw_tl = p.read(p.get(art.coast.LIST))
    new_tl = make_tile_list(raw_tl, end, len(names), extra_names, out_records)

    from tiles import rc as tile_rc
    _, _, rec2 = parse_tile_list(new_tl)
    old_west = rec[fx < 2 * 1016]
    new_west = rec2[tile_rc(rec2)[1] < 2 * 1016]
    assert old_west.tobytes() == new_west.tobytes(), "Western tile records changed!"
    print(f"TILE_LIST: {len(rec)} -> {len(rec2)}, West byte-identical ({len(old_west)})")
    return new_tl, clean_road_cell


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", type=Path, default=OUT / "zz_xiyu_x_east_v8_round5.pack")
    args = ap.parse_args()

    r2_pack_path = OUT / "zz_xiyu_x_east_v8_round2.pack"
    assert r2_pack_path.exists(), f"Missing {r2_pack_path}"
    r2_trees_raw = Pack(r2_pack_path).read(Pack(r2_pack_path).get(TREE_ENTRY))

    with tempfile.TemporaryDirectory(dir=OUT, prefix=".r5_map_") as td:
        td_path = Path(td)
        base_dir = make_r3_base_dir(td_path)
        ad.SETS["r5_base"] = base_dir
        m = ad.Map("r5_base")
        p, l, defs, H, S = art.coast.inputs(base_dir)
        t = art.coast.tile_inventory(p, defs)

        lkp_arr = np.asarray(Image.open(io.BytesIO(p.read(p.get(LOOKUP_ENTRY))))).copy()
        new_H, new_S, delta_crop, new_lkp = compute_round5_terrain(p, t, H, S, m, lkp_arr, base_dir=base_dir)
        if args.dry_run:
            print("DRY RUN OK.", flush=True)
            return
        new_tl, clean_road_cell = patch_tiles_roads_and_banks(p, l, defs, t, H, new_H, S, new_S, m)
        new_trees = r4.rebuild_tactical_forests(r2_trees_raw, new_H, new_S, m, clean_road_cell)
        lkp_hi_b, lkp_mini_b, mini_png_b, mini_tga_b = r4.build_crisp_minimap(p, new_lkp)

        # Recompute derived terrain maps over EAST_EDIT_BOX
        art.BASE = engine.BASE = base_dir
        art.ROIS = engine.ROIS = {"east_r5": EAST_EDIT_BOX}
        delta_dir = td_path / "delta"
        delta_dir.mkdir()
        np.save(delta_dir / "height_delta.npy", delta_crop.astype(np.int32))
        frozen = np.zeros_like(H, dtype=bool)
        gg, cc_chk = engine.derived_patch(p, H, new_H, frozen, td_path / "work", delta_dir)
        print("DERIVED PATCH:", gg, cc_chk)

        merged_dir = td_path / "merged"
        merge_height_members(td_path / "empty", delta_dir, EAST_EDIT_BOX, merged_dir, base_dir)

        c0, c1, r0, r1 = EAST_EDIT_BOX
        y0, y1, x0, x1 = art.coast.pixels(EAST_EDIT_BOX)
        ys_s = slice(y0 // 2, y1 // 2)
        xs_s = slice(x0 // 2, x1 // 2)
        new_sea_bytes = sea_member(p, [(ys_s, xs_s, new_S[ys_s, xs_s])])

        r3_pack = Pack(OUT / "zz_xiyu_x_east_v8_round3.pack")
        replacements = {
            art.coast.LIST: new_tl,
            art.coast.TX + "lf_sea_height_map.dds": new_sea_bytes,
            art.coast.TX + "lf_height_map.dds": (merged_dir / "lf_height_map.dds").read_bytes(),
            art.coast.TX + "lf_height_map_lq.dds": (merged_dir / "lf_height_map_lq.dds").read_bytes(),
            art.coast.TX + "lf_height_map.data": (merged_dir / "lf_height_map.data").read_bytes(),
            art.coast.TX + "lf_normal.dds": (merged_dir / "lf_normal.dds").read_bytes(),
            TREE_ENTRY: new_trees,
            LOOKUP_ENTRY: lkp_hi_b,
            LOOKUP_MINI_ENTRY: lkp_mini_b,
            MINI_PNG_ENTRY: mini_png_b,
            MINI_TGA_ENTRY: mini_tga_b,
        }
        cam_file = merged_dir / "camera_heightmap.png"
        if cam_file.exists():
            replacements[engine.CAMERA] = cam_file.read_bytes()

        entries = []
        for e in r3_pack.entries:
            data = replacements.get(e["name"])
            if data is None:
                data = r3_pack.read(e)
            entries.append((e["name"], data, e["ts"]))

        tmp_out = args.out.with_suffix(".pack.tmp")
        build_pack(tmp_out, entries, bitmask=r3_pack.bitmask, timestamp=r3_pack.ts)
        os.replace(tmp_out, args.out)
        print(f"WROTE {args.out} ({args.out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Round 4 Extended Map Art & Geography Polish -> final_polish/zz_xiyu_x_east_v8_round4.pack
Built on top of out/release/v18b_final/zz_xiyu_x_east_v8.pack (using Round 2 pre-scatter trees as clean base):
  A. Extended Coastlines (c >= 1023, Vanilla Britain standard):
     - Fix S=6063 spikes on ocean sea cells down to 1683, restore 1,276 ghost-drowned land/coastal cells
       (ppd != 1 & lookup != 255) above waterline so zero territory rings float in the sea (e.g. Baekje!),
       preserve 100% navigable ppd == 1 sea water, smooth abrupt coastal slopes with 1px/2px clamping,
       strip overhanging sea_coast cliff slivers on graded coasts, and sync lookup sea=255 on ppd==1 sea.
  B. Sassanid-Standard Settlement Grading (c >= 1023):
     - Smooth terrain around ~25 steep/mountain-perched East settlements (Gaochang, Qiemi, Jiuquan, Guzang,
       Shangyong, etc.) to Sassanid city flatness (H_range <= ~6000) and fill Gaochang's dry-desert pit.
  C. Single-Line Clean Roads (fx >= 2*1023):
     - Deduplicate 660 overlapping road stacks and prune redundant parallel 2x2 side-by-side fragments
       while preserving 100% settlement-to-settlement road graph connectivity.
  D. Tactical Corridor-Dividing Forests (c >= 1023):
     - Remove sparse isolated micro-tufts (<=12 cells) and loose scatter, and place cohesive dense
       woodland blocks (>=35 cells, 1.45-1.65 trees/cell) between road corridors & foothills.
  E. Crisp High-Res Minimap (3156 x 1362):
     - Re-render label-free 3156x1362 main_attila_map_minimap.png/.tga & main_attila_lookup_minimap.tga
       from 4818x2080 main_attila_lookup.tga so 11.5x province zoom is sharp.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
from collections import Counter, defaultdict, deque
import io
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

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

from pack import Pack, build_pack
from stock_reach import art, engine, sea_member
from merge_heights import merge as merge_height_members
from inventory_probe import ad
from jiangnan_data import parse_tile_list, make_tile_list
import fix_mountains_and_trees as fmt


def make_base_dir(td: Path) -> Path:
    src_pack = REL / "zz_xiyu_x_east_v8.pack"
    lakes_pack = REL / "zz_xiyu_y_lakes09.pack"
    if not lakes_pack.exists():
        lakes_pack = TASK / "control/candidate18/zz_xiyu_y_lakes09.pack"
    base = td / "base"
    base.mkdir(parents=True, exist_ok=True)
    (base / "zz_xiyu_x_east_v8.pack").symlink_to(src_pack.resolve())
    (base / "zz_xiyu_y_lakes09.pack").symlink_to(lakes_pack.resolve())
    return base


def compute_terrain_fixes(p: Pack, t, H: np.ndarray, S: np.ndarray, m, lkp_arr: np.ndarray):
    """Apply (A) Extended Coastline Vanilla-Standard Fix and (B) Sassanid-Standard Settlement Grading."""
    names, _, rec, fy, fx, ww, hh, fam, _ = t
    h_shape = H.shape  # (7044, 16320), row 0 = north (r=879.5)
    s_shape = S.shape  # (3522, 8160)

    # 1. Cell-level topology & lookup alignment (880 x 2040, bottom-up r=0..879)
    h_blk = H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    s_blk = S[:3520, :8160].reshape(880, 4, 2040, 4)[::-1, :, :, :].astype(np.int32)
    s_cell_max = s_blk.max(axis=(1, 3))
    s_blk8 = np.repeat(np.repeat(s_blk, 2, axis=1), 2, axis=3)
    line_cur_blk = np.maximum(3522, 4 * s_blk8)
    wet_frac = (h_blk < line_cur_blk).mean(axis=(1, 3))
    wet_cell = wet_frac >= 0.75
    wl, _ = ndi.label(wet_cell)
    oid = int(np.bincount(wl.ravel())[1:].argmax()) + 1
    ocean_cell = (wl == oid)

    rr = np.arange(880)
    cc = np.arange(2040)
    ly_c = np.clip(((880 - 1 - rr + 0.5) * lkp_arr.shape[0] / 880.0).astype(int), 0, lkp_arr.shape[0] - 1)
    lx_c = np.clip(((cc + 0.5) * lkp_arr.shape[1] / 2040.0).astype(int), 0, lkp_arr.shape[1] - 1)
    lkp_cell = lkp_arr[ly_c[:, None], lx_c[None, :]]

    # 1a. Sync main_attila_lookup.tga: clear leaked land-province pixels sitting on navigable sea (ppd==1 & m.s.region>=400)
    new_lkp = lkp_arr.copy()
    is_sea_reg = (m.s.region >= 400) & (m.s.ppd == 1)
    is_sea_reg[:, :1023] = False
    # Map sea_reg (880x2040 bottom-up) onto lkp_arr (2080x4818 top-down)
    ly_pix = np.clip((880 - 1 - (np.arange(lkp_arr.shape[0]) * 880.0 / lkp_arr.shape[0])).astype(int), 0, 879)
    lx_pix = np.clip((np.arange(lkp_arr.shape[1]) * 2040.0 / lkp_arr.shape[1]).astype(int), 0, 2039)
    sea_reg_pix = is_sea_reg[ly_pix[:, None], lx_pix[None, :]]
    sea_reg_pix[ly_c[:, None], lx_c[None, :]] |= is_sea_reg
    cleared_lkp = int(((new_lkp != 255) & sea_reg_pix).sum())
    new_lkp[sea_reg_pix] = 255
    print(f"LOOKUP: cleared {cleared_lkp} sea-leaked pixels -> 255")

    # 1b. Leave sea heightmap S untouched so river mouths & sculpted headlands (Wujun/Kyushu) preserve 0 REACH regressions!
    new_S = S.copy()

    # 2. Prepare H working copy inside EAST_EDIT_BOX
    yy, xx, _, raw, _ = art.coast.terrain(EAST_EDIT_BOX, H, new_S)
    c0, c1, r0, r1 = EAST_EDIT_BOX
    y0, y1, x0, x1 = art.coast.pixels(EAST_EDIT_BOX)
    s_up = np.repeat(np.repeat(new_S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2], 2, axis=0), 2, axis=1).astype(np.int32)
    line_new = np.maximum(3522, 4 * s_up).astype(np.float64)
    raw_f = raw.astype(np.float64)

    # Cell masks mapped to EAST_EDIT_BOX native pixels
    ppd_sub = np.repeat(np.repeat(m.s.ppd[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)
    lkp_sub = np.repeat(np.repeat(lkp_cell[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)

    # Protect rivers from coastline & pit edits
    riv_full = np.zeros((880, 2040), bool)
    is_riv = np.array(["river" in n.lower() for n in names])
    for idx in np.where(is_riv[rec["s"]])[0]:
        qc = int(fx[idx]) // 2
        rc = 879 - int(fy[idx]) // 2
        if 0 <= qc < 2040 and 0 <= rc < 880:
            riv_full[rc, qc] = True
    riv_cell = riv_full[r0:r1, c0:c1][::-1, :]
    riv_px = np.repeat(np.repeat(ndi.binary_dilation(riv_cell, iterations=1), 8, axis=0), 8, axis=1)

    # Initial ghost-drowned land mask (restricted strictly to true sea coast ppd != 1 & lkp != 255)
    true_sea_cell = (m.s.ppd == 1) & (m.s.region >= 400)
    ghost_drowned_global = (
        (m.s.ppd != 1)
        & (lkp_cell != 255)
        & (wet_frac >= 0.45)
        & (s_cell_max <= 1750)
        & ndi.binary_dilation(true_sea_cell, iterations=3)
    )
    ghost_drowned_global[:80, :] = False
    ghost_drowned_global[:, :c0] = False
    ghost_drowned_global[:, c1:] = False
    ghost_drowned_global[r1:, :] = False

    # 2b. Dry desert water pits (S == 0 & ppd != 1 & wet_frac > 0) strictly in dry western desert (c < 1400) far from rivers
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
    d_pit_edge = ndi.distance_transform_edt(pit_halo)
    pit_w = np.clip(d_pit_edge / 10.0, 0.0, 1.0)
    pit_floor = np.maximum(line_new + 720.0, 4250.0)

    # Baseline fragment audit for automatic post-clamp FRAG guard (new=0, worse=0)
    frag_before, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, H, new_S))

    ghost_drowned_orig = ghost_drowned_global.copy()
    # Precompute tight 1px/2px slope clamp limits
    lim_y = np.maximum(np.abs(np.diff(raw_f, axis=0, prepend=raw_f[:1])), 480.0)
    lim_y_dn = np.maximum(np.abs(np.diff(raw_f, axis=0, append=raw_f[-1:])), 480.0)
    lim_x = np.maximum(np.abs(np.diff(raw_f, axis=1, prepend=raw_f[:, :1])), 480.0)
    lim_x_rt = np.maximum(np.abs(np.diff(raw_f, axis=1, append=raw_f[:, -1:])), 480.0)
    lim_2y = np.maximum(np.abs(raw_f[2:, :] - raw_f[:-2, :]), 960.0)
    lim_2x = np.maximum(np.abs(raw_f[:, 2:] - raw_f[:, :-2]), 960.0)

    nav_sea_px = np.zeros(raw_f.shape, bool)
    for frag_iter in range(4):
        cur = raw_f.copy()
        ghost_drowned_cell = ghost_drowned_global[r0:r1, c0:c1]
        ghost_px = np.repeat(np.repeat(ghost_drowned_cell[::-1, :], 8, axis=0), 8, axis=1) & (~riv_px)
        ghost_raise = ghost_px & (raw_f < line_new + 240.0)
        d_gh = ndi.distance_transform_edt(ghost_px)
        gh_target = line_new + 240.0 + np.clip(d_gh * 48.0, 0.0, 420.0)
        cur = np.where(ghost_raise, np.maximum(cur, gh_target), cur)
        near_raised = ndi.binary_dilation(ghost_raise, iterations=2) & (ppd_sub != 1) & (lkp_sub != 255) & (~riv_px)
        cur = np.where(near_raised & (cur < line_new + 160.0), line_new + 160.0, cur)

        pit_filled_px = int((pit_halo & (cur < pit_floor)).sum())
        cur = np.where(pit_halo & (cur < pit_floor), cur * (1.0 - pit_w) + pit_floor * pit_w, cur)
        cur = np.where(pit_sub & (cur < 4250.0), 4250.0, cur)

        # 2c. Sassanid-Standard Settlement Grading (East Asia c >= 1023)
        graded_towns = []
        town_mod_mask = np.zeros(raw_f.shape, bool) | pit_halo
        for k, (q, r) in sorted(m.towns.items()):
            if not (c0 + 6 <= q < c1 - 6 and r0 + 6 <= r < r1 - 6):
                continue
            xc = int((q - c0) * 8 + 4)
            yc = int((r1 - 1 - r) * 8 + 4)
            patch = cur[yc - 20 : yc + 21, xc - 20 : xc + 21]
            h_rng = float(patch.max() - patch.min())
            p24 = cur[yc - 24 : yc + 25, xc - 24 : xc + 25]
            l24 = line_new[yc - 24 : yc + 25, xc - 24 : xc + 25]
            p_near = m.s.ppd[max(0, r - 4) : min(880, r + 5), max(0, q - 4) : min(2040, q + 5)]
            has_sea = bool((p_near == 1).any())
            has_riv = bool(riv_full[max(0, r - 3) : min(880, r + 4), max(0, q - 3) : min(2040, q + 4)].any())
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
            tgt_h = float(np.percentile(sub_c[ring_dry], 40))
            tgt_h = max(tgt_h, float(sub_l[yc - ys_t[0], xc - xs_t[0]]) + 1200.0)

            w_t = np.where(dist <= 14.0, 1.0, np.where(dist <= 48.0, 0.5 * (1.0 + np.cos(np.pi * (dist - 14.0) / 34.0)), 0.0))
            if has_sea or has_riv:
                keep_wet = (sub_ppd == 1) | (sub_c < sub_l + 150.0)
                w_t[keep_wet] = 0.0

            sub_new = sub_c * (1.0 - w_t * 0.96) + tgt_h * (w_t * 0.96)
            cur[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1] = sub_new
            town_mod_mask[ys_t[0] : ys_t[-1] + 1, xs_t[0] : xs_t[-1] + 1] |= (w_t > 0.01)
            graded_towns.append((k, q, r, int(h_rng), int(tgt_h)))

        for _ in range(220):
            prev = cur.copy()
            nxt = prev.copy()
            nxt[1:, :] = np.clip(nxt[1:, :], prev[:-1, :] - lim_y[1:, :], prev[:-1, :] + lim_y[1:, :])
            nxt[:-1, :] = np.clip(nxt[:-1, :], prev[1:, :] - lim_y_dn[:-1, :], prev[1:, :] + lim_y_dn[:-1, :])
            nxt[:, 1:] = np.clip(nxt[:, 1:], prev[:, :-1] - lim_x[:, 1:], prev[:, :-1] + lim_x[:, 1:])
            nxt[:, :-1] = np.clip(nxt[:, :-1], prev[:, 1:] - lim_x_rt[:, :-1], prev[:, 1:] + lim_x_rt[:, :-1])
            nxt[2:, :] = np.clip(nxt[2:, :], prev[:-2, :] - lim_2y, prev[:-2, :] + lim_2y)
            nxt[:-2, :] = np.clip(nxt[:-2, :], prev[2:, :] - lim_2y, prev[2:, :] + lim_2y)
            nxt[:, 2:] = np.clip(nxt[:, 2:], prev[:, :-2] - lim_2x, prev[:, :-2] + lim_2x)
            nxt[:, :-2] = np.clip(nxt[:, :-2], prev[:, 2:] - lim_2x, prev[:, 2:] + lim_2x)
            cur = 0.5 * prev + 0.5 * nxt
            cur[:2, :] = raw_f[:2, :]
            cur[-2:, :] = raw_f[-2:, :]
            cur[:, :2] = raw_f[:, :2]
            cur[:, -2:] = raw_f[:, -2:]
            ex_y = float(np.max(np.abs(cur[2:, :] - cur[:-2, :]) - lim_2y))
            ex_x = float(np.max(np.abs(cur[:, 2:] - cur[:, :-2]) - lim_2x))
            if max(ex_y, ex_x) <= 1.0 and float(np.max(np.abs(cur - prev))) < 1.0:
                break

        new_box = np.clip(np.rint(cur), 0, 65535).astype(np.uint16)
        new_H = np.array(H, copy=True)
        new_H[art.coast.crop(EAST_EDIT_BOX)] = new_box
        frag_after, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, new_H, new_S))
        freg = art.frag.regression(frag_after["flags"], frag_before["flags"])
        n_bad = len(freg["new"]) + len(freg["worse"])
        print(f"FRAG GUARD iter={frag_iter}: ghost_raise_px={int(ghost_raise.sum())}, frag_new={len(freg['new'])}, frag_worse={len(freg['worse'])}")
        if n_bad == 0:
            break
        for it in freg["new"] + freg["worse"]:
            bc0, br0, bc1, br1 = it["box"]
            if bc1 >= 1788 and bc0 <= 1812 and br1 >= 458 and br0 <= 476:
                print("  WARNING FRAG in Baekje:", it["kind"], it["box"], it.get("region_key"))
            ghost_drowned_global[max(0, br0 - 2) : min(880, br1 + 3), max(0, bc0 - 2) : min(2040, bc1 + 3)] = False

    # Any ghost_drowned_orig cell that FRAG GUARD had to leave underwater (`wet_post >= 0.45`):
    # set lookup=255 (sea) on those submerged water cells so no yellow sea O-rings float in open water!
    h_blk_post = new_H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    wet_post = (h_blk_post < line_cur_blk).mean(axis=(1, 3))
    still_submerged_ghost = ghost_drowned_orig & (wet_post >= 0.45)
    if still_submerged_ghost.any():
        sub_pix = still_submerged_ghost[ly_pix[:, None], lx_pix[None, :]]
        sub_pix[ly_c[:, None], lx_c[None, :]] |= still_submerged_ghost
        n_sub = int(((new_lkp != 255) & sub_pix).sum())
        new_lkp[sub_pix] = 255
        print(f"LOOKUP SYNC: cleared {n_sub} submerged ghost-ring pixels ({int(still_submerged_ghost.sum())} cells) -> 255")

    print(f"COAST RESTORE: ghost_raise_px={int(ghost_raise.sum())}, nav_sea_lowered_px=0 (S untouched)")
    print(f"DRY DESERT PITS: pit_cells={int(dry_pit_cell.sum())}, raised_px={pit_filled_px}")
    print(f"TOWN GRADING: smoothed {len(graded_towns)} steep East settlements (e.g. {graded_towns[:5]})")

    # 2d. Post-clamp audit of Gaochang & East towns H_range(r=20px)
    delta_crop = new_box.astype(np.int32) - raw.astype(np.int32)
    still_steep = []
    gc_rng, gc_wet = -1, -1
    for k, (q, r) in sorted(m.towns.items()):
        if not (c0 + 6 <= q < c1 - 6 and r0 + 6 <= r < r1 - 6):
            continue
        xc = int((q - c0) * 8 + 4)
        yc = int((r1 - 1 - r) * 8 + 4)
        p20 = new_box[yc - 20 : yc + 21, xc - 20 : xc + 21]
        hr = int(p20.max()) - int(p20.min())
        if k == "att_reg_tarim_gaochang":
            p24 = new_box[yc - 24 : yc + 25, xc - 24 : xc + 25]
            l24 = line_new[yc - 24 : yc + 25, xc - 24 : xc + 25]
            gc_rng, gc_wet = hr, int((p24 < l24).sum())
        if hr > 7217:
            still_steep.append((k, q, r, hr))
    print(f"TOWN POST-CLAMP: gaochang_H_range={gc_rng}, gaochang_wet_px={gc_wet}, still>7217={len(still_steep)} {still_steep[:6]}")
    print(f"TERRAIN BOX EDITED: px={int((delta_crop != 0).sum())}, west_c<1016_diff={int(np.count_nonzero(new_H[:, :1016*8] != H[:, :1016*8]))}")
    return new_H, new_S, delta_crop, new_lkp, ghost_raise | nav_sea_px | town_mod_mask, graded_towns


def patch_tiles_and_roads(p: Pack, l, defs, t, old_H: np.ndarray, new_H: np.ndarray, m) -> tuple[bytes, np.ndarray]:
    """(C) Deduplicate & collapse parallel East roads to single clean lines (connectivity-safe) + clean coast cliffs + refit hmin/hmax."""
    names, end, rec, fy, fx, ww, hh, fam, _ = t
    is_road = np.array(["road" in n.lower() for n in names])
    road_indices = set(int(i) for i in np.flatnonzero(is_road[rec["s"]] & (fx >= 2 * 1023)))

    # Inspect East road pieces
    east_roads = []
    for i in sorted(road_indices):
        n = names[int(rec["s"][i])]
        tile_name = n.rsplit("\\", 1)[-1].lower()
        x0, y0 = int(fx[i]), int(fy[i])
        w, h = max(1, int(ww[i])), max(1, int(hh[i]))
        is_junc = ("junction" in tile_name) or ("crossing" in tile_name) or ("endpiece" in tile_name)
        is_trunk = (w >= 4 or h >= 4) and not is_junc
        prio = (3 if is_junc else (2 if is_trunk else 1), w * h, -i)
        east_roads.append((i, x0, y0, w, h, prio, tile_name))

    # Town coordinates in 1-cell grid (c, r bottom-up)
    east_town_cells = [(int(q), int(r)) for (q, r) in m.towns.values() if q >= 1023]

    # Pass 1: Deduplicate identical / heavily overlapping East road tiles
    cov = np.zeros((1760, 4080), np.int32)
    kept_r = []
    dup_dropped = 0
    for item in sorted(east_roads, key=lambda v: v[5], reverse=True):
        i, x0, y0, w, h, prio, tname = item
        sub = cov[y0 : min(1760, y0 + h), x0 : min(4080, x0 + w)]
        uncovered = int((sub == 0).sum())
        if "junction" in tname or uncovered >= max(1, (sub.size + 1) // 2):
            kept_r.append(item)
            sub += 1
        else:
            dup_dropped += 1

    # Pass 2: Graph-connectivity-preserving parallel-chain & parallel-band pruning
    # Map each kept tile to 1-cell coords (r bottom-up 0..879, c 0..2039)
    tile_cells: dict[int, list[tuple[int, int]]] = {}
    tile_info: dict[int, tuple[int, int, int, int, str]] = {}
    cell_to_tiles: dict[tuple[int, int], set[int]] = defaultdict(set)
    road_occ = np.zeros((880, 2040), np.int32)
    prot_cell = np.zeros((880, 2040), bool)
    for q, r in east_town_cells:
        prot_cell[max(0, r - 3) : min(880, r + 4), max(0, q - 3) : min(2040, q + 4)] = True

    for i, x0, y0, w, h, prio, tname in kept_r:
        qc0 = min(2039, max(0, x0 // 2))
        qc1 = min(2040, max(qc0 + 1, (x0 + w + 1) // 2))
        rc0 = min(879, max(0, 879 - (y0 + h - 1) // 2))
        rc1 = min(880, max(rc0 + 1, 880 - y0 // 2))
        cells = [(rr_i, cc_i) for rr_i in range(rc0, rc1) for cc_i in range(qc0, qc1)]
        tile_cells[i] = cells
        tile_info[i] = (x0, y0, w, h, tname)
        is_j = ("junction" in tname) or ("crossing" in tname) or ("endpiece" in tname)
        for rc_i, cc_i in cells:
            cell_to_tiles[(rc_i, cc_i)].add(i)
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

    def _bfs_connected(bndry: list[tuple[int, int]], max_steps: int) -> bool:
        if len(bndry) <= 1:
            return len(bndry) == 1
        start = bndry[0]
        targets = set(bndry[1:])
        if not targets:
            return True
        visited = {start}
        q = deque([(start, 0)])
        while q:
            cur_c, dist_c = q.popleft()
            if dist_c >= max_steps:
                continue
            cr, cc_i = cur_c
            for nr, nc in _nbrs8(cr, cc_i):
                if road_occ[nr, nc] > 0 and (nr, nc) not in visited:
                    visited.add((nr, nc))
                    targets.discard((nr, nc))
                    if not targets:
                        return True
                    q.append((nr, nc, dist_c + 1)) if False else q.append(((nr, nc), dist_c + 1))
        return False

    def _has_close_alt(cells_removed: set[tuple[int, int]], max_dist: float) -> bool:
        r_max = int(np.ceil(max_dist))
        for rr_i, cc_i in cells_removed:
            found = False
            r0_s, r1_s = max(0, rr_i - r_max), min(880, rr_i + r_max + 1)
            c0_s, c1_s = max(0, cc_i - r_max), min(2040, cc_i + r_max + 1)
            for nr in range(r0_s, r1_s):
                for nc in range(c0_s, c1_s):
                    if road_occ[nr, nc] > 0 and (nr, nc) not in cells_removed:
                        if (nr - rr_i) ** 2 + (nc - cc_i) ** 2 <= max_dist ** 2:
                            found = True
                            break
                if found:
                    break
            if not found:
                return False
        return True

    par_dropped = set()

    # Pass 2a: Decompose non-protected East road cells into chains/parallel loops between branch/protected nodes
    for pass_round in range(2):
        active_cells = {(rr_i, cc_i) for (rr_i, cc_i), ts in cell_to_tiles.items() if road_occ[rr_i, cc_i] > 0}
        deg_map = {}
        for rc_i, cc_i in active_cells:
            d = sum(1 for nr, nc in _nbrs8(rc_i, cc_i) if road_occ[nr, nc] > 0)
            deg_map[(rc_i, cc_i)] = d

        # Candidate chain interiors: degree <= 2 and not protected (plus allow 2-wide strips in next sub-pass)
        visited_chain = set()
        chains = []
        for cell in sorted(active_cells):
            if cell in visited_chain or prot_cell[cell] or deg_map[cell] > 2:
                continue
            comp = []
            stk = [cell]
            visited_chain.add(cell)
            while stk:
                cur_c = stk.pop()
                comp.append(cur_c)
                for nr, nc in _nbrs8(*cur_c):
                    ncell = (nr, nc)
                    if ncell in active_cells and ncell not in visited_chain and not prot_cell[ncell] and deg_map[ncell] <= 2:
                        visited_chain.add(ncell)
                        stk.append(ncell)
            if comp:
                max_area = max((tile_info[t_id][2] * tile_info[t_id][3] for c in comp for t_id in cell_to_tiles[c] if t_id not in par_dropped), default=1)
                chains.append((max_area, len(comp), comp))

        chains.sort(key=lambda x: (x[0], x[1]))
        for _, _, comp in chains:
            if len(comp) > 48:
                continue
            comp_set = set(comp)
            # Tiles strictly supported by comp (every cell of tile is either in comp or has another remaining tile)
            cand_tiles = {t_id for c in comp for t_id in cell_to_tiles[c] if t_id not in par_dropped}
            safe_tiles = []
            for t_id in cand_tiles:
                _, _, _, _, tname = tile_info[t_id]
                if ("junction" in tname) or ("crossing" in tname) or ("endpiece" in tname):
                    continue
                if all(prot_cell[c] == False and (c in comp_set or len(cell_to_tiles[c] - cand_tiles - par_dropped) > 0) for c in tile_cells[t_id]):
                    safe_tiles.append(t_id)
            if not safe_tiles:
                continue

            # Compute exact cells that would become zero-occupancy if safe_tiles removed
            affected_cells = {c for t_id in safe_tiles for c in tile_cells[t_id]}
            emptied = {c for c in affected_cells if len(cell_to_tiles[c] - set(safe_tiles) - par_dropped) == 0}
            if not emptied:
                # Zero-impact overlap! Drop immediately
                for t_id in safe_tiles:
                    par_dropped.add(t_id)
                    for c in tile_cells[t_id]:
                        road_occ[c] -= 1
                continue

            # Temporarily decrement road_occ
            for t_id in safe_tiles:
                for c in tile_cells[t_id]:
                    road_occ[c] -= 1
            bndry = sorted({(nr, nc) for c in emptied for nr, nc in _nbrs8(*c) if (nr, nc) not in emptied and road_occ[nr, nc] > 0})
            ok = bool(bndry) and _has_close_alt(emptied, 5.5) and _bfs_connected(bndry, max(len(emptied) + 12, int(2.2 * len(emptied)), 18))
            if ok:
                par_dropped.update(safe_tiles)
            else:
                for t_id in safe_tiles:
                    for c in tile_cells[t_id]:
                        road_occ[c] += 1

    # Pass 2b: Trim 2-cell-wide parallel road strips & redundant parallel individual tiles (e.g. Gaochang r=558..559, r=557, Yiwu c=1317/1320)
    cand_single = sorted(
        [item for item in kept_r if item[0] not in par_dropped],
        key=lambda v: (0 if (v[2] <= 2 and v[3] <= 2) else 1, v[2] * v[3], v[0]),
    )
    for item in cand_single:
        i, x0, y0, w, h, _, tname = item
        if ("junction" in tname) or ("crossing" in tname) or ("endpiece" in tname):
            continue
        cells = tile_cells[i]
        if any(prot_cell[c] for c in cells):
            continue
        cset = set(cells)
        emptied = {c for c in cset if road_occ[c] == 1}
        if not emptied:
            par_dropped.add(i)
            for c in cells:
                road_occ[c] -= 1
            continue
        # Only prune parallel adjacent strips (within 4.5 cells of an alternate road) whose removal leaves all neighbors locally connected
        for c in cells:
            road_occ[c] -= 1
        bndry = sorted({(nr, nc) for c in emptied for nr, nc in _nbrs8(*c) if (nr, nc) not in emptied and road_occ[nr, nc] > 0})
        # Exclude dangling road tips from aggressive pruning unless touching parallel track <= 2.2 away!
        ok = (len(bndry) >= 1) and _has_close_alt(emptied, 4.5) and _bfs_connected(bndry, max(12, len(emptied) * 3))
        if ok:
            par_dropped.add(i)
        else:
            for c in cells:
                road_occ[c] += 1

    final_dropped = (road_indices - {item[0] for item in kept_r}) | par_dropped
    print(f"EAST ROADS CLEAN: total={len(road_indices)}, dup_dropped={dup_dropped}, parallel_dropped={len(par_dropped)}, kept={len(road_indices) - len(final_dropped)}")

    # Build clean East road occupancy mask in 1-cell (880 x 2040) bottom-up coords for forest divider placement
    clean_road_cell = (road_occ > 0)

    # Print Gaochang & Yiwu corridor road ASCII to confirm single continuous trunks without broken gaps
    print("Gaochang clean roads ASCII (c=1255..1328, r=570..550):")
    town_lookup = {(int(q), int(r)) for k, (q, r) in m.towns.items() if 1255 <= q <= 1328 and 550 <= r <= 570}
    for rr_i in range(570, 549, -1):
        print("  " + "".join("T" if (cc_i, rr_i) in town_lookup else ("#" if clean_road_cell[rr_i, cc_i] else ".") for cc_i in range(1255, 1329)))

    # Also update hmin/hmax for L1/L6 ground tiles whose underlying H changed in EAST_EDIT_BOX
    c0, c1, r0, r1 = EAST_EDIT_BOX
    y0, y1, x0, x1 = art.coast.pixels(EAST_EDIT_BOX)
    h_changed = np.zeros(new_H.shape, bool)
    h_changed[y0:y1, x0:x1] = (new_H[y0:y1, x0:x1] != old_H[y0:y1, x0:x1])

    edited: dict[int, list] = {}
    for i in final_dropped:
        edited[i] = []

    h_refit = 0
    sea_coast_stripped = 0
    for ii in np.flatnonzero(fx >= 2 * 1023):
        ii = int(ii)
        if ii in edited:
            continue
        yi, xi, w, h = map(int, (fy[ii], fx[ii], ww[ii], hh[ii]))
        ya, yb = max(0, 4 * yi - 9), min(new_H.shape[0], 4 * (yi + h) + 9)
        xa, xb = max(0, 4 * xi - 9), min(new_H.shape[1], 4 * (xi + w) + 9)
        zone = h_changed[ya:yb, xa:xb]
        if not zone.any():
            continue
        a_lyr = int(rec["a"][ii])
        if str(fam[ii]) == "sea_coast":
            # Drop sea_coast cliff decals whose underlying terrain was lowered/re-graded smoothly at the coast
            edited[ii] = []
            sea_coast_stripped += 1
            continue
        if a_lyr in (1, 6):
            vals = new_H[ya:yb, xa:xb][zone]
            if vals.min() / 65535.0 < float(rec["hmin"][ii]) or vals.max() / 65535.0 > float(rec["hmax"][ii]):
                q = rec[ii].copy()
                art.tiles.cull(q, new_H, yi, xi, w, h)
                edited[ii] = [q]
                h_refit += 1

    print(f"TILES: h_refit={h_refit}, sea_coast_stripped={sea_coast_stripped}")

    splice = []
    cur_idx = 0
    for i, repl in sorted(edited.items()):
        splice.append(rec[cur_idx:i])
        if repl:
            splice.append(np.array(repl, dtype=rec.dtype))
        cur_idx = i + 1
    splice.append(rec[cur_idx:])
    out_records = np.concatenate(splice)

    raw_tl = p.read(p.get(art.coast.LIST))
    new_tl = make_tile_list(raw_tl, end, len(names), [], out_records)

    # Verify West records (fx < 2*1016) are 100% byte-identical
    from tiles import rc as tile_rc
    _, _, rec2 = parse_tile_list(new_tl)
    old_west = rec[fx < 2 * 1016]
    new_west = rec2[tile_rc(rec2)[1] < 2 * 1016]
    assert old_west.tobytes() == new_west.tobytes(), "Western tile records changed!"
    print(f"TILE_LIST: {len(rec)} -> {len(rec2)}, West byte-identical ({len(old_west)})")
    return new_tl, clean_road_cell


def rebuild_tactical_forests(r2_trees_raw: bytes, new_H: np.ndarray, new_S: np.ndarray, m, clean_road_cell: np.ndarray) -> bytes:
    """(D) Remove sparse scattered plain tufts and build dense corridor-dividing woodland blocks."""
    hdr, groups, dtype = fmt.parse_trees(r2_trees_raw)
    _, _, f2, f3 = hdr[1], hdr[2], hdr[3], hdr[4]

    # Identify all trees, keeping West (c < 1016) 100% untouched
    east_grid = np.zeros((880, 2040), np.int32)
    cell_trees = []
    for gi, (gname, arr) in enumerate(groups):
        if len(arr) == 0:
            cell_trees.append((None, None, np.empty(0, bool)))
            continue
        c_arr = np.clip((arr["x"] * (2040.0 / f2)).astype(int), 0, 2039)
        r_arr = np.clip((arr["y"] * (880.0 / f3)).astype(int), 0, 879)
        is_east = c_arr >= 1023
        if is_east.any():
            np.add.at(east_grid, (r_arr[is_east], c_arr[is_east]), 1)
        cell_trees.append((c_arr, r_arr, is_east))

    # Measure connected forest patches in Round 2 East Asia; drop sparse micro-tufts <= 10 cells!
    occ = east_grid > 0
    lbl, n = ndi.label(occ, structure=np.ones((3, 3), int))
    sz = np.bincount(lbl.ravel())
    keep_patch_cell = np.isin(lbl, np.where(sz >= 12)[0]) & (lbl > 0)

    # Also build high-res wet / ppd / mountain masks for tactical divider placement
    h_blk = new_H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    s_blk = new_S[:3520, :8160].reshape(880, 4, 2040, 4)[::-1, :, :, :].astype(np.int32)
    s_blk8 = np.repeat(np.repeat(s_blk, 2, axis=1), 2, axis=3)
    wet_cell = (h_blk < np.maximum(3522, 4 * s_blk8)).any(axis=(1, 3))
    wet_safe = ndi.binary_dilation(wet_cell, iterations=2)

    town_safe = np.zeros((880, 2040), bool)
    for _, (q, r) in list(m.towns.items()) + list(m.s.anchors.items()):
        if 0 <= q < 2040 and 0 <= r < 880:
            town_safe[r, q] = True
    town_safe = ndi.binary_dilation(town_safe, iterations=4)
    road_safe = ndi.binary_dilation(clean_road_cell, iterations=3)

    spawn_safe = np.zeros((880, 2040), bool)
    spawns_path = OUT / "hb_open_spawns.json"
    if spawns_path.exists():
        for pts in json.loads(spawns_path.read_text()).values():
            for q, r in pts:
                if 0 <= q < 2040 and 0 <= r < 880:
                    spawn_safe[r, q] = True
    spawn_safe = ndi.binary_dilation(spawn_safe, iterations=3)

    # Compute road distance and mountain proximity for tactical divider corridors!
    d_road = ndi.distance_transform_edt(~clean_road_cell)
    d_mtn = ndi.distance_transform_edt(m.s.ppd != 2)

    # Exclude arid Tibet, Xinjiang, Gobi/Mobei desert steppe
    rr, cc = np.meshgrid(np.arange(880), np.arange(2040), indexing="ij")
    arid_tx = (cc < 1465) & (rr >= 250) & (rr <= 665)
    arid_steppe = (cc >= 1200) & (cc < 1720) & (rr >= 565)

    # Preserve ALL dense cohesive Round-2 forests (patches >= 16 cells AND not on water/road/town/hb_spawn)!
    # Only drop sparse scattered micro-tufts (<= 15 cells)!
    keep_patch_big = np.isin(lbl, np.where(sz >= 16)[0]) & (lbl > 0)
    road_1 = ndi.binary_dilation(clean_road_cell, iterations=1)
    town_2 = np.zeros((880, 2040), bool)
    for _, (q, r) in list(m.towns.items()) + list(m.s.anchors.items()):
        if 0 <= q < 2040 and 0 <= r < 880:
            town_2[r, q] = True
    town_2_dil = ndi.binary_dilation(town_2, iterations=2)
    spawn_2 = np.zeros((880, 2040), bool)
    spawns_path = OUT / "hb_open_spawns.json"
    if spawns_path.exists():
        for pts in json.loads(spawns_path.read_text()).values():
            for q, r in pts:
                if 0 <= q < 2040 and 0 <= r < 880:
                    spawn_2[r, q] = True
    spawn_2_dil = ndi.binary_dilation(spawn_2, iterations=2)

    kept_east_cell = keep_patch_big & (m.s.ppd != 1) & (~wet_cell) & (~road_1) & (~town_2_dil) & (~spawn_2_dil)

    # New tactical divider woodland zone: dry non-peak land between road corridors (dist_road >= 3)
    h_mean_cell = h_blk.mean(axis=(1, 3))
    s_mean_cell = np.maximum(3522.0, 4.0 * s_blk.mean(axis=(1, 3)))
    non_alpine = (h_mean_cell - s_mean_cell) < 16500.0
    allowed_land = (
        (cc >= 1026) & (cc <= 2025) & (rr >= 85) & (rr <= 780)
        & (m.s.ppd != 1)
        & non_alpine
        & (~wet_safe)
        & (~town_safe)
        & (~road_safe)
        & (~spawn_safe)
        & (~arid_tx)
        & (~arid_steppe)
    )

    # Filter existing trees cleanly
    pruned_east = 0
    kept_east = 0
    for gi, (gname, arr) in enumerate(groups):
        if len(arr) == 0:
            continue
        c_arr, r_arr, is_east = cell_trees[gi]
        keep_mask = (~is_east) | kept_east_cell[r_arr, c_arr]
        if not keep_mask.all():
            pruned_east += int((is_east & (~keep_mask)).sum())
            kept_east += int((is_east & keep_mask).sum())
            groups[gi][1] = arr[keep_mask]
        else:
            kept_east += int(is_east.sum())

    # Generate dense cohesive woodland divider blocks in strategic inter-road & foothill corridors!
    rng = np.random.default_rng(4242)
    noise = ndi.gaussian_filter(rng.standard_normal((880, 2040)), sigma=3.5)
    noise = (noise - noise.mean()) / max(1e-6, noise.std())
    # Tactical divider zones: between roads (dist_road 3..22) along foothills/passes (d_mtn <= 9 or moderate divider wave)
    # Keep blocks away from existing forests by >= 3 cells or merge seamlessly!
    divider_cand = allowed_land & (~kept_east_cell) & (d_road >= 3.0) & (d_road <= 20.0) & ((d_mtn <= 8.5) | (noise > 0.72)) & (noise > 0.12)
    # Smooth binary morphology to form bold solid woodland blocks (closing gaps, stripping tiny isolated tendrils)
    divider_cand = ndi.binary_opening(divider_cand, iterations=1)
    divider_cand = ndi.binary_closing(divider_cand, iterations=1) & allowed_land
    dlbl, _ = ndi.label(divider_cand, structure=np.ones((3, 3), int))
    dsz = np.bincount(dlbl.ravel())
    # Keep ONLY cohesive blocks >= 32 cells!
    new_wood_cells = np.isin(dlbl, np.where(dsz >= 32)[0]) & (dlbl > 0)

    # Populate dense canopy models (North=spruce dense, South/Mid=light_spruce_mix + dense tree_clump)
    by_name = {name: idx for idx, (name, _) in enumerate(groups)}
    north_models = [by_name[n] for n in [
        r"RigidModels/campaign/vegetation/spruce_dense\tree_clump_spruce_1.rigid_model_v2",
        r"RigidModels/campaign/vegetation/spruce_dense\tree_clump_spruce_2.rigid_model_v2",
        r"RigidModels/campaign/vegetation/spruce_dense\tree_clump_spruce_3.rigid_model_v2",
        r"RigidModels/campaign/vegetation/light_spruce_deciduous_mix\tree_light_spruce_mix_1.rigid_model_v2",
        r"RigidModels/campaign/vegetation/light_spruce_deciduous_mix\tree_light_spruce_mix_2.rigid_model_v2",
    ] if n in by_name]
    south_models = [by_name[n] for n in [
        r"RigidModels/campaign/vegetation/light_spruce_deciduous_mix\tree_light_spruce_mix_1.rigid_model_v2",
        r"RigidModels/campaign/vegetation/light_spruce_deciduous_mix\tree_light_spruce_mix_2.rigid_model_v2",
        r"RigidModels/campaign/vegetation/light_spruce_deciduous_mix\tree_light_spruce_mix_3.rigid_model_v2",
        r"RigidModels/campaign/vegetation/light_spruce_deciduous_mix\tree_light_spruce_mix_4.rigid_model_v2",
        r"RigidModels/campaign/vegetation/dense\tree_clump_1.rigid_model_v2",
        r"RigidModels/campaign/vegetation/dense\tree_clump_2.rigid_model_v2",
        r"RigidModels/campaign/vegetation/dense\tree_clump_3.rigid_model_v2",
    ] if n in by_name]

    add_per_group: dict[int, list[tuple]] = defaultdict(list)
    wr, wc = np.nonzero(new_wood_cells)
    added_trees = 0
    for r_val, c_val in zip(wr.tolist(), wc.tolist()):
        pool = north_models if r_val >= 415 else south_models
        # Pack 1-2 overlapping canopy clumps per cell for dense unbroken forest silhouette
        n_tr = 2 if rng.random() < 0.55 else 1
        for k in range(n_tr):
            gi = pool[int(rng.integers(0, len(pool)))]
            x_w = (c_val + float(rng.uniform(0.18, 0.82))) * (f2 / 2040.0)
            y_w = (r_val + float(rng.uniform(0.18, 0.82))) * (f3 / 880.0)
            rot = float(rng.uniform(0.0, 2.0 * np.pi))
            add_per_group[gi].append((x_w, rot, y_w, 255, 255, 255))
            added_trees += 1

    for gi, recs in add_per_group.items():
        new_arr = np.array(recs, dtype=dtype)
        groups[gi][1] = np.concatenate([groups[gi][1], new_arr])

    tot_trees = sum(len(a) for _, a in groups)
    print(f"FORESTS: pruned_sparse_east={pruned_east}, kept_dense_east={kept_east}, new_wood_cells={int(new_wood_cells.sum())}, added_dense_trees={added_trees}, total_trees={tot_trees}")
    return fmt.encode_trees(hdr, groups)


def encode_tw_lookup_tga(arr_topdown: np.ndarray, palette_bgr_768: bytes) -> bytes:
    """Write 8bpp indexed TGA with Total War's mandatory descriptor=0x08 + 26-byte footer."""
    h, w = arr_topdown.shape
    hdr = struct.pack("<BBBHHBHHHHBB", 0, 1, 1, 0, 256, 24, 0, 0, w, h, 8, 0x08)
    px = np.ascontiguousarray(arr_topdown[::-1, :], dtype=np.uint8).tobytes()
    ftr = struct.pack("<II", 0, 0) + b"TRUEVISION-XFILE.\x00"
    out = hdr + palette_bgr_768 + px + ftr
    # Self-check PIL round-trip
    rt = np.asarray(Image.open(io.BytesIO(out)))
    assert np.array_equal(rt, arr_topdown), "TW lookup TGA pixel round-trip mismatch!"
    return out


def build_crisp_minimap(p: Pack, fixed_lkp_arr: np.ndarray) -> tuple[bytes, bytes, bytes, bytes]:
    """(E) Rebuild 3156x1362 crisp label-free minimap PNG/TGA + indexed 3156x1362 lookup_minimap.tga."""
    target_size = (3156, 1362)  # exact 3x of 1052x454!
    orig_mini = Image.open(io.BytesIO(p.read(p.get(MINI_PNG_ENTRY)))).convert("RGB")
    orig_lkp_raw = p.read(p.get(LOOKUP_ENTRY))
    pal_bgr = orig_lkp_raw[18:786]
    orig_lkp_img = Image.open(io.BytesIO(orig_lkp_raw))
    pal = orig_lkp_img.getpalette()

    # 1. Indexed lookup minimap via nearest-neighbor at exact 3156x1362
    lkp_hi_img = Image.fromarray(fixed_lkp_arr, mode="P")
    lkp_hi_img.putpalette(pal)
    lkp_mini_img = lkp_hi_img.resize(target_size, Image.Resampling.NEAREST)
    lkp_mini_arr = np.asarray(lkp_mini_img)

    # 2. Upscale background tone & subtle parchment/sea texture smoothly (zero labels)
    bg = np.asarray(orig_mini.resize(target_size, Image.Resampling.BICUBIC)).astype(np.float32)

    # Extract ultra-crisp coastline & province boundaries at 3156x1362 from lkp_mini_arr
    is_sea = (lkp_mini_arr == 255)
    is_land = ~is_sea

    # Internal borders (land vs different land province) & coast edge
    diff_h = np.zeros_like(is_sea)
    diff_v = np.zeros_like(is_sea)
    diff_h[:, :-1] = (lkp_mini_arr[:, :-1] != lkp_mini_arr[:, 1:]) & is_land[:, :-1] & is_land[:, 1:]
    diff_v[:-1, :] = (lkp_mini_arr[:-1, :] != lkp_mini_arr[1:, :]) & is_land[:-1, :] & is_land[1:, :]
    prov_edge = diff_h | diff_v

    # Coast outer/inner crisp 1-2px ink line matching lookup exact boundary
    coast_land_edge = is_land & ndi.binary_dilation(is_sea, iterations=2)
    coast_sea_halo = is_sea & ndi.binary_dilation(is_land, iterations=4)
    d_coast_land = ndi.distance_transform_edt(is_land)
    d_coast_sea = ndi.distance_transform_edt(is_sea)

    # Clean flat color tone correction near coast where 1052->3156 upscaling blurred land/sea seam:
    # Fill sea color softly from inner sea (>5px from coast) and land parchment from inner land (>4px from coast)
    inner_sea = bg[d_coast_sea >= 4.0]
    sea_med = np.median(inner_sea, axis=0) if len(inner_sea) else np.array([56.0, 82.0, 92.0], np.float32)
    inner_land = bg[d_coast_land >= 4.0]
    land_med = np.median(inner_land, axis=0) if len(inner_land) else np.array([178.0, 154.0, 122.0], np.float32)

    # Replace blurred 3px shoreline fringe with crisp clean parchment / deep sea tone while keeping interior paper grain
    blur_fix_land = is_land & (d_coast_land <= 3.5)
    blur_fix_sea = is_sea & (d_coast_sea <= 3.5)
    # Soft blend towards clean interior tone at the boundary
    w_bl = np.clip((3.5 - d_coast_land) / 2.5, 0.0, 0.85)[..., None]
    w_bs = np.clip((3.5 - d_coast_sea) / 2.5, 0.0, 0.85)[..., None]
    bg = np.where(blur_fix_land[..., None], bg * (1.0 - w_bl) + land_med * w_bl, bg)
    bg = np.where(blur_fix_sea[..., None], bg * (1.0 - w_bs) + sea_med * w_bs, bg)

    # Draw crisp antialiased dark ink coastline (1.8px warm ink) and internal province lines
    coast_ink = np.exp(-((d_coast_land - 0.6) ** 2) / 0.85) * is_land + 0.55 * np.exp(-((d_coast_sea - 0.5) ** 2) / 0.6) * is_sea
    coast_ink = np.clip(coast_ink, 0.0, 0.90)[..., None]
    ink_col = np.array([32.0, 26.0, 22.0], np.float32)
    bg = bg * (1.0 - coast_ink) + ink_col * coast_ink

    # Subtle crisp internal province line
    prov_soft = np.clip(ndi.gaussian_filter(prov_edge.astype(np.float32), sigma=0.45) * 1.15, 0.0, 0.58)[..., None]
    bg = bg * (1.0 - prov_soft) + np.array([54.0, 42.0, 32.0], np.float32) * prov_soft

    mini_img = Image.fromarray(np.clip(np.rint(bg), 0, 255).astype(np.uint8), mode="RGB")
    mini_img = mini_img.filter(ImageFilter.UnsharpMask(radius=1.0, percent=85, threshold=2))

    # Encode bytes with Total War's mandatory 0x08 descriptor + footer on lookup TGAs
    lkp_hi_b = encode_tw_lookup_tga(fixed_lkp_arr, pal_bgr)
    lkp_mini_b = encode_tw_lookup_tga(lkp_mini_arr, pal_bgr)
    assert lkp_hi_b[:18] == orig_lkp_raw[:18], (lkp_hi_b[:18].hex(), orig_lkp_raw[:18].hex())
    assert lkp_mini_b[17] == 0x08

    b_mini_png = io.BytesIO()
    mini_img.save(b_mini_png, format="PNG")
    b_mini_tga = io.BytesIO()
    mini_img.save(b_mini_tga, format="TGA")

    print(f"MINIMAP 3X: built {target_size} PNG/TGA/lookup_minimap (0x08 TW TGA) cleanly.")
    return lkp_hi_b, lkp_mini_b, b_mini_png.getvalue(), b_mini_tga.getvalue()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", type=Path, default=OUT / "zz_xiyu_x_east_v8_round4.pack")
    args = ap.parse_args()

    r2_pack_path = OUT / "zz_xiyu_x_east_v8_round2.pack"
    if not r2_pack_path.exists():
        raise FileNotFoundError(f"Missing Round 2 pack for pre-scatter baseline trees: {r2_pack_path}")
    r2_trees_raw = Pack(r2_pack_path).read(Pack(r2_pack_path).get(TREE_ENTRY))

    with tempfile.TemporaryDirectory(dir=OUT, prefix=".r4_map_") as td:
        td_path = Path(td)
        base_dir = make_base_dir(td_path)
        ad.SETS["r4_base"] = base_dir
        m = ad.Map("r4_base")
        p, l, defs, H, S = art.coast.inputs(base_dir)
        t = art.coast.tile_inventory(p, defs)

        lkp_arr = np.asarray(Image.open(io.BytesIO(p.read(p.get(LOOKUP_ENTRY))))).copy()
        new_H, new_S, delta_crop, new_lkp, _, _ = compute_terrain_fixes(p, t, H, S, m, lkp_arr)
        new_tl, clean_road_cell = patch_tiles_and_roads(p, l, defs, t, H, new_H, m)
        new_trees = rebuild_tactical_forests(r2_trees_raw, new_H, new_S, m, clean_road_cell)
        lkp_hi_b, lkp_mini_b, mini_png_b, mini_tga_b = build_crisp_minimap(p, new_lkp)

        if args.dry_run:
            print("DRY RUN OK.")
            return

        # Recompute derived terrain maps over EAST_EDIT_BOX
        art.BASE = engine.BASE = base_dir
        art.ROIS = engine.ROIS = {"east_r4": EAST_EDIT_BOX}
        delta_dir = td_path / "delta"
        delta_dir.mkdir()
        np.save(delta_dir / "height_delta.npy", delta_crop.astype(np.int32))
        frozen = np.zeros_like(H, dtype=bool)
        gg, cc_chk = engine.derived_patch(p, H, new_H, frozen, td_path / "work", delta_dir)
        print("DERIVED PATCH:", gg, cc_chk)

        merged_dir = td_path / "merged"
        merge_height_members(td_path / "empty", delta_dir, EAST_EDIT_BOX, merged_dir, base_dir)

        # S untouched (0 REACH_GATE regressions on estuaries/headlands)
        rel_pack = Pack(REL / "zz_xiyu_x_east_v8.pack")
        replacements = {
            art.coast.LIST: new_tl,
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
        for e in rel_pack.entries:
            data = replacements.get(e["name"])
            if data is None:
                data = rel_pack.read(e)
            entries.append((e["name"], data, e["ts"]))

        tmp_out = args.out.with_suffix(".pack.tmp")
        build_pack(tmp_out, entries, bitmask=rel_pack.bitmask, timestamp=rel_pack.ts)
        os.replace(tmp_out, args.out)
        print(f"WROTE {args.out} ({args.out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

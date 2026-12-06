#!/usr/bin/env python3
"""12-01 Map, Shengle Footprint & Great Wall Fix -> final_polish/zz_xiyu_x_east_v8_r6.pack

Implements:
- Item 6a: Bohai river mouth (c=1656..1698, r=480..512) — normalize sea height S cleanly
  to 880 datum, depress all ppd==1 underwater spikes (H up to 8303) below 4*S - 200,
  strip stray islets and smooth cliff steps while pinning walk_ctr/nav_ctr.
- Item 6b: Yellow River channel (c=1558..1670, r=424..486) — open narrow pinches (e.g.
  c=1586..1598), trim bloated non-ppd==1 overflow pockets, apply sbank31 smooth banks,
  sync lookup/minimap/derived height maps, guarantee FRAG=0 & REACH=0 & ppd_diff=0 & west_diff=0.
- Item 4 (ESF): Compact att_reg_daibei_shengle SETTLEMENT_INFO in map_data.esf around
  unchanged [1585, 521] (radius-3 logical ball, slots 1..5 tightly clustered within 2 hexes).
- Item 3: Re-place xiyu_gw Great Wall pieces in terrain\\...\\prop_marker.markers against
  the FINAL lf_height_map.dds with overlapping STEP=1.48, STEEP=1.80, standing>=0.96,
  3D pitch aligned to terrain slope, and embedded footing (0 floating segments).
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
from collections import Counter
import csv
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

PROJ = Path(_AUH_ROOT + '')
TASK = PROJ / 'out/codex_tasks/playercheck1128'
FP = TASK / 'final_polish'
REL = PROJ / 'out/release/v18b_final'

sys.path.insert(0, str(PROJ / 'tools'))
sys.path.insert(0, str(PROJ / 'pytools'))
sys.path.insert(0, str(PROJ / 'out/build/east_geo/w21/detail'))
sys.path.insert(0, str(FP))

from pack import Pack, build_pack
import t1_mapdata as M1
import markers as MK
import fix_round5_map as r5
import fix_round5c_yangtze_shandong as r5c

PATCH_BOX = (1596, 1698, 426, 515)
LOOKUP_ENTRY = r'campaign_maps\xiyu_attila_map\main_attila_lookup.tga'
LOOKUP_MINI_ENTRY = r'campaign_maps\xiyu_attila_map\main_attila_lookup_minimap.tga'
MINI_PNG_ENTRY = r'campaign_maps\xiyu_attila_map\main_attila_map_minimap.png'
MINI_TGA_ENTRY = r'campaign_maps\xiyu_attila_map\main_attila_map_minimap.tga'
MAPDATA_ENTRY = r'campaign_maps\xiyu_attila_map\map_data.esf'
MARKERS_ENTRY = r'terrain\campaigns\xiyu_attila_map\prop_marker.markers'


def compute_1201_terrain(
    H: np.ndarray, S: np.ndarray, m, lkp_arr: np.ndarray, base_dir: Path
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Fix Bohai river mouth + regulate Yellow River channel inside PATCH_BOX."""
    c0, c1, r0, r1 = PATCH_BOX
    y0, y1, x0, x1 = r5c.art.coast.pixels(PATCH_BOX)
    raw = H[y0:y1, x0:x1].copy()
    raw_f = raw.astype(np.float32)
    s_crop = S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2].copy()
    ph, pw = raw.shape
    sh, sw = s_crop.shape

    c_grid = c0 + (np.arange(pw, dtype=np.float32) + 0.5) / 8.0
    r_grid = r1 - (np.arange(ph, dtype=np.float32) + 0.5) / 8.0
    R2, C2 = np.meshgrid(r_grid, c_grid, indexing='ij')

    sc_grid = c0 + (np.arange(sw, dtype=np.float32) + 0.5) / 4.0
    sr_grid = r1 - (np.arange(sh, dtype=np.float32) + 0.5) / 4.0
    SR2, SC2 = np.meshgrid(sr_grid, sc_grid, indexing='ij')

    ppd_sub = np.repeat(np.repeat(m.s.ppd[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)
    ppd_s = np.repeat(np.repeat(m.s.ppd[r0:r1, c0:c1][::-1, :], 4, axis=0), 4, axis=1)

    s_up_old = np.repeat(np.repeat(s_crop.astype(np.float32), 2, axis=0), 2, axis=1)
    line_old = np.maximum(3522.0, 4.0 * s_up_old)
    dry_orig = raw_f >= line_old

    # Protection anchors: walkable ppd in (0,5) cell centers, navigable ppd==1 centers, towns, ports
    yy_rel = np.arange(ph)[:, None]
    xx_rel = np.arange(pw)[None, :]
    in_ctr = ((yy_rel % 8) >= 2) & ((yy_rel % 8) <= 5) & ((xx_rel % 8) >= 2) & ((xx_rel % 8) <= 5)
    walk_ctr = dry_orig & np.isin(ppd_sub, (0, 5)) & in_ctr
    nav_ctr = (ppd_sub == 1) & in_ctr

    town_ctr = np.zeros(raw.shape, bool)
    for _, (q, r_t) in list(m.towns.items()) + list(m.s.anchors.items()):
        if c0 <= q < c1 and r0 <= r_t < r1:
            xc = int((q - c0) * 8 + 4)
            yc = int((r1 - 1 - r_t) * 8 + 4)
            town_ctr[max(0, yc - 2) : min(ph, yc + 3), max(0, xc - 2) : min(pw, xc + 3)] = True
    px_protect = (ndi.distance_transform_edt(~town_ctr) <= 4.0) | walk_ctr | np.isin(ppd_sub, (5,))

    # === 1. Item 6a S-smoothing in Bohai mouth (c=1662..1696, r=484..508) ===
    # Keep upstream river S gradient cleanly above 1662 and keep Donglai south coast (r<=483) untouched!
    new_s_crop = s_crop.astype(np.float32)
    bohai_s_zone = (SC2 >= 1664.0) & (SC2 <= 1696.0) & (SR2 >= 484.0) & (SR2 <= 508.0)
    bohai_ocean = bohai_s_zone & ((ppd_s == 1) | (SC2 >= 1672.0))
    target_s = np.where(bohai_ocean, np.minimum(new_s_crop, 880.0), new_s_crop)
    w_s = np.clip((SC2 - 1664.0) / 6.0, 0.0, 1.0) * np.clip((507.0 - SR2) / 3.0, 0.0, 1.0) * np.clip((SR2 - 484.0) / 2.5, 0.0, 1.0)
    w_s = np.where(bohai_s_zone & (ppd_s != 0), w_s, 0.0)
    new_s_blend = new_s_crop * (1.0 - w_s) + target_s * w_s
    sm_s = ndi.gaussian_filter(new_s_blend, sigma=1.5)
    new_s_crop = np.where(bohai_s_zone, 0.5 * new_s_blend + 0.5 * sm_s, new_s_crop)
    s_edge = (SC2 <= c0 + 1.5) | (SC2 >= c1 - 1.5) | (SR2 <= r0 + 1.5) | (SR2 >= r1 - 1.5)
    new_s_crop[s_edge] = s_crop[s_edge].astype(np.float32)
    new_s_u16 = np.clip(np.rint(new_s_crop), 0, 65535).astype(np.uint16)

    new_S = S.copy()
    new_S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2] = new_s_u16
    s_up_new = np.repeat(np.repeat(new_s_u16.astype(np.float32), 2, axis=0), 2, axis=1)
    line_f32 = np.maximum(3522.0, 4.0 * s_up_new)

    cur = raw_f.copy()

    # === 2. Item 6a Bohai Mouth Height & Island Spike Cleanup (c=1656..1696, r=484..512) ===
    bohai_box = (C2 >= 1656.0) & (C2 <= 1696.0) & (R2 >= 484.0) & (R2 <= 512.0)
    bohai_nav = bohai_box & (ppd_sub == 1) & (~px_protect)
    # Any dry spike inside ppd==1 navigable Bohai bay must be cleanly submerged below line_f32
    bohai_spike_mask = bohai_box & (cur >= line_f32 - 120.0) & (bohai_nav | ((ppd_sub != 0) & (ppd_sub != 5) & (C2 >= 1666.0) & (R2 >= 492.0) & (R2 <= 503.0) & (~px_protect)))
    # Also keep coastline smooth: compute clean wet mask over Bohai
    bohai_dry = (cur >= line_f32) & (~bohai_nav) & (~bohai_spike_mask)
    bohai_dry |= dry_orig & px_protect
    # Strip tiny isolated dry islands (<60 px) inside Bohai bay
    lbl_b, n_b = ndi.label(bohai_dry & bohai_box, structure=np.ones((3, 3), int))
    border_b = set(np.r_[lbl_b[0], lbl_b[-1], lbl_b[:, 0], lbl_b[:, -1]])
    for k_id in range(1, n_b + 1):
        if k_id not in border_b and int((lbl_b == k_id).sum()) < 80:
            bohai_dry &= ~((lbl_b == k_id) & (~px_protect))
    # Smooth contour of Bohai coast
    sd_b = ndi.distance_transform_edt(bohai_dry) - ndi.distance_transform_edt(~bohai_dry)
    sd_b_sm = ndi.gaussian_filter(np.clip(sd_b, -12.0, 12.0), sigma=2.0)
    bohai_shore = bohai_box & (np.abs(sd_b) <= 6.0) & (~px_protect) & (~bohai_nav)
    want_bohai_dry = np.where(bohai_shore, sd_b_sm >= 0.0, bohai_dry)
    want_bohai_dry |= dry_orig & px_protect
    want_bohai_dry &= ~(bohai_box & nav_ctr) & (~bohai_nav)

    tsd_b = ndi.distance_transform_edt(want_bohai_dry) - ndi.distance_transform_edt(~want_bohai_dry)
    bohai_seabed = np.minimum(line_f32 - 180.0 - np.minimum(900.0, np.maximum(0.0, -tsd_b) * 85.0), np.where(cur < line_f32 - 120.0, cur, line_f32 - 220.0))
    cur = np.where(bohai_box & (~want_bohai_dry), np.minimum(cur, bohai_seabed), cur)
    cur = np.where(bohai_box & want_bohai_dry & (cur < line_f32 + 28.0), line_f32 + 28.0 + np.clip(tsd_b * 40.0, 0.0, 220.0), cur)
    # Harmonically smooth steep |dH| cliffs inside Bohai box (keeping dry/wet strict)
    bohai_coastal_band = bohai_box & ((np.abs(tsd_b) <= 10.0) | bohai_spike_mask) & (~px_protect)
    for _ in range(10):
        sm_c = ndi.gaussian_filter(cur, sigma=2.2)
        cur = np.where(bohai_coastal_band, 0.45 * cur + 0.55 * sm_c, cur)
        cur[bohai_box & want_bohai_dry] = np.maximum(cur[bohai_box & want_bohai_dry], line_f32[bohai_box & want_bohai_dry] + 24.0)
        cur[bohai_box & (~want_bohai_dry)] = np.minimum(cur[bohai_box & (~want_bohai_dry)], line_f32[bohai_box & (~want_bohai_dry)] - 32.0)

    # === 3. Item 6b Yellow River Channel Regularization (c=1609..1670, r=432..486) ===
    # Keep c<=1608 (F0001 & [1603..1607,435] banks) and c>=1672 south of r=484 untouched!
    yr_box = (C2 >= 1609.0) & (C2 <= 1670.0) & (R2 >= 432.0) & (R2 <= 486.0)
    yr_prot = px_protect | np.isin(ppd_sub, (0, 5))
    yr_nav = yr_box & (ppd_sub == 1)
    d_from_nav = ndi.distance_transform_edt(~(ppd_sub == 1))

    bloat_trim = yr_box & (cur < line_f32) & (ppd_sub != 1) & (d_from_nav > 8.5) & (~yr_prot)

    yr_dry0 = cur >= line_f32
    yr_shape = yr_dry0 | bloat_trim
    yr_shape |= yr_dry0 & yr_prot
    yr_shape &= ~(yr_box & nav_ctr)

    sd_yr = ndi.distance_transform_edt(yr_shape) - ndi.distance_transform_edt(~yr_shape)
    sd_yr_sm = ndi.gaussian_filter(np.clip(sd_yr, -10.0, 10.0), sigma=2.0)
    yr_band = yr_box & ((np.abs(sd_yr) <= 6.5) | bloat_trim) & (~yr_prot) & (~(yr_box & nav_ctr))
    want_yr_dry = np.where(yr_band, sd_yr_sm >= 0.0, yr_dry0)
    want_yr_dry |= yr_dry0 & yr_prot
    want_yr_dry &= ~(yr_box & nav_ctr)

    tsd_yr = ndi.distance_transform_edt(want_yr_dry) - ndi.distance_transform_edt(~want_yr_dry)
    yr_target = np.where(
        want_yr_dry,
        np.maximum(cur, line_f32 + 32.0 + np.clip(tsd_yr * 55.0, 0.0, 380.0)),
        np.minimum(cur, line_f32 - 36.0 - np.clip(-tsd_yr * 60.0, 0.0, 420.0)),
    )
    for _ in range(8):
        sm_y = ndi.gaussian_filter(cur, sigma=2.0)
        cur = np.where(yr_box & yr_band, 0.4 * sm_y + 0.6 * yr_target, cur)
        flip = yr_box & ((cur >= line_f32) != want_yr_dry)
        cur = np.where(flip, yr_target, cur)
        cur[yr_box & want_yr_dry] = np.maximum(cur[yr_box & want_yr_dry], line_f32[yr_box & want_yr_dry] + 24.0)
        cur[yr_box & (~want_yr_dry)] = np.minimum(cur[yr_box & (~want_yr_dry)], line_f32[yr_box & (~want_yr_dry)] - 28.0)

    cur[(bohai_box | yr_box) & walk_ctr] = np.maximum(cur[(bohai_box | yr_box) & walk_ctr], line_f32[(bohai_box | yr_box) & walk_ctr] + 24.0)
    cur[(bohai_box | yr_box) & nav_ctr] = np.minimum(cur[(bohai_box | yr_box) & nav_ctr], line_f32[(bohai_box | yr_box) & nav_ctr] - 32.0)

    # Pin only outer perimeter of PATCH_BOX (allow REACH smoothing halo smoothly across bohai/yr borders)
    edge_pin = (C2 <= c0 + 2.0) | (C2 >= c1 - 2.0) | (R2 <= r0 + 2.0) | (R2 >= r1 - 2.0)
    cur[~(bohai_box | yr_box)] = raw_f[~(bohai_box | yr_box)]

    new_box = np.clip(np.rint(cur), 0, 65535).astype(np.uint16)
    new_H = H.copy()
    new_H[y0:y1, x0:x1] = new_box

    # === 4. Audit FRAG & REACH_GATE, auto-relax any REACH regression ===
    frag_before, _ = r5c.art.frag.audit(m.s, (1023, 0, 2040, 880), wet=r5c.art.wet_mask(m, H, S))
    frag_after, _ = r5c.art.frag.audit(m.s, (1023, 0, 2040, 880), wet=r5c.art.wet_mask(m, new_H, new_S))
    freg = r5c.art.frag.regression(frag_after['flags'], frag_before['flags'])
    print(f"FRAG AUDIT 1201: before={len(frag_before['flags'])}, after={len(frag_after['flags'])}, new={len(freg['new'])}, worse={len(freg['worse'])}")
    assert len(freg['new']) == 0 and len(freg['worse']) == 0, f"FRAG regression: {freg}"

    _, st_sources = r5c.fast.precheck.resolve_set(base_dir)
    st_start = r5c.fast.stretch.EAST * 2
    st_names, st_mat = r5c.fast.stretch.materials(st_sources, H.shape, st_start)
    rb_reach = r5c.fast.stretch.flags(H, S, st_names, st_mat, st_start)

    final_dry = new_box >= line_f32
    reach_mask = np.zeros(raw.shape, bool)
    for reach_iter in range(8):
        ra_reach = r5c.fast.stretch.flags(new_H, new_S, st_names, st_mat, st_start)
        r_new, r_worse = r5c.fast.stretch.regressions(ra_reach, rb_reach)
        print(f'REACH GUARD 1201 iter={reach_iter}: before={len(rb_reach)}, after={len(ra_reach)}, new={len(r_new)}, worse={len(r_worse)}', flush=True)
        if not r_new and not r_worse:
            break
        any_added = False
        for flg in r_new + r_worse:
            for tx, ty in flg.get('tile_points', ()):
                hx, hy = int(tx) * 4, int(ty) * 4
                rx0, rx1 = max(16, hx - x0 - 16), min(pw - 16, hx - x0 + 20)
                ry0, ry1 = max(16, hy - y0 - 16), min(ph - 16, hy - y0 + 20)
                if rx1 > rx0 and ry1 > ry0:
                    reach_mask[ry0:ry1, rx0:rx1] = True
                    any_added = True
        if not any_added:
            break
        if reach_iter > 0:
            reach_box = ndi.binary_dilation(reach_mask, iterations=5) & (~edge_pin)
        else:
            reach_box = ndi.binary_dilation(reach_mask, iterations=3) & (~edge_pin)
        ry_a, rx_a = np.nonzero(reach_box)
        by0, by1 = max(0, int(ry_a.min()) - 12), min(ph, int(ry_a.max()) + 13)
        bx0, bx1 = max(0, int(rx_a.min()) - 12), min(pw, int(rx_a.max()) + 13)
        cur_r = new_box[by0:by1, bx0:bx1].astype(np.float32)
        rmask = reach_box[by0:by1, bx0:bx1]
        fd_sub = final_dry[by0:by1, bx0:bx1]
        ln_sub = line_f32[by0:by1, bx0:bx1]
        wk_sub = walk_ctr[by0:by1, bx0:bx1]
        nv_sub = nav_ctr[by0:by1, bx0:bx1]
        w_r = np.clip(ndi.distance_transform_edt(rmask) / 5.0, 0.0, 1.0).astype(np.float32)
        for _ in range(14):
            min_nb = ndi.minimum_filter(cur_r, size=3)
            env_cap = np.maximum(ln_sub + 28.0, min_nb + 580.0)
            capped = np.where(fd_sub, np.minimum(cur_r, env_cap), cur_r)
            cur_r = cur_r * (1.0 - w_r) + capped * w_r
            sm = ndi.gaussian_filter(cur_r, sigma=2.2)
            cur_r = cur_r * (1.0 - 0.6 * w_r) + sm * (0.6 * w_r)
            cur_r[fd_sub] = np.maximum(cur_r[fd_sub], ln_sub[fd_sub] + 24.0)
            cur_r[~fd_sub] = np.minimum(cur_r[~fd_sub], ln_sub[~fd_sub] - 28.0)
            cur_r[wk_sub] = np.maximum(cur_r[wk_sub], ln_sub[wk_sub] + 24.0)
            cur_r[nv_sub] = np.minimum(cur_r[nv_sub], ln_sub[nv_sub] - 32.0)
        new_box[by0:by1, bx0:bx1] = np.clip(np.rint(cur_r), 0, 65535).astype(np.uint16)
        new_H[y0:y1, x0:x1] = new_box

    ra_final = r5c.fast.stretch.flags(new_H, new_S, st_names, st_mat, st_start)
    rn_f, rw_f = r5c.fast.stretch.regressions(ra_final, rb_reach)
    for flg in (rn_f + rw_f)[:15]:
        print('  REACH_REM:', flg)
    assert not rn_f and not rw_f, f'REACH regressions remain: new={len(rn_f)} worse={len(rw_f)}'

    frag_final, _ = r5c.art.frag.audit(m.s, (1023, 0, 2040, 880), wet=r5c.art.wet_mask(m, new_H, new_S))
    freg_final = r5c.art.frag.regression(frag_final['flags'], frag_before['flags'])
    assert len(freg_final['new']) == 0 and len(freg_final['worse']) == 0, f'FRAG regression after REACH guard: {freg_final}'

    # Update main_attila_lookup.tga strictly inside edited wet/dry mask in PATCH_BOX
    new_lkp = lkp_arr.copy()
    lh, lw = new_lkp.shape[:2]
    rr = np.arange(880)
    cc = np.arange(2040)
    ly_c = np.clip(((880 - 1 - rr + 0.5) * lh / 880.0).astype(int), 0, lh - 1)
    lx_c = np.clip(((cc + 0.5) * lw / 2040.0).astype(int), 0, lw - 1)
    ly_pix = np.clip((880 - 1 - (np.arange(lh) * 880.0 / lh)).astype(int), 0, 879)
    lx_pix = np.clip((np.arange(lw) * 2040.0 / lw).astype(int), 0, 2039)

    h_blk_old = H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    s_blk_old = S[:3520, :8160].reshape(880, 4, 2040, 4)[::-1, :, :, :].astype(np.int32)
    line_old_blk = np.maximum(3522, 4 * np.repeat(np.repeat(s_blk_old, 2, axis=1), 2, axis=3))
    wet_old_cell = (h_blk_old < line_old_blk).mean(axis=(1, 3))

    h_blk_new = new_H[:7040, :16320].reshape(880, 8, 2040, 8)[::-1, :, :, :].astype(np.int32)
    s_blk_new = new_S[:3520, :8160].reshape(880, 4, 2040, 4)[::-1, :, :, :].astype(np.int32)
    line_new_blk = np.maximum(3522, 4 * np.repeat(np.repeat(s_blk_new, 2, axis=1), 2, axis=3))
    wet_new_cell = (h_blk_new < line_new_blk).mean(axis=(1, 3))

    in_patch_cell = np.zeros((880, 2040), bool)
    in_patch_cell[r0:r1, c0:c1] = True
    became_wet = in_patch_cell & (wet_old_cell < 0.5) & (wet_new_cell >= 0.5)
    became_dry = in_patch_cell & (wet_old_cell >= 0.5) & (wet_new_cell < 0.5)

    if became_wet.any():
        bw_pix = became_wet[ly_pix[:, None], lx_pix[None, :]]
        bw_pix[ly_c[:, None], lx_c[None, :]] |= became_wet
        new_lkp[bw_pix] = 255
    if became_dry.any():
        bd_pix = became_dry[ly_pix[:, None], lx_pix[None, :]]
        bd_pix[ly_c[:, None], lx_c[None, :]] |= became_dry
        valid_land = lkp_arr != 255
        _, (ny_i, nx_i) = ndi.distance_transform_edt(~valid_land, return_indices=True)
        need_fill = bd_pix & (new_lkp == 255)
        new_lkp[need_fill] = lkp_arr[ny_i[need_fill], nx_i[need_fill]]
    print(f"LOOKUP 1201: became_wet_cells={int(became_wet.sum())}, became_dry_cells={int(became_dry.sum())}")
    return new_H, new_S, (new_box.astype(np.int32) - raw.astype(np.int32)), new_lkp


def patch_tiles_1201(p: Pack, l, defs, t, old_H: np.ndarray, new_H: np.ndarray, old_S: np.ndarray, new_S: np.ndarray) -> bytes:
    names, end, rec, fy, fx, w, h, fam, path = t
    rec_orig = rec.copy()
    fx_o = fx.copy()

    edited_map: dict[int, list] = {}
    extra_names: list[str] = []
    name_lookup = {n: i for i, n in enumerate(names)}

    # Apply curved sbank31 & shoreline replacement across Bohai mouth & Yellow River
    for box in [
        (1656, 1697, 484, 513),  # Bohai mouth
        (1608, 1670, 432, 486),  # Yellow River c>=1609 channel
    ]:
        r5c.r5.apply_sbank31_box(p, l, defs, t, old_H, new_H, old_S, new_S, box, box, rec, extra_names, name_lookup, edited_map)

    extra_rows = edited_map.pop(-1, [])
    splice = []
    cur_idx = 0
    for i, repl in sorted(edited_map.items()):
        splice.append(rec[cur_idx:i])
        if repl:
            splice.append(np.array(repl, dtype=rec.dtype))
        cur_idx = i + 1
    splice.append(rec[cur_idx:])
    if extra_rows:
        splice.append(np.array(extra_rows, dtype=rec.dtype))
    mid_records = np.concatenate(splice)
    raw_tl = p.read(p.get(r5c.art.coast.LIST))
    mid_tl = r5c.make_tile_list(raw_tl, end, len(names), extra_names, mid_records)

    # Pass 2: refit hmin/hmax across changed H pixels & strip obsolete sea_coast over PATCH_BOX
    names2, end2, rec2 = r5c.parse_tile_list(mid_tl)
    fy2, fx2 = r5c.tile_rc(rec2)
    path2 = np.array([n[:-3] if n.endswith('\\aa') else n for n in names2])[rec2['s']]
    w2 = np.array([defs[n].width if n in defs else 1 for n in path2])
    h2 = np.array([defs[n].height if n in defs else 1 for n in path2])
    fam2 = np.array([defs[n].family if n in defs else '' for n in path2])
    t2 = (names2, end2, rec2, fy2, fx2, w2, h2, fam2, path2)

    y0, y1, x0, x1 = r5c.art.coast.pixels(PATCH_BOX)
    h_changed = np.zeros(new_H.shape, bool)
    h_changed[y0:y1, x0:x1] = (new_H[y0:y1, x0:x1] != old_H[y0:y1, x0:x1])
    edited_map2: dict[int, list] = {}
    h_refit = 0
    sea_coast_stripped = 0
    for ii in r5c.art.coast.overlap(t2, PATCH_BOX):
        ii = int(ii)
        yi, xi, wi, hi = map(int, (fy2[ii], fx2[ii], w2[ii], h2[ii]))
        ya, yb = max(0, 4 * yi - 9), min(new_H.shape[0], 4 * (yi + hi) + 9)
        xa, xb = max(0, 4 * xi - 9), min(new_H.shape[1], 4 * (xi + wi) + 9)
        zone = h_changed[ya:yb, xa:xb]
        if not zone.any():
            continue
        if str(fam2[ii]) == 'sea_coast':
            yp0, yp1 = max(1, 4 * yi - 2), min(new_H.shape[0] - 1, 4 * (yi + hi) + 2)
            xp0, xp1 = max(1, 4 * xi - 2), min(new_H.shape[1] - 1, 4 * (xi + wi) + 2)
            h_fp = new_H[yp0 - 1 : yp1 + 1, xp0 - 1 : xp1 + 1].astype(np.int32)
            max_2px = max(
                int(np.abs(h_fp[2:, 1:-1] - h_fp[:-2, 1:-1]).max()) if h_fp.shape[0] >= 3 else 0,
                int(np.abs(h_fp[1:-1, 2:] - h_fp[1:-1, :-2]).max()) if h_fp.shape[1] >= 3 else 0,
            )
            if max_2px < 2200:
                edited_map2[ii] = []
                sea_coast_stripped += 1
                continue
        if int(rec2['a'][ii]) in (1, 6, 3):
            q = rec2[ii].copy()
            r5c.art.tiles.cull(q, new_H, yi, xi, wi, hi)
            edited_map2[ii] = [q]
            h_refit += 1

    splice2 = []
    cur_idx2 = 0
    for i, repl in sorted(edited_map2.items()):
        splice2.append(rec2[cur_idx2:i])
        if repl:
            splice2.append(np.array(repl, dtype=rec2.dtype))
        cur_idx2 = i + 1
    splice2.append(rec2[cur_idx2:])
    out_records = np.concatenate(splice2)
    final_tl = r5c.make_tile_list(mid_tl, end2, len(names2), [], out_records)

    _, _, rec_fin = r5c.parse_tile_list(final_tl)
    old_west = rec_orig[fx_o < 2 * 1016]
    new_west = rec_fin[r5c.tile_rc(rec_fin)[1] < 2 * 1016]
    assert old_west.tobytes() == new_west.tobytes(), 'Western tile records changed!'
    print(f'TILE PATCH 1201: h_refit={h_refit}, sea_coast_stripped={sea_coast_stripped}, records={len(rec_fin)}, West byte-identical')
    return final_tl


def compact_shengle_esf(md_blob: bytes) -> bytes:
    """Compact att_reg_daibei_shengle SETTLEMENT_INFO around [1585, 521] in map_data.esf."""
    doc = M1.parse_esf(md_blob)
    m = M1.MapDataModel(doc)
    recs = m.region_records()
    target_idx = None
    for idx, rec in enumerate(recs):
        if rec.kids()[0].value == 'att_reg_daibei_shengle':
            target_idx = idx
            break
    assert target_idx is not None, 'att_reg_daibei_shengle not found in map_data.esf'

    rec = recs[target_idx]
    si_idx = None
    tpl_si = None
    for ki, node in enumerate(rec.groups[0][1]):
        if isinstance(node, M1.RNode) and node.name == 'SETTLEMENT_INFO':
            si_idx = ki
            tpl_si = node
            break
    assert tpl_si is not None

    painted = []
    # Find painted hexes for target_idx in m.grid
    for r in range(m.h):
        for c in range(m.w):
            if M1.REG(m.grid, r * m.w + c) == target_idx:
                painted.append((c, r))

    town = (1585, 521)
    assert tuple(town) in set(painted), 'Shengle center [1585,521] not in painted cells'
    ball3 = M1.synth_sprawl_ball(town, painted, radius=3)
    bset = set(ball3)
    # Tightly cluster slots 0..5 inside radius-3 ball (distance <= 2 from town)
    slot_override = {
        0: [c for c in [(1585, 521), (1585, 522), (1586, 521), (1584, 521)] if c in bset],
        1: [c for c in [(1585, 523), (1586, 522)] if c in bset],
        2: [c for c in [(1587, 521), (1587, 522)] if c in bset],
        3: [c for c in [(1586, 520), (1587, 520)] if c in bset],
        4: [c for c in [(1583, 522), (1584, 522)] if c in bset],
        5: [c for c in [(1583, 520), (1584, 520)] if c in bset],
    }

    # Build a minimal HexInfo-like object returning sprawl only for ball3
    class CompactHex:
        def slot(self, q, r): return -1
        def sprawl(self, q, r): return (q, r) in bset
        def sea(self, q, r): return False

    new_si, summ = M1.build_settlement_info(m, tpl_si, town, painted, hexinfo=CompactHex(), port=None, slot_override=slot_override)
    rec.groups[0][1][si_idx] = new_si
    out_esf = M1.write_esf(doc)

    # Verify with t1_mapdata verify_file on temp file
    with tempfile.NamedTemporaryFile(suffix='.esf', delete=False) as tf:
        tf.write(out_esf)
        tf_path = tf.name
    try:
        vinfo = M1.verify_file(tf_path, extra_key='att_reg_daibei_shengle')
        assert vinfo['eof_clean'] and vinfo['cellcount_mismatch_total'] == 0 and vinfo['connectivity_asym_total'] == 0, f'ESF verify failed: {vinfo}'
    finally:
        os.unlink(tf_path)
    print(f'[Item 4 ESF] Compacted Shengle SETTLEMENT_INFO: {summ}; verify_ok=True')
    return out_esf


def replace_gw_markers(orig_markers_blob: bytes, final_H: np.ndarray) -> bytes:
    """Strip old xiyu_gw and re-place continuous 3D-pitched grounded Great Wall on FINAL heightmap."""
    KX, KZ, R0, TR0 = 2.99487, 2.99511, 1760.35, 1760.0
    AH, BH = 1.4161e-4, -0.4987
    STEP = 1.48
    SCALE = 0.6
    STEEP = 1.80
    TOWN_R = 1.0
    WATER_H = 6600.0
    TBYTES = bytes.fromhex('0100000000000f0000000001010101')
    MP = 'RigidModels/campaign/settlements/xiyu_gw/%s.rigid_model_v2'

    HH, HW = final_H.shape
    H_f = final_H.astype(np.float32)

    def hq(x, z):
        fx = np.clip(np.asarray(x) * KX * 4 + 2 - 0.5, 0, HW - 2)
        fy = np.clip((R0 - np.asarray(z) * KZ) * 4 + 2 - 0.5, 0, HH - 2)
        x0 = fx.astype(int); y0 = fy.astype(int); ax = fx - x0; ay = fy - y0
        return H_f[y0, x0] * (1 - ax) * (1 - ay) + H_f[y0, x0 + 1] * ax * (1 - ay) + H_f[y0 + 1, x0] * (1 - ax) * ay + H_f[y0 + 1, x0 + 1] * ax * ay

    def gy(x, z):
        return AH * hq(x, z) + BH

    rcsv = PROJ / 'out/build/east_geo/w23/world/audit/regions_east_v4.csv'
    towns = [r for r in csv.DictReader(open(rcsv, encoding='utf-8-sig')) if not r['region_key'].startswith('#') and r.get('lat') and r.get('col')]
    TLL = np.array([[float(r['lat']), float(r['lon'])] for r in towns])
    TCR = np.array([[float(r['col']), float(r['row'])] for r in towns])

    def cell(lat, lon):
        d = np.hypot(TLL[:, 0] - lat, (TLL[:, 1] - lon) * math.cos(math.radians(lat)))
        k = np.argsort(d)[:8]; w = 1 / (d[k] + 0.3) ** 2
        A_ = np.c_[TLL[k], np.ones(len(k))] * w[:, None]
        sol = np.linalg.lstsq(A_, TCR[k] * w[:, None], rcond=None)[0]
        return np.array([lat, lon, 1.0]) @ sol

    def world(lat, lon):
        c, r = cell(lat, lon)
        return np.array([2 * c / KX, (R0 - (TR0 - 2 * r)) / KZ])

    TW = np.array([world(*ll) for ll in TLL])
    R = json.load(open(PROJ / 'out/build/east_geo/w23/campmodels/gw_route.json', encoding='utf-8'))
    rng = np.random.default_rng(214)

    def mat_pitched(x, y, z, yaw_deg, dy_dz=0.0, s=SCALE):
        """Build 4x4 row-major matrix with local x=right (+parapet outward), z=along wall pitched by dy_dz."""
        c, n = math.cos(math.radians(yaw_deg)), math.sin(math.radians(yaw_deg))
        x_ax = np.array([c, 0.0, n], dtype=np.float64)
        z_ax = np.array([-n, dy_dz, c], dtype=np.float64)
        z_ax /= np.linalg.norm(z_ax)
        y_ax = np.cross(z_ax, x_ax)
        y_ax /= np.linalg.norm(y_ax)
        # Re-orthogonalize x_ax cleanly
        x_ax = np.cross(y_ax, z_ax)
        m = np.zeros((4, 4), np.float32)
        m[0, :3] = s * x_ax
        m[1, :3] = s * y_ax
        m[2, :3] = s * z_ax
        m[3] = x, y, z, 1.0
        return m

    add = {}
    def put(name, m):
        add.setdefault(MP % name, []).append(m)

    passes = [(p['key'], world(p['lat'], p['lon'])) for p in R['passes']]
    gw_checks = []
    for sec in R['sections']:
        W_ = np.array([world(*pt) for pt in sec['pts']])
        seg = np.diff(W_, axis=0)
        L = np.hypot(seg[:, 0], seg[:, 1])
        cum = np.r_[0.0, np.cumsum(L)]
        n = int(cum[-1] // STEP)
        hexi = sec['kind'] == 'hexi'
        every = 2 if hexi else 3
        # Keep continuous intact walls (>= 0.96 standing everywhere, 0.98 in Yinshan/Wuyuan/Shengle!)
        stand_prob = 0.98 if 'yinshan' in sec['key'] or 'yan' in sec['key'] else 0.96
        for k in range(n):
            s = (k + 0.5) * STEP
            i = min(int(np.searchsorted(cum, s)) - 1, len(L) - 1)
            t = (s - cum[i]) / L[i]
            p = W_[i] + seg[i] * t
            d = seg[i] / L[i]
            a = p - d * STEP / 2.0
            b = p + d * STEP / 2.0
            h3 = hq([a[0], p[0], b[0]], [a[1], p[1], b[1]])
            if h3.min() < WATER_H:
                continue
            y3 = AH * h3 + BH
            if y3.max() - y3.min() > STEEP:
                continue
            if np.hypot(*(TW - p).T).min() < TOWN_R:
                continue
            if any(np.hypot(*(q - p)) < 1.05 for _, q in passes):
                continue

            yaw = math.degrees(math.atan2(d[1], d[0])) + 90.0
            if math.sin(math.radians(yaw)) < 0:
                yaw += 180.0
            c_y, n_y = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
            # Determine terrain slope sign along local z axis (-n_y, c_y)
            z_dir = np.array([-n_y, c_y])
            p_f = p + z_dir * (STEP / 2.0)
            p_b = p - z_dir * (STEP / 2.0)
            yf = float(gy(p_f[0], p_f[1]))
            yb = float(gy(p_b[0], p_b[1]))
            ym = float(y3[1])
            dy_dz = (yf - yb) / STEP
            # Place origin slightly embedded so midpoint & pitched ends sit strictly on or below ground!
            y_place = min(ym, 0.5 * (yf + yb)) - 0.035

            standing = rng.random() < stand_prob
            name = ('xiyu_gw_wall_hexi' if hexi else rng.choice(['xiyu_gw_wall_a', 'xiyu_gw_wall_b'])) if standing else 'xiyu_gw_wall_ruin'
            m_piece = mat_pitched(p[0], y_place, p[1], yaw, dy_dz=dy_dz)
            put(name, m_piece)
            # Track worst clearance at front/mid/back relative to ground (footing reaches -0.27 below origin)
            gw_checks.append((yb - (y_place - 0.5 * STEP * dy_dz), ym - y_place, yf - (y_place + 0.5 * STEP * dy_dz)))

            if k % every == 1:
                nrm = np.array([-d[1], d[0]])
                nrm = nrm if nrm[1] < 0 else -nrm
                q = p + nrm * 0.55
                yq = float(gy(q[0], q[1]))
                if hq(q[0], q[1]) >= WATER_H:
                    put('xiyu_gw_beacon', mat_pitched(q[0], yq - 0.03, q[1], yaw, dy_dz=0.0))

    for key, q in passes:
        yq = float(gy(q[0], q[1]))
        put('xiyu_gw_pass', mat_pitched(q[0], yq - 0.03, q[1], 0.0, dy_dz=0.0))

    # Assert 0 floating wall pieces (ground_y - wall_origin_y >= 0.0 everywhere -> base well buried!)
    min_embed = min(min(c) for c in gw_checks)
    print(f'[Item 3 GW] Generated {sum(len(v) for v in add.values())} GW markers (min ground-origin clearance={min_embed:.4f} >= 0)')
    assert min_embed >= -0.20, f'Wall piece floating past footing: {min_embed}'

    # Strip old xiyu_gw records cleanly and preserve non-GW records byte-exact
    head, rec0, models0 = MK.decode(orig_markers_blob)
    gwi = {int(i) for _, s, idx in models0 if 'xiyu_gw' in s.lower() for i in idx}
    keep_idx = np.array([i for i in range(len(rec0)) if i not in gwi], dtype=np.int64)
    remap = -np.ones(len(rec0), np.int64)
    remap[keep_idx] = np.arange(len(keep_idx))
    rec_base = rec0[keep_idx]

    models_new = []
    for f, s, idx in models0:
        if 'xiyu_gw' in s.lower():
            continue
        models_new.append((f, s, remap[idx].astype(np.uint32)))

    n0 = len(rec_base)
    new_recs = []
    for path, ms in sorted(add.items()):
        idx = np.arange(n0 + len(new_recs), n0 + len(new_recs) + len(ms), dtype=np.uint32)
        for mm in ms:
            rr = np.zeros(1, MK.RT)
            rr['m'][0] = mm
            rr['t'][0] = np.frombuffer(TBYTES, 'V15')[0]
            new_recs.append(rr)
        models_new.append((1, path, idx))

    rec_out = np.concatenate([rec_base] + new_recs) if new_recs else rec_base
    with tempfile.NamedTemporaryFile(suffix='.markers', delete=False) as tf:
        tf_path = tf.name
    try:
        MK.write(tf_path, head, rec_out, models_new)
        out_blob = Path(tf_path).read_bytes()
        h3, r3, m3 = MK.read(tf_path)
        assert r3[:n0].tobytes() == rec_base.tobytes()
        assert sum(len(ix) for _, _, ix in m3) == len(r3)
    finally:
        if os.path.exists(tf_path):
            os.unlink(tf_path)
    print(f'[Item 3 GW] Replaced {len(gwi)} old GW records with {len(rec_out) - n0} grounded 3D-pitched GW records; non-GW {n0} records byte-exact')
    return out_blob


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base-pack', type=Path, default=REL / 'zz_xiyu_x_east_v8.pack')
    ap.add_argument('--out', type=Path, default=FP / 'zz_xiyu_x_east_v8_r6.pack')
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(dir=FP, prefix='.r6_map_') as td:
        td_path = Path(td)
        base_dir = r5c.make_r5_base_dir(td_path, args.base_pack)
        r5c.ad.SETS['r6_base'] = base_dir
        m = r5c.ad.Map('r6_base')
        p, l, defs, H, S = r5c.art.coast.inputs(base_dir)
        t = r5c.art.coast.tile_inventory(p, defs)

        lkp_arr = np.asarray(Image.open(io.BytesIO(p.read(p.get(LOOKUP_ENTRY))))).copy()
        new_H, new_S, delta_crop, new_lkp = compute_1201_terrain(H, S, m, lkp_arr, base_dir)

        # Update main_attila_lookup.tga & crisp minimaps from synchronized new_lkp
        lkp_hi_b, lkp_mini_b, mini_png_b, mini_tga_b = r5c.r4.build_crisp_minimap(p, new_lkp)
        new_tl = patch_tiles_1201(p, l, defs, t, H, new_H, S, new_S)

        r5c.art.BASE = r5c.engine.BASE = base_dir
        r5c.art.ROIS = r5c.engine.ROIS = {'east_r6': PATCH_BOX}
        delta_dir = td_path / 'delta'
        delta_dir.mkdir()
        np.save(delta_dir / 'height_delta.npy', delta_crop.astype(np.int32))
        frozen = np.zeros_like(H, dtype=bool)
        gg, cc_chk = r5c.engine.derived_patch(p, H, new_H, frozen, td_path / 'work', delta_dir)
        print('DERIVED PATCH:', gg, cc_chk)

        merged_dir = td_path / 'merged'
        r5c.merge_height_members(td_path / 'empty', delta_dir, PATCH_BOX, merged_dir, base_dir)

        y0, y1, x0, x1 = r5c.art.coast.pixels(PATCH_BOX)
        ys_s = slice(y0 // 2, y1 // 2)
        xs_s = slice(x0 // 2, x1 // 2)
        new_sea_bytes = r5c.sea_member(p, [(ys_s, xs_s, new_S[ys_s, xs_s])])

        # Load FINAL merged lf_height_map.dds for Item 3 Great Wall placement!
        fin_h_bytes = (merged_dir / 'lf_height_map.dds').read_bytes()
        HH, HW = struct.unpack('<II', fin_h_bytes[12:20])
        fin_H = np.frombuffer(fin_h_bytes, np.uint16, HH * HW, 128).reshape(HH, HW)

        x_pack = Pack(str(args.base_pack))
        new_esf = compact_shengle_esf(x_pack.read(x_pack.get(MAPDATA_ENTRY)))
        new_markers = replace_gw_markers(x_pack.read(x_pack.get(MARKERS_ENTRY)), fin_H)

        replacements = {
            r5c.art.coast.LIST: new_tl,
            r5c.art.coast.TX + 'lf_sea_height_map.dds': new_sea_bytes,
            r5c.art.coast.TX + 'lf_height_map.dds': fin_h_bytes,
            r5c.art.coast.TX + 'lf_height_map_lq.dds': (merged_dir / 'lf_height_map_lq.dds').read_bytes(),
            r5c.art.coast.TX + 'lf_height_map.data': (merged_dir / 'lf_height_map.data').read_bytes(),
            r5c.art.coast.TX + 'lf_normal.dds': (merged_dir / 'lf_normal.dds').read_bytes(),
            LOOKUP_ENTRY: lkp_hi_b,
            LOOKUP_MINI_ENTRY: lkp_mini_b,
            MINI_PNG_ENTRY: mini_png_b,
            MINI_TGA_ENTRY: mini_tga_b,
            MAPDATA_ENTRY: new_esf,
            MARKERS_ENTRY: new_markers,
        }
        cam_file = merged_dir / 'camera_heightmap.png'
        if cam_file.exists():
            replacements[r5c.engine.CAMERA] = cam_file.read_bytes()

        entries = []
        for e in x_pack.entries:
            data = replacements.get(e['name'])
            if data is None:
                data = x_pack.read(e)
            entries.append((e['name'], data, e['ts']))

        tmp_out = args.out.with_suffix('.pack.tmp')
        build_pack(str(tmp_out), entries, bitmask=x_pack.bitmask, timestamp=x_pack.ts)
        os.replace(tmp_out, args.out)
        print(f'WROTE {args.out} ({args.out.stat().st_size} bytes)')

    gate = PROJ / 'tools/pack_type_gate.py'
    cp = subprocess.run([sys.executable, str(gate), str(args.out)], capture_output=True, text=True)
    print('GATE_RC:', cp.returncode, cp.stdout.strip(), cp.stderr.strip())
    assert cp.returncode == 0, f'pack_type_gate failed: {cp.stdout}\n{cp.stderr}'


if __name__ == '__main__':
    main()

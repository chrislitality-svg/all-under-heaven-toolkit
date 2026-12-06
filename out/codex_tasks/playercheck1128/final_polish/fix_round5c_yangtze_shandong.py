#!/usr/bin/env python3
"""Round 5c Map Polish -> final_polish/zz_xiyu_x_east_v8_round5c.pack

Addresses user annotations on r5_yangtze_mouth_clean.png (starting from Round 5 release):
1. Image 0 (Taihu / 太湖, c=1701.5..1716.5, r=372.5..385.1): fill Lake Tai smoothly with land,
   replace water29/sea/sbank31 tiles with natural Jiangnan grass tiles, apply sbank31 along
   the new Yangtze southern bank, and update main_attila_lookup.tga + crisp minimap.
2. Image 3 (Square water hole NE of Wujun, c=1722..1724, r=382.5..384 + nearby headland dips):
   remove stray layer-3 sea and layer-6 sea tiles on dry land, fill missing layer-1/6 ground tiles,
   and raise minor H<4*S dips + cap stray dry-land S>1683 spikes.
3. Image 2 (Shandong Peninsula south coast bright sandy cliff & mound, c=1692..1735, r=439..469):
   smoothly lower the glaring mound (Hmax 11715) and coastal cliff (Hmax 12467) while pinning
   100% of coastline wet/dry pixels, replace all sand_* / sand sbank31 tiles with green
   Shandong grass / grass sbank31 tiles, and remove local cliff_custom overlays.
(Image 1 is verified as real settlement att_reg_yangzhou_wujun / 吴郡, left intact.)
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
from collections import Counter
import io
import os
from pathlib import Path
import re
import sys
import tempfile

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

PROJ = Path(_AUH_ROOT + "")
TASK = PROJ / "out/codex_tasks/playercheck1128"
REL = PROJ / "out/release/v18b_final"
MODS = PROJ / "out/channel/runtime-home/Library/Application Support/Feral Interactive/Total War ATTILA/VFS/Local/mods"
OUT = TASK / "final_polish"

PATCH_BOX = (1682, 1738, 370, 474)
LOOKUP_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_lookup.tga"
LOOKUP_MINI_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_lookup_minimap.tga"
MINI_PNG_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_map_minimap.png"
MINI_TGA_ENTRY = r"campaign_maps\xiyu_attila_map\main_attila_map_minimap.tga"

sys.path.insert(0, str(PROJ / "tools"))
sys.path.insert(0, str(TASK / "coast"))
sys.path.insert(0, str(TASK / "port/provinces"))
sys.path.insert(0, str(TASK / "combined17"))
sys.path.insert(0, str(OUT))
sys.path.insert(0, str(PROJ / "out/codex_tasks/e15_jiangnan_water_tiles/out"))
sys.path.insert(0, str(PROJ / "out/codex_tasks/e42_v3_artfix/out"))

from pack import Pack, build_pack
from stock_reach import art, engine, sea_member
from merge_heights import merge as merge_height_members
from inventory_probe import ad
from jiangnan_data import parse_tile_list, make_tile_list
from tiles import rc as tile_rc
import fix_round4_map as r4
import fix_round5_map as r5
import fast_validate as fast

GROUND_PATH = r"terrain\tiles\campaign" + "\\"
GROUND_LAYERS = (1, 6)
SHAPE_SUFFIX_RE = re.compile(r"(_1x1_s\d+_\d+)$")


def make_r5_base_dir(td: Path, r5_pack: Path) -> Path:
    lakes_pack = MODS / "zz_xiyu_y_lakes09.pack"
    if not lakes_pack.exists():
        lakes_pack = TASK / "control/candidate18/zz_xiyu_y_lakes09.pack"
    assert r5_pack.exists(), f"Missing {r5_pack}"
    assert lakes_pack.exists(), f"Missing {lakes_pack}"
    base = td / "base_r5"
    base.mkdir(parents=True, exist_ok=True)
    (base / "zz_xiyu_x_east_v8.pack").symlink_to(r5_pack.resolve())
    (base / "zz_xiyu_y_lakes09.pack").symlink_to(lakes_pack.resolve())
    return base


def compute_round5c_terrain(
    H: np.ndarray, S: np.ndarray, m, lkp_arr: np.ndarray, base_dir: Path
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Modify H, S, and lookup in PATCH_BOX while guaranteeing FRAG=0 & REACH=0 regressions."""
    c0, c1, r0, r1 = PATCH_BOX
    y0, y1, x0, x1 = art.coast.pixels(PATCH_BOX)
    raw = H[y0:y1, x0:x1].copy()
    s_crop = S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2].copy()

    # Cell coordinate grids in PATCH_BOX (each pixel = 1/8 cell; r increases UPWARD while pixel y increases DOWNWARD)
    ph, pw = raw.shape
    c_grid = c0 + (np.arange(pw, dtype=np.float32) + 0.5) / 8.0
    r_grid = r1 - (np.arange(ph, dtype=np.float32) + 0.5) / 8.0
    R2, C2 = np.meshgrid(r_grid, c_grid, indexing="ij")

    sh, sw = s_crop.shape
    sc_grid = c0 + (np.arange(sw, dtype=np.float32) + 0.5) / 4.0
    sr_grid = r1 - (np.arange(sh, dtype=np.float32) + 0.5) / 4.0
    SR2, SC2 = np.meshgrid(sr_grid, sc_grid, indexing="ij")

    s_up_old = np.repeat(np.repeat(s_crop.astype(np.int32), 2, axis=0), 2, axis=1)
    line_old = np.maximum(3522, 4 * s_up_old)
    dry_orig = raw >= line_old

    # === 1. Cap stray high-S (>1683) pockets on the Taihu/Wujun headland (south of Yangtze mainstem) ===
    # Keep Yangtze channel (r >= 385.5) and open sea (c >= 1730.0) untouched in S!
    new_s_crop = s_crop.copy()
    s_cap_zone = (SC2 >= 1701.5) & (SC2 <= 1726.0) & (SR2 >= 372.5) & (SR2 <= 385.15)
    # Also smoothly feather S near the north bank r in (384.6..385.6) so S transitions without cliff
    s_over = s_cap_zone & (new_s_crop > 1683)
    if s_over.any():
        new_s_crop[s_over] = 1683
        # Feather 4 half-px into surrounding area inside r<=385.6
        dist_over = ndi.distance_transform_edt(~s_over)
        f_w = np.clip(1.0 - dist_over / 5.0, 0.0, 1.0)
        f_w[(SR2 > 385.75) | (SC2 > 1729.5)] = 0.0
        target_s = np.minimum(s_crop.astype(np.float32), 1683.0)
        new_s_crop = np.rint(s_crop.astype(np.float32) * (1.0 - f_w) + target_s * f_w).astype(np.uint16)

    new_S = S.copy()
    new_S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2] = new_s_crop
    s_up_new = np.repeat(np.repeat(new_s_crop.astype(np.int32), 2, axis=0), 2, axis=1)
    line_new = np.maximum(3522, 4 * s_up_new)
    line_f32 = line_new.astype(np.float32)

    # === 2. Fill Taihu + Wujun headland wet holes ===
    cur = raw.astype(np.float32)
    # Main Taihu polygon box (kept safely south of Yangtze mainstem r=385.15)
    taihu_box = (C2 >= 1701.5) & (C2 <= 1716.5) & (R2 >= 372.5) & (R2 <= 385.15)
    # Headland isolated wet spots & square dip (east of Taihu, west of coast sea c=1730.5)
    headland_dips = (C2 >= 1713.0) & (C2 <= 1726.0) & (R2 >= 381.0) & (R2 <= 385.15) & ((~dry_orig) | (cur < line_f32 + 240.0))
    fill_seed = (taihu_box & ((~dry_orig) | (cur < line_f32 + 260.0))) | headland_dips
    # Expand 10 px inside Taihu+headland to smooth shoreline rim without entering Yangtze river (r > 385.35)
    fill_collar = ndi.binary_dilation(fill_seed, iterations=10) & (R2 <= 385.30) & (C2 >= 1700.5) & (C2 <= 1727.0)
    fill_domain = fill_seed | fill_collar

    # Anchor dry values outside fill_seed within surrounding plain (H around ~7035-7250)
    dry_anchor = dry_orig & (~fill_seed) & (C2 >= 1698.0) & (C2 <= 1728.5) & (R2 >= 370.5) & (R2 <= 386.5)
    # Distance-based natural initialization + iterative smooth harmonic relaxation
    _, idx_near = ndi.distance_transform_edt(~dry_anchor, return_distances=True, return_indices=True)
    inpaint = raw.astype(np.float32).copy()
    inpaint[fill_seed] = raw[idx_near[0][fill_seed], idx_near[1][fill_seed]].astype(np.float32)
    # Clamp filled region strictly safely dry (>= line + 360) and smooth
    for _ in range(36):
        sm = ndi.gaussian_filter(inpaint, sigma=3.5)
        inpaint = np.where(fill_seed, np.maximum(sm, line_f32 + 380.0), inpaint)
        inpaint = np.where(fill_collar & (~fill_seed), 0.65 * inpaint + 0.35 * sm, inpaint)
        # Keep surrounding anchors untouched
        inpaint[~fill_domain] = raw[~fill_domain].astype(np.float32)
        # Ensure Yangtze river channel north of cutoff stays strictly wet!
        river_north = (~dry_orig) & (R2 > 385.25)
        inpaint[river_north] = np.minimum(inpaint[river_north], raw[river_north].astype(np.float32))

    # Feather the transition along the sealed Yangtze mouth (r=384.6..385.8) so slope into river is smooth
    w_fill = np.clip(ndi.distance_transform_edt(fill_collar) / 8.0, 0.0, 1.0)
    w_fill[fill_seed] = 1.0
    cur = cur * (1.0 - w_fill) + inpaint * w_fill
    cur[fill_seed] = np.maximum(cur[fill_seed], line_f32[fill_seed] + 340.0)

    # === 3. Smooth Shandong south coast bright cliff & protruding sand knob (DRY ONLY, coast pinned) ===
    # A) Inland protruding knob (c=1702..1720, r=451..466, Hmax~11715 -> gentle hill ~8800-9300)
    knob_dist = np.hypot((C2 - 1711.0) / 8.5, (R2 - 458.5) / 7.5)
    knob_w = np.clip(1.0 - knob_dist, 0.0, 1.0)
    knob_w = 0.5 * (1.0 - np.cos(np.pi * knob_w))
    knob_w[~dry_orig] = 0.0
    if (knob_w > 0.01).any():
        cap_k = np.where(cur > 8400.0, 8400.0 + 0.28 * (cur - 8400.0), cur)
        sm_k = ndi.gaussian_filter(cap_k, sigma=9.0)
        cur = np.where(dry_orig, cur * (1.0 - knob_w) + np.maximum(sm_k, line_f32 + 120.0) * knob_w, cur)

    # B) South coastal steep cliff (c=1692..1711, r=439.5..453.5, Hmax~12467 -> natural coastal bluff)
    cliff_dist = np.hypot((C2 - 1701.5) / 9.5, (R2 - 446.5) / 6.5)
    cliff_w = np.clip(1.0 - cliff_dist, 0.0, 1.0)
    cliff_w = 0.5 * (1.0 - np.cos(np.pi * cliff_w))
    cliff_w[~dry_orig] = 0.0
    if (cliff_w > 0.01).any():
        cap_c = np.where(cur > 8300.0, 8300.0 + 0.32 * (cur - 8300.0), cur)
        sm_c = ndi.gaussian_filter(cap_c, sigma=7.0)
        cur = np.where(dry_orig, cur * (1.0 - cliff_w) + np.maximum(sm_c, line_f32 + 120.0) * cliff_w, cur)

    # Preserve exact wet/dry everywhere except fill_seed!
    final_dry = dry_orig | fill_seed
    cur[final_dry] = np.maximum(cur[final_dry], line_f32[final_dry] + 24.0)
    cur[~final_dry] = np.minimum(cur[~final_dry], line_f32[~final_dry] - 24.0)

    # Keep 16-px perimeter of PATCH_BOX pinned to raw H so boundary never steps
    edge_pin = (C2 <= c0 + 2.0) | (C2 >= c1 - 2.0) | (R2 <= r0 + 2.0) | (R2 >= r1 - 2.0)
    cur[edge_pin] = raw[edge_pin].astype(np.float32)

    new_box = np.clip(np.rint(cur), 0, 65535).astype(np.uint16)
    new_H = H.copy()
    new_H[y0:y1, x0:x1] = new_box

    # === 4. Audit FRAG & REACH_GATE, and run one-sided upward cap + Gaussian relaxation if needed ===
    frag_before, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, H, S))
    frag_after, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, new_H, new_S))
    freg = art.frag.regression(frag_after["flags"], frag_before["flags"])
    print(f"FRAG AUDIT R5C: before={len(frag_before['flags'])}, after={len(frag_after['flags'])}, new={len(freg['new'])}, worse={len(freg['worse'])}")
    assert len(freg["new"]) == 0 and len(freg["worse"]) == 0, f"FRAG regression: {freg}"

    _, st_sources = fast.precheck.resolve_set(base_dir)
    st_start = fast.stretch.EAST * 2
    st_names, st_mat = fast.stretch.materials(st_sources, H.shape, st_start)
    rb_reach = fast.stretch.flags(H, S, st_names, st_mat, st_start)

    ppd_sub = np.repeat(np.repeat(m.s.ppd[r0:r1, c0:c1][::-1, :], 8, axis=0), 8, axis=1)
    walk_ctr = np.zeros_like(final_dry)
    nav_ctr = np.zeros_like(final_dry)
    for dy_c in range(2, 6):
        for dx_c in range(2, 6):
            walk_ctr[dy_c::8, dx_c::8] = ppd_sub[dy_c::8, dx_c::8] == 0
            nav_ctr[dy_c::8, dx_c::8] = ppd_sub[dy_c::8, dx_c::8] == 1
    walk_ctr &= final_dry
    nav_ctr &= ~final_dry

    reach_box_mask = np.zeros(raw.shape, bool)
    for reach_iter in range(6):
        ra_reach = fast.stretch.flags(new_H, new_S, st_names, st_mat, st_start)
        r_new, r_worse = fast.stretch.regressions(ra_reach, rb_reach)
        print(f"REACH GUARD R5C iter={reach_iter}: before={len(rb_reach)}, after={len(ra_reach)}, new={len(r_new)}, worse={len(r_worse)}", flush=True)
        if not r_new and not r_worse:
            break
        any_added = False
        for flg in r_new + r_worse:
            for tx, ty in flg.get("tile_points", ()):
                hx, hy = int(tx) * 4, int(ty) * 4
                rx0, rx1 = max(16, hx - x0 - 16), min(pw - 16, hx - x0 + 20)
                ry0, ry1 = max(16, hy - y0 - 16), min(ph - 16, hy - y0 + 20)
                if rx1 > rx0 and ry1 > ry0:
                    reach_box_mask[ry0:ry1, rx0:rx1] = True
                    any_added = True
        if not any_added:
            break
        if reach_iter > 0:
            reach_box_mask = ndi.binary_dilation(reach_box_mask, iterations=4) & (~edge_pin)
        ry_a, rx_a = np.nonzero(reach_box_mask)
        by0, by1 = max(0, int(ry_a.min()) - 10), min(ph, int(ry_a.max()) + 11)
        bx0, bx1 = max(0, int(rx_a.min()) - 10), min(pw, int(rx_a.max()) + 11)
        cur_r = new_box[by0:by1, bx0:bx1].astype(np.float32)
        rmask = reach_box_mask[by0:by1, bx0:bx1]
        fd_sub = final_dry[by0:by1, bx0:bx1]
        ln_sub = line_f32[by0:by1, bx0:bx1]
        wk_sub = walk_ctr[by0:by1, bx0:bx1]
        nv_sub = nav_ctr[by0:by1, bx0:bx1]
        w_r = np.clip(ndi.distance_transform_edt(rmask) / 6.0, 0.0, 1.0).astype(np.float32)
        for _ in range(8):
            min_nb = ndi.minimum_filter(cur_r, size=3)
            env_cap = np.maximum(ln_sub + 28.0, min_nb + 900.0)
            capped = np.where(fd_sub, np.minimum(cur_r, env_cap), cur_r)
            cur_r = cur_r * (1.0 - w_r) + capped * w_r
            sm = ndi.gaussian_filter(cur_r, sigma=2.0)
            cur_r = cur_r * (1.0 - 0.55 * w_r) + sm * (0.55 * w_r)
            cur_r[fd_sub] = np.maximum(cur_r[fd_sub], ln_sub[fd_sub] + 24.0)
            cur_r[~fd_sub] = np.minimum(cur_r[~fd_sub], ln_sub[~fd_sub] - 24.0)
            cur_r[wk_sub] = np.maximum(cur_r[wk_sub], ln_sub[wk_sub] + 16.0)
            cur_r[nv_sub] = np.minimum(cur_r[nv_sub], ln_sub[nv_sub] - 24.0)
        new_box[by0:by1, bx0:bx1] = np.clip(np.rint(cur_r), 0, 65535).astype(np.uint16)
        new_H[y0:y1, x0:x1] = new_box
        frag_chk, _ = art.frag.audit(m.s, (1023, 0, 2040, 880), wet=art.wet_mask(m, new_H, new_S))
        freg_chk = art.frag.regression(frag_chk["flags"], frag_before["flags"])
        assert len(freg_chk["new"]) == 0 and len(freg_chk["worse"]) == 0, f"REACH fix broke FRAG: {freg_chk}"

    ra_final = fast.stretch.flags(new_H, new_S, st_names, st_mat, st_start)
    rn_f, rw_f = fast.stretch.regressions(ra_final, rb_reach)
    assert not rn_f and not rw_f, f"Remaining REACH regressions: {len(rn_f)} new, {len(rw_f)} worse"

    # === 5. Sync main_attila_lookup.tga inside Taihu ===
    new_lkp = lkp_arr.copy()
    lh, lw = new_lkp.shape[:2]
    lx0 = int(np.floor(1701.0 * lw / 2040.0))
    lx1 = int(np.ceil(1717.0 * lw / 2040.0))
    ly0 = int(np.floor((880.0 - 385.2) * lh / 880.0))
    ly1 = int(np.ceil((880.0 - 372.5) * lh / 880.0))
    sub_lkp = new_lkp[ly0:ly1, lx0:lx1]
    water_px = sub_lkp == 255
    if water_px.any():
        # Fill water pixels with nearest non-water land value (64 = Wujun)
        land_px = sub_lkp != 255
        _, lidx = ndi.distance_transform_edt(~land_px, return_distances=True, return_indices=True)
        sub_lkp[water_px] = sub_lkp[lidx[0][water_px], lidx[1][water_px]]
        new_lkp[ly0:ly1, lx0:lx1] = sub_lkp
        print(f"LOOKUP TAIHU SYNCED: {int(water_px.sum())} px -> Wujun region")

    delta_crop = new_box.astype(np.int32) - raw.astype(np.int32)
    print(f"TERRAIN R5C: fill_seed_px={int(fill_seed.sum())}, edited_px={int((delta_crop != 0).sum())}, west_diff={int(np.count_nonzero(new_H[:, :1016*8] != H[:, :1016*8]))}")
    return new_H, new_S, delta_crop, new_lkp


def patch_tiles_r5c(
    p: Pack, l, defs, t, old_H: np.ndarray, new_H: np.ndarray, old_S: np.ndarray, new_S: np.ndarray
) -> bytes:
    names_orig, end, rec_orig, fy_o, fx_o, ww_o, hh_o, fam_o, path_o = t
    rec_cur = rec_orig.copy()
    extra_names: list[str] = []
    name_lookup = {n: i for i, n in enumerate(names_orig)}

    def asset_idx(tile_path_no_aa: str) -> int:
        full = tile_path_no_aa + "\\aa"
        if full not in name_lookup:
            assert tile_path_no_aa in defs, f"Missing tile def {tile_path_no_aa}"
            name_lookup[full] = len(names_orig) + len(extra_names)
            extra_names.append(full)
        return name_lookup[full]

    def gtile(fam_name: str, k: int) -> str:
        return f"{GROUND_PATH}{fam_name}\\{k}x{k}"

    # Pre-build wet_mask on full H/S around PATCH_BOX
    c0, c1, r0, r1 = PATCH_BOX
    y0, y1, x0, x1 = art.coast.pixels(PATCH_BOX)
    s_up = np.repeat(np.repeat(new_S[y0 // 2 : y1 // 2, x0 // 2 : x1 // 2].astype(np.int32), 2, axis=0), 2, axis=1)
    dry_patch = new_H[y0:y1, x0:x1] >= np.maximum(3522, 4 * s_up)

    def halfcell_dry_frac(gy: int, gx: int, h_hc: int = 1, w_hc: int = 1) -> float:
        py0, py1 = 4 * gy - y0, 4 * (gy + h_hc) - y0
        px0, px1 = 4 * gx - x0, 4 * (gx + w_hc) - x0
        py0c, py1c = max(0, py0), min(dry_patch.shape[0], py1)
        px0c, px1c = max(0, px0), min(dry_patch.shape[1], px1)
        if py1c <= py0c or px1c <= px0c:
            return 0.0
        return float(dry_patch[py0c:py1c, px0c:px1c].mean())

    def jiangnan_lyr6(gy: int, gx: int) -> str:
        # Smooth organic patchwork matching Jiangnan meadow around Taihu & Wujun
        v = np.sin(gx * 0.27 + gy * 0.19) + 0.6 * np.cos(gx * 0.13 - gy * 0.31)
        if gx >= 2 * 1720 and 2 * (880 - 385) <= gy <= 2 * (880 - 382):
            return "grass_03" if v > 0.2 else "mud_04"
        if v > 0.35:
            return "grass_04"
        if v > -0.25:
            return "grass_03"
        return "grass_05"

    def shandong_lyr6(gy: int, gx: int) -> str:
        c_t = gx / 2.0
        r_t = 880.0 - gy / 2.0
        v = np.sin(gx * 0.23 + gy * 0.29) + 0.5 * np.cos(gx * 0.17 - gy * 0.21)
        if r_t <= 453.0 and c_t <= 1712.0:
            # South coast cliff/meadow matches neighboring grass_06 & grass_04
            return "grass_06" if v > -0.15 else "grass_04"
        return "grass_03" if v > 0.0 else "grass_04"

    # Build grass sbank31 lookup by suffix for Shandong sand sbank31 swaps
    sbank_grass = {}
    for d in defs.values():
        if d.family == "sbank31":
            m_sfx = SHAPE_SUFFIX_RE.search(d.path)
            if not m_sfx:
                continue
            sfx = m_sfx.group(1)
            for donor in ("grass_06", "grass_04", "grass_01", "grass_03"):
                if f"1x1_{donor}_1x1_s" in d.path:
                    sbank_grass[(donor, sfx)] = d.path

    edited_map: dict[int, list] = {}
    stats = Counter()

    # === Step 1: Headland (Taihu + Wujun + Square): c=1701.5..1731.0, r=372.5..386.0 ===
    hb = (1701, 1732, 372, 387)
    ov_h = art.coast.overlap(t, hb)
    for ii in ov_h:
        ii = int(ii)
        lay = int(rec_cur["a"][ii])
        f = str(fam_o[ii])
        yi, xi, w, h = map(int, (fy_o[ii], fx_o[ii], ww_o[ii], hh_o[ii]))
        c_t = xi / 2.0
        r_t = 880.0 - (yi + h) / 2.0
        # Restrict edits strictly inside headland target box
        if not (1701.0 <= c_t < 1731.5 and 372.0 <= r_t < 386.2):
            continue
        df = halfcell_dry_frac(yi, xi, h, w)

        if lay == 3 and f == "sea":
            if df >= 0.85:
                edited_map[ii] = []
                stats["headland_del_lyr3_sea"] += 1
            elif df > 0.15 and max(w, h) > 1:
                repl = []
                for dy in range(h):
                    for dx in range(w):
                        if halfcell_dry_frac(yi + dy, xi + dx, 1, 1) < 0.85:
                            q = rec_cur[ii].copy()
                            q["s"] = asset_idx(gtile("sea", 1))
                            q["pos"] = ((yi + dy) << 16) | (xi + dx)
                            art.tiles.cull(q, new_H, yi + dy, xi + dx, 1, 1)
                            repl.append(q)
                edited_map[ii] = repl
                stats["headland_split_lyr3_sea"] += 1
            continue

        if lay == 7 and f in ("sea_coast", "swamp_01"):
            # Delete only inside Taihu basin (r <= 385.0); NEVER touch roads!
            if 1701.5 <= c_t <= 1716.5 and r_t <= 385.0 and (f == "swamp_01" or df >= 0.5):
                edited_map[ii] = []
                stats[f"taihu_del_{f}"] += 1
            continue

        if lay in GROUND_LAYERS and f == "swamp_01" and 1701.5 <= c_t < 1716.5 and 372.5 <= r_t < 385.0:
            repl = []
            for dy in range(h):
                for dx in range(w):
                    gf = "grass_01" if lay == 1 else jiangnan_lyr6(yi + dy, xi + dx)
                    q = rec_cur[ii].copy()
                    q["s"] = asset_idx(gtile(gf, 1))
                    q["pos"] = ((yi + dy) << 16) | (xi + dx)
                    q["f"] = 16
                    q["b"] = 0
                    art.tiles.cull(q, new_H, yi + dy, xi + dx, 1, 1)
                    repl.append(q)
            edited_map[ii] = repl
            stats[f"taihu_L{lay}_swamp_to_land"] += 1
            continue

        if lay in GROUND_LAYERS and f in ("sea", "water29", "lake09", "sbank31"):
            if f == "sbank31" and c_t >= 1727.0:
                continue  # leave genuine East Sea coastline on east edge untouched
            if df >= 0.85:
                repl = []
                for dy in range(h):
                    for dx in range(w):
                        gf = "grass_01" if lay == 1 else jiangnan_lyr6(yi + dy, xi + dx)
                        q = rec_cur[ii].copy()
                        q["s"] = asset_idx(gtile(gf, 1))
                        q["pos"] = ((yi + dy) << 16) | (xi + dx)
                        q["f"] = 16
                        q["b"] = 0
                        art.tiles.cull(q, new_H, yi + dy, xi + dx, 1, 1)
                        repl.append(q)
                edited_map[ii] = repl
                stats[f"headland_L{lay}_water_to_land"] += 1
            elif df > 0.15 and max(w, h) > 1:
                repl = []
                for dy in range(h):
                    for dx in range(w):
                        gy, gx = yi + dy, xi + dx
                        q = rec_cur[ii].copy()
                        if halfcell_dry_frac(gy, gx, 1, 1) >= 0.85:
                            gf = "grass_01" if lay == 1 else jiangnan_lyr6(gy, gx)
                            q["s"] = asset_idx(gtile(gf, 1))
                            q["b"] = 0
                        else:
                            q["s"] = asset_idx(gtile("sea", 1))
                        q["pos"] = (gy << 16) | gx
                        q["f"] = 16
                        art.tiles.cull(q, new_H, gy, gx, 1, 1)
                        repl.append(q)
                edited_map[ii] = repl
                stats[f"headland_L{lay}_split_water"] += 1

    # Check missing L1 / L6 coverage inside dry cells of headland & Taihu (e.g. square hole c=1722..1724, r=383..384!)
    hc_y0, hc_y1 = 2 * (880 - 386), 2 * (880 - 372)
    hc_x0, hc_x1 = 2 * 1701, 2 * 1731
    cov_occ = {lay: np.zeros((hc_y1 - hc_y0, hc_x1 - hc_x0), bool) for lay in GROUND_LAYERS}
    anchor_tile = {}
    for ii in ov_h:
        ii = int(ii)
        lay = int(rec_cur["a"][ii])
        if lay not in GROUND_LAYERS:
            continue
        yi, xi, w, h = map(int, (fy_o[ii], fx_o[ii], ww_o[ii], hh_o[ii]))
        repl = edited_map.get(ii)
        if repl is None:
            anchor_tile.setdefault(lay, ii)
            for dy in range(h):
                for dx in range(w):
                    ry, rx = yi + dy - hc_y0, xi + dx - hc_x0
                    if 0 <= ry < cov_occ[lay].shape[0] and 0 <= rx < cov_occ[lay].shape[1]:
                        cov_occ[lay][ry, rx] = True
        else:
            for q in repl:
                qp = int(q["pos"])
                qy, qx = qp >> 16, qp & 0xFFFF
                ry, rx = qy - hc_y0, qx - hc_x0
                if 0 <= ry < cov_occ[lay].shape[0] and 0 <= rx < cov_occ[lay].shape[1]:
                    cov_occ[lay][ry, rx] = True

    for lay in GROUND_LAYERS:
        tpl = rec_cur[anchor_tile[lay]].copy()
        for ry in range(cov_occ[lay].shape[0]):
            gy = hc_y0 + ry
            for rx in range(cov_occ[lay].shape[1]):
                if cov_occ[lay][ry, rx]:
                    continue
                gx = hc_x0 + rx
                if halfcell_dry_frac(gy, gx, 1, 1) >= 0.5:
                    gf = "grass_01" if lay == 1 else jiangnan_lyr6(gy, gx)
                    q = tpl.copy()
                    q["s"] = asset_idx(gtile(gf, 1))
                    q["pos"] = (gy << 16) | gx
                    q["f"] = 16
                    q["b"] = 0
                    art.tiles.cull(q, new_H, gy, gx, 1, 1)
                    edited_map.setdefault(-1, []).append(q)
                    cov_occ[lay][ry, rx] = True
                    stats[f"headland_L{lay}_fill_hole"] += 1

    # === Step 2: Shandong Peninsula South Coast & Bright Mound: c=1684..1735, r=439..472 ===
    sd_box = (1684, 1735, 439, 472)
    ov_sd = art.coast.overlap(t, sd_box)
    for ii in ov_sd:
        ii = int(ii)
        if ii in edited_map:
            continue
        lay = int(rec_cur["a"][ii])
        f = str(fam_o[ii])
        p_str = str(path_o[ii])
        yi, xi, w, h = map(int, (fy_o[ii], fx_o[ii], ww_o[ii], hh_o[ii]))
        c_t = xi / 2.0
        r_t = 880.0 - (yi + h) / 2.0

        if f == "cliff_custom":
            if 1693.0 <= c_t <= 1712.0 and 440.0 <= r_t <= 456.0:
                edited_map[ii] = []
                stats["shandong_del_cliff"] += 1
            continue

        is_mud_bright = (f in ("mud_01", "mud_02") and 1695.0 <= c_t <= 1725.0 and 445.0 <= r_t <= 466.0)
        if (f.startswith("sand_") or is_mud_bright) and lay in GROUND_LAYERS:
            if lay == 1:
                cand_big = gtile("grass_01", w)
                if w == h and cand_big in defs:
                    q = rec_cur[ii].copy()
                    q["s"] = asset_idx(cand_big)
                    art.tiles.cull(q, new_H, yi, xi, w, h)
                    edited_map[ii] = [q]
                else:
                    repl = []
                    for dy in range(h):
                        for dx in range(w):
                            q = rec_cur[ii].copy()
                            q["s"] = asset_idx(gtile("grass_01", 1))
                            q["pos"] = ((yi + dy) << 16) | (xi + dx)
                            art.tiles.cull(q, new_H, yi + dy, xi + dx, 1, 1)
                            repl.append(q)
                    edited_map[ii] = repl
            else:
                repl = []
                for dy in range(h):
                    for dx in range(w):
                        gf = shandong_lyr6(yi + dy, xi + dx)
                        q = rec_cur[ii].copy()
                        q["s"] = asset_idx(gtile(gf, 1))
                        q["pos"] = ((yi + dy) << 16) | (xi + dx)
                        art.tiles.cull(q, new_H, yi + dy, xi + dx, 1, 1)
                        repl.append(q)
                edited_map[ii] = repl
            stats[f"shandong_L{lay}_{'mud' if is_mud_bright else 'sand'}_to_grass"] += 1
            continue

        if f == "sbank31" and any(k in p_str for k in ("sand_", "mud_01", "mud_02")):
            m_sfx = SHAPE_SUFFIX_RE.search(p_str)
            repl_path = None
            if m_sfx:
                sfx = m_sfx.group(1)
                for d_pref in (("grass_01",) if lay == 1 else ("grass_06", "grass_04", "grass_03", "grass_01")):
                    if (d_pref, sfx) in sbank_grass:
                        repl_path = sbank_grass[(d_pref, sfx)]
                        break
            if repl_path is None:
                repl_path = gtile("grass_01" if lay == 1 else shandong_lyr6(yi, xi), 1)
            q = rec_cur[ii].copy()
            q["s"] = asset_idx(repl_path)
            art.tiles.cull(q, new_H, yi, xi, w, h)
            edited_map[ii] = [q]
            stats[f"shandong_L{lay}_bright_sbank"] += 1

    # Splice Stage 1 tile edits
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
    mid_records = np.concatenate(splice)

    raw_tl = p.read(p.get(art.coast.LIST))
    mid_tl = make_tile_list(raw_tl, end, len(names_orig), extra_names, mid_records)
    print(f"TILE PATCH STAGE 1: {dict(sorted(stats.items()))} (records {len(rec_cur)} -> {len(mid_records)})")

    # === Step 3: Re-parse mid_tl and apply sbank31 shoreline smoothing on Yangtze-Taihu bank (c=1702..1719, r=382..388) ===
    # Also refit all hmin/hmax across modified H pixels!
    names2, end2, rec2 = parse_tile_list(mid_tl)
    fy2, fx2 = tile_rc(rec2)
    path2 = np.array([n[:-3] if n.endswith("\\aa") else n for n in names2])[rec2["s"]]
    w2 = np.array([defs[n].width if n in defs else 1 for n in path2])
    h2 = np.array([defs[n].height if n in defs else 1 for n in path2])
    fam2 = np.array([defs[n].family if n in defs else "" for n in path2])
    t2 = (names2, end2, rec2, fy2, fx2, w2, h2, fam2, path2)

    edited_map2: dict[int, list] = {}
    extra_names2: list[str] = []
    name_lookup2 = {n: i for i, n in enumerate(names2)}
    r5.apply_sbank31_box(
        p, l, defs, t2, old_H, new_H, old_S, new_S,
        (1700, 1720, 382, 388), (1701, 1719, 383, 387),
        rec2, extra_names2, name_lookup2, edited_map2,
    )

    # Height cull refit & strip obsolete sea_coast over PATCH_BOX
    h_changed = np.zeros(new_H.shape, bool)
    h_changed[y0:y1, x0:x1] = (new_H[y0:y1, x0:x1] != old_H[y0:y1, x0:x1])
    h_refit = 0
    sea_coast_stripped = 0
    ov_all = art.coast.overlap(t2, PATCH_BOX)
    for ii in ov_all:
        ii = int(ii)
        if ii in edited_map2:
            continue
        yi, xi, w, h = map(int, (fy2[ii], fx2[ii], w2[ii], h2[ii]))
        ya, yb = max(0, 4 * yi - 9), min(new_H.shape[0], 4 * (yi + h) + 9)
        xa, xb = max(0, 4 * xi - 9), min(new_H.shape[1], 4 * (xi + w) + 9)
        zone = h_changed[ya:yb, xa:xb]
        if not zone.any():
            continue
        if str(fam2[ii]) == "sea_coast":
            yp0, yp1 = max(1, 4 * yi - 2), min(new_H.shape[0] - 1, 4 * (yi + h) + 2)
            xp0, xp1 = max(1, 4 * xi - 2), min(new_H.shape[1] - 1, 4 * (xi + w) + 2)
            h_fp = new_H[yp0 - 1 : yp1 + 1, xp0 - 1 : xp1 + 1].astype(np.int32)
            max_2px = max(
                int(np.abs(h_fp[2:, 1:-1] - h_fp[:-2, 1:-1]).max()) if h_fp.shape[0] >= 3 else 0,
                int(np.abs(h_fp[1:-1, 2:] - h_fp[1:-1, :-2]).max()) if h_fp.shape[1] >= 3 else 0,
            )
            if max_2px < 2200:
                edited_map2[ii] = []
                sea_coast_stripped += 1
                continue
        if int(rec2["a"][ii]) in (1, 6, 3):
            vals = new_H[ya:yb, xa:xb][zone]
            if vals.min() / 65535.0 < float(rec2["hmin"][ii]) or vals.max() / 65535.0 > float(rec2["hmax"][ii]):
                q = rec2[ii].copy()
                art.tiles.cull(q, new_H, yi, xi, w, h)
                edited_map2[ii] = [q]
                h_refit += 1

    extra_rows2 = edited_map2.pop(-1, [])
    splice2 = []
    cur_idx2 = 0
    for i, repl in sorted(edited_map2.items()):
        splice2.append(rec2[cur_idx2:i])
        if repl:
            splice2.append(np.array(repl, dtype=rec2.dtype))
        cur_idx2 = i + 1
    splice2.append(rec2[cur_idx2:])
    if extra_rows2:
        splice2.append(np.array(extra_rows2, dtype=rec2.dtype))
    out_records = np.concatenate(splice2)
    final_tl = make_tile_list(mid_tl, end2, len(names2), extra_names2, out_records)

    # Assert West byte-identical
    _, _, rec_fin = parse_tile_list(final_tl)
    old_west = rec_orig[fx_o < 2 * 1016]
    new_west = rec_fin[tile_rc(rec_fin)[1] < 2 * 1016]
    assert old_west.tobytes() == new_west.tobytes(), "Western tile records changed!"
    print(f"TILE PATCH STAGE 2: h_refit={h_refit}, sea_coast_stripped={sea_coast_stripped}, records={len(rec_fin)}, West byte-identical")
    return final_tl


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--base-pack", type=Path, default=REL / "zz_xiyu_x_east_v8.pack")
    ap.add_argument("--out", type=Path, default=OUT / "zz_xiyu_x_east_v8_round5c.pack")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(dir=OUT, prefix=".r5c_map_") as td:
        td_path = Path(td)
        base_dir = make_r5_base_dir(td_path, args.base_pack)
        ad.SETS["r5c_base"] = base_dir
        m = ad.Map("r5c_base")
        p, l, defs, H, S = art.coast.inputs(base_dir)
        t = art.coast.tile_inventory(p, defs)

        lkp_arr = np.asarray(Image.open(io.BytesIO(p.read(p.get(LOOKUP_ENTRY))))).copy()
        new_H, new_S, delta_crop, new_lkp = compute_round5c_terrain(H, S, m, lkp_arr, base_dir)
        if args.dry_run:
            print("DRY RUN OK.")
            return

        new_tl = patch_tiles_r5c(p, l, defs, t, H, new_H, S, new_S)
        lkp_hi_b, lkp_mini_b, mini_png_b, mini_tga_b = r4.build_crisp_minimap(p, new_lkp)

        # Derived terrain over PATCH_BOX
        art.BASE = engine.BASE = base_dir
        art.ROIS = engine.ROIS = {"east_r5c": PATCH_BOX}
        delta_dir = td_path / "delta"
        delta_dir.mkdir()
        np.save(delta_dir / "height_delta.npy", delta_crop.astype(np.int32))
        frozen = np.zeros_like(H, dtype=bool)
        gg, cc_chk = engine.derived_patch(p, H, new_H, frozen, td_path / "work", delta_dir)
        print("DERIVED PATCH:", gg, cc_chk)

        merged_dir = td_path / "merged"
        merge_height_members(td_path / "empty", delta_dir, PATCH_BOX, merged_dir, base_dir)

        y0, y1, x0, x1 = art.coast.pixels(PATCH_BOX)
        ys_s = slice(y0 // 2, y1 // 2)
        xs_s = slice(x0 // 2, x1 // 2)
        new_sea_bytes = sea_member(p, [(ys_s, xs_s, new_S[ys_s, xs_s])])

        r5_pack = Pack(args.base_pack)
        replacements = {
            art.coast.LIST: new_tl,
            art.coast.TX + "lf_sea_height_map.dds": new_sea_bytes,
            art.coast.TX + "lf_height_map.dds": (merged_dir / "lf_height_map.dds").read_bytes(),
            art.coast.TX + "lf_height_map_lq.dds": (merged_dir / "lf_height_map_lq.dds").read_bytes(),
            art.coast.TX + "lf_height_map.data": (merged_dir / "lf_height_map.data").read_bytes(),
            art.coast.TX + "lf_normal.dds": (merged_dir / "lf_normal.dds").read_bytes(),
            LOOKUP_ENTRY: lkp_hi_b,
            LOOKUP_MINI_ENTRY: lkp_mini_b,
            MINI_PNG_ENTRY: mini_png_b,
            MINI_TGA_ENTRY: mini_tga_b,
        }
        cam_file = merged_dir / "camera_heightmap.png"
        if cam_file.exists():
            replacements[engine.CAMERA] = cam_file.read_bytes()

        entries = []
        for e in r5_pack.entries:
            data = replacements.get(e["name"])
            if data is None:
                data = r5_pack.read(e)
            entries.append((e["name"], data, e["ts"]))

        tmp_out = args.out.with_suffix(".pack.tmp")
        build_pack(tmp_out, entries, bitmask=r5_pack.bitmask, timestamp=r5_pack.ts)
        os.replace(tmp_out, args.out)
        print(f"WROTE {args.out} ({args.out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

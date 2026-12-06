#!/usr/bin/env python3
"""Apply two clean map-art fixes on top of the current released v18b + Jiankang pack:
1. Wujun / Kuaiji / Linhai coast (1706, 1744, 334, 389):
   - Lower elevated river S (1683 -> <=855) south of Yangtze (r <= 383.5, tapered 383.5..385.5)
     while keeping every previously wet pixel submerged (<3522).
   - Grade sheer coastal cliff drops (7200..8382 -> 683) into natural grounded slopes.
   - Refit mixed shore L1/L6 tiles with sbank31 & strip floating white sea_coast cliff decals in the graded coast.
2. East Asia roads (c >= 1023):
   - Upgrade all 12,596 East Asia 'roads_climate' L7 tiles 1-to-1 to Steam retail 'roads' (dirt road, biome=3)
     while leaving all Western (c < 1016) records 100% byte-identical.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
from collections import Counter, defaultdict
from functools import lru_cache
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
OUT = TASK / "final_polish"

WUJUN_BOX = (1706, 1744, 334, 389)

sys.path.insert(0, str(PROJ / "tools"))
sys.path.insert(0, str(TASK / "coast"))
sys.path.insert(0, str(TASK / "port/provinces"))
sys.path.insert(0, str(TASK / "coast/britain"))
sys.path.insert(0, str(TASK / "combined17"))
sys.path.insert(0, str(PROJ / "out/codex_tasks/e42_v3_artfix/out"))
sys.path.insert(0, str(PROJ / "out/codex_tasks/e15_jiangnan_water_tiles/out"))

from pack import Pack, build_pack
from stock_reach import art, engine, sea_member
from merge_heights import merge as merge_height_members
from inventory_probe import ad
from jiangnan_data import DB_NAME, parse_database, parse_tile_list, make_tile_list
from evidence import clip_for
import terrain_34u as t34

SHAPE_RE = re.compile(r"_1x1_s\d+_\d+")
GROUND_PATH = r"terrain\tiles\campaign" + "\\"
GROUND_LAYERS = (1, 6)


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


def compute_wujun_geom(p, t, H, S, m):
    """Lower ocean-coast S and grade sheer vertical coastal cliffs in WUJUN_BOX."""
    yy, xx, depth0, raw, line0 = art.coast.terrain(WUJUN_BOX, H, S)
    Y, X = np.meshgrid(yy, xx, indexing="ij")
    c_grid = X / 8.0
    r_grid = 880.0 - Y / 8.0

    y0, y1, x0, x1 = art.coast.pixels(WUJUN_BOX)
    ss = (slice(y0 // 2, y1 // 2), slice(x0 // 2, x1 // 2))
    s_old = S[ss].astype(np.float64)
    ys_s = yy[::2] // 2
    xs_s = xx[::2] // 2
    r_s = 880.0 - (ys_s[:, None] * 2.0) / 8.0
    c_s = (xs_s[None, :] * 2.0) / 8.0

    # Lower S smoothly ONLY on the open Wujun south coast (r in 365..377, c >= 1720.0)
    # and outer Kuaiji/Wujun east cape (c >= 1729.5, r in 347..381) — staying clear of Kuaiji & Linhai towns!
    wujun_south = np.clip((377.0 - r_s) / 2.0, 0.0, 1.0) * np.clip((r_s - 365.0) / 2.0, 0.0, 1.0) * np.clip((c_s - 1720.0) / 2.0, 0.0, 1.0)
    east_cape = np.clip((c_s - 1729.5) / 2.0, 0.0, 1.0) * np.clip((381.0 - r_s) / 2.0, 0.0, 1.0) * np.clip((r_s - 347.0) / 2.0, 0.0, 1.0)
    s_power = np.maximum(wujun_south, east_cape)
    s_new_f = s_old + s_power * (np.minimum(s_old, 855.0) - s_old)
    s_new = np.clip(np.rint(s_new_f), 0, 65535).astype(np.uint16)

    # Preserve exact wet/dry shoreline classification under BOTH bilinear waterline AND strict 4*S
    s_old_up = np.repeat(np.repeat(S[ss], 2, axis=0), 2, axis=1).astype(np.int32)
    line0_strict = np.maximum(3522, 4 * s_old_up)
    wet0 = (raw < line0) | (raw < line0_strict)
    dry0 = ~wet0

    names, _, rec, fy, fx, w, h, fam, _ = t
    from types import SimpleNamespace
    ar = SimpleNamespace(
        records=rec, family=fam, names=names, rows=fy, cols=fx,
        size=np.maximum(w, h), payload=lambda n: p.read(p.get(n)),
    )
    ar.overlap = lambda b: np.isin(np.arange(len(rec)), art.coast.overlap(t, b))
    old_loads = t34.json.loads
    def _read_cores(s):
        d = old_loads(s)
        if isinstance(d, dict) and d and all(isinstance(v, dict) and "all" in v for v in d.values()):
            return {k: {"all": v.get("town", [])} for k, v in d.items()}
        return d
    t34.json.loads = _read_cores
    try:
        guarded = t34.protect(ar, WUJUN_BOX)
    finally:
        t34.json.loads = old_loads

    # Hard-protect towns, anchors, and roads cleanly with a feathered blend (NOT walk_center squares!
    # Walkable centers remain dry automatically because dry0 is preserved >= line1 + 28).
    protect_hard = guarded.copy()
    for name, (q, r) in list(m.towns.items()) + list(m.s.anchors.items()):
        if WUJUN_BOX[0] - 2 <= q <= WUJUN_BOX[1] + 2 and WUJUN_BOX[2] - 2 <= r <= WUJUN_BOX[3] + 2:
            protect_hard |= np.hypot(c_grid - (q + 0.5), r_grid - (r + 0.5)) <= 0.85

    types = m.s.ppd
    sd = ndi.distance_transform_edt(dry0) - ndi.distance_transform_edt(wet0)

    s_new_up = np.repeat(np.repeat(s_new, 2, axis=0), 2, axis=1).astype(np.int32)
    line1 = np.maximum(3522, 4 * s_new_up)
    s_power_up = np.repeat(np.repeat(s_power, 2, axis=0), 2, axis=1)

    c0, c1, r0, r1 = WUJUN_BOX
    fade_box = (
        np.clip(np.minimum(c_grid - (c0 + 0.5), (c1 - 0.5) - c_grid) / 2.0, 0.0, 1.0)
        * np.clip(np.minimum(r_grid - (r0 + 0.5), 382.0 - r_grid) / 2.0, 0.0, 1.0)
    )
    wujun_south_h = np.clip((377.0 - r_grid) / 2.0, 0.0, 1.0) * np.clip((r_grid - 365.0) / 2.0, 0.0, 1.0) * np.clip((c_grid - 1720.0) / 2.0, 0.0, 1.0)
    east_cape_h = np.clip((c_grid - 1729.5) / 2.0, 0.0, 1.0) * np.clip((381.0 - r_grid) / 2.0, 0.0, 1.0) * np.clip((r_grid - 347.0) / 2.0, 0.0, 1.0)
    coast_region = fade_box * np.maximum(wujun_south_h, east_cape_h)
    # Wide 7px feather around protected towns/roads so grading blends gently with zero sharp edges
    prot_weight = np.clip(ndi.gaussian_filter(protect_hard.astype(np.float64), sigma=7.0) * 2.2, 0.0, 1.0)
    edit_w = coast_region * (1.0 - prot_weight)

    raw_f = raw.astype(np.float64)
    line1_f = line1.astype(np.float64)
    # Keep wet pixels strictly below line1 (both strict 4*S and lowered waterline) where S dropped or coast graded
    wet_cap_f = line1_f - 34.0

    base_f = np.where(wet0 & (s_power_up > 0.0) & (raw_f >= line1_f - 32.0), np.minimum(raw_f, line1_f - 40.0), raw_f)

    band = np.clip((26.0 - sd) / 10.0, 0.0, 1.0) * np.clip((sd + 16.0) / 8.0, 0.0, 1.0) * edit_w
    ramp_dry = line1_f + 33.0 + np.clip(sd, 0.0, 26.0) * 145.0
    ramp_wet = line1_f - 37.0 + np.clip(sd, -20.0, 0.0) * 145.0
    target_dry = np.maximum(np.minimum(base_f, ramp_dry), line1_f + 30.0)
    target_wet = np.minimum(np.maximum(base_f, ramp_wet), line1_f - 36.0)

    target = np.where(dry0, target_dry, target_wet)
    out_f = base_f + band * (target - base_f)

    # Second smoothing pass over shoreline band ONLY inside edit_w > 0.05
    shore_band = (np.abs(sd) <= 24.0) & (edit_w > 0.05)
    out_smooth = ndi.gaussian_filter(out_f, sigma=2.4)
    out_f = np.where(shore_band, out_f + 0.80 * edit_w * (out_smooth - out_f), out_f)

    # Strict wet/dry invariance ONLY inside actively edited / S-lowered region; untouched & protected pixels stay raw_f!
    edited_any = (coast_region > 0.0) | (s_power_up > 0.0)
    out_f = np.where(dry0 & edited_any & (~protect_hard), np.maximum(out_f, line1_f + 28.0), out_f)
    out_f = np.where(wet0 & edited_any & (~protect_hard), np.minimum(out_f, wet_cap_f), out_f)
    out_f = np.where(protect_hard | (~edited_any), raw_f, out_f)

    new_box = np.clip(np.rint(out_f), 0, 65535).astype(np.uint16)

    # Restore FLEET15 (4x half-res sampling)
    s_half = s_new.astype(np.int32) * 4
    half_line1 = np.maximum(3522, s_half)
    half_line0 = np.maximum(3522, S[ss].astype(np.int32) * 4)
    orig_wet_half = raw[::2, ::2] < half_line0
    new_wet_half = new_box[::2, ::2] < half_line1
    restored_fleet = 0
    for row in range(r0 + 1, r1):
        j = 4 * (880 - row) - 2 - y0 // 2
        if j < 0 or j + 4 > orig_wet_half.shape[0]:
            continue
        for col in range(c0, c1):
            k = 4 * col - x0 // 2
            if k < 0 or k + 4 > orig_wet_half.shape[1]:
                continue
            if int(types[row, col]) not in ad.NAV:
                continue
            sl = np.s_[j : j + 4, k : k + 4]
            if int(orig_wet_half[sl].sum()) >= 5 > int(new_wet_half[sl].sum()):
                a = np.s_[2 * j : 2 * j + 8, 2 * k : 2 * k + 8]
                restore = wet0[a]
                new_box[a][restore] = np.minimum(raw[a][restore], line1[a][restore] - 32)
                new_wet_half[sl] = new_box[::2, ::2][sl] < half_line1[sl]
                restored_fleet += 1

    # Diagnostics: coastal steepness BEFORE vs AFTER (specifically in target ocean coast r=335..381)
    in_tgt = (r_grid >= 335.0) & (r_grid <= 381.0) & (c_grid >= 1708.0)
    def cliff_stats(arr, mask):
        g = np.maximum(
            np.abs(np.diff(arr.astype(np.int32), axis=0, prepend=arr[:1].astype(np.int32))),
            np.abs(np.diff(arr.astype(np.int32), axis=1, prepend=arr[:, :1].astype(np.int32))),
        )
        coast_m = in_tgt & mask & ndi.binary_dilation(~mask, iterations=8)
        return int((g[coast_m] > 600).sum()), int(g[coast_m].max()), round(float(np.percentile(g[coast_m], 95)), 1)

    st_before = cliff_stats(raw, dry0)
    st_after = cliff_stats(new_box, new_box >= line1)
    dry1 = new_box >= line1
    print(
        f"WUJUN GEOM: height_px={int((new_box!=raw).sum())}, s_px={int((s_new!=S[ss]).sum())}, "
        f"flipped_to_wet={int((dry0&~dry1).sum())}, flipped_to_dry={int((~dry0&dry1).sum())}, "
        f"fleet_restored={restored_fleet}"
    )
    print(f"  CLIFF (>600/px, max, p95): BEFORE={st_before} -> AFTER={st_after}")

    new_H = np.array(H, copy=True)
    new_H[art.coast.crop(WUJUN_BOX)] = new_box
    new_S = np.array(S, copy=True)
    new_S[ss] = s_new
    delta_crop = new_box.astype(np.int32) - raw.astype(np.int32)
    return new_H, new_S, delta_crop, ss, s_new


def patch_tiles(p, l, defs, t, old_H, new_H, new_S):
    """Apply (1) all East Asia roads_climate -> roads (biome=3) and (2) Wujun coast L1/L6 sbank31 + strip overhanging sea_coast cliffs."""
    names, end, records, fy, fx, ww, hh, fam, path = t
    stock = parse_database(art.STOCK.read(art.STOCK.get(DB_NAME)))[2]
    native_entries = {e["name"].lower() for e in art.STOCK.entries}

    lookup = {n: i for i, n in enumerate(names)}
    extra = []

    def asset_idx(tile_path_no_aa: str) -> int:
        full = tile_path_no_aa + "\\aa" if not tile_path_no_aa.endswith(("\\aa", "\\bb")) else tile_path_no_aa
        if full not in lookup:
            pdef = full.rsplit("\\", 1)[0]
            assert pdef in defs, f"Missing tile def {pdef}"
            lookup[full] = len(names) + len(extra)
            extra.append(full)
        return lookup[full]

    # Step A: Identify Wujun shore L1/L6 fixes and L7 floating sea_coast removal
    old_land, old_sea, ids = art.cover(t, defs, l, WUJUN_BOX, pitch=1)
    yy, xx, _, _, line1 = art.coast.terrain(WUJUN_BOX, new_H, new_S)
    new_box = new_H[art.coast.crop(WUJUN_BOX)]
    desired = new_box >= line1
    old_desired = old_H[art.coast.crop(WUJUN_BOX)] >= line1

    c0, c1, r0, r1 = WUJUN_BOX
    x0, y0 = 2 * c0, 2 * (880 - r1)
    alpha_loader = clip_for(l)
    shapes = defaultdict(list)
    for d in defs.values():
        if d.family != "sbank31" or not SHAPE_RE.search(d.path):
            continue
        donor = d.path.split("\\")[-1].split("_1x1_s")[0].removeprefix("1x1_")
        shapes[donor].append(d)

    @lru_cache(maxsize=None)
    def mask_for(def_path: str) -> np.ndarray:
        d = defs[def_path]
        a = alpha_loader(d.alpha)
        k = a.shape[0] // 3
        return np.asarray(Image.fromarray(a[k : 2 * k, k : 2 * k]).resize((4, 4), Image.Resampling.BILINEAR)) >= 128

    @lru_cache(maxsize=None)
    def choices_for(donor_fam: str):
        paths = [f"{GROUND_PATH}{donor_fam}\\1x1"] + [d.path for d in shapes[donor_fam]]
        clip = np.stack([np.ones((4, 4), bool)] + [mask_for(n) for n in paths[1:]])
        return [f"{GROUND_PATH}sea\\1x1"] + paths, np.concatenate([np.zeros((1, 4, 4), bool), clip])

    def best_donor(owners, layer, j, k):
        if layer == 1:
            return "grass_01"
        sample = owners[max(0, j - 16) : j + 20, max(0, k - 16) : k + 20]
        v = sample[sample >= 0]
        cnt = Counter(str(fam[x]) for x in v)
        for f, _ in cnt.most_common():
            if f.startswith(("grass", "mud", "sand")) and f"{GROUND_PATH}{f}\\1x1" in defs and shapes.get(f):
                return f
        return "grass_04"

    # Strip sea_coast decals ONLY where the graded coast is smooth (max 2-px drop < 1400) or completely submerged/inland
    remove_seacoast = set()
    inds = art.coast.overlap(t, WUJUN_BOX)
    h_box_i = new_H[art.coast.crop(WUJUN_BOX)].astype(np.int32)
    h_ys, h_xs = art.coast.crop(WUJUN_BOX)
    # Remove unused line1_interp placeholder before running
    changed_h_or_s = (new_H[art.coast.crop(WUJUN_BOX)] != old_H[art.coast.crop(WUJUN_BOX)])
    changed_cell = ndi.binary_dilation(
        changed_h_or_s.reshape(desired.shape[0] // 8, 8, desired.shape[1] // 8, 8).any((1, 3)),
        iterations=1,
    )
    for i in inds:
        if str(fam[i]) == "sea_coast":
            yi, xi, w, h = map(int, (fy[i], fx[i], ww[i], hh[i]))
            rc_c, rc_r = xi / 2.0, 880.0 - yi / 2.0
            in_graded = (365.5 <= rc_r <= 381.0 and rc_c >= 1720.0) or (347.5 <= rc_r <= 381.0 and rc_c >= 1729.5)
            if not in_graded:
                continue
            yy0, yy1 = max(0, 4 * yi - h_ys.start), min(h_box_i.shape[0], 4 * (yi + h) - h_ys.start)
            xx0, xx1 = max(0, 4 * xi - h_xs.start), min(h_box_i.shape[1], 4 * (xi + w) - h_xs.start)
            sub_h = h_box_i[yy0:yy1, xx0:xx1]
            sub_d = desired[yy0:yy1, xx0:xx1]
            if sub_h.size:
                if not sub_d.any() or sub_d.all() or (int(sub_h.max()) - int(sub_h.min()) < 1450):
                    remove_seacoast.add(int(i))

    plans = {}
    stats = Counter()
    for layer in GROUND_LAYERS:
        owners = old_land[layer]
        seas = old_sea[layer]
        for j in range(0, desired.shape[0], 4):
            gy = y0 + j // 4
            r_cell = r1 - (j + 2) / 8.0
            if not (346.5 <= r_cell <= 381.0):
                continue
            for k in range(0, desired.shape[1], 4):
                gx = x0 + k // 4
                c_cell = c0 + (k + 2) / 8.0
                if not (1719.5 <= c_cell <= 1742.5):
                    continue
                if not changed_cell[j // 8, k // 8]:
                    continue
                sl = np.s_[j : j + 4, k : k + 4]
                want = desired[sl]
                old_mask = owners[sl] >= 0
                old_sea_cell = (seas[sl] >= 0).any()
                dry_frac = float(want.mean())
                if 0.0 < dry_frac < 1.0:
                    donor = best_donor(owners, layer, j, k)
                    opts, masks = choices_for(donor)
                    score = (~masks & want).sum((1, 2)) + 1.35 * (masks & ~want).sum((1, 2))
                    best_i = int(np.argmin(score))
                    choice = opts[best_i]
                    pred = masks[best_i]
                    old_err = int(np.count_nonzero(old_mask != want))
                    new_err = int(np.count_nonzero(pred != want))
                    if old_err - new_err >= 2 or (old_sea_cell and old_mask.any()):
                        plans[(layer, gy, gx)] = choice
                        stats[f"L{layer}_sbank31"] += 1
                elif dry_frac == 0.0 and old_mask.any():
                    plans[(layer, gy, gx)] = f"{GROUND_PATH}sea\\1x1"
                    stats[f"L{layer}_to_sea"] += 1
                elif dry_frac == 1.0 and not old_mask.all() and old_sea_cell:
                    donor = best_donor(owners, layer, j, k)
                    plans[(layer, gy, gx)] = f"{GROUND_PATH}{donor}\\1x1"
                    stats[f"L{layer}_to_land"] += 1

    print("WUJUN TILE PLANS:", dict(sorted(stats.items())), "remove_sea_coast:", len(remove_seacoast))

    # Build edited dict for WUJUN_BOX L1/L6 + L7 sea_coast
    edited = {}
    cells = defaultdict(list)
    for i in inds:
        ii = int(i)
        if ii in remove_seacoast:
            edited[ii] = []
            continue
        lay = int(records["a"][ii])
        if lay not in GROUND_LAYERS:
            continue
        yi, xi, w, h = map(int, (fy[ii], fx[ii], ww[ii], hh[ii]))
        inside = {
            (lay, y, x): plans[(lay, y, x)]
            for y in range(yi, yi + h)
            for x in range(xi, xi + w)
            if (lay, y, x) in plans
        }
        if not inside:
            continue
        d = defs[path[ii]]
        if not (w == h and ((not d.mask) or set(d.mask) == {"1"} or w == 1)):
            continue
        children = []
        def keep(y, x, k):
            intersects = any((lay, j, v) in inside for j in range(y, y + k) for v in range(x, x + k))
            if not intersects:
                n = f"{GROUND_PATH}{fam[ii]}\\{k}x{k}"
                if n in defs:
                    q = records[ii].copy()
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
        edited[ii] = children

    for (lay, gy, gx), choice in sorted(plans.items()):
        originals = cells[(lay, gy, gx)]
        if originals:
            pick = max(originals)
            q = records[pick].copy()
        else:
            pick = None
            near = inds[(records["a"][inds] == lay) & (np.abs(fy[inds] - gy) < 10) & (np.abs(fx[inds] - gx) < 10)]
            anchor_i = near[np.argmin((fy[near] - gy) ** 2 + (fx[near] - gx) ** 2)]
            q = records[anchor_i].copy()
        q["s"] = asset_idx(choice)
        q["pos"] = (gy << 16) | gx
        q["f"] = 16
        if "sbank31" in choice:
            q["b"] = 3 if lay == 1 else 5
        art.tiles.cull(q, new_H, gy, gx, 1, 1)
        if pick is None:
            edited.setdefault(-1, []).append(q)
        else:
            edited[pick].append(q)

    # Widen culling bounds for untouched ground records in WUJUN_BOX where height changed
    h_changed = new_H != old_H
    for i in inds:
        ii = int(i)
        if ii in edited or int(records["a"][ii]) not in GROUND_LAYERS or str(fam[ii]).startswith("road"):
            continue
        yi, xi, w, h = map(int, (fy[ii], fx[ii], ww[ii], hh[ii]))
        ya, yb = max(0, 4 * yi - 9), min(new_H.shape[0], 4 * (yi + h) + 9)
        xa, xb = max(0, 4 * xi - 9), min(new_H.shape[1], 4 * (xi + w) + 9)
        zone = h_changed[ya:yb, xa:xb]
        if not zone.any():
            continue
        vals = new_H[ya:yb, xa:xb][zone]
        if vals.min() / 65535.0 < float(records["hmin"][ii]) or vals.max() / 65535.0 > float(records["hmax"][ii]):
            q = records[ii].copy()
            art.tiles.cull(q, new_H, yi, xi, w, h)
            edited[ii] = [q]

    # Step B: Upgrade ALL East Asia (x >= 2*1023) 'roads_climate' records -> retail 'roads' (b=3)
    road_upgrades = 0
    for i in np.flatnonzero((fx >= 2 * 1023) & (records["a"] == 7)):
        ii = int(i)
        if str(fam[ii]) != "roads_climate":
            continue
        assert ii not in edited, f"Road record {ii} unexpectedly in edited!"
        old_n = names[int(records["s"][ii])]
        new_n = old_n.replace("\\roads_climate\\", "\\roads\\")
        new_pdef = new_n.rsplit("\\", 1)[0]
        assert new_pdef in stock and new_pdef in defs and (new_n.lower() + "\\mesh.rigid_model_v2") in native_entries, new_n
        q = records[ii].copy()
        q["s"] = asset_idx(new_n)
        q["b"] = 3
        edited[ii] = [q]
        road_upgrades += 1

    print(f"EAST ROADS UPGRADED: {road_upgrades} records roads_climate -> roads (biome=3)")

    # Splice edited records
    splice = []
    cur = 0
    for i, repl in sorted(edited.items()):
        if i < 0:
            continue
        splice.append(records[cur:i])
        if repl:
            splice.append(np.array(repl, dtype=records.dtype))
        cur = i + 1
    splice.append(records[cur:])
    if -1 in edited:
        splice.append(np.array(edited[-1], dtype=records.dtype))
    out_records = np.concatenate(splice)

    raw_tl = p.read(p.get(art.coast.LIST))
    new_tl = make_tile_list(raw_tl, end, len(names), extra, out_records)

    # Verify West records (fx < 2*1016) are 100% byte-identical
    names2, _, rec2 = parse_tile_list(new_tl)
    from tiles import rc
    old_west = records[fx < 2 * 1016]
    new_west = rec2[rc(rec2)[1] < 2 * 1016]
    assert old_west.tobytes() == new_west.tobytes(), "Western tile records changed!"
    print(f"TILE_LIST: {len(records)} -> {len(rec2)} records (+{len(extra)} new strings), west byte-identical ({len(old_west)})")
    return new_tl


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", type=Path, default=OUT / "zz_xiyu_x_east_v8_round2.pack")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(dir=OUT, prefix=".r2_map_") as td:
        td_path = Path(td)
        base_dir = make_base_dir(td_path)
        ad.SETS["r2_base"] = base_dir
        m = ad.Map("r2_base")
        p, l, defs, H, S = art.coast.inputs(base_dir)
        t = art.coast.tile_inventory(p, defs)

        new_H, new_S, delta_crop, ss, s_new = compute_wujun_geom(p, t, H, S, m)
        new_tl = patch_tiles(p, l, defs, t, H, new_H, new_S)

        if args.dry_run:
            print("DRY RUN OK.")
            return

        art.BASE = engine.BASE = base_dir
        art.ROIS = engine.ROIS = {"wujun_coast": WUJUN_BOX}
        delta_dir = td_path / "delta"
        delta_dir.mkdir()
        np.save(delta_dir / "height_delta.npy", delta_crop.astype(np.int32))
        frozen = np.zeros_like(H, dtype=bool)
        gg, cc = engine.derived_patch(p, H, new_H, frozen, td_path / "work", delta_dir)
        print("DERIVED PATCH:", gg)

        merged_dir = td_path / "merged"
        merge_height_members(td_path / "empty", delta_dir, WUJUN_BOX, merged_dir, base_dir)
        sea_bytes = sea_member(p, [(ss[0], ss[1], s_new)])

        rel_pack = Pack(REL / "zz_xiyu_x_east_v8.pack")
        replacements = {
            art.coast.TX + "lf_height_map.dds": (merged_dir / "lf_height_map.dds").read_bytes(),
            art.coast.TX + "lf_height_map_lq.dds": (merged_dir / "lf_height_map_lq.dds").read_bytes(),
            art.coast.TX + "lf_height_map.data": (merged_dir / "lf_height_map.data").read_bytes(),
            art.coast.TX + "lf_normal.dds": (merged_dir / "lf_normal.dds").read_bytes(),
            art.coast.TX + "lf_sea_height_map.dds": sea_bytes,
            art.coast.LIST: new_tl,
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

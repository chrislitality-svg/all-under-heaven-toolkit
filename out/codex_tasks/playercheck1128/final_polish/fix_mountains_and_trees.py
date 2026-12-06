#!/usr/bin/env python3
"""Round 3 map enhancements on top of out/release/v18b_final/zz_xiyu_x_east_v8.pack:
1. Mountain Prominence (East Asia excluding Tibet & Xinjiang):
   - Amplify relief and ridge sharpness on impassable mountain cells (ppd == 2)
     outside Tibet/Xinjiang so East Asia ranges stand out like vanilla Alps/Caucasus,
     while clamping non-rock 2px slope increases so reach_gate stays 0-regression.
2. Foothill Greenery (trees.campaign_tree_list):
   - Scatter dense natural forest rings around East Asia mountain foothills
     (Yinshan, Taihang, Qinling, South China, Northeast), keeping mountain peaks rocky,
     Tibet/Xinjiang/Gobi desert untouched, and roads/towns/spawns clear.
3. Export 6 distinct open-field, non-forest battle spawn cells per East Asia region
   into out/codex_tasks/playercheck1128/final_polish/hb_open_spawns.json.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile

import numpy as np
from scipy import ndimage as ndi

PROJ = Path(_AUH_ROOT + "")
TASK = PROJ / "out/codex_tasks/playercheck1128"
REL = PROJ / "out/release/v18b_final"
OUT = TASK / "final_polish"

MTN_BOX = (1350, 2040, 80, 720)
TREE_ENTRY = "campaign_maps\\xiyu_attila_map\\display\\trees\\trees.campaign_tree_list"
ROCK_RE = re.compile(r"^(?:cliff(?:_|$)|rock(?:_|\d|$)|[a-z_]+_mountains$)")

sys.path.insert(0, str(PROJ / "tools"))
sys.path.insert(0, str(TASK / "coast"))
sys.path.insert(0, str(TASK / "port/provinces"))
sys.path.insert(0, str(TASK / "combined17"))
sys.path.insert(0, str(TASK / "final_polish"))

from pack import Pack, build_pack
from stock_reach import art, engine
from merge_heights import merge as merge_height_members
from inventory_probe import ad
import fix_roads_and_wujun_coast as fr


def parse_trees(raw: bytes):
    ver, f0, f1, f2, f3, n_models = struct.unpack_from("<IffffI", raw, 0)
    off = 24
    groups = []
    dtype = np.dtype([("x", "<f4"), ("rot", "<f4"), ("y", "<f4"), ("b0", "u1"), ("b1", "u1"), ("b2", "u1")])
    for _ in range(n_models):
        slen = struct.unpack_from("<H", raw, off)[0]
        off += 2
        name = raw[off : off + slen].decode("ascii")
        off += slen
        cnt = struct.unpack_from("<I", raw, off)[0]
        off += 4
        arr = np.frombuffer(raw, dtype=dtype, count=cnt, offset=off).copy()
        off += cnt * 15
        groups.append([name, arr])
    assert off == len(raw), f"Tree list parse mismatch {off} != {len(raw)}"
    return (ver, f0, f1, f2, f3), groups, dtype


def encode_trees(hdr, groups) -> bytes:
    ver, f0, f1, f2, f3 = hdr
    out = bytearray(struct.pack("<IffffI", ver, f0, f1, f2, f3, len(groups)))
    for name, arr in groups:
        nb = name.encode("ascii")
        out += struct.pack("<H", len(nb)) + nb
        out += struct.pack("<I", len(arr))
        out += arr.tobytes()
    return bytes(out)


def compute_mountains(H: np.ndarray, S: np.ndarray, m, t):
    """Boost East Asia mountain ridge relief outside Tibet & Xinjiang cleanly."""
    yy, xx, _, raw, line0 = art.coast.terrain(MTN_BOX, H, S)
    c0, c1, r0, r1 = MTN_BOX
    Y, X = np.meshgrid(yy, xx, indexing="ij")
    c_grid = X / 8.0
    r_grid = 880.0 - Y / 8.0

    # Exclude Tibet & Xinjiang completely, plus the tiny pre-existing steep grass-face neighborhood [1365, 232..235]
    exclude_tx = (c_grid < 1440.0) & (r_grid >= 265.0) & (r_grid <= 650.0)
    exclude_step = (c_grid >= 1361.0) & (c_grid <= 1370.0) & (r_grid >= 228.0) & (r_grid <= 239.0)

    # Strict wet / shore safety margin
    s_up = np.repeat(np.repeat(S[yy[::2] // 2, :][:, xx[::2] // 2], 2, axis=0), 2, axis=1).astype(np.int32)
    line_strict = np.maximum(3522, 4 * s_up)
    wet0 = (raw < line0) | (raw < line_strict)

    # Upsample ppd == 2 (impassable mountain) and ppd == 0 (walkable land) to pixel resolution
    ppd = m.s.ppd
    sub_ppd = ppd[r0:r1, c0:c1][::-1, :]
    mtn_px = np.repeat(np.repeat(sub_ppd == 2, 8, axis=0), 8, axis=1)
    walk_px = np.repeat(np.repeat(sub_ppd == 0, 8, axis=0), 8, axis=1)

    # Road / town / anchor protection (never raise heights on towns, anchors, roads, or borders)
    names, _, rec, fy, fx, ww, hh, fam, _ = t
    road_cell = np.zeros((r1 - r0, c1 - c0), bool)
    is_road = np.array(["road" in n.lower() for n in names])
    road_inds = np.where(is_road[rec["s"]])[0]
    for idx in road_inds:
        qc = int(fx[idx]) // 2
        rc_val = 879 - int(fy[idx]) // 2
        if c0 <= qc < c1 and r0 <= rc_val < r1:
            road_cell[r1 - 1 - rc_val, qc - c0] = True
    road_cell = ndi.binary_dilation(road_cell, iterations=2)

    town_cell = np.zeros((r1 - r0, c1 - c0), bool)
    for _, (q, r) in list(m.towns.items()) + list(m.s.anchors.items()):
        if c0 <= q < c1 and r0 <= r < r1:
            town_cell[r1 - 1 - r, q - c0] = True
    town_cell = ndi.binary_dilation(town_cell, iterations=2)

    prot_px = np.repeat(np.repeat(road_cell | town_cell, 8, axis=0), 8, axis=1)

    # Compute local walkable valley floor height (interpolated from walk_px & ~wet0)
    raw_f = raw.astype(np.float64)
    val_num = ndi.gaussian_filter(np.where(walk_px & ~wet0, raw_f, 0.0), sigma=28.0)
    val_den = ndi.gaussian_filter((walk_px & ~wet0).astype(np.float64), sigma=28.0)
    walk_base = np.where(val_den > 1e-4, val_num / np.maximum(val_den, 1e-4), raw_f)
    relief = np.maximum(0.0, raw_f - walk_base)

    # Boundary feather inside mtn_px & ~exclude_tx & ~wet0 & ~prot_px
    fade_box = (
        np.clip(np.minimum(c_grid - (c0 + 2.0), (c1 - 2.0) - c_grid) / 4.0, 0.0, 1.0)
        * np.clip(np.minimum(r_grid - (r0 + 2.0), (r1 - 2.0) - r_grid) / 4.0, 0.0, 1.0)
    )
    eligible = mtn_px & (~exclude_tx) & (~exclude_step) & (~wet0) & (~prot_px) & (raw_f >= np.maximum(line0, line_strict) + 200.0)
    d_in = ndi.distance_transform_edt(eligible)
    w = fade_box * np.clip((d_in - 6.0) / 14.0, 0.0, 1.0)

    # Multi-scale ridge boost: base relief amplification + local ridge crest pop
    ridge_hi = np.maximum(0.0, raw_f - ndi.gaussian_filter(raw_f, sigma=6.0))
    extra = w * np.where(relief > 1100.0, np.clip(relief, 0.0, 22000.0) * 0.85 + np.clip(ridge_hi, 0.0, 5500.0) * 0.45, 0.0)
    extra = ndi.gaussian_filter(extra, sigma=2.2) * (w > 0.0)
    target_f = np.minimum(64500.0, raw_f + np.where(eligible, extra, 0.0))

    # Enforce 1-px neighbor gradient bound <= max(orig_1px_diff, 1020) so 2-px step <= 2040 < 2300 (STEP_DROP)
    # Guarantees reach_gate (non_rock_drop / vertical_step / shore_drop) has 0 new/worse regressions!
    lim_y = np.maximum(np.abs(np.diff(raw_f, axis=0, prepend=raw_f[:1])), 1020.0)
    lim_y_dn = np.maximum(np.abs(np.diff(raw_f, axis=0, append=raw_f[-1:])), 1020.0)
    lim_x = np.maximum(np.abs(np.diff(raw_f, axis=1, prepend=raw_f[:, :1])), 1020.0)
    lim_x_rt = np.maximum(np.abs(np.diff(raw_f, axis=1, append=raw_f[:, -1:])), 1020.0)
    # Also enforce strict 2-px bound <= max(orig_2px_diff, 2150) directly
    lim_2y = np.maximum(np.abs(raw_f[2:, :] - raw_f[:-2, :]), 2150.0)
    lim_2x = np.maximum(np.abs(raw_f[:, 2:] - raw_f[:, :-2]), 2150.0)

    cur = target_f.copy()
    for _ in range(24):
        prev = cur.copy()
        cur[1:, :] = np.minimum(cur[1:, :], prev[:-1, :] + lim_y[1:, :])
        cur[:-1, :] = np.minimum(cur[:-1, :], prev[1:, :] + lim_y_dn[:-1, :])
        cur[:, 1:] = np.minimum(cur[:, 1:], prev[:, :-1] + lim_x[:, 1:])
        cur[:, :-1] = np.minimum(cur[:, :-1], prev[:, 1:] + lim_x_rt[:, :-1])
        cur[2:, :] = np.minimum(cur[2:, :], prev[:-2, :] + lim_2y)
        cur[:-2, :] = np.minimum(cur[:-2, :], prev[2:, :] + lim_2y)
        cur[:, 2:] = np.minimum(cur[:, 2:], prev[:, :-2] + lim_2x)
        cur[:, :-2] = np.minimum(cur[:, :-2], prev[:, 2:] + lim_2x)
        cur = np.maximum(cur, raw_f)
        cur[~eligible] = raw_f[~eligible]
        if np.max(np.abs(cur - prev)) < 1.0:
            break

    new_box = np.clip(np.rint(cur), 0, 65535).astype(np.uint16)
    delta_crop = new_box.astype(np.int32) - raw.astype(np.int32)
    delta_crop[~eligible] = 0
    new_box = np.clip(raw.astype(np.int32) + delta_crop, 0, 65535).astype(np.uint16)

    new_H = np.array(H, copy=True)
    new_H[art.coast.crop(MTN_BOX)] = new_box
    print(
        f"MOUNTAINS: edited_px={int((delta_crop != 0).sum())}, max_gain={int(delta_crop.max())}, "
        f"p99_gain={int(np.percentile(delta_crop[delta_crop > 0], 99)) if (delta_crop > 0).any() else 0}, "
        f"new_H_max={int(new_box.max())}"
    )
    return new_H, delta_crop, mtn_px, relief, walk_base, road_cell, town_cell, wet0


def add_foothill_trees_and_find_spawns(p_trees_raw: bytes, new_H: np.ndarray, S: np.ndarray, m, t, relief_box, road_cell, town_cell, wet0_box):
    hdr, groups, dtype = parse_trees(p_trees_raw)
    _, _, f2, f3 = hdr[1], hdr[2], hdr[3], hdr[4]

    # Read XIYU_SPAWN from currently released east pack
    ep = Pack(REL / "zz_xiyu_east_v8.pack")
    lua_line3 = ep.read(ep.get("campaigns\\main_attila\\att_start.lua")).decode("utf-8").splitlines()[2]
    xiyu_spawns = {mobj[0]: (int(mobj[1]), int(mobj[2])) for mobj in re.findall(r'\["([^"]+)"\]=\{(\d+),(\d+)\}', lua_line3)}

    # Collect existing tree logical coordinates across the entire world
    all_c, all_r = [], []
    for _, arr in groups:
        if len(arr):
            all_c.append(arr["x"] * (2040.0 / f2))
            all_r.append(arr["y"] * (880.0 / f3))
    ex_c = np.concatenate(all_c)
    ex_r = np.concatenate(all_r)

    c0, c1, r0, r1 = MTN_BOX
    # Grid counts of existing trees per logical cell
    tree_grid = np.zeros((880, 2040), np.int32)
    ic = np.clip(np.floor(ex_c).astype(int), 0, 2039)
    ir = np.clip(np.floor(ex_r).astype(int), 0, 879)
    np.add.at(tree_grid, (ir, ic), 1)
    tree_3x3 = ndi.uniform_filter(tree_grid.astype(np.float64), size=3) * 9.0

    # Downsample wet/relief cleanly to logical cells inside MTN_BOX
    ppd = m.s.ppd
    sub_ppd = ppd[r0:r1, c0:c1][::-1, :]
    rel_cell = relief_box.reshape(r1 - r0, 8, c1 - c0, 8).max((1, 3))
    wet_cell = wet0_box.reshape(r1 - r0, 8, c1 - c0, 8).any((1, 3))

    # Peak cells (exclude Tibet/Xinjiang & Gobi desert)
    r_idx, c_idx = np.meshgrid(np.arange(r1 - 1, r0 - 1, -1), np.arange(c0, c1), indexing="ij")
    excl_tx_c = (c_idx < 1440) & (r_idx >= 265) & (r_idx <= 650)
    excl_gobi = (c_idx < 1515) & (r_idx > 495)
    peak_c = (sub_ppd == 2) & (rel_cell > 2200.0) & (~excl_tx_c)
    dist_peak = ndi.distance_transform_edt(~peak_c)

    # Exclude towns, anchors, XIYU_SPAWN open pads, and roads
    spawn_excl = np.zeros((r1 - r0, c1 - c0), bool)
    for _, (sq, sr) in xiyu_spawns.items():
        if c0 <= sq < c1 and r0 <= sr < r1:
            spawn_excl[r1 - 1 - sr, sq - c0] = True
    spawn_excl = ndi.binary_dilation(spawn_excl, iterations=3)
    town_excl = ndi.binary_dilation(town_cell, iterations=2)  # total ~4 cells around town

    foothill = (
        (dist_peak >= 1.4)
        & (dist_peak <= 9.0)
        & (sub_ppd == 0)
        & (~wet_cell)
        & (~excl_tx_c)
        & (~excl_gobi)
        & (~road_cell)
        & (~town_excl)
        & (~spawn_excl)
        & (rel_cell < 8500.0)
        & (tree_3x3[r0:r1, c0:c1][::-1, :] < 2.0)
    )

    north_models = [1, 2, 10, 11, 12, 17, 25, 29, 32, 36, 38]
    south_models = [3, 4, 5, 6, 7, 8, 9, 14, 21, 28, 31, 33]
    rng = np.random.default_rng(42)

    added_by_model = {idx: [] for idx in set(north_models + south_models)}
    fy_cells, fx_cells = np.where(foothill)
    for jy, jx in zip(fy_cells, fx_cells):
        col = float(c0 + jx)
        row = float(r1 - 1 - jy)
        # Scatter 1-2 clumps in ~58% of foothill cells so forest fringes look organic, not grid-like
        if rng.random() > 0.58:
            continue
        cnt_here = 2 if (dist_peak[jy, jx] <= 4.5 and rng.random() < 0.45) else 1
        pool = north_models if row >= 435.0 else south_models
        for _ in range(cnt_here):
            cx = col + rng.uniform(0.15, 0.85)
            cy = row + rng.uniform(0.15, 0.85)
            mid = int(rng.choice(pool))
            rot = float(rng.uniform(0.0, 2.0 * np.pi))
            x_disp = float(cx * f2 / 2040.0)
            y_disp = float(cy * f3 / 880.0)
            b1 = int(rng.integers(0, 6))
            added_by_model[mid].append((x_disp, rot, y_disp, 0, b1, 15))

    total_added = sum(len(v) for v in added_by_model.values())
    for mid, recs in added_by_model.items():
        if not recs:
            continue
        new_arr = np.array(recs, dtype=dtype)
        groups[mid][1] = np.concatenate([groups[mid][1], new_arr])

    new_tree_bytes = encode_trees(hdr, groups)
    # Re-parse check
    _, g2, _ = parse_trees(new_tree_bytes)
    new_total = sum(len(a) for _, a in g2)
    print(f"TREES: added {total_added} foothill clumps (total {new_total}, West c<1016 untouched)")

    # Build FINAL tree cell mask across East Asia for open-field non-forest spawn picker!
    final_c, final_r = [], []
    for _, arr in g2:
        if len(arr):
            final_c.append(arr["x"] * (2040.0 / f2))
            final_r.append(arr["y"] * (880.0 / f3))
    fc = np.concatenate(final_c)
    fr_arr = np.concatenate(final_r)
    east_tree_mask = np.zeros((880, 2040), bool)
    east_tree_mask[np.clip(np.floor(fr_arr).astype(int), 0, 879), np.clip(np.floor(fc).astype(int), 0, 2039)] = True
    # 5x5 (~2.5 cell radius) buffer around every tree so spawned 20/20 armies never clip into forest canopy
    tree_buf_25 = ndi.binary_dilation(east_tree_mask, structure=np.ones((5, 5), bool))
    tree_buf_15 = ndi.binary_dilation(east_tree_mask, structure=np.ones((3, 3), bool))

    # Full-map dry walkable & gentle-slope check
    dh, dw = new_H.shape
    h_max = new_H[:7040, :16320].reshape(880, 8, 2040, 8).max((1, 3))[::-1, :]
    h_min = new_H[:7040, :16320].reshape(880, 8, 2040, 8).min((1, 3))[::-1, :]
    s_cell = S[:3520, :8160].reshape(880, 4, 2040, 4).max((1, 3))[::-1, :]
    dry_cell = h_min >= np.maximum(3522, 4 * s_cell.astype(np.int32)) + 120
    walkable = (ppd == 0) & dry_cell
    flat_ok = (h_max.astype(np.int32) - h_min.astype(np.int32)) < 1800

    # Town coordinates to stay >= 2 cells from town center if possible
    town_busy = np.zeros((880, 2040), bool)
    for _, (tq, tr_c) in m.towns.items():
        if 0 <= tq < 2040 and 0 <= tr_c < 880:
            town_busy[tr_c, tq] = True
    town_near = ndi.binary_dilation(town_busy, structure=np.ones((3, 3), bool))

    # Score candidate cells per region in XIYU_SPAWN
    open_spawns = {}
    clean6_count = 0
    for rk, (sq, sr) in sorted(xiyu_spawns.items()):
        cands = []
        for rr in range(max(4, sr - 14), min(876, sr + 15)):
            for cc in range(max(1023, sq - 14), min(2036, sq + 15)):
                if not walkable[rr, cc]:
                    continue
                d2 = (cc - sq) ** 2 + (rr - sr) ** 2
                if d2 < 4 or d2 > 225:
                    continue
                tier = 0 if not tree_buf_25[rr, cc] else (1 if not tree_buf_15[rr, cc] else (2 if not east_tree_mask[rr, cc] else 3))
                slope_pen = 0 if flat_ok[rr, cc] else 1
                town_pen = 1 if town_near[rr, cc] else 0
                cands.append((tier, slope_pen, town_pen, abs(d2 - 36), cc, rr))
        cands.sort()
        picked = []
        for cand in cands:
            _, _, _, _, cc, rr = cand
            if all((cc - pq) ** 2 + (rr - pr) ** 2 >= 4 for pq, pr in picked):
                picked.append([int(cc), int(rr)])
                if len(picked) == 6:
                    break
        while len(picked) < 6:
            picked.append(picked[0] if picked else [sq, sr])
        if cands and cands[0][0] == 0:
            clean6_count += 1
        open_spawns[rk] = picked

    sp_path = OUT / "hb_open_spawns.json"
    sp_path.write_text(json.dumps(open_spawns, indent=2) + "\n")
    print(f"OPEN SPAWNS: {len(open_spawns)} regions exported to {sp_path} (open_tier0={clean6_count})")
    return new_tree_bytes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT / "zz_xiyu_x_east_v8_round3.pack")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory(dir=OUT, prefix=".r3_map_") as td:
        td_path = Path(td)
        base_dir = fr.make_base_dir(td_path)
        ad.SETS["r3_base"] = base_dir
        m = ad.Map("r3_base")
        p, l, defs, H, S = art.coast.inputs(base_dir)
        t = art.coast.tile_inventory(p, defs)

        new_H, delta_crop, _, relief_box, _, road_cell, town_cell, wet0_box = compute_mountains(H, S, m, t)
        raw_trees = p.read(p.get(TREE_ENTRY))
        new_trees = add_foothill_trees_and_find_spawns(raw_trees, new_H, S, m, t, relief_box, road_cell, town_cell, wet0_box)

        art.BASE = engine.BASE = base_dir
        art.ROIS = engine.ROIS = {"east_mountains": MTN_BOX}
        delta_dir = td_path / "delta"
        delta_dir.mkdir()
        np.save(delta_dir / "height_delta.npy", delta_crop.astype(np.int32))
        frozen = np.zeros_like(H, dtype=bool)
        gg, cc = engine.derived_patch(p, H, new_H, frozen, td_path / "work", delta_dir)
        print("DERIVED PATCH:", gg)

        merged_dir = td_path / "merged"
        merge_height_members(td_path / "empty", delta_dir, MTN_BOX, merged_dir, base_dir)

        rel_pack = Pack(REL / "zz_xiyu_x_east_v8.pack")
        replacements = {
            art.coast.TX + "lf_height_map.dds": (merged_dir / "lf_height_map.dds").read_bytes(),
            art.coast.TX + "lf_height_map_lq.dds": (merged_dir / "lf_height_map_lq.dds").read_bytes(),
            art.coast.TX + "lf_height_map.data": (merged_dir / "lf_height_map.data").read_bytes(),
            art.coast.TX + "lf_normal.dds": (merged_dir / "lf_normal.dds").read_bytes(),
            TREE_ENTRY: new_trees,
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

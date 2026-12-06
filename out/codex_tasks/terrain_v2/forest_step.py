#!/usr/bin/env python3
"""terrain_v2 forest step: regenerate the East Asia tree table on the final heights and water (WM Round-8 recipe).

usage: forest_step.py BASE.pack OUT.pack [--report R.json] [--target 46.3]

Order: heights (cliff-claude) -> water/banks/fords (coast-steps) -> ... -> THIS STEP -> ground_step -> sea -> re-ground.
Only trees.campaign_tree_list changes. Rules (control brief 12-03, MAP_STYLE_V2, WM rules 6 and 8):
  * scope: hex col >= ~1400 (noisy border +-6 hex). Inside it every non-grass tree is regenerated; northern_grass tufts
    are kept where they pass the clearances. Hex 940-1400 keeps its trees except those breaking the clearances.
    West of hex 940: records byte-identical.
  * broadleaf clumps in the lowlands south of the Great Wall, conifers above the tree line and in the north-east/taiga;
  * density: non-grass trees per 1000 land tile cells = vanilla main (46.3 = 61.7 x (1 - 0.249 grass));
  * clumps with glades and feathered edges (1-3 clumps per hex by depth);
  * no tree within 3.1 hex of a settlement main slot, 1.35 of other slots, 1.55 of a road stroke, on water pixels,
    on river decals, within 0.75 hex of the Great Wall / walls, 1.0 of resource props, 0.6 of town props.
  * no tree in the Mogao grotto zone (k48 footprint + 1.5 hex apron south of the face; mogao_clear.json, control 12-03).
Deterministic: the same BASE gives the same OUT bytes (fixed seed, no clock)."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from look_common import *  # noqa: F401,F403
from forest_recipe_v2 import Fields, Settings, build_forest, region_offsets, _blend  # noqa: E402

VAN_NONGRASS_PER_1K = 46.3      # whole vanilla main map (deserts included): reported, not used for placement
# per-biome targets, non-grass trees per 1000 land tile cells, from vanilla main windows (vanilla_biomes.json):
#   gaul 123, balkans 93, italy 87, anatolia 120 -> monsoon 100; germania 119, caucasus 108 -> north-east 110;
#   taiga_russia 91, scandinavia 83, taiga_baltic 112 -> taiga 90; steppe 34, iran plateau 37 -> steppe/arid 32;
#   high plateau above the tree line -> 4 (desert 0.5)
#   Japan and south/central Korea are mostly forested hills but our heights there are low: own regions at balkans/italy 93
REGIONS = {1: ("monsoon", 100.0), 2: ("north_east", 110.0), 3: ("taiga", 90.0), 4: ("steppe_arid", 32.0), 5: ("highland", 4.0),
           6: ("japan", 93.0), 7: ("korea", 93.0)}
WM_Q = HERE / "wm_land_q101.json"
FAM_POOLS = {"light": ("light",), "medium": ("medium",), "dense": ("dense",),
             "warm": ("mediterranean_medium", "mediterranean_dense"),
             "conifer": ("spruce_dense",), "mixed": ("light_spruce_deciduous_mix",)}
GRASS = ("northern_grass",)
KEEP_OUT = (("xiyu_gw", 0.75), ("walls", 0.75), ("resources", 1.0), ("prop", 0.6))


def hex_fields(xm):
    hq = xm.hq[:8 * HR, :8 * HC]
    h = hq.reshape(HR, 8, HC, 8).mean((1, 3), dtype=np.float32)[::-1]
    wet_px = xm.wet_px()
    wet_cell = wet_px.reshape(HR, 8, HC, 8).any((1, 3))[::-1]
    lon, lat = hex_lonlat()
    return h, wet_px, wet_cell, lon, lat


def scope_mask():
    yy, xx = np.indices((HR, HC))
    n = smooth_noise((HR, HC), 12, 7) * 6
    return (xx + n) >= EA_HEX


def land_tile_cells(wet_px, hx0):
    """Land tile cells (4x4 px, any dry px counts as dry share) east of hex hx0: the WM region.py measure."""
    w = wet_px[:, 8 * hx0:]
    return float((~w).sum() / 16.0)


def tree_points(xm):
    """All tree records as rows: model index, record index, hex x, hex y (south-up)."""
    out = []
    for mi, (_, r) in enumerate(xm.trees):
        if len(r):
            hx, hy = xm.coords.tree_to_hex(xm.tree_header, r["x"], r["z"])
            out.append(np.column_stack((np.full(len(r), mi), np.arange(len(r)), hx, hy)))
    return np.concatenate(out)


def clear_violations(P, wet_px, river_hex, road_xy, town_xy, slot_xy, keep_xy, keep_r, st):
    """Boolean per point: True = breaks a clearance or stands on water/river."""
    from scipy.spatial import cKDTree
    xy = P[:, 2:4]
    bad = np.zeros(len(xy), bool)
    for pts, r in ((road_xy, st.road_clear), (town_xy, st.town_clear), (slot_xy, st.slot_clear)):
        if len(pts):
            bad |= cKDTree(pts).query(xy, workers=1)[0] <= r
    if len(keep_xy):
        d, i = cKDTree(keep_xy).query(xy, workers=1)
        bad |= d <= keep_r[i]
    px = np.clip((xy[:, 0] * 8).astype(int), 0, 8 * HC - 1)
    py = np.clip(((HR - xy[:, 1]) * 8).astype(int), 0, 8 * HR - 1)
    bad |= wet_px[py, px]
    hx = np.clip(xy[:, 0].astype(int), 0, HC - 1)
    hy = np.clip(xy[:, 1].astype(int), 0, HR - 1)
    bad |= river_hex[hy, hx]
    return bad


def run(base, out, report=None, target=VAN_NONGRASS_PER_1K, density=1.0):
    st = Settings()
    xm = XMap(base)
    log(f"read {Path(base).name}")
    h_raw, wet_px, wet_cell, lon, lat = hex_fields(xm)
    q = json.loads(WM_Q.read_text())["q"]
    scope = scope_mask()
    ours = h_raw[scope & ~wet_cell]
    src = np.percentile(ours, np.linspace(0, 100, 101))
    src = np.maximum.accumulate(src + np.arange(101) * 1e-3)
    height = np.interp(h_raw, src, q).astype(np.float32)
    slope = (np.hypot(*np.gradient(ndi.gaussian_filter(height, 0.85))) / 8).astype(np.float32)
    F = Fields(height, slope, wet_cell, lon, lat)

    river_tile = xm.layer_cover(7, RIVER_FAMS)
    river_hex = river_tile[:2 * HR].reshape(HR, 2, HC, 2).any((1, 3))[::-1]
    road_xy, road_line = xm.road_points()
    town_xy, slot_xy = xm.settlements()
    mk_xy, mk_name = xm.marker_points()
    keep_xy, keep_r = [], []
    for key, r in KEEP_OUT:
        sel = np.array([isinstance(n, str) and len(n.replace("/", "\\").split("\\")) > 1
                        and n.replace("/", "\\").split("\\")[-2] == key for n in mk_name], bool)
        keep_xy.append(mk_xy[sel]); keep_r.append(np.full(sel.sum(), r))
    mg = json.loads((Path(__file__).with_name("mogao_clear.json")).read_text())
    keep_xy.append(np.array(mg["points"], float)); keep_r.append(np.full(len(mg["points"]), mg["radius_hex"]))
    keep_xy, keep_r = np.concatenate(keep_xy), np.concatenate(keep_r)
    log(f"roads {len(road_xy)} stroke cells, settlements {len(town_xy)} + {len(slot_xy)} slots, keep-out props {len(keep_xy)}, "
        f"river hexes {int(river_hex.sum())}")

    eligible = scope & ~river_hex
    dry_share = (~wet_px).reshape(HR, 8, HC, 8).mean((1, 3))[::-1]
    land_tc_hex = dry_share * 4
    land_tc = float(land_tc_hex[scope].sum())
    score0, ok, aux = build_forest(F, eligible=eligible, road_xy=road_xy, town_xy=town_xy, slot_xy=slot_xy,
                                   settings=st, count_only=True)
    region = np.zeros((HR, HC), np.int8)
    steppe = ((lat > 41.2) & (lon < 118.2)) | ((lon < 103.5) & (lat > 34.5))
    region[scope] = 1
    region[scope & (aux["north"] > 0.5)] = 2
    region[scope & (lon < 104.5) & (height > st.treeline_start)] = 5
    region[scope & ((aux["arid"] > 0.5) | steppe) & (region != 5)] = 4
    region[scope & (aux["taiga"] > 0.5)] = 3
    region[scope & (region == 1) & (lon >= 129.6)] = 6
    region[scope & (region == 1) & (lon >= 124.6) & (lon < 129.6) & (lat < 38.6)] = 7
    target_trees = {r: density * t * float(land_tc_hex[scope & (region == r)].sum()) / 1000.0 for r, (_, t) in REGIONS.items()}
    log("region targets: " + ", ".join(f"{REGIONS[r][0]} {target_trees[r]:.0f}" for r in REGIONS))
    want = {r: target_trees[r] / 1.13 / 0.85 for r in REGIONS}
    for it in range(5):
        off = region_offsets(score0, ok, region, want)
        field = np.zeros((HR, HC), np.float32)
        for r, v in off.items():
            field[region == r] = v
        field = ndi.gaussian_filter(field, 4.0)
        pts, style, forest, Z, diag = build_forest(F, eligible=eligible, road_xy=road_xy, town_xy=town_xy,
                                                   slot_xy=slot_xy, settings=st, offset_field=field)
        preg = region[np.clip(pts[:, 1].astype(int), 0, HR - 1), np.clip(pts[:, 0].astype(int), 0, HC - 1)]
        got = {r: int((preg == r).sum()) for r in REGIONS}
        log(f"pass {it}: " + ", ".join(f"{REGIONS[r][0]} {got[r]}/{target_trees[r]:.0f} (off {off[r]:+.2f})" for r in REGIONS))
        if all(abs(got[r] - target_trees[r]) <= max(0.04 * target_trees[r], 30) for r in REGIONS):
            break
        for r in REGIONS:
            want[r] *= (target_trees[r] / max(got[r], 1)) ** 0.9
    diag["region_offsets"] = {REGIONS[r][0]: round(v, 3) for r, v in off.items()}
    diag["region_trees"] = {REGIONS[r][0]: (got[r], round(target_trees[r])) for r in REGIONS}
    diag["region_land_tc"] = {REGIONS[r][0]: round(float(land_tc_hex[scope & (region == r)].sum())) for r in REGIONS}
    # build records ------------------------------------------------------------------------------------------
    a, b = tree_ground_line(xm)
    rng = np.random.default_rng(st.seed + 1)
    names = [n for n, _ in xm.trees]
    fam = np.array([tree_family(n) for n in names])
    pools = {k: np.flatnonzero(np.isin(fam, v)) for k, v in FAM_POOLS.items()}
    missing = [k for k, v in pools.items() if not len(v)]
    if missing:
        raise SystemExit(f"tree table lacks model families {missing}")
    mid = np.empty(len(pts), int)
    for k, pool in pools.items():
        sel = style == k
        mid[sel] = rng.choice(pool, int(sel.sum()))
    tx, tz = xm.coords.hex_to_tree(xm.tree_header, pts[:, 0], pts[:, 1])
    px = np.clip((pts[:, 0] * 8).astype(int), 0, 8 * HC - 1)
    py = np.clip(((HR - pts[:, 1]) * 8).astype(int), 0, 8 * HR - 1)
    new = np.zeros(len(pts), TREE)
    new["x"], new["z"] = tx, tz
    new["y"] = (a * xm.hq[py, px].astype(float) + b).astype(np.float32)
    attrs = np.zeros((len(pts), 3), np.uint8)
    attrs[:, 1] = rng.integers(0, 6, len(pts))
    attrs[:, 2] = 15
    new["attrs"] = attrs.view("V3").ravel()

    # old records: decide keep / drop ------------------------------------------------------------------------
    P = tree_points(xm)
    in_scope = scope[np.clip(P[:, 3].astype(int), 0, HR - 1), np.clip(P[:, 2].astype(int), 0, HC - 1)]
    east = P[:, 2] >= WEST_HEX
    is_grass = np.isin(fam[P[:, 0].astype(int)], GRASS)
    bad = clear_violations(P, wet_px, river_hex, road_xy, town_xy, slot_xy, keep_xy, keep_r, st)
    drop = east & ((in_scope & ~is_grass) | bad)
    # new records breaking a clearance (jitter onto water pixel, prop keep-out) are dropped too
    Pn = np.column_stack((mid, np.zeros(len(pts)), pts))
    bad_new = clear_violations(Pn, wet_px, river_hex, road_xy, town_xy, slot_xy, keep_xy, keep_r, st)
    log(f"old trees: {len(P)}; dropped {int(drop.sum())} (in-scope non-grass {int((east & in_scope & ~is_grass).sum())}, "
        f"clearance breaks {int((east & bad).sum())}); new {len(pts)}, of which {int(bad_new.sum())} dropped at the clearance check")
    keep_new = ~bad_new
    models = []
    regrounded = 0
    for mi, (n, r) in enumerate(xm.trees):
        rows = P[:, 0] == mi
        keep_old = np.array(r[~drop[rows]], TREE) if len(r) else np.asarray(r, TREE)
        if len(keep_old):
            # every kept east tree goes onto the ground line at this pack's heights (mapcheck D5b: floating > +1.5)
            hx, hy = xm.coords.tree_to_hex(xm.tree_header, keep_old["x"], keep_old["z"])
            ea = hx >= WEST_HEX
            if ea.any():
                kx = np.clip((hx[ea] * 8).astype(int), 0, 8 * HC - 1)
                ky = np.clip(((HR - hy[ea]) * 8).astype(int), 0, 8 * HR - 1)
                keep_old["y"][ea] = (a * xm.hq[ky, kx].astype(float) + b).astype(np.float32)
                regrounded += int(ea.sum())
        add = new[keep_new & (mid == mi)]
        models.append((n, np.concatenate([np.asarray(keep_old, TREE), add]) if len(add) else np.asarray(keep_old, TREE)))
    raw = encode_trees(xm.tree_header, models)
    sha = write_pack(base, out, {TREE_LIST: raw})
    log(f"wrote {out} sha256 {sha[:8]}; re-grounded {regrounded} kept east trees")

    # report ------------------------------------------------------------------------------------------------
    kept_style = style[keep_new]
    land_tc_ea = land_tc
    fam_counts = Counter()
    for n, r in models:
        hx, hy = xm.coords.tree_to_hex(xm.tree_header, r["x"], r["z"])
        sc = scope[np.clip(hy.astype(int), 0, HR - 1), np.clip(hx.astype(int), 0, HC - 1)] & (hx >= WEST_HEX)
        fam_counts[tree_family(n)] += int(sc.sum())
    tot = sum(fam_counts.values())
    grass = sum(fam_counts[g] for g in GRASS)
    rep = dict(density_scale=density, base=str(base), base_sha256=file_sha(base), out=str(out), out_sha256=sha, settings=st.__dict__,
               scope_land_tile_cells=round(land_tc_ea), target_nongrass_per_1k=target,
               nongrass_per_1k=round(1000 * (tot - grass) / land_tc_ea, 1), all_per_1k=round(1000 * tot / land_tc_ea, 1),
               family_pct={k: round(100 * v / tot, 1) for k, v in fam_counts.most_common()},
               dark_conifer_pct=round(100 * (fam_counts["spruce_dense"] + fam_counts["light_spruce_deciduous_mix"]) / tot, 1),
               dark_conifer_pct_nongrass=round(100 * (fam_counts["spruce_dense"] + fam_counts["light_spruce_deciduous_mix"]) / max(tot - grass, 1), 1),
               new_styles=dict(Counter(kept_style.tolist())), ground_line=[a, b], diag=diag,
               dropped_old=int(drop.sum()), new_dropped_clearance=int(bad_new.sum()), regrounded_east=regrounded)
    if report:
        dump(report, rep)
        np.savez_compressed(Path(report).with_suffix(".npz"), forest=forest, region=region, scope=scope, height=height, slope=slope,
                            wet_cell=wet_cell, river_hex=river_hex, lon=lon.astype("f4"), lat=lat.astype("f4"),
                            **{f"zone_{k}": v for k, v in Z.items()})
    print(json.dumps({k: rep[k] for k in ("out_sha256", "nongrass_per_1k", "all_per_1k", "dark_conifer_pct",
                                          "dark_conifer_pct_nongrass", "family_pct")}, ensure_ascii=False))
    print("FOREST_STEP_DONE")
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--target", type=float, default=VAN_NONGRASS_PER_1K)
    ap.add_argument("--density", type=float, default=1.0, help="scale on the per-biome vanilla targets (A=1.0, B=0.7)")
    a = ap.parse_args()
    run(a.base, a.out, a.report, a.target, a.density)


if __name__ == "__main__":
    main()

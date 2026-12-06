#!/usr/bin/env python3
"""terrain_v2 look-layer gates (forest, ground, sea).

usage: gate_look.py BASE.pack CAND.pack [--json OUT.json]
Prints one line per gate and LOOK_GATES PASS / LOOK_GATES FAIL <names>.

  G1 MEMBERS   every pack member other than tree list / tile list / sea colour is byte-identical to BASE
  G2 WEST      west of hex 940: tree records (per model, as a set of 15-byte records) and tile records identical
  G3 LAYER1    layer-1 tile records identical (coverage and bytes); layers 3 and 7 identical
               (--ground: layer-1 coverage identical, family may change for the dry-bank cleanup)
  G4 CANOPY    (r8, control 12-04: canopy cover, not a tree budget; canopy = land hex with a non-grass tree within 0.6 hex,
               canopy_measure.py, vanilla measured on this pack's own west half)
               a) per biome (regions + canopy_target from forest_step's npz, --regions): canopy share within [0.8, 1.2] x target,
                  dark-conifer share of non-grass trees <= the analogue's; highland <= 0.06, desert <= 0.03
               b) camera windows (radius 25 hex) vs their vanilla analogues: share of canopy in patches >= 50 hex within
                  [0.85, 1.15] x. r11: window canopy is information only -- the plains thin to vanilla (control 12-04) and
                  window totals follow how much impassable body each window holds; body / plain canopy per window are
                  reported beside the analogue's
               c) 成都: basin floor canopy <= 0.15, ring 3-12 hex outward >= 0.60 (masks from the npz)
               d) (r10, control 12-04: ragged edges and internal clearings) per forested region over the whole east,
                  canopy_edge.py: perimeter per canopy hex and internal-hole share of patches >= 50 each within
                  [0.8, 1.2] x the mean of that biome's vanilla analogue windows. Per camera window the same two
                  numbers are reported for information only: a 50 x 50 window holds a handful of clearings, so they
                  swing 0.03-0.09 between seeds (vanilla's own windows of one biome spread 0.05-0.16)
               e) (r10 range flank) land 1-4 hex from impassable bodies (npz flank_body / flank_dist) in forested regions:
                  canopy within [0.8, 1.2] x the vanilla flank mean (Alps / Caucasus / Pyrenees 0.54, work/flank_measure.py),
                  falling with distance (1 hex > 4 hex), share of flank canopy in patches >= 50 >= 0.85
               g) (r11 plains, control 12-04) per forested region, bodies = npz body (impassable >= 20 hex), distance
                  body_dist: plain canopy 6-15 hex <= 1.3 x PLAIN_T and > 15 hex <= 1.3 x its band target (vanilla
                  Sirmium / Lugdunum / Po and the west strips 0.05-0.09 / 0.02-0.05); body canopy >= 3 x the 6-15 band
                  (ranges stand out against the lowlands; vanilla windows 4-100 x)
               trees per 1000 land tile cells kept for information only
  G5 CLEAR     East Asia trees: on water px, on river decals, < 1.5 hex from a road stroke, < 3 hex from a main slot = 0
               (vanilla main measured the same way, for reference)
  G6 TILEDB    tiledb_gate11 on a set dir {CAND, east_v8 release, lakes09}
  G7 PACKTYPE  tools/pack_type_gate.py"""
from __future__ import annotations

import argparse
import re
from collections import Counter
from pathlib import Path
import subprocess
import sys
import tempfile
import os

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from look_common import *  # noqa: F401,F403

CHANGEABLE = {norm(TREE_LIST), norm(TILE_LIST), norm(SEA_DDS)}
DARK = ("spruce_dense", "light_spruce_deciduous_mix")
GRASS = ("northern_grass",)
EAST_REL = ROOT / "out/release/v18b_final/zz_xiyu_east_v8.pack"
LAKES = C / "playercheck1128/control/candidate18/zz_xiyu_y_lakes09.pack"
PY = ROOT / "out/build/east_geo/.pyenv/bin/python3"


def members(path):
    from pack import Pack
    pk = Pack(str(path))
    out = {}
    for e in pk.entries:
        out[norm(e["name"])] = (e["size"], e)
    return pk, out


def g_members(base, cand):
    pb, mb = members(base)
    pc, mc = members(cand)
    bad = []
    if set(mb) != set(mc):
        bad.append(f"member set differs: +{sorted(set(mc) - set(mb))[:3]} -{sorted(set(mb) - set(mc))[:3]}")
    changed = []
    for k in sorted(set(mb) & set(mc)):
        if k in CHANGEABLE or re.search(r"xiyu_attila_map[\\/]snow_mask_\w+\.dds$", k, re.I):
            if pb.read(mb[k][1]) != pc.read(mc[k][1]):
                changed.append(k.split("\\")[-1])
            continue
        if mb[k][0] != mc[k][0] or pb.read(mb[k][1]) != pc.read(mc[k][1]):
            bad.append(k)
    pb.fh.close(); pc.fh.close()
    return not bad, f"changed {changed}; unexpected {bad[:5]}"


def tree_sets(xm, west):
    out = {}
    for n, r in xm.trees:
        if not len(r):
            out[n] = []
            continue
        hx, _ = xm.coords.tree_to_hex(xm.tree_header, r["x"], r["z"])
        sel = (hx < WEST_HEX) if west else (hx >= WEST_HEX)
        out[n] = sorted(v.tobytes() for v in np.asarray(r)[sel])
    return out


def g_west(xb, xc):
    tb, tc = tree_sets(xb, True), tree_sets(xc, True)
    tree_ok = all(tb.get(n, []) == tc.get(n, []) for n in set(tb) | set(tc))
    def west_tiles(x):
        k = x.kn[x.t.records["s"]]
        sel = (x.c + k) <= 2 * WEST_HEX
        rec = x.t.records[sel]
        names = np.array(x.names)[rec["s"]]
        return sorted(zip(names.tolist(), rec["pos"].tolist(), rec["f"].tolist(), rec["a"].tolist(), rec["b"].tolist(),
                          rec["hmin"].tolist(), rec["hmax"].tolist()))
    tile_ok = west_tiles(xb) == west_tiles(xc)
    return tree_ok and tile_ok, f"trees {'same' if tree_ok else 'DIFFER'}, tiles {'same' if tile_ok else 'DIFFER'}"


def g_layers(xb, xc, ground=False):
    """Layers 1/3/7 byte-identical; with ground=True (ground_step candidates) layer 1 only needs identical coverage."""
    msgs, ok = [], True
    if ground:
        fams = sorted(set(xb.famn.tolist()) | set(xc.famn.tolist()))
        cb, cc = xb.layer_cover(1, fams), xc.layer_cover(1, fams)
        same = bool((cb == cc).all())
        ok &= same
        msgs.append(f"L1 coverage {'same' if same else 'DIFFER'} ({int(cb.sum())} cells)")
    for layer in ((3, 7) if ground else (1, 3, 7)):
        def rows(x):
            rec = x.t.records[x.t.records["a"] == layer]
            names = np.array(x.names)[rec["s"]]
            return sorted(zip(names.tolist(), rec["pos"].tolist(), rec["f"].tolist(), rec["b"].tolist(),
                              rec["hmin"].tolist(), rec["hmax"].tolist()))
        same = rows(xb) == rows(xc)
        ok &= same
        msgs.append(f"L{layer} {'same' if same else 'DIFFER'}")
    return ok, ", ".join(msgs)


def tree_stats(trees, header, to_hex, wet_px, hr, hc, x0_hex):
    """Counts per family east of x0_hex and land tile cells there (same measure for both maps)."""
    fam = Counter()
    pts = []
    for n, r in trees:
        if not len(r):
            continue
        hx, hy = to_hex(header, r["x"], r["z"])
        sel = hx >= x0_hex
        fam[tree_family(n)] += int(sel.sum())
        pts.append(np.column_stack((hx[sel], hy[sel], np.full(sel.sum(), len(pts)))))
    land = float((~wet_px[:, 8 * x0_hex:]).sum() / 16.0)
    tot = sum(fam.values())
    grass = sum(fam[g] for g in GRASS)
    dark = sum(fam[g] for g in DARK)
    return dict(trees=tot, land_tile_cells=round(land), all_per_1k=round(1000 * tot / land, 1),
                nongrass_per_1k=round(1000 * (tot - grass) / land, 1),
                dark_pct_all=round(100 * dark / max(tot, 1), 1), dark_pct_nongrass=round(100 * dark / max(tot - grass, 1), 1),
                family_pct={k: round(100 * v / max(tot, 1), 1) for k, v in fam.most_common()})


def vanilla_stats():
    with Packs(stock_paths()) as p:
        ca = Campaign(p, "main_attila_map")
        hq = np.array(ca.height()); sh = np.array(ca.surface())
        header, trees = ca.trees()
    hr, hc = 720, 1016
    h = hq[:8 * hr, :8 * hc]
    shu = np.repeat(np.repeat(sh[:4 * hr, :4 * hc], 2, 0), 2, 1).astype(np.int32)
    wet = (h < SEA_LEVEL_FLOOR) | (h < 4 * shu)
    def to_hex(hd, x, z):
        _, a, b, c, d = struct.unpack("<I4f", hd)
        return (np.asarray(x, float) - a) / (c - a) * hc, (np.asarray(z, float) - b) / (d - b) * hr
    return tree_stats(trees, header, to_hex, wet, hr, hc, 0)


# biome -> (vanilla analogue windows in vanilla_biomes.json, max dark %, density band applies?)
ANALOGUE = {"monsoon": (("gaul", "balkans", "italy", "anatolia"), 18.0), "north_east": (("germania", "caucasus", "taiga_baltic"), 66.0),
            "taiga": (("taiga_russia", "scandinavia", "taiga_baltic"), 100.0), "steppe_arid": (("steppe", "iran_plateau"), 69.0),
            "japan": (("balkans", "italy"), 18.0), "korea": (("balkans", "italy"), 18.0)}


# camera windows (ours q, r) -> vanilla analogue window (q, r), all in our hex grid. L03 成都 is judged on floor / ring;
# L05 高原 lies west of the forest scope (EA_HEX), its trees are not this step's
WINDOWS = (("L10 泰加", 1425, 812, 716, 800), ("L06 东北", 1815, 620, 343, 730), ("L01 洛阳", 1595, 440, 426, 605),
           ("L02 建康", 1688, 400, 147, 605), ("L07 平壤", 1789, 510, 314, 550), ("L08 庆州", 1839, 460, 374, 583),
           ("L09 奈良", 1935, 440, 327, 535))


def g_trees(xc, regions=None, density=1.0):
    from scipy.spatial import cKDTree
    from canopy_measure import measure, GROUP
    from canopy_edge import edge, region_edge, ANA
    from vanilla_biomes import VAN
    van = vanilla_stats()
    wet = xc.wet_px()
    info = dict(whole_vanilla_main=van, whole_east_asia=tree_stats(xc.trees, xc.tree_header, xc.coords.tree_to_hex, wet, HR, HC, EA_HEX))
    if regions is None:
        return False, dict(info, error="--regions NPZ needed for the per-biome gate")
    z = np.load(regions)
    region, tgt = z["region"], z["canopy_target"]
    X, Y, F = [], [], []
    for name, t in xc.trees:
        if len(t):
            hx, hy = xc.coords.tree_to_hex(xc.tree_header, t["x"], t["z"])
            X.append(hx); Y.append(hy); F += [tree_family(name)] * len(hx)
    X = np.concatenate(X); Y = np.concatenate(Y); F = np.array(F)
    land = (wet[:8 * HR, :8 * HC].reshape(HR, 8, HC, 8).mean((1, 3)) < 0.5)[::-1]
    ng = F != "northern_grass"
    t = cKDTree(np.column_stack((X[ng], Y[ng])))
    yy, xx = np.nonzero(land & (region > 0))
    d, _ = t.query(np.column_stack((xx + 0.5, yy + 0.5)), distance_upper_bound=0.6)
    can = np.zeros((HR, HC), bool); can[yy, xx] = d < 0.6
    ti = np.clip(Y[ng].astype(int), 0, HR - 1), np.clip(X[ng].astype(int), 0, HC - 1)
    treg = region[ti]; dark = np.isin(F[ng], ("spruce_dense", "light_spruce_deciduous_mix"))
    names = {1: "monsoon", 2: "north_east", 3: "taiga", 4: "steppe_arid", 5: "highland", 6: "japan", 7: "korea", 8: "desert"}
    caps = {5: 0.06, 8: 0.03}
    ok, rows = True, {}
    for r, nm in names.items():
        m = land & (region == r)
        c = float(can[m].mean()) if m.any() else 0.0
        dk = 100 * float(dark[treg == r].mean()) if (treg == r).any() else 0.0
        row = dict(land_hex=int(m.sum()), canopy=round(c, 3), dark_pct=round(dk, 1))
        if r in caps:
            row.update(max=caps[r], ok=bool(c <= caps[r]))
        else:
            dmax = ANALOGUE[nm][1]
            row.update(target=round(float(tgt[r]), 3), ratio=round(c / max(float(tgt[r]), 1e-3), 3), dark_max=dmax)
            row["ok"] = bool(0.8 <= c / max(float(tgt[r]), 1e-3) <= 1.2 and dk <= dmax)
        ok &= row["ok"]
        rows[nm] = row
    info["biomes"] = rows
    wins = {}
    for nm, q, r, vq, vr in WINDOWS:
        a = measure(X, Y, F, land, q, r); b = measure(X, Y, F, land, vq, vr)
        rc = a["canopy"] / max(b["canopy"], 1e-3)
        rp = a.get("share_in_ge50", 0) / max(b.get("share_in_ge50", 0), 1e-3)
        ea = edge(X, Y, F, land, q, r); eb = edge(X, Y, F, land, vq, vr)
        e_ok = all(0.8 <= ea[k] / max(eb[k], 1e-3) <= 1.2 or abs(ea[k] - eb[k]) <= 0.03 for k in ("perim", "holes"))
        w_ok = bool(0.85 <= rp <= 1.15)
        wins[nm] = dict(canopy=[a["canopy"], b["canopy"], round(rc, 2)], in_ge50=[a.get("share_in_ge50", 0), b.get("share_in_ge50", 0), round(rp, 2)],
                        largest=[a.get("largest_share", 0), b.get("largest_share", 0)], nn=[a.get("nn_median", 0), b.get("nn_median", 0)],
                        block=[a.get("species_block", 0), b.get("species_block", 0)],
                        perim=[ea["perim"], eb["perim"], round(ea["perim"] / max(eb["perim"], 1e-3), 2)],
                        holes=[ea["holes"], eb["holes"]], edge_info_within_20pct=bool(e_ok), ok=w_ok)
        ok &= w_ok
    info["windows"] = wins
    redge = {}
    for r_, wins_ in ANA.items():
        p_, h_ = region_edge(can, land, region == r_)
        vs = [edge(X, Y, F, land, q, rr + 160) for b_ in wins_ for q, rr in VAN[b_]]
        vp = float(np.mean([v["perim"] for v in vs])); vh = float(np.mean([v["holes"] for v in vs]))
        r_ok = bool(0.8 <= p_ / vp <= 1.2 and 0.8 <= h_ / max(vh, 1e-3) <= 1.2)
        redge[names[r_]] = dict(perim=[round(p_, 3), round(vp, 3), round(p_ / vp, 2)], holes=[round(h_, 3), round(vh, 3), round(h_ / max(vh, 1e-3), 2)], ok=r_ok)
        ok &= r_ok
    info["region_edge"] = redge
    fl, ring = z["basin_floor_mask"], z["basin_ring"]
    yy, xx = np.nonzero(fl | ring)
    d, _ = t.query(np.column_stack((xx + 0.5, yy + 0.5)), distance_upper_bound=0.6)
    cc = np.zeros((HR, HC), bool); cc[yy, xx] = d < 0.6
    fc, rc_ = float(cc[fl & land].mean()), float(cc[ring].mean())
    info["chengdu"] = dict(floor_canopy=round(fc, 3), ring_canopy=round(rc_, 3), floor_hex=int((fl & land).sum()), ring_hex=int(ring.sum()),
                           ok=bool(fc <= 0.15 and rc_ >= 0.60))
    ok &= info["chengdu"]["ok"]
    fb, fd = z["flank_body"], z["flank_dist"]
    fz = land & ~fb & (fd >= 1) & (fd <= 4) & np.isin(region, (1, 2, 3, 6, 7))
    yy, xx = np.nonzero(land & (region > 0))
    canf = can
    labf, _n = ndi.label(canf, structure=np.ones((3, 3)))
    szf = np.bincount(labf.ravel()); bigf = szf >= 50; bigf[0] = False
    byd = {int(k): round(float(canf[fz & (fd == k)].mean()), 3) for k in (1, 2, 3, 4) if (fz & (fd == k)).any()}
    fc_ = float(canf[fz].mean()) if fz.any() else 0.0
    fbig = float(bigf[labf][fz & canf].mean()) if (fz & canf).any() else 0.0
    VAN_FLANK = 0.54
    f_ok = bool(0.8 <= fc_ / VAN_FLANK <= 1.2 and byd.get(1, 0) > byd.get(4, 1) and fbig >= 0.85)
    info["flank"] = dict(hex=int(fz.sum()), canopy=round(fc_, 3), vanilla=VAN_FLANK, by_dist=byd, in_ge50=round(fbig, 3), ok=f_ok)
    ok &= f_ok
    if "body" in z.files:
        bm, bd = z["body"].astype(bool), z["body_dist"].astype(np.float32)
        PT = {1: (0.18, 0.07, 0.04), 2: (0.48, 0.36, 0.30), 3: (0.52, 0.36, 0.32), 6: (0.30, 0.07, 0.04), 7: (0.18, 0.07, 0.04)}
        prow, p_ok = {}, True
        for r_, tt in PT.items():
            m = land & (region == r_)
            fl4 = (fd >= 1) & (fd <= 4)
            vals = {}
            for nm_, s_ in (("body", m & bm), ("0-6", m & ~bm & ~fl4 & (bd <= 6)), ("6-15", m & ~bm & ~fl4 & (bd > 6) & (bd <= 15)),
                            (">15", m & ~bm & ~fl4 & (bd > 15))):
                s_ = s_ & ~ring   # 成都 ring: control's forced wooded rim (c), not a plain
                vals[nm_] = [round(float(can[s_].mean()), 3) if s_.sum() >= 30 else None, int(s_.sum())]
            b_, p1, p2 = vals["body"][0], vals["6-15"][0], vals[">15"][0]
            if r_ in (2, 3):
                # r12 (M3 r13 verdict): north_east / taiga plains stay wooded near r12 -- not bald, not above r12
                r_ok = (p1 is None or 0.7 * tt[1] <= p1 <= 1.3 * tt[1])
            else:
                r_ok = (p1 is None or p1 <= 1.3 * tt[1]) and (p2 is None or p2 <= 1.3 * tt[2]) and \
                       (b_ is None or p1 is None or b_ >= 3 * max(p1, 0.01))
            prow[names[r_]] = dict(vals, target=list(tt), ok=bool(r_ok))
            p_ok &= bool(r_ok)
        info["plains"] = dict(regions=prow, ok=p_ok)
        ok &= p_ok
    else:
        info["plains"] = dict(ok=False, error="npz has no body mask (forest_step_r11 needed)")
        ok = False
    return ok, info


def g_clear(xc):
    from scipy.spatial import cKDTree
    wet = xc.wet_px()
    river_tile = xc.layer_cover(7, RIVER_FAMS)
    river_hex = river_tile[:2 * HR].reshape(HR, 2, HC, 2).any((1, 3))[::-1]
    road_xy, _ = xc.road_points()
    town_xy, _ = xc.settlements()
    P = []
    for n, r in xc.trees:
        if len(r):
            hx, hy = xc.coords.tree_to_hex(xc.tree_header, r["x"], r["z"])
            sel = hx >= EA_HEX
            P.append(np.column_stack((hx[sel], hy[sel])))
    P = np.concatenate(P)
    px = np.clip((P[:, 0] * 8).astype(int), 0, 8 * HC - 1)
    py = np.clip(((HR - P[:, 1]) * 8).astype(int), 0, 8 * HR - 1)
    on_water = int(wet[py, px].sum())
    on_river = int(river_hex[np.clip(P[:, 1].astype(int), 0, HR - 1), np.clip(P[:, 0].astype(int), 0, HC - 1)].sum())
    d_road = cKDTree(road_xy).query(P, workers=1)[0]
    d_town = cKDTree(town_xy).query(P, workers=1)[0]
    res = dict(trees=len(P), on_water=on_water, on_river_decal=on_river, road_lt_1_5=int((d_road < 1.5).sum()),
               town_lt_3=int((d_town < 3.0).sum()))
    ok = res["on_water"] == 0 and res["on_river_decal"] == 0 and res["road_lt_1_5"] == 0 and res["town_lt_3"] == 0
    return ok, res


def g_tiledb(cand):
    with tempfile.TemporaryDirectory(prefix="lookset_") as d:
        # tiledb_gate11 opens the candidate by its release name, so a test pack (fw.pack) is linked under that name
        for src, nm in ((cand, "zz_xiyu_x_east_v8.pack"), (EAST_REL, Path(EAST_REL).name), (LAKES, Path(LAKES).name)):
            os.symlink(Path(src).resolve(), os.path.join(d, nm))
        r = subprocess.run([str(PY), "-B", str(ROOT / "out/build/east_geo_r6/w23/map11/tiledb_gate11.py"), d],
                           capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    return "TILEDB_GATE PASS" in r.stdout, last


def g_packtype(cand):
    r = subprocess.run(["/usr/bin/python3", str(ROOT / "tools/pack_type_gate.py"), str(cand)], capture_output=True, text=True)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    return r.returncode == 0, last


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("cand", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--regions", type=Path, help="forest_step report npz (region raster)")
    ap.add_argument("--density", type=float, default=1.0)
    ap.add_argument("--ground", action="store_true", help="ground_step candidate: layer 1 coverage only")
    a = ap.parse_args()
    xb, xc = XMap(a.base), XMap(a.cand)
    res, fails = {}, []
    for name, fn in (("G1_MEMBERS", lambda: g_members(a.base, a.cand)), ("G2_WEST", lambda: g_west(xb, xc)),
                     ("G3_LAYERS", lambda: g_layers(xb, xc, a.ground)), ("G4_TREES", lambda: g_trees(xc, a.regions, a.density)),
                     ("G5_CLEAR", lambda: g_clear(xc)), ("G6_TILEDB", lambda: g_tiledb(a.cand)),
                     ("G7_PACKTYPE", lambda: g_packtype(a.cand))):
        ok, info = fn()
        res[name] = dict(ok=bool(ok), info=info)
        if not ok:
            fails.append(name)
        print(f"{name} {'PASS' if ok else 'FAIL'} {json.dumps(info, ensure_ascii=False, default=str)}", flush=True)
    # base reference for G4/G5
    okb, infob = g_clear(xb)
    res["G5_CLEAR_base_reference"] = infob
    print(f"G5 base reference {json.dumps(infob)}")
    res["G4_TREES_base_reference"] = tree_stats(xb.trees, xb.tree_header, xb.coords.tree_to_hex, xb.wet_px(), HR, HC, EA_HEX)
    print(f"G4 base reference {json.dumps(res['G4_TREES_base_reference'], ensure_ascii=False)}")
    if a.json:
        dump(a.json, res)
    print("LOOK_GATES PASS" if not fails else "LOOK_GATES FAIL " + " ".join(fails))
    sys.exit(0 if not fails else 1)


if __name__ == "__main__":
    main()

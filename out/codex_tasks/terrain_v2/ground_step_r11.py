#!/usr/bin/env python3
"""terrain_v2 ground step: east ground-texture families (layer 6) after the heights and water steps, plus dry-bank cleanup.

usage: ground_step.py BASE.pack OUT.pack --greens A|B|KEEP [--report R.json]

What it paints (only hex col >= 940; the west stays byte-identical; only terrain.tile_list changes):
  1. dry banks: sbank* tiles (layers 1 and 6) and layer-1 sand tiles with NO visible water pixel under them are the pale
     squares on land. Layer 1 -> grass_01 (vanilla layer 1 is 100 % grass_01 on land); layer 6 -> the majority ground family
     of the visible neighbours. Beach squares: layer-6 sand_0* records in the green (non-arid) east within 3 tile cells of
     water -> the majority non-sand neighbour family.
  2. plateau (Tibet / Qinghai above the high-land line): vanilla plateau mixes, wetter east = vanilla Caucasus window
     (grass_03/04/07/06/02), arid west and north = vanilla Iran plateau window (mud_03/04, sand_07/08, grass_03/04/02).
  3. Gobi / Alashan gravel desert: vanilla Iran plateau window.
  4. greens (A/B for the user): North China plain, Jiangnan, Sichuan basin.
       A = vanilla main greens: Jiangnan / Sichuan = vanilla Gaul window (grass_05/06/07/04), North China plain = vanilla
           Balkans window (grass_04/03, mud_03/04, grass_05/06);
       B = WM's measured ground (grass_08 37 %, grass_06 18, 05 12, 02 8, 03 8, 01 6, 07 5, 04 4). grass_08 ships in the
           base game only as a 1x1 tile (tiles.pack), so grass_08 areas are split into 1x1 records -- no DLC asset is used.
       KEEP = no green repaint.
Painting: per family a smooth noise field (sigma 4 tile cells) plus log(weight); argmax per tile cell. Zones are soft (blurred
masks) and the remaining weight keeps the cell's current family, so zone borders fade. A record whose footprint wants one
family swaps family in place (same pos, size, flags, climate, hmin/hmax); otherwise it is split into quadrants down to 1x1.
Only records that no other layer-6 record overlaps are split (draw order "small over big" stays exactly as it was);
overlapped records only swap as a whole. Split children get hmin/hmax from the base heights (tiles.record_heights rule).
Steppe (Mongolia) and the Taklamakan already measure like vanilla steppe / desert (ground_survey.py) and are not repainted.
r2 (12-03, mapcheck): east layer 1 is normalised to grass_01 / water / sbank like vanilla (D5e stray layer-1 tiles, the
Yangtze "stone-wall ring"); no sand inside alpine decal footprints +2 tiles (D1 snow decal on desert -> mud_03);
overlapped records are split too, but only into children strictly larger than any record drawn over them, so the
"small paints over big" order is unchanged (D7a straight ground edges from whole-record swaps)."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from look_common import *  # noqa: F401,F403
from surf_common import encode_tiles, record_heights, coverage  # noqa: E402

PAL = {
    "gaul": {"grass_05": 34, "grass_06": 33, "grass_07": 17, "grass_04": 11, "grass_03": 2},
    "balkans": {"grass_04": 30, "grass_03": 26, "mud_03": 11, "mud_04": 9, "grass_05": 9, "grass_06": 5, "grass_07": 3},
    "wanming": {"grass_08": 37, "grass_06": 18, "grass_05": 12, "grass_02": 8, "grass_03": 8, "grass_01": 6, "grass_07": 5,
                "grass_04": 4},
    "caucasus": {"grass_03": 32, "grass_04": 23, "grass_07": 11, "grass_06": 11, "grass_02": 8, "grass_05": 2},
    "iran_plateau": {"mud_03": 28, "sand_08": 21, "sand_07": 21, "mud_04": 14, "grass_03": 5, "grass_04": 5, "grass_02": 3,
                     "sand_06": 2},
    # layer-6 ground under vanilla mountain decals (work/vanilla_mountain_windows.json, farmland/sea dropped):
    # wet = Alps (alpine decals, hex 220-340 x 580-645) + Caucasus (hex 665-770 x 550-600) averaged;
    # dry = eastern_desert/mediterranean decals in Anatolia-Zagros-Iran (hex 600-940 x 440-545). Vanilla has no rock09 on L6.
    "mtn_wet": {"grass_07": 27, "grass_06": 26, "grass_04": 16, "grass_05": 13, "grass_03": 11, "grass_02": 4},
    "mtn_dry": {"grass_03": 28, "grass_04": 27, "mud_03": 25, "mud_04": 14, "grass_02": 4, "mud_02": 1},
}
ROCK = ("rock09",)
GROUND = tuple([f"grass_0{i}" for i in range(1, 9)] + [f"mud_0{i}" for i in range(1, 9)] + [f"sand_0{i}" for i in range(1, 9)])
GREEN = tuple(f"grass_0{i}" for i in range(1, 9)) + tuple(f"mud_0{i}" for i in range(1, 9))
ONLY_1X1 = {"grass_08"}
SIZES = (8, 4, 2, 1)


def tile_name(fam, k):
    return f"terrain\\tiles\\campaign\\{fam}\\{k}x{k}\\aa"


def cell_fields(xm):
    """Per tile cell (north-down): lon, lat, wet (any wet px), raw cell-mean height."""
    yy, xx = np.indices((NR, NC))
    lon, lat = lonlat(xx / 2.0 + 0.25, HR - yy / 2.0)
    w = xm.wet_px()
    wet = np.zeros((NR, NC), bool)
    wet[:NR - 1] = w[:4 * (NR - 1)].reshape(NR - 1, 4, NC, 4).any((1, 3))
    wet[NR - 1] = wet[NR - 2]
    h = np.zeros((NR, NC), np.float32)
    hq = xm.hq[:4 * (NR - 1), :4 * NC]
    h[:NR - 1] = hq.reshape(NR - 1, 4, NC, 4).mean((1, 3))
    h[NR - 1] = h[NR - 2]
    return lon.astype("f4"), lat.astype("f4"), wet, h


def soft(mask, sigma=8.0):
    return np.clip(ndi.gaussian_filter(mask.astype("f4"), sigma), 0, 1)


def smoothstep_(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def zones(lon, lat, wet, h, greens):
    """Soft zone weights -> list of (weight raster, palette)."""
    n = smooth_noise((NR, NC), 24, 31)
    lo, la = lon + 0.45 * n, lat + 0.35 * smooth_noise((NR, NC), 24, 32)
    east = np.zeros((NR, NC), bool)
    east[:, 2 * WEST_HEX:] = True
    land = ~wet & east
    hl = h[land & (lon > 100) & (lat < 41)]
    low_line = float(np.percentile(hl, 45)) if hl.size else 1e9       # lowland/hill split inside China proper
    hi_line = float(np.percentile(h[land & (lon > 78) & (lon < 104) & (lat > 27) & (lat < 37)], 40))
    out = []
    # r7 (look_r6 L05: valley floors stayed solid green): west of ~101 E the plateau zone also takes the valley floors
    #     above the 10th height percentile of the box (vanilla Iran valleys are dry tan); the Sichuan side keeps hi_line
    lo_line = float(np.percentile(h[land & (lon > 78) & (lon < 104) & (lat > 27) & (lat < 37)], 10))
    plateau = land & (lo > 78) & (lo < 104) & (la > 27) & (la < 37.5) & ((h >= hi_line) | ((lo < 101.0) & (h >= lo_line)))
    # r5 (look_r2 L05: plateau still blanket green where vanilla Iran is tan): the Iran mix reaches further east
    arid_w = np.clip((101.0 - lo) / 7.0, 0, 1) * 0.8 + np.clip((la - 32.0) / 3.0, 0, 1) * 0.4
    arid_w = np.clip(arid_w, 0, 1)
    wp = soft(plateau, 6)
    out.append(("plateau", wp, [(PAL["caucasus"], 1 - arid_w), (PAL["iran_plateau"], arid_w)]))
    gobi = land & (lo > 99.5) & (lo < 112.5) & (la > 39.6) & (la < 44.8) & (h < hi_line)
    # r9 (M3 look_r9 L04 戈壁 weak: "a near-uniform tan sheet with few grass flecks; needs coarser clumps with more colour
    #     variation"): the Iran mix alone gave ~3 % grass in bands. A coarse field (sigma 14 tile cells ~ 7 hex; sigma 30 left whole camera windows at 0) blends in
    #     the dry-mountain mix (grass_03/04, mud_03/04), so whole clumps run greener or browner.
    g_mix = 0.75 * smoothstep_(smooth_noise((NR, NC), 14, 43), -0.6, 0.8)
    out.append(("gobi", soft(gobi, 8) * 0.9, [(PAL["iran_plateau"], 1 - g_mix), (PAL["mtn_dry"], g_mix)]))
    if greens != "KEEP":
        lowland = land & (h < low_line)
        ncp = lowland & (lo > 113) & (lo < 119.8) & (la > 33.3) & (la < 39.8)
        jn = lowland & (lo > 116.3) & (lo < 122.3) & (la > 27.3) & (la < 32.8)
        sc = land & (lo > 103.4) & (lo < 107.6) & (la > 28.4) & (la < 32.2) & (h < np.percentile(h[land & (lon > 103) & (lon < 108) & (lat > 28) & (lat < 32.5)], 55))
        pn, ps = (PAL["balkans"], PAL["gaul"]) if greens == "A" else (PAL["wanming"], PAL["wanming"])
        out += [("ncp", soft(ncp), [(pn, 1.0)]), ("jiangnan", soft(jn), [(ps, 1.0)]), ("sichuan", soft(sc), [(ps, 1.0)])]
    return out, dict(low_line=low_line, hi_line=hi_line)


FAM_RGB = json.loads((C / "mt4a_slope_paint/out/work/family_colors.json").read_text())


def luminance(f):
    v = FAM_RGB.get(f, {})
    rgb = (v.get("2x2") or next(iter(v.values()), {"rgb": [128, 128, 128]}))["rgb"]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def class_rank(f):
    return 0 if f.startswith("grass") else 1 if f.startswith("mud") else 2


def ladder_order(fams):
    """grass -> mud -> sand, each dark -> light: class changes happen at most twice along the ladder, sand never meets grass."""
    return sorted(fams, key=lambda f: (class_rank(f), luminance(f)))


def jitter_border(kr, m, seed, rounds=2, prob=0.35):
    """Ragged class borders (mapcheck D7a, rule 7): a smooth field cut at a threshold gives long axis-aligned runs on
    big curves; vanilla borders are ragged at the 1-2 tile scale. Each round, a border cell takes a random 4-neighbour's
    class with probability prob. Only inside m, so outside cells and the ladder order (neighbour classes only) hold."""
    rng = np.random.default_rng(seed)
    kr = kr.copy()
    sh = ((0, 1), (0, -1), (1, 0), (-1, 0))
    for _ in range(rounds):
        nb = np.stack([np.roll(kr, d, (0, 1)) for d in sh])
        nm = np.stack([np.roll(m, d, (0, 1)) for d in sh])
        pick = rng.integers(0, 4, kr.shape)
        v = np.take_along_axis(nb, pick[None], 0)[0]
        ok = np.take_along_axis(nm, pick[None], 0)[0]
        flip = m & ok & (v != kr) & (rng.random(kr.shape) < prob)
        kr[flip] = v[flip]
    return kr


def paint_field(zs, cur_fam, paintable, seed=20261203, h=None):
    """Target family per tile cell ('' = keep). Per zone one smooth field (sigma 16 tile cells), rank-uniformised over the
    zone, picks along the zone's ladder; the palette may vary in space (mix rasters). Near the zone border the rank is
    pulled to the dark/grass end, so arid zones fade grass -> mud -> sand inwards and never put sand against outside grass."""
    thr = 0.5 + 0.15 * smooth_noise((NR, NC), 8, seed)
    W = np.stack([w for _, w, _ in zs])
    zbest = np.argmax(W + 0.08 * np.stack([smooth_noise((NR, NC), 8, seed + 50 + j) for j in range(len(zs))]), 0)
    wmax = np.take_along_axis(W, zbest[None], 0)[0]
    target = np.full((NR, NC), "", object)
    for j, (nm, w, pals) in enumerate(zs):
        m = paintable & (zbest == j) & (wmax > thr)
        if not m.any():
            continue
        sig = 40 if nm in ("plateau", "gobi") else 16          # arid blobs larger: vanilla iran plateau 42 class edges / 1k
        u = (smooth_noise((NR, NC), sig, seed + 100 + j) + 0.12 * smooth_noise((NR, NC), 4, seed + 200 + j)
             + 0.05 * smooth_noise((NR, NC), 1.5, seed + 300 + j))
        if h is not None and nm in ("plateau", "gobi"):
            # r5 (look_r2 L05 "sand hilltops have hard round caps"): sand settles in the low ground, hills keep grass/mud
            relh = h - ndi.gaussian_filter(h, 24)
            u = u - 0.9 * relh / max(float(relh[m].std()), 1e-3)
        vals = u[m]
        rank = np.empty(len(vals))
        rank[np.argsort(vals, kind="stable")] = (np.arange(len(vals)) + 0.5) / len(vals)
        edge = np.clip((wmax[m] - thr[m]) / 0.35, 0, 1)
        rank = rank * (edge * edge * (3 - 2 * edge))
        fams = ladder_order({f for p, _ in pals for f in p})
        cum = np.zeros((len(fams), len(vals)))
        for p, mix in pals:
            wv = np.array([p.get(f, 0) for f in fams], float)
            cp = np.cumsum(wv / wv.sum())
            mv = mix[m] if isinstance(mix, np.ndarray) else np.full(len(vals), float(mix))
            cum += cp[:, None] * mv[None]
        k = (cum < rank[None]).sum(0)
        # remove 1-cell specks: 3x3 median of the ladder index (ordinal, so the grass -> mud -> sand order holds);
        # 5x5 straightened borders into >= 4-tile runs (mapcheck D7a)
        kr = np.zeros((NR, NC), np.int16)
        kr[m] = k
        kr = ndi.median_filter(kr, size=3)
        kr = jitter_border(kr, m, seed + 400 + j)
        target[m] = np.array(fams, object)[np.clip(kr[m], 0, len(fams) - 1)]
    return target


def run(base, out, greens="A", report=None):
    xm = XMap(base)
    log(f"read {Path(base).name}")
    rec = xm.t.records.copy()
    names = list(xm.names)
    index = {norm(n): i for i, n in enumerate(names)}
    fam_s = xm.famn
    kn = xm.kn
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    k = kn[rec["s"]]
    fam = fam_s[rec["s"]]
    a = rec["a"]
    east_rec = c >= 2 * WEST_HEX
    lon, lat, wet, h = cell_fields(xm)
    height_px = xm.hq

    # visible owner of layer 6 and overlap count
    own = np.full((NR, NC), -1, np.int64)
    cnt = coverage(rec, names, 6)
    idx6 = np.flatnonzero(a == 6)
    for size in sorted(np.unique(k[idx6]), reverse=True):
        for i in idx6[k[idx6] == size]:
            own[r[i]:r[i] + size, c[i]:c[i] + size] = i
    cur = np.where(own >= 0, fam[np.maximum(own, 0)], "")

    def nid(fm, kk):
        nm = tile_name(fm, kk)
        if norm(nm) not in index:
            names.append(nm)
            index[norm(nm)] = len(names) - 1
        return index[norm(nm)]

    def neighbour_family(i, allowed, ring=3):
        y0, y1 = max(0, r[i] - ring), min(NR, r[i] + k[i] + ring)
        x0, x1 = max(0, c[i] - ring), min(NC, c[i] + k[i] + ring)
        win = cur[y0:y1, x0:x1].ravel()
        win = [f for f in win if f in allowed]
        return Counter(win).most_common(1)[0][0] if win else None

    stats = Counter()
    # 1. dry banks and beach squares ----------------------------------------------------------------------------
    wet_near3 = ndi.binary_dilation(wet, iterations=3)
    green_east = (lat < 41.0) & (lon >= 104.5) | ((lon >= 119) & (lat < 46))
    fs = fam.astype(str)
    cand = east_rec & ((a == 1) | (a == 6)) & (np.char.startswith(fs, "sbank") | np.char.startswith(fs, "sand_0"))
    for i in np.flatnonzero(cand):
        f = fam[i]
        foot_wet = wet[r[i]:r[i] + k[i], c[i]:c[i] + k[i]].any()
        if f.startswith("sbank") or a[i] == 1:
            if foot_wet:
                continue
            if a[i] == 1:
                rec["s"][i] = nid("grass_01", int(k[i]))
                stats[f"dry_{f}_L1->grass_01"] += 1
            else:
                nf = neighbour_family(i, GREEN) or "grass_04"
                rec["s"][i] = nid(nf, int(k[i]))
                stats[f"dry_{f}_L6->{nf}"] += 1
        else:
            # layer-6 sand square in the green east, near water, not in a sandy neighbourhood
            if not (green_east[r[i], c[i]] and wet_near3[r[i]:r[i] + k[i], c[i]:c[i] + k[i]].any() and not foot_wet):
                continue
            nf = neighbour_family(i, GREEN, ring=4)
            if nf is None:
                continue
            rec["s"][i] = nid(nf, int(k[i]))
            stats[f"beach_{f}->{nf}"] += 1
    # 1b. layer-1 normalisation (mapcheck D5e; vanilla layer 1 = grass_01 + water only): east layer-1 records of any other
    #     family -> grass_01 of the same size; water/bank families stay. Coverage is unchanged, only the material.
    fs = fam_s[rec["s"]].astype(str)
    keep1 = (fs == "grass_01") | np.isin(fs, ("sea", "lake09", "water29")) | np.char.startswith(fs, "sbank")
    for i in np.flatnonzero(east_rec & (a == 1) & ~keep1):
        stats[f"L1_{fs[i]}->grass_01"] += 1
        rec["s"][i] = nid("grass_01", int(k[i]))
    log("banks/beach/L1: " + ", ".join(f"{k_} {v}" for k_, v in sorted(stats.items())))
    # refresh current family after step 1
    fam = fam_s[rec["s"]] if len(names) == len(fam_s) else np.array([tile_family(n) for n in names])[rec["s"]]
    cur = np.where(own >= 0, fam[np.maximum(own, 0)], "")

    # 2-4. zone painting --------------------------------------------------------------------------------------------
    zs, lines = zones(lon, lat, wet, h, greens)
    # 1c. east layer-6 rock09 (vanilla never uses it on L6) -> vanilla mountain ground, its own zone that always wins on
    #     those cells; palette from Alps/Caucasus (wet) to Zagros/Iran (dry) by the dry share of the ground around it
    rockm = (own >= 0) & np.isin(cur, ROCK) & ~wet
    rockm[:, :2 * WEST_HEX] = False
    gnd = np.isin(cur, GROUND)
    dryg = np.char.startswith(cur.astype(str), "mud") | np.char.startswith(cur.astype(str), "sand")
    frac = ndi.gaussian_filter((gnd & dryg).astype("f4"), 12) / np.maximum(ndi.gaussian_filter(gnd.astype("f4"), 12), 1e-3)
    wdry = np.clip((frac - 0.3) / 0.3, 0, 1)
    zs.append(("mountain", np.where(rockm, 1.5, 0.0).astype("f4"), [(PAL["mtn_wet"], 1 - wdry), (PAL["mtn_dry"], wdry)]))
    stats["rock09_cells"] = int(rockm.sum())
    paintable = (own >= 0) & (np.isin(cur, GROUND) | rockm) & ~wet
    paintable[:, :2 * WEST_HEX] = False
    target = paint_field(zs, cur, paintable, h=h)
    target = np.where(target == "", cur, target)
    # no sand under snow-capped mountain decals (mapcheck D1: alpine decal on desert ground); existing sand there too
    # real decal footprints (tiles/fitted_sizes.json, as mapcheck D1 reads them: 22-38 tiles, not the name size);
    # sand is cleared inside a noisy disk of ~0.45 k round each decal centre, so the cleared patch is not a square
    sys.path.insert(0, str(ROOT / "tools/mapcheck"))
    from mc_common import Context
    ctx = Context(str(base), east=None)
    ctx.tiles
    dsel = np.flatnonzero((ctx.t_layer == 7) & np.isin(ctx.t_f, ctx.fam_ids(lambda f_: f_ == "alpine_mountains")))
    yy_, xx_ = np.ogrid[:NR, :NC]
    alp_n = smooth_noise((NR, NC), 3, 4242)
    alp = np.zeros((NR, NC), bool)
    for i in dsel:
        r0, c0, kk_ = int(ctx.t_r[i]), int(ctx.t_c[i]), int(ctx.t_k[i])
        if c0 < 2 * WEST_HEX:
            continue
        cy, cx, rad = r0 + kk_ / 2.0, c0 + kk_ / 2.0, 0.45 * kk_
        y0_, y1_, x0_, x1_ = max(0, r0 - 2), min(NR, r0 + kk_ + 2), max(0, c0 - 2), min(NC, c0 + kk_ + 2)
        d = np.hypot(yy_[y0_:y1_] - cy, xx_[:, x0_:x1_] - cx)
        alp[y0_:y1_, x0_:x1_] |= d < rad + 2.0 * alp_n[y0_:y1_, x0_:x1_]
    ctx.close()
    alp &= (own >= 0) & ~wet
    alp[:, :2 * WEST_HEX] = False
    sand_t = np.char.startswith(target.astype(str), "sand")
    stats["alpine_sand_cells->mud_03"] = int((alp & sand_t).sum())
    target = np.where(alp & sand_t, "mud_03", target)
    # r5 (look_r2 L02 建康: dark oval ground stain with no trees): the old pipeline painted grass_07 under forests; where
    # forest_step moved the trees away, big treeless grass_07 patches take the local mid-green (grass_04/05/06 majority)
    tc_ = np.zeros((NR, NC), np.float32)
    for _, tr_ in xm.trees:
        if len(tr_):
            hx_, hy_ = xm.coords.tree_to_hex(xm.tree_header, tr_["x"], tr_["z"])
            rr_ = np.clip((HR - np.asarray(hy_)) * 2, 0, NR - 1).astype(int)
            cc_ = np.clip(np.asarray(hx_) * 2, 0, NC - 1).astype(int)
            np.add.at(tc_, (rr_, cc_), 1)
    treed = ndi.gaussian_filter(tc_, 3.0) * 4
    dark = (target == "grass_07") & paintable & (treed < 0.25)
    lab_, n_ = ndi.label(dark)
    if n_:
        area_ = np.bincount(lab_.ravel())
        big = (area_ >= 40)
        big[0] = False
        stain = big[lab_]
        cand_ = ("grass_04", "grass_05", "grass_06")
        dens = np.stack([ndi.gaussian_filter((target == f_).astype("f4"), 10) for f_ in cand_])
        pick = np.array(cand_, object)[np.argmax(dens, 0)]
        stats["treeless_grass_07_cells"] = int(stain.sum())
        target = np.where(stain, pick, target)
    # r10 (M3 look_r13 L09 奈良, 12-04): pale yellow "sand blocks" beside the spine were the old base ground's big square
    #     mud_01 / 02 / 03 records (not sand), uncovered where the r13 forest moved; r10 swapped them inside the 奈良 box.
    # r11 (control 12-04, after M3 look_r14 found the same cream squares round the far city, outside the box): the swap
    #     covers all of japan and korea on open ground. Neither has a painting zone, so every mud_01 / 02 / 03 there is
    #     the old base's. Cities keep theirs: cells within 2.5 hex of a main settlement or 1 hex of another slot stay
    #     (farmland and town ground are drawn there). Local grass majority (grass_03 / 04 / 05), as the grass_07 stains.
    jk_ = ((lon > 129.9) & ((lat < 41.0) | (lon > 139.3))) | ((lon >= 124.6) & (lon < 129.6) & (lat < 40.5) & (lat > 33.0))
    town_xy_, slot_xy_ = xm.settlements()
    near_ = np.zeros((NR, NC), bool)
    for pts_, rad_ in ((town_xy_, 2.5), (slot_xy_, 1.0)):
        if len(pts_):
            m_ = np.zeros((NR, NC), bool)
            ry = np.clip((HR - pts_[:, 1]) * 2, 0, NR - 1).astype(int)
            rx = np.clip(pts_[:, 0] * 2, 0, NC - 1).astype(int)
            m_[ry, rx] = True
            near_ |= ndi.distance_transform_edt(~m_) <= 2.0 * rad_
    pale_ = jk_ & ~near_ & np.isin(target, ("mud_01", "mud_02", "mud_03")) & paintable
    pale_[:, :2 * WEST_HEX] = False
    cand_ = ("grass_03", "grass_04", "grass_05")
    dens = np.stack([ndi.gaussian_filter((target == f_).astype("f4"), 10) for f_ in cand_])
    pick = np.array(cand_, object)[np.argmax(dens, 0)]
    stats["japan_korea_pale_mud_cells"] = int(pale_.sum())
    stats["japan_korea_pale_mud_kept_at_towns"] = int((jk_ & near_ & np.isin(target, ("mud_01", "mud_02", "mud_03")) & paintable).sum())
    target = np.where(pale_, pick, target)
    # r7 (look_r6 W03: round olive blob in the Taklamakan): sand_04 is the darkest sand (vanilla Arabia 2 %, ours 25 % in
    #     big blobs).
    # r8 (M3 build 4 W03 / E28, 12-04: the r7 swap to sand_03 / sand_02 by a sigma-10 noise left a large darker-tan oval
    #     of sand_03 with a sharp edge, "pasted on"): inside sand seas west of 100 E the darker sands (03, 04) become
    #     sand_02, and the sand_01 / sand_02 border is made ragged at the 1-3 tile scale (jitter, rule 7), so no family
    #     blob with a clean outline is left on the dunes.
    sandy = np.char.startswith(target.astype(str), "sand")
    share = ndi.gaussian_filter(sandy.astype("f4"), 12)
    sea_ = np.isin(target, ("sand_01", "sand_02", "sand_03", "sand_04")) & (own >= 0) & ~wet & (share > 0.7) & (lon < 100.0) & (lat > 35.0)
    sea_[:, :2 * WEST_HEX] = False
    dark_ = sea_ & np.isin(target, ("sand_03", "sand_04"))
    stats["desert_dark_sand_cells"] = int(dark_.sum())
    target = np.where(dark_, "sand_02", target)
    code_ = np.where(target == "sand_01", 1, np.where(target == "sand_02", 2, 0)).astype(np.int8)
    code_ = jitter_border(code_, sea_, 20261204, rounds=4, prob=0.4)
    target = np.where(sea_ & (code_ == 1), "sand_01", np.where(sea_ & (code_ == 2), "sand_02", target))
    # r9 (M3 build 4 D1: 17 snow-capped alpine decals on desert-climate ground, 16 at the 疏勒 / Pamir foot): the ground
    #     under them is mud/grass, but the layer-6 records carry texture climate b 4 (desert, as 1 and 6; mapcheck D1
    #     forbids snow there). Under alpine footprints (+2 tiles, the alp mask above) the visible records take the most
    #     common non-desert climate of the visible records within 24 tiles (fallback 3); split children inherit it.
    DES_B = (1, 4, 6)
    bvis = np.where(own >= 0, rec["b"][np.maximum(own, 0)], 255).astype(np.int16)
    lab_, nl_ = ndi.label(alp, structure=np.ones((3, 3), bool))
    nb_ = 0
    for sl_ in ndi.find_objects(lab_):
        y0_, y1_ = max(0, sl_[0].start - 24), min(NR, sl_[0].stop + 24)
        x0_, x1_ = max(0, sl_[1].start - 24), min(NC, sl_[1].stop + 24)
        bw_ = bvis[y0_:y1_, x0_:x1_]
        ok_ = bw_[(bw_ != 255) & ~np.isin(bw_, DES_B) & ~wet[y0_:y1_, x0_:x1_]]
        repl_b = int(np.bincount(ok_).argmax()) if ok_.size else 3
        cells_ = alp[sl_] & np.isin(bvis[sl_], DES_B)
        ids_ = np.unique(own[sl_][cells_])
        ids_ = ids_[(ids_ >= 0) & np.isin(rec["b"][ids_], DES_B)]
        rec["b"][ids_] = repl_b
        nb_ += len(ids_)
    stats["alpine_desert_climate_records"] = nb_
    log("paint field ready")

    # per size, how many layer-6 records of that size cover each cell (to keep "small over big" exact when splitting)
    sizes6 = sorted(np.unique(k[idx6]).tolist())
    cnt_size = {}
    for sz in sizes6:
        m_ = np.zeros((NR, NC), np.int16)
        for i in idx6[k[idx6] == sz]:
            m_[r[i]:r[i] + sz, c[i]:c[i] + sz] += 1
        cnt_size[sz] = m_
    repl = {}
    split_rc = []
    swapped = Counter()
    for i in idx6[east_rec[idx6]]:
        if fam[i] not in GROUND and fam[i] not in ROCK:
            continue
        rr, cc, kk = int(r[i]), int(c[i]), int(k[i])
        vis = own[rr:rr + kk, cc:cc + kk] == i
        if not vis.any():
            continue
        tgt = target[rr:rr + kk, cc:cc + kk]
        if not vis.all():
            # cells hidden under other records carry THEIR family in `target`; this record's hidden part takes the
            # majority of its own visible target instead (never a water/bank family from the record on top)
            own_t = [x for x in tgt[vis].tolist() if x in GROUND] or [fam[i]]
            tgt = np.where(vis, tgt, Counter(own_t).most_common(1)[0][0])
        want = set(tgt[vis].tolist())
        if want == {fam[i]}:
            continue
        overlapped = (cnt[rr:rr + kk, cc:cc + kk] > 1).any()
        # largest other record drawn over each cell of this one (0 = none); children must stay strictly larger
        omax = np.zeros((kk, kk), np.int16)
        if overlapped:
            for sz in sizes6:
                if sz > kk:
                    continue
                cs = cnt_size[sz][rr:rr + kk, cc:cc + kk] - (1 if sz == kk else 0)
                omax = np.where(cs > 0, np.maximum(omax, sz), omax)
            if (omax >= kk).any():
                omax[:] = kk
        if kk == 1 or (overlapped and (omax >= kk // 2).all()):
            inner = Counter(x for x in tgt[vis].tolist() if not (x in ONLY_1X1 and kk > 1))
            nf, nn = inner.most_common(1)[0] if inner else (fam[i], 1)
            if kk > 1 and nn < 0.75 * vis.sum():
                # a whole-swapped square shows its outline (mapcheck D7a): take the family of its outer ring
                y0_, y1_, x0_, x1_ = max(0, rr - 1), min(NR, rr + kk + 1), max(0, cc - 1), min(NC, cc + kk + 1)
                ring = target[y0_:y1_, x0_:x1_][own[y0_:y1_, x0_:x1_] != i].tolist()
                ring = Counter(x for x in ring if x in GROUND and x not in ONLY_1X1)
                if ring:
                    nf = ring.most_common(1)[0][0]
            if nf != fam[i]:
                rec["s"][i] = nid(nf, kk)
                swapped[nf] += 1
            continue
        # quadtree split of a non-overlapped record
        kids = []

        def place(y, x, s):
            t = tgt[y:y + s, x:x + s]
            u = set(t.ravel().tolist())
            if len(u) == 1 and not (next(iter(u)) in ONLY_1X1 and s > 1):
                kids.append((y, x, s, next(iter(u))))
                return
            if s == 1 or omax[y:y + s, x:x + s].max() >= s // 2:
                vals = t.ravel().tolist()
                if s > 1:
                    vals = [v for v in vals if v not in ONLY_1X1] or [fam[i]]
                kids.append((y, x, s, Counter(vals).most_common(1)[0][0]))
                return
            h2 = s // 2
            for dy in (0, h2):
                for dx in (0, h2):
                    place(y + dy, x + dx, h2)
        place(0, 0, kk)
        if len(kids) == 1:
            rec["s"][i] = nid(kids[0][3], kk)
            swapped[kids[0][3]] += 1
            continue
        arr = np.zeros(len(kids), rec.dtype)
        for j, (y, x, s, f) in enumerate(kids):
            arr[j] = rec[i]
            arr[j]["s"] = nid(f, s)
            arr[j]["pos"] = ((rr + y) << 16) | (cc + x)
            split_rc.append((i, j, rr + y, cc + x, s))
        repl[i] = arr
    if split_rc:
        lo_, hi_ = record_heights(height_px, [x[2] for x in split_rc], [x[3] for x in split_rc], [x[4] for x in split_rc])
        for (i, j, *_), l_, h_ in zip(split_rc, lo_, hi_):
            repl[i][j]["hmin"], repl[i][j]["hmax"] = l_, h_
    parts, last = [], 0
    for i in sorted(repl):
        parts += [rec[last:i], repl[i]]
        last = i + 1
    parts.append(rec[last:])
    new = np.concatenate(parts)
    log(f"swapped {sum(swapped.values())} records, split {len(repl)} into {sum(len(v) for v in repl.values())}")
    raw = encode_tiles(xm.tile_raw, names, new)
    check(xm, raw)
    sha = write_pack(base, out, {TILE_LIST: raw})
    log(f"wrote {out} sha256 {sha[:8]}")

    # report: family shares per zone (visible owners, after)
    t2 = read_tiles(raw)
    fam2 = np.array([tile_family(n) for n in t2.names])
    own2 = np.full((NR, NC), -1, np.int64)
    r2, c2 = t2.rc
    k2 = np.array([max(tile_shape(n)) for n in t2.names])[t2.records["s"]]
    i6 = np.flatnonzero(t2.records["a"] == 6)
    for size in sorted(np.unique(k2[i6]), reverse=True):
        for i in i6[k2[i6] == size]:
            own2[r2[i]:r2[i] + size, c2[i]:c2[i] + size] = i
    after = np.where(own2 >= 0, fam2[t2.records["s"]][np.maximum(own2, 0)], "")
    stats["rock09_east_L6_visible_after"] = int((after[:, 2 * WEST_HEX:] == "rock09").sum())
    stats["rock09_east_L6_records_after"] = int(((fam2[t2.records["s"]] == "rock09") & (t2.records["a"] == 6)
                                                 & (c2 >= 2 * WEST_HEX)).sum())
    log(f"rock09 east L6 after: visible cells {stats['rock09_east_L6_visible_after']}, "
        f"records {stats['rock09_east_L6_records_after']}")
    zrep = {}
    for nm, w, _ in zs:
        m = (w > 0.6) & ~wet
        if m.any():
            def sh(arr):
                cc_ = Counter(arr[m].tolist()); t = sum(cc_.values())
                return {kk_: round(100 * v / t, 1) for kk_, v in cc_.most_common(8)}
            zrep[nm] = dict(cells=int(m.sum()), before=sh(cur), after=sh(after))
    rep = dict(base=str(base), base_sha256=file_sha(base), out=str(out), out_sha256=sha, greens=greens, lines=lines,
               banks=dict(stats), swapped=dict(swapped), split_records=len(repl),
               split_children=sum(len(v) for v in repl.values()), records_before=len(rec), records_after=len(new), zones=zrep)
    if report:
        dump(report, rep)
    for nm, v in zrep.items():
        print(f"  {nm:13s} cells {v['cells']:7d}\n     before {v['before']}\n     after  {v['after']}")
    print("GROUND_STEP_DONE")
    return rep


TILE_DT = np.dtype([("s", "<i4"), ("pos", "<u4"), ("f", "u1"), ("a", "u1"), ("b", "u1"), ("hmin", "<f4"), ("hmax", "<f4")])


def check(xm, raw):
    """Invariants: string table append-only; layers 3 and 7 identical; layer-1 and layer-6 coverage identical; west identical."""
    a, b = xm.t, read_tiles(raw)
    if tuple(b.names[:len(a.names)]) != tuple(a.names):
        raise SystemExit("string table rewritten")
    for layer in (3, 7):
        if not np.array_equal(a.records[a.records["a"] == layer], b.records[b.records["a"] == layer]):
            raise SystemExit(f"layer {layer} changed")
    for layer in (1, 6):
        if not np.array_equal(coverage(a.records, a.names, layer), coverage(b.records, b.names, layer)):
            raise SystemExit(f"layer-{layer} coverage changed")
    ka = np.array([max(tile_shape(n)) for n in a.names])[a.records["s"]]
    kb = np.array([max(tile_shape(n)) for n in b.names])[b.records["s"]]
    wa = a.records[(a.rc[1] + ka) <= 2 * WEST_HEX]
    wb = b.records[(b.rc[1] + kb) <= 2 * WEST_HEX]
    if not np.array_equal(wa, wb):
        raise SystemExit("west records changed")
    log("invariants: layers 3/7 identical, layer-1/6 coverage identical, west identical, string table append-only")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--greens", choices=("A", "B", "KEEP"), default="A")
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    run(a.base, a.out, a.greens, a.report)


if __name__ == "__main__":
    main()

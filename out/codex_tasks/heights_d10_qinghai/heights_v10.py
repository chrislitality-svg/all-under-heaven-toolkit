#!/usr/bin/env python3
"""v2 east heights generator, round d10 = d9 + 青海湖 on the plateau (control 12-04, second call): the lake level sits
on the basin's own ground (QH_LEVEL 30,000), not at the gorge bottom. Footprint = water/lakes_e qinghai_keep +
qinghai_land (101 hexes); a cell stays lake when its base mean is <= level + 2,400 AND a 16 px shore at level + 2,328
can stand there without a wall against the frozen low ground (the k-site valley east, 21-26k: walk 20 deg / body 45 deg
geodesic). Lake floor = level - 500 (the gorge is filled, the few high cells trimmed); other footprint cells stay
land (mountain rim). Van's shoreline apron (0/383/546/922/1266/1597/2001/2328 over 0-16 px) outward, then the rim
falls / rises at the slope limits. Writes the final lake cells + level for water.

d9 notes follow (MAP_STYLE_V2 rules 1, 2, 7; WM rules 1, 2, 8). One pass, whole east.

usage:
  heights_v9.py --demo BASE.pack OUT.npy        heights only (no pack), for the offline relief
  heights_v9.py BASE.pack OUT.pack              full step (derived members; decals stay with heights_derive)

d9 over d8 (heights_step.py e19f1af0), control 12-04:
  * logic merge + range-spine cells (logic_v2/cells_*_r1.csv, pass=0) count as bodies before logic_regen lands
  * valley skeleton first: rivers (kept courses, river targets, logic river bits) and roads get no foothill or
    undulation lift and no summit stamps; river target lines are carved strictly downhill with the vanilla valley
    cross-section (west river cells: 106 / 271 / 561 / 1064 / 1836 above the bed at 4 / 8 / 16 / 32 / 64 px), with
    steep gorge walls where a river crosses a mountain body
  * town guards frozen only as the slot discs + 1 cell (GUARD_PAD_PX); the 27-36 px k46 city discs that drew rings
    are released; lake basins (water/lake_basins.csv) + 6 hexes are frozen for the banks step
  * smooth max between plain and mountain, soft ridge fold, smootherstep feet, a light final smoothing outside the
    frozen set (selfcheck_v2: steps / creases / rings)
  * body amplitude floor by size (a big range stands tall even where the base relief is low, e.g. 太白)

The logic layer decides the landform; the heights only express it:
  * body   = impassable (ppd 2) hexes that are not flat obstacles (forest/jungle/marsh/wetland/river ground), in
             components of >= BODY_MIN_HEX. Fragments of <= FRAG_MAX_HEX that sit in open land are listed for opening
             in logic (cells_fragments.csv, applied by logic_regen); the heights treat them as plain.
  * plain  = everything else on land. floor F = walk-only normalised Gaussian of the base heights (keeps basins and
             plateaus, removes square plateau blocks and hex steps); undulation = the base relief above F, low-passed
             and soft-clipped to the vanilla plain range (no lone hummocks, no steps).
  * mountain = F + A * envelope(signed distance to a ROUNDED body outline) * (shoulders, crest backbone, vanilla summit
             stamps placed along the crest and stretched along the range). The feet are feathered by distance
             (rule 7); there is no hex staircase because the outline is rounded before the distance is taken.
  * frozen = drawn/logic water + 4 px, the west seam (hex col < 952), the Mogao box, towns/ports/walls/k46/k48
             guards, ppd 5/6/9. The new field is feathered into them by distance.
  * passes = walkable cells inside or between bodies stay on the floor, so the walls rise on both sides.
  * slope guard = cliff_lib solver (slope-limited envelopes, pinned) on everything except the body interior.
Deterministic: fixed seeds, no wall-clock input."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[2])  # repo root
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

HERE = Path(_AUH_ROOT + "/out/codex_tasks/terrain_v2/heights")   # heights code + inputs stay in terrain_v2/heights; this copy only adds the d10 changes
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cliff_lib as CL  # noqa: E402

R = CL.ROOT
STAMPS = R / "out/build/east_geo_r6/w23/world/r8/stamps.npy"

# ---------------------------------------------------------------- parameters (vanilla-measured where noted)
BODY_MIN_HEX = 4          # impassable components smaller than this are fragments
FRAG_MAX_HEX = 3
OUTLINE_SIGMA_PX = 4.0    # body outline rounded before the signed distance (no hex staircase)
FLOOR_SIGMA_PX = 40.0     # regional floor (basins, plateaus) from walkable ground only
FLOOR_FILL_SIGMA_PX = 160.0
UND_LOWPASS_PX = 8.0      # plain undulation: hex steps removed
UND_GAIN = 1.0            # plain undulation kept (rule 8: gentle, real shape)
UND_CLIP = 2600.0         # soft clip of the plain undulation (u16), vanilla plain range
FOOT_IN_PX = 16.0         # rise from the foot to the shoulder (px), shorter on narrow bodies
FOOT_OUT_PX = 6.0         # the foot starts this far outside the outline, so the first impassable hex already reads high
SKIRT_PX = 10.0           # foot skirt outside the outline (walkable side)
SKIRT_SHARE = 0.06        # skirt height as a share of A at the outline
A_MIN, A_MAX = 10000.0, 30000.0
A_GAIN = 1.35             # exaggeration over the base relief (rule 1)
PEAK_SPACING_PX = 48.0    # d9d: closer, overlapping summits read as one crest (M3 12-04: "isolated cones", "egg crate")
STAMP_P = 4.0             # summits combined by a p-norm (smooth max)
PEAK_STRETCH = 2.5        # stamps stretched along the range
SHOULDER, BACKBONE, PEAKS = 0.25, 0.65, 0.28   # d9d: the medial-axis backbone carries the range, summits ride on it
FOOTHILL_PX = 64.0        # vanilla: walkable ground within 8 hexes of a range sits 1300-1700 (p90 3200-4700) above the floor
FOOTHILL_SHARE = 0.16     # foothill lift at the skirt edge as a share of A ...
FOOTHILL_MAX = 2400.0     # ... capped below the misleading-landform thresholds (mapcheck D6 walk_high_relief 4000)
TEX_AMP = 380.0           # ridged texture on all editable land (vanilla plains are never smooth; std33 p50 501)
TEX_BODY = 0.06           # ridged texture inside bodies as a share of A (grooves and spurs)
TEX_SCALES = ((96.0, 1.0), (40.0, 0.55), (16.0, 0.28))
FROZEN_FEATHER_PX = 32.0
FLOOR_ABOVE_WATER = 400.0
SEED = 20261203
# vanilla west (52199c7c, cols < 932; work/ref_52199c7c.json): plain std33 p50 501 / range over 6 hexes p50 3118 p90 5903;
# foot (outline +-16 px) rise ~1700 -> ~3800, angle p50 8-9 deg p90 ~21; body interior rel p50 11141 p90 19751;
# peak rel p50 11678 p95 21506. East base: body rel p50 1631 (rule-2 failure), foot angle p90 66 at the outline.
# ---- d9
TV = HERE.parent
# r3 = r2 minus the cells roads.pins r1 leaves passable (road_keep_r4 cells, and cells that would split att_reg_moxi_jiankun);
# the r2 lists still group the ranges for the amplitude (a dropped merge cell must not shrink its range: 12-04 潼關 +6)
EXTRA_BODY_CSVS = [HERE / "logic_v2/cells_merge_r4.csv", HERE / "logic_v2/cells_spur_r3.csv", HERE / "logic_v2/cells_spine_r3.csv"]
EXTRA_BODY_CSVS_R2 = [HERE / "logic_v2/cells_merge_r2.csv", HERE / "logic_v2/cells_spur_r2.csv", HERE / "logic_v2/cells_spine_r2.csv"]
LAKE_CSV = TV / "water/lake_basins.csv"
ROAD_KEEP_CSV = TV / "roads_rivers/road_keep_r4.csv"
LAKE_MARGIN_HEX = 6
# d10 青海湖 basin (control 12-04: a landmark, not a 19-cell pond in a gorge)
QH_KEEP_CSV = TV / "water/lakes_e/qinghai_keep.csv"
QH_LAND_CSV = TV / "water/lakes_e/qinghai_land.csv"
QH_LEVEL = 30000.0                     # lake level (control: ~ the footprint median 30,420)
QH_DEPTH = 500.0                       # lake floor = level - 500
QH_KEEP_ABOVE = 2400.0                 # footprint cells more than this above the level stay land
QH_APRON = (0, 383, 546, 922, 1266, 1597, 2001, 2328)   # Van shoreline, measured, over 0-16 px
QH_APRON_PX = 16.0
QH_COST_WALK = 216.0                   # 20 deg per px beyond the apron over walkable ground
QH_COST_BODY = 594.0                   # 45 deg over mountain bodies
QH_REACH_PX = 240
QH_SOFT_K = 800.0                      # soft min between the cap and the ground (no crease where the cap meets it)
QH_CAP_SMOOTH_PX = 3.0                 # the 8-neighbour geodesic draws octagon facets; blur the cap
KEPT_COURSES = TV / "roads_rivers/rivers/kept_courses.json"
# carve profiles from roads (i,col,row,height_sigma2,target,carve; flow order), 12-04: 黄河上游 几字弯, 洛水, 岷江, 沱江, 资水,
# 克鲁伦河, 伊犁河 (*_course.csv), plus river_targets_v2.csv when it lands
RIVER_TARGET_CSVS = sorted((TV / "roads_rivers/rivers/out").glob("*_course.csv")) + [TV / "roads_rivers/rivers/out/river_targets_v2.csv"]
# 嘉陵江 out of the 成都-north mini-basin (roads 12-04), flow order; joins the kept course downstream
JIALING_OUTLET = [(1503, 404), (1501, 399), (1500, 398), (1501, 396), (1502, 395), (1503, 394), (1504, 392), (1503, 390),
                  (1505, 388), (1506, 387), (1505, 385), (1504, 384), (1503, 382)]
NARROW_W_PX = 12.0        # bodies thinner than this get their foot moved out by the difference (no outlined blobs)
AMAP_SIGMA_PX = 12.0      # amplitude / width maps smoothed: no step where the nearest body changes
GUARD_PAD_PX = 8.0        # towns: slot discs + 1 cell frozen; feathered outside (rule 7)
SMAX_K = 600.0            # smooth max plain/mountain (no crease at the foot)
RIDGE_EPS = 0.30          # soft ridge fold 1 - 2 sqrt(n^2 + eps^2) (no V-crease)
FINAL_SMOOTH_PX = 1.4     # light smoothing of the editable field after the slope guard
A_SIZE_BASE, A_SIZE_K = 6000.0, 300.0   # A >= base + k sqrt(body hexes): 1.35 x vanilla relief-vs-area (work/an_height_area.py: 100-400 hex p50 5142, 400-1600 p50 9159)
VALLEY_PX = 48.0          # no foothill / undulation lift within this distance of a river or road
VALLEY_KEEP = 0.35        # share of the plain undulation kept on the valley line
PEAK_CLEAR_PX = 20.0      # no summit stamp this close to a river or road
VALLEY_RMAX, VALLEY_L = 2100.0, 45.0     # vanilla cross-section: rel(d) = RMAX (1 - exp(-d / L))
BED_HALF_PX = 3.0
BED_DROP_PX = 1.6         # strict descent of the bed along the line (u16 per px, ~13 per hex)
GORGE_WALL = 500.0        # u16 per px (~ 40 deg) where the river crosses a mountain body
CARVE_REACH_PX = 96.0
CARVE_SOFT = 300.0
TONGGUAN_CSV = HERE / "cells_tongguan.csv"   # cells the roads session opens (logic_regen): heights treat them as floor
OUTLETS = [(1492, 381), (1488, 389), (1503, 404)]
# 成都 (control 12-03, sill at 1488,389): the basin floor first, then the pocket at the sill (it drains into the opened
# basin), then the river pocket further north (refused if it needs a canyon). Seeds in order; each sees earlier cuts.
OUTLETS_GATED = [(1492, 381), (1488, 389)]   # the step fails if a closed hollow > BASIN_MAX_DIP remains next to these
BASIN_MAX_DIP = 800.0     # texture-scale dips (plain texture is about +-400) are allowed; the base basin was 3514 deep
OUTLET_NEAR_HEX = 5        # the hollow must hold a hex this close to the seed
OUTLET_MAX_CUT = 4000.0   # deeper or longer breaches are refused and reported
OUTLET_MAX_PATH = 60
OUTLET_BOX = 70           # search box half-size (hex) for the breach path
OUTLET_DROP_PER_HEX = 15.0   # u16 fall per hex along the breached channel (gentle, monotone)
OUTLET_HALF_PX = 8.0      # flat channel half-width (px); banks rise at OUTLET_BANK u16/px (~11 deg)
OUTLET_BANK = 120.0
OUTLET_REACH_PX = 64      # the valley cut fades out by this distance from the channel line


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def smoothstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def smootherstep(t):
    t = np.clip(t, 0.0, 1.0)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def smax(a, b, k):
    """polynomial smooth maximum; k may be an array (k -> 0 gives the hard max)."""
    k = np.maximum(k, 1e-3)
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0.0, 1.0)
    return a + (b - a) * h + k * h * (1.0 - h)


def _down(a, f):
    ny, nx = a.shape
    py, px = (-ny) % f, (-nx) % f
    a = np.pad(a, ((0, py), (0, px)), mode="edge")
    return a.reshape(a.shape[0] // f, f, a.shape[1] // f, f).mean((1, 3), dtype="f4")


def _up(c, f, shape):
    """bilinear upsample of a block-mean grid back to `shape` (cell centres at (i+0.5)*f)."""
    def axis(a, n, ax):
        q = (np.arange(n, dtype="f4") + 0.5) / f - 0.5
        i0 = np.clip(np.floor(q).astype(int), 0, a.shape[ax] - 1)
        i1 = np.clip(i0 + 1, 0, a.shape[ax] - 1)
        w = np.clip(q - np.floor(q), 0, 1).astype("f4")
        if ax == 0:
            return a[i0] * (1 - w)[:, None] + a[i1] * w[:, None]
        return a[:, i0] * (1 - w)[None, :] + a[:, i1] * w[None, :]
    return axis(axis(c, shape[0], 0), shape[1], 1).astype("f4")


def nconv(v, m, sigma):
    """normalised Gaussian of v over mask m; returns (value, weight). Large sigmas run on a block-mean grid
    (factor sigma/8), which is exact enough for a floor and 50x faster."""
    f = max(1, int(sigma // 8))
    mf = m.astype("f4")
    vm = np.where(m, v, 0).astype("f4")
    if f > 1:
        num = _up(ndi.gaussian_filter(_down(vm, f), sigma / f), f, v.shape)
        den = _up(ndi.gaussian_filter(_down(mf, f), sigma / f), f, v.shape)
    else:
        num = ndi.gaussian_filter(vm, sigma)
        den = ndi.gaussian_filter(mf, sigma)
    return num / np.maximum(den, 1e-6), den


class V2Base(CL.Base):
    """cliff_lib.Base with the v2 frozen set: no mt2c belts, no estuary (the coast step owns the water band)."""

    def frozen_mask(self):
        frozen, parts = super().frozen_mask()
        parts["mt2c_belts"] = np.zeros_like(frozen)
        parts["estuary_coast"] = np.zeros_like(frozen)
        # d9 guards: towns = slot discs + GUARD_PAD_PX; k46 city discs (they hold a town) released; wonder sites,
        # ports, walls (incl. the Great Wall) and ppd 5/6/9 kept
        yy, xx = np.ogrid[-int(GUARD_PAD_PX):int(GUARD_PAD_PX) + 1, -int(GUARD_PAD_PX):int(GUARD_PAD_PX) + 1]
        disk = yy ** 2 + xx ** 2 <= GUARD_PAD_PX ** 2
        towns = ndi.binary_dilation(self.g_towns, structure=disk)
        kl, kn = ndi.label(self.kguard)
        has_town = np.zeros(kn + 1, bool)
        has_town[np.unique(kl[self.g_towns & (kl > 0)])] = True
        has_town[0] = False
        kkeep = self.kguard & ~has_town[kl]
        self.guard_old = self.guard
        # d9h: every k46/k48 foundation disc stays frozen exactly (gates_post FOUNDATIONS compares heights under
        # win.k_sites with the official x; d9c released the discs holding a town and moved 6 of 9 sites)
        self.guard = self.g_other | towns | self.kguard
        parts["guards"] = self.guard
        # lake basins (coast/banks step flattens them to water level): cells + LAKE_MARGIN_HEX hexes
        lk = np.zeros_like(frozen)
        if LAKE_CSV.exists():
            import csv as _csv
            rows_ = list(_csv.DictReader(open(LAKE_CSV, encoding="utf-8")))
            # d10: 青海湖 gets its basin from the generator; only the kept engine-water cells stay frozen (no margin)
            qh = QH_KEEP_CSV.exists() and QH_LAND_CSV.exists()
            cells = [(int(r_["col"]), int(r_["row"])) for r_ in rows_ if not (qh and r_.get("lake") == "qinghai")]
            hm = np.zeros((CL.ROWS_HEX, 2040), bool)
            for c_, r_ in cells:
                hm[r_, c_] = True
            hr_, hc_ = px_index(frozen.shape[0], CL.X_EAST_PX, CL.X_EAST_PX + frozen.shape[1])
            lk0 = hm[hr_][:, hc_]
            # round margin in px (a hex dilation leaves a staircase edge)
            ys_, xs_ = np.nonzero(lk0)
            y0_, y1_ = max(ys_.min() - 64, 0), ys_.max() + 65
            x0_, x1_ = max(xs_.min() - 64, 0), xs_.max() + 65
            sub = ndi.distance_transform_edt(~lk0[y0_:y1_, x0_:x1_]) <= LAKE_MARGIN_HEX * 8
            lk[y0_:y1_, x0_:x1_] = sub
            self.qh_keep_hex = np.zeros((CL.ROWS_HEX, 2040), bool)
            self.qh_foot_hex = np.zeros((CL.ROWS_HEX, 2040), bool)
            if qh:
                for f_, both in ((QH_KEEP_CSV, True), (QH_LAND_CSV, False)):
                    for r_ in _csv.DictReader(open(f_, encoding="utf-8")):
                        self.qh_foot_hex[int(r_["row"]), int(r_["col"])] = True
                        if both:
                            self.qh_keep_hex[int(r_["row"]), int(r_["col"])] = True
                # control 12-04 (second call): the kept cells are raised to the plateau level too; nothing frozen
        parts["lake_basins"] = lk
        frozen = np.zeros_like(frozen)
        for v in parts.values():
            frozen |= v
        # hex-level guard mask (towns, ports, walls incl. the Great Wall, k46/k48 sites), rows from the south
        ys, xs = np.nonzero(self.guard)
        hr = np.clip(CL.ROWS_HEX - (ys + 4) // 8, 0, CL.ROWS_HEX - 1)
        hc = (xs + CL.X_EAST_PX) // 8
        gh = np.zeros((CL.ROWS_HEX, 2040), bool)
        gh[hr, hc] = True
        self.guard_hex = gh
        return frozen, parts


def hex_classes(base):
    sys.path.insert(0, str(R / "tools/mapcheck"))
    from mc_common import Context
    import d6_misleading as D6
    ctx = Context(base.path)
    t = ctx.ppd.copy()
    ground = ctx.grid[:, :, 2].copy()
    ctx.close()
    regions = ctx.regions.copy()
    ctx.close()
    road_hex = ctx.grid[:, :, 5] != 0
    flat_obs = (t == 2) & np.isin(ground, D6.NON_MOUNTAIN_GROUND)
    imp = (t == 2) & ~flat_obs
    def _cells(files):
        m_ = np.zeros_like(imp)
        for f_ in files:
            if f_.exists():
                for line in f_.read_text().splitlines()[1:]:
                    c_, r_, p_ = line.split(",")[:3]
                    if p_.strip() == "0":
                        m_[int(r_), int(c_)] = True
        return m_ & ~imp & ~np.isin(t, (1, 8))
    extra = _cells(EXTRA_BODY_CSVS)
    # cells roads leaves passable: not raised, but still part of their range for the amplitude
    road_cut = _cells(EXTRA_BODY_CSVS_R2) & ~extra
    # roads lays new roads after pass_cells (cand_r4): never raise a body on one (12-04: 9 merge cells blocked 潼關)
    if ROAD_KEEP_CSV.exists():
        for line in ROAD_KEEP_CSV.read_text().splitlines()[1:]:
            c_, r_ = line.split(",")[:2]
            road_cut[int(r_), int(c_)] |= extra[int(r_), int(c_)]
            extra[int(r_), int(c_)] = False
    imp |= extra
    lab, n = ndi.label(imp, np.ones((3, 3), bool))
    size = np.bincount(lab.ravel(), minlength=n + 1)
    size[0] = 0
    big = imp & (size[lab] >= BODY_MIN_HEX)
    walk = np.isin(t, (0, 3, 4, 7))
    water = np.isin(t, (1, 8))
    # fragments (<= FRAG_MAX_HEX) to open in logic, unless they touch anything strategic (control 12-03):
    # near a range (pass flanks; 2 hexes), a region border, water / wall-river cells or flat river-type obstacles
    # (1 hex), a guarded cell (towns, ports, walls incl. the Great Wall, k46/k48 sites: guard_hex), or 潼關's box
    cand = imp & (size[lab] <= FRAG_MAX_HEX)
    near_big = ndi.binary_dilation(big, np.ones((3, 3), bool), iterations=2)
    reg = regions.astype(np.int32)
    border = np.zeros_like(cand)
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = reg
        b = np.roll(np.roll(reg, dy, 0), dx, 1)
        diff = a != b
        border |= diff | np.roll(np.roll(diff, -dy, 0), -dx, 1)
    near_wet = ndi.binary_dilation(water | flat_obs, np.ones((3, 3), bool))
    guard_hex = base.guard_hex if hasattr(base, "guard_hex") else np.zeros_like(cand)
    keep_px = near_big | border | near_wet | guard_hex
    keep_comp = np.zeros(n + 1, bool)
    keep_comp[np.unique(lab[cand & keep_px])] = True
    keep_comp[0] = False
    tg = np.zeros_like(cand)
    tg[427:431, 1566:1578] = True
    keep_comp[np.unique(lab[cand & tg])] = True
    keep_comp[0] = False
    opened = cand & ~keep_comp[lab]
    opened[:, :952] = False
    body = imp & ~opened
    # d10: no mountain on the 青海湖 footprint (lake ground 13 is ppd 2; the basin replaces it)
    if getattr(base, "qh_foot_hex", None) is not None and base.qh_foot_hex.any():
        body &= ~qinghai_lake_cells(base, t)
        base._qh_t = t
    # 潼關 corridor: cells the roads session opens; the heights keep them on the floor between the walls
    tgc = np.zeros_like(cand)
    if TONGGUAN_CSV.exists():
        for line in TONGGUAN_CSV.read_text().splitlines()[1:]:
            c_, r_, p_ = line.split(",")[:3]
            if p_.strip() == "1":
                tgc[int(r_), int(c_)] = True
    body &= ~tgc
    walk = walk | tgc
    return dict(t=t, ground=ground, body=body, frag=opened, extra=extra, road_cut=road_cut, road_hex=road_hex, tongguan=tgc, frag_kept=cand & ~opened, flat_obs=flat_obs, walk=walk,
                water=water, lab=lab, size=size)


def px_index(ny, nx0, nx):
    hr = np.clip(CL.ROWS_HEX - (np.arange(ny) + 4) // 8, 0, CL.ROWS_HEX - 1)
    hc = (np.arange(nx0, nx)) // 8
    return hr, hc


def place_peaks(body, din, sd, rng, clear=None):
    """crest points (distance-transform ridge), thinned by a greedy disc (radius ~ PEAK_SPACING_PX, smaller on narrow
    ranges), highest crest first; each with the range direction (perpendicular to grad din)."""
    mx = ndi.maximum_filter(din, 5)
    ridge = body & (din >= 6) & (din >= mx - 0.75)
    if clear is not None:
        ridge &= ~clear
    ys, xs = np.nonzero(ridge)
    if not len(ys):
        return []
    # one candidate per 8x8 px cell (the highest)
    key = (ys // 8) * 100000 + xs // 8
    o = np.lexsort((-din[ys, xs], key))
    first = np.r_[True, key[o][1:] != key[o][:-1]]
    ys, xs = ys[o][first], xs[o][first]
    o = np.lexsort((xs, ys, -din[ys, xs]))
    ys, xs = ys[o], xs[o]
    gy, gx = np.gradient(ndi.gaussian_filter(din, 3))
    cell = PEAK_SPACING_PX * 0.5
    grid = {}
    keep = []
    for y, x in zip(ys.tolist(), xs.tolist()):
        r = max(PEAK_SPACING_PX * 0.5, min(PEAK_SPACING_PX, float(din[y, x]) * 1.2))
        cy, cx = int(y // cell), int(x // cell)
        ok = True
        k = int(math.ceil(r / cell))
        for a in range(cy - k, cy + k + 1):
            for b in range(cx - k, cx + k + 1):
                for (py, px, pr) in grid.get((a, b), ()):
                    if (py - y) ** 2 + (px - x) ** 2 < min(r, pr) ** 2:
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            grid.setdefault((cy, cx), []).append((y, x, r))
            keep.append((y, x))
    out = []
    for y, x in keep:
        ang = math.atan2(-gx[y, x], gy[y, x])
        out.append((int(y), int(x), float(din[y, x]), ang))
    return out


def stamp_field(shape, peaks, stamps, rng):
    """max-combination of vanilla summit stamps, rotated along the range and stretched along it."""
    S = np.zeros(shape, "f4")
    n = len(stamps)
    for (y, x, w, ang) in peaks:
        k = rng.integers(n)
        hgt = rng.uniform(0.70, 1.0)
        half = int(np.clip(w * 1.6, 24, 100))            # footprint half-size across the range (px)
        along = int(min(half * PEAK_STRETCH, 200))
        R_ = int(max(half, along)) + 2
        y0, y1, x0, x1 = max(0, y - R_), min(shape[0], y + R_ + 1), max(0, x - R_), min(shape[1], x + R_ + 1)
        if y1 <= y0 or x1 <= x0:
            continue
        yy, xx = np.mgrid[y0:y1, x0:x1].astype("f4")
        dy, dx = yy - y, xx - x
        ca, sa = math.cos(ang), math.sin(ang)
        u = (dx * ca + dy * sa) / along                    # along the range, -1..1
        v = (-dx * sa + dy * ca) / half                    # across
        su = (u * 25 + 25 - 0.5)
        sv = (v * 25 + 25 - 0.5)
        inside = (np.abs(u) < 1) & (np.abs(v) < 1)
        if not inside.any():
            continue
        val = np.maximum(ndi.map_coordinates(stamps[k], [sv[inside], su[inside]], order=3, mode="constant", cval=0.0), 0) * hgt
        sub = S[y0:y1, x0:x1]
        sub[inside] += val ** STAMP_P
    # smooth maximum (p-norm): a hard max leaves V-creases where two summits meet (facets in the relief)
    return ndi.gaussian_filter(S ** (1.0 / STAMP_P), 1.5)


def ridged_texture(shape, seed):
    """deterministic multi-octave ridged noise in about [-1, 1] (mean ~0): each octave is white noise on a coarse grid,
    Gaussian-smoothed and cubic-upsampled (no bilinear creases), folded to ridges 1 - 2|n|."""
    rng = np.random.default_rng(seed)
    out = np.zeros(shape, "f4")
    tot = 0.0
    for scale, w in TEX_SCALES:
        f = max(2, int(scale // 4))
        cy, cx = shape[0] // f + 4, shape[1] // f + 4
        n = ndi.gaussian_filter(rng.standard_normal((cy, cx)).astype("f4"), 1.0)
        n /= max(float(n.std()), 1e-6)
        up = ndi.zoom(n, f, order=3)[: shape[0], : shape[1]]
        a_ = np.sqrt((up / 1.5) ** 2 + RIDGE_EPS ** 2) - RIDGE_EPS
        r = 1.0 - 2.0 * np.minimum(a_ / (1.0 - RIDGE_EPS * 0.5), 1.0)
        out += w * (r - float(r.mean()))
        tot += w
        del up, r, n
    return out / tot


def hex_min(H, X0):
    """lowest px per hex (rows from the south): the river floor; a carved channel shows up even inside its banks."""
    Hp = np.pad(H, ((4, 0), (0, 0)), mode="edge")
    rows = min(CL.ROWS_HEX + 1, Hp.shape[0] // 8)
    nxh = H.shape[1] // 8
    blk = Hp[: rows * 8, : nxh * 8].reshape(rows, 8, nxh, 8).min((1, 3)).astype("f4")
    out = np.full((CL.ROWS_HEX + 1, X0 // 8 + nxh), np.nan, "f4")
    out[CL.ROWS_HEX - np.arange(rows), X0 // 8:] = blk
    return out[: CL.ROWS_HEX]


def hex_mean(H, X0):
    """mean height per hex (rows from the south) of an east block that starts at px X0 (multiple of 8).
    Hex row r covers px rows (880 - r) * 8 - 4 .. + 3, so the block grid is shifted by 4 rows."""
    Hp = np.pad(H, ((4, 0), (0, 0)), mode="edge")
    rows = min(CL.ROWS_HEX + 1, Hp.shape[0] // 8)
    nxh = H.shape[1] // 8
    blk = Hp[: rows * 8, : nxh * 8].reshape(rows, 8, nxh, 8).mean((1, 3), dtype="f4")
    out = np.full((CL.ROWS_HEX + 1, X0 // 8 + nxh), np.nan, "f4")
    out[CL.ROWS_HEX - np.arange(rows), X0 // 8:] = blk
    return out[: CL.ROWS_HEX]


def _priority_fill(h, outlet):
    """depression fill (priority flood, 8-conn) from outlet cells; NaN cells are walls."""
    import heapq
    ny_, nx_ = h.shape
    fill = np.full(h.shape, np.inf)
    done = np.zeros(h.shape, bool)
    pq = []
    for i, j in zip(*np.nonzero(outlet)):
        fill[i, j] = h[i, j]
        heapq.heappush(pq, (h[i, j], i, j))
    while pq:
        v, i, j = heapq.heappop(pq)
        if done[i, j]:
            continue
        done[i, j] = True
        for di in (-1, 0, 1):
            for dj in (-1, 0, 1):
                a, b_ = i + di, j + dj
                if (di or dj) and 0 <= a < ny_ and 0 <= b_ < nx_ and not done[a, b_] and np.isfinite(h[a, b_]):
                    nv = max(v, h[a, b_])
                    if nv < fill[a, b_]:
                        fill[a, b_] = nv
                        heapq.heappush(pq, (nv, a, b_))
    return fill


def breach_outlets(H, X0, cls, frozen, log_=None, guard_hex=None):
    """成都-type fix (control 12-03: rivers cannot leave the plain). For each seed: find the closed depression of the
    hex-mean heights next to the seed (priority flood from water and the box edge, mountain bodies are walls), start at
    its floor, follow the minimax path (lowest sill) to water or the box edge, and lower the ground on that path to a
    gently falling line from the floor level. The channel is carved into H as a wide valley (flat floor
    OUTLET_HALF_PX, banks OUTLET_BANK u16/px, about 11 deg), so nothing outside the valley moves. Returns a report."""
    import heapq
    rep = []
    for (sc, sr) in OUTLETS:
        hm = hex_min(H, X0)
        c0, c1 = sc - OUTLET_BOX, sc + OUTLET_BOX + 1
        r0, r1 = sr - OUTLET_BOX, sr + OUTLET_BOX + 1
        h = hm[r0:r1, c0:c1].astype("f8")
        wat = cls["water"][r0:r1, c0:c1]
        # mountain bodies and guarded hexes (towns, ports, walls: frozen, they cannot be cut) are walls for the river
        wall = cls["body"][r0:r1, c0:c1].copy()
        if guard_hex is not None:
            wall |= guard_hex[r0:r1, c0:c1] & ~wat
        h = np.where(wall, np.nan, h)
        ny_, nx_ = h.shape
        edge = np.zeros(h.shape, bool)
        edge[[0, -1], :] = True
        edge[:, [0, -1]] = True
        outlet = (wat | edge) & np.isfinite(h)
        fill = _priority_fill(h, outlet)
        dep = np.where(np.isfinite(fill) & np.isfinite(h), fill - h, 0)
        si, sj = sr - r0, sc - c0
        win = np.zeros(h.shape, bool)
        win[max(0, si - OUTLET_NEAR_HEX):si + OUTLET_NEAR_HEX + 1, max(0, sj - OUTLET_NEAR_HEX):sj + OUTLET_NEAR_HEX + 1] = True
        cand = np.where(win & (dep > 50), dep, 0)
        if cand.max() <= 0:
            rep.append({"seed": [sc, sr], "result": f"no closed depression within {OUTLET_NEAR_HEX} hexes"})
            continue
        bi, bj = np.unravel_index(np.argmax(cand), cand.shape)
        # minimax path from the depression floor to an outlet
        best = np.full(h.shape, np.inf)
        prev = -np.ones(h.shape + (2,), int)
        best[bi, bj] = h[bi, bj]
        pq = [(h[bi, bj], 0, bi, bj)]
        goal = None
        while pq:
            cst, ln, i, j = heapq.heappop(pq)
            if cst > best[i, j]:
                continue
            if outlet[i, j] and (i, j) != (bi, bj):
                goal = (i, j)
                break
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    a, b_ = i + di, j + dj
                    if (di or dj) and 0 <= a < ny_ and 0 <= b_ < nx_ and np.isfinite(h[a, b_]):
                        v = max(cst, h[a, b_])
                        if v < best[a, b_]:
                            best[a, b_] = v
                            prev[a, b_] = (i, j)
                            heapq.heappush(pq, (v, ln + 1, a, b_))
        if goal is None:
            rep.append({"seed": [sc, sr], "result": "no path"})
            continue
        path = [goal]
        while path[-1] != (bi, bj):
            path.append(tuple(prev[path[-1]]))
        path = path[::-1]
        hp = np.array([h[i, j] for i, j in path])
        # stop where the path reaches ground that already drains below the start (outside every closed hollow)
        ks = int(np.argmax(hp))
        for k in range(ks + 1, len(path)):
            if dep[path[k]] <= 0 and hp[k] <= hp[0]:
                path, hp = path[:k + 1], hp[:k + 1]
                break
        tgt = np.minimum.accumulate(np.minimum(hp, hp[0] - OUTLET_DROP_PER_HEX * np.arange(len(hp))))
        cut = np.maximum(hp - tgt, 0)
        k_s = int(np.argmax(hp))
        rep.append({"seed": [sc, sr], "floor_hex": [int(bj + c0), int(bi + r0)], "floor_h": round(float(hp[0])),
                    "depth": round(float(dep[bi, bj])), "sill_hex": [int(path[k_s][1] + c0), int(path[k_s][0] + r0)],
                    "sill_h": round(float(hp[k_s])), "outlet_hex": [int(path[-1][1] + c0), int(path[-1][0] + r0)],
                    "path_hex": len(path), "max_cut": round(float(cut.max()))})
        if cut.max() <= 0:
            rep[-1]["result"] = "already open"
            continue
        if cut.max() > OUTLET_MAX_CUT or len(path) > OUTLET_MAX_PATH:
            rep[-1]["result"] = "refused: breach too deep or too long (needs a decision, not a canyon)"
            continue
        # keep only the reach that needs cutting (+3 hexes either side), smoothed into a curve
        on = np.nonzero(cut > 0)[0]
        a_, b_ = max(0, on[0] - 3), min(len(path), on[-1] + 4)
        P_ = np.array([((CL.ROWS_HEX - (i + r0)) * 8.0, (j + c0) * 8.0 + 4 - X0) for i, j in path[a_:b_]])
        T_ = tgt[a_:b_]
        if len(P_) > 4:
            P_ = np.c_[ndi.gaussian_filter1d(P_[:, 0], 1.5, mode="nearest"), ndi.gaussian_filter1d(P_[:, 1], 1.5, mode="nearest")]
        pad = OUTLET_REACH_PX + 8
        y_lo, y_hi = max(0, int(P_[:, 0].min()) - pad), min(H.shape[0], int(P_[:, 0].max()) + pad)
        x_lo, x_hi = max(0, int(P_[:, 1].min()) - pad), min(H.shape[1], int(P_[:, 1].max()) + pad)
        line = np.zeros((y_hi - y_lo, x_hi - x_lo), bool)
        tv = np.zeros(line.shape, "f4")
        for (ya, xa), (yb, xb), ta, tb in zip(P_[:-1], P_[1:], T_[:-1], T_[1:]):
            nseg = int(max(abs(yb - ya), abs(xb - xa))) + 1
            f = np.linspace(0, 1, nseg)
            yy = np.rint(ya + f * (yb - ya)).astype(int) - y_lo
            xx = np.rint(xa + f * (xb - xa)).astype(int) - x_lo
            okk = (yy >= 0) & (yy < line.shape[0]) & (xx >= 0) & (xx < line.shape[1])
            line[yy[okk], xx[okk]] = True
            tv[yy[okk], xx[okk]] = (ta + f * (tb - ta))[okk]
        d, (iy, ix) = ndi.distance_transform_edt(~line, return_indices=True)
        carved = tv[iy, ix] + OUTLET_BANK * np.maximum(0, d - OUTLET_HALF_PX)
        sub = H[y_lo:y_hi, x_lo:x_hi]
        fz = frozen[y_lo:y_hi, x_lo:x_hi]
        # the cut fades out between REACH-24 and REACH px, so it never ends on a straight box edge
        wfade = 1.0 - smoothstep((d - (OUTLET_REACH_PX - 24)) / 24.0)
        new = np.where(fz, sub, sub - wfade * np.maximum(sub - carved, 0))
        rep[-1]["px_lowered"] = int((new < sub - 0.5).sum())
        rep[-1]["frozen_on_channel_px"] = int((fz & (d <= OUTLET_HALF_PX) & (sub > carved + 50)).sum())
        rep[-1]["edge_touch_px"] = int(((new < sub - 0.5)[[0, -1], :]).sum() + ((new < sub - 0.5)[:, [0, -1]]).sum())
        H[y_lo:y_hi, x_lo:x_hi] = new
        rep[-1]["result"] = "carved"
    if log_:
        log_("outlets", json.dumps(rep))
    return rep


def basin_check(hq, seeds=None, box_hex=40, near_hex=8, f=2):
    """pixel-level check (2 px blocks) that no closed hollow deeper than 50 u16 remains within near_hex of each seed:
    priority flood from the box edge; returns the deepest hollow near the seed (depth, fill level, hex)."""
    out = []
    for (sc, sr) in (seeds or OUTLETS):
        X, Y, R = 8 * sc + 4, (CL.ROWS_HEX - sr) * 8, box_hex * 8
        blk = hq[Y - R:Y + R, X - R:X + R].astype("f4")
        h = blk.reshape(blk.shape[0] // f, f, blk.shape[1] // f, f).mean((1, 3)).astype("f8")
        edge = np.zeros(h.shape, bool)
        edge[[0, -1], :] = True
        edge[:, [0, -1]] = True
        dep = _priority_fill(h, edge) - h
        n = near_hex * 8 // f
        c = R // f
        win = dep[c - n:c + n, c - n:c + n]
        i, j = np.unravel_index(int(np.argmax(win)), win.shape)
        px, py = X - R + (j + c - n) * f, Y - R + (i + c - n) * f
        out.append({"seed": [sc, sr], "max_hollow_depth": round(float(win.max())),
                    "at_hex": [int(px // 8), int(CL.ROWS_HEX - (py + 4) // 8)]})
    return out


def _read_lines(base):
    """river lines in flow order: [(name, [(col, row), ...], targets or None)]; kept courses are oriented by the
    base heights (higher end = source)."""
    import csv as _csv
    hh = base.hq
    def hpx(c, r):
        y, x = (CL.ROWS_HEX - r) * 8, 8 * c + 4
        return float(hh[min(max(y, 0), hh.shape[0] - 1), min(max(x, 0), hh.shape[1] - 1)])
    out = []
    if KEPT_COURSES.exists():
        for k, v in json.loads(KEPT_COURSES.read_text())["polylines"].items():
            hx = [tuple(map(int, c)) for c in v["hexes"]]
            if len(hx) >= 2 and hpx(*hx[0]) < hpx(*hx[-1]):
                hx = hx[::-1]
            out.append(("kept:" + k, hx, None))
    for f in RIVER_TARGET_CSVS:
        if not f.exists():
            continue
        rows = list(_csv.DictReader(open(f, encoding="utf-8")))
        if not rows:
            continue
        if "points" in rows[0]:
            # roads river tree (targets_v2.py): one row per river, points source -> mouth. Rows taken from a course csv
            # are already read from that csv (with target heights); guide-line rivers are new lines without targets
            for r_ in rows:
                if r_.get("source_kind", "").startswith("course"):
                    continue
                pts = [tuple(int(v) for v in q.split(":")) for q in r_["points"].split(";") if q]
                if len(pts) >= 2:
                    out.append(("target:" + r_["river_id"], pts, None))
            continue
        key = next((k for k in ("river", "id", "name", "river_id") if k in rows[0]), None)
        groups = {}
        for i, r_ in enumerate(rows):
            g = r_[key] if key else f.stem
            o = float(r_.get("i") or r_.get("seq") or r_.get("order") or i)
            t = r_.get("target")
            groups.setdefault(g, []).append((o, int(r_["col"]), int(r_["row"]), float(t) if t not in (None, "") else None))
        for g, v in groups.items():
            v.sort()
            out.append(("target:" + g, [(c, r) for _, c, r, _ in v], [t for *_, t in v]))
    # d9f: a roads target course supersedes the kept course of the same river (d9e: kept:changjiang_up and
    # target:changjiang_up_course, 1-2 hexes apart, cut each other's beds every pass and never settled)
    tnames = {n[len("target:"):] for n, _, _ in out if n.startswith("target:")}
    out = [x for x in out if not (x[0].startswith("kept:") and x[0][5:] + "_course" in tnames)]
    # the 嘉陵江 outlet and kept:jialing are one river: the outlet, then the kept course from where it leaves the
    # outlet's 2-hex band (two parallel lines fought the same way)
    DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)), ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))
    band = set(JIALING_OUTLET)
    for _ in range(2):
        band |= {(c + dc, r + dr) for c, r in band for dc, dr in DIRS[c & 1]}
    jl = [x for x in out if x[0] == "kept:jialing"]
    if jl:
        hx = jl[0][1]
        k = max((i for i, h in enumerate(hx) if h in band), default=-1)
        rest = hx[k + 1:]
        out = [x for x in out if x[0] != "kept:jialing"]
        out.append(("target:jialing_outlet", list(JIALING_OUTLET) + rest, None))
    else:
        out.append(("target:jialing_outlet", list(JIALING_OUTLET), None))
    # tributaries end at the confluence: a shorter line stops at its first hex within 2 hexes of a longer line (d9e: the
    # 岷江 ran 12 hexes beside the 长江 and the two valleys kept re-cutting each other)
    order = sorted(range(len(out)), key=lambda i: -len(out[i][1]))
    seen = set()
    for i in order:
        name, hx, t = out[i]
        cut = next((k for k, h in enumerate(hx) if k > 3 and h in seen), None)
        if cut is not None:
            hx = hx[:cut + 1]
            out[i] = (name, hx, t[:cut + 1] if t else None)
        near = set(hx)
        for _ in range(2):
            near |= {(c + dc, r + dr) for c, r in near for dc, dr in DIRS[c & 1]}
        seen |= near
    return out


def _line_px(hexes, X0):
    """densified px polyline (1 px steps) through the hex centres, east-block x; returns ys, xs, hex index per px."""
    ys, xs, ki = [], [], []
    pts = [((CL.ROWS_HEX - r) * 8.0, 8.0 * c + 4 - X0) for c, r in hexes]
    for i in range(len(pts) - 1):
        (y0, x0), (y1, x1) = pts[i], pts[i + 1]
        n = max(int(math.ceil(max(abs(y1 - y0), abs(x1 - x0)))), 1)
        t = np.arange(n) / n
        ys.append(y0 + (y1 - y0) * t)
        xs.append(x0 + (x1 - x0) * t)
        ki.append(np.full(n, i))
    ys.append(np.array([pts[-1][0]]))
    xs.append(np.array([pts[-1][1]]))
    ki.append(np.array([len(pts) - 1]))
    return np.rint(np.concatenate(ys)).astype(int), np.rint(np.concatenate(xs)).astype(int), np.concatenate(ki)


WALL_GAP_PX = 16.0        # d9d: half-width of the gap opened in a wall guard where a river crosses it (0 = off)
REROUTE_HEX = 2           # control 12-04: a river line passes beside a town pad (<= 2 hexes off), never through it


def _hex_blocked(mask, X0, c, r, rad=3):
    y, x = (CL.ROWS_HEX - r) * 8, 8 * c + 4 - X0
    if not (0 <= y < mask.shape[0] and 0 <= x < mask.shape[1]):
        return False
    return bool(mask[max(y - rad, 0):y + rad + 1, max(x - rad, 0):x + rad + 1].any())


REROUTE_GUIDE_HEX = 10
REROUTE_WIDE_HEX = 6      # d9d fallback: big city footprints (成都 11x9 hexes) cannot be passed within 2; flagged for roads


def _bfs_detour(a, b, win, guard_px, X0, rad_hex):
    from collections import deque
    DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)),
            ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))
    allowed = set(win)
    for _ in range(rad_hex):
        allowed |= {(c + dc, r + dr) for c, r in allowed for dc, dr in DIRS[c & 1]}
    allowed = {h for h in allowed if not _hex_blocked(guard_px, X0, *h)} | {a, b}
    prev = {a: None}
    dq = deque([a])
    while dq:
        cur = dq.popleft()
        if cur == b:
            break
        for dc, dr in DIRS[cur[0] & 1]:
            m = (cur[0] + dc, cur[1] + dr)
            if m in allowed and m not in prev:
                prev[m] = cur
                dq.append(m)
    if b not in prev:
        return None
    path = []
    cur = prev[b]
    while cur is not None and cur != a:
        path.append(cur)
        cur = prev[cur]
    return path[::-1]


def reroute_lines_v2(lines, guard_px, X0, town_px=None, wall_px=None, wide=REROUTE_WIDE_HEX):
    """d9d: runs on a guard are detoured within REROUTE_HEX, else within `wide` hexes (flagged "rerouted wide", roads
    must adopt it); a run at a line end keeps its end hex (the river meets the pad edge) and detours the rest; runs
    on a wall (no town) are reported as "wall crossing" (a gap decision, not a detour)."""
    out, rep = [], []
    for name, hexes, targets in lines:
        # d9i: kept courses too (kept:liao and kept:ru ran over town pads; d9h checker blocks sat beside them)
        blk = [_hex_blocked(guard_px, X0, c, r) for c, r in hexes]
        new_h, new_t = [], []
        i, n = 0, len(hexes)
        while i < n:
            if not blk[i]:
                new_h.append(hexes[i])
                new_t.append(targets[i] if targets else None)
                i += 1
                continue
            j = i
            while j < n and blk[j]:
                j += 1
            run = hexes[i:j]
            kind = "town"
            if town_px is not None and not any(_hex_blocked(town_px, X0, *h, rad=12) for h in run):
                kind = "wall" if wall_px is not None and any(_hex_blocked(wall_px, X0, *h) for h in run) else "other"
            ai = i - 1 if i > 0 else i          # line start on a pad: keep the start hex, detour from it
            bj = j if j < n else n - 1          # line end on a pad: keep the end hex, detour to it
            a, b = hexes[ai], hexes[bj]
            ta = targets[ai] if targets else None
            if i == 0:
                new_h.append(a)
                new_t.append(ta)
            path = res = None
            if kind != "wall" and ai != bj:
                win = hexes[max(i - 4, 0):min(j + 4, n)]
                tiers = [(REROUTE_HEX, "rerouted"), (wide, "rerouted wide (roads to adopt)")]
                if targets is None:
                    # guide-line rivers (roads: "a corridor, not exact hexes") may swing wider round a town
                    tiers.append((REROUTE_GUIDE_HEX, "rerouted wide (roads to adopt)"))
                for rad, lab in tiers:
                    path = _bfs_detour(a, b, win, guard_px, X0, rad)
                    if path is not None:
                        res = lab
                        break
            if path is not None:
                new_h += path
                new_t += [ta] * len(path)
                if j >= n:
                    new_h.append(b)
                    new_t.append(targets[bj] if targets else None)
                rep.append({"line": name, "run": [list(run[0]), list(run[-1])], "kind": kind, "result": res,
                            "new": [list(h) for h in path]})
            elif kind != "wall" and (i == 0 or j >= n):
                # line end on a pad with no detour: the carved line stops at the pad edge (never carve a pad)
                if i == 0:
                    new_h.pop()
                    new_t.pop()
                rep.append({"line": name, "run": [list(run[0]), list(run[-1])], "kind": kind,
                            "result": "line end trimmed at the pad edge"})
            else:
                rk = range(i + 1 if i == 0 else i, j)
                new_h += [hexes[k] for k in rk]
                new_t += [targets[k] if targets else None for k in rk]
                rep.append({"line": name, "run": [list(run[0]), list(run[-1])], "kind": kind,
                            "result": "wall crossing (gap decision)" if kind == "wall" else "no detour within %d hexes" % wide})
            i = j
        out.append((name, new_h, new_t if targets else None))
    return out, rep


def _unloop(hexes, targets, look=8):
    """d9j: drop spurs and loops a detour leaves where it joins the line (tuo: 1474,380 -> 1473,379 -> 1474,380; min:
    1466,376 -> 1467,375 -> 1466,375): from each hex jump to the furthest of the next `look` hexes that is the same hex
    or a neighbour."""
    DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)), ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))
    n = len(hexes)
    keep = [0]
    i = 0
    while i < n - 1:
        c, r = hexes[i]
        nb = {(c + dc, r + dr) for dc, dr in DIRS[c & 1]}
        j = i + 1
        for k in range(min(i + look, n - 1), i, -1):
            if hexes[k] in nb or hexes[k] == hexes[i]:
                j = k
                break
        if hexes[j] == hexes[i]:
            # a loop back to this hex: skip it and keep looking from here
            i = j
            continue
        keep.append(j)
        i = j
    h2 = [hexes[k] for k in keep]
    t2 = [targets[k] for k in keep] if targets else None
    return h2, t2


def reroute_lines(lines, guard_px, X0):
    """runs of line hexes on a guarded pad are replaced by the shortest hex path within REROUTE_HEX of the original
    line that avoids the pad. Returns (lines, report): report lists every rerouted run and every run left on a pad
    (needs a uniform pad drop, control 12-04 rule 2)."""
    from collections import deque
    DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)),
            ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))
    out, rep = [], []
    for name, hexes, targets in lines:
        if not name.startswith("target:"):
            out.append((name, hexes, targets))
            continue
        blk = [_hex_blocked(guard_px, X0, c, r) for c, r in hexes]
        new_h, new_t = [], []
        i = 0
        n = len(hexes)
        while i < n:
            if not blk[i]:
                new_h.append(hexes[i])
                new_t.append(targets[i] if targets else None)
                i += 1
                continue
            j = i
            while j < n and blk[j]:
                j += 1
            if i == 0 or j >= n:
                rep.append({"line": name, "run": [list(hexes[i]), list(hexes[j - 1])], "result": "left (line end on a pad)"})
                for k in range(i, j):
                    new_h.append(hexes[k])
                    new_t.append(targets[k] if targets else None)
                i = j
                continue
            a, b = hexes[i - 1], hexes[j]
            win = hexes[max(i - 4, 0):min(j + 4, n)]
            allowed = set(win)
            for _ in range(REROUTE_HEX):
                allowed |= {(c + dc, r + dr) for c, r in allowed for dc, dr in DIRS[c & 1]}
            allowed = {h for h in allowed if not _hex_blocked(guard_px, X0, *h)} | {a, b}
            prev = {a: None}
            dq = deque([a])
            while dq:
                cur = dq.popleft()
                if cur == b:
                    break
                for dc, dr in DIRS[cur[0] & 1]:
                    m = (cur[0] + dc, cur[1] + dr)
                    if m in allowed and m not in prev:
                        prev[m] = cur
                        dq.append(m)
            if b in prev:
                path = []
                cur = prev[b]
                while cur is not None and cur != a:
                    path.append(cur)
                    cur = prev[cur]
                path = path[::-1]
                ta = targets[i - 1] if targets else None
                for h in path:
                    new_h.append(h)
                    new_t.append(ta)
                rep.append({"line": name, "run": [list(hexes[i]), list(hexes[j - 1])], "result": "rerouted",
                            "new": [list(h) for h in path]})
            else:
                rep.append({"line": name, "run": [list(hexes[i]), list(hexes[j - 1])], "result": "no reroute within 2 hexes"})
                for k in range(i, j):
                    new_h.append(hexes[k])
                    new_t.append(targets[k] if targets else None)
            i = j
        out.append((name, new_h, new_t if targets else None))
    return out, rep


CARVE_PASSES = 10          # d9d: lines carved jointly; a later line's valley wall must not break an earlier line's descent


def _hex_centre_steps(E, hexes, frozen, X0):
    """(steps not strictly down at free hex centres, steps not down where either end is frozen)"""
    ny, nx = E.shape
    free = fz = 0
    prev = None
    for c_, r_ in hexes:
        y, x = (CL.ROWS_HEX - r_) * 8, 8 * c_ + 4 - X0
        if not (0 <= y < ny and 0 <= x < nx):
            prev = None
            continue
        cur = (float(E[y, x]), bool(frozen[max(y - 3, 0):y + 4, max(x - 3, 0):x + 4].any()))
        if prev is not None and cur[0] >= prev[0]:
            if cur[1] or prev[1]:
                fz += 1
            else:
                free += 1
        prev = cur
    return free, fz


def carve_rivers(E, lines, frozen, bm, flo, X0, g=None):
    """d9d: repeated passes over all lines until no free hex step climbs (each pass reads the field the previous
    lines left, so a line re-descends through a neighbour's valley wall). Returns the per-line report."""
    g = g or (lambda k: globals()[k])
    passes = []
    for it in range(g("CARVE_PASSES")):
        rep = _carve_pass(E, lines, frozen, bm, flo, X0, g)
        st = [_hex_centre_steps(E, hexes, frozen, X0) for _, hexes, _ in lines]
        passes.append(sum(a for a, _ in st))
        if passes[-1] == 0 and it > 0:
            break
    for r_, (a, b) in zip(rep, st):
        r_["hex_steps_not_down"] = a + b
        r_["not_down_free"] = a
        r_["not_down_on_frozen"] = b
    log("carve passes: free climbs after each pass", passes)
    return rep


def _carve_pass(E, lines, frozen, bm, flo, X0, g=None):
    """carve each line strictly downhill (in order) with the vanilla valley cross-section; steep gorge walls inside
    mountain bodies. E: east block float32 (modified in place). Returns per-line report."""
    g = g or (lambda k: globals()[k])
    ny, nx = E.shape
    rep = []
    for name, hexes, targets in lines:
        ys, xs, ki = _line_px(hexes, X0)
        ok = (ys >= 0) & (ys < ny) & (xs >= 0) & (xs < nx)
        ys, xs, ki = ys[ok], xs[ok], ki[ok]
        if len(ys) < 2:
            continue
        h = E[ys, xs].astype("f8")
        fz = frozen[ys, xs]
        fl = flo[ys, xs].astype("f8")
        bed = np.empty_like(h)
        climbs = 0
        prev = None
        prev_free = None          # d9i: the free bed descends from the last FREE bed, not from a pad the line grazed
        for i in range(len(h)):
            cap = h[i]
            if targets is not None and ki[i] < len(targets) and targets[ki[i]] is not None:
                cap = min(cap, targets[ki[i]])
            if fz[i]:
                b = h[i]
                if prev is not None and b > prev:
                    climbs += 1
                if prev_free is not None:
                    prev_free -= g("BED_DROP_PX")
            else:
                b = cap if prev_free is None else min(prev_free - g("BED_DROP_PX"), cap)
                if b < fl[i]:
                    b = fl[i]
                    if prev is not None and b >= prev:
                        climbs += 1
            bed[i] = b
            prev = b
            if not fz[i]:
                prev_free = b
        y0, y1 = max(int(ys.min() - g("CARVE_REACH_PX")) - 2, 0), min(int(ys.max() + g("CARVE_REACH_PX")) + 3, ny)
        x0, x1 = max(int(xs.min() - g("CARVE_REACH_PX")) - 2, 0), min(int(xs.max() + g("CARVE_REACH_PX")) + 3, nx)
        L = np.zeros((y1 - y0, x1 - x0), bool)
        B = np.full(L.shape, np.inf, "f4")
        np.minimum.at(B, (ys - y0, xs - x0), bed.astype("f4"))
        L[ys - y0, xs - x0] = True
        d, (iy, ix) = ndi.distance_transform_edt(~L, return_indices=True)
        bn = B[iy, ix]
        dd = np.maximum(d - g("BED_HALF_PX"), 0.0)
        wall = g("VALLEY_RMAX") * (1.0 - np.exp(-dd / g("VALLEY_L")))
        wb = bm[y0:y1, x0:x1]
        wall = np.where(wb, np.maximum(wall, g("GORGE_WALL") * dd), wall)
        cut = bn + wall
        sub = E[y0:y1, x0:x1]
        sdiff = sub - cut
        k = g("CARVE_SOFT")
        # d9e: soft-plus without the -k/2 offset. The offset version went negative below the cut surface and RAISED the
        # ground there (up to k/2), so a later line lifted an earlier line's bed back up (d9d: 43 free climbs left)
        # d9g: C1 Huber ramp: 0 at or below the cut surface (never raises, never nibbles a neighbour's bed), quadratic
        # over the first k, then linear. Both soft-plus forms moved ground at the surface every pass (d9e/d9f never settled)
        sp = np.maximum(sdiff, 0.0)
        c = np.where(sp < k, sp * sp / (2.0 * k), sp - 0.5 * k)
        fade = 1.0 - smoothstep((d - (g("CARVE_REACH_PX") - 24.0)) / 24.0)
        fzs = frozen[y0:y1, x0:x1]
        new = sub - c * fade
        floor_ = d <= g("BED_HALF_PX")
        new = np.where(floor_, np.minimum(new, bn), new)
        new = np.maximum(new, flo[y0:y1, x0:x1])
        new = np.where(fzs, sub, new)
        cutmax = float((sub - new).max())
        E[y0:y1, x0:x1] = new
        # strict-downhill check on the hex centres
        hc = [E[(CL.ROWS_HEX - r) * 8, 8 * c_ + 4 - X0] for c_, r in hexes
              if 0 <= (CL.ROWS_HEX - r) * 8 < ny and 0 <= 8 * c_ + 4 - X0 < nx]
        up = int(sum(1 for a_, b_ in zip(hc[:-1], hc[1:]) if b_ >= a_))
        rep.append({"line": name, "hexes": len(hexes), "max_cut": round(cutmax), "bed_climbs_at_frozen_or_floor": climbs,
                    "hex_steps_not_down": up})
        del d, iy, ix, bn, wall, cut, sdiff, c, new
    return rep


def _qh_gates(b):
    """mislead + D6 with the 青海湖 footprint left out (control 12-04: the footprint becomes lake again in water's
    logic; in the official logic it is ppd 2 lake ground, which the gates would read as a 'low mountain')."""
    ml = CL.Mislead(b)
    d6 = CL.D6Gate(b)
    foot = getattr(b, "qh_foot_hex", None)
    if foot is not None and foot.any():
        d6.ppd = d6.ppd.copy()
        d6.ppd[foot] = 1
    c0, _c1, r0, _r1 = CL.GM_BOX

    def mis(hq):
        cnt, _sc, lowb, highw = ml.scan(hq)
        cnt = dict(cnt)
        if foot is not None and foot.any():
            fm = foot[r0:r0 + lowb.shape[0], c0:c0 + lowb.shape[1]]
            cnt["blocked_low_qinghai"] = int((lowb & fm).sum())
            cnt["walk_high_qinghai"] = int((highw & fm).sum())
            cnt["blocked_low"] = int((lowb & ~fm).sum())
            cnt["walk_high"] = int((highw & ~fm).sum())
        return cnt
    return mis, d6


def _geodesic(cost, seeds, start=None):
    """8-neighbour Dijkstra: least sum of per-px cost x step length from the seed px (cost read as the mean of both
    px), starting from `start` at each seed (default 0). Small windows only (青海湖 basin)."""
    import heapq
    ny_, nx_ = cost.shape
    D = np.full(cost.shape, np.inf, "f8")
    hp = []
    for y_, x_ in zip(*np.nonzero(seeds)):
        D[y_, x_] = 0.0 if start is None else float(start[y_, x_])
        hp.append((D[y_, x_], int(y_), int(x_)))
    heapq.heapify(hp)
    nb = [(dy, dx, math.hypot(dy, dx)) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx]
    while hp:
        d_, y_, x_ = heapq.heappop(hp)
        if d_ > D[y_, x_]:
            continue
        c0 = cost[y_, x_]
        for dy, dx, ln in nb:
            yy, xx = y_ + dy, x_ + dx
            if 0 <= yy < ny_ and 0 <= xx < nx_:
                nd = d_ + 0.5 * (c0 + cost[yy, xx]) * ln
                if nd < D[yy, xx]:
                    D[yy, xx] = nd
                    heapq.heappush(hp, (nd, yy, xx))
    return D


def _qh_window(base, pad):
    X0 = CL.X_EAST_PX
    rr, cc = np.nonzero(base.qh_foot_hex)
    y0 = max((CL.ROWS_HEX - rr.max()) * 8 - 4 - pad, 0)
    y1 = min((CL.ROWS_HEX - rr.min()) * 8 + 4 + pad, base.frozen.shape[0])
    x0 = max(8 * cc.min() - X0 - pad, 0)
    x1 = min(8 * cc.max() + 8 - X0 + pad, base.frozen.shape[1])
    return y0, y1, x0, x1


def _qh_cost(base, t, y0, y1, x0, x1):
    X0 = CL.X_EAST_PX
    hr, hc = px_index(base.frozen.shape[0], X0, X0 + base.frozen.shape[1])
    body = (t == 2)[hr[y0:y1]][:, hc[x0:x1]]
    return np.where(ndi.gaussian_filter(body.astype("f4"), 4) > 0.5, QH_COST_BODY, QH_COST_WALK).astype("f8")


def qinghai_lake_cells(base, t):
    """the final 青海湖 lake hexes (cached on base): footprint cells at most QH_KEEP_ABOVE over the level, whose 16 px
    shore can stand at level + apron top without a wall against frozen low ground (slope-limited geodesic from it)."""
    if getattr(base, "_qh_lake", None) is not None:
        return base._qh_lake
    X0 = CL.X_EAST_PX
    L = QH_LEVEL
    E = base.hq[:, X0:]
    y0, y1, x0, x1 = _qh_window(base, QH_REACH_PX)
    W = E[y0:y1, x0:x1].astype("f8")
    Z = base.frozen[y0:y1, x0:x1]
    top = L + QH_APRON[-1]
    seeds = Z & (W < top)
    U = _geodesic(_qh_cost(base, t, y0, y1, x0, x1), seeds, start=W) if seeds.any() else np.full(W.shape, np.inf)
    disc = np.hypot(*np.mgrid[-16:17, -16:17]) <= QH_APRON_PX
    rim_ok = ndi.minimum_filter(U, footprint=disc) >= top
    lake = np.zeros_like(base.qh_foot_hex)
    rows = []
    for r, c in zip(*np.nonzero(base.qh_foot_hex)):
        y, x = (CL.ROWS_HEX - r) * 8, 8 * c + 4 - X0
        mean = float(E[y - 4:y + 4, x - 4:x + 4].mean())
        ok_h = mean <= L + QH_KEEP_ABOVE
        ok_rim = bool(rim_ok[y - y0, x - x0])
        if ok_h and ok_rim:
            lake[r, c] = True
        rows.append((int(c), int(r), int(mean), "lake" if ok_h and ok_rim else ("land: high" if not ok_h else
                                                                                 "land: rim to the frozen valley")))
    base._qh_lake = lake
    base._qh_rows = rows
    return lake


def qinghai_basin(H, base, pick, bm, frozen, g):
    """青海湖 on the plateau (control 12-04): lake px = level - 500; outside, the ground is held between a lower bound
    (Van apron above the level for 16 px, then falling at the slope limits) and an upper cap (the same apron, then
    rising at the slope limits): low ground next to the shore is raised (the gorge is filled), high ground is cut
    back. Frozen px keep their heights; neither bound may make a wall at them."""
    lake = pick(base._qh_lake)
    L = g("QH_LEVEL")
    y0, y1, x0, x1 = _qh_window(base, int(g("QH_REACH_PX")))
    Hw = H[y0:y1, x0:x1].astype("f8")
    Lk, Z = lake[y0:y1, x0:x1], frozen[y0:y1, x0:x1]
    t = base._qh_t
    cost = _qh_cost(base, t, y0, y1, x0, x1)
    d = ndi.distance_transform_edt(~Lk)
    ap = np.asarray(g("QH_APRON"), "f8")
    apx = np.linspace(0, g("QH_APRON_PX"), len(ap))
    apron = L + np.interp(np.minimum(d, g("QH_APRON_PX")), apx, ap)
    ring = (d > 0) & (d <= g("QH_APRON_PX"))
    G = _geodesic(cost, Lk | ring)
    G16 = np.where(d <= g("QH_APRON_PX"), 0.0, G)
    cap = ndi.gaussian_filter(apron + G16, g("QH_CAP_SMOOTH_PX"))
    lo = ndi.gaussian_filter(apron - G16, g("QH_CAP_SMOOTH_PX"))
    # neither bound may wall a frozen px: highest reachable from frozen low ground, lowest reachable from frozen high
    seeds = Z & ~Lk
    if seeds.any():
        hmax = float(Hw[seeds].max())
        Up = _geodesic(cost, seeds, start=Hw)
        Dn = hmax - _geodesic(cost, seeds, start=hmax - Hw)
        lo = np.minimum(lo, Up)
        cap = np.maximum(cap, Dn)
    new = -smax(-Hw, -cap, g("QH_SOFT_K"))
    new = np.minimum(new, Hw)
    new = np.maximum(new, smax(new, lo, g("QH_SOFT_K")))
    new = np.where(Lk, L - g("QH_DEPTH"), new)
    new = np.where(Z, Hw, new)
    dh = new - Hw
    rows = base._qh_rows
    rep = {"level": L, "lake_hex": int(base._qh_lake.sum()), "footprint_hex": int(base.qh_foot_hex.sum()),
           "land_high": sum(1 for x in rows if x[3] == "land: high"),
           "land_rim": sum(1 for x in rows if x[3].startswith("land: rim")),
           "px_raised": int((dh > 1).sum()), "px_lowered": int((dh < -1).sum()),
           "max_raise": int(dh.max()), "max_cut": int(-dh.min()), "frozen_px_in_window": int(Z.sum()),
           "cells": rows}
    H = H.copy()
    H[y0:y1, x0:x1] = new
    return H, rep


def finish_qinghai(base, heights, lines):
    """Restore the lake and apron after the global slope, blur and river passes."""
    footprint = getattr(base, "qh_foot_hex", None)
    if footprint is None or not footprint.any():
        return
    y0, y1, x0, x1 = _qh_window(base, QH_REACH_PX)
    x_east = CL.X_EAST_PX
    strip = np.s_[y0:y1, x0 + x_east:x1 + x_east]
    hr, hc = px_index(heights.shape[0], x0 + x_east, x1 + x_east)
    lake = base._qh_lake[hr[y0:y1]][:, hc]
    frozen = base.frozen[y0:y1, x0:x1]
    original = base.hq[strip]
    patch = heights[strip].astype("f4")
    lake_dist = ndi.distance_transform_edt(~lake)
    shore = (lake_dist > 0) & (lake_dist <= QH_APRON_PX)

    # Preserve original relief at fixed foundations and taper the correction
    # into the generated valley. Leave carved river beds at their checked heights.
    watercourse = np.zeros_like(frozen)
    for _, cells in lines:
        row, col, _ = _line_px(cells, x_east)
        inside = (row >= y0) & (row < y1) & (col >= x0) & (col < x1)
        watercourse[row[inside] - y0, col[inside] - x0] = True
    frozen_dist = ndi.distance_transform_edt(~frozen)
    by_foundation = 1 - smootherstep((frozen_dist - 3) / 13)
    near_lake = 1 - smootherstep((lake_dist - 160) / 32)
    away_from_river = smootherstep(ndi.distance_transform_edt(~watercourse) / 5)
    patch += (original - patch) * by_foundation * near_lake * away_from_river

    # Use the measured apron and fade its correction over the next 12 pixels.
    ring_dist, (iy, ix) = ndi.distance_transform_edt(~shore, return_indices=True)
    offsets = np.interp(lake_dist, np.linspace(0, QH_APRON_PX, len(QH_APRON)), QH_APRON)
    correction = (QH_LEVEL + offsets - patch)[iy, ix]
    patch += correction * (1 - smootherstep(ring_dist / 12)) * away_from_river
    patch[lake] = QH_LEVEL - QH_DEPTH
    edit = ~frozen & ~watercourse
    heights[strip][edit] = np.clip(np.rint(patch[edit]), 0, 65535).astype(np.uint16)


def generate(base, P=None):
    """Return the new full-size uint16 height map and a report."""
    P = P or {}
    g = lambda k: P.get(k, globals()[k])  # noqa: E731
    rng = np.random.default_rng(SEED)
    hq = base.hq
    ny = hq.shape[0]
    X0 = CL.X_EAST_PX
    E0 = hq[:, X0:].astype("f4")
    nx = E0.shape[1]
    cls = hex_classes(base)
    hr, hc = px_index(ny, X0, X0 + nx)
    log("hex classes: body hexes", int(cls["body"][:, 940:].sum()), "fragments opened", int(cls["frag"][:, 940:].sum()),
        "fragments kept (raised)", int(cls["frag_kept"][:, 940:].sum()))
    pick = lambda a: a[hr][:, hc]  # noqa: E731
    body_raw = pick(cls["body"])
    # valley skeleton: rivers (lines + logic river bits) and roads
    lines = _read_lines(base)
    gpx = np.zeros_like(base.frozen)
    for k_ in ("guards", "ppd_5_6_9", "mogao"):
        if k_ in base.parts:
            gpx |= base.parts[k_]
    lines, reroutes = reroute_lines_v2(lines, gpx, X0, town_px=ndi.binary_dilation(base.g_towns, iterations=int(GUARD_PAD_PX)),
                                       wall_px=base.g_other, wide=g("REROUTE_WIDE_HEX"))
    lines = [(n_, *_unloop(hx, t_)) for n_, hx, t_ in lines]
    # line ends on frozen ground: the carved line starts at the first free hex and ends at the last land hex (d9i:
    # sources on a town pad or in a lake basin, mouths next to water or over a raised water floor)
    wz = base.parts["water_band"] | base.parts.get("lake_basins", np.zeros_like(base.frozen))
    wzw = wz | base.wet

    def _wet_end(c_, r_):
        y_, x_ = (CL.ROWS_HEX - r_) * 8, 8 * c_ + 4 - X0
        if not (0 <= y_ < ny and 0 <= x_ < nx):
            return True
        return _hex_blocked(wzw, X0, c_, r_, rad=12)
    for li, (n_, hx, t_) in enumerate(lines):
        k = len(hx)

        def _raised(c_, r_):
            y_, x_ = (CL.ROWS_HEX - r_) * 8, 8 * c_ + 4 - X0
            return 0 <= y_ < ny and 0 <= x_ < nx and base.level[y_, x_] > CL.SEA_LEVEL_U16 + 100
        while k > 2 and (_wet_end(*hx[k - 1]) or _raised(*hx[k - 1])):
            k -= 1
        if k < len(hx):
            reroutes.append({"line": n_, "run": [list(hx[k]), list(hx[-1])], "kind": "water",
                             "result": "mouth trimmed (water band owns it)"})
        j0 = 0
        while j0 < k - 2 and (_hex_blocked(base.frozen, X0, *hx[j0]) or _wet_end(*hx[j0])):
            j0 += 1
        if j0:
            reroutes.append({"line": n_, "run": [list(hx[0]), list(hx[j0 - 1])], "kind": "source",
                             "result": "source trimmed (on a pad / lake)"})
        lines[li] = (n_, hx[j0:k], t_[j0:k] if t_ else None)
    # wall crossings (the Great Wall over the 黄河 at 1570,505-511): optional gap in the wall guard along the river
    gap_px = g("WALL_GAP_PX")
    if gap_px > 0:
        wall_runs = [r_ for r_ in reroutes if r_["kind"] == "wall"]
        if wall_runs:
            L = np.zeros_like(gpx)
            for r_ in wall_runs:
                ln = next(hx for n_, hx, _ in lines if n_ == r_["line"])
                k0, k1 = ln.index(tuple(r_["run"][0])), ln.index(tuple(r_["run"][1]))
                ys_, xs_, _ = _line_px(ln[max(k0 - 1, 0):k1 + 2], X0)
                ok_ = (ys_ >= 0) & (ys_ < ny) & (xs_ >= 0) & (xs_ < nx)
                L[ys_[ok_], xs_[ok_]] = True
            gap = ndi.distance_transform_edt(~L) <= gap_px
            gap &= base.g_other
            for k_ in ("guards",):
                base.parts[k_] &= ~gap
            base.guard &= ~gap
            base.frozen &= ~gap
            for r_ in wall_runs:
                r_["result"] = "wall gap %d px" % gap_px
            log("wall gap px", int(gap.sum()))
    del gpx
    log("reroutes", json.dumps([(r_["line"], r_["run"], r_["result"]) for r_ in reroutes]))
    skel = np.zeros((ny, nx), bool)
    for _, hexes, _t in lines:
        ys_, xs_, _ = _line_px(hexes, X0)
        k_ = (ys_ >= 0) & (ys_ < ny) & (xs_ >= 0) & (xs_ < nx)
        skel[ys_[k_], xs_[k_]] = True
    rc_ = np.argwhere(cls["road_hex"][:, 940:])
    for r_, c_ in rc_:
        y_, x_ = (CL.ROWS_HEX - r_) * 8, 8 * (c_ + 940) + 4 - X0
        if 0 <= y_ < ny and 0 <= x_ < nx:
            skel[y_, x_] = True
    dsk = ndi.distance_transform_edt(~skel).astype("f4")
    vfac = smoothstep(dsk / g("VALLEY_PX"))
    log("valley skeleton: lines", len(lines), "road hexes", len(rc_))
    walkish = pick(cls["walk"] | cls["flat_obs"] | cls["frag"])
    wet = base.wet
    frozen = base.frozen
    land = ~wet

    # 1. regional floor F from walkable land only (basins and plateaus kept, plateau blocks ramped)
    m = walkish & land & ~frozen | (frozen & land & ~body_raw)
    F, wgt = nconv(E0, m, g("FLOOR_SIGMA_PX"))
    F2, w2 = nconv(E0, m, g("FLOOR_FILL_SIGMA_PX"))
    t = smoothstep(wgt / 0.08)
    F = t * F + (1 - t) * F2
    del F2, w2, wgt
    log("floor")

    # 2. plain undulation: base relief above F, low-passed, gain, soft clip
    D, _ = nconv(E0 - F, m, g("UND_LOWPASS_PX"))
    c = g("UND_CLIP")
    D = c * np.tanh(g("UND_GAIN") * D / c)
    D = D * (g("VALLEY_KEEP") + (1.0 - g("VALLEY_KEEP")) * vfac)
    W = F + D
    del D
    log("plain")

    # 3. mountain bodies: rounded outline, signed distance, amplitude per component
    bm = ndi.gaussian_filter(body_raw.astype("f4"), g("OUTLINE_SIGMA_PX")) > 0.5
    din = ndi.distance_transform_edt(bm).astype("f4")
    dout = ndi.distance_transform_edt(~bm).astype("f4")
    sd = np.where(bm, din, -dout)
    del dout
    # amplitude per component of the range as it was before roads' cut (d9 build: the cells dropped for road_keep split
    # the 潼關 range into smaller bodies with a lower A, 6 more blocked hexes looked low); the cut cells stay unraised
    rc = pick(cls["road_cut"])
    if rc.any():
        bml = ndi.gaussian_filter((body_raw | rc).astype("f4"), g("OUTLINE_SIGMA_PX")) > 0.5
        dinl = ndi.distance_transform_edt(bml).astype("f4")
    else:
        bml, dinl = bm, din
    lab, n = ndi.label(bml, np.ones((3, 3), bool))
    idx = np.arange(1, n + 1)
    rel0 = E0 - F
    a_comp = ndi.labeled_comprehension(rel0, lab, idx, lambda v: np.percentile(v, 90), "f4", 0.0) if n else np.zeros(0)
    wmax = ndi.maximum(dinl, lab, idx) if n else np.zeros(0)
    del bml, dinl
    A = np.clip(np.asarray(a_comp) * g("A_GAIN"), g("A_MIN"), g("A_MAX"))
    # rule 2: a big range stands tall even where the base relief is low (e.g. 太白)
    if n:
        npx = ndi.sum(np.ones_like(din), lab, idx)
        A = np.maximum(A, np.minimum(g("A_SIZE_BASE") + g("A_SIZE_K") * np.sqrt(np.asarray(npx) / 64.0), g("A_MAX")))
    # a narrow body cannot carry a huge massif: A <= half-width * tan(62 deg) in u16 per px
    # d9: the cap counts the widened foot of narrow bodies; no floor above the cap (that drew outlined blobs)
    wx = np.asarray(wmax) + g("FOOT_OUT_PX") + np.clip(g("NARROW_W_PX") - np.asarray(wmax), 0, g("NARROW_W_PX"))
    A = np.minimum(A, np.maximum(wx, 4) * CL.PX_X * math.tan(math.radians(58)))
    A = np.maximum(A, 2500.0)
    Apx = np.zeros(n + 1, "f4")
    Apx[1:] = A
    Wpx = np.ones(n + 1, "f4")
    Wpx[1:] = np.maximum(wmax, 1)
    # nearest body label for the skirt outside
    _, (iy, ix) = ndi.distance_transform_edt(lab == 0, return_indices=True)
    labn = lab[iy, ix]
    del iy, ix
    # erode then blur: continuous across body boundaries, and a small body never takes a taller neighbour's A (beads)
    sz = int(2 * g("AMAP_SIGMA_PX")) | 1
    Amap = ndi.gaussian_filter(ndi.minimum_filter(Apx[labn], size=sz), g("AMAP_SIGMA_PX"))
    Wmap = ndi.gaussian_filter(ndi.minimum_filter(Wpx[labn], size=sz), g("AMAP_SIGMA_PX"))
    log("bodies", n)

    sdf = sd + g("FOOT_OUT_PX") + np.clip(g("NARROW_W_PX") - Wmap, 0, g("NARROW_W_PX"))
    foot_in = np.minimum(g("FOOT_IN_PX"), np.maximum(4.0, Wmap * 0.8))
    shoulders = smootherstep(sdf / foot_in)
    backbone = np.clip(din / Wmap, 0, 1)
    stamps = np.load(STAMPS)
    peaks = place_peaks(bm, din, sd, rng, clear=dsk < g("PEAK_CLEAR_PX"))
    S = stamp_field(bm.shape, peaks, stamps, rng)
    log("peaks", len(peaks))
    grooves = 1 + (0.045 * np.sin(din * 0.21 + sd * 0.0) * 0)  # reserved
    shape = shoulders * (g("SHOULDER") + g("BACKBONE") * backbone + g("PEAKS") * S)
    # continuous everywhere: the mountain stands on a level that blends from the plain surface W (outer skirt edge) to
    # the floor F (up the ramp), and the skirt term is 0 at the outer edge, so H meets W without a step
    sk = g("SKIRT_PX")
    tex = ridged_texture(sd.shape, SEED + 7)
    # foothills: walkable ground near a range is raised (concave, fading out over FOOTHILL_PX), with texture
    # (fh is defined everywhere and is constant from the skirt edge inwards, so the bodies stand on it: no moat)
    fh_t = np.clip(1.0 + (sdf + sk) / g("FOOTHILL_PX"), 0, 1)
    fh = np.minimum(Amap * g("FOOTHILL_SHARE"), g("FOOTHILL_MAX")) * smoothstep(fh_t) * (0.75 + 0.25 * tex) * vfac
    W = W + fh + g("TEX_AMP") * tex * (1 - smoothstep(sdf / foot_in + 1))
    lvl = W + (F + fh - W) * smoothstep((sdf + sk) / (sk + foot_in))
    del fh, fh_t
    rise = np.where(sdf >= 0, shape + g("SKIRT_SHARE") * smoothstep(1 - sdf / sk),
                    g("SKIRT_SHARE") * smoothstep(1 + sdf / sk))
    M = lvl + Amap * rise * (1.0 + g("TEX_BODY") * tex * smoothstep(sdf / foot_in))
    del shoulders, backbone, S, shape, grooves, foot_in, lvl, rise, tex
    kk = g("SMAX_K") * smoothstep((sdf + sk) / sk)
    H = np.where(sdf > -sk, smax(W, M, kk), W)
    del kk
    ramp_interior = sdf > 1.0          # the whole (widened) foot ramp belongs to the body for the slope guard
    del sdf
    del M, W
    log("compose")
    qh_rep = None
    if getattr(base, "qh_foot_hex", None) is not None and base.qh_foot_hex.any():
        H, qh_rep = qinghai_basin(H, base, pick, bm, frozen, g)
        log("qinghai basin", json.dumps(qh_rep))

    # 4. feather into the frozen set and the water floor
    # blend toward the frozen boundary heights carried outwards (nearest frozen px, smoothed), not toward the base
    # pixel itself: the base's own stepped walls just outside a guard would otherwise come back inside the feather
    dfz, (iy, ix) = ndi.distance_transform_edt(~frozen, return_indices=True)
    dfz = dfz.astype("f4")
    ext = E0[iy, ix]
    # only next to guards (towns, ports, walls, sites; ppd 5/6/9): next to water and the seam keep the base pixel
    gsrc = np.zeros_like(frozen)
    for k in ("guards", "ppd_5_6_9"):
        if k in base.parts:
            gsrc |= base.parts[k]
    near_guard = gsrc[iy, ix]
    del iy, ix
    ext = np.where(frozen | ~near_guard, E0, ndi.gaussian_filter(ext, 3.0))
    del near_guard, gsrc
    b = smootherstep(dfz / g("FROZEN_FEATHER_PX"))
    H = ext + b * (H - ext)
    del ext
    flo = np.minimum(E0, base.level + g("FLOOR_ABOVE_WATER"))
    H = np.maximum(H, np.where(frozen, E0, flo))
    H[frozen] = E0[frozen]
    outlets = breach_outlets(H, X0, cls, frozen, log, getattr(base, "guard_hex", None))
    new = hq.copy()
    new[:, X0:] = np.clip(np.rint(H), 0, 65535).astype(np.uint16)
    del H, b
    log("feather")

    # 5. slope guard outside the body interior (bodies may stay steep, rule 2)
    # the whole foot ramp belongs to the body (rule 2: bodies may be steep); guarding only part of it leaves a ledge
    interior = ramp_interior
    base.hq_prev = base.hq
    base.hq = new
    try:
        new2, rep = CL.solve(base, k_carve=0.5, trigger_deg=55.0, walk_no_raise=False, extra_frozen=interior,
                             schedule=[{"cap_deg": 51, "smooth_px": 1.5}, {"cap_deg": 50, "smooth_px": 0, "grow_px": 24},
                                       {"cap_deg": 49, "smooth_px": 0, "grow_px": 24}])
    finally:
        base.hq = base.hq_prev
        del base.hq_prev
    log("slope guard", json.dumps(rep)[:200])
    # 6. light final smoothing of the editable field (steps / creases), faded to zero at the frozen set
    Ec = new2[:, X0:].astype("f4")
    Es = ndi.gaussian_filter(Ec, g("FINAL_SMOOTH_PX"))
    wsm = smoothstep(dfz / 6.0)
    Ec = Ec + wsm * (Es - Ec)
    del Es, wsm
    Ec = np.maximum(Ec, np.where(frozen, Ec, flo))
    # 7. valley skeleton: carve the river lines strictly downhill (vanilla cross-section, gorges in bodies)
    rivers = carve_rivers(Ec, lines, frozen, bm, flo, X0, g)
    Ec[frozen] = E0[frozen]
    new2 = new2.copy()
    new2[:, X0:] = np.clip(np.rint(Ec), 0, 65535).astype(np.uint16)
    del Ec, dfz, flo
    log("smooth + rivers", json.dumps([(r_["line"], r_["max_cut"], r_["hex_steps_not_down"]) for r_ in rivers]))
    info = {"qinghai_basin": qh_rep, "bodies": int(n), "peaks": len(peaks), "A_p50": float(np.median(A)) if n else 0,
            "A_p90": float(np.percentile(A, 90)) if n else 0, "solve": rep, "outlets": outlets, "rivers": rivers, "reroutes": reroutes,
            "lines": [(nm, [list(h) for h in hx]) for nm, hx, _t in lines],
            "extra_body_hexes": int(cls["extra"][:, 940:].sum())}
    return new2, info, dict(bm=bm, sd=sd, cls=cls, peaks=peaks)


def write_fragments(cls, path):
    """CELLS.csv for pass_cells.py (col,row,pass,note): the impassable fragments the heights treat as plain."""
    rr, cc = np.nonzero(cls["frag"])
    lab = cls["lab"]
    with open(path, "w") as f:
        f.write("col,row,pass,note\n")
        for r, c in sorted(zip(rr.tolist(), cc.tolist()), key=lambda t: (t[1], t[0])):
            f.write(f"{c},{r},1,v2 fragment comp {int(lab[r, c])} size {int(cls['size'][lab[r, c]])}\n")
    return len(rr)


RIVER_HOLD_PX = 12.0      # compensation cones stay off the carved river valleys (strict downhill holds)


def river_hold_mask(shape, lines):
    """east px within RIVER_HOLD_PX of a carved line (hex-centre polyline)."""
    m = np.zeros(shape, bool)
    for _nm, hx in lines:
        pts = [((CL.ROWS_HEX - r) * 8, 8 * c + 4 - CL.X_EAST_PX) for c, r in hx]
        for (y0, x0), (y1, x1) in zip(pts, pts[1:] or pts):
            n_ = int(max(abs(y1 - y0), abs(x1 - x0))) + 1
            yy = np.clip(np.rint(np.linspace(y0, y1, n_)).astype(int), 0, shape[0] - 1)
            xx = np.clip(np.rint(np.linspace(x0, x1, n_)).astype(int), 0, shape[1] - 1)
            m[yy, xx] = True
    return ndi.distance_transform_edt(~m) <= RIVER_HOLD_PX


LIFT_ROUNDS = 6
LIFT_CONE_DEG = 40.0
LIFT_ROUND_PX = 4.0
LIFT_WINDOW_PX = 40
LIFT_MAX = 4000.0
LIFT_MARGIN = 0.12


def lift_low(b, ml, new, hold, log=print, skip_hex=None):
    """bring the misleading-landform blocked_low count back to the base: impassable hexes that read 'low' only in
    the candidate get a smooth dome (40 deg flank, rounded top), lifting px of impassable ground only (walkable px,
    frozen px and the river valleys `hold` never move, so walk_high and the strict-downhill rivers are untouched).
    Cheapest hexes first (smallest score deficit), re-measured each round."""
    c0, _c1, r0, _r1 = CL.GM_BOX
    X0 = CL.X_EAST_PX
    cnt0, _s0, lb0, _h0 = ml.scan(b.hq)
    fm = np.zeros(lb0.shape, bool)
    if skip_hex is not None:
        fm = skip_hex[r0:r0 + lb0.shape[0], c0:c0 + lb0.shape[1]]
    lb0 = lb0 & ~fm
    cnt0 = {"blocked_low": int(lb0.sum())}
    cut = ml.ref["cutoff"]
    gk = math.tan(math.radians(LIFT_CONE_DEG))
    rad = LIFT_WINDOW_PX
    yy, xx = np.mgrid[-rad:rad + 1, -rad:rad + 1]
    d0 = LIFT_ROUND_PX * CL.PX_X
    dist = (np.sqrt((xx * CL.PX_X) ** 2 + (yy * CL.PX_X) ** 2 + d0 * d0) - d0) * gk
    E = new[:, X0:].astype("f8")
    movable = ~np.isin(b.types, (0, 3, 4, 7)) & ~b.frozen & ~hold
    rows = []
    for rnd in range(LIFT_ROUNDS + 1):
        cur = new.copy()
        cur[:, X0:] = np.clip(np.rint(E), 0, 65535).astype(np.uint16)
        cnt, sc, lb, _hw = ml.scan(cur)
        lb = lb & ~fm
        cnt = {"blocked_low": int(lb.sum()), "walk_high": cnt["walk_high"]}
        rows.append({"round": rnd, "blocked_low": cnt["blocked_low"], "walk_high": cnt["walk_high"]})
        log("lift_low", rows[-1])
        if cnt["blocked_low"] <= cnt0["blocked_low"] or rnd == LIFT_ROUNDS:
            break
        r, c = np.nonzero(lb & ~lb0)
        need = cut - sc[r, c] + LIFT_MARGIN
        k = max(3 * (cnt["blocked_low"] - cnt0["blocked_low"]), 8)
        done = 0
        for i in np.argsort(need):
            px, py = 8 * (c[i] + c0) + 4 - X0, (CL.ROWS_HEX - (r[i] + r0)) * 8
            if not movable[py, px]:
                continue
            top = E[py, px] + min(need[i] * 4000.0, LIFT_MAX)
            ya, yb = max(0, py - rad), min(E.shape[0], py + rad + 1)
            xa, xb = max(0, px - rad), min(E.shape[1], px + rad + 1)
            cone = top - dist[ya - (py - rad):yb - (py - rad), xa - (px - rad):xb - (px - rad)]
            sub = E[ya:yb, xa:xb]
            mv = movable[ya:yb, xa:xb]
            sub[mv] = np.maximum(sub[mv], cone[mv])
            done += 1
            if done >= k:
                break
        if not done:
            break
    out = new.copy()
    out[:, X0:] = np.clip(np.rint(E), 0, 65535).astype(np.uint16)
    return out, {"base": {"blocked_low": cnt0["blocked_low"]}, "rounds": rows,
                 "changed_px": int((out != new).sum())}


def generate_final(base):
    new, info, aux = generate(base)
    hold = river_hold_mask(base.frozen.shape, info["lines"])
    new, info["lift_low"] = lift_low(base, CL.Mislead(base), new, hold, log,
                                     skip_hex=getattr(base, "qh_foot_hex", None))
    finish_qinghai(base, new, info["lines"])
    return new, info, aux


def apply_v2(base_pack, out_pack):
    """full step: heights + every derived member, mountain decals re-placed; refuses (exit 2) when a gate it owns is
    worse than the base. Gates run by the caller afterwards: verify_v2, gates_post.sh, mapcheck D1-D7 after reground."""
    t0 = time.time()
    base_pack, out_pack = Path(base_pack).resolve(), Path(out_pack).resolve()
    assert base_pack != out_pack
    log("base", base_pack, CL.fsha(base_pack)[:8])
    b = V2Base(base_pack)
    new, info, aux = generate_final(b)
    old = b.hq
    chg = old != new
    assert not chg[:, :CL.WEST_CUT_HEX * 8].any(), "west of the seam changed"
    assert not chg[:, CL.X_EAST_PX:][b.frozen].any(), "frozen pixel changed"
    write_fragments(aux["cls"], Path(str(out_pack) + ".cells_fragments.csv"))
    from pack import Pack
    src = Pack(base_pack)
    rd = lambda n: src.read(src.get(n))  # noqa: E731
    work = out_pack.parent / (out_pack.name + ".work")
    work.mkdir(parents=True, exist_ok=True)
    d = new.astype("i4") - old
    rep = {"base": str(base_pack), "base_sha256": CL.fsha(base_pack), "script_sha256": CL.fsha(Path(__file__)),
           "generate": info,
           "height": {"changed_px": int(chg.sum()), "raised": int((d > 0).sum()), "lowered": int((d < 0).sum()),
                      "min": int(d.min()), "max": int(d.max())}}
    del d
    repl = {}
    hq_raw = rd(CL.M_HQ)
    assert len(hq_raw) == 128 + old.nbytes
    repl[CL.M_HQ] = hq_raw[:128] + new.tobytes()
    repl[CL.M_LQ], rep["lq_cells"] = CL.lq_patch(rd(CL.M_LQ), old, new)
    log("lq")
    repl[CL.M_CHMF], rep["chmf_samples"] = CL.chmf_patch(rd(CL.M_CHMF), old, new, work)
    log("chmf")
    repl[CL.M_NRM], rep["normal_blocks"] = CL.patch_normals(rd(CL.M_NRM), old, new)
    log("normals")
    traw, rep["tiles"] = CL.patch_tiles(rd(CL.M_TILES), old, new)
    log("tiles widened", rep["tiles"])
    # decals stay with heights_derive (control 12-04): old east mountain decals kept, hmin/hmax widened only
    repl[CL.M_TILES] = traw
    del traw
    repl[CL.M_TREES], rep["trees"] = CL.patch_trees(rd(CL.M_TREES), old, new)
    log("trees", rep["trees"])
    CL.write_pack(base_pack, out_pack, repl)
    os.rmdir(work)
    del repl
    ml, d6 = _qh_gates(b)
    rep["mislead"] = {"base": ml(old), "out": ml(new)}
    rep["mapcheck_d6"] = {"base": d6(old), "out": d6(new)}
    rep["basin_check"] = {"base": basin_check(old), "out": basin_check(new)}
    rep["out_sha256"] = CL.fsha(out_pack)
    rep["seconds"] = round(time.time() - t0)
    Path(str(out_pack) + ".receipt.json").write_text(json.dumps(rep, indent=1, default=float))
    print("HEIGHTS_STEP_DONE", rep["out_sha256"][:8], "changed_px", rep["height"]["changed_px"],
          "mislead", json.dumps(rep["mislead"]), "d6", json.dumps(rep["mapcheck_d6"]),
          flush=True)
    mb, mo = rep["mislead"]["base"], rep["mislead"]["out"]
    db, do = rep["mapcheck_d6"]["base"], rep["mapcheck_d6"]["out"]
    bad = [k for k in ("blocked_low", "walk_high") if mo[k] > mb[k]]
    bad += ["d6_" + k for k in ("blocked_low", "walk_high") if do[k] > db[k]]
    bad += ["basin"] if any(x["max_hollow_depth"] > BASIN_MAX_DIP for x in rep["basin_check"]["out"]
                            if tuple(x["seed"]) in OUTLETS_GATED) else []
    if bad:
        print("HEIGHTS_STEP_FAIL", bad)
        sys.exit(2)


def main():
    a = sys.argv[1:]
    if a and a[0] == "--demo":
        b = V2Base(a[1])
        new, info, aux = generate_final(b)
        np.save(a[2], new)
        write_fragments(aux["cls"], Path(a[2]).with_suffix(".cells_fragments.csv"))
        r = CL.slope_report(b, new)
        e = r["east_editable_not_frozen"]
        info["slope_editable"] = e
        ml, d6 = _qh_gates(b)
        info["mislead"] = {"base": ml(b.hq), "new": ml(new)}
        info["basin_check"] = {"base": basin_check(b.hq), "new": basin_check(new)}
        info["d6"] = {"base": d6(b.hq), "new": d6(new)}
        Path(a[2] + ".json").write_text(json.dumps(info, indent=1, default=float))
        print("HEIGHTS_DEMO_DONE", json.dumps({k: info[k] for k in ("bodies", "peaks", "mislead", "d6", "basin_check")}),
              "editable max", e["max"], "gt56", e["gt56"])
        return
    if len(a) == 2 and not a[0].startswith("-"):
        apply_v2(a[0], a[1])
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

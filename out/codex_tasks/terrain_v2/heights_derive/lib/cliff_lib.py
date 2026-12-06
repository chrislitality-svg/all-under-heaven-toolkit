#!/usr/bin/env python3
"""cliff_1203c: flatten over-steep East Asia cliffs (height map only), replayable on any map candidate.

  cliff_step.py BASE.pack OUT.pack          apply (deterministic: same BASE -> byte-identical OUT)
  cliff_step.py --stats PACK [JSON]         slope statistics (east, editable, per region) of PACK
  cliff_step.py --analyze BASE.pack         where the steep cells sit relative to the frozen masks

Method (no fixed delta: the heights are re-solved from BASE, so the step replays on a merged base):
  1. Slope metric = the audit's per-tile-cell angle (cliffs_gt60.json, VANILLA_SLOPE.md): tile-centre samples
     hq[2::4, 2::4], Gaussian sigma 0.65 cell, np.gradient, DX/DZ world steps, HEIGHT_SCALE.
  2. Trigger = editable tile cells steeper than TRIGGER_DEG; edit domain = trigger grown by GROW_PX, minus FROZEN.
  3. Inside each domain window solve two exact slope-limited envelopes on the hi-res pixels with a 16-neighbour
     anisotropic chamfer (world DX/DZ): CARVE = largest surface <= H with slope <= CAP_DEG, FILL = smallest surface
     >= H with slope <= CAP_DEG. A convex blend of two slope-limited surfaces is itself slope-limited, so
     H' = K_CARVE*CARVE + (1-K_CARVE)*FILL rounds the crest and lays a talus apron at the foot (no plateau, no step).
     Where the foot cannot rise (water band, floor) the carve takes the whole cut.
  4. The change is faded to 0 over FADE_PX towards frozen pixels and the domain edge; FROZEN pixels keep their value.
     Land never goes below max(its own height, local water level + FLOOR_ABOVE_WATER).
  5. Every height-derived member is patched the s12 derive_any way (lq, CHMF, seamless normals, tile hmin/hmax
     widened only) and trees standing on changed pixels are re-grounded (vertical only, west fit). camera_heightmap.png
     is not touched: the shipped map is a flat 0/1 image (same in the official 77986d2c), it carries no height floor.
     prop_marker is left to control's unified re-ground (chain-anchored). Logic members are copied byte for byte.

FROZEN: west of hex col 952; local water + 4 px; towns/ports/長城/k46/k48 guards (mt2 Window); PPD types 5/6/9;
mt2c belts (MT2C_EXTENT tile boxes + 2 cells); Mogao (the dune session's box hex 1317-1345 x 525-553 + 2, and radius 14 round 1331.16,539.10);
Yangtze estuary coast (land within 3 hex of water inside hex x 1660-1760, y 360-420, coast session).
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[4])  # repo root
import hashlib
import json
import math
import os
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(_AUH_ROOT + "")
C = ROOT / "out/codex_tasks"
sys.dont_write_bytecode = True
sys.path[:0] = [str(C / "mt2_heights/out"), str(C / "mt0_baseline/out"), str(ROOT / "tools"),
                str(ROOT / "out/build/east_geo_r6/normals"), str(ROOT / "out/build/east_geo_r6/tiles")]

import numpy as np
from scipy import ndimage as ndi

# ---------------------------------------------------------------- parameters (frozen for the delivery)
TRIGGER_DEG = 55.0        # tile cells steeper than this start an edit (target: none above 56, vanilla max 55.8)
CAP_DEG = 48.0            # hi-res slope cap inside the domain (tile metric lands below ~54)
K_CARVE = 0.5             # share of the cut taken from the crest (rest is the talus apron at the foot)
SMOOTH_PX = 3.0          # the cap acts on the Gaussian low-pass of the heights; the fine relief is added back
COMP_ROUNDS = 24
COMP_WALK_CAP = True  # lift cones never rise above walkable pixels (mapcheck D6 walk_high)
COMP_CONE_DEG = 40.0       # dome flank slope (the max of terrain and a slope-limited dome adds no steeper slope)
COMP_ROUND_PX = 4.0       # dome top radius: hyperbolic profile, neighbouring domes merge into one smooth swell
COMP_SLACK = 0
COMP_SMOOTH_PX = 3.0      # each round's lift is Gaussian-smoothed: soft swells, no knobs on the hex grid
COMP_WINDOW_PX = 72       # cone window; a cone that is still above ground at the window edge is refused
COMP_MARGIN = 0.12
COMP_MAX = 4000.0
DELTA_SMOOTH_PX = 1.5
FINAL_FIX = ({"cap_deg": 50, "smooth_px": 0, "grow_px": 16}, {"cap_deg": 49, "smooth_px": 0, "grow_px": 16})
WALK_NO_RAISE = True      # walkable pixels are never raised (no apron on plains; walk_high gate)
SCHEDULE = ({"cap_deg": 51, "smooth_px": 3.0}, {"cap_deg": 51, "smooth_px": 1.5, "grow_px": 32},
            {"cap_deg": 50, "smooth_px": 0, "grow_px": 24}, {"cap_deg": 49, "smooth_px": 0, "grow_px": 24})
GROW_PX = 48              # domain = trigger cells grown by this many hi-res px
FADE_PX = 6.0             # change fades to 0 over this many px towards frozen pixels and the domain edge
SEA_LEVEL_U16 = 3522  # tools/mapcheck SEA_LEVEL
FLOOR_ABOVE_WATER = 400.0 # land stays at least this far above the local water level (u16)
WATER_BAND_PX = 4         # frozen band round water
WEST_CUT_HEX = 952        # nothing west of this hex column changes (seam with vanilla stays exact)
BELT_MARGIN_CELLS = 2
MOGAO_HEX = (1331.163805, 539.095520)
MOGAO_RADIUS_HEX = 14.0
MOGAO_BOX_HEX = (1317, 1345, 525, 553)   # mogao_dune_1203c dune_step BOX (c0, c1, r0, r1), excluded with a margin
MOGAO_MARGIN_HEX = 2
ESTUARY_HEX = (1660, 1760, 360, 420)   # c0, c1, r0, r1 (rows from the south)
ESTUARY_SHORE_HEX = 3.0

# audit constants (audit_slopes.py)
HEIGHT_SCALE = .00014056
DX = 678.5 / 1016 / 2
DZ = 555.09 / 720 / 2
DX_U16 = DX / HEIGHT_SCALE     # u16 per tile cell along x at 45 deg
DZ_U16 = DZ / HEIGHT_SCALE
PX_X = DX_U16 / 4              # u16-equivalent run per hi-res px
PX_Z = DZ_U16 / 4

H_PX, W_PX = 7044, 16320
X_EAST_PX = 940 * 8
ROWS_HEX = 880

TX = "terrain\\campaigns\\xiyu_attila_map\\"
CM = "campaign_maps\\xiyu_attila_map\\"
M_HQ = TX + "lf_height_map.dds"
M_LQ = TX + "lf_height_map_lq.dds"
M_CHMF = TX + "lf_height_map.data"
M_NRM = TX + "lf_normal.dds"
M_CAM = CM + "camera_heightmap.png"
M_TILES = TX + "terrain.tile_list"
M_TREES = CM + "display\\trees\\trees.campaign_tree_list"
EAST_PACK = ROOT / "out/release/v18b_final/zz_xiyu_east_v8.pack"
OFFICIAL_X = ROOT / "out/release/post_beta/map/ref/official_x_77986d2c.pack"
MT2C_EXTENT = C / "mt2c_mountain_ridges/out/MT2C_EXTENT.json"

# named east mountain regions for the p95 table, hex (c0, c1, r0, r1), rows from the south
REGIONS = {
    "tianshan_west": (952, 1130, 470, 560),
    "tianshan_east": (1130, 1290, 470, 560),
    "kunlun_qilian": (1100, 1420, 380, 470),
    "tibet_himalaya": (1000, 1420, 250, 380),
    "hengduan_yunnan": (1380, 1480, 240, 362),
    "yinshan_helan": (1420, 1620, 500, 560),
    "nanling_wuyi": (1480, 1760, 250, 362),
    "khingan_changbai": (1700, 1900, 520, 700),
    "korea": (1780, 1880, 400, 520),
    "japan": (1880, 2039, 300, 560),
}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def fsha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 23), b""):
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- slope metric
def tile_slope(hq):
    """Audit metric: degrees per tile cell, shape (1760, 4080)."""
    h = np.asarray(hq[2::4, 2::4][:1760, :4080], dtype="f4")
    sm = ndi.gaussian_filter(h, .65)
    gy, gx = np.gradient(sm)
    return np.degrees(np.arctan(np.hypot(gx * (HEIGHT_SCALE / DX), gy * (HEIGHT_SCALE / DZ))))


def pct(a, q):
    return float(np.percentile(a, q)) if a.size else float("nan")


def dist_stats(v):
    v = np.asarray(v, "f4")
    return {"n": int(v.size), "p50": round(pct(v, 50), 2), "p90": round(pct(v, 90), 2), "p95": round(pct(v, 95), 2),
            "p99": round(pct(v, 99), 2), "max": round(float(v.max()) if v.size else float("nan"), 2),
            "gt45": int((v > 45).sum()), "gt55": int((v > 55).sum()), "gt56": int((v > 56).sum()), "gt60": int((v > 60).sum())}


# ---------------------------------------------------------------- inputs and masks
class Base:
    """Everything read from BASE (heights, logic, guards). Heavy: built once."""

    def __init__(self, base_pack):
        from mt_lib import Packs, Campaign
        import gate_misleading as GM
        from terrain_mt2 import Terrain, Window
        self.path = Path(base_pack)
        self.packs = Packs((self.path, EAST_PACK))
        self.ca = Campaign(self.packs, "xiyu_attila_map")
        self.hq = np.array(self.ca.height(), dtype=np.uint16)
        assert self.hq.shape == (H_PX, W_PX), self.hq.shape
        log("heights read")
        self.ter = Terrain(self.ca)
        self.logic = GM.Map(self.ca)
        self.logic.read_release_causes(GM.EAST_HEX_METADATA)
        log("terrain + logic read")
        win = Window(self.ter, self.logic, (940, 2039, 0, 879), pad=8)
        assert win.x0 <= X_EAST_PX and win.y0 == 0 and win.y1 == H_PX and win.x1 == W_PX, (win.y0, win.y1, win.x0, win.x1)
        sx = X_EAST_PX - win.x0
        self.level = win.level[:, sx:]
        self.wet = win.wet[:, sx:]
        # visible water as the game draws it (tools/mapcheck wet_px): height < 4 x lf_sea_height_map (half res) or
        # < 3522. The logic water mask above misses lakes and channels drawn only by the sea surface map, so both are
        # merged: the water band freezes px near either, and the floor keeps land >= 400 above either surface.
        sea = np.asarray(self.ca.surface())
        s4 = sea.repeat(2, 0)[:H_PX].astype(np.int32)[:, X_EAST_PX // 2:].repeat(2, 1)[:, :W_PX - X_EAST_PX] * 4
        he = self.hq[:, X_EAST_PX:].astype(np.int32)
        self.vis_wet = (he < s4) | (he < SEA_LEVEL_U16)
        self.wet = self.wet | self.vis_wet
        self.level = np.maximum(self.level, np.maximum(s4, SEA_LEVEL_U16).astype(self.level.dtype))
        del sea, s4, he
        self.guard = (win.guard | win.towns)[:, sx:]
        self.types569 = np.isin(win.types, (5, 6, 9))[:, sx:]
        self.kguard = win.k_sites[:, sx:]
        self.g_towns = win.towns[:, sx:]
        self.g_other = (win.guard & ~win.k_sites)[:, sx:]
        self.types = win.types[:, sx:]
        del win
        log("guards built")
        self.frozen, self.parts = self.frozen_mask()

    def hex_px(self, c, r):
        return 8 * np.asarray(c) + 4, (ROWS_HEX - np.asarray(r)) * 8

    def frozen_mask(self):
        h, w = H_PX, W_PX - X_EAST_PX
        yy, xx = np.ogrid[-WATER_BAND_PX:WATER_BAND_PX + 1, -WATER_BAND_PX:WATER_BAND_PX + 1]
        disk = yy ** 2 + xx ** 2 <= WATER_BAND_PX ** 2
        parts = {}
        parts["water_band"] = ndi.binary_dilation(self.wet, structure=disk)
        west = np.zeros((h, w), bool)
        west[:, :(WEST_CUT_HEX - 940) * 8] = True
        parts["west_seam"] = west
        belts = np.zeros((h, w), bool)
        for b in json.loads(MT2C_EXTENT.read_text())["belts"].values():
            r0, r1, c0, c1 = b["tile_box_r0_r1_c0_c1"]
            m = BELT_MARGIN_CELLS
            y0, y1 = max(0, (r0 - m) * 4), min(h, (r1 + m) * 4)
            x0, x1 = max(0, (c0 - m) * 4 - X_EAST_PX), min(w, (c1 + m) * 4 - X_EAST_PX)
            belts[y0:y1, x0:x1] = True
        parts["mt2c_belts"] = belts
        mx, my = self.hex_px(*MOGAO_HEX)
        rad = MOGAO_RADIUS_HEX * 8
        Y, X = np.ogrid[0:h, 0:w]
        mg = (Y - my) ** 2 + (X + X_EAST_PX - mx) ** 2 <= rad * rad
        c0, c1, r0, r1 = MOGAO_BOX_HEX
        mm = MOGAO_MARGIN_HEX
        y0, y1 = (ROWS_HEX - (r1 + mm)) * 8 - 4, (ROWS_HEX - (r0 - mm)) * 8 + 4
        x0, x1 = 8 * (c0 - mm) - X_EAST_PX, 8 * (c1 + mm + 1) - X_EAST_PX
        mg[max(0, y0):y1, max(0, x0):x1] = True
        parts["mogao"] = mg
        c0, c1, r0, r1 = ESTUARY_HEX
        ex0, ex1 = 8 * c0 - X_EAST_PX, 8 * (c1 + 1) - X_EAST_PX
        ey0, ey1 = (ROWS_HEX - r1) * 8 - 4, (ROWS_HEX - r0) * 8 + 4
        sh = int(ESTUARY_SHORE_HEX * 8)
        est = np.zeros((h, w), bool)
        sub = self.wet[max(0, ey0 - sh):ey1 + sh, ex0 - sh:ex1 + sh]
        d = ndi.distance_transform_edt(~sub)
        near = d <= sh
        est[max(0, ey0 - sh):ey1 + sh, ex0 - sh:ex1 + sh] = near
        parts["estuary_coast"] = est
        parts["guards"] = self.guard
        parts["ppd_5_6_9"] = self.types569
        frozen = np.zeros((h, w), bool)
        for v in parts.values():
            frozen |= v
        return frozen, parts

    def tile_masks(self):
        """Per tile cell (1760, 2200) east: frozen-any, belt, dry, mtn, walk."""
        def tiles_any(m):
            return m[:7040].reshape(1760, 4, 2200, 4).any(axis=(1, 3))
        out = {k: tiles_any(v) for k, v in self.parts.items()}
        out["frozen"] = tiles_any(self.frozen)
        north = np.clip((np.arange(1760) * 4 + 6) // 8 - 1, 0, ROWS_HEX - 1)
        ptype = self.logic.types[::-1][north][:, 940:].repeat(2, 1)
        reg = self.logic.regions[::-1][north][:, 940:].repeat(2, 1)
        land = (reg < self.ter.model.land_prefix()) & ~np.isin(ptype, (1, 6, 8, 9))
        wet_t = tiles_any(self.wet)
        H0 = self.hq[:7040, X_EAST_PX:].reshape(1760, 4, 2200, 4).mean(axis=(1, 3))
        dry = land & ~wet_t & (H0 >= 3522)
        out["dry"] = dry
        out["mtn"] = dry & (ptype == 2)
        out["walk"] = dry & np.isin(ptype, (0, 3, 4, 7))
        return out


# ---------------------------------------------------------------- solver
def _dirs():
    ds = []
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-2, -1, 0, 1, 2):
            if (dy, dx) == (0, 0) or math.gcd(abs(dy), abs(dx)) != 1:
                continue
            ds.append((dy, dx, math.hypot(dx * PX_X, dy * PX_Z)))
    return ds


DIRS16 = _dirs()


def envelope(H, g, carve, max_iter=4000):
    """carve: largest L <= H with L(p) <= L(q) + g*d(p,q); fill: smallest U >= H with U(p) >= U(q) - g*d."""
    E = H.astype("f8").copy()
    h, w = E.shape
    for it in range(max_iter):
        changed = False
        for dy, dx, d in DIRS16:
            ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
            xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
            src = E[ys, xs]
            dst = E[yd, xd]
            if carve:
                cand = src + g * d
                m = cand < dst - 1e-6
            else:
                cand = src - g * d
                m = cand > dst + 1e-6
            if m.any():
                dst[m] = cand[m]
                changed = True
        if not changed:
            return E, it
    raise RuntimeError("envelope did not converge")


def envelope_from(E0, g, carve, max_iter=4000):
    """carve: largest g-slope-limited surface <= E0; fill: smallest >= E0 (E0 already near-limited -> few passes)."""
    return envelope(E0, g, carve, max_iter)[0]


def smooth_delta(hq0, new, frozen):
    """Masked Gaussian of the height change (removes the chamfer facets); frozen pixels keep a zero change."""
    d = new[:, X_EAST_PX:].astype("f4") - hq0[:, X_EAST_PX:]
    m = (~frozen).astype("f4")
    ch = ndi.binary_dilation(d != 0, iterations=int(3 * DELTA_SMOOTH_PX) + 1) & ~frozen
    lab, n = ndi.label(ch)
    out = new.copy()
    E = out[:, X_EAST_PX:]
    for sl in ndi.find_objects(lab):
        y0, y1 = max(0, sl[0].start - 8), min(H_PX, sl[0].stop + 8)
        x0, x1 = max(0, sl[1].start - 8), min(d.shape[1], sl[1].stop + 8)
        dd, mm = d[y0:y1, x0:x1] * m[y0:y1, x0:x1], m[y0:y1, x0:x1]
        sm = ndi.gaussian_filter(dd, DELTA_SMOOTH_PX) / np.maximum(ndi.gaussian_filter(mm, DELTA_SMOOTH_PX), 1e-3)
        w = ch[y0:y1, x0:x1]
        base_h = hq0[y0:y1, X_EAST_PX + x0:X_EAST_PX + x1].astype("f4")
        E[y0:y1, x0:x1][w] = np.clip(np.rint(base_h + sm), 0, 65535).astype(np.uint16)[w]
    E[frozen] = hq0[:, X_EAST_PX:][frozen]
    return out


def solve(base, passes=1, **kw):
    """Repeat the pass on its own output: cells still steeper than the trigger start a new, smaller domain."""
    hq0 = base.hq
    base.hq_orig = hq0
    reps = []
    try:
        sched = kw.pop("schedule", None)
        for ip in range(passes if sched is None else len(sched)):
            kk = dict(kw)
            if sched is not None:
                kk.update(sched[ip])
            new, rep = solve_pass(base, **kk)
            reps.append(rep)
            if (new == base.hq).all():
                break
            base.hq = new
        if DELTA_SMOOTH_PX > 0:
            new = smooth_delta(hq0, new, base.frozen)
            # the smoothing must not push land under the water floor (min(original, water level + FLOOR_ABOVE_WATER))
            flo = np.minimum(hq0[:, X_EAST_PX:].astype("f8"), base.level + FLOOR_ABOVE_WATER)
            ne = new[:, X_EAST_PX:]
            low = (ne < flo) & ~base.frozen
            ne[low] = np.ceil(flo[low]).astype(np.uint16)
            base.hq = new
            for kk in FINAL_FIX:
                k2 = dict(kw)
                k2.update(kk)
                new, rep = solve_pass(base, **k2)
                reps.append(rep)
                base.hq = new
    finally:
        base.hq = hq0
        del base.hq_orig
    return new, {"passes": reps}


def solve_pass(base, trigger_deg=TRIGGER_DEG, cap_deg=CAP_DEG, k_carve=K_CARVE, grow_px=GROW_PX, walk_no_raise=False,
          mtn_cap_deg=None, extra_frozen=None, smooth_px=None):
    """Return the new uint16 height map and a report. Pure function of BASE heights + masks + parameters.

    In each window: blend = K*carve + (1-K)*fill of the raw heights; then the blend is made consistent with every
    pinned pixel (frozen, outside the domain) by a carve seeded with the pins and a fill seeded with the pins and the
    water floor. Clipping between slope-limited bounds keeps the slope limit, so the edit meets the untouched
    terrain without a seam; only pins that are steep among themselves stay steep."""
    hq = base.hq
    S = tile_slope(hq)[:, 1880:]
    tm = base.tile_masks()
    excl_t = tm["mt2c_belts"] | tm["mogao"] | tm["west_seam"]
    trig_t = (S > trigger_deg) & ~excl_t
    if mtn_cap_deg is not None:
        trig_t |= (S > mtn_cap_deg) & tm["mtn"] & ~excl_t
    trig = np.zeros((H_PX, W_PX - X_EAST_PX), bool)
    ty, tx = np.nonzero(trig_t)
    trig[ty * 4 + 2, tx * 4 + 2] = True
    frozen = base.frozen if extra_frozen is None else (base.frozen | extra_frozen)
    dom = (ndi.distance_transform_edt(~trig) <= grow_px) & ~frozen
    g = math.tan(math.radians(cap_deg))
    HE = hq[:, X_EAST_PX:]
    walk_px = None
    if walk_no_raise:
        ptype = base.types
        walk_px = np.isin(ptype, (0, 3, 4, 7))
    lab, n = ndi.label(dom, structure=np.ones((3, 3), bool))
    objs = ndi.find_objects(lab)
    newE = HE.astype("f8").copy()
    rep = {"trigger_cells": int(trig_t.sum()), "windows": n, "domain_px": int(dom.sum())}
    pad = 4
    t0 = time.time()
    for i, sl in enumerate(objs):
        y0, y1 = max(0, sl[0].start - pad), min(H_PX, sl[0].stop + pad)
        x0, x1 = max(0, sl[1].start - pad), min(W_PX - X_EAST_PX, sl[1].stop + pad)
        Hraw = HE[y0:y1, x0:x1].astype("f8")
        sp = SMOOTH_PX if smooth_px is None else smooth_px
        Hw = ndi.gaussian_filter(Hraw, sp, mode="nearest") if sp > 0 else Hraw
        Dw = lab[y0:y1, x0:x1] == i + 1
        pin = ~Dw
        H0 = getattr(base, "hq_orig", base.hq)[:, X_EAST_PX:][y0:y1, x0:x1].astype("f8")
        flo = np.minimum(H0, base.level[y0:y1, x0:x1] + FLOOR_ABOVE_WATER)
        L = envelope_from(Hw, g, True)
        U = envelope_from(Hw, g, False)
        blend = k_carve * L + (1 - k_carve) * U
        if walk_px is not None:
            blend = np.where(walk_px[y0:y1, x0:x1], np.minimum(blend, Hw), blend)
        E1 = envelope_from(np.where(pin, Hw, blend), g, True)
        E2 = envelope_from(np.where(pin, Hw, np.maximum(E1, flo - (Hraw - Hw))), g, False)
        out = np.where(pin, Hraw, Hraw + (E2 - Hw))
        out = np.maximum(out, flo)
        newE[y0:y1, x0:x1][Dw] = out[Dw]
    rep["solve_s"] = round(time.time() - t0, 1)
    new = hq.copy()
    E = np.clip(np.rint(newE), 0, 65535).astype(np.uint16)
    E[frozen] = HE[frozen]
    new[:, X_EAST_PX:] = E
    return new, rep


# ---------------------------------------------------------------- stats
def slope_report(base, hq_new):
    S = tile_slope(hq_new)
    tm = base.tile_masks()
    E = S[:, 1880:]
    edit = ~tm["mt2c_belts"] & ~tm["mogao"] & ~tm["west_seam"]
    out = {"west_lt940": dist_stats(S[:, :1880]), "east_all": dist_stats(E), "east_editable": dist_stats(E[edit]),
           "east_editable_not_frozen": dist_stats(E[edit & ~tm["frozen"]]),
           "east_editable_dry": dist_stats(E[edit & tm["dry"]]), "east_editable_mtn": dist_stats(E[edit & tm["mtn"]]),
           "east_editable_walk": dist_stats(E[edit & tm["walk"]]), "belts": dist_stats(E[tm["mt2c_belts"]]),
           "mogao": dist_stats(E[tm["mogao"]])}
    for k in ("water_band", "estuary_coast", "guards", "ppd_5_6_9"):
        out["frozen_" + k] = dist_stats(E[edit & tm[k]])
    reg = {}
    rr = (ROWS_HEX - (np.arange(1760) + .5) / 2)[:, None]
    cc = (940 + (np.arange(2200) + .5) / 2)[None, :]
    for name, (c0, c1, r0, r1) in REGIONS.items():
        box = (cc >= c0) & (cc <= c1) & (rr >= r0) & (rr <= r1)
        reg[name] = {"mtn": dist_stats(E[box & edit & tm["mtn"]]), "dry": dist_stats(E[box & edit & tm["dry"]])}
    out["regions"] = reg
    return out


GM_BOX = (1400, 2039, 2, 877)


class Mislead:
    """misleading-landform gate (mt2 gate_misleading, release causes, reference spec); frozen = official x 77986d2c."""

    def __init__(self, base):
        import gate_misleading as GM
        from mt_lib import Packs, Campaign
        self.GM = GM
        self.ref = json.loads((C / "mt2_heights/out/gate_reference.json").read_text())["spec"]
        self.pf = Packs((OFFICIAL_X, EAST_PACK))
        self.frozen = GM.Map(Campaign(self.pf, "xiyu_attila_map"))
        self.frozen.read_release_causes(GM.EAST_HEX_METADATA)
        self.cur = GM.Map(base.ca, fixed_scope=True)

    def scan(self, hq):
        GM = self.GM
        self.cur.height = hq
        src = GM.features(self.cur, self.frozen, GM_BOX, (self.ref["valley_window"],), (self.ref["slope"],))
        sc = GM.appearance(src, self.ref)
        cnt, lowb, highw = GM.measures(src, sc, self.ref["cutoff"], self.ref["distance"])
        return {k: cnt[k] for k in ("blocked", "walk", "blocked_low", "walk_high")}, sc, lowb, highw

    def __call__(self, hq):
        return self.scan(hq)[0]


class D6Gate:
    """tools/mapcheck D6 (misleading patches by 8-connected component, hex mean heights) on an in-memory height map.
    control's assemble_post runs mapcheck on the chain output vs the base and refuses any WORSE, so the step checks it
    itself: east walk_high and blocked_low must not exceed the base."""

    def __init__(self, base):
        sys.path.insert(0, str(ROOT / "tools/mapcheck"))
        from mc_common import Context
        import d6_misleading as D6
        self.D6 = D6
        self.cal = json.loads((ROOT / "tools/mapcheck/calibration_vanilla.json").read_text())
        ctx = Context(base.path)
        self.ppd, self.grid = ctx.ppd, ctx.grid
        ctx.close()

    def __call__(self, hq):
        from types import SimpleNamespace
        r = self.D6.run(SimpleNamespace(height=hq, ppd=self.ppd, grid=self.grid), self.cal)
        e = r["detail"]["east"]
        return {"blocked_low": e["blocked_low"], "walk_high": e["walk_high"]}


def compensate(base, ml, new, rounds=COMP_ROUNDS):
    """Gate-driven crest lift. Impassable hexes that the misleading-landform gate reads as 'low' only after the cliff
    edit get a cone at their centre: E = max(E, top - g*d), top = E(centre) + amplitude (from the score deficit,
    <= COMP_MAX), g = COMP_CONE_DEG. The max of the terrain and a slope-limited cone adds no slope above
    max(existing, COMP_CONE_DEG), so the cliff fix is not undone. Frozen pixels never move."""
    c0, c1, r0, r1 = GM_BOX
    cnt0, sc0, lb0, hw0 = ml.scan(base.hq)
    cut = ml.ref["cutoff"]
    g = math.tan(math.radians(COMP_CONE_DEG))
    rad = COMP_WINDOW_PX
    yy, xx = np.mgrid[-rad:rad + 1, -rad:rad + 1]
    d0 = COMP_ROUND_PX * PX_X
    dist = (np.sqrt((xx * PX_X) ** 2 + (yy * PX_Z) ** 2 + d0 * d0) - d0) * g
    E = new[:, X_EAST_PX:].copy()
    HE0 = base.hq[:, X_EAST_PX:]
    walk_px = np.isin(base.types, (0, 3, 4, 7))
    rows = []
    stalled = False
    prev = None
    for rnd in range(rounds + 1):
        cur = new.copy()
        cur[:, X_EAST_PX:] = E
        cnt1, sc1, lb1, hw1 = ml.scan(cur)
        rows.append({"round": rnd, "blocked_low": cnt1["blocked_low"], "walk_high": cnt1["walk_high"]})
        if prev is not None and cnt1["walk_high"] > cnt0["walk_high"]:
            # this round pushed walkable hexes over the base count: drop it and stop
            E = prev
            rows[-1]["reverted"] = True
            break
        if rnd == rounds or cnt1["blocked_low"] <= cnt0["blocked_low"] - COMP_SLACK:
            break
        tgt = lb1 & ~lb0
        if not stalled and len(rows) >= 3 and rows[-3]["blocked_low"] == rows[-1]["blocked_low"]:
            stalled = True
        if stalled:
            # stalled: also lift already-low impassable hexes within 3 hexes of the edit; these cones never rise
            # above walkable pixels (capped like frozen ones), so the walk side of the gate cannot get worse
            ch = (E != HE0)[::8, 4::8][:ROWS_HEX][::-1]
            near = ndi.binary_dilation(np.pad(ch, ((0, 0), (940, 0))), iterations=3)[r0:r1 + 1, c0:c1 + 1]
            tgt = lb1 & near
        cap = (base.frozen | walk_px) if (stalled or COMP_WALK_CAP) else base.frozen
        prev = E.copy()
        r, c = np.nonzero(tgt)
        need = (cut - sc1[r, c]) + COMP_MARGIN
        amp = np.minimum(need * 4000.0, COMP_MAX)
        Ef = E.astype("f8")
        for rr, cc, a in zip(r, c, amp):
            px, py = 8 * (cc + c0) + 4 - X_EAST_PX, (ROWS_HEX - (rr + r0)) * 8
            if base.frozen[py, px]:
                continue
            top = Ef[py, px] + a
            ya, yb = max(0, py - rad), min(E.shape[0], py + rad + 1)
            xa, xb = max(0, px - rad), min(E.shape[1], px + rad + 1)
            dw = dist[ya - (py - rad):yb - (py - rad), xa - (px - rad):xb - (px - rad)]
            fz = cap[ya:yb, xa:xb]
            if fz.any():
                top = min(top, float((Ef[ya:yb, xa:xb][fz] + dw[fz]).min()))
            if top <= Ef[py, px]:
                continue
            cone = top - dw
            edge = np.ones(cone.shape, bool)
            edge[1:-1, 1:-1] = False
            if (cone[edge] > Ef[ya:yb, xa:xb][edge]).any():
                continue
            np.maximum(Ef[ya:yb, xa:xb], cone, out=Ef[ya:yb, xa:xb])
        dc = Ef - E
        if COMP_SMOOTH_PX > 0:
            m = (~cap).astype("f4")
            ch = ndi.binary_dilation(dc != 0, iterations=int(3 * COMP_SMOOTH_PX) + 1)
            for sl in ndi.find_objects(ndi.label(ch)[0]):
                ys_, xs_ = sl
                sub = dc[ys_, xs_] * m[ys_, xs_]
                dc[ys_, xs_] = ndi.gaussian_filter(sub, COMP_SMOOTH_PX) / np.maximum(
                    ndi.gaussian_filter(m[ys_, xs_], COMP_SMOOTH_PX), 1e-3)
        if stalled or COMP_WALK_CAP:
            dc[walk_px] = 0
        E = np.clip(np.rint(E + dc), 0, 65535).astype(np.uint16)
        E[base.frozen] = HE0[base.frozen]
    out = new.copy()
    out[:, X_EAST_PX:] = E
    return out, {"base": {"blocked_low": cnt0["blocked_low"], "walk_high": cnt0["walk_high"]}, "rounds": rows}


def analyze(base, hq=None):
    S = tile_slope(base.hq if hq is None else hq)[:, 1880:]
    tm = base.tile_masks()
    order = ["west_seam", "mt2c_belts", "mogao", "estuary_coast", "water_band", "guards", "ppd_5_6_9"]
    for thr in (60, 55):
        steep = S > thr
        left = steep.copy()
        row = {}
        for k in order:
            m = left & tm[k]
            row[k] = int(m.sum())
            left &= ~m
        row["editable_free"] = int(left.sum())
        print(f">{thr}: total {int(steep.sum())}", json.dumps(row))
    def ta(m):
        return m[:7040].reshape(1760, 4, 2200, 4).any(axis=(1, 3))
    gt, gk, go = ta(base.g_towns), ta(base.kguard), ta(base.g_other)
    st = (S > 60) & tm["guards"]
    print("guards>60 towns", int((st & gt).sum()), "k46/k48", int((st & gk).sum()), "ports/walls/559", int((st & go).sum()))
    ys, xs = np.nonzero((S > 60) & tm["frozen"] & ~tm["mt2c_belts"])
    seen = []
    for y, x in zip(ys, xs):
        c, r = 940 + x / 2, ROWS_HEX - y / 2
        if any(abs(c - a) < 3 and abs(r - b) < 3 for a, b, _ in seen):
            continue
        kind = [k for k, m in (("town", gt), ("k", gk), ("port/wall", go), ("water", tm["water_band"])) if m[y, x]]
        seen.append((c, r, kind))
    for c, r, k in seen:
        print(f"  hex {c:.1f},{r:.1f} {k}")


# ---------------------------------------------------------------- derive + write
def solve_all(base, ml):
    new, rep = solve(base, k_carve=K_CARVE, trigger_deg=TRIGGER_DEG, walk_no_raise=WALK_NO_RAISE, schedule=list(SCHEDULE))
    new, crep = compensate(base, ml, new)
    return new, {"solve": rep, "lift": crep}


def patch_normals(raw, old, new):
    """s12 derive_any method: slope_new = slope(shipped normal) + slope(H_new) - slope(H_old); BC3 re-encode of touched
    blocks only, all mips. Identical wherever the heights did not change (keeps the hq_detail relief, no seam)."""
    import normals as NM
    H, W = old.shape
    header = raw[:128]
    h_, w_ = struct.unpack("<II", raw[12:20])
    mips = max(1, struct.unpack("<I", raw[28:32])[0])
    assert raw[84:88] == b"DXT5" and (w_, h_) == (W, H)
    lv0 = np.frombuffer(raw, np.uint8, ((W + 3) // 4) * ((H + 3) // 4) * 16, 128).reshape((H + 3) // 4, (W + 3) // 4, 16)
    chg = old != new
    upd = ndi.binary_dilation(chg, iterations=2)
    n0 = NM.decode_normals(lv0, W, H)
    lab, _ = ndi.label(ndi.binary_dilation(upd, iterations=6))
    for sl in ndi.find_objects(lab):
        y0, y1 = max(0, sl[0].start - 6), min(H, sl[0].stop + 6)
        x0, x1 = max(0, sl[1].start - 6), min(W, sl[1].stop + 6)
        ds = NM.height_slopes(new[y0:y1, x0:x1]) - NM.height_slopes(old[y0:y1, x0:x1])
        n = n0[y0:y1, x0:x1]
        s_old = n[..., :2] / np.maximum(n[..., 2:3], 1e-3)
        n_new = NM.slopes_to_normals((s_old + ds).astype(np.float32))
        u = upd[y0:y1, x0:x1]
        n[u] = n_new[u]
    nb = bytearray(raw)
    off, blocks = 128, 0
    cur = n0
    # west seam exactly as verify_mt2.same_west_dds (post gate WEST): hex col 940 at level 0, halved per mip, and
    # every block column left of west//4 must stay byte-identical (deep mips would otherwise reach it by dilation)
    west = 940 * (W // 2040)
    for k, (lw, lh) in enumerate(NM.level_sizes(W, H, mips)):
        by, bx = (lh + 3) // 4, (lw + 3) // 4
        west_blk = west // 4
        west = west // 2
        cur = NM.downsample_normals(cur, lw, lh)
        sc = 1 << k
        if sc > 1:
            ph, pw = -(-H // sc) * sc, -(-W // sc) * sc
            u2 = np.zeros((ph, pw), bool)
            u2[:H, :W] = upd
            touch = ndi.binary_dilation(u2.reshape(ph // sc, sc, pw // sc, sc).any((1, 3)), iterations=1)[:lh, :lw]
        else:
            touch = upd
        tb = np.zeros((by, bx), bool)
        ty, tx = np.nonzero(touch)
        tb[ty // 4, tx // 4] = True
        tb = ndi.binary_dilation(tb, iterations=1)
        tb[:, :west_blk] = False
        yy, xx = np.nonzero(tb)
        if len(yy):
            pad = np.zeros((by * 4, bx * 4, 3), np.float32)
            pad[:lh, :lw] = cur
            pad[lh:, :lw] = cur[-1:, :]
            pad[:, lw:] = pad[:, lw - 1:lw]
            tl = np.stack([pad[4 * y:4 * y + 4, 4 * x:4 * x + 4] for y, x in zip(yy, xx)], 1).reshape(4, -1, 3)
            enc = NM.bc3.encode_image(NM.normals_to_rgba(tl))[0]
            lv = np.frombuffer(nb, np.uint8, by * bx * 16, off).reshape(by, bx, 16).copy()
            lv[yy, xx] = enc
            nb[off:off + by * bx * 16] = lv.tobytes()
            blocks += len(yy)
        off += by * bx * 16
    assert off == len(nb)
    return bytes(nb), blocks


def patch_tiles(raw, old, new):
    """hmin/hmax WIDENED (never narrowed) on every record whose footprint (+9 px) touches changed heights."""
    import tiles as T
    from mt_lib import read_tiles, TILE
    tl = read_tiles(raw)
    rec = tl.records.copy()
    off = len(raw) - rec.size * TILE.itemsize
    fitted = json.loads((ROOT / "out/build/east_geo_r6/tiles/fitted_sizes.json").read_text())
    K = np.array([fitted.get(n) or (T.tile_size(n) or 0) for n in tl.names], np.int64)[rec["s"]]
    r, c = (a.astype(np.int64) for a in T.rc(rec))
    H, W = old.shape
    cell = (old != new).reshape(H // 4, 4, W // 4, 4).any((1, 3))
    celld = ndi.binary_dilation(cell, iterations=-(-T.HEIGHT_DILATE_PX // 4))
    S = np.zeros((celld.shape[0] + 1, celld.shape[1] + 1), np.int64)
    S[1:, 1:] = celld.cumsum(0).cumsum(1)
    r0, c0 = np.clip(r, 0, celld.shape[0]), np.clip(c, 0, celld.shape[1])
    r1, c1 = np.clip(r + K, 0, celld.shape[0]), np.clip(c + K, 0, celld.shape[1])
    idx = np.flatnonzero((K > 0) & ((S[r1, c1] - S[r0, c1] - S[r1, c0] + S[r0, c0]) > 0))
    widened = 0
    if len(idx):
        lo, hi = T.record_heights(new, r[idx], c[idx], K[idx])
        o_lo, o_hi = rec["hmin"][idx].copy(), rec["hmax"][idx].copy()
        rec["hmin"][idx] = np.minimum(o_lo, lo)
        rec["hmax"][idx] = np.maximum(o_hi, hi)
        widened = int(((rec["hmin"][idx] != o_lo) | (rec["hmax"][idx] != o_hi)).sum())
    by_layer = {int(a): int(((rec["hmin"] != tl.records["hmin"]) | (rec["hmax"] != tl.records["hmax"]))[rec["a"] == a].sum())
                for a in np.unique(rec["a"])}
    return raw[:off] + rec.tobytes(), {"touched": int(len(idx)), "widened": widened, "widened_by_layer": by_layer}


def patch_trees(raw, old, new):
    """Trees standing on changed pixels follow the ground vertically (y = a*h + b fitted on the untouched west)."""
    from mt_lib import read_trees, encode_trees
    header, models = read_trees(raw)
    _, x0, z0, x1, z1 = struct.unpack("<I4f", header[:20])
    H, W = old.shape
    fit_h, fit_y, sampled = [], [], []
    for name, recs in models:
        # pixel mapping and west fit exactly as mt_lib coords.tree_to_pixel / tools/mapcheck d5 trees (rows 880*8, width
        # round(x1*1016/678.5)*8, west = hex col < 940), so err = y - (a*h + b) is kept for every moved tree
        fx = np.asarray(recs["x"], float)
        fz = np.asarray(recs["z"], float)
        tx = (fx - x0) * (x1 - x0) ** -1 * (round(x1 * 1016 / 678.5) * 8)
        ty = (1 - (fz - z0) / (z1 - z0)) * 880 * 8
        px = np.clip(tx.astype(int), 0, W - 1)
        py = np.clip(ty.astype(int), 0, H - 1)
        b0, b1 = old[py, px], new[py, px]
        west = px // 8 < 940
        fit_h.append(b0[west])
        fit_y.append(recs["y"][west])
        sampled.append((name, recs, b0, b1))
    a, b = np.polyfit(np.concatenate(fit_h).astype("f8"), np.concatenate(fit_y).astype("f8"), 1)
    out, moved = [], 0
    for name, recs, b0, b1 in sampled:
        adj = b0 != b1
        r2 = recs.copy()
        if adj.any():
            r2["y"][adj] = (r2["y"][adj] + (a * b1[adj].astype("f8") - a * b0[adj].astype("f8"))).astype("<f4")
            moved += int(adj.sum())
        out.append((name, r2))
    return encode_trees(header, out), {"moved": moved, "fit_a": float(a), "fit_b": float(b)}


def lq_patch(raw, old, new):
    H, W = old.shape
    lq = np.frombuffer(raw, np.uint16, (H // 2) * (W // 2), 128).reshape(H // 2, W // 2).copy()
    assert len(raw) == 128 + lq.nbytes
    c2 = (old != new).reshape(H // 2, 2, W // 2, 2).any((1, 3))
    m2 = np.rint((new[0::2, 0::2].astype(np.float32) + new[1::2, 0::2] + new[0::2, 1::2] + new[1::2, 1::2]) / 4).astype(np.uint16)
    lq[c2] = m2[c2]
    return raw[:128] + lq.tobytes(), int(c2.sum())


def chmf_patch(raw, old, new, work):
    import chmf
    p0, p1 = work / "base.data", work / "new.data"
    p0.write_bytes(raw)
    hdr, _t, Pc, _m = chmf.read(str(p0))
    sn, so = new[0::4, 0::4], old[0::4, 0::4]
    hh, ww = min(sn.shape[0], hdr[3]), min(sn.shape[1], hdr[2])
    d4 = sn[:hh, :ww] != so[:hh, :ww]
    Pc[:hh, :ww][d4] = sn[:hh, :ww][d4]
    chmf.write(str(p1), Pc, hdr[2], hdr[3])
    out = p1.read_bytes()
    p0.unlink(); p1.unlink()
    return out, int(d4.sum())


def write_pack(src_path, out_path, repl):
    """Stream BASE to OUT, replacing the named members; header, member order, timestamps unchanged."""
    from pack import Pack
    src = Pack(src_path)
    names = {e["name"] for e in src.entries}
    assert set(repl) <= names, set(repl) - names
    index = bytearray()
    for e in src.entries:
        size = len(repl[e["name"]]) if e["name"] in repl else e["size"]
        index += struct.pack("<I", size)
        if src.have_ts:
            index += struct.pack("<I", e["ts"])
        index += e["name"].encode("latin1") + b"\0"
    assert len(index) == src.index_size
    tmp = Path(str(out_path) + ".tmp")
    with open(src_path, "rb") as f, open(tmp, "wb") as o:
        o.write(f.read(28))
        o.write(index)
        for e in src.entries:
            if e["name"] in repl:
                o.write(repl[e["name"]])
            else:
                f.seek(e["offset"])
                left = e["size"]
                while left:
                    b = f.read(min(left, 1 << 23))
                    o.write(b)
                    left -= len(b)
    os.replace(tmp, out_path)


def apply(base_pack, out_pack):
    t0 = time.time()
    base_pack, out_pack = Path(base_pack).resolve(), Path(out_pack).resolve()
    assert base_pack != out_pack
    log("base", base_pack, fsha(base_pack)[:8])
    b = Base(base_pack)
    ml = Mislead(b)
    new, srep = solve_all(b, ml)
    old = b.hq
    chg = old != new
    assert not chg[:, :WEST_CUT_HEX * 8].any(), "west of the cut changed"
    assert not chg[:, X_EAST_PX:][b.frozen].any(), "frozen pixel changed"
    log("solved: changed px", int(chg.sum()))
    from pack import Pack
    src = Pack(base_pack)
    rd = lambda n: src.read(src.get(n))
    work = out_pack.parent / (out_pack.name + ".work")
    work.mkdir(parents=True, exist_ok=True)
    rep = {"base": str(base_pack), "base_sha256": fsha(base_pack), "params": {
        "TRIGGER_DEG": TRIGGER_DEG, "K_CARVE": K_CARVE, "WALK_NO_RAISE": WALK_NO_RAISE, "SCHEDULE": SCHEDULE,
        "DELTA_SMOOTH_PX": DELTA_SMOOTH_PX, "FINAL_FIX": FINAL_FIX, "COMP": [COMP_ROUNDS, COMP_CONE_DEG, COMP_ROUND_PX,
        COMP_MAX, COMP_MARGIN, COMP_SMOOTH_PX], "FLOOR_ABOVE_WATER": FLOOR_ABOVE_WATER, "WATER_BAND_PX": WATER_BAND_PX},
        **srep}
    d = new.astype("i4") - old
    rep["height"] = {"changed_px": int(chg.sum()), "raised": int((d > 0).sum()), "lowered": int((d < 0).sum()),
                     "min": int(d.min()), "max": int(d.max())}
    repl = {}
    hq_raw = rd(M_HQ)
    assert len(hq_raw) == 128 + old.nbytes
    repl[M_HQ] = hq_raw[:128] + new.tobytes()
    repl[M_LQ], rep["lq_cells"] = lq_patch(rd(M_LQ), old, new)
    log("lq")
    repl[M_CHMF], rep["chmf_samples"] = chmf_patch(rd(M_CHMF), old, new, work)
    log("chmf")
    repl[M_NRM], rep["normal_blocks"] = patch_normals(rd(M_NRM), old, new)
    log("normals")
    repl[M_TILES], rep["tiles"] = patch_tiles(rd(M_TILES), old, new)
    log("tiles", rep["tiles"])
    repl[M_TREES], rep["trees"] = patch_trees(rd(M_TREES), old, new)
    log("trees", rep["trees"])
    write_pack(base_pack, out_pack, repl)
    os.rmdir(work)
    rep["slopes"] = slope_report(b, new)
    rep["mislead"] = {"base": ml(old), "out": ml(new)}
    d6 = D6Gate(b)
    rep["mapcheck_d6"] = {"base": d6(old), "out": d6(new)}
    rep["out_sha256"] = fsha(out_pack)
    rep["seconds"] = round(time.time() - t0)
    Path(str(out_pack) + ".receipt.json").write_text(json.dumps(rep, indent=1))
    e = rep["slopes"]["east_editable_not_frozen"]
    print("CLIFF_STEP_DONE", rep["out_sha256"][:8], "changed_px", rep["height"]["changed_px"],
          "editable_not_frozen max", e["max"], "gt56", e["gt56"], "gt60", e["gt60"], "mislead", json.dumps(rep["mislead"]))
    mb, mo = rep["mislead"]["base"], rep["mislead"]["out"]
    bad = [k for k in ("blocked_low", "walk_high") if mo[k] > mb[k]] + (["slope"] if e["gt56"] or e["gt60"] else [])
    db, do = rep["mapcheck_d6"]["base"], rep["mapcheck_d6"]["out"]
    bad += ["d6_" + k for k in ("blocked_low", "walk_high") if do[k] > db[k]]
    print("MAPCHECK_D6", json.dumps(rep["mapcheck_d6"]))
    if bad:
        print("CLIFF_STEP_FAIL", bad)
        sys.exit(2)


def verify(base_pack, cand_pack, out_json=None):
    """Cliff-specific gates (beside the post-beta chain): members, exclusions, tile records, trees, water, slopes."""
    from pack import Pack
    from mt_lib import read_tiles, read_trees
    a, c = Pack(base_pack), Pack(cand_pack)
    res, ok = {}, True

    def g(name, cond, msg):
        nonlocal ok
        ok &= bool(cond)
        res[name] = {"pass": bool(cond), "msg": msg}
        print(f"{name}_{'PASS' if cond else 'FAIL'} {msg}", flush=True)

    names_a, names_c = [e["name"] for e in a.entries], [e["name"] for e in c.entries]
    allowed = {M_HQ, M_LQ, M_CHMF, M_NRM, M_TILES, M_TREES}
    changed = [n for n in names_a if hashlib.sha256(a.read(a.get(n))).digest() != hashlib.sha256(c.read(c.get(n))).digest()]
    g("MEMBERS", names_a == names_c and set(changed) <= allowed and (a.bitmask, a.ts) == (c.bitmask, c.ts),
      f"{len(names_a)} members same order; changed {len(changed)}: {[n.rsplit(chr(92), 1)[-1] for n in changed]}")
    logic = [n for n in names_a if n.lower().endswith(("map_data.esf", "pathfinding.ppd", "hlp_data.esf", "startpos.esf"))]
    g("LOGIC_VS_BASE", not (set(logic) & set(changed)), f"{len(logic)} logic members byte-identical to base")
    b = Base(base_pack)
    old = b.hq
    with __import__("mt_lib").Packs((Path(cand_pack), EAST_PACK)) as pc:
        new = np.array(__import__("mt_lib").Campaign(pc, "xiyu_attila_map").height(), np.uint16)
    chg = old != new
    E = chg[:, X_EAST_PX:]
    g("WEST_HEIGHTS", not chg[:, :WEST_CUT_HEX * 8].any(), f"0 px changed west of hex col {WEST_CUT_HEX}")
    for k, m in b.parts.items():
        g("FROZEN_" + k.upper(), not (E & m).any(), f"{int(m.sum())} frozen px, changed {int((E & m).sum())}")
    sea = np.asarray(b.ca.surface())
    s4 = sea.repeat(2, 0)[:H_PX].astype(np.int32)[:, X_EAST_PX // 2:].repeat(2, 1)[:, :W_PX - X_EAST_PX] * 4
    hn = new[:, X_EAST_PX:].astype(np.int32)
    vis_new = (hn < s4) | (hn < SEA_LEVEL_U16)
    del s4, hn
    g("VISIBLE_WATER", np.array_equal(vis_new, b.vis_wet), f"drawn water px (h < 4 x sea surface or < 3522) gained "
      f"{int((vis_new & ~b.vis_wet).sum())} lost {int((b.vis_wet & ~vis_new).sum())}")
    wet_new = new[:, X_EAST_PX:] < b.level
    g("NO_NEW_WATER", not (wet_new & ~b.wet).any(), f"land px newly under the local water level: {int((wet_new & ~b.wet).sum())}")
    flo = np.minimum(old[:, X_EAST_PX:], b.level + FLOOR_ABOVE_WATER)
    g("WATER_FLOOR", not (new[:, X_EAST_PX:] < flo).any(), f"px below min(old, water+{FLOOR_ABOVE_WATER:.0f}): {int((new[:, X_EAST_PX:] < flo).sum())}")
    ta, tc = read_tiles(a.read(a.get(M_TILES))), read_tiles(c.read(c.get(M_TILES)))
    ra, rc = ta.records, tc.records
    same = ta.names == tc.names and len(ra) == len(rc) and all(np.array_equal(ra[f], rc[f]) for f in ("s", "pos", "f", "a", "b"))
    wid = (rc["hmin"] <= ra["hmin"]).all() and (rc["hmax"] >= ra["hmax"]).all()
    nch = int(((rc["hmin"] != ra["hmin"]) | (rc["hmax"] != ra["hmax"])).sum())
    l1 = lambda r: int((r["a"] == 1).sum())
    g("TILE_RECORDS", same and wid, f"{len(ra)} records; only hmin/hmax changed ({nch}), widened only; layer-1 records {l1(ra)} -> {l1(rc)}")
    hta, ma = read_trees(a.read(a.get(M_TREES)))
    htc, mc = read_trees(c.read(c.get(M_TREES)))
    tsame = hta == htc and len(ma) == len(mc) and all(n1 == n2 and len(x1) == len(x2) and np.array_equal(x1["x"], x2["x"]) and
                                                    np.array_equal(x1["z"], x2["z"]) and x1["attrs"].tobytes() == x2["attrs"].tobytes()
                                                    for (n1, x1), (n2, x2) in zip(ma, mc))
    tmov = sum(int((x1["y"] != x2["y"]).sum()) for (_, x1), (_, x2) in zip(ma, mc))
    g("TREES", tsame, f"{sum(len(x) for _, x in ma)} trees; only y changed ({tmov} re-grounded)")
    sa, sc = slope_report(b, old), slope_report(b, new)
    ef = sc["east_editable_not_frozen"]
    g("SLOPE_MAX", ef["max"] <= 56.0 and ef["gt60"] == 0, f"editable, not frozen: max {sa['east_editable_not_frozen']['max']} -> {ef['max']}, "
      f">60 {sa['east_editable_not_frozen']['gt60']} -> {ef['gt60']}, >56 {sa['east_editable_not_frozen']['gt56']} -> {ef['gt56']}")
    ml = Mislead(b)
    m0, m1 = ml(old), ml(new)
    g("MISLEAD", m1["blocked_low"] <= m0["blocked_low"] and m1["walk_high"] <= m0["walk_high"],
      f"blocked_low {m0['blocked_low']} -> {m1['blocked_low']}, walk_high {m0['walk_high']} -> {m1['walk_high']} (box {GM_BOX})")
    d6 = D6Gate(b)
    q0, q1 = d6(old), d6(new)
    g("MAPCHECK_D6", q1["blocked_low"] <= q0["blocked_low"] and q1["walk_high"] <= q0["walk_high"],
      f"east blocked_low {q0['blocked_low']} -> {q1['blocked_low']}, walk_high {q0['walk_high']} -> {q1['walk_high']} (tools/mapcheck d6)")
    rep = {"gates": res, "slopes_base": sa, "slopes_cand": sc, "mislead": {"base": m0, "cand": m1}, "mapcheck_d6": {"base": q0, "cand": q1},
           "changed_px": int(chg.sum())}
    if out_json:
        Path(out_json).write_text(json.dumps(rep, indent=1))
    print("CLIFF_VERIFY", "PASS" if ok else "FAIL")
    return ok


def main():
    a = sys.argv[1:]
    if a and a[0] == "--analyze":
        analyze(Base(a[1]), np.load(a[2]) if len(a) > 2 else None)
        return
    if a and a[0] == "--try":
        b = Base(a[1])
        kw = json.loads(a[2]) if len(a) > 2 else {}
        gate = kw.pop("_gate", True)
        comp = kw.pop("_comp", False)
        new, rep = solve(b, **kw)
        kw["_gate"] = gate
        r = slope_report(b, new)
        print(json.dumps(rep))
        if kw.pop("_gate", True):
            ml = Mislead(b)
            print("MISLEAD base", ml(b.hq), "new", ml(new))
            if comp:
                new, crep = compensate(b, ml, new)
                print("COMP", json.dumps(crep))
                r = slope_report(b, new)
                print("MISLEAD after", ml(new))
            d6 = D6Gate(b)
            print("D6 base", d6(b.hq), "new", d6(new))
        for k in ("east_editable", "east_editable_not_frozen", "east_editable_mtn", "east_editable_dry", "east_editable_walk",
                  "frozen_water_band", "frozen_guards"):
            print(k, json.dumps(r[k]))
        for k, v in r["regions"].items():
            print(" ", k, "mtn p95", v["mtn"]["p95"], "max", v["mtn"]["max"], "gt60", v["mtn"]["gt60"])
        d = new.astype("i4") - b.hq
        print("changed px", int((d != 0).sum()), "lowered", int((d < 0).sum()), "raised", int((d > 0).sum()),
              "min", int(d.min()), "max", int(d.max()))
        if len(a) > 3:
            np.save(a[3], new)
        return
    if a and a[0] == "--stats":
        b = Base(a[1])
        r = slope_report(b, np.load(a[3]) if len(a) > 3 else b.hq)
        s = json.dumps(r, indent=1)
        if len(a) > 2:
            Path(a[2]).write_text(s)
        print(s)
        return
    if a and a[0] == "--verify":
        sys.exit(0 if verify(a[1], a[2], a[3] if len(a) > 3 else None) else 1)
    if len(a) == 2 and not a[0].startswith("-"):
        apply(a[0], a[1])
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

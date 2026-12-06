#!/usr/bin/env python3
"""terrain_v2 step D: everything that has to follow a new east height field (MAP_STYLE_V2, after heights_step).

usage:
  heights_derive_step.py BASE.pack HEIGHTS.npy OUT.pack [--peaks P.json] [--no-props]
  heights_derive_step.py --verify BASE.pack HEIGHTS.npy CAND.pack [REPORT.json]
  heights_derive_step.py --chain REF.pack BASE.pack OUT.pack [--no-props]
      autochain slot @heights_derive: BASE is the chain pack after the heights slot (its lf_height_map holds the new
      heights), REF the pack those heights were generated from (52199c7c). The derived members (lf_height_map, lq, CHMF,
      normals, tile_list, trees, prop markers) are rebuilt from REF exactly as in the normal mode, so whatever an earlier
      slot wrote to them is replaced; the log lists those members (DERIVE_CHAIN replaces ...). Every other member is taken
      from BASE, so earlier slots' other edits (textures, ...) are kept; the log lists the ones that differ from REF
      (DERIVE_CHAIN keeps ...). DERIVE_CHAIN_FAIL + exit 2 only when the member lists of REF and BASE differ.
      With BASE = REF + new heights only, OUT = heights_derive_step.py REF HEIGHTS OUT byte for byte.
      BASE heights = REF heights (no heights slot ran): OUT = BASE copied unchanged, last line DERIVE_STEP_DONE skipped.

BASE     the x pack the heights were generated from (52199c7c for the d* drafts); its west (hex col < 952) must equal HEIGHTS.
HEIGHTS  full lf_height_map as uint16 (7044, 16320) .npy (heights_step --demo output, out/codex_tasks/terrain_v2/heights/work/d*.npy).
Deterministic: no clock, no unseeded randomness; same inputs -> byte-identical OUT (run twice, compare sha).

Members written (everything else is copied byte for byte, member order and timestamps kept):
  lf_height_map.dds      the new heights (header kept)
  lf_height_map_lq.dds   2x2 mean where the heights changed (cliff_lib.lq_patch)
  lf_height_map.data     CHMF samples hq[0::4, 0::4] where changed (cliff_lib.chmf_patch)
  lf_normal.dds          s12 method (slope of the shipped normal + slope(new) - slope(old)) on every touched block, all mips,
                         vectorised; blocks west of verify_mt2.same_west_dds' west line never touched, untouched blocks keep
                         their bytes
  terrain.tile_list      r3 (12-04): mountain decals are chained along the range skeleton (place_chain: elongated
                         ridge meshes end to end, turned to the crest, vanilla overlap; spires at crest summits; round
                         and spire meshes at isolated summits only); the rest of this paragraph is the r1/r2 rule, still
                         used with --peaks.
                         (1) mountain decals (layer 7 *_mountains) whose footprint lies on changed ground are removed and
                         re-placed on the summits of the NEW heights: vanilla model sizes (fitted_sizes.json), model axis
                         matched to the ridge axis (vanilla rule measured on the west: name angle + _l/_r gives the axis,
                         f 32/128 turn it 90 deg), spacing tuned to vanilla nearest-neighbour, never stretched beyond
                         vanilla span/K (p95), no water in the footprint, no road/river line or guard in the core,
                         family and climate byte from the nearest old decal (the regional style and snowline decision);
                         (2) every other east record (layers 1/3/6/7) whose footprint touched changed heights gets
                         vanilla-style bounds on the new ground: hmin = footprint min - vanilla median margin,
                         hmax = footprint max + vanilla median margin (west medians per layer, D5 footprint method), so
                         nothing is stretched or buried; layer-7 records with drawn water in the footprint never start
                         to straddle it (D9). Records anchored west of tile col 1880 are never touched.
  trees.campaign_tree_list  trees east of hex col 940: y follows the ground (mapcheck D5 sampling and west fit), and the
                         fit error is clamped into the vanilla west range (no floating / buried trees). x, z, attrs kept.
  prop_marker.markers    長城 re-placed by r6m replace_gw_markers on the new heights (gates_beta gw); every other east prop
                         except k48 wonders shifted by the ground change at its point (one link of reground_beta's chain
                         rule; --no-props leaves non-GW props alone).
Logic members (map_data, ppd, hlp, startpos) are never touched.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[2])  # repo root
import hashlib
import json
import math
import re
import struct
import sys
import time
from pathlib import Path

ROOT = Path(_AUH_ROOT + "")
C = ROOT / "out/codex_tasks"
sys.dont_write_bytecode = True
# cliff_lib comes from the frozen copy in heights_derive/lib (sha 0b9224b3, the one c3 was built with), so edits to
# terrain_v2/heights/cliff_lib.py never change this step
sys.path[:0] = [str(C / "terrain_v2/heights_derive/lib_r4"), str(C / "terrain_v2/heights_derive/lib"), str(C / "mt2_heights/out"), str(C / "mt0_baseline/out"), str(ROOT / "tools"),
                str(ROOT / "out/build/east_geo_r6/normals"), str(ROOT / "out/build/east_geo_r6/tiles"),
                str(ROOT / "out/build/east_geo/w21/detail"), str(ROOT / "out/release/beta1205/map")]
# r4 (map-assemble 12-04): mc_common / d6_misleading come from the vendored copies in heights_derive/lib_r4 (from 260c0c6a /
# 409ce8c7), never tools/mapcheck, so mapcheck model changes cannot break the pinned step. Otherwise identical to r3.

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

import cliff_lib as CL  # noqa: E402  (read-only reuse: lq/chmf patches, pack writer, constants)

# r2 (12-03 23:40): read the east pack from an archived copy, not out/release/v18b_final (a promotion rewrites that file and
# would break the pinned SHA256SUMS). cliff_lib's functions look EAST_PACK up at call time, so this covers them too.
CL.EAST_PACK = ROOT / "out/codex_tasks/terrain_v2/heights_derive/ref/east_v18b_c296feac.pack"

# ---------------------------------------------------------------- parameters
H_PX, W_PX = CL.H_PX, CL.W_PX
TH, TW = 1761, 4080                       # tile grid (north up), 4 px per tile cell
WEST_TILE = 1880                          # records anchored west of this tile col are never touched (gates_beta west)
WEST_CUT_PX = 952 * 8                     # heights west of hex col 952 must be unchanged
EDIT_TILE = 952 * 2                       # new mountain decals start east of this tile col
PM = "terrain\\campaigns\\xiyu_attila_map\\prop_marker.markers"
FIT = json.loads((ROOT / "out/build/east_geo_r6/tiles/fitted_sizes.json").read_text())
# vanilla west margins (D5 footprint, u16): median of hmin - footprint min and hmax - footprint max (work/vstats.json)
MARGIN = {1: (611, 646), 3: (1206, 775), 6: (606, 628), 7: (494, 638), "mtn": (953, 66)}
# D5 limits (calibration_vanilla.json) in u16, used as hard clamps
D5_FLAT = (-0.14 * 65535, 0.002 * 65535, -0.002 * 65535, 0.105 * 65535)
D5_MTN = (-0.08 * 65535, 0.002 * 65535, -0.002 * 65535, 0.062 * 65535)
STRAD = 1000.0                            # D9 strad_min
# mountain decal placement
SUMMIT_WIN = 9                            # tiles: local maximum window
PROM_WIN = 41                             # tiles: prominence window
PROM_MIN = 2500.0                         # u16 above the window minimum
K_PER_DIN = 4.0                           # K target = K_PER_DIN * distance to the body edge (tiles); vanilla Alps K 22-40
K_MIN, K_MAX = 22, 40                     # target range; smaller sizes only as a fallback when the large footprint fails
SPAN_K_MAX = 1150.0                       # vanilla west p95 of (hmax - hmin) / K
SPAN_K_MIN = 200.0                        # below: too flat for a mountain mesh (vanilla p5 ~200)
DEDUPE = 0.50                             # centres closer than DEDUPE * (K1 + K2) / 2 tiles are dropped (vanilla nn p50 8.6 hex)
CORE = 0.35                               # core radius share of K: no road/river line (+2 tiles) or guard inside
LINE_PAD = 2
ROUND_ECC = 0.15                          # ridge eccentricity below which a round model is preferred
TREE_ERR = (-4.30, 1.40)                  # vanilla west tree fit error range [-4.375, 1.477], kept inside


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- inputs
def load_inputs(base_pack, heights):
    from pack import Pack
    p = Pack(str(base_pack))
    raw = p.read(p.get(CL.M_HQ))
    old = np.frombuffer(raw, np.uint16, H_PX * W_PX, 128).reshape(H_PX, W_PX).copy()
    new = np.load(heights)
    assert new.dtype == np.uint16 and new.shape == (H_PX, W_PX), (new.dtype, new.shape)
    assert np.array_equal(new[:, :WEST_CUT_PX], old[:, :WEST_CUT_PX]), "HEIGHTS differ from BASE west of hex col 952"
    return p, raw, old, np.ascontiguousarray(new)


def tile_minmax(H):
    a = H[:TH * 4].reshape(TH, 4, TW, 4)
    return a.min((1, 3)), a.max((1, 3))


def footprint_minmax(bmin, bmax, r, c, K):
    """mapcheck D5 method: min/max over tile cells [r, r+K) x [c, c+K) (u16)."""
    amin = np.zeros(len(r), np.float64)
    amax = np.zeros(len(r), np.float64)
    rr, cc = np.clip(r, 0, TH - 1), np.clip(c, 0, TW - 1)
    for kk in np.unique(K):
        sel = np.flatnonzero(K == kk)
        if kk > 1:
            org = -(kk // 2)
            mn = ndi.minimum_filter(bmin, size=kk, origin=org, mode="nearest")
            mx = ndi.maximum_filter(bmax, size=kk, origin=org, mode="nearest")
        else:
            mn, mx = bmin, bmax
        amin[sel] = mn[rr[sel], cc[sel]]
        amax[sel] = mx[rr[sel], cc[sel]]
    return amin, amax


def window_any(mask, r, c, K):
    """any(mask) over tile cells [r, r+K) x [c, c+K), via a summed-area table."""
    S = np.zeros((mask.shape[0] + 1, mask.shape[1] + 1), np.int64)
    S[1:, 1:] = mask.cumsum(0).cumsum(1)
    r0, c0 = np.clip(r, 0, mask.shape[0]), np.clip(c, 0, mask.shape[1])
    r1, c1 = np.clip(r + K, 0, mask.shape[0]), np.clip(c + K, 0, mask.shape[1])
    return (S[r1, c1] - S[r0, c1] - S[r1, c0] + S[r0, c0]) > 0


def drawn_water(pack_campaign, H):
    """tile-res: any drawn-water px (h < max(4 x sea surface, 3522)) and the max water plane over those px."""
    sea = np.asarray(pack_campaign.surface())
    plane = np.maximum(sea.repeat(2, 0)[:H_PX].astype(np.int32).repeat(2, 1)[:, :W_PX] * 4, CL.SEA_LEVEL_U16)
    wet = H < plane
    wt = wet[:TH * 4].reshape(TH, 4, TW, 4).any((1, 3))
    wl = np.where(wet, plane, 0)[:TH * 4].reshape(TH, 4, TW, 4).max((1, 3)).astype(np.float64)
    return wt, wl


# ---------------------------------------------------------------- normals (s12 derive_any method, vectorised)
def patch_normals(raw, old, new):
    import normals as NM
    H, W = old.shape
    assert raw[84:88] == b"DXT5" and struct.unpack("<II", raw[12:20]) == (H, W)
    mips = max(1, struct.unpack("<I", raw[28:32])[0])
    by0, bx0 = (H + 3) // 4, (W + 3) // 4
    lv0 = np.frombuffer(raw, np.uint8, by0 * bx0 * 16, 128).reshape(by0, bx0, 16)
    upd = ndi.binary_dilation(old != new, iterations=2)
    cols = np.flatnonzero(upd.any(0))
    n0 = NM.decode_normals(lv0, W, H)
    if len(cols):
        x0, x1 = max(0, int(cols[0]) - 8), min(W, int(cols[-1]) + 9)
        for y0 in range(0, H, 1024):
            y1 = min(H, y0 + 1024)
            ya, yb = max(0, y0 - 2), min(H, y1 + 2)
            ds = NM.height_slopes(new[ya:yb, x0:x1]) - NM.height_slopes(old[ya:yb, x0:x1])
            ds = ds[y0 - ya:y0 - ya + (y1 - y0)]
            n = n0[y0:y1, x0:x1]
            u = upd[y0:y1, x0:x1]
            s_old = n[..., :2] / np.maximum(n[..., 2:3], 1e-3)
            n_new = NM.slopes_to_normals((s_old + ds).astype(np.float32))
            n[u] = n_new[u]
            del ds, s_old, n_new
    nb = bytearray(raw)
    off, blocks = 128, 0
    cur = n0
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
        tp = np.zeros((by * 4, bx * 4), bool)
        tp[:lh, :lw] = touch
        tb = ndi.binary_dilation(tp.reshape(by, 4, bx, 4).any((1, 3)), iterations=1)
        tb[:, :west_blk] = False
        if tb.any():
            cs = np.flatnonzero(tb.any(0))
            b0, b1 = int(cs[0]), int(cs[-1]) + 1
            pad = np.zeros((by * 4, (b1 - b0) * 4, 3), np.float32)
            xa, xb = b0 * 4, min(lw, b1 * 4)
            pad[:lh, :xb - xa] = cur[:, xa:xb]
            pad[lh:, :xb - xa] = cur[-1:, xa:xb]
            if xb - xa < pad.shape[1]:
                pad[:, xb - xa:] = pad[:, xb - xa - 1:xb - xa]
            enc = NM.bc3.encode_image(NM.normals_to_rgba(pad))
            del pad
            lv = np.frombuffer(nb, np.uint8, by * bx * 16, off).reshape(by, bx, 16).copy()
            sub = tb[:, b0:b1]
            lv[:, b0:b1][sub] = enc[sub]
            nb[off:off + by * bx * 16] = lv.tobytes()
            blocks += int(sub.sum())
            del enc, lv
        off += by * bx * 16
    assert off == len(nb)
    return bytes(nb), blocks


# ---------------------------------------------------------------- tile_list
def read_tl(raw):
    from mt_lib import read_tiles
    tl = read_tiles(raw)
    off = len(raw) - tl.records.size * tl.records.dtype.itemsize
    return tl, off


def model_axis(name):
    """ridge axis of a vanilla mountain model in image degrees (y down), None for round models (west-measured rule)."""
    m = re.search(r"_(\d+)_([lr])$", name.split("\\")[4])
    if not m:
        return None
    a = int(m.group(1))
    return -(90 - a) if m.group(2) == "r" else (90 - a)


def ang_diff(a, b):
    d = abs((a - b) % 180.0)
    return min(d, 180.0 - d)


def ridge_axis(Hs, tr, tc, K):
    """principal axis (image degrees, y down) and eccentricity of the relief above the median in a K-tile box."""
    h = K // 2
    w = Hs[max(0, tr - h):tr + h + 1, max(0, tc - h):tc + h + 1].astype(np.float64)
    w = w - np.median(w)
    w[w < 0] = 0
    m = w.sum()
    if m <= 0:
        return 0.0, 0.0
    yy, xx = np.mgrid[0:w.shape[0], 0:w.shape[1]]
    cy, cx = (w * yy).sum() / m, (w * xx).sum() / m
    sxx = (w * (xx - cx) ** 2).sum() / m
    syy = (w * (yy - cy) ** 2).sum() / m
    sxy = (w * (xx - cx) * (yy - cy)).sum() / m
    th = 0.5 * math.degrees(math.atan2(2 * sxy, sxx - syy))
    ecc = math.sqrt(max(((sxx - syy) / 2) ** 2 + sxy ** 2, 0)) / ((sxx + syy) / 2 + 1e-9)
    return th, ecc


def body_tiles(base_pack):
    """impassable mountain bodies at tile res (north up): ppd 2, not flat-obstacle ground, components >= 4 hexes
    (heights_step.hex_classes rule, read from BASE logic)."""
    from mc_common import Context
    import d6_misleading as D6
    ctx = Context(Path(base_pack), east=CL.EAST_PACK)   # r2: archived east pack, not v18b_final
    t = ctx.ppd.copy()
    ground = ctx.grid[:, :, 2].copy()
    ctx.close()
    imp = (t == 2) & ~np.isin(ground, D6.NON_MOUNTAIN_GROUND)
    lab, n = ndi.label(imp, np.ones((3, 3), bool))
    size = np.bincount(lab.ravel(), minlength=n + 1)
    size[0] = 0
    body = imp & (size[lab] >= 4)
    tr = np.arange(TH)
    hr = np.clip((1760 - tr) // 2, 0, body.shape[0] - 1)
    hc = np.arange(TW) // 2
    return body[hr][:, hc]


def guard_tiles(base_pack):
    """towns/ports/walls/k46/k48 guards, Mogao and ppd 5/6/9 (cliff_lib.Base) at tile res, east block."""
    b = CL.Base(base_pack)
    g = b.parts["guards"] | b.parts["mogao"] | b.parts["ppd_5_6_9"]
    full = np.zeros((TH * 4, W_PX), bool)
    full[:H_PX, CL.X_EAST_PX:] = g[:TH * 4]
    del b
    return full.reshape(TH, 4, TW, 4).any((1, 3))


def place_mountains(new, rec, names, K, fam, r, c, keep_old, removed, body, guards, wt, wl, lines, peaks=None):
    """new mountain decal records on the summits of the new heights. Returns (records, report)."""
    names = list(names)
    mtn_models = {}
    for i, n in enumerate(names):
        f_ = n.split("\\")[3] if n.count("\\") > 3 else ""
        if not f_.endswith("_mountains") or "custom_" in n:
            continue
        k = FIT.get(n)
        if not k:
            continue
        mtn_models.setdefault(f_, []).append((i, int(k), model_axis(n)))
    Hs = ndi.gaussian_filter(new[2::4, 2::4][:TH].astype(np.float32), 1.0)
    east = np.zeros((TH, TW), bool)
    east[:, EDIT_TILE:] = True
    if peaks is None:
        mx = ndi.maximum_filter(Hs, SUMMIT_WIN)
        mn = ndi.minimum_filter(Hs, PROM_WIN)
        summit = (Hs >= mx) & (Hs - mn >= PROM_MIN) & body & east
        ty, tx = np.nonzero(summit)
    else:
        ty, tx = peaks
    din = ndi.distance_transform_edt(body).astype(np.float32)
    o = np.lexsort((tx, ty, -Hs[ty, tx]))
    ty, tx = ty[o], tx[o]
    # family / climate source: the removed + kept old east decals
    src = np.flatnonzero(removed | keep_old)
    scen = np.c_[r[src] + K[src] // 2, c[src] + K[src] // 2].astype(float)
    tree = cKDTree(scen)
    bmin, bmax = tile_minmax(new)
    kept = [(float(r[i] + K[i] // 2), float(c[i] + K[i] // 2), int(K[i])) for i in np.flatnonzero(keep_old)]
    ktree_pts = list(kept)
    out, rep = [], dict(candidates=int(len(ty)), water=0, lines=0, guard=0, flat=0, stretched=0, spaced=0, edge=0, near_water=0)
    rep_rej = []
    yy_cache = {}

    def water_floor(r0, c0, k, win, disk):
        """None = refuse (drawn water in the core, or a bed deeper than the D5/D9 room); else the lowest hmin that keeps the
        mesh from straddling the water plane (D9) while still wrapping the ground (D5 mountain dmin <= +0.002)."""
        w = wt[r0:r0 + k, c0:c0 + k]
        if not w.any():
            return 0.0
        if (wt[win] & disk).any():
            return None
        wmx = float(wl[r0:r0 + k, c0:c0 + k].max())
        amin_ = float(bmin[r0:r0 + k, c0:c0 + k].min())
        if amin_ < wmx - STRAD - 0.002 * 65535 + 30:
            return None
        return wmx - STRAD + 1
    for y, x in zip(ty.tolist(), tx.tolist()):
        Kt = int(np.clip(round(K_PER_DIN * float(din[y, x])), K_MIN, K_MAX))
        _, j = tree.query((y, x))
        f_ = fam[src[j]]
        if f_ not in mtn_models:
            f_ = "atlantic_mountains"
        b_ = int(rec["b"][src[j]])
        # span over the target footprint; grow K until span/K is inside vanilla, never stretch beyond it
        def span_of(kk):
            r0, c0 = max(0, y - kk // 2), max(0, x - kk // 2)
            return float(bmax[r0:r0 + kk, c0:c0 + kk].max()) - float(bmin[r0:r0 + kk, c0:c0 + kk].min())
        sizes = sorted({k for _, k, _ in mtn_models[f_]})
        Kc0 = min(sizes, key=lambda k: (abs(k - Kt), k))
        # largest first: the target size, then smaller sizes when the footprint hits water, a line, a guard or the edge
        why, Kc = None, None
        for Kk in [k for k in sorted(sizes, reverse=True) if k <= Kc0]:
            sp = span_of(Kk)
            Kg = Kk
            while sp / Kg > SPAN_K_MAX and Kg < sizes[-1]:
                Kg = min(k for k in sizes if k > Kg)
                sp = span_of(Kg)
            if sp / Kg < SPAN_K_MIN:
                why = why or "flat"
                continue
            r0, c0 = y - Kg // 2, x - Kg // 2
            if r0 < 0 or c0 < EDIT_TILE or r0 + Kg > TH - 1 or c0 + Kg > TW:
                why = why or "edge"
                continue
            if any((y - py) ** 2 + (x - px) ** 2 < (DEDUPE * (Kg + pk) / 2) ** 2 for py, px, pk in ktree_pts):
                why = why or "spaced"
                continue
            cr = max(1, int(round(CORE * Kg)))
            if cr not in yy_cache:
                gy, gx = np.ogrid[-cr:cr + 1, -cr:cr + 1]
                yy_cache[cr] = gy ** 2 + gx ** 2 <= cr * cr
            disk = yy_cache[cr]
            win = (slice(y - cr, y + cr + 1), slice(x - cr, x + cr + 1))
            if water_floor(r0, c0, Kg, win, disk) is None:
                why = why or "water"
                continue
            if (lines[win] & disk).any():
                why = why or "lines"
                continue
            if (guards[win] & disk).any():
                why = why or "guard"
                continue
            Kc, stretched = Kg, sp / Kg > SPAN_K_MAX
            break
        if Kc is None:
            rep[why or "flat"] += 1
            rep_rej.append((int(y), int(x), int(Hs[y, x]), why or "flat"))
            continue
        th, ecc = ridge_axis(Hs, y, x, Kc)
        best = None
        for (si, mk, ax) in mtn_models[f_]:
            if mk > Kc or Kc - mk > 4:
                continue
            for fl in (16, 32, 64, 128):
                if ax is None:
                    if fl != 16:
                        continue
                    sc = (0.0 if ecc < ROUND_ECC else 45.0) + 3 * abs(mk - Kc)
                else:
                    a2 = ax + (90 if fl in (32, 128) else 0)
                    sc = ang_diff(a2, th) * (1.0 if ecc >= ROUND_ECC else 0.2) + 3 * abs(mk - Kc) + (10.0 if ecc < ROUND_ECC else 0)
                key = (round(sc, 6), names[si], fl)
                if best is None or key < best[0]:
                    best = (key, si, mk, fl)
        if best is None:
            continue
        _, si, mk, fl = best
        r0, c0 = y - mk // 2, x - mk // 2
        lo = float(bmin[r0:r0 + mk, c0:c0 + mk].min())
        hi = float(bmax[r0:r0 + mk, c0:c0 + mk].max())
        crm = max(1, int(round(CORE * mk)))
        gy, gx = np.ogrid[-crm:crm + 1, -crm:crm + 1]
        flo = water_floor(r0, c0, mk, (slice(y - crm, y + crm + 1), slice(x - crm, x + crm + 1)), gy ** 2 + gx ** 2 <= crm * crm)
        if flo is None:
            rep["water"] += 1
            rep_rej.append((int(y), int(x), int(Hs[y, x]), "water_model"))
            continue
        rep["near_water"] += int(flo > 0)
        hmin = max(0.0, lo - MARGIN["mtn"][0], flo)
        hmax = min(65535.0, hi + MARGIN["mtn"][1])
        out.append((si, (r0 << 16) | c0, fl, 7, b_, np.float32(hmin / 65535), np.float32(hmax / 65535)))
        ktree_pts.append((float(y), float(x), mk))
        rep["stretched"] += int(stretched)
    arr = np.zeros(len(out), rec.dtype)
    for k_, v in enumerate(out):
        arr[k_] = v
    rep["placed"] = len(out)
    rep["rejected"] = rep_rej
    return arr, rep


# ---------------------------------------------------------------- r3: chained ridge meshes along the range skeleton
# control 12-04 (M3 shots E09/E10/E11/E19/H01): vanilla ranges read as ranges because elongated rock-capped meshes are laid
# end to end along the crest, each turned to the crest direction, overlapping; ours were isolated cones at peak points.
# Vanilla measured (heights_derive/vchain.py, work/vsize.py; Alps + Caucasus): shapes oval 0.51 / point 0.23 / round 0.14 /
# short 0.09; K p50 26-28 (point 37, oval 28-31, short 22, round 10); K / body width p50 1.9-2.1; nearest neighbour
# distance / mean K p50 0.63-0.76; axis within 30 deg of the skeleton 0.55-0.75; skeleton coverage 0.44-0.59.
BODY_CSVS = [ROOT / "out/codex_tasks/terrain_v2/heights_derive/ref/cells_merge_r2_8cffcfa9.csv",
             ROOT / "out/codex_tasks/terrain_v2/heights_derive/ref/cells_spur_r2_8a76f45a.csv",
             ROOT / "out/codex_tasks/terrain_v2/heights_derive/ref/cells_spine_r2_8d14fb31.csv"]
SK_MIN_DT = 1.5            # tiles: skeleton = ridge of the body distance transform at least this far inside
SK_DIR_SIGMA = 5.0         # tiles: smoothing of the skeleton structure tensor (local crest direction)
K_PER_WIDTH = 2.0          # vanilla K / body width p50 1.9-2.1
CH_K_MIN, CH_K_MAX = 26, 40       # east bodies are narrower than vanilla (half width p50 3.2 vs 5 tiles); 26 = vanilla range K p50
CH_STEP = 0.70             # centre step along the chain / K (vanilla nn d_rel p50 0.63-0.76)
CH_SNAP = 0.35             # search radius around the stepped point / K
CH_GAP_TRIES = 2           # a failed link is retried one step further; two in a row end the chain (a pass or the end)
CH_DEDUPE = 0.45           # centres closer than CH_DEDUPE * (K1 + K2) / 2 to any other decal are refused (vanilla p10 0.36-0.53)
CH_MAX_ANG = 20.0          # model axis within this of the crest direction (model axes come in 15-30 deg steps)
CH_MAX_ANG2 = 35.0         # fallback when no model of the allowed sizes has an axis within CH_MAX_ANG
CH_K_OVER = 4              # models up to target K + this
CAP_HALF_LEN, CAP_HALF_W = 0.35, 0.12   # capsule core (share of K): no guard or drawn water inside
CAP_LINE_W = 0.06          # road/river centres (undilated) refused only this close to the axis segment: vanilla puts a line
                           # centre within 0.12 K of the axis on 11% of its meshes, p5 0.07 K (work/vlines.py)
POINT_SHARE = 0.25         # vanilla range share of point (spire) meshes; used at local crest summits only
ISO_SHAPES = ("round", "point")
SNOW_FAMS = ("alpine_mountains",)  # families with a snow layer (mapcheck D1)
DESERT_B = (1, 4, 6)       # layer-6 climate bytes of vanilla Sahara / Arabia / N Africa (mapcheck D1)
DESERT_SHARE = 0.35        # a snow family is refused when this share of the footprint is sand / desert ground (D1 flags 0.5)


def desert_ground(rec, names, K, r, c):
    """tile grid: layer-6 ground is sand_* or desert climate (mapcheck D1 'forbidden'); big tiles first, small ones on top."""
    fams = np.array([n.split("\\")[3] if n.count("\\") > 3 else "" for n in names])
    bad = np.char.startswith(fams[rec["s"]].astype(str), "sand") | np.isin(rec["b"], DESERT_B)
    out = np.zeros((TH, TW), bool)
    idx = np.flatnonzero(rec["a"] == 6)
    for k in sorted(set(K[idx].tolist()), reverse=True):
        for i in idx[K[idx] == k]:
            out[max(0, r[i]):r[i] + k, max(0, c[i]):c[i] + k] = bad[i]
    return out


def shape_of(name):
    b = name.split("\\")[4]
    for s in ("round", "point", "oval", "short"):
        if f"_{s}" in b or b.startswith(s):
            return s
    return "custom"


def body_with_csvs(body):
    """add the heights' logic cells (massif merges, range spines, spurs; pass=0) to the impassable bodies (tile res)."""
    b = body.copy()
    for f_ in BODY_CSVS:
        for ln in f_.read_text().splitlines()[1:]:
            p = ln.split(",")
            if len(p) < 3 or p[2].strip() != "0":
                continue
            hc, hr = int(p[0]), int(p[1])
            tr0 = 1760 - 2 * hr - 1
            b[max(tr0, 0):max(tr0 + 2, 0), 2 * hc:2 * hc + 2] = True
    return b


def skeleton_dir(body):
    dt = ndi.distance_transform_edt(body).astype(np.float32)
    sk = body & (dt >= SK_MIN_DT) & (dt >= ndi.maximum_filter(dt, size=3) - 1e-6)
    # float64: second moments on absolute coordinates (x^2 up to 1.7e7) lose the local variance in float32
    s = sk.astype(np.float64)
    yy, xx = np.mgrid[0:body.shape[0], 0:body.shape[1]].astype(np.float64)
    g = lambda a: ndi.gaussian_filter(a, SK_DIR_SIGMA)  # noqa: E731
    m0 = g(s) + 1e-6
    mx, my = g(s * xx) / m0, g(s * yy) / m0
    sxx = g(s * xx * xx) / m0 - mx * mx
    syy = g(s * yy * yy) / m0 - my * my
    sxy = g(s * xx * yy) / m0 - mx * my
    del yy, xx
    th = 0.5 * np.degrees(np.arctan2(2 * sxy, sxx - syy))
    return sk, dt, th.astype(np.float32)


def capsule(k, ax, w=CAP_HALF_W):
    """boolean (k+1, k+1) core mask centred on the decal centre: segment along ax (None = disc), half width w * k."""
    h = k / 2.0
    yy, xx = np.mgrid[0:k + 1, 0:k + 1].astype(np.float64)
    dx, dy = xx - h, yy - h
    if ax is None:
        return dx * dx + dy * dy <= (w * 2 * k) ** 2
    a = math.radians(ax)
    ux, uy = math.cos(a), math.sin(a)
    t = np.clip(dx * ux + dy * uy, -CAP_HALF_LEN * k, CAP_HALF_LEN * k)
    return (dx - t * ux) ** 2 + (dy - t * uy) ** 2 <= max(1.0, w * k) ** 2


def place_chain(new, rec, names, K, fam, r, c, keep_old, removed, body, guards, wt, wl, lines, lines0):
    """mountain decal records chained along the range skeleton, then isolated summits. Returns (records, report)."""
    names = list(names)
    models = {}
    for i, n in enumerate(names):
        f_ = n.split("\\")[3] if n.count("\\") > 3 else ""
        if not f_.endswith("_mountains") or "custom_" in n:
            continue
        k = FIT.get(n)
        if k:
            models.setdefault(f_, []).append((i, int(k), model_axis(n), shape_of(n)))
    for f_ in models:
        models[f_].sort(key=lambda t: (t[1], names[t[0]]))
    Hs = ndi.gaussian_filter(new[2::4, 2::4][:TH].astype(np.float32), 1.0)
    bmin, bmax = tile_minmax(new)
    body = body_with_csvs(body)
    sk, dt, th = skeleton_dir(body)
    wide = ndi.maximum_filter(dt, size=9)
    east = np.zeros((TH, TW), bool)
    east[:, EDIT_TILE:] = True
    sk &= east
    src = np.flatnonzero(removed | keep_old)
    tree = cKDTree(np.c_[r[src] + K[src] // 2, c[src] + K[src] // 2].astype(float))
    src_ns = src[~np.isin(fam[src], SNOW_FAMS)]
    tree_ns = cKDTree(np.c_[r[src_ns] + K[src_ns] // 2, c[src_ns] + K[src_ns] // 2].astype(float))
    desert = desert_ground(rec, names, K, r, c)
    buckets = {}

    def add_pt(py, px, pk):
        buckets.setdefault((int(py) // 40, int(px) // 40), []).append((py, px, pk))

    def crowded(y, x, mk):
        by, bx = y // 40, x // 40
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for py, px, pk in buckets.get((by + dy, bx + dx), ()):
                    if (y - py) ** 2 + (x - px) ** 2 < (CH_DEDUPE * (mk + pk) / 2) ** 2:
                        return True
        return False
    for i in np.flatnonzero(keep_old):
        add_pt(float(r[i] + K[i] // 2), float(c[i] + K[i] // 2), int(K[i]))
    out = []
    rep = dict(chains=0, chain_links=0, seeds_failed=0, links_failed=0, why={}, shapes={}, rejected=[])
    proc = np.zeros((TH, TW), bool)

    def why(w):
        rep["why"][w] = rep["why"].get(w, 0) + 1

    def span(y, x, kk):
        r0, c0 = y - kk // 2, x - kk // 2
        return float(bmax[r0:r0 + kk + 1, c0:c0 + kk + 1].max()) - float(bmin[r0:r0 + kk + 1, c0:c0 + kk + 1].min())

    def core_hits(mask, y, x, kk, cm):
        h = kk // 2
        return bool((mask[y - h:y - h + kk + 1, x - h:x - h + kk + 1] & cm).any())

    def floor_of(y, x, kk, cm):
        r0, c0 = y - kk // 2, x - kk // 2
        w = wt[r0:r0 + kk, c0:c0 + kk]
        if not w.any():
            return 0.0
        if core_hits(wt, y, x, kk, cm):
            return None
        wmx = float(wl[r0:r0 + kk, c0:c0 + kk].max())
        if float(bmin[r0:r0 + kk, c0:c0 + kk].min()) < wmx - STRAD - 0.002 * 65535 + 30:
            return None
        return wmx - STRAD + 1

    def try_place(y, x, ang, shapes, kt, grown=False):
        """best model of the allowed shapes, largest size <= kt first, axis within CH_MAX_ANG of ang; None + reason."""
        _, j = tree.query((y, x))
        sj = src[j]
        if fam[sj] in SNOW_FAMS:
            h_ = kt // 2
            if desert[max(0, y - h_):y + h_ + 1, max(0, x - h_):x + h_ + 1].mean() >= DESERT_SHARE:
                # no snow-capped rock on sand / desert ground: the nearest snowless family instead
                sj = src_ns[tree_ns.query((y, x))[1]]
                rep["desert_swaps"] = rep.get("desert_swaps", 0) + 1
        f_ = fam[sj] if fam[sj] in models else "atlantic_mountains"
        b_ = int(rec["b"][sj])
        last = "no_model"
        cands = []
        for lim in (CH_MAX_ANG, CH_MAX_ANG2):
            for si, mk, ax, sh in models[f_]:
                if sh not in shapes or mk > kt + CH_K_OVER:
                    continue
                for fl in (16, 32, 64, 128):
                    if ax is None:
                        if fl != 16:
                            continue
                        a2, err = None, 0.0
                    else:
                        a2 = ax + (90 if fl in (32, 128) else 0)
                        err = ang_diff(a2, ang) if ang is not None else 0.0
                        if ang is not None and err > lim:
                            continue
                    cands.append((-mk, shapes.index(sh), round(err, 3), names[si], fl, si, mk, a2, sh))
            if cands:
                break
        cands.sort()
        tried = set()
        for _, _, err, _, fl, si, mk, a2, sh in cands:
            key = (mk, a2 is None)
            if key in tried and last in ("edge", "spaced", "flat", "stretch"):
                continue
            tried.add(key)
            h = mk // 2
            if y - h < 0 or x - h < EDIT_TILE or y - h + mk + 1 > TH - 1 or x - h + mk + 1 > TW:
                last = "edge"
                continue
            if crowded(y, x, mk):
                last = "spaced"
                continue
            sp = span(y, x, mk)
            if sp / mk > SPAN_K_MAX:
                last = "stretch"
                continue
            if sp / mk < SPAN_K_MIN:
                last = "flat"
                continue
            cm = capsule(mk, a2)
            if core_hits(lines0, y, x, mk, capsule(mk, a2, CAP_LINE_W)):
                last = "lines"
                continue
            if core_hits(guards, y, x, mk, cm):
                last = "guard"
                continue
            flo = floor_of(y, x, mk, cm)
            if flo is None:
                last = "water"
                continue
            r0, c0 = y - h, x - h
            lo = float(bmin[r0:r0 + mk, c0:c0 + mk].min())
            hi = float(bmax[r0:r0 + mk, c0:c0 + mk].max())
            hmin = max(0.0, lo - MARGIN["mtn"][0], flo)
            hmax = min(65535.0, hi + MARGIN["mtn"][1])
            out.append((si, (r0 << 16) | c0, fl, 7, b_, np.float32(hmin / 65535), np.float32(hmax / 65535)))
            add_pt(float(y), float(x), mk)
            rep["shapes"][sh] = rep["shapes"].get(sh, 0) + 1
            return mk, a2
        if last == "stretch" and not grown and kt < CH_K_MAX:
            return try_place(y, x, ang, shapes, CH_K_MAX, True)
        return None, last

    def mark(y, x, rad):
        rad = max(1, int(rad))
        y0, y1, x0, x1 = max(0, y - rad), min(TH, y + rad + 1), max(0, x - rad), min(TW, x + rad + 1)
        gy, gx = np.ogrid[y0 - y:y1 - y, x0 - x:x1 - x]
        proc[y0:y1, x0:x1] |= gy * gy + gx * gx <= rad * rad

    def k_target(y, x):
        return int(np.clip(round(K_PER_WIDTH * 2 * float(wide[y, x])), CH_K_MIN, CH_K_MAX))

    def shapes_at(y, x, kt):
        """point (spire) at a local crest summit while under the vanilla share, else elongated ridges first."""
        h = max(2, kt // 2)
        win = (slice(max(0, y - h), y + h + 1), slice(max(0, x - h), x + h + 1))
        top = Hs[y, x] >= float(np.where(sk[win], Hs[win], -1).max()) - 1e-3
        n_all = max(1, sum(rep["shapes"].values()))
        if top and rep["shapes"].get("point", 0) / n_all < POINT_SHARE:
            return ("point", "oval", "short")
        return ("oval", "short", "point")

    sy, sx = np.nonzero(sk)
    order = np.lexsort((sx, sy, -Hs[sy, sx]))
    for o in order.tolist():
        y, x = int(sy[o]), int(sx[o])
        if proc[y, x]:
            continue
        kt = k_target(y, x)
        mk, a2 = try_place(y, x, float(th[y, x]), shapes_at(y, x, kt), kt)
        if mk is None:
            rep["seeds_failed"] += 1
            why("seed_" + a2)
            rep["rejected"].append((y, x, int(Hs[y, x]), "seed_" + a2))
            mark(y, x, 3)
            continue
        rep["chains"] += 1
        mark(y, x, 0.45 * mk)
        for sgn in (1.0, -1.0):
            cy, cx, ck = y, x, mk
            ca = float(th[y, x])
            u = (math.cos(math.radians(ca)) * sgn, math.sin(math.radians(ca)) * sgn)
            fails = 0
            dist = CH_STEP * ck
            while fails < CH_GAP_TRIES:
                ty_, tx_ = cy + u[1] * dist, cx + u[0] * dist
                rad = CH_SNAP * ck
                y0, y1 = max(0, int(ty_ - rad)), min(TH, int(ty_ + rad) + 1)
                x0, x1 = max(0, int(tx_ - rad)), min(TW, int(tx_ + rad) + 1)
                win = sk[y0:y1, x0:x1] & ~proc[y0:y1, x0:x1]
                if not win.any():
                    break
                wy, wx = np.nonzero(win)
                wy, wx = wy + y0, wx + x0
                d2 = (wy - ty_) ** 2 + (wx - tx_) ** 2
                ok = d2 <= rad * rad
                if not ok.any():
                    break
                wy, wx = wy[ok], wx[ok]
                k = np.lexsort((wx, wy, -Hs[wy, wx]))[0]
                ny, nx = int(wy[k]), int(wx[k])
                na = float(th[ny, nx])
                nu = (math.cos(math.radians(na)), math.sin(math.radians(na)))
                if nu[0] * u[0] + nu[1] * u[1] < 0:
                    nu = (-nu[0], -nu[1])
                kt = k_target(ny, nx)
                mk2, a3 = try_place(ny, nx, na, shapes_at(ny, nx, kt), kt)
                if mk2 is None:
                    fails += 1
                    rep["links_failed"] += 1
                    why("link_" + a3)
                    rep["rejected"].append((ny, nx, int(Hs[ny, nx]), "link_" + a3))
                    mark(ny, nx, 3)
                    dist += CH_STEP * ck
                    continue
                rep["chain_links"] += 1
                mark(ny, nx, 0.45 * mk2)
                cy, cx, ck, u, fails = ny, nx, mk2, nu, 0
                dist = CH_STEP * (ck + mk2) / 2
    chain_n = len(out)
    # isolated summits off the skeleton (small bodies): round / point only, vanilla spacing
    mx = ndi.maximum_filter(Hs, SUMMIT_WIN)
    mn = ndi.minimum_filter(Hs, PROM_WIN)
    ty, tx = np.nonzero((Hs >= mx) & (Hs - mn >= PROM_MIN) & body & east & ~proc)
    o = np.lexsort((tx, ty, -Hs[ty, tx]))
    for y, x in zip(ty[o].tolist(), tx[o].tolist()):
        kt = int(np.clip(round(K_PER_WIDTH * 2 * float(wide[y, x])), 10, CH_K_MAX))
        mk, a2 = try_place(y, x, None, ISO_SHAPES, kt)
        if mk is None:
            why("iso_" + a2)
    rep["isolated"] = len(out) - chain_n
    rep["placed"] = len(out)
    rep["skeleton_cells"] = int(sk.sum())
    rep["skeleton_processed"] = int((sk & proc).sum())
    arr = np.zeros(len(out), rec.dtype)
    for k_, v in enumerate(out):
        arr[k_] = v
    return arr, rep


def patch_tiles(raw, old, new, base_pack, campaign, peaks=None):
    tl, off = read_tl(raw)
    rec = tl.records.copy()
    names = np.array(tl.names)
    import tiles as T
    K = np.array([FIT.get(n) or (T.tile_size(n) or 0) for n in tl.names], np.int64)[rec["s"]]
    fam = np.array([n.split("\\")[3] if n.count("\\") > 3 else "" for n in tl.names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    eastrec = c >= WEST_TILE
    chg = (old != new)
    cell = np.zeros((TH, TW), bool)
    cell[:H_PX // 4] = chg[:H_PX // 4 * 4].reshape(H_PX // 4, 4, TW, 4).any((1, 3))
    cell = ndi.binary_dilation(cell, iterations=3)     # tiles.HEIGHT_DILATE_PX 9 px
    touched = eastrec & (K > 0) & window_any(cell, r, c, K)
    is_mtn = (rec["a"] == 7) & np.char.endswith(fam.astype(str), "_mountains")
    removed = touched & is_mtn
    keep_old = eastrec & is_mtn & ~removed
    log("tiles: east records", int(eastrec.sum()), "touched", int(touched.sum()), "mountain decals removed", int(removed.sum()),
        "kept", int(keep_old.sum()))
    wt, wl = drawn_water(campaign, new)
    # road and river decal footprints (tile res), padded
    lines = np.zeros((TH, TW), bool)
    li = np.flatnonzero((rec["a"] == 7) & np.isin(fam, ("river", "roads", "roads_climate", "river_crossing", "river_start",
                                                            "river_mouth")))
    # the drawn line runs through the decal centre: mark the centre cell (a full footprint would forbid whole valleys)
    lines[np.clip(r[li] + K[li] // 2, 0, TH - 1), np.clip(c[li] + K[li] // 2, 0, TW - 1)] = True
    lines0 = lines.copy()
    lines = ndi.binary_dilation(lines, iterations=LINE_PAD)
    log("lines mask")
    body = body_tiles(base_pack)
    log("body mask")
    guards = guard_tiles(base_pack)
    log("masks: body tiles", int(body.sum()), "guard tiles", int(guards.sum()), "line tiles", int(lines.sum()))
    # r3: chained ridge meshes along the skeleton + isolated summits (place_mountains kept for reference / --peaks)
    if peaks is None:
        newm, prep = place_chain(new, rec, names, K, fam, r, c, keep_old, removed, body, guards, wt, wl, lines, lines0)
    else:
        newm, prep = place_mountains(new, rec, names, K, fam, r, c, keep_old, removed, body, guards, wt, wl, lines, peaks)
    log("mountains", json.dumps({k: v for k, v in prep.items() if k != "rejected"}, default=int))
    # bounds on the new ground for every other touched record
    bmin, bmax = tile_minmax(new)
    # plus east layer-7 records that already break the D5 bounds on the final ground (pre-existing, e.g. coast pieces
    # far taller than the shore), except the Mogao box (the dune session owns its pieces)
    q = np.flatnonzero(eastrec & (K > 0) & ~touched & (rec["a"] == 7))
    qmin, qmax = footprint_minmax(bmin, bmax, r[q], c[q], K[q])
    dmin = rec["hmin"][q].astype(np.float64) * 65535 - qmin
    dmax = rec["hmax"][q].astype(np.float64) * 65535 - qmax
    lim = np.where(is_mtn[q][:, None], np.array(D5_MTN)[None], np.array(D5_FLAT)[None])
    bad = (dmin < lim[:, 0]) | (dmin > lim[:, 1]) | (dmax < lim[:, 2]) | (dmax > lim[:, 3])
    mc0, mc1, mr0, mr1 = CL.MOGAO_BOX_HEX
    mm = CL.MOGAO_MARGIN_HEX
    tr_c, tc_c = r[q] + K[q] // 2, c[q] + K[q] // 2
    in_mogao = (tc_c >= 2 * (mc0 - mm)) & (tc_c <= 2 * (mc1 + mm + 1)) & (tr_c >= 1760 - 2 * (mr1 + mm + 1)) & (tr_c <= 1760 - 2 * (mr0 - mm))
    pre = np.zeros(len(rec), bool)
    pre[q[bad & ~in_mogao]] = True
    log("pre-existing D5 layer-7 records re-bounded", int(pre.sum()), "left in the Mogao box", int((bad & in_mogao).sum()))
    idx = np.flatnonzero((touched & ~removed) | pre)
    amin, amax = footprint_minmax(bmin, bmax, r[idx], c[idx], K[idx])
    lay = rec["a"][idx].astype(int)
    mt = is_mtn[idx]
    m_lo = np.array([MARGIN["mtn"][0] if m else MARGIN.get(a, MARGIN[7])[0] for a, m in zip(lay, mt)], np.float64)
    m_hi = np.array([MARGIN["mtn"][1] if m else MARGIN.get(a, MARGIN[7])[1] for a, m in zip(lay, mt)], np.float64)
    lo = np.clip(amin - m_lo, 0, 65535)
    hi = np.clip(amax + m_hi, 0, 65535)
    # D9: a layer-7 record with drawn water in its footprint must not start to straddle the water plane
    k7 = lay == 7
    wf = window_any(wt, r[idx], c[idx], K[idx])
    wmax = np.zeros(len(idx))
    for kk in np.unique(K[idx]):
        sel = np.flatnonzero(K[idx] == kk)
        x = ndi.maximum_filter(wl, size=kk, origin=-(kk // 2), mode="nearest") if kk > 1 else wl
        wmax[sel] = x[np.clip(r[idx][sel], 0, TH - 1), np.clip(c[idx][sel], 0, TW - 1)]
    o_lo = rec["hmin"][idx].astype(np.float64) * 65535
    o_hi = rec["hmax"][idx].astype(np.float64) * 65535
    st_old = np.minimum(wmax - o_lo, o_hi - wmax)
    st_new = np.minimum(wmax - lo, hi - wmax)
    fix = k7 & wf & (st_new > STRAD) & (st_old <= STRAD)
    # raise hmin to the plane - STRAD, unless that leaves the ground under the record (then lower hmax instead)
    lo_f = np.maximum(lo, wmax - STRAD + 1)
    use_lo = lo_f - amin <= 0.002 * 65535
    lo = np.where(fix & use_lo, lo_f, lo)
    hi = np.where(fix & ~use_lo, np.minimum(hi, wmax + STRAD - 1), hi)
    still = k7 & wf & (np.minimum(wmax - lo, hi - wmax) > STRAD) & (st_old <= STRAD)
    keep_straddle = k7 & wf & (st_old > STRAD)
    rec["hmin"][idx] = (lo / 65535).astype(np.float32)
    rec["hmax"][idx] = (hi / 65535).astype(np.float32)
    drep = dict(touched=int(len(idx)), pre_existing_d5=int(pre.sum()),by_layer={int(a): int((lay == a).sum()) for a in np.unique(lay)},
                d9_clamped=int(fix.sum()), d9_clamp_hmin=int((fix & use_lo).sum()), d9_unresolved=int(still.sum()),
                d9_already_straddling=int(keep_straddle.sum()))
    log("bounds", json.dumps(drep))
    rec2 = np.concatenate([rec[~removed], newm])
    head = bytearray(raw[:76])
    struct.pack_into("<I", head, 4, len(rec2))
    out = bytes(head) + raw[76:off] + np.ascontiguousarray(rec2).tobytes()
    return out, dict(mountains=prep, bounds=drep, removed=int(removed.sum()), kept_old=int(keep_old.sum()),
                     records=[int(len(rec)), int(len(rec2))])


# ---------------------------------------------------------------- trees
def patch_trees(raw, old, new):
    from mt_lib import read_trees, encode_trees
    header, models = read_trees(raw)
    _, x0, z0, x1, z1 = struct.unpack("<I4f", header[:20])
    cut = x0 + (x1 - x0) * 940 / 2040          # gates_beta west: x < cut untouched
    H, W = old.shape
    samp = []
    fh, fy = [], []
    for name, recs in models:
        fx = np.asarray(recs["x"], float)
        fz = np.asarray(recs["z"], float)
        tx = (fx - x0) * (x1 - x0) ** -1 * (round(x1 * 1016 / 678.5) * 8)
        ty = (1 - (fz - z0) / (z1 - z0)) * 880 * 8
        px = np.clip(tx.astype(int), 0, W - 1)
        py = np.clip(ty.astype(int), 0, H - 1)
        b0, b1 = old[py, px].astype("f8"), new[py, px].astype("f8")
        w = px // 8 < 940
        fh.append(b0[w])
        fy.append(np.asarray(recs["y"], "f8")[w])
        samp.append((name, recs, b0, b1, np.asarray(recs["x"]) >= cut))
    a, b = np.polyfit(np.concatenate(fh), np.concatenate(fy), 1)
    out, moved, clamped = [], 0, 0
    for name, recs, b0, b1, e in samp:
        r2 = recs.copy()
        y = r2["y"].astype("f8")
        y2 = y + a * (b1 - b0)
        err = y2 - (a * b1 + b)
        errc = np.clip(err, *TREE_ERR)
        y3 = a * b1 + b + errc
        y3 = np.where(err == errc, y2, y3)
        nv = np.where(e, y3, y).astype("<f4")
        ch = nv != r2["y"]
        moved += int(ch.sum())
        clamped += int((e & (err != errc)).sum())
        r2["y"] = nv
        out.append((name, r2))
    return encode_trees(header, out), {"moved": moved, "clamped_into_vanilla_range": clamped, "fit_a": float(a), "fit_b": float(b)}


# ---------------------------------------------------------------- props (長城 by r6m, others one chain link)
def patch_props(blob, old, new, others=True, gw_water=None):
    import reground_beta as RB
    import markers as MK
    replace_gw_markers, gw_sha = RB.load_gw()
    head, rec, models = MK.decode(blob)
    name = RB.names_of(rec, models)
    low = np.array([str(s).lower() for s in name])
    is_gw = np.array(["xiyu_gw" in s for s in low])
    is_w = np.array([s.startswith(RB.WONDER_NS) for s in low])
    rec2 = rec.copy()
    moved = 0
    if others:
        x = rec["m"][:, 3, 0].astype("f8")
        z = rec["m"][:, 3, 2].astype("f8")
        east = x * 2.99487 / 2 >= 940
        sel = np.flatnonzero(east & ~is_gw & ~is_w)
        d = RB.ground(new, x[sel], z[sel]) - RB.ground(old, x[sel], z[sel])
        y = (rec["m"][sel, 3, 1].astype("f8") + d).astype(np.float32)
        ch = y != rec["m"][sel, 3, 1]
        rec2["m"][sel, 3, 1] = y
        moved = int(ch.sum())
    blob2 = RB.encode(head, rec2, models) if moved else blob
    blob3 = replace_gw_markers(blob2, new)
    rep = {"props_moved": moved, "gw_tool_sha": gw_sha[:8], "gw_records": int(is_gw.sum())}
    if gw_water is not None:
        blob3, rep["gw_cut"] = cut_gw_over_water(blob3, gw_water, new)
    return blob3, rep


# ---------------------------------------------------------------- 長城 over water (control 12-04, r4)
# The gw tool only drops pieces below the sea height (6600), so a wall crossing a river on high ground (黃河 at about hex
# 1570,500-511, guard band opened 16 px each side by cliff-claude) kept wall pieces and a beacon standing in the river.
# r4: every wall piece with any of 9 points along its axis on water (drawn water, or within GW_RIVER_PAD tiles of a river line) is removed,
# beacons on water too; the last wall piece on each bank gets a beacon tower at its bank end (the gw set's tower piece) unless
# one already stands within GW_BEACON_NEAR. Ids = model@hex col,row (2 decimals) of the removed records.
GW_KX, GW_KZ, GW_R0 = 2.99487, 2.99511, 1760.35   # fix_1201_map_and_gw.replace_gw_markers world <-> tile
GW_AH, GW_BH = 1.4161e-4, -0.4987
GW_HALF = 0.74                                     # half a wall piece (STEP 1.48 world units) along its axis
GW_SCALE = 0.6
GW_BEACON_NEAR = 1.0                               # world units: an existing beacon (0.55 off the wall) at the bank end counts
GW_RIVER_FAMS = ("river", "river_crossing", "river_start", "river_mouth")
GW_LINK = 1.2                                      # river decals touch: centre distance ~ (Ki + Kj) / 2, link up to 1.2x that
GW_ORPHAN_LINK = 4.0                               # hex (mapcheck calibration gw_link_hex)
GW_ORPHAN_MIN = 3                                  # mapcheck calibration gw_min_chain
GW_RIVER_PAD = 1                                   # tiles each side of the river line (the drawn river is ~2 tiles wide)


def gw_water_mask(tiles_raw, campaign, H):
    """tile grid: drawn water on H, or inside the footprint of a river decal (layer 7)."""
    import tiles as T
    wt, _ = drawn_water(campaign, H)
    tl, _ = read_tl(tiles_raw)
    rec = tl.records
    K = np.array([FIT.get(n) or (T.tile_size(n) or 0) for n in tl.names], np.int64)[rec["s"]]
    fam = np.array([n.split("\\")[3] if n.count("\\") > 3 else "" for n in tl.names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    # the drawn river runs through the decal centres (vanilla-measured, see place_chain lines0): link each centre to the
    # neighbouring decals it touches (centre distance <= GW_LINK x mean K) and pad the line by GW_RIVER_PAD tiles
    sel = np.flatnonzero((rec["a"] == 7) & np.isin(fam, GW_RIVER_FAMS) & (c >= WEST_TILE - 64))
    cy, cx, kk = r[sel] + K[sel] / 2, c[sel] + K[sel] / 2, K[sel].astype(float)
    line = np.zeros_like(wt)
    tree = cKDTree(np.c_[cy, cx])
    for i, j in sorted(tree.query_pairs(GW_LINK * float(kk.max()) if len(kk) else 0)):
        d = math.hypot(cy[i] - cy[j], cx[i] - cx[j])
        if d > GW_LINK * (kk[i] + kk[j]) / 2:
            continue
        n = int(d * 2) + 2
        yy = np.clip(np.round(np.linspace(cy[i], cy[j], n)).astype(int), 0, TH - 1)
        xx = np.clip(np.round(np.linspace(cx[i], cx[j], n)).astype(int), 0, TW - 1)
        line[yy, xx] = True
    line[np.clip(np.round(cy).astype(int), 0, TH - 1), np.clip(np.round(cx).astype(int), 0, TW - 1)] = True
    return wt | ndi.binary_dilation(line, iterations=GW_RIVER_PAD)


def gw_tile(x, z):
    return int(math.floor((GW_R0 - z * GW_KZ))), int(math.floor(x * GW_KX))


def gw_on(mask, x, z):
    ty, tx = gw_tile(x, z)
    return bool(0 <= ty < mask.shape[0] and 0 <= tx < mask.shape[1] and mask[ty, tx])


def gw_id(name, x, z):
    return f"{name.split('/')[-1].split('.')[0]}@{x * GW_KX / 2:.2f},{(1760 - (GW_R0 - z * GW_KZ)) / 2:.2f}"


def gw_samples(name, m):
    """points that must stay dry: 9 points along a wall piece's axis, end to end (first and last = the two ends), so a river
    crossing under the piece is caught while a river running beside it is not; any other gw record its origin."""
    x, z = float(m[3, 0]), float(m[3, 2])
    if "_wall_" not in name:
        return [(x, z)]
    ax = np.array([m[2, 0], m[2, 2]], np.float64)
    ax /= max(np.linalg.norm(ax), 1e-9)
    return [(x + t * GW_HALF * ax[0], z + t * GW_HALF * ax[1]) for t in np.linspace(-1, 1, 9)]


def gw_over_water(blob, mask):
    """ids of xiyu_gw records with a sample point on water (the gate's detector)."""
    import markers as MK
    _, rec, models = MK.decode(blob)
    bad = []
    for _, s, idx in models:
        if "xiyu_gw" not in s.lower():
            continue
        for i in idx:
            if any(gw_on(mask, x, z) for x, z in gw_samples(s.lower(), rec["m"][i])):
                bad.append(gw_id(s.lower(), float(rec["m"][i][3, 0]), float(rec["m"][i][3, 2])))
    return sorted(bad)


def cut_gw_over_water(blob, mask, H):
    import markers as MK
    import reground_beta as RB
    head, rec, models = MK.decode(blob)
    HH, HW = H.shape
    Hf = H.astype(np.float32)

    def gy(x, z):   # replace_gw_markers.gy (bilinear)
        fx = min(max(x * GW_KX * 4 + 2 - 0.5, 0), HW - 2)
        fy = min(max((GW_R0 - z * GW_KZ) * 4 + 2 - 0.5, 0), HH - 2)
        x0, y0 = int(fx), int(fy)
        ax, ay = fx - x0, fy - y0
        h = (Hf[y0, x0] * (1 - ax) * (1 - ay) + Hf[y0, x0 + 1] * ax * (1 - ay) + Hf[y0 + 1, x0] * (1 - ax) * ay
             + Hf[y0 + 1, x0 + 1] * ax * ay)
        return GW_AH * float(h) + GW_BH
    name = RB.names_of(rec, models)
    low = np.array([str(v).lower() for v in name])
    gw = np.array(["xiyu_gw" in v for v in low])
    wet = np.zeros(len(rec), bool)
    for i in np.flatnonzero(gw):
        wet[i] = any(gw_on(mask, x, z) for x, z in gw_samples(low[i], rec["m"][i]))
    removed = sorted(gw_id(low[i], float(rec["m"][i][3, 0]), float(rec["m"][i][3, 2])) for i in np.flatnonzero(wet))
    walls = np.flatnonzero(gw & ~wet & np.array(["_wall_" in v for v in low]))
    wet_walls = np.flatnonzero(wet & np.array(["_wall_" in v for v in low]))
    beacons = [(float(rec["m"][i][3, 0]), float(rec["m"][i][3, 2])) for i in np.flatnonzero(gw & ~wet)
               if "xiyu_gw_beacon" in low[i]]
    new_b = []
    for j in wet_walls:
        wj = rec["m"][j][3, [0, 2]].astype(np.float64)
        for i in walls:
            # a dry wall piece whose end touches the removed piece: its end toward the gap is the bank
            m = rec["m"][i]
            ends = [np.array(e) for e in gw_samples(low[i], m)[::8]]
            k = int(np.argmin([np.hypot(*(e - wj)) for e in ends]))
            if np.hypot(*(ends[k] - wj)) > 2 * GW_HALF + 0.05:
                continue
            ex, ez = float(ends[k][0]), float(ends[k][1])
            if gw_on(mask, ex, ez):
                ex, ez = float(m[3, 0]), float(m[3, 2])
            if any(np.hypot(ex - bx, ez - bz) < GW_BEACON_NEAR for bx, bz in beacons + new_b):
                continue
            new_b.append((ex, ez))
    # a cut can leave a stub between two crossings. (1) a run of dry wall pieces (linked within GW_ORPHAN_LINK hex) with fewer
    # than GW_ORPHAN_MIN pieces is removed with its bank beacons; (2) then mapcheck D5 gw_orphans' own rule (all gw records but
    # passes, same link and minimum) must hold
    orphans = []
    if wet.any():
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components

        def comps(pts):
            hx = np.array([(x * GW_KX / 2, (GW_R0 - z * GW_KZ) / 2) for x, z in pts])
            pr = cKDTree(hx).query_pairs(GW_ORPHAN_LINK, output_type="ndarray")
            _, lab = connected_components(coo_matrix((np.ones(len(pr)), (pr[:, 0], pr[:, 1])), shape=(len(hx), len(hx))),
                                          directed=False)
            return np.bincount(lab)[lab]

        def drop(i):
            wet[i] = True
            orphans.append(gw_id(low[i], float(rec["m"][i][3, 0]), float(rec["m"][i][3, 2])))
        dw = [i for i in np.flatnonzero(gw & ~wet) if "_wall_" in low[i]]
        for i, n_ in zip(dw, comps([(float(rec["m"][i][3, 0]), float(rec["m"][i][3, 2])) for i in dw])):
            if n_ < GW_ORPHAN_MIN:
                drop(i)
        ctr = [rec["m"][i][3, [0, 2]].astype(np.float64) for i in np.flatnonzero(gw & ~wet) if "_wall_" in low[i]]
        new_b = [b for b in new_b if ctr and min(np.hypot(*(e - np.array(b))) for e in ctr) < GW_HALF + 0.05]
        cand = [i for i in np.flatnonzero(gw & ~wet) if "xiyu_gw_pass" not in low[i]]
        sz = comps([(float(rec["m"][i][3, 0]), float(rec["m"][i][3, 2])) for i in cand] + list(new_b))
        for j, i in enumerate(cand):
            if sz[j] < GW_ORPHAN_MIN:
                drop(i)
        new_b = [b for b, n_ in zip(new_b, sz[len(cand):]) if n_ >= GW_ORPHAN_MIN]
        removed = sorted(removed + orphans)
    bi = [k for k, (_, s, _) in enumerate(models) if "xiyu_gw_beacon" in s.lower()]
    if not wet.any() and not new_b:
        return blob, {"removed": [], "bank_beacons": [], "gw_records": int(gw.sum())}
    keep = np.flatnonzero(~wet)
    remap = -np.ones(len(rec), np.int64)
    remap[keep] = np.arange(len(keep))
    rec2 = rec[keep]
    models2 = [(f, s, remap[idx][remap[idx] >= 0].astype(np.uint32)) for f, s, idx in models]
    if new_b:
        assert bi, "gw set has no beacon model"
        tmpl = rec[models[bi[0]][2][0]]["t"]
        add = np.zeros(len(new_b), MK.RT)
        for n_, (x, z) in enumerate(new_b):
            yaw = 0.0
            mm = np.zeros((4, 4), np.float32)
            # beacon as the gw tool places it: level, scale 0.6, origin 0.03 below the ground
            mm[0, :3] = GW_SCALE * np.array([math.cos(yaw), 0.0, math.sin(yaw)])
            mm[1, :3] = GW_SCALE * np.array([0.0, 1.0, 0.0])
            mm[2, :3] = GW_SCALE * np.array([-math.sin(yaw), 0.0, math.cos(yaw)])
            mm[3] = x, gy(x, z) - 0.03, z, 1.0
            add[n_]["m"] = mm
            add[n_]["t"] = tmpl
        n0 = len(rec2)
        rec2 = np.concatenate([rec2, add])
        f, s, idx = models2[bi[0]]
        models2[bi[0]] = (f, s, np.concatenate([idx, np.arange(n0, n0 + len(add), dtype=np.uint32)]))
    out = RB.encode(head, rec2, models2)
    bank = sorted(gw_id("xiyu_gw_beacon", x, z) for x, z in new_b)
    return out, {"removed": removed, "orphan_stubs": sorted(orphans), "bank_beacons": bank,
                 "gw_records": int(gw.sum()) - int(wet.sum()) + len(new_b)}


# ---------------------------------------------------------------- apply / verify
def apply(base_pack, heights, out_pack, peaks_path=None, props=True, template=None):
    t0 = time.time()
    base_pack, out_pack = Path(base_pack).resolve(), Path(out_pack).resolve()
    assert base_pack != out_pack
    p, hq_raw, old, new = load_inputs(base_pack, heights)
    rep = {"base": str(base_pack), "base_sha256": CL.fsha(base_pack), "heights": str(Path(heights).resolve()),
           "heights_sha256": CL.fsha(heights), "cliff_lib_sha256": CL.fsha(Path(CL.__file__)),
           "step_sha256": CL.fsha(Path(__file__))}
    chg = old != new
    d = new.astype(np.int32) - old
    rep["height"] = {"changed_px": int(chg.sum()), "raised": int((d > 0).sum()), "lowered": int((d < 0).sum()),
                     "min": int(d.min()), "max": int(d.max())}
    del d
    log("base", rep["base_sha256"][:8], "heights", rep["heights_sha256"][:8], json.dumps(rep["height"]))
    rd = lambda n: p.read(p.get(n))  # noqa: E731
    repl = {CL.M_HQ: hq_raw[:128] + new.tobytes()}
    repl[CL.M_LQ], rep["lq_cells"] = CL.lq_patch(rd(CL.M_LQ), old, new)
    log("lq", rep["lq_cells"])
    work = out_pack.parent / (out_pack.name + ".work")
    work.mkdir(parents=True, exist_ok=True)
    repl[CL.M_CHMF], rep["chmf_samples"] = CL.chmf_patch(rd(CL.M_CHMF), old, new, work)
    work.rmdir()
    log("chmf", rep["chmf_samples"])
    from mt_lib import Packs, Campaign
    with Packs((base_pack, CL.EAST_PACK)) as pk:
        ca = Campaign(pk, "xiyu_attila_map")
        peaks = None
        if peaks_path:
            P = json.loads(Path(peaks_path).read_text())
            peaks = (np.asarray([q["tile_row"] for q in P["peaks"]]), np.asarray([q["tile_col"] for q in P["peaks"]]))
        repl[CL.M_TILES], rep["tiles"] = patch_tiles(rd(CL.M_TILES), old, new, base_pack, ca, peaks)
        gw_water = gw_water_mask(rd(CL.M_TILES), ca, new)
    log("tiles done")
    repl[CL.M_TREES], rep["trees"] = patch_trees(rd(CL.M_TREES), old, new)
    log("trees", rep["trees"])
    repl[PM], rep["props"] = patch_props(rd(PM), old, new, props, gw_water)
    log("props", rep["props"])
    repl[CL.M_NRM], rep["normal_blocks"] = patch_normals(rd(CL.M_NRM), old, new)
    log("normals", rep["normal_blocks"])
    CL.write_pack(template or base_pack, out_pack, repl)
    rep["out_sha256"] = CL.fsha(out_pack)
    rep["seconds"] = round(time.time() - t0)
    Path(str(out_pack) + ".receipt.json").write_text(json.dumps(rep, indent=1, default=float))
    print("DERIVE_STEP_DONE", rep["out_sha256"][:8], "tiles", json.dumps({k: v for k, v in rep["tiles"]["mountains"].items() if k != "rejected"}), "seconds", rep["seconds"])


def verify(base_pack, heights, cand_pack, out_json=None):
    """structural gates of this step (mapcheck/gates_beta run beside it)."""
    from pack import Pack
    from mt_lib import read_tiles, read_trees
    a, c = Pack(str(base_pack)), Pack(str(cand_pack))
    res, ok = {}, True

    def g(name, cond, msg):
        nonlocal ok
        ok &= bool(cond)
        res[name] = {"pass": bool(cond), "msg": msg}
        print(f"{name}_{'PASS' if cond else 'FAIL'} {msg}", flush=True)

    na, nc = [e["name"] for e in a.entries], [e["name"] for e in c.entries]
    allowed = {CL.M_HQ, CL.M_LQ, CL.M_CHMF, CL.M_NRM, CL.M_TILES, CL.M_TREES, PM}
    changed = [n for n in na if sha(a.read(a.get(n))) != sha(c.read(c.get(n)))]
    g("MEMBERS", na == nc and set(changed) <= allowed, f"{len(na)} members same order; changed {[n.rsplit(chr(92), 1)[-1] for n in changed]}")
    new = np.load(heights)
    hq = np.frombuffer(c.read(c.get(CL.M_HQ)), np.uint16, H_PX * W_PX, 128).reshape(H_PX, W_PX)
    g("HEIGHTS", np.array_equal(hq, new), "lf_height_map equals HEIGHTS")
    ta, tc = read_tiles(a.read(a.get(CL.M_TILES))), read_tiles(c.read(c.get(CL.M_TILES)))
    wa = ta.records[ta.rc[1] < WEST_TILE]
    wc = tc.records[tc.rc[1] < WEST_TILE]
    g("TILES_WEST", ta.names == tc.names and wa.tobytes() == wc.tobytes(), f"{len(wa)} records anchored west of tile col {WEST_TILE} byte-identical, string table identical")
    l1a, l1c = ta.records[ta.records["a"] == 1], tc.records[tc.records["a"] == 1]
    g("LAYER1", len(l1a) == len(l1c) and np.array_equal(l1a[["s", "pos", "f", "a", "b"]], l1c[["s", "pos", "f", "a", "b"]]),
      f"layer-1 records {len(l1a)} -> {len(l1c)}, placement and texture identical (hmin/hmax may follow the ground)")
    nm = lambda t: np.char.endswith(np.array([n.split("\\")[3] if n.count("\\") > 3 else "" for n in t.names])[t.records["s"]].astype(str), "_mountains") & (t.records["a"] == 7)  # noqa: E731
    ma, mc = nm(ta), nm(tc)
    oa, oc = ta.records[~ma], tc.records[~mc]
    g("TILES_NON_MOUNTAIN", len(oa) == len(oc) and np.array_equal(oa[["s", "pos", "f", "a", "b"]], oc[["s", "pos", "f", "a", "b"]]),
      f"non-mountain records {len(oa)} -> {len(oc)}: only hmin/hmax may change")
    g("MOUNTAIN_DECALS", True, f"mountain decals {int(ma.sum())} -> {int(mc.sum())}")
    hta, mda = read_trees(a.read(a.get(CL.M_TREES)))
    htc, mdc = read_trees(c.read(c.get(CL.M_TREES)))
    same = hta == htc and len(mda) == len(mdc) and all(n1 == n2 and np.array_equal(x1["x"], x2["x"]) and np.array_equal(x1["z"], x2["z"])
                                                     and x1["attrs"].tobytes() == x2["attrs"].tobytes() for (n1, x1), (n2, x2) in zip(mda, mdc))
    g("TREES", same, f"{sum(len(x) for _, x in mda)} trees; only y changed ({sum(int((x1['y'] != x2['y']).sum()) for (_, x1), (_, x2) in zip(mda, mdc))})")
    logic = [n for n in na if n.lower().endswith(("map_data.esf", "pathfinding.ppd", "hlp_data.esf", "startpos.esf"))]
    g("LOGIC", not (set(logic) & set(changed)), f"{len(logic)} logic members byte-identical")
    if out_json:
        Path(out_json).write_text(json.dumps(res, indent=1))
    print("DERIVE_VERIFY", "PASS" if ok else "FAIL")
    return ok


def chain(ref_pack, base_pack, out_pack, props=True):
    from pack import Pack
    a, b = Pack(str(ref_pack)), Pack(str(base_pack))
    na, nb = [e["name"] for e in a.entries], [e["name"] for e in b.entries]
    if na != nb:
        print("DERIVE_CHAIN_FAIL member lists of REF and BASE differ:", sorted(set(na) ^ set(nb))[:8], flush=True)
        sys.exit(2)
    derived = {CL.M_HQ, CL.M_LQ, CL.M_CHMF, CL.M_NRM, CL.M_TILES, CL.M_TREES, PM}
    diff = [n for n in na if sha(a.read(a.get(n))) != sha(b.read(b.get(n)))]
    short = lambda xs: [n.rsplit(chr(92), 1)[-1] for n in xs]  # noqa: E731
    print("DERIVE_CHAIN replaces (rebuilt from REF + BASE heights):", short([n for n in diff if n in derived]), flush=True)
    print("DERIVE_CHAIN keeps from BASE (differ from REF):", short([n for n in diff if n not in derived]), flush=True)
    hq_b = b.read(b.get(CL.M_HQ))
    if hq_b == a.read(a.get(CL.M_HQ)):
        import shutil
        shutil.copyfile(base_pack, str(out_pack) + ".tmp")
        Path(str(out_pack) + ".tmp").replace(out_pack)
        print("DERIVE_STEP_DONE skipped: BASE heights = REF heights (no heights slot), OUT = BASE", CL.fsha(out_pack)[:8], flush=True)
        return
    hq = np.frombuffer(hq_b, np.uint16, H_PX * W_PX, 128).reshape(H_PX, W_PX)
    tmp = Path(str(Path(out_pack).resolve()) + ".heights.npy")
    np.save(tmp, hq)
    del hq, hq_b, a, b
    log("chain: REF", CL.fsha(ref_pack)[:8], "BASE", CL.fsha(base_pack)[:8], "heights from BASE", CL.fsha(tmp)[:8])
    try:
        apply(ref_pack, tmp, out_pack, None, props, template=base_pack)
    finally:
        tmp.unlink()


def main():
    a = sys.argv[1:]
    if a and a[0] == "--chain":
        props = "--no-props" not in a
        a = [x for x in a if x != "--no-props"]
        chain(a[1], a[2], a[3], props)
        return
    if a and a[0] == "--verify":
        sys.exit(0 if verify(a[1], a[2], a[3], a[4] if len(a) > 4 else None) else 1)
    peaks = None
    props = True
    if "--peaks" in a:
        i = a.index("--peaks")
        peaks = a[i + 1]
        del a[i:i + 2]
    if "--no-props" in a:
        a.remove("--no-props")
        props = False
    if len(a) == 3:
        apply(a[0], a[1], a[2], peaks, props)
        return
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

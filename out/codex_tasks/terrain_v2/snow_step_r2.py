"""terrain_v2 snow step r2 (adds the wide-aridity lowland cut for desert oases): regenerate the east seasonal snow masks by latitude, altitude, slope and dryness, feathered.

usage: snow_step.py BASE.pack OUT.pack [--report R.json]

Why (control 12-03, MAP_STYLE_V2 rule 7; mapcheck D1 / D7b):
  - the 9 snow_mask_*.dds (L8, 4080x1761 tiles, no mips) are hard 0/255 in the east, with straight east-west edges
    (Dunhuang row 522) and snow on desert ground; vanilla's are feathered (0/65/128/196/255) and snow-free on desert.
  - vanilla's masks are seasonal lowland snow driven by latitude (rows >= ~420-540 by season); white mountain caps
    come from alpine_mountains decals (playbook art_terrain 13), not from the masks.
How:
  1. Calibrate, per mask, a logistic P(snow) = s(b0 + b1*lat + b2*h) on the vanilla west (tile col < 1880, land,
     not desert ground). Latitude: west fit on 23 vanilla cities (rms 0.25 deg); east = look_common.lonlat, blended
     over hex 1000-1300.
  2. East value = max(lowland term, high-range term):
       lowland = P(lat + warp noise, h) x dry_factor (no lowland snow where sand ground dominates within ~10 tiles:
                 Gobi floor, Tarim, plateau floor);
       high    = smoothstep around a season snowline height Hs (from the east alpine decal hmax quantiles), so ranges
                 keep snow in every season while basins do not;
     x slope factor (steep faces hold less), x 0 on D1 desert ground (sand_* or layer-6 climate b in {1,4,6}),
     feathered 8 tiles outward from it.
  3. Quantise to vanilla's levels 0/65/128/196/255 and clamp so neighbours differ by at most 2 levels: a step
     >= 190 (0->196, 65->255, 0->255) cannot occur. Domain-warped noise keeps edges off straight rows/columns.
  4. West tiles (col < 1880) stay byte-identical; masks that are identical in the base stay identical.
"""
import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

sys.path.insert(0, str(Path(__file__).parent))
from look_common import XMap, NR, NC, lonlat, write_pack, file_sha, log, smooth_noise
from mt_lib import Packs

WEST_TILE = 1880
LEVELS = np.array([0, 65, 128, 196, 255], np.uint8)
DESERT_B = (1, 4, 6)
WEST_LAT = (42.5638, -0.5303, 8.3713, -0.0067, 0.9045, -0.1538)  # cn=(col-400)/300, rn=(row-550)/150
SEED = 16281211


def west_lat(col, row):
    cn = (col - 400) / 300
    rn = (row - 550) / 150
    k = WEST_LAT
    return k[0] + k[1] * cn + k[2] * rn + k[3] * cn * cn + k[4] * cn * rn + k[5] * rn * rn


def read_masks(pack):
    out = {}
    with Packs([str(pack)]) as p:
        for pk in p._packs:
            for e in pk.entries:
                n = e["name"]
                m = re.search(r"xiyu_attila_map\\snow_mask_(\w+)\.dds$", n.lower())
                if m and n not in out:
                    raw = p.read(n.replace("\\", "/"))
                    h, w = struct.unpack_from("<II", raw, 12)
                    assert (h, w) == (NR, NC) and len(raw) == 128 + h * w, (n, h, w, len(raw))
                    out[n] = raw
    return out


def owner_rec(rec, kn, layer):
    """Record index owning each tile cell of a layer (bigger records first, smaller paint over), -1 = none."""
    o = np.full((NR, NC), -1, np.int32)
    sel = np.flatnonzero(rec["a"] == layer)
    r = (rec["pos"] >> 16).astype(int)
    c = (rec["pos"] & 65535).astype(int)
    k = kn[rec["s"]]
    for size in sorted(np.unique(k[sel]), reverse=True):
        for i in sel[k[sel] == size]:
            o[r[i]:r[i] + size, c[i]:c[i] + size] = i
    return o


def logistic_fit(X, y, iters=25, l2=1e-3):
    w = np.zeros(X.shape[1])
    for _ in range(iters):
        p = 1 / (1 + np.exp(-(X @ w)))
        g = X.T @ (p - y) + l2 * w
        H = (X * (p * (1 - p))[:, None]).T @ X + l2 * np.eye(len(w))
        w -= np.linalg.solve(H, g)
    return w


def smoothstep(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def clamp_steps(L, fixed):
    """Neighbouring levels differ by <= 2 (no step >= 190). Cells in `fixed` keep their level."""
    L = L.astype(np.int16)
    keep = L.copy()
    for _ in range(8):
        lo = ndi.minimum_filter(L, 3) + 2
        L2 = np.minimum(L, lo)
        hi = ndi.maximum_filter(L2, 3) - 2
        L2 = np.maximum(L2, hi)
        L2[fixed] = keep[fixed]
        if np.array_equal(L2, L):
            break
        L = L2
    return L


def run(base, out, report=None):
    log(f"read {base}")
    xm = XMap(base)
    masks = read_masks(base)
    log(f"{len(masks)} snow masks: {sorted(n.rsplit(chr(92), 1)[-1] for n in masks)}")
    hq = np.asarray(xm.hq)[:4 * NR, :4 * NC].astype(np.float32)
    ht = hq.reshape(NR, 4, NC, 4).mean((1, 3))
    w = xm.wet_px()
    w = np.pad(w, ((0, 4 * NR - w.shape[0]), (0, 0)), mode="edge")[:, :4 * NC]
    wet = w.reshape(NR, 4, NC, 4).mean((1, 3)) > 0.5
    del w
    gy, gx = np.gradient(ht)
    # height units -> world: 0.00014161 per unit; one tile = 1/(2*2.99487) world units (mapcheck D3 scale)
    slope = np.degrees(np.arctan(np.hypot(gx, gy) * 0.00014161 * 2 * 2.99487))
    del gx, gy
    rec = xm.t.records
    # desert ground exactly as mapcheck D1 sees it (fitted tile sizes, its draw order)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/mapcheck"))
    from mc_common import Context
    ctx = Context(str(base), east=None)
    g6 = ctx.ground(6, "f")
    b6 = ctx.ground(6, "b")
    desert = np.isin(g6, ctx.fam_ids(lambda f: f.startswith("sand"))) | np.isin(b6, DESERT_B)
    del g6, b6, ctx
    yy, xx = np.indices((NR, NC), dtype=np.float32)
    hexrow = 880 - yy / 2
    hexcol = xx / 2
    late = lonlat(hexcol, hexrow)[1]
    latw = west_lat(hexcol, hexrow)
    t = smoothstep(hexcol, 1000, 1300)
    lat = (latw * (1 - t) + late * t).astype(np.float32)
    del late, latw, t, yy, xx
    east = hexcol >= 940
    land = ~wet
    hn = ht / 10000.0

    # calibration sample on the vanilla west
    rng = np.random.default_rng(SEED)
    wsel = np.flatnonzero((~east & land & ~desert).ravel())
    samp = rng.choice(wsel, min(400000, len(wsel)), replace=False)
    X = np.column_stack([np.ones(len(samp)), lat.ravel()[samp], hn.ravel()[samp]])

    # east snowline heights from alpine decals (hmax quantiles)
    al = (rec["a"] == 7) & np.char.startswith(xm.famn[rec["s"]].astype(str), "alpine")
    ac = (rec["pos"] & 65535).astype(int)
    a_h = rec["hmax"][al & (ac >= WEST_TILE)].astype(float) * 65535
    if len(a_h) < 20:
        a_h = np.quantile(ht[east & land], [0.97, 0.99])
    log(f"east alpine decals {int((al & (ac >= WEST_TILE)).sum())}, hmax q10/q50/q90 "
        f"{np.round(np.quantile(a_h, [.1, .5, .9])).tolist()}")

    # dryness: share of desert ground within ~10 tiles
    dry = ndi.gaussian_filter(desert.astype(np.float32), 8)
    dry_factor = 1 - smoothstep(dry, 0.15, 0.45)
    # r2 (M3 build 4 W01 敦煌 winter: hard white patches on the oasis grass next to the town; vanilla's desert edge
    #     carries no snow): an oasis or corridor inside a desert matrix is arid lowland too. Desert share over a wide
    #     window (sigma 25 tiles ~ 12 hex) also switches the lowland term off; the high-range term (snow on the 祁连 /
    #     天山 / 昆仑 slopes) is untouched.
    dry_wide = ndi.gaussian_filter(desert.astype(np.float32), 25)
    dry_factor = dry_factor * (1 - smoothstep(dry_wide, 0.12, 0.30))
    dist_des = ndi.distance_transform_edt(~desert)
    # noisy distance: the snow edge must not run parallel to straight sand-record edges (mapcheck D7b straight runs)
    n01 = np.clip(0.5 + 0.35 * smooth_noise((NR, NC), 4, SEED + 3), 0, 1)
    des_factor = smoothstep(dist_des - (1.0 + 4.0 * n01), 0.0, 6.0)
    del dist_des
    # zero snow only on wide water (vanilla: ~6-13 % of northern water carries snow); thin straight channels keep it
    wide_wet = ndi.binary_opening(wet, structure=np.ones((7, 7), bool))
    dither = 0.06 * smooth_noise((NR, NC), 3, SEED + 4)
    # seam ramp: blend from the untouched west edge column over ~80 tiles, noisy so the blend front is not a line
    tx = np.arange(NC)[None, :].astype(np.float32)
    seam_t = smoothstep((tx - WEST_TILE) * (1.0 + 0.6 * smooth_noise((NR, NC), 6, SEED + 5)), 0.0, 20.0)
    slope_factor = 1 - 0.5 * smoothstep(slope, 35, 60)
    warp = (smooth_noise((NR, NC), 40, SEED) * 1.2 + smooth_noise((NR, NC), 10, SEED + 1) * 0.35
            + smooth_noise((NR, NC), 5, SEED + 6) * 0.45)
    hwarp = smooth_noise((NR, NC), 20, SEED + 2) * 1500

    groups = {}
    for n, raw in masks.items():
        groups.setdefault(hashlib.sha256(raw).hexdigest(), []).append(n)
    rep = dict(base=str(base), base_sha256=file_sha(base), groups={}, alpine_hmax_q=np.quantile(a_h, [.1, .5, .9]).tolist())
    new_members = {}
    shares = []
    for gi, (h, names) in enumerate(sorted(groups.items(), key=lambda kv: kv[1][0])):
        m = np.frombuffer(masks[names[0]], np.uint8, NR * NC, 128).reshape(NR, NC)
        shares.append(float((m[~east & land] > 0).mean()))
    order = np.argsort(np.argsort(shares))
    ng = len(shares)
    for gi, (h, names) in enumerate(sorted(groups.items(), key=lambda kv: kv[1][0])):
        raw = masks[names[0]]
        m = np.frombuffer(raw, np.uint8, NR * NC, 128).reshape(NR, NC)
        y = (m.ravel()[samp] > 0).astype(float)
        wfit = logistic_fit(X, y)
        z = wfit[0] + wfit[1] * (lat + warp) + wfit[2] * hn
        low = 1 / (1 + np.exp(-z))
        # season snowline: snowier masks reach lower (q90 of alpine hmax for the least snowy, q10 for the most)
        frac = order[gi] / max(ng - 1, 1)
        Hs = float(np.quantile(a_h, 0.9 - 0.8 * frac))
        high = smoothstep(ht + hwarp, Hs - 3000, Hs + 3000)
        v = np.maximum(low * dry_factor, high) * slope_factor * des_factor
        v = ndi.gaussian_filter(v, 1.5)
        v[wide_wet] = 0
        # map border: the last 16 columns repeat column NC-17 (no straight line along the edge)
        v[:, NC - 16:] = v[:, NC - 17:NC - 16]
        edge = m[:, WEST_TILE - 1:WEST_TILE].astype(np.float32) / 255.0
        v = edge * (1 - seam_t) + v * seam_t + dither * seam_t
        L = np.digitize(v, [0.15, 0.35, 0.55, 0.75]).astype(np.int16)
        L[desert] = 0
        Lw = np.searchsorted(LEVELS, m).astype(np.int16)
        Lw = np.minimum(Lw, 4)
        exact = LEVELS[Lw] == m
        full = np.where(east, L, Lw)
        full = clamp_steps(full, ~east)
        full[desert & east] = 0
        newm = np.where(east, LEVELS[full], m)
        assert np.array_equal(newm[:, :WEST_TILE], m[:, :WEST_TILE])
        outraw = raw[:128] + newm.astype(np.uint8).tobytes()
        for n in names:
            new_members[n] = outraw
        e_land = east & land
        sh_old = float((m[e_land] > 0).mean())
        sh_new = float((newm[e_land] > 0).mean())
        dx = np.abs(np.diff(newm.astype(np.int16), axis=1))[:, WEST_TILE:]
        dy = np.abs(np.diff(newm.astype(np.int16), axis=0))[:, WEST_TILE + 1:]
        hard = int((dx >= 190).sum() + (dy >= 190).sum())
        edges = int((dx > 0).sum() + (dy > 0).sum())
        on_desert = int(((newm > 0) & desert & east).sum())
        g = dict(members=[n.rsplit("\\", 1)[-1] for n in names], fit=np.round(wfit, 4).tolist(), snowline_h=round(Hs),
                 west_share=round(shares[gi], 3), east_share_before=round(sh_old, 3), east_share_after=round(sh_new, 3),
                 east_hard_edge_share=round(hard / max(edges, 1), 4), east_snow_on_desert_tiles=on_desert,
                 west_exact_levels=bool(exact[:, :WEST_TILE].all()),
                 levels_after={int(k): int(c) for k, c in zip(*np.unique(newm[:, WEST_TILE:], return_counts=True))})
        rep["groups"][h[:8]] = g
        log(f"{g['members']}: fit {g['fit']} snowline {g['snowline_h']} east share {g['east_share_before']} -> "
            f"{g['east_share_after']} hard {g['east_hard_edge_share']} desert {on_desert}")
    sha = write_pack(base, out, new_members)
    rep.update(out=str(out), out_sha256=sha)
    if report:
        Path(report).write_text(json.dumps(rep, indent=1))
    print(json.dumps(dict(out_sha256=sha)))
    print("SNOW_STEP_DONE")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--report", type=Path)
    a = ap.parse_args()
    run(a.base, a.out, a.report)


if __name__ == "__main__":
    main()

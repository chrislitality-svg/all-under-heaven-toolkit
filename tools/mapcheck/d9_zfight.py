"""D9 水面与贴花/地面穿插（z-fighting、拉伸黑块）。

(a) 贴花穿水：layer-7 贴花足迹（fitted 尺寸的方块）里有画出的水（D8 同一套引擎水面：地形 < max(sea x4, 3522)），
    且记录的 [hmin, hmax] 在水面上下各超出 strad_min（默认 1000 u）——贴花几何从水面下一直拉到水面上，
    游戏里就是河面上的黑色条纹、拉长的黑块。贴花分三类分别对照原版：
      flat  = 应该平铺在地上的（roads、roads_climate、swamp_*、农田等）；
      steep = 山崖类（*cliff*、*mountain*、*rock*）；
      water = 水面类（river、river_start、river_mouth、river_crossing、lakes、sea_coast）。
    每格取 9x9 格窗口内同类穿水贴花数；超过原版西部该类最大值的窗口为热点，连通的热点窗口算一处。
(b) 共面：半分辨率像素地形与水面相差 < coplanar_eps（64 u）且不在图边 8 格内；按 8x8 格块算占比，
    超过原版西部最大块占比的块数。
value = 东部 (a) 热点处数 + (b) 超标块数；原版西部按同一标尺为 0。
"""
from __future__ import annotations

import re

import numpy as np
import scipy.ndimage as ndi

from mc_common import EAST_COL, SEA_LEVEL, H, TH, TW, W, clusters, tile_to_hex

WATER_FAMS = ("river", "river_start", "river_mouth", "river_crossing", "lakes", "sea_coast")
STEEP = re.compile(r"cliff|mountain|rock")
CLASSES = ("flat", "steep", "water")


def tile_water(ctx):
    """tile 分辨率 (TH,TW)：画水像素占比、画水像素处的水面高度最大值。"""
    w2 = ctx.wet2
    plane = np.maximum(np.asarray(ctx.surface).astype("f4") * 4, SEA_LEVEL)
    n = (w2.shape[0] // 2) * 2
    wt = np.zeros((TH, TW), "f4")
    wl = np.zeros((TH, TW), "f4")
    wt[:n // 2] = w2[:n].reshape(n // 2, 2, TW, 2).mean((1, 3))
    wl[:n // 2] = np.where(w2[:n], plane[:n], 0).reshape(n // 2, 2, TW, 2).max((1, 3))
    return wt, wl


def decal_water(ctx, idx, wt, wl):
    k = ctx.t_k[idx]
    rr = np.clip(ctx.t_r[idx], 0, TH - 1)
    cc = np.clip(ctx.t_c[idx], 0, TW - 1)
    wf = np.zeros(len(idx), "f4")
    wm = np.zeros(len(idx), "f4")
    for kk in np.unique(k):
        sel = np.flatnonzero(k == kk)
        if kk > 1:
            org = -(kk // 2)
            m = ndi.uniform_filter(wt, size=kk, origin=org, mode="nearest")
            x = ndi.maximum_filter(wl, size=kk, origin=org, mode="nearest")
        else:
            m, x = wt, wl
        wf[sel] = m[rr[sel], cc[sel]]
        wm[sel] = x[rr[sel], cc[sel]]
    return wf, wm


def run(ctx, cal):
    p = cal["D9"]
    ctx.tiles
    wt, wl = tile_water(ctx)
    idx = np.flatnonzero(ctx.t_layer == 7)
    wf, wm = decal_water(ctx, idx, wt, wl)
    del wt, wl
    lo = ctx.t_hmin[idx].astype("f8") * 65535
    hi = ctx.t_hmax[idx].astype("f8") * 65535
    strad = np.minimum(wm - lo, hi - wm)
    k = ctx.t_k[idx]
    hc, hr = tile_to_hex(ctx.t_r[idx] + k // 2, ctx.t_c[idx] + k // 2)
    hc, hr = np.clip(hc, 0, W - 1), np.clip(hr, 0, H - 1)
    fam = ctx.families[ctx.t_f[idx]]
    cls = np.array(["water" if f in WATER_FAMS else ("steep" if STEEP.search(f) else "flat") for f in fam])
    hit = (wf > 0) & (strad > p["strad_min"])

    res = {s: dict(straddling={c: 0 for c in CLASSES}, hotspots=0, coplanar_blocks=0) for s in ("west", "east")}
    hot = np.zeros((H, W), bool)
    win_by_cls = {}
    for c in CLASSES:
        sel = hit & (cls == c)
        g = np.zeros((H, W), "f4")
        np.add.at(g, (hr[sel], hc[sel]), 1)
        win = np.rint(ndi.uniform_filter(g, p["window"], mode="constant") * p["window"] ** 2)
        win_by_cls[c] = win
        res["west"]["straddling"][c] = int((sel & (hc < EAST_COL)).sum())
        res["east"]["straddling"][c] = int((sel & (hc >= EAST_COL)).sum())
        res["west"].setdefault("window_max", {})[c] = int(win[:, :EAST_COL].max())
        res["east"].setdefault("window_max", {})[c] = int(win[:, EAST_COL:].max())
        hot |= win > p["window_max"][c]
    rows = []
    _, hcl = clusters(hot, 1, np.ones((3, 3)))
    half = p["window"] // 2
    for d in hcl:
        sl = d["sl"]
        r0, r1 = max(0, sl[0].start - half), min(H, sl[0].stop + half)
        c0, c1 = max(0, sl[1].start - half), min(W, sl[1].stop + half)
        m = hit & (hr >= r0) & (hr < r1) & (hc >= c0) & (hc < c1)
        cy, cx = int(round(d["cy"])), int(round(d["cx"]))
        side = "east" if cx >= EAST_COL else "west"
        res[side]["hotspots"] += 1
        fams = {}
        for f in fam[m]:
            fams[str(f)] = fams.get(str(f), 0) + 1
        j = np.flatnonzero(m)
        worst = j[np.argmax(strad[j])] if len(j) else None
        rows.append(dict(kind="decal_through_water", side=side, hex_col=cx, hex_row=cy,
                         bbox=f"{c0}-{c1 - 1}x{r0}-{r1 - 1}", decals=int(m.sum()),
                         families=";".join(f"{a}:{b}" for a, b in sorted(fams.items(), key=lambda t: -t[1])),
                         max_straddle=int(strad[worst]) if worst is not None else 0,
                         worst_decal=str(ctx.tile_names[ctx.t_s[idx[worst]]]) if worst is not None else "",
                         worst_at=f"{hc[worst]},{hr[worst]}" if worst is not None else "",
                         water_frac=round(float(wf[worst]), 2) if worst is not None else 0, coplanar_share=""))

    # (b) 共面
    h2 = ctx.height2
    plane = np.maximum(np.asarray(ctx.surface).astype("f4") * 4, SEA_LEVEL)
    co = np.abs(h2 - plane) < p["coplanar_eps"]
    del plane
    bd = 4 * p["border"]
    co[:bd] = False
    co[-bd:] = False
    co[:, :bd] = False
    co[:, -bd:] = False
    B = 4 * p["block"]
    n = (co.shape[0] // B) * B
    blk = co[:n].reshape(n // B, B, -1, B).mean((1, 3))
    ecol = (4 * EAST_COL) // B
    res["west"]["coplanar_block_max"] = round(float(blk[:, :ecol].max()), 4)
    res["east"]["coplanar_block_max"] = round(float(blk[:, ecol:].max()), 4)
    for by, bx in zip(*np.nonzero(blk > p["coplanar_max"])):
        cx = bx * p["block"] + p["block"] // 2
        cy = H - (by * B + B // 2) // 4
        side = "east" if bx >= ecol else "west"
        res[side]["coplanar_blocks"] += 1
        rows.append(dict(kind="coplanar_ground", side=side, hex_col=int(cx), hex_row=int(cy),
                         bbox=f"{bx * p['block']}-{(bx + 1) * p['block'] - 1}x{cy - p['block'] // 2}-{cy + p['block'] // 2 - 1}",
                         decals=0, families="", max_straddle=0, worst_decal="", worst_at="", water_frac=0,
                         coplanar_share=round(float(blk[by, bx]), 3)))
    rows.sort(key=lambda d: (d["side"] != "east", d["kind"] != "decal_through_water", -d["decals"], -float(d["coplanar_share"] or 0)))
    for s in res:
        res[s]["count"] = res[s]["hotspots"] + res[s]["coplanar_blocks"]
        res[s]["worst"] = [(d["hex_col"], d["hex_row"], d["kind"], d["decals"] or d["coplanar_share"]) for d in rows if d["side"] == s][:8]
    value = res["east"]["count"]
    west_value = res["west"]["count"]
    thr = p["max_count"]
    return dict(value=value, threshold=thr, west_value=west_value, passed=value <= thr, west_passed=west_value <= thr,
                detail=res, rows=rows, unit="贴花穿水热点 + 共面块",
                summary=f"a={res['east']['hotspots']}处 b={res['east']['coplanar_blocks']}块")

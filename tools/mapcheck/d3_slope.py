"""D3 陡坡：高精度高度图上坡度超过原版上限、却不在山体或河岸/海岸崖带里的像素。

坡度：高度像素中心差分，tan = |grad| * Z_SCALE / PX_WORLD（高度 -> 世界单位 0.00014161，1 px = 1/(4*2.99487) 世界单位）。
排除：
- 山体：ppd 不可通行（2/5）且 8 连通面积 >= body_min_hex 的格，再外扩 body_dilate_hex 格；
- 水边崖带：离水像素（高度 < 水面x4 或 < 3522）water_band_px 像素以内；离河流贴片足迹 water_band_px 以内。
剩下的超阈值像素按六角格累计，8 连通成团；团的像素数 >= min_cluster_px 记一处。
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

from mc_common import (EAST_COL, PX_WORLD, RIVER_FAMILIES, W, H, Z_SCALE, clusters, hex_kernel, px_to_hex)

STRIP = 256


def exclusion_hex(ctx, p):
    imp = ctx.impassable
    lab, _ = ndi.label(imp, structure=np.ones((3, 3), bool))
    sz = np.bincount(lab.ravel())
    sz[0] = 0
    body = sz[lab] >= p["body_min_hex"]
    if p["body_dilate_hex"]:
        body = ndi.binary_dilation(body, hex_kernel(p["body_dilate_hex"]))
    return body


def river_tiles(ctx):
    ctx.tiles
    sel = (ctx.t_layer == 7) & np.isin(ctx.t_f, ctx.fam_ids(lambda f: f in RIVER_FAMILIES))
    return ctx.cover(sel)


def slope_strips(ctx, band):
    """逐条产出 (y0, y1, angle_deg float32, near_water bool)；band = 水边带宽 px。"""
    Hh = ctx.height
    ny, nx = Hh.shape
    k = Z_SCALE / PX_WORLD
    river = river_tiles(ctx) if band else None
    for y0 in range(0, ny, STRIP):
        y1 = min(ny, y0 + STRIP)
        a0, a1 = max(0, y0 - band - 1), min(ny, y1 + band + 1)
        h = np.asarray(Hh[a0:a1]).astype("f4")
        gy = np.zeros_like(h)
        gx = np.zeros_like(h)
        gy[1:-1] = (h[2:] - h[:-2]) * 0.5
        gx[:, 1:-1] = (h[:, 2:] - h[:, :-2]) * 0.5
        s = slice(y0 - a0, y1 - a0)
        ang = np.degrees(np.arctan(np.hypot(gx[s], gy[s]) * k)).astype("f4")
        del gx, gy, h
        wet = ctx.wet_px(a0, a1)
        if band:
            src = wet.copy()
            ty0, ty1 = a0 // 4, (a1 + 3) // 4
            rv = river[ty0:ty1].repeat(4, 0).repeat(4, 1)[a0 - 4 * ty0:a0 - 4 * ty0 + (a1 - a0), :nx]
            src |= rv
            near = ndi.maximum_filter(src, size=2 * band + 1)[s]
        else:
            near = wet[s]
        yield y0, y1, ang, near, wet[s]


def run(ctx, cal):
    p = cal["D3"]
    thr = p["max_deg"]
    body = exclusion_hex(ctx, p)
    nx = ctx.height.shape[1]
    hcol = np.arange(nx) // 8
    count = np.zeros((H, W), np.int32)
    maxang = np.zeros((H, W), np.float32)
    steep_all = {"west": 0, "east": 0}
    for y0, y1, ang, near, wet in slope_strips(ctx, p["water_band_px"]):
        steep = (ang > thr) & ~wet
        if not steep.any():
            continue
        yy, xx = np.nonzero(steep)
        hc, hr = px_to_hex(yy + y0, xx)
        e = hc >= EAST_COL
        steep_all["east"] += int(e.sum())
        steep_all["west"] += int((~e).sum())
        keep = ~near[yy, xx] & ~body[hr, hc]
        hc, hr, a = hc[keep], hr[keep], ang[yy[keep], xx[keep]]
        np.add.at(count, (hr, hc), 1)
        np.maximum.at(maxang, (hr, hc), a)
    _, cl = clusters(count > 0, 1, np.ones((3, 3), bool))
    lab, _ = ndi.label(count > 0, structure=np.ones((3, 3), bool))
    px_per = np.bincount(lab.ravel(), weights=count.ravel())
    res = {}
    rows = []
    mcp = p["min_cluster_px"]
    for side in ("west", "east"):
        n_px, n_cl, biggest = 0, 0, 0
        side_rows = []
        for d in cl:
            c = int(round(d["cx"]))
            if (c >= EAST_COL) != (side == "east"):
                continue
            npx = int(px_per[d["id"]])
            n_px += npx
            biggest = max(biggest, npx)
            if npx >= mcp:
                n_cl += 1
                if True:
                    sl = d["sl"]
                    m = lab[sl] == d["id"]
                    side_rows.append(dict(kind="steep_outside_mountain", hex_col=c, hex_row=int(round(d["cy"])),
                                     px=npx, hexes=int(m.sum()), max_deg=round(float(maxang[sl][m].max()), 1),
                                     bbox=f"{sl[1].start}-{sl[1].stop - 1},{sl[0].start}-{sl[0].stop - 1}"))
        side_rows.sort(key=lambda r: -r["px"])
        res[side] = dict(steep_px_all_land=steep_all[side], steep_px_outside=n_px,
                         clusters_ge_min=n_cl, largest_cluster_px=biggest)
        if side == "east":
            rows = side_rows
        else:
            res[side]["top"] = side_rows[:10]
    value = res["east"]["clusters_ge_min"]
    west_value = res["west"]["clusters_ge_min"]
    lim = p["max_clusters"]
    return dict(value=value, threshold=lim, west_value=west_value, passed=value <= lim,
                west_passed=west_value <= lim, detail=res, rows=rows,
                unit=f"坡度>{thr}° 的像素团（山体/水边外，>= {mcp} px）")

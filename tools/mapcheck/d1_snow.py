"""D1 雪落在不该有雪的气候上（沙漠、亚热带）。

雪的两个来源（见 docs/playbook/art_terrain.md §13）：
1. 季节雪罩 snow_mask_*.dds（tile 分辨率，任一季节 >0 即算有雪）；
2. 带雪贴图层的山体贴片 alpine_mountains（tile_database：alpine 有 snow 层）。

"不该有雪"的地面（任一成立）：
- 第 6 层地面贴图族为 sand_*（原版西部 56 万 tile，雪 0）；
- 第 6 层 climate 字节 b ∈ {1,4,6}（原版撒哈拉、阿拉伯、北非沿海的贴图气候，雪 1 tile）；
（map_data 气候 = 2 不用：原版阿特拉斯高原可通行格上有 1508 tile 雪。）
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

from mc_common import EAST_COL, TH, TW, clusters, tile_to_hex

DESERT_B = (1, 4, 6)
BLOCK = 16
SNOW_DECAL_FAMILIES = ("alpine_mountains",)


def run(ctx, cal):
    p = cal["D1"]
    snow = ctx.snow_any
    g6 = ctx.ground(6, "f")
    b6 = ctx.ground(6, "b")
    sand_ids = ctx.fam_ids(lambda f: f.startswith("sand"))
    ty, tx = np.mgrid[0:TH, 0:TW]
    hc, hr = tile_to_hex(ty, tx)
    del ty, tx
    land = ~ctx.water_hex[hr, hc]
    clim = ctx.climate[hr, hc]
    sand = np.isin(g6, sand_ids)
    desert_b = np.isin(b6, DESERT_B)
    del g6, b6
    forbidden = (sand | desert_b) & land
    flag = snow & forbidden
    east = hc >= EAST_COL
    del hr
    st = np.ones((3, 3), bool)
    min_tiles = p["min_cluster_tiles"]
    res = {}
    rows = []
    for side, sel in (("west", ~east), ("east", east)):
        f = flag & sel
        _, cl = clusters(f, min_tiles, st)
        res[side] = dict(
            snow_tiles_forbidden=int(f.sum()),
            by_reason=dict(sand=int((f & sand).sum()), desert_climate_b=int((f & desert_b).sum()),
                           ),
            snow_tiles_by_mapdata_climate={int(k): int(v) for k, v in zip(*np.unique(clim[f], return_counts=True))},
            clusters=len(cl))
        if side == "east":
            lab, _ = clusters(f, 1, st)
            keep = np.zeros(lab.max() + 1, bool)
            keep[[d["id"] for d in cl]] = True
            ff = f & keep[lab]
            # 大雪团跨几百格，质心不好定位：按 16x16 格分块列出，块中心为坐标
            fc, fr = hc[ff], tile_to_hex(*np.nonzero(ff))[1]
            bc, br = fc // BLOCK, fr // BLOCK
            key, cnt = np.unique(bc * 1000 + br, return_counts=True)
            for kk, n in sorted(zip(key, cnt), key=lambda t: -t[1]):
                rows.append(dict(kind="snow_mask", hex_col=int(kk // 1000 * BLOCK + BLOCK // 2),
                                 hex_row=int(kk % 1000 * BLOCK + BLOCK // 2), tiles=int(n),
                                 block=f"{kk // 1000 * BLOCK}-{kk // 1000 * BLOCK + BLOCK - 1},"
                                       f"{kk % 1000 * BLOCK}-{kk % 1000 * BLOCK + BLOCK - 1}"))
    # 带雪山体贴片压在沙漠地面上
    ctx.tiles
    dec = (ctx.t_layer == 7) & np.isin(ctx.t_f, ctx.fam_ids(lambda f: f in SNOW_DECAL_FAMILIES))
    dec_rows = {"west": 0, "east": 0}
    for i in np.flatnonzero(dec):
        r0, c0, k = int(ctx.t_r[i]), int(ctx.t_c[i]), int(ctx.t_k[i])
        sub = forbidden[max(0, r0):r0 + k, max(0, c0):c0 + k]
        if sub.size and sub.mean() >= p["decal_forbidden_share"]:
            c, r = tile_to_hex(r0 + k // 2, c0 + k // 2)
            side = "east" if c >= EAST_COL else "west"
            dec_rows[side] += 1
            if side == "east":
                rows.append(dict(kind="alpine_decal", hex_col=int(c), hex_row=int(r), tiles=k * k,
                                 share=round(float(sub.mean()), 2)))
    for side in dec_rows:
        res[side]["snow_decals_on_desert"] = dec_rows[side]
    value = res["east"]["clusters"] + res["east"]["snow_decals_on_desert"]
    west_value = res["west"]["clusters"] + res["west"]["snow_decals_on_desert"]
    thr = p["max_count"]
    return dict(value=value, threshold=thr, west_value=west_value,
                passed=value <= thr, west_passed=west_value <= thr,
                detail=res, rows=rows,
                unit=f"雪团(>= {min_tiles} tile) + 沙漠上的带雪山体贴片")

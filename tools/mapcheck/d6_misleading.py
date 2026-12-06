"""D6 看着不对：(a) 不可通行却像低平地，(b) 可通行却像高山。按连通片计（规则 2），不按单格计。

逻辑取自被测包自己的 pathfinding.ppd（类型 2 = 不可通行；0/3/4/7 可走；1/8 水；5 = 桥头崖，不计）。
每格高度 = 该格 8x8 px 平均；当地平地基准 = 13x13 格窗口内可走格高度的第 20 百分位（gate_misleading.local_floor 同法）。
起伏 = 格高度 - 平地基准。
(a) 不可通行片：类型 2 的 8 连通片，去掉 map_data 地面为森林、丛林、沼泽、湿地、河流占多数的片（这些本来就是平的障碍），
    面积 >= min_patch 格；片内起伏中位数 < blocked_low_relief 记一处。
(b) 高耸可走片：可走且起伏 > walk_seed_relief 的格连成 8 连通片，面积 >= min_patch 格；片内起伏中位数 > walk_high_relief 记一处。
两个阈值都取西部原版片的极值（西部 0 处）。
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

from mc_common import EAST_COL, H, SEA_LEVEL, W

NON_MOUNTAIN_GROUND = (0, 5, 7, 10, 11)


def hex_mean_height(ctx):
    Hh = ctx.height
    out = np.zeros((H, W), "f4")
    # 格 (c,r) 的像素行 (H-r)*8-4 .. (H-r)*8+4，列 8c .. 8c+8
    for r0 in range(0, H, 64):
        rows = np.arange(r0, min(H, r0 + 64))
        y0 = max(0, (H - rows[-1]) * 8 - 4)
        y1 = min(Hh.shape[0], (H - rows[0]) * 8 + 4)
        a = np.asarray(Hh[y0:y1]).astype("f4")
        for r in rows:
            ya, yb = (H - r) * 8 - 4 - y0, (H - r) * 8 + 4 - y0
            seg = a[max(0, ya):max(0, yb)]
            if seg.size:
                out[r] = seg.reshape(seg.shape[0], W, 8).mean((0, 2))
    return out


def local_floor(height, walk, size):
    floor = np.full(height.shape, np.nan, dtype="f4")
    edge = size // 2
    ys, xs = np.indices(height.shape, sparse=True)
    lo_y, hi_y = np.maximum(ys - edge, 0), np.minimum(ys + edge + 1, height.shape[0])
    lo_x, hi_x = np.maximum(xs - edge, 0), np.minimum(xs + edge + 1, height.shape[1])

    def counts(mask):
        s = np.pad(mask, ((1, 0), (1, 0))).cumsum(0, dtype="i4").cumsum(1, dtype="i4")
        return s[hi_y, hi_x] - s[lo_y, hi_x] - s[hi_y, lo_x] + s[lo_y, lo_x]

    total = counts(walk)
    pending = total > 0
    for band in np.unique((height[walk] // 256).astype("i4")):
        upper = 256 * (band + 1)
        hits = pending & (5 * counts(walk & (height < upper)) >= total)
        floor[hits] = upper - 128
        pending[hits] = False
        if not pending.any():
            break
    return floor


def patches(mask, relief, min_patch, side_of):
    lab, n = ndi.label(mask, np.ones((3, 3), bool))
    out = []
    if not n:
        return lab, out
    idx = np.arange(1, n + 1)
    size = ndi.sum(mask, lab, idx)
    med = ndi.median(relief, lab, idx)
    com = ndi.center_of_mass(mask, lab, idx)
    for i, s, m, (cy, cx) in zip(idx, size, med, com):
        if s >= min_patch:
            out.append(dict(id=int(i), size=int(s), median=float(m), hex_col=int(round(cx)), hex_row=int(round(cy)),
                            side=side_of(int(round(cx)))))
    return lab, out


def run(ctx, cal):
    p = cal["D6"]
    h = hex_mean_height(ctx)
    t = ctx.ppd
    land = ~np.isin(t, (1, 8)) & (h > SEA_LEVEL)
    walk = land & np.isin(t, (0, 3, 4, 7))
    floor = local_floor(h, walk, p["floor_window"])
    for size in (37, 101):
        gap = np.isnan(floor)
        if gap.any():
            floor[gap] = local_floor(h, walk, size)[gap]
    floor[np.isnan(floor)] = -1e6
    relief = np.nan_to_num(h - floor, nan=0.0)
    side_of = lambda c: "east" if c >= EAST_COL else "west"
    ground = ctx.grid[:, :, 2]
    flat_obstacle = np.isin(ground, NON_MOUNTAIN_GROUND)
    blocked = land & (t == 2)
    lab_b, pb = patches(blocked, relief, p["min_patch"], side_of)
    share_flat = ndi.mean(flat_obstacle, lab_b, [d["id"] for d in pb]) if pb else []
    pb = [d for d, s in zip(pb, share_flat) if s < 0.5]
    seed = walk & (relief > p["walk_seed_relief"])
    _, pw = patches(seed, relief, p["min_patch"], side_of)
    res = {}
    rows = []
    for side in ("west", "east"):
        b = [d for d in pb if d["side"] == side]
        w = [d for d in pw if d["side"] == side]
        lowb = [d for d in b if d["median"] < p["blocked_low_relief"]]
        highw = [d for d in w if d["median"] > p["walk_high_relief"]]
        res[side] = dict(blocked_patches=len(b), walk_high_seed_patches=len(w),
                         blocked_min_median=round(min((d["median"] for d in b), default=np.nan), 1),
                         walk_max_median=round(max((d["median"] for d in w), default=np.nan), 1),
                         blocked_low=len(lowb), walk_high=len(highw),
                         blocked_lowest=[(d["hex_col"], d["hex_row"], d["size"], round(d["median"])) for d in sorted(b, key=lambda d: d["median"])[:8]],
                         walk_highest=[(d["hex_col"], d["hex_row"], d["size"], round(d["median"])) for d in sorted(w, key=lambda d: -d["median"])[:8]],
                         blocked_median_pct=np.percentile([d["median"] for d in b], [1, 5, 10, 50]).round(0).tolist() if b else None,
                         walk_median_pct=np.percentile([d["median"] for d in w], [50, 90, 95, 99]).round(0).tolist() if w else None)
        if side == "east":
            for kind, ds in (("blocked_looks_low", lowb), ("walkable_looks_high", highw)):
                for d in sorted(ds, key=lambda d: -d["size"]):
                    rows.append(dict(kind=kind, hex_col=d["hex_col"], hex_row=d["hex_row"], hexes=d["size"],
                                     median_relief=round(d["median"], 1)))
    value = res["east"]["blocked_low"] + res["east"]["walk_high"]
    west_value = res["west"]["blocked_low"] + res["west"]["walk_high"]
    thr = p["max_count"]
    return dict(value=value, threshold=thr, west_value=west_value, passed=value <= thr, west_passed=west_value <= thr,
                detail=res, rows=rows, unit="像平地的不可通行片 + 像高山的可走片")

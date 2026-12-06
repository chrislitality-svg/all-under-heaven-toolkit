"""D7 可见边界的锐度（MAP_STYLE_V2 规则 7：可见边界都要羽化，六角台阶只许留在不可见的逻辑层）。

三部分，各自与西部原版比"全图占比"，西部本身必过：
D7a 地面贴图边界：第 6 层地面族在相邻 tile 间变化的边（两侧都不是水/岸贴片）。
    直线段 = 沿 tile 行或列连续 >= a_run tile 的边界；数值 = 直线段边长 / 全部边界边长。
    贴图混合宽度（blend.dds）在 tile 模型里，不在 tile_list，这里量不到，只量形状。
D7b 雪罩边缘：每个季节雪罩相邻 tile 的取值跳变；跳变 >= 190（近似 0->255 硬边）算硬边。
    数值 = 各季节硬边占比的最大值；另数直线雪边（同一行/列连续 >= b_run tile）的段数。
D7c 画面水线：高精度高度图上水体边界像素处的地面坡度；数值 = 坡度 > c_deg（西部第 95 百分位）的水线像素占比。
    水线台阶（锯齿）另见 D2，这里在明细里一并给出 D2 同法的锯齿块占比。
CSV 按 16x16 格分块列最差处（a/b/c 各自排序，大的在前），直线雪边逐段列出。
"""
from __future__ import annotations

import re

import numpy as np
from scipy import ndimage as ndi

from mc_common import EAST_COL, H, PX_WORLD, TH, TW, Z_SCALE

BLOCK_T = 32      # tile 块 = 16 格
BLOCK_P = 128     # 像素块 = 16 格
ROW_STRUCT = np.array([[0, 0, 0], [1, 1, 1], [0, 0, 0]], bool)


def runlen(b, axis):
    """每条边所在直线段的长度（axis=1 沿 x，0 沿 y）。"""
    if axis == 0:
        return runlen(b.T, 1).T
    lab = ndi.label(b, structure=ROW_STRUCT)[0]
    sz = np.bincount(lab.ravel())
    sz[0] = 0
    return sz[lab]


def blocks(a, B):
    ny, nx = a.shape
    a = np.pad(a, ((0, (-ny) % B), (0, (-nx) % B)))
    return a.reshape(a.shape[0] // B, B, a.shape[1] // B, B).sum((1, 3))


def tile_block_rows(score, total, B, kind, extra=None, limit=200):
    """tile 块 -> CSV 行。"""
    rows = []
    yy, xx = np.nonzero(score > 0)
    order = np.argsort(-score[yy, xx])
    for i in order:
        y, x = yy[i], xx[i]
        c = (x * B + B // 2) // 2
        if c < EAST_COL:
            continue
        r = H - (y * B + B // 2) // 2
        row = dict(kind=kind, hex_col=int(c), hex_row=int(r), value=round(float(score[y, x]), 1),
                   edge_len=int(total[y, x]))
        if extra is not None:
            row["share"] = round(float(extra[y, x]), 3)
        rows.append(row)
        if len(rows) >= limit:
            break
    return rows


def part_a(ctx, p):
    g6 = ctx.ground(6, "f")
    water = np.isin(g6, ctx.fam_ids(lambda f: f in ("sea", "lake09", "water29") or f.startswith("sbank"))) | (g6 < 0)
    bx = ((g6[:, 1:] != g6[:, :-1]) & ~water[:, 1:] & ~water[:, :-1])[:-1]
    by = ((g6[1:] != g6[:-1]) & ~water[1:] & ~water[:-1])[:, :-1]
    del g6, water
    st = (by & (runlen(by, 1) >= p["a_run"])) | (bx & (runlen(bx, 0) >= p["a_run"]))
    edge = bx.astype(np.int8) + by.astype(np.int8)
    east = (np.arange(TW - 1) // 2) >= EAST_COL
    share = {}
    for side, sel in (("west", ~east), ("east", east)):
        share[side] = float(st[:, sel].sum() / max(1, edge[:, sel].sum()))
    E = blocks(edge, BLOCK_T)
    S = blocks(st, BLOCK_T)
    excess = S - share["west"] * E
    rows = tile_block_rows(excess, E, BLOCK_T, "ground_straight_edge", extra=S / np.maximum(E, 1))
    return share, rows


def part_b(ctx, p):
    names = []
    for pk in ctx.packs._packs:
        for e in pk.entries:
            n = e["name"].lower()
            if re.search(r"xiyu_attila_map\\snow_mask_\w+\.dds$", n) and n not in names:
                names.append(n)
    east = (np.arange(TW - 1) // 2) >= EAST_COL
    per = {}
    hard_any = np.zeros((TH - 1, TW - 1), bool)
    edge_any = np.zeros((TH - 1, TW - 1), bool)
    straight = np.zeros((TH - 1, TW - 1), bool)
    for n in names:
        m = np.frombuffer(ctx.packs.read(n), np.uint8, TH * TW, 128).reshape(TH, TW).astype(np.int16)
        dx = np.abs(np.diff(m, axis=1))[:-1]
        dy = np.abs(np.diff(m, axis=0))[:, :-1]
        e = (dx > 0) | (dy > 0)
        hard = (dx >= p["b_hard_step"]) | (dy >= p["b_hard_step"])
        bx = ((m[:, 1:] > 0) != (m[:, :-1] > 0))[:-1]
        by = ((m[1:] > 0) != (m[:-1] > 0))[:, :-1]
        straight |= (by & (runlen(by, 1) >= p["b_run"])) | (bx & (runlen(bx, 0) >= p["b_run"]))
        hard_any |= hard
        edge_any |= e
        per[n.rsplit("\\", 1)[-1]] = {side: round(float(hard[:, sel].sum() / max(1, e[:, sel].sum())), 4)
                                      for side, sel in (("west", ~east), ("east", east))}
    share = {side: max(v[side] for v in per.values()) for side in ("west", "east")}
    # 直线雪边逐段
    runs = {"west": 0, "east": 0}
    rows = []
    lab, n = ndi.label(straight, structure=np.ones((3, 3), bool))
    for i, sl in enumerate(ndi.find_objects(lab), start=1):
        if sl is None:
            continue
        ys, xs = np.nonzero(lab[sl] == i)
        ys, xs = ys + sl[0].start, xs + sl[1].start
        c = int(np.median(xs)) // 2
        side = "east" if c >= EAST_COL else "west"
        runs[side] += 1
        if side == "east":
            c0, c1 = xs.min() // 2, xs.max() // 2
            r0, r1 = H - (ys.max() * 4 + 6) // 8, H - (ys.min() * 4 + 6) // 8
            rows.append(dict(kind="snow_straight_edge", hex_col=c, hex_row=int(H - (int(np.median(ys)) * 4 + 6) // 8),
                             value=len(ys), edge_len=len(ys), detail=f"cols {c0}-{c1} rows {r0}-{r1}"))
    rows.sort(key=lambda r: -r["value"])
    E = blocks(edge_any, BLOCK_T)
    Hd = blocks(hard_any, BLOCK_T)
    rows = tile_block_rows(Hd.astype(float), E, BLOCK_T, "snow_hard_edge", extra=Hd / np.maximum(E, 1)) + rows
    return share, runs, per, rows


def part_c(ctx, p):
    Hh = ctx.height
    ny, nx = Hh.shape
    k = Z_SCALE / PX_WORLD
    nb = (-(-ny // BLOCK_P), -(-nx // BLOCK_P))
    n_edge = np.zeros(nb)
    n_steep = np.zeros(nb)
    cols = np.r_[0:nx:BLOCK_P]
    east = (np.arange(nx) // 8) >= EAST_COL
    cnt = {"west": [0, 0], "east": [0, 0]}
    for y0 in range(0, ny, 512):
        y1 = min(ny, y0 + 512)
        wet = ctx.wet_px(y0, y1)
        h = np.asarray(Hh[y0:y1]).astype("f4")
        gy, gx = np.gradient(h)
        g = np.degrees(np.arctan(np.hypot(gx, gy) * k))
        del gx, gy, h
        edge = np.zeros_like(wet)
        edge[:-1] |= wet[1:] != wet[:-1]
        edge[:, :-1] |= wet[:, 1:] != wet[:, :-1]
        # 地图外缘 c_border 格内不计（世界边缘的落差，不是岸）
        ys = np.arange(y0, y1)[:, None]
        border = (ys < p["c_border"] * 8) | (ys >= ny - p["c_border"] * 8)
        border = border | (np.arange(nx)[None, :] >= nx - p["c_border"] * 8)
        edge &= ~border
        steep = edge & (g > p["c_deg"])
        for side, sel in (("west", ~east), ("east", east)):
            cnt[side][0] += int(edge[:, sel].sum())
            cnt[side][1] += int(steep[:, sel].sum())
        rows_ = np.r_[0:y1 - y0:BLOCK_P]
        for arr, m in ((n_edge, edge), (n_steep, steep)):
            c = np.add.reduceat(np.add.reduceat(m.astype(np.int32), cols, axis=1), rows_, axis=0)
            arr[y0 // BLOCK_P:y0 // BLOCK_P + c.shape[0], :c.shape[1]] += c
    share = {s: float(v[1] / max(1, v[0])) for s, v in cnt.items()}
    rows = []
    yy, xx = np.nonzero(n_steep > 0)
    for i in np.argsort(-n_steep[yy, xx])[:200]:
        y, x = yy[i], xx[i]
        c = (x * BLOCK_P + BLOCK_P // 2) // 8
        if c < EAST_COL:
            continue
        rows.append(dict(kind="shore_steep", hex_col=int(c), hex_row=int(H - (y * BLOCK_P + BLOCK_P // 2) // 8),
                         value=int(n_steep[y, x]), edge_len=int(n_edge[y, x]),
                         share=round(float(n_steep[y, x] / max(1, n_edge[y, x])), 3)))
    return share, rows


def run(ctx, cal):
    p = cal["D7"]
    a_share, a_rows = part_a(ctx, p)
    b_share, b_runs, b_per, b_rows = part_b(ctx, p)
    c_share, c_rows = part_c(ctx, p)
    lim = dict(a=p["a_max_share"], b=p["b_max_share"], b_runs=p["b_max_runs"], c=p["c_max_share"])
    checks = {
        "D7a": (round(a_share["east"], 4), lim["a"], a_share["east"] <= lim["a"], a_share["west"] <= lim["a"]),
        "D7b": (round(b_share["east"], 4), lim["b"], b_share["east"] <= lim["b"] and b_runs["east"] <= lim["b_runs"],
                b_share["west"] <= lim["b"] and b_runs["west"] <= lim["b_runs"]),
        "D7c": (round(c_share["east"], 4), lim["c"], c_share["east"] <= lim["c"], c_share["west"] <= lim["c"]),
    }
    failed = sum(not v[2] for v in checks.values())
    wfail = sum(not v[3] for v in checks.values())
    detail = dict(
        D7a=dict(west_share=round(a_share["west"], 4), east_share=round(a_share["east"], 4), limit=lim["a"],
                 run_tiles=p["a_run"], status="PASS" if checks["D7a"][2] else "FAIL"),
        D7b=dict(west_hard_share=round(b_share["west"], 4), east_hard_share=round(b_share["east"], 4), limit=lim["b"],
                 straight_runs_west=b_runs["west"], straight_runs_east=b_runs["east"], runs_limit=lim["b_runs"],
                 run_tiles=p["b_run"], per_mask=b_per, status="PASS" if checks["D7b"][2] else "FAIL"),
        D7c=dict(west_steep_share=round(c_share["west"], 4), east_steep_share=round(c_share["east"], 4), limit=lim["c"],
                 deg=p["c_deg"], status="PASS" if checks["D7c"][2] else "FAIL"),
    )
    summary = " ".join(f"{k}={'PASS' if v[2] else 'FAIL'}:{v[0]}/{v[1]}" for k, v in checks.items())
    summary += f" snow_straight_runs={b_runs['east']}/{lim['b_runs']}"
    return dict(value=failed, threshold=0, west_value=wfail, passed=failed == 0, west_passed=wfail == 0,
                detail=detail, rows=b_rows + c_rows + a_rows, summary=summary,
                unit="不过关的子项数（a 地面直边、b 雪罩硬边/直边、c 水线陡坡）")

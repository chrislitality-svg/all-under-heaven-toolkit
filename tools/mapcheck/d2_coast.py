"""D2 岸线锯齿（台阶状海岸）。

画面水线 = 高精度高度 < 水面x4（或 < 3522）的像素边界。台阶岸是半格到一格尺度的直角台阶，
把水体掩码做 sigma=2 px 高斯平滑再取 0.5 等值，台阶会被抹平、自然岸几乎不变。
每 8x8 格（64x64 px）块：锯齿度 = |水体 xor 平滑水体| 像素数 / 水线边长像素数（边长 >= 60 才计）。
阈值 T = 西部各块锯齿度的第 95 百分位；数值 = 东部超过 T 的块所占比例，限值 = 西部同一比例（5%）。
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

from mc_common import EAST_COL, H

STRIP = 512
PAD = 24


def block_sums(ctx, block, sigma):
    ny, nx = ctx.height.shape
    shape = (-(-ny // block), -(-nx // block))
    length = np.zeros(shape)
    diff = np.zeros(shape)
    cols = np.r_[0:nx:block]
    for y0 in range(0, ny, STRIP):
        a0, a1 = max(0, y0 - PAD), min(ny, y0 + STRIP + PAD)
        wet = ctx.wet_px(a0, a1)
        s = slice(y0 - a0, y0 - a0 + min(STRIP, ny - y0))
        edge = np.zeros_like(wet)
        edge[:, :-1] |= wet[:, 1:] != wet[:, :-1]
        edge[:-1] |= wet[1:] != wet[:-1]
        sm = ndi.gaussian_filter(wet.astype("f4"), sigma) > 0.5
        x = (sm != wet)[s]
        e = edge[s]
        rows = np.r_[0:e.shape[0]:block]
        b0 = y0 // block
        for arr, m in ((length, e), (diff, x)):
            c = np.add.reduceat(np.add.reduceat(m.astype(np.int32), cols, axis=1), rows, axis=0)
            arr[b0:b0 + c.shape[0], :c.shape[1]] += c
    return length, diff


def run(ctx, cal):
    p = cal["D2"]
    B = p["block_px"]
    length, diff = block_sums(ctx, B, p["sigma_px"])
    ok = length >= p["min_edge_px"]
    rough = np.where(ok, diff / np.maximum(length, 1), np.nan)
    bc = (np.arange(rough.shape[1]) * B + B // 2) // 8
    br = H - (np.arange(rough.shape[0]) * B + B // 2) // 8
    east = np.broadcast_to(bc >= EAST_COL, rough.shape)
    wv = rough[~east & ok]
    T = p["threshold"] if p.get("threshold") else float(np.percentile(wv, p["west_pct"]))
    west_share = float((wv > T).mean())
    ev = rough[east & ok]
    east_share = float((ev > T).mean())
    lim = p["max_share"]
    rows = []
    yy, xx = np.nonzero(east & ok & (rough > T))
    for y, x in sorted(zip(yy, xx), key=lambda t: -rough[t]):
        rows.append(dict(kind="jagged_coast", hex_col=int(bc[x]), hex_row=int(br[y]),
                         jaggedness=round(float(rough[y, x]), 3), edge_px=int(length[y, x]),
                         block=f"{x * B // 8}-{(x + 1) * B // 8 - 1},{max(0, H - (y + 1) * B // 8)}-{H - y * B // 8 - 1}"))
    detail = dict(threshold_jaggedness=round(T, 4),
                  west=dict(blocks=int(wv.size), p50=round(float(np.median(wv)), 3), p95=round(float(np.percentile(wv, 95)), 3),
                            max=round(float(wv.max()), 3), share_above=round(west_share, 4)),
                  east=dict(blocks=int(ev.size), p50=round(float(np.median(ev)), 3), p95=round(float(np.percentile(ev, 95)), 3),
                            max=round(float(ev.max()), 3), share_above=round(east_share, 4), flagged=len(rows)))
    return dict(value=round(east_share, 4), threshold=lim, west_value=round(west_share, 4),
                passed=east_share <= lim, west_passed=west_share <= lim + 1e-9, detail=detail, rows=rows,
                unit=f"锯齿度 > {T:.3f} 的岸线块占比（8x8 格块）")

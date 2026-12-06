"""D5 悬空 / 埋地物件、孤立墙段、陆地上的杂散底层地块。

子项（每项的限值都来自西部原版）：
a. 第 7 层贴片（河、路、崖、海岸、沼泽、山体）：记录的 [hmin,hmax]（高度/65535）与足迹内实际高度 min/max 之差
   dmin = hmin - 实际最低，dmax = hmax - 实际最高。平贴片（非山体）与山体各有一组西部范围，超出即记。
b. 树：西部树按 y = a*h + b 拟合（tree_ground.py 同法），误差 > tree_float 记悬空，< tree_buried 记埋地。
c. 道具标记 prop_marker：elev - (h*0.00014161-0.4987)。按模型族取西部 [min,max] 外扩 margin；
   东部独有的族（长城、东方城楼等）用西部地面道具合并范围。
d. 长城孤立段：xiyu_gw_* 标记按 gw_link_hex 格连成链，链内件数 < gw_min_chain 记孤立。
e. 杂散底层地块：第 1 层（底层）上 grass_01 / sea / lake09 / water29 / sbank* 以外的地块，离水 >= 2 格。
   原版西部第 1 层只有 grass_01 和 sea。8 连通（外扩 1 tile）成团，每团记一处。长江口南岸那圈"石墙"就是这种地块。
"""
from __future__ import annotations

import re

import numpy as np
from scipy import ndimage as ndi
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from mc_common import EAST_COL, TH, TW, Z_OFFSET, Z_SCALE, px_to_hex, tile_to_hex

MOUNTAIN = re.compile(r"_mountains$")
FLYING = re.compile(r"bird|whale|boat|port_|jetty|dam_|_wonder|cliff|inland_cliff")
LAYER1_OK = re.compile(r"^(grass_01|sea|lake09|water29|sbank\d+)$")


def footprint_minmax(ctx, idx):
    """记录足迹内高度 min/max（0..1）。"""
    Hh = ctx.height
    ny = Hh.shape[0]
    bmin = np.empty((TH, TW), "u2")
    bmax = np.empty((TH, TW), "u2")
    for t0 in range(0, TH, 128):
        a = np.asarray(Hh[t0 * 4:(t0 + 128) * 4])
        n = a.shape[0] // 4
        a = a[:n * 4].reshape(n, 4, TW, 4)
        bmin[t0:t0 + n] = a.min((1, 3))
        bmax[t0:t0 + n] = a.max((1, 3))
    last = ny // 4
    if last < TH:
        bmin[last:] = bmin[last - 1]
        bmax[last:] = bmax[last - 1]
    k = ctx.t_k[idx]
    rr = np.clip(ctx.t_r[idx], 0, TH - 1)
    cc = np.clip(ctx.t_c[idx], 0, TW - 1)
    amin = np.zeros(len(idx))
    amax = np.zeros(len(idx))
    for kk in np.unique(k):
        sel = np.flatnonzero(k == kk)
        if kk > 1:
            org = -(kk // 2)
            mn = ndi.minimum_filter(bmin, size=kk, origin=org, mode="nearest")
            mx = ndi.maximum_filter(bmax, size=kk, origin=org, mode="nearest")
        else:
            mn, mx = bmin, bmax
        amin[sel] = mn[rr[sel], cc[sel]]
        amax[sel] = mx[rr[sel], cc[sel]]
    return amin / 65535, amax / 65535


def decals(ctx, p):
    idx = np.flatnonzero(ctx.t_layer == 7)
    amin, amax = footprint_minmax(ctx, idx)
    dmin = ctx.t_hmin[idx] - amin
    dmax = ctx.t_hmax[idx] - amax
    fam = ctx.families[ctx.t_f[idx]]
    mtn = np.array([bool(MOUNTAIN.search(f)) for f in fam])
    k = ctx.t_k[idx]
    hc, hr = tile_to_hex(ctx.t_r[idx] + k // 2, ctx.t_c[idx] + k // 2)
    bad = np.zeros(len(idx), bool)
    for grp, m in (("flat", ~mtn), ("mountain", mtn)):
        lim = p["decal"][grp]
        bad |= m & ((dmin < lim["dmin"][0]) | (dmin > lim["dmin"][1]) | (dmax < lim["dmax"][0]) | (dmax > lim["dmax"][1]))
    out = {"west": int((bad & (hc < EAST_COL)).sum()), "east": int((bad & (hc >= EAST_COL)).sum())}
    w = hc < EAST_COL
    for grp, m in (("flat", ~mtn), ("mountain", mtn)):
        q = m & w
        out[f"west_{grp}_range"] = dict(dmin=[round(float(dmin[q].min()), 4), round(float(dmin[q].max()), 4)],
                                        dmax=[round(float(dmax[q].min()), 4), round(float(dmax[q].max()), 4)])
    rows = [dict(kind="decal_height", hex_col=int(c), hex_row=int(r), family=str(f),
                 detail=f"dmin={a:.3f} dmax={b:.3f}",
                 state="buried" if b < -0.002 else "floating" if a > 0.002 else "range_too_wide")
            for c, r, f, a, b in zip(hc[bad], hr[bad], fam[bad], dmin[bad], dmax[bad]) if c >= EAST_COL]
    return out, rows


def trees(ctx, p):
    hdr, models = ctx.ca.trees()
    x = np.concatenate([a["x"] for _, a in models]).astype("f8")
    y = np.concatenate([a["y"] for _, a in models]).astype("f8")
    z = np.concatenate([a["z"] for _, a in models]).astype("f8")
    names = np.repeat([re.split(r"[\\/]", n)[3] if len(re.split(r"[\\/]", n)) > 3 else n for n, _ in models],
                      [len(a) for _, a in models])
    tx, ty = ctx.ca.coords.tree_to_pixel(hdr, x, z)
    Hh = ctx.height
    h = np.asarray(Hh[np.clip(ty.astype(int), 0, Hh.shape[0] - 1), np.clip(tx.astype(int), 0, Hh.shape[1] - 1)]).astype("f8")
    hc, hr = px_to_hex(ty.astype(int), tx.astype(int))
    w = hc < EAST_COL
    a, b = np.polyfit(h[w], y[w], 1)
    err = y - (a * h + b)
    flo = err > p["tree_float"]
    bur = err < p["tree_buried"]
    out = {"fit": [float(a), float(b)], "west_err_range": [round(float(err[w].min()), 3), round(float(err[w].max()), 3)]}
    rows = []
    for side, sel in (("west", w), ("east", ~w)):
        out[side] = dict(floating=int((flo & sel).sum()), buried=int((bur & sel).sum()))
    # 东部按格汇总
    for state, m in (("floating", flo & ~w), ("buried", bur & ~w)):
        key = hc[m].astype(np.int64) * 1000 + hr[m]
        u, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
        worst = np.zeros(len(u))
        np.maximum.at(worst, inv, np.abs(err[m]))
        for kk, n, wv in zip(u, cnt, worst):
            rows.append(dict(kind="tree_" + state, hex_col=int(kk // 1000), hex_row=int(kk % 1000), count=int(n),
                             detail=f"max|err|={wv:.2f}"))
    out["east_hexes"] = len(rows)
    return out, rows


def props(ctx, p):
    _, rec, mods = ctx.ca.markers()
    px_, el, pz = rec["m"][:, 3, :3].astype("f8").T
    mx, my = ctx.ca.coords.world_to_pixel(px_, pz)
    Hh = ctx.height
    ny, nx = Hh.shape
    inmap = (mx >= 0) & (mx < nx) & (my >= 0) & (my < ny)
    g = np.asarray(Hh[np.clip(my.astype(int), 0, ny - 1), np.clip(mx.astype(int), 0, nx - 1)]).astype("f8")
    d = el - (g * Z_SCALE + Z_OFFSET)
    names = np.empty(len(rec), object)
    names[:] = ""
    for _, name, refs in mods:
        names[np.asarray(refs, int)] = re.split(r"[\\/]", name)[-1].replace(".rigid_model_v2", "")
    grp = np.array([re.sub(r"\d+$", "", re.sub(r"_?(r\d|[ab]|female|male|medium|large|small)\d*$", "", n)) for n in names])
    hc, hr = px_to_hex(my.astype(int), mx.astype(int))
    w = (hc < EAST_COL) & inmap
    e = (hc >= EAST_COL) & inmap
    m = p["prop_margin"]
    ground = w & ~np.array([bool(FLYING.search(n)) for n in grp])
    pooled = (float(d[ground].min()) - m, float(d[ground].max()) + m)
    bad = np.zeros(len(rec), bool)
    lims = {}
    for gname in np.unique(grp[e]):
        q = grp == gname
        wq = q & w
        lo, hi = (float(d[wq].min()) - m, float(d[wq].max()) + m) if wq.sum() >= p["prop_min_west"] else pooled
        lims[gname] = (round(lo, 3), round(hi, 3))
        bad |= q & e & ((d < lo) | (d > hi))
    rows = [dict(kind="prop_height", hex_col=int(c), hex_row=int(r), family=str(n), detail=f"delta={v:.2f}",
                 state="buried" if v < 0 else "floating")
            for c, r, n, v in zip(hc[bad], hr[bad], grp[bad], d[bad])]
    out = {"west": 0, "east": int(bad.sum()), "pooled_ground_range": [round(pooled[0], 3), round(pooled[1], 3)]}
    # 长城孤立段
    # 关隘（xiyu_gw_pass）本来就可单独成立（玉门关），不算墙段
    gw = e & np.array([n.startswith("xiyu_gw") and "pass" not in n for n in names])
    orphans = 0
    if gw.sum():
        P = np.c_[mx[gw] / 8, my[gw] / 8]
        pairs = cKDTree(P).query_pairs(p["gw_link_hex"], output_type="ndarray")
        n = len(P)
        G = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n))
        nc, lab = connected_components(G, directed=False)
        sz = np.bincount(lab)
        small = sz[lab] < p["gw_min_chain"]
        gi = np.flatnonzero(gw)
        for j in np.flatnonzero(small):
            i = gi[j]
            rows.append(dict(kind="gw_orphan", hex_col=int(hc[i]), hex_row=int(hr[i]), family=str(names[i]),
                             detail=f"chain={int(sz[lab[j]])}"))
        orphans = int(small.sum())
        out["gw_chains"] = sorted(int(s) for s in sz if s >= p["gw_min_chain"])
    out["gw_orphans"] = orphans
    return out, rows


def stray_layer1(ctx, p):
    idx = np.flatnonzero(ctx.t_layer == 1)
    fam = ctx.families[ctx.t_f[idx]]
    foreign = ~np.array([bool(LAYER1_OK.match(f)) for f in ctx.families])[ctx.t_f[idx]]
    near = ndi.maximum_filter(ctx.wet2, size=2 * p["stray_water_px2"] + 1)
    r, c, k = ctx.t_r[idx], ctx.t_c[idx], ctx.t_k[idx]
    dry = ~near[np.clip(2 * r + k, 0, near.shape[0] - 1), np.clip(2 * c + k, 0, near.shape[1] - 1)]
    sel = foreign & dry
    grid = np.zeros((TH, TW), bool)
    grid[np.clip(r[sel], 0, TH - 1), np.clip(c[sel], 0, TW - 1)] = True
    lab, n = ndi.label(ndi.binary_dilation(grid, np.ones((3, 3), bool)) if n_dil(p) else grid, np.ones((3, 3), bool))
    lab = np.where(grid, lab, 0)
    out = {"west": 0, "east": 0, "tiles_west": 0, "tiles_east": 0}
    rows = []
    for i, sl in enumerate(ndi.find_objects(lab), start=1):
        if sl is None:
            continue
        yy, xx = np.nonzero(lab[sl] == i)
        if len(yy) < p["stray_min_tiles"]:
            continue
        cy, cx = yy.mean() + sl[0].start, xx.mean() + sl[1].start
        hc, hr = tile_to_hex(int(cy), int(cx))
        side = "east" if hc >= EAST_COL else "west"
        out[side] += 1
        out["tiles_" + side] += len(yy)
        if side == "east":
            fams = sorted(set(fam[sel][(r[sel] >= sl[0].start) & (r[sel] < sl[0].stop) &
                                       (c[sel] >= sl[1].start) & (c[sel] < sl[1].stop)]))
            c0, r1 = tile_to_hex(sl[0].start, sl[1].start)
            c1, r0 = tile_to_hex(sl[0].stop - 1, sl[1].stop - 1)
            rows.append(dict(kind="stray_layer1", hex_col=int(hc), hex_row=int(hr), count=len(yy),
                             family="/".join(fams)[:80], detail=f"bbox {int(c0)}-{int(c1)},{int(r0)}-{int(r1)}"))
    rows.sort(key=lambda t: -t["count"])
    return out, rows


def n_dil(p):
    return p.get("stray_link_tiles", 1) > 0


def run(ctx, cal):
    p = cal["D5"]
    ctx.tiles
    det = {}
    rows = []
    for name, fn in (("stray_layer1", stray_layer1), ("props", props), ("decals", decals), ("trees", trees)):
        o, r = fn(ctx, p)
        det[name] = o
        rows += r
    east = (det["decals"]["east"] + det["trees"]["east"]["floating"] + det["trees"]["east"]["buried"]
            + det["props"]["east"] + det["props"]["gw_orphans"] + det["stray_layer1"]["east"])
    west = (det["decals"]["west"] + det["trees"]["west"]["floating"] + det["trees"]["west"]["buried"]
            + det["props"]["west"] + det["stray_layer1"]["west"])
    thr = p["max_count"]
    return dict(value=east, threshold=thr, west_value=west, passed=east <= thr, west_passed=west <= thr,
                detail=det, rows=rows, unit="越界贴片 + 悬空/埋地树 + 越界道具 + 长城孤立件 + 杂散底层地块团")

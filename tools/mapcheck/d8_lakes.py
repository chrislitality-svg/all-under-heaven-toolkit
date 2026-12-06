"""D8 湖盆干湿不一致：湖（map_data 区域 att_sea_lake）没画出水面，或画出了水却没有逻辑水。

「画出的水」= 游戏里看得见的水面，三种来源，全部在 x 包里：
  1. 引擎水面：地形低于 lf_sea_height_map x4，或低于全局海面 SEA_LEVEL（半分辨率像素，每格占比 >= drawn_frac）；
  2. 原版水面贴花（layer 7）：lakes、river_start（河源湖）、river、river_mouth、river_crossing。
     原版 Van 湖（710,493）、Balaton（418,530 / 423,528）就是 lakes 贴花画的，Van 湖下面没有引擎水面；
  3. 原版水面地表 sea / water29（layer 1/3/6）。
lakes 包（zz_xiyu_y_lakes09）只有地表 tile 模型（lake09/water29/sbank* 等、alpha 贴图、tile_database 第 10 种材质 lakwt），
没有湖面清单或水面高度；lake09 是一种深色地面材质，beta 实机青海湖看到的就是它：干的深色盆地。所以 lake09 不算画出的水，
只在明细里报每片的 lake09 占比，并列出每个包里 lake09 模型数（给 --lakes 时可核对 lakes 包确实带了它）。

(a) 湖没画水：att_sea_lake 格里「未画水且有地表 tile」的连通片 >= min_cluster 格
    （没有任何地表 tile 的格是原版图边空白，如原版咸海东半，不算）。
(b) 画了水没逻辑水：引擎水面盖住的陆格连通片，外扩 support_dilate 格仍碰不到逻辑水（att_sea_*、ppd 1/8）、
    map_data 河道地面、ppd 桥崖、水面贴花，不在 terra incognita 和图边 border 格内，且 >= b_min_cluster 格。
    原版最大的这种片 28 格（546,352），所以门槛 32。
"""
from __future__ import annotations

import numpy as np
import scipy.ndimage as ndi

from mc_common import EAST_COL, H, TH, W, clusters

WATER_DECALS = ("lakes", "river_start", "river", "river_mouth", "river_crossing")
RIVER_GROUND = 10
# 原版自己的水面地表（layer 1/3/6）：原版咸海（列 885-930）只靠它们画水，没有引擎水面也没有 lakes 贴花。
VANILLA_WATER_GROUND = ("sea", "water29")


def plane_frac(ctx):
    """每格（H,W，row 南起）被引擎水面盖住的半分辨率像素比例。"""
    w2 = ctx.wet2
    rows = ((w2.shape[0] + 2 + 3) // 4) * 4
    wp = np.zeros((rows, w2.shape[1]), bool)
    wp[2:2 + w2.shape[0]] = w2
    nb = rows // 4
    fr = wp.reshape(nb, 4, W, 4).mean((1, 3))
    out = np.zeros((H, W), "f4")
    k = np.arange(1, min(nb, H + 1))
    out[H - k] = fr[k]
    return out


def tile_to_hex_frac(cov):
    """tile 网格 bool (TH,TW) -> 每格覆盖比例 (H,W)。"""
    ty = np.arange(TH)
    rr = H - (4 * ty + 6) // 8
    acc = np.zeros((H, W), "f4")
    cnt = np.zeros((H, W), "f4")
    for y in np.flatnonzero((rr >= 0) & (rr < H)):
        acc[rr[y]] += cov[y].reshape(W, 2).mean(1)
        cnt[rr[y]] += 1
    return acc / np.maximum(cnt, 1)


def decal_frac(ctx, fams, layer):
    ids = ctx.fam_ids(lambda f: f in fams)
    sel = np.isin(ctx.t_f, ids) & (ctx.t_layer == layer)
    return tile_to_hex_frac(ctx.cover(sel)), int(sel.sum())


def run(ctx, cal):
    p = cal["D8"]
    ctx.grid
    keys = ctx.region_keys
    sea_ids = [i for i, k in enumerate(keys) if k.startswith("att_sea")]
    lake_id = keys.index("att_sea_lake") if "att_sea_lake" in keys else -1
    reg = ctx.regions
    t = ctx.ppd
    logic = np.isin(reg, sea_ids) | np.isin(t, (1, 8))
    lake = reg == lake_id
    pf = plane_frac(ctx)
    df, n_dec = decal_frac(ctx, WATER_DECALS, 7)
    sea_ids_t = ctx.fam_ids(lambda f: f in VANILLA_WATER_GROUND)
    g1, g6 = ctx.ground(1, "f"), ctx.ground(6, "f")
    sf = tile_to_hex_frac(np.isin(g1, sea_ids_t) | np.isin(g6, sea_ids_t)
                          | ctx.cover(np.isin(ctx.t_f, sea_ids_t) & (ctx.t_layer == 3)))
    # 没有任何地表 tile 的格（原版图边缘的空白区，如原版咸海东半）不算「画出的盆地」
    tiled = tile_to_hex_frac((g1 >= 0) | (g6 >= 0)) >= 0.5
    del g1, g6
    drawn = (pf >= p["drawn_frac"]) | (df >= p["drawn_frac"]) | (sf >= p["drawn_frac"])
    lake09 = tile_to_hex_frac(np.isin(ctx.ground(6, "f"), ctx.fam_ids(lambda f: f == "lake09"))
                              | np.isin(ctx.ground(1, "f"), ctx.fam_ids(lambda f: f == "lake09")))
    hh = ctx.hex_height

    # (a)
    lake_lab, _ = ndi.label(logic, np.ones((3, 3)))
    lake_size = np.bincount(lake_lab.ravel())
    a_mask = lake & ~drawn & tiled
    a_lab, a_cl = clusters(a_mask, p["min_cluster"], np.ones((3, 3)))
    # (b)
    ground = ctx.grid[:, :, 2]
    support = logic | (ground == RIVER_GROUND) | (t == 5) | (df > 0)
    support = ndi.binary_dilation(support, np.ones((3, 3)), iterations=p["support_dilate"])
    frame = np.zeros((H, W), bool)
    bd = p["border"]
    frame[bd:H - bd, bd:W - bd] = True
    ti = [i for i, k in enumerate(keys) if "incognita" in k]
    b_seed = (pf >= p["drawn_frac"]) & ~logic & frame & ~np.isin(reg, ti)
    b_lab0, nb = ndi.label(b_seed, np.ones((3, 3)))
    touch = np.zeros(nb + 1, bool)
    touch[np.unique(b_lab0[support & b_seed])] = True
    b_mask = b_seed & ~touch[b_lab0]
    b_lab, b_cl = clusters(b_mask, p["b_min_cluster"], np.ones((3, 3)))

    res = {s: dict(undrawn_logic_clusters=0, undrawn_logic_hexes=0, orphan_drawn_clusters=0, orphan_drawn_hexes=0)
           for s in ("west", "east")}
    rows = []
    for kind, lab, cl in (("logic_water_not_drawn", a_lab, a_cl), ("drawn_water_no_logic", b_lab, b_cl)):
        for d in cl:
            sl = d["sl"]
            m = lab[sl] == d["id"]
            yy, xx = np.nonzero(m)
            j = int(np.argmin((yy + sl[0].start - d["cy"]) ** 2 + (xx + sl[1].start - d["cx"]) ** 2))
            r, c = int(yy[j] + sl[0].start), int(xx[j] + sl[1].start)
            size = d["size"]
            side = "east" if c >= EAST_COL else "west"
            body = int(lake_size[np.bincount(lake_lab[sl][m]).argmax()]) if kind == "logic_water_not_drawn" else 0
            if kind == "logic_water_not_drawn":
                res[side]["undrawn_logic_clusters"] += 1
                res[side]["undrawn_logic_hexes"] += int(size)
            else:
                res[side]["orphan_drawn_clusters"] += 1
                res[side]["orphan_drawn_hexes"] += int(size)
            rows.append(dict(kind=kind, side=side, hex_col=c, hex_row=r, hexes=int(size),
                             bbox=f"{sl[1].start}-{sl[1].stop - 1}x{sl[0].start}-{sl[0].stop - 1}",
                             water_body_hexes=body, region=keys[reg[r, c]] if reg[r, c] < len(keys) else str(reg[r, c]),
                             is_lake=bool(reg[r, c] == lake_id),
                             plane_frac=round(float(pf[sl][m].mean()), 3),
                             decal_frac=round(float(df[sl][m].mean()), 3),
                             lake09_frac=round(float(lake09[sl][m].mean()), 3),
                             height=int(np.median(hh[sl][m]))))
    rows.sort(key=lambda d: (d["side"] != "east", -d["hexes"]))
    rows = [d for d in rows if d["side"] == "east"] + [d for d in rows if d["side"] == "west"]
    for s in res:
        res[s]["count"] = res[s]["undrawn_logic_clusters"] + res[s]["orphan_drawn_clusters"]
        res[s]["worst"] = [(d["hex_col"], d["hex_row"], d["hexes"], d["kind"]) for d in rows if d["side"] == s][:8]
    res["water_decals"] = n_dec
    res["lake09_models_by_pack"] = {str(pk.path).rsplit("/", 1)[-1]: sum("\\lake09\\" in e["name"].lower() for e in pk.entries)
                                    for pk in ctx.packs._packs}
    res["east_lake_hexes"] = int((logic & (reg == lake_id))[:, EAST_COL:].sum())
    res["east_lake_hexes_drawn"] = int((logic & (reg == lake_id) & drawn)[:, EAST_COL:].sum())
    value = res["east"]["count"]
    west_value = res["west"]["count"]
    thr = p["max_count"]
    return dict(value=value, threshold=thr, west_value=west_value, passed=value <= thr, west_passed=west_value <= thr,
                detail=res, rows=[{k: v for k, v in d.items()} for d in rows],
                unit="未画水的逻辑水片 + 无逻辑水的画水片",
                summary=f"a={res['east']['undrawn_logic_clusters']}片/{res['east']['undrawn_logic_hexes']}格 "
                        f"b={res['east']['orphan_drawn_clusters']}片/{res['east']['orphan_drawn_hexes']}格")

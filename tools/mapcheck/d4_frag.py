"""D4 碎片：孤立小土包、孤立小陡坎、碎岛、积水。

- 小土包（hummock）：半分辨率高度（每格 4 px）做 17x17 灰度开运算，顶帽 h - open > 300 的连通块；
  面积 <= hum_max_px（64 px = 4 格），外圈 6 px 平均坡度 < hum_ring_deg（周围是平地），外圈不碰水，中心不在不可通行格；
  块内最大坡度 > hum_deg 记一处。
- 小陡坎（mini-cliff）：半分辨率坡度 > cliff_deg 的 8 连通块，不在山体（同 D3）也不在离水 8 px 内；
  面积 <= cliff_max_px，外圈 4 px 平均坡度 < cliff_ring_deg 记一处。
- 碎岛、积水：调用 out/codex_tasks/e32_frag_audit/out/frag_gate.py（逻辑层 ppd/map_data + 画面水线两层），
  只计 islet / pond；bay / channel / peninsula 只记录不计分（岸线形状归 D2）。
  frag_gate 的原版豁免表用零售坐标，本图西部行号 = 零售 + 160，这里换算后套用。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import numpy as np
from scipy import ndimage as ndi

from mc_common import EAST_COL, ROOT

FRAG = ROOT / "out/codex_tasks/e32_frag_audit/out/frag_gate.py"
FRAG_PY = ROOT / "out/build/east_geo_r6/.pyenv/bin/python"
ROW_SHIFT = 160


def _blobs(mask, structure=None):
    lab, n = ndi.label(mask, structure=structure)
    idx = np.arange(1, n + 1)
    return lab, n, idx


def hummocks(ctx, p, ang, body2):
    h = ctx.height2
    wet = ctx.wet2
    th = h - ndi.grey_opening(h, size=(17, 17))
    m = (th > p["hum_tophat"]) & ~wet
    del th
    lab, n, idx = _blobs(m)
    if not n:
        return []
    area = ndi.sum(m, lab, idx)
    com = np.array(ndi.center_of_mass(m, lab, idx))
    dil = ndi.grey_dilation(lab, size=(13, 13))
    ring = (lab == 0) & (dil > 0)
    ringang = ndi.mean(ang, np.where(ring & ~wet, dil, 0), idx)
    ringwet = ndi.sum(ring & wet, np.where(ring, dil, 0), idx)
    inmax = ndi.maximum(ang, lab, idx)
    hc, hr = ctx.px2_to_hex(com[:, 0].astype(int), com[:, 1].astype(int))
    q = ((area <= p["hum_max_px"]) & (np.nan_to_num(ringang, nan=99) < p["hum_ring_deg"]) & (ringwet == 0)
         & ~ctx.impassable[hr, hc] & (inmax > p["hum_deg"]))
    return [dict(kind="hummock", hex_col=int(c), hex_row=int(r), px=int(a), max_deg=round(float(g), 1))
            for c, r, a, g in zip(hc[q], hr[q], area[q], inmax[q])]


def mini_cliffs(ctx, p, ang, body2):
    near = ndi.maximum_filter(ctx.wet2, size=17)
    st = (ang > p["cliff_deg"]) & ~near & ~body2
    del near
    lab, n, idx = _blobs(st, np.ones((3, 3), bool))
    if not n:
        return []
    area = ndi.sum(st, lab, idx)
    com = np.array(ndi.center_of_mass(st, lab, idx))
    dil = ndi.grey_dilation(lab, size=(9, 9))
    ra = ndi.mean(ang, np.where((lab == 0) & (dil > 0), dil, 0), idx)
    inmax = ndi.maximum(ang, lab, idx)
    hc, hr = ctx.px2_to_hex(com[:, 0].astype(int), com[:, 1].astype(int))
    q = (area <= p["cliff_max_px"]) & (np.nan_to_num(ra, nan=99) < p["cliff_ring_deg"])
    return [dict(kind="mini_cliff", hex_col=int(c), hex_row=int(r), px=int(a), max_deg=round(float(g), 1))
            for c, r, a, g in zip(hc[q], hr[q], area[q], inmax[q])]


def frag_gate(ctx, p):
    if not (FRAG.exists() and FRAG_PY.exists()):
        return None, "frag_gate 或其 python 不在"
    env = dict(os.environ, R=str(ROOT))
    out = {}
    for side, box in (("west", f"0,0,{EAST_COL},880"), ("east", f"{EAST_COL},0,2040,880")):
        r = subprocess.run(["nice", "-n", "10", str(FRAG_PY), "-B", str(FRAG), str(ctx.paths[0]),
                            "--root", str(ROOT), "--box", box, "--json"],
                           capture_output=True, text=True, env=env)
        if r.returncode not in (0, 1):
            return None, f"frag_gate exit {r.returncode}: {r.stderr[-400:]}"
        out[side] = json.loads(r.stdout)["flags"]
    sys.path.insert(0, str(FRAG.parent))
    try:
        import frag_gate as fg
        allow = {(layer, kind, c, r + ROW_SHIFT) for (layer, kind, c, r) in fg.VANILLA_ALLOW}
    finally:
        sys.path.pop(0)
    res = {}
    for side, flags in out.items():
        kept = [f for f in flags if (f["layer"], f["kind"], f["col"], f["row"]) not in allow]
        res[side] = kept
    return res, None


def run(ctx, cal):
    p = cal["D4"]
    from d3_slope import exclusion_hex
    body = exclusion_hex(ctx, cal["D3"])
    ny, nx = ctx.height2.shape
    hc, hr = ctx.px2_to_hex(np.arange(ny)[:, None], np.arange(nx)[None, :])
    body2 = body[hr, hc]
    del hc, hr
    ang = ctx.angle2()
    rows_all = hummocks(ctx, p, ang, body2) + mini_cliffs(ctx, p, ang, body2)
    del ang, body2
    vanilla_allow = {tuple(a) for a in p.get("vanilla_allow", [])}
    detail = {"west": {}, "east": {}}
    rows = []
    for side in ("west", "east"):
        sel = [r for r in rows_all if (r["hex_col"] >= EAST_COL) == (side == "east")]
        allowed = [r for r in sel if (r["kind"], r["hex_col"], r["hex_row"]) in vanilla_allow]
        sel = [r for r in sel if r not in allowed]
        detail[side]["hummock"] = sum(r["kind"] == "hummock" for r in sel)
        detail[side]["mini_cliff"] = sum(r["kind"] == "mini_cliff" for r in sel)
        detail[side]["vanilla_allowed"] = len(allowed)
        if side == "east":
            rows += sel
    fr, err = frag_gate(ctx, p)
    if fr is None:
        detail["frag_gate_error"] = err
    else:
        for side, flags in fr.items():
            by = {}
            for f in flags:
                by[f["kind"]] = by.get(f["kind"], 0) + 1
            detail[side]["frag_gate"] = by
            detail[side]["islet"] = by.get("islet", 0)
            detail[side]["pond"] = by.get("pond", 0)
            if side == "east":
                for f in flags:
                    rows.append(dict(kind=f["kind"] if f["kind"] in ("islet", "pond") else f"info_{f['kind']}",
                                     hex_col=f["col"], hex_row=f["row"], layer=f["layer"],
                                     size_hex=f.get("size_hexes"), width_hex=f.get("width_hexes")))
    score = lambda d: d.get("hummock", 0) + d.get("mini_cliff", 0) + d.get("islet", 0) + d.get("pond", 0)
    value, west_value = score(detail["east"]), score(detail["west"])
    thr = p["max_count"]
    rows.sort(key=lambda r: (r["kind"].startswith("info"), r["kind"], -(r.get("px") or r.get("size_hex") or 0)))
    return dict(value=value, threshold=thr, west_value=west_value, passed=value <= thr,
                west_passed=west_value <= thr and fr is not None, detail=detail, rows=rows,
                unit="小土包 + 小陡坎 + 碎岛 + 积水 处数")

#!/usr/bin/env python3
"""How mountain mesh decals make a range read as a range (control 12-04, M3 shots: vanilla Caucasus = rock ridges chained
end to end along the crest; ours = isolated cones).

usage: vchain.py X.pack OUT.json [REGION ...]   (default: the vanilla and east regions below)

Per region (hex box c0, c1, r0, r1, rows from the south), mountain decals (layer 7, *_mountains) centred in the box:
  shape mix    round (cone) / point (spire) / oval / short (elongated ridges) / custom, count and share
  chain        for each oriented decal its nearest neighbour: centre distance / mean K (d_rel) and the angle between the
               line to it and the decal's own axis (a_link); "chained" = d_rel < 0.9 and a_link < 35 deg
  axis_vs_skel angle between a decal's axis and the local skeleton direction (PCA of skeleton cells within K/2)
  coverage     share of skeleton cells inside a decal's ridge capsule (oriented: segment of length 0.8 K along the axis,
               half width 0.2 K; round: disc 0.3 K)
axis_vs_crest_dir: angle between a decal's axis and the smoothed crest direction (structure tensor of the skeleton, sigma 5
tiles, heights_derive_step_r3.skeleton_dir) at its centre, for centres inside a body.
Skeleton = ridge of the body distance transform (body = impassable mountain bodies + the heights logic cells, r3) with
distance >= 2 tiles: the medial line of each range, the same line heights_step builds its crest on."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import json
import re
import sys

import numpy as np
from scipy import ndimage as ndi

sys.path.insert(0, _AUH_ROOT + "/out/codex_tasks/terrain_v2")
import heights_derive_step_r3 as HD  # noqa: E402  (r3: body + the heights logic cells)
from pack import Pack  # noqa: E402
import tiles as T  # noqa: E402

REGIONS = {
    "v_caucasus": (675, 780, 535, 590),
    "v_alps": (236, 364, 590, 668),
    "v_west_all": (0, 939, 0, 880),
    "e_qinling": (1500, 1610, 400, 450),
    "e_taihang": (1560, 1660, 425, 490),
    "e_yanshan": (1620, 1720, 470, 515),
    "e_qilian": (1360, 1470, 445, 500),
    "e_tianshan": (1130, 1330, 480, 540),
    "e_korea_s": (1760, 1860, 440, 520),  # 太白 / 小白 (was mislabelled e_changbai until 12-04)
    "e_changbai": (1790, 1850, 500, 570),
    "e_nanling": (1600, 1740, 300, 370),
    "e_east_all": (952, 2040, 0, 880),
}


def shape_of(nm):
    b = nm.split("\\")[4]
    for s in ("round", "point", "oval", "short"):
        if f"_{s}" in b or b.startswith(s):
            return s
    return "custom"


def skeleton(body):
    dt = ndi.distance_transform_edt(body)
    mx = ndi.maximum_filter(dt, size=3)
    return body & (dt >= 2) & (dt >= mx - 1e-6), dt


def capsule_mask(shape, cy, cx, K, ax):
    """cells (tile res) in the ridge capsule of one decal, as (rows, cols) index arrays inside its K box."""
    r0, c0 = int(cy - K / 2), int(cx - K / 2)
    yy, xx = np.mgrid[r0:r0 + K + 1, c0:c0 + K + 1]
    if ax is None:
        m = (yy - cy) ** 2 + (xx - cx) ** 2 <= (0.3 * K) ** 2
    else:
        a = np.radians(ax)
        ux, uy = np.cos(a), np.sin(a)
        dx, dy = xx - cx, yy - cy
        t = np.clip(dx * ux + dy * uy, -0.4 * K, 0.4 * K)
        m = (dx - t * ux) ** 2 + (dy - t * uy) ** 2 <= (0.2 * K) ** 2
    ok = m & (yy >= 0) & (yy < shape[0]) & (xx >= 0) & (xx < shape[1])
    return yy[ok], xx[ok]


def measure(pack, regions):
    p = Pack(str(pack))
    tl, _ = HD.read_tl(p.read(p.get(HD.CL.M_TILES)))
    rec = tl.records
    names = np.array(tl.names)
    K = np.array([HD.FIT.get(n) or (T.tile_size(n) or 0) for n in tl.names])[rec["s"]]
    fam = np.array([n.split("\\")[3] if n.count("\\") > 3 else "" for n in tl.names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(int)
    c = (rec["pos"] & 65535).astype(int)
    m = np.flatnonzero((rec["a"] == 7) & np.char.endswith(fam.astype(str), "_mountains"))
    cy, cx = r[m] + K[m] / 2, c[m] + K[m] / 2
    hcol, hrow = cx / 2, (1760 - cy) / 2
    nm = names[rec["s"][m]]
    shp = np.array([shape_of(n) for n in nm])
    ax = [HD.model_axis(n) for n in nm]
    ax = np.array([np.nan if a is None else a + (90 if f in (32, 128) else 0) for a, f in zip(ax, rec["f"][m])], float)
    Km = K[m].astype(float)
    body = HD.body_with_csvs(HD.body_tiles(pack))
    sk, dt = skeleton(body)
    _, _, th_st = HD.skeleton_dir(body)
    out = {}
    for name in regions:
        c0, c1, r0, r1 = REGIONS[name]
        sel = np.flatnonzero((hcol >= c0) & (hcol < c1) & (hrow >= r0) & (hrow < r1))
        tr0, tr1 = 1760 - 2 * r1, 1760 - 2 * r0
        tc0, tc1 = 2 * c0, 2 * c1
        skr = np.zeros_like(sk)
        skr[max(tr0, 0):tr1, tc0:tc1] = sk[max(tr0, 0):tr1, tc0:tc1]
        n_sk = int(skr.sum())
        cov = np.zeros_like(sk)
        for i in sel:
            yy, xx = capsule_mask(sk.shape, cy[i], cx[i], int(Km[i]), None if np.isnan(ax[i]) else ax[i])
            cov[yy, xx] = True
        res = {"n": int(len(sel)), "skeleton_cells": n_sk,
               "coverage": round(float((cov & skr).sum() / max(n_sk, 1)), 3),
               "K_p10_50_90": [float(np.percentile(Km[sel], q)) for q in (10, 50, 90)] if len(sel) else [],
               "shapes": {s: int((shp[sel] == s).sum()) for s in ("round", "point", "oval", "short", "custom")}}
        res["shape_share"] = {s: round(v / max(len(sel), 1), 3) for s, v in res["shapes"].items()}
        # chain: nearest neighbour of each oriented decal (among all decals in the region)
        d_rel, a_link, a_skel, a_th = [], [], [], []
        ori = [i for i in sel if not np.isnan(ax[i])]
        for i in ori:
            o = sel[sel != i]
            if not len(o):
                continue
            yi, xi = int(min(max(cy[i], 0), sk.shape[0] - 1)), int(min(max(cx[i], 0), sk.shape[1] - 1))
            if dt[yi, xi] > 0:
                a_th.append(HD.ang_diff(float(th_st[yi, xi]), ax[i]))
            d = np.hypot(cy[o] - cy[i], cx[o] - cx[i])
            j = o[np.argmin(d)]
            dd = d.min()
            d_rel.append(dd / ((Km[i] + Km[j]) / 2))
            link = np.degrees(np.arctan2(cy[j] - cy[i], cx[j] - cx[i]))
            a_link.append(HD.ang_diff(link, ax[i]))
            # skeleton direction near the centre
            rr0, cc0 = int(cy[i] - Km[i] / 2), int(cx[i] - Km[i] / 2)
            win = sk[max(rr0, 0):rr0 + int(Km[i]) + 1, max(cc0, 0):cc0 + int(Km[i]) + 1]
            yy, xx = np.nonzero(win)
            if len(yy) >= 5:
                C = np.cov(np.vstack([xx, yy]))
                w, v = np.linalg.eigh(C)
                if w[1] > 2 * max(w[0], 1e-9):
                    a_skel.append(HD.ang_diff(np.degrees(np.arctan2(v[1, 1], v[0, 1])), ax[i]))
        d_rel, a_link = np.array(d_rel), np.array(a_link)
        q = lambda v: [round(float(np.percentile(v, x)), 2) for x in (10, 50, 90)] if len(v) else []  # noqa: E731
        res["oriented"] = len(ori)
        res["nn_d_rel_p10_50_90"] = q(d_rel)
        res["nn_link_vs_axis_deg_p10_50_90"] = q(a_link)
        res["chained_share"] = round(float(((d_rel < 0.9) & (a_link < 35)).mean()), 3) if len(d_rel) else 0
        res["axis_vs_skeleton_deg_p10_50_90"] = q(np.array(a_skel))
        res["axis_vs_crest_dir_lt30_share"] = round(float((np.array(a_th) < 30).mean()), 3) if a_th else 0
        res["axis_vs_crest_dir_deg_p50"] = round(float(np.median(a_th)), 1) if a_th else None
        res["axis_vs_skeleton_lt30_share"] = round(float((np.array(a_skel) < 30).mean()), 3) if a_skel else 0
        out[name] = res
        print(name, json.dumps(res), flush=True)
    return out


if __name__ == "__main__":
    regs = sys.argv[3:] or list(REGIONS)
    json.dump(measure(sys.argv[1], regs), open(sys.argv[2], "w"), indent=1)

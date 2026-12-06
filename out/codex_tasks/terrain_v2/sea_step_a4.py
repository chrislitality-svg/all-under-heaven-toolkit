"""terrain_v2 sea step A4: give the east sea the colour of our own (vanilla) west sea, by distance from land.

usage: sea_step_a4.py BASE.pack OUT [--mix M] [--report R.json] [--dds]

Why (12-04, look_r2 L11-L14): rendered vanilla water is about half as bright as ours and green-teal (G = B),
ours is blue (B > G). In lf_sea_colour the west (vanilla) sea is BGR about (6,6,1) at the coast falling to (2,1,0)
beyond 40 hex, and it follows distance from land, not seabed depth (work/sea_a4_table.json). A2c in the east is
(28,22,10) at the coast and (18,15,5) offshore: 4x brighter and bluer, so bays (Bohai, Yangtze mouth) stay bright
and A3, which only adds the distance ratio, cannot change them.

A4 target per east water texel = west median BGR at the same distance, times (A2c / A2c distance profile) ** 0.5 to
keep some of A2c's local variation. --mix blends A3-style output and the target in log space (1 = full target).
West columns (< 1016 >> mip level, +2 guard) stay byte-identical at every mip level; alpha is kept.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).parent))
from look_common import XMap, SEA_DDS, HR, HC, write_pack, file_sha, log
from mt_lib import Packs
from sea_step import levels_of, luma, VAN_D, VAN_L

SEAM, BLEND_END, EAST_REF, WEST_REF = 1016, 1096, 1400, 940


def profile(img, sel, d, nb=121, sigma=2.0):
    di = np.clip(np.floor(d[sel]).astype(int), 0, nb - 1)
    n = np.bincount(di, minlength=nb)
    out = np.zeros((nb, img.shape[2]))
    bins = np.arange(nb)
    for c in range(img.shape[2]):
        s = np.bincount(di, img[..., c][sel], nb)
        p = np.where(n > 30, s / np.maximum(n, 1), np.nan)
        g = ~np.isnan(p)
        out[:, c] = ndimage.gaussian_filter1d(np.interp(bins, bins[g], p[g]), sigma, mode="nearest")
    return out


def run(base, out, mix=1.0, report=None, dds_only=False):
    log(f"read {base}")
    with Packs([str(base)]) as p:
        data = p.read(SEA_DDS.replace("\\", "/"))
    sha_in = hashlib.sha256(data).hexdigest()
    lv = levels_of(data)
    top = lv[0]
    assert top.shape[:2] == (HR, HC), top.shape
    xm = XMap(base)
    w = xm.wet_px()[:8 * HR, :8 * HC]
    wet = w.reshape(HR, 8, HC, 8).mean((1, 3)) > 0.5
    d = ndimage.distance_transform_edt(wet)
    img = top[:, :, :3].astype(float)
    xs = np.arange(HC)[None, :]
    west = wet & (xs < WEST_REF)
    east = wet & (xs >= EAST_REF)
    wprof = profile(img, west, d)
    eprof = profile(img, east, d)
    bins = np.arange(121)
    # A3 factor (distance ratio) for the log blend
    a_ratio = luma(eprof) / luma(eprof)[1]
    v_ratio = np.interp(bins, VAN_D, VAN_L / VAN_L[0])
    f3 = np.clip(v_ratio / a_ratio, 0.30, 1.0)
    di = np.clip(d, 0, 120)
    tgt = np.stack([np.interp(di, bins, wprof[:, c]) for c in range(3)], -1)
    ep = np.stack([np.interp(di, bins, eprof[:, c]) for c in range(3)], -1)
    var = np.sqrt(np.clip(img + 0.5, 0.5, None) / np.maximum(ep + 0.5, 0.5))
    a4 = tgt * var
    a3 = img * np.interp(di, bins, f3)[..., None]
    new_f = np.exp((1 - mix) * np.log(a3 + 0.5) + mix * np.log(a4 + 0.5)) - 0.5
    t = np.clip((xs - SEAM) / (BLEND_END - SEAM), 0, 1)
    ramp = (t * t * (3 - 2 * t))[..., None]
    new_f = np.where(wet[..., None], img + ramp * (new_f - img), img)
    new = top.copy()
    new[:, :, :3] = np.clip(np.floor(new_f + 0.5), 0, 255).astype(np.uint8)
    levels = []
    cur = new
    for L, b in enumerate(lv):
        h, wd = b.shape[:2]
        if L:
            im = Image.fromarray(np.ascontiguousarray(cur[:, :, [2, 1, 0]]))
            nxt = np.empty_like(b)
            nxt[:, :, :3] = np.asarray(im.resize((wd, h), Image.Resampling.BOX))[:, :, ::-1]
            cur = nxt
        wc = min(wd, (SEAM >> L) + (2 if L else 0))
        cur[:, :wc, :3] = b[:, :wc, :3]
        cur[:, :, 3] = b[:, :, 3]
        levels.append(cur.copy())
    for L, (a, b) in enumerate(zip(levels, lv)):
        wc = min(a.shape[1], SEAM >> L)
        assert np.array_equal(a[:, :wc], b[:, :wc]), f"west changed at mip {L}"
    outdata = data[:128] + b"".join(x.tobytes() for x in levels)
    assert len(outdata) == len(data)
    sha_dds = hashlib.sha256(outdata).hexdigest()
    if dds_only:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(outdata)
        sha = sha_dds
    else:
        sha = write_pack(base, out, {SEA_DDS: outdata})
    nb = new[:, :, :3].astype(float)
    bands = {}
    for lo, hi in [(0, 2), (2, 5), (5, 10), (10, 20), (20, 40), (40, 1e9)]:
        k = f"{lo}-{int(hi) if hi < 1e8 else 'inf'}"
        me = east & (d > lo) & (d <= hi); mw = west & (d > lo) & (d <= hi)
        bands[k] = dict(west_bgr=np.median(img[mw], 0).round(1).tolist(), a2c_bgr=np.median(img[me], 0).round(1).tolist(),
                        new_bgr=np.median(nb[me], 0).round(1).tolist())
    rep = dict(base=str(base), base_sha256=file_sha(base), mix=mix, dds_only=dds_only, sea_in=sha_in, sea_out=sha_dds,
               out=str(out), out_sha256=sha, east_bgr_by_distance=bands)
    log(json.dumps(bands))
    if report:
        Path(report).write_text(json.dumps(rep, indent=1))
    print(json.dumps(dict(out_sha256=sha, sea_out=sha_dds)))
    print("SEA_STEP_DONE")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--mix", type=float, default=1.0)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--dds", action="store_true")
    a = ap.parse_args()
    run(a.base, a.out, a.mix, a.report, a.dds)


if __name__ == "__main__":
    main()

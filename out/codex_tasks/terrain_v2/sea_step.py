"""terrain_v2 sea step: give the east sea vanilla's shallow-to-deep falloff on top of the accepted A2c colour.

usage: sea_step.py BASE.pack OUT [--report R.json] [--dds]
  OUT is a pack, or with --dds only the lf_sea_colour.dds delta (apply with mt1_seacolour/out/apply_delta.sh or
  look_common.write_pack at shot time; saves a whole 840 MB pack).

BASE must carry A2c (b48638d3; the post_beta assembly pins it). A2c keeps the coast colour near vanilla but stays flat
offshore (luma 18 at the coast, 13 beyond 10 hex). Vanilla main falls to about 25 % of its coast value in deep water,
and our own (unchanged) west sea has the same shape. This step multiplies each east water texel by
vanilla_ratio(d) / a2c_ratio(d), d = hex distance from land, so hue is kept and only depth darkening is added.
West columns (< 1016 >> mip level, +2 guard) stay byte-identical at every mip level; alpha is kept.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).parent))
from look_common import XMap, SEA_DDS, HR, HC, write_pack, file_sha, log
from mt_lib import Packs, dds_layout

SEAM, BLEND_END, EAST = 1016, 1096, 1400
# vanilla main lf_sea_colour luma by distance band (hex), measured by sea_measure.py (work/sea_measure.json)
VAN_D = np.array([1.0, 3.5, 7.5, 15.0, 30.0, 60.0])
VAN_L = np.array([20.05, 19.45, 17.31, 13.73, 8.51, 4.95])
A2C_SHA = "b48638d38244bb2f8a6d82bb9fcb63309eb4683e3a0baa8668fcfc8ec8c96490"


def luma(bgr):
    return 0.0722 * bgr[..., 0] + 0.7152 * bgr[..., 1] + 0.2126 * bgr[..., 2]


def levels_of(data):
    layout, kind = dds_layout(data, len(data))
    assert kind == "BGRA8", kind
    return [np.frombuffer(data, dt, int(np.prod(sh)), off).reshape(sh).copy() for off, dt, sh in layout]


def run(base, out, report=None, dds_only=False):
    log(f"read {base}")
    with Packs([str(base)]) as p:
        data = p.read(SEA_DDS.replace("\\", "/"))
    import hashlib
    sha_in = hashlib.sha256(data).hexdigest()
    if sha_in != A2C_SHA:
        log(f"warning: base sea is {sha_in[:8]}, not A2c {A2C_SHA[:8]}")
    lv = levels_of(data)
    top = lv[0]
    assert top.shape[:2] == (HR, HC), top.shape
    xm = XMap(base)
    w = xm.wet_px()[:8 * HR, :8 * HC]
    wet = w.reshape(HR, 8, HC, 8).mean((1, 3)) > 0.5
    d = ndimage.distance_transform_edt(wet)
    lum = luma(top[:, :, :3].astype(float))
    east = np.zeros_like(wet); east[:, EAST:] = True
    # A2c's own east profile per 1-hex bin, smoothed
    bins = np.arange(0, 121)
    sel = wet & east
    di = np.clip(np.floor(d[sel]).astype(int), 0, 120)
    s = np.bincount(di, lum[sel], 121); n = np.bincount(di, minlength=121)
    prof = np.where(n > 30, s / np.maximum(n, 1), np.nan)
    good = ~np.isnan(prof)
    prof = np.interp(bins, bins[good], prof[good])
    prof = ndimage.gaussian_filter1d(prof, 2.0, mode="nearest")
    a_ratio = prof / prof[1]
    v_ratio = np.interp(bins, VAN_D, VAN_L / VAN_L[0])
    fac_b = np.clip(v_ratio / a_ratio, 0.30, 1.0)
    fac = np.interp(d, bins, fac_b)
    xs = np.arange(HC)[None, :]
    t = np.clip((xs - SEAM) / (BLEND_END - SEAM), 0, 1)
    ramp = t * t * (3 - 2 * t)
    fac = np.where(wet, 1 - ramp * (1 - fac), 1.0)
    new = top.copy()
    new[:, :, :3] = np.clip(np.floor(top[:, :, :3] * fac[..., None] + 0.5), 0, 255).astype(np.uint8)
    levels = []
    cur = new
    for L, b in enumerate(lv):
        h, wd = b.shape[:2]
        if L:
            img = Image.fromarray(np.ascontiguousarray(cur[:, :, [2, 1, 0]]))
            nxt = np.empty_like(b)
            nxt[:, :, :3] = np.asarray(img.resize((wd, h), Image.Resampling.BOX))[:, :, ::-1]
            cur = nxt
        west = min(wd, (SEAM >> L) + (2 if L else 0))
        cur[:, :west, :3] = b[:, :west, :3]
        cur[:, :, 3] = b[:, :, 3]
        levels.append(cur.copy())
    for L, (a, b) in enumerate(zip(levels, lv)):
        west = min(a.shape[1], SEAM >> L)
        assert np.array_equal(a[:, :west], b[:, :west]), f"west changed at mip {L}"
    outdata = data[:128] + b"".join(x.tobytes() for x in levels)
    assert len(outdata) == len(data)
    sha_dds = hashlib.sha256(outdata).hexdigest()
    if dds_only:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(outdata)
        sha = sha_dds
    else:
        sha = write_pack(base, out, {SEA_DDS: outdata})
    nl = luma(new[:, :, :3].astype(float))
    bands = {}
    for lo, hi in [(0, 2), (2, 5), (5, 10), (10, 20), (20, 40), (40, 1e9)]:
        m = sel & (d > lo) & (d <= hi)
        bands[f"{lo}-{int(hi) if hi < 1e8 else 'inf'}"] = dict(a2c=round(float(lum[m].mean()), 2), a3=round(float(nl[m].mean()), 2))
    rep = dict(base=str(base), base_sha256=file_sha(base), dds_only=dds_only, sea_in=sha_in, sea_out=sha_dds, out=str(out), out_sha256=sha,
               east_luma_by_distance=bands, factor_by_hex=[round(float(x), 3) for x in fac_b[:81:5]])
    log(json.dumps(rep["east_luma_by_distance"]))
    if report:
        Path(report).write_text(json.dumps(rep, indent=1))
    print(json.dumps(dict(out_sha256=sha, sea_out=sha_dds)))
    print("SEA_STEP_DONE")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--dds", action="store_true", help="write only the sea DDS delta")
    a = ap.parse_args()
    run(a.base, a.out, a.report, a.dds)


if __name__ == "__main__":
    main()

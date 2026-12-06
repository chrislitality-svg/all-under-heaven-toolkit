#!/usr/bin/env python3
"""Offline hillshade + decal overlay for heights_derive_step: BASE (old heights, old decals) | CAND (new heights, new decals)
for 秦嶺, 太行, 天山, 長白 (render_v2 boxes and light), plus a vanilla Alps panel at the same px scale as reference.

usage: sheet_derive.py BASE.pack CAND.pack OUT_DIR [BASE_LABEL] [CAND_LABEL]
Overlay: mountain decal footprints (square, white = alpine, orange = atlantic, yellow = mediterranean, red = eastern_desert)
with a line along the model's ridge axis; road decals brown dots, river decals blue dots."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

R = Path(_AUH_ROOT + "")
sys.dont_write_bytecode = True
sys.path[:0] = [str(R / "out/codex_tasks/terrain_v2/heights"), str(R / "out/codex_tasks/terrain_v2"),
                str(R / "out/codex_tasks/mt0_baseline/out"), str(R / "tools"), str(R / "tools/mapcheck"),
                str(R / "out/build/east_geo_r6/tiles")]
import render_v2 as RV  # noqa: E402
import heights_derive_step as HD  # noqa: E402
from pack import Pack  # noqa: E402
from mt_lib import read_tiles  # noqa: E402

BOXES = {"01_秦嶺": RV.REGIONS["01_qinling_tongguan"], "02_太行": RV.REGIONS["02_jinshan_taihang"],
         "06_天山": RV.REGIONS["06_tianshan"], "07_長白": RV.REGIONS["07_changbai_korea"],
         "00_原版阿爾卑斯": (236, 364, 590, 668)}
COL = {"alpine_mountains": (255, 255, 255), "atlantic_mountains": (255, 140, 0), "mediterranean_mountains": (240, 220, 0),
       "eastern_desert_mountains": (220, 30, 30)}
FA = 1
from PIL import ImageFont
FONT = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 24)


def load(pk):
    p = Pack(str(pk))
    raw = p.read(p.get(HD.CL.M_HQ))
    H = np.frombuffer(raw, np.uint16, HD.H_PX * HD.W_PX, 128).reshape(HD.H_PX, HD.W_PX)
    tl = read_tiles(p.read(p.get(HD.CL.M_TILES)))
    return H, tl


def panel(H, tl, box, title):
    c0, c1, r0, r1 = box
    y0, y1, x0, x1 = (RV.ROWS - r1) * 8, (RV.ROWS - r0) * 8, c0 * 8, c1 * 8
    img = Image.fromarray(RV.shade(RV.down(H[y0:y1, x0:x1], FA), FA))
    d = ImageDraw.Draw(img)
    rec = tl.records
    names = tl.names
    import tiles as T
    K = np.array([HD.FIT.get(n) or (T.tile_size(n) or 0) for n in names])[rec["s"]]
    fam = np.array([n.split("\\")[3] if n.count("\\") > 3 else "" for n in names])[rec["s"]]
    r = (rec["pos"] >> 16).astype(int)
    c = (rec["pos"] & 65535).astype(int)
    s = 4 / FA
    inb = (r * 4 + K * 4 > y0) & (r * 4 < y1) & (c * 4 + K * 4 > x0) & (c * 4 < x1) & (rec["a"] == 7)
    for i in np.flatnonzero(inb & np.isin(fam, ("roads", "roads_climate", "river"))):
        cx, cy = (c[i] * 4 + K[i] * 2 - x0) / FA, (r[i] * 4 + K[i] * 2 - y0) / FA
        col = (110, 70, 30) if fam[i].startswith("roads") else (40, 90, 220)
        d.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=col)
    n_m = 0
    for i in np.flatnonzero(inb & np.char.endswith(fam.astype(str), "_mountains")):
        n_m += 1
        X0, Y0 = (c[i] * 4 - x0) / FA, (r[i] * 4 - y0) / FA
        L = K[i] * s
        col = COL.get(fam[i], (0, 255, 0))
        d.rectangle([X0, Y0, X0 + L, Y0 + L], outline=col, width=2)
        ax = HD.model_axis(names[rec["s"][i]])
        cx, cy = X0 + L / 2, Y0 + L / 2
        if ax is None:
            d.ellipse([cx - L / 4, cy - L / 4, cx + L / 4, cy + L / 4], outline=col, width=2)
        else:
            a = np.radians(ax + (90 if rec["f"][i] in (32, 128) else 0))
            dx, dy = np.cos(a) * L * 0.4, np.sin(a) * L * 0.4
            d.line([cx - dx, cy - dy, cx + dx, cy + dy], fill=col, width=3)
    t = f"{title}  山體貼花 {n_m}"
    d.rectangle([0, 0, 26 * len(t) + 10, 34], fill=(255, 255, 255))
    d.text((6, 4), t, fill=(150, 0, 0), font=FONT)
    return img


def main():
    base, cand, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    lb = sys.argv[4] if len(sys.argv) > 4 else "舊 52199c7c"
    lc = sys.argv[5] if len(sys.argv) > 5 else "新（step D）"
    out.mkdir(parents=True, exist_ok=True)
    Hb, tb = load(base)
    Hc, tc = load(cand)
    tiles = []
    for key, box in BOXES.items():
        if key.startswith("00"):
            im = panel(Hb, tb, box, "原版阿爾卑斯（同比例參照）")
            im.save(out / f"{key}.png")
            continue
        A = panel(Hb, tb, box, f"{key[3:]} {lb}")
        B = panel(Hc, tc, box, f"{key[3:]} {lc}")
        im = Image.new("RGB", (A.width + B.width + 10, A.height), "white")
        im.paste(A, (0, 0))
        im.paste(B, (A.width + 10, 0))
        im.save(out / f"{key}.png")
        tiles.append(im)
    # one contact sheet (scaled to 2400 px wide)
    W = 2400
    ims = [im.resize((W, int(im.height * W / im.width))) for im in tiles]
    sheet = Image.new("RGB", (W, sum(i.height for i in ims) + 10 * len(ims)), "white")
    y = 0
    for im in ims:
        sheet.paste(im, (0, y))
        y += im.height + 10
    sheet.save(out / "sheet_4ranges.png")
    print("SHEET_DONE", out)


if __name__ == "__main__":
    main()

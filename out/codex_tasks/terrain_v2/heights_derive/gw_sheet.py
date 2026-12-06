#!/usr/bin/env python3
"""長城 river crossings, before / after the r4 cut: hillshade, water mask (blue), wall pieces (lines), beacons (dots).
usage: gw_sheet.py BEFORE.pack AFTER.pack OUT.png [col0,col1,row0,row1 ...]"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, _AUH_ROOT + "/out/codex_tasks/terrain_v2")
import heights_derive_step_r4 as HD
import reground_beta as RB
import markers as MK
from pack import Pack
from mt_lib import Packs, Campaign
bef, aft, out = sys.argv[1:4]
boxes = [tuple(int(v) for v in b.split(",")) for b in sys.argv[4:]] or [(1555, 1590, 490, 522), (1395, 1430, 495, 518)]
FONT = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 22)
S = 3   # screen px per height px / 4 ... per tile: 4 px x S


def load(pk):
    p = Pack(pk)
    H = RB.heights(p)
    with Packs((HD.Path(pk), HD.CL.EAST_PACK)) as q:
        mask = HD.gw_water_mask(p.read(p.get(HD.CL.M_TILES)), Campaign(q, "xiyu_attila_map"), H)
    _, rec, models = MK.decode(p.read(p.get(HD.PM)))
    gw = [(s.lower(), rec["m"][i]) for _, s, idx in models if "xiyu_gw" in s.lower() for i in idx]
    return H, mask, gw


data = [load(bef), load(aft)]
panels = []
for bi, (c0, c1, r0, r1) in enumerate(boxes):
    ty0, ty1, tx0, tx1 = 1760 - 2 * r1, 1760 - 2 * r0, 2 * c0, 2 * c1
    row = []
    for k, (H, mask, gw) in enumerate(data):
        h = H[ty0 * 4:ty1 * 4, tx0 * 4:tx1 * 4].astype(float)
        gy, gx = np.gradient(h)
        shade = np.clip(0.55 + (gx - gy) / 1200.0, 0, 1)
        rgb = np.dstack([shade * 235, shade * 228, shade * 210])
        wm = mask[ty0:ty1, tx0:tx1].repeat(4, 0).repeat(4, 1)
        rgb[wm] = rgb[wm] * 0.45 + np.array([40, 110, 230]) * 0.55
        im = Image.fromarray(rgb.astype(np.uint8)).resize((h.shape[1] * S, h.shape[0] * S), Image.NEAREST)
        dr = ImageDraw.Draw(im)
        tp = lambda x, z: ((x * HD.GW_KX - tx0) * 4 * S, ((HD.GW_R0 - z * HD.GW_KZ) - ty0) * 4 * S)  # noqa: E731
        for s, mm in gw:
            pts = HD.gw_samples(s, mm)
            cx, cy = tp(*pts[len(pts) // 2])
            if not (0 <= cx < im.width and 0 <= cy < im.height):
                continue
            wet = any(HD.gw_on(mask, x, z) for x, z in pts)
            if "_wall_" in s:
                dr.line([tp(*pts[0]), tp(*pts[-1])], fill=(220, 30, 30) if wet else (240, 140, 20), width=9)
            else:
                col = (220, 30, 30) if wet else (250, 230, 40)
                dr.ellipse([cx - 9, cy - 9, cx + 9, cy + 9], fill=col, outline=(0, 0, 0), width=2)
        nm = "黃河" if bi == 0 else "河西"
        title = f"{nm} 長城 {'舊（d9c，r3）' if k == 0 else '新（r4：河上切段＋岸邊烽燧）'}  紅 = 落在水上，黃點 = 烽燧"
        dr.rectangle([0, 0, im.width, 34], fill=(255, 255, 255))
        dr.text((8, 5), title, font=FONT, fill=(140, 0, 0))
        row.append(im)
    panels.append(row)
W = sum(im.width for im in panels[0]) + 10
Ht = sum(r[0].height for r in panels) + 10 * len(panels)
sheet = Image.new("RGB", (W, Ht), (255, 255, 255))
y = 0
for row in panels:
    x = 0
    for im in row:
        sheet.paste(im, (x, y))
        x += im.width + 10
    y += row[0].height + 10
sheet.save(out)
print("GW_SHEET", out, sheet.size)

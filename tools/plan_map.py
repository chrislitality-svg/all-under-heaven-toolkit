#!/usr/bin/env python3
"""Draw the 'extend Attila eastward' blueprint: canvas growth + longitude band.

Longitude calibration is approximate (Gibraltar..Levant ~28 px/deg), good enough
to show *how much* canvas and *how many* hex columns an eastward extension needs.
City positions are deliberately NOT plotted - they depend on terrain art.
"""
import os
from PIL import Image, ImageDraw, ImageFont

SRC = 'out/main_attila_map/main_attila_map.png'
OUT = 'out/plan_east.png'
W0, H0 = 2400, 1702
EXT = 360
PX_PER_DEG = 28.0
LON0_PX = 216.0
LON0 = -5.6

FONTS = ['/System/Library/Fonts/Hiragino Sans GB.ttc',
         '/System/Library/Fonts/STHeiti Medium.ttc']


def font(sz):
    for f in FONTS:
        if os.path.exists(f):
            try:
                return ImageFont.truetype(f, sz)
            except Exception:
                continue
    return ImageFont.load_default()


px = lambda lon: LON0_PX + (lon - LON0) * PX_PER_DEG
lon = lambda x: LON0 + (x - LON0_PX) / PX_PER_DEG

canvas = Image.new('RGB', (W0 + EXT, H0), (206, 191, 168))
canvas.paste(Image.open(SRC).convert('RGB'), (0, 0))
d = ImageDraw.Draw(canvas, 'RGBA')

# hatching for the new band
for k in range(-H0, EXT + H0, 16):
    d.line([(W0 + k, 0), (W0 + k - H0, H0)], fill=(120, 95, 60, 34), width=2)

# longitude grid
for L in range(-10, 100, 10):
    x = px(L)
    if not (0 <= x <= W0 + EXT):
        continue
    new = x > W0
    d.line([(x, 0), (x, H0)], fill=(150, 60, 25, 120) if new else (80, 60, 40, 34),
           width=2 if new else 1)
    d.text((x + 4, 8), f'{L}°E', font=font(21),
           fill=(140, 45, 20, 255) if new else (70, 50, 35, 140))

# vanilla east wall
d.line([(W0 - 2, 0), (W0 - 2, H0)], fill=(185, 25, 25, 235), width=5)
d.text((W0 - 330, 18), '原版东界 ≈ 72°E', font=font(30), fill=(165, 25, 25, 255))

# legend inside the band
lines = ['新增画幅（示意）', '', '花剌子模', '粟特 · 撒马尔罕', '大宛 · 费尔干纳',
         '巴克特里亚 · 大夏', '七河 · 怛罗斯', '疏勒 · 喀什', '于阗 · 和田',
         '龟兹 · 库车', '楼兰 · 鄯善', '高昌 · 吐鲁番', '河西 · 敦煌']
y = 120
d.text((W0 + 18, y), lines[0], font=font(26), fill=(120, 30, 15, 255))
y += 44
for s in lines[2:]:
    d.text((W0 + 22, y), '· ' + s, font=font(23), fill=(95, 45, 25, 235))
    y += 34

foot = (f'红/紫线右侧 = 需新增 {EXT}px 画幅（+{100*EXT/W0:.0f}%）  |  '
        f'战役格 1016×720 → 1168×720（+109,440 格，+15%）  |  '
        f'经度按 28px/° 估算，仅示意')
d.rectangle([0, H0 - 60, W0 + EXT, H0], fill=(28, 22, 16, 220))
d.text((16, H0 - 46), foot, font=font(23), fill=(238, 228, 208, 255))

canvas.save(OUT)
print('wrote', OUT, canvas.size, f'| east edge {lon(W0):.1f}E -> {lon(W0+EXT):.1f}E')

"""North-up cartography for the two plan sheets."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from inputs import cut, inside

INK = '#263632'
PAPER = '#faf6ec'
WATER = (185, 213, 222)
RING = (29, 108, 97)
OLD_WOOD = (145, 167, 111)
HIST = '#9e3e32'
NEAREST = '#344b86'
GAP = '#d58f22'
FORD = '#167e9b'
OLD_ROAD = '#918b79'
REGION_COLORS = [
    (233, 223, 190), (220, 224, 186), (223, 216, 204), (224, 230, 201),
    (219, 228, 222), (231, 226, 193), (224, 215, 190), (230, 212, 198),
    (216, 225, 197), (222, 217, 227), (236, 223, 207), (213, 224, 218),
]


def find_font(name):
    paths = (name, '/System/Library/Fonts/STHeiti Medium.ttc',
             '/System/Library/Fonts/Supplemental/Songti.ttc',
             '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')
    for path in paths:
        if path and Path(path).is_file():
            return str(path)
    raise SystemExit('請用 --font 指定已安裝的中文 TTF、TTC 或 OTF 字型。')


def rectangles_intersect(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def render_map(dest, box, g, towns, edges, belts, after, gaps, fords, width, font_path, label):
    x0, x1, y0, y1 = box
    k = width
    head, margin, legend_width = 110, 36, 330
    map_w, map_h = (x1 - x0) * k, (y1 - y0) * k
    xoff, yoff = margin, head
    panel_x = margin + map_w + 30
    img = Image.new('RGB', (panel_x + legend_width + margin, head + map_h + 64), PAPER)
    d = ImageDraw.Draw(img)

    def font(size):
        return ImageFont.truetype(font_path, size)

    f_title, f_head, f_main, f_small = map(font, (43, 28, 20, 17))
    f_town = font(22 if k >= 6 else 21)
    f_tiny = font(15)
    d.text((margin, 22), f'天下大同 · {label}道路與森林', font=f_title, fill=INK)
    d.text((margin + 2, 77), '城際道路與森林分隔規劃圖', font=f_small, fill='#526760')
    d.line((panel_x, 81, panel_x + legend_width, 81), fill='#9aab9d', width=1)
    d.text((panel_x, 32), '北 ↑', font=f_head, fill=INK)

    cells = cut(box)
    cls = g['cls'][cells]
    reg = g['reg'][cells]
    land = g['land'][cells] & ~np.isin(cls, [9, 12])
    keep = belts[cells] == 2
    added = belts[cells] == 1
    palette = np.array(REGION_COLORS, dtype=np.uint8)
    base = palette[(reg * 127 + (reg // 9) * 83) % len(palette)]
    base[~land] = WATER
    base[keep & land] = ((2 * base[keep & land].astype(int) + (246, 238, 207)) // 3).astype(np.uint8)
    walls = np.isin(cls, [1, 6, 11]) & land
    base[walls] = (168, 151, 134)
    base[(cls == 10) & land] = (120, 164, 180)
    existing = ((np.isin(cls, [2, 3, 5]) & ~keep) | (after[cells] & ~added)) & land & ~walls
    base[existing] = ((base[existing].astype(int) + 3 * np.array(OLD_WOOD)) // 4).astype(np.uint8)
    base[added] = RING
    border = np.zeros(land.shape, dtype=bool)
    border[:, 1:] |= land[:, 1:] & land[:, :-1] & (reg[:, 1:] != reg[:, :-1])
    border[1:] |= land[1:] & land[:-1] & (reg[1:] != reg[:-1])
    raster = Image.fromarray(base[::-1]).resize((map_w, map_h), Image.Resampling.NEAREST)
    img.paste(raster, (xoff, yoff))
    d = ImageDraw.Draw(img)

    def XY(p):
        x, y = p
        return xoff + k * (x - x0 + .5), yoff + k * (y1 - y - .5)

    # Affine raster edges, faint only on otherwise clear land.
    for by, bx in zip(*np.where((border & ~existing & ~added & ~walls))):
        x, y = XY((bx + x0, by + y0))
        d.point((x, y), fill='#b7a98d')
    for by, bx in zip(*np.where(g['old'][cells] & land)):
        x, y = XY((bx + x0, by + y0))
        r = 1 if k <= 5 else 1.5
        d.ellipse((x - r, y - r, x + r, y + r), fill=OLD_ROAD)

    # A transparent drawing surface clips roads cleanly at the figure boundary.
    layer = Image.new('RGBA', (map_w, map_h))
    ld = ImageDraw.Draw(layer)
    for e in sorted(edges, key=lambda e: e.kind == 'historical'):
        if not any(inside(p, box) for p in e.path):
            continue
        pts = [(x - xoff, y - yoff) for x, y in map(XY, e.path)]
        c = HIST if e.kind == 'historical' else NEAREST
        road_width = 4 if k >= 6 else 3
        ld.line(pts, fill='#fff9e4', width=road_width + 3, joint='curve')
        ld.line(pts, fill=c, width=road_width, joint='curve')
    img.paste(layer, (xoff, yoff), layer)
    d = ImageDraw.Draw(img)

    for p, _, _ in gaps:
        if inside(p, box):
            x, y = XY(p)
            r = 5 if k >= 6 else 3
            d.polygon([(x, y - r), (x + r, y), (x, y + r), (x - r, y)],
                      fill='#fff6db', outline=GAP, width=2 if r >= 5 else 1)
    for p in {p for e in edges for p in e.fords}:
        if inside(p, box):
            x, y = XY(p)
            r = 5 if k >= 6 else 4
            d.rectangle((x - r, y - r, x + r, y + r), fill='#effcff', outline=FORD, width=2)
    if k >= 6:
        for p, name in sorted(fords.items()):
            if name in ('采石渡', '京口渡') and p == min(q for q in fords if fords[q] == name) and inside(p, box):
                x, y = XY(p)
                d.text((x - 6, y - 15), name, font=f_tiny, fill='#155773', anchor='rs',
                       stroke_width=2, stroke_fill=PAPER)

    visible = [t for t in towns if inside(t.pos, box)]
    busy = {i for e in edges for i in (e.a, e.b)}
    degrees = {t.pos: i in busy for i, t in enumerate(towns)}
    dots = {t.pos: XY(t.pos) for t in visible}
    occupied = [(x - 8, y - 8, x + 8, y + 8) for x, y in dots.values()]
    for t in sorted(visible, key=lambda t: (-t.pos[1], t.key)):
        x, y = dots[t.pos]
        r = 5 if k >= 6 else 4
        d.ellipse((x - r - 1, y - r - 1, x + r + 1, y + r + 1), fill='#fdf6e2')
        d.ellipse((x - r, y - r, x + r, y + r), fill=INK if degrees[t.pos] else PAPER, outline=INK, width=2)
        text_w = d.textlength(t.name, font=f_town)
        spots = [(x + 8, y - 13), (x - text_w - 9, y - 13),
                 (x + 8, y + 6), (x - text_w - 9, y + 6),
                 (x - text_w / 2, y - 31), (x - text_w / 2, y + 9)]
        for dx, dy in ((16, -24), (16, 14), (-16, -24), (-16, 14), (24, -32), (24, 20)):
            spots.append((x + dx - (text_w if dx < 0 else 0), y + dy))

        def bbox(p):
            u, v = p
            return (u - 2, v - 2, u + text_w + 2, v + 23)

        def label_cost(p):
            a, b, c, e = bbox(p)
            outside = a < xoff or c > xoff + map_w or b < yoff or e > yoff + map_h
            return 1000 * outside + sum(rectangles_intersect(bbox(p), r) for r in occupied)

        at = min(spots, key=label_cost)
        occupied.append(bbox(at))
        if abs(at[0] - x) > 20 and abs(at[1] - y) > 18:
            d.line((x, y, min(max(x, at[0]), at[0] + text_w), at[1] + 12), fill='#867b67')
        d.text(at, t.name, font=f_town, fill='#263632', stroke_width=2, stroke_fill='#fbf6df')

    d.rectangle((xoff - 1, yoff - 1, xoff + map_w, yoff + map_h), outline='#81948a', width=1)
    d.text((margin, yoff + map_h + 20),
           f'六角格　欄 {x0}–{x1 - 1}　列 {y0}–{y1 - 1}　　北在上', font=f_small, fill='#526760')
    d.text((panel_x, yoff + 9), '圖例', font=f_head, fill=INK)
    legend = [
        (HIST, '史路', '395–450 年有記載的在用陸路'),
        (NEAREST, '鄰城路', '相對鄰域或合規補連'),
        (OLD_ROAD, '現有道路', 'v20e，灰點供對照'),
        (RING, '新增森林', '城外林圈與連接兩圈的林帶'),
        (OLD_WOOD, '現有林地', '既有林木與分隔層林地'),
        (GAP, '穿林缺口', '沿保留道路開出林帶通道'),
        (FORD, '既有渡口', '僅標所選道路使用的渡口格'),
        ('#e6dcc4', '地區底色', '淺色區塊區分各地區'),
        (INK, '城池', '空心點表示缺少東部陸路'),
    ]
    for i, (c, name, desc) in enumerate(legend):
        ty = yoff + 65 + i * 74
        if name in ('史路', '鄰城路'):
            d.line((panel_x + 2, ty + 13, panel_x + 29, ty + 13), fill=c, width=5)
        elif name == '現有道路':
            for dx in (3, 12, 21, 30):
                d.ellipse((panel_x + dx, ty + 11, panel_x + dx + 3, ty + 14), fill=c)
        elif name == '穿林缺口':
            x = panel_x + 15
            d.polygon([(x, ty + 4), (x + 8, ty + 12), (x, ty + 20), (x - 8, ty + 12)],
                      fill='#fff6db', outline=c, width=2)
        elif name == '既有渡口':
            d.rectangle((panel_x + 7, ty + 5, panel_x + 23, ty + 21), fill='#effcff', outline=c, width=2)
        elif name == '城池':
            d.ellipse((panel_x + 8, ty + 5, panel_x + 22, ty + 19), fill=c)
        else:
            d.rounded_rectangle((panel_x + 2, ty + 4, panel_x + 30, ty + 23), radius=3, fill=c)
        d.text((panel_x + 43, ty), name, font=f_main, fill=INK)
        d.text((panel_x + 43, ty + 27), desc, font=f_small, fill='#526760')
    scale_y = yoff + 762
    d.line((panel_x + 12, scale_y, panel_x + 12 + 10 * k, scale_y), fill=INK, width=2)
    for x in (panel_x + 12, panel_x + 12 + 10 * k):
        d.line((x, scale_y - 5, x, scale_y + 5), fill=INK, width=2)
    d.text((panel_x + 24 + 10 * k, scale_y - 11), '10 欄', font=f_small, fill=INK)
    img.save(dest, optimize=True)

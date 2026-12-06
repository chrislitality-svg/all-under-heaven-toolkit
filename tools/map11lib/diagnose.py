# Vendored 11-25 into tools/map11lib from out/codex_tasks/f24_shore_aa/out/diagnose.py
"""Compare shipped geometry, water levels, and land materials without a game run."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[1])  # repo root
import argparse
from pathlib import Path
import sys
import shutil

from PIL import Image, ImageDraw, ImageFont

HERE = Path(_AUH_ROOT + '/out/codex_tasks/f24_shore_aa/out')
LIB = Path(__file__).resolve().parent
TASKS = HERE.parents[1]
sys.path.insert(0, str(LIB))
from terrain_34u import Terrain, T, TX, bounds, cover, grid, native_water, np, ndi, section
from coast_and_pilot import yellow_sections
from water_grid import CONTENT
from render_34u import colour

CAPS = CONTENT.parents[1] / "w21/caps"
FONT = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"
PAIRS = {
    "hh_mouth": (1662, 1722, 447, 513),
    "cj_mouth": (1689, 1745, 362, 421),
    "hh_baima": (1601, 1668, 413, 479),
}

def font(size):
    return ImageFont.truetype(FONT, size)

def shot(spot, turn=0, side="ours"):
    return Image.open(CAPS / f"m8d_p34u_{spot}_c_h{turn}_{side}.png").convert("RGB")

def atlas(t, box):
    h = section(t.height, box)
    low = section(t.low, box, 2)
    yy, xx = np.indices(h.shape, dtype=float)
    low_bilinear = ndi.map_coordinates(
        low.astype(float), ((yy-.5)/2, (xx-.5)/2), order=1, mode="nearest")
    s = [t.sample_surface(box, mip) for mip in range(5)]
    wet = h < s[0]
    material = cover(t, box, 6)
    material = np.where(material>=0, material, cover(t, box, 1))
    pal = np.array([colour(T.folder(name)) for name in t.names], np.uint8)
    mat = pal[t.records["s"][np.maximum(0, material)]]
    mat = mat.repeat(4, axis=0).repeat(4, axis=1).astype(float)
    diff = h.astype(float) - s[0]
    gray = np.clip(diff / 29, -36, 36)
    mat += gray[:, :, None]
    mat = mat.clip(0,255).astype(np.uint8)
    deep = np.clip(-diff/20, 0, 120)
    mat[wet] = np.stack([40-deep*.2, 138-deep*.6, 175-deep*.6], axis=-1)[wet]
    # Level shifts are blue; underlying ground changes are orange.
    lod = np.where(wet[...,None],[22,70,95],[101,110,78]).astype(np.uint8)
    lost = np.any(np.stack([h>=p for p in s[1:]]), axis=0)&wet
    gain = np.any(np.stack([h<p for p in s[1:]]), axis=0)&~wet
    lod[lost] = [63,177,242]
    lod[gain] = [223,65,99]
    low_diff = wet != (low_bilinear < s[0])
    lod[low_diff & ~lost & ~gain] = [240,172,53]
    return [Image.fromarray(mat), Image.fromarray(lod)]

def tick(im, box):
    out = Image.new("RGB", (im.width+22,im.height+22), "#182124")
    out.paste(im, (22,22))
    d = ImageDraw.Draw(out)
    c0,c1,r0,r1 = box
    for c in range(c0+(-c0)%5, c1, 5):
        d.text((22+(c-c0)*8,2),str(c),font=font(10))
        d.line((22+(c-c0)*8,19,22+(c-c0)*8,24),fill="white")
    for r in range(r0+(-r0)%5, r1, 5):
        d.text((2,18+(r1-r)*8),str(r),font=font(10))
        d.line((19,22+(r1-r)*8,24,22+(r1-r)*8),fill="white")
    return out

def register_output(output):
    t = Terrain(CONTENT / "v12_look34u")
    for spot, box in PAIRS.items():
        images = atlas(t, box)
        ims = [tick(im,box) for im in images]
        sheet = Image.new("RGB", (max(ims[0].width+ims[1].width,1280),
                                  720+ims[0].height+27), "#182124")
        sheet.paste(shot(spot,int(spot=="hh_baima")), (0,0))
        sheet.paste(ims[0], (0,747))
        sheet.paste(ims[1], (ims[0].width,747))
        d = ImageDraw.Draw(sheet)
        d.text((22,722),"实包俯视 · 海面与 HQ 高度交界",font=font(16))
        d.text((ims[0].width+22,722),"蓝/粉：粗海面 mip 退/进水　金：LQ 差异",font=font(16))
        sheet.save(output / f"{spot}_baseline.png")
    stations, route = yellow_sections()
    print("F23 route station to map coordinates")
    for s in (0,20,25,30,35,40,45,50,60,70,80,90,100,stations[-1]):
        print(f"{s:6.2f}", (np.interp(s, stations, route[:,0])-4)/8,
              880-np.interp(s, stations, route[:,1])/8)
    print("Packed shape", t.height.shape, t.low.shape, [s.shape for s in t.surface])
    for e in t.pack.entries:
        name = e["name"].lower()
        if name.startswith(TX) and ("water" in name or "sea" in name or "foam" in name):
            print("WATER_ASSET",e["name"],e["size"])

def annotate(output):
    im = shot("hh_baima",1)
    ref = shot("hh_baima",1,"van")
    sheet = Image.new("RGB",(1280,1593),"#172127")
    d = ImageDraw.Draw(sheet)
    d.text((20,13),"白馬津｜look34u 原机位 h1、缩放 0.8",font=font(25))
    sheet.paste(im,(0,50))
    sheet.paste(ref,(0,863))
    d.rectangle((530,406,751,588),outline=(249,180,53),width=3)
    d.line([(671,522),(641,474),(601,445),(572,414),(546,390)],fill=(254,214,110),width=3)
    d.polygon([(546,390),(551,408),(563,397)],fill=(254,214,110))
    d.text((761,469),"黄河主干",font=font(20),fill=(255,231,150),stroke_width=2,stroke_fill="#172127")
    d.text((761,499),"往画面左上方流向渤海",font=font(17),fill="white",stroke_width=2,stroke_fill="#172127")
    d.line([(751,490),(708,486),(664,487)],fill=(254,214,110),width=2)
    d.text((20,784),"框内深色水带是黄河在白马津的主干。红线是地图边界。",font=font(20))
    d.text((20,816),"下图为同方向、同缩放的原版尼罗河。黄河岸边坡肩与林影压低了近岸水面的对比。",font=font(20))
    sheet.save(output/"白馬津_黃河主幹與尼羅河.png")
    shutil.copy2(CAPS/"m8d_p34u_hh_baima_c_h1_ours.png",output/"白馬津_look34u_h1_原幀.png")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--annotate-only", action="store_true")
    a=p.parse_args()
    if not a.annotate_only:
        register_output(a.output)
    annotate(a.output)

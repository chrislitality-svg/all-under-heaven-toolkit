# Vendored 11-25 into tools/map11lib from out/codex_tasks/f21_shallow_water/out/probe.py
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[1])  # repo root
from pathlib import Path
import struct
import sys

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

HERE = Path(_AUH_ROOT + '/out/codex_tasks/f21_shallow_water/out')
LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))
from water_grid import ROOT, R6, Terrain, TX

BASE = HERE.parents[1] / 'f18_road_decals/out/v12_look34r'
VAN = ROOT / 'out/build/east_probe/vanilla/terrain/campaigns/main_attila_map'


def level0(path, dtype='<u2', offset=0):
    with path.open('rb') as f:
        f.seek(offset)
        head = f.read(128)
    h, w = struct.unpack_from('<II', head, 12)
    return np.memmap(path, dtype, 'r', offset+128, (h,w))


def crop_atlas(tag,h,s,box, top, colour):
    x0,x1,y0,y1=box
    cx=np.arange(x0,x1)*8+4
    cy=(top-np.arange(y1,y0,-1))*8+4
    height=h[np.ix_(cy,cx)]
    surface=s[np.ix_(cy//2,cx//2)].astype(np.float32)*4
    depth=np.maximum(surface,6732)-height
    pts=[(0,[134,220,213]),(700,[72,153,161]),(1600,[37,89,112]),(5000,[13,37,57]),(10000,[7,17,37])]
    water=np.stack([np.interp(depth,[item[0] for item in pts],[item[1][k] for item in pts]) for k in range(3)],axis=-1)
    ground=np.stack([np.interp(height,[surface.max(),30000,60000],c) for c in ([195,97,220],[174,100,216],[132,64,210])],axis=-1)
    img=Image.fromarray(np.where((depth>0)[...,None],water,ground).astype(np.uint8)).resize(((x1-x0)*2,(y1-y0)*2), Image.Resampling.NEAREST)
    d=ImageDraw.Draw(img)
    for x in range(-(-x0//5)*5,x1,5):
        px=(x-x0)*2
        d.line((px,0,px,img.height),fill=(84,84,84),width=1)
        if x%10==0: d.text((px+1,2),str(x), fill='white')
    for y in range(-(-y0//5)*5,y1,5):
        py=(y1-y)*2
        d.line((0,py,img.width,py),fill=(84,84,84),width=1)
        if y%10==0: d.text((2,py),str(y),fill='white')
    img.save(HERE/f'atlas_{tag}.png')
    ch=colour.view('u1').reshape(*colour.shape,4)
    if not (depth>0).any():
        print(tag, "no water", "sea minmax", surface.min(), surface.max(), "height minmax", height.min(), height.max()); return

    print(tag, 'sea',np.percentile(surface[depth>0],[0,25,50,75,100]), 'tint BGRA min max mean', ch[cy[:,None]//8,cx//8][depth>0].min(0),ch[cy[:,None]//8,cx//8][depth>0].max(0),ch[cy[:,None]//8,cx//8][depth>0].mean(0))


if __name__ == '__main__':
    east=Terrain(BASE)
    for tag,box in {'nile':(500,590,325,410),'venice':(296,410,555,630),'danube':(465,585,550,641)}.items():
        crop_atlas(tag,level0(VAN/'lf_height_map.dds'),level0(VAN/'lf_sea_height_map.dds'),box,720,level0(VAN/'lf_sea_colour.dds','<u4'))
    for tag,box in {'east':(1650,1860,340,558),'west_east':(1016,1350,0,250)}.items():
        color=level0(east.path,'<u4',east.pack.get(TX+'lf_sea_colour.dds')['offset'])
        crop_atlas(tag,east.height,east.surface[0],box,880,color)
    for name in ('cj_mouth_c','hh_mouth_c'):
        p=ROOT/f'out/share/0.9/check1b_look34p/{name}.jpg'
        im=Image.open(p); im.thumbnail((1000,650)); im.save(HERE/f'{name}_reference.jpg')
    p=Path('~/Desktop/埃及_純原版對照/egypt_hh_mouth_retail_vs_ours.jpg').expanduser()
    if p.is_file():
        im=Image.open(p); im.thumbnail((1050,750)); im.save(HERE/'pure_retail_reference.jpg')

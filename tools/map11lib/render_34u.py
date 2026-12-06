# Vendored 11-25 into tools/map11lib from out/codex_tasks/f23_huanghe_banks/out/render_34u.py
"""Render source heights, tile families and tree positions at one map scale."""
import argparse
from math import sin, radians
from pathlib import Path
import tempfile

from PIL import Image, ImageDraw
from assemble_34u import read_trees, trees
from terrain_34u import HERE,T,TIANSHAN,Terrain,WL,bounds,cover,ndi,np,section
from measure import Retail,colour_for,plane
from preview import font,oblique

SITES=(
    ('Mengjin Ford',(1577,1621,421,453),'Nile valley',(530,574,164,196)),
    ('Baima Ford',(1609,1653,430,462),'Nile valley',(530,574,164,196)),
    ('Yellow River mouth',(1663,1707,460,492),'Nile delta',(519,563,190,222)),
    ('Yangtze mouth',(1698,1742,375,407),'Nile delta',(519,563,190,222)),
)
GROUND={
    'sand_01':(201,172,116),'sand_02':(217,190,132),'sand_03':(187,168,115),
    'sand_04':(202,185,130),'sand':(191,167,115),'grass_03':(120,139,79),
    'grass_04':(108,130,73),'grass':(104,125,77),'farmland':(146,155,104),
    'mud':(141,126,93),'sea':(151,143,114),'rock':(134,130,120),'swamp':(92,115,77),
}


def colour(name):
    if name in GROUND:
        return GROUND[name]
    return GROUND.get(name.split('_')[0], (128,133,96))


def tree_positions(t,work):
    if isinstance(t,Retail):
        from probe import VAN
        head, models=trees.read(VAN.parents[2]/'campaign_maps/main_attila_map/display/trees/trees.campaign_tree_list')
    else:
        head,models=read_trees(t,work)
    data=np.concatenate([r for _,r in models])
    h,w=t.height.shape
    return (np.clip((data['x']/head[2]*w).astype(int),0,w-1),
            np.clip(((1-data['z']/head[3])*h).astype(int),0,h-1))


def retail_cover(t,box,layer):
    c0,c1,r0,r1=box
    y0,y1,x0,x1=(720-r1)*2,(720-r0)*2,c0*2,c1*2
    yy,xx=T.rc(t.records)
    sizes=np.array([T.tile_size(n) or 1 for n in t.names])[t.records['s']]
    ids=np.flatnonzero((t.records['a']==layer)&(yy<y1)&(xx<x1)&(yy+sizes>y0)&(xx+sizes>x0))
    out=np.full((y1-y0,x1-x0),-1,int)
    for i in ids[np.argsort(-sizes[ids],kind='stable')]:
        y,x,k=yy[i]-y0,xx[i]-x0,sizes[i]
        out[max(0,y):y+k,max(0,x):x+k]=i
    return out


def scene(t,box,coords):
    retail=isinstance(t,Retail)
    y0,y1,x0,x1=bounds(box)
    if retail:
        y0,y1=(y0-160*8,y1-160*8)
    h=t.height[y0:y1,x0:x1].astype(np.float32)
    surface=plane(t.surface[0],(y0,y1,x0,x1))
    if retail:
        # Stock has an inland local Nile plane and a separate coastal sea floor.
        surface=np.maximum(surface,WL)
    wet=h<surface
    if retail:
        assert .01 < wet.mean() < .9, (box, float(wet.mean()))
    depth=np.where(wet,surface-h,0)
    z=np.where(wet,surface,h)
    get=retail_cover if retail else cover
    low,high=get(t,box,1),get(t,box,6)
    ids=np.where(high>=0,high,low)
    pal=np.array([colour(T.folder(name)) for name in t.names],np.uint8)
    mat=pal[t.records['s'][np.maximum(ids,0)]]
    mat[ids<0]=(126,131,97)
    rgb=np.asarray(Image.fromarray(mat).resize((x1-x0,y1-y0),Image.Resampling.BILINEAR)).astype(np.float32)
    gy,gx=np.gradient(ndi.gaussian_filter(h,1.3))
    shade=np.clip((.6*gy-.62*gx)/360,-.34,.33)
    yy,xx=np.indices(h.shape)
    grain=np.sin(xx*.54+yy*.29)*np.sin(xx*.11-yy*.48)
    rgb*=1+shade[...,None]
    rgb+=grain[...,None]*3
    cl=colour_for(t)
    tint=cl.view('u1').reshape(*cl.shape,4)[y0//8:y1//8,x0//8:x1//8,2::-1]
    tint=np.asarray(Image.fromarray(tint).resize((x1-x0,y1-y0),Image.Resampling.BILINEAR)).astype(np.float32)
    shallow=np.clip(1-depth/3700,0,1)**1.75
    water=np.array([19.,41.,48.])+tint*np.array([1.0,1.18,1.55])
    water+=shallow[...,None]*np.array([63,76,66])
    near_bed=np.clip(1-depth/620,0,1)**2
    water+=near_bed[...,None]*(rgb-water)*.42
    water+=grain[...,None]*1.4
    rgb=np.where(wet[...,None],water,rgb)
    image=Image.fromarray(rgb.clip(0,255).astype('u1'))
    d=ImageDraw.Draw(image)
    x,y=coords
    live=(x>=x0)&(x<x1)&(y>=y0)&(y<y1)
    for xp,yp in zip(x[live]-x0,y[live]-y0):
        d.ellipse((xp-1,yp-1,xp+2,yp+2),fill=(47,65,39))
        d.ellipse((xp-1,yp-1,xp+1,yp+1),fill=(67,90,50))
    return image,z


def panel(t,box,coords,angle):
    if not angle:
        return scene(t,box,coords)[0]
    x0,x1,y0,y1=box
    pad=8
    im,z=scene(t,(x0,x1,y0-pad,y1+pad),coords)
    # Strip out the absolute elevation of the map sector, retaining relief.
    z=z-np.median(z)+WL
    im=oblique(np.asarray(im),z,angle)
    top=36+round(pad*8*sin(radians(angle)))
    return im.crop((0,top,im.width,top+round((y1-y0)*8*sin(radians(angle)))))


def compose(items,title,angle,path):
    width,height=items[0][1][0][1].size
    margin,gap=22,12
    columns=len(items[0][1])
    sheet=Image.new('RGB',(2*margin+columns*width+(columns-1)*gap,
                         90+len(items)*(height+63)+25),(237,239,230))
    d=ImageDraw.Draw(sheet)
    ink=(32,48,41)
    d.text((margin,12),title,font=font(28,True),fill=ink)
    d.text((margin,50),
           ('52° oblique' if angle else 'Overhead')+' · 8 px per map hex · offline terrain, trees and water approximation',
           font=font(15),fill=ink)
    for j,(site,cells) in enumerate(items):
        y=82+j*(height+63)
        d.text((margin,y),site,font=font(21,True),fill=ink)
        for i,(tag,image) in enumerate(cells):
            x=margin+i*(width+gap)
            d.text((x,y+27),tag,font=font(14),fill=ink)
            sheet.paste(image,(x,y+45))
            xa,ya=x+width-91,y+height+35
            d.line((xa,ya,xa+80,ya),fill='white',width=2)
            d.text((xa,ya-16),'10 hex',font=font(11),fill='white',stroke_width=1,stroke_fill=ink)
    sheet.save(path,optimize=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('baseline',type=Path)
    p.add_argument('candidate',type=Path)
    p.add_argument('folder',type=Path)
    args=p.parse_args()
    args.folder.mkdir(exist_ok=True)
    a,b,ref=Terrain(args.baseline),Terrain(args.candidate),Retail()
    with tempfile.TemporaryDirectory(dir=args.folder) as directory:
        aa,bb,cc=[tree_positions(t,Path(directory)) for t in (a,b,ref)]
    for angle,suffix in ((0,'overhead'),(52,'52deg')):
        series=[]
        for name,box,ref_name,ref_box in SITES:
            series.append((name,[('look34t',panel(a,box,aa,angle)),
                                 ('look34u',panel(b,box,bb,angle)),
                                 (ref_name+' · retail',panel(ref,ref_box,cc,angle))]))
        compose(series,'Yellow River banks and eastern estuaries',angle,args.folder/f'rivers_{suffix}.png')
        spot=[('South of Qiuci',[('look34t',panel(a,TIANSHAN,aa,angle)),
                               ('look34u',panel(b,TIANSHAN,bb,angle))])]
        compose(spot,'Southern Tian Shan grassland edge',angle,args.folder/f'tianshan_{suffix}.png')
    print('PREVIEWS_34U_PASS',args.folder)


if __name__=='__main__':
    main()

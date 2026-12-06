"""Rasterize, project and measure the actual tile footprints, with clipping masks."""
import csv
import io
import json
import re
from functools import lru_cache
from pathlib import Path

from fit_camera import TRACES, HOLD
from scene import *

LAB = {
    'sea': (40,211,245), 'sbank31':(253,172,45), 'sbank26':(251,201,104), 'water29':(197,99,238),
    'land':(101,215,116), 'decal':(250,84,183), 'height':(255,234,66), 'none':(57,63,73)
}
SHAPE = re.compile(r'_s(\d+)_(\d+)$')
STOCK = Pack(GAME / 'tiles.pack')


def clip_for(lakes):
    @lru_cache(maxsize=2048)
    def alpha(path):
        raw = None
        for pk in (lakes, STOCK):
            e = pk.get(path)
            if e is not None:
                raw=pk.read(e)
                break
        if raw is None:
            raise ValueError(path)
        with Image.open(io.BytesIO(raw)) as im:
            return np.array(im.convert('RGBA'))[::-1,:,3]
    return alpha


def cover(t, defs, lakes, box, pitch=2):
    """pitch samples per height pixel. Store visible ground owner, independently per layer."""
    alpha=clip_for(lakes)
    names,end,rec,fy,fx,ws,hs,fam,paths=t
    c0,c1,r0,r1=box
    y0,x0=2*(880-r1),2*c0
    unit=pitch*4
    hh,ww=2*(r1-r0)*unit,2*(c1-c0)*unit
    land={l:np.full((hh,ww),-1,'i4') for l in GROUND}
    water={l:np.full((hh,ww),-1,'i4') for l in GROUND}
    indices=overlap(t,box)
    for i in indices:
        lay=int(rec['a'][i])
        if lay not in GROUND:
            continue
        y,x=(fy[i]-y0)*unit,(fx[i]-x0)*unit
        h,w=hs[i]*unit,ws[i]*unit
        ya,xa=max(0,y),max(0,x)
        yb,xb=min(hh,y+h),min(ww,x+w)
        d=defs[paths[i]]
        angle={16:0,32:1,64:2,128:3}.get(int(rec['f'][i])&~4,0)
        m=np.array(list(d.mask or '1'*(d.width*d.height))).reshape(d.height,d.width)=='1'
        if rec['f'][i]&4:
            m=m[:,::-1]
        m=np.rot90(m,-angle)
        m=m.repeat(unit,0).repeat(unit,1)
        if (fam[i].startswith('sbank') or fam[i] in ('water29','lakalp09','lake09','lakecst09') or
                (fam[i]=='sea' and 'water29' in paths[i])) and d.alpha and d.width==d.height:
            aa=alpha(d.alpha)
            # Native foreground tile sits in the middle third of the guttered alpha texture.
            if aa.shape[0]>=3 and aa.shape[0]%3==0 and aa.shape[1]%3==0:
                h_a,w_a=aa.shape[0]//3,aa.shape[1]//3
                aa=aa[h_a:2*h_a,w_a:2*w_a]
                if rec['f'][i]&4:
                    aa=aa[:,::-1]
                aa=np.rot90(aa,-angle)
                z=np.asarray(Image.fromarray(aa).resize((w,h),Image.Resampling.BILINEAR))>=128
                m &= z
        region=(slice(ya,yb),slice(xa,xb))
        dest = water[lay] if fam[i]=='sea' else land[lay]
        dest[region][m[ya-y:yb-y,xa-x:xb-x]]=i
    return land,water,indices


def shared_cameras(h,s):
    base=np.array(json.loads((OUT/'camera.json').read_text())['wujun']['camera'])
    src=terrain((1660,1810,309,465),h,s)
    yy,xx,depth,a,line=src
    q=contour(depth<0,yy,xx,line)
    result={}
    for name,traces in TRACES.items():
        prior=camera0(name,h)+(base-camera0('wujun',h))
        fit_points=np.concatenate([interpolate(p,5) for i,p in enumerate(traces) if i!=HOLD[name]])
        check=interpolate(traces[HOLD[name]],5)
        def dist(camera,pts):
            v=pix(q,camera)
            _,ix=cKDTree(v).query(pts)
            return (v[ix]-pts)
        def obj(move):
            cam=prior.copy()
            cam[2:5]+=move
            return np.r_[dist(cam,fit_points).ravel(),4*move]
        m=least_squares(obj,(0,0,0),bounds=([-1.2,-2,-2],[1.2,2,2]),loss='soft_l1',f_scale=3).x
        prior[2:5]+=m
        err=[np.percentile(np.linalg.norm(dist(prior,a),axis=1),[50,90]).round(2).tolist() for a in (fit_points,check)]
        result[name]=(prior,err)
    return result


def zgrid(src,pitch):
    yy,xx,depth,a,line=src
    yi=(np.arange(len(yy)*pitch)+.5)/pitch
    xi=(np.arange(len(xx)*pitch)+.5)/pitch
    ii=np.meshgrid(yi,xi,indexing='ij')
    z=ndi.map_coordinates(a.astype('f4'),ii,order=1,mode='nearest')
    d=ndi.map_coordinates(depth,ii,order=1,mode='nearest')
    return yi+yy[0],xi+xx[0],z,d

def draw_mask(im, mask, axes, camera, colour, radius=1):
    yy,xx,z=axes
    iy,ix=np.nonzero(mask)
    if len(ix):
        mark(im,xy_world(xx[ix],yy[iy],z[iy,ix]),camera,colour,radius)

def mask_edges(owner, selector=None):
    m=owner>=0 if selector is None else selector & (owner>=0)
    o=np.where(m,owner,-1)
    return m & ((o!=np.roll(o,1,axis=0))|(o!=np.roll(o,-1,axis=0))|
                (o!=np.roll(o,1,axis=1))|(o!=np.roll(o,-1,axis=1)))

def decal_box(im,t,i,h,cam,draw=True):
    _,_,rec,fy,fx,ws,hs,fam,paths=t
    c,r=fx[i]/2,880-fy[i]/2
    w,d=ws[i]/2,hs[i]/2
    points=interpolate([(c,r),(c+w,r),(c+w,r-d),(c,r-d),(c,r)],.08)
    qq=world(points-[.5,0],h)
    uv=project(qq,cam)[0]
    if draw and np.isfinite(uv).all() and project(qq,cam)[1].min()>2:
        ImageDraw.Draw(im,'RGBA').line([tuple(p) for p in uv],fill=(248,73,171,148),width=1)
    return uv

def evidence(scene,box,p,y,t,defs,cam,label):
    h,s=[raster(p,n) for n in ('lf_height_map.dds','lf_sea_height_map.dds')]
    yy,xx,depth,a,line=src=terrain(box,h,s)
    pq=contour(depth<0,yy,xx,line)
    pitch=4
    land,sea,ids=cover(t,defs,y,box,pitch)
    gy,gx,z,d=zgrid(src,pitch)
    axes=(gy,gx,z)
    im=frame(scene)
    mask=np.zeros(d.shape,bool)
    for lay in GROUND:
        mask |= (sea[lay]>=0)&(land[lay]<0)
    drysea=mask & (d>=0)
    # The difference image has to be drawn against the same nominal camera.
    # Keep the original capture available next to the separate projections.
    masks=[('Dry sea tile (L1 or L6)  /  projected at terrain elevation',drysea,LAB['sea']),
           ('Clipped bank and lake tile edges  /  L1 + L6',None,None)]
    first=im.copy()
    for lay in GROUND:
        draw_mask(first,mask_edges(np.where((land[lay]<0)&(d>=0),sea[lay],-1)),axes,cam,(*LAB['sea'],168),.65)
    mark(first,pq,cam,(*LAB['height'],220),.75)
    title(first,'Cyan  dry sea tile edge    |    Yellow  terrain/water intersection')
    first.save(VIEWS/f'{label}_water_and_sea.png')
    second=im.copy()
    fam=t[-2]
    for lay in GROUND:
        owner=land[lay]
        for f in ('sbank31','sbank26','water29','lake09','lakecst09','lakalp09'):
            take=fam[np.maximum(owner,0)]==f
            draw_mask(second,mask_edges(owner,take),axes,cam,(*LAB.get(f,LAB['water29']),140),.64)
    rec=t[2]
    for i in ids:
        if rec['a'][i]==7:
            decal_box(second,t,i,h,cam)
    title(second,'Orange  bank mesh/alpha    |    Violet  lake/river alpha    |    Pink  L7 footprint')
    second.save(VIEWS/f'{label}_bank_and_decals.png')
    return land,sea,src, axes,d

def main():
    p,y=dataset('r9')
    defs=parse_database(y.read(y.get(DB_NAME)))[2]
    t=tile_inventory(p,defs)
    h,s=[raster(p,n) for n in ('lf_height_map.dds','lf_sea_height_map.dds')]
    cameras=shared_cameras(h,s)
    (OUT/'registered_cameras.json').write_text(json.dumps({k:(v.tolist(),e) for k,(v,e) in cameras.items()},indent=2))
    for scene,box,key in [('kuaiji',(1713,1735,325,348),'pond'),('kuaiji',(1707,1733,327,369),'kuaiji_shore'),
                          ('wujun',(1705,1740,355,392),'wujun_shore'),('mouth',(1710,1735,381,407),'mouth'),
                          ('jingkou',(1710,1735,381,407),'jingkou_mouth')]:
        print(key,cameras[scene][1],flush=True)
        evidence(scene,box,p,y,t,defs,cameras[scene][0],key)

if __name__=='__main__':
    main()

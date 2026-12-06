import json
import re
import struct
import sys
from pathlib import Path
import numpy as np
from scipy.optimize import least_squares
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree
from PIL import Image,ImageDraw
from frame_measure import traces, frame

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
B=ROOT/'out/build/east_geo_r6'
sys.path[:0]=[str(ROOT/'out/codex_tasks/r2c_road_art_gate/out/tools'),str(ROOT/'tools/map11lib')]
import road_art_gate as g
import t3_borders_trade as pb
SX,SY=678.5/1016,555.09/720
S=B/'w23/content/p11_c16r1'
LOG=B/'w23/world/run_m08d_roadart1/logs/xiyu_cm.log'
WORST=['guzang','tianshan_cut','ford_changan','yalong','bailan','tangmao']

def height(p):
    e=g.entry(p,'lf_height_map.dds')
    p.fh.seek(e['offset'])
    header=p.fh.read(128)
    h,w=struct.unpack_from('<II',header,12)
    return np.memmap(p.path, '<u2','r',e['offset']+128,(h,w))

def world(points, h, zp=.00014056):
    c,r=np.asarray(points).T
    x=np.clip(8*c+4,0,h.shape[1]-1)
    y=np.clip(8*(880-r),0,h.shape[0]-1)
    a,b=int(y.min()),int(x.min())
    v=map_coordinates(h[a:int(y.max())+2,b:int(x.max())+2].astype(np.float64),[y-a,x-b],order=1)
    return np.c_[(c+.5)*SX,r*SY,v*zp-.427]

def project(pts,p):
    focal,pitch,cx,cy,cz,yaw=p
    x,y,z=(pts-[cx,cy,cz]).T
    side,front=x*np.cos(yaw)-y*np.sin(yaw),x*np.sin(yaw)+y*np.cos(yaw)
    depth=front*np.cos(pitch)-z*np.sin(pitch)
    up=front*np.sin(pitch)+z*np.cos(pitch)
    with np.errstate(divide='ignore',invalid='ignore'):
        return np.c_[640+focal*side/depth,360-focal*up/depth],depth

def interpolate(q, step=.32):
    q=np.asarray(q,float)
    if len(q)<2:
        return q
    dis=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q,axis=0),axis=1))]
    t=np.arange(0,dis[-1],step)
    return np.stack([np.interp(t,dis,q[:,j]) for j in (0,1)],axis=1)

def camera_targets():
    return {(spot,mode,side):np.array([float(x),float(y)]) for spot,mode,side,x,y in re.findall(
        r'\d\d:\d\d:\d\d CAMPOS (\w+)_([abcd])_h0_(ours|van) ([\d.]+),([\d.]+),',LOG.read_text())}

def main():
    pack=g.Pack(S/g.X)
    h=height(pack)
    md=g.MapDataModel(g.parse_esf(pack.read(g.entry(pack,'map_data.esf'))))
    grid=np.frombuffer(md.grid,'u1').reshape(md.h,md.w,7)
    graph=g.road_graph(grid,0,md.w)
    lakes=g.Pack(S/g.Y)
    _,_,definitions=g.parse_database(lakes.read(lakes.get(g.DB_NAME)))
    lake_fit=json.loads((B/'tiles/fitted_sizes.json').read_text())
    rotations={int(k):tuple(v) for k,v in json.loads((g.R8/'data/road_flag_map.json').read_text()).items()}
    art=g.RoadArt(pack.read(pack.get(g.LIST)),definitions,lake_fit,rotations,0,md.w)
    yy,xx=np.nonzero(art.line)
    decal_points=np.c_[(xx+.5)/2-.5, (art.rows-1-yy-.5)/2]
    lakes.fh.close()
    b=pb.parse_pbd(pack.read(g.entry(pack,'borders.pbd')))
    groups=[(a,z,np.asarray(line)) for a, pairs in b['groups'] for z, parts in pairs for line in parts if len(line)>1]
    bc=np.concatenate([interpolate(q) for a,z,q in groups])
    edges=np.array([np.asarray([i,j]) for i, nn in graph.items() for j in nn if i<j])
    rpoints=np.unique(np.concatenate([edges[:,0]+(edges[:,1]-edges[:,0])*w for w in [0, .333,.667,1]]),axis=0)
    traces_=traces()
    targets=camera_targets()
    scene={}
    for spot in WORST+['changan','jilong']:
        for side in ('ours','van'):
            if (spot,'c',side,'broad') not in traces_: continue
            tx,ty=targets[spot,'c',side]
            for cat,array in [('border',bc),('road',rpoints),('decal',decal_points)]:
                mask=(np.abs((array[:,0]+.5)*SX-tx)<48)&(np.abs(array[:,1]*SY-ty)<63)
                scene.setdefault((spot,side),{})[cat]=world(array[mask],h)
    for key, data in scene.items():
        spot,side=key
        tx,ty=targets[spot,'c',side]
        z=world([(tx/SX-.5,ty/SY)],h)[0,2]
        obs=np.concatenate([interpolate(q,5) for q in traces_[spot,'c',side,'broad']])
        data.update(obs=obs,target=(tx,ty,z))
    def error(params,data,cat,points=None,return_pts=False):
        focal,pitch,xd,yd,zd,yaw=params
        tx,ty,z=data['target']
        if points is None: points=data['obs']
        pr, dep=project(data[cat],[focal,pitch,tx+xd,ty+yd,z+zd,yaw])
        good=(dep>4)&(pr[:,0]>-100)&(pr[:,0]<1380)&(pr[:,1]>-100)&(pr[:,1]<820)
        if return_pts: return pr[good]
        if not good.any():return np.full(len(points),500.)
        result=cKDTree(pr[good]).query(points)[0]
        return result
    initial=[900, .65, 0, -33, 30, 0]
    print('Bounds and shared camera parameters: focal, pitch, x offset, y offset, z offset, yaw')
    print('Initial',initial)
    limits=([450,.32,-4,-65,5,-.06],[1600,1.02,4,-10,49,.06])
    initial=np.clip(initial,np.array(limits[0])+1e-5,np.array(limits[1])-1e-5)
    train=[d for (spot,side),d in scene.items() if side=='ours' and spot in ['guzang','tianshan_cut','yalong']]
    def fitobj(p,cat,data=train):return np.concatenate([error(p,d,cat) for d in data])
    opts={}
    from scipy.optimize import differential_evolution
    for cat in ['border','road']:
        obj=lambda p:np.mean(np.minimum(50,fitobj(p,cat))**2)
        de=differential_evolution(obj,list(zip(*limits)),maxiter=52,popsize=7,polish=False,seed=352)
        opts[cat]=least_squares(lambda p:fitobj(p,cat),de.x,bounds=limits,loss='soft_l1',f_scale=8,max_nfev=70).x
        print(cat,opts[cat],np.median(fitobj(opts[cat],cat)),flush=True)
    for key,d in scene.items():
        p=opts['border']
        report=[]
        for name,param in [('border',p),('road',p),('decal',p),('road_fit',opts['road'])]:
            a=error(param,d,name.split('_')[0])
            report.append(f'{name} {np.percentile(a,[50,90]).round(1)} within8 {(a<=8).mean():.1%}')
        print(*key,*report,flush=True)
        if key[1]!='ours':continue
        im=Image.open(frame(key[0],'c',key[1])).convert('RGB')
        draw=ImageDraw.Draw(im,'RGBA')
        for cat, color in [('road',(78,220,255,145)),('border',(255,139,60,175))]:
            pr=error(p,d,cat,return_pts=True)
            for x,y in pr: draw.ellipse((x-1,y-1,x+1,y+1),fill=color)
        for x,y in d['obs']: draw.ellipse((x-2,y-2,x+2,y+2),fill=(243,82,207,185))
        draw.text((12,12),'Orange: borders  Blue: road edges  Pink: broad guides',fill='white',stroke_width=2,stroke_fill='black')
        im.save(HERE/'crops'/f'{key[0]}_registration.jpg',quality=89)
    pack.fh.close()

if __name__=='__main__':
    main()

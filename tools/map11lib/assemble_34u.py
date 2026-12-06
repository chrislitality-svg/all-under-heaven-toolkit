# Vendored 11-25 into tools/map11lib from out/codex_tasks/f23_huanghe_banks/out/assemble_34u.py
"""Pack synchronized height and local tile/tree edits without changing logical payloads."""
import argparse
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image

from terrain_34u import (CM, EAST, F21, FITTED, ROAD_TILE, RIVER, T, TIANSHAN, TILE, TREE, TX, X,
                         YANGTZE, YELLOW, Terrain, bounds, cover, json, native_water, ndi, np,
                         plane, section, tile_pixels)
sys.path.insert(0,str(Path(__file__).resolve().parent))
from finish_pack import write_pack

sys.path.insert(0,str(EAST/'w21/trees'))
import parse as trees

HEIGHT_FIELDS = ('lf_height_map.dds','lf_height_map.data','lf_normal.dds')
CAMERA = CM+'camera_heightmap.png'
LQ = TX+'lf_height_map_lq.dds'
SAND = ('sand_03','sand_04','sand_02','grass_03')


def samples(a,b,box):
    return tuple(section(t,box) for t in (a.height,b.height))


def low_height(base,synced,work):
    payload=bytearray(synced.payload(LQ))
    low=np.frombuffer(payload,'<u2',base.low.size,128).reshape(base.low.shape)
    count=0
    with np.load(work/'yellow.npz') as z:
        y0,y1,x0,x1=bounds(tuple(z['box']),2)
        n=z['emerged']
    bar=np.zeros(low.shape,bool)
    bar[y0:y1,x0:x1]=n.reshape(n.shape[0]//2,2,n.shape[1]//2,2).any((1,3))
    bar=ndi.binary_dilation(bar,iterations=2)
    for name in ('river','yellow','yangtze'):
        data=np.load(work/(name+'.npz'))
        box=tuple(data['box'])
        y0,y1,x0,x1=bounds(box,2)
        # Include the pixels straddling the model-window boundary.
        a,b,c,d=y0-2,y1+2,x0-2,x1+2
        before=base.low[a:b,c:d]
        after=low[a:b,c:d]
        revert=np.zeros(before.shape,bool)
        for i in range(5):
            water=plane(base.surface[i],(a,b,c,d),1<<i)
            revert|=(before<water)!=(after<water)
        revert &= ~bar[a:b,c:d]
        after[revert]=before[revert]
        count+=int(revert.sum())
    print('LQ_WATER_GUARD',count,'modified samples reverted to preserve water across mips')
    return payload


def refresh_camera(base,synced):
    old=Image.open(BytesIO(base.payload(CAMERA)))
    assert old.mode=='P'
    rows,cols=np.asarray(old).shape

    def modeled(height):
        filtered=ndi.maximum_filter(height,size=(height.shape[0]//rows+1,height.shape[1]//cols+1))
        reduced=ndi.zoom(filtered.astype(np.float32),(rows/height.shape[0],cols/height.shape[1]),order=1)
        ceiling=ndi.maximum_filter(.00442*reduced+8.175,size=3)
        return np.clip(ceiling,0,255).astype(np.int16)

    delta=modeled(synced.height)-modeled(base.height)
    assert not np.any(delta[:,:int(np.ceil(cols*1016/2040))])
    print('CAMERA_DELTA',int(np.count_nonzero(delta)),'samples')
    if not delta.any():
        return base.payload(CAMERA)
    image=Image.fromarray(np.clip(np.asarray(old).astype(np.int16)+delta,0,255).astype(np.uint8))
    image.putpalette(old.getpalette())
    stream=BytesIO()
    image.save(stream,format='PNG')
    return stream.getvalue()


def set_plan(plan,box,mask,value):
    y0,y1,x0,x1=bounds(box,4)
    plan[y0:y1,x0:x1][mask]=value


def tile_plans(terrain,work):
    shape=(terrain.height.shape[0]//4,terrain.height.shape[1]//4)
    upper=np.zeros(shape,'u1')
    lower=np.zeros(shape,'u1')
    tall=np.load(work/'height.npy',mmap_mode='r')
    for label in ('river','yellow','yangtze'):
        with np.load(work/(label+'.npz')) as z:
            box=tuple(z['box'])
            bank=tile_pixels(z['bright'])>=4
            bed=tile_pixels(z['bed'])>=6
            emerged=tile_pixels(z['emerged'])>0
        outer=np.indices(bank.shape)
        # Material variation follows a broad, low-frequency pattern across the strip.
        varying=np.sin((outer[1]+box[0]*2)/9.2)+.68*np.cos((outer[0]-box[3]*2)/6.3)>.48
        set_plan(upper,box,bank,2)
        set_plan(upper,box,bank&varying,1)
        set_plan(upper,box,bed,1)
        set_plan(upper,box,emerged,3)
        set_plan(lower,box,bank&(cover(terrain,box,6)<0),2)
        set_plan(lower,box,bed,1)
        set_plan(lower,box,emerged,3)
        if label=='yellow':
            # Every sea tile whose padded support now exposes land must be
            # split at that edge, even if only a neighbor of the bar is dry.
            wet,raw=native_water(terrain,box)
            dry_change=wet&(section(tall,box)>=raw)
            halo=ndi.distance_transform_edt(~dry_change)<=6 if dry_change.any() else dry_change
            contact=tile_pixels(halo)>0
            for layer,plan in ((1,lower),(6,upper)):
                owned=cover(terrain,box,layer)
                sea=(owned>=0)&(terrain.family[np.maximum(0,owned)]=='sea')
                set_plan(plan,box,sea&contact&~emerged,1)
    with np.load(work/'tianshan.npz') as z:
        proposal=z['proposed']
        for index,family in enumerate(SAND,1):
            set_plan(upper,TIANSHAN,proposal==family,index)
    return lower,upper


def tile_payload(base,synced,work):
    assert base.names==synced.names and len(base.records)==len(synced.records)
    assert np.array_equal(base.records[['s','pos','a']],synced.records[['s','pos','a']])
    src=synced.records.copy()
    road=(src['a']==7)&np.isin(base.family,ROAD_TILE)
    src[road]=base.records[road]
    lookup={name:i for i,name in enumerate(base.names)}
    plans=tile_plans(base,work)
    changes=[]
    dropped=np.zeros(len(src),bool)
    count_by_layer={}
    height=synced.height
    limits=height.shape

    def write_record(original,plan,y,x,k,fam):
        full=plan[y:y+k,x:x+k]
        change=int(full.flat[0])
        unchanged=not full.any()
        family=SAND[change-1] if change else fam
        key=f'terrain\\tiles\\campaign\\{family}\\{k}x{k}\\aa'
        if unchanged and (int(original['pos'])==(y<<16)|x) and k==T.tile_size(base.names[original['s']]):
            changes.append(original)
        elif (unchanged or np.all(full==change)) and key in lookup:
            q=original.copy()
            q['s']=lookup[key]
            q['pos']=(y<<16)|x
            # Use the identical 9 px expanded bounds as the terrain builder.
            yp,xp=y*4,x*4
            endy,endx=min(limits[0],yp+k*4+9),min(limits[1],xp+k*4+9)
            ground=height[max(0,yp-9):endy,max(0,xp-9):endx]
            q['hmin']=min(original['hmin'],ground.min()/65535)
            q['hmax']=max(original['hmax'],ground.max()/65535)
            changes.append(q)
        else:
            assert k>1,(k,fam,family,key)
            half=k//2
            for dy,dx in ((0,0),(0,half),(half,0),(half,half)):
                write_record(original,plan,y+dy,x+dx,half,fam)

    for layer,plan in zip((1,6),plans):
        integral=np.zeros((plan.shape[0]+1,plan.shape[1]+1),'i4')
        integral[1:,1:]=(plan>0).cumsum(0,dtype='i4').cumsum(1,dtype='i4')
        eligible=(src['a']==layer)&(base.cols>2*1016)
        ids=np.flatnonzero(eligible)
        y,x,k=base.rows[ids],base.cols[ids],base.size[ids]
        y1,x1=np.minimum(y+k,plan.shape[0]),np.minimum(x+k,plan.shape[1])
        starts=(y<plan.shape[0])&(x<plan.shape[1])
        y,x,k,ids,y1,x1=(a[starts] for a in (y,x,k,ids,y1,x1))
        hit=integral[y1,x1]-integral[y,x1]-integral[y1,x]+integral[y,x]
        for i in ids[hit>0]:
            fam=base.family[i]
            if not fam.startswith(('sea','sand','mud','grass','farmland','swamp','rock09')):
                continue
            if fam.startswith('sea') and fam!='sea':
                continue
            dropped[i]=True
            write_record(src[i],plan,int(base.rows[i]),int(base.cols[i]),int(base.size[i]),fam)
        count_by_layer[layer]=int(dropped[src['a']==layer].sum())
    records=np.concatenate((src[~dropped],np.asarray(changes,dtype=T.REC_DT)))
    with tempfile.NamedTemporaryFile(dir=work) as f:
        T.write_tile_list(f.name,base.header,base.table,records)
        payload=Path(f.name).read_bytes()
    print('GROUND_LAYOUT',count_by_layer,'parent records replaced by',len(changes),
          'children; tiles',len(base.records),'->',len(records))
    return payload


def read_trees(terrain,work):
    with tempfile.NamedTemporaryFile(dir=work) as f:
        f.write(terrain.payload(TREE))
        f.flush()
        return trees.read(f.name)


def tree_edits(base,synced,work):
    header,models=read_trees(base,work)
    h,w=base.height.shape
    masks=[]
    for name in ('river','yellow','yangtze'):
        with np.load(work/(name+'.npz')) as data:
            masks.append((bounds(tuple(data['box'])),data['trees']))
    west_heights, west_y = [], []
    for _, records in models:
        px = np.clip((records['x']/header[2]*w).astype(int),0,w-1)
        py = np.clip(((1-records['z']/header[3])*h).astype(int),0,h-1)
        western = px < 940*8
        west_heights.append(base.height[py[western],px[western]])
        west_y.append(records['y'][western])
    fit=np.polyfit(np.concatenate(west_heights),np.concatenate(west_y),1)[0]
    print('TREE_GROUND_SCALE',fit)
    removed=landed=0
    results=[]
    for model,records in models:
        y=np.clip(((1-records['z']/header[3])*h).astype(int),0,h-1)
        x=np.clip((records['x']/header[2]*w).astype(int),0,w-1)
        drop=np.zeros(len(records),bool)
        for (y0,y1,x0,x1),mask in masks:
            k=np.flatnonzero((y>=y0)&(y<y1)&(x>=x0)&(x<x1))
            drop[k]|=mask[y[k]-y0,x[k]-x0]
        a=records[~drop].copy()
        yy,xx=y[~drop],x[~drop]
        shift=synced.height[yy,xx].astype(np.int32)-base.height[yy,xx]
        affected=shift!=0
        # Follow the same height scale as the existing absolute grounding pass.
        a['y'][affected]+=shift[affected]*fit
        removed+=int(drop.sum())
        landed+=int(affected.sum())
        results.append((model,a))
    with tempfile.NamedTemporaryFile(dir=work) as f:
        trees.write(f.name,header,results)
        payload=Path(f.name).read_bytes()
    print('RIVER_TREE_EDITS',removed,'removed; trees following changed height',landed)
    return payload


def main():
    p=argparse.ArgumentParser()
    for name in ('base','synced','work','candidate'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    b,s=Terrain(args.base),Terrain(args.synced)
    changes={TX+name:s.payload(TX+name) for name in HEIGHT_FIELDS}
    changes[LQ]=low_height(b,s,args.work)
    changes[TILE]=tile_payload(b,s,args.work)
    changes[TREE]=tree_edits(b,s,args.work)
    changes[CAMERA]=refresh_camera(b,s)
    args.candidate.mkdir()
    write_pack(b.pack,args.candidate/X,changes)
    for path in sorted(args.base.glob('*.pack')):
        if path.name!=X:
            subprocess.run(['/bin/cp','-c','-p',str(path),str(args.candidate/path.name)],check=True)
    print('ASSEMBLE_34U_PASS',args.candidate)


if __name__=='__main__':
    main()

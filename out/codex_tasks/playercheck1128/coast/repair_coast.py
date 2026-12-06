"""Refit Kyushu's visible shore layers to the V4 native waterline; emit sparse edits or a single map member."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import hashlib
import json
import os
import sys
import numpy as np
from scipy import ndimage as ndi

WORK=Path(__file__).resolve().parent
ROOT=WORK.parents[3]
os.environ['R']=str(ROOT)
sys.path.insert(0,str(ROOT/'out/codex_tasks/e42_v3_artfix/out'))
import artfix as art
import delta_engine as engine

# The hand-test frame covers Kyushu north and south of Tsukushi and the eastern embayment.
BOX=(1836,1941,378,443)
WINDOWS=((1838,1873,388,412),(1849,1879,407,424),(1872,1905,390,429),(1895,1934,411,437))
CONTROL=(1835,1843,423,431)
CLIFF_HOLDS=((1849,1852,396,399),(1907,1910,430,433),(1911,1915,431,435),(1866,1872,383,389))
ALLOWED=('grass_', 'sand_', 'mud_', 'sbank', 'sea')
LOGIC_DONORS=('grass_', 'mud_', 'sand_')

def checksum(data):
    return hashlib.sha256(data).hexdigest()

def write_json(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,separators=(',',':'))+'\n')

def find_patches(base,delta_path,height_delta=None):
    art.guard()
    art.BASE=base
    art.ROIS={'kyushu':BOX}
    art.SETS['V4']=base
    p,l,d,h,s=art.coast.inputs(base)
    t=art.coast.tile_inventory(p,d)
    model=art.Map('V4')
    scratch=WORK/'diagnostics'; scratch.mkdir(exist_ok=True)
    island,groundfixed,heightfixed=art.placement_masks(model,p,h,t,scratch)
    box=BOX
    yy,xx,depth,raw,level=art.coast.terrain(box,h,s)
    if height_delta is not None:
        diff=np.load(height_delta,allow_pickle=False); assert diff.shape==depth.shape
        depth=depth+diff
        full_height=np.array(h); full_height[art.coast.crop(box)]=np.clip(np.rint(raw+diff),0,65535).astype('<u2')
    else: full_height=h
    scope=np.logical_or.reduce([art.native_box(yy,xx,b) for b in WINDOWS])
    scope &= ~art.native_box(yy,xx,CONTROL)
    if os.getenv('CURVE_VARIANT')=='2':
        scope &= ~np.logical_or.reduce([art.native_box(yy,xx,b) for b in CLIFF_HOLDS])
    fixed=groundfixed[art.coast.crop(box)]
    target_scope=scope & ~fixed
    dry=depth>=0
    near_water=ndi.maximum_filter((~dry).astype('u1'),size=31)
    y0,x0=int(yy[0]),int(xx[0])
    readonly=set()
    top,water,indices=art.cover(t,d,l,box,pitch=1)
    y0c,x0c=y0//4,x0//4
    options=art.tile_options(d,l)
    in_scope=art.coast.enclosed_records(t,box)
    collapsed=defaultdict(set); new_rows=defaultdict(list)
    summary=Counter(); log_rows=[]
    for layer in (1,6):
        owners=defaultdict(list)
        stamps=indices[t[2]['a'][indices]==layer]
        for i in stamps:
            yy0,xx0,ww,hh=map(int,(a[i] for a in t[3:7]))
            for y in range(max(yy0,y0c),min(yy0+hh,y0c+depth.shape[0]//4)):
                for x in range(max(xx0,x0c),min(xx0+ww,x0c+depth.shape[1]//4)):
                    owners[y,x].append(i)
        paint=top[layer]>=0
        available=(target_scope & (paint!=dry))
        for j,k in zip(*np.nonzero(art.pool(available))):
            y,x=int(y0c+j),int(x0c+k)
            sub=np.s_[4*j:4*j+4,4*k:4*k+4]
            if not scope[sub].all() or fixed[sub].any(): continue
            group=owners[y,x]
            if not group: continue
            if any(not in_scope[i] or not str(t[7][i]).startswith(ALLOWED) or
                   not art.terrain_owner(t,d,i) or
                   (t[5][i]>1 and groundfixed[art.coast.tile_rect(t,i)].any()) for i in group): continue
            old=paint[sub]
            goal=dry[sub]
            waterline=depth[sub]
            # Avoid isolated pixel changes in a healthy bank. Strip main defects first.
            if np.count_nonzero(old!=goal)<3: continue
            # Do not seed dry grass onto a lake bottom or turn inland clearings into bare terrain.
            if not goal.any() and waterline.max()>-18: continue
            if goal.all() and waterline.min()<15: continue
            if goal.all() and not near_water[4*j+2,4*k+2]:continue
            harvest=top[layer][max(0,4*j-13):4*j+16,max(0,4*k-13):4*k+16]
            family_counts=Counter(str(t[7][i]) for i in group)+Counter(str(t[7][i]) for i in harvest[harvest>=0])
            donor='grass_01' if layer==1 else next((f for f,_ in family_counts.most_common() if f.startswith(LOGIC_DONORS)),'grass_04')
            names,masks=options(donor)
            # Missing dry foreground opens holes. Penalize leaving dry ground uncovered.
            scores=(~masks&goal).sum((1,2))*2.4+(masks&~goal).sum((1,2))*1.3
            old_score=np.count_nonzero(~old&goal)*2.4+np.count_nonzero(old&~goal)*1.3
            best=int(np.argmin(scores))
            if old_score-scores[best]<3: continue
            name=names[best]+'\\aa'
            pick=max(group)
            row=t[2][pick].copy()
            row['pos']=(y<<16)|x
            row['f']=16
            art.tiles.cull(row,full_height,y,x,1,1)
            for i in group: collapsed[int(i)].add((y,x))
            new_rows[int(pick)].append((name,row))
            kind='submerged' if not goal.any() else 'dry_gap' if goal.all() else 'shore'
            summary[f'{kind}_L{layer}']+=1
            log_rows.append([x,y,layer,kind])
    edits=[]
    def desc(name,row):
        return {'key':art.tiles.key_of(row),'record':art.tiles.signature_row(row,name)}
    for i,cells in sorted(collapsed.items()):
        row=t[2][i]
        y,x,w,hh=map(int,(a[i] for a in t[3:7]))
        name=art.tiles.name_of(t,i)
        new=[] if w==1 else [(asset,rr) for asset,rr,*_ in art.tiles.split(name,row,cells,y,x,w,d)]
        new.extend(new_rows[i]); entry=desc(name,row)
        edits.append({'key':entry['key'],'before':entry['record'],'after':[desc(n,r) for n,r in new]})
    if height_delta is not None:
        neighborhood=ndi.maximum_filter((diff!=0).astype('u1'),size=19)
        for i in indices:
            if i in collapsed or t[2]['a'][i] not in (1,6) or not in_scope[i] or not str(t[7][i]).startswith(ALLOWED):continue
            y,x,w,hh=map(int,(a[i] for a in t[3:7]))
            s0=np.s_[4*y-y0:4*(y+hh)-y0,4*x-x0:4*(x+w)-x0]
            if not neighborhood[s0].any() or fixed[s0].any():continue
            row=t[2][i].copy();art.tiles.cull(row,full_height,y,x,w,hh)
            if row.tobytes()!=t[2][i].tobytes():
                name=art.tiles.name_of(t,i);entry=desc(name,t[2][i])
                edits.append({'key':entry['key'],'before':entry['record'],'after':[desc(name,row)]})
                summary['bounds']+=1
    out={'replace_or_remove':edits,'add':[]}
    assert len(out['replace_or_remove']) and summary['submerged_L1'] and summary['submerged_L6']
    occupied={tuple(row[:3]) for row in log_rows}
    assert {(3716,961,1),(3716,961,6)}<=occupied, 'Known floating rectangle omitted'
    write_json(delta_path,out)
    write_json(delta_path.with_suffix('.cells.json'),{'v4':str(base),'half_cells':log_rows,'n':dict(summary),'untouched_control':CONTROL})
    print('SPARSE_DELTA',len(edits),'records',dict(summary),flush=True)

def apply(base,delta,dest):
    art.guard()
    p,l,d,h,s=art.coast.inputs(base)
    t=art.coast.tile_inventory(p,d)
    raw=engine.READ(p,art.LIST)
    edits=json.loads(delta.read_text())
    engine.ROIS={'kyushu':BOX}
    out,after=engine.apply_tile_delta(t,d,raw,{'kyushu':edits})
    if dest.exists():raise FileExistsError(dest)
    dest.write_bytes(out)
    print('MEMBER',art.LIST,checksum(raw),checksum(out),len(out),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['create','apply']);p.add_argument('base',type=Path)
    p.add_argument('--height-delta',type=Path);p.add_argument('delta',type=Path);p.add_argument('dest',nargs='?',type=Path)
    args=p.parse_args()
    if args.mode=='create':find_patches(args.base,args.delta,args.height_delta)
    else:apply(args.base,args.delta,args.dest)

"""Sculpt native terrain samples and fit both terrain tile layers to the waterline."""
import csv
import json
import os
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
import sys

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

OUT = Path(__file__).resolve().parent
R = Path(os.environ['R']).resolve()
TASKS = R / 'out/codex_tasks'
W = R / 'out/build/east_geo_r6/w23'
BASE = W / 'content/p11_101V3'
REFERENCE = W / 'content/p11_101T_u'
AUDIT = TASKS / 'e39_v3_audit/out'
sys.path[:0] = [str(AUDIT), str(TASKS / 'e36_v2strait_touchup/out')]

import delta_apply as previous
from audit_data import Map, SETS, frag, GAME
from evidence import cover, STOCK
from route_audit import hlp
from jiangnan_data import digest

coast, tiles, polish = previous.coast, previous.tiles, previous.coast.polish
X, Y, TX, CM, LIST, LOGIC = previous.X, previous.Y, previous.TX, previous.CM, previous.LIST, previous.LOGIC
ROIS = {name: (q0,q1,r0,r1) for name,(q0,r0,q1,r1) in
        json.loads((OUT/'rois.json').read_text())['rois'].items()}

CLIFFS = {
    'donglai_port': (1704,471,1705,472),
    'donglai_outer': (1738,465,1739,466),
    'liaodong_bay': (1739,522,1740,525),
    'liaodong_inner': (1752,514,1754,515),
}
# Keep native water paths through four notches where a rounded rim would
# otherwise pinch off the existing water into a small disconnected pond.
WATERLINE_HOLDS = {
    'kyushu': [(1848,1855,405,413),(1869,1877,409,417),(1867,1874,382,391)],
    'dongting_lake': [(1604,1611,352,361)],
}
CLIFF_AUX = {'donglai_north': (1712.5,1718.5,477.5,483.2),
             'liaodong_outer': (1766,1771,510.5,516)}
ROAD = ('road', 'river_crossing', 'forest')
SQUARE = np.ones((3,3),bool)
LAKE_RIDGES = ((1595.0,1596.0,345.7,352.3),(1587.9,1589.0,344.1,347.2))


def guard():
    import shutil
    for directory in (R, R/'out', OUT, W, R/'out/build/east_geo/w23'):
        coast.require(not any((directory/name).exists() for name in ('USER_HOLD','HOLD_GAME')),
                      f'STOP HOLD in {directory}')
    coast.require(shutil.disk_usage(OUT).free >= 40*1024**3, 'STOP free disk below 40 GiB')


def native_box(yy, xx, bounds):
    q0,q1,r0,r1 = bounds
    return (yy[:,None] >= (880-r1)*8) & (yy[:,None] < (880-r0)*8) & (xx[None,:] >= q0*8) & (xx[None,:] < q1*8)


def feather(mask, radius):
    return polish.smoothstep(ndi.distance_transform_edt(mask).astype('f4') / np.float32(radius))


def radius_of(mask):
    if not mask.any():
        return np.full(mask.shape, np.inf, 'f4')
    return ndi.distance_transform_edt(~mask).astype('f4')


def fade(distance, inner, outer):
    return polish.smoothstep((np.float32(outer)-distance)/np.float32(outer-inner))


def scalar_field(dry):
    return (ndi.distance_transform_edt(dry)-ndi.distance_transform_edt(~dry)).astype('f4')


def blend(a,b,weight):
    return a+(b-a)*weight


def round_shore(depth, sdf, guide, width):
    smoothed = ndi.gaussian_filter(np.clip(depth,-1600,2000),np.float32(2.6))
    ramp = np.clip(guide*np.float32(64),-850,850)
    near = fade(np.abs(guide),5,13)
    target = blend(smoothed,ramp,near)
    return blend(depth,target,fade(np.abs(sdf),width*.55,width))


def segment_distance(yy, xx, coordinates):
    x = xx[None,:].astype('f4') / 8
    y = 880 - yy[:,None].astype('f4') / 8
    squared = np.full((len(yy),len(xx)), np.inf,'f4')
    for (ax,ay),(bx,by) in zip(coordinates, coordinates[1:]):
        vx,vy = np.float32(bx-ax),np.float32(by-ay)
        u = np.clip(((x-ax)*vx+(y-ay)*vy)/(vx*vx+vy*vy),0,1)
        np.minimum(squared,(x-ax-u*vx)**2+(y-ay-u*vy)**2,out=squared)
    return np.sqrt(squared)*np.float32(8)


def placement_masks(model,p,h,t,work):
    a=coast.audit(BASE,work)
    groups=json.loads((TASKS/'e31_strait_coasts/out/island_cells.json').read_text())
    for key in ('att_reg_tsushima','att_reg_iki','att_reg_india_anuradhapura'):
        rr,qq=np.nonzero(model.s.region==model.s.keys.index(key))
        core=set(zip(qq.tolist(),rr.tolist()))
        groups.setdefault(key,{'core':[],'guard':[]})
        groups[key]['core']+=list(core)
        groups[key]['guard']+=list(
                                    {n for q,r in core for n in model.neighbors((q,r))}-core)
    island=coast.island_mask(h.shape,groups)
    fixed=island.copy()
    for site in a.sites:
        sy,ey,sx,ex=a.bounds(site,5)
        if not any(sy<b and ey>a0 and sx<d and ex>c for a0,b,c,d in map(coast.pixels,ROIS.values())):
            continue
        footprint,_=coast.site_footprint(a,site,(sy,ey,sx,ex))
        fixed[sy:ey,sx:ex] |= ndi.binary_dilation(footprint,iterations=2)
    berths={model.berth(k) for k,v in model.records.items() if v.kids()[15].value and v.kids()[18].value!=65535}
    temp=work/'local_hlp.esf'
    temp.write_bytes(model.read('hlp_data.esf'))
    nodes=hlp.parse_leaves(hlp.read_file(temp)[1]).nodes
    temp.unlink()
    landing={tuple(portal['seg'][2:]) for node in nodes for portal in node['portals']
             if portal['f1']==1}
    # A full native cell around actual ports and disembarkation endpoints.
    for q,r in (berths|landing|set(model.s.anchors.values())):
        if any(a-1<=q<b+1 and c-1<=r<d+1 for a,b,c,d in ROIS.values()):
            y=8*(880-r)
            fixed[y-5:y+6,q*8-1:q*8+9]=True
    _,_,_,py,px=coast.marker_coordinates(previous.read(p,previous.PROPS))
    sys.path.insert(0,str(R/'out/build/east_geo/w21/trees'))
    import parse as tree
    temp=work/'trees.bin'
    temp.write_bytes(model.read('trees.campaign_tree_list'))
    head, records=tree.read(temp)
    temp.unlink()
    ground_fixed=fixed.copy()
    for tag,box in ROIS.items():
        y0,y1,x0,x1=coast.pixels(box)
        sites=np.zeros((y1-y0,x1-x0),bool)
        choose=(py>=y0)&(py<y1)&(px>=x0)&(px<x1)
        sites[py[choose].astype('i4')-y0,px[choose].astype('i4')-x0]=True
        trees=np.zeros_like(sites)
        for _,rec in records:
            x=(rec['x']/head[2]*h.shape[1]).astype('i4')
            y=((1-rec['z']/head[3])*h.shape[0]).astype('i4')
            take=(y>=y0)&(y<y1)&(x>=x0)&(x<x1)
            trees[y[take]-y0,x[take]-x0]=True
        vegetation=ndi.binary_dilation(trees,iterations=2)
        if tag=='dongting_lake':
            # Existing tree records are immutable. Their small footprint on
            # the false linear embankments does not pin those waterline samples.
            yy,xx=np.arange(y0,y1),np.arange(x0,x1)
            vegetation &= ~np.logical_or.reduce([native_box(yy,xx,b) for b in LAKE_RIDGES])
        fixed[coast.crop(box)] |= vegetation|ndi.binary_dilation(sites,iterations=2)
        # The repaired channel follows existing water cells. A rectangular road
        # stamp may include water; only protect its dry, walkable approaches.
        local = np.zeros(sites.shape,bool)
        for i in coast.overlap(t,box):
            if not str(t[7][i]).startswith(ROAD):
                continue
            y,x,w,hh=map(int,np.array([a[i] for a in t[3:7]])*4)
            local[max(0,y-y0):y+hh-y0,max(0,x-x0):x+w-x0]=True
        if tag=='jiankang_channel':
            yy,xx=np.arange(y0,y1),np.arange(x0,x1)
            q,r=logic_coordinates(yy,xx)
            local &= ~model.s.logic[r[:,None],q]
        ground_fixed[coast.crop(box)] |= local
        fixed[coast.crop(box)] |= local
    return island,ground_fixed,fixed


def logic_coordinates(yy,xx):
    return (xx//8,880-(yy+4)//8)


def flags_in(box,flags):
    y0,y1,x0,x1=coast.pixels(box)
    return [(x,y) for issue in flags for x,y in issue['tile_points']
            if x0<=x*4<x1 and y0<=y*4<y1]


def pool(a, f=np.any):
    ny,nx=a.shape
    return f(a.reshape(ny//4,4,nx//4,4),axis=(1,3))


def target_height(tag,yy,xx,dep,line,raw,old_h,s,model):
    dry=dep>=0
    sdf=scalar_field(dry)
    q,r=logic_coordinates(yy,xx)
    logic_water=model.s.logic[r[:,None],q]
    if tag=='kyushu':
        old=old_h[np.ix_(yy,xx)].astype('f4')-line
        shore=ndi.gaussian_filter(np.clip(sdf,-22,22),np.float32(3.5))
        old_sdf=ndi.gaussian_filter(np.clip(scalar_field(old>=0),-22,22),np.float32(4.0))
        near_changes=fade(radius_of(dry!=(old>=0)),8,28)
        # Shoreline guide, bounded to a few native samples. The current shore
        # controls the shape where the older one would recreate a channel.
        steer=near_changes*np.float32(.52)*np.clip(old_sdf-shore,-8,8)
        blocked=((1885,1901,426,430),(1921,1930,432,434),(1871,1873,410,413),
                 (1871,1875,420,421),(1858,1860,400,401))
        for box in blocked:
            steer*=polish.smoothstep(radius_of(native_box(yy,xx,box))/8)
        core=native_box(yy,xx,(1841,1938,392,447)) | (near_changes>.07)
        target=round_shore(dep,sdf,shore+steer,14)
        return blend(dep,target,feather(core,10)),None
    if tag=='dongting_lake':
        core=native_box(yy,xx,(1578,1608,343,359))
        guide=ndi.gaussian_filter(np.clip(sdf,-20,20),np.float32(3.9))
        target=round_shore(dep,sdf,guide,16)
        ridges=np.logical_or.reduce([native_box(yy,xx,b) for b in LAKE_RIDGES])
        weight=fade(radius_of(ridges & dry),1,8)
        target=blend(target,np.minimum(target,-90),weight)
        return blend(dep,target,feather(core,7)),None
    if tag=='yellow_river_mouth':
        core=native_box(yy,xx,(1678.2,1691.3,477.65,485.4))
        guide=ndi.gaussian_filter(np.clip(sdf,-22,22),np.float32(4.8))
        target=round_shore(dep,sdf,guide,19)
        # Trim shallow, rectangular fringes. Keep the connected delta bar
        # and its clearly elevated crest as one sand body.
        bar=native_box(yy,xx,(1680,1690.3,478.1,484.75))
        shallow=np.clip((290-dep)/330,0,1)*feather(bar,8)
        target=blend(target,np.minimum(target,-95),shallow)
        return blend(dep,target,feather(core,8)),None
    if tag=='xiangping_shoal':
        core=native_box(yy,xx,(1722.8,1729.4,503.3,509.8))
        guide=ndi.gaussian_filter(np.clip(sdf,-18,18),np.float32(3.8))
        target=round_shore(dep,sdf,guide,14)
        trim=np.clip((240-dep)/330,0,1)*logic_water
        target=blend(target,np.minimum(target,-95),trim)
        return blend(dep,target,feather(core,9)),None
    if tag=='jiankang_channel':
        dist=segment_distance(yy,xx,[(1683.10,390.50),(1683.75,390.91),(1684.26,391.36),
                                     (1684.62,391.83),(1685.15,392.08),(1685.83,392.21),
                                     (1686.32,392.40)])
        calm=np.minimum(dep,np.clip((dist-5)*60-80,-445,-80))
        return blend(dep,calm,fade(dist,4.5,9.5)),None
    if tag in CLIFFS or tag in CLIFF_AUX:
        box=ROIS[tag]
        y0,_,x0,_=coast.pixels(box)
        mask=np.zeros(dep.shape,bool)
        for x,y in flags_in(box,STRETCH_FLAGS):
            mask[y*4-y0:y*4-y0+4,x*4-x0:x*4-x0+4]=True
        if tag in CLIFF_AUX:
            # Independent near-bank look windows. Only soften actual sharp
            # faces or steps inside these windows, even below gate threshold.
            jump=np.maximum(np.abs(raw-np.roll(raw,2,0)),np.abs(raw-np.roll(raw,2,1)))
            mask |= (jump>=1700) & native_box(yy,xx,CLIFF_AUX[tag])
        weight=fade(radius_of(mask),5,17)
        softened=ndi.gaussian_filter(np.clip(dep,-7200,18000),np.float32(3.2))
        candidate=blend(dep,softened,weight*np.float32(.83))
        candidate=np.where(dry,np.maximum(1,candidate),np.minimum(-1,candidate))
        rock=pool(mask | ((radius_of(mask)<3)&dry))
        return candidate,rock
    return dep,None


def protect_landwet(yy,xx,raw,proposal,surface,model):
    """Prevent new wet walkable bins using the same origin and threshold as LANDWET."""
    q,r=xx[::8]//8,879-yy[::8]//8
    walk=(model.s.ppd[r[:,None],q]==0) & ~model.s.logic[r[:,None],q]
    check=lambda z:(z<surface).reshape(len(r),8,len(q),8).sum((1,3))>=32
    risk=walk & check(proposal) & ~check(raw)
    if risk.any():
        # Revert only waterline crossings in affected bins. The rest of the
        # profile remains rounded; polish subsequently pins the chosen phase.
        select=risk[np.arange(len(yy))[:,None]//8,np.arange(len(xx))//8]
        changed=select & (proposal<surface) & (raw>=surface)
        proposal[changed]=np.ceil(surface[changed]).astype('<u2')
    return int(risk.sum())


def short_drop(a):
    dy=np.abs(np.diff(a,n=1,axis=0,prepend=a[:1]))
    dx=np.abs(np.diff(a,n=1,axis=1,prepend=a[:,:1]))
    return np.maximum(dx,dy)


def shape_terrain(p,t,h,s,model,fixed):
    old_p=coast.Pack(REFERENCE/X)
    old=coast.raster(old_p,'lf_height_map.dds')
    surface=polish.full_water_level(s)
    proposal=np.array(h)
    keep=np.ones(h.shape,bool)
    rock={}
    for tag,box in ROIS.items():
        guard()
        yy,xx,dep,raw,line=coast.terrain(box,h,s)
        sl=coast.crop(box)
        local,rock[tag]=target_height(tag,yy,xx,dep,line,raw.astype('f4'),old,s,model)
        free=(~fixed[sl])
        rim=np.pad(np.ones(raw.shape,bool),1)
        weight=feather(free,6)*feather(rim,13)[1:-1,1:-1]
        original=raw.astype('f4')
        if tag in ('kyushu','dongting_lake'):
            # The signed-distance ramp is for low, square shore shelves. A
            # cliff under it would be replaced by an abrupt lip at the feather.
            natural_faces=short_drop(original)>740
            away=polish.smoothstep((radius_of(natural_faces)-3)/10)
            if tag=='dongting_lake':
                ridges=np.logical_or.reduce([native_box(yy,xx,b) for b in LAKE_RIDGES])
                away=np.maximum(away,fade(radius_of(ridges),0,4))
            weight*=away
            local=dep+np.clip(local-dep,-385,385)
            if tag=='dongting_lake':
                # This range encloses an isolated thin lip, so keep the
                # sculpting weight on each exposed pixel through the lip itself.
                weight=np.where(ridges&(dep>=0)&free,np.float32(1),weight)
        new=blend(original,local+line,weight)
        # With cliff ramps, pin the waterline at native sampling as well as
        # the interpolated surface used by the full-resolution preview.
        if tag in CLIFFS or tag in CLIFF_AUX or tag in WATERLINE_HOLDS:
            y0,y1,x0,x1=coast.pixels(box)
            full,half=polish.water_levels(s,surface,(y0,y1,x0,x1))
            _,lo,hi=polish.wet_limits(raw,full,half,(y0,y1,x0,x1))
            pinned=np.clip(new,lo,hi)
            if tag in WATERLINE_HOLDS:
                hold=np.logical_or.reduce([native_box(yy,xx,b) for b in WATERLINE_HOLDS[tag]])
                new=blend(new,pinned,feather(hold,8))
            else:
                new=pinned
        new=np.clip(np.rint(new),0,65535).astype('<u2')
        n=protect_landwet(yy,xx,raw,new,surface[sl],model)
        proposal[sl]=new
        keep[sl]=new==raw
        print('HEIGHT',tag,int((new!=raw).sum()),'wet/dry',int(((dep>=0)!=(new>=line)).sum()),'walkable bins held',n,flush=True)
    boxes=polish.pixel_boxes(h,proposal,[(r0,r1,q0,q1) for q0,q1,r0,r1 in ROIS.values()])
    types,cliffs=polish.protected_geometry(p)
    pads=polish.prop_pads(p,None)
    final=proposal.copy()
    for (y0,y1,x0,x1),box in polish.blocks(boxes):
        guard()
        sub=np.s_[y0-box[0]:y1-box[0],x0-box[2]:x1-box[2]]
        values,_=polish.edit_block(proposal,box,polish.roi_weights(box,boxes),s,surface,types,cliffs,
                                   keep,pads,12,np.float32(102))
        final[y0:y1,x0:x1]=values[sub]
    coast.require(polish.verify_geometry(h,proposal,final,boxes),'terrain_polish geometry')
    coast.require(np.array_equal(h[keep],final[keep]),'terrain_polish reached frozen samples')
    print('TERRAIN_POLISH_LAST PASS',int((proposal!=final).sum()),flush=True)
    return final,rock


STRETCH_FLAGS=json.loads((AUDIT/'evidence/stretch_V3.json').read_text())['flags']


def tile_options(definitions,lakes):
    alpha=tiles.clip_for(lakes)
    by_donor=defaultdict(list)
    for d in definitions.values():
        if d.family=='sbank31' and tiles.SHORE_VARIANT.search(d.path):
            name=d.path.rsplit('\\',1)[-1].split('_1x1_s')[0].removeprefix('1x1_')
            by_donor[name].append(d)
    @lru_cache(maxsize=None)
    def options(donor):
        names=[tiles.SEA,coast.GROUND_PATH+donor+'\\1x1']
        masks=[np.zeros((4,4),bool),np.ones((4,4),bool)]
        for definition in by_donor[donor]:
            mask=alpha(definition.alpha)
            dy,dx=np.array(mask.shape)//3
            core=mask[dy:2*dy,dx:2*dx]
            names.append(definition.path)
            masks.append(np.asarray(Image.fromarray(core).resize((4,4),Image.Resampling.BILINEAR))>=128)
        return names,np.stack(masks)
    return options


def terrain_owner(t,d,i):
    """Only whole ordinary ground stamps can be subdivided."""
    width,height=t[5][i],t[6][i]
    return width==height and (width==1 or not (set(d[t[8][i]].mask)-{'1'}))


def tile_plan(p,lakes,d,t,h,new,s,fixed,island,rock):
    options=tile_options(d,lakes)
    consumed=defaultdict(set)
    insert=defaultdict(list)
    remove={}
    culling={}
    counts={}
    for tag,box in ROIS.items():
        guard()
        yy,xx,dep,raw,line=coast.terrain(box,h,s)
        y0,x0=int(yy[0]),int(xx[0])
        local=new[coast.crop(box)]
        depth=local.astype('f4')-line
        land,water,ids=cover(t,d,lakes,box,pitch=1)
        enclosed=coast.enclosed_records(t,box)
        changed=local!=raw
        shoreline=np.abs(scalar_field(depth>=0))<=13
        scope=native_box(yy,xx, (1841,1938,392,447)) if tag=='kyushu' else np.ones(raw.shape,bool)
        aim=ndi.binary_dilation(changed,iterations=4) & (shoreline | ((dep>=0)!=(depth>=0)))
        # Keep artwork corrections local even where the geometry was already wet.
        if tag=='kyushu':
            mismatch=((land[1]>=0)|(land[6]>=0)) & (depth<0)
            aim |= scope & (shoreline | (dep>-400)) & mismatch & (radius_of(changed)<12)
        if tag=='yellow_river_mouth':
            sandbar=native_box(yy,xx,(1679.75,1690.7,477.75,485.1))
            aim |= sandbar & ((depth>=0)|(land[1]>=0)|(land[6]>=0)) & (radius_of(changed)<12)
        if tag in ('jiankang_channel','dongting_lake','xiangping_shoal'):
            aim |= changed & ((land[1]>=0)|(land[6]>=0)) & (depth<0) & (dep>=0)
        candidates=pool(aim)
        stone=rock[tag]
        if stone is not None:
            # The cliff and landward shoulder are retiled together in both layers.
            candidates=stone
        frozen=pool(fixed[coast.crop(box)])
        counts[tag]=Counter()
        layer7=ids[(t[2]['a'][ids]==7) & (t[7][ids]=='sea_coast')]
        for i in layer7:
            if not enclosed[i]:
                continue
            y,x,w,hh=map(int,np.array([v[i] for v in t[3:7]])*4)
            if tag=='lulong_port' and tiles.key_of(t[2][i])==(3387,741,7):
                # This ground-only foam stamp has a rectangular free edge
                # in water. The berth height and all actual port props stay.
                remove[int(i)]=tag
                counts[tag]['loose_coast_decals_removed']+=1
            elif tag=='kyushu' and not island[y:y+hh,x:x+w].any():
                z=depth[y-y0:y-y0+hh,x-x0:x-x0+w]
                if (z<0).all() and (z<-45).mean()>.8:
                    remove[int(i)]=tag
                    counts[tag]['submerged_coast_decals_removed']+=1
        if not candidates.any():
            print('TILES',tag,dict(counts[tag]),flush=True)
            continue
        for layer in coast.GROUND:
            owners=defaultdict(list)
            stamps=ids[t[2]['a'][ids]==layer]
            for i in stamps:
                y,x,w,hh=map(int,(v[i] for v in t[3:7]))
                for a in range(max(y,y0//4),min(y+hh,(yy[-1]+1)//4)):
                    for b in range(max(x,x0//4),min(x+w,(xx[-1]+1)//4)):
                        owners[a,b].append(int(i))
            for j,k in zip(*np.nonzero(candidates)):
                cell=np.s_[4*j:4*j+4,4*k:4*k+4]
                y,x=y0//4+j,x0//4+k
                group=owners[y,x]
                make_rock=stone is not None and stone[j,k]
                if frozen[j,k] and not make_rock:
                    continue
                # Do not rebuild a larger stock stroke through a road or a frozen
                # island even if an individual child is outside the footprint.
                if any(not enclosed[i] or str(t[7][i]).startswith(ROAD)
                       or not terrain_owner(t,d,i)
                       or (not make_rock and fixed[coast.tile_rect(t,i)].any()) for i in group):
                    counts[tag]['frozen_tile_cells']+=1
                    continue
                prev=land[layer][cell]>=0
                visible=depth[cell]>=0
                if not group and not visible.any():
                    continue
                if make_rock:
                    if not group or not visible.any():
                        continue
                    asset=coast.GROUND_PATH+'rock09\\1x1'
                else:
                    families=Counter(t[7][i] for i in group)
                    harvest=land[layer][max(0,4*j-12):4*j+16,max(0,4*k-12):4*k+16]
                    regional=Counter(t[7][harvest[harvest>=0]])
                    if layer==1:
                        donor='grass_01'
                    else:
                        donor=next((str(f) for f,_ in (families+regional).most_common()
                                    if f.startswith(('grass_','mud_','sand_'))),'grass_04')
                    rebar = tag=='yellow_river_mouth' and sandbar[4*j:4*j+4,4*k:4*k+4].any()
                    if rebar:
                        donor='sand_03'
                    names,masks=options(donor)
                    # Keep an unbroken stock sand cap on the bar and
                    # use alpha at the margin. Lower layer still stays grass.
                    if rebar and layer==1:
                        names,masks=options('grass_01')
                    scores=1.3*(~masks&visible).sum((1,2))+1.8*(masks&~visible).sum((1,2))
                    best=int(np.argmin(scores))
                    old=1.3*(~prev&visible).sum()+1.8*(prev&~visible).sum()
                    if scores[best]>=old and not (rebar and group):
                        continue
                    asset=names[best]
                pick=max(group) if group else int(stamps[np.argmin((t[3][stamps]-y)**2+(t[4][stamps]-x)**2)])
                newrow=t[2][pick].copy()
                newrow['pos']=(y<<16)|x
                newrow['f']=16
                tiles.cull(newrow,new,y,x,1,1)
                for i in group:
                    consumed[i].add((y,x))
                insert[(tag,pick if group else None)].append((asset+'\\aa',newrow))
                counts[tag]['rock_cells' if make_rock else 'shore_cells']+=1
        for i in ids[enclosed[ids] & np.isin(t[2]['a'][ids],coast.GROUND)]:
            if i in consumed or str(t[7][i]).startswith(ROAD) or fixed[coast.tile_rect(t,i)].any():
                continue
            y,x,w,hh=map(int,(v[i] for v in t[3:7]))
            ya,yb=max(0,y*4-y0-9),max(0,(y+hh)*4-y0+9)
            xa,xb=max(0,x*4-x0-9),max(0,(x+w)*4-x0+9)
            if not changed[ya:yb,xa:xb].any():
                continue
            row=t[2][i].copy()
            tiles.cull(row,new,y,x,w,hh)
            if row.tobytes()!=t[2][i].tobytes():
                culling[i]=(tiles.name_of(t,i),row)
                counts[tag]['ground_bounds']+=1
        print('TILES',tag,dict(counts[tag]),flush=True)
    def describe(name,row):
        return {'key':tiles.key_of(row),'record':tiles.signature_row(row,name)}
    result={}
    for tag,box in ROIS.items():
        edits=[]
        allowed=coast.enclosed_records(t,box)
        for i in sorted(set(consumed)|set(remove)|set(culling)):
            if not allowed[i]:
                continue
            y,x,w,_=map(int,(v[i] for v in t[3:7]))
            name=tiles.name_of(t,i)
            children=[] if w==1 or i in remove or i in culling else tiles.split(name,t[2][i],consumed[i],y,x,w,d)
            parts=[]
            for asset,row,py,px,ww,hh in children:
                tiles.cull(row,new,py,px,ww,hh)
                parts.append((asset,row))
            parts+=insert[tag,i]
            if i in culling:
                parts.append(culling[i])
            edits.append({'key':tiles.key_of(t[2][i]),'before':tiles.signature_row(t[2][i],name),
                          'after':[describe(asset,row) for asset,row in parts]})
        result[tag]={'replace_or_remove':edits,'add':[describe(asset,row) for asset,row in insert[tag,None]]}
    return result


def wet_mask(model, heights, surface):
    z=heights[4::2,::2][::-1]
    s=surface[2:][::-1].astype('i4')*4
    assert z.shape==model.wet().shape
    return z<np.maximum(s,3522)


def preflight(model,h,s,new):
    old=model.wet()
    wet=wet_mask(model,new,s)
    old_flags=json.loads((AUDIT/'evidence/frag_V3.json').read_text())
    print('WATER_AUDIT_BASE',old_flags.keys(),'mask delta',int((old!=wet).sum()),flush=True)
    full=tuple(old_flags['box'])
    found,_=frag.audit(model.s,full,wet=wet)
    diff=frag.regression(found['flags'],old_flags['flags'])
    coast.save_json(OUT/'frag_preflight.json',diff)
    for kind in ('new','worse'):
        print('FRAG_PREFLIGHT',kind,len(diff[kind]),[(v['kind'],v['box'],v['size_hexes']) for v in diff[kind]],flush=True)
    coast.require(not diff['new'] and not diff['worse'],'Proposed coastline adds fragmentation')


def plan(work):
    p,l,d,h,s=coast.inputs(BASE)
    t=coast.tile_inventory(p,d)
    model=Map('V3')
    island,ground_fixed,height_fixed=placement_masks(model,p,h,t,work)
    new,rock=shape_terrain(p,t,h,s,model,height_fixed)
    preflight(model,h,s,new)
    edits=tile_plan(p,l,d,t,h,new,s,ground_fixed|island,island,rock)
    return p,l,d,t,h,s,new,island,ground_fixed,height_fixed,edits


if __name__=='__main__':
    work=Path(sys.argv[1])
    work.mkdir(exist_ok=True)
    p,l,d,t,h,s,new,island,ground_fixed,height_fixed,edits=plan(work)
    for tag,box in ROIS.items():
        np.save(work/(tag+'.npy'),new[coast.crop(box)])
    coast.save_json(work/'edits.json',edits)

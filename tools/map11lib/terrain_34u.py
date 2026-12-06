# Vendored 11-25 into tools/map11lib from out/codex_tasks/f23_huanghe_banks/out/terrain_34u.py
"""Build local terrain edits for look34u. Coordinates are in expanded south-origin map hexes."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[1])  # repo root
from pathlib import Path
import argparse
import json
import sys

HERE = Path(_AUH_ROOT + '/out/codex_tasks/f23_huanghe_banks/out')
LIB = Path(__file__).resolve().parent
TASKS = HERE.parents[1]
F17 = TASKS/'f17_water_steps/out'
F21 = TASKS/'f21_shallow_water/out'
sys.path[:0] = [str(LIB)]
from water_grid import CM, R8, EAST, TX, X, Terrain, T, bounds, ndi, np, section
from coast_and_pilot import yellow_sections
from measure import plane
from shelf import smoothstep
from scipy.spatial import cKDTree

RIVER = (1588, 1698, 424, 493)
YELLOW = (1664, 1712, 460, 493)
YANGTZE = (1696, 1743, 380, 410)
TIANSHAN = (1152, 1220, 485, 526)
WL = 6732
TILE_PX = 4
TREE = CM + 'display\\trees\\trees.campaign_tree_list'
TILE = TX + 'terrain.tile_list'
ROAD_TILE = ('roads', 'roads_climate', 'river_crossing')
FOOTPRINTS = R8/'data/footprints_world09i_x09i.json'
ROADS = EAST/'w23/div09/n11/final_v20i/road_cells_09.npy'
FORDS = R8/'geo/ferry_cells.json'
FITTED = R8.parents[2]/'tiles/fitted_sizes.json'


def grid(box):
    y0,y1,x0,x1 = bounds(box)
    yy,xx = np.mgrid[y0:y1,x0:x1]
    return xx,yy


def signed(mask):
    return ndi.distance_transform_edt(mask) - ndi.distance_transform_edt(~mask)


def protect(terrain, box):
    xx,yy=grid(box)
    y0,y1,x0,x1=bounds(box)
    keep=np.zeros(xx.shape,bool)
    def rect(xa,xb,ya,yb):
        if xa<x1 and xb>x0 and ya<y1 and yb>y0:
            keep[max(ya-y0,0):min(yb-y0,y1-y0),max(xa-x0,0):min(xb-x0,x1-x0)] = True

    for fp in json.loads(FOOTPRINTS.read_text()).values():
        for c,r in fp.get('all',[]):
            rect(c*8-3,c*8+11,(880-r)*8-7,(880-r)*8+7)
    for c,r in np.load(ROADS):
        c,r=int(c),int(r)
        rect(c*8,c*8+8,(880-r)*8-4,(880-r)*8+4)
    for c,r in json.loads(FORDS.read_text()).values():
        x,y=round(c*8+4),round((880-r)*8)
        rect(x-7,x+8,y-7,y+8)
    fit=json.loads(FITTED.read_text())
    route=(terrain.records['a']==7)&np.isin(terrain.family,ROAD_TILE)
    for i in np.flatnonzero(route & terrain.overlap(box)):
        x,y=4*int(terrain.cols[i]),4*int(terrain.rows[i])
        extent=4*(fit.get(terrain.names[terrain.records['s'][i]]) or terrain.size[i])
        rect(x,x+extent,y,y+extent)

    # Keep existing scenery and emitter anchors on their shipped ground.
    sys.path.insert(0,str(EAST/'w23/world'))
    from west_landmarks import MARKERS, MARKER_KX, MARKER_KZ, marker_data
    for leaf in MARKERS:
        _, records, _ = marker_data(terrain.payload(TX+leaf),leaf)
        for x,_,z in records['m'][:,3,:3]:
            x,y=round(float(x)*MARKER_KX*4),round(7040-float(z)*MARKER_KZ*4)
            rect(x-2,x+3,y-2,y+3)
    return keep


def native_water(terrain, box):
    old=section(terrain.height,box)
    raw=section(terrain.surface[0],box,2).repeat(2,0).repeat(2,1).astype(np.int32)*4
    return old<raw,raw


def bank(terrain, box, keep):
    old=section(terrain.height,box).astype(np.float32)
    xx,yy=grid(box)
    stations,path=yellow_sections()
    lines=np.linspace(0,stations[-1],round(stations[-1]*10)+1)
    route=np.column_stack([np.interp(lines,stations,path[:,i]) for i in range(2)])
    route_dist,nearest=cKDTree(route).query(np.stack((xx,yy),-1))
    along=lines[nearest]
    wet,raw=native_water(terrain,box)
    river=wet&(raw==WL)&(route_dist < (5+2.5*smoothstep((along-79)/18))*8)
    near,origin=ndi.distance_transform_edt(~wet,return_indices=True)
    nearest_river=river[tuple(origin)]
    run=smoothstep((along+.65)/1.65)*(1-smoothstep((along-96)/10))
    clearance=smoothstep(ndi.distance_transform_edt(~keep)/8)
    margin=4*8
    inner_fit=ndi.gaussian_filter((~wet & (near>=margin)).astype(np.float32),19)
    plain=ndi.gaussian_filter(old*(~wet & (near>=margin)),19)/np.maximum(inner_fit,1e-4)
    plain=np.maximum(plain,old)
    slope=smoothstep((near-.5)/(margin-.5))
    target=WL+95+slope*(plain-WL-95)
    lowered=old-run*clearance*np.maximum(old-target,0)*nearest_river
    lowered[(near>margin)|wet]=old[(near>margin)|wet]
    bbox=bounds(box)
    # Downward moves retain the baseline dry samples across every relevant sea mip.
    for m in range(5):
        surface=plane(terrain.surface[m],bbox,2<<m)
        lowered=np.maximum(lowered,np.where(old>=surface,np.ceil(surface),old))
    lowered=np.maximum(lowered,np.where(wet,old,raw))
    lowered=np.minimum(lowered,old)
    broad=(near<=8.5)&nearest_river&(run>.12)
    width=7.2+1.15*np.sin(along*.47)+.75*np.cos(along*.83)
    rim=(near<=width)&nearest_river&(run>.22)&~keep&~wet
    result=np.rint(lowered).astype(np.uint16)
    for start,stop in ((0,20),(20,40),(40,60),(60,80),(80,106)):
        stretch=(along>=start)&(along<stop)
        n=np.count_nonzero(stretch&(result!=old))
        n_rim=np.count_nonzero(stretch&rim)
        assert n>0 and n_rim>0,(start,stop,n,n_rim)
        print('BANK_STRETCH',start,stop,n,'height samples',n_rim,'light-rim samples')
    return result,rim,broad,near,nearest_river


def shoal_field(box, points, widths):
    xx,yy=grid(box)
    xyz=np.array(points)
    t=np.arange(len(points),dtype=float)
    from scipy.interpolate import PchipInterpolator
    s=np.linspace(0,t[-1],145)
    track=np.column_stack([PchipInterpolator(t,xyz[:,i])(s) for i in range(2)])
    dist,j=cKDTree(track).query(np.stack((xx/8,880-yy/8),-1))
    return np.interp(s,t,widths)[j]-dist


def estuary(terrain, box, height, keep, yellow):
    old=section(terrain.height,box)
    wet,raw=native_water(terrain,box)
    xx,yy=grid(box)
    c,r=xx/8,880-yy/8
    shore=ndi.distance_transform_edt(~wet)
    if yellow:
        # Soft-curved bar at the outlet; leave the deeper flow path on either side.
        field=shoal_field(box,[(1680.9,479.1),(1682.4,479.75),(1684.05,480.05),
                               (1685.5,480.65),(1686.25,481.25)],
                          [.18,.84,1.1,.62,.18])
        arm=(((c-1680)/11)**2+((r-477.5)/9)**2)<1
        cape=shoal_field(box,[(1679,482),(1681.1,483.0),(1683.3,484.1)],[.4,.10,.02])
        shallow_field=np.maximum(field,cape-1.1)
    else:
        # Use the existing mid-estuary island and extend its submerged tail.
        field=shoal_field(box,[(1719.6,388.9),(1722.05,389.1),(1724.2,389.8),
                               (1726.1,390.6),(1727.2,391.15)],
                          [.20,1.10,.85,.50,.15])
        arm=(((c-1717.5)/17.5)**2+((r-391.75)/8.15)**2)<1
        shallow_field=field
    clearance=smoothstep(ndi.distance_transform_edt(~keep)/9)
    blend=smoothstep((shallow_field+2.4)/2.1)*clearance
    desired=WL+np.clip(shallow_field*850,-3350,320)
    surface0=plane(terrain.surface[0],bounds(box))
    surface_cap=np.full(old.shape,65535.,np.float32)
    for m in range(5):
        surface=plane(terrain.surface[m],bounds(box),2<<m)
        surface_cap=np.minimum(surface_cap,np.where(old<surface,np.ceil(surface)-1,65535))
    lifted=height+np.maximum(desired-height,0)*blend
    # A small exposed Yellow River bar, with a shallow fore edge. The Yangtze
    # has a real dry island already, so only its surrounding seabed is raised.
    lip=(field>.08)&(clearance>=.99)&(raw==WL)&(surface0>=WL-8)
    allow_exposed=lip if yellow else np.zeros_like(wet)
    cap=np.where(allow_exposed,65535,np.minimum(surface_cap,raw-1))
    lifted=np.maximum(height,np.minimum(lifted,cap))
    result=np.where(wet & (raw==WL)&~keep,np.rint(lifted),height).astype(np.uint16)
    dry=result>=raw
    emerged=wet&dry
    # Brighten the two shoulders where the river separates into its bay and
    # the island/bar. The bright outline fades before the rest of the coast.
    new_shore=ndi.distance_transform_edt(dry)
    sea_edge=ndi.distance_transform_edt(~(wet&~emerged))
    island=((c-1721.8)**2+((r-389.1)*1.5)**2)<6.3 if not yellow else emerged
    rim=(dry&~keep&(arm&(new_shore<=9.0)&(shore<=10) | island))
    bed_sand=(wet&(field>-.88)&(result>=WL-1050)&~keep)
    clear=(dry&arm&(sea_edge<=8.5)) | emerged
    print('ESTUARY', 'yellow' if yellow else 'yangtze',
          'bright dry pixels',int(rim.sum()),'sandy submerged pixels',int((bed_sand&~dry).sum()),
          'new dry pixels',int(emerged.sum()),'shallower pixels',int((result>height).sum()))
    return result,rim,bed_sand,clear,emerged


def tile_pixels(mask):
    h,w=mask.shape
    return mask.reshape(h//4,4,w//4,4).sum((1,3))


def cover(terrain,box,layer):
    y0,y1,x0,x1=bounds(box,4)
    owned=np.full((y1-y0,x1-x0),-1,np.int32)
    ids=np.flatnonzero((terrain.records['a']==layer)&terrain.overlap(box))
    order=np.argsort(-terrain.size[ids],kind='stable')
    for i in ids[order]:
        y,x,k=terrain.rows[i]-y0,terrain.cols[i]-x0,terrain.size[i]
        owned[max(y,0):y+k,max(x,0):x+k]=i
    return owned


def tarim(terrain):
    owned=cover(terrain,TIANSHAN,6)
    family=np.where(owned>=0,terrain.family[np.maximum(owned,0)],'')
    grass=np.char.startswith(family,'grass')
    labels,_=ndi.label(grass,structure=np.ones((3,3),int))
    x0,_,_,r1=TIANSHAN
    patch=labels==labels[(r1-505)*2,(1185-x0)*2]
    assert labels[(r1-505)*2,(1185-x0)*2]>0 and 2300<patch.sum()<4200
    elev=section(terrain.height,TIANSHAN)[2::4,2::4].astype(np.float32)
    elev=ndi.gaussian_filter(elev,2.2)
    relief=elev-ndi.gaussian_filter(elev,12)
    relief/=max(1,np.std(relief[np.abs(signed(patch))<10]))
    y,x=np.indices(owned.shape)
    # Terrain-following inlets and lobes at several scales. Phase is fixed in
    # map space and only the isolated grass component participates.
    bend=3.4*np.sin(x/6.8+y/9.0)+2.5*np.cos(x/9.6-y/6.5)+1.5*np.sin((x+2*y)/8.3)
    small_bends=1.9*np.sin((x+.72*y)/3.4)+1.368*np.cos((y-.28*x)/3.1)
    edge=ndi.gaussian_filter(signed(patch),2.15)+bend+small_bends+3.4*np.tanh(relief*.8)
    size=int(patch.sum())
    candidates=patch|np.char.startswith(family,'sand')
    i4=ndi.distance_transform_edt(~patch)<12
    keep=(edge>=np.quantile(edge[candidates&i4],1-(.89*size)/np.count_nonzero(candidates&i4)))
    labels,_=ndi.label(keep&candidates&i4,structure=np.ones((3,3),int))
    old_core=patch&(edge>12)
    keep=np.isin(labels,np.setdiff1d(np.unique(labels[old_core]),[0]))
    # A broad dry-grass transition breaks the hard green/sand contrast where
    # the underlying slope is exposed. Leave adjacent rock and settlements.
    take=patch&~keep
    add=~patch&keep
    out=np.full(owned.shape,'',dtype='U16')
    out[take]='sand_03'
    out[take&(edge>-3.5)]='sand_04'
    out[add]='grass_03'
    state=grass.copy()
    state[take]=False
    state[add]=True
    print('TIANSHAN',size,'source grass tiles',int(take.sum()),'retreated',int(add.sum()),'extended')
    return out,patch,state,edge


def build_model(terrain, work):
    work.mkdir()
    height=np.lib.format.open_memmap(work/'height.npy',mode='w+',dtype='<u2',shape=terrain.height.shape)
    height[:]=terrain.height
    keep=protect(terrain,RIVER)
    river,rim,clear,dist,nearest=bank(terrain,RIVER,keep)
    section(height,RIVER)[:]=river
    areas={'river':(RIVER,rim,np.zeros_like(rim),clear,np.zeros_like(rim))}
    for label,box in (('yellow',YELLOW),('yangtze',YANGTZE)):
        new,bright,bed,trees,emerged=estuary(terrain,box,section(height,box),protect(terrain,box),label=='yellow')
        section(height,box)[:]=new
        areas[label]=(box,bright,bed,trees,emerged)
    for label,(box,bright,bed,trees,emerged) in areas.items():
        np.savez_compressed(work/(label+'.npz'),box=np.array(box),bright=bright,bed=bed,trees=trees,emerged=emerged)
    reshaped,old,new,field=tarim(terrain)
    np.savez_compressed(work/'tianshan.npz',box=np.array(TIANSHAN),proposed=reshaped,old=old,new=new,field=field)
    height.flush()
    for name,c,r in (('Mengjin',1601,438),('Baima',1631,446),('Lower',1667,470)):
        xx,yy=grid(RIVER)
        around=(abs(xx/8-c)<6)&(abs((880-yy/8)-r)<6)&nearest
        vals=[]
        for x0,x1 in ((.25,1),(1,2),(2,3),(3,4),(4,5)):
            sample=around&(dist>=x0*8)&(dist<x1*8)&~keep
            if sample.any():
                old=section(terrain.height,RIVER)[sample].astype(float)-WL
                new=river[sample].astype(float)-WL
                vals.append((round(float(np.median(old))),round(float(np.median(new)))))
        print('BANK_PROFILE',name,vals)
    print('MODEL_34U_PASS',flush=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('base',type=Path)
    p.add_argument('work',type=Path)
    args=p.parse_args()
    if not (args.base/'LOOK34T_READY').is_file():
        p.error('look34t is not ready')
    build_model(Terrain(args.base),args.work)


if __name__=='__main__':
    main()

# Vendored 11-25 into tools/map11lib from out/codex_tasks/f21_shallow_water/out/shelf.py
"""Model the open-ocean shelf and restore the existing near-shore tint channel."""
import argparse
import json
import struct
from pathlib import Path

from measure import BASE, HERE, SEA_PLANE, Terrain, TX, ceil_div, colour_for, ndi, np, plane
from water_grid import R8, T

EAST_COL = 1016
START = EAST_COL*8
HALO = 112
STRIP = 448
DEPTH_X = np.array([0,.125,.5,1,1.5,2,2.5,3.5,4.5,5.5,6.25])
DEPTH_Y = np.array([45,105,465,875,1260,1640,1960,2550,3320,4540,6200])
TINT_X = np.array([0,.7,1.6,2.7,4.5,7.5])
TINT_BGRA = np.array([[31,22,9],[31,22,9],[29,21,9],[25,18,8],[19,13,6],[10,6,2]])


def smoothstep(a):
    t=np.clip(a,0,1)
    return t*t*(3-2*t)


def marine(terrain):
    sea = terrain.surface[0][:,START//2:]
    submerged = (sea==SEA_PLANE//4)&(terrain.height[::2,START::2]<SEA_PLANE)
    labels, _ = ndi.label(submerged)
    border = np.unique(np.r_[labels[-32:,:].ravel(),labels[:,-32:].ravel()])
    border = border[border!=0]
    ocean = np.isin(labels,border)
    sizes = np.bincount(labels[ocean])
    assert sizes[1:].max() > 100000, 'ocean seed missed'
    print('OCEAN_HALFRES',np.count_nonzero(ocean),'edge components',len(border),flush=True)
    return ocean


def protection(terrain):
    h,w=terrain.height.shape
    keep=np.zeros((h,w-START),bool)

    def block(x0,x1,y0,y1):
        if x1>START and 0<=y0<h:
            keep[y0:min(y1,h),max(0,x0-START):min(x1,w)-START] = True

    footprints=json.loads((R8/'data/footprints_world09i_x09i.json').read_text())
    cells={tuple(xy) for fp in footprints.values() for xy in fp['all']}
    for x,y in cells:
        row=(880-y)*8
        block(x*8-8,x*8+16,max(0,row-12),row+12)
    fitted=json.loads((R8.parents[2]/'tiles/fitted_sizes.json').read_text())
    # Some west-anchored terrain tiles overhang the nominal east seam.
    # Preserve their entire height-bounds support as well as their anchors.
    extents=np.array([4*(fitted.get(name) or T.tile_size(name) or 1) for name in terrain.names])
    x=terrain.cols*4
    span=extents[terrain.records['s']]
    seam_records=np.flatnonzero((x<START)&(x+span+12>START))
    for i in seam_records:
        y=terrain.rows[i]*4
        block(x[i]-12,x[i]+span[i]+12,max(0,y-12),y+span[i]+12)
    crossings=np.flatnonzero((terrain.family=='river_crossing')&(terrain.records['a']==7))
    for i in crossings:
        y,x=terrain.rows[i]*4,terrain.cols[i]*4
        name=terrain.names[terrain.records['s'][i]]
        extent=4*(fitted.get(name) or T.tile_size(name) or 2)
        block(x-9,x+extent+9,max(0,y-9),y+extent+9)
    for x,y,_,_,radius in json.loads((R8/'geo/fords.json').read_text()):
        x,y,r=(x+.5)*8,(880-y)*8,(radius+.75)*8
        block(int(x-r),ceil_div(int(2*(x+r)),2),max(0,int(y-r)),int(y+r)+1)
    print('PROTECTION',len(cells),'settlement/slot cells',len(crossings),'crossing decals',
          len(seam_records),'west overhang tiles',int(keep.sum()),'east pixels',flush=True)
    return keep


def wet_distances(terrain,ocean,a,b):
    s=terrain.surface[0][a//2:b//2,START//2:].repeat(2,0).repeat(2,1)
    raw=s==SEA_PLANE//4
    raw &= terrain.height[a:b,START:]<SEA_PLANE
    wet=raw & ocean[a//2:b//2].repeat(2,0).repeat(2,1)
    if not wet.any() or wet.all():
        return wet, np.full(wet.shape,20,np.float32)
    dist = ndi.distance_transform_edt(wet).astype(np.float32)
    # Distance is measured from the notional texel boundary, halfway to dry.
    dist = (ndi.gaussian_filter(dist,1.4)-.5)/8
    return wet, np.maximum(dist,.025)


def strip_shelf(terrain,out,ocean,keep,start,stop):
    h,w=terrain.height.shape
    a,b=max(start-HALO,0),min(stop+HALO,h)
    wet,dist=wet_distances(terrain,ocean,a,b)
    if not wet.any():
        return 0,0,0
    px=(start,stop,START,w)
    scope=np.s_[start-a:stop-a,:]
    wet,dist=wet[scope],dist[scope]
    old=terrain.height[start:stop,START:]
    target = SEA_PLANE-np.interp(dist,DEPTH_X,DEPTH_Y).astype(np.float32)
    fade = 1-smoothstep((dist-4.1)/2.15)
    seam = smoothstep(np.arange(w-START,dtype=np.float32)/(18*8))[None,:]
    protected=keep[a:b]
    if protected.any():
        clearance=smoothstep(ndi.distance_transform_edt(~protected)[scope]/16)
    else:
        clearance=1
    rise = np.maximum(target-old,0)*fade*seam*clearance*wet
    proposed=np.rint(old+rise).astype(np.uint16)
    # Any previously wet pixel stays wet under the native/coarser sea mips.
    # Existing dry pixels cannot become wet because this edit is upward-only.
    limit = np.full(old.shape,65535,np.int32)
    for level in range(5):
        sea=plane(terrain.surface[level],px,2<<level)
        np.minimum(limit,np.where(sea>old,np.ceil(sea)-1,65535).astype(np.int32),out=limit)
        if level==0:
            proposed[sea<=old] = old[sea<=old]
    proposed=np.minimum(proposed,limit).astype(np.uint16)
    assert np.all(proposed>=old)
    assert not np.any((proposed!=old)&keep[start:stop])
    out[start:stop,START:]=proposed
    delta=proposed-old
    return int(np.count_nonzero(delta)),int(delta.max()),int(delta.sum(dtype=np.int64))


def tint_level0(terrain,new_height,ocean,keep):
    orig=colour_for(terrain)
    after=np.array(orig.view('u1').reshape(*orig.shape,4))
    h,w=terrain.height.shape
    tint_x=TINT_X
    for start in range(0,after.shape[0]*8,STRIP):
        stop=min(start+STRIP,after.shape[0]*8)
        a,b=max(start-HALO,0),min(stop+HALO,after.shape[0]*8)
        wet,dist=wet_distances(terrain,ocean,a,b)
        if not wet.any() or not (~wet).any():
            continue
        depth=np.maximum(0,SEA_PLANE-new_height[a:b,START:].astype(np.float32))
        # In open sea, palette returns to the old tint. Sample one texel beyond
        # the wet edge for continuity where the game interpolates the palette.
        weight=(1-smoothstep((dist-2.1)/5.4))*(1-.55*smoothstep((depth-1700)/3800))
        coast=~wet & (ndi.distance_transform_edt(~wet)<=8)
        if coast.any():
            weight[coast] = .9
            dist[coast] = 0
        weight*=wet|coast
        sl=np.s_[start-a:stop-a]
        shape=(int((stop-start)//8),8,int((w-START)//8),8)
        weight=weight[sl].reshape(shape).mean((1,3))
        weighted_dist=dist[sl].reshape(shape).mean((1,3))
        # Fade around settlement/port/crossing protections using a block max.
        hold=keep[a:b].reshape(((b-a)//8,8,(w-START)//8,8)).any((1,3))
        if hold.any():
            f=smoothstep((ndi.distance_transform_edt(~hold)-.5)/2)
            weight *= f[(start-a)//8:(stop-a)//8]
        weight *= smoothstep(np.arange(weight.shape[1])/18)[None,:]
        colour=np.stack([np.interp(weighted_dist,tint_x,TINT_BGRA[:,c]) for c in range(3)],axis=-1)
        view=after[start//8:stop//8,EAST_COL:,:3]
        view[:] = np.rint(view+np.maximum(colour-view,0)*weight[...,None]).astype(np.uint8)
    return after


def tint_mips(payload):
    h,w=struct.unpack_from('<II',payload,12)
    mips,=struct.unpack_from('<I',payload,28)
    assert struct.unpack_from('<I',payload,88)[0] == 32
    offset=128
    for _ in range(mips):
        level=np.frombuffer(payload,'u1',h*w*4,offset).reshape(h,w,4)
        yield level
        offset+=h*w*4
        h,w=max(h//2,1),max(w//2,1)
    assert offset==len(payload)


def protect_colour_cols(level):
    # Protect all west samples plus two full texels for interpolation near the seam.
    return (EAST_COL>>level)+2


def save_tint(terrain,top,output):
    payload=bytearray(terrain.payload(TX+'lf_sea_colour.dds'))
    dirty=None
    previous=None
    for i,level in enumerate(tint_mips(payload)):
        if i==0:
            modified=top
        else:
            h,w=level.shape[:2]
            iy=np.minimum(np.arange(2*h),dirty.shape[0]-1)
            ix=np.minimum(np.arange(2*w),dirty.shape[1]-1)
            cells=dirty[np.ix_(iy,ix)].reshape(h,2,w,2).any((1,3))
            cells[:,:protect_colour_cols(i)]=False
            y,x=np.where(cells)
            # Apply the local edit to the submitted parent mip mix. Alpha is retained.
            y0,y1=iy[y*2],iy[y*2+1]
            x0,x1=ix[x*2],ix[x*2+1]
            rgb=(previous[y0,x0,:3].astype(np.float32)+previous[y1,x0,:3]+
                 previous[y0,x1,:3]+previous[y1,x1,:3])/4
            modified=level.copy()
            modified[y,x,:3]=np.rint(rgb).astype(np.uint8)
        assert np.array_equal(modified[:,:protect_colour_cols(i)],level[:,:protect_colour_cols(i)])
        assert np.array_equal(modified[:,:,3],level[:,:,3])
        dirty=(modified!=level).any(2)
        level[:]=modified
        previous=level
        print('TINT_MIP',i,'changed',int(dirty.sum()),flush=True)
    output.write_bytes(payload)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('work',type=Path)
    parser.add_argument('--tint-only',action='store_true')
    args=parser.parse_args()
    if not args.tint_only:
        args.work.mkdir()
    terrain=Terrain(BASE)
    ocean=marine(terrain)
    keep=protection(terrain)
    if args.tint_only:
        height=np.load(args.work/'height.npy',mmap_mode='r')
        save_tint(terrain,tint_level0(terrain,height,ocean,keep),args.work/'lf_sea_colour.dds')
        print('SHALLOW_TINT_PASS',args.work,flush=True)
        return
    out=np.lib.format.open_memmap(args.work/'height.npy','w+',dtype='<u2',shape=terrain.height.shape)
    out[:,:START]=terrain.height[:,:START]
    quantities=[]
    for a in range(0,terrain.height.shape[0],STRIP):
        b=min(a+STRIP,terrain.height.shape[0])
        out[a:b,START:]=terrain.height[a:b,START:]
        q=strip_shelf(terrain,out,ocean,keep,a,b)
        quantities.append(q)
    out.flush()
    count=sum(q[0] for q in quantities)
    assert count>0
    print('SHELF_RISE',count,'pixels',max(q[1] for q in quantities),'max units',
          round(sum(q[2] for q in quantities)/count,1),'mean units',flush=True)
    save_tint(terrain,tint_level0(terrain,out,ocean,keep),args.work/'lf_sea_colour.dds')
    print('SHALLOW_PREP_PASS',args.work,flush=True)


if __name__=='__main__':
    main()

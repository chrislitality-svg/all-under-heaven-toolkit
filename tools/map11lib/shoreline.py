# Vendored 11-25 into tools/map11lib from out/codex_tasks/f24_shore_aa/out/shoreline.py
"""Build an art-only shore pilot from the exact look34u pack."""
import argparse
from pathlib import Path

from diagnose import CONTENT, Terrain, TX, bounds, grid, ndi, np, section
from terrain_34u import native_water, protect, signed
from assemble_34u import CAMERA, HEIGHT_FIELDS, LQ, TILE, read_trees, refresh_camera
from finish_pack import write_pack
from verify_pack import digest
from water_grid import X

BASE = CONTENT / "v12_look34u"
BASE_SHA = "954449adcbecd9a3f4a21962b7eb24e849dc5c80ef620431a8654ad920aa1caa"
SEA = TX + "lf_sea_height_map.dds"
LEVEL = 6732
WINDOWS = {
    "yellow": ((1673,1711,464,487), False),
    "yangtze_outer": ((1698,1729,386,414), True),
    "yangtze_pool": ((1701,1717,371,386), True),
    "xiangyang_pool": ((1586,1607,339,360), True),
}


def ease(v):
    v = np.clip(v,0,1)
    return v*v*(3-2*v)


def padded(box, n):
    x0,x1,r0,r1=box
    return x0-n,x1+n,r0-n,r1+n


def sample_plane(array, box, scale):
    y0,y1,x0,x1 = bounds(box)
    y = (np.arange(y0,y1)+.5)/scale-.5
    x = (np.arange(x0,x1)+.5)/scale-.5
    yl,xl = int(y[0]),int(x[0])
    a = array[yl:int(y[-1])+2,xl:int(x[-1])+2]
    return 4*ndi.map_coordinates(a.astype("f4"),
                                  np.meshgrid(y-yl,x-xl,indexing="ij"),order=1)


def tree_guard(t, box, trees):
    y0,y1,x0,x1=bounds(box)
    tx,ty=trees
    local=(tx>=x0)&(tx<x1)&(ty>=y0)&(ty<y1)
    guard=np.zeros((y1-y0,x1-x0),bool)
    guard[ty[local]-y0,tx[local]-x0]=True
    return ndi.binary_dilation(guard,iterations=2) if guard.any() else guard


def trees_xy(t, work):
    header, collections = read_trees(t,work)
    h,w=t.height.shape
    roots=np.concatenate([r for _,r in collections])
    x=np.clip((roots['x']/header[2]*w).astype(int),0,w-1)
    y=np.clip(((1-roots['z']/header[3])*h).astype(int),0,h-1)
    return x,y


def edit_height(t, box, core, trees):
    old=section(t.height,box)
    plane=t.sample_surface(box)
    wet=old<plane
    ground_water=t.footprints(box, np.isin(t.records["a"],[1,6]) &
                              np.isin(t.family,["sea","lake09"]))
    keep=protect(t,box)|tree_guard(t,box,trees)
    signed_before=signed(~wet)
    # Shift the continuous shoreline slightly, then reconstruct height around
    # it with a continuous slope so the coarser ground representations can
    # interpolate the same bank as the high-resolution terrain.
    signed_curved=ndi.gaussian_filter(signed_before.astype("f4"),3.1)
    signed_curved=signed_before+np.clip(signed_curved-signed_before,-1.8,1.8)
    xx,yy=grid(box)
    y0,y1,x0,x1=bounds(core)
    edge=np.minimum.reduce([xx-x0,x1-1-xx,yy-y0,y1-1-yy])
    trust=ease(edge/12)*ease((8-np.abs(signed_before))/4)*ease(ndi.distance_transform_edt(~keep)/5)
    trust *= plane>LEVEL-64
    strength=trust * .88
    target=LEVEL+np.clip(signed_curved*117,-750,750)
    delta=np.clip(target-old.astype("f4"),-400,400)
    new=np.rint(old+strength*delta).astype("<u2")
    # A sea ground tile (including its filtered footprint) may not be exposed.
    cushion=ndi.maximum_filter(ground_water,size=9,mode="constant")
    raw_wet,raw=native_water(t,box)
    blocked=cushion & ((wet & (new>=plane)) | (raw_wet & (new>=raw)))
    new[blocked]=old[blocked]
    assert np.array_equal(new[keep],old[keep])
    assert not np.any((new!=old)&(edge<=0))
    return new, wet, keep


def edit_sea(t, levels, box, core, new):
    current_wet=new<t.sample_surface(box)
    y0,y1,x0,x1=bounds(box)
    cy0,cy1,cx0,cx1=bounds(core)
    for i in (1,2,3,4):
        scale=2<<i
        sy=(np.arange((cy0+scale-1)//scale,cy1//scale)*scale+scale//2-y0)
        sx=(np.arange((cx0+scale-1)//scale,cx1//scale)*scale+scale//2-x0)
        candidates=np.ix_(sy,sx)
        wet_distance=ndi.distance_transform_edt(~current_wet)
        interested=wet_distance[candidates]<=scale*.85
        old_plane=t.sample_surface(box,i)
        # As a texel is raised, every baseline dry sample under its interpolation
        # support gives a ceiling. Farther away the original mip stays intact.
        blocking=~(current_wet | (section(t.height,box)<old_plane))
        ceiling=ndi.minimum_filter(np.where(blocking,new,65535),2*scale+1,mode="nearest")[candidates]
        want=np.minimum(LEVEL,ceiling)//4
        yi=(sy+y0)//scale
        xi=(sx+x0)//scale
        take=np.ix_(yi,xi)
        existing=levels[i][take]
        levels[i][take]=np.where(interested,np.maximum(existing,want),existing)
        changed=int(np.count_nonzero(levels[i][take]!=existing))
        print("SEA_SUPPORT",core,"mip",i,"texels",changed)


def remove_offshore_leaks(t, levels, height):
    for name,(core,coarse) in WINDOWS.items():
        if not coarse:
            continue
        box=padded(core,6)
        h0,h1=section(t.height,box),section(height,box)
        full=t.sample_surface(box)
        far=ndi.distance_transform_edt(h0>=full)>8
        y0,_,x0,_=bounds(box)
        for i in (1,2,3,4):
            scale=2<<i
            old=t.sample_surface(box,i)
            after=sample_plane(levels[i],box,scale)
            leak=far & (h0>=old)&(h1>=full)&(h1<after)
            y,x=np.nonzero(leak)
            if not len(y):
                continue
            iy=np.floor((y+y0+.5)/scale-.5).astype(int)
            ix=np.floor((x+x0+.5)/scale-.5).astype(int)
            for dy,dx in ((0,0),(0,1),(1,0),(1,1)):
                levels[i][iy+dy,ix+dx]=t.surface[i][iy+dy,ix+dx]
            print("SEA_LEAK_GUARD",name,"mip",i,"samples",int(leak.sum()))


def model(work):
    t=Terrain(BASE)
    assert digest(t.path)==BASE_SHA
    height=np.lib.format.open_memmap(work/"height.npy",mode="w+",dtype="<u2",shape=t.height.shape)
    height[:]=t.height
    levels=[np.array(a) if 1<=i<=4 else a for i,a in enumerate(t.surface)]
    trees=trees_xy(t,work)
    for name,(core,coarse) in WINDOWS.items():
        box=padded(core,6)
        old=section(t.height,box)
        new,wet,keep=edit_height(t,box,core,trees)
        target=section(height,box)
        moved=new!=old
        assert not np.any((target!=old)&moved)
        target[moved]=new[moved]
        if coarse:
            edit_sea(t,levels,box,core,target)
        print("SHORE_GEOMETRY",name,"samples",int(moved.sum()),"protected",int(keep.sum()),
              "wet_to_land",int((wet&(target>=t.sample_surface(box))).sum()),
              "land_to_wet",int((~wet&(target<t.sample_surface(box))).sum()))
    height.flush()
    remove_offshore_leaks(t,levels,height)
    entry=t.pack.get(SEA)
    with (work/"sea_height.dds").open("xb") as f:
        t.pack.fh.seek(entry["offset"])
        f.write(t.pack.fh.read(128))
        for grid in levels:
            f.write(grid.tobytes())
        assert f.tell()==entry["size"]
    print("MODEL_SHORE_PASS")


def assemble(work, folder):
    import subprocess

    a,b=Terrain(BASE),Terrain(work/"synced")
    old=a.records
    records=b.records.copy()
    assert a.names==b.names and np.array_equal(old[['s','pos','a','f','b']],records[['s','pos','a','f','b']])
    # Land range checks can expand a tile's altitude range. Pinned visible
    # road, bridge and other layer-7 placements retain their original records.
    decal=records['a']==7
    records[decal]=old[decal]
    tile=b.payload(TILE)
    assert tile.endswith(b.records.tobytes())
    p={
        TX+leaf:b.payload(TX+leaf) for leaf in HEIGHT_FIELDS
    }
    p.update({SEA:(work/"sea_height.dds").read_bytes(), LQ:b.payload(LQ),
              CAMERA:refresh_camera(a,b), TILE:tile[:-records.nbytes]+records.tobytes()})
    folder.mkdir()
    write_pack(a.pack,folder/X,p)
    for path in BASE.glob("*.pack"):
        if path.name!=X:
            subprocess.run(["cp","-c","-p",str(path),str(folder/path.name)],check=True)
    print("ASSEMBLE_SHORE_PASS",digest(folder/X))
  

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("work",type=Path)
    p.add_argument("--assemble",type=Path)
    a=p.parse_args()
    if a.assemble:
        assemble(a.work,a.assemble)
    else:
        model(a.work)

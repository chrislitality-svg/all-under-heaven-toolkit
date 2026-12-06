"""Pack one offline candidate with the final height derivatives and coast art."""
import inspect
import io
import json
import os
import shutil
import struct
import subprocess
from pathlib import Path
import sys

from coast_common import *
from art import LOOK, GAZE, e31, polish
from PIL import Image
from scipy import ndimage as ndi
import tile_delta as tiles
from pack import Pack
from verify_pack import sha_payload

LIST = TX+'terrain.tile_list'
PROP = TX+'prop_marker.markers'
TREES = CM+'display\\trees\\trees.campaign_tree_list'
SP = 'campaigns\\main_attila\\startpos.esf'
DERIVE = TASKS/'s12_coast/derive_any.py'


def normal_scope(original, candidate, restore=False):
    """Keep encoded normal blocks wholly within the declared height ROIs."""
    require(original[:128]==candidate[:128], 'normal texture header changed')
    height,width=struct.unpack_from('<2I',original,12)
    count,=struct.unpack_from('<I',original,28)
    output=bytearray(candidate) if restore else candidate
    offset=128
    restored=0
    for level in range(count):
        rows,cols=(height+3)//4,(width+3)//4
        length=rows*cols*16
        before,after=[np.frombuffer(raw,'u1',length,offset).reshape(rows,cols,16)
                      for raw in (original,output)]
        y,x=np.nonzero(np.any(before!=after,axis=2))
        size=4*(2**level)
        inside=np.zeros(len(x),bool)
        for box in ROIS.values():
            y0,y1,x0,x1=e31.pixels(box)
            inside |= (x*size>=x0)&((x+1)*size<=x1)&(y*size>=y0)&((y+1)*size<=y1)
        if restore:
            oy,ox=y[~inside],x[~inside]
            after[oy,ox]=before[oy,ox]
            restored+=len(oy)
        else:
            require(inside.all(),f'{int((~inside).sum())} normal mip {level} blocks outside ROI')
        offset+=length
        height,width=max(1,height//2),max(1,width//2)
    require(offset==len(original)==len(candidate),'normal mip table length changed')
    if restore:
        print('NORMAL_OUTSIDE restored mixed or exterior blocks',restored,flush=True)
        return bytes(output)
    print('NORMAL_OUTSIDE PASS every changed encoded block lies in a declared ROI',flush=True)



def derive(stage, h, new):
    # The existing derivation emits height DDS, low DDS, CHMF and slope
    # corrections for every normal mip. Reuse that exact calculation, with
    # the in-memory final height instead of a full duplicate NPY.
    source = DERIVE.read_text()
    prefix = source[:source.index('# 3. camera height map')]
    signature = 'BASE, HNEW, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])'
    require(prefix.count(signature)==1 and prefix.count('new = np.load(HNEW)')==1,
            'height derivatives source changed')
    prefix = prefix.replace(signature,'BASE, OUT = input_set, scratch / "derived"')
    prefix = prefix.replace('new = np.load(HNEW)','new = final_height')
    ns={'__file__':str(DERIVE),'input_set':BASE,'scratch':stage,'final_height':new}
    exec(compile(prefix,str(DERIVE),'exec'),ns)
    values={ns['E'][key]:value for key,value in ns['out'].items()}
    shutil.rmtree(ns['WORK'])
    values[TX+'lf_normal.dds']=normal_scope(ns['raw']['lf_normal.dds'],values[TX+'lf_normal.dds'],restore=True)
    values[CM+'camera_heightmap.png']=camera(ns['raw']['camera_heightmap.png'],h,new)
    return values


def camera(raw, h, new):
    # Same max filter, size, scaling and clipping as build_camera_heightmap_w22.
    van_path=W.parent.parent/'east_probe/vanilla/campaign_maps/main_attila_map/camera_heightmap.png'
    van=np.asarray(Image.open(van_path))
    original=Image.open(io.BytesIO(raw))
    arr=np.asarray(original).copy()
    height,width=arr.shape
    size=(h.shape[0]//height+1,h.shape[1]//width+1)
    def render(z):
        field=ndi.maximum_filter(z,size=size).astype('f4')
        field=ndi.zoom(field,(height/z.shape[0],width/z.shape[1]),order=1)[:height,:width]
        return np.clip(ndi.maximum_filter(.00442*field+8.175,size=3),0,255).astype('u1')
    old,new_px=render(h),render(new)
    ch=(old!=new_px)
    ch[:,:van.shape[1]]=False
    if not ch.any():
        return raw
    arr[ch]=new_px[ch]
    im=Image.fromarray(arr).convert('P')
    im.putpalette(original.getpalette())
    buf=io.BytesIO()
    im.save(buf,format='PNG',optimize=False)
    print('CAMERA_HEIGHT_DIFF',int(ch.sum()),flush=True)
    return buf.getvalue()


def decorations(stage, p, h, new, s):
    sys.path.append(str(MAIN.parent/'w21/detail'))
    sys.path.append(str(MAIN.parent/'w21/trees'))
    import markers
    import parse as tree
    updated={}
    head, rec, models, y, x=e31.marker_coordinates(p.read(p.get(PROP)))
    sel=np.flatnonzero(e31.sample_mask(h!=new,y,x))
    move=np.zeros(len(rec),bool)
    for _,name,ids in models:
        if name.lower().endswith('/fallen_leaves_medium.rigid_model_v2'):
            move[ids]=True
    require(move[sel].all(),'height changes reach a protected prop')
    if len(sel):
        points=[y[sel],x[sel]]
        delta=ndi.map_coordinates(new,points,output='f4',order=1)-ndi.map_coordinates(h,points,output='f4',order=1)
        rec['m'][sel,3,1]+=delta*np.float32(1.4161e-4)
        marker_file=stage/'coast.markers'
        markers.write(marker_file,head,rec,models)
        updated[PROP]=marker_file.read_bytes()
        marker_file.unlink()
    print('DECORATION_PROPS',len(sel),'fallen leaves regrounded',flush=True)
    tree_file=stage/'coast.trees'
    tree_file.write_bytes(p.read(p.get(TREES)))
    head,models=tree.read(tree_file)
    tree_file.unlink()
    ww,hh=h.shape[1],h.shape[0]
    adjusted=[]
    changed=removed=0
    for name,rec in models:
        x=np.clip((rec['x']/head[2]*ww).astype(int),0,ww-1)
        y=np.clip(((1-rec['z']/head[3])*hh).astype(int),0,hh-1)
        dz=new[y,x].astype('f4')-h[y,x].astype('f4')
        local=dz!=0
        water=np.maximum(s[y//2,x//2].astype('f4')*4,3522)
        buried=local&(new[y,x]<water)
        rec['y'][local]+=dz[local]*np.float32(1.4161e-4)
        adjusted.append((name,rec[~buried]))
        changed+=int((local&~buried).sum())
        removed+=int(buried.sum())
    if changed or removed:
        tree.write(tree_file,head,adjusted)
        updated[TREES]=tree_file.read_bytes()
        tree_file.unlink()
    print('COAST_TREES',changed,'regrounded',removed,'now under water and removed',flush=True)
    return updated


def tile_art(stage,p,l,d,h,new,s,fixed):
    tiles.ROIS=e31.ROIS=ROIS
    tiles.LOOK=e31.LOOK=LOOK
    t=e31.tile_inventory(p,d)
    changed=h!=new
    cliffs=e31.outdated_cliffs(t,h,s,fixed)
    cliffs={i for i in cliffs if changed[e31.tile_rect(t,i)].any()}
    names=t[7].astype(str)
    road=(t[2]['a']==7)&(np.char.startswith(names,'roads_climate')|(names=='river_crossing'))
    road_guard=np.zeros(h.shape,bool)
    y0,y1,x0,x1=e31.pixels(LOOK)
    for i in np.flatnonzero(road):
        y,x,w,k=(int(t[j][i])*4 for j in range(3,7))
        if y<y1 and y+k>y0 and x<x1 and x+w>x0:
            road_guard[y-4:y+k+4,x-4:x+w+4]=True

    source=inspect.getsource(tiles.ground_plans)
    band='zone & (shore <= 12) & ~fixed[crop(box)]'
    owner='                owners=overlap_ground[layer][r,c]'
    require(source.count(band)==1 and source.count(owner)==1,'e31 shore fit source changed')
    # A logical flip can flood or uncover more than e31's narrow shore band.
    # Refit the full height edit, while preserving deliberate blank ground
    # beneath and immediately next to an existing road decal.
    source=source.replace(band,'zone & ~fixed[crop(box)]')
    source=source.replace(owner,owner+'\n                if not owners and road_guard[4*r,4*c]:\n                    continue')
    context=dict(tiles.__dict__,road_guard=road_guard)
    exec(compile(source,str(E31/'tile_delta.py'),'exec'),context)
    assembly=type(tiles.build_edits)(tiles.build_edits.__code__,context)
    changes,rows=assembly(p,t,d,l,h,new,s,fixed,cliffs)
    (stage/'tile_fits.json').write_text(json.dumps(rows,default=int))
    raw=p.read(p.get(LIST))
    return tiles.apply_tiles(raw,changes,d)


def write_archive(source, path, replacements):
    source.fh.seek(0)
    index=bytearray(source.fh.read(source.index_end))
    limit=28
    for e in source.entries:
        k=e['name'].lower()
        if k in replacements:
            struct.pack_into('<I',index,limit,len(replacements[k]))
        limit+=len(e['name'].encode('latin1'))+1+(8 if source.have_ts else 4)
    require(limit==len(index) and source.bitmask&15==4 and source.coherent,'source pack format changed')
    with path.open('xb') as stream:
        stream.write(index)
        for e in source.entries:
            key=e['name'].lower()
            if key in replacements:
                stream.write(replacements[key])
            else:
                source.fh.seek(e['offset'])
                remaining=e['size']
                while remaining:
                    batch=source.fh.read(min(remaining,8*1024**2))
                    require(bool(batch),f'truncated pack at {e["name"]}')
                    stream.write(batch)
                    remaining-=len(batch)
    candidate=Pack(path)
    with candidate.fh:
        require(candidate.coherent,'candidate pack has wrong size')
        require([(e['name'],e['ts']) for e in source.entries] ==
                [(e['name'],e['ts']) for e in candidate.entries], 'entry order or timestamp changed')
        changed={a['name'].lower() for a,b in zip(source.entries,candidate.entries,strict=True)
                 if sha_payload(source,a)!=sha_payload(candidate,b)}
        require(changed<=replacements.keys(),'unrelated pack data changed')
        print('PACK_ENTRY_ORDER PASS',len(source.entries),'changed',sorted(changed),flush=True)


def build(stage, candidate):
    p,l,d,h,s=e31.inputs(BASE)
    new=h.copy()
    new[GAZE]=np.load(stage/'height_patch.npy')
    fixed=np.zeros(h.shape,bool)
    fixed[GAZE]=np.load(stage/'art_keep.npy')
    values=derive(stage,h,new)
    values[LIST]=(stage/'coast.tile_list').read_bytes() if (stage/'coast.tile_list').is_file() else tile_art(stage,p,l,d,h,new,s,fixed)
    values.update(decorations(stage,p,h,new,s))
    for key,path in ((CM+'map_data.esf','map_data_new.esf'),(CM+'pathfinding.ppd','new.regen.ppd'),
                     (CM+'hlp_data.esf','hlp_data_new.esf'),(SP,'startpos_new.esf')):
        values[key]=(stage/path).read_bytes()
    candidate.mkdir()
    write_archive(p,candidate/X,values)
    subprocess.run(['cp','-c','-p',str(BASE/Y),str(candidate/Y)],check=True)
    require(sha(candidate/Y)==sha(BASE/Y),'lakes clone differs')
    print('PACK_WRITTEN',sha(candidate/X),sha(candidate/Y),flush=True)


if __name__=='__main__':
    stage=Path(sys.argv[1]).resolve()
    if sys.argv[2]=='tiles':
        p,l,d,h,s=e31.inputs(BASE)
        new=h.copy()
        new[GAZE]=np.load(stage/'height_patch.npy')
        fixed=np.zeros(h.shape,bool)
        fixed[GAZE]=np.load(stage/'art_keep.npy')
        (stage/'coast.tile_list').write_bytes(tile_art(stage,p,l,d,h,new,s,fixed))
    else:
        build(stage,Path(sys.argv[2]).resolve())

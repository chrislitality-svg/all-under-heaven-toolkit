# Vendored 11-25 into tools/map11lib from out/codex_tasks/f21_shallow_water/out/finish_pack.py
"""Assemble the synchronized shelves and sea colour into a new campaign content set."""
import argparse
import shutil
import struct
from pathlib import Path

from PIL import Image
from io import BytesIO

from shelf import BASE, START, Terrain, TX, np, ndi, plane
from water_grid import CM, X


def preserve_low_water(base,synced):
    entry=TX+'lf_height_map_lq.dds'
    payload=bytearray(synced.payload(entry))
    h,w=base.low.shape
    low=np.frombuffer(payload,'<u2',h*w,128).reshape(h,w)
    corrections=[]
    for y in range(0,h,224):
        a,b=y,min(y+224,h)
        px=(a,b,START//2,w)
        old=base.low[a:b,START//2:]
        new=low[a:b,START//2:]
        adjust=np.zeros(old.shape,bool)
        for i in range(5):
            surface=plane(base.surface[i],px,1<<i)
            adjust|=(old<surface)!=(new<surface)
        new[adjust]=old[adjust]
        corrections.append(int(adjust.sum()))
    print('LQ_WATER_GUARD',sum(corrections),'native samples retain their old height',flush=True)
    return payload


def camera_map(base,synced):
    entry=CM+'camera_heightmap.png'
    old=Image.open(BytesIO(base.payload(entry)))
    new=Image.open(BytesIO(synced.payload(entry)))
    original=np.asarray(old)
    assert old.mode==new.mode=='P' and old.size==new.size
    # Match the upstream camera transform on both inputs. Apply the shelf's
    # own delta to the shipped camera, which may predate an earlier art edit.
    def modeled(height):
        rows,cols=original.shape
        filtered=ndi.maximum_filter(height,size=(height.shape[0]//rows+1,height.shape[1]//cols+1))
        reduced=ndi.zoom(filtered.astype(np.float32),(rows/height.shape[0],cols/height.shape[1]),order=1)
        ceiling=ndi.maximum_filter(.00442*reduced+8.175,size=3)
        return np.clip(ceiling,0,255).astype(np.int16)
    delta=modeled(synced.height)-modeled(base.height)
    assert not (delta<0).any()
    refreshed=np.clip(original.astype(np.int16)+delta,0,255).astype(np.uint8)
    seam=int(np.ceil(old.width*START/base.height.shape[1]))
    refreshed[:,:seam]=original[:,:seam]
    changed=int(np.count_nonzero(refreshed!=original))
    print('CAMERA_MAP',changed,'east-only sample changes')
    if not changed:
        return base.payload(entry)
    buf=BytesIO()
    image=Image.fromarray(refreshed)
    image.putpalette(old.getpalette())
    image.save(buf,format='PNG',optimize=False)
    return buf.getvalue()


def tile_list(base,synced):
    # Shelf elevations only rise. The b2 synchronizer also repairs stale lower
    # bounds nearby. Keep those baseline lower bounds outside this change.
    payload=synced.payload(TX+'terrain.tile_list')
    records=synced.records.copy()
    assert len(records)==len(base.records) and payload.endswith(records.tobytes())
    records['hmin']=base.records['hmin']
    return payload[:-records.nbytes]+records.tobytes()


def write_pack(source,output,changes):
    index=bytearray()
    for e in source.entries:
        replacement=changes.get(e['name'].lower())
        size=len(replacement) if replacement is not None else e['size']
        index+=struct.pack('<I',size)
        if source.have_ts:
            index+=struct.pack('<I',e['ts'])
        index+=e['name'].encode('latin-1')+b'\0'
    with output.open('xb') as f:
        f.write(b'PFH4'+struct.pack('<6I',source.bitmask,source.unk_a,source.unk_b,
                                    source.file_count,len(index),source.ts))
        f.write(index)
        for e in source.entries:
            replacement=changes.get(e['name'].lower())
            if replacement is not None:
                f.write(replacement)
                continue
            source.fh.seek(e['offset'])
            left=e['size']
            while left:
                block=source.fh.read(min(left,8*1024*1024))
                if not block:
                    raise EOFError(e['name'])
                f.write(block)
                left-=len(block)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('work',type=Path)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    base,synced=Terrain(BASE),Terrain(args.work/'synced')
    fields={TX+'lf_height_map_lq.dds':preserve_low_water(base,synced),
            TX+'terrain.tile_list':tile_list(base,synced),
            TX+'lf_sea_colour.dds':(args.work/'lf_sea_colour.dds').read_bytes(),
            CM+'camera_heightmap.png':camera_map(base,synced)}
    args.destination.mkdir()
    write_pack(synced.pack,args.destination/X,fields)
    for path in BASE.glob('*.pack'):
        if path.name!=X:
            shutil.copy2(path,args.destination/path.name)
    print('LOOK34S_PACK_BUILT',args.destination,flush=True)


if __name__=='__main__':
    main()

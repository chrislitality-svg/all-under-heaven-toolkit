"""Create and apply the 101V2a local art delta, preserving unrelated entries."""
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

from touchup import (BASE, CM, LIST, LOGIC, LOOK, OUT, ROIS, R, TASKS, TX, X, Y,
                     SurveyMap, coast, guard, np, plan_edits, protection, setup, tiles)
from pack_art import write_archive, camera
from PIL import Image
from verify_pack import sha_payload

HEIGHT=TX+'lf_height_map.dds'
LOW=TX+'lf_height_map_lq.dds'
CHMF=TX+'lf_height_map.data'
NORMAL=TX+'lf_normal.dds'
CAMERA=CM+'camera_heightmap.png'
PROPS=TX+'prop_marker.markers'
ALLOWED={HEIGHT,LOW,CHMF,NORMAL,CAMERA,LIST}
DERIVE=TASKS/'s12_coast/derive_any.py'

def read(p, name):
    return p.read(p.get(name))

def sha(data):
    return hashlib.sha256(data).hexdigest()

def pack_sha(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()

def named_records(t, ids):
    out = hashlib.sha256()
    for i in ids:
        name,row=tiles.signature_row(t[2][i],tiles.name_of(t,i))
        out.update(name.encode()+b'\0')
        out.update(bytes.fromhex(row))
    return out.hexdigest()

def fingerprints(p,t,h,s):
    _,props,_,y,x=coast.marker_coordinates(read(p,PROPS))
    result={}
    for tag,box in ROIS.items():
        y0,y1,x0,x1=coast.pixels(box)
        sel=(y>=y0)&(y<y1)&(x>=x0)&(x<x1)
        result[tag]={'height':sha(h[y0:y1,x0:x1].tobytes()),
                     'water_and_halo':sha(s[y0//2-1:y1//2+2,x0//2-1:x1//2+2].tobytes()),
                     'tile_records':named_records(t,coast.overlap(t,box)),
                     'prop_records':sha(props[sel].tobytes())}
    return result

def height_derived(base,work,new):
    # Reuse the project's BC3 slope-difference encoder. The CHMF is patched
    # separately by local sample, so no whole-map re-encoding is necessary.
    source=DERIVE.read_text().split('# 3. camera height map',1)[0]
    signature='BASE, HNEW, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])'
    load='new = np.load(HNEW)'
    coast.require(source.count(signature)==source.count(load)==1,'Height derivative tool changed')
    source=source.replace(signature,'BASE, OUT = input_set, scratch / "derived"')
    source=source.replace(load,'new = final_height')
    begin=source.index('(WORK / "base.data").write_bytes')
    end=source.index('# 2. normals',begin)
    source=source[:begin]+source[end:]
    ns={'__file__':str(DERIVE),'input_set':base,'scratch':work,'final_height':new}
    exec(compile(source,str(DERIVE),'exec'),ns)
    shutil.rmtree(ns['WORK'])
    out=ns['out']
    return out['lf_height_map_lq.dds'],out['lf_normal.dds']

def normal_blocks(old, new, fixed):
    coast.require(old[:128]==new[:128] and len(old)==len(new),'Normal format changed')
    height,width=struct.unpack_from('<2I',old,12)
    count,=struct.unpack_from('<I',old,28)
    offset=128
    fields=[]
    for mip in range(count):
        rows,cols=(height+3)//4,(width+3)//4
        length=rows*cols*16
        before,after=[np.frombuffer(raw,'u1',length,offset).reshape(rows,cols,16)
                      for raw in (old,new)]
        y,x=np.nonzero(np.any(before!=after,axis=2))
        size=4*(2**mip)
        allowed=np.zeros(len(x),bool)
        for box in ROIS.values():
            y0,y1,x0,x1=coast.pixels(box)
            inside=(x*size>=x0)&((x+1)*size<=x1)&(y*size>=y0)&((y+1)*size<=y1)
            for i in np.flatnonzero(inside):
                allowed[i]=not fixed[y[i]*size:(y[i]+1)*size,x[i]*size:(x[i]+1)*size].any()
        y,x=y[allowed],x[allowed]
        fields.append((offset+16*(y*cols+x),before[y,x],after[y,x]))
        offset+=length
        height,width=max(1,height//2),max(1,width//2)
    coast.require(offset==len(old),'Normal mip table size mismatch')
    return tuple(np.concatenate([v[i] for v in fields]) for i in range(3))

def encode_png(original,values):
    if np.array_equal(values,np.asarray(original)):
        return None
    im=Image.fromarray(values,mode='P')
    im.putpalette(original.getpalette())
    buf=io.BytesIO()
    im.save(buf,format='PNG',optimize=False)
    return buf.getvalue()

def camera_pixels(raw,h,new,fixed):
    original=Image.open(io.BytesIO(raw))
    before=np.asarray(original)
    generated=np.asarray(Image.open(io.BytesIO(camera(raw,h,new))))
    y,x=np.nonzero(before!=generated)
    hy,hx=h.shape
    iy,ix=np.rint(y*(hy-1)/(before.shape[0]-1)).astype(int),np.rint(x*(hx-1)/(before.shape[1]-1)).astype(int)
    ry,rx=hy//before.shape[0]+3,hx//before.shape[1]+3
    allowed=np.zeros(len(x),bool)
    for box in ROIS.values():
        y0,y1,x0,x1=coast.pixels(box)
        for i in np.flatnonzero((iy-ry>=y0)&(iy+ry<y1)&(ix-rx>=x0)&(ix+rx<x1)):
            allowed[i]=not fixed[iy[i]-ry:iy[i]+ry+1,ix[i]-rx:ix[i]+rx+1].any()
    print('CAMERA_SCOPE',int(allowed.sum()),'local pixels;',int((~allowed).sum()),'edge/protected pixels retained')
    y,x=y[allowed],x[allowed]
    return y*before.shape[1]+x,before[y,x],generated[y,x]

def save_fields(path, fields):
    np.savez_compressed(path,**{f'{key}_{name}':value for key,parts in fields.items()
                                for name,value in zip(('index','before','after'),parts)})

def create(base,work,delta):
    p,l,d,t,h,s,new,fixed,edits,stats=plan_edits(base,work)
    guard()
    delta.mkdir()
    old_lq=coast.raster(p,'lf_height_map_lq.dds')
    lq,n=height_derived(base,work,new)
    guard()
    lq_new=np.frombuffer(lq,'<u2',offset=128).reshape(old_lq.shape)
    h2,w2=old_lq.shape
    low_fixed=fixed.reshape(h2,2,w2,2).any((1,3))
    lysis=np.flatnonzero((old_lq!=lq_new)&~low_fixed)
    qfield={}
    for tag,box in ROIS.items():
        sl=coast.crop(box)
        addend=new[sl].astype('f4')-h[sl]
        np.save(delta/f'{tag}.npy',addend)
        qfield[tag]={'box':box,'changed_height_px':int(np.count_nonzero(addend))}
    hq_ch=np.nonzero(new[0::4,0::4]!=h[0::4,0::4])
    cf=coast.Pack(base/X)
    ch_raw=read(cf,CHMF)
    cwidth,cheight=struct.unpack_from('<2I',ch_raw,8)
    y,x=hq_ch
    coast.require((y<cheight).all() and (x<cwidth).all(),'CHMF is smaller than the change window')
    decoded=read_chmf(ch_raw,work)[2]
    norm=normal_blocks(read(p,NORMAL),n,fixed)
    cam=camera_pixels(read(p,CAMERA),h,new,fixed)
    save_fields(delta/'derivatives.npz',{
        'low':(lysis,old_lq.ravel()[lysis],lq_new.ravel()[lysis]),
        'chmf':(y*cwidth+x,decoded[y,x],new[y*4,x*4]),
        'normal':norm,
        'camera':cam})
    print('DERIVATIVE_DELTA',len(lysis),'LQ samples',len(y),'CHMF samples',
          len(norm[0]),'BC3 blocks',len(cam[0]),'camera pixels')
    coast.save_json(delta/'tiles.json',edits)
    coast.save_json(delta/'manifest.json',{'version':1,'rois':qfield,'input_sha256':fingerprints(p,t,h,s),
                                          'diagnosis':stats,'source_x_sha256':pack_sha(base/X),
                                          'geometry':{'height':h.shape,'lq':old_lq.shape,'chmf':[cheight,cwidth]}})
    files = sorted(delta.iterdir())
    coast.save_json(delta/'sha256.json',{f.name:pack_sha(f) for f in files})
    guard()

def read_chmf(raw,work):
    sys.path.insert(0,str(R/'out/build/east_probe'))
    import chmf
    file=work/'height.data'
    file.write_bytes(raw)
    result=chmf.read(file)
    file.unlink()
    return result

def change_chmf(raw,geometry,indices,before,after,work):
    if not len(indices):
        return raw
    import chmf
    hdr,_,pixels,_=read_chmf(raw,work)
    width,height,count=hdr[2],hdr[3],hdr[9]
    coast.require((height,width)==tuple(geometry),'CHMF dimensions changed')
    y,x=np.divmod(indices,width)
    coast.require(np.array_equal(pixels[y,x],before),'CHMF local sample precondition failed')
    pixels[y,x]=after
    cols=(width+15)//16
    impacted=set(((y//16)*cols+(x//16)).tolist())
    off=40+16*count
    buf=bytearray(raw[:off])
    for i in range(count):
        length,=struct.unpack_from('<I',raw,off+8)
        stop=off+16+length
        if i in impacted:
            cy,cx=divmod(i,cols)
            payload=chmf.encode_chunk(pixels[cy*16:cy*16+16,cx*16:cx*16+16].ravel())
            buf.extend(payload[1:3]+raw[off+2:off+8]+struct.pack('<I',len(payload))+raw[off+12:off+16]+payload)
        else:
            buf.extend(raw[off:stop])
        off=stop
    coast.require(len(raw)==off,'Unexpected CHMF tail')
    return bytes(buf)

def patch_values(values,index,before,after,label):
    coast.require(np.array_equal(values[index],before),f'{label} local precondition failed')
    values[index]=after

def delta_values(base,work,delta):
    guard()
    receipt=json.loads((delta/'sha256.json').read_text())
    for file,digest in receipt.items():
        coast.require(pack_sha(delta/file)==digest,f'Delta asset hash mismatch: {file}')
    manifest=json.loads((delta/'manifest.json').read_text())
    p,l,d,h,s=coast.inputs(base)
    t=coast.tile_inventory(p,d)
    coast.require(manifest['version']==1 and
                  {key:tuple(x['box']) for key,x in manifest['rois'].items()}==ROIS,
                  'Delta ROI layout changed')
    actual=fingerprints(p,t,h,s)
    for tag,expected in manifest['input_sha256'].items():
        bad=[key for key in expected if actual[tag][key]!=expected[key]]
        coast.require(not bad,f'DELTA_PRECONDITION_FAIL {tag}: {", ".join(bad)}')
        print('DELTA_PRECONDITION_PASS',tag,flush=True)
    system,game=setup(str(R))
    survey=SurveyMap(system,str(base),game)
    fixed,hfixed,groups=protection(base,work,p,h,t,survey)
    changed=np.array(h)
    for tag,box in ROIS.items():
        sl=coast.crop(box)
        add=np.load(delta/f'{tag}.npy',allow_pickle=False)
        coast.require(not (add[hfixed[sl]]!=0).any(),f'{tag} intersects protected height on this base')
        z=h[sl].astype('f4')+add
        changed[sl]=np.clip(np.rint(z),0,65535).astype('<u2')
    before_tile=read(p,LIST)
    out_tile=tiles.apply_tiles(before_tile,json.loads((delta/'tiles.json').read_text()),d)
    output={HEIGHT:read(p,HEIGHT)[:128]+changed.tobytes(),LIST:out_tile}
    with np.load(delta/'derivatives.npz',allow_pickle=False) as store:
        def fields(key):
            return tuple(store[f'{key}_{name}'] for name in ('index','before','after'))
        data=bytearray(read(p,LOW))
        patch_values(np.frombuffer(data,'<u2',offset=128),*fields('low'),'LQ')
        output[LOW]=bytes(data)
        sys.path.insert(0,str(R/'out/build/east_probe'))
        output[CHMF]=change_chmf(read(p,CHMF),manifest['geometry']['chmf'],*fields('chmf'),work)
        data=bytearray(read(p,NORMAL))
        idx,before,after=fields('normal')
        slots=idx[:,None]+np.arange(16)
        patch_values(np.frombuffer(data,'u1'),slots,before,after,'BC3')
        output[NORMAL]=bytes(data)
        raw=read(p,CAMERA)
        im=Image.open(io.BytesIO(raw))
        pixels=np.asarray(im).copy()
        patch_values(pixels.ravel(),*fields('camera'),'Camera')
        png=encode_png(im,pixels)
        if png:
            output[CAMERA]=png
    return output,fixed,groups

def verify_scopes(base,work,values,fixed,groups):
    """Check local raster and tile changes independently of delta creation."""
    p,l,d,h,s=coast.inputs(base)
    scope=coast.box_mask(h.shape,ROIS.values())
    new=np.frombuffer(values[HEIGHT],'<u2',offset=128).reshape(h.shape)
    ch=h!=new
    coast.require(not ch[~scope].any() and not ch[fixed].any(),'HQ outside/frozen mismatch')
    h2,w2=h.shape[0]//2,h.shape[1]//2
    old_lq=coast.raster(p,'lf_height_map_lq.dds')
    new_lq=np.frombuffer(values[LOW],'<u2',offset=128).reshape(h2,w2)
    co=scope.reshape(h2,2,w2,2).all((1,3))
    protected=fixed.reshape(h2,2,w2,2).any((1,3))
    coast.require(np.array_equal(old_lq[~co|protected],new_lq[~co|protected]),'LQ outside/frozen mismatch')
    ch_before, ch_after=(read_chmf(b,work) for b in (read(p,CHMF),values[CHMF]))
    cy,cx=np.nonzero(ch_before[2]!=ch_after[2])
    coast.require(scope[cy*4,cx*4].all() and not fixed[cy*4,cx*4].any(),'CHMF outside/frozen mismatch')
    n_before=read(p,NORMAL)
    _,a,b=normal_blocks(n_before,values[NORMAL],fixed)
    coast.require(int((a!=b).sum())==int((np.frombuffer(n_before,'u1')!=np.frombuffer(values[NORMAL],'u1')).sum()),
                  'Normal outside/frozen mismatch')
    t0,t1=coast.tile_inventory(p,d),None
    # Use the candidate bytes directly. Do not materialize a second pack.
    class TemporaryTiles:
        def get(self,key):
            coast.require(key==LIST,'unexpected temporary tile lookup')
            return key
        def read(self,key):
            return values[key]
    t1=coast.tile_inventory(TemporaryTiles(),d)
    coast.require(t1[0][:len(t0[0])]==t0[0],'Original tile string table changed')
    assert_subset=lambda t:np.logical_or.reduce([coast.enclosed_records(t,box) for box in ROIS.values()])
    coast.require(named_records(t0,np.flatnonzero(~assert_subset(t0)))==
                  named_records(t1,np.flatnonzero(~assert_subset(t1))),'Tile records outside ROIs changed')
    coast.require(named_records(t0,np.flatnonzero(coast.contains(t0,fixed)))==
                  named_records(t1,np.flatnonzero(coast.contains(t1,fixed))),'Frozen settlement/berth tile changed')
    print('OUTSIDE PASS changed_height_px=0 changed_lq=0 changed_chmf=0 changed_normal_bytes=0 changed_tile_records=0')
    for key in ('att_reg_tsushima','att_reg_iki','att_reg_india_anuradhapura'):
        mask=coast.island_mask(h.shape,{key:groups[key]})
        print('FROZEN_ISLAND_HEIGHT',key,int(mask.sum()),sha(h[mask].tobytes()))
    print('ISL_SETTLEMENT_HEIGHTS PASS frozen height and tile bytes identical; props and trees unchanged')
    print('LOCAL_ART',int(ch.sum()),'height pixels')

def emit(base,work,delta,dest):
    guard()
    p=coast.Pack(base/X)
    values,fixed,groups=delta_values(base,work,delta)
    verify_scopes(base,work,values,fixed,groups)
    guard()
    coast.require(set(values)<=ALLOWED and all(p.get(name) for name in LOGIC),'Unexpected pack member')
    dest.mkdir()
    write_archive(p,dest/X,values)
    subprocess.run(['cp','-c','-p',str(base/Y),str(dest/Y)],check=True)
    a,b=coast.Pack(base/X),coast.Pack(dest/X)
    for name,data in values.items():
        coast.require(sha(data)==sha_payload(b,b.get(name)).hex(),f'Written art hash differs: {name}')
    for name in sorted(LOGIC):
        before=sha_payload(a,a.get(name))
        after=sha_payload(b,b.get(name))
        coast.require(before==after,f'LOGIC_BYTES FAIL {name}')
        print('LOGIC_BYTES',name,before.hex())
    coast.require(pack_sha(base/Y)==pack_sha(dest/Y),'Lakes pack clone failed')
    print('LOGIC_BYTES PASS map_data, pathfinding, hlp_data, startpos; lakes pack identical')
    (dest/'SET_SHAS.txt').write_text(''.join(f'{pack_sha(dest/n)}  {n}\n' for n in (X,Y)))
    guard()

def reapply_test(base,alternate,work,delta,candidate):
    """Validate local-key replay on e33b's art with its different startpos."""
    p=coast.Pack(candidate/X)
    original=coast.Pack(base/X)
    other=coast.Pack(alternate/X)
    sp='campaigns\\main_attila\\startpos.esf'
    coast.require([e['name'] for e in original.entries]==[e['name'] for e in other.entries],
                  '101V2 entry order differs from e33b pre2')
    different={a['name'].lower() for a,b in zip(original.entries,other.entries,strict=True)
               if sha_payload(original,a)!=sha_payload(other,b)}
    coast.require(different=={sp},f'Unexpected 101V2 changes from e33b pre2: {different}')
    print('BASE_LINEAGE PASS 101V2 differs from e33b pre2 by startpos only',flush=True)
    values,fixed,groups=delta_values(alternate,work,delta)
    verify_scopes(alternate,work,values,fixed,groups)
    for name,data in values.items():
        coast.require(sha(data)==sha_payload(p,p.get(name)).hex(),f'Reapplication art mismatch: {name}')
    coast.require(not LOGIC.intersection(values),'Reapplication replaces source logic')
    print('DELTA_REAPPLY PASS on e33b pre2 with different startpos, no extra pack written')

def check_base(base):
    manifest={line.split()[1]:line.split()[0] for line in (base/'SET_SHAS.txt').read_text().splitlines()}
    for name in (X,Y):
        coast.require(pack_sha(base/name)==manifest[name],f'SET_SHAS does not match {name}')
        print('BASE_SET_SHA PASS',name,manifest[name])

if __name__=='__main__':
    mode,*args=sys.argv[1:]
    if mode=='create':
        work,delta=map(Path,args)
        check_base(BASE)
        create(BASE,work,delta)
    elif mode=='apply':
        emit(*map(Path,args))
    elif mode=='replay':
        reapply_test(*map(Path,args))
    elif mode=='reject':
        try:
            delta_values(*map(Path,args))
        except ValueError as err:
            if str(err).startswith('DELTA_PRECONDITION_FAIL'):
                print('DELTA_WRONG_BASE_REJECTED',err)
            else:
                raise
        else:
            raise SystemExit('Delta accepted a known mismatched base')
    else:
        raise SystemExit('Unknown delta operation')

"""Check and replay the bounded 101V3 art delta on a compatible pack set."""
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from PIL import Image

from artfix import *


HEIGHT,LOW,CHMF,NORMAL,CAMERA=(previous.HEIGHT,previous.LOW,previous.CHMF,previous.NORMAL,previous.CAMERA)
READ=previous.read
SHA=previous.sha
FILE_SHA=previous.pack_sha


def aggregation(scoped):
    return {key:[row for edits in scoped.values() for row in edits[key]]
            for key in ('replace_or_remove','add')}


def tile_hash(t,ids):
    return previous.named_records(t,ids)


def local_target_records(t,edits):
    """Hash spatial keys as well as original record bytes, including duplicate keys."""
    keys={tuple(e['key']) for e in edits['replace_or_remove']+edits['add']}
    positions=np.array([y*65536+x for x,y,a in keys],dtype='<u4')
    return [i for i in np.flatnonzero(np.isin(t[2]['pos'],positions))
            if tiles.key_of(t[2][i]) in keys and not str(t[7][i]).startswith(ROAD)]


def fingerprints(t,h,s,edits):
    data={}
    for label,box in ROIS.items():
        y0,y1,x0,x1=coast.pixels(box)
        records=local_target_records(t,edits[label])
        data[label]={
            'hq_height':SHA(h[y0:y1,x0:x1].tobytes()),
            'sea_height_and_interpolation_halo':SHA(s[y0//2-2:y1//2+2,x0//2-2:x1//2+2].tobytes()),
            'target_tile_positions':tile_hash(t,records),
        }
    return data


def normal_delta(old,new,frozen):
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
        size=4*2**mip
        eligible=np.zeros(len(y),bool)
        for box in ROIS.values():
            y0,y1,x0,x1=coast.pixels(box)
            inside=(x*size>=x0)&((x+1)*size<=x1)&(y*size>=y0)&((y+1)*size<=y1)
            if not inside.any():
                continue
            oy,ox=y[inside],x[inside]
            # Integral image of the small ROI. Check all changed BC3 footprints in bulk.
            accum=np.pad(frozen[y0:y1,x0:x1].cumsum(0,dtype='i4').cumsum(1,dtype='i4'),((1,0),(1,0)))
            ay,ax=oy*size-y0,ox*size-x0
            by,bx=ay+size,ax+size
            eligible[inside]=accum[by,bx]-accum[ay,bx]-accum[by,ax]+accum[ay,ax]==0
        y,x=y[eligible],x[eligible]
        fields.append((offset+16*(y*cols+x),before[y,x],after[y,x]))
        offset+=length
        height,width=max(1,height//2),max(1,width//2)
    coast.require(offset==len(old),'Normal mip table size mismatch')
    return tuple(np.concatenate([v[i] for v in fields]) for i in range(3))


def derived_patch(p,h,new,island,work,delta):
    low_bytes,normal_bytes=previous.height_derived(BASE,work,new)
    low=coast.raster(p,'lf_height_map_lq.dds')
    lo_new=np.frombuffer(low_bytes,'<u2',offset=128).reshape(low.shape)
    # Preserve pre-existing LQ pixels whose source quad was untouched.
    quadrant=(new!=h).reshape(low.shape[0],2,low.shape[1],2).any(axis=(1,3))
    low_keys=np.flatnonzero((low!=lo_new)&quadrant)
    ch_raw=READ(p,CHMF)
    cw,ch=struct.unpack_from('<2I',ch_raw,8)
    y,x=np.nonzero(new[::4,::4]!=h[::4,::4])
    coast.require((y<ch).all() and (x<cw).all(),'CHMF sample outside source')
    decoded=previous.read_chmf(ch_raw,work)[2]
    native=normal_delta(READ(p,NORMAL),normal_bytes,island)
    previous.ROIS=ROIS
    camera=previous.camera_pixels(READ(p,CAMERA),h,new,island)
    fields={'low':(low_keys,low.ravel()[low_keys],lo_new.ravel()[low_keys]),
            'chmf':(y*cw+x,decoded[y,x],new[y*4,x*4]),'normal':native,'camera':camera}
    previous.save_fields(delta/'derivatives.npz',fields)
    print('DERIVATIVE_SAMPLES', {k:len(v[0]) for k,v in fields.items()},flush=True)
    return {'chmf':[ch,cw]}, {name:SHA(before.tobytes()) for name,(_,before,_) in fields.items()}


def create(work,delta):
    guard()
    previous.check_base(BASE)
    p,l,d,t,h,s,new,island,ground_fixed,height_fixed,edits=plan(work)
    from fast_validate import stretch_check
    coast.require(stretch_check(p,d,t,h,s,new,edits),'Proposed shore adds stretched ground')
    delta.mkdir()
    changes={}
    for tag,box in ROIS.items():
        sl=coast.crop(box)
        add=new[sl].astype('f4')-h[sl]
        np.save(delta/(tag+'.npy'),add)
        changes[tag]={'changed_height_samples':int(np.count_nonzero(add)),
                      'tile_replacements_or_removals':len(edits[tag]['replace_or_remove']),
                      'tile_additions':len(edits[tag]['add'])}
    geometry,derived_hashes=derived_patch(p,h,new,island,work,delta)
    coast.save_json(delta/'tiles.json',edits)
    coast.save_json(delta/'manifest.json',{'format':1,'source_east_sha256':FILE_SHA(BASE/X),
        'source_lakes_sha256':FILE_SHA(BASE/Y),'rois':json.loads((OUT/'rois.json').read_text())['rois'],
        'preconditions':fingerprints(t,h,s,edits),'derived_before_sha256':derived_hashes,
        'geometry':geometry,'changes':changes})
    coast.save_json(delta/'sha256.json',{path.name:FILE_SHA(path) for path in sorted(delta.iterdir())})
    guard()


class MemoryTileList:
    def __init__(self, raw):
        self.raw=raw

    def get(self, member):
        coast.require(member==LIST,'Unexpected temporary member request')
        return member

    def read(self, member):
        return self.raw


def apply_tile_delta(t,d,raw,edits):
    merged=aggregation(edits)
    result=tiles.apply_tiles(raw,merged,d)
    after=coast.tile_inventory(MemoryTileList(result),d)
    coast.require(after[0][:len(t[0])]==t[0],'Original tile strings changed')
    for tag,box in ROIS.items():
        for item in edits[tag]['replace_or_remove']+edits[tag]['add']:
            for version in ([{'record':item['before'],'key':item['key']},*item['after']]
                            if 'before' in item else [item]):
                name,raw=version['record']
                x,y,a=version['key']
                definition=d[name.rsplit('\\',1)[0]]
                flag=np.frombuffer(b'\0'*4+bytes.fromhex(raw),dtype=t[2].dtype)[0]['f']
                width,height=definition.width,definition.height
                if flag & (32|128):
                    width,height=height,width
                q0,q1,r0,r1=box
                coast.require(2*q0<=x and x+width<=2*q1 and 2*(880-r1)<=y and y+height<=2*(880-r0),
                              f'Tile outside {tag}: {(x,y,a)} {name}')
                coast.require(not definition.family.startswith(ROAD) and
                              (a in coast.GROUND or (a==7 and definition.family=='sea_coast')),
                              f'Unexpected tile target: {name}')
    outside=lambda rows: ~np.logical_or.reduce([coast.enclosed_records(rows,b) for b in ROIS.values()])
    for label,predicate in [('Outside',outside),('Road/forest',lambda rows: np.char.startswith(rows[7],'road') |
          np.char.startswith(rows[7],'forest') | np.char.startswith(rows[7],'river_crossing'))]:
        a,b=(rows[2][predicate(rows)] for rows in (t,after))
        coast.require(np.array_equal(a,b),f'{label} tile records changed')
    return result,after


def prepare(base,work,delta):
    guard()
    for name,digest in json.loads((delta/'sha256.json').read_text()).items():
        coast.require(FILE_SHA(delta/name)==digest,f'Delta checksum mismatch: {name}')
    data=json.loads((delta/'manifest.json').read_text())
    coast.require(data['format']==1 and data['rois']==json.loads((OUT/'rois.json').read_text())['rois'],
                  'ROI declaration differed')
    edits=json.loads((delta/'tiles.json').read_text())
    p,l,d,h,s=coast.inputs(base)
    coast.require(FILE_SHA(base/Y)==data['source_lakes_sha256'],'Lakes database/alpha dependency changed')
    t=coast.tile_inventory(p,d)
    actual=fingerprints(t,h,s,edits)
    for tag,expected in data['preconditions'].items():
        mismatched=[key for key,value in expected.items() if actual[tag][key]!=value]
        coast.require(not mismatched,f'PRECONDITION_FAIL {tag}: {", ".join(mismatched)}')
        print('PRECONDITION_PASS',tag,flush=True)
    new=np.array(h)
    for tag,box in ROIS.items():
        values=np.load(delta/(tag+'.npy'),allow_pickle=False)
        sl=coast.crop(box)
        coast.require(values.shape==h[sl].shape and values.dtype==np.dtype('f4') and np.isfinite(values).all(),
                      f'Invalid height payload {tag}')
        new[sl]=np.clip(np.rint(h[sl].astype('f4')+values),0,65535).astype('<u2')
    raw_tile,after=apply_tile_delta(t,d,READ(p,LIST),edits)
    raw_hq=READ(p,HEIGHT)
    coast.require(len(raw_hq)==128+h.nbytes,'HQ member has extra data')
    output={HEIGHT:raw_hq[:128]+new.tobytes(),LIST:raw_tile}
    with np.load(delta/'derivatives.npz',allow_pickle=False) as fields:
        def get(name):
            index,before,after=(fields[f'{name}_{part}'] for part in ('index','before','after'))
            coast.require(SHA(before.tobytes())==data['derived_before_sha256'][name],f'{name} derivative hash mismatch')
            return index,before,after
        raw=bytearray(READ(p,LOW))
        previous.patch_values(np.frombuffer(raw,'<u2',offset=128),*get('low'),'LQ')
        output[LOW]=bytes(raw)
        sys.path.insert(0,str(R/'out/build/east_probe'))
        output[CHMF]=previous.change_chmf(READ(p,CHMF),data['geometry']['chmf'],*get('chmf'),work)
        raw=bytearray(READ(p,NORMAL))
        offset,before,desired=get('normal')
        previous.patch_values(np.frombuffer(raw,'u1'),offset[:,None]+np.arange(16),before,desired,'BC3')
        output[NORMAL]=bytes(raw)
        raw=READ(p,CAMERA)
        im=Image.open(io.BytesIO(raw))
        pixels=np.asarray(im).copy()
        previous.patch_values(pixels.ravel(),*get('camera'),'Camera')
        encoded=previous.encode_png(im,pixels)
        if encoded:
            output[CAMERA]=encoded
    guard()
    return p,l,h,s,new,t,after,output


def verify_footprint(base,work,prepared):
    p,l,h,s,new,t,after,output=prepared
    show_shape=h.shape
    scope=coast.box_mask(show_shape,ROIS.values())
    change=(h!=new)
    coast.require(not change[~scope].any(),'Outside HQ differs')
    original=coast.raster(p,'lf_height_map_lq.dds')
    final=np.frombuffer(output[LOW],'<u2',offset=128).reshape(original.shape)
    pool=scope.reshape(*np.array([original.shape[0],2,original.shape[1],2])).all((1,3))
    coast.require(not (original[~pool]!=final[~pool]).any(),'Outside LQ differs')
    a,b=(previous.read_chmf(raw,work)[2] for raw in (READ(p,CHMF),output[CHMF]))
    yy,xx=np.nonzero(a!=b)
    coast.require(scope[yy*4,xx*4].all(),'Outside CHMF differs')
    before=READ(p,NORMAL)
    named=normal_delta(before,output[NORMAL],np.zeros(show_shape,bool))
    coast.require(int(np.count_nonzero(named[1]!=named[2]))==int(np.count_nonzero(
        np.frombuffer(before,'u1')!=np.frombuffer(output[NORMAL],'u1'))),'Outside BC3 normal differs')
    if CAMERA in output:
        a,b=(np.asarray(Image.open(io.BytesIO(raw))) for raw in (READ(p,CAMERA),output[CAMERA]))
        y,x=np.nonzero(a!=b)
        iy=np.rint(y*(h.shape[0]-1)/(a.shape[0]-1)).astype(int)
        ix=np.rint(x*(h.shape[1]-1)/(a.shape[1]-1)).astype(int)
        coast.require(scope[iy,ix].all(),'Outside camera height differs')
    print('OUTSIDE PASS HQ, LQ, CHMF, normals, camera and tile records; ROAD_RECORDS PASS',flush=True)
    if base.resolve()==BASE.resolve():
        model=Map('V3')
        island,ground,height=placement_masks(model,p,h,t,work)
        coast.require(not change[height].any(),'Height edit touches protected landings, props, or trees')
        groups=json.loads((TASKS/'e31_strait_coasts/out/island_cells.json').read_text())
        for key in ('att_reg_tsushima','att_reg_iki','att_reg_india_anuradhapura'):
            y,x=np.nonzero(model.s.region==model.s.keys.index(key))
            entry=groups.get(key,{'core':[],'guard':[]})
            mask=coast.island_mask(show_shape,{key:{'core':[*entry['core'],*zip(x.tolist(),y.tolist())],
                                                   'guard':entry['guard']}})
            coast.require(not change[mask].any(),'Island height changed '+key)
            aa,bb=(rows[2][coast.contains(rows,mask)] for rows in (t,after))
            coast.require(np.array_equal(aa,bb),'Island tiles changed '+key)
            print('ISL_SETTLEMENT_HEIGHTS PASS',key,int(mask.sum()),SHA(h[mask].tobytes()),flush=True)
        coast.require(not change[island].any(),'Island guard changed')


def emit(base,dest,work,delta):
    prepared=prepare(base,work,delta)
    p,l,_,_,_,_,_,output=prepared
    verify_footprint(base,work,prepared)
    if dest is None:
        print('DELTA_CHECK_ONLY PASS',flush=True)
        return
    coast.require(not (set(output)&LOGIC) and set(output)<=previous.ALLOWED,'Unexpected member delta')
    guard()
    dest.mkdir()
    previous.write_archive(p,dest/X,output)
    subprocess.run(['cp','-c','-p',base/Y,dest/Y],check=True)
    q=coast.Pack(dest/X)
    for name in sorted(LOGIC):
        old,new=(digest(pk,name) for pk in (p,q))
        coast.require(old==new,f'Logic bytes changed: {name}')
        print('LOGIC_BYTES',name,new,flush=True)
    receipt={name:FILE_SHA(dest/name) for name in (X,Y)}
    coast.require(receipt[Y]==FILE_SHA(base/Y),'Lakes clone mismatch')
    (dest/'SET_SHAS.txt').write_text(''.join(f'{sha}  {name}\n' for name,sha in receipt.items()))
    print('LOGIC_BYTES PASS and lakes pack byte-identical',flush=True)
    guard()


if __name__=='__main__':
    mode,*args=sys.argv[1:]
    if mode=='create':
        create(*map(Path,args))
    elif mode in ('apply','check'):
        base,work,delta,*dest=map(Path,args)
        emit(base,dest[0] if dest else None,work,delta)
    else:
        raise SystemExit('Expected create, apply or check')

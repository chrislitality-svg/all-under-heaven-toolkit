"""Replay local native height edits and their compressed derivatives over already merged map members."""
import io
import os
import struct
import tempfile
import argparse
from pathlib import Path
from PIL import Image
from repair_coast import art,engine,ROOT
import numpy as np
import sys
sys.path.insert(0,str(ROOT/'out/build/east_probe'))

def merge(input_dir,delta,box,out_dir,base=None):
    art.guard()
    if out_dir.exists():raise FileExistsError(out_dir)
    base=base or ROOT/'out/build/east_geo_r6/w23/content/p11_101V4'
    basepack=art.coast.Pack(base/art.coast.X)
    def source(key):
        f=input_dir/key.rsplit('\\',1)[-1]
        return f.read_bytes() if f.is_file() else engine.READ(basepack,key)
    out_dir.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out_dir.parent,prefix='.coast_') as td:
        tmp=Path(td); result=tmp/'members';result.mkdir()
        def write(key,data):
            name=key.rsplit('\\',1)[-1]
            (result/name).write_bytes(data)
        h=bytearray(source(engine.HEIGHT))
        shape=struct.unpack_from('<II',h,12)
        hq=np.frombuffer(h,'<u2',offset=128).reshape(shape)
        original_hq=art.coast.raster(basepack,'lf_height_map.dds')
        s=art.coast.crop(tuple(box))
        add=np.load(delta/'height_delta.npy',allow_pickle=False)
        if hq[s].shape!=add.shape:raise ValueError(f'Height delta has shape {add.shape}, box has {hq[s].shape}')
        used=add!=0
        if not np.array_equal(hq[s][used],original_hq[s][used]):
            raise ValueError('The two regions edit the same original terrain heights')
        numbers=hq[s][used].astype('f4')+add[used]
        if not ((numbers>=0)&(numbers<=65535)).all():raise ValueError('Height outside supported range')
        hq[s][used]=np.rint(numbers).astype('<u2')
        write(engine.HEIGHT,h);del hq,h
        with np.load(delta/'derivatives.npz',allow_pickle=False) as u:
            def fields(k):
                return tuple(u[k+'_'+s] for s in ('index','before','after'))
            low=bytearray(source(engine.LOW))
            art.previous.patch_values(np.frombuffer(low,'<u2',offset=128),*fields('low'),'low')
            write(engine.LOW,low);del low
            ch=source(engine.CHMF)
            w,h=struct.unpack_from('<II',ch,8)
            ch=art.previous.change_chmf(ch,[h,w],*fields('chmf'),tmp)
            write(engine.CHMF,ch);del ch
            normal=bytearray(source(engine.NORMAL))
            index,before,after=fields('normal')
            art.previous.patch_values(np.frombuffer(normal,'u1'),index[:,None]+np.arange(16),before,after,'normal')
            write(engine.NORMAL,normal);del normal
            index,before,after=fields('camera')
            if len(index):
                cam=Image.open(io.BytesIO(source(engine.CAMERA)))
                frame=np.asarray(cam).copy()
                art.previous.patch_values(frame.ravel(),index,before,after,'camera')
                encoded=art.previous.encode_png(cam,frame)
                if encoded:write(engine.CAMERA,encoded)
            elif (input_dir/'camera_heightmap.png').exists():
                write(engine.CAMERA,source(engine.CAMERA))
            print('COMBINED',tuple(box),'height',int(used.sum()),{k:len(fields(k)[0]) for k in ('low','chmf','normal','camera')})
        os.rename(result,out_dir)
if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('input_members',type=Path)
    a.add_argument('delta',type=Path)
    a.add_argument('out_members',type=Path)
    a.add_argument('--box',nargs=4,required=True,type=int,metavar=('Q0','Q1','R0','R1'))
    a.add_argument('--base',type=Path)
    n=a.parse_args();merge(n.input_members,n.delta,n.box,n.out_members,n.base)

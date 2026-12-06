"""Read terrain and match its local raster and tile data against existing frames."""
from collections import Counter
from pathlib import Path
import hashlib
import struct
import sys

import numpy as np
from scipy import ndimage as ndi
from PIL import Image

OUT = Path(__file__).resolve().parent
R = OUT.parents[3]
B = R / 'out/build/east_geo_r6'
W = B / 'w23'
sys.path[:0] = [str(R / 'tools/map11lib'), str(R / 'pytools'),
                str(R / 'out/codex_tasks/e4_road_look/out'),
                str(R / 'out/codex_tasks/e14_hepu_changan/out')]
from registration import SX, SY, world, project, interpolate
from build_alpha_lakes import Pack, GAME, DB_NAME, parse_tile_list, parse_database, make_tile_list, rc
from hepu import logic, waterline

X, Y = 'zz_xiyu_x_east_v8.pack', 'zz_xiyu_y_lakes09.pack'
TX = 'terrain\\campaigns\\xiyu_attila_map\\'
VX = 'terrain\\campaigns\\main_attila_map\\'
CAPS = B / 'w21/caps'
BOXES = {'pond': (1702,1723,325,344), 'coast': (1707,1735,326,386),
         'mouth': (1706,1737,382,406), 'salona': (360,399,544,585),
         'alexandria': (515,559,351,385)}
TARGETS = {'kuaiji': (1716,350), 'wujun': (1711,383), 'jingkou': (1703,389),
           'mouth': (1720,392), 'salona': (249.7628/SX,440.2172/SY),
           'alexandria': (355.9454/SX,280.62885/SY)}
GROUND = (1, 6)

def dataset(version):
    p = W / 'content' / f'p11_c16{version}'
    return Pack(p / X), Pack(p / Y)

def read(p, leaf, prefix=TX):
    return p.read(p.get(prefix + leaf))

def raster(p, leaf, prefix=TX, mip=0):
    e = p.get(prefix + leaf)
    p.fh.seek(e['offset'])
    hd = p.fh.read(128)
    h,w = struct.unpack_from('<II', hd, 12)
    offset = e['offset'] + 128
    for _ in range(mip):
        offset += 2*h*w
        h,w = max(1,h//2),max(1,w//2)
    return np.memmap(p.path, '<u2', 'r', offset, (h,w))

def digest(p, name):
    e = p.get(name)
    p.fh.seek(e['offset'])
    h = hashlib.sha256()
    for i in range(0, e['size'], 2**20):
        h.update(p.fh.read(min(e['size']-i,2**20)))
    return h.hexdigest()

def tile_inventory(p, definitions, prefix=TX):
    names, end, records = parse_tile_list(read(p,'terrain.tile_list',prefix))
    fy, fx = rc(records)
    components = [n.split('\\') for n in names]
    family = np.array([n[3] for n in components])
    paths = np.array([n.rsplit('\\',1)[0] for n in names])
    dims = np.array([(definitions[n].width, definitions[n].height) if n in definitions else (1,1) for n in paths])
    si = records['s']
    swap = (records['f'] & (32|128)) != 0
    rw,rh = np.where(swap[:,None], dims[si,::-1], dims[si]).T
    return names, end, records, fy, fx, rw, rh, family[si], paths[si]

def overlap(t, box):
    c0,c1,r0,r1 = box
    _,_,_,y,x,w,h,_,_ = t
    return np.flatnonzero((x+w>2*c0)&(x<2*c1)&(y+h>2*(880-r1))&(y<2*(880-r0)))

def region(h,s,box):
    c0,c1,r0,r1 = box
    yy = np.arange((880-r1)*8,(880-r0)*8)
    xx = np.arange(c0*8,c1*8)
    return yy,xx,np.asarray(h[np.ix_(yy,xx)]),waterline(s,h.shape,yy,xx)

def frame(scene, version='r9'):
    nn, side = {'salona':('kuaiji','van'),'alexandria':('mouth','van')}.get(scene,(scene,'ours'))
    return Image.open(CAPS / f'm8d_jn{version}_jn_{nn}_c_h0_{side}.png').convert('RGB')

def main():
    packs = {v:dataset(v) for v in ('r8','r9','b5')}
    p, y = packs['r9']
    defs = parse_database(y.read(y.get(DB_NAME)))[2]
    t = tile_inventory(p,defs)
    names,end,rec,fy,fx,rw,rh,family,paths = t
    for v, (p2,y2) in packs.items():
        print(v,'tile',digest(p2,TX+'terrain.tile_list'),'surface',digest(p2,TX+'lf_sea_height_map.dds'),
              'DB',digest(y2,DB_NAME),'LQ',digest(p2,TX+'lf_height_map_lq.dds'))
    h = raster(p,'lf_height_map.dds')
    s = raster(p,'lf_sea_height_map.dds')
    lq = raster(p,'lf_height_map_lq.dds')
    print('dimensions', h.shape,s.shape,lq.shape,rec.dtype)
    for site,box in BOXES.items():
        if site in ('salona','alexandria'):
            continue
        ii = overlap(t,box)
        print(site, Counter((int(rec['a'][i]), family[i]) for i in ii))
        yy,xx,a,line = region(h,s,box)
        lev = s[np.ix_(yy//2,xx//2)]*4
        print('height', np.percentile(a,[0,10,50,90,100]), 'level',np.unique(lev,return_counts=True),'wet',int((a<line).sum()),'low wet',int((lq[np.ix_(yy//2,xx//2)]<line).sum()))
        for i in ii:
            if family[i].startswith(('sea','lake','lakalp','water','sbank','s15','s14')) and (site=='pond' or int(rec['a'][i])==7):
                cr=(fx[i]/2,880-fy[i]/2)
                print(i,*cr,rw[i],rh[i],tuple(rec[i]),paths[i])
    for v,(p,y) in packs.items():
        h = raster(p,'lf_height_map.dds')
        print(v,'pondbox wet',int((lambda q:q[2]<q[3])(region(h,raster(p,'lf_sea_height_map.dds'),BOXES['pond'])).sum()))

if __name__ == '__main__':
    main()

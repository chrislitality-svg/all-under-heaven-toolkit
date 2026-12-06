"""Local art and scope calculations for the three shores of the strait."""
from collections import Counter, defaultdict
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

from coast_data import *
from coast_data import crop, pixels
from jiangnan_data import read
from t1_mapdata import MapDataModel, parse_esf, hex_neighbours
from settlement_gate3 import prepare_cache, gate
from settlement_pads import site_footprint
import terrain_polish as polish
from evidence import clip_for, SHAPE as SHORE_VARIANT
from scene import ground

CM = 'campaign_maps\\xiyu_attila_map\\'
HEIGHT = TX + 'lf_height_map.dds'
LIST = TX + 'terrain.tile_list'
PROP = TX + 'prop_marker.markers'
ROIS = {k: tuple(v) for k, v in json.loads((OUT/'rois.json').read_text())['rois'].items()}
ISLAND_KEYS = ('att_reg_tsushima', 'att_reg_iki')
LOOK = (1783, 1918, 396, 461)
GROUND = (1, 6)
GROUND_PATH = TILE + '\\'
MAIN_TERRAIN = TASKS/'e22_terrain_polish/out'
OLD_WINDOW = (1826, 1861, 404, 441)
RIM = 10

def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False)+'\n')


def smooth(distance, width):
    return polish.smoothstep(distance.astype('f4', copy=False) / np.float32(width))


def box_mask(shape, boxes):
    mask = np.zeros(shape, bool)
    for box in boxes:
        mask[crop(box)] = True
    return mask


def contains(t, mask):
    """Select full tile footprints intersecting a raster-pixel mask."""
    fy, fx, w, h = t[3:7]
    y0, x0 = 4*fy, 4*fx
    y1, x1 = np.minimum(y0+4*h, mask.shape[0]), np.minimum(x0+4*w, mask.shape[1])
    # Tile bounds are multiples of four. Reduce protected samples once.
    m = mask.reshape(mask.shape[0]//4, 4, mask.shape[1]//4, 4).any((1, 3))
    s = np.pad(m.cumsum(0, dtype='i4').cumsum(1, dtype='i4'), ((1,0),(1,0)))
    a,b,c,d = (np.clip(v//4,0,lim) for v,lim in zip((y0,x0,y1,x1),
                                                      (m.shape[0],m.shape[1])*2))
    return s[c,d] - s[a,d] - s[c,b] + s[a,b] > 0


def enclosed_records(t, box):
    y0,y1,x0,x1 = pixels(box)
    y,x,w,h = t[3:7]
    return (4*y >= y0) & (4*(y+h) <= y1) & (4*x >= x0) & (4*(x+w) <= x1)


def island_cells(a, p):
    md = MapDataModel(parse_esf(p.read(p.get(CM+'map_data.esf'))))
    groups = {}
    for key in ISLAND_KEYS:
        idx = a.keys.index(key)
        require(not md.region_records()[idx].kids()[1].value, f'{key} must be a land region')
        rr, cc = np.nonzero(a.regions == idx)
        land = set(zip(map(int, cc), map(int, rr)))
        sites = [s for s in a.sites if s.region == key and s.kind in
                 ('capital','town','port','berth','village','reserve')]
        require(any(s.kind == 'berth' for s in sites), f'Missing island berth for {key}')
        occupied = {c for s in sites for c in (*s.area, *s.positions)}
        core = land | occupied
        guard = {n for c,r in core for n in hex_neighbours(c,r,a.width,a.rows)}-core
        groups[key] = {'land': sorted(land), 'slots_anchors_berths': sorted(occupied),
                       'core': sorted(core), 'guard': sorted(guard)}
    return groups


def island_mask(shape, groups):
    mask = np.zeros(shape, bool)
    for group in groups.values():
        for c,r in (*group['core'], *group['guard']):
            y = 8*(880-r)
            # Verify the full native footprint and both conventional grid bins.
            mask[y-8:y+4,8*c:8*c+8] = True
    return mask


def audit(base, work):
    prepare_cache(work.resolve())
    return gate.Audit(base)


def marker_coordinates(raw):
    header, records, models = gate.decode_markers(raw)
    m = records['m'][:,3,:]
    x = m[:,0].astype('f8')*2.99487*4+1.5
    y = (1760.35-m[:,2].astype('f8')*2.99511)*4+1.5
    return header, records, models, y, x


def sample_mask(mask, yy, xx):
    y = np.clip(yy.astype(int), 0, mask.shape[0]-2)
    x = np.clip(xx.astype(int), 0, mask.shape[1]-2)
    return mask[y,x] | mask[y+1,x] | mask[y,x+1] | mask[y+1,x+1]


def settlement_mask(a):
    ret = np.zeros(a.height.shape, bool)
    y0,y1,x0,x1 = pixels(LOOK)
    for site in a.sites:
        b = a.bounds(site, 5)
        sy,ey,sx,ex = b
        if sy>=y1 or ey<=y0 or sx>=x1 or ex<=x0:
            continue
        shape,_ = site_footprint(a,site,b)
        shape = ndi.binary_dilation(shape, iterations=2)
        ret[sy:ey,sx:ex] |= shape
    _,_,_,yy,xx = marker_coordinates(a.read('terrain','prop_marker.markers'))
    for y,x in zip(yy[(yy>=y0)&(yy<y1)&(xx>=x0)&(xx<x1)],
                   xx[(yy>=y0)&(yy<y1)&(xx>=x0)&(xx<x1)]):
        cy,cx = int(y),int(x)
        ret[cy-3:cy+5,cx-3:cx+5] = True
    return ret


def tile_rect(t,i,dy=0,dx=0):
    y,x,w,h = (int(z[i])*4 for z in t[3:7])
    return np.s_[y-dy:y-dy+h,x-dx:x-dx+w]


def outdated_cliffs(t, h, s, fixed):
    """Old cliff decals crossing the actual waterline within the three ROIs."""
    removed = set()
    for tag,box in ROIS.items():
        yy,xx,depth,_,_ = terrain(box,h,s)
        ids = np.flatnonzero(enclosed_records(t,box) & (t[7]=='cliff_custom') & (t[2]['a']==7))
        for i in ids:
            rect = tile_rect(t,i,yy[0],xx[0])
            z = depth[rect]
            if np.min(z) < 40 and np.max(z) > 0 and not fixed[tile_rect(t,i)].any():
                removed.add(int(i))
        print('L7_CLIFF_CANDIDATES',tag,len(ids),flush=True)
    return removed


def shape_proposal(h,s,a,t,fixed,removed,out):
    allowed = np.zeros(h.shape,bool)
    new = np.lib.format.open_memmap(out,'w+',dtype='<u2',shape=h.shape)
    new[:] = h
    yy,xx,depth,_,_ = terrain(LOOK,h,s)
    dry = depth >= 0
    labels, _ = ndi.label(~dry)
    borders = np.unique(np.r_[labels[0], labels[-1], labels[:,0], labels[:,-1]])
    open_water = np.isin(labels, borders[borders!=0])
    coast_distance = ndi.distance_transform_edt(~open_water).astype('f4')
    for tag,box in ROIS.items():
        yy,xx,depth,raw,line = terrain(box,h,s)
        region = crop(box)
        y0,y1,x0,x1 = pixels(box)
        ly0,_,lx0,_ = pixels(LOOK)
        coast = coast_distance[y0-ly0:y1-ly0,x0-lx0:x1-lx0] < 24
        inside = np.pad(np.ones(depth.shape, bool), 1)
        rim = ndi.distance_transform_edt(inside)[1:-1,1:-1].astype('f4')
        dry = depth >= 0
        sdf = ndi.distance_transform_edt(dry).astype('f4') - ndi.distance_transform_edt(~dry).astype('f4')
        zone = coast & (np.abs(sdf)<22) & ~fixed[region]
        # Leave road and river overlays upright, with their underlying terrain.
        for i in overlap(t,box):
            if t[2]['a'][i] != 7 or i in removed or t[7][i] == 'sea_coast':
                continue
            ty,tx,w,hh = (int(d[i])*4 for d in t[3:7])
            zone[max(0,ty-y0):min(y1-y0,ty+hh-y0),max(0,tx-x0):min(x1-x0,tx+w-x0)] = False
        weight = smooth(ndi.distance_transform_edt(zone), RIM)*smooth(rim,RIM)
        rounded = ndi.gaussian_filter(np.clip(sdf,-16,16), 4.2, mode='nearest')
        local = ndi.gaussian_filter(np.clip(depth,-1300,1800), 3.0, mode='nearest')
        # Narrow signed-distance ramp gives a roll at the waterline. Match
        # back to the original terrain on both sides and at the ROI rim.
        near = smooth(12-np.abs(rounded), 8)
        target = local*(1-near) + np.clip(rounded*62,-820,820)*near
        proposed = np.clip(np.rint(raw.astype('f4') + weight*(target-depth)),0,65535).astype('<u2')
        # Keep the wetness class of any walkable grid bin with a marginal
        # dry share. Fade to unchanged over the entire offending cell.
        def dry_counts(arr):
            return (arr>=line).reshape(len(yy)//8,8,len(xx)//8,8).sum((1,3))
        route = a.ppd[np.ix_(879-yy[::8]//8,xx[::8]//8)] == 0
        risk = route & (dry_counts(raw)>=33) & (dry_counts(proposed)<33)
        if risk.any():
            ry,rx = np.nonzero(risk)
            blocked = np.zeros(depth.shape,bool)
            for i,j in zip(ry,rx):
                blocked[8*i:8*i+8,8*j:8*j+8] = True
            weight *= smooth(ndi.distance_transform_edt(~blocked),8)
            proposed = np.clip(np.rint(raw.astype('f4') + weight*(target-depth)),0,65535).astype('<u2')
        allowed[region] = zone & (weight>0)
        new[region] = proposed
        print('HEIGHT_PROPOSAL',tag,int(np.count_nonzero(proposed!=raw)),
              'wet class crossed',int(np.count_nonzero((proposed>=line)!=dry)),flush=True)
    new.flush()
    return allowed


def prepare(work):
    p,lakes,definitions,h,s = inputs(BASE)
    t = tile_inventory(p,definitions)
    a = audit(BASE,work)
    islands = island_cells(a,p)
    exclusion = island_mask(h.shape,islands)
    pads = settlement_mask(a)
    fixed = exclusion | pads
    removed = outdated_cliffs(t,h,s,fixed)
    print('ISLAND_SCOPE', {k:{a:len(b) for a,b in v.items()} for k,v in islands.items()}, flush=True)
    save_json(work/'islands.json',islands)
    save_json(work/'cliffs.json',sorted(removed))
    np.save(work/'before.npy',h)
    allowed = shape_proposal(h,s,a,t,fixed,removed,work/'proposal.npy')
    np.save(work/'protect.npy',~allowed)
    # Run the stock final height step with the original build dependencies
    # and a local write root. Skip only those obsolete cliff masks already
    # selected for removal from layer 7.
    old_geometry = polish.protected_geometry
    r = t[2]
    removed_boxes = {tuple(int(v[i])*4 for v in (t[3],t[3]+t[6],t[4],t[4]+t[5])) for i in removed}
    def actual_cliffs(pack):
        types,cliffs = old_geometry(pack)
        keep = np.array([tuple(z) not in removed_boxes for z in cliffs], dtype=bool)
        return types,cliffs[keep]
    polish.HERE = OUT
    polish.protected_geometry = actual_cliffs
    argv = ['terrain_polish.py', str(work/'before.npy'),str(work/'proposal.npy'),
            str(BASE),str(work/'height.npy'),'--protect',str(work/'protect.npy'),
            '--shore-band','12','--slope','88']
    for c0,c1,r0,r1 in ROIS.values():
        argv.extend(['--roi',str(r0),str(r1),str(c0),str(c1)])
    sys.argv = argv
    require(polish.main(), 'terrain_polish failed')
    print('HEIGHT_LAST_STEP TERRAIN_POLISH_PASS',flush=True)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))

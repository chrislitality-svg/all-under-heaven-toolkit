"""Replay the shipped PPD generator and patch the campaign map's local metadata."""
import csv
import json
import struct
import zlib
from collections import defaultdict
from pathlib import Path
import sys

from coast_common import *
from hexbuild_1016 import MapHex16
from pack import Pack
import t1_mapdata as M
import t2_ppd as T

OLD_PPD_SHA = 'fd823c0c9478386c5bdbbcff8c684f6d65fe65154ef7da9f551ea9566345177c'
HEX_SHA = 'e659f084577db1a6a5771738182fbcc3fb78d001fd8f48fa8d91c1c19ff832f6'
KINDS = {'land':0,'sea':1,'beach':2,'cliff':3}


def ppd_source(stage, destination):
    source = GROW/'ppdsrc_101Q.hex'
    require(sha(source) == OLD_PPD_SHA, '101T_u PPD source changed')
    paths = (E33_OUT, E33B_OUT, BASE_HEX.parent)
    for index, prior in enumerate(paths):
        target = stage/f'replay_{index}.hex' if index < len(paths)-1 else destination
        patch_hex(source, target, read_flips(prior))
        if index:
            source.unlink()
        source = target


def prepare(stage):
    require(sha(BASE_HEX) == HEX_SHA, '101V3 authoring hex changed')
    pack = Pack(BASE/X)
    with pack.fh:
        for name in ('map_data.esf','pathfinding.ppd','hlp_data.esf','startpos.esf'):
            key = 'campaigns\\main_attila\\'+name if name == 'startpos.esf' else CM+name
            (stage/name).write_bytes(pack.read(pack.get(key)))


def read_flips(stage):
    with (stage/'flips.csv').open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    return {(int(row['q']),int(row['r'])):row for row in rows}


def patch_hex(source, destination, flips, ppd=False):
    hx = MapHex16.load(source)
    a = np.frombuffer(hx.cells,'u1').reshape(ROWS,WIDTH,16)
    old = a.copy()
    for (q,r), row in flips.items():
        d,e = int(row['donor_q']),int(row['donor_r'])
        i = hx.idx(q,r)
        require(hx.get_sealow(i)==KINDS[row.get('old_ppd_class',row['old_class']) if ppd else row['old_class']] and hx.get_slot(i)==-1,
                f'bad original HEX class/slot {(q,r)}')
        require(hx.get_slot(hx.idx(d,e))==-1,'donor is a slot')
        require(hx.region_name(hx.get_region(hx.idx(d,e)))==row['new_region'],
                f'donor region mismatch at {(d,e)}')
        a[r,q] = old[e,d]
        a[r,q,3:5] = 0
        a[r,q,5] &= 0xf0
        if row['new_class'] != 'sea':
            a[r,q,15] &= 3
        hx.set_sealow(i,KINDS[row['new_class']])
        hx.set_slot(i,-1)
        require(hx.get_passable(i),f'donor is impassable at {(d,e)}')
    yy,xx = np.nonzero(np.any(a!=old,axis=2))
    require(set(zip(xx,yy))==flips.keys(),'HEX changed outside flip list')
    payload = hx.body_bytes()
    destination.write_bytes(payload + struct.pack('<I',zlib.crc32(payload)))
    print('HEX_LOCALITY PASS',destination.name,len(flips),flush=True)


def local_contacts(regions, can_walk, cells):
    # Each set contains the local endpoints that meet the target region.
    borders = defaultdict(set)
    traversable = defaultdict(set)
    for q,r in cells:
        src = int(regions[r,q])
        for a,b in neighbours((q,r)):
            other = int(regions[b,a])
            if src == other:
                continue
            borders[src,other].add((q,r))
            if can_walk[r,q] and can_walk[b,a]:
                traversable[src,other].add((q,r))
    return borders, traversable


def set_count(record, index, count):
    try:
        M.set_scalar(record.kids()[index], count)
    except ValueError:
        record.groups[0][1][index] = M.make_u32_count(count)


def geometry(record, where, offset, fit):
    y,x = np.nonzero(where)
    require(len(x)>0, 'unexpected removal of a complete region or area')
    bounds = int(x.min()),int(y.min()),int(x.max()),int(y.max())
    kids = record.kids()
    if bounds != tuple(c.value for c in kids[4:8]):
        for node,value in zip(kids[4:8],bounds):
            M.set_scalar(node,value)
        for node,value in zip(kids[offset:offset+2],M.world_bbox(fit,*bounds)):
            M.set_scalar(node,value)
    return len(x)


def patch_map(stage, flips):
    raw = (stage/'map_data.esf').read_bytes()
    model = M.MapDataModel(M.parse_esf(raw))
    require(M.write_esf(model.doc)==raw,'base map data cannot round-trip')
    grid = packed_grid(model)
    old_area = region_areas(grid)
    original_node = model.grid_node.kids()[2]
    areas = set()
    for (q,r),row in flips.items():
        d,e = int(row['donor_q']),int(row['donor_r'])
        grid[r,q] = grid[e,d]
        grid[r,q,5] = 0
        areas.update((int(old_area[r,q]),int(old_area[e,d])))
    new_area = region_areas(grid)
    yy,xx = np.nonzero(new_area!=old_area)
    require(set(zip(xx,yy))==flips.keys(),'map_data changed outside flip list')
    data = bytes(model.grid)
    model.grid_node.groups[0][1][2] = M.VNode(original_node.marker,data,
                                              original_node.raw[:-len(data)]+data)
    records = model.region_records()
    keys = model.keys()
    fit = M.fit_world_transform(model)
    old_regions,new_regions = old_area&511,new_area&511
    changed_regions = {a&511 for a in areas}
    report = []
    for i in sorted(changed_regions):
        rec = records[i]
        old_count = rec.kids()[8].value
        new_count = geometry(rec,new_regions==i,2,fit)
        set_count(rec,8,new_count)
        report.append(f'{i} {keys[i]} cells {old_count} -> {new_count}')
        for tag in sorted(a for a in areas if (a&511)==i):
            ix = tag>>9
            a = rec.kids()[14].groups[ix][1][0]
            n = geometry(a,new_area==tag,1,fit)
            set_count(a,12,n)
            q,r = (v.value for v in a.kids()[10:12])
            require((old_area[r,q]!=tag or new_area[r,q]==tag),f'representative cell removed: {keys[i]} {ix}')
            report.append(f'  area {ix} label {a.kids()[3].value} count {n}')

    cell_scope = flips.keys() | ring(flips)
    hexes = [MapHex16.load(src) for src in (BASE_HEX,stage/NEW_HEX)]
    passability = [(np.frombuffer(h.cells,'u1').reshape(ROWS,WIDTH,16)[...,2]&8)==0 for h in hexes]
    old_contacts, old_pass = local_contacts(old_regions,passability[0],cell_scope)
    new_contacts, new_pass = local_contacts(new_regions,passability[1],cell_scope)
    for i,j in sorted(old_contacts.keys() | new_contacts.keys()):
        before, after = old_contacts[i,j], new_contacts[i,j]
        p0, p1 = old_pass[i,j], new_pass[i,j]
        if len(before)==len(after) and len(p0)==len(p1):
            continue
        fields=records[i].kids()
        matches = [(b,entry) for b,block in enumerate(fields[9:13]) for entry in block.groups
                   if entry[1][0].value == j]
        same = fields[1].value==records[j].kids()[1].value
        if not matches:
            if before or not after:
                # Retain a shipped omission when the existing contact persists.
                report.append(f'  {keys[i]} -> {keys[j]} existing unlisted contact {len(before)} -> {len(after)}')
                continue
            b = (0 if p1 else 1) if same else 3
            fields[9+b].groups.append(M.pair_group(j,len(p1) if b==0 else len(after)))
            report.append(f'  {keys[i]} -> {keys[j]} new block {b} weight {len(p1) if b==0 else len(after)}')
            continue
        for b, entry in matches:
            # Same-domain links count traversable border cells. Cross-domain
            # links in the shipped data include port/amphibious categories.
            delta = len(p1)-len(p0) if b in (0,2) else len(after)-len(before)
            n = entry[1][1].value
            if delta:
                weight = n+delta
                if b == 2:
                    # Port adjacency is a fixed berth link, not the length of a shoreline.
                    continue
                if weight <= 0:
                    origins = np.argwhere(new_regions == i)
                    full, traversable = local_contacts(new_regions,passability[1],
                                                        ((int(q),int(r)) for r,q in origins))
                    weight = len((traversable if b == 0 else full)[i,j])
                if weight:
                    M.set_scalar(entry[1][1],weight)
                else:
                    fields[9+b].groups.remove(entry)
                report.append(f'  {keys[i]} -> {keys[j]} block {b} weight {n} -> {weight}')

    out = stage/'map_data_new.esf'
    payload=M.write_esf(model.doc)
    out.write_bytes(payload)
    require(M.write_esf(M.parse_esf(payload))==payload,'candidate map data cannot round-trip')
    result=M.verify_file(out,expect_regions=len(keys))
    require(result['verdict']=='PASS',str(result))
    (stage/'map_diff.txt').write_text('\n'.join(report)+'\n')
    print('\n'.join(report),flush=True)
    print('MAP_VERIFY PASS cell edits',len(flips),'retained region indices',len(keys),flush=True)


def apply(stage):
    flips = read_flips(stage)
    patch_hex(BASE_HEX,stage/NEW_HEX,flips)
    patch_hex(OUT.parent/'source/ppdsrc_101V3.hex',stage/'ppdsrc_101V.hex',flips, ppd=True)
    patch_map(stage,flips)


if __name__ == '__main__':
    {'prepare':prepare,'apply':apply}[sys.argv[1]](Path(sys.argv[2]))

"""Read-only pack access shared by the east audit and its previews."""
import csv
import hashlib
import json
import os
from pathlib import Path
import struct
import sys

import numpy as np

R = Path(os.environ['R'])
C = R/'out/codex_tasks'
W = R/'out/build/east_geo_r6/w23'
OUT = Path(__file__).resolve().parent
EVID = OUT/'evidence'
SETS = {s: W/f'content/p11_101{s}' for s in ('V3', 'T_u', 'L', 'V2a')}
for folder in (R/'tools', R/'pytools', R/'tools/map11lib', C/'e32_frag_audit/out',
               C/'e20_map_precheck/out', C/'r2c_road_art_gate/out/tools'):
    sys.path.insert(0, str(folder))
import frag_gate as frag
import t1_mapdata as tm
import t2_ppd as pp

_, GAME = frag.setup(R)
EAST = 1023
MOUTH = (1668, 374, 1731, 407)
PORTS_SCRIPT = W/'map11/coast'
NAV = (pp.HT_SEA, pp.HT_SETTLEMENT_SEA, pp.HT_RIVER, pp.HT_SETTLEMENT_RIVER)
CAPITALS = ('att_reg_qingzhou_guanggu', 'att_reg_yanzhou_taishan')


def load(path):
    return json.loads(Path(path).read_text())


def dump(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')


def write_csv(path, rows, fields=None):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def bbox(points):
    q, r = np.array(list(points)).T
    return [int(q.min()), int(r.min()), int(q.max())+1, int(r.max())+1]


def inside(q, r, box):
    return box[0] <= q < box[2] and box[1] <= r < box[3]


def crop(box, h=880, scale=8):
    q0, r0, q1, r1 = box
    offset = scale//2
    return np.s_[scale*(h-r1)+offset:scale*(h-r0)+offset, scale*q0:scale*q1]


def read_ppd(source):
    """Read t2_ppd layout without materializing its square heuristic cache."""
    pack, ent = source
    raw = np.memmap(pack.path, 'u1', 'r', ent['offset'], ent['size'])
    magic, version, lands = struct.unpack_from('<QIi', raw)
    if (magic, version) != (pp.PPD_MAGIC, pp.PPD_VERSION):
        raise ValueError('Incompatible PPD')
    offset = 16

    def read(fmt):
        nonlocal offset
        result = struct.unpack_from('<'+fmt, raw, offset)
        offset += struct.calcsize('<'+fmt)
        return result[0] if len(result) == 1 else result

    def skip(n):
        nonlocal offset
        offset += n

    keys = []
    for _ in range(lands):
        length = read('i')
        keys.append(bytes(raw[offset:offset+length]).decode('ascii'))
        skip(length)
    width, height = read('HH')
    cells = raw[offset:offset+width*height*8].reshape(height, width, 8)
    skip(width*height*8)
    skip(2*read('i'))
    groups = read('H')
    group_records = np.ndarray((groups, 2), '<u2', buffer=raw, offset=offset)
    skip(4*groups)
    for _ in keys:
        skip(5*read('H'))
    for _ in range(read('H')):
        _, _, count = read('HHH')
        skip(5*count)
        skip(5*read('H'))
    skip(4*read('H'))
    for _ in range(2*read('H')):
        skip(4*read('H'))
    skip(4*groups*groups)
    skip(4*read('i')+4*groups)
    start_roads = offset
    pairs, masks = set(), {}
    for _ in range(read('H')):
        for _ in range(read('i')):
            a, b = read('HH')
            pairs.add(tuple(sorted((keys[a-1],keys[b-1]))))
        for _ in range(read('H')):
            q, r, mask = read('HHB')
            masks[q,r] = masks.get((q,r), 0) | mask
    return cells, group_records, pairs, masks, hashlib.sha256(raw[start_roads:offset]).hexdigest()


class Map:
    def __init__(self, label):
        self.s = frag.SurveyMap(R, str(SETS[label]), GAME)
        self.label = label
        self.md = tm.MapDataModel(tm.parse_esf(self.read('map_data.esf')))
        self.grid = np.frombuffer(self.md.grid, 'u1').reshape(self.md.h, self.md.w, 7)
        self.ppd, self.groups, self.road_pairs, self.road_masks, self.road_sha = read_ppd(self.member('pathfinding.ppd'))
        self.height = frag.raster(self.s.height_src)
        self.surface = frag.raster(self.s.surface_src)
        self.h, self.w = self.s.rows, self.s.cols
        self.records = dict(zip(self.s.keys, self.md.region_records()))
        self.towns = {k[:-2]: v for k,v in self.s.anchors.items() if k.endswith(':0')}
        self._water = None

    def member(self, name):
        matches = [v for k,v in self.s.entries.items() if k.endswith('\\'+name)]
        if len(matches) != 1:
            raise ValueError(f'{name}: {len(matches)} entries')
        return matches[0]

    def read(self, name):
        return frag.payload(self.member(name))

    def wet(self):
        if self._water is None:
            self._water = self.s.waterline()
        return self._water

    def visible(self):
        return self.wet().reshape(self.h, 4, self.w, 4).mean((1, 3)) >= .30

    def neighbors(self, p):
        return tm.hex_neighbours(*p, self.w, self.h)

    def region(self, p):
        q,r = p
        return self.s.keys[self.s.region[r,q]]

    def footprint(self, name):
        lp = self.records[name].kids()[16].kids()[0].kids()
        x0,y0,x1,y1,stride,bits = [f.value for f in lp]
        return {(q,r) for q in range(x0,x1+1) for r in range(y0,y1+1)
                if bits[((r-y0)*stride+q-x0)//8] & (1 << (((r-y0)*stride+q-x0)%8))}

    def berth(self, name):
        k = self.records[name].kids()
        return tuple(n.value for n in k[19:21])

    def edges(self, p, reciprocal=True):
        q, r = p
        dirs = pp.DIRS[q % 2]
        for d, (dq, dr) in enumerate(dirs):
            a,b = q+dq,r+dr
            if 0 <= a < self.w and 0 <= b < self.h and self.ppd[r,q,d] & 128:
                if not reciprocal or self.ppd[b,a,(d+3)%6] & 128:
                    yield a,b

    def group(self, p):
        q,r=p
        return int(self.groups[int(self.ppd[r,q,6]) | ((int(self.ppd[r,q,7]) & 15) << 8), 0])

    def set_sha(self):
        return (SETS[self.label]/'SET_SHAS.txt').read_text().split()[0]

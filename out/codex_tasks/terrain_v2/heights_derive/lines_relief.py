#!/usr/bin/env python3
"""Relief under road / river decal centres (playbook "Pasted mountain relief must leave roads in valleys"):
relief = h - gaussian(h, 40 px) at each decal centre; vanilla west vs east, for BASE heights and NEW heights.
usage: lines_relief.py BASE.pack NEW.npy [OUT.json]"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import sys, json
import numpy as np
from scipy import ndimage as ndi
sys.path.insert(0, _AUH_ROOT + '/out/codex_tasks/terrain_v2')
import heights_derive_step as HD
from pack import Pack
p = Pack(sys.argv[1])
old = np.frombuffer(p.read(p.get(HD.CL.M_HQ)), np.uint16, HD.H_PX * HD.W_PX, 128).reshape(HD.H_PX, HD.W_PX)
new = np.load(sys.argv[2], mmap_mode='r')
tl, _ = HD.read_tl(p.read(p.get(HD.CL.M_TILES)))
import tiles as T
rec = tl.records
K = np.array([HD.FIT.get(n) or (T.tile_size(n) or 0) for n in tl.names])[rec['s']]
fam = np.array([n.split('\\')[3] if n.count('\\') > 3 else '' for n in tl.names])[rec['s']]
r = (rec['pos'] >> 16).astype(int); c = (rec['pos'] & 65535).astype(int)
out = {}
for nm, H in (('base', old), ('new', new)):
    h = np.asarray(H[::4, ::4], np.float32)          # tile res (1761, 4080)
    rel = h - ndi.gaussian_filter(h, 10)              # 40 px
    for kind, fams in (('roads', ('roads', 'roads_climate')), ('rivers', ('river', 'river_crossing', 'river_start', 'river_mouth'))):
        q = (rec['a'] == 7) & np.isin(fam, fams)
        ty = np.clip(r[q] + K[q] // 2, 0, 1760); tx = np.clip(c[q] + K[q] // 2, 0, 4079)
        v = rel[ty, tx]
        for side, s in (('west', tx < 1880), ('east', tx >= 1904)):
            vv = v[s]
            out[f'{nm}_{kind}_{side}'] = dict(n=int(len(vv)), p90=round(float(np.percentile(vv, 90)), 0), share_gt1500=round(float((vv > 1500).mean()), 4))
for k, v in out.items():
    print(k, v)
if len(sys.argv) > 3:
    json.dump(out, open(sys.argv[3], 'w'), indent=1)

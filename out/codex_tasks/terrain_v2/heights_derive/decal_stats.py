#!/usr/bin/env python3
"""Mountain decal stats of a pack vs the vanilla west of the same pack: count, nearest-neighbour spacing (hex),
K mix, alpine share, decals per 100 body hexes, and span/K. usage: decal_stats.py X.pack [OUT.json]"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import sys, json, collections
import numpy as np
from scipy.spatial import cKDTree
sys.path.insert(0, _AUH_ROOT + '/out/codex_tasks/terrain_v2')
import heights_derive_step as HD
from pack import Pack
import tiles as T
p = Pack(sys.argv[1])
tl, _ = HD.read_tl(p.read(p.get(HD.CL.M_TILES)))
rec = tl.records
K = np.array([HD.FIT.get(n) or (T.tile_size(n) or 0) for n in tl.names])[rec['s']]
fam = np.array([n.split('\\')[3] if n.count('\\') > 3 else '' for n in tl.names])[rec['s']]
r = (rec['pos'] >> 16).astype(int); c = (rec['pos'] & 65535).astype(int)
m = (rec['a'] == 7) & np.char.endswith(fam.astype(str), '_mountains')
body = HD.body_tiles(sys.argv[1])
out = {}
for side, s in (('west', (c + K) < 1880), ('east', c >= 1880)):
    q = m & s
    P = np.c_[(c[q] + K[q] / 2) / 2, (r[q] + K[q] / 2) / 2]
    d, _ = cKDTree(P).query(P, 2)
    bt = body[:, :1880].sum() if side == 'west' else body[:, 1904:].sum()
    span = (rec['hmax'][q] - rec['hmin'][q]) * 65535 / K[q]
    out[side] = dict(n=int(q.sum()), nn_hex_p10_50_90=np.percentile(d[:, 1], [10, 50, 90]).round(1).tolist(),
                     K_p10_50_90=np.percentile(K[q], [10, 50, 90]).tolist(), alpine_share=round(float((fam[q] == 'alpine_mountains').mean()), 3),
                     per_100_body_hex=round(float(q.sum()) / (bt / 4) * 100, 2), span_per_K_p50_95=np.percentile(span, [50, 95]).round().tolist(),
                     families=dict(collections.Counter(fam[q].tolist())))
    print(side, out[side])
if len(sys.argv) > 2:
    json.dump(out, open(sys.argv[2], 'w'), indent=1)

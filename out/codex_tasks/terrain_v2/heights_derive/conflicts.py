#!/usr/bin/env python3
"""Summits of a candidate's heights that got no mountain decal because a road/river line or drawn water sits in the core.
usage: conflicts.py CAND.pack(.receipt.json) OUT.csv [MIN_H]   (H = gaussian tile-res summit height, u16)"""
import json, sys, csv
rec = json.load(open(sys.argv[1] if sys.argv[1].endswith('.json') else sys.argv[1] + '.receipt.json'))
mh = int(sys.argv[3]) if len(sys.argv) > 3 else 15000
rows = [(y, x, h, w) for y, x, h, w in rec['tiles']['mountains']['rejected'] if w in ('lines', 'water', 'water_model') and h >= mh]
rows.sort(key=lambda t: -t[2])
with open(sys.argv[2], 'w', newline='') as f:
    wr = csv.writer(f)
    wr.writerow(['hex_col', 'hex_row', 'tile_row', 'tile_col', 'summit_h_u16', 'reason'])
    for y, x, h, w in rows:
        wr.writerow([x // 2, (1760 - y) // 2, y, x, h, 'road_or_river_in_core' if w == 'lines' else 'drawn_water_in_core_or_bed_too_deep'])
print('CONFLICTS', len(rows), 'summits >=', mh)

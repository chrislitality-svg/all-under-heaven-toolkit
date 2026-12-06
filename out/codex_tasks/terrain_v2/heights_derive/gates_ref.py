#!/usr/bin/env python3
"""gates_beta.py gate with OFFICIAL pointed at the archived 77986d2c copy (v18b_final was promoted to the beta on 12-03 14:10,
so gates_beta's sha pin on v18b_final fails before any check). usage: gates_ref.py GATE X.pack WORK_DIR"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import sys
from pathlib import Path
R = Path(_AUH_ROOT + '')
sys.dont_write_bytecode = True
sys.path.insert(0, str(R / 'out/release/beta1205/map'))
import gates_beta as G
G.OFFICIAL = R / 'out/release/post_beta/map/ref/official_x_77986d2c.pack'
gate, x, work = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
work.mkdir(parents=True, exist_ok=True)
getattr(G, 'g_' + gate)(x, work)

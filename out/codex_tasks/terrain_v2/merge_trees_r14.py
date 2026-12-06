"""r14 tree merge (control 12-04 on the M3 r13 verdict): north_east (2) and taiga (3) take forest_step_r12's trees,
every other tree record (monsoon / japan / korea / steppe / desert / west / out of scope) is forest_step_r11's record
byte for byte, in its own order, so those regions are identical to look r13 (no drift at the region borders).

usage: merge_trees_r14.py A.pack A.npz B.pack B.npz OUT.pack [--npz OUT.npz]
  A = forest_step_r11 output (r13 forest), B = forest_step_r12 output (r14 north). Both from the same base, so every
  member except the tree list is identical; OUT = B with the merged tree list. --npz writes B's report npz with the
  merged forest mask (for gate_look_r12)."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from look_common import XMap, TREE, TREE_LIST, encode_trees, write_pack, log, HR, HC  # noqa: E402

NORTH = (2, 3)


def north_rows(xm, recs, region):
    hx, hy = xm.coords.tree_to_hex(xm.tree_header, recs["x"], recs["z"])
    reg = region[np.clip(np.asarray(hy).astype(int), 0, HR - 1), np.clip(np.asarray(hx).astype(int), 0, HC - 1)]
    return np.isin(reg, NORTH)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a_pack", type=Path)
    ap.add_argument("a_npz", type=Path)
    ap.add_argument("b_pack", type=Path)
    ap.add_argument("b_npz", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--npz", type=Path)
    o = ap.parse_args()
    za, zb = np.load(o.a_npz), np.load(o.b_npz)
    region = zb["region"]
    if not np.array_equal(region, za["region"]):
        raise SystemExit("region rasters differ between A and B")
    xa, xb = XMap(o.a_pack), XMap(o.b_pack)
    na, nb = [n for n, _ in xa.trees], [n for n, _ in xb.trees]
    if na != nb:
        raise SystemExit("tree model tables differ between A and B")
    models, n_a, n_b = [], 0, 0
    for (n, ra), (_, rb) in zip(xa.trees, xb.trees):
        ra, rb = np.asarray(ra, TREE), np.asarray(rb, TREE)
        ka = ra[~north_rows(xa, ra, region)] if len(ra) else ra
        kb = rb[north_rows(xb, rb, region)] if len(rb) else rb
        n_a += len(ka); n_b += len(kb)
        models.append((n, np.concatenate([ka, kb]) if len(kb) else ka))
    raw = encode_trees(xb.tree_header, models)
    sha = write_pack(o.b_pack, o.out, {TREE_LIST: raw})
    log(f"merged trees: {n_a} from A (outside north_east / taiga), {n_b} from B; wrote {o.out} sha256 {sha[:8]}")
    if o.npz:
        d = {k: zb[k] for k in zb.files}
        d["forest"] = np.where(np.isin(region, NORTH), zb["forest"], za["forest"])
        np.savez_compressed(o.npz, **d)
    print("MERGE_DONE", sha[:8])


if __name__ == "__main__":
    main()

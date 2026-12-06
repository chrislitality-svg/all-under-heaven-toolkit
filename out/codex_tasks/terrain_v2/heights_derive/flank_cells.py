#!/usr/bin/env python3
"""Range flank cells for v2-forest-surface (control 12-04: the dense conifer belt that hugs vanilla ranges, r10 flank canopy).

usage: flank_cells.py BASE.pack OUT_DIR

Bodies = the impassable mountain bodies heights_derive_step_r3 uses: BASE logic ppd 2 that is not flat-obstacle ground
(d6_misleading.NON_MOUNTAIN_GROUND), plus the heights logic cells (cells_merge / cells_spur / cells_spine r2, pass=0; they turn
impassable after logic_regen), components >= 4 hexes (exact hex adjacency). range_id = component id (1.., ordered by col, row of
the component's first cell, so ids are stable for the same inputs).
Flank = walkable hexes (ppd 0/3/4/7, not a logic cell) at hex distance 1-4 from a body (exact hex BFS, flat-top offset grid,
odd columns shifted, pytools/t1_mapdata.NBR_EVEN/ODD); range_id = the body the BFS reached first (lowest id on ties).
East only (hex col >= 952, the editable side).

Writes OUT_DIR/flank_cells.csv (col,row,dist_hex,range_id), OUT_DIR/ranges.csv (range_id,size_hex,col_min,col_max,row_min,
row_max) and OUT_DIR/SHA256SUMS. Deterministic."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import hashlib
import sys
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

sys.path.insert(0, _AUH_ROOT + "/out/codex_tasks/terrain_v2")
import heights_derive_step_r3 as HD  # noqa: E402

NBR_EVEN = ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0))
NBR_ODD = ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1))
EAST_COL = 952
MAX_D = 4


def main():
    base, out_dir = sys.argv[1], Path(sys.argv[2])
    out_dir.mkdir(parents=True, exist_ok=True)
    from mc_common import Context
    import d6_misleading as D6
    ctx = Context(Path(base), east=HD.CL.EAST_PACK)
    t = ctx.ppd.copy()
    ground = ctx.grid[:, :, 2].copy()
    walk = ctx.walkable.copy()
    ctx.close()
    H, W = t.shape
    extra = np.zeros((H, W), bool)
    for f_ in HD.BODY_CSVS:
        for ln in f_.read_text().splitlines()[1:]:
            p = ln.split(",")
            if len(p) >= 3 and p[2].strip() == "0":
                extra[int(p[1]), int(p[0])] = True
    imp = ((t == 2) & ~np.isin(ground, D6.NON_MOUNTAIN_GROUND)) | extra
    # exact hex components
    idx = -np.ones((H, W), np.int64)
    rr, cc = np.nonzero(imp)
    idx[rr, cc] = np.arange(len(rr))
    a, b = [], []
    for parity, table in ((0, NBR_EVEN), (1, NBR_ODD)):
        for dq, dr in table:
            sel = (cc % 2 == parity)
            q2, r2 = cc[sel] + dq, rr[sel] + dr
            ok = (q2 >= 0) & (q2 < W) & (r2 >= 0) & (r2 < H)
            j = idx[r2[ok], q2[ok]]
            i = idx[rr[sel][ok], cc[sel][ok]]
            m = j >= 0
            a.append(i[m])
            b.append(j[m])
    a, b = np.concatenate(a), np.concatenate(b)
    n = len(rr)
    _, lab = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n)), directed=False)
    size = np.bincount(lab)
    keep = size[lab] >= 4
    # stable ids: order components by (col, row) of their first cell in col-major order
    first = {}
    for k in np.lexsort((rr, cc)):
        if keep[k] and lab[k] not in first:
            first[lab[k]] = len(first) + 1
    rid = np.zeros((H, W), np.int32)
    rid[rr[keep], cc[keep]] = [first[x] for x in lab[keep]]
    body = rid > 0
    # BFS rings 1..MAX_D over walkable, non-logic-cell hexes
    ok_cell = walk & ~extra & ~body
    dist = np.zeros((H, W), np.int8)
    lab_f = rid.copy()
    front = body.copy()
    big = np.iinfo(np.int32).max
    for d in range(1, MAX_D + 1):
        cand = np.full((H, W), big, np.int32)
        fl = np.where(front, lab_f, big).astype(np.int32)
        for parity, table in ((0, NBR_EVEN), (1, NBR_ODD)):
            for dq, dr in table:
                # a cell of parity `parity` looks at its neighbour (dq, dr)
                cand = np.minimum(cand, np.where(np.arange(W)[None, :] % 2 == parity, hex_shift_int(fl, dq, dr, big), big))
        new = ok_cell & (dist == 0) & (cand < big)
        dist[new] = d
        lab_f[new] = cand[new]
        front = new
    rows, cols = np.nonzero((dist > 0) & (np.arange(W)[None, :] >= EAST_COL))
    o = np.lexsort((rows, cols))
    rows, cols = rows[o], cols[o]
    lines = ["col,row,dist_hex,range_id"] + [f"{c},{r},{int(dist[r, c])},{int(lab_f[r, c])}" for r, c in zip(rows, cols)]
    (out_dir / "flank_cells.csv").write_text("\n".join(lines) + "\n")
    rl = ["range_id,size_hex,col_min,col_max,row_min,row_max"]
    used = set(int(x) for x in lab_f[rows, cols])
    for k in sorted(used):
        yy, xx = np.nonzero(rid == k)
        rl.append(f"{k},{len(yy)},{xx.min()},{xx.max()},{yy.min()},{yy.max()}")
    (out_dir / "ranges.csv").write_text("\n".join(rl) + "\n")
    sums = []
    for f_ in ("flank_cells.csv", "ranges.csv"):
        sums.append(f"{hashlib.sha256((out_dir / f_).read_bytes()).hexdigest()}  {f_}")
    (out_dir / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    cnt = np.bincount(dist[rows, cols], minlength=MAX_D + 1)[1:]
    print("FLANK_DONE cells", len(rows), "by_dist", cnt.tolist(), "ranges", len(used), "bodies_east",
          int(len(set(rid[:, EAST_COL:][body[:, EAST_COL:]].tolist()))), "logic_cells", int(extra.sum()))


def hex_shift_int(a, dq, dr, fill):
    H, W = a.shape
    src = np.full_like(a, fill)
    r0, r1 = max(0, -dr), min(H, H - dr)
    c0, c1 = max(0, -dq), min(W, W - dq)
    src[r0:r1, c0:c1] = a[r0 + dr:r1 + dr, c0 + dq:c1 + dq]
    return src


if __name__ == "__main__":
    main()

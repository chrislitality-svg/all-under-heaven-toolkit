"""Gate for the join pieces: river_crossing, road endpieces, road junctions.

usage: special_gate.py TILE_LIST [--hex HEX] [--base BASE] [--json OUT]

For every crossing / endpiece / junction laid in the east (tile col >= --split, default 1880 = where road_art starts), the share of its ports that meet a
neighbour piece's port (same place within 0.35 cell, opposite tangent: crossings' river ports against river
pieces, their road ports and the road pieces' ports against road pieces and crossings), next to the same share
in the vanilla west. Port model: special_pieces.py / special_model.json (fitted on vanilla).
Also: logic hexes where the road mask and the river mask overlap vs hexes holding a crossing (vanilla: equal).
Fails (exit 1) when an east share is more than 5 points below vanilla, or the base's west special pieces changed.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import special_pieces as S  # noqa: E402
from river_lib import Logic, Base, read_tiles, tile_to_hex, DEFAULT_HEX, EAST_T, EAST_Q, file_sha  # noqa: E402

MARGIN = 0.05


def shares(W, model, east, split):
    rec = W.t.records
    side = (W.c >= split) if east else (W.c < split)
    lay7 = rec["a"] == 7
    out = {k: [0, 0] for k in ("crossing_river", "crossing_road", "endpiece", "junction")}
    bad = []
    pieces = Counter()
    for i in np.flatnonzero(side & lay7 & (W.fam == "river_crossing")):
        i = int(i)
        pieces["crossing"] += 1
        rp, dp = W.crossing_world(i, model["crossing_b4"])
        for k, P, idx in (("crossing_river", rp, W.rivers), ("crossing_road", dp, W.roads)):
            for p in P:
                ok = idx.meets(p, i)
                out[k][0] += 1
                out[k][1] += ok
                if not ok and len(bad) < 30:
                    bad.append((k, int(W.r[i]), int(W.c[i]), W.stem[rec["s"][i]], int(W.f[i]), [round(v, 2) for v in p[:2]]))
    for i in np.flatnonzero(side & lay7 & np.isin(W.fam, S.ROAD_FAMS)):
        i = int(i)
        st = W.stem[rec["s"][i]]
        k = "endpiece" if st.startswith("2x2_endpiece") else "junction" if st.startswith("2x2_junction") else None
        if k is None:
            continue
        pieces[k] += 1
        for p in W.road_world(i):
            ok = W.roads.meets(p, i)
            out[k][0] += 1
            out[k][1] += ok
            if not ok and len(bad) < 30:
                bad.append((k, int(W.r[i]), int(W.c[i]), st, int(W.f[i]), [round(v, 2) for v in p[:2]]))
    rep = {k: {"ports": n, "met": m, "share": (round(m / n, 4) if n else None)} for k, (n, m) in out.items()}
    rep["pieces"] = dict(pieces)
    rep["unmet_examples"] = bad
    return rep


def logic_overlap(L, W, east, split):
    rec = W.t.records
    both = (L.road > 0) & (L.river > 0)
    qs = np.arange(both.shape[1])[None, :]
    both &= (qs >= split // 2) if east else (qs < split // 2)
    hexes = {(int(q), int(r)) for r, q in zip(*np.nonzero(both))}
    side = (W.c >= split) if east else (W.c < split)
    xh = set()
    for i in np.flatnonzero(side & (rec["a"] == 7) & (W.fam == "river_crossing")):
        h = tile_to_hex(int(W.r[i]), int(W.c[i]))
        if h is not None:
            xh.add(tuple(h))
    return {"road_and_river_hexes": len(hexes), "crossing_hexes": len(xh), "both": len(hexes & xh),
            "overlap_without_crossing": len(hexes - xh), "crossing_off_overlap": len(xh - hexes)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tile_list", type=Path)
    ap.add_argument("--hex", type=Path, default=DEFAULT_HEX)
    ap.add_argument("--base", type=Path, help="base pack: the west special pieces must be unchanged")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--split", type=int, default=S.VANILLA_MAX_COL,
                    help="tile col: east = redrawn (road_art redraws roads from 1880), west = vanilla reference")
    a = ap.parse_args()
    model = S._model()
    t = read_tiles(a.tile_list.read_bytes())
    W = S.World(t, S._CAT, model)
    L = Logic(a.hex)
    rep = {"tile_list": str(a.tile_list), "tile_list_sha256": file_sha(a.tile_list), "hex": str(a.hex),
           "model": str(S.MODEL), "split_col": a.split,
           "east": shares(W, model, True, a.split), "vanilla_west": shares(W, model, False, a.split),
           "logic_east": logic_overlap(L, W, True, a.split), "logic_west": logic_overlap(L, W, False, a.split)}
    fails = []
    for k in ("crossing_river", "crossing_road", "endpiece", "junction"):
        e, v = rep["east"][k]["share"], rep["vanilla_west"][k]["share"]
        if e is not None and v is not None and e < v - MARGIN:
            fails.append("%s ports met %.3f < vanilla %.3f" % (k, e, v))
    if a.base:
        b = Base(a.base, heights=False)
        def west_special(names, rec):
            fam = np.array([S.tile_family(n) for n in names])[rec["s"]]
            c = rec["pos"] & 65535
            sel = (c < a.split) & (rec["a"] == 7) & np.isin(fam, ("river_crossing",) + S.ROAD_FAMS)
            return sorted((int(p), names[s].lower(), int(f)) for p, s, f in zip(rec["pos"][sel], rec["s"][sel], rec["f"][sel])
                          if "endpiece" in names[s] or "junction" in names[s] or "river_crossing" in names[s])
        same = west_special(b.names, b.rec) == west_special(list(t.names), t.records)
        rep["west_special_pieces_identical_to_base"] = same
        if not same:
            fails.append("west special pieces differ from the base")
    rep["hard_failures"] = fails
    rep["verdict"] = "PASS" if not fails else "FAIL"
    txt = json.dumps(rep, ensure_ascii=False, indent=1, default=str)
    if a.json:
        a.json.write_text(txt + "\n")
    print(txt)
    for side in ("east", "vanilla_west"):
        r = rep[side]
        print(side, r["pieces"], " ".join("%s %s/%s" % (k, r[k]["met"], r[k]["ports"]) for k in ("crossing_river", "crossing_road", "endpiece", "junction")))
    print("SPECIAL_GATE", rep["verdict"], "; ".join(fails))
    sys.exit(0 if not fails else 1)


if __name__ == "__main__":
    main()

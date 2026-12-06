#!/usr/bin/env python3
"""rivers_final_d9.csv for roads: the exact hex line each river was carved along (after reroutes, merges, tributary cuts),
so the logic river courses sit in the carved valleys.
usage: rivers_final.py BASE.pack CAND.npy|OUT.pack.receipt.json OUT.csv
columns: river_id, points ("col:row;..." source to mouth), end
  end = water                         last hex next to the frozen water band / lake basin (the coast step owns the mouth)
        junction:<parent>:col:row     last hex within 2 hexes of a longer carved line (parent hex = the nearest one)
        stop_at_town                  last hex at a town pad edge (line trimmed, the pad is never carved)
        open                          none of the above (the source data ends there)
Last line RIVERS_FINAL_DONE <n>."""
import csv, json, sys
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cliff_lib as CL
import heights_v9 as HV

DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)), ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))


def ring(h, rad):
    fr = {h}
    for _ in range(rad):
        fr |= {(c + dc, r + dr) for c, r in fr for dc, dr in DIRS[c & 1]}
    return fr


def main():
    b = HV.V2Base(sys.argv[1])
    X0 = CL.X_EAST_PX
    src = Path(sys.argv[2])
    js = json.loads((src if src.suffix == ".json" else Path(str(src) + ".json")).read_text())
    js = js.get("generate", js)        # a heights_v9 step receipt keeps the generate report under "generate"
    lines = [(n, [tuple(h) for h in hx]) for n, hx in js["lines"]]
    water = b.parts["water_band"] | b.parts["lake_basins"]
    towns = b.g_towns
    rows = []
    for n, hx in lines:
        last = hx[-1]
        end = "open"
        near = ring(last, 2)
        par = [(m, h) for m, hy in lines if m != n and len(hy) > len(hx) for h in hy if h in near]
        if par:
            m, h = min(par, key=lambda t: abs(t[1][0] - last[0]) + abs(t[1][1] - last[1]))
            end = "junction:%s:%d:%d" % (m.split(":", 1)[1], h[0], h[1])
        elif HV._hex_blocked(water, X0, *last, rad=12):
            end = "water"
        elif HV._hex_blocked(towns, X0, *last, rad=16):
            end = "stop_at_town"
        rows.append([n.split(":", 1)[1], ";".join("%d:%d" % h for h in hx), end])
    tmp = sys.argv[3] + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(["river_id", "points", "end"])
        w.writerows(rows)
    Path(tmp).rename(sys.argv[3])
    for r in rows:
        print(r[0], len(r[1].split(";")), r[2])
    print("RIVERS_FINAL_DONE", len(rows))


if __name__ == "__main__":
    main()

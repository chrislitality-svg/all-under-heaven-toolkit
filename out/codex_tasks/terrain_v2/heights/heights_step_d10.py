#!/usr/bin/env python3
"""v2 autochain @heights slot, d10 (= d9 + 青海湖 basin): heights_v10.apply_v2 (decals off: heights_derive places mountain decals).

d9 = valley skeleton first (rivers + roads), ranges between them; smooth-max foot; soft ridges; final light smoothing;
towns = slot discs + 1 cell frozen, every k46/k48 foundation disc frozen exactly; lake basins 青海湖/貝加爾 + 6 hexes
frozen; logic_v2 r2 merge/spur/spine cells raised as bodies; every roads river line carved strictly downhill with the
vanilla valley profile (joint passes), detoured round town pads (2 hexes, else 6 / 10 flagged for roads), the 黄河 gap
in the Great Wall guard (control 12-04, WALL_GAP_PX 16).

usage: heights_step_d10.py BASE.pack OUT.pack [--trace OPENED.txt]
  --trace: write every file path the run opens (audit hook), for the SHA256SUMS of the delivery.
Also writes OUT.pack.rivers_final_d10.csv (rivers_final.py: the carved line per river, for roads).
Last log line: HEIGHTS_STEP_DONE <sha8> ... (or HEIGHTS_STEP_FAIL, exit 2)."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def main():
    a = sys.argv[1:]
    trace = None
    if "--trace" in a:
        i = a.index("--trace")
        trace = a[i + 1]
        del a[i:i + 2]
    if len(a) != 2:
        raise SystemExit(__doc__)
    opened = set()
    if trace:
        def hook(ev, args):
            if ev == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
                opened.add("open " + os.path.abspath(os.fsdecode(args[0])))
            elif ev == "subprocess.Popen":
                opened.add("exec " + repr(args[1])[:300])
        sys.addaudithook(hook)
    import heights_v10 as HV
    try:
        rc = 0
        try:
            HV.apply_v2(a[0], a[1])
        except SystemExit as e:
            rc = e.code or 0
        if rc == 0:
            import rivers_final as RF
            sys.argv = ["rivers_final.py", a[0], a[1] + ".receipt.json", a[1] + ".rivers_final_d10.csv"]
            RF.main()
        print("HEIGHTS_STEP_DONE" if rc == 0 else "HEIGHTS_STEP_FAIL", Path(a[1]).name, flush=True)
    finally:
        if trace:
            Path(trace).write_text("\n".join(sorted(opened)) + "\n")
    sys.exit(rc)


if __name__ == "__main__":
    main()

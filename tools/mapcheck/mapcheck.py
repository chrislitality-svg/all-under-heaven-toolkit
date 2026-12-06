#!/usr/bin/env python3
"""mapcheck：离线地图缺陷检测，只读 x 包，报告东部（列 >= 940）缺陷，西部（原版）当标尺。

用法：
  python3 tools/mapcheck/mapcheck.py --x X_PACK [--lakes PACK] [--only D1,D3] --out OUT_DIR
  python3 tools/mapcheck/mapcheck.py X_PACK OUT_DIR
每个检测器一行 "Dn PASS|FAIL|SKIP value threshold (west=...)"，最后一行 MAPCHECK PASS|FAIL。
西部本身不过（西部数值超阈值）时该检测器记 FAIL：说明包的西部已不是原版，或检测器失准。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYENV = os.path.join(HERE, "../../out/build/east_geo/.pyenv/bin/python3")
try:
    import numpy  # noqa: F401
    import scipy  # noqa: F401
except ImportError:
    if os.path.exists(PYENV) and os.path.realpath(sys.executable) != os.path.realpath(PYENV):
        os.execv(PYENV, [PYENV, *sys.argv])
    raise

import argparse  # noqa: E402
import csv  # noqa: E402
import hashlib  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import resource  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

from mc_common import Context  # noqa: E402

DETECTORS = {
    "D1": "d1_snow",
    "D2": "d2_coast",
    "D3": "d3_slope",
    "D4": "d4_frag",
    "D5": "d5_objects",
    "D6": "d6_misleading",
    "D7": "d7_edges",
    "D8": "d8_lakes",
    "D9": "d9_zfight",
}
CAL = Path(HERE) / "calibration_vanilla.json"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 24), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pos", nargs="*", help="X_PACK OUT_DIR（位置参数写法）")
    ap.add_argument("--x", help="候选 x 包")
    ap.add_argument("--lakes", help="可选：lakes 包（只补 x 包里没有的条目）")
    ap.add_argument("--east", help="可选：兜底 east 包，默认 v18b_final/zz_xiyu_east_v8.pack")
    ap.add_argument("--only", help="逗号分隔，如 D1,D3")
    ap.add_argument("--out", help="输出目录")
    ap.add_argument("--no-sha", action="store_true", help="不算包的 sha256（省 ~5 s）")
    a = ap.parse_args()
    x = a.x or (a.pos[0] if a.pos else None)
    out = a.out or (a.pos[1] if len(a.pos) > 1 else None)
    if not x or not out:
        ap.error("需要 x 包和输出目录")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    cal = json.loads(CAL.read_text())
    want = [d.strip().upper() for d in a.only.split(",")] if a.only else list(DETECTORS)
    kw = {}
    if a.east:
        kw["east"] = a.east
    ctx = Context(x, a.lakes, **kw)
    report = dict(x_pack=str(Path(x).resolve()), lakes=a.lakes, packs=[str(p) for p in ctx.paths],
                  x_sha256=None if a.no_sha else sha256(x), detectors={})
    t_all = time.time()
    overall = True
    try:
        for name, module in DETECTORS.items():
            if name not in want:
                continue
            if name not in cal or not cal[name].get("ready"):
                print(f"{name} SKIP (not ready)", flush=True)
                report["detectors"][name] = dict(status="SKIP")
                continue
            t0 = time.time()
            mod = importlib.import_module(module)
            r = mod.run(ctx, cal)
            dt = time.time() - t0
            ok = r["passed"] and r["west_passed"]
            overall &= ok
            status = "PASS" if ok else "FAIL"
            rows = r.pop("rows", [])
            r.update(status=status, seconds=round(dt, 1), csv=f"{name}.csv")
            report["detectors"][name] = r
            with open(out / f"{name}.csv", "w", newline="") as f:
                keys = sorted({k for row in rows for k in row}, key=lambda k: (k not in ("kind", "hex_col", "hex_row"), k))
                w = csv.DictWriter(f, keys or ["kind", "hex_col", "hex_row"])
                w.writeheader()
                w.writerows(rows)
            west_note = "" if r["west_passed"] else " WEST_FAIL"
            print(f"{name} {status} {r['value']} {r['threshold']} (west={r['west_value']}{west_note}; "
                  f"{len(rows)} rows; {dt:.0f}s)" + (f" {r['summary']}" if r.get("summary") else ""), flush=True)
    finally:
        ctx.close()
    report["seconds"] = round(time.time() - t_all, 1)
    report["max_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 0)
    report["status"] = "PASS" if overall else "FAIL"
    (out / "mapcheck.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=float) + "\n")
    print(f"MAPCHECK {report['status']}", flush=True)
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())

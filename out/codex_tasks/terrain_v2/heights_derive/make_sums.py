#!/usr/bin/env python3
"""SHA256SUMS from a trace_run.py trace: every file the step read, repo-relative, minus the python env, the work dirs,
the REF/BASE packs (pinned by the pins file itself), the heights input and the step file. .pyc -> its .py.
usage: make_sums.py TRACE.json STEP_NAME OUT_SUMS"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import hashlib, json, sys
from pathlib import Path
ROOT = Path(_AUH_ROOT + "")
tr, step, out = json.load(open(sys.argv[1])), sys.argv[2], Path(sys.argv[3])
keep = set()
for p in tr["read"]:
    p = Path(p) if Path(p).is_absolute() else ROOT / p
    try:
        rel = p.relative_to(ROOT)
    except ValueError:
        continue
    s = str(rel)
    if s.endswith(".pyc"):
        # map to the source (the .pyc itself may be gone: another session cleared __pycache__)
        p = Path(str(p).replace("/__pycache__", "").rsplit(".cpython", 1)[0] + ".py")
        s = str(p.relative_to(ROOT))
    if ".pyenv" in s or "/work/" in s or s.endswith(".npy") or s.endswith(step) or not p.is_file():
        continue
    if s.endswith(".pack") and "heights_derive/ref/" not in s:
        continue
    keep.add(s)
lines = [f"{hashlib.sha256((ROOT / s).read_bytes()).hexdigest()}  {s}" for s in sorted(keep)]
tmp = out.with_suffix(".tmp")
tmp.write_text("\n".join(lines) + "\n")
tmp.rename(out)
print("SUMS", len(lines), out)

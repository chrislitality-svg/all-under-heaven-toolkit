#!/usr/bin/env python3
"""Run heights_derive_step.py under an audit hook and list every file under attila-map/ it opened for reading
(modules included): the input list behind SHA256SUMS. usage: trace_run.py OUT_LIST.json STEP_ARGS..."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import json
import os
import runpy
import sys

ROOT = _AUH_ROOT + "/"
STEP = ROOT + "out/codex_tasks/terrain_v2/" + os.environ.get("HD_STEP", "heights_derive_step.py")
seen = {}


def hook(ev, args):
    if ev == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
        p = os.path.realpath(os.fsdecode(args[0]))
        mode = args[1] if len(args) > 1 else "r"
        writing = (isinstance(mode, str) and any(m in mode for m in "wax+")) or (isinstance(args[2] if len(args) > 2 else 0, int) and (args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)))
        if p.startswith(ROOT) and os.path.isfile(p):
            seen.setdefault(p, set()).add("w" if writing else "r")


out = sys.argv[1]
sys.argv = [STEP] + sys.argv[2:]
sys.addaudithook(hook)
rc = 0
try:
    runpy.run_path(STEP, run_name="__main__")
except SystemExit as e:
    rc = e.code or 0
read_only = sorted(p[len(ROOT):] for p, m in seen.items() if m == {"r"})
json.dump({"rc": rc, "read": read_only, "written": sorted(p[len(ROOT):] for p, m in seen.items() if "w" in m)}, open(out, "w"), indent=1)
print("TRACE", len(read_only), "files read", file=sys.stderr)
sys.exit(rc)

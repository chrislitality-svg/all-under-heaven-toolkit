"""Put the toolkit folders on sys.path the same way the build scripts do (PYTHONPATH=tools:pytools)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("", "tools", "pytools", "tools/mapcheck", "s0/tools", "ref"):
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)
sys.dont_write_bytecode = True

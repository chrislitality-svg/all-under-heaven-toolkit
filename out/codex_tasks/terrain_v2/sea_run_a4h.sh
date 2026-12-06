#!/bin/bash
# terrain_v2 sea colour step A4h for assemble_post, right after the A2c sea step (replaces A3): bash sea_run_a4h.sh BASE.pack OUT.pack
#   East water takes the colour of our own (vanilla) west sea by distance from land, half way in log space from A3
#   (sea_step_a4.py --mix 0.5; look_r6 L11-L14 verdict 12-04). Distance is computed on BASE's own coastline. Changes only
#   terrain\campaigns\xiyu_attila_map\lf_sea_colour.dds; west mips byte-identical. Inputs: SHA256SUMS_sea_a4h (checked here,
#   from the repo root). Last line SEA_STEP_DONE <sha8>; non-zero exit on failure.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
R=$(cd "$here/../../.." && pwd)
BASE=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
OUT=$(mkdir -p "$(dirname "$2")" && cd "$(dirname "$2")" && pwd)/$(basename "$2")
[ -f "$BASE" ] || { echo "no base $BASE"; exit 2; }
(cd "$R" && shasum -a 256 -c --quiet out/codex_tasks/terrain_v2/SHA256SUMS_sea_a4h)
export PYTHONPATH=$R/tools:$R/pytools PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
"$R/tools/watchdog/heavy.sh" "$R/out/build/east_geo/.pyenv/bin/python3" -B "$here/sea_step_a4.py" "$BASE" "$OUT" --mix 0.5 --report "$OUT.sea.json"
[ -f "$OUT" ] || { echo "sea step wrote nothing"; exit 1; }
echo "SEA_STEP_DONE $(shasum -a 256 "$OUT" | cut -c1-8)"

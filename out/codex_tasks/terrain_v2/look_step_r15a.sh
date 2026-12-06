#!/bin/bash
# terrain_v2 look step r15a for assemble_post slot 6b (control 12-04 on the M3 r13 verdict): look r13 everywhere except
#   north_east / taiga forest (forest_step_r12: flank belts 0-6 hex from this pack's own impassable bodies, taiga bodies
#   0.50, plains near r12) and japan + korea ground (ground_step_r11: old-base mud_01/02/03 -> local grass on open ground, towns keep theirs). Trees outside
#   north_east / taiga are forest_step_r11's records byte for byte (merge_trees_r14.py). Not pinned until the look round passes.
# usage: bash look_step.sh BASE.pack OUT.pack
#   variant (pinned by this file's sha): forest density 1.0, ground greens A, east snow masks regenerated. No sea colour
#   (the assembly's sea step owns lf_sea_colour.dds).
#   Changes only trees.campaign_tree_list, terrain.tile_list and the 9 snow_mask_*.dds. Not a logic step.
#   Temporary files live in OUT.look_tmp/ and are removed. Last line: LOOK_STEP_DONE <sha8>; non-zero exit on failure.
#   Inputs are listed in SHA256SUMS_r15a next to this file (check from the repo root: shasum -a 256 -c <path>/SHA256SUMS).
set -euo pipefail
GREENS=A
DENSITY=1.0
here=$(cd "$(dirname "$0")" && pwd)
BASE=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
OUT=$(mkdir -p "$(dirname "$2")" && cd "$(dirname "$2")" && pwd)/$(basename "$2")
[ -f "$BASE" ] || { echo "no base $BASE"; exit 2; }
TMP="$OUT.look_tmp"
rm -rf "$TMP"
mkdir -p "$TMP"
trap 'rm -rf "$TMP"' EXIT
bash "$here/look_run_r15a.sh" forest "$BASE" "$TMP/fa.pack" "$DENSITY"
bash "$here/look_run_r15a.sh" forest12 "$BASE" "$TMP/fb.pack" "$DENSITY"
bash "$here/look_run_r15a.sh" merge "$TMP/fa.pack" "$TMP/fa.forest.npz" "$TMP/fb.pack" "$TMP/fb.forest.npz" "$TMP/fw.pack"
rm -f "$TMP/fa.pack" "$TMP/fb.pack"
bash "$here/look_run_r15a.sh" ground "$TMP/fw.pack" "$TMP/g.pack" --greens "$GREENS" --report "$TMP/ground.json"
rm -f "$TMP/fw.pack"
bash "$here/look_run_r15a.sh" snow "$TMP/g.pack" "$TMP/out.pack" --report "$TMP/snow.json"
mv "$TMP/out.pack" "$OUT"
sha=$(shasum -a 256 "$OUT" | cut -c1-8)
echo "LOOK_STEP_DONE $sha"

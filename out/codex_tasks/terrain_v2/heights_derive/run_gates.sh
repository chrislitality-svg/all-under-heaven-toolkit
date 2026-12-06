#!/bin/bash
# Gates for a heights_derive_step candidate. usage: run_gates.sh CAND_DIR HEIGHTS.npy
# Writes CAND_DIR/GATES.txt (one line per gate) and the raw logs next to it. Runs everything (no early stop),
# so the file always lists every gate; the last line is GATES_ALL PASS|FAIL.
R=.
PY=$R/out/build/east_geo_r6/.pyenv/bin/python
BASE=$R/out/codex_tasks/mt4a_slope_paint/out/cand/zz_xiyu_x_east_v8.pack
D=$(cd "$1" && pwd); H=$2; X=$D/zz_xiyu_x_east_v8.pack
G=$D/GATES.txt; : > $G
cd $R
HV="tools/watchdog/heavy.sh"
$HV $PY -B out/codex_tasks/terrain_v2/heights_derive_step.py --verify $BASE $H $X $D/verify.json > $D/verify.log 2>&1
grep -E "_(PASS|FAIL)|DERIVE_VERIFY" $D/verify.log >> $G
# 長城: r4 gate (cut over water, named expected list) instead of gates_beta g_gw (fixed 394); GW_WRITE=1 rewrites the list
$HV $PY -B out/codex_tasks/terrain_v2/heights_derive/gate_gw_r4.py $X out/codex_tasks/terrain_v2/heights_derive/gw_expected_r4.json ${GW_WRITE:+write} > $D/gates_gw_r4.log 2>&1
grep -E "^GW_R4" $D/gates_gw_r4.log >> $G
for g in west layer1 found; do
  $HV $PY -B out/codex_tasks/terrain_v2/heights_derive/gates_ref.py $g $X $D/gates_$g > $D/gates_$g.log 2>&1
  L=$(grep -E "_(PASS|FAIL)" $D/gates_$g.log | tail -1); echo "${L:-GATE_$g NO_RESULT (see gates_$g.log)}" >> $G
done
$HV $PY -B tools/mapcheck/mapcheck.py --x $X --out $D/mapcheck > $D/mapcheck.log 2>&1
grep -E "^D[0-9] |MAPCHECK" $D/mapcheck.log | sed 's/^/mapcheck /' >> $G
$PY -B tools/mapcheck/compare.py $D/mapcheck/mapcheck.json tools/mapcheck/runs/52199c7c/mapcheck.json > $D/compare.log 2>&1
grep -E "^D(3|5|7|9)\.|MAPCHECK_VS_BASE|WEST_BROKEN" $D/compare.log | sed 's/^/compare /' >> $G
if grep -qE "_FAIL|WEST_BROKEN|NO_RESULT|DERIVE_VERIFY FAIL" $G; then echo "GATES_ALL FAIL" >> $G; else echo "GATES_ALL PASS" >> $G; fi
cat $G

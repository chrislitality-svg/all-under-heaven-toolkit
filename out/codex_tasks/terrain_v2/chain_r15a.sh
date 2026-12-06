#!/bin/bash
# terrain_v2 round r15a: look_step_r15a -> forest npz -> look gates -> mapcheck -> compare -> canopy windows vs vanilla.
set -euo pipefail
R=.
T=$R/out/codex_tasks/terrain_v2
B=$R/out/release/post_beta/map/out_grp/zz_xiyu_x_east_v8.pack
P=zz_xiyu_x_east_v8.pack
RD=${1:-r15a}
O=$T/out/$RD
[ -e "$O" ] && { echo "exists $O"; exit 2; }
mkdir -p $O/cA $O/mc
bash $T/look_step_r15a.sh $B $O/cA/$P > $O/step.log 2>&1
tail -1 $O/step.log
bash $T/look_run_r15a.sh forest $B $O/fa.pack 1.0 > $O/fw.log 2>&1
bash $T/look_run_r15a.sh forest12 $B $O/fb.pack 1.0 >> $O/fw.log 2>&1
bash $T/look_run_r15a.sh merge $O/fa.pack $O/fa.forest.npz $O/fb.pack $O/fb.forest.npz $O/fw.pack --npz $O/fw.forest.npz >> $O/fw.log 2>&1
rm -f $O/fa.pack $O/fb.pack $O/fw.pack
bash $T/look_run_r15a.sh gate $B $O/cA/$P --ground --regions $O/fw.forest.npz --json $O/cA/gates.json | cut -c1-300 || true
cd $R
tools/watchdog/heavy.sh python3 tools/mapcheck/mapcheck.py --x $O/cA/$P --out $O/mc/cA > $O/mc/cA.log 2>&1 || true
python3 tools/mapcheck/compare.py $O/mc/cA/mapcheck.json $T/out/mc/base/mapcheck.json 2>&1 | grep -E "WORSE|BETTER|MAPCHECK|WEST" || true
for d in 8 9; do python3 tools/mapcheck/compare.py $O/mc/cA/mapcheck.json $T/out/r3/mc$d/base/mapcheck.json 2>&1 | grep -E "^D$d.*(WORSE|BETTER)|MAPCHECK" || true; done
grep -E "r8 canopy|desert_sand|pass" $O/step.log | cut -c1-400 || true
cd $T
PYTHONPATH=$R/tools:$R/pytools nice -n 15 $R/out/build/east_geo/.pyenv/bin/python3 -B work/canopy_check.py $O/cA/$P $O/fw.forest.npz 2>&1 | grep -v "^\[ "
PYTHONPATH=$R/tools:$R/pytools nice -n 15 $R/out/build/east_geo/.pyenv/bin/python3 -B work/desert_check.py $O/cA/$P 2>&1 | grep -v "^\[ "
shasum -a 256 $O/cA/$P
echo CHAIN_R15A_DONE

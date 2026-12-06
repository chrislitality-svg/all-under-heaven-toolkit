#!/bin/bash
# terrain_v2 look runner r15a: as r14, with ground_step_r11.py (japan + korea pale mud_01/02/03 -> local grass on open ground).
#   bash look_run.sh forest BASE.pack OUT.pack      -> forest_step.py, report OUT.forest.json
#   bash look_run.sh ground BASE.pack OUT.pack VARIANT
#   bash look_run.sh gate   BASE.pack CAND.pack
#   bash look_run.sh sea    BASE.pack OUT.pack [--report R.json]   (A3: A2c + vanilla depth falloff)
# Start gate (shared Mac rules 12-02): memorystatus_level >= 30, disk >= 42 GB, no USER_HOLD / HOLD_GAME; waits up to 60 min.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
R=$(cd "$here/../../.." && pwd)
PY=$R/out/build/east_geo/.pyenv/bin/python3
export PYTHONPATH=$R/tools:$R/pytools PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=2 OMP_NUM_THREADS=2
gate() {
  for i in $(seq 1 120); do
    hold=""
    for f in $R/out/build/east_geo/w23/USER_HOLD $R/out/build/east_geo/w23/HOLD_GAME; do [ -e "$f" ] && hold="$f"; done
    mem=$(sysctl -n kern.memorystatus_level); disk=$(df -g /Users | tail -1 | awk '{print $4}')
    if [ -z "$hold" ] && [ "$mem" -ge 30 ] && [ "$disk" -ge 42 ]; then return 0; fi
    [ $((i % 6)) -eq 1 ] && echo "$(date +%H:%M:%S) waiting: hold=${hold:-none} mem=$mem disk=${disk}G"
    sleep 30
  done
  echo "START_GATE_TIMEOUT"; return 1
}
step=$1; shift
gate || exit 75
case $step in
  forest) $R/tools/watchdog/heavy.sh $PY -B "$here/forest_step_r11.py" "$1" "$2" --report "${2%.pack}.forest.json" --density "${3:-1.0}" ;;
  forest12) $R/tools/watchdog/heavy.sh $PY -B "$here/forest_step_r12.py" "$1" "$2" --report "${2%.pack}.forest.json" --density "${3:-1.0}" ;;
  merge)  $R/tools/watchdog/heavy.sh $PY -B "$here/merge_trees_r14.py" "$@" ;;
  ground) $R/tools/watchdog/heavy.sh $PY -B "$here/ground_step_r11.py" "$@" ;;
  gate)   $R/tools/watchdog/heavy.sh $PY -B "$here/gate_look_r12.py" "$@" ;;
  sea)    $R/tools/watchdog/heavy.sh $PY -B "$here/sea_step.py" "$@" ;;
  seapack) $R/tools/watchdog/heavy.sh $PY -B "$here/apply_sea_dds.py" "$@" ;;
  snow)   $R/tools/watchdog/heavy.sh $PY -B "$here/snow_step_r2.py" "$@" ;;
  member) $R/tools/watchdog/heavy.sh $PY -B "$here/apply_member.py" "$@" ;;
  *) echo "unknown step $step"; exit 2 ;;
esac

#!/bin/bash
# Writes terrain_v2/SHA256SUMS: every file look_step.sh runs or reads (paths relative to the repo root).
# Check: cd <repo root> && shasum -a 256 -c out/codex_tasks/terrain_v2/SHA256SUMS
set -euo pipefail
R=.
T=out/codex_tasks/terrain_v2
cd $R
{
  echo $T/look_step.sh
  echo $T/look_run.sh
  echo tools/watchdog/heavy.sh
  grep -v stdin $T/work/look_step_modules.txt
  echo $T/vanilla_biomes.json
  echo $T/wm_land_q101.json
  echo $T/mogao_clear.json
  echo out/codex_tasks/mt4a_slope_paint/out/work/family_colors.json
  echo out/build/east_geo_r6/tiles/fitted_sizes.json
  echo out/build/east_geo_r6/w23/world/r8/data/road_flag_map.json
  echo out/codex_tasks/playercheck1128/control/candidate18/zz_xiyu_y_lakes09.pack
} | sort -u | xargs shasum -a 256 > $T/SHA256SUMS.tmp
mv $T/SHA256SUMS.tmp $T/SHA256SUMS
wc -l < $T/SHA256SUMS

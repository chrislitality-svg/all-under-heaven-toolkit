#!/bin/bash
# Writes terrain_v2/SHA256SUMS_r15a: every file look_step.sh runs or reads (paths relative to the repo root).
# Check: cd <repo root> && shasum -a 256 -c out/codex_tasks/terrain_v2/SHA256SUMS_r15a
set -euo pipefail
R=.
T=out/codex_tasks/terrain_v2
cd $R
{
  echo $T/look_step_r15a.sh
  echo $T/look_run_r15a.sh
  echo tools/watchdog/heavy.sh
  grep -v stdin $T/work/look_step_modules.txt | sed 's@terrain_v2/ground_step.py@terrain_v2/ground_step_r11.py@; s@terrain_v2/snow_step.py@terrain_v2/snow_step_r2.py@; s@terrain_v2/forest_step.py@terrain_v2/forest_step_r11.py@; s@terrain_v2/forest_recipe_v2.py@terrain_v2/forest_recipe_r7.py@'
  echo $T/vanilla_biomes.json
  echo $T/forest_step_r12.py
  echo $T/merge_trees_r14.py
  echo $T/wm_land_q101.json
  echo $T/mogao_clear.json
  echo $T/vanilla_canopy.json
  echo $T/gate_look_r12.py
  echo $T/canopy_edge.py
  echo $T/ground_step_r7.py
  echo $T/heights_derive/flank_r1/flank_cells.csv
  echo $T/canopy_measure.py
  echo out/codex_tasks/mt4a_slope_paint/out/work/family_colors.json
  echo out/build/east_geo_r6/tiles/fitted_sizes.json
  echo out/build/east_geo_r6/w23/world/r8/data/road_flag_map.json
  echo out/codex_tasks/playercheck1128/control/candidate18/zz_xiyu_y_lakes09.pack
} | sort -u | xargs shasum -a 256 > $T/SHA256SUMS_r15a.tmp
mv $T/SHA256SUMS_r15a.tmp $T/SHA256SUMS_r15a
wc -l < $T/SHA256SUMS_r15a

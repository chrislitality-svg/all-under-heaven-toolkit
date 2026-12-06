# tools/map11lib (11-25)

This is a frozen copy of the helper chain used by the map11 coast, island, plateau and b1 builders:
curve_tiles, shoreline, diagnose, terrain_34u, water_grid, coast_and_pilot, verify_pack, build_alpha_lakes, assemble_34u, render_34u, finish_pack, measure, preview, probe and shelf.

**Why it exists:** these modules lived in `out/codex_tasks/*/out`. Deleting `f17_water_steps` on 11-25 broke every importer.

**What changed in the copies:**
- Imports resolve to this folder.
- `HERE`/`OUT` still point at the original task folders, so outputs land where they always did.
- `water_grid` temp files use the system temp dir.

**Recovered files:** `recovered/` holds water_grid, coast_and_pilot and verify_pack. They were rebuilt from the Codex session log of 2026-11-19 16:53: a cat heredoc plus an apply_patch replay, with template-literal backslashes unescaped. No later edits were found in the Codex or Claude logs.

**How to use it:** a script inserts this folder at `sys.path[0]` and runs `import curve_tiles` before anything else. Do this before `shore_fit` in particular, because it prepends `f24_lake_curve` itself.

**How to rebuild:** `python3 tools/map11lib/_vendor.py` re-copies the chain from the task folders while they still exist.

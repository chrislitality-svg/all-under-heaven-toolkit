---
name: total-war-mod-engineering
description: >-
  End-to-end engineering methodology and offline verification workflow for building Total War mods
  (especially Total War: ATTILA / Rome II / Warscape titles): feasibility recon, historical source
  auditing, decoupled map/art/model/data/Lua lanes, deterministic pack-in/pack-out builds, and L0-L6
  fail-fast testing with twkit.
---

# Total War Mod Engineering Workflow

Treat a large Total War mod like software: measure retail vanilla as the spec, decouple logic from art, gate every stage offline before spending a game launch, and persist every root cause as an automated check.

## 6-Phase End-to-End Lifecycle

1. **Phase 1 — Feasibility & Engine Recon**
   - Probe hard engine caps first (e.g., 511 region key cap vs 255 8-bit diplomacy lookup, 64 KB `saved_values` limit, pack types loaded, `.cuf` font glyphs, coastal naval entry points).
   - Prove a **byte-identical round-trip** on every binary format (`twkit pack`, ESF, hex, PPD, HLP, `.loc`, RMV2, DDS) before generating content.
   - Measure vanilla numeric baselines (slopes, tree rings, icon contrast `p1`/`p99`, LOD0 triangle/texture floors, 10-turn economy) instead of inventing targets by taste.
2. **Phase 2 — Source Collection & Historical Audit**
   - Lock the campaign **start moment**; nothing anachronistic enters without a documented gameplay exception.
   - Require a primary `source` column on every row in design CSV/TSV tables; park uncertain items as `to_verify`.
   - Maintain explicit ban-lists for posthumous/temple names and late administrative titles, and gate with `twkit source-gate`.
3. **Phase 3 — World, Faction & Numerical Blueprint**
   - Produce specs carrying vanilla comparator numbers for factions, unit rosters/balance, scripted mechanics (behind env switches), 2D art/UI, 3D kits, and campaign map regions/graphs.
4. **Phase 4 — Four Decoupled Parallel Production Lanes**
   - **4A Campaign Map**: Edit logic first (`map.hex`, passability, rivers, fords, road graph), then regenerate `ppd`/`map_data`/`hlp`/`startpos` **once** at the end. Keep art steps (`float32`, vectorized `numpy`/`scipy`, distance-field feathered masks, ROI-only edits) decoupled so art fixes leave `ppd` byte-identical. Keep an untouched vanilla control region inside the map as a zero-score ruler.
   - **4B 2D Art & UI**: Match vanilla luminance percentiles, saturation, and transparent cutout edge contrast; verify at real `1x` display scale beside vanilla.
   - **4C 3D Models & Siege**: Use nearest vanilla cloth/armour donors with sculpted folds and full-size textures (`>= 1024`); align weapon slots `1–4` to DB weapon classes; audit separate officer/standard/campaign-general chains; never clone decal blocks for buildings; gate `KEYREG`.
   - **4D Data, Lua & Loc**: Additive tagged DB fragments (`twkit step-gate`), Lua modules wrapped via `twkit lua-bundle` (`loadstring` + `pcall`, env switch off = byte-identical), static checks via `twkit lua-lint`, save-state >64 KB via `svchunk`/`svprune`, and `.cuf` font glyph checks.
5. **Phase 5 — Single-Integrator Audit & Packaging**
   - One integrator replays steps sequentially on pinned `SHA256SUMS` inputs (`set -euo pipefail`, atomic writes via temp file + `os.replace`).
   - Run `twkit step-gate`, `twkit pack-check --require-type movie`, `twkit pins verify --strict-extra`, and `twkit ps-gate` (for Windows PowerShell 5.1 / Batch installers).
6. **Phase 6 — L0–L6 Fail-Fast Testing, Release & Post-Mortem**
   - **L0**: Build invariants, lint, `source-gate`, `ps-gate`.
   - **L1**: Second-level cross-layer prechecks (dry seabed / underwater grass / submerged props), `step-gate`, `pack-check`.
   - **L2**: Local 3D ROI terrain preview (<1 s) and `1x` UI/icon sheets.
   - **L3**: `mapcheck` D1–D9 (vanilla half = 0), connectivity, LuaJIT mock (`svchunk`), `pins --strict-extra`.
   - **L4**: Headless game automation (attack sweep, siege load, landing, soak) gated by quiet foreground CPU load (`fg_load.sh`).
   - **L5**: Fixed-camera screenshots (same turn, season, zoom) beside vanilla + morphological diff heatmaps; judge settlements only on post-hook packs.
   - **L6**: Human aesthetic and trade-off sign-off, followed by clean-machine install & rollback test.
   - Record every root cause the same day as `Symptom / Root cause / Fix / How to verify / Applies to` and promote the check into an offline gate.

## `twkit` Quick Reference

```bash
twkit pack info my_mod.pack
twkit source-gate design/ --required-cols id,name,source --id-col id --ban-list design/ban_posthumous.txt
twkit lua-lint campaign/scripts/
twkit lua-bundle mechanics.json -o campaign/mymod_mechanics.lua
twkit step-gate base.pack out.pack --tag zz_mymod_int_area --ref-pack data.pack --font font.cuf
twkit pack-check dist/ --require-type movie
twkit pins create dist/ -o dist/SHA256SUMS --base-dir dist && twkit pins verify dist/SHA256SUMS --strict-extra dist
twkit ps-gate dist/installers/ --fail-on warning
```

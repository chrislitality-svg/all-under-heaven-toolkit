# Changelog

All notable changes to `total-war-attila-map-mod-toolkit` are documented in this file.

## [0.2.0] - 2026-12-09

### Added
- **Six-phase mod lifecycle & `twkit` CLI**: installable `twkit` entry point (`twkit.cli`) covering:
  - `twkit pack`: PFH4 and PFH5 `.pack` read, build, info, and diff (`twkit/pack.py`).
  - `twkit source-gate`: design-table citation, unique-ID, pending-row, and banned-term audits for CSV/TSV, `.loc`, and `.txt`/`.md` (`twkit/design/source_gate.py`).
  - `twkit lua-lint` & `twkit lua-bundle`: offline Lua 5.1 static linter and isolated `loadstring` + `pcall` bundler (`twkit/lua/`).
  - `twkit step-gate`: additive DB and `.loc` build-step gate with `.cuf` font-glyph checks (`twkit/db/step_gate.py`).
  - `twkit pack-check`, `twkit pins`, `twkit ps-gate`: release shipset checks, deterministic `SHA256SUMS`, and Windows PowerShell 5.1 / Batch installer gate (`twkit/release/`).
- **11-chapter Mod Engineering Handbook** (`docs/handbook/00-feasibility.md` through `10-working-with-ai-agents.md`) covering ~200 pitfalls across the full 6-phase lifecycle.
- **Stage templates & portable AI agent skill**: `templates/01-feasibility-study.md` through `07-release-checklist.md`, `AGENTS.md`, and `skills/total-war-mod-engineering/SKILL.md`.
- **Documentation & cross-links**: 6-language READMEs (`en`, `zh-CN`, `zh-TW`, `ja`, `ko`, `ru`), aligned layer counts, accurate macOS/Windows scope notes, and links to [All Under Heaven releases](https://github.com/chrislitality-svg/all-under-heaven-release/releases) and the development log.

### Changed
- Updated `pyproject.toml` metadata, package-data, and project URLs for `twkit` `0.2.0`.
- Expanded CI (`lint`, cross-platform `test` matrix on Ubuntu/macOS/Windows, `lua` LuaJIT suite, and `secrets` gitleaks scan) and `CONTRIBUTING.md` verification commands.

## [0.1.0] - 2026-12-06

### Added
- ATTILA campaign-map binary compilers (`pytools/`, `s0/tools/maphex.py`, `ref/esf_v2.py`) with byte-exact retail round-trips.
- Deterministic Terrain Pipeline v2 (`out/codex_tasks/terrain_v2/`, `out/build/`) and coast/lake helpers (`tools/map11lib/`).
- `tools/mapcheck/` D1–D9 campaign-map defect detectors calibrated on the untouched vanilla west half.
- Initial `twkit/lua/savestate/` (`svchunk.lua`, `svprune.lua`) overcoming the 64 KB `saved_values` limit, plus synthetic pytest & LuaJIT test suites.

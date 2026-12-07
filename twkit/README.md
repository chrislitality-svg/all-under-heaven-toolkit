# `twkit` — Reusable Total War Mod Engineering Toolkit

Installable pure-Python + Lua 5.1 library covering the core gates across the Total War mod lifecycle:

| Module | CLI command | Lifecycle phase | Purpose |
|---|---|---|---|
| `twkit.pack` | `twkit pack` | Phase 1 / 5 | Read, write, and diff PFH4 & PFH5 `.pack` files |
| `twkit.design.source_gate` | `twkit source-gate` | Phase 2 / 3 | Audit design CSV/TSV citations, unique IDs, pending status, and anachronism/banned-term lists (CSV, `.loc`, `.txt`/`.md`) |
| `twkit.lua.lint` | `twkit lua-lint` | Phase 4 | Offline static checker for Total War Lua 5.1 pitfalls |
| `twkit.lua.bundle` | `twkit lua-bundle` | Phase 4 | Wrap campaign Lua modules in isolated `loadstring` + `pcall` blocks behind env switches |
| `twkit/lua/savestate/` | — | Phase 4 | `svchunk.lua` & `svprune.lua`: survive the 64 KB `saved_values` limit and prune dead-character keys |
| `twkit.db.step_gate` | `twkit step-gate` | Phase 4 / 5 | Additive DB/loc build-step gate (tag, foreign keys, `.cuf` font glyphs) |
| `twkit.release.pack_check` | `twkit pack-check` | Phase 5 | Multi-pack shipset gate (coherence, pack type, one-path-one-pack) |
| `twkit.release.pins` | `twkit pins` | Phase 5 / 6 | Deterministic `SHA256SUMS` creation & `--strict-extra` verification |
| `twkit.release.ps51_gate` | `twkit ps-gate` | Phase 5 / 6 | Windows PowerShell 5.1 & Batch release-installer compatibility gate |

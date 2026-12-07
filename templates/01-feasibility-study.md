# Phase 1: Feasibility Study & Engine Recon

- **Target game & build**: `<e.g. Total War: ATTILA 1.6.0 / Warhammer III ...>`
- **Campaign start moment**: `<e.g. 395 AD Spring>`
- **Owner / Date**: `<name> / <YYYY-MM-DD>`

## 1. Engine Hard-Limit Budget

Probe every limit directly on retail packs before locking scope:

| Domain | Hard limit / engine rule | Observed retail proof | Our mod budget | Status |
|---|---|---|---|---|
| Pack format & loading | PFH version & pack types loaded (e.g. PFH4 `movie`) | `twkit pack info <data.pack>` | | `[ ]` |
| Campaign map regions | Region key bit width & diplomacy lookup depth (e.g. 511 vs 255) | | | `[ ]` |
| Map dimensions & pathing | Vanilla path reuse behaviour; HLP table size | | | `[ ]` |
| Lua save-state | `saved_values` 16-bit string wrap (~64 KB) & `svchunk` check | `luajit tests/lua/test_savestate.lua` | | `[ ]` |
| Fonts & glyphs | Target language characters present in `.cuf` | `twkit step-gate --font ...` | | `[ ]` |
| Battles & sieges | Port naval entry points, siege tile sets, culture camps | | | `[ ]` |

## 2. Format Round-Trip Proof

Every binary format we plan to write must first parse a retail file and re-serialize **byte-identically**:

| Format | Reader / writer module | Retail sample path | Input SHA256 | Round-trip SHA256 match? |
|---|---|---|---|---|
| `.pack` | `twkit.pack` | | | `[ ]` |
| `.loc` | `twkit.db.step_gate.parse_loc` | | | `[ ]` |
| `map.hex` / `ESF` / `PPD` / `HLP` | | | | `[ ]` |
| `RMV2` / `DDS` | | | | `[ ]` |

## 3. Vanilla Quantitative Baselines

Replace adjectives with measured retail numbers:

| Asset / metric | Vanilla sample | Measured values (p50 / p90 / floor) | Target for our mod |
|---|---|---|---|
| Terrain slope & peak spacing | | | |
| Forest density by town ring (`0-3`, `3-6`, `6-10`, `10-14`) | | | |
| River straightness & ford spacing | | | |
| Unit top-LOD triangles & texture resolution | | | |
| 2D icon / card contrast & luminance (`p1`/`p99`) | | | |
| Turn 1–10 do-nothing economy baseline | | | |

## 4. Production Lanes & Go / No-Go Decision

- **Decoupled lanes**: Map (Logic → Art) · 2D Art/UI · 3D Models · Data/Balance/Lua/Loc
- **Integration owner**: `<single integrator>`
- **Decision**: `GO` / `RE-SCOPE` / `NO-GO`
- **Blocking risks / open probes**:
  1. `<risk + mitigation>`

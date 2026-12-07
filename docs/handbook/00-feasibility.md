# 00. Feasibility Research & Engine Recon

Every large mod begins before a single asset, database row, or height pixel is produced. Skipping feasibility turns hidden engine caps, unverified file formats, and unmeasured vanilla bars into months of rework. Phase 1 answers three concrete questions before you commit to a scope: **what the engine physically allows, whether your tools can round-trip the formats, and what the vanilla baseline actually measures.**

## Rules of thumb

- Probe every hard limit in the target build before writing a design doc. Never accept "someone on a forum said the cap is 255" without checking the binary layout.
- Prove a byte-identical round-trip on every file format before generating new content.
- Measure vanilla baselines (triangle floors, texture sizes, colour contrast, road/tree/settlement densities, economy turn-10 curves) so every team or AI worker has numbers instead of adjectives.
- Separate logic milestones (things that require rebuilding `startpos` and re-testing pathfinding) from art milestones (things that leave logic byte-identical).

---

## 1. Hard-limit recon before you design

**Symptom.** Weeks into production, diplomacy maps went blank past 255 regions, widened terrain sheared horizontally, 64 KB of scripted campaign state silently vanished after turn 70, and coastal port battles crashed at launch.

**Root cause.** Game engines encode fixed-width bitfields, 8-bit lookup textures, 16-bit string lengths, and path-indexed resource tables that fail silently or only much later in a campaign.

**Fix.** Run a structured recon pass on the retail packs first and write the answers into a [feasibility study](../../templates/01-feasibility-study.md):
- **Map & regions**: Check cell bit widths (`map_data`), lookup image bit depth (8-bit diplomacy/radar cap at 255 vs 9-bit engine cap at 511), HLP matrix dimensions (256×256), and whether renaming the campaign folder is required to override retail dimensions.
- **Scripting**: Check Lua dialect (Lua 5.1 / LuaJIT), `saved_values` string length cap (~64 KB), `string.find` 4-argument behaviour on long strings, and which documented APIs are no-ops or absent in the target executable.
- **Packs & loading**: Verify which PFH version (`PFH4` / `PFH5`) and pack type (`movie` vs `mod`) your target channel actually loads, and verify font `.cuf` glyph coverage for every target language.
- **Battle & campaign bridges**: Check how custom campaign regions map to battlefields, naval entry points on coastal settlements, and siege tile sets.

**How to verify.** Record every probed limit with a small minimal test pack or inspection script (`twkit pack info`, `twkit lua-lint`, synthetic probe packs) before locking the world map or mechanic list.

**Applies to.** Every Total War overhaul or map-expansion mod.

---

## 2. Round-trip before you generate

**Symptom.** Custom map binaries parsed cleanly in Python, yet crashed the engine on load or silently reverted scalar edits.

**Root cause.** Writers omitted padding, misaligned section headers, edited node `.value` attributes in place instead of replacing nodes, or assumed compression/timestamp flags without testing retail files.

**Fix.** Never build a generator on an unverified writer:
1. Extract a retail file from your own game install.
2. Parse it with your reader and immediately re-serialize it with your writer.
3. Require **byte-for-byte equality** (`sha256` match) against the retail input.
4. Only then introduce a single controlled change and verify in game.

**How to verify.** Automated round-trip tests against retail files locally (and synthetic fixtures in CI).

**Applies to.** All binary formats (`PFH4`/`PFH5`, `ESF`, `map.hex`, `pathfinding.ppd`, `hlp_data.esf`, `.loc`, `RMV2`, `DDS`).

---

## 3. Measure vanilla baselines as numbers, not taste

**Symptom.** Early drafts used adjectives ("high mountains", "dense forest", "rich unit detail", "dark buildings") and failed player-eye review against retail regions and units.

**Root cause.** Human intuition and AI defaults drift away from the engine's rendering shaders, camera zoom, and lighting curves.

**Fix.** Measure the comparable vanilla assets in Phase 1 and pin the numbers into your design specs:
- **Map**: slopes by percentile (`p50`/`p90`/`p99`), tree cover by distance ring from settlements (`0–3`, `3–6`, `6–10`, `10–14` hexes), river straightness and ford spacing, snowline latitude curve, and sea colour by distance from shore.
- **2D / UI**: icon luminance percentiles (`p1`/`p99`), contrast, saturation, and edge-zone outline contrast against the UI backdrop (`57%` in vanilla vs `13–16%` on flat opaque AI cards).
- **3D**: top-LOD triangle counts, texture resolutions (`1024+`), normal-map presence, and weapon-slot conventions per unit class.
- **Economy & balance**: 10-turn "do-nothing" treasury, tax, upkeep, and AI expansion rates.

**How to verify.** Every spec table carries a "Vanilla benchmark" column alongside target values.

**Applies to.** All Total War mods that mix new content with vanilla assets or standards.

---

## 4. Go / No-Go scope & lane budgeting

**Symptom.** Dozens of events, illustrations, and models were built before core mechanics, start-year scope, or team bottlenecks were agreed, leading to shelved assets and integration pile-ups.

**Root cause.** Production started before feasibility, source anchoring, and integration capacity were bounded.

**Fix.** Complete a short Phase 1 sign-off before opening parallel production lanes:
- Lock the target campaign start moment, faction count, region budget, and supported languages.
- Decide which assets are built from vanilla donor kits vs custom sculpted/painted.
- Partition work into decoupled lanes (Map, 2D Art/UI, 3D Models, Data/Balance/Scripting) with explicit file ownership and a single integration bottleneck.

**How to verify.** A signed-off [feasibility study](../../templates/01-feasibility-study.md) with all engine limits, format round-trips, and vanilla benchmarks filled in.

**Applies to.** Any multi-week or multi-contributor mod.

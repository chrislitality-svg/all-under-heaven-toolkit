# 01. The life of a Total War mod, as an engineering process

Most Total War mods are built by hand: open a pack in an editor, change rows, save, launch, look. That works for a unit tweak. It stops working when a mod has a new map, scripted mechanics, hundreds of units, text in several languages and a team (human or AI) touching it in parallel. Then the same three things go wrong every time:

1. **Nobody can say what is in the build.** A pack was edited in place; the edit that fixed one thing broke another; nobody knows which.
2. **The game is the only test.** Every check costs a launch, a load and a human watching. Problems are found by players.
3. **Fixes do not stick.** The same pitfall is rediscovered every few weeks, by a different person.

This handbook is the process that replaced hand editing in the All Under Heaven mod (a 395 AD Eurasia campaign for Total War: ATTILA, roughly 500 regions, a map widened to East Asia, more than a dozen scripted mechanics). Everything here was learned the expensive way. Each chapter states which parts are verified only on ATTILA and which hold for any Total War title.

## The end-to-end 6-phase lifecycle

A complete mod moves from feasibility and historical grounding through decoupled production lanes, single-owner integration, and layered fail-fast testing:

```mermaid
flowchart LR
    P1[1. Feasibility &amp;<br/>Engine Recon<br/><i>ch.00</i>] --> P2[2. Sources &amp;<br/>Historical Audit<br/><i>ch.05 · source-gate</i>]
    P2 --> P3[3. World, Faction &amp;<br/>Numerical Blueprint<br/><i>ch.04 · ch.05</i>]
    P3 --> P4A[4A. Campaign Map<br/>Logic→Relief→Water→Roads→Art<br/><i>ch.02</i>]
    P3 --> P4B[4B. 2D Art &amp; UI<br/>Portraits·Cards·Banners·Icons<br/><i>ch.09</i>]
    P3 --> P4C[4C. 3D Models<br/>Units·Officers·Siege Sets<br/><i>ch.09</i>]
    P3 --> P4D[4D. Data, Scripts &amp; Loc<br/>DB·Balance·Lua·Fonts<br/><i>ch.03 · ch.04</i>]
    P4A & P4B & P4C & P4D --> P5[5. Integration, Audit &amp;<br/>Packaging<br/><i>ch.06 · step/pack/ps-gate</i>]
    P5 --> P6[6. L0–L6 Testing,<br/>Release &amp; Post-Mortem<br/><i>ch.07 · ch.08 · ch.10</i>]
    P6 -. lessons become offline gates .-> P1
```

| Phase | What you produce | Exit gate before the next phase | Handbook & tools |
|---|---|---|---|
| **1. Feasibility & Engine Recon** | Hard-limit budget, format round-trip proof, vanilla baselines, scope sign-off | Retail formats round-trip byte-identically; key limits (`regions`, `saved_values`, pack type, fonts) verified | [ch.00](00-feasibility.md), [`01-feasibility-study.md`](../../templates/01-feasibility-study.md), `twkit pack` |
| **2. Sources & Historical Audit** | Anchored start-year tables, primary citations per row, posthumous/anachronism ban-lists, conflict log | Every active row cites a source; zero banned terms or late titles; unsure rows marked `to_verify` | [ch.05](05-history-and-design.md), [`02-historical-audit.md`](../../templates/02-historical-audit.md), `twkit source-gate` |
| **3. World & Balance Blueprint** | Faction roster, region ownership, unit/economy baselines, mechanic specs, road/river/divider graph | Specs carry vanilla benchmarks; someone other than the author can predict the in-game result | [ch.04](04-data-and-localisation.md), [ch.05](05-history-and-design.md), [`03-design-spec.md`](../../templates/03-design-spec.md) |
| **4A. Campaign Map** | Logic (`map.hex`, `ppd`, `map_data`, `hlp`), heights, water/rivers, roads/forests, ground/snow/sea | West/vanilla control scores 0; `mapcheck` `NOT_WORSE`; single `logic_regen` pass; `startpos` rebuilt once | [ch.02](02-campaign-map.md), `tools/mapcheck/`, `pytools/` |
| **4B. 2D Art & UI** | Portraits, unit cards, faction banners/flags, building & event icons, UI panels | Luminance/contrast stats match vanilla; 1× scale check + side-by-side vanilla frame | [ch.09](09-units-ui-art.md) |
| **4C. 3D Models & Siege** | Unit kits, weapon slots, officers/generals, buildings & city sets | Card feature checklist ticked; DB weapon slots match; `KEYREG` pass; same-camera sheet beside vanilla | [ch.09](09-units-ui-art.md), `tools/keyreg_gate.py` |
| **4D. Data, Balance, Lua & Loc** | Tagged DB fragments, balance tables, isolated Lua modules behind env switches, multi-language `.loc` + fonts | `twkit lua-lint` clean; `twkit lua-bundle` + LuaJIT mock pass; `svchunk` >64 KB test; `.cuf` glyph check | [ch.03](03-campaign-scripting.md), [ch.04](04-data-and-localisation.md), `twkit lua-*` |
| **5. Integration, Audit & Packaging** | Single integrator builds shipset from pinned `SHA256SUMS` + Windows/macOS install kits | `twkit step-gate`, `twkit pack-check`, `twkit pins --strict-extra`, `twkit ps-gate`, full-chain dry-run | [ch.06](06-build-chain.md), [ch.08](08-release.md), `twkit step-gate`/`pack-check`/`pins`/`ps-gate` |
| **6. L0–L6 Testing & Release** | L0–L3 offline gates, L4 automated game soak/siege, L5 vanilla-paired shots, L6 human review, clean-machine install | Evidence belongs to this build; intermittent faults counted; clean machine installs, plays & uninstalls cleanly | [ch.07](07-testing.md), [ch.08](08-release.md), [ch.10](10-working-with-ai-agents.md), [`07-release-checklist.md`](../../templates/07-release-checklist.md) |

## Seven principles

These recur in every chapter. If you only read this page, read these.

### 1. The build is a program, not a folder

Every pack you ship is produced by a script from inputs you can name. Inputs are pinned by hash (`SHA256SUMS`), steps are deterministic, and running the chain twice gives byte-identical output. When something breaks you diff two builds instead of guessing. See chapter 06.

### 2. Measure vanilla before you invent a rule

The game's own content is the specification nobody wrote down. Before drawing a mountain range, setting a road density or picking a unit's stats, measure what vanilla does and derive the threshold from it. On a partly replaced map, the untouched half is the ruler. See chapters 00, 02 and 04.

### 3. Logic first, art second

On the campaign map the logic layers (regions, settlements, heights, passability, pathfinding) decide how the game plays and whether it crashes. Art sits on top. Changing logic after the art is placed means redoing the art; changing art never needs a logic rebuild. Order your work that way.

### 4. Isolate everything that can fail

One Lua error at load time can stop every scripted mechanic. One pack that shares a path with another can flip which file the game reads. So: each mechanic loads in its own protected call, each feature sits behind a switch that is byte-identical when off, each pack owns its paths. A failure then costs one feature, not the campaign. See chapters 03 and 06.

### 5. Offline gates before game slots

A game run costs minutes and a human. A Python or Lua check costs milliseconds. Every pitfall you find in the game becomes an offline check so it is never found in the game again: source-citation gates on design tables, schema gates on DB fragments, lint on Lua, geometry checks on map layers, a mock campaign manager for scripts, and compatibility gates on release scripts. See chapter 07.

### 6. One change per test, and evidence from this run

When a crash appears, change one thing per run. When you read a log or a crash report, first check it was written by this run and this build. A root cause that rests on one file difference is a guess until a second run confirms it.

### 7. Write the lesson down the day you learn it

Every root cause, trick and decision goes into a playbook entry the same day: symptom, cause, fix, how to verify, scope (this title or every title), source file. This handbook is that playbook, cleaned up.

## How the tooling maps onto the lifecycle

| Phase | Tools & templates in this repo |
|---|---|
| 1. Feasibility | `twkit pack` (PFH4/PFH5 inspect & diff), `ref/esf_v2.py`, [`templates/01-feasibility-study.md`](../../templates/01-feasibility-study.md) |
| 2. Sources & History | `twkit source-gate`, [`templates/02-historical-audit.md`](../../templates/02-historical-audit.md) |
| 3. Blueprint | [`templates/03-design-spec.md`](../../templates/03-design-spec.md), [`templates/04-work-order-brief.md`](../../templates/04-work-order-brief.md) |
| 4. Map, Art, Data & Lua | `twkit lua-lint`, `twkit lua-bundle`, `twkit/lua/savestate/`, `tools/plan_map.py`, `tools/mapcheck/`, `pytools/`, `out/codex_tasks/terrain_v2/` |
| 5. Integration & Packaging | `twkit step-gate`, `twkit pack-check`, `twkit pins`, `twkit ps-gate`, `tools/rpfm_mcp.py`, `tools/pack_type_gate.py` |
| 6. Test, Release & Review | `tests/` (pytest + LuaJIT), `tools/watchdog/`, [`templates/05-delivery-report.md`](../../templates/05-delivery-report.md), [`templates/07-release-checklist.md`](../../templates/07-release-checklist.md) |

## Reading order

- Starting a brand-new Total War mod: **00 → 01 → 05 → 04 → 03 → 06 → 07 → 08**.
- Adding scripted mechanics to an existing mod: **03 → 07**.
- Building or extending a campaign map: **00 → 02 → 06 → 07**.
- Adding units, portraits, UI, or siege sets: **00 → 09 → 07**.
- Running a mod project with AI coding agents: **10** first, plus [`AGENTS.md`](../../AGENTS.md) and [`skills/total-war-mod-engineering/SKILL.md`](../../skills/total-war-mod-engineering/SKILL.md).

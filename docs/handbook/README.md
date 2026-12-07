# The Total War Mod Engineering Handbook

How to build a large Total War mod the way you would build software: from feasibility recon and historical verification, through decoupled map/art/model/data production lanes, to reproducible builds, offline gates, and layered testing. Distilled from the All Under Heaven mod for Total War: ATTILA. Each entry says whether it was verified only on ATTILA or holds for the series.

| # | Chapter | Phase | You will learn |
|---|---|---|---|
| 00 | [Feasibility & engine recon](00-feasibility.md) | Phase 1 | Probing hard limits, byte-exact format round-trips, measuring vanilla baselines, scoping lanes |
| 01 | [The life of a mod as an engineering process](01-lifecycle.md) | All | The 6-phase end-to-end lifecycle, exit gates at each stage, seven principles |
| 02 | [Campaign map](02-campaign-map.md) | Phase 4A | Region limits, logic before art, measuring the vanilla half, rivers, roads, sea/height consistency |
| 03 | [Campaign scripting (Lua)](03-campaign-scripting.md) | Phase 4D | Silent no-op calls, heavy calls, the 64 KB save wrap, null interfaces, listener hygiene, effect bundles |
| 04 | [Data, packs and localisation](04-data-and-localisation.md) | Phase 3 / 4D | Pack types and load order, which duplicate wins, foreign-key crashes, loc and fonts |
| 05 | [History and design](05-history-and-design.md) | Phase 2 / 3 | Start-year anchors, row-level sources, posthumous-name scans, AI historical review, gameplay exceptions |
| 06 | [The build chain](06-build-chain.md) | Phase 5 | Switches, pack-in/pack-out steps, deterministic pins, shell & APFS cleanup traps |
| 07 | [Testing](07-testing.md) | Phase 6 | The L0–L6 fail-fast verification ladder, mocks, bisecting, counting intermittent crashes |
| 08 | [Release](08-release.md) | Phase 5 / 6 | Clean-machine installs, PowerShell 5.1 gates, archive hygiene, release notes |
| 09 | [Units, UI and art](09-units-ui-art.md) | Phase 4B / 4C | Unit cloning, weapon slots, portraits vs models, icon contrast, judging art beside vanilla |
| 10 | [Working with AI agents](10-working-with-ai-agents.md) | Cross-cutting | Briefs, evidence-based review, parallel queues, liveness checks, what to never delegate |

## Format of an entry

Every pitfall in this handbook is written the same way, so it can be searched and checked:

- **Symptom**: what you see in the game or the log.
- **Root cause**: the root cause, with the evidence that confirmed it.
- **Fix**: what to do, and what not to do.
- **How to verify**: the check that shows the fix worked, ideally one that runs offline.
- **Applies to**: ATTILA only, the Total War series, or any game mod.

Keep that format when you add your own (see [`templates/06-lesson-entry.md`](../../templates/06-lesson-entry.md)). A lesson without a "verify" line is a rumour.

## Code, templates, and skills that go with it

The handbook explains; [`twkit/`](../../twkit/README.md) gives you the pieces to reuse:

- [`twkit/pack.py`](../../twkit/pack.py) (`twkit pack`): read, build, and diff PFH4 & PFH5 packs (Phase 1 / 5).
- [`twkit/design/source_gate.py`](../../twkit/design/source_gate.py) (`twkit source-gate`): audit design table citations, unique IDs, pending rows, and banned-term lists (Phase 2 / 3).
- [`twkit/lua/savestate/`](../../twkit/lua/savestate/): keep campaign state past the 64 KB save limit, and prune per-character keys (Phase 4D, chapter 03).
- [`twkit/lua/bundle.py`](../../twkit/lua/bundle.py) (`twkit lua-bundle`): bundle Lua mechanics so one broken module cannot stop the others (Phase 4D, chapters 03, 06).
- [`twkit/lua/lint.py`](../../twkit/lua/lint.py) (`twkit lua-lint`): offline checks for the Lua pitfalls in chapter 03 (Phase 4D).
- [`twkit/db/step_gate.py`](../../twkit/db/step_gate.py) (`twkit step-gate`): gates for additive database & `.loc` integration steps (Phase 4D / 5, chapters 04, 06).
- [`twkit/release/`](../../twkit/release/README.md) (`twkit pack-check`, `twkit pins`, `twkit ps-gate`): shipset collision/type checks, `SHA256SUMS` manifests, and PowerShell 5.1 / Batch installer gates (Phase 5 / 6, chapters 06, 08).
- [`templates/`](../../templates/README.md) and [`skills/total-war-mod-engineering/SKILL.md`](../../skills/total-war-mod-engineering/SKILL.md): stage-by-stage templates and drop-in AI agent skill.

The campaign-map pipeline (chapter 02) lives in [`tools/`](../../tools/) and is described in [ARCHITECTURE.md](../ARCHITECTURE.md).

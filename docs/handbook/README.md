# The Total War Mod Engineering Handbook

How to build a large Total War mod the way you would build software: reproducible builds, offline gates,
isolated failures, measured against vanilla, and a written record of every pitfall. Distilled from the All
Under Heaven mod for Total War: ATTILA. Each entry says whether it was verified only on ATTILA or holds for
the series.

| # | Chapter | You will learn |
|---|---|---|
| 01 | [The life of a mod as an engineering process](01-lifecycle.md) | The lifecycle, the gate at each stage, seven principles |
| 02 | [Campaign map](02-campaign-map.md) | Region limits, logic before art, measuring the vanilla half, keeping map files consistent |
| 03 | [Campaign scripting (Lua)](03-campaign-scripting.md) | Silent no-op calls, heavy calls, the 64 KB save wrap, null interfaces, listener hygiene, effect bundles |
| 04 | [Data, packs and localisation](04-data-and-localisation.md) | Pack types and load order, which duplicate wins, foreign-key crashes, loc and fonts |
| 05 | [History and design](05-history-and-design.md) | Turning a period into factions, events and mechanics without anachronisms |
| 06 | [The build chain](06-build-chain.md) | Switches that are byte-identical when off, pack-in/pack-out steps, gates that fail when they check nothing |
| 07 | [Testing](07-testing.md) | Offline vs in-game green, mocks, bisecting, counting intermittent crashes |
| 08 | [Release](08-release.md) | Clean-machine installs, archive hygiene, release notes |
| 09 | [Units, UI and art](09-units-ui-art.md) | Unit cloning, portraits vs models, judging art beside vanilla |
| 10 | [Working with AI agents](10-working-with-ai-agents.md) | Briefs, review, parallel sessions on one machine, what to never delegate |

## Format of an entry

Every pitfall in this handbook is written the same way, so it can be searched and checked:

- **Symptom**: what you see in the game or the log.
- **Cause**: the root cause, with the evidence that confirmed it.
- **Fix**: what to do, and what not to do.
- **Verify**: the check that shows the fix worked, ideally one that runs offline.
- **Scope**: ATTILA only, the Total War series, or any game mod.

Keep that format when you add your own. A lesson without a "verify" line is a rumour.

## Code that goes with it

The handbook explains; [`twkit/`](../../twkit/) gives you the pieces to reuse:

- [`twkit/lua/savestate/`](../../twkit/lua/savestate/): keep campaign state past the 64 KB save limit, and
  prune per-character keys (chapter 03).
- [`twkit/lua/bundle.py`](../../twkit/lua/bundle.py): bundle Lua mechanics so one broken module cannot stop
  the others (chapters 03, 06).
- [`twkit/lua/lint.py`](../../twkit/lua/lint.py): offline checks for the Lua pitfalls in chapter 03.
- [`twkit/db/`](../../twkit/db/): gates for database integration steps (chapters 04, 06).

The campaign-map pipeline (chapter 02) lives in [`tools/`](../../tools/) and is described in
[ARCHITECTURE.md](../ARCHITECTURE.md).

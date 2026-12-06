# 01. The life of a Total War mod, as an engineering process

Most Total War mods are built by hand: open a pack in an editor, change rows, save, launch, look. That works
for a unit tweak. It stops working when a mod has a new map, scripted mechanics, hundreds of units, text in
several languages and a team (human or AI) touching it in parallel. Then the same three things go wrong
every time:

1. **Nobody can say what is in the build.** A pack was edited in place; the edit that fixed one thing broke
   another; nobody knows which.
2. **The game is the only test.** Every check costs a launch, a load and a human watching. Problems are found
   by players.
3. **Fixes do not stick.** The same pitfall is rediscovered every few weeks, by a different person.

This handbook is the process that replaced hand editing in the All Under Heaven mod (a 395 AD Eurasia
campaign for Total War: ATTILA, roughly 500 regions, a map widened to East Asia, more than a dozen scripted
mechanics). Everything here was learned the expensive way. Each chapter states which parts are verified only
on ATTILA and which hold for any Total War title.

## The lifecycle

```
 design ──► data ──► scripting ──► map ──► art ──► build ──► test ──► release
   │         │          │            │       │        │         │         │
   ▼         ▼          ▼            ▼       ▼        ▼         ▼         ▼
 ch.05     ch.04      ch.03        ch.02   ch.09    ch.06     ch.07     ch.08
                       └───────── ch.10: working with AI agents across all of it ─────────┘
```

| Stage | What you produce | The gate that must pass before the next stage |
|---|---|---|
| Design | A short spec per mechanic: player-facing effect, numbers, what vanilla does | Someone other than the author can predict the in-game result from the spec |
| Data | Database rows and loc text, generated from tables you own | Foreign keys resolve; every key a row uses has text; no duplicate path across packs |
| Scripting | One Lua module per mechanic, behind a switch | Syntax check, a mock run, and the module loads in isolation (one broken module cannot stop the rest) |
| Map | Logic layers first (regions, heights, passability), art second | Measured against the untouched vanilla half of the map; region counts and ids consistent across every file |
| Art | Models, textures, UI | Side by side with vanilla at the same camera, judged by a person |
| Build | Packs, produced by scripted steps from pinned inputs | Every step reads a pack and writes a pack; a gate that checked nothing fails |
| Test | Scripted game runs, logs, crash counts | One change per run; evidence belongs to this run; intermittent faults are counted, not eyeballed |
| Release | An installer or archive, release notes | A clean machine installs it and starts a campaign; the archive contains only what you meant to ship |

## Seven principles

These recur in every chapter. If you only read this page, read these.

### 1. The build is a program, not a folder

Every pack you ship is produced by a script from inputs you can name. Inputs are pinned by hash
(`SHA256SUMS`), steps are deterministic, and running the chain twice gives byte-identical output. When
something breaks you diff two builds instead of guessing. See chapter 06.

### 2. Measure vanilla before you invent a rule

The game's own content is the specification nobody wrote down. Before drawing a mountain range, setting a
road density or picking a unit's stats, measure what vanilla does and derive the threshold from it. On a
partly replaced map, the untouched half is the ruler. See chapters 02 and 04.

### 3. Logic first, art second

On the campaign map the logic layers (regions, settlements, heights, passability, pathfinding) decide how the
game plays and whether it crashes. Art sits on top. Changing logic after the art is placed means redoing the
art; changing art never needs a logic rebuild. Order your work that way.

### 4. Isolate everything that can fail

One Lua error at load time can stop every scripted mechanic. One pack that shares a path with another can
flip which file the game reads. So: each mechanic loads in its own protected call, each feature sits behind
a switch that is byte-identical when off, each pack owns its paths. A failure then costs one feature, not
the campaign. See chapters 03 and 06.

### 5. Offline gates before game slots

A game run costs minutes and a human. A Python or Lua check costs milliseconds. Every pitfall you find in
the game becomes an offline check so it is never found in the game again: schema gates on tables, lint on
Lua, geometry checks on map layers, a mock campaign manager for scripts. See chapter 07.

### 6. One change per test, and evidence from this run

When a crash appears, change one thing per run. When you read a log or a crash report, first check it was
written by this run and this build. A root cause that rests on one file difference is a guess until a
second run confirms it.

### 7. Write the lesson down the day you learn it

Every root cause, trick and decision goes into a playbook entry the same day: symptom, cause, fix, how to
verify, scope (this title or every title), source file. This handbook is that playbook, cleaned up.

## How the tooling maps onto the lifecycle

| Stage | Tools in this repo |
|---|---|
| Data | `twkit.db.step_gate` (pack-in/pack-out step gate), `pytools/loc_build.py`, `tools/pack.py` |
| Scripting | `twkit/lua/bundle.py` (isolating bundler), `twkit/lua/lint.py`, `twkit/lua/savestate/` (64 KB save limit, key pruning) |
| Map | `tools/plan_map.py`, `tools/mapcheck/`, `ref/esf_v2.py`, `s0/tools/maphex.py`, the terrain v2 pipeline under `out/codex_tasks/` |
| Build | `tools/pack.py`, `tools/pack_type_gate.py`, `tools/rpfm_mcp.py` (driving RPFM from scripts) |
| Test | `tests/` (pytest + LuaJIT), `tools/watchdog/` |

## Reading order

- New to Total War modding: 01, 04, 03, 06, 07.
- Adding scripted mechanics to an existing mod: 03, then 07.
- Building or extending a campaign map: 02, then 06 and 07.
- Running a mod project with AI coding agents: 10 first, then 06 and 07.

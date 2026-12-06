# Design principles

These rules come from about 40 days of building one large Total War mod with AI assistants.
Each rule cost us at least one crash, one wasted night or one bad build. Most of them apply to
any game mod, and to any codebase where AI agents write much of the code.

## Measure, don't guess

1. **Keep a vanilla control inside your own output.** Our map's west half stays byte-identical to
   the shipped game. Every detector must score it at zero (`WEST_FAIL` otherwise). A gate that
   flags vanilla is miscalibrated, not strict.
2. **Copy the game's numbers, not your taste.** Tree density, snowline, decal spacing, sea colour,
   valley profiles and road counts per city were all measured on vanilla and then reproduced.
   When we followed what we thought a map "should" look like, the result looked worse.
3. **Offline green is not in-game green.** Every "fixed" is confirmed in the game. Metrics guard
   against regressions, but people judge the look: the same camera, next to vanilla, the player's
   zoom.

## Make every change reversible

4. **Pack in, pack out.** A step reads one pack and writes one pack, plus a report. It never edits
   in place.
5. **Declare what you touch.** Each step lists the members it may write. A gate proves that every
   other member is byte-identical.
6. **Deterministic or it didn't happen.** No clock, no unseeded randomness. Run it twice and compare
   the sha256.
7. **Pin your inputs.** `SHA256SUMS_*` next to each step lists every file it reads. Check it with
   `shasum -a 256 -c`. If a pinned input must change, it gets a **new file name** and is never
   edited in place.
8. **Every feature behind a switch.** With the switch off, the output is byte-identical to the run
   without the feature, so any regression can be bisected.

## Respect the engine

9. **One path, one pack.** If two packs ship the same internal path, which one wins depends on load
   order, and the result looks random (fog flipping, wrong scale). Our mod packs are always type 4
   (movie). `tools/pack.py` enforces that.
10. **Round-trip before you generate.** Every format tool first parses a retail file and writes it
    back byte-identical. Only then does it generate new content.
11. **Know the hard limits early.** ATTILA's diplomacy, Tab and radar maps index regions through an
    8-bit lookup: from 255 regions on the colours break. Scripted `saved_values` over about 64 KB
    silently reset on load. Lua string positions past 65535 fail.
12. **Regenerate shared state once.** Steps that edit logic hexes write masks only. One final pass
    rebuilds pathfinding, map data and the AI pathfinder.

## Working with AI assistants

13. **The brief is the product.** A good work order names the pinned inputs, the members the worker
    may write, the gates it must pass, and what "done" looks like. Vague briefs gave us plausible
    code that was wrong.
14. **Workers deliver evidence, not claims.** Each delivery includes the step, its gate script, the
    gate output, a `REPORT.md` and the sha manifest. The reviewer reruns the gates and does not
    trust the report.
15. **One change at a time.** Every large crash in this project was found by bisection or by a
    single-factor comparison. A root cause drawn from one diff gets re-checked before anyone acts on
    it.
16. **Write the lesson down the moment you learn it.** We kept a lessons library while working. A
    new session read it before starting, so the same trap did not catch us twice.
17. **Never edit a running script in place.** Write a temp file and move it over the original. In
    shell code, put comments on their own line: an inline `#` once swallowed a redirect.

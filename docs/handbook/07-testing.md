# 07. Testing: How Do You Know It Works?

A Total War mod can pass every offline check and still crash on the first turn. The game engine has behaviour that no file validator can see: memory layout, path-finding data, texture size rules, how scripts load. So testing is two jobs. The first is cheap and offline: gates that catch format and reference errors. The second is slow and in-game: scripted campaigns, battles, saves and loads, and a player's-eye audit against vanilla.

This chapter is about the second job, and about the system around it. A test that cannot tell "passed" from "did nothing" is worse than no test. A crash that happens one time in seven needs statistics, not a single run. A machine shared by several jobs will give you false failures unless you control it.

## Rules of thumb

- Offline green is the first gate only. A build is done after a real new campaign and several end-turns.
- Change one thing between two runs. Repeat the run before you believe a root cause.
- A test must prove it did what it claims: right faction, right turn, right packs installed, enough output.
- Count crashes per load or per turn, with the denominator written down.
- Run one game at a time. Only the job that owns the slot may touch the game's files.
- Put the test environment back exactly as it was, and check it with a byte comparison.
- Audit as a player would, against vanilla, on the shipped pack set.
- Blame the mechanism, not the person. Each miss produces a new check.

---

## Part 1. Offline green is not in-game green

### Offline checks are the first gate, not the last

**Symptom.** Builds that passed every file check (pack verification, start-position validation, tile validation) still showed fog, crashed, or misplaced objects in game. Lua that passed syntax check and a mock run still hung in the engine.

**Root cause.** Offline tools check formats and references. They cannot see runtime behaviour: heap layout, which file the engine takes texture size from, path-finding bitmaps, quirks of the Lua build.

**Fix.** Every build ends with: process the start data in game, start a new campaign, end several turns. Report "offline pass" and "in-game pass" as separate lines.

**How to verify.** Tick a short in-game smoke list item by item (fog, flooding, end turn, select an army).

**Applies to.** Any mod.

### Mock the engine before you spend a game slot

**Symptom.** Game test slots are few. Every logic bug found in game costs one.

**Fix.** Check Lua syntax with a real Lua 5.1 binary. Then write a mock of the engine API and run whole scenarios: recruitment, losses, supply, saves with missing chunks. For long story scripts, mock the engine semantics that matter (an heir takes over, a handed-over faction keeps its land), load the real older scripts the story depends on, run one case per player identity and assert historical milestones. One such run found three design errors before any game start.

**How to verify.** All mock cases pass before the slot is booked. A mock proves logic, not engine interfaces; test interfaces with separate probes.

**Applies to.** All Total War titles.

---

## Part 2. Finding the cause

### One change at a time

**Symptom.** A big problem was "fixed" by changing many things. Nobody knew which change mattered.

**Root cause.** With several changes, any pass or fail cannot be attributed.

**Fix.** Make a control build that differs from the failing build in exactly one factor. Examples: a clean vanilla repack, then only widen one texture, which exposed striping and located the cause (the engine reads texture sizes using the vanilla path). Remove family data, then four runs of 26 turns: zero crashes. A fast bisect script that only does start-position processing takes one minute per step.

**How to verify.** Control and test differ by one switch. Repeat 2 or 3 times. Compare the crash report, not only the exit status.

**Applies to.** Any mod, any software project.

### When halving does not isolate the fault, filter by attribute

**Symptom.** A table split into two halves crashed in both halves.

**Root cause.** The bad rows were spread over both halves. Halving can only narrow to "a set of rows".

**Fix.** Stop halving. Cut by property instead: does the referenced faction exist, is the schema version right, is the encoding right. Filtering on "referenced faction exists" found the cause at once.

**How to verify.** Only the version with valid references starts.

**Applies to.** Any mod.

### Withdraw a root cause that rests on one file difference

**Symptom.** A pack with 5,652 files started, one with 5,653 crashed. The team named a "per-pack file limit", then "thread race", then a "text line limit". All three were wrong. The real cause was a table row pointing at a non-existent faction.

**Root cause.** A single pair of runs and a lucky pass.

**Fix.** Before announcing a cause, run the single-factor version of it, 2 or 3 times, and compare the crash report. Treat any "one more file or row flips it" claim as unverified. When a cause is withdrawn, go back and re-check every older conclusion that used it.

**Applies to.** Any mod.

### Check that evidence belongs to this run

**Symptom.** An old crash report was read as a new crash. A DONE line from the previous run counted as a pass. "No new report" was read as "no crash".

**Root cause.** The operating system sometimes updates the modification time of an old crash report instead of writing a new one when the same crash repeats.  Log files also carry over between runs.

**Fix.** Delete old logs before a run. Read the capture time inside the report, not the file time. Take the crash verdict from the launch log first (a line such as a segmentation fault) and treat reports as supporting evidence. A report whose time matches the death second gives the signature.

**Applies to.** Any mod on macOS.

### Intermittent crashes need counts

**Symptom.** After one crash, four "drop one pack group" runs all passed three loads and pointed nowhere. The full set then crashed on load five.

**Root cause.** A crash that happens once in seven loads is not excluded by three clean loads. To tell 1 in 7 from 0 you need about 20.

**Fix.** Run a control of the full set first, with more loads than the worst seen. Count per load, not per test, and write the denominator down. Compare crash signatures (same top frame, same load time) and check whether your own code appears in any stack. A crash at the same elapsed time every run, whatever the turn, is not map or data related.

```text
loads=36 crashes=5 (14%)  vs  loads=11 crashes=2 (18%)   -> no conclusion
```

**Applies to.** Any mod.

### Before you bisect, check what was really installed

**Symptom.** A four-way comparison pointed at the wrong layer. An old helper library had been installed throughout. In another case a test copied one of two matching packs and picked up the other from a previous test; opening a campaign then crashed.

**Root cause.** The test installed some files and assumed the rest.

**Fix.** Record the full installed pack and helper list with hashes at game start and assert every candidate is present and exact. A mismatch voids the run. Install packs in matched pairs and refuse to run if one is missing.

**How to verify.** The result file lists packs and hashes. Void runs are marked void.

**Applies to.** Any mod with a shared mods folder.

### An AI stall followed by a stack overflow means inconsistent path data

**Symptom.** An AI turn stalled for a minute, then the game died with "stack size exceeded due to excessive recursion".

**Root cause.** The AI's garrison planning recursed without end when a target was unreachable in high-level path-finding. The high-level map numbers connected regions up to 255. On our widened map, whole seas and an island got number 0 ("not passable"), while over a thousand tiny enclosed patches took numbers.

**Fix.** Rank regions before numbering: town-bearing regions and all water first, then by size, and fail hard if a large region gets no number. Keep a legacy switch that reproduces the old file byte for byte.

**How to verify.** Legacy mode reproduces the old hash. New mode leaves only tiny, town-free patches unnumbered, and a checker finds a land or landing route to every town.

**Applies to.** Any mod that widens or redraws the campaign map.

---

## Part 3. Scripted campaign tests

### What a scripted campaign test must do

**Symptom.** Scripted runs produced misleading results: a minor faction collapsed (the test refused an ally's call for help, which the game treats as betrayal); "End turn" stayed grey; a whole run was void.

**Root cause.** The script did not behave like a reasonable player and did not handle panels.

**Fix.**

- Answer events as a sensible player would (join the ally).
- Answer open panels before pressing end turn. A dilemma pending at save time pops again after load. Diplomacy, character and replacement-general panels can swallow the end-turn click. Then take a frame proving you are back on the map.
- Do not click a button whose meaning depends on the panel: `button_accept` on the diplomacy screen means "make proposal".
- Do not let the probe crash the game: a probe that walked the whole interface tree and called image functions on every node did.
- Give orders in two calls, not selection and order together.
- Wait until the map returns control after end turn. Verify a full turn by seeing the next player turn begin.
- Exit by itself when the game stops answering.

**How to verify.** Frames after each end turn show the map, not a panel.

**Applies to.** All Total War titles.

### A pass needs positive evidence

**Symptom.** A test ran for 50 minutes without a crash and took 207 screenshots, all of the same stuck opening panel. The game had started the wrong faction. The command hooks were written for another. No command had run. "No crash" looked like a pass.

**Root cause.** The pass rule only looked at "game still alive".

**Fix.** Pass requires: the local faction and turn number match what you expect; output lines or frames meet a minimum (for example at least 400 region lines, at least 30 town frames); a final DONE marker exists. Missing any item is FAIL. A related fix: record the first click, whether the campaign script started, whether control returned to the player, and the turn reached. Then you can see which stage a test reached.

**How to verify.** Run the test against the wrong faction on purpose. The result must be FAIL.

**Applies to.** All Total War titles.

### "The call succeeded" is not "the effect was seen"

**Symptom.** Four hover and click tests reported success. The screenshots showed no tooltip.

**Root cause.** The component's origin and size put the computed point outside the 1280 by 720 screen.

**Fix.** Convert coordinates to the visible area. Write in the report what was and was not proven (load and draw safety only, no real hover). List the hover test for a hand test.

**Applies to.** Any mod.

### A probe's grep must match the output, not the echo

**Symptom.** A gate printed FAIL after every check passed. Another counted a false "1 Lua error".

**Root cause.** The console log echoes each command, and the command text held the pattern, so `grep | tail -1` picked the echo. A loose `grep 'error|failed'` also hits unrelated lines.

**Fix.** Anchor patterns to the output format.

**How to verify.** Run the pattern on a log and confirm it yields the result line.

**Applies to.** Any log that echoes commands.

### Script errors that do not crash must be counted

**Symptom.** Every long test showed `mech: RUN ERROR ... attempt to index global (a nil value)` in the log and still passed. For several versions a whole mechanic never ran.

**Root cause.** Blocks were inserted by position. A later block grabbed position one and a dependent block now ran before the block that sets its variables. Every block was inside `pcall`, so the error was logged without any crash or popup.

**Fix.** Insert by name. Count `RUN ERROR` and `LOAD ERROR` lines in the test and fail on any. Do not rely on a crash to tell you.

**Applies to.** Any mod that wraps modules in `pcall`.

### Saves and loads: count lost state, not only crashes

**Symptom.** A 40-turn test "passed" while every load reset a mechanic.

**Root cause.** Script values past 64 KB were dropped wholesale on load, and the judge counted only crashes.

**Fix.** After each load, search for re-initialisation lines and print STATE_LOST; require a "loaded N chunks" line for every load. Split big values into chunks. Test the limit on purpose: pad the saved values past it, play two turns, save, load, count again. To look inside a save, decompress the body (LZMA inside the container), parse the entries and compare each length field to the parsed length. Remember that the save made at segment end is the start-of-turn autosave: AI moves after that point replay on load, which is normal. Judge loss by values that existed earlier. The autosave file name does not prove which turn loaded; read the turn from the game. After a persistence fix, re-run every balance conclusion. One mechanic's morale started dropping from turn 10 once state survived. Earlier tuning had been done while loads reset a runaway feedback loop.

**How to verify.** Every load reports the full padded count and no init line.

**Applies to.** Any mod storing script values in saves.

---

## Part 4. One game, one slot, one owner

### One game at a time

**Symptom.** Two tests killed each other's game. Two games at once produced a new crash that vanished when run alone.

**Root cause.** Several sessions each launched the game.

**Fix.** All game tests go through one queue. Only the item at the head runs. No test launches the game outside the queue. No test starts a second instance. Tests kill only the PID they launched. A multi-part test holds one slot for all its parts: `queue run <name> <script>` rather than waiting, then launching.

**How to verify.** The queue file has one RUNNING line. After a night, no cross-kills in logs.

**Applies to.** Any mod.

### Queue traps

**Symptom.** Tests overwrote each other even with a queue.

**Root cause.** Several loopholes:

- Killing a waiter also kills its parent `run`, so the next job aborts. Keep one waiter per name.
- A job marked STALE may still start.
- A cloned work tree carries its own queue, so a second game can start.
- A "hold" job queued for a hand test fires the next day if left in the queue.
- A script that gave up waiting after six hours kept going and wrote click commands into another job's game.
- A script decided "the game is running" by name match and drove and killed a person's game.

**Fix.** Check the queue says you are the running item before writing to the game's command or flag files. Wait timeouts exit. Record the PID you launched, drive and kill only it, check for a hold flag before every command, and leave shared folders alone if another game is running. Remove hold jobs when the hand test ends.

**How to verify.** Set another item to RUNNING: the script must refuse to write. Start a second game by hand and kill the script: restore must be skipped.

**Applies to.** Any shared machine.

### Put the environment back exactly

**Symptom.** After a test the launcher kept another version's packs. After "restore by reinstalling", 12 of 61 packs were missing or the wrong version.

**Root cause.** "Restore" was understood as "install a set" and not as "put back what was there before".

**Fix.** Before the run, clone every file you will write or delete (packs, helper libraries), with a hash list. Put them back in a `trap` so a hang or kill still restores. Compare bytes at the end and print a line, or fail with a RESTORE_MISMATCH. Each test installs and verifies the helper files it needs. Do not assume the previous test left the right ones. Reset changed preferences too. Take extra care that killed tests (a session that ends) can leave the mods folder holding a test pack and the queue locked.

**How to verify.** The log says byte-identical. `cmp` on the files agrees.

**Applies to.** Any mod.

### A quiet machine

**Symptom.** A battle load died while heavy offline jobs pushed the load average above 60 on 15 cores, yet worked at load 7. Failures under load could not be classified.

**Fix.** Run heavy offline jobs at low priority with capped worker pools while a game runs (`tools/watchdog/heavy.sh` is a small wrapper). Record load at key moments. A failure above a load threshold is "no conclusion": repeat it when quiet. Measure foreground load (normal-priority processes), not load average, which counts background threads parked on efficiency cores. Frame timing from a hidden background game is not a performance measurement; measure stutter only in a visible, focused game.

**Applies to.** Any machine that builds and tests at once.

---

## Part 5. Tiers, baselines and balance

### Match the test to what changed

**Symptom.** Pure data steps queued for game slots, and sessions idled waiting.

**Root cause.** A game test takes ten minutes to ninety, and the slot is the bottleneck.

**Fix.** Text only: no game. Visual change: one turn and screenshots. New effect: one to three turns. New Lua logic: three turns at least; mechanics ten or more. Anything touching saves: a segmented run with loads. Long soak (40 to 80 turns, or 6 plus 12 turns with save and load): before a freeze only. Merge tests that touch different files, run short before long, and write in each handover why a test was skipped. A scripted test cannot hear voices, see close-up models or feel clicks: list those for a human hand test with what to do and what to look for.

**How to verify.** Every handover has a tier line.

**Applies to.** Any mod.

### Balance: passive baselines, A/B soak runs, and blind spots

**Symptom.** Unattended long runs showed large factions losing land and small ones hoarding money; the first turn showed a treasury of minus 2,291; a per-turn mechanic removed 300,000 population on turn 2.

**Root cause.** A passive player never manages unrest or spends money. A per-turn difference mechanic had no "previous value" on its first read. A test that never moves armies out of a city never exercises supply.

**Fix.** Fix AI-side problems from unattended runs only. Before changing the economy, run a ten-turn "do nothing" baseline and record treasury and tax per turn, with an AI faction's turn-2 tax as reference. For A/B soak runs, run baseline and patch to turn 76 to 80 with the player parked far away, and print per faction every 20 turns: regions, treasury, armies, units, upkeep, tax, wars, building levels. A first read of a difference mechanic only records the baseline. Write a separate march test: park an army on empty steppe and log its supply level every turn.

**How to verify.** Turn-2 deduction is zero, later turns show small deductions, supply drops through at least three levels with zero errors.

**Applies to.** All Total War titles.

---

## Part 6. The player's-eye audit

### Audit the whole install against vanilla, as a player

**Symptom.** Players found problems no build gate reported: half the units could not be recruited (a vanilla tech blocked their buildings), the diplomacy screen was English, general voices were English, badges were text, mountains were flat, rivers straight, roads sparse.

**Root cause.** Each gate checked its own step. Nothing looked at the whole product from the player's seat.

**Fix.** An offline, read-only audit run on the actual release pack set, compared with vanilla, reporting PASS, WARN or FAIL per faction:

1. Units: every land unit can be recruited through that faction's tech and buildings.
2. Buildings and tech: every building level can be built, chains have no gaps, every tech node is researchable and has an effect. Check building availability sets (culture, faction, campaign) too, or you count unbuildable buildings (the first version reported 252 false lock-outs).
3. Text: every player-visible key is in the right language; placeholders match; no two packs disagree on a key.
4. Voice, art and events: each faction has voice banks, flags are images, unit cards and icons exist, every event has a trigger, Lua compiles, every saved value read has a writer.
5. Map: river density, connectivity, straightness, road density, relief and snow against vanilla numbers.

Subtract vanilla's own faults. Audit the pack set you ship, not a developer folder. Keep a waiver list in which a person writes the reason; a waived FAIL shows as ACCEPTED. Add a human-style read through three lenses (a new player's first hour, a history fan, a veteran): they find a leader who is not a person, a faction that begins empty, events that contradict the map. Then play the first ten turns: open diplomacy, tech, recruitment, building and character panels, build and recruit, end turns.

**How to verify.** Run the audit on old versions players complained about. It must report those problems.

**Applies to.** The checks are for Attila; the method fits any mod.

### Compare art with vanilla at the same camera

**Symptom.** Comparison shots were taken in different seasons or turns, or were hidden by clouds, an event dialog or fog.

**Fix.** Same turn, same season (winter is index 3 in the script, not 2), same camera. Use a test-only pack that turns off campaign clouds. Take reference frames from a pure retail install. Record the installed pack list during the run. Judge by looking at the in-game view side by side with vanilla; numbers are guards, not the verdict. Verify player-visible text by reading the pack: campaign Lua cannot read localised strings.

**Applies to.** Any mod with visual changes.

### Map checks calibrated on vanilla

**Symptom.** Hand-set thresholds for map defects were arbitrary, and a "no split" check was mistaken for a reachability check.

**Fix.** `tools/mapcheck/` runs detectors on a candidate map pack: snow in the wrong climate, stepped coasts, slopes steeper than vanilla's maximum, floating objects, fragmented coast, tiny islands and lakes. It judges the edited half against an unedited half that equals vanilla, and sets each threshold so the vanilla half scores zero. If vanilla fails a detector, the detector or the pack is wrong. Also run the engine's own town-placement check as a gate on every world (40 towns once failed it and were drawn without walls). Count ground-tile coverage, not only legal records (a merge covered 28,311 cells twice). Label connected components; do not sample boxes. Check every generated DDS: a data size smaller than its header claims crashes the engine in a memory copy.

**How to verify.** Vanilla half scores zero; a known-bad pack fails.

**Applies to.** Any mod that redraws terrain.

---

## Part 7. A quality system

### Blame the mechanism, and build one for each escape

**Symptom.** In one week a stalled helper job went unnoticed for two hours, a unit with a faulty mount hung battle load, a desert had snow, map work had no visible end, and test scripts misjudged results.

**Root cause.** The layers are: build time, automatic test, our own screenshot review, a human tester, players. A problem found by a human or player means each earlier layer missed it.

**Fix.** Name the layer that should have caught each escape and add one mechanism there:

- **Heartbeat.** Each background task registers a progress file. A watchdog logs a stall after twenty minutes unchanged (`tools/watchdog/`). Set limits by job length. Watch for finished jobs too. An empty directory once looked idle since 1970: use the directory's own time.
- **Real-battle promotion gate.** A pack that changes units, mounts, armour or props loads every new unit into a real, not auto-resolved, battle before promotion.
- **Fixed screenshots plus detectors.** About thirty camera points beside vanilla twins, with automatic detectors. A person judges only after they pass.
- **One issues board.** Place, difference from vanilla, finder, owner, status, estimate. Limit work in progress. "Done" needs passing checks, a same-camera comparison and human confirmation.
- **Tests that verify themselves.** A new test first passes on the last known-good build. Shared tools read counts from the manifest (a preflight expecting 60 packs stopped a run at 61).
- **Request ledger.** Each stated requirement is logged the same day; "done" needs evidence.

**How to verify.** Replay the escape against the new mechanism. It must catch it.

**Applies to.** Any project with several people or agents.

### Judge settlement visuals only on post-hook map packs

**Symptom.** Reviewers spent time diagnosing missing walls or mis-placed town props on intermediate build packs that had not yet run the final settlement-hook pass.

**Root cause.** Earlier intermediate `east` packs omit post-hook settlement footprint and prop adjustments that run later during final `x` pack assembly.

**Fix.** Never sign off or file visual bugs on settlement appearance from pre-hook intermediate packs. Gate visual inspection so town shots are captured only from post-hook assembled packs.

**How to verify.** The capture wrapper records the pack SHA256 and refuses to run town-visual comparisons unless the pack is produced by the post-hook stage.

**Applies to.** Any multi-stage map pipeline where hooks alter settlement art.

### A seven-level fail-fast verification ladder (L0–L6)

**Symptom.** Expensive 10-minute in-game test slots were wasted catching missing textures, Lua syntax errors, and broken coordinates that milliseconds of offline checks could have blocked.

**Root cause.** Testing started at the game launch instead of filtering defects cheaply first.

**Fix.** Enforce a strict fail-fast ladder where each level blocks the next:
- **L0 — Build & Hygiene Invariants**: `float32`/vectorized map math, ROI isolation, atomic file writes, `SHA256SUMS` pinned inputs, `twkit source-gate`, `twkit lua-lint`, `twkit ps-gate`.
- **L1 — Second-Level Prechecks (1–5 s)**: Cross-layer height-vs-texture precheck, `twkit step-gate`, `twkit pack-check`.
- **L2 — Local Preview (< 1 min)**: Local 3D mesh ROI viewer for terrain spikes/stair-steps; 1× scale preview for UI/icons/cards.
- **L3 — Full Offline Logic & Mock Suite (minutes)**: `mapcheck` D1–D9 calibrated against vanilla, byte-identical logic checks on art-only patches, fleet/road connectivity, LuaJIT mock campaign manager (`svchunk`), `twkit pins --strict-extra`.
- **L4 — Headless Game Automation (7–10 min/run)**: Automated attack sweep on changed towns (stop on first fail), siege load, amphibious landing, spawn checks, gated by `tools/watchdog/fg_load.sh`.
- **L5 — Fixed-Camera Shots & Diff Heatmaps**: Same camera, season, and turn side-by-side with retail vanilla, plus blurred/morphological diff heatmaps confirming changes landed where intended.
- **L6 — Human Aesthetic & Trade-Off Review**: Only subjective look and global trade-offs reach the project owner after L0–L5 are green.

**How to verify.** Every build report records the highest gate reached; no L4/L5 game slot is queued without L0–L3 PASS lines.

**Applies to.** Any medium-to-large Total War mod.

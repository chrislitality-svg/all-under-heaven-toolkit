# 03. Campaign Scripting (Lua)

This chapter covers the campaign Lua that runs inside the game: mechanics, event chains, and state that must survive a save and a load. Most of it was learned on Total War: ATTILA, mainly the macOS port, with some Windows checks. The embedded Lua is old (5.1 style), the script interfaces are a patchwork, and failures are usually silent. A call can return success and do nothing. A call can hang the script thread with no error. A save can quietly lose half its data.

The defence is simple. Use only what vanilla scripts already use. Prove every call in the running game by reading the result back. Keep a mock engine that has only the methods that really exist. Gate everything with static checks before a build ships.

Scope: each lesson says where it was verified. "Verified on ATTILA" means we saw it in the game. Rome II, Thrones of Britannia and later titles share the scripting heritage, so many traps probably exist there. Probe before you trust them.

## Rules of thumb

- `pcall` returning ok proves nothing. It catches Lua errors, not an engine that ignored you or hung.
- Only use method names and argument shapes that appear in vanilla scripts. Unpack the vanilla packs and search them first.
- Every engine call gets a read-back in a probe: position, treasury, UI tree, saved value.
- Never build or parse an in-game string longer than about 30,000 characters. Never use 4-argument `string.find`.
- Do one "heavy" engine action per turn per mechanic (kill, declare war, spawn, appoint).
- Register listeners so they survive "turn 1 already happened" and "this script was loaded twice".
- Anything the player should see on turn 1 goes into database data, not a start-up script.

---

## 1. Calls that return success but do nothing, or hang

**Symptom.** A module loads with no error, logs "applied", and the game shows no change. An attack order on a city returned true and the army stood still. A teleport call reported success and the army never moved. In two cases the script thread stopped answering for good: the game kept rendering, exited normally, and left no crash report.

**Root cause.** The macOS port exposes many interfaces that are missing, empty, or silently reject input. `pcall` turns "method is nil" into a quiet false. Character orders go through a command queue and apply on the next model frame, so a read-back in the same Lua call sees the old value. Two calls hung the thread outright: `apply_effect_bundle_to_characters_force`, and `cm:force_declare_war` with five arguments. `pcall` cannot catch a call that never returns.

**Fix.**
- Search vanilla scripts for the exact call and parameter shape first.
- Put every new call in a probe, and run risky ones last. After each, ping the script with a trivial command. No answer means that call hung.
- Log the first failure of each `pcall` instead of swallowing it.
- Read back after a delay of at least one separate Lua call (a few seconds).
- For hang cases use the vanilla form: `apply_effect_bundle_to_force` keyed by the force's command queue index, and two-argument `force_declare_war(a, b)`. A vassal's war declaration showed as "at war" only on the next turn.

**How to verify.** The probe log has one read-back line per call. A call without one is unproven.

**Applies to.** The approach: all Total War titles with this scripting engine. The specific list below: ATTILA (macOS port; Windows partly).

Calls we found missing or unusable on ATTILA. Treat the list as "check these first" elsewhere:
- Nil: `faction:is_dead()`, `region:is_abandoned()`, `faction:is_vassal_of()`, `faction:has_effect_bundle()`, `cm:callback`, `cm:add_callback` (use global `add_callback` or `tm:repeat_callback`), the event-feed suppression functions later titles have, and runtime calls to grant a unit, add a building, or remove a trait. `world:whose_turn_is_it()` errors.
- Present but useless: `cm:teleport_to` (create a force near the target instead).
- `character:cqi()` returns a function. Use `command_queue_index()` for `character_cqi:` lookups. A wrong lookup string can crash past `pcall`.
- `cm:treasury_mod` ignores negatives, and the add wraps around. A charge can be two positive adds plus a read-back correction. Test it.
- `cm:attack` needs a character as target. `settlement:...` returns true and does nothing. Attack the city's garrison commander.
- `action_points_remaining_percent` was inverted: it returned the percentage already used.

---

## 2. Heavy calls: one per turn

**Symptom.** A test crashed (null pointer, main thread) seconds after a script did several things in one tick: spawn an heir, appoint him to an army, kill the old leader, make a vassal declare war on its lord. Even `turn_number()` then returned a function, and the region owner read as empty.

**Root cause.** Not fully found. Several crashing runs shared "kill a leader plus a vassal declares war on its suzerain" in one turn. A second suspect: appointing goes through the command queue, so killing the old commander before the hand-over finished left the model inconsistent.

**Fix.**
- Count heavy calls: `kill_character`, `force_declare_war`, `force_make_peace`, `force_make_vassal`, `spawn_character_into_family_tree`, appoint, faction handover. At most one per turn per mechanic. Finish a stage, wait a turn, check, continue.
- Confirm the old commander has no military force before killing him.
- Never transfer a faction's current capital by script. Spawn an army under the city and declare war.
- Player-turn and dilemma callbacks only write intents into saved values. One dispatcher runs them at the first AI turn start.
- Do not spawn or remove during a siege, with a ruler at sea or in port, or when the region owner is dead.

**How to verify.** A mock with assertions that no two heavy calls share a turn, then a long crash-free run across several seeds.

**Applies to.** Verified on ATTILA (macOS port). Elsewhere, treat the same way until proven safe.

---

## 3. Vanilla patterns that work

**Symptom.** Our own notes said "the engine cannot rename a faction", "only regicide shows a change of dynasty", "spawning a named character is unknown". All three were wrong. We had not read the vanilla scripts.

**Fix.** Copy vanilla's call shape exactly.
- Rename: `cm:set_faction_name_override(faction, key)`. The second argument is a **localisation key**, not a literal. Add the key to your own loc file. A literal returns success and changes nothing. The override is not saved: call it again after each load. A second rename in one session updated the diplomacy title but left the old short name on map labels.
- Absorb a faction: `cm:grant_faction_handover(...)` inside that faction's turn-start event. Afterwards its character list is empty. Do not call `item_at(0)`.
- Spawn a named character: `cm:spawn_character_into_family_tree` takes **13 arguments**. An earlier "it does nothing" finding was a wrong count. A working succession: spawn the heir, make the old leader mortal, kill him quietly, and the heir takes over.
- A faction with no land and no army refuses a region transfer. Create a force first, transfer on the next tick.

**How to verify.** A probe reads back the new character's id and age, the name on the diplomacy panel and the map, and region counts after a handover.

**Applies to.** ATTILA (macOS port). Rome II has similarly named calls with different arguments. Check vanilla.

---

## 4. The 64 KB saved-values wrap

**Symptom.** After loading a save, every mechanic starts from scratch. Logs show "seeded" or "init" on turn 40. No crash, no error, only on some saves. A long test that counts only crashes passes.

**Root cause.** The vanilla campaign manager joins all `cm:set_saved_value` entries into one string called `saved_values` and stores it with a 16-bit length field. Above 65,535 bytes the length wraps. The save keeps a stub of (length minus 65,536) bytes, the parser stops at the cut, and the rest is dropped. One save stored 5,927 for a real 71,463 bytes and kept 150 of about 1,500 values. Our mechanics alone passed 64 KB.

**Fix.** Replace how `saved_values` is written and read. See [`twkit/lua/savestate/`](../../twkit/lua/savestate/) (`svchunk.lua`, with `svprune.lua` to stop per-character keys growing).
- Save: build `name:type:length:value;` records in sorted key order and split on record boundaries into chunks of at most 30,000 characters. Store each chunk as its own value, plus a chunk count and a record count. Clear chunk slots left over from a bigger earlier save. Keep the full string in the vanilla slot while it fits in one chunk, so a game without the patch still reads small saves.
- Load: parse each chunk into a scratch table, then copy it into `cm.saved_values`, and hand the vanilla parser an empty string. A save without a chunk count is an old save: load it the vanilla way.
- When a chunk is missing or corrupt, or the record count is wrong, keep every record that parsed cleanly and log once. Our first version restored nothing in that case and fell back to the vanilla slot. That turns one damaged chunk into a full state reset, which is the very failure the patch exists to prevent.
- Install at script load, before the loading-game event, as the first mechanic. Guard against double install.
- Budget keys: short prefixes, compact values. A per-region key repeating a 30-byte region name adds up.

**How to verify.**
- Offline: a mock that truncates to 16 bits and fails string positions above 65,535 (next lesson). Load 3,000 values twice. Missing chunks and wrong counts must keep what parsed and log once (`tests/lua/test_savestate.lua` does this).
- In game: add filler past 100 KB, save, load twice, check counts and that no mechanic prints "init".
- Long tests must search for state loss, not only count crashes. Test in segments with a save and load between.

**Applies to.** All Total War titles using this campaign manager library. Check other titles' library for the same join-and-store code.

---

## 5. String positions above 65,535 and 4-argument `string.find`

**Symptom.** An 82,000-character string scanned with `string.find(s, ":", pos, true)` returned wrong results, then the game crashed about 30 seconds later in an autosave. The crash returned when someone ported the chunk code and wrote four-argument calls again, despite a header comment saying "three arguments only".

**Root cause.** This Lua build uses float32 numbers and does not handle string positions above 65,535 reliably. The 4-argument "plain" form of `find` is unreliable on its own.

**Fix.** Never build or parse an in-game string over about 30,000 characters (hard stop 60,000). Use `string.find` with two or three arguments only. A character that is not a pattern special gives the same answer in pattern form. Add a static check for both (`twkit/lua/lint.py`).

**How to verify.** In a stand-alone Lua, wrap `string.find` so positions above 65,535 return nil, then run your serialiser on large input.

**Applies to.** Verified on ATTILA (macOS port). Likely similar in titles sharing its Lua build.

---

## 6. Null interfaces versus nil

**Symptom.** A script walking a UI tree died with "arithmetic on a function value". A "faction is gone" test never became true.

**Root cause.** Engine objects are never Lua `nil`. A missing faction or region is a **null interface**, tested with `is_null_interface()`. Some hidden UI components return a function from `ChildCount()`. And Lua 5.1 truncates multiple returns in `cond and f()`.

**Fix.**
- Test engine objects with `is_null_interface()`.
- Check `type(n) == "number"` before using an engine count. Treat other types as zero and log it.
- Do not iterate save-list rows or hidden UI components. A bad pointer is an engine fault, not a Lua error, so `pcall` does not help. Our safe route was to move other saves aside so the list held one entry, then press the load button directly.
- A two-value function gets its own statement. `local x, y = safe and f()` leaves `y` nil.

**How to verify.** Your mock must return null interfaces and function-valued counts like the engine, not only happy values.

**Applies to.** All titles with this scripting layer. Function-valued `ChildCount` seen on ATTILA only.

---

## 7. Listener hygiene

**Symptom.** Three bugs, one cause. (1) A mechanic never ran on turn 1, though the mock was fine. (2) Two narration lines played at once after the player started a second campaign in one game run. (3) After a siege battle returned to the map, earlier listeners were gone.

**Root cause.** (1) On a new campaign the player's first `FactionTurnStart` fires before the start function registers listeners. Listeners added there also miss `FirstTickAfterWorldCreated`. (2) State lived in chunk locals, and each load created a new copy with its own lock. (3) After a battle the campaign gets a fresh Lua state.

**Fix.**
- Register per-turn mechanics on `FirstTickAfterWorldCreated`, plus a 0.5 s `add_callback` that runs the current turn if it has not run. Guard each turn with "already ran".
- Assume the script loads more than once. Keep shared state in `_G`. Give each load a token and make every listener, callback and loop check it first. Old copies go quiet.
- After a battle, re-register on the first valid campaign UI event.

**How to verify.** A mock that loads the block twice into one state, fires events one second apart, and advances a fake clock. A cold-start run that checks turn-1 log lines for every mechanic.

**Applies to.** All titles with this scripting layer.

---

## 8. Dilemmas and incidents: success is not a panel

**Symptom.** `cm:trigger_dilemma` and `cm:trigger_incident` return success and no panel appears. Or a dilemma triggered on turn 1 appears at the start of turn 2. A test that waited for a panel in the same turn timed out five times.

**Root cause.** A dilemma triggered outside a turn-start event is queued until the next turn begins. If its database rows are missing or incomplete, the interface still reports success, and unmet conditions reject silently. A dilemma takes only a key. Title, text and buttons come from loc by key, with no parameters.

**Fix.**
- Copy a working vanilla dilemma row for row: the event row, option junctions, payloads (an empty treasury payload is fine if the script does the work), choice detail rows, and loc for title, description, choice title and label.
- Put a flag in front of each dilemma. Turn it on only after you see the real panel and the choice callback in game.
- Give every one-shot event a fallback that works if the panel never opens: a plain message, or the effect applied directly.
- To name a city in the text, build one dilemma per city and tier (we generated about 490 from the region list) and parse the city back out of the key in the choice listener.
- Read a message's text before reusing it. "Treasury empty, plan dropped" is wrong for "treasury empty, so we chose another plan".
- In test harnesses: trigger, end the turn, collect the panel at the next turn start.

**How to verify.** A screenshot of the real panel plus a log line showing the choice came back.

**Applies to.** All titles with this event system. The one-turn delay was verified on ATTILA.

---

## 9. Effect bundles

**Symptom.** Bundles that do nothing, bundles that stack, and a first-turn income screen that ignores a bundle.

**Root cause and fix, by case.**
- **Only valid (effect, scope) pairs work.** Tables accept combinations the engine never evaluates. Build a whitelist from vanilla (every pair it uses, with the largest absolute value) and check every row. For a custom effect bound to an engine value through a junction table, compare against the scopes vanilla uses for effects bound to the *same value*. Comparing by effect key gave 66 false alarms.
- **Province-scope bundles stack per region.** Three regions each carrying one means the effect applies three times. Attach once, to the largest region, or use a faction bundle.
- **Match scope to carrier.** A bundle attached with `apply_effect_bundle_to_region` and a `faction_to_province_own` effect hits every province the owner has, once per carrying region. A "granary" food bonus on 11 regions gave every province of that faction about +340 food (vanilla: roughly -20 to +40). Region bundles use `region_to_*`. Faction bundles use `faction_to_*`.
- **No `has_effect_bundle`.** Record what you applied in a saved value. Switching means remove old, apply new, log both results.
- **A script bundle misses the turn-1 income preview.** The preview is computed before start-up scripts run. Put turn-1 numbers into data that applies from load: a trait or building effect.
- **Unit restriction by script is faction-wide.** We called it when one province ran short of manpower. Queued units of that type in all other provinces then showed an infinite turn count (on hold). We dropped the lock, showed a warning and raised the cost, and cleared stale locks from old saves on load.

**How to verify.** Read the number the player sees: top bar, tooltip, recruitment cost. A mock cannot prove it.

**Applies to.** Mostly ATTILA. The whitelist method fits every title of this engine family.

---

## 10. Faction death without `is_dead`

**Symptom.** "The rival was destroyed" is written with `faction:is_dead()`. The method does not exist, `pcall` hides the failure, and the condition never becomes true.

**Root cause.** The interface lacks the method, and a faction without cities may still have armies.

**Fix.**
- Treat a faction as gone if `faction_by_key` returns a null interface, or its region list and its military force list both have zero items.
- Wrap each call in `pcall`. If a query fails, treat the faction as alive.
- The first time it reads as gone, write the turn into a saved value and use that from then on. A rebel revival or liberation then cannot flip the condition back.
- Decide the rule first: any destroyer counts, or only this faction. "Only me" needs a record of who struck the last blow.

**How to verify.** In a mock with only real methods: land but no army (not gone), no land and no army (latched), revived after latch (still gone).

**Applies to.** All titles with this interface. Missing method verified on ATTILA.

---

## 11. Technology gates: two paths, one latched value

**Symptom.** A unlock gated on "technology researched" is never proven in game. `has_technology` was undocumented, and the research-complete event carries data only when it fires.

**Fix.** Write both sources into one saved value, and let the gate read only that.
- Path 1: each turn, `pcall` `has_technology`. Log the first result as `ok=... val=...`.
- Path 2: on the research-complete event, if the faction and technology key match, set the value.
- In a test mode that forces the gate open, call the probe once first, or the log never shows whether the method exists.

On ATTILA (macOS port, 4-turn test) `has_technology` existed and returned boolean false before research. Its result after research was not proven, so the event path stays as a backup.

**How to verify.** Delete the method from the mock and fire the event by hand. The gate must still open. In game, read the probe line.

**A related trap: reviving dead keys.** A tech list went stale when the tree was rebuilt, so a "lock until researched" step silently did nothing. Once the list pointed at live keys, the lock became real, but the unlock path was disabled by a flag that was off. Four techs, the nine after them, and tier-4 building levels stayed locked all game. Before turning a no-op lock into a real one, trace the matching unlock and every flag or early return on it. If the unlock is off, the lock must be off. Add an explicit unlock at start-up to repair saves from the broken build.

**Applies to.** All titles with these interfaces. Probe first.

---

## 12. Event chains and founding events

**Symptom.** A "found a kingdom" chain needs conditions, a choice and a follow-up. It is easy to build one that never starts, starts twice, or leaves permanent state.

**Root cause.** Live queries, timing and missing interfaces each fail quietly.

**Fix.**
- Gates read latched saved values (lessons 10, 11), not live queries.
- If you cannot rename a faction at run time (lesson 3 has the key rule), carry the new name in an effect bundle title, a dilemma title and event text. Keep a fallback that founds the state without the dilemma and sends a message.
- Make each stage write a saved value and check the previous one. Nothing fires after the faction involved is gone. New events must hang off the existing chain's conditions.
- A scripted mission needs both its text-file entry and its database row. With one, nothing happens and nothing errors. Date goals in ATTILA's mission files use the Roman year count (AUC): 395 AD reads 1148.
- Allow-list restricted names by exact loc key and require a label (chapter 05). Check the written pack, not the source CSV.

**How to verify.** A mock with numbered checks per stage, restart and fallback. Then one real run logging each stage in order: dilemma triggered, choice, founded, gates opened.

**Applies to.** The method: all titles. The date format: ATTILA.

---

## 13. Do not delete at run time; change the start data

**Symptom.** Removing duplicate characters at start-up with `kill_character` showed "fell in service" notices on turn 1. Passing false for the announcement did not hide them. The event-feed suppression functions of later games do not exist here. One clean-up list also contained a person with no stand-in, so he really died years before his historical death.

**Root cause.** No call hides these events, and run-time removal is a heavy call (lesson 2).

**Fix.**
- Keep duplicates out of the start data. Remove them from the characters, units, garrison, trait and family tables.
- If you must remove at run time, use the non-announcing form and add a build gate that reads a table of real death years and fails any script able to kill someone well before theirs.
- For turn-1 balance, add a start bundle first (once per new campaign, guarded by a saved value), and fix the data in the next build that rebuilds start data anyway. Remember lesson 9: it will not show in the turn-1 income.

**How to verify.** The first three turns of a fresh campaign show no death notices for key people.

**Applies to.** ATTILA, likely Rome II, for the missing functions. "Prefer data to scripts" applies everywhere.

---

## 14. Make mechanics safe by construction

**Symptom.** A static review of a large start-up script found 31 unguarded state-changing calls: troops spawned on the human player's turn, blind offsets that could land in the sea, war and peace calls that ignored sieges, rulers dying while besieged or at sea.

**Fix.**
- Put one safe layer at the top of the script. For each risky call (create force, declare war, make peace, make vassal, rebellion, kill) write a wrapper that checks non-null objects, a living faction, a safe region, no mutual siege and an allowed turn phase. All other code calls wrappers. A gate fails the build if a raw call remains outside.
- Keep a saved-value queue: the player turn writes intents, one dispatcher runs them on the first AI turn.
- A scripted army looks like "recruitment" to mechanics that scan armies. Our manpower drain charged freshly created armies from the region register. Scanners must skip known scripted armies, or the creator must preload their baseline.
- A table baked into Lua at build time (unit sizes, class lookups) goes stale when someone adds a unit. Gate it: every recruitable unit must appear in every table, or the build fails.

**How to verify.** A gate counts raw calls outside the safe layer (target zero) and syntax-checks every Lua chunk. A mock engine runs a behaviour suite.

**Applies to.** All titles with these interfaces. Wrapper names were ours.

---

## 15. Test infrastructure for scripts

**Symptom.** A "fix" passed offline and failed in the first game test. A test reported PASS because it found nothing to check.

**Root cause.** Offline checks used a friendlier engine than the real one, and test scripts did not treat "no input" as failure.

**Fix.**
- Keep a stand-alone Lua 5.1 interpreter and a fake `cm` with only real methods. Leaving methods out is the point.
- Lint every Lua block before packaging: 4-argument `find`, known-missing calls, uncapped string building, raw state-changing calls (`twkit/lua/lint.py`). For bundle rows see `twkit/lua/bundle.py`.
- Patch scripts by replacing text between begin/end markers, so a rebuild neither duplicates nor overwrites other code. Run twice, expect an empty diff.
- After a script-only change you can reuse the processed start file, because scripts are read from the pack at game start.
- A hang versus a slow AI turn: if the turn number is stuck and the end-turn button is inactive, read the AI-turn panel for the faction being processed.

**How to verify.** Break each check on purpose (empty input, deleted method, 4-argument find) and confirm it fails.

**Applies to.** Any mod. The REPL details are ATTILA.

---

## 16. Performance

We did no systematic profiling, so this is short.

- Do heavy scans once per round, not every tick. Our manpower drain scanned all armies once per round.
- Per-turn work scales with factions times regions. In a 500-region world, cache lists in locals and keep per-region work to regions that matter.
- One test sat 13 minutes on one faction's AI turn. Find which faction before blaming your script. In our case map data errors were more common than Lua cost.

**Applies to.** All titles.

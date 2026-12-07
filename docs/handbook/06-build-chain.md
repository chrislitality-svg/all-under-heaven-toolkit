# 06. The Build Chain

A Total War mod of any size is not one build. It is a chain of steps: generate a map, write database tables, assemble text, compile scripts, pack everything, install for a test. Several people (or several AI coding agents) touch the chain at once. A chain like this fails in quiet ways. A step runs on half-built input. A fix goes into a product and is lost on the next rebuild. Two jobs overwrite each other's files. A gate prints PASS because it had nothing to check.

This chapter collects the rules that kept our chain honest over about forty days. The core idea is simple. Every step takes a pack in, writes a pack out, touches only its own files, and proves that with a gate. Every input that matters is pinned by hash. Everything else is about keeping parallel work from corrupting each other.

## Rules of thumb

- Put each feature behind a switch. With the switch off, the output must be byte-identical to the last good build.
- A step reads one pack and writes another. It adds only files it owns. A gate checks nothing was removed or changed.
- A gate that checked zero things must fail, not pass.
- Pin inputs by SHA-256. Never edit a pinned file in place. Make a new name.
- Never edit a running script in place. Write a temp file, then `mv`.
- Chain steps with `&&`. Never put a `#` comment in the middle of a command line.
- Give each parallel build its own tool session, its own work directory and its own lock.
- Kill only the PIDs you started. Measure disk with `df`, not `du`.

---

## Part 1. Switches, staging and reruns

### Every feature sits behind an environment switch; off means byte-identical

**Symptom.** Something breaks after three features land in the same week. You cannot tell which one did it. Rolling back means editing source by hand.

**Root cause.** Features were edited straight into the generators. There was no cheap way to turn one off, compare, or bisect.

**Fix.** One environment variable per feature, default off or default "as shipped". Keep a note of every switch in the build notes. Before you trust a new switch, prove that "all switches at default" reproduces the last shipped output exactly.

```bash
# the shape of a switch inside a step
if os.environ.get("FEATURE_BRIDGES", "0") == "1":
    rows += make_bridge_rows(world)      # only runs when asked
```

**How to verify.** Build once with the switch unset and compare hashes against the shipped build. Build again with the switch on and check that only the files the switch names have changed. When bisecting, turn switches off one at a time.

**Applies to.** Any mod, any software project.

### A shared random sequence makes features un-droppable

**Symptom.** A procedural generator (town sets, props, terrain noise) draws all its random numbers from one shared sequence. Adding one feature that draws one extra number reshuffles every later piece. A clean before and after comparison is impossible, and rejecting a feature means rebuilding everything.

**Root cause.** One global `rng` seeded once.

**Fix.** Each add-on draws from its own generator (its own seed, or a hash of the object's footprint), never from the shared one. Add a "shipped guard" script: with every add-on off, it must rebuild the shipped output exactly.

**How to verify.** The guard prints a clear "same as shipped" line before any new build is judged. Two traps to know about. The guard must build each set exactly the way it shipped (if a set shipped alone, building it with the others changes the random sequence and gives false differences). And before and after renders can share a texture file name, so both columns silently show the new texture. Keep names distinct.

**Applies to.** Any procedural content generator.

### Build in a staging folder, swap in after testing

**Symptom.** A launcher or a tester picks up a half-built or failed pack.

**Root cause.** The chain wrote straight into the folder the game reads.

**Fix.** Build into a staging folder. When the build passes, swap it in while the game is closed (a rename takes seconds). Keep the previous folder as `prev`. While a build runs, create a `BUILDING` flag file that launch scripts refuse to start under.

**How to verify.** The swap script prints one clear line and runs the checks again on the live folder.

**Applies to.** Any mod.

---

## Part 2. Pack in, pack out, and gates

### Integration steps are "pack in, pack out" and write only their own files

**Symptom.** Several agents add content to one big pack at the same time. They overwrite each other, and nobody can tell who changed what.

**Root cause.** Steps edited the shared pack in place and had no ownership rule.

**Fix.** A step is a program with the shape `step.py IN.pack OUT.pack`. It adds only new files whose names carry the step's own prefix (for example `zz_<project>_int_<area>`), and its new database keys carry the same prefix. Steps that must modify an existing file are rare and get their own, stricter check. Each step runs its own validation first. If that fails, it stops.

After the step, a generic gate compares IN and OUT:

```text
check_step IN OUT <area>
  - nothing removed
  - nothing changed (except files the step declared it replaces)
  - every new file name starts with the step's own prefix
  - font coverage did not get worse (no new missing glyphs)
  - every faction key in the new database rows exists in the factions table
  prints CHECK PASS or fails
```

The repo's `twkit/db/step_gate.py` is meant to be this gate in reusable form. For packs themselves, `tools/pack.py` reads and writes the PFH4 format.

**How to verify.** The foreign-key check alone caught ten non-existent faction keys in one old building table. Those keys were the root cause of a start-of-campaign crash that took days to find by other means. Always test a gate by feeding it a deliberately bad input and watching it stop.

**Applies to.** All Total War titles. The pattern applies to any multi-contributor build.

### A gate that checked nothing must not pass

**Symptom.** An audit printed PASS while the same run also printed "skip (missing)". In another case a shell loop built empty folders and the audit still reported PASS.

**Root cause.** The gate looped over an empty list. In zsh, an unquoted `$VAR` is not split on whitespace, so 21 paths arrived as one argument. The gate could not open that "file", skipped it, found nothing to compare, and passed.

**Fix.** Make every gate print how many things it checked (for example `21 packs, 14353 paths`). Treat "skipped" and "zero inputs" as FAIL. Prefer `--manifest FILE` arguments to long argument lists. Run multi-argument loops inside a `#!/bin/bash` script, or write `${=VAR}` in zsh. (Also: macOS `sed -i` needs an empty extension, `sed -i ''`.)

**How to verify.** Feed the gate an empty input. It must fail. The count in the last line must equal the number of lines in your list.

**Applies to.** Any project.

### Validate before you generate

**Symptom.** A tool call that builds the campaign start data (the start position) never returns. There is no error.

**Root cause.** The pack tool does not report bad input at that stage. It simply hangs.

**Fix.** Run the tool's own validation first and stop on any error. The order in the build script is: validate, generate raw start data, check the result.

**How to verify.** Insert one bad row on purpose. The build must stop at the validation line, not hang.

**Applies to.** All Total War titles that use RPFM.

### Offline scripts: syntax-check and mock before the game

**Symptom.** A new mechanic block has a syntax error. It takes down the whole campaign script. Block order also mattered (supply had to load after another block).

**Root cause.** Blocks were concatenated and nobody ran them before the game.

**Fix.** Keep a stand-alone Lua 5.1 interpreter (LuaJIT or `lua5.1`) and syntax-check every block with it (`luac -p` or `loadfile`). Write a mock of the engine API and run every block in it (see `tests/lua/test_savestate.lua` for the shape). Keep source files ASCII (put non-ASCII text in loc files). Load each block in its own `loadstring` + `pcall`, which is what [`twkit/lua/bundle.py`](../../twkit/lua/bundle.py) generates. Insert new blocks by name ("after population_data"), never by numeric position. Keep any single Lua string under about 60 KB; [`twkit/lua/savestate/`](../../twkit/lua/savestate/) handles saved state past that size.

**How to verify.** The syntax check passes, the mock run passes, and key marker strings show up in the assembled block.

**Applies to.** All Total War titles with Lua.

---

## Part 3. Packs and RPFM

### One path lives in one pack

**Symptom.** Fog flips between builds. A layout reverts. An unprocessed start file wins over the processed one.

**Root cause.** When two packs hold the same path, the winner depends on load order. On the Mac port the loader walks the directory in file-system order (a hash of the file name), not alphabetical order.

**Fix.** The build asserts that no path appears in two packs. If you must override a vanilla path, put that override alone in one pack that nothing else touches. When you rename something, delete the dead copies from old packs.

```python
# the check, in one idea
seen = {}
for pack in packs:
    for path in pack.paths():
        assert path not in seen, f"{path} in {pack.name} and {seen[path]}"
        seen[path] = pack.name
```

**How to verify.** Take the union of all packs' paths. The intersection must be empty. For text files, also check which `.loc` wins.

**Applies to.** All Total War titles.

### Write the pack index in sorted order, and give pack files the right type

**Symptom A.** A step appended its files after the original index. A text-winner gate then failed, because which `.loc` wins is decided by index position.

**Symptom B.** Four stage packs built with a library default had pack type "boot". The game hung before the main menu.

**Root cause.** The index was not sorted. A default type was wrong for the channel the game loads mods from.

**Fix.** Every step that adds entries sorts the full list by lowercase name before it writes the pack. Check the pack type byte in the header. `tools/pack_type_gate.py` reads the PFH4 header of every pack in a folder and fails on any type other than the one your channel loads (type 4, "movie", in our setup).

**How to verify.** `python3 tools/pack_type_gate.py <folder>` ends with `PACK_TYPE_OK <n>`.

**Applies to.** All Total War titles. The type to use depends on how your mod is loaded.

### One RPFM session per build

**Symptom.** "There is no Schema for the Game Selected." KeyErrors on `columns` or `key`. A build sits at 0% CPU.

**Root cause.** All clients shared one session file. When one client re-initialised, every other client was pulled into the new, empty session.

**Fix.** Give each build its own session id, stored in its own work folder, and have the client library read it from an environment variable. Never run two builds in one session. When you kill a build, close its open pack first or the same path cannot be reopened.

**How to verify.** Two builds in parallel produce identical outputs to two builds run one after the other.

**Applies to.** Any mod using RPFM.

### RPFM details that cost hours

- Start the server detached (its own process group). A plain background job dies with the shell that started it.
- After starting, set the game, build the dependency cache, set the game again, and check that vanilla is loaded.
- Row delete wants `indexes` (a list). Sending `index` fails silently.
- A "session not found" error after about five idle minutes is an expired transport id. Re-initialise.
- The call that begins a start-position extraction can be used only once per run. A second call poisons the script backup file and the game quits at launch. Cancel first if it fails, and check that no leftover user script remains.
- The server resolves relative paths against its own working directory. If another script restarts it, every relative path breaks together. Pass absolute paths.
- Saving a pack through RPFM reorders the whole file. Compare packs with `tools/pack.py`, not with a generic reader.
- Database table headers carry a GUID that changes on every rebuild. Comparing tables byte for byte shows "52 changed tables" when two changed. Compare decoded rows instead.

**Applies to.** All Total War titles using RPFM.

---

## Part 4. Pinned inputs and freezing

### Pin inputs by hash

**Symptom.** A big build quietly picks up a newer batch of events, or a changed script, and nobody notices.

**Root cause.** The build read "whatever is on disk".

**Fix.** Copy the input to a pinned name and record a line per input: name, SHA-256, path. The build verifies each line before it uses the file. A frozen event set is the classic case: event batches keep changing and must not hold up a release, so the big build reads a pinned copy and refreshes it only when a batch passes its own checks.

```bash
# pins.txt:  NAME  SHA256  PATH
while read -r name sha path; do
  [ "$(shasum -a 256 "$path" | cut -d' ' -f1)" = "$sha" ] || { echo "PIN_FAIL $name"; exit 1; }
done < pins.txt
```

**How to verify.** Change one byte of a pinned file. The build must stop at the pin check.

**Applies to.** Any project.

### A pin is fake until every script obeys it

**Symptom.** The pin was set, yet the build still read the old file.

**Root cause.** Three other scripts had the old path hard-coded.

**Fix.** When you introduce a pin variable, grep the whole repository for the old path. Change each reader to "use the variable if set, else the old path". Keep `.pre_<reason>` backups next to every file you edit.

**How to verify.** With the variable set, trace a build and confirm that no read goes to the old path. With it unset, the output is byte-identical to before.

**Applies to.** Any project.

### Never edit a pinned file in place; make a new name

**Symptom.** A session fixed a pinned script in place. The pin check failed forty minutes into an automated assembly.

**Root cause.** "Do not edit pinned files" was a rule. Nothing enforced it.

**Fix.** When you add a file to the pin list, `chmod a-w` it. At the start of an assembly, warn if any pinned file is writable. New versions get new file names or new folders. This also covers shared helper scripts that another person maintains and your chain calls: pin their hashes too, and re-check before each step, not only at start. In one case a helper script was replaced mid-build and the build record described a version that never ran.

**How to verify.** Try to write to a pinned file. The write fails. Edit a pinned helper during a build and the next step stops.

**Applies to.** Any pipeline with shared inputs.

### Freeze a release with a hashed manifest, and hash files as shipped

**Symptom.** A patch kit refused to install: "not the expected file". The release step rewrites log paths in scripts after the test gate, so the file players hold has a different hash from the file that was tested.

**Root cause.** The kit took old hashes from the build manifest instead of from what was shipped.

**Fix.** The release manifest has one line per file: name, source, SHA-256. The release script refuses to run if a line is not pinned, points to a staging path, carries a placeholder marker, or disk space is short. Any transform you apply after testing (such as stripping log paths) is part of the kit builder, and old-version hashes come from a list of what was actually shipped. Manifest lines must not carry inline comments: a trailing `# note` was read as the pin.

**How to verify.** Re-run the transform on the tested file and compare with the shipped hash. Check `awk '{print NF}'` on manifest lines.

**Applies to.** Any mod with a post-test release step.

### Keep the last build that passed the gate

**Symptom.** A later build failed at turn 2. To compare, the team needed the last passing combination. Disk cleanup had already deleted it.

**Fix.** Treat the last gate-passing full combination as evidence. Keep the packs and the content folder until the next combination passes the same gate. Clean older intermediates first.

**Applies to.** Any pipeline.

### Fix problems at the generator, not in the product

**Symptom.** A hand-corrected output file reverts on the next full chain run. A redrawn art card vanished after a rebuild.

**Root cause.** The fix lived in a derived file.

**Fix.** Edit the source of the generated file, or add a hook step that applies the fix on every run. Keep caches that depend on regions or tiles in the chain, and rewrite them when the regions change. Derived tables must come from the chain, not from a frozen CSV.

**How to verify.** Run the whole chain. The fix is still there.

**Applies to.** Any mod.

---

## Part 5. Shell traps

### Edit running scripts by temp file and `mv`

**Symptom.** A job died with "command not found" on a half-line. It happened three times in two weeks.

**Root cause.** `bash` reads a script as it runs, by byte offset. If the file is overwritten in place, a running instance resumes in the middle of different text.

**Fix.** Write the new version to a temp file in the same folder, then `mv` it over the old one. `mv` makes a new inode. Running instances keep reading the old file.

```bash
tmp="$(mktemp ./step.sh.XXXXXX)" && cat new_step.sh > "$tmp" && chmod +x "$tmp" && mv "$tmp" step.sh
```

**How to verify.** Edit a script while a copy of it sleeps in a loop. The old copy finishes normally.

**Applies to.** Any shell script, any project.

### A `#` in the middle of a command line comments out the rest

**Symptom.** A step ran without its extra packs. A build exited silently with exit code 1 and no FAIL line. A redirect `> out.log 2>&1` was swallowed, so a later check read a file that did not exist.

**Root cause.** Someone inserted a comment in the middle of a long line, and everything after the `#` became comment. `bash -n` cannot see this because it is valid shell.

**Fix.** Comments go on their own line above the code. Never in the middle of a line. After editing a chain by string replace, grep for `#.*[>&;]` in the script.

**How to verify.** Run a dry run and wait for the last line of success output.

**Applies to.** Every shell script.

### Chain steps with `&&`, and never pipe a gate into `tail`

**Symptom.** A step failed on purpose. The chain went on. Later steps built a package on a half-built world and the final log looked like success.

**Root cause.** Steps were separated by newlines or `;` with no exit-code check. And a pipeline returns the exit code of its last command, so `step | tail -1 && next` always continues. A `cmd | tail -3 && rm intermediate` even deletes the intermediate after a failure.

**Fix.** Write `a && b && c`, or use `set -euo pipefail` (bash) or `setopt pipefail` (zsh). Do not pipe gates. If you pipe, enable pipefail first and remember that `grep -q` can send SIGPIPE to the command feeding it.

**How to verify.** Make a middle step fail on purpose (lower a threshold below its output). The chain must print a STOP line and exit non-zero.

**Applies to.** Every shell build.

### Public builds: sweep with a scanner, not a search for one string

**Symptom.** A "clean" release still opened a log in the game folder, because log code added later used a new spelling the clean-up step did not recognise.

**Fix.** A final scan finds every `io.open` and every path-looking literal by pattern. An allow-list records each false positive with its reason. Real hits are fixed at the source or explicitly waived by the release owner. Better still, make all logging go through one function that the release build turns off. Do not rely on replacing the string `/Users/`; set log targets to `nil`.

**How to verify.** The scan prints a clean line on the final folder, and again on the final split archives.

**Applies to.** Any mod with logging and a release step.

---

## Part 6. Parallel builds on one machine

### Isolate builds with copy-on-write clones, not symlinks

**Symptom.** A "private" copy of the world used a symlink to a shared folder. Relative paths followed the symlink into the real tree and changed shared files.

**Fix.** On APFS, `cp -c -R` clones a multi-gigabyte tree in seconds without using extra disk. Run every command from the clone root. Then check that scripts do not climb out with `cd ..` or absolute paths: games and tools that read absolute paths still hit the shared tree, so write what you need into the shared place for your test and restore it afterwards.

**How to verify.** After the run, diff the real tree against a snapshot. Nothing changed.

**Applies to.** Any mod on macOS with APFS.

### Locks for shared work folders

**Symptom.** A content build could not find a file that earlier runs found. A test's later phase had regenerated the shared patch folder and ignored the build's pinned inputs.

**Fix.** Put a directory lock in front of anything that rewrites shared files. `mkdir` is atomic. Record the owner PID. Clear stale locks whose owner is gone. Wait up to a bounded time and print who holds the lock.

```bash
until mkdir .content_lock 2>/dev/null; do echo "waiting: lock held by $(cat .content_lock/pid)"; sleep 30; done
echo $$ > .content_lock/pid
```

**Applies to.** Any script that rewrites shared generated folders.

### Kill only your own processes

**Symptom.** A rebuild restarted, yet the old chain kept writing the same log. A broad `pkill -f` killed the monitor itself. A queued job received SIGTERM and started its game anyway. A long build died with `Terminated: 15` and the content steps ran on the half-built world.

**Root cause.** The parent was killed, the children were not. `pkill -f` matches command lines, including the watcher's own. A signal of 15 means somebody sent it. macOS memory pressure kills with SIGKILL (`Killed: 9`).

**Fix.** Record the PID or process group of what you start and signal only that. List children before you kill. Give wrapper scripts unique names so other people's broad matches do not hit them. Start long jobs in their own session so they survive the shell that launched them. Never wait on "other process finished" with `pgrep -f`: it matches itself.

**How to verify.** `ps -eo pid,etime,command | grep <chain>` shows one chain after a restart.

**Applies to.** Any shared machine.

### Disk hygiene

**Symptom.** Several builds' intermediates filled the disk. A rebuild failed at a free-space check.

**Root cause.** Nobody cleaned. And `du` over-reports on APFS clones.

**Fix.** Chain `&&` so a failed build leaves things for inspection, then delete your own intermediates after success. Use `df` for free space. When cleaning for others, use two filters: private bytes (clone-aware), and "no reference" (no pin file, manifest or script mentions the path or its hash). Keep anything recently modified. Write the candidate list and the deletion log to files.

**How to verify.** `df` returns to its pre-build level.

**Applies to.** Any shared machine with large artifacts.

### Cleanup traps: `du` on APFS clones, basename sweeps, and third-party sources

**Symptom.** After deleting 200 GB of "unreferenced" intermediates, a rebuild failed looking for a third-party localisation pack, and `du` showed far more space freed than `df` reported.

**Root cause.** Three traps combined: (1) `du` counts shared APFS clone blocks per copy, so deleting cloned packs frees far less disk than `du` totals; (2) full-path grep missed inputs assembled with `os.path.join(...)`; (3) size-and-age filters deleted `.venv` libraries, model weights, split-archive volumes, and downloaded third-party packs.

**Fix.** Measure actual reclaimable private bytes (APFS clone-aware) and actual `df` free space. Sweep references by **basename** as well as full path before deleting any candidate. Unconditionally exclude `.venv`, `site-packages`, model weights (`.safetensors`, `.dylib`, `.so`), split-archive sets (keep or delete the whole volume group together), and third-party downloads. Always dry-run the entire build chain in a clean directory before purging old intermediates.

**How to verify.** Dry-run the full chain after cleanup; confirm `df` free space matches expectations.

**Applies to.** Any build environment on macOS APFS or with multi-gigabyte intermediate packs.

### Parallel delta steps built on an old base break on compose

**Symptom.** Running independent delta steps in parallel against an older base pack passed every unit gate, then failed when merged into a single chain.

**Root cause.** Parallel patches baked in stale row anchors, conflicting assertions, or overlapping intents on the same tables and regions.

**Fix.** Keep one integrator that replays steps sequentially on the current base. Any parallel worker produces a declarative delta or mask against a pinned base; if the base advances, rebase or regenerate against the new base before final composition.

**How to verify.** Replay the full chain sequentially from pinned inputs with `set -euo pipefail` and confirm zero compose conflicts.

**Applies to.** Any multi-worker mod build chain.

### Stale task defaults silently break clean-room replays

**Symptom.** Replaying the chain after archiving an old task directory failed midway even though every step had passed earlier.

**Root cause.** Scripts kept default fallback paths pointing to previous working folders that happened to exist on the author's disk.

**Fix.** Pass every input path explicitly from the chain manifest (pinned by SHA256), fail immediately if a fallback path would be used, and dry-run the entire chain once per batch in a clean staging directory with old task outputs moved aside.

**How to verify.** A clean-room replay in a fresh staging folder succeeds from start to finish using only pinned inputs.

**Applies to.** Any multi-step build script.

### Recompute coordinate-pinned spawns whenever the map changes

**Symptom.** After shifting coasts and region layouts in a new map version, scripted battles or starting events spawned armies in invalid or impassable hexes.

**Root cause.** Event scripts hard-coded `(col, row)` hex coordinates computed against an earlier map revision.

**Fix.** Ship the coordinate-recompute script alongside any script that hard-codes map hexes, recompute spawn clusters automatically whenever the map pack changes, and keep a coordinate-validity gate in the post-pack check chain.

**How to verify.** Run the spawn-cluster gate against the final assembled map pack (`--x-pack`) after every map rebuild.

**Applies to.** Any mod whose scripts spawn armies, props, or triggers at fixed coordinates.

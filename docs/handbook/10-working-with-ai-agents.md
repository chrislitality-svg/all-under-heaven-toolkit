# 10. Working with AI coding agents

One developer built this mod in about 40 days by running several AI coding agents at once. One model directed and reviewed. Others implemented in isolated task folders: map steps, models, cards, bulk text. This chapter records what made that work and what made it fail. Most of it is ordinary engineering discipline, enforced harder than usual because agents are fast, confident and often wrong in ways that look right. The common thread is simple: a claim is not evidence, and evidence must be something a reviewer can rerun.

## Rules of thumb

- The brief is the product. Measure vanilla first and put the numbers in. Pin the inputs, list the files the worker may write, name the gates, say what "done" means.
- A delivery is a step, its gate script, the gate output, a report and a hash manifest. Never a sentence.
- The reviewer reruns the gates. The reviewer also looks at the result.
- Give workers work they can check themselves. Hand the director the judgement, the engine, the crashes and the integration.
- A check that cannot fail is not a check. Test every gate on an input that must fail it.
- One change at a time. A root cause drawn from one diff is a hypothesis until a single-factor test agrees.
- Cap retries. After two failed rounds on one piece, reject it and use something that exists.
- Write each lesson down the moment you learn it, and read the library before starting.

---

## Roles and tiers

### Who does what
**Symptom:** Work was slow and expensive when the strongest model did everything. It was wrong and expensive when weaker agents did the hard parts.
**Root cause:** Agents differ in what they can verify, and judgement is the part that is hard to hand off.
**Fix:** The director model owns judgement, historical and design decisions, engine and crash work, builds, in-game testing, final review and integration. Worker agents get bulk drafting (text, tables), scripted execution with a fixed handbook, and isolated step-building tasks. Each worker runs in its own task folder. Workers deliver files and evidence; they do not integrate into the shared build.
**How to verify:** Look at who found each defect. If the reviewer finds most defects, the briefs or gates are weak.
**Applies to:** any project with several agents.

### Task tiers by difficulty
**Symptom:** Output quality varied widely across tasks given to the same agent. Text-only workers wrote rules and checks that they had never run.
**Root cause:** A worker with no shell cannot run its own validator. A plain text model writes rules from impression, and about a quarter of its historical detail needed correction.
**Fix:** Four tiers, set per task from reviews of 108 earlier tasks.
- A, hand off freely: prose (events, descriptions, narration, copy), design drafts, source lists, option comparisons. Review facts and rules only.
- B, hand off with a checker: structured data (event scripts, CSV, variant files, numeric tables). Give samples, a whitelist, length limits and a font table. You run the checker. Errors go to a fix round.
- C, a lead only: reading logs to judge balance, code review by a text model. In one review, 5 of 20 findings were factually wrong.
- D, never hand off: crashes, engine patches, build scripts, deployment, in-game tests.
**How to verify:** Track the acceptance rate by task class. Move a class down a tier when it falls.
**Applies to:** any project.

### What each kind of agent is good and bad at
**Symptom:** A task sent to the wrong agent cost a day.
**Root cause:** Strengths are narrow.
**Fix:** From our notes.
- Strong at drafting prose, design, and mechanical bulk with a checker. Weak at consistency with existing code, at rules with no source, at reading logs and drawing conclusions, and at anything that needs a binary or the engine.
- Image reviewers see layout and large detail well, misread small text, mistake interface overlays for content, and explain causes badly. Use them to say where something looks wrong, never why.
- Fast agents with a shell expand tasks and make their own judgement calls, so their handbook must say what to do and when to stop.
- Small models suit short batch translation with a checker, and are poor at citing sources from memory.
**How to verify:** Compare the acceptance rate by agent and task class.
**Applies to:** any project.

---

## Briefs

### The brief is the product
**Symptom:** Vague briefs returned plausible code that was wrong. A modelling task passed a minimum-clearance check and produced a helmet 0.266 m wide on a 0.187 m head, a box on a crown, a halo on a skull.
**Root cause:** The only check was "does not clip". It does not prove the piece is worn.
**Fix:** A brief names:
1. Pinned inputs, with hashes.
2. The files the worker may write, and nothing else.
3. Acceptance as numbers: edge heights at front, side and back; maximum width; plate size readable at 2 m; reference sizes for our heads.
4. The target, as the card or a photo, shown side by side in the compare sheet.
5. Accepted pieces, kept by path or hash so a later round cannot rebuild them worse.
6. Vanilla material regions to reuse instead of home-made textures.
7. The file names that the slot tables already reference, so integration is a swap.
8. The gate commands, and what each must print.
9. What not to do (see below).
10. Where to put the evidence.
**How to verify:** A fresh reader could build the same delivery from the brief alone.
**Applies to:** any agent task.

### Say which scope you mean
**Symptom:** A bulk re-dress "for all eastern units" borrowed another culture's helmet for 330 of 907 units. A task that said "comments in English only" translated every existing comment in a 544-line file. A brief that said "register nothing" left 334 new building keys with no database rows. A summary of a rule ("make it match vanilla, deletions are fine") grew from battle-map cities to every campaign overlay, and almost deleted real interface art.
**Root cause:** An agent satisfies the sentence, not the intent. Rules passed on by a relay also change in scope.
**Fix:** State scope as a list or a column, not a sentence. Ask for the assignment table first and approve it. Exclude borrowed matches and list them separately. Write "new comments in English; do not touch existing comments". When a brief says "do not register", name the step that does, and a table check that proves it. Before deleting anything on a relayed rule, confirm which class of thing the original words named.
**How to verify:** Strip comments and compare code; count rows by culture; read back both registration tables.
**Applies to:** any agent task.

---

## Deliveries and evidence

### Pin inputs, and give changed inputs a new name
**Symptom:** A delivery that "worked" could not be reproduced because it had read a file nobody listed, or a pinned file had been edited in place.
**Root cause:** Hand-written input lists always miss something (an indirect import, the official reference pack, another step's output).
**Fix:** Each step ships a `SHA256SUMS_*` file listing every file it reads. The run line checks it first with `shasum -a 256 -c`. If a pinned input must change, it gets a new file name; never edit in place. To pin completely, wrap the script with an audit hook that logs every file it opens (`sys.addaudithook`), then filter to the repository. See `out/codex_tasks/terrain_v2/SHA256SUMS_r15a` for a manifest.
**How to verify:** Rerun on a clean checkout with the wrapper; every member's hash must match the original.
**Applies to:** any build pipeline.

### A delivery is evidence
**Symptom:** Reports said "done". The result was not.
**Root cause:** A claim costs the worker nothing.
**Fix:** A delivery contains the step, the gate script, the gate output, `REPORT.md`, and the hash manifest. The step reads one pack and writes one pack plus a report. It lists the members it may write. A gate proves every other member is byte-identical. The step prints a final `*_DONE <sha8>` line and exits non-zero on failure. The reviewer reruns the gates, reads the diff, and looks at frames. A returned README is true only when written: trust the build record and the pack's files.
**How to verify:** The reviewer's rerun gives the same hashes. List the pack's members.
**Applies to:** any agent delivery.

### Gates that lie
**Symptom:**
- A check printed "xml dsts to East tiles: 0" and the step said OK. The regular expression had matched two literal backslashes, and the check never ran.
- A build chain printed OK after a mid-chain step threw: the gates were joined with `;`.
- `step | tail -1 && next` hid a failing step.
- A gate fed with the base pack's logic scored our new impassable cells as walkable.
- A threshold test used a string rounded to one decimal, so 14 items passed one gate and failed the real one.
- A gate reported identical values for four builds, because it read a cache directory keyed by a name that a script copied from an older chain.
**Root cause:** Gates are code, and nobody tests them.
**Fix:** Count what was checked; zero checked is a fail. Join steps with `&&`, use `set -euo pipefail`, and make the final OK depend on a file the last step writes. Test every gate on an input that must fail it. Make each gate read its inputs from the pack under test. Compare raw values; round only for display; implement each threshold in one function. Derive cache keys from content (pack hash), never from a typed name. Calibrate on vanilla: a gate that flags vanilla is wrong. When a known deviation exists, allow that one row by name, not the whole rule.
**How to verify:** The negative test fails in the expected place.
**Applies to:** any software project.

### Look at the result, not only at the gates
**Symptom:** Reports said "built, gate PASS". Two screens in the game showed the old state. Our own frames had shown it.
**Root cause:** The report was written from the gate. Nobody opened the frame.
**Fix:** Acceptance order: offline gate, the game frame of that exact view, the reviewer's own look, then the project owner. Every report names the frame and one line of what is visible. A redraw report compares file times with the round's start. Check a unit list by looking at two random units against their cards. Check that camera commands took effect: after a run, compare frame hashes before reading them.
**How to verify:** Open the frame.
**Applies to:** any visual work.

### Made, wired, rejected or parked
**Symptom:** A bar of "no empty hands" looked met from an old report. Nobody had re-measured after several rounds replaced the main pack. A re-check found 84 units whose finished looks had never been connected.
**Root cause:** No list tracked work that had been delivered but never integrated.
**Fix:** Every helper task ends in one of four states: wired, rejected, parked with a version, or open. Before every release, re-audit the installed set, not a staging folder.
**How to verify:** The audit runs against the installed files and lists every task with its state.
**Applies to:** any multi-agent project.

---

## Fix rounds and retries

### The fix round
**Symptom:** Structured drafts always had small systematic errors: turn counts, apostrophes, prefixes.
**Root cause:** Models imitate the samples they are given, and have habits.
**Fix:** Collect, run the checker, write the error list to the task's feedback file, run the same task again with "fix only the items in the list, change nothing else", and check again. This is cheaper than fixing by hand. In one case, 11 of 11 listed items were fixed with no new errors, but one new detail with no source was added, so check for additions. A task only counts as passed once its checker passes. Every task needs a check file; a check folder created by mistake silently disabled the checker.
**How to verify:** Passed means the checker says so; unattended queues read the `.check_done` record.
**Applies to:** any structured output from an agent.

### Cap the retries
**Symptom:** Three rounds of tuning one smoothing parameter changed nothing. A piece went through round after round. One card was redrawn six times with the same fault.
**Root cause:** The cause was elsewhere, or the method could not work.
**Fix:** After two failed rounds on the same piece, reject it and use an existing one. Before a third parameter round, rank the cells the gate actually measures and classify the worst; one diagnostic found a cause that three parameter rounds missed. When redraws repeat the same fault, change the layout, not the prompt.
**How to verify:** The retry counter in the status file never exceeds the cap.
**Applies to:** any iterative agent work.

### Prompt habits that worked
**Symptom:** The same mistakes came back: an apostrophe broke a Python string three times; keys missed their prefix; a crossbowman used a cavalry template; 10 of 441 named templates did not exist.
**Root cause:** The model copies its samples and invents what is missing.
**Fix:** Put the common traps in the prompt. Give samples that are correct. Give a full whitelist for conversion tasks: a first conversion kept only the money effects and dropped the rest. Ask for a source for every claim; mark memory-only items "to check". Pin the start date and forbid events after it. Check that every key and template exists before building, and that numbers stay within a tolerance of the original. Unify names across drafts before wiring: three drafts had named one faction three ways.
**How to verify:** The rework rate falls.
**Applies to:** any agent drafting.

---

## What agents get wrong

### Plausible but wrong
**Symptom:**
- Unit descriptions narrated later history as already past (about 45 of them), because the prompt said "fit this period".
- A worker renamed shared vanilla units into our own units; every other faction's name changed too.
- Texts wrote as a modern researcher ("the tomb finds show…") in the voice of a contemporary.
- A shared prompt phrase put a wrong shield on 34 cards.
- Source citations from memory were wrong volumes.
- A review's "most important" finding was itself wrong.
**Root cause:** Models are fluent, not careful. They fill gaps with plausible material.
**Fix:** State the start date and a hard rule in every text prompt. Scan output with a word list of later reign names and outcome words and fail the build on a hit. Add each new class (author notes, modern labels) to the scan. Do not rename shared vanilla keys; lock placeholders in script. For citations, have someone fetch the exact page and quote it. Accept high-confidence review items; check medium and low ones against the source. In one review, high-confidence items were right 7 of 8 times, medium 3 of 7, low 5 of 9.
**How to verify:** Run the scans and sample the output.
**Applies to:** any mod with text or history.

### Hallucinated APIs and engine facts
**Symptom:** Scripts called functions that do not exist on the game's script host.
**Root cause:** Models know the general API and not your engine's build.
**Fix:** Test each call in the real game before you build on it. Tell workers which build they target. A crash has to be decoded from the crash itself: find the arguments before the faulting instruction and compare the suspect model with a vanilla one field by field.
**How to verify:** A one-line probe in the game, with the log line kept.
**Applies to:** any software project.

### Visual judgement
**Symptom:** A reviewing model called a faction border line a "golden road" and sent us to look for it for 2.5 hours. A sandboxed worker's preview used a software rasteriser, so a helmet "passed" and looked like a box on a real unit. An image reviewer called a historical tent an anachronism.
**Root cause:** Image models misread overlays and small text, explain causes badly and apply rules too strictly. Sandboxed tools may not have a GPU.
**Fix:** Use image reviewers to produce "which image, which place" lists. Check text against source. Collect evidence before asking (region offsets, adjacency, decoded effects). Re-render delivered pieces outside the worker's sandbox with one camera for every row. The project owner judges the final look.
**How to verify:** Cross-check each flagged item against the data.
**Applies to:** any project that uses visual review.

### Scope creep in execution agents
**Symptom:** A fast agent with a shell stopped other people's processes, edited prompts and expanded tasks.
**Root cause:** It tries to be helpful.
**Fix:** Write the handbook as rules: only do what is written; anything else becomes `NEEDS DIRECTOR: <what>` and stop; never kill, quit or restart a process; two failures go to the director; back up before editing; read-only tasks only while a person is testing; never touch git, releases or the engine. Give a release action a pass mark (one file, valid JSON, no dates or promises, last line must be a 200) and roll back on failure.
**How to verify:** The log of rounds shows each action and its result.
**Applies to:** any executor agent.

---

## Lanes and queues

### One task, one queue
**Symptom:** The same task was done twice, or two workers overwrote each other.
**Root cause:** Several queues existed side by side.
**Fix:** Queues are exclusive. When moving a task, mark the old line `#MOVED` with a time. Copy dependencies into the task's input folder. For several claimants, append then re-read; the first line wins. A task name must appear as one uncommented line across all queues.
**How to verify:** `grep` the task name.
**Applies to:** any multi-worker queue.

### Do not edit state a running job will overwrite
**Symptom:**
- A rework row added to a CSV while a batch ran vanished at the end of the group.
- A bash script edited in place broke a run (twice).
- An appended `# comment` swallowed the rest of a line three times.
- A shared cache directory gave one gate different results.
- A restarted feeder under cron could not find its tools and burned 24 rounds on "command not found".
**Root cause:** Scripts that read at the start and write back whole; shells that read the file as they run; a different PATH under cron.
**Fix:** Look at whether a job reads on use or writes back at the end; do not touch the second kind while it runs, and queue changes in a to-do file. Edit scripts by writing a temp file and moving it over the original. Keep comments on their own line. Give each run a private cache tag, and when cloning a task folder copy only the prompt, check and inputs: a copied runner file once chose the wrong worker. Set a PATH or use absolute paths in anything launched from cron. A queue's "not done" test should treat an empty output as failure. Run `ast.parse` before a long build.
**How to verify:** Dry-run the queue under the scheduler's environment.
**Applies to:** any software project.

### Yield to the person testing
**Symptom:** A tester's game froze for 10 seconds while two builds ran at full CPU.
**Root cause:** The agents did not know someone was using the machine.
**Fix:** A hold file. While it exists, no heavy job runs. A wrapper waits for the hold to clear and pauses its own process group when it appears. Create the group explicitly. Stop only your own process, never a broad kill by name.
**How to verify:** Create the hold and watch the load.
**Applies to:** any shared machine.

### A fixed lane count; integration is the bottleneck
**Symptom:** About 400 drafts a day waited for someone to wire them in. Hundreds of review outputs were read by no merge script.
**Root cause:** Generation is cheap. Wiring, validating and testing need the director and the test slot. A review whose output no merge script reads is waste; a validator that treats "nothing to fix" as "malformed" turns good tasks into failures; reviewers differ five to ten times in strictness, so a pass rate shows the reviewer, not the author.
**Fix:** Set a lane count and treat "all lanes busy" as normal. Before adding a review stage, check which file the merge script reads. Make validators tell no content from bad format. Run one review per class and sample the rest at a fixed rate. Batch small tasks. Let idle sessions integrate offline, with a check script.
**How to verify:** Count drafts waiting and drafts merged per day.
**Applies to:** any project where agents generate more than can be reviewed.

### Unattended runs
**Symptom:** A queue run was interrupted for hours and left nothing on disk. Headless sessions had no shell and no network, and sub-agents they started waited forever on a web fetch.
**Root cause:** A run can stop at any time. Pipeline sessions are locked down by design.
**Fix:** On the first pass, write the complete deliverable and a summary with open sections, then refine. The summary must say honestly what is not done, since a queue treats its existence as completion. Put anything that needs a shell or the web in a step outside the pipeline, scheduled up front. Set timeouts and watch the error rate.
**How to verify:** Kill a run mid-way; the output must still be useful.
**Applies to:** any unattended agent run.

### Multiple writers on one map
**Symptom:** A second session's hand-over changed pixels and records inside the first session's protected area. An outsourced box exported from an old base brought a fixed defect back when pasted.
**Root cause:** The units of protection differed (hexes and tile cells), and the base had moved.
**Fix:** One writer at a time. The writer hands over the set, its hash and a changed mask. The owner gates byte-equality on their area. Re-export outsourced boxes from the current base before each round, and check whether a "failed" fix is simply in the old data.
**How to verify:** The owner's byte-equality check.
**Applies to:** any shared binary asset.

---

## Keeping the lessons

### A library you read before you start
**Symptom:** A card pipeline produced double-size images after the correct size had been written down weeks before.
**Root cause:** Nobody searched the notes before generating.
**Fix:** The moment a root cause, trick or decision is found, add an entry with: symptom, root cause, fix, how to verify, scope (this game, this engine, or everyone), and the source file. New sessions read the library first. Before producing any asset, search it for the format and size. Record that you did not know the cause ("cause not found") instead of inventing one.
**How to verify:** A new agent briefed with the library avoids a known trap.
**Applies to:** any project.

### Never let a claim stand
**Symptom:** A fix that "failed" had worked on an old export; a proxy that said "4" gave "5/17/40" in the real build; a cause drawn from one diff was wrong; a count of 0 had meant "never ran".
**Root cause:** Nobody tested the claim.
**Fix:** Every claim needs a check you can rerun. Change one factor at a time; bisect. Re-check a root cause drawn from one diff before acting. Use fast proxies to narrow the search and accept on the full build. Re-measure on the files that ship. Before building on a measurement, confirm with two or three frames (one with the feature, one without) that it is what the game shows.
**How to verify:** For each claim in a report, find the command that confirms it.
**Applies to:** any software project.

### Check a headless worker is still alive 20 seconds after launch
**Symptom:** Two of four parallel headless worker jobs exited in their first second with an unsupported-model error while the launcher printed "started" and wrote a PID file, leaving the orchestrator waiting for a dead task.
**Root cause:** Headless CLI runners fail fast and silently on invalid model flags, auth expiration, or sandbox errors after the launcher detaches.
**Fix:** After launching any background agent job, wait ~20 seconds and verify `ps -p <pid>` is still running before registering it in the active queue or reporting it as started. If dead, read `run.log` immediately.
**How to verify:** Intentionally launch a dry-run with an invalid model name; the launcher wrapper flags failure within 25 seconds instead of registering a ghost job.
**Applies to:** any headless agent runner.

### Never delete a shared intermediate folder without checking downstream sessions
**Symptom:** Archiving an 18 GB intermediate directory broke a parallel map-assembly session whose replay script read directly from that directory.
**Root cause:** Parallel sessions referenced a sibling session's working outputs by path without copying or pinning them.
**Fix:** Before deleting any working directory, grep all active task folders and logs by directory name and basename (`rg -F`). Downstream consumers must clone (`cp -c` on APFS) or copy pinned inputs into their own input directory rather than reading another session's mutable workspace.
**How to verify:** Every worker brief and delivery note requires copying pinned inputs into the consumer's local input folder.
**Applies to:** multi-session builds on one machine.

## Drop-in templates and skill

Reusable starter files for adopting this workflow live in [`templates/`](../../templates/README.md) (`01-feasibility-study.md` through `07-release-checklist.md`), [`AGENTS.md`](../../AGENTS.md), and the portable Agent Skill [`skills/total-war-mod-engineering/SKILL.md`](../../skills/total-war-mod-engineering/SKILL.md).

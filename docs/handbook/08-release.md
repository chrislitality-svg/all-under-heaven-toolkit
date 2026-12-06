# 08. Releasing a Free Mod

Releasing a mod is where small mistakes become public. A debug log path ships to every player. A fix that passed testing never reaches the release pack. An installer stops halfway and leaves a mixed game folder. This chapter covers the engineering side of shipping a free Total War mod: how to freeze a version, how to keep test builds and public builds apart, how to structure an installer kit, how to collect logs from testers, how to handle licences, and how to use the Steam Workshop. It has no store or business content.

The shared theme is "release is a different build". The files players get are not the files you tested unless you prove they are. Everything below is a way to prove it, or to fail loudly.

## Rules of thumb

- Freeze inputs by hash. Release from a manifest, not from a folder.
- Hash files as shipped, after every release-time transform.
- Public builds differ from test builds on purpose. Test the public one.
- Every fix gets a unique marker string. Grep the release pack for each marker.
- An installer must be able to fail halfway without leaving a mixed folder.
- Never overwrite a file you do not recognise.
- State known limits in the release notes. Write only what you saw in game.
- Check the licence of everything you ported, copied or bundled. Never ship vanilla files in a source repository.

---

## Part 1. Versions, freezing and drafts

### Freeze a version by manifest and pin

**Symptom.** On release day a test file, a staging path or an unreviewed change slipped in.

**Root cause.** The release was assembled from "whatever is in the folder".

**Fix.** A manifest has one line per file: kind, name, source, SHA-256. A pin script records the hashes. The release script refuses to run if any line is unpinned, points to a dry-run or staging path, carries a "to be decided" marker, or if free disk is below the need. It writes a ready file holding the archive hash and size. Do not put notes on a manifest line (a trailing comment was once parsed as the hash). Check with `awk '{print NF}'` that each line has the expected number of fields.

**How to verify.** Change one source byte after pinning. The release script must stop.

**Applies to.** Any mod.

### Keep volatile content out of the release schedule

**Symptom.** Event text batches kept changing, and unreviewed events blocked the large build.

**Root cause.** Content with a fast cycle sat in the same chain as the slow, risky build.

**Fix.** Put events in their own pack with their own build step. Every large build reads a frozen copy of the event set. The frozen copy is refreshed only when a batch passes its own checks. Pending events never enter the main chain and never block a gate. Treat any freeze date as a decision of the project owner, and write it down when it changes.

**How to verify.** The pinned copy matches the source it was taken from. Without the pin variable, output is byte-identical to the previous build.

**Applies to.** Any mod with fast-changing content.

### Draft first, publish second

**Symptom (risk).** A public release cannot be taken back.

**Fix.** Finish the build, the checks and a clean install locally. Then create a draft release, review it in the web page, and only then publish. Wait for an explicit go at each of these steps. Conditional features in the notes carry a "to be decided" marker and each one is decided before publishing. Upload the archive you actually tested (an archive in the output folder was once repacked by someone else and was not used).

**How to verify.** The hosting service's digest of the uploaded asset equals the local SHA-256. The ready file records the approval.

**Applies to.** Any mod.

### Do not let a "to verify" marker ship

**Symptom.** 319 lines still marked "to verify" from the research stage shipped in several versions.

**Root cause.** Nothing scanned the release for placeholder markers.

**Fix.** Add a release gate that scans text for placeholder markers and fails on any. The same idea works for "TODO", test names and debug labels.

**How to verify.** Put one marker in a text file on purpose. The gate must fail.

**Applies to.** Any mod.

---

## Part 2. Public builds versus test builds

### Public builds carry no test switches, debug logs or personal paths

**Symptom.** Test packs held log paths with the developer's home folder, logging switches and probe code. Some would have written log files on every player's machine.

**Root cause.** Developer builds log to local paths for convenience, and nothing removed them.

**Fix.** Compile or assemble a public variant separately. A scripted release step rewrites every log target to `nil` (not just removing the user path: a path replaced by an environment lookup with a fallback still opens a file). It also strips test hooks, reserved-range test rows and probe packs. Then a scan checks the packs for personal paths and test strings. Run the scan on the final folder and again on the final split archives, because the archives can differ from the outer packs.

```python
# the scanner finds by pattern, not by one known string
PATTERNS = [r"io\.open\(", r"/Users/", r"\$HOME", r"<ROOT>", r"MYMOD_.*TEST"]
```

**How to verify.** The gate prints a clean line on the final folder. Scripted test rows (a reserved key range) show zero matches in the shipped pack.

**Applies to.** Any mod with logging and a release step.

### A scanner that looks for one spelling will miss the next one

**Symptom.** The scan reported five failures. Two were real: log functions added late by different contributors wrote a log file in the game folder because the public build never set the variable they read. Three were false alarms.

**Root cause.** The clean-up step replaced fixed strings. Newly written code used new spellings. After a new base pack was dropped in, the clean-up step was not re-run.

**Fix.** Scan by pattern, not by fixed string. Keep an allow-list in the kit with one reason per line. Fix real hits at their source, or have the owner waive them explicitly (and label the waiver). Prefer one central logging function that the release build disables, and tell every contributor and every AI helper not to open files themselves.

**How to verify.** With no allow-list the scan fails; with it, it passes; the waived lines are labelled.

**Applies to.** Any project with several code sources.

### A fix that passes tests but is not in the release chain

**Symptom.** Testers reported that a fix was missing. It had been built and tested, but only through a test script's own switch. The content chain and the release front-end pack never ran it. In another case a fix was in an earlier build but a later base pack did not include its step.

**Root cause.** "Tested" and "shipped" ran through different chains. Nothing checked.

**Fix.** Give every UI or script fix a unique, ASCII marker string. Keep the list of markers that must ship. Before calling a release ready, search each release pack for each marker. For every tested change, write down which chain and which pack carries it.

```bash
grep -ac 'mymod_fix_marker_01' release/packs/zz_example_east.pack   # must be >= 1
```

**How to verify.** The count is at least one for every marker, in the packs listed in the manifest.

**Applies to.** Any mod built from re-runnable steps on moving base packs.

### Hash the files as shipped

See chapter 6. If the release step changes a file after testing, a patch kit must compare against the shipped hash, not the tested hash. Otherwise players with the real files are told "not the expected file". The kit builder should run the same release step before hashing.

---

## Part 3. Pack layers and installer kits

### Name and layer packs by load order

**Symptom.** Packs overwrote each other. Players wanted to try only some changes.

**Root cause.** Pack names decide load order, and tests need to prove layers separately.

**Fix.** Use a base pack, a data pack, a map and terrain pack, and override packs, with names that sort in that order. Anything that affects every campaign goes in its own pack. Keep a one-click revert. Test with only the base layer first, then add one layer at a time. See also the chapter 6 rule: one path lives in one pack, and `tools/pack_type_gate.py` checks the pack type of every pack in a folder.

**How to verify.** The base alone runs. Each added layer runs.

**Applies to.** All Total War titles.

### Install into a separate folder, or journal every change

**Symptom.** Players need to install and remove safely without damaging their own game files, settings or saves.

**Fix.** Prefer an install location that does not touch the player's game folder or platform library folders. Where the mod must write into the game folder, make an installer that:

- Writes new files as `<name>.tmp`, verifies the hash, and only then moves the file into place.
- Checks free space before copying.
- Writes recovery files and verifies them before moving anything live. Journals every move (a rollback file) and undoes it in reverse on failure.
- Refuses to replace a file whose hash it does not recognise.
- Writes its install record only after everything verified.
- Prints the success marker as the very last line, so a tester's checklist ("last line says INSTALLED") is reliable.
- Keeps a settings file's original encoding and byte-order mark (UTF-8 with or without BOM, UTF-16), writes a temp sibling and replaces it, and does not touch it if nothing changes.
- Treats optional steps as optional. One player had set a settings file read-only to lock their graphics choice. The optional step threw an error and the whole install rolled back. Probe first (read-only flag, open for write, create and delete a temp file in the folder). On any failure leave the file alone, say why, and tell the player how to do it by hand.

**How to verify.** Run installers in a fake game folder with scripted scenarios: clean install, upgrade, foreign same-name file, disk full, half-finished copy, read-only settings file, interrupted run. Check that the game folder, record and settings are byte-identical after each failure. Finally test on the real target system.

**Applies to.** Any mod that ships an installer.

### The "known files" list must come from everything ever shipped

**Symptom.** A tester upgrading from the previous release saw "unrecognised file left alone" and the installer stopped.

**Root cause.** The installer refuses to replace a same-name file whose hash is not on its known list. The kit builder had copied a hand-kept list that never received the hash of the pack we had shipped.

**Fix.** Generate the list from the union of every manifest, kit, group set, hotfix archive and test payload ever handed out. The kit chain fails if its copy differs. Regenerate at every build. Never keep it by hand.

**How to verify.** Classify each shipped set with the installer's own rule: zero unknown. Remove one row on purpose: exactly one unknown. Then install over the previous release on a real machine.

**Applies to.** Any installer that protects against unknown files.

### Upgrades, rollbacks and "turn the mod off"

**Symptom.** An upgrade kept packs the new version no longer ships. An old uninstaller run after a new install left a mixed tree. A patch kit could revert to the old version but players could not switch the whole mod off, so old packs were still loaded.

**Fix.**

- An upgrade removes packs the new version dropped.
- The new install moves the old version's backups into its own snapshot, so an old uninstaller refuses to run instead of mixing versions.
- Write the rollback record only after the files are actually restored, and check ownership and backups for all files before changing any.
- Provide an entry that turns the whole mod off and on: move recognised files to a separate folder on the same disk, record names and hashes first, refuse if two same-name files exist, refuse while the game runs, and hold one lock across windows.
- Regenerate the kit checksum list at freeze and verify the assembled kit.
- When a patch kit is turned into a standalone full version, fill in inherited files from the real shipped packs. A first-time player has no older install record to read paths from.

**How to verify.** Scripted scenarios in a fake game folder: upgrade from each older version, switch off and on, switch off twice, a crash in the middle, then restore. Your save files, other mods and unknown same-name files must stay byte-identical.

**Applies to.** Mods distributed as patch kits.

### Split large archives and write instructions to match

**Symptom (risk).** The archive was over 2 GiB, which many tools and hosts handle badly.

**Fix.** Split voice, music and movie packs into a second part. The main folder carries a note about it. The installer looks beside the main folder and in the downloads folder, checks hashes, and refuses to install when part two is missing, telling the player where to get it. Use UTF-8 file names in the archive. Compress the transfer archive (packs shrink). On tight disks, cut volumes from the tail of the archive and truncate the archive after each cut, so the peak is one extra volume. Confirm with a real extract-and-install on a stand-in package with a lowered size limit.

**How to verify.** Extract the final volumes and compare each member hash with the manifest.

**Applies to.** Any mod with large assets.

### Windows script gate

**Symptom.** Kits reached players with scripts that the default Windows PowerShell 5.1 could not run (PowerShell 7-only syntax; non-ASCII text without a byte-order mark read as ANSI).

**Root cause.** Developers checked with PowerShell 7, which parses newer syntax happily.

**Fix.** Gate every kit. Parse every script with zero errors. Scan the syntax tree (not a text search) for ternaries, `&&` and `||`, null-coalescing operators and PS7-only cmdlets. Require a byte-order mark on any non-ASCII script. Require batch files to be ASCII with CRLF line endings. Handle three runtime traps. `Tee-Object` writes UTF-16 in 5.1. In "Stop" error mode, a child process writing one line to stderr throws. Put non-ASCII file names inside PowerShell, not in batch files.

**How to verify.** Run the gate against fixtures with one violation each, plus a negative control with the same syntax in strings and comments (it must pass).

**Applies to.** Any mod that ships PowerShell.

### Rebuild a kit with one command

**Symptom.** Late in the day a new pack had to go in. Hand-editing manifests, re-running gates and re-staging the Workshop folder was error-prone.

**Fix.** One script takes the new pack, copies the base manifest changing only that line (verifying names and order are unchanged), runs the full kit build with all gates, stages the Workshop item, and rebuilds test archives. Each step stops on failure. The last line says done or names the failed gate. Rebuild with the same chain you shipped with; a different template chain once dropped an intro movie.

**How to verify.** Rehearse with a stand-in pack from start to end.

**Applies to.** Any mod release process.

---

## Part 4. Testers and logs

### A tester kit has three entry points

**Symptom.** Testers do not read long instructions, files exceed upload limits, and failures arrive without logs.

**Fix.** One complete archive, split into volumes under the host's size limit (also give a merge helper), plus three double-click scripts: start the game with the mod, remove the mod and restore, and collect logs. Add a one-page "read me first". Run the release scan again on the final folder, with extra greps for scripts, personal paths and key-like strings.

The collect-logs script bundles only named text files (the mod's log, the game's script log, the recent crash report and the install record) and no passwords, login files or links. Test it with such files as negative controls. Record wall-clock times in all logs, because evidence is lost when a queue resumes.

**How to verify.** Rehearse the full chain with a draft pack list: the static check, the pack type gate, the siege-route gate, the log scan and the security scan all pass. Extract the archive and compare hashes with the manifest.

**Applies to.** Any private beta.

### Do not record a limited beta as a public pass

**Symptom.** A 61-item public result applied to a limited beta would have made testers wait for per-town testing. Editing the total to "pass" would hide what was not covered.

**Fix.** Keep a separate record for the limited beta (for example 38 packs, same-version campaign save and load, two sieges, one field battle). Keep the old review and its original verdict. Mark deferred coverage as deferred. Describe only measured results in public text, and only after a real-machine pass.

**Applies to.** Any project with both a beta and a public release.

---

## Part 5. Notes, changelogs and public text

### Release notes state known limits

**Symptom.** Players could not see 2D portraits, old saves failed after region renumbering, and late saves occasionally crashed.

**Fix.** Write a "known limits" list and keep it current. Include recommended settings (for example set portrait quality to 2D), that old saves are invalid after a world rebuild or renumbering, and "if load crashes, load again". Tick the list off in the release checklist. Repeat it in the readme, the install note and the FAQ.

**How to verify.** A new reader finds the limit without searching.

**Applies to.** Any mod.

### Public text describes only what was verified in game

**Symptom.** Claims on a page came from a table row, not from the game. Images displayed as broken for a visitor because a missing-image page had been cached for a year.

**Fix.** Look at a frame before you write a player-facing claim. Do not put timing words ("tonight", "this week") in places where they will go stale. Search the whole site for such phrases before calling an update done. Upload images with versioned names so a cached 404 cannot hide them. Keep a data page's inputs local and publish only summaries. Host external libraries yourself and respect reduced-motion settings.

**Applies to.** Any mod with a public page.

---

## Part 6. Licences and open sourcing

### Choose licences per kind of content

**Symptom.** A "free, open, but not for sale" policy was first met with a permissive code licence, which allows selling.

**Fix.** Use a noncommercial licence for code and tools. Use a separate content licence (for example a Creative Commons noncommercial share-alike one) for text, art and voice. Third-party music, fonts and speech models keep their own licences, with a credit in the readme and credits file. Be honest about the term: source-available is not the same as "open source" by the standard definition. Say "free; any selling, paid download or paid bundling is forbidden" in every readme, FAQ and release note. Keep the full official licence text in the repository.

**How to verify.** The licence files are the official texts.

**Applies to.** Any free mod.

### Check the licence of everything you ported

**Symptom.** Before publishing a toolchain under a permissive licence we found that several modules were Python ports of exporters from another toolkit with a noncommercial share-alike licence.

**Root cause.** A port is a derived work. The whole project must follow the upstream terms.

**Fix.** Before open-sourcing, search for words such as "ported" and "port of" and for every source name, and read each upstream licence. Apply the stricter licence to the derived parts and list the derived files in a NOTICE file. Tools that you only call from outside (for example the pack tool, under a permissive licence) are not affected.

**How to verify.** NOTICE names every derived file and its source.

**Applies to.** Any open-sourced mod tool.

### Do not publish vanilla files; ship scripts that rebuild them (and credit what you learned from)

**Symptom.** Publishing source raised the question of the publisher's files.

**Root cause.** The rights belong to the game's publisher and porting studio.

**Fix.** Processed start data, patched vanilla scripts, extracted sound banks and mapping data ship inside the mod package. The source repository holds none of them. It holds the scripts that rebuild them from the player's own copy of the game. Remove local paths, keys, user names, test logs and debug switches. Credit inspirations, write your own code and text, and learn formats from public documents rather than copying other mods' files. If a tool's terms forbid redistributing its output, do not publish its output. Rename any modified open-licence font if its licence reserves the name, and ship the licence text. Play the public build in a clean install for at least 15 minutes.

**How to verify.** A file listing before release shows no pack, art, audio or game file. A secrets scanner over the tree and the history is clean.

**Applies to.** All Total War titles.

### Open-sourcing the repository

**Fix.**

- Start the public repository with a fresh history. An old private backup holds internal notes.
- Before the first commit, check `git config user.email`, so you do not publish an address you did not mean to.
- Use the checksum lists beside each step as a ready-made dependency list. Take the union of the latest lists, exclude big binary data, then close over imports with a script. That yielded the minimal runnable set of source files.
- Replace absolute paths with paths resolved from the file's own location, plus an environment variable that overrides the project root.
- Pinned files are read-only, so make files writable before rewriting them after copying.
- Run the test suite and a secrets scanner over the tree and the history. Check that no personal path remains and that the largest file is sensible.

**Applies to.** Any mod toolchain going public.

---

## Part 7. The Steam Workshop

### What the Workshop accepts

**Symptom.** A mod made of dozens of packs plus an installer does not fit the game launcher's one-pack upload.

**Root cause.** The launcher's own uploader takes one Mod-type pack per item. The Workshop service itself does not care about file types. A command-line uploader treats a whole folder as one item.

**Fix.** The item content can be the full kit that already passed the gates. A staging script copies it with file-system clones, checks every file against the kit hash list, and refuses extra files. The page tells players: subscribe, then run the installer; run the off script before unsubscribing; plan about twice the disk space. The installer must read from its own folder, so it works from the Workshop content folder.

Two rules for the item definition file apply to every Workshop upload. First upload: `publishedfileid` 0, with visibility private. Later updates: do not write visibility (that would make a public item private again), and do not write a description if the page is edited by hand (it would be overwritten).

**How to verify.** The staging script prints a count of files and packs. Before going public, subscribe to the private item on a real machine, install from the Workshop folder, and confirm the launcher did not copy the packs into the game folder by itself.

**Applies to.** All Total War titles for the content layout; the definition-file rules apply to any Steam Workshop upload.

---

## A release checklist

1. Manifest pinned, all hashes verified, no placeholder markers.
2. Public build: log targets nil, test hooks removed, scan clean on the final archive.
3. Marker grep passes for every fix that must ship.
4. Pack type, load order and path-overlap gates pass.
5. Installer scenarios pass in a fake folder, then on a real machine.
6. Script gates pass for the player's default shell.
7. Known limits written. Only verified claims in public text.
8. Licences, credits and NOTICE checked. No vanilla files in the repository.
9. Draft release reviewed. Uploaded digest equals local hash.
10. Test-environment files restored and old holds removed from the queue.

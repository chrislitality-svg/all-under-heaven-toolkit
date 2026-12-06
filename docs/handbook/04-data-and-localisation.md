# 04. Data, Packs and Localisation

This chapter covers everything between your source files and the text on the player's screen: database tables, pack files, load order, the generated start file, localisation files, fonts, and translation with the help of language models. Most failures here are silent too. A table row loses to another row and nothing says so. A character is missing from the font and simply vanishes from the screen. A bad faction key in one table crashes the start-file builder several seconds later, on another thread, and looks like a race.

Everything was verified on Total War: ATTILA, mostly on the macOS port, with Windows checks where stated. Titles on the same engine family (Rome II, Thrones of Britannia, Warhammer, Three Kingdoms) use the same pack and table ideas, but load-order details may differ. Probe before you rely on them.

## Rules of thumb

- One file path lives in exactly one pack. Never let two packs define the same path.
- Name your files on purpose. Load order follows file names, not your intentions.
- Each build step only adds files with its own names, and takes a pack in and gives a pack out.
- Every foreign key (faction, region, unit) is checked against the real tables before packaging.
- The text you read in a CSV is not the text the game shows. Read the shipped pack.
- Every character that reaches the screen must exist in every shipped font. Check on each build.
- Change the layout when text gets longer. Do not shrink the font.
- A model draft is only a draft. Every batch passes scripted checks, then a human read.

---

## 1. Pack type and where packs are loaded

**Symptom.** A rebuilt pack placed in the mods folder had no effect: no log line, no change. Another run stopped on a launcher window and a dialog. In a third case a loose start file overrode a pack that was supposed to win.

**Root cause.** On the macOS port, the isolated mods directory reads only packs of type "Movie" (type 4 in the pack header). The pack tool defaulted to type 0. Type 0 packs were ignored or raised a dialog. Type 3 ("Mod") packs were opened, but a loose start file took priority over them.

**Fix.** Build every test and release pack with type 4 and a lower-case file name. When repacking, keep the source pack's type. Before install, check that header bytes 4 to 7 equal `04 00 00 00` and refuse otherwise.

**How to verify.** `xxd -s 4 -l 4 -p file.pack`. Put a recognisable change in the pack (we added 1,000 to the starting treasury) and look for it in game. List open files of the process and check the pack is there.

**Applies to.** Verified on ATTILA (macOS port). We did not verify Windows priorities in this respect, so check your target platform before choosing the type.

---

## 2. One path per pack, and load order follows names

**Symptom.** A map-art pack overrode a texture from another pack. A table pack that sorted after the renamed-map pack replaced our rows with vanilla ones, so the world scaled wrongly and flooded. Fog flipped between runs.

**Root cause.** Packs load in an order set by file name (on the port it behaved like a hash, not plain alphabetical). When two packs hold the same path, you cannot control who wins.

**Fix.**
- Each path goes in one pack. We made every UI screen its own pack and checked that all of them shared zero paths.
- Override packs get names that sort after the base packs (`zz_<mod>_x_...`, `zz_<mod>_y_...`).
- Never add a path to a second pack "just to be safe".

**How to verify.** Script: list every path of every shipped pack and fail on any duplicate.

**Applies to.** All Total War titles of this generation.

---

## 3. Which duplicate wins: database rows and loc keys

**Symptom.** Three text-fix files, deliberately named to sort last, changed nothing. The game still showed the old sentences. Later, a "retired" art-set row written in a fragment named `zzzz_...` was ignored, and the start-file builder re-assigned eight characters to exactly those sets.

**Root cause.** Two different rules were in play, and we assumed the wrong one at first.
- Between packs, a later pack wins for a path.
- Inside one pack, for a **duplicate key** (a database row key or a loc key), the **first** definition wins, in file-name order. This is the old Total War habit of prefixing override files with `!`.
- Offline tools often use the opposite rule ("later wins"). An offline PASS therefore proves nothing about the shipped result.
- Not settled: whether name order also decides between a mod pack and the vanilla data pack. One in-game override (a camera limit) worked even though the vanilla fragment sorted differently. Treat that case as unproven.

**Fix.**
- A file that must override rows or text gets a name that sorts before every competitor: `_!a_...`, `_!b_...`. In the pack index, put it first among its folder's entries. A new loc file must sit at its case-insensitive name position, not next to its source.
- Never rely on `zz` to win.
- One shared helper for every merge and gate in your tooling, implementing first-wins.
- After building, list every key defined in more than one fragment and the winner. Any intended override that loses is a bug. A loc "winner check" reads the final displayed line per key.

**How to verify.** Screenshot of the exact UI element for one overridden key. Then run the winner check across the pack set.

**Applies to.** Verified on ATTILA (macOS port; Windows not tested). Common Total War practice suggests the same in sibling titles.

---

## 4. Database tables: packs add rows, they do not delete them

**Symptom.** We wanted to move one faction to another tab. Adding a row did nothing. Deleting a row by index in a patch failed silently.

**Root cause.** A database table in a pack only appends rows to the vanilla table.

**Fix.** To change vanilla behaviour, override the whole table file (we did so for the faction-to-group junction table, 127 rows). To delete, replace the table. A new `campaigns` row does not add a campaign card. We replaced the main campaign entry and, later, renamed its map.

**How to verify.** Check the tab or menu in game.

**Applies to.** All Total War titles with this pack format.

---

## 5. Foreign-key gates: unknown faction keys crash the start-file builder

**Symptom.** Generating the start file crashed within seconds, on a worker thread. The same content sometimes passed, sometimes crashed, like a race. Early suspects were thread timing, file count and table version. None was right.

**Root cause.** In a building-variants table with 584 rows, 166 rows named faction keys that exist in no faction table (for example `att_fact_kidara` where the real key is `kidarites`). The engine crashes on the unknown key later, in another thread.

**Fix.**
- Every integration step runs a foreign-key gate over its new rows: faction, region, unit, building, tech keys must exist in vanilla or in your own tables. Unknown means FAIL.
- When you scan binary table files for strings, read them by their 2-byte length prefix. A regex over raw bytes swallows the next field's length byte (fake keys such as `..._saxones1`).
- Find a crash like this by bisection: drop half the rows, re-process, repeat.

**How to verify.** The fixed table processes alone cleanly. A count of unknown keys is zero. Compare a scan with the old and new method against all 140 vanilla keys.

**Applies to.** All titles where tables reference faction keys.

---

## 6. Integration steps: pack in, pack out, only your own files

**Symptom.** A rebuild duplicated an event block or overwrote another step's file. A change of input folder in one script left three others reading old data, and the chain stopped on 190 "no faction" errors.

**Root cause.** Several steps edited shared files, and configuration was read in many places.

**Fix.**
- Each step reads a pack and writes a pack. It may add or change only files that carry its own name prefix. A checker diffs input and output and fails on any other change (added, changed, deleted counts reported).
- Edits inside shared scripts are made between BEGIN/END markers and replaced as a whole, so a rerun gives an empty diff.
- Every build feature sits behind a switch. With it off, the output must be byte-identical.
- When you add an environment variable (for example a pinned event set), grep the directory name across all build scripts and change every reader.
- Never edit an input that is pinned by hash. Make a new file name.
- Reserve id ranges for your mod (faction ids, character ids, unit ids, names, event rows, art sets). Scan vanilla for free ranges first. A custom unit index must be found by searching for an empty 16-bit block. "Largest plus one" overflowed.
- For a key that exists in two table fragments, the first one wins and the other row is dropped. Two units lost their rows that way. Check the new key range against all packs before renumbering.

**How to verify.** Run each step twice and diff. Run the checker on every output. Count rows, not just files.

**Applies to.** Any mod with a scripted build.

---

## 7. The generated start file: process once, then gate it

**Symptom.** A second call to the start-file processor poisoned the user script backup and the game exited by itself. The processed file lacked data that existed in its source.

**Root cause.** The game builds the start file from your tables in a processing run. It can only be run once per build, and the run can rewrite parts you did not intend to change. In one case the processed file lost all path-finding nodes for the added region range, even though the data table had them. Games loaded fine, but saves made later crashed on load (an AI structure referred to a "no node" marker).

**Fix.**
- Run the processor once per build. To retry, cancel first. Unattended runs need three console commands (process the campaign start position, process the AI map data, quit afterwards). Delete the temporary script and its backup afterwards.
- After processing, diff the produced file against the sources: path-finding nodes per region, ports with a valid sea hex, slot order. Write a gate for each class of loss you meet.
- Ports whose water cell sits in an impassable sea area get no path node. The AI then records a "none" marker. Remove such cells or make the sea passable.
- If you clear a building from a settlement row, shift the rest left. A hole before a built slot shows a locked "+" button before finished buildings.
- Province fertility in the start file is the sum of the regions' base values. Farm output scales with that level, without a cap. A province with two big cities can multiply food. Keep to vanilla's rule of one region per province with a value from 1 to 5, and the rest 0.
- A character's age is current year minus birth year, computed live. If you shift the start year, shift every stored date as well.

**How to verify.** Gate scripts compare processed output with source tables. A cold-start play of five turns, a save, a quit, a load.

**Applies to.** ATTILA for the specifics. The principle (generated files can lose data, so gate them) applies to every title with a processing step.

---

## 8. Renaming and hard-coded names

**Symptom.** After renaming the campaign map, opening custom battle crashed within seconds. The map name was missing from a table we had replaced.

**Root cause.** The executable contains the original map name as a default and looks it up in a table. Our rename removed that row.

**Fix.** Add the original row back under a new file name in its own pack, with an unused index and the custom-battle flag off. Leave your own row alone. General rule: before renaming anything the engine knows, search the executable for the original name string. Data cannot change a name that is in code. Also list everything indexed by the old map name (start file strings, playable-area rows, audio file names, battle data).

**How to verify.** Open custom battle, wait two minutes, check for new crash reports. Compare against a control build without the fix.

**Applies to.** ATTILA. The "search the binary" advice applies to any rename.

---

## 9. Tables that copy ids also need their loc

**Symptom.** Three agent types had no name on the recruitment panel.

**Root cause.** A build step copied rows of an overrides table with new ids. The display name lives in a loc key that ends in that id. The copy did not create the new keys.

**Fix.** For every table whose loc keys include a row id or key, the copy step must create the new loc keys too, then check that every new id has text.

**How to verify.** Search the shipped packs for each new key.

**Applies to.** All titles.

---

## 10. Loc files: format, override and language

**Symptom.** A probe changed "End Turn" to Chinese and nothing happened. We suspected the language setting.

**Root cause.** The button has no label. Its text is a tooltip under a different key than the one we changed. The language was not the problem. Our `.loc` files override vanilla keys no matter what language directory the player selected.

**Fix.**
- Find the real key by searching the vanilla loc for the English text you see on screen, then write the probe.
- Translate vanilla UI by shipping your own loc. The player needs no third-party language pack.
- Ability and formation names share a key with their description: `unit_abilities_tooltip_text_<key>` as "Name || description" (a space before the bars). The label over a unit while it changes formation is a different key, per phase id, which may differ from the ability key.
- Key prefixes are fixed by the engine (campaign descriptions, technology names and so on). Copy an existing vanilla key's shape.
- Keep loc moderate in size. Our start-file processing crashed once with the main pack's loc at about 56,000 lines, and passed at 55,900. A later test showed the "file count" cause we first believed was wrong, so the real limit is unclear. Do not rely on it. Test when you grow.

**How to verify.** Hover or open the exact component and read the text in game.

**Applies to.** ATTILA (override verified on macOS and Windows). Other titles: probe.

---

## 11. Third-party language and font packs fight yours

**Symptom.** After switching to our own fonts, the frames did not change at all, pixel for pixel. One character always rendered wrong.

**Root cause.** A community translation pack still installed in the dev launcher carried all 31 font files with the same names and sorted ahead of ours. It also defined 10,793 of the same loc keys. The bad glyph was in its font.

**Fix.**
- Ship your own text and fonts, and exclude other language packs from installers and test setups.
- Before judging fonts or text from a screenshot, work out which pack the characters came from: render the same glyph from each pack's file and compare.
- Take screenshots without third-party packs loaded.

**How to verify.** A/B screenshots with and without the foreign pack.

**Applies to.** All titles with community language packs.

---

## 12. Fonts: missing glyphs vanish

**Symptom.** A place name lost one character ("X Y" shows as "X"). Some characters appear as boxes. Minus signs disappeared, so "-10%" read as "10%" and penalties looked like bonuses. Korean and Japanese subtitle lines showed nothing.

**Root cause.** The UI uses bitmap fonts (CUF). Each file has a glyph index per code point, and the value 65535 means "missing". The engine skips a missing glyph without a box in some places. The shipped CJK font lacked the Unicode minus (U+2212), kana, hangul and some rare characters.

**Fix.**
- A build-time check lists every character in every shipped loc that has no glyph. It must read **all** font files (we have 31), not one, and run on every text step.
- Use ASCII hyphen-minus for negative numbers. Check generated text for other non-ASCII symbols (dashes, primes, middle dots).
- When a rare character is missing, use the in-game name or a common character with a source. A rare character in a period source is a red flag. Do not invent glyphs.
- If you generate fonts: take only the file name, header metrics and code-point set from the template and draw every glyph from an open font with a licence that allows it. Converted fonts under the SIL Open Font License must not use reserved names. Credit the source and ship the licence.
- Small sizes can ruin thin strokes (left-hand radicals in Chinese). Check common characters at each size on screen.
- Text size and colour for many screens come from a font category file, not the layout. The category colour overrides the layout colour (we got black text on a dark panel).

**How to verify.** Missing-glyph count is zero for every font. New rare characters are looked at in game.

**Applies to.** All Total War titles with bitmap fonts.

---

## 13. Text overflow: change the layout, not the font size

**Symptom.** After a wider font, event pop-up subtitles ran past their frame, and a list of events with three to five lines overflowed into neighbouring rows.

**Root cause.** The subtitle component grows with its text. The list rows have a fixed height and vertically centred text blocks. Wrap mode is a field in the component state. In the layout files, one state field sets alignment and another sets the wrap mode: one value wraps inside a fixed box, another lets the box grow with its text.

**Fix.** Change the two components: wrap in a fixed two-line box and re-lay the parts below, and widen and heighten the list rows. Do not touch the global font size.
- Put text limits in the validator: for us 8 Chinese characters per button and technology name, 32 English characters per button, 28 per English name, set caps for notifications and building summaries. Every limit has a machine check.
- Dialogue lines: allow the length of the longest vanilla line in the same box.
- Dilemma and event text takes no parameters. Name the place by building one event per place.

**How to verify.** Capture each queued pop-up, not only the first. A short subtitle hides the problem.

**Applies to.** All Total War titles for the method. Numbers are ours.

---

## 14. Translation pipelines with language models

**Symptom.** Drafts contained wrong terms, invented titles, researchers' commentary, unquoted commas in CSV, text from the wrong faction, and some lines too short or too long.

**Root cause.** A model does not run your validators and knows the period only roughly.

**Fix.** Treat model output as raw material.
- Every batch passes scripted checks before merge: keys match the export, columns count is right, fonts cover every character, a banned-word regex, length limits, faction-specific place names in shared text. Failed rows are dropped, not patched by hand.
- Merge step (re-runnable, a few seconds): collect batches, normalise untranslatable rows back to the source text, re-check, apply reviewer fixes (each re-checked), skip lines equal to the source, remove keys your own packs already define, run the terminology scan, write one pack with one file.
- Build text from the **shipped** state. Read the latest pack for the displayed name of each key before writing copy. Plans and design documents kept earlier names.
- Order of builds: generate the merged translation table first, build content from it, then rerun the merge to avoid keys the content pack writes.
- When the source text changes, list the affected keys and retranslate those. Do not trust two drafts to stay in step.
- A model's CSV may have rows with the wrong number of columns. Rebuild them from the known column count in the collector. Keep keys unique and ASCII.
- Count lengths with a regex, not by eye. A review pass counted 13 characters in a line that had 11. To find a column, write "any number of allowed characters, then one disallowed character". Test a query on a file known to contain a problem before you trust a zero on the final file.
- Describe effects without numbers ("saves cost"), unless you check the effect table. A description said "half" for a 10 to 20 percent effect.
- When one effect needs two cultural versions, read the pairs side by side. The second version tends to copy the first one's sentence shape.
- A model without internet marks every citation as "to verify". Mark all of them, not only the shaky ones, so the reviewer gets a firm list.
- When editing text that earlier steps changed, make the new step match the **current full text** exactly. If a row does not match, the whole step fails and writes nothing.
- When you ask a model to modify code, tell it to leave existing comments alone. One rewrote 544 lines of other-language comments. Keep only the code diff.
- Keep a version of the player text free of source notes (chapter 05).

**How to verify.** Reports from each check, then a human read of the full table, then the displayed result on screen.

**Applies to.** Any mod.

---

## 15. Terminology tables and period words

**Symptom.** "Artillery" became "cannon troops". The attribute "Authority" and the ordinary word "authority" got one translation. A random name generator produced "a name one character away from a real historical figure".

**Root cause.** Literal translation of vanilla terms. Attribute names and plain words are the same English word.

**Fix.**
- Build a master name table with fixed rules: names already shown in the UI stay, period-correct historical names where they exist, one scholarly spelling otherwise. Split a word by part of speech if needed.
- Scan for banned modern terms (no gunpowder terms in a pre-gunpowder setting) and for the game's own jargon.
- Scan attribute names case-sensitively (`\bAuthority\b`). Capitalised in the UI means the attribute. Lower-case means prose.
- Names that look like real people: drop generated names that equal or differ by one character from a real person of the same culture in the start data.
- Never show reviewer marks ("to verify") to players. Scan for them.
- Public text must carry no internal information: file paths, user names, tool or model names. Scan before release.
- Voice-over lines: keep a line table (key, speaker, situation, language, text, subtitle, reading, emotion, minimum year, source). Subtitles go in one loc file. Fix mispronunciations through a substitution table and listen to a sample.

**How to verify.** The scans produce reports (terms found, misses, conflicts). Read the short list.

**Applies to.** Any mod. The attribute case rule applies to every translation of a Total War title.

---

## 16. Chinese text specifics (and any language without spaces)

**Symptom.** Long Chinese descriptions did not wrap. A search for a place name found nothing, although 22 lines used it.

**Root cause.** The engine breaks lines at spaces. The reference community pack put a space after every CJK character, so we did the same. Searching raw bytes for a word then fails.

**Fix.** Add a space after each CJK character in the final write. For searches, parse loc into (key, text), strip spaces, search, and write back with spaces preserved. When replacing one displayed name with another, replace the spaced form.

**How to verify.** Search by key and by stripped text. The line counts match.

**Applies to.** ATTILA's Chinese text. Other titles and languages: look at one vanilla line first.

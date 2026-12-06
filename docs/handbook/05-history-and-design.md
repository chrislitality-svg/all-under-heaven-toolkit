# 05. History and Design

This chapter is about designing a mod set in a real period. The example project starts in 395 AD in East Asia and runs to about 450 AD, so the failures here are about that kind of project. The method carries over to any period. A historical mod is judged by a hostile audience: players who know the era. Anachronisms are the most visible kind of error. They are also the easiest to make, because both language models and vanilla data carry later knowledge into every draft.

The answer is process. Set a hard rule about the start year. Keep a source on every row. Scan all text and data with lists. Use AI for review, but only trust it where it can cite. And decide in advance where gameplay beats history, and write that decision down.

## Rules of thumb

- If it did not exist at the start year, it does not appear. If you cannot source it, do not build it.
- Every design row has a source column. Players never see that column.
- Do not invent names. Use a generic title when no source gives a name.
- Living people never carry posthumous names.
- Check a feature against the **start moment** of the campaign, not against the whole period.
- Scan with lists: banned words, late place names, late titles. Put the scans in the build.
- An AI reviewer is a lead generator. Only high-confidence, cited findings are acted on. Everything else is checked against the text.
- Where gameplay wins over history, label the exception and keep it small.

---

## 1. The anchor rule

**Symptom.** Mixed-period content: a desert oasis written up as a state that only existed 65 years after the start date; events inserted to give a faction something to do.

**Root cause.** Generated text and vanilla data both reflect later knowledge. Designers also stretch history to fill gaps in gameplay.

**Fix.**
- State the rule once: nothing that did not exist at the start year appears, and a feature without an anchor is not built. We shelved 16 finished event images because no source anchored the scenes.
- Every row in every design table (events, units, buildings, names, ownership) has a source column naming the work and the chapter or a short quote.
- An event, a dilemma, a mission and a region's owner must fit the start-year facts. A town that belonged to one power in the start year is shown under that power, whatever it became later.

**How to verify.** A reviewer picks rows at random and checks the source column. Build gates reject rows with an empty source.

**Applies to.** Any mod, with your own start year.

---

## 2. Conflicting sources

**Symptom.** Two histories give different names for the same ruler. The exact year a governor took a city is unknown. A date depends on a second-hand source.

**Root cause.** The sources disagree, because that is the state of the record.

**Fix.**
- Use the account closest to the start year, and write the conflict and your confidence in the design note and the event notes.
- A title is not a name (a king's title word is not his given name). A dynasty name is not a personal name.
- Where no record exists, leave the field empty or generic.
- A decision about ownership or administrative divisions that contradicts the start data is made with a source in hand, and a person decides it. Example: a province that did not exist at the start year (it was abolished and restored decades later) is renamed to the older name.

**How to verify.** Each conflict has a numbered entry in an issues list, with the choice and the source.

**Applies to.** Any mod.

---

## 3. Names that nobody recorded

**Symptom.** A queen's name was invented because the generator needed a name for every person. A sourced name for another figure was "corrected" by a model that did not know the source.

**Root cause.** Generators must fill every field. Models prefer well-known forms.

**Fix.** Use a sourced name, or a plain title ("the queen"). When a source supports a name, keep it, even if a model objects. For random generated people, remove names that equal or differ by one character from a real person of the same culture and period (a list of real people at the start year is the filter; we had 167 of them, and 54 generated names were replaced).

**How to verify.** Run the real-names filter in simulation. A model's objection is checked against the cited source only.

**Applies to.** Any mod.

---

## 4. Generic events: sourced behaviour, declared timing

**Symptom.** Droughts, hard winters, market fairs and plagues have no date in the sources.

**Root cause.** A random event does not correspond to one historical event.

**Fix.** Generic events name no person and give no year. If the idea comes from a dated source, say in the readme that the in-game timing is invented. Keep the calendar in your notes: this game runs four turns per year, so the start year is turns 1 to 4. Do not move events that belong after your last period year to earlier years. If the campaign has no hard end, later events stay in the table for players who continue.

**How to verify.** Search generic event text for names and years.

**Applies to.** Any mod. The four-turn year is ATTILA's calendar.

---

## 5. Posthumous names and living people

**Symptom.** A king appears under his posthumous name in 17 events and 4 missions, years before his death. Another ruler is called by a temple name he could only have received after death.

**Root cause.** Posthumous names and temple names are given after death. Later sources use them for the whole life. Models copy the later form.

**Fix.** Use the name or title the person used in life. Add this line to every prompt: "Living rulers have no posthumous or temple names." Scan every text for a table of such names. In our case one review found 45 hits and 43 were fixed with a substitution table.

**How to verify.** Full-text search against the table of posthumous names after each build.

**Applies to.** Any mod with real rulers. It is the most common error that slips through.

---

## 6. People who must not die at the start

**Symptom.** In the first three turns, the message bar announced the deaths of three historical figures. One of them lived seven years beyond the start. Without him, a whole historical chain (a commander, his general, the later usurper) stopped working.

**Root cause.** A start-up script removed "duplicate" characters with a kill call that announces deaths. One name on the list had no stand-in at all, so he was really gone.

**Fix.** Keep the list to people who have a stand-in. Use the non-announcing form, or better, put the duplicate out of the start data (chapter 03, lesson 13). Add a build gate. Keep a table of real death years. The gate fails if a script can kill a person who is old enough to die soon but far from the recorded death year, or who is named in a kill call anywhere.

**How to verify.** The gate passes on the new build and fails on the old one. In game, read the first three turns of messages.

**Applies to.** Any mod that uses scripts to move or remove people.

---

## 7. Ages, families and heirs

**Symptom.** A king aged 42 had a son of 20, though his source said he was young. A queen got a surname from the wrong country's name pool. A western emperor was 16 when the record says 10. Someone not yet born was present in a faction. A ruler who does not appear in records until later was in the start data. A heir of 10 was recorded where the real crown prince was an adult.

**Root cause.** Template inheritance, random names, placeholder or wrong vanilla data.

**Fix.**
- Check start ages, spouses and children person by person against sources. Split name pools by country.
- Keep unsure items in a list marked "to verify". Record them without applying them. A reviewer can reject an item and a switch removes it.
- Heirs follow history. In ATTILA's family data, an heir needs an adult flag, and scripts cannot set heirs. When a minor is heir, the engine creates a stranger as leader. We set the start age to 16 and marked the heir as adult in the start data, or moved the heir flag to the real adult prince. Where that left a displayed age slightly off, we accepted it in return for the correct succession.
- A living person in the start data that the table says died before the start is usually a family-tree ancestor only. Check `death_type` and whether they appear in the live character list before deleting.

**How to verify.** Dump the family tree and compare with vanilla factions. Play ten turns and check who succeeds.

**Applies to.** Any mod. The heir mechanics: ATTILA, probably Rome II.

---

## 8. Place names and ports

**Symptom.** The map is full of later names. A port is marked on a lake town. An oasis state that was abandoned within the period was shown as a thriving kingdom.

**Root cause.** Vanilla and generated data use modern or later names.

**Fix.**
- Use the period's own names in the language you localise. Keep a later name only as a label where it helps the player (a note on an alternative display). A site that is first recorded centuries later is shown as a label only.
- Search the full text against a list of late names (ours had 271 entries and found 40 uses).
- Ports are only where a real sea or river port existed in the period. We removed 6 of 33.
- A river road should not be called by a name from a later route (do not call a trade route by its later famous name).

**How to verify.** Full-text search of the late-names list. A table of ports with one reason per row.

**Applies to.** Any mod.

---

## 9. State names, titles and flags

**Symptom.** Players see names that are conventions of later historians ("Later X", "Eastern X"). A steppe ruler holds the title "khan" seven years before the first use. A faction on the Tibetan plateau was called by the name of the state that came centuries later.

**Root cause.** Modern naming conventions and late titles in sources.

**Fix.**
- Use the name a state used for itself, when known. Where two states share a short name, use the place name contemporaries used to tell them apart, and keep names short and unique. Keep **one table** for names and share it between the UI text and the voice-over.
- Titles have a first-use year. Our rule: a column `min_year` on every voice line, so a line that depends on a later title is skipped before it plays. Replace the title with a period one for buildings ("great tent" instead of "khan's"). The title appears only after the event in which the ruler assumes it.
- For a state whose later name is the whole point of a founding event, allow that name in exact text keys only and require a label saying that the name comes from a later period (chapter 03, lesson 12). Do not widen the allow-list to make a failing text pass. When you cite a later source, rewrite the sentence so it does not carry the banned name.
- Flags: one character from the state's own name plus one emblem. If a clone shares its parent's flag, players cannot tell them apart. Give the clone its own. Flags are images and can use traditional forms. In-game text must stay inside the font.

**How to verify.** Scan all text and voice lines for the later names and titles. Look at the faction-select page.

**Applies to.** Any mod.

---

## 10. Objects, words and later content

**Symptom.** Curved swords in a period of straight blades. Words like "trump card", "shaman", "public finance", "tea-horse caravan", "double-cropped rice". A new unit named after something found 300 years later. A kiln named with a term from a later dynasty. Names of famous people from a later century in a name pool.

**Root cause.** Models and vanilla data carry later knowledge. A designer's own sense of the period is also from later books.

**Fix.**
- Make anachronism scans a table: regexes of later words and objects, run on all text. Remove later famous names from pools.
- Review religion shares against evidence of the period, and lower anything that only appears later.
- Content that is only possible later is put after the mod's own founding event, and labelled as alternative history. Without evidence, do not build it. Leave out routes and objects with no source. A route with an uncertain path is drawn as a thin dotted line and gives no bonus.
- After an AI names something, run a pass for dynasty-specific words.

**How to verify.** The word scans have zero hits on the final pack. A full-text sweep of the shipped loc.

**Applies to.** Any mod.

---

## 11. Start diplomacy and units: what is true at the start moment

**Symptom.** Two states are at war at the start, and a reviewer says there is no source for that. Unit drafts rely on events that happen after the start year, or on one state's sources used for another state, or on two states claiming the same vassal.

**Root cause.** A model reads a whole period as one time. Draft authors reason from a unit's later fame.

**Fix.**
- Decide the start relation by the situation **at the moment of start**. A war that begins during the start year can start as war if the notes say so. The more accurate version is an event chain within the year. Keep the more challenging start if that is a design decision, and write that.
- For each unit ask: "Could this unit exist in the start year?" If it is based on a later event, rename and re-source it, or remove it.
- Check subject-state ownership between drafts. Two state drafts both claimed the same dependent cities for their units.
- Dates in design notes are checked against the trigger turn in the shipped game, not the year in the draft.

**How to verify.** A table of each unit's source event with its year. A table of vassals by owner.

**Applies to.** Any mod.

---

## 12. Shared content between rival factions

**Symptom.** A technology tree shared by a steppe empire and its rival included "absorb the other people" and a title won against the other. The rival's player would research a celebration of their own defeat.

**Root cause.** The draft was written about the most famous member of the group. Group members are often enemies.

**Fix.** In shared trees, use neutral names and describe each state's own equivalent institution in the text. If one state has history of its own, give it its own tree. Write in the prompt: "This group has N states, which may be enemies."

**How to verify.** A full read of the sheet from the point of view of each player.

**Applies to.** Any mod with shared text.

---

## 13. Geography: keep what has a source

**Symptom.** Two cities looked too close on the map and felt cramped.

**Root cause.** Their real distance is about 62 km.

**Fix.** Keep the real distance and tune gameplay elsewhere. A fortified pass that can be bypassed by a river crossing is fine when the bypass is historical. Keep it, and open the well-known old roads on purpose.

**How to verify.** Pass and pair audits over the route graph.

**Applies to.** Any mod. This is a gameplay-first trade-off where history is cheap to keep.

---

## 14. Using AI for history review

**Symptom.** A model reviewed 24 claims: 15 right, 6 wrong, 3 unverifiable. High-confidence verdicts were right 7 of 8 times, medium 3 of 7, low 5 of 9. A pass of 14 new events had 3 factual errors. A reviewer called a nomad tent an anachronism, though the people in question lived in tents.

**Root cause.** The direction is usually right, but about a quarter of the details need changing. Strict rules can be too strict. The finding it stresses most can be wrong too.

**Fix.**
- Prompt: for every claim, name the work and chapter. Mark anything from memory as "to verify". With no internet access, mark **every** citation, so the reviewer gets a firm list (107 rows to check, 19 not).
- Act only on high-confidence items. Check medium and low items against the text. A second model reviews the first. A person settles disputes and approves changes to start data.
- Review against the **shipped** game. Our external reviewer worked from drafts: of 35 corrections only 7 were needed, 9 were already fixed, 14 referred to events not in the game, and one had a false year premise. Compute the year from the trigger turn.
- New event drafts from outside writers get a duplicate check first. The writer's own check was wrong: 24 of 43 "new" events already existed. Check against the full shipped text and trigger table, use only high-grade sources, rewrite effects to what the engine can do, and hang each on existing chain conditions.
- A citation in a review is not evidence. Read the text. One suggested feature (wall towers) was credited to a text that, on reading, had none on the walls.
- For a name table of a period with few sources, work in layers: real names inside the period go in as they are. Later real names are taken apart and rebuilt, marked "in the style of". No name may contain a later real name whole. Women's names without a source are labelled "reconstructed". Give each element a source. Write that nothing was verified when you worked offline.

**How to verify.** Acceptance rate of review items. Spot-checks against the original text.

**Applies to.** Any mod.

---

## 15. Player text speaks in story voice

**Symptom.** Unit and technology texts quoted excavated documents, said "this explains why", gave game tier, or carried marks such as "(to verify)" and "(later addition)". Players read them like footnotes. Some evidence belonged to another country.

**Root cause.** Source notes meant for reviewers were written into player-visible columns.

**Fix.** Player text describes the thing itself, in the voice of the story. Legend becomes "it is said". Source and reasoning stay in separate columns. Label invented routes once with a short tag. A scan of the player columns searches for words like excavation, document, tomb, century, "to verify". Every line ends with a full stop.

**How to verify.** The scan returns zero. A full read from a player's point of view.

**Applies to.** Any mod.

---

## 16. Audit like a player, against vanilla

**Symptom.** Builds passed every automated check and the first players still found many problems: units that could not be recruited, buildings without effect, text still in English, starting economies with famine.

**Root cause.** Passing checks means the steps ran, not that a player gets what vanilla gives.

**Fix.**
- Put the vanilla game and your mod side by side for each feature and ask what a player expects: can I recruit it, build it, research it, read it, hear it?
- Starting balance: every playable faction should have positive income and no famine on turn 1. In one pass we read the top bar for every playable faction. Money-saving effects must be in data to show on turn 1 (chapter 03, lesson 9).
- Suggestions from players go through the history check like everything else. The ones that fail the check (a title for a dynasty that ended 175 years before) are declined, and the accepted ones get a source. Suggestions for changes to the plan wait on a list until the designer decides.

**How to verify.** A written audit per feature, with screenshots of vanilla next to the mod.

**Applies to.** Any mod.

---

## 17. Gameplay-first trade-offs

Some decisions pit history against play. We settled them by weighing realism, gameplay, effort and cost, and let gameplay lead when the history was uncertain. Rules we kept:

- Where history is clear and cheap to keep, keep it (lesson 13).
- Where the historical version is weak play, take the playable one and write the deviation in the design notes. A start war with no clear source was kept for challenge, with an event chain planned for the more accurate version.
- Cosmetic choices (a hair or beard style) may favour looks over strict history, but never introduce an object or word from a later period.
- A correct but dull event is better than a lively invented one. Invented content is marked as alternative history.

**Applies to.** Any mod.

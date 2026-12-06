# 09. Unit models, cards, UI and siege sets

This chapter covers everything the player looks at that is not the campaign map: soldier models, unit cards, interface panels, icons, and the city layouts used in siege battles. Three habits caused most of the trouble. We judged work against the brief or the previous round, not against vanilla. We trusted offline renders and gates that cannot see what the game draws. And we made art that looked good big and failed at the size the game really shows. The lessons are about replacing those habits with side-by-side checks at real size, in the real game.

Examples use ATTILA's formats; the methods suit any Total War title of that generation.

## Rules of thumb

- Measure the comparable vanilla asset first. Its triangle count, texture size and contrast set the minimum.
- Judge every piece beside vanilla, at the same camera and size, never only against the brief.
- Tick a card checklist from the image, item by item. "A part of that kind is present" is not a match.
- Draw small art for its real size. Check it at 1x before you check it at 4x.
- Every unit's weapon meshes, officer and campaign model are separate chains from its soldier look. Audit them all.
- An offline render proves shape. Only a game frame proves material, light and layout.
- Keep the exact sizes and formats of vanilla art. A vanilla file name replaces it for every faction that uses it, so check before you reuse one.

---

## Detail, material and the vanilla bar

### Review against vanilla detail, not against the brief
**Symptom:** Two model sheets we had passed went to the project owner. A wonder building had 734 triangles at the top detail level and flat textures. A unit had the right category but none of the features on its card. The verdict: "too crude".
**Root cause:** Each round was judged against the last round and the written brief. Nobody put a vanilla piece of the same kind next to it. The briefs gave no numbers for detail.
**Fix:** Start every model brief by measuring comparable vanilla assets: top-level triangles, texture size and density, normal-map detail. Those numbers are the floor. Give each unit a 5–8 item checklist taken from its card. A missing item fails the unit.
**How to verify:** A same-camera sheet with vanilla, the previous round and the new piece. No row may look poorer than vanilla.
**Applies to:** every model delivery, whoever builds it.

### Armour needs material quality, not only the right shape
**Symptom:** A lamellar armour passed on silhouette and read as flat striped knitwear. Bright lacing between every row made one colour dominate.
**Root cause:** Shape was checked; texture was not.
**Fix:** Textures at least the size of the vanilla equivalent (about 1024). Lacquer may be glossy with worn edges; cloth, leather and felt stay matte. Add normal maps for plate thickness. Cap each accent colour by area (for example red at most 8% of the body).
**How to verify:** A side-lit chest close-up of ours beside a comparable vanilla armour. No worse.
**Applies to:** any armour or kit modelling task.

### Cloth parts start from the nearest vanilla cloth mesh
**Symptom:** A new turban looked like four stacked donuts, a shawl like a smooth strap, a skirt like inflated shorts.
**Root cause:** The worker modelled cloth as clean parametric shapes. Vanilla cloth detail is sculpted folds in the mesh, plus a fold normal map, plus a weave texture. A fresh shape has none of the three.
**Fix:** Take the nearest vanilla cloth mesh. Reshape, recolour and re-texture it, and keep its folds and normal map. Model from scratch only when nothing is close, and then sculpt folds.
**How to verify:** Front and side views of the vanilla piece and ours at one camera. Ours must show folds and weave at least as clearly.
**Applies to:** all Total War garments.

---

## Matching models to their portraits

### A checklist ticked by "part present" passes the wrong outfit
**Symptom:** A report ticked 530 of 570 card features and passed every engineering gate. At first look one unit wore a ring of flat plates like a barrel hoop and a light-blue short robe; the card showed a dark-blue long robe and small lamellar.
**Root cause:** The tool ticked "dark-blue long robe" whenever any robe was in the outfit. Neckline, length and colour were never compared.
**Fix:** Tick each feature from the image: neckline, length, main colour, belt colour and form, shield present or absent and its pattern. Mark doubt as partial. Build from vanilla layer sets dyed to the card; mixed-donor parts look worse than a vanilla set.
**How to verify:** Pick two units at random and compare card and sheet before sending.
**Applies to:** any card-driven unit rework.

### A kit in the pack is not a kit in use
**Symptom:** An audit found 399 of 475 eastern units still pointing at their vanilla template look, although the new kits were in the pack.
**Root cause:** One build step wrote the looks; a later rebuild recreated the variant table from templates and never re-applied the re-pointing. Other finished looks failed one acceptance row and were never wired; no list tracked "made but not integrated".
**Fix:** One variable names the stage that drives both packing and re-pointing. The packer refuses a stage without its hash list. Every helper modelling task ends in one of three states: wired, rejected, or parked with a version. Re-audit the installed set, not a staging folder, before every release.
**How to verify:** Re-point list (unit, old, new). Every re-pointed unit has its definition and a variant row.
**Applies to:** any chain where one step writes looks and another writes the rows that select them.

---

## Weapons, officers and campaign models

### Empty hands: weapon meshes must follow the DB weapon, slot by slot
**Symptom:** Testers saw soldiers fighting with nothing in their hands. A sword-and-shield unit carried a spear and javelins.
**Root cause:** Kits copied weapon slots from their stats templates. Later steps changed the unit's weapon and animation in the database without touching the variant file. 230 of 867 units disagreed.
**Fix:** Measure the vanilla rule over about 1,100 units. Spear, lance or pike is held in weapon slot 1 (lance units also carry a sword in slot 2). Sword, axe or knife leaves slot 1 empty and has a side arm in slot 2, drawn at melee. A bow goes in slot 3 with a quiver in slot 4. A spear on a sword unit, or an empty hand on a spear unit, is a visible error. A variant file shared with vanilla units is never edited: give the unit its own copy and re-point its row. When a name says one weapon and the database another, change the database to follow the text.
**How to verify:** Re-run the audit on the patched pack: zero empty-hand, wrong-kind and missing-file rows. Then look at about 15 units in a custom battle.
**Applies to:** Attila and Rome II units.

### Officers, standards and campaign generals are separate chains
**Symptom:** A new faction's cavalry was led by a Sassanid officer with a gold cap and a western square standard. On the campaign map a general looked like a Hun with a red bandana.
**Root cause:** The officer and standard bearer come through the unit's officer row to a personality and then to their own variant file. The campaign 3D general comes through character art sets and uniform tables. None of this is the soldier's file. A rebuild from templates had dropped the culture's officer rows.
**Fix:** Re-point by look and by kind (infantry, cavalry, camel, engine). Rebuild officer variants on the body of an approved soldier kit, keeping their own weapon slots. Do not copy unit keys to change officers per faction: scripts and missions keyed to the unit key stop working. One land unit gets one officer look.
**How to verify:** Every unit's officer row resolves; scan the general uniform names for vanilla look markers (expect zero); byte-scan all tables and scripts for the old unit key.
**Applies to:** every Total War mod that adds cultures.

---

## Helmets and motion

### A helmet must read as one piece
**Symptom:** A heavy helmet read as "a skullcap plus a mask". An earlier face curtain looked like a surgical mask.
**Root cause:** The bowl's rim sat at the widest line of the skull, with nothing between it and the guard, so hair and skin showed behind the ear. Vanilla helmets drop the rim to the brow at the front and hang the neck flaps from the rim.
**Fix:** Take a per-angle rim table measured on retail faces (front, temple, over the ear arched up so the ear shows, behind the ear). Make the bowl deeper. Add a brow peak and hang the nape guard from the rim behind the ear. A neck guard runs from under the chin to the throat with mouth and nose open; no ear or cheek guards. Skin the guard like the neck, not the head: the neck moves 15–40 mm against the head in walk and attack.
**How to verify:** Front, 45° and side sheets beside vanilla helmets with neck guards, on faces with and without beards; close-ups, not only gates.
**Applies to:** any helmet with a neck guard in any Total War game.

### Floating parts and clipping: gate them against a vanilla baseline
**Symptom:** A cape hung away from the back; a face guard floated; a gap sat between shoulder and body armour. A strict "at most 2 mm in every animation" gate never converged.
**Root cause:** Render and binding faults. The review camera cut off the helmet top and used a low detail level; a cape shifted back to avoid armour sat 79 mm from the shoulder. Vanilla itself fails a 2 mm rule in motion.
**Fix:** Gate each part's distance to the body in the bind pose and the first frame of walk, run, ride and attack (3 mm). Render with the game's skeleton and detail level. For clipping in motion, run the same code on a vanilla combination and pass when nothing is worse. Use a vanilla value as the reference only if vanilla ever pairs those parts.
**How to verify:** Same-motion numbers for ours and for vanilla; then a custom-battle close-up in game.
**Applies to:** any new garment or helmet.

---

## Crashes and faults only the game shows

### A texture whose header promises more data than the file holds
**Symptom:** The game crashed in a memory copy. 24 mask files were 288–320 bytes.
**Root cause:** Black masks were made as 4×4 images, then encoded with the source texture's header (2048×2048, 10 mips). The engine copied the size the header declared.
**Fix:** Resize to the source's width and height before encoding with a borrowed header.A gate compares each file's length with its header.
**How to verify:** The gate prints PASS before handover. Reference gates and render sweeps do not load masks and will not catch it.
**Applies to:** any tool that re-encodes DDS with a borrowed header.

### Reskinned buildings glow yellow or turn black
**Symptom:** Replaced buildings looked right in offline renders. In game they were flat glowing yellow, and one was solid black. A straight wall alternated light and dark next to a correct neighbour.
**Root cause:** Gloss, reflection and mask maps shrunk to 4×4; DDS headers with a wrong top mip; tangents not recomputed after UV changes; shadow-map UVs pinned to one point that is black in the shared shadow texture.
**Fix:** Full-size maps, correct headers, recomputed tangents, valid shadow-map UV sets.
**How to verify:** An in-game frame next to vanilla pieces at the same light.
**Applies to:** all RMV2 building and prop edits.

### A generated building took a ground decal as its source
**Symptom:** A siege battle crashed during load, before the weather panel.
**Root cause:** A generator took the first static block of a vanilla building. That block was a projected decal whose material name is a path. The new house inherited the decal type, and the material was renamed without a slash. The engine searched for the last slash and ran off the end.
**Fix:** Take the first block whose material type is not a decal. A gate flags any decal block whose name has no slash.
**How to verify:** Full-set A/B of old and fixed generator: only the affected files differ; then load the siege in game.
**Applies to:** any mod that rebuilds vanilla building meshes. Decals share the vertex format of static blocks.

---

## Unit cards

### Draw cards for 64×152
**Symptom:** A set of beautiful full-body cards became unreadable at card size.
**Root cause:** The slot is 64×152. Full-body framing left the figure at 60% of the height, and fine texture shrinks to dots.
**Fix:** Frame from the knees up with the head near the top. Use heavy outlines, large flat areas, a mid-tone ground. Describe each unit's own weapons only (a generic weapon sentence gave archers a sword). Avoid negative words: "no turban" drew turbans. A realistic, mature style survived shrinking better than flat ink-and-wash, which looked childish.
**How to verify:** A 1x contact sheet: can you tell the unit and its weapon? Only then judge detail.
**Applies to:** all small UI art.

### Ship the vanilla size, not a 2× image
**Symptom:** Double-size cards looked fine in the recruitment panel and battle bar. In the campaign army bar every card showed one arm and a blade.
**Root cause:** The campaign army bar draws the picture 1:1 and crops. A 128×304 image shows its upper-middle quarter.
**Fix:** Output 64×152 with a high-quality downscale and light sharpening. Check the vanilla size before generating any UI image.
**How to verify:** Select an army in the campaign and look at every card.
**Applies to:** all Total War unit cards.

### Place the head where the UI does not cover it
**Symptom:** In the battle bar, most cards showed only a neck, hidden by the soldier count and the blue bar.
**Root cause:** We placed faces by large-image composition. Vanilla measured over 83 faces: face top at 0.243 of card height (p10 0.211, p90 0.278), face height 0.072 for infantry and 0.056 for cavalry. About the top fifth is covered.
**Fix:** Measure faces with a face detector, then scale and place every card so face height and face top sit on fixed lines (infantry and cavalry differ), with the scale bounded (about 0.9–1.4). Fill extra top margin with a smooth sky gradient plus grain, never by stretching edge columns (vertical stripes) or a flat colour. Redraw failures automatically, three rounds at most. Re-layout from the originals, not by redrawing. When the head still lands too low because the reference image had a full composition, crop the full height and centre on the face rather than repeating the draw.
**How to verify:** Same position in a custom battle with 40 units, beside vanilla cards.
**Applies to:** any icon partly covered by an overlay.

### Separate subject from ground
**Symptom:** "The main figure and the background are not separated; it all looks like one blob."
**Root cause:** Vanilla cards are transparent cut-out figures; the interface draws a grey stone ground behind them. Ours were opaque, a warm ochre ground and a red-brown armour in the same hue family, brightness differing by 14–17 levels. Only 13–16% of outline points had colour contrast ≥25 (vanilla 57%).
**Fix:** A cool, low-saturation overcast ground with a faint distant skyline, chosen light or dark against the figure by at least 28 brightness levels. Add colour saturation to the figure and a thin dark outline. Gates: outline separation ≥45%, edge colour difference ≥24, ground saturation ≤12. Calibrate on vanilla cards composited onto the interface ground.
**How to verify:** Cards in an army-bar layout with vanilla's frame at real size. Gates must use raw values: 14 cards passed a batch check and failed packing because 12.04 had been printed as "12.0".
**Applies to:** all small figure icons.

### Long weapons vanish at the crop
**Symptom:** After re-layout, lances and spears were missing from many cavalry cards. Colour and area checks could not see them.
**Root cause:** The image is 9:16, wider than 64:152. Centring the crop on the face cut off a lance held outward. A thin pole is nearly nothing to an area or colour check.
**Fix:** Before cropping, look in the sky band above the head for non-sky pixels and slide the window (up to 22% of its width) to keep them inside 88% of the card. If the weapon is already missing in the source image, redraw.
**How to verify:** Check the source image first.
**Applies to:** any wide image cropped to a narrow icon.

---

## Interface panels

### Parchment panels: respect the 9-slice and the tiling
**Symptom:** A different-coloured vertical band appeared on diplomacy and technology panels, with hard edges on both sides.
**Root cause:** About 50 layouts share one texture pair. The main texture is a nine-slice that tiles in the middle; a "corner" texture overlaps it on the right. Ours was a complete sheet with burnt edges, so tiling repeated dark bands, and the corner was flat and lighter than the main texture.
**Fix:** Read the layout's margins and tiling flags before drawing. Make the tiled area seamless end to end, put edge treatment only in the margin, and cut the corner piece from the same tiled area, opaque.
**How to verify:** Simulate the nine-slice offline at several panel sizes; then compare game frames with the old ones.
**Applies to:** all Total War UI re-skins.

### Recolouring must keep the original edge shading
**Symptom:** A jagged black band ran down the left side of the city panel.
**Root cause:** The original's torn edges are dark brown. Our recolouring pushed that half-dark ring to pure black, up to 12,000 pixels per texture. Sizes and alpha matched exactly, so a size-only check passed.
**Fix:** Redo only the edge zone from the original's own light and dark values. A UI gate compares colour and brightness, not just size, and counts "original light, ours black" pixels in the edge zone. Also compare contrast on any texture the game tints by faction: ours (std 70 against 20.8) turned into blood-red patches.
**How to verify:** Edge-zone count of zero; the gate fails the shipped set and passes the fixed one.
**Applies to:** all UI re-colouring.

### UI scripts: ask the engine, keep the padding, test the widths
**Symptom:** Clicks felt slow. Cards sat on the torn paper edge. A faction dropdown ran off screen.
**Root cause:** Scripts walked the whole UI tree in Lua each poll. The layout script stretched the paper to 14 px beyond the cards, where vanilla leaves much more. A dropdown of 67 factions at 30 px per row needs 34 rows per column.
**Fix:** Find a panel once with the engine's own lookup (inside a protected call), cache children per open, and re-find if it stops responding. Keep vanilla's inner padding. Measure free space from real HUD components, not half a screen. Shrink row height, as vanilla does, when you add entries. Test on a fake UI at 1366, 1600 and 1920 wide.
**How to verify:** Search the script for a call that starts at the UI root; a frame at each width.
**Applies to:** all Total War Lua UI work.

### Samples and offline gates do not prove the game shows it
**Symptom:** A background swap and a population readout both passed audits and mock-ups. In game the old background remained and the readout was clipped to "户 5". Our own frames had shown both faults; nobody looked at them.
**Root cause:** The mock-up was a composite. The real component did not draw over the video, and a 22 px label cannot be resized from script.
**Fix:** Acceptance order: offline gate, then the game frame of that exact screen, looked at by the person reporting, then the project owner. Every UI fix report carries the frame path and one line saying what is visible.
**How to verify:** Open the frame.
**Applies to:** all UI work.

### Building icons: measure contrast, and make a chain recognisable
**Symptom:** Our building icons looked hazy next to vanilla. A redraw round was rejected: each level was a different handsome picture.
**Root cause:** Two things. Generated dark areas were too light (darkest 1% at luminance 24–42, vanilla 12; highlights 186–207, vanilla 221). Our post-process then desaturated by a further 12%. Second, nothing tied one level to the next.
**Fix:** Per image, push the darkest 1% to about 10 and highlights to about 225, add a light S-curve only if still needed, and fill in saturation by the shortfall (wonders need none). Do not sharpen. For the chain, draw the top level first and subtract elements for lower levels over the same scene, camera, horizon and light.
**How to verify:** Statistics (contrast, saturation, percentiles) over all vanilla icons beside ours; a three-column sheet of vanilla, before and after.
**Applies to:** any AI-generated UI art mixed with vanilla.

---

## Siege and settlement sets

### Gate the sets before the game test
**Symptom:** Set roots broke in ways only a game test showed: buried meshes, a lost key-map row (24 rows dropped, the step still said "check OK"), unresolved texture paths.
**Root cause:** The step only checked what it added. No gate compared every shipped model to its vanilla source, or every key used in a tile with a model and a database row.
**Fix:** A building lint (round trip, footprint plus 0.1 m, height ×1.15, LOD budget, texture paths) and a tile key check (every key used has a model folder and key-map row). A baseline lists accepted legacy faults; new faults block the build.
**How to verify:** Put the old key-map back; the gate reports the missing rows. When a set owns keys under several first letters, the step's prefix must allow that.
**Applies to:** any mod that ships generated or outsourced building sets.

### "Register nothing" needs a step that registers
**Symptom:** All 334 new building keys in several packs had no building rows in the two registration tables.
**Root cause:** Every brief said "do not register anything", which was right, but no step did the registering.
**Fix:** One step gives each key folder without rows both rows, cloned from its vanilla mother. Registering twice duplicates a table; name the table per pass. Check that building rows equal model rows equal new keys.
**How to verify:** Read both tables back; check every key folder in every installed pack has rows.
**Applies to:** any mod where several contributors add keys.

### How a siege picks its map
**Symptom:** Every siege loaded the same layout. Some towns with no river showed a river and a bridge.
**Root cause:** The base tile family comes from the battle's location. The upgrade groups then swap it by the owner's subculture and by size. Our groups mapped many sources to one family per set. The river and bridge are part of the vanilla tile, not of the spot's terrain. Size follows the main building (a minor town at level 1–3 gets the small unwalled map; a capital has its own thresholds); walls are a building effect, not a tile group.
**Fix:** Route by region, not by owner: several families per set, with a route key that also carries the town class. Use other tile mothers for towns that are not on a river. Use a port tile for a port capital: vanilla never maps a port source to an inland tile.
**How to verify:** Compare frames of a town with and without the feature before building on a guess.
**Applies to:** any Total War mod that reuses vanilla settlement tiles.


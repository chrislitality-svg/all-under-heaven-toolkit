# 02. Building or extending a campaign map

This chapter covers what we learned while extending the Total War: ATTILA campaign map eastward to Japan. A campaign map has two layers that must agree. The logic layer decides who owns what and who can walk where. The art layer decides what the player sees. Most of our bad days came from one layer changing without the other, or from trusting a number that nobody had measured on the untouched game. The fixes are mostly about method: measure vanilla first, keep logic and art in separate steps, and judge the result with your eyes at the player's camera.

Numbers below belong to ATTILA and to our map. The methods carry over to other Total War titles that use the same family of formats. Each lesson says which.

## Rules of thumb

- Keep part of the vanilla map untouched and byte-identical. Use it as a ruler for every detector and every threshold.
- Measure the vanilla rule yourself before you set a target. Do not use a number from memory or from "how a map should look".
- Edit logic first, then derive art from it. Regenerate the shared logic files once, at the end.
- When two files describe the same fact (region borders, land routes, ports), regenerate both from one source.
- Compare like with like: same area, same denominator, same camera.
- A gate that flags vanilla is wrong. A gate that prints 0 may never have run.
- Offline renders and metrics catch regressions. People judge the look, in game, next to vanilla.

---

## Limits and the logic layer

### Region count: hard cap 511, and an 8-bit screen limit at 255
**Symptom:** An early plan was rejected because "regions are one byte, so the cap is 255". Later, with 400+ regions, half of one faction's land was blank on the diplomacy screen, and some regions showed another region's colour.
**Root cause:** Two different limits. The real region key limit is 511: a map-data cell holds the region in nine bits plus a connected-block index in seven, and sea regions also use keys. The diplomacy, Tab and radar maps are different. They read a lookup image with 8 bits per pixel, and index 255 means "no region". Our tool wrote 255 for anything above 254.
**Fix:** Cap region keys at 511 in every tool that writes them. Renumber so that every region that must look right on the political screens sits in 0–254, with 255 kept as "unknown". Regions above that stay playable and show blank on those three screens. The HLP distance tables stay 256×256 in the file; writing a bigger size overflows an inline table in the engine.
**How to verify:** Play 8 turns with the AI sieging regions numbered above 255. Then open diplomacy and compare each region's colour with its owner at start.
**Applies to:** ATTILA (other titles must re-test).

### The map is read at the size of the vanilla file at the same path
**Symptom:** After widening the map, all terrain, including the untouched west, was sheared into horizontal bands.
**Root cause:** The engine reads each terrain texture using the width of the vanilla file at the same path. The DDS header, the height-map header, the tile list and the database are irrelevant.
**Fix:** Rename the whole campaign map (its folders under the campaign-maps and terrain-campaign trees, the audio folder, and the map name inside the start position) so no vanilla path is reused. Write the campaigns and playable-areas tables for the new name. Drop any other pack that ships a playable-areas table under the vanilla name.
**How to verify:** Probe builds, one factor at a time: repacked vanilla (clean), only one widened texture (bands), renamed map (clean).
**Applies to:** all Total War titles. Changing the size of any vanilla resource means changing its path.

### Logic and art: the order of work
**Symptom:** Pathfinding, map data and the AI's high-level pathfinder went stale or overwrote each other whenever several steps edited the logic.
**Root cause:** Each step regenerated the shared logic files itself.
**Fix:** Steps that change water, fords, roads or ridges write masks only. One final step rebuilds the pathfinding file, the map data, the high-level pathfinder file and the start position. The art order is: heights, derived layers (low-quality height, normals, mountain decals), water, roads and rivers, then forest, ground, snow and sea. See `out/codex_tasks/terrain_v2/` and `docs/ARCHITECTURE.md`.
**How to verify:** Rebuild the logic files from the unchanged hex file and require byte equality with the installed set before trusting the pipeline. Then change one cell and check only the expected members moved.
**Applies to:** any map built from several steps.

### Region changes need the lookup image and border file regenerated
**Symptom:** After cells changed region, the drawn borders did not move, and clicking a region used the old shape.
**Root cause:** Borders come from a border-point file and region selection and colouring come from the lookup image. The logic regeneration did not touch either. The base pack's copies were already older than its hex file.
**Fix:** After the final logic step, regenerate both from the final hex file (`pytools/t4_lookup.py`, `pytools/t3_borders_trade.py`). Regenerate the trade-route file as well when regions were renumbered.
**How to verify:** Gate three things: every hex's region equals the map-data region, the lookup equals a fresh regeneration byte for byte, the border file equals one too.
**Applies to:** all map mods that move, merge or renumber regions.

### Islands you cannot land on: connectivity ids ran out
**Symptom:** Taiwan, Japan and vanilla islands such as Crete were unreachable. Only 3 of 143 landing records had cells.
**Root cause:** The pathfinder numbers connected land blocks from the south edge up, and stops at 255. About 1,450 walkable fragments outside the playable world used up the numbers before the northern islands were reached.
**Fix:** Flood-fill without a cap, give the 255 ids first to blocks that contain named land or sea, and give out-of-bounds fragments none. Also mark safe open-coast cells as beach: the generator turned every coastal cell with no beach flag into a cliff, so only 7% of east coast cells allowed landing (vanilla west: 26% beach).
**How to verify:** A reach gate: every named region's walkable cells have an id, city cells are walkable, and each island has a landing cell that connects to a city. Then land an army on every island in game.
**Applies to:** ATTILA, and any generator that numbers components with one byte.

### Land routes in map data, high-level pathfinder and pathfinding file must agree
**Symptom:** Three "land routes" existed in map data that the pathfinding file did not allow, and eight ports sat on isolated lake water.
**Root cause:** Three files describe connectivity and were edited separately.
**Fix:** Move the false routes to the "non-traversable" lists with weights unchanged, delete their portals in the high-level pathfinder, delete the road segments only they used, and re-anchor ports on real sea. Change scalar nodes by replacing the node, not its `.value`: the old value was written back.
**How to verify:** A turn-graph checker over the three files before and after, then an attack pre-check that every settlement can be approached.
**Applies to:** ATTILA custom maps.

### Do not assume the water level
**Symptom:** A shore lowered to match vanilla's profile looked right offline. In game the towns on it stood in water.
**Root cause:** The drawn waterline was not at the height constant we assumed. Low land under it was flooded, and deep sea heights also made a path cost negative, so route building never ended.
**Fix:** Keep land clear above the real waterline; make the sea floor shallow; never dip below the line near it. Measure the real line with a calibration strip of known heights at one shore, in game.
**How to verify:** Frames at the shore with towns in view; a gate that lists settlements standing in water.
**Applies to:** all Total War titles.

---

## Measuring vanilla first

### The untouched vanilla half is the ruler
**Symptom:** We kept inventing targets ("a mountain range should be about this tall") and the result looked worse than vanilla.
**Root cause:** Taste and memory are not measurements.
**Fix:** Keep the west half byte-identical to the shipped game. Run every detector and every statistic on it first. If a gate flags vanilla, the gate is wrong. `tools/mapcheck/calibration_vanilla.json` holds the vanilla values; each detector (`d1_snow.py` to `d9_zfight.py`) prints `WEST_FAIL` when vanilla would fail.
**How to verify:** The west scores zero. A candidate gets `NOT_WORSE` from `compare.py` against its base.
**Applies to:** any mod that extends, rather than replaces, a game's content.

### Measure with the same denominator
**Symptom:** The road count per 10,000 hexes matched vanilla, yet the east had almost no roads outside the settled core.
**Root cause:** We counted road density only over "settled" land. The steppe, Manchuria and the south had nothing, and 16 road networks were disconnected.
**Fix:** Count over all land, per region type. Keep a coverage map and a connectivity count next to the density.
**How to verify:** Density per zone plus the number of connected road networks; a red-yellow coverage render beside vanilla.
**Applies to:** any mod. Always check what the denominator is.

### Derive thresholds from vanilla, and allow a row, not a rule
**Symptom:** Our rule "no rock body longer than 25 hexes" was stricter than vanilla itself, and could not apply to plateaus. A road/land slope ratio was slightly below vanilla's range.
**Root cause:** The thresholds were guessed.
**Fix:** Measure vanilla (rock bodies longer than 25 hexes: 52 of 340; straight run p90: 12.8). Apply the rule to narrow chains only. Break long chains with a narrow forest saddle that stays impassable. For a known deviation, allow that one row by name and write down its owner and revisit date. A ratio row driven by routing belongs to whoever routes the roads.
**How to verify:** Measure vanilla and ours with the same code.
**Applies to:** all Total War maps.

---

## Terrain that reads at a glance

### Three-tier terrain: flat, plateau, impassable mountain
**Symptom:** Players could not tell where an army could not go. Impassable hexes looked flat, and passable hexes looked like mountains.
**Root cause:** Real DEM heights are smooth and low. Vanilla exaggerates: impassable ground is obviously mountain, and passable ground is plainly walkable.
**Fix:** Keep three tiers. Flat ground and gentle hills are passable. Plateaus are high but walkable. Only impassable ground gets the tall stamped peaks. Reshape heights only inside the impassable mask, keep a margin around passes, fords and towns, and do not lift passable hills out of their class. Stamp normalised vanilla summit patches at vanilla spacing (one summit per about 46,000 px² in the Alps).
**How to verify:** Detector D6 (`tools/mapcheck/d6_misleading.py`) in both directions, then same-camera frames beside vanilla.
**Applies to:** all Total War map mods with real elevation data.

### Draw the logic hexes first, then the relief
**Symptom:** Three rounds of height and rock tuning still did not make a range look impassable.
**Root cause:** The logic was shattered. Draw impassable cells as a hex map beside vanilla's Caucasus and the difference is obvious: vanilla is one solid body 8–14 hexes thick with round edges and no walkable holes; ours was fingers and chips. Large rock meshes can only sit on a solid body.
**Fix:** Edit the logic: widen along the historical crest, fill 1–2 hex gaps and holes without towns, keep passes 3 hexes wide, never move roads, towns, fords or wonders. Merge blocks across gaps of up to 2 hexes. Run `pass_cells.py` first and require: region connectivity does not increase, and the last path between neighbouring regions never breaks (`out/codex_tasks/terrain_v2/heights/logic_v2/`).
**How to verify:** Render before and after plans beside vanilla. Make every gate read logic and art from the pack under test, not from the base pack: a gate fed the base pack's logic scored our new impassable cells as walkable. Count blocks of 20–99 cells (ours 29.6%, vanilla west 2.45%). Re-run the reach gate and attack pre-check.
**Applies to:** all Total War maps. Logic first, art second.

### Check slope, not only height
**Symptom:** Stamped peaks looked right in the preview and grey in game, with no snow.
**Root cause:** The height field had step edges. The p99 gradient was 2,300–3,100 per pixel against vanilla's 383. Snow does not lie on near-vertical faces, and the shader paints rock.
**Fix:** Smooth the lift field before stamping, so only stamped shapes remain. Clamp slopes (vanilla west tops out near 56°; ours had 2,680 cells above 60°). Measure steps, creases, checkerboards and ring edges per million land pixels on vanilla, base and candidate. A good result is vanilla-level, not "better than base".
**How to verify:** Gradient p50/p90/p99 on one window; frames beside vanilla.
**Applies to:** all procedural terrain.

### Never push a hex mask into heights with nearest-neighbour
**Symptom:** Square ponds and stepped coasts appeared wherever a logic mask was cut straight into heights or tiles.
**Root cause:** Hex masks upscaled by indexing give blocks.
**Fix:** Use distance fields and a 5–15 px smooth band, edit only inside the region of interest plus a feathered rim, keep float32 and clip before casting. Run a mandatory last polish step (median de-spike, slope clamp, feathered pads). Run a precheck before every build that flags sea tiles on dry land, land tiles under water, and props under water or on steep ground. Use it as a regression gate: fail only on new blobs.
**How to verify:** West byte-identical; only the region of interest changed.
**Applies to:** all Total War maps. See `out/codex_tasks/e20_map_precheck/`, `e22_terrain_polish/`.

---

## Rivers and coasts

### Rivers are carved downhill; they cross only at fords
**Symptom:** The big rivers were not barriers: 30 land crossings on one river, and cities on the wrong bank.
**Root cause:** Periodic gaps in the wall, and town stamps that set every cell in their pattern walkable.
**Fix:** On a hex grid a one-hex chain has no diagonal leak. Open only designated fords (3 cells each; at road crossings, town rings and at least every 30 hexes; vanilla p50 is 18). Fit town stamps on open ground only. Move riverside towns to their own bank. Carve valleys with a profile measured on vanilla and only downhill; snap fords to where decal pieces actually land. When a wall splits a region, repair the break inside that region only; otherwise the path slips through a neighbour's cells.
**How to verify:** Path length between banks (410–600 steps for one river); every ford connects both banks; region components unchanged.
**Applies to:** all Total War maps. See `out/codex_tasks/terrain_v2/roads_rivers/`.

### Straight rivers: change the walk cost
**Symptom:** Rivers had 10–50-cell straight runs.
**Root cause:** Rivers are chains of vanilla decal pieces. Straight runs came from piece choice, not from the input route.
**Fix:** Add a collinearity penalty in the chain walk: if recent piece centres all lie within a tight band of the chord, add cost. Widening meanders or adding sine wiggle did nothing. Do not trust a fast proxy: a proxy that scored 4 straight runs gave 5/17/40 in the full build. Use proxies to narrow the search; accept on the full build with a full audit.
**How to verify:** Count straight runs at three window sizes on the full build.
**Applies to:** any mod that builds rivers from vanilla pieces.

### Drawn water must follow logic water
**Symptom:** Armies stood on a river drawn as water; rivers broke into beads; walkable land showed as water; a yellow walkable strip ran down a river channel.
**Root cause:** The drawn river and the logic hexes drifted apart. A carved channel deeper than the water plane draws no water; the water surface map must be rebuilt with the terrain.
**Fix:** Generate the drawn channel from the logic hexes. Check the water-surface map before carving deeper. Measure drawn water against walkable cells, and compare with vanilla's Nile.
**How to verify:** Cells that are walkable and drawn as water; frames at the same camera.
**Applies to:** all Total War maps.

### No fragmented coasts
**Symptom:** Coasts read as green walls into dark water, or as bays, ponds and islets chopped into pieces.
**Root cause:** Small closed blobs of low ground became sea. Vanilla draws no ground tiles under the sea: the shoreline is drawn by the water plane and is round by nature. Ours put sea tiles under water and let land tiles run into deep water, which gave blocks and vertical faces.
**Fix:** Fill small bays and ponds, merge or delete islets, round spurs. Fit the whole coast in one pass in tiles with a margin, in four checkerboard batches that do not touch each other, and do not freeze extra rings around finished records (it leaves a straight seam). Never put a sea ground tile on the decal layer; it draws black. Land tiles stop at the waterline.
**How to verify:** A fragmentation detector (D4) and a coast detector (D2); count land tiles over deep water.
**Applies to:** all Total War maps.

### Rivers and roads never cross a mountain face
**Symptom:** Thin river and road decals ran over the flanks of new snow peaks.
**Root cause:** Peaks were placed after rivers and roads with no line check: 28 of 53 peak cores touched a river decal, against 3 of 32 in vanilla.
**Fix:** Reject peak sites whose visible core has river or road cells within 2 cells; drop old mountain meshes whose core sits on a line; lower the terrain under rivers and roads to the local ground.
**How to verify:** A lines gate at the end of each box: 0 cores on a line.
**Applies to:** any map that adds mountain meshes.

---

## Roads and forests

### Roads are a graph that links cities
**Symptom:** Roads ended in fields, looped around towns and crossed forests. Flat land outside the net was empty.
**Root cause:** Roads were routed piece by piece, then patched.
**Fix:** Draw the city graph first: nodes are cities; edges are historical roads still in use at the start date plus a relative-neighbourhood graph by walking distance. Show the plan to the project owner before routing. Route each edge on walkable ground; cross rivers only at fords; make existing road cells cheap and cells beside them expensive so new roads merge. Break town loops by removing the shortest edge that keeps connectivity.
**How to verify:** A road gate: loops around cities, dead ends, road cells on impassable ground.
**Applies to:** all Total War maps. See `out/codex_tasks/m4_road_forest_plan/` and `terrain_v2/roads_rivers/road_logic.py`.

### Road shape: direction state and the missing direct links
**Symptom:** 38.6% of road cells lay on straight runs of 10 or more hexes (vanilla 1.7%). Elsewhere roads were too winding.
**Root cause:** A* on a hex grid runs along one axis. Neighbouring cities often had no direct road at all.
**Fix:** Search over (cell, direction, steps in that direction). Add cost above 5 steps, forbid above 9. Penalise parallel running. Bend a straight run through two cells, not one. Add a direct link between neighbouring cities when the road distance is more than twice the straight distance and open ground allows 1.35 times.
**How to verify:** Straight-run share, longest run, sharp-angle share and tortuosity against vanilla.
**Applies to:** all Total War maps.

### Forests divide regions
**Symptom:** The project owner: our provinces were not divided by forest and mountain as in vanilla.
**Root cause:** Vanilla's dense forest is impassable, as is its mountain. Dense forest has 30,410 cells, none walkable; marsh and hills are walkable. Province borders there lie 62–67% on impassable cells, and each neighbouring pair has a median of one gap, 5.5–7 cells wide.
**Fix:** One divider layer decides passability and look together. Snap province borders to dividers. Open gaps only at roads, passes and fords. Use impassable dense forest sparingly: it cuts cities off from each other, so extra forest outside the divider layer uses the walkable class.
**How to verify:** Measure vanilla and ours with one script (share of border on open ground, gaps per pair, body size).
**Applies to:** all Total War maps.

### Forest density by community; clear around towns by ring
**Symptom:** Whole-map averages said "forest ok", but per-region tree targets put trees in the Gobi and the Sichuan basin; towns sat in unbroken forest.
**Root cause:** A global trees-per-1,000 figure hides local structure. Vanilla's tree share at 0–3, 3–6, 6–10 and 10–14 hexes from a town is 0.02, 0.12, 0.26, 0.30. Ours was 0.20, 0.32, 0.38, 0.41. Vanilla forest grows on the slopes of impassable bodies and as large patches.
**Fix:** Compare per ecological community. Target per ring is vanilla's ratio times the town's own background share. Clear the nearest tree hexes first with a ragged edge. Use canopy coverage, patch structure and spacing, not trees per cell.
**How to verify:** `out/codex_tasks/terrain_v2/gate_look_r12.py` and a ring measure; then frames.
**Applies to:** all Total War maps.

### A green road gate does not mean the roads read
**Symptom:** The road gate passed but players could not follow a road between cities.
**Root cause:** Gates measure cover and slope. Readability depends on bare ground beside the road, trees beside it (vanilla clears them), and decal colour. A decal climate byte that jumps per segment makes one stretch white and the next faint.
**Fix:** Measure trees beside vanilla roads, then clear to that. Keep roads on bare ground, split ground tiles rather than delete them (black cracks otherwise at low angles). Use one port-matched decal chain per road.
**How to verify:** Player-camera frames at the same zoom beside vanilla roads.
**Applies to:** all Total War maps.

---

## Judging the result

### Judge at the player camera, next to vanilla
**Symptom:** Gates were green and players still saw stepped water, unreadable roads and blocky colour.
**Root cause:** Offline checks measure local numbers. The game's coarse water, bank slope and material contrast change what a player sees.
**Fix:** Take the old build, the new build and a vanilla reference at the same camera and zoom. Show the place players pointed at. Use gates to protect logic, rivers and the west. Rotate the camera in four directions. After a run, compare frame hashes: several named frames can be the same image when a camera command did not take effect.
**How to verify:** Each report lists camera, candidate hash and frame.
**Applies to:** all Total War maps.

### Check what a line on the map is
**Symptom:** "Thick bright roads" and "lines over mountains" in frames.
**Root cause:** They were faction and province border bands drawn by the engine: a thin line inside one faction, a coloured band between factions. The border file stores only points.
**Fix:** Find the object before changing art: move the camera away from borders, or turn them off.
**How to verify:** The same spot with borders hidden.
**Applies to:** all Total War maps of this engine generation.

### Props keep their own height
**Symptom:** Camels and wall pieces floated or sank after terrain edits.
**Root cause:** Prop markers and tree files store their own heights.
**Fix:** Re-ground trees and markers at the end of every terrain chain, absolutely, from the final heights.
**How to verify:** Count floating or buried props per region before and after.
**Applies to:** all Total War maps.

### Cross-layer height-vs-texture mismatches: dry seabed puddles and underwater grass
**Symptom:** Square water puddles appeared on dry land, and patches of grass appeared underwater along re-shaped coasts. Offline height checks passed because height alone looked valid.
**Root cause:** Height edits moved pixels above or below the waterline without updating the ground/seabed tile list, or a coarse hex mask cut seabed tiles onto dry land. Checking one layer at a time cannot catch disagreement between height and surface textures.
**Fix:** Run a fast (<5 s) cross-layer precheck before full renders that pairs height hillshade with the water surface and tile list: flag dry land carrying seabed textures, submerged pixels carrying land textures, and props sitting in water or on over-steep slopes. Run the precheck in regression mode (fail on newly introduced flags) so historical backlog items are tracked separately without blocking every incremental fix.
**How to verify:** Fix the texture layer only, confirm the cross-layer pixel flag count drops, and verify army passability (`ppd`) remains byte-identical so no `startpos` rebuild is required.
**Applies to:** all Total War maps.

### Sea plane peeking beneath coastal land at low camera
**Symptom:** At low camera angles, flat sea-water rectangles showed beneath coastal land and estuaries even though the terrain height was above sea level and offline top-down renders looked clean.
**Root cause:** Custom terrain pipelines painted `lf_sea_height_map` (all 11 mip levels) across coastal land cells at sea level instead of dropping it far below ground, whereas vanilla keeps `lf_sea_height_map` at zero beneath land. Coarse water mips at oblique camera angles intersect low coastal relief.
**Fix:** Push `lf_sea_height_map` (across all mips) down below terrain under land pixels while holding the drawn shoreline (`wet` mask) pixel-for-pixel identical, and never adjust terrain height just to hide a water-plane artifact.
**How to verify:** Pixel-equal wet mask before and after, zero coastal land cells with sea height near ground, and low-angle in-game frames beside vanilla.
**Applies to:** any Total War map that writes `lf_sea_height_map`.

### Orphan old river channel inside a settlement footprint
**Symptom:** An inland city could not be attacked or garrisoned in game even after repairing its settlement slots, opening passable flags, and passing standard connectivity gates.
**Root cause:** Auditing the settlement footprint (`fp0`) per city showed 3 impassable cells belonging to a retired river channel from an earlier base map (drawn water + carved trough + pond), long after the live river had been rerouted 10–20 hexes north. Because the cells no longer belonged to any river record, river scripts missed them while `pathfinding.ppd` still marked them impassable.
**Fix:** Remove orphan water artifacts (clear water surface, fill trough to surrounding ground, restore surface tiles), restore walkable land across the footprint plus a 1-hex buffer, and sweep the entire map for similar detached river remnants without moving the settlement or rebuilding `startpos` if logic is otherwise intact.
**How to verify:** Gate every inland settlement footprint (`fp0` impassable count == 0; ports allowed only 1 sea-side cell) and confirm each city's HLP node sits on its landmass with at least two land exits.
**Applies to:** any map with multi-round river edits.

### Terminal lake perched higher than an adjacent basin
**Symptom:** A river kept dropping out of builds for exceeding `uphill_tol`, and loosening the tolerance forced the river to hook awkwardly north and exceed vanilla river density.
**Root cause:** The terminal lake cells sat higher than a neighbouring desert basin lying directly under the old river guide line, forcing any straight path out of the basin to climb 1,100–2,000 units. Vanilla terminal lakes sit at the local elevation minimum.
**Fix:** Before tuning planner parameters, print the elevation profile along the river to locate the sill, and print an ASCII neighbourhood map (height, water, impassability, roads, footprints) around the lake. Either lower the lake/sill consistently or route guide waypoints (`via`) around the depression.
**How to verify:** Uphill climb remains within vanilla tolerance, river density stays within the vanilla target, and the valley profile flows monotonically into the basin.
**Applies to:** all procedural river planners.

### Two writers, one map
**Symptom:** A second contributor's hand-over changed 7,964 pixels and 80 records inside the first contributor's protected area.
**Root cause:** Protection used different units (hexes versus tile cells), and one step ignored the mask.
**Fix:** One writer at a time. The writer hands over the set, its hash and a changed-hex mask. Merge by diff, protect by mask grown by one cell, and gate byte equality on the owner's area. Re-export outsourced boxes from the current base: a fixed defect comes back when pasted from an old export.
**How to verify:** The owner's byte-equal check and look gates.
**Applies to:** any multi-contributor map.

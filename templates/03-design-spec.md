# Phase 3: World, Faction, Balance, Art & Map Blueprint

Complete this blueprint per module/faction before launching Phase 4 parallel workers.

## 1. Faction & Campaign Identity
- **Faction key**: `<mymod_fact_example>`
- **Start regions & ports**: `<list region keys & slot counts; verify <= 255 for political screen lookup>`
- **Ruler, family & adult heir**: `<names, start ages, adult heir flag verified against startpos rules>`
- **Initial diplomacy & armies**: `<wars, treaties, starting forces — true at turn 1>`
- **Source anchor**: `<primary citation>`

## 2. Unit Roster & Numerical Balance (Measured vs Vanilla)
| Unit key | Role / class | Weapon slots (`1/2/3/4`) | Vanilla comparator | Target cost / upkeep / stats | Status |
|---|---|---|---|---|---|
| | | | | | |

- Economy check: record expected turn 1–10 net treasury under "do nothing" baseline.

## 3. Scripted Mechanics Spec
- **Module name & env switch**: `<src/example.lua>`, switch `<MYMOD_EXAMPLE>` (off = byte-identical bundle)
- **Trigger & player-facing effect**: `<what fires, exact conditions, cooldowns>`
- **Saved state keys & bound**: `<keys written via svchunk/svprune; prove O(1) or pruned growth>`
- **Engine calls & rollback verification**: `<list API calls; how each effect is read back in probes>`

## 4. 2D Art & UI Spec (Portraits, Unit Cards, Banners, Icons)
- **Asset type & vanilla template size**: `<e.g. unit card PNG WxH, transparent cutout vs stone background>`
- **Colour / contrast floor**: `<black point p1, highlight p99, outline contrast >= 25>`
- **Visual checklist (5–8 items per card)**: `<collar, armour type, main hue, belt, shield/weapon>`

## 5. 3D Models & Siege Sets Spec
- **Asset key & donor vanilla mesh**: `<donor cloth/armour/building key; avoid decal blocks for buildings>`
- **Polygon & texture floor**: `<LOD0 triangles >= vanilla comparator, texture >= 1024, normal/gloss maps>`
- **Wiring & registration**: `<DB variant row, officer/general chain, KEYREG tables>`

## 6. Campaign Map Spec (Logic First, Art Second)
- **Logic hexes**: `<region borders, impassable dividers, river barrier & 3-hex fords, beach % vs vanilla>`
- **Road graph**: `<city nodes, historical edges + RNG links, river crossings only at fords>`
- **Terrain & look targets**: `<elevation tier, valley profile, eco-community tree rings, snowline>`
- **Protected / frozen zones**: `<west/vanilla byte-identical region, town pads, wonder discs>`

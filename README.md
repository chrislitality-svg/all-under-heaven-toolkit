<p align="center">
  <img src="docs/images/hero.jpg" alt="An ink-wash campaign map of East Asia with a faint hex grid" width="100%">
</p>

<h1 align="center">All Under Heaven · 天下大同 — Toolkit</h1>

<p align="center">
  <b>The AI-assisted pipeline that rebuilt the Total War: ATTILA campaign map as East Asia in 395 AD.</b><br>
  Format compilers, a deterministic terrain pipeline, and a vanilla-calibrated quality gate.
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="docs/i18n/README.zh-CN.md">简体中文</a> ·
  <a href="docs/i18n/README.zh-TW.md">繁體中文</a> ·
  <a href="docs/i18n/README.ja.md">日本語</a> ·
  <a href="docs/i18n/README.ko.md">한국어</a> ·
  <a href="docs/i18n/README.ru.md">Русский</a>
</p>

<p align="center">
  <a href="https://github.com/chrislitality-svg/all-under-heaven-toolkit/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/chrislitality-svg/all-under-heaven-toolkit/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%20%7C%203.12-3776ab">
  <img alt="Game data" src="https://img.shields.io/badge/game%20data-not%20included-8a2b1d">
</p>

---

## What this is

*All Under Heaven (天下大同)* is a free mod for **Total War: ATTILA**. It adds East Asia to the campaign map,
from the Tarim Basin to Japan, with new provinces, rivers, mountain ranges, roads, passes and the Great Wall.
One developer built it in about 40 days, working with several AI coding assistants
(Claude, Codex, Antigravity, GLM).

This repository holds the **code** behind that map:

| Part | What it does | Where |
|---|---|---|
| **Format compilers** | Read, write and regenerate the campaign-map binaries: `map.hex`, `map_data.esf`, `pathfinding.ppd`, `hlp_data.esf`, `borders.pbd`, `trade_routes.ptd`, lookup TGAs, `dynamic_resources.esf`. Byte-exact round trips against retail files. | [`pytools/`](pytools), [`s0/tools/maphex.py`](s0/tools/maphex.py), [`ref/esf_v2.py`](ref/esf_v2.py) |
| **Pack tools** | PFH4 `.pack` reader/writer, pack-type gate, RPFM server bridge. | [`tools/pack.py`](tools/pack.py), [`tools/rpfm_mcp.py`](tools/rpfm_mcp.py) |
| **Terrain pipeline v2** | Heights → derived layers → water → roads and rivers → forest, ground, snow and sea → one logic regeneration. Every step is deterministic: a pack goes in and a pack comes out. | [`out/codex_tasks/terrain_v2/`](out/codex_tasks/terrain_v2) |
| **mapcheck** | Nine detectors (D1–D9) for map defects. Each one is calibrated on the untouched vanilla half of the same map. | [`tools/mapcheck/`](tools/mapcheck) |
| **Coast and lake helpers** | Shorelines, curved lake tiles, alpha lakes, pack finishing. | [`tools/map11lib/`](tools/map11lib) |

> **No game files are included, and none ever will be.** Every tool reads *your own* ATTILA installation.
> Packs, extracted assets and built outputs are blocked by `.gitignore`, a CI test and a secret scan.

<p align="center"><img src="docs/diagrams/pipeline.svg" alt="Pipeline overview: inputs, logic layer, terrain v2 slots, gates, release path" width="100%"></p>

## Why it might interest you

Most Total War map mods are painted by hand in the official tools. We did not have the Windows-only
Assembly Kit DLLs on our machine, so we rebuilt the toolchain in Python and treated the map as a
**build artefact**. The ideas below carry over to any game mod, and to any project where AI assistants write most of the code.

### 1. Vanilla is the ruler

The western half of our map is **byte-identical to the shipped game**. Every map detector is tuned
so that this half scores zero. A detector that flags the vanilla half is wrong, and the run fails
with `WEST_FAIL` instead of shipping a false pass. The generated east has to score like the vanilla
west. Values such as *trees per 1000 land tiles*, *snowline by latitude*, *mountain-decal spacing*
and *sea colour by distance from land* are **measured on vanilla** and then reproduced. Nobody
guessed them.

<p align="center"><img src="docs/images/ruler.jpg" alt="A ruler and compass measuring a map split into a vanilla half and a new half" width="80%"></p>

### 2. Pack in, pack out, deterministic

```text
heights_derive_step.py BASE.pack HEIGHTS.npy OUT.pack
  Deterministic: no clock, no unseeded randomness; same inputs -> byte-identical OUT (run twice, compare sha).
  Members written: lf_height_map.dds, lf_height_map_lq.dds, lf_normal.dds, terrain.tile_list ...
  (everything else is copied byte for byte, member order and timestamps kept)
```

Every step lists the members it may change. A gate (`G1 MEMBERS`) proves that nothing else moved.
Inputs are pinned with `SHA256SUMS_*` manifests. When a bug appears, you can **bisect it**: any step
can be switched off, and the output is then byte-identical to the run without it.

### 3. Valleys first, mountains between

The height field is grown from a **valley skeleton**. Rivers and roads are laid out first, and
ranges are raised between them. Every river is carved strictly downhill with a valley profile
measured on vanilla. Town pads and wonder foundations are frozen exactly. Logic and art stay in
step: impassable hexes look like mountains, and passable hexes do not (detector D6, *misleading
relief*).

```mermaid
flowchart LR
    A[Design tables<br/>rivers · roads · passes] --> B[Valley skeleton]
    B --> C[Ranges between valleys<br/>smooth-max foot, soft ridges]
    C --> D[Rivers carved downhill<br/>vanilla valley profile]
    D --> E[Freeze towns, wonders,<br/>lake basins]
    E --> F[Derive normals, LQ, CHMF,<br/>mountain decals on new crests]
    F --> G{mapcheck D1–D9<br/>vs vanilla west}
    G -- NOT_WORSE --> H[Next slot]
    G -- WORSE --> X[Revert step, report]
```

### 4. One logic regeneration, not ten

Water, fords, roads and ridges all edit the logic hexes. Each of those steps only writes **masks**.
A single `logic_regen_step.py` then rebuilds `pathfinding.ppd`, `map_data.esf` and the AI's
high-level pathfinder once, at the end. That ended a long run of crashes and stale pathfinding,
caused by steps that each regenerated the logic and overwrote one another.

### 5. Roads are a graph problem

`road_logic.py` reads the road edge masks and keeps only paired edges. It prunes dead-end spurs,
removes duplicate links, and then joins every town group per landmass with a multi-source
Dijkstra. The cost is slope, plus a penalty near existing roads (no parallel duplicates) and near
foreign towns. Big rivers count as sea, and a road crosses them only at a ford.
`plan_rivers.py` builds small rivers as **downhill trees of vanilla 2×2 river pieces**: one piece per
logic hex, with ports in hex directions.

### 6. Gates before eyes

<p align="center"><img src="docs/images/gates.jpg" alt="City gates where guardians inspect map scrolls" width="80%"></p>

| Detector | Catches | Vanilla calibration |
|---|---|---|
| D1 | snow on desert or subtropical ground | west desert: 0 snow clusters |
| D2 | jagged, stair-stepped coastlines | west coast profile |
| D3 | steep slopes outside mountains and banks | west > 56° clusters |
| D4 | fragments: lone mounds, islets, puddles | west counts |
| D5 | floating or buried props, stray wall pieces | west footprint margins |
| D6 | impassable-but-flat, passable-but-alpine | west relief by logic class |
| D7 | hard visible edges (everything must feather) | west edge sharpness |
| D8 | lake basins whose drawn water ≠ logic water | west lakes |
| D9 | water vs decal z-fighting, black river bands | west overlaps |

`compare.py` then compares a candidate with its base across 23 numbers. The verdict is
`MAPCHECK_VS_BASE NOT_WORSE` or `WORSE`. These numbers only filter. The final judge is a person
looking at the game at the player's camera, next to vanilla.

### 7. How the AI helpers worked

<p align="center"><img src="docs/images/collab.jpg" alt="A master cartographer directing mechanical scribes at a map table" width="80%"></p>

```mermaid
sequenceDiagram
    participant H as Developer
    participant C as Claude (director, reviewer)
    participant W as Codex / Antigravity / GLM (workers)
    participant G as Gates
    H->>C: goal + taste ("look like vanilla, play well")
    C->>W: brief: inputs (sha-pinned), allowed members, gates, done-criteria
    W->>W: build step in its own task folder
    W->>G: run self-gates, write REPORT + SHA256SUMS
    G-->>C: PASS / FAIL lines
    C->>C: rerun gates, read the diff, look at frames
    C->>H: integrate, or send back with the exact failing line
```

The folder names under `out/codex_tasks/` are those work orders. We kept the names because the pinned
manifests and imports point at them.

## Quick start

```bash
git clone https://github.com/chrislitality-svg/all-under-heaven-toolkit.git
cd all-under-heaven-toolkit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest                      # synthetic fixtures only, no game needed
```

Inspect any pack from your own install:

```bash
PYTHONPATH=tools python3 tools/pack.py "<path to>/data.pack" campaign_maps
```

Run the map gate on a campaign-map pack you built:

```bash
python3 tools/mapcheck/mapcheck.py --x my_map.pack --out runs/mine
python3 tools/mapcheck/compare.py runs/mine/mapcheck.json runs/base/mapcheck.json
```

The full terrain pipeline needs inputs extracted from your own game (vanilla terrain, the base map
pack) placed where the `SHA256SUMS_*` manifests expect them. Scripts find the repository root by
themselves. Set `AUH_ROOT` to point them somewhere else, and `ATTILA_DATA_PACK` if your `data.pack`
is not in the default Steam location.

## Repository layout

```text
tools/            pack I/O, mapcheck gates, map11lib coast helpers, RPFM bridge
pytools/          T1–T4 format compilers, hexbuild, HLP, dynamic resources, build_mod orchestrator
s0/tools/         map.hex reader/writer
ref/              ESF reader (CA's LEB128 variant and node tree)
out/codex_tasks/  terrain v2 steps and their libraries (one folder per work order; names are load-bearing)
out/build/        shared libraries the steps import (tiles, normals, trees, markers, geo)
tests/            synthetic-fixture tests: packs, ESF, TGA, coordinate grids, repo hygiene
docs/             architecture, design principles, diagrams, translations
```

<p align="center"><img src="docs/diagrams/grids.svg" alt="The four coordinate grids of one campaign map" width="100%"></p>

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/DESIGN_PRINCIPLES.md](docs/DESIGN_PRINCIPLES.md)

## Limits — please read

- **Research code.** It was built under time pressure by humans and AI working together. Comments
  are partly in Chinese. Many modules carry round suffixes (`_r4`, `_d10`). The latest round is the
  one the manifests pin.
- **Tuned for one map.** The constants (map size 2040×880 hexes, the east starts at hex column 940)
  belong to our map. The methods are general, but the numbers are not.
- **ATTILA only.** Development ran on the Feral macOS build, and the mod ships for Windows. Other Total War
  titles use related but different formats.
- The terrain pipeline cannot run end to end without game-derived inputs, and we cannot ship those.
- Mod content (Lua scripts, database tables, text) is **not** in this release. It may follow later.

## Contributing

Pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md). The short version: one
change per PR, tests pass, a map step stays deterministic and comes with its gate output, and no
game data.

## Credits

- [CampaignMapToolkit / CAIME](https://github.com/TW-Campaign-Map-Modding-Team/CampaignMapToolkit), whose
  exporters our T2–T4 tools port to Python. See [NOTICE](NOTICE).
- [RPFM](https://github.com/Frodo45127/rpfm), used for pack and database work and to cross-check HLP layouts.
- Creative Assembly and Feral Interactive for Total War: ATTILA. This is an unofficial fan project and
  is not affiliated with or endorsed by them.

## License

See [LICENSE](LICENSE) and [NOTICE](NOTICE).

## Contact

Maintainer: **harrypotermac@gmail.com**. Please send security reports by email, not as public issues (see [SECURITY.md](SECURITY.md)).

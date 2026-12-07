# Architecture

The repository has four layers. The [handbook](handbook/README.md) explains the 6-phase method, and [`templates/`](../templates/README.md) + [`skills/`](../skills/total-war-mod-engineering/SKILL.md) package it for drop-in reuse. [`twkit/`](../twkit/README.md) holds the installable CLI and reusable code for any Total War mod: PFH4/PFH5 pack I/O, historical source audit, Lua save-state, the bundler and linter, build-step gates, and release/installer gates. The rest of this page describes the All Under Heaven campaign-map pipeline, which is the largest worked example of the method.

```mermaid
flowchart LR
    subgraph K[twkit CLI: any mod]
        PKIO[pack<br/>PFH4/PFH5] --> SG[design.source_gate<br/>citations &amp; bans]
        SG --> L1[lua.lint &amp; lua.bundle]
        L1 --> L3[lua/savestate<br/>svchunk, svprune]
        DB[db.step_gate<br/>pack in, pack out] --> REL[release gates<br/>pack_check · pins · ps51_gate]
    end
    subgraph P[Map pipeline: ATTILA]
        F[Format compilers] --> TV[Terrain v2 steps] --> MC[mapcheck D1–D9]
    end
    K --> PK[Your mod packs]
    P --> PK
```

## Layers

```mermaid
flowchart TB
    subgraph IN[Inputs]
        G[(Your ATTILA install<br/>vanilla packs, read only)]
        D[Design tables<br/>regions, rivers, roads, lakes]
    end
    subgraph LOGIC[Logic: who owns and who can pass]
        MH[map.hex<br/>maphex.py, hexbuild.py]
        T1[map_data.esf<br/>t1_mapdata.py]
        T2[pathfinding.ppd<br/>t2_ppd.py]
        HLP[hlp_data.esf<br/>hlp.py]
        T3[borders.pbd, trade_routes.ptd<br/>t3_borders_trade.py]
        T4[lookup TGAs<br/>t4_lookup.py]
        DR[dynamic_resources.esf<br/>dynres.py]
    end
    subgraph ART[Art: what the player sees]
        HT[lf_height_map + LQ + CHMF + normals]
        TL[terrain.tile_list<br/>ground, decals, rivers, roads]
        TR[campaign_tree_list]
        SN[snow masks, sea colour]
        PM[prop markers]
    end
    G --> MH
    D --> MH
    MH --> T1 & T2 & T3 & T4 & DR
    T2 --> HLP
    G --> HT
    HT --> TL --> TR --> SN
    HT --> PM
    LOGIC --> PK[[candidate x pack]]
    ART --> PK
    PK --> MC{mapcheck + step gates}
```

## The terrain v2 slot order

| Slot | Script | Writes | Must leave alone |
|---|---|---|---|
| heights | `heights/heights_step_d10.py` → `heights_v10.py` | `lf_height_map` | west of col 940, town pads, wonder discs |
| derive | `heights_derive_step_r4.py` | LQ, CHMF, normals, mountain decals, re-grounded trees and markers | every other member |
| water | coast, bank and ford steps (masks) | water tiles, bank tiles, logic masks | heights |
| roads + rivers | `roads_rivers_step_r3.py --masks-only` | road and river art, road masks | logic members (regenerated later) |
| look | `look_step_r15a.sh` → forest r11/r12, ground r11, snow r2 | tree list, tile list, snow masks | everything else (gate G1) |
| sea | `sea_step_a4.py`, `apply_sea_dds.py` | `lf_sea_colour.dds` | — |
| logic | `logic_regen_step.py` | `map_data`, `pathfinding.ppd`, `hlp_data`, startpos | runs **once**, last |

Each slot prints a final `*_DONE <sha8>` line and exits non-zero on failure. Chains are written with
`set -euo pipefail` and `&&`, so a failed step never lets the next one run on a half-built pack.

## A step's contract

```mermaid
flowchart LR
    B[BASE.pack] --> S[step.py]
    P[(SHA256SUMS inputs)] --> S
    S --> O[OUT.pack]
    S --> R[report.json]
    O --> G1{G1 members<br/>untouched?}
    G1 -->|yes| G2{G2 west<br/>byte-identical?}
    G2 -->|yes| MC{mapcheck<br/>NOT_WORSE?}
    MC -->|yes| OK[accept, pin sha8]
    G1 -->|no| F[FAIL: report line]
    G2 -->|no| F
    MC -->|no| F
```

## Coordinate systems

See [diagrams/grids.svg](diagrams/grids.svg). `tools/mapcheck/mc_common.py` holds the conversions
(`hex_to_px`, `px_to_hex`, `hex_to_tile`, `tile_to_hex`), and `tests/test_mapcheck_geometry.py`
tests them both ways.

## Format notes

The format tools carry their layout notes in their own docstrings:

- `tools/pack.py`: PFH4 header, index with optional per-entry timestamps, payload order.
- `ref/esf_v2.py`: ESF nodes and CA's LEB128 variant (most significant group first).
- `pytools/t2_ppd.py`: `pathfinding.ppd`. Hex cells are 8 bytes (six edge bytes, tile group, hex
  type), then movement costs, tile groups, passable edges, beaches and HLCI connections.
- `pytools/hlp.py`: `hlp_data.esf`. The inter-region distance tables are fixed at 256×256.
- `pytools/t1_mapdata.py`: `map_data.esf` REGION_DATA, including recomputed adjacency and weights,
  checked against vanilla's stored values.
- `pytools/t4_lookup.py`: the lookup TGA pair. Sizes, nearest-neighbour resampling and palette
  order follow the C# exporter exactly.

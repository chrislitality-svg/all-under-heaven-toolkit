# Phase 2: Historical Source Collection & Audit

- **Start moment (Anchor Rule)**: `<YYYY / Season>` — Nothing that did not exist at the start year appears without an explicit, documented gameplay exception.
- **Period scope**: `<start year – end year>`

## 1. Source Table Schema (`design/*.csv`)

Every design table (factions, characters, regions, units, buildings, events, missions) must include:

```csv
id,name,era_year,status,source,notes
evt_example_01,Example Event,395,verified,"<Work, Chapter / Scroll, short quote>",
evt_example_02,Unsure Detail,395,to_verify,,"Conflicting age in two chronicles"
```

- `source`: primary work, chapter/section, or verified scholarly citation. Empty on active (`verified`) rows fails `twkit source-gate`.
- `status`: `verified` | `to_verify` | `rejected` | `gameplay_exception`. Unverified rows stay parked out of build output.

## 2. Banned-Term & Anachronism Lists (`design/ban_*.txt`)

Maintain explicit plain-text ban-lists (one term per line, optional `term<TAB>reason`):
- `ban_posthumous_names.txt` — posthumous / temple names that living rulers must never carry.
- `ban_late_places.txt` — administrative names created decades after the start date.
- `ban_late_titles.txt` — anachronistic ranks, offices, or vocabulary.

## 3. Conflict & Gameplay Exception Log

| ID | Topic | Conflicting sources | Decision & rationale | Owner |
|---|---|---|---|---|
| HIST-001 | | | | |

## 4. Offline Verification Gate

Run on every edit to design tables, drafts, or `.loc` files:

```bash
twkit source-gate design/ \
    --required-cols id,name,source \
    --id-col id \
    --status-col status \
    --ban-list design/ban_posthumous_names.txt \
    --ban-list design/ban_late_places.txt
```

Before release freeze, add `--fail-on-pending` so zero `to_verify` rows ship unintentionally.

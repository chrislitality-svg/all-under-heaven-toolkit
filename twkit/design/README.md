# `twkit.design` — Historical Source & Design Audit Gates

Offline checks for Phase 2 (source collection & historical review) and Phase 3 (design tables & loc text).

## `source_gate.py`

Audits design tables (`.csv`, `.tsv`), text drafts (`.txt`, `.md`), and Total War `.loc` files:

1. **Required columns & unique IDs**: verifies every design CSV/TSV defines declared columns and optional unique non-empty IDs.
2. **Every row has a source**: checks that every non-pending row cites a historical or design source in `--source-col` (default `source`). Rows explicitly marked with `--status-col` = `--pending-status` (e.g. `to_verify`) are counted separately (and fail when `--fail-on-pending` is set).
3. **Anachronism / posthumous-name / banned-term scan**: scans CSV text columns, `.loc` texts, and `.txt`/`.md` files against one or more `--ban-list` files (`term` or `term<TAB>reason` per line). By default, the `--source-col` column itself is skipped so citing a later chronicle (such as *Jin Shu*) does not false-positive; pass `--scan-source-col` to scan it too.
4. **Zero-checked fail-safe**: fails if zero files or zero rows are inspected.

### Usage

```bash
twkit source-gate design/events.csv design/factions.csv \
    --required-cols id,name,source --id-col id \
    --ban-list design/posthumous_names.txt \
    --ban-list design/late_terms.txt
```

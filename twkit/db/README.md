# twkit.db.step_gate

A gate for one build step that adds files to a mod pack. Give it the pack the step started from and the pack it
wrote. It passes only if the step was purely additive and tidy. Standard library only, Python 3.10+; reads PFH4
packs with [`tools/pack.py`](../../tools/pack.py).

```bash
python -m twkit.db.step_gate BASE.pack OUT.pack --tag zz_mymod_int_area
python -m twkit.db.step_gate BASE.pack OUT.pack --tag zz_mymod_int_area \
    --key-prefix att_fact_ --key-exclude att_fact_group_ --key-table-glob 'db/factions_tables/*' \
    --ref-pack "$GAME/data/data.pack" --font extracted/font/my_font.cuf
```

Exit status: 0 PASS, 1 FAIL, 2 bad arguments or unreadable input.

## Checks

1. **Nothing removed.** Every entry of BASE is still in OUT.
2. **Nothing changed.** Entries in both packs are byte-identical. Add your own table fragment instead of editing
   another step's.
3. **Tagged.** Every new entry's file name contains `--tag`, so any file traces back to the step that wrote it.
4. **Keys exist** (with `--key-prefix`, a regex). Keys with that prefix in new entries under `--ref-glob`
   (default `db/*`) must be defined in a table matching `--key-table-glob` in BASE, OUT or a `--ref-pack`.
   Pass the game's own data pack as `--ref-pack` so vanilla keys count. A row that names a missing faction
   can crash the game while it builds the campaign. The scan needs no schema: DB strings are u16-length
   prefixed, and each regex hit is cut to that length so a following length byte that looks like a letter is
   not read as part of the key.
5. **Glyphs** (with `--font`). Characters at or above `--glyph-min` (default U+0080) in OUT's `.loc` texts that
   the `.cuf` font cannot draw and that were not already missing in BASE. Missing glyphs render as nothing, with
   no error. Without `--font` this check is skipped and the report says `font: skipped`. The `.cuf` lookup
   (u16 glyph index per code point from byte 32, 0xFFFF absent) was verified on ATTILA fonts only.

Globs match lower-cased paths with forward slashes; `*` also matches `/`.

## From Python

```python
from twkit.db.step_gate import GateOptions, check_step, format_report

res = check_step("base.pack", "out.pack", GateOptions(tag="zz_mymod_int_area", key_prefix="att_fact_"))
print(format_report(res, GateOptions(tag="zz_mymod_int_area")))
assert res.passed, res.failures
```

## What this changes

<!-- One or two sentences. Link the issue: "Fixes #123". -->

## Why

## How I checked it

- [ ] `pytest` passes locally
- [ ] `ruff check .` passes
- [ ] For a map step: same inputs give a byte-identical output when run twice (sha256 of the output pack)
- [ ] For a map step: `tools/mapcheck/mapcheck.py` on the output, and `compare.py` against the base shows no `WORSE` line and no `WEST_BROKEN`
- [ ] No game files, packs, extracted assets, keys or personal paths are included

## Screenshots (map or visual changes)

<!-- Before / after at the same camera, next to a vanilla reference if you can. -->

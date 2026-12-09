# Contributing

Thank you for helping. This toolkit grew fast, and careful contributions make it better for every modder.

## Ground rules

1. **No game data, ever.** Do not commit packs, `.esf`, `.dds`, models, extracted tables or screenshots of
   extracted files. Tools must read the user's own install. CI fails on these file types.
2. **No secrets or personal paths.** No API keys or tokens, and no `/Users/<name>/` paths. Use paths relative
   to the repository root, or `AUH_ROOT` / `ATTILA_DATA_PACK`.
3. **One change per pull request.** Small PRs get reviewed fast. Large ones wait.
4. **Keep steps deterministic.** A map step must produce a byte-identical output when run twice on the same
   inputs. Put the two sha256 values in the PR.
5. **Bring evidence.** For a map step, include the `mapcheck` + `compare.py` output against the base (no `WORSE`,
   no `WEST_BROKEN`). For a visual change, include before/after at the same camera, next to vanilla if you can.
6. **Do not rename task folders** under `out/codex_tasks/`. Manifests and imports point at them. If you add a new
   round of a step, add a new file (`*_r5.py`) instead of editing a pinned one.

## Setup

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pip install --no-deps -e .
ruff check . && ruff check --select E,F,W,I,B,UP tests twkit && ruff format --check tests twkit
pytest && luajit tests/lua/test_savestate.lua && twkit --version
```

## Tests

Tests use small synthetic fixtures built in code (see `tests/`). If your change touches a format tool, add a
round-trip test on a synthetic file. Never add a test that needs game files.

## Commit messages

Use the imperative mood and name the area: `mapcheck: calibrate D3 on west banks`, `pack: reject duplicate paths`.

## How PRs are reviewed

- CI (lint, tests on Linux/macOS/Windows, secret scan) must be green.
- The maintainer (see `.github/CODEOWNERS`) reviews every PR. At least one approval is required to merge.
- Review checks correctness, determinism, the evidence above, and that nothing from the game or anyone's
  machine leaks in.
- We squash-merge to keep `main` readable.

## Code of conduct

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Licence of contributions

By opening a PR you agree that your contribution is released under this repository's [LICENSE](LICENSE).

# Agent Instructions (`total-war-attila-map-mod-toolkit`)

This repository is an engineering toolkit, handbook, and campaign-map pipeline for Total War modding. Follow these rules when modifying code, docs, or tests here, or when adopting `twkit` for a mod project.

## Repository Map

- `twkit/` — Reusable pure-Python + Lua 5.1 library (`pack`, `design.source_gate`, `lua.lint`, `lua.bundle`, `lua.savestate`, `db.step_gate`, `release.{pack_check,pins,ps51_gate}`, `cli`).
- `docs/handbook/` — 11-chapter Mod Engineering Handbook (`00-feasibility.md` through `10-working-with-ai-agents.md`).
- `templates/` — Stage-by-stage templates (`01-feasibility-study.md` through `07-release-checklist.md`).
- `skills/` — Portable Agent Skill (`skills/total-war-mod-engineering/SKILL.md`).
- `tools/` — ATTILA pack/map utilities, `mapcheck/` (D1–D9), `map11lib/`, `watchdog/`.
- `pytools/`, `ref/`, `s0/`, `out/codex_tasks/`, `out/build/` — ATTILA campaign-map binary compilers and terrain v2 steps.
- `tests/` — Synthetic-fixture pytest suite and `tests/lua/test_savestate.lua`.

## Mandatory Guardrails

1. **Zero game data or binaries**: Never commit `.pack`, `.esf`, `.dds`, `.hex`, `.ppd`, `.pbd`, `.ptd`, `.npy`, `.npz`, `.rigid_model_v2`, `.variantmeshdefinition`, `.dll`, `.dylib`, `.so`, or `.exe` files.
2. **Zero secrets or machine paths**: Never hardcode personal paths (`/Users/...`, `/home/...`, `C:\Users\...`), emails, or tokens (`tests/test_repo_hygiene.py` enforces this in CI).
3. **Do not rename pinned folders**: Keep directory names under `out/codex_tasks/` intact; manifests and imports reference them.
4. **Keep `tools/pack.py` backward-compatible**: Legacy map scripts and `tests/test_pack.py` rely on it. New reusable pack features belong in `twkit/pack.py`.
5. **Deterministic & atomic outputs**: File writers must write to a sibling temp file and rename atomically (`os.replace`), with no unseeded randomness or embedded clocks.
6. **Verify every change offline before claiming done**:
   ```bash
   pytest
   ruff check .
   ruff check --select E,F,W,I,B,UP tests twkit
   ruff format --check tests twkit
   luajit tests/lua/test_savestate.lua
   twkit --version && twkit --help
   ```
7. **One purpose per PR**: Never push directly to `main`; use feature branches and pull requests.

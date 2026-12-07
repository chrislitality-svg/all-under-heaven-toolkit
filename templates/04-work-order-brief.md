# Phase 4: Work-Order Brief

Copy and fill every field before assigning work to a subagent, external AI worker, or contributor. A vague brief produces plausible code that breaks integration.

## 1. Task Identity & Ownership
- **Task ID / Lane**: `<e.g. MAP-042 / Phase 4A Terrain>`
- **Owner / Reviewer**: `<worker> / <integrator>`
- **Isolated workspace**: `<task directory; never read another worker's mutable folder directly>`

## 2. Pinned Inputs (SHA256 Locked)
Copy inputs into this task's `inputs/` directory and pin with `twkit pins create`:
- `BASE_PACK`: `<filename>` (`sha256: <...>`)
- `REF_PACK / VANILLA`: `<filename>` (`sha256: <...>`)
- `DESIGN_DATA`: `<filename>` (`sha256: <...>`)

Rule: **Never edit a pinned input in place.** If an input must change, request a new versioned filename.

## 3. Allowed Scope & Non-Goals
- **Pack members / files allowed to write**:
  - `<exact paths or glob>`
- **Protected regions / files (must remain byte-identical)**:
  - `<e.g. west of col 940, logic files (map_data, ppd, hlp), existing DB tables>`
- **Explicit non-goals (do NOT touch)**:
  - `<e.g. do not rebuild startpos; do not modify git main; do not run live game>`

## 4. Feature Switch & Determinism Contract
- **Env switch** (if applicable): `<MYMOD_FEATURE=1|0>` — with switch off, output must be byte-identical to base.
- **Determinism**: running the step script twice on the same inputs must produce the exact same SHA256.

## 5. Required Gates & Definition of Done
List the exact commands that must exit 0 before handover:
- [ ] `twkit step-gate ...` / `twkit lua-lint ...` / `twkit source-gate ...` / `mapcheck ...`
- [ ] Two-run determinism SHA256 match
- [ ] Side-by-side preview sheet (`before | after | vanilla`) if visual
- [ ] Deliver `REPORT.md` using [`05-delivery-report.md`](05-delivery-report.md) + `SHA256SUMS`

**Escalation rule**: If blocked after 2 failed attempts or if a requirement conflicts with a pinned input, stop and report `NEEDS DIRECTOR: <reason>` instead of improvising outside scope.

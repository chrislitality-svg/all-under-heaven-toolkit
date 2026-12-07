# Phase 4/5: Delivery Report (`REPORT.md`)

Workers deliver **verifiable evidence**, not claims. Every line here must be reproducible by the integrator.

## 1. Summary
- **Task ID**: `<ID>`
- **Script / entry point**: `<path/to/step.py>`
- **Output artifact(s) & SHA256**:
  - `<out/my_step.pack>`: `<full 64-char sha256>`
- **Manifest**: `SHA256SUMS` generated via `twkit pins create`

## 2. Determinism Proof (Two-Run Check)
```text
Run 1 sha256: <sha256>
Run 2 sha256: <sha256>
Match: YES / NO
```

## 3. Gate Outputs (Exact Command + Final Lines)
Paste the exact commands run and their unedited output summaries:

- **Input pin verification**:
  ```bash
  twkit pins verify inputs/SHA256SUMS
  # expected=N verified=N ... PINS PASS
  ```
- **Step / Lint / Map / Release gate**:
  ```bash
  # command + PASS line
  ```
- **Protected / logic invariance check** (for art-only changes):
  ```text
  Untouched members / west control / ppd logic: BYTE-IDENTICAL
  ```

## 4. Diff & Visual Summary
- **Entries added / modified**: `<count and exact names>`
- **Side-by-side comparison** (if visual): `<link to before | after | vanilla sheet at same camera & 1x zoom>`

## 5. Caveats, Waivers, or Open Questions
- `<List any parked rows, known baseline noise, or items requiring human judgement (L6).>`
- **Unfinished items** (if stopped early): `<honest list; never mark incomplete work as done>`

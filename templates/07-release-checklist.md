# Phase 5 & 6: Pre-Release & Clean-Machine Checklist

No release candidate ships until every box below has a recorded command output from the **final** pack set.

## 1. Build Reproducibility & Hygiene (Phase 5)
- [ ] **Clean-room full-chain dry-run**: rebuilt from pinned `SHA256SUMS` inputs in a fresh staging folder with no fallback paths.
- [ ] **Historical & text freeze**: `twkit source-gate ... --fail-on-pending` passes with 0 `to_verify` rows shipped.
- [ ] **Script checks**: `twkit lua-lint ...` passes; LuaJIT mock + `svchunk` >64 KB state tests pass; every debug/log switch is off for release.
- [ ] **Pack integrity & collision check**:
  ```bash
  twkit pack-check release_dir/ --require-type movie --json
  ```
  Zero unreadable, incoherent, wrong-type, or duplicate internal paths across the shipset.
- [ ] **Release manifest & stray-file scan**:
  ```bash
  twkit pins create release_dir/ -o release_dir/SHA256SUMS --base-dir release_dir
  twkit pins verify release_dir/SHA256SUMS --strict-extra release_dir
  ```
- [ ] **Windows installer scripts** (if shipping `.ps1`/`.bat`):
  ```bash
  twkit ps-gate release_dir/installers/ --fail-on warning
  ```
- [ ] **Secret & personal-path sweep**: zero `/Users/...`, `/home/...`, `C:\Users\...`, keys, or test harnesses inside the release folder or archives.

## 2. Layered Verification (Phase 6: L0–L6)
- [ ] **L0–L3 offline gates**: `mapcheck` `NOT_WORSE` (vanilla half scores 0), `KEYREG` pass, full-install player-eye audit pass (recruitability, tech tree, loc completeness, font glyphs).
- [ ] **L4 game automation**: attack sweep, siege load, naval landing, spawn clusters, and multi-turn save/load soak passed under quiet foreground load (`tools/watchdog/fg_load.sh`).
- [ ] **L5 visual diff & vanilla twins**: post-hook settlement, terrain, unit, and icon frames checked side-by-side against retail vanilla at the same camera, season, and turn.
- [ ] **L6 human sign-off**: project owner approved aesthetics and any global trade-offs.

## 3. Clean-Machine Install & Rollback Test
- [ ] Installed on a clean profile/machine using the shipped installer/instructions (including Workshop staging if applicable).
- [ ] Verified campaign launch, turn 1–3 stability, and clean uninstall/rollback restoring original game files byte-for-byte.
- [ ] Release tag, changelog, and `SHA256SUMS` archived; last known-good prior build retained until hotfix window closes.

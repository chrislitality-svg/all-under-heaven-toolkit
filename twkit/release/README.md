# `twkit.release` — Packaging, Pinning, and Installer Gates

Offline release-readiness gates for Phase 5 (integration, audit, and packaging):

- **`pack_check.py`** (`twkit pack-check`): checks a shipset of `.pack` files for PFH4/PFH5 validity, file coherence, pack type (e.g. `movie`), and cross-pack duplicate paths ("one path, one pack").
- **`pins.py`** (`twkit pins`): creates and verifies deterministic `SHA256SUMS` manifests, optionally rejecting any unpinned stray file in a staging or release folder (`--strict-extra`).
- **`ps51_gate.py`** (`twkit ps-gate`): pure-Python static check that verifies Windows release `.ps1`/`.psm1`/`.psd1` installers work on default **PowerShell 5.1** (catches PS7-only `&&`/`||`, `??`/`??=`, ternary `? :`, `-Parallel`/`-AsHashtable`, missing UTF-8 BOM for non-ASCII, and `Tee-Object` UTF-16 traps) and `.bat`/`.cmd` files are ASCII with CRLF line endings.

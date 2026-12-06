#!/bin/bash
# Run a heavy offline job politely (quality_system M1b, 12-03).
# Usage: tools/watchdog/heavy.sh <command...>
# - macOS background QoS (efficiency cores, lowest I/O) + nice 15, so a running game keeps the P-cores.
# - While the game runs, cap worker pools via XIYU_MAX_WORKERS=4 (scripts that spawn pools should read it).
if pgrep -x "Total War ATTILA" >/dev/null; then export XIYU_MAX_WORKERS=4; else export XIYU_MAX_WORKERS=${XIYU_MAX_WORKERS:-12}; fi
exec taskpolicy -b nice -n 15 "$@"

#!/bin/bash
# Foreground CPU load in cores: sum of %CPU of processes with nice < 10, excluding the game itself.
# Heavy background jobs run through heavy.sh (nice 15 + background QoS on efficiency cores), so they
# inflate the 1-min load average without starving the game. Use this metric to gate live game tests.
# Usage: tools/watchdog/fg_load.sh [game_process_pattern]
GAME_PAT="${1:-${TW_GAME_PATTERN:-Total War}}"
ps -Ao nice=,pcpu=,comm= | awk -v pat="$GAME_PAT" '$1 < 10 && $0 !~ pat {s += $2} END {printf "%.1f\n", s/100}'

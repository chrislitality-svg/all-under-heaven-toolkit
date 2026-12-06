#!/usr/bin/env python3
"""Sea <-> land flips in the two logic hexes (hex side only), with c42 logic.py's tested patch_hex.

usage: flip_hex.py HEX_IN PPDSRC_IN FLIPS.csv HEX_OUT PPDSRC_OUT

FLIPS.csv (c42 format): q,r,old_class,new_class,donor_q,donor_r,new_region[,old_ppd_class]
  each flipped cell takes the donor cell's 16 bytes (region id, ground, climate...), then: roads/river bits cleared,
  class = new_class, slot none; the donor must be a passable non-slot cell of new_region.
Runs EARLY in the v2 pipeline (after the water step, before the roads step) so later steps plan on the new land.
The map_data side (region areas, counts, links) is done once in logic_regen_step.py --flips FLIPS.csv.
Only hex cols >= 940 may flip. Last line FLIP_HEX_DONE <hex sha8> <ppdsrc sha8>.
"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[2])  # repo root
import csv
import hashlib
import sys
from pathlib import Path

R = Path(_AUH_ROOT + '')
sys.path[:0] = [str(R / 'out/codex_tasks/c42_editor_v2/out/buildlib'), str(R / 'out/codex_tasks/c42_editor_v2/out/source'),
                str(R / 'tools'), str(R / 'pytools')]
sys.dont_write_bytecode = True


def read_flips(path):
    rows = list(csv.DictReader(open(path, encoding='utf-8')))
    return {(int(x['q']), int(x['r'])): x for x in rows}


def main():
    hin, pin, fl, hout, pout = (Path(x) for x in sys.argv[1:6])
    for o in (hout, pout):
        if o.exists():
            sys.exit(f'FLIP_HEX_FAIL output exists {o}')
    flips = read_flips(fl)
    bad = sorted(c for c in flips if c[0] < 940)
    if bad:
        sys.exit(f'FLIP_HEX_FAIL flips west of hex col 940: {bad[:5]}')
    import logic
    logic.patch_hex(hin, hout, flips)
    logic.patch_hex(pin, pout, flips, ppd=True)
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()[:8]  # noqa: E731
    print('FLIP_HEX_DONE', sha(hout), sha(pout), 'cells', len(flips))


if __name__ == '__main__':
    main()

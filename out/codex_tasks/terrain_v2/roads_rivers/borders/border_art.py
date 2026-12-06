#!/usr/bin/env python3
"""12-04 (M3 cand_roads_b1 B01 FAIL): the drawn region / faction border did not move after the c42 region flips.
The campaign draws borders from display/borders/borders.pbd and colours / picks regions through main_attila_lookup.tga;
logic_regen only rewrites map_data / ppd / hlp / startpos, so a region flip left both files on the old line.

usage: border_art.py BASE.pack HEX OUT_DIR [--flips FLIPS.csv]

Writes OUT_DIR/main_attila_lookup.tga and OUT_DIR/borders.pbd for HEX (the final logic hex of the step):
  lookup  : BASE's header + palette (region colours, unchanged), pixels = pytools/t4_lookup.py's CAIME port
            (region id per hex, 255 above 254, nearest-neighbour resample) of HEX
  borders : pytools/t3_borders_trade.py BordersGenerator (CAIME parity, matrix attila) of HEX
The minimap lookup is left as it is (its pixels do not follow t4's mapping even on the base hex; minimap-scale only).
Reports the lookup pixels and pbd border groups that differ from BASE. With --flips, checks that every flipped cell's
lookup pixel at its centre carries its new region. Last line BORDER_ART_DONE <lookup sha8> <pbd sha8> | exit 1.
"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[4])  # repo root
import argparse
import csv
import hashlib
import sys
from pathlib import Path

A = _AUH_ROOT + ''
sys.path.insert(0, A + '/tools')
sys.path.insert(0, A + '/pytools')
sys.dont_write_bytecode = True
from pack import Pack  # noqa: E402
import t4_lookup as T4  # noqa: E402
import t3_borders_trade as T3  # noqa: E402

PRE = 'campaign_maps\\xiyu_attila_map\\'
LOOKUP = PRE + 'main_attila_lookup.tga'
PBD = PRE + 'display\\borders\\borders.pbd'
HDR = 18 + 768


def sha8(b):
    return hashlib.sha256(b).hexdigest()[:8]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('base')
    ap.add_argument('hex')
    ap.add_argument('out')
    ap.add_argument('--flips')
    a = ap.parse_args()
    p = Pack(a.base)
    E = {e['name']: e for e in p.entries}
    lk0 = p.read(E[LOOKUP])
    pbd0 = p.read(E[PBD])
    m = T4.load_map(a.hex)
    W, H = m.width, m.height
    idx = [m.decode(i)['region'] for i in range(m.capacity)]
    idx = [r if r < 256 else 255 for r in idx]
    w, h = int(T4.LOOKUP_RATIO_WIDTH * W), int(T4.LOOKUP_RATIO_HEIGHT * H)
    px = T4.nearest_neighbour_bytes(idx, W, H, w, h)
    if len(lk0) != HDR + w * h + 26:
        sys.exit(f'BORDER_ART_FAIL base lookup size {len(lk0)} != {HDR + w * h + 26} ({w}x{h})')
    if int.from_bytes(lk0[12:14], 'little') != w or int.from_bytes(lk0[14:16], 'little') != h:
        sys.exit('BORDER_ART_FAIL base lookup header size differs from t4 ratios')
    lk = lk0[:HDR] + px + lk0[HDR + w * h:]
    nd = sum(1 for x, y in zip(px, lk0[HDR:HDR + w * h]) if x != y)
    print(f'lookup {w}x{h}: {nd} pixels differ from BASE')
    bad = 0
    if a.flips:
        n = 0
        for row in csv.DictReader(open(a.flips, encoding='utf-8')):
            q, r = int(row['q']), int(row['r'])
            want = idx[r * W + q]
            x, y = int((q + 0.5) * w / W), int((r + 0.5) * h / H)
            got = px[y * w + x]
            n += 1
            if got != want:
                bad += 1
                if bad <= 5:
                    print('FLIP_PIXEL_MISMATCH', q, r, 'want', want, 'got', got)
        print(f'flipped cells checked {n}, lookup mismatches {bad}')
    gen = T3.BordersGenerator(T3.MapHex(a.hex), T3.MATRICES['attila'])
    pbd = T3.write_pbd(gen.export())
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'main_attila_lookup.tga').write_bytes(lk)
    (out / 'borders.pbd').write_bytes(pbd)
    (out / 'base_borders.pbd').write_bytes(pbd0)
    print(f'borders.pbd {len(pbd0)} -> {len(pbd)} bytes, {sha8(pbd0)} -> {sha8(pbd)}')
    if bad:
        sys.exit(f'BORDER_ART_FAIL {bad} flipped cells not on their new region in the lookup')
    print('BORDER_ART_DONE', sha8(lk), sha8(pbd))


if __name__ == '__main__':
    main()

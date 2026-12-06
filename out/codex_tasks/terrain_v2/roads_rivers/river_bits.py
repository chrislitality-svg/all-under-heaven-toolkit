#!/usr/bin/env python3
"""River logic bits (hex b[4] & 0x3F = map_data grid byte 6) on the east small/medium decal rivers, vanilla style.
Control 12-03: a separate step, off unless asked (roads_rivers_step.py --river-bits).

usage: river_bits.py HEX_IN PPDSRC_IN RIVER_EDITS.json HEX_OUT PPDSRC_OUT [--json REPORT] [--skip-towns]

Vanilla rule (west, measured on hex_r7f, cols < 1016; docs/playbook/engine_formats.md 11-16 riverAB):
  - a river is a CHAIN of river cells; each cell's bits mark the two edges the river enters and leaves by
    (10,495 of 10,770 cells have 2 bits, 174 sources 1 bit, 101 confluences 3 bits, none 4+);
  - every bit is mutual (the neighbour carries the opposite bit), except a mouth bit pointing into sea (77 of 83);
  - no 60-degree turns (2-bit cells: 6,541 at 120 degrees, 3,954 straight, 0 sharp);
  - 40% of vanilla river cells are impassable (hextype order impassable > river), 42 are town cells, 179 roads.
  The engine reads the byte at runtime (riverAB: cross-river bits froze armies), the ppd turns river cells into
  HT_RIVER (t2_ppd.update_hex_types) with the river step cost.

What this writes: the chain of hexes under each river's decals (river_edits.json polylines[*].hexes, the same
cells apply_rivers.py drew 2x2 pieces on), sharp turns cut, consecutive hexes linked by mutual bits, the mouth
bit into the water cell (end.kind water), tributary -> parent cell (end.kind junction), seam -> west cell.
Sea cells (kind 1) get no bits. Wall-river cells (impassable) keep their bits as in vanilla, so ford gaps in a
wall are river cells. Only hex cols >= 940; both hexes get the same bits. Last line RIVER_BITS_DONE <sha8> <sha8>.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from roadgraph import nb, ROWS, WIDTH  # noqa: E402

C0 = 940


def load(path):
    sys.path.insert(0, _AUH_ROOT + '/out/codex_tasks/c42_editor_v2/out/source')
    from hexbuild_1016 import MapHex16
    hx = MapHex16.load(path)
    return hx, np.frombuffer(hx.cells, 'u1').reshape(ROWS, WIDTH, 16).copy()


def dir_to(a, b):
    for d in range(6):
        if nb(a[0], a[1], d) == tuple(b):
            return d
    return None


def clean_chain(hexes):
    """dedupe, check adjacency, cut loops and 60-degree turns (h[i-1] next to h[i+1] -> drop h[i])."""
    ch = []
    for h in hexes:
        h = (int(h[0]), int(h[1]))
        if ch and ch[-1] == h:
            continue
        if h in ch:
            ch = ch[:ch.index(h) + 1]
            continue
        ch.append(h)
    gaps = [(ch[i], ch[i + 1]) for i in range(len(ch) - 1) if dir_to(ch[i], ch[i + 1]) is None]
    changed = True
    while changed and len(ch) > 2:
        changed = False
        for i in range(1, len(ch) - 1):
            if dir_to(ch[i - 1], ch[i + 1]) is not None:
                del ch[i]
                changed = True
                break
    return ch, gaps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('hex_in')
    ap.add_argument('ppdsrc_in')
    ap.add_argument('edits')
    ap.add_argument('hex_out')
    ap.add_argument('ppdsrc_out')
    ap.add_argument('--json')
    ap.add_argument('--skip-towns', action='store_true', help='no bits on town footprint cells (slot >= 0)')
    a = ap.parse_args()
    for o in (a.hex_out, a.ppdsrc_out):
        if Path(o).exists():
            sys.exit(f'RIVER_BITS_FAIL output exists {o}')
    hx, A = load(a.hex_in)
    px, B = load(a.ppdsrc_in)
    pl = json.load(open(a.edits, encoding='utf-8'))['polylines']
    kind = A[..., 0] & 3
    slot = (A[..., 2] >> 4).astype(int) - 1
    bits = np.zeros((ROWS, WIDTH), np.uint8)
    rep = {'rivers': {}, 'gaps': [], 'dropped': Counter()}

    def ok(c):
        q, r = c
        if q < C0 or kind[r, q] == 1:
            return False
        if a.skip_towns and slot[r, q] >= 0:
            return False
        return True

    def link(c, n, one_way=False):
        d = dir_to(c, n)
        if d is None:
            rep['dropped']['not adjacent'] += 1
            return
        if not ok(c):
            return
        if one_way or not ok(n):
            if not one_way and kind[n[1], n[0]] != 1 and n[0] >= C0:
                rep['dropped']['into a skipped cell'] += 1
                return
            bits[c[1], c[0]] |= 1 << d
            return
        bits[c[1], c[0]] |= 1 << d
        bits[n[1], n[0]] |= 1 << ((d + 3) % 6)

    def sharp_with(c, d):
        """would a bit d on c make a 60-degree turn with c's existing bits?"""
        m = int(bits[c[1], c[0]])
        return any(m >> e & 1 and (d - e) % 6 in (1, 5) for e in range(6))

    def mouth(ch, d0):
        """vanilla mouths: the last river cell points into a sea cell (77 of 83). Decal ends on a logic-land
        'water' (lake art, the 黄河 channel shoulder) step on to a sea cell when one is 1-2 hexes away,
        otherwise the river ends there like a source (1 bit)."""
        last = ch[-1]
        if not ok(last):
            return
        order = ([d0] if d0 is not None else []) + [d for d in range(6) if d != d0]
        for d in order:
            n = nb(last[0], last[1], d)
            if n and kind[n[1], n[0]] == 1 and not sharp_with(last, d):
                bits[last[1], last[0]] |= 1 << d
                rep['mouth']['sea'] += 1
                return
        for d in order:
            n = nb(last[0], last[1], d)
            if not n or n in ch or not ok(n) or bits[n[1], n[0]] or sharp_with(last, d):
                continue
            for e in range(6):
                s = nb(n[0], n[1], e)
                if s and kind[s[1], s[0]] == 1 and (e - (d + 3)) % 6 not in (1, 5):
                    bits[last[1], last[0]] |= 1 << d
                    bits[n[1], n[0]] |= (1 << ((d + 3) % 6)) | (1 << e)
                    rep['mouth']['sea+1'] += 1
                    return
        rep['mouth']['ends inland'] += 1

    rep['mouth'] = Counter()
    for name, v in pl.items():
        ch, gaps = clean_chain(v['hexes'])
        rep['gaps'] += [(name, g) for g in gaps]
        for i in range(len(ch) - 1):
            link(ch[i], ch[i + 1])
        end = v.get('end') or {}
        last = ch[-1]
        tgt = nb(last[0], last[1], end['dir']) if 'dir' in end else None
        if end.get('kind') == 'junction':
            tgt = tuple(end['hex'])
        if end.get('kind') == 'water':
            mouth(ch, end.get('dir'))
        elif tgt is not None:
            link(last, tgt)
        rep['rivers'][name] = {'hexes': len(v['hexes']), 'chain': len(ch), 'end': end.get('kind')}

    # vanilla has no 4+ bit cells
    nb_bits = np.vectorize(lambda m: bin(int(m)).count('1'))(bits)
    over = int((nb_bits > 3).sum())
    if over:
        sys.exit(f'RIVER_BITS_FAIL {over} cells with 4+ river bits')
    east = np.zeros((ROWS, WIDTH), bool)
    east[:, C0:] = True
    for arr in (A, B):
        old = arr[..., 4]
        new = np.where(east, (old & 0xC0) | bits, old)
        arr[..., 4] = new
    cells = int((bits != 0).sum())
    rr, qq = np.nonzero(bits)
    impass = int(((A[..., 2] & 8)[rr, qq] != 0).sum())
    towns = int((slot[rr, qq] >= 0).sum())
    roads = int(((A[..., 3] & 0x7E)[rr, qq] != 0).sum())
    # mutual check
    nonmut = Counter()
    for r, q in zip(rr, qq):
        m = int(bits[r, q])
        for d in range(6):
            if m >> d & 1:
                n = nb(int(q), int(r), d)
                if n and not (int(bits[n[1], n[0]]) >> ((d + 3) % 6) & 1):
                    nonmut['to sea' if kind[n[1], n[0]] == 1 else ('to west' if n[0] < C0 else 'other')] += 1
    sharp = 0
    for r, q in zip(rr, qq):
        ds = [d for d in range(6) if int(bits[r, q]) >> d & 1]
        if len(ds) == 2 and (ds[1] - ds[0]) % 6 in (1, 5):
            sharp += 1
    rep.update(cells=cells, bits=dict(Counter(int(x) for x in nb_bits[rr, qq])), impassable=impass, town_cells=towns,
               road_cells=roads, non_mutual=dict(nonmut), sharp=sharp, dropped=dict(rep['dropped']))
    for arr, hxo, out in ((A, hx, a.hex_out), (B, px, a.ppdsrc_out)):
        hxo.cells = bytearray(arr.tobytes()) if isinstance(hxo.cells, bytearray) else arr.tobytes()
        hxo.save(out)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()[:8]  # noqa: E731
    print('cells', cells, 'bits', rep['bits'], 'impassable', impass, 'town', towns, 'road', roads,
          'non-mutual', rep['non_mutual'], 'sharp', sharp, 'gaps', len(rep['gaps']), 'dropped', rep['dropped'], 'mouths', dict(rep['mouth']))
    if rep['non_mutual'].get('other') or sharp:
        sys.exit('RIVER_BITS_FAIL non-mutual bits or sharp turns')
    print('RIVER_BITS_DONE', sha(a.hex_out), sha(a.ppdsrc_out))


if __name__ == '__main__':
    main()

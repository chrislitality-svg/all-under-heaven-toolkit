#!/usr/bin/env python3
"""Open or block single logic cells (impassable bit b[2] & 8) in both logic hexes: the mask step for heights-driven
passability (e.g. the 潼關 corridor that cliff/v2-heights carves, 12-03).

usage: pass_cells.py HEX_IN PPDSRC_IN CELLS.csv HEX_OUT PPDSRC_OUT [--keep CSV]... [--boxes required_links.csv]

CELLS.csv columns: col,row,pass   (pass = 1 open, 0 block); optional 4th column note.
  - only hex col >= 940; sea cells (kind 1) refused; town slot cells refused (a slot is not a mask edit);
  - both hexes get the same change; nothing else in the 16 bytes moves.
Guard (control 12-03, hard rules for blocks): a pass=0 cell is NOT applied, and is listed in HEX_OUT.rejected.csv, when it
  carries a road, is a town slot cell or within 2 hexes of one (town guard zone), is listed in a --keep csv (ford cells and
  landings: fords.csv cells/bank_a/bank_b "col:row;..." columns, bank_keep_hexes.csv col,row), or lies inside a required link's
  pass box (--boxes roads_rivers/required_links.csv via column, e.g. 潼關). Default --keep: water/tables_r7f fords.csv +
  bank_keep_hexes.csv + roads_rivers/road_keep_r4.csv (12-04: every road cell of roads cand_r4; the roads step lays NEW roads after
  this step, and a massif block on one cut the 潼關 road just outside its via box); default --boxes: roads_rivers/required_links.csv. A region split by the remaining blocks still FAILS.
Runs in the mask-step chain BEFORE the roads step (so roads can use the opened cells); the ppd / map_data / HLP side
(including hlp_delta on the changed cells) is done once in logic_regen_step.py.
Last line PASS_CELLS_DONE <hex sha8> <ppdsrc sha8> opened N blocked M.
"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[2])  # repo root
import csv
import hashlib
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, _AUH_ROOT + '/out/codex_tasks/c42_editor_v2/out/source')
sys.dont_write_bytecode = True
from hexbuild_1016 import MapHex16  # noqa: E402


def components(a, region_ids):
    """passable-land components (6-neighbour, t2_ppd parity) per region id -> {region: count}."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'roads_rivers'))
    from roadgraph import nb
    kind = a[..., 0] & 3
    region = ((a[..., 1].astype(np.int32) << 5) | (a[..., 0] >> 3)) - 1
    ok = ((a[..., 2] & 8) == 0) & (kind != 1) & (kind != 3)
    out = {}
    for rg in region_ids:
        cells = set(map(tuple, np.argwhere(ok & (region == rg))[:, ::-1].tolist()))
        n, seen = 0, set()
        for c in cells:
            if c in seen:
                continue
            n += 1
            st = [c]
            seen.add(c)
            while st:
                q, r = st.pop()
                for d in range(6):
                    m = nb(q, r, d)
                    if m and m in cells and m not in seen:
                        seen.add(m)
                        st.append(m)
        out[int(rg)] = n
    return out


HERE = Path(__file__).resolve().parent


def guarded_cells(a, keeps, boxes):
    """cells a block may never land on: roads, town slots + 2-hex ring, ford cells/landings, required-link pass boxes."""
    sys.path.insert(0, str(HERE / 'roads_rivers'))
    from roadgraph import nb
    g = {}
    rr, qq = np.nonzero(((a[..., 3] & 0x7E) >> 1) != 0)
    for r, q in zip(rr.tolist(), qq.tolist()):
        g[(q, r)] = 'road'
    rr, qq = np.nonzero((a[..., 2] >> 4) != 0)
    ring = set(zip(qq.tolist(), rr.tolist()))
    for _ in range(2):
        nxt = set(ring)
        for q, r in ring:
            for d in range(6):
                m = nb(q, r, d)
                if m:
                    nxt.add(m)
        ring = nxt
    for c in ring:
        g.setdefault(c, 'town guard zone')
    for k in keeps:
        for row in csv.DictReader(open(k, encoding='utf-8')):
            if 'col' in row and 'row' in row and row['col'] and row['row']:
                g.setdefault((int(row['col']), int(row['row'])), 'keep ' + Path(k).name)
            for f in ('cells', 'bank_a', 'bank_b'):
                for t in (row.get(f) or '').split(';'):
                    if ':' in t:
                        q, r = t.split(':')
                        g.setdefault((int(q), int(r)), f'ford {row.get("ford_id", "")} {f}')
    if boxes and Path(boxes).exists():
        for row in csv.DictReader(open(boxes, encoding='utf-8')):
            v = [int(x) for x in (row.get('via') or '').split(':') if x]
            if len(v) == 4:
                for q in range(min(v[0], v[2]), max(v[0], v[2]) + 1):
                    for r in range(min(v[1], v[3]), max(v[1], v[3]) + 1):
                        g.setdefault((q, r), 'required link ' + row['name'])
    return g


def main():
    import argparse
    ap = argparse.ArgumentParser()
    for x in ('hin', 'pin', 'cl', 'hout', 'pout'):
        ap.add_argument(x)
    ap.add_argument('--keep', action='append')
    ap.add_argument('--boxes', default=str(HERE / 'roads_rivers/required_links.csv'))
    A = ap.parse_args()
    hin, pin, cl, hout, pout = A.hin, A.pin, A.cl, A.hout, A.pout
    keeps = A.keep if A.keep is not None else [str(HERE / 'water/tables_r7f/fords.csv'),
                                                str(HERE / 'water/tables_r7f/bank_keep_hexes.csv'),
                                                str(HERE / 'roads_rivers/road_keep_r4.csv')]
    for o in (hout, pout):
        if Path(o).exists():
            sys.exit(f'PASS_CELLS_FAIL output exists {o}')
    rows = [(int(x['col']), int(x['row']), int(x['pass'])) for x in csv.DictReader(open(cl, encoding='utf-8'))]
    if any(p == 0 for _, _, p in rows):
        a_in = np.frombuffer(MapHex16.load(hin).cells, 'u1').reshape(880, 2040, 16)
        g = guarded_cells(a_in, keeps, A.boxes)
        rej = [(q, r, g[(q, r)]) for q, r, p in rows if p == 0 and (q, r) in g]
        if rej:
            with open(str(hout) + '.rejected.csv', 'w', newline='', encoding='utf-8') as fp:
                w = csv.writer(fp)
                w.writerow(['col', 'row', 'why'])
                w.writerows(rej)
            rs = {(q, r) for q, r, _ in rej}
            rows = [x for x in rows if not (x[2] == 0 and (x[0], x[1]) in rs)]
            from collections import Counter
            print('rejected blocks', len(rej), dict(Counter(w_.split(' ')[0] for _, _, w_ in rej)), '->', str(hout) + '.rejected.csv')
    n_open = n_block = 0
    for src, dst in ((hin, hout), (pin, pout)):
        hx = MapHex16.load(src)
        a = np.frombuffer(hx.cells, 'u1').reshape(880, 2040, 16).copy()
        n_open = n_block = 0
        for q, r, p in rows:
            if q < 940:
                sys.exit(f'PASS_CELLS_FAIL {(q, r)} west of hex col 940')
            if a[r, q, 0] & 3 == 1:
                sys.exit(f'PASS_CELLS_FAIL {(q, r)} is sea (use flips.csv)')
            if (a[r, q, 2] >> 4) != 0:
                sys.exit(f'PASS_CELLS_FAIL {(q, r)} is a town slot cell')
            if p:
                n_open += int(bool(a[r, q, 2] & 8))
                a[r, q, 2] &= 0xF7
            else:
                n_block += int(not a[r, q, 2] & 8)
                a[r, q, 2] |= 8
        if src == hin and any(p == 0 for _, _, p in rows):
            # a block must not cut a region's land in two (control 12-03, 鳴沙山 dune core: no region split)
            region = ((a[..., 1].astype(np.int32) << 5) | (a[..., 0] >> 3)) - 1
            touched = {int(region[r, q]) for q, r, p in rows if p == 0}
            a0 = np.frombuffer(MapHex16.load(src).cells, 'u1').reshape(880, 2040, 16)
            before, after = components(a0, touched), components(a, touched)
            split = {k: (before[k], after[k]) for k in touched if after[k] > before[k]}
            if split:
                # reject every block of a region it would split (control 12-03: region connectivity unchanged; reject + report)
                bad = [(q, r) for q, r, p in rows if p == 0 and int(region[r, q]) in split]
                for q, r in bad:
                    a[r, q, 2] = a0[r, q, 2]
                    n_block -= 1
                bs = set(bad)
                rows[:] = [x for x in rows if not (x[2] == 0 and (x[0], x[1]) in bs)]
                with open(str(hout) + '.rejected.csv', 'a', newline='', encoding='utf-8') as fp:
                    w = csv.writer(fp)
                    if fp.tell() == 0:
                        w.writerow(['col', 'row', 'why'])
                    w.writerows([(q, r, f'splits region {int(region[r, q])}') for q, r in bad])
                print('rejected blocks that split regions', split, len(bad))
                after = components(a, touched)
                if any(after[k] > before[k] for k in touched):
                    sys.exit(f'PASS_CELLS_FAIL regions still split after rejecting: {after} vs {before}')
            print('region components unchanged:', before)
        hx.cells = bytearray(a.tobytes())
        hx.save(dst)
    sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()[:8]  # noqa: E731
    print('PASS_CELLS_DONE', sha(hout), sha(pout), 'opened', n_open, 'blocked', n_block)


if __name__ == '__main__':
    main()

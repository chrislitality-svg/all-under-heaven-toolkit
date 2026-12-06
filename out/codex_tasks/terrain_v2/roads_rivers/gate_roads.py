"""v2 rule-5 road gate (logic + art), east of hex col 1016.

usage: gate_roads.py HEX TILE_LIST [--ppd PPD] [--base-hex HEX0] [--json OUT]

Logic (map.hex road mask == map_data byte 5):
  L1 every east town on a landmass with other towns is reachable from all of them by road (towns join their roads);
  L2 dead ends (degree-1 road hex outside a town footprint) = 0;
  L3 orphan road pieces (no town) = 0;
  L4 duplicate links (two chains between the same two nodes) = 0, parallel runs (two chains within 2 hexes for 6+ hexes) = 0;
  L5 road hexes not passable land and not a ford/bridge = 0; unpaired edge bits = 0;
  L6 (with --ppd) east road hexes inside a ppd road segment >= 99% (vanilla west 99.4%).
Art (terrain.tile_list):
  A1 east logic road hexes (outside town footprints, not on fords) covered by a road decal box >= 97%;
  A2 east road decals 8x3 / 8x5 <= 12% of pieces (trunk roads only; vanilla west 9.1%);
  A3 climate byte 0 = 0, climate 5 share <= 0.7% (vanilla);
  A4 road decals whose whole box is on sea hexes = 0.
Exit 1 on any FAIL. Last line ROAD_GATE PASS|FAIL.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse
import collections
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
R = Path(_AUH_ROOT + '')
sys.path[:0] = [str(HERE), str(R / 'out/build/east_geo_r6/tiles'), str(R / 'tools'), str(R / 'pytools')]
sys.dont_write_bytecode = True
import tiles as T  # noqa: E402
from roadgraph import Logic, analyse, nb  # noqa: E402

C0 = 940


def town_connectivity(L: Logic):
    cells, adj = set(), collections.defaultdict(set)
    m = L.mask
    for r, q in zip(*np.nonzero(m)):
        q, r = int(q), int(r)
        cells.add((q, r))
        for d in range(6):
            if int(m[r, q]) >> d & 1:
                n = nb(q, r, d)
                if n and int(m[n[1], n[0]]) >> ((d + 3) % 6) & 1:
                    adj[(q, r)].add(n)
    towns = L.towns()
    par = {}

    def f(x):
        while par.setdefault(x, x) != x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    for c in cells:
        for n in adj[c]:
            par[f(c)] = f(n)
        if c in towns:
            par[f(c)] = f(('t', towns[c]))
    reg = collections.defaultdict(list)
    for c, g in towns.items():
        reg[g].append(c)
    east = sorted(g for g, cs in reg.items() if any(q >= C0 for q, _ in cs))
    lab = L.land_components()
    lm = {g: collections.Counter(int(lab[r, q]) for q, r in reg[g]).most_common(1)[0][0] for g in east}
    per = collections.defaultdict(set)
    allt = collections.defaultdict(list)
    for g in east:
        per[lm[g]].add(f(('t', g)))
        allt[lm[g]].append(g)
    split = {k: len(v) for k, v in per.items() if len(v) > 1}
    lone = [g for g in east if len(allt[lm[g]]) == 1]
    return split, lone, len(east)


def _bfs(starts, ok, extra_nbrs=None):
    dist = {s: 0 for s in starts}
    fr = list(starts)
    while fr:
        nf = []
        for c in fr:
            ns = [nb(c[0], c[1], d) for d in range(6)]
            if extra_nbrs:
                ns += extra_nbrs(c)
            for n in ns:
                if n and n not in dist and ok(c, n):
                    dist[n] = dist[c] + 1
                    nf.append(n)
        fr = nf
    return dist


def required_links(L: Logic, csv_path):
    """R1: every required link (required_links.csv) has a road from town A through the via box to town B, no longer than
    max_ratio x the hex distance between the towns. 'terrain closes it' = no walkable path through the box within that
    limit (a detour that only dips into the box does not count)."""
    import csv as _csv
    from roadgraph import hex_dist
    out = []
    if not Path(csv_path).exists():
        return out
    towns = L.towns()
    reg = collections.defaultdict(list)
    for c, g in towns.items():
        reg[g].append(c)
    walk = L.passable_land() | L.bridge
    m = L.mask

    def town_near(s):
        q0, r0 = map(int, s.split(':'))
        cs = [c for c in towns if hex_dist(c, (q0, r0)) <= 4]
        return towns[min(cs, key=lambda c: (hex_dist(c, (q0, r0)), c))] if cs else None

    def road_ok(c, n):
        for d in range(6):
            if nb(c[0], c[1], d) == n:
                return bool(int(m[c[1], c[0]]) >> d & 1 and int(m[n[1], n[0]]) >> ((d + 3) % 6) & 1)
        return c in towns and n in towns and towns[c] == towns[n]

    def hops(c):
        return reg[towns[c]] if c in towns else []
    for row in _csv.DictReader(open(csv_path, encoding='utf-8')):
        ga, gb = town_near(row['town_a']), town_near(row['town_b'])
        if ga is None or gb is None:
            out.append((row['name'], False, 'town not found'))
            continue
        box = None
        if row.get('via'):
            c0, r0, c1, r1 = map(int, row['via'].split(':'))
            box = {(q, r) for q in range(c0, c1 + 1) for r in range(r0, r1 + 1)}
        wk = (L.passable_land() if row.get('land_only') == '1' else walk)
        wa = _bfs(reg[ga], lambda c, n: wk[n[1], n[0]] or n in towns)
        wb = _bfs(reg[gb], lambda c, n: wk[n[1], n[0]] or n in towns)
        cells = box if box else set(wa)
        crow = min(hex_dist(x, y) for x in reg[ga] for y in reg[gb])
        lim = float(row.get('max_ratio') or 1.3) * crow
        land = min((wa[c] + wb[c] for c in cells if c in wa and c in wb and wk[c[1], c[0]]), default=None)
        if land is None or land > lim:
            out.append((row['name'], False, f'terrain closes it: shortest walkable path through the via box {land} > '
                                            f'{lim:.0f} (= max_ratio x hex distance {crow})'))
            continue
        lo = row.get('land_only') == '1'
        rok = (lambda c, n: road_ok(c, n) and not L.bridge[n[1], n[0]]) if lo else road_ok
        ra = _bfs(reg[ga], rok, hops)
        rb = _bfs(reg[gb], rok, hops)
        road = min((ra[c] + rb[c] for c in cells if c in ra and c in rb), default=None)
        out.append((row['name'], road is not None and road <= lim, f'road {road} land {land} limit {lim:.0f} (hex distance {crow})'))
    return out


def ppd_coverage(L: Logic):
    import t2_ppd as TP
    mh = TP.MapHexFile(L.path)
    cov = set()
    for pairs, hx in TP.generate_roads(mh):
        for i, _m in hx:
            cov.add(i)
    W = mh.width
    road = [i for i, h in enumerate(mh.hexes) if h.is_road and i % W >= C0]
    inn = sum(1 for i in road if i in cov)
    return inn, len(road)


def art(L: Logic, tl):
    hdr, table, strs, rec = T.read_tile_list(tl)
    r, c = T.rc(rec)
    fold = np.array([s.split('\\')[3] if len(s.split('\\')) > 4 else '' for s in strs])
    sel = (rec['a'] == 7) & np.isin(fold[rec['s']], ['roads', 'roads_climate']) & (c >= 2 * C0)
    idx = np.nonzero(sel)[0]
    occ = np.zeros((1761, 4080), bool)
    xing = np.nonzero((rec['a'] == 7) & (fold[rec['s']] == 'river_crossing') & (c >= 2 * C0))[0]
    for i in xing:
        occ[int(r[i]):int(r[i]) + 2, int(c[i]):int(c[i]) + 2] = True
    sizes = collections.Counter()
    on_sea = 0
    for i in idx:
        s = strs[rec['s'][i]]
        K = T.tile_size(s) or 2
        if '_endpiece_' not in s and '_junction_' not in s:
            sizes[s.split('\\')[4].split('_')[0]] += 1
        rr, cc = int(r[i]), int(c[i])
        occ[rr:rr + K, cc:cc + K] = True
        # box on sea hexes?
        hr = [(1760 - y) // 2 for y in (rr, rr + K - 1)]
        hc = [x // 2 for x in (cc, cc + K - 1)]
        box = L.kind[min(hr):max(hr) + 1, min(hc):max(hc) + 1]
        if box.size and (box == 1).all():
            on_sea += 1
    cov, tot, miss = 0, 0, []
    for rw, q in zip(*np.nonzero(L.mask)):
        q, rw = int(q), int(rw)
        if q < C0 or L.slot[rw, q] == 0 or L.bridge[rw, q] or L.kind[rw, q] == 1:
            continue
        tot += 1
        tr, tc = 1760 - 2 * rw - 1 - (q & 1), 2 * q
        if occ[max(0, tr):tr + 2, tc:tc + 2].any():
            cov += 1
        else:
            miss.append((q, rw))
    b = collections.Counter(rec['b'][idx].tolist())
    spec = collections.Counter('endpiece' if '_endpiece_' in strs[rec['s'][i]] else 'junction'
                               for i in idx if '_endpiece_' in strs[rec['s'][i]] or '_junction_' in strs[rec['s'][i]])
    spec['crossing'] = int(len(xing))
    return {'pieces': int(len(idx)), 'sizes': dict(sizes), 'climate': dict(b), 'covered': cov, 'total': tot,
            'missed_sample': miss[:40], 'on_sea': on_sea, 'special': dict(spec)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('hex')
    ap.add_argument('tile_list')
    ap.add_argument('--ppd', action='store_true', help='trace ppd road segments from the hex (t2_ppd.generate_roads)')
    ap.add_argument('--json')
    ap.add_argument('--required', default=str(HERE / 'required_links.csv'))
    ap.add_argument('--waive', action='append', help='required link name to report but not fail (test bases only)')
    a = ap.parse_args()
    L = Logic(a.hex)
    rep, _ = analyse(L, C0)
    split, lone, ntown = town_connectivity(L)
    res = {'logic': rep, 'town_split_landmasses': split, 'lone_towns': len(lone), 'east_towns': ntown}
    checks = [
        ('L1 towns connected per landmass', not split, f'split landmasses {split}'),
        ('L2 dead ends', rep['dead_end_cells'] == 0, rep['dead_end_cells']),
        ('L3 orphans', rep['orphan_components'] == 0, rep['orphan_components']),
        ('L4 duplicates/parallels', rep['multi_edges'] == 0 and rep['parallel_pairs'] == 0, (rep['multi_edges'], rep['parallel_pairs'])),
        ('L5 unpassable/unpaired', rep['road_cells_not_passable'] == 0 and rep['dangling_bits'] == 0,
         (rep['road_cells_not_passable'], rep['dangling_bits'])),
    ]
    for name, good, info in required_links(L, a.required):
        waived = name in (a.waive or [])
        checks.append((f'R1 required link {name}' + (' (WAIVED)' if waived else ''), good or waived, info))
    if a.ppd:
        inn, tot = ppd_coverage(L)
        res['ppd_cover'] = [inn, tot]
        checks.append(('L6 ppd road segments cover', inn >= 0.99 * tot, f'{inn}/{tot} = {inn / max(tot, 1):.4f}'))
    A = art(L, a.tile_list)
    res['art'] = A
    checks += [
        ('A1 decal coverage', A['covered'] >= 0.97 * A['total'], f"{A['covered']}/{A['total']} = {A['covered'] / max(A['total'], 1):.4f}"),
        ('A2 wide pieces', (A['sizes'].get('8x3', 0) + A['sizes'].get('8x5', 0)) <= 0.12 * max(1, sum(A['sizes'].values())),
         f"{A['sizes']} special {A['special']} (wide 8x3+8x5 only on trunks, at most 12% of pieces; vanilla west 9.1%)"),
        ('A3 climate', A['climate'].get(0, 0) == 0 and A['climate'].get(5, 0) <= 0.007 * max(A['pieces'], 1), A['climate']),
        ('A4 decals on sea', A['on_sea'] == 0, A['on_sea']),
    ]
    ok = True
    for name, good, info in checks:
        print(('PASS ' if good else 'FAIL ') + name + ': ' + str(info))
        ok &= bool(good)
    res['checks'] = [(n, bool(g), str(i)) for n, g, i in checks]
    if a.json:
        Path(a.json).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    print('ROAD_GATE ' + ('PASS' if ok else 'FAIL'))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()

"""Road graph from a logic hex (map.hex v16): cells, paired edges, towns, segments, metrics.
Shared by the analyser, the planner and the gate.  Read only.

usage: roadgraph.py HEX [--c0 1016] [--json OUT]
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import json
import sys
from collections import defaultdict, Counter
from pathlib import Path

import numpy as np

P = Path(_AUH_ROOT + '')
sys.path.insert(0, str(P / 'out/codex_tasks/c42_editor_v2/out/source'))
sys.dont_write_bytecode = True
from hexbuild_1016 import MapHex16  # noqa: E402

ROWS, WIDTH = 880, 2040
# flat-top, column parity (t2_ppd.DIRS): (dq, dr)
DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)),
        ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))


def nb(q, r, d):
    dq, dr = DIRS[q & 1][d]
    nq, nr = q + dq, r + dr
    if 0 <= nq < WIDTH and 0 <= nr < ROWS:
        return nq, nr
    return None


def hex_dist(a, b):
    """offset (odd-q style per DIRS) -> cube distance."""
    def cube(q, r):
        # DIRS even col: (1,0) and (1,-1) are the right neighbours => odd columns shifted up (r grows north?)
        # derive: even q, neighbour (q+1, r) and (q+1, r-1)  -> "even-q down" style: z = r - (q - (q&1))//2 with sign
        x = q
        z = r - (q - (q & 1)) // 2
        y = -x - z
        return x, y, z
    ax, ay, az = cube(*a)
    bx, by, bz = cube(*b)
    return max(abs(ax - bx), abs(ay - by), abs(az - bz))


class Logic:
    def __init__(self, path):
        self.path = str(path)
        self.hx = MapHex16.load(path)
        self.arr = np.frombuffer(self.hx.cells, 'u1').reshape(ROWS, WIDTH, 16)
        a = self.arr
        self.kind = a[:, :, 0] & 3                      # 0 land 1 sea 2 beach 3 cliff
        self.region = ((a[:, :, 1].astype(np.int32) << 5) | (a[:, :, 0] >> 3)) - 1
        self.impass = (a[:, :, 2] & 8) != 0
        self.slot = (a[:, :, 2] >> 4).astype(np.int32) - 1
        self.sprawl = (a[:, :, 3] & 1) != 0
        self.bridge = (a[:, :, 3] & 0x80) != 0
        self.mask = (a[:, :, 3] & 0x7E) >> 1
        self.river = a[:, :, 4] & 0x3F

    def passable_land(self):
        return (~self.impass) & (self.kind != 1) & (self.kind != 3)

    def towns(self):
        """slot-0 footprint cell -> region id (one settlement per region)."""
        rr, qq = np.nonzero(self.slot == 0)
        return {(int(q), int(r)): int(self.region[r, q]) for q, r in zip(qq, rr)}

    def land_components(self):
        """label passable land (+bridges) with 6-neighbour connectivity -> int32 label array."""
        pl = self.passable_land() | self.bridge
        lab = np.zeros((ROWS, WIDTH), np.int32)
        k = 0
        for r0, q0 in zip(*np.nonzero(pl)):
            if lab[r0, q0]:
                continue
            k += 1
            lab[r0, q0] = k
            st = [(int(q0), int(r0))]
            while st:
                q, r = st.pop()
                for d in range(6):
                    n = nb(q, r, d)
                    if n and pl[n[1], n[0]] and not lab[n[1], n[0]]:
                        lab[n[1], n[0]] = k
                        st.append(n)
        return lab


def check_nb_dir_consistency():
    for q in (10, 11):
        for d in range(6):
            n = nb(q, 20, d)
            back = nb(n[0], n[1], (d + 3) % 6)
            assert back == (q, 20), (q, d, n, back)
            assert hex_dist((q, 20), n) == 1, (q, d, n)


def graph(L: Logic, c0=0):
    """cells -> adjacency via PAIRED edges. Returns dict with adjacency, dangling bits."""
    m = L.mask
    rr, qq = np.nonzero(m)
    cells = set()
    adj = defaultdict(set)
    dangling = []
    for q, r in zip(qq.tolist(), rr.tolist()):
        if q < c0 - 30:
            continue
        cells.add((q, r))
        v = int(m[r, q])
        for d in range(6):
            if v >> d & 1:
                n = nb(q, r, d)
                if n is None or not (int(m[n[1], n[0]]) >> ((d + 3) % 6) & 1):
                    dangling.append((q, r, d))
                else:
                    adj[(q, r)].add(n)
    return cells, adj, dangling


def components(cells, adj):
    seen, comps = set(), []
    for s in cells:
        if s in seen:
            continue
        st, comp = [s], []
        seen.add(s)
        while st:
            c = st.pop()
            comp.append(c)
            for n in adj.get(c, ()):
                if n not in seen:
                    seen.add(n)
                    st.append(n)
        comps.append(comp)
    return comps


def segments(cells, adj, nodes):
    """split the cell graph into node-to-node chains. nodes: set of cells that end chains."""
    segs, used = [], set()
    for s in nodes:
        for n in adj.get(s, ()):
            e = (s, n)
            if e in used:
                continue
            path = [s, n]
            used.add((s, n)); used.add((n, s))
            prev, cur = s, n
            while cur not in nodes:
                nxt = [x for x in adj[cur] if x != prev]
                if not nxt:
                    break
                prev, cur = cur, nxt[0]
                used.add((prev, cur)); used.add((cur, prev))
                path.append(cur)
            segs.append(path)
    # pure rings with no node
    for c in cells:
        for n in adj.get(c, ()):
            if (c, n) not in used:
                path = [c, n]
                used.add((c, n)); used.add((n, c))
                prev, cur = c, n
                while cur != c:
                    nxt = [x for x in adj[cur] if x != prev and (cur, x) not in used]
                    if not nxt:
                        break
                    prev, cur = cur, nxt[0]
                    used.add((prev, cur)); used.add((cur, prev))
                    path.append(cur)
                segs.append(path)
    return segs


def analyse(L: Logic, c0=1016, parallel_d=2, parallel_len=6):
    cells, adj, dangling = graph(L, c0)
    towns = L.towns()
    deg = {c: len(adj.get(c, ())) for c in cells}
    town_cells = {c for c in cells if c in towns}
    junctions = {c for c in cells if deg[c] >= 3}
    ends = {c for c in cells if deg[c] <= 1}
    dead = {c for c in ends if c not in towns}
    nodes = town_cells | junctions | ends
    comps = components(cells, adj)
    east = lambda cs: any(q >= c0 for q, _ in cs)
    comp_info = []
    for comp in comps:
        if not east(comp):
            continue
        t = {towns[c] for c in comp if c in towns}
        comp_info.append({'n': len(comp), 'towns': len(t), 'at': comp[0], 'regions': sorted(t)})
    orphans = [c for c in comp_info if c['towns'] == 0]
    segs = [s for s in segments(cells, adj, nodes) if east(s)]
    pair = Counter()
    for s in segs:
        if s[0] != s[-1]:
            pair[frozenset((s[0], s[-1]))] += 1
    multi = sum(v - 1 for v in pair.values() if v > 1)
    selfloops = sum(1 for s in segs if s[0] == s[-1])
    # dead-end spurs: segments with one end a dead cell
    spurs = [s for s in segs if (s[0] in dead) or (s[-1] in dead)]
    # parallel duplicates: a segment whose interior runs within parallel_d hexes of another segment's
    # interior for >= parallel_len cells
    owner = {}
    for i, s in enumerate(segs):
        for c in s[1:-1]:
            owner[c] = i
    par = set()
    for i, s in enumerate(segs):
        near = Counter()
        for c in s[1:-1]:
            hit = set()
            for dq in range(-parallel_d * 2, parallel_d * 2 + 1):
                for dr in range(-parallel_d - 1, parallel_d + 2):
                    o = (c[0] + dq, c[1] + dr)
                    j = owner.get(o)
                    if j is not None and j != i and hex_dist(c, o) <= parallel_d:
                        hit.add(j)
            for j in hit:
                near[j] += 1
        for j, k in near.items():
            if k >= parallel_len:
                par.add(frozenset((i, j)))
    pl = L.passable_land()
    bad = [c for c in cells if c[0] >= c0 and not (pl[c[1], c[0]] or L.bridge[c[1], c[0]])]
    reg_cells = defaultdict(list)
    for c, g in towns.items():
        reg_cells[g].append(c)
    east_towns = sorted(g for g, cs in reg_cells.items() if any(q >= c0 for q, _ in cs))
    roadless = [g for g in east_towns if not any(c in cells for c in reg_cells[g])]
    tc = Counter()
    for ci in comp_info:
        if ci['towns']:
            tc[ci['towns']] += 1
    return {
        'hex': L.path,
        'east_road_cells': sum(1 for c in cells if c[0] >= c0),
        'east_towns': len(east_towns),
        'towns_without_road': len(roadless),
        'components_east': len(comp_info),
        'town_components': sorted(tc.items(), key=lambda x: -x[0])[:12],
        'orphan_components': len(orphans),
        'orphan_cells': sum(c['n'] for c in orphans),
        'dead_end_cells': sum(1 for c in dead if c[0] >= c0),
        'dead_end_spur_cells': sum(len(s) - 1 for s in spurs),
        'junctions': sum(1 for c in junctions if c[0] >= c0),
        'segments': len(segs),
        'multi_edges': multi,
        'self_loops': selfloops,
        'parallel_pairs': len(par),
        'dangling_bits': sum(1 for q, r, d in dangling if q >= c0),
        'road_cells_not_passable': len(bad),
        'deg_hist': dict(Counter(min(deg[c], 4) for c in cells if c[0] >= c0)),
    }, dict(cells=cells, adj=adj, dead=dead, roadless=roadless, segs=segs, comps=comps, towns=towns, bad=bad)


if __name__ == '__main__':
    check_nb_dir_consistency()
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('hex')
    ap.add_argument('--c0', type=int, default=1016)
    ap.add_argument('--json')
    a = ap.parse_args()
    L = Logic(a.hex)
    rep, _ = analyse(L, a.c0)
    west, _ = analyse(L, 0) if a.c0 > 0 and False else (None, None)
    print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
    if a.json:
        Path(a.json).write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=str))

"""Road logic planner (v2 rule 5): one network that links every town.

  road_logic.py BASE_X_PACK HEX PPDSRC_HEX OUT_DIR

  1. read the road edge masks (map.hex b3 bits 1-6 == map_data byte 5), keep only PAIRED edges;
  2. drop road cells that are not passable land in both hexes and not bridge (ford) sea cells;
  3. prune dead-end spurs (degree-1 cells outside town footprints) to a fixpoint, drop town-less pieces;
  4. drop duplicate links (two chains between the same two nodes: keep the shorter);
  5. per landmass (passable land + bridge cells), join road groups (towns linked through roads) by
     the cheapest path: multi-source Dijkstra from the smallest group to any road/town cell of another
     group. Cost: 1 per hex + slope + 4 within 2 hexes of an existing road (no parallel duplicates)
     + 6 inside / next to a foreign town footprint. Big rivers are sea cells: crossed ONLY on bridge
     (ford) cells, cost 2;
  6. write OUT_DIR/road_delta.csv (col,row,region,byte5_old,byte5_new,step) for apply_md_delta and the
     hex mirror, plus road_plan.json (added paths, removed cells, metrics before/after).
Deterministic: every set is iterated in sorted order.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import csv
import heapq
import json
import sys
from collections import defaultdict, Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from roadgraph import Logic, nb, hex_dist, analyse, ROWS, WIDTH  # noqa: E402

R = Path(_AUH_ROOT + '')
sys.path[:0] = [str(R / 'out/codex_tasks/mt0_baseline/out'), str(R / 'tools'), str(R / 'pytools')]
C0 = 940          # edit scope: vanilla is byte-identical west of hex col 940; 940-2039 is mod-built
EAST_STAT = 1016
MIN_SAVING = 30


def hex_heights(base_pack):
    from mt_lib import Packs
    with Packs([base_pack]) as pk:
        _, mips = pk.dds('terrain/campaigns/xiyu_attila_map/lf_height_map.dds')
        h = np.asarray(mips[0], np.float32)
    H, W = h.shape
    assert W == WIDTH * 8 and H >= ROWS * 8 + 4, h.shape
    # hex (c, r) centre pixel (8c+4, (880-r)*8); pixel rows 4+8b .. 11+8b are centred on y = 8(b+1) -> r = 879-b
    blk = h[4:4 + ROWS * 8, :].reshape(ROWS, 8, WIDTH, 8).mean(axis=(1, 3))
    hh = blk[::-1].copy()
    return hh


class Planner:
    def __init__(self, base_pack, hex_path, ppdsrc_path):
        self.A = Logic(hex_path)
        self.B = Logic(ppdsrc_path)
        A, B = self.A, self.B
        assert (A.mask == B.mask).all(), 'road masks differ between map.hex and ppd source hex'
        self.mask0 = A.mask.astype(np.int32).copy()
        self.land = A.passable_land() & B.passable_land()
        self.bridge = A.bridge & B.bridge
        self.walk = self.land | self.bridge
        self.towns = A.towns()
        self.sprawl = A.sprawl | B.sprawl
        self.town_reg = {}
        for c, g in self.towns.items():
            self.town_reg.setdefault(g, []).append(c)
        self.h = hex_heights(base_pack)
        self.log = []

    # --- adjacency held as a set of undirected edges -------------------------------------------
    def load_edges(self):
        m = self.mask0
        E = set()
        rr, qq = np.nonzero(m)
        for q, r in sorted(zip(qq.tolist(), rr.tolist())):
            v = int(m[r, q])
            for d in range(6):
                if v >> d & 1:
                    n = nb(q, r, d)
                    if n and (int(m[n[1], n[0]]) >> ((d + 3) % 6) & 1):
                        E.add(tuple(sorted(((q, r), n))))
        self.E = E

    def set_anchors(self):
        """cells at the edit edge that link to the untouched west: never pruned, count as nodes."""
        self.anchor = set()
        for x, y in self.E:
            if (x[0] >= C0) != (y[0] >= C0):
                self.anchor.add(x if x[0] >= C0 else y)

    def keep_node(self, c):
        return c in self.towns or c in getattr(self, 'anchor', ())

    def adj(self):
        a = defaultdict(set)
        for x, y in self.E:
            a[x].add(y)
            a[y].add(x)
        return a

    def is_town(self, c):
        return c in self.towns

    def drop_cells(self, cells, why):
        cells = set(cells)
        before = len(self.E)
        self.E = {e for e in self.E if e[0] not in cells and e[1] not in cells}
        self.log.append((why, len(cells), before - len(self.E)))

    # --- steps --------------------------------------------------------------------------------------
    def drop_unwalkable(self):
        a = self.adj()
        bad = [c for c in a if c[0] >= C0 and not self.walk[c[1], c[0]]]
        self.removed_unwalkable = sorted(bad)
        self.drop_cells(bad, 'unwalkable')

    def prune_spurs(self):
        total = getattr(self, 'removed_spurs', [])
        while True:
            a = self.adj()
            dead = sorted(c for c, ns in a.items() if c[0] >= C0 and len(ns) <= 1 and not self.keep_node(c))
            if not dead:
                break
            total += dead
            self.drop_cells(dead, 'spur')
        self.removed_spurs = total

    def drop_orphans(self):
        a = self.adj()
        seen, gone = set(), []
        for s in sorted(a):
            if s in seen:
                continue
            comp, st = [], [s]
            seen.add(s)
            while st:
                c = st.pop()
                comp.append(c)
                for n in a[c]:
                    if n not in seen:
                        seen.add(n)
                        st.append(n)
            if any(q >= C0 for q, _ in comp) and not any(self.is_town(c) or c[0] < C0 for c in comp):
                gone += comp
        self.removed_orphans = sorted(gone)
        self.drop_cells(gone, 'orphan')

    def dedupe(self):
        """two chains between the same pair of nodes: drop the longer chain's interior. 12-04 (cand_r4 L4): a town footprint
        is one node, so two chains from different footprint cells of one town to the same node are duplicates too, but only
        when they also run parallel (gate L4 rule: within 2 hexes for 6+ interior hexes; two separate roads out of a town are
        not). Chains carrying a met required link (required_links.csv) are kept first."""
        a = self.adj()
        nodes = {c for c, ns in a.items() if len(ns) != 2 or self.is_town(c)}
        req = getattr(self, 'req_cells', set())

        def node(c):
            return ('T', int(self.towns[c])) if c in self.towns else ('C', c)
        seen = set()
        chains = defaultdict(list)
        for s in sorted(nodes):
            for n in sorted(a[s]):
                if (s, n) in seen:
                    continue
                path = [s, n]
                seen.add((s, n))
                prev, cur = s, n
                while cur not in nodes:
                    nxt = sorted(x for x in a[cur] if x != prev)
                    prev, cur = cur, nxt[0]
                    path.append(cur)
                seen.add((cur, prev))
                if s != cur and node(s) != node(cur):
                    key = tuple(sorted((node(s), node(cur)), key=repr))
                    # town footprints: chains whose interior stays inside one town footprint are not duplicates
                    chains[key].append(path)

        def parallel(p, q):
            qs = [c for c in q[1:-1]]
            k = 0
            for c in p[1:-1]:
                if any(hex_dist(c, o) <= 2 for o in qs):
                    k += 1
            return k >= 6
        gone = []
        for key, ps in sorted(chains.items(), key=lambda kv: repr(kv[0])):
            uniq = {tuple(p) if p[0] <= p[-1] else tuple(reversed(p)) for p in ps}
            if len(uniq) < 2:
                continue
            ps = sorted(uniq, key=lambda p: (0 if req & set(p[1:-1]) else 1, len(p), p))
            keep = ps[0]
            for p in ps[1:]:
                same_ends = {p[0], p[-1]} == {keep[0], keep[-1]}
                if not same_ends and not parallel(p, keep):
                    continue
                if req & set(p[1:-1]):
                    continue
                interior = [c for c in p[1:-1] if not self.is_town(c)]
                if p[0][0] >= C0 and interior:
                    gone += interior
        self.removed_dupes = sorted(set(gone))
        if gone:
            self.drop_cells(gone, 'duplicate')

    # --- connection -------------------------------------------------------------------------------
    def groups(self):
        """town groups joined by road components; returns list of (set_of_regions, set_of_cells)."""
        a = self.adj()
        par = {}

        def f(x):
            while par.setdefault(x, x) != x:
                par[x] = par[par[x]]
                x = par[x]
            return x

        seen = set()
        comps = []
        for s in sorted(a):
            if s in seen:
                continue
            comp, st = [], [s]
            seen.add(s)
            while st:
                c = st.pop()
                comp.append(c)
                for n in a[c]:
                    if n not in seen:
                        seen.add(n)
                        st.append(n)
            comps.append(comp)
        for i, comp in enumerate(comps):
            f(('c', i))
            for g in sorted({self.towns[c] for c in comp if c in self.towns}):
                par[f(('c', i))] = f(('t', g))
        east = sorted(g for g, cs in self.town_reg.items() if any(q >= C0 for q, _ in cs))
        out = defaultdict(lambda: [set(), set()])
        for g in east:
            k = f(('t', g))
            out[k][0].add(g)
            out[k][1].update(self.town_reg[g])
        for i, comp in enumerate(comps):
            k = f(('c', i))
            if k in out:
                out[k][1].update(comp)
        return [tuple(v) for _, v in sorted(out.items(), key=lambda kv: (-len(kv[1][0]), min(kv[1][0])))]

    def landmass(self):
        if getattr(self, '_lm', None) is None:
            lab = np.zeros((ROWS, WIDTH), np.int32)
            k = 0
            W = self.walk
            for r0, q0 in zip(*np.nonzero(W)):
                if lab[r0, q0]:
                    continue
                k += 1
                lab[r0, q0] = k
                st = [(int(q0), int(r0))]
                while st:
                    q, r = st.pop()
                    for d in range(6):
                        n = nb(q, r, d)
                        if n and W[n[1], n[0]] and not lab[n[1], n[0]]:
                            lab[n[1], n[0]] = k
                            st.append(n)
            self._lm = lab
        return self._lm

    def cost_field(self):
        h = self.h
        # slope: max height step to a neighbour, in height units (vanilla road p90 ~ 550 per px * 8)
        cost = np.full((ROWS, WIDTH), np.inf, np.float32)
        walk = self.walk
        cost[walk] = 1.0
        gy = np.zeros_like(h)
        for d in range(6):
            sh = np.zeros_like(h)
            for q in (0, 1):
                dq, dr = ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0))[d] if q == 0 else \
                    ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1))[d]
                rolled = np.roll(np.roll(h, -dr, axis=0), -dq, axis=1)
                sh[:, q::2] = np.abs(rolled - h)[:, q::2]
            gy = np.maximum(gy, sh)
        cost += np.where(walk, np.clip(gy / 1500.0, 0, 6) ** 2, 0)
        cost[self.bridge] = 2.0
        cost[:, :C0] = np.inf
        # foreign-town footprint and ring: discourage passing through towns that are not endpoints
        tmask = np.zeros((ROWS, WIDTH), bool)
        for (q, r) in self.towns:
            tmask[r, q] = True
        self.town_mask = tmask
        return cost

    def near_road(self, rad=2):
        m = np.zeros((ROWS, WIDTH), bool)
        for x, y in self.E:
            for c in (x, y):
                m[c[1], c[0]] = True
        # dilate on hex grid rad times
        for _ in range(rad):
            n = m.copy()
            rr, qq = np.nonzero(m)
            for q, r in zip(qq.tolist(), rr.tolist()):
                for d in range(6):
                    t = nb(q, r, d)
                    if t:
                        n[t[1], t[0]] = True
            m = n
        return m

    def ford_clusters(self):
        rr, qq = np.nonzero(self.bridge)
        cells = sorted((int(q), int(r)) for q, r in zip(qq, rr) if q >= C0)
        cs, seen = [], set()
        for s0 in cells:
            if s0 in seen:
                continue
            comp, st = [], [s0]
            seen.add(s0)
            while st:
                c = st.pop()
                comp.append(c)
                for d in range(6):
                    n = nb(c[0], c[1], d)
                    if n and self.bridge[n[1], n[0]] and n not in seen:
                        seen.add(n)
                        st.append(n)
            cs.append(sorted(comp))
        return cs

    def land_nobridge(self):
        if getattr(self, '_lnb', None) is None:
            lab = np.zeros((ROWS, WIDTH), np.int32)
            k = 0
            W = self.land
            for r0, q0 in zip(*np.nonzero(W)):
                if lab[r0, q0]:
                    continue
                k += 1
                lab[r0, q0] = k
                st = [(int(q0), int(r0))]
                while st:
                    q, r = st.pop()
                    for d in range(6):
                        n = nb(q, r, d)
                        if n and W[n[1], n[0]] and not lab[n[1], n[0]]:
                            lab[n[1], n[0]] = k
                            st.append(n)
            self._lnb = lab
        return self._lnb

    def ford_completion(self, R_NEAR=12):
        """every ford (bridge-cell cluster) with roads near two different banks gets its crossing."""
        base_cost = self.cost_field()
        self.ford_links = []
        cands = []
        a = self.adj()
        for cl in self.ford_clusters():
            clset = set(cl)
            # local sides: label land inside a window around the ford (bridges and water excluded)
            q0 = min(q for q, _ in cl) - R_NEAR - 2
            q1 = max(q for q, _ in cl) + R_NEAR + 2
            r0 = min(r for _, r in cl) - R_NEAR - 2
            r1 = max(r for _, r in cl) + R_NEAR + 2
            lab = {}
            k = 0
            for q in range(q0, q1 + 1):
                for r in range(r0, r1 + 1):
                    if not (0 <= q < WIDTH and 0 <= r < ROWS) or not self.land[r, q] or (q, r) in lab:
                        continue
                    k += 1
                    lab[(q, r)] = k
                    st = [(q, r)]
                    while st:
                        c = st.pop()
                        for d in range(6):
                            n = nb(c[0], c[1], d)
                            if n and q0 <= n[0] <= q1 and r0 <= n[1] <= r1 and self.land[n[1], n[0]] and n not in lab:
                                lab[n] = k
                                st.append(n)
            near = defaultdict(list)
            for c in a:
                if c not in lab:
                    continue
                dmin = min(hex_dist(c, f) for f in cl)
                if dmin <= R_NEAR:
                    near[lab[c]].append((dmin, c))
            sides = sorted(k for k in near if k)
            if len(sides) < 2:
                self.log.append(('ford_oneside', cl[0], len(cl), sides))
                continue
            # already crossing? any road edge on a cluster cell
            if any(x in clset or y in clset for x, y in self.E):
                continue
            sides = sorted(sides, key=lambda k: min(near[k])[0])[:2]
            src = sorted(c for _, c in near[sides[0]])
            tgt = {c for _, c in near[sides[1]]}
            cost = base_cost.copy()
            # only this cluster's bridge cells may be used
            for q, r in zip(*np.nonzero(self.bridge)[::-1]):
                if (int(q), int(r)) not in clset:
                    cost[r, q] = np.inf
            nr = np.zeros((ROWS, WIDTH), bool)
            path = self.dijkstra(src, tgt, cost, nr, set(src) | tgt)
            if path is None or not any(c in clset for c in path) or len(path) > 4 * R_NEAR:
                self.log.append(('ford_skip', cl[0], len(path) if path else None))
                continue
            cands.append((cl[0], len(cl), path))
        # greedy by detour saved: a crossing is added only when the roads on the two banks are far apart by road
        done = set()
        while True:
            best = None
            for key, n, path in cands:
                if key in done:
                    continue
                gd = self.graph_dist(path[0], path[-1], cap=600)
                saving = (gd if gd is not None else 10000) - (len(path) - 1)
                if best is None or saving > best[0]:
                    best = (saving, key, n, path, gd)
            if best is None or best[0] < MIN_SAVING:
                if best is not None:
                    for key, n, path in cands:
                        if key not in done:
                            self.log.append(('ford_redundant', key, len(path)))
                break
            saving, key, n, path, gd = best
            done.add(key)
            for x, y in zip(path, path[1:]):
                self.E.add(tuple(sorted((x, y))))
            self.ford_links.append({'ford': key, 'cells': n, 'path': path, 'road_dist_before': gd})
            self.log.append(('ford_link', len(path), key, gd))

    def graph_dist(self, s, t, cap=600, a=None, town_cells=None):
        """road distance in hexes; all road cells of one town footprint count as one place (towns join roads)."""
        if a is None:
            a = self.adj()
        if s not in a or t not in a:
            return None
        if town_cells is None:
            town_cells = defaultdict(list)
            for c in a:
                g = self.towns.get(c)
                if g is not None:
                    town_cells[g].append(c)
        seen = {s: 0}
        fr = [s]
        while fr:
            nf = []
            for c in fr:
                nbrs = list(a[c])
                g = self.towns.get(c)
                if g is not None:
                    nbrs += town_cells[g]
                for n in nbrs:
                    if n not in seen:
                        seen[n] = seen[c] + 1
                        if n == t:
                            return seen[n]
                        if seen[n] < cap:
                            nf.append(n)
            fr = nf
        return None

    def heal_ends(self, max_len=14):
        """a dead end that stops a few hexes short of another road (river-cut or broken drive) is joined to it,
        when the two are far apart by road. Runs before spur pruning."""
        base_cost = self.cost_field()
        nr = np.zeros((ROWS, WIDTH), bool)
        self.healed = []
        a = self.adj()
        ends = sorted(c for c, ns in a.items() if c[0] >= C0 and len(ns) == 1 and not self.keep_node(c))
        for e in ends:
            a = self.adj()
            if len(a.get(e, ())) != 1:
                continue
            # the spur back to its first node
            spur, prev, cur = {e}, None, e
            while True:
                nx = [x for x in a[cur] if x != prev]
                if len(a[cur]) > 2 or self.keep_node(cur) or not nx:
                    break
                prev, cur = cur, nx[0]
                spur.add(cur)
            tg = {c for c in a if c not in spur and hex_dist(c, e) <= max_len}
            if not tg:
                continue
            path = self.dijkstra([e], tg, base_cost, nr, {e} | tg, limit=max_len * 2.5)
            if path is None or len(path) - 1 > max_len:
                continue
            gd = self.graph_dist(e, path[-1], cap=600)
            if gd is not None and gd < 3 * (len(path) - 1) + 10:
                continue
            for x, y in zip(path, path[1:]):
                self.E.add(tuple(sorted((x, y))))
            self.healed.append({'end': e, 'to': path[-1], 'len': len(path) - 1, 'road_dist_before': gd})
            self.log.append(('heal', len(path) - 1, e, path[-1]))

    def untraced(self, outd):
        """east road cells the ppd road tracer (t2_ppd.generate_roads, same as the shipped ppd) leaves out of every segment."""
        import subprocess
        import t2_ppd as TP
        tmpm = Path(outd) / '_trace_mask.npy'
        tmph = Path(outd) / '_trace.hex'
        np.save(tmpm, self.new_mask().astype(np.uint8))
        if tmph.exists():
            tmph.unlink()
        subprocess.run([sys.executable, '-B', str(HERE / 'apply_road_mask.py'), self.A.path, str(tmpm), str(tmph)],
                       check=True, stdout=subprocess.DEVNULL)
        mh = TP.MapHexFile(str(tmph))
        cov = set()
        for pairs, hx in TP.generate_roads(mh):
            for i, _m in hx:
                cov.add(i)
        W = mh.width
        out = sorted((i % W, i // W) for i, h in enumerate(mh.hexes) if h.is_road and i % W >= C0 and i not in cov)
        tmpm.unlink()
        tmph.unlink()
        return out

    def trace_repair(self, outd, rounds=4):
        self.trace_log = []
        for k in range(rounds):
            un = self.untraced(outd)
            self.trace_log.append(len(un))
            self.log.append(('untraced', k, len(un)))
            if not un:
                break
            drop = [c for c in un if not self.keep_node(c)]
            self.drop_cells(drop, 'untraced')
            self.prune_spurs()
            self.drop_orphans()
            self.connect()
            self.prune_spurs()

    def connect(self, max_rounds=200):
        base_cost = self.cost_field()
        lm = self.landmass()
        added = []
        for rnd in range(max_rounds):
            gs = self.groups()
            # groups per landmass
            per = defaultdict(list)
            for i, (regs, cells) in enumerate(gs):
                cnt = Counter(int(lm[r, q]) for q, r in cells if lm[r, q])
                if cnt:
                    per[cnt.most_common(1)[0][0]].append(i)
            todo = sorted(((lmk, ids) for lmk, ids in per.items() if len(ids) > 1), key=lambda x: x[0])
            if not todo:
                break
            lmk, ids = todo[0]
            src = min(ids, key=lambda i: (len(gs[i][0]), min(gs[i][0])))
            targets = set()
            for i in ids:
                if i != src:
                    targets |= {c for c in gs[i][1] if lm[c[1], c[0]] == lmk}
            sources = sorted(c for c in gs[src][1] if lm[c[1], c[0]] == lmk)
            nr = self.near_road(2)
            path = self.dijkstra(sources, targets, base_cost, nr, set(gs[src][1]) | targets)
            if path is None:
                self.log.append(('unreachable', sorted(gs[src][0]), lmk))
                # mark as done by pretending: stop to avoid infinite loop
                self.unreachable = getattr(self, 'unreachable', []) + [sorted(gs[src][0])]
                break
            for x, y in zip(path, path[1:]):
                self.E.add(tuple(sorted((x, y))))
            added.append({'from_regions': sorted(gs[src][0]), 'path': path})
            self.log.append(('link', len(path), path[0], path[-1]))
        self.added = added
        self.added_all = getattr(self, 'added_all', []) + added

    # --- neighbour shortcuts and required links ---------------------------------------------------
    def reuse_cost(self):
        """cost field that follows existing roads a little cheaper than new ground (0.85/hex) and keeps new pieces off their 2-hex shoulder (+4):
        a new link reuses the network where it already goes the right way instead of laying a parallel."""
        c = self.cost_field().copy()
        nr = self.near_road(2)
        roadc = np.zeros((ROWS, WIDTH), bool)
        for x, y in self.E:
            for q, r in (x, y):
                roadc[r, q] = True
        fin = np.isfinite(c)
        c = np.where(fin & nr & ~roadc, c + 4.0, c)
        c = np.where(fin & roadc, 0.85, c)
        return c

    def add_path(self, path):
        new = 0
        for x, y in zip(path, path[1:]):
            e = tuple(sorted((x, y)))
            if e not in self.E:
                self.E.add(e)
                new += 1
        return new

    def road_cell_of(self, g):
        a = self.adj()
        cs = sorted(c for c in self.town_reg[g] if c in a)
        return cs[0] if cs else None

    def town_neighbours(self, max_steps=60, k=6):
        """per east town: the k nearest other towns by walkable land (cost field, no road bonus); (steps, path)."""
        cost = self.cost_field()
        own_reg = {c: g for g, cs in self.town_reg.items() for c in cs}
        east = sorted(g for g, cs in self.town_reg.items() if any(q >= C0 for q, _ in cs))
        out = {}
        for g in east:
            src = sorted(self.town_reg[g])
            dist = {c: 0.0 for c in src}
            steps = {c: 0 for c in src}
            prev = {}
            pq = [(0.0, c) for c in src]
            heapq.heapify(pq)
            found = {}
            while pq and len(found) < k:
                d0, c = heapq.heappop(pq)
                if d0 > dist.get(c, float('inf')) or steps[c] > max_steps:
                    continue
                h = own_reg.get(c)
                if h is not None and h != g:
                    if h not in found:
                        p = [c]
                        while p[-1] in prev:
                            p.append(prev[p[-1]])
                        found[h] = p[::-1]
                    continue
                for d in range(6):
                    n = nb(c[0], c[1], d)
                    if n is None:
                        continue
                    w = float(cost[n[1], n[0]])
                    if not np.isfinite(w):
                        continue
                    nd = d0 + w
                    if nd < dist.get(n, float('inf')):
                        dist[n] = nd
                        steps[n] = steps[c] + 1
                        prev[n] = c
                        heapq.heappush(pq, (nd, n))
            out[g] = found
        return out

    def shortcuts(self, max_steps=60, ratio=1.8, extra=15):
        """vanilla links neighbouring towns directly: a neighbour pair whose road distance is more than ratio x the land
        path + extra gets a link (reusing existing road where it runs the right way). Greedy by detour saved."""
        nbrs = self.town_neighbours(max_steps)
        pairs = {}
        for g, found in nbrs.items():
            for h, p in found.items():
                key = (min(g, h), max(g, h))
                if key not in pairs or len(p) < len(pairs[key]):
                    pairs[key] = p
        self.shortcut_links = getattr(self, 'shortcut_links', [])
        done = set()
        while True:
            best = None
            a = self.adj()
            tc = defaultdict(list)
            for c in a:
                g_ = self.towns.get(c)
                if g_ is not None:
                    tc[g_].append(c)
            for key in sorted(pairs):
                if key in done:
                    continue
                n = len(pairs[key]) - 1
                s = min(tc[key[0]]) if tc.get(key[0]) else None
                t = min(tc[key[1]]) if tc.get(key[1]) else None
                gd = self.graph_dist(s, t, cap=int(ratio * n + extra) + 2, a=a, town_cells=tc) if s and t else None
                if gd is not None and gd <= ratio * n + extra:
                    done.add(key)
                    continue
                saving = (gd if gd is not None else 10 ** 4) - n
                if best is None or saving > best[0]:
                    best = (saving, key, n, gd)
            if best is None:
                break
            saving, key, n, gd = best
            done.add(key)
            cost = self.reuse_cost()
            nr = np.zeros((ROWS, WIDTH), bool)
            src, tgt = sorted(self.town_reg[key[0]]), set(self.town_reg[key[1]])
            path = self.dijkstra(src, tgt, cost, nr, set(src) | tgt)
            if path is None:
                self.log.append(('shortcut_none', key))
                continue
            keepE = set(self.E)
            new = self.add_path(path)
            a2 = self.adj()
            tc2 = defaultdict(list)
            for c in a2:
                if self.towns.get(c) is not None:
                    tc2[self.towns[c]].append(c)
            gd2 = self.graph_dist(min(tc2[key[0]]), min(tc2[key[1]]), cap=int(ratio * n + extra) + 2, a=a2, town_cells=tc2) \
                if tc2.get(key[0]) and tc2.get(key[1]) else None
            if gd2 is None or gd2 > ratio * n + extra:
                self.E = keepE
                self.log.append(('shortcut_reverted', key, n, gd, len(path) - 1, gd2))
                continue
            self.shortcut_links.append({'towns': list(key), 'land_steps': n, 'road_dist_before': gd, 'path_len': len(path) - 1,
                                        'road_dist_after': gd2, 'new_edges': new})
            self.log.append(('shortcut', key, n, gd, new))

    def required_links(self, csv_path):
        """required_links.csv: name,town_a,town_b,via,max_ratio (towns 'col:row' of a footprint cell; via 'c0:r0:c1:r1' box
        the road must pass, or empty). The link is laid town -> via box -> town on the reuse cost field; unmet = no
        walkable path through the box (terrain closes it): logged, and gate_roads R1 fails."""
        self.required = []
        if not Path(csv_path).exists():
            return
        cost0 = self.reuse_cost()
        nr = np.zeros((ROWS, WIDTH), bool)
        for row in csv.DictReader(open(csv_path, encoding='utf-8')):
            def town_near(s):
                q0, r0 = map(int, s.split(':'))
                cs = [c for c in self.towns if hex_dist(c, (q0, r0)) <= 4]
                return self.towns[min(cs, key=lambda c: (hex_dist(c, (q0, r0)), c))] if cs else None
            ga, gb = town_near(row['town_a']), town_near(row['town_b'])
            if ga is None or gb is None:
                self.required.append({'name': row['name'], 'met': False, 'why': 'town cell is not a footprint cell'})
                continue
            A_, B_ = sorted(self.town_reg[ga]), set(self.town_reg[gb])
            cost = cost0.copy()
            if row.get('land_only') == '1':
                cost[self.bridge] = np.inf
            box = None
            if row.get('via'):
                c0, r0, c1, r1 = map(int, row['via'].split(':'))
                box = {(q, r) for q in range(c0, c1 + 1) for r in range(r0, r1 + 1) if np.isfinite(cost[r, q])}

            def route(stops, allow, unit=False):
                """chain of legs through the stop sets; a third town's sprawl is closed unless that town is a stop: the ppd road
                tracer (t2_ppd.trace_town_routes) stops a walk that enters a foreign sprawl, so a link through one is untraced,
                dropped by trace_repair and pruned (cand_r3 潼關 12-03: region 108's sprawl at 1566,423 cut 洛阳-冯翊)."""
                c_ = cost.copy()
                if unit:
                    # shortest walk instead of the cheapest (12-04 cand_r4: on cliff's d41aa3a8 heights the cheapest 潼關 route
                    # was one hex over the limit); same closures, no slope term: new ground 1, existing road 0.85, the 2-hex
                    # shoulder of a road +4 (a plain unit field laid 2 parallels beside existing roads, gate L4)
                    roadc_ = np.zeros((ROWS, WIDTH), bool)
                    for x_, y_ in self.E:
                        for q_, r_ in (x_, y_):
                            roadc_[r_, q_] = True
                    nr_ = self.near_road(2)
                    c_ = np.where(np.isfinite(c_), np.where(roadc_, 0.85, np.where(nr_, 5.0, 1.0)), np.inf)
                c_[self.A.sprawl & ~np.isin(self.A.region, list(allow))] = np.inf
                path_, cur = None, sorted(stops[0])
                for nxt in stops[1:]:
                    nxt = {x for x in nxt if np.isfinite(c_[x[1], x[0]]) or x in self.towns}
                    if not nxt:
                        return None
                    leg = self.dijkstra(cur, nxt, c_, nr, set(cur) | nxt)
                    if not leg:
                        return None
                    path_ = leg if path_ is None else path_ + leg[1:]
                    cur = [leg[-1]]
                return path_
            stops = [set(A_)] + ([box] if box else []) + [B_]
            # 12-04 (cand_r4 潼關 60 > 59.8): length counted as gate_roads R1 counts it: a town footprint is a node, entering it
            # is one step and crossing it one more (gate _bfs hops), however many footprint cells the path walks inside it
            fp_of = {tuple(c): g for g, v in self.town_reg.items() for c in v}

            def rlen(p_):
                n, k = 0, 0
                for i in range(1, len(p_)):
                    c, pv = tuple(p_[i]), tuple(p_[i - 1])
                    if c in fp_of and fp_of.get(pv) == fp_of[c]:
                        k += 1
                        n += 1 if k == 1 else 0
                    else:
                        k = 0
                        n += 1
                return n
            path = route(stops, {ga, gb})
            crow = min(hex_dist(x, y) for x in A_ for y in B_)
            lim = float(row.get('max_ratio') or 1.3) * crow
            if path is None or rlen(path) > lim:
                # through the third towns whose sprawl the unrestricted route crosses, in route order (vanilla roads go
                # town to town; the tracer registers each leg)
                c_all = cost
                p0, cur = None, sorted(A_)
                for nxt in stops[1:]:
                    leg = self.dijkstra(cur, nxt, c_all, nr, set(cur) | nxt)
                    if not leg:
                        p0 = None
                        break
                    p0 = leg if p0 is None else p0 + leg[1:]
                    cur = [leg[-1]]
                if p0:
                    order, seen_ = [], set()
                    for i, (q, r) in enumerate(p0):
                        g_ = int(self.A.region[r, q])
                        if self.A.sprawl[r, q] and g_ not in (ga, gb) and g_ not in seen_:
                            seen_.add(g_)
                            order.append((i, set(self.town_reg[g_]) if g_ in self.town_reg else None))
                        if box and (q, r) in box and 'box' not in seen_:
                            seen_.add('box')
                            order.append((i, box))
                    if all(o[1] for o in order):
                        stops2 = [set(A_)] + [o[1] for o in order] + [B_]
                        al2 = {ga, gb} | {g for g in seen_ if g != 'box'}
                        p3 = route(stops2, al2)
                        if p3 and (path is None or rlen(p3) < rlen(path)):
                            path = p3
                            self.log.append(('required_via_towns', row['name'], sorted(g for g in seen_ if g != 'box')))
                        if path is None or rlen(path) > lim:
                            p4 = route(stops2, al2, unit=True)
                            if p4 and (path is None or rlen(p4) < rlen(path)):
                                path = p4
                                self.log.append(('required_shortest', row['name'], rlen(p4)))
            if path is None or rlen(path) > lim:
                p5 = route(stops, {ga, gb}, unit=True)
                if p5 and (path is None or rlen(p5) < rlen(path)):
                    path = p5
                    self.log.append(('required_shortest_direct', row['name'], rlen(p5)))
            if path is None or rlen(path) > lim:
                why = 'no walkable path through the via box' if path is None else \
                    f'shortest path through the via box {rlen(path)} road hexes > {lim:.1f} (max_ratio x hex distance {crow})'
                self.required.append({'name': row['name'], 'met': False, 'why': why})
                self.log.append(('required_unmet', row['name'], why))
                continue
            new = self.add_path(path)
            self.req_cells = getattr(self, 'req_cells', set()) | {tuple(c) for c in path}
            self.required.append({'name': row['name'], 'met': True, 'path_len': rlen(path), 'path_steps': len(path) - 1, 'new_edges': new,
                                  'path': [list(map(int, c)) for c in path]})
            self.log.append(('required', row['name'], len(path) - 1, new))

    def dijkstra(self, sources, targets, cost, near_road, own, limit=float('inf')):
        INF = float('inf')
        dist = {}
        prev = {}
        pq = []
        for s in sources:
            dist[s] = 0.0
            heapq.heappush(pq, (0.0, s))
        tm = self.town_mask
        while pq:
            d0, c = heapq.heappop(pq)
            if d0 > dist.get(c, INF):
                continue
            if d0 > limit:
                return None
            if c in targets:
                path = [c]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                return path[::-1]
            for k in range(6):
                n = nb(c[0], c[1], k)
                if n is None:
                    continue
                w = float(cost[n[1], n[0]])
                if not np.isfinite(w):
                    continue
                if near_road[n[1], n[0]] and n not in targets and n not in own:
                    w += 4.0
                if tm[n[1], n[0]] and n not in targets and n not in own:
                    w += 6.0
                if self.sprawl[n[1], n[0]] and n not in targets and n not in own:
                    w += 12.0
                nd = d0 + w
                if nd < dist.get(n, INF):
                    dist[n] = nd
                    prev[n] = c
                    heapq.heappush(pq, (nd, n))
        return None

    # --- output --------------------------------------------------------------------------------------
    def new_mask(self):
        m = np.zeros((ROWS, WIDTH), np.int32)
        for x, y in sorted(self.E):
            for d in range(6):
                if nb(x[0], x[1], d) == y:
                    m[x[1], x[0]] |= 1 << d
                    m[y[1], y[0]] |= 1 << ((d + 3) % 6)
                    break
            else:
                raise AssertionError(('not neighbours', x, y))
        # west of C0 unchanged byte for byte
        m[:, :C0] = self.mask0[:, :C0]
        return m


def main():
    base, hexp, ppdsrc, outd = sys.argv[1:5]
    outd = Path(outd)
    outd.mkdir(parents=True, exist_ok=True)
    P = Planner(base, hexp, ppdsrc)
    before, _ = analyse(P.A, C0)
    P.load_edges()
    P.set_anchors()
    P.drop_unwalkable()
    P.heal_ends()
    P.prune_spurs()
    P.drop_orphans()
    P.ford_completion()
    P.dedupe()
    P.connect()
    P.required_links(HERE / 'required_links.csv')
    P.shortcuts()
    P.dedupe()
    P.prune_spurs()
    P.trace_repair(outd)
    P.dedupe()
    P.prune_spurs()
    P.trace_repair(outd)
    m = P.new_mask()
    old = P.mask0
    diff = np.argwhere(m != old)
    rows = []
    for r, q in sorted(map(tuple, diff.tolist()), key=lambda x: (x[1], x[0])):
        rows.append({'col': q, 'row': r, 'region': P.A.hx.region_name(int(P.A.region[r, q])) if P.A.region[r, q] >= 0 else '',
                     'byte5_old': int(old[r, q]), 'byte5_new': int(m[r, q]), 'step': 'v2road'})
    for row in rows:
        if isinstance(row['region'], bytes):
            row['region'] = row['region'].decode()
    with open(outd / 'road_delta.csv', 'w', newline='') as fp:
        w = csv.DictWriter(fp, ['col', 'row', 'region', 'byte5_old', 'byte5_new', 'step'])
        w.writeheader()
        w.writerows(rows)
    np.save(outd / 'road_mask_new.npy', m.astype(np.uint8))
    plan = {
        'base_pack': str(base), 'hex': str(hexp), 'ppdsrc': str(ppdsrc),
        'before': before,
        'log': [list(map(str, x)) for x in P.log],
        'removed': {'unwalkable': P.removed_unwalkable, 'spurs': P.removed_spurs,
                    'orphans': P.removed_orphans, 'duplicates': P.removed_dupes},
        'added': P.added_all,
        'shortcuts': getattr(P, 'shortcut_links', []),
        'required': getattr(P, 'required', []),
        'ford_links': P.ford_links,
        'healed': P.healed,
        'unreachable': getattr(P, 'unreachable', []),
        'changed_cells': len(rows),
    }
    (outd / 'road_plan.json').write_text(json.dumps(plan, ensure_ascii=False, default=str))
    print('ROAD_LOGIC changed', len(rows), 'added links', len(P.added), 'unreachable', plan['unreachable'])
    for x in P.log:
        if x[0] != 'spur':
            print(' ', x[:4] if len(x) > 4 else x)
    print('  spur passes', sum(1 for x in P.log if x[0] == 'spur'), 'spur cells', len(P.removed_spurs))


if __name__ == '__main__':
    main()

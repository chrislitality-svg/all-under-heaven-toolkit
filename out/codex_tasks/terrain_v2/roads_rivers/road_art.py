"""Road decals for the v2 east road network (rule 5): redraw every east road decal along the final logic roads.

  road_art.py TILE_LIST_IN HEIGHT_SOURCE_PACK HEX ROAD_MASK.npy TILE_LIST_OUT REPORT.json

- removes every east (tile col >= 2032) a=7 record of folder `roads` or `roads_climate`;
- strokes = the logic road chains of ROAD_MASK (bits as map_data byte 5), joined straight through junctions (>= 110 deg),
  cut at ford/bridge sea cells (vanilla ferry crossings: decals end at the banks) and at the first hex of a town footprint
  (vanilla: 87% of roads draw into the first footprint hex, never through the town);
- each stroke is chained with port-matched vanilla road pieces (road_beam.Router, learned on the vanilla west's roads_climate),
  thin pieces 2x2, 4x2, 6x2 (2 cells across); TRUNK strokes (busiest 22% of road hexes by town-to-town traffic, not next to
  impassable ground; control 12-03 after the r1 shots) may also use vanilla's wide 8x3 / 8x5, at vanilla's own usage weights
  (--no-trunk: thin only);
- pieces are written in the `roads` folder (same piece names as roads_climate): `roads_climate` is invisible in game unless the
  ground under it is dug out (FIX2), and digging out layer 1 gives black cracks (coast2, banned);
- climate byte b: vanilla's rule (road code = climate code of the dominant layer-6 ground within 10 hex, ground 5 -> 7, then a
  9-piece running mode along each stroke so one road keeps one code between areas);
- hmin/hmax from the height source's lf_height_map (tiles.record_heights).
Layer 1/6 ground is never touched. West records stay byte-identical.
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import collections
import json
import math
import struct
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
R = Path(_AUH_ROOT + '')
sys.path[:0] = [str(HERE), str(R / 'out/build/east_geo_r6/tiles'), str(R / 'out/build/east_geo_r6/w23/world/r8'),
                str(R / 'out/codex_tasks/mt0_baseline/out'), str(R / 'tools'), str(R / 'pytools')]
sys.dont_write_bytecode = True
import tiles as T  # noqa: E402
import road_beam  # noqa: E402
from roadgraph import Logic, nb, ROWS, WIDTH  # noqa: E402

EAST_CELL = 1880          # tile col of hex col 940 (west of it stays vanilla byte for byte)
ROADS_FAMILY_CELL = 1880  # every redrawn road (hex col 940+) uses the `roads` family: roads_climate shows only on dug-out ground (FIX2)
THIN = ('2x2', '4x2', '6x2')
WIDE = THIN + ('8x3', '8x5')
TRUNK_SHARE = 0.22   # vanilla west: 8x3 + 8x5 carry 22% of roads_climate length (6448 of 29524 piece-cells, 12-03)


def trunk_cells(L, edges, towns, k=4, cap=90, water=frozenset()):
    """trunk roads (control 12-03, r1 shots: east roads read thinner and paler than vanilla's Via Egnatia): road traffic =
    shortest road paths from every town to its k nearest towns by road; the busiest TRUNK_SHARE of road hexes, away from
    impassable ground (wide white roads on ridges were rejected 11-18), may use vanilla's wide 8x3 / 8x5 pieces."""
    adj = collections.defaultdict(set)
    for x, y in edges:
        adj[x].add(y)
        adj[y].add(x)
    tcell = collections.defaultdict(list)
    for cl in adj:
        if cl in towns:
            tcell[towns[cl]].append(cl)
    traffic = collections.Counter()
    for reg, srcs in tcell.items():
        prev = {s_: None for s_ in srcs}
        dist = {s_: 0 for s_ in srcs}
        dq = collections.deque(srcs)
        found = []
        while dq and len(found) < k:
            u = dq.popleft()
            if dist[u] >= cap:
                break
            for v in adj[u]:
                if v in dist:
                    continue
                dist[v] = dist[u] + 1
                prev[v] = u
                if v in towns and towns[v] != reg and towns[v] not in {towns[f] for f in found}:
                    found.append(v)
                dq.append(v)
        for t in found:
            u = t
            while u is not None:
                traffic[u] += 1
                u = prev[u]
    road = [cl for cl in adj if cl[0] >= 940 and cl not in towns]
    near_block = set()
    for cl in road:
        for d in range(6):
            n = nb(cl[0], cl[1], d)
            # wide pieces never next to impassable ground (ridges), sea / ford cells or a river hex: mapcheck D9 (decals
            # poking through drawn water) caught 8x3 / 8x5 roads running into riverbeds on the beta (江夏 1618,366)
            if n and (L.impass[n[1], n[0]] or L.kind[n[1], n[0]] == 1 or L.bridge[n[1], n[0]] or n in water):
                near_block.add(cl)
        if cl in water:
            near_block.add(cl)
    cand = sorted((cl for cl in road if traffic[cl] > 0 and cl not in near_block), key=lambda x: -traffic[x])
    return set(cand[:int(TRUNK_SHARE * len(road))])


def hex_tile(c, r):
    """hex centre in tile cells (row north-down, col). Odd hex columns sit half a hex (1 tile row) higher: vanilla roads hit
    97.9% of road hexes with the parity term on both parities, 84.7% on odd columns without it (12-03)."""
    return 1760 - 2 * r - (c & 1), 2 * c + 1


def hex_box(q, r):
    """origin (row, col) of the 2x2 tile box on hex (q, r) (= the river step's 2x2 piece origin)."""
    return 1760 - 2 * r - 1 - (q & 1), 2 * q


def exit_port(cell, nbr):
    """port (x, y, dx, dy) relative to cell's 2x2 box origin where the line to the neighbour leaves the box; inward tangent."""
    cy, cx = hex_tile(*cell)
    ny, nx = hex_tile(*nbr)
    dy, dx = ny - cy, nx - cx
    t = min(1.0 / abs(dx) if dx else math.inf, 1.0 / abs(dy) if dy else math.inf)
    x, y = 1 + dx * t, 1 + dy * t
    if abs(x) < 1e-6:
        return (0.0, y, 1, 0)
    if abs(x - 2) < 1e-6:
        return (2.0, y, -1, 0)
    if abs(y) < 1e-6:
        return (x, 0.0, 0, 1)
    return (x, 2.0, 0, -1)


def special_cells(L, edges, strs, rec, r, c, rivers_json):
    """vanilla join pieces on the road network (rule 7, soft ends and joins):
      crossing  road hex on a river polyline (degree 2, outside towns/fords): the river piece there is replaced by the
                vanilla river_crossing whose river ports equal it and whose road ports fit the road;
      junction  degree-3 road hex outside towns: 2x2_junction (fit error <= 1.5);
      endpiece  the road hex next to a town footprint (degree 2): 2x2_endpiece, port facing away from the town.
    Returns {cell: (name, flag, row, col)}, river record indices to drop, and counts."""
    sys.path.insert(0, str(HERE / 'rivers'))
    import special_pieces as SP
    adj = collections.defaultdict(set)
    for x, y in edges:
        adj[x].add(y)
        adj[y].add(x)
    towns = L.towns()

    def plain(cl):
        q, w = cl
        return q >= 940 and cl not in towns and not L.bridge[w, q] and L.kind[w, q] != 1
    out, drop, cnt = {}, [], collections.Counter()
    if rivers_json:
        SP._model()
        pl = json.load(open(rivers_json))['polylines']
        rh = {tuple(h) for p in (pl.values() if isinstance(pl, dict) else pl) for h in p['hexes']}
        fold = [x.split('\\')[3] if len(x.split('\\')) > 4 else '' for x in strs]
        at = {}
        for i in np.nonzero((rec['a'] == 7) & (c >= 1880))[0]:
            if fold[rec['s'][i]] == 'river':
                at[(int(r[i]), int(c[i]))] = i
        for cl in sorted(rh & set(adj)):
            if not plain(cl) or len(adj[cl]) != 2:
                continue
            row0, col0 = hex_box(*cl)
            i = at.get((row0, col0))
            if i is None:
                cnt['crossing_no_river_piece'] += 1
                continue
            P, W_, H_ = SP.image_ports(SP._CAT, strs[rec['s'][i]].lower(), int(rec['f'][i]))
            if len(P) != 2 or (W_, H_) != (2, 2):
                cnt['crossing_river_not_2port'] += 1
                continue
            ab = lambda p: (p[0] + col0, p[1] + row0, p[2], p[3])  # noqa: E731
            n1, n2 = sorted(adj[cl])
            fit = SP.crossing_fit(ab(P[0]), ab(P[1]), ab(exit_port(cl, n1)), ab(exit_port(cl, n2)))
            if fit is None or fit[4] > 2.0:
                cnt['crossing_no_fit'] += 1
                continue
            out[cl] = fit[:4]
            drop.append(int(i))
            cnt['crossing'] += 1
    # two special pieces never touch along the road (no chain between them to join the ports): crossings first,
    # then endpieces, then junctions; a junction never sits next to a town footprint
    def free(cl):
        return not any(n in out for n in adj[cl])
    for cl in sorted(adj):
        if cl in out or not plain(cl):
            continue
        ns = sorted(adj[cl])
        if len(ns) == 2:
            # a road end at a town footprint, or at a ford bank (the next road hex is a bridge / sea cell: the stroke is cut
            # there, and a long piece ending at the bank overhangs the water - r1 shots 白马津 "white arc on the river")
            tn = [n for n in ns if n in towns]
            if not tn:
                tn = [n for n in ns if L.bridge[n[1], n[0]] or L.kind[n[1], n[0]] == 1]
                if len(tn) == 1:
                    cnt['bank_end'] += 1
            if len(tn) == 1:
                if not free(cl):
                    cnt['endpiece_next_to_special'] += 1
                    continue
                away = [n for n in ns if n not in tn][0]
                nm, f = SP.endpiece(exit_port(cl, away))
                out[cl] = (nm, f) + hex_box(*cl)
                cnt['endpiece'] += 1
    for cl in sorted(adj):
        if cl in out or not plain(cl):
            continue
        ns = sorted(adj[cl])
        if len(ns) == 3:
            if not free(cl) or any(n in towns for n in ns):
                cnt['junction_next_to_special_or_town'] += 1
                continue
            nm, f, err = SP.junction([exit_port(cl, n) for n in ns])
            if err <= 1.5:
                out[cl] = (nm, f) + hex_box(*cl)
                cnt['junction'] += 1
            else:
                cnt['junction_no_fit'] += 1
    return out, drop, cnt


def special_road_ports(nm, f):
    """road ports (relative to the 2x2 origin, inward) of a placed special piece, from the fitted model."""
    sys.path.insert(0, str(HERE / 'rivers'))
    import special_pieces as SP
    m = SP._model()
    stem = nm.split('\\')[4]
    if '_endpiece_' in stem:
        return SP.transform([tuple(m['endpiece'][stem.split('_')[-1]])], 2, 2, int(f))
    if '_junction_' in stem:
        return SP.transform([tuple(p) for p in m['junction']], 2, 2, int(f))
    riv, road = SP.crossing_canon(stem, m.get('token_fit'))
    return SP.transform(road, 2, 2, int(f), m['crossing_b4'])


def chain_ports(router, poly, occ=None, beam=40, start=None, end=None):
    """road_beam.Router.chain with pinned ends: start = (x, y, dx, dy) port of the special piece the chain leaves (its
    inward tangent), end = the port of the special piece the chain must arrive at. Returns (pieces, frac, ends_met)."""
    from scipy.spatial import cKDTree
    poly = np.asarray(poly, float)
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(poly, axis=0).T))]
    L = d[-1]
    n = max(2, int(L * 4))
    tt = np.linspace(0, L, n)
    dense = np.c_[np.interp(tt, d, poly[:, 0]), np.interp(tt, d, poly[:, 1])]
    tree = cKDTree(dense[:, ::-1])
    arc = tt
    if start is not None:
        B = [(0.0, 0.0, tuple(float(v) for v in start), ())]
    else:
        y0, x0 = poly[0]
        y1, x1 = dense[min(8, n - 1)]
        dv = np.array([x1 - x0, y1 - y0])
        dv = dv / (np.linalg.norm(dv) + 1e-9)
        B = []
        for (tx, ty) in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if tx * dv[0] + ty * dv[1] > -0.2:
                for jx in (-1, 0, 1):
                    if tx:
                        px, py = float(round(x0)), math.floor(y0) + 0.5 + jx
                    else:
                        px, py = math.floor(x0) + 0.5 + jx, float(round(y0))
                    B.append((0.3 * abs(jx), 0.0, (px, py, -tx, -ty), ()))

    def at_end(st):
        return end is not None and abs(st[0] - end[0]) < 0.01 and abs(st[1] - end[1]) < 0.01 and \
            st[2] == -end[2] and st[3] == -end[3]
    best_done = None
    for step in range(int(L * 2) + 24):
        nb_ = []
        for cost, prog, (px, py, ix, iy), path in B:
            if at_end((px, py, ix, iy)) and path:
                nb_.append((cost, prog, (px, py, ix, iy), path))
                continue
            for s_, f_, (ex, ey), (qx, qy, qdx, qdy), K, cur, wc in router.moves.get((-ix, -iy), ()):
                ox, oy = px - ex, py - ey
                if ox != int(ox) or oy != int(oy):
                    continue
                pts = cur + [ox, oy]
                dd, ii = tree.query(pts)
                if dd.max() > 3.0:
                    continue
                a_new = arc[ii[-1]]
                if a_new < prog - 0.5:
                    continue
                c_ = cost + float(dd.mean()) + 0.15 * wc + 0.6 * max(0.0, prog - a_new + 0.3)
                if occ is not None:
                    r0, c0 = int(oy), int(ox)
                    if occ[max(0, r0):r0 + K, max(0, c0):c0 + K].any():
                        c_ += 0.8
                nb_.append((c_, max(prog, a_new), (qx + ox, qy + oy, qdx, qdy), path + ((s_, f_, int(oy), int(ox)),)))
        if not nb_:
            break
        nb_.sort(key=lambda q: q[0] - 0.9 * q[1])
        seen, B = set(), []
        for q in nb_:
            if q[2] in seen:
                continue
            seen.add(q[2])
            B.append(q)
            if len(B) >= beam:
                break
        for q in B:
            ok = at_end(q[2]) if end is not None else q[1] >= L - 0.8
            if ok and q[3] and (best_done is None or q[0] < best_done[0]):
                best_done = q
        if best_done is not None and all((at_end(q[2]) if end is not None else q[1] >= L - 0.8) or q[0] > best_done[0] for q in B):
            break
    met = best_done is not None
    if best_done is None and end is not None:
        return chain_ports(router, poly, occ, beam, start, None)[:2] + (False,)
    out = best_done or (max(B, key=lambda q: q[1] - 0.2 * q[0]) if B else None)
    return (list(out[3]), min(1.0, out[1] / max(L, 1e-9)), met) if out else ([], 0.0, False)


def cut_at(strokes, special, towns):
    """split strokes at special cells (excluded); each piece remembers the special cell it ends on (for its end port)."""
    res = []
    for line in strokes:
        cur, head = [], None
        for cl in line:
            if cl in special:
                if len(cur) >= 1:
                    res.append((head, cur, cl))
                cur, head = [], cl
            else:
                cur.append(cl)
        if cur:
            res.append((head, cur, None))
    return [(h, p, t) for h, p, t in res if not all(cl in towns for cl in p) and (len(p) >= 2 or (len(p) == 1 and (h or t)))]


def strokes_from_mask(L: Logic, mask, c0=1016):
    edges = set()
    for r, q in zip(*np.nonzero(mask)):
        q, r = int(q), int(r)
        v = int(mask[r, q])
        for d in range(6):
            if v >> d & 1:
                n = nb(q, r, d)
                if n and int(mask[n[1], n[0]]) >> ((d + 3) % 6) & 1:
                    edges.add(tuple(sorted(((q, r), n))))
    adj = collections.defaultdict(set)
    for x, y in edges:
        adj[x].add(y)
        adj[y].add(x)
    towns = L.towns()
    nodes = {c for c, ns in adj.items() if len(ns) != 2 or c in towns}
    segs, used = [], set()
    for s in sorted(nodes):
        for n in sorted(adj[s]):
            if (s, n) in used:
                continue
            path = [s, n]
            used.add((s, n))
            used.add((n, s))
            prev, cur = s, n
            while cur not in nodes:
                nxt = sorted(x for x in adj[cur] if x != prev)
                prev, cur = cur, nxt[0]
                used.add((prev, cur))
                used.add((cur, prev))
                path.append(cur)
            segs.append(path)
    # drop segments wholly inside one town footprint (town-internal links)
    segs = [p for p in segs if not all(c in towns for c in p)]
    # east only (a segment may start west of the seam; keep it if any cell is east)
    segs = [p for p in segs if any(q >= c0 for q, _ in p)]
    # stitch through junctions (not through towns): straightest pairs first, >= 110 deg
    ends = collections.defaultdict(list)
    for k, p in enumerate(segs):
        ends[p[0]].append((k, 0))
        ends[p[-1]].append((k, 1))

    def outdir(k, e):
        p = segs[k] if e == 0 else segs[k][::-1]
        a, b = hex_tile(*p[0]), hex_tile(*p[min(3, len(p) - 1)])
        return math.atan2(b[0] - a[0], b[1] - a[1])

    link = {}
    for node, lst in sorted(ends.items()):
        if len(lst) < 2 or node in towns:
            continue
        pairs = []
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                d = abs((outdir(*lst[i]) - outdir(*lst[j]) + math.pi) % (2 * math.pi) - math.pi)
                pairs.append((-d, i, j))
        used_ = set()
        for negd, i, j in sorted(pairs):
            if i in used_ or j in used_ or -negd < math.radians(110):
                continue
            used_ |= {i, j}
            link[lst[i]] = lst[j]
            link[lst[j]] = lst[i]
    done, strokes = set(), []
    for k in range(len(segs)):
        if k in done:
            continue
        cur, e, back = k, 0, {k}
        while (cur, e) in link:
            nk, ne = link[(cur, e)]
            if nk in back:
                break
            back.add(nk)
            cur, e = nk, 1 - ne
        line, kk, ee = [], cur, e
        while kk not in done:
            done.add(kk)
            p = segs[kk] if ee == 0 else segs[kk][::-1]
            line += p if not line else p[1:]
            nxt = link.get((kk, 1 - ee))
            if nxt is None or nxt[0] in done:
                break
            kk, ee = nxt[0], nxt[1]
        strokes.append(line)
    # trim into towns: keep the first footprint cell, drop the rest of the footprint
    out = []
    for line in strokes:
        i0, i1 = 0, len(line) - 1
        while i0 + 1 <= i1 and line[i0] in towns and line[i0 + 1] in towns:
            i0 += 1
        while i1 - 1 >= i0 and line[i1] in towns and line[i1 - 1] in towns:
            i1 -= 1
        line = line[i0:i1 + 1]
        # cut at bridge / sea cells (ferry crossings: decals end at the banks)
        cur = []
        for c in line:
            if L.bridge[c[1], c[0]] or L.kind[c[1], c[0]] == 1:
                if len(cur) >= 2:
                    out.append(cur)
                cur = []
            else:
                cur.append(c)
        if len(cur) >= 2:
            out.append(cur)
    return out, edges


def smooth(poly, k=5):
    poly = np.asarray(poly, float)
    if len(poly) < k:
        return poly
    pad = np.vstack([poly[:1].repeat(k // 2, 0), poly, poly[-1:].repeat(k // 2, 0)])
    sm = np.stack([np.convolve(pad[:, j], np.ones(k) / k, 'valid') for j in (0, 1)], 1)
    sm[0], sm[-1] = poly[0], poly[-1]
    return sm


def climate_codes(rec, strs, r, c, new_rc, stroke_of):
    grp = lambda x: 'green' if x.startswith(('grass', 'farmland', 'swamp')) else (
        'sand' if x.startswith('sand') else ('mud' if x.startswith('mud') else 'other'))
    fam = [(q.split('\\')[3] if len(q.split('\\')) > 3 else '') for q in strs]
    GK = np.full((1761, 4080), -1, np.int16)
    keys = {}
    g6 = np.nonzero((rec['a'] == 6) & (c >= 1980))[0]
    for i in g6:
        kk = (grp(fam[rec['s'][i]]), int(rec['b'][i]))
        keys.setdefault(kk, len(keys))
        k2 = int(T.tile_size(strs[rec['s'][i]]) or 1)
        GK[r[i]:r[i] + k2, c[i]:c[i] + k2] = keys[kk]
    inv = {v: k for k, v in keys.items()}
    code = []
    for rr, cc in new_rc:
        w = GK[max(0, rr - 20):rr + 22, max(0, cc - 20):cc + 22]
        w = w[w >= 0]
        b = inv[int(np.bincount(w).argmax())][1] if w.size else 3
        code.append(7 if b == 5 else (b if b else 3))
    code = np.array(code, np.uint8)
    by = collections.defaultdict(list)
    for j, p in enumerate(stroke_of):
        by[p].append(j)
    for p, js in by.items():
        if len(js) < 3:
            continue
        cs = code[js].copy()
        for t in range(len(js)):
            cs[t] = collections.Counter(code[js][max(0, t - 4):t + 5].tolist()).most_common(1)[0][0]
        code[js] = cs
    return code


def main():
    tl_in, hpack, hexp, maskp, tl_out, repp = sys.argv[1:7]
    rivers_json = sys.argv[sys.argv.index('--rivers-edits') + 1] if '--rivers-edits' in sys.argv else None
    hdr, table, strs, rec = T.read_tile_list(tl_in)
    r, c = T.rc(rec)
    fold = np.array([T.folder(s) if len(s.split('\\')) > 4 else '' for s in strs])
    # vanilla west roads_climate usage -> router (thin pieces only)
    west_road = (rec['a'] == 7) & (fold[rec['s']] == 'roads_climate') & (c < EAST_CELL)
    usage = collections.Counter(rec['s'][west_road].tolist())
    router = road_beam.Router(strs, usage, allow=THIN)
    router_wide = road_beam.Router(strs, usage, allow=WIDE)
    # old east roads out
    old = (rec['a'] == 7) & np.isin(fold[rec['s']], ['roads', 'roads_climate']) & (c >= EAST_CELL)
    keep = rec[~old]
    L = Logic(hexp)
    mask = np.load(maskp).astype(np.int32)
    strokes, edges = strokes_from_mask(L, mask, c0=940)
    special, drop_riv, scnt = special_cells(L, edges, strs, rec, r, c, rivers_json)
    if drop_riv:
        dmask = np.zeros(len(rec), bool)
        dmask[drop_riv] = True
        keep = rec[~old & ~dmask]
    pieces = cut_at(strokes, special, L.towns())
    # string table: `roads` names for every roads_climate piece the router may use
    idx = {s: i for i, s in enumerate(strs)}
    strs2 = list(strs)

    def roads_name(si, col):
        nm = strs[si]
        if col >= ROADS_FAMILY_CELL:
            nm = nm.replace('\\roads_climate\\', '\\roads\\')
        if nm not in idx:
            idx[nm] = len(strs2)
            strs2.append(nm)
        return idx[nm]

    KS = np.array([T.tile_size(s) or 0 for s in strs])
    occ = np.zeros((1761, 4080), bool)
    for cl, (nm, f, rr, cc) in special.items():
        occ[max(0, rr):rr + 2, cc:cc + 2] = True

    sports = {cl: special_road_ports(nm, f) for cl, (nm, f, rr, cc) in special.items()}

    def sp_port(sp, nbr):
        """the placed special piece's road port that serves the branch toward nbr (absolute, its inward tangent)."""
        want = exit_port(sp, nbr)
        x, y, dx, dy = min(sports[sp], key=lambda p: math.hypot(p[0] - want[0], p[1] - want[1]) + (1 - p[2] * want[2] - p[3] * want[3]))
        b = hex_box(*sp)
        return (b[1] + x, b[0] + y, dx, dy)

    def port_pt(sp, nbr):
        x, y, _, _ = sp_port(sp, nbr)
        return (y, x)
    ends_met = collections.Counter()
    water = set()
    if rivers_json:
        pl_ = json.load(open(rivers_json))['polylines']
        water = {tuple(h) for p_ in (pl_.values() if isinstance(pl_, dict) else pl_) for h in p_['hexes']}
    trunk = trunk_cells(L, edges, L.towns(), water=water) if '--no-trunk' not in sys.argv else set()
    wide_strokes = 0
    strokes = [p for _, p, _ in pieces]
    new, stroke_of, fr_all, seen = [], [], [], set()
    for k, (head, line, tail) in enumerate(pieces):
        pts = [hex_tile(q, rw) for q, rw in line]
        poly = smooth(pts) if len(pts) >= 2 else np.asarray(pts, float)
        if head is not None:
            poly = np.vstack([np.asarray([port_pt(head, line[0])], float), poly])
        if tail is not None:
            poly = np.vstack([poly, np.asarray([port_pt(tail, line[-1])], float)])
        if len(poly) < 2:
            continue
        st = sp_port(head, line[0]) if head is not None else None
        en = sp_port(tail, line[-1]) if tail is not None else None
        is_trunk = len(line) >= 6 and sum(cl in trunk for cl in line) >= 0.6 * len(line)
        wide_strokes += is_trunk
        ch, fr, met = chain_ports(router_wide if is_trunk else router, poly, occ=occ, start=st, end=en)
        ends_met['start' + ('_pinned' if st else '_free')] += 1
        ends_met['end_' + ('met' if met else 'missed') if en else 'end_free'] += 1
        fr_all.append(fr)
        for s, f, rr, cc in ch:
            if rr < 0 or cc < EAST_CELL - 2 or (s, rr, cc) in seen:
                continue
            seen.add((s, rr, cc))
            new.append((s, f, rr, cc))
            stroke_of.append(k)
            occ[max(0, rr):rr + KS[s], cc:cc + KS[s]] = True
    def missing():
        miss = []
        tot = 0
        for q, rw in sorted({x for e in edges for x in e}):
            if q < 940 or L.bridge[rw, q] or L.kind[rw, q] == 1 or L.slot[rw, q] == 0:
                continue
            tot += 1
            tr, tc = 1760 - 2 * rw - 1 - (q & 1), 2 * q
            if not occ[max(0, tr):tr + 2, tc:tc + 2].any():
                miss.append((q, rw))
        return miss, tot

    # fill passes: every uncovered run of a stroke (padded by 2 hexes each side) is chained again on its own
    for _pass in range(3):
        miss, tot = missing()
        ms = set(miss)
        if not ms:
            break
        for k, line in enumerate(strokes):
            i = 0
            while i < len(line):
                if line[i] not in ms:
                    i += 1
                    continue
                j = i
                while j + 1 < len(line) and line[j + 1] in ms:
                    j += 1
                a, b = max(0, i - 2), min(len(line) - 1, j + 2)
                seg = line[a:b + 1]
                if len(seg) >= 2:
                    poly = smooth([hex_tile(q, rw) for q, rw in seg], 3)
                    ch, fr = router.chain(poly, occ=None)
                    for s_, f_, rr, cc in ch:
                        if rr < 0 or cc < EAST_CELL - 2 or (s_, rr, cc) in seen:
                            continue
                        seen.add((s_, rr, cc))
                        new.append((s_, f_, rr, cc))
                        stroke_of.append(k)
                        occ[max(0, rr):rr + KS[s_], cc:cc + KS[s_]] = True
                i = j + 1
    miss, tot = missing()
    cov_cells = tot - len(miss)
    for cl, (nm, f, rr, cc) in sorted(special.items()):
        if nm not in idx:
            idx[nm] = len(strs2)
            strs2.append(nm)
        new.append((('name', idx[nm]), int(f), int(rr), int(cc)))
        stroke_of.append(-1 - len(new))
    A = np.zeros(len(new), T.REC_DT)
    A['s'] = [n[0][1] if isinstance(n[0], tuple) else roads_name(n[0], n[3]) for n in new]
    A['pos'] = [(n[2] << 16) | n[3] for n in new]
    A['f'] = [n[1] for n in new]
    A['a'] = 7
    A['b'] = climate_codes(keep, strs, *T.rc(keep), [(n[2], n[3]) for n in new], stroke_of)
    import mt_lib
    with mt_lib.Packs([hpack]) as pk:
        _, mips = pk.dds('terrain/campaigns/xiyu_attila_map/lf_height_map.dds')
        HQ = np.asarray(mips[0])
    K2 = np.array([T.tile_size(strs2[s]) or 2 for s in A['s']])
    lo, hi = T.record_heights(HQ, (A['pos'] >> 16).astype(np.int64), (A['pos'] & 0xffff).astype(np.int64), K2)
    A['hmin'], A['hmax'] = lo, hi
    table2 = bytes([1]) + struct.pack('<I', len(strs2)) + b''.join(struct.pack('<H', len(s)) + s.encode('ascii') for s in strs2)
    out = np.concatenate([keep, A])
    T.write_tile_list(tl_out, hdr, table2, out)
    sizes = collections.Counter(strs2[s].split('\\')[4].split('_')[0] for s in A['s'] if 'river_crossing' not in strs2[s] and '_endpiece_' not in strs2[s] and '_junction_' not in strs2[s])
    rep = {
        'strokes': len(strokes), 'stroke_len_p50': int(np.median([len(x) for x in strokes])) if strokes else 0,
        'routed_full': int(sum(f >= 0.99 for f in fr_all)), 'routed_mean': float(np.mean(fr_all)) if fr_all else 0,
        'old_removed': int(old.sum()), 'new_pieces': len(A), 'sizes': dict(sizes),
        'climate': dict(collections.Counter(A['b'].tolist())),
        'road_cells_east_outside_towns': cov_cells + len(miss), 'covered': cov_cells, 'missed': len(miss),
        'missed_cells': miss[:400], 'special': dict(scnt), 'river_pieces_replaced': len(drop_riv), 'ends': dict(ends_met), 'trunk_cells': len(trunk), 'trunk_strokes': int(wide_strokes),
    }
    Path(repp).write_text(json.dumps(rep, ensure_ascii=False, indent=1, default=int))
    print('ROAD_ART pieces', len(A), 'removed', int(old.sum()), 'covered %d/%d' % (cov_cells, cov_cells + len(miss)), dict(sizes), rep['climate'],
          'special', dict(scnt), 'ends', dict(ends_met))


if __name__ == '__main__':
    main()

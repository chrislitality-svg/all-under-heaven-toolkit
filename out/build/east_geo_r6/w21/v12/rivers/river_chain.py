"""River decals for the east: learn from vanilla which decal follows which, then walk a river polyline with those joins, so every seam is one vanilla shows.

A state is (string, flag). A join (A, fa) -> (B, fb, dr, dc) is kept when vanilla has it at least MIN_SEEN times between two neighbouring decals.
Rows and cols are tile cells: 2 per hex col, 2 per hex row, row 0 north, as in terrain.tile_list.
usage: river_chain.py  (from east_geo/) writes w21/v12/rivers/joins.pkl and prints the self test on vanilla rivers."""
import collections, os, pickle, sys
import numpy as np
sys.path.insert(0, 'tiles')
import tiles as T

VANILLA = '../east_probe/vanilla/terrain/campaigns/main_attila_map/terrain.tile_list'
OUT = 'w21/v12/rivers/joins.pkl'
MIN_SEEN = 2


def load():
    hdr, tb, strs, rec = T.read_tile_list(VANILLA)
    idx = [i for i, s in enumerate(strs) if '\\river\\' in s.lower() or '\\river_crossing\\' in s.lower() or '\\river_start\\' in s.lower() or '\\river_mouth\\' in s.lower()]
    R = rec[np.isin(rec['s'], idx)]
    return strs, R


def size(s):
    return T.tile_size(s)


def learn(strs, R):
    """Decals are thin chains: join each decal to its nearest neighbours whose squares touch."""
    n = len(R); r = (R['pos'] >> 16).astype(int); c = (R['pos'] & 0xffff).astype(int)
    K = np.array([size(strs[s]) for s in R['s']]); cy = r + K / 2.0; cx = c + K / 2.0
    grid = collections.defaultdict(list)
    for i in range(n): grid[(r[i] // 16, c[i] // 16)].append(i)
    join = collections.Counter(); deg = np.zeros(n, int)
    for i in range(n):
        near = []
        for a in range(r[i] // 16 - 1, r[i] // 16 + 2):
            for b in range(c[i] // 16 - 1, c[i] // 16 + 2):
                for j in grid.get((a, b), ()):
                    if j == i: continue
                    gap_r = max(r[j] - (r[i] + K[i]), r[i] - (r[j] + K[j])); gap_c = max(c[j] - (c[i] + K[i]), c[i] - (c[j] + K[j]))
                    if gap_r <= 0 and gap_c <= 0: near.append((abs(cy[i] - cy[j]) + abs(cx[i] - cx[j]), j))
        near.sort(); deg[i] = len(near)
        for _, j in near[:2]:
            join[(int(R['s'][i]), int(R['f'][i]), int(R['s'][j]), int(R['f'][j]), int(r[j] - r[i]), int(c[j] - c[i]))] += 1
    return join, deg


def build_table(join):
    table = collections.defaultdict(list)
    for (a, fa, b, fb, dr, dc), k in join.items():
        if k >= MIN_SEEN: table[(a, fa)].append((b, fb, dr, dc, k))
    return table


def centre(s, r, c, strs):
    K = size(strs[s]); return r + K / 2.0, c + K / 2.0


def walk(path, table, strs, start=None, beam=60, step_guard=4000):
    """path: N x 2 array of (row, col) tile cells. Beam search over joins, staying near the path and moving along it. Returns the placed decals [(s, f, r, c)], worst distance from the path, and how much of it was reached."""
    path = np.asarray(path, float)
    seg = np.diff(path, axis=0); L = np.hypot(seg[:, 0], seg[:, 1]); cum = np.r_[0, np.cumsum(L)]; total = cum[-1]
    def project(y, x):
        d = np.c_[y - path[:-1, 0], x - path[:-1, 1]]
        t = np.clip((d * seg).sum(1) / np.maximum(L * L, 1e-6), 0, 1)
        py = path[:-1, 0] + t * seg[:, 0]; px = path[:-1, 1] + t * seg[:, 1]; dist = np.hypot(y - py, x - px)
        k = int(np.argmin(dist)); return float(dist[k]), float(cum[k] + t[k] * L[k])
    if start is None:
        # any state with joins, placed on the first point
        keys = sorted(table, key=lambda k: -sum(x[4] for x in table[k]))[:40]
        start = [(k[0], k[1], int(path[0, 0]), int(path[0, 1])) for k in keys]
    Bm = []
    for s, f, r, c in start:
        y, x = centre(s, r, c, strs); d, a = project(y, x)
        Bm.append((d, a, [(s, f, r, c)], {(r, c)}, d))
    best = None
    for _ in range(step_guard):
        nx = []
        for score, a, pl, seen, worst in Bm:
            s, f, r, c = pl[-1]
            for b, fb, dr, dc, k in table.get((s, f), ()):
                nr, nc = r + dr, c + dc
                if (nr, nc) in seen: continue
                y, x = centre(b, nr, nc, strs); d, a2 = project(y, x)
                if a2 < a - 1.0 or d > 22: continue          # no going back, no wandering
                nx.append((worst * 0.0 + d * 1.0 - (a2 - a) * 2.5 - 0.02 * min(k, 50) + score * 0.9, a2, pl + [(b, fb, nr, nc)], seen | {(nr, nc)}, max(worst, d)))
        if not nx: break
        nx.sort(key=lambda t: t[0])
        # one candidate per end cell keeps the beam varied
        Bm, used = [], set()
        for t in nx:
            key = t[2][-1][2:]
            if key in used: continue
            used.add(key); Bm.append(t)
            if len(Bm) >= beam: break
        top = max(Bm, key=lambda t: t[1] - 0.05 * t[4])
        if best is None or top[1] > best[1]: best = top
        if top[1] >= total - 4: break
    if best is None: return [], 1e9, 0.0
    return best[2], best[4], best[1] / max(total, 1)


if __name__ == '__main__':
    strs, R = load()
    join, deg = learn(strs, R)
    table = build_table(join)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    pickle.dump(dict(strs=strs, table=dict(table)), open(OUT, 'wb'))
    print('decals', len(R), 'neighbour counts', collections.Counter(np.minimum(deg, 5).tolist()).most_common())
    print('states', len(table), 'joins', sum(len(v) for v in table.values()), 'seen once dropped', sum(1 for v in join.values() if v < MIN_SEEN))
    print('dead ends (no join out)', len({(int(a), int(b)) for a, b in zip(R['s'], R['f'])} - set(table)))
    rng = np.random.default_rng(1)
    for name, pts in (('straight SE', [(100, 100), (300, 400)]), ('straight E', [(500, 100), (500, 500)]), ('bend', [(300, 100), (380, 240), (300, 380), (420, 520)]), ('straight N', [(700, 300), (300, 320)])):
        pl, worst, frac = walk(np.array(pts), table, strs)
        print('%-12s decals %4d reached %.2f worst dist %.1f' % (name, len(pl), frac, worst))

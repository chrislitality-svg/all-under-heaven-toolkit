"""Connected road chains by port matching (11-18, user: 「这个路怎么乱七八糟的」). A road piece joins the next only where its end (port) sits
exactly on the next piece's end with opposite tangent; ports and the rotation-flag mapping as road_render.py (flags 16/32/64/128 = 0/90/180/270
degrees clockwise, fitted on vanilla: 88% of vanilla piece ends meet another end). chain(poly) walks a smoothed polyline (tile cells, (row, col))
with a beam search: each step appends one piece whose entry port is the current exit port; cost = distance of the piece's curve from the
polyline + a penalty for going backwards + a penalty for cells already drawn (no braids). Returns [(string index, flag, row, col)] like chainroute.
Piece set: vanilla's road pieces with two ends (straights; endpieces and junctions excluded), weighted by vanilla use."""
import re, json, os, collections, math
import numpy as np
from scipy.spatial import cKDTree
HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS = {16: 0, 32: 1, 64: 2, 128: 3}
def parse(name):
    m = re.match(r'(\d+)x(\d+)_(\w+)', name)
    if not m: return None
    W, H, rest = int(m.group(1)), int(m.group(2)), m.group(3).split('_')
    kind, ports = rest[0], [p for p in rest[1:] if p != 'mirror']
    if kind != 'straight' or len(ports) != 2: return None
    P = []
    for p in ports:
        s = p[0]
        if len(p) == 2 and p[1] in 'lrtb': i = (0.25 if p[1] in 'lt' else 0.75) * (W if s in 'tb' else H)
        else: i = int(p[1:]) + 0.5
        P.append({'t': (i, 0, 0, 1), 'b': (i, H, 0, -1), 'l': (0, i, 1, 0), 'r': (W, i, -1, 0)}[s])
    return W, H, P
def rot(P, W, H, k):
    out = []
    for x, y, dx, dy in P:
        w, hh = W, H
        for _ in range(k): x, y, dx, dy = hh - y, x, -dy, dx; w, hh = hh, w
        out.append((x, y, dx, dy))
    return out, ((W, H) if k % 2 == 0 else (H, W))
def bez(a, b, n=6):
    (x0, y0, dx0, dy0), (x1, y1, dx1, dy1) = a, b; L = math.hypot(x1 - x0, y1 - y0) / 3
    p0 = np.array([x0, y0]); p3 = np.array([x1, y1]); p1 = p0 + L * np.array([dx0, dy0]); p2 = p3 + L * np.array([dx1, dy1])
    t = np.linspace(0, 1, n)[:, None]; return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t ** 2 * p2 + t ** 3 * p3
class Router:
    def __init__(self, vs, usage, allow=None):
        """vs: vanilla string table; usage: Counter of vanilla string index -> uses (roads_climate pieces); allow: name prefixes"""
        self.moves = collections.defaultdict(list)      # inward tangent (dx,dy) of the entry port -> [(s, flag, entry (x,y), exit (x,y,dx,dy), size, curve, wcost)]
        tot = sum(usage.values())
        for s, n in usage.items():
            nm = vs[s].split('\\')[4]
            if allow and not nm.startswith(allow): continue
            g = parse(nm)
            if not g: continue
            W, H, P = g
            for f, k in FLAGS.items():
                Q, (w, h) = rot(P, W, H, k)
                for a, b in ((0, 1), (1, 0)):
                    ea, eb = Q[a], Q[b]
                    cur = bez(ea, eb)
                    self.moves[(ea[2], ea[3])].append((s, f, (ea[0], ea[1]), eb, max(w, h), cur, -math.log(n / tot)))
        print('road_beam: piece moves', sum(len(v) for v in self.moves.values()))
    def chain(self, poly, occ=None, beam=40, start_dirs=None):
        poly = np.asarray(poly, float)                    # (row, col)
        d = np.r_[0, np.cumsum(np.hypot(*np.diff(poly, axis=0).T))]; L = d[-1]
        n = max(2, int(L * 4)); tt = np.linspace(0, L, n); dense = np.c_[np.interp(tt, d, poly[:, 0]), np.interp(tt, d, poly[:, 1])]
        tree = cKDTree(dense[:, ::-1]); arc = tt                                        # tree on (x=col, y=row)
        # start: an exit port at the first point, facing along the line
        y0, x0 = poly[0]; y1, x1 = dense[min(8, n - 1)]
        dv = np.array([x1 - x0, y1 - y0]); dv = dv / (np.linalg.norm(dv) + 1e-9)
        starts = []
        for (tx, ty) in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if tx * dv[0] + ty * dv[1] > -0.2:
                for jx in (-1, 0, 1):
                    if tx: px, py = float(round(x0)), math.floor(y0) + 0.5 + jx       # port on a vertical edge: x integer, y half-integer
                    else: px, py = math.floor(x0) + 0.5 + jx, float(round(y0))
                    starts.append((0.3 * abs(jx), 0.0, (px, py, -tx, -ty), ()))      # exit port: position + inward tangent of the piece we came from
        B = starts; best_done = None
        for step in range(int(L * 2) + 20):
            nb = []
            for cost, prog, (px, py, ix, iy), path in B:
                for s, f, (ex, ey), (qx, qy, qdx, qdy), K, cur, wc in self.moves.get((-ix, -iy), ()):
                    ox, oy = px - ex, py - ey                    # piece origin so its entry port lands on the current port
                    if ox != int(ox) or oy != int(oy): continue
                    pts = cur + [ox, oy]; dd, ii = tree.query(pts)
                    if dd.max() > 3.0: continue
                    a_new = arc[ii[-1]]
                    if a_new < prog - 0.5: continue
                    c = cost + float(dd.mean()) * 1.0 + 0.15 * wc + 0.6 * max(0.0, prog - a_new + 0.3)
                    if occ is not None:
                        r0, c0 = int(oy), int(ox)
                        if occ[max(0, r0):r0 + K, max(0, c0):c0 + K].any(): c += 0.8
                    nb.append((c, max(prog, a_new), (qx + ox, qy + oy, qdx, qdy), path + ((s, f, int(oy), int(ox)),)))
            if not nb: break
            nb.sort(key=lambda q: q[0] - 0.9 * q[1]); seen = set(); B = []
            for q in nb:
                key = (q[2][0], q[2][1], q[2][2], q[2][3])
                if key in seen: continue
                seen.add(key); B.append(q)
                if len(B) >= beam: break
            for q in B:
                if q[1] >= L - 0.8 and (best_done is None or q[0] < best_done[0]): best_done = q
            if best_done is not None and all(q[1] >= L - 0.8 or q[0] > best_done[0] for q in B): break
        out = best_done or (max(B, key=lambda q: q[1] - 0.2 * q[0]) if B else None)
        return (list(out[3]), min(1.0, out[1] / max(L, 1e-9))) if out else ([], 0.0)

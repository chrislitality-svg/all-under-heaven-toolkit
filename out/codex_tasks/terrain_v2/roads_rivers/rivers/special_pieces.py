"""Vanilla 'join' pieces with fitted ports: river_crossing, road endpieces, road junctions.

Library (for road_art.py):
    crossing(river_in, river_out, road_in, road_out) -> (name, flag, row, col) or None
    crossing_fit(...)                                -> (name, flag, row, col, err) or None
    endpiece(port)                                   -> (name, flag)
    junction(ports3)                                 -> (name, flag, err)
Ports use road_beam's convention: (x, y, dx, dy) in tile cells, x = col, y = row (row 0 north), (dx, dy) = the
inward tangent (pointing into the piece). Endpiece/junction ports are relative to the 2x2 piece origin; crossing
ports may be absolute tile coordinates or relative to the river piece origin (the origin is inferred from them).

Model (fitted on the vanilla west, see NOTES_special.md and special_model.json):
  * flags 16/32/64/128 = 0/90/180/270 degrees clockwise (road_beam.rot), names written north-up;
  * crossing ports come from the name (riv_A_B_road_C_D or A_B_crossing_C_D; side letter then quarter), checked
    against the neighbours; 'lbl' is fitted (token_fit); junction ports are fitted (the name does not read literally);
  * low-nibble bit 4 (20/36/68/132): the transform chosen by `fit` (B4 in the model file).

CLI:
    special_pieces.py fit [TILE_LIST]    fit the model on the vanilla west, write special_model.json, print match rates
    special_pieces.py demo               a few API calls
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from river_lib import Catalogue, read_tiles, tile_family, EAST_T  # noqa: E402

MODEL = HERE / "special_model.json"
# fit on the base: every road west of tile col 1880 (hex 940) is vanilla there; road_art redraws from 1880 on
TILE_DEFAULTS = (HERE.parent / "cand_r2/work/base.tile_list", HERE.parent / "cand_r2/work/final.tile_list")
VANILLA_MAX_COL = 1880
FLAGS = {16: 0, 32: 1, 64: 2, 128: 3}
ALL_FLAGS = (16, 20, 32, 36, 64, 68, 128, 132)
B4_MODES = ("none", "mx_pre", "my_pre", "mx_post", "my_post")
RIVER_NB = ("river", "river_start", "river_mouth")
ROAD_FAMS = ("roads_climate", "roads")
CAMP = "terrain\\tiles\\campaign\\"
TOL = 0.35


# ---------------------------------------------------------------- port geometry

def tok_port(tok, W, H):
    """'lb' = left side, bottom quarter; 't3' = top side, cell 3 (+0.5). None if the token is not a port."""
    if not tok or tok[0] not in "lrtb":
        return None
    side, rest = tok[0], tok[1:]
    if len(rest) == 1 and rest in "lrtb":
        i = (0.25 if rest in "lt" else 0.75) * (W if side in "tb" else H)
    elif rest.isdigit():
        i = int(rest) + 0.5
    else:
        return None
    return {"t": (i, 0.0, 0, 1), "b": (i, float(H), 0, -1), "l": (0.0, i, 1, 0), "r": (float(W), i, -1, 0)}[side]


def rot(P, W, H, k):
    """road_beam.rot: k quarter turns clockwise (x right, y down)."""
    out = []
    for x, y, dx, dy in P:
        w, hh = W, H
        for _ in range(k):
            x, y, dx, dy = hh - y, x, -dy, dx
            w, hh = hh, w
        out.append((x, y, dx, dy))
    return out


def mirror(P, W, H, axis):
    if axis == "x":
        return [(W - x, y, -dx, dy) for x, y, dx, dy in P]
    return [(x, H - y, dx, -dy) for x, y, dx, dy in P]


def transform(P, W, H, flag, b4="none"):
    k = FLAGS[flag & 0xF0]
    if flag & 4 and b4.endswith("_pre"):
        P = mirror(P, W, H, b4[1])
    P = rot(P, W, H, k)
    if flag & 4 and b4.endswith("_post"):
        w2, h2 = (W, H) if k % 2 == 0 else (H, W)
        P = mirror(P, w2, h2, b4[1])
    return P


def piece_size(stem):
    m = re.match(r"(\d+)x(\d+)", stem)
    return (int(m.group(1)), int(m.group(2))) if m else (2, 2)


def road_ports_from_name(stem):
    """road pieces with ports in the name (straights, y pieces, junction). Endpieces: None (fitted)."""
    W, H = piece_size(stem)
    rest = stem.split("_")[1:]
    if not rest or rest[0] not in ("straight", "y", "junction"):
        return None
    P = [tok_port(t, W, H) for t in rest[1:] if t != "mirror"]
    if any(p is None for p in P) or not P:
        return None
    if "mirror" in rest:
        P = mirror(P, W, H, "x")
    return P


def crossing_river_tokens(stem):
    rest = stem.split("_")[1:]
    if "road" in rest:
        return rest[1:rest.index("road")]
    if "crossing" in rest:
        return rest[:rest.index("crossing")]
    return []


def crossing_canon(stem, token_fit=None):
    """north-up ports of a crossing from its name: (river ports, road ports). River ports read from the
    name meet the neighbouring river pieces on 336 of 336 vanilla ports (the blend image only on 274:
    the water bends near the box corners); tokens the name grammar does not cover ('lbl') use token_fit."""
    token_fit = token_fit or {}
    riv = []
    for x in crossing_river_tokens(stem):
        q = tok_port(x, 2, 2)
        if q is None and x in token_fit:
            q = tuple(token_fit[x])
        riv.append(q)
    road = [tok_port(x, 2, 2) for x in crossing_road_tokens(stem)]
    return [p for p in riv if p], [p for p in road if p]


def crossing_road_tokens(stem):
    rest = stem.split("_")[1:]
    if "road" in rest:
        return rest[rest.index("road") + 1:]
    if "crossing" in rest:
        return rest[rest.index("crossing") + 1:]
    return []


def image_ports(cat, name, f):
    """river ports of a river-family piece in world tile cells relative to its origin (river_lib transform,
    bit 4 ignored as measured for river pieces). A port is water crossing the footprint edge into the apron."""
    riv, _ = cat.river_mask(name, f)
    H = riv.shape[0] // 32 - 2
    W = riv.shape[1] // 32 - 2
    out = []
    for yy, inside, dy in ((32, 33, 1), (32 * (H + 1) - 1, 32 * (H + 1) - 2, -1)):
        xs = np.flatnonzero(riv[yy, 32:32 * (W + 1)])
        for run in np.split(xs, np.flatnonzero(np.diff(xs) > 2) + 1) if len(xs) else []:
            lo, hi = run[0] + 32, run[-1] + 33
            if riv[yy - dy * 4, lo:hi].any():
                out.append((float(run.mean() + 0.5) / 32.0, 0.0 if dy == 1 else float(H), 0, dy))
    for xx, dx in ((32, 1), (32 * (W + 1) - 1, -1)):
        ys = np.flatnonzero(riv[32:32 * (H + 1), xx])
        for run in np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1) if len(ys) else []:
            lo, hi = run[0] + 32, run[-1] + 33
            if riv[lo:hi, xx - dx * 4].any():
                out.append((0.0 if dx == 1 else float(W), float(run.mean() + 0.5) / 32.0, dx, 0))
    return out, W, H


# ---------------------------------------------------------------- vanilla data

class PortIndex:
    """world ports of one class of pieces: lookup of a facing port (same place, opposite tangent)."""

    def __init__(self):
        self.grid = defaultdict(list)

    def add(self, k, P):
        for x, y, dx, dy in P:
            self.grid[(int(round(x * 2)), int(round(y * 2)))].append((x, y, dx, dy, k))

    def find(self, p, me):
        """the facing port (x, y, dx, dy, owner) of another piece, or None."""
        x, y, dx, dy = p
        gx, gy = int(round(x * 2)), int(round(y * 2))
        best = None
        for ex in (-1, 0, 1):
            for ey in (-1, 0, 1):
                for qx, qy, qdx, qdy, k in self.grid.get((gx + ex, gy + ey), ()):
                    if k != me and qdx == -dx and qdy == -dy and abs(qx - x) <= TOL and abs(qy - y) <= TOL:
                        d = abs(qx - x) + abs(qy - y)
                        if best is None or d < best[0]:
                            best = (d, (qx, qy, qdx, qdy, k))
        return best[1] if best else None

    def meets(self, p, me):
        return self.find(p, me) is not None


def load_tiles(path=None):
    if path is None:
        path = next(p for p in TILE_DEFAULTS if p.exists())
    t = read_tiles(Path(path).read_bytes())
    return t, Path(path)


class World:
    """river and road ports of a tile list (layer 7) with the given model for the special pieces."""

    def __init__(self, t, cat, model=None):
        self.t, self.cat = t, cat
        rec = t.records
        self.names = list(t.names)
        self.stem = [n.split("\\")[4] if n.count("\\") >= 4 else n for n in self.names]
        self.fam = np.array([tile_family(n) for n in self.names])[rec["s"]]
        self.r = (rec["pos"] >> 16).astype(np.int64)
        self.c = (rec["pos"] & 65535).astype(np.int64)
        self.f = rec["f"].astype(int)
        lay7 = rec["a"] == 7
        self.rivers = PortIndex()
        self.roads = PortIndex()
        self._riv_cache = {}
        for i in np.flatnonzero(lay7 & np.isin(self.fam, RIVER_NB)):
            nm = self.names[rec["s"][i]]
            if not cat.has(nm):
                continue
            P = self.river_world(i)
            self.rivers.add(int(i), P)
        self.model = model
        for i in np.flatnonzero(lay7 & np.isin(self.fam, ROAD_FAMS)):
            P = self.road_world(int(i))
            if P:
                self.roads.add(int(i), P)
        # crossings carry road ports and river ports: they are neighbours of both networks
        if model:
            for i in np.flatnonzero(lay7 & (self.fam == "river_crossing")):
                rp, dp = self.crossing_world(int(i), model["crossing_b4"])
                self.rivers.add(int(i), rp)
                self.roads.add(int(i), dp)

    def river_world(self, i):
        key = (self.names[self.t.records["s"][i]].lower(), self.f[i])
        if key not in self._riv_cache:
            self._riv_cache[key] = image_ports(self.cat, self.names[self.t.records["s"][i]], self.f[i])[0]
        return [(x + self.c[i], y + self.r[i], dx, dy) for x, y, dx, dy in self._riv_cache[key]]

    def road_world(self, i, model=None):
        model = model or self.model
        st = self.stem[self.t.records["s"][i]]
        W, H = piece_size(st)
        if st.startswith("2x2_endpiece"):
            if not model:
                return None
            P = [tuple(model["endpiece"][st[-1]])]
        elif st.startswith("2x2_junction") and model and "junction" in model:
            P = [tuple(q) for q in model["junction"]]
        else:
            P = road_ports_from_name(st)
            if P is None:
                return None
        return [(x + self.c[i], y + self.r[i], dx, dy) for x, y, dx, dy in transform(P, W, H, self.f[i])]

    def crossing_canon(self, i):
        st = self.stem[self.t.records["s"][i]]
        return crossing_canon(st, (self.model or {}).get("token_fit", {}))

    def crossing_world(self, i, b4):
        riv, road = self.crossing_canon(i)
        off = lambda P: [(x + self.c[i], y + self.r[i], dx, dy) for x, y, dx, dy in P]  # noqa: E731
        return off(transform(riv, 2, 2, self.f[i], b4)), off(transform(road, 2, 2, self.f[i], b4))


# ---------------------------------------------------------------- fit

def candidates_2x2():
    out = []
    for u in (0.5, 1.0, 1.5):
        out += [(u, 0.0, 0, 1), (u, 2.0, 0, -1), (0.0, u, 1, 0), (2.0, u, -1, 0)]
    return out


def fit(tile_path=None, log=print):
    cat = Catalogue()
    t, path = load_tiles(tile_path)
    W0 = World(t, cat, None)
    rec = t.records
    west = W0.c < VANILLA_MAX_COL
    lay7 = rec["a"] == 7
    stem_of = lambda i: W0.stem[rec["s"][i]]  # noqa: E731
    # -- endpieces: one port per name, the candidate that meets most straight-road ports
    ends = [int(i) for i in np.flatnonzero(west & lay7 & np.isin(W0.fam, ROAD_FAMS)) if stem_of(i).startswith("2x2_endpiece")]
    endfit = {}
    for side in ("l", "r"):
        idx = [i for i in ends if stem_of(i).endswith("_" + side)]
        best = None
        for cand in candidates_2x2():
            hits = 0
            for i in idx:
                p = transform([cand], 2, 2, W0.f[i])[0]
                if W0.roads.meets((p[0] + W0.c[i], p[1] + W0.r[i], p[2], p[3]), i):
                    hits += 1
            if best is None or hits > best[0]:
                best = (hits, cand)
        endfit[side] = {"port": list(best[1]), "pieces": len(idx), "matched": best[0]}
        log("endpiece_%s" % side, endfit[side])
    model = {"endpiece": {k: v["port"] for k, v in endfit.items()}, "crossing_b4": "none", "token_fit": {}}
    # -- crossings: river tokens the name grammar does not cover, fitted on the neighbouring river ports
    W1 = World(t, cat, model)
    xs = [int(i) for i in np.flatnonzero(west & lay7 & (W1.fam == "river_crossing"))]
    unknown = sorted({x for i in xs for x in crossing_river_tokens(stem_of(i)) if tok_port(x, 2, 2) is None})
    for tok in unknown:
        idx = [i for i in xs if tok in crossing_river_tokens(stem_of(i))]
        best = None
        for cand in candidates_2x2():
            hits = 0
            for i in idx:
                q = transform([cand], 2, 2, W1.f[i])[0]
                hits += W1.rivers.meets((q[0] + W1.c[i], q[1] + W1.r[i], q[2], q[3]), i)
            if best is None or hits > best[0]:
                best = (hits, cand)
        model["token_fit"][tok] = list(best[1])
        log("river token %r fitted as %s: met on %d of %d pieces" % (tok, best[1], best[0], len(idx)))
    W1 = World(t, cat, model)
    b4fit = {}
    for mode in B4_MODES:
        rv = rd = nr = nd = 0
        for i in xs:
            rp, dp = W1.crossing_world(i, mode)
            nr += len(rp)
            nd += len(dp)
            rv += sum(W1.rivers.meets(p, i) for p in rp)
            rd += sum(W1.roads.meets(p, i) for p in dp)
        b4fit[mode] = {"river_ports": nr, "river_met": rv, "road_ports": nd, "road_met": rd}
        log("crossing bit-4 mode", mode, b4fit[mode])
    best = max(B4_MODES, key=lambda m: (b4fit[m]["river_met"] + b4fit[m]["road_met"], m == "none"))
    model["crossing_b4"] = best
    # -- the river ports of the crossing image vs its name (convention check)
    agree = 0
    names_x = sorted({stem_of(i) for i in xs})
    for i in xs:
        riv, _ = W1.crossing_canon(i)
        img = image_ports(cat, W1.names[rec["s"][i]], 16)[0]
        agree += all(any(abs(q[0] - p[0]) < 0.3 and abs(q[1] - p[1]) < 0.3 for p in img) for q in riv)
    log("crossing river ports: blend image agrees with the name ports on", agree, "of", len(xs))
    # -- junction: the name 'br_tl_tr' does not read as side+quarter here, so fit the three ports freely
    juncs = [int(i) for i in np.flatnonzero(west & lay7 & np.isin(W1.fam, ROAD_FAMS)) if stem_of(i).startswith("2x2_junction")]
    from itertools import combinations
    alt = []
    for tri in combinations(candidates_2x2(), 3):
        m = 0
        for i in juncs:
            for q in transform(list(tri), 2, 2, W1.f[i]):
                m += W1.roads.meets((q[0] + W1.c[i], q[1] + W1.r[i], q[2], q[3]), i)
        alt.append((m, tri))
    alt.sort(key=lambda x: (-x[0], x[1]))
    name_p = road_ports_from_name("2x2_junction_br_tl_tr")
    name_m = sum(W1.roads.meets((q[0] + W1.c[i], q[1] + W1.r[i], q[2], q[3]), i)
                 for i in juncs for q in transform(name_p, 2, 2, W1.f[i]))
    log("junction: name-read ports met %d of %d; best free triple %s met %d" % (name_m, 3 * len(juncs), alt[0][1], alt[0][0]))
    model["junction"] = [list(q) for q in (alt[0][1] if alt[0][0] > name_m else name_p)]
    model["junction_name_read_met"] = [name_m, 3 * len(juncs)]
    # -- per kind, per flag match rates with the final model
    W2 = World(t, cat, model)
    rates = {}
    per = defaultdict(lambda: [0, 0])
    for i in xs:
        rp, dp = W2.crossing_world(i, best)
        for p in rp:
            per[("crossing_river", W2.f[i])][0] += 1
            per[("crossing_river", W2.f[i])][1] += W2.rivers.meets(p, i)
        for p in dp:
            per[("crossing_road", W2.f[i])][0] += 1
            per[("crossing_road", W2.f[i])][1] += W2.roads.meets(p, i)
    for kind, idx in (("endpiece", ends), ("junction", juncs)):
        for i in idx:
            for p in W2.road_world(i):
                per[(kind, W2.f[i])][0] += 1
                per[(kind, W2.f[i])][1] += W2.roads.meets(p, i)
    # straights as the reference: how often an ordinary vanilla road port meets another
    st = [int(i) for i in np.flatnonzero(west & lay7 & np.isin(W2.fam, ROAD_FAMS)) if "_straight_" in stem_of(i)]
    for i in st:
        for p in W2.road_world(i) or []:
            per[("road_straight", 0)][0] += 1
            per[("road_straight", 0)][1] += W2.roads.meets(p, i)
    tot = defaultdict(lambda: [0, 0])
    for (k, f), (n, m) in per.items():
        tot[k][0] += n
        tot[k][1] += m
        rates.setdefault(k, {})[str(f)] = [m, n]
    for k, (n, m) in sorted(tot.items()):
        rates[k]["all"] = [m, n, round(m / max(n, 1), 3)]
        log("match", k, "%d/%d = %.3f" % (m, n, m / max(n, 1)), {f: v for f, v in rates[k].items() if f != "all"})
    # vanilla usage of crossing states and variants (what crossing() may pick)
    model["crossing_states"] = sorted({(W2.names[rec["s"][i]], int(W2.f[i])) for i in xs})
    model["crossing_names"] = names_x
    model["road_states"] = sorted({(W1.names[rec["s"][i]], int(W1.f[i])) for i in ends + juncs})
    var = Counter(W2.names[rec["s"][i]] for i in ends + juncs)
    model["variants"] = {k: v for k, v in var.most_common()}
    model["fit_tile_list"] = str(path)
    model["fit_vanilla_cols"] = "< %d" % VANILLA_MAX_COL
    model["fit"] = {"endpiece": endfit, "crossing_b4": b4fit, "crossing_image_name_agree": [agree, len(xs)],
                    "rates": rates}
    MODEL.write_text(json.dumps(model, ensure_ascii=False, indent=1, default=float) + "\n")
    log("wrote", MODEL)
    return model


# ---------------------------------------------------------------- API

_M = None
_CAT = None
_XSTATES = None
_SEEN = set()


def _model():
    global _M, _CAT, _XSTATES
    if _M is None:
        _M = json.loads(MODEL.read_text()) if MODEL.exists() else fit(log=lambda *a: None)
        _SEEN.update((n, int(f)) for n, f in _M["crossing_states"])
        _SEEN.update((n.split("\\")[4], int(f)) for n, f in _M.get("road_states", []))
        _CAT = Catalogue()
        _XSTATES = []
        names = sorted({n for n, _ in _M["crossing_states"]})
        for nm in names:
            st = nm.split("\\")[4]
            riv, road = crossing_canon(st, _M.get("token_fit"))
            for f in ALL_FLAGS:
                _XSTATES.append((nm, f, transform(riv, 2, 2, f, _M["crossing_b4"]), transform(road, 2, 2, f, _M["crossing_b4"])))
    return _M


def _pcost(p, q):
    """distance between two ports (same box): position + tangent mismatch."""
    return math.hypot(p[0] - q[0], p[1] - q[1]) + 1.0 * (1 - (p[2] * q[2] + p[3] * q[3]))


def _assign(want, have):
    """best matching of the wanted ports to the piece's ports (sizes equal or have larger): total cost."""
    from itertools import permutations
    if len(have) < len(want):
        return float("inf")
    return min(sum(_pcost(w, h) for w, h in zip(want, perm)) for perm in permutations(have, len(want)))


def _origins(ports):
    """candidate (row, col) origins of the 2x2 box the ports sit on. A port on a vertical edge fixes the
    col (x = col or col + 2) and only bounds the row; with no port on a given axis both rows are tried."""
    def axis(fixed_vals, along_vals):
        if fixed_vals:
            return {Counter(fixed_vals).most_common(1)[0][0]}
        cand = None
        for v in along_vals:
            s = {math.floor(v) - 1, math.floor(v)} if abs(v - round(v)) > 1e-6 else {int(round(v)) - 1}
            cand = s if cand is None else (cand & s or cand | s)
        return cand or {0}
    cols = [round(x) if dx == 1 else round(x) - 2 for x, y, dx, dy in ports if dx]
    rows = [round(y) if dy == 1 else round(y) - 2 for x, y, dx, dy in ports if dy]
    rr = axis(rows, [y for x, y, dx, dy in ports if dx])
    cc = axis(cols, [x for x, y, dx, dy in ports if dy])
    return sorted((int(r), int(c)) for r in rr for c in cc)


def crossing_fit(river_in, river_out, road_in, road_out, river_tol=0.35):
    """(name, flag, row, col, err): the vanilla crossing whose river ports equal the given ones (each within
    river_tol, same tangent) and whose road ports are nearest the given road ports. err = summed distance +
    tangent mismatch over all four ports (+0.5 if vanilla never used that name with that flag)."""
    _model()
    best = None
    for row, col in _origins([river_in, river_out, road_in, road_out]):
        rel = lambda p: (p[0] - col, p[1] - row, p[2], p[3])  # noqa: E731
        rv, rd = [rel(river_in), rel(river_out)], [rel(road_in), rel(road_out)]
        for nm, f, riv, road in _XSTATES:
            if len(riv) != 2:
                continue
            rc = _assign(rv, riv)
            if rc > 2 * river_tol:
                continue
            c = rc + _assign(rd, road)
            if (nm, f) not in _SEEN:
                c += 0.5
            if best is None or c < best[-1]:
                best = (nm, f, row, col, round(float(c), 3))
    return best


def crossing(river_in, river_out, road_in, road_out):
    b = crossing_fit(river_in, river_out, road_in, road_out)
    return b[:4] if b else None


def _road_name(stem, variant="aa"):
    return CAMP + "roads\\" + stem + "\\" + variant


def endpiece(port, variant="aa"):
    m = _model()
    best = None
    for side, cp in m["endpiece"].items():
        for f in (16, 32, 64, 128):
            q = transform([tuple(cp)], 2, 2, f)[0]
            c = _pcost(port, q) + (0.0 if ("2x2_endpiece_" + side, f) in _SEEN else 0.5)
            if best is None or c < best[0]:
                best = (c, "2x2_endpiece_" + side, f)
    return _road_name(best[1], variant), best[2]


def junction(ports3, variant="aa"):
    """three road ports (relative to the 2x2 origin, inward) -> (name, flag, err); err = summed port distance
    (cells) + tangent mismatch of the best assignment. Vanilla uses flags 16 and 64 only: others cost +0.5 in
    the ranking (not in err)."""
    m = _model()
    P = [tuple(p) for p in m["junction"]]
    best = None
    for f in (16, 32, 64, 128):
        c = _assign(list(ports3), transform(P, 2, 2, f))
        rank = c + (0.0 if ("2x2_junction_br_tl_tr", f) in _SEEN else 0.5)
        if best is None or rank < best[0]:
            best = (rank, c, f)
    return _road_name("2x2_junction_br_tl_tr", variant), best[2], round(float(best[1]), 3)


def validate(tile_path=None, log=print, east=False):
    """End to end on vanilla (or the east): feed each special piece's neighbour ports to the API and check that
    the piece it returns meets them all. Also counts exact (name, flag) agreement with what is laid there."""
    m = _model()
    cat = _CAT
    t, _ = load_tiles(tile_path)
    W = World(t, cat, m)
    rec = t.records
    side = (W.c >= VANILLA_MAX_COL) if east else (W.c < VANILLA_MAX_COL)
    lay7 = rec["a"] == 7
    out = {}
    stem_of = lambda i: W.stem[rec["s"][i]]  # noqa: E731
    flip = lambda q, c, r: (q[0] - c, q[1] - r, -q[2], -q[3])  # noqa: E731
    # crossings
    n = ok = same = skip = 0
    for i in np.flatnonzero(side & lay7 & (W.fam == "river_crossing")):
        i = int(i)
        rp, dp = W.crossing_world(i, m["crossing_b4"])
        rq = [W.rivers.find(p, i) for p in rp]
        dq = [W.roads.find(p, i) for p in dp]
        if len(rp) != 2 or len(dp) != 2 or None in rq or None in dq:
            skip += 1
            continue
        args = [(q[0], q[1], -q[2], -q[3]) for q in rq + dq]
        res = crossing(*args)
        n += 1
        if res is None:
            continue
        nm, f, row, col = res
        riv, road = crossing_canon(nm.split("\\")[4], m.get("token_fit"))
        P = [(x + col, y + row, dx, dy) for x, y, dx, dy in transform(riv, 2, 2, f, m["crossing_b4"]) + transform(road, 2, 2, f, m["crossing_b4"])]
        good = all(any(abs(a[0] - b[0]) <= TOL and abs(a[1] - b[1]) <= TOL and (a[2], a[3]) == (b[2], b[3]) for b in P) for a in args)
        ok += good
        same += (nm.split("\\")[4], f & 0xF0, row, col) == (stem_of(i), W.f[i] & 0xF0, W.r[i], W.c[i])
    out["crossing"] = {"pieces_with_all_neighbours": n, "skipped_open_ports": skip, "api_meets_all": ok, "same_name_and_rotation": same}
    # endpieces and junctions
    for kind in ("endpiece", "junction"):
        n = ok = same = skip = 0
        errs = []
        for i in np.flatnonzero(side & lay7 & np.isin(W.fam, ROAD_FAMS)):
            i = int(i)
            if not stem_of(i).startswith("2x2_" + kind):
                continue
            ps = W.road_world(i)
            qs = [W.roads.find(p, i) for p in ps]
            if None in qs:
                skip += 1
                continue
            args = [flip(q, W.c[i], W.r[i]) for q in qs]
            if kind == "endpiece":
                nm, f = endpiece(args[0])
                err = 0.0
            else:
                nm, f, err = junction(args)
                errs.append(err)
            P = [tuple(m["endpiece"][nm.split("\\")[4][-1]])] if kind == "endpiece" else [tuple(q) for q in m["junction"]]
            P = transform(P, 2, 2, f)
            good = all(any(abs(a[0] - b[0]) <= TOL and abs(a[1] - b[1]) <= TOL and (a[2], a[3]) == (b[2], b[3]) for b in P) for a in args)
            n += 1
            ok += good
            same += (nm.split("\\")[4], f) == (stem_of(i), W.f[i])
        out[kind] = {"pieces_with_all_neighbours": n, "skipped_open_ports": skip, "api_meets_all": ok, "same_name_and_flag": same}
        if errs:
            out[kind]["fit_error_p50_p95_max"] = [float(np.percentile(errs, 50)), float(np.percentile(errs, 95)), float(max(errs))]
    for k, v in out.items():
        log("validate", k, v)
    return out


def main():
    a = sys.argv[1:]
    if a and a[0] == "fit":
        fit(a[1] if len(a) > 1 else None)
    elif a and a[0] == "validate":
        r = validate(a[1] if len(a) > 1 else None)
        (HERE / "work").mkdir(exist_ok=True)
        (HERE / "work/special_validate.json").write_text(json.dumps(r, indent=1) + "\n")
    elif a and a[0] == "demo":
        print(endpiece((1.0, 0.0, 0, 1)))
        print(junction([(1.5, 2.0, 0, -1), (0.5, 0.0, 0, 1), (1.5, 0.0, 0, 1)]))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""plan_rivers.py BASE_PACK OUT_JSON [--hex HEX] [--csv rivers.csv] [--only id,id]

Plans the east small rivers as a downhill tree of vanilla 2x2 river pieces, from the BASE's own
heights, water and logic at run time (nothing frozen from one base), and writes river_edits.json:
  delete     every east river-family record (tile col >= 2032): pos, string, a, f, b, n (occurrence)
  add        the new records: river, string, f, a, b, pos, row, col, hmin, hmax
  polylines  per river, its tile-cell centre line (row, col) and hex list, source to mouth
  rivers     per river: status (drawn / skipped / dropped) and why, lengths, junctions, checks

Method (REPORT.md has the measured reasons):
  * one 2x2 piece per logic hex: rivers are hex paths; a piece's ports are hex directions;
  * route each named river with Dijkstra over (hex, last move, move before), on the base heights
    smoothed by 1 hex: uphill steps cost, valleys are cheap, a corridor round the real course keeps
    the geography, turns over 60 deg are impossible (no vanilla piece draws them), three N/S steps
    in a row and three alternating E-W diagonals (straight runs over 6 cells) are forbidden;
  * goals: a land hex touching water near the named mouth, or a bend of the parent where the
    2x2_junction fits (tree joins only);
  * other rivers and their 1-hex ring, town footprints and their ring, water and the west are
    blocked; repairs re-route a river when a check fails, else the river is dropped and reported;
  * pieces by Viterbi over vanilla-observed (string, flag) states: every seam port-matched, vanilla
    seams preferred; river_start at sources, river_mouth at water, 2x2_junction at joins;
  * climate byte b from the local layer-1 ground b with the mapping measured on the vanilla west.
"""
from __future__ import annotations

import argparse
import csv
import heapq
import json
import math
import sys
import zlib
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from river_lib import (Base, Logic, Catalogue, parts, file_sha, nb, hex_dist, hex_to_tile, tile_to_hex, lonlat_to_hex,
                       DEFAULT_HEX, EAST_T, EAST_Q, HR, HC, NR, NC, DN, TOFF, OPP, RIVER_FAMS, seam_gap,
                       tile_shape, tile_family)

PARAMS = dict(
    sigma=2.0,          # height smoothing, hexes (routing and the uphill check)
    k_up=2.0,           # cost per 100 height units climbed in one step
    k_fill=25.0,        # cost per 100 units the spill height (priority-flood fill) rises: never flow up it
    k_dep=1.0,          # cost per 100 units of depression depth (fill minus height)
    up_free=40.0,       # free rise per step (noise on flat ground)
    k_imp=6.0,          # impassable / cliff hex
    k_val=1.0,          # cost per 1000 units above the local (sigma 4) mean: stay in valleys
    corr_w=5.0,         # free corridor half width round the real course, hexes
    k_cor=1.2,          # cost per corridor width outside it
    k_cor_strict=25.0,  # rows with a 'corridor' value (hexes): the course must keep to the named waypoints
    k_near=2.5,         # within 3 hexes of another river
    k_shore=3.0,        # touching water before the goal
    k_ns=1.0,           # repeated N or S step
    noise=0.9,          # multiplicative meander noise (0.45 drew ruler-straight diagonals on flat plains)
    k_straight=0.6,     # third step in the same direction: rivers meander like vanilla
    mouth_r=9,          # goal radius round the named mouth, hexes
    trib_r=14,          # junction search radius round the named mouth, hexes
    box_margin=28,
    uphill_tol=1000.0,  # gate tolerance (rise over the running minimum, sigma-2 heights); vanilla median 1072
    seam_tol=0.2,       # port gap allowed between two pieces, cells
    min_len=6,
    par_cos=0.866,      # parallel = within 3 hexes and |cos| >= this (same test as the gate)
    trim_after=3,       # from this attempt on, an uphill head may be trimmed at the sill
    trim_keep=12,       # trimmed river must keep this many hexes
    trim_drop=1500.0,   # and its new source must stand this far above its end (vanilla p10 relief 1509)
    trib_r_wide=30,     # second junction search radius when nothing lies within trib_r
    k_road_bad=120.0,   # (--road-mask) river bend at a plain road hex that no vanilla river_crossing can take
    k_road_hard=60.0,   # (--road-mask) road hex that can never hold a crossing (road junction or end, town)
    cross_err=2.0,      # crossing_fit error accepted (road_art drops crossings above 2.0)
)


# ---------------------------------------------------------------- roads (--road-mask)

def road_hex_tile(q, r):
    """road_art.hex_tile: hex centre in tile cells (row, col)."""
    return 1760 - 2 * r - (q & 1), 2 * q + 1


def road_exit_port(cell, nbr):
    """road_art.exit_port (copied, read only there): where the line to the neighbour leaves cell's 2x2 box,
    relative to the box origin, inward tangent."""
    cy, cx = road_hex_tile(*cell)
    ny, nx = road_hex_tile(*nbr)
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


class Roads:
    """road hexes from a map_data byte-5 style mask (paired direction bits, DIRS order). A river may only meet a
    road at a 'plain' road hex (degree 2, not a town footprint) with a piece a vanilla river_crossing can replace
    (special_pieces.crossing_fit error <= cross_err for this road's exit ports): the rule road_art applies."""

    def __init__(self, mask, L, pcs):
        import special_pieces as SP
        SP._model()
        self.SP = SP
        self.pcs = pcs
        m = np.asarray(mask).astype(np.uint8)
        assert m.shape == (HR, HC), m.shape
        self.any = m > 0
        self.adj = {}
        rr, qq = np.nonzero(m)
        for r, q in zip(rr.tolist(), qq.tolist()):
            v = int(m[r, q])
            ns = []
            for d in range(6):
                if v >> d & 1:
                    n2 = nb(q, r, d)
                    if n2 and (int(m[n2[1], n2[0]]) >> OPP(d)) & 1:
                        ns.append(n2)
            self.adj[(q, r)] = ns
        town = L.slot == 0
        self.plain = np.zeros((HR, HC), bool)
        for (q, r), ns in self.adj.items():
            if len(ns) == 2 and not town[r, q] and L.kind[r, q] != 1:
                self.plain[r, q] = True
        self.hard = self.any & ~self.plain
        self._pairs = {}
        self._states = {}

    def states(self, q, r, ds):
        """river states for dir pair ds at road hex (q, r) that a vanilla crossing can replace."""
        key = (q, r, ds)
        if key not in self._states:
            n1, n2 = sorted(self.adj[(q, r)])
            rd = [road_exit_port((q, r), n1), road_exit_port((q, r), n2)]
            ok = []
            for st in self.pcs.by_dirs.get(ds, []):
                P, w, h = self.SP.image_ports(self.SP._CAT, st[0], st[1])
                if len(P) != 2 or (w, h) != (2, 2):
                    continue
                fit = self.SP.crossing_fit(P[0], P[1], rd[0], rd[1])
                if fit is not None and fit[2:4] == (0, 0) and fit[4] <= PARAMS["cross_err"]:
                    ok.append(st)
            self._states[key] = ok
        return self._states[key]

    def pair_ok(self, q, r, ds):
        return bool(self.states(q, r, ds))



def hxy(q, r):
    """planar coordinates in hex spacing units (x east, y north)."""
    return q * 0.8660254, r + 0.5 * (q & 1)


# ---------------------------------------------------------------- vanilla tables

class Vanilla:
    """Everything learned from the vanilla west half of the base tile list."""

    def __init__(self, base: Base, cat: Catalogue):
        rec, names = base.rec, base.names
        idx = base.river_idx(east=False)
        self.state_count = Counter()
        at = {}
        for i in idx:
            nm = names[rec["s"][i]]
            if tile_shape(nm) != (2, 2) or "nile" in nm.lower():
                continue
            fam = tile_family(nm)
            if fam == "river_crossing":
                continue
            key = (nm.lower(), int(rec["f"][i]))
            self.state_count[key] += 1
            at[(int(base.r[i]), int(base.c[i]))] = key
        self.seams = Counter()
        gaps = []
        for (y, c), ka in at.items():
            pa = cat.ports(*ka)
            for d in range(6):
                dy, dc = TOFF[d]
                kb = at.get((y + dy, c + dc))
                if kb is None:
                    continue
                pb = cat.ports(*kb)
                g = seam_gap(pa, d, pb)
                if g is None:
                    continue
                gaps.append(g)
                self.seams[(ka, kb, d)] += 1
        self.seam_gap_p90 = float(np.percentile(gaps, 90)) if gaps else 0.0
        self.names_lower = {n.lower(): n for n in names}
        # climate: local layer-1 ground b (radius 6 cells) -> river b
        b1 = np.full((NR, NC), 255, np.uint8)
        K = np.array([max(s) for s in base.shape_n])[rec["s"]]
        l1 = np.flatnonzero(rec["a"] == 1)
        for k in sorted(set(K[l1].tolist()), reverse=True):
            for i in l1[K[l1] == k]:
                b1[base.r[i]:base.r[i] + k, base.c[i]:base.c[i] + k] = rec["b"][i]
        self.b1 = b1
        tab = defaultdict(Counter)
        for i in idx:
            if tile_family(names[rec["s"][i]]) == "river_crossing":
                continue
            g = self.ground_b(int(base.r[i]), int(base.c[i]))
            tab[g][int(rec["b"][i])] += 1
        self.climate = {g: c.most_common(1)[0][0] for g, c in tab.items()}
        self.climate_table = {str(g): dict(c) for g, c in sorted(tab.items())}
        self.river_b_values = sorted({int(rec["b"][i]) for i in idx if tile_family(names[rec["s"][i]]) == "river"})

    def ground_b(self, y, c, rad=6):
        w = self.b1[max(0, y - rad):y + rad + 2, max(0, c - rad):c + rad + 2].ravel()
        w = w[w != 255]
        return int(Counter(w.tolist()).most_common(1)[0][0]) if len(w) else -1

    def river_b(self, y, c):
        g = self.ground_b(y, c)
        b = self.climate.get(g)
        if b is None:
            b = {4: 3, 7: 5, 0: 5}.get(g, 5)
        if b not in (1, 3, 5, 6):
            b = 5
        return b


# ---------------------------------------------------------------- world grids

class World:
    def __init__(self, base: Base, L: Logic):
        self.base, self.L = base, L
        self.H = base.hex_heights()
        self.Hs = ndi.gaussian_filter(self.H, PARAMS["sigma"])
        self.valley = np.clip(self.Hs - ndi.gaussian_filter(self.H, 4.0), 0, None) / 1000.0
        self.wet = base.hex_wet() >= 0.5
        self.sea = L.kind == 1
        self.water = self.wet | self.sea
        self.impass = L.impass | (L.kind == 3)
        town = L.slot == 0
        ring = town.copy()
        rr, qq = np.nonzero(town)
        for r, q in zip(rr.tolist(), qq.tolist()):
            for d in range(6):
                n2 = nb(q, r, d)
                if n2:
                    ring[n2[1], n2[0]] = True
        self.town_ring = ring
        self.blocked = self.water | ring
        self.blocked[:, :EAST_Q] = True
        # a 2x2 piece must lie inside the tile grid
        for q in range(HC):
            for r in (0, HR - 1):
                self.blocked[r, q] = True
        self.river_id = np.full((HR, HC), -1, np.int32)
        self.river_pos = {}
        self.river_ring = np.zeros((HR, HC), bool)
        self.near3 = np.zeros((HR, HC), np.uint8)

    def mark_river(self, rid, hexes):
        for i, (q, r) in enumerate(hexes):
            self.river_pos[(q, r)] = i
        for q, r in hexes:
            self.river_id[r, q] = rid
            self.river_ring[r, q] = True
            for d in range(6):
                n2 = nb(q, r, d)
                if n2:
                    self.river_ring[n2[1], n2[0]] = True
        m = np.zeros((HR, HC), bool)
        for q, r in hexes:
            m[r, q] = True
        self.near3 |= ndi.binary_dilation(m, iterations=3).astype(np.uint8)


# ---------------------------------------------------------------- routing

def smooth_noise(shape, seed, sigma=3.0):
    rng = np.random.default_rng(seed)
    n = ndi.gaussian_filter(rng.standard_normal(shape).astype("f4"), sigma)
    n /= max(float(np.abs(n).max()), 1e-6)
    return n


def guide_points(row):
    """source, via points, mouth as hexes. A via point is 'lon lat' (geo_v6) or 'h:col/row' (a hex taken from a
    name table, e.g. the coast session's named fords)."""
    out = [lonlat_to_hex(float(row["src_lon"]), float(row["src_lat"]))]
    for p in (row.get("via") or "").split(";"):
        p = p.strip()
        if not p:
            continue
        if p.startswith("h:"):
            a, b = p[2:].split("/")
            out.append((int(a), int(b)))
        else:
            a, b = p.split()
            out.append(lonlat_to_hex(float(a), float(b)))
    out.append(lonlat_to_hex(float(row["mouth_lon"]), float(row["mouth_lat"])))
    return out


def densify(hexpts, step=0.5):
    xy = np.array([hxy(q, r) for q, r in hexpts], float)
    out = [xy[0]]
    for a, b in zip(xy[:-1], xy[1:]):
        n = max(1, int(np.hypot(*(b - a)) / step))
        for t in np.linspace(0, 1, n + 1)[1:]:
            out.append(a + (b - a) * t)
    return np.array(out)


def turn_ok(prev, last, d):
    if last is None:
        return True
    if d not in (last, (last + 1) % 6, (last + 5) % 6):
        return False
    if prev is not None:
        if d == last == prev and d in (0, 3):
            return False
        east, west = (1, 2), (4, 5)
        for grp in (east, west):
            if prev in grp and last in grp and d in grp and prev != last and d == prev:
                return False
    return True


def route(W: World, rid, row, guide, goals, src, extra_pen=None, k_up=None, k_dep=None, k_fill=None):
    """Dijkstra over (hex, last, prev). goals: dict hex -> info. Returns list of hexes or None."""
    P = PARAMS
    k_up = P["k_up"] if k_up is None else k_up
    k_dep = P["k_dep"] if k_dep is None else k_dep
    qs = [q for q, _ in guide] + [src[0]] + [g[0] for g in goals]
    rs = [r for _, r in guide] + [src[1]] + [g[1] for g in goals]
    m = P["box_margin"]
    q0, q1 = max(EAST_Q, min(qs) - m), min(HC - 1, max(qs) + m)
    r0, r1 = max(1, min(rs) - m), min(HR - 2, max(rs) + m)
    bq, br = q1 - q0 + 1, r1 - r0 + 1
    # corridor distance
    gpts = densify(guide)
    strict = (row.get("corridor") or "").strip()
    corr_w = float(strict) if strict else P["corr_w"]
    k_cor = P["k_cor_strict"] if strict else P["k_cor"]
    QQ, RR = np.meshgrid(np.arange(q0, q1 + 1), np.arange(r0, r1 + 1))
    X = QQ * 0.8660254
    Y = RR + 0.5 * (QQ & 1)
    dist, _ = cKDTree(gpts).query(np.c_[X.ravel(), Y.ravel()])
    corr = dist.reshape(br, bq)
    seed = zlib.crc32(rid.encode())
    noise = smooth_noise((br, bq), seed)
    Hs = W.Hs[r0:r1 + 1, q0:q1 + 1]
    stepc = (1.0 + P["noise"] * noise) \
        + P["k_imp"] * W.impass[r0:r1 + 1, q0:q1 + 1] \
        + P["k_val"] * W.valley[r0:r1 + 1, q0:q1 + 1] \
        + k_cor * np.clip(corr - corr_w, 0, None) / corr_w \
        + P["k_near"] * (W.near3[r0:r1 + 1, q0:q1 + 1] > 0)
    shore = ndi.binary_dilation(W.water[r0:r1 + 1, q0:q1 + 1], iterations=1) & ~W.water[r0:r1 + 1, q0:q1 + 1]
    stepc = stepc + P["k_shore"] * shore
    if extra_pen:
        for (q, r), v in extra_pen.items():
            if q0 <= q <= q1 and r0 <= r <= r1:
                stepc[r - r0, q - q0] += v
    RD = getattr(W, "roads", None)
    if RD is not None:
        stepc = stepc + P["k_road_hard"] * RD.hard[r0:r1 + 1, q0:q1 + 1]
        for (gq, gr) in goals:
            if q0 <= gq <= q1 and r0 <= gr <= r1 and RD.any[gr, gq]:
                stepc[gr - r0, gq - q0] += P["k_road_bad"]
    blocked = W.blocked[r0:r1 + 1, q0:q1 + 1] | W.river_ring[r0:r1 + 1, q0:q1 + 1]
    goalset = set(goals)
    # priority-flood from the goals: F = lowest possible spill height on the way to the outlet
    F = np.full((br, bq), np.inf)
    fh = []
    for q, r in goalset:
        if q0 <= q <= q1 and r0 <= r <= r1:
            F[r - r0, q - q0] = Hs[r - r0, q - q0]
            heapq.heappush(fh, (F[r - r0, q - q0], q, r))
    while fh:
        f, q, r = heapq.heappop(fh)
        if f > F[r - r0, q - q0]:
            continue
        for d in range(6):
            n2 = nb(q, r, d)
            if n2 is None:
                continue
            nq, nr = n2
            if not (q0 <= nq <= q1 and r0 <= nr <= r1):
                continue
            li, lj = nr - r0, nq - q0
            if blocked[li, lj] and (nq, nr) != src:
                continue
            v = max(Hs[li, lj], f)
            if v < F[li, lj]:
                F[li, lj] = v
                heapq.heappush(fh, (v, nq, nr))
    if not np.isfinite(F[src[1] - r0, src[0] - q0]):
        return None
    stepc = stepc + k_dep * np.clip(np.where(np.isfinite(F), F, 0) - Hs, 0, None) / 100.0
    INF = float("inf")
    best = {}
    start = (src[0], src[1], -1, -1)
    best[start] = 0.0
    heap = [(0.0, src[0], src[1], -1, -1)]
    parent = {}
    found = None
    while heap:
        cst, q, r, last, prev = heapq.heappop(heap)
        key = (q, r, last, prev)
        if best.get(key, INF) < cst:
            continue
        if (q, r) in goalset and (q, r) != src:
            found = key
            break
        lq, lr = q - q0, r - r0
        lq_r = lr
        hcur = Hs[lr, lq]
        for d in range(6):
            if not turn_ok(None if prev < 0 else prev, None if last < 0 else last, d):
                continue
            n2 = nb(q, r, d)
            if n2 is None:
                continue
            nq, nr = n2
            if not (q0 <= nq <= q1 and r0 <= nr <= r1):
                continue
            li, lj = nr - r0, nq - q0
            if blocked[li, lj] and (nq, nr) not in goalset:
                continue
            if (nq, nr) in goalset and blocked[li, lj] and W.blocked[nr, nq]:
                continue
            if not np.isfinite(F[li, lj]):
                continue
            rise = Hs[li, lj] - hcur
            c = stepc[li, lj] + (k_up * max(0.0, rise - P["up_free"]) / 100.0) \
                + (P["k_fill"] if k_fill is None else k_fill) * max(0.0, F[li, lj] - F[lq_r, lq]) / 100.0
            if d == last and d in (0, 3):
                c += P["k_ns"]
            if d == last == prev:
                c += P["k_straight"]
            if RD is not None and last >= 0 and RD.plain[r, q] and not RD.pair_ok(q, r, tuple(sorted((OPP(last), d)))):
                c += P["k_road_bad"]
            nk = (nq, nr, d, last)
            nc = cst + c
            if nc < best.get(nk, INF):
                best[nk] = nc
                parent[nk] = key
                heapq.heappush(heap, (nc, nq, nr, d, last))
    if found is None:
        return None
    path = []
    k = found
    while k is not None:
        path.append((k[0], k[1]))
        k = parent.get(k)
    return path[::-1]


def dir_between(a, b):
    for d in range(6):
        if nb(a[0], a[1], d) == tuple(b):
            return d
    raise ValueError((a, b))


# ---------------------------------------------------------------- checks per river

def rise_check(W, path, where=False):
    runmin = np.inf
    worst = 0.0
    at = None
    for i, (q, r) in enumerate(path):
        h = float(W.Hs[r, q])
        if np.isfinite(runmin) and h - runmin > worst:
            worst, at = h - runmin, i
        runmin = min(runmin, h)
    return (worst, at) if where else worst


def trim_head(W, path, tol, min_keep, min_drop, ok_start=None, lift=None):
    """Drop the head of a path that has to climb over a sill of the base heights: keep the longest
    suffix whose climb stays within tol, if it is still a real river (long enough, rises in hills).
    A suffix whose start fails ok_start (a road hex) is kept when lift(sub) walks its source 1-3 hexes off
    the road. Returns (i, prefix): the new path is prefix + path[i:]; None when nothing is kept."""
    n = len(path)
    for i in range(1, n - min_keep + 1):
        sub = path[i:]
        if rise_check(W, sub) > tol:
            continue
        pre = []
        if ok_start is not None and not ok_start(sub[0]):
            pre = lift(sub) if lift is not None else None
            if pre is None:
                continue
        sub = pre + sub
        hs = float(W.Hs[sub[0][1], sub[0][0]]) - float(W.Hs[sub[-1][1], sub[-1][0]])
        if hs < min_drop:
            return None
        return i, pre
    return None


def lift_start(W, path, valid, max_k=3):
    """A source on a road hex: walk the source 1..max_k hexes upstream off the road, so the road meets the river on
    a bend a vanilla crossing can take instead of on the source piece. Every road hex of the new head must be a
    plain road hex with a crossable bend. valid(full) checks the whole new path (climb, self touch, parallels).
    Returns the hexes to put before path ([] when path[0] is off the road), or None."""
    RD = W.roads
    s = path[0]
    if RD is None or not RD.any[s[1], s[0]]:
        return []
    onpath = set(path)
    frontier = [[s]]
    for k in range(1, max_k + 1):
        nxt, found = [], []
        for chain in frontier:
            head = chain[0]
            for d in range(6):
                h = nb(head[0], head[1], d)
                if h is None or h in onpath or h in chain:
                    continue
                q, r = h
                if W.blocked[r, q] or W.river_ring[r, q] or W.impass[r, q]:
                    continue
                new = [h] + chain
                full = new[:-1] + path
                ok = True
                for j in range(1, min(len(full) - 1, k + 2)):
                    last = dir_between(full[j - 1], full[j])
                    prev = dir_between(full[j - 2], full[j - 1]) if j >= 2 else None
                    if not turn_ok(prev, last, dir_between(full[j], full[j + 1])):
                        ok = False
                        break
                    hq, hr = full[j]
                    if RD.any[hr, hq] and not (RD.plain[hr, hq] and
                                               RD.pair_ok(hq, hr, tuple(sorted((OPP(last), dir_between(full[j], full[j + 1])))))):
                        ok = False
                        break
                if not ok:
                    continue
                nxt.append(new)
                if not RD.any[r, q] and valid(full):
                    found.append((-float(W.Hs[r, q]), new[:-1]))
        if found:
            found.sort(key=lambda x: (x[0], x[1]))
            return found[0][1]
        frontier = nxt
    return None


def footprint_runs(cells):
    occ = cells
    bad = []
    for (y, x) in occ:
        if (y, x - 1) not in occ:
            n = 1
            while (y, x + n) in occ:
                n += 1
            if n > 6:
                bad.append([(y, x + k) for k in range(n)])
        if (y - 1, x) not in occ:
            n = 1
            while (y + n, x) in occ:
                n += 1
            if n > 6:
                bad.append([(y + k, x) for k in range(n)])
    return bad


def piece_cells(q, r):
    y, x = hex_to_tile(q, r)
    return [(y, x), (y, x + 1), (y + 1, x), (y + 1, x + 1)]


def self_touch(path):
    pos = {h: i for i, h in enumerate(path)}
    for i, (q, r) in enumerate(path):
        for d in range(6):
            n2 = nb(q, r, d)
            j = pos.get(n2)
            if j is not None and abs(j - i) > 1:
                return (q, r)
    return None


def parallel_hits(W, path, rid, skip_tail=0, junction=None):
    """hexes of path in a parallel stretch (the river gate's rule): a piece is flagged when a piece of another river,
    or of this river more than 8 steps away, lies within 3 hexes and runs parallel (|cos| >= par_cos); a run of 3
    linked flagged pieces fails. The gate flags both sides, so the other river's flagged pieces count too."""
    hits = []
    n = len(path)
    other = defaultdict(set)
    near_of = {}
    pos = {h: i for i, h in enumerate(path)}

    def pdir(i):
        a = np.array(hxy(*path[min(i + 1, n - 1)])) - np.array(hxy(*path[max(i - 1, 0)]))
        return a / max(np.linalg.norm(a), 1e-6)
    for i in range(1, n - 1 - skip_tail):
        q, r = path[i]
        a = pdir(i)
        found = False
        for dq in range(-4, 5):
            for dr in range(-4, 5):
                qq, rr = q + dq, r + dr
                if not (0 <= qq < HC and 0 <= rr < HR) or hex_dist((q, r), (qq, rr)) > 3:
                    continue
                j = pos.get((qq, rr))
                if j is not None and abs(j - i) > 8 and abs(float(a @ pdir(j))) >= PARAMS["par_cos"]:
                    found = True
                    continue
                if not W.near3[r, q]:
                    continue
                o = W.river_id[rr, qq]
                if o < 0 or o == rid:
                    continue
                # near the confluence: pieces fewer than 9 steps apart along the joined system are one river
                # (the gate's graph skip, PAR_GRAPH_SKIP = 8)
                if junction is not None and o == junction[0] and \
                        (n - 1 - i) + 1 + abs(W.river_pos.get((qq, rr), 10 ** 6) - junction[1]) <= 8:
                    continue
                vec = W.river_dir.get((qq, rr))
                if vec is not None and abs(float(a @ vec)) >= PARAMS["par_cos"]:
                    found = True
                    op = W.river_pos.get((qq, rr))
                    if op is not None:
                        other[int(o)].add(op)
                        near_of[(int(o), op)] = path[i]
        hits.append(found)
    # runs of >= 3 consecutive hits (hits[k] <-> path[k + 1])
    run, bad = 0, []
    for i, h in enumerate(hits):
        run = run + 1 if h else 0
        if run >= 3:
            bad.append(path[i + 1])
    # runs of >= 3 consecutive flagged pieces on the other river
    for o, ps in other.items():
        ps = sorted(ps)
        run = 1
        for k in range(1, len(ps)):
            run = run + 1 if ps[k] == ps[k - 1] + 1 else 1
            if run >= 3:
                h = near_of[(o, ps[k])]
                if h not in bad:
                    bad.append(h)
    return bad


# ---------------------------------------------------------------- pieces

class Pieces:
    def __init__(self, cat: Catalogue, van: Vanilla):
        self.cat, self.van = cat, van
        self.by_dirs = defaultdict(list)
        self.mouths = []
        self.starts = defaultdict(list)
        self.junctions = defaultdict(list)
        for (nm, f), cnt in van.state_count.items():
            p = cat.ports(nm, f)
            fam = parts(nm)[3]
            if fam == "river" and "junction" in nm:
                if f in (16, 20, 64, 68):
                    self.junctions[p["dirs"]].append((nm, f))
            elif fam == "river":
                if len(p["dirs"]) == 2:
                    self.by_dirs[p["dirs"]].append((nm, f))
            elif fam == "river_start":
                if len(p["dirs"]) == 1:
                    self.starts[p["dirs"]].append((nm, f))
            elif fam == "river_mouth":
                self.mouths.append((nm, f))

    def mouth_states(self, up, sea_dir):
        """mouth pieces whose river port faces `up` and whose sea lies toward sea_dir."""
        out = []
        for nm, f in self.mouths:
            p = self.cat.ports(nm, f)
            if up not in p["dirs"]:
                continue
            _, w = self.cat.river_mask(nm, f)
            sm = w[:, :, 3] > 128
            ys, xs = np.nonzero(sm)
            if not len(ys):
                continue
            v = np.array([ys.mean() / 32.0 - 2.0, xs.mean() / 32.0 - 2.0])
            v /= max(np.linalg.norm(v), 1e-6)
            sd = np.array(TOFF[sea_dir], float)
            sd /= np.linalg.norm(sd)
            if float(v @ sd) > 0.5 and all(d == up or float(np.array(TOFF[d], float) @ sd) > 0 for d in p["dirs"]):
                out.append((nm, f))
        return out

    def assign(self, hexes, req, fixed_end=None, state_pen=None):
        """Viterbi. req[i] = list of candidate states for hex i. fixed_end: (state, dir) of a fixed
        neighbour after the last hex (the parent's junction). Returns (states, vanilla_seams, other_seams)."""
        n = len(hexes)
        dirs = [dir_between(hexes[i], hexes[i + 1]) for i in range(n - 1)]
        INF = 1e18
        score = [dict() for _ in range(n)]
        back = [dict() for _ in range(n)]
        state_pen = state_pen or {}
        for s in req[0]:
            score[0][s] = -0.01 * math.log(1 + self.van.state_count.get(s, 0)) + state_pen.get((0, s), 0.0)
        for i in range(1, n):
            d = dirs[i - 1]
            for sb in req[i]:
                pb = self.cat.ports(*sb)
                bestv, bests = INF, None
                for sa, va in score[i - 1].items():
                    g = seam_gap(self.cat.ports(*sa), d, pb)
                    if g is None or g > PARAMS["seam_tol"]:
                        continue
                    c = va + (0.0 if (sa, sb, d) in self.van.seams or (sb, sa, OPP(d)) in self.van.seams else 1.0)
                    if sa[0] == sb[0]:
                        c += 0.15
                    if c < bestv:
                        bestv, bests = c, sa
                if bests is not None:
                    score[i][sb] = bestv - 0.01 * math.log(1 + self.van.state_count.get(sb, 0)) + state_pen.get((i, sb), 0.0)
                    back[i][sb] = bests
            if not score[i]:
                return None, i
        if fixed_end is not None:
            fs, fd = fixed_end
            pf = self.cat.ports(*fs)
            ok = {}
            for s, v in score[n - 1].items():
                g = seam_gap(self.cat.ports(*s), fd, pf)
                if g is not None and g <= PARAMS["seam_tol"]:
                    ok[s] = v + (0.0 if (s, fs, fd) in self.van.seams or (fs, s, OPP(fd)) in self.van.seams else 1.0)
            if not ok:
                return None, n - 1
            last = min(ok, key=lambda s: (ok[s], s))
        else:
            last = min(score[n - 1], key=lambda s: (score[n - 1][s], s))
        out = [last]
        for i in range(n - 1, 0, -1):
            out.append(back[i][out[-1]])
        out = out[::-1]
        van = oth = 0
        for i in range(n - 1):
            d = dirs[i]
            if (out[i], out[i + 1], d) in self.van.seams or (out[i + 1], out[i], OPP(d)) in self.van.seams:
                van += 1
            else:
                oth += 1
        if fixed_end is not None:
            fs, fd = fixed_end
            if (out[-1], fs, fd) in self.van.seams or (fs, out[-1], OPP(fd)) in self.van.seams:
                van += 1
            else:
                oth += 1
        return out, (van, oth)



def river_req(pcs, hexes, end, junction_at):
    """candidate vanilla states per hex of a drawn river."""
    n = len(hexes)
    dirs = [dir_between(hexes[i], hexes[i + 1]) for i in range(n - 1)]
    req = []
    for i in range(n):
        if i == 0:
            req.append(pcs.starts.get((dirs[0],), []))
            continue
        up = OPP(dirs[i - 1])
        if i < n - 1:
            ds = tuple(sorted((up, dirs[i])))
            jt = junction_at.get(hexes[i])
            if jt:
                tri = tuple(sorted(set(ds) | {jt["dir"]}))
                req.append(pcs.junctions.get(tri, []))
            else:
                req.append(pcs.by_dirs.get(ds, []))
            continue
        # last hex
        if end["kind"] == "water":
            sd = end["dir"]
            ms = pcs.mouth_states(up, sd)
            plain = pcs.by_dirs.get(tuple(sorted((up, sd))), []) if sd not in (up,) else []
            req.append(ms + plain)
        else:
            d_out = end["dir"]
            req.append(pcs.by_dirs.get(tuple(sorted((up, d_out))), []))
    return req


def road_state_pen(W, hexes, req, junction_at):
    """at a road hex prefer (strongly, not hard) the states a vanilla crossing can replace: a hard filter made
    whole rivers fall back when one road hex had no seam-compatible crossable state."""
    state_pen = {}
    if W.roads is None:
        return state_pen
    n = len(hexes)
    for i in range(1, n - 1):
        q, r = hexes[i]
        if W.roads.plain[r, q] and hexes[i] not in junction_at:
            ds = tuple(sorted((OPP(dir_between(hexes[i - 1], hexes[i])), dir_between(hexes[i], hexes[i + 1]))))
            ok = W.roads.states(q, r, ds)
            for x in req[i]:
                if x not in ok:
                    state_pen[(i, x)] = 20.0
    return state_pen


def road_bad(W, hexes, st, junction_at):
    """indices of road hexes on a river whose piece no vanilla crossing can replace (the road_meets rule)."""
    bad = []
    n = len(hexes)
    for i, (q, r) in enumerate(hexes):
        if not W.roads.any[r, q]:
            continue
        nm = st[i][0]
        if not W.roads.plain[r, q] or i == 0 or i == n - 1 or hexes[i] in junction_at or \
                parts(nm)[3] != "river" or "junction" in nm.lower():
            bad.append(i)
            continue
        ds = tuple(sorted((OPP(dir_between(hexes[i - 1], hexes[i])), dir_between(hexes[i], hexes[i + 1]))))
        if tuple(st[i]) not in W.roads.states(q, r, ds):
            bad.append(i)
    return bad


def repair_crossings(W, pcs, num, res, st, fixed, junction_at, span=2, extra=2, max_paths=4000, why=None):
    """Road hexes whose bend has a crossable piece that does not join its neighbours: move the river by 1-2 hexes
    around that hex. hexes[i-span] and hexes[i+span] stay; the stretch between is replaced by every short hex walk
    (up to `extra` hexes longer) that keeps the river gate rules (turns, climb, self touch, no touch with another
    river, straight runs, parallels) and whose road hexes are plain with a crossable bend. The walk with the fewest
    non-crossable road hexes after a new piece assignment wins. Returns (hexes, states, info, moved) or None."""
    RD = W.roads
    P = PARAMS
    hexes = list(res["hexes"])
    n = len(hexes)
    base_bad = road_bad(W, hexes, st, junction_at)
    best = None
    tried = 0
    why = Counter() if why is None else why
    jn = None
    if res["end"]["kind"] == "junction":
        jh = tuple(res["end"]["hex"])
        jn = (int(W.river_id[jh[1], jh[0]]), W.river_pos[jh])
    # parallels the river already has (near its own tributaries' junctions the gate skips them): a walk may not add any
    base_par = set(parallel_hits(W, hexes, num, 0, jn))
    jidx = {j for j, h in enumerate(hexes) if h in junction_at}
    for i in base_bad:
        lo, hi = i - span, i + span
        if lo < 1 or hi > n - 2:
            continue
        if any(lo - 1 <= j <= hi + 1 for j in jidx):
            continue
        a, b = hexes[lo], hexes[hi]
        keep_head, keep_tail = hexes[:lo + 1], hexes[hi:]
        keep = set(keep_head) | set(keep_tail)
        near = set()
        for h in hexes[lo:hi + 1]:
            near.add(h)
            for d in range(6):
                n1 = nb(h[0], h[1], d)
                if n1:
                    near.add(n1)
                    for d2 in range(6):
                        n2 = nb(n1[0], n1[1], d2)
                        if n2:
                            near.add(n2)
        old_len = hi - lo - 1
        walks = []

        def free(h):
            q, r = h
            if h in keep or h not in near or W.blocked[r, q] or W.impass[r, q]:
                return False
            if W.river_id[r, q] >= 0 and W.river_id[r, q] != num:
                return False
            for d in range(6):
                x = nb(q, r, d)
                if x and W.river_id[x[1], x[0]] >= 0 and W.river_id[x[1], x[0]] != num:
                    return False
            return True

        def dfs(chain):
            if len(walks) >= max_paths:
                return
            cur = chain[-1]
            for d in range(6):
                h = nb(cur[0], cur[1], d)
                if h is None:
                    continue
                if h == b:
                    if len(chain) - 1 >= max(1, old_len - 1) and chain[1:] != hexes[lo + 1:hi]:
                        walks.append(chain[1:])
                    continue
                if len(chain) - 1 >= old_len + extra or h in chain or not free(h):
                    continue
                if hex_dist(h, b) > old_len + extra - (len(chain) - 1):
                    continue
                dfs(chain + [h])

        dfs([a])
        why["walks"] += len(walks)
        for w in walks:
            full = keep_head + w + keep_tail
            ok = True
            for j in range(max(1, lo - 1), min(n - 1, lo + len(w) + 2)):
                if j + 1 >= len(full):
                    break
                last = dir_between(full[j - 1], full[j])
                prev = dir_between(full[j - 2], full[j - 1]) if j >= 2 else None
                if not turn_ok(prev, last, dir_between(full[j], full[j + 1])):
                    ok = False
                    break
                hq, hr = full[j]
                if RD.any[hr, hq] and not (RD.plain[hr, hq] and RD.pair_ok(
                        hq, hr, tuple(sorted((OPP(last), dir_between(full[j], full[j + 1])))))):
                    ok = False
                    break
            if not ok:
                why["turn or road bend"] += 1
                continue
            if self_touch(full) or rise_check(W, full) > max(P["uphill_tol"], res.get("max_rise", 0.0)):
                why["self touch or climb"] += 1
                continue
            cells = set()
            for h in full:
                cells.update(piece_cells(*h))
            allc = set(cells)
            for (q, r) in w:
                for dq in range(-5, 6):
                    for dr in range(-5, 6):
                        qq, rr = q + dq, r + dr
                        if 0 <= qq < HC and 0 <= rr < HR and W.river_id[rr, qq] >= 0 and W.river_id[rr, qq] != num:
                            allc.update(piece_cells(qq, rr))
            wc = set()
            for h in w:
                wc.update(piece_cells(*h))
            if any(any(c in wc for c in bb) for bb in footprint_runs(allc)):
                why["straight run"] += 1
                continue
            if any(h not in base_par for h in parallel_hits(W, full, num, 0, jn)):
                why["parallel"] += 1
                continue
            tried += 1
            req = river_req(pcs, full, res["end"], junction_at)
            st2, info2 = pcs.assign(full, req, fixed, road_state_pen(W, full, req, junction_at))
            if st2 is None:
                why["no piece sequence"] += 1
                continue
            nb2 = len(road_bad(W, full, st2, junction_at))
            key = (nb2, abs(len(w) - old_len), info2[1])
            if nb2 < len(base_bad) and (best is None or key < best[0]):
                best = (key, full, st2, info2, (list(hexes[lo + 1:hi]), w))
    if best is None:
        return None
    _, full, st2, info2, (old_w, new_w) = best
    # move the river in the world: its tributaries keep their junction hexes (never inside the moved stretch)
    for h in old_w:
        if h not in full:
            W.river_id[h[1], h[0]] = -1
            W.river_pos.pop(h, None)
            W.river_dir.pop(h, None)
    for j, h in enumerate(full):
        W.river_id[h[1], h[0]] = num
        W.river_pos[h] = j
        a2 = np.array(hxy(*full[min(j + 1, len(full) - 1)])) - np.array(hxy(*full[max(j - 1, 0)]))
        W.river_dir[h] = a2 / max(np.linalg.norm(a2), 1e-6)
    m = np.zeros((HR, HC), bool)
    for q, r in new_w:
        m[r, q] = True
    W.near3 |= ndi.binary_dilation(m, iterations=3).astype(np.uint8)
    res["hexes"] = full
    res["max_rise"] = round(rise_check(W, full), 1)
    res["crossing_reroute"] = {"old": [list(h) for h in old_w], "new": [list(h) for h in new_w],
                               "road_bad_before": len(base_bad), "road_bad_after": best[0][0], "walks_tried": tried}
    return full, st2, info2, res["crossing_reroute"]


# ---------------------------------------------------------------- main plan

def load_rivers(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    return rows


def seam_targets(base, cat):
    """west river decals whose footprint reaches the seam: east-facing ports to connect to."""
    out = []
    for i in base.river_idx(east=False):
        nm = base.names[base.rec["s"][i]]
        if not cat.has(nm):
            continue
        m, h, w = cat.fine(nm, int(base.rec["f"][i]), 4)
        c1 = int(base.c[i]) + w
        if c1 < EAST_T:
            continue
        ys = np.flatnonzero(m[4:4 * (h + 1), 4 * (w + 1) - 1])
        if len(ys):
            out.append((int(base.r[i]) + float(ys.mean()) / 4.0, c1, int(i)))
    return out


def kept_river(W, row, pl, keep_from, junction_at, log):
    """a river whose hex course is fixed by an earlier plan (keep_from): same hexes, same end; pieces drawn anew."""
    hexes = [tuple(h) for h in pl["hexes"]]
    end = dict(pl["end"])
    res = {"name": row["name"], "kind": row["kind"], "joins": row["joins"], "priority": int(row["priority"])}
    if end["kind"] == "junction":
        end["hex"] = tuple(end["hex"])
        junction_at[end["hex"]] = {"river": row["id"], "dir": OPP(end["dir"])}
        res["parent"] = pl.get("parent")
    imp = sum(1 for q, r in hexes if W.impass[r, q])
    res.update(status="drawn", hexes=hexes, end=end, source=list(hexes[0]), source_height=float(W.Hs[hexes[0][1], hexes[0][0]]),
               end_height=float(W.Hs[hexes[-1][1], hexes[-1][0]]), max_rise=round(rise_check(W, hexes), 1),
               impassable_hexes=imp, kept_course=str(keep_from))
    log(row["id"], "kept course", len(hexes), "hexes from", keep_from)
    return res


KEEP_COURSE = ("huai", "han", "liao", "changjiang_up")
KEEP_FROM = HERE / "kept_courses.json"


def plan(base_pack, out_json, hex_path, csv_path, only=None, log=print, road_mask=None, keep_course=KEEP_COURSE,
         keep_from=KEEP_FROM):
    """keep_course: rivers whose hex course is taken unchanged from keep_from (their polylines); only their pieces are
    drawn again. Tributaries of a kept river join it at the hex they joined in keep_from."""
    P = PARAMS
    keep_pl = {}
    if keep_course:
        kd = json.loads(Path(keep_from).read_text(encoding="utf-8"))
        keep_pl = kd["polylines"]
        missing = [k for k in keep_course if k not in keep_pl]
        if missing:
            raise SystemExit("--keep-course: %s not drawn in %s" % (",".join(missing), keep_from))
    base = Base(base_pack)
    L = Logic(hex_path)
    cat = Catalogue()
    van = Vanilla(base, cat)
    pcs = Pieces(cat, van)
    W = World(base, L)
    W.river_dir = {}
    W.roads = None
    if road_mask is not None:
        W.roads = Roads(np.load(road_mask), L, pcs)
        log("road mask", road_mask, "road hexes", int(W.roads.any.sum()), "plain", int(W.roads.plain.sum()))
    rows = load_rivers(csv_path)
    if only:
        rows = [r for r in rows if r["id"] in only]
    log("vanilla states", len(van.state_count), "seams", len(van.seams), "climate", van.climate)
    seams = seam_targets(base, cat)
    log("seam targets", seams)
    rivers = {}
    order = []
    rid_num = {}
    junction_at = {}
    drawn = {}
    # trunks first (priority, then file order), then tributaries once their parent is settled
    # kept courses first, so no other river is routed across them
    queue = sorted([r for r in rows if r["kind"] != "trib"], key=lambda r: (r["id"] not in keep_course, int(r["priority"])))
    tribs = [r for r in rows if r["kind"] == "trib"]
    while queue or tribs:
        if not queue:
            ready = [r for r in tribs if r["joins"] in rivers or r["joins"] not in {x["id"] for x in rows}]
            if not ready:
                for r in tribs:
                    rivers[r["id"]] = {"status": "dropped", "why": "parent never settled"}
                break
            ready.sort(key=lambda r: int(r["priority"]))
            queue = ready
            tribs = [r for r in tribs if r not in ready]
        row = queue.pop(0)
        rid = row["id"]
        par = row["joins"] if row["kind"] == "trib" else None
        fg = None
        if par in keep_course and par in drawn and rid in keep_pl and keep_pl[rid]["end"]["kind"] == "junction":
            ke = dict(keep_pl[rid]["end"])
            ke["hex"] = tuple(ke["hex"])
            fg = {tuple(keep_pl[rid]["hexes"][-1]): ke}
        if rid in keep_course:
            rivers[rid] = res = kept_river(W, row, keep_pl[rid], keep_from, junction_at, log)
        else:
            rivers[rid] = res = plan_one(W, row, par if par in drawn else None, drawn, junction_at, pcs, seams, log,
                                         fixed_goal=fg)
        # a river the road costs push into a parallel run or a straight run (or off every source): plan it again with
        # the road costs eased step by step; the crossings it then misses get a local reroute after the piece pass
        if res["status"] == "dropped" and W.roads is not None and not (row.get("corridor") or "").strip() and \
                rid not in keep_course:
            keep = (P["k_road_bad"], P["k_road_hard"])
            for f in (0.25, 0.0):
                P["k_road_bad"], P["k_road_hard"] = keep[0] * f, keep[1] * f
                log(rid, "retry with road costs x%.2f" % f)
                res2 = plan_one(W, row, par if par in drawn else None, drawn, junction_at, pcs, seams, log,
                                fixed_goal=fg)
                if res2["status"] == "drawn":
                    res2["road_costs_eased"] = f
                    rivers[rid] = res = res2
                    break
            P["k_road_bad"], P["k_road_hard"] = keep
        if res["status"] == "drawn":
            rid_num[rid] = len(rid_num)
            drawn[rid] = res
            W.mark_river(rid_num[rid], res["hexes"])
            hx = res["hexes"]
            for i, h in enumerate(hx):
                a2 = np.array(hxy(*hx[min(i + 1, len(hx) - 1)])) - np.array(hxy(*hx[max(i - 1, 0)]))
                W.river_dir[h] = a2 / max(np.linalg.norm(a2), 1e-6)
            order.append(rid)
    # ---- pieces, parents first
    states = {}
    seam_stats = Counter()
    for rid in order:
        res = drawn[rid]
        hexes = res["hexes"]
        req = river_req(pcs, hexes, res["end"], junction_at)
        state_pen = road_state_pen(W, hexes, req, junction_at)
        fixed = None
        if res["end"]["kind"] == "junction":
            ph = res["end"]["hex"]
            fixed = (states[res["end"]["parent"]][drawn[res["end"]["parent"]]["hexes"].index(ph)], res["end"]["dir"])
        st, info = pcs.assign(hexes, req, fixed, state_pen)
        if st is None:
            res["status"] = "dropped"
            res["why"] = "no vanilla piece sequence at hex %d %s" % (info, str(hexes[info]))
            log(rid, res["why"])
            continue
        moves = []
        while W.roads is not None and not res.get("kept_course") and road_bad(W, hexes, st, junction_at) and \
                len(moves) < 12:
            rep = repair_crossings(W, pcs, rid_num[rid], res, st, fixed, junction_at, span=2) or \
                repair_crossings(W, pcs, rid_num[rid], res, st, fixed, junction_at, span=3)
            if rep is None:
                break
            hexes, st, info, moved = rep
            moves.append(moved)
            log(rid, "local reroute for road crossings", moved)
        if moves:
            res["crossing_reroute"] = moves
        states[rid] = st
        res["seams_vanilla"], res["seams_other"] = info
        seam_stats["vanilla"] += info[0]
        seam_stats["other"] += info[1]
    # ---- records
    adds = []
    hq = base.hq
    polylines = {}
    for rid in order:
        res = drawn[rid]
        if res.get("status") != "drawn" or rid not in states:
            continue
        cells = []
        for (q, r), (nm, f) in zip(res["hexes"], states[rid]):
            y, x = hex_to_tile(q, r)
            y0, y1 = max(0, 4 * y - 9), min(hq.shape[0], 4 * (y + 2) + 9)
            x0, x1 = max(0, 4 * x - 9), min(hq.shape[1], 4 * (x + 2) + 9)
            win = hq[y0:y1, x0:x1]
            adds.append({"river": rid, "string": van.names_lower.get(nm, nm), "f": int(f), "a": 7,
                         "b": int(van.river_b(y, x)), "pos": int((y << 16) | x), "row": int(y), "col": int(x),
                         "hmin": float(np.float32(float(win.min()) / 65535.0)),
                         "hmax": float(np.float32(float(win.max()) / 65535.0))})
            cells.append([int(y + 1), int(x + 1)])
        polylines[rid] = {"name": res["name"], "cells": cells, "hexes": [list(h) for h in res["hexes"]],
                          "parent": res.get("parent"), "end": res["end"]}
    # ---- road meets: every hex where a drawn river shares a hex with a road
    road_report = None
    if W.roads is not None:
        cnt = Counter()
        left = []
        for rid in order:
            if rid not in states:
                continue
            hx = drawn[rid]["hexes"]
            for i, (q, r) in enumerate(hx):
                if not W.roads.any[r, q]:
                    continue
                cnt["road_river_hexes"] += 1
                nm, f = states[rid][i]
                fam = parts(nm)[3]
                why = None
                if not W.roads.plain[r, q]:
                    why = "road junction/end/town hex"
                elif i == 0 or i == len(hx) - 1:
                    why = "river end piece"
                elif fam != "river" or "junction" in nm.lower():
                    why = "river %s piece" % ("junction" if "junction" in nm.lower() else fam)
                else:
                    ds = tuple(sorted((OPP(dir_between(hx[i - 1], hx[i])), dir_between(hx[i], hx[i + 1]))))
                    if (nm, f) not in W.roads.states(q, r, ds):
                        why = "no vanilla crossing for this bend and road"
                if why:
                    cnt["not_crossable"] += 1
                    cnt[why] += 1
                    left.append({"river": rid, "hex": [q, r], "why": why, "piece": [nm, int(f)]})
                else:
                    cnt["crossable"] += 1
        road_report = {"counts": dict(cnt), "not_crossable": left}
        log("road meets", dict(cnt))
    # ---- deletes: every east river-family record
    occ = Counter()
    dels = []
    for i in range(len(base.rec)):
        key = (int(base.rec["pos"][i]), base.names[base.rec["s"][i]].lower(), int(base.rec["a"][i]),
               int(base.rec["f"][i]), int(base.rec["b"][i]))
        n = occ[key]
        occ[key] += 1
        if base.c[i] >= EAST_T and base.rec["a"][i] == 7 and base.fam[i] in RIVER_FAMS:
            dels.append({"pos": key[0], "string": base.names[base.rec["s"][i]], "a": key[2], "f": key[3], "b": key[4],
                         "n": n, "family": str(base.fam[i])})
    summary = {}
    for rid, res in rivers.items():
        summary[rid] = {k: v for k, v in res.items() if k not in ("hexes",)}
        if "hexes" in res:
            summary[rid]["length_hexes"] = len(res["hexes"])
    out = {"tool": "plan_rivers.py", "base": str(base_pack), "base_sha256": file_sha(base_pack),
           "hex": str(hex_path), "hex_sha256": file_sha(hex_path), "csv": str(csv_path), "params": P,
           "vanilla": {"states": len(van.state_count), "seams": len(van.seams), "seam_gap_p90": van.seam_gap_p90,
                       "climate_ground_to_river": {str(k): v for k, v in van.climate.items()},
                       "climate_table": van.climate_table, "river_b_values": van.river_b_values},
           "seam_stats": dict(seam_stats), "counts": {"delete": len(dels), "add": len(adds)},
           "rivers": summary, "delete": dels, "add": adds, "polylines": polylines,
           "road_mask": (str(road_mask) if road_mask is not None else None),
           "road_mask_sha256": (file_sha(road_mask) if road_mask is not None else None), "road_meets": road_report}
    courses = {rid: {k: v for k, v in res.items() if k.startswith("course")} for rid, res in rivers.items()
               if res.get("course")}
    out["courses"] = courses
    Path(out_json).write_text(json.dumps(out, ensure_ascii=False, indent=0, default=float) + "\n")
    for rid, cr in courses.items():
        cp = Path(out_json).with_name(Path(out_json).stem + ".%s_course.csv" % rid)
        with open(str(cp) + ".tmp", "w", encoding="utf-8") as f:
            f.write("i,col,row,height_sigma2,target,carve\n")
            for i, c in enumerate(cr["course_carve"]):
                f.write("%d,%d,%d,%.1f,%.1f,%.1f\n" % (i, c[0], c[1], c[2], c[3], c[4]))
        Path(str(cp) + ".tmp").replace(cp)
        log(rid, "course written", cp)
    log("rivers drawn", len([r for r in rivers.values() if r.get("status") == "drawn"]), "of", len(rivers),
        "adds", len(adds), "deletes", len(dels), "seams", dict(seam_stats))
    return out


def strict_course(W, rid, row, guide, goals):
    """The named course of a strict river regardless of height: least-cost path inside the strict corridor (valley,
    noise, blocks as usual; no climb or fill cost), from the first 'h:' waypoint (or the source) to the mouth goals.
    Also a carve profile: per hex the current smoothed height and the target a downhill river needs (the lower of
    the height and a straight fall from the start height to the end height)."""
    vias = [p.strip() for p in (row.get("via") or "").split(";") if p.strip()]
    k0 = next((i + 1 for i, p in enumerate(vias) if p.startswith("h:")), 0)
    sq, sr = guide[k0]
    best = None
    for q in range(sq - 3, sq + 4):
        for r in range(sr - 3, sr + 4):
            if 0 <= q < HC and 0 <= r < HR and not W.blocked[r, q] and not W.river_ring[r, q]:
                v = (hex_dist((q, r), (sq, sr)), q, r)
                if best is None or v < best:
                    best = v
    if best is None:
        return {"course": None}
    start = (best[1], best[2])
    path = route(W, rid, row, guide[k0:], goals, start, None, 0.0, 0.0, 0.0)
    if not path:
        return {"course": None}
    hs = [float(W.Hs[r, q]) for q, r in path]
    n = len(path)
    carve = []
    for i, ((q, r), h) in enumerate(zip(path, hs)):
        target = min(h, hs[0] + (hs[-1] - hs[0]) * i / max(n - 1, 1))
        carve.append([q, r, round(h, 1), round(target, 1), round(h - target, 1)])
    worst, at = rise_check(W, path, where=True)
    return {"course": [list(h) for h in path], "course_worst_climb": round(worst, 1),
            "course_worst_climb_hex": list(path[at]) if at is not None else None,
            "course_carve": carve, "course_carve_max": round(max(c[4] for c in carve), 1)}


def plan_one(W, row, parent, drawn, junction_at, pcs, seams, log, fixed_goal=None):
    P = PARAMS
    rid = row["id"]
    res = {"name": row["name"], "kind": row["kind"], "joins": row["joins"], "priority": int(row["priority"])}
    guide = guide_points(row)
    # big river already carried by a logic sea channel: leave it to the coast step
    if row["kind"] == "big":
        near = 0
        for q, r in guide[1:]:
            r0, r1, q0, q1 = max(0, r - 3), r + 4, max(0, q - 3), q + 4
            if W.sea[r0:r1, q0:q1].any():
                near += 1
        if near >= 0.5 * (len(guide) - 1):
            res.update(status="skipped", why="carried by a logic sea channel (%d of %d guide points)" % (near, len(guide) - 1))
            log(rid, res["why"])
            return res
    # source: highest free hex near the named source, not impassable
    sq, sr = guide[0]
    best = None
    for rad in (5, 8, 12):
        for q in range(sq - rad, sq + rad + 1):
            for r in range(sr - rad, sr + rad + 1):
                if not (EAST_Q <= q < HC and 1 <= r < HR - 1):
                    continue
                if hex_dist((q, r), (sq, sr)) > rad:
                    continue
                if W.blocked[r, q] or W.river_ring[r, q] or W.impass[r, q] or W.near3[r, q]:
                    continue
                if getattr(W, "roads", None) is not None and W.roads.any[r, q]:
                    continue
                v = (float(W.Hs[r, q]) - 40.0 * hex_dist((q, r), (sq, sr)), -q, -r)
                if best is None or v > best[0]:
                    best = (v, (q, r))
        if best:
            break
    if best is None:
        res.update(status="dropped", why="no free source hex near %s" % (guide[0],))
        log(rid, res["why"])
        return res
    src = best[1]
    # strict rows (a 'corridor' value) keep the named course: no head trimming, no shortcut fallback; when the
    # base heights climb on that course the river is not drawn and the course + a carve profile are reported
    strict = bool((row.get("corridor") or "").strip())
    mq, mr = guide[-1]
    goals = {}
    # water goals near the mouth
    if row["joins"].startswith("seam"):
        for y, c1, i in seams:
            if hex_dist((c1 // 2, HR - (int(y) + 1) // 2), (mq, mr)) < 30:
                # piece at the first east lattice hex whose west port meets the vanilla port
                for q in (c1 // 2, c1 // 2 + 1):
                    for r in range(HR - (int(y) + 3) // 2 - 2, HR - (int(y) - 1) // 2 + 2):
                        ty, tx = hex_to_tile(q, r)
                        if tx >= c1 and tx <= c1 + 1 and ty <= y <= ty + 2 and not W.blocked[r, q]:
                            goals[(q, r)] = {"kind": "seam", "dir": 4 if y > ty + 1 else 5, "west_record": i}
    rad_w = P["mouth_r"]
    for q in range(mq - rad_w - 1, mq + rad_w + 2):
        for r in range(mr - rad_w - 1, mr + rad_w + 2):
            if not (EAST_Q <= q < HC and 1 <= r < HR - 1):
                continue
            if hex_dist((q, r), (mq, mr)) > rad_w or W.blocked[r, q] or W.river_ring[r, q]:
                continue
            for d in range(6):
                n2 = nb(q, r, d)
                if n2 and W.water[n2[1], n2[0]]:
                    goals.setdefault((q, r), {"kind": "water", "dir": d})
                    break
    for trib_r in ((P["trib_r"], P["trib_r_wide"]) if parent else ()):
      if any(g["kind"] == "junction" for g in goals.values()):
        break
      ph = drawn[parent]["hexes"]
      for i in range(2, len(ph) - 2):
            h = ph[i]
            if h in junction_at:
                continue
            if hex_dist(h, (mq, mr)) > trib_r:
                continue
            a = OPP(dir_between(ph[i - 1], h))
            b = dir_between(h, ph[i + 1])
            if (a - b) % 2:
                continue
            tri = {0, 2, 4} if a % 2 == 0 else {1, 3, 5}
            c = (tri - {a, b}).pop()
            t = nb(h[0], h[1], c)
            if t is None or W.blocked[t[1], t[0]]:
                continue
            if getattr(W, "roads", None) is not None and W.roads.any[h[1], h[0]]:
                continue
            # t touches only h of all drawn rivers
            touch = [nb(t[0], t[1], d) for d in range(6)]
            if any(x and W.river_id[x[1], x[0]] >= 0 and x != h for x in touch):
                continue
            if any(x and x in junction_at for x in touch):
                continue
            goals[t] = {"kind": "junction", "parent": parent, "hex": h, "dir": OPP(c)}
    if fixed_goal and parent:
        # a tributary of a kept course joins it where it joined before (the coast step's walls leave that hex)
        goals = {h: dict(g) for h, g in fixed_goal.items() if not W.blocked[h[1], h[0]]}
        res["junction_kept"] = True
    if not goals:
        res.update(status="dropped", why="no goal hex near the mouth %s" % ((mq, mr),))
        log(rid, res["why"])
        return res
    pen = {}
    k_up = P["k_up"]
    k_dep = P["k_dep"]
    path = None
    why = "no path"
    RD = getattr(W, "roads", None)
    ok_start = (lambda h: not RD.any[h[1], h[0]]) if RD is not None else None

    def lift(sub):
        # source 1-3 hexes off the road: the new head must keep every river gate rule
        gend = goals.get(sub[-1], {})
        jn2 = None
        if gend.get("kind") == "junction":
            jh2 = tuple(gend["hex"])
            jn2 = (int(W.river_id[jh2[1], jh2[0]]), W.river_pos[jh2])

        def valid(full):
            if rise_check(W, full) > P["uphill_tol"] or self_touch(full):
                return False
            hd = set()
            for h in full[:6]:
                hd.update(piece_cells(*h))
            allc = set()
            for h in full:
                allc.update(piece_cells(*h))
            if any(any(c in hd for c in b) for b in footprint_runs(allc)):
                return False
            return not parallel_hits(W, full, -1, 0, jn2)
        return lift_start(W, sub, valid) if RD is not None else []
    # longest head-trimmed path of an attempt whose only fault was the climb: used if no attempt comes out clean
    fallback = None
    for attempt in range(7):
        path = route(W, rid, row, guide, goals, src, pen, k_up, k_dep)
        if path is None:
            why = "no path from %s to the goals" % (src,)
            break
        if len(path) < P["min_len"]:
            why = "too short (%d)" % len(path)
            path = None
            break
        problems = []
        if RD is not None and RD.any[path[0][1], path[0][0]]:
            pre = lift(path)
            if pre is None:
                problems.append("source on a road")
            else:
                res["source_off_road"] = [list(h) for h in pre]
                path = pre + path
        cells = set()
        for q, r in path:
            cells.update(piece_cells(q, r))
        for k, g in goals.items():
            pass
        end = goals[path[-1]]
        if end["kind"] == "junction":
            cells.update(piece_cells(*end["hex"]))
        # runs including the neighbours of already drawn rivers
        allc = set(cells)
        for q, r in path:
            for dq in range(-5, 6):
                for dr in range(-5, 6):
                    qq, rr = q + dq, r + dr
                    if 0 <= qq < HC and 0 <= rr < HR and W.river_id[rr, qq] >= 0:
                        allc.update(piece_cells(qq, rr))
        bad = footprint_runs(allc)
        bad = [b for b in bad if any(c in cells for c in b)]
        if bad:
            for b in bad:
                y, x = b[len(b) // 2]
                q = x // 2
                h = (q, HR - (y + 1 + (q & 1)) // 2)
                pen[h] = pen.get(h, 0) + 8.0
            problems.append("straight run")
        rise, at = rise_check(W, path, where=True)
        trimmed = 0
        if rise > P["uphill_tol"] and attempt >= P["trim_after"] and not strict:
            tr = trim_head(W, path, P["uphill_tol"], P["trim_keep"], P["trim_drop"], ok_start, lift)
            if tr is not None:
                ti, pre = tr
                sill = path[at]
                res["trimmed_head"] = {"hexes": ti, "sill_hex": list(sill), "sill_rise": round(rise, 1)}
                if pre:
                    res["trimmed_head"]["source_off_road"] = [list(h) for h in pre]
                path = pre + path[ti:]
                trimmed = ti
                rise, at = rise_check(W, path, where=True)
        if rise > P["uphill_tol"]:
            res["sill"] = {"hex": list(path[at]), "rise": round(rise, 1), "height": float(W.Hs[path[at][1], path[at][0]])}
            k_up *= 2.0
            k_dep *= 2.0
            problems.append("uphill %.0f" % rise)
        elif not trimmed:
            res.pop("trimmed_head", None)
            res.pop("sill", None)
        else:
            res.pop("sill", None)
        st = self_touch(path)
        if st:
            pen[st] = pen.get(st, 0) + 20.0
            problems.append("self touch")
        jn = None
        if end["kind"] == "junction":
            jh = tuple(end["hex"])
            jn = (int(W.river_id[jh[1], jh[0]]), W.river_pos[jh])
        par = parallel_hits(W, path, -1, 0, jn)
        if par:
            for h in par:
                pen[h] = pen.get(h, 0) + 6.0
            problems.append("parallel at %s" % (par[:3],))
        if not problems:
            break
        if all(x.startswith("uphill") for x in problems) and not strict:
            tr = trim_head(W, path, P["uphill_tol"], P["trim_keep"], P["trim_drop"], ok_start, lift)
            if tr is not None and (fallback is None or len(tr[1]) + len(path) - tr[0] > len(fallback[0])):
                ti, pre = tr
                fallback = (pre + path[ti:], {"hexes": ti, "sill_hex": list(path[at]), "sill_rise": round(rise, 1)})
                if pre:
                    fallback[1]["source_off_road"] = [list(h) for h in pre]
        why = ", ".join(problems)
        log(rid, "attempt", attempt, why)
        path = None
    if path is None and strict and "uphill" in why:
        course = strict_course(W, rid, row, guide, goals)
        res.update(status="dropped", why="blocked by the base heights on the named course: " + why, **course)
        log(rid, "DROPPED (course kept for the heights and coast steps)", why, "course", len(course.get("course", [])),
            "hexes, worst climb", course.get("course_worst_climb"))
        return res
    if path is None and fallback is not None:
        path = fallback[0]
        res["trimmed_head"] = fallback[1]
        res.pop("sill", None)
        log(rid, "head trimmed at the sill of an earlier attempt", fallback[1])
    if path is None:
        res.update(status="dropped", why=why)
        log(rid, "DROPPED", why)
        return res
    end = dict(goals[path[-1]])
    if end["kind"] == "junction":
        junction_at[end["hex"]] = {"river": rid, "dir": OPP(end["dir"])}
        res["parent"] = end["parent"]
    imp = sum(1 for q, r in path if W.impass[r, q])
    res.update(status="drawn", hexes=path, end=end, source=list(path[0]), source_height=float(W.Hs[path[0][1], path[0][0]]),
               end_height=float(W.Hs[path[-1][1], path[-1][0]]), max_rise=round(rise_check(W, path), 1),
               impassable_hexes=imp)
    log(rid, "drawn", len(path), "hexes, end", end["kind"], "rise %.0f" % res["max_rise"], "imp", imp)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--hex", type=Path, default=DEFAULT_HEX)
    ap.add_argument("--csv", type=Path, default=HERE / "rivers.csv")
    ap.add_argument("--only")
    ap.add_argument("--road-mask", type=Path, help="uint8 (880, 2040) road bits (map_data byte 5): rivers meet roads only "
                    "where a vanilla river_crossing fits")
    ap.add_argument("--keep-course", default=",".join(KEEP_COURSE),
                    help="rivers whose hex course is reused unchanged from --keep-from (pieces redrawn); '' for none. "
                    "Default: the 4 courses the coast step walled in (water/tables_r7f/wall_hexes.csv)")
    ap.add_argument("--keep-from", type=Path, default=KEEP_FROM, help="plan json with the kept polylines")
    a = ap.parse_args()
    keep = tuple(x for x in a.keep_course.split(",") if x.strip())
    plan(a.base, a.out, a.hex, a.csv, set(a.only.split(",")) if a.only else None, road_mask=a.road_mask,
         keep_course=keep, keep_from=a.keep_from)


if __name__ == "__main__":
    main()

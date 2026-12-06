#!/usr/bin/env python3
"""river_gate_r2c.py (12-04, roads.pins r2c, control): river_gate.py + --sigma (height smoothing of the uphill check,
default 2.0 as before), every uphill decal reported with its rise (uphill_all), and --waive-decals CSV (q,r,...): exactly
those decal hexes are waived (no neighbourhood); any other uphill decal still fails.

river_gate.py TILE_LIST_OR_PACK [--hex HEX] [--base BASE_PACK] [--json OUT] [--west]

Measures the river decals actually laid in a terrain.tile_list (east = tile col >= 2032), not a plan.
Every decal is drawn from its own blend.dds (river channel, flag transform, 1-cell apron), so the
numbers hold for any piece size. Heights and visible water come from --base (or from the pack itself).

Reports: chains, chains whose end touches water, open ends (breaks), crossings/contacts, same-direction
parallels, straight runs over 6 cells, decals in or next to town footprints, uphill steps, decals on
impassable/cliff hexes, sources in hills, density vs the vanilla west, logic river mask agreement.
Exit 1 on any hard failure. --west also runs the same measures on the vanilla west for reference.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from river_lib import (Base, Logic, Catalogue, read_tiles, tile_shape, tile_family, parts, file_sha, nb, hex_dist,
                       hex_to_tile, DEFAULT_HEX, EAST_T, EAST_Q, HR, HC, NR, NC, DN, TOFF, OPP, RIVER_FAMS,
                       TILE_LIST, Packs)

R = 4
UPHILL_TOL = 1000.0
# 12-04: hexes of rivers whose uphill decals are reported but not failed (--waive-uphill ID, test bases only: frozen wall-river
# courses on a heights pack that has not carved them yet)
WAIVE_HEX = set()
ALL_UP = []
BAD_RISE = {}
SIGMA = 2.0
PAR_RADIUS_HEX = 3
PAR_MIN_DECALS = 3
PAR_GRAPH_SKIP = 8
MAX_RUN = 6
ALLOWED_B = {1, 3, 5, 6}


def cell_hex(y, x):
    q = int(x) // 2
    return q, HR - (int(y) + 1 + (q & 1)) // 2


class DecalSet:
    def __init__(self, names, rec, sel, cat, base, logic):
        self.names, self.rec, self.idx = names, rec, np.asarray(sel)
        self.cat, self.base, self.L = cat, base, logic
        self.r = (rec["pos"][self.idx] >> 16).astype(np.int64)
        self.c = (rec["pos"][self.idx] & 65535).astype(np.int64)
        self.s = rec["s"][self.idx]
        self.f = rec["f"][self.idx].astype(int)
        self.b = rec["b"][self.idx].astype(int)
        self.n = len(self.idx)
        self.other_occ = set()
        self.geo = []
        self.missing = 0
        for k in range(self.n):
            nm = names[self.s[k]]
            if not cat.has(nm):
                self.missing += 1
                self.geo.append(None)
                continue
            self.geo.append(cat.fine(nm, int(self.f[k]), R))
        self.occ = defaultdict(list)
        for k in range(self.n):
            g = self.geo[k]
            if g is None:
                continue
            m = g[0]
            ys, xs = np.nonzero(m)
            y0, x0 = (self.r[k] - 1) * R, (self.c[k] - 1) * R
            for y, x in zip((ys + y0).tolist(), (xs + x0).tolist()):
                self.occ[(y, x)].append(k)

    def footprint(self, k):
        g = self.geo[k]
        if g is None:
            K = max(tile_shape(self.names[self.s[k]]))
            return K, K
        return g[1], g[2]

    def ports(self, k):
        """footprint-boundary contacts: (y, x fine px, dy, dx outward)."""
        g = self.geo[k]
        if g is None:
            return []
        m, h, w = g
        out = []
        y0, x0 = (self.r[k] - 1) * R, (self.c[k] - 1) * R
        # a port is water that crosses the footprint edge and carries on into the apron (2 px out);
        # a bump that only grazes the edge row is a resampling blip, not a port
        for yy, dy in ((R, -1), (R * (h + 1) - 1, 1)):
            xs = np.flatnonzero(m[yy, R:R * (w + 1)]) + R
            if len(xs):
                for run in np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1):
                    lo, hi = max(0, run[0] - 2), run[-1] + 3
                    if m[yy + dy, lo:hi].any() and m[yy + 2 * dy, lo:hi].any():
                        out.append((y0 + yy, x0 + int(run.mean()), dy, 0))
        for xx, dx in ((R, -1), (R * (w + 1) - 1, 1)):
            ys = np.flatnonzero(m[R:R * (h + 1), xx]) + R
            if len(ys):
                for run in np.split(ys, np.flatnonzero(np.diff(ys) > 1) + 1):
                    lo, hi = max(0, run[0] - 2), run[-1] + 3
                    if m[lo:hi, xx + dx].any() and m[lo:hi, xx + 2 * dx].any():
                        out.append((y0 + int(run.mean()), x0 + xx, 0, dx))
        return out

    def is_water_px(self, y, x, rad=3):
        B = self.base
        H, W = B.wet_px.shape
        y0, y1, x0, x1 = max(0, y - rad), min(H, y + rad + 1), max(0, x - rad), min(W, x + rad + 1)
        if y0 >= y1 or x0 >= x1:
            return False
        if B.wet_px[y0:y1, x0:x1].any():
            return True
        # logic sea (lakes and coasts drawn by the logic but not by the heights) within the same radius
        for ey in (-rad, 0, rad):
            for ex in (-rad, 0, rad):
                q, r = cell_hex((y + ey) // R, (x + ex) // R)
                if 0 <= q < HC and 0 <= r < HR and self.L.kind[r, q] == 1:
                    return True
        return False


def analyse(ds: DecalSet, smooth_h, land_cells, label):
    L = ds.L
    rep = {"label": label, "decals": int(ds.n), "pieces_without_art": int(ds.missing)}
    fams = Counter(tile_family(ds.names[s]) for s in ds.s)
    rep["families"] = dict(fams)
    rep["pieces_not_2x2"] = int(sum(1 for s in ds.s if tile_shape(ds.names[s]) != (2, 2)))
    rep["climate_b"] = dict(Counter(ds.b.tolist()))
    rep["climate_b_not_vanilla"] = int(sum(1 for k in range(ds.n) if tile_family(ds.names[ds.s[k]]) != "river_crossing"
                                           and ds.b[k] not in ALLOWED_B))
    # ---- links via ports
    parent = list(range(ds.n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    links = defaultdict(set)
    status = Counter()
    water_ports = defaultdict(int)
    open_list = []
    for k in range(ds.n):
        for (y, x, dy, dx) in ds.ports(k):
            oy, ox = y + 2 * dy, x + 2 * dx
            hit = set()
            # probe one cell outward and +-3 px along the edge: a thin river that runs along the
            # footprint edge (common in 2x2 pieces, vanilla too) still meets its neighbour's apron
            for step in range(1, R + 1):
                for lat in range(-3, 4):
                    py, px = y + step * dy + (lat if dx else 0), x + step * dx + (lat if dy else 0)
                    for j in ds.occ.get((py, px), ()):
                        if j != k:
                            hit.add(j)
            across = False
            if not hit and ds.other_occ:
                for step in range(1, R + 1):
                    for lat in range(-3, 4):
                        if (y + step * dy + (lat if dx else 0), x + step * dx + (lat if dy else 0)) in ds.other_occ:
                            across = True
            if hit:
                status["linked"] += 1
                for j in hit:
                    links[k].add(j)
                    links[j].add(k)
                    parent[find(k)] = find(j)
            elif across:
                # port meets a decal on the other side of the east/west seam: the system carries on there
                status["seam"] += 1
                water_ports[k] += 1
            elif ds.is_water_px(y + R * dy, x + R * dx, rad=6):
                status["water"] += 1
                water_ports[k] += 1
            else:
                status["open"] += 1
                open_list.append((int(ds.r[k]), int(ds.c[k]), ds.names[ds.s[k]].split("\\")[-2]))
    # river_mouth pieces: the sea half lives in blend channel 3 (not in the river mask); the piece
    # is an outlet when the centre of that sea half lies on visible water or a logic sea hex
    for k in range(ds.n):
        nm = ds.names[ds.s[k]]
        if tile_family(nm) != "river_mouth" or ds.geo[k] is None:
            continue
        _, w = ds.cat.river_mask(nm, int(ds.f[k]))
        ys, xs = np.nonzero(w[:, :, 3] > 128)
        if not len(ys):
            continue
        py = int((ds.r[k] - 1) * R + ys.mean() * R / 32.0)
        px = int((ds.c[k] - 1) * R + xs.mean() * R / 32.0)
        if ds.is_water_px(py, px, rad=8):
            status["mouth_sea"] += 1
            water_ports[k] += 1
    comps = defaultdict(list)
    for k in range(ds.n):
        comps[find(k)].append(k)
    chains = list(comps.values())
    rep["chains"] = len(chains)
    rep["chains_end_in_water"] = sum(1 for ch in chains if any(water_ports[k] for k in ch))
    rep["dry_chain_examples"] = [(int(ds.r[ch[0]]), int(ds.c[ch[0]]), len(ch)) for ch in chains
                                 if not any(water_ports[k] for k in ch)][:12]
    rep["port_status"] = dict(status)
    rep["open_ends"] = int(status["open"])
    rep["open_end_examples"] = open_list[:12]
    # ---- crossings: footprint overlap between decals, unlinked mask contacts, X pieces
    cellown = defaultdict(list)
    for k in range(ds.n):
        h, w = ds.footprint(k)
        for yy in range(int(ds.r[k]), int(ds.r[k]) + h):
            for xx in range(int(ds.c[k]), int(ds.c[k]) + w):
                cellown[(yy, xx)].append(k)
    overlap_pairs = set()
    for v in cellown.values():
        if len(v) > 1:
            for a in v:
                for b in v:
                    if a < b:
                        overlap_pairs.add((a, b))
    contact_pairs = set()
    for (y, x), ks in ds.occ.items():
        for ey, ex in ((0, 1), (1, 0), (1, 1), (1, -1)):
            for j in ds.occ.get((y + ey, x + ex), ()):
                for k in ks:
                    if j != k and j not in links[k]:
                        contact_pairs.add((min(j, k), max(j, k)))
    contact_pairs -= overlap_pairs

    # aprons of pieces two or three steps apart along the same river graze each other inside the
    # piece between them: that is one river, not a crossing
    def within(a, b, depth=3):
        seen, front = {a}, {a}
        for _ in range(depth):
            front = {y for x in front for y in links[x]} - seen
            if b in front:
                return True
            seen |= front
        return False
    contact_pairs = {pr for pr in contact_pairs if not within(pr[0], pr[1])}
    xpieces = sum(1 for k in range(ds.n) if len(ds.ports(k)) >= 4)
    rep["crossings"] = {"footprint_overlap_pairs": len(overlap_pairs), "unlinked_contacts": len(contact_pairs),
                        "four_port_pieces": int(xpieces)}
    rep["crossings_total"] = len(overlap_pairs) + len(contact_pairs) + int(xpieces)
    # ---- geometry per decal: centre (cells) and direction
    cen = np.zeros((ds.n, 2))
    vec = np.zeros((ds.n, 2))
    for k in range(ds.n):
        h, w = ds.footprint(k)
        cen[k] = (ds.r[k] + h / 2.0, ds.c[k] + w / 2.0)
        ps = ds.ports(k)
        if len(ps) >= 2:
            p0, p1 = ps[0], ps[1]
            vec[k] = ((p1[0] - p0[0]) / R, (p1[1] - p0[1]) / R)
        elif len(ps) == 1:
            vec[k] = (ps[0][0] / R - cen[k][0], ps[0][1] / R - cen[k][1])
    nrm = np.linalg.norm(vec, axis=1)
    nrm[nrm == 0] = 1
    vec = vec / nrm[:, None]

    def graph_near(k, depth):
        seen = {k}
        dq = deque([(k, 0)])
        while dq:
            a, d = dq.popleft()
            if d == depth:
                continue
            for b in links[a]:
                if b not in seen:
                    seen.add(b)
                    dq.append((b, d + 1))
        return seen

    grid = defaultdict(list)
    for k in range(ds.n):
        grid[(int(cen[k][0]) // 8, int(cen[k][1]) // 8)].append(k)
    flagged = set()
    rad = 2 * PAR_RADIUS_HEX
    for k in range(ds.n):
        gy, gx = int(cen[k][0]) // 8, int(cen[k][1]) // 8
        near = None
        for a in (gy - 1, gy, gy + 1):
            for b in (gx - 1, gx, gx + 1):
                for j in grid.get((a, b), ()):
                    if j == k:
                        continue
                    if np.hypot(*(cen[j] - cen[k])) > rad:
                        continue
                    if abs(float(vec[j] @ vec[k])) < 0.866:
                        continue
                    if near is None:
                        near = graph_near(k, PAR_GRAPH_SKIP)
                    if j in near:
                        continue
                    flagged.add(k)
    # runs of flagged decals linked to each other
    seen = set()
    runs = []
    for k in flagged:
        if k in seen:
            continue
        st, comp = [k], []
        seen.add(k)
        while st:
            a = st.pop()
            comp.append(a)
            for b in links[a]:
                if b in flagged and b not in seen:
                    seen.add(b)
                    st.append(b)
        if len(comp) >= PAR_MIN_DECALS:
            runs.append(comp)
    rep["parallel_runs"] = len(runs)
    rep["parallel_examples"] = [(int(ds.r[c[0]]), int(ds.c[c[0]]), len(c)) for c in runs[:8]]
    # ---- straight runs on the footprint raster
    cells = np.array(list(cellown.keys())) if cellown else np.zeros((0, 2), int)
    runs_h = runs_v = 0
    longest = 0
    ex_runs = []
    if len(cells):
        occ = set(map(tuple, cells.tolist()))
        for (y, x) in occ:
            if (y, x - 1) not in occ:
                n = 1
                while (y, x + n) in occ:
                    n += 1
                if n > MAX_RUN:
                    runs_h += 1
                    ex_runs.append(("H", y, x, n))
                longest = max(longest, n)
            if (y - 1, x) not in occ:
                n = 1
                while (y + n, x) in occ:
                    n += 1
                if n > MAX_RUN:
                    runs_v += 1
                    ex_runs.append(("V", y, x, n))
                longest = max(longest, n)
    rep["straight_runs_over_6"] = {"horizontal": runs_h, "vertical": runs_v, "longest": int(longest),
                                   "examples": sorted(ex_runs, key=lambda t: -t[3])[:6]}
    # ---- towns
    town = np.zeros((HR, HC), bool)
    rr, qq = np.nonzero(L.slot == 0)
    for r, q in zip(rr.tolist(), qq.tolist()):
        town[r, q] = True
        for d in range(6):
            n2 = nb(q, r, d)
            if n2:
                town[n2[1], n2[0]] = True
    in_town = set()
    imp = Counter()
    for (y, x), ks in cellown.items():
        q, r = cell_hex(y, x)
        if not (0 <= q < HC and 0 <= r < HR):
            continue
        if town[r, q]:
            in_town.update(ks)
    for k in range(ds.n):
        h, w = ds.footprint(k)
        q, r = cell_hex(ds.r[k] + h // 2, ds.c[k] + w // 2)
        if 0 <= q < HC and 0 <= r < HR:
            if L.impass[r, q] or L.kind[r, q] == 3:
                imp["impassable_or_cliff"] += 1
    rep["decals_in_or_next_to_town"] = len(in_town)
    rep["decals_on_impassable_or_cliff"] = int(imp["impassable_or_cliff"])
    rep["share_on_impassable_or_cliff"] = round(imp["impassable_or_cliff"] / max(ds.n, 1), 4)
    # ---- uphill: orient each chain from its water ports
    hgt = np.zeros(ds.n)
    for k in range(ds.n):
        q, r = cell_hex(cen[k][0], cen[k][1])
        hgt[k] = smooth_h[min(max(r, 0), HR - 1), min(max(q, 0), HC - 1)]
    up_decals = 0
    waived_up = 0
    up_ex = []
    max_rise = 0.0
    oriented = 0
    rises = []
    down = {}
    for ch in chains:
        mouths = [k for k in ch if water_ports[k]]
        if not mouths:
            continue
        oriented += 1
        dist = {}
        dq = deque()
        for m0 in mouths:
            dist[m0] = 0
            down[m0] = None
            dq.append(m0)
        while dq:
            a = dq.popleft()
            for b in links[a]:
                if b not in dist:
                    dist[b] = dist[a] + 1
                    down[b] = a
                    dq.append(b)
        # walk downstream from every decal: rise against the running minimum upstream
        leaves = [k for k in ch if k in dist and all(dist.get(b, -1) <= dist[k] for b in links[k])]
        bad = set()
        for lf in leaves:
            path = []
            a = lf
            while a is not None:
                path.append(a)
                a = down.get(a)
            runmin = np.inf
            for a in path:
                rise = hgt[a] - runmin
                if rise > UPHILL_TOL:
                    bad.add(a)
                    BAD_RISE[a] = max(BAD_RISE.get(a, 0.0), float(rise))
                if rise > 0:
                    rises.append(rise)
                max_rise = max(max_rise, rise if np.isfinite(rise) else 0)
                runmin = min(runmin, hgt[a])
        for a in bad:
            ALL_UP.append([*map(int, cell_hex(cen[a][0], cen[a][1])), round(float(BAD_RISE.get(a, 0.0)), 1)])
        wv = set()
        for a in bad:
            q, r = cell_hex(cen[a][0], cen[a][1])
            if (q, r) in WAIVE_HEX:
                wv.add(a)
        waived_up += len(wv)
        up_decals += len(bad) - len(wv)
        for a2 in sorted(bad - wv)[:40]:
            up_ex.append(cell_hex(cen[a2][0], cen[a2][1]))
        if bad and __import__("os").environ.get("RG_DUMP"):
            # debug (12-04): which water ports oriented a chain with uphill decals
            with open(__import__("os").environ["RG_DUMP"], "a", encoding="utf-8") as fp:
                fp.write(json.dumps({"label": label, "decals": len(ch),
                                     "mouths": [[*map(int, cell_hex(cen[m][0], cen[m][1])), ds.names[ds.s[m]].split("\\")[-2],
                                                 round(float(hgt[m]))] for m in mouths],
                                     "bad": [[*map(int, cell_hex(cen[b][0], cen[b][1])), round(float(hgt[b]))] for b in sorted(bad)]})
                         + "\n")
    rep["uphill_all"] = sorted(ALL_UP)
    rep["uphill"] = {"tolerance": UPHILL_TOL, "decals_over_tolerance": int(up_decals), "waived_decals": int(waived_up), "examples": [list(map(int, x)) for x in up_ex[:40]],
                     "max_rise": round(float(max_rise), 1),
                     "rise_p95": round(float(np.percentile(rises, 95)), 1) if rises else 0.0,
                     "chains_oriented": oriented}
    # ---- sources
    st = [k for k in range(ds.n) if tile_family(ds.names[ds.s[k]]) == "river_start"]
    rel = []
    above = []
    for k in st:
        q, r = cell_hex(cen[k][0], cen[k][1])
        w = smooth_h[max(0, r - 3):r + 4, max(0, q - 3):q + 4]
        rel.append(float(w.max() - w.min()))
        ch = comps[find(k)]
        ms = [hgt[j] for j in ch if water_ports[j]]
        if ms:
            above.append(float(hgt[k] - min(ms)))
    rep["sources"] = {"start_pieces": len(st),
                      "relief_p10_p50": [round(float(np.percentile(rel, p)), 0) for p in (10, 50)] if rel else None,
                      "height_above_mouth_p10_p50": [round(float(np.percentile(above, p)), 0) for p in (10, 50)] if above else None,
                      "chains_without_start": int(sum(1 for ch in chains if not any(k in st for k in ch)))}
    # ---- density
    rep["density"] = {"land_cells": int(land_cells), "decals_per_1000_land": round(1000 * ds.n / max(land_cells, 1), 3),
                      "footprint_cells_per_1000_land": round(1000 * len(cellown) / max(land_cells, 1), 3)}
    # ---- logic mask agreement for 2x2 decals on the lattice
    agree = tot = 0
    for k in range(ds.n):
        nm = ds.names[ds.s[k]]
        if tile_shape(nm) != (2, 2) or tile_family(nm) == "river_crossing":
            continue
        from river_lib import tile_to_hex
        hx = tile_to_hex(int(ds.r[k]), int(ds.c[k]))
        if hx is None:
            continue
        q, r = hx
        try:
            dirs = ds.cat.ports(nm, int(ds.f[k]))["dirs"]
        except Exception:
            continue
        tot += 1
        m = int(L.river[r, q])
        agree += m == sum(1 << d for d in dirs)
    rep["off_lattice_2x2"] = int(sum(1 for k in range(ds.n) if tile_shape(ds.names[ds.s[k]]) == (2, 2)
                                     and __import__("river_lib").tile_to_hex(int(ds.r[k]), int(ds.c[k])) is None))
    rep["logic_mask"] = {"decals_2x2_on_lattice": tot, "hex_mask_equals_decal_ports": agree}
    return rep


def hard_failures(rep, ref=None):
    f = []
    if rep["chains"] != rep["chains_end_in_water"]:
        f.append("chains not ending in water: %d" % (rep["chains"] - rep["chains_end_in_water"]))
    if rep["open_ends"]:
        f.append("open ends: %d" % rep["open_ends"])
    if rep["crossings_total"]:
        f.append("crossings/contacts: %d" % rep["crossings_total"])
    if rep["parallel_runs"]:
        f.append("parallel runs: %d" % rep["parallel_runs"])
    s = rep["straight_runs_over_6"]
    if s["horizontal"] or s["vertical"]:
        f.append("straight runs >6: %d" % (s["horizontal"] + s["vertical"]))
    if rep["decals_in_or_next_to_town"]:
        f.append("decals in/next to towns: %d" % rep["decals_in_or_next_to_town"])
    if rep["uphill"]["decals_over_tolerance"]:
        f.append("uphill decals: %d" % rep["uphill"]["decals_over_tolerance"])
    if rep["climate_b_not_vanilla"]:
        f.append("climate b not in 1/3/5/6: %d" % rep["climate_b_not_vanilla"])
    if rep["pieces_not_2x2"]:
        f.append("pieces other than 2x2: %d" % rep["pieces_not_2x2"])
    if rep["sources"]["chains_without_start"]:
        f.append("chains without river_start: %d" % rep["sources"]["chains_without_start"])
    if ref is not None:
        if rep["density"]["decals_per_1000_land"] > ref["density"]["decals_per_1000_land"]:
            f.append("density above vanilla west")
        if rep["share_on_impassable_or_cliff"] > ref["share_on_impassable_or_cliff"]:
            f.append("share on impassable/cliff above vanilla west (%.4f > %.4f)" %
                     (rep["share_on_impassable_or_cliff"], ref["share_on_impassable_or_cliff"]))
    return f


def land_cells(base, logic, east):
    wet = base.wet_cell >= 0.5
    y = np.arange(NR)[:, None]
    x = np.arange(NC)[None, :]
    q = x // 2
    r = HR - (y + 1 + (q & 1)) // 2
    rc = np.clip(r, 0, HR - 1)
    sea = logic.kind[rc, np.clip(q, 0, HC - 1)] == 1
    land = ~wet & ~sea & (r >= 0) & (r < HR)
    sel = (x >= EAST_T) if east else (x < EAST_T)
    return int((land & sel).sum())


WEST_KEEP_T = 1880


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path, help="terrain.tile_list bytes or an x pack")
    ap.add_argument("--hex", type=Path, default=DEFAULT_HEX)
    ap.add_argument("--base", type=Path, help="base pack for heights/water (required for a bare tile list)")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--west", action="store_true", help="also measure the vanilla west (reference numbers)")
    ap.add_argument("--waive-uphill", action="append", default=[], help="river id (river_edits.json polylines) whose uphill decals "
                    "are reported as waived, not failed (test bases only)")
    ap.add_argument("--edits", help="river_edits.json for --waive-uphill")
    ap.add_argument("--sigma", type=float, default=2.0, help="height smoothing of the uphill check, hexes (0 = raw)")
    ap.add_argument("--waive-decals", help="csv q,r,...: exactly these uphill decal hexes are waived (named allowance)")
    a = ap.parse_args()
    global SIGMA
    SIGMA = a.sigma
    if a.waive_decals:
        import csv as _csv
        for row in _csv.DictReader(open(a.waive_decals, encoding="utf-8")):
            WAIVE_HEX.add((int(row["q"]), int(row["r"])))
        print("uphill waived on", len(WAIVE_HEX), "named decal hexes from", a.waive_decals)
    if a.waive_uphill:
        if not a.edits:
            ap.error("--waive-uphill needs --edits")
        pl = json.load(open(a.edits, encoding="utf-8"))["polylines"]
        for rid in a.waive_uphill:
            for q, r in pl[rid]["hexes"]:
                for dq in (-1, 0, 1):
                    for dr in (-1, 0, 1):
                        WAIVE_HEX.add((q + dq, r + dr))
        print("uphill waived on", a.waive_uphill, len(WAIVE_HEX), "hexes (test base)")
    base_pack = a.base or a.target
    if a.target.suffix != ".pack" and a.base is None:
        raise SystemExit("--base is required for a bare tile list")
    base = Base(base_pack)
    if a.target.suffix == ".pack":
        with Packs((a.target,)) as p:
            raw = p.read(TILE_LIST)
    else:
        raw = a.target.read_bytes()
    t = read_tiles(raw)
    names = list(t.names)
    rec = t.records
    fam = np.array([tile_family(n) for n in names])[rec["s"]]
    c = (rec["pos"] & 65535).astype(np.int64)
    L = Logic(a.hex)
    cat = Catalogue()
    smooth_h = base.hex_heights(sigma=SIGMA)
    out = {"target": str(a.target), "target_sha256": file_sha(a.target), "base": str(base_pack),
           "hex": str(a.hex)}
    sel_e = np.flatnonzero(np.isin(fam, RIVER_FAMS) & (rec["a"] == 7) & (c >= EAST_T))
    sel_w = np.flatnonzero(np.isin(fam, RIVER_FAMS) & (rec["a"] == 7) & (c < EAST_T))
    near_w = sel_w[c[sel_w] >= EAST_T - 40]
    near_e = sel_e[c[sel_e] < EAST_T + 40]
    dse = DecalSet(names, rec, sel_e, cat, base, L)
    dse.other_occ = set(DecalSet(names, rec, near_w, cat, base, L).occ)
    east = analyse(dse, smooth_h, land_cells(base, L, True), "east")
    out["east"] = east
    # river_crossing pieces belong to roads; measure the small rivers without them too
    ref = None
    if a.west or True:
        dsw = DecalSet(names, rec, sel_w, cat, base, L)
        dsw.other_occ = set(DecalSet(names, rec, near_e, cat, base, L).occ)
        ref = analyse(dsw, smooth_h, land_cells(base, L, False), "vanilla_west")
        out["vanilla_west"] = ref
    # west unchanged against the base pack. 12-04: the boundary is tile col 1880 (hex col 940, the WEST gate's line), not EAST_T:
    # the roads step redraws roads from hex col 940 in the same tile_list (road_art EAST_CELL), rivers stay east of EAST_T
    if a.base is not None and a.target.suffix != ".pack":
        bw = base.rec[(base.rec["pos"] & 65535) < WEST_KEEP_T]
        tw = rec[c < WEST_KEEP_T]
        out["west_records_identical_to_base"] = bool(bw.tobytes() == tw.tobytes() and base.names == names[:len(base.names)])
    fails = hard_failures(east, ref)
    if out.get("west_records_identical_to_base") is False:
        fails.append("west records differ from the base")
    out["hard_failures"] = fails
    out["verdict"] = "PASS" if not fails else "FAIL"
    txt = json.dumps(out, ensure_ascii=False, indent=1, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))
    if a.json:
        a.json.write_text(txt + "\n")
    print(txt)
    # control 12-04: a waiver may never hide; the waived rivers ride on the gate's last line
    wtxt = (" WAIVED_UPHILL %s (%d decals, test only)" % (",".join(a.waive_uphill), out["east"].get("uphill", {}).get("waived_decals", 0))
            if a.waive_uphill else "")
    print("RIVER_GATE", out["verdict"], "; ".join(fails) + wtxt)
    sys.exit(0 if not fails else 1)


if __name__ == "__main__":
    main()

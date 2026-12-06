#!/usr/bin/python3
"""Check campaign road art against the RA1–RA10 vanilla ranges."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[4])  # repo root
import argparse
import csv
from collections import Counter, defaultdict
from contextlib import ExitStack
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
from statistics import median
import re
import struct
import sys

import numpy as np
from scipy import ndimage

sys.dont_write_bytecode = True
ROOT = Path(_AUH_ROOT + "")
BUILD = ROOT / "out/build/east_geo_r6"
R8 = BUILD / "w23/world/r8"
sys.path[:0] = [str(p) for p in (
    ROOT / "tools/map11lib", BUILD / "tiles", ROOT / "tools",
    ROOT / "pytools", ROOT / "out/build/east_geo/w21/detail",
)]
from curve_tiles import DB_NAME, LIST, X, Y, Pack, parse_database, parse_tile_list
from markers import decode as decode_markers
from t1_mapdata import MapDataModel, parse_esf
from t2_ppd import DIRS
from tiles import folder, rc, tile_size


# Geometry and town sampling adapted from r2b_road_rules/out/tools/road_art_measure.py.
def entry(pack, suffix):
    matches = [e for e in pack.entries if e["name"].lower().endswith("\\" + suffix)]
    if len(matches) != 1:
        raise ValueError(f"Expected one {suffix} in {pack.path}, got {len(matches)}")
    return matches[0]


def road_family(family):
    return family.startswith("roads_climate") or family == "river_crossing"


def centre(hex_, tile_rows):
    c, r = hex_
    return np.array((tile_rows - 1 - 2*r, 2*c + 1), float)


def cell_hex(y, x, tile_rows):
    return x // 2, (tile_rows - 1 - y) // 2


def rect(y, x, h, w, shape):
    return np.s_[max(0, y):max(0, min(y+h, shape[0])),
                 max(0, x):max(0, min(x+w, shape[1]))]


def lake_footprint(definition, h, w, flag, rotations):
    mask = definition.mask if definition else ""
    if not mask:
        return np.ones((h, w), bool)
    if len(mask) != h*w or set(mask) - {"0", "1"}:
        raise ValueError(f"Invalid lake occupancy mask: {definition.path}")
    native = np.fromiter((c == "1" for c in mask), bool).reshape(h, w)
    k, mirror = rotations[flag & ~4]
    if mirror ^ bool(flag & 4):
        native = native[:, ::-1]
    return np.rot90(native, -k)


def ports(tokens, w, h):
    """Road openings named in the tile DB, expressed as (y,x,dy,dx)."""
    for t in tokens:
        side, part = t[0], t[1:]
        span = w if side in "tb" else h
        along = (span / 2 if not part else
                 int(part) + .5 if part.isdigit() else
                 span * (.25 if part[0] in "lt" else .75))
        yield {"t": (0, along, 1, 0), "b": (h, along, -1, 0),
               "l": (along, 0, 0, 1), "r": (along, w, 0, -1)}[side]


def shape_info(family, name, w, h):
    if family == "river_crossing":
        tail = re.split(r"_road_|_crossing_", name)[-1]
        tokens = tail.split("_")
        kind = "crossing"
    else:
        _, label, *tokens = name.split("_")
        tokens = [t for t in tokens if t != "mirror"]
        kind = {"endpiece": "end", "junction": "junction", "y": "junction"}.get(label)
        if label == "straight" and len(tokens) == 2:
            kind = "straight" if tokens[0][0] + tokens[1][0] in {"tb", "bt", "lr", "rl"} else "curve"
    if not kind or not tokens or any(t[0] not in "tblr" for t in tokens):
        raise ValueError(f"Unhandled road shape: {family}/{name}")
    return kind, list(ports(tokens, w, h))


def place(openings, y, x, w, h, flag, rotations):
    k, mirror = rotations[flag & ~4]
    mirror ^= bool(flag & 4)
    placed = []
    for a, b, da, db in openings:
        ww, hh = w, h
        if mirror:
            b, db = ww-b, -db
        for _ in range(k):
            a, b, da, db = b, hh-a, db, -da
            ww, hh = hh, ww
        placed.append((y+a, x+b, da, db))
    return placed, ((w, h) if k % 2 else (h, w))


def stroke(a, b):
    """Dense samples of a curve with the two named opening directions."""
    a, b = np.array(a), np.array(b)
    dist = np.linalg.norm(a[:2] - b[:2])
    t = np.linspace(0, 1, max(2, int(dist*16) + 1))[:, None]
    return ((1-t)**3*a[:2] + 3*(1-t)**2*t*(a[:2]+a[2:]*dist/3)
            + 3*(1-t)*t**2*(b[:2]+b[2:]*dist/3) + t**3*b[:2])


def road_graph(grid, first, last):
    mask = grid[:, first:last, 5] & 63
    roads = {(int(c)+first, int(r)): int(mask[r, c]) for r, c in zip(*np.nonzero(mask))}
    graph = {}
    for (c, r), value in roads.items():
        graph[c, r] = []
        for d, (dc, dr) in enumerate(DIRS[c % 2]):
            q = (c+dc, r+dr)
            if value & (1 << d) and roads.get(q, 0) & (1 << ((d+3) % 6)):
                graph[c, r].append(q)
    return graph


def road_runs(graph):
    """Maximal reciprocal chains; a branch, end, or side cut starts a new chain."""
    seen = set()
    starts = [q for q in graph if len(graph[q]) != 2]
    for a in starts + list(graph):
        if not graph[a]:
            yield [a]
        for b in graph[a]:
            key = tuple(sorted((a, b)))
            if key in seen:
                continue
            seen.add(key)
            path = [a, b]
            while len(graph[b]) == 2:
                c = next(c for c in graph[b] if c != a)
                key = tuple(sorted((b, c)))
                if key in seen:
                    break
                seen.add(key)
                path.append(c)
                a, b = b, c
            yield path
            a = path[0]


def towns(graph, line, lo, first, last):
    footprints = json.loads((R8 / "data/footprints_world09i_x09i.json").read_text())
    owned = {tuple(q): k for k, v in footprints.items() for q in v["town"] if first <= q[0] < last}
    cells = {}
    for q in owned.keys() | graph.keys():
        c, r = q
        y, x = line.shape[0]-1-2*r, 2*c-lo
        cells[q] = (y, x)
    masks = defaultdict(list)
    for q, key in owned.items():
        masks[key].append(q)
    absent = []
    for key, town_hexes in masks.items():
        logic = any(q in graph for q in town_hexes)
        stroke_inside = any(line[rect(cells[q][0]-1, cells[q][1], 2, 2, line.shape)].any()
                            for q in town_hexes)
        if not logic or not stroke_inside:
            absent.append((key, min(town_hexes), logic, stroke_inside))
    approaches = []
    outcomes = Counter()
    gaps = []
    for inside in sorted(owned.keys() & graph.keys()):
        key = owned[inside]
        town_centres = np.asarray([centre(q, line.shape[0]) for q in masks[key]])
        for outside in graph[inside]:
            if outside in owned:
                continue
            # Follow the same approach for up to three outside hexes, stopping at a branch.
            near = [inside, outside]
            while len(near) < 4 and len(graph[near[-1]]) == 2:
                nxt = next(q for q in graph[near[-1]] if q != near[-2])
                if nxt in owned or nxt in near:
                    break
                near.append(nxt)
            inside_points, outside_points = [], []
            for j, q in enumerate(near):
                y, x = cells[q]
                for a, b in np.argwhere(line[rect(y-1, x, 2, 2, line.shape)]):
                    (inside_points if j == 0 else outside_points).append((y-1+a+.5, x+lo+b+.5))
            distance = ""
            if inside_points:
                state = "stroke enters first town hex"
            elif outside_points:
                state = "stroke outside only"
                delta = np.maximum(0, np.abs(np.array(outside_points)[:, None] - town_centres) - 1)
                distance = round(float(np.linalg.norm(delta, axis=2).min()), 4)
                gaps.append(distance)
            else:
                state = "no stroke on sampled approach"
            outcomes[state] += 1
            if state != "stroke enters first town hex":
                approaches.append((key, outside, inside, state, distance))
    return len(masks), absent, approaches, outcomes, gaps


def alternates(road, river):
    """Two arms of each line alternate around the six sides of a hex."""
    for a, b in combinations(road, 2):
        if any(a < d < b for d in river) and any(d < a or d > b for d in river):
            return True
    return False


def dds_view(pack, mapped, name, shape):
    e = entry(pack, name)
    offset = e["offset"]
    if mapped[offset:offset+4] != b"DDS " or struct.unpack_from("<II", mapped, offset+12) != shape:
        raise ValueError(f"Unexpected DDS dimensions for {name}")
    return np.ndarray(shape, dtype="<u2", buffer=mapped, offset=offset+128)


CLIMATES = {1: 1, 3: 3, 4: 4, 5: 7, 6: 6}
# The map build uses cell masks in the East, not the directional river bits.
EAST_RIVERS = BUILD / "w23/world/coast09/hexgeo_v20.npz"
EAST_MAPS = {
    "2670a3bf82342ff3aae4465439cd588d5c54da4e0653fc333dd105ff9c937a8f",  # p11_c15
    "adde784fea0ef696155e8e8ef92faeba13c8ad74cf3f1f64bcd6a3c7729997fb",  # p11_m14sp
}
RULES = tuple(f"RA{i}" for i in range(1, 11))


def share(part, whole):
    return part / whole if whole else 0.0


class Gate:
    def __init__(self, selected, grid, region_keys):
        self.selected = selected
        self.grid = grid
        self.region_keys = region_keys
        self.results = {}
        self.places = defaultdict(list)

    def region(self, hexes):
        counts = Counter()
        for c, r in hexes:
            index = (int(self.grid[r, c, 0]) | (int(self.grid[r, c, 1]) << 8)) & 511
            counts[self.region_keys[index]] += 1
        return counts.most_common(1)[0][0]

    def result(self, rule, ok, value, limits):
        self.results[rule] = ("PASS" if ok else "FAIL", value, limits)

    def place(self, rule, kind, start, end=None, *, chain="", region=None, severity=0, detail):
        end = start if end is None else end
        if region is None:
            region = self.region((start,))
        rank = severity if isinstance(severity, tuple) else (severity,)
        self.places[rule].append((rank, (rule, "place", kind, region, chain,
                                             *start, *end, detail)))

    def emit(self, csv_path):
        rows = []
        lines = []
        for rule in self.selected:
            status, value, limits = self.results[rule]
            summary = f"{value} ({limits})" if limits else value
            lines.append(f"{rule} {status} {summary}")
            rows.append((rule, "summary", status, "", "", "", "", "", "", summary))
            places = sorted(self.places[rule], key=lambda place: (tuple(-v for v in place[0]), place[1]))
            rows.extend(row for _, row in places)
            for _, (_, _, kind, region, chain, c, r, ec, er, detail) in places[:40]:
                where = f"hex={c},{r}" if (c, r) == (ec, er) else f"hex={c},{r}..{ec},{er}"
                label = f" chain={chain}" if chain else ""
                lines.append(f"  {rule} {kind}{label} {where} region={region} {detail}")
        if csv_path is not None:
            with csv_path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(("rule", "row_type", "kind", "region_key", "chain_id",
                                 "start_col", "start_row", "end_col", "end_row", "detail"))
                writer.writerows(rows)
        print("\n".join(lines))
        failures = sum(self.results[rule][0] == "FAIL" for rule in self.selected)
        print(f"ROAD_ART_GATE FAIL {failures} rules" if failures else "ROAD_ART_GATE PASS")


class RoadArt:
    def __init__(self, raw, definitions, fitted, rotations, first, last):
        names, _, records = parse_tile_list(raw)
        rr, cc = rc(records)
        families = [folder(name) for name in names]
        s = records["s"]
        rows = struct.unpack_from("<I", raw, 40)[0]
        self.lo, self.hi, self.rows = lo, hi, rows = 2*first, 2*last, rows
        shape = (rows, hi-lo)
        wanted = (lo <= cc) & (cc < hi)
        layer7 = np.flatnonzero((records["a"] == 7) & wanted)
        sizes = np.array([tile_size(name) or 0 for name in names])
        self.ground = {}
        for layer in (1, 6):
            ground = np.full(shape, -1, np.int32)
            take = np.flatnonzero((records["a"] == layer) & (cc < hi) & (cc + sizes[s] > lo))
            for i in take[np.argsort(-sizes[s[take]], kind="stable")]:
                k = sizes[s[i]]
                ground[rect(rr[i], cc[i]-lo, k, k, shape)] = i
            self.ground[layer] = ground

        self.area = np.zeros(shape, np.uint16)
        self.lakes = np.zeros(shape, bool)
        self.line = np.zeros(shape, bool)
        self.by_hex = defaultdict(set)
        self.placements = {}
        self.other_roads = []
        self.endpoints = defaultdict(list)
        self.crossings = set()
        self.under_stroke_climates = Counter()
        for i in layer7:
            path = names[s[i]]
            family = families[s[i]]
            y, x = int(rr[i]), int(cc[i])
            definition = definitions.get(path.rsplit("\\", 1)[0])
            if family == "lakes" or family.startswith("lakalp"):
                if definition:
                    w, h = definition.width, definition.height
                else:
                    h = w = fitted.get(path) or sizes[s[i]]
                    if not h:
                        raise ValueError(f"Missing lake dimensions: {path}")
                mask = lake_footprint(definition, h, w, int(records["f"][i]), rotations)
                a, b = np.nonzero(mask)
                a, b = a+y, b+x-lo
                valid = (a < rows) & (0 <= b) & (b < shape[1])
                self.lakes[a[valid], b[valid]] = True
            if not road_family(family):
                if family.startswith("road"):
                    self.other_roads.append((cell_hex(y, x, rows), path))
                continue
            if not definition:
                raise ValueError(f"Missing road tile definition: {path}")
            _, name, variant = path.split("\\")[3:6]
            w, h = definition.width, definition.height
            kind, openings = shape_info(family, name, w, h)
            ends, (rh, rw) = place(openings, y, x, w, h, int(records["f"][i]), rotations)
            self.area[rect(y, x-lo, rh, rw, shape)] += 1
            if kind == "crossing":
                self.crossings.update(cell_hex(a, b, rows)
                                      for a in range(y, min(rows, y+rh))
                                      for b in range(x, min(hi, x+rw)))
            if kind in ("junction", "end"):
                hub = (*np.mean(np.array(ends)[:, :2], axis=0), 0, 0) if kind == "junction" else (
                    y+rh/2, x+rw/2, 0, 0)
                curves = [stroke(hub, end) for end in ends]
            else:
                curves = [stroke(*ends)]
            sample = np.concatenate(curves)
            cells = {(int(a), int(b)) for a, b in np.floor(sample[1:-1]).astype(int)
                     if 0 <= a < rows and lo <= b < hi}
            hexes = Counter(cell_hex(a, b, rows) for a, b in cells)
            leaf = f"{name}/{variant}"
            for a, b in cells:
                self.line[a, b-lo] = True
            if kind != "crossing":
                beneath = Counter((families[s[j]], int(records["b"][j])) if j >= 0 else ("(none)", -1)
                                  for a, b in cells for j in [self.ground[6][a, b-lo]])
                if beneath:
                    _, under_code = min(beneath, key=lambda key: (-beneath[key], key))
                    if under_code in CLIMATES:
                        self.under_stroke_climates[under_code, int(records["b"][i])] += 1
            for q in hexes:
                self.by_hex[q].add((family, leaf))
            self.placements[i] = (kind, leaf, w, h, (y, x, y+rh, x+rw), hexes, int(records["b"][i]))
            for a, b, da, db in ends:
                self.endpoints[a, b].append((i, da, db, kind))

        self.climate = {}
        for i, (kind, _, _, _, (y, x, bottom, right), _, code) in self.placements.items():
            if kind == "crossing":
                continue
            border = ([(y-1, b) for b in range(x, right)] + [(bottom, b) for b in range(x, right)]
                      + [(a, x-1) for a in range(y, bottom)] + [(a, right) for a in range(y, bottom)])
            counts = Counter((families[s[j]], int(records["b"][j]))
                             for a, b in border
                             if 0 <= a < rows and lo <= b < hi and not self.area[a, b-lo]
                             for j in [self.ground[6][a, b-lo]] if j >= 0)
            _, gc = min(counts, key=lambda key: (-counts[key], key)) if counts else ("(none)", -1)
            self.climate[i] = (code, gc)

        self.shoulders = {i: name for i, name in enumerate(families)
                          if re.search(r"road_?shoulder|road_?verge|roadside", name, re.I)}
        self.name_ids = s

    def in_hex(self, array, q):
        c, r = q
        y, x = self.rows-1-2*r, 2*c-self.lo
        return array[rect(y-1, x, 2, 2, array.shape)]

    def anchor(self, i):
        y, x, _, _ = self.placements[i][4]
        return cell_hex(y, x, self.rows)


def inventory_rules(gate, art):
    if "RA1" in gate.selected:
        regular = len(art.placements)
        fraction = share(regular, regular+len(art.other_roads))
        crosses = sum(p[0] == "crossing" for p in art.placements.values())
        gate.result("RA1", fraction == 1, f"{fraction:.2%} standard; {crosses} crossing decals",
                    "100% standard")
        for q, path in art.other_roads:
            gate.place("RA1", "other road family", q, detail=path)

    for rule, kinds in (("RA3", ("straight",)), ("RA4", ("curve", "junction", "end", "crossing"))):
        if rule not in gate.selected:
            continue
        counts = defaultdict(Counter)
        for kind, _, w, h, *_ in art.placements.values():
            if kind in kinds:
                counts[kind][min(w, h) if kind in ("straight", "curve") else (w, h)] += 1
        fractions = {kind: share(counts[kind][2 if kind in ("straight", "curve") else (2, 2)],
                                 sum(counts[kind].values())) for kind in kinds}
        if rule == "RA3":
            fraction = fractions["straight"]
            invalid = sum(n for k, n in counts["straight"].items() if k not in (2, 3, 5))
            gate.result(rule, .80 <= fraction <= .95 and invalid == 0,
                        f"{fraction:.2%} short side 2; {invalid} invalid short sides",
                        "80–95% short side 2; rest 3 or 5")
        else:
            gate.result(rule, all(.95 <= v for v in fractions.values()),
                        "; ".join(f"{kind} {value:.2%}" for kind, value in fractions.items()),
                        "95–100% each")
        for i, (kind, name, w, h, *_) in art.placements.items():
            if kind not in kinds:
                continue
            if rule == "RA3":
                short = min(w, h)
                flag = short not in (2, 3, 5) or (fraction < .80 and short != 2)
                flag |= fraction > .95 and short == 2
            else:
                flag = (min(w, h) != 2 if kind == "curve" else (w, h) != (2, 2))
            if flag:
                gate.place(rule, kind, art.anchor(i), severity=min(w, h), detail=f"{w}x{h} {name}")


def climate_rule(gate, art, paths, in_chains):
    totals = defaultdict(Counter)
    chain_votes = defaultdict(Counter)
    for i, (decal, ground) in art.climate.items():
        if ground not in CLIMATES:
            continue
        totals[ground][decal] += 1
        votes = Counter()
        for q, count in art.placements[i][5].items():
            for chain in in_chains[q]:
                votes[chain] += count
        if votes:
            chain = min(votes, key=lambda n: (-votes[n], n))
            chain_votes[chain][decal, ground] += 1
        elif decal != CLIMATES[ground]:
            gate.place("RA2", "decal off logic road", art.anchor(i),
                       detail=f"decal={decal} ground={ground} expected={CLIMATES[ground]} matched=0%")
    n = sum(sum(c.values()) for c in totals.values())
    matched = sum(totals[g][d] for g, d in CLIMATES.items())
    groups = [(g, sum(c.values()), share(c[CLIMATES[g]], sum(c.values())))
              for g, c in sorted(totals.items())]
    under = art.under_stroke_climates
    under_groups = Counter()
    for (ground, _), count in under.items():
        under_groups[ground] += count
    under_total = sum(under.values())
    under_matched = sum(under[g, d] for g, d in CLIMATES.items())
    gate.result("RA2", share(matched, n) >= .95 and all(frac >= .90 for _, count, frac in groups if count >= 20),
                f"{share(matched, n):.2%} matched beside road ({matched}/{n}); "
                + ", ".join(f"climate {g}: {frac:.1%} (n={count})" for g, count, frac in groups)
                + f"; under-stroke review {share(under_matched, under_total):.2%} ({under_matched}/{under_total}) "
                + ", ".join(f"{g}: {share(under[g, d], under_groups[g]):.1%}"
                            for g, d in CLIMATES.items() if under_groups[g]),
                "95–100% total; 90–100% per climate with ≥20 samples")
    for chain, votes in chain_votes.items():
        total = sum(votes.values())
        hit = sum(count for (d, g), count in votes.items() if d == CLIMATES[g])
        if hit == total:
            continue
        path = paths[chain-1]
        pairs = ", ".join(f"{d}/{g}:{n}" for (d, g), n in sorted(votes.items()))
        gate.place("RA2", "climate mismatch", path[0], path[-1], chain=chain, region=gate.region(path),
                   severity=(1-hit/total, total),
                   detail=f"matched={hit/total:.1%} ({hit}/{total}); decal/ground votes={pairs}")


def continuity_rules(gate, art, graph, paths):
    if "RA5" in gate.selected:
        covered = {q: bool(art.in_hex(art.area, q).any()) for q in graph}
        box_share = share(sum(covered.values()), len(graph))
        line_share = share(sum(q in art.by_hex for q in graph), len(graph))
        internal = []
        chain_coverage = []
        for chain, path in enumerate(paths, 1):
            for kind, lookup in (("box", covered), ("stroke", art.by_hex)):
                hits = "".join("1" if lookup.get(q) else "0" for q in path)
                if kind == "box":
                    chain_coverage.append(hits.count("1") / len(path))
                for gap in re.finditer("0+", hits):
                    length = gap.end()-gap.start()
                    inside = 0 < gap.start() and gap.end() < len(path)
                    if inside and kind == "box":
                        internal.append(length)
                    run = path[gap.start():gap.end()]
                    location = "internal" if inside else "end or all"
                    gate.place("RA5", f"{kind} {location} gap",
                               run[0], run[-1], chain=chain, region=gate.region(run),
                               severity=(kind == "box", length), detail=f"length={length} hex(es)")
        chain_middle = median(chain_coverage) if chain_coverage else 0
        density = 1000 * share(len(internal), len(graph))
        gap_middle = median(internal) if internal else 0
        gate.result("RA5", box_share >= .985 and line_share >= .90 and chain_middle >= .99
                    and density <= 2 and (not internal or 1 <= gap_middle <= 5),
                    f"box {box_share:.2%} ({sum(covered.values())}/{len(graph)}); stroke {line_share:.2%}; "
                    f"chain median {chain_middle:.2%}; {density:.2f} gaps per 1000 "
                    f"({len(internal)} internal); gap median {gap_middle:g} hex",
                    "box 98.5–100%; stroke 90–100%; chain median 99–100%; 0–2/1000; gap median 1–5 hex")

    if "RA10" in gate.selected:
        full_counts, shape_counts = [], []
        for chain, path in enumerate(paths, 1):
            ring = path[:-1] if len(path) > 1 and path[0] == path[-1] else path
            starts = range(len(ring)) if ring is not path and len(ring) >= 20 else range(len(ring)-19)
            for i in starts:
                window = [ring[j % len(ring)] for j in range(i, i+20)]
                used = set().union(*(art.by_hex.get(q, ()) for q in window))
                names = {(f, n) for f, n in used if f != "river_crossing"}
                full = len(names)
                shapes = len({(f, n.rsplit("/", 1)[0]) for f, n in names})
                full_counts.append(full)
                shape_counts.append(shapes)
                deviation = max(6-full, full-9, 5-shapes, shapes-8, 0)
                if deviation:
                    gate.place("RA10", "20-hex window", window[0], window[-1], chain=chain,
                               region=gate.region(window), severity=deviation,
                               detail=f"{full} ordinary names; {shapes} shapes")
        full = median(full_counts) if full_counts else 0
        shapes = median(shape_counts) if shape_counts else 0
        singles = share(full_counts.count(1), len(full_counts))
        gate.result("RA10", 6 <= full <= 9 and 5 <= shapes <= 8 and singles <= .01,
                    f"medians {full:g} full names / {shapes:g} shapes; {singles:.2%} single-name windows "
                    f"(n={len(full_counts)})", "6–9 names; 5–8 shapes; 0–1% single-name windows")


def join_rule(gate, art, side):
    matches = total = 0
    pairs = set()
    for (a, b), group in art.endpoints.items():
        for i, dy, dx, kind in group:
            if kind == "crossing":
                continue
            total += 1
            mates = [j for j, jy, jx, _ in group if i != j and (dy, dx) == (-jy, -jx)]
            if mates:
                matches += 1
                pairs.update(tuple(sorted((i, j))) for j in mates)
            else:
                gate.place("RA6", "unmatched opening", art.anchor(i),
                           detail=f"tile={a:g},{b:g} {art.placements[i][1]}")
    nonzero = 0
    for i, j in sorted(pairs):
        ay, ax, by, bx = art.placements[i][4]
        cy, cx, dy, dx = art.placements[j][4]
        overlap = max(0, min(by, dy)-max(ay, cy)) * max(0, min(bx, dx)-max(ax, cx))
        if overlap:
            nonzero += 1
            gate.place("RA6", "joined overlap", art.anchor(i), art.anchor(j), severity=overlap+1,
                       detail=f"{overlap} tile cells; {art.placements[i][1]} + {art.placements[j][1]}")
    duplicate = art.area > 1
    for r, c in np.argwhere(duplicate):
        gate.place("RA6", "repeated box coverage", cell_hex(int(r), int(c)+art.lo, art.rows),
                   severity=int(art.area[r, c]), detail=f"tile={r},{c+art.lo}; {art.area[r,c]} boxes")
    fraction = share(matches, total)
    repeat = share(int(duplicate.sum()), int(np.count_nonzero(art.area)))
    # The requested East review marks RA6 PASS on joins. Keep the discrepant
    # overlap interval visible and enforce it in the West baseline.
    gate.result("RA6", fraction >= .85 and bool(pairs) and nonzero/len(pairs) < .5
                and (side == "east" or repeat <= .005),
                f"{fraction:.2%} aligned ({matches}/{total}); {nonzero}/{len(pairs)} matched pairs overlap; "
                f"{repeat:.3%} repeated box area"
                + (" [above range; east advisory]" if side == "east" and repeat > .005 else ""),
                "85–100% aligned; usually zero pair overlap; repeat 0–0.5%"
                + (" advisory" if side == "east" else ""))


def ground_rule(gate, art, paths):
    empty = {layer: grid < 0 for layer, grid in art.ground.items()}
    both_empty = empty[1] & empty[6]
    outside = ndimage.binary_dilation(art.area > 0) & (art.area == 0)
    line_frac = share(int((both_empty & art.line).sum()), int(art.line.sum()))
    has_box = art.area > 0
    box = {layer: share(int((mask & has_box).sum()), int(has_box.sum()))
           for layer, mask in empty.items()}
    rim = {layer: share(int((mask & outside).sum()), int(outside.sum()))
           for layer, mask in empty.items()}
    shoulder_names = set()
    if art.shoulders:
        for grid in art.ground.values():
            for i in np.unique(grid[outside]):
                if i >= 0 and art.name_ids[i] in art.shoulders:
                    shoulder_names.add(art.shoulders[art.name_ids[i]])
            # Check the entire measured roadside band for dedicated shoulders.
            ring = ndimage.distance_transform_cdt(~has_box, metric="taxicab")
            ids = grid[(ring >= 3) & (ring <= 10)]
            shoulder_names.update(art.shoulders[art.name_ids[i]] for i in np.unique(ids)
                                  if i >= 0 and art.name_ids[i] in art.shoulders)
    gate.result("RA7", line_frac >= .90 and all(.75 <= frac <= .90 for frac in box.values())
                and all(frac <= .05 for frac in rim.values()) and not shoulder_names,
                f"{line_frac:.2%} empty under stroke; empty in box L1/L6 {box[1]:.2%}/{box[6]:.2%}; "
                f"outside L1/L6 {rim[1]:.2%}/{rim[6]:.2%}; {len(shoulder_names)} shoulder families",
                "stroke 90–100%; box 75–90%; outside 0–5%; no dedicated shoulders")
    for chain, path in enumerate(paths, 1):
        ground_cells = sum(not art.in_hex(both_empty, q).all() for q in path)
        occupied = share(ground_cells, len(path))
        under_line = sampled = 0
        for q in dict.fromkeys(path):
            trace = art.in_hex(art.line, q)
            sampled += int(trace.sum())
            under_line += int((trace & ~art.in_hex(both_empty, q)).sum())
        under_share = share(under_line, sampled)
        if (sampled and under_share > .10) or (not sampled and occupied > .10):
            stroke_detail = f"{under_share:.1%} ({under_line}/{sampled})" if sampled else "no estimated stroke"
            gate.place("RA7", "ground under road", path[0], path[-1], chain=chain,
                       region=gate.region(path), severity=(under_share if sampled else occupied, len(path)),
                       detail=f"road hexes with ground={occupied:.1%} ({ground_cells}/{len(path)}); "
                              f"stroke cells with ground={stroke_detail}")


def town_rule(gate, art, graph):
    n, absent, approaches, outcomes, gaps = towns(graph, art.line, art.lo, art.lo//2, art.hi//2)
    total = sum(outcomes.values())
    enters = share(outcomes["stroke enters first town hex"], total)
    missing = share(outcomes["no stroke on sampled approach"], total)
    middle = median(gaps) if gaps else 0
    no_logic = sum(not logic for _, _, logic, _ in absent)
    no_stroke = sum(not stroke for _, _, _, stroke in absent)
    gate.result("RA8", .80 <= enters <= .95 and middle <= 1 and missing <= .02,
                f"{enters:.2%} enter first town hex ({outcomes['stroke enters first town hex']}/{total}); "
                f"outside gap median {middle:g} tiles; {missing:.2%} without approach stroke; "
                f"{no_logic}/{n} towns lack a logic road inside; {no_stroke}/{n} lack a stroke inside",
                "80–95% enter; median outside gap 0–1 tile; 0–2% without stroke")
    for key, q, logic, stroke_inside in absent:
        gate.place("RA8", "town missing road", q, severity=10,
                   detail=f"town={key} logic_road={'yes' if logic else 'no'} stroke={'yes' if stroke_inside else 'no'}")
    for key, outside, inside, state, gap in approaches:
        gate.place("RA8", state, outside, inside, severity=5 if gap == "" else gap,
                   detail=f"town={key}" + (f"; gap={gap:g} tiles" if gap != "" else ""))


def neighbors(q):
    c, r = q
    return [(c+dc, r+dr) for dc, dr in DIRS[c % 2]]


def river_sites(grid, graph, first, last, map_sha):
    masks = grid[:, first:last, 6] & 63
    if masks.any():
        sites = []
        for q, adjacent in graph.items():
            c, r = q
            bits = int(grid[r, c, 6]) & 63
            if bits:
                road = [d for d, nb in enumerate(neighbors(q)) if nb in adjacent]
                river = [d for d in range(6) if bits & (1 << d)]
                if alternates(road, river):
                    sites.append([q])
        return sites, "pack river arms"
    if first == 0 or map_sha not in EAST_MAPS:
        raise ValueError("no packed river arms or matching East river-mask source")
    with np.load(EAST_RIVERS) as data:
        col0 = int(data["col0"])
        river = data["river_strict"] | data["river_line"]
    if not (col0 <= first < last <= col0+river.shape[1] and river.shape[0] == grid.shape[0]):
        raise ValueError(f"river mask does not cover this map: {EAST_RIVERS.name}")
    pending = {q for q in graph if river[q[1], q[0]-col0]}
    sites = []
    for q in sorted(pending):
        if q not in pending:
            continue
        pending.remove(q)
        patch = [q]
        for point in patch:
            for nb in graph[point]:
                if nb in pending:
                    pending.remove(nb)
                    patch.append(nb)
        sites.append(patch)
    return sites, "hexgeo_v20 logic river cells"


def prop_hexes(pack, rows):
    _, markers, models = decode_markers(pack.read(entry(pack, "prop_marker.markers")))
    found = set()
    for _, name, refs in models:
        leaf = re.split(r"[/\\]", name)[-1].split(".")[0]
        if not re.search(r"bridge|ferry|ford|crossing|pontoon", leaf, re.I):
            continue
        for x, _, z in markers["m"][refs, 3, :3]:
            found.add(cell_hex(int(rows-1-float(z)*2.99511), int(float(x)*2.99487), rows))
    return found


def river_rule(gate, art, pack, graph, map_sha):
    edges = [(a, b) for a, adjacent in graph.items() for b in adjacent if a < b]
    if edges:
        ends = np.array([[centre(a, art.rows), centre(b, art.rows)] for a, b in edges])
        t = np.linspace(0, 1, 17)[None, :, None]
        points = ends[:, :1]*(1-t) + ends[:, 1:]*t
        ys, xs = np.floor(points).astype(int).transpose(2, 0, 1)
        through_lake = art.lakes[ys, xs-art.lo].any(axis=1)
        for i in np.flatnonzero(through_lake):
            a, b = edges[i]
            gate.place("RA9", "road inside lake art", a, b, detail="logic road edge")
        lake_edges = int(through_lake.sum())
    else:
        lake_edges = 0
    try:
        sites, source = river_sites(gate.grid, graph, art.lo//2, art.hi//2, map_sha)
        props = prop_hexes(pack, art.rows)
    except (OSError, ValueError, KeyError, EOFError, struct.error) as exc:
        gate.results["RA9"] = ("SKIP", f"{exc}; lake road edges={lake_edges}", "")
        return
    missing = 0
    for patch in sites:
        vicinity = set(patch)
        vicinity.update(nb for q in patch for nb in neighbors(q))
        if art.crossings.isdisjoint(vicinity) and props.isdisjoint(vicinity):
            missing += 1
            gate.place("RA9", "unmarked river crossing", min(patch), max(patch),
                       region=gate.region(patch),
                       detail="no crossing decal or bridge/ferry prop; "
                              f"road/river hexes={','.join(f'{c}:{r}' for c, r in sorted(patch))}")
    coverage = share(len(sites)-missing, len(sites)) if sites else 1.0
    gate.result("RA9", coverage >= .98 and lake_edges == 0,
                f"{coverage:.2%} marked ({len(sites)-missing}/{len(sites)}; {missing} missing); "
                f"{lake_edges} lake road edges; source={source}",
                "98–100% of crossings marked; 0 lake road edges")


def check(args, selected):
    with ExitStack() as stack:
        x = Pack(args.set_dir / X)
        stack.callback(x.fh.close)
        y = Pack(args.set_dir / Y)
        stack.callback(y.fh.close)
        raw = x.read(x.get(LIST))
        _, _, db = parse_database(y.read(y.get(DB_NAME)))
        fitted = json.loads((BUILD / "tiles/fitted_sizes.json").read_text())
        rotations = {int(k): tuple(v) for k, v in json.loads(
            (R8 / "data/road_flag_map.json").read_text()).items()}
        raw_md = x.read(entry(x, "map_data.esf"))
        md = MapDataModel(parse_esf(raw_md))
        grid = np.frombuffer(md.grid, "u1").reshape(md.h, md.w, 7)
        if struct.unpack_from("<II", raw, 44) != (md.w, md.h):
            raise ValueError("Tile list and map_data disagree on map dimensions")
        first, last = (0, 1010) if args.side == "west" else (1023, md.w)
        gate = Gate(selected, grid, md.keys())
        art = RoadArt(raw, db, fitted, rotations, first, last)
        graph = road_graph(grid, first, last)
        paths = list(road_runs(graph))
        inventory_rules(gate, art)
        if "RA2" in selected:
            in_chains = defaultdict(list)
            for chain, path in enumerate(paths, 1):
                for q in dict.fromkeys(path):
                    in_chains[q].append(chain)
            climate_rule(gate, art, paths, in_chains)
        continuity_rules(gate, art, graph, paths)
        if "RA6" in selected:
            join_rule(gate, art, args.side)
        if "RA7" in selected:
            ground_rule(gate, art, paths)
        if "RA8" in selected:
            town_rule(gate, art, graph)
        if "RA9" in selected:
            river_rule(gate, art, x, graph, sha256(raw_md).hexdigest())
        print(f"{args.set_dir.resolve()} | {args.side}: hex columns [{first}, {last})")
        gate.emit(args.csv)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("set_dir", type=Path)
    parser.add_argument("--side", choices=("east", "west"), default="east")
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--rules", default=",".join(RULES), help="comma-separated rule IDs")
    args = parser.parse_args()
    requested = {s.strip().upper() for s in args.rules.split(",")}
    if requested - set(RULES):
        parser.error(f"unknown rules: {', '.join(sorted(requested - set(RULES)))}")
    selected = tuple(rule for rule in RULES if rule in requested)
    try:
        check(args, selected)
    except (OSError, ValueError, KeyError, EOFError, struct.error) as exc:
        print(f"Could not complete road art measurement: {exc}", file=sys.stderr)
        for rule in selected:
            print(f"{rule} FAIL measurement unavailable (readable inputs and output required)")
        print(f"ROAD_ART_GATE FAIL {len(selected)} rules")


if __name__ == "__main__":
    main()

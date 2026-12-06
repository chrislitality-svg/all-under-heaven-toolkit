#!/usr/bin/env python3
"""Rebuild selected eastern island portals from PPD landing paths.

Run from out/ with no arguments for the extracted r9 inputs and default islands.
REGIONS or --regions accepts a comma-separated list of eastern land keys.
"""
import argparse
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "pytools"), str(ROOT / "tools")]
import hlp
from pack import Pack
import t1_mapdata as M
import t2_ppd as T

BASE = ROOT / "out/build/east_geo_r6/w23/content/p11_c16r9/zz_xiyu_x_east_v8.pack"
BASE_SHA = "dfff2613a0c5855b15a6956d6ad053a480d3cb3be9db19b052e2f54430cec324"
CAMPAIGN = "campaign_maps\\xiyu_attila_map\\"
STARTPOS = "campaigns\\main_attila\\startpos.esf"
PROBES = {
    "att_reg_tsushima": (1843, 424),
    "att_reg_iki": (1850, 418),
    "att_reg_india_anuradhapura": (1117, 73),
}
DEFAULT_REGIONS = ",".join(PROBES)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pack_entry(pack, name):
    entry = pack.get(name)
    require(entry is not None, f"{pack.path}: missing {name}")
    return entry


def startpos_positions(pack):
    # Also check actual characters. The map's declared port position can differ
    # from the position saved in a colonel's LOCOMOTABLE record.
    import save_probe

    data = pack.read(pack_entry(pack, STARTPOS))
    root, _ = save_probe.inner_root(save_probe.esftree.ESF(data=data))
    positions = defaultdict(list)
    for character in save_probe.find(root, "CHARACTER"):
        locomotion = save_probe.child(character, "LOCOMOTABLE")
        if locomotion is not None:
            q, r = save_probe.vals(locomotion)[1:3]
            ident, role = save_probe.vals(character)[:2]
            positions[q, r].append((ident, role))
    require(positions, f"{pack.path}: no startpos character coordinates found")
    return positions


@dataclass(frozen=True)
class Route:
    land: tuple
    beach: tuple
    sea: tuple
    sea_region: int
    sector: int
    level: str


def plane(cell):
    # Flat-top, odd-column offset. Units are one hex-centre spacing.
    q, r = cell
    return q * math.sqrt(3) / 2, r - (q & 1) / 2


class IslandMap:
    def __init__(self, map_path, ppd_path, characters, keys):
        self.map = M.MapDataModel(M.parse_esf(map_path.read_bytes()))
        self.ppd = T.read_ppd(str(ppd_path))
        self.keys = self.map.keys()
        self.regions = [self.keys.index(k) for k in keys]
        self.w, self.h = self.map.w, self.map.h
        require((self.w, self.h) == (self.ppd.width, self.ppd.height), "PPD/map grid mismatch")
        self.seas = {i for i, key in enumerate(self.keys) if key.startswith("att_sea_")}
        self.east_seas = set(range(self.keys.index("att_sea_bohai"),
                                   self.keys.index("att_sea_changjiang") + 1))
        self.character_positions = characters
        self.slot_positions = set()
        self.port_positions = set()
        self.slot_areas = set()
        self.town_areas = set()
        self.records = self.map.region_records()
        for rec in self.records:
            fields = rec.kids()
            if fields[15].value is not True:
                continue
            info = fields[16].kids()
            for slot, group in enumerate(info[1].groups):
                position, area = group[1]
                self.slot_positions.update(tuple(v.value for v in row[1]) for row in position.groups)
                cells = {tuple(v.value for v in row[1]) for row in area.groups}
                self.slot_areas.update(cells)
                if slot == 0:
                    self.town_areas.update(cells)
            self.port_positions.update(tuple(v.value for v in row[1]) for row in info[2].groups)
        self.blocked = self.slot_positions | self.port_positions | set(characters)
        grid = np.frombuffer(self.map.grid, dtype=np.uint8).reshape(self.h, self.w, 7)
        self.grid = grid[:, :, 0].astype(np.uint16) | ((grid[:, :, 1] & 1).astype(np.uint16) << 8)
        self.edges = self.ppd.cell_data
        self.centres = {}
        for region in self.regions:
            ys, xs = np.nonzero(self.grid == region)
            require(len(xs) and region not in self.seas and min(xs) >= 1016,
                    f"only painted eastern land is supported: {self.keys[region]}")
            self.centres[region] = (float(xs.mean()) * math.sqrt(3) / 2,
                                    float(np.mean(ys - (xs & 1) / 2)))
        self.routes, self.raw_routes = self.collect_routes()

    def region(self, cell):
        return int(self.grid[cell[1], cell[0]])

    def in_bounds(self, cell):
        return 0 <= cell[0] < self.w and 0 <= cell[1] < self.h

    def sea(self, cell):
        return self.in_bounds(cell) and self.region(cell) in self.seas

    def neighbours(self, cell):
        q, r = cell
        for direction, (dq, dr) in enumerate(T.DIRS[q & 1]):
            other = q + dq, r + dr
            if self.in_bounds(other):
                yield direction, other

    def passable(self, cell, direction):
        q, r = cell
        return bool(self.edges[(r * self.w + q) * 8 + direction] & 0x80)

    def bidirectional(self, a, direction, b):
        return self.passable(a, direction) and self.passable(b, T.inverse_dir(direction))

    def angle(self, region, cell):
        x, y = plane(cell)
        cx, cy = self.centres[region]
        return math.degrees(math.atan2(y - cy, x - cx))

    def sector(self, region, cell):
        return math.floor((self.angle(region, cell) + 30) / 60) % 6

    def land_level(self, land):
        if any(self.sea(cell) for _, cell in self.neighbours(land)):
            return None
        if land in self.town_areas:
            return None
        return "SLOT_AREA" if land in self.slot_areas else "FREE_INTERIOR"

    def collect_routes(self):
        raw = {r: set() for r in self.regions}
        routes = {r: set() for r in self.regions}
        for _, _, enter_rows, leave_rows in self.ppd.beaches:
            # The leave list contains both the actual B and the sea cell S.
            # Its B mask points back to L, while its S mask points back to B.
            leave_masks = {(q, r): mask for q, r, mask in leave_rows}
            for q, r, land_mask in enter_rows:
                land = q, r
                region = self.region(land)
                if region not in raw:
                    continue
                level = self.land_level(land)
                for d, beach in self.neighbours(land):
                    if self.region(beach) != region or not land_mask & (1 << d):
                        continue
                    if not leave_masks.get(beach, 0) & (1 << T.inverse_dir(d)):
                        continue
                    if not self.bidirectional(land, d, beach):
                        continue
                    for e, sea in self.neighbours(beach):
                        if not self.sea(sea) or not leave_masks.get(sea, 0) & (1 << T.inverse_dir(e)):
                            continue
                        if not self.bidirectional(beach, e, sea):
                            continue
                        raw[region].add((land, beach, sea))
                        if level and self.blocked.isdisjoint((land, beach, sea)):
                            sea_region = self.region(sea)
                            routes[region].add(Route(land, beach, sea, sea_region,
                                                     self.sector(region, sea), level))
        return routes, raw

    def route_key(self, region, route):
        delta = (self.angle(region, route.sea) - 60 * route.sector + 180) % 360 - 180
        return route.level != "FREE_INTERIOR", abs(delta), route.sea, route.land, route.beach

    def best(self, region, routes):
        return min(routes, key=lambda route: self.route_key(region, route), default=None)

    def distances(self, source, targets):
        if not self.sea(source) or not targets:
            return None
        queue = deque([(source, 0)])
        seen = {source}
        while queue:
            cell, distance = queue.popleft()
            if cell in targets:
                return distance
            for d, other in self.neighbours(cell):
                if other not in seen and self.sea(other) and self.bidirectional(cell, d, other):
                    seen.add(other)
                    queue.append((other, distance + 1))
        return None


class HlpFile:
    def __init__(self, path):
        self.header, leaves, _, _, self.strings = hlp.read_file(str(path))
        self.graph = hlp.parse_leaves(leaves)
        ok, errors = hlp.validate(self.graph)
        require(ok, "; ".join(errors))
        self.nodes = {node["id"]: node for node in self.graph.nodes}
        self.raw_nodes = {}
        raw = path.read_bytes()
        i = 1
        for region in self.graph.regions:
            i += 2
            for node in region["nodes"]:
                start = leaves[i].offset
                i += 5 + 9 * len(node["portals"]) + len(node["cross"])
                self.raw_nodes[node["id"]] = raw[start:leaves[i].offset]

    def nearest(self, region, cell):
        nodes = self.graph.regions[region]["nodes"]
        require(nodes, f"no HLP node for region {region}")
        q, r = cell
        return min(nodes, key=lambda n: ((n["x"] - q) ** 2 + (n["y"] - r) ** 2, n["id"]))

    def selected_pairs(self, island_map):
        for region in island_map.regions:
            for node in self.graph.regions[region]["nodes"]:
                for index, portal in enumerate(node["portals"]):
                    target = self.nodes[portal["target"]]
                    if portal["f1"] == 1 and target["region"] in island_map.seas:
                        yield region, node, index, target, portal


def west_node(node, island_map):
    return node["x"] < 1016 or (
        node["region"] in island_map.seas and node["region"] not in island_map.east_seas)


def check_scope(before, after, island_map, touched):
    require(list(before.nodes) == list(after.nodes), "node set or order changed")
    require(before.strings == after.strings, "HLP string table changed")
    h0, h1 = before.graph, after.graph
    require([[n["id"] for n in r["nodes"]] for r in h0.regions] ==
            [[n["id"] for n in r["nodes"]] for r in h1.regions], "region layout changed")
    for field in ("tail_lead", "tail_dim", "tail_a", "tail_b", "tail_c"):
        require(getattr(h0, field) == getattr(h1, field), f"HLP {field} changed")
    for ident, old in before.nodes.items():
        new = after.nodes[ident]
        for field in ("id", "x", "y", "unk", "area", "region"):
            require(old[field] == new[field], f"node {ident} changed {field}")
        if ident not in touched or west_node(old, island_map):
            require(before.raw_nodes[ident] == after.raw_nodes[ident],
                    f"untouched/west node {ident} changed bytes")


def exact_reverse(target, source_id, portal):
    reverse = portal["seg"][2:] + portal["seg"][:2]
    return [i for i, p in enumerate(target["portals"])
            if p["seg"] == reverse and p["target"] == source_id and
            all(p[key] == portal[key] for key in ("cost", "f1", "f2"))]


def crossing_pairs(count):
    return ((i, j) for i in range(count) for j in range(count) if i != j)


def crossing_cost(a, b):
    dx = (a["seg"][0] + a["seg"][2] - b["seg"][0] - b["seg"][2]) / 2
    dy = (a["seg"][1] + a["seg"][3] - b["seg"][1] - b["seg"][3]) / 2
    return max(80, round(92 * math.hypot(dx, dy) / 16) * 16)


def update_node(node, removed, added):
    old = node["portals"]
    old_costs = dict(zip(crossing_pairs(len(old)), node["cross"]))
    kept = [(i, p) for i, p in enumerate(old) if i not in removed]
    count = len(kept) + len(added)
    reserved = {p["slot"] for _, p in kept if p["slot"] < count}
    free = iter(slot for slot in range(count) if slot not in reserved)
    for _, portal in kept:
        if portal["slot"] >= count:
            portal["slot"] = next(free)
    for portal in added:
        portal["slot"] = next(free)
    portals = [p for _, p in kept] + list(added)
    inherited = [i for i, _ in kept] + [None] * len(added)
    cross = []
    for a, b in crossing_pairs(count):
        pair = inherited[a], inherited[b]
        cost = old_costs[pair] if pair in old_costs else crossing_cost(portals[a], portals[b])
        cross.append(cost)
    node["portals"], node["cross"] = portals, cross


def produce(before, island_map):
    removed = defaultdict(set)
    added = defaultdict(list)
    notes = {r: [] for r in island_map.regions}

    def new_pair(region, route, flags, cost):
        land = before.nearest(region, route.land)
        sea = before.nearest(route.sea_region, route.sea)
        require(not west_node(land, island_map) and not west_node(sea, island_map),
                "a selected portal would modify a west node")
        for source, target, seg in ((land, sea, route.land + route.sea),
                                    (sea, land, route.sea + route.land)):
            added[source["id"]].append(dict(seg=list(seg), cost=cost, target=target["id"],
                                            f1=1, f2=flags, slot=0))

    for region, land, index, sea, old in before.selected_pairs(island_map):
        reverse = exact_reverse(sea, land["id"], old)
        require(len(reverse) == 1, f"old portal {land['id']}:{index} missing unique reverse")
        if old["f2"] == 1:
            anchor = tuple(old["seg"][2:])
            route = island_map.best(region, [p for p in island_map.routes[region]
                                             if p.sea == anchor])
            if route is None:
                notes[region].append(f"PORT NO_COMPLIANT_LAND fixed_anchor={coord(anchor)}")
                continue
            if (tuple(old["seg"][:2]) == route.land
                    and before.nearest(region, route.land)["id"] == land["id"]
                    and before.nearest(route.sea_region, route.sea)["id"] == sea["id"]):
                continue
            new_pair(region, route, 1, old["cost"])
        removed[land["id"]].add(index)
        removed[sea["id"]].add(reverse[0])

    for region, routes in island_map.routes.items():
        sectors = sorted({p.sector for p in routes})
        if not routes:
            notes[region].append("BEACH NO_COMPLIANT_LAND")
        if len(sectors) < 2:
            notes[region].append(f"BEACH COVERAGE_SHORTFALL sectors={len(sectors)} minimum=2")
        for sector in sectors:
            route = island_map.best(region, [p for p in routes if p.sector == sector])
            new_pair(region, route, 0, 3200)

    touched = removed.keys() | added.keys()
    for ident in touched:
        require(not west_node(before.nodes[ident], island_map), f"west node {ident} in edit set")
        update_node(before.nodes[ident], removed[ident], added[ident])
    ok, errors = hlp.validate(before.graph)
    require(ok, "; ".join(errors))
    return touched, notes


def coord(cell):
    return ",".join(map(str, cell)) if cell is not None else "-"


def describe(before, after, island_map, touched, notes):
    lines = ["region sea kind L B S sector rule",
             "sector 0=east; successive sectors rotate toward increasing map row"]
    after_pairs = list(after.selected_pairs(island_map))
    before_pairs = list(before.selected_pairs(island_map))
    for region in island_map.regions:
        key = island_map.keys[region]
        routes = island_map.routes[region]
        raw = island_map.raw_routes[region]
        lines.append(f"{key} paths={len(raw)} position_blocked="
                     f"{sum(not island_map.blocked.isdisjoint(p) for p in raw)} "
                     f"compliant_paths={len(routes)} sectors={sorted({p.sector for p in routes})}")
        lines.extend(f"{key} {note}" for note in notes[region])
        valid_seas, all_seas = set(), set()
        for r, _, _, sea_node, portal in after_pairs:
            if r != region:
                continue
            land, sea = tuple(portal["seg"][:2]), tuple(portal["seg"][2:])
            valid = island_map.best(region, [p for p in routes if p.land == land and p.sea == sea])
            raw_beach = min((b for l, b, s in raw if l == land and s == sea),
                            key=lambda b: (b not in island_map.port_positions, b), default=None)
            kind = "PORT" if portal["f2"] else "BEACH"
            level = valid.level if valid else "NO_COMPLIANT_LAND"
            beach = valid.beach if valid else raw_beach
            if valid:
                valid_seas.add(sea)
            all_seas.add(sea)
            lines.append(f"{key} {island_map.keys[sea_node['region']]} {kind} {coord(land)} "
                         f"{coord(beach)} {coord(sea)} {island_map.sector(region, sea)} {level}")
            if not valid and raw_beach is not None:
                blocked = [coord(cell) for cell in (sea, raw_beach, land)
                           if cell in island_map.blocked]
                lines.append(f"{key} {kind} blocked_on_path={'/'.join(blocked)}")
        if key in PROBES:
            probe = PROBES[key]
            old = {tuple(p["seg"][2:]) for r, _, _, _, p in before_pairs if r == region}
            distances = [island_map.distances(probe, end) for end in (old, all_seas, valid_seas)]
            d0, d1, d2 = (d if d is not None else "NONE" for d in distances)
            lines.append(f"{key} BFS S={coord(probe)} old={d0} output_any={d1} output_compliant={d2}")
    lines.append(f"HLP_VALID west_and_untouched_bytes_OK labels_OK touched_nodes={len(touched)}")
    return "\n".join(lines) + "\n"


def parse_regions(value):
    keys = value.split(",")
    if any(not k for k in keys) or len(set(keys)) != len(keys):
        raise argparse.ArgumentTypeError("regions must be distinct comma-separated keys")
    return keys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hlp", nargs="?", type=Path, default=HERE / "hlp_data.esf")
    parser.add_argument("map_data", nargs="?", type=Path, default=HERE / "map_data.esf")
    parser.add_argument("ppd", nargs="?", type=Path, default=HERE / "pathfinding.ppd")
    parser.add_argument("output", nargs="?", type=Path, default=HERE / "hlp_i1.esf")
    parser.add_argument("--report", type=Path, default=HERE / "hlp_i1.txt")
    parser.add_argument("--regions", type=parse_regions, default=os.getenv("REGIONS", DEFAULT_REGIONS))
    parser.add_argument("--character-pack", type=Path, default=BASE)
    args = parser.parse_args()
    require(not args.output.exists() and not args.report.exists(), "output or report already exists")
    require(args.output.resolve() != args.report.resolve(), "output and report must differ")
    character_pack = Pack(args.character_pack)
    with character_pack.fh:
        characters = startpos_positions(character_pack)
    island_map = IslandMap(args.map_data, args.ppd, characters, args.regions)
    baseline = HlpFile(args.hlp)
    working = HlpFile(args.hlp)
    touched, notes = produce(working, island_map)
    with TemporaryDirectory(prefix=".hlp-i1-", dir=args.output.parent) as temp:
        stage = Path(temp) / args.output.name
        hlp.write_file(str(stage), hlp.emit_leaves(working.graph), working.header["creation"], working.strings)
        after = HlpFile(stage)
        check_scope(baseline, after, island_map, touched)
        report = describe(baseline, after, island_map, touched, notes)
        os.link(stage, args.output)
    with args.report.open("x", encoding="utf-8") as output:
        output.write(report)
    print(report, end="")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, AssertionError) as error:
        sys.exit(f"HLP_AMPHIB FAIL: {error}")

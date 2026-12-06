#!/usr/bin/env python3
"""Calibrate a read-only mountain appearance check on retail Attila."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from itertools import product
from hashlib import file_digest
import json
from pathlib import Path
import struct
import sys

OUT = Path(__file__).resolve().parent
MT0 = OUT.parents[1] / "mt0_baseline" / "out"
sys.dont_write_bytecode = True
sys.path.insert(0, str(MT0))

import numpy as np
from scipy import ndimage as ndi
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from mt_lib import BASE, ROOT, Campaign, Packs, base_paths, stock_paths, tile_family, tile_shape
from t1_mapdata import MapDataModel, parse_esf
from t2_ppd import DIRS, PPD_MAGIC, PPD_VERSION, HT_IMPASSABLE, MapHexFile

sys.path.insert(0, str(ROOT / "s0/tools"))
from maphex import MapHex

# Same complete, inclusive boxes as mt0. Rows are retail rows, counted from the south.
REFERENCE_BOXES = {
    "caucasus": (675, 747, 388, 428),
    "alps": (261, 345, 443, 498),
    "thrace": (461, 512, 372, 398),
    "pannonia": (406, 449, 430, 458),
}
DISTANCES = (1, 2, 3, 4, 6, 8, 12)
WINDOWS = (13, 25, 37)
SLOPES = ("edge_max", "edge_median", "inside_median")
LIMIT = 0.05
PAD = max(max(WINDOWS) // 2, max(DISTANCES)) + 2
PASSABLE_DRY_KINDS = (0, 3, 4, 7)
WATER = {"sea", "water29", "lake09"}
FIT = ROOT / "out/build/east_geo_r6/tiles/fitted_sizes.json"
STOCK_HEX = ROOT / "s0/template_map.hex"
EAST_HEX_METADATA = OUT.parents[1] / "playercheck1128/japan_passages/out/ppdsrc_v18.hex"
NON_MOUNTAIN_TYPES = {
    "dense_forest": "forest",
    "jungle": "forest",
    "marsh": "wetland",
    "swamp": "wetland",
    "river": "river",
}
RELATIVE_SPEC = dict(valley_window=13, slope="edge_median", slope_scale=220,
                     blend="sum", art_type="rock", art_weight=1.5, distance=12,
                     cutoff=2.2809715270996094)
RATE_FIELDS = ("blocked_low_pct", "walk_high_pct")


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def ppd_types(campaign, width, height):
    pack, entry = campaign.packs.entry(campaign.map + "pathfinding.ppd")
    stream = pack.fh
    stream.seek(entry["offset"])
    magic, version, names = struct.unpack("<QIi", stream.read(16))
    if (magic, version) != (PPD_MAGIC, PPD_VERSION) or not 0 <= names <= 512:
        raise ValueError("Unexpected pathfinding header")
    for _ in range(names):
        length, = struct.unpack("<i", stream.read(4))
        if not 0 <= length <= 1024:
            raise ValueError("Unexpected pathfinding region key length")
        stream.seek(length, 1)
    dimensions = struct.unpack("<HH", stream.read(4))
    if dimensions != (width, height) or stream.tell() + width * height * 8 > entry["offset"] + entry["size"]:
        raise ValueError("Pathfinding grid size mismatch")
    cells = np.memmap(pack.path, "u1", "r", stream.tell(), (height, width, 8))
    return cells[:, :, 7] >> 4


class Map:
    def __init__(self, campaign, *, fixed_scope=False):
        self.campaign = campaign
        self.height = campaign.height()
        self.surface = campaign.surface()
        tiles = campaign.tiles()
        self.tile_width, self.tile_height, self.width, self.rows = tiles.dimensions
        sizes = json.loads(FIT.read_text())
        terms = tuple(tile_family(name) for name in tiles.names)
        sizes = np.asarray([sizes.get(name) or max(tile_shape(name)) for name in tiles.names])
        water_name = np.asarray([family in WATER for family in terms])
        rock_name = np.asarray([family.endswith("_mountains") for family in terms])
        cliff_name = np.asarray([family.startswith("cliff") for family in terms])
        swamp_name = np.asarray([family.startswith(("swamp", "marsh", "bog")) for family in terms])
        records = tiles.records
        idx = records["s"]
        self.tiles = {}
        for label, mask in (
            ("water", (records["a"] == 1) & water_name[idx]),
            ("rock", (records["a"] == 7) & rock_name[idx]),
            ("cliff", (records["a"] == 7) & cliff_name[idx]),
            ("swamp", np.isin(records["a"], (1, 6, 7)) & swamp_name[idx]),
        ):
            positions = records["pos"][mask]
            self.tiles[label] = (positions >> 16, positions & 65535, sizes[idx[mask]])
        if fixed_scope:
            return
        model = MapDataModel(parse_esf(campaign.packs.read(campaign.map + "map_data.esf")))
        if (model.w, model.h) != (self.width, self.rows):
            raise ValueError("Region grid size mismatch")
        grid = np.frombuffer(model.grid, np.uint8).reshape(self.rows, self.width, 7)
        self.regions = grid[:, :, 0].astype("u2") + 256 * (grid[:, :, 1] & 1).astype("u2")
        self.ground_ids = grid[:, :, 2]
        self.region_keys = model.keys()
        self.playable_keys = np.asarray([
            key.startswith("att_reg_") and "terra_incognita" not in key
            for key in self.region_keys
        ] + [False] * (512 - len(self.region_keys)))
        self.types = ppd_types(campaign, self.width, self.rows)
        self.ground_reason = self.source_blocked = None
        self.reason_labels = {}

    def read_terrain_causes(self, logic_hex, *, mountain_only=False):
        source = MapHexFile(str(logic_hex))
        if (source.width, source.height) != (self.width, self.rows) or source.game != b"attila":
            raise ValueError("Source map grid or game differs from the pack")
        reasons = tuple(NON_MOUNTAIN_TYPES.get(key, "") for key in source.land_ground_types)
        self.ground_reason = np.empty((self.rows, self.width), dtype="u1")
        self.source_blocked = np.empty_like(self.ground_reason, dtype=bool)
        if mountain_only:
            mountain_index = source.land_ground_types.index("mountain")
            self.source_mountains = np.empty_like(self.source_blocked)
        codes = {cause: i + 1 for i, cause in enumerate(("forest", "wetland", "river", "coastal_cliff"))}
        ground = [codes.get(cause, 0) for cause in reasons]
        for cell in source.hexes:
            r, c = divmod(cell.index, self.width)
            self.source_blocked[r, c] = not cell.is_passable or cell.is_cliff
            k = cell.ground_type_index
            if mountain_only:
                self.source_mountains[r, c] = k == mountain_index
            if cell.is_cliff and cell.is_passable:
                self.ground_reason[r, c] = codes["coastal_cliff"]
            else:
                self.ground_reason[r, c] = ground[k] if 0 <= k < len(ground) else 0
        self.reason_labels = codes

    def read_release_causes(self, metadata_path):
        """Use the release's grid. Reuse old cliff flags only on exact matching land cells."""
        metadata = MapHex(metadata_path)
        if (metadata.width, metadata.height, metadata.game) != (self.width, self.rows, "attila"):
            raise ValueError("Ground metadata grid or game differs from release")
        names = metadata.land_ground
        if names != MapHex(STOCK_HEX).land_ground:
            raise ValueError("Release ground metadata uses an unexpected ground dictionary")
        self.reason_labels = {name: i + 1 for i, name in enumerate(("forest", "wetland", "river", "coastal_cliff"))}
        code = np.zeros(256, dtype="u1")
        for i, name in enumerate(names):
            code[i] = self.reason_labels.get(NON_MOUNTAIN_TYPES.get(name), 0)
        self.ground_reason = code[self.ground_ids]
        records = np.frombuffer(metadata._d, np.uint8, metadata.capacity * 16, metadata._hs).reshape(
            self.rows, self.width, 16)
        edge = ((records[:, :, 0] & 3) == 3) & ((records[:, :, 2] & 8) == 0)
        r, c = np.nonzero(edge & (self.types == HT_IMPASSABLE))
        flags = records[r, c]
        region = ((flags[:, 1].astype("u2") << 5) | (flags[:, 0] >> 3)) - 1
        ground = ((flags[:, 6] & 7) * 16 + (flags[:, 5] >> 4)) - 1
        matches = (region == self.regions[r, c]) & (ground == self.ground_ids[r, c])
        self.ground_reason[r[matches], c[matches]] = self.reason_labels["coastal_cliff"]

    def coverage(self, labels, ty, tx):
        y0, y1 = max(0, ty.min() - 2), min(self.tile_height, ty.max() + 3)
        x0, x1 = max(0, tx.min() - 2), min(self.tile_width, tx.max() + 3)
        result = np.zeros((y1 - y0, x1 - x0), dtype=bool)
        for label in labels:
            rs, cs, sizes = self.tiles[label]
            selected = (rs < y1) & (cs < x1) & (rs + sizes > y0) & (cs + sizes > x0)
            for r, c, size in zip(rs[selected], cs[selected], sizes[selected], strict=True):
                result[max(0, r - y0):r + size - y0, max(0, c - x0):c + size - x0] = True
        ty, tx = ty - y0, tx - x0
        if labels == ("water",):
            return ndi.maximum_filter(result, size=3)[np.ix_(ty, tx)]
        share = np.zeros((ty.size, tx.size), dtype="f4")
        for dy, dx in product((-1, 0), repeat=2):
            share += 0.25 * result[np.ix_(ty + dy, tx + dx)]
        return share


def neighbor_views(shape, column_start):
    """Matching center and adjacent slices of the two column parities."""
    rows, cols = shape
    for parity, directions in enumerate(DIRS):
        first = (parity - column_start) % 2
        for dc, dr in directions:
            start = first + 2 * (first + dc < 0)
            stop = min(cols, cols - dc)
            center = (slice(max(0, -dr), min(rows, rows - dr)), slice(start, stop, 2))
            other = (slice(max(0, dr), min(rows, rows + dr)), slice(start + dc, stop + dc, 2))
            yield center, other


def walk_distance(walk, dry_land, column_start):
    inside = reached = walk.copy()
    steps = np.full(walk.shape, 255, dtype="u1")
    steps[walk] = 0
    links = tuple(neighbor_views(walk.shape, column_start))
    for step in range(1, max(DISTANCES) + 1):
        frontier = np.zeros_like(reached)
        for center, other in links:
            frontier[center] |= inside[other]
        frontier &= dry_land & ~reached
        if not frontier.any():
            break
        steps[frontier] = step
        reached = reached | frontier
        inside = frontier
    return steps


def edge_slopes(height, dry_land, column_start):
    values = np.full((6, *height.shape), np.nan, dtype="f4")
    for i, (center, other) in enumerate(neighbor_views(height.shape, column_start)):
        directions, direction = divmod(i, 6)
        dc, dr = DIRS[directions][direction]
        slope = np.abs(height[center] - height[other]) / (8 * np.hypot(dc, dr))
        values[direction][center] = np.where(dry_land[center] & dry_land[other], slope, np.nan)
    # Sorting puts unused directions at the end. When none exist, use zero.
    values.sort(axis=0)
    count = np.count_nonzero(np.isfinite(values), axis=0)
    high = np.take_along_axis(values, np.maximum(0, count - 1)[None, ...], axis=0)[0]
    small = np.take_along_axis(values, np.maximum(0, (count - 1) // 2)[None, ...], axis=0)[0]
    large = np.take_along_axis(values, (count // 2)[None, ...], axis=0)[0]
    return np.nan_to_num(high), np.nan_to_num((small + large) / 2)


def local_floor(height, walk, size):
    """Approximate the local 20th percentile of walkable heights in 256-unit bands."""
    floor = np.full(height.shape, np.nan, dtype="f4")
    if not walk.any():
        return floor
    # Integer counts from a summed area table, including clipped windows at map edges.
    edge = size // 2
    ys, xs = np.indices(height.shape, sparse=True)
    lo_y, hi_y = np.maximum(ys - edge, 0), np.minimum(ys + edge + 1, height.shape[0])
    lo_x, hi_x = np.maximum(xs - edge, 0), np.minimum(xs + edge + 1, height.shape[1])

    def counts(mask):
        sums = np.pad(mask, ((1, 0), (1, 0))).cumsum(0, dtype="i4").cumsum(1, dtype="i4")
        return sums[hi_y, hi_x] - sums[lo_y, hi_x] - sums[hi_y, lo_x] + sums[lo_y, lo_x]

    total = counts(walk)
    pending = total > 0
    bands = np.unique((height[walk] // 256).astype("i4"))
    for band in bands:
        upper = 256 * (band + 1)
        hits = pending & (5 * counts(walk & (height < upper)) >= total)
        floor[hits] = upper - 128
        pending[hits] = False
        if not pending.any():
            break
    return floor


@dataclass
class Features:
    blocked: np.ndarray
    walk: np.ndarray
    distance: np.ndarray
    relief: dict
    slopes: dict
    rock: np.ndarray
    art: np.ndarray
    exclusions: dict


def features(source, frozen, box, windows=WINDOWS, slopes=SLOPES):
    west, east, south, north = box
    if not (0 <= west <= east < source.width and 0 <= south <= north < source.rows):
        raise ValueError(f"Invalid measurement box {box}")
    x0, x1 = max(0, west - PAD), min(source.width, east + PAD + 1)
    y0, y1 = max(0, south - PAD), min(source.rows, north + PAD + 1)
    cols, rows = np.arange(x0, x1), np.arange(y0, y1)
    px, py = source.campaign.coords.hex_to_pixel(cols, rows)
    tx, ty = px // 4, py // 4
    heights = source.height[np.ix_(py, px)].astype("f4")
    original_heights = frozen.height[np.ix_(py, px)]
    support = frozen.coverage(("water",), ty, tx)
    sea = 4 * frozen.surface[np.ix_(py // 2, px // 2)].astype("i4")
    wet = (original_heights < np.maximum(3522, sea)) & support
    # A land-region claim alone includes terra incognita. Keep those cells out
    # before measuring distance to the walkable interior.
    regions = frozen.regions[y0:y1, x0:x1]
    types = frozen.types[y0:y1, x0:x1]
    interior = ((rows[:, None] >= 2) & (rows[:, None] < source.rows - 2) &
                (cols[None, :] >= 2) & (cols[None, :] < source.width - 2))
    wetland = frozen.coverage(("swamp",), ty, tx) >= 0.5
    dry_land = frozen.playable_keys[regions] & interior & ~wet & ~np.isin(types, (1, 8))
    walk = dry_land & np.isin(types, PASSABLE_DRY_KINDS)
    closed = dry_land & (types == HT_IMPASSABLE)
    if frozen.source_blocked is not None:
        source_blocked = frozen.source_blocked[y0:y1, x0:x1]
        if np.any(walk & source_blocked) or np.any(closed & ~source_blocked):
            raise ValueError(f"Source map differs from PPD for dry land in expanded box {box}")
    reason = np.zeros_like(types) if frozen.ground_reason is None else frozen.ground_reason[y0:y1, x0:x1]
    non_mountain = (reason != 0) | wetland
    blocked = closed & ~non_mountain
    distance = walk_distance(walk, dry_land & (~non_mountain | walk), x0)
    # Bridge cliffs are directional barriers, not closed mountain cells.
    # All dry walkable cells in the box remain in the false-positive denominator.
    section = (slice(south - y0, north - y0 + 1), slice(west - x0, east - x0 + 1))
    plan = {size: (heights - local_floor(heights, walk, size))[section].copy() for size in windows}
    if any(method.startswith("edge") for method in slopes):
        maximum, median = edge_slopes(heights, dry_land, x0)
    else:
        maximum = median = None
    slope = {}
    for method in slopes:
        if method == "inside_median":
            # Central differences in four directions within the same height cell.
            directions = ((2, 0), (0, 2), (2, 2), (2, -2))
            differences = [
                np.abs(source.height[np.ix_(py + dr, px + dc)].astype("f4") -
                       source.height[np.ix_(py - dr, px - dc)]) / (2 * np.hypot(dc, dr))
                for dc, dr in directions
            ]
            values = np.median(differences, axis=0)
        else:
            values = {"edge_max": maximum, "edge_median": median}[method]
        slope[method] = values[section].copy()
    return Features(
        blocked[section], walk[section], distance[section], plan, slope,
        source.coverage(("rock",), ty, tx)[section], source.coverage(("rock", "cliff"), ty, tx)[section],
        {
            "wetland_art": int(np.count_nonzero((closed & wetland)[section])),
            **{f"source_{label}": int(np.count_nonzero((closed & (reason == code))[section]))
               for label, code in frozen.reason_labels.items()},
            "bridge_cliffs": int(np.count_nonzero((dry_land & (types == 5))[section])),
            "wet_land_region": int(np.count_nonzero((wet & frozen.playable_keys[regions])[section])),
            "terra_incognita": int(np.count_nonzero(np.isin(
                regions[section], [i for i, key in enumerate(frozen.region_keys) if "terra_incognita" in key]
            ))),
        },
    )


def appearance(sample, spec):
    height = np.maximum(np.nan_to_num(sample.relief[spec["valley_window"]], nan=0), 0)
    relief = height / 2000
    slope = sample.slopes[spec["slope"]] / spec["slope_scale"]
    coverage = (sample.rock if spec["art_type"] == "rock" else sample.art)
    art = spec["art_weight"] * coverage
    if spec["blend"] == "both":
        return np.minimum(relief, slope) + art
    if spec["blend"] == "geometric":
        return np.sqrt(relief * slope) + art
    return 0.5 * (relief + slope) + art


def measures(sample, score, cutoff, distance):
    high = score >= cutoff
    blocked = sample.blocked & (sample.distance <= distance)
    low_blocked = blocked & ~high
    high_walk = sample.walk & high
    n_blocked, n_walk = int(blocked.sum()), int(sample.walk.sum())
    a, b = int(low_blocked.sum()), int(high_walk.sum())
    return {
        "blocked": n_blocked, "walk": n_walk, "blocked_low": a, "walk_high": b,
        "blocked_low_pct": 100 * a / n_blocked if n_blocked else None,
        "walk_high_pct": 100 * b / n_walk if n_walk else None,
        **sample.exclusions,
    }, low_blocked, high_walk


def calibrate_threshold(sorted_scores):
    """Find the minimum worst error over all distinct thresholds, with exact counts."""
    pairs = [(blocked, walk) for blocked, walk in sorted_scores.values() if blocked.size or walk.size]
    boundaries = np.unique(np.concatenate([group for pair in pairs for group in pair]))
    boundaries = np.r_[boundaries, np.nextafter(boundaries[-1], np.float32(np.inf))]
    def rates(index):
        cutoff = boundaries[index]
        missed = max(np.searchsorted(a, cutoff) / a.size for a, _ in pairs if a.size)
        false = max(1 - np.searchsorted(b, cutoff) / b.size for _, b in pairs if b.size)
        return missed, false
    low, high = 0, len(boundaries) - 1
    while high - low > 1:
        mid = (low + high) // 2
        miss, false = rates(mid)
        if miss < false:
            low = mid
        else:
            high = mid
    best = min((low, high), key=lambda i: (max(rates(i)), sum(rates(i))))
    return float(boundaries[best]), max(rates(best))


def calibrate(samples):
    results = []
    for window, slope, slope_scale, blend, art_type, art_weight in product(
        WINDOWS, SLOPES, (55, 110, 220), ("both", "geometric", "sum"), ("rock", "rock_cliff"), (0.25, 0.75, 1.5),
    ):
        spec = dict(valley_window=window, slope=slope, slope_scale=slope_scale, blend=blend,
                    art_type=art_type, art_weight=art_weight)
        scores = {name: appearance(sample, spec) for name, sample in samples.items()}
        walks = {name: np.sort(scores[name][sample.walk]) for name, sample in samples.items()}
        for distance in DISTANCES:
            sorted_scores = {
                name: (np.sort(scores[name][sample.blocked & (sample.distance <= distance)]), walks[name])
                for name, sample in samples.items()
            }
            cutoff, worst = calibrate_threshold(sorted_scores)
            results.append({
                **spec, "distance": distance, "cutoff": cutoff, "worst_pct": 100 * worst,
            })
    return sorted(results, key=lambda result: (result["worst_pct"], -result["distance"]))


def threshold_tradeoff(samples, spec, details):
    walks, blocks = [], []
    for sample in samples.values():
        score = appearance(sample, spec)
        walk = np.sort(score[sample.walk])
        blocked = np.sort(score[sample.blocked & (sample.distance <= spec["distance"])])
        if walk.size:
            # A cell equal to cutoff counts as high, so move one representable score above it.
            threshold = np.nextafter(walk[walk.size - walk.size // 20 - 1], np.float32(np.inf))
            walks.append(float(threshold))
        if blocked.size:
            blocks.append(float(blocked[blocked.size // 20]))
    return {
        "keep_all_walk_errors_at_most_5pct": details({**spec, "cutoff": max(walks)}),
        "keep_all_blocked_errors_at_most_5pct": details({**spec, "cutoff": min(blocks)}),
    }


def monotone_bound(samples):
    """Count blocked samples whose three visual signals are all dominated by too many walkers."""
    by_distance = {distance: [] for distance in DISTANCES}
    for window, slope, art_type in product(WINDOWS, SLOPES, ("rock", "rock_cliff")):
        # No weights or cutoff are involved. A monotonic classifier cannot call
        # the lower point a mountain without also calling each higher point one.
        bounds = {distance: {} for distance in DISTANCES}
        for name, sample in samples.items():
            cover = sample.rock if art_type == "rock" else sample.art
            channels = (np.maximum(np.nan_to_num(sample.relief[window], nan=0), 0),
                        sample.slopes[slope], cover)
            in_range = sample.blocked & (sample.distance <= max(DISTANCES))
            blocked = [feature[in_range] for feature in channels]
            walk = [feature[sample.walk] for feature in channels]
            if not walk[0].size:
                continue
            dominated = np.empty(blocked[0].size, dtype=bool)
            for start in range(0, dominated.size, 128):
                section = slice(start, start + 128)
                higher = np.ones((dominated[section].size, walk[0].size), dtype=bool)
                for a, b in zip(blocked, walk, strict=True):
                    higher &= b[None, :] >= a[section, None]
                dominated[section] = higher.sum(1) > walk[0].size // 20
            distances = sample.distance[in_range]
            for distance, regions in bounds.items():
                limit = distances <= distance
                n = int(limit.sum())
                lower = int((limit & dominated).sum())
                regions[name] = {
                    "necessarily_missed": lower, "total": n, "pct": 100 * lower / n if n else None,
                }
        for distance, regions in bounds.items():
            worst = max((value["pct"] for value in regions.values() if value["total"]), default=0)
            by_distance[distance].append({
                "valley_window": window, "slope": slope, "art_type": art_type,
                "distance": distance, "worst_pct_lower_bound": worst, "boxes": regions,
            })
    return [min(results, key=lambda result: result["worst_pct_lower_bound"])
            for results in by_distance.values()]


def file_sha256(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def calibration_report(*, mountain_only=False):
    with Packs(stock_paths()) as packs:
        map_data = Map(Campaign(packs, "main_attila_map"))
        map_data.read_terrain_causes(STOCK_HEX, mountain_only=mountain_only)
        samples = {name: features(map_data, map_data, box) for name, box in REFERENCE_BOXES.items()}
        if mountain_only:
            for name, (west, east, south, north) in REFERENCE_BOXES.items():
                samples[name].blocked &= map_data.source_mountains[south:north + 1, west:east + 1]
    tested = calibrate(samples)
    best_per_distance = [next(result for result in tested if result["distance"] == d) for d in DISTANCES]
    best_per_blend = [
        next(result for result in tested if result["blend"] == blend) for blend in ("both", "geometric", "sum")
    ]
    qualified = [result for result in tested if result["worst_pct"] <= 100 * LIMIT + 1e-10]
    selected = max(qualified, key=lambda result: (result["distance"], -result["worst_pct"]), default=None)

    def details(spec):
        boxes = {name: measures(sample, appearance(sample, spec), spec["cutoff"], spec["distance"])[0]
                 for name, sample in samples.items()}
        worst = max(value for box in boxes.values()
                    for value in (box["blocked_low_pct"], box["walk_high_pct"]) if value is not None)
        return {**spec, "worst_pct": worst, "boxes": boxes}

    best = tested[0]
    return {
        "format": 1, "status": "PASS" if selected else "PARTIAL",
        "reference_scope": "source_mountain_only" if mountain_only else "near_walkable_land",
        "trials": len(tested), "qualified": len(qualified), "box_bounds": REFERENCE_BOXES,
        "reference_logic_hex": str(STOCK_HEX.relative_to(ROOT)),
        "reference_logic_hex_sha256": file_sha256(STOCK_HEX),

        "best": details(best),
        "tradeoff_at_5pct": threshold_tradeoff(samples, best, details),
        "monotone_bound": monotone_bound(samples),
        "selected": details(selected) if selected else None,
        "best_per_distance": [details(result) for result in best_per_distance],
        "best_per_blend": [details(result) for result in best_per_blend],
        "trials_ranked": tested,
    }


def relative_reference():
    spec = RELATIVE_SPEC
    with Packs(stock_paths()) as packs:
        original = Map(Campaign(packs, "main_attila_map"))
        original.read_terrain_causes(STOCK_HEX)
        boxes = {}
        for name, box in REFERENCE_BOXES.items():
            sample = features(original, original, box, (spec["valley_window"],), (spec["slope"],))
            boxes[name] = measures(sample, appearance(sample, spec), spec["cutoff"], spec["distance"])[0]
    limits = {}
    for metric in RATE_FIELDS:
        name = max((name for name in boxes if boxes[name][metric] is not None), key=lambda name: boxes[name][metric])
        limits[metric] = {"box": name, "pct": boxes[name][metric]}
    return {"format": 1, "spec": spec, "box_bounds": REFERENCE_BOXES, "boxes": boxes, "limits": limits,
            "reference_logic_hex_sha256": file_sha256(STOCK_HEX)}


def suspect_sites(source, box, masks, score, cutoff):
    """Rank patches by the number of adjacent suspect cells, then by severity."""
    west, _, south, _ = box
    sites = []
    for category, mask in zip(("blocked_low", "walk_high"), masks, strict=True):
        rows, cols = np.nonzero(mask)
        if not rows.size:
            continue
        ids = np.full(mask.shape, -1, dtype="i4")
        ids[rows, cols] = np.arange(rows.size)
        u, v = [], []
        for center, other in neighbor_views(mask.shape, west):
            both = mask[center] & mask[other]
            u.append(ids[center][both])
            v.append(ids[other][both])
        graph = coo_matrix((np.ones(sum(a.size for a in u), dtype="u1"), (np.concatenate(u), np.concatenate(v))),
                           shape=(rows.size, rows.size)).tocsr()
        count, groups = connected_components(graph, directed=False)
        population = np.bincount(groups)
        values = score[rows, cols]
        margins = np.abs(values - cutoff)
        maximum = np.zeros(count, dtype="f4")
        np.maximum.at(maximum, groups, margins)
        representatives = np.full(count, rows.size, dtype="i4")
        strongest = margins == maximum[groups]
        np.minimum.at(representatives, groups[strongest], np.flatnonzero(strongest))
        ranked = np.lexsort((np.arange(count), -maximum, -population))[:20]
        for group in ranked:
            i = representatives[group]
            c, r = int(cols[i] + west), int(rows[i] + south)
            cr, cc = rows[groups == group] + south, cols[groups == group] + west
            region = int(source.regions[r, c])
            sites.append({"category": category, "cells": int(population[group]), "score": float(values[i]),
                          "margin": float(margins[i]), "hex": [c, r], "region": source.region_keys[region],
                          "bounds": [int(cc.min()), int(cc.max()), int(cr.min()), int(cr.max())],
                          "camera": {"target": {"hex": [c, r]}, "zoom": 0.62,
                                     "headings_radians": [0.0, -np.pi / 2, np.pi / 2]}})
    return sorted(sites, key=lambda site: (-site["cells"], -site["margin"], site["category"], site["hex"]))[:20]


def east_report(candidate, spec, box, logic_hex, *, suspects=False):
    def scan(current, frozen):
        source = features(current, frozen, box, (spec["valley_window"],), (spec["slope"],))
        score = appearance(source, spec)
        counts, blocked, walk = measures(source, score, spec["cutoff"], spec["distance"])
        result = {"box": box, "counts": counts}
        if suspects:
            result["suspects"] = suspect_sites(frozen, box, (blocked, walk), score, spec["cutoff"])
        return result
    with Packs(base_paths()) as base:
        frozen = Map(Campaign(base, "xiyu_attila_map"))
        if logic_hex is None:
            frozen.read_release_causes(EAST_HEX_METADATA)
        else:
            frozen.read_terrain_causes(logic_hex)
        if candidate is None:
            return scan(frozen, frozen)
        with Packs((candidate, BASE / "zz_xiyu_east_v8.pack")) as packs:
            current = Map(Campaign(packs, "xiyu_attila_map"), fixed_scope=True)
            if (current.width, current.rows) != (frozen.width, frozen.rows):
                raise ValueError("Candidate and base grid size differ")
            return scan(current, frozen)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calibrate", action="store_true", help="Calibrate against the four retail boxes")
    parser.add_argument("--mountain-only", action="store_true",
                        help="Diagnostic only: count blocked samples marked mountain in the retail source")
    parser.add_argument("--pack", type=Path, help="Candidate x pack. Default: v18b formal baseline")
    parser.add_argument("--box", type=int, nargs=4, default=(1400, 2039, 0, 879),
                        metavar=("WEST", "EAST", "SOUTH", "NORTH"))
    parser.add_argument("--calibration", type=Path, default=OUT / "misleading_calibration.json")
    parser.add_argument("--relative", action="store_true", help="Use the worse retail box separately for each error rate")
    parser.add_argument("--reference", type=Path, default=OUT / "gate_reference.json",
                        help="Output for the recomputed retail reference in relative mode")
    parser.add_argument("--suspects", action="store_true", help="Include up to 20 clusters for visual review")
    parser.add_argument("--logic-hex", type=Path, help="Matching base map grid, used only to identify non-mountain obstacles")
    parser.add_argument("--out", type=Path, help="Optional measurement JSON")
    args = parser.parse_args()
    if args.mountain_only and not args.calibrate:
        parser.error("--mountain-only requires --calibrate")
    if args.relative and args.calibrate:
        parser.error("--relative and --calibrate are different modes")
    if args.calibrate:
        result = calibration_report(mountain_only=args.mountain_only)
        output = args.out or (OUT / "misleading_mountain_only.json" if args.mountain_only else args.calibration)
        write_json(output, result)
        print(f"CALIBRATION_{result['status']} trials={result['trials']} "
              f"best_worst={result['best']['worst_pct']:.4f}%")
        for name, metrics in result["best"]["boxes"].items():
            print(name, metrics)
        return 0 if result["selected"] else 2
    if args.relative:
        if args.out is not None and args.out.resolve() == args.reference.resolve():
            parser.error("--out must differ from --reference")
        reference = relative_reference()
        write_json(args.reference, reference)
        spec = reference["spec"]
    else:
        audit = json.loads(args.calibration.read_text())
        if (audit.get("status") != "PASS" or audit.get("selected") is None
                or audit.get("reference_scope") == "source_mountain_only"):
            print("MISLEADING_NOT_CALIBRATED (retail did not pass)", file=sys.stderr)
            return 2
        spec = audit["selected"]
    result = east_report(args.pack, spec, args.box, args.logic_hex, suspects=args.suspects)
    counts = result["counts"]
    if args.relative:
        limits = reference["limits"]
        result["reference"] = limits
        result["checks"] = {metric: None if counts[metric] is None else counts[metric] <= limits[metric]["pct"]
                            for metric in RATE_FIELDS}
        passed = False not in result["checks"].values()
    else:
        passed = not (counts["blocked_low"] or counts["walk_high"])
    result["status"] = "PASS" if passed else "FAIL"
    data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.out is not None:
        args.out.write_text(data)
    print(data, end="")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Build scoped MT2 height rasters from the released campaign without editing logic."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
from gate_misleading import (BASE, EAST_HEX_METADATA, MT0, OUT, Campaign, Map, Packs, base_paths,
                            features, local_floor, write_json)
import measure_baseline as mt0
from mt_lib import tile_family, tile_shape

import numpy as np
from scipy import ndimage as ndi

PILOTS = {
    "qinling_guanzhong": (1488, 1589, 377, 458),
    "bohai_shandong": (1641, 1753, 440, 533),
}
FULL = (1400, 2039, 2, 877)
PIN = "77986d2c3c00d2d5874017c0d328cff708d9ed28d76e330b1cf2d6ff45748115"
K46 = {f"att_reg_qiang_{key}" for key in ("fuguo", "faqiang", "supi", "yangtong")}
K48 = OUT.parents[1] / "k48_campaign_wonders/out/r6/official_placement.json"
PRIOR_TREE_CLEARINGS = ((1553.611028, 426.4654897117803), (1340.4138047794117, 510.09551999999996))
COAST_DEPTH = np.minimum.accumulate(
    np.array([3444, 3277, 3143, 2987, 2829, 2730, 2592, 2487, 2361, 2359], dtype="f4")
)
SEA_LOGIC = (1, 8)
LAND_LOGIC = (0, 2, 3, 4, 7)
SHORE_LEVEL = 3522
MOUNTAIN_MIN_RELIEF = 9400


def eased(value):
    t = np.clip(value, 0, 1)
    return t * t * (3 - 2 * t)


def pairs(node):
    coords = [int(c.value) for c in node.kids()]
    return list(zip(coords[::2], coords[1::2], strict=True))


class Terrain(mt0.Map):
    """Use mt0's water rendering and terrain sampling without its road and tree scans."""

    def __init__(self, campaign):
        self.campaign = campaign
        self.coords = campaign.coords
        self.stock = False
        self.height, self.surface = campaign.height(), campaign.surface()
        self.colour = campaign.sea_colour()
        tiles = campaign.tiles()
        self.tw, self.th, self.w, self.h = tiles.dimensions
        self.records = tiles.records
        self.names = np.asarray(tiles.names)
        self.r, self.c = tiles.rc
        self.s = tiles.records["s"]
        self.layer, self.flags, self.climate = (tiles.records[field] for field in ("a", "f", "b"))
        self.families, indices = np.unique([tile_family(name) for name in self.names], return_inverse=True)
        self.f = indices[self.records["s"]]
        size = np.asarray([mt0.FITTED.get(name) or max(tile_shape(name)) for name in self.names])
        self.k = size[self.records["s"]]
        self.ground1 = self.ground(1)
        self.wbase = np.isin(self.ground1, self.family_ids(mt0.WATER_MATERIALS))
        self.model = mt0.md_format.MapDataModel(mt0.md_format.parse_esf(campaign.packs.read(campaign.map+"map_data.esf")))
        self.grid = np.frombuffer(self.model.grid, np.uint8).reshape(self.h, self.w, 7)
        self.city = mt0.town_records(self.model)
        self.keys = self.model.keys()
        self.towns = defaultdict(set)
        self.ports = set()
        for rec in self.model.region_records():
            children = rec.kids()
            key = children[0].value
            if key not in self.city:
                continue
            for node in children[16].kids():
                if node.name in ("PORT_POSITIONS_BLOCK", "PORT_AREA_BLOCK"):
                    self.ports.update(pairs(node))
                elif node.name == "SLOT_ARRAY_BLOCK":
                    for group in node.groups:
                        for record in group[1]:
                            if record.name in ("SLOT_AREA_BLOCK", "SLOT_POSITIONS_BLOCK"):
                                self.towns[key].update(pairs(record))
        _, markers, models = campaign.markers()
        self.wall_points = []
        for _, name, indices in models:
            if "xiyu_gw" not in name.lower():
                continue
            for i in indices:
                matrix = markers["m"][i]
                p = matrix[3, [0, 2]].astype("f8")
                self.wall_points.append(p)
                if "wall" in name.lower():
                    direction = matrix[2, [0, 2]].astype("f8")
                    direction *= .85 / max(np.linalg.norm(direction), 1e-8)
                    self.wall_points.extend((p - direction, p + direction))
        self.wall_count = sum(len(i) for _, name, i in models if "xiyu_gw" in name.lower())
        if self.wall_count != 394:
            raise ValueError(f"Expected 394 Great Wall placements, found {self.wall_count}")
        wonders = json.loads(K48.read_text())
        if wonders["input_sha256"] != PIN:
            raise ValueError("Wonder placement does not match the released terrain")
        self.wonders = wonders["sites"]


class Window:
    def __init__(self, terrain, logic, box, *, pad=128, settlement_footprints=None):
        self.terrain = terrain
        self.box = box
        y0, y1, x0, x1 = mt0.map_window(terrain, box, pad)
        self.y0, self.y1 = max(0, y0), min(terrain.height.shape[0], y1)
        self.x0, self.x1 = max(0, x0), min(terrain.height.shape[1], x1)
        self.ys, self.xs = np.arange(self.y0, self.y1), np.arange(self.x0, self.x1)
        self.cols, self.rows = terrain.coords.pixel_to_hex(self.xs, self.ys)
        self.cols = np.clip(self.cols, 0, terrain.w - 1)
        self.rows = np.clip(self.rows, 0, terrain.h - 1)
        self.local = np.ix_(self.rows, self.cols)
        self.height, surface, _, _, _, _ = terrain.water_box(self.y0, self.y1, self.x0, self.x1)
        near_support = ndi.maximum_filter(terrain.wbase, 3)
        near = near_support[np.ix_(self.ys // 4, self.xs // 4)]
        self.level = np.maximum(SHORE_LEVEL, np.where(near, surface, SHORE_LEVEL)).astype("f4")
        self.wet = self.height < self.level
        self.types = logic.types[self.local]
        self.road = terrain.grid[:, :, 5][self.local] != 0
        self.land = logic.playable_keys[logic.regions][self.local]
        self.guard = np.zeros(self.height.shape, dtype=bool)
        self.towns = np.zeros_like(self.guard)
        self.k_sites = np.zeros_like(self.guard)
        for key, cells in terrain.towns.items():
            for c, r in cells:
                self.disc(self.towns, *terrain.coords.hex_to_pixel(c, r), 6)
            if key in K46:
                self.disc(self.k_sites, *terrain.coords.hex_to_pixel(*terrain.city[key]), 36)
                for c, r in cells:
                    self.disc(self.k_sites, *terrain.coords.hex_to_pixel(c, r), 7)
        for site in terrain.wonders.values():
            self.disc(self.k_sites, *terrain.coords.hex_to_pixel(*site["placed_cell"]), 27)
            c0, r0, c1, r1 = site["protected_hex_box"]
            inside = (self.rows[:, None] >= r0) & (self.rows[:, None] <= r1)
            inside = inside & (self.cols[None, :] >= c0) & (self.cols[None, :] <= c1)
            self.k_sites |= inside
        for c, r in PRIOR_TREE_CLEARINGS:
            self.disc(self.k_sites, *terrain.coords.hex_to_pixel(c, r), 27)
        self.guard |= self.k_sites
        for c, r in terrain.ports:
            self.disc(self.guard, *terrain.coords.hex_to_pixel(c, r), 8)
        for x, z in terrain.wall_points:
            self.disc(self.guard, *terrain.coords.world_to_pixel(x, z), 16)
        self.guard |= np.isin(self.types, (5, 6, 9))
        # The official Yellow River banks are smooth already, so the offshore
        # pass is anchored away from the river type and the paved approaches.
        self.shore_guard = self.guard | self.towns | self.road
        if settlement_footprints is not None:
            y, x = settlement_footprints["y"], settlement_footprints["x"]
            inside = (y >= self.y0) & (y < self.y1) & (x >= self.x0) & (x < self.x1)
            actual_footprints = np.zeros_like(self.guard)
            actual_footprints[y[inside]-self.y0, x[inside]-self.x0] = True
            self.shore_guard |= ndi.binary_dilation(actual_footprints, iterations=2)
        c0, c1, r0, r1 = box
        abs_c = self.xs[None, :] / 8
        abs_r = terrain.h - self.ys[:, None] / 8
        self.boundary = np.minimum(np.minimum(abs_c - c0, c1 + 1 - abs_c),
                                   np.minimum(abs_r - r0, r1 + 1 - abs_r)).astype("f4")
        self.working = self.height.astype("f4")
        self.dry_weight = eased(self.boundary / 6)

    def disc(self, mask, x, y, radius):
        x, y = x - self.x0, y - self.y0
        h, w = mask.shape
        y0, y1 = max(0, int(np.floor(y-radius))), min(h, int(np.ceil(y+radius))+1)
        x0, x1 = max(0, int(np.floor(x-radius))), min(w, int(np.ceil(x+radius))+1)
        if y0 < y1 and x0 < x1:
            yy, xx = np.ogrid[y0:y1, x0:x1]
            mask[y0:y1, x0:x1] |= (yy-y)**2+(xx-x)**2 <= radius*radius

    def upsample(self, values, c0, r0, *, order=1):
        return ndi.affine_transform(np.asarray(values, dtype="f4"), [[-.125, 0], [0, .125]],
                                   offset=[self.terrain.h - self.y0/8 - r0, (self.x0-4)/8 - c0],
                                   output_shape=self.height.shape, order=order, mode="nearest")


def gaussian(a, sigma):
    return ndi.gaussian_filter(a, sigma, mode="nearest")


def sculpt_land(window, logic, *, full_pass=False):
    c0, c1 = int(window.cols.min()), int(window.cols.max())
    r0, r1 = int(window.rows.min()), int(window.rows.max())
    h = window.terrain.h
    local = np.s_[r0:r1+1, c0:c1+1]
    yy, xx = (h - np.arange(r0, r1+1))*8, 8*np.arange(c0, c1+1)+4
    base = logic.height[np.ix_(yy, xx)].astype("f4")
    s = features(logic, logic, (c0, c1, r0, r1), (13,), ("edge_median",))
    valley = local_floor(base, s.walk, 13)
    btm = np.where(np.isfinite(valley), valley, base)
    mountain = s.blocked & ((s.distance <= 12) | (logic.ground_ids[local] == 8)) & (base >= SHORE_LEVEL)
    # Three narrower scales keep real saddles between peaks. Raise the base
    # of the mountain belt with the local valley, then add individual summits.
    core = ndi.distance_transform_edt(mountain)
    variation = np.maximum(0, base - gaussian(base, 1.6))
    boost = np.maximum(MOUNTAIN_MIN_RELIEF - (base - btm), 1450) + np.minimum(0.5*variation, 2500)
    boost += np.minimum(core*320, 2100)
    growth = window.upsample(np.where(mountain, boost, 0), c0, r0)
    eligible = (window.types == 2) & window.land
    growth = gaussian(growth, 2.2)
    inner = ndi.distance_transform_edt(eligible)
    if full_pass:
        # A narrow skirt continues across the edge between cell centres,
        # removing the square base of a steep range while leaving the road clear.
        outer = ndi.distance_transform_edt(~eligible)
        growth *= eased((inner-outer+3) / 7)
    else:
        growth *= eased(inner / 4)
    growth *= eased(ndi.distance_transform_edt(~window.road) / 14)
    growth *= window.dry_weight

    # Preserve regional elevation and flatten noisy short slopes in lowlands.
    # Masked averages keep mountain tops from raising a valley or a road.
    walk = s.walk & (base >= SHORE_LEVEL)
    walkpx = window.upsample(walk, c0, r0)
    broad_support = gaussian(walkpx, 20)
    local_mean = gaussian(window.working*walkpx, 20) / np.maximum(broad_support, 1e-6)
    local_mean = np.where(broad_support >= .07, local_mean, window.height)
    fine_support = gaussian(walkpx, 4.0)
    fine = gaussian(window.working*walkpx, 4.0) / np.maximum(fine_support, 1e-6)
    fine = np.where(fine_support >= .09, fine, window.height)

    cols, rows = window.cols[None, :], window.rows[:, None]
    plateau = eased((1470 - cols)/40) * eased((480 - rows)/45)
    loess = eased((478 - rows)/24)*eased((rows - 416)/22)*eased((1580 - cols)/45)
    steppe = eased((rows - 511)/42)
    compress = np.clip(.82 - .36*plateau - .18*loess - .3*steppe, .34, .82)
    compression_strength = np.clip((np.abs(fine-local_mean) - 125) / 650, .42, 1)
    walk_weight = eased(walkpx) * window.dry_weight * compression_strength
    walk_weight *= eased(ndi.distance_transform_edt(~window.wet) / 11)
    trim = ((.89*local_mean + .11*fine) - window.working) * compress * walk_weight
    if full_pass:
        lowlands = np.zeros(window.height.shape, dtype="f4")
        for _, kind, (w, e, s, n), _ in mt0.EAST_SITES.values():
            if kind != "plain":
                continue
            axis_x = np.minimum(cols-w+4, e+4-cols)
            axis_y = np.minimum(rows-s+4, n+4-rows)
            lowlands = np.maximum(lowlands, eased(np.minimum(axis_x, axis_y)/8))
        support = gaussian(walkpx, 35)
        trend = gaussian(window.working*walkpx, 35)/np.maximum(support, 1e-6)
        smooth = np.where(support >= .12, np.clip(trend-window.working, -1550, 1550), 0)
        trim = trim*(1-.37*lowlands) + .64*lowlands*walk_weight*smooth

    allowed = (~window.guard & ~window.towns & ~window.wet & (window.height >= SHORE_LEVEL))
    fade = eased(ndi.distance_transform_edt(~(window.guard | window.towns))/28)
    window.working += np.where(allowed, fade * (growth + trim), 0)
    window.working = np.where(window.wet, window.height, np.maximum(window.working, np.ceil(window.level)))
    return {"mountain_cells": int(mountain.sum()), "raised_pixels": int((window.working>window.height).sum()),
            "lowered_pixels": int((window.working<window.height).sum())}


def outline(wet, distance, movable, cy, cx, sig, *, settle=False):
    field = gaussian(distance, sig)
    sign = np.where(wet[cy, cx], -1, 1)
    bump, margin, rounds = (4, .12, 10) if settle else (2.5, .35, 5)
    for _ in range(rounds):
        values = sign * field[cy, cx]
        bad = values < margin
        if not bad.any():
            break
        impulse = np.zeros_like(field)
        impulse[cy[bad], cx[bad]] = sign[bad] * (margin+.1 - values[bad]) * (2*np.pi*bump**2)
        field += gaussian(impulse, bump)
    target = np.where(movable, field < 0, wet)
    target[cy, cx] = wet[cy, cx]
    return target


def reshape_shore(window, logic, *, soften_banks=False):
    wet = window.wet
    if not wet.any() or wet.all():
        return {}
    sea_regions = np.array([key.startswith("att_sea_") and key not in
                            ("att_sea_changjiang", "att_sea_lake") for key in logic.region_keys] +
                           [False]*(512-len(logic.region_keys)))
    living_coast = sea_regions[logic.regions][window.local] & np.isin(window.types, SEA_LOGIC)
    # Require a broad stretch of sea nearby. The Bohai region key also
    # labels the navigable Yellow River, whose approved banks stay intact.
    open_sea = ndi.minimum_filter(living_coast, 29)
    near_sea = ndi.maximum_filter(open_sea, 101)
    shore = wet ^ ndi.binary_erosion(wet, border_value=1)
    active = near_sea & ndi.maximum_filter(shore, 41)
    distance = (ndi.distance_transform_edt(~wet) - ndi.distance_transform_edt(wet)).astype("f4")
    constraint = (window.ys[:, None] % 8 == 0) & (window.xs[None, :] % 8 == 4)
    if soften_banks:
        for name in ("yangtze_mouth", "seto", "taiwan_strait"):
            _, _, box, seed = mt0.EAST_SITES[name]
            ay, by, ax, bx = mt0.map_window(window.terrain, box, 32)
            sl = np.s_[ay-window.y0:by-window.y0, ax-window.x0:bx-window.x0]
            x, y = window.terrain.coords.hex_to_pixel(*seed)
            body, _ = mt0.nearest_water_component(wet[sl], (int(y-ay),int(x-ax)),64)
            neighbourhood = ndi.maximum_filter(body,81) & (np.abs(distance[sl]) < 28)
            active[sl] |= neighbourhood
            # The Yangtze is a raised, narrow estuary. Keep active dry land
            # and shipping centres; at its existing sub-pixel shoreline,
            # rely on the physical silhouettes and the exact port guards.
            if name == "yangtze_mouth":
                dry = np.isin(window.types[sl], (0,3,4,7)) & ~wet[sl]
                ships = np.isin(window.types[sl], (1,8,9)) & wet[sl]
                constraint[sl] &= ((dry | ships) & (np.abs(distance[sl]) > 1.3)) | ~neighbourhood
    active &= (window.boundary >= 4) & ~window.shore_guard
    if not active.any():
        return {}
    # Keep the wet/dry sign of every movement-cell centre, including any
    # baseline mismatch between the rendered coast and the logical coast.
    cy, cx = np.nonzero(constraint & active)
    candidates = {}
    for sig in (5, 6, 7, 8):
        target = outline(wet, distance, active, cy, cx, sig, settle=soften_banks)
        # Compare in the registered mt0 crop. This prevents inland blank
        # borders or unrelated rivers deciding the selected coastal radius.
        scores = {}
        for name, (_, kind, box, seed) in mt0.EAST_SITES.items():
            if kind != "coast" or not (window.box[0] <= seed[0] <= window.box[1]
                                       and window.box[2] <= seed[1] <= window.box[3]):
                continue
            ay, by, ax, bx = mt0.map_window(window.terrain, box, 32)
            sub = target[ay-window.y0:by-window.y0, ax-window.x0:bx-window.x0]
            u, v = window.terrain.coords.hex_to_pixel(*seed)
            body, _ = mt0.nearest_water_component(sub, (int(v-ay), int(u-ax)), 64)
            scores[name] = mt0.roughness(body, 32)
        ratios = [row["ratio"] for row in scores.values() if row["ratio"] is not None]
        score = max(ratios) if ratios else float(mt0.roughness(target, 32)["ratio"] or 1)
        candidates[sig] = score
        if score == min(candidates.values()):
            best_sigma, best_target, best_scores = sig, target, scores
    moved = best_target != wet
    level = window.level
    # A newly drawn shore takes the local water surface on each side. Existing
    # deep water is only lowered in the second pass, never filled.
    d_land = ndi.distance_transform_edt(~best_target)
    d_water = ndi.distance_transform_edt(best_target)
    raise_shore = moved & ~best_target
    lower_shore = moved & best_target
    window.working[raise_shore] = level[raise_shore] + 90 + 110*np.minimum(d_land[raise_shore], 5)
    window.working[lower_shore] = level[lower_shore] - 65 - 80*np.minimum(d_water[lower_shore], 5)
    if soften_banks:
        # Soften just the dry shoulder adjoining the newly drawn outline.
        # Low-angle pilot shots showed the old steep shoulders where the
        # water exposed a previously covered side of a land decal.
        shoulder = active & ~best_target & (d_land <= 5) & ndi.maximum_filter(moved, 11)
        limit = level[shoulder] + 120 + 210*d_land[shoulder]
        blend = eased((6-d_land[shoulder])/5)
        window.working[shoulder] -= blend*np.maximum(window.working[shoulder]-limit,0)
    before = window.working.copy()
    dist = d_water - .5
    ceiling = np.interp(dist, np.arange(.5, 10.5), COAST_DEPTH).astype("f4")
    weight = eased((16-dist)/5)
    apply = best_target & active & (dist < 16) & (weight > 0)
    window.working[apply] -= weight[apply] * np.maximum(window.working[apply] - ceiling[apply], 0)
    drying = (before != window.working) & (~best_target | (before >= level))
    if drying.any():
        raise ValueError("Near-shore depth pass attempted to edit a dry pixel")
    return {"sigmas": candidates, "sigma": best_sigma, "soft_shore_scores": best_scores,
            "shoreline_pixels_changed": int(moved.sum()), "wet_bed_pixels_lowered": int((before != window.working).sum())}


def dry_settlements(window):
    results = {}
    terrain = window.terrain
    for key, (c, r) in terrain.city.items():
        w, e, s, n = window.box
        if not (w + 2 <= c <= e - 2 and s + 2 <= r <= n - 2):
            continue
        x, y = terrain.coords.hex_to_pixel(c, r)
        x, y = int(x-window.x0), int(y-window.y0)
        section = np.s_[y-20:y+21, x-20:x+21]
        a, b = window.working[section], window.level[section]
        wet = a < b
        if not (wet[11:30, 11:30].any() or wet[4:-4, 4:-4].mean() > .25):
            continue
        yy, xx = np.ogrid[-20:21, -20:21]
        dist = np.hypot(yy, xx)
        target = (dist < 10)
        if wet[4:-4, 4:-4].mean() > .25:
            target |= (dist <= 15)
        protect = window.guard[section] | np.isin(window.types[section], SEA_LOGIC)
        changed = wet & target & ~protect
        current = a.copy()
        increment = np.maximum(b+260-a, 0)
        a += np.where(protect, 0, increment * eased((18-dist)/6) * (dist <= 18))
        a[changed] = np.maximum(a[changed], b[changed]+100)
        remaining = (a < b)
        results[key] = {"hex": [c, r], "raised_pixels": int((current != a).sum()),
                        "water_within_10": bool((remaining & (dist < 10)).any()),
                        "water_fraction": float(remaining[4:-4, 4:-4].mean())}
    return results


def shape_plains(terrain, logic, height):
    """Reduce the inland microrelief in the measured lowland basins."""
    strengths = {"huabei": .25, "guanzhong": .93, "jiangnan": .75, "lingnan": .93,
                 "korea_plain": .75, "japan_plain": .93}
    report = {}
    for key, strength in strengths.items():
        _, _, box, _ = mt0.EAST_SITES[key]
        window = Window(terrain, logic, box, pad=128)
        clip = np.s_[window.y0:window.y1, window.x0:window.x1]
        values = height[clip]
        dry = window.height >= window.level
        support = dry & window.land
        trend = gaussian(window.height*support, 80) / np.maximum(gaussian(support.astype("f4"),80), 1e-7)
        valley = (np.isin(window.types,(0,3,4,7)) | (window.height-trend<4000)
                  | (logic.ground_ids[window.local]!=8))
        eligible = support & valley & (values >= window.level) & ~(window.guard | window.towns)
        taper = eased((window.boundary+6)/10)
        taper *= eased(ndi.distance_transform_edt(~(window.guard | window.towns))/21)
        taper *= eased(ndi.distance_transform_edt(dry)/11)
        taper *= eased(ndi.distance_transform_edt(valley)/5)
        delta = np.clip(trend-values, -5500, 5500) * taper * strength
        select = eligible & (taper > 0)
        target = np.clip(np.rint(np.maximum(window.level[select]+30, values[select]+delta[select])),0,65535)
        count = int((target != values[select]).sum())
        values[select] = target.astype("u2")
        report[key] = count
    height.flush()
    return report


def refine_jiangnan(terrain, logic, height):
    """Smooth the low inland terraces while respecting the estuary and lake edges."""
    _, _, box, _ = mt0.EAST_SITES["jiangnan"]
    window = Window(terrain, logic, box, pad=128)
    values = height[window.y0:window.y1, window.x0:window.x1]
    dry = (values >= window.level) & ~window.wet & window.land
    low_inland = dry & (window.height < 10900) & (window.types != 2)
    density = gaussian(low_inland.astype("f4"), 65)
    mean = gaussian(window.height * low_inland, 65) / np.maximum(density, 0.0001)
    mean = np.where(density > .03, mean, 9200)
    target = np.maximum(mean, window.level + 70)
    protected = window.guard | window.towns
    weight = .65 * eased((14200 - window.height) / 3200)
    weight *= eased(ndi.distance_transform_edt(~protected) / 15)
    weight *= eased(ndi.distance_transform_edt(dry) / 9)
    weight *= eased((window.boundary + 6) / 10)
    edit = dry & ~protected & (weight > 0)
    change = np.clip(target[edit] - values[edit], -2600, 2600) * weight[edit]
    adjusted = np.clip(np.rint(values[edit] + change), 0, 65535).astype("u2")
    count = int((values[edit] != adjusted).sum())
    assert np.all(adjusted >= window.level[edit])
    values[edit] = adjusted
    height.flush()
    return count


def reinforce_mountain_belts(terrain, logic, height):
    """Raise the remaining low saddles in the three measured mountain belts."""
    frozen = Map(terrain.campaign)
    frozen.read_release_causes(EAST_HEX_METADATA)
    frozen.height = height
    report = {}
    for key in ("qinling", "sichuan_rim", "juyong"):
        _, _, box, _ = mt0.EAST_SITES[key]
        window = Window(terrain, logic, box, pad=96)
        c0, c1 = int(window.cols.min()), int(window.cols.max())
        r0, r1 = int(window.rows.min()), int(window.rows.max())
        sample = features(frozen, logic, (c0,c1,r0,r1), (13,), ("edge_median",))
        near = sample.blocked & (sample.distance <= 12) & np.isfinite(sample.relief[13])
        lift = np.where(near, np.clip((13000-sample.relief[13])*1.5,0,5300), 0)
        protected = window.guard | window.towns | window.road | window.wet
        eligible = (window.types == 2) & window.land & ~protected
        weight = eased(ndi.distance_transform_edt(eligible) / 6)
        weight *= eased(ndi.distance_transform_edt(~protected) / 16)
        weight *= eased((window.boundary + 2) / 5)
        amount = .90 * gaussian(window.upsample(lift,c0,r0),1.7) * weight
        values = height[window.y0:window.y1, window.x0:window.x1]
        adjusted = np.clip(np.rint(values.astype("f4")+amount),0,65535).astype("u2")
        report[key] = int((values != adjusted).sum())
        values[:] = adjusted
    height.flush()
    return report


def refine_aligned_lowlands(terrain, logic, height, footprints):
    """Smooth three measured terraces after matching their height rows to hex rows."""
    settings = {
        "guanzhong": (50, 49),
        "lingnan": (85, 75),
        "japan_plain": (60, 75),
    }
    support = ndi.maximum_filter(terrain.wbase, 3)
    ppd = mt0.ppd_types(terrain.campaign.packs.read(terrain.campaign.map + "pathfinding.ppd"))
    ids = terrain.grid[:, :, 0].astype("u2") + 256 * (terrain.grid[:, :, 1] & 1).astype("u2")
    report = {}
    for key, (rank, sigma) in settings.items():
        _, _, box, _ = mt0.EAST_SITES[key]
        c0, c1, r0, r1 = box
        w = Window(terrain, logic, box, pad=128)
        dest = height[w.y0:w.y1, w.x0:w.x1]
        current = dest.astype("f4")
        ys, xs = (terrain.h - np.arange(r0,r1+1))*8, 8*np.arange(c0,c1+1)+4
        centres = current[np.ix_(ys - w.y0, xs - w.x0)]
        clip = np.s_[r0:r1+1,c0:c1+1]
        sea = 4*terrain.surface[np.ix_(ys//2,xs//2)].astype("i4")
        water = (centres < np.maximum(3522, sea)) & support[np.ix_(ys//4,xs//4)]
        passable = np.isin(ppd[clip], (0,3,4,7)) & (ids[clip] < terrain.model.land_prefix()) & ~water
        ceiling = float(np.percentile(centres[passable], rank))
        guard = (w.guard | w.towns).copy()
        y, x = footprints["y"], footprints["x"]
        in_window = (y >= w.y0) & (y < w.y1) & (x >= w.x0) & (x < w.x1)
        guard[y[in_window]-w.y0, x[in_window]-w.x0] = True
        dry = (current >= w.level) & ~w.wet & w.land
        near_floor = (current < ceiling+600) & (np.isin(w.types,(0,3,4,7)) | (current<ceiling-1300))
        basis = dry & near_floor
        density = gaussian(basis.astype("f4"), sigma)
        trend = gaussian(current*basis, sigma) / np.maximum(density, .00001)
        target = np.maximum(np.where(density >= .08, trend, current), w.level+45)
        fade = eased(ndi.distance_transform_edt(~guard)/16) * eased(ndi.distance_transform_edt(dry)/12)
        fade *= eased((w.boundary+6)/10)
        extent = eased((ceiling+2700-current)/2700)
        edit = dry & ~guard & (extent>0) & (fade>0)
        smoothed = np.where(edit, np.rint(current + np.clip(target-current,-3700,3700)*fade*extent*.91), current)
        if key == "guanzhong":
            dry = (smoothed >= w.level) & ~w.wet & w.land
            mountains = (logic.ground_ids[w.local] == 8) & (w.types == 2)
            basis = dry & ~mountains & (smoothed < 21000)
            density = gaussian(basis.astype("f4"), 29)
            weight = .90 * eased(ndi.distance_transform_edt(~guard)/10) * eased((w.boundary+7)/10)
            weight *= eased(ndi.distance_transform_edt(dry)/7) * eased((23500-smoothed)/3400)
            for _ in range(3):
                trend = gaussian(smoothed*basis, 29) / np.maximum(density, .001)
                target = np.where(density >= .05, trend, smoothed)
                updated = np.rint(np.maximum(w.level+20, smoothed + weight*np.clip(target-smoothed,-4400,4400)))
                smoothed = np.where(dry & ~guard & ~mountains, updated, smoothed)
        assert np.array_equal(current < w.level, smoothed < w.level)
        assert np.array_equal(current[guard], smoothed[guard])
        report[key] = int((current != smoothed).sum())
        dest[:] = smoothed.astype("u2")
    height.flush()
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("scope", choices=("pilot", "full"))
    ap.add_argument("--directory", type=Path, required=True)
    ap.add_argument("--settlement-footprints", type=Path)
    args = ap.parse_args()
    dest = args.directory.resolve()
    if not dest.is_relative_to(OUT):
        ap.error("Output must be inside this task's out/")
    dest.mkdir(parents=True, exist_ok=True)
    footprints = np.load(args.settlement_footprints) if args.settlement_footprints else None
    with Packs(base_paths()) as packs:
        campaign = Campaign(packs, "xiyu_attila_map")
        hq = np.lib.format.open_memmap(dest / "height.npy", mode="w+", dtype="u2", shape=campaign.height().shape)
        hq[:] = campaign.height()
        terrain = Terrain(campaign)
        logic = Map(campaign)
        logic.read_release_causes(EAST_HEX_METADATA)
        metrics = {}
        boxes = PILOTS if args.scope == "pilot" else {"east_asia": FULL}
        if args.scope == "full":
            # Gaochang is the one dry-pad check west of the main build area.
            # Scan and patch its own local land without extending the sculpt.
            boxes["gaochang_pad"] = (1256, 1270, 552, 566)
        for key, box in boxes.items():
            win = Window(terrain, logic, box, settlement_footprints=footprints)
            land = {} if key == "gaochang_pad" else sculpt_land(win, logic, full_pass=args.scope=="full")
            shore = {} if key in ("qinling_guanzhong", "gaochang_pad") else reshape_shore(
                win, logic, soften_banks=args.scope=="full")
            cities = dry_settlements(win)
            clipped = np.clip(np.rint(win.working), 0, 65535).astype("u2")
            if np.any(clipped[win.guard] != win.height[win.guard]):
                raise ValueError(f"Protected elevation changed in {key}")
            hq[win.y0:win.y1, win.x0:win.x1] = clipped
            metrics[key] = {"bounds": box, "land": land, "shore": shore, "cities": cities,
                            "changed_pixels": int((clipped != win.height).sum()),
                            "protected_pixels": int(win.guard.sum())}
            print(key, metrics[key], flush=True)
            del win
        hq.flush()
        write_json(dest / "height_report.json", metrics)


if __name__ == "__main__":
    main()

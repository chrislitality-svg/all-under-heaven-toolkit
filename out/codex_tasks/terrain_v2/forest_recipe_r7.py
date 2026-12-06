"""Forest placement for the 天下大同 east, ported from WM Round 8
(../canming/codex_tasks/cx_map_forest_mosaic/forest_recipe.py, called from tools/step1_map/full_dryrun_p3_art.py build_trees).

What is the same as WM: the preference field (hills, rain hills, north woodland, river banks, meadows, crags, tree line,
aridity), the patch pattern from three noise scales, the cuts of oversized patches with wavy openings, the glades inside big
patches, the plain-cover cap, feathered depth (1-3 clumps per cell by depth), the species rule by depth / cold / latitude.

What changed for this map (all in hex units, arrays [y south-up, x]):
  * heights: WM's thresholds are in its own height units (sea 3522). Our heights are mapped onto WM's land-height
    distribution by quantile matching (height_map_to_wm), so "plain < 6700", "tree line 20.8k-32.6k" keep their meaning.
  * water: our main-map water rule (h < 3522 or h < 4 x sea surface) instead of a fixed 3522, per pixel.
  * climate boxes: same lon/lat numbers as WM (same real geography), plus what WM's map does not have:
      taiga north of ~49 N and on the Mongolian mountains above ~47 N (conifer, not arid);
      Korea and Japan follow the same rules (north = lon > 119.3 and lat > 39-40 -> NE woodland);
      far south (lat < 24) keeps WM's warm (mediterranean) share.
  * plain guards are rebuilt from height / slope / lon / lat (WM used its PPD classes).
  * a single score offset is calibrated so the non-grass tree count meets a target density (vanilla main).
r5 (look_r2 verdicts, 12-03): latitude treeline (Sichuan rims were above it, so the basin floor took the forest),
relative-relief preference (rims/ridges over basin floors), arid_extra from ground_step zones (no clumps in the Gobi
sand), unbroken taiga (no splits/glades, smooth pattern)."""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

CROSS = ndi.generate_binary_structure(2, 1)
EIGHT = ndi.generate_binary_structure(2, 2)


@dataclass(frozen=True)
class Settings:
    seed: int = 16281203
    road_clear: float = 1.55          # brief: none within 1.5 hex of roads
    town_clear: float = 3.10          # brief: none within 3 hex of towns
    slot_clear: float = 1.35
    farm_reach: float = 5.75
    hill_bias: float = 0.19
    northeast_bias: float = 2.18      # WM full_dryrun_p3_art Settings(northeast_bias=2.18)
    plain_patch_max: int = 35
    legacy_plain_patch_max: int = 75
    legacy_plain_cover_max: float = 0.172
    hill_patch_max: int = 450         # WM p3: 450
    glade_spacing_area: int = 235     # WM p3: 235
    treeline_start: float = 20800.0
    treeline_end: float = 32600.0
    offset: float = 0.0               # calibrated: added to the score
    cold_lo: float = 15000.0          # WM 11500: conifers start higher here (brief: conifers only above the tree line / NE)
    cold_hi: float = 26000.0          # WM 24800
    north_cold: float = 0.62          # WM 0.86: NE dark share 75% -> vanilla Germania/Caucasus/Baltic mean 65%


def _blend(field, lo, hi):
    t = np.clip((field - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def _noise(rng, shape, sigma):
    a = ndi.gaussian_filter(rng.standard_normal(shape, dtype=np.float32), sigma)
    return (a - a.mean()) / max(float(a.std()), 1e-6)


def _distance(points, targets):
    targets = np.asarray(targets, dtype=float).reshape(-1, 2)
    if not len(targets):
        return np.full(len(points), np.inf)
    return cKDTree(targets).query(points, workers=1)[0]


def cell_distance(mask):
    return ndi.distance_transform_edt(~mask) if mask.any() else np.full(mask.shape, np.inf)


def height_map_to_wm(ours_land, wm_land):
    """Quantile map: our land heights -> WM land heights (101 quantiles, linear in between)."""
    q = np.linspace(0, 100, 101)
    src = np.percentile(ours_land, q)
    dst = np.percentile(wm_land, q)
    src = np.maximum.accumulate(src + np.arange(101) * 1e-3)
    return lambda h: np.interp(h, src, dst)


def _split_large(forest, scope, max_size, drift, *, connectivity):
    """Cut only oversized components, with a wavy opening along their long axis (WM verbatim)."""
    while True:
        labels, _ = ndi.label(forest & scope, connectivity)
        sizes = np.bincount(labels.ravel())
        sizes[0] = 0
        large = np.flatnonzero(sizes > max_size)
        if not len(large):
            return
        boxes = ndi.find_objects(labels)
        for idx in large:
            box = boxes[idx - 1]
            is_patch = labels[box] == idx
            y, x = np.nonzero(is_patch)
            yy, xx = np.indices(is_patch.shape)
            cut = yy if np.ptp(y) >= np.ptp(x) else xx
            offset = cut + 1.3 * np.clip(drift[box], -2, 2)
            centre = np.median(offset[is_patch])
            width = 1.65 if max_size <= 100 else 2.15
            forest[box] &= ~(is_patch & (np.abs(offset - centre) <= width))


def _cut_glades(forest, height, slope, signal, spacing_area):
    glades = np.zeros_like(forest)
    labels, _ = ndi.label(forest, CROSS)
    sizes = np.bincount(labels.ravel())
    for idx, box in enumerate(ndi.find_objects(labels), 1):
        if box is None or sizes[idx] < 85:
            continue
        patch = labels[box] == idx
        wall = np.pad(patch, 1)
        deep = ndi.distance_transform_edt(wall)[1:-1, 1:-1]
        ys, xs = np.indices(patch.shape)
        crest = height[box] - ndi.gaussian_filter(height[box], 3)
        rank = signal[box] - slope[box] / 185 - crest / 2400
        rank = np.where(deep >= 3.65, rank, -np.inf)
        for _ in range(1 + (sizes[idx] - 85) // spacing_area):
            cy, cx = np.unravel_index(np.argmax(rank), rank.shape)
            if not np.isfinite(rank[cy, cx]):
                break
            sign = np.clip(signal[box][cy, cx], -1, 1)
            dist = ((xs - cx) / (1.9 + 0.25 * sign)) ** 2 + ((ys - cy) / (1.45 - 0.2 * sign)) ** 2
            glades[box] |= (dist < 1.05 + 0.22 * np.clip(signal[box], -1, 1)) & patch
            rank[(xs - cx) ** 2 + (ys - cy) ** 2 < 10 ** 2] = -np.inf
    return glades


def _limit_plain_cover(forest, scope, maximum, preference):
    excess = int(np.count_nonzero(forest & scope)) - int(maximum * scope.sum())
    if excess <= 0:
        return
    labels, n = ndi.label(forest & scope, EIGHT)
    ids = np.arange(1, n + 1)
    areas = np.bincount(labels.ravel())[1:]
    order = np.argsort(ndi.mean(preference, labels, ids), kind="stable")
    first_enough = np.searchsorted(np.cumsum(areas[order]), excess)
    clear = np.zeros(n + 1, bool)
    clear[ids[order[:first_enough + 1]]] = True
    forest &= ~clear[labels]


POOLS = ("light", "medium", "dense", "warm", "conifer", "mixed")


def _styles(rng, de, v, lat):
    """WM _models species rule: conifer and mixed share grow with cold v; broadleaf light/medium/dense by depth;
    warm (mediterranean) south of 26.5 N in deep cells."""
    r = rng.random(len(de))
    conifer = 0.82 * v ** 1.45 * (0.46 + 0.54 * _blend(de, 0.8, 3.7))
    mixed = np.minimum(0.38, v * (0.87 - 0.48 * v))
    # broadleaf split re-weighted to vanilla temperate windows (gaul medium 47 / dense 24 / light 11, britain 32 / 40 / 28):
    # WM had light 0.66 at the edge, which made our small clumps mostly pale `light`.
    u = rng.random(len(de))
    p_light = 0.30 - 0.18 * _blend(de, 1, 3.4)
    p_dense = 0.12 + 0.30 * _blend(de, 1.5, 3.4)
    broad = np.where(u < p_light, "light", np.where(u < p_light + p_dense, "dense", "medium"))
    # warm south: vanilla Mediterranean windows are ~85 % mediterranean_*; WM gave 21 % in deep cells south of 26.5 N
    p_warm = np.where(lat < 27.5, 0.22 + 0.43 * (1 - _blend(lat, 23.5, 27.0)), 0.0)
    broad = np.where(rng.random(len(de)) < p_warm, "warm", broad)
    return np.where(r < conifer, "conifer", np.where(r < conifer + mixed, "mixed", broad))


@dataclass
class Fields:
    height: np.ndarray      # mapped to WM units, per hex
    slope: np.ndarray
    wet_cell: np.ndarray    # any visible water in the hex
    lon: np.ndarray
    lat: np.ndarray


def zones(F: Fields):
    """Plain guards and report zones (rebuilt; WM's legacy_zones used PPD classes)."""
    h, s, lon, lat = F.height, F.slope, F.lon, F.lat
    land = ~F.wet_cell
    steppe = ((lat > 41.2) & (lon < 118.2)) | ((lon < 103.5) & (lat > 34.5))
    steppe |= (lon >= 105.5) & (lon <= 111.5) & (lat >= 37.5) & (lat <= 41.2)
    low = (h < 6800) & (s < 30)
    ne = land & (lon >= 121.8) & (lat >= 39.8) & ~low
    liao = land & (lon >= 119.5) & (lon <= 125.0) & (lat >= 40.3) & (lat <= 43.8) & (h < 5600) & ~steppe
    agri = land & low & ~steppe & ~liao & (lat >= 29) & (lat < 40.3) & (lon >= 110) & (lon < 122.5)
    south = land & (lat < 33.5) & ~agri & ~steppe
    korea_japan = land & (lon >= 124.5) & (lat < 43)
    return dict(steppe=land & steppe, agri_plain=agri, liaohe_plain=liao, south_hills=south, ne_forest=ne,
                korea_japan=korea_japan)


def build_forest(F: Fields, *, eligible, road_xy, town_xy, slot_xy, keep_xy=(), keep_r=(), settings=Settings(),
                 count_only=False, offset_field=None, arid_extra=None, basin_floor=None, rim=None):
    """Return (points [x, y] hex south-up, style names, density per hex, forest mask, diagnostics).
    eligible: hexes where the recipe may plant (scope & land & not river/water); everything else stays empty."""
    shape = eligible.shape
    rng = np.random.default_rng(settings.seed)
    height, slope, lon, lat = F.height, F.slope, F.lon, F.lat
    crest = height - ndi.gaussian_filter(height, 5.0)
    d_water = cell_distance(F.wet_cell)

    elig = eligible & ~F.wet_cell & (d_water > 1)
    y, x = np.nonzero(elig)
    grid_points = np.column_stack((x + 0.5, y + 0.5))
    town = np.full(shape, np.inf, dtype=np.float32)
    road = town.copy()
    slot = town.copy()
    town[y, x] = _distance(grid_points, town_xy)
    road[y, x] = _distance(grid_points, road_xy)
    slot[y, x] = _distance(grid_points, slot_xy)
    allowed = elig & (town > settings.town_clear) & (road > settings.road_clear) & (slot > settings.slot_clear)
    allowed &= (height < settings.treeline_end) & (slope < 610)

    drift = _noise(rng, shape, 3.1)
    broad = _noise(rng, shape, 8.0)
    fine = _noise(rng, shape, 1.1)
    hill = np.maximum(_blend(slope, 12, 80), _blend(height, 5400, 9900) * 0.85)
    mountain = _blend(height, 9500, 14500)
    north = _blend(lon + 0.32 * broad, 119.3, 122.0) * _blend(lat + 0.18 * broad, 39.0, 40.1)
    # taiga (not in WM's map): Siberia north of ~49 N everywhere, Mongolian mountains (Khangai, Khentii) above ~47 N
    taiga = np.maximum(_blend(lat + 0.25 * broad, 48.5, 50.0),
                       _blend(lat + 0.25 * broad, 46.5, 48.0) * np.maximum(_blend(slope, 15, 60), mountain))
    north = np.maximum(north, taiga)
    warm_hills = 1 - _blend(lat, 30.5, 34.5)
    arid = np.maximum.reduce((
        _blend(lat, 40.2, 41.3) * (1 - _blend(lon, 118.0, 119.3)),
        _blend(lat, 33.8, 34.7) * (1 - _blend(lon, 103.5, 104.3)),
        _blend(lon, 104.9, 105.6) * (1 - _blend(lon, 111.4, 112.3))
        * _blend(lat, 36.9, 37.6) * (1 - _blend(lat, 41.2, 42.0)),
    ))
    if arid_extra is not None:
        arid = np.maximum(arid, arid_extra)
    arid = arid * (1 - taiga)
    crags = _blend(slope, 245, 565)
    # treeline rises to the south (r5): at 30.7 N the Sichuan rim (mapped ~21000) was above treeline_start
    tl_shift = np.clip(36.0 - lat, 0, 12) * 550.0
    treeline = _blend(height + 0.70 * np.maximum(crest, 0) - tl_shift, settings.treeline_start, settings.treeline_end)
    # position inside the local relief (0 = floor, 1 = rim/ridge), 25-hex window (r5: forests on rims and ridges)
    lmin = ndi.gaussian_filter(ndi.minimum_filter(height, size=25), 6)
    lmax = ndi.gaussian_filter(ndi.maximum_filter(height, size=25), 6)
    relpos = np.clip((height - lmin) / (lmax - lmin + 2500.0), 0, 1)
    low_valley = (1 - _blend(slope, 18, 70)) * (1 - _blend(crest, -600, 500))
    river_d = d_water  # rivers with water surface count; decal-only rivers are excluded via `eligible` already
    bank = _blend(river_d, 0.9, 2.7) * (1 - _blend(river_d, 7.0, 13.0))
    meadow = (1 - _blend(river_d, 2.0, 4.5)) * low_valley
    farm_zone = (town <= settings.farm_reach + 0.65 * np.clip(drift, -1, 1)) & (slope < 47)
    road_edge = 1 - _blend(road, settings.road_clear, settings.road_clear + 1.8)

    upland = np.maximum(_blend(slope, 12, 65), _blend(height, 5150, 7500))
    northern_woodland = north * (0.40 + 0.60 * upland)
    plains = (slope < 29) & (height < 6700) & (northern_woodland < 0.68)
    northeast_hills = north * np.maximum(_blend(slope, 13, 44), _blend(height, 4900, 5550))
    northeastern_lowland = north * (1 - _blend(height, 5040, 5620)) * (1 - _blend(slope, 12, 42))
    rain_hills = warm_hills * np.maximum(hill, _blend(height, 4890, 5500) * 0.80)
    southern_shoulder = (1 - _blend(lat, 32.5, 35.0)) * _blend(height, 4750, 5770)
    preference = (-1.62 + 1.33 * hill + 0.64 * mountain + 1.16 * rain_hills
                  + 1.49 * northern_woodland + settings.hill_bias * hill + settings.northeast_bias * northeast_hills
                  - 0.21 * northeastern_lowland + 0.43 * southern_shoulder
                  + 0.53 * bank - 0.98 * meadow - 0.25 * road_edge - 0.92 * crags - 2.05 * treeline
                  - 3.35 * arid + 1.10 * (relpos - 0.35) * (1 - taiga))
    # r6 (look_r2 L03): Sichuan basin floor is farmed and open, forest stays on the rims
    if basin_floor is not None:
        preference = preference - 3.2 * basin_floor
    # r7: plateau-edge rims stay forested well above the generic treeline (the treeline term is -2.05)
    if rim is not None:
        preference = preference + 1.7 * rim
    pattern = (0.62 * drift + 0.65 * broad + 0.24 * fine)
    northern_pattern = (0.74 * drift + 0.38 * broad + 0.60 * fine)
    pattern = pattern * (1 - north) + northern_pattern * north
    pattern = np.where(plains, 0.52 * drift + 0.22 * broad + 0.54 * fine, pattern)
    # taiga: continuous conifer bands (vanilla Russian taiga), so a smooth pattern there
    pattern = pattern * (1 - taiga) + (0.30 * drift + 0.95 * broad + 0.08 * fine) * taiga
    score = preference + pattern + settings.offset + (0.0 if offset_field is None else offset_field)
    forest = allowed & ~farm_zone & (score > 0)
    if count_only:
        return score - settings.offset - (0.0 if offset_field is None else offset_field), allowed & ~farm_zone, \
            dict(arid=arid, taiga=taiga, north=north, treeline=treeline, relpos=relpos)
    Z = zones(F)
    _split_large(forest, plains, settings.plain_patch_max, drift, connectivity=EIGHT)
    guards = (Z["agri_plain"], Z["liaohe_plain"])
    _split_large(forest, np.logical_or.reduce(guards), settings.legacy_plain_patch_max, drift, connectivity=EIGHT)
    taiga_m = taiga > 0.5
    _split_large(forest, ~taiga_m, settings.hill_patch_max, fine, connectivity=CROSS)
    for scope in guards:
        _limit_plain_cover(forest, scope, settings.legacy_plain_cover_max, score)
    glades = _cut_glades(forest, height, slope, fine, settings.glade_spacing_area)
    forest &= ~(glades & ~taiga_m)

    depth = ndi.distance_transform_edt(forest)
    y, x = np.nonzero(forest)
    core = _blend(depth[y, x], 1.05, 3.8)
    copies = 1 + (rng.random(len(y)) < 0.70 * core) + (rng.random(len(y)) < 0.20 * core)
    y, x = np.repeat(y, copies), np.repeat(x, copies)
    centre = np.column_stack((x + 0.5, y + 0.5))
    points = centre + rng.uniform(-0.35, 0.35, centre.shape)
    unsafe = (_distance(points, road_xy) <= settings.road_clear)
    unsafe |= (_distance(points, town_xy) <= settings.town_clear)
    unsafe |= (_distance(points, slot_xy) <= settings.slot_clear)
    points[unsafe] = centre[unsafe]
    cold = np.maximum(settings.north_cold * north + 0.14 * taiga, _blend(height, settings.cold_lo, settings.cold_hi)) * (1 - 0.33 * warm_hills)
    cold = np.clip(cold + 0.065 * drift - 0.10 * low_valley, 0, 1)
    style = _styles(rng, depth[y, x], cold[y, x], lat[y, x])
    # r7 (look_r6 L10: taiga read as scattered broadleaf clumps): inside the taiga only spruce (72 %) and spruce mix
    tg = taiga[y, x] > 0.5
    style = np.where(tg, np.where(rng.random(len(style)) < 0.72, "conifer", "mixed"), style)
    diag = dict(forest_hex=int(forest.sum()), glade_hex=int(glades.sum()), farm_hex=int((farm_zone & elig).sum()),
                zones={k: int(v.sum()) for k, v in Z.items()},
                cover={k: round(float(forest[v].mean()), 3) if v.any() else None for k, v in Z.items()})
    return points, style, forest, Z, diag


def region_offsets(score, ok, region, want_hex):
    """Per region r: the offset that leaves want_hex[r] hexes with score + offset > 0 among `ok` hexes of r."""
    off = {}
    for r, want in want_hex.items():
        vals = np.sort(score[ok & (region == r)])[::-1]
        if not len(vals):
            off[r] = 0.0
            continue
        k = int(np.clip(want, 0, len(vals) - 1))
        off[r] = 9.0 if k >= len(vals) - 1 else (-9.0 if k == 0 else float(-0.5 * (vals[k - 1] + vals[k])))
    return off

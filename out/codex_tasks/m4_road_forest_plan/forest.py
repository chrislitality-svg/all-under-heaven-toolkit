"""Continuous irregular rings, transverse road clearances, and short connecting belts."""
from itertools import combinations

import numpy as np

from inputs import EAST, H, SEAM, W, cut, grow, hd, hex_disk, mask_at, physical
from measure import radial, runs
from routing import labels

OPEN_RADIUS = 8
GAP_RADIUS = 2


def smooth_ring(town, idx, dist):
    y, x = idx
    X, Y = physical(x, y)
    a, b = physical(*town.pos)
    theta = np.arctan2(Y - b, X - a)
    phase = town.pos[0] * .94 + town.pos[1] * 1.63
    # Broad variations along the arc produce linked groves and open fields.
    # No cell-level noise, so individual tree dots do not become an input.
    r = 14.6 + 3.8 * np.cos(theta + phase) + 2.1 * np.cos(2 * theta - 2.7 * phase)
    r += .65 * np.sin(4 * theta + .6 * phase)
    return abs(dist - r), theta


def connectors(towns, eligible, existing, ring):
    """The shoulder of a local city pair can join two ring arcs across open land."""
    demand = np.zeros((H, W), bool)
    pairs = []
    for i, j in combinations(range(len(towns)), 2):
        length = hd(towns[i].pos, towns[j].pos)
        if 22 <= length <= 51:
            pairs.append((length, i, j))
    old_or_new = existing | ring
    for length, i, j in sorted(pairs):
        a, b = towns[i].pos, towns[j].pos
        if any(max(hd(a, t.pos), hd(b, t.pos)) < length for t in towns if t.pos not in (a, b)):
            continue
        A, B = np.asarray(physical(*a)), np.asarray(physical(*b))
        delta = B - A
        norm = np.linalg.norm(delta)
        along = delta / norm
        side = np.array([-along[1], along[0]])
        ends = sorted((a, b))
        x0 = max(SEAM, ends[0][0] - 12)
        x1 = min(W, ends[1][0] + 13)
        y0 = max(0, min(a[1], b[1]) - 12)
        y1 = min(H, max(a[1], b[1]) + 13)
        box = cut((x0, x1, y0, y1))
        yy, xx = np.mgrid[y0:y1, x0:x1]
        X, Y = physical(xx, yy)
        S = (X - A[0]) * along[0] + (Y - A[1]) * along[1]
        T = (X - A[0]) * side[0] + (Y - A[1]) * side[1]
        available = eligible[box] | existing[box]
        choices = []
        for offset in (-10, -7, 7, 10):
            midline = offset + 1.7 * np.sin(S / norm * np.pi)
            stripe = (np.abs(T - midline) <= 1.55) & (S >= 8) & (S <= norm - 8)
            near_a = stripe & (S <= norm / 2) & old_or_new[box]
            near_b = stripe & (S >= norm / 2) & old_or_new[box]
            if not (np.any(near_a) and np.any(near_b)):
                continue
            lo = max(8, float(S[near_a].max()) - .45)
            hi = min(norm - 8, float(S[near_b].min()) + .45)
            if hi - lo < 2:
                continue
            stripe &= (S >= lo) & (S <= hi)
            kept = stripe & available
            if kept.sum() < .8 * stripe.sum():
                continue
            if any(not np.any(kept & (S >= s - .5) & (S < s + .5)) for s in np.arange(lo + 1, hi, 1.)):
                continue
            add = kept & eligible[box] & ~old_or_new[box]
            if add.sum() >= 4:
                choices.append((int(add.sum()), add))
        if choices:
            demand[box] |= min(choices, key=lambda v: v[0])[1]
    return demand


def forest_plan(g, towns, edges, rivers, fords):
    east = g['cls'] != 255
    land = g['land'] & east & ~np.isin(g['cls'], [9, 12])
    road = mask_at({p for e in edges for p in e.path})
    corridor = road.copy()
    for _ in range(GAP_RADIUS):
        corridor = grow(corridor)
    zone = np.zeros((H, W), bool)
    for t in towns:
        idx, dist, _, _ = radial(g, t)
        zone[idx] |= dist < OPEN_RADIUS
        for x, y in hex_disk(t.pos, OPEN_RADIUS):
            zone[y, x] = True
    footprint = ((g['slot'] >= 0) | g['sprawl']) & land
    keep_open = ((zone | corridor | footprint) & land) | road
    eligible = land & (g['slot'] < 0) & ~g['sprawl'] & ~g['imp']
    eligible &= np.isin(g['cls'], [0, 3]) & ~g['old'] & ~keep_open
    eligible &= ~rivers['blocked'] & ~mask_at(fords)
    existing = g['wood'] & ~keep_open & land
    raw = np.zeros((H, W), bool)
    for t in towns:
        idx, dist, _, land_here = radial(g, t)
        radial_error, theta = smooth_ring(t, idx, dist)
        close = (dist >= 8) & (dist < 20) & land_here
        if not np.any(close):
            continue
        local_share = existing[idx][close].mean()
        # Thin the added band where local woods already carry it. Existing dense
        # stands remain part of the picture and are not repainted as new work.
        if local_share >= .245:
            continue
        half_width = np.clip(1.78 - 9.4 * local_share, .28, 1.70)
        varies = .38 * np.cos(3 * theta + t.pos[0]) + .2 * np.sin(5 * theta - t.pos[1])
        raw[idx] |= (radial_error <= half_width + varies) & (dist >= 8) & (dist < 22)
    ring = raw & eligible & ~existing
    bridge = connectors(towns, eligible, existing, ring)
    new = ring | bridge
    # Leave the smallest slivers as existing cover. Ring and belt pieces must
    # connect to an existing forest patch or contain at least four new hexes.
    patch = labels(new)
    counts = np.bincount(patch[new], minlength=1)
    new &= (counts[np.maximum(patch, 0)] >= 4) | grow(existing)
    out = np.zeros((H, W), np.uint8)
    out[keep_open] = 2
    out[new] = 1
    after = existing | new
    # Forest-bank support is required for a marker; aggregate along each road.
    near_forest = after.copy()
    for _ in range(4):
        near_forest = grow(near_forest)
    gaps = []
    for e in edges:
        mask = [raw[y, x] and near_forest[y, x] and not zone[y, x] for x, y in e.path]
        for s, width in runs(mask, 0):
            gaps.append((e.path[s + (width - 1) // 2], e.a, e.b))
    return out, after, gaps, dict(new=int(new.sum()), bridge=int((bridge & new).sum()),
                                 marked_open=int(keep_open.sum()), before_wood_in_open=int((g['wood'] & keep_open).sum()),
                                 dense_in_open=int((np.isin(g['cls'], [2, 5]) & keep_open).sum()),
                                 zone_forest_after=int((after & zone).sum()),
                                 nonforest_available=eligible, zone=zone, road=road, raw=raw)

"""Historical and local town links on the frozen, six-neighbour divider grid."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import heapq
from itertools import pairwise
import json
import math

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from inputs import (DIV, EAST, EVEN, H, ODD, RIVER_NAMES, SEAM, W, W23, cut,
                    grow, hd, hex_disk, inside, mask_at, nbr, physical, rows)
from readers.geo_v5 import to_cell

YANGTZE = '长江'
BYPASS = 4
MAX_DEGREE = 5


@dataclass
class Edge:
    a: int
    b: int
    kind: str
    reason: str
    path: list
    fords: list


def sample_line(points, step=.5):
    out = [np.asarray(points[0])]
    for a, b in pairwise(np.asarray(points)):
        n = max(1, math.ceil(float(np.linalg.norm(b - a)) / step))
        out.extend(a + (b - a) * (k / n) for k in range(1, n + 1))
    return np.asarray(out)


def np_slices(n, shift):
    return slice(max(0, shift), min(n, n + shift))


def labels(ok):
    """Connected components of the exact hex lattice, including diagonal parity."""
    size = ok.size
    ids = np.arange(size, dtype=np.int32).reshape(ok.shape)
    height, width = ok.shape
    a, b = [], []
    for d, (dx, dy) in enumerate(EVEN[:3]):
        for parity in (0, 1):
            if parity:
                dx, dy = ODD[d]
            y1, x1 = np_slices(height, -dy), np_slices(width, -dx)
            y2, x2 = np_slices(height, dy), np_slices(width, dx)
            same = (ids[y1, x1] % width) % 2 == parity
            good = same & ok[y1, x1] & ok[y2, x2]
            a.append(ids[y1, x1][good])
            b.append(ids[y2, x2][good])
    graph = sparse.coo_matrix((np.ones(sum(map(len, a)), dtype=np.int8),
                               (np.concatenate(a), np.concatenate(b))), shape=(size, size)).tocsr()
    _, c = connected_components(graph, directed=False)
    return np.where(ok, c.reshape(ok.shape), -1)


def astar(start, end, box, allowed, cell_cost, max_cost, guide=None):
    """Bounded weighted hex A*. Cost is >= 1, with admissible hex-distance heuristic."""
    x0, x1, y0, y1 = box
    if not allowed(start) or not allowed(end):
        return None
    a, b = end
    goal_r = b - a // 2

    def heuristic(p):
        x, y = p
        dq, dr = x - a, y - x // 2 - goal_r
        return max(abs(dq), abs(dr), abs(dq + dr))

    q = [(heuristic(start), 0., start)]
    dist, prev = {start: 0.}, {start: None}
    while q:
        _, d, p = heapq.heappop(q)
        if d != dist[p]:
            continue
        if p == end:
            path = []
            while p is not None:
                path.append(p)
                p = prev[p]
            return path[::-1]
        for next_p in nbr(p):
            x, y = next_p
            if not (x0 <= x < x1 and y0 <= y < y1) or not allowed(next_p):
                continue
            c = d + cell_cost[y, x]
            if guide is not None:
                c += guide[y - y0, x - x0]
            h = heuristic(next_p)
            if c + h > max_cost or c >= dist.get(next_p, math.inf):
                continue
            dist[next_p], prev[next_p] = c, p
            heapq.heappush(q, (c + h, c, next_p))
    return None


def chain_points(root, river_id):
    source = rows(root / 'out/glm_stage/east_geography/out/rivers.csv')
    points = sorted((r for r in source if r['river_id'] == river_id), key=lambda r: int(r['seq']))
    return [tuple(float(v) for v in to_cell(float(r['lat']), float(r['lon']))) for r in points]


def corridor_guide(guide, box):
    x0, x1, y0, y1 = box
    yy, xx = np.mgrid[y0:y1, x0:x1]
    return cKDTree(guide).query(np.column_stack((xx.ravel(), yy.ravel())))[0].reshape(yy.shape)


def river_rules(root, g):
    """Retain documented river-wall gaps; close Yangtze gaps outside two named sites."""
    folder = root / DIV / 's9'
    prev = np.load(folder / 'east_v20_final.npz')['cls']
    published = rows(root / 'out/share/plan/dividers09/final_v20/fords_v20.csv')
    csv_fords = {(int(r['col']), int(r['row'])): r['river'] for r in published}
    cls = g['cls']
    old_wall = np.zeros_like(cls, dtype=bool)
    old_wall[cut(EAST)] = prev == 10
    active_wall = cls == 10
    opened = old_wall & np.isin(cls, [0, 3, 4])
    raw_ferry = json.loads((root / W23 / 'geo_1110/ferry_cells.json').read_text())
    ferry = {n: tuple(round(v) for v in raw_ferry[n]) for n in ('采石渡', '京口渡')}

    # The lower river is wider than one cell and represented as water. Tie its
    # center to actual wet cells before closing dry discontinuities on the line.
    approx = chain_points(root, 'r_changjiang')
    box = (min(round(x) for x, _ in approx) - 14, max(round(x) for x, _ in approx) + 16,
           min(round(y) for _, y in approx) - 19, max(round(y) for _, y in approx) + 14)
    guide = corridor_guide(sample_line(approx), box)
    wet = g['sea'] | (cls == 9)
    evidence = wet | active_wall | old_wall | mask_at([p for p, name in csv_fords.items() if name == YANGTZE])
    cell_cost = np.where(evidence, 1., 6.)
    starts = tuple(round(v) for v in approx[0])
    end = min(((x, y) for x, y in hex_disk(tuple(round(v) for v in approx[-1]), 9) if wet[y, x]),
              key=lambda p: hd(p, tuple(round(v) for v in approx[-1])))
    center = astar(starts, end, box, lambda p: True, cell_cost, 10000, .65 * guide)
    assert center is not None
    center_mask = mask_at(center)

    # Class-10 and earlier wall cells near the traced channel remain attributable
    # to the Yangtze even where a town pad opened them.
    river_proof = active_wall | old_wall | mask_at(csv_fords)
    traced = grow(grow(center_mask))
    river_mask = center_mask | (traced & river_proof)
    # Published Yangtze fords outside the two named sites are explicitly closed.
    river_mask |= mask_at([p for p, name in csv_fords.items() if name == YANGTZE])
    named_radius = {site: mask_at(list(hex_disk(p, 3))) for site, p in ferry.items()}
    existing_dry = g['land'] & ~g['imp'] & np.isin(cls, [0, 3, 4])
    allowed_watercourse = river_mask & existing_dry & (named_radius['采石渡'] | named_radius['京口渡'])
    yang_block = river_mask & ~allowed_watercourse

    authorized = {p: name for p, name in csv_fords.items() if name != YANGTZE and not yang_block[p[1], p[0]]}
    for y, x in zip(*np.where(opened & existing_dry & ~yang_block)):
        authorized.setdefault((int(x), int(y)), '分隔層既有渡口')
    for y, x in zip(*np.where(allowed_watercourse)):
        authorized[int(x), int(y)] = next(site for site, sel in named_radius.items() if sel[y, x])
    ok = existing_dry & ~yang_block
    for x, y in authorized:
        if g['land'][y, x] and cls[y, x] == 10:
            ok[y, x] = True
    return ok, authorized, {
        'blocked': yang_block, 'center': center, 'ferry_sites': ferry, 'allowed_yangtze': allowed_watercourse,
        'opened': opened, 'nonground_center_cells': int((center_mask & ~evidence).sum()),
    }


def historical_routes(root, towns):
    routes = defaultdict(list)
    source = root / 'out/grok_tasks/t16_roads395/out/roads395.csv'
    for row in rows(source):
        if row['status_395_450'] != 'in use' or any(k in row['name_zh'] for k in ('江道', '外水')):
            continue
        routes[row['road_id']].append(row)
    position = np.asarray([t.pos for t in towns])
    out = defaultdict(list)
    for key, waypoints in routes.items():
        waypoints.sort(key=lambda r: int(r['waypoint_seq']))
        if len(waypoints) < 2:
            continue
        points = np.array([to_cell(float(r['lat']), float(r['lon'])) for r in waypoints], dtype=float)
        trace = sample_line(points)
        index = cKDTree(trace)
        match, projection = index.query(position)
        historic_names = {r['waypoint_name'] for r in waypoints}
        aliases = {'颍川': '许昌', '寿阳': '寿春', '吴郡': '吴县', '会稽': '山阴'}
        hits = sorted((int(projection[i]), i) for i, dist in enumerate(match)
                      if dist <= 5.5 or (dist <= 8.5 and
                      (towns[i].name in historic_names or aliases.get(towns[i].name) in historic_names)))
        for (left, a), (right, b) in pairwise(hits):
            if left == right:
                continue
            segment = trace[left:right + 1]
            d = hd(towns[a].pos, towns[b].pos)
            if len(segment) * .5 > d * 1.65 + 7:
                continue
            close = float(max(match[a], match[b]))
            out[tuple(sorted((a, b)))].append((close, waypoints[0]['name_zh'], key, segment))
    return {p: sorted(v, key=lambda r: (r[0], r[1])) for p, v in out.items()}


def route_network(root, g):
    towns = [t for t in g['towns'] if t.pos[0] >= SEAM]
    coords = [t.pos for t in towns]
    ok, fords, rivers = river_rules(root, g)
    comp = labels(ok)
    town_comp = [int(comp[y, x]) for x, y in coords]
    comp_towns = Counter(town_comp)
    comp_sizes = Counter(comp[ok].tolist())
    near = defaultdict(set)
    for i, pos in enumerate(coords):
        for p in hex_disk(pos, BYPASS):
            near[p].add(i)
    # Other settlements' main/secondary land slots are no-through areas.
    owner = {t.region: i for i, t in enumerate(towns)}
    yy, xx = np.where((g['slot'] >= 0) & g['land'] & (g['cls'] != 255))
    for y, x in zip(yy, xx):
        if int(g['reg'][y, x]) in owner:
            near[int(x), int(y)].add(owner[int(g['reg'][y, x])])
    town_join = grow((g['slot'] == 0) & g['land'])
    used = defaultdict(set)
    degree = Counter()
    edges = {}
    failed = {}
    ordinary_cost = 1. + .46 * (g['cls'] == 3) + .6 * grow(g['sea']) + .28 * grow(g['imp'])
    data = root / W23 / 'loop2/ref_08e/hexgeo.npz'
    with np.load(data) as geo:
        elev = np.zeros_like(ordinary_cost, dtype=np.float32)
        elev[:, int(geo['col0']):] = np.maximum(0, geo['elev'])
    # Prefer valley floors and low gradients, with a modest preference for a
    # usable part of the old corridor where it survives the divider checks.
    elev = ndimage.gaussian_filter(elev, .8)
    ridge = np.clip((elev - ndimage.uniform_filter(elev, 9)) / 180., 0, 3)
    slope = np.hypot(*np.gradient(elev))
    old_distance = ndimage.distance_transform_edt(~g['old'])
    ordinary_cost += .36 * ridge + .42 * np.minimum(slope / 145., 2.5)
    ordinary_cost += .13 * np.minimum(old_distance / 5., 1.)
    dists = np.array([[hd(a, b) for b in coords] for a in coords])
    hist = historical_routes(root, towns)
    pairs = sorted((int(dists[a, b]), a, b) for a in range(len(towns)) for b in range(a + 1, len(towns))
                   if town_comp[a] == town_comp[b] and town_comp[a] >= 0)
    relative = [(d, a, b) for d, a, b in pairs if not np.any((dists[a] < d) & (dists[b] < d)
                 & (np.arange(len(towns)) != a) & (np.arange(len(towns)) != b)
                 & (np.asarray(town_comp) == town_comp[a]))]
    preferred = {(a, b) for d, a, b in relative}
    conn = list(range(len(towns)))

    def rep(n):
        while n != conn[n]:
            n = conn[n]
        return n

    def route(a, b, mode, segment=None):
        start, finish = coords[a], coords[b]
        size = int(dists[a, b])
        endpoints = {a, b}
        border = 16 if mode == 'repair' else 10
        if mode == 'historical_detour':
            border = 24
        ext = 82 if mode == 'isolated' else min(55, max(border, size // (2 if mode == 'repair' else 4)))
        box = (max(SEAM, min(start[0], finish[0]) - ext), min(W, max(start[0], finish[0]) + ext + 1),
               max(0, min(start[1], finish[1]) - ext), min(H, max(start[1], finish[1]) + ext + 1))
        guide = None
        if segment is not None:
            guide = corridor_guide(segment, box)
        max_steps = math.ceil(size * (1.9 if mode == 'repair' else 1.55) + (10 if mode == 'repair' else 5))
        if mode == 'historical_detour':
            max_steps = math.ceil(size * 1.85 + 12)
        if mode == 'isolated':
            max_steps = 165
        history_radius = 19 if mode == 'historical_detour' else 12

        def passable(p):
            x, y = p
            if not ok[y, x]:
                return False
            if p in near and not near[p] <= endpoints:
                return False
            if p in used:
                if not (town_join[y, x] and used[p] & endpoints
                        and any(hd(p, coords[i]) <= 4 for i in used[p] & endpoints)):
                    return False
            return guide is None or guide[y - box[2], x - box[0]] <= history_radius

        guide_weight = .035 if mode == 'historical_detour' else .17
        penalty = None if guide is None else guide_weight * guide
        path = astar(start, finish, box, passable, ordinary_cost, max_steps * 1.65, penalty)
        if path is not None and len(path) - 1 <= max_steps:
            return path
        return None

    def add(a, b, mode, standby=False):
        if (a, b) in edges or max(degree[a], degree[b]) >= MAX_DEGREE:
            return False
        if town_comp[a] < 0 or town_comp[a] != town_comp[b]:
            return False
        if standby and (a, b) in failed:
            return False
        if mode.startswith('historical'):
            for _, name, key, segment in hist[a, b]:
                path = route(a, b, mode, segment)
                if path is not None:
                    reason = f'{name}（{key}），按 395–450 年在用的投影線位選路'
                    if mode == 'historical_detour':
                        reason += '，因凍結分隔層繞到既有通口'
                    break
            else:
                failed[a, b] = mode
                return False
        else:
            path = route(a, b, mode)
            if path is None:
                failed[a, b] = mode
                return False
            if mode == 'isolated':
                reason = '孤城補連：短線皆受屏障或城池阻隔，依六角距離逐對擴大搜尋，保留首條合規山谷路'
            elif (a, b) in preferred:
                reason = '相對鄰域：同一可通行陸地中，沒有第三座城同時比兩端彼此更近'
            else:
                reason = '補連：按同一可通行陸地內的六角距離，由近至遠取第一條合規路'
        edges[a, b] = Edge(a, b, 'historical' if mode.startswith('historical') else 'nearest',
                           reason, path, [p for p in path if p in fords])
        for p in path:
            used[p].update((a, b))
        degree.update((a, b))
        conn[rep(a)] = rep(b)
        return True

    for a, b in sorted(hist, key=lambda e: (hist[e][0][0], dists[e], e)):
        add(a, b, 'historical')
    for a, b in sorted(hist):
        if (a, b) not in edges:
            add(a, b, 'historical_detour')
    print(f'historical {len(edges)}/{len(hist)}', flush=True)
    # Connect components using local pairs first, then give cities a second
    # independent outlet when a natural neighbour and its full route fit.
    for _, a, b in relative:
        if rep(a) != rep(b):
            add(a, b, 'nearest')
    for d, a, b in pairs:
        if rep(a) != rep(b) and (degree[a] == 0 or degree[b] == 0) and d <= 145:
            add(a, b, 'repair')
    for d, a, b in pairs:
        if rep(a) != rep(b) and d <= 105:
            add(a, b, 'repair', standby=True)
    for i in range(len(towns)):
        if degree[i] or comp_towns[town_comp[i]] < 2:
            continue
        for d, a, b in (p for p in pairs if i in p[1:] and p[0] <= 62):
            if add(a, b, 'isolated'):
                break
    for d, a, b in relative:
        if min(degree[a], degree[b]) < 2 and max(degree[a], degree[b]) < 4 and d <= 85:
            add(a, b, 'nearest', standby=True)
    for d, a, b in pairs:
        if min(degree[a], degree[b]) < 2 and max(degree[a], degree[b]) < 3 and d <= 48:
            add(a, b, 'nearest', standby=True)
    audit = {
        'towns': len(towns), 'historical_candidates': [[towns[a].key, towns[b].key] for a, b in hist],
        'unserved_historical': [{'a': towns[a].name, 'b': towns[b].name, 'name': hist[a, b][0][1]}
                                for a, b in hist if (a, b) not in edges or edges[a, b].kind != 'historical'],
        'components': [[towns[i].name for i in range(len(towns)) if rep(i) == key] for key in sorted({rep(i) for i in range(len(towns))})],
        'unserved': [{'town': towns[i].name, 'pos': coords[i], 'walkable_component_cells': comp_sizes[town_comp[i]],
                      'towns_in_component': comp_towns[town_comp[i]]} for i in range(len(towns)) if degree[i] == 0],
        'passable_town_components': sorted(comp_towns.values(), reverse=True),
        'ford_names': sorted({fords[p] for e in edges.values() for p in e.fords}),
        'yangtze_candidates': {name: [p for p, k in fords.items() if k == name] for name in rivers['ferry_sites']},
        'yangtze_center_indirect': rivers['nonground_center_cells'],
    }
    print('edges', len(edges), 'degree', sorted(Counter(degree[i] for i in range(len(towns))).items()),
          'components', list(map(len, audit['components'])), 'unserved', audit['unserved'], flush=True)
    return towns, list(edges.values()), ok, fords, rivers, audit

#!/usr/bin/env python3
"""Rebuild the requested maps, plans and measurement report without writing to source files."""
import argparse
from collections import Counter, defaultdict
import csv
from itertools import pairwise
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from forest import forest_plan
from inputs import (EAST, HERE, IMP, ROOT, SAMPLE, SEAM, cut, grow, hd, inside,
                    load, mask_at)
from measure import (baseline, cross_sections, path_stats, profiles, quantiles,
                     radial, ring_runs, road_graph, road_metrics)
from render import find_font, render_map
from report import write_report, write_rules
from routing import BYPASS, route_network


def write_csv(path, columns, records):
    with path.open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        writer.writerows(records)


def write_json(path, contents):
    path.write_text(json.dumps(contents, ensure_ascii=False, indent=2, default=int) + '\n', encoding='utf-8')


def key(e, towns):
    return towns[e.a].key, towns[e.b].key


def edge_csv(path, edges, towns):
    def record(e):
        a, b = towns[e.a], towns[e.b]
        return (*key(e, towns), a.name, b.name, e.kind, e.reason,
                hd(a.pos, b.pos), ';'.join(f'{x},{y}' for x, y in e.fords))

    write_csv(path, ('town_key_a', 'town_key_b', 'name_a', 'name_b', 'kind', 'reason', 'hex_distance', 'ford_cells'),
              (record(e) for e in sorted(edges, key=lambda e: key(e, towns))))


def validate(g, towns, edges, passable, fords, rivers, belts, after, gaps):
    graph = defaultdict(set)
    degree = Counter()
    counts = Counter()
    for e in edges:
        first, last = towns[e.a], towns[e.b]
        assert e.path[0] == first.pos and e.path[-1] == last.pos
        assert len(e.path) == len(set(e.path))
        other = [t for t in towns if t not in (first, last)]
        degree.update((e.a, e.b))
        for p, q in pairwise(e.path):
            assert hd(p, q) == 1
            graph[p].add(q)
            graph[q].add(p)
        assert e.fords == [p for p in e.path if p in fords]
        for x, y in e.path:
            assert passable[y, x] and inside((x, y), EAST)
            assert not g['sea'][y, x] and not rivers['blocked'][y, x]
            assert (g['cls'][y, x] not in IMP and not g['imp'][y, x]) or (x, y) in fords
            assert all(hd((x, y), t.pos) > BYPASS for t in other)
            assert all(g['slot'][y, x] < 0 or g['reg'][y, x] != t.region for t in other)
            if rivers['allowed_yangtze'][y, x]:
                assert fords[x, y] in ('采石渡', '京口渡')
            if (x, y) in fords:
                counts[fords[x, y]] += 1
    assert max(degree.values()) <= 5
    assert np.all(belts[:, :SEAM] == 0)
    new = belts == 1
    assert np.all(~new | (np.isin(g['cls'], [0, 3]) & g['land'] & ~g['imp'] &
                          (g['slot'] < 0) & ~g['sprawl'] & ~g['old'] & ~mask_at(graph) &
                          ~rivers['blocked'] & ~mask_at(fords)))
    edge_lookup = {(e.a, e.b): set(e.path) for e in edges}
    assert all(p in edge_lookup[a, b] and belts[p[1], p[0]] == 2 for p, a, b in gaps)
    assert all(belts[y, x] == 2 and not after[y, x] for x, y in graph)
    return graph, degree, counts


def planned_stats(g, towns, edge_list, graph, degree, after, box, gaps):
    in_scope = [i for i, t in enumerate(towns) if inside(t.pos, box)]
    subset = [towns[i] for i in in_scope]
    touching = [e for e in edge_list if any(inside(p, box) for p in e.path)]
    road = road_metrics(graph, grow(g['slot'] == 0), lambda p: inside(p, box))
    old_graph, _ = road_graph(g['road'])
    before = road_metrics(old_graph, grow(g['slot'] == 0), lambda p: inside(p, box))
    local = {}
    for i in in_scope:
        t = towns[i]
        idx, r, angle, land = radial(g, t)
        ring = (r >= 8) & (r < 20) & land
        wooded = ring & after[idx]
        local[t.key] = {'name': t.name, 'pos': t.pos, 'degree': degree[i], 'land_cells_8_20': int(ring.sum()),
                         'forest_share_8_20': round(float(wooded.sum() / ring.sum()), 4) if ring.any() else None,
                         'directions_8_20': int(len(np.unique(angle[wooded])))}
    return {
        'n': len(subset), 'edges': dict(Counter(e.kind for e in touching)), 'roads': road, 'before_roads': before,
        'degree': dict(sorted(Counter(degree[i] for i in in_scope).items())),
        'straightness': [quantiles(v) for v in zip(*(path_stats(e.path) for e in touching))],
        'forest': profiles(g, subset, after), 'before_forest': profiles(g, subset, g['wood']),
        'ring': ring_runs(g, subset, after), 'widths': cross_sections(g, (e.path for e in touching), after),
        'gaps': sum(inside(p, box) for p, _, _ in gaps), 'towns': local,
    }


def generate(root, font, output):
    g = load(root)
    metrics = baseline(g)
    towns, edges, passable, fords, rivers, routing = route_network(root, g)
    belts, after, gaps, forest = forest_plan(g, towns, edges, rivers, fords)
    graph, degree, crossings = validate(g, towns, edges, passable, fords, rivers, belts, after, gaps)
    assert forest['zone_forest_after'] == 0
    for alias, box, scale, title in (('sample', SAMPLE, 10, '中原樣區'), ('east', EAST, 4, '東部全圖')):
        subset = [e for e in edges if any(inside(p, box) for p in e.path)]
        edge_csv(output / f'edges_{alias}.csv', subset, towns)
        np.save(output / f'belts_{alias}.npy', belts if alias == 'east' else belts[cut(box)])
        render_map(output / f'plan_{alias}.png', box, g, towns, edges, belts, after, gaps, fords, scale, font, title)
        values = planned_stats(g, towns, edges, graph, degree, after, box, gaps)
        values['new'] = int((belts[cut(box)] == 1).sum())
        values['open'] = int((belts[cut(box)] == 2).sum())
        assert values['roads']['loops_per_1000'] <= 1
        assert values['roads']['junctions'] == 0 and values['roads']['dead_ends'] == 0
        assert all(.16 <= p['share'] <= .30 and p['directions'] >= 7 for p in values['forest'][2:5])
        metrics[alias] = values
    write_csv(output / 'gaps_east.csv', ('col', 'row', 'edge'),
              ((x, y, '|'.join((towns[a].key, towns[b].key))) for (x, y), a, b in sorted(gaps)))
    write_json(output / 'paths_east.json', [
        {'town_key_a': towns[e.a].key, 'town_key_b': towns[e.b].key, 'path': e.path,
         'ford_names': [{'cell': p, 'name': fords[p]} for p in e.fords]}
        for e in sorted(edges, key=lambda e: key(e, towns))])
    metrics['acceptance'] = {
        'complete_routes': True,
        'impassable_crossings_outside_fords': 0,
        'town_degree_1_5': not routing['unserved'],
        'forest_zone_cells_remaining': forest['zone_forest_after'],
        'forest_band_medians_8_20': True,
    }
    metrics.update(routing=routing, forest_design={k: v for k, v in forest.items() if not isinstance(v, np.ndarray)},
                   crossings=dict(sorted(crossings.items())))
    write_json(output / 'audit.json', metrics)
    write_rules(output / 'RULES.md', metrics)
    write_report(output / 'REPORT.md', metrics)
    print('Rebuilt both maps and verified frozen-layer routing, loops, gaps and open zones.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Read-only attila-map checkout')
    parser.add_argument('--font', help='CJK font path')
    args = parser.parse_args()
    font = find_font(args.font)
    root = args.root.resolve()
    # Stage within the task folder so a failed audit leaves the previous
    # coherent plan in place and never writes into the input tree.
    with TemporaryDirectory(prefix='.plan-', dir=HERE) as temporary:
        output = Path(temporary)
        generate(root, font, output)
        for item in output.iterdir():
            item.replace(HERE / item.name)


if __name__ == '__main__':
    main()

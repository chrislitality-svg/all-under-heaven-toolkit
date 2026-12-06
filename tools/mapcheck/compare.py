#!/usr/bin/env python3
"""mapcheck 候选对底包（12-03，M3）：比较两份 mapcheck.json 的东部数值，全部是「越小越好」。
用法：python3 tools/mapcheck/compare.py <候选 mapcheck.json> [底包 mapcheck.json，默认 runs/f8795ed3/mapcheck.json]
每项一行 BETTER / SAME / WORSE，最后一行 MAPCHECK_VS_BASE NOT_WORSE|WORSE（退出码 0 / 1）。
另查西部：候选的每个检测器西部必须仍然通过（west_passed），否则 WEST_BROKEN（说明改到了原版区域）。"""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
KEYS = [
    ('D1', 'east.clusters'), ('D1', 'east.snow_decals_on_desert'), ('D1', 'east.snow_tiles_forbidden'),
    ('D2', 'east.share_above'), ('D2', 'east.flagged'),
    ('D3', 'east.clusters_ge_min'), ('D3', 'east.steep_px_outside'),
    ('D4', 'east.hummock'), ('D4', 'east.mini_cliff'), ('D4', 'east.islet'), ('D4', 'east.pond'),
    ('D5', 'stray_layer1.east'), ('D5', 'props.east'), ('D5', 'props.gw_orphans'), ('D5', 'decals.east'),
    ('D5', 'trees.east.floating'), ('D5', 'trees.east.buried'),
    ('D6', 'east.blocked_low'), ('D6', 'east.walk_high'),
    ('D7', 'D7a.east_share'), ('D7', 'D7b.east_hard_share'), ('D7', 'D7b.straight_runs_east'), ('D7', 'D7c.east_steep_share'),
    ('D8', 'east.undrawn_logic_clusters'), ('D8', 'east.undrawn_logic_hexes'), ('D8', 'east.orphan_drawn_clusters'),
    ('D9', 'east.hotspots'), ('D9', 'east.coplanar_blocks'), ('D9', 'east.straddling.flat'), ('D9', 'east.straddling.water'),
    ('D9', 'east.straddling.steep'),
]
TOL = 0.002


def get(det, path):
    o = det.get('detail', {})
    for p in path.split('.'):
        if not isinstance(o, dict) or p not in o:
            return None
        o = o[p]
    return o


def main():
    cand = json.loads(Path(sys.argv[1]).read_text())['detectors']
    base_p = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / 'runs/f8795ed3/mapcheck.json'
    base = json.loads(base_p.read_text())['detectors']
    worse = 0
    for d, v in cand.items():
        if v.get('status') != 'SKIP' and v.get('west_passed') is False:
            print(f'{d} WEST_BROKEN（西部不再通过）'); worse += 1
    for d, path in KEYS:
        if d not in cand or cand[d].get('status') == 'SKIP':
            print(f'{d}.{path} SKIP'); continue
        a, b = get(cand[d], path), get(base.get(d, {}), path)
        if a is None or b is None:
            print(f'{d}.{path} MISSING'); continue
        tol = TOL if isinstance(a, float) or isinstance(b, float) else 0
        tag = 'WORSE' if a > b + tol else ('BETTER' if a < b - tol else 'SAME')
        worse += tag == 'WORSE'
        print(f'{d}.{path} {tag} {a} (底包 {b})')
    print('MAPCHECK_VS_BASE', 'WORSE' if worse else 'NOT_WORSE', f'(底包 {base_p})')
    sys.exit(1 if worse else 0)


if __name__ == '__main__':
    main()

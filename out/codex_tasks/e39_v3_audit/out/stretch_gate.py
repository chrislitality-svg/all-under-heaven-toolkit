#!/usr/bin/python3
"""Detect steep terrain with unsuitable ground materials and concentrated vertical steps.

Run with the project's Python environment and R exported. Box coordinates in JSON
are [west, south, east, north), in campaign hexes. An absolute or regression
failure returns 1. Unreadable or incompatible inputs return 2. A comparison with
vanilla defaults to the shared west; other comparisons default to the east.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import struct
import sys
from time import perf_counter

sys.dont_write_bytecode = True

import numpy as np
from scipy import ndimage as ndi

TILE_PX, HEX_PX, EAST = 4, 8, 1023
FLOOR = 3522
DROP = 2600
STEP_DROP = 2300
MIN_TILES = 4
ROTATION = {16: 0, 32: -1, 64: -2, 128: -3}
ROCK = re.compile(r'^(?:cliff(?:_|$)|rock(?:_|\d|$)|[a-z_]+_mountains$)')
WATER = re.compile(r'^(?:sea(?:_|$)|seabed|ocean|water|river|lake|lakalp|coast|sbank|shore|bank)')
CONNECT = np.ones((3, 3), bool)


def setup(root):
    if not root:
        raise ValueError('R must point to the project root')
    paths = ('tools/map11lib', 'tools', 'pytools')
    sys.path[:0] = [str(Path(root) / p) for p in paths]


def materials(sources, shape, start=0, stop=None):
    """Rasterize actual L1 and L6 tile occupancy and return the visible family."""
    from build_alpha_lakes import DB_NAME, parse_database, parse_tile_list
    from map_precheck import payload
    stop = shape[1]//4 if stop is None else stop
    names, _, records = parse_tile_list(payload(sources['terrain.tile_list']))
    definitions = parse_database(payload(sources[DB_NAME]))[2]
    families = ['(uncovered)'] + sorted({d.family for d in definitions.values()})
    family_ids = {family: n for n, family in enumerate(families)}
    west = records['pos'] & 65535
    take = ((records['a'] == 1) | (records['a'] == 6)) & (west < stop)
    max_width = max(max(d.width, d.height) for d in definitions.values())
    record_ids = np.flatnonzero(take & (west >= max(0, start-max_width)))
    rs = records[record_ids]
    cols = (rs['pos'] & 65535).astype('i4') - start
    rows = (rs['pos'] >> 16).astype('i4')
    layer = rs['a']
    enc = rs['s'].astype('i4') * 256 + rs['f']
    order = np.argsort(enc, kind='stable')
    sorted_keys = enc[order]
    cuts = np.r_[0, np.flatnonzero(sorted_keys[:-1] != sorted_keys[1:])+1, len(order)]
    dest = np.zeros((2, shape[0]//4, stop-start), 'u2')
    last_record = np.full(dest.shape, -1, 'i4')
    for i, j in zip(cuts[:-1], cuts[1:]):
        if i == j:
            continue
        index, flag = divmod(int(sorted_keys[i]), 256)
        definition = definitions[names[index].rsplit('\\', 1)[0]]
        if definition.family.startswith('roads'):
            continue
        mask = definition.mask or '1' * (definition.height * definition.width)
        occupied = np.frombuffer(mask.encode('ascii'), 'u1').reshape(definition.height, definition.width) == 49
        if flag & 4:
            occupied = occupied[:, ::-1]
        occupied = np.rot90(occupied, ROTATION[flag & ~4])
        group = order[i:j]
        target = (layer[group] == 6).astype('i1')
        for dy, dx in zip(*np.nonzero(occupied)):
            yy, xx = rows[group]+dy, cols[group]+dx
            okay = (yy < dest.shape[1]) & (xx >= 0) & (xx < dest.shape[2])
            z, y, x = target[okay], yy[okay], xx[okay]
            record_id = record_ids[group[okay]]
            wins = record_id > last_record[z, y, x]
            z, y, x = z[wins], y[wins], x[wins]
            last_record[z, y, x] = record_id[wins]
            dest[z, y, x] = family_ids[definition.family]
    return families, np.where(dest[1], dest[1], dest[0])


def face_metrics(height, sea, start, stop):
    """Measure both axes on native pixels, aggregating the sharpest drop per tile."""
    rows = height.shape[0]//4
    peak = np.zeros((rows, stop-start), 'u2')
    step = np.zeros_like(peak)
    x0, x1 = start*4, stop*4
    for row in range(0, rows, 64):
        end = min(row+64, rows)
        y0, y1 = row*4, end*4
        left, top = max(0, x0-4), max(0, y0-4)
        right, bottom = min(height.shape[1], x1+4), min(height.shape[0], y1+4)
        h = np.pad(height[top:bottom, left:right].astype('i4'),
                   ((top-y0+4, y1+4-bottom), (left-x0+4, x1+4-right)), mode='edge')
        level = np.maximum(FLOOR, sea[y0//2:y1//2, x0//2:x1//2].astype('i4')*4)
        level = level.repeat(2, axis=0).repeat(2, axis=1)
        tile_drop = peak[row:end]
        tile_step = step[row:end]
        sy, sx = (y1-y0, x1-x0)
        for dy, dx in ((0, 1), (1, 0)):
            a = h[4-dy:4-dy+sy, 4-dx:4-dx+sx]
            b = h[4+dy:4+dy+sy, 4+dx:4+dx+sx]
            pre = h[4-3*dy:4-3*dy+sy, 4-3*dx:4-3*dx+sx]
            post = h[4+3*dy:4+3*dy+sy, 4+3*dx:4+3*dx+sx]
            jump = np.abs(a-b)
            above = np.maximum(a, b) > level+200
            sharp = np.where(above, jump, 0)
            below = np.abs(a-pre)
            after = np.abs(post-b)
            # Both shoulders are much flatter than the face over equal spans.
            flat = (below*3 <= jump) & (after*3 <= jump)
            face = np.where(flat, sharp, 0)
            for dest, arr in ((tile_drop, sharp), (tile_step, face)):
                pooled = arr.reshape(end-row, 4, stop-start, 4).max((1, 3))
                np.maximum(dest, pooled, out=dest, casting='unsafe')
    return peak, step


def flags(height, sea, families, material, start):
    stop = start + material.shape[1]
    peak, step = face_metrics(height, sea, start, stop)
    coarse_height = height[2::4, start*4+2:stop*4:4]
    coarse_sea = sea[1::2, start*2+1:stop*2:2].astype('i4') * 4
    coastal = ndi.maximum_filter(coarse_height < np.maximum(FLOOR, coarse_sea), size=7)
    usable = np.array([i > 0 and not WATER.match(n) for i, n in enumerate(families)])[material]
    rock = np.array([bool(ROCK.match(n)) for n in families])[material]
    rows = height.shape[0]//8
    # The northmost raster tile is border padding and lies outside playable rows.
    usable[0] = False
    result = []
    for kind, field, mask, minimum in (
        ('non_rock_drop', peak, (peak >= DROP) & usable & ~rock, MIN_TILES),
        ('vertical_step', step, (step >= STEP_DROP) & usable & ~rock, MIN_TILES),
        ('shore_drop', peak, (peak >= DROP) & coastal & usable & ~rock, 1),
    ):
        labels, n = ndi.label(mask, CONNECT)
        counts = np.bincount(labels.ravel())
        for idx, (yr, xr) in enumerate(ndi.find_objects(labels), 1):
            if counts[idx] < minimum:
                continue
            region = labels[yr, xr] == idx
            y, x = np.nonzero(region)
            tiles = np.column_stack((x+xr.start+start, y+yr.start))
            mats, freq = np.unique(material[yr, xr][region], return_counts=True)
            box = [(xr.start+start)//2, max(0, rows-yr.stop//2),
                   (xr.stop+start+1)//2, min(rows, rows-(yr.start+1)//2+1)]
            result.append({'kind': kind, 'box': box, 'tiles': int(len(tiles)),
                           'peak_u16_2px': int(field[yr, xr][region].max()),
                           'materials': {families[i]: int(k) for i,k in zip(mats,freq)},
                           'tile_points': tiles.tolist()})
    return sorted(result, key=lambda f: (f['box'], f['kind']))


def survey(value, side=None):
    from map_precheck import GAME, raster, resolve_set
    retail = value == 'vanilla'
    _, sources = resolve_set(GAME/'terrain.pack' if retail else Path(value))
    height = raster(sources['lf_height_map.dds'])
    sea = raster(sources['lf_sea_height_map.dds'])
    if height.shape[0] % 4 or height.shape[1] % 4 or sea.shape != tuple(n//2 for n in height.shape):
        raise ValueError('Inconsistent height and sea rasters')
    side = side or ('west' if retail else 'east')
    start = EAST*2 if side == 'east' else 0
    stop = min(EAST*2, height.shape[1]//4) if side == 'west' else height.shape[1]//4
    if start >= stop:
        raise ValueError(f'{side} is outside the map')
    families, material = materials(sources, height.shape, start, stop)
    return flags(height, sea, families, material, start)


def regressions(candidate, baseline):
    def overlaps(a,b):
        x0,y0,x1,y1 = a['box']
        u0,v0,u1,v1 = b['box']
        return a['kind'] == b['kind'] and x0-1 <= u1 and u0 <= x1+1 and y0-1 <= v1 and v0 <= y1+1

    new, worse = [], []
    for issue in candidate:
        nearby = [old for old in baseline if overlaps(issue, old)]
        if not nearby:
            new.append(issue)
            continue
        old_pixels = set(tuple(p) for old in nearby for p in old['tile_points'])
        new_pixels = set(map(tuple, issue['tile_points'])) - old_pixels
        if (len(new_pixels) >= MIN_TILES and issue['tiles'] > len(old_pixels)*1.25+2
                or issue['peak_u16_2px'] > max(old['peak_u16_2px'] for old in nearby)*1.20+300):
            worse.append(issue)
    return new, worse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('set', help='Pack directory, terrain pack, or vanilla')
    parser.add_argument('--base', help='Fail only for new or worse clusters')
    parser.add_argument('--side', choices=('west', 'east', 'all'))
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    start = perf_counter()
    try:
        root = os.environ.get('R')
        setup(root)
        sys.path.insert(0, str(Path(root)/'out/codex_tasks/e20_map_precheck/out'))
        side = args.side or ('west' if 'vanilla' in (args.set, args.base) else 'east')
        now = survey(args.set, side)
        old = (now if args.set == args.base else survey(args.base, side)) if args.base else []
        new, worse = regressions(now, old) if args.base else ([], [])
    except (OSError, ValueError, KeyError, AssertionError, struct.error) as error:
        print(f'STRETCH_GATE ERROR {error}', file=sys.stderr)
        return 2
    failed = bool(new or worse) if args.base else bool(now)
    status = 'FAIL' if failed else 'PASS'
    elapsed = round(perf_counter()-start, 3)
    if args.json:
        print(json.dumps({'set': args.set, 'base': args.base, 'side': side, 'status': status, 'seconds': elapsed,
                          'flags': now, 'new': new, 'worse': worse}, ensure_ascii=False))
    else:
        for flag in (new+worse if args.base else now):
            print(flag['kind'], flag['box'], flag['tiles'], flag['peak_u16_2px'], flag['materials'])
    print(f'STRETCH_GATE {status} flags={len(now)} new={len(new)} worse={len(worse)} {elapsed:.3f}s',
          file=sys.stderr if args.json else sys.stdout)
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())

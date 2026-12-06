#!/usr/bin/env python3
"""Offline terrain consistency check for an Attila PFH4 content set."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
from time import perf_counter

sys.dont_write_bytecode = True

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage as ndi

HERE = Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p / 'tools/map11lib').is_dir())
sys.path[:0] = [str(ROOT / p) for p in (
    'tools/map11lib', 'out/build/east_geo/w21/detail')]
from build_alpha_lakes import DB_NAME, GAME, parse_database, parse_tile_list
from markers import decode as decode_markers
from pack import Pack

EAST_CELL = 2046
HEIGHT_PX = 4
HEX_PX = 8
WATER_FLOOR = 3522
GROUND_SEA, GROUND_LAND, BANK, ROAD, WATER_DECAL = (1, 2, 4, 8, 16)
SEA = re.compile(r'^(sea(?:bed|_bed)?|ocean)(?:$|_)')
LAND = re.compile(r'^(grass|farmland|mud|sand|rock|snow|desert|steppe|tundra)(?:$|_|\d)')
SHORE = re.compile(r'^(sbank|bank|shore|coast|water|lake|lakalp|river|swamp|marsh)')
WATER_DECALS = {'river', 'river_start', 'river_mouth', 'river_crossing', 'lakes', 'sea_coast', 'marib_dam'}
BUILDING = re.compile(r'building|gate|tower|(?:^|[_/])fort|(?:^|[_/])wall')
ROTATION = {16: 0, 32: -1, 64: -2, 128: -3}
CROSS8 = np.ones((3, 3), bool)

# Native height pixels and raw height units. See README for control measurements.
SHORE_A = 2
SHORE_B = 4
MIN_DRY_RISE = 450
MIN_WATER_DEPTH = 96
MIN_BLOB_A = 16
MIN_BLOB_B = 32
PROP_DEPTH = 32
PROP_SLOPE = 450
PROP_RADIUS = 4
TILE_CACHE_VERSION = b'geometry-1'


def pack_index(path):
    pack = Pack(path)
    if not pack.coherent:
        raise ValueError(f'Pack index size mismatch: {path}')
    return pack, {entry['name'].lower(): entry for entry in pack.entries}


def payload(source):
    pack, entry = source
    return pack.read(entry)


def resolve_set(path):
    paths = sorted(path.glob('*.pack'), key=lambda p: p.name.lower()) if path.is_dir() else [path]
    if not paths:
        raise ValueError(f'No .pack files in {path}')
    entries = {}
    for p in paths:
        if p.suffix.lower() != '.pack':
            raise ValueError(f'Expected a PFH4 .pack: {p}')
        pack, index = pack_index(p)
        entries.update((name, (pack, ent)) for name, ent in index.items())
    suffix = '\\lf_height_map.dds'
    campaigns = [n[:-len(suffix)] for n in entries
                 if n.startswith('terrain\\campaigns\\') and n.endswith(suffix)
                 and n[:-len(suffix)] + '\\terrain.tile_list' in entries]
    custom = [p for p in campaigns if not p.endswith('\\main_attila_map')]
    candidates = custom or campaigns
    if len(candidates) != 1:
        raise ValueError(f'Expected one campaign map with height and tiles: {candidates}')
    prefix = candidates[0] + '\\'
    sources = {}
    for leaf in ('lf_height_map.dds', 'lf_sea_height_map.dds', 'terrain.tile_list', 'prop_marker.markers'):
        if prefix + leaf not in entries:
            raise ValueError(f'Missing campaign entry {prefix + leaf}')
        sources[leaf] = entries[prefix + leaf]
    if DB_NAME in entries:
        sources[DB_NAME] = entries[DB_NAME]
    else:
        pack, index = pack_index(GAME / 'tiles.pack')
        sources[DB_NAME] = (pack, index[DB_NAME])
    return prefix.split('\\')[-2], sources


def raster(source):
    pack, entry = source
    pack.fh.seek(entry['offset'])
    header = pack.fh.read(128)
    rows, cols = struct.unpack_from('<II', header, 12)
    if (header[:4] != b'DDS ' or struct.unpack_from('<II', header, 84) != (0, 16)
            or not rows or not cols or 128 + 2 * rows * cols > entry['size']):
        raise ValueError(f'Expected an uncompressed 16-bit height DDS: {entry["name"]}')
    return np.memmap(pack.path, '<u2', 'r', entry['offset'] + 128, (rows, cols))


def tile_geometry(names, records, definitions, shape):
    layers = np.zeros((3, shape[0] // 4, shape[1] // 4), 'u1')
    use = np.isin(records['a'], (1, 6, 7))
    rs = records[use]
    # Most entries share the same dimensions and occupancy, even with many unique family paths.
    key = rs['s'].astype('i4') * 256 + rs['f']
    variants, inverse = np.unique(key, return_inverse=True)
    groups, ids = [], {}
    variant_group = np.empty(len(variants), 'i4')
    for index, encoded in enumerate(variants):
        string_index, flags = divmod(int(encoded), 256)
        path = names[string_index].rsplit('\\', 1)[0]
        definition = definitions.get(path)
        if definition is None:
            raise ValueError(f'Missing tile definition: {path}')
        family = definition.family.lower()
        if family.startswith('road'):
            category = ROAD
        elif family in WATER_DECALS:
            category = BANK
        elif SHORE.match(family):
            category = BANK
        elif SEA.match(family):
            category = GROUND_SEA
        elif LAND.match(family):
            category = GROUND_LAND
        else:
            category = 0
        mask = definition.mask or '1' * (definition.width * definition.height)
        occupancy = np.fromiter((c == '1' for c in mask), bool).reshape(
            definition.height, definition.width)
        if flags & 4:
            occupancy = occupancy[:, ::-1]
        if flags & ~4 not in ROTATION:
            raise ValueError(f'Unsupported tile rotation {flags}: {path}')
        dy, dx = np.nonzero(np.rot90(occupancy, ROTATION[flags & ~4]))
        geom = category, tuple(zip(dy.tolist(), dx.tolist())), family in WATER_DECALS
        if geom not in ids:
            ids[geom] = len(groups)
            groups.append(geom)
        variant_group[index] = ids[geom]
    groups_per_record = variant_group[inverse]
    layer = rs['a']
    r, c = (rs['pos'] >> 16).astype('i4'), (rs['pos'] & 65535).astype('i4')
    group_order = np.argsort(groups_per_record, kind='stable')
    cuts = np.r_[0, np.cumsum(np.bincount(groups_per_record, minlength=len(groups)))]
    unused_ground = set()
    for index, (category, offsets, is_water_decal) in enumerate(groups):
        take = group_order[cuts[index]:cuts[index + 1]]
        for target, layer_number in enumerate((1, 6, 7)):
            ix = take[layer[take] == layer_number]
            if target == 2:
                value = ROAD if category == ROAD else WATER_DECAL if is_water_decal else 0
            else:
                value = category if category in (GROUND_SEA, GROUND_LAND, BANK) else 0
            if not value:
                if len(ix) and target < 2:
                    unused_ground.update(names[s].split('\\')[3] for s in np.unique(rs['s'][ix]))
                continue
            y, x = r[ix], c[ix]
            dest = layers[target]
            for dy, dx in offsets:
                yy, xx = y + dy, x + dx
                on_map = (yy < dest.shape[0]) & (xx < dest.shape[1])
                yy, xx = yy[on_map], xx[on_map]
                dest[yy, xx] |= value
    lower, upper, decals = layers
    # A land overlay covers seabed in its own layer and in the layer below.
    exposed = np.where(upper != 0, upper, lower)
    sea = (exposed & (GROUND_SEA | GROUND_LAND | BANK)) == GROUND_SEA
    land = ((exposed & GROUND_LAND) != 0) & (((upper | lower) & BANK) == 0)
    return ((sea * GROUND_SEA | land * GROUND_LAND | decals).astype('u1'),
            sorted(unused_ground))


def check_disk():
    if shutil.disk_usage('/').free < 40 * 1024**3:
        raise ValueError('Less than 40 GB free on /')


def load_tiles(sources, shape):
    tiles = payload(sources['terrain.tile_list'])
    db = payload(sources[DB_NAME])
    digest = hashlib.sha256(TILE_CACHE_VERSION + struct.pack('<II', *shape))
    digest.update(hashlib.sha256(tiles).digest())
    digest.update(hashlib.sha256(db).digest())
    key = digest.hexdigest()
    cache = HERE / 'cache'
    file = cache / (key + '.npz')
    if file.is_file() and not file.is_symlink():
        try:
            with np.load(file, allow_pickle=False) as saved:
                geometry = saved['geometry']
                if geometry.shape == (shape[0] // 4, shape[1] // 4) and geometry.dtype == np.uint8:
                    return geometry, saved['unknown'].tolist(), True
        except (OSError, ValueError, KeyError):
            pass
    names, _, records = parse_tile_list(tiles)
    definitions = parse_database(db)[2]
    result, unknown = tile_geometry(names, records, definitions, shape)
    check_disk()
    if cache.is_symlink():
        raise ValueError('Cache directory cannot be a symlink')
    cache.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=cache, suffix='.npz', delete=False) as tmp:
        temporary = Path(tmp.name)
        try:
            np.savez(tmp, geometry=result, unknown=np.array(unknown, dtype='U'))
            tmp.close()
            temporary.replace(file)
        finally:
            temporary.unlink(missing_ok=True)
    return result, unknown, False


def map_box(box, shape):
    r0, r1, c0, c1 = box
    return ((shape[0] // HEX_PX - r1) * HEX_PX, (shape[0] // HEX_PX - r0) * HEX_PX,
            c0 * HEX_PX, c1 * HEX_PX)


def hex_at(y, x, shape):
    return [round(shape[0] // HEX_PX - y / HEX_PX, 3), round(x / HEX_PX, 3)]


def water_depth(height, surface, bounds):
    """Separable bilinear interpolation with the same endpoints as LANDWET."""
    y0, y1, x0, x1 = bounds
    x = np.arange(x0, x1) * ((surface.shape[1] - 1) / (height.shape[1] - 1))
    y = np.arange(y0, y1) * ((surface.shape[0] - 1) / (height.shape[0] - 1))
    np.clip(x, 0, surface.shape[1] - 1, out=x)
    np.clip(y, 0, surface.shape[0] - 1, out=y)
    ix, iy = x.astype('i4'), y.astype('i4')
    ax, ay = (x - ix).astype('f4'), (y - iy).astype('f4')
    jx = np.minimum(ix + 1, surface.shape[1] - 1)
    ys, ye = iy[0], min(iy[-1] + 2, surface.shape[0])
    plane = surface[ys:ye, ix].astype('f4')
    delta = surface[ys:ye, jx].astype('f4')
    delta -= plane
    delta *= ax
    plane += delta
    del delta
    depth = np.empty((y1-y0, x1-x0), 'f4')
    for offset in range(0, len(iy), 256):
        sel = slice(offset, offset+256)
        rows = iy[sel] - ys
        lower = plane[rows]
        stripe = plane[np.minimum(rows+1, len(plane)-1)]
        stripe -= lower
        stripe *= ay[sel, None]
        stripe += lower
        stripe *= 4
        np.maximum(stripe, WATER_FLOOR, out=stripe)
        depth[sel] = stripe - height[y0+offset:y0+offset+len(rows), x0:x1]
    return depth


def expanded_grid(tiles, bounds, flag):
    y0, y1, x0, x1 = bounds
    field = (tiles[y0//4:(y1+3)//4, x0//4:(x1+3)//4] & flag) != 0
    return np.repeat(np.repeat(field, 4, axis=0), 4, axis=1)[
        y0%4:y0%4+y1-y0, x0%4:x0%4+x1-x0]


def core(mask, radius):
    # A taxicab shore band on native height pixels.
    if radius:
        return ndi.binary_erosion(mask, iterations=radius, border_value=1)
    return mask


def components(mask, bounds, shape, minimum):
    labels, count = ndi.label(mask, CROSS8)
    objects = ndi.find_objects(labels, count)
    # Only visit local slices. The labels are dense, but actual flagged pixels are sparse.
    output = np.zeros_like(mask)
    blobs = []
    y0, _, x0, _ = bounds
    for i, (rows, cols) in enumerate(objects, 1):
        if (rows.stop-rows.start) * (cols.stop-cols.start) < minimum:
            continue
        selected = labels[rows, cols] == i
        pixels = int(np.count_nonzero(selected))
        if pixels < minimum:
            continue
        output[rows, cols] |= selected
        yy, xx = np.nonzero(selected)
        low_r, low_c = hex_at(y0+rows.stop, x0+cols.start, shape)
        high_r, high_c = hex_at(y0+rows.start, x0+cols.stop, shape)
        blobs.append({
            'pixels': pixels,
            'hex': hex_at(y0+rows.start+float(yy.mean())+.5,
                          x0+cols.start+float(xx.mean())+.5, shape),
            'box': [low_r, high_r, low_c, high_c],
        })
    return output, sorted(blobs, key=lambda b: (-b['pixels'], b['hex']))


def bilinear(array, y, x):
    y = np.clip(y, 0, array.shape[0]-1)
    x = np.clip(x, 0, array.shape[1]-1)
    iy, ix = y.astype(int), x.astype(int)
    ay, ax = y-iy, x-ix
    jy, jx = np.minimum(iy+1, array.shape[0]-1), np.minimum(ix+1, array.shape[1]-1)
    return ((array[iy, ix]*(1-ax)+array[iy, jx]*ax)*(1-ay)
            + (array[jy, ix]*(1-ax)+array[jy, jx]*ax)*ay)


def inspect_props(source, height, surface, bounds, campaign):
    _, records, models = decode_markers(payload(source))
    trans = records['m'][:, 3]
    origin = (1440.94 if campaign == 'main_attila_map' else
              2 * (height.shape[0] // HEX_PX) + .35)
    y = (origin - trans[:, 2].astype('f8') * 2.99511)*4 + 1.5
    x = trans[:, 0].astype('f8') * (2.99487*4) + 1.5
    y0, y1, x0, x1 = bounds
    inside = (y >= y0) & (y < y1) & (x >= x0) & (x < x1)
    names = {}
    for _, model, indexes in models:
        path = model.lower().replace('\\', '/')
        leaf = path.rsplit('/', 1)[-1]
        if ('xiyu_gw' in path or ('/land_bridge/' not in path and
                not any(w in leaf for w in ('port_', 'boat', 'dam', 'fishing')) and
                (BUILDING.search(leaf) or '/walls/' in path or '/wonders/' in path))):
            names.update((int(i), model) for i in indexes if inside[i])
    indices = np.fromiter(names, int)
    yy, xx = y[indices], x[indices]
    sy = (surface.shape[0]-1)/(height.shape[0]-1)
    sx = (surface.shape[1]-1)/(height.shape[1]-1)
    center = bilinear(height, yy, xx)
    depth = np.maximum(WATER_FLOOR, 4*bilinear(surface, yy*sy, xx*sx)) - center
    slope_y = (bilinear(height, yy+PROP_RADIUS, xx)-bilinear(height, yy-PROP_RADIUS, xx))/(2*PROP_RADIUS)
    slope_x = (bilinear(height, yy, xx+PROP_RADIUS)-bilinear(height, yy, xx-PROP_RADIUS))/(2*PROP_RADIUS)
    slope = np.hypot(slope_x, slope_y)
    bad_wet, bad_slope = depth > PROP_DEPTH, slope > PROP_SLOPE
    bad = []
    for j in np.flatnonzero(bad_wet | bad_slope):
        bad.append({
            'id': int(indices[j]), 'model': names[indices[j]], 'hex': hex_at(yy[j], xx[j], height.shape),
            'depth': round(float(depth[j]), 2), 'slope': round(float(slope[j]), 2),
            'wet': bool(bad_wet[j]), 'steep': bool(bad_slope[j]),
            'position': [float(yy[j]), float(xx[j])],
        })
    bad.sort(key=lambda p: (-max(p['depth']/max(PROP_DEPTH, 1), p['slope']/PROP_SLOPE), p['id']))
    stats = {'checked': len(indices), 'max_depth': float(depth.max(initial=0)),
             'slope_percentiles': (np.percentile(slope, [50, 95, 99, 100]).round(2).tolist()
                                   if len(slope) else []),
             'wet_at_zero': int((depth > 0).sum()),
             'wet': int(bad_wet.sum()), 'steep': int(bad_slope.sum())}
    return np.column_stack((y[inside], x[inside])), bad, stats


def candidate_masks(height, surface, tiles, bounds):
    y0, y1, x0, x1 = bounds
    pad = max(SHORE_A, SHORE_B)
    outer = (max(0, y0-pad), min(height.shape[0], y1+pad),
             max(0, x0-pad), min(height.shape[1], x1+pad))
    yo, ye, xo, xe = outer
    region = np.s_[y0-yo:y1-yo, x0-xo:x1-xo]
    depth = water_depth(height, surface, outer)
    wet = depth > 0
    dry_a = core(~wet, SHORE_A)[region]
    wet_b = core(wet, SHORE_B)[region]
    local_depth = depth[region]
    sea = expanded_grid(tiles, bounds, GROUND_SEA)
    land = expanded_grid(tiles, bounds, GROUND_LAND)
    # Native L7 river/lake art can intentionally cover a submerged L6 land bed.
    # Use the occupied tile cells plus one cell of blending around the decal.
    deco = ndi.binary_dilation((tiles & WATER_DECAL) != 0)
    deco = expanded_grid(deco.astype('u1'), bounds, 1)
    dry_seabed = dry_a & sea
    a = dry_seabed & (local_depth <= -MIN_DRY_RISE)
    b = wet_b & (local_depth > MIN_WATER_DEPTH) & land & ~deco
    return wet[region], a, b, local_depth, dry_seabed


def stock_alignment(campaign, bounds, height, surface, sources, masks):
    """Grand Campaign's stock coast includes intentional art/height disagreements."""
    if bounds[2] or campaign not in ('main_attila_map', 'xiyu_attila_map'):
        return {}, []
    stock_pack = GAME / 'terrain.pack'
    if not stock_pack.is_file():
        print('Vanilla reference is unavailable; reporting all matching candidates.', file=sys.stderr)
        return {}, []
    stock_campaign, stock = resolve_set(stock_pack)
    stock_height = raster(stock['lf_height_map.dds'])
    stock_surface = raster(stock['lf_sea_height_map.dds'])
    sy, sx = stock_height.shape
    if height.shape[0] < sy or height.shape[1] < sx:
        return {}, []
    stock_bounds = (0, sy, 0, sx)

    a, b, depth = masks[1:4]
    # The map builder extends the original on the south and east.
    window = np.s_[:sy, :sx]
    same_inputs = (height.shape == stock_height.shape and
                   all(os.path.samefile(sources[k][0].path, stock[k][0].path)
                       for k in sources))
    if same_inputs:
        stock_a, stock_b, stock_depth = a.copy(), b.copy(), depth
    else:
        stock_tiles, _, _ = load_tiles(stock, stock_height.shape)
        _, stock_a, stock_b, stock_depth, _ = candidate_masks(
            stock_height, stock_surface, stock_tiles, stock_bounds)
    stats = {}
    same_ground = (height[window] == stock_height)
    for rule, mask, allowed, minimum in (
            ('A', a, stock_a, MIN_BLOB_A), ('B', b, stock_b, MIN_BLOB_B)):
        # Check depth only where both rasters independently flag the same terrain.
        yy, xx = np.nonzero(mask[window] & allowed & same_ground)
        same_surface = np.abs(depth[yy, xx] - stock_depth[yy, xx]) <= 2
        # The endpoint spacing changes when the raster is widened. If every
        # relevant input texel is identical the water source was preserved.
        if not same_inputs and len(yy):
            same_texels = np.ones(len(yy), bool)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    ty, tx = yy//2+dy, xx//2+dx
                    valid = ((ty >= 0) & (ty < stock_surface.shape[0]) &
                             (tx >= 0) & (tx < stock_surface.shape[1]))
                    same_texels[valid] &= (surface[ty[valid], tx[valid]] ==
                                            stock_surface[ty[valid], tx[valid]])
                    same_texels &= valid | ((ty < 0) | (tx < 0))
            same_surface |= same_texels
        mask[yy[same_surface], xx[same_surface]] = False
        stats[rule+'_pixels'] = int(same_surface.sum())
        if same_inputs:
            stats[rule+'_raw_blobs'] = len(components(allowed, stock_bounds, stock_height.shape, minimum)[1])

    _, stock_c, _ = inspect_props(stock['prop_marker.markers'], stock_height,
                                  stock_surface, stock_bounds, stock_campaign)
    return stats, stock_c


def exclude_stock_props(props, baseline):
    # Project markers use R0=1760.35 and stock uses 1440.94 (0.59 cell apart
    # after applying the published marker shift).
    match = set()
    for flag in props:
        y, x = flag['position']
        for original in baseline:
            oy, ox = original['position']
            if (flag['model'] == original['model'] and abs(x-ox) <= .05 and
                    abs(y-oy) <= 2.5 and abs(flag['depth']-original['depth']) <= 32 and
                    abs(flag['slope']-original['slope']) <= 5):
                match.add(flag['id'])
                break
    return [flag for flag in props if flag['id'] not in match], len(match)


def block_mean(array, scale):
    h, w = array.shape
    return array.reshape(h//scale, scale, w//scale, scale).mean(axis=(1, 3), dtype='f4')


def render(path, height, tiles, bounds, wet, a, b, positions, flagged, show_roads, show_props, scale, title):
    y0, y1, x0, x1 = bounds
    elevation = block_mean(height[y0:y1, x0:x1], scale)
    dy, dx = np.gradient(elevation) if min(elevation.shape) > 1 else (0, 0)
    shade = np.clip(1 + (dx + dy)*(.0025/scale), .66, 1.29)
    relief = np.clip((elevation-WATER_FLOOR)/20000, 0, 1)
    base = np.stack((118+86*relief, 139+56*relief, 99+79*relief), axis=-1)
    base *= np.asarray(shade)[..., None]
    opacity = block_mean(wet, scale)[..., None] * .76
    rgb = base*(1-opacity) + np.asarray([31, 95, 146])*opacity
    if show_roads:
        road = block_mean(expanded_grid(tiles, bounds, ROAD), scale) > 0
        rgb[road] = rgb[road]*.45 + np.asarray([226, 167, 101])*.55
    rgb[block_mean(b, scale) > 0] = [255, 239, 0]
    rgb[block_mean(a, scale) > 0] = [255, 0, 185]
    im = Image.fromarray(rgb.clip(0, 255).astype('u1'))
    if scale == 1 and im.width < 420 and im.height < 420:
        im = im.resize((im.width*3, im.height*3), Image.Resampling.NEAREST)
        scale /= 3
    draw = ImageDraw.Draw(im)
    if show_props:
        local = positions[(positions[:, 0] >= y0) & (positions[:, 0] < y1) &
                          (positions[:, 1] >= x0) & (positions[:, 1] < x1)]
        draw.point([((x-x0)/scale, (y-y0)/scale) for y, x in local], fill='#d4f5f5')
    for p in flagged:
        y, x = p['position']
        if y0 <= y < y1 and x0 <= x < x1:
            xx, yy = (x-x0)/scale, (y-y0)/scale
            for d in (-1, 1):
                draw.line((xx-3, yy-3*d, xx+3, yy+3*d), fill='#ff382e', width=2)
    panel = Image.new('RGB', (max(im.width, 470), im.height+49), '#1a2428')
    panel.paste(im, (0, 49))
    draw = ImageDraw.Draw(panel)
    font = ImageFont.load_default(size=12)
    draw.text((10, 7), title, font=font, fill='white')
    legend = [('Water', '#65a0d0'), ('A Dry seabed', '#ff00b9'), ('B Flooded land', '#ffef00'),
              ('C Props at risk', '#ff382e')]
    if show_roads:
        legend.append(('Roads', '#e2a765'))
    if show_props:
        legend.append(('Props', '#d4f5f5'))
    x = 10
    for label, color in legend:
        draw.rectangle((x, 30, x+7, 37), fill=color)
        draw.text((x+12, 26), label, font=font, fill='white')
        x += int(draw.textlength(label, font=font))+23
    check_disk()
    panel.save(path, format='PNG', compress_level=1)


def output_path(path, suffix):
    dest = path.resolve()
    if (dest.suffix.lower() != suffix or not dest.is_relative_to(HERE)
            or not dest.parent.is_dir()):
        raise ValueError(f'Output must be an existing task directory and end in {suffix}: {dest}')
    return dest


def main():
    start = perf_counter()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('set', type=Path, help='PFH4 pack or directory containing packs')
    parser.add_argument('--box', nargs=4, type=int, metavar=('R0', 'R1', 'C0', 'C1'),
                        help='south-origin hex crop, half-open bounds')
    parser.add_argument('--east-only', action='store_true')
    parser.add_argument('--no-roads', action='store_true')
    parser.add_argument('--no-props', action='store_true', help='hide normal markers; still check rule C')
    parser.add_argument('--out', type=Path, default=HERE/'map_precheck.png')
    parser.add_argument('--json', type=Path)
    args = parser.parse_args()
    try:
        check_disk()
        image = output_path(args.out, '.png')
        receipt = output_path(args.json, '.json') if args.json else None
        crop = output_path(image.with_name(image.stem+'_box.png'), '.png') if args.box else None
        campaign, sources = resolve_set(args.set)
        height = raster(sources['lf_height_map.dds'])
        surface = raster(sources['lf_sea_height_map.dds'])
        h, w = height.shape
        if (h % 4 or w % 4 or surface.shape != (h//2, w//2)):
            raise ValueError(f'Unexpected paired height/surface shapes {height.shape} / {surface.shape}')
        edge = EAST_CELL*HEIGHT_PX if args.east_only else 0
        if edge >= w:
            raise ValueError('Map ends before the eastern boundary; omit --east-only for vanilla')
        bounds = (0, h, edge, w)
        if args.box:
            r0, r1, c0, c1 = args.box
            if not (0 <= r0 < r1 <= h//8 and edge <= c0*8 < c1*8 <= w):
                raise ValueError('Box must fit inside the selected map area')
            crop_bounds = map_box(args.box, height.shape)
        tiles, unknown, cached = load_tiles(sources, height.shape)
        masks = candidate_masks(height, surface, tiles, bounds)
        stock_stats, stock_props = stock_alignment(campaign, bounds, height, surface, sources, masks)
        wet, raw_a, raw_b, depth, dry_seabed = masks
        del masks, depth
        a, aa = components(raw_a, bounds, height.shape, MIN_BLOB_A)
        b, bb = components(raw_b, bounds, height.shape, MIN_BLOB_B)
        positions, cc, stats = inspect_props(sources['prop_marker.markers'], height, surface, bounds, campaign)
        cc, excluded_props = exclude_stock_props(cc, stock_props)
        if stock_stats:
            stock_stats['C'] = excluded_props
        rules = {'A': aa, 'B': bb, 'C': cc}
        counts = {rule: len(items) for rule, items in rules.items()}
        title = f'{args.set.stem}  |  {"East" if args.east_only else "Full map"}  |  North up'
        render(image, height, tiles, bounds, wet, a, b, positions, cc,
               not args.no_roads, not args.no_props, 4, title)
        box_counts = None
        if args.box:
            y0, y1, x0, x1 = crop_bounds
            cut = np.s_[y0:y1, x0-edge:x1-edge]
            ca, cb = a[cut], b[cut]
            box_counts = {
                'A_pixels': int(np.count_nonzero(ca)), 'B_pixels': int(np.count_nonzero(cb)),
                'A_raw_dry_seabed_pixels': int(np.count_nonzero(dry_seabed[cut])),
                'C': sum(y0 <= p['position'][0] < y1 and x0 <= p['position'][1] < x1 for p in cc),
            }
            render(crop, height, tiles, crop_bounds, wet[cut], ca, cb, positions, cc,
                   not args.no_roads, not args.no_props, 1,
                   f'{args.set.stem}  |  Hex rows {r0}..{r1}, cols {c0}..{c1}  |  North up')
        elapsed = perf_counter()-start
        passed = not any(counts.values())
        status = 'PASS' if passed else 'FAIL'
        if receipt:
            check_disk()
            receipt.write_text(json.dumps({
                'set': str(args.set.resolve()), 'campaign': campaign, 'height_shape': list(height.shape),
                'east_only': args.east_only, 'box': args.box, 'box_counts': box_counts,
                'inputs': {leaf: str(source[0].path.resolve()) for leaf, source in sources.items()},
                'status': status, 'seconds': round(elapsed, 3), 'tile_cache_hit': cached,
                'counts': counts, 'unknown_ground_families': unknown, 'props': stats,
                'vanilla_reference': stock_stats,
                'pixels': {k: sum(i['pixels'] for i in rules[k]) for k in ('A', 'B')},
                'flags': rules,
            }, indent=2, allow_nan=False)+'\n')
        for rule, label in zip('ABC', ('dry seabed blobs', 'flooded land blobs', 'unsafe props')):
            print(f'{rule} {"FAIL" if counts[rule] else "PASS"} {counts[rule]} {label}')
        if unknown:
            print('Ground families skipped: '+', '.join(unknown), file=sys.stderr)
        print(f'{elapsed:.2f}s (tile cache {"hit" if cached else "miss"})', file=sys.stderr)
        print(f'MAP_PRECHECK {status} a={counts["A"]} b={counts["B"]} c={counts["C"]}')
        return 0 if passed else 1
    except (OSError, ValueError, KeyError, AssertionError, EOFError, struct.error) as exc:
        print(f'MAP_PRECHECK ERROR {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

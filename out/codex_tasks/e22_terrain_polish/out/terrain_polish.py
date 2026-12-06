#!/usr/bin/env python3
"""Polish an east-map height proposal and publish a gated uint16 NPY."""
import argparse
import csv
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np
from scipy import ndimage as ndi

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
R6 = ROOT / 'out/build/east_geo_r6'
EAST = ROOT / 'out/build/east_geo'
COAST = R6 / 'w23/map11/coast'
LANDWET = R6 / 'w23/map11/roads/lift/landwet_gate.py'
GW = EAST / 'w23/campmodels/gw_out_mb3s/prop_marker.markers'
sys.path[:0] = [str(p) for p in (ROOT / 'tools', ROOT / 'tools/map11lib',
                                R6 / 'tiles', EAST / 'w21/detail', COAST)]
from coastlib import X, TX, VAN_LEVEL, dds0
from pack import Pack
from markers import decode
from tiles import folder, rc, tile_size
from build_alpha_lakes import parse_tile_list

SHAPE = (7044, 16320)
HALF = (3522, 8160)
LOGIC = (880, 2040)
WEST = 8176
RIM = 8
DEFAULT_MARGIN = 8
BLOCK = 512
PASSES = 16
HALO = 48
PAD_RIM = 6
CM = 'campaign_maps\\xiyu_attila_map\\'
PROP = TX + 'prop_marker.markers'
TILE = TX + 'terrain.tile_list'
CROSS = ndi.generate_binary_structure(2, 1)
SQUARE = np.ones((3, 3), bool)
NEIGHBORS = SQUARE.copy()
NEIGHBORS[1, 1] = False
GW_FOOTPRINT = {'xiyu_gw_wall_a': (0.13, 1.54), 'xiyu_gw_wall_b': (0.13, 1.54),
                'xiyu_gw_wall_hexi': (0.11, 1.54), 'xiyu_gw_wall_ruin': (0.35, 1.54),
                'xiyu_gw_beacon': (0.72, 0.72), 'xiyu_gw_pass': (1.10, 1.12)}


def height_add(a, b):
    return np.clip(a + b, 0, 65535)


def smoothstep(a):
    a = np.clip(a, 0, 1).astype(np.float32, copy=False)
    return a * a * (3 - 2 * a)


def blend(a, b, weight):
    return height_add(a * (1 - weight), b * weight)


def disk_check():
    if shutil.disk_usage('/').free < 40 * 1024**3:
        raise ValueError('less than 40 GiB free on /')


def all_rows():
    for y in range(0, SHAPE[0], 128):
        yield slice(y, min(y + 128, SHAPE[0]))


def read_array(path, shape, dtype):
    a = np.load(path, mmap_mode='r', allow_pickle=False)
    if a.shape != shape or a.dtype != dtype:
        raise ValueError(f'{path} must be {shape} {np.dtype(dtype)}')
    return a


def clipped_box(y0, y1, x0, x1, margin=0):
    return (max(0, y0 - margin), min(SHAPE[0], y1 + margin),
            max(0, x0 - margin), min(SHAPE[1], x1 + margin))


def pixel_boxes(before, after, hex_boxes):
    if hex_boxes:
        boxes = []
        for r0, r1, c0, c1 in hex_boxes:
            if not (0 <= r0 < r1 <= 880 and 0 <= c0 < c1 <= 2040):
                raise ValueError('ROI must be an increasing half-open hex box in the map')
            boxes.append(clipped_box((880 - r1) * 8, (880 - r0) * 8, c0 * 8, c1 * 8))
        return boxes
    extents = []
    for rows in all_rows():
        changed = before[rows] != after[rows]
        yy = np.flatnonzero(changed.any(axis=1))
        if yy.size:
            xx = np.flatnonzero(changed.any(axis=0))
            extents.append((rows.start + yy[0], rows.start + yy[-1] + 1, xx[0], xx[-1] + 1))
    if not extents:
        return []
    y0, y1, x0, x1 = zip(*extents)
    return [clipped_box(int(min(y0)), int(max(y1)), int(min(x0)), int(max(x1)), DEFAULT_MARGIN)]


def roi_weights(box, boxes):
    y0, y1, x0, x1 = box
    core = np.zeros((y1 - y0, x1 - x0), bool)
    for a, b, c, d in boxes:
        lo_y, hi_y = max(a, y0), min(b, y1)
        lo_x, hi_x = max(c, x0), min(d, x1)
        if lo_y < hi_y and lo_x < hi_x:
            core[lo_y-y0:hi_y-y0, lo_x-x0:hi_x-x0] = True
    if core.any():
        distance = ndi.distance_transform_edt(~core).astype(np.float32)
        weight = smoothstep(1 - distance / (RIM + 1))
        weight[distance > RIM] = 0
    else:
        weight = core.astype(np.float32)
    weight[:, :max(0, WEST - x0)] = 0
    # Leave room to blend into the immutable western edge.
    edge = smoothstep((np.arange(x0, x1, dtype=np.float32) - WEST + 1) / RIM)
    return weight * edge


def local_linear(grid, gy, gx):
    """Bilinear sample a small source window rather than casting the whole raster."""
    y0, x0 = max(0, int(gy.min())), max(0, int(gx.min()))
    y1, x1 = int(gy.max()) + 2, int(gx.max()) + 2
    coords = np.meshgrid(gy - y0, gx - x0, indexing='ij')
    return ndi.map_coordinates(grid[y0:y1, x0:x1].astype(np.float32),
                               coords, order=1, mode='nearest', prefilter=False)


def full_water_level(sea):
    # Use the same float32 interpolation as LANDWET, including its rounding at
    # integer height boundaries. Recreating it with float32 coordinates shifts
    # some barely submerged pixels by one height unit.
    full = ndi.zoom(sea.astype(np.float32), 2, order=1)
    full *= 4
    np.maximum(full, VAN_LEVEL, out=full)
    return full


def water_levels(sea, surface, box):
    y0, y1, x0, x1 = box
    full = surface[y0:y1, x0:x1]
    half = np.maximum(sea[(y0+1)//2:(y1+1)//2, (x0+1)//2:(x1+1)//2].astype(np.float32) * 4,
                      VAN_LEVEL)
    return full, half


def wet_limits(height, full, half, box):
    """Integer-safe limits preserve both gate samplings after rounding."""
    wet = height < full
    split = np.ceil(full)
    lo = np.where(wet, np.float32(0), split)
    hi = np.where(wet, height_add(split, -1), np.float32(65535))
    even = np.s_[box[0] % 2::2, box[2] % 2::2]
    wet_half = height[even] < half
    lo[even] = np.maximum(lo[even], np.where(wet_half, np.float32(0), half))
    hi[even] = np.minimum(hi[even], np.where(wet_half, height_add(half, -1), np.float32(65535)))
    return wet, lo, hi


def protected_geometry(pack):
    def get(member):
        return pack.read(pack.get(member))

    ppd = get(CM + 'pathfinding.ppd')
    pos = 16
    for _ in range(struct.unpack_from('<i', ppd, 12)[0]):
        pos += 4 + struct.unpack_from('<i', ppd, pos)[0]
    types = (np.frombuffer(ppd, '<u2', np.prod(LOGIC) * 4, pos + 4)
             .reshape(*LOGIC, 4)[..., 3] >> 12)
    names, _, records = parse_tile_list(get(TILE))
    families = [folder(name).lower() for name in names]
    tagged = np.array([name == 'cliff_custom' or name.endswith('_mountains') for name in families])
    selected = records[tagged[records['s']]]
    y, x = rc(selected)
    side = np.array([tile_size(n) or 1 for n in names])[selected['s']]
    cliff_boxes = np.column_stack((4*y, 4*(y+side), 4*x, 4*(x+side)))
    return np.isin(types, (2, 5)), cliff_boxes


def hard_protection(box, types, cliffs, mask):
    y0, y1, x0, x1 = box
    yy = np.arange(y0, y1, dtype=np.float32)
    xx = np.arange(x0, x1, dtype=np.float32)
    row, col = 880 - yy / 8, xx / 8 - np.float32(0.5)
    keep = local_linear(types, row, np.maximum(0, col)) > np.float32(0.12)
    if mask is not None:
        if mask.shape == LOGIC:
            keep |= local_linear(mask, row, np.maximum(0, col)) > np.float32(0.12)
        else:
            keep |= mask[y0:y1, x0:x1]
    overlap = ((cliffs[:, 0] < y1) & (cliffs[:, 1] > y0)
               & (cliffs[:, 2] < x1) & (cliffs[:, 3] > x0))
    for a, b, c, d in cliffs[overlap]:
        keep[max(a-y0, 0):b-y0, max(c-x0, 0):d-x0] = True
    return keep


def prop_pads(pack, custom):
    raw = pack.read(pack.get(PROP))
    _, records, models = decode(raw)
    sources = [(records, models)]
    if not any('xiyu_gw/' in name.lower().replace('\\', '/') for _, name, _ in models):
        _, fallback, fallback_models = decode(GW.read_bytes())
        sources.append((fallback, [m for m in fallback_models
                                   if 'xiyu_gw/' in m[1].lower().replace('\\', '/')]))
    pads = []
    for rec, models in sources:
        for _, name, ids in models:
            norm = name.lower().replace('\\', '/')
            key = Path(norm).stem
            footprint = GW_FOOTPRINT.get(key)
            # Built-in vanilla wall pieces / gatehouses use the 3.08-unit campaign kit.
            if footprint is None and '/walls/' in norm:
                footprint = (0.6, 0.6) if 'tower' in key else (0.32, 1.54)
            if footprint is None and key == 'roman_port_wall_1':
                footprint = (0.32, 1.54)
            if footprint is None:
                continue
            for matrix in rec['m'][ids]:
                x, _, z = matrix[3, :3]
                scale = np.hypot(matrix[2, 0], matrix[2, 2])
                if scale <= 0:
                    continue
                along_x, along_z = matrix[2, [0, 2]] / scale
                y_px = (np.float32(1760.35) - z * np.float32(2.99511)) * 4 + np.float32(1.5)
                x_px = x * np.float32(2.99487) * 4 + np.float32(1.5)
                rx, rz = np.asarray(footprint, np.float32) * scale * np.float32(11.98)
                pads.append((y_px, x_px, max(1, rx), max(1, rz), along_x, -along_z))
    if custom:
        with custom.open(newline='', encoding='utf-8-sig') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != ['y_px', 'x_px', 'radius_px']:
                raise ValueError('pad CSV header must be y_px,x_px,radius_px')
            for row in reader:
                y, x, radius = (np.float32(row[k]) for k in reader.fieldnames)
                if not (0 <= y < SHAPE[0] and WEST <= x < SHAPE[1] and 1 <= radius <= 128):
                    raise ValueError('pad centre or radius out of bounds')
                pads.append((y, x, radius, radius, 1, 0))
    return np.asarray(pads, dtype=np.float32).reshape(-1, 6)


def pad_terrain(box, height, source, pads, roi, keep, wet):
    y0, y1, x0, x1 = box
    shape = height.shape
    total = np.zeros(shape, np.float32)
    weights = np.zeros(shape, np.float32)
    strongest = np.zeros(shape, np.float32)
    any_core = np.zeros(shape, bool)
    py, px, rx, rz, _, _ = pads.T
    reach = np.hypot(rx, rz) + PAD_RIM
    selected = (py+reach >= y0) & (py-reach < y1) & (px+reach >= x0) & (px-reach < x1)
    for y, x, wide, long, dx, dy in pads[selected]:
        radius = np.hypot(wide, long) + PAD_RIM
        a, b = max(y0, int(np.floor(y-radius))), min(y1, int(np.ceil(y+radius)) + 1)
        c, d = max(x0, int(np.floor(x-radius))), min(x1, int(np.ceil(x+radius)) + 1)
        window = np.s_[a-y0:b-y0, c-x0:d-x0]
        cy, cx = int(np.rint(y)), int(np.rint(x))
        if not (0 <= cy < SHAPE[0] and WEST <= cx < SHAPE[1]):
            continue
        yy = np.arange(a, b, dtype=np.float32)[:, None] - y
        xx = np.arange(c, d, dtype=np.float32)[None, :] - x
        along, across = xx * dx + yy * dy, -xx * dy + yy * dx
        distance = np.hypot(np.maximum(np.abs(along) - long, 0),
                            np.maximum(np.abs(across) - wide, 0))
        allowed = ~keep[window] & ~wet[window] & (roi[window] > 0)
        weight = smoothstep(1 - distance / PAD_RIM) * allowed
        core = (distance == 0) & allowed
        prior_core = any_core[window]
        weight[prior_core & ~core] = 0
        prior_weight = np.where(core & ~prior_core, np.float32(0), weights[window])
        target = np.float32(source[cy, cx])
        # An incremental weighted mean keeps every stored target in range.
        sum_weight = prior_weight + weight
        share = np.divide(weight, sum_weight, out=np.zeros_like(weight), where=sum_weight > 0)
        total[window] = blend(total[window], target, share)
        weights[window] = sum_weight
        strongest[window] = np.maximum(strongest[window], weight)
        any_core[window] |= core
    return blend(height, total, strongest), strongest > 0, any_core


def signed_distance(wet, half_band):
    if not wet.any() or wet.all():
        return None
    dry = ndi.distance_transform_edt(~wet).astype(np.float32)
    water = ndi.distance_transform_edt(wet).astype(np.float32)
    return np.clip(dry - water, -half_band, half_band)


def slope_envelopes(height, limit):
    """Bound the local slope by averaging upper and lower slope envelopes."""
    low = high = height
    for _ in range(PASSES):
        floor = height_add(ndi.minimum_filter(low, footprint=CROSS, mode='nearest'), limit)
        ceiling = height_add(ndi.maximum_filter(high, footprint=CROSS, mode='nearest'), -limit)
        low = np.minimum(low, floor)
        high = np.maximum(high, ceiling)
    return blend(low, high, np.float32(0.5))


def remove_spikes(height, strength, pin):
    # A constrained waterline or nearby feather can expose an isolated pixel
    # even after the initial median pass. Limit those peaks and pits only.
    tapered = np.where(pin, np.float32(0), strength)
    high = ndi.maximum_filter(height, footprint=NEIGHBORS, mode='nearest')
    low = ndi.minimum_filter(height, footprint=NEIGHBORS, mode='nearest')
    fixed = np.clip(height, height_add(low, -32), height_add(high, 32))
    return blend(height, fixed, tapered)


def spike_pixels(height):
    high = ndi.maximum_filter(height, footprint=NEIGHBORS, mode='nearest')
    low = ndi.minimum_filter(height, footprint=NEIGHBORS, mode='nearest')
    return (height - high >= 128) | (low - height >= 128)


def edit_block(source, box, roi, sea, surface, types, cliffs, mask, pads, band, slope):
    y0, y1, x0, x1 = box
    height = source[y0:y1, x0:x1].astype(np.float32)
    full, half = water_levels(sea, surface, box)
    wet, lo, hi = wet_limits(height, full, half, box)
    keep = hard_protection(box, types, cliffs, mask)
    # Retain the immediate neighbors of fixed terrain, so polishing cannot
    # turn the retained pixel into a new isolated peak or pit.
    keep = ndi.binary_dilation(keep, structure=SQUARE)
    strength = roi.copy()
    if keep.any() and not keep.all():
        strength *= smoothstep(ndi.distance_transform_edt(~keep).astype(np.float32) / 4)
    strength[keep] = 0

    candidate = ndi.median_filter(height, size=3, mode='nearest')
    half_band = np.float32(band / 2)
    signed = signed_distance(wet, half_band)
    if signed is not None:
        d = np.abs(signed)
        # The innermost samples straddle the zero contour by half a pixel.
        ramp = smoothstep((d - np.float32(0.5)) / (half_band - np.float32(0.5)))
        amplitude = min(np.float32(300), slope * half_band / np.float32(2))
        target = height_add(full, np.sign(signed) * (1 + amplitude * ramp))
        candidate = blend(candidate, target, smoothstep(1 - (d / half_band)**2))

    candidate = np.clip(candidate, lo, hi)
    candidate, pad_pixels, pad_core = pad_terrain(box, candidate, source, pads, strength, keep, wet)
    # Pin the pad, protected geometry and the exterior before the slope operation.
    active = (strength > 0) & ~pad_pixels
    seeded = np.clip(np.where(strength > 0, candidate, height), lo, hi)
    candidate = np.where(active, slope_envelopes(seeded, slope), seeded)
    finished = np.clip(blend(height, candidate, strength), lo, hi)
    for _ in range(3):
        finished = np.clip(remove_spikes(finished, roi, keep | pad_pixels), lo, hi)
    finished = np.rint(finished)
    # When a fixed pixel becomes isolated because its neighbors moved, keep
    # the original 3x3 neighborhood. All restored pixels already obey the
    # water and ROI constraints.
    original_spikes = spike_pixels(height)
    for _ in range(4):
        new_spikes = spike_pixels(finished) & ~original_spikes
        if not new_spikes.any():
            break
        revert = ndi.binary_dilation(new_spikes, structure=SQUARE) & ~pad_pixels
        finished[revert] = height[revert]
    return finished.astype('<u2'), pad_core


def blocks(boxes):
    if not boxes:
        return
    extents = [clipped_box(*b, RIM) for b in boxes]
    tile_ids = {(y, x) for a, b, c, d in extents
                for y in range(a//BLOCK, (b-1)//BLOCK+1)
                for x in range(max(c, WEST)//BLOCK, (d-1)//BLOCK+1)}
    for gy, gx in sorted(tile_ids):
        core = clipped_box(gy*BLOCK, (gy+1)*BLOCK, gx*BLOCK, (gx+1)*BLOCK)
        yield core, clipped_box(*core, HALO)


def verify_geometry(before, after, result, boxes):
    west = roi_ok = True
    for rows in all_rows():
        proposed, final = after[rows], result[rows]
        baseline = before[rows]
        west &= (np.array_equal(baseline[:, :WEST], proposed[:, :WEST])
                 and np.array_equal(baseline[:, :WEST], final[:, :WEST]))
        touched = (baseline != proposed) | (proposed != final)
        xs = np.flatnonzero(touched.any(axis=0))
        if xs.size:
            y0, y1, x0, x1 = clipped_box(rows.start, rows.stop, int(xs[0]), int(xs[-1]) + 1, RIM)
            weight = roi_weights((y0, y1, x0, x1), boxes)
            region = weight[rows.start-y0:rows.stop-y0, xs[0]-x0:xs[-1]-x0+1]
            roi_ok &= not np.any(touched[:, xs[0]:xs[-1]+1] & (region == 0))
    print('WEST_BYTE_IDENTICAL', 'PASS' if west else 'FAIL')
    print('ROI_ONLY', 'PASS' if roi_ok else 'FAIL')
    return west and roi_ok


def logic_signature(set_dir):
    signatures = {}
    for path in sorted(set_dir.glob('*.pack')):
        p = Pack(path)
        with p.fh:
            members = {CM + 'map_data.esf', CM + 'pathfinding.ppd', PROP, TILE}
            stat = os.fstat(p.fh.fileno())
            signatures[path.name] = (stat.st_dev, stat.st_ino, stat.st_size,
                                     stat.st_mtime_ns, stat.st_ctime_ns)
            for e in p.entries:
                name = e['name'].lower()
                if name in members or name.endswith('startpos.esf'):
                    signatures[path.name, name] = hashlib.sha256(p.read(e)).hexdigest()
    return signatures


def run_gate(script, args, cwd, scratch):
    env = dict(os.environ, TMPDIR=str(scratch), PYTHONDONTWRITEBYTECODE='1')
    proc = subprocess.run([sys.executable, '-B', str(script), *map(str, args)],
                          cwd=cwd, env=env, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT)
    print(proc.stdout.rstrip(), flush=True)
    return proc


def offline_gates(set_dir, before_path, result, sea, scratch):
    wet_path = scratch / 'wet.npy'
    wet = np.lib.format.open_memmap(wet_path, mode='w+', dtype=bool, shape=HALF)
    for rows in all_rows():
        h = result[rows][::2, ::2]
        s = sea[rows.start//2:(rows.stop+1)//2].astype(np.float32)
        wet[rows.start//2:(rows.stop+1)//2] = h < np.maximum(s * 4, VAN_LEVEL)
    wet.flush()
    fleet = run_gate(COAST / 'fleet15.py', [set_dir, wet_path], COAST, scratch)
    ok_fleet = fleet.returncode == 0 and re.search(r'^FLEET15 PASS\b', fleet.stdout, re.M)
    print('LANDWET baseline (H_BEFORE)', flush=True)
    base = run_gate(LANDWET, [set_dir, before_path], HERE, scratch)
    print('LANDWET polished', flush=True)
    actual = run_gate(LANDWET, [set_dir, result.filename], HERE, scratch)
    baseline_count = re.search(r'^LANDWET (\d+) hexes', base.stdout, re.M)
    output_count = re.search(r'^LANDWET (\d+) hexes', actual.stdout, re.M)
    ok_land = (base.returncode == actual.returncode == 0 and baseline_count and output_count
               and int(output_count[1]) <= int(baseline_count[1]))
    print('LANDWET_NOT_WORSE', 'PASS' if ok_land else 'FAIL')
    return bool(ok_fleet and ok_land)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('before', 'after', 'set', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--roi', nargs=4, type=int, action='append',
                        metavar=('R0', 'R1', 'C0', 'C1'))
    parser.add_argument('--protect', type=Path)
    parser.add_argument('--pads', type=Path)
    parser.add_argument('--shore-band', type=int, choices=range(5, 16), default=12)
    parser.add_argument('--slope', type=float, default=96, help='height units per pixel')
    args = parser.parse_args()
    disk_check()
    dest, set_dir = args.output.absolute(), args.set.resolve()
    if (dest.suffix != '.npy' or not dest.parent.resolve().is_relative_to(HERE)
            or dest.is_symlink() or dest.resolve().is_relative_to(set_dir)):
        raise ValueError('OUT_H must be a .npy under this task output and outside SET')
    inputs = [p for p in (args.before, args.after, args.protect, args.pads) if p is not None]
    if any(p.resolve() == dest.resolve() or (dest.exists() and dest.samefile(p)) for p in inputs):
        raise ValueError('OUT_H aliases an input')
    if not np.isfinite(args.slope) or not 1 <= args.slope <= 65535:
        raise ValueError('--slope must be between 1 and 65535')

    before = read_array(args.before, SHAPE, '<u2')
    after = read_array(args.after, SHAPE, '<u2')
    mask = np.load(args.protect, mmap_mode='r', allow_pickle=False) if args.protect else None
    if mask is not None and (mask.dtype != bool or mask.shape not in (SHAPE, LOGIC)):
        raise ValueError('--protect must be a bool NPY shaped like heights or the PPD grid')
    boxes = pixel_boxes(before, after, args.roi)
    print('ROI core bounds (y0 y1 x0 x1)', boxes, 'rim', RIM, 'px', flush=True)
    if not verify_geometry(before, after, after, boxes):
        return False

    signature = logic_signature(set_dir)
    path = set_dir / X
    pack = Pack(path)
    with pack.fh:
        sea = dds0(path, pack, 'lf_sea_height_map.dds')
        if sea.shape != HALF:
            raise ValueError(f'expected sea raster of shape {HALF}, found {sea.shape}')
        types, cliffs = protected_geometry(pack)
        pads = prop_pads(pack, args.pads)

    with tempfile.TemporaryDirectory(prefix='.terrain-polish-', dir=HERE) as tmp:
        scratch = Path(tmp)
        staged = scratch / 'height.npy'
        result = np.lib.format.open_memmap(staged, mode='w+', dtype='<u2', shape=SHAPE)
        for rows in all_rows():
            result[rows] = after[rows]
        surface = full_water_level(sea) if boxes else None
        edited = pad_pixels = 0
        for core, box in blocks(boxes):
            disk_check()
            roi = roi_weights(box, boxes)
            y0, y1, x0, x1 = core
            frame = np.s_[y0:y1, x0:x1]
            sub = np.s_[y0-box[0]:y1-box[0], x0-box[2]:x1-box[2]]
            if not roi[sub].any():
                continue
            new, pad_core = edit_block(after, box, roi, sea, surface, types, cliffs, mask, pads,
                                       args.shore_band, np.float32(args.slope))
            edited += int(np.count_nonzero(new[sub] != after[frame]))
            pad_pixels += int(np.count_nonzero(pad_core[sub]))
            result[frame] = new[sub]
        result.flush()
        del surface
        print('POLISH_PIXELS', edited, 'PAD_CORE_PIXELS', pad_pixels, flush=True)
        geometry_ok = verify_geometry(before, after, result, boxes)
        gate_ok = offline_gates(set_dir, args.before.resolve(), result, sea, scratch)
        logic_ok = signature == logic_signature(set_dir)
        print('LOGIC_UNTOUCHED', 'PASS' if logic_ok else 'FAIL')
        if geometry_ok and gate_ok and logic_ok:
            disk_check()
            os.replace(staged, dest)
            return True
    return False


if __name__ == '__main__':
    try:
        ok = main()
    except (Exception, KeyboardInterrupt) as exc:
        print(f'ERROR {type(exc).__name__}: {exc}', file=sys.stderr, flush=True)
        ok = False
    except SystemExit as exc:
        if exc.code:
            print('TERRAIN_POLISH_FAIL')
        raise
    print('TERRAIN_POLISH_OK' if ok else 'TERRAIN_POLISH_FAIL', flush=True)
    sys.exit(0 if ok else 1)

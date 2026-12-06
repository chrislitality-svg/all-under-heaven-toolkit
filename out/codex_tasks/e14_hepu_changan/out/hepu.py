"""Height-only preview and prototype for the Hepu coast."""
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[3]
BUILD = ROOT / 'out/build/east_geo_r6/w23'
sys.path[:0] = [str(ROOT / p) for p in ('tools', 'pytools')]
from pack import Pack
import t1_mapdata as mdlib

X = 'zz_xiyu_x_east_v8.pack'
TX = 'terrain\\campaigns\\xiyu_attila_map\\'
CM = 'campaign_maps\\xiyu_attila_map\\'
BASE = BUILD / 'content/p11_c16r9'
BOX = (1518, 1576, 225, 261)  # c0,c1,r0,r1, exclusive highs
HALO = 32
SIGMA = 5.5
MAX_HOLE = 3 * 64


def dds(pack, name):
    entry = pack.get(TX + name)
    pack.fh.seek(entry['offset'])
    h, w = struct.unpack_from('<II', pack.fh.read(128), 12)
    return np.memmap(pack.path, '<u2', 'r', entry['offset'] + 128, (h, w))


def get(pack, name):
    return pack.read(pack.get(CM + name))


def logic(pack):
    md = mdlib.MapDataModel(mdlib.parse_esf(get(pack, 'map_data.esf')))
    sea = np.array([bool(q.kids()[1].value) for q in md.region_records()])
    lake = np.array([key == 'att_sea_lake' or key.startswith('att_sea_lake_') for key in md.keys()])
    grid = np.frombuffer(md.grid, np.uint8).reshape(md.h, md.w, 7)
    rid = (grid[..., 0].astype('u2') | (grid[..., 1].astype('u2') << 8)) & 511
    raw = get(pack, 'pathfinding.ppd')
    off = 16
    for _ in range(struct.unpack_from('<i', raw, 12)[0]):
        off += 4 + struct.unpack_from('<i', raw, off)[0]
    types = np.frombuffer(raw, '<u2', md.w * md.h * 4, off + 4).reshape(md.h, md.w, 4)[..., 3] >> 12
    protected = set()
    for rec in md.region_records():
        for child in rec.kids():
            if isinstance(child, mdlib.RNode) and child.name == 'SETTLEMENT_INFO':
                _, _, positions, area = child.kids()[:4]
                if positions.groups:
                    for node in (positions, area):
                        protected.update((fields[0].value, fields[1].value) for _, fields in node.groups)
    for _ in range(2):
        protected |= {n for c, r in protected for n in mdlib.hex_neighbours(c, r, md.w, md.h)}
    ring = np.zeros(types.shape, bool)
    for c, r in protected:
        ring[r, c] = True
    ring |= types == 3  # Protect the exact extra PPD port cells as well.
    return types, sea[rid] | lake[rid] | np.isin(types, [1, 8]), ring


def waterline(surface, shape, yy, xx):
    # The same coordinate transform as ndi.zoom(surface, 2, order=1) as used by LANDWET.
    y = yy * (surface.shape[0] - 1) / (shape[0] - 1)
    x = xx * (surface.shape[1] - 1) / (shape[1] - 1)
    ys, xs = int(y[0]), int(x[0])
    source = surface[ys:int(y[-1]) + 2, xs:int(x[-1]) + 2].astype(np.float32)
    return np.maximum(4 * ndi.map_coordinates(source, np.meshgrid(y - ys, x - xs, indexing='ij'), order=1), 3522)


def enclosed(wet):
    # Eight-way connectivity treats a diagonal link to a river or the sea as open.
    labels, count = ndi.label(wet, np.ones((3, 3)))
    borders = np.unique(np.r_[labels[:, 0], labels[:, -1], labels[0, :], labels[-1, :]])
    size = np.bincount(labels.ravel(), minlength=count + 1)
    return labels, size, set(borders)


def panel(depth, scale):
    lut = np.empty((*depth.shape, 3), 'u1')
    lut[depth >= 0] = (225, 217, 178)
    shallow = (depth < 0) & (depth >= -160)
    lut[shallow] = (159, 10, 8)
    deep = depth < -160
    t = np.clip((-depth[deep] - 160) / 1650, 0, 1)
    lut[deep] = np.c_[10 - 6*t, 18 - 14*t, 200 - 165*t].astype('u1')
    im = Image.fromarray(lut)
    return im.resize((im.width*scale, im.height*scale), Image.Resampling.NEAREST)


def pair(a, b, title, scale, dest):
    ims = [panel(k, scale) for k in (a, b)]
    w, h = ims[0].size
    im = Image.new('RGB', (2*w + 8, h + 66), '#171717')
    dr = ImageDraw.Draw(im)
    dr.text((8, 6), title, fill='white', font_size=15)
    dr.text((8, 27), 'North up  |  Dry land', fill='#e1d9b2', font_size=13)
    dr.text((153, 27), 'Shallow water', fill='#ff625a', font_size=13)
    dr.text((262, 27), 'Deep water', fill='#929cff', font_size=13)
    dr.text((8, 46), 'r9', fill='white', font_size=13)
    dr.text((w + 16, 46), 'Height-only prototype', fill='white', font_size=13)
    for i, p in enumerate(ims):
        im.paste(p, (i*(w + 8), 66))
    im.save(dest)


def main():
    pack = Pack(BASE / X)
    height, surface = (dds(pack, n) for n in ('lf_height_map.dds', 'lf_sea_height_map.dds'))
    types, water_logic, port_ring = logic(pack)
    c0, c1, r0, r1 = BOX
    y0, y1, x0, x1 = height.shape[0]-8*r1, height.shape[0]-8*r0, 8*c0, 8*c1
    y = np.arange(y0-HALO, y1+HALO)
    x = np.arange(x0-HALO, x1+HALO)
    crop = np.ix_(y, x)
    old = height[crop]
    line = waterline(surface, height.shape, y, x)
    h = old.astype('f4')
    wet = h < line
    ly, lx = 7043 - y, x
    coord = np.ix_(ly//8, lx//8)
    sea = water_logic[coord]
    fleet_sea = np.isin(types[coord], (1, 8))
    port = port_ring[coord]
    # Centre is the union of the central 4x4 of the specified area and the
    # calibrated centre used for fleet geometry (4 pixels north of its centre).
    center = np.ix_((ly % 8 >= 2) & (ly % 8 <= 5), (lx % 8 >= 2) & (lx % 8 <= 5))
    core = np.zeros_like(wet)
    core[center] = True
    center = np.ix_(np.isin((7040-y) % 8, (0,1,6,7)), (lx % 8 >= 2) & (lx % 8 <= 5))
    core[center] = True
    port_water = port & wet
    freeze_wet = port_water | (fleet_sea & core & wet)
    freeze_dry = (types[coord] == 0) & core & ~wet
    # LANDWET groups north-origin blocks and then reverses them (a 4 px north shift).
    gate_coord = np.ix_(879 - y//8, lx//8)
    gate_land = types[gate_coord] == 0
    labels, sizes, borders = enclosed(wet)
    fill = np.zeros_like(wet)
    preserve = np.zeros_like(wet)
    hole_rows = []
    for i in range(1, len(sizes)):
        if i in borders:
            continue
        m = labels == i
        iy, ix = np.nonzero(m)
        inside_box = (iy.min() >= HALO and iy.max() < len(y)-HALO and
                      ix.min() >= HALO and ix.max() < len(x)-HALO)
        eligible = inside_box and sizes[i] < MAX_HOLE and not np.any(m & (sea | port))
        if eligible:
            fill |= m
        elif sizes[i] < MAX_HOLE:
            preserve |= m
        hole_rows.append((int(x[ix.min()]), int(y[iy.min()]), int(sizes[i]), bool(eligible), int((m&sea).sum()), int((m&port).sum())))

    seed = ~wet | fill
    smoothed = ndi.gaussian_filter(seed.astype('f4'), SIGMA, mode='nearest')
    margin = np.minimum(np.minimum(y-y0, y1-1-y)[:,None], np.minimum(x-x0,x1-1-x))
    # Fade smoothing into the original shape at box edges.
    influence = np.clip(margin / (SIGMA * 2), 0, 1)
    land = ((smoothed - .5) * influence + (seed.astype('f4')-.5) * (1-influence)) >= 0
    land |= fill | freeze_dry
    land &= ~(freeze_wet | preserve)
    shore_in, shore_out = ndi.distance_transform_edt(land), ndi.distance_transform_edt(~land)
    raised = land & wet & (margin >= 0)
    lower = ~land & ~wet & (margin > 0)
    h[raised] = np.ceil(line + np.clip(300 + 18 * shore_in, 300, 400))[raised]
    h[lower] = np.floor(line - np.clip(300 + 32 * shore_out, 300, 600))[lower]
    # Blend depths on the existing wet side up to 10 px from the shifted
    # coast. Clamp to wet, with a smaller blend beside individual filled holes.
    flips = raised | lower
    dist_to_edits = ndi.distance_transform_edt(~flips)
    wet_ramp = wet & ~land & (shore_out <= 10) & (margin > 0)
    alpha = (.7 * np.clip(1 - (dist_to_edits-1)/8, 0, 1) *
             np.clip(margin/10, 0, 1))
    target = line - np.clip(252 + 39*shore_out, 300, 600)
    h[wet_ramp] = np.minimum(np.ceil(line)-1, np.rint(h*(1-alpha)+target*alpha))[wet_ramp]
    # Preserve originally wet port pixels in both the full and native half resolution.
    native_y, native_x = np.ix_(y[::2]//2, x[::2]//2)
    native_line = np.maximum(surface[native_y, native_x].astype('f4')*4, 3522)
    old_half = old[::2, ::2] < native_line
    new_half = h[::2, ::2]
    half_revert = (port | (fleet_sea & core))[::2, ::2] & old_half & (new_half >= native_line)
    new_half[half_revert] = old[::2, ::2][half_revert]
    # Never lose a single visible sea hex under the exact FLEET15 sampling.
    lost = 0
    for r in range(r0-2, r1+2):
        for c in range(c0-1, c1+1):
            if types[r, c] not in (1, 8):
                continue
            j = (4*(880-r)-2-y[0]//2)
            k = 4*c-x[0]//2
            s = np.s_[j:j+4, k:k+4]
            if np.count_nonzero(old_half[s]) >= 5 > np.count_nonzero(new_half[s] < native_line[s]):
                lost += 1
                # Restore the wet side of this hex's 8x8 raster, avoiding a sparse grid of isolated puddles.
                pix = np.s_[2*j:2*j+8, 2*k:2*k+8]
                revert = wet[pix] & (h[pix] >= line[pix])
                h[pix][revert] = old[pix][revert]
                revert_half = old_half[s] & (new_half[s] >= native_line[s])
                new_half[s][revert_half] = old[::2, ::2][s][revert_half]
    # Prevent any previously stable type-0 hex from crossing LANDWET's 50% threshold.
    revert_landwet = 0
    for j in range((-y[0]) % 8, len(y)-7, 8):
        for k in range(0, len(x)-7, 8):
            s = np.s_[j:j+8, k:k+8]
            if gate_land[j,k] and np.count_nonzero(wet[s]) < 32 <= np.count_nonzero(h[s] < line[s]):
                revert_landwet += 1
                revert = ~wet[s] & (h[s] < line[s])
                h[s][revert] = old[s][revert]
    h = h.astype('<u2')
    assert not np.any((h < line) & freeze_dry)
    assert not np.any((h >= line) & freeze_wet)
    assert not np.any((h != old) & (margin < 0))
    assert not np.any((h[::2, ::2] >= native_line) & old_half & port[::2, ::2])
    assert not np.any((h < line) & fill)
    print('Closed water components (x_px, y_px, area_px, fill, logic_water_px, port_ring_px):', hole_rows)
    if '--preview-only' not in sys.argv:
        dest = np.lib.format.open_memmap(OUT / 'h_hepu.npy', 'w+', dtype='<u2', shape=height.shape)
        dest[:] = height
        dest[crop] = h
        dest.flush()
        proto = np.lib.format.open_memmap(OUT / 'work/wet_hepu.npy', 'w+', dtype=bool, shape=surface.shape)
        for j in range(0, len(proto), 128):
            s = np.s_[j:j+128, :]
            proto[s] = dest[::2, ::2][s] < np.maximum(surface[s].astype('i4')*4, 3522)
        proto.flush()
        for j in range(0, len(height), 128):
            ys = np.s_[j:j+128, :]
            yr, xr = np.nonzero(dest[ys] != height[ys])
            assert ((yr+j >= y0) & (yr+j < y1) & (xr >= x0) & (xr < x1)).all()
    before, after = old - line, h - line
    edit = np.s_[HALO:-HALO, HALO:-HALO]
    pair(before[edit], after[edit], 'Hepu coast | columns 1518-1575, rows 225-260', 2, OUT/'views/hepu_overview.png')
    detail = np.ix_((y>=5032)&(y<5136), (x>=12304)&(x<12504))
    pair(before[detail], after[detail], 'Hepu bay | square-block survey area', 4, OUT/'views/hepu_bay.png')
    a_lab, a_sizes, a_edges = enclosed(h < line)
    n_left = sum(0 < a_sizes[i] < MAX_HOLE and i not in a_edges and np.any((a_lab==i)&(margin>=0))
                 for i in range(1,len(a_sizes)))
    print(f'Raised {np.count_nonzero(h>old)} / lowered {np.count_nonzero(h<old)} height pixels.')
    print(f'Wet-to-dry {np.count_nonzero(wet&(h>=line))} / dry-to-wet {np.count_nonzero(~wet&(h<line))}.')
    print(f'Filled {sum(r[3] for r in hole_rows)} original enclosed holes ({fill.sum()} pixels).')
    print(f'Final small enclosed components touching box (including protected features): {n_left}.')
    print(f'Fleet visibility repairs {lost}; type-0 LANDWET repairs {revert_landwet}.')
    print('Verified no edits outside box and no newly inundated type-0 centre pixels or dried r9 port-ring water.')


if __name__ == '__main__':
    main()

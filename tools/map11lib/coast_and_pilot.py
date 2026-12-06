# Vendored 11-25 into tools/map11lib from out/codex_tasks/f17_water_steps/out/coast_and_pilot.py (recovered from Codex session logs; folder deleted 11-25)
"""Prepare local terrain and sea-height edits without writing any input pack."""
import argparse
import csv
import json


from scipy.spatial import cKDTree
from water_grid import (EAST, R8, ROOT, TX, Terrain,
                        bounds, ndi, np, section)

COAST_BOX = {
    "jiangxia": (1607, 1658, 342, 383),
    "jiankang_mouth": (1672, 1738, 372, 408),
    "hh_mouth": (1663, 1720, 453, 491),
}
PILOT_BOX = (1611, 1640, 428, 460)
WL = 6732
ROAD_CELLS = EAST / "w23/div09/n11/final_v20i/road_cells_09.npy"
FOOTPRINTS = R8 / "data/footprints_world09i_x09i.json"
SECTIONS = ROOT / "out/codex_tasks/f13_look34p/out/river-audit/sections.csv"


def easing(x):
    x = np.clip(x, 0, 1)
    return x*x*(3-2*x)


def expand(s):
    return s.repeat(2, 0).repeat(2, 1)


def take_centers(a):
    return a.reshape(a.shape[0]//2, 2, a.shape[1]//2, 2).mean((1, 3))


def distance(a):
    return ndi.distance_transform_edt(a)


def signed(a):
    return distance(a) - distance(~a)


def protected(terrain, box, include_roads=True):
    y0, y1, x0, x1 = bounds(box)
    marks = np.zeros((y1-y0, x1-x0), bool)

    def cell(c, r):
        x, y = c*8-x0, (880-r)*8-y0
        if -8 < x < marks.shape[1] and -4 < y < marks.shape[0]+4:
            marks[max(y-4, 0):y+4, max(x, 0):x+8] = True

    for footprint in json.loads(FOOTPRINTS.read_text()).values():
        for c, r in footprint.get("town", []):
            cell(int(c), int(r))
    if include_roads:
        for c, r in np.load(ROAD_CELLS):
            cell(int(c), int(r))
    marks |= terrain.footprints(box, terrain.family == "river_crossing")
    return expand(take_centers(marks) > 0)


def coast(terrain, h_all, s_all, name, box):
    h = section(terrain.height, box).astype(np.float32)
    s = section(terrain.surface[0], box, 2)
    plane = expand(s).astype(np.float32)*4
    old = h < plane
    # Select the sea-level shore only. Raised lake surfaces retain their own plane.
    sea = old & (plane == WL)
    near = distance(~sea)
    y, x = np.indices(h.shape)
    boundary = np.minimum.reduce([y, x, h.shape[0]-1-y, h.shape[1]-1-x])
    window = easing((boundary-2)/24)
    support = (1-easing((near-36)/20)) * window
    protection = protected(terrain, box)
    # Dry protected tiles below the sea plane must neither move nor be flooded.
    danger = protection & ~old & (h < WL+48)
    if danger.any():
        support *= easing(distance(~danger)/16)
    new_s = np.maximum(s, np.rint(take_centers(support)*1683)).astype("<u2")

    # Use a continuous signed-distance gradient at the waterline. Keep the
    # original wet mask, the deep offshore bed and the protected footprints.
    shore = ndi.gaussian_filter(signed(sea), 1.35)
    on_land = ~old & ~protection & (new_s.repeat(2, 0).repeat(2, 1) > s.repeat(2, 0).repeat(2, 1))
    new_h = h.copy()
    wet_edge = sea & ~protection & (shore < 9) & (window > 0)
    wet_target = WL - np.maximum(22, np.maximum(shore, 0) * 125)
    new_h[wet_edge] -= (window*np.maximum(h-wet_target, 0))[wet_edge]
    # Stay above the same surface even when bilinear sampling reaches in from
    # the next texel. Preserve dry bank topography when it already clears it.
    extended = ndi.maximum_filter(expand(new_s).astype(np.float32)*4, 3)
    dry_floor = np.minimum(extended, WL) + np.clip(-shore*90, 24, 460) * window
    new_h[on_land] = np.maximum(h, dry_floor)[on_land]
    # A mouth reads from the last bend through the lip. Ease the abrupt inland
    # shoulder towards the river while retaining grade at towns and roads.
    if name == "hh_mouth":
        _, _, x0, _ = bounds(box)
        c = (x+x0-4)/8
        by_shore = (1-easing((near-10)/23))*easing((c-1668)/4)*(1-easing((c-1682)/5))
        room = easing(distance(~protection)/12) if protection.any() else 1
        shoulder = WL+60+100*np.maximum(-shore, 0)
        new_h -= np.where(on_land, np.maximum(new_h-shoulder, 0)*by_shore*room, 0)
        new_h[on_land] = np.maximum(new_h, dry_floor)[on_land]
    new_h = np.rint(new_h).astype("<u2")
    new = new_h < expand(new_s).astype(np.int32)*4
    assert not (old & ~new).any(), name
    assert not ((new != old) & protection).any(), name
    assert not (new & ~old).any(), (name, int((new & ~old).sum()))
    section(h_all, box)[:] = new_h
    section(s_all, box, 2)[:] = new_s
    print(name, "height/sea changes", int((new_h != h).sum()), int((new_s != s).sum()),
          "wet flips", int((new != old).sum()), flush=True)


def yellow_sections():
    with SECTIONS.open() as f:
        rows = list(csv.DictReader(f))
    return (np.array([float(row["s"]) for row in rows]),
            np.array([(float(row["c"])*8+4, (880-float(row["r"]))*8) for row in rows]))


def pilot(terrain, h_all, s_all):
    box = PILOT_BOX
    h = section(terrain.height, box).astype(np.float32)
    s = section(terrain.surface[0], box, 2)
    old = h < expand(s).astype(np.float32)*4
    stations, path = yellow_sections()
    y0, _, x0, _ = bounds(box)
    y, x = np.indices(h.shape)
    station_x = np.interp(np.linspace(18, 43, 1001), stations, path[:, 0])
    station_y = np.interp(np.linspace(18, 43, 1001), stations, path[:, 1])
    dist, nearest = cKDTree(np.column_stack((station_x, station_y))).query(
        np.stack((x+x0, y+y0), -1))
    along = 18 + nearest/40
    # Ten full stations west of the Puyang pinch, with transitions at both ends.
    start, stop = 25, 35
    weight = easing((along-(start-4))/4)*(1-easing((along-stop)/4))
    dist_bank = -ndi.gaussian_filter(signed(old), 1.0)
    wet_support = 1-easing((dist_bank-34)/12)
    p = protected(terrain, box)
    # Share one local plane across both banks. The full-height reach slopes
    # gently east before joining the original 6732 plane at its ends.
    high = 7432 - 24*(np.clip(along, start, stop)-start)
    rise = (high-WL)*weight
    s_full = expand(s).astype(np.float32)*4
    platform = (WL + rise) * wet_support
    support = s_full + np.maximum(platform-s_full, 0)*easing(weight*4)
    new_s = np.maximum(s, np.rint(take_centers(support)/4)).astype("<u2")
    water_plane = expand(new_s).astype(np.float32)*4
    new_h = h.copy()
    live = (weight > 0) & (dist < 70) & ~p
    # Keep the reference shoreline and bring the bed back up. The first two
    # hexes of bank use a 150 u/px grade, capped by existing relief.
    bed = water_plane - np.clip(-dist_bank*128, 48, 1000)
    wet = live & old
    new_h[wet] += (weight*(bed-h))[wet]
    dry = live & ~old & (dist_bank < 29)
    slope = water_plane+np.clip(dist_bank*150, 45, 2650)
    new_h[dry] += (weight*(slope-h)*(1-easing((dist_bank-16)/13)))[dry]
    # Ensure dry areas stay dry even where the mip-0 platform extends outside
    # the contour, while preserving protected town and crossing heights.
    potential = ndi.maximum_filter(water_plane, 3)
    new_h[~old & ~p] = np.maximum(new_h, np.where(
        potential > expand(s).astype(np.float32)*4, potential + 20, 0))[~old & ~p]
    new_h = np.rint(new_h).astype("<u2")
    new = new_h < water_plane
    assert not (new != old).any(), ("pilot water flips", int((new != old).sum()),
                                    int(((new != old)&p).sum()))
    assert np.array_equal(new_h[p], h[p])
    section(h_all, box)[:] = new_h
    section(s_all, box, 2)[:] = new_s
    core = (along >= start) & (along <= stop)
    bank = core & (dist_bank >= 8) & (dist_bank <= 16)
    print("PILOT_PLANE stations", start, stop, "height",
          np.percentile(water_plane[core & old], [0,50,100]).tolist(), "bank height over plane",
          np.percentile((new_h-water_plane)[bank], [25,50,75]).tolist(),
          "changes height/sea", int((new_h!=h).sum()), int((new_s!=s).sum()), flush=True)


def save_surface(terrain, top, output):
    with output.open("wb") as f:
        entry = terrain.pack.get(TX+"lf_sea_height_map.dds")
        terrain.pack.fh.seek(entry["offset"])
        f.write(terrain.pack.fh.read(128))
        f.write(top.tobytes())
        active = top != terrain.surface[0]
        previous = top
        for i, original in enumerate(terrain.surface[1:], 1):
            h, w = original.shape
            dirty = take_centers(active[:h*2, :w*2]) > 0
            # Keep whole original west texels even when a coarse texel
            # straddles the documented west boundary.
            dirty[:, :int(np.ceil(940*4/(2**i)))] = False
            level = original.copy()
            py, px = np.nonzero(dirty)
            src = previous
            avg = (src[py*2, px*2].astype(np.float32)+src[py*2+1, px*2] +
                   src[py*2, px*2+1]+src[py*2+1, px*2+1])/4
            level[dirty] = np.rint(avg).astype("<u2")
            f.write(level.tobytes())
            active = level != original
            previous = level
        assert f.tell() == entry["size"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("coast", "pilot"))
    parser.add_argument("input")
    parser.add_argument("work")
    args = parser.parse_args()
    from pathlib import Path
    work = Path(args.work)
    work.mkdir()
    t = Terrain(args.input)
    h = np.lib.format.open_memmap(work/"height.npy", mode="w+", dtype="<u2", shape=t.height.shape)
    h[:] = t.height
    s = np.array(t.surface[0])
    if args.mode == "coast":
        for n, box in COAST_BOX.items():
            coast(t, h, s, n, box)
    else:
        pilot(t, h, s)
    h.flush()
    save_surface(t, s, work/"lf_sea_height_map.dds")
    print("WATER_TERRAIN_PREPARED", args.mode)


if __name__ == "__main__":
    main()

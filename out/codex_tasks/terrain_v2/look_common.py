"""terrain_v2 look layer (forests, ground, sea): shared reading, geography and writing.

Grids used here:
  hex grid    (880, 2040), row 0 = SOUTH (the forest recipe's convention), x = hex column
  tile grid   (1761, 4080), row 0 = NORTH (tile_list convention), 2 tile cells per hex
  HQ pixels   (7044, 16320) north-down, 8 px per hex, 4 px per tile cell
Only reads packs; writers return bytes and the caller writes the pack through derive_mt2.pack_writer."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
C = HERE.parent                     # out/codex_tasks
ROOT = C.parents[1]                 # attila-map
sys.dont_write_bytecode = True
for p in (C / "mt0_baseline/out", C / "mt2_heights/out", C / "surface_1203", ROOT / "tools", ROOT / "pytools"):
    if str(p) not in sys.path:
        sys.path.append(str(p))

import numpy as np
from scipy import ndimage as ndi

from mt_lib import Packs, Campaign, read_tiles, read_trees, encode_trees, tile_family, tile_shape, norm, TREE, stock_paths  # noqa: E402,F401

MAP = "xiyu_attila_map"
TILE_LIST = "terrain\\campaigns\\xiyu_attila_map\\terrain.tile_list"
TREE_LIST = "campaign_maps\\xiyu_attila_map\\display\\trees\\trees.campaign_tree_list"
SEA_DDS = "terrain\\campaigns\\xiyu_attila_map\\lf_sea_colour.dds"
MAP_DATA = "campaign_maps\\xiyu_attila_map\\map_data.esf"
HR, HC = 880, 2040                  # hex rows, cols
NR, NC = 1761, 4080                 # tile cells
WEST_HEX = 940                      # west of hex col 940 stays byte-identical (MAP_STYLE_V2)
EA_HEX = 1400                       # East Asia scope (lon ~103 E), where WM measured
RIVER_FAMS = ("river", "river_start", "river_mouth", "river_crossing")
ROAD_FAMS = ("roads", "roads_climate", "river_crossing")
SEA_LEVEL_FLOOR = 3522


def file_sha(path):
    h = sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 23), b""):
            h.update(chunk)
    return h.hexdigest()


def log(msg, t0=[None]):
    import time
    if t0[0] is None:
        t0[0] = time.time()
    print(f"[{time.time() - t0[0]:6.1f}s] {msg}", flush=True)


# ------------------------------------------------------------------ geography
# lon/lat of a hex centre: quadratic fit on 16 settlements with known real positions (max error 0.17 lon, 0.26 lat).
# (col, row) are map_data slot positions; row grows to the NORTH.
_LON = (105.9417, 20.4135, -0.1241, 0.1363, 0.1760, -0.0769)
_LAT = (34.6912, 0.1706, 9.9277, -0.0622, -0.2269, -0.4978)


def lonlat(col, row_south_up):
    cn = (np.asarray(col, float) - 1500) / 300
    rn = (np.asarray(row_south_up, float) - 430) / 150
    basis = (np.ones_like(cn), cn, rn, cn * cn, cn * rn, rn * rn)
    lon = sum(k * b for k, b in zip(_LON, basis))
    lat = sum(k * b for k, b in zip(_LAT, basis))
    return lon, lat


def hex_lonlat():
    yy, xx = np.indices((HR, HC))
    return lonlat(xx + 0.5, yy + 0.5)


def smooth_noise(shape, sigma, seed):
    a = ndi.gaussian_filter(np.random.default_rng(seed).standard_normal(shape).astype("f4"), sigma)
    return (a - a.mean()) / max(float(a.std()), 1e-6)


# ------------------------------------------------------------------ reading one x pack
class XMap:
    """Everything the look steps need from one x pack (after the heights and water steps)."""

    def __init__(self, pack):
        self.pack = Path(pack)
        with Packs((str(self.pack),)) as p:
            ca = Campaign(p, MAP)
            self.tile_raw = p.read(TILE_LIST)
            self.tree_raw = p.read(TREE_LIST)
            self.hq = np.array(ca.height())                  # (7044, 16320)
            self.sh = np.array(ca.surface())                 # (3522, 8160)
            self.md_raw = p.read(MAP_DATA)
            try:
                self.markers = ca.markers()
            except KeyError:
                self.markers = None
        self.coords = Coordinates_()
        self.t = read_tiles(self.tile_raw)
        self.names = list(self.t.names)
        self.r, self.c = self.t.rc
        self.famn = np.array([tile_family(n) for n in self.names])
        self.kn = np.array([max(tile_shape(n)) for n in self.names])
        self.tree_header, self.trees = read_trees(self.tree_raw)

    # --- water ------------------------------------------------------------------------------------------------
    def wet_px(self):
        """Visible water per HQ pixel: h < 3522, or h < 4 x sea-surface height (main-map rule). The 4 x rule only
        counts east of hex 1016 next to water material (mt3 calibration) -- here we take the plain rule everywhere
        east, which can only call MORE pixels wet, so trees stay off any pixel that might show water."""
        h = self.hq[:8 * HR, :8 * HC]
        shu = np.repeat(np.repeat(self.sh[:4 * HR, :4 * HC], 2, 0), 2, 1).astype(np.int32)
        wet = (h < SEA_LEVEL_FLOOR) | (h < 4 * shu)
        wet[:, :8 * 1016] = h[:, :8 * 1016] < SEA_LEVEL_FLOOR
        return wet

    # --- decals ------------------------------------------------------------------------------------------------
    def layer_cover(self, layer, fams):
        """Tile cells (north-down) covered by layer-`layer` records of the given families."""
        m = np.zeros((NR, NC), bool)
        sel = (self.t.records["a"] == layer) & np.isin(self.famn[self.t.records["s"]], fams)
        k = self.kn[self.t.records["s"]]
        for r, c, s in zip(self.r[sel], self.c[sel], k[sel]):
            m[r:r + s, c:c + s] = True
        return m

    def road_points(self):
        """Road stroke centres in hex units (x, y south-up), from the tile-database stencils (surface_1203.plan_roads)."""
        from plan_roads import road_strokes
        line, _ = road_strokes(self.tile_raw)
        rr, cc = np.nonzero(line)
        return np.column_stack(((cc + 0.5) / 2.0, HR - (rr + 0.5) / 2.0)), line

    # --- settlements ------------------------------------------------------------------------------------------
    def settlements(self):
        """(main slots, other slots) as hex-centre points (x, y south-up), from map_data SETTLEMENT_INFO."""
        import t1_mapdata as T1
        model = T1.MapDataModel(T1.parse_esf(self.md_raw))
        main, other = [], []
        for rec in model.region_records():
            f = {name: v for _, name, _, v in T1.region_fieldmap(rec)}
            if f.get("is_sea") or "oob" in str(f.get("key", "")).lower():
                continue
            slots = [s["pos"] for s in f.get("SETTLEMENT_INFO", {}).get("slots", [])]
            if slots:
                main.append(tuple(map(int, slots[0])))
                other.extend(tuple(map(int, s)) for s in slots[1:])
        main = np.asarray(main, float).reshape(-1, 2) + 0.5
        other = np.asarray(other, float).reshape(-1, 2) + 0.5
        return main, other

    def marker_points(self):
        """Prop markers (Great Wall, wonders, decor) as hex points (x, y south-up) with model names."""
        if self.markers is None:
            return np.zeros((0, 2)), np.zeros(0, object)
        from mt_lib import Coordinates
        _, recs, models = self.markers
        name = np.empty(len(recs), object)
        for _, s, idx in models:
            name[idx] = s.lower()
        t = recs["m"][:, 3, :3].astype(float)
        px, py = Coordinates().world_to_pixel(t[:, 0], t[:, 2])
        return np.column_stack((px / 8.0, HR - (py + 4) / 8.0 + 0.5)), name


class Coordinates_:
    """Tree table <-> hex (x, y south-up) for this map (tree header extent x1 = 1362.34, z1 = 679.65)."""

    @staticmethod
    def tree_to_hex(header, x, z):
        _, x0, z0, x1, z1 = struct.unpack("<I4f", header)
        return (np.asarray(x, float) - x0) / (x1 - x0) * HC, (np.asarray(z, float) - z0) / (z1 - z0) * HR

    @staticmethod
    def hex_to_tree(header, hx, hy):
        _, x0, z0, x1, z1 = struct.unpack("<I4f", header)
        return x0 + np.asarray(hx, float) / HC * (x1 - x0), z0 + np.asarray(hy, float) / HR * (z1 - z0)


def tree_ground_line(xm):
    """y = a * h + b fitted on the WEST (vanilla) trees of this pack, h = HQ pixel under the tree (tree_ground.py rule)."""
    hs, ys = [], []
    H = xm.hq
    for _, r in xm.trees:
        if not len(r):
            continue
        hx, hy = xm.coords.tree_to_hex(xm.tree_header, r["x"], r["z"])
        west = hx < 1016
        px = np.clip((hx[west] * 8).astype(int), 0, H.shape[1] - 1)
        py = np.clip(((HR - hy[west]) * 8).astype(int), 0, H.shape[0] - 1)
        hs.append(H[py, px].astype(float))
        ys.append(r["y"][west].astype(float))
    a, b = np.polyfit(np.concatenate(hs), np.concatenate(ys), 1)
    return float(a), float(b)


def write_pack(base, out, members):
    """Copy BASE to OUT replacing `members` {internal name: bytes}; type-4 packs only."""
    from pack import Pack
    from derive_mt2 import pack_writer
    pk = Pack(str(base))
    if pk.bitmask & 15 != 4:
        raise SystemExit("base pack is not type 4")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    pack_writer(pk, out, {norm(k): v for k, v in members.items()})
    tmp = out.with_suffix(".pack.tmp")
    if tmp.exists():
        tmp.replace(out)
    pk.fh.close()
    return file_sha(out)


def tree_family(name):
    return norm(name).split("\\")[-2] if "\\" in norm(name) else name


def dump(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str) + "\n")

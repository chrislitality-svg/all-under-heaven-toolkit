"""Shared code for the east small-river step (plan_rivers / apply_rivers / river_gate). Read only.

Geometry (measured on the vanilla west half of the base tile list, see REPORT.md):
  * every 2x2 river-family piece covers exactly one logic hex: tile col = 2q, tile row
    y = 2 * (880 - r) - 1 - (q & 1)  (r counts from the south, odd hex columns sit half a hex north);
  * neighbouring pieces sit at tile offsets N (-2,0), S (+2,0), NE (-1,+2), SE (+1,+2), SW (+1,-2), NW (-1,-2);
  * a piece's ports are hex directions. They come from the piece's blend.dds (channel 2 = river water,
    channel 3 = junction branch / mouth sea) after the flag transform: rotate the image counter-clockwise
    by k * 90 deg (flag 16/32/64/128 -> k 0/1/2/3), then flip it vertically (image row 0 = south).
    Flag bit 4 (20/36/68/132) does not move the ports.
"""
from __future__ import annotations

import io
import re
import struct
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
C = ROOT / "out/codex_tasks"
sys.dont_write_bytecode = True
sys.path[:0] = [str(C / "mt0_baseline/out"), str(ROOT / "tools"), str(C / "c42_editor_v2/out/source"),
                str(ROOT / "out/build/east_geo/w23")]

from mt_lib import Packs, Campaign, read_tiles, tile_family, tile_shape, TILE, RETAIL  # noqa: E402

TILE_LIST = "terrain\\campaigns\\xiyu_attila_map\\terrain.tile_list"
NR, NC = 1761, 4080
HR, HC = 880, 2040
EAST_T = 2032
EAST_Q = 1016
WL = 3522
RIVER_FAMS = ("river", "river_start", "river_mouth", "river_crossing")
DEFAULT_HEX = C / "ridges_1203/s1/stage/hex_r7f.hex"

# hex directions, index = bit of the logic river edge mask (roadgraph.DIRS order)
DN = ("N", "NE", "SE", "S", "SW", "NW")
DIRS = (((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)),
        ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1)))
TOFF = {0: (-2, 0), 1: (-1, 2), 2: (1, 2), 3: (2, 0), 4: (1, -2), 5: (-1, -2)}
OPP = lambda d: (d + 3) % 6  # noqa: E731


def file_sha(path):
    h = sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 23), b""):
            h.update(chunk)
    return h.hexdigest()


def nb(q, r, d):
    dq, dr = DIRS[q & 1][d]
    nq, nr = q + dq, r + dr
    if 0 <= nq < HC and 0 <= nr < HR:
        return nq, nr
    return None


def hex_dist(a, b):
    def cube(q, r):
        return q, r - (q - (q & 1)) // 2
    ax, az = cube(*a)
    bx, bz = cube(*b)
    return max(abs(ax - bx), abs(az - bz), abs((-ax - az) - (-bx - bz)))


def hex_to_tile(q, r):
    """top-left tile cell (row, col) of the 2x2 piece on hex (q, r)."""
    return 2 * (HR - r) - 1 - (q & 1), 2 * q


def tile_to_hex(y, c):
    """inverse of hex_to_tile for on-lattice pieces; None when off the lattice."""
    if c & 1:
        return None
    q = c // 2
    t = y + 1 + (q & 1)
    if t & 1:
        return None
    return q, HR - t // 2


def hex_centre_px(q, r):
    """centre of the hex in height-map pixels (row, col): 4 px per tile cell."""
    y, x = hex_to_tile(q, r)
    return 4 * (y + 1), 4 * (x + 1)


def parts(name):
    return name.lower().replace("/", "\\").split("\\")


def is_river_family(name):
    p = parts(name)
    return len(p) > 3 and p[3] in RIVER_FAMS


# ---------------------------------------------------------------- piece catalogue

def _ports_from_mask(m):
    """mask (H, W) in image orientation -> list of (side, pos) where side in T,B,L,R and pos in cells (0..2)."""
    out = []
    H, W = m.shape
    for side, line, n in (("T", m[1, :], W), ("B", m[-2, :], W), ("L", m[:, 1], H), ("R", m[:, -2], H)):
        idx = np.flatnonzero(line)
        if not len(idx) or len(idx) > 0.8 * n:
            continue
        for run in np.split(idx, np.flatnonzero(np.diff(idx) > 2) + 1):
            out.append((side, float(run.mean()) * 2.0 / n))
    return out


def transform_img(a, f):
    """image array -> world orientation (row 0 north) for flag f."""
    k = {16: 0, 32: 1, 64: 2, 128: 3}[f & 0xF0]
    return np.flipud(np.rot90(a, k))


def port_dir(side, pos):
    """side/pos in WORLD orientation (row 0 north) -> hex direction index."""
    if side == "T":
        return 0
    if side == "B":
        return 3
    if side == "R":
        return 1 if pos < 1.0 else 2
    return 5 if pos < 1.0 else 4


class Catalogue:
    """River-family pieces from the retail tiles packs: blend masks, footprints and ports.

    A piece's blend.dds covers its footprint plus a 1-cell apron on every side at 32 px per tile cell
    (2x2 -> 128 px, 4x2 -> 192x128, 8x5 -> 320x224); it is anchored at tile (row - 1, col - 1) after the
    flag transform. Measured on vanilla: neighbouring 2x2 ports meet within 0.1 cell in 89 % of seams."""

    FLAGS = (16, 20, 32, 36, 64, 68, 128, 132)

    def __init__(self):
        from PIL import Image
        self.masks = {}
        paths = [RETAIL / f for f in ("tiles.pack", "tiles2.pack", "tiles3.pack", "tiles4.pack")]
        with Packs(paths) as p:
            keys = sorted(k for k in p._index if k.startswith("terrain\\tiles\\campaign\\river")
                          and k.endswith("\\blend.dds"))
            for k in keys:
                name = k[:-len("\\blend.dds")]
                im = Image.open(io.BytesIO(p.read(k)))
                im.load()
                self.masks[name] = np.array(im.convert("RGBA"))
        self._ports = {}
        self._fine = {}

    def has(self, name):
        return name.lower() in self.masks

    def river_mask(self, name, f):
        """world-oriented bool mask (row 0 north) of the river water, 32 px per cell incl. the apron."""
        a = self.masks[name.lower()].copy()
        fam = parts(name)[3]
        junction = "junction" in name.lower()
        if junction:
            # a small water blob touches the top edge of channel 2; the branch is channel 3
            a[:20, :, 2] = 0
        w = transform_img(a, f)
        riv = w[:, :, 2] > 128
        if junction or fam == "river_start":
            riv |= w[:, :, 3] > 128
        return riv, w

    def fine(self, name, f, R=4):
        """(mask at R px per cell incl. apron, footprint rows, footprint cols)."""
        key = (name.lower(), f, R)
        if key not in self._fine:
            from PIL import Image
            m, _ = self.river_mask(name, f)
            H, W = m.shape
            small = np.array(Image.fromarray(m.astype(np.uint8) * 255).resize((W * R // 32, H * R // 32),
                                                                                Image.BILINEAR)) > 64
            self._fine[key] = (small, H // 32 - 2, W // 32 - 2)
        return self._fine[key]

    def ports(self, name, f):
        """2x2 pieces: 'dirs' = hex directions of the river ports, 'pos' = {dir: coordinate along the
        shared edge in cells, world, relative to the piece origin}, 'sea' = 2x2 sea share (mouths)."""
        key = (name.lower(), f)
        if key in self._ports:
            return self._ports[key]
        riv, w = self.river_mask(name, f)
        pos = {}
        for side, line in (("T", riv[32, 32:96]), ("B", riv[95, 32:96]), ("L", riv[32:96, 32]), ("R", riv[32:96, 95])):
            idx = np.flatnonzero(line)
            if not len(idx):
                continue
            for run in np.split(idx, np.flatnonzero(np.diff(idx) > 2) + 1):
                u = float(run.mean() + 0.5) / 32.0
                d = port_dir(side, u)
                pos.setdefault(d, u)
        sea = None
        if parts(name)[3] == "river_mouth":
            sm = w[32:96, 32:96, 3] > 128
            sea = sm.reshape(2, 32, 2, 32).mean((1, 3))
        res = {"dirs": tuple(sorted(pos)), "pos": pos, "sea": sea}
        self._ports[key] = res
        return res


def seam_gap(pa, da, pb):
    """distance (cells) between port da of piece A and the facing port of piece B at the hex offset da."""
    if da not in pa["pos"] or OPP(da) not in pb["pos"]:
        return None
    dy, dx = TOFF[da]
    ua, ub = pa["pos"][da], pb["pos"][OPP(da)]
    along = dx if da in (0, 3) else dy
    return abs(ua - (ub + along))


# ---------------------------------------------------------------- base pack

class Base:
    """Tile list, heights, visible water of one x pack (read only)."""

    def __init__(self, pack, heights=True):
        self.pack = Path(pack)
        self.raw = None
        with Packs((self.pack,)) as p:
            ca = Campaign(p, "xiyu_attila_map")
            self.raw = p.read(ca.terrain + "terrain.tile_list")
            if heights:
                self.hq = np.array(ca.height())
                self.sh = np.array(ca.surface())
        self.t = read_tiles(self.raw)
        self.rec = self.t.records
        self.names = list(self.t.names)
        self.r, self.c = self.t.rc
        famn = np.array([tile_family(n) for n in self.names])
        self.fam = famn[self.rec["s"]]
        self.shape_n = [tile_shape(n) for n in self.names]
        if heights:
            S = np.maximum(4 * np.repeat(np.repeat(self.sh.astype(np.int32), 2, 0), 2, 1)[:self.hq.shape[0], :self.hq.shape[1]], WL)
            self.wet_px = self.hq < S
            self.S = S
            H, W = self.hq.shape
            self.wet_cell = self.wet_px[:4 * NR, :].reshape(NR, 4, NC, 4).mean((1, 3)) if H >= 4 * NR else \
                np.pad(self.wet_px, ((0, 4 * NR - H), (0, 0))).reshape(NR, 4, NC, 4).mean((1, 3))

    def river_idx(self, east=True):
        sel = np.isin(self.fam, RIVER_FAMS) & (self.rec["a"] == 7)
        if east is True:
            sel &= self.c >= EAST_T
        elif east is False:
            sel &= self.c < EAST_T
        return np.flatnonzero(sel)

    def hex_heights(self, sigma=0.0):
        """mean height of each hex's 2x2 piece footprint (8x8 px), (HR, HC) indexed [r, q]."""
        hq = self.hq
        out = np.zeros((HR, HC), np.float32)
        for par in (0, 1):
            qs = np.arange(par, HC, 2)
            for r in range(HR):
                y0 = 4 * (2 * (HR - r) - 1 - par)
                if y0 < 0 or y0 + 8 > hq.shape[0]:
                    continue
                out[r, qs] = hq[y0:y0 + 8].reshape(8, HC, 8).mean((0, 2), dtype=np.float32)[qs]
        if sigma:
            from scipy import ndimage as ndi
            out = ndi.gaussian_filter(out, sigma)
        return out

    def hex_wet(self):
        """visible-water share of each hex's 2x2 footprint, [r, q]."""
        out = np.zeros((HR, HC), np.float32)
        for par in (0, 1):
            qs = np.arange(par, HC, 2)
            for r in range(HR):
                y = 2 * (HR - r) - 1 - par
                if y < 0 or y + 2 > NR:
                    continue
                out[r, qs] = self.wet_cell[y:y + 2].reshape(2, HC, 2).mean((0, 2))[qs]
        return out


class Logic:
    def __init__(self, path=DEFAULT_HEX):
        from hexbuild_1016 import MapHex16
        self.path = str(path)
        hx = MapHex16.load(str(path))
        a = np.frombuffer(hx.cells, "u1").reshape(HR, HC, 16)
        self.a = a
        self.kind = a[:, :, 0] & 3
        self.impass = (a[:, :, 2] & 8) != 0
        self.slot = (a[:, :, 2] >> 4).astype(np.int32) - 1
        self.region = ((a[:, :, 1].astype(np.int32) << 5) | (a[:, :, 0] >> 3)) - 1
        self.river = a[:, :, 4] & 0x3F
        self.road = (a[:, :, 3] & 0x7E) >> 1


def lonlat_to_hex(lon, lat):
    """project geo_v6 (w23 world, 880 rows, row 0 south) -> (q, r) ints."""
    import geo_v6
    col, row = geo_v6.to_cell(lat, lon)
    return int(round(float(col))), int(round(float(row)))

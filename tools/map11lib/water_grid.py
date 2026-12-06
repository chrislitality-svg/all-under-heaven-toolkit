# Vendored 11-25 into tools/map11lib from out/codex_tasks/f17_water_steps/out/water_grid.py (recovered from Codex session logs; folder deleted 11-25)
"""Read shipped terrain and tile footprints in a shared 8 px/hex coordinate system."""
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

TASK = Path(__file__).resolve().parent
ROOT = TASK.parents[1]
R6 = ROOT / "out/build/east_geo_r6"
R8 = R6 / "w23/world/r8"
EAST = ROOT / "out/build/east_geo"
CONTENT = R6 / "w23/content"
BASE = CONTENT / "v12_look34p"
X = "zz_xiyu_x_east_v8.pack"
TX = "terrain\\campaigns\\xiyu_attila_map\\"
CM = "campaign_maps\\xiyu_attila_map\\"
sys.path[:0] = [str(R6 / "tiles"), str(ROOT / "tools")]
from pack import Pack
import tiles as T

BOXES = {
    "nile": (540, 565, 320, 358),
    "nile_delta": (520, 565, 360, 372),
    "danube": (366, 405, 555, 578),
    "jiangxia": (1615, 1650, 350, 375),
    "jiankang": (1680, 1720, 380, 400),
    "cj_mouth": (1700, 1730, 382, 400),
    "hh_mouth": (1670, 1712, 462, 482),
    "baima": (1613, 1638, 431, 458),
    "mengjin": (1592, 1624, 425, 451),
}


def bounds(box, step=1):
    c0, c1, r0, r1 = box
    return (880 - r1) * 8 // step, (880 - r0) * 8 // step, c0 * 8 // step, c1 * 8 // step


def section(a, box, step=1):
    y0, y1, x0, x1 = bounds(box, step)
    return a[y0:y1, x0:x1]


class Terrain:
    def __init__(self, content):
        self.path = Path(content) / X
        self.pack = Pack(self.path)
        assert self.pack.coherent
        with tempfile.NamedTemporaryFile() as f:
            f.write(self.payload(TX + "terrain.tile_list"))
            f.flush()
            self.header, self.table, self.names, self.records = T.read_tile_list(f.name)
        self.rows, self.cols = T.rc(self.records)
        self.family = np.array([T.folder(n) for n in self.names])[self.records["s"]]
        self.size = np.array([T.tile_size(n) or 1 for n in self.names])[self.records["s"]]
        self.height = self.dds("lf_height_map.dds")[0]
        self.low = self.dds("lf_height_map_lq.dds")[0]
        self.surface = self.dds("lf_sea_height_map.dds")

    def payload(self, name):
        return self.pack.read(self.pack.get(name))

    def dds(self, name):
        entry = self.pack.get(TX + name)
        with self.path.open("rb") as f:
            f.seek(entry["offset"])
            header = f.read(128)
        h, w = struct.unpack_from("<II", header, 12)
        count, = struct.unpack_from("<I", header, 28)
        levels, offset = [], 128
        for _ in range(max(count, 1)):
            levels.append(np.memmap(self.path, "<u2", "r", entry["offset"] + offset, (h, w)))
            offset += h * w * 2
            h, w = max(1, h // 2), max(1, w // 2)
        assert offset == entry["size"], (name, offset, entry["size"])
        return levels

    def overlap(self, box):
        y0, y1, x0, x1 = bounds(box, 4)
        return ((self.rows + self.size > y0) & (self.rows < y1) &
                (self.cols + self.size > x0) & (self.cols < x1))

    def footprints(self, box, selected):
        y0, y1, x0, x1 = bounds(box, 4)
        grid = np.zeros((y1 - y0, x1 - x0), bool)
        for i in np.flatnonzero(selected & self.overlap(box)):
            y, x, k = self.rows[i] - y0, self.cols[i] - x0, self.size[i]
            grid[max(0, y):y+k, max(0, x):x+k] = True
        return grid.repeat(4, 0).repeat(4, 1)

    def sample_surface(self, box, level=0):
        # Bilinear texel-center sampling with a border so crop edges match their neighbors.
        y0, y1, x0, x1 = bounds(box)
        scale = 2 << level
        ys = (np.arange(y0, y1) + 0.5) / scale - 0.5
        xs = (np.arange(x0, x1) + 0.5) / scale - 0.5
        y, x = max(0, int(ys[0])), max(0, int(xs[0]))
        source = self.surface[level][y:int(ys[-1])+2, x:int(xs[-1])+2].astype(np.float32)
        return ndi.map_coordinates(source, np.meshgrid(ys-y, xs-x, indexing="ij"),
                                   order=1, mode="nearest") * 4

    def water(self, box):
        return self.sample_surface(box) > section(self.height, box)

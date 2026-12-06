"""阿提拉主战役地图共用读库。只读包文件。编码函数返回字节，由调用方决定保存位置。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import struct
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "out/build/east_geo/w21/detail"),
                str(ROOT / "pytools")]
from pack import Pack
import markers as marker_format

BASE = ROOT / "out/release/v18b_final"
RETAIL = Path.home() / "Library/Application Support/Steam/steamapps/common/Total War Attila/TotalWarAttilaData/data"
EAST_COL, EAST_ASIA_COL = 1016, 1400
TILE = np.dtype([("s", "<i4"), ("pos", "<u4"), ("f", "u1"), ("a", "u1"), ("b", "u1"),
                 ("hmin", "<f4"), ("hmax", "<f4")])
TREE = np.dtype([("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("attrs", "V3")])


def norm(name):
    return str(name).lower().replace("/", "\\")


class Packs:
    """PFH4 readers, first pack wins for duplicate internal paths. Use as a context manager."""
    def __init__(self, paths):
        self._packs = []
        self._index = {}
        try:
            for path in paths:
                pack = Pack(path)
                self._packs.append(pack)
                if not pack.coherent:
                    raise ValueError(f"Truncated or invalid pack: {path}")
                for entry in pack.entries:
                    self._index.setdefault(norm(entry["name"]), (pack, entry))
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        for pack in self._packs:
            pack.fh.close()

    def entry(self, name):
        return self._index[norm(name)]

    def read(self, name):
        pack, entry = self.entry(name)
        raw = pack.read(entry)
        if len(raw) != entry["size"]:
            raise EOFError(name)
        return raw

    def dds(self, name):
        """Read the DDS header and map each mip directly to the actual owning pack."""
        pack, entry = self.entry(name)
        pack.fh.seek(entry["offset"])
        header = pack.fh.read(min(entry["size"], 148))
        layout, kind = dds_layout(header, entry["size"])
        return kind, tuple(np.memmap(pack.path, dtype, "r", entry["offset"] + offset, shape)
                           for offset, dtype, shape in layout)


def dds_layout(header, length):
    """Main-map L16 and BGRA8 DDS. The returned mip offsets include the DDS header."""
    if header[:4] != b"DDS " or struct.unpack_from("<I", header, 4)[0] != 124:
        raise ValueError("Invalid DDS")
    height, width = struct.unpack_from("<II", header, 12)
    mips, = struct.unpack_from("<I", header, 28)
    fmt, fourcc, bits, red, green, blue, alpha = struct.unpack_from("<7I", header, 80)
    if (fmt, fourcc, bits, red, green, blue, alpha) == (131072, 0, 16, 65535, 0, 0, 0):
        kind, dtype, channels = "L16", np.dtype("<u2"), ()
    elif (fmt, fourcc, bits, red, green, blue, alpha) == (65, 0, 32, 0xff0000, 0xff00, 0xff, 0xff000000):
        kind, dtype, channels = "BGRA8", np.dtype("u1"), (4,)
    else:
        raise ValueError(f"Unsupported DDS format {(fmt, fourcc, bits, red, green, blue, alpha)}")
    offset = 128
    levels = []
    for _ in range(max(mips, 1)):
        levels.append((offset, dtype, (height, width, *channels)))
        offset += height * width * dtype.itemsize * (channels[0] if channels else 1)
        height, width = max(1, height // 2), max(1, width // 2)
    if offset != length:
        raise ValueError(f"DDS length {length}, expected {offset}")
    return levels, kind


@dataclass(frozen=True)
class TileList:
    header: bytes
    names: tuple[str, ...]
    records: np.ndarray

    @property
    def dimensions(self):
        """Tile width, tile height, hex width, hex height."""
        return struct.unpack_from("<4I", self.header, 36)

    @property
    def rc(self):
        return (self.records["pos"] >> 16).astype(np.int32), (self.records["pos"] & 65535).astype(np.int32)


def read_tiles(raw):
    version, count = struct.unpack_from("<II", raw)
    if version != 11 or raw[76] != 1:
        raise ValueError("Unexpected tile_list version")
    strings, = struct.unpack_from("<I", raw, 77)
    names, pos = [], 81
    for _ in range(strings):
        length, = struct.unpack_from("<H", raw, pos)
        pos += 2
        names.append(raw[pos:pos + length].decode("latin1"))
        pos += length
    if pos + count * TILE.itemsize != len(raw):
        raise ValueError("Invalid tile_list length")
    records = np.frombuffer(raw, TILE, count, pos)
    if count and (records["s"].min() < 0 or records["s"].max() >= strings):
        raise ValueError("Invalid tile_list string index")
    return TileList(raw[:76], tuple(names), records)


def tile_family(name):
    parts = norm(name).split("\\")
    return parts[3] if len(parts) > 3 else ""


def tile_shape(name):
    """Nominal NxM model class in tile cells. The engine allocation is square."""
    parts = norm(name).split("\\")
    m = re.match(r"(\d+)x(\d+)", parts[4]) if len(parts) > 4 else None
    return tuple(map(int, m.groups())) if m else (1, 1)


def read_trees(raw):
    header = raw[:20]
    count, = struct.unpack_from("<I", raw, 20)
    pos = 24
    models = []
    for _ in range(count):
        n, = struct.unpack_from("<H", raw, pos)
        pos += 2
        name = raw[pos:pos + n].decode("latin1")
        pos += n
        k, = struct.unpack_from("<I", raw, pos)
        pos += 4
        models.append((name, np.frombuffer(raw, TREE, k, pos)))
        pos += k * TREE.itemsize
    if pos != len(raw):
        raise ValueError("Invalid tree table length")
    return header, models


def encode_trees(header, models):
    chunks = [header, struct.pack("<I", len(models))]
    for name, records in models:
        encoded = name.encode("latin1")
        chunks.extend((struct.pack("<H", len(encoded)), encoded,
                       struct.pack("<I", len(records)), np.asarray(records, dtype=TREE).tobytes()))
    return b"".join(chunks)


def read_markers(raw, *, particle=False):
    head, dtype = ((marker_format.HEAD_E, marker_format.RT_E) if particle
                   else (marker_format.HEAD, marker_format.RT))
    return marker_format.decode(raw, head, dtype)


def encode_markers(header, records, models):
    chunks = [header, struct.pack("<I", len(records)), records.tobytes(), struct.pack("<H", len(models))]
    for flag, name, refs in models:
        encoded = name.encode("utf-16le")
        chunks.extend((struct.pack("<HH", flag, len(encoded) // 2), encoded,
                       struct.pack("<I", len(refs)), np.asarray(refs, dtype="<u4").tobytes()))
    return b"".join(chunks)


@dataclass(frozen=True)
class Coordinates:
    """Continuous (x,y) pixels in north-down rasters, and (x,z) in south-up world space."""
    hex_rows: int = 880

    def hex_to_pixel(self, c, r):
        return 8 * np.asarray(c) + 4, (self.hex_rows - np.asarray(r)) * 8

    def pixel_to_hex(self, x, y):
        return (np.floor(np.asarray(x) / 8).astype(np.int32),
                self.hex_rows - np.floor((np.asarray(y) + 4) / 8).astype(np.int32))

    def pixel_to_world(self, x, y):
        return (np.asarray(x) / (4 * 2.99487),
                (2 * self.hex_rows + .94 - np.asarray(y) / 4) / 2.99511)

    def world_to_pixel(self, x, z):
        return (np.asarray(x) * (4 * 2.99487),
                (2 * self.hex_rows + .94 - np.asarray(z) * 2.99511) * 4)

    def hex_to_world(self, c, r):
        return self.pixel_to_world(*self.hex_to_pixel(c, r))

    def world_to_hex(self, x, z):
        return self.pixel_to_hex(*self.world_to_pixel(x, z))

    def tree_to_pixel(self, header, x, z):
        """Tree table has its own declared extent, as used in tree_ground/west_records."""
        _, x0, z0, x1, z1 = struct.unpack("<I4f", header)
        return (np.asarray(x, dtype=float) - x0) * (x1 - x0) ** -1 * self.hex_width8(x1), (
            1 - (np.asarray(z, dtype=float) - z0) / (z1 - z0)) * self.hex_rows * 8

    @staticmethod
    def hex_width8(world_width):
        return round(world_width * 1016 / 678.5) * 8


class Campaign:
    def __init__(self, packs, name):
        self.packs = packs
        self.name = name
        self.terrain = f"terrain/campaigns/{name}/"
        self.map = f"campaign_maps/{name}/"
        self.coords = Coordinates(720 if name == "main_attila_map" else 880)

    def tiles(self):
        return read_tiles(self.packs.read(self.terrain + "terrain.tile_list"))

    def height(self, mip=0):
        return self.packs.dds(self.terrain + "lf_height_map.dds")[1][mip]

    def surface(self, mip=0):
        return self.packs.dds(self.terrain + "lf_sea_height_map.dds")[1][mip]

    def sea_colour(self, mip=0):
        return self.packs.dds(self.terrain + "lf_sea_colour.dds")[1][mip]

    def trees(self):
        return read_trees(self.packs.read(self.map + "display/trees/trees.campaign_tree_list"))

    def markers(self, *, particle=False):
        name = "particle_emitter_marker" if particle else "prop_marker"
        return read_markers(self.packs.read(self.terrain + name + ".markers"), particle=particle)


def stock_paths():
    return (RETAIL / "terrain.pack", RETAIL / "data.pack")


def base_paths():
    return (BASE / "zz_xiyu_x_east_v8.pack", BASE / "zz_xiyu_east_v8.pack")


def selftest():
    coords = Coordinates()
    x, y = coords.hex_to_pixel(np.array([0, 1400, 2039]), np.array([0, 440, 879]))
    assert (y == [7040, 3520, 8]).all()
    for delta, row in ((-4.001, 441), (-4, 440), (3.999, 440), (4, 439)):
        assert tuple(coords.pixel_to_hex(11200, 3520 + delta)) == (1400, row)
    np.testing.assert_allclose(coords.world_to_pixel(*coords.pixel_to_world(x, y)), [x, y])
    assert coords.world_to_hex(*coords.hex_to_world(1400, 440)) == (1400, 440)
    for paths, name, width, rows in ((stock_paths(), "main_attila_map", 1016, 720),
                                      (base_paths(), "xiyu_attila_map", 2040, 880)):
        with Packs(paths) as vfs:
            m = Campaign(vfs, name)
            assert m.tiles().dimensions == (2 * width, 2 * rows + 1, width, rows)
            assert m.height().shape == (8 * rows + 4, 8 * width)
            assert m.surface().shape == (4 * rows + 2, 4 * width)
            assert m.sea_colour().shape == (rows, width, 4)
            assert encode_trees(*m.trees()) == vfs.read(m.map + "display/trees/trees.campaign_tree_list")
            for particle, leaf in ((False, "prop_marker"), (True, "particle_emitter_marker")):
                assert encode_markers(*m.markers(particle=particle)) == vfs.read(m.terrain + leaf + ".markers")
            print(name, "pack/tile/DDS/tree/markers OK")
    print("MT_LIB_SELFTEST_OK (map11 coordinate boundaries and inverse verified)")


if __name__ == "__main__":
    selftest()

#!/usr/bin/python3
# Vendored 11-25 into tools/map11lib from out/codex_tasks/m3_lake_alpha_decal/out/build_alpha_lakes.py
"""Build Attila campaign lake decals from look34c-era lake cells and two PFH4 packs."""

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[1])  # repo root
import argparse
from collections import Counter
from dataclasses import dataclass, field
import hashlib
import io
from pathlib import Path
import re
import struct
import sys
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
from scipy.spatial import cKDTree

OUT = Path(_AUH_ROOT + '/out/codex_tasks/m3_lake_alpha_decal/out')
ROOT = OUT.parents[3]
BUILD = ROOT / "out/build/east_geo_r6"
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "tools"), str(BUILD / "tiles")]
from pack import Pack, build_pack
from tiles import REC_DT, rc

GAME = Path.home() / "Library/Application Support/Steam/steamapps/common/Total War Attila/TotalWarAttilaData/data"
N9 = ROOT / "out/build/east_geo/w23/integrate/n9lakes/run_v20"
STRIP = BUILD / "w23/world/t09_n9v20/lake_strip.npy"
TILE = "terrain\\tiles\\campaign\\"
ALPHA = "terrain\\textures\\campaign\\alpha\\"
DB_NAME = TILE + "tile_database.bin"
FAMILY = "lakalp09"
DONOR = TILE + "mud_03\\8x8"
SIDE = 8
TEXELS = 32
CORE = SIDE * TEXELS
PADDED = CORE + 2 * TEXELS
QINGHAI = (818, 2815)
OLD = ("lake09", "lakecst09")
FLAGS = {16: 0, 32: 1, 64: 2, 128: 3}
PREVIEWS = {
    QINGHAI: ("qinghai", "Qinghai Lake"),
    (571, 2318): ("ebinur", "Ebinur Lake"),
    (659, 2435): ("bosten", "Bosten Lake"),
    (713, 2540): ("lop_nur", "Lop Nur"),
}
LAKE_NAMES = {
    (256, 2934): "Baikal",
    (446, 3319): "Hulun",
    (455, 3347): "Hulun satellite",
    (459, 3341): "Hulun satellite",
    (475, 2330): "Zaysan",
    (513, 2049): "Balkhash",
    (523, 2260): "Alakol",
    (640, 2131): "Issyk-Kul",
    (989, 3326): "Chao Lake (class 12)",
    **{pos: name for pos, (_, name) in PREVIEWS.items()},
}
RECORD_START = re.compile(rb"\x03\x00[\x10-\x7f]\x00terrain\\tiles\\campaign\\")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def pstr(value):
    value = value.encode("ascii") if isinstance(value, str) else value
    return struct.pack("<H", len(value)) + value


def read_str(data, offset):
    size = struct.unpack_from("<H", data, offset)[0]
    end = offset + 2 + size
    require(end <= len(data), "Truncated length-prefixed string")
    return data[offset + 2:end].decode("ascii"), end


@dataclass
class TileDef:
    raw: bytes
    path: str
    family: str
    mask: str
    width: int
    height: int
    alpha: str
    mask_end: int
    alpha_end: int


def parse_definition(raw):
    require(raw[:2] == b"\x03\0", "Unsupported tile definition version")
    path, end = read_str(raw, 2)
    family, end = read_str(raw, end)
    mask, mask_end = read_str(raw, end)
    width, height = struct.unpack_from("<II", raw, mask_end)
    alpha, alpha_end = read_str(raw, mask_end + 22)
    require(path.startswith(TILE) and family == path.split("\\")[3], f"Invalid tile path/family {path}")
    return TileDef(raw, path, family, mask, width, height, alpha, mask_end, alpha_end)


def parse_database(data):
    require(data[:8] == b"FASTBIN0", "Expected FASTBIN0 database")
    material_count = u32(data, 0xD6)
    end = 0xDA
    materials = []
    for _ in range(material_count):
        name, end = read_str(data, end + 2)
        materials.append(name)
        end += 44
    starts = [m.start() for m in RECORD_START.finditer(data, end)]
    require(starts and starts[0] >= end + 4, "Missing tile definition table")
    count_offset = starts[0] - 4
    require(u32(data, count_offset) == len(starts), "Tile database count does not match record boundaries")
    entries = {}
    for a, b in zip(starts, starts[1:] + [len(data)]):
        entry = parse_definition(data[a:b])
        require(entry.path not in entries, f"Duplicate tile definition {entry.path}")
        entries[entry.path] = entry
    return count_offset, materials, entries


def create_definition(donor, path, alpha, occupancy):
    return (
        donor.raw[:2] + pstr(path) + pstr(FAMILY) + pstr(occupancy)
        + donor.raw[donor.mask_end:donor.mask_end + 22]
        + pstr(alpha) + donor.raw[donor.alpha_end:]
    )


def parse_tile_list(data):
    require(u32(data, 0) == 11 and data[76] == 1, "Expected tile list version 11")
    end = 81
    names = []
    for _ in range(u32(data, 77)):
        name, end = read_str(data, end)
        names.append(name)
    count = u32(data, 4)
    require(end + REC_DT.itemsize * count == len(data), "Tile list has inconsistent lengths")
    records = np.frombuffer(data, REC_DT, count=count, offset=end)
    require(count > 0 and records["s"].min() >= 0 and records["s"].max() < len(names),
            "Tile list string index outside table")
    return names, end, records


def make_tile_list(original, strings_end, count_names, extra_names, records):
    header = bytearray(original[:81])
    struct.pack_into("<I", header, 4, len(records))
    struct.pack_into("<I", header, 77, count_names + len(extra_names))
    return bytes(header) + original[81:strings_end] + b"".join(map(pstr, extra_names)) + records.tobytes()


def height_map(data, shape):
    rows, cols = shape
    size = struct.unpack_from("<II", data, 12)
    require(data[:4] == b"DDS " and size == (4 * rows, 4 * cols), f"Unexpected height DDS size {size}")
    return np.frombuffer(data, "<u2", count=size[0] * size[1], offset=128).reshape(size)


def bounds_height(heights, row, col, size):
    # Conservative 9-pixel halo from tiles.record_heights, for this small set of records.
    pixels = heights[max(0, 4 * row - 9):4 * (row + size) + 9,
                     max(0, 4 * col - 9):4 * (col + size) + 9]
    return pixels.min() / 65535.0, pixels.max() / 65535.0


@dataclass
class Lake:
    label: int
    row: int
    col: int
    cells: int
    elevation: int
    source: np.ndarray
    blocks: dict = field(default_factory=dict)
    old_indices: list = field(default_factory=list)
    water_pixels: int = 0

    @property
    def name(self):
        return LAKE_NAMES.get((self.row, self.col), "Unnamed")

    @property
    def ratio(self):
        return self.water_pixels / (self.cells * TEXELS ** 2)


def find_lakes(strip_path, layer_path, shape, heights, only):
    rows, cols = shape
    strip = np.load(strip_path, allow_pickle=False)
    require(strip.shape == (rows, cols - 2032), f"Lake strip shape {strip.shape} does not fit {shape}")
    source = np.zeros(shape, dtype=bool)
    source[:, 2032:] = strip
    with np.load(layer_path, allow_pickle=False) as layer:
        x0 = int(layer["box"][0])
        for y, x in zip(*np.nonzero(layer["cls"] == 12)):
            r, c = rows - 1 - 2 * y, 2 * (x0 + x)
            source[max(0, r - 1):r + 1, c:c + 2] = True
    labels, _ = ndimage.label(source)
    selected = {}
    for number, region in enumerate(ndimage.find_objects(labels), 1):
        mask = labels[region] == number
        area = int(mask.sum())
        if area < 6:
            continue
        elevation = int(np.median(heights[2::4, 2::4][region][mask]))
        if elevation <= 6900:
            continue
        row, col = (interval.start for interval in region)
        if only and (row, col) != QINGHAI:
            continue
        selected[number] = Lake(number, row, col, area, elevation, mask)
    require(selected and (not only or any((q.row, q.col) == QINGHAI for q in selected.values())),
            "No matching highland lakes in the supplied geometry")
    return labels, selected


def smooth_lake(lake, shape):
    # Align the local work area to the 8x8 tiling and give the filter one extra cell.
    row0 = (lake.row - 1) // SIDE * SIDE
    col0 = (lake.col - 1) // SIDE * SIDE
    end_row = ((lake.row + lake.source.shape[0] + SIDE) // SIDE) * SIDE
    end_col = ((lake.col + lake.source.shape[1] + SIDE) // SIDE) * SIDE
    local = np.zeros((end_row - row0, end_col - col0), dtype=np.float32)
    y, x = lake.row - row0, lake.col - col0
    local[y:y + lake.source.shape[0], x:x + lake.source.shape[1]] = lake.source

    # Area-preserving isocontour of a Gaussian-filtered indicator function, then antialias.
    work_scale = 8
    sampled = local.repeat(work_scale, axis=0).repeat(work_scale, axis=1)
    field = ndimage.gaussian_filter(sampled, 0.55 * work_scale, mode="constant")
    target = lake.cells * work_scale ** 2
    level = np.partition(field.ravel(), field.size - target)[field.size - target]
    finer = ndimage.zoom(field, TEXELS // work_scale, order=1, grid_mode=True, mode="grid-constant")
    np.subtract(finer, level, out=finer)
    finer *= 64.0
    finer += 0.5
    np.clip(finer, 0, 1, out=finer)
    alpha = np.rint(255 * finer).astype(np.uint8)
    for r in range(row0, end_row, SIDE):
        for c in range(col0, end_col, SIDE):
            sy, sx = (r - row0) * TEXELS, (c - col0) * TEXELS
            tile = alpha[sy:sy + CORE, sx:sx + CORE]
            if tile.any():
                require(0 <= r <= shape[0] - SIDE and 0 <= c <= shape[1] - SIDE,
                        f"Lake {lake.label} crosses the supported 8x8 grid edge")
                lake.blocks[r, c] = tile.copy()


def pack_bc1(mask):
    # Four opaque levels using fixed RGB565 endpoints: white, black, 170, 85.
    selectors = np.array([1, 3, 2, 0], dtype=np.uint32)[
        (mask.astype(np.uint16) + 42) // 85
    ]
    h, w = mask.shape
    selectors = np.pad(selectors, ((0, -h % 4), (0, -w % 4)), mode="edge")
    groups = selectors.reshape((h + 3) // 4, 4, (w + 3) // 4, 4)
    shift = 2 * np.arange(16, dtype=np.uint32).reshape(1, 4, 1, 4)
    words = np.bitwise_or.reduce(np.bitwise_or.reduce(groups << shift, axis=3), axis=1)
    blocks = np.empty((*words.shape, 2), dtype="<u4")
    blocks[..., 0] = 0x0000FFFF
    blocks[..., 1] = words
    return blocks.tobytes()


def encode_mask(world, header):
    # The lake DDS is south-first; its enclosing tile occupancy and map are north-first.
    levels = [world[::-1]]
    for _ in range(1, u32(header, 28)):
        prev = levels[-1]
        h, w = prev.shape
        dims = (max(1, w // 2), max(1, h // 2))
        levels.append(np.asarray(Image.fromarray(prev).resize(dims, Image.Resampling.BOX)))
    return header + b"".join(map(pack_bc1, levels))


def decode_mask(data):
    require(data[:4] == b"DDS " and data[84:88] == b"DXT1", "Expected a lake BC1 DDS")
    h, w = struct.unpack_from("<II", data, 12)
    expected = 128
    for _ in range(u32(data, 28)):
        expected += ((w + 3) // 4) * ((h + 3) // 4) * 8
        h, w = max(1, h // 2), max(1, w // 2)
    require(len(data) == expected, "DDS mip chain has incorrect length")
    with Image.open(io.BytesIO(data)) as image:
        rgba = np.asarray(image.convert("RGBA"))
        require(np.all(rgba[..., 3] == 255), "Unexpected transparency in the DDS A channel")
    return rgba[::-1, :, 0]


def with_gutter(blocks, row, col):
    padded = np.zeros((PADDED, PADDED), dtype=np.uint8)
    for dy in (-SIDE, 0, SIDE):
        for dx in (-SIDE, 0, SIDE):
            neighbor = blocks.get((row + dy, col + dx))
            if neighbor is None:
                continue
            y, x = (dy + 1) * TEXELS, (dx + 1) * TEXELS
            y0, y1 = max(y, 0), min(y + CORE, PADDED)
            x0, x1 = max(x, 0), min(x + CORE, PADDED)
            padded[y0:y1, x0:x1] = neighbor[y0 - y:y1 - y, x0 - x:x1 - x]
    return padded


def cell_summary(values, reducer):
    return reducer(values.reshape(SIDE, TEXELS, SIDE, TEXELS), axis=(1, 3))


def compose_lakes(lakes):
    blocks, owners = {}, {}
    for lake in lakes.values():
        for position, tile in lake.blocks.items():
            if position not in blocks:
                blocks[position] = np.zeros_like(tile)
                owners[position] = np.zeros_like(tile, dtype=np.uint16)
            prior = blocks[position]
            require(not np.any((prior >= 128) & (tile >= 128)),
                    f"Smoothed lake interiors overlap at tile {position}")
            advance = tile > prior
            owners[position][advance] = lake.label
            np.maximum(prior, tile, out=prior)
    return blocks, owners


def unpack_paths(names, definitions):
    paths = [name.rsplit("\\", 1)[0] for name in names]
    entries = [definitions.get(path) for path in paths]
    require(all(entries), f"Tile list references missing definitions: {[p for p in paths if p not in definitions]}")
    return np.array([e.family for e in entries]), np.array([max(e.width, e.height) for e in entries])


def assign_old_records(labels, lakes, rows, cols, records, families, sizes):
    changed = {}
    for i in np.flatnonzero(np.isin(families, OLD)):
        r, c, k = int(rows[i]), int(cols[i]), int(sizes[i])
        if families[i] == "lake09":
            require(records["a"][i] in (1, 6), "Unexpected lake09 layer")
            label = labels[min(r + k // 2, labels.shape[0] - 1),
                           min(c + k // 2, labels.shape[1] - 1)]
        else:
            require(records["a"][i] == 7 and k == 2, "Unexpected lakecst09 record")
            immediate = labels[r:r + k, c:c + k]
            candidates = immediate[immediate > 0]
            if not len(candidates):
                rim = labels[max(r - 1, 0):r + k + 1, max(c - 1, 0):c + k + 1]
                candidates = rim[rim > 0]
            label = Counter(candidates.tolist()).most_common(1)[0][0] if len(candidates) else 0
        if label in lakes:
            lake = lakes[label]
            changed[i] = lake
            lake.old_indices.append(i)
    return changed


def choose_dry_ground(families, sizes, records, rows, cols, affected):
    # Nearest existing dry tile of the same layer, size and climate before relaxing climate.
    land = np.char.startswith(families, "grass_") | np.char.startswith(families, "mud_")
    land |= np.char.startswith(families, "sand_") | np.char.startswith(families, "farmland_")
    trees = {}
    restore = {}
    for i in affected:
        layer, climate, size = int(records["a"][i]), int(records["b"][i]), int(sizes[i])
        if layer == 7:
            continue
        key = layer, climate, size
        if key not in trees:
            candidates = land & (sizes == size) & (records["a"] == layer) & (cols >= 2032)
            match = candidates & (records["b"] == climate)
            donor_ids = np.flatnonzero(match if match.any() else candidates)
            require(len(donor_ids), f"No dry tile donor for layer {layer} size {size}")
            points = np.column_stack((rows[donor_ids], cols[donor_ids]))
            trees[key] = cKDTree(points), donor_ids
        tree, donor_ids = trees[key]
        _, j = tree.query((rows[i], cols[i]))
        donor = int(donor_ids[j])
        restore[i] = (int(records["s"][donor]), int(records["f"][donor]))
    return restore


def update_ground(records, families, sizes, rows, cols, affected, restore, solid, shape):
    # Remove an old ground record only if its entire footprint is opaque. Restore dry underlay
    # at the same location otherwise. Every other original record stays in its original order.
    keep = np.ones(len(records), dtype=bool)
    changed = records.copy()
    restored = removed = shore = 0
    for i in affected:
        r, c, k = int(rows[i]), int(cols[i]), int(sizes[i])
        if families[i] == "lakecst09":
            keep[i] = False
            shore += 1
        elif solid[r:r + k, c:c + k].all():
            keep[i] = False
            removed += 1
        else:
            changed["s"][i], changed["f"][i] = restore[i]
            restored += 1

    base = np.zeros(shape, dtype=bool)
    detail = np.zeros(shape, dtype=bool)
    climate = np.zeros(shape, dtype=np.uint8)
    # Only rasterize ground near the east-side prototype.
    ground = keep & np.isin(records["a"], (1, 6)) & (cols >= 2032 - 16)
    for i in np.flatnonzero(ground):
        r, c, k = int(rows[i]), int(cols[i]), int(sizes[i])
        if records["a"][i] == 6:
            detail[r:r + k, c:c + k] = True
            climate[r:r + k, c:c + k] = records["b"][i]
        else:
            base[r:r + k, c:c + k] = True
    return changed, keep, ~(base | detail), climate, (restored, removed, shore)


def old_mask(lake, records, names, rows, cols, sizes, families, old_assets, pos, shape):
    r0, c0 = pos
    tile_rows, tile_cols = (d // TEXELS for d in shape)
    # Detail is the visible surface where it exists. Use base only through its gaps.
    halo = int(sizes[np.isin(records["a"], (1, 6))].max())
    nearby = np.flatnonzero(np.isin(records["a"], (1, 6))
                            & (r0 - halo <= rows) & (rows < r0 + tile_rows)
                            & (c0 - halo <= cols) & (cols < c0 + tile_cols))
    ground = {layer: np.zeros((tile_rows, tile_cols), dtype=np.uint8) for layer in (1, 6)}
    old_indices = set(lake.old_indices)
    for i in nearby:
        y, x, k = int(rows[i]) - r0, int(cols[i]) - c0, int(sizes[i])
        layer = ground[records["a"][i]]
        rect = np.s_[max(0, y):max(0, y + k), max(0, x):max(0, x + k)]
        layer[rect] = 2 if i in old_indices else 1
    visible = (ground[6] == 2) | ((ground[6] == 0) & (ground[1] == 2))
    old = visible.astype(np.uint8).repeat(TEXELS, axis=0).repeat(TEXELS, axis=1) * 255
    for i in lake.old_indices:
        if families[i] != "lakecst09":
            continue
        name = names[records["s"][i]] + "\\blend.dds"
        y, x, k = int(rows[i]) - r0, int(cols[i]) - c0, int(sizes[i])
        with Image.open(io.BytesIO(old_assets.read(old_assets.get(name)))) as im:
            blue = im.convert("RGBA").getchannel("B")
            gutter = blue.width // (k + 2)
            blue = blue.crop((gutter, gutter, blue.width - gutter, blue.height - gutter))
            block = np.asarray(blue.resize((k * TEXELS, k * TEXELS), Image.Resampling.BILINEAR))
        rotation = FLAGS[int(records["f"][i])]
        old[y * TEXELS:(y + k) * TEXELS, x * TEXELS:(x + k) * TEXELS] = np.rot90(block[::-1], -rotation)
    return old


def render_previews(lakes, decoded, owners, records, names, rows, cols, sizes, families, old_assets, directory):
    directory.mkdir(exist_ok=True)
    for lake in lakes.values():
        key = (lake.row, lake.col)
        if key not in PREVIEWS:
            continue
        slug, title = PREVIEWS[key]
        r0 = min([p[0] for p in lake.blocks] + [rows[i] for i in lake.old_indices]) - 1
        c0 = min([p[1] for p in lake.blocks] + [cols[i] for i in lake.old_indices]) - 1
        r1 = max([p[0] + SIDE for p in lake.blocks] + [rows[i] + sizes[i] for i in lake.old_indices]) + 1
        c1 = max([p[1] + SIDE for p in lake.blocks] + [cols[i] + sizes[i] for i in lake.old_indices]) + 1
        shape = ((r1 - r0) * TEXELS, (c1 - c0) * TEXELS)
        before = old_mask(lake, records, names, rows, cols, sizes, families, old_assets, (r0, c0), shape)
        after = np.zeros(shape, dtype=np.uint8)
        for r, c in lake.blocks:
            y, x = (r - r0) * TEXELS, (c - c0) * TEXELS
            after[y:y + CORE, x:x + CORE] = np.where(owners[r, c] == lake.label, decoded[r, c], 0)
        scale = min(18.0, 570 / (c1 - c0), 550 / (r1 - r0))
        width, height = round((c1 - c0) * scale), round((r1 - r0) * scale)
        land, water = (227, 222, 205), (43, 103, 120)
        page = Image.new("RGB", (2 * width + 52, height + 122), (249, 248, 243))
        draw = ImageDraw.Draw(page)
        draw.text((16, 13), title, font=ImageFont.load_default(size=23), fill=(25, 41, 46))
        for x, data, caption in ((16, before, "Existing painted tiles"), (36 + width, after, "Decoded lake mask")):
            mask = Image.fromarray(data).resize((width, height), Image.Resampling.LANCZOS)
            panel = Image.composite(Image.new("RGB", mask.size, water), Image.new("RGB", mask.size, land), mask)
            page.paste(panel, (x, 70))
            draw.text((x, 48), caption, font=ImageFont.load_default(size=14), fill=(25, 41, 46))
        draw.text((16, height + 84), "N up   |   5 tile cells", font=ImageFont.load_default(size=12),
                  fill=(25, 41, 46))
        draw.line((16, height + 104, 16 + 5 * scale, height + 104), fill=(25, 41, 46), width=2)
        draw.text((36 + width, height + 87), f"{lake.cells} source cells   |   {lake.ratio:.1%} retained",
                  font=ImageFont.load_default(size=12), fill=(25, 41, 46))
        page.save(directory / (slug + ".png"))


def stage_x_without_tile_list(source, tile_name, target):
    """Stream unchanged members to a companion X pack so each stage has one tile-list provider."""
    entries = [entry for entry in source.entries if entry["name"] != tile_name]
    index = bytearray()
    for entry in entries:
        index += struct.pack("<I", entry["size"])
        if source.have_ts:
            index += struct.pack("<I", entry["ts"])
        index += entry["name"].encode("latin1") + b"\0"
    source.fh.seek(0)
    header = bytearray(source.fh.read(28))
    struct.pack_into("<II", header, 16, len(entries), len(index))
    with TemporaryDirectory(dir=OUT) as work:
        staged = Path(work) / target.name
        with staged.open("wb") as tmp:
            tmp.write(header)
            tmp.write(index)
            for entry in entries:
                source.fh.seek(entry["offset"])
                remaining = entry["size"]
                while remaining:
                    chunk = source.fh.read(min(remaining, 8 << 20))
                    require(chunk, f"Truncated input member {entry['name']}")
                    tmp.write(chunk)
                    remaining -= len(chunk)
        result = Pack(staged)
        require(result.coherent and len(result.entries) == len(entries), "Invalid companion X pack")
        for old, new in zip(entries, result.entries):
            require((old["name"], old["size"], old["ts"]) == (new["name"], new["size"], new["ts"]),
                    f"Changed X index entry {old['name']}")
            source.fh.seek(old["offset"])
            result.fh.seek(new["offset"])
            remaining = old["size"]
            while remaining:
                length = min(remaining, 8 << 20)
                require(source.fh.read(length) == result.fh.read(length),
                        f"Changed X payload {old['name']}")
                remaining -= length
        result.fh.close()
        staged.replace(target)
    return len(entries)


def validate_output(path, original_db, old_defs, new_defs, original_list, strings_end,
                    names, changed, keep, affected, textures, tiles, old_pack):
    pack = Pack(path)
    require(pack.coherent, "Pack index/body length mismatch")
    db = pack.read(pack.get(DB_NAME))
    count_offset, _, definitions = parse_database(db)
    require(len(definitions) == len(old_defs) + len(new_defs), "Written database count mismatch")
    require(db[:count_offset] == original_db[:count_offset]
            and db[count_offset + 4:len(original_db)] == original_db[count_offset + 4:],
            "Original FASTBIN0 data changed")
    original_entries = [e for e in old_pack.entries if e["name"].lower() != DB_NAME]
    for entry in original_entries:
        new_entry = pack.get(entry["name"])
        require(new_entry and pack.read(new_entry) == old_pack.read(entry),
                f"Changed original lake-pack payload {entry['name']}")
    data = pack.read(pack.get(tiles))
    got_names, new_strings_end, records = parse_tile_list(data)
    require(data[:4] == original_list[:4] and data[8:77] == original_list[8:77]
            and data[81:strings_end] == original_list[81:strings_end], "Original tile list metadata changed")
    require(got_names[:len(names)] == names and new_strings_end >= strings_end, "Original path IDs changed")
    preserved = keep.copy()
    preserved[list(affected)] = False
    surviving = preserved[keep]
    old_records = np.frombuffer(original_list, REC_DT, offset=strings_end)
    require(records[:int(keep.sum())][surviving].tobytes() == old_records[preserved].tobytes(),
            "An unrelated tile-list record changed")
    require(records[:int(keep.sum())].tobytes() == changed[keep].tobytes(), "Written ground differs")
    paths = got_names[len(names):]
    additions = records[int(keep.sum()):]
    require(len(additions) == len(paths) == len(new_defs) and
            np.array_equal(additions["s"], np.arange(len(names), len(got_names))),
            "Unexpected new string/placement correspondence")
    require(np.all((additions["f"] == 16) & (additions["a"] == 7)
                   & (additions["hmin"] <= additions["hmax"])), "Invalid added placement")
    positions = additions["pos"]
    require(len(np.unique(positions)) == len(positions), "Duplicate new tile position")
    validate_assets = {e["name"].lower(): e for e in pack.entries}
    decoded, padded = {}, {}
    linked = 0
    for path_, record in zip(paths, additions):
        definition = definitions[path_.rsplit("\\", 1)[0]]
        require(definition.alpha.lower() in validate_assets and len(definition.mask) == SIDE ** 2
                and (definition.width, definition.height) == (SIDE, SIDE), f"Invalid definition {path_}")
        for suffix in ("hf_height_map.data", "mesh.rigid_model_v2"):
            require((path_ + "\\" + suffix).lower() in validate_assets, f"Missing {suffix} for {path_}")
            linked += 1
        tex = pack.read(validate_assets[definition.alpha.lower()])
        require(tex == textures[definition.alpha], "Written DDS differs")
        mask = decode_mask(tex)
        row, col = int(record["pos"]) >> 16, int(record["pos"]) & 0xffff
        padded[row, col] = mask
        decoded[row, col] = mask[TEXELS:-TEXELS, TEXELS:-TEXELS].copy()
        linked += 1
        opaque = cell_summary(decoded[row, col], np.min) == 255
        coarse = np.fromiter((bit == "1" for bit in definition.mask), bool).reshape(SIDE, SIDE)
        require(np.all(~coarse | opaque), f"Coarse mask leaves uncovered underlay at {path_}")
    seams = 0
    for (r, c), mask in padded.items():
        right = padded.get((r, c + SIDE))
        below = padded.get((r + SIDE, c))
        if right is not None:
            require(np.array_equal(mask[:, -2 * TEXELS:], right[:, :2 * TEXELS]),
                    f"Mismatched DDS gutter east of {r},{c}")
            seams += 1
        if below is not None:
            require(np.array_equal(mask[-2 * TEXELS:], below[:2 * TEXELS]),
                    f"Mismatched DDS gutter south of {r},{c}")
            seams += 1
    pack.fh.close()
    return pack.file_count, int(preserved.sum()), len(original_entries), linked, seams, decoded


def get_required(pack, name):
    entry = pack.get(name)
    require(entry is not None, f"{name} missing from {pack.path}")
    return pack.read(entry)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("lakes_pack", type=Path)
    cli.add_argument("x_pack", type=Path)
    cli.add_argument("--only", choices=("qinghai",))
    cli.add_argument("--stage-x", action="store_true", help="Also write the companion X with its tile list removed")
    cli.add_argument("--lake-strip", type=Path, default=STRIP)
    cli.add_argument("--lake-layer", type=Path, default=N9 / "layer_n9.npz")
    cli.add_argument("--game-data", type=Path, default=GAME)
    args = cli.parse_args()
    tag = "_qinghai" if args.only else ""
    target = OUT / f"zz_xiyu_y_lakalp09{tag}.pack"
    companion = OUT / "zz_xiyu_x_east_v8_alpha_base.pack"
    inputs = (args.lakes_pack.resolve(), args.x_pack.resolve())
    require(not any(path in (target, companion) for path in inputs), "Input pack is also an output path")
    lakes_pack, x_pack = map(Pack, inputs)
    require(lakes_pack.coherent and x_pack.coherent, "Incoherent input PFH4 pack")
    vanilla_tiles = Pack(args.game_data / "tiles.pack")
    vanilla_textures = Pack(args.game_data / "terrain2.pack")
    db = get_required(lakes_pack, DB_NAME)
    offset, materials, definitions = parse_database(db)
    donor = definitions[TILE + "lake09\\8x8"]
    require("lakwt" in materials and donor.raw[donor.alpha_end:].count(pstr("lakwt")) == 4
            and donor.raw[donor.mask_end + 21] == 1 and not donor.mask and not donor.alpha
            and (donor.width, donor.height) == (SIDE, SIDE), "Unexpected lake09 donor")
    require(not any(entry.family == FAMILY for entry in definitions.values()), "Alpha family already present")
    template_dds = get_required(vanilla_textures, ALPHA + "8x8_lake.dds")
    decode_mask(template_dds)
    header = template_dds[:128]
    require(struct.unpack_from("<II", header, 12) == (PADDED, PADDED) and u32(header, 28) == 9,
            "Unexpected vanilla lake DDS layout")
    geometry = {suffix: get_required(vanilla_tiles, DONOR + "\\aa\\" + suffix)
                for suffix in ("hf_height_map.data", "mesh.rigid_model_v2")}
    inherited_dds = re.findall(rb"terrain/textures/common/[a-z0-9_\-]+\.dds", donor.raw)
    require(len(inherited_dds) == 3 and all(vanilla_textures.get(path.decode()) for path in inherited_dds),
            "Missing vanilla shared blend/index/normal texture")
    pick_list = [e["name"] for e in x_pack.entries if e["name"].lower().endswith("\\terrain.tile_list")
                 and e["name"].lower().startswith("terrain\\campaigns\\")]
    require(len(pick_list) == 1, "Expected one campaign terrain.tile_list in X pack")
    tile_name = pick_list[0]
    original = get_required(x_pack, tile_name)
    names, strings_end, records = parse_tile_list(original)
    cols_count, rows_count = struct.unpack_from("<II", original, 36)
    shape = (rows_count, cols_count)
    hq = height_map(get_required(x_pack, tile_name.rsplit("\\", 1)[0] + "\\lf_height_map.dds"), shape)
    labels, lakes = find_lakes(args.lake_strip, args.lake_layer, shape, hq, args.only)
    for lake in lakes.values():
        smooth_lake(lake, shape)
    blocks, owners = compose_lakes(lakes)

    solid = np.zeros(shape, dtype=bool)
    dds = {}
    for (r, c), alpha in sorted(blocks.items()):
        name = ALPHA + f"{FAMILY}_{r:04d}_{c:04d}.dds"
        tex = encode_mask(with_gutter(blocks, r, c), header)
        dds[name] = tex
        solid[r:r + SIDE, c:c + SIDE] = cell_summary(alpha, np.min) >= 254

    rows, cols = rc(records)
    families_by_name, sizes_by_name = unpack_paths(names, definitions)
    families, sizes = families_by_name[records["s"]], sizes_by_name[records["s"]]
    affected = assign_old_records(labels, lakes, rows, cols, records, families, sizes)
    restore = choose_dry_ground(families, sizes, records, rows, cols, affected)
    changed, keep, holes, climates, stats = update_ground(records, families, sizes, rows, cols, affected, restore, solid, shape)

    new_defs, extra_names, assets, placements = [], [], [], []
    for (r, c), alpha in sorted(blocks.items()):
        path = TILE + f"{FAMILY}\\8x8_{r:04d}_{c:04d}"
        tex_path = ALPHA + f"{FAMILY}_{r:04d}_{c:04d}.dds"
        variant = path + "\\aa"
        footprint = np.s_[r:r + SIDE, c:c + SIDE]
        actual = solid[footprint] & holes[footprint]
        occupancy = "".join("1" if bit else "0" for bit in actual.flat)
        new_defs.append(create_definition(donor, path, tex_path, occupancy))
        for suffix, data in geometry.items():
            assets.append((variant + "\\" + suffix, data))
        # Climate follows the nearest remaining detail record in this footprint, with 3 as fallback.
        zones = climates[footprint][cell_summary(alpha, np.max) > 0]
        zone = np.bincount(zones[zones > 0]).argmax() if np.any(zones) else 3
        lo, hi = bounds_height(hq, r, c, SIDE)
        placements.append((len(names) + len(extra_names), r << 16 | c, 16, 7, zone, lo, hi))
        extra_names.append(variant)

    new_db = bytearray(db + b"".join(new_defs))
    struct.pack_into("<I", new_db, offset, len(definitions) + len(new_defs))
    new_records = np.concatenate((changed[keep], np.array(placements, dtype=REC_DT)))
    new_list = make_tile_list(original, strings_end, len(names), extra_names, new_records)
    assets += list(dds.items())
    entries = [(e["name"], bytes(new_db) if e["name"].lower() == DB_NAME else lakes_pack.read(e), e["ts"])
               for e in lakes_pack.entries]
    entries += [(tile_name, new_list)] + assets

    with TemporaryDirectory(dir=OUT) as work:
        staged = Path(work) / target.name
        build_pack(staged, entries, bitmask=lakes_pack.bitmask, timestamp=lakes_pack.ts)
        files, preserved, untouched, linked, seams, decoded = validate_output(
            staged, db, definitions, new_defs, original, strings_end, names,
            changed, keep, affected, dds, tile_name, lakes_pack,
        )
        for pos, tile in decoded.items():
            for label, count in zip(*np.unique(owners[pos][tile >= 128], return_counts=True)):
                require(label in lakes, f"Decoded water without an owner at {pos}")
                lakes[label].water_pixels += int(count)
        for lake in lakes.values():
            require(0.9 <= lake.ratio <= 1.1, f"Lake {lake.label} area {lake.ratio:.2%} is outside tolerance")
        staged.replace(target)

    render_previews(lakes, decoded, owners, records, names, rows, cols, sizes, families, lakes_pack,
                    OUT / "preview")
    print(f"PACK {target.name}  {target.stat().st_size:,} bytes  {files} files  coherent=True")
    print(f"DATABASE {len(definitions)} + {len(new_defs)} = {len(definitions) + len(new_defs)} definitions")
    print(f"TILE_LIST {len(records)} -> {len(new_records)} records, {len(names)} -> {len(names)+len(extra_names)} strings")
    print(f"IDENTICAL {preserved:,} unaffected records and {untouched} original lake-pack payloads")
    print(f"LINKS {len(extra_names)} new tile paths, {linked} DDS/geometry members; 3 shared vanilla DDS resolved")
    print(f"GUTTERS {seams} neighboring DDS pairs have identical base-level overlap")
    print(f"REPLACED {stats[0]} ground with dry underlay, {stats[1]} fully covered ground removed, {stats[2]} shore removed")
    print(f"LAKES {len(lakes)} source components, {sum(q.water_pixels > 0 and not q.old_indices for q in lakes.values())} without prior paint")
    print("| Source ID | Lake | NW row,col | Median height | Source cells | Old records | Area ratio |")
    print("|---:|---|---|---:|---:|---:|---:|")
    for lake in lakes.values():
        print(f"| {lake.label} | {lake.name} | {lake.row},{lake.col} | {lake.elevation} | {lake.cells} | "
              f"{len(lake.old_indices)} | {lake.ratio:.2%} |")
    if args.stage_x:
        count = stage_x_without_tile_list(x_pack, tile_name, companion)
        print(f"COMPANION {companion.name}  {companion.stat().st_size:,} bytes  {count} payloads byte-identical")
    with target.open("rb") as handle:
        digest = hashlib.sha256()
        for chunk in iter(lambda: handle.read(8 << 20), b""):
            digest.update(chunk)
    print(f"SHA256 {digest.hexdigest()}")


if __name__ == "__main__":
    main()

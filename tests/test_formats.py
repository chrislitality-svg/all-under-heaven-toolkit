"""Small, self-contained checks of the binary-format helpers (synthetic inputs only)."""

import struct

import pytest


def test_ca_leb128_most_significant_group_first():
    from esf_v2 import Reader

    # 0x81 0x00 -> (1 << 7) | 0 = 128 ; single byte 0x05 -> 5 ; 0x82 0x81 0x01 -> ((2<<7)|1)<<7|1
    assert Reader(bytes([0x81, 0x00])).cauleb() == 128
    assert Reader(bytes([0x05])).cauleb() == 5
    assert Reader(bytes([0x82, 0x81, 0x01])).cauleb() == ((2 << 7 | 1) << 7) | 1


def test_esf_reader_primitives():
    from esf_v2 import Reader

    data = struct.pack("<HIih", 0xBEEF, 0xDEADBEEF, -5, -2) + bytes([1, 2, 3])
    r = Reader(data)
    assert (r.u16(), r.u32(), r.i32(), r.i16()) == (0xBEEF, 0xDEADBEEF, -5, -2)
    assert r.u24() == 0x030201


def test_lookup_tga_round_trip(tmp_path):
    t4 = pytest.importorskip("t4_lookup")
    w, h = 5, 3
    pixels = bytes(range(w * h))
    pal = t4.build_palette_bytes([(f"r{i}", (i, 2 * i, 3 * i)) for i in range(w * h)])
    out = tmp_path / "x_lookup.tga"
    t4.write_tga(str(out), w, h, pal, pixels)
    d = out.read_bytes()
    id_len, cmap_type, img_type = d[0], d[1], d[2]
    assert (id_len, cmap_type, img_type) == (0, 1, 1)
    assert struct.unpack_from("<HH", d, 12) == (w, h)
    # palette entry 3 is stored BGR
    assert d[18 + 3 * 3 : 18 + 3 * 3 + 3] == bytes([9, 6, 3])


def test_nearest_neighbour_downscale_keeps_region_ids():
    t4 = pytest.importorskip("t4_lookup")
    # 4x2 map of region ids, -1 (no region) must become 255 like the C# (byte) cast
    src = [0, 0, 1, 1, 2, 2, -1, -1]
    out = t4.nearest_neighbour_bytes(src, 4, 2, 2, 1)
    assert list(out) == [0, 1]
    out = t4.nearest_neighbour_bytes(src, 4, 2, 4, 2)
    assert list(out)[-1] == 255


def test_flip_rows():
    t4 = pytest.importorskip("t4_lookup")
    assert t4.flip_raw_data_vert([1, 2, 3, 4, 5, 6], 2) == [5, 6, 3, 4, 1, 2]

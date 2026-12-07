"""Tests for twkit.pack (PFH4 + PFH5 reader, writer, and diff helper)."""

from __future__ import annotations

import struct

import pytest

from twkit.pack import ENCRYPTED_INDEX_FLAG, Pack, build_pack, diff_packs

ENTRIES = [
    ("db/regions_tables/zz_test", b"\x01\x02\x03"),
    ("text/db/zz_test.loc", "天下大同".encode("utf-16-le")),
    ("empty/file.bin", b""),
]


@pytest.mark.parametrize("version", ["PFH4", "PFH5"])
@pytest.mark.parametrize("bitmask", [0x4, 0x44])
def test_round_trip_pfh4_and_pfh5(tmp_path, version, bitmask):
    out = tmp_path / f"test_{version.lower()}.pack"
    build_pack(
        out,
        [(p, d, 9) for p, d in ENTRIES],
        bitmask=bitmask,
        timestamp=42,
        version=version,
        dependencies=("base_a.pack", "base_b.pack"),
    )
    with Pack(out) as pk:
        assert pk.version == version
        assert pk.coherent
        assert pk.pack_type == 4
        assert pk.pack_type_name == "movie"
        assert pk.file_count == len(ENTRIES)
        assert pk.dependencies == ["base_a.pack", "base_b.pack"]
        assert pk.have_ts == bool(bitmask & 0x40)
        assert pk.ts == 42
        for (path, data), entry in zip(ENTRIES, pk.entries, strict=True):
            assert entry.name == path.replace("/", "\\")
            assert pk.read(entry) == data
            assert pk.read(path.upper()) == data
            assert entry.ts == (9 if pk.have_ts else 0)
            assert entry.compressed is False
    assert pk.fh.closed


def test_pfh5_compressed_entry_refuses_read(tmp_path):
    out = tmp_path / "comp.pack"
    build_pack(
        out,
        [("db/test", b"\xaa\xbb\xcc", 0, True)],
        version="PFH5",
        bitmask=0x4,
    )
    with Pack(out) as pk:
        entry = pk.get("db/test")
        assert entry is not None and entry.compressed is True
        with pytest.raises(NotImplementedError, match="compressed PFH5"):
            pk.read(entry)


def test_rejects_encrypted_pack(tmp_path):
    bad = tmp_path / "enc.pack"
    bad.write_bytes(b"PFH5" + struct.pack("<6I", ENCRYPTED_INDEX_FLAG, 0, 0, 0, 0, 0))
    with pytest.raises(ValueError, match="encrypted"):
        Pack(bad)


def test_rejects_duplicate_paths_case_and_slash(tmp_path):
    out = tmp_path / "dup.pack"
    with pytest.raises(ValueError, match="duplicate"):
        build_pack(out, [("db/a", b"1"), ("DB\\A", b"2")])


def test_sort_entries_and_atomic_write(tmp_path):
    out = tmp_path / "sorted.pack"
    build_pack(out, [("z/file", b"z"), ("a/file", b"a")], sort_entries=True, atomic=True)
    with Pack(out) as pk:
        assert [e.name for e in pk.entries] == ["a\\file", "z\\file"]
    assert [p.name for p in tmp_path.iterdir()] == ["sorted.pack"]


def test_diff_packs(tmp_path):
    a = build_pack(tmp_path / "a.pack", [("db/same", b"1"), ("db/edit", b"old"), ("db/gone", b"x")])
    b = build_pack(tmp_path / "b.pack", [("DB\\SAME", b"1"), ("db/edit", b"new"), ("db/added", b"y")])
    diff = diff_packs(a, b)
    assert diff.added == ["db\\added"]
    assert diff.removed == ["db\\gone"]
    assert diff.changed == ["db\\edit"]
    assert diff.unchanged == ["DB\\SAME"]

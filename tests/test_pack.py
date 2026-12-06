"""PFH4 pack writer/reader round trips on synthetic packs (no game data needed)."""

import struct

import pytest
from pack import Pack, build_pack

ENTRIES = [
    ("db/regions_tables/zz_test", b"\x01\x02\x03"),
    ("text/db/zz_test.loc", "天下大同".encode("utf-16-le")),
    ("empty/file.bin", b""),
]


@pytest.mark.parametrize("bitmask", [0x4, 0x44])
def test_round_trip(tmp_path, bitmask):
    out = tmp_path / "test.pack"
    build_pack(out, [(p, d, 7) for p, d in ENTRIES], bitmask=bitmask)
    pk = Pack(str(out))
    assert pk.coherent
    assert pk.file_count == len(ENTRIES)
    assert pk.have_ts == bool(bitmask & 0x40)
    for (path, data), e in zip(ENTRIES, pk.entries, strict=True):
        assert e["name"] == path.replace("/", "\\")
        assert pk.read(e) == data
        assert e["ts"] == (7 if pk.have_ts else 0)


def test_rewrite_is_byte_identical(tmp_path):
    a, b = tmp_path / "a.pack", tmp_path / "b.pack"
    build_pack(a, ENTRIES, bitmask=0x44, timestamp=123)
    pk = Pack(str(a))
    build_pack(b, [(e["name"], pk.read(e), e["ts"]) for e in pk.entries], bitmask=pk.bitmask, timestamp=pk.ts)
    assert a.read_bytes() == b.read_bytes()


def test_lookup_is_case_and_slash_insensitive(tmp_path):
    out = tmp_path / "x.pack"
    build_pack(out, ENTRIES)
    pk = Pack(str(out))
    assert pk.get("DB/Regions_Tables/ZZ_TEST") is not None
    assert pk.get("missing/file") is None
    assert [e["name"] for e in pk.search(".loc")] == ["text\\db\\zz_test.loc"]


def test_mod_packs_are_forced_to_movie_type(tmp_path, capsys):
    # Pack type 4 (movie) is the only type the game's mod channel loads for our packs.
    out = tmp_path / "zz_xiyu_test.pack"
    build_pack(out, ENTRIES, bitmask=0x43)
    assert Pack(str(out)).bitmask == 0x44
    assert "written as type 4" in capsys.readouterr().err


def test_rejects_non_pfh4(tmp_path):
    bad = tmp_path / "bad.pack"
    bad.write_bytes(b"PFH5" + struct.pack("<6I", 0, 0, 0, 0, 0, 0))
    with pytest.raises(ValueError):
        Pack(str(bad))


def test_rejects_duplicate_paths(tmp_path):
    out = tmp_path / "dup.pack"
    build_pack(out, [("a/b", b"1"), ("A/B", b"2"), ("a/b", b"3")])
    with pytest.raises(ValueError, match="duplicate"):
        Pack(str(out))

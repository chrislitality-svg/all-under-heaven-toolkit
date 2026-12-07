"""Tests for twkit.release.pack_check (coherence, pack type, cross-pack collisions)."""

from __future__ import annotations

import json

from twkit.pack import build_pack
from twkit.release import pack_check
from twkit.release.pack_check import PackCheckOptions, check_pack_set


def test_clean_shipset_passes(tmp_path):
    build_pack(tmp_path / "a.pack", [("db/a/t1", b"1")], bitmask=0x44, version="PFH4")
    build_pack(tmp_path / "b.pack", [("db/b/t2", b"2")], bitmask=0x44, version="PFH5")
    res = check_pack_set([tmp_path], PackCheckOptions(require_type="movie"))
    assert res.passed
    assert len(res.packs) == 2


def test_truncated_and_wrong_type_fail(tmp_path):
    p1 = build_pack(tmp_path / "bad_type.pack", [("db/a/t1", b"1")], bitmask=0x43)
    p2 = build_pack(tmp_path / "trunc.pack", [("db/b/t2", b"12345")], bitmask=0x44)
    p2.write_bytes(p2.read_bytes()[:-2])
    res = check_pack_set([p1, p2], PackCheckOptions(require_type="movie"))
    assert not res.passed
    assert res.wrong_type == [(str(p1), "mod")]
    assert res.incoherent == [str(p2)]


def test_cross_pack_duplicates_allow_identical_and_glob(tmp_path):
    p1 = build_pack(tmp_path / "p1.pack", [("db/shared", b"same"), ("ui/icon.png", b"a")])
    p2 = build_pack(tmp_path / "p2.pack", [("DB\\SHARED", b"same"), ("ui/icon.png", b"b")])

    strict = check_pack_set([p1, p2], PackCheckOptions())
    assert not strict.passed
    assert {c.norm_path for c in strict.conflicts} == {"db/shared", "ui/icon.png"}

    allow_same = check_pack_set([p1, p2], PackCheckOptions(allow_identical=True))
    assert not allow_same.passed
    assert [c.norm_path for c in allow_same.conflicts] == ["ui/icon.png"]
    assert allow_same.identical_duplicates == ["db/shared"]

    allow_glob = check_pack_set(
        [p1, p2],
        PackCheckOptions(allow_identical=True, allow_dup_globs=("ui/*.png",)),
    )
    assert allow_glob.passed


def test_empty_dir_fails_and_json_output(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert pack_check.main([str(empty)]) == 1
    assert "PACK_CHECK FAIL" in capsys.readouterr().out

    build_pack(tmp_path / "ok.pack", [("a/b", b"x")], bitmask=0x4)
    assert pack_check.main([str(tmp_path), "--require-type", "movie", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] is True
    assert data["packs"][0]["pack_type"] == "movie"

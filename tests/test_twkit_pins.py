"""Tests for twkit.release.pins (SHA256SUMS creation, verification, and strict-extra)."""

from __future__ import annotations

import json

from twkit.release import pins
from twkit.release.pins import create_manifest, verify_manifest, write_manifest


def test_create_and_verify_round_trip(tmp_path):
    dist = tmp_path / "dist"
    (dist / "sub").mkdir(parents=True)
    (dist / "mod.pack").write_bytes(b"packbytes")
    (dist / "sub" / "notes.txt").write_text("hello", encoding="utf-8")

    manifest = dist / "SHA256SUMS"
    entries = create_manifest([dist], base_dir=dist)
    write_manifest(manifest, entries)

    res = verify_manifest(manifest, root_dir=dist, strict_extra_dir=dist)
    assert res.passed
    assert res.expected == 2 and res.verified == 2


def test_tamper_missing_and_strict_extra(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    f1 = dist / "a.txt"
    f2 = dist / "b.txt"
    f1.write_text("one", encoding="utf-8")
    f2.write_text("two", encoding="utf-8")

    manifest = tmp_path / "SHA256SUMS"
    write_manifest(manifest, create_manifest([dist], base_dir=dist))

    f1.write_text("tampered", encoding="utf-8")
    f2.unlink()
    (dist / "stray.log").write_text("debug", encoding="utf-8")
    (dist / "ignored.tmp").write_text("ok", encoding="utf-8")

    res = verify_manifest(manifest, root_dir=dist, strict_extra_dir=dist, ignore_globs=("*.tmp",))
    assert not res.passed
    assert res.mismatched == ["a.txt"]
    assert res.missing == ["b.txt"]
    assert res.extra == ["stray.log"]


def test_empty_manifest_fails_and_cli(tmp_path, capsys):
    manifest = tmp_path / "EMPTY.sha256"
    manifest.write_text("# comment only\n\n", encoding="utf-8")
    assert pins.main(["verify", str(manifest)]) == 1
    assert "PINS FAIL" in capsys.readouterr().out

    f = tmp_path / "item.bin"
    f.write_bytes(b"123")
    out_m = tmp_path / "SUMS.txt"
    assert pins.main(["create", str(f), "-o", str(out_m), "--base-dir", str(tmp_path)]) == 0
    assert "PINS_CREATED 1" in capsys.readouterr().out
    assert pins.main(["verify", str(out_m), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True

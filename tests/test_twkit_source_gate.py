"""Tests for twkit.design.source_gate (citations, IDs, pending status, and ban-lists)."""

from __future__ import annotations

import json
import struct

from twkit.design import source_gate
from twkit.design.source_gate import SourceGateOptions, audit_sources


def _loc(*rows: tuple[str, str]) -> bytes:
    body = b""
    for key, text in rows:
        for part in (key, text):
            body += struct.pack("<H", len(part)) + part.encode("utf-16-le")
        body += b"\x00"
    return b"\xff\xfeLOC\x00" + struct.pack("<II", 1, len(rows)) + body


def test_valid_table_passes_and_skips_source_col_for_bans(tmp_path):
    ban = tmp_path / "ban.txt"
    ban.write_text("# posthumous or late terms\nEmperor Wu\tposthumous title\n", encoding="utf-8")
    csv_file = tmp_path / "rulers.csv"
    csv_file.write_text(
        "id,name,status,source\n"
        'r1,Sima Yan,verified,"Jin Shu, ch. 3 (biography of Emperor Wu)"\n'
        "r2,Tuoba Gui,to_verify,\n",
        encoding="utf-8",
    )

    res = audit_sources(
        [csv_file],
        SourceGateOptions(
            required_cols=("id", "name", "source"),
            id_col="id",
            status_col="status",
            ban_lists=(ban,),
        ),
    )
    assert res.passed, res.findings
    assert res.rows_checked == 2
    assert res.pending_rows == 1


def test_missing_source_duplicate_id_and_banned_term_fail(tmp_path):
    ban = tmp_path / "ban.txt"
    ban.write_text("Emperor Wu\tposthumous title\n", encoding="utf-8")
    csv_file = tmp_path / "events.csv"
    csv_file.write_text(
        "id,name,status,source\n"
        "e1,Emperor Wu decrees,verified,Primary Chronicle\n"
        "e1,Missing source,verified,\n"
        "e2,Pending item,to_verify,\n",
        encoding="utf-8",
    )

    res = audit_sources(
        [csv_file],
        SourceGateOptions(
            id_col="id",
            status_col="status",
            fail_on_pending=True,
            ban_lists=(ban,),
        ),
    )
    assert not res.passed
    rules = {f.rule for f in res.findings}
    assert {"banned_term", "duplicate_id", "missing_source", "pending_row"} <= rules


def test_scan_source_col_flag_catches_ban_in_source(tmp_path):
    ban = tmp_path / "ban.txt"
    ban.write_text("Emperor Wu\n", encoding="utf-8")
    csv_file = tmp_path / "rulers.csv"
    csv_file.write_text(
        "id,name,source\nr1,Sima Yan,Jin Shu Emperor Wu\n",
        encoding="utf-8",
    )
    res = audit_sources([csv_file], SourceGateOptions(ban_lists=(ban,), scan_source_col=True))
    assert not res.passed
    assert [f.rule for f in res.findings] == ["banned_term"]


def test_loc_and_text_ban_scan(tmp_path):
    ban = tmp_path / "ban.txt"
    ban.write_text("Ming Dynasty\n太祖\tposthumous\n", encoding="utf-8")
    loc_file = tmp_path / "events.loc"
    loc_file.write_bytes(_loc(("k_good", "Year 395"), ("k_bad", "Built in Ming Dynasty")))
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("第一行正常\n称太祖庙号\n", encoding="utf-8")

    res = audit_sources([loc_file, txt_file], SourceGateOptions(source_col=None, ban_lists=(ban,)))
    assert not res.passed
    assert len(res.findings) == 2


def test_empty_directory_fails_and_cli_json(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert source_gate.main([str(empty)]) == 1
    assert "SOURCE_GATE FAIL" in capsys.readouterr().out

    good = tmp_path / "ok.csv"
    good.write_text("id,source\na1,Book 1\n", encoding="utf-8")
    assert source_gate.main([str(good), "--id-col", "id", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["rows_checked"] == 1

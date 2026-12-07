"""Tests for twkit.release.ps51_gate (PowerShell 5.1 & Batch installer gate)."""

from __future__ import annotations

import json

from twkit.release import ps51_gate
from twkit.release.ps51_gate import check_scripts


def test_clean_ps51_and_where_shorthand_pass(tmp_path):
    ps = tmp_path / "install.ps1"
    ps.write_bytes(
        b"\xef\xbb\xbf"
        + (
            "# 天下大同安装脚本\n"
            '$items = @("a", "b") | ? { $_ -eq "a" }\n'
            "$props = $rows | ? Name -eq $env:USERNAME\n"
            '$msg = "keep && ?? ? : inside quotes"\n'
            "<# block comment with && || ?? #>\n"
            "$here = @'\n"
            "a && b ?? c\n"
            "'@\n"
            "$sum = [math]::Max(1, 2)\n"
        ).encode()
    )
    bat = tmp_path / "run.bat"
    bat.write_bytes(b"@echo off\r\npowershell -File install.ps1\r\n")

    res = check_scripts([ps, bat])
    assert res.passed, res.findings


def test_ps7_constructs_and_missing_bom_fail(tmp_path):
    ps = tmp_path / "bad.ps1"
    ps.write_text(
        "# 中文注释 without BOM\n"
        "cmd1 && cmd2\n"
        "$a = $b ?? 'fallback'\n"
        "$c ??= 1\n"
        "$d = $ok ? 'yes' : 'no'\n"
        "1..3 | ForEach-Object -Parallel { $_ }\n"
        "$json | ConvertFrom-Json -AsHashtable\n",
        encoding="utf-8",
    )
    res = check_scripts([ps])
    assert not res.passed
    rules = {f.rule for f in res.findings}
    assert {
        "missing_utf8_bom",
        "ps7_pipeline_chain",
        "ps7_null_coalesce",
        "ps7_ternary",
        "ps7_cmdlet_flag",
    } <= rules


def test_tee_object_warns_only_unless_fail_on_warning(tmp_path):
    ps = tmp_path / "log.ps1"
    ps.write_text("Write-Output 'hi' | Tee-Object -FilePath out.log\n", encoding="utf-8")

    warn_only = check_scripts([ps], fail_on="error")
    assert warn_only.passed
    assert [f.rule for f in warn_only.findings] == ["tee_object_utf16"]

    strict = check_scripts([ps], fail_on="warning")
    assert not strict.passed


def test_bat_non_ascii_and_lf_fail(tmp_path):
    bat = tmp_path / "bad.bat"
    bat.write_bytes("@echo 中文\necho next\n".encode())
    res = check_scripts([bat])
    assert not res.passed
    assert {f.rule for f in res.findings} == {"bat_non_ascii", "bat_lf_line_ending"}


def test_empty_dir_fails_and_cli_json(tmp_path, capsys):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert ps51_gate.main([str(empty)]) == 1
    assert "PS51_GATE FAIL" in capsys.readouterr().out

    ok = tmp_path / "ok.ps1"
    ok.write_text("Write-Output 'ok'\n", encoding="utf-8")
    assert ps51_gate.main([str(ok), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True

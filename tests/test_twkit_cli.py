"""Tests for the unified twkit CLI and ``python -m twkit`` entry point."""

from __future__ import annotations

import subprocess
import sys

from twkit import __version__, cli
from twkit.pack import build_pack


def test_version_and_help(capsys):
    assert cli.main(["--version"]) == 0
    assert __version__ in capsys.readouterr().out
    assert cli.main(["--help"]) == 0
    help_out = capsys.readouterr().out
    for cmd in cli.COMMANDS:
        assert cmd in help_out


def test_subcommand_dispatch_and_module_exec(tmp_path, capsys):
    pack_path = build_pack(tmp_path / "sample.pack", [("db/test/r1", b"abc")], version="PFH5", bitmask=0x44)
    assert cli.main(["pack", "info", str(pack_path)]) == 0
    assert "PFH5" in capsys.readouterr().out

    assert cli.main(["pack-check", str(pack_path), "--require-type", "movie"]) == 0
    assert "PACK_CHECK PASS" in capsys.readouterr().out

    proc = subprocess.run(
        [sys.executable, "-m", "twkit", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert __version__ in proc.stdout

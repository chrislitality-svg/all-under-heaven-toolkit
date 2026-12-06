"""twkit.lua.bundle: comment stripping, wrapping, switches, and (with LuaJIT) real isolation of broken modules."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from twkit.lua import bundle  # noqa: E402

LUA = shutil.which("luajit") or shutil.which("lua5.1")


def test_strip_comments_keeps_strings():
    src = 'local a = "-- not a comment" -- trailing remark\nlocal b = [[ --[[ still string ]] --[==[ gone ]==] x = 1'
    out = bundle.strip_comments(src)
    assert '"-- not a comment"' in out
    assert "[[ --[[ still string ]]" in out
    assert "trailing remark" not in out and "gone" not in out
    assert "x = 1" in out


def test_bracket_level_avoids_collisions():
    assert bundle.bracket_level("x") == 1
    assert bundle.bracket_level("s = ']=]'") == 2
    assert bundle.bracket_level("']=]' ']==]'") == 3


def _manifest(tmp_path, modules):
    for name, src in modules.items():
        (tmp_path / f"{name}.lua").write_text(src, encoding="utf-8")
    man = {
        "name": "t",
        "log_call": "print",
        "modules": [{"path": f"{n}.lua", **({"switch": "T_OPT"} if n == "optional" else {})} for n in modules],
    }
    return man


def test_switch_off_is_byte_identical(tmp_path):
    man = _manifest(tmp_path, {"base": "A = 1", "optional": "B = 2"})
    without = {"name": "t", "log_call": "print", "modules": [man["modules"][0]]}
    assert bundle.build(man, tmp_path, env={}) == bundle.build(without, tmp_path, env={})
    assert "B = 2" in bundle.build(man, tmp_path, env={"T_OPT": "1"})


def test_non_ascii_refused_unless_allowed(tmp_path):
    man = _manifest(tmp_path, {"m": 'x = "天下"  -- 注释 is fine'})
    with pytest.raises(ValueError, match="non-ASCII"):
        bundle.build(man, tmp_path, env={})
    assert "天下" in bundle.build(man, tmp_path, env={}, allow_utf8=True)
    man2 = _manifest(tmp_path, {"m2": "x = 1  -- 注释 only in a comment"})
    bundle.build(man2, tmp_path, env={})


def test_cli_prints_sha(tmp_path, capsys):
    man = _manifest(tmp_path, {"a": "A = 1"})
    mp = tmp_path / "m.json"
    mp.write_text(json.dumps(man), encoding="utf-8")
    assert bundle.main([str(mp), "-o", str(tmp_path / "out.lua")]) == 0
    assert capsys.readouterr().out.startswith("BUNDLE_DONE ")


@pytest.mark.skipif(LUA is None, reason="needs luajit or lua5.1")
def test_broken_modules_do_not_stop_the_others(tmp_path):
    man = _manifest(
        tmp_path,
        {
            "first": "FIRST = true",
            "syntax": "this is not lua (",
            "runtime": "error('boom')",
            "tricky": "S = ']=]'",
            "last": "LAST = true",
        },
    )
    block = bundle.build(man, tmp_path, env={})
    script = tmp_path / "run.lua"
    script.write_text(block + "\nprint(FIRST, S, LAST)\n", encoding="utf-8")
    res = subprocess.run([LUA, str(script)], capture_output=True, text=True, check=True)
    assert "load error in syntax" in res.stdout
    assert "run error in runtime" in res.stdout
    assert res.stdout.strip().splitlines()[-1] == "true\t]=]\ttrue"


@pytest.mark.skipif(LUA is None, reason="needs luajit or lua5.1")
def test_lua_unit_suite():
    res = subprocess.run([LUA, "tests/lua/test_savestate.lua"], cwd=ROOT, capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr

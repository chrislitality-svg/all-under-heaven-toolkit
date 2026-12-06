"""twkit.lua.lint: every rule positive and negative on synthetic Lua, plus config, file walking and the CLI."""

import json
import sys

import pytest

from twkit.lua import lint
from twkit.lua.lint import LintConfig, lint_files, lint_source


def rules_of(src, config=None):
    return {f.rule for f in lint_source(src, "t.lua", config)}


CASES = [
    # (label, source, rule, expected)
    ("local assign", "local a = 1\n", "global_assign", False),
    ("global assign", "b = 1\n", "global_assign", True),
    ("global function", "function f()\nend\n", "global_assign", True),
    ("local function", "local function f()\nend\n", "global_assign", False),
    ("method definition", "local M = {}\nfunction M.f()\nend\nfunction M:g()\nend\n", "global_assign", False),
    ("param reassigned", "local function f(a)\na = 2\nend\n", "global_assign", False),
    ("loop var", "for i = 1, 3 do\nlocal x = i\nend\n", "global_assign", False),
    ("globals in function", "local function s(str)\nline, pos = str:match('x')\nend\n", "global_assign", True),
    ("checked get_faction", "local f = cm:get_faction(x)\nif f then f:name() end\n", "nil_call", False),
    ("chained get_faction", "cm:get_faction(x):name()\n", "nil_call", True),
    ("null interface test", "region_by_key(r):is_null_interface()\n", "nil_call", False),
    ("character chain", "if context:character():has_military_force() then end\n", "nil_call", True),
    ("get_region unchecked", "local r = get_region(rk)\nlocal s = r:settlement()\n", "nil_call", True),
    ("get_region checked", "local r = get_region(rk)\nif r then r:settlement() end\n", "nil_call", False),
    ("get_region null test", "local r = get_region(rk)\nlocal n = r:is_null_interface()\n", "nil_call", False),
    ("other getter", "cm:model():world()\n", "nil_call", False),
    (
        "listener without pcall",
        'cm:add_listener("a", "E", true, function(c) Foo(c) end, true)\n',
        "listener_no_pcall",
        True,
    ),
    (
        "listener with pcall",
        'cm:add_listener("a", "E", true, function(c) pcall(Foo, c) end, true)\n',
        "listener_no_pcall",
        False,
    ),
    (
        "listener with xpcall",
        'cm:add_listener("a", "E", true, function(c) xpcall(Foo, print) end, true)\n',
        "listener_no_pcall",
        False,
    ),
    (
        "unguarded condition",
        'cm:add_listener("a", "E", function(c) return c:faction():is_human() end, function() pcall(g) end, true)\n',
        "listener_no_pcall",
        True,
    ),
    (
        "wrapper counts as pcall",
        "local function safe(f, context)\nlocal ok, err = pcall(f, context)\nend\n"
        'cm:add_listener("g", "E", true, function(context) safe(on_turn, context) end, true)\n',
        "listener_no_pcall",
        False,
    ),
    ("listener missing callback", 'cm:add_listener("a", "E", true)\n', "listener_no_pcall", True),
    (
        "duplicate name",
        'cm:add_listener("a", "E", true, function() end, true)\n'
        'cm:add_listener("a", "E", true, function() end, true)\n',
        "duplicate_listener",
        True,
    ),
    (
        "distinct names",
        'cm:add_listener("a", "E", true, function() end, true)\n'
        'cm:add_listener("b", "E", true, function() end, true)\n',
        "duplicate_listener",
        False,
    ),
    ("cqi key", 'cm:set_saved_value("mymod_bat_" .. tostring(c:cqi()), 1)\n', "unbounded_saved_key", True),
    (
        "tainted id key",
        'local function scan()\nlocal id = tostring(c:cqi())\ncm:set_saved_value("mymod_m_" .. id, 1)\nend\n',
        "unbounded_saved_key",
        True,
    ),
    (
        "force cqi variable key",
        'local cqi = force:command_queue_index()\nlocal key = "mymod_sup_" .. cqi\ncm:set_saved_value(key, 1)\n',
        "unbounded_saved_key",
        True,
    ),
    ("turn key", 'cm:set_saved_value("mymod_t_" .. cm:turn_number(), 1)\n', "unbounded_saved_key", True),
    ("named value key", 'cm:save_named_value("mymod_" .. c:cqi(), 1, ctx)\n', "unbounded_saved_key", True),
    ("region key bounded", 'cm:set_saved_value("mymod_pop_" .. k, n)\n', "unbounded_saved_key", False),
    (
        "append saved string",
        'cm:set_saved_value("mymod_list", ((cm:get_saved_value("mymod_list") or "") .. " " .. k))\n',
        "saved_concat_growth",
        True,
    ),
    (
        "numeric saved increment",
        'cm:set_saved_value("mymod_n_" .. v.id, (cm:get_saved_value("mymod_n_" .. v.id) or 0) + 1)\n',
        "saved_concat_growth",
        False,
    ),
    (
        "save_value growth",
        'cm:save_value("mymod_log", cm:load_value("mymod_log", "", ctx) .. x, ctx)\n',
        "saved_concat_growth",
        True,
    ),
    ("missing remove unit", "cm:remove_unit_from_character(a, b)\n", "missing_api", True),
    ("missing remove trait", "cm:force_remove_trait(a, b)\n", "missing_api", True),
    ("existing api", "cm:force_add_trait(a, b)\n", "missing_api", False),
    ("long string", 'local s = "%s"\n' % ("x" * 60001), "long_string", True),
    ("long string at limit", 'local s = "%s"\n' % ("x" * 60000), "long_string", False),
    ("long bracket string", "local s = [==[%s]==]\n" % ("y" * 60001), "long_string", True),
    ("find plain 4 args", 'local a = string.find(s, ":", pos, true)\n', "find_plain", True),
    ("find plain method", 'local a = s:find(":", pos, true)\n', "find_plain", True),
    ("find 3 args", 'local a = string.find(s, ":", pos)\n', "find_plain", False),
    ("find method 2 args", 'local a = s:find(":", pos)\n', "find_plain", False),
    ("other table find", "local a = t.find(a, b, c, d)\n", "find_plain", False),
    ("loadstring body", "local f = loadstring([==[\ncm:get_faction(x):name()\n]==])\n", "nil_call", True),
    ("plain long string not lexed", "local s = [==[\ncm:get_faction(x):name()\n]==]\n", "nil_call", False),
]


@pytest.mark.parametrize(("label", "src", "rule", "expected"), CASES, ids=[c[0] for c in CASES])
def test_rule(label, src, rule, expected):
    assert (rule in rules_of(src)) is expected, label


def test_every_rule_has_a_positive_and_negative_case():
    for rule in lint.RULES:
        seen = {exp for _, _, r, exp in CASES if r == rule}
        assert seen == {True, False}, rule


def test_loadstring_lines_are_file_lines():
    src = "local a = 1\nlocal f = loadstring([==[\nlocal b = 2\ncm:get_faction(x):name()\n]==])\n"
    hits = [f for f in lint_source(src) if f.rule == "nil_call"]
    assert [f.line for f in hits] == [4]
    assert "get_faction" in hits[0].message


def test_comments_and_strings_are_ignored():
    src = '-- cm:remove_unit_from_character()\n--[[ x = 1 ]]\nlocal s = "y = 2"\n'
    assert rules_of(src) == set()


def test_bom_and_shebang():
    src = "﻿#!/usr/bin/env lua\nlocal a = 1\nb = 2\n"
    found = lint_source(src)
    assert [(f.rule, f.line) for f in found] == [("global_assign", 3)]


def test_crlf_line_numbers():
    found = lint_source("local a = 1\r\nb = 2\r\n")
    assert [(f.rule, f.line) for f in found] == [("global_assign", 2)]


def test_findings_are_sorted_and_unique():
    found = lint_source("b = 1\nb = 1\na = 1\n")
    assert [f.line for f in found] == [1, 2, 3]
    assert len(set(found)) == len(found)


def test_default_severities():
    found = {f.rule: f.severity for f in lint_source("b = 1\ncm:force_remove_trait(a)\n")}
    assert found == {"global_assign": "warning", "missing_api": "error"}


# --------------------------------------------------------------------------- config


def test_config_replaces_lists():
    cfg = LintConfig.from_mapping(
        {
            "nil_funcs": ["get_army"],
            "missing_api": ["old_call"],
            "long_string_limit": 10,
            "guard_funcs": ["pcall", "my_guard"],
        }
    )
    assert "nil_call" in rules_of("get_army(x):size()\n", cfg)
    assert "nil_call" not in rules_of("cm:get_faction(x):name()\n", cfg)
    assert "missing_api" in rules_of("cm:old_call()\n", cfg)
    assert "missing_api" not in rules_of("cm:force_remove_trait()\n", cfg)
    assert "long_string" in rules_of('local s = "%s"\n' % ("x" * 11), cfg)
    assert "listener_no_pcall" not in rules_of(
        'cm:add_listener("a", "E", true, function(c) my_guard(f, c) end, true)\n', cfg
    )


def test_config_rules_and_severity():
    cfg = LintConfig.from_mapping({"rules": ["global_assign"], "severity": {"global_assign": "info"}})
    found = lint_source("b = 1\ncm:force_remove_trait(a)\n", config=cfg)
    assert [(f.rule, f.severity) for f in found] == [("global_assign", "info")]
    assert rules_of("b = 1\n", LintConfig().with_rules(["missing_api"])) == set()


@pytest.mark.parametrize(
    "bad",
    [
        {"no_such_key": 1},
        {"rules": ["no_such_rule"]},
        {"severity": {"global_assign": "fatal"}},
        {"long_string_limit": 0},
        {"nil_funcs": "get_faction"},
    ],
)
def test_config_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        LintConfig.from_mapping(bad)


def test_load_config_json(tmp_path):
    p = tmp_path / "lint.json"
    p.write_text(json.dumps({"missing_api": ["old_call"]}))
    assert lint.load_config(p).missing_api == frozenset({"old_call"})


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib needs Python 3.11")
def test_load_config_toml(tmp_path):
    p = tmp_path / "lint.toml"
    p.write_text('long_string_limit = 5\n[severity]\nglobal_assign = "error"\n')
    cfg = lint.load_config(p)
    assert cfg.long_string_limit == 5
    assert cfg.severity["global_assign"] == "error"


# --------------------------------------------------------------------------- files and CLI


def write_tree(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "one.lua").write_text('cm:add_listener("dup", "E", true, function() pcall(f) end, true)\n')
    (tmp_path / "two.lua").write_text('local x = 1\ncm:add_listener("dup", "E", true, function() pcall(f) end, true)\n')
    (tmp_path / "notes.txt").write_text("b = 1\n")


def test_duplicate_listener_across_files(tmp_path):
    write_tree(tmp_path)
    report = lint_files([tmp_path])
    assert report.files == 2
    dups = [f for f in report.findings if f.rule == "duplicate_listener"]
    assert len(dups) == 2
    assert all("dup x2" in f.message for f in dups)


def test_missing_path_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        list(lint.iter_lua_files([tmp_path / "nope"]))


def test_cli_exit_codes_and_csv(tmp_path, capsys):
    good = tmp_path / "good.lua"
    good.write_text("local a = 1\n")
    warn = tmp_path / "warn.lua"
    warn.write_text("b = 1\n")
    bad = tmp_path / "bad.lua"
    bad.write_text("cm:force_remove_trait(a)\n")
    assert lint.main([str(good)]) == 0
    assert lint.main([str(warn)]) == 0
    assert lint.main([str(warn), "--fail-on", "warning"]) == 1
    out_csv = tmp_path / "r.csv"
    assert lint.main([str(bad), "--csv", str(out_csv)]) == 1
    assert lint.main([str(bad), "--rules", "global_assign"]) == 0
    assert lint.main([str(bad), "--fail-on", "never"]) == 0
    rows = out_csv.read_text().splitlines()
    assert rows[0] == "file,line,rule,severity,snippet"
    assert rows[1].endswith("missing_api,error,cm:force_remove_trait(a)")
    assert "missing_api" in capsys.readouterr().out


def test_cli_bad_config_is_usage_error(tmp_path, capsys):
    cfg = tmp_path / "c.json"
    cfg.write_text('{"rules": ["nope"]}')
    f = tmp_path / "x.lua"
    f.write_text("local a = 1\n")
    assert lint.main([str(f), "--config", str(cfg)]) == 2
    assert "unknown rule" in capsys.readouterr().err

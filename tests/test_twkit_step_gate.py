"""twkit.db.step_gate on synthetic packs: entry rules, key scan, glyph check and the CLI."""

import struct

import pytest
from pack import build_pack

from twkit.db import step_gate
from twkit.db.step_gate import GateOptions, check_step, key_pattern, parse_loc, scan_keys

TAG = "zz_mymod_int_area"
PREFIX = "att_fact_"


def s(text):
    """A DB string field: u16 length + ASCII bytes."""
    raw = text.encode("ascii")
    return struct.pack("<H", len(raw)) + raw


def db_fragment(*fields):
    """A fake DB table: some header bytes, then the fields back to back (a row may hold several)."""
    return b"\xfd\xfe\xfc\xff" + struct.pack("<I", len(fields)) + b"".join(fields)


def loc(*rows):
    body = b""
    for key, text in rows:
        for part in (key, text):
            body += struct.pack("<H", len(part)) + part.encode("utf-16-le")
        body += b"\x00"
    return b"\xff\xfeLOC\x00" + struct.pack("<II", 1, len(rows)) + body


def cuf(present):
    """A fake .cuf font: 32 header bytes, then a u16 glyph index per code point (0xFFFF = absent)."""
    top = max(ord(c) for c in present) + 1
    table = [0xFFFF] * top
    for i, ch in enumerate(present):
        table[ord(ch)] = i
    return b"\0" * 32 + struct.pack(f"<{top}H", *table)


FACTIONS = ("db/factions_tables/data__", db_fragment(s("att_fact_rome"), s("att_fact_group_west")))
BASE = [
    FACTIONS,
    ("db/units_tables/data__", db_fragment(s("unit_a"), s("att_fact_rome"))),
    ("text/db/base.loc", loc(("k1", "Rome"))),
]


def make(tmp_path, name, entries):
    p = tmp_path / name
    build_pack(p, entries)
    return str(p)


def gate(tmp_path, out_entries, base_entries=BASE, **kw):
    base = make(tmp_path, "base.pack", base_entries)
    out = make(tmp_path, "out.pack", out_entries)
    return check_step(base, out, GateOptions(tag=TAG, **kw))


def added(name, data):
    return (f"db/units_tables/{name}", data)


# --------------------------------------------------------------------------- entry rules


def test_additive_tagged_step_passes(tmp_path):
    res = gate(
        tmp_path, [*BASE, added(TAG + "_units", db_fragment(s("unit_b"), s("att_fact_rome")))], key_prefix=PREFIX
    )
    assert res.passed, res.failures
    assert [n for n, _ in res.new] == ["db\\units_tables\\" + TAG + "_units"]
    assert res.keys_checked and res.known_keys == 2


def test_removed_entry_fails(tmp_path):
    res = gate(tmp_path, BASE[:2])
    assert not res.passed
    assert res.removed == ["text\\db\\base.loc"]


def test_changed_entry_fails(tmp_path):
    res = gate(tmp_path, [BASE[0], (BASE[1][0], BASE[1][1] + b"\x00"), BASE[2]])
    assert res.changed == ["db\\units_tables\\data__"]
    assert any("changed existing" in f for f in res.failures)


def test_same_size_change_is_caught(tmp_path):
    flipped = BASE[1][1][:-1] + b"X"
    res = gate(tmp_path, [BASE[0], (BASE[1][0], flipped), BASE[2]])
    assert res.changed == ["db\\units_tables\\data__"]


def test_untagged_new_entry_fails(tmp_path):
    res = gate(tmp_path, [*BASE, added("other_units", db_fragment(s("unit_b")))])
    assert res.untagged == ["db\\units_tables\\other_units"]
    assert not res.passed


def test_tag_in_folder_name_only_is_not_enough(tmp_path):
    res = gate(tmp_path, [*BASE, (f"db/{TAG}/data__", b"x")])
    assert res.untagged == [f"db\\{TAG}\\data__"]


# --------------------------------------------------------------------------- key scan


def test_scan_cuts_regex_overrun_to_length_prefix():
    # The next field's length byte 0x73 reads as "s": a bare regex would see att_fact_romes.
    raw = s("att_fact_rome") + b"\x73\x00" + b"x" * 0x73
    pat = key_pattern(PREFIX)
    assert [m.group() for m in pat.finditer(raw)] == [b"att_fact_romes"]
    assert scan_keys(raw, pat) == {"att_fact_rome"}


def test_scan_falls_back_to_regex_without_a_length_prefix():
    raw = b"xx att_fact_rome;att_fact_gaul"
    assert scan_keys(raw, key_pattern(PREFIX)) == {"att_fact_rome", "att_fact_gaul"}


def test_scan_key_at_start_of_buffer():
    assert scan_keys(b"att_fact_rome", key_pattern(PREFIX)) == {"att_fact_rome"}


def test_prefix_is_a_regex():
    raw = s("att_fact_rome") + s("att_reg_italia")
    assert scan_keys(raw, key_pattern("att_(?:fact|reg)_")) == {"att_fact_rome", "att_reg_italia"}


def test_unknown_key_fails(tmp_path):
    res = gate(tmp_path, [*BASE, added(TAG + "_u", db_fragment(s("att_fact_nowhere")))], key_prefix=PREFIX)
    assert res.unknown_keys == {"att_fact_nowhere": ["db\\units_tables\\" + TAG + "_u"]}
    assert not res.passed


def test_key_defined_by_the_step_itself_is_known(tmp_path):
    out = [
        *BASE,
        ("db/factions_tables/" + TAG, db_fragment(s("att_fact_newcomer"))),
        added(TAG + "_u", db_fragment(s("att_fact_newcomer"))),
    ]
    assert gate(tmp_path, out, key_prefix=PREFIX).passed


def test_key_known_from_reference_pack(tmp_path):
    ref = make(tmp_path, "game.pack", [("db/factions_tables/vanilla", db_fragment(s("att_fact_gaul")))])
    out = [*BASE, added(TAG + "_u", db_fragment(s("att_fact_gaul")))]
    assert not gate(tmp_path, out, key_prefix=PREFIX).passed
    assert gate(tmp_path, out, key_prefix=PREFIX, ref_packs=[ref]).passed


def test_key_exclude(tmp_path):
    out = [*BASE, added(TAG + "_u", db_fragment(s("att_fact_group_east")))]
    assert not gate(tmp_path, out, key_prefix=PREFIX).passed
    assert gate(tmp_path, out, key_prefix=PREFIX, key_exclude="att_fact_group_").passed


def test_key_check_is_off_without_prefix(tmp_path):
    res = gate(tmp_path, [*BASE, added(TAG + "_u", db_fragment(s("att_fact_nowhere")))])
    assert res.passed and not res.keys_checked
    assert "keys: skipped" in step_gate.format_report(res, GateOptions(tag=TAG))


def test_only_ref_glob_entries_are_scanned(tmp_path):
    out = [*BASE, (f"script/{TAG}.lua", b'local f = "att_fact_nowhere"')]
    assert gate(tmp_path, out, key_prefix=PREFIX).passed


# --------------------------------------------------------------------------- glyphs


def test_parse_loc_round_trip_and_errors():
    assert parse_loc(loc(("a", "Rome"), ("b", "天下"))) == [("a", "Rome"), ("b", "天下")]
    with pytest.raises(ValueError):
        parse_loc(b"not a loc")
    with pytest.raises(ValueError):
        parse_loc(loc(("a", "Rome"))[:-4])


def test_cuf_lookup():
    font = cuf("天A")
    assert step_gate.cuf_has_glyph(font, "天")
    assert not step_gate.cuf_has_glyph(font, "下")
    assert not step_gate.cuf_has_glyph(font, "\U0001f600")


def test_new_missing_glyph_fails(tmp_path):
    font = tmp_path / "f.cuf"
    font.write_bytes(cuf("RomeRm天"))
    base = [*BASE, ("text/db/old.loc", loc(("k0", "天大")))]
    ok = gate(tmp_path, [*base, (f"text/db/{TAG}.loc", loc(("k2", "天大")))], base_entries=base, font=font)
    assert ok.passed, ok.failures
    assert ok.glyphs_missing_base == 1
    bad = gate(tmp_path, [*base, (f"text/db/{TAG}.loc", loc(("k2", "天下")))], base_entries=base, font=font)
    assert bad.glyphs_new_missing == {"下": ["k2"]}
    assert not bad.passed


def test_glyph_check_is_off_without_font(tmp_path):
    res = gate(tmp_path, [*BASE, (f"text/db/{TAG}.loc", loc(("k2", "天下")))])
    assert res.passed and not res.font_checked
    assert "font: skipped" in step_gate.format_report(res, GateOptions(tag=TAG))


def test_unreadable_loc_fails_when_font_given(tmp_path):
    font = tmp_path / "f.cuf"
    font.write_bytes(cuf("R"))
    res = gate(tmp_path, [*BASE, (f"text/db/{TAG}.loc", b"\xff\xfeLOC\x00junk")], font=font)
    assert any("unreadable loc" in f for f in res.failures)


# --------------------------------------------------------------------------- CLI


def test_cli(tmp_path, capsys):
    base = make(tmp_path, "base.pack", BASE)
    good = make(tmp_path, "good.pack", [*BASE, added(TAG + "_u", db_fragment(s("att_fact_rome")))])
    bad = make(tmp_path, "bad.pack", [*BASE, added("stray", db_fragment(s("att_fact_nowhere")))])
    assert step_gate.main([base, good, "--tag", TAG, "--key-prefix", PREFIX]) == 0
    assert "CHECK PASS" in capsys.readouterr().out
    assert step_gate.main([base, bad, "--tag", TAG, "--key-prefix", PREFIX]) == 1
    out = capsys.readouterr().out
    assert "CHECK FAIL" in out and "att_fact_nowhere" in out and "stray" in out
    junk = tmp_path / "junk.pack"
    junk.write_bytes(b"nope")
    assert step_gate.main([base, str(junk), "--tag", TAG]) == 2


def test_pfh5_and_case_slash_normalized_change(tmp_path):
    from twkit.pack import build_pack as build_twkit_pack

    base = tmp_path / "base_pfh5.pack"
    out = tmp_path / "out_pfh5.pack"
    build_twkit_pack(base, [("db/units_tables/data__", b"v1")], version="PFH5")
    build_twkit_pack(
        out,
        [("DB\\units_tables\\data__", b"v2"), (f"db/units_tables/{TAG}_new", b"ok")],
        version="PFH5",
    )
    res = check_step(base, out, GateOptions(tag=TAG))
    assert not res.passed
    assert res.removed == []
    assert [n for n, _ in res.new] == [f"db\\units_tables\\{TAG}_new"]
    assert res.changed == ["DB\\units_tables\\data__"]

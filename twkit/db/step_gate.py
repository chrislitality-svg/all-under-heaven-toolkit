"""Gate for one integration step: what did the step change between the pack it started from and the pack it wrote?

Usage::

    python -m twkit.db.step_gate BASE.pack OUT.pack --tag zz_mymod_int_area \\
        [--key-prefix att_fact_ --key-exclude att_fact_group_ --key-table-glob 'db/factions_tables/*'] \\
        [--ref-pack path/to/game/data.pack] [--font FONT.cuf]

A step is meant to be additive: it brings its own files and leaves everyone else's alone. That keeps steps
independent, lets you switch one off to bisect a bug, and makes the load order irrelevant. The gate passes only if

1. **nothing was removed**: every entry of BASE is still in OUT;
2. **no existing entry changed**: entries present in both packs are byte-identical (add your own table fragment
   instead of editing someone else's);
3. **every new entry carries the step tag**: the tag appears in the file name (last path part) of every new entry,
   so a stray file can always be traced to the step that wrote it;
4. **every referenced key exists** (only with ``--key-prefix``): each key that starts with the prefix and appears in
   a new DB fragment (``--ref-glob``, default ``db/*``) must be defined in a key table (``--key-table-glob``) of
   BASE, OUT or a ``--ref-pack``. A row pointing at a faction (or region, unit, ...) that does not exist can crash
   the game while it builds the campaign, long after the step that added it. Pass the game's own data pack with
   ``--ref-pack`` so vanilla keys count as known;
5. **every added character has a glyph** (only with ``--font``): characters in OUT's ``.loc`` texts that the font
   cannot draw, and that were not already missing in BASE. Missing glyphs render as nothing on screen, with no
   error. Without ``--font`` the check is skipped and the report says so.

Key scan. DB tables store strings as a u16 length followed by the bytes. A bare regex over the table can run into
the next field when that field's first byte happens to be a letter or digit (``att_fact_rome`` followed by a length
byte 0x73 reads as ``att_fact_romes``). So each regex hit is cut to the u16 length found just before it when that
length fits the hit and the cut string is still a full key; otherwise the regex hit is used as is. No schema is
needed, which also means a key that only appears inside a longer string is counted as a reference.

Font. ``--font`` takes a ``.cuf`` file extracted from a font pack. Lookup: a u16 glyph index per code point starting
at byte 32, 0xFFFF meaning absent. This layout was verified on ATTILA fonts; other titles may differ.

Exit status: 0 PASS, 1 FAIL, 2 bad arguments or unreadable input.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import struct
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KEY_BODY = "[a-z0-9_]+"
CUF_TABLE_OFFSET = 32
CUF_ABSENT = 0xFFFF
LOC_MAGIC = b"\xff\xfeLOC\x00"
SHOW = 10


def _pack_module() -> Any:
    """The repository's PFH4 reader (tools/pack.py), importable whether or not tools/ is on sys.path."""
    try:
        import pack
    except ModuleNotFoundError:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
        import pack
    return pack


# --------------------------------------------------------------------------- pure helpers


def norm_path(name: str) -> str:
    """Pack entry name with forward slashes, lower case (packs store backslashes; the game ignores case)."""
    return name.replace("\\", "/").lower()


def base_name(name: str) -> str:
    return name.replace("\\", "/").rsplit("/", 1)[-1]


def key_pattern(prefix: str, body: str = KEY_BODY) -> re.Pattern[bytes]:
    """Byte regex for keys: ``prefix`` (a regex) followed by ``body``."""
    return re.compile(b"(?:" + prefix.encode("ascii") + b")" + body.encode("ascii"))


def scan_keys(raw: bytes, pattern: re.Pattern[bytes]) -> set[str]:
    """Keys in a DB fragment: regex hits, each cut to the u16 length prefix before it when that is consistent."""
    out: set[str] = set()
    for m in pattern.finditer(raw):
        i = m.start()
        length = struct.unpack_from("<H", raw, i - 2)[0] if i >= 2 else 0
        cut = raw[i : i + length] if 0 < length <= m.end() - i else None
        key = cut if cut is not None and pattern.fullmatch(cut) else m.group()
        out.add(key.decode("ascii"))
    return out


def parse_loc(raw: bytes) -> list[tuple[str, str]]:
    """(key, text) rows of a ``.loc`` file: magic, version u32, count u32, then u16-length UTF-16LE key and text
    plus a one-byte flag per row. Raises ValueError on a malformed file."""
    if not raw.startswith(LOC_MAGIC) or len(raw) < 14:
        raise ValueError("not a .loc file")
    (count,) = struct.unpack_from("<I", raw, 10)
    rows: list[tuple[str, str]] = []
    p = 14
    try:
        for _ in range(count):
            parts = []
            for _field in range(2):
                (n,) = struct.unpack_from("<H", raw, p)
                end = p + 2 + 2 * n
                if end > len(raw):
                    raise ValueError("truncated .loc row")
                parts.append(raw[p + 2 : end].decode("utf-16-le"))
                p = end
            p += 1
            rows.append((parts[0], parts[1]))
    except (struct.error, UnicodeDecodeError) as exc:
        raise ValueError(f"malformed .loc: {exc}") from exc
    return rows


def cuf_has_glyph(cuf: bytes, ch: str) -> bool:
    """True if the ``.cuf`` font maps this character to a glyph."""
    at = CUF_TABLE_OFFSET + 2 * ord(ch)
    if at + 2 > len(cuf):
        return False
    return struct.unpack_from("<H", cuf, at)[0] != CUF_ABSENT


def missing_glyphs(rows: Iterable[tuple[str, str]], cuf: bytes, min_codepoint: int = 0x80) -> dict[str, list[str]]:
    """Characters at or above ``min_codepoint`` that the font cannot draw -> loc keys that use them."""
    miss: dict[str, list[str]] = {}
    for key, text in rows:
        for ch in sorted(set(text)):
            if ord(ch) >= min_codepoint and not cuf_has_glyph(cuf, ch):
                miss.setdefault(ch, []).append(key)
    return miss


# --------------------------------------------------------------------------- gate


@dataclass
class GateOptions:
    tag: str
    key_prefix: str | None = None
    key_exclude: str | None = None
    key_table_glob: str = "db/factions_tables/*"
    ref_glob: str = "db/*"
    ref_packs: Sequence[str | Path] = ()
    font: str | Path | None = None
    glyph_min: int = 0x80


@dataclass
class GateResult:
    new: list[tuple[str, int]] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    untagged: list[str] = field(default_factory=list)
    keys_checked: bool = False
    known_keys: int = 0
    unknown_keys: dict[str, list[str]] = field(default_factory=dict)
    font_checked: bool = False
    glyphs_missing_base: int = 0
    glyphs_new_missing: dict[str, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def failures(self) -> list[str]:
        out: list[str] = []
        if self.removed:
            out.append(f"removed entries: {self.removed[:SHOW]}")
        if self.changed:
            out.append(f"changed existing entries (add your own tagged files instead): {self.changed[:SHOW]}")
        if self.untagged:
            out.append(f"new entries without the step tag: {self.untagged[:SHOW]}")
        if self.unknown_keys:
            out.append(f"keys that exist in no key table: {sorted(self.unknown_keys)[:SHOW]}")
        if self.glyphs_new_missing:
            out.append(f"new characters missing from the font: {''.join(sorted(self.glyphs_new_missing))[:80]}")
        out.extend(self.errors)
        return out

    @property
    def passed(self) -> bool:
        return not self.failures


def _entries(pk: Any) -> dict[str, dict[str, Any]]:
    return {e["name"]: e for e in pk.entries}


def _matching(pk: Any, glob: str) -> Iterable[dict[str, Any]]:
    pat = glob.lower()
    return (e for e in pk.entries if fnmatch.fnmatchcase(norm_path(e["name"]), pat))


def _loc_rows(pk: Any, result: GateResult, label: str) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for e in pk.entries:
        if norm_path(e["name"]).endswith(".loc"):
            try:
                rows.extend(parse_loc(pk.read(e)))
            except ValueError as exc:
                result.errors.append(f"unreadable loc in {label}: {e['name']} ({exc})")
    return rows


def check_step(base_path: str | Path, out_path: str | Path, opts: GateOptions) -> GateResult:
    """Compare OUT against BASE under the rules in the module docstring."""
    pack = _pack_module()
    base, out = pack.Pack(str(base_path)), pack.Pack(str(out_path))
    refs: list[Any] = []
    try:
        res = GateResult()
        a, b = _entries(base), _entries(out)
        res.removed = sorted(set(a) - set(b))
        new = sorted(set(b) - set(a))
        res.new = [(n, b[n]["size"]) for n in new]
        res.changed = [n for n in a if n in b and (a[n]["size"] != b[n]["size"] or base.read(a[n]) != out.read(b[n]))]
        res.untagged = [n for n in new if opts.tag not in base_name(n)]

        if opts.key_prefix:
            res.keys_checked = True
            pattern = key_pattern(opts.key_prefix)
            exclude = re.compile(opts.key_exclude) if opts.key_exclude else None
            refs = [pack.Pack(str(p)) for p in opts.ref_packs]
            known: set[str] = set()
            for pk in (base, out, *refs):
                for e in _matching(pk, opts.key_table_glob):
                    known |= scan_keys(pk.read(e), pattern)
            res.known_keys = len(known)
            ref_glob = opts.ref_glob.lower()
            for n in new:
                if not fnmatch.fnmatchcase(norm_path(n), ref_glob):
                    continue
                for k in sorted(scan_keys(out.read(b[n]), pattern) - known):
                    if exclude is None or not exclude.match(k):
                        res.unknown_keys.setdefault(k, []).append(n)

        if opts.font is not None:
            res.font_checked = True
            cuf = Path(opts.font).read_bytes()
            miss_base = missing_glyphs(_loc_rows(base, res, "base"), cuf, opts.glyph_min)
            miss_out = missing_glyphs(_loc_rows(out, res, "out"), cuf, opts.glyph_min)
            res.glyphs_missing_base = len(miss_base)
            res.glyphs_new_missing = {ch: keys for ch, keys in miss_out.items() if ch not in miss_base}
        return res
    finally:
        for pk in (base, out, *refs):
            pk.fh.close()


def format_report(res: GateResult, opts: GateOptions) -> str:
    lines = [f"entries: new {len(res.new)}, changed {len(res.changed)}, removed {len(res.removed)}"]
    lines += [f"  NEW {n} {size}" for n, size in res.new]
    if res.keys_checked:
        lines.append(
            f"keys '{opts.key_prefix}' (tables {opts.key_table_glob}): "
            f"{res.known_keys} known, {len(res.unknown_keys)} unknown in new {opts.ref_glob} entries"
        )
        lines += [f"  UNKNOWN {k} in {', '.join(v[:3])}" for k, v in sorted(res.unknown_keys.items())]
    else:
        lines.append("keys: skipped (no --key-prefix given)")
    if res.font_checked:
        lines.append(
            f"font: {res.glyphs_missing_base} characters already missing in base, "
            f"{len(res.glyphs_new_missing)} newly missing"
        )
        lines += [
            f"  MISSING U+{ord(ch):04X} {ch} in {', '.join(k[:3])}" for ch, k in sorted(res.glyphs_new_missing.items())
        ]
    else:
        lines.append("font: skipped (no --font given)")
    fails = res.failures
    lines.append("CHECK " + ("FAIL" if fails else "PASS"))
    lines += [f"  - {f}" for f in fails]
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.db.step_gate",
        description="Check that an integration step only added its own tagged files to a pack.",
    )
    ap.add_argument("base", help="the pack the step started from")
    ap.add_argument("out", help="the pack the step wrote")
    ap.add_argument("--tag", required=True, help="text every new entry's file name must contain")
    ap.add_argument("--key-prefix", help="regex for the key prefix to check, e.g. att_fact_ (enables the key check)")
    ap.add_argument("--key-exclude", help="regex: keys matching at the start are ignored, e.g. att_fact_group_")
    ap.add_argument("--key-table-glob", default="db/factions_tables/*", help="tables that define the keys")
    ap.add_argument("--ref-glob", default="db/*", help="new entries scanned for references (default db/*)")
    ap.add_argument("--ref-pack", action="append", default=[], help="extra pack whose key tables count (repeatable)")
    ap.add_argument("--font", help=".cuf font file; enables the glyph check")
    ap.add_argument("--glyph-min", type=lambda s: int(s, 0), default=0x80, help="lowest code point checked (0x80)")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    opts = GateOptions(
        tag=args.tag,
        key_prefix=args.key_prefix,
        key_exclude=args.key_exclude,
        key_table_glob=args.key_table_glob,
        ref_glob=args.ref_glob,
        ref_packs=args.ref_pack,
        font=args.font,
        glyph_min=args.glyph_min,
    )
    try:
        res = check_step(args.base, args.out, opts)
    except (OSError, ValueError, EOFError, AssertionError, re.error) as exc:
        print(f"step_gate: {exc}", file=sys.stderr)
        return 2
    print(f"step gate: {args.base} -> {args.out} (tag {args.tag})")
    print(format_report(res, opts))
    return 0 if res.passed else 1


if __name__ == "__main__":
    sys.exit(main())

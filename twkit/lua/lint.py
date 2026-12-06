"""Static checks for Total War campaign Lua (Lua 5.1 dialect).

Token based: a small lexer plus a forgiving statement walker. It never runs Lua and never edits files.
Long strings passed to ``loadstring()`` are lexed again as Lua, because mods often ship code inside
them (for example to install a chunk at runtime). Reported lines are always file lines.

Usage::

    python -m twkit.lua.lint PATH... [--csv OUT] [--rules a,b] [--config lint.toml] [--fail-on error]

Rules (default severity in brackets)
------------------------------------
global_assign [warning]
    Assignment to a name that is not ``local`` in any enclosing scope (``x = 1``, ``function f()``).
    Every campaign script, the game's own and every mod's, runs in one shared Lua state. A stray global
    can silently overwrite another script's function or table, and the bug shows up far away.
nil_call [warning]
    ``f(...):method`` where ``f`` is in ``nil_funcs`` (getters that may return nothing, such as
    ``get_faction`` or ``character``), and ``local x = g(...)`` with ``g`` in ``nil_assign_funcs`` used as
    ``x:method`` within five lines without an ``if`` that mentions ``x``. A chain ending in
    ``:is_null_interface()`` is not reported: that is the engine's null-interface test (it is still unsafe if
    the call returned a Lua nil instead of a null interface). Calling a method on nil raises a Lua error at
    runtime, and the engine reports it only in the script log, if at all.
listener_no_pcall [warning]
    An ``add_listener`` call whose callback (4th argument) or function condition (3rd argument) has no
    protected call. An uncaught error inside an event handler aborts that handler; later steps of the same
    handler never run and script state is left half updated. A callback that calls a function whose body
    calls ``pcall`` (a "wrapper", found in the same chunk) counts as guarded, and so do names listed in
    ``guard_funcs``.
duplicate_listener [warning]
    The same literal listener name is registered more than once across all scanned files. Usually the
    registration runs twice (for example once on new game and again on load), so the handler fires twice, and
    ``remove_listener`` removes every handler with that name.
unbounded_saved_key [error]
    A ``set_saved_value`` / ``save_named_value`` key built with ``..`` from a name in ``unbounded_names``
    (command-queue indices, turn numbers) or from a local assigned from one. Saved values live in the save
    file forever, so one new key per character or per turn grows the save without bound. In ATTILA an
    oversized saved-value block was observed to drop all saved values on load.
saved_concat_growth [error]
    A saved-value payload concatenated with a previous ``get_saved_value`` / ``load_value`` of itself
    (``set(k, get(k) .. x)``): the string grows every time the code runs, with the same failure as above.
missing_api [error]
    A call to a name in ``missing_api``: methods that appear in documentation or other titles but do not exist
    in the target game build, so the call fails with "attempt to call a nil value". The default list is for
    ATTILA; set your own per title.
long_string [error]
    A string literal longer than ``long_string_limit`` characters (default 60000). In ATTILA, strings near
    64 KiB failed when stored in saved values; long literals also slow every script load.
find_plain [error]
    ``string.find(s, p, init, plain)`` with four arguments, or ``s:find(p, init, plain)`` (the method form,
    where ``s`` is the first argument). In ATTILA's in-game Lua the four-argument "plain" form returned wrong
    results while scanning an 82 KB string, and the campaign crashed about 30 seconds later. Use the two- or
    three-argument form: a character with no pattern magic (such as ``":"``) needs no plain flag, and magic
    characters can be escaped with ``%``.

What this cannot see
--------------------
Whether an engine method exists at runtime, ``find`` reached through an alias (``local find = string.find``),
whether a listener is restored from the save, whether a dynamic key is bounded in practice by the map, whether a
``pcall`` lives in a callee that an argument only names (wrappers defined in another file must be listed in
``guard_funcs``), or code built at runtime from anything other than a long-string literal. The walker is forgiving,
not a full parser: on syntax it does not understand it skips a token and continues (counted as a "resync" in the
summary).

Configuration
-------------
``--config`` takes a TOML file (Python 3.11+) or a JSON file with any of these top-level keys; lists replace
the defaults: ``nil_funcs``, ``nil_assign_funcs``, ``missing_api``, ``saved_key_funcs``,
``saved_payload_funcs``, ``saved_read_funcs``, ``unbounded_names``, ``listener_funcs``, ``guard_funcs``,
``loadstring_funcs``, ``long_string_limit``, ``rules`` (rules to run) and ``severity`` (a table
``rule = "info" | "warning" | "error"``).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

SEVERITIES: tuple[str, ...] = ("info", "warning", "error")

RULES: dict[str, str] = {
    "global_assign": "warning",
    "nil_call": "warning",
    "listener_no_pcall": "warning",
    "duplicate_listener": "warning",
    "unbounded_saved_key": "error",
    "saved_concat_growth": "error",
    "missing_api": "error",
    "long_string": "error",
    "find_plain": "error",
}

KEYWORDS = frozenset(
    "and break do else elseif end false for function goto if in local nil not or repeat return then true until"
    " while".split()
)
BINOPS = frozenset({"+", "-", "*", "/", "%", "^", "..", "<", ">", "<=", ">=", "==", "~=", "and", "or"})
STOP_BLOCK = frozenset({"end", "else", "elseif", "until"})
STAT_START = frozenset({"local", "function", "if", "for", "while", "repeat", "do", "return", "break", "goto", "::"})
SNIP = 180
NIL_USE_WINDOW_LINES = 5
_LINE_SPLIT = re.compile(r"\r\n|\r|\n")


# --------------------------------------------------------------------------- config


def _fs(*names: str) -> frozenset[str]:
    return frozenset(names)


@dataclass(frozen=True)
class LintConfig:
    """Project-specific names. Defaults suit ATTILA and Rome II style campaign scripts."""

    nil_funcs: frozenset[str] = _fs(
        "get_faction",
        "faction_by_key",
        "region_by_key",
        "character",
        "home_region",
        "military_force",
        "faction_leader",
        "general_character",
        "settlement",
    )
    nil_assign_funcs: frozenset[str] = _fs("get_region", "get_faction")
    missing_api: frozenset[str] = _fs("remove_unit_from_character", "force_remove_trait")
    saved_key_funcs: frozenset[str] = _fs("set_saved_value", "save_named_value")
    saved_payload_funcs: frozenset[str] = _fs("save_value")
    saved_read_funcs: frozenset[str] = _fs("get_saved_value", "load_value")
    unbounded_names: frozenset[str] = _fs("cqi", "command_queue_index", "turn_number")
    listener_funcs: frozenset[str] = _fs("add_listener")
    guard_funcs: frozenset[str] = _fs("pcall", "xpcall")
    loadstring_funcs: frozenset[str] = _fs("loadstring")
    long_string_limit: int = 60000
    rules: frozenset[str] = frozenset(RULES)
    severity: Mapping[str, str] = field(default_factory=lambda: dict(RULES))

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> LintConfig:
        """Build a config from a parsed TOML/JSON mapping. Unknown keys, rules or severities raise ValueError."""
        known = set(cls.__dataclass_fields__)
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown config keys: {sorted(unknown)}")
        kwargs: dict[str, Any] = {}
        for key, value in data.items():
            if key == "long_string_limit":
                if not isinstance(value, int) or value < 1:
                    raise ValueError("long_string_limit must be a positive integer")
                kwargs[key] = value
            elif key == "severity":
                if not isinstance(value, Mapping):
                    raise ValueError("severity must be a table of rule = level")
                sev = dict(RULES)
                for rule, level in value.items():
                    _check_rule(rule)
                    if level not in SEVERITIES:
                        raise ValueError(f"severity for {rule} must be one of {SEVERITIES}, got {level!r}")
                    sev[rule] = level
                kwargs[key] = sev
            else:
                if isinstance(value, str) or not isinstance(value, Sequence):
                    raise ValueError(f"{key} must be a list of names")
                names = frozenset(str(v) for v in value)
                if key == "rules":
                    for rule in names:
                        _check_rule(rule)
                kwargs[key] = names
        return cls(**kwargs)

    def with_rules(self, rules: Iterable[str]) -> LintConfig:
        """Copy of this config that runs only the given rules."""
        names = frozenset(rules)
        for rule in names:
            _check_rule(rule)
        return replace(self, rules=names)


def _check_rule(rule: str) -> None:
    if rule not in RULES:
        raise ValueError(f"unknown rule {rule!r}; known rules: {', '.join(RULES)}")


def load_config(path: str | Path) -> LintConfig:
    """Read a .toml (Python 3.11+) or .json config file."""
    p = Path(path)
    raw = p.read_bytes()
    if p.suffix.lower() == ".json":
        data = json.loads(raw.decode("utf-8"))
    else:
        try:
            import tomllib
        except ModuleNotFoundError as exc:
            raise ValueError("TOML config needs Python 3.11+; use a .json config on Python 3.10") from exc
        data = tomllib.loads(raw.decode("utf-8"))
    if not isinstance(data, Mapping):
        raise ValueError("config must be a table/object at the top level")
    return LintConfig.from_mapping(data)


# --------------------------------------------------------------------------- findings


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    severity: str
    message: str

    def sort_key(self) -> tuple[str, int, str, str]:
        return (self.path, self.line, self.rule, self.message)

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.severity} {self.rule}: {self.message}"


@dataclass
class LintReport:
    findings: list[Finding]
    files: int = 0
    resyncs: dict[str, int] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for f in self.findings:
            out[f.rule] = out.get(f.rule, 0) + 1
        return out


# --------------------------------------------------------------------------- lexer


@dataclass(slots=True)
class Token:
    kind: str
    val: str
    line: int
    content: str = ""
    long: bool = False
    content_line: int = 0

    def __post_init__(self) -> None:
        if self.kind != "string":
            self.content = self.val
        if not self.content_line:
            self.content_line = self.line


def _read_long(src: str, i: int) -> tuple[str, int, int] | None:
    """Long bracket at ``src[i] == '['``: (content, end index, content start), or None if it is not one."""
    n = len(src)
    if i >= n or src[i] != "[":
        return None
    j = i + 1
    eqs = 0
    while j < n and src[j] == "=":
        eqs += 1
        j += 1
    if j >= n or src[j] != "[":
        return None
    j += 1
    if j < n and src[j] == "\r":
        j += 1
        if j < n and src[j] == "\n":
            j += 1
    elif j < n and src[j] == "\n":
        j += 1
    close = "]" + "=" * eqs + "]"
    k = src.find(close, j)
    if k < 0:
        return src[j:], n, j
    return src[j:k], k + len(close), j


def lex(src: str, start_line: int = 1) -> list[Token]:
    """Tokenise Lua source. Comments are dropped; the list ends with an ``eof`` token."""
    tokens: list[Token] = []
    i, n, line = 0, len(src), start_line
    while i < n:
        c = src[i]
        if c in " \t\v\f":
            i += 1
            continue
        if c == "\n":
            line += 1
            i += 1
            continue
        if c == "\r":
            line += 1
            i += 1
            if i < n and src[i] == "\n":
                i += 1
            continue
        if c == "-" and src.startswith("-", i + 1):
            if src.startswith("[", i + 2):
                long = _read_long(src, i + 2)
                if long is not None:
                    line += src.count("\n", i, long[1])
                    i = long[1]
                    continue
            i += 2
            while i < n and src[i] not in "\n\r":
                i += 1
            continue
        if c == "[" and i + 1 < n and src[i + 1] in "=[":
            long = _read_long(src, i)
            if long is not None:
                content, end, cstart = long
                cline = line + src.count("\n", i, cstart)
                tokens.append(Token("string", content, line, content, True, cline))
                line += src.count("\n", i, end)
                i = end
                continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] in "\n\r":
                    break
                j += 1
            content = src[i + 1 : j]
            if j < n and src[j] == c:
                j += 1
            tokens.append(Token("string", content, line, content))
            i = j
            continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in ".xXabcdefABCDEF"):
                j += 1
            tokens.append(Token("number", src[i:j], line))
            i = j
            continue
        if src.startswith("...", i):
            tokens.append(Token("op", "...", line))
            i += 3
            continue
        two = src[i : i + 2]
        if two in ("..", "::", "==", "~=", "<=", ">="):
            tokens.append(Token("op", two, line))
            i += 2
            continue
        if c.isalpha() or c == "_":
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            word = src[i:j]
            tokens.append(Token("keyword" if word in KEYWORDS else "ident", word, line))
            i = j
            continue
        tokens.append(Token("op", c, line))
        i += 1
    tokens.append(Token("eof", "<eof>", line))
    return tokens


# --------------------------------------------------------------------------- helpers


def split_lines(src: str) -> list[str]:
    """Split on the same line breaks the lexer counts (\\r\\n, \\r, \\n)."""
    return _LINE_SPLIT.split(src)


def source_snip(lines: Sequence[str], line: int, limit: int = SNIP) -> str:
    if line < 1 or line > len(lines):
        return ""
    text = " ".join(lines[line - 1].split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _has_unbounded(toks: Sequence[Token], names: frozenset[str]) -> bool:
    return any(t.kind == "ident" and t.val in names for t in toks)


def match_paren(tokens: Sequence[Token], open_i: int) -> int | None:
    depth = 0
    for j in range(open_i, len(tokens)):
        v = tokens[j].val
        if v == "(":
            depth += 1
        elif v == ")":
            depth -= 1
            if depth == 0:
                return j
    return None


def split_args(tokens: Sequence[Token], open_i: int) -> list[list[Token]]:
    """Split the inside of ``tokens[open_i] == '('`` into top-level argument token lists."""
    end = match_paren(tokens, open_i)
    if end is None:
        return []
    args: list[list[Token]] = []
    cur: list[Token] = []
    dp = db = dc = fn = 0
    for t in tokens[open_i + 1 : end]:
        top = dp == db == dc == 0
        if t.val == "function" and top:
            fn += 1
        elif t.val == "end" and fn > 0 and top:
            fn -= 1
        if t.val == "(":
            dp += 1
        elif t.val == ")":
            dp -= 1
        elif t.val == "[":
            db += 1
        elif t.val == "]":
            db -= 1
        elif t.val == "{":
            dc += 1
        elif t.val == "}":
            dc -= 1
        if t.val == "," and dp == db == dc == 0 and fn == 0:
            args.append(cur)
            cur = []
            continue
        cur.append(t)
    if cur:
        args.append(cur)
    return args


def pcall_wrappers(tokens: Sequence[Token], guards: frozenset[str]) -> set[str]:
    """Names of ``function NAME(`` / ``local function NAME(`` whose own body calls a guard (pcall)."""
    names: set[str] = set()
    for i in range(len(tokens) - 2):
        t = tokens[i]
        name = None
        body_at = None
        if t.val == "function" and tokens[i + 1].kind == "ident" and tokens[i + 2].val == "(":
            name, body_at = tokens[i + 1].val, i + 2
        elif (
            t.val == "local"
            and tokens[i + 1].val == "function"
            and i + 3 < len(tokens)
            and tokens[i + 2].kind == "ident"
        ):
            name, body_at = tokens[i + 2].val, i + 3
        if name is None or body_at is None:
            continue
        depth = 1
        for j in range(body_at, len(tokens)):
            v = tokens[j].val
            if v == "function":
                depth += 1
            elif v == "end":
                depth -= 1
                if depth == 0:
                    break
            elif v in guards and depth == 1:
                names.add(name)
                break
    return names


def _guarded(toks: Sequence[Token], guards: Iterable[str]) -> bool:
    words = {t.val for t in toks if t.kind == "ident"}
    return any(g in words for g in guards)


# --------------------------------------------------------------------------- per-chunk state


@dataclass
class _Sink:
    """Collects findings and listener registrations across chunks and files."""

    config: LintConfig
    findings: list[Finding] = field(default_factory=list)
    listeners: dict[str, list[tuple[str, int, str]]] = field(default_factory=dict)

    def add(self, path: str, line: int, rule: str, message: str) -> None:
        self.findings.append(Finding(path, line, rule, self.config.severity.get(rule, RULES[rule]), message))


class _Walker:
    """Forgiving statement walker: tracks local scopes, tainted names and saved-value calls."""

    def __init__(self, tokens: list[Token], lines: Sequence[str], path: str, sink: _Sink) -> None:
        self.toks = tokens
        self.lines = lines
        self.path = path
        self.sink = sink
        self.cfg = sink.config
        self.i = 0
        self.scopes: list[set[str]] = [set()]
        self.taints: list[set[str]] = [set()]
        self.resyncs = 0

    # token access
    def cur(self) -> Token:
        return self.toks[self.i] if self.i < len(self.toks) else self.toks[-1]

    def val(self) -> str:
        return self.cur().val

    def advance(self) -> Token:
        t = self.cur()
        if t.kind != "eof":
            self.i += 1
        return t

    def _next_is(self, val: str) -> bool:
        j = self.i + 1
        return j < len(self.toks) and self.toks[j].val == val

    def _skip(self, val: str) -> None:
        if self.val() == val:
            self.advance()

    # scopes
    def push(self) -> None:
        self.scopes.append(set())
        self.taints.append(set())

    def pop(self) -> None:
        if len(self.scopes) > 1:
            self.scopes.pop()
            self.taints.pop()

    def is_local(self, name: str) -> bool:
        return any(name in s for s in self.scopes)

    def is_tainted(self, name: str) -> bool:
        return any(name in s for s in self.taints)

    def flag(self, rule: str, line: int) -> None:
        self.sink.add(self.path, line, rule, source_snip(self.lines, line))

    # grammar
    def walk(self) -> int:
        self.parse_block(frozenset())
        return self.resyncs

    def parse_block(self, stops: frozenset[str]) -> None:
        guard, limit = 0, len(self.toks) + 5
        while self.cur().kind != "eof" and self.val() not in stops:
            before = self.i
            self.parse_stat()
            if self.i == before:
                self.advance()
                self.resyncs += 1
            guard += 1
            if guard > limit:
                break

    def _scoped_block(self, stops: frozenset[str]) -> None:
        self.push()
        self.parse_block(stops)
        self.pop()

    def parse_stat(self) -> None:
        v = self.val()
        if v == ";" or v == "break":
            self.advance()
        elif v == "if":
            arms = frozenset({"elseif", "else", "end"})
            self.advance()
            self.parse_expr()
            self._skip("then")
            self._scoped_block(arms)
            while self.val() == "elseif":
                self.advance()
                self.parse_expr()
                self._skip("then")
                self._scoped_block(arms)
            if self.val() == "else":
                self.advance()
                self._scoped_block(frozenset({"end"}))
            self._skip("end")
        elif v == "while":
            self.advance()
            self.parse_expr()
            self._skip("do")
            self._scoped_block(frozenset({"end"}))
            self._skip("end")
        elif v == "repeat":
            self.advance()
            self.push()
            self.parse_block(frozenset({"until"}))
            self._skip("until")
            self.parse_expr()
            self.pop()
        elif v == "do":
            self.advance()
            self._scoped_block(frozenset({"end"}))
            self._skip("end")
        elif v == "for":
            self.parse_for()
        elif v == "function":
            self.parse_function_stat()
        elif v == "local":
            self.parse_local()
        elif v == "return":
            self.advance()
            if self.cur().kind != "eof" and self.val() not in STOP_BLOCK | {";"} and self.val() not in STAT_START:
                self.parse_explist()
        elif v == "goto":
            self.advance()
            if self.cur().kind == "ident":
                self.advance()
        elif v == "::":
            self.advance()
            if self.cur().kind == "ident":
                self.advance()
            self._skip("::")
        else:
            self.parse_assign_or_call()

    def parse_for(self) -> None:
        self.advance()
        self.push()
        if self.cur().kind == "ident":
            self.scopes[-1].add(self.advance().val)
            while self.val() == ",":
                self.advance()
                if self.cur().kind != "ident":
                    break
                self.scopes[-1].add(self.advance().val)
        if self.val() == "=":
            self.advance()
            self.parse_expr()
            for _ in range(2):
                if self.val() == ",":
                    self.advance()
                    self.parse_expr()
        elif self.val() == "in":
            self.advance()
            self.parse_explist()
        self._skip("do")
        self.parse_block(frozenset({"end"}))
        self.pop()
        self._skip("end")

    def parse_function_stat(self) -> None:
        self.advance()
        if self.cur().kind == "ident":
            name = self.advance()
            if self.val() in (".", ":"):
                while self.val() in (".", ":"):
                    self.advance()
                    if self.cur().kind != "ident":
                        break
                    self.advance()
            elif not self.is_local(name.val):
                self.flag("global_assign", name.line)
        self.parse_funcbody()

    def parse_local(self) -> None:
        self.advance()
        if self.val() == "function":
            self.advance()
            if self.cur().kind == "ident":
                self.scopes[-1].add(self.advance().val)
            self.parse_funcbody()
            return
        names: list[Token] = []
        while self.cur().kind == "ident":
            names.append(self.advance())
            if self.val() != ",":
                break
            self.advance()
        for name in names:
            self.scopes[-1].add(name.val)
        if self.val() == "=":
            self.advance()
            start = self.i
            self.parse_explist()
            if self.expr_taints(self.toks[start : self.i]):
                for name in names:
                    self.taints[-1].add(name.val)

    def parse_funcbody(self) -> None:
        if self.val() != "(":
            return
        self.advance()
        self.push()
        while self.cur().kind != "eof" and self.val() != ")":
            if self.cur().kind == "ident":
                self.scopes[-1].add(self.advance().val)
            else:
                self.advance()
            if self.val() == ",":
                self.advance()
            elif self.val() != ")":
                break
        self._skip(")")
        self.parse_block(frozenset({"end"}))
        self._skip("end")
        self.pop()

    def parse_assign_or_call(self) -> None:
        targets: list[Token | None] = [self.parse_value()]
        while self.val() == ",":
            self.advance()
            targets.append(self.parse_value())
        if self.val() != "=":
            return
        self.advance()
        start = self.i
        self.parse_explist()
        taint = self.expr_taints(self.toks[start : self.i])
        for tok in targets:
            if tok is None:
                continue
            if not self.is_local(tok.val):
                self.flag("global_assign", tok.line)
            if taint:
                self.taints[-1].add(tok.val)

    def parse_explist(self) -> None:
        self.parse_expr()
        while self.val() == ",":
            self.advance()
            self.parse_expr()

    def parse_expr(self) -> None:
        self.parse_value()
        while self.val() in BINOPS:
            self.advance()
            self.parse_value()

    def parse_value(self) -> Token | None:
        """Consume one value. Return the ident token if it was a bare name (an assignable target)."""
        v = self.val()
        kind = self.cur().kind
        if v in ("not", "#", "-"):
            self.advance()
            self.parse_value()
        elif v == "function":
            self.advance()
            self.parse_funcbody()
        elif v == "{":
            self.parse_table()
        elif v == "(":
            self.advance()
            self.parse_expr()
            self._skip(")")
            self.parse_suffixes(None)
        elif kind in ("number", "string") or v in ("true", "false", "nil", "..."):
            self.advance()
        elif kind == "ident":
            name = self.advance()
            if self.val() in (".", ":", "[", "(", "{") or self.cur().kind == "string":
                self.parse_suffixes(name.val)
                return None
            return name
        return None

    def _at_call_args(self) -> bool:
        return self.val() in ("(", "{") or self.cur().kind == "string"

    def parse_suffixes(self, pending: str | None) -> None:
        while True:
            if self.val() in (".", ":"):
                self.advance()
                field_name = self.advance().val if self.cur().kind == "ident" else None
                if self._at_call_args():
                    self.parse_call_args(field_name)
            elif self.val() == "[":
                self.advance()
                self.parse_expr()
                self._skip("]")
            elif self._at_call_args():
                self.parse_call_args(pending)
            else:
                break
            pending = None

    def _is_saved_call(self, callee: str | None) -> bool:
        return callee is not None and (callee in self.cfg.saved_key_funcs or callee in self.cfg.saved_payload_funcs)

    def parse_call_args(self, callee: str | None) -> None:
        args: list[list[Token]] = []
        if self.cur().kind == "string":
            args = [[self.advance()]]
        elif self.val() == "{":
            start = self.i
            self.parse_table()
            args = [self.toks[start : self.i]]
        elif self.val() == "(":
            self.advance()
            if self.val() != ")":
                while self.cur().kind != "eof":
                    start = self.i
                    self.parse_expr()
                    args.append(self.toks[start : self.i])
                    if self.val() != ",":
                        break
                    self.advance()
            self._skip(")")
        else:
            return
        if self._is_saved_call(callee):
            self.consider_saved(callee or "", args)

    def parse_table(self) -> None:
        if self.val() != "{":
            return
        self.advance()
        guard = 0
        while self.cur().kind != "eof" and self.val() != "}":
            before = self.i
            if self.val() == "[":
                self.advance()
                self.parse_expr()
                self._skip("]")
                if self.val() == "=":
                    self.advance()
                    self.parse_expr()
            elif self.cur().kind == "ident" and self._next_is("="):
                self.advance()
                self.advance()
                self.parse_expr()
            else:
                self.parse_expr()
            if self.val() in (",", ";"):
                self.advance()
            if self.i == before:
                self.advance()
            guard += 1
            if guard > len(self.toks):
                break
        self._skip("}")

    # saved-value rules
    def expr_taints(self, toks: Sequence[Token]) -> bool:
        if _has_unbounded(toks, self.cfg.unbounded_names):
            return True
        idents = [t.val for t in toks if t.kind == "ident"]
        if any(self.is_tainted(n) for n in idents) and any(t.val == ".." for t in toks):
            return True
        bare = [t for t in toks if t.kind != "eof"]
        return len(bare) == 1 and bare[0].kind == "ident" and self.is_tainted(bare[0].val)

    def consider_saved(self, callee: str, args: list[list[Token]]) -> None:
        if not args:
            return
        if callee in self.cfg.saved_key_funcs:
            self.check_unbounded(args[0])
        if len(args) >= 2:
            self.check_growth(args[1])

    def check_unbounded(self, toks: Sequence[Token]) -> None:
        bare = [t for t in toks if t.kind != "eof"]
        if not bare:
            return
        idents = [t.val for t in bare if t.kind == "ident"]
        concat = any(t.val == ".." for t in bare)
        unbounded = _has_unbounded(bare, self.cfg.unbounded_names) or any(self.is_tainted(n) for n in idents)
        single_tainted = len(bare) == 1 and bare[0].kind == "ident" and self.is_tainted(bare[0].val)
        if (concat and unbounded) or single_tainted:
            self.flag("unbounded_saved_key", bare[0].line)

    def check_growth(self, toks: Sequence[Token]) -> None:
        """The payload itself is concatenated with a saved read. A ``..`` that only builds the read's key is not."""
        depth = 0
        get_depth: int | None = None
        concat_depths: list[int] = []
        for t in toks:
            if t.val in self.cfg.saved_read_funcs and get_depth is None:
                get_depth = depth
            elif t.val == "..":
                concat_depths.append(depth)
            elif t.val == "(":
                depth += 1
            elif t.val == ")":
                depth -= 1
        if get_depth is not None and any(d <= get_depth for d in concat_depths):
            self.flag("saved_concat_growth", toks[0].line)


# --------------------------------------------------------------------------- token rules


def _token_rules(tokens: list[Token], lines: Sequence[str], path: str, sink: _Sink) -> list[Token]:
    """long_string, missing_api, chained nil_call, listener rules. Returns loadstring long-string bodies."""
    cfg = sink.config
    wrappers = pcall_wrappers(tokens, cfg.guard_funcs)
    guards = cfg.guard_funcs | wrappers
    bodies: list[Token] = []
    n = len(tokens)
    for i, t in enumerate(tokens):
        if t.kind == "string" and len(t.content) > cfg.long_string_limit:
            sink.add(path, t.line, "long_string", f"string literal len={len(t.content)}")
        if t.kind != "ident":
            continue
        call = i + 1 < n and tokens[i + 1].val == "("
        if t.val in cfg.missing_api:
            sink.add(path, t.line, "missing_api", source_snip(lines, t.line))
        if t.val in cfg.nil_funcs and call:
            end = match_paren(tokens, i + 1)
            if end is not None and end + 1 < n and tokens[end + 1].val == ":":
                method = tokens[end + 2].val if end + 2 < n else ""
                if method != "is_null_interface":
                    sink.add(path, t.line, "nil_call", source_snip(lines, t.line))
        if t.val == "find" and call and i >= 1:
            _find_plain_rule(tokens, i, lines, path, sink)
        if t.val in cfg.listener_funcs and call:
            _listener_rule(tokens, i, lines, path, sink, guards)
        if (
            t.val in cfg.loadstring_funcs
            and call
            and i + 2 < n
            and tokens[i + 2].kind == "string"
            and tokens[i + 2].long
        ):
            bodies.append(tokens[i + 2])
    _assigned_nil_uses(tokens, lines, path, sink)
    return bodies


def _find_plain_rule(tokens: list[Token], i: int, lines: Sequence[str], path: str, sink: _Sink) -> None:
    """``string.find`` with 4+ arguments, or ``x:find`` with 3+ (the receiver is the first argument)."""
    sep = tokens[i - 1].val
    if sep == ".":
        if i < 2 or tokens[i - 2].val != "string":
            return
        explicit_min = 4
    elif sep == ":":
        explicit_min = 3
    else:
        return
    args = split_args(tokens, i + 1)
    if len(args) >= explicit_min:
        line = tokens[i].line
        sink.add(path, line, "find_plain", source_snip(lines, line))


def _listener_rule(
    tokens: list[Token], i: int, lines: Sequence[str], path: str, sink: _Sink, guards: frozenset[str]
) -> None:
    t = tokens[i]
    args = split_args(tokens, i + 1)
    name = args[0][0].content if args and args[0] and args[0][0].kind == "string" else None
    if name:
        sink.listeners.setdefault(name, []).append((path, t.line, source_snip(lines, t.line)))
    reasons: list[str] = []
    if len(args) >= 3:
        cond = args[2]
        if any(x.val == "function" for x in cond) and not _guarded(cond, guards):
            reasons.append("condition")
    if len(args) >= 4:
        cb = args[3]
        if not (len(cb) == 1 and cb[0].val == "true") and not _guarded(cb, guards):
            reasons.append("callback")
    else:
        reasons.append("callback")
    if reasons:
        head = (name + " " if name else "") + "+".join(reasons)
        sink.add(path, t.line, "listener_no_pcall", f"{head} | {source_snip(lines, t.line)}"[:SNIP])


def _assigned_nil_uses(tokens: list[Token], lines: Sequence[str], path: str, sink: _Sink) -> None:
    """``local x = get_region(...)`` then ``x:method`` within a few lines, without an ``if`` naming x first."""
    funcs = sink.config.nil_assign_funcs
    n = len(tokens)
    for i in range(n - 4):
        if not (tokens[i].val == "local" and tokens[i + 1].kind == "ident" and tokens[i + 2].val == "="):
            continue
        name = tokens[i + 1].val
        if not any(t.val in funcs for t in tokens[i + 3 : i + 14]):
            continue
        checked = False
        limit_line = tokens[i].line + NIL_USE_WINDOW_LINES
        j = i + 3
        while j < n and tokens[j].line <= limit_line:
            if tokens[j].val == "if" and any(t.val == name for t in tokens[j : j + 10]):
                checked = True
            if tokens[j].kind == "ident" and tokens[j].val == name and j + 1 < n and tokens[j + 1].val == ":":
                method = tokens[j + 2].val if j + 2 < n else ""
                if not checked and method != "is_null_interface":
                    sink.add(path, tokens[j].line, "nil_call", source_snip(lines, tokens[j].line))
                break
            j += 1


# --------------------------------------------------------------------------- drivers


def _strip_header(src: str) -> str:
    if src.startswith("﻿"):
        src = src[1:]
    if src.startswith("#"):
        # Lua ignores a first line starting with '#' (shebang); keep the line break so line numbers hold.
        nl = _LINE_SPLIT.search(src)
        src = src[nl.start() :] if nl else ""
    return src


def _scan_chunk(src: str, path: str, lines: Sequence[str], start_line: int, sink: _Sink) -> int:
    tokens = lex(src, start_line)
    bodies = _token_rules(tokens, lines, path, sink)
    resyncs = _Walker(tokens, lines, path, sink).walk()
    for body in bodies:
        resyncs += _scan_chunk(body.content, path, lines, body.content_line, sink)
    return resyncs


def _duplicates(sink: _Sink) -> None:
    for name, sites in sorted(sink.listeners.items()):
        if len(sites) < 2:
            continue
        for path, line, snip in sites:
            sink.add(path, line, "duplicate_listener", f"{name} x{len(sites)} | {snip}")


def _finish(sink: _Sink) -> list[Finding]:
    _duplicates(sink)
    rules = sink.config.rules
    out = sorted({f for f in sink.findings if f.rule in rules}, key=Finding.sort_key)
    return out


def lint_source(src: str, path: str = "<string>", config: LintConfig | None = None) -> list[Finding]:
    """Lint one Lua source text. duplicate_listener applies within this text only."""
    sink = _Sink(config or LintConfig())
    src = _strip_header(src)
    _scan_chunk(src, path, split_lines(src), 1, sink)
    return _finish(sink)


def iter_lua_files(paths: Iterable[str | Path]) -> Iterator[Path]:
    """Files named directly (any extension), and every ``*.lua`` under named directories, in sorted order."""
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            yield from sorted(q for q in p.rglob("*.lua") if q.is_file())
        elif p.is_file():
            yield p
        else:
            raise FileNotFoundError(str(p))


def lint_files(paths: Iterable[str | Path], config: LintConfig | None = None) -> LintReport:
    """Lint files and directories; duplicate_listener is checked across all of them."""
    sink = _Sink(config or LintConfig())
    files = 0
    resyncs: dict[str, int] = {}
    for p in iter_lua_files(paths):
        src = _strip_header(p.read_text(encoding="utf-8", errors="replace"))
        name = p.as_posix()
        n = _scan_chunk(src, name, split_lines(src), 1, sink)
        files += 1
        if n:
            resyncs[name] = n
    return LintReport(_finish(sink), files, resyncs)


def write_csv(findings: Iterable[Finding], out: str | Path) -> None:
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["file", "line", "rule", "severity", "snippet"])
        for f in findings:
            w.writerow([f.path, f.line, f.rule, f.severity, f.message])


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.lua.lint",
        description="Static checks for Total War campaign Lua. Rules: " + ", ".join(RULES),
    )
    ap.add_argument("paths", nargs="+", help="Lua files or directories (directories are searched for *.lua)")
    ap.add_argument("--csv", metavar="OUT", help="also write findings to this CSV file")
    ap.add_argument("--rules", help="comma-separated rules to run (default: all, or the config's list)")
    ap.add_argument("--config", help="TOML (Python 3.11+) or JSON config file")
    ap.add_argument(
        "--fail-on",
        choices=(*SEVERITIES, "never"),
        default="error",
        help="exit 1 if any finding has this severity or higher (default: error)",
    )
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        cfg = load_config(args.config) if args.config else LintConfig()
        if args.rules:
            cfg = cfg.with_rules(r.strip() for r in args.rules.split(",") if r.strip())
        report = lint_files(args.paths, cfg)
    except (ValueError, OSError) as exc:
        print(f"lint: {exc}", file=sys.stderr)
        return 2
    for f in report.findings:
        print(f)
    if args.csv:
        write_csv(report.findings, args.csv)
    counts = report.counts()
    print(f"{report.files} files, {len(report.findings)} findings")
    for rule in RULES:
        if rule in counts:
            print(f"  {rule} {counts[rule]}")
    if report.resyncs:
        print("walker resyncs (syntax it skipped; high counts mean less reliable results):")
        for name, n in sorted(report.resyncs.items(), key=lambda kv: (-kv[1], kv[0]))[:15]:
            print(f"  {name} {n}")
    if args.fail_on == "never":
        return 0
    floor = SEVERITIES.index(args.fail_on)
    return 1 if any(SEVERITIES.index(f.severity) >= floor for f in report.findings) else 0


if __name__ == "__main__":
    sys.exit(main())

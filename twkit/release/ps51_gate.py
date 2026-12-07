"""Static compatibility gate for Windows PowerShell 5.1 and Batch release scripts.

Checks Handbook Chapter 08 release-script pitfalls in pure Python (runs on Linux, macOS,
and Windows):

PowerShell (``.ps1``, ``.psm1``, ``.psd1``):
  * ``missing_utf8_bom`` [error]: non-ASCII script without a UTF-8 BOM (PowerShell 5.1 reads
    BOM-less scripts as the system ANSI code page, mangling non-ASCII text).
  * ``ps7_pipeline_chain`` [error]: PowerShell 7-only ``&&`` or ``||`` outside strings/comments.
  * ``ps7_null_coalesce`` [error]: PowerShell 7-only ``??`` or ``??=`` outside strings/comments.
  * ``ps7_ternary`` [error]: PowerShell 7-only ``cond ? a : b`` ternary outside strings/comments,
    while allowing PowerShell 5.1 ``Where-Object`` shorthand (``| ? { ... }`` or ``| ? Prop -eq ...``).
  * ``ps7_cmdlet_flag`` [error]: ``ForEach-Object ... -Parallel`` or ``ConvertFrom-Json ... -AsHashtable``.
  * ``tee_object_utf16`` [warning]: ``Tee-Object`` writes UTF-16LE in PowerShell 5.1.

Batch (``.bat``, ``.cmd``):
  * ``bat_non_ascii`` [error]: non-ASCII byte (put non-ASCII filenames inside PowerShell, not ``.bat``).
  * ``bat_lf_line_ending`` [error]: LF-only line endings (``.bat`` files require CRLF).

Zero scripts matched fails ("a gate that checked nothing must not pass").

Exit status: 0 PASS, 1 FAIL, 2 bad arguments or unreadable input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

PS_SUFFIXES = {".ps1", ".psm1", ".psd1"}
BAT_SUFFIXES = {".bat", ".cmd"}
ALL_SCRIPT_SUFFIXES = PS_SUFFIXES | BAT_SUFFIXES
UTF8_BOM = b"\xef\xbb\xbf"

_PARALLEL_RE = re.compile(r"\bForEach-Object\b[^\n|;]*?-Parallel\b", re.IGNORECASE)
_AS_HASHTABLE_RE = re.compile(r"\bConvertFrom-Json\b[^\n|;]*?-AsHashtable\b", re.IGNORECASE)
_TEE_OBJECT_RE = re.compile(r"\bTee-Object\b", re.IGNORECASE)
_COLON_RE = re.compile(r"(?<!\w):(?![:=])")


@dataclass(frozen=True)
class PS51Finding:
    """Single compatibility finding in a release script."""

    file: str
    rule: str
    severity: str
    line: int
    detail: str


@dataclass
class PS51GateResult:
    files_checked: list[str] = field(default_factory=list)
    findings: list[PS51Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    fail_on: str = "error"

    @property
    def passed(self) -> bool:
        if self.errors or not self.files_checked:
            return False
        if self.fail_on == "warning":
            return not self.findings
        return not any(f.severity == "error" for f in self.findings)

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "fail_on": self.fail_on,
            "files_checked": self.files_checked,
            "findings": [
                {
                    "file": f.file,
                    "rule": f.rule,
                    "severity": f.severity,
                    "line": f.line,
                    "detail": f.detail,
                }
                for f in self.findings
            ],
            "errors": self.errors,
        }


def collect_scripts(paths: Sequence[str | Path]) -> list[Path]:
    """Expand files and directories into a sorted list of PowerShell/Batch scripts."""
    out: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                out.append(p)
        elif p.is_dir():
            for item in sorted(p.rglob("*")):
                if item.is_file() and item.suffix.lower() in ALL_SCRIPT_SUFFIXES:
                    rp = item.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        out.append(item)
        else:
            raise FileNotFoundError(f"path not found: {p}")
    return out


def strip_ps_strings_and_comments(text: str) -> str:
    """Replace PowerShell strings and comments with spaces while keeping newlines intact."""
    out: list[str] = []
    i = 0
    n = len(text)

    def emit_blank(start: int, end: int) -> None:
        for ch in text[start:end]:
            out.append("\n" if ch == "\n" else " ")

    while i < n:
        ch = text[i]
        # Block comment <# ... #>
        if ch == "<" and text.startswith("<#", i):
            end = text.find("#>", i + 2)
            end = n if end < 0 else end + 2
            emit_blank(i, end)
            i = end
            continue

        # Line comment # ...
        if ch == "#":
            end = text.find("\n", i)
            end = n if end < 0 else end
            emit_blank(i, end)
            i = end
            continue

        # Here-string @'...'@ or @"..."@
        if ch == "@" and i + 1 < n and text[i + 1] in ("'", '"'):
            quote = text[i + 1]
            j = i + 2
            while j < n and text[j] in (" ", "\t", "\r"):
                j += 1
            if j < n and text[j] == "\n":
                close_seq = quote + "@"
                pos = j + 1
                end = n
                while pos < n:
                    nl = text.find("\n", pos)
                    line_end = n if nl < 0 else nl
                    line_body = text[pos:line_end].rstrip("\r")
                    if line_body == close_seq:
                        end = line_end
                        break
                    if nl < 0:
                        break
                    pos = nl + 1
                emit_blank(i, end)
                i = end
                continue

        # Single-quoted string '...' ('' escapes ')
        if ch == "'":
            j = i + 1
            while j < n:
                if text[j] == "'":
                    if j + 1 < n and text[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            emit_blank(i, j)
            i = j
            continue

        # Double-quoted string "..." (` or "" escapes)
        if ch == '"':
            j = i + 1
            while j < n:
                if text[j] == "`" and j + 1 < n:
                    j += 2
                    continue
                if text[j] == '"':
                    if j + 1 < n and text[j + 1] == '"':
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            emit_blank(i, j)
            i = j
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _has_ternary_on_line(line: str) -> bool:
    """Detect PS7 ``cond ? a : b`` while ignoring PS5.1 ``Where-Object`` alias ``?``."""
    for idx, ch in enumerate(line):
        if ch != "?":
            continue
        before_ok = idx == 0 or not (line[idx - 1].isalnum() or line[idx - 1] in ("_", "$", "?"))
        after_ok = idx + 1 >= len(line) or line[idx + 1] != "?"
        if not (before_ok and after_ok):
            continue
        left = line[:idx].rstrip()
        right = line[idx + 1 :].lstrip()
        # Pipeline Where-Object alias: `| ? { ... }` or `| ? Prop -eq ...`
        if left.endswith("|") or right.startswith("{"):
            continue
        # Stop scanning for matching ':' at statement/pipeline boundaries.
        tail = line[idx + 1 :]
        for sep in (";", "|"):
            cut = tail.find(sep)
            if cut >= 0:
                tail = tail[:cut]
        if _COLON_RE.search(tail):
            return True
    return False


def _check_ps_file(path: Path, raw: bytes, findings: list[PS51Finding]) -> None:
    has_non_ascii = any(b >= 0x80 for b in raw)
    if has_non_ascii and not raw.startswith(UTF8_BOM):
        findings.append(
            PS51Finding(
                str(path),
                "missing_utf8_bom",
                "error",
                1,
                "non-ASCII PowerShell script must start with a UTF-8 BOM for PowerShell 5.1",
            )
        )

    text = raw.decode("utf-8-sig")
    stripped = strip_ps_strings_and_comments(text)
    for lineno, line in enumerate(stripped.splitlines(), start=1):
        if "&&" in line or "||" in line:
            op = "&&" if "&&" in line else "||"
            findings.append(
                PS51Finding(str(path), "ps7_pipeline_chain", "error", lineno, f"PowerShell 7 operator {op!r}")
            )
        if "??" in line:
            op = "??=" if "??=" in line else "??"
            findings.append(
                PS51Finding(str(path), "ps7_null_coalesce", "error", lineno, f"PowerShell 7 operator {op!r}")
            )
        if _has_ternary_on_line(line):
            findings.append(
                PS51Finding(str(path), "ps7_ternary", "error", lineno, "PowerShell 7 ternary '? :' expression")
            )
        if _PARALLEL_RE.search(line):
            findings.append(
                PS51Finding(
                    str(path), "ps7_cmdlet_flag", "error", lineno, "ForEach-Object -Parallel requires PowerShell 7+"
                )
            )
        if _AS_HASHTABLE_RE.search(line):
            findings.append(
                PS51Finding(
                    str(path),
                    "ps7_cmdlet_flag",
                    "error",
                    lineno,
                    "ConvertFrom-Json -AsHashtable requires PowerShell 7+",
                )
            )
        if _TEE_OBJECT_RE.search(line):
            findings.append(
                PS51Finding(
                    str(path),
                    "tee_object_utf16",
                    "warning",
                    lineno,
                    "Tee-Object writes UTF-16LE in PowerShell 5.1; prefer Add-Content/Out-File -Encoding UTF8",
                )
            )


def _check_bat_file(path: Path, raw: bytes, findings: list[PS51Finding]) -> None:
    lines = raw.splitlines(keepends=True)
    for lineno, line_bytes in enumerate(lines, start=1):
        if any(b >= 0x80 for b in line_bytes):
            findings.append(
                PS51Finding(
                    str(path),
                    "bat_non_ascii",
                    "error",
                    lineno,
                    "batch file contains non-ASCII bytes; keep .bat pure ASCII and move Unicode into PowerShell",
                )
            )
            break

    for lineno, line_bytes in enumerate(lines, start=1):
        if line_bytes.endswith(b"\n") and not line_bytes.endswith(b"\r\n"):
            findings.append(
                PS51Finding(
                    str(path),
                    "bat_lf_line_ending",
                    "error",
                    lineno,
                    "batch file uses LF line endings; CRLF is required on Windows",
                )
            )
            break


def check_scripts(paths: Sequence[str | Path], *, fail_on: str = "error") -> PS51GateResult:
    """Check PowerShell and Batch scripts under ``paths`` for PS 5.1 / Windows compatibility."""
    if fail_on not in ("error", "warning"):
        raise ValueError(f"invalid fail_on {fail_on!r}; expected 'error' or 'warning'")

    res = PS51GateResult(fail_on=fail_on)
    scripts = collect_scripts(paths)
    if not scripts:
        res.errors.append("no PowerShell or Batch scripts matched (a gate that checked nothing must not pass)")
        return res

    for script in scripts:
        res.files_checked.append(str(script))
        suf = script.suffix.lower()
        try:
            raw = script.read_bytes()
            if suf in PS_SUFFIXES:
                _check_ps_file(script, raw, res.findings)
            elif suf in BAT_SUFFIXES:
                _check_bat_file(script, raw, res.findings)
            else:
                res.errors.append(f"unsupported script extension: {script}")
        except (OSError, UnicodeDecodeError) as exc:
            res.errors.append(f"unreadable script {script}: {exc}")

    return res


def format_report(res: PS51GateResult) -> str:
    errors = sum(1 for f in res.findings if f.severity == "error")
    warnings = sum(1 for f in res.findings if f.severity == "warning")
    lines = [f"scripts={len(res.files_checked)} errors={errors} warnings={warnings}"]
    for f in res.findings:
        lines.append(f"  [{f.severity}:{f.rule}] {f.file}:{f.line}: {f.detail}")
    for err in res.errors:
        lines.append(f"  [error] {err}")
    lines.append("PS51_GATE " + ("PASS" if res.passed else "FAIL"))
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.release.ps51_gate",
        description="Check PowerShell (.ps1) and Batch (.bat) scripts for Windows PowerShell 5.1 compatibility.",
    )
    ap.add_argument("paths", nargs="+", type=Path, help="script files or directories")
    ap.add_argument(
        "--fail-on",
        choices=("error", "warning"),
        default="error",
        help="minimum severity that fails the gate (default: error)",
    )
    ap.add_argument("--json", action="store_true", help="emit JSON report")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        res = check_scripts(args.paths, fail_on=args.fail_on)
    except (OSError, ValueError) as exc:
        print(f"ps51_gate: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_report(res))
    return 0 if res.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

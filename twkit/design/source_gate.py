"""Offline audit gate for historical design tables, ban-lists, and localisation text.

Operationalizes Phase 2/3 historical hygiene (Handbook Chapter 05):
  1. Every active row in a design table (.csv / .tsv) must cite a source in ``--source-col``.
  2. Optional required columns and per-file unique ``--id-col`` checks catch broken or duplicate rows.
  3. Rows marked with a pending status (e.g. ``status=to_verify``) can be tracked cleanly and
     optionally blocked with ``--fail-on-pending``.
  4. Design text, ``.txt``/``.md`` drafts, and Total War binary ``.loc`` files are scanned against
     banned-term lists (posthumous names, temple names, anachronistic place names or titles).
  5. Checking zero files or zero rows fails ("a gate that checked nothing must not pass").

Exit status: 0 PASS, 1 FAIL, 2 bad arguments or unreadable input.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from twkit.db.step_gate import parse_loc

TABLE_SUFFIXES = {".csv", ".tsv"}
TEXT_SUFFIXES = {".txt", ".md"}
LOC_SUFFIXES = {".loc"}
ALL_SUFFIXES = TABLE_SUFFIXES | TEXT_SUFFIXES | LOC_SUFFIXES


@dataclass(frozen=True)
class BanEntry:
    """A single banned term and optional explanation from a ban-list file."""

    term: str
    reason: str = ""


@dataclass(frozen=True)
class SourceFinding:
    """A single audit finding from ``audit_sources``."""

    file: str
    rule: str
    location: str
    detail: str


@dataclass
class SourceGateOptions:
    required_cols: tuple[str, ...] = ()
    source_col: str | None = "source"
    id_col: str | None = None
    status_col: str | None = None
    pending_statuses: tuple[str, ...] = ("to_verify",)
    fail_on_pending: bool = False
    ban_lists: tuple[Path, ...] = ()
    scan_cols: tuple[str, ...] = ()
    scan_source_col: bool = False
    case_sensitive: bool = False


@dataclass
class SourceGateResult:
    files_checked: list[str] = field(default_factory=list)
    rows_checked: int = 0
    pending_rows: int = 0
    findings: list[SourceFinding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.errors and not self.findings and len(self.files_checked) > 0 and self.rows_checked > 0

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "files_checked": self.files_checked,
            "rows_checked": self.rows_checked,
            "pending_rows": self.pending_rows,
            "findings": [
                {"file": f.file, "rule": f.rule, "location": f.location, "detail": f.detail} for f in self.findings
            ],
            "errors": self.errors,
        }


def load_ban_list(path: str | Path) -> list[BanEntry]:
    """Load banned terms from a text file (one ``term`` or ``term<TAB>reason`` per line)."""
    p = Path(path)
    entries: list[BanEntry] = []
    for raw_line in p.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            term, reason = line.split("\t", 1)
            term = term.strip()
            reason = reason.strip()
        else:
            term, reason = line, ""
        if term:
            entries.append(BanEntry(term=term, reason=reason))
    return entries


def collect_source_files(paths: Sequence[str | Path]) -> list[Path]:
    """Expand files and directories into a sorted list of supported source/text files."""
    out: list[Path] = []
    seen: set[Path] = set()
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            resolved = p.resolve()
            if resolved not in seen:
                seen.add(resolved)
                out.append(p)
        elif p.is_dir():
            for item in sorted(p.rglob("*")):
                if item.is_file() and item.suffix.lower() in ALL_SUFFIXES:
                    resolved = item.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        out.append(item)
        else:
            raise FileNotFoundError(f"path not found: {p}")
    return out


def _match_bans(text: str, bans: Sequence[BanEntry], case_sensitive: bool) -> list[BanEntry]:
    if not text or not bans:
        return []
    hay = text if case_sensitive else text.casefold()
    hits: list[BanEntry] = []
    for entry in bans:
        needle = entry.term if case_sensitive else entry.term.casefold()
        if needle in hay:
            hits.append(entry)
    return hits


def _audit_table(
    path: Path,
    opts: SourceGateOptions,
    bans: Sequence[BanEntry],
    res: SourceGateResult,
) -> None:
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=delim)
        fieldnames = list(reader.fieldnames or [])
        if not fieldnames:
            res.findings.append(SourceFinding(str(path), "empty_table", "row 1", "missing CSV/TSV header"))
            return

        need_cols = list(opts.required_cols)
        if opts.source_col and opts.source_col not in need_cols:
            need_cols.append(opts.source_col)
        if opts.id_col and opts.id_col not in need_cols:
            need_cols.append(opts.id_col)
        if opts.status_col and opts.status_col not in need_cols:
            need_cols.append(opts.status_col)

        missing_cols = [c for c in need_cols if c not in fieldnames]
        if missing_cols:
            res.findings.append(
                SourceFinding(
                    str(path),
                    "missing_columns",
                    "header",
                    f"missing required columns: {', '.join(missing_cols)}",
                )
            )
            return

        if opts.scan_cols:
            scan_cols = [c for c in opts.scan_cols if c in fieldnames]
        else:
            scan_cols = [c for c in fieldnames if opts.scan_source_col or not opts.source_col or c != opts.source_col]

        pending_set = {s.strip().casefold() for s in opts.pending_statuses}
        seen_ids: dict[str, int] = {}

        for row_num, row in enumerate(reader, start=2):
            res.rows_checked += 1
            loc = f"row {row_num}"
            is_pending = False
            if opts.status_col:
                st_val = (row.get(opts.status_col) or "").strip().casefold()
                if st_val in pending_set:
                    is_pending = True
                    res.pending_rows += 1
                    if opts.fail_on_pending:
                        res.findings.append(
                            SourceFinding(str(path), "pending_row", loc, f"unresolved status {st_val!r}")
                        )

            if opts.id_col:
                id_val = (row.get(opts.id_col) or "").strip()
                if not id_val:
                    res.findings.append(SourceFinding(str(path), "missing_id", loc, f"empty {opts.id_col!r}"))
                elif id_val in seen_ids:
                    res.findings.append(
                        SourceFinding(
                            str(path),
                            "duplicate_id",
                            loc,
                            f"duplicate {opts.id_col!r} {id_val!r} (first at row {seen_ids[id_val]})",
                        )
                    )
                else:
                    seen_ids[id_val] = row_num

            if opts.source_col and not is_pending:
                src_val = (row.get(opts.source_col) or "").strip()
                if not src_val:
                    res.findings.append(
                        SourceFinding(
                            str(path),
                            "missing_source",
                            loc,
                            f"empty {opts.source_col!r} on active row",
                        )
                    )

            for col in scan_cols:
                cell = row.get(col) or ""
                for hit in _match_bans(cell, bans, opts.case_sensitive):
                    why = f" ({hit.reason})" if hit.reason else ""
                    res.findings.append(
                        SourceFinding(
                            str(path),
                            "banned_term",
                            f"{loc} col={col}",
                            f"matched {hit.term!r}{why}",
                        )
                    )


def _audit_loc(path: Path, bans: Sequence[BanEntry], opts: SourceGateOptions, res: SourceGateResult) -> None:
    rows = parse_loc(path.read_bytes())
    for key, text in rows:
        res.rows_checked += 1
        for hit in _match_bans(text, bans, opts.case_sensitive):
            why = f" ({hit.reason})" if hit.reason else ""
            res.findings.append(
                SourceFinding(
                    str(path),
                    "banned_term",
                    f"key={key}",
                    f"matched {hit.term!r}{why}",
                )
            )


def _audit_text(path: Path, bans: Sequence[BanEntry], opts: SourceGateOptions, res: SourceGateResult) -> None:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    for line_num, line in enumerate(lines, start=1):
        res.rows_checked += 1
        for hit in _match_bans(line, bans, opts.case_sensitive):
            why = f" ({hit.reason})" if hit.reason else ""
            res.findings.append(
                SourceFinding(
                    str(path),
                    "banned_term",
                    f"line {line_num}",
                    f"matched {hit.term!r}{why}",
                )
            )


def audit_sources(paths: Sequence[str | Path], opts: SourceGateOptions) -> SourceGateResult:
    """Run historical-source and banned-term checks across ``paths``."""
    res = SourceGateResult()
    bans: list[BanEntry] = []
    for bl in opts.ban_lists:
        bans.extend(load_ban_list(bl))

    files = collect_source_files(paths)
    if not files:
        res.errors.append("no source files matched (a gate that checked nothing must not pass)")
        return res

    for path in files:
        res.files_checked.append(str(path))
        suf = path.suffix.lower()
        try:
            if suf in TABLE_SUFFIXES:
                _audit_table(path, opts, bans, res)
            elif suf in LOC_SUFFIXES:
                _audit_loc(path, bans, opts, res)
            elif suf in TEXT_SUFFIXES:
                _audit_text(path, bans, opts, res)
            else:
                res.errors.append(f"unsupported file type: {path}")
        except (OSError, UnicodeDecodeError, ValueError, csv.Error) as exc:
            res.errors.append(f"unreadable file {path}: {exc}")

    if res.rows_checked == 0 and not res.errors and not res.findings:
        res.errors.append("zero rows/lines inspected (a gate that checked nothing must not pass)")
    return res


def format_report(res: SourceGateResult) -> str:
    lines = [
        f"files={len(res.files_checked)} rows={res.rows_checked} "
        f"pending={res.pending_rows} findings={len(res.findings)} errors={len(res.errors)}"
    ]
    for f in res.findings:
        lines.append(f"  [{f.rule}] {f.file} ({f.location}): {f.detail}")
    for err in res.errors:
        lines.append(f"  [error] {err}")
    lines.append("SOURCE_GATE " + ("PASS" if res.passed else "FAIL"))
    return "\n".join(lines)


def _split_csv_arg(values: Sequence[str]) -> tuple[str, ...]:
    out: list[str] = []
    for v in values:
        for part in v.split(","):
            s = part.strip()
            if s:
                out.append(s)
    return tuple(out)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.design.source_gate",
        description="Audit design CSV/TSV tables, .loc files, and drafts for citations and banned terms.",
    )
    ap.add_argument("paths", nargs="+", type=Path, help="CSV/TSV, .loc, .txt/.md files or directories")
    ap.add_argument("--required-cols", action="append", default=[], help="required column names (comma or repeat)")
    ap.add_argument("--source-col", default="source", help="column containing source citation (default: source)")
    ap.add_argument("--no-source-check", action="store_true", help="do not require non-empty source citations")
    ap.add_argument("--id-col", help="optional column whose values must be non-empty and unique per file")
    ap.add_argument("--status-col", help="optional status column (rows matching --pending-status waive source)")
    ap.add_argument(
        "--pending-status",
        action="append",
        default=[],
        help="status value marking unverified/parked rows (default: to_verify)",
    )
    ap.add_argument("--fail-on-pending", action="store_true", help="fail if any row has a pending status")
    ap.add_argument("--ban-list", action="append", default=[], type=Path, help="banned-term list file (repeatable)")
    ap.add_argument("--scan-cols", action="append", default=[], help="CSV columns to scan for banned terms")
    ap.add_argument("--scan-source-col", action="store_true", help="also scan --source-col for banned terms")
    ap.add_argument("--case-sensitive", action="store_true", help="case-sensitive banned-term matching")
    ap.add_argument("--json", action="store_true", help="emit JSON report")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    pending = _split_csv_arg(args.pending_status) or ("to_verify",)
    opts = SourceGateOptions(
        required_cols=_split_csv_arg(args.required_cols),
        source_col=None if args.no_source_check else args.source_col,
        id_col=args.id_col,
        status_col=args.status_col,
        pending_statuses=pending,
        fail_on_pending=args.fail_on_pending,
        ban_lists=tuple(args.ban_list),
        scan_cols=_split_csv_arg(args.scan_cols),
        scan_source_col=args.scan_source_col,
        case_sensitive=args.case_sensitive,
    )
    try:
        res = audit_sources(args.paths, opts)
    except (OSError, ValueError) as exc:
        print(f"source_gate: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_report(res))
    return 0 if res.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

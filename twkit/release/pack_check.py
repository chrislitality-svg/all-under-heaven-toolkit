"""Shipset gate for Total War packs: coherence, pack type, and cross-pack path collisions.

Checks Handbook Chapters 04 and 06 rules:
  1. Every pack opens cleanly as PFH4/PFH5 and passes ``coherent`` (payload matches file size).
  2. Optional ``--require-type`` ensures every pack carries the expected type (e.g. ``movie``).
  3. "One path, one pack": flags internal paths defined in more than one pack (case- and
     slash-insensitive), with optional ``--allow-identical`` and ``--allow-dup GLOB`` overrides.
  4. Zero packs matched fails ("a gate that checked nothing must not pass").

Exit status: 0 PASS, 1 FAIL, 2 bad arguments or unreadable input.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import sys
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from twkit.pack import PACK_TYPE_IDS, Pack, norm_path


@dataclass
class PackCheckOptions:
    require_type: str | None = None
    allow_identical: bool = False
    allow_dup_globs: tuple[str, ...] = ()
    recursive: bool = False
    glob: str = "*.pack"


@dataclass
class PackSummary:
    path: str
    version: str
    pack_type: str
    file_count: int
    coherent: bool


@dataclass
class PathConflict:
    norm_path: str
    packs: list[str]
    distinct_hashes: int
    note: str = ""


@dataclass
class PackCheckResult:
    packs: list[PackSummary] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)
    incoherent: list[str] = field(default_factory=list)
    wrong_type: list[tuple[str, str]] = field(default_factory=list)
    conflicts: list[PathConflict] = field(default_factory=list)
    identical_duplicates: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return (
            not self.errors
            and not self.unreadable
            and not self.incoherent
            and not self.wrong_type
            and not self.conflicts
            and len(self.packs) > 0
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "packs": [
                {
                    "path": p.path,
                    "version": p.version,
                    "pack_type": p.pack_type,
                    "file_count": p.file_count,
                    "coherent": p.coherent,
                }
                for p in self.packs
            ],
            "unreadable": [{"path": p, "error": err} for p, err in self.unreadable],
            "incoherent": self.incoherent,
            "wrong_type": [{"path": p, "pack_type": t} for p, t in self.wrong_type],
            "conflicts": [
                {
                    "path": c.norm_path,
                    "packs": c.packs,
                    "distinct_hashes": c.distinct_hashes,
                    "note": c.note,
                }
                for c in self.conflicts
            ],
            "identical_duplicates": self.identical_duplicates,
            "errors": self.errors,
        }


def collect_packs(
    paths: Sequence[str | Path],
    *,
    glob: str = "*.pack",
    recursive: bool = False,
) -> list[Path]:
    """Expand pack files and directories in deterministic sorted order."""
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
            iterator = p.rglob(glob) if recursive else p.glob(glob)
            for item in sorted(iterator):
                if item.is_file():
                    rp = item.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        out.append(item)
        else:
            raise FileNotFoundError(f"path not found: {p}")
    return out


def _is_allowlisted(path: str, globs: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pat.lower()) for pat in globs)


def check_pack_set(paths: Sequence[str | Path], opts: PackCheckOptions) -> PackCheckResult:
    """Check a set of pack files for validity, type, coherence, and cross-pack collisions."""
    res = PackCheckResult()
    if opts.require_type and opts.require_type not in PACK_TYPE_IDS:
        raise ValueError(f"unknown pack type {opts.require_type!r}; choose from {sorted(PACK_TYPE_IDS)}")

    pack_paths = collect_packs(paths, glob=opts.glob, recursive=opts.recursive)
    if not pack_paths:
        res.errors.append("no packs matched (a gate that checked nothing must not pass)")
        return res

    # norm_path -> list[(pack_label, pack_path, entry)]
    index: dict[str, list[tuple[str, Path, object]]] = defaultdict(list)

    for pack_path in pack_paths:
        try:
            with Pack(pack_path) as pk:
                res.packs.append(
                    PackSummary(
                        path=str(pack_path),
                        version=pk.version,
                        pack_type=pk.pack_type_name,
                        file_count=pk.file_count,
                        coherent=pk.coherent,
                    )
                )
                if not pk.coherent:
                    res.incoherent.append(str(pack_path))
                if opts.require_type and pk.pack_type_name != opts.require_type:
                    res.wrong_type.append((str(pack_path), pk.pack_type_name))
                for entry in pk.entries:
                    index[norm_path(entry.name)].append((str(pack_path), pack_path, entry))
        except (OSError, ValueError, EOFError, AssertionError) as exc:
            res.unreadable.append((str(pack_path), str(exc)))

    for npath in sorted(index):
        owners = index[npath]
        if len(owners) < 2 or _is_allowlisted(npath, opts.allow_dup_globs):
            continue
        pack_labels = [o[0] for o in owners]
        if not opts.allow_identical:
            res.conflicts.append(PathConflict(norm_path=npath, packs=pack_labels, distinct_hashes=0))
            continue

        hashes: set[str] = set()
        compressed_note = ""
        for _label, ppath, entry in owners:
            try:
                with Pack(ppath) as pk:
                    data = pk.read(entry)  # type: ignore[arg-type]
                hashes.add(hashlib.sha256(data).hexdigest())
            except NotImplementedError as exc:
                compressed_note = str(exc)
                break
        if compressed_note:
            res.conflicts.append(
                PathConflict(
                    norm_path=npath,
                    packs=pack_labels,
                    distinct_hashes=0,
                    note=compressed_note,
                )
            )
        elif len(hashes) > 1:
            res.conflicts.append(PathConflict(norm_path=npath, packs=pack_labels, distinct_hashes=len(hashes)))
        else:
            res.identical_duplicates.append(npath)

    return res


def format_report(res: PackCheckResult) -> str:
    lines = [
        f"packs={len(res.packs)} unreadable={len(res.unreadable)} incoherent={len(res.incoherent)} "
        f"wrong_type={len(res.wrong_type)} conflicts={len(res.conflicts)} "
        f"identical_duplicates={len(res.identical_duplicates)}"
    ]
    for p, err in res.unreadable:
        lines.append(f"  [unreadable] {p}: {err}")
    for p in res.incoherent:
        lines.append(f"  [incoherent] {p}")
    for p, ptype in res.wrong_type:
        lines.append(f"  [wrong_type] {p}: got {ptype}")
    for c in res.conflicts[:50]:
        extra = f" ({c.note})" if c.note else ""
        lines.append(f"  [duplicate] {c.norm_path} in {', '.join(Path(x).name for x in c.packs)}{extra}")
    if len(res.conflicts) > 50:
        lines.append(f"  ... and {len(res.conflicts) - 50} more duplicates")
    for err in res.errors:
        lines.append(f"  [error] {err}")
    lines.append("PACK_CHECK " + ("PASS" if res.passed else "FAIL"))
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.release.pack_check",
        description="Verify pack coherence, pack type, and absence of cross-pack duplicate paths.",
    )
    ap.add_argument("paths", nargs="+", type=Path, help=".pack files or directories containing packs")
    ap.add_argument(
        "--require-type",
        choices=sorted(PACK_TYPE_IDS),
        help="require every pack to have this type (e.g. movie)",
    )
    ap.add_argument(
        "--allow-identical",
        action="store_true",
        help="allow duplicate paths across packs when payloads are byte-identical",
    )
    ap.add_argument(
        "--allow-dup",
        action="append",
        default=[],
        help="glob of normalized paths allowed to appear in multiple packs (repeatable)",
    )
    ap.add_argument("--glob", default="*.pack", help="glob when scanning directories (default: *.pack)")
    ap.add_argument("--recursive", action="store_true", help="recurse into directories")
    ap.add_argument("--json", action="store_true", help="emit JSON report")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    opts = PackCheckOptions(
        require_type=args.require_type,
        allow_identical=args.allow_identical,
        allow_dup_globs=tuple(args.allow_dup),
        recursive=args.recursive,
        glob=args.glob,
    )
    try:
        res = check_pack_set(args.paths, opts)
    except (OSError, ValueError) as exc:
        print(f"pack_check: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(format_report(res))
    return 0 if res.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())

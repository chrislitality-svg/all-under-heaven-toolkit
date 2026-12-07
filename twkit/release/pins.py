"""Create and verify SHA256SUMS manifests for pinned build inputs and release artifacts.

Implements Handbook Chapters 06 and 08 rules:
  1. Pin every input and release file by SHA256 in deterministic sorted POSIX path order.
  2. Refuse empty manifests ("a gate that checked nothing must not pass").
  3. Optional ``--strict-extra DIR`` refuses any unpinned extra file in a release/staging folder.

Exit status: 0 PASS, 1 FAIL, 2 bad arguments or unreadable input.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

_LINE_RE = re.compile(r"^([0-9a-fA-F]{64})\s{2}(.+)$")


@dataclass
class PinVerifyResult:
    manifest: str
    root_dir: str
    expected: int = 0
    verified: int = 0
    missing: list[str] = field(default_factory=list)
    mismatched: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.errors and self.expected > 0 and not self.missing and not self.mismatched and not self.extra

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "manifest": self.manifest,
            "root_dir": self.root_dir,
            "expected": self.expected,
            "verified": self.verified,
            "missing": self.missing,
            "mismatched": self.mismatched,
            "extra": self.extra,
            "errors": self.errors,
        }


def sha256_file(path: str | Path) -> str:
    """Compute hex SHA256 digest of ``path`` using 1 MiB streaming reads."""
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def create_manifest(
    targets: Sequence[str | Path],
    *,
    base_dir: str | Path | None = None,
) -> list[tuple[str, str]]:
    """Return sorted ``(sha256, posix_relpath)`` pairs for all files under ``targets``."""
    base = Path(base_dir).resolve() if base_dir is not None else Path.cwd().resolve()
    files: dict[str, Path] = {}
    for raw in targets:
        p = Path(raw)
        if p.is_file():
            rp = p.resolve()
            rel = rp.relative_to(base).as_posix()
            files[rel] = rp
        elif p.is_dir():
            for item in sorted(p.rglob("*")):
                if item.is_file():
                    rp = item.resolve()
                    rel = rp.relative_to(base).as_posix()
                    files[rel] = rp
        else:
            raise FileNotFoundError(f"target not found: {p}")

    if not files:
        raise ValueError("no files matched for manifest creation")

    return [(sha256_file(files[rel]), rel) for rel in sorted(files)]


def write_manifest(out_path: str | Path, entries: Sequence[tuple[str, str]]) -> Path:
    """Write a ``SHA256SUMS`` file atomically with LF line endings."""
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{digest}  {rel}\n" for digest, rel in entries)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(body)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def parse_manifest(text: str) -> list[tuple[str, str]]:
    """Parse ``<sha256>  <relpath>`` lines, ignoring blank lines and ``#`` comments."""
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _LINE_RE.match(line)
        if not m:
            raise ValueError(f"malformed manifest line {lineno}: {line!r}")
        digest, rel = m.group(1).lower(), m.group(2).replace("\\", "/")
        if rel in seen:
            raise ValueError(f"duplicate manifest path at line {lineno}: {rel}")
        seen.add(rel)
        entries.append((digest, rel))
    return entries


def verify_manifest(
    manifest_path: str | Path,
    *,
    root_dir: str | Path | None = None,
    strict_extra_dir: str | Path | None = None,
    ignore_globs: Sequence[str] = (),
) -> PinVerifyResult:
    """Verify all files listed in ``manifest_path`` and optionally reject extra files."""
    mpath = Path(manifest_path)
    root = Path(root_dir).resolve() if root_dir is not None else mpath.resolve().parent
    res = PinVerifyResult(manifest=str(mpath), root_dir=str(root))

    entries = parse_manifest(mpath.read_text(encoding="utf-8"))
    if not entries:
        res.errors.append("empty manifest (a gate that checked nothing must not pass)")
        return res

    res.expected = len(entries)
    pinned_resolved: set[Path] = set()
    for digest, rel in entries:
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            res.errors.append(f"manifest path escapes root: {rel}")
            continue
        pinned_resolved.add(target)
        if not target.is_file():
            res.missing.append(rel)
            continue
        actual = sha256_file(target)
        if actual != digest:
            res.mismatched.append(rel)
        else:
            res.verified += 1

    if strict_extra_dir is not None:
        extra_root = Path(strict_extra_dir).resolve()
        mresolved = mpath.resolve()
        if not extra_root.is_dir():
            res.errors.append(f"strict-extra directory not found: {strict_extra_dir}")
        else:
            for item in sorted(extra_root.rglob("*")):
                if not item.is_file():
                    continue
                ritem = item.resolve()
                if ritem == mresolved or ritem in pinned_resolved:
                    continue
                rel = ritem.relative_to(extra_root).as_posix()
                if any(fnmatch.fnmatchcase(rel, pat) for pat in ignore_globs):
                    continue
                res.extra.append(rel)

    return res


def format_verify_report(res: PinVerifyResult) -> str:
    lines = [
        f"expected={res.expected} verified={res.verified} "
        f"missing={len(res.missing)} mismatched={len(res.mismatched)} extra={len(res.extra)}"
    ]
    for p in res.missing:
        lines.append(f"  [missing] {p}")
    for p in res.mismatched:
        lines.append(f"  [mismatch] {p}")
    for p in res.extra:
        lines.append(f"  [extra] {p}")
    for err in res.errors:
        lines.append(f"  [error] {err}")
    lines.append("PINS " + ("PASS" if res.passed else "FAIL"))
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.release.pins",
        description="Create and verify SHA256SUMS manifests for inputs and releases.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="create a SHA256SUMS manifest from files or directories")
    p_create.add_argument("targets", nargs="+", type=Path)
    p_create.add_argument("-o", "--out", type=Path, required=True, help="output manifest path")
    p_create.add_argument("--base-dir", type=Path, help="base directory for relative paths (default: cwd)")

    p_verify = sub.add_parser("verify", help="verify files against a SHA256SUMS manifest")
    p_verify.add_argument("manifest", type=Path)
    p_verify.add_argument("--root", type=Path, help="root directory for relative paths (default: manifest dir)")
    p_verify.add_argument("--strict-extra", type=Path, help="fail if unpinned files exist under this directory")
    p_verify.add_argument("--ignore", action="append", default=[], help="glob ignored by --strict-extra")
    p_verify.add_argument("--json", action="store_true", help="emit JSON report")
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.cmd == "create":
            entries = create_manifest(args.targets, base_dir=args.base_dir)
            out = write_manifest(args.out, entries)
            print(f"PINS_CREATED {len(entries)} {out}")
            return 0
        if args.cmd == "verify":
            res = verify_manifest(
                args.manifest,
                root_dir=args.root,
                strict_extra_dir=args.strict_extra,
                ignore_globs=tuple(args.ignore),
            )
            if args.json:
                print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
            else:
                print(format_verify_report(res))
            return 0 if res.passed else 1
    except (OSError, ValueError) as exc:
        print(f"pins: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

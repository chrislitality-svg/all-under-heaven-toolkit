"""Total War PFH4 and PFH5 pack reader, writer, and diff helper.

Supports standard unencrypted PFH4 (Rome II / ATTILA / Thrones of Britannia) and PFH5
(Warhammer II / III, Three Kingdoms, Troy, Pharaoh) packs using only the Python standard
library. Encrypted packs and compressed PFH5 payloads are detected safely: index metadata
of compressed PFH5 packs can still be inspected, while reading compressed entry payloads
raises ``NotImplementedError``.

Layout (28-byte header, little-endian)::

    magic (4B: b'PFH4' or b'PFH5')
    bitmask (u32)          -- low 4 bits: pack type; 0x40: per-entry timestamps
    packs_count (u32)      -- dependency pack list count
    packs_index_size (u32) -- byte length of null-terminated dependency names
    file_count (u32)       -- number of entries in the file index
    index_size (u32)       -- byte length of the file index
    timestamp (u32)        -- pack header timestamp

Followed by:
  1. ``packs_index_size`` bytes: ``packs_count`` null-terminated latin1 pack names
  2. ``index_size`` bytes: ``file_count`` entries of:
     - ``size (u32)``
     - ``timestamp (u32)`` if ``bitmask & 0x40``
     - ``compressed (u8)`` if magic is ``PFH5``
     - ``path (null-terminated latin1)``
  3. Payload bytes concatenated in index order.
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HEADER_SIZE = 28
TS_FLAG = 0x40
ENCRYPTED_INDEX_FLAG = 0x10
ENCRYPTED_DATA_FLAG = 0x80
SUPPORTED_VERSIONS = ("PFH4", "PFH5")

PACK_TYPES: dict[int, str] = {
    0: "boot",
    1: "release",
    2: "patch",
    3: "mod",
    4: "movie",
}
PACK_TYPE_IDS: dict[str, int] = {name: code for code, name in PACK_TYPES.items()}


def norm_path(name: str) -> str:
    """Normalize a pack entry path for case- and slash-insensitive comparison."""
    return name.replace("\\", "/").lower()


@dataclass(frozen=True)
class PackEntry:
    """Metadata for a single entry inside a PFH4 or PFH5 pack."""

    name: str
    size: int
    offset: int
    ts: int = 0
    compressed: bool = False


@dataclass(frozen=True)
class PackDiff:
    """Difference summary between two packs compared by normalized path and payload bytes."""

    added: list[str]
    removed: list[str]
    changed: list[str]
    unchanged: list[str]


def _read_cstr(buf: bytes, pos: int, limit: int) -> tuple[str, int]:
    end = buf.find(b"\x00", pos, limit)
    if end < 0:
        raise EOFError("unterminated path in pack index")
    return buf[pos:end].decode("latin1"), end + 1


class Pack:
    """Reader for PFH4 and PFH5 Total War pack files."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self.fh = open(self.path, "rb")
        try:
            header = self.fh.read(HEADER_SIZE)
            if len(header) < HEADER_SIZE:
                raise ValueError(f"truncated pack header ({len(header)} bytes): {self.path}")
            magic = header[:4]
            if magic not in (b"PFH4", b"PFH5"):
                raise ValueError(f"not a PFH4/PFH5 pack: {magic!r}")
            self.version = magic.decode("ascii")
            (
                self.bitmask,
                self.packs_count,
                self.packs_index_size,
                self.file_count,
                self.index_size,
                self.ts,
            ) = struct.unpack("<6I", header[4:HEADER_SIZE])

            if self.bitmask & (ENCRYPTED_INDEX_FLAG | ENCRYPTED_DATA_FLAG):
                raise ValueError(f"encrypted pack is not supported (bitmask=0x{self.bitmask:x})")

            self.have_ts = bool(self.bitmask & TS_FLAG)
            self.dependencies: list[str] = []
            if self.packs_index_size:
                dep_buf = self.fh.read(self.packs_index_size)
                if len(dep_buf) != self.packs_index_size:
                    raise EOFError("truncated pack dependency index")
                dpos = 0
                for _ in range(self.packs_count):
                    dep, dpos = _read_cstr(dep_buf, dpos, len(dep_buf))
                    self.dependencies.append(dep)
                if dpos != self.packs_index_size:
                    raise ValueError(f"dependency index ended at {dpos}, expected {self.packs_index_size}")
            elif self.packs_count:
                raise ValueError("packs_count > 0 with packs_index_size == 0")

            idx_buf = self.fh.read(self.index_size)
            if len(idx_buf) != self.index_size:
                raise EOFError("truncated pack file index")

            self.entries: list[PackEntry] = []
            self._by_norm: dict[str, PackEntry] = {}
            pos = 0
            is_pfh5 = self.version == "PFH5"
            for _ in range(self.file_count):
                if self.have_ts:
                    if pos + 8 > len(idx_buf):
                        raise EOFError("truncated entry header in index")
                    size, ts = struct.unpack_from("<2I", idx_buf, pos)
                    pos += 8
                else:
                    if pos + 4 > len(idx_buf):
                        raise EOFError("truncated entry header in index")
                    (size,) = struct.unpack_from("<I", idx_buf, pos)
                    ts = 0
                    pos += 4

                if is_pfh5:
                    if pos + 1 > len(idx_buf):
                        raise EOFError("truncated PFH5 compression flag in index")
                    compressed = bool(idx_buf[pos])
                    pos += 1
                else:
                    compressed = False

                name, pos = _read_cstr(idx_buf, pos, len(idx_buf))
                key = norm_path(name)
                if key in self._by_norm:
                    raise ValueError(f"duplicate path in index: {name}")
                entry = PackEntry(name=name, size=size, offset=0, ts=ts, compressed=compressed)
                self._by_norm[key] = entry
                self.entries.append(entry)

            if pos != self.index_size:
                raise ValueError(f"index ended at {pos}, expected {self.index_size}")

            self.index_end = self.fh.tell()
            expected_start = HEADER_SIZE + self.packs_index_size + self.index_size
            if self.index_end != expected_start:
                raise AssertionError(f"index ends at {self.index_end}, expected {expected_start}")

            off = self.index_end
            resolved: list[PackEntry] = []
            for entry in self.entries:
                bound = PackEntry(
                    name=entry.name,
                    size=entry.size,
                    offset=off,
                    ts=entry.ts,
                    compressed=entry.compressed,
                )
                self._by_norm[norm_path(bound.name)] = bound
                resolved.append(bound)
                off += bound.size
            self.entries = resolved
            self.payload_end = off
            self.filesize = os.path.getsize(self.path)
            self.coherent = self.payload_end == self.filesize
        except Exception:
            self.fh.close()
            raise

    def __enter__(self) -> Pack:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not self.fh.closed:
            self.fh.close()

    @property
    def pack_type(self) -> int:
        return self.bitmask & 0xF

    @property
    def pack_type_name(self) -> str:
        return PACK_TYPES.get(self.pack_type, "unknown")

    def read(self, entry: PackEntry | str) -> bytes:
        """Read raw payload bytes for ``entry`` (a ``PackEntry`` or internal path)."""
        if isinstance(entry, str):
            found = self.get(entry)
            if found is None:
                raise KeyError(f"entry not found in pack: {entry}")
            entry = found
        if entry.compressed:
            raise NotImplementedError(f"compressed PFH5 entry cannot be read without decompression: {entry.name}")
        self.fh.seek(entry.offset)
        data = self.fh.read(entry.size)
        if len(data) != entry.size:
            raise EOFError(f"truncated payload for {entry.name}: got {len(data)} of {entry.size} bytes")
        return data

    def get(self, name: str) -> PackEntry | None:
        """Look up an entry by path (case- and slash-insensitive)."""
        return self._by_norm.get(norm_path(name))

    def search(self, needle: str) -> list[PackEntry]:
        """Return entries whose normalized path contains ``needle``."""
        key = norm_path(needle)
        return [e for e in self.entries if key in norm_path(e.name)]


def build_pack(
    out_path: str | Path,
    entries: Sequence[tuple[Any, ...]],
    *,
    bitmask: int = 4,
    timestamp: int = 0,
    version: str = "PFH4",
    dependencies: Sequence[str] = (),
    sort_entries: bool = False,
    reject_duplicates: bool = True,
    atomic: bool = True,
) -> Path:
    """Write a PFH4 or PFH5 pack file from ``(path, data[, ts[, compressed]])`` tuples.

    Paths are normalized to backslashes in the pack index. When ``atomic`` is True
    (default), output is written to a sibling temporary file and atomically renamed.
    """
    ver = version.upper()
    if ver not in SUPPORTED_VERSIONS:
        raise ValueError(f"unsupported pack version {version!r}; expected PFH4 or PFH5")
    if bitmask & (ENCRYPTED_INDEX_FLAG | ENCRYPTED_DATA_FLAG):
        raise ValueError("building encrypted packs is not supported")

    items = list(entries)
    if sort_entries:
        items.sort(key=lambda item: item[0].replace("/", "\\").lower())

    have_ts = bool(bitmask & TS_FLAG)
    is_pfh5 = ver == "PFH5"
    seen: set[str] = set()

    dep_index = bytearray()
    for dep in dependencies:
        dep_index += dep.encode("latin1") + b"\x00"

    index = bytearray()
    payload = bytearray()
    for ent in items:
        if len(ent) < 2 or len(ent) > 4:
            raise ValueError(f"entry tuple must have 2 to 4 elements, got {len(ent)}")
        raw_path, data = ent[0], ent[1]
        ts = int(ent[2]) if len(ent) >= 3 else 0
        compressed = bool(ent[3]) if len(ent) >= 4 else False
        if compressed and not is_pfh5:
            raise ValueError("per-entry compression flag is only valid in PFH5 packs")

        stored_path = str(raw_path).replace("/", "\\")
        key = norm_path(stored_path)
        if reject_duplicates and key in seen:
            raise ValueError(f"duplicate path in pack build: {raw_path}")
        seen.add(key)

        index += struct.pack("<I", len(data))
        if have_ts:
            index += struct.pack("<I", ts)
        if is_pfh5:
            index += struct.pack("<B", 1 if compressed else 0)
        index += stored_path.encode("latin1") + b"\x00"
        payload += data

    header = ver.encode("ascii") + struct.pack(
        "<6I",
        bitmask,
        len(dependencies),
        len(dep_index),
        len(items),
        len(index),
        timestamp,
    )

    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not atomic:
        with dest.open("wb") as fh:
            fh.write(header)
            fh.write(dep_index)
            fh.write(index)
            fh.write(payload)
        return dest

    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(header)
            fh.write(dep_index)
            fh.write(index)
            fh.write(payload)
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return dest


def diff_packs(base_path: str | Path, out_path: str | Path) -> PackDiff:
    """Compare two packs by normalized path and payload bytes."""
    with Pack(base_path) as base, Pack(out_path) as out:
        a = {norm_path(e.name): e for e in base.entries}
        b = {norm_path(e.name): e for e in out.entries}
        added = [b[k].name for k in sorted(set(b) - set(a))]
        removed = [a[k].name for k in sorted(set(a) - set(b))]
        changed: list[str] = []
        unchanged: list[str] = []
        for k in sorted(set(a) & set(b)):
            ea, eb = a[k], b[k]
            if ea.size != eb.size or ea.compressed != eb.compressed:
                changed.append(eb.name)
            elif ea.compressed and eb.compressed:
                unchanged.append(eb.name)
            elif base.read(ea) != out.read(eb):
                changed.append(eb.name)
            else:
                unchanged.append(eb.name)
        return PackDiff(added=added, removed=removed, changed=changed, unchanged=unchanged)


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m twkit.pack",
        description="Inspect or diff Total War PFH4/PFH5 packs.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_info = sub.add_parser("info", help="show pack header, type, coherence, and dependency summary")
    p_info.add_argument("pack", type=Path)

    p_ls = sub.add_parser("ls", help="list pack entries (optionally filtered by substring)")
    p_ls.add_argument("pack", type=Path)
    p_ls.add_argument("needle", nargs="?", default="")

    p_diff = sub.add_parser("diff", help="compare two packs by normalized path and payload")
    p_diff.add_argument("base", type=Path)
    p_diff.add_argument("out", type=Path)
    return ap.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.cmd == "info":
            with Pack(args.pack) as pk:
                print(
                    f"{Path(pk.path).name}: {pk.version} type={pk.pack_type_name} "
                    f"(bitmask=0x{pk.bitmask:x}) files={pk.file_count} "
                    f"deps={len(pk.dependencies)} coherent={pk.coherent}"
                )
                for dep in pk.dependencies:
                    print(f"  DEP {dep}")
            return 0
        if args.cmd == "ls":
            with Pack(args.pack) as pk:
                items = pk.search(args.needle) if args.needle else pk.entries
                for entry in items:
                    flag = " [compressed]" if entry.compressed else ""
                    print(f"{entry.size:>10}  {entry.name}{flag}")
            return 0
        if args.cmd == "diff":
            d = diff_packs(args.base, args.out)
            print(
                f"added={len(d.added)} removed={len(d.removed)} changed={len(d.changed)} unchanged={len(d.unchanged)}"
            )
            for name in d.added:
                print(f"  + {name}")
            for name in d.removed:
                print(f"  - {name}")
            for name in d.changed:
                print(f"  ~ {name}")
            return 0
    except (OSError, ValueError, EOFError, NotImplementedError) as exc:
        print(f"pack: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

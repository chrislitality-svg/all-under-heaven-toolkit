#!/usr/bin/env python3
"""Total War PFH4 pack reader/writer (Attila / Rome II) — layout verified against
Attila retail packs (boot.pack, data.pack).

  header   : 'PFH4' | bitmask u32 | unk_a u32 | unk_b u32 | file_count u32
             | index_size u32 | timestamp u32                       (28 bytes)
  entry    : size u32 | [timestamp u32 if bitmask & 0x40] | path cstr
  payload  : file bodies, concatenated in index order, starting at 28 + index_size

Verified: sum(sizes) == filesize - (28 + index_size) for both packs tested.
"""
import struct, sys, os

TS_FLAG = 0x40


class Pack:
    def __init__(self, path):
        self.path = path
        self.fh = open(path, 'rb')
        h = self.fh.read(28)
        if h[:4] != b'PFH4':
            raise ValueError(f'not a PFH4 pack: {h[:4]!r}')
        self.bitmask, self.unk_a, self.unk_b, self.file_count, self.index_size, self.ts = \
            struct.unpack('<6I', h[4:28])
        self.have_ts = bool(self.bitmask & TS_FLAG)
        self.entries = []
        names_seen = set()
        for _ in range(self.file_count):
            if self.have_ts:
                size, ts = struct.unpack('<2I', self.fh.read(8))
            else:
                size, = struct.unpack('<I', self.fh.read(4))
                ts = 0
            name = self._cstr()
            if name in names_seen:
                raise ValueError(f'duplicate path in index: {name}')
            names_seen.add(name)
            self.entries.append({'name': name, 'size': size, 'ts': ts})
        self.index_end = self.fh.tell()
        assert self.index_end == 28 + self.index_size, \
            f'index ends at {self.index_end}, expected {28 + self.index_size}'
        off = self.index_end
        for e in self.entries:
            e['offset'] = off
            off += e['size']
        self.payload_end = off
        self.filesize = os.path.getsize(path)
        self.coherent = (off == self.filesize)

    def _cstr(self):
        out = bytearray()
        while True:
            c = self.fh.read(1)
            if not c:
                raise EOFError('unterminated path')
            if c == b'\0':
                return out.decode('latin1')
            out += c

    def read(self, e):
        self.fh.seek(e['offset'])
        return self.fh.read(e['size'])

    def get(self, name):
        n = name.lower().replace('/', '\\')
        for e in self.entries:
            if e['name'].lower() == n:
                return e
        return None

    def search(self, needle):
        n = needle.lower()
        return [e for e in self.entries if n in e['name'].lower()]


def dump_index(path, out):
    p = Pack(path)
    with open(out, 'w') as f:
        f.write(f'# {path}\n# files={p.file_count} coherent={p.coherent}\n')
        for e in p.entries:
            f.write(f"{e['size']}\t{e['offset']}\t{e['name']}\n")
    print(f'{os.path.basename(path)}: {p.file_count} files, coherent={p.coherent} -> {out}')
    return p


if __name__ == '__main__':
    if sys.argv[1] == '--dump':
        dump_index(sys.argv[2], sys.argv[3])
    else:
        p = Pack(sys.argv[1])
        print(f"{os.path.basename(p.path)}: bitmask=0x{p.bitmask:x} files={p.file_count} "
              f"coherent={p.coherent}")
        for e in (p.search(sys.argv[2]) if len(sys.argv) > 2 else p.entries[:40]):
            print(f"  {e['size']:>10}  {e['name']}")


def build_pack(out_path, entries, bitmask=4, timestamp=0):
    """entries: list of (pack_path, data) or (pack_path, data, per_entry_ts).

    bitmask & 0x40 -> store a per-entry timestamp (Attila retail packs do).
    Round-trips byte-exactly against Attila retail packs.
    bitmask & 0xF is the pack type: 0 boot, 1 release, 2 patch, 3 mod, 4 movie. 11-25: our mods channel loads only type 4 (movie);
    a type-0 zz_xiyu stage pack hung the game before the main menu. So the default is 4, and any zz_xiyu*.pack is written as
    type 4 whatever the caller passed (other flag bits kept), with a warning on stderr. Packs with other names keep the given type.
    """
    if os.path.basename(str(out_path)).lower().startswith('zz_xiyu') and (bitmask & 0xF) != 4:
        import sys as _sys
        print(f'pack.py: {os.path.basename(str(out_path))} asked for type {bitmask & 0xF} (bitmask 0x{bitmask:x}); written as type 4 (movie), the only type our mods channel loads', file=_sys.stderr)
        bitmask = (bitmask & ~0xF) | 4
    have_ts = bool(bitmask & TS_FLAG)
    index = bytearray()
    payload = bytearray()
    for ent in entries:
        path, data = ent[0], ent[1]
        ts = ent[2] if len(ent) > 2 else 0
        index += struct.pack('<I', len(data))
        if have_ts:
            index += struct.pack('<I', ts)
        index += path.replace('/', '\\').encode('latin1') + b'\0'
        payload += data
    hdr = b'PFH4' + struct.pack('<5I', bitmask, 0, 0, len(entries), len(index))
    hdr += struct.pack('<I', timestamp)
    with open(out_path, 'wb') as f:
        f.write(hdr)
        f.write(bytes(index))
        f.write(bytes(payload))
    return out_path

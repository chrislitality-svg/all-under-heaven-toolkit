"""CAAB (0xABCA) ESF tree parser, ported from RPFM 5.3.2 rpfm_lib/src/files/esf/utils.rs::read_node."""
import struct, sys

def cauleb(b, o):
    v = 0
    x = b[o]; o += 1
    while x & 0x80:
        v = (v << 7) | (x & 0x7f); x = b[o]; o += 1
    return (v << 7) | (x & 0x7f), o

FIX = {0x01: ('<?', 1), 0x02: ('<b', 1), 0x03: ('<h', 2), 0x04: ('<i', 4), 0x05: ('<q', 8), 0x06: ('<B', 1),
       0x07: ('<H', 2), 0x08: ('<I', 4), 0x09: ('<Q', 8), 0x0a: ('<f', 4), 0x0b: ('<d', 8), 0x0c: ('<2f', 8),
       0x0d: ('<3f', 12), 0x10: ('<h', 2), 0x16: ('<B', 1), 0x17: ('<H', 2), 0x1a: ('<b', 1), 0x1b: ('<h', 2),
       0x21: ('<I', 4), 0x23: ('<B', 1), 0x24: ('<H', 2), 0x25: ('<I', 4)}
CONST = {0x12: True, 0x13: False, 0x14: 0, 0x15: 1, 0x19: 0, 0x1d: 0.0}
ARR = {0x41: ('?', 1), 0x42: ('b', 1), 0x43: ('h', 2), 0x44: ('i', 4), 0x45: ('q', 8), 0x46: ('B', 1), 0x47: ('H', 2),
       0x48: ('I', 4), 0x49: ('Q', 8), 0x4a: ('f', 4), 0x4b: ('d', 8), 0x4c: ('2f', 8), 0x4d: ('3f', 12),
       0x50: ('h', 2), 0x56: ('B', 1), 0x57: ('H', 2), 0x5a: ('b', 1), 0x5b: ('h', 2)}

class ESF:
    def __init__(self, path=None, data=None):
        b = self.b = data if data is not None else open(path, 'rb').read()
        self.magic, self.unk, self.date, off = struct.unpack_from('<IIII', b, 0)
        o = off
        n = struct.unpack_from('<H', b, o)[0]; o += 2; self.names = []
        for _ in range(n):
            L = struct.unpack_from('<H', b, o)[0]; o += 2; self.names.append(b[o:o + L].decode('latin1')); o += L
        self.u16 = {}
        nu = struct.unpack_from('<I', b, o)[0]; o += 4
        for _ in range(nu):
            L = struct.unpack_from('<H', b, o)[0]; o += 2; s = b[o:o + 2 * L].decode('utf-16-le'); o += 2 * L
            self.u16[struct.unpack_from('<I', b, o)[0]] = s; o += 4
        na = struct.unpack_from('<I', b, o)[0]; o += 4; self.u8 = {}
        for _ in range(na):
            L = struct.unpack_from('<H', b, o)[0]; o += 2; s = b[o:o + L].decode('utf-8', 'replace'); o += L
            self.u8[struct.unpack_from('<I', b, o)[0]] = s; o += 4
        self.tail = len(b) - o
        self.root, end = self.node(16, True)
        self.nodes_end_ok = (end == off)

    def node(self, o, root=False):
        b = self.b; t = b[o]; o += 1
        if t & 0x80:
            if (t & 0x20) or root:
                ni, ver = struct.unpack_from('<HB', b, o); o += 3
            else:
                ver = (t & 0x1e) >> 1; ni = ((t & 1) << 8) + b[o]; o += 1
            size, o = cauleb(b, o)
            nested = bool(t & 0x40)
            groups = 1
            if nested: groups, o = cauleb(b, o)
            fin = o + size; kids = []
            for _ in range(groups):
                if nested:
                    es, o = cauleb(b, o); fe = o + es
                else:
                    fe = fin
                lst = []
                while o < fe:
                    c, o = self.node(o); lst.append(c)
                assert o == fe, ('entry size', o, fe)
                kids.append(lst)
            assert o == fin, ('block size', o, fin)
            return ('R', self.names[ni], ver, nested, kids), o
        if t in CONST: return ('V', t, CONST[t]), o
        if t in FIX:
            f, n = FIX[t]; v = struct.unpack_from(f, b, o); return ('V', t, v if len(v) > 1 else v[0]), o + n
        if t in (0x18, 0x1c):
            v = int.from_bytes(b[o:o + 3], 'big', signed=(t == 0x1c)); return ('V', t, v), o + 3
        if t == 0x0e: return ('V', t, self.u16[struct.unpack_from('<I', b, o)[0]]), o + 4
        if t == 0x0f: return ('V', t, self.u8[struct.unpack_from('<I', b, o)[0]]), o + 4
        if 0x41 <= t <= 0x5d:
            size, o = cauleb(b, o); raw = b[o:o + size]; o2 = o + size
            if t in ARR:
                f, n = ARR[t]; vals = list(struct.iter_unpack('<' + f, raw))
                vals = [v if len(v) > 1 else v[0] for v in vals]
            elif t in (0x58, 0x5c):
                vals = [int.from_bytes(raw[i:i + 3], 'big', signed=(t == 0x5c)) for i in range(0, size, 3)]
            elif t == 0x4e:
                vals = [self.u16[x[0]] for x in struct.iter_unpack('<I', raw)]
            elif t == 0x4f:
                vals = [self.u8[x[0]] for x in struct.iter_unpack('<I', raw)]
            else:
                raise ValueError('array type %x' % t)
            return ('A', t, vals), o2
        raise ValueError('type %x at %d' % (t, o - 1))

def walk(n, path=''):
    """Yield (path, node) for every record."""
    if n[0] != 'R': return
    yield path + '/' + n[1], n
    for gi, g in enumerate(n[4]):
        cnt = {}
        for c in g:
            if c[0] == 'R':
                k = cnt.get(c[1], 0); cnt[c[1]] = k + 1
                yield from walk(c, f'{path}/{n[1]}[{gi}]')

if __name__ == '__main__':
    for p in sys.argv[1:]:
        e = ESF(p)
        print(p, hex(e.magic), 'date', e.date, 'names', len(e.names), 'utf16', len(e.u16), 'utf8', len(e.u8), 'tail', e.tail, 'nodes_end_ok', e.nodes_end_ok)

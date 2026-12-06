"""ESF v2 (CAAB) reader - verified against Creative Assembly Total War files."""
import struct

class Reader:
    def __init__(self, data, pos=0):
        self.d = data; self.p = pos
    def u8(self):  v = self.d[self.p]; self.p += 1; return v
    def u16(self): v = struct.unpack_from('<H', self.d, self.p)[0]; self.p += 2; return v
    def u32(self): v = struct.unpack_from('<I', self.d, self.p)[0]; self.p += 4; return v
    def i8(self):  v = struct.unpack_from('<b', self.d, self.p)[0]; self.p += 1; return v
    def i16(self): v = struct.unpack_from('<h', self.d, self.p)[0]; self.p += 2; return v
    def i32(self): v = struct.unpack_from('<i', self.d, self.p)[0]; self.p += 4; return v
    def i64(self): v = struct.unpack_from('<q', self.d, self.p)[0]; self.p += 8; return v
    def u64(self): v = struct.unpack_from('<Q', self.d, self.p)[0]; self.p += 8; return v
    def u24(self): v = self.d[self.p] | self.d[self.p+1] << 8 | self.d[self.p+2] << 16; self.p += 3; return v
    def f32(self): v = struct.unpack_from('<f', self.d, self.p)[0]; self.p += 4; return v
    def f64(self): v = struct.unpack_from('<d', self.d, self.p)[0]; self.p += 8; return v
    def take(self, n): v = self.d[self.p:self.p+n]; self.p += n; return v
    def str_u8(self):  n = self.u16(); return self.take(n).decode('utf-8', 'replace')
    def str_u16(self): n = self.u16(); return self.take(n*2).decode('utf-16-le', 'replace')
    def cauleb(self):
        # CA's LEB128: 7-bit groups, MOST significant group first, 0x80 = "more bytes follow"
        v = 0; b = self.u8()
        while b & 0x80:
            v = (v << 7) | (b & 0x7f); b = self.u8()
        return (v << 7) | (b & 0x7f)

class Node:
    __slots__ = ('type','name','version','flags','size','offset','value','children','groups')
    def __init__(self):
        for slot in self.__slots__:
            setattr(self, slot, None)
    def __repr__(self):
        return '<%s %r v%d>' % (self.type, self.name, self.version)

class ESF:
    def __init__(self, path):
        self.path = path
        d = self.data = open(path, 'rb').read()
        r = Reader(d)
        self.signature = r.take(4)
        self.unknown_1 = r.u32()
        self.creation_date = r.u32()
        self.record_names_offset = r.u32()
        self.nodes_offset = r.p
        # string tables, at record_names_offset .. EOF
        r.p = self.record_names_offset
        self.record_names = [r.str_u8() for _ in range(r.u16())]
        self.strings_utf16 = {}
        for _ in range(r.u32()):
            s = r.str_u16(); self.strings_utf16[r.u32()] = s
        self.strings_utf8 = {}
        for _ in range(r.u32()):
            s = r.str_u8(); self.strings_utf8[r.u32()] = s
        assert r.p == len(d), 'string table does not end at EOF'
        r.p = self.nodes_offset
        self.stat_padded = 0; self.stat_sizes = 0
        self.root = self.read_node(r, True)
        assert r.p == self.record_names_offset, 'nodes do not end at string table'

    def cauleb_spanned(self, r):
        start = r.p; v = 0; b = r.u8()
        while b & 0x80:
            v = (v << 7) | (b & 0x7f); b = r.u8()
        v = (v << 7) | (b & 0x7f)
        return v, start, r.p

    def read_node(self, r, is_root):
        n = Node(); n.offset = r.p
        t = r.u8()
        if t & 0x80:                                   # record node
            n.type = 'record'; n.flags = t
            if t & 0x20 or is_root:                    # non-optimized: u16 name index + u8 version
                name_index = r.u16(); n.version = r.u8()
            else:                                      # optimized: packed into type byte + 1 byte
                n.version = (t & 0x1E) >> 1
                name_index = ((t & 1) << 8) + r.u8()
            n.name = self.record_names[name_index]
            n.size, _, _ = self.cauleb_spanned(r)
            nested = bool(t & 0x40)
            if nested:
                gcount, _, _ = self.cauleb_spanned(r)
            else:
                gcount = 1
            end = r.p + n.size                          # size counts from AFTER the group count field
            n.groups = []
            for _ in range(gcount):
                if nested:
                    esize, _, _ = self.cauleb_spanned(r)
                    eend = r.p + esize
                else:
                    eend = end
                kids = []
                while r.p < eend:
                    kids.append(self.read_node(r, False))
                assert r.p == eend, ('entry overrun', r.p, eend)
                n.groups.append(kids)
            assert r.p == end, ('record overrun', n.name, r.p, end)
            n.children = [k for g in n.groups for k in g]
            return n
        # --- non-record node ---
        prim = {0x01:'bool',0x02:'i8',0x03:'i16',0x04:'i32',0x05:'i64',0x06:'u8',0x07:'u16',
                0x08:'u32',0x09:'u64',0x0a:'f32',0x0b:'f64',0x10:'angle'}
        if t in prim:
            n.type = prim[t]
            n.value = getattr(r, {'bool':'u8','angle':'i16'}.get(prim[t], prim[t]))()
            return n
        if t == 0x0c: n.type = 'coord2d'; n.value = (r.f32(), r.f32()); return n
        if t == 0x0d: n.type = 'coord3d'; n.value = (r.f32(), r.f32(), r.f32()); return n
        if t == 0x0e: n.type = 'utf16'; n.value = self.strings_utf16.get(r.u32()); return n
        if t == 0x0f: n.type = 'ascii'; n.value = self.strings_utf8.get(r.u32()); return n
        opt = {0x12:('bool',True),0x13:('bool',False),0x14:('u32',0),0x15:('u32',1),
               0x19:('i32',0),0x1d:('f32',0.0)}
        if t in opt: n.type, n.value = opt[t]; return n
        if t == 0x16: n.type = 'u32'; n.value = r.u8(); return n
        if t == 0x17: n.type = 'u32'; n.value = r.u16(); return n
        if t == 0x18: n.type = 'u32'; n.value = r.u24(); return n
        if t == 0x1a: n.type = 'i32'; n.value = r.i8(); return n
        if t == 0x1b: n.type = 'i32'; n.value = r.i16(); return n
        if t == 0x1c: n.type = 'i32'; n.value = r.u24(); return n
        if t in (0x21,0x25): n.type = 'unknown%02x' % t; n.value = r.u32(); return n
        if t == 0x24: n.type = 'unknown24'; n.value = r.u16(); return n
        if t == 0x23: n.type = 'unknown23'; n.value = r.u8(); return n
        arrays = {0x41:1,0x42:1,0x43:2,0x44:4,0x45:8,0x46:1,0x47:2,0x48:4,0x49:8,
                  0x4a:4,0x4b:8,0x4c:8,0x4d:12,0x4e:4,0x4f:4,0x50:2,
                  0x56:1,0x57:2,0x58:3,0x5a:1,0x5b:2,0x5c:3,0x52:1,0x53:1,0x54:1,0x55:1,0x59:1,0x5d:4}
        if t in arrays:
            n.type = 'array%02x' % t
            size, _, _ = self.cauleb_spanned(r)
            n.value = size                              # byte length of the payload
            r.take(size)
            return n
        raise ValueError('unknown node type 0x%02x at %d' % (t, n.offset))

    # --- helpers ---
    def walk(self, node=None, path=(), depth=0):
        node = node or self.root
        if getattr(node, 'name', None):
            path = path + (node.name,)
        yield node, path, depth
        for c in getattr(node, 'children', ()) or ():
            yield from self.walk(c, path, depth + 1)


# --- CLI: python3 esf_v2.py file.esf [--tree|--paths|--names] ---
if __name__ == '__main__':
    import sys
    path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else '--summary'
    esf = ESF(path)
    if mode == '--summary':
        print('file            %s (%d bytes)' % (path, len(esf.data)))
        print('signature       %s   unknown_1=%d  creation_date=%d' % (esf.signature.hex(), esf.unknown_1, esf.creation_date))
        print('names_off       %d   nodes_off=%d' % (esf.record_names_offset, esf.nodes_offset))
        print('root            %s v%d  (nodes=%d)' % (esf.root.name, esf.root.version, sum(1 for _ in esf.walk())))
        print('record names    %d' % len(esf.record_names))
        print('utf16 strings   %d' % len(esf.strings_utf16))
        print('utf8  strings   %d' % len(esf.strings_utf8))
    elif mode == '--tree':
        for node, p, depth in esf.walk():
            if node.type != 'record':
                continue
            print('%s%s [v%d flags=0x%02x size=%d groups=%d]' % ('  ' * depth, node.name, node.version, node.flags, node.size, len(node.groups)))
    elif mode == '--paths':
        for node, p, depth in esf.walk():
            if node.type == 'record':
                print('/'.join(p))
    elif mode == '--names':
        for i, n in enumerate(esf.record_names):
            print('%4d %s' % (i, n))

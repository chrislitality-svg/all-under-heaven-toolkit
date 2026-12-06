"""Reader and writer of campaign_tree_list: header (u32 version, u32 0, u32 0, f4 world width, f4 world depth, u32 model count), then per model u16 length, ascii path, u32 count, 15 byte records (f4 x, y, z; u1 a, b, c)."""
import struct
import numpy as np
RT = np.dtype([('x', '<f4'), ('y', '<f4'), ('z', '<f4'), ('a', 'u1'), ('b', 'u1'), ('c', 'u1')])
def read(path):
    b = open(path, 'rb').read(); v, z0 = struct.unpack_from('<II', b, 0); w, d = struct.unpack_from('<ff', b, 12); n = struct.unpack_from('<I', b, 20)[0]; p = 24; out = []
    for _ in range(n):
        L = struct.unpack_from('<H', b, p)[0]; s = b[p + 2:p + 2 + L].decode(); p += 2 + L
        c = struct.unpack_from('<I', b, p)[0]; p += 4
        out.append((s, np.frombuffer(b, RT, c, p).copy())); p += 15 * c
    assert p == len(b), (p, len(b))
    return (v, z0, w, d), out
def write(path, head, models):
    v, z0, w, d = head
    with open(path, 'wb') as f:
        f.write(struct.pack('<IIIffI', v, z0, 0, w, d, len(models)))
        for s, r in models:
            e = s.encode(); f.write(struct.pack('<H', len(e)) + e + struct.pack('<I', len(r))); f.write(r.tobytes())

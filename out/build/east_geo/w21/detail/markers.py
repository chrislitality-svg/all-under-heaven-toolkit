"""Reader and writer of prop_marker.markers (terrain/campaigns/<map>/). Layout, found by parsing vanilla (round trip is byte-identical, see __main__):
 header (kept verbatim, 0x80 bytes: 'BASE_MARKER_REPOSITORY' block, 'PROP_MARKER' block, u32 9), u32 record count,
 records of 79 bytes: 4x4 float matrix, row major, translation in the last row (x, y, z, 1), then 15 bytes (u32 1, u16 0, u8 15, 4 x 0... kept verbatim from a donor),
 then the model table: u16 models, per model u16 1, u16 n, UTF-16 path, u32 refs, refs x u32 record index."""
import os, struct, sys
import numpy as np
RT = np.dtype([('m', '<f4', (4, 4)), ('t', 'V15')])
assert RT.itemsize == 79
HEAD = 0x80
RT_E = np.dtype([('m', '<f4', (4, 4)), ('t', 'V20')])            # particle_emitter_marker.markers: head 0x98, records of 84 bytes, same table
HEAD_E = 0x98
def read(path, head=HEAD, rt=RT):
    with open(path, 'rb') as f:
        return decode(f.read(), head, rt)

def decode(b, head=HEAD, rt=RT):
    n = struct.unpack_from('<I', b, head)[0]; p = head + 4
    rec = np.frombuffer(b, rt, n, p).copy(); p += rt.itemsize * n
    nm = struct.unpack_from('<H', b, p)[0]; p += 2; models = []
    for _ in range(nm):
        f, L = struct.unpack_from('<HH', b, p); p += 4
        s = b[p:p + 2 * L].decode('utf-16le'); p += 2 * L
        k = struct.unpack_from('<I', b, p)[0]; p += 4
        models.append((f, s, np.frombuffer(b, '<u4', k, p).copy())); p += 4 * k
    assert p == len(b), (p, len(b))
    return b[:head], rec, models
def write(path, head, rec, models):
    with open(path, 'wb') as f:
        f.write(head); f.write(struct.pack('<I', len(rec))); f.write(rec.tobytes())
        f.write(struct.pack('<H', len(models)))
        for fl, s, idx in models:
            e = s.encode('utf-16le'); f.write(struct.pack('<HH', fl, len(s)) + e + struct.pack('<I', len(idx))); f.write(np.asarray(idx, '<u4').tobytes())
if __name__ == '__main__':
    import tempfile
    h, r, m = read(sys.argv[1])
    rt = os.path.join(tempfile.mkdtemp(), '_m_rt')
    write(rt, h, r, m)
    print('records', len(r), 'models', len(m), 'round trip identical',
          open(rt, 'rb').read() == open(sys.argv[1], 'rb').read())

"""CHMF (lf_height_map.data) codec, reverse engineered from main_attila_map.

Layout: 48-byte header ('CHMF', version 5, width, height, 1, 8, 0, f32 65535.0, 1, chunk count),
a 16-byte table entry per chunk, then one record per 16x16 chunk (row-major, ceil(w/16) per row):
  u32 size, u32 0, data[size], and between records u16 next_base, u16 0xffff, u32 1.
data[0] selects the mode, data[1:3] is the u16 base (= chunk minimum):
  0          constant chunk: every sample is base
  0x80|k     raw: 256 deltas of k+1 bits, LSB-first, sample = base + delta
  1..127 (t) palette: t u16 absolute values, then 256 indices of ceil(log2(t+1)) bits LSB-first;
             index 0 = base, index i = palette[i-1]
"""
import struct, math
import numpy as np

def unpack_bits(data, nb, n):
    v = int.from_bytes(data, 'little'); m = (1 << nb) - 1
    return np.array([(v >> (i * nb)) & m for i in range(n)], dtype=np.int64)

def read(path):
    b = open(path, 'rb').read()
    hdr = struct.unpack('<4s6If2I', b[:40])
    w, h, n = hdr[2], hdr[3], hdr[9]
    table = np.frombuffer(b, np.uint32, n * 4, 40).reshape(n, 4)
    off = 40 + 16 * n
    cw, ch = (w + 15) // 16, (h + 15) // 16
    assert cw * ch == n, (cw, ch, n)
    out = np.zeros((ch * 16, cw * 16), np.int64)
    modes = []
    for i in range(n):
        size = struct.unpack('<I', b[off + 8:off + 12])[0]
        d = b[off + 16:off + 16 + size]
        off += 16 + size
        m, base = d[0], struct.unpack('<H', d[1:3])[0]
        if m == 0:
            v = np.full(256, base)
        elif m & 0x80:
            v = base + unpack_bits(d[3:], (m & 0x7f) + 1, 256)
        else:
            nb = max(1, math.ceil(math.log2(m + 1)))
            pal = np.concatenate([[base], np.frombuffer(d[3:3 + 2 * m], np.uint16)])
            v = pal[unpack_bits(d[3 + 2 * m:], nb, 256)]
        modes.append(m)
        cy, cx = divmod(i, cw)
        out[cy * 16:(cy + 1) * 16, cx * 16:(cx + 1) * 16] = v.reshape(16, 16)
    return hdr, table, out, modes        # padded to whole chunks; crop with [:h, :w]

def pack_bits(vals, nb):
    v = 0
    for i, x in enumerate(vals):
        v |= int(x) << (i * nb)
    return v.to_bytes(32 * nb, 'little')

def encode_chunk(v):
    """v: 256 ints (16x16 row-major). Smallest of constant / palette / raw."""
    base = int(v.min()); rng = int(v.max()) - base
    hb = struct.pack('<H', base)
    if rng == 0:
        return bytes([0]) + hb
    nb = rng.bit_length()
    raw = bytes([0x80 | (nb - 1)]) + hb + pack_bits(v - base, nb)
    uniq = sorted(set(int(x) for x in v) - {base})
    t = len(uniq)
    if t < 128:
        pb = max(1, math.ceil(math.log2(t + 1)))
        if 3 + 2 * t + 32 * pb <= len(raw):
            index = {x: i + 1 for i, x in enumerate(uniq)}; index[base] = 0
            return bytes([t]) + hb + struct.pack('<%dH' % t, *uniq) + pack_bits([index[int(x)] for x in v], pb)
    return raw

def write(path, H, w=None, h=None):
    """H: height array (h, w), values 0..65535."""
    h = h or H.shape[0]; w = w or H.shape[1]
    cw, ch = (w + 15) // 16, (h + 15) // 16
    n = cw * ch
    if H.shape == (ch * 16, cw * 16):
        P = H                      # already padded (e.g. from read)
    else:
        P = np.zeros((ch * 16, cw * 16), np.int64)
        P[:h, :w] = H
        P[h:, :w] = H[-1:, :]      # pad: repeat the last row/column
        P[:, w:] = P[:, w - 1:w]
    out = bytearray(struct.pack('<4s6If2I', b'CHMF', 5, w, h, 1, 8, 0, 65535.0, 1, n))
    for i in range(n):
        cy, cx = divmod(i, cw)
        out += struct.pack('<4I', 16 * cx, 16 * cy, 16 * (cx + 1), 16 * (cy + 1))
    for i in range(n):
        cy, cx = divmod(i, cw)
        d = encode_chunk(P[cy * 16:(cy + 1) * 16, cx * 16:(cx + 1) * 16].ravel())
        out += struct.pack('<HHI', struct.unpack('<H', d[1:3])[0], 0xffff, 1) + struct.pack('<II', len(d), 0) + d
    open(path, 'wb').write(out)

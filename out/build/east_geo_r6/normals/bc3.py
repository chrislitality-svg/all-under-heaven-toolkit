"""Vectorized BC3 (DXT5) decode / encode in numpy.

Block layout (16 bytes): a0 a1 | 6 bytes of 3-bit alpha indices (LE 48-bit) | c0 c1 (RGB565 LE) | 4 bytes of 2-bit indices.
Pixel i of a block is (y, x) = divmod(i, 4); indices are packed LSB-first.
"""
import numpy as np

# ---------------------------------------------------------------- decode

def _565(c):
    c = c.astype(np.uint32)
    r = (c >> 11) & 31; g = (c >> 5) & 63; b = c & 31
    return np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], -1).astype(np.int32)


def decode_blocks(blocks):
    """blocks: uint8 (by, bx, 16) -> uint8 RGBA image (by*4, bx*4, 4)."""
    by, bx, _ = blocks.shape
    blk = blocks.reshape(-1, 16)
    n = blk.shape[0]
    # alpha
    a0 = blk[:, 0].astype(np.int32); a1 = blk[:, 1].astype(np.int32)
    abits = np.zeros(n, np.uint64)
    for k in range(6):
        abits |= blk[:, 2 + k].astype(np.uint64) << np.uint64(8 * k)
    aidx = ((abits[:, None] >> (np.arange(16, dtype=np.uint64) * np.uint64(3))[None]) & np.uint64(7)).astype(np.int32)
    pal = np.empty((n, 8), np.int32)
    pal[:, 0] = a0; pal[:, 1] = a1
    m8 = a0 > a1
    for i in range(1, 7):   # 8-level
        pal[:, i + 1] = np.where(m8, ((7 - i) * a0 + i * a1) // 7, 0)
    for i in range(1, 5):   # 6-level
        pal[:, i + 1] = np.where(m8, pal[:, i + 1], ((5 - i) * a0 + i * a1) // 5)
    pal[:, 6] = np.where(m8, pal[:, 6], 0)
    pal[:, 7] = np.where(m8, pal[:, 7], 255)
    alpha = np.take_along_axis(pal, aidx, 1)
    # colour (BC3 colour block is always 4-colour mode)
    c0 = blk[:, 8].astype(np.uint32) | (blk[:, 9].astype(np.uint32) << 8)
    c1 = blk[:, 10].astype(np.uint32) | (blk[:, 11].astype(np.uint32) << 8)
    cbits = (blk[:, 12].astype(np.uint32) | (blk[:, 13].astype(np.uint32) << 8)
             | (blk[:, 14].astype(np.uint32) << 16) | (blk[:, 15].astype(np.uint32) << 24))
    cidx = ((cbits[:, None] >> (np.arange(16, dtype=np.uint32) * 2)[None]) & 3).astype(np.int32)
    e0 = _565(c0); e1 = _565(c1)
    cp = np.stack([e0, e1, (2 * e0 + e1) // 3, (e0 + 2 * e1) // 3], 1)  # (n,4,3)
    rgb = np.take_along_axis(cp, cidx[:, :, None].repeat(3, 2), 1)       # (n,16,3)
    out = np.concatenate([rgb, alpha[:, :, None]], 2).astype(np.uint8)    # (n,16,4)
    return out.reshape(by, bx, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(by * 4, bx * 4, 4)


# ---------------------------------------------------------------- encode

def _blockify(img):
    """(H,W,C) with H,W multiples of 4 -> (by,bx,16,C)."""
    H, W, C = img.shape
    return img.reshape(H // 4, 4, W // 4, 4, C).transpose(0, 2, 1, 3, 4).reshape(H // 4, W // 4, 16, C)


def _pad4(img):
    H, W = img.shape[:2]
    ph, pw = (-H) % 4, (-W) % 4
    if ph or pw:
        img = np.pad(img, ((0, ph), (0, pw), (0, 0)), mode='edge')
    return img


def _enc_alpha(a):
    """a: int32 (n,16) -> uint8 (n,8). 8-level mode (a0>a1), endpoints = block max/min."""
    n = a.shape[0]
    hi = a.max(1); lo = a.min(1)
    flat = hi == lo
    # need a0 > a1 for 8-level mode; for flat blocks just emit a0=a1 (6-level mode, idx 0 -> a0 exact)
    a0 = hi; a1 = lo
    pal = np.empty((n, 8), np.int32)
    pal[:, 0] = a0; pal[:, 1] = a1
    for i in range(1, 7):
        pal[:, i + 1] = ((7 - i) * a0 + i * a1) // 7
    d = np.abs(a[:, :, None] - pal[:, None, :])
    idx = d.argmin(2).astype(np.uint64)
    idx[flat] = 0
    bits = np.zeros(n, np.uint64)
    for i in range(16):
        bits |= idx[:, i] << np.uint64(3 * i)
    out = np.empty((n, 8), np.uint8)
    out[:, 0] = a0; out[:, 1] = a1
    for k in range(6):
        out[:, 2 + k] = ((bits >> np.uint64(8 * k)) & np.uint64(255)).astype(np.uint8)
    return out


def _to565(rgb):
    rgb = np.clip(np.rint(rgb), 0, 255).astype(np.int32)
    r = (rgb[..., 0] * 31 + 127) // 255; g = (rgb[..., 1] * 63 + 127) // 255; b = (rgb[..., 2] * 31 + 127) // 255
    return ((r << 11) | (g << 5) | b).astype(np.uint32)


def _enc_color(c, weights=(1.0, 1.0, 1.0)):
    """c: float32 (n,16,3) -> uint8 (n,8). PCA axis, endpoints = projected extremes, inset; 4-colour mode."""
    n = c.shape[0]
    w = np.asarray(weights, np.float32)
    cw = c * w
    mean = cw.mean(1, keepdims=True)
    d = cw - mean
    cov = np.einsum('nki,nkj->nij', d, d)
    # power iteration for principal axis
    v = cov[:, :, 0] + cov[:, :, 1] + cov[:, :, 2] + 1e-6
    for _ in range(6):
        v = np.einsum('nij,nj->ni', cov, v)
        v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-12
    t = np.einsum('nki,ni->nk', d, v)
    tmin = t.min(1); tmax = t.max(1)
    inset = (tmax - tmin) / 32.0
    tmin += inset; tmax -= inset
    e0 = (mean[:, 0] + tmax[:, None] * v) / w
    e1 = (mean[:, 0] + tmin[:, None] * v) / w
    c0 = _to565(e0); c1 = _to565(e1)
    # 4-colour mode requires c0 > c1
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    eq = c0 == c1
    p0 = _565(c0); p1 = _565(c1)
    pal = np.stack([p0, p1, (2 * p0 + p1) // 3, (p0 + 2 * p1) // 3], 1).astype(np.float32)  # (n,4,3)
    dist = (((c[:, :, None, :] - pal[:, None, :, :]) * w) ** 2).sum(3)
    idx = dist.argmin(2).astype(np.uint32)
    idx[eq] = 0
    bits = np.zeros(n, np.uint32)
    for i in range(16):
        bits |= idx[:, i] << np.uint32(2 * i)
    out = np.empty((n, 8), np.uint8)
    out[:, 0] = c0 & 255; out[:, 1] = c0 >> 8; out[:, 2] = c1 & 255; out[:, 3] = c1 >> 8
    for k in range(4):
        out[:, 4 + k] = (bits >> np.uint32(8 * k)) & 255
    return out


def encode_image(rgba, color_weights=(1.0, 1.0, 1.0), chunk_rows=64):
    """rgba: uint8/float (H,W,4) -> uint8 blocks (by,bx,16)."""
    img = _pad4(np.asarray(rgba))
    H, W = img.shape[:2]
    by, bx = H // 4, W // 4
    out = np.empty((by, bx, 16), np.uint8)
    for r0 in range(0, by, chunk_rows):
        sub = _blockify(img[r0 * 4:(r0 + chunk_rows) * 4]).astype(np.float32)
        nb = sub.shape[0] * sub.shape[1]
        sub = sub.reshape(nb, 16, 4)
        a = _enc_alpha(np.clip(np.rint(sub[:, :, 3]), 0, 255).astype(np.int32))
        c = _enc_color(sub[:, :, :3], color_weights)
        out[r0:r0 + nb // bx] = np.concatenate([a, c], 1).reshape(-1, bx, 16)
    return out

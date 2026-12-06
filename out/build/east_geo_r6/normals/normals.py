"""Build the Attila campaign terrain normal map (lf_normal.dds) from lf_height_map heights.

Vanilla format (decoded from main_attila_map/lf_normal.dds, an NVTT-written DXT5 with DDPF_NORMAL):
    R = 255, B = 0 (unused), A = 127.5 + 127.5*nx, G = 127.5 + 127.5*ny, nz = sqrt(1 - nx^2 - ny^2)
    nx points east (+column), ny points south (+row; row 0 = north).
Fitted model: n = normalize(-k * dh/dcol, -k * dh/drow, 1), central differences on the raw uint16
heights, k = 0.0018 (height units -> pixel units). Mips: separable tent filter (exactly [1,3,3,1]/8 for
2:1 levels) on the xyz vectors, renormalized. See README.md for fit numbers and caveats.
"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import struct
import numpy as np
from scipy import ndimage as nd
from scipy import sparse

try:
    from . import bc3
except ImportError:  # run as a plain script / sys.path import
    import bc3

K_DEFAULT = 0.0018
DEFAULT_MIPS = 13
VANILLA_NORMAL = (_AUH_ROOT + '/out/build/'
                  'east_probe/vanilla/terrain/campaigns/main_attila_map/lf_normal.dds')


# ----------------------------------------------------------------------------- DDS helpers

def level_sizes(w, h, mips):
    return [(max(1, w >> k), max(1, h >> k)) for k in range(mips)]


def level_bytes(lw, lh):
    return ((lw + 3) // 4) * ((lh + 3) // 4) * 16


def read_dxt5_dds(path):
    """-> (header bytes, width, height, [blocks (by,bx,16) per mip])"""
    b = open(path, 'rb').read()
    h, w = struct.unpack('<II', b[12:20])
    mips = max(1, struct.unpack('<I', b[28:32])[0])
    assert b[84:88] == b'DXT5', b[84:88]
    off = 128
    levels = []
    for lw, lh in level_sizes(w, h, mips):
        bx, by = (lw + 3) // 4, (lh + 3) // 4
        levels.append(np.frombuffer(b, np.uint8, bx * by * 16, off).reshape(by, bx, 16))
        off += bx * by * 16
    assert off == len(b), (off, len(b))
    return b[:128], w, h, levels


def make_header(template, w, h, mips):
    hd = bytearray(template)
    struct.pack_into('<I', hd, 12, h)
    struct.pack_into('<I', hd, 16, w)
    struct.pack_into('<I', hd, 20, level_bytes(w, h))   # pitch/linear size = top level bytes
    struct.pack_into('<I', hd, 28, mips)
    return bytes(hd)


# ----------------------------------------------------------------------------- normals

def fill_zero_holes(h):
    """Vanilla heights contain ~0.4% isolated exact-zero pixels along coasts (the normal map ignores them).
    Replace them by the nearest non-zero height so they do not create spikes."""
    z = h == 0
    if not z.any() or z.all():
        return h
    idx = nd.distance_transform_edt(z, return_distances=False, return_indices=True)
    return h[tuple(idx)]


def height_slopes(h, k=K_DEFAULT, fill_zero=True):
    """-> float32 (H,W,2) tangent slopes (sx, sy) = (-k dh/dcol, -k dh/drow); n = normalize(sx, sy, 1)."""
    h = np.asarray(h, np.float32)
    if fill_zero:
        h = fill_zero_holes(h)
    gx = nd.convolve1d(h, [0.5, 0, -0.5], axis=1, mode='nearest')   # = (h[c+1] - h[c-1]) / 2
    gy = nd.convolve1d(h, [0.5, 0, -0.5], axis=0, mode='nearest')
    return np.stack([-k * gx, -k * gy], -1)


def slopes_to_normals(s):
    n = np.concatenate([s, np.ones(s.shape[:2] + (1,), np.float32)], -1)
    n /= np.linalg.norm(n, axis=-1, keepdims=True)
    return n


def heights_to_normals(h, k=K_DEFAULT, fill_zero=True, detail=None):
    s = height_slopes(h, k, fill_zero)
    if detail is not None:
        s = s + detail
    return slopes_to_normals(s)


def decode_normals(blocks, lw, lh):
    """BC3 blocks -> float32 unit normals (lh,lw,3) using the vanilla channel layout."""
    rgba = bc3.decode_blocks(blocks)[:lh, :lw]
    x = (rgba[..., 3].astype(np.float32) - 127.5) / 127.5
    y = (rgba[..., 1].astype(np.float32) - 127.5) / 127.5
    z = np.sqrt(np.clip(1 - x * x - y * y, 0, 1))
    n = np.stack([x, y, z], -1)
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-6)
    return n


def normals_to_rgba(n):
    out = np.empty(n.shape[:2] + (4,), np.uint8)
    out[..., 0] = 255
    out[..., 1] = np.clip(np.rint(127.5 + 127.5 * n[..., 1]), 0, 255)
    out[..., 2] = 0
    out[..., 3] = np.clip(np.rint(127.5 + 127.5 * n[..., 0]), 0, 255)
    return out


def vanilla_detail_residual(h, vanilla_normal_path=VANILLA_NORMAL, k=K_DEFAULT):
    """Slopes present in vanilla lf_normal but not explained by the heights (fine erosion detail).
    -> float32 (H,W,2). Mirror/tile a piece of this into a new area and pass as `detail` to restore
    vanilla-like micro relief there."""
    _, w, hh, levels = read_dxt5_dds(vanilla_normal_path)
    n = decode_normals(levels[0], w, hh)
    s = n[..., :2] / np.maximum(n[..., 2:3], 0.05)
    return (s - height_slopes(h, k)).astype(np.float32)


# ----------------------------------------------------------------------------- mips

def _tent_matrix(n_in, n_out):
    """Sparse (n_out, n_in) resampling matrix: tent of half-width = n_in/n_out parent pixels, rows sum to 1 (edge clamp).
    For n_in == 2*n_out this is exactly the [1,3,3,1]/8 filter."""
    r = n_in / n_out
    rows, cols, vals = [], [], []
    c = (np.arange(n_out) + 0.5) * r - 0.5           # child centres in parent pixel coords
    span = int(np.ceil(r)) + 1
    for o in range(-span, span + 1):
        j = np.floor(c).astype(np.int64) + o
        wgt = np.maximum(0.0, 1.0 - np.abs(j - c) / r)
        ok = wgt > 0                                  # edge clamp: out-of-range taps fold onto the border
        rows.append(np.nonzero(ok)[0]); cols.append(np.clip(j[ok], 0, n_in - 1)); vals.append(wgt[ok])
    m = sparse.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(n_out, n_in))
    s = np.asarray(m.sum(1)).ravel()
    return sparse.diags(1.0 / s) @ m


def downsample_normals(n, lw, lh):
    ph, pw = n.shape[:2]
    if (pw, ph) == (lw, lh):
        return n
    R = _tent_matrix(ph, lh).astype(np.float32)
    C = _tent_matrix(pw, lw).astype(np.float32)
    out = np.empty((lh, lw, 3), np.float32)
    for ch in range(3):
        out[..., ch] = (C @ np.ascontiguousarray((R @ n[..., ch]).T)).T
    out /= np.maximum(np.linalg.norm(out, axis=-1, keepdims=True), 1e-6)
    return out


# ----------------------------------------------------------------------------- main entry

def build_normal_dds(hq_uint16_array, out_path, vanilla_normal_path=None, keep_cols=None,
                     k=K_DEFAULT, mips=DEFAULT_MIPS, detail=None, verbose=True):
    """Compute normals from heights (H,W uint16, row 0 = north), build `mips` levels, BC3-encode, write DDS.

    vanilla_normal_path: header template (default: the vanilla lf_normal.dds) and source for keep_cols.
    keep_cols: top-level pixel columns [0, keep_cols) are taken from vanilla. Their decoded normals seed the
        mip chain, and every level whose width halves exactly in both old and new map (W % 2^k == 0) gets the
        vanilla BC3 blocks copied verbatim for whole block columns inside keep_cols >> k.
    detail: optional (H,W,2) float slopes added before normalisation (see vanilla_detail_residual).
    Returns a dict with sizes / copy stats.
    """
    import time
    t0 = time.time()
    hq = np.asarray(hq_uint16_array)
    H, W = hq.shape
    vpath = vanilla_normal_path or VANILLA_NORMAL
    vheader, vw, vh, vlevels = read_dxt5_dds(vpath)

    n0 = heights_to_normals(hq, k, detail=detail)
    copied = {}
    if keep_cols:
        assert vanilla_normal_path, 'keep_cols needs vanilla_normal_path'
        assert vh == H, 'keep_cols needs the same height as vanilla (%d vs %d)' % (vh, H)
        kc = min(keep_cols, vw)
        nb = (kc + 3) // 4
        n0[:, :kc] = decode_normals(np.ascontiguousarray(vlevels[0][:, :nb]), nb * 4, vh)[:, :kc]
    if verbose:
        print('normals %dx%d  %.1fs' % (W, H, time.time() - t0))

    out = bytearray(make_header(vheader, W, H, mips))
    vsizes = level_sizes(vw, vh, len(vlevels))
    cur = n0
    for lvl, (lw, lh) in enumerate(level_sizes(W, H, mips)):
        cur = downsample_normals(cur, lw, lh)
        blocks = bc3.encode_image(normals_to_rgba(cur))
        if keep_cols and lvl < len(vlevels):
            f = 1 << lvl
            ow, oh = vsizes[lvl]
            clean = (vw % f == 0) and (W % f == 0) and oh == lh
            if clean:
                ncols = min(keep_cols // f, ow) // 4          # whole block columns of old data
                if ncols:
                    blocks[:, :ncols] = vlevels[lvl][:, :ncols]
                copied[lvl] = ncols
        assert blocks.nbytes == level_bytes(lw, lh)
        out += blocks.tobytes()
    expect = 128 + sum(level_bytes(lw, lh) for lw, lh in level_sizes(W, H, mips))
    assert len(out) == expect, (len(out), expect)
    with open(out_path, 'wb') as f:
        f.write(out)
    if verbose:
        print('wrote %s  %d bytes  %d mips  copied block cols %s  %.1fs'
              % (out_path, len(out), mips, copied, time.time() - t0))
    return {'width': W, 'height': H, 'mips': mips, 'bytes': len(out), 'copied_block_cols': copied,
            'seconds': time.time() - t0}


def load_l16_dds(path):
    b = open(path, 'rb').read()
    h, w = struct.unpack('<II', b[12:20])
    return np.frombuffer(b, np.uint16, w * h, 128).reshape(h, w)


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 3:
        print('usage: normals.py HEIGHT_L16.dds OUT_lf_normal.dds [KEEP_COLS]'); sys.exit(1)
    hq = load_l16_dds(sys.argv[1])
    keep = int(sys.argv[3]) if len(sys.argv) > 3 else None
    build_normal_dds(hq, sys.argv[2], VANILLA_NORMAL if keep else None, keep)

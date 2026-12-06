"""Coast measuring helpers (11-24): waterline mask from a set's height + sea-height maps at 4 px per hex (half resolution).
Hex (c, r) <-> half-res px: x = 4c..4c+3, y = 4(880 - r) - 4 .. (calibrated: full-res row (880-r)*8 is the hex centre)."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[5])  # repo root
import struct, sys
import numpy as np
from scipy import ndimage as ndi
R = _AUH_ROOT + ''
sys.path.insert(0, R + '/tools')
from pack import Pack
X = 'zz_xiyu_x_east_v8.pack'; TX = 'terrain\\campaigns\\xiyu_attila_map\\'
OPEN_SEA = R + '/out/codex_tasks/s12_coast/open_sea.npy'


def dds0(path, p, name):
    e = p.get(TX + name)
    with open(path, 'rb') as f:
        f.seek(e['offset']); hd = f.read(128)
    h, w = struct.unpack_from('<II', hd, 12)
    return np.memmap(path, '<u2', 'r', e['offset'] + 128, (h, w))


VAN_LEVEL = 3522   # vanilla sea plane: world y 0 = 1.4161e-4*h - 0.4987 (11-24, checked on Italy: the h=3522 outline is Italy/Sicily/Sardinia)


def wet_mask(set_dir):
    """half-res (3522 x 8160) bool: water above ground. Level = the sea-height map where it is above the vanilla plane, else the plane."""
    path = set_dir + '/' + X; p = Pack(path)
    h = dds0(path, p, 'lf_height_map.dds'); s = dds0(path, p, 'lf_sea_height_map.dds')
    h2 = np.asarray(h[::2, ::2]).astype(np.int32)
    s2 = np.asarray(s).astype(np.int32) * 4
    assert h2.shape == s2.shape, (h2.shape, s2.shape)
    return h2 < np.maximum(s2, VAN_LEVEL)


def hex_to_px(mask_hex, shape):
    """hex-grid bool (880 x 2040) -> half-res px bool."""
    H, W = shape
    hr = np.clip(880 - (np.arange(H) * 2) // 8, 0, 879); hc = np.clip((np.arange(W) * 2) // 8, 0, 2039)
    return mask_hex[hr][:, hc]


def sea_body(wet):
    """wet px connected to the open sea (hex mask from the estuary session's opensea.py)."""
    os_px = hex_to_px(np.load(OPEN_SEA), wet.shape)
    lab, n = ndi.label(wet)
    keep = np.unique(lab[os_px & wet]); keep = keep[keep > 0]
    return np.isin(lab, keep)


def hex_types(set_dir):
    """ppd hex type per (r, c) (1 = sea, 8 = sea too in the estuary scripts)."""
    import os, tempfile
    sys.path[:0] = [R + '/tools', R + '/pytools']
    import t2_ppd as P
    pk = Pack(set_dir + '/' + X)
    raw = pk.read(pk.get('campaign_maps\\xiyu_attila_map\\pathfinding.ppd'))
    tf = tempfile.NamedTemporaryFile(suffix='.ppd', delete=False); tf.write(raw); tf.close()
    pp = P.read_ppd(tf.name); os.remove(tf.name)
    c = np.frombuffer(bytes(pp.cell_data), np.uint8)
    return ((c[6::8].astype(np.uint16) | (c[7::8].astype(np.uint16) << 8)) >> 12).reshape(pp.height, pp.width)

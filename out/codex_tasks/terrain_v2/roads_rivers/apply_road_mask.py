"""Write a road mask (npy uint8 880x2040, bits 0-5) into a map.hex copy: b3 bits 1-6. Everything else stays.
usage: apply_road_mask.py HEX_IN MASK.npy HEX_OUT"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import sys, struct, zlib
from pathlib import Path
import numpy as np
P = Path(_AUH_ROOT + '')
sys.path.insert(0, str(P / 'out/codex_tasks/c42_editor_v2/out/source'))
sys.dont_write_bytecode = True
from hexbuild_1016 import MapHex16
src, mp, dst = sys.argv[1:4]
assert not Path(dst).exists(), 'output exists'
hx = MapHex16.load(src)
arr = np.frombuffer(hx.cells, 'u1').reshape(880, 2040, 16)
m = np.load(mp).astype(np.uint8)
assert m.shape == (880, 2040) and m.max() < 64
old = arr.copy()
arr[:, :, 3] = (arr[:, :, 3] & 0x81) | (m << 1)
ch = np.argwhere((old != arr).any(-1))
assert (old[:, :, [0, 1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]] == arr[:, :, [0, 1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]]).all()
assert ch.size == 0 or ch[:, 1].min() >= 940, 'change west of hex col 940'
payload = hx.body_bytes()
Path(dst).write_bytes(payload + struct.pack('<I', zlib.crc32(payload)))
print('ROADMASK_HEX', dst, 'cells changed', len(ch))

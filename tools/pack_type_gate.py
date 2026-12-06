"""11-25 PACK_TYPE gate (crash-fix; control): every zz_xiyu*.pack must be PFH4 type 4 (movie), the only type our mods channel loads.
A type-0 (boot) stage pack hung the game before the main menu (11-25, 4 sv stage packs built with build_pack's old default).
usage: python3 tools/pack_type_gate.py PATH [PATH ...]   (folders: every zz_xiyu*.pack inside, not recursive; files: checked as given)
last line PACK_TYPE_OK <n> | PACK_TYPE_FAIL <bad>/<n>"""
import os, struct, sys
TYPES = {0: 'boot', 1: 'release', 2: 'patch', 3: 'mod', 4: 'movie'}
files = []
for a in sys.argv[1:]:
    if os.path.isdir(a): files += sorted(os.path.join(a, f) for f in os.listdir(a) if f.lower().startswith('zz_xiyu') and f.lower().endswith('.pack'))
    else: files.append(a)
bad = 0
for f in files:
    try:
        h = open(f, 'rb').read(8)
        if h[:4] != b'PFH4': raise ValueError('not PFH4: %r' % h[:4])
        bm = struct.unpack('<I', h[4:8])[0]; t = bm & 0xF
    except Exception as e:
        bad += 1; print('BAD', f, e); continue
    if t != 4: bad += 1; print('BAD type %d (%s, bitmask 0x%x) %s' % (t, TYPES.get(t, '?'), bm, f))
if not files: print('PACK_TYPE_FAIL no zz_xiyu packs given'); sys.exit(1)
print('PACK_TYPE_FAIL %d/%d' % (bad, len(files)) if bad else 'PACK_TYPE_OK %d' % len(files)); sys.exit(1 if bad else 0)

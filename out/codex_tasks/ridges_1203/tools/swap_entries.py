"""Copy a pack replacing named entries (same order, same flags/timestamps); every other entry byte-identical (asserted).
usage: swap_entries.py IN.pack OUT.pack ENTRY=FILE [ENTRY=FILE ...]"""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import sys, hashlib
R = _AUH_ROOT + ''
sys.path.insert(0, R + '/tools')
from pack import Pack, build_pack
src, dst = sys.argv[1], sys.argv[2]
rep = {k.lower(): open(v, 'rb').read() for k, v in (a.split('=', 1) for a in sys.argv[3:])}
p = Pack(src); ents = []; hit = set()
with p.fh:
    for e in p.entries:
        n = e['name'].lower()
        if n in rep:
            ents.append((e['name'], rep[n], e['ts'])); hit.add(n)
        else:
            ents.append((e['name'], p.read(e), e['ts']))
assert hit == set(rep), ('missing entries', set(rep) - hit)
build_pack(dst, ents, bitmask=p.bitmask, timestamp=p.ts)
q = Pack(dst)
with q.fh, open(src, 'rb') as f:
    p2 = Pack(src)
    with p2.fh:
        for a, b in zip(p2.entries, q.entries):
            assert a['name'] == b['name']
            if a['name'].lower() not in rep:
                assert p2.read(a) == q.read(b), a['name']
            else:
                print('swapped', a['name'], hashlib.sha256(q.read(b)).hexdigest()[:8])
print('SWAP_OK', len(q.entries))

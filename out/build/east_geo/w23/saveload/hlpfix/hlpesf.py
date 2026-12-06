"""Shared helpers for the startpos HLP splice and gate (11-24, save-load crash fix).
The campaign's startpos.esf (CAAB, outer COMPRESSED_DATA with an LZMA payload) carries its own CAI_HIGH_LEVEL_PATHFINDER record
inside CAI_INTERFACE. The game uses that copy (saves equal it), not campaign_maps/<map>/hlp_data.esf. If the copy lacks nodes the AI
files settlements under node 0xffff, writes that into saves, and the AI loader crashes reading it back (playbook engine_formats.md)."""
import os, struct, sys, lzma
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '../../../../../..'))
sys.path[:0] = [os.path.join(ROOT, 'ref'), os.path.join(ROOT, 'pytools'), os.path.join(ROOT, 'tools')]
from esf_v2 import ESF, Reader
import hlp

def cauleb_at(d, p):
    s = p; v = 0
    while True:
        b = d[p]; p += 1; v = (v << 7) | (b & 0x7f)
        if not b & 0x80: return v, s, p

def cauleb_fixed(v, width):
    out = []
    for _ in range(width): out.append(v & 0x7f); v >>= 7
    assert v == 0, 'value does not fit %d cauleb bytes' % width
    out.reverse(); return bytes(b | 0x80 for b in out[:-1]) + bytes([out[-1]])

def rec_header(d, off, is_root):
    """record at off -> (size field start, size field end, nested, group size fields [(s, e, value)], body start)."""
    t = d[off]; p = off + 1
    assert t & 0x80, 'not a record'
    p += 3 if (t & 0x20 or is_root) else 1
    size, s0, s1 = cauleb_at(d, p); p = s1
    groups = []
    if t & 0x40:
        gc, _, p = cauleb_at(d, p)
        for _ in range(gc):
            es, g0, g1 = cauleb_at(d, p); groups.append((g0, g1, es)); p = g1 + es
        return s0, s1, True, groups, s1
    return s0, s1, False, [], s1

def find_chain(e, name):
    """root..target record nodes for the first record called name."""
    def rec(n, chain):
        if getattr(n, 'name', None) == name: return chain + [n]
        for k in getattr(n, 'children', []) or []:
            if getattr(k, 'type', None) == 'record':
                r = rec(k, chain + [n])
                if r: return r
        return None
    return rec(e.root, [])

def replace_range(d, chain, a, b, new):
    """bytes d with d[a:b] replaced by new; every record in chain (root first) that encloses [a,b) gets its size field(s) rewritten
    at the same width, and the header's record_names_offset moves by the delta."""
    delta = len(new) - (b - a); out = bytearray(d[:a] + new + d[b:])
    for i, n in enumerate(chain):
        s0, s1, nested, groups, _ = rec_header(d, n.offset, i == 0)
        size, _, _ = cauleb_at(d, s0)
        assert s1 <= a and b <= s1 + size, ('range outside record', n.name)
        out[s0:s1] = cauleb_fixed(size + delta, s1 - s0)
        for g0, g1, es in groups:
            if g1 <= a and b <= g1 + es: out[g0:g1] = cauleb_fixed(es + delta, g1 - g0)
    no = struct.unpack_from('<I', d, 12)[0]; assert no >= b; struct.pack_into('<I', out, 12, no + delta)
    return bytes(out)

def read_leaves(d, p, end):
    out = []
    while p < end:
        off = p; mk = d[p]; p += 1
        kind, w = hlp.LEAF_FIXED[mk]
        if kind == 'u8': val = d[p]
        elif kind == 'u16': val = struct.unpack_from('<H', d, p)[0]
        elif kind == 'u32': val = struct.unpack_from('<I', d, p)[0]
        else: val = 1 if kind in ('T', 'o') else 0
        p += w; out.append(hlp.Leaf(mk, val, off))
    assert p == end, 'leaf stream overrun'
    return out

def regions_end(vals):
    """index of the first tail leaf after the per-region node lists."""
    i = 0
    def nx():
        nonlocal i; v = vals[i]; i += 1; return v
    for _ in range(nx()):
        nx(); nc = nx()
        for _ in range(nc):
            nx(); nx(); nx(); nx(); pc = nx()
            i += 9 * pc + pc * (pc - 1)
    return i

def regions_view(vals):
    """{region index: [(node id, x, y, unk, portals tuple, cross tuple)]} from the leaf values."""
    i = 0; out = {}
    def nx():
        nonlocal i; v = vals[i]; i += 1; return v
    for _ in range(nx()):
        ri = nx(); nc = nx(); nodes = []
        for _ in range(nc):
            nid, x, y, unk, pc = nx(), nx(), nx(), nx(), nx()
            pts = tuple(tuple(nx() for _ in range(9)) for _ in range(pc)); cr = tuple(nx() for _ in range(pc * (pc - 1)))
            nodes.append((nid, x, y, unk, pts, cr))
        out[ri] = nodes
    return out

def startpos_inner(sp_bytes, tmpdir):
    """(outer ESF path, outer ESF, inner bytes, (payload start, payload end), props, info u32 offset)"""
    po = os.path.join(tmpdir, 'outer_%d.esf' % os.getpid()); open(po, 'wb').write(sp_bytes); e = ESF(po)
    cd = find_chain(e, 'COMPRESSED_DATA')[-1]; arr, info = cd.children[0], cd.children[1]
    r = Reader(sp_bytes, arr.offset); r.u8(); size, _, _ = e.cauleb_spanned(r); ps, pe = r.p, r.p + size
    r2 = Reader(sp_bytes, info.children[1].offset); r2.u8(); s2, _, _ = e.cauleb_spanned(r2); props = sp_bytes[r2.p:r2.p + s2]
    usize = info.children[0].value; assert sp_bytes[info.children[0].offset] == 0x08, 'info size is not a fixed u32'
    inner = lzma.decompress(props[:5] + struct.pack('<Q', usize) + sp_bytes[ps:pe], format=lzma.FORMAT_ALONE)
    assert len(inner) == usize
    return po, e, inner, (ps, pe), props, info.children[0].offset

def hlp_body(inner, tmpdir):
    """(inner ESF, chain to CAI_HIGH_LEVEL_PATHFINDER, body start, body end, leaves)"""
    pi = os.path.join(tmpdir, 'inner_%d.esf' % os.getpid()); open(pi, 'wb').write(inner); e = ESF(pi)
    ch = find_chain(e, 'CAI_HIGH_LEVEL_PATHFINDER'); n = ch[-1]
    s0, s1, nested, _, bs = rec_header(inner, n.offset, False); assert not nested
    size, _, _ = cauleb_at(inner, s0); be = bs + size
    return e, ch, bs, be, read_leaves(inner, bs, be)

def map_hlp_body(hlp_bytes, tmpdir):
    p = os.path.join(tmpdir, 'hlp_%d.esf' % os.getpid()); open(p, 'wb').write(hlp_bytes)
    hdr, leaves, _, pf_hdr, _ = hlp.read_file(p)
    return leaves[0].offset, leaves[-1].offset + 1 + hlp.LEAF_FIXED[leaves[-1].marker][1], leaves

def pack_entry(pk, suffix):
    return next(e for e in pk.entries if e['name'].lower().endswith(suffix))

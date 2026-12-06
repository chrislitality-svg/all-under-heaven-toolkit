"""Shift the DB tables that hold campaign-map coordinates, by patching the f32 values in place (every other byte of the
table stays identical; no rpfm server needed). Layouts from ~/dev/rpfm/schemas/schema_att.ron, checked by parsing each
table to its exact end.

  start_pos_characters (v8)  startx, starty = hex col, row (w21/v13/build_horde.py)  -> starty + N for every placed
                             character; (0, 0) = not on the map (pool, family), left alone.
  campaign_settlement_display_aqueducts  position_y_map = world y (Alexandria's aqueduct sits at its town)  -> + DY
  campaign_map_playable_areas  row xiyu_attila_map (fields after meaningful_id: preview w/h/border i32, minx, maxx, miny,
                             maxy f32)  -> maxy = 555.09 + DY.  minx/maxx/miny unchanged.
Not shifted: campaign_battle_presets (custom-battle presets, vanilla battle data), campaign_vfx_descriptions (offsets).
campaign_camera_map_bounds and campaign_rogue_army_spawn_locations have no rows in data.pack.

usage:
  shift_db.py PACK OUTDIR [--rows N] [--only start_pos|aqueducts|playable]
      reads each table from PACK (falls back to the game's data.pack for the aqueducts), writes the shifted file to
      OUTDIR/<same path inside the pack>, with a report. Put the files into the build at the same path: same path = replaces
      the table it came from. Run ONCE on tables still in the w21 (720-row) frame: a second run shifts again.
  shift_db.py --selftest PACK   parse every table, shift, un-shift, compare bytes; no output."""
import argparse, json, os, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, '../../../../tools'))
from pack import Pack
from dims import N as N_DEFAULT, KY, PLAYABLE_MAXY0

DATA = __import__("os").environ.get("ATTILA_DATA_PACK") or __import__("os").path.expanduser("~/Library/Application Support/Steam/steamapps/common/Total War Attila/TotalWarAttilaData/data/data.pack")
T_SPC = 'db\\start_pos_characters_tables\\main_attila_startpos'
T_AQU = 'db\\campaign_settlement_display_aqueducts_tables\\campaign_settlement_display_aqueducts'
T_PLA = 'db\\campaign_map_playable_areas_tables\\campaign_map_playable_areas'


class R:
    def __init__(self, b): self.b, self.p = b, 0
    def u8(self): v = self.b[self.p]; self.p += 1; return v
    def i32(self): v = struct.unpack_from('<i', self.b, self.p)[0]; self.p += 4; return v
    def f32(self): v = struct.unpack_from('<f', self.b, self.p)[0]; self.p += 4; return v
    def s(self): n = struct.unpack_from('<H', self.b, self.p)[0]; v = self.b[self.p + 2:self.p + 2 + n]; self.p += 2 + n; return v.decode('utf-8', 'replace')
    def os(self): return self.s() if self.u8() else None
    def header(self):
        if self.b[:4] == b'\xfd\xfe\xfc\xff':
            n = struct.unpack_from('<H', self.b, 4)[0]; self.p = 6 + 2 * n
        ver = 0
        if self.b[self.p:self.p + 4] == b'\xfc\xfd\xfe\xff':
            ver = struct.unpack_from('<I', self.b, self.p + 4)[0]; self.p += 8
        assert self.u8() == 1
        return ver, self.i32()


def spc_offsets(b):
    """[(offset of starty, startx, starty, ID)] of start_pos_characters v8"""
    r = R(b); ver, n = r.header(); assert ver == 8, ver
    out = []
    for _ in range(n):
        cid = r.s(); r.s(); r.s(); r.os(); r.i32(); r.s()
        x = r.f32(); oy = r.p; y = r.f32()
        r.os(); r.os(); r.os(); r.u8(); r.os(); r.u8(); r.u8(); r.i32(); r.os(); r.os(); r.i32(); r.os(); r.os(); r.os(); r.u8()        # v8 as stored: no legacy_override
        out.append((oy, x, y, cid))
    assert r.p == len(b), (r.p, len(b))
    return out


def aqu_offsets(b):
    r = R(b); ver, n = r.header(); out = []
    for _ in range(n):
        r.os(); x = r.f32(); oy = r.p; y = r.f32(); r.f32(); rk = r.s(); r.f32()
        out.append((oy, x, y, rk))
    assert r.p == len(b), (r.p, len(b))
    return out


def pla_offset(b, key=b'xiyu_attila_map'):
    k = b.index(b'\x0f\x00' + key) + 2 + len(key)
    w, h, border = struct.unpack_from('<3i', b, k)
    minx, maxx, miny, maxy = struct.unpack_from('<4f', b, k + 12)
    assert (w, h) == (750, 600) and minx == 0 and miny == 0, (w, h, minx, miny)
    return k + 24, dict(minx=minx, maxx=maxx, miny=miny, maxy=maxy)


def put_f32(b, off, v): struct.pack_into('<f', b, off, v)


def shift_spc(b, n):
    b = bytearray(b); rows = spc_offsets(b); moved = 0
    for oy, x, y, _ in rows:
        if x == 0 and y == 0: continue
        put_f32(b, oy, y + n); moved += 1
    return bytes(b), {'rows': len(rows), 'moved': moved, 'max_starty_before': max(r[2] for r in rows)}


def shift_aqu(b, dy):
    b = bytearray(b); rows = aqu_offsets(b)
    for oy, x, y, _ in rows: put_f32(b, oy, y + dy)
    return bytes(b), {'rows': len(rows)}


def shift_pla(b, maxy):
    b = bytearray(b); off, v = pla_offset(b); put_f32(b, off, maxy)
    return bytes(b), {'before': v, 'maxy_after': maxy}


def read_table(pk, path, fallback=True):
    e = pk.get(path)
    if e: return pk.read(e), pk.path
    if fallback:
        d = Pack(DATA); return d.read(d.get(path)), DATA
    raise SystemExit('%s not in %s' % (path, pk.path))


def selftest(pack_path, n):
    pk = Pack(pack_path); rep = {}
    b, src = read_table(pk, T_SPC, False); s, info = shift_spc(b, n)
    back = bytearray(s)
    for oy, x, y, _ in spc_offsets(s):
        if not (x == 0 and y == 0): put_f32(back, oy, y - n)
    rep['start_pos_characters'] = dict(info, unshift_identical=bytes(back) == b, changed_bytes=sum(1 for i in range(len(b)) if b[i] != s[i]))
    b, src = read_table(pk, T_AQU); s, info = shift_aqu(b, n * KY)
    back = bytearray(s)
    for oy, x, y, _ in aqu_offsets(s): put_f32(back, oy, y - n * KY)
    rep['aqueducts'] = dict(info, source=os.path.basename(src), unshift_max_err=max(abs(a[2] - c[2]) for a, c in zip(aqu_offsets(bytes(back)), aqu_offsets(b))))
    try:
        b, src = read_table(pk, T_PLA, False); s, info = shift_pla(b, PLAYABLE_MAXY0 + n * KY)
        rep['playable_areas'] = dict(info, others_identical=sum(1 for i in range(len(b)) if b[i] != s[i]) <= 4)
    except SystemExit as e:
        rep['playable_areas'] = str(e)
    print(json.dumps(rep, indent=1, default=str))
    ok = rep['start_pos_characters']['unshift_identical'] and rep['aqueducts']['unshift_max_err'] < 1e-3
    print('SELFTEST', 'PASS' if ok else 'FAIL'); return ok


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('pack'); ap.add_argument('outdir', nargs='?')
    ap.add_argument('--rows', type=int, default=N_DEFAULT); ap.add_argument('--only'); ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if selftest(a.pack, a.rows) else 1)
    pk = Pack(a.pack); rep = {}
    jobs = {'start_pos': (T_SPC, lambda b: shift_spc(b, a.rows), False), 'aqueducts': (T_AQU, lambda b: shift_aqu(b, a.rows * KY), True),
            'playable': (T_PLA, lambda b: shift_pla(b, PLAYABLE_MAXY0 + a.rows * KY), False)}
    for name, (path, fn, fb) in jobs.items():
        if a.only and a.only != name: continue
        try:
            b, src = read_table(pk, path, fb)
        except SystemExit as e:
            rep[name] = 'skipped: %s' % e; continue
        out, info = fn(b)
        dst = os.path.join(a.outdir, *path.split('\\')); os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(out); rep[name] = dict(info, source=src, written=dst)
    json.dump(rep, open(os.path.join(a.outdir, 'shift_db_report_%s.json' % (a.only or 'all')), 'w'), indent=1, default=str)
    print(json.dumps(rep, indent=1, default=str))


if __name__ == '__main__':
    main()

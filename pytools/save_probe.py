#!/usr/bin/env python3
"""save_probe.py — campaign-save / startpos analysis probe for milestone verification.

Usage:
    python3 save_probe.py <file.save|startpos.esf> [--json out.json] [--faction FACTION_KEY]

Parses a Total War: ATTILA CAAB (magic `CA AB 00 00`) ESF file — either a campaign
save (.save) or a startpos.esf — and prints:

  1. file type guess (startpos vs save) + campaign key + local/player faction
  2. turn number (honest: candidates are reported, nothing is invented)
  3. faction table: key / treasury / owned-region count
  4. totals: factions, land regions, provinces, sea regions
  5. optional --faction detail: characters, armies (military forces), settlements

Verified node paths (vanilla GC startpos + real autosave, 2026-10; see
ref/esf-v2-caab-spec.md §6–§7 and out/gate1/saveprobe_report.md):

  outer root        CAMPAIGN_STARTPOS v13 (startpos) | CAMPAIGN_SAVE_GAME v13 (save)
                    └ COMPRESSED_DATA → LZMA1, decompress with FORMAT_ALONE trick
  inner root        startpos: CAMPAIGN_STARTPOS / {SAVE_GAME_HEADER, CAMPAIGN_PREOPEN_MAP_INFO, CAMPAIGN_ENV}
                    save:     CAMPAIGN_SAVE_GAME / {BUILD, SAVE_GAME_HEADER, CAMPAIGN_ENV}
  campaign key      CAMPAIGN_ENV/CAMPAIGN_SETUP           group0 value[0] (string, e.g. 'main_attila')
  local faction     CAMPAIGN_ENV/CAMPAIGN_SETUP_LOCAL     group0 value[0] (faction key)
  calendar          CAMPAIGN_ENV/CAMPAIGN_MODEL/CAMPAIGN_CALENDAR/DATE → year (u16)
  turn candidate    CAMPAIGN_ENV/CAMPAIGN_MODEL           group0 value[4]
                    (0 in a fresh startpos, 120 in the 160-game-years-old autosave;
                     no node named *turn* holds an explicit counter — reported as such)
  world             CAMPAIGN_ENV/CAMPAIGN_MODEL/WORLD
  factions          WORLD/FACTION_ARRAY → FACTION v76 records (118 in GC)
                    FACTION group0 value[1]      = faction key (string)
                    FACTION/FACTION_ECONOMICS group0 value[1] = treasury (int)
                    FACTION/CHARACTER_ARRAY → CHARACTER records
                    FACTION/ARMY_ARRAY → MILITARY_FORCE records (yes, named MILITARY_FORCE)
  regions           WORLD/REGION_MANAGER/REGIONS_ARRAY → REGION v21 records (186 in GC)
                    REGION group0 value[1]  = region key (string)
                    REGION group0 value[11] = owner faction key (string)
                    REGION/SETTLEMENT group0 value[2] = 'settlement:<region_key>'
  provinces         WORLD/PROVINCE_MANAGER/PROVINCE_ARRAY → PROVINCE v4 records (62 in GC)
  sea regions       WORLD/SEA_REGION_MANAGER/SEA_REGIONS_BLOCK → one nested group per
                    sea region, each [region-key value, SEA_REGION record] (25 in GC)

Pure stdlib. ESF parsing is delegated to the esftree module (CAAB port of
rpfm 5.3.2 read_node) at out/s1b_judgement_20261028/tools/esftree.py.
"""
import argparse
import json
import lzma
import os
import pathlib
import struct
import sys

sys.setrecursionlimit(300000)

_HERE = pathlib.Path(__file__).resolve()
_TOOLS = pathlib.Path(os.environ.get('ESFTREE_DIR') or
                      _HERE.parents[1] / 'out' / 's1b_judgement_20261028' / 'tools')
sys.path.insert(0, str(_TOOLS))
try:
    import esftree  # noqa: E402
except ImportError as exc:  # pragma: no cover
    sys.exit(f'save_probe: cannot import esftree from {_TOOLS}: {exc}\n'
             f'  (set ESFTREE_DIR to a directory containing esftree.py)')


# ----------------------------------------------------------------- tree utils

def find(n, name):
    """Yield every record node named `name` below n (depth-first)."""
    if n[0] != 'R':
        return
    if n[1] == name:
        yield n
    for g in n[4]:
        for c in g:
            yield from find(c, name)


def child(n, name):
    """Direct child record named `name` of node n, or None."""
    if n[0] != 'R':
        return None
    for g in n[4]:
        for c in g:
            if c[0] == 'R' and c[1] == name:
                return c
    return None


def vals(n):
    """Scalar values of a record's first group."""
    return [c[2] for c in n[4][0] if c[0] == 'V']


def str_at(n, idx):
    """String value at index idx of record n's first group, else None."""
    v = vals(n)
    return v[idx] if len(v) > idx and isinstance(v[idx], str) else None


def int_at(n, idx):
    v = vals(n)
    return v[idx] if len(v) > idx and isinstance(v[idx], (int, float)) else None


def inner_root(e):
    """Unwrap COMPRESSED_DATA (LZMA1) if present; return the authoritative tree root.

    Both ATTILA startpos (shell = index copy + compressed authority copy) and the
    Feral-produced .save files wrap the real tree in one COMPRESSED_DATA record:
        COMPRESSED_DATA/{U8_ARRAY payload, COMPRESSED_DATA_INFO/{U32 size, U8_ARRAY props5}}
    """
    for cd in find(e.root, 'COMPRESSED_DATA'):
        data = bytes(cd[4][0][0][2])
        info = cd[4][0][1]
        ln = info[4][0][0][2]
        magic = bytes(info[4][0][1][2])
        raw = lzma.decompress(magic[:5] + struct.pack('<Q', ln) + data,
                              format=lzma.FORMAT_ALONE)
        return esftree.ESF(data=raw).root, len(raw)
    return e.root, None


# ------------------------------------------------------------------ extraction

def load(path):
    """Parse a .save / startpos.esf into a report dict. Never mutates the file."""
    p = pathlib.Path(path)
    blob = p.read_bytes()
    if blob[:4] != b'\xca\xab\x00\x00':
        raise SystemExit(f'save_probe: {p}: not a CAAB ESF file (magic {blob[:4]!r})')
    e = esftree.ESF(path=str(p))
    outer_name, outer_ver = e.root[1], e.root[2]
    root, inner_len = inner_root(e)

    ftype = {'CAMPAIGN_STARTPOS': 'startpos', 'CAMPAIGN_SAVE_GAME': 'save'}.get(outer_name)
    if ftype is None:
        ftype = 'unknown'

    rep = {
        'file': str(p),
        'bytes': len(blob),
        'file_type': ftype,
        'outer_root': f'{outer_name} v{outer_ver}',
        'compressed_inner_bytes': inner_len,
        'esf_parse_ok': bool(e.nodes_end_ok),
    }

    # campaign env / model / world -------------------------------------------
    env = child(root, 'CAMPAIGN_ENV')
    setup = child(env, 'CAMPAIGN_SETUP') if env else next(find(root, 'CAMPAIGN_SETUP'), None)
    setup_local = child(env, 'CAMPAIGN_SETUP_LOCAL') if env else None
    model = child(env, 'CAMPAIGN_MODEL') if env else next(find(root, 'CAMPAIGN_MODEL'), None)
    world = child(model, 'WORLD') if model else next(find(root, 'WORLD'), None)

    rep['campaign_key'] = str_at(setup, 0) if setup is not None else None
    rep['local_faction'] = str_at(setup_local, 0) if setup_local is not None else None

    # turn --------------------------------------------------------------------
    # No record in either file is an explicit "current turn" counter. Two honest
    # candidates are extracted: CAMPAIGN_MODEL group0 value[4] (0 in every fresh
    # startpos probed so far, 120 in the autosave) and the calendar DATE year
    # (u16; 1147 in the vanilla startpos — the GC 395 AD start in ab-urbe-condita
    # style encoding, 1307 in the autosave => +160 game years).
    turn_val = int_at(model, 4) if model is not None else None
    cal = child(model, 'CAMPAIGN_CALENDAR') if model is not None else None
    date = child(cal, 'DATE') if cal is not None else None
    cal_year = int_at(date, 0) if date is not None else None
    rep['turn'] = {
        'value': turn_val,
        'calendar_year': cal_year,
        'explicit_turn_node': False,
        'note': ('no node explicitly stores a turn number; CAMPAIGN_MODEL[4] is 0 in '
                 'fresh startpos files and >0 in the probed save; calendar DATE year '
                 'is game-date, not turn'),
    }

    # save-game header flavour (saves: season/portrait; harmless for startpos) --
    hdr = child(root, 'SAVE_GAME_HEADER')
    if hdr is None:
        hdr = child(e.root, 'SAVE_GAME_HEADER')
    hv = vals(hdr) if hdr is not None else []
    rep['header'] = {
        'faction': hv[0] if hv and isinstance(hv[0], str) else None,
        'year': hv[3] if len(hv) > 3 and isinstance(hv[3], int) else None,
        'season': hv[4] if len(hv) > 4 and isinstance(hv[4], str) else None,
    }

    # totals ------------------------------------------------------------------
    fa = child(world, 'FACTION_ARRAY') if world else None
    factions = ([c for g in fa[4] for c in g if c[0] == 'R']
                if fa is not None else [])

    ra = child(child(world, 'REGION_MANAGER'), 'REGIONS_ARRAY') if world else None
    regions = ([c for g in ra[4] for c in g if c[0] == 'R']
               if ra is not None else [])

    pa = child(child(world, 'PROVINCE_MANAGER'), 'PROVINCE_ARRAY') if world else None
    provinces = ([c for g in pa[4] for c in g if c[0] == 'R']
                 if pa is not None else [])

    sb = child(child(world, 'SEA_REGION_MANAGER'), 'SEA_REGIONS_BLOCK') if world else None
    sea_keys = []
    if sb is not None:
        for g in sb[4]:
            for c in g:
                if c[0] == 'V' and isinstance(c[2], str):
                    sea_keys.append(c[2])
                    break

    rep['totals'] = {
        'factions': len(factions),
        'regions': len(regions),
        'provinces': len(provinces),
        'sea_regions': len(sea_keys),
    }
    rep['sea_region_keys'] = sea_keys

    # region ownership --------------------------------------------------------
    # REGION group0 value[1] = region key, value[11] = owner faction key
    # (verified on all 186 regions of the vanilla GC startpos and of the autosave;
    # shape-guarded: falls back to 1st/2nd string-typed value if indices move).
    owner_of = {}
    settlement_of = {}
    owner_shape_ok = True
    for r in regions:
        rv = vals(r)
        rkey = rv[1] if len(rv) > 1 and isinstance(rv[1], str) else next(
            (v for v in rv if isinstance(v, str)), None)
        owner = rv[11] if len(rv) > 11 and isinstance(rv[11], str) else None
        if owner is None:
            strs = [v for v in rv if isinstance(v, str)]
            owner = strs[1] if len(strs) > 1 else (strs[0] if strs else None)
            owner_shape_ok = False
        if rkey is not None:
            owner_of[rkey] = owner
            st = child(r, 'SETTLEMENT')
            settlement_of[rkey] = str_at(st, 2) if st is not None else None
    rep['_owner_shape_ok'] = owner_shape_ok

    owned = {}
    for rkey, owner in owner_of.items():
        owned.setdefault(owner, []).append(rkey)
    rep['regions_owned_outside_faction_array'] = {
        k: len(v) for k, v in owned.items() if k not in
        {str_at(f, 1) for f in factions}}

    # faction table -----------------------------------------------------------
    table = []
    for f in factions:
        key = str_at(f, 1)
        eco = child(f, 'FACTION_ECONOMICS')
        # treasury = group-position [1] child of FACTION_ECONOMICS (after the
        # `history` record) — same positional rule as check_treasury.py
        treasury = None
        if eco is not None and len(eco[4][0]) > 1:
            tv = eco[4][0][1]
            if tv[0] == 'V' and isinstance(tv[2], (int, float)):
                treasury = tv[2]
        ca = child(f, 'CHARACTER_ARRAY')
        n_chars = sum(len([c for c in g if c[0] == 'R']) for g in ca[4]) if ca else 0
        aa = child(f, 'ARMY_ARRAY')
        n_armies = sum(len([c for c in g if c[0] == 'R']) for g in aa[4]) if aa else 0
        table.append({
            'key': key,
            'treasury': treasury,
            'regions': len(owned.get(key, [])),
            'characters': n_chars,
            'armies': n_armies,
        })
    table.sort(key=lambda t: (-t['regions'], t['key'] or ''))
    rep['factions'] = table
    rep['_owned'] = owned
    rep['_settlement_of'] = settlement_of
    return rep


def faction_detail(rep, key):
    """Extra detail block for --faction: settlements and per-faction counts."""
    fkey = None
    for t in rep['factions']:
        if t['key'] == key:
            fkey = t
            break
    if fkey is None:
        raise SystemExit(f'save_probe: faction {key!r} not in FACTION_ARRAY '
                         f'({rep["totals"]["factions"]} factions)')
    settlements = []
    for rkey in rep['_owned'].get(key, []):
        skey = rep['_settlement_of'].get(rkey) or f'settlement:{rkey}'
        settlements.append(skey)
    return {
        'key': key,
        'treasury': fkey['treasury'],
        'regions_owned': fkey['regions'],
        'characters': fkey['characters'],
        'armies': fkey['armies'],
        'settlements': settlements,
    }


# -------------------------------------------------------------------- printing

def print_report(rep, detail=None):
    w = sys.stdout.write
    w(f'== save_probe ==\n')
    w(f'file: {rep["file"]} ({rep["bytes"]:,} bytes)\n')
    comp = (f', LZMA COMPRESSED_DATA unwrapped: {rep["compressed_inner_bytes"]:,} bytes'
            if rep['compressed_inner_bytes'] else '')
    w(f'type: {rep["file_type"]} (root {rep["outer_root"]}{comp}, '
      f'esf_parse_ok={rep["esf_parse_ok"]})\n')
    w(f'campaign: {rep["campaign_key"]}   local/player faction: {rep["local_faction"]}\n')
    t = rep['turn']
    w(f'turn: value={t["value"]}  calendar_year={t["calendar_year"]}  '
      f'explicit_turn_node={t["explicit_turn_node"]}\n')
    w(f'  note: {t["note"]}\n')
    h = rep['header']
    if h.get('faction') or h.get('season'):
        w(f'save header: faction={h.get("faction")} year={h.get("year")} '
          f'season={h.get("season")!r}\n')
    tt = rep['totals']
    w(f'totals: factions={tt["factions"]} regions={tt["regions"]} '
      f'provinces={tt["provinces"]} sea_regions={tt["sea_regions"]}\n')
    if not rep['_owner_shape_ok']:
        w('warning: some REGION nodes lacked the expected value layout; '
          'owner fallback used\n')
    out = rep.get('regions_owned_outside_faction_array')
    if out:
        w(f'regions owned by non-FACTION_ARRAY owners: {out}\n')

    w(f'\nfaction table ({len(rep["factions"])} rows: key / treasury / regions'
      f' [characters/armies]):\n')
    for t2 in rep['factions']:
        w(f'  {t2["key"] or "?":40s} {t2["treasury"]!s:>10s} '
          f'{t2["regions"]:>3d}  [{t2["characters"]}/{t2["armies"]}]\n')

    if detail:
        w(f'\nfaction detail {detail["key"]}:\n')
        w(f'  treasury:      {detail["treasury"]}\n')
        w(f'  regions owned: {detail["regions_owned"]}\n')
        w(f'  characters:    {detail["characters"]}\n')
        w(f'  armies:        {detail["armies"]} '
          f'(MILITARY_FORCE records in ARMY_ARRAY)\n')
        w(f'  settlements:   {len(detail["settlements"])}\n')
        for s in detail['settlements']:
            w(f'    {s}\n')


def main():
    ap = argparse.ArgumentParser(
        description='Probe an ATTILA campaign save / startpos.esf '
                    '(factions, treasury, region ownership, turn evidence).')
    ap.add_argument('file', help='path to .save or startpos.esf (read-only)')
    ap.add_argument('--json', metavar='OUT', help='also write machine-readable JSON')
    ap.add_argument('--faction', metavar='KEY',
                    help='faction key for a detail block (characters/armies/settlements)')
    args = ap.parse_args()

    rep = load(args.file)
    detail = faction_detail(rep, args.faction) if args.faction else None

    print_report(rep, detail)

    if args.json:
        dump = {k: v for k, v in rep.items() if not k.startswith('_')}
        if detail:
            dump['faction_detail'] = detail
        out = pathlib.Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(dump, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'json written: {out}', file=sys.stderr)


if __name__ == '__main__':
    main()

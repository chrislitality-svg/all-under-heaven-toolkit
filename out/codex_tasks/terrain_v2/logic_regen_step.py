#!/usr/bin/env python3
"""v2 east map: the ONE logic regeneration pass (control ruling 12-03). Runs once, after every step that edits the logic hexes
(water/banks/fords from coast-steps, roads from roads_rivers_step.py --masks-only, ridge/heights impassable cells).

usage: logic_regen_step.py BASE_X OUT_X --base-hex H0 --base-ppdsrc P0 --hex H1 --ppdsrc P1 [--flips FLIPS.csv] [--no-fix1]
                           [--work DIR] [--keep-work]

  BASE_X     x pack whose logic members (map_data, pathfinding.ppd, hlp_data, startpos) match H0 / P0
  H0 / P0    the logic hexes behind BASE_X (map.hex, ppd source hex); H0's road mask must equal BASE_X map_data byte 5
  H1 / P1    the same two hexes after the mask-writing steps (only cells at hex col >= 940 may differ; slots, regions fixed)
  --flips    sea<->land flips already applied to H1/P1 by flip_hex.py (c42 flips.csv); their map_data side is done here
  --no-fix1  do not re-apply the 12-02 FIX1 4-cell ppd splice (skipped automatically when a mask step edited FIX1's ring)

Steps (first failure stops; last line LOGIC_REGEN_DONE <sha8> | LOGIC_REGEN_FAIL <step>: <why>):
  1 checks   holds, disk >= 42 GB, output absent; base consistency; H0->H1 / P0->P1 diffs east of col 940 only, same
             passability/bridge/kind/road changes in both hexes, no slot or region change (region flips need a map_data
             region patch: not supported here, FAIL)
  2 cells    cells.csv (col,row,change = block|open|kind|bridge|road|river); river = hex b[4] & 0x3F (river_bits.py)
  3 ppd      c42 ppd.sh on P1 -> new.regen.ppd [-> FIX1 splice]; REACH10 failing 0 (from ppd.sh)
  4 map_data region links from the new ppd (ridges links.py apply, pre-flip regions) [-> --flips: c42 patch_map]
             -> byte 5 = H1 road mask, byte 6 = H1 river mask (only bytes 5/6 may change, checked)
  5 hlp      only when passability changed: ridges hlp_delta.py on the passability cells -> HLP_DELTA PASS
  6 pack     swap map_data / ppd [/ hlp] into BASE_X; startpos HLP splice (splice_hlp.py) when hlp changed
  7 gates    hlp_gate; gates_post.py attack (POST_HEX = H1): no town OK -> not OK vs the release
Unchanged members stay byte-identical (heights, tile_list, markers, trees ...).
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[2])  # repo root
import argparse
import csv
import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
R = Path(_AUH_ROOT + '')
PY6 = str(R / 'out/build/east_geo_r6/.pyenv/bin/python')
PY = str(R / 'out/build/east_geo/.pyenv/bin/python3')
RT = R / 'out/codex_tasks/ridges_1203/tools'
PPD_SH = R / 'out/codex_tasks/c42_editor_v2/out/buildlib/ppd.sh'
HLPGATE = R / 'out/build/east_geo/w23/saveload/hlpfix/hlp_gate.py'
SPLICE = R / 'out/build/east_geo/w23/saveload/hlpfix/splice_hlp.py'
GPOST = R / 'out/release/post_beta/map/gates_post.py'
CM = 'campaign_maps\\xiyu_attila_map\\'
SP = 'campaigns\\main_attila\\startpos.esf'
HOLDS = [R / 'out/build/east_geo/w23/USER_HOLD', R / 'out/build/east_geo/w23/HOLD_GAME', R / 'out/build/east_geo_r6/w23/USER_HOLD',
         R / 'out/build/east_geo_r6/w23/HOLD_GAME']
C0 = 940
FIX1_CELLS = [(1625, 449), (1625, 450), (1626, 450), (1626, 451)]
step = 'start'


def say(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def fail(why):
    print(f'LOGIC_REGEN_FAIL {step}: {why}', flush=True)
    sys.exit(1)


def sha(p, n=64):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 24), b''):
            h.update(b)
    return h.hexdigest()[:n]


def run(cmd, log=None, env=None, ok_tail=None, ok_any=None):
    say('$', ' '.join(str(c) for c in cmd)[:240])
    p = subprocess.run([str(R / 'tools/watchdog/heavy.sh')] + [str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, env=env)
    if log:
        Path(log).write_text(p.stdout)
    lines = p.stdout.strip().splitlines()
    tail = lines[-1] if lines else ''
    bad = p.returncode != 0 or (ok_tail and ok_tail not in tail) or (ok_any and not any(ok_any in ln for ln in lines))
    if bad:
        print(p.stdout[-3000:])
        fail(f'{Path(str(cmd[1])).name} rc={p.returncode} tail={tail[:200]}')
    return p.stdout


def wait_holds():
    for _ in range(60):
        if not any(h.exists() for h in HOLDS):
            return
        say('hold present, waiting 60 s')
        time.sleep(60)
    fail('hold still present after 60 min')


def hex_arr(path):
    sys.path.insert(0, str(R / 'out/codex_tasks/c42_editor_v2/out/source'))
    from hexbuild_1016 import MapHex16
    hx = MapHex16.load(path)
    return np.frombuffer(hx.cells, 'u1').reshape(880, 2040, 16).copy()


def fields(a):
    """the logic fields the mask-writing steps may change, and the ones they may not."""
    return {
        'kind': a[..., 0] & 3,
        'region': (a[..., 1].astype(np.int32) << 5) | (a[..., 0] >> 3),
        'impass': (a[..., 2] >> 3) & 1,
        'slot': a[..., 2] >> 4,
        'bridge': a[..., 3] >> 7,
        'road': (a[..., 3] & 0x7E) >> 1,
        'river': a[..., 4] & 0x3F,
    }


def cell_changes(a0, a1, label, flips=()):
    f0, f1 = fields(a0), fields(a1)
    anyd = np.any(a0 != a1, axis=2)
    if anyd[:, :C0].any():
        fail(f'{label}: cells changed west of hex col {C0}: {int(anyd[:, :C0].sum())}')
    fl = np.zeros(anyd.shape, bool)
    for q, r in flips:
        fl[r, q] = True
    for k in ('slot', 'region'):
        nd = int(((f0[k] != f1[k]) & ~fl).sum())
        if nd:
            fail(f'{label}: {k} changed on {nd} cells outside --flips (town slots / region flips are not a mask edit)')
    for r, q in zip(*np.nonzero(fl & (f0['region'] == f1['region']) & (f0['kind'] == f1['kind']))):
        fail(f'{label}: flip cell {(int(q), int(r))} has the same region and class in H0 and H1 (flip_hex.py not applied?)')
    ch = {}
    for k in ('impass', 'kind', 'bridge', 'road', 'river'):
        for r, q in zip(*np.nonzero(f0[k] != f1[k])):
            q, r = int(q), int(r)
            if k == 'impass':
                tag = 'block' if f1[k][r, q] else 'open'
            else:
                tag = k
            ch.setdefault((q, r), set()).add(tag)
    return ch


def write_byte5(md_in, road, out, river=None):
    """map_data grid byte 5 := road mask, byte 6 := river mask (880x2040, = hex b[4] & 0x3F, checked on vanilla:
    10,770 of 10,770 west cells equal) on hex col >= 940; round-trip and verify; only bytes 5 and 6 may change."""
    sys.path[:0] = [str(R / 'tools'), str(R / 'pytools')]
    import t1_mapdata as M
    raw = Path(md_in).read_bytes()
    model = M.MapDataModel(M.parse_esf(raw))
    if M.write_esf(model.doc) != raw:
        fail('map_data does not round-trip')
    g = np.frombuffer(model.grid, 'u1').reshape(model.h, model.w, 7)
    before = g.copy()
    want = before[..., 5].copy()
    want[:, C0:] = road[:, C0:]
    want6 = before[..., 6].copy()
    if river is not None:
        want6[:, C0:] = river[:, C0:]
    n = int((want != before[..., 5]).sum()) + int((want6 != before[..., 6]).sum())
    if n:
        g[..., 5] = want
        g[..., 6] = want6
        data = bytes(model.grid)
        node = model.grid_node.kids()[2]
        model.grid_node.groups[0][1][2] = M.VNode(node.marker, data, node.raw[:-len(data)] + data)
    payload = M.write_esf(model.doc)
    if M.write_esf(M.parse_esf(payload)) != payload:
        fail('new map_data does not round-trip')
    chk = M.MapDataModel(M.parse_esf(payload))
    g2 = np.frombuffer(bytes(chk.grid), 'u1').reshape(chk.h, chk.w, 7)
    other = np.ones(7, bool)
    other[5] = other[6] = False
    if (g2[..., other] != before[..., other]).any() or (g2[..., 5] != want).any() or (g2[..., 6] != want6).any() \
            or len(payload) != len(raw):
        fail('byte-5/6 write changed more than bytes 5 and 6')
    Path(out).write_bytes(payload)
    res = M.verify_file(str(out), expect_regions=len(chk.keys()))
    if res['verdict'] != 'PASS':
        fail(f'map_data verify {res}')
    return n


def main():
    global step
    ap = argparse.ArgumentParser()
    ap.add_argument('base')
    ap.add_argument('out')
    ap.add_argument('--base-hex', required=True)
    ap.add_argument('--base-ppdsrc', required=True)
    ap.add_argument('--hex', required=True)
    ap.add_argument('--ppdsrc', required=True)
    ap.add_argument('--no-fix1', action='store_true')
    ap.add_argument('--flips', help='c42 flips.csv already applied to H1/P1 by flip_hex.py: map_data regions patched here')
    ap.add_argument('--work')
    ap.add_argument('--keep-work', action='store_true')
    a = ap.parse_args()
    base, out = Path(a.base).resolve(), Path(a.out).resolve()
    W = Path(a.work).resolve() if a.work else out.parent / ('_regen_work_' + out.stem)
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

    step = 'checks'
    if out.exists():
        fail(f'output exists {out}')
    wait_holds()
    free = shutil.disk_usage(str(out.parent)).free / 2 ** 30
    if free < 42:
        fail(f'disk free {free:.1f} GB < 42')
    if W.exists():
        shutil.rmtree(W)
    (W / 'stage').mkdir(parents=True)
    say('base', base.name, sha(base, 8), 'H0', sha(a.base_hex, 8), 'P0', sha(a.base_ppdsrc, 8), 'H1', sha(a.hex, 8),
        'P1', sha(a.ppdsrc, 8))
    sys.path[:0] = [str(R / 'tools'), str(R / 'pytools')]
    from pack import Pack
    import t1_mapdata as t1
    p = Pack(str(base))
    ents = {e['name'].lower(): e for e in p.entries}
    for name, key in (('map_data.esf', CM + 'map_data.esf'), ('pathfinding.ppd', CM + 'pathfinding.ppd'),
                      ('hlp_data.esf', CM + 'hlp_data.esf'), ('startpos.esf', SP)):
        (W / ('base_' + name)).write_bytes(p.read(ents[key.lower()]))
    p.fh.close()
    md_bytes = (W / 'base_map_data.esf').read_bytes()
    md = t1.MapDataModel(t1.parse_esf(md_bytes))
    g = np.frombuffer(bytes(md.grid), np.uint8).reshape(md.h, md.w, 7)
    H0, P0, H1, P1 = (hex_arr(x) for x in (a.base_hex, a.base_ppdsrc, a.hex, a.ppdsrc))
    for lab, arr in (('H0', H0), ('P0', P0)):
        nd = int((((arr[..., 3] & 0x7E) >> 1) != g[..., 5]).sum())
        if nd:
            fail(f'{lab} road mask differs from BASE_X map_data byte 5 on {nd} cells (not this base\'s logic)')
        nd = int(((arr[..., 4] & 0x3F) != g[..., 6]).sum())
        if nd:
            fail(f'{lab} river mask differs from BASE_X map_data byte 6 on {nd} cells (not this base\'s logic)')
    flips = {}
    if a.flips:
        for x in csv.DictReader(open(a.flips, encoding='utf-8')):
            flips[(int(x['q']), int(x['r']))] = x
    chH = cell_changes(H0, H1, 'map.hex', flips)
    chP = cell_changes(P0, P1, 'ppd source', flips)
    for c_ in flips:
        chH.setdefault(c_, set()).add('flip')
        chP.setdefault(c_, set()).add('flip')
    if chH != chP:
        # 12-04: the base pair itself disagrees on a few cells (hex_r7f vs ppdsrc_101V, e.g. one-cell fragments impassable only in the
        # ppd source). A mask edit that changes one side only and leaves both hexes EQUAL on every logic field there converges them:
        # allowed, tags merged (so the cell counts as a passability change for ppd/hlp). Any other one-sided edit still fails.
        fH1, fP1 = fields(H1), fields(P1)
        keys = ('impass', 'kind', 'bridge', 'road', 'river')
        odd = sorted(c for c in set(chH) | set(chP) if chH.get(c) != chP.get(c))
        conv = [c for c in odd if all(fH1[k][c[1], c[0]] == fP1[k][c[1], c[0]] for k in keys)]
        bad = [c for c in odd if c not in set(conv)]
        if bad:
            fail(f'map.hex and ppd source were edited differently, e.g. {[(c, chH.get(c), chP.get(c)) for c in bad[:8]]}')
        for c in conv:
            u = chH.get(c, set()) | chP.get(c, set())
            chH[c] = set(u)
            chP[c] = set(u)
        say('converged map.hex/ppd source on', len(conv), 'cells (one-sided edit, both equal after):', conv[:12])
    if not chH:
        fail('no logic change between H0 and H1 (nothing to regenerate)')
    counts = {}
    for tags in chH.values():
        for t in tags:
            counts[t] = counts.get(t, 0) + 1
    say('logic changes', len(chH), 'cells', counts)

    step = 'cells'
    pas = {c for c, t in chH.items() if t & {'block', 'open', 'kind', 'bridge', 'flip'}}
    with open(W / 'cells.csv', 'w', newline='') as fp:
        w = csv.writer(fp)
        w.writerow(['col', 'row', 'change'])
        for (q, r), tags in sorted(chH.items()):
            w.writerow([q, r, '+'.join(sorted(tags))])
    with open(W / 'cells_pass.csv', 'w', newline='') as fp:
        w = csv.writer(fp)
        w.writerow(['col', 'row', 'change'])
        for q, r in sorted(pas):
            tags = chH[(q, r)]
            w.writerow([q, r, 'block' if 'block' in tags else 'open' if 'open' in tags else '+'.join(sorted(tags))])

    step = 'ppd'
    wait_holds()
    shutil.copyfile(a.ppdsrc, W / 'stage/ppdsrc_101V.hex')
    env = dict(os.environ, R=str(R))
    # ppd.sh re-checks holds and free disk (>= 40 GiB) between its sub-steps and exits 1 silently when the shared disk dips;
    # wait for 42 GiB / no hold and retry (3 tries) instead of failing the whole regen on another session's disk use
    for attempt in range(3):
        for _ in range(60):
            if shutil.disk_usage(str(W)).free / 2 ** 30 >= 42 and not any(h.exists() for h in HOLDS):
                break
            say('ppd: waiting for disk >= 42 GiB and no hold (60 s)')
            time.sleep(60)
        for f in (W / 'stage').glob('new.*'):
            f.unlink()
        p_ = subprocess.run([str(R / 'tools/watchdog/heavy.sh'), 'bash', str(PPD_SH), str(W / 'stage'), 'new'],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
        (W / 'ppd.log').write_text(p_.stdout)
        if p_.returncode == 0:
            break
        free_ = shutil.disk_usage(str(W)).free / 2 ** 30
        if free_ >= 40 and not any(h.exists() for h in HOLDS):
            print(p_.stdout[-3000:])
            fail(f'ppd.sh rc={p_.returncode} with disk {free_:.1f} GiB and no hold (a real failure, not the disk check)')
        say(f'ppd.sh stopped by its disk/hold check (free {free_:.1f} GiB), try {attempt + 1}/3')
    else:
        fail('ppd.sh stopped by the disk/hold check 3 times')
    rl = [ln for ln in (W / 'ppd.log').read_text().splitlines() if ln.startswith('REACH10')]
    if not rl or ' failing 0' not in rl[-1]:
        fail('reach_gate10: ' + (rl[-1] if rl else 'no REACH10 line in ppd.log'))
    say(rl[-1])
    ppd = W / 'stage/new.regen.ppd'
    if not a.no_fix1:
        near = {(q + dq, r + dr) for q, r in FIX1_CELLS for dq in (-1, 0, 1) for dr in (-1, 0, 1)}
        hit = sorted(near & pas)
        if hit:
            # coast-steps (12-03) moved the FIX1 fix into the hex itself (延津 cells are beach there): an earlier mask step that
            # edits the FIX1 ring owns 延津 now, and REACH10 above already proved every region reachable on the regenerated ppd
            say(f'FIX1 ring edited by an earlier mask step {hit[:6]}: splice skipped (that step owns 延津; REACH10 failing 0)')
            a.no_fix1 = True
    if not a.no_fix1:
        run([PY6, '-B', RT / 'fix1_splice.py', ppd, W / 'base_pathfinding.ppd', W / 'stage/new.fix1.ppd'],
            log=W / 'fix1.log', ok_tail='FIX1_SPLICED')
        ppd = W / 'stage/new.fix1.ppd'
    say('ppd', sha(ppd, 8))

    step = 'map_data'
    # 1 region links from the new ppd, measured on the PRE-flip regions (flipped cells are sea there: links.py leaves them
    #   to patch_map, so nothing is counted twice)
    md_links = W / 'map_data_links.esf'
    run([PY6, '-B', RT / 'links.py', 'apply', W / 'base_map_data.esf', W / 'base_pathfinding.ppd', ppd, md_links],
        log=W / 'links.log', ok_tail='MAP_VERIFY PASS')
    # 2 flips: c42 patch_map (region ids from the donor, region/area cell counts and bounds, local contact weights)
    md_flip = md_links
    if flips:
        fd = W / 'flipmd'
        fd.mkdir()
        shutil.copyfile(md_links, fd / 'map_data.esf')
        shutil.copyfile(a.hex, fd / 'h1.hex')
        sys.path[:0] = [str(R / 'out/codex_tasks/c42_editor_v2/out/buildlib'), str(R / 'out/codex_tasks/c42_editor_v2/out/source')]
        import logic as C42
        C42.BASE_HEX = Path(a.base_hex).resolve()
        C42.NEW_HEX = 'h1.hex'
        import contextlib
        import io
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                C42.patch_map(fd, flips)
        except Exception as e:
            (W / 'flip_map.log').write_text(buf.getvalue() + f'\n{e!r}\n')
            fail(f'patch_map: {e!r}')
        (W / 'flip_map.log').write_text(buf.getvalue())
        if 'MAP_VERIFY PASS' not in buf.getvalue():
            fail('patch_map: no MAP_VERIFY PASS')
        md_flip = fd / 'map_data_new.esf'
    # 3 byte 5 = H1 road mask on every cell (last, so roads laid on flipped cells are kept)
    md_new = W / 'map_data_new.esf'
    nroad = write_byte5(md_flip, (H1[..., 3] & 0x7E) >> 1, md_new, river=H1[..., 4] & 0x3F)
    say('map_data', sha(md_new, 8), 'road byte cells changed', nroad, 'flips', len(flips))

    step = 'hlp'
    hlp_new = None
    if pas:
        hlp_new = W / 'hlp_data_new.esf'
        run([PY6, '-B', RT / 'hlp_delta.py', W / 'base_hlp_data.esf', md_new, ppd, W / 'cells_pass.csv', hlp_new],
            log=W / 'hlp_delta.log', ok_tail='HLP_DELTA PASS')
        if (W / 'base_hlp_data.esf').read_bytes() == hlp_new.read_bytes():
            hlp_new = None
    say('hlp', 'unchanged' if hlp_new is None else sha(hlp_new, 8))

    step = 'pack'
    tmp = out.with_suffix('.pack.tmp')
    for f in (tmp, W / 'presplice.pack'):
        if f.exists():
            f.unlink()
    swaps = [f'{CM}map_data.esf={md_new}', f'{CM}pathfinding.ppd={ppd}']
    if hlp_new is not None:
        swaps.append(f'{CM}hlp_data.esf={hlp_new}')
        run([PY6, '-B', RT / 'swap_entries.py', base, W / 'presplice.pack'] + swaps, log=W / 'swap.log', ok_tail='SWAP_OK')
        env2 = dict(os.environ, PYTHONPATH=f'{R}/tools:{R}/tools/map11lib:{R}/pytools')
        run([PY6, '-B', SPLICE, W / 'presplice.pack', sha(W / 'presplice.pack', 8), tmp], log=W / 'splice.log', env=env2)
        (W / 'presplice.pack').unlink()
    else:
        run([PY6, '-B', RT / 'swap_entries.py', base, tmp] + swaps, log=W / 'swap.log', ok_tail='SWAP_OK')

    step = 'gates'
    wait_holds()
    run([PY, '-B', HLPGATE, tmp], log=W / 'hlp_gate.log', ok_tail='HLP_GATE PASS')
    env3 = dict(os.environ, POST_LOGIC_REF=str(tmp), POST_HEX=str(Path(a.hex).resolve()), POST_HEX_SHA=sha(a.hex))
    run([PY, '-B', GPOST, 'attack', tmp, W / 'attack'], log=W / 'attack.log', env=env3, ok_any='ATTACK_PRECHECK_PASS')
    say([ln for ln in (W / 'attack.log').read_text().splitlines() if 'ATTACK_PRECHECK' in ln][-1][:220])
    os.replace(tmp, out)
    if not a.keep_work:
        for f in ('stage/ppdsrc_101V.hex', 'base_pathfinding.ppd', 'base_startpos.esf', 'base_map_data.esf'):
            if (W / f).exists():
                (W / f).unlink()
    print(f'LOGIC_REGEN_DONE {sha(out, 8)}', flush=True)


if __name__ == '__main__':
    main()

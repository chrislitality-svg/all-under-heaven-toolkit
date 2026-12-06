#!/usr/bin/env python3
"""v2 east map step: road network + small-river network (MAP_STYLE_V2 rules 5 and 7). Runs AFTER heights and water/banks/fords.

usage:
  pipeline (control ruling 12-03: one shared logic regen after every mask step):
    roads_rivers_step.py BASE_X OUT_X --hex H --ppdsrc P --masks-only --hex-out H2 --ppdsrc-out P2 [--rivers DIR] [--work DIR]
      writes the road mask into copies of both logic hexes (H2, P2) and the road/river art into OUT_X's terrain.tile_list.
      OUT_X keeps BASE_X's logic members; terrain_v2/logic_regen_step.py regenerates ppd/map_data/HLP once, later.
  private test (one step on its own, e.g. on 52199c7c):
    roads_rivers_step.py BASE_X OUT_X --hex H --ppdsrc P [--rivers DIR] [--no-fix1] [--work DIR] [--keep-work] [--waive NAME]
      = the masks-only run, then logic_regen_step.py on its output (H/P -> H2/P2 in the work dir).

  BASE_X     the x pack after heights + water/banks (52199c7c now, the v2 base later)
  --hex      the logic map.hex for BASE_X as it stands after the earlier mask steps
  --ppdsrc   the ppd source hex for BASE_X, same stage
  --rivers   roads_rivers/rivers/ (plan_rivers.py + apply_rivers.py + river_gate.py); omitted = rivers untouched
  --waive    a required link (required_links.csv) that may fail on this base (test bases only, e.g. 潼关 on 52199c7c)

Steps (first failure stops; last line ROADS_RIVERS_DONE <sha8> | ROADS_RIVERS_FAIL <step>: <why>):
  1 checks   holds, disk, output absent; both hexes carry the same road mask
  1a flips   --region-flips CSV (repeatable): land->land region moves (straight borders), flip_hex.py on both hexes, rows
             copied to --flips-out for the shared logic_regen; after the masks (4c) roads_rivers/borders/border_art.py redraws
             main_attila_lookup.tga + display/borders/borders.pbd from the final hex into OUT (12-04 M3 B01: logic_regen does not
             touch them, so the drawn border stayed on the old straight line)
  1b pass    --pass-cells CSV (repeatable): terrain_v2/pass_cells.py opens/blocks cells in both hexes first (no region split)
  2 logic    roads_rivers/road_logic.py: every town linked, required links (潼关), neighbour shortcuts, fords used,
             0 dead ends / orphans / duplicates, ppd tracer covers the network -> road_mask_new.npy
  3 masks    mask -> H2 and P2 (apply_road_mask.py: only bits 1-6 of byte 3, only hex col >= 940)
  [4b river_bits  --river-bits: river_bits.py writes vanilla river chains (b[4] & 0x3F) under the river decals into H2/P2]
  4 art      [rivers: plan + apply] -> road_art.py (thin `roads` pieces, vanilla climate rule; rule 7 joins: endpieces at
             towns, junction pieces, river_crossing pieces where a road meets a river) -> OUT_X tile_list
  5 gates    gate_roads.py on H2 + the new tile_list (logic L1-L6, required links R1, art A1-A4); special_gate.py (crossing /
             endpiece / junction ports meet their neighbours at vanilla's rate, rule 7) [+ river_gate]
  [6 regen   private test only: logic_regen_step.py BASE=masks pack, H/P -> H2/P2]
roads_rivers_step_r3.py (12-04, roads.pins r3): copy of roads_rivers_step.py (r2, pinned, unchanged) with
  * --keep-course LIST / --keep-from JSON passed to plan_rivers.py (cliff d9 final river courses frozen as kept courses)
  * --special-allow CSV: special_gate_r3.py with a named allowance (12-04: 6 adjacent-crossing pairs on planner rivers the
    d9 heights moved, crossing piece fit loose; any other unmet crossing still fails)
  * border_art.py runs as a check only (FLIP_PIXEL_MISMATCH, into $WORK); lookup / borders.pbd are no longer swapped into OUT
    (map-assemble chain step 7a redraws them after the last logic step)
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[2])  # repo root
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RR = HERE / 'roads_rivers'
R = Path(_AUH_ROOT + '')
PY6 = str(R / 'out/build/east_geo_r6/.pyenv/bin/python')
SWAP = R / 'out/codex_tasks/ridges_1203/tools/swap_entries.py'
TL = 'terrain\\campaigns\\xiyu_attila_map\\terrain.tile_list'
HOLDS = [R / 'out/build/east_geo/w23/USER_HOLD', R / 'out/build/east_geo/w23/HOLD_GAME']
step = 'start'


def say(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def fail(why):
    print(f'ROADS_RIVERS_FAIL {step}: {why}', flush=True)
    sys.exit(1)


def sha(p, n=64):
    import hashlib
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 24), b''):
            h.update(b)
    return h.hexdigest()[:n]


def run(cmd, log=None, env=None, ok_tail=None):
    say('$', ' '.join(str(c) for c in cmd)[:240])
    p = subprocess.run([str(R / 'tools/watchdog/heavy.sh')] + [str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, env=env)
    if log:
        Path(log).write_text(p.stdout)
    tail = p.stdout.strip().splitlines()[-1] if p.stdout.strip() else ''
    if p.returncode != 0 or (ok_tail and ok_tail not in tail):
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


def main():
    global step
    ap = argparse.ArgumentParser()
    ap.add_argument('base')
    ap.add_argument('out')
    ap.add_argument('--hex', required=True)
    ap.add_argument('--ppdsrc', required=True)
    ap.add_argument('--masks-only', action='store_true')
    ap.add_argument('--hex-out')
    ap.add_argument('--ppdsrc-out')
    ap.add_argument('--rivers')
    ap.add_argument('--no-fix1', action='store_true')
    ap.add_argument('--regen-base-hex', help='private test: logic hexes behind BASE_X when --hex/--ppdsrc already carry '
                                             'earlier mask steps (default: --hex / --ppdsrc)')
    ap.add_argument('--regen-base-ppdsrc')
    ap.add_argument('--flips', help='private test: flips.csv already applied to --hex/--ppdsrc (flip_hex.py), passed to the regen')
    ap.add_argument('--waive', action='append', default=[])
    ap.add_argument('--waive-uphill', action='append', default=[], help='river id whose uphill decals river_gate reports but does not '
                    'fail (test bases only: frozen wall courses or heights pits the heights step has not carved yet)')
    ap.add_argument('--pass-cells', action='append', default=[], help='col,row,pass csv (terrain_v2/pass_cells.py), applied to '
                    '--hex/--ppdsrc before the road plan: heights corridors (潼關), dune cores (鳴沙山); repeatable, in order')
    ap.add_argument('--river-bits', action='store_true', help='also write the vanilla river logic bits (hex b[4], map_data '
                                                              'byte 6) under the river decals (river_bits.py; needs --rivers)')
    ap.add_argument('--region-flips', action='append', default=[], help='c42 flips.csv of land->land region moves (roads_rivers/borders/'
                    'border_flips.py, control 12-04 straight borders), applied to both hexes first (flip_hex.py)')
    ap.add_argument('--flips-out', help='write the applied --region-flips rows here (assemble_post appends $WORK/flips.csv to FLIPS for logic_regen)')
    ap.add_argument('--work')
    ap.add_argument('--keep-work', action='store_true')
    ap.add_argument('--keep-course', help='plan_rivers --keep-course list (r3: d9 final courses)')
    ap.add_argument('--keep-from', help='plan_rivers --keep-from json')
    ap.add_argument('--special-allow', help='r3 (control 12-04): named crossing allowance csv for special_gate_r3.py '
                    '(listed crossing hexes may miss their road port; any other unmet crossing still fails)')
    a = ap.parse_args()
    base, out = Path(a.base).resolve(), Path(a.out).resolve()
    W = Path(a.work).resolve() if a.work else out.parent / ('_rr_work_' + out.stem)
    if a.river_bits and not a.rivers:
        ap.error('--river-bits needs --rivers')
    if a.masks_only and not (a.hex_out and a.ppdsrc_out):
        ap.error('--masks-only needs --hex-out and --ppdsrc-out')
    H2 = Path(a.hex_out).resolve() if a.masks_only else W / 'map_road.hex'
    P2 = Path(a.ppdsrc_out).resolve() if a.masks_only else W / 'ppdsrc_road.hex'
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

    step = 'checks'
    for f in (out, H2, P2) if a.masks_only else (out,):
        if f.exists():
            fail(f'output exists {f}')
    wait_holds()
    free = shutil.disk_usage(str(out.parent)).free / 2 ** 30
    if free < 42:
        fail(f'disk free {free:.1f} GB < 42')
    if W.exists():
        shutil.rmtree(W)
    W.mkdir(parents=True)
    say('base', base.name, sha(base, 8), 'hex', sha(a.hex, 8), 'ppdsrc', sha(a.ppdsrc, 8))
    sys.path[:0] = [str(R / 'tools'), str(R / 'pytools'), str(RR)]
    from pack import Pack
    from roadgraph import Logic
    p = Pack(str(base))
    (W / 'base.tile_list').write_bytes(p.read(p.get(TL)))
    p.fh.close()
    if a.region_flips:
        step = 'region_flips'
        import csv as _csv
        rows, hdr = [], None
        for f in a.region_flips:
            rd = list(_csv.reader(open(f, encoding='utf-8')))
            hdr = hdr or rd[0]
            if rd[0] != hdr:
                fail(f'region flips header differs in {f}')
            rows += rd[1:]
        fl = W / 'region_flips.csv'
        with open(fl, 'w', newline='', encoding='utf-8') as fp:
            _csv.writer(fp, lineterminator='\n').writerows([hdr] + rows)
        hk, pk = W / 'hex_rf.hex', W / 'ppdsrc_rf.hex'
        run([PY6, '-B', HERE / 'flip_hex.py', a.hex, a.ppdsrc, fl, hk, pk], log=W / 'region_flips.log', ok_tail='FLIP_HEX_DONE')
        a.hex, a.ppdsrc = str(hk), str(pk)
        if a.flips_out:
            shutil.copyfile(fl, a.flips_out)
        say('region flips', len(rows), 'cells')
    for k, pc in enumerate(a.pass_cells):
        step = 'pass_cells'
        hk, pk = W / f'hex_pc{k}.hex', W / f'ppdsrc_pc{k}.hex'
        run([PY6, '-B', HERE / 'pass_cells.py', a.hex, a.ppdsrc, Path(pc).resolve(), hk, pk], log=W / f'pass_cells{k}.log',
            ok_tail='PASS_CELLS_DONE')
        a.hex, a.ppdsrc = str(hk), str(pk)
    step = 'checks'
    if (Logic(a.hex).mask != Logic(a.ppdsrc).mask).any():
        fail('the two logic hexes carry different road masks')

    step = 'logic'
    wait_holds()
    run([PY6, '-B', RR / 'road_logic.py', base, a.hex, a.ppdsrc, W / 'plan'], log=W / 'road_logic.log', ok_tail=None)
    mask = W / 'plan/road_mask_new.npy'

    step = 'masks'
    run([PY6, '-B', RR / 'apply_road_mask.py', a.hex, mask, H2])
    run([PY6, '-B', RR / 'apply_road_mask.py', a.ppdsrc, mask, P2])

    step = 'art'
    wait_holds()
    tl_src = W / 'base.tile_list'
    if a.rivers:
        rv = Path(a.rivers).resolve()
        kc = (['--keep-course', a.keep_course] if a.keep_course is not None else []) + \
            (['--keep-from', str(Path(a.keep_from).resolve())] if a.keep_from else [])
        run([PY6, '-B', rv / 'plan_rivers.py', base, W / 'river_edits.json', '--hex', a.hex, '--road-mask', mask] + kc,
            log=W / 'rivers_plan.log')
        run([PY6, '-B', rv / 'apply_rivers_w.py', base, W / 'rivers.tile_list', '--edits', W / 'river_edits.json'],
            log=W / 'rivers_apply.log')
        tl_src = W / 'rivers.tile_list'
    art = [PY6, '-B', RR / 'road_art.py', tl_src, base, H2, mask, W / 'final.tile_list', W / 'road_art.json']
    if a.rivers:
        art += ['--rivers-edits', W / 'river_edits.json']
    run(art, log=W / 'road_art.log', ok_tail=None)
    if 'ROAD_ART' not in (W / 'road_art.log').read_text():
        fail('road_art printed no ROAD_ART line')
    if a.river_bits:
        step = 'river_bits'
        hb, pb = W / 'hex_rbits.hex', W / 'ppdsrc_rbits.hex'
        for f in (hb, pb):
            if f.exists():
                f.unlink()
        run([PY6, '-B', RR / 'river_bits.py', H2, P2, W / 'river_edits.json', hb, pb, '--json', W / 'river_bits.json'],
            log=W / 'river_bits.log', ok_tail='RIVER_BITS_DONE')
        os.replace(hb, H2)
        os.replace(pb, P2)
    swaps = [f'{TL}={W / "final.tile_list"}']
    if a.region_flips:
        step = 'border_art'
        ba = W / 'border_art'
        run([PY6, '-B', RR / 'borders/border_art.py', base, H2, ba, '--flips', W / 'region_flips.csv'],
            log=W / 'border_art.log', ok_tail='BORDER_ART_DONE')
        # r3: check only; the chain's step 7a swaps the redrawn lookup / borders.pbd in after the last logic step
    masks_pack = out if a.masks_only else W / 'x_masks.pack'
    tmp = masks_pack.with_suffix('.pack.tmp')
    if tmp.exists():
        tmp.unlink()
    run([PY6, '-B', SWAP, base, tmp] + swaps, log=W / 'swap.log', ok_tail='SWAP_OK')

    step = 'gates'
    wait_holds()
    gr = [PY6, '-B', RR / 'gate_roads.py', H2, W / 'final.tile_list', '--ppd', '--json', W / 'gate_roads.json']
    for n in a.waive:
        gr += ['--waive', n]
    run(gr, log=W / 'gate_roads.log', ok_tail='ROAD_GATE PASS')
    if a.rivers:
        sg = ([RR / 'rivers/special_gate_r3.py'] + (['--allow', Path(a.special_allow).resolve()] if a.special_allow else [])
              if a.special_allow else [RR / 'rivers/special_gate.py'])
        run([PY6, '-B'] + sg + [W / 'final.tile_list', '--hex', H2, '--base', base, '--json',
             W / 'special_gate.json'], log=W / 'special_gate.log', ok_tail='SPECIAL_GATE PASS')
    else:
        say('special_gate skipped: no --rivers, the base keeps its old off-lattice river/river_crossing art (test runs only)')
    if a.rivers:
        wv = sum((['--waive-uphill', x] for x in a.waive_uphill), []) + (['--edits', W / 'river_edits.json'] if a.waive_uphill else [])
        run([PY6, '-B', Path(a.rivers).resolve() / 'river_gate.py', W / 'final.tile_list', '--hex', H2, '--base', base] + wv,
            log=W / 'river_gate.log', ok_tail='RIVER_GATE PASS')
    os.replace(tmp, masks_pack)
    # control 12-04: rivers the planner could not draw on these heights are listed on the DONE line (BUILD_INFO
    # PENDING_D9_RIVERS) so a strict interim build can never hide them; waived rivers likewise
    tag = ''
    if a.rivers:
        rs = json.load(open(W / 'river_edits.json', encoding='utf-8'))['rivers']
        nd = sorted(k for k, v in rs.items() if v.get('status') != 'drawn')
        say(f'rivers drawn {len(rs) - len(nd)}/{len(rs)}; PENDING_D9_RIVERS {",".join(nd) or "-"}')
        tag = f' rivers {len(rs) - len(nd)}/{len(rs)} PENDING_D9_RIVERS {",".join(nd) or "-"}'
        if a.waive_uphill:
            tag += f' WAIVED_UPHILL {",".join(a.waive_uphill)} (test only)'
    if a.masks_only:
        print(f'ROADS_RIVERS_DONE {sha(out, 8)} hex {sha(H2, 8)} ppdsrc {sha(P2, 8)}{tag}', flush=True)
        return

    step = 'regen'
    cmd = [PY6, '-B', HERE / 'logic_regen_step.py', masks_pack, out, '--base-hex', a.regen_base_hex or a.hex,
           '--base-ppdsrc', a.regen_base_ppdsrc or a.ppdsrc, '--hex', H2, '--ppdsrc', P2, '--work', W / 'regen'] + \
        (['--no-fix1'] if a.no_fix1 else []) + (['--keep-work'] if a.keep_work else []) + \
        (['--flips', a.flips] if a.flips else [])
    run(cmd, log=W / 'regen.log', ok_tail='LOGIC_REGEN_DONE')
    masks_pack.unlink()
    if not a.keep_work:
        for f in (P2,):
            if f.exists():
                f.unlink()
    print(f'ROADS_RIVERS_DONE {sha(out, 8)}{tag}', flush=True)


if __name__ == '__main__':
    main()

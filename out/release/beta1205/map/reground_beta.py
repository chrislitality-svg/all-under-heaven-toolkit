#!/usr/bin/env python3
"""beta1205 unified re-ground (control's fixed order: terrain base -> k48 -> mt deltas -> ONE re-ground).

usage: reground_beta.py IN.pack OUT.pack --chain OFFICIAL.pack [--chain UPSTREAM.pack ...] --report R.json
       (--chain: the upstream map packs this base was built from, oldest first, official x 77986d2c first)

prop_marker.markers only; every other member is copied byte for byte.
  1. Props (城郊道具, fauna, decor ...), every record that is not 長城 (xiyu_gw) and not a k48 wonder: find its twin (same model,
     same matrix apart from y) in each chain pack. Walking back from the newest chain pack while the twin's y equals the base's y
     gives the pack that last SET this y (the anchor); then  y = y_anchor + ground(H_in) - ground(H_anchor).
     So a prop an upstream step deliberately re-grounded or snapped keeps that decision, and a prop nobody touched since the
     official pack follows the terrain change since then. Records with no twin, or whose y matches no chain pack (set by the
     last writer itself), stay as they are (counted). Same ground sampler as east_geo_r6/w23/map11/reground11.py.
  2. 長城: replace_gw_markers() from playercheck1128/final_polish/fix_1201_map_and_gw.py (the r6m tool), loaded by source so the
     long import chain of that file is not needed; its sha256 is printed. When the per-model counts match, the new 394 records are
     written back into the old record slots (so k48's tail records keep their positions and `k48 step --check` can say "already");
     otherwise the function's own strip-and-append output is used and the report says so.
  3. k48 wonders: untouched here; they were placed by the k48 step on this same terrain. The pipeline proves it with `--check`.
If nothing changes, OUT is an APFS clone of IN (byte identical)."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import argparse, ast, csv, hashlib, json, math, os, struct, subprocess, sys, tempfile
from pathlib import Path
import numpy as np

R = Path(_AUH_ROOT + '')
sys.path[:0] = [str(R / 'tools'), str(R / 'out/build/east_geo/w21/detail')]
from pack import Pack, build_pack
import markers as MK

GW_SRC = R / 'out/codex_tasks/playercheck1128/final_polish/fix_1201_map_and_gw.py'
PM = 'terrain\\campaigns\\xiyu_attila_map\\prop_marker.markers'
HM = 'terrain\\campaigns\\xiyu_attila_map\\lf_height_map.dds'
WONDER_NS = 'rigidmodels/campaign/settlements/xiyu_k48_wonders/'
# reground11.py constants
KX, KZ, AH, BH, R0 = 2.99487, 2.99511, 1.4161e-4, -0.4987, 1760.94


def sha(b):
    return hashlib.sha256(b).hexdigest()


def load_gw():
    src = GW_SRC.read_text()
    fn = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == 'replace_gw_markers']
    assert len(fn) == 1, 'replace_gw_markers not found'
    ns = dict(np=np, math=math, csv=csv, json=json, os=os, tempfile=tempfile, Path=Path, MK=MK, PROJ=R)
    exec(compile(ast.Module(fn, []), str(GW_SRC), 'exec'), ns)
    return ns['replace_gw_markers'], sha(GW_SRC.read_bytes())


def heights(p):
    b = p.read(p.get(HM))
    hh, ww = struct.unpack('<II', b[12:20])
    return np.frombuffer(b, np.uint16, hh * ww, 128).reshape(hh, ww)


def ground(H, x, z):
    i = np.clip(((R0 - np.asarray(z) * KZ) * 4).astype(int), 0, H.shape[0] - 1)
    j = np.clip((np.asarray(x) * KX * 4).astype(int), 0, H.shape[1] - 1)
    return H[i, j].astype(np.float64) * AH + BH


def names_of(rec, models):
    n = np.empty(len(rec), object)
    for _, s, idx in models:
        n[idx] = s
    return n


def encode(head, rec, models):
    with tempfile.NamedTemporaryFile(suffix='.markers', delete=False) as tf:
        t = tf.name
    try:
        MK.write(t, head, rec, models)
        return Path(t).read_bytes()
    finally:
        os.unlink(t)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('inp', type=Path); ap.add_argument('out', type=Path)
    ap.add_argument('--chain', type=Path, action='append', required=True)
    ap.add_argument('--report', type=Path, required=True)
    a = ap.parse_args()
    if a.out.exists():
        sys.exit(f'REGROUND_FAIL output exists {a.out}')
    replace_gw_markers, gw_sha = load_gw()
    print('replace_gw_markers source', GW_SRC.name, gw_sha[:8], flush=True)
    pi = Pack(str(a.inp))
    Hn = heights(pi)
    blob = pi.read(pi.get(PM))
    head, rec, models = MK.decode(blob)
    name = names_of(rec, models)
    low = np.array([str(s).lower() for s in name])
    is_gw = np.array(['xiyu_gw' in s for s in low]); is_w = np.array([s.startswith(WONDER_NS) for s in low])

    def key(r, n):
        m = r['m'].copy(); m[3, 1] = 0
        return (str(n).lower(), m.tobytes(), bytes(r['t']))
    chain = []
    for cp in a.chain:
        pc = Pack(str(cp))
        _, crec, cmodels = MK.decode(pc.read(pc.get(PM)))
        cname = names_of(crec, cmodels)
        look = {}
        for i in range(len(crec)):
            if 'xiyu_gw' not in str(cname[i]).lower():
                look.setdefault(key(crec[i], cname[i]), i)
        chain.append(dict(path=str(cp), H=heights(pc), rec=crec, look=look, anchored=0, moved=0))
        pc.fh.close()

    # 1. props, anchored on the chain pack that last set each y
    rec2 = rec.copy()
    moved = unmatched = by_last_writer = 0; maxd = 0.0
    for i in np.nonzero(~is_gw & ~is_w)[0]:
        k = key(rec[i], name[i]); y0 = rec[i]['m'][3, 1]
        anchor = None
        for c in reversed(chain):
            j = c['look'].get(k)
            if j is None or c['rec'][j]['m'][3, 1] != y0:
                break
            anchor = c
        if anchor is None:
            if all(c['look'].get(k) is None for c in chain):
                unmatched += 1
            else:
                by_last_writer += 1
            continue
        anchor['anchored'] += 1
        x, z = float(rec[i]['m'][3, 0]), float(rec[i]['m'][3, 2])
        d = float(ground(Hn, x, z) - ground(anchor['H'], x, z))
        y = np.float32(float(y0) + d)
        if rec2[i]['m'][3, 1] != y:
            rec2[i]['m'][3, 1] = y; moved += 1; anchor['moved'] += 1; maxd = max(maxd, abs(d))
    chk = rec2.copy(); chk['m'][:, 3, 1] = rec['m'][:, 3, 1]
    assert chk.tobytes() == rec.tobytes(), 'props step changed something other than y'
    per = ', '.join(f"{Path(c['path']).parent.parent.name or Path(c['path']).name}: anchored {c['anchored']} moved {c['moved']}" for c in chain)
    print(f'PROPS non-GW non-wonder {int((~is_gw & ~is_w).sum())}: moved {moved} (max |dy| {maxd:.4f}); {per}; '
          f'set by the last writer {by_last_writer}; no twin in the chain {unmatched}', flush=True)

    # 2. 長城
    props_blob = blob if moved == 0 else encode(head, rec2, models)
    gw_blob = replace_gw_markers(props_blob, Hn)
    gh, grec, gmodels = MK.decode(gw_blob)
    old_gw = [(s, idx) for _, s, idx in models if 'xiyu_gw' in s.lower()]
    new_gw = {s: idx for _, s, idx in gmodels if 'xiyu_gw' in s.lower()}
    inplace = sorted(s for s, _ in old_gw) == sorted(new_gw) and all(len(idx) == len(new_gw[s]) for s, idx in old_gw)
    if inplace:
        rec3 = rec2.copy()
        for s, idx in old_gw:
            rec3[idx] = grec[new_gw[s]]
        out_blob = props_blob if rec3.tobytes() == rec2.tobytes() else encode(head, rec3, models)
        gw_rec_changed = int(sum(rec3[i].tobytes() != rec2[i].tobytes() for _, idx in old_gw for i in idx))
        mode = 'in_place'
    else:
        out_blob, gw_rec_changed, mode = gw_blob, -1, 'strip_append'
    n_gw = sum(len(v) for v in new_gw.values())
    print(f'GW {n_gw} records, mode {mode}, records changed {gw_rec_changed}', flush=True)

    rep = dict(input=str(a.inp), chain=[dict(path=c['path'], anchored=c['anchored'], moved=c['moved']) for c in chain],
               gw_tool=str(GW_SRC), gw_tool_sha256=gw_sha,
               props_moved=moved, props_no_twin=unmatched, props_set_by_last_writer=by_last_writer, props_max_dy=maxd,
               gw_records=n_gw, gw_mode=mode, gw_records_changed=gw_rec_changed,
               markers_in_sha256=sha(blob), markers_out_sha256=sha(out_blob), wonder_records=int(is_w.sum()))
    tmp = a.out.with_name('.' + a.out.name + '.tmp')
    if out_blob == blob:
        pi.fh.close()
        subprocess.run(['/bin/cp', '-c', str(a.inp), str(tmp)], check=True)
        rep['unchanged'] = True
    else:
        entries = [(e['name'], out_blob if e['name'] == PM else pi.read(e), e['ts']) for e in pi.entries]
        build_pack(str(tmp), entries, bitmask=pi.bitmask, timestamp=pi.ts)
        del entries
        rep['unchanged'] = False
    os.replace(tmp, a.out)
    a.report.write_text(json.dumps(rep, indent=2, ensure_ascii=False) + '\n')
    print('REGROUND_OK', 'unchanged' if rep['unchanged'] else 'markers rewritten', a.out, flush=True)


if __name__ == '__main__':
    main()

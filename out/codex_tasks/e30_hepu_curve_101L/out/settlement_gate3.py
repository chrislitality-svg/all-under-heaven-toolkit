#!/usr/bin/env python3
"""Apply frame decisions to the settlement gate and reopen any regression."""
import argparse
from collections import Counter
from pathlib import Path
import sys

OUT = Path(__file__).resolve().parent
E29 = OUT.parent.parent/'e29_surastra_101K/out'
sys.path.insert(0, str(E29))
from settlement_gate2 import (PENDING_FRAMES, classify, gate, load_decisions,
                              prepare_cache, read_rows, write_rows)

REASON = 'in-game frame shows the model on land / harbour at the shore'
HEPU = 'att_reg_yulin_hepu'
STATUSES = ('PASS', 'WHITELISTED', 'EXCLUDED', 'FRAME_VERIFIED', 'OPEN')
SAME_EXCEPT = {'status', 'regression', 'crop', 'decision_reason',
               'before_absolute_status', 'before_wet_px'}
INCREASE = ('logic_anchors', 'wet_anchors', 'active_issue_px', 'wet_px',
            'active_wet_px', 'logic_px', 'wet_unclassified_px')


def worsened(s, old):
    if old is None:
        return 'new settlement'
    if s.absolute == 'FAIL' and old.absolute == 'PASS':
        return 'new absolute failure'
    if s.regression not in ('', 'existing_failure_no_worse'):
        return s.regression
    if any(s.metrics[key] > old.metrics[key] for key in INCREASE):
        return 'more water in the settlement footprint'
    if s.metrics['anchor_depth'] > max(0, old.metrics['anchor_depth']) + 0.01:
        return 'deeper water at the anchor'
    if any(xy not in old.signature or value[0] > old.signature[xy][0] + .01
           or (value[1] and not old.signature[xy][1]) for xy, value in s.signature.items()):
        return 'new or deeper footprint water'
    return ''


def run(candidate, base, baseline, frames, work):
    gate.check_disk()
    prepare_cache(work)
    allowed = load_decisions(E29/'settlement_whitelist.csv', 'WHITELISTED')
    excluded = load_decisions(E29/'settlement_exclusions.csv', 'EXCLUDED')
    reviewed = load_decisions(frames, 'FRAME_VERIFIED')
    if reviewed.keys() != PENDING_FRAMES or reviewed.keys() & (allowed.keys() | excluded.keys()):
        raise ValueError('The frame decisions must cover precisely the 16 pending IDs')
    for _, row in reviewed.values():
        if row['reason'] != REASON or not row['frame_path'] or not all(
                Path(name).is_file() for name in row['frame_path'].split('|')):
            raise ValueError(f"Missing frame evidence for {row['id']}")
    decisions = allowed | excluded
    pinned = {row['id']: row for row in read_rows(baseline)}
    if {k for k,r in pinned.items() if r['status']=='OPEN'} != PENDING_FRAMES:
        raise ValueError('The audit baseline must be the 101K gate2 result')
    vanilla = gate.Audit(gate.VAN_TERRAIN)
    calibration = gate.profiles(vanilla)
    old, new = gate.Audit(base), gate.Audit(candidate)
    for audit in (old,new):
        gate.judge(audit, vanilla, calibration)
    old_sites = {s.id: s for s in old.sites}
    if old_sites.keys() != pinned.keys() or old_sites.keys() != {s.id for s in new.sites}:
        raise ValueError('The baseline and candidate settlement IDs differ')

    def serial_equal(row, before):
        return all(('' if v is None else str(v)) == before[k]
                   for k,v in row.items() if k not in SAME_EXCEPT)

    for key, site in old_sites.items():
        raw = gate.serialise(old, site, {}, vanilla)
        if not serial_equal(raw, pinned[key]):
            raise ValueError(f'Baseline measurements differ from pinned 101K audit at {key}')

    gate.regressions(new, old)
    rows, regressions, hepu = [], [], []
    for s in new.sites:
        row = gate.serialise(new, s, {}, vanilla)
        before = pinned[s.id]
        trouble = worsened(s, old_sites[s.id])
        status, reason = classify(row, decisions, before)
        frame_path = ''
        evidence_scope = ''
        if s.id in reviewed:
            _, review = reviewed[s.id]
            if any(review[k] != str(row[k]) for k in ('kind','hex')):
                trouble = trouble or 'frame location or settlement kind changed'
            frame_path = review['frame_path']
            evidence_scope = review['evidence_scope']
            status, reason = 'FRAME_VERIFIED', review['reason']
        if s.region == HEPU:
            hepu.append(s.id)
        if trouble or (status == 'OPEN' and before['status'] != 'OPEN'):
            status, reason = 'OPEN', trouble or reason
            regressions.append((s.id, reason))
        row.update(status=status, decision_reason=reason, before_status=before['status'],
                   before_absolute_status=before['absolute_status'], before_wet_px=before['wet_px'],
                   frame_path=frame_path, frame_evidence_scope=evidence_scope)
        rows.append(row)
    rows.sort(key=lambda r:(r['status']=='PASS',r['status'],r['region'],r['id']))
    write_rows(work/'audit_101L.csv', rows)
    totals = Counter(r['status'] for r in rows)
    report = ' '.join(f'{s}={totals[s]}' for s in STATUSES)
    print('SETTLEMENT_GATE3',report)
    for key,reason in regressions:
        print('SETTLEMENT_REGRESSION',key,reason)
    if regressions or totals['OPEN']:
        return 1
    print('SETTLEMENT_WATER_REGRESSION PASS new_or_worse=0')
    print('HEPU_SETTLEMENT_PASS',len(hepu),'entries no worse')
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('candidate', type=Path)
    ap.add_argument('--base',type=Path,required=True)
    ap.add_argument('--baseline-csv',type=Path,default=E29/'audit_101K.csv')
    ap.add_argument('--frame-csv',type=Path,default=OUT/'settlement_frame_verified.csv')
    ap.add_argument('--out',type=Path,default=OUT)
    args = ap.parse_args()
    work = args.out.resolve()
    if not work.is_relative_to(OUT) or work == args.candidate.resolve():
        ap.error('Output must be inside the task out directory and separate from the input set')
    return run(args.candidate,args.base,args.baseline_csv,args.frame_csv,work)


if __name__ == '__main__':
    sys.exit(main())

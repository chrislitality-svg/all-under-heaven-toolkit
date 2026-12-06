#!/usr/bin/env python3
"""Run the original settlement water measurements with named review decisions."""

import argparse
from collections import Counter
import csv
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
OUT = Path(__file__).resolve().parent
TASKS = OUT.parent.parent
E27 = TASKS / 'e27_settlement_water/out'
sys.path.insert(0, str(E27))
import settlement_gate as gate

TARGET = 'att_reg_india_surastra:4'
PENDING_FRAMES = frozenset({
    'att_reg_badong_badong:1', 'att_reg_badong_jiangzhou:1', 'att_reg_baekje_hanseong:1',
    'att_reg_guangling_huaiyin:1', 'att_reg_jiangxia_jiangxia:1', 'att_reg_jiangzhou_xunyang:1',
    'att_reg_jingzhou_jiangling:1', 'att_reg_yangzhou_jiankang:1', 'att_reg_yangzhou_wujun:1',
    'att_reg_tsushima:2', 'att_reg_tsushima:3', 'att_reg_jiangzhou_xunyang:2',
    'att_reg_wa_tsukushi:2', 'att_reg_iki:2', 'att_reg_qingzhou_donglai:2', 'att_reg_yangzhou_jiankang:3',
})
STATUSES = ('PASS', 'WHITELISTED', 'EXCLUDED', 'OPEN')


def read_rows(path):
    with path.open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))


def write_rows(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as dest:
        writer = csv.DictWriter(dest, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def prepare_cache(work):
    gate.HERE = work
    cache = work / '.cache'
    cache.mkdir(exist_ok=True)
    for src in (E27 / '.cache').glob('*.json'):
        if not (cache / src.name).exists():
            shutil.copyfile(src, cache / src.name)


def load_decisions(path, status):
    rules = {}
    for row in read_rows(path):
        key = row['id']
        if key in rules or not row['reason'].strip():
            raise ValueError(f'Duplicate ID or missing reason in {path}: {key}')
        rules[key] = (status, row)
    return rules


def classify(row, decisions, old_row):
    key = row['id']
    if row['absolute_status'] == 'PASS':
        return 'PASS', row['reason']
    if key not in decisions:
        pending = key in PENDING_FRAMES and (not old_row or old_row['absolute_status'] == 'FAIL')
        return 'OPEN', 'pending in-game frames' if pending else 'new failure'
    status, rule = decisions[key]
    if any(rule[field] != str(row[field]) for field in ('kind', 'hex')):
        raise ValueError(f'Decision no longer matches type or location: {key}')
    if status == 'EXCLUDED' or row['kind'] != 'harbour_building_prop':
        if row['wet_px'] or row['wet_anchors'] or not row['logic_px']:
            return 'OPEN', 'logic-only decision no longer matches measured water'
    elif old_row:
        if any(str(row[field]) != old_row[field] for field in
               ('model', 'wet_px', 'logic_px', 'anchor_depth')):
            return 'OPEN', 'named vanilla harbour prop differs from the audited baseline'
    return status, rule['reason']


def run(candidate, base, work, whitelist, exclusions, baseline_csv=None):
    gate.check_disk()
    prepare_cache(work)
    allowed = load_decisions(whitelist, 'WHITELISTED')
    excluded = load_decisions(exclusions, 'EXCLUDED')
    if (allowed.keys() & excluded.keys() or PENDING_FRAMES & (allowed.keys() | excluded.keys())):
        raise ValueError('A site cannot have multiple review decisions')
    decisions = allowed | excluded

    vanilla = gate.Audit(gate.VAN_TERRAIN)
    calibration = gate.profiles(vanilla)
    audit = gate.Audit(candidate)
    gate.judge(audit, vanilla, calibration)
    old = gate.Audit(base) if base else None
    if old:
        gate.judge(old, vanilla, calibration)
        gate.regressions(audit, old)
        worse = [s.id for s in audit.sites if s.status == 'FAIL']
        if worse:
            raise ValueError(f'Settlement regression: {worse}')
        print('SETTLEMENT_WATER_REGRESSION PASS new_or_worse=0')
    old_rows = {row['id']: row for row in read_rows(baseline_csv)} if baseline_csv else {}
    if old and not old_rows:
        old_rows = {s.id: {k: str(v) for k, v in gate.serialise(old, s, {}, vanilla).items()}
                    for s in old.sites}
    if missing := decisions.keys() - {s.id for s in audit.sites}:
        raise ValueError(f'Decision IDs missing from candidate: {sorted(missing)}')
    if baseline_csv and ((PENDING_FRAMES | decisions.keys() | {TARGET}) != {
            key for key, row in old_rows.items() if row['absolute_status'] == 'FAIL'}):
        raise ValueError('Review IDs do not match the failing baseline rows')
    if baseline_csv and (not old or len(old_rows) != len(old.sites)
                         or any(old_rows[s.id]['absolute_status'] != s.absolute for s in old.sites)):
        raise ValueError('Pinned audit table disagrees with the measured baseline')

    pictures = {}
    if old and (before_site := next((s for s in old.sites if s.id == TARGET), None)):
        after_site = next(s for s in audit.sites if s.id == TARGET)
        view = work / 'views'
        view.mkdir(exist_ok=True)
        for label, source, site in (('101J', old, before_site), ('101K', audit, after_site)):
            path = view / f'surastra_{label}.png'
            gate.draw_crop(source, site, path)
        pictures[TARGET] = 'views/surastra_101K.png'

    rows = []
    measured_changes = set()
    for site in audit.sites:
        row = gate.serialise(audit, site, pictures, vanilla)
        before = old_rows.get(site.id)
        if before and any(("" if value is None else str(value)) != before[field]
                          for field, value in row.items()
                          if field not in {'status', 'regression', 'crop'}):
            measured_changes.add(site.id)
        status, reason = classify(row, decisions, before)
        row.update(status=status, decision_reason=reason,
                   before_absolute_status=before['absolute_status'] if before else '',
                   before_wet_px=before['wet_px'] if before else '')
        rows.append(row)
    rows.sort(key=lambda r: (r['status'] == 'PASS', r['status'], r['region'], r['id']))
    write_rows(work / 'audit_101K.csv', rows)
    review = [r for r in rows if r['status'] != 'PASS' or r['before_absolute_status'] == 'FAIL']
    if review:
        fields = ('status', 'id', 'region_name', 'kind', 'hex', 'before_wet_px', 'wet_px',
                  'active_wet_px', 'logic_px', 'anchor_depth', 'absolute_status',
                  'reason', 'decision_reason')
        write_rows(work / 'settlement_review_101K.csv', [{k: r[k] for k in fields} for r in review])
    totals = Counter(r['status'] for r in rows)
    print('SETTLEMENT_GATE2 ' + ' '.join(f'{status}={totals[status]}' for status in STATUSES))
    if baseline_csv:
        if measured_changes != {TARGET}:
            raise ValueError(f'Unexpected raw measurements for {len(measured_changes)} sites: '
                             f'{sorted(measured_changes)[:10]}')
        print(f'SETTLEMENT_MEASUREMENTS_IDENTICAL_EXCEPT {TARGET} {len(rows)-1} other sites')
        actual = {r['id']: r['status'] for r in review}
        expected = {key: decisions[key][0] if key in decisions else 'OPEN'
                    for key, row in old_rows.items() if row['absolute_status'] == 'FAIL'}
        expected[TARGET] = 'PASS'
        if actual != expected or any(r['status'] == 'OPEN' and r['decision_reason'] != 'pending in-game frames'
                                     for r in review):
            raise ValueError(f'Unexpected review changes: {actual.items() ^ expected.items()}')
        print('SETTLEMENT_REVIEW_PASS exact 101J review IDs; only Surastra moved to PASS')
    return int(totals['OPEN'] > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('set', type=Path)
    parser.add_argument('--base', type=Path)
    parser.add_argument('--baseline-csv', type=Path)
    parser.add_argument('--whitelist', type=Path, default=OUT / 'settlement_whitelist.csv')
    parser.add_argument('--exclusions', type=Path, default=OUT / 'settlement_exclusions.csv')
    parser.add_argument('--out', type=Path, default=OUT)
    args = parser.parse_args()
    work = args.out.resolve()
    if not work.is_relative_to(OUT) or work == args.set.resolve():
        parser.error('Output must be inside the task out directory and separate from the input set')
    try:
        return run(args.set, args.base, work, args.whitelist, args.exclusions, args.baseline_csv)
    except (OSError, ValueError, KeyError, AssertionError) as error:
        print(f'SETTLEMENT_GATE2 ERROR {error}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())

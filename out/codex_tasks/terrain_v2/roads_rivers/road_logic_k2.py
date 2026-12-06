"""road_logic.py + keep-out boxes (12-04 build 8 k48 FAIL: the road re-plan put road byte 5 on 1551,425 and 1552,425 inside
the approved Qin plot; wonders_k48 protected_area() refuses any road/ford cell in a site's protected hex box).

usage: road_logic_k2.py BASE_X_PACK HEX PPDSRC_HEX OUT_DIR KEEPOUT.csv REQUIRED.csv
(r2e: REQUIRED.csv replaces required_links.csv; 潼关 1.35 so it can keep round the Qin plot)

KEEPOUT.csv columns name,c0,r0,c1,r1 (inclusive hex boxes, = official_placement.json protected_hex_box).
road_logic.py is imported unchanged; every cost field it builds gets +inf inside the boxes, so no new road is laid there.
After the plan: any road cell left inside a box (road_mask_new.npy) -> exit 1 "ROAD_LOGIC_KEEPOUT_FAIL".
"""
import csv
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
import road_logic as RL  # noqa: E402


def boxes(p):
    return [(r['name'], int(r['c0']), int(r['r0']), int(r['c1']), int(r['r1'])) for r in csv.DictReader(open(p, encoding='utf-8'))]


def main():
    if len(sys.argv) != 7:
        sys.exit(__doc__)
    keep = boxes(sys.argv[5])
    req = Path(sys.argv[6]).resolve()
    orig_req = RL.Planner.required_links
    RL.Planner.required_links = lambda self, _p: orig_req(self, req)
    orig = RL.Planner.cost_field

    def cost_field(self):
        c = orig(self)
        for _, c0, r0, c1, r1 in keep:
            c[r0:r1 + 1, c0:c1 + 1] = np.inf
        return c

    RL.Planner.cost_field = cost_field
    sys.argv = sys.argv[:5]
    RL.main()
    m = np.load(Path(sys.argv[4]) / 'road_mask_new.npy')
    bad = []
    for name, c0, r0, c1, r1 in keep:
        for r, q in zip(*np.nonzero(m[r0:r1 + 1, c0:c1 + 1])):
            bad.append('%s %d,%d' % (name, c0 + q, r0 + r))
    print('ROAD_LOGIC_KEEPOUT %d boxes, road cells inside %d %s' % (len(keep), len(bad), bad[:10]))
    if bad:
        sys.exit('ROAD_LOGIC_KEEPOUT_FAIL')


if __name__ == '__main__':
    main()

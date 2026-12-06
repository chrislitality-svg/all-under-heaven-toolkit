#!/usr/bin/env python3
"""長城 gate for heights_derive r4 (control 12-04): replaces gates_beta g_gw's fixed 394.
usage: gate_gw_r4.py X.pack EXPECTED.json [WRITE_EXPECTED]

1 GW_R4_GROUND  the xiyu_gw records of X equal replace_gw_markers (the pinned gw tool) on X's heights followed by the r4 cut
                (wall pieces over water removed, bank beacons added), byte for byte.
2 GW_R4_DRY     no wall piece has any of 9 points along its axis on water, no beacon/pass origin on water
                (water = drawn water on X's heights, or within 1 tile of a river line; heights_derive_step_r4.gw_water_mask).
3 GW_R4_COUNT   record count and the named lists (removed ids, bank beacon ids) equal EXPECTED.json; on a new heights draft the
                diff is printed and the gate fails until EXPECTED is updated (pass WRITE_EXPECTED to write it, then review it).
4 GW_R4_NEGTEST a copy of a wall piece moved onto a river line must be flagged by the DRY detector (the gate can fail).
Last line GW_R4 PASS|FAIL."""
_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[3])  # repo root
import json
import sys
from pathlib import Path

sys.path.insert(0, _AUH_ROOT + "/out/codex_tasks/terrain_v2")
import numpy as np  # noqa: E402
import heights_derive_step_r4 as HD  # noqa: E402
import reground_beta as RB  # noqa: E402
import markers as MK  # noqa: E402
from pack import Pack  # noqa: E402
from mt_lib import Packs, Campaign  # noqa: E402

x, exp_path = Path(sys.argv[1]), Path(sys.argv[2])
write = len(sys.argv) > 3
ok = True


def done(name, cond, msg):
    global ok
    ok &= bool(cond)
    print(f"{name}_{'PASS' if cond else 'FAIL'} {msg}", flush=True)


p = Pack(str(x))
H = RB.heights(p)
with Packs((x, HD.CL.EAST_PACK)) as q:
    mask = HD.gw_water_mask(p.read(p.get(HD.CL.M_TILES)), Campaign(q, "xiyu_attila_map"), H)
blob = p.read(p.get(HD.PM))
_, rec, models = MK.decode(blob)
replace_gw_markers, gw_sha = RB.load_gw()
fresh_blob, cut = HD.cut_gw_over_water(replace_gw_markers(blob, H), mask, H)
_, grec, gmodels = MK.decode(fresh_blob)
mine = sorted(rec[i].tobytes() for _, s, idx in models if "xiyu_gw" in s.lower() for i in idx)
fresh = sorted(grec[i].tobytes() for _, s, idx in gmodels if "xiyu_gw" in s.lower() for i in idx)
done("GW_R4_GROUND", mine == fresh, f"{len(mine)} records = gw tool {gw_sha[:8]} + r4 cut on this height map: {mine == fresh}")
wet = HD.gw_over_water(blob, mask)
done("GW_R4_DRY", not wet, f"{len(wet)} gw records on water {wet[:8]}")
got = {"n": len(mine), "removed": cut["removed"], "bank_beacons": cut["bank_beacons"],
       "per_model": {s.split("/")[-1].split(".")[0]: int(len(idx)) for _, s, idx in models if "xiyu_gw" in s.lower()}}
if write:
    tmp = exp_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n")
    tmp.rename(exp_path)
    print("GW_R4_EXPECTED written", exp_path)
exp = json.loads(exp_path.read_text())
diff = {k: {"missing": sorted(set(exp[k]) - set(got[k])), "new": sorted(set(got[k]) - set(exp[k]))}
        for k in ("removed", "bank_beacons")}
same = got["n"] == exp["n"] and all(not v["missing"] and not v["new"] for v in diff.values()) and got["per_model"] == exp["per_model"]
done("GW_R4_COUNT", same, f"n {got['n']} (expected {exp['n']}, official 394); removed {len(got['removed'])} bank beacons "
     f"{len(got['bank_beacons'])}; diff {json.dumps(diff, ensure_ascii=False) if not same else 'none'}")
# negative test: one wall piece moved onto a river line tile must be caught
ry, rx = np.nonzero(mask[:, HD.WEST_TILE:])
k = len(ry) // 2
ty, tx = int(ry[k]), int(rx[k]) + HD.WEST_TILE
wall = next(int(idx[0]) for _, s, idx in models if "xiyu_gw_wall_" in s.lower() and len(idx))
bad = rec.copy()
bad["m"][wall][3, 0] = (tx + 0.5) / HD.GW_KX
bad["m"][wall][3, 2] = (HD.GW_R0 - (ty + 0.5)) / HD.GW_KZ
caught = HD.gw_over_water(RB.encode(MK.decode(blob)[0], bad, models), mask)
done("GW_R4_NEGTEST", len(caught) >= 1, f"wall piece moved onto water tile ({ty},{tx}) flagged: {caught[:2]}")
print("GW_R4", "PASS" if ok else "FAIL")

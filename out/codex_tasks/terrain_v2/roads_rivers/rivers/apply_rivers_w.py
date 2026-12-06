"""Apply river_edits.json to the base pack's tile list and write the new tile_list bytes (no pack).

usage: apply_rivers.py BASE_PACK OUT_TILE_LIST [--edits river_edits.json] [--keep-crossings]

  * deletes the east river-family records listed in "delete" (key = pos, string, a, f, b, occurrence n);
  * inserts the "add" records where the first deleted east river record stood;
  * asserts: every delete matched exactly once, only a=7 river-family records in the east were removed,
    every west record and every non-river record is byte-identical and in the same order, the output parses.
Writes only OUT_TILE_LIST. Packing is the integrator's job.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from river_lib import Packs, Campaign, read_tiles, tile_family, TILE, EAST_T, RIVER_FAMS, file_sha  # noqa: E402


def encode_tiles(raw, names, records):
    """Same layout as mt_lib.read_tiles: 76-byte header (count patched), 1 byte, string table, records."""
    head = bytearray(raw[:76])
    struct.pack_into("<I", head, 4, len(records))
    chunks = [bytes(head), raw[76:77], struct.pack("<I", len(names))]
    for n in names:
        e = n.encode("latin1")
        chunks += [struct.pack("<H", len(e)), e]
    chunks.append(np.ascontiguousarray(records).tobytes())
    return b"".join(chunks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--edits", type=Path, default=HERE / "river_edits.json")
    ap.add_argument("--keep-crossings", action="store_true", help="leave the old river_crossing pieces in place")
    a = ap.parse_args()
    outp = a.out.resolve()
    # 12-04 (map-assemble build 7): the assembler's work folders live under out/release/post_beta/map/work/run_*;
    # those are scratch, every other out/release path stays refused
    rel = "out/release" in str(outp) and "/post_beta/map/work/run_" not in str(outp)
    if rel or outp.suffix == ".pack" or "/mods/" in str(outp) or "/data/" in str(outp):
        sys.exit("refusing to write %s: tile_list bytes only, never a release or installed path" % outp)
    E = json.loads(a.edits.read_text())
    sha = file_sha(a.base)
    if sha != E["base_sha256"]:
        sys.exit("base sha %s does not match the plan (%s): re-run plan_rivers.py on this base" % (sha, E["base_sha256"]))
    with Packs((a.base,)) as p:
        ca = Campaign(p, "xiyu_attila_map")
        raw = p.read(ca.terrain + "terrain.tile_list")
    t = read_tiles(raw)
    rec = t.records
    names = list(t.names)
    r = (rec["pos"] >> 16).astype(np.int64)
    c = (rec["pos"] & 65535).astype(np.int64)
    fam = np.array([tile_family(n) for n in names])[rec["s"]]

    want = Counter()
    for d in E["delete"]:
        if a.keep_crossings and d.get("family") == "river_crossing":
            continue
        want[(d["pos"], d["string"].lower(), d["a"], d["f"], d["b"], d["n"])] += 1
    occ = Counter()
    kill = np.zeros(len(rec), bool)
    for i in range(len(rec)):
        k0 = (int(rec["pos"][i]), names[rec["s"][i]].lower(), int(rec["a"][i]), int(rec["f"][i]), int(rec["b"][i]))
        n = occ[k0]
        occ[k0] += 1
        if want.get(k0 + (n,)):
            kill[i] = True
            want[k0 + (n,)] -= 1
    left = [k for k, v in want.items() if v]
    assert not left, "deletes not found in the base: %d, e.g. %s" % (len(left), left[:3])
    assert np.all(c[kill] >= EAST_T), "a delete is in the west"
    assert np.all(rec["a"][kill] == 7), "a delete is not on layer 7"
    assert np.all(np.isin(fam[kill], RIVER_FAMS)), "a delete is not a river-family record"

    low = {n.lower(): j for j, n in enumerate(names)}
    added_names = []
    new = np.zeros(len(E["add"]), TILE)
    for j, d in enumerate(E["add"]):
        s = low.get(d["string"].lower())
        if s is None:
            s = len(names)
            names.append(d["string"])
            low[d["string"].lower()] = s
            added_names.append(d["string"])
        assert tile_family(d["string"]) in RIVER_FAMS and d["a"] == 7, d
        assert (d["pos"] & 65535) >= EAST_T, "an add is in the west: %s" % d
        new[j] = (s, d["pos"], d["f"], d["a"], d["b"], d["hmin"], d["hmax"])
    kept = rec[~kill]
    first = int(np.flatnonzero(kill)[0]) if kill.any() else len(rec)
    at = int((~kill[:first]).sum())
    out = np.concatenate([kept[:at], new, kept[at:]])
    blob = encode_tiles(raw, names, out)

    # ---- checks on the written bytes
    t2 = read_tiles(blob)
    r2 = t2.records
    n2 = list(t2.names)
    assert n2[:len(t.names)] == list(t.names), "string table prefix changed"
    is_new = np.zeros(len(r2), bool)
    is_new[at:at + len(new)] = True
    assert r2[~is_new].tobytes() == kept.tobytes(), "kept records changed"
    c0 = (rec["pos"] & 65535) < EAST_T
    c2 = (r2["pos"] & 65535) < EAST_T
    assert r2[c2].tobytes() == rec[c0].tobytes(), "west records changed"
    f2 = np.array([tile_family(n) for n in n2])[r2["s"]]
    nonriv0 = ~(np.isin(fam, RIVER_FAMS) & (rec["a"] == 7))
    nonriv2 = ~(np.isin(f2, RIVER_FAMS) & (r2["a"] == 7))
    assert r2[nonriv2].tobytes() == rec[nonriv0].tobytes(), "a non-river record changed"
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_bytes(blob)
    rep = {"tool": "apply_rivers.py", "base": str(a.base), "base_sha256": sha, "edits": str(a.edits),
           "edits_sha256": file_sha(a.edits), "out": str(outp), "out_sha256": sha256(blob).hexdigest(),
           "records_before": int(len(rec)), "records_after": int(len(r2)), "deleted": int(kill.sum()),
           "added": int(len(new)), "strings_added": added_names, "insert_at": at,
           "keep_crossings": bool(a.keep_crossings)}
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    Path(str(outp) + ".apply.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n")


if __name__ == "__main__":
    main()

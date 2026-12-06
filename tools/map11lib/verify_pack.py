# Vendored 11-25 into tools/map11lib from out/codex_tasks/f17_water_steps/out/verify_pack.py (recovered from Codex session logs; folder deleted 11-25)
"""Verify installed payload integrity, tile paths, and unchanged road graph."""
import argparse
import hashlib
from pathlib import Path
import sys

from water_grid import CM, EAST, ROOT, TX, X, Terrain, np
from pack import Pack

STOCK_TILES = (Path.home() / "Library/Application Support/Steam/steamapps/common/Total War Attila"
               / "TotalWarAttilaData/data/tiles.pack")
EXPECTED = {TX + x for x in (
    "lf_height_map.dds", "lf_sea_height_map.dds", "lf_height_map_lq.dds",
    "lf_height_map.data", "lf_normal.dds", "terrain.tile_list",
)} | {CM + "camera_heightmap.png", CM + "display\\trees\\trees.campaign_tree_list"}
WORLD = EAST / "w23/chain09/world09i"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else streaming(f)


def streaming(f):
    h = hashlib.sha256()
    for block in iter(lambda: f.read(4*1024*1024), b""):
        h.update(block)
    return h.hexdigest()


def sha_payload(pack, entry):
    h = hashlib.sha256()
    pack.fh.seek(entry["offset"])
    todo = entry["size"]
    while todo:
        b = pack.fh.read(min(todo, 4*1024*1024))
        assert b
        h.update(b)
        todo -= len(b)
    return h.digest()


def verify(base_dir, candidate_dir, stage):
    b, c = Terrain(base_dir), Terrain(candidate_dir)
    assets = set()
    for path in [STOCK_TILES, *sorted(candidate_dir.glob("*.pack"))]:
        pack = Pack(path)
        assert pack.coherent
        assets.update(e["name"].lower() for e in pack.entries)
        pack.fh.close()
    dirs = {s.rsplit("\\", 1)[0] for s in assets if s.startswith("terrain\\tiles\\campaign\\")}
    used = {c.names[i].lower() for i in np.unique(c.records["s"])}
    missing = sorted(used-assets-dirs)
    assert not missing, missing
    print("TILE_SCAN_PASS", len(c.records), "records", len(used), "paths", 0, "missing")
    old = {e["name"].lower():e for e in b.pack.entries}
    new = {e["name"].lower():e for e in c.pack.entries}
    assert old.keys() == new.keys()
    differences = {k for k in new if sha_payload(b.pack, old[k]) != sha_payload(c.pack, new[k])}
    assert differences <= EXPECTED, differences-EXPECTED
    assert {TX+"lf_height_map.dds", TX+"lf_sea_height_map.dds", TX+"terrain.tile_list"} <= differences
    assert np.array_equal(c.height, np.load(stage/"height.npy", mmap_mode="r"))
    assert c.payload(TX+"lf_sea_height_map.dds") == (stage/"lf_sea_height_map.dds").read_bytes()
    packs = {p.name:digest(p) for p in candidate_dir.glob("*.pack") if p.name != X}
    old_packs = {p.name:digest(p) for p in base_dir.glob("*.pack") if p.name != X}
    assert packs == old_packs and len(packs) == 5
    print("PACK_SCOPE_PASS", len(differences), "terrain entries, five companion packs byte-identical",
          "changed=" + ",".join(sorted(n.rsplit("\\",1)[-1] for n in differences)))
    road_payload(b, c)


def road_payload(b, c):
    sys.path[:0] = [str(ROOT/"out/share/plan/dividers09"), str(ROOT/"out/build/v1_14"),
                   str(ROOT/"pytools"), str(ROOT/"out/build/east_geo_r6/w21/trees")]
    import div09_measure2 as D
    import t1_mapdata as mdformat

    key = CM + "map_data.esf"
    packed = c.payload(key)
    assert packed == b.payload(key) == (WORLD/"world09_map_data.esf").read_bytes()
    md = mdformat.MapDataModel(mdformat.parse_esf(packed))
    hx = D.hb.MapHex16.load(str(WORLD/"world09.hex"))
    record = np.frombuffer(hx.cells, np.uint8).reshape(md.h, md.w, 16)
    grid = np.frombuffer(md.grid, np.uint8).reshape(md.h, md.w, 7)
    road = (record[:,:,3] >> 1) & 63
    mismatches = int((road!=grid[:,:,5]).sum())
    assert mismatches == 0, mismatches
    for k in (CM+"pathfinding.ppd", "campaigns/main_attila/startpos.esf"):
        assert c.payload(k) == b.payload(k)

    def crossings(t):
        m = (t.records["a"]==7) & (t.family=="river_crossing")
        return sorted((t.names[int(r["s"])], int(r["pos"]), int(r["f"]), int(r["b"])) for r in t.records[m])
    cr = crossings(c)
    assert cr == crossings(b)
    print("ROAD_PAYLOAD_PASS", int(np.count_nonzero(road)), "graph cells",
          mismatches, "hex/map_data differences", len(cr), "crossing placements preserved")
    print("ROAD_INPUT_SHA", digest(WORLD/"world09.hex"), digest(WORLD/"world09_map_data.esf"))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("base", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("stage", type=Path)
    a = p.parse_args()
    verify(a.base, a.candidate, a.stage)

"""Road stroke cells of every east road decal, from the tile-database stencils (road_art_gate.RoadArt).
The east draws its roads with the legacy `roads` family (same 31 piece shapes as `roads_climate`); RoadArt only parses
roads_climate, so the string table is renamed in memory for this read. Nothing here writes."""
from __future__ import annotations

import json
import struct

from surf_common import *  # noqa: F401,F403

RAG = C / "r2c_road_art_gate/out/tools"
sys.path.insert(0, str(RAG))
import road_art_gate as rag  # noqa: E402

LAKES = C / "playercheck1128/control/candidate18/zz_xiyu_y_lakes09.pack"


def renamed_raw(raw):
    """Tile list bytes with every '\\roads\\' family name spelled '\\roads_climate\\' (string table only)."""
    version, count = struct.unpack_from("<II", raw)
    strings, = struct.unpack_from("<I", raw, 77)
    pos = 81
    names = []
    for _ in range(strings):
        n, = struct.unpack_from("<H", raw, pos)
        names.append(raw[pos + 2:pos + 2 + n].decode("latin1"))
        pos += 2 + n
    body = raw[pos:]
    out = [raw[:81]]
    for n in names:
        p = n.split("\\")
        if len(p) > 3 and p[3].lower() == "roads":
            p[3] = "roads_climate"
            n = "\\".join(p)
        e = n.encode("latin1")
        out.append(struct.pack("<H", len(e)) + e)
    out.append(body)
    return b"".join(out)


def road_strokes(raw, first_hex=940, last_hex=2040):
    """Boolean (NR, NC) of road stroke cells and road decal box cells for hex columns [first, last)."""
    y = rag.Pack(LAKES)
    try:
        _, _, db = rag.parse_database(y.read(y.get(rag.DB_NAME)))
    finally:
        y.fh.close()
    fitted = json.loads((rag.BUILD / "tiles/fitted_sizes.json").read_text())
    rotations = {int(k): tuple(v) for k, v in json.loads((rag.R8 / "data/road_flag_map.json").read_text()).items()}
    art = rag.RoadArt(renamed_raw(raw), db, fitted, rotations, first_hex, last_hex)
    line = np.zeros((NR, NC), bool)
    box = np.zeros((NR, NC), bool)
    line[:art.line.shape[0], art.lo:art.lo + art.line.shape[1]] = art.line
    box[:art.area.shape[0], art.lo:art.lo + art.area.shape[1]] = art.area > 0
    return line, box

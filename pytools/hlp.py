#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hlp.py — Total War: ATTILA hlp_data.esf（CAI_HIGH_LEVEL_PATHFINDER）解析 / 字节级回环 / 海区重编号原型。

hlp_data.esf 是 `process_campaign_ai_map_data`（游戏自带控制台命令，Windows 端由
Assembly Kit 的 ToolDataBuilderDll 等价生成）产出的战役 AI 高层寻路图。

文件结构（本文件实证 + rpfm rpfm_extensions/src/startpos/cai/pathfinder.rs L85-140 交叉验证）::

    header   : sig[4]="CAAB" | u32 unknown | u32 creation | u32 record_names_offset
    nodes    : CAI_HLP_ROOT v0（非嵌套，1 组）> CAI_HIGH_LEVEL_PATHFINDER v5（非嵌套，1 组）
               组内是**扁平叶子流**，逻辑语法（每个值在物理层按 CA 压缩策略选 marker）::
                 u32 region_count
                 per region:   u32 region_index, u32 node_count
                 per node:     u32 id(=area<<9|region), u32 cell_x, u32 cell_y, u32 unk,
                               u32 portal_count
                 per portal:   u32 seg_x1, u32 seg_y1, u32 seg_x2, u32 seg_y2,
                               u32 cost, u32 target(=节点 id), u32 slot, bool, bool
                 per node 尾:  u32 crossing_costs × portal_count×(portal_count-1)
    tail     : 区间区距离表（游戏加载时回填，出厂为常数）：
                 u32 0 | [256×256 × 0xFFFFFFFE] | u32 256 | [256×256 × 0xFFFFFFFE] | [256×256 × 0]
               —— 维度烤死为 256（2 的幂），不是 224；247 区地图无需扩表。
    strings  : 2 个 record 名（CAI_HLP_ROOT / CAI_HIGH_LEVEL_PATHFINDER），无 utf16/utf8 表。

CA 物理编码策略（对 corpus 全量 245,441 叶子直方图实证）::

    region_index / node_id / target / seg* / cell_* : 0x07 (原生 u16)
    slot                                            : 0x06 (原生 u8)
    flag                                            : 0x12 / 0x13
    region_count / node_count / portal_count /
    cost / crossing / unk                           : 0→0x14, 1→0x15, <256→0x16, <65536→0x17, 否则 0x08
    tail: 前导 0 → 0x14，0xFFFFFFFE → 0x08，维度 256 → 0x17，全零表 → 0x14
    record 尺寸 CAULEB 为最短编码（无 1MiB 补位）→ 按策略重发射可字节全同。

用法::

    python3 hlp.py parse     FILE [--stats | --dump-regions] [--ppd PPD] [--out FILE]
    python3 hlp.py roundtrip FILE [-o OUT] [--report FILE]
    python3 hlp.py renumber  FILE --sea-shift 23 --new-land 23 [--sea-base 187]
                             -o OUT [--report FILE] [--stats-out FILE]

改编自 attila-mac/tools/esf.py（MIT / rpfm_lib 派生）与 ref/esf_v2.py 语义，未修改原文件。
"""
import argparse
import csv
import hashlib
import os
import struct
import sys

SIG_CAAB = b"\xca\xab\x00\x00"
NODE_REGION_BITS = 9                 # rpfm map.rs L29: id = area<<9 | region
TAIL_DIM = 256                       # 尾表烤死维度（文件内 u32 256 实证）
TAIL_UNREACHABLE = 0xFFFFFFFE

# 固定宽度叶子 marker: {marker: (解码, 字节宽)}
LEAF_FIXED = {
    0x06: ("u8", 1), 0x07: ("u16", 2), 0x08: ("u32", 4),
    0x12: ("T", 0), 0x13: ("F", 0), 0x14: ("z", 0), 0x15: ("o", 0),
    0x16: ("u8", 1), 0x17: ("u16", 2),
}


def cauleb_read(d, p):
    v = 0
    while True:
        b = d[p]; p += 1
        v = (v << 7) | (b & 0x7F)
        if not (b & 0x80):
            return v, p


def cauleb(v):
    parts = [v & 0x7F]
    v >>= 7
    while v:
        parts.append(v & 0x7F); v >>= 7
    parts.reverse()
    return bytes(p | (0x80 if i < len(parts) - 1 else 0) for i, p in enumerate(parts))


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------

class Leaf(object):
    __slots__ = ("marker", "value", "offset")

    def __init__(self, marker, value, offset):
        self.marker = marker
        self.value = value
        self.offset = offset


def read_file(path):
    """读 hlp_data.esf → (header dict, leaves list, record 头原字节, 尾部字符串表原字节)。"""
    d = open(path, "rb").read()
    if d[:4] != SIG_CAAB:
        raise ValueError("not a CAAB esf: %r" % d[:4])
    hdr = dict(sig=d[:4], unknown=struct.unpack_from("<I", d, 4)[0],
               creation=struct.unpack_from("<I", d, 8)[0],
               names_off=struct.unpack_from("<I", d, 12)[0])
    p = 16
    # CAI_HLP_ROOT v0：根记录用 3 字节非优化头（marker 0x80，corpus 字节 80 00 00 00 实证）
    if d[p] != 0x80:
        raise ValueError("root marker 0x%02x (expect 0x80) @%d" % (d[p], p))
    p += 1
    ni, ver = struct.unpack_from("<HB", d, p); p += 3
    if ver != 0:
        raise ValueError("root version %d" % ver)
    root_size, p = cauleb_read(d, p)
    root_hdr = d[16:p]
    root_end = p + root_size
    # CAI_HIGH_LEVEL_PATHFINDER v5：优化头（0x8a），1 字节 name index
    pf_off = p
    m = d[p]; p += 1
    if m != 0x8A:
        raise ValueError("pathfinder marker 0x%02x (expect 0x8a) @%d" % (m, pf_off))
    ni2 = d[p]; p += 1
    pf_size, p = cauleb_read(d, p)
    pf_hdr = d[pf_off:p]
    pf_end = p + pf_size
    # 扁平叶子流
    leaves = []
    while p < pf_end:
        off = p
        mk = d[p]; p += 1
        if mk not in LEAF_FIXED:
            raise ValueError("unexpected leaf marker 0x%02x @%d" % (mk, off))
        kind, w = LEAF_FIXED[mk]
        if kind == "u8":
            val = d[p]
        elif kind == "u16":
            val = struct.unpack_from("<H", d, p)[0]
        elif kind == "u32":
            val = struct.unpack_from("<I", d, p)[0]
        elif kind == "T":
            val = 1
        elif kind == "F":
            val = 0
        elif kind == "z":
            val = 0
        else:
            val = 1
        p += w
        leaves.append(Leaf(mk, val, off))
    if p != root_end or p != hdr["names_off"]:
        raise ValueError("leaf stream ends %d, root_end %d, names_off %d" % (p, root_end, hdr["names_off"]))
    strings = d[hdr["names_off"]:]
    # 校验字符串表
    n = struct.unpack_from("<H", strings, 0)[0]
    q = 2
    names = []
    for _ in range(n):
        ln = struct.unpack_from("<H", strings, q)[0]; q += 2
        names.append(strings[q:q + ln].decode("ascii")); q += ln
    if names != ["CAI_HLP_ROOT", "CAI_HIGH_LEVEL_PATHFINDER"]:
        raise ValueError("record names %r" % names)
    q += 8  # utf16 计数 + utf8 计数（均为 0）
    if q != len(strings):
        raise ValueError("string table trailing bytes")
    hdr["root_size"] = root_size
    hdr["pf_size"] = pf_size
    return hdr, leaves, root_hdr, pf_hdr, strings


# ---------------------------------------------------------------------------
# 语法解析（rpfm Pathfinder::read 的 Python 对等物）
# ---------------------------------------------------------------------------

class Hlp(object):
    def __init__(self):
        self.region_count = 0
        self.regions = []      # [{index, nodes:[Node]}]
        self.tail_lead = None  # 0
        self.tail_a = None     # [256*256] FE
        self.tail_dim = None   # 256
        self.tail_b = None     # [256*256] FE
        self.tail_c = None     # [256*256] 0

    @property
    def nodes(self):
        return [n for r in self.regions for n in r["nodes"]]

    @property
    def portals(self):
        return [pt for n in self.nodes for pt in n["portals"]]


def parse_leaves(leaves):
    """扁平叶子流 → Hlp 模型。"""
    vals = [l.value for l in leaves]
    i = 0

    def nxt():
        nonlocal i
        if i >= len(vals):
            raise ValueError("leaf stream ends early at field %d" % i)
        v = vals[i]; i += 1
        return v

    h = Hlp()
    h.region_count = nxt()
    for _ in range(h.region_count):
        region = nxt()
        ncount = nxt()
        nodes = []
        for _ in range(ncount):
            nid = nxt(); x = nxt(); y = nxt(); unk = nxt(); pc = nxt()
            portals = []
            for _ in range(pc):
                seg = [nxt() for _ in range(4)]
                cost = nxt(); target = nxt(); slot = nxt()
                f1 = nxt(); f2 = nxt()
                portals.append(dict(seg=seg, cost=cost, target=target, slot=slot, f1=f1, f2=f2))
            cross = [nxt() for _ in range(pc * (pc - 1))]
            nodes.append(dict(id=nid, x=x, y=y, unk=unk, portals=portals, cross=cross,
                              area=nid >> NODE_REGION_BITS, region=nid & ((1 << NODE_REGION_BITS) - 1)))
        h.regions.append(dict(index=region, nodes=nodes))
    rest = len(vals) - i
    d = int(round(((rest - 2) / 3) ** 0.5))
    if rest != 2 + 3 * d * d:
        raise ValueError("tail length %d does not fit a square table" % rest)
    h.tail_lead = vals[i]; i += 1
    h.tail_a = vals[i:i + d * d]; i += d * d
    h.tail_dim = vals[i]; i += 1
    assert h.tail_dim == d, (h.tail_dim, d)
    h.tail_b = vals[i:i + d * d]; i += d * d
    h.tail_c = vals[i:i + d * d]; i += d * d
    return h


def validate(h):
    """模型一致性检查 → (ok, [问题])。"""
    errs = []
    idxs = [r["index"] for r in h.regions]
    if idxs != list(range(h.region_count)):
        errs.append("region entries not contiguous 0..%d" % (h.region_count - 1))
    ids = [n["id"] for n in h.nodes]
    if len(set(ids)) != len(ids):
        errs.append("duplicate node ids")
    idset = set(ids)
    for n in h.nodes:
        if n["region"] >= (1 << NODE_REGION_BITS):
            errs.append("node id %d region field overflow" % n["id"])
        for pt in n["portals"]:
            if pt["target"] not in idset:
                errs.append("node id %d portal target %d unresolved" % (n["id"], pt["target"]))
            if pt["slot"] >= len(n["portals"]):
                errs.append("node id %d slot %d out of range" % (n["id"], pt["slot"]))
        want = len(n["portals"]) * (len(n["portals"]) - 1)
        if len(n["cross"]) != want:
            errs.append("node id %d crossing count %d != %d" % (n["id"], len(n["cross"]), want))
    # 节点必须归属所在 region 条目
    pos = {}
    for r in h.regions:
        for n in r["nodes"]:
            pos[n["id"]] = r["index"]
    for n in h.nodes:
        if n["region"] != pos[n["id"]]:
            errs.append("node id %d under region %d but encodes region %d"
                        % (n["id"], pos[n["id"]], n["region"]))
    for name, tab in (("tail_a", h.tail_a), ("tail_b", h.tail_b)):
        if tab and set(tab) != {TAIL_UNREACHABLE}:
            errs.append("%s not constant FE" % name)
    if h.tail_c and set(h.tail_c) != {0}:
        errs.append("tail_c not constant zero")
    return not errs, errs


# ---------------------------------------------------------------------------
# 重发射（字节级；编码策略与 CA 实证直方图一致）
# ---------------------------------------------------------------------------

def enc_small(v):
    if v == 0:
        return bytes([0x14])
    if v == 1:
        return bytes([0x15])
    if v < 0x100:
        return bytes([0x16, v])
    if v < 0x10000:
        return bytes([0x17]) + struct.pack("<H", v)
    return bytes([0x08]) + struct.pack("<I", v)


def enc_u16_native(v):
    if not 0 <= v < 0x10000:
        raise ValueError("u16 native field %d overflow" % v)
    return bytes([0x07]) + struct.pack("<H", v)


def emit_leaves(h):
    out = bytearray()
    out += enc_small(h.region_count)
    for r in h.regions:
        out += enc_u16_native(r["index"])
        out += enc_small(len(r["nodes"]))
        for n in r["nodes"]:
            out += enc_u16_native(n["id"])
            out += enc_u16_native(n["x"])
            out += enc_u16_native(n["y"])
            out += enc_small(n["unk"])
            out += enc_small(len(n["portals"]))
            for pt in n["portals"]:
                for s in pt["seg"]:
                    out += enc_u16_native(s)
                out += enc_small(pt["cost"])
                out += enc_u16_native(pt["target"])
                if not 0 <= pt["slot"] < 0x100:
                    raise ValueError("slot %d overflow" % pt["slot"])
                out += bytes([0x06, pt["slot"]])
                out += bytes([0x12 if pt["f1"] else 0x13])
                out += bytes([0x12 if pt["f2"] else 0x13])
            for c in n["cross"]:
                out += enc_small(c)
    out += enc_small(h.tail_lead)
    d = h.tail_dim
    out += (bytes([0x08]) + struct.pack("<I", TAIL_UNREACHABLE)) * (d * d)
    out += enc_small(d)
    out += (bytes([0x08]) + struct.pack("<I", TAIL_UNREACHABLE)) * (d * d)
    out += bytes([0x14]) * (d * d)
    return bytes(out)


def write_file(path, leaves_blob, creation, strings):
    root_size = 1 + 3 + len(cauleb(0))  # 仅供注释；实际按下面顺序拼
    body = bytearray()
    body += b"\x8a\x01"                       # CAI_HIGH_LEVEL_PATHFINDER v5 优化头
    body += cauleb(len(leaves_blob))
    body += leaves_blob
    root = bytearray()
    root += b"\x80\x00\x00\x00"               # CAI_HLP_ROOT v0 非优化头（marker 0x80）
    root += cauleb(len(body))
    root += body
    hdr = SIG_CAAB + struct.pack("<III", 0, creation, 16 + len(root))
    open(path, "wb").write(hdr + bytes(root) + strings)


# ---------------------------------------------------------------------------
# 重编号变换（+N 陆区、海区索引平移）
# ---------------------------------------------------------------------------

def renumber(h, sea_base, sea_shift, new_land):
    """原位修改：海区条目/节点 id/portal target 平移 + 插入 new_land 个零节点陆区条目。

    尾表维度烤死 256，region_count <= 256 时不动。
    """
    if h.region_count + new_land > 512:
        raise ValueError("region_count %d + %d > 512" % (h.region_count, new_land))
    # the engine keeps these tables inline with a fixed row stride of 256, so the dimension in the file must stay 256 whatever the region count
    for r in h.regions:
        if r["index"] >= sea_base:
            r["index"] += sea_shift
    for n in h.nodes:
        if n["region"] >= sea_base:
            n["region"] += sea_shift
            n["id"] = (n["area"] << NODE_REGION_BITS) | n["region"]
        for pt in n["portals"]:
            treg = pt["target"] & ((1 << NODE_REGION_BITS) - 1)
            if treg >= sea_base:
                pt["target"] += sea_shift
    # 在最后一个陆区（sea_base-1）之后插入新陆区条目（升序）
    new_entries = [dict(index=sea_base + k, nodes=[]) for k in range(new_land)]
    cut = next(i for i, r in enumerate(h.regions) if r["index"] >= sea_base + sea_shift)
    h.regions[cut:cut] = new_entries
    h.region_count += new_land
    return h


# ---------------------------------------------------------------------------
# 统计 / 报告
# ---------------------------------------------------------------------------

def stats_lines(h, hdr, path, ppd_path=None, land_prefix=187):
    L = []
    nodes = h.nodes
    portals = h.portals
    areas = sorted(set(n["area"] for n in nodes))
    zero = [r["index"] for r in h.regions if not r["nodes"]]
    max_id = max((n["id"] for n in nodes), default=0)
    L.append("file            %s (%d bytes)" % (path, os.path.getsize(path)))
    L.append("signature       %s  creation=%d" % (hdr["sig"].hex(), hdr["creation"]))
    L.append("root            CAI_HLP_ROOT v0 > CAI_HIGH_LEVEL_PATHFINDER v5 (flat leaf stream)")
    L.append("region_count    %d" % h.region_count)
    L.append("region entries  %d (contiguous 0..%d)" % (len(h.regions), h.region_count - 1))
    L.append("graph nodes     %d   portals %d   crossing-cost values %d"
             % (len(nodes), len(portals), sum(len(n["cross"]) for n in nodes)))
    L.append("node id space   area<<9|region; distinct areas %d %s; max id %d (<65536 -> u16 ok)"
             % (len(areas), areas, max_id))
    L.append("land (0..%d)    %d entries, %d nodes" % (
        land_prefix - 1,
        sum(1 for r in h.regions if r["index"] < land_prefix),
        sum(len(r["nodes"]) for r in h.regions if r["index"] < land_prefix)))
    L.append("sea  (%d..%d)  %d entries, %d nodes" % (
        land_prefix, h.region_count - 1,
        sum(1 for r in h.regions if r["index"] >= land_prefix),
        sum(len(r["nodes"]) for r in h.regions if r["index"] >= land_prefix)))
    L.append("zero-node regs  %d %s  (vanilla-legal: att_reg_terra_incognita + 8 lakes/seas)"
             % (len(zero), zero))
    L.append("max portals/node %d" % max((len(n["portals"]) for n in nodes), default=0))
    L.append("tail tables     dim=%d (baked 256, not region_count): lead=%s, A=FE, B=FE, C=0"
             % (h.tail_dim, h.tail_lead))
    if ppd_path:
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from t2_ppd import read_ppd
            ppd = read_ppd(ppd_path)
            tg_n = len(ppd.tile_groups)
            hlci_n = len({g[0] for g in ppd.tile_groups})
            L.append("ppd cross-ref   %s: land_regions=%d tile_groups=%d distinct_hlci=%d "
                     "(tile groups NOT referenced by hlp; hlp nodes = region×REGION_AREAS-index)"
                     % (os.path.basename(ppd_path), len(ppd.land_region_names), tg_n, hlci_n))
        except Exception as ex:  # noqa: BLE001
            L.append("ppd cross-ref   unavailable (%s)" % ex)
    ok, errs = validate(h)
    L.append("validate        %s%s" % ("OK" if ok else "FAIL", "" if ok else " :: " + "; ".join(errs[:5])))
    return L


def dump_regions_csv(h, path):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["region_index", "kind", "nodes", "portals", "areas",
                    "node_ids", "zero_cross_ok"])
        for r in h.regions:
            kind = "land" if r["index"] < 187 else "sea"
            ids = " ".join(str(n["id"]) for n in r["nodes"])
            w.writerow([r["index"], kind, len(r["nodes"]),
                        sum(len(n["portals"]) for n in r["nodes"]),
                        " ".join(str(a) for a in sorted(set(n["area"] for n in r["nodes"]))),
                        ids, "1"])


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="解析并打印统计/清单")
    p.add_argument("file")
    p.add_argument("--stats", action="store_true")
    p.add_argument("--dump-regions", action="store_true")
    p.add_argument("--ppd", help="同级 pathfinding.ppd（默认自动探测）")
    p.add_argument("--land-prefix", type=int, default=187, help="陆前缀长度（默认 187）")
    p.add_argument("--out", help="统计写入文件（默认 stdout）")

    p = sub.add_parser("roundtrip", help="字节级回环：读→模型→按 CA 策略重发射→比对")
    p.add_argument("file")
    p.add_argument("-o", "--out", help="重发射文件路径")
    p.add_argument("--report", help="报告写入文件")

    p = sub.add_parser("renumber", help="原型：+N 陆区 / 海区索引平移")
    p.add_argument("file")
    p.add_argument("--sea-base", type=int, default=187, help="原海区起始索引（默认 187）")
    p.add_argument("--sea-shift", type=int, required=True)
    p.add_argument("--new-land", type=int, required=True)
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--report", help="报告写入文件")
    p.add_argument("--stats-out", help="补丁文件统计写入文件")

    a = ap.parse_args(argv)

    if a.cmd == "parse":
        hdr, leaves, _rh, _ph, _st = read_file(a.file)
        h = parse_leaves(leaves)
        ppd = a.ppd
        if ppd is None:
            cand = os.path.join(os.path.dirname(os.path.abspath(a.file)), "pathfinding.ppd")
            ppd = cand if os.path.isfile(cand) else None
        lines = stats_lines(h, hdr, a.file, ppd, a.land_prefix)
        if a.dump_regions:
            rows = ["region_index,kind,nodes,portals,areas,node_ids,zero_cross_ok"]
            import io
            buf = io.StringIO()
            h2 = h
            w = csv.writer(buf)
            for r in h2.regions:
                kind = "land" if r["index"] < 187 else "sea"
                w.writerow([r["index"], kind, len(r["nodes"]),
                            sum(len(n["portals"]) for n in r["nodes"]),
                            " ".join(str(x) for x in sorted(set(n["area"] for n in r["nodes"]))),
                            " ".join(str(n["id"]) for n in r["nodes"]), 1])
            lines += ["", "--- regions ---"] + buf.getvalue().strip().splitlines()
        text = "\n".join(lines) + "\n"
        if a.out:
            open(a.out, "w").write(text)
            print("written %s" % a.out)
        else:
            sys.stdout.write(text)
        return 0

    if a.cmd == "roundtrip":
        hdr, leaves, _rh, _ph, strings = read_file(a.file)
        h = parse_leaves(leaves)
        ok, errs = validate(h)
        blob = emit_leaves(h)
        tmp = a.out or (a.file + ".rt")
        write_file(tmp, blob, hdr["creation"], strings)
        orig = open(a.file, "rb").read()
        new = open(tmp, "rb").read()
        identical = orig == new
        first_diff = next((i for i in range(min(len(orig), len(new))) if orig[i] != new[i]), None)
        rep = []
        rep.append("source        %s" % a.file)
        rep.append("sha256(orig)  %s" % sha256(a.file))
        rep.append("sha256(reemit) %s" % sha256(tmp))
        rep.append("bytes         orig %d, reemit %d, delta %+d" % (len(orig), len(new), len(new) - len(orig)))
        rep.append("byte-identical %s%s" % (identical, "" if identical else " (first diff @ %s)" % first_diff))
        rep.append("model-validate %s" % ("OK" if ok else "FAIL: " + "; ".join(errs[:5])))
        text = "\n".join(rep) + "\n"
        if a.report:
            open(a.report, "w").write(text)
        sys.stdout.write(text)
        return 0 if identical and ok else 1

    if a.cmd == "renumber":
        hdr, leaves, _rh, _ph, strings = read_file(a.file)
        h = parse_leaves(leaves)
        ok, errs = validate(h)
        if not ok:
            raise SystemExit("source model invalid: %s" % errs[:5])
        sea_nodes = sum(1 for n in h.nodes if n["region"] >= a.sea_base)
        sea_targets = sum(1 for n in h.nodes for pt in n["portals"]
                          if (pt["target"] & ((1 << NODE_REGION_BITS) - 1)) >= a.sea_base)
        sea_entries = sum(1 for r in h.regions if r["index"] >= a.sea_base)
        renumber(h, a.sea_base, a.sea_shift, a.new_land)
        ok2, errs2 = validate(h)
        blob = emit_leaves(h)
        write_file(a.out, blob, hdr["creation"], strings)
        rep = []
        rep.append("source         %s" % a.file)
        rep.append("transform      sea_base=%d sea_shift=+%d new_land=%d" % (a.sea_base, a.sea_shift, a.new_land))
        rep.append("region_count   %d -> %d (tail dim stays %d)" % (h.region_count - a.new_land, h.region_count, TAIL_DIM))
        rep.append("region entries %d -> %d (inserted %d zero-node land entries at %d..%d)" %
                   (h.region_count - a.new_land, len(h.regions), a.new_land, a.sea_base, a.sea_base + a.new_land - 1))
        rep.append("renumbered     %d sea region-index leaves, %d sea node ids, %d portal targets" %
                   (sea_entries, sea_nodes, sea_targets))
        rep.append("bytes          %d -> %d" % (os.path.getsize(a.file), os.path.getsize(a.out)))
        rep.append("re-validate    %s%s" % ("OK" if ok2 else "FAIL", "" if ok2 else " :: " + "; ".join(errs2[:5])))
        rep.append("output         %s (sha256 %s)" % (a.out, sha256(a.out)))
        text = "\n".join(rep) + "\n"
        if a.report:
            open(a.report, "w").write(text)
        sys.stdout.write(text)
        if a.stats_out:
            hdr2, leaves2, _r, _p, _s = read_file(a.out)
            h2 = parse_leaves(leaves2)
            open(a.stats_out, "w").write("\n".join(
                stats_lines(h2, hdr2, a.out, land_prefix=a.sea_base + a.new_land)) + "\n")
        return 0 if ok2 else 1

    return 1


if __name__ == "__main__":
    sys.exit(main())

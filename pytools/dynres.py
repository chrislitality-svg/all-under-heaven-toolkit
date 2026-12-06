#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dynres.py — Total War: ATTILA dynamic_resources.esf 离线读取 / 扩展工具（Mac 路线，无 Assembly Kit DLL）。

背景
----
dynamic_resources.esf 正常由 CA 的 ToolDataBuilderDll（Windows-only，经 CAIME/MapDataBuilder 调用）从三个
输入合成：campaign_maps/<map>/dynamic_resources.png（手绘资源图）+ dynamic_resources_database.xml（颜色→资源
映射）+ map.hex（格子归属）。本工具绕过 DLL，直接对 ESF 做"克隆条目"式扩展：新增区域的条目从既有供体
（donor）条目克隆结构，格坐标按新区域实际格子重新合成（需扩展版 map.hex）。

文件语义（对原版语料 121,580 B 实测，见 out/intel/dynamic_resources_分析.md）
------------------------------------------------------------------------------
CAMPAIGN_DYNAMIC_RESOURCES v0                根记录
├─ ascii  'yyyyMMddHHmmss'                   导出时间戳
└─ REGION_RESOURCE_INFO_BLOCK v0  [嵌套 N 组]  每组 = 一个有绘制资源的陆地区
   ├─ u16   0xFE00 + 陆地区索引               索引 = map.hex land_regions 数组下标
   │                                        （rpfm 侧同序：map_data.esf REGION_DATA 下标）
   └─ REGION_RESOURCE_INFO_AREAS_BLOCK v1 [嵌套 ≤3 组]  每组 = (资源链, 等级, 气候变体)
      ├─ ascii building_superchain           如 'att_sch_agriculture'
      ├─ u32  level 1..3                     = XML level 1..3（0 = 未绘制，不出现）
      ├─ ascii tile_upgrade_id               'farmland_northern' | 'farmland_mediterranean'
      └─ REGION_RESOURCE_AREAS_BLOCK v0 [嵌套 M 组]   每组 = 一个连通绘制区
         └─ u16[] (array47)                  扁平 (x, y) 格坐标对；x=列(东向), y=行(行 0=南, map.hex 序)

用法
----
  python3 dynres.py parse  FILE [--map-hex MAP.HEX] [--json OUT.json]
  python3 dynres.py extend FILE --regions CSV [--map-hex MAP.HEX] [--donor KEY] \
                            [--date YYYYMMDDHHMMSS] [--verbatim] [-o OUT.esf]
  python3 dynres.py selftest [--corpus FILE] [--map-hex MAP.HEX] [--outdir DIR]

extend 的 --regions CSV 列（首行表头必需）：
  region_key   新区域键（--map-hex 模式必须能在 land_regions 中找到，索引=其下标）
  donor_key    供体区域键（可省；默认自动选规模最接近的条目；也可用 0x… id）
  index        无 map.hex（幻影测试）模式必需：显式新索引（如 187）
  climate      可选覆盖：northern / mediterranean（默认沿用供体）
  seed         可选 "col,row" BFS 起点（默认区域主城格质心）

依赖（只读引用，不修改）：attila-mac/tools/esf.py（CAAB 读码底座，MIT/rpfm 派生）、
attila-map/s0/tools/maphex.py（map.hex 读码）。路径可用 --esf-lib/--maphex-lib 覆盖。

许可：MIT（沿 rpfm/attila-mac 链）；CAIME 线无关（未使用其代码）。
"""
import argparse
import copy
import csv
import json
import os
import struct
import sys
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_ROOT = os.path.dirname(HERE)                       # .../attila-map
WS_ROOT = os.path.dirname(TOOL_ROOT)                    # .../default-workspace
DEFAULT_ESF_LIB = os.path.join(WS_ROOT, "attila-mac", "tools", "esf.py")
DEFAULT_MAPHEX_LIB = os.path.join(TOOL_ROOT, "s0", "tools", "maphex.py")

REGION_KEY_BASE = 0xFE00


# --------------------------------------------------------------------- load deps
def load_esf_lib(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("attila_esf", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_maphex_lib(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("attila_maphex", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --------------------------------------------------------------------- model
class DynRes:
    """语义化 dynamic_resources.esf：原始 Node 树 + 便捷访问。"""

    def __init__(self, esfio, data):
        self.esfio = esfio
        self.raw = data
        self.esf = esfio.ESF.read(data, do_decompress=False)
        e = self.esf
        # 保存原始字符串表字节与根 marker，供逐字节保序写回
        self.orig_names_off = struct.unpack_from("<I", data, 12)[0]
        self.string_table = data[self.orig_names_off:]
        self.root_marker = data[16]
        self.creation = e.creation
        self.unknown = e.unknown
        self.sig = e.sig
        self.names = list(e.names)                 # 存储序
        self.utf8_order = self._read_utf8_order(data, self.orig_names_off)
        self.root = e.root
        kids = self.root.children()
        self.date = kids[0].value if kids and not kids[0].is_record else ""
        self.block = kids[1] if len(kids) > 1 and kids[1].is_record else None
        assert self.block and self.block.name == "REGION_RESOURCE_INFO_BLOCK", "结构异常"

    @staticmethod
    def _read_utf8_order(data, off):
        """返回字符串表内 utf8 条目的 (index, str) 存储序列（保序重建用）。"""
        p = off
        (n,) = struct.unpack_from("<H", data, p); p += 2
        for _ in range(n):
            (ln,) = struct.unpack_from("<H", data, p); p += 2 + ln
        (n16,) = struct.unpack_from("<I", data, p); p += 4
        for _ in range(n16):
            (cn,) = struct.unpack_from("<H", data, p); p += 2 + 2 * cn + 4
        (n8,) = struct.unpack_from("<I", data, p); p += 4
        entries = []
        for _ in range(n8):
            (ln,) = struct.unpack_from("<H", data, p); p += 2
            s = data[p:p + ln].decode("utf-8", "replace"); p += ln
            (idx,) = struct.unpack_from("<I", data, p); p += 4
            entries.append((idx, s))
        return entries

    # ---------------- 语义访问 ----------------
    def entries(self):
        """[(id, index, [ (superchain, level, climate, [ [(x,y),...], ... ] ), ... ]), ...] 按文件序。"""
        out = []
        for g in self.block.groups:
            rid = g[0].value
            combos = []
            for sub in g[1].groups:
                areas = []
                if len(sub) > 3 and sub[3].is_record:
                    for ag in sub[3].groups:
                        v = ag[0].value
                        areas.append([(v[i], v[i + 1]) for i in range(0, len(v), 2)])
                combos.append((sub[0].value, sub[1].value, sub[2].value, areas))
            out.append((rid, rid - REGION_KEY_BASE, combos))
        return out

    def total_tiles(self):
        return sum(len(a) for _, _, cs in self.entries() for *_, areas in cs for a in areas)

    # ---------------- 克隆式新增 ----------------
    def clone_extend(self, new_specs, maphex=None, verbatim=False):
        """new_specs: [{key,index,donor(idx),climate,seed}] → 原树上追加条目（原地修改，可重复调用）。
        追加成功返回新条目摘要列表。"""
        ents = {idx: (rid, combos) for rid, idx, combos in self.entries()}
        region_tiles = {}
        if maphex is not None:
            for i in range(maphex.capacity):
                h = maphex.decode(i)
                if not h["sea"] and 0 <= h["region"] < len(maphex.land_regions):
                    region_tiles.setdefault(h["region"], []).append((i % maphex.width, i // maphex.width))

        summary = []
        for spec in new_specs:
            idx = spec["index"]
            if idx in ents:
                raise ValueError("索引 %d (id 0x%X) 已存在" % (idx, REGION_KEY_BASE + idx))
            # 供体
            donor_idx = spec.get("donor")
            if donor_idx is None or donor_idx not in ents:
                donor_idx = self._default_donor(idx, region_tiles.get(idx), ents)
            rid_d, combos = ents[donor_idx]
            clim_override = spec.get("climate")

            # 新区域可用地格与 BFS 基准点
            tiles = region_tiles.get(idx) if maphex is not None else None
            seed = None
            if tiles:
                seed = spec.get("seed") or self._settlement_seed(maphex, idx)
                if seed is None or seed not in set(tiles):
                    seed = tiles[0]
                tiles = set(tiles)

            used_strings = set()
            new_groups = []
            stats = []
            sem_combos = []                                       # 语义登记用 (sc, lv, clim, areas)
            for superchain, level, climate, areas in combos:
                climate = clim_override or climate
                new_areas = []
                for area in areas:
                    quota = len(area)
                    if verbatim or not tiles:
                        coords = list(area)                      # 幻影/逐字克隆：坐标原样
                    else:
                        coords = self._take_area(tiles, quota, seed)
                        if not coords:
                            break                                 # 区域格子耗尽：本 combo 截止
                    new_areas.append(coords)
                    used_strings.update((superchain, climate))
                stats.append((superchain, level, climate, len(new_areas), sum(map(len, new_areas))))
                if new_areas:
                    new_groups.append(self._make_combo(self.esfio, superchain, level, climate, new_areas))
                    sem_combos.append((superchain, level, climate, new_areas))
            if not new_groups:
                raise ValueError("区域 %s 无可用地格，无法生成条目（可改用 --verbatim）" % spec["key"])
            entry_rec = self.esfio.Node(marker=0xC2, name="REGION_RESOURCE_INFO_AREAS_BLOCK",
                                        version=1, flags=0xC0, groups=new_groups)
            id_node = self.esfio.Node(marker=0x07, value=REGION_KEY_BASE + idx)
            self.block.groups.append([id_node, entry_rec])
            ents[idx] = (REGION_KEY_BASE + idx, sem_combos)      # 语义登记：可被后续 spec 选为供体
            summary.append({"key": spec["key"], "index": idx, "id": REGION_KEY_BASE + idx,
                            "donor_index": donor_idx, "donor_id": rid_d,
                            "combos": stats, "verbatim": verbatim or tiles is None})
        return summary

    def _default_donor(self, idx, tiles, ents):
        """无显式供体时：选 (组合数==3) 且总格数最接近新区域规模的中位条目；无 map.hex 时取全库中位。"""
        cands = []
        for i, (rid, combos) in ents.items():
            n = sum(len(a) for *_, areas in combos for a in areas)
            cands.append((i, n))
        if tiles is not None:
            target = len(tiles)
        else:
            target = sorted(n for _, n in cands)[len(cands) // 2]
        best = None
        for i, n in cands:
            ncombos = len(ents[i][1])
            score = abs(n - target) + (0 if ncombos >= 3 else 1000)
            if best is None or score < best[0]:
                best = (score, i)
        return best[1]

    def _settlement_seed(self, maphex, idx):
        """主城槽（slot==0）格质心，四舍五入到区域内格。"""
        acc = []
        for i in range(maphex.capacity):
            h = maphex.decode(i)
            if h["slot"] == 0 and h["region"] == idx and not h["sea"]:
                acc.append((i % maphex.width, i // maphex.width))
        if not acc:
            return None
        cx = sum(a[0] for a in acc) / len(acc)
        cy = sum(a[1] for a in acc) / len(acc)
        return min(acc, key=lambda t: (t[0] - cx) ** 2 + (t[1] - cy) ** 2)

    @staticmethod
    def _take_area(tiles, quota, near):
        """单源 BFS 取 quota 个 8 连通格：起点取剩余格中距 near（主城）最近者；
        保证每个 area 自身连通（与 DLL 分组规则一致），配额不足取尽即止。"""
        if not tiles:
            return []
        start = min(tiles, key=lambda t: (t[0] - near[0]) ** 2 + (t[1] - near[1]) ** 2)
        tiles.discard(start)
        got = [start]
        q = deque([start])
        while q and len(got) < quota:
            t = q.popleft()
            x, y = t
            for n in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1),
                      (x - 1, y - 1), (x + 1, y - 1), (x - 1, y + 1), (x + 1, y + 1)):
                if n in tiles:
                    tiles.discard(n)
                    got.append(n)
                    q.append(n)
        return got

    def _make_combo(self, esfio, superchain, level, climate, areas):
        nodes = []
        for val, marker in ((superchain, 0x0F), (level, 0x15 if level == 1 else (0x16 if level < 256 else 0x08)),
                            (climate, 0x0F)):
            nodes.append(esfio.Node(marker=marker, value=val))
        areas_groups = []
        for coords in areas:
            flat = [c for xy in coords for c in xy]
            areas_groups.append([esfio.Node(marker=0x47, value=flat)])
        areas_rec = esfio.Node(marker=0xC0, name="REGION_RESOURCE_AREAS_BLOCK",
                               version=0, flags=0xC0, groups=areas_groups)
        nodes.append(areas_rec)
        return nodes

    # ---------------- 写回 ----------------
    def encode(self, date=None):
        """写 CAAB 字节。保留原根 marker 与字符串表存储序 → 未修改时与原文件逐字节相同。
        新字符串（克隆不引入；保险起见支持）追加到表尾，索引续接。"""
        esfio = self.esfio
        root = copy.deepcopy(self.root)
        if date is not None:
            root.groups[0] = [esfio.Node(marker=0x0F, value=date)]

        # 字符串登记：保持原表 (index, str) 存储序；新字符串追加到表尾并续接索引。
        u8_stored = list(self.utf8_order)
        u8_next = (max((i for i, _ in u8_stored), default=-1)) + 1

        def intern_u8(s):
            nonlocal u8_next
            for i, t in u8_stored:
                if t == s:
                    return i
            i = u8_next
            u8_next += 1
            u8_stored.append((i, s))
            return i
        _ = intern_u8                                             # 保留扩展点（当前克隆不新增字符串）

        def collect(n):
            if n.is_record:
                for c in n.children():
                    collect(c)
            elif n.marker == 0x0F:
                intern_u8(n.value)
        collect(root)

        # 写节点用的索引序列表（writer 以 list.index 反查）
        u8_list = [s for _, s in sorted(u8_stored, key=lambda t: t[0])]
        u16_list = []

        w = esfio.W()
        _write_node(esfio, w, root, True, self.names, u8_list, u16_list, root_marker=self.root_marker)
        nodes = bytes(w.o)

        st = esfio.W()
        st.u16(len(self.names))
        for s in self.names:
            st.s_u8(s)
        st.u32(0)                                     # utf16 表原样为空
        st.u32(len(u8_stored))
        for i, s in u8_stored:                        # 存储序（与原文件逐字节一致的关键）
            st.s_u8(s); st.u32(i)

        out = esfio.W()
        out.raw(self.sig)
        out.u32(self.unknown)
        out.u32(self.creation)
        out.u32(16 + len(nodes))
        out.raw(nodes)
        out.raw(bytes(st.o))
        return bytes(out.o)


# --------------------------------------------------------------- CAAB writer
# 自 attila-mac/tools/esf.py 的 _write_node 派生（MIT，rpfm 链）；
# 差异：根 marker 按原文件保留（CA 的 DLL 写 0x80，即"3 字节头但不置 0x20 位"），
# 这是与原版 dynamic_resources.esf 逐字节一致的必要条件。
def _write_node(esfio, w, n, is_root, names, u8s, u16s, root_marker=None):
    if n.is_record:
        flags = (n.flags & 0x60) | 0x80
        if flags & 0x20:
            w.u8(flags)
            w.u16(names.index(n.name)); w.u8(n.version)
        elif is_root:
            w.u8(root_marker if root_marker is not None else (flags | 0x20))
            w.u16(names.index(n.name)); w.u8(n.version)
        else:
            ni = names.index(n.name)
            if ni > 511:
                raise ValueError("name index > 511 needs non-optimized header")
            w.u8(flags | ((n.version & 0x0F) << 1) | ((ni >> 8) & 1))
            w.u8(ni & 0xFF)
        if flags & 0x40:
            gblob = esfio.W()
            for g in n.groups:
                gb = esfio.W()
                for c in g:
                    _write_node(esfio, gb, c, False, names, u8s, u16s)
                gblob.cauleb(len(gb.o)); gblob.raw(bytes(gb.o))
            w.cauleb(len(gblob.o))
            w.cauleb(len(n.groups))
            w.raw(bytes(gblob.o))
        else:
            body = esfio.W()
            for c in n.groups[0]:
                _write_node(esfio, body, c, False, names, u8s, u16s)
            w.cauleb(len(body.o))
            w.raw(bytes(body.o))
        return
    m, v = n.marker, n.value
    if m == 0x0E:
        w.u8(m); w.u32(u16s.index(v))
    elif m == 0x0F:
        w.u8(m); w.u32(u8s.index(v))
    elif m in esfio.ARRAY_MARKERS:
        if m == 0x46:
            w.u8(m); w.cauleb(len(v)); w.raw(v)
            return
        kind = esfio.ARRAY_MARKERS[m]
        body = esfio.W()
        for x in v:
            if kind == "bools": body.u8(1 if x else 0)
            elif kind in ("u16", "angle"): body.u16(x)
            elif kind == "u8": body.u8(x)
            elif kind == "i8": body.raw(struct.pack("<b", x))
            elif kind == "i16": body.raw(struct.pack("<h", x))
            elif kind == "u32": body.u32(x)
            elif kind == "i32": body.i32(x)
            elif kind == "f32": body.f32(x)
            elif kind == "f64": body.f64(x)
            else:
                raise ValueError("clone 路径未覆盖数组元素类型 %s（0x%02x）" % (kind, m))
        w.u8(m); w.cauleb(len(body.o)); w.raw(bytes(body.o))
    elif m in (0x12, 0x13, 0x14, 0x15, 0x19, 0x1D):
        w.u8(m)
    elif m == 0x16: w.u8(m); w.u8(v)
    elif m == 0x17: w.u8(m); w.u16(v)
    elif m == 0x01: w.u8(m); w.u8(1 if v else 0)
    elif m == 0x02: w.u8(m); w.raw(struct.pack("<b", v))
    elif m == 0x03: w.u8(m); w.raw(struct.pack("<h", v))
    elif m == 0x04: w.u8(m); w.i32(v)
    elif m == 0x05: w.u8(m); w.i64(v)
    elif m == 0x06: w.u8(m); w.u8(v)
    elif m == 0x07: w.u8(m); w.u16(v)
    elif m == 0x08: w.u8(m); w.u32(v)
    elif m == 0x09: w.u8(m); w.u64(v)
    elif m == 0x0A: w.u8(m); w.f32(v)
    elif m == 0x0B: w.u8(m); w.f64(v)
    elif m == 0x0C: w.u8(m); w.f32(v[0]); w.f32(v[1])
    elif m == 0x0D: w.u8(m); w.f32(v[0]); w.f32(v[1]); w.f32(v[2])
    elif m == 0x10: w.u8(m); w.u16(v)
    else:
        raise ValueError("clone 路径未覆盖标量 marker 0x%02x" % m)


# --------------------------------------------------------------- CLI: parse
def cmd_parse(a):
    esfio = load_esf_lib(a.esf_lib)
    dr = DynRes(esfio, open(a.file, "rb").read())
    maphex = load_maphex_lib(a.maphex_lib) if a.map_hex else None
    mh = maphex.MapHex(a.map_hex) if maphex else None
    ents = dr.entries()
    print("file       : %s (%d B)" % (a.file, len(dr.raw)))
    print("date/creation: %s / %d" % (dr.date, dr.creation))
    print("entries    : %d  ids 0x%X..0x%X  tiles=%d areas=%d" %
          (len(ents), min(e[0] for e in ents), max(e[0] for e in ents), dr.total_tiles(),
           sum(len(areas) for _, _, cs in ents for *_, areas in cs)))
    used = sorted(e[1] for e in ents)
    print("indices    : %d used, missing: %s" %
          (len(used), [i for i in range((mh.land_regions and len(mh.land_regions)) or (max(used) + 1))
                       if i not in set(used)]))
    if mh:
        miss = [i for i in range(len(mh.land_regions)) if i not in set(used)]
        print("map.hex    : %dx%d land=%d sea=%d；缺失区域键: %s" %
              (mh.width, mh.height, len(mh.land_regions), len(mh.sea_regions),
               [mh.land_regions[i] for i in miss]))
    if a.json:
        doc = {"file": a.file, "date": dr.date, "entries": []}
        for rid, idx, combos in ents:
            doc["entries"].append({
                "id": rid, "index": idx,
                "region_key": mh.land_regions[idx] if mh and idx < len(mh.land_regions) else None,
                "combos": [{"superchain": s, "level": l, "climate": c,
                            "areas": areas} for s, l, c, areas in combos]})
        with open(a.json, "w") as f:
            json.dump(doc, f, ensure_ascii=False)
        print("json       : %s" % a.json)
    return 0


# --------------------------------------------------------------- CLI: extend
def cmd_extend(a):
    esfio = load_esf_lib(a.esf_lib)
    dr = DynRes(esfio, open(a.file, "rb").read())
    maphex = load_maphex_lib(a.maphex_lib) if a.map_hex else None
    mh = maphex.MapHex(a.map_hex) if maphex else None

    with open(a.regions, newline="") as f:
        rows = list(csv.DictReader(f))
    specs = []
    for r in rows:
        key = (r.get("region_key") or "").strip()
        if not key:
            continue
        idx = r.get("index") and int(r["index"])
        if mh is not None:
            if key in mh.land_regions:
                idx = mh.land_regions.index(key)
            elif idx is None:
                raise SystemExit("区域 %s 不在 map.hex land_regions 中，且未给 index" % key)
        if idx is None:
            raise SystemExit("无 --map-hex 时 CSV 必须提供 index 列（幻影模式）")
        donor = r.get("donor_key") or a.donor
        if donor:
            if donor.startswith("0x") or donor.isdigit():
                donor = int(donor, 0) - REGION_KEY_BASE
            elif mh is not None and donor in mh.land_regions:
                donor = mh.land_regions.index(donor)
            else:
                by_key = {mh.land_regions[i]: i for i in range(len(mh.land_regions))} if mh else {}
                if donor not in by_key:
                    raise SystemExit("供体 %s 无法解析为索引" % donor)
                donor = by_key[donor]
        seed = None
        if r.get("seed"):
            sx, sy = r["seed"].split(","); seed = (int(sx), int(sy))
        specs.append({"key": key, "index": idx, "donor": donor,
                      "climate": (r.get("climate") or None), "seed": seed})

    before = len(dr.entries())
    summary = dr.clone_extend(specs, maphex=mh, verbatim=a.verbatim)
    out = dr.encode(date=a.date)
    with open(a.output, "wb") as f:
        f.write(out)
    print("条目 %d → %d，写出 %s (%d B)" % (before, before + len(summary), a.output, len(out)))
    for s in summary:
        print("  + %-34s id=0x%04X idx=%-3d donor idx=%s  combos=%s" %
              (s["key"], s["id"], s["index"], s["donor_index"],
               "; ".join("%s L%d %s:%dt/%da" % (sc[:3], lv, cl[9:13], nt, na)
                         for sc, lv, cl, na, nt in s["combos"])))
    return 0


# --------------------------------------------------------------- CLI: selftest
def hex_neighbors(x, y):
    """8 邻域（DLL 分组实测规则：原版 2315/2315 区域均 8-连通）。"""
    return [(x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1),
            (x - 1, y - 1), (x + 1, y - 1), (x - 1, y + 1), (x + 1, y + 1)]


def connected(area):
    """8 邻域连通性检查。"""
    s = set(area)
    seen = {area[0]}
    q = deque([area[0]])
    while q:
        t = q.popleft()
        for n in hex_neighbors(*t):
            if n in s and n not in seen:
                seen.add(n); q.append(n)
    return len(seen) == len(s)


def cmd_selftest(a):
    esfio = load_esf_lib(a.esf_lib)
    maphex = load_maphex_lib(a.maphex_lib)
    corpus = a.corpus
    raw = open(corpus, "rb").read()
    outdir = a.outdir
    os.makedirs(outdir, exist_ok=True)
    ok = True

    # T1 原版逐字节回环
    dr = DynRes(esfio, raw)
    enc = dr.encode()
    t1 = enc == raw
    print("[T1] 原版逐字节回环: %s (%d B)" % ("PASS" if t1 else "FAIL", len(enc)))
    if not t1:
        for i in range(min(len(enc), len(raw))):
            if enc[i] != raw[i]:
                print("     first diff @0x%x" % i); break
    ok &= t1

    # T2 原版数据连通性（校验 odd-r 六邻域假设）
    ents = dr.entries()
    areas = [ar for _, _, cs in ents for *_, ars in cs for ar in ars]
    nconn = sum(1 for ar in areas if connected(ar))
    print("[T2] 原版区域连通性(8 邻域): %d/%d (%.1f%%)" % (nconn, len(areas), 100.0 * nconn / len(areas)))

    # T3 map.hex 交叉验证：原版条目 id ↔ 地格区域索引
    mh = maphex.MapHex(a.map_hex)
    used = {idx for _, idx, _ in ents}
    mism = tot = 0
    for rid, idx, combos in ents:
        for *_, ars in combos:
            for ar in ars:
                for x, y in ar:
                    h = mh.decode(y * mh.width + x)
                    tot += 1
                    if h["region"] != idx:
                        mism += 1
    print("[T3] id↔map.hex 区域索引: %d 格检查, %d 不符 %s" % (tot, mism, "PASS" if mism == 0 else "FAIL"))
    ok &= mism == 0

    # T4 真实扩展：给 5 个无农田区补条目（map.hex 模式，BFS 重合成坐标）
    missing = [i for i in range(len(mh.land_regions)) if i not in used]
    csv_path = os.path.join(outdir, "t4_regions.csv")
    with open(csv_path, "w", newline="") as f:
        wr = csv.writer(f); wr.writerow(["region_key"])
        for i in missing:
            wr.writerow([mh.land_regions[i]])
    t4_out = os.path.join(outdir, "t4_extended.esf")
    dr4 = DynRes(esfio, raw)
    s4 = dr4.clone_extend([{"key": mh.land_regions[i], "index": i} for i in missing],
                          maphex=mh, verbatim=False)
    b4 = dr4.encode()
    open(t4_out, "wb").write(b4)
    ents4 = dr4.entries()
    good = len(ents4) == len(mh.land_regions)
    good &= all(not s["verbatim"] for s in s4)
    good &= ents4[:len(ents)] == ents              # 语义前缀不变：原 182 条目逐一相等
    for rid, idx, combos in ents4:                 # 新条目：格归属 + 连通性
        if idx not in missing:
            continue
        for *_, ars in combos:
            for ar in ars:
                if not ar or not connected(ar):
                    good = False
                for x, y in ar:
                    h = mh.decode(y * mh.width + x)
                    if h["region"] != idx:
                        good = False
    print("[T4] map.hex 补 5 区（%s）: %s → %s (%d B) %s" %
          (",".join(mh.land_regions[i][:12] for i in missing), len(raw), t4_out, len(b4),
           "PASS" if good else "FAIL"))
    ok &= good

    # T5 独立解析器复验（ref/esf_v2.py，只读）
    sys.path.insert(0, os.path.join(TOOL_ROOT, "ref"))
    try:
        from esf_v2 import ESF as ESFv2
        e2 = ESFv2(t4_out)
        n = sum(1 for _ in e2.walk())
        blk2 = [c for c in e2.root.children if c.name == "REGION_RESOURCE_INFO_BLOCK"][0]
        t5 = len(blk2.groups) == len(mh.land_regions)
        print("[T5] esf_v2 独立解析: nodes=%d entries=%d %s" % (n, len(blk2.groups), "PASS" if t5 else "FAIL"))
        ok &= t5
    except ImportError as ex:
        print("[T5] esf_v2 不可用，跳过 (%s)" % ex)

    # T6 23 区幻影扩展（模拟实际 Mod：索引 187..209，verbatim 坐标测试）
    csv6 = os.path.join(outdir, "t6_regions.csv")
    with open(csv6, "w", newline="") as f:
        wr = csv.writer(f); wr.writerow(["region_key", "index"])
        for k in range(23):
            wr.writerow(["att_reg_new_%02d" % k, 187 + k])
    t6_out = os.path.join(outdir, "t6_phantom23.esf")
    dr6 = DynRes(esfio, raw)
    dr6.clone_extend([{"key": "att_reg_new_%02d" % k, "index": 187 + k} for k in range(23)], verbatim=True)
    b6 = dr6.encode()
    open(t6_out, "wb").write(b6)
    sys.path.insert(0, os.path.join(TOOL_ROOT, "ref"))
    from esf_v2 import ESF as ESFv2
    e6 = ESFv2(t6_out)
    blk6 = [c for c in e6.root.children if c.name == "REGION_RESOURCE_INFO_BLOCK"][0]
    ids6 = sorted(g[0].value for g in blk6.groups)
    t6 = len(blk6.groups) == 205 and ids6[-1] == REGION_KEY_BASE + 209
    print("[T6] 23 区幻影扩展: %d B, entries=%d, max id=0x%X %s" %
          (len(b6), len(blk6.groups), ids6[-1], "PASS" if t6 else "FAIL"))
    ok &= t6

    print("selftest:", "ALL PASS" if ok else "HAS FAILURES")
    return 0 if ok else 1


# --------------------------------------------------------------- main
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--esf-lib", default=DEFAULT_ESF_LIB)
    p.add_argument("--maphex-lib", default=DEFAULT_MAPHEX_LIB)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("parse")
    s.add_argument("file")
    s.add_argument("--map-hex")
    s.add_argument("--json")
    s.set_defaults(fn=cmd_parse)

    s = sub.add_parser("extend")
    s.add_argument("file")
    s.add_argument("--regions", required=True)
    s.add_argument("--map-hex")
    s.add_argument("--donor")
    s.add_argument("--date")
    s.add_argument("--verbatim", action="store_true",
                   help="幻影模式：克隆供体坐标原样（测试用；格坐标不属于新区域）")
    s.add_argument("-o", "--output", required=True)
    s.set_defaults(fn=cmd_extend)

    s = sub.add_parser("selftest")
    s.add_argument("--corpus", default=os.path.join(
        TOOL_ROOT, "out", "staging", "vanilla_corpus", "campaign_maps",
        "main_attila_map", "dynamic_resources.esf"))
    s.add_argument("--map-hex", default=os.path.join(TOOL_ROOT, "s0", "template_map.hex"))
    s.add_argument("--outdir", default=os.path.join(TOOL_ROOT, "out", "gate1", "dynres"))
    s.set_defaults(fn=cmd_selftest)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())

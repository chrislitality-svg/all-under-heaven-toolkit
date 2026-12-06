#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""t1_mapdata.py — Total War: ATTILA map_data.esf REGION_DATA 全字段解析 / 字节级回环 / 新增区域（T1）。

T1 是四个自研格式工具里唯一的纯逆向项（CAIME 也不生成 map_data.esf——该文件由 CA 的
ToolDataBuilderDll 产出）。本工具不依赖任何游戏目录，只消费语料库原版文件。

v2（2026-10-28，回应审阅"add-region 不计算邻接/槽位"）
----------------------------------------------------
1. **add-region 实算邻接**：新区连通性 5 块由网格 6 邻环实测生成（原为清空）：
   - 邻居集合 = 新区涂色格 6 邻环上出现的全部异区索引（对原版 224 区重算与存储值
     224/224 全等，见 verify 的 connectivity_gridmatch）；
   - 块类别：SAME/OTHER 按 ESF is_sea 位相等（原版 1376/1376 一致）；
     TRAVERSABLE 判定：陆-陆 = 存在可通行-可通行邻边（map.hex 通行位，经 --hex-map 提供），
     陆-海 = 该海即港口所在海；无可通行数据时回退：terra_incognita→NONTRAVERSABLE，
     其余陆邻→TRAVERSABLE；
   - 权重实证公式：TRAVERSABLE_SAME = 本区中与对方存在 ≥1 条可通行邻边的可通行格数
     （原版 659/780 精确、779/780 |Δ|≤2，残差为 ppd 过渡格）；NONTRAVERSABLE_* =
     本区与对方接壤的格数（原版 194/194 与 92/92 精确）；陆-海 TRAVERSABLE 为近似
     （原版公式疑依赖 ppd/滩地图层，不可从 map_data+map.hex 复原）；
   - 对称性：给每个被触及邻区回写镜像条目（块号相同、权重按对方侧实算）。
   - 索引空间注意：网格 remap（海 +1）之后、新区 record 插入之前，recs/keys 仍是
     旧列表——凡以网格值 j 查 recs/keys 必须先折算 _old(j)=j-1 (j>new_idx)；存入
     ESF 的邻区索引/sea_link 一律用新空间值（selftest 阶段 2b 沿海 --port 冒烟覆盖）。
2. **add-region 实算 SETTLEMENT_INFO**（原为模板整体平移）：
   - SLOT_ARRAY_BLOCK = map.hex TownSlots 层：槽位值 0=主城、1=港口（→PORT 块，不占
     SLOT_ARRAY）、2..N=次级聚落；块序=层值升序（去掉 1）；SLOT_AREA=该层值全部格
     （(x,y) 字典序），SLOT_POSITIONS⊆AREA（主城=首都格，即 slot0 语义）；
   - LOGICAL_POSITION_BIT_ARRAY = TownSprawl 层 ∪ 港口格 ∪ 水线外溢 的位图
     （水线外溢=与本区足迹 6 邻接、sprawl=1 且属海区的格；原版 186/186 全等，
     其中 60 个临水城镇共 224 格外溢格；hex 未画 sprawl 时合成首都格半径 4 的
     六邻球，与原版最小足迹 58~66 格同量级）；
   - --port：港口结构克隆自原版港区（默认模板带港则用模板，否则 alexandria），锚定到
     新区最近海邻的涂色格；尾标量 sea_link/anchor 实算（67/67 港区实证：sea_link=港口
     毗邻海区索引，anchor=港旁该海区格）。selftest 阶段 2b 用沿海 dummy 冒烟覆盖。
3. **widen 子命令**：HEX_MAP_DATA 网格扩列（如 1016→1168），语义同 hexbuild resize
   （每新列=原末列拷贝、原列字节不变）；同步：u32 宽度、U8Array 长度 CAULEB、
   受影响区域的 [4..7]/[8]/世界 bbox 及其面积块计数/bbox、三处全图世界范围 COORD2D
   （REGIONS_DATA / 两处 THEATRE，右缘 x 按新宽/原宽线性放大）。

底层（span-preserving CAAB 编解码器）
------------------------------------
改编自 attila-mac/tools/esf.py（MIT / rpfm_lib 派生；只读引用其语义，未修改原文件）。
与 esf.py 的差别：每个节点记住自己的**原始字节编码**（record 头、CAULEB 尺寸字段的原始
字节串、标量 payload）。写回时：
  * 未改动的尺寸 → 逐字节复用原始编码（含游戏写入器的 5 字节 0x80 补齐 CAULEB）；
  * 改动过的尺寸 → 沿用原字节数重编码（放不下则退最短编码）。
因此未修改文件的 roundtrip **按构造字节精确**；修改文件的编码风格与原版最大程度一致。

REGION_DATA 字段图（对 main_attila_map 原版 224 条实测；详见 out/gate1/t1_report.md）
----------------------------------------------------------------------------------
MAP_DATA
├ THEATRES_AND_REGIONS_FOR_UI/THEATRE : ascii 地图id(1564135515) + COORD2D 全图左上/右下
│    └ REGION_KEYS：186 组 (ascii 区域key, Coord2d 城镇世界坐标)，**按 key 字典序**
│                    （186 = has_town 数 = s0/settlements_main_attila.csv 行数）
└ REGIONS_DATA
   ├ trade_nodes (空)  ├ bridges (空 C3 数组)
   ├ theatres/CAMPAIGN_THEATRE v3 : COORD2D×2 + ascii id + HEX_MAP_DATA v3
   │    └ HEX_MAP_DATA : u32 width=1016, u32 height=720, U8Array 1016*720*7
   │                      每格 byte0 = REGIONS_BLOCK 区域索引（=涂色，已验证）
   ├ COORD2D (0,0) / (678.5,556.14)  全图世界包围盒
   ├ REGIONS_BLOCK：224 组 REGION_DATA v0：
   │    [0]  ascii  区域 key（= db regions.key）
   │    [1]  u8     is_sea（0/1；att_sea_lake 与 7 个未涂色海区在 ESF 里=0，与 DB 相反）
   │    [2]  Coord2d 区域世界包围盒左上  [3] Coord2d 右下
   │    [4..7] u16 min_cell_x,min_cell_y,max_cell_x,max_cell_y（=网格涂色 bbox，224/224）
   │    [8]  u32(opt) 区域格数（=网格 byte0==idx 计数，224/224；=sum 各 AREA 格数）
   │    [9..13] CONNECTIVITY_DIRECT_{TRAVERSABLE,NONTRAVERSABLE}_{SAME,OTHER}、
   │             CONNECTIVITY_LAND_INDIRECT_VIA_FORD：每组 (u16 邻区索引, u16 权重)；
   │             SAME=同海陆类型（780/780 验证），全文件对称（0 反例）
   │    [14] REGION_AREAS：N 组 REGION_AREA_DATA v2（13 值）：
   │         [0]u8 面积类型{0,1,3,4,6,7,8} [1][2]世界bbox [3]u16 面积id(多为0,大值未知)
   │         [4..7]u16 格bbox [8][9]u16[] 打包边/位数据(语义未定,克隆保留/置空)
   │         [10][11]u16 代表格 [12]u32(opt) 面积格数
   │    [15] bool has_town（=CAIME MapDataConfigPostProcessor 的 Value[15]；True 恰 186）
   │    [16] SETTLEMENT_INFO（仅 has_town=True，恰 186 个）：
   │         LOGICAL_POSITION_BIT_ARRAY (u16 bbox×2, u32 stride=宽, U8Array 位图 ceil(w*h/8))
   │         SLOT_ARRAY_BLOCK 每组 (SLOT_POSITIONS_BLOCK(u16 x,y),
   │                                 SLOT_AREA_BLOCK(M 组 u16 x,y))   槽位 3..6
   │         PORT_POSITIONS_BLOCK (0/1 组)  PORT_AREA_BLOCK (0+ 组)
   │         —— 有港 = PORT_AREA_BLOCK 组数>0；槽位增删 = CAIME 的"复制主槽"语义
   │    尾 4 标量：i32 0 | u16 临海区索引(0xFFFF=无) | u16 x | u16 y（无则 0,0）
   ├ ASCIISA ×3：战场地形 8 / 植被 16 / attrition 9（查表名）
   └ U32Array 224：每区域 ARGB 调色板（0xFF alpha、224 值互异、位置对齐 REGIONS_BLOCK；
                    **非** db regions 的 RGB 直存——变换未知，扩展时保持位置对齐+不重复即可）

不变量（out/intel/dynamic_resources_分析.md §2）
-----------------------------------------------
map.hex land_regions ≡ REGION_DATA 陆前缀（前 187 条，0..186 含 terra_incognita(idx 171)），
海区在后（187..223，37 条）。新增陆区必须**追加在陆前缀之后、海区之前**（新索引=187），
海区整体后移一位；本工具同步 remap：网格 byte0、全部 CONNECTIVITY 邻区索引、尾标量临海
区索引、调色板位置。绝不插入重排（否则 dynres 0xFE00+index 与 REGION_DATA 错位）。

用法
----
  python3 t1_mapdata.py parse      FILE [--csv s0.csv] [--json OUT]
  python3 t1_mapdata.py roundtrip  FILE [-o OUT.esf] [--expect-sha SHA]
  python3 t1_mapdata.py add-region FILE OUT --key K (--seed col,row --count N |
                                 --hex-map MAP.HEX [--hex-region KEY])
                                 [--clone KEY] [--slots N] [--port] [--port-donor KEY]
                                 [--color RRGGBB] [--no-region-keys]
  python3 t1_mapdata.py verify     FILE [--expect-regions N] [--key K] [--json OUT]
  python3 t1_mapdata.py widen      FILE OUT --to N   # 网格扩列（hexbuild resize 语义）
  python3 t1_mapdata.py selftest   [--corpus FILE] [--outdir DIR]   # 阶段1-5 全自动验收

依赖：仅 Python 3.8+ 标准库。
"""

import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys
from collections import deque

# grid cell: the first two bytes are a little-endian u16, area << 9 | region, so the region index has 9 bits (0..511)
def REG(g, i): return g[i * 7] | ((g[i * 7 + 1] & 1) << 8)
def SETREG(g, i, v): g[i * 7] = v & 255; g[i * 7 + 1] = (g[i * 7 + 1] & 0xFE) | (v >> 8)


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_CORPUS = os.path.join(
    ROOT, "out", "staging", "vanilla_corpus", "campaign_maps",
    "main_attila_map", "map_data.esf")
DEFAULT_CSV = os.path.join(ROOT, "s0", "settlements_main_attila.csv")
VANILLA_SHA = "d58753162525cdd40797b49c7e0cca07899065784a04ec4eb626819bd7cbb23d"

CONNECTIVITY_NAMES = [
    "CONNECTIVITY_DIRECT_TRAVERSABLE_SAME",
    "CONNECTIVITY_DIRECT_NONTRAVERSABLE_SAME",
    "CONNECTIVITY_DIRECT_TRAVERSABLE_OTHER",
    "CONNECTIVITY_DIRECT_NONTRAVERSABLE_OTHER",
    "CONNECTIVITY_LAND_INDIRECT_VIA_FORD",
]

# 六邻环（flat-top offset grid，按列奇偶；与 pytools/hexbuild.py、CAIME
# Hex.Directions_FlatTop 一致：第一坐标=列 Q，第二坐标=行 R）
NBR_EVEN = ((0, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0))
NBR_ODD = ((0, 1), (1, 1), (1, 0), (0, -1), (-1, 0), (-1, 1))


def hex_neighbours(x, y, w, h):
    table = NBR_EVEN if (x & 1) == 0 else NBR_ODD
    for dq, dr in table:
        q, r = x + dq, y + dr
        if 0 <= q < w and 0 <= r < h:
            yield q, r


def hex_dist(a, b):
    """近似六边形距离（max 范数），仅供"最近格"排序用。"""
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))

# ================================================================ 低层 CAULEB
def cauleb_enc(v, width=None):
    """CA 大端 7bit 分组 CAULEB128；width 给定则 0x80 补齐到指定字节数。"""
    parts = []
    x = v
    while True:
        parts.append(x & 0x7F)
        x >>= 7
        if not x:
            break
    parts.reverse()
    if width is not None:
        while len(parts) < width:
            parts.insert(0, 0)
        if len(parts) > width:
            raise ValueError(f"cauleb {v} 无法用 {width} 字节编码")
    return bytes(p | (0x80 if i < len(parts) - 1 else 0) for i, p in enumerate(parts))


def cauleb_dec(b, p):
    v = 0
    n = 0
    while True:
        c = b[p + n]
        n += 1
        v = (v << 7) | (c & 0x7F)
        if not (c & 0x80):
            return v, n


# ================================================================ 节点模型
class VNode:
    """值节点：marker + 原始字节（自 marker 起整段）。"""
    __slots__ = ("marker", "value", "raw")

    def __init__(self, marker, value, raw):
        self.marker = marker
        self.value = value
        self.raw = raw

    def clone(self):
        return VNode(self.marker, self.value, self.raw)


class RNode:
    """record 节点。hdr_raw=头部原始字节（至 block_size CAULEB 前）；size_raw=block_size
    原始编码（编码风格）；groups=[(gsize_raw_or_None, kids)]；ngroups_raw=0x40 记录的
    组数原始编码（非 0x40 记录为 None）。"""
    __slots__ = ("flags", "name", "version", "hdr_raw", "size_raw", "groups",
                 "ngroups_raw")

    def __init__(self, flags, name, version, hdr_raw, size_raw, groups,
                 ngroups_raw=None):
        self.flags = flags
        self.name = name
        self.version = version
        self.hdr_raw = hdr_raw
        self.size_raw = size_raw
        self.groups = groups
        self.ngroups_raw = ngroups_raw

    def kids(self):
        return [c for g in self.groups for c in g[1]]

    def clone(self):
        return RNode(self.flags, self.name, self.version, self.hdr_raw,
                     self.size_raw,
                     [[g[0], [c.clone() for c in g[1]]] for g in self.groups],
                     self.ngroups_raw)


class EsfDoc:
    def __init__(self):
        self.header_raw = b""    # sig+unknown+creation（12B）
        self.root = None
        self.names_raw = b""     # 名字表整段
        self.u16tab_raw = b""    # utf16 表整段
        self.u8tab_raw = b""     # utf8 表整段（含 u32 计数）
        self.utf8_by_idx = {}


ARRAY_FIXED = {0x41: 1, 0x42: 1, 0x43: 2, 0x44: 4, 0x45: 8, 0x46: 1, 0x47: 2,
               0x48: 4, 0x49: 8, 0x4A: 4, 0x4B: 8, 0x4C: 8, 0x4D: 12, 0x50: 2,
               0x56: 1, 0x57: 2, 0x58: 3, 0x5A: 1, 0x5B: 2, 0x5C: 3}
SCALAR_SZ = {0x01: 1, 0x02: 1, 0x03: 2, 0x04: 4, 0x05: 8, 0x06: 1, 0x07: 2,
             0x08: 4, 0x09: 8, 0x0A: 4, 0x0B: 8, 0x0C: 8, 0x0D: 12, 0x0E: 4,
             0x0F: 4, 0x10: 2, 0x12: 0, 0x13: 0, 0x14: 0, 0x15: 0, 0x16: 1,
             0x17: 2, 0x18: 3, 0x19: 0, 0x1A: 1, 0x1B: 2, 0x1C: 3, 0x1D: 0,
             0x21: 4, 0x23: 1, 0x24: 2, 0x25: 4}


def _decode_scalar(m, raw):
    b = raw[1:]
    if m == 0x01:
        return bool(b[0])
    if m in (0x02, 0x1A):
        return struct.unpack("<b", b)[0]
    if m in (0x03, 0x1B):
        return struct.unpack("<h", b)[0]
    if m in (0x04,):
        return struct.unpack("<i", b)[0]
    if m in (0x05,):
        return struct.unpack("<q", b)[0]
    if m == 0x06:
        return b[0]
    if m in (0x07, 0x10, 0x17, 0x24):
        return struct.unpack("<H", b)[0]
    if m in (0x08, 0x0E, 0x0F, 0x21, 0x25):
        return struct.unpack("<I", b)[0]
    if m == 0x09:
        return struct.unpack("<Q", b)[0]
    if m == 0x0A:
        return struct.unpack("<f", b)[0]
    if m == 0x0B:
        return struct.unpack("<d", b)[0]
    if m == 0x0C:
        return struct.unpack("<ff", b)
    if m == 0x0D:
        return struct.unpack("<fff", b)
    if m in (0x16, 0x23):
        return b[0]
    if m == 0x18:
        return (b[0] << 16) | (b[1] << 8) | b[2]
    if m == 0x12:
        return True
    if m == 0x13:
        return False
    if m == 0x14:
        return 0
    if m == 0x15:
        return 1
    if m == 0x19:
        return 0
    if m == 0x1D:
        return 0.0
    raise ValueError(f"bad scalar marker 0x{m:02x}")


def parse_esf(data):
    """解析 CAAB map_data.esf → EsfDoc。三重 EOF 断言：节点树止于 names_offset；
    utf8 表后无尾随字节；总消费 == 文件长度。"""
    if data[:4] != b"\xca\xab\x00\x00":
        raise ValueError("not CAAB")
    doc = EsfDoc()
    doc.header_raw = data[:12]
    names_off = struct.unpack_from("<I", data, 12)[0]
    names = []

    # 名字表（record 头引用）
    p = names_off
    nn = struct.unpack_from("<H", data, p)[0]
    p += 2
    for _ in range(nn):
        ln = struct.unpack_from("<H", data, p)[0]
        p += 2
        names.append(data[p:p + ln].decode("ascii"))
        p += ln
    names_end = p
    doc.names_raw = data[names_off:names_end]

    n16 = struct.unpack_from("<I", data, p)[0]
    p += 4
    for _ in range(n16):
        ln = struct.unpack_from("<H", data, p)[0]
        p += 2 + 2 * ln + 4
    u16_end = p
    doc.u16tab_raw = data[names_end:u16_end]

    n8 = struct.unpack_from("<I", data, p)[0]
    p += 4
    for _ in range(n8):
        ln = struct.unpack_from("<H", data, p)[0]
        p += 2
        s = data[p:p + ln].decode("utf-8", "replace")
        p += ln
        idx = struct.unpack_from("<I", data, p)[0]
        p += 4
        doc.utf8_by_idx[idx] = s
    doc.u8tab_raw = data[u16_end:]
    if p != len(data):
        raise ValueError(f"EOF mismatch: parsed {p:#x} != file {len(data):#x}")

    end, root = _read_impl(data, 16, True, names, doc)
    if end != names_off:
        raise ValueError(f"node tree end {end:#x} != names_offset {names_off:#x}")
    doc.root = root
    return doc


def _read_impl(data, p, is_root, names, doc):
    """read_node 的正式实现（返回 (next_offset, node)）。"""
    m = data[p]
    if m & 0x80:
        h = p + 1
        if is_root or (m & 0x20):
            ni = struct.unpack_from("<H", data, h)[0]
            ver = data[h + 2]
            hdr_end = h + 3
        else:
            ver = (m & 0x1E) >> 1
            ni = ((m & 1) << 8) | data[h]
            hdr_end = h + 1
        hdr_raw = data[p:hdr_end]
        v, n = cauleb_dec(data, hdr_end)
        size_raw = data[hdr_end:hdr_end + n]
        q = hdr_end + n
        if m & 0x40:
            # block_size 只覆盖各组 blob（不含组数字段）：end 在读完 ngroups 之后才算
            nv, n2 = cauleb_dec(data, q)
            ngroups_raw = data[q:q + n2]
            q += n2
            end = q + v
            groups = []
            for _ in range(nv):
                gv, gn = cauleb_dec(data, q)
                graw = data[q:q + gn]
                q += gn
                gend = q + gv
                kids = []
                while q < gend:
                    q, k = _read_impl(data, q, False, names, doc)
                    kids.append(k)
                if q != gend:
                    raise ValueError(f"group end {q:#x}!={gend:#x} rec={names[ni]}")
                groups.append([graw, kids])
            if q != end:
                raise ValueError(f"block end {q:#x}!={end:#x} rec={names[ni]}")
            return end, RNode(m & 0xE0, names[ni], ver, hdr_raw, size_raw,
                              groups, ngroups_raw)
        end = q + v
        kids = []
        while q < end:
            q, k = _read_impl(data, q, False, names, doc)
            kids.append(k)
        if q != end:
            raise ValueError(f"block end {q:#x}!={end:#x} rec={names[ni]}")
        return end, RNode(m & 0xE0, names[ni], ver, hdr_raw, size_raw,
                          [[None, kids]], None)

    start = p
    if m == 0x46:
        v, n = cauleb_dec(data, p + 1)
        total = p + 1 + n + v
        return total, VNode(m, data[p + 1 + n:total], data[p:total])
    if m in ARRAY_FIXED or m in (0x4E, 0x4F):
        # 关键：数组 CAULEB 是**字节长度**（与 esf.py/rpfm 一致），不是元素个数
        v, n = cauleb_dec(data, p + 1)
        total = p + 1 + n + v
        raw = data[p:total]
        payload = data[p + 1 + n:total]
        esz = 4 if m in (0x4E, 0x4F) else ARRAY_FIXED.get(m, 1)
        if esz == 1:
            val = list(payload)
        elif m == 0x4C:
            val = [struct.unpack_from("<ff", payload, i) for i in range(0, len(payload), 8)]
        elif m == 0x4D:
            val = [struct.unpack_from("<fff", payload, i) for i in range(0, len(payload), 12)]
        else:
            fmt = {2: "<H", 3: None, 4: "<I", 8: "<Q"}.get(esz)
            if esz == 3:  # 24BE 优化数组
                val = [(payload[i] << 16) | (payload[i + 1] << 8) | payload[i + 2]
                       for i in range(0, len(payload), 3)]
            else:
                val = [struct.unpack_from(fmt, payload, i)[0]
                       for i in range(0, len(payload), esz)]
        return total, VNode(m, val, raw)
    sz = SCALAR_SZ.get(m)
    if sz is None:
        raise ValueError(f"unsupported marker 0x{m:02x} @{p:#x}")
    total = p + 1 + sz
    raw = data[p:total]
    val = _decode_scalar(m, raw)
    if m == 0x0F:
        val = doc.utf8_by_idx.get(struct.unpack_from("<I", raw, 1)[0])
    return total, VNode(m, val, raw)


def write_esf(doc):
    """EsfDoc → bytes。enc_size：原值原样；变值沿用原字节数（放不下退最短）。"""
    def enc_size(raw_style, value):
        if raw_style and len(raw_style) and cauleb_dec(raw_style, 0)[0] == value:
            return raw_style
        if raw_style:
            try:
                return cauleb_enc(value, len(raw_style))
            except ValueError:
                pass
        return cauleb_enc(value)

    def emit_into(buf, n):
        if isinstance(n, VNode):
            buf.extend(n.raw)
            return
        if n.flags & 0x40:
            # 物理布局：header | block_size(=组 blob 长度) | ngroups | 组 blob
            gblob = bytearray()
            for graw, kids in n.groups:
                gb = bytearray()
                for c in kids:
                    emit_into(gb, c)
                gblob.extend(enc_size(graw, len(gb)))
                gblob.extend(gb)
            ngr_raw = n.ngroups_raw if n.ngroups_raw else b""
            buf.extend(n.hdr_raw)
            buf.extend(enc_size(n.size_raw, len(gblob)))
            buf.extend(enc_size(ngr_raw, len(n.groups)))
            buf.extend(gblob)
        else:
            body = bytearray()
            for c in n.groups[0][1]:
                emit_into(body, c)
            buf.extend(n.hdr_raw)
            buf.extend(enc_size(n.size_raw, len(body)))
            buf.extend(body)

    out = bytearray()
    emit_into(out, doc.root)
    nodes = bytes(out)
    return doc.header_raw + struct.pack("<I", 16 + len(nodes)) + nodes \
        + doc.names_raw + doc.u16tab_raw + doc.u8tab_raw


# ================================================================ 构造辅助
def add_utf8_string(doc, s):
    for idx, v in doc.utf8_by_idx.items():
        if v == s:
            return idx
    idx = len(doc.utf8_by_idx)
    b = s.encode("utf-8")
    n = struct.unpack_from("<I", doc.u8tab_raw, 0)[0]
    doc.u8tab_raw = (struct.pack("<I", n + 1) + doc.u8tab_raw[4:]
                     + struct.pack("<H", len(b)) + b + struct.pack("<I", idx))
    doc.utf8_by_idx[idx] = s
    return idx


def make_ascii(doc, s):
    idx = add_utf8_string(doc, s)
    return VNode(0x0F, s, b"\x0f" + struct.pack("<I", idx))


def make_u16(v):
    return VNode(0x07, v, b"\x07" + struct.pack("<H", v))


def make_u8(v):
    return VNode(0x06, v, b"\x06" + bytes([v & 0xFF]))


def make_bool(v):
    return VNode(0x12 if v else 0x13, bool(v), b"\x12" if v else b"\x13")


def make_i32_0():
    return VNode(0x19, 0, b"\x19")


def make_coord2d(x, y):
    return VNode(0x0C, (x, y), b"\x0c" + struct.pack("<ff", x, y))


def make_u16array(vals):
    payload = b"".join(struct.pack("<H", v) for v in vals)
    return VNode(0x47, list(vals), b"\x47" + cauleb_enc(len(payload)) + payload)


def make_u32_count(v):
    if v == 0:
        return VNode(0x14, 0, b"\x14")
    if v <= 0xFF:
        return VNode(0x16, v, b"\x16" + bytes([v]))
    if v <= 0xFFFF:
        return VNode(0x17, v, b"\x17" + struct.pack("<H", v))
    return VNode(0x08, v, b"\x08" + struct.pack("<I", v))


def set_scalar(node, v):
    """按原 marker 重编码标量（保持编码种类不变）。"""
    m = node.marker
    if m in (0x07, 0x10):
        node.raw = bytes([m]) + struct.pack("<H", v)
    elif m in (0x06, 0x16, 0x23):
        if not 0 <= v <= 0xFF:
            raise ValueError(f"u8 overflow {v}")
        node.raw = bytes([m]) + bytes([v])
    elif m == 0x17:
        if v > 0xFFFF:      # a region with more than 65535 cells (the eastern seas): the same u32 in its full-width encoding
            node.marker = 0x08
            node.raw = b"\x08" + struct.pack("<I", v)
            node.value = v
            return
        if not 0 <= v:
            raise ValueError(f"u32_16 overflow {v}")
        node.raw = bytes([m]) + struct.pack("<H", v)
    elif m in (0x08, 0x21, 0x25):
        node.raw = bytes([m]) + struct.pack("<I", v)
    elif m == 0x18:  # U32_24BE
        if not 0 <= v <= 0xFFFFFF:
            raise ValueError(f"u32_24 overflow {v}")
        node.raw = bytes([m]) + bytes(((v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF))
    elif m == 0x0C:
        node.raw = bytes([m]) + struct.pack("<ff", v[0], v[1])
    else:
        raise ValueError(f"set_scalar: marker 0x{m:02x} 不支持")
    node.value = v


def rebuild_record(template, groups_of_kids, nested=None):
    """以 template 头部风格重建 record。nested=None 时自动按 template.flags；
    显式 True/False 可覆盖（用于构造空组嵌套记录）。"""
    nested = (template.flags & 0x40) if nested is None else nested
    if nested:
        return RNode(template.flags | (0x40 if not template.flags & 0x40 else 0),
                     template.name, template.version, template.hdr_raw,
                     template.size_raw,
                     [[cauleb_enc(0), kids] for kids in groups_of_kids],
                     cauleb_enc(0))
    return RNode(template.flags & ~0x40, template.name, template.version,
                 template.hdr_raw, template.size_raw,
                 [[None, kids] for kids in groups_of_kids], None)


def empty_record_like(template):
    """克隆 template 的头部但清空全部组（用于清空 CONNECTIVITY / 端口块）。"""
    return RNode(template.flags, template.name, template.version, template.hdr_raw,
                 template.size_raw, [], cauleb_enc(0) if template.flags & 0x40 else None)


# ================================================================ map 模型
class MapDataModel:
    def __init__(self, doc):
        self.doc = doc
        self.rd = self._find(doc.root, "REGIONS_DATA")
        self.block = self._find(self.rd, "REGIONS_BLOCK")
        self.grid_node = self._find_path(
            doc.root, ("REGIONS_DATA", "theatres", "CAMPAIGN_THEATRE", "HEX_MAP_DATA"))
        gk = self.grid_node.kids()
        self.w, self.h = gk[0].value, gk[1].value
        self.grid = bytearray(gk[2].value)
        if len(self.grid) != self.w * self.h * 7:
            raise ValueError("grid size mismatch")
        self.colors = self.rd.kids()[9]   # U32Array（位置对齐 REGIONS_BLOCK）
        self.theatre = self._find_path(
            doc.root, ("THEATRES_AND_REGIONS_FOR_UI", "THEATRE"))
        self.region_keys = self._find(self.theatre, "REGION_KEYS")

    @staticmethod
    def _find(node, name):
        for g in node.groups:
            for c in g[1]:
                if isinstance(c, RNode) and c.name == name:
                    return c
        raise KeyError(name)

    @classmethod
    def _find_path(cls, node, path):
        cur = node
        for seg in path:
            cur = cls._find(cur, seg)
        return cur

    def region_records(self):
        return [g[1][0] for g in self.block.groups]

    def keys(self):
        return [r.kids()[0].value for r in self.region_records()]

    def land_prefix(self):
        """陆前缀长度 = 第一条非 att_reg_ 键的位置（原版 187）。"""
        for i, k in enumerate(self.keys()):
            if not k.startswith("att_reg_"):
                return i
        return len(self.keys())

    def all_grid_counts(self):
        c = collections.Counter()
        for off in range(0, len(self.grid), 7):
            c[REG(self.grid, off // 7)] += 1
        return c


# ================================================================ 字段图
def region_fieldmap(rec):
    kids = rec.kids()
    out = [(0, "key", "0x0F ascii", kids[0].value),
           (1, "is_sea", "0x06 u8", kids[1].value),
           (2, "world_bbox_tl", "0x0C Coord2d", tuple(kids[2].value)),
           (3, "world_bbox_br", "0x0C Coord2d", tuple(kids[3].value))]
    for i, nm in enumerate(("min_cell_x", "min_cell_y", "max_cell_x", "max_cell_y")):
        out.append((4 + i, nm, "0x07 u16", kids[4 + i].value))
    out.append((8, "cell_count", "u32 opt", kids[8].value))
    for bi, nm in enumerate(CONNECTIVITY_NAMES):
        pairs = [tuple(c.value for c in g[1]) for g in kids[9 + bi].groups]
        out.append((9 + bi, nm, "0xC0 rec[(u16,u16)]", pairs))
    areas = []
    for g in kids[14].groups:
        a = g[1][0].kids()
        areas.append({
            "type": a[0].value, "world": [tuple(a[1].value), tuple(a[2].value)],
            "id": a[3].value, "cell_bbox": [a[i].value for i in range(4, 8)],
            "u16arr_a_len": len(a[8].value), "u16arr_b_len": len(a[9].value),
            "rep_cell": (a[10].value, a[11].value), "count": a[12].value})
    out.append((14, "REGION_AREAS", f"0xC0 rec[REGION_AREA_DATA v2 x{len(areas)}]", areas))
    has_town = kids[15].value is True
    out.append((15, "has_town", "0x12/0x13 bool", has_town))
    if has_town:
        sk = kids[16].kids()
        lp = sk[0].kids()
        setbits = sum(bin(x).count("1") for x in lp[5].value)
        slots = []
        for g in sk[1].groups:
            # SLOT_POSITIONS_BLOCK 可含 1..7 组 (x,y)；主锚点取第一组
            slots.append({"pos": tuple(c.value for c in g[1][0].kids()[:2]),
                          "n_positions": len(g[1][0].groups),
                          "area_hexes": len(g[1][1].groups)})
        out.append((16, "SETTLEMENT_INFO", "rec", {
            "logical_bbox": [lp[i].value for i in range(4)], "stride": lp[4].value,
            "bits_bytes": len(lp[5].value), "set_bits": setbits, "slots": slots,
            "port_pos": [tuple(c.value for c in g[1]) for g in sk[2].groups],
            "port_area_groups": len(sk[3].groups)}))
        base = 17
    else:
        base = 16
    out += [(base, "i32_0", "0x19", kids[base].value),
            (base + 1, "sea_link_idx", "0x07 u16 (0xFFFF=无)", kids[base + 1].value),
            (base + 2, "anchor_x", "0x07 u16", kids[base + 2].value),
            (base + 3, "anchor_y", "0x07 u16", kids[base + 3].value)]
    return out


def fit_world_transform(md):
    pts = {("x", 0): [], ("x", 1): [], ("y", 0): [], ("y", 1): []}
    for r in md.region_records():
        k = r.kids()
        if k[8].value == 0:
            continue
        pts[("x", 0)].append((k[4].value, k[2].value[0]))
        pts[("x", 1)].append((k[6].value, k[3].value[0]))
        pts[("y", 0)].append((k[5].value, k[2].value[1]))
        pts[("y", 1)].append((k[7].value, k[3].value[1]))

    def ls(pairs):
        n = len(pairs)
        sx = sum(a for a, _ in pairs)
        sy = sum(b for _, b in pairs)
        sxx = sum(a * a for a, _ in pairs)
        sxy = sum(a * b for a, b in pairs)
        a = (n * sxy - sx * sy) / (n * sxx - sx * sx)
        b = (sy - a * sx) / n
        return a, b, max(abs(a * c + b - d) for c, d in pairs)

    return {k: ls(v) for k, v in pts.items()}


def world_bbox(fit, x0, y0, x1, y1):
    (ax, bx, _), (ax1, bx1, _) = fit[("x", 0)], fit[("x", 1)]
    (ay, by, _), (ay1, by1, _) = fit[("y", 0)], fit[("y", 1)]
    return ((ax * x0 + bx, ay * y0 + by), (ax1 * x1 + bx1, ay1 * y1 + by1))


def build_model_json(md, csv_rows=None):
    recs = md.region_records()
    counts = md.all_grid_counts()
    regions = []
    for i, r in enumerate(recs):
        e = {"index": i, "key": recs[i].kids()[0].value}
        for idx, name, typ, val in region_fieldmap(r):
            e[name] = list(val) if isinstance(val, tuple) else val
        e["grid_painted_cells"] = counts.get(i, 0)
        e["area_count_sum"] = sum(a["count"] for a in e["REGION_AREAS"])
        regions.append(e)
    rk = [g[1][0].value for g in md.region_keys.groups]
    model = {
        "file_format": "CAAB ESF (map_data.esf)",
        "grid": {"w": md.w, "h": md.h, "bytes_per_cell": 7, "total": len(md.grid)},
        "region_count": len(recs), "land_prefix": md.land_prefix(),
        "sea_count": len(recs) - md.land_prefix(),
        "has_town_count": sum(1 for r in recs if r.kids()[15].value is True),
        "region_keys_count": len(rk), "region_keys_sorted": rk == sorted(rk),
        "palette_entries": len(md.colors.value),
        "palette_distinct": len(set(md.colors.value)),
        "regions": regions,
    }
    if csv_rows is not None:
        xref = {"csv_rows": len(csv_rows), "slot0_match": 0, "slot0_offby1": 0,
                "slot0_far": 0, "slot_hexes_eq_main_area": 0, "csv_only": 0}
        by_key = {e["key"]: e for e in regions}
        for key, row in csv_rows.items():
            e = by_key.get(key)
            if e is None or not e.get("has_town"):
                xref["csv_only"] += 1
                continue
            sx, sy = e["SETTLEMENT_INFO"]["slots"][0]["pos"]
            d = max(abs(sx - float(row["col"])), abs(sy - float(row["row"])))
            if d <= 0.51:
                xref["slot0_match"] += 1
            elif d <= 1.51:
                xref["slot0_offby1"] += 1
            else:
                xref["slot0_far"] += 1
            if int(row["slot_hexes"]) == e["SETTLEMENT_INFO"]["slots"][0]["area_hexes"]:
                xref["slot_hexes_eq_main_area"] += 1
        model["s0_csv_crossref"] = xref
    return model


# ================================================================ add_region
def collect_free_cells(md, seed, n, terra_idx):
    W, H, g = md.w, md.h, md.grid
    sx, sy = seed
    if not (0 <= sx < W and 0 <= sy < H):
        raise ValueError(f"seed {seed} 出界")
    if REG(g, sy * W + sx) != terra_idx:
        raise ValueError(f"seed {seed} 不在 terra_incognita 上 (byte0={REG(g, sy*W+sx)})")
    q = deque([(sx, sy)])
    seen = {(sx, sy)}
    out = []
    while q and len(out) < n:
        x, y = q.popleft()
        out.append((x, y))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < W and 0 <= ny < H and (nx, ny) not in seen \
                    and REG(g, ny * W + nx) == terra_idx:
                seen.add((nx, ny))
                q.append((nx, ny))
    if len(out) < n:
        raise ValueError(f"可用 terra 格不足: {len(out)} < {n}")
    return out[:n]


# ---------------------------------------------------------------- map.hex 读取
class HexMapInfo:
    """map.hex 只读包装（s0/tools/maphex.py，懒加载）。提供涂色格集合与
    region/passable/slot/sprawl 逐格查询（坐标体系与 map_data 网格一致）。"""

    def __init__(self, path):
        sys.path.insert(0, os.path.join(ROOT, "s0", "tools"))
        try:
            import maphex
        except ImportError as e:
            raise ImportError("需要 s0/tools/maphex.py（--hex-map）") from e
        self.path = path
        self.mh = maphex.MapHex(path)
        self.w, self.h = self.mh.width, self.mh.height
        self.regions = list(self.mh.regions)
        n = self.w * self.h
        self._region = [0] * n
        self._passable = [False] * n
        self._slot = [-1] * n
        self._sprawl = [False] * n
        self._sea = [False] * n
        for i in range(n):
            d = self.mh.decode(i)
            self._region[i] = d["region"]
            self._passable[i] = d["passable"]
            self._slot[i] = d["slot"]
            self._sprawl[i] = d["sprawl"]
            self._sea[i] = d["sea"]

    def region_index(self, key):
        return self.regions.index(key) if key in self.regions else None

    def cells_of_region(self, key):
        ri = self.region_index(key)
        if ri is None:
            raise ValueError(f"map.hex 无区域键 {key}")
        return [(i % self.w, i // self.w) for i in range(self.w * self.h)
                if self._region[i] == ri]

    def passable(self, x, y):
        return self._passable[y * self.w + x]

    def slot(self, x, y):
        return self._slot[y * self.w + x]

    def sprawl(self, x, y):
        return self._sprawl[y * self.w + x]

    def sea(self, x, y):
        return self._sea[y * self.w + x]


# ---------------------------------------------------------------- 邻接实算
def collect_painted_cells(md, wanted):
    """一次全网格扫描，收集 byte0 ∈ wanted 的格列表 → {idx: [(x,y)...]}。"""
    W, g = md.w, md.grid
    out = {i: [] for i in wanted}
    for off in range(0, len(g), 7):
        v = REG(g, off // 7)
        if v in out:
            c = off // 7
            out[v].append((c % W, c // W))
    return out


def region_border_stats(md, idx, cells_idx, pass_fn=None):
    """6 邻环扫描区域 idx 的格 → {j: [sides, cells_i, pp_edges, cells_i_pp]}。
    sides=共享边数；cells_i=与 j 接壤的本区格数（NONTRAVERSABLE 权重公式，
    原版 194/194+92/92 精确）；pp_edges=双方可通行邻边数；cells_i_pp=与 j 存在
    ≥1 条可通行邻边的本区可通行格数（TRAVERSABLE 权重公式，659/780 精确）。"""
    W, H, g = md.w, md.h, md.grid
    stats = {}
    for (x, y) in cells_idx:
        p_i = pass_fn(x, y) if pass_fn else None
        js_hit = set()
        for q, r in hex_neighbours(x, y, W, H):
            j = REG(g, r * W + q)
            if j == idx:
                continue
            st = stats.get(j)
            if st is None:
                st = stats[j] = [0, 0, 0, 0]
            st[0] += 1
            if p_i and pass_fn(q, r):
                st[2] += 1
                js_hit.add(j)
        for j in js_hit:
            stats[j][3] += 1
        seen = set()
        for q, r in hex_neighbours(x, y, W, H):
            j = REG(g, r * W + q)
            if j != idx and j not in seen:
                seen.add(j)
                stats[j][1] += 1
    return stats


def classify_block(my_sea, nb_sea, pp_edges, nb_is_terra, port_sea=None,
                   nb_idx=None, pass_known=True):
    """→ (block_idx, traversable)。SAME/OTHER 按双方 ESF is_sea 位；
    陆-陆 TRAVERSABLE=存在可通行邻边（无通行数据时：terra→不可通行，其余→可通行）；
    陆-海 TRAVERSABLE=该海即港口所在海。"""
    same = (my_sea == nb_sea)
    if same:
        if pass_known:
            trav = pp_edges > 0
        else:
            trav = not nb_is_terra
    else:
        trav = (port_sea is not None and nb_idx == port_sea)
    if same:
        return (0 if trav else 1), trav
    return (2 if trav else 3), trav


def pair_group(x, y):
    """(u16,u16) 连通性/坐标对组（组 blob=6 字节）。"""
    return [cauleb_enc(6), [make_u16(x), make_u16(y)]]


def build_connectivity_blocks(tpl_blocks, entries_by_block):
    """按模板块头重建 5 个连通性记录。entries_by_block[bi]=[(j,w)...]"""
    out = []
    for bi in range(5):
        rec = empty_record_like(tpl_blocks[bi])
        for (j, w) in entries_by_block.get(bi, []):
            rec.groups.append(pair_group(j, w))
        out.append(rec)
    return out


# ---------------------------------------------------------------- SETTLEMENT 实算
def synth_sprawl_ball(town, painted, radius=4):
    """合成 TownSprawl 足迹：首都格起 6 邻域 BFS 球（半径 4 ≈ 61 格，与原版
    最小 logical 位图 58~66 格同量级），限定在本区涂色格内。"""
    painted = set(painted)
    frontier = {town}
    seen = {town}
    for _ in range(radius):
        nxt = set()
        for (x, y) in frontier:
            for q, r in hex_neighbours(x, y, 1 << 16, 1 << 16):
                c = (q, r)
                if c in painted and c not in seen:
                    seen.add(c)
                    nxt.add(c)
        frontier = nxt
    return sorted(seen)


def build_settlement_info(md, tpl_si, town, painted, hexinfo=None, port=None,
                          slot_override=None):
    """实算 SETTLEMENT_INFO。slot_override={[层值]: [(x,y)...]} 显式槽位表
    （hexinfo 提供时自动从 TownSlots 层推导：0=主城、1=港、2..N=次级聚落）。
    返回 (si_record, summary_dict)。"""
    painted = sorted(painted)
    sk = tpl_si.kids()
    lp_t, sab_t, pp_t, pa_t = sk[0], sk[1], sk[2], sk[3]

    # ---- 槽位表
    if slot_override is not None:
        slots = dict(slot_override)
    elif hexinfo is not None:
        slots = {}
        for c in painted:
            v = hexinfo.slot(*c)
            if v >= 0 and v != 1:      # 1=港口，不占 SLOT_ARRAY
                slots.setdefault(v, []).append(c)
    else:
        slots = {}
    if 0 not in slots:
        slots[0] = [tuple(town)]       # slot0 语义：主城=首都格
    slot_vals = sorted(slots)

    # ---- sprawl / 位图
    if hexinfo is not None:
        sprawl = [c for c in painted if hexinfo.sprawl(*c)]
    else:
        sprawl = []
    if not sprawl:
        sprawl = synth_sprawl_ball(tuple(town), painted)
    bitmap = set(sprawl)
    if port:
        bitmap.add(tuple(port["pos"]))
        bitmap.update(port["area"])
    if hexinfo is not None:
        # 水线 sprawl：与本区足迹 6 邻接、sprawl=1 且属海区的外区格并入位图
        # （原版实证：60 个临水城镇共 224 格此类格，全部邻接本区足迹、全部
        #  sprawl=1、全部落在海区——CA 位图含港口水线外溢一格）
        pset = set(painted)
        outer = set()
        for (x, y) in list(bitmap):
            for q, r in hex_neighbours(x, y, md.w, md.h):
                c = (q, r)
                if c in pset or c in bitmap or not hexinfo.sea(q, r):
                    continue
                if hexinfo.sprawl(q, r):
                    outer.add(c)
        bitmap |= outer
    xs = [c[0] for c in bitmap]
    ys = [c[1] for c in bitmap]
    bx0, by0, bx1, by1 = min(xs), min(ys), max(xs), max(ys)
    w_ = bx1 - bx0 + 1
    h_ = by1 - by0 + 1
    bits = bytearray((w_ * h_ + 7) // 8)
    for (x, y) in bitmap:
        p = (y - by0) * w_ + (x - bx0)
        bits[p >> 3] |= 1 << (p & 7)
    logical = rebuild_record(lp_t, [[
        make_u16(bx0), make_u16(by0), make_u16(bx1), make_u16(by1),
        make_u32_count(w_),
        VNode(0x46, list(bits), b"\x46" + cauleb_enc(len(bits)) + bytes(bits))]])

    # ---- SLOT_ARRAY_BLOCK
    pos_hdr = sab_t.groups[0][1][0]
    area_hdr = sab_t.groups[0][1][1]
    sab_groups = []
    for v in slot_vals:
        area = sorted(slots[v])
        positions = [tuple(town)] if v == 0 else [area[0]]
        pos_rec = rebuild_record(pos_hdr, [[make_u16(x), make_u16(y)]
                                           for (x, y) in positions])
        area_rec = rebuild_record(area_hdr, [[make_u16(x), make_u16(y)]
                                             for (x, y) in area])
        sab_groups.append([pos_rec, area_rec])
    sab = rebuild_record(sab_t, sab_groups)

    # ---- PORT 块
    if port:
        pp = rebuild_record(pp_t, [[make_u16(port["pos"][0]),
                                    make_u16(port["pos"][1])]])
        pa = rebuild_record(pa_t, [[make_u16(x), make_u16(y)]
                                   for (x, y) in sorted(port["area"])])
    else:
        pp = empty_record_like(pp_t)
        pa = empty_record_like(pa_t)

    si = rebuild_record(tpl_si, [[logical, sab, pp, pa]])
    summ = {"logical_bbox": [bx0, by0, bx1, by1], "logical_set": len(bitmap),
            "sprawl": len(sprawl), "sprawl_source": ("map.hex" if hexinfo is not None
                                                     and any(hexinfo.sprawl(*c) for c in painted)
                                                     else "synth-ball"),
            "slot_values": slot_vals,
            "slot_areas": {v: len(slots[v]) for v in slot_vals},
            "port": None if not port else {
                "pos": list(port["pos"]), "area": len(port["area"]),
                "sea_link": port["sea_idx"], "anchor": list(port["anchor"])}}
    return si, summ


def compute_port(md, painted, town, donor_rec, hexinfo=None, new_idx=None):
    """港口克隆锚定：donor（原版港区）形状平移到新区最近海邻涂色格；滤除
    （非本区 ∧ 非所选海区）的格。返回 port dict 或 None（新区不临海时）。
    注：调用时网格已完成海区 +1 remap，但 recs 仍是旧列表 → j 需经 _old 折算。"""
    recs = md.region_records()

    def _old(j):
        return j - 1 if (new_idx is not None and j > new_idx) else j

    dsk = donor_rec.kids()[16].kids()
    dpos = tuple(c.value for c in dsk[2].groups[0][1])
    darea = [tuple(c.value for c in g[1]) for g in dsk[3].groups]
    if not darea:
        raise ValueError("港口供体无 PORT_AREA 数据")

    painted = set(painted)
    coastal = {}
    for c in painted:
        for q, r in hex_neighbours(c[0], c[1], md.w, md.h):
            j = REG(md.grid, r * md.w + q)
            if j == 0xFF or j == new_idx or j > len(recs):
                continue
            is_sea = (hexinfo.sea(q, r) if hexinfo is not None
                      else recs[_old(j)].kids()[1].value == 1)
            if is_sea:
                coastal[c] = j
                break
    if not coastal:
        return None
    pos = min(coastal, key=lambda c: (hex_dist(c, town), c))
    sea_idx = coastal[pos]
    dx, dy = pos[0] - dpos[0], pos[1] - dpos[1]
    area = set()
    for (x, y) in darea:
        c = (x + dx, y + dy)
        if c in painted:
            area.add(c)
        elif 0 <= c[0] < md.w and 0 <= c[1] < md.h \
                and REG(md.grid, c[1] * md.w + c[0]) == sea_idx:
            area.add(c)
    area.add(pos)
    # 锚点：港区旁属于 sea_idx 的格
    anchor = None
    for (x, y) in sorted(area):
        for q, r in hex_neighbours(x, y, md.w, md.h):
            if REG(md.grid, r * md.w + q) == sea_idx:
                anchor = (q, r)
                break
        if anchor:
            break
    if anchor is None:
        raise ValueError("港区周围找不到所选海区的格作锚点")
    return {"pos": pos, "area": sorted(area), "sea_idx": sea_idx,
            "anchor": anchor, "donor": donor_rec.kids()[0].value}


def _shift_pair_group(group, dx, dy):
    vals = group[1]
    set_scalar(vals[0], vals[0].value + dx)
    set_scalar(vals[1], vals[1].value + dy)


def _shift_xy_block(rec, dx, dy):
    """把 (u16 x, u16 y) 组成的 0xC0 记录全部平移。"""
    for g in rec.groups:
        _shift_pair_group(g, dx, dy)


def sync_region_geometry(md, rec, fit=None):
    """按网格实况回写 REGION_DATA 的格数 [8] 与格 bbox [4..7] + 世界 bbox [2][3]。"""
    kids = rec.kids()
    idx = None
    # 找到该 record 的索引（REGIONS_BLOCK 内位置）
    for i, g in enumerate(md.block.groups):
        if g[1][0] is rec:
            idx = i
            break
    if idx is None:
        raise ValueError("record not in REGIONS_BLOCK")
    x0 = y0 = 1 << 30
    x1 = y1 = -1
    n = 0
    W = md.w
    for off in range(0, len(md.grid), 7):
        if REG(md.grid, off // 7) == idx:
            n += 1
            cell = off // 7
            x = cell % W
            y = cell // W
            if x < x0: x0 = x
            if y < y0: y0 = y
            if x > x1: x1 = x
            if y > y1: y1 = y
    # 格数（沿用原 marker 宽度；放不下则整节点换成新编码）
    try:
        set_scalar(kids[8], n)
    except ValueError:
        rec.groups[0][1][8] = make_u32_count(n)
    if n:
        for i, v in enumerate((x0, y0, x1, y1)):
            set_scalar(kids[4 + i], v)
        fit = fit or fit_world_transform(md)
        wtl, wbr = world_bbox(fit, x0, y0, x1, y1)
        set_scalar(kids[2], wtl)
        set_scalar(kids[3], wbr)
    return n


def add_region(md, key, seed=None, count=50, clone_key=None, slots=None,
               port=False, port_donor=None, color=None, add_region_keys=True,
               hexinfo=None, hex_region=None, verbose=True):
    """新增陆区（追加在陆前缀之后、海区之前）。v2：连通性/SETTLEMENT_INFO 实算
    （见模块 docstring）。涂色格来源二选一：seed+BFS（terra 上取 N 连通格）或
    hexinfo（map.hex 中 hex_region 的全部涂色格）。"""
    doc = md.doc
    recs = md.region_records()
    keys = md.keys()
    lp = md.land_prefix()
    new_idx = lp
    if key in keys:
        raise ValueError(f"区域已存在: {key}")
    if new_idx > 511:
        raise ValueError("地区号超过 511（网格 u16 的低 9 位）")

    clone_idx = keys.index(clone_key) if clone_key else \
        keys.index("att_reg_mediterraneus_orientalis_rhodes")
    tpl = recs[clone_idx].kids()
    if tpl[15].value is not True:
        raise ValueError("模板无 SETTLEMENT_INFO")
    if verbose:
        print(f"  模板[{clone_idx}] = {keys[clone_idx]} ({tpl[0].value}, "
              f"{tpl[8].value} 格)")

    terra_idx = keys.index("att_reg_terra_incognita")

    # ---- 涂色格来源 + 主城格
    if hexinfo is not None:
        cells = hexinfo.cells_of_region(hex_region or key)
        oob = [c for c in cells if c[0] >= md.w or c[1] >= md.h]
        if oob:
            raise ValueError(f"{len(oob)} 个涂色格超出 map_data 网格 {md.w}x{md.h}"
                             f"（首例 {oob[0]}；请先 widen 或改用窄图）")
        bad = [c for c in cells if REG(md.grid, c[1] * md.w + c[0]) != terra_idx]
        if bad:
            raise ValueError(f"{len(bad)} 个格当前不在 terra_incognita 上"
                             f"（首例 {bad[0]} byte0={REG(md.grid, bad[0][1]*md.w+bad[0][0])}）")
        # 主城格 = TownSlots 层 slot==0（slot0 语义）；无则首格
        town = next((c for c in cells if hexinfo.slot(*c) == 0), cells[0])
        if verbose:
            print(f"  map.hex 涂色 {len(cells)} 格（区域 '{hex_region or key}'），"
                  f"主城格（slot0）{town}")
    else:
        if seed is None:
            raise ValueError("无 --hex-map 时必须给 --seed col,row")
        cells = collect_free_cells(md, seed, count, terra_idx)
        town = cells[0]
    count = len(cells)
    xs = [c[0] for c in cells]
    ys = [c[1] for c in cells]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)

    fit = fit_world_transform(md)
    wtl, wbr = world_bbox(fit, x0, y0, x1, y1)

    # ---- 全局 remap（插入点 = lp，海区整体 +1）
    # 1) 网格（先涂色，邻接/港口实算依赖涂色后的网格）
    for ci in range(md.w * md.h):
        v = REG(md.grid, ci)
        if v >= lp:
            SETREG(md.grid, ci, v + 1)
    for (cx, cy) in cells:
        SETREG(md.grid, cy * md.w + cx, new_idx)
    grid_old = md.grid_node.groups[0][1][2]
    _, cn = cauleb_dec(grid_old.raw, 1)
    size_raw = grid_old.raw[1:1 + cn]     # 长度不变 → 原样复用（含 5 字节补齐）
    new_grid = VNode(0x46, bytes(md.grid), b"\x46" + size_raw + bytes(md.grid))
    md.grid_node.groups[0][1][2] = new_grid

    # ---- 港口（克隆供体形状，锚定最近海邻涂色格）
    # 注：自此网格已完成 remap（海 +1、新区=lp），而 recs/keys 仍是旧列表；
    # 凡用网格索引 j 查 recs/keys 一律经 _old 折算（存进 ESF 的值仍用新空间 j）。
    def _old(j):
        return j - 1 if j > new_idx else j

    pass_fn = (lambda x, y: hexinfo.passable(x, y)) if hexinfo is not None else None
    port_spec = None
    if port:
        if port_donor:
            donor = recs[keys.index(port_donor)]
        elif len(tpl[16].kids()[2].groups) > 0:
            donor = recs[clone_idx]
        else:
            donor = recs[keys.index("att_reg_aegyptus_alexandria")]
        port_spec = compute_port(md, cells, town, donor, hexinfo, new_idx=new_idx)
        if port_spec is None:
            raise ValueError("--port 但新区涂色格不临任何海区")
        if verbose:
            print(f"  港口：克隆 {port_spec['donor']} → pos {port_spec['pos']} "
                  f"{len(port_spec['area'])} 格，"
                  f"sea_link={keys[_old(port_spec['sea_idx'])]} "
              f"anchor {port_spec['anchor']}")

    # ---- 邻接实算：6 邻环邻居 + 块分类 + 权重 + 镜像
    nb_cells = collect_painted_cells(md, {new_idx})
    stats_new = region_border_stats(md, new_idx, nb_cells[new_idx], pass_fn)
    jcells = collect_painted_cells(md, set(stats_new.keys()))
    entries = {bi: [] for bi in range(5)}
    mirrors = {}
    for j, st in sorted(stats_new.items()):
        bi, trav = classify_block(
            0, recs[_old(j)].kids()[1].value, st[2],
            nb_is_terra=(_old(j) == terra_idx), port_sea=(
                port_spec["sea_idx"] if port_spec else None),
            nb_idx=j, pass_known=(pass_fn is not None))
        if bi == 2:   # 陆-海 TRAVERSABLE：权重=港区中与该海接壤的格数（近似）
            pset = [port_spec["pos"]] + list(port_spec["area"])
            w = sum(1 for (px, py) in pset
                    if any(REG(md.grid, r * md.w + q) == j
                           for q, r in hex_neighbours(px, py, md.w, md.h)))
        elif trav:
            w = st[3] if pass_fn is not None else st[1]
        else:
            w = st[1]
        entries[bi].append((j, w))
        st_j = region_border_stats(md, j, jcells[j], pass_fn).get(new_idx,
                                                                 [0, 0, 0, 0])
        w_j = st_j[3] if (trav and pass_fn is not None) else st_j[1]
        mirrors[j] = (bi, w_j)
    conn_recs = build_connectivity_blocks(tpl[9:14], entries)
    if verbose:
        for bi in range(5):
            if entries[bi]:
                print(f"  连通性 {CONNECTIVITY_NAMES[bi]}: "
                      + ", ".join(f"{keys[_old(j)]}={w}" for j, w in entries[bi]))

    # ---- SETTLEMENT_INFO 实算 + 槽位数调整（CAIME 语义：增=复制主槽、减=尾删；
    #      计算表已不含港口，--slots 即非港槽位数）
    si, si_summ = build_settlement_info(md, tpl[16], town, cells,
                                        hexinfo=hexinfo, port=port_spec)
    sab = si.groups[0][1][1]
    n_old = len(sab.groups)
    n_new = slots if slots is not None else n_old
    if n_new > n_old:
        main = sab.groups[0]
        for _ in range(n_new - n_old):
            sab.groups.append([main[0], [c.clone() for c in main[1]]])
    elif n_new < n_old:
        if n_old - n_new >= n_old:
            raise ValueError("要删的槽位超过现有数")
        del sab.groups[n_old - (n_old - n_new):]
    si_summ["slots_final"] = len(sab.groups)

    # ---- 组装 REGION_DATA
    tpl_area0 = tpl[14].groups[0][1][0].kids()
    area_kids = [make_u8(tpl_area0[0].value), make_coord2d(*wtl), make_coord2d(*wbr),
                 make_u16(0), make_u16(x0), make_u16(y0), make_u16(x1), make_u16(y1),
                 make_u16array([]), make_u16array([]), make_u16(town[0]),
                 make_u16(town[1]), make_u32_count(count)]
    one_area = rebuild_record(tpl[14].groups[0][1][0], [area_kids])
    if port_spec:
        tail = (make_i32_0(), make_u16(port_spec["sea_idx"]),
                make_u16(port_spec["anchor"][0]), make_u16(port_spec["anchor"][1]))
    else:
        tail = (make_i32_0(), make_u16(0xFFFF), make_u16(0), make_u16(0))
    region_kids = [
        make_ascii(doc, key), make_u8(0), make_coord2d(*wtl), make_coord2d(*wbr),
        make_u16(x0), make_u16(y0), make_u16(x1), make_u16(y1),
        make_u32_count(count),
    ] + conn_recs + [
        rebuild_record(tpl[14], [[one_area]]),
        make_bool(True), si,
    ] + list(tail)
    new_rec = rebuild_record(recs[clone_idx], [region_kids])

    # 1b) 供格区域（terra_incognita）格数/包围盒回写 + 逐格扣减所属面积块计数
    #     （Σ面积==[8] 不变量保持；溢出部分落到最大面积块）
    terra = recs[terra_idx]
    sync_region_geometry(md, terra, fit)
    tblocks = []
    for g in terra.kids()[14].groups:
        a = g[1][0].kids()
        bb = (a[4].value, a[5].value, a[6].value, a[7].value)
        tblocks.append([bb, (bb[2] - bb[0] + 1) * (bb[3] - bb[1] + 1), a[12]])
    big = max(tblocks, key=lambda b: b[1])
    dec = collections.Counter()
    for c in cells:
        cand = [b for b in tblocks
                if b[0][0] <= c[0] <= b[0][2] and b[0][1] <= c[1] <= b[0][3]]
        pick = min(cand, key=lambda b: b[1]) if cand else big
        dec[id(pick)] += 1
    for b in tblocks:
        n = dec.get(id(b), 0)
        if n <= 0:
            continue
        if b[2].value - n < 0:
            spill = n - b[2].value
            set_scalar(b[2], 0)
            # the rest goes to whichever blocks still have cells: with many new regions the largest box can run out first
            for o in sorted(tblocks, key=lambda t: -t[2].value):
                take = min(spill, o[2].value)
                if take:
                    set_scalar(o[2], o[2].value - take); spill -= take
                if not spill:
                    break
        else:
            set_scalar(b[2], b[2].value - n)

    # 2) 连通性邻区索引 remap + 追加新区镜像条目（对称性）
    for r in recs:
        k = r.kids()
        for bi in range(5):
            for g in k[9 + bi].groups:
                if g[1][0].value >= lp:
                    set_scalar(g[1][0], g[1][0].value + 1)
        base = 18 if k[15].value is True else 17
        sl = k[base]
        if sl.value != 0xFFFF and sl.value >= lp:
            set_scalar(sl, sl.value + 1)
    for j, (bi, w_j) in sorted(mirrors.items()):
        recs[_old(j)].kids()[9 + bi].groups.append(pair_group(new_idx, w_j))

    # 3) 调色板插入（位置对齐）
    vals = md.colors.value
    used = set(vals)
    if color is not None:
        cand = 0xFF000000 | int(color, 16)
        if cand in used:
            raise ValueError("调色板颜色重复")
    else:
        cand = 0xFF3CB371
        while cand in used:
            cand += 1
    vals.insert(lp, cand)
    payload = b"".join(struct.pack("<I", v) for v in vals)
    _, on = cauleb_dec(md.colors.raw, 1)
    style = md.colors.raw[1:1 + on]        # 沿用原字节数（值必须重编码！）
    try:
        sz = cauleb_enc(len(payload), len(style))
    except ValueError:
        sz = cauleb_enc(len(payload))
    md.colors.raw = b"\x48" + sz + payload
    md.colors.value = vals

    # 4) REGIONS_BLOCK 插入
    md.block.groups.insert(lp, [cauleb_enc(0), [new_rec]])

    # 5) REGION_KEYS 字典序插入
    if add_region_keys:
        (ax, bx, _), (ay, by, _) = fit[("x", 0)], fit[("y", 0)]
        wx = ax * town[0] + bx
        wy = ay * (town[1] + 0.5) + by
        pos = len(md.region_keys.groups)
        for i, g in enumerate(md.region_keys.groups):
            if g[1][0].value > key:
                pos = i
                break
        md.region_keys.groups.insert(
            pos, [cauleb_enc(0), [make_ascii(doc, key), make_coord2d(wx, wy)]])

    conn_summary = {CONNECTIVITY_NAMES[bi]: [[keys[_old(j)], w]
                                             for j, w in entries[bi]]
                    for bi in range(5) if entries[bi]}
    return {"new_index": new_idx, "cells": cells, "bbox": (x0, y0, x1, y1),
            "town": tuple(town), "world": [list(wtl), list(wbr)], "color": cand,
            "slots": len(sab.groups), "port_groups": len(port_spec["area"]) if port_spec else 0,
            "settlement": si_summ, "connectivity": conn_summary,
            "mirrors": {keys[_old(j)]: [CONNECTIVITY_NAMES[bi], w_j]
                        for j, (bi, w_j) in mirrors.items()},
            "template": keys[clone_idx]}


# ================================================================ widen
def widen_grid(md, to_width, verbose=True):
    """HEX_MAP_DATA 网格扩列（hexbuild resize 语义：每新列 = 原末列拷贝）。
    同步字段：u32 宽度、U8Array 长度 CAULEB（沿用原字节数/含 5 字节补齐）、
    受影响区域 [4..7]/[8]/世界 bbox、其面积块计数/格 bbox/世界 bbox、
    三处全图世界范围 COORD2D 右缘 x 线性放大。"""
    if to_width <= md.w:
        raise ValueError(f"--to {to_width} 必须 > 当前宽度 {md.w}")
    W, H = md.w, md.h
    gk = md.grid_node.groups[0][1]
    grid_old = gk[2]
    _, cn = cauleb_dec(grid_old.raw, 1)
    style = grid_old.raw[1:1 + cn]         # 沿用原尺寸编码宽度（5 字节补齐保留）

    # ---- 新网格：逐行拷贝原行 + 复制末列
    add = to_width - W
    new = bytearray(len(md.grid) + add * H * 7)
    row, nrow = W * 7, to_width * 7
    for y in range(H):
        new[y * nrow:y * nrow + row] = md.grid[y * row:(y + 1) * row]
        last = bytes(md.grid[y * row + (W - 1) * 7:y * row + W * 7])
        for c in range(W, to_width):
            new[y * nrow + c * 7:y * nrow + (c + 1) * 7] = last
    md.grid = new
    md.w = to_width
    try:
        sz = cauleb_enc(len(new), len(style))
    except ValueError:
        sz = cauleb_enc(len(new))
    gk[2] = VNode(0x46, bytes(new), b"\x46" + sz + bytes(new))
    set_scalar(gk[0], to_width)            # u32 宽度（高度不变）

    # ---- 原末列格主 → 区域几何/面积块同步
    recs = md.region_records()
    keys = md.keys()
    owners = collections.Counter()
    for y in range(H):
        owners[REG(md.grid, y * to_width + W - 1)] += 1
    fit = fit_world_transform(md)
    touched = {}
    for idx, ncells in sorted(owners.items()):
        rec = recs[idx]
        k = rec.kids()
        old_cnt = k[8].value
        old_maxx = k[6].value
        sync_region_geometry(md, rec, fit)
        # 逐格把新格计入包含 (W-1, y) 的最小面积块
        blocks = []
        for g in k[14].groups:
            a = g[1][0].kids()
            bb = (a[4].value, a[5].value, a[6].value, a[7].value)
            blocks.append([bb, (bb[2] - bb[0] + 1) * (bb[3] - bb[1] + 1),
                           a, g])
        big = max(blocks, key=lambda b: b[1])
        inc = collections.Counter()
        for y in range(H):
            if REG(md.grid, y * to_width + W - 1) != idx:
                continue
            cand = [b for b in blocks
                    if b[0][0] <= W - 1 <= b[0][2] and b[0][1] <= y <= b[0][3]]
            pick = min(cand, key=lambda b: b[1]) if cand else big
            # 每行 add 个新列格全部复制自 (W-1, y) → 同一块一次入账 add 格
            inc[id(pick)] += add
        for b in blocks:
            n = inc.get(id(b), 0)
            if n <= 0:
                continue
            a = b[2]
            set_scalar(a[12], a[12].value + n)
            if W > a[6].value:
                a6_old = a[6].value
                set_scalar(a[6], to_width - 1)
                awtl, awbr = world_bbox(fit, a[4].value, a[5].value,
                                        a[6].value, a[7].value)
                set_scalar(a[1], awtl)
                set_scalar(a[2], awbr)
        touched[keys[idx]] = {"added": owners[idx], "count": (old_cnt, k[8].value),
                              "max_cell_x": (old_maxx, k[6].value),
                              "areas": sum(inc.values())}

    # ---- 全图世界范围 COORD2D（右缘 x 按新宽/原宽放大；y 不变）
    scale = to_width / W
    extent_nodes = []
    for path in (("REGIONS_DATA",),
                 ("REGIONS_DATA", "theatres", "CAMPAIGN_THEATRE"),
                 ("THEATRES_AND_REGIONS_FOR_UI", "THEATRE")):
        cur = md.doc.root
        for seg in path[:-1]:
            cur = MapDataModel._find(cur, seg)
        node = MapDataModel._find(cur, path[-1])
        for c in node.kids():
            if isinstance(c, VNode) and c.marker == 0x0C:
                extent_nodes.append(c)
    scaled = []
    for c in extent_nodes:
        x, y = c.value
        if x > 0:
            set_scalar(c, (x * scale, y))
            scaled.append((round(x, 4), round(x * scale, 4)))
    info = {"old_width": W, "new_width": to_width, "height": H,
            "added_columns": add, "template_column": W - 1,
            "grid_bytes": [len(grid_old.value), len(new)],
            "regions_touched": touched,
            "extent_coords_scaled": scaled}
    if verbose:
        print(f"  网格 {W}x{H} → {to_width}x{H}（+{add} 列 = 第 {W-1} 列拷贝，"
              f"U8Array {len(grid_old.value)} → {len(new)} B）")
        for kk, v in touched.items():
            print(f"  区域 {kk}: +{v['added']} 格，count {v['count'][0]}→{v['count'][1]}"
                  f"，max_cell_x → {v['max_cell_x'][1]}，面积块入账 {v['areas']}")
        print(f"  全图 COORD2D 右缘 x: {scaled}（×{scale:.4f}）")
    return info



def verify_file(path, expect_regions=None, extra_key=None):
    data = open(path, "rb").read()
    info = {"path": path, "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}
    doc = parse_esf(data)                    # 内含三重 EOF 断言
    info["eof_clean"] = True
    md = MapDataModel(doc)
    recs = md.region_records()
    keys = md.keys()
    info["regions"] = len(recs)
    counts = md.all_grid_counts()
    info["painted"] = sum(1 for i in range(info["regions"]) if counts.get(i))
    info["max_grid_idx"] = max(counts) if counts else -1
    info["grid_idx_range_ok"] = info["max_grid_idx"] == info["regions"] - 1

    mism = []
    for i, r in enumerate(recs):
        k = r.kids()
        if counts.get(i, 0) != k[8].value:
            mism.append(f"{keys[i]}:grid!=[8]")
        if sum(a.kids()[12].value for a in
               (g[1][0] for g in k[14].groups)) != k[8].value:
            mism.append(f"{keys[i]}:area_sum!=[8]")
    info["cellcount_mismatches"] = mism[:10]
    info["cellcount_mismatch_total"] = len(mism)

    allp = set()
    oor = []
    stored_sets = [set() for _ in recs]
    for i, r in enumerate(recs):
        k = r.kids()
        for bi, nm in enumerate(CONNECTIVITY_NAMES):
            for g in k[9 + bi].groups:
                j = g[1][0].value
                allp.add((i, bi, j))
                stored_sets[i].add(j)
                if j >= info["regions"]:
                    oor.append((i, keys[i], nm, j))
    asym = []
    for (i, bi, j) in sorted(allp):
        if (j, bi, i) not in allp:
            asym.append((keys[i], CONNECTIVITY_NAMES[bi], keys[j] if j < len(recs) else j))
    info["connectivity_outofrange"] = oor[:5]
    info["connectivity_asym_total"] = len(asym)
    info["connectivity_asym"] = asym[:5]

    # v2：存储的邻区集合 == 网格 6 邻环实算集合（原版 224/224 成立）
    grid_sets = [set() for _ in recs]
    W, g = md.w, md.grid
    for off in range(0, len(g), 7):
        i = REG(g, off // 7)
        if i >= len(recs):
            continue
        c = off // 7
        x, y = c % W, c // W
        for q, r_ in hex_neighbours(x, y, W, md.h):
            j = REG(g, r_ * W + q)
            if j != i and j < len(recs):
                grid_sets[i].add(j)
    gm_bad = [(keys[i], sorted(stored_sets[i] - grid_sets[i]),
               sorted(grid_sets[i] - stored_sets[i]))
              for i in range(len(recs)) if stored_sets[i] != grid_sets[i]]
    info["connectivity_gridmatch_total"] = len(recs) - len(gm_bad)
    info["connectivity_gridmatch_bad"] = gm_bad[:5]

    bad_sealink = []
    for i, r in enumerate(recs):
        k = r.kids()
        base = 18 if k[15].value is True else 17
        sl = k[base].value
        if sl != 0xFFFF and sl >= info["regions"]:
            bad_sealink.append(keys[i])
    info["sea_link_outofrange"] = bad_sealink

    info["palette_entries"] = len(md.colors.value)
    info["palette_distinct"] = len(set(md.colors.value))
    rk = [g[1][0].value for g in md.region_keys.groups]
    info["region_keys_count"] = len(rk)
    info["region_keys_sorted"] = rk == sorted(rk)
    info["region_keys_subset"] = set(rk) <= set(keys)
    info["land_prefix"] = md.land_prefix()
    info["land_sea_split"] = [md.land_prefix(), info["regions"] - md.land_prefix()]
    if extra_key:
        info["extra_key"] = extra_key
        info["extra_key_index"] = keys.index(extra_key) if extra_key in keys else None
        info["extra_key_in_land_prefix"] = (extra_key in keys
                                            and keys.index(extra_key) < md.land_prefix())

    ok = (info["eof_clean"] and info["cellcount_mismatch_total"] == 0
          and info["connectivity_asym_total"] == 0 and not oor and not bad_sealink
          and info["connectivity_gridmatch_total"] == info["regions"]
          and info["palette_entries"] == info["regions"]
          and info["palette_distinct"] == info["regions"]
          and info["region_keys_sorted"] and info["region_keys_subset"]
          and info["grid_idx_range_ok"])
    if expect_regions is not None:
        info["expect_regions"] = expect_regions
        ok = ok and info["regions"] == expect_regions
    info["verdict"] = "PASS" if ok else "FAIL"
    return info


# ================================================================ commands
def cmd_parse(args):
    data = open(args.file, "rb").read()
    md = MapDataModel(parse_esf(data))
    csv_rows = None
    if args.csv and os.path.exists(args.csv):
        with open(args.csv, encoding="utf-8-sig") as f:
            csv_rows = {r["region"]: r for r in csv.DictReader(f)}
    model = build_model_json(md, csv_rows)
    fit = fit_world_transform(md)
    model["world_fit"] = {
        "x0": list(fit[("x", 0)]), "x1": list(fit[("x", 1)]),
        "y0": list(fit[("y", 0)]), "y1": list(fit[("y", 1)]),
        "note": "world=a*cell+b，各维末位为最大残差；y 向 ±0.39 为六边形奇偶行偏移"}
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w") as f:
            json.dump(model, f, ensure_ascii=False, indent=1)
        print(f"model json -> {args.json}")
    print(f"grid {model['grid']['w']}x{model['grid']['h']} 7B/cell  "
          f"regions={model['region_count']} (land {model['land_prefix']} + sea "
          f"{model['sea_count']})  has_town={model['has_town_count']}  "
          f"region_keys={model['region_keys_count']} sorted={model['region_keys_sorted']}")
    print(f"palette {model['palette_entries']} entries / {model['palette_distinct']} distinct")
    if "s0_csv_crossref" in model:
        print(f"s0 csv crossref: {json.dumps(model['s0_csv_crossref'], ensure_ascii=False)}")
    return 0


def cmd_roundtrip(args):
    data = open(args.file, "rb").read()
    sha0 = hashlib.sha256(data).hexdigest()
    out = write_esf(parse_esf(data))
    sha1 = hashlib.sha256(out).hexdigest()
    exact = out == data
    print(f"orig   {len(data)} B  sha256 {sha0}")
    print(f"re-enc {len(out)} B  sha256 {sha1}")
    print(f"byte-exact: {exact}")
    if exact:
        print("VERDICT: EXACT")
    else:
        n = min(len(data), len(out))
        diffs = [i for i in range(n) if data[i] != out[i]]
        print(f"VERDICT: DELTA ({len(diffs)} differing offsets, "
              f"size delta {len(out) - len(data):+d})")
        if diffs:
            print(f"  first diff @{diffs[0]:#x}, last @{diffs[-1]:#x}")
    if args.o:
        os.makedirs(os.path.dirname(os.path.abspath(args.o)), exist_ok=True)
        open(args.o, "wb").write(out)
        print(f"-> {args.o}")
    if args.expect_sha:
        ok = sha1 == args.expect_sha
        print(f"expect-sha match: {ok}")
        return 0 if ok else 1
    return 0 if exact else 1


def cmd_add_region(args):
    data = open(args.file, "rb").read()
    doc = parse_esf(data)
    md = MapDataModel(doc)
    if args.key in md.keys():
        open(args.out, "wb").write(data)
        print(f"幂等：{args.key} 已存在 → {args.out} 与输入逐字节相同")
        return 0
    hexinfo = HexMapInfo(args.hex_map) if args.hex_map else None
    seed = tuple(int(v) for v in args.seed.split(",")) if args.seed else None
    info = add_region(md, args.key, seed, args.count, clone_key=args.clone,
                      slots=args.slots, port=args.port,
                      port_donor=args.port_donor, color=args.color,
                      add_region_keys=not args.no_region_keys,
                      hexinfo=hexinfo, hex_region=args.hex_region)
    out = write_esf(doc)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    open(args.out, "wb").write(out)
    print(f"新增 {args.key} @index {info['new_index']}  {len(info['cells'])} 格  "
          f"bbox {info['bbox']}  主城格 {info['town']}  槽位 {info['slots']}  "
          f"颜色 {info['color']:08x}  模板 {info['template']}")
    print(f"-> {args.out}  ({len(data)} -> {len(out)} B, {len(out) - len(data):+d})")
    return 0


def cmd_widen(args):
    data = open(args.file, "rb").read()
    md0 = MapDataModel(parse_esf(data))   # 原始网格（对照基准）
    doc = parse_esf(data)
    md = MapDataModel(doc)
    old_w = md.w
    winfo = widen_grid(md, args.to)
    out = write_esf(doc)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    open(args.out, "wb").write(out)
    print(f"widen {old_w} -> {args.to} 列：{len(data)} -> {len(out)} B "
          f"({len(out) - len(data):+d})  -> {args.out}")
    # ---- 内建验收
    m2 = MapDataModel(parse_esf(out))
    ok = m2.w == args.to
    if not ok:
        print(f"  FAIL: 重解析宽度 {m2.w} != {args.to}")
    row, nrow = old_w * 7, args.to * 7
    # 1) 原 old_w 列逐行与原始文件网格字节全同
    orig_ok = all(m2.grid[y * nrow:y * nrow + row] == md0.grid[y * row:(y + 1) * row]
                  for y in range(m2.h))
    print(f"  原 {old_w} 列字节不变: {orig_ok}")
    # 2) 每个新列 == 原末列（即新末列）拷贝
    cop_ok = True
    for y in range(m2.h):
        last = bytes(m2.grid[y * nrow + (old_w - 1) * 7:y * nrow + old_w * 7])
        if any(bytes(m2.grid[y * nrow + c * 7:y * nrow + (c + 1) * 7]) != last
               for c in range(old_w, args.to)):
            cop_ok = False
            break
    print(f"  新列==第{old_w - 1}列拷贝: {cop_ok}")
    ok = ok and orig_ok and cop_ok
    v = verify_file(args.out)
    print(f"  verify: {v['verdict']}  (regions={v['regions']} "
          f"gridmatch={v['connectivity_gridmatch_total']}/{v['regions']})")
    ok = ok and v["verdict"] == "PASS"
    rt = write_esf(parse_esf(out))
    print(f"  roundtrip byte-exact: {rt == out}")
    ok = ok and rt == out
    print(f"WIDEN {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def cmd_verify(args):
    info = verify_file(args.file, expect_regions=args.expect_regions, extra_key=args.key)
    print(json.dumps(info, ensure_ascii=False, indent=1, default=str))
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w") as f:
            json.dump(info, f, ensure_ascii=False, indent=1, default=str)
    return 0 if info["verdict"] == "PASS" else 1


def cmd_selftest(args):
    """阶段 1–3 全自动验收：解析/回环 → dummy 50 格 → bukhara 50 格。"""
    outdir = args.outdir or os.path.join(ROOT, "out", "gate1", "t1")
    os.makedirs(outdir, exist_ok=True)
    corpus = args.corpus or DEFAULT_CORPUS
    data = open(corpus, "rb").read()
    sha0 = hashlib.sha256(data).hexdigest()

    # ---- 阶段 1
    doc = parse_esf(data)
    md = MapDataModel(doc)
    csv_rows = None
    if os.path.exists(DEFAULT_CSV):
        with open(DEFAULT_CSV, encoding="utf-8-sig") as f:
            csv_rows = {r["region"]: r for r in csv.DictReader(f)}
    model = build_model_json(md, csv_rows)
    with open(os.path.join(outdir, "model_vanilla.json"), "w") as f:
        json.dump(model, f, ensure_ascii=False, indent=1)
    out = write_esf(doc)
    open(os.path.join(outdir, "roundtrip_vanilla.esf"), "wb").write(out)
    s1 = {"parse_ok": True, "regions": model["region_count"],
          "land_prefix": model["land_prefix"], "has_town": model["has_town_count"],
          "roundtrip_byte_exact": out == data,
          "roundtrip_sha256": hashlib.sha256(out).hexdigest(),
          "vanilla_sha256": sha0, "sha_matches_manifest": sha0 == VANILLA_SHA,
          "s0_csv_crossref": model.get("s0_csv_crossref")}
    print(f"[阶段1] regions={s1['regions']} land_prefix={s1['land_prefix']} "
          f"roundtrip byte-exact={s1['roundtrip_byte_exact']} sha={sha0[:16]}…")

    # ---- 阶段 2：dummy（seed 950,300 在 terra 上，50 格）
    s2_path = os.path.join(outdir, "stage2_att_reg_test_dummy.esf")
    doc2 = parse_esf(data)
    info2 = add_region(MapDataModel(doc2), "att_reg_test_dummy", (950, 300), 50)
    out2 = write_esf(doc2)
    open(s2_path, "wb").write(out2)
    v2 = verify_file(s2_path, expect_regions=225, extra_key="att_reg_test_dummy")
    v2["painted_expect_218"] = v2["painted"] == 218
    v2["max_idx_expect_224"] = v2["max_grid_idx"] == 224
    # 幂等：对产物重跑 add_region 必须拒绝（键已存在）→ cmd 层原样写回
    md2b = MapDataModel(parse_esf(out2))
    try:
        add_region(md2b, "att_reg_test_dummy", (950, 300), 50, verbose=False)
        v2["idempotent"] = False
    except ValueError as e:
        v2["idempotent"] = "已存在" in str(e)
        v2["idempotent_detail"] = str(e)
    with open(os.path.join(outdir, "stage2_verify.json"), "w") as f:
        json.dump({"add": {k: v for k, v in info2.items() if k != "cells"},
                   "cells_first8": info2["cells"][:8], "verify": v2},
                  f, ensure_ascii=False, indent=1, default=str)
    print(f"[阶段2] regions={v2['regions']} painted={v2['painted']} "
          f"max_idx={v2['max_grid_idx']} idempotent={v2['idempotent']} "
          f"verdict={v2['verdict']}")

    # ---- 阶段 2b：沿海 dummy + --port（港口克隆 / 海区邻接 / 海路标量实算路径）
    s2b_path = os.path.join(outdir, "stage2b_att_reg_test_port.esf")
    doc2b = parse_esf(data)
    info2b = add_region(MapDataModel(doc2b), "att_reg_test_port", (793, 6), 30,
                        port=True)
    out2b = write_esf(doc2b)
    open(s2b_path, "wb").write(out2b)
    v2b = verify_file(s2b_path, expect_regions=225, extra_key="att_reg_test_port")
    mdp = MapDataModel(parse_esf(out2b))
    rp = mdp.region_records()[mdp.keys().index("att_reg_test_port")]
    kp = rp.kids()
    v2b["slot_block_parses"] = bool(
        kp[15].value is True and kp[16].kids()[1].groups and all(
            len(g[1]) == 2 and g[1][0].groups and g[1][1].groups
            for g in kp[16].kids()[1].groups))
    v2b["port_pos_groups"] = len(kp[16].kids()[2].groups)
    v2b["port_area_groups"] = len(kp[16].kids()[3].groups)
    sl = kp[18].value
    v2b["sea_link"] = (mdp.keys()[sl] if sl != 0xFFFF and sl < len(mdp.keys())
                       else None)
    v2b["anchor"] = (kp[19].value, kp[20].value)
    with open(os.path.join(outdir, "stage2b_verify.json"), "w") as f:
        json.dump({"add": {k: v for k, v in info2b.items() if k != "cells"},
                   "cells_first8": info2b["cells"][:8], "verify": v2b},
                  f, ensure_ascii=False, indent=1, default=str)
    print(f"[阶段2b] port_area={v2b['port_area_groups']} port_pos={v2b['port_pos_groups']} "
          f"sea_link={v2b['sea_link']} anchor={v2b['anchor']} "
          f"slot_parses={v2b['slot_block_parses']} verdict={v2b['verdict']}")

    # ---- 阶段 3：bukhara（seed 935,357，out/east_targets.csv 推算）
    s3_path = os.path.join(outdir, "stage3_att_reg_sogdiana_bukhara.esf")
    doc3 = parse_esf(data)
    info3 = add_region(MapDataModel(doc3), "att_reg_sogdiana_bukhara", (935, 357), 50)
    out3 = write_esf(doc3)
    open(s3_path, "wb").write(out3)
    v3 = verify_file(s3_path, expect_regions=225, extra_key="att_reg_sogdiana_bukhara")
    v3["painted_expect_218"] = v3["painted"] == 218
    v3["max_idx_expect_224"] = v3["max_grid_idx"] == 224
    with open(os.path.join(outdir, "stage3_verify.json"), "w") as f:
        json.dump({"add": {k: v for k, v in info3.items() if k != "cells"},
                   "cells_first8": info3["cells"][:8], "verify": v3},
                  f, ensure_ascii=False, indent=1, default=str)
    print(f"[阶段3] regions={v3['regions']} painted={v3['painted']} "
          f"max_idx={v3['max_grid_idx']} verdict={v3['verdict']}")

    # ---- 阶段 4：bukhara @ map.hex 涂色格（v2 连通图）+ 邻接实算验收
    s4 = {"skipped": True}
    v2hex = os.path.join(ROOT, "out", "gate1", "hexbuild",
                         "main_attila_map_1168_v2.hex")
    if os.path.exists(v2hex):
        s4["skipped"] = False
        # (ii) 前置：3 个未触碰原版区的邻接表 实算==存储（验证算法本身）
        vcheck = {}
        mdv = MapDataModel(parse_esf(data))
        for kk in ("att_reg_transcaspia_kath", "att_reg_khwarasan_merv",
                   "att_reg_transcaspia_dahistan"):
            idx = mdv.keys().index(kk)
            stored = set()
            for bi in range(5):
                for g in mdv.region_records()[idx].kids()[9 + bi].groups:
                    stored.add(g[1][0].value)
            painted = collect_painted_cells(mdv, {idx})[idx]
            calc = set(region_border_stats(mdv, idx, painted).keys())
            vcheck[kk] = {"stored": sorted(mdv.keys()[j] for j in stored),
                          "calc": sorted(mdv.keys()[j] for j in calc),
                          "match": stored == calc}
        s4["vanilla_recompute"] = vcheck

        s4_path = os.path.join(outdir, "stage4_att_reg_sogdiana_bukhara_hex.esf")
        doc4 = parse_esf(data)
        info4 = add_region(MapDataModel(doc4), "att_reg_sogdiana_bukhara",
                           hexinfo=HexMapInfo(v2hex))
        out4 = write_esf(doc4)
        open(s4_path, "wb").write(out4)
        v4 = verify_file(s4_path, expect_regions=225,
                         extra_key="att_reg_sogdiana_bukhara")
        v4["painted_expect_218"] = v4["painted"] == 218
        v4["max_idx_expect_224"] = v4["max_grid_idx"] == 224
        # (i) bukhara 存储邻接集 == maphex 侧"其涂色格相邻的原版区"（∩ map_data 键空间）
        hm = HexMapInfo(v2hex)
        md4 = MapDataModel(parse_esf(out4))
        bk = md4.keys().index("att_reg_sogdiana_bukhara")
        stored4 = set()
        for bi in range(5):
            for g in md4.region_records()[bk].kids()[9 + bi].groups:
                stored4.add(g[1][0].value)
        want4 = set()
        for c in info4["cells"]:
            for q, r in hex_neighbours(c[0], c[1], hm.w, hm.h):
                ri = hm._region[r * hm.w + q]
                nm = hm.regions[ri] if 0 <= ri < len(hm.regions) else None
                if nm in md4.keys() and nm != "att_reg_sogdiana_bukhara":
                    want4.add(md4.keys().index(nm))
        v4["bukhara_stored"] = sorted(md4.keys()[j] for j in stored4)
        v4["bukhara_expect_from_maphex"] = sorted(md4.keys()[j] for j in want4)
        v4["bukhara_adjacency_match"] = stored4 == want4
        # merv/kath 镜像入账、dahistan 未触碰
        for kk in ("att_reg_khwarasan_merv", "att_reg_transcaspia_kath",
                   "att_reg_transcaspia_dahistan"):
            ii = md4.keys().index(kk)
            nb = set()
            for bi in range(5):
                for g in md4.region_records()[ii].kids()[9 + bi].groups:
                    nb.add(g[1][0].value)
            v4[f"mirror_{kk.split('_')[-1]}"] = {
                "has_bukhara": bk in nb,
                "count": md4.region_records()[ii].kids()[8].value}
        # (iii) attila-mac verify_map.py（独立解析器）
        vm_path = os.path.join(os.path.dirname(ROOT), "attila-mac", "tools",
                               "verify_map.py")
        if os.path.exists(vm_path):
            import subprocess
            r = subprocess.run([sys.executable, vm_path, os.path.abspath(s4_path)],
                               capture_output=True, text=True)
            v4["verify_map_out"] = r.stdout.strip().splitlines()[:3]
            v4["verify_map_ok"] = ("不一致: 0" in r.stdout)
        with open(os.path.join(outdir, "stage4_verify.json"), "w") as f:
            json.dump({"add": {k: v for k, v in info4.items() if k != "cells"},
                       "cells_first8": info4["cells"][:8], "verify": v4},
                      f, ensure_ascii=False, indent=1, default=str)
        s4.update(v4)
        s4["add"] = {k: v for k, v in info4.items() if k != "cells"}
        print(f"[阶段4] regions={v4['regions']} painted={v4['painted']} "
              f"gridmatch={v4['connectivity_gridmatch_total']}/{v4['regions']} "
              f"bukhara_adj={v4['bukhara_adjacency_match']} "
              f"vanilla_recompute={all(x['match'] for x in vcheck.values())} "
              f"verify_map={v4.get('verify_map_ok')} verdict={v4['verdict']}")
    else:
        print("[阶段4] SKIP（无 hexbuild v2 图）")

    # ---- 阶段 5：widen 1016 → 1168（hexbuild resize 语义）
    s5 = {"skipped": True}
    s5_path = os.path.join(outdir, "stage5_widen_1168.esf")
    doc5 = parse_esf(data)
    md5 = MapDataModel(doc5)
    md5g = bytes(md5.grid)
    winfo = widen_grid(md5, 1168)
    out5 = write_esf(doc5)
    open(s5_path, "wb").write(out5)
    m5 = MapDataModel(parse_esf(out5))
    row, nrow = 1016 * 7, 1168 * 7
    s5 = {"skipped": False, "new_width": m5.w,
          "orig_cols_identical": all(
              m5.grid[y * nrow:y * nrow + row] == md5g[y * row:(y + 1) * row]
              for y in range(m5.h)),
          "new_cols_copy_of_1015": all(
              bytes(m5.grid[y * nrow + c * 7:y * nrow + (c + 1) * 7])
              == md5g[y * row + 1015 * 7:y * row + 1016 * 7]
              for y in range(m5.h) for c in range(1016, 1168))}
    v5 = verify_file(s5_path)
    s5.update({k: v for k, v in v5.items() if k in
               ("regions", "painted", "verdict", "connectivity_gridmatch_total")})
    s5["roundtrip_exact"] = write_esf(parse_esf(out5)) == out5
    s5["gridmatch"] = v5["connectivity_gridmatch_total"]
    s5["regions_touched"] = winfo["regions_touched"]
    s5["extent_scaled"] = winfo["extent_coords_scaled"]
    # 区域计数对账：terra +596*152、mare_indicum +124*152
    rt = {t: d for t, d in winfo["regions_touched"].items()}
    s5["counts_expected"] = {
        "att_reg_terra_incognita": 206796 + 596 * 152,
        "att_sea_mare_indicum": 36139 + 124 * 152}
    s5["counts_ok"] = all(
        m5.region_records()[m5.keys().index(kk)].kids()[8].value == vv
        for kk, vv in s5["counts_expected"].items())
    with open(os.path.join(outdir, "stage5_widen.json"), "w") as f:
        json.dump(s5, f, ensure_ascii=False, indent=1, default=str)
    print(f"[阶段5] width={s5['new_width']} orig_cols={s5['orig_cols_identical']} "
          f"new_cols={s5['new_cols_copy_of_1015']} counts_ok={s5['counts_ok']} "
          f"roundtrip={s5['roundtrip_exact']} verdict={v5['verdict']}")

    summary = {"corpus": corpus, "outdir": outdir, "stage1": s1,
               "stage2": v2, "stage2b": v2b, "stage3": v3, "stage4": s4,
               "stage5": s5,
               "stage2_add": {k: v for k, v in info2.items() if k != "cells"},
               "stage2b_add": {k: v for k, v in info2b.items() if k != "cells"},
               "stage3_add": {k: v for k, v in info3.items() if k != "cells"}}
    with open(os.path.join(outdir, "selftest_summary.json"), "w") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1, default=str)
    ok = (s1["roundtrip_byte_exact"] and s1["sha_matches_manifest"]
          and v2["verdict"] == "PASS" and v3["verdict"] == "PASS"
          and v2["idempotent"] and v2["painted_expect_218"]
          and v2["max_idx_expect_224"] and v3["painted_expect_218"]
          and v3["max_idx_expect_224"]
          and v2b["verdict"] == "PASS" and v2b["port_pos_groups"] > 0
          and v2b["port_area_groups"] > 0 and v2b["sea_link"] is not None
          and v2b["slot_block_parses"]
          and (s4.get("skipped") or (s4["verdict"] == "PASS"
              and s4["bukhara_adjacency_match"]
              and all(x["match"] for x in s4["vanilla_recompute"].values())
              and s4.get("verify_map_ok", True)
              and s4["painted_expect_218"] and s4["max_idx_expect_224"]))
          and s5["new_width"] == 1168 and s5["orig_cols_identical"]
          and s5["new_cols_copy_of_1015"] and s5["counts_ok"]
          and s5["roundtrip_exact"] and v5["verdict"] == "PASS")
    print(f"SELFTEST {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="map_data.esf T1 工具（解析/回环/新增区域/验收）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="全字段解析 + s0 CSV 交叉引用")
    p.add_argument("file")
    p.add_argument("--csv", default=DEFAULT_CSV)
    p.add_argument("--json")
    p.set_defaults(fn=cmd_parse)

    p = sub.add_parser("roundtrip", help="重编码 → 字节级比对")
    p.add_argument("file")
    p.add_argument("-o")
    p.add_argument("--expect-sha")
    p.set_defaults(fn=cmd_roundtrip)

    p = sub.add_parser("add-region", help="新增陆区（陆前缀后追加；邻接/槽位实算）")
    p.add_argument("file")
    p.add_argument("out")
    p.add_argument("--key", required=True)
    p.add_argument("--seed", help="col,row（须在 terra_incognita；无 --hex-map 时必需）")
    p.add_argument("--count", type=int, default=50)
    p.add_argument("--hex-map", help="map.hex 路径：涂色格/通行位/TownSlots/TownSprawl 来源")
    p.add_argument("--hex-region", help="map.hex 中的区域键（默认同 --key）")
    p.add_argument("--clone", help="模板区域 key（默认 rhodes）")
    p.add_argument("--slots", type=int, help="非港槽位数（增=复制主槽/减=尾删）")
    p.add_argument("--port", action="store_true", help="建港（克隆供体形状，锚定最近海邻）")
    p.add_argument("--port-donor", help="港口供体区域 key（默认模板带港则模板，否则 alexandria）")
    p.add_argument("--color", help="RRGGBB")
    p.add_argument("--no-region-keys", action="store_true")
    p.set_defaults(fn=cmd_add_region)

    p = sub.add_parser("widen", help="网格扩列（hexbuild resize 语义：新列=原末列拷贝）")
    p.add_argument("file")
    p.add_argument("out")
    p.add_argument("--to", type=int, required=True, help="新宽度（>当前，如 1168）")
    p.set_defaults(fn=cmd_widen)

    p = sub.add_parser("verify", help="结构/不变量验收")
    p.add_argument("file")
    p.add_argument("--expect-regions", type=int)
    p.add_argument("--key")
    p.add_argument("--json")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("selftest", help="阶段1-5 全自动验收")
    p.add_argument("--corpus", default=DEFAULT_CORPUS)
    p.add_argument("--outdir")
    p.set_defaults(fn=cmd_selftest)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

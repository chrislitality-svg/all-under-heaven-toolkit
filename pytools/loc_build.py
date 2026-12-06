#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
loc_build.py — Total War: Attila 二进制 .loc 编译/读取工具（纯 stdlib 核心）。

二进制格式（2026-10-28 实测 local_en.pack 三份 vanilla loc 逐字节确认，
见 out/gate1/locbuild/vanilla/；land_units.loc 1117 条解析到文件尾零残差，flag 全为 1）：

  FF FE                UTF-16LE BOM
  "LOC\\0"             4 字节 ASCII（单字节，不是 UTF-16）
  u32 LE               version = 1
  u32 LE               entry_count
  entry_count × 条目:
      u16 LE           key 长度（UTF-16 码元数，非字节数、非 BMP 外字符按代理对计 2）
      UTF-16LE         key（ASCII loc key）
      u16 LE           value 长度（UTF-16 码元数）
      UTF-16LE         value（游戏内文本）
      u8               flag（vanilla 全部为 1）

简繁约定（重要）：
  既有项目 loc 约定为【繁體】——attila_ca_design/60_text/loc.csv 全部 zh 行
  （撒馬爾罕/巴爾赫/綠洲徵召兵/龜茲/于闐…），而草稿 兵牌文案_v1.tsv 为简体。
  因此默认 --script auto = traditional（OpenCC s2t + 覆表 + 变体归一），
  绝不静默决定：--preview 会同时给出 简(源) / 繁(入loc) 两栏并列 + 注记，
  OpenCC 缺失时 auto/traditional 会报错退出（而不是退回简体凑合）。

  依赖：read/roundtrip/asis 构建＝零依赖；simplified/traditional 转换需
  `pip3 install --user opencc-python-reimplemented`（纯 Python，无系统改动）。

用法：
  loc_build.py units --tsv 兵牌文案_v1.tsv --map loc_key_mapping.tsv \
                 --out text/db/att_ca_units.loc [--preview out.tsv] \
                 [--script auto|asis|simplified|traditional] \
                 [--s2t-override s2t_overrides.tsv] [--flag 1]
  loc_build.py read --loc X.loc [--out dump.tsv] [--limit N] [--grep PAT]
  loc_build.py roundtrip --loc A.loc [--loc B.loc ...]   # 字节级往返校验
"""
import argparse
import csv
import os
import struct
import sys

# ---------------------------------------------------------------------------
# 项目语言约定（证据：60_text/loc.csv 127 条 zh 行全部繁體；
# 于闐 用「于」、音译名「阿力麻里」用「里」；loc_key_mapping.tsv 中文名用 群/峰
# 而非異體 羣/峯 → 项目偏好现代通行繁体字形）。
PROJECT_SCRIPT = "traditional"

BOM = b"\xff\xfe"
MAGIC = b"LOC\x00"
DEFAULT_FLAG = 1


# ---------------------------------------------------------------------------
# 二进制读写
def read_loc(path):
    """解析 .loc -> [(key, value, flag), ...]；结构性错误直接抛异常。"""
    d = open(path, "rb").read()
    if d[:2] != BOM:
        raise ValueError(f"{path}: 缺少 FF FE BOM")
    if d[2:6] != MAGIC:
        raise ValueError(f"{path}: magic {d[2:6]!r} != {MAGIC!r}")
    version, count = struct.unpack_from("<II", d, 6)
    if version != 1:
        raise ValueError(f"{path}: version {version} != 1")
    p = 14  # 头长 = 2(BOM) + 4("LOC\0") + 4(version) + 4(count)
    out = []
    for i in range(count):
        klen, = struct.unpack_from("<H", d, p); p += 2
        key = d[p:p + klen * 2].decode("utf-16-le"); p += klen * 2
        vlen, = struct.unpack_from("<H", d, p); p += 2
        val = d[p:p + vlen * 2].decode("utf-16-le"); p += vlen * 2
        flag = d[p]; p += 1
        out.append((key, val, flag))
    if p != len(d):
        raise ValueError(f"{path}: 尾部残差 {len(d) - p} 字节（条目数或长度字段不符）")
    return out


def write_loc(path, entries, flag=DEFAULT_FLAG):
    """entries [(key, value), ...] -> 二进制 .loc。长度按 UTF-16 码元数（代理对计 2）。"""
    buf = bytearray()
    buf += BOM + MAGIC
    buf += struct.pack("<I", 1)
    buf += struct.pack("<I", len(entries))
    for key, val in entries:
        kb = key.encode("utf-16-le")
        vb = val.encode("utf-16-le")
        buf += struct.pack("<H", len(kb) // 2) + kb
        buf += struct.pack("<H", len(vb) // 2) + vb
        buf += struct.pack("<B", flag)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(bytes(buf))
    os.replace(tmp, path)
    return len(buf)


def roundtrip(path):
    """读入再重编码，与原文件逐字节比较。返回 (ok, size)。"""
    entries = read_loc(path)
    rebuilt = bytearray()
    rebuilt += BOM + MAGIC + struct.pack("<II", 1, len(entries))
    for key, val, fl in entries:
        kb = key.encode("utf-16-le")
        vb = val.encode("utf-16-le")
        rebuilt += struct.pack("<H", len(kb) // 2) + kb
        rebuilt += struct.pack("<H", len(vb) // 2) + vb
        rebuilt += struct.pack("<B", fl)
    orig = open(path, "rb").read()
    return bytes(rebuilt) == orig, len(orig)


# ---------------------------------------------------------------------------
# 简繁转换（可选依赖 opencc；覆盖表 + 变体归一）
class Converter:
    """script: asis=原文照用 / simplified=t2s / traditional=s2t+覆盖+归一。"""

    def __init__(self, script, override_path=None):
        self.script = script
        self.overrides = []      # [(简, 繁)] 长串优先
        self.norm = {}           # 单字变体归一（繁→通行繁体）
        self.notes = []          # 初始化期注记（进 preview / stdout）
        if script in ("simplified", "traditional"):
            try:
                from opencc import OpenCC
            except ImportError:
                sys.exit("[错误] --script %s 需要 opencc："
                         "pip3 install --user opencc-python-reimplemented\n"
                         "（或改用 --script asis 原文照用；不会静默降级）" % script)
            self.cc = OpenCC("t2s" if script == "simplified" else "s2t")
        if override_path and script == "traditional":
            for row in csv.reader(open(override_path, encoding="utf-8"), delimiter="\t"):
                if not row or row[0].startswith("#"):
                    continue
                kind, a, b = row[0].strip(), row[1].strip(), row[2].strip()
                if kind == "P":          # 词组覆盖：转换后整串替换（长词优先）
                    self.overrides.append((a, b))
                elif kind == "N":        # 变体归一：转换后单字替换
                    self.norm[a] = b
            self.overrides.sort(key=lambda x: -len(x[0]))

    def conv(self, s):
        """返回 (转换后文本, 本串命中的注记列表)。"""
        if self.script == "asis":
            return s, []
        t = self.cc.convert(s)
        hits = []
        for a, b in self.overrides:
            if a in t:
                t = t.replace(a, b)
                hits.append(f"覆盖:{a}→{b}")
        for a, b in self.norm.items():
            if a in t:
                t = t.replace(a, b)
                hits.append(f"归一:{a}→{b}")
        return t, hits


# ---------------------------------------------------------------------------
# units 子命令：兵牌文案 TSV + loc key 映射 -> 二进制 loc
FIELDS = [  # (TSV 列名, 映射列名, 输出字段名)
    ("中文名", "onscreen_name键", "name"),
    ("兵牌一句话（≤50字）", "short_description键", "short"),
    ("百科段（150–250字）", "historical_long键", "long"),
]

# 与 loc_key_mapping.tsv 中文名（繁体权威）不一致的单位 → 必须人裁（勿静默取舍）。
NAME_MISMATCH_WARN = {
    "att_est_dailamite_warriors":
        "文案用「德莱麦/德萊麥」，映射与史学通行译名用「德萊木」——"
        "兵牌名已取映射版，正文两处仍为德萊麥，需统一（建议木）",
}


def cmd_units(a):
    tsv = {r["unit_key"]: r for r in
           csv.DictReader(open(a.tsv, encoding="utf-8"), delimiter="\t")}
    mapping = list(csv.DictReader(open(a.map, encoding="utf-8"), delimiter="\t"))

    script = "traditional" if a.script == "auto" else a.script
    if a.script == "auto":
        print(f"[约定] --script auto → {PROJECT_SCRIPT}"
              f"（60_text/loc.csv 既有 zh 行为繁體，匹配项目约定）")
    conv = Converter(script, a.s2t_override)

    missing = [m["unit_key"] for m in mapping if m["unit_key"] not in tsv]
    if missing:
        sys.exit(f"[错误] 映射中有单位不在文案 TSV：{missing}")
    extra = [k for k in tsv if k not in {m["unit_key"] for m in mapping}]
    if extra:
        sys.exit(f"[错误] 文案 TSV 中有单位不在映射：{extra}")

    entries, preview, all_notes = [], [], set()
    n_new = n_reused = 0
    for m in mapping:
        u = m["unit_key"]
        r = tsv[u]
        is_new = m["key狀態"].strip() == "新增"
        n_new += is_new
        n_reused += not is_new
        for tsv_col, map_col, fname in FIELDS:
            key = m[map_col].strip()
            if not key:
                sys.exit(f"[错误] {u} 映射列 {map_col} 为空")
            src = r[tsv_col].strip()
            txt, hits = conv.conv(src)
            notes = list(hits)
            # 兵牌名：繁体模式下取映射 TSV 的繁体权威名（与 loc.csv 同源），
            # 但与转换结果不一致时必须注记给人工裁决。
            if fname == "name" and script == "traditional":
                curated = m["中文名"].strip()
                for pk, pv in conv.overrides:      # 名字先过同一套覆盖/归一
                    curated = curated.replace(pk, pv)
                curated = "".join(conv.norm.get(c, c) for c in curated)
                if curated != txt:
                    if u in NAME_MISMATCH_WARN:
                        notes.append(f"名字不一致:{txt}≠{curated}；"
                                     + NAME_MISMATCH_WARN[u])
                    else:
                        notes.append(f"名字不一致:{txt}≠{curated}，取映射版{curated}")
                    txt = curated
            if u in NAME_MISMATCH_WARN and fname != "name":
                notes.append("关联:" + NAME_MISMATCH_WARN[u])
            all_notes.update(n for n in notes
                             if n.startswith(("覆盖", "归一", "名字不一致", "关联")))
            entries.append((key, txt))
            preview.append((u, fname, m["key狀態"].strip(), key, src, txt,
                            "；".join(notes)))

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    size = write_loc(a.out, entries, flag=a.flag)

    if a.preview:
        os.makedirs(os.path.dirname(a.preview) or ".", exist_ok=True)
        with open(a.preview, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f, delimiter="\t")
            w.writerow(["unit_key", "字段", "key狀態", "loc_key",
                        "简(源文)", "繁(入loc)", "注记"])
            w.writerows(preview)

    print(f"[写入] {a.out}: {len(entries)} 条 / {size} 字节"
          f"（新增 {n_new}×3 + 沿用 {n_reused}×3，script={script}，flag={a.flag}）")
    if a.preview:
        print(f"[预览] {a.preview}（简/繁两栏并列，供人工比对）")
    if all_notes:
        print(f"[注记] {len(all_notes)} 类转换/命名注记已写入预览『注记』列：")
        for n in sorted(all_notes):
            print("       - " + n)
    # 自检：生成物立刻重读，条目数与值必须一致
    back = read_loc(a.out)
    assert len(back) == len(entries), "重读条目数不符"
    for (k1, v1), (k2, v2, _) in zip(entries, back):
        assert k1 == k2 and v1 == v2, f"重读不一致 {k1}"
    print(f"[自检] 重读 {len(back)} 条全部一致 ✓")


def cmd_read(a):
    entries = read_loc(a.loc)
    rows = [(k, v.replace("\r", "\\r").replace("\n", "\\n"), fl)
            for k, v, fl in entries
            if not a.grep or a.grep in k]
    if a.limit:
        rows = rows[:a.limit]
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        out = open(a.out, "w", encoding="utf-8", newline="")
    else:
        out = sys.stdout
        try:
            out.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    w = csv.writer(out, delimiter="\t")
    w.writerow(["key", "value", "flag"])
    w.writerows(rows)
    if a.out:
        out.close()
        print(f"[读取] {a.loc}: 共 {len(entries)} 条，输出 {len(rows)} 行 -> {a.out}")
    else:
        print(f"[读取] {a.loc}: 共 {len(entries)} 条，输出 {len(rows)} 行", file=sys.stderr)


def cmd_roundtrip(a):
    ok_all = True
    for p in a.locs:
        ok, size = roundtrip(p)
        n = len(read_loc(p))
        print(f"{'OK ' if ok else 'FAIL'} {p}: {n} 条 / {size} 字节"
              f"{' 字节级一致 ✓' if ok else ' 不一致 ✗'}")
        ok_all &= ok
    return 0 if ok_all else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("units", help="兵牌文案 TSV + 键映射 -> 二进制 loc")
    p.add_argument("--tsv", required=True, help="兵牌文案_v1.tsv")
    p.add_argument("--map", required=True, help="loc_key_mapping.tsv")
    p.add_argument("--out", required=True, help="输出 .loc 路径")
    p.add_argument("--preview", help="人类可读预览 TSV（简/繁两栏并列）")
    p.add_argument("--script", default="auto",
                   choices=["auto", "asis", "simplified", "traditional"],
                   help="auto=匹配项目约定(繁體)；asis=源文照用(简体)；"
                        "simplified/traditional=OpenCC 转换")
    p.add_argument("--s2t-override", dest="s2t_override",
                   help="覆盖表 TSV：P=词组(简<TAB>繁) N=变体归一(異體<TAB>通行)")
    p.add_argument("--flag", type=int, default=DEFAULT_FLAG, help="条目 flag 字节")
    p.set_defaults(fn=cmd_units)

    p = sub.add_parser("read", help="dump 二进制 loc 为 TSV")
    p.add_argument("--loc", required=True)
    p.add_argument("--out", help="输出 TSV（缺省打印到 stdout）")
    p.add_argument("--limit", type=int)
    p.add_argument("--grep", help="按 key 子串过滤")
    p.set_defaults(fn=cmd_read)

    p = sub.add_parser("roundtrip", help="读入+重编码，字节级比对原文件")
    p.add_argument("--loc", required=True, dest="locs", action="append")
    p.set_defaults(fn=cmd_roundtrip)

    a = ap.parse_args(argv)
    rc = a.fn(a)
    return 0 if rc is None else rc


if __name__ == "__main__":
    sys.exit(main())

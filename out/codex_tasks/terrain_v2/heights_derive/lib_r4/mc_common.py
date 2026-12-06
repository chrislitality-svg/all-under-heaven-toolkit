"""mapcheck 共用读取层：只读 x 包（可加 lakes 包、east 包兜底），按需懒加载各层数据。

坐标约定
- 六角格 (col,row)：2040 x 880，row 从南往北数（map_data / ppd 同此约定）。
- tile 网格 (ty,tx)：1761 x 4080，ty 从北往南（tile_list、snow_mask 同此约定）。tile = 半格。
- 高度像素 (py,px)：7044 x 16320，北在上，每格 8 px，每 tile 4 px。
- 水面 lf_sea_height_map：半分辨率 3522 x 8160，值 x4 后与高度同标尺。
"""
from __future__ import annotations

_AUH_ROOT = __import__("os").environ.get("AUH_ROOT") or str(__import__("pathlib").Path(__file__).resolve().parents[4])  # repo root
import json
import re
import struct
import sys
from functools import cached_property
from pathlib import Path

# vendored for heights_derive r4 from tools/mapcheck/mc_common.py 260c0c6a (12-04, map-assemble: mapcheck edits must not
# break the pinned step). Only ROOT (absolute) and EAST_PACK (archived clone) differ from the original.
ROOT = Path(_AUH_ROOT + "")
MT0 = ROOT / "out/codex_tasks/mt0_baseline/out"
sys.dont_write_bytecode = True
if str(MT0) not in sys.path:
    sys.path.insert(0, str(MT0))

import numpy as np  # noqa: E402
from scipy import ndimage as ndi  # noqa: E402

from mt_lib import Campaign, Packs, tile_family, tile_shape  # noqa: E402
import t1_mapdata as md_format  # noqa: E402
from t2_ppd import PPD_MAGIC, PPD_VERSION  # noqa: E402

MAP = "xiyu_attila_map"
W, H = 2040, 880
TW, TH = 4080, 1761
EAST_COL = 940
FIT = ROOT / "out/build/east_geo_r6/tiles/fitted_sizes.json"
EAST_PACK = ROOT / "out/codex_tasks/terrain_v2/heights_derive/ref/east_v18b_c296feac.pack"
# 高度 -> 世界单位（与 reground11 / measure_baseline.marker_stats 相同）
Z_SCALE = 0.00014161
Z_OFFSET = -0.4987
# 1 高度像素的水平世界长度
PX_WORLD = 1 / (4 * 2.99487)
SEA_LEVEL = 3522
WATER_FAMILIES = ("sea", "water29", "lake09")
RIVER_FAMILIES = ("river", "river_start", "river_mouth", "river_crossing", "lakes")


def tile_to_hex(ty, tx):
    """tile 中心 -> 六角格 (col,row)，row 从南数。"""
    ty, tx = np.asarray(ty), np.asarray(tx)
    c = tx // 2
    r = H - (4 * ty + 2 + 4) // 8
    return np.clip(c, 0, W - 1), np.clip(r, 0, H - 1)


def px_to_hex(py, px):
    py, px = np.asarray(py), np.asarray(px)
    return np.clip(px // 8, 0, W - 1), np.clip(H - (py + 4) // 8, 0, H - 1)


def hex_to_px(c, r):
    return (H - np.asarray(r)) * 8, 8 * np.asarray(c) + 4


def hex_to_tile(c, r):
    return 2 * (H - np.asarray(r)), 2 * np.asarray(c) + 1


def hex_kernel(radius):
    """六角格上的圆形结构元，近似。"""
    y, x = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return (x * x + y * y) <= radius * radius + radius


def clusters(mask, min_size=1, structure=None):
    """连通分量 -> [(size, (rows, cols) 质心, bbox)]，按大小降序。"""
    lab, n = ndi.label(mask, structure=structure)
    if not n:
        return lab, []
    sizes = np.bincount(lab.ravel())
    out = []
    objs = ndi.find_objects(lab)
    for i, sl in enumerate(objs, start=1):
        if sizes[i] < min_size:
            continue
        sub = lab[sl] == i
        yy, xx = np.nonzero(sub)
        out.append(dict(id=i, size=int(sizes[i]), cy=float(yy.mean() + sl[0].start),
                        cx=float(xx.mean() + sl[1].start), sl=sl))
    out.sort(key=lambda d: -d["size"])
    return lab, out


class Context:
    """一个候选包集的只读视图。所有大数组懒加载，避免同时持有多份全分辨率浮点。"""

    def __init__(self, x_pack, lakes=None, east=EAST_PACK):
        paths = [Path(x_pack)]
        if lakes:
            paths.append(Path(lakes))
        if east and Path(east).exists() and Path(east).resolve() != Path(x_pack).resolve():
            paths.append(Path(east))
        self.paths = paths
        self.packs = Packs(paths)
        self.ca = Campaign(self.packs, MAP)

    def close(self):
        self.packs.close()

    # ---------- 逻辑层 ----------
    @cached_property
    def grid(self):
        model = md_format.MapDataModel(md_format.parse_esf(self.packs.read(self.ca.map + "map_data.esf")))
        g = np.frombuffer(model.grid, np.uint8).reshape(H, W, 7)
        self._land_prefix = model.land_prefix()
        self.region_keys = model.keys()
        return g

    @cached_property
    def climate(self):
        """map_data byte3：0 大西洋 1 大陆 2 沙漠 5 东方沙漠 6 地中海。(H,W) row 南起。"""
        return self.grid[:, :, 3].copy()

    @cached_property
    def regions(self):
        g = self.grid
        return g[:, :, 0].astype("u2") + 256 * (g[:, :, 1] & 1).astype("u2")

    @cached_property
    def ppd(self):
        """pathfinding.ppd 每格类型 (H,W)：0/3/4/7 可走，2/5 不可通行，1/8 水。"""
        pack, entry = self.packs.entry(self.ca.map + "pathfinding.ppd")
        f = pack.fh
        f.seek(entry["offset"])
        magic, version, names = struct.unpack("<QIi", f.read(16))
        if (magic, version) != (PPD_MAGIC, PPD_VERSION):
            raise ValueError("Unexpected pathfinding header")
        for _ in range(names):
            n, = struct.unpack("<i", f.read(4))
            f.seek(n, 1)
        w, h = struct.unpack("<HH", f.read(4))
        if (w, h) != (W, H):
            raise ValueError("ppd size")
        cells = np.memmap(pack.path, "u1", "r", f.tell(), (h, w, 8))
        return np.asarray(cells[:, :, 7] >> 4)

    @cached_property
    def impassable(self):
        return np.isin(self.ppd, (2, 5))

    @cached_property
    def walkable(self):
        return np.isin(self.ppd, (0, 3, 4, 7))

    @cached_property
    def water_hex(self):
        return np.isin(self.ppd, (1, 8))

    # ---------- 美术层 ----------
    @cached_property
    def tiles(self):
        t = self.ca.tiles()
        fit = json.loads(FIT.read_text())
        names = t.names
        fams = [tile_family(n) for n in names]
        self.families, inv = np.unique(fams, return_inverse=True)
        self.tile_names = np.asarray(names)
        sizes = np.asarray([fit.get(n) or max(tile_shape(n)) for n in names])
        rec = t.records
        self.t_r, self.t_c = t.rc
        self.t_s = rec["s"]
        self.t_f = inv[rec["s"]]
        self.t_k = sizes[rec["s"]]
        self.t_layer = rec["a"]
        self.t_b = rec["b"]
        self.t_hmin, self.t_hmax = rec["hmin"], rec["hmax"]
        return t

    def fam_ids(self, pred):
        self.tiles
        return np.flatnonzero([pred(f) for f in self.families])

    def ground(self, layer, field="f"):
        """按层画 tile 网格 (TH,TW)：大块先画，小块覆盖。值为 family id 或 climate b；-1 = 无。"""
        self.tiles
        src = {"f": self.t_f, "b": self.t_b}[field]
        out = np.full((TH, TW), -1, np.int16)
        idx = np.flatnonzero(self.t_layer == layer)
        for k in sorted(np.unique(self.t_k[idx]), reverse=True):
            sel = idx[self.t_k[idx] == k]
            if k == 1:
                out[self.t_r[sel], self.t_c[sel]] = src[sel]
            else:
                for i in sel:
                    out[self.t_r[i]:self.t_r[i] + k, self.t_c[i]:self.t_c[i] + k] = src[i]
        return out

    def cover(self, select):
        """布尔 tile 网格：选中记录的足迹（真实尺寸）。"""
        self.tiles
        out = np.zeros((TH, TW), bool)
        for i in np.flatnonzero(select):
            r, c, k = self.t_r[i], self.t_c[i], self.t_k[i]
            out[max(0, r):r + k, max(0, c):c + k] = True
        return out

    @cached_property
    def snow_any(self):
        """所有季节雪罩的并集 (TH,TW) bool。"""
        names = [e["name"] for p in self.packs._packs for e in p.entries
                 if re.search(r"xiyu_attila_map\\snow_mask_\w+\.dds$", e["name"].lower())]
        seen = set()
        out = np.zeros((TH, TW), bool)
        self.snow_seasons = []
        for n in names:
            key = n.lower()
            if key in seen:
                continue
            seen.add(key)
            raw = self.packs.read(n)
            h, w = struct.unpack_from("<II", raw, 12)
            if (h, w) != (TH, TW):
                raise ValueError(f"snow mask size {n}")
            out |= np.frombuffer(raw, np.uint8, TH * TW, 128).reshape(TH, TW) > 0
            self.snow_seasons.append(key.rsplit("\\", 1)[-1])
        return out

    @cached_property
    def height(self):
        """u16 memmap (7044,16320)。"""
        return self.ca.height()

    @cached_property
    def surface(self):
        """u16 memmap (3522,8160)，x4 = 水面高度。"""
        return self.ca.surface()

    def wet_px(self, y0, y1):
        """高度像素行 [y0,y1) 的水体掩码：高度低于水面（x4）或低于海平面基准。"""
        h = np.asarray(self.height[y0:y1])
        s = np.asarray(self.surface[y0 // 2:(y1 + 1) // 2]).repeat(2, 0).repeat(2, 1)
        s = s[(y0 % 2):(y0 % 2) + (y1 - y0), :h.shape[1]]
        return (h.astype("i4") < 4 * s.astype("i4")) | (h < SEA_LEVEL)

    @cached_property
    def height2(self):
        """半分辨率高度 (3522,8160) float32（2x2 平均），每格 4 px，与水面同网格。"""
        h0 = self.height
        out = np.empty((h0.shape[0] // 2, h0.shape[1] // 2), "f4")
        for y in range(0, h0.shape[0], 512):
            b = np.asarray(h0[y:y + 512]).astype("f4")
            out[y // 2:y // 2 + b.shape[0] // 2] = b.reshape(b.shape[0] // 2, 2, -1, 2).mean((1, 3))
        return out

    @cached_property
    def wet2(self):
        """半分辨率水体：高度 < 水面x4 或 < 3522。"""
        return (self.height2 < 4 * np.asarray(self.surface).astype("f4")) | (self.height2 < SEA_LEVEL)

    def angle2(self):
        """半分辨率坡度（度），调用方用完即删。"""
        gy, gx = np.gradient(self.height2)
        k = Z_SCALE / (2 * PX_WORLD)
        return np.degrees(np.arctan(np.hypot(gx, gy) * k)).astype("f4")

    @staticmethod
    def px2_to_hex(y, x):
        """半分辨率像素 -> 六角格。"""
        return np.clip(np.asarray(x) // 4, 0, W - 1), np.clip(H - (np.asarray(y) + 2) // 4, 0, H - 1)

    @cached_property
    def hex_height(self):
        """每格中心高度 (H,W) float32，row 南起。"""
        py, px = hex_to_px(np.arange(W)[None, :], np.arange(H)[:, None])
        return np.asarray(self.height[np.clip(py, 0, self.height.shape[0] - 1), px]).astype("f4")

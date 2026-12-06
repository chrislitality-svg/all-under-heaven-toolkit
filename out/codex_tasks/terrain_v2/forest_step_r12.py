#!/usr/bin/env python3
"""terrain_v2 forest step: regenerate the East Asia tree table on the final heights and water (WM Round-8 recipe).

usage: forest_step.py BASE.pack OUT.pack [--report R.json] [--target 46.3]

Order: heights (cliff-claude) -> water/banks/fords (coast-steps) -> ... -> THIS STEP -> ground_step -> sea -> re-ground.
Only trees.campaign_tree_list changes. Rules (control brief 12-03, MAP_STYLE_V2, WM rules 6 and 8):
  * scope: hex col >= ~1400 (noisy border +-6 hex). Inside it every non-grass tree is regenerated; northern_grass tufts
    are kept where they pass the clearances. Hex 940-1400 keeps its trees except those breaking the clearances.
    West of hex 940: records byte-identical.
  * broadleaf clumps in the lowlands south of the Great Wall, conifers above the tree line and in the north-east/taiga;
  * density: non-grass trees per 1000 land tile cells = vanilla main (46.3 = 61.7 x (1 - 0.249 grass));
  * clumps with glades and feathered edges (1-3 clumps per hex by depth);
  * no tree within 3.1 hex of a settlement main slot, 1.35 of other slots, 1.55 of a road stroke, on water pixels,
    on river decals, within 0.75 hex of the Great Wall / walls, 1.0 of resource props, 0.6 of town props.
  * no tree in the Mogao grotto zone (k48 footprint + 1.5 hex apron south of the face; mogao_clear.json, control 12-03).
Deterministic: the same BASE gives the same OUT bytes (fixed seed, no clock)."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# r10 range flank cells from v2-heights-derive (flank_r1, sha 9cc2f9ac: col,row (row 0 = south),dist_hex 1-4,range_id;
# bodies = logic ppd 2 minus flat obstacles + cliff logic cells, flank = walkable hexes at exact hex BFS distance 1-4)
FLANK_CSV = HERE / "heights_derive/flank_r1/flank_cells.csv"
from look_common import *  # noqa: F401,F403
from forest_recipe_r7 import Fields, Settings, build_forest, region_offsets, _blend  # noqa: E402

VAN_NONGRASS_PER_1K = 46.3      # whole vanilla main map (deserts included): reported, not used for placement
# per-biome targets, non-grass trees per 1000 land tile cells, from vanilla main windows (vanilla_biomes.json):
#   gaul 123, balkans 93, italy 87, anatolia 120 -> monsoon 100; germania 119, caucasus 108 -> north-east 110;
#   taiga_russia 91, scandinavia 83, taiga_baltic 112 -> taiga 90; steppe 34, iran plateau 37 -> steppe/arid 32;
#   high plateau above the tree line -> 4 (desert 0.5)
#   Japan and south/central Korea are mostly forested hills but our heights there are low: own regions at balkans/italy 93
REGIONS = {1: ("monsoon", 100.0), 2: ("north_east", 110.0), 3: ("taiga", 90.0), 4: ("steppe_arid", 32.0), 5: ("highland", 4.0),
           6: ("japan", 93.0), 7: ("korea", 93.0),
           8: ("desert", 3.0)}
WM_Q = HERE / "wm_land_q101.json"
FAM_POOLS = {"light": ("light",), "medium": ("medium",), "dense": ("dense",),
             "warm": ("mediterranean_medium", "mediterranean_dense"),
             "conifer": ("spruce_dense",), "mixed": ("light_spruce_deciduous_mix",)}
GRASS = ("northern_grass",)
KEEP_OUT = (("xiyu_gw", 0.75), ("walls", 0.75), ("resources", 1.0), ("prop", 0.6))


def hex_fields(xm):
    hq = xm.hq[:8 * HR, :8 * HC]
    h = hq.reshape(HR, 8, HC, 8).mean((1, 3), dtype=np.float32)[::-1]
    wet_px = xm.wet_px()
    wet_cell = wet_px.reshape(HR, 8, HC, 8).any((1, 3))[::-1]
    lon, lat = hex_lonlat()
    return h, wet_px, wet_cell, lon, lat


def scope_mask():
    yy, xx = np.indices((HR, HC))
    n = smooth_noise((HR, HC), 12, 7) * 6
    return (xx + n) >= EA_HEX


def land_tile_cells(wet_px, hx0):
    """Land tile cells (4x4 px, any dry px counts as dry share) east of hex hx0: the WM region.py measure."""
    w = wet_px[:, 8 * hx0:]
    return float((~w).sum() / 16.0)


def tree_points(xm):
    """All tree records as rows: model index, record index, hex x, hex y (south-up)."""
    out = []
    for mi, (_, r) in enumerate(xm.trees):
        if len(r):
            hx, hy = xm.coords.tree_to_hex(xm.tree_header, r["x"], r["z"])
            out.append(np.column_stack((np.full(len(r), mi), np.arange(len(r)), hx, hy)))
    return np.concatenate(out)


def clear_violations(P, wet_px, river_hex, road_xy, town_xy, slot_xy, keep_xy, keep_r, st):
    """Boolean per point: True = breaks a clearance or stands on water/river."""
    from scipy.spatial import cKDTree
    xy = P[:, 2:4]
    bad = np.zeros(len(xy), bool)
    for pts, r in ((road_xy, st.road_clear), (town_xy, st.town_clear), (slot_xy, st.slot_clear)):
        if len(pts):
            bad |= cKDTree(pts).query(xy, workers=1)[0] <= r
    if len(keep_xy):
        d, i = cKDTree(keep_xy).query(xy, workers=1)
        bad |= d <= keep_r[i]
    px = np.clip((xy[:, 0] * 8).astype(int), 0, 8 * HC - 1)
    py = np.clip(((HR - xy[:, 1]) * 8).astype(int), 0, 8 * HR - 1)
    bad |= wet_px[py, px]
    hx = np.clip(xy[:, 0].astype(int), 0, HC - 1)
    hy = np.clip(xy[:, 1].astype(int), 0, HR - 1)
    bad |= river_hex[hy, hx]
    return bad


def run(base, out, report=None, target=VAN_NONGRASS_PER_1K, density=1.0):
    st = Settings()
    xm = XMap(base)
    log(f"read {Path(base).name}")
    h_raw, wet_px, wet_cell, lon, lat = hex_fields(xm)
    q = json.loads(WM_Q.read_text())["q"]
    scope = scope_mask()
    ours = h_raw[scope & ~wet_cell]
    src = np.percentile(ours, np.linspace(0, 100, 101))
    src = np.maximum.accumulate(src + np.arange(101) * 1e-3)
    height = np.interp(h_raw, src, q).astype(np.float32)
    slope = (np.hypot(*np.gradient(ndi.gaussian_filter(height, 0.85))) / 8).astype(np.float32)
    F = Fields(height, slope, wet_cell, lon, lat)

    river_tile = xm.layer_cover(7, RIVER_FAMS)
    river_hex = river_tile[:2 * HR].reshape(HR, 2, HC, 2).any((1, 3))[::-1]
    road_xy, road_line = xm.road_points()
    town_xy, slot_xy = xm.settlements()
    mk_xy, mk_name = xm.marker_points()
    keep_xy, keep_r = [], []
    for key, r in KEEP_OUT:
        sel = np.array([isinstance(n, str) and len(n.replace("/", "\\").split("\\")) > 1
                        and n.replace("/", "\\").split("\\")[-2] == key for n in mk_name], bool)
        keep_xy.append(mk_xy[sel]); keep_r.append(np.full(sel.sum(), r))
    mg = json.loads((Path(__file__).with_name("mogao_clear.json")).read_text())
    keep_xy.append(np.array(mg["points"], float)); keep_r.append(np.full(len(mg["points"]), mg["radius_hex"]))
    keep_xy, keep_r = np.concatenate(keep_xy), np.concatenate(keep_r)
    log(f"roads {len(road_xy)} stroke cells, settlements {len(town_xy)} + {len(slot_xy)} slots, keep-out props {len(keep_xy)}, "
        f"river hexes {int(river_hex.sum())}")

    eligible = scope & ~river_hex
    # r5: arid ground zones of ground_step_r5 (Gobi, dry plateau) count as arid for the recipe (look_r2 L04: conifer
    # clumps in the Gobi sand); tile cells -> hex (y south-up)
    from ground_step_r7 import zones as gzones, cell_fields as gcell
    lon_t, lat_t, wet_t, h_t = gcell(xm)
    gz, _ = gzones(lon_t, lat_t, wet_t, h_t, "A")
    arid_t = np.zeros_like(h_t)
    sich_t = np.zeros_like(h_t)
    plat_t = np.zeros_like(h_t)
    for nm_, w_, pals_ in gz:
        if nm_ == "plateau":
            plat_t = np.maximum(plat_t, w_)
        if nm_ == "sichuan":
            sich_t = np.maximum(sich_t, w_)
        if nm_ == "gobi":
            arid_t = np.maximum(arid_t, w_)
        elif nm_ == "plateau":
            arid_t = np.maximum(arid_t, w_ * pals_[1][1])
    yy_, xx_ = np.indices((HR, HC))
    arid_extra = arid_t[np.clip(1760 - 2 * yy_, 0, arid_t.shape[0] - 1), np.clip(2 * xx_, 0, arid_t.shape[1] - 1)]
    arid_extra = np.clip((arid_extra - 0.25) / 0.35, 0, 1).astype(np.float32)
    # r6 (look_r2 L03 成都): basin floor = Sichuan ground zone, low in a 61-hex relief window, gentle slope
    sich = sich_t[np.clip(1760 - 2 * yy_, 0, sich_t.shape[0] - 1), np.clip(2 * xx_, 0, sich_t.shape[1] - 1)]
    bmin = ndi.gaussian_filter(ndi.minimum_filter(height, size=61), 10)
    bmax = ndi.gaussian_filter(ndi.maximum_filter(height, size=61), 10)
    relbig = np.clip((height - bmin) / (bmax - bmin + 2500.0), 0, 1)
    # r7 (look_r6 L03: floor still had a dark block): wider ramp on both terms
    basin_floor = (np.clip((sich - 0.1) / 0.3, 0, 1) * (1 - _blend(relbig, 0.30, 0.50)) * (1 - _blend(slope, 25, 70))).astype(np.float32)
    # r7 (look_r6 L03: rim mountains bare): the plateau edge east of the Tibetan ground zone (Longmen, Qionglai, Daliang,
    #     Hengduan) is forested mountain, not highland; it leaves region 5 and gets treeline relief
    plat = plat_t[np.clip(1760 - 2 * yy_, 0, plat_t.shape[0] - 1), np.clip(2 * xx_, 0, plat_t.shape[1] - 1)]
    rim = ((plat < 0.4) & (lon < 104.5) & (lon > 97.0) & (lat < 34.0) & (height > st.treeline_start)).astype(np.float32)
    rim = ndi.gaussian_filter(rim, 1.5)
    # r6 (look_r2 L04 戈壁): desert (Gobi / dry plateau ground zones) gets its own sparse quota and only near water
    desert = arid_extra > 0.5
    near_water = ndi.distance_transform_edt(~(wet_cell | river_hex)) <= 2.5
    eligible = eligible & ~(desert & ~near_water)
    log(f"r6: basin floor hexes {int((basin_floor > 0.5).sum())}, desert hexes {int(desert.sum())}, desert near water {int((desert & near_water).sum())}")
    log(f"r7: rim hexes {int((rim > 0.5).sum())}, basin floor hexes {int((basin_floor > 0.5).sum())}")
    del lon_t, lat_t, wet_t, h_t, gz, arid_t, sich_t, plat_t
    dry_share = (~wet_px).reshape(HR, 8, HC, 8).mean((1, 3))[::-1]
    land_tc_hex = dry_share * 4
    land_tc = float(land_tc_hex[scope].sum())
    score0, ok, aux = build_forest(F, eligible=eligible, road_xy=road_xy, town_xy=town_xy, slot_xy=slot_xy,
                                   settings=st, count_only=True, arid_extra=arid_extra, basin_floor=basin_floor, rim=rim)
    region = np.zeros((HR, HC), np.int8)
    steppe = ((lat > 41.2) & (lon < 118.2)) | ((lon < 103.5) & (lat > 34.5))
    region[scope] = 1
    region[scope & (aux["north"] > 0.5)] = 2
    region[scope & (lon < 104.5) & (height > st.treeline_start) & (rim < 0.5)] = 5
    region[scope & ((aux["arid"] > 0.5) | steppe) & (region != 5)] = 4
    region[scope & (aux["taiga"] > 0.5)] = 3
    region[scope & desert & (region != 3)] = 8
    region[scope & (region == 1) & (lon >= 129.6)] = 6
    # r9 (canopy windows: 平壤 L07 came out 1.28x Rome because half the window fell in north_east at 0.44): the whole
    #     peninsula south of the Yalu / Tumen line is korea, whatever the north mask says (species still follow it)
    region[scope & np.isin(region, (1, 2)) & (lon >= 124.6) & (lon < 129.6) & (lat < 40.5)] = 7
    # r8 (control 12-04, after look_r6 failed 成都 and 泰加 twice): calibrate CANOPY COVER, not a tree budget.
    #   Vanilla analogue windows (vanilla_canopy.json, measured on our west half by work/vanilla_canopy.py): canopy
    #   share of land hexes, ~95 % of canopy in patches >= 50 hexes, trees on an even grid (nearest neighbour 0.83 hex,
    #   1.1 trees per canopy hex) and one species group per block (species_block 0.7-0.9). r6 had the right canopy but
    #   species drawn per tree (block 0.02) and crowded jittered copies (nn 0.55): speckled clumps in game.
    VC = json.loads((HERE / "vanilla_canopy.json").read_text())
    vmean = lambda *ws: float(np.mean([VC[w]["canopy"] for w in ws]))
    CANOPY = {1: vmean("gaul", "balkans", "italy", "anatolia"), 2: vmean("germania", "caucasus", "taiga_baltic"),
              3: vmean("taiga_russia", "scandinavia", "taiga_baltic"), 4: vmean("steppe", "iran_plateau"), 5: 0.03,
              6: vmean("balkans", "italy"), 7: vmean("balkans", "italy"), 8: 0.01}
    CANOPY[3] *= 0.92   # taiga windows came out 1.19x Moramar with the plain mean (L10 must be within +-15 %)
    # r10: 0.88 (was 0.85) and north_east x1.06: the flank belts draw canopy out of the 泰加 / 东北 plains windows
    CANOPY[2] *= 1.06
    CANOPY[7] *= 0.85   # r9: korea windows (庆州 L08 1.06x, 平壤 L07 1.28x) sit above their Italian analogues
    SPILL = 1.10   # planted hex share per canopy share: towns, farm rings and roads stay open, so plant a little over
    land_h = dry_share > 0.5
    from forest_recipe_r7 import zones as _zones_pre
    Z_pre = _zones_pre(F)
    big_smooth = np.where((aux["taiga"] > 0.5) | np.isin(region, (6, 7)), 2.5, 1.2)
    # r9: 2.5 also in korea / japan (庆州 L08 kept 0.69 of canopy in patches >= 50 at 1.8, vanilla 0.92: ridges
    #     belts, not hillside dots); 1.8 hex elsewhere (was 1.2): vanilla windows hold ~90 % of canopy in patches >= 50 hex (庆州 had 0.77)
    #     farm plains 1.0 (建康 L02 0.95 of canopy in big patches at 1.8, Burdigala 0.82: groves between fields)
    # r10: korea 3.5 and farm plain 2.0 (were 2.5 / 1.0): with clearings, narrow belts only fall apart (庆州 0.67 in
    #      >= 50); vanilla Salona / Burdigala are broad porous patches, so make the outlines broad and let the
    #      clearings and rim bites supply the holes and the groves
    S = np.where(region == 7, ndi.gaussian_filter(score0, 3.5),
                 np.where(big_smooth > 2, ndi.gaussian_filter(score0, 2.5),
                 np.where(Z_pre["agri_plain"], ndi.gaussian_filter(score0, 2.0), ndi.gaussian_filter(score0, 1.8)))).astype(np.float32)
    # rank against the local neighbourhood (sigma 15 hex over eligible land), so every camera-sized window gets its
    # share (vanilla plains like Sirmium carry 0.34 canopy); 30 % of the regional rank kept so mountains still lead
    okf = (ok & scope).astype(np.float32)
    wsum = np.maximum(ndi.gaussian_filter(okf, 15), 1e-3)
    mu = ndi.gaussian_filter(np.where(ok, S, 0) , 15) / wsum
    var = ndi.gaussian_filter(np.where(ok, (S - mu) ** 2, 0), 15) / wsum
    S_loc = (S - mu) / np.sqrt(np.maximum(var, 1e-3))
    sg = (S - S[ok & scope].mean()) / max(float(S[ok & scope].std()), 1e-3)
    # r9: 85 % local (was 70 %): 建康 L02 farm plain got 0.80x Burdigala, the regional rank sent its share to the hills
    S = (0.85 * S_loc + 0.15 * sg).astype(np.float32)
    forest = np.zeros((HR, HC), bool)
    got = {}
    # r10 (control 12-04 on the r9 sheet: solid blobs with smooth hard outlines; vanilla patches are ragged with holes).
    #   Measured on the vanilla windows (work/edge_measure.py): enclosed clearings 3-19 % of the filled patch area,
    #   perimeter (edge sides per canopy hex) 0.57 (taiga) to 1.37 (Burdigala farm plain); no separate edge fade
    #   (work/edge_profile.py: canopy at the outline ~ the interior). Noise-threshold gaps could not separate the two
    #   (they became bites, or got filled as pinholes), so per region:
    #     clearings: round gaps of radius R (x0.7-1.3) placed fully inside the patch until HOLE of it is open
    #     bites:     BITE of the rim hexes (<= 1 hex in) removed where a fine noise is lowest (ragged outline)
    #   the outline is drawn larger by the same share, so canopy per region stays on target.
    # tuned on whole-region perimeter / hole share vs the biome's vanilla windows (work/edge_region.py)
    CLEAR = {1: (0.05, 1.6, 0.50), 2: (0.07, 1.8, 0.40), 3: (0.03, 3.0, 0.45), 6: (0.11, 2.0, 0.12), 7: (0.14, 2.0, 0.05)}
    CLEAR = {1: (0.09, 1.6, 0.85), 2: (0.12, 1.8, 0.40), 3: (0.0, 3.0, 0.45), 6: (0.22, 1.6, 0.04), 7: (0.18, 1.6, 0.05)}
    CLEAR_AGRI = (0.12, 1.6, 0.55)   # farm plain groves (Burdigala holes 0.148, perimeter 1.37)
    bnoise = smooth_noise((HR, HC), 0.8, st.seed + 31)
    # noise-modulated outline (control: ragged edges): hexes near the outline threshold flip with a fine noise, so the
    # boundary frays without cutting patches apart; amplitude per region in score units (S ~ unit spread)
    onoise = smooth_noise((HR, HC), 0.7, st.seed + 51)
    OUTLINE_AMP = {1: 0.85, 2: 0.45, 3: 0.50, 6: 0.15, 7: 0.05}
    # r11: the porous carve now runs on the body masses (solid, wider) instead of the plains, so outlines fray more and
    #     the clearings get a larger share and a 0.9-hex fallback for narrow ridges (庆州 / 奈良 bodies)
    OUTLINE_AMP = {1: 1.8, 2: 0.9, 3: 0.8, 6: 0.1, 7: 0.3}
    # range flank (control 12-04, M3 heights E10 太行 beside the Caucasus): vanilla ranges read as ranges because a dense
    #   belt hugs the impassable body and fades by 4 hex (work/flank_measure.py on the west half: Alps / Caucasus /
    #   Pyrenees canopy at 1 / 2 / 3 / 4 hex = 0.78 / 0.66 / 0.42 / 0.24, 0.04-0.11 beyond 6 hex; species mixed +
    #   broadleaf / warm, conifer ~4 %). Flank hexes are chosen first by that profile inside each region's canopy
    #   budget; the rest of the budget goes to the porous patches below. Forested regions only (not steppe, highland,
    #   desert). Flank cells and their hex distance from FLANK_CSV (heights-derive); fbody stays empty (the bodies are
    #   not flank cells, and every non-flank cell has distance 99).
    _fc = np.loadtxt(FLANK_CSV, delimiter=",", skiprows=1, dtype=np.int64).reshape(-1, 4)
    fdist = np.full((HR, HC), 99.0, np.float32)
    fdist[_fc[:, 1], _fc[:, 0]] = _fc[:, 2]
    fbody = np.zeros((HR, HC), bool)
    del _fc
    FLANK_P = {1: 0.78, 2: 0.66, 3: 0.42, 4: 0.24}
    flank_any = land_h & ~fbody & (fdist <= 4.0) & scope
    opened = np.zeros((HR, HC), bool)
    flank_diag = {}
    agp = Z_pre["agri_plain"]
    # r11 (control 12-04, plains gap): vanilla puts canopy on the impassable bodies (camera windows 0.50-0.77) and the
    #   1-4 hex flanks; passable plains carry 0.0-0.14 (Sirmium 0.07, Lugdunum 0.14, Po 0.006 at 6-15 hex; west strips
    #   0.05-0.09 at 6-15, 0.02-0.05 beyond 15), mostly as groves. Ours had bodies 0.35-0.59 and plains 0.14-0.38. Bodies =
    #   impassable logic of this pack (components >= 20 hex, as mapcheck / work/flank_measure.py); per forested region
    #   the bodies take BODY_T through the porous carve below, the flanks keep their profile, and the plains take PLAIN_T
    #   per distance band as groves at score peaks. Region totals are not held (control: they fall).
    sys.path.insert(0, str(HERE.parents[2] / "tools/mapcheck"))
    from mc_common import Context as _McCtx
    _mc = _McCtx(str(base), east=None)
    body_m = np.asarray(_mc.impassable, bool)[:HR, :HC] & land_h
    _mc.close()
    _lb, _nb = ndi.label(body_m)
    _sb = np.bincount(_lb.ravel()); _sb[0] = 0
    body_m &= (_sb >= 20)[_lb]
    bdist = ndi.distance_transform_edt(~body_m).astype(np.float32)
    BODY_T = {1: 0.60, 2: 0.70, 3: 0.24, 6: 0.62, 7: 0.62}   # taiga: bodies hold bare tops above the treeline
    PBANDS = ((0.0, 6.0), (6.0, 15.0), (15.0, 1e9))
    PLAIN_T = {1: (0.18, 0.07, 0.04), 2: (0.22, 0.18, 0.08), 3: (0.10, 0.05, 0.02), 6: (0.30, 0.07, 0.04), 7: (0.18, 0.07, 0.04)}
    # r12 (M3 r13 verdict 12-04: L01 洛阳 / E10 太行 pass; L06 东北 'round blobs on bare grass, no belts along the
    #     ridges', L10 泰加 'too thin, r12 was more like taiga'). The heights-derive flank cells miss most of this pack's
    #     own bodies in the north (L10 window: hexes 1-4 from a body fell 0.48 -> 0.21), so north_east and taiga get
    #     a flank profile by distance from the pack's bodies (1 hex bands), stronger and wider in the taiga, and plains
    #     back near r12 (NE 6-15 hex 0.31, taiga 0.33); vanilla analogues Lugdunum (dense forest with openings) and
    #     Moramar (one continuous conifer belt). Monsoon / japan / korea keep the r11 plains.
    PB_N = ((0.0, 1.0), (1.0, 2.0), (2.0, 3.0), (3.0, 4.0), (4.0, 6.0), (6.0, 15.0), (15.0, 1e9))
    PBR = {2: PB_N, 3: PB_N}
    # pass 2: L06 window came out 0.40 (r12 0.48, Lugdunum 0.54) at 6-15 hex 0.27: plains up to r12's 0.31-0.36
    PLAIN_T[2] = (0.82, 0.74, 0.64, 0.56, 0.48, 0.36, 0.30)
    CLEAR[2] = (0.17, 1.8, 0.40)   # region holes 0.76x vanilla at 0.12, 0.79x at 0.16
    PLAIN_T[3] = (0.85, 0.80, 0.72, 0.64, 0.52, 0.36, 0.32)
    # control 12-04 on the r13 verdict: taiga bodies to vanilla Moramar 0.50 (the bare-top hole risk was a guess; the
    # shot shows thin taiga as the real fault)
    # 0.50 planned gave 0.66 realised (SPILL 1.10 + flank cells inside the bodies): 0.38 plans Moramar's 0.50 realised
    BODY_T[3] = 0.38
    # 0-6 hex band (vanilla 5-6 hex 0.06-0.29): widened in monsoon / korea / japan so the belts around thin bodies hold
    # together (japan's spine is 2-3 hex wide and has 252 flank hexes; region perimeter 1.37x vanilla at 0.13)
    plain_diag = {}
    eff_t = dict(CANOPY)
    for r_ in REGIONS:
        cells = scope & land_h & (region == r_)
        okc = cells & ok
        n_t = int(round(CANOPY[r_] * SPILL * cells.sum()))
        if n_t <= 0 or not okc.any():
            got[r_] = (0, n_t); continue
        fl_sel = np.zeros((HR, HC), bool)
        if r_ in CLEAR:
            for k_, p_k in FLANK_P.items():
                band = okc & ~fbody & (fdist > k_ - 1) & (fdist <= k_)
                nk = min(int(round(p_k * float((cells & ~fbody & (fdist > k_ - 1) & (fdist <= k_)).sum()))), int(band.sum()))
                if nk > 0:
                    thk = np.partition(S[band], -nk)[-nk]
                    fl_sel |= band & (S >= thk)
            if int(fl_sel.sum()) > n_t:
                thf = np.partition(S[fl_sel], -n_t)[-n_t]
                fl_sel &= S >= thf
        flank_diag[REGIONS[r_][0]] = int(fl_sel.sum())
        n_t_all = n_t
        n_t = max(n_t - int(fl_sel.sum()), 0)
        okc = okc & ~(flank_any & (fdist <= 4.0))
        plain_sel = np.zeros((HR, HC), bool)
        if r_ in BODY_T:
            okp = okc & ~body_m
            # plain canopy next to the flank belt extends it (vanilla 5-6 hex: 0.53-0.97 of it in patches >= 50), farther
            # out it stays in groves at score peaks
            So_p = S + OUTLINE_AMP.get(r_, 0.0) * onoise + 3.0 * np.exp(-np.maximum(bdist - 4.0, 0.0) / 2.0)
            nfl_ = flank_any & (fdist <= 4.0)
            for (lo_, hi_), p_ in zip(PBR.get(r_, PBANDS), PLAIN_T[r_]):
                bm_ = okp & (bdist > lo_) & (bdist <= hi_)
                land_b = float((cells & ~body_m & ~nfl_ & (bdist > lo_) & (bdist <= hi_)).sum())
                nk = min(int(round(p_ * SPILL * land_b)), int(bm_.sum()))
                if nk > 0:
                    thk = np.partition(So_p[bm_], -nk)[-nk]
                    plain_sel |= bm_ & (So_p >= thk)
            okc = okc & body_m
            # leave the carve room to open clearings (at n_t == eligible it returns the bare outline: 庆州 / 奈良 holes 0.01)
            # flank cells (heights-derive's own body) inside this pack's bodies already count as body canopy
            n_t = max(int(round(BODY_T[r_] * SPILL * float((cells & body_m).sum()))) - int((fl_sel & body_m).sum()), 0)
            # monsoon bodies sat at the eligibility limit, so their outline was the smooth eligibility edge (perimeter 0.72x)
            n_t = min(n_t, int((0.75 if r_ == 1 else 0.85) * okc.sum()))
            n_t_all = int(fl_sel.sum()) + n_t + int(plain_sel.sum())
            eff_t[r_] = n_t_all / max(SPILL * float(cells.sum()), 1.0)
            plain_diag[REGIONS[r_][0]] = dict(body_hex=int((cells & body_m).sum()), body_planned=n_t, plain_planned=int(plain_sel.sum()))
        if n_t <= 0 or not okc.any():
            forest |= fl_sel | plain_sel
            got[r_] = (int((forest & cells).sum()), n_t_all); continue
        parts = [(~agp, CLEAR.get(r_, (0.0, 2.0, 0.0)))] + ([(agp, CLEAR_AGRI)] if r_ == 1 else [])
        wts = [float((okc & p_).sum()) + 1.0 for p_, _ in parts]
        loss = float(np.average([c_[0] + 0.3 * c_[2] for _, c_ in parts], weights=wts))

        def carve(n_env, seed_):
            """outline of n_env hexes, then clearings + rim bites; returns (outline, opened)"""
            rng_r = np.random.default_rng(seed_)
            n_env = min(int(n_env), int(okc.sum()))
            So = S + OUTLINE_AMP.get(r_, 0.0) * onoise
            if okc.sum() <= n_env:
                env = okc.copy()
            else:
                th = np.partition(So[okc], -n_env)[-n_env]
                env = okc & (So >= th)
            op = np.zeros((HR, HC), bool)
            if int(env.sum()) <= n_t:
                return env, op
            din = ndi.distance_transform_edt(env)
            for part_, (hole_, rad_, bite_) in parts:
                envp = env & part_
                need = int(round(hole_ * float(envp.sum())))
                done = 0
                # narrow patches (洛阳, 庆州) have no room for the full radius: fall back to smaller clearings
                for rad_k in (rad_, 0.75 * rad_, 1.2, 0.9):
                    if done >= need:
                        break
                    # the 0.9-hex fallback only inside ridges >= 2 hex deep, so it does not cut narrow ones apart
                    cy, cx = np.nonzero(envp & (din >= max(rad_k + 0.5, 2.0 if rad_k < 1.0 else 0.0)) & ~op)
                    for o_ in rng_r.permutation(len(cy)):
                        if done >= need:
                            break
                        y0, x0 = int(cy[o_]), int(cx[o_])
                        rr = rad_k * rng_r.uniform(0.8, 1.2)
                        k = int(np.ceil(rr))
                        ys, xs = slice(max(y0 - k, 0), min(y0 + k + 1, HR)), slice(max(x0 - k, 0), min(x0 + k + 1, HC))
                        gy_, gx_ = np.mgrid[ys, xs]
                        disk = ((gy_ - y0) ** 2 + (gx_ - x0) ** 2 <= rr * rr) & envp[ys, xs] & (din[ys, xs] >= 1.5)
                        if op[ys, xs][disk].any():
                            continue
                        op[ys, xs] |= disk
                        done += int(disk.sum())
                # bites only on the rim of thick parts (>= 4 hex deep within 2 hex): biting thin belts cut them apart
                rim_ = envp & (din <= 1.0) & (ndi.maximum_filter(din, size=5) >= 4.0)
                nb = int(round(bite_ * float(rim_.sum())))
                if nb > 0:
                    bth = np.partition(bnoise[rim_], nb - 1)[nb - 1]
                    op |= rim_ & (bnoise <= bth)
            return env, op

        # two passes: narrow patches take fewer clearings than planned, so the second outline uses the share actually
        # opened in the first (otherwise canopy drifts above target: korea 1.17x)
        env, op = carve(round(n_t / (1.0 - loss)), st.seed + 41 + r_)
        got_loss = float(op.sum()) / max(float(env.sum()), 1.0)
        if env.sum() > n_t and 0.0 < got_loss < 0.9:
            env, op = carve(round(n_t / (1.0 - got_loss)), st.seed + 41 + r_)
        opened |= op
        env = env & ~op
        forest |= env | fl_sel | plain_sel
        got[r_] = (int((forest & cells).sum()), n_t_all)
    # 成都 (control item 3): basin floor <= 15 % canopy; ring 3-8 hex outward from the floor edge >= 60 % (r8: 3-12, the
    # Longmen / Qionglai fronts NW of the city start 5-15 hex out), measured on
    # an explicit floor mask (Sichuan ground zone x low in the 61-hex relief window), not inferred from relief alone
    fl = basin_floor > 0.4
    lab_, n_ = ndi.label(fl)
    if n_:
        szs = np.bincount(lab_.ravel()); szs[0] = 0
        fl = np.isin(lab_, np.flatnonzero(szs >= 60))
    dout = ndi.distance_transform_edt(~fl)
    ring_all = (dout >= 3) & (dout <= 12) & scope & land_h & ~fl
    # the rim hills reach above the generic treeline (Longmen / Qionglai): there only towns, roads, slots and water
    # stay open, so take the recipe's eligibility again with the treeline lifted
    from dataclasses import replace as _dc_replace
    _, ok_nt, _ = build_forest(F, eligible=eligible, road_xy=road_xy, town_xy=town_xy, slot_xy=slot_xy,
                               settings=_dc_replace(st, treeline_end=1e9, treeline_start=1e9 - 1), count_only=True,
                               arid_extra=arid_extra, basin_floor=basin_floor, rim=rim)
    ring = ring_all & ok_nt
    diag_ring = dict(ring_land=int(ring_all.sum()), ring_ok=int((ring_all & ok).sum()), ring_ok_no_treeline=int(ring.sum()))
    floor_ok = fl & ok & land_h
    if floor_ok.any():
        cap = int(0.12 * (fl & land_h).sum())
        cur_ = forest & floor_ok
        if cur_.sum() > cap:
            th = np.partition(S[cur_], -max(cap, 1))[-max(cap, 1)]
            forest &= ~(floor_ok & (S < th))
    if ring.any():
        need = int(ring.sum())   # every eligible rim hex: towns, roads, rivers and crags already leave ~37 % of the ring open
        th = np.partition(S[ring], -need)[-need]
        forest |= ring & (S >= th)
    # belts: drop specks (forested regions only)
    belt = np.isin(region, (1, 2, 3, 6, 7))
    lab_, n_ = ndi.label(forest & belt, structure=np.ones((3, 3)))
    if n_:
        szs = np.bincount(lab_.ravel()); small = szs < 12; small[0] = False   # r9: 12 (was 6)
        # farm plains keep small groves (建康 L02 had 0.97 of canopy in big patches, Burdigala 0.82): 4 hex there
        agri_ = Z_pre["agri_plain"] if "agri_plain" in Z_pre else np.zeros((HR, HC), bool)
        sp_ = np.zeros(len(szs), bool)
        sp_[np.unique(lab_[agri_ & (lab_ > 0)])] = True
        small = np.where(sp_, szs < 4, small); small[0] = False
        # r10: korea / japan drop patches < 20 hex (庆州 kept 0.84x Salona's share in patches >= 50 at 12)
        kj_ = np.zeros(len(szs), bool)
        kj_[np.unique(lab_[np.isin(region, (6, 7)) & (lab_ > 0)])] = True
        small = np.where(kj_, szs < 20, small); small[0] = False
        # r11: groves that touch no body and no flank are plain groves (vanilla Sirmium: 0.93 of plain canopy in < 12)
        nb_ = np.zeros(len(szs), bool)
        nb_[np.unique(lab_[(body_m | (fdist <= 4.0)) & (lab_ > 0)])] = True
        small = np.where(~nb_ & ~kj_ & ~sp_, szs < 12, small); small[0] = False   # farm-plain groves keep the 4-hex rule
        forest &= ~small[lab_]
    # r11 bridge: fragments < 50 hex sitting 1-2 hex from other forest are joined through eligible gap cells (vanilla
    #     body + flank forest is continuous; ours broke into near-touching pieces around small bodies: 平壤 / 洛阳 / 奈良
    #     windows lost 0.1-0.2 of their share in patches >= 50). Opened clearings stay open.
    lab_, n_ = ndi.label(forest & belt, structure=np.ones((3, 3)))
    if n_:
        szs = np.bincount(lab_.ravel()); smallp = (szs < 50); smallp[0] = False
        near_small = ndi.maximum_filter(smallp[lab_], size=3)
        bridge = ndi.binary_closing(forest, structure=np.ones((3, 3)), iterations=1) & ~forest & near_small & ok & belt & ~opened
        forest |= bridge
    # r10: fill only natural pinholes (<= 3 hex, none of them opened above); the opened clearings stay
    holes = ndi.binary_fill_holes(forest) & ~forest & belt & ok
    lab_, n_ = ndi.label(holes)
    if n_:
        szs = np.bincount(lab_.ravel()); tiny = szs <= 3; tiny[0] = False
        tiny[np.unique(lab_[opened & (lab_ > 0)])] = False
        forest |= tiny[lab_]
    # gate a) compares planted canopy with this: per forested region the final mask's share (after the 成都 ring, specks,
    # bridges and pinholes) / SPILL; the plan per band is checked by gate g) instead
    for r_ in BODY_T:
        cells_ = scope & land_h & (region == r_)
        eff_t[r_] = float((forest & cells_).sum()) / max(SPILL * float(cells_.sum()), 1.0)
    diag = dict(canopy_target={REGIONS[r_][0]: round(eff_t[r_], 3) for r_ in REGIONS}, flank_hex=flank_diag, plain=plain_diag,
                forest_hex={REGIONS[r_][0]: got[r_] for r_ in REGIONS},
                chengdu=dict(floor_hex=int((fl & land_h).sum()), floor_forest=int((forest & fl & land_h).sum()),
                             ring_hex=int(ring.sum()), ring_forest=int((forest & ring).sum()), **diag_ring))
    # even lattice (hex packing, nearest neighbour SP), one tree per site, small jitter
    SP = 0.98
    rng_l = np.random.default_rng(st.seed + 808)
    gy = np.arange(0.3, HR, SP * 0.8660254)
    pts_ = []
    for k_, y_ in enumerate(gy):
        x_ = np.arange(0.3 + (SP / 2 if k_ % 2 else 0), HC, SP)
        yi, xi = int(y_), x_.astype(int)
        m_ = forest[yi, np.clip(xi, 0, HC - 1)]
        if m_.any():
            pts_.append(np.column_stack((x_[m_], np.full(int(m_.sum()), y_))))
    pts = np.concatenate(pts_) + rng_l.uniform(-0.12, 0.12, (sum(len(p) for p in pts_), 2))
    # species in blocks (vanilla species_block ~0.8): one group per hex from smooth fields
    # r9: sigma 6 (was 4): 东北 L06 species_block 0.57 vs Lupfurdum 0.92
    n1 = smooth_noise((HR, HC), 6.0, st.seed + 11); n2 = smooth_noise((HR, HC), 6.0, st.seed + 12)
    tg, no = aux["taiga"] > 0.5, aux["north"] > 0.5
    hs = np.where(n2 < -0.55, "light", np.where(n2 > 0.70, "dense", "medium")).astype(object)
    warm = (lat < 27.5) & (n1 > 0.25 - 0.9 * (1 - _blend(lat, 23.5, 27.0)))
    hs = np.where(warm, "warm", hs)
    hs = np.where(no & ~tg, np.where(n1 > 0.35, "conifer", np.where(n1 > -0.35, "mixed", hs)), hs)
    hs = np.where(tg, np.where(n1 > -0.45, "conifer", "mixed"), hs)
    hs = np.where(region == 5, "conifer", hs)
    hs = np.where(np.isin(region, (4, 8)), np.where(n2 > 0, "medium", "light"), hs)
    yi = np.clip(pts[:, 1].astype(int), 0, HR - 1); xi = np.clip(pts[:, 0].astype(int), 0, HC - 1)
    style = hs[yi, xi].astype(str)
    preg = region[yi, xi]
    # 成都 check on canopy (land hex with a planted tree within 0.6 hex): floor <= 15 %, ring 3-8 hex >= 60 %
    from scipy.spatial import cKDTree as _KD
    _t = _KD(pts)
    _yy, _xx = np.nonzero(fl | ring_all)
    _d, _ = _t.query(np.column_stack((_xx + 0.5, _yy + 0.5)), distance_upper_bound=0.6)
    _can = np.zeros((HR, HC), bool); _can[_yy, _xx] = _d < 0.6
    diag["chengdu"]["floor_canopy"] = round(float(_can[fl & land_h].mean()), 3) if (fl & land_h).any() else None
    diag["chengdu"]["ring_canopy_all_land"] = round(float(_can[ring_all].mean()), 3) if ring_all.any() else None
    diag["chengdu"]["ring_land_hex"] = int(ring_all.sum())
    from forest_recipe_r7 import zones as recipe_zones
    Z = recipe_zones(F)
    diag["styles"] = dict(Counter(style.tolist()))
    log("r12 canopy: " + ", ".join(f"{REGIONS[r_][0]} {got[r_][0]}/{got[r_][1]}" for r_ in REGIONS) + f"; 成都 {diag['chengdu']}; points {len(pts)}")
    # build records ------------------------------------------------------------------------------------------
    a, b = tree_ground_line(xm)
    rng = np.random.default_rng(st.seed + 1)
    names = [n for n, _ in xm.trees]
    fam = np.array([tree_family(n) for n in names])
    pools = {k: np.flatnonzero(np.isin(fam, v)) for k, v in FAM_POOLS.items()}
    missing = [k for k, v in pools.items() if not len(v)]
    if missing:
        raise SystemExit(f"tree table lacks model families {missing}")
    mid = np.empty(len(pts), int)
    for k, pool in pools.items():
        sel = style == k
        mid[sel] = rng.choice(pool, int(sel.sum()))
    tx, tz = xm.coords.hex_to_tree(xm.tree_header, pts[:, 0], pts[:, 1])
    px = np.clip((pts[:, 0] * 8).astype(int), 0, 8 * HC - 1)
    py = np.clip(((HR - pts[:, 1]) * 8).astype(int), 0, 8 * HR - 1)
    new = np.zeros(len(pts), TREE)
    new["x"], new["z"] = tx, tz
    new["y"] = (a * xm.hq[py, px].astype(float) + b).astype(np.float32)
    attrs = np.zeros((len(pts), 3), np.uint8)
    attrs[:, 1] = rng.integers(0, 6, len(pts))
    attrs[:, 2] = 15
    new["attrs"] = attrs.view("V3").ravel()

    # old records: decide keep / drop ------------------------------------------------------------------------
    P = tree_points(xm)
    in_scope = scope[np.clip(P[:, 3].astype(int), 0, HR - 1), np.clip(P[:, 2].astype(int), 0, HC - 1)]
    east = P[:, 2] >= WEST_HEX
    is_grass = np.isin(fam[P[:, 0].astype(int)], GRASS)
    bad = clear_violations(P, wet_px, river_hex, road_xy, town_xy, slot_xy, keep_xy, keep_r, st)
    drop = east & ((in_scope & ~is_grass) | bad)
    # new records breaking a clearance (jitter onto water pixel, prop keep-out) are dropped too
    Pn = np.column_stack((mid, np.zeros(len(pts)), pts))
    bad_new = clear_violations(Pn, wet_px, river_hex, road_xy, town_xy, slot_xy, keep_xy, keep_r, st)
    log(f"old trees: {len(P)}; dropped {int(drop.sum())} (in-scope non-grass {int((east & in_scope & ~is_grass).sum())}, "
        f"clearance breaks {int((east & bad).sum())}); new {len(pts)}, of which {int(bad_new.sum())} dropped at the clearance check")
    keep_new = ~bad_new
    models = []
    regrounded = 0
    for mi, (n, r) in enumerate(xm.trees):
        rows = P[:, 0] == mi
        keep_old = np.array(r[~drop[rows]], TREE) if len(r) else np.asarray(r, TREE)
        if len(keep_old):
            # every kept east tree goes onto the ground line at this pack's heights (mapcheck D5b: floating > +1.5)
            hx, hy = xm.coords.tree_to_hex(xm.tree_header, keep_old["x"], keep_old["z"])
            ea = hx >= WEST_HEX
            if ea.any():
                kx = np.clip((hx[ea] * 8).astype(int), 0, 8 * HC - 1)
                ky = np.clip(((HR - hy[ea]) * 8).astype(int), 0, 8 * HR - 1)
                keep_old["y"][ea] = (a * xm.hq[ky, kx].astype(float) + b).astype(np.float32)
                regrounded += int(ea.sum())
        add = new[keep_new & (mid == mi)]
        models.append((n, np.concatenate([np.asarray(keep_old, TREE), add]) if len(add) else np.asarray(keep_old, TREE)))
    raw = encode_trees(xm.tree_header, models)
    sha = write_pack(base, out, {TREE_LIST: raw})
    log(f"wrote {out} sha256 {sha[:8]}; re-grounded {regrounded} kept east trees")

    # report ------------------------------------------------------------------------------------------------
    kept_style = style[keep_new]
    land_tc_ea = land_tc
    fam_counts = Counter()
    for n, r in models:
        hx, hy = xm.coords.tree_to_hex(xm.tree_header, r["x"], r["z"])
        sc = scope[np.clip(hy.astype(int), 0, HR - 1), np.clip(hx.astype(int), 0, HC - 1)] & (hx >= WEST_HEX)
        fam_counts[tree_family(n)] += int(sc.sum())
    tot = sum(fam_counts.values())
    grass = sum(fam_counts[g] for g in GRASS)
    rep = dict(density_scale=density, base=str(base), base_sha256=file_sha(base), out=str(out), out_sha256=sha, settings=st.__dict__,
               scope_land_tile_cells=round(land_tc_ea), target_nongrass_per_1k=target,
               nongrass_per_1k=round(1000 * (tot - grass) / land_tc_ea, 1), all_per_1k=round(1000 * tot / land_tc_ea, 1),
               family_pct={k: round(100 * v / tot, 1) for k, v in fam_counts.most_common()},
               dark_conifer_pct=round(100 * (fam_counts["spruce_dense"] + fam_counts["light_spruce_deciduous_mix"]) / tot, 1),
               dark_conifer_pct_nongrass=round(100 * (fam_counts["spruce_dense"] + fam_counts["light_spruce_deciduous_mix"]) / max(tot - grass, 1), 1),
               new_styles=dict(Counter(kept_style.tolist())), ground_line=[a, b], diag=diag,
               dropped_old=int(drop.sum()), new_dropped_clearance=int(bad_new.sum()), regrounded_east=regrounded)
    if report:
        dump(report, rep)
        np.savez_compressed(Path(report).with_suffix(".npz"), forest=forest, region=region, scope=scope, height=height, slope=slope,
                            wet_cell=wet_cell, river_hex=river_hex, basin_floor_mask=fl, basin_ring=ring_all, lon=lon.astype("f4"), lat=lat.astype("f4"),
                            canopy_target=np.array([eff_t.get(i, 0.0) for i in range(9)], np.float32), body=body_m, body_dist=np.minimum(bdist, 255).astype(np.uint8),
                            flank_body=fbody, flank_dist=np.minimum(np.ceil(fdist), 255).astype(np.uint8),
                            **{f"zone_{k}": v for k, v in Z.items()})
    print(json.dumps({k: rep[k] for k in ("out_sha256", "nongrass_per_1k", "all_per_1k", "dark_conifer_pct",
                                          "dark_conifer_pct_nongrass", "family_pct")}, ensure_ascii=False))
    print("FOREST_STEP_DONE")
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--target", type=float, default=VAN_NONGRASS_PER_1K)
    ap.add_argument("--density", type=float, default=1.0, help="scale on the per-biome vanilla targets (A=1.0, B=0.7)")
    a = ap.parse_args()
    run(a.base, a.out, a.report, a.target, a.density)


if __name__ == "__main__":
    main()

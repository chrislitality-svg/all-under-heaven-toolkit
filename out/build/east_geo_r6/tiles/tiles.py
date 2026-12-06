"""terrain.tile_list reader/writer + east extension for the Attila campaign map.

Format (main_attila_map, version 11), all little endian:
  header 76 bytes
    u32[0]  11            version
    u32[1]  N             record count
    u32[2..3] 0
    f32[4..7] 1.0, 1.0, 500.0, 1.333
    u32[8]  0
    u32[9]  2032          tile-grid width  (cells, 2 per hex column)
    u32[10] 1441          tile-grid height (cells)
    u32[11] 1016          hex width
    u32[12] 720           hex height
    u32[13] 0
    f32[14] -1441.0       (= -grid height)
    i32[15..18] bounds    min(c-K), min(r-K), max(c+K), max(r+K) over all records (K = tile extent)
  u8 1, u32 string count, strings (u16 len + ascii)
  N records x 19 bytes: i32 string, u32 pos = row<<16 | col, u8 flags, u8 layers, u8 climate,
                        f32 hmin, f32 hmax
See README.md for the semantics.
"""
import os
import re, struct
import numpy as np

REC_DT = np.dtype([('s', '<i4'), ('pos', '<u4'), ('f', 'u1'), ('a', 'u1'), ('b', 'u1'),
                   ('hmin', '<f4'), ('hmax', '<f4')])
HEIGHT_DILATE_PX = 9      # footprint [4r, 4(r+K)) grown by this many height pixels on every side
PX_PER_CELL = 4
OLD_COLS = 2032
SKIP = 255
VANILLA_TOUCHED_PX = 7600         # height_px columns (4 per tile cell, 8 per hex col, as hq.npy) from which build_terrain.py may have changed vanilla heights: hex col 950, west of any BLEND_COL used
ROWS = 1441

BIOMES = ['water', 'sand_desert', 'gravel_desert', 'steppe', 'alpine_meadow', 'bare_rock',
          'snow', 'forest', 'oasis_farmland', 'cold_plateau',
          'farm_north', 'farm_south', 'loess', 'temperate_wood', 'subtropical', 'taiga']

# donor rules: folders allowed in the a=6 (detail) layer, climate codes, cell elevation range
# (u16 units, mean of the 4x4 height pixels), optional donor box (r0, r1, c0, c1), window size.
DONORS = {
    0: dict(folders={'sea'}, need_a1={'sea'}, wins=(16, 12, 8)),
    1: dict(folders={'sand_01', 'sand_02'}, climates={1}),
    2: dict(folders={'mud_01', 'mud_02', 'sand_03', 'sand_04'}, climates={4, 6}),
    3: dict(folders={'grass_02', 'grass_03', 'grass_04'}, box=(150, 700, 1500, 2032)),
    4: dict(folders={'grass_03', 'grass_04', 'grass_05', 'grass_06', 'grass_07'}, hmin=19000),
    5: dict(folders={'mud_01', 'mud_02', 'mud_03', 'mud_04', 'sand_06', 'sand_07'}, hmin=24000),
    6: dict(folders={'mud_01', 'mud_02', 'mud_03', 'mud_04'}, hmin=25000),
    7: dict(folders={'grass_05', 'grass_06', 'grass_07'}, climates={5}),
    8: dict(folders={'farmland_mediterranean', 'farmland_northern'}, wins=(12, 8), thr=(0.75, 0.6, 0.45, 0.3)),
    9: dict(folders={'mud_03', 'mud_04', 'grass_03', 'grass_04'}, climates={3, 6}, hmin=19000),
    10: dict(folders={'farmland_northern'}, wins=(12, 8), thr=(0.75, 0.6, 0.45, 0.3)),
    11: dict(folders={'farmland_mediterranean'}, climates={3}, wins=(12, 8), thr=(0.75, 0.6, 0.45, 0.3)),
    12: dict(folders={'mud_03', 'mud_04'}, climates={3}),
    13: dict(folders={'grass_03', 'grass_04'}, climates={5}),
    14: dict(folders={'grass_01', 'grass_02'}),
    15: dict(folders={'grass_06', 'grass_07'}, climates={5}, box=(0, 330, 400, 2032)),
}
FALLBACK = {0: [], 1: [2], 2: [1], 3: [9], 4: [3], 5: [6, 9], 6: [5, 9], 7: [4, 3], 8: [3], 9: [5, 3], 10: [8], 11: [8], 12: [9], 13: [7], 14: [7], 15: [7]}


# tile folder -> group (used for the report / tile_classes.json)
GROUPS = [
    (r'^sea$', 'sea (open-water bed, layers 1/3/6)'),
    (r'^sea_coast$', 'coast decal'),
    (r'^lakes$', 'lake decal (fixed shape)'),
    (r'^(river|river_start|river_mouth|river_crossing)$', 'river decal'),
    (r'^roads_climate$', 'road decal'),
    (r'^cliff_custom$', 'cliff decal'),
    (r'_mountains$', 'mountain decal (rock)'),
    (r'^grass_0[1-8]$', 'grassland / steppe / forest floor'),
    (r'^mud_0[1-4]$', 'bare earth / dry steppe / rock ground'),
    (r'^sand_0[1-8]$', 'desert sand / gravel'),
    (r'^farmland_', 'farmland'),
    (r'^swamp_', 'swamp / wetland decal'),
    (r'.*', 'special (dam etc.)'),
]


def classify(path):
    f = folder(path)
    for pat, g in GROUPS:
        if re.search(pat, f): return g


# ----------------------------------------------------------------------------------------- io
def read_tile_list(path):
    b = open(path, 'rb').read()
    hdr = bytearray(b[:76])
    assert struct.unpack_from('<I', b, 0)[0] == 11, 'unexpected version'
    n = struct.unpack_from('<I', b, 4)[0]
    o = 76
    assert b[o] == 1
    ns = struct.unpack_from('<I', b, o + 1)[0]
    o += 5
    strs = []
    for _ in range(ns):
        L = struct.unpack_from('<H', b, o)[0]
        strs.append(b[o + 2:o + 2 + L].decode('ascii'))
        o += 2 + L
    table = b[76:o]
    rec = np.frombuffer(b, REC_DT, count=n, offset=o).copy()
    assert o + n * 19 == len(b), 'trailing bytes'
    return hdr, table, strs, rec


def write_tile_list(path, hdr, table, rec):
    hdr = bytearray(hdr)
    struct.pack_into('<I', hdr, 4, len(rec))
    with open(path, 'wb') as f:
        f.write(bytes(hdr)); f.write(table); f.write(np.ascontiguousarray(rec, REC_DT).tobytes())


def tile_size(path):
    """square extent K (cells) of a tile: max(N, M) of the 'NxM' folder; None for unsized decals."""
    m = re.match(r'^(\d+)x(\d+)', path.split('\\')[4])
    return max(int(m.group(1)), int(m.group(2))) if m else None


def folder(path):
    return path.split('\\')[3]


def rc(rec):
    p = rec['pos'].astype(np.int64)
    return p >> 16, p & 0xffff


# ------------------------------------------------------------------------------------ heights
def record_heights(height_px, r, c, K, dilate=HEIGHT_DILATE_PX):
    """(hmin, hmax) as float32 u16/65535 over the footprint [4r, 4(r+K)) x [4c, 4(c+K)) grown by
    `dilate` px on every side and clipped to the map (edge padding == clipping for min/max)."""
    from scipy import ndimage
    hmin = np.zeros(len(r), np.float32); hmax = np.zeros(len(r), np.float32)
    if not len(r): return hmin, hmax
    c0 = max(0, int(c.min()) * PX_PER_CELL - dilate)
    pad = dilate + PX_PER_CELL * int(K.max())
    sp = np.pad(height_px[:, c0:], pad, mode='edge')
    for k in np.unique(K):
        m = K == k
        size = PX_PER_CELL * int(k) + 2 * dilate
        org = -(size // 2)
        y = PX_PER_CELL * r[m] - dilate + pad
        x = PX_PER_CELL * c[m] - c0 - dilate + pad
        hmin[m] = ndimage.minimum_filter(sp, size=size, origin=org)[y, x].astype(np.float64) / 65535.0
        hmax[m] = ndimage.maximum_filter(sp, size=size, origin=org)[y, x].astype(np.float64) / 65535.0
    return hmin, hmax


# ------------------------------------------------------------------------------- vanilla maps
class Vanilla:
    def __init__(self, strs, rec, height_px):
        self.strs, self.rec = strs, rec
        self.K = np.array([tile_size(s) or 0 for s in strs])
        self.fold = np.array([folder(s) for s in strs])
        self.r, self.c = rc(rec)
        self.cell = {}
        for a in (1, 6):
            idx = np.full((ROWS, OLD_COLS), -1, np.int64)
            for j in np.where(rec['a'] == a)[0]:
                k = self.K[rec['s'][j]]
                idx[self.r[j]:self.r[j] + k, self.c[j]:self.c[j] + k] = j
            self.cell[a] = idx
        c6 = self.cell[6]; ok = c6 >= 0
        self.F6 = np.where(ok, self.fold[rec['s'][np.maximum(c6, 0)]], '')
        self.F1 = np.where(self.cell[1] >= 0, self.fold[rec['s'][np.maximum(self.cell[1], 0)]], '')
        self.B6 = np.where(ok, rec['b'][np.maximum(c6, 0)], 255)
        h = height_px[:ROWS * 4, :OLD_COLS * 4].astype(np.float32)
        self.hc = h.reshape(ROWS, 4, OLD_COLS, 4).mean(axis=(1, 3))
        self.covered = (self.cell[1] >= 0) & (self.cell[6] >= 0)
        # (folder, size) -> string index (the 'aa' variant)
        self.lookup = {}
        for i, s in enumerate(strs):
            k = tile_size(s)
            if k and s.endswith('\\aa'):
                self.lookup.setdefault((folder(s), k), i)

    def donor_mask(self, spec):
        m = np.isin(self.F6, list(spec['folders']))
        if 'need_a1' in spec: m &= np.isin(self.F1, list(spec['need_a1']))
        if 'climates' in spec: m &= np.isin(self.B6, list(spec['climates']))
        if 'hmin' in spec: m &= self.hc >= spec['hmin']
        if 'box' in spec:
            r0, r1, c0, c1 = spec['box']; bm = np.zeros_like(m); bm[r0:r1, c0:c1] = True; m &= bm
        return m

    def donor_windows(self, spec, rng, max_n=400, min_n=12):
        """donor windows (y, x) of size W whose cells mostly satisfy the rule, with the dominant
        a=6 folder of each window (used to keep neighbouring blocks visually consistent).
        Tries the largest window / strictest threshold first and relaxes until >= min_n
        non-overlapping windows exist."""
        m = self.donor_mask(spec) & self.covered
        ii = np.pad(m.astype(np.int64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        best = (spec.get('wins', (32,))[-1], [], [], None)
        for thr in spec.get('thr', (0.95, 0.85, 0.7)):
            for W in spec.get('wins', (32, 24, 16)):
                frac = (ii[W:, W:] - ii[:-W, W:] - ii[W:, :-W] + ii[:-W, :-W]) / float(W * W)
                ys, xs = np.where(frac[::2, ::2] >= thr)
                ys, xs = ys * 2, xs * 2
                picked = []
                for o in rng.permutation(len(ys)):
                    y, x = ys[o], xs[o]
                    if all(abs(y - py) >= W // 2 or abs(x - px) >= W // 2 for py, px in picked[-300:]):
                        picked.append((int(y), int(x)))
                    if len(picked) >= max_n: break
                if len(picked) > len(best[1]): best = (W, picked, None, thr)
                if len(picked) >= min_n: break
            if len(best[1]) >= min_n: break
        W, picked, _, thr = best
        dom = []
        for y, x in picked:
            f, n = np.unique(self.F6[y:y + W, x:x + W], return_counts=True)
            dom.append(f[n.argmax()])
        return W, picked, dom, thr


# ------------------------------------------------------------------------------- the cloning
def _emit_square_pieces(cells, anchor, K, emit):
    """cover `cells` (set of (r,c) inside the K-square at anchor) with aligned power-of-two squares."""
    ar, ac = anchor
    size = 1
    while size * 2 <= K: size *= 2
    todo = set(cells)
    while todo and size >= 1:
        for (y, x) in sorted(todo):
            if (y, x) not in todo: continue
            oy, ox = (y - ar) // size * size + ar, (x - ac) // size * size + ac
            sq = [(oy + i, ox + j) for i in range(size) for j in range(size)]
            if all(p in todo for p in sq):
                emit(oy, ox, size)
                todo.difference_update(sq)
        size //= 2


def _smooth_noise(shape, scale, rng):
    from scipy import ndimage
    g = rng.random((shape[0] // scale + 3, shape[1] // scale + 3))
    z = ndimage.zoom(g, scale, order=3)[:shape[0], :shape[1]]
    return (np.argsort(np.argsort(z.ravel())) / z.size).reshape(shape)   # uniform in [0,1)


def clone_layers(V, biome, rng, log=print, style_scale=96, col0=OLD_COLS):
    """New records (heights not yet filled) covering every new cell exactly once in layer a=1
    and once in layer a=6.

    The new area is cut into W x W blocks per biome; every block gets a donor window of that
    biome. Donor tiles whose anchor lies in the window are copied whole (they may spill into the
    next block) when their footprint is free, inside the grid and entirely of that biome. Cells
    left over are filled with power-of-two pieces of the donor tile that covers them (same
    folder/rotation/climate). Donor windows are grouped by dominant folder and a smooth noise
    field picks the group, so neighbouring blocks share a ground texture."""
    NR, NC = biome.shape
    out = []                                           # (s, r, c, f, a, b)

    def piece_string(fold, size):
        while size >= 1:
            if (fold, size) in V.lookup: return V.lookup[(fold, size)], size
            size //= 2
        raise KeyError(fold)

    pools = {}
    for k in np.unique(biome):
        k = int(k)
        if k == SKIP: continue                         # cells another layer owns (the vanilla dissolve in extend_tile_list)
        for kk in [k] + FALLBACK.get(k, []):
            W, wins, dom, thr = V.donor_windows(DONORS[kk], rng)
            if wins:
                groups = {}
                for w, d in zip(wins, dom): groups.setdefault(d, []).append(w)
                pools[k] = (W, groups)
                log(f'biome {k} {BIOMES[k]}: donor rule {kk}, window {W}, {len(wins)} windows '
                    f'(thr {thr}), styles ' + ', '.join(f'{g}:{len(v)}' for g, v in groups.items()))
                break
        else:
            raise RuntimeError(f'no donor windows for biome {k}')

    noise = _smooth_noise((NR, NC), style_scale, rng)
    # anchor maps: vanilla record index anchored at each cell, per layer
    anchor = {}
    for a in (1, 6):
        am = np.full((ROWS, OLD_COLS), -1, np.int64)
        js = np.where(V.rec['a'] == a)[0]
        am[V.r[js], V.c[js]] = js
        anchor[a] = am

    for k, (W, groups) in pools.items():
        kmask = biome == k
        names = sorted(groups, key=lambda g: -len(groups[g]))
        cum = np.cumsum([len(groups[g]) for g in names]) / sum(len(groups[g]) for g in names)
        blocks = []
        for by in range(0, NR, W):
            for bx in range(0, NC, W):
                if not kmask[by:by + W, bx:bx + W].any(): continue
                u = noise[min(by + W // 2, NR - 1), min(bx + W // 2, NC - 1)]
                g = names[int(np.searchsorted(cum, u, side='right').clip(0, len(names) - 1))]
                cand = groups[g]
                blocks.append((by, bx, cand[rng.integers(len(cand))]))
        VOR = os.environ.get('CLONE_VORONOI') == '1'      # 11-17 N6: square W x W blocks drew ruler-straight class/style borders on a grid; jittered Voronoi regions instead
        if VOR:
            from scipy import ndimage as _ndi
            seeds = np.zeros((NR, NC), np.int64)
            for bi, (by, bx, _d) in enumerate(blocks):
                jy = int(np.clip(by + W // 2 + rng.uniform(-0.45, 0.45) * W, 0, NR - 1)); jx = int(np.clip(bx + W // 2 + rng.uniform(-0.45, 0.45) * W, 0, NC - 1))
                seeds[jy, jx] = bi + 1
            _, (iy, ix) = _ndi.distance_transform_edt(seeds == 0, return_indices=True)
            vown = seeds[iy, ix] - 1
        for a in (1, 6):
            occ = np.zeros((NR, NC), bool)
            owner = np.full((NR, NC), -1, np.int64)        # block index responsible for a cell
            if VOR: owner[:] = vown
            for bi, (by, bx, (dy, dx)) in enumerate(blocks):
                if VOR:
                    ys_, xs_ = np.nonzero(owner[max(0, by - W):by + 2 * W, max(0, bx - W):bx + 2 * W] == bi)
                    if not len(ys_): continue
                    y0 = max(0, by - W) + ys_.min(); y1 = max(0, by - W) + ys_.max() + 1; x0 = max(0, bx - W) + xs_.min(); x1 = max(0, bx - W) + xs_.max() + 1
                    sy0, sx0 = dy + (y0 - by), dx + (x0 - bx)
                    cy0, cx0 = max(0, sy0), max(0, sx0); cy1, cx1 = min(ROWS, dy + (y1 - by)), min(OLD_COLS, dx + (x1 - bx))
                    if cy1 <= cy0 or cx1 <= cx0: continue
                    am = anchor[a][cy0:cy1, cx0:cx1]; oy_, ox_ = cy0 - dy + by, cx0 - dx + bx
                else:
                    h, w = min(W, NR - by), min(W, NC - bx)
                    owner[by:by + h, bx:bx + w] = bi
                    am = anchor[a][dy:dy + h, dx:dx + w]; oy_, ox_ = by, bx
                for ry, rx in zip(*np.where(am >= 0)):
                    j = am[ry, rx]
                    Kj = V.K[V.rec['s'][j]]
                    ty, tx = oy_ + ry, ox_ + rx
                    if VOR and not (0 <= ty < NR and 0 <= tx < NC and owner[ty, tx] == bi): continue
                    if ty + Kj > NR or tx + Kj > NC: continue
                    if occ[ty:ty + Kj, tx:tx + Kj].any() or not kmask[ty:ty + Kj, tx:tx + Kj].all():
                        continue
                    R = V.rec[j]
                    out.append((R['s'], ty, tx, R['f'], R['a'], R['b']))
                    occ[ty:ty + Kj, tx:tx + Kj] = True
            # leftovers: pieces of the donor tile covering each cell in its block's window
            rest = kmask & ~occ
            groups_j = {}
            for y, x in zip(*np.where(rest)):
                bi = owner[y, x]; by, bx, (dy, dx) = blocks[bi]
                yy_, xx_ = dy + y - by, dx + x - bx
                j = V.cell[a][yy_, xx_] if (0 <= yy_ < V.cell[a].shape[0] and 0 <= xx_ < V.cell[a].shape[1]) else -1
                groups_j.setdefault((bi, int(j)), []).append((y, x))
            for (bi, j), cells in groups_j.items():
                by, bx, (dy, dx) = blocks[bi]
                if j >= 0:
                    R = V.rec[j]; fold = V.fold[R['s']]; f, aa, b = R['f'], R['a'], R['b']
                    anc = (V.r[j] - dy + by, V.c[j] - dx + bx); Kj = V.K[R['s']]
                else:                                 # donor hole (river/road/decal)
                    win = V.cell[a][dy:dy + W, dx:dx + W]; vals = win[win >= 0]
                    R = V.rec[np.bincount(vals).argmax()]
                    fold, f, aa, b = V.fold[R['s']], 16, a, R['b']
                    anc, Kj = (0, 0), 1

                def emit(oy, ox, size, fold=fold, f=f, aa=aa, b=b):
                    s, sz = piece_string(fold, size)
                    for i in range(0, size, sz):
                        for jx in range(0, size, sz):
                            out.append((s, oy + i, ox + jx, f, aa, b))
                _emit_square_pieces(cells, anc, Kj, emit)
    if not len(out): return np.zeros(0, REC_DT)
    arr = np.zeros(len(out), REC_DT)
    o = np.array(out, dtype=np.int64)
    arr['s'] = o[:, 0]; arr['f'] = o[:, 3]; arr['a'] = o[:, 4]; arr['b'] = o[:, 5]
    arr['pos'] = (o[:, 1] << 16) | (o[:, 2] + col0)
    return arr


def extend_tile_list(vanilla_path, out_path, new_cols_total, biome, height_px, seed=1, log=print, band=None):
    """Append tile records for the new east columns [2032, new_cols_total).

    biome: uint8 (1441, new_cols_total-2032) classes 0..9 (see BIOMES).
    height_px: uint16 (5764, 4*new_cols_total) full new height map (row 0 = north).
    Vanilla records keep their bytes and order, except that those reaching the height blend get a widened hmin/hmax (11-04); new records are appended sorted by
    (row, col, layer)."""
    hdr, table, strs, rec = read_tile_list(vanilla_path)
    old_cols = struct.unpack_from('<I', hdr, 36)[0]
    assert old_cols == OLD_COLS
    add = new_cols_total - old_cols
    assert biome.shape == (ROWS, add), biome.shape
    assert height_px.shape == (ROWS * 4, new_cols_total * 4), height_px.shape
    assert biome.max() <= 15
    V = Vanilla(strs, rec, height_px)
    # 11-04: build_terrain.py blends the heights under vanilla's last columns (from BLEND0, hex col 960-1000), but vanilla records kept
    # their own hmin/hmax, so the game clipped them there: black holes and blocks along the seam (w21/caps/seam_compare.jpg).
    # Vanilla records whose footprint reaches the blend now get a range that also covers the new heights (only ever widened).
    rv, cv = rc(rec); Kv = V.K[rec['s']]
    near = (cv + Kv) * PX_PER_CELL + HEIGHT_DILATE_PX >= VANILLA_TOUCHED_PX
    if near.any():
        lo, hi = record_heights(height_px, rv[near], cv[near], Kv[near])
        rec = rec.copy()
        old_lo, old_hi = rec['hmin'][near].copy(), rec['hmax'][near].copy()
        rec['hmin'][near] = np.minimum(old_lo, lo); rec['hmax'][near] = np.maximum(old_hi, hi)
        log(f'vanilla records near the blend: {int(near.sum())}, height range widened on {int(((lo < old_lo) | (hi > old_hi)).sum())}')
    rng = np.random.default_rng(seed)
    new = clone_layers(V, np.asarray(biome), rng, log=log)
    if band is not None:
        # 11-04 dissolve: the last band.shape[1] vanilla columns (under the height blend) hand over to the east classes block by block, more of
        # them further east, so the straight texture line along col 2032 becomes a ragged edge. Per layer: vanilla records anchored in the
        # band are dropped with p = position across it; exactly the cells they covered are filled by clone_layers on the band classes.
        nb = band.shape[1]; c0 = OLD_COLS - nb
        drng = np.random.default_rng(seed + 1)
        drop = np.zeros(len(rec), bool); extra = []
        for a in (1, 6):
            js = np.where((rec['a'] == a) & (cv >= c0) & (cv + Kv <= OLD_COLS))[0]
            p = ((cv[js] - c0 + Kv[js] / 2.0) / nb).clip(0, 1) ** 1.3
            jd = js[drng.random(len(js)) < p]
            m = np.zeros((ROWS, nb), bool)
            for j in jd:
                m[rv[j]:rv[j] + Kv[j], cv[j] - c0:cv[j] - c0 + Kv[j]] = True
            b_a = np.where(m, np.asarray(band), SKIP).astype(np.uint8)
            got = clone_layers(V, b_a, rng, log=lambda *x: None, col0=c0)
            got = got[got['a'] == a]
            drop[jd] = True; extra.append(got)
            log(f'dissolve layer {a}: {len(js)} vanilla records in the band, {len(jd)} handed over, {len(got)} east records instead')
        rec = rec[~drop]
        new = np.concatenate([new] + extra)
    r, c = rc(new)
    K = V.K[new['s']]
    new['hmin'], new['hmax'] = record_heights(height_px, r, c, K)
    order = np.lexsort((new['a'], c, r))
    new = new[order]
    allrec = np.concatenate([rec, new])
    # header
    struct.pack_into('<I', hdr, 36, new_cols_total)
    struct.pack_into('<I', hdr, 44, new_cols_total // 2)
    b = list(struct.unpack_from('<4i', hdr, 60))
    b[2] = b[2] + add                               # east bound: vanilla 2053 -> 2453
    ra, ca = rc(allrec); Ka = np.array([tile_size(s) or 0 for s in strs])[allrec['s']]
    b[2] = max(b[2], int((ca + Ka).max()))
    struct.pack_into('<4i', hdr, 60, *b)
    write_tile_list(out_path, hdr, table, allrec)
    log(f'wrote {out_path}: {len(rec)} vanilla + {len(new)} new = {len(allrec)} records; bounds {b}')
    return new


# --------------------------------------------------------------------------------- validation
def validate(vanilla_path, out_path, new_cols_total):
    """parse the output and check it; returns dict of results and per-layer coverage arrays."""
    hv, tv, sv, rv = read_tile_list(vanilla_path)
    ho, to, so, ro = read_tile_list(out_path)
    res = {}
    res['header'] = struct.unpack_from('<4I4f6If4i', ho, 0)
    res['strings_same'] = (tv == to)
    res['vanilla_prefix_identical'] = ro[:len(rv)].tobytes() == rv.tobytes()
    new = ro[len(rv):]
    res['n_vanilla'], res['n_new'], res['n_total'] = len(rv), len(new), len(ro)
    r, c = rc(new)
    K = np.array([tile_size(s) or 0 for s in so])[new['s']]
    res['all_new_sized'] = bool((K > 0).all())
    res['outside'] = int(((c < OLD_COLS) | (c + K > new_cols_total) | (r + K > ROWS)).sum())
    cov = {}
    for a in (1, 6):
        m = new['a'] == a
        d = np.zeros((ROWS + 20, new_cols_total + 20), np.int32)
        for k in np.unique(K[m]):
            mm = m & (K == k)
            dd = np.zeros_like(d); np.add.at(dd, (r[mm], c[mm]), 1)
            cs = dd.cumsum(0); cs[k:] -= cs[:-k].copy(); cs = cs.cumsum(1); cs[:, k:] -= cs[:, :-k].copy()
            d += cs
        cov[a] = d[:ROWS, OLD_COLS:new_cols_total]
        res[f'layer{a}_min_max'] = (int(cov[a].min()), int(cov[a].max()))
    res['hrange_ok'] = bool(((new['hmin'] <= new['hmax']) & (new['hmin'] >= 0) & (new['hmax'] <= 1)).all())
    return res, cov, new

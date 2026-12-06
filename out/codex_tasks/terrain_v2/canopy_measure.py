"""Vanilla canopy per biome, measured on the WEST (vanilla) half of an x pack: python3 work/vanilla_canopy.py PACK OUT.json
Windows = vanilla_biomes.VAN centres (+160 rows: vanilla main -> our hex rows), radius 25 hex.
Per window: canopy (land hexes with a non-grass tree within R_CAN), patch structure (8-connected canopy hexes),
nearest-neighbour spacing of non-grass trees, and species-block scale (share of canopy hexes whose 1-hex neighbourhood is
one species group)."""
import sys, json; sys.path.insert(0, '.')
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree
from vanilla_biomes import VAN
from look_common import XMap, HR, HC, tree_family
R_CAN = 0.6
GROUP = {'spruce_dense': 'C', 'light_spruce_deciduous_mix': 'M', 'medium': 'B', 'dense': 'B', 'light': 'B',
         'mediterranean_medium': 'W', 'mediterranean_dense': 'W', 'desert_acacia_dense': 'A', 'palm_light': 'A'}

def load(pack):
    xm = XMap(pack)
    X, Y, F = [], [], []
    for name, t in xm.trees:
        if len(t):
            hx, hy = xm.coords.tree_to_hex(xm.tree_header, t['x'], t['z'])
            X.append(hx); Y.append(hy); F += [tree_family(name)] * len(hx)
    X = np.concatenate(X); Y = np.concatenate(Y); F = np.array(F)
    w = xm.wet_px()[:8 * HR, :8 * HC]
    land = (w.reshape(HR, 8, HC, 8).mean((1, 3)) < 0.5)[::-1]
    return X, Y, F, land

def measure(X, Y, F, land, q, r, rad=25):
    ng = F != 'northern_grass'
    sel = ng & (abs(X - q) < rad + 1) & (abs(Y - r) < rad + 1)
    pts = np.column_stack((X[sel], Y[sel])); fam = F[sel]
    yy, xx = np.mgrid[r - rad:r + rad, q - rad:q + rad]
    lnd = land[yy, xx]
    if len(pts) == 0:
        return dict(canopy=0.0, land=int(lnd.sum()))
    t = cKDTree(pts)
    d, j = t.query(np.column_stack((xx.ravel() + 0.5, yy.ravel() + 0.5)), distance_upper_bound=R_CAN)
    can = (d < R_CAN).reshape(xx.shape) & lnd
    lab, n = ndi.label(can, structure=np.ones((3, 3)))
    sz = np.sort(np.bincount(lab.ravel())[1:])[::-1] if n else np.array([0])
    tot = max(int(can.sum()), 1)
    nn = t.query(pts, k=2)[0][:, 1]
    grp = np.array([GROUP.get(f, '?') for f in fam])
    gh = np.full(xx.shape, '', object)
    gh.ravel()[np.flatnonzero(d < R_CAN)] = grp[j[d < R_CAN]]
    same = []
    for y in range(1, gh.shape[0] - 1):
        for x in range(1, gh.shape[1] - 1):
            if can[y, x]:
                nb = [v for v in gh[y - 1:y + 2, x - 1:x + 2].ravel() if v]
                same.append(all(v == gh[y, x] for v in nb))
    trees_per_can = float(len(pts)) / tot
    return dict(canopy=round(float(tot / max(lnd.sum(), 1)), 3), patches=int(n), largest_share=round(float(sz[0] / tot), 3),
                share_in_ge50=round(float(sz[sz >= 50].sum() / tot), 3), nn_median=round(float(np.median(nn)), 3),
                trees_per_canopy_hex=round(trees_per_can, 2), species_block=round(float(np.mean(same)) if same else 0, 3),
                groups={g: round(float((grp == g).mean()), 2) for g in sorted(set(grp))})

if __name__ == "__main__":
    X, Y, F, land = load(sys.argv[1])
    res = {}
    for b, cs in VAN.items():
        rows = [measure(X, Y, F, land, q, r + 160) for q, r in cs]
        res[b] = dict(windows=rows, **{k: round(float(np.mean([w.get(k, 0) for w in rows])), 3)
                                         for k in ('canopy', 'share_in_ge50', 'largest_share', 'nn_median', 'trees_per_canopy_hex', 'species_block')})
        print(b, {k: v for k, v in res[b].items() if k != 'windows'})
    if len(sys.argv) > 2:
        json.dump(res, open(sys.argv[2], 'w'), indent=1)

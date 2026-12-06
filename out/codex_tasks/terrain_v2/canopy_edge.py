"""Forest edge structure in a window and over a whole region (r10 gate): perim = canopy edge sides (4-neighbour, facing non-canopy) per canopy hex;
holes = non-canopy land inside the filled outline of patches >= 50 hex / filled area; fringe, outer for information."""
import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree


def edge(X, Y, F, land, q, r, rad=25):
    ng = F != 'northern_grass'
    sel = ng & (abs(X - q) < rad + 3) & (abs(Y - r) < rad + 3)
    pts = np.column_stack((X[sel], Y[sel]))
    yy, xx = np.mgrid[r - rad:r + rad, q - rad:q + rad]
    lnd = land[yy, xx]
    if len(pts) == 0:
        return {}
    t = cKDTree(pts)
    d, _ = t.query(np.column_stack((xx.ravel() + 0.5, yy.ravel() + 0.5)), distance_upper_bound=0.6)
    can = (d < 0.6).reshape(xx.shape) & lnd
    cnt = np.zeros(xx.shape, int)
    ix = np.clip((pts[:, 0] - (q - rad)).astype(int), -1, 2 * rad); iy = np.clip((pts[:, 1] - (r - rad)).astype(int), -1, 2 * rad)
    ok = (ix >= 0) & (ix < 2 * rad) & (iy >= 0) & (iy < 2 * rad)
    np.add.at(cnt, (iy[ok], ix[ok]), 1)
    pad = np.pad(can, 1)
    sides = sum((~np.roll(pad, s, a))[1:-1, 1:-1] & can for a in (0, 1) for s in (1, -1))
    perim = float(sides.sum()) / max(int(can.sum()), 1)
    lab, n = ndi.label(can, structure=np.ones((3, 3)))
    sz = np.bincount(lab.ravel()); big = sz >= 50; big[0] = False
    bigm = big[lab] & can
    filled = np.zeros_like(can)
    for i in np.flatnonzero(big):
        filled |= ndi.binary_fill_holes(lab == i)
    holes = float((filled & ~can & lnd).sum()) / max(int(filled.sum()), 1)
    din = ndi.distance_transform_edt(can)
    e1 = can & (din <= 1.0); inner = can & (din >= 3)
    fringe = (cnt[e1].mean() / cnt[inner].mean()) if inner.any() and e1.any() else float('nan')
    dout = ndi.distance_transform_edt(~bigm)
    ring = (dout > 0) & (dout <= 2.0) & lnd & ~bigm
    outer = float((can & ring).sum()) / max(int(ring.sum()), 1)
    return dict(canopy=round(float(can.sum()) / max(int(lnd.sum()), 1), 3), perim=round(perim, 3), holes=round(holes, 3),
                fringe=round(float(fringe), 2), outer=round(outer, 3))


# biome -> vanilla analogue windows (vanilla_biomes.VAN, vanilla main rows; +160 = our rows), as forest_step's CANOPY
ANA = {1: ("gaul", "balkans", "italy", "anatolia"), 2: ("germania", "caucasus", "taiga_baltic"),
       3: ("taiga_russia", "scandinavia", "taiga_baltic"), 6: ("balkans", "italy"), 7: ("balkans", "italy")}


def region_edge(can, land, m):
    """perimeter per canopy hex and hole share of patches >= 50 over a whole region mask"""
    c = can & m
    pad = np.pad(c, 1)
    sides = sum((~np.roll(pad, s, a))[1:-1, 1:-1] & c for a in (0, 1) for s in (1, -1))
    perim = float(sides.sum()) / max(int(c.sum()), 1)
    lab, n = ndi.label(c, structure=np.ones((3, 3)))
    sz = np.bincount(lab.ravel()); big = sz >= 50; big[0] = False
    filled = ndi.binary_fill_holes(big[lab])
    holes = float((filled & ~c & land & m).sum()) / max(int(filled.sum()), 1)
    return perim, holes

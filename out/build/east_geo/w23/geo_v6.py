"""w23 projection (draft): w22 geo_v5 with true proportions for India and South China (user 11-05 "重做南部比例"). Changes against geo_v5:
1. COLS: 14.6 columns per degree from the seam to the east edge (v5 had 13.7 for 72.8-100E and 15.5 for 100-125E).
2. ROWS_E: rows per degree south of 38N follow 16.0 * cos(38) / cos(lat) (true N-S/E-W with 14.6 cols a degree), unchanged north of 38N.
3. The row blend with vanilla's rows ends at BLEND[1] = 80E (v5: 100E), so India gets the true rows; vanilla's rows rule west of 72.8E.
Original docstring: Lat/lon <-> hex cell for the w22 world (912 rows). Same projection as v4p/geo_v4.py (w21), with two changes:
1. ROWS_E gets a point at 5S, so latitudes south of 15N keep geo_v4's 16.06 rows/degree. geo_v4 clamps there
   (np.interp), which put all of South India and Sri Lanka at row -45 or above.
2. Every row is offset by dims.N (192): row 0 is now about 3-4N, and an old w21 row r is row r + N here.
Columns are unchanged. For any point that was on the w21 map, to_cell_v5 == to_cell_v4 + (0, N) exactly (w23/check_geo_v5.py).
Same interface as geo_v4: to_cell(lat, lon) -> (col, row); to_geo(col, row) -> (lat, lon); row 0 = south."""
import os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dims import N

SEAM_LON = 72.8
A, B, C_, D = 8.906, -0.0534, 0.2936, 14.801
COLS = np.array([[72.8, 1016.0], [100.0, 1413.0], [125.0, 1778.0], [143.0, 2040.0], [147.0, 2098.0]])
def _rows_true():
    """old-frame rows of the true-proportion table: 403 at 43N, 16 rows a degree to 38N, then 16 * cos38 / cos(lat) rows a degree southward"""
    k = 16.0 * np.cos(np.radians(38.0)) * 180.0 / np.pi                       # rows per radian of secant integral
    L = lambda la: np.log(1 / np.cos(np.radians(la)) + np.tan(np.radians(la)))     # integral of sec
    lats = np.arange(-10.0, 38.01, 1.0)
    rows = (403.0 - 5 * 16.0) - k * (L(38.0) - L(lats))
    return lats, rows
_ls, _rs = _rows_true()
ROWS_E = np.vstack([np.c_[_ls, _rs], [[43.0, 403.0], [50.0, 506.0], [60.0, 654.0], [75.0, 876.0]]])
BLEND = (72.8, 80.0)
ROW_OFFSET = N


def old_to_cell(lat, lon): return A * lon + B * lat + 367.86, C_ * lon + D * lat - 250.20


def old_to_geo(col, row):
    x, y = col - 367.86, row + 250.20; det = A * D - B * C_
    return (A * y - C_ * x) / det, (D * x - B * y) / det


def _w(lon):
    x = np.clip((np.asarray(lon, float) - BLEND[0]) / (BLEND[1] - BLEND[0]), 0, 1); return 3 * x * x - 2 * x ** 3


def _to_cell0(lat, lon):
    """geo_v4 frame (row 0 = the w21 south edge)"""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    c0, r0 = old_to_cell(lat, lon)
    east = lon > SEAM_LON
    col = np.where(east, np.interp(lon, COLS[:, 0], COLS[:, 1]), c0)
    _, rs = old_to_cell(lat, np.minimum(lon, SEAM_LON))
    w = _w(lon); row = (1 - w) * rs + w * np.interp(lat, ROWS_E[:, 0], ROWS_E[:, 1])
    return col, np.where(east, row, r0)


def _to_geo0(col, row):
    col, row = np.asarray(col, float), np.asarray(row, float)
    lon = np.interp(col, COLS[:, 1], COLS[:, 0]); w = _w(lon)
    lats = np.linspace(-10, 90, 2001)
    rs = C_ * SEAM_LON + D * lats - 250.20; re = np.interp(lats, ROWS_E[:, 0], ROWS_E[:, 1])
    lat = np.zeros(np.broadcast(col, row).shape); col, row = np.broadcast_arrays(col, row); wb = np.broadcast_to(w, col.shape); w_ = np.round(wb * 200).astype(int)
    for k in np.unique(w_):
        m = w_ == k; lat[m] = np.interp(row[m], (1 - k / 200) * rs + k / 200 * re, lats)
    wl, lw = old_to_geo(col, row)
    return np.where(col <= 1016, wl, lat), np.where(col <= 1016, lw, lon)


def to_cell(lat, lon):
    col, row = _to_cell0(lat, lon)
    return col, row + ROW_OFFSET


def to_geo(col, row):
    return _to_geo0(col, np.asarray(row, float) - ROW_OFFSET)

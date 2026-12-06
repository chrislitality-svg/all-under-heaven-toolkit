"""Map dimensions for the w22 world (track 06: India and Sri Lanka). Every w22 tool imports these instead of hard-coding 720.

Grid row 0 is the SOUTH edge; world y grows northward. N rows are added at the south, so every old cell row r becomes r + N
and every old world y becomes y + DY. Tile-list positions and image rows count from the north and do not move.

World units, fitted on vanilla main_attila_map map_data (w23/TOOLS.md): one hex row = 2 * 556.144 / 1441 = 0.771886 world units
(the tile grid is 1441 rows for 720 hex rows; vanilla region bboxes fit this slope with a +-0.386 half-row stagger); one hex
column = 0.668473 world units in the bboxes. The DB playable area (555.09 high) and the old memory note (y = row * 555.09/720)
are 0.1 % off this; use KY for every shift."""
W = 2040                    # hex columns: verified 11-04 on the installed zz_xiyu_x_east_v8.pack map_data (2040 x 720, 511 keys)
H0 = 720                    # hex rows of the vanilla / w21 map
N = 160                     # rows added at the south (w23/probe_height.py: Dondra Head row -151, sea margin -174, 12 edge rows, multiple of 8)
H = H0 + N                  # 880 (11-18: the old comments said 912 / N=192; the DB playable maxy 703.29 came from that and was wrong)

TILE_ROWS0 = 2 * H0 + 1     # 1441 (terrain.tile_list grid, snow masks)
TILE_ROWS = 2 * H + 1       # 1761
HQ_ROWS0 = 8 * H0 + 4       # 5764 (lf_height_map.dds, lf_normal.dds)
HQ_ROWS = 8 * H + 4         # 7044
LQ_ROWS = HQ_ROWS // 2      # 3522 (lf_height_map_lq, lf_sea_height_map)
HQ_COLS = 8 * W             # 16320

KY_TILE = 0.38594302535     # world units per tile row (= vanilla TI bbox top-left y, negated; = 556.144 / 1441)
KY = 2 * KY_TILE            # world units per hex row (0.7718860507)
KX = 0.668473               # world units per hex column (vanilla region bbox fit, residual 1e-4)
DY = N * KY                 # 123.5018 world units: shift for every old world y (map_data, trees, markers, Lua cameras)

WORLD_TOP0 = 556.1439208984375          # map_data extent y (= 1441 tile rows)
WORLD_TOP = WORLD_TOP0 + DY             # 679.6457
PLAYABLE_MAXY0 = 555.09                 # DB campaign_map_playable_areas maxy (vanilla)
PLAYABLE_MAXY = PLAYABLE_MAXY0 + DY     # 678.5918 (the DB row must use this)

# Tab map: 1440 wide at the map's aspect; the nine-slice table keeps a fixed 400 px margin per side (C2, 11-02)
TAB_W = 1440
TAB_H = round(TAB_W * H / W)            # 621
TAB_TABLE = (TAB_W + 800, TAB_H + 800)  # 2240 x 1421


def row_new(r_old):
    """old hex row -> new hex row"""
    return r_old + N


def y_new(y_old):
    """old world y -> new world y"""
    return y_old + DY


if __name__ == '__main__':
    for k in ('W', 'H0', 'N', 'H', 'TILE_ROWS', 'HQ_ROWS', 'LQ_ROWS', 'KY', 'KX', 'DY', 'WORLD_TOP', 'PLAYABLE_MAXY', 'TAB_H', 'TAB_TABLE'):
        print('%-14s %s' % (k, globals()[k]))

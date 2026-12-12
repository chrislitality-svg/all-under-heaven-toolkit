/* Battle locations (Windows port of xiyu_battle_remap in w23/world/battle_live/xiyu_mapwidth_w23.c; same table battle_table.h,
 * copied from there by build.sh). The campaign picks a battlefield from the vanilla location grid (2032x1437) at (u, v) = army
 * position / world size; on the widened map the east is off that grid and a settlement battle there crashes. West of the table:
 * the same place, rescaled; elsewhere a vanilla battlefield of the same kind of land. Called by xb_thunk (stubs.S) after the
 * engine's own u/v function, with the battle type (6/9 settlement, 1/7 town, else field). Pure arithmetic; logs each remap. */
#include "battle_table.h"
#include "bt_port.h"   /* F1 (11-23): port_assault / coastal_battle locations per place */
#include "xt_place.h" /* 1.0 (11-25): per-town settlement battlefields (crash10/xtsub/gen_xt_place.py, the Mac twin in build_xt_sv.sh) */
#define MAP_COLS 2040.0f
#ifndef XIYU_MAP_ROWS
#define XIYU_MAP_ROWS 720.0f
#endif
#ifndef XIYU_ADD_ROWS
#define XIYU_ADD_ROWS 0.0f
#endif
#ifndef BT_COL0
#define BT_COL0 1016
#endif
void xlog(const char *fmt, ...);
int xb_quiet;                                         /* the unit test sets it */

/* 1.0-cg-tdb5 (12-06, #31 會稽): the 31 East ports (map_data PORT_AREA_BLOCK; xt_place.h positions). A port's navy garrison joins a
 * field battle near it as a reinforcement and needs a naval entry point; the inland BT_FPOS fields have none (null at E+0x3026c0). */
#define XB_NPORT 31
static const short XB_PORT[XB_NPORT][2] = {{1689,512}, {1691,410}, {1547,376}, {1511,352}, {1789,498}, {1807,475}, {1835,449}, {1935,429}, {1127,69}, {1117,125}, {1689,385}, {1717,379}, {1621,369}, {1593,367}, {1715,360}, {1645,353}, {1727,343}, {1695,302}, {1606,262}, {1587,248}, {1549,244}, {1497,220}, {1701,386}, {1705,470}, {1835,439}, {1840,427}, {1846,418}, {1857,413}, {1067,88}, {1237,251}, {1711,272}};
static int near_east_port(float col, float row, float d2max) {
    for (int i = 0; i < XB_NPORT; i++) { float dx = (float)XB_PORT[i][0] - col, dy = (float)XB_PORT[i][1] - row; if (dx * dx + dy * dy <= d2max) return 1; }
    return 0;
}
extern float xg_col, xg_row; extern int xg_type;   /* 1.0 XTS (xg.c): the position of this battle */
void __cdecl xb_remap(float *uv, int type) {
    float u = uv[0], v = uv[1];
    float col = u * MAP_COLS, row = (1.0f - v) * XIYU_MAP_ROWS, row_old = row - XIYU_ADD_ROWS;
    xg_col = col; xg_row = row; xg_type = type;
    int bx = (int)((col - (float)BT_COL0) / 8.0f), by = (int)(row / 8.0f);
    if (bx < 0) bx = 0;
    if (bx >= BT_W) bx = BT_W - 1;
    if (by < 0) by = 0;
    if (by >= BT_H) by = BT_H - 1;
    if (row_old >= 0.0f && (col < (float)BT_COL0 || (col < 1016.0f && BT_TAB[by][bx] == 254))) {
        uv[0] = col / 1016.0f; uv[1] = v * (XIYU_MAP_ROWS / 720.0f);
        if (!xb_quiet) xlog("battle: col %d row %d type %d west", (int)col, (int)row, type);
        return;
    }
    int k = BT_TAB[by][bx], x, y;
    const char *kind = "land";
    if (k == 254) k = 255;
    /* 1.0 (11-25) per-town battlefield: a settlement battle within 12 hexes (xg_choose's test) of an East town fights on that town's own vanilla spot */
    if (type == 6 || type == 9 || type == 1 || type == 7) {
        int bi = -1; float bd = 144.0f;
        for (int i = 0; i < XT_PLACE_N; i++) { float dx = (float)XT_PLACE[i][0] - col, dy = (float)XT_PLACE[i][1] - row, d = dx * dx + dy * dy; if (d <= bd) { bd = d; bi = i; } }
        if (bi >= 0) { int s2 = (type == 1 || type == 7) ? 4 : 2; x = XT_PLACE[bi][s2]; y = XT_PLACE[bi][s2 + 1]; kind = s2 == 2 ? "town_place_std" : "town_place_unf"; goto xp_have; }
    }
    /* 1.0-cg-tdb5 (12-06, #31): a field / ambush / bridge battle within 14 hexes of an East port fights on a vanilla coastal_battle map */
    if ((type == 0 || type == 2 || type == 8) && near_east_port(col, row, 196.0f)) {
        if (k == 255) { x = BT_SEA[2][0]; y = BT_SEA[2][1]; } else { x = BT_COAST[k][0]; y = BT_COAST[k][1]; }
        kind = "coastal_port_vicinity"; goto xp_have;
    }
#ifdef BT_FINE
    /* 0.7.1 battle terrain match (w23/battle_match): a land battle fights on the vanilla field that matches its 2x2-hex block (relief, water, forest, climate) */
    unsigned int f = 0xffffu;
    if (type == 0 || type == 2 || type == 8) {
        int fx = (int)((col - (float)BT_COL0) / (float)BT_FINE), fy = (int)(row / (float)BT_FINE);
        if (fx < 0) fx = 0;
        if (fx >= BT_FW) fx = BT_FW - 1;
        if (fy < 0) fy = 0;
        if (fy >= BT_FH) fy = BT_FH - 1;
        f = BT_FIELD[fy][fx];
    }
    if (f < (unsigned int)BT_NFPOS) { x = BT_FPOS[f][0]; y = BT_FPOS[f][1]; kind = "field"; }
    else
#endif
    /* F1 (11-23): port assault (14) and coastal battle (16) to real vanilla locations of their kind, never the land-ambush point */
    if (type == 14 || type == 16) { int pa = type == 14; if (k == 255) { x = BT_SEA[pa ? 1 : 2][0]; y = BT_SEA[pa ? 1 : 2][1]; } else { x = pa ? BT_PORT[k][0] : BT_COAST[k][0]; y = pa ? BT_PORT[k][1] : BT_COAST[k][1]; } kind = pa ? "port_assault" : "coastal"; }
    else if (k == 255) { x = BT_SEA[0][0]; y = BT_SEA[0][1]; kind = "sea"; }
    else if (type == 6 || type == 9) { x = BT_PLACE[k][0]; y = BT_PLACE[k][1]; kind = "settlement"; }
    else if (type == 1 || type == 7) { x = BT_PLACE[k][2]; y = BT_PLACE[k][3]; kind = "town"; }
    else { x = BT_PLACE[k][4]; y = BT_PLACE[k][5]; }
xp_have:
    uv[0] = (x + 0.5f) / 2032.0f; uv[1] = (y + 0.5f) / 1437.0f;
    if (!xb_quiet) xlog("battle: col %d row %d type %d -> %s %d %d", (int)col, (int)row, type, kind, x, y);
}

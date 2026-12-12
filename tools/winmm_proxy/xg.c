/* 1.0 XTS (11-23): siege city by REGION, not owner - the Windows twin of w23/crash10/xtsub.inc (analysis in ../gen_sites.py, site XTS).
 * xg_choose gets the subculture record the engine looked up for the owner of the settlement nearest the battle; if the battle (col,row saved
 * by xb_remap for this same battle) lies within 12 hexes of an East town of xt_table.h, it returns a stand-in record for that town's route
 * subculture: an engine-built CA string (12 bytes {len, cap, char *}) and at +0xc a pointer to the culture key string att_cult_eas_xiyu,
 * which is all the group builder reads. Anything else keeps the original record. No C runtime. */
#include <windows.h>
#include "xt_table.h"
void xlog(const char *fmt, ...);
float xg_col = -1.0f, xg_row = -1.0f; int xg_type = -1;
unsigned xg_ctor;
typedef void *(__attribute__((thiscall)) *xg_ctor_t)(void *self, const char *s);
#ifndef XG_CTOR_PTR
#define XG_CTOR_PTR ((xg_ctor_t)xg_ctor)   /* a host test overrides it */
#endif
static struct { unsigned char s[12]; void *cult; } xg_rec[XT_NSUB];
static unsigned char xg_cult[12];
static int xg_ready; static LONG xg_n;
void *__cdecl xg_choose(void *orig) {
    if (!orig || xg_col < 0.0f) return orig;
    int best = -1; float bd = 144.0f;
    for (int i = 0; i < XT_N; i++) {
        float dx = (float)XT_POS[i][0] - xg_col, dy = (float)XT_POS[i][1] - xg_row, d = dx * dx + dy * dy;
        if (d <= bd) { bd = d; best = i; }
    }
    if (best < 0) return orig;
    if (!xg_ready) {
        xg_ctor_t c = XG_CTOR_PTR;
        c(xg_cult, "att_cult_eas_xiyu");
        for (int k = 0; k < XT_NSUB; k++) { c(xg_rec[k].s, XT_SUB[k]); xg_rec[k].cult = xg_cult; }
        xg_ready = 1;
    }
    int k = XT_POS[best][2];
    LONG n = InterlockedIncrement(&xg_n);
    if (n <= 20 || n % 100 == 0) xlog("siege city by region: battle at col %d row %d type %d -> town #%d (%d hexes^2) -> %s (%ld so far)", (int)xg_col, (int)xg_row, xg_type, best, (int)bd, XT_SUB[k], n);
    return &xg_rec[k];
}

/* 1.0 XKD (11-23): campaign-map town look by REGION, not owner - the Windows twin of w23/crash10/cdisp.inc (site XKD, ../gen_sites.py).
 * xk_pick runs at the entry of the display-set lookup 0xaeff50 with its three stack arguments in place (args[0] faction DB record,
 * args[1] subculture record, args[2] culture record). Only for the four town-building callers (by return address) it finds the town:
 * display = ebx (update, update_slots 1 and 2) or the caller's [esp+0x20] = entry esp + 0x30 (update_slots 3); settlement = [display+8];
 * region = its vfunc +0x14 (thiscall); key = String {len, cap, char *data at +8} at [region+0x50]. For an East town of xt_table.h it looks up
 * the town's route subculture record in this resource's own subculture map (count [res+0x44], 12-byte buckets at [res+0x48] with the end
 * sentinel at +4, nodes: next +4, key record +8) and, if there are rows for it, sets args[0] = 0 (no faction rows: the place decides) and
 * args[1] = that record. Memory is read through XK_RD32 / XK_CH / XK_REGION_OF so a host test can run this exact code on a fake 32-bit
 * address space (../test/test_xk_host.c). */
#ifndef XK_RD32
#define XK_RD32(a) (*(const unsigned *)(unsigned)(a))
#define XK_CH(a) (*(const char *)(unsigned)(a))
typedef unsigned (__attribute__((thiscall)) *xk_vf_t)(void *self);
#define XK_REGION_OF(st) ((*(xk_vf_t *)(XK_RD32(st) + 0x14))((void *)(st)))
#endif
unsigned xk_ret_update, xk_ret_s1, xk_ret_s2, xk_ret_s3;
static LONG xk_n, xk_nomap;
static int xk_eq(unsigned s, const char *z) {          /* s: address of a CA String {len, cap, char *data} */
    if (!s) return 0;
    unsigned p = XK_RD32(s + 8), n = 0;
    if (!p) return 0;
    while (z[n]) n++;
    if (XK_RD32(s) != n) return 0;
    for (unsigned i = 0; i < n; i++) if (XK_CH(p + i) != z[i]) return 0;
    return 1;
}
static unsigned xk_find_sub(unsigned res, const char *key) {
    unsigned nb = XK_RD32(res + 0x44), b = XK_RD32(res + 0x48);
    if (!b || !nb || nb > 100000) return 0;
    for (unsigned i = 0; i < nb; i++) {
        unsigned head = b + 12 * i, end = head + 4, node = XK_RD32(head);
        for (int g = 0; node && node != end && g < 10000; g++, node = XK_RD32(node + 4))
            if (xk_eq(XK_RD32(node + 8), key)) return XK_RD32(node + 8);
    }
    return 0;
}
void __cdecl xk_pick(unsigned res, unsigned *args, unsigned ret, unsigned ebx, unsigned esp0) {
    unsigned disp = (ret == xk_ret_update || ret == xk_ret_s1 || ret == xk_ret_s2) ? ebx : ret == xk_ret_s3 ? XK_RD32(esp0 + 0x30) : 0;
    if (!disp || !res || !ret) return;
    unsigned st = XK_RD32(disp + 8); if (!st) return;
    unsigned reg = XK_REGION_OF(st); if (!reg) return;
    unsigned k = XK_RD32(reg + 0x50);
    if (!k || XK_RD32(k) < 9) return;
    int t = -1;
    for (int i = 0; i < XT_N; i++) if (xk_eq(k, XT_KEY[i])) { t = i; break; }
    if (t < 0) return;
    const char *want = XT_SUB[XT_LOOK[t]];   /* the campaign-map look (w23/campmodels/town_look_sub.csv), not the siege route */
    unsigned rec = xk_find_sub(res, want);
    if (!rec) { LONG m = InterlockedIncrement(&xk_nomap); if (m <= 5 || m % 1000 == 0) xlog("town look by region: %s has no display rows for %s, owner look kept (%ld)", XT_KEY[t], want, m); return; }
    LONG n = InterlockedIncrement(&xk_n);
    if (n <= 20 || n % 1000 == 0) xlog("town look by region: %s -> %s (%ld so far)", XT_KEY[t], want, n);
    args[0] = 0; args[1] = rec;
}

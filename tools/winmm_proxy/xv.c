/* 1.0-cg-tdb7 (12-10): guards for the reload crashes (a second WORLD in the same process: main menu -> load / new campaign).
 * Player logs 181559 / 182558 / 182804 (clean installs) crash 13-25 s after the second "WORLD created", in render code that reads a
 * material handle or a render resource left over from the first world (the same family is in older logs since 0.9: E+18f73f3,
 * E+18d2b73, E+17783b9 / E+17783f1, E+18db591). Each predicate here answers "can the engine safely use this value?"; the stubs in
 * stubs.S (TXS, MH1-MH4, DRB, CUL) then take a path the engine already has for "nothing there". Analysis: ../gen_sites.py (TDB7).
 *
 * tdb7b (12-10, review of tdb7): the readable-page bitmap only caches "yes", so a page freed after it was seen (world 1's heap, a
 * cull array freed 30 s after a load) stayed "readable" for ever, and the predicate itself could then fault reading it. Now:
 *  - the bitmap is only a cheap pre-filter: every word the predicates read goes through xv_try_read (stubs.S), whose access
 *    violation the diag VEH turns into "not readable" (diag.c), so a stale bit can only reject a value, never crash in winmm.dll;
 *  - the predicates read exactly the words the engine reads next (vtable slot, [q+0xfc], [q+0xc] / [q+0x10], the record field);
 *  - the bitmap is cleared at every WORLD created (xv_invalidate, from xw_world) and per range on VirtualFree (diag.c hook);
 *  - CUL does not use the cache at all: VirtualQuery over the array (one call per region);
 *  - MH bounds the handle index by the handle table's own size [this+0xfc] (vector {cap +0xf8, size +0xfc, data +0x100}: the grow
 *    0x190d353 and append 0x190d89a / 0x190da13), so idx * 20 cannot wrap.
 * Readable-page cache: one bit per 4 KB page (two bitmaps of 128 KB: readable; readable and part of a loaded image). */
#include <windows.h>

void xlog(const char *fmt, ...);
void xdiag_mem_line(const char *why);   /* diag.c */
int xv_try_read(unsigned a, unsigned *out);   /* stubs.S: 1 = read, 0 = the read faulted (caught by the diag VEH) */

#define XV_READABLE (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)
#define XV_TOP 0xFFFE0000u               /* end of the LAA user range on 64-bit Windows: never treat > 2 GB as bad (playbook 11-22) */
static unsigned g_xv_rd[32768], g_xv_img[32768];

__attribute__((noinline)) int xv_page(unsigned pg, int image) {
    unsigned w = pg >> 5, b = 1u << (pg & 31);
    if ((image ? g_xv_img[w] : g_xv_rd[w]) & b) return 1;
    MEMORY_BASIC_INFORMATION mi;
    if (VirtualQuery((const void *)(pg << 12), &mi, sizeof mi) != sizeof mi) return 0;
    if (mi.State != MEM_COMMIT || (mi.Protect & (PAGE_GUARD | PAGE_NOACCESS)) || !(mi.Protect & XV_READABLE)) return 0;
    g_xv_rd[w] |= b;                       /* a lost update between threads only costs one more query */
    if (mi.Type != MEM_IMAGE) return !image;
    g_xv_img[w] |= b;
    return 1;
}
/* tdb7b: forget pages. At WORLD created (xw_world) everything; on VirtualFree the freed range (diag.c). */
void xv_invalidate(void) {
    volatile unsigned *rd = g_xv_rd, *img = g_xv_img;   /* plain word stores (once per world; the verify emulator runs this exact code) */
    for (unsigned i = 0; i < 32768; i++) { rd[i] = 0; img[i] = 0; }
}
void xv_forget(unsigned base, unsigned size) {
    if (!size) return;
    unsigned first = base >> 12, last = size - 1 > 0xffffffffu - base ? 0xfffffu : (base + size - 1) >> 12;   /* clamp at 4 GB */
    for (unsigned pg = first; pg <= last; pg++) { unsigned b = ~(1u << (pg & 31)); g_xv_rd[pg >> 5] &= b; g_xv_img[pg >> 5] &= b; }
}
/* bytes [p, p + n) readable as far as the page cache knows (n >= 1; a pre-filter only, see xv_rd) */
static int xv_range(unsigned p, unsigned n) {
    if (p < 0x10000u || p > XV_TOP - n) return 0;
    return xv_page(p >> 12, 0) && xv_page((p + n - 1) >> 12, 0);
}
/* the word at a (4-aligned): pre-filter by the page cache, then a fault-safe read */
static int xv_rd(unsigned a, unsigned *v) {
    if (a & 3) return 0;
    return xv_range(a, 4) && xv_try_read(a, v);
}
/* p is a usable C++ object of at least n bytes: 4-byte aligned (every heap object is), readable, and its first dword is a
 * vtable inside a loaded image whose slot at vt_span - 4 (the one the engine calls) can be read. A freed block reused for
 * other data almost never keeps an image pointer there; 0x1f7093 from 181559 is odd. */
static int xv_obj(unsigned p, unsigned n, unsigned vt_span) {
    unsigned v, slot;
    if (p & 3) return 0;
    if (!xv_range(p, n) || !xv_try_read(p, &v)) return 0;
    if ((v & 3) || v < 0x10000u || v > XV_TOP - vt_span) return 0;
    if (!xv_page(v >> 12, 1) || !xv_page((v + vt_span - 1) >> 12, 1)) return 0;
    return xv_try_read(v + vt_span - 4, &slot) && xv_try_read((p + n - 4) & ~3u, &slot);
}

static volatile LONG g_xv_n[5];
static const char *const XV_NAME[5] = { "TXS 18d2b64 texture slot", "MH 18f73e0 material handle", "DRB 1778390 batch resource", "CUL 18d3450 cull bucket", "?" };
__attribute__((noinline)) void xv_log_bad(int k, unsigned v) {
    LONG n = InterlockedIncrement(&g_xv_n[k]);
    if (n <= 5 || n == 100 || n == 10000 || n == 1000000)
        xlog("reload guard %s: value %08lx from an earlier world or freed memory, treated as empty (%ld so far)", XV_NAME[k], (DWORD)v, n);
    if (n == 1) xdiag_mem_line("reload guard, first hit");
}

/* TXS: the texture-slot setter 0x18d2b60 reads [p+0x10] -> byte [q+0xfc], and calls [vtable+0x78]. 0 is its own "no texture". */
int xv_tex_bad(unsigned p) {
    unsigned q, b;
    if (!p) return 0;
    if (xv_obj(p, 0x14, 0x7c) && xv_try_read(p + 0x10, &q) && q >= 0x10000u && q <= XV_TOP - 0x100 && xv_rd((q + 0xfc) & ~3u, &b)) return 0;
    xv_log_bad(0, p);
    return 1;
}

/* MH1-MH4: the material-handle accessors, done here whole: idx = h & 0x0fffffff must be below the handle table's size [this+0xfc];
 * entry = [this+0x100] + idx * 20, slot = its first word, record = [this+0xf4] + slot * 56, value = [record + field]. Same arithmetic
 * as the engine for a good handle; an index past the table, an unreadable entry, a slot past the record vector's size [this+0xf0] or
 * an unreadable record gives 0 (each binder's "use the default"). */
unsigned xv_handle(unsigned self, unsigned h, unsigned field) {
    unsigned idx = h & 0x0fffffffu, w, v;
    if (idx < *(const unsigned *)(self + 0xfc) &&
        xv_rd(*(const unsigned *)(self + 0x100) + idx * 20u, &w)) {
        unsigned slot = w & 0xffffu;
        if (slot < *(const unsigned *)(self + 0xf0) &&
            xv_rd(*(const unsigned *)(self + 0xf4) + slot * 56u + field, &v)) return v;
    }
    xv_log_bad(1, h);
    return 0;
}

/* DRB: 0x1778390's resource (this): writes [p+0x40], reads [p+0x38] -> [q+0xc] / [q+0x10] when p is not the cached one
 * ([cache+4], cache = its 9th argument), calls [vtable+0x54]. Null counts as bad too: with arg5 != 0 the engine would write [0x40]. */
int xv_res_bad(unsigned p, unsigned cache) {
    unsigned c, q, t;
    if (xv_obj(p, 0x44, 0x58)) {
        if (xv_rd(cache + 4, &c) && c == p) return 0;
        if (xv_try_read(p + 0x38, &q) && xv_rd(q + 0xc, &t) && xv_rd(q + 0x10, &t)) return 0;
    }
    xv_log_bad(2, p);
    return 1;
}

/* CUL: the cull loop of 0x18d3370 reads count 64-byte elements from data (worker thread). Every page of the array must be committed
 * and readable now: asked from the kernel each time (one VirtualQuery per region, usually one per bucket), never from the cache, because
 * these arrays are freed and replaced while the world loads (182804: first page readable, the next one gone). count is non-zero here. */
int xv_span_bad(unsigned data, unsigned count) {
    if (count <= 0x40000u && data >= 0x10000u && data <= XV_TOP - count * 64u) {
        unsigned a = data, end = data + count * 64u, n = 0;
        MEMORY_BASIC_INFORMATION mi;
        while (a < end && n++ < 64) {
            if (VirtualQuery((const void *)a, &mi, sizeof mi) != sizeof mi) break;
            if (mi.State != MEM_COMMIT || (mi.Protect & (PAGE_GUARD | PAGE_NOACCESS)) || !(mi.Protect & XV_READABLE)) break;
            unsigned next = (unsigned)mi.BaseAddress + (unsigned)mi.RegionSize;
            if (next <= a) break;
            a = next;
        }
        if (a >= end) return 0;
    }
    xv_log_bad(3, data);
    return 1;
}

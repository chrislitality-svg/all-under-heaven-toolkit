/* winmm.dll proxy for Total War: ATTILA (Windows, 32-bit): lifts the ~1029-column campaign map limit of the AI pathfinder
 * in empire.retail.dll and remaps east battle locations, in memory only (the Windows port of engine/dylib/xiyu_mapwidth.c; analysis in ../gen_sites.py).
 *  - every winmm export is passed through to the real system winmm.dll (fwd.S);
 *  - when empire.retail.dll is present (at once if it is the module importing us, else a watcher thread waits for it),
 *    gate 1: its PE TimeDateStamp and SizeOfImage must be those of the analysed build;
 *    gate 2: every byte of every site's verify window must be the original;
 *    only if both pass for ALL sites is anything written (VirtualProtect, 5-byte jmp + int3 fill, restore, FlushInstructionCache);
 *  - log: %LOCALAPPDATA%\xiyu\patch.log. Nothing is written to any game file. No DRM, steam_api or anti-tamper code is touched. */
#include <windows.h>
#include <stdarg.h>
#include "sites.h"
/* no C runtime (built with -nostdlib): only KERNEL32 and USER32 (wvsprintfA) are imported */
static int xmemcmp(const void *a, const void *b, unsigned n) { const unsigned char *x = a, *y = b; for (unsigned i = 0; i < n; i++) if (x[i] != y[i]) return 1; return 0; }
static void xmemcpy(void *a, const void *b, unsigned n) { unsigned char *x = a; const unsigned char *y = b; for (unsigned i = 0; i < n; i++) x[i] = y[i]; }

extern void *xf_ptr[];
extern const char *xf_names[];
extern unsigned xs_back[XS_NSITES];   /* BAT (a call) does not use its slot */
extern char xs_stub_set[], xs_stub_t1[], xs_stub_t2[], xs_stub_t3[], xs_stub_hlp[], xb_thunk[], xl_thunk[], xc_thunk[];
extern char xd_stub_drw[], xa_stub_ab0[], xa_stub_ab1[], xa_stub_ab2[], xw_stub_wld[];
extern char xd_stub_dr2[], xd_stub_dr3[];
extern char xt_stub_t84[], xc_stub_cmp[], xj_stub_jgr[];
extern char xg_thunk[]; extern unsigned xg_subf, xg_ctor;   /* 1.0 XTS: siege city by region */
extern char xk_stub[]; extern unsigned xk_ret_update, xk_ret_s1, xk_ret_s2, xk_ret_s3;   /* 1.0 XKD: campaign town look by region */
extern char xui_name[], xui_child[], xui_parent[], xui_parent_again[];
extern char xtdb_stub[]; void xtdb_invalidate(void);   /* 1.0-cg-tdb4: O(1) tile lookup cache */
extern char xq_stub_qn1[], xq_stub_qn2[], xq_stub_qn3[], xq_stub_qn4[];   /* 1.0-cg-tdb4: 秦 AI-turn loop */
extern char xr_stub_rn1[], xr_stub_rn2[]; extern unsigned xr_next1, xr_exit2, xr_call2;   /* 1.0-cg-tdb5: null reinforcement entry point */
extern char xm_stub_bce[];   /* 1.0-cg-tdb6: unusable per-category entry (Feishu #99) */
extern char xv_stub_txs[], xv_stub_mh1[], xv_stub_mh2[], xv_stub_mh3[], xv_stub_mh4[], xv_stub_drb[], xv_stub_cul[];   /* 1.0-cg-tdb7: reload guards (xv.c) */
unsigned xui_dtor, xui_vtables[XS_NUI_TABLES];
extern unsigned xj_rec, xj_top;   /* 1.0 JGR: the recursive call's return address; start of the current chain */
extern unsigned xd_skip, xa_fail, xd_tail, xd_skip2, xt_skip;
extern unsigned xb_uv, xl_rli, xc_fetch;
static void *const XS_STUB_BASE[XS_NBASE] = { xs_stub_set, xs_stub_t1, xs_stub_t2, xs_stub_t3, xs_stub_hlp, xb_thunk, xc_thunk };   /* order of sites.h */
/* 0.8.1-a: sites from XS_NLKP on (after the 17 lookup sites) */
static void *const XS_STUB_NEW[XS_NSITES - XS_NLKP] = { xd_stub_drw, xa_stub_ab0, xa_stub_ab1, xa_stub_ab2, xw_stub_wld, xd_stub_dr2, xd_stub_dr3, xt_stub_t84, xc_stub_cmp, xj_stub_jgr, xg_thunk, xk_stub, xui_name, xui_child, xui_parent, xui_parent_again, xtdb_stub, xq_stub_qn1, xq_stub_qn2, xq_stub_qn3, xq_stub_qn4, xr_stub_rn1, xr_stub_rn2, xm_stub_bce, xv_stub_txs, xv_stub_mh1, xv_stub_mh2, xv_stub_mh3, xv_stub_mh4, xv_stub_drb, xv_stub_cul };
static void *stub_of(int i) { return i < XS_NBASE ? XS_STUB_BASE[i] : i < XS_NLKP ? (void *)xl_thunk : XS_STUB_NEW[i - XS_NLKP]; }
static int is_lkp(int i) { return i >= XS_NBASE && i < XS_NLKP; }
static int is_tdb(int i) { const char *n = XS_SITES[i].name; return n[0] == 'T' && n[1] == 'D' && n[2] == 'B' && !n[3]; }   /* tdb4: QN1-QN4 come after TDB */
static int skip_site(int i, int clamp, int tdb_on) { return (!clamp && is_lkp(i)) || (!tdb_on && is_tdb(i)); }
void xlog(const char *fmt, ...);
static volatile LONG g_ui_null, g_jr_repair;
static volatile LONG g_rn_null;
void xr_log_null(int site) {   /* 1.0-cg-tdb5: RN1/RN2 skipped a reinforcement entry with no entry point */
    LONG n = InterlockedIncrement(&g_rn_null);
    if (n <= 5 || n == 100 || n == 10000 || n == 1000000)
        xlog("battle reinforcement guard RN%d: entry with no entry point (navy on a map without a naval entry?), skipped (%ld so far)", site, n);
}
void xui_log_null(int name) {
    LONG n = InterlockedIncrement(&g_ui_null);
    if (n <= 5 || n == 100 || n == 10000)
        xlog("UI click guard: missing context/component in %s, 0 Lua results (%ld so far)",
             name ? "IsComponentType/IsMessageType" : "ParentId/IsChildOf", n);
}

/* These link objects are two dwords: owner and partner link. See 716d60,
 * 716bb0 and 716ee0 for the layout, and 84c266 for the character's force. */
enum { JR_GARRISON_ID = 4, JR_NAVY_LINK = 0x74, JR_NAVY_PARTNER = 0x78, JR_CHARACTER_PARTNER = 0x1d4,
       JR_FORCE_LINK = 0x350, JR_FORCE_PARTNER = 0x354 };
typedef void (__attribute__((thiscall)) *jr_leave_fn)(unsigned garrison);
typedef void (__attribute__((thiscall)) *jr_link_fn)(unsigned link, unsigned force);
static jr_leave_fn xjr_leave;
static jr_link_fn xjr_link;

static int jr_read(unsigned address, unsigned *value) {
    SIZE_T got = 0;
    *value = 0;
    return address && ReadProcessMemory(GetCurrentProcess(), (const void *)address, value,
                                        sizeof(*value), &got) && got == sizeof(*value);
}

unsigned xjr_repair(unsigned garrison, unsigned character) {
    unsigned new_link, old_link, character_link, force = 0, old = 0, back, after = 0;
    const char *action = "no old link";
    /* The original getter can also return zero for a link with no owner.
     * Repair only a truly empty destination, as on Mac. */
    if (garrison && character && jr_read(garrison + JR_NAVY_PARTNER, &new_link) && !new_link &&
        jr_read(character + JR_CHARACTER_PARTNER, &character_link) && character_link &&
        jr_read(character_link, &force) && force &&
        jr_read(force + JR_FORCE_PARTNER, &old_link) && old_link) {
        if (jr_read(old_link, &old) && old && old_link == old + JR_NAVY_LINK &&
            jr_read(old + JR_NAVY_PARTNER, &back) && back == force + JR_FORCE_LINK) {
            xjr_leave(old);
            action = "left the old garrison";
        } else {
            const unsigned zero = 0;
            SIZE_T written = 0;
            if (WriteProcessMemory(GetCurrentProcess(), (void *)(force + JR_FORCE_PARTNER),
                                   &zero, sizeof(zero), &written) && written == sizeof(zero))
                action = "old link cleared";
            else
                action = "old link could not be cleared";
        }
        /* The original linker validates both sides again, including when the
         * native leave did not remove the link or the one-sided write failed. */
        xjr_link(garrison + JR_NAVY_LINK, force);
        if (jr_read(garrison + JR_NAVY_PARTNER, &new_link) && new_link) {
            if (!jr_read(new_link, &after)) after = 0;
        }
    }
    unsigned id = 0, old_id = 0;
    if (garrison) jr_read(garrison + JR_GARRISON_ID, &id);
    if (old) jr_read(old + JR_GARRISON_ID, &old_id);
    xlog("garrison link repair #%ld: force %08lx, target garrison %lu, previous garrison %lu; %s; %s",
         InterlockedIncrement(&g_jr_repair), (DWORD)force, (DWORD)id, (DWORD)old_id,
         action, after ? "joined" : "join skipped");
    return after;
}
/* called from the 0.8.1-a stubs (registers and flags saved there) */
static volatile LONG g_drw;
void xd_null(void) { LONG n = InterlockedIncrement(&g_drw); if (n <= 5 || n == 100 || n == 10000) xlog("draw guard: render item without resource skipped (A1, rva 18db58c), %ld so far", n); }
/* 0.9-hotfix (11-21): is this [obj+0x34] value usable as a render object? Called from the DR2/DR3 stubs with the candidate in hand.
 * The player logs show three shapes of bad value at the same site: 0 (nothing built), 0x000b70e6 / 0x0002e3ac (small numbers that are not
 * addresses at all), and 0x9ae0550d (freed memory). A range test alone cannot reject the middle class, so this asks the loader: the page must
 * be committed and readable, and the first dword (the vtable pointer the code immediately dereferences) must itself be a readable code
 * address. Everything the engine legitimately puts there passes; the three shapes above do not. Cost: one VirtualQuery per draw item, which
 * is why the log is rate-limited but the check itself is not. */
/* Never dereference a candidate directly: ReadProcessMemory on our own process goes through SEH in the kernel side and turns a bad
 * address into a FALSE return instead of an access violation inside our stub (which would crash harder than the bug we are fixing). */
/* Cost: this runs once per drawn item per frame and the campaign map draws tens of thousands of items, so the seven-kernel-call
 * probe (VirtualQuery + ReadProcessMemory chain) that hf1/hf2 used measurably dropped the frame rate - player report 11-21:
 * ~30 fps, about a third of the previous rate. It is replaced by arithmetic only, cheapest test first. Every bad value that
 * ever reached these sites in the shipped logs is caught by the first three tests:
 *   0x00000000  null                      -> test 1
 *   0x0003362d  odd, not 4-byte aligned   -> test 2
 *   0x000b70e6  odd, not 4-byte aligned   -> test 2
 *   0x0002e3ac  aligned but below 1 MB (0x100000) -> test 3
 * The one shape arithmetic cannot catch is a once-valid heap block that was freed but is still mapped readable. That case is
 * left to the dereference that follows (the code reads [obj] as a vtable and calls through it); catching it here would need the
 * per-frame cost that caused the regression. */
int xd_isbad(unsigned p) {
    if (!p) return 1;                          /* null: all 13 logged crashes at 0x84c2b3 */
    if (p & 3) return 1;                       /* not 4-byte aligned: no C++ object lives there (0x3362d, 0xb70e6) */
    if (p < 0x100000u) return 1;               /* below 1 MB: no heap, image or object lives there (0x2e3ac in the logs) */
    if (p >= 0xFFFF0000u) return 1;            /* 0.9-hf2c: above the user range only. attila.exe is LARGE_ADDRESS_AWARE (COFF 0x0122), so on
                                                * 64-bit Windows its heap reaches ~4 GB; hf1-hf2b rejected every object above 2 GB and skipped
                                                * valid render items once memory passed 2 GB (player 11-22: 10,000+ DR2 skips in 3 minutes) */
    /* one kernel call, not seven: "is this mapped readable" for the rest (an unmapped page). It cannot see a freed block
     * that is still mapped; 0x9ae0550d from the logs is odd and was caught by test 2, not here. ReadProcessMemory goes through SEH on the kernel side, so a bad address returns
     * FALSE instead of faulting inside our stub. 1 call per item instead of 7 keeps the draw path cheap. */
    { unsigned char b; SIZE_T got = 0;
      if (!ReadProcessMemory(GetCurrentProcess(), (const void *)p, &b, 1, &got) || got != 1) return 1; }
    return 0;
}
/* 1.0-cg-tdb6 (12-10, Feishu #99): site BCE, the per-category entry accessor 0xb79d00. Is this entry safe to dereference?
 * The callers read up to [entry+0x57] (0xb799f0: +0x2c / +0x44 through 0x1f0c00 / 0x290370; 0x1466e45: +0x14 after those; 0xb79b07
 * copies 0x24 bytes in 0x122840). The player's bad entry was 0x10. Tests, cheapest first:
 *   0             the code's own "no entry": not ours, returned unchanged, not logged;
 *   < 0x10000     Windows never maps the first 64 KB (0x10 in the crash). NOT 1 MB as xd_isbad: under address-space pressure the
 *                 allocator does hand out regions below 1 MB, and this guard exists for exactly that state;
 *   top           entry + 0x5f past 0xFFFE0000 (the LAA user-space end on 64-bit Windows; never treat >2 GB as bad: playbook 11-22);
 *   pages         the pages of entry and entry + 0x5f must be committed, readable and not guard pages (VirtualQuery).
 * No alignment test: a misaligned entry in a readable page does not crash, and a wrong "bad" would silently change the value the
 * engine uses. Cost: a page seen once is cached (32 slots), so a stable category table costs about 32 compares per call and no kernel
 * call (playbook 11-21: a kernel call per draw item cost two thirds of the frame rate). A cached page that is later released would
 * pass again: that is the old behaviour (crash), never worse. Freed-but-still-mapped memory cannot be seen by any of these tests. */
#define XM_READABLE (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)
static volatile unsigned g_mpage[32];
static volatile LONG g_mnext;
static volatile LONG g_mbad;
void xdiag_mem_line(const char *why);   /* diag.c */
static int xm_page_ok(unsigned pg) {
    for (int i = 0; i < 32; i++) if (g_mpage[i] == pg) return 1;
    MEMORY_BASIC_INFORMATION mi;
    if (VirtualQuery((const void *)(pg << 12), &mi, sizeof mi) != sizeof mi) return 0;
    if (mi.State != MEM_COMMIT || (mi.Protect & (PAGE_GUARD | PAGE_NOACCESS)) || !(mi.Protect & XM_READABLE)) return 0;
    g_mpage[InterlockedIncrement(&g_mnext) & 31] = pg;
    return 1;
}
__attribute__((noinline)) int xm_unusable(unsigned p) {
    if (p < 0x10000u || p > 0xFFFE0000u - 0x60u) return 1;
    return !xm_page_ok(p >> 12) || !xm_page_ok((p + 0x5fu) >> 12);
}
__attribute__((noinline)) void xm_log_bad(unsigned p) {
    LONG n = InterlockedIncrement(&g_mbad);
    if (n <= 5 || n == 100 || n == 10000 || n == 1000000)
        xlog("battle entry guard BCE (E+b79d23): category entry %08lx is not a usable pointer, treated as missing (%ld so far)", (DWORD)p, n);
    if (n == 1) xdiag_mem_line("entry guard BCE, first hit");
}
int xm_entry_bad(unsigned p) {   /* called from _xm_stub_bce with all registers and flags saved */
    if (!p) return 0;
    if (!xm_unusable(p)) return 0;
    xm_log_bad(p);
    return 1;
}
/* 0.9-hotfix hf1/hf2: the per-item render resources; k = 2 DR2 (0x18db6ba), 3 DR3 (0x18da52f), 4 T84 (0x84c2b3), 5 DRW, 6 CMP (0x794a57, hf2c) */
static volatile LONG g_dr2, g_dr3, g_t84, g_drw, g_cmp, g_jgr;
void xd_baditem(int k) {
    volatile LONG *c = (k == 3) ? &g_dr3 : (k == 4) ? &g_t84 : (k == 5) ? &g_drw : (k == 6) ? &g_cmp : &g_dr2;
    const char *nm = (k == 3) ? "DR3 18da52f" : (k == 4) ? "T84 84c2b3" : (k == 5) ? "DRW 18db58c" : (k == 6) ? "CMP 794a57" : "DR2 18db6ba";
    if (k == 7) { LONG m = InterlockedIncrement(&g_jgr); if (m <= 5 || m == 100 || m == 10000) xlog("join-garrison guard: JGR a179c0 planner recursion past 64 KB of stack, plan dropped (AI picks another move), %ld so far", m); return; }
    if (k == 6) { LONG m = InterlockedIncrement((LONG *)c); if (m <= 5 || m == 100 || m == 10000) xlog("compare guard: CMP 794a57 null argument -> not equal, %ld so far", m); return; }
    LONG n = InterlockedIncrement((LONG *)c);
    if (n <= 5 || n == 100 || n == 10000)
        xlog("draw guard: %s render item skipped (bad resource pointer), %ld so far", nm, n);
}
void xa_abort(int k) { static const unsigned rv[3] = {0x76a298, 0x76a32b, 0x76a496}; xlog("campaign model load ABORTED at exit %d (rva %x): the model is left without WORLD (A2 diagnostic)", k, rv[k & 3]); }
void xdiag_early(void), xdiag_hooks(HMODULE), xdiag_detach(void), xdiag_world(void);   /* diag.c (0.8.1-a2) */
int readable(const void *p, unsigned n);   /* diag.c */
/* 0.8.1-b (11-16, A2): the CAI region-data lookup 0xc83c40 returns a function-static default record (rva 0x248e96c, guard 0x248e9a4,
 * built once by ctor 0xa29760) when a handle is not found. Its empty hash map takes its head node (0x20) and bucket array (0x40) from
 * CA's small-object pools (0x7a1890). After the post-battle campaign reload that memory is gone but the static still points at it, and
 * the next lookup through it (0xc099b0) reads freed memory: the A2 crash (ROG 11-16 09:46 and 10:18/10:19, map E+248e96c both times).
 * Fix: at every WORLD created (each load and reload), if the static is already built, check it and build it again with the same ctor and
 * arguments (the old pieces are left alone, never freed: they are not ours any more). Every address is checked against the relocated code first. */
static unsigned g_base;
static void xr_default(void) {
    unsigned char *b = (unsigned char *)g_base;
    if (!b) return;
    static const unsigned char ctor_head[11] = { 0x66, 0x8b, 0x44, 0x24, 0x04, 0x56, 0x57, 0x8b, 0xf9, 0x6a, 0x20 };
    DWORD obj = g_base + 0x248e96c, guard = g_base + 0x248e9a4;
    if (xmemcmp(b + 0xa29760, ctor_head, 11) || *(DWORD *)(b + 0xc83cb5) != obj || *(DWORD *)(b + 0xc83ce1) != obj ||
        *(DWORD *)(b + 0xc83ca8) != guard || b[0xc83cee] != 0xe8 || (DWORD)(b + 0xc83cf3 + *(int *)(b + 0xc83cef)) != g_base + 0xa29760) {
        xlog("A2 default record: code does not match, left alone"); return; }
    LONG g = *(volatile LONG *)guard;
    if (g == 0 || g == -1) { xlog("A2 default record: not built yet (guard %ld), nothing to do", g); return; }
    DWORD *r = (DWORD *)obj, head = r[4], vb = r[6], ve = r[7];
    int ok = 0, bad = 0;
    if (readable((void *)head, 8) && ve == vb + 0x40 && readable((void *)vb, 0x40)) {
        ok = *(DWORD *)head == head;
        for (int i = 0; i < 16; i++) if (((DWORD *)vb)[i] != head) bad++;
    } else bad = -1;
    DWORD arg2 = *(DWORD *)(b + 0x1d31484), ctor = g_base + 0xa29760;
    __asm__ volatile("push $-1\n\tpush %1\n\tpush $0xffff\n\tcall *%2"
                     : "+c"(obj) : "r"(arg2), "r"(ctor) : "eax", "edx", "memory", "cc");
    xlog("A2 default record rebuilt at WORLD created: before head %08lx %s, buckets %08lx with %d of 16 slots wrong%s; now head %08lx buckets %08lx",
         head, ok ? "ok" : "BAD", vb, bad, bad ? " (stale: this was the A2 crash)" : "", r[4], r[6]);
}
void xv_invalidate(void);   /* xv.c (tdb7b): forget the reload guards' page cache - world 1's freed pages must not count as readable */
void xw_world(void *w) { xlog("campaign model load: WORLD created %08lx", (DWORD)w); xdiag_world(); xr_default(); xtdb_invalidate(); xv_invalidate(); }

static HMODULE g_real;
static volatile LONG g_done;

void xlog(const char *fmt, ...) {
    enum { FORMAT_CAP = 1024 };   /* wsprintfA / wvsprintfA buffer limit */
    static const wchar_t directory[] = L"\\xiyu", filename[] = L"\\patch.log";
    wchar_t path[MAX_PATH]; char line[1152];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, MAX_PATH);
    if (!n || n > MAX_PATH - (ARRAYSIZE(directory) - 1 + ARRAYSIZE(filename))) return;
    xmemcpy(path + n, directory, sizeof(directory));
    CreateDirectoryW(path, NULL);
    xmemcpy(path + n + ARRAYSIZE(directory) - 1, filename, sizeof(filename));
    SYSTEMTIME t; GetLocalTime(&t);
    int k = wsprintfA(line, "%04d-%02d-%02d %02d:%02d:%02d pid %lu ", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond, GetCurrentProcessId());
    if (k < 0 || k > (int)sizeof(line) - FORMAT_CAP - 2) return;
    va_list a; va_start(a, fmt); int len = wvsprintfA(line + k, fmt, a); va_end(a);
    if (len < 0 || len >= FORMAT_CAP) return;
    k += len;
    line[k++] = '\r'; line[k++] = '\n';
    HANDLE f = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    DWORD w; WriteFile(f, line, k, &w, NULL); CloseHandle(f);
}

static void load_real(void) {
    wchar_t p[MAX_PATH]; UINT n = GetSystemDirectoryW(p, MAX_PATH);
    if (!n || n >= MAX_PATH - 12) return;
    lstrcatW(p, L"\\winmm.dll");
    g_real = LoadLibraryW(p);
    if (!g_real) { xlog("winmm: cannot load the system winmm.dll (error %lu)", GetLastError()); return; }
    int miss = 0;
    for (int i = 0; xf_names[i]; i++) if (!(xf_ptr[i] = (void *)GetProcAddress(g_real, xf_names[i]))) miss++;
    if (miss) xlog("winmm: %d exports not in the system winmm.dll (never called by the game; left null)", miss);
}

/* 0 = patched, 1 = left alone (gate failed or already patched), -1 = write error */
static int patch(HMODULE m) {
    unsigned char *base = (unsigned char *)m;
    IMAGE_DOS_HEADER *d = (IMAGE_DOS_HEADER *)base;
    IMAGE_NT_HEADERS32 *nt = (IMAGE_NT_HEADERS32 *)(base + d->e_lfanew);
    if (d->e_magic != IMAGE_DOS_SIGNATURE || nt->Signature != IMAGE_NT_SIGNATURE) { xlog("empire.retail.dll: bad PE header, nothing written"); return 1; }
    if (nt->FileHeader.TimeDateStamp != XS_TIMESTAMP || nt->OptionalHeader.SizeOfImage != XS_SIZEOFIMAGE) {
        xlog("empire.retail.dll: other build (timestamp %08lx size %08lx, expected %08x %08x), nothing written",
             nt->FileHeader.TimeDateStamp, nt->OptionalHeader.SizeOfImage, XS_TIMESTAMP, XS_SIZEOFIMAGE);
        return 1;
    }
    /* the lookup clamp (sites from XS_NBASE on, check RLI) is on unless XIYU_LOOKUP_CLAMP=0;
     * the TDB O(1) cache (last site) is on unless XIYU_TDB_CACHE=0 */
    wchar_t sw[8];
    int clamp = !(GetEnvironmentVariableW(L"XIYU_LOOKUP_CLAMP", sw, 8) == 1 && sw[0] == L'0');
    int tdb_on = !(GetEnvironmentVariableW(L"XIYU_TDB_CACHE", sw, 8) == 1 && sw[0] == L'0');
    int nsites = XS_NSITES - (clamp ? 0 : (XS_NLKP - XS_NBASE)) - (tdb_on ? 0 : 1);   /* sites written */
    int bad = 0, already = 0;
    for (int i = 0; i < XS_NSITES; i++) {
        if (skip_site(i, clamp, tdb_on)) continue;
        const xs_site *s = &XS_SITES[i];
        const unsigned char *w = base + s->win_rva, *a = base + s->rva;
        if (xmemcmp(w, s->win, s->win_len) == 0) continue;
        if (a[0] == s->op && a + 5 + *(const int *)(a + 1) == (const unsigned char *)stub_of(i)) { already++; continue; }
        for (unsigned k = 0; k < s->win_len; k++)
            if (w[k] != s->win[k]) { xlog("site %s: byte at rva %x is %02x, expected %02x", s->name, s->win_rva + k, w[k], s->win[k]); break; }
        bad++;
    }
    for (int i = 0; i < XS_NCHECKS; i++) {
        const xs_check *c = &XS_CHECKS[i];
        if (!clamp && c->rva == XL_RLI_RVA) continue;
        if (xmemcmp(base + c->rva, c->win, c->len)) { xlog("check %s at rva %x does not match", c->name, c->rva); bad++; }
    }
    for (int i = 0; i < XS_NUI_TABLES; i++) {
        const unsigned *table = (const unsigned *)(base + XS_UI_TABLES[i][0]);
        if (table[2] == (unsigned)(base + XS_UI_TABLES[i][1]) &&
            table[7] == (unsigned)(base + XUI_STRING_RVA) &&
            table[8] == (unsigned)(base + XUI_COMPONENT_RVA)) continue;
        xlog("UI vtable at rva %x does not match", XS_UI_TABLES[i][0]);
        bad++;
    }
    if (!bad && already == nsites) { xlog("all %d sites already patched", nsites); return 1; }
    if (bad || already) { xlog("%d of %d sites/checks do not match (%d already patched): nothing written", bad + already, nsites + XS_NCHECKS + XS_NUI_TABLES, already); return 1; }
    xlog("empire.retail.dll at %08lx: build and all %d sites match, patching (lookup clamp %s, tdb cache %s)", (DWORD)base, nsites, clamp ? "on" : "off", tdb_on ? "on" : "off");
    for (int i = 0; i < XS_NSITES; i++) xs_back[i] = (unsigned)(base + XS_SITES[i].back);
    xb_uv = (unsigned)(base + XB_UV_RVA);
    xl_rli = (unsigned)(base + XL_RLI_RVA);
    xc_fetch = (unsigned)(base + XC_FETCH_RVA);
    xd_skip = (unsigned)(base + XD_SKIP_RVA);
    xd_tail = (unsigned)(base + 0x18db736u);      /* DR2 skip: reload edi=[esp+0x14], edx=[esp+0x1c] before add edi,esi / cmp / jb 0x18db618 */
    xd_skip2 = (unsigned)(base + 0x18da72fu);     /* DR3 skip: the sibling function's own "no more items" exit */
    xt_skip = (unsigned)(base + 0x84c16eu);       /* T84 skip: 0x84c050's own "the list is empty" exit (used at 0x84c2e6) */
    xa_fail = (unsigned)(base + XA_FAIL_RVA);
    xr_next1 = (unsigned)(base + 0x322cacu);     /* RN1 null: the reinforcement loop's next-entry path */
    xr_exit2 = (unsigned)(base + 0x2f19bbu);     /* RN2 null: 0x2f1460's own exit */
    xr_call2 = (unsigned)(base + 0x301ea0u);     /* RN2: the call the site replaced */
    xg_subf = (unsigned)(base + 0x735970u);      /* XTS: the original subculture lookup */
    xg_ctor = (unsigned)(base + 0xdfcd0u);       /* XTS: CA string ctor(this, const char *) */
    xk_ret_update = (unsigned)(base + 0xb21afau);   /* XKD: return addresses of the town-building calls of the display-set lookup */
    xk_ret_s1 = (unsigned)(base + 0xb295e7u); xk_ret_s2 = (unsigned)(base + 0xb2962fu); xk_ret_s3 = (unsigned)(base + 0xb29688u);
    xj_rec = (unsigned)(base + 0xa19644u);        /* JGR: return address of the planner's recursive call at 0xa1963f */
    xui_dtor = (unsigned)(base + XUI_DTOR_RVA);
    for (int i = 0; i < XS_NUI_TABLES; i++) xui_vtables[i] = (unsigned)(base + XS_UI_TABLES[i][0]);
    xjr_leave = (jr_leave_fn)(base + XJR_LEAVE_RVA);
    xjr_link = (jr_link_fn)(base + XJR_LINK_RVA);
    g_base = (unsigned)base;
    enum { SITE_BYTES = 32 };   /* tdb4: QN1-QN4 replace 25-30 bytes */
    unsigned char original[XS_NSITES][SITE_BYTES];
    DWORD protection[XS_NSITES];
    HANDLE process = GetCurrentProcess();
    int last_touched = -1;
    for (int i = 0; i < XS_NSITES; i++) {
        if (skip_site(i, clamp, tdb_on)) continue;
        const xs_site *s = &XS_SITES[i];
        unsigned char *a = base + s->rva, buf[SITE_BYTES];
        DWORD tmp;
        SIZE_T written = 0;
        if (s->len > sizeof(buf)) { xlog("site %s: patch length exceeds buffer", s->name); goto rollback; }
        buf[0] = (unsigned char)s->op; *(int *)(buf + 1) = (int)((unsigned char *)stub_of(i) - (a + 5));
        for (unsigned k = 5; k < s->len; k++) buf[k] = 0xCC;
        xmemcpy(original[i], a, s->len);
        if (!VirtualProtect(a, s->len, PAGE_EXECUTE_READWRITE, &protection[i])) {
            xlog("site %s: VirtualProtect failed (%lu)", s->name, GetLastError());
            goto rollback;
        }
        /* Include this site even if Windows only writes part of the buffer. */
        last_touched = i;
        if (!WriteProcessMemory(process, a, buf, s->len, &written) || written != s->len) {
            xlog("site %s: patch write failed (%lu of %u bytes)", s->name, (DWORD)written, s->len);
            goto rollback;
        }
        if (!VirtualProtect(a, s->len, protection[i], &tmp) || !FlushInstructionCache(process, a, s->len)) {
            xlog("site %s: patch finalization failed (%lu)", s->name, GetLastError());
            goto rollback;
        }
        if (!is_lkp(i)) xlog("site %s rva %x: jmp stub %08lx, back rva %x", s->name, s->rva, (DWORD)stub_of(i), s->back);
    }
    if (clamp) xlog("lookup clamp: %d MapImage calls of region_lookup_index -> -1 for index >= 255", XS_NLKP - XS_NBASE);
    xlog("UI click guard and garrison link repair: on");
    xlog("all sites matched, patched (pathfinder bitmap index wraps modulo 0x102000; battle locations remapped; CAI handle lookup bounded; 0.8.1 draw guard, A2 default-record rebuild, load log; join-garrison recursion guard; siege city by region; campaign town look by region; category entry guard; reload guards TXS/MH/DRB/CUL; %s%s)",
         tdb_on ? "tile lookup O(1) cache (tdb2 self-check)" : "tile lookup cache OFF (XIYU_TDB_CACHE=0)",
         clamp ? "; UI map slots clamped" : "");
    return 0;

rollback:
    bad = 0;
    for (int i = last_touched; i >= 0; i--) {
        if (skip_site(i, clamp, tdb_on)) continue;
        const xs_site *s = &XS_SITES[i];
        unsigned char *a = base + s->rva;
        DWORD tmp;
        int restored = 1;
        if (VirtualProtect(a, s->len, PAGE_EXECUTE_READWRITE, &tmp)) {
            xmemcpy(a, original[i], s->len);
        } else {
            SIZE_T written = 0;
            restored = WriteProcessMemory(process, a, original[i], s->len, &written) && written == s->len;
        }
        int protected = VirtualProtect(a, s->len, protection[i], &tmp);
        int flushed = FlushInstructionCache(process, a, s->len);
        if (!restored || !protected || !flushed) {
            xlog("site %s: rollback failed", s->name);
            bad++;
        }
    }
    if (bad) {
        xlog("patch FAILED, rollback incomplete, terminating game");
        TerminateProcess(process, 1);
        __builtin_trap();
    }
    xlog("patch FAILED, all sites restored");
    return -1;
}

static void try_patch(HMODULE m) {
    /* The diagnostic import hooks also write into the game image. */
    if (InterlockedExchange(&g_done, 1) == 0 && patch(m) == 0) xdiag_hooks(m);
}

static DWORD WINAPI watcher(LPVOID arg) {
    (void)arg;
    for (int i = 0; i < 6000 && !g_done; i++) {         /* up to 10 minutes */
        HMODULE m = GetModuleHandleW(L"empire.retail.dll");
        if (m) { try_patch(m); return 0; }
        Sleep(100);
    }
    if (!g_done) xlog("empire.retail.dll never appeared in 10 minutes; nothing patched");
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE h, DWORD why, LPVOID r) {
    (void)r;
    if (why == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(h);
        load_real();
        xlog("xiyu winmm proxy W1 loaded (1.0-cg-tdb7c)");
        xdiag_early();
        HMODULE m = GetModuleHandleW(L"empire.retail.dll");
        if (m) try_patch(m);                            /* the usual case: empire.retail.dll imports winmm, so it is mapped and relocated */
        else { HANDLE t = CreateThread(NULL, 0, watcher, NULL, 0, NULL); if (t) CloseHandle(t); else xlog("watcher thread failed (%lu)", GetLastError()); }
    }
    if (why == DLL_PROCESS_DETACH && r) xdiag_detach();
    return TRUE;
}

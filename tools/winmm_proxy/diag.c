/* 0.8.1-b1 RELEASE (11-16, haidong; from the 0.8.1-a2/b test logger): light exit and crash log for players' patch.log.
 * Release differences: no heartbeat file, no C++ throw log, at most 8 access-violation lines, at most 1 small dump (no extra memory,
 * no data segments) and only on the fatal paths CA writes no dump for; a real crash only logs its registers (CA writes its dump).
 * Original header: 0.8.1-a2 (11-16, haidong): exit and crash logger, for the 龟兹 loading crash (A4) that ends the process without a CA crash dump.
 * Diagnostics only: nothing here changes what the game does. Every hook logs, then calls the original with the same arguments.
 *  1. Import hooks in empire.retail.dll (its own import table, in memory; only after patch() has run):
 *     KERNEL32 TerminateProcess (CA kills itself with TerminateProcess(self, 0) after 183 fatal parse errors: see ../term_sites.txt),
 *     ExitProcess, UnhandledExceptionFilter, SetUnhandledExceptionFilter (the static CRT clears it to NULL before its own fatal exits),
 *     IsProcessorFeaturePresent (its only callers with 0x17 = PF_FASTFAIL_AVAILABLE sit right before __fastfail), USER32 MessageBoxW.
 *  2. A first-chance exception handler (AddVectoredExceptionHandler): stack overflow, fast-fail and heap codes always; access
 *     violations and C++ throws (with the thrown type name) the first few times. It always returns EXCEPTION_CONTINUE_SEARCH.
 *  3. A monitor thread: %LOCALAPPDATA%\xiyu\heartbeat.txt rewritten every 2 s (time + memory), so a silent death is dated;
 *     a "memory:" line in patch.log each time used address space passes another 256 MB above 1.5 GB.
 *     1.0-cg-tdb6 (12-10, Feishu #99): every 30 s also the largest free block; a "memory (largest free block falling)" line at
 *     512/384/256/192/128/64 MB, and once per run below 256 MB a "LOW ADDRESS SPACE" line plus %LOCALAPPDATA%\xiyu\memory_low.txt
 *     (a flag a script or the log collector can read). Nothing is shown in game from here: the DLL draws no UI.
 *  4. On a fatal path (terminate/exit with a code, fast-fail, unhandled exception, stack overflow) one minidump
 *     %LOCALAPPDATA%\xiyu\xiyu_*.dmp (dbghelp, written by a helper thread; at most 2 per run).
 * The stack line lists return addresses inside empire.retail.dll as E+rva (checked: a call instruction ends right there). */
#include <windows.h>
#include <psapi.h>
void xlog(const char *fmt, ...);

static DWORD g_eb, g_es;                    /* empire.retail.dll base and size */
static volatile LONG g_ndump, g_nav, g_ncpp, g_nsuef, g_nmb, g_vehdepth, g_dying;
static DWORD g_peak_mb;

/* ---------- small helpers (no C runtime) ---------- */
int readable(const void *p, unsigned n) {   /* committed, readable, not a guard page, for all n bytes (no probing) */
    const char *a = p, *e = a + n;
    if (!p || e < a) return 0;
    while (a < e) {
        MEMORY_BASIC_INFORMATION mi;
        if (VirtualQuery(a, &mi, sizeof mi) != sizeof mi || mi.State != MEM_COMMIT || (mi.Protect & (PAGE_GUARD | PAGE_NOACCESS)) ||
            !(mi.Protect & (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY))) return 0;
        a = (const char *)mi.BaseAddress + mi.RegionSize;
    }
    return 1;
}
static void where(DWORD a, char *out) {     /* "E+1234" or "kernelbase.dll+1234" or "1234abcd" */
    if (a >= g_eb && a < g_eb + g_es) { wsprintfA(out, "E+%lx", a - g_eb); return; }
    HMODULE m; char p[MAX_PATH];
    if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCSTR)a, &m) &&
        GetModuleFileNameA(m, p, MAX_PATH)) {
        char *b = p; for (char *q = p; *q; q++) if (*q == '\\' || *q == '/') b = q + 1;
        wsprintfA(out, "%.60s+%lx", b, a - (DWORD)m); return;
    }
    wsprintfA(out, "%08lx", a);
}
static int is_ret(DWORD v) {                /* v follows a call inside empire.retail.dll */
    if (v < g_eb + 8 || v >= g_eb + g_es) return 0;
    const unsigned char *p = (const unsigned char *)v;
    if (p[-5] == 0xE8) return 1;                                            /* call rel32 */
    if (p[-6] == 0xFF && (p[-5] & 0x38) == 0x10) return 1;                  /* call [abs] / [reg+d32] */
    if (p[-3] == 0xFF && (p[-2] & 0x38) == 0x10 && (p[-2] & 0xC0) == 0x40) return 1;   /* call [reg+d8] */
    if (p[-2] == 0xFF && (p[-1] & 0x38) == 0x10 && (p[-1] & 0xC0) != 0x80) return 1;   /* call reg / [reg] */
    if (p[-7] == 0xFF && (p[-6] & 0x38) == 0x10 && (p[-6] & 7) == 4) return 1;          /* call [sib+d32] */
    if (p[-4] == 0xFF && (p[-3] & 0x38) == 0x10 && (p[-3] & 7) == 4) return 1;          /* call [sib+d8] */
    return 0;
}
static void stack_line(const char *tag, const DWORD *sp, int maxn) {
    char line[900]; int k = 0, n = 0;
    MEMORY_BASIC_INFORMATION mi;                                            /* any thread's stack: the committed region holding sp */
    if (!g_eb || VirtualQuery(sp, &mi, sizeof mi) != sizeof mi || mi.State != MEM_COMMIT || (mi.Protect & (PAGE_GUARD | PAGE_NOACCESS))) { xlog("%s stack: not readable", tag); return; }
    const DWORD *top = (const DWORD *)((char *)mi.BaseAddress + mi.RegionSize);
    for (const DWORD *p = sp; p < top && p < sp + 8192 && n < maxn && k < 820; p++)
        if (is_ret(*p)) { k += wsprintfA(line + k, " E+%lx", *p - g_eb); n++; }
    line[k] = 0;
    xlog("%s stack:%s", tag, n ? line : " (no empire.retail.dll frames)");
}

/* ---------- memory ---------- */
typedef BOOL (WINAPI *pmi_t)(HANDLE, PROCESS_MEMORY_COUNTERS *, DWORD);
static pmi_t g_pmi;
static void mem_now(DWORD *used_mb, DWORD *priv_mb, DWORD *total_mb) {
    MEMORYSTATUSEX ms; ms.dwLength = sizeof ms;
    *used_mb = *priv_mb = *total_mb = 0;
    if (GlobalMemoryStatusEx(&ms)) { *total_mb = (DWORD)(ms.ullTotalVirtual >> 20); *used_mb = (DWORD)((ms.ullTotalVirtual - ms.ullAvailVirtual) >> 20); }
    PROCESS_MEMORY_COUNTERS_EX pc; pc.cb = sizeof pc;
    if (g_pmi && g_pmi(GetCurrentProcess(), (PROCESS_MEMORY_COUNTERS *)&pc, sizeof pc)) *priv_mb = (DWORD)(pc.PrivateUsage >> 20);
}
static DWORD largest_free_mb(void) {
    MEMORY_BASIC_INFORMATION mi; DWORD best = 0; unsigned char *a = (unsigned char *)0x10000;
    while (VirtualQuery(a, &mi, sizeof mi) == sizeof mi) {
        if (mi.State == MEM_FREE && mi.RegionSize > best) best = mi.RegionSize;
        unsigned char *nx = (unsigned char *)mi.BaseAddress + mi.RegionSize;
        if (nx <= a) break;
        a = nx;
    }
    return best >> 20;
}
static void mem_line(const char *why) {
    DWORD u, p, t; mem_now(&u, &p, &t);
    xlog("memory (%s): address space used %lu of %lu MB, private %lu MB, largest free block %lu MB, peak used %lu MB", why, u, t, p, largest_free_mb(), g_peak_mb > u ? g_peak_mb : u);
}

/* 1.0-cg-tdb6 (12-10, Feishu #99): the 3 h 47 min crash came with the largest free block at 179 MB (1006 MB at start of play).
 * Watch that number, not just "used": the 32-bit engine fails on one big allocation long before the address space is full. */
static const DWORD g_low_levels[] = { 512, 384, 256, 192, 128, 64, 0 };
static int g_low_ix, g_low_flag;
static void low_space_flag(DWORD lf, DWORD used) {
    wchar_t path[MAX_PATH]; DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, MAX_PATH);
    if (!n || n >= MAX_PATH - 40) return;
    lstrcatW(path, L"\\xiyu\\memory_low.txt");
    HANDLE f = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    SYSTEMTIME s; GetLocalTime(&s); char line[256];
    int k = wsprintfA(line, "%04d-%02d-%02d %02d:%02d:%02d pid %lu: largest free block %lu MB, address space used %lu MB. Save, quit and restart the game.\r\n",
                      s.wYear, s.wMonth, s.wDay, s.wHour, s.wMinute, s.wSecond, GetCurrentProcessId(), lf, used);
    DWORD w; if (k > 0) WriteFile(f, line, (DWORD)k, &w, NULL);
    CloseHandle(f);
}
static void low_space_check(DWORD used) {
    if (!g_low_levels[g_low_ix]) return;
    DWORD lf = largest_free_mb();
    if (lf >= g_low_levels[g_low_ix]) return;
    while (g_low_levels[g_low_ix] && lf < g_low_levels[g_low_ix]) g_low_ix++;
    mem_line("largest free block falling");
    if (lf < 256 && !g_low_flag) {
        g_low_flag = 1;
        xlog("LOW ADDRESS SPACE: largest free block %lu MB (32-bit game). Long sessions and repeated loads fragment memory; a battle or turn may crash soon. Save, quit and restart.", lf);
        low_space_flag(lf, used);
    }
}
void xdiag_mem_line(const char *why) { mem_line(why); }   /* xiyu_patch.c: first BCE guard hit */

/* ---------- minidump ---------- */
typedef BOOL (WINAPI *mdw_t)(HANDLE, DWORD, HANDLE, DWORD, void *, void *, void *);
typedef struct { DWORD tid; EXCEPTION_POINTERS *ep; BOOL client; } mdx_t;   /* MINIDUMP_EXCEPTION_INFORMATION (packed 4) */
static struct { EXCEPTION_POINTERS *ep; DWORD tid; const char *why; const DWORD *so_sp; } g_dj;
static HANDLE g_ev_req, g_ev_done;
static void dump_one(void);
static DWORD WINAPI dump_thread(LPVOID arg) {  /* made once in xdiag_early, so no fault path creates a thread or takes the loader lock */
    (void)arg;
    for (;;) { WaitForSingleObject(g_ev_req, INFINITE); dump_one(); SetEvent(g_ev_done); }
    return 0;
}
static void dump_one(void) {
    if (g_dj.so_sp) { char at[80]; where((DWORD)g_dj.ep->ExceptionRecord->ExceptionAddress, at); xlog("exception c00000fd at %s (stack overflow)", at); }
    if (g_dj.so_sp) { stack_line(g_dj.why, g_dj.so_sp, 24); mem_line(g_dj.why); }    /* stack overflow: logged from here, not on the full stack */
    HMODULE h = LoadLibraryW(L"dbghelp.dll");
    mdw_t w = h ? (mdw_t)GetProcAddress(h, "MiniDumpWriteDump") : 0;
    if (!w) { xlog("minidump (%s): dbghelp.dll MiniDumpWriteDump not available", g_dj.why); return; }
    wchar_t path[MAX_PATH]; DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, MAX_PATH);
    if (!n || n >= MAX_PATH - 60) return;
    SYSTEMTIME t; GetLocalTime(&t); wchar_t nm[64];
    wsprintfW(nm, L"\\xiyu\\xiyu_%04d%02d%02d_%02d%02d%02d.dmp", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
    lstrcatW(path, nm);
    HANDLE f = CreateFileW(path, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (f == INVALID_HANDLE_VALUE) { xlog("minidump (%s): cannot create the file (%lu)", g_dj.why, GetLastError()); return; }
    mdx_t x = { g_dj.tid, g_dj.ep, FALSE };
    /* DataSegs 0x1 (module globals: the A2 record is one) + Normal + IndirectlyReferencedMemory 0x40 + ProcessThreadData 0x100 + FullMemoryInfo 0x800 + ThreadInfo 0x1000 + UnloadedModules 0x20 */
    BOOL ok = w(GetCurrentProcess(), GetCurrentProcessId(), f, 0x1000 | 0x20, g_dj.ep ? &x : NULL, NULL, NULL);
    DWORD e = GetLastError(), sz = GetFileSize(f, NULL); CloseHandle(f);
    char a[MAX_PATH]; WideCharToMultiByte(CP_UTF8, 0, nm + 6, -1, a, MAX_PATH, NULL, NULL);
    if (ok) xlog("minidump (%s): written %%LOCALAPPDATA%%\\xiyu\\%s, %lu KB", g_dj.why, a, sz >> 10);
    else xlog("minidump (%s): MiniDumpWriteDump failed (error %08lx), %lu bytes written", g_dj.why, e, sz);
}
static void dump(const char *why, EXCEPTION_POINTERS *ep, const DWORD *so_sp) {
    if (InterlockedIncrement(&g_ndump) > 1) return;
    g_dj.ep = ep; g_dj.tid = GetCurrentThreadId(); g_dj.why = why; g_dj.so_sp = so_sp;
    if (!g_ev_req) return;
    ResetEvent(g_ev_done); SetEvent(g_ev_req);
    if (WaitForSingleObject(g_ev_done, 20000) != WAIT_OBJECT_0 && !so_sp) xlog("minidump (%s): still writing after 20 s, going on", why);
}
static void fatal(const char *why, EXCEPTION_POINTERS *ep, const DWORD *sp) {
    InterlockedExchange(&g_dying, 1);
    stack_line(why, sp, 24);
    mem_line(why);
    dump(why, ep, NULL);
}

/* ---------- import hooks ---------- */
typedef BOOL (WINAPI *tp_t)(HANDLE, UINT);
typedef VOID (WINAPI *ep_t)(UINT);
typedef LONG (WINAPI *uef_t)(EXCEPTION_POINTERS *);
typedef LPTOP_LEVEL_EXCEPTION_FILTER (WINAPI *suef_t)(LPTOP_LEVEL_EXCEPTION_FILTER);
typedef BOOL (WINAPI *ipf_t)(DWORD);
typedef int (WINAPI *mbw_t)(HWND, LPCWSTR, LPCWSTR, UINT);
static tp_t o_tp; static ep_t o_ep; static uef_t o_uef; static suef_t o_suef; static ipf_t o_ipf; static mbw_t o_mbw;
/* tdb7b: VirtualFree from empire.retail.dll forgets the freed pages in the reload guards' page cache (xv.c). MEM_RELEASE frees the
 * whole reservation (size 0): its regions are measured with VirtualQuery before the call. The pages are forgotten after the call,
 * so a check racing with the free can only re-learn them as unreadable. (Heap frees inside ntdll do not come through here: that is
 * why the guards' reads are fault-safe as well.) */
typedef BOOL (WINAPI *vf_t)(LPVOID, SIZE_T, DWORD);
static vf_t o_vf;
void xv_forget(unsigned base, unsigned size);
__attribute__((noinline)) unsigned xv_release_size(unsigned a) {
    MEMORY_BASIC_INFORMATION mi; unsigned total = 0, alloc;
    if (VirtualQuery((const void *)a, &mi, sizeof mi) != sizeof mi || mi.State == MEM_FREE) return 0;
    alloc = (unsigned)mi.AllocationBase;
    for (int n = 0; n < 4096; n++) {
        total += (unsigned)mi.RegionSize;
        if (VirtualQuery((const void *)(a + total), &mi, sizeof mi) != sizeof mi || (unsigned)mi.AllocationBase != alloc || mi.State == MEM_FREE) break;
    }
    return total;
}
static BOOL WINAPI h_vf(LPVOID p, SIZE_T size, DWORD type) {
    unsigned base = (unsigned)p, n = (type & MEM_RELEASE) ? xv_release_size(base) : (unsigned)size;
    BOOL r = o_vf(p, size, type);
    if (r && (type & (MEM_RELEASE | MEM_DECOMMIT))) {
        if (n) xv_forget(base & ~0xfffu, n + (base & 0xfffu));
    }
    return r;
}

static BOOL WINAPI h_tp(HANDLE h, UINT code) {
    DWORD ra = (DWORD)__builtin_return_address(0); char w[80]; where(ra, w);
    if (h == GetCurrentProcess() || GetProcessId(h) == GetCurrentProcessId()) {
        xlog("TerminateProcess(this process, %u) called from %s: CA fatal exit, no CA dump (look the caller up in term_sites.txt)", code, w);
        fatal("terminate", NULL, (const DWORD *)__builtin_frame_address(0));
    }
    return o_tp(h, code);
}
static VOID WINAPI h_ep(UINT code) {
    DWORD ra = (DWORD)__builtin_return_address(0); char w[80]; where(ra, w);
    xlog("ExitProcess(%u) called from %s", code, w);
    if (code) fatal("exit", NULL, (const DWORD *)__builtin_frame_address(0)); else { InterlockedExchange(&g_dying, 1); mem_line("exit 0"); }
    o_ep(code);
}
static LONG WINAPI h_uef(EXCEPTION_POINTERS *ep) {
    DWORD ra = (DWORD)__builtin_return_address(0); char w[80], at[80]; where(ra, w);
    EXCEPTION_RECORD *er = ep && readable(ep, 8) ? ep->ExceptionRecord : NULL;
    if (er && readable(er, sizeof *er)) where((DWORD)er->ExceptionAddress, at); else lstrcpyA(at, "?");
    xlog("UnhandledExceptionFilter called from %s: exception %08lx at %s (CRT fatal path when the filter was reset to NULL)", w, er ? er->ExceptionCode : 0, at);
    fatal("unhandled", ep, (const DWORD *)__builtin_frame_address(0));
    return o_uef(ep);
}
/* our crash filter sits in front of CA's: on a real crash (CA would write its dump next) it logs the registers and writes
 * our dump with the extra memory, then calls CA's filter as before. */
static LPTOP_LEVEL_EXCEPTION_FILTER g_ca_filter; static volatile LONG g_wrapped;
static LONG WINAPI xuef(EXCEPTION_POINTERS *ep) {
    EXCEPTION_RECORD *er = ep ? ep->ExceptionRecord : NULL;
    if (er && er->ExceptionCode != EXCEPTION_STACK_OVERFLOW && !g_dying) {
        CONTEXT *c = ep->ContextRecord; char at[80]; where((DWORD)er->ExceptionAddress, at);
        xlog("crash %08lx at %s (%s %08lx): eax=%08lx ebx=%08lx ecx=%08lx edx=%08lx esi=%08lx edi=%08lx ebp=%08lx esp=%08lx; CA's crash handler runs next",
             er->ExceptionCode, at, er->ExceptionInformation[0] == 8 ? "exec" : er->ExceptionInformation[0] ? "write" : "read", er->ExceptionInformation[1],
             c->Eax, c->Ebx, c->Ecx, c->Edx, c->Esi, c->Edi, c->Ebp, c->Esp);
        InterlockedExchange(&g_dying, 1); stack_line("crash", (const DWORD *)c->Esp, 24); mem_line("crash");
    }
    return g_ca_filter ? g_ca_filter(ep) : EXCEPTION_CONTINUE_SEARCH;
}
static LPTOP_LEVEL_EXCEPTION_FILTER WINAPI h_suef(LPTOP_LEVEL_EXCEPTION_FILTER f) {
    LONG n = InterlockedIncrement(&g_nsuef);
    char w[80], fw[80];
    if (n <= 6) { where((DWORD)__builtin_return_address(0), w); if (f) where((DWORD)f, fw); else lstrcpyA(fw, "NULL"); }
    if (f) {                                                            /* the game sets its filter: ours goes (back) on top and calls theirs */
        LPTOP_LEVEL_EXCEPTION_FILTER r = o_suef(xuef);
        if (r == xuef) r = g_ca_filter;
        g_ca_filter = f; g_wrapped = 1;
        if (n <= 6) xlog("SetUnhandledExceptionFilter(%s) from %s: chained behind the diag crash filter", fw, w);
        return r;
    }
    LPTOP_LEVEL_EXCEPTION_FILTER r = o_suef(NULL);                      /* NULL (the CRT before a fatal exit): exactly as asked, ours goes too */
    if (r == xuef) r = g_ca_filter;
    g_wrapped = 0; g_ca_filter = NULL;
    if (n <= 6) xlog("SetUnhandledExceptionFilter(NULL) called from %s", w);
    return r;
}
static BOOL WINAPI h_ipf(DWORD feat) {
    if (feat == 0x17) {                                                /* PF_FASTFAIL_AVAILABLE: the CRT is about to __fastfail */
        char w[80]; where((DWORD)__builtin_return_address(0), w);
        xlog("fast-fail check (PF_FASTFAIL_AVAILABLE) from %s: the C runtime is about to end the process (abort / invalid parameter / buffer check)", w);
        fatal("fastfail", NULL, (const DWORD *)__builtin_frame_address(0));
    }
    return o_ipf(feat);
}
static int WINAPI h_mbw(HWND hw, LPCWSTR text, LPCWSTR cap, UINT type) {
    if (InterlockedIncrement(&g_nmb) <= 20) {
        char a[400], b[120]; a[0] = b[0] = 0;
        if (text) WideCharToMultiByte(CP_UTF8, 0, text, -1, a, sizeof a - 1, NULL, NULL);
        if (cap) WideCharToMultiByte(CP_UTF8, 0, cap, -1, b, sizeof b - 1, NULL, NULL);
        a[sizeof a - 1] = b[sizeof b - 1] = 0;
        char w[80]; where((DWORD)__builtin_return_address(0), w);
        xlog("MessageBoxW from %s: [%s] %s", w, b, a);
    }
    return o_mbw(hw, text, cap, type);
}

static int iat_hook(unsigned char *base, const char *dll, const char *fn, void *hook, void **orig) {
    IMAGE_NT_HEADERS32 *nt = (IMAGE_NT_HEADERS32 *)(base + ((IMAGE_DOS_HEADER *)base)->e_lfanew);
    IMAGE_DATA_DIRECTORY *dd = &nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!dd->VirtualAddress) return 0;
    for (IMAGE_IMPORT_DESCRIPTOR *d = (IMAGE_IMPORT_DESCRIPTOR *)(base + dd->VirtualAddress); d->Name; d++) {
        if (lstrcmpiA((char *)base + d->Name, dll) || !d->OriginalFirstThunk) continue;
        IMAGE_THUNK_DATA32 *on = (IMAGE_THUNK_DATA32 *)(base + d->OriginalFirstThunk), *ft = (IMAGE_THUNK_DATA32 *)(base + d->FirstThunk);
        for (; on->u1.AddressOfData; on++, ft++) {
            if (on->u1.Ordinal & IMAGE_ORDINAL_FLAG32) continue;
            if (lstrcmpA((char *)((IMAGE_IMPORT_BY_NAME *)(base + on->u1.AddressOfData))->Name, fn)) continue;
            HMODULE om;                                                     /* bound already: the slot points into another loaded module */
            if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCSTR)ft->u1.Function, &om) ||
                om == (HMODULE)base) { xlog("diag: %s slot not bound (%08lx), left alone", fn, ft->u1.Function); return 0; }
            DWORD old, tmp;
            if (!VirtualProtect(&ft->u1.Function, 4, PAGE_READWRITE, &old)) return 0;
            *orig = (void *)ft->u1.Function;
            __asm__ volatile("" ::: "memory");                          /* the original pointer is stored before the slot points at the hook */
            ft->u1.Function = (DWORD)hook;
            VirtualProtect(&ft->u1.Function, 4, old, &tmp);
            return 1;
        }
    }
    return 0;
}

/* ---------- first-chance exceptions ---------- */
static void cpp_type(EXCEPTION_RECORD *er, char *out) {        /* MSVC C++ exception: params[2] = ThrowInfo* (32-bit, absolute) */
    lstrcpyA(out, "?");
    if (er->NumberParameters < 3) return;
    DWORD *ti = (DWORD *)er->ExceptionInformation[2];
    if (!readable(ti, 16)) return;
    DWORD *cta = (DWORD *)ti[3]; if (!readable(cta, 8) || cta[0] < 1) return;
    DWORD *ct = (DWORD *)cta[1]; if (!readable(ct, 8)) return;
    char *nm = (char *)ct[1] + 8; if (!readable(nm, 4)) return;
    int i = 0; while (i < 100 && readable(nm + i, 1) && nm[i]) { out[i] = nm[i]; i++; } out[i] = 0;
}
/* tdb7b: the fault-safe read of the reload guards (stubs.S _xv_try_read): an access violation or guard-page hit exactly at its one
 * load resumes at its "failed" exit. Anything else is not ours. Kept first in the VEH and free of calls, so it cannot recurse. */
extern char xv_try_read_at[], xv_try_read_fail[];
static volatile LONG g_xv_faults;
__attribute__((noinline)) LONG xv_veh_fixup(EXCEPTION_POINTERS *ep) {
    DWORD c = ep->ExceptionRecord->ExceptionCode;
    if ((c == EXCEPTION_ACCESS_VIOLATION || c == STATUS_GUARD_PAGE_VIOLATION) && ep->ContextRecord->Eip == (DWORD)xv_try_read_at) {
        ep->ContextRecord->Eip = (DWORD)xv_try_read_fail;
        g_xv_faults++;
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    return EXCEPTION_CONTINUE_SEARCH;
}
static LONG CALLBACK veh(EXCEPTION_POINTERS *ep) {
    if (xv_veh_fixup(ep) == EXCEPTION_CONTINUE_EXECUTION) return EXCEPTION_CONTINUE_EXECUTION;
    EXCEPTION_RECORD *er = ep->ExceptionRecord; DWORD c = er->ExceptionCode;
    if (c == 0x406D1388 || c == 0x40010006 || c == 0x4001000A || c == 0x80000003 || c == 0x80000004) return EXCEPTION_CONTINUE_SEARCH;
    if (InterlockedIncrement(&g_vehdepth) > 3) { InterlockedDecrement(&g_vehdepth); return EXCEPTION_CONTINUE_SEARCH; }
    const DWORD *sp = (const DWORD *)ep->ContextRecord->Esp;
    if (c == EXCEPTION_STACK_OVERFLOW) {      /* about 3 KB of stack left: no logging here, the waiting helper thread logs and dumps */
        g_dying = 1; dump("stack overflow", ep, sp);
        InterlockedDecrement(&g_vehdepth); return EXCEPTION_CONTINUE_SEARCH;
    }
    char at[80]; where((DWORD)er->ExceptionAddress, at);
    if (c == 0xC0000409 || c == 0xC0000374 || c == 0xC0000017 || c == 0x40000015 || c == 0xC0000420 || c == 0xC000041D) {
        xlog("exception %08lx at %s (first chance; %s)", c, at, c == 0xC0000017 ? "no memory" :
             c == 0xC0000374 ? "heap corruption" : c == 0xC0000409 ? "fast fail / buffer check" : "fatal");
        fatal("fatal exception", ep, sp);
    } else if (c == 0xE06D7363) {
        char t[110]; cpp_type(er, t);
        LONG n = InterlockedIncrement(&g_ncpp);
        static volatile LONG nba;
        int alloc = t[0] && (lstrcmpA(t, ".?AVbad_alloc@std@@") == 0) && InterlockedIncrement(&nba) <= 5;
        if (alloc) { xlog("C++ exception %s thrown at %s (first chance, %ld so far)", t, at, n); if (alloc || n <= 3) stack_line("C++ throw", sp, 16); }
        if (alloc) mem_line("bad_alloc");
    } else if (c == EXCEPTION_ACCESS_VIOLATION) {
        LONG n = InterlockedIncrement(&g_nav);
        static DWORD seen[32]; static volatile LONG nseen; int fresh = 1;
        for (LONG i = 0; i < nseen && i < 32; i++) if (seen[i] == (DWORD)er->ExceptionAddress) fresh = 0;
        if (fresh) { LONG idx = InterlockedIncrement(&nseen); if (idx <= 8) seen[idx - 1] = (DWORD)er->ExceptionAddress; else fresh = 0; }
        if (fresh) {
            xlog("access violation (%s %08lx) at %s, eax=%08lx ecx=%08lx edx=%08lx esi=%08lx edi=%08lx (first chance, %ld so far)",
                 er->ExceptionInformation[0] == 8 ? "exec" : er->ExceptionInformation[0] ? "write" : "read", er->ExceptionInformation[1], at,
                 ep->ContextRecord->Eax, ep->ContextRecord->Ecx, ep->ContextRecord->Edx, ep->ContextRecord->Esi, ep->ContextRecord->Edi, n);
            if (n <= 2) stack_line("access violation", sp, 16);
        }
    } else if (er->ExceptionFlags & EXCEPTION_NONCONTINUABLE) {
        static volatile LONG nnc;
        if (InterlockedIncrement(&nnc) <= 8) xlog("non-continuable exception %08lx at %s (first chance; logged only)", c, at);
    }
    InterlockedDecrement(&g_vehdepth);
    return EXCEPTION_CONTINUE_SEARCH;
}

/* ---------- monitor ---------- */
static void install_hooks(void);
static DWORD WINAPI monitor(LPVOID arg) {
    (void)arg;
    wchar_t path[MAX_PATH]; DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", path, MAX_PATH);
    if (!n || n >= MAX_PATH - 30) return 0;
    lstrcatW(path, L"\\xiyu\\heartbeat.txt");
    DWORD next_mb = 1536; int hooked = 0; unsigned tick = 0;
    for (;;) {
        if (!hooked && g_eb) { Sleep(1000); install_hooks(); hooked = 1; }   /* after the loader has bound and initialised empire.retail.dll */
        DWORD u, p, t; mem_now(&u, &p, &t);
        if (u > g_peak_mb) g_peak_mb = u;
        if (u >= next_mb && !g_dying) { mem_line("rising"); while (next_mb <= u) next_mb += 256; }
        if (++tick % 15 == 0 && !g_dying) low_space_check(u);
        { static LONG seen, lines; LONG f = g_xv_faults;           /* tdb7b: the VEH cannot log; report its catches from here */
          if (f != seen && !g_dying && lines < 20) { lines++; xlog("reload guard: %ld read(s) of freed memory caught so far (value treated as empty)", f); seen = f; } }
        SYSTEMTIME s; GetLocalTime(&s); char line[200];
        int k = wsprintfA(line, "%04d-%02d-%02d %02d:%02d:%02d pid %lu alive: used %lu MB, private %lu MB, peak %lu MB\r\n",
                          s.wYear, s.wMonth, s.wDay, s.wHour, s.wMinute, s.wSecond, GetCurrentProcessId(), u, p, g_peak_mb);
        (void)k;                                                        /* release: no heartbeat file */
        Sleep(2000);
    }
}

/* called from DllMain (attach): handler + monitor; and after patch(): import hooks */
void xdiag_early(void) {
    g_pmi = (pmi_t)GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "K32GetProcessMemoryInfo");
    if (!AddVectoredExceptionHandler(1, veh)) xlog("diag: AddVectoredExceptionHandler failed");
    HANDLE t = CreateThread(NULL, 64 * 1024, monitor, NULL, 0, NULL); if (t) CloseHandle(t);
    g_ev_req = CreateEventW(NULL, FALSE, FALSE, NULL); g_ev_done = CreateEventW(NULL, TRUE, FALSE, NULL);
    t = g_ev_req && g_ev_done ? CreateThread(NULL, 256 * 1024, dump_thread, NULL, 0, NULL) : NULL;
    if (t) CloseHandle(t); else { g_ev_req = NULL; xlog("diag: no dump helper thread (%lu)", GetLastError()); }
}
void xdiag_hooks(HMODULE m) {                 /* from try_patch: note the module; the monitor thread puts the hooks in */
    IMAGE_NT_HEADERS32 *nt = (IMAGE_NT_HEADERS32 *)((unsigned char *)m + ((IMAGE_DOS_HEADER *)m)->e_lfanew);
    g_es = nt->OptionalHeader.SizeOfImage; g_eb = (DWORD)m;
}
static void install_hooks(void) {
    unsigned char *b = (unsigned char *)g_eb;
    int n = iat_hook(b, "KERNEL32.dll", "TerminateProcess", (void *)h_tp, (void **)&o_tp)
          + iat_hook(b, "KERNEL32.dll", "ExitProcess", (void *)h_ep, (void **)&o_ep)
          + iat_hook(b, "KERNEL32.dll", "UnhandledExceptionFilter", (void *)h_uef, (void **)&o_uef)
          + iat_hook(b, "KERNEL32.dll", "SetUnhandledExceptionFilter", (void *)h_suef, (void **)&o_suef)
          + iat_hook(b, "KERNEL32.dll", "IsProcessorFeaturePresent", (void *)h_ipf, (void **)&o_ipf)
          + iat_hook(b, "USER32.dll", "MessageBoxW", (void *)h_mbw, (void **)&o_mbw)
          + iat_hook(b, "KERNEL32.dll", "VirtualFree", (void *)h_vf, (void **)&o_vf);   /* tdb7b */
    LPTOP_LEVEL_EXCEPTION_FILTER prev = SetUnhandledExceptionFilter(xuef);
    if (prev != xuef) g_ca_filter = prev;
    g_wrapped = 1;
    LPTOP_LEVEL_EXCEPTION_FILTER p2 = SetUnhandledExceptionFilter(xuef);  /* a game thread may have set its filter in between */
    if (p2 != xuef) g_ca_filter = prev = p2;
    { char fw[80]; if (prev) where((DWORD)prev, fw); else lstrcpyA(fw, "none"); xlog("diag: crash filter in front of the game's (%s)", fw); }
    xlog("diag 1.0-cg-tdb7c: %d of 7 import hooks in, crash log on", n);
    mem_line("start");
}
void xdiag_detach(void) { if (!g_dying) { DWORD u, p, t; mem_now(&u, &p, &t); xlog("process detach: normal exit, peak address space used %lu MB", g_peak_mb > u ? g_peak_mb : u); } }
void xdiag_world(void) { mem_line("WORLD created"); }

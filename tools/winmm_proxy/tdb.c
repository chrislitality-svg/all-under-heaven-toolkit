/* 1.0-cg-tdb2: O(1) FNV-1a hash cache for empire.retail.dll+0x1929760 (tile-database variation lookup).
 *
 * Why: xiyu_attila_map/terrain.tile_list contains 47,388 tile strings (39,554 unused, 35,092 absent from tile_database.bin's
 * 12,349 sets). Vanilla 0x1929760 performs an unindexed O(N * M) linear scan allocating and freeing CA::Strings on every
 * comparison (~509.7M outer iterations, >1B locked heap ops), stalling Windows campaign load for 5-6+ minutes on a single core.
 *
 * Design (tdb2):
 *   - Read-only inspection of the engine's tile_database vector ([db+4] = n_sets, [db+8] = TileSet** sets):
 *       TileSet+0x00 = CA::String name {len, cap, char *data}
 *       TileSet+0xac = n_vars, TileSet+0xb0 = vars_base, stride 0x5c; TileVar+0x00 = CA::String name.
 *   - Built once per hardened snapshot (db, nsets, sets, first/mid/last set pointers + vars/nvars) into a flat
 *     open-addressed VirtualAlloc table (TDB_CAP = 131072 slots, ~1.5 MB). Falls back safely (*hit = 0 -> original 0x1929760)
 *     if any bound or invariant is outside safe limits.
 *   - Live self-check (tdb2): samples 32 live queries (first 16 + every 256th until 32) against vanilla 0x1929760 via
 *     xtdb_call_orig(). Any mismatch permanently disables the cache (g_tdb_disabled = 1), logs exact query/pointers, and
 *     returns the vanilla answer; otherwise logs exact match and full hit/miss/fallback telemetry.
 *   - Memory reads go through TDB_RD32 / TDB_CH so test_tdb_host.c can exercise this exact C file on 64-bit Mac.
 *   - No C runtime (built with -nostdlib). */
#ifndef TDB_HOST_TEST
#include <windows.h>
#endif

#ifndef TDB_RD32
#define TDB_RD32(a) (*(const unsigned *)(unsigned)(a))
#define TDB_CH(a)   (*(const char *)(unsigned)(a))
#endif

#ifndef TDB_ALLOC
#define TDB_ALLOC(sz)   VirtualAlloc(NULL, (sz), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
#define TDB_FREE(p)     VirtualFree((p), 0, MEM_RELEASE)
#endif

void xlog(const char *fmt, ...);
#ifndef TDB_HOST_TEST
extern unsigned __cdecl xtdb_call_orig(unsigned db, unsigned query);
#else
static unsigned __cdecl xtdb_call_orig(unsigned db, unsigned query);
#endif

#define TDB_CAP  131072u
#define TDB_MASK (TDB_CAP - 1u)
#define TDB_VAR_STRIDE 0x5cu

typedef struct {
    unsigned hash;      /* 0 = empty; non-zero FNV-1a 32-bit hash of normalized "set\\var" */
    unsigned set_ptr;   /* TileSet* */
    unsigned var_ptr;   /* TileVar* */
} tdb_slot;

static tdb_slot *g_tdb_tab;
static unsigned  g_tdb_db, g_tdb_nsets, g_tdb_sets;
static unsigned  g_tdb_first, g_tdb_mid, g_tdb_last;
static unsigned  g_tdb_first_vars, g_tdb_mid_vars, g_tdb_last_vars;
static unsigned  g_tdb_first_nvars, g_tdb_mid_nvars, g_tdb_last_nvars;
static unsigned  g_tdb_nvars;
static int       g_tdb_ready;
static volatile LONG g_tdb_lock;
static volatile LONG g_tdb_disabled;
static volatile LONG g_tdb_calls, g_tdb_hits, g_tdb_misses, g_tdb_fallbacks;
static volatile LONG g_tdb_rebuilds, g_tdb_checked, g_tdb_mismatches;

static void tdb_acquire(void) {
    while (InterlockedCompareExchange(&g_tdb_lock, 1, 0) != 0) {
        Sleep(0);
    }
}
static void tdb_release(void) {
    InterlockedExchange(&g_tdb_lock, 0);
}

void xtdb_invalidate(void) {
    tdb_acquire();
    if (g_tdb_calls > 0) {
        xlog("TDB summary before invalidate: calls=%ld hits=%ld misses=%ld fallbacks=%ld checked=%ld mismatches=%ld",
             g_tdb_calls, g_tdb_hits, g_tdb_misses, g_tdb_fallbacks, g_tdb_checked, g_tdb_mismatches);
    }
    g_tdb_ready = 0;
    g_tdb_db = g_tdb_nsets = g_tdb_sets = 0;
    g_tdb_first = g_tdb_mid = g_tdb_last = 0;
    g_tdb_first_vars = g_tdb_mid_vars = g_tdb_last_vars = 0;
    g_tdb_first_nvars = g_tdb_mid_nvars = g_tdb_last_nvars = 0;
    g_tdb_nvars = 0;
    InterlockedExchange(&g_tdb_calls, 0);
    InterlockedExchange(&g_tdb_hits, 0);
    InterlockedExchange(&g_tdb_misses, 0);
    InterlockedExchange(&g_tdb_fallbacks, 0);
    InterlockedExchange(&g_tdb_checked, 0);
    tdb_release();
}

static unsigned tdb_fnv_step(unsigned h, unsigned char c) {
    h ^= c;
    return h * 16777619u;
}

static unsigned tdb_hash_pair(unsigned s_ptr, unsigned v_ptr, unsigned *out_len) {
    unsigned slen = TDB_RD32(s_ptr);
    unsigned sdata = TDB_RD32(s_ptr + 8u);
    unsigned vlen = TDB_RD32(v_ptr);
    unsigned vdata = TDB_RD32(v_ptr + 8u);
    unsigned h = 2166136261u;
    for (unsigned i = 0; i < slen; i++) h = tdb_fnv_step(h, (unsigned char)TDB_CH(sdata + i));
    h = tdb_fnv_step(h, (unsigned char)'\\');
    for (unsigned i = 0; i < vlen; i++) h = tdb_fnv_step(h, (unsigned char)TDB_CH(vdata + i));
    if (!h) h = 1u;
    if (out_len) *out_len = slen + 1u + vlen;
    return h;
}

static int tdb_eq_pair(unsigned s_ptr, unsigned v_ptr, const char *q, unsigned qlen) {
    unsigned slen = TDB_RD32(s_ptr);
    unsigned vlen = TDB_RD32(v_ptr);
    if (slen + 1u + vlen != qlen) return 0;
    unsigned sdata = TDB_RD32(s_ptr + 8u);
    unsigned vdata = TDB_RD32(v_ptr + 8u);
    for (unsigned i = 0; i < slen; i++) {
        if (TDB_CH(sdata + i) != q[i]) return 0;
    }
    if (q[slen] != '\\') return 0;
    unsigned off = slen + 1u;
    for (unsigned i = 0; i < vlen; i++) {
        if (TDB_CH(vdata + i) != q[off + i]) return 0;
    }
    return 1;
}

static int tdb_eq_slots(unsigned s1, unsigned v1, unsigned s2, unsigned v2) {
    unsigned sl1 = TDB_RD32(s1), vl1 = TDB_RD32(v1);
    unsigned sl2 = TDB_RD32(s2), vl2 = TDB_RD32(v2);
    if (sl1 + 1u + vl1 != sl2 + 1u + vl2) return 0;
    unsigned sd1 = TDB_RD32(s1 + 8u), vd1 = TDB_RD32(v1 + 8u);
    unsigned sd2 = TDB_RD32(s2 + 8u), vd2 = TDB_RD32(v2 + 8u);
    unsigned total = sl1 + 1u + vl1;
    for (unsigned i = 0; i < total; i++) {
        char c1 = (i < sl1) ? TDB_CH(sd1 + i) : (i == sl1) ? '\\' : TDB_CH(vd1 + (i - sl1 - 1u));
        char c2 = (i < sl2) ? TDB_CH(sd2 + i) : (i == sl2) ? '\\' : TDB_CH(vd2 + (i - sl2 - 1u));
        if (c1 != c2) return 0;
    }
    return 1;
}

static int tdb_build(unsigned db, unsigned nsets, unsigned sets,
                     unsigned first, unsigned mid, unsigned last,
                     unsigned first_vars, unsigned mid_vars, unsigned last_vars,
                     unsigned first_nvars, unsigned mid_nvars, unsigned last_nvars) {
    if (!g_tdb_tab) {
        g_tdb_tab = (tdb_slot *)TDB_ALLOC(TDB_CAP * sizeof(tdb_slot));
        if (!g_tdb_tab) return 0;
    } else {
        for (unsigned i = 0; i < TDB_CAP; i++) g_tdb_tab[i].hash = 0;
    }

    unsigned total_vars = 0;
    for (unsigned i = 0; i < nsets; i++) {
        unsigned set_ptr = TDB_RD32(sets + i * 4u);
        if (set_ptr < 0x10000u) return 0;
        unsigned slen = TDB_RD32(set_ptr);
        unsigned sdata = TDB_RD32(set_ptr + 8u);
        if (slen >= 480u || (slen > 0u && sdata < 0x10000u)) return 0;
        unsigned nvars = TDB_RD32(set_ptr + 0xacu);
        if (nvars > 4096u) return 0;
        if (!nvars) continue;
        unsigned vars = TDB_RD32(set_ptr + 0xb0u);
        if (vars < 0x10000u) return 0;
        total_vars += nvars;
        if (total_vars > 65536u) return 0;
        for (unsigned j = 0; j < nvars; j++) {
            unsigned var_ptr = vars + j * TDB_VAR_STRIDE;
            unsigned vlen = TDB_RD32(var_ptr);
            unsigned vdata = TDB_RD32(var_ptr + 8u);
            if (vlen >= 480u || (vlen > 0u && vdata < 0x10000u)) return 0;
            if (slen + 1u + vlen >= 512u) return 0;
            unsigned h = tdb_hash_pair(set_ptr, var_ptr, NULL);
            unsigned idx = h & TDB_MASK;
            for (unsigned probe = 0; probe < TDB_CAP; probe++) {
                tdb_slot *sl = &g_tdb_tab[idx];
                if (!sl->hash) {
                    sl->hash = h;
                    sl->set_ptr = set_ptr;
                    sl->var_ptr = var_ptr;
                    break;
                }
                /* First-match wins, matching vanilla linear scan 0x1929760. */
                if (sl->hash == h && tdb_eq_slots(sl->set_ptr, sl->var_ptr, set_ptr, var_ptr))
                    break;
                idx = (idx + 1u) & TDB_MASK;
            }
        }
    }

    g_tdb_db = db;
    g_tdb_nsets = nsets;
    g_tdb_sets = sets;
    g_tdb_first = first;
    g_tdb_mid = mid;
    g_tdb_last = last;
    g_tdb_first_vars = first_vars;
    g_tdb_mid_vars = mid_vars;
    g_tdb_last_vars = last_vars;
    g_tdb_first_nvars = first_nvars;
    g_tdb_mid_nvars = mid_nvars;
    g_tdb_last_nvars = last_nvars;
    g_tdb_nvars = total_vars;
    g_tdb_ready = 1;
    LONG reb = InterlockedIncrement(&g_tdb_rebuilds);
    if (reb == 1) {
        xlog("tile lookup cache: %u sets, %u variations indexed (db=%08lx sets=%08lx, O(1) hash for 0x1929760)",
             nsets, total_vars, (unsigned long)db, (unsigned long)sets);
    } else if (reb <= 8) {
        xlog("tile lookup cache rebuild #%ld: %u sets, %u variations indexed (db=%08lx sets=%08lx)",
             reb, nsets, total_vars, (unsigned long)db, (unsigned long)sets);
    }
    return 1;
}

static unsigned tdb_fallback(void) {
    InterlockedIncrement(&g_tdb_fallbacks);
    return 0u;
}

unsigned __cdecl xtdb_lookup(unsigned db, unsigned query, unsigned *hit) {
    *hit = 0u;
    if (g_tdb_disabled) return tdb_fallback();
    if (db < 0x10000u || query < 0x10000u) return tdb_fallback();

    unsigned nsets = TDB_RD32(db + 4u);
    if (nsets < 64u || nsets > 65536u) return tdb_fallback();
    unsigned sets = TDB_RD32(db + 8u);
    if (sets < 0x10000u) return tdb_fallback();

    unsigned qlen = TDB_RD32(query);
    if (qlen >= 512u) return tdb_fallback();
    unsigned qdata = TDB_RD32(query + 8u);
    if (qlen > 0u && qdata < 0x10000u) return tdb_fallback();

    /* Match 0x1929760 + 0xf06a0 normalization: ASCII A-Z -> a-z, '/' -> '\\', strip one trailing '\\'. */
    char buf[512];
    for (unsigned i = 0; i < qlen; i++) {
        unsigned char c = (unsigned char)TDB_CH(qdata + i);
        if (c >= 'A' && c <= 'Z') c = (unsigned char)(c + 0x20);
        if (c == '/') c = '\\';
        buf[i] = (char)c;
    }
    if (qlen > 0u && buf[qlen - 1u] == '\\') qlen--;

    unsigned h = 2166136261u;
    for (unsigned i = 0; i < qlen; i++) h = tdb_fnv_step(h, (unsigned char)buf[i]);
    if (!h) h = 1u;

    unsigned first = TDB_RD32(sets);
    unsigned mid   = TDB_RD32(sets + (nsets >> 1) * 4u);
    unsigned last  = TDB_RD32(sets + (nsets - 1u) * 4u);
    if (first < 0x10000u || mid < 0x10000u || last < 0x10000u) return tdb_fallback();

    unsigned first_nvars = TDB_RD32(first + 0xacu);
    unsigned mid_nvars   = TDB_RD32(mid + 0xacu);
    unsigned last_nvars  = TDB_RD32(last + 0xacu);
    unsigned first_vars  = TDB_RD32(first + 0xb0u);
    unsigned mid_vars    = TDB_RD32(mid + 0xb0u);
    unsigned last_vars   = TDB_RD32(last + 0xb0u);

    tdb_acquire();
    if (!g_tdb_ready || g_tdb_db != db || g_tdb_nsets != nsets || g_tdb_sets != sets ||
        g_tdb_first != first || g_tdb_mid != mid || g_tdb_last != last ||
        g_tdb_first_vars != first_vars || g_tdb_mid_vars != mid_vars || g_tdb_last_vars != last_vars ||
        g_tdb_first_nvars != first_nvars || g_tdb_mid_nvars != mid_nvars || g_tdb_last_nvars != last_nvars) {
        if (!tdb_build(db, nsets, sets, first, mid, last,
                       first_vars, mid_vars, last_vars,
                       first_nvars, mid_nvars, last_nvars)) {
            g_tdb_ready = 0;
            tdb_release();
            return tdb_fallback();
        }
    }

    unsigned res = 0u;
    int found_slot = 0;
    unsigned idx = h & TDB_MASK;
    for (unsigned probe = 0; probe < TDB_CAP; probe++) {
        const tdb_slot *sl = &g_tdb_tab[idx];
        if (!sl->hash) {
            found_slot = 1;
            res = 0u;
            break;
        }
        if (sl->hash == h && tdb_eq_pair(sl->set_ptr, sl->var_ptr, buf, qlen)) {
            found_slot = 1;
            res = sl->var_ptr;
            break;
        }
        idx = (idx + 1u) & TDB_MASK;
    }
    tdb_release();

    if (!found_slot) return tdb_fallback();

    LONG call_no = InterlockedIncrement(&g_tdb_calls);
    if (res != 0u) InterlockedIncrement(&g_tdb_hits);
    else InterlockedIncrement(&g_tdb_misses);

    /* Live self-check vs vanilla 0x1929760 on first 16 calls + every 256th until 32 checks pass. */
    if (!g_tdb_disabled && (call_no <= 16 || ((call_no & 255) == 0 && g_tdb_checked < 32))) {
        unsigned want = xtdb_call_orig(db, query);
        if (want != res) {
            InterlockedExchange(&g_tdb_disabled, 1);
            LONG mm = InterlockedIncrement(&g_tdb_mismatches);
            char qtmp[100];
            unsigned ncopy = qlen < 96u ? qlen : 96u;
            for (unsigned i = 0; i < ncopy; i++) qtmp[i] = buf[i];
            qtmp[ncopy] = '\0';
            xlog("TDB MISMATCH #%ld (call %ld): q='%s' cached=%08lx vanilla=%08lx -> disabling TDB cache, using vanilla",
                 mm, call_no, qtmp, (unsigned long)res, (unsigned long)want);
            *hit = 1u;
            return want;
        } else {
            LONG chk = InterlockedIncrement(&g_tdb_checked);
            if (chk == 16 || chk == 32) {
                xlog("TDB self-check: %ld/%ld live queries EXACT MATCH vs vanilla 0x1929760 (calls=%ld hits=%ld misses=%ld fallbacks=%ld)",
                     chk, chk, call_no, g_tdb_hits, g_tdb_misses, g_tdb_fallbacks);
            }
        }
    }

    if (call_no == 7834 || call_no == 47388) {
        xlog("TDB stats @ call %ld: hits=%ld misses=%ld fallbacks=%ld checked=%ld mismatches=%ld",
             call_no, g_tdb_hits, g_tdb_misses, g_tdb_fallbacks, g_tdb_checked, g_tdb_mismatches);
    }

    *hit = 1u;
    return res;
}

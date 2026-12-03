/*
 * OpenGate Studio — Clean-Room ARM32 Volatile-RAM Write Helper for ILCE-7C v2.03 (a7c_write.c)
 * Copyright (C) 2026 ArcaneLantern & OpenGate Studio Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Writes ONLY into volatile main-processor RAM (av-cam.bin via per-page /dev/mem RW mmap,
 * cross-checked against kernel view via pread64; and libmpr.so via /proc/self/mem pwrite64).
 * Refuses to touch anything unless /proc/cmdline has AVCAM_RESERVE, LIROHDR & every guard match,
 * TV system (NTSC slot 28 vs PAL slot 27 hmax == 525) is unambiguous when required, every site
 * holds stock or target bytes, and kernel view equals mmap view. Supports compact mp_bulk entries
 * and performs full atomic rollback on any write or readback failure.
 */
#ifndef STEP_NUM
#error "a7c_write.c requires -DSTEP_NUM"
#endif
#ifndef IS_APPLY
#error "a7c_write.c requires -DIS_APPLY"
#endif
#ifndef MP_H
#error "a7c_write.c requires -DMP_H"
#endif

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef int i32;
typedef unsigned long long u64;

struct mp_site {
    u32 off;
    u8 len;
    u8 kind;
    u8 tv_sys;
    u8 pad;
    u8 stock[16];
    u8 changed[16];
};

struct mp_bulk {
    u32 off;
    u16 len;
    u8 tv_sys;
    u8 pad;
    const u8 *stock;
    const u8 *changed;
};

#include MP_H

#if IS_APPLY
#define MP_FROM(e) ((e)->stock)
#define MP_TO(e) ((e)->changed)
#define MP_VERB "apply"
#else
#define MP_FROM(e) ((e)->changed)
#define MP_TO(e) ((e)->stock)
#define MP_VERB "put back"
#endif

#define RESULT_PATH_PRIMARY "/tmp_network/readcheck_result.txt"
#define RESULT_PATH_FALLBACK "/tmp/jiritsu/readcheck_result.txt"
#define TOTAL_CAP (256U * 1024U)
#define MAPS_CAP (256U * 1024U)
#define EEXIST_NEG (-17)

/* ------------------------------------------------------------------ Linux ARM32 EABI syscalls */
#define NR_read 3
#define NR_write 4
#define NR_close 6
#define NR_munmap 91
#define NR_pread64 180
#define NR_pwrite64 181
#define NR_mmap2 192
#define NR_geteuid32 201
#define NR_openat 322

static i32 sc6(i32 n, i32 a, i32 b, i32 c, i32 d, i32 e, i32 f)
{
    register i32 r7 __asm__("r7") = n;
    register i32 r0 __asm__("r0") = a;
    register i32 r1 __asm__("r1") = b;
    register i32 r2 __asm__("r2") = c;
    register i32 r3 __asm__("r3") = d;
    register i32 r4 __asm__("r4") = e;
    register i32 r5 __asm__("r5") = f;
    __asm__ volatile("svc #0"
                     : "+r"(r0)
                     : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5)
                     : "memory", "cc");
    return r0;
}

#define AT_FDCWD (-100)
#define F_RDONLY 0
#define F_RDWR 2
#define F_NEW (1 | 0x40 | 0x80)

static i32 sys_open(const char *p, i32 flags, i32 mode) { return sc6(NR_openat, AT_FDCWD, (i32)p, flags, mode, 0, 0); }
static i32 sys_read(i32 fd, void *b, u32 n) { return sc6(NR_read, fd, (i32)b, (i32)n, 0, 0, 0); }
static i32 sys_write(i32 fd, const void *b, u32 n) { return sc6(NR_write, fd, (i32)b, (i32)n, 0, 0, 0); }
static i32 sys_close(i32 fd) { return sc6(NR_close, fd, 0, 0, 0, 0, 0); }
static i32 sys_geteuid(void) { return sc6(NR_geteuid32, 0, 0, 0, 0, 0, 0); }
static i32 sys_munmap(void *p, u32 len) { return sc6(NR_munmap, (i32)p, (i32)len, 0, 0, 0, 0); }
static i32 sys_mmap_rw(i32 fd, u32 len, u32 phys_off)
{
    i32 r = sc6(NR_mmap2, 0, (i32)len, 3 /* PROT_READ | PROT_WRITE */, 1 /* MAP_SHARED */, fd, (i32)(phys_off >> 12));
    return ((u32)r >= 0xfffff001U) ? -1 : r;
}
__attribute__((noinline)) static int mp_kview(i32 fd, u32 phys, u8 *out, u32 len)
{
    return sc6(NR_pread64, fd, (i32)out, (i32)len, 0, (i32)phys, 0) == (i32)len;
}
#if defined(MP_CACHE_SYNC) && MP_CACHE_SYNC
__attribute__((noinline)) static int mp_kput(i32 fd, u32 phys, const u8 *bytes, u32 len)
{
    return sc6(NR_pwrite64, fd, (i32)bytes, (i32)len, 0, (i32)phys, 0) == (i32)len;
}
#endif
__attribute__((noinline)) static int mp_lm_put(i32 pm, u32 va, const u8 *bytes, u32 len)
{
    return sc6(NR_pwrite64, pm, (i32)bytes, (i32)len, 0, (i32)va, 0) == (i32)len;
}

__attribute__((visibility("hidden"))) void *memcpy(void *d, const void *s, unsigned n)
{
    u8 *o = (u8 *)d;
    const u8 *i = (const u8 *)s;
    while (n--) *o++ = *i++;
    return d;
}

__attribute__((visibility("hidden"))) void *memset(void *d, int v, unsigned n)
{
    u8 *o = (u8 *)d;
    while (n--) *o++ = (u8)v;
    return d;
}

/* ------------------------------------------------------------------ output & buffers */
static i32 out_fd = -1;
static u32 out_total;
static char maps[MAPS_CAP];
static u32 maps_len;
static char cmdline[2048];
static u8 mp_do_av[MP_MAX];
static u8 mp_do_lm[MP_MAX];
static u8 mp_do_bulk[16];
static u8 bulk_buf[4096];
static u8 kv_buf[4096];
#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
static u8 mp_do_lo[MP_MAX];
static u8 mp_do_vu[MP_MAX];
#endif

static u32 slen(const char *s) { u32 n = 0; while (s[n]) n++; return n; }
static int mp_eq(const u8 *a, const u8 *b, u32 n)
{
    for (u32 i = 0; i < n; i++) if (a[i] != b[i]) return 0;
    return 1;
}

static void put(const void *b, u32 n)
{
    if (out_fd < 0 || out_total >= TOTAL_CAP) return;
    if (n > TOTAL_CAP - out_total) n = TOTAL_CAP - out_total;
    const u8 *p = (const u8 *)b;
    while (n) {
        i32 w = sys_write(out_fd, p, n);
        if (w <= 0) { out_fd = -1; return; }
        p += w; n -= (u32)w; out_total += (u32)w;
    }
}
static void puts_(const char *s) { put(s, slen(s)); }

static void putnum(i32 v)
{
    char t[16];
    int i = 15;
    int neg = v < 0;
    u32 u = neg ? (u32)(-v) : (u32)v;
    t[i] = 0;
    do {
        u32 q = (u32)(((u64)u * 0xCCCCCCCDULL) >> 35);
        u32 r = u - q * 10U;
        t[--i] = (char)('0' + r);
        u = q;
    } while (u);
    if (neg) t[--i] = '-';
    puts_(t + i);
}

static void puthex(const u8 *b, u32 n)
{
    static const char d[] = "0123456789abcdef";
    char line[64]; u32 k = 0;
    for (u32 i = 0; i < n; i++) {
        line[k++] = d[b[i] >> 4]; line[k++] = d[b[i] & 15];
        if (k == sizeof line) { put(line, k); k = 0; }
    }
    if (k) put(line, k);
}
static void mp_putx(u32 v)
{
    u8 a[4]; int k = 0;
    a[0] = (u8)(v >> 24); a[1] = (u8)(v >> 16); a[2] = (u8)(v >> 8); a[3] = (u8)v;
    while (k < 3 && !a[k]) k++;
    puts_("0x"); puthex(a + k, (u32)(4 - k));
}

static u32 read_all(const char *path, char *dst, u32 cap)
{
    i32 fd = sys_open(path, F_RDONLY, 0);
    u32 got = 0;
    if (fd < 0) return 0;
    for (;;) {
        i32 r = sys_read(fd, dst + got, cap - 1 - got);
        if (r <= 0) break;
        got += (u32)r;
        if (got >= cap - 1) break;
    }
    sys_close(fd);
    dst[got] = 0;
    return got;
}

static u32 hexval(const char **p)
{
    u32 v = 0;
    for (;; (*p)++) {
        char c = **p; int d;
        if (c >= '0' && c <= '9') d = c - '0';
        else if (c >= 'a' && c <= 'f') d = c - 'a' + 10;
        else break;
        v = (v << 4) | (u32)d;
    }
    return v;
}

static int ends_with(const char *s, u32 n, const char *suffix)
{
    u32 m = slen(suffix);
    if (n < m) return 0;
    return mp_eq((const u8 *)s + n - m, (const u8 *)suffix, m);
}

static u32 mapped_at(const char *name, u32 off)
{
    const char *p = maps, *end = maps + maps_len;
    while (p < end) {
        const char *line = p, *q = p;
        while (p < end && *p != '\n') p++;
        u32 n = (u32)(p - line);
        if (p < end) p++;
        if (!ends_with(line, n, name)) continue;
        u32 lo = hexval(&q); if (*q != '-') continue; q++;
        u32 hi = hexval(&q); if (*q != ' ') continue; q++;
        char r = q[0];
        q += 5;
        u32 fo = hexval(&q);
        if (r == 'r' && off >= fo && off < fo + (hi - lo)) return lo + (off - fo);
    }
    return 0;
}

static int cmdline_has(const char *needle)
{
    u32 m = slen(needle);
    for (u32 i = 0; cmdline[i]; i++) if (mp_eq((const u8 *)cmdline + i, (const u8 *)needle, m)) return 1;
    return 0;
}

static void mp_where(const char *tag, u32 off, u8 kind)
{
    puts_(tag); puts_(kind ? " site " : " guard "); mp_putx(off);
}

static int mp_refuse(const char *tag, u32 off, u8 kind, const char *why)
{
    puts_("!! "); mp_where(tag, off, kind); puts_(": "); puts_(why); puts_("; nothing is written\n");
    return 0;
}

static int mp_lm_is(u32 va, u32 len, const u8 *bytes)
{
    const volatile u8 *mem = (const volatile u8 *)va;
    for (u32 k = 0; k < len; k++) if (mem[k] != bytes[k]) return 0;
    return 1;
}

/* Per-page /dev/mem read with pread64 kernel-view verification. */
static int av_read_both(i32 fd, u32 off, u32 len, u8 *out)
{
    if (len == 0 || len > sizeof kv_buf) return 0;
    u32 phys = AVCAM_PHYS + off;
    u32 pg = phys & ~0xfffU;
    u32 lead = phys - pg;
    u32 maplen = (lead + len + 0xfffU) & ~0xfffU;
    i32 m = sys_mmap_rw(fd, maplen, pg);
    if (m == -1) return 0;
    const volatile u8 *p = (const volatile u8 *)m + lead;
    for (u32 k = 0; k < len; k++) out[k] = p[k];
    sys_munmap((void *)m, maplen);
    if (!mp_kview(fd, phys, kv_buf, len) || !mp_eq(out, kv_buf, len)) return 0;
    return 1;
}

/* Per-page /dev/mem write followed by mmap + pread64 readback verification. */
#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
static u32 le32(const u8 *p);
#endif
static int av_write_both(i32 fd, u32 off, u32 len, const u8 *bytes)
{
    if (len == 0 || len > sizeof kv_buf) return 0;
    u32 phys = AVCAM_PHYS + off;
    u32 pg = phys & ~0xfffU;
    u32 lead = phys - pg;
    u32 maplen = (lead + len + 0xfffU) & ~0xfffU;
#if defined(MP_CACHE_SYNC) && MP_CACHE_SYNC
    (void)mp_kput(fd, phys, bytes, len);
#endif
    i32 m = sys_mmap_rw(fd, maplen, pg);
    if (m == -1) return 0;
    volatile u8 *p = (volatile u8 *)m + lead;
#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
    if ((phys & 3U) == 0U && len == 4U) {
        *(volatile u32 *)p = le32(bytes);
    } else {
        for (u32 k = 0; k < len; k++) p[k] = bytes[k];
    }
#else
    for (u32 k = 0; k < len; k++) p[k] = bytes[k];
#endif
    for (u32 k = 0; k < len; k++) {
        if (p[k] != bytes[k]) {
            sys_munmap((void *)m, maplen);
            return 0;
        }
    }
    sys_munmap((void *)m, maplen);
    if (!mp_kview(fd, phys, kv_buf, len) || !mp_eq(kv_buf, bytes, len)) return 0;
    return 1;
}

static u32 le32(const u8 *p)
{
    return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
#define ARM_NR_cacheflush 0x0f0002

static int proc_check_sites(const char *tag, const char *soname, const struct mp_site *sites, u32 n, u8 *do_arr, u32 *vas, u32 *n_todo)
{
    for (u32 i = 0; i < n; i++) {
        const struct mp_site *e = &sites[i];
        u8 got[16];
        do_arr[i] = 0;
        u32 va = mapped_at(soname, e->off);
        u32 va_end = mapped_at(soname, e->off + e->len - 1);
        vas[i] = va;
        if (e->len > 16U || !va || !va_end || va_end != va + e->len - 1) {
            return mp_refuse(tag, e->off, e->kind, "not mapped cleanly in /proc/self/maps");
        }
        const volatile u8 *p = (const volatile u8 *)va;
        for (u32 k = 0; k < e->len; k++) got[k] = p[k];
        if (!e->kind) {
            if (!mp_eq(got, e->stock, e->len)) return mp_refuse(tag, e->off, e->kind, "is not as in the file");
            continue;
        }
        if (mp_eq(got, MP_FROM(e), e->len)) {
            do_arr[i] = 1; (*n_todo)++; mp_where(tag, e->off, e->kind); puts_(": as expected\n");
        } else if (mp_eq(got, MP_TO(e), e->len)) {
            mp_where(tag, e->off, e->kind); puts_(": already holds the target bytes\n");
        } else {
            return mp_refuse(tag, e->off, e->kind, "holds neither set of bytes");
        }
    }
    return 1;
}

static int proc_write_sites(i32 pm, const char *tag, const struct mp_site *sites, u32 n, u8 *do_arr, const u32 *vas)
{
    for (u32 i = 0; i < n; i++) {
        const struct mp_site *e = &sites[i];
        if (do_arr[i] != 1) continue;
        do_arr[i] = 2;
        if (!mp_lm_put(pm, vas[i], MP_TO(e), e->len)) {
            puts_("!! "); mp_where(tag, e->off, e->kind); puts_(": /proc/self/mem write failed\n");
            return 0;
        }
        sc6(ARM_NR_cacheflush, (i32)vas[i], (i32)(vas[i] + e->len), 0, 0, 0, 0);
        if (!mp_lm_is(vas[i], e->len, MP_TO(e))) {
            puts_("!! "); mp_where(tag, e->off, e->kind); puts_(": write not seen in process memory\n");
            return 0;
        } else {
            mp_where(tag, e->off, e->kind); puts_(": written and read back\n");
        }
    }
    return 1;
}

static int proc_undo_sites(i32 pm, const char *tag, const struct mp_site *sites, u32 n, const u8 *do_arr, const u32 *vas)
{
    int undo_bad = 0;
    for (i32 i = (i32)n - 1; i >= 0; i--) {
        const struct mp_site *e = &sites[i];
        if (do_arr[i] != 2) continue;
        if (mp_lm_put(pm, vas[i], MP_FROM(e), e->len)) {
            sc6(ARM_NR_cacheflush, (i32)vas[i], (i32)(vas[i] + e->len), 0, 0, 0, 0);
            if (mp_lm_is(vas[i], e->len, MP_FROM(e))) {
                puts_("undo "); mp_where(tag, e->off, e->kind); puts_(": put back\n");
            } else {
                puts_("!! undo "); mp_where(tag, e->off, e->kind); puts_(": NOT put back\n"); undo_bad = 1;
            }
        } else {
            puts_("!! undo "); mp_where(tag, e->off, e->kind); puts_(": NOT put back\n"); undo_bad = 1;
        }
    }
    return undo_bad;
}

#if defined(MP_CACHE_SYNC) && MP_CACHE_SYNC
/*
 * SMP cache-coherence pass for the liro RTOS image.
 *
 * av-cam.bin is not executed by this user-space process: /system/av-cam.bin is
 * loaded by the `liro` kernel module at kernel VA 0x635c6000 (linear-map alias of
 * physical 0x035c6000) and its uITRON tasks run as kernel threads on the same
 * Cortex-A7 SMP cluster as Linux (klog: "[LIRO]: entry_resume:635c6078(1)").
 *
 * A helper write goes through an uncached /dev/mem mapping, so it lands in DDR
 * but leaves the RTOS execution cores' L1 I-caches and the shared L2 holding the
 * stock instructions.  The A7 is not I-cache coherent, so a patched instruction
 * word stays invisible to a hot function forever.
 *
 * This pass (1) sweeps the L2 with reads from the big read-only mappings of this
 * process to evict stale code lines, then (2) pins this thread to each CPU in
 * turn and issues __ARM_NR_cacheflush over the patched physical pages (mapped
 * uncached in our address space; the maintenance operations are MVA based, so
 * they invalidate the per-core L1 I-cache lines for the same physical page), and
 * (3) redoes the UI-library flush on every CPU instead of only the one the
 * helper happened to run on.
 *
 * Cache maintenance is harmless if the diagnosis is wrong; it only costs time.
 */
#define NR_sched_yield 158
#define NR_sched_setaffinity 241
#define NR_sched_getaffinity 242
#define CACHE_SYNC_BUDGET 4194304U
#define CACHE_SYNC_L1_BUDGET 262144U
#define CACHE_SYNC_MAX_PAGES 8U

static u32 cs_pages[CACHE_SYNC_MAX_PAGES];
static u32 cs_page_vas[CACHE_SYNC_MAX_PAGES];
static u32 cs_pages_n;

static i32 cpu_mask_get(void)
{
    u32 mask = 0;
    i32 r = sc6(NR_sched_getaffinity, 0, 4, (i32)&mask, 0, 0, 0);
    return r < 0 ? 0 : (i32)mask;
}

static i32 cpu_mask_set(u32 mask)
{
    return sc6(NR_sched_setaffinity, 0, 4, (i32)&mask, 0, 0, 0);
}

static void cpu_settle(void)
{
    for (i32 i = 0; i < 4; i++) sc6(NR_sched_yield, 0, 0, 0, 0, 0, 0);
}

/* Read one byte every cache line of every readable mapping of `name`. */
static u32 cs_l2_sweep(const char *name, u32 budget)
{
    const char *p = maps, *end = maps + maps_len;
    u32 touched = 0, acc = 0;
    while (p < end && touched < budget) {
        const char *line = p, *q = p;
        while (p < end && *p != '\n') p++;
        u32 n = (u32)(p - line);
        if (p < end) p++;
        if (!ends_with(line, n, name)) continue;
        u32 lo = hexval(&q); if (*q != '-') continue; q++;
        u32 hi = hexval(&q); if (*q != ' ') continue; q++;
        if (q[0] != 'r') continue;
        if (hi <= lo) continue;
        if (hi - lo > budget - touched) hi = lo + (budget - touched);
        const volatile u8 *m = (const volatile u8 *)lo;
        for (u32 a = 0; a + 1 < hi - lo; a += 64) acc += m[a];
        touched += hi - lo;
    }
    return touched + (acc & 0U);
}

/*
 * Map a physical page at a user VA chosen so the cache INDEX bits match the
 * kernel VA the RTOS uses.  Cortex-A7 has a 32 KiB / 2-way / 32-byte-line
 * VIPT L1 I-cache, so the set index is taken from VA bits [13:5]; bits [11:5]
 * come from the page offset (same for every alias), bits [12:13] come from the
 * virtual page number.  The kernel mapping is phys + 0x60000000, and
 * 0x60000000 >> 12 is a multiple of 16, so matching (va >> 12) & 0xf with
 * (phys >> 12) & 0xf makes the MVA-based I-cache invalidate hit the same set
 * for any line size up to 64 bytes.  If the core implements maintenance as
 * PIPT the match is harmless; if it uses the VA index it is required.
 */
static i32 cs_mmap_hint(i32 fd, u32 addr, u32 len, u32 phys_off)
{
    i32 r = sc6(NR_mmap2, (i32)addr, (i32)len, 3, 1, fd, (i32)(phys_off >> 12));
    return ((u32)r >= 0xfffff001U) ? -1 : r;
}

static int cs_va_free(u32 va, u32 len)
{
    for (u32 k = 0; k < cs_pages_n; k++)
        if (va < cs_page_vas[k] + 0x1000U && cs_page_vas[k] < va + len) return 0;
    const char *p = maps, *end = maps + maps_len;
    while (p < end) {
        const char *q = p;
        while (p < end && *p != '\n') p++;
        if (p < end) p++;
        u32 lo = hexval(&q);
        if (*q != '-') continue;
        q++;
        u32 hi = hexval(&q);
        if (va < hi && lo < va + len) return 0;
    }
    return 1;
}

static u32 cs_index_matched_map(i32 fd, u32 page_off)
{
    static const u32 bases[] = {
        0x4f000000U, 0x4b000000U, 0x47000000U, 0x43000000U, 0x3f000000U, 0x3b000000U,
    };
    u32 phys = AVCAM_PHYS + page_off;
    u32 want = (phys >> 12) & 0xfU;
    for (u32 i = 0; i < sizeof bases / sizeof bases[0]; i++) {
        u32 hint = bases[i] + (want << 12);
        for (u32 t = 0; t < 8U; t++, hint += 0x10000U) {
            if (!cs_va_free(hint, 0x1000U)) continue;
            i32 m = cs_mmap_hint(fd, hint, 0x1000U, phys);
            if (m == -1) continue;
            if ((((u32)m >> 12) & 0xfU) == want) return (u32)m;
            sys_munmap((void *)m, 0x1000U);
        }
    }
    return 0;
}

/* Map the 4 KiB pages of every av-cam.bin patch site uncached. */
static int cs_map_av_pages(i32 fd, const struct mp_site *sites, u32 n)
{
    cs_pages_n = 0;
    for (u32 i = 0; i < n && cs_pages_n < CACHE_SYNC_MAX_PAGES; i++) {
        if (!sites[i].kind) continue;
        u32 page = sites[i].off & ~0xfffU;
        u32 dup = 0;
        for (u32 k = 0; k < cs_pages_n; k++) if (cs_pages[k] == page) dup = 1;
        if (dup) continue;
        u32 va = cs_index_matched_map(fd, page);
        if (!va) return 0;
        cs_pages[cs_pages_n] = page;
        cs_page_vas[cs_pages_n] = va;
        cs_pages_n++;
    }
    return 1;
}

static void cs_cacheflush_range(u32 lo, u32 hi)
{
    if (hi > lo) sc6(ARM_NR_cacheflush, (i32)lo, (i32)hi, 0, 0, 0, 0);
}

/* Pin, settle and flush on every online CPU; then flush anywhere once as a fallback. */
static u32 cs_flush_percpu(u32 vu_lo, u32 vu_hi)
{
    i32 old = cpu_mask_get();
    u32 n_cpu = 0;
    for (u32 cpu = 0; cpu < 4; cpu++) {
        if (cpu_mask_set(1u << cpu)) continue;
        cpu_settle();
        /* evict this core's L1 D-cache too, so stale table lines are re-read from DDR */
        (void)cs_l2_sweep("/libObj.so", CACHE_SYNC_L1_BUDGET);
        for (u32 k = 0; k < cs_pages_n; k++) cs_cacheflush_range(cs_page_vas[k], cs_page_vas[k] + 0x1000U);
        cs_cacheflush_range(vu_lo, vu_hi);
        n_cpu++;
    }
    (void)cpu_mask_set(old ? (u32)old : 0xfu);
    if (!n_cpu) {
        for (u32 k = 0; k < cs_pages_n; k++) cs_cacheflush_range(cs_page_vas[k], cs_page_vas[k] + 0x1000U);
        cs_cacheflush_range(vu_lo, vu_hi);
        n_cpu = 0;
    }
    return n_cpu;
}

static void cs_release_av_pages(void)
{
    for (u32 k = 0; k < cs_pages_n; k++) sys_munmap((void *)cs_page_vas[k], 0x1000U);
    cs_pages_n = 0;
}

static void mp_cache_sync(i32 fd, u32 n_av, u32 vu_lo, u32 vu_hi)
{
    puts_("cache sync: start (SMP I-cache + L2 coherence for the liro RTOS image)\n");
    if (!cs_map_av_pages(fd, mp_av, n_av)) {
        puts_("!! cache sync: could not map the patched av-cam.bin pages\n");
        return;
    }
    u32 swept = cs_l2_sweep("/libObj.so", CACHE_SYNC_BUDGET) + cs_l2_sweep("/viewUnified2.so", CACHE_SYNC_BUDGET);
    puts_("cache sync: l2 sweep "); putnum((i32)swept); puts_(" bytes\n");
    u32 cpus = cs_flush_percpu(vu_lo, vu_hi);
    puts_("cache sync: flushed "); putnum((i32)cs_pages_n); puts_(" av page(s) and vu span ");
    mp_putx(vu_lo); puts_(".."); mp_putx(vu_hi); puts_(" on "); putnum((i32)cpus);
    puts_(cpus ? " cpu(s)\n" : " cpu (affinity unavailable)\n");
    cs_release_av_pages();
    puts_("cache sync: done\n");
}

/* Flush the av-cam.bin site pages plus the whole patched viewUnified2.so span. */
static void mp_cache_sync_from_sites(i32 fd, u32 n_av, const struct mp_site *vu, u32 n_vu, const u32 *vu_vas)
{
    u32 lo = 0xffffffffU, hi = 0;
    for (u32 i = 0; i < n_vu; i++) {
        if (!vu[i].kind) continue;
        if (vu_vas[i] < lo) lo = vu_vas[i];
        if (vu_vas[i] + vu[i].len > hi) hi = vu_vas[i] + vu[i].len;
    }
    if (hi <= lo) lo = hi = 0;
    mp_cache_sync(fd, n_av, lo, hi);
}
#endif /* MP_CACHE_SYNC */
#endif

static void run(void)
{
    const char *used_path = RESULT_PATH_PRIMARY;
    i32 rfd = sys_open(RESULT_PATH_PRIMARY, F_NEW, 0600);
    if (rfd == EEXIST_NEG) return;
    if (rfd < 0) {
        used_path = RESULT_PATH_FALLBACK;
        rfd = sys_open(RESULT_PATH_FALLBACK, F_NEW, 0600);
        if (rfd < 0) return;
    }
    out_fd = rfd;

    puts_("readcheck 1 level "); putnum(STEP_NUM);
    puts_("\neuid "); putnum(sys_geteuid());
    puts_("\nresult_path "); puts_(used_path); puts_("\n");
    puts_("== level "); putnum(STEP_NUM); puts_(": " MP_VERB " the main-processor sites of " MP_DESIGN "\n");

    maps_len = read_all("/proc/self/maps", maps, sizeof maps);
    read_all("/proc/cmdline", cmdline, sizeof cmdline);
    if (!cmdline_has(AVCAM_RESERVE)) {
        puts_("!! /proc/cmdline missing " AVCAM_RESERVE "; nothing is written\n");
        goto finish;
    }

    i32 fd = sys_open("/dev/mem", F_RDWR, 0);
    if (fd < 0) { puts_("!! /dev/mem open failed "); putnum(fd); puts_("; nothing is written\n"); goto finish; }
    i32 pm = sys_open("/proc/self/mem", F_RDWR, 0);
    if (pm < 0) { puts_("!! /proc/self/mem open failed "); putnum(pm); puts_("; nothing is written\n"); sys_close(fd); goto finish; }

    u32 n_av = sizeof mp_av / sizeof mp_av[0];
    u32 n_lm = sizeof mp_lm / sizeof mp_lm[0];
    u32 n_bulk = MP_NUM_BULK;
    u32 n_todo = 0;
    int ok = 1;
    int active_tv = 0;

    if (MP_NEEDS_TV_SYS) {
        u8 b28[4], b27[4];
        if (!av_read_both(fd, T14_OFF + 28U * T14_STRIDE + T14_HMAX_OFF, 4U, b28) ||
            !av_read_both(fd, T14_OFF + 27U * T14_STRIDE + T14_HMAX_OFF, 4U, b27)) {
            puts_("!! tv system: T14 read failed; nothing is written\n");
            ok = 0;
        } else {
            u32 h28 = le32(b28), h27 = le32(b27);
            if (h28 == HMAX_4K && h27 != HMAX_4K) active_tv = 1;
            else if (h27 == HMAX_4K && h28 != HMAX_4K) active_tv = 2;
            else active_tv = 0;
            puts_("tv system: slot28="); putnum((i32)h28); puts_(" slot27="); putnum((i32)h27);
            puts_(active_tv == 1 ? " -> NTSC (59.94)\n" : active_tv == 2 ? " -> PAL (50)\n" : " -> UNKNOWN\n");
            if (!active_tv) {
                puts_("!! tv system not recognised (neither or both slots hold 525); nothing is written\n");
                ok = 0;
            }
        }
    }

    for (u32 i = 0; i < n_av && ok; i++) {
        const struct mp_site *e = &mp_av[i];
        u8 got[16];
        mp_do_av[i] = 0;
        if (e->tv_sys != 0 && (i32)e->tv_sys != active_tv) continue;
        if (e->len > 16U) { ok = mp_refuse("av", e->off, e->kind, "invalid length"); break; }
        if (!av_read_both(fd, e->off, e->len, got)) {
            ok = mp_refuse("av", e->off, e->kind, "kernel view differs from mapping"); break;
        }
        if (!e->kind) {
            if (!mp_eq(got, e->stock, e->len)) { ok = mp_refuse("av", e->off, e->kind, "is not as in the file"); break; }
            continue;
        }
        if (mp_eq(got, MP_FROM(e), e->len)) {
            mp_do_av[i] = 1; n_todo++; mp_where("av", e->off, e->kind); puts_(": as expected\n");
        } else if (mp_eq(got, MP_TO(e), e->len)) {
            mp_where("av", e->off, e->kind); puts_(": already holds the target bytes\n");
        } else {
            ok = mp_refuse("av", e->off, e->kind, "holds neither set of bytes"); break;
        }
    }

#if MP_NUM_BULK > 0
    for (u32 i = 0; i < n_bulk && ok; i++) {
        const struct mp_bulk *e = &mp_bulk[i];
        mp_do_bulk[i] = 0;
        if (e->tv_sys != 0 && (i32)e->tv_sys != active_tv) continue;
        if (e->len > sizeof bulk_buf) { ok = mp_refuse("av_bulk", e->off, 1, "invalid bulk length"); break; }
        if (!av_read_both(fd, e->off, e->len, bulk_buf)) {
            ok = mp_refuse("av_bulk", e->off, 1, "kernel view differs from mapping"); break;
        }
        if (mp_eq(bulk_buf, MP_FROM(e), e->len)) {
            mp_do_bulk[i] = 1; n_todo++; mp_where("av_bulk", e->off, 1); puts_(": as expected\n");
        } else if (mp_eq(bulk_buf, MP_TO(e), e->len)) {
            mp_where("av_bulk", e->off, 1); puts_(": already holds the target bytes\n");
        } else {
            ok = mp_refuse("av_bulk", e->off, 1, "holds neither set of bytes"); break;
        }
    }
#else
    (void)n_bulk;
    (void)bulk_buf;
    (void)mp_do_bulk;
#endif

    u32 lm_vas[MP_MAX];
    for (u32 i = 0; i < n_lm && ok; i++) {
        const struct mp_site *e = &mp_lm[i];
        u8 got[16];
        mp_do_lm[i] = 0;
        u32 va = mapped_at("/libmpr.so", e->off);
        u32 va_end = mapped_at("/libmpr.so", e->off + e->len - 1);
        lm_vas[i] = va;
        if (e->len > 16U || !va || !va_end || va_end != va + e->len - 1) {
            ok = mp_refuse("lm", e->off, e->kind, "not mapped cleanly in /proc/self/maps"); break;
        }
        const volatile u8 *p = (const volatile u8 *)va;
        for (u32 k = 0; k < e->len; k++) got[k] = p[k];
        if (!e->kind) {
            if (!mp_eq(got, e->stock, e->len)) { ok = mp_refuse("lm", e->off, e->kind, "is not as in the file"); break; }
            continue;
        }
        if (mp_eq(got, MP_FROM(e), e->len)) {
            mp_do_lm[i] = 1; n_todo++; mp_where("lm", e->off, e->kind); puts_(": as expected\n");
        } else if (mp_eq(got, MP_TO(e), e->len)) {
            mp_where("lm", e->off, e->kind); puts_(": already holds the target bytes\n");
        } else {
            ok = mp_refuse("lm", e->off, e->kind, "holds neither set of bytes"); break;
        }
    }

    if (!ok) goto cleanup;
#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
    u32 n_lo = sizeof mp_lo / sizeof mp_lo[0];
    u32 n_vu = sizeof mp_vu / sizeof mp_vu[0];
    u32 lo_vas[MP_MAX], vu_vas[MP_MAX];
    if (ok && !proc_check_sites("lo", "/libObj.so", mp_lo, n_lo, mp_do_lo, lo_vas, &n_todo)) ok = 0;
    if (ok && !proc_check_sites("vu", "/viewUnified2.so", mp_vu, n_vu, mp_do_vu, vu_vas, &n_todo)) ok = 0;
    if (!ok) goto cleanup;
#endif
    puts_("checks passed: every guard is as in the file, every site holds one of the two sets of bytes\n");
    if (!n_todo) {
#if defined(MP_CACHE_SYNC) && MP_CACHE_SYNC
        mp_cache_sync_from_sites(fd, n_av, mp_vu, n_vu, vu_vas);
#endif
        puts_("NOTHING TO DO: every site already holds the target bytes (" MP_VERB ")\n");
        goto cleanup;
    }

    int failed = 0, undo_bad = 0;
#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS && !IS_APPLY
    for (i32 ii = (i32)n_av - 1; ii >= 0 && !failed; ii--) {
        const struct mp_site *e = &mp_av[ii];
        if (mp_do_av[ii] != 1) continue;
        mp_do_av[ii] = 2;
        if (av_write_both(fd, e->off, e->len, MP_TO(e))) {
            mp_where("av", e->off, e->kind); puts_(": written and read back\n");
        } else {
            puts_("!! "); mp_where("av", e->off, e->kind); puts_(": write not seen in both views\n"); failed = 1;
        }
    }
#else
    for (u32 i = 0; i < n_av && !failed; i++) {
        const struct mp_site *e = &mp_av[i];
        if (mp_do_av[i] != 1) continue;
        mp_do_av[i] = 2;
        if (av_write_both(fd, e->off, e->len, MP_TO(e))) {
            mp_where("av", e->off, e->kind); puts_(": written and read back\n");
        } else {
            puts_("!! "); mp_where("av", e->off, e->kind); puts_(": write not seen in both views\n"); failed = 1;
        }
    }
#endif
#if MP_NUM_BULK > 0
    for (u32 i = 0; i < n_bulk && !failed; i++) {
        const struct mp_bulk *e = &mp_bulk[i];
        if (mp_do_bulk[i] != 1) continue;
        mp_do_bulk[i] = 2;
        if (av_write_both(fd, e->off, e->len, MP_TO(e))) {
            mp_where("av_bulk", e->off, 1); puts_(": written and read back\n");
        } else {
            puts_("!! "); mp_where("av_bulk", e->off, 1); puts_(": write not seen in both views\n"); failed = 1;
        }
    }
#endif
    for (u32 i = 0; i < n_lm && !failed; i++) {
        const struct mp_site *e = &mp_lm[i];
        if (mp_do_lm[i] != 1) continue;
        mp_do_lm[i] = 2;
        if (!mp_lm_put(pm, lm_vas[i], MP_TO(e), e->len)) {
            puts_("!! "); mp_where("lm", e->off, e->kind); puts_(": /proc/self/mem write failed\n"); failed = 1;
        } else if (!mp_lm_is(lm_vas[i], e->len, MP_TO(e))) {
            puts_("!! "); mp_where("lm", e->off, e->kind); puts_(": write not seen in process memory\n"); failed = 1;
        } else {
            mp_where("lm", e->off, e->kind); puts_(": written and read back\n");
        }
    }
#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
    if (!failed && !proc_write_sites(pm, "lo", mp_lo, n_lo, mp_do_lo, lo_vas)) failed = 1;
    if (!failed && !proc_write_sites(pm, "vu", mp_vu, n_vu, mp_do_vu, vu_vas)) failed = 1;
#endif

    if (!failed) {
#if defined(MP_CACHE_SYNC) && MP_CACHE_SYNC
        mp_cache_sync_from_sites(fd, n_av, mp_vu, n_vu, vu_vas);
#endif
        puts_("DONE: every site holds the target bytes (" MP_VERB ")\n");
        goto cleanup;
    }

#if defined(MP_ENABLE_UI_LIBS) && MP_ENABLE_UI_LIBS
    undo_bad |= proc_undo_sites(pm, "vu", mp_vu, n_vu, mp_do_vu, vu_vas);
    undo_bad |= proc_undo_sites(pm, "lo", mp_lo, n_lo, mp_do_lo, lo_vas);
#endif

    for (i32 i = (i32)n_lm - 1; i >= 0; i--) {
        const struct mp_site *e = &mp_lm[i];
        if (mp_do_lm[i] != 2) continue;
        if (mp_lm_put(pm, lm_vas[i], MP_FROM(e), e->len) && mp_lm_is(lm_vas[i], e->len, MP_FROM(e))) {
            puts_("undo "); mp_where("lm", e->off, e->kind); puts_(": put back\n");
        } else {
            puts_("!! undo "); mp_where("lm", e->off, e->kind); puts_(": NOT put back\n"); undo_bad = 1;
        }
    }
#if MP_NUM_BULK > 0
    for (i32 i = (i32)n_bulk - 1; i >= 0; i--) {
        const struct mp_bulk *e = &mp_bulk[i];
        if (mp_do_bulk[i] != 2) continue;
        if (av_write_both(fd, e->off, e->len, MP_FROM(e))) {
            puts_("undo "); mp_where("av_bulk", e->off, 1); puts_(": put back\n");
        } else {
            puts_("!! undo "); mp_where("av_bulk", e->off, 1); puts_(": NOT put back\n"); undo_bad = 1;
        }
    }
#endif
    for (i32 i = (i32)n_av - 1; i >= 0; i--) {
        const struct mp_site *e = &mp_av[i];
        if (mp_do_av[i] != 2) continue;
        if (av_write_both(fd, e->off, e->len, MP_FROM(e))) {
            puts_("undo "); mp_where("av", e->off, e->kind); puts_(": put back\n");
        } else {
            puts_("!! undo "); mp_where("av", e->off, e->kind); puts_(": NOT put back\n"); undo_bad = 1;
        }
    }
    puts_(undo_bad ? "!! UNDO INCOMPLETE: memory may be partly changed; cold boot the camera\n"
                   : "NOT DONE: a step failed; every site touched was put back\n");

cleanup:
    sys_close(pm);
    sys_close(fd);
finish:
    puts_("== done, bytes written before this line: "); putnum((i32)out_total); puts_("\n");
    sys_close(rfd);
    out_fd = -1;
}

__attribute__((constructor, used)) void a7c_write_ctor(void) { run(); }

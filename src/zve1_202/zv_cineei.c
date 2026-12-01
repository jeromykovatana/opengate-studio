/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * ZV-E1 2.02 Cine EI / Cine EI Quick / Base ISO (800/12800) volatile-RAM helper.
 *   LEVEL == 18: 100% read-only verification (no NR_pwrite64, zero memory writes).
 *   LEVEL == 19: Apply (cave -> GNU_RELRO/BSS data -> .text hooks + cache sync).
 *   LEVEL == 20: Putback (.text hooks -> GNU_RELRO/BSS undo -> cave + cache sync).
 *
 * 100% volatile RAM via /proc/self/mem pwrite64; never touches eMMC or BK4 files.
 */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long long u64;
typedef long long i64;

#include "expected_ap_cineei_zv_v1.h"

#ifndef LEVEL
#define LEVEL 18
#endif

#ifndef TEST_ROOT
#define TEST_ROOT ""
#endif

#define RESULT_DIR  TEST_ROOT "/tmp_wbshd"
#define RESULT_PATH TEST_ROOT "/tmp_wbshd/readcheck_result.txt"
#define MAPS_PATH   TEST_ROOT "/proc/self/maps"
#define MEM_PATH    TEST_ROOT "/proc/self/mem"

#define NR_mkdirat  34
#define NR_openat   56
#define NR_close    57
#define NR_read     63
#define NR_write    64
#define NR_pread64  67
#define NR_pwrite64 68

#define AT_FDCWD (-100)
#define O_RDONLY 0
#define O_WRONLY 1
#define O_RDWR   2
#define O_CREAT  0100
#define O_TRUNC  01000

#define UNDO_MAGIC   0x565a4543U /* "CEZV" */
#define UNDO_VERSION 2U

struct cineei_undo_state {
    u32 magic;
    u32 version;
    u32 applied;
    u32 orig_ram_log;
    u8  nid_dec_mask[16]; /* 128 bits, covers CINEEI_STATIC_NID_COUNT (76) */
    u32 hooks_written;
    u32 preds_written;
    u32 ui_written;
    u32 nids_decremented;
    u32 flags_written;
};

_Static_assert(sizeof(struct cineei_undo_state) <= CINEEI_BSS_UNDO_SIZE,
               "undo state exceeds 256-byte .bss reservation");
_Static_assert(CINEEI_STATIC_NID_COUNT <= 128U, "nid_dec_mask overflow");
_Static_assert(CINEEI_CAVE_SIZE <= (CINEEI_CAVE_LIMIT - CINEEI_CAVE_VA), "cave overflow");

__attribute__((noinline)) static i64 sc(i64 nr, i64 a0, i64 a1, i64 a2, i64 a3, i64 a4, i64 a5) {
    register i64 x8 __asm__("x8") = nr;
    register i64 x0 __asm__("x0") = a0;
    register i64 x1 __asm__("x1") = a1;
    register i64 x2 __asm__("x2") = a2;
    register i64 x3 __asm__("x3") = a3;
    register i64 x4 __asm__("x4") = a4;
    register i64 x5 __asm__("x5") = a5;
    __asm__ volatile("svc #0"
                     : "+r"(x0)
                     : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5)
                     : "memory", "cc");
    return x0;
}

static void mem_zero(void *p, u64 n) {
    u8 *b = (u8 *)p;
    for (u64 i = 0; i < n; i++) b[i] = 0;
}

static int mem_eq(const u8 *a, const u8 *b, u64 n) {
    for (u64 i = 0; i < n; i++) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

struct log_buf {
    char buf[4096];
    u32  pos;
};

static void lb_char(struct log_buf *lb, char c) {
    if (lb->pos + 1U < sizeof(lb->buf)) lb->buf[lb->pos++] = c;
}

static void lb_str(struct log_buf *lb, const char *s) {
    while (*s) lb_char(lb, *s++);
}

static void lb_hex(struct log_buf *lb, u64 v) {
    static const char hx[] = "0123456789abcdef";
    lb_str(lb, "0x");
    if (v == 0) {
        lb_char(lb, '0');
        return;
    }
    char tmp[16];
    int n = 0;
    while (v > 0 && n < 16) {
        tmp[n++] = hx[v & 0xfU];
        v >>= 4;
    }
    while (n > 0) lb_char(lb, tmp[--n]);
}

static void lb_dec(struct log_buf *lb, u64 v) {
    if (v == 0) {
        lb_char(lb, '0');
        return;
    }
    char tmp[24];
    int n = 0;
    while (v > 0 && n < 24) {
        tmp[n++] = (char)('0' + (v % 10ULL));
        v /= 10ULL;
    }
    while (n > 0) lb_char(lb, tmp[--n]);
}

static void lb_flush(struct log_buf *lb) {
    sc(NR_mkdirat, AT_FDCWD, (i64)RESULT_DIR, 0755, 0, 0, 0);
    int fd = (int)sc(NR_openat, AT_FDCWD, (i64)RESULT_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0644, 0, 0);
    if (fd >= 0) {
        u32 off = 0;
        while (off < lb->pos) {
            i64 w = sc(NR_write, fd, (i64)(lb->buf + off), (i64)(lb->pos - off), 0, 0, 0);
            if (w <= 0) break;
            off += (u32)w;
        }
        sc(NR_close, fd, 0, 0, 0, 0, 0);
    }
}

static int parse_hex_u64(const char *s, u32 len, u64 *out) {
    if (len == 0) return 0;
    u64 v = 0;
    for (u32 i = 0; i < len; i++) {
        char c = s[i];
        u64 d;
        if (c >= '0' && c <= '9') d = (u64)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (u64)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (u64)(c - 'A' + 10);
        else return 0;
        v = (v << 4) | d;
    }
    *out = v;
    return 1;
}

static int str_ends_with(const char *s, u32 slen, const char *suf, u32 suflen) {
    if (slen < suflen) return 0;
    for (u32 i = 0; i < suflen; i++) {
        if (s[slen - suflen + i] != suf[i]) return 0;
    }
    return 1;
}

/* Locate lowest r-xp mapping of appFw.so (file offset 0). */
static int find_appfw_base(u64 *out_lo) {
    int fd = (int)sc(NR_openat, AT_FDCWD, (i64)MAPS_PATH, O_RDONLY, 0, 0, 0);
    if (fd < 0) return 0;

    char buf[32768];
    u32 total = 0;
    while (total + 1U < sizeof(buf)) {
        i64 r = sc(NR_read, fd, (i64)(buf + total), (i64)(sizeof(buf) - 1U - total), 0, 0, 0);
        if (r <= 0) break;
        total += (u32)r;
    }
    sc(NR_close, fd, 0, 0, 0, 0, 0);
    buf[total] = '\0';

    u32 pos = 0;
    while (pos < total) {
        u32 line_start = pos;
        while (pos < total && buf[pos] != '\n') pos++;
        u32 line_end = pos;
        if (pos < total && buf[pos] == '\n') pos++;

        /* Trim trailing CR if any */
        if (line_end > line_start && buf[line_end - 1U] == '\r') line_end--;

        const char *ln = buf + line_start;
        u32 llen = line_end - line_start;
        if (!str_ends_with(ln, llen, "appFw.so", 8U)) continue;

        /* Parse start-end perms offset ... */
        u32 dash = 0;
        while (dash < llen && ln[dash] != '-') dash++;
        if (dash >= llen) continue;
        u32 sp1 = dash + 1U;
        while (sp1 < llen && ln[sp1] != ' ') sp1++;
        if (sp1 + 5U >= llen) continue;

        /* Require r-xp */
        if (ln[sp1 + 1U] != 'r' || ln[sp1 + 2U] != '-' || ln[sp1 + 3U] != 'x') continue;

        /* Check offset == 0 */
        u32 sp2 = sp1 + 1U;
        while (sp2 < llen && ln[sp2] != ' ') sp2++;
        while (sp2 < llen && ln[sp2] == ' ') sp2++;
        u32 off_end = sp2;
        while (off_end < llen && ln[off_end] != ' ') off_end++;
        u64 file_off = 1;
        if (!parse_hex_u64(ln + sp2, off_end - sp2, &file_off) || file_off != 0ULL) continue;

        u64 start_va = 0;
        if (!parse_hex_u64(ln, dash, &start_va)) continue;
        *out_lo = start_va;
        return 1;
    }
    return 0;
}

static int mem_read(int memfd, u64 addr, void *dst, u32 len) {
    u8 *p = (u8 *)dst;
    u32 done = 0;
    while (done < len) {
        i64 r = sc(NR_pread64, memfd, (i64)(p + done), (i64)(len - done), (i64)(addr + done), 0, 0);
        if (r <= 0) return 0;
        done += (u32)r;
    }
    return 1;
}

#if LEVEL != 18
static int mem_write(int memfd, u64 addr, const void *src, u32 len) {
    const u8 *p = (const u8 *)src;
    u32 done = 0;
    while (done < len) {
        i64 w = sc(NR_pwrite64, memfd, (i64)(p + done), (i64)(len - done), (i64)(addr + done), 0, 0);
        if (w <= 0) return 0;
        done += (u32)w;
    }
    return 1;
}

static void sync_icache_range(u64 start, u32 len) {
    u64 addr = start & ~63ULL;
    u64 end = start + len;
    while (addr < end) {
        __asm__ volatile("dc cvau, %0" :: "r"(addr) : "memory");
        addr += 64ULL;
    }
    __asm__ volatile("dsb ish" ::: "memory");
    addr = start & ~63ULL;
    while (addr < end) {
        __asm__ volatile("ic ivau, %0" :: "r"(addr) : "memory");
        addr += 64ULL;
    }
    __asm__ volatile("dsb ish\n\tisb" ::: "memory");
}
#endif

static int bounds_ok(u64 va, u32 len, int seg_kind) {
    /* seg_kind: 0=RX, 1=RELRO, 2=DATA/BSS */
    u64 end = va + (u64)len;
    if (end < va) return 0;
    if (seg_kind == 0) return end <= CINEEI_RX_END;
    if (seg_kind == 1) return va >= CINEEI_RELRO_START && end <= CINEEI_RELRO_END;
    if (seg_kind == 2) return va >= CINEEI_DATA_START && end <= CINEEI_BSS_END;
    return 0;
}

static void run_cineei(void) {
    struct log_buf lb;
    lb.pos = 0;
    lb_str(&lb, "cineei_zv_202 level=E");
    lb_dec(&lb, (u64)LEVEL);
    lb_str(&lb, "\n");

    u64 lo = 0;
    if (!find_appfw_base(&lo)) {
        lb_str(&lb, "ERR: appFw.so base not found in maps\n");
        lb_flush(&lb);
        return;
    }
    lb_str(&lb, "lo=");
    lb_hex(&lb, lo);
    lb_str(&lb, "\n");

    int mem_flags = (LEVEL == 18) ? O_RDONLY : O_RDWR;
    int memfd = (int)sc(NR_openat, AT_FDCWD, (i64)MEM_PATH, mem_flags, 0, 0, 0);
    if (memfd < 0) {
        lb_str(&lb, "ERR: open /proc/self/mem failed\n");
        lb_flush(&lb);
        return;
    }

    /* Check cave, hooks, UI col13, predicates */
    u8 cave_cur[CINEEI_CAVE_SIZE];
    if (!bounds_ok(CINEEI_CAVE_VA, CINEEI_CAVE_SIZE, 0) ||
        !mem_read(memfd, lo + CINEEI_CAVE_VA, cave_cur, CINEEI_CAVE_SIZE)) {
        lb_str(&lb, "ERR: cave read failed\n");
        sc(NR_close, memfd, 0, 0, 0, 0, 0);
        lb_flush(&lb);
        return;
    }

    int cave_is_stock = mem_eq(cave_cur, CINEEI_CAVE_EXPECTED, CINEEI_CAVE_SIZE);
    int cave_is_patch = mem_eq(cave_cur, CINEEI_CAVE_PATCH, CINEEI_CAVE_SIZE);

    u32 hooks_stock = 0, hooks_patch = 0;
    for (u32 i = 0; i < CINEEI_HOOK_COUNT; i++) {
        u32 insn = 0;
        if (!bounds_ok(CINEEI_HOOKS[i].va, 4U, 0) ||
            !mem_read(memfd, lo + CINEEI_HOOKS[i].va, &insn, 4U)) {
            lb_str(&lb, "ERR: hook read failed\n");
            sc(NR_close, memfd, 0, 0, 0, 0, 0);
            lb_flush(&lb);
            return;
        }
        if (insn == CINEEI_HOOKS[i].expected_insn) hooks_stock++;
        else if (insn == CINEEI_HOOKS[i].patch_insn) hooks_patch++;
    }

    u32 ui_stock = 0, ui_patch = 0;
    for (u32 i = 0; i < CINEEI_UI_COUNT; i++) {
        u8 b = 0xffU;
        if (!bounds_ok(CINEEI_UI_BYTES[i].va, 1U, 1) ||
            !mem_read(memfd, lo + CINEEI_UI_BYTES[i].va, &b, 1U)) {
            lb_str(&lb, "ERR: ui read failed\n");
            sc(NR_close, memfd, 0, 0, 0, 0, 0);
            lb_flush(&lb);
            return;
        }
        if (b == CINEEI_UI_BYTES[i].expected) ui_stock++;
        else if (b == CINEEI_UI_BYTES[i].patch) ui_patch++;
    }

    u32 pred_stock = 0, pred_patch = 0;
    for (u32 i = 0; i < CINEEI_PRED_COUNT; i++) {
        u64 fn = 0;
        if (!bounds_ok(CINEEI_PREDS[i].va, 8U, 1) ||
            !mem_read(memfd, lo + CINEEI_PREDS[i].va, &fn, 8U)) {
            lb_str(&lb, "ERR: pred read failed\n");
            sc(NR_close, memfd, 0, 0, 0, 0, 0);
            lb_flush(&lb);
            return;
        }
        if (fn == (lo + CINEEI_PREDS[i].expected)) pred_stock++;
        else if (fn == (lo + CINEEI_PREDS[i].patch)) pred_patch++;
    }

    struct cineei_undo_state undo;
    mem_zero(&undo, sizeof(undo));
    if (!bounds_ok(CINEEI_BSS_UNDO_VA, sizeof(undo), 2) ||
        !mem_read(memfd, lo + CINEEI_BSS_UNDO_VA, &undo, sizeof(undo))) {
        lb_str(&lb, "ERR: undo read failed\n");
        sc(NR_close, memfd, 0, 0, 0, 0, 0);
        lb_flush(&lb);
        return;
    }

    u32 ram_log = 0, ram_base_iso = 0;
    mem_read(memfd, lo + CINEEI_RAM_LOG_VA, &ram_log, 4U);
    mem_read(memfd, lo + CINEEI_RAM_BASE_ISO_VA, &ram_base_iso, 4U);

    lb_str(&lb, "cave_stock="); lb_dec(&lb, (u64)cave_is_stock);
    lb_str(&lb, " cave_patch="); lb_dec(&lb, (u64)cave_is_patch);
    lb_str(&lb, " hooks="); lb_dec(&lb, (u64)hooks_stock); lb_char(&lb, '/'); lb_dec(&lb, (u64)hooks_patch);
    lb_str(&lb, " ui="); lb_dec(&lb, (u64)ui_stock); lb_char(&lb, '/'); lb_dec(&lb, (u64)ui_patch);
    lb_str(&lb, " pred="); lb_dec(&lb, (u64)pred_stock); lb_char(&lb, '/'); lb_dec(&lb, (u64)pred_patch);
    lb_str(&lb, " log="); lb_dec(&lb, (u64)ram_log);
    lb_str(&lb, " base_iso="); lb_dec(&lb, (u64)ram_base_iso);
    lb_str(&lb, "\n");

#if LEVEL == 18
    u32 nids_ge1 = 0;
    for (u32 i = 0; i < CINEEI_STATIC_NID_COUNT; i++) {
        u32 cnt = 0;
        if (bounds_ok(CINEEI_STATIC_NIDS[i].cnt_va, 4U, 2) &&
            mem_read(memfd, lo + CINEEI_STATIC_NIDS[i].cnt_va, &cnt, 4U) &&
            cnt >= 1U && cnt <= 64U) {
            nids_ge1++;
        }
    }
    lb_str(&lb, "READCHECK_OK nids_ge1="); lb_dec(&lb, (u64)nids_ge1);
    lb_char(&lb, '/'); lb_dec(&lb, (u64)CINEEI_STATIC_NID_COUNT);
    lb_str(&lb, " undo_applied="); lb_dec(&lb, (u64)(undo.magic == UNDO_MAGIC ? undo.applied : 0U));
    lb_str(&lb, "\n");

#elif LEVEL == 19
    if (cave_is_patch && hooks_patch == CINEEI_HOOK_COUNT &&
        ui_patch == CINEEI_UI_COUNT && pred_patch == CINEEI_PRED_COUNT &&
        undo.magic == UNDO_MAGIC && undo.version == UNDO_VERSION && undo.applied == 1U) {
        lb_str(&lb, "APPLY_IDEMPOTENT_OK\n");
    } else if (!cave_is_stock || hooks_stock != CINEEI_HOOK_COUNT ||
               ui_stock != CINEEI_UI_COUNT || pred_stock != CINEEI_PRED_COUNT) {
        lb_str(&lb, "ERR: pre-apply guard mismatch\n");
    } else {
        int pre_ok = 1;
        for (u32 i = 0; i < CINEEI_STATIC_NID_COUNT; i++) {
            u32 cnt = 0;
            if (!bounds_ok(CINEEI_STATIC_NIDS[i].cnt_va, 4U, 2) ||
                !bounds_ok(CINEEI_STATIC_NIDS[i].flag_va, 1U, 2) ||
                !mem_read(memfd, lo + CINEEI_STATIC_NIDS[i].cnt_va, &cnt, 4U) ||
                cnt == 0U || cnt > 64U) {
                pre_ok = 0;
                break;
            }
        }
        if (!pre_ok) {
            lb_str(&lb, "ERR: static nid cnt out of range\n");
        } else {
            int ok = 1;
            /* 1. Cave write + I/D cache sync */
            if (!mem_write(memfd, lo + CINEEI_CAVE_VA, CINEEI_CAVE_PATCH, CINEEI_CAVE_SIZE)) ok = 0;
            if (ok) sync_icache_range(lo + CINEEI_CAVE_VA, CINEEI_CAVE_SIZE);

            /* 2. Data writes (GNU_RELRO predicates + UI col13 + .bss HAITA + undo snapshot) */
            for (u32 i = 0; ok && i < CINEEI_PRED_COUNT; i++) {
                u64 v = lo + CINEEI_PREDS[i].patch;
                if (!mem_write(memfd, lo + CINEEI_PREDS[i].va, &v, 8U)) ok = 0;
            }
            for (u32 i = 0; ok && i < CINEEI_UI_COUNT; i++) {
                u8 v = CINEEI_UI_BYTES[i].patch;
                if (!mem_write(memfd, lo + CINEEI_UI_BYTES[i].va, &v, 1U)) ok = 0;
            }

            mem_zero(&undo, sizeof(undo));
            undo.magic = UNDO_MAGIC;
            undo.version = UNDO_VERSION;
            undo.applied = 1U;
            undo.orig_ram_log = ram_log;

            for (u32 i = 0; ok && i < CINEEI_STATIC_NID_COUNT; i++) {
                u32 cnt = 0;
                if (!mem_read(memfd, lo + CINEEI_STATIC_NIDS[i].cnt_va, &cnt, 4U) ||
                    cnt == 0U || cnt > 64U) {
                    ok = 0;
                    break;
                }
                u32 nc = cnt - 1U;
                if (!mem_write(memfd, lo + CINEEI_STATIC_NIDS[i].cnt_va, &nc, 4U)) {
                    ok = 0;
                    break;
                }
                undo.nid_dec_mask[i >> 3] |= (u8)(1U << (i & 7U));
                undo.nids_decremented++;
                /* Mirror 0x02515b0c: flip flag to 1 ONLY when refcount hits 0 */
                if (nc == 0U) {
                    u8 one = 1U;
                    if (!mem_write(memfd, lo + CINEEI_STATIC_NIDS[i].flag_va, &one, 1U)) {
                        ok = 0;
                        break;
                    }
                    undo.flags_written++;
                }
            }

            undo.hooks_written = CINEEI_HOOK_COUNT;
            undo.preds_written = CINEEI_PRED_COUNT;
            undo.ui_written = CINEEI_UI_COUNT;
            if (ok && !mem_write(memfd, lo + CINEEI_BSS_UNDO_VA, &undo, sizeof(undo))) ok = 0;

            /* 3. .text hooks + I/D cache sync */
            for (u32 i = 0; ok && i < CINEEI_HOOK_COUNT; i++) {
                u32 insn = CINEEI_HOOKS[i].patch_insn;
                if (!mem_write(memfd, lo + CINEEI_HOOKS[i].va, &insn, 4U)) ok = 0;
                if (ok) sync_icache_range(lo + CINEEI_HOOKS[i].va, 4U);
            }

            lb_str(&lb, ok ? "APPLY_OK\n" : "ERR: apply failed\n");
        }
    }

#elif LEVEL == 20
    if (cave_is_stock && hooks_stock == CINEEI_HOOK_COUNT &&
        ui_stock == CINEEI_UI_COUNT && pred_stock == CINEEI_PRED_COUNT &&
        undo.magic == 0U) {
        lb_str(&lb, "PUTBACK_IDEMPOTENT_OK\n");
    } else if (!cave_is_patch || hooks_patch != CINEEI_HOOK_COUNT) {
        lb_str(&lb, "ERR: pre-putback guard mismatch\n");
    } else {
        int ok = 1;
        /* Clamp live RAM Log Shooting <= 1 before removing .text hooks */
        if (ram_log > 1U) {
            u32 clamped = 1U;
            if (!mem_write(memfd, lo + CINEEI_RAM_LOG_VA, &clamped, 4U)) ok = 0;
        }
        /* Clamp *([persist_unit+8]) via u64 pointer at 0x7e496f0 if initialized */
        u64 pu_ptr = 0;
        u32 pu_log = 0;
        if (ok && mem_read(memfd, lo + 0x07e496f0ULL, &pu_ptr, 8U) && pu_ptr != 0ULL &&
            mem_read(memfd, pu_ptr, &pu_log, 4U) && pu_log > 1U && pu_log <= 3U) {
            u32 clamped = 1U;
            if (!mem_write(memfd, pu_ptr, &clamped, 4U)) ok = 0;
        }

        /* 1. Restore .text hooks + I/D cache sync */
        for (u32 i = 0; ok && i < CINEEI_HOOK_COUNT; i++) {
            u32 insn = CINEEI_HOOKS[i].expected_insn;
            if (!mem_write(memfd, lo + CINEEI_HOOKS[i].va, &insn, 4U)) ok = 0;
            if (ok) sync_icache_range(lo + CINEEI_HOOKS[i].va, 4U);
        }

        /* 2. Restore GNU_RELRO UI col13 + predicates + .bss HAITA undo */
        for (u32 i = 0; ok && i < CINEEI_UI_COUNT; i++) {
            u8 v = CINEEI_UI_BYTES[i].expected;
            if (!mem_write(memfd, lo + CINEEI_UI_BYTES[i].va, &v, 1U)) ok = 0;
        }
        for (u32 i = 0; ok && i < CINEEI_PRED_COUNT; i++) {
            u64 v = lo + CINEEI_PREDS[i].expected;
            if (!mem_write(memfd, lo + CINEEI_PREDS[i].va, &v, 8U)) ok = 0;
        }

        if (undo.magic == UNDO_MAGIC && undo.version == UNDO_VERSION && undo.applied == 1U) {
            for (u32 i = 0; ok && i < CINEEI_STATIC_NID_COUNT; i++) {
                if ((undo.nid_dec_mask[i >> 3] >> (i & 7U)) & 1U) {
                    u32 cnt = 0;
                    if (!mem_read(memfd, lo + CINEEI_STATIC_NIDS[i].cnt_va, &cnt, 4U)) {
                        ok = 0;
                        break;
                    }
                    u32 oc = cnt + 1U;
                    if (!mem_write(memfd, lo + CINEEI_STATIC_NIDS[i].cnt_va, &oc, 4U)) {
                        ok = 0;
                        break;
                    }
                    /* Mirror 0x02515b44: clear flag back to 0 ONLY on 0 -> 1 transition */
                    if (cnt == 0U) {
                        u8 z = 0U;
                        if (!mem_write(memfd, lo + CINEEI_STATIC_NIDS[i].flag_va, &z, 1U)) {
                            ok = 0;
                            break;
                        }
                    }
                }
            }
            struct cineei_undo_state z_undo;
            mem_zero(&z_undo, sizeof(z_undo));
            if (ok && !mem_write(memfd, lo + CINEEI_BSS_UNDO_VA, &z_undo, sizeof(z_undo))) ok = 0;
        }

        /* 3. Restore cave + I/D cache sync */
        if (ok && !mem_write(memfd, lo + CINEEI_CAVE_VA, CINEEI_CAVE_EXPECTED, CINEEI_CAVE_SIZE)) ok = 0;
        if (ok) sync_icache_range(lo + CINEEI_CAVE_VA, CINEEI_CAVE_SIZE);

        lb_str(&lb, ok ? "PUTBACK_OK\n" : "ERR: putback failed\n");
    }
#endif

    sc(NR_close, memfd, 0, 0, 0, 0, 0);
    lb_flush(&lb);
}

__attribute__((constructor)) static void zv_cineei_ctor(void) {
    run_cineei();
}

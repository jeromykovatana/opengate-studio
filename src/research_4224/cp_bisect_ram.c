/*
 * OpenGate Studio — Clean-Room Quarantined 4224x2816 Volatile CP RAM Bisection Helper
 * Copyright (C) 2026 ArcaneLantern & OpenGate Studio Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Strictly 100% offline & volatile RAM only:
 *   - R_MODE=0: Read-only probe (sen_dma_transfer dir=0 only; zero writes).
 *   - R_MODE=1: Bisect M1-only fix (HD 0x28/0x29 untouched; 4K slots 0..6 0xe40000, slot 7 0x7fd/1MiB).
 *   - R_MODE=2: Bisect M2-solved 8-slot DMM (HD untouched; 8x 0xe40000 + 0x039/0x2ac rebalance).
 * Zero pwrite64, zero flash writes, <= 16 B guards, atomic reverse rollback on mismatch.
 */
#ifndef R_MODE
#error "cp_bisect_ram.c requires -DR_MODE=0|1|2"
#endif
#ifndef IS_APPLY
#define IS_APPLY 1
#endif
#ifndef R_HEADER
#error "cp_bisect_ram.c requires -DR_HEADER"
#endif

typedef unsigned char u8;
typedef unsigned int u32;
typedef int i32;
typedef unsigned long long u64;
typedef long long i64;

struct bisect_word {
    u32 address;
    u8 group;
    u8 stock[4];
    u8 changed[4];
};

struct bisect_guard {
    u32 address;
    u32 len;
    u8 bytes[16];
};

#include R_HEADER

#if IS_APPLY
#define W_FROM(w) ((w)->stock)
#define W_TO(w)   ((w)->changed)
#define ACTION_STR "apply"
#else
#define W_FROM(w) ((w)->changed)
#define W_TO(w)   ((w)->stock)
#define ACTION_STR "putback"
#endif

#define CP_PAGE_SIZE 4096U
#define RESULT_PRIMARY "/tmp_network/research_4224_result.txt"
#define RESULT_FALLBACK "/tmp/jiritsu/research_4224_result.txt"

extern u64 cam_dmm_alloc(u32 size, u32 *handle) __asm__("_Z9dmm_allocjPj");
extern u64 cam_dmm_free(u32 handle) __asm__("_Z8dmm_freej");
extern u32 sen_dma_transfer(u32 dir, u64 src, u64 dst, u32 size);

/* AArch64 Linux syscalls (read/write/openat/close/mmap/munmap ONLY — zero pwrite64) */
#define NR_openat 56
#define NR_close  57
#define NR_read   63
#define NR_write  64
#define NR_munmap 215
#define NR_mmap   222

#define AT_FDCWD (-100)
#define O_RDONLY 0
#define O_RDWR   2
#define O_CREAT_TRUNC (1 | 0x40 | 0x200)
#define O_SYNC   0x101000
#define PROT_READ  1
#define PROT_WRITE 2
#define MAP_SHARED 1

static i64 sc6(i64 n, i64 a, i64 b, i64 c, i64 d, i64 e, i64 f)
{
    register i64 x8 __asm__("x8") = n;
    register i64 x0 __asm__("x0") = a;
    register i64 x1 __asm__("x1") = b;
    register i64 x2 __asm__("x2") = c;
    register i64 x3 __asm__("x3") = d;
    register i64 x4 __asm__("x4") = e;
    register i64 x5 __asm__("x5") = f;
    __asm__ volatile("svc #0"
                     : "+r"(x0)
                     : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5)
                     : "memory", "cc");
    return x0;
}

static i32 sys_open(const char *p, i32 flags, i32 mode)
{
    return (i32)sc6(NR_openat, AT_FDCWD, (i64)p, (i64)flags, (i64)mode, 0, 0);
}
static i64 sys_write(i32 fd, const void *b, u64 n)
{
    return sc6(NR_write, (i64)fd, (i64)b, (i64)n, 0, 0, 0);
}
static void sys_close(i32 fd) { (void)sc6(NR_close, (i64)fd, 0, 0, 0, 0, 0); }
static void sys_munmap(void *p, u64 len) { (void)sc6(NR_munmap, (i64)p, (i64)len, 0, 0, 0, 0); }
static i64 sys_mmap(u64 addr, u64 len, i32 prot, i32 flags, i32 fd, u64 off)
{
    return sc6(NR_mmap, (i64)addr, (i64)len, (i64)prot, (i64)flags, (i64)fd, (i64)off);
}

static i32 out_fd = -1;

static void puts_(const char *s)
{
    u64 n = 0;
    while (s[n]) n++;
    if (out_fd >= 0 && n > 0) (void)sys_write(out_fd, s, n);
}

static void puthex32(u32 v)
{
    char b[11];
    b[0] = '0';
    b[1] = 'x';
    for (int i = 0; i < 8; i++) {
        u32 nib = (v >> ((7 - i) * 4)) & 0xFU;
        b[2 + i] = (char)(nib < 10 ? ('0' + nib) : ('a' + nib - 10));
    }
    b[10] = '\0';
    puts_(b);
}

static int eq_bytes(const u8 *a, const u8 *b, u32 n)
{
    for (u32 i = 0; i < n; i++) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

#if R_MODE != 0
static int group_active(u8 grp)
{
#if R_MODE == 1
    return grp == 1 || grp == 2;
#elif R_MODE == 2
    return grp == 1 || grp == 3 || grp == 4;
#endif
}
#endif

static u8 *cp_read_line(u32 addr, u32 len, u8 *dma_buf, u64 dma_phys)
{
    u64 base = (u64)addr & ~63ULL;
    u64 end = ((u64)addr + (u64)len + 63ULL) & ~63ULL;
    u32 span = (u32)(end - base);
    if ((u64)addr < CP_LO || (u64)addr + (u64)len > CP_HI || span > CP_PAGE_SIZE) {
        return (u8 *)0;
    }
    for (u32 i = 0; i < span; i++) dma_buf[i] = 0xee;
    if (sen_dma_transfer(0U, base, dma_phys, span) != 0U) {
        return (u8 *)0;
    }
    return dma_buf + ((u64)addr - base);
}

#if R_MODE != 0
static int cp_write_word4(u32 addr, const u8 *val4, u8 *dma_buf, u64 dma_phys)
{
    u64 base = (u64)addr & ~63ULL;
    if ((u64)addr < CP_LO || (u64)addr + 4ULL > CP_HI) return 0;
    for (u32 i = 0; i < 64U; i++) dma_buf[i] = 0xee;
    if (sen_dma_transfer(0U, base, dma_phys, 64U) != 0U) return 0;
    u8 *slot = dma_buf + ((u64)addr - base);
    for (u32 i = 0; i < 4U; i++) slot[i] = val4[i];
    if (sen_dma_transfer(1U, dma_phys, base, 64U) != 0U) return 0;
    /* Read back and verify */
    for (u32 i = 0; i < 64U; i++) dma_buf[i] = 0xee;
    if (sen_dma_transfer(0U, base, dma_phys, 64U) != 0U) return 0;
    return eq_bytes(slot, val4, 4U);
}
#endif

static int open_log(void)
{
    out_fd = sys_open(RESULT_PRIMARY, O_CREAT_TRUNC, 0644);
    if (out_fd < 0) out_fd = sys_open(RESULT_FALLBACK, O_CREAT_TRUNC, 0644);
    return out_fd >= 0;
}

static int run_bisect(void)
{
    (void)open_log();
    puts_("== research_4224 (" CP_DESIGN ", " CP_BODY ", mode=");
#if R_MODE == 0
    puts_("R40ro");
#elif R_MODE == 1
    puts_("R41m1-" ACTION_STR);
#else
    puts_("R42m2-" ACTION_STR);
#endif
    puts_(") ==\n");

    if (!CP_CAN_WRITE && R_MODE != 0) {
        puts_("RESULT=FAIL_CLOSED_RO (CP DMM base not live-probed for " CP_BODY ")\n");
        if (out_fd >= 0) sys_close(out_fd);
        out_fd = -1;
        return -1;
    }

    u32 dmm_handle = 0;
    u64 dma_phys = cam_dmm_alloc(CP_PAGE_SIZE, &dmm_handle);
    if (!dma_phys || !dmm_handle) {
        puts_("RESULT=DMM_ALLOC_FAILED\n");
        if (out_fd >= 0) sys_close(out_fd);
        out_fd = -1;
        return -1;
    }

#if R_MODE == 0
    i32 fd_mem = sys_open("/dev/mem", O_RDONLY | O_SYNC, 0);
    i32 prot = PROT_READ;
#else
    i32 fd_mem = sys_open("/dev/mem", O_RDWR | O_SYNC, 0);
    i32 prot = PROT_READ | PROT_WRITE;
#endif
    if (fd_mem < 0) {
        puts_("RESULT=DEVMEM_OPEN_FAILED\n");
        (void)cam_dmm_free(dmm_handle);
        if (out_fd >= 0) sys_close(out_fd);
        out_fd = -1;
        return -1;
    }

    u64 page_base = dma_phys & ~((u64)CP_PAGE_SIZE - 1ULL);
    u64 page_off = dma_phys - page_base;
    u64 map_len = (page_off + CP_PAGE_SIZE + (u64)CP_PAGE_SIZE - 1ULL) & ~((u64)CP_PAGE_SIZE - 1ULL);
    i64 mapped = sys_mmap(0ULL, map_len, prot, MAP_SHARED, fd_mem, page_base);
    if (mapped < 0 && mapped > -4096LL) {
        puts_("RESULT=MMAP_FAILED\n");
        sys_close(fd_mem);
        (void)cam_dmm_free(dmm_handle);
        if (out_fd >= 0) sys_close(out_fd);
        out_fd = -1;
        return -1;
    }

    u8 *dma_buf = (u8 *)(mapped + (i64)page_off);
    int rc = 0;

    u32 n_guards = (u32)(sizeof(bisect_guards) / sizeof(bisect_guards[0]));
    for (u32 i = 0; i < n_guards; i++) {
        const struct bisect_guard *g = &bisect_guards[i];
        u8 *p = cp_read_line(g->address, g->len, dma_buf, dma_phys);
        if (!p || !eq_bytes(p, g->bytes, g->len)) {
            puts_("guard mismatch at "); puthex32(g->address); puts_("\nRESULT=GUARD_MISMATCH\n");
            rc = -2;
            goto cleanup;
        }
    }

    u32 n_words = (u32)(sizeof(bisect_words) / sizeof(bisect_words[0]));
    if (n_words > 32U) {
        rc = -3;
        goto cleanup;
    }

#if R_MODE == 0
    for (u32 i = 0; i < n_words; i++) {
        const struct bisect_word *w = &bisect_words[i];
        u8 *p = cp_read_line(w->address, 4U, dma_buf, dma_phys);
        if (!p) {
            puts_("RESULT=READ_FAILED\n");
            rc = -4;
            goto cleanup;
        }
        int is_stk = eq_bytes(p, w->stock, 4U);
        int is_chg = eq_bytes(p, w->changed, 4U);
        puts_("  "); puthex32(w->address);
        puts_(is_stk ? " [stock]\n" : (is_chg ? " [changed]\n" : " [unknown]\n"));
        if (!is_stk && !is_chg) rc = -5;
    }
    if (!CP_CAN_WRITE) {
        puts_("RESULT=PROBE_OK_FAIL_CLOSED_NO_WRITE\n");
    } else if (rc == 0) {
        puts_("RESULT=PROBE_OK\n");
    } else {
        puts_("RESULT=PROBE_MISMATCH\n");
    }
#else
    u8 todo[32];
    for (u32 i = 0; i < n_words; i++) {
        todo[i] = 0;
        const struct bisect_word *w = &bisect_words[i];
        u8 *p = cp_read_line(w->address, 4U, dma_buf, dma_phys);
        if (!p) {
            puts_("RESULT=READ_FAILED\n");
            rc = -4;
            goto cleanup;
        }
        if (w->group == 0) {
            if (!eq_bytes(p, w->stock, 4U)) {
                puts_("HD 0x3f1 anchor not stock at "); puthex32(w->address); puts_("\nRESULT=HD_ANCHOR_DIRTY\n");
                rc = -5;
                goto cleanup;
            }
            continue;
        }
        if (!group_active(w->group)) continue;
        if (eq_bytes(p, W_TO(w), 4U)) {
            todo[i] = 0; /* already target (idempotent) */
        } else if (eq_bytes(p, W_FROM(w), 4U)) {
            todo[i] = 1;
        } else {
            puts_("unexpected word at "); puthex32(w->address); puts_("\nRESULT=SITE_MISMATCH\n");
            rc = -5;
            goto cleanup;
        }
    }

    int failed = 0;
    for (u32 i = 0; i < n_words; i++) {
        if (todo[i] != 1) continue;
        const struct bisect_word *w = &bisect_words[i];
        todo[i] = 2;
        if (!cp_write_word4(w->address, W_TO(w), dma_buf, dma_phys)) {
            puts_("write/verify failed at "); puthex32(w->address); puts_("\n");
            failed = 1;
            break;
        }
    }
    if (failed) {
        int undo_bad = 0;
        for (u32 k = n_words; k > 0; k--) {
            u32 i = k - 1U;
            if (todo[i] != 2) continue;
            const struct bisect_word *w = &bisect_words[i];
            if (!cp_write_word4(w->address, W_FROM(w), dma_buf, dma_phys)) undo_bad = 1;
        }
        puts_(undo_bad ? "RESULT=ROLLBACK_FAILED\n" : "RESULT=ROLLED_BACK\n");
        rc = -6;
    } else {
        puts_("RESULT=BISECT_OK\n");
    }
#endif

cleanup:
    sys_munmap((void *)mapped, map_len);
    sys_close(fd_mem);
    (void)cam_dmm_free(dmm_handle);
    if (out_fd >= 0) sys_close(out_fd);
    out_fd = -1;
    return rc;
}

__attribute__((visibility("default")))
i32 JNI_OnLoad(void *vm, void *reserved)
{
    (void)vm;
    (void)reserved;
    (void)run_bisect();
    return 0x00010006;
}

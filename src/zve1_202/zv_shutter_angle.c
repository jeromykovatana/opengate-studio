/*
 * ZV-E1 2.02 Volatile-RAM Shutter Angle Helper (A18 readcheck / A19 apply / A20 putback).
 * Freestanding Linux AArch64 shared library executed via .init_array constructor on dlopen.
 * 100% volatile RAM only (/proc/self/mem pwrite64, results in tmpfs /tmp_wbshd/readcheck_result.txt);
 * never modifies eMMC or disk files.
 *
 * Build with -DLEVEL=18 (read-only check), -DLEVEL=19 (apply), or -DLEVEL=20 (putback).
 */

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

#include "expected_ap_shutter_zv_v1.h"

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;
typedef long long          s64;

/* Linux AArch64 syscall numbers */
#define SYS_mkdirat  34
#define SYS_openat   56
#define SYS_close    57
#define SYS_read     63
#define SYS_write    64
#define SYS_pread64  67
#define SYS_pwrite64 68

#define AT_FDCWD     (-100)
#define O_RDONLY     0
#define O_RDWR       2
#define O_WRONLY     1
#define O_CREAT      0100
#define O_TRUNC      01000

static inline s64 sys_call1(s64 nr, s64 a0) {
    register s64 x8 __asm__("x8") = nr;
    register s64 x0 __asm__("x0") = a0;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8) : "memory", "cc");
    return x0;
}

static inline s64 sys_call3(s64 nr, s64 a0, s64 a1, s64 a2) {
    register s64 x8 __asm__("x8") = nr;
    register s64 x0 __asm__("x0") = a0;
    register s64 x1 __asm__("x1") = a1;
    register s64 x2 __asm__("x2") = a2;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2) : "memory", "cc");
    return x0;
}

static inline s64 sys_call4(s64 nr, s64 a0, s64 a1, s64 a2, s64 a3) {
    register s64 x8 __asm__("x8") = nr;
    register s64 x0 __asm__("x0") = a0;
    register s64 x1 __asm__("x1") = a1;
    register s64 x2 __asm__("x2") = a2;
    register s64 x3 __asm__("x3") = a3;
    __asm__ volatile("svc #0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3) : "memory", "cc");
    return x0;
}

static inline int sys_mkdirat(int dirfd, const char *path, int mode) {
    return (int)sys_call3(SYS_mkdirat, (s64)dirfd, (s64)path, (s64)mode);
}

static inline int sys_openat(int dirfd, const char *path, int flags, int mode) {
    return (int)sys_call4(SYS_openat, (s64)dirfd, (s64)path, (s64)flags, (s64)mode);
}

static inline int sys_close(int fd) {
    return (int)sys_call1(SYS_close, (s64)fd);
}

static inline s64 sys_read(int fd, void *buf, u64 len) {
    return sys_call3(SYS_read, (s64)fd, (s64)buf, (s64)len);
}

static inline s64 sys_write(int fd, const void *buf, u64 len) {
    return sys_call3(SYS_write, (s64)fd, (s64)buf, (s64)len);
}

static inline s64 sys_pread64(int fd, void *buf, u64 len, u64 off) {
    return sys_call4(SYS_pread64, (s64)fd, (s64)buf, (s64)len, (s64)off);
}

#if LEVEL != 18
static inline s64 sys_pwrite64(int fd, const void *buf, u64 len, u64 off) {
    return sys_call4(SYS_pwrite64, (s64)fd, (s64)buf, (s64)len, (s64)off);
}

static void ad_sync(u64 addr, u64 len) {
    if (!len) return;
    u64 start = addr & ~63ULL;
    u64 end   = (addr + len + 63ULL) & ~63ULL;
    for (u64 p = start; p < end; p += 64ULL) {
        __asm__ volatile("dc cvau, %0" :: "r"(p) : "memory");
    }
    __asm__ volatile("dsb ish" ::: "memory");
    for (u64 p = start; p < end; p += 64ULL) {
        __asm__ volatile("ic ivau, %0" :: "r"(p) : "memory");
    }
    __asm__ volatile("dsb ish\n\tisb" ::: "memory");
}
#endif

static int mem_eq(const u8 *a, const u8 *b, u64 n) {
    for (u64 i = 0; i < n; i++) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

static u64 str_len(const char *s) {
    u64 n = 0;
    while (s[n]) n++;
    return n;
}

static int str_ends_with(const char *s, u64 len, const char *suf) {
    u64 slen = str_len(suf);
    if (len < slen) return 0;
    return mem_eq((const u8 *)(s + len - slen), (const u8 *)suf, slen);
}

static int parse_hex_u64(const char *s, u64 len, u64 *out) {
    u64 v = 0;
    if (!len) return -1;
    for (u64 i = 0; i < len; i++) {
        char c = s[i];
        u64 d;
        if (c >= '0' && c <= '9') d = (u64)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (u64)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (u64)(c - 'A' + 10);
        else return -1;
        v = (v << 4) | d;
    }
    *out = v;
    return 0;
}

/* Locate appFw.so load base (lo) from /proc/self/maps (file_off == 0, pathname ends with /appFw.so). */
static int find_appfw_base(u64 *out_lo) {
    int fd = sys_openat(AT_FDCWD, MAPS_PATH, O_RDONLY, 0);
    if (fd < 0) return -1;

    char line[512];
    u64 pos = 0;
    char ch = 0;
    int found = 0;

    while (!found) {
        s64 r = sys_read(fd, &ch, 1);
        if (r <= 0) break;
        if (ch != '\n') {
            if (pos + 1 < sizeof(line)) line[pos++] = ch;
            continue;
        }
        line[pos] = 0;
        /* Format: start-end perms offset dev inode pathname */
        u64 i = 0;
        while (i < pos && line[i] != '-') i++;
        if (i < pos) {
            u64 lo = 0;
            if (parse_hex_u64(line, i, &lo) == 0) {
                /* Skip to offset (3rd field) */
                u64 j = i + 1;
                while (j < pos && line[j] != ' ') j++;
                while (j < pos && line[j] == ' ') j++;
                /* perms */
                u64 perm_s = j;
                while (j < pos && line[j] != ' ') j++;
                u64 perm_len = j - perm_s;
                while (j < pos && line[j] == ' ') j++;
                /* offset */
                u64 off_s = j;
                while (j < pos && line[j] != ' ') j++;
                u64 foff = 1;
                if (parse_hex_u64(line + off_s, j - off_s, &foff) == 0 &&
                    foff == 0 && perm_len >= 3 && line[perm_s] == 'r' &&
                    str_ends_with(line, pos, "/appFw.so")) {
                    *out_lo = lo;
                    found = 1;
                }
            }
        }
        pos = 0;
    }
    sys_close(fd);
    return found ? 0 : -2;
}

static int pread_exact(int mem_fd, u64 addr, u8 *buf, u64 len) {
    u64 done = 0;
    while (done < len) {
        s64 r = sys_pread64(mem_fd, buf + done, len - done, addr + done);
        if (r <= 0) return -1;
        done += (u64)r;
    }
    return 0;
}

#if LEVEL != 18
static int pwrite_exact(int mem_fd, u64 addr, const u8 *buf, u64 len) {
    u64 done = 0;
    while (done < len) {
        s64 r = sys_pwrite64(mem_fd, buf + done, len - done, addr + done);
        if (r <= 0) return -1;
        done += (u64)r;
    }
    return 0;
}
#endif

static void write_log(const char *msg) {
#if LEVEL == 18
    const char *hdr = "shutter_angle_zv_202 level=A18\n";
#elif LEVEL == 19
    const char *hdr = "shutter_angle_zv_202 level=A19\n";
#else
    const char *hdr = "shutter_angle_zv_202 level=A20\n";
#endif
    (void)sys_mkdirat(AT_FDCWD, RESULT_DIR, 0755);
    int fd = sys_openat(AT_FDCWD, RESULT_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) {
        sys_write(fd, hdr, str_len(hdr));
        sys_write(fd, msg, str_len(msg));
        sys_close(fd);
    }
}

static int jiritsu_main(void) {
    u64 lo = 0;
    if (find_appfw_base(&lo) != 0) {
        write_log("ERR: appFw.so base not found\n");
        return -1;
    }

#if LEVEL == 18
    int mem_fd = sys_openat(AT_FDCWD, MEM_PATH, O_RDONLY, 0);
#else
    int mem_fd = sys_openat(AT_FDCWD, MEM_PATH, O_RDWR, 0);
#endif
    if (mem_fd < 0) {
        write_log("ERR: open /proc/self/mem failed\n");
        return -2;
    }

    /* Sanity check ELF magic at lo */
    u8 elf_hdr[16];
    if (pread_exact(mem_fd, lo, elf_hdr, 16) != 0 ||
        elf_hdr[0] != 0x7f || elf_hdr[1] != 'E' || elf_hdr[2] != 'L' || elf_hdr[3] != 'F') {
        sys_close(mem_fd);
        write_log("ERR: ELF magic mismatch\n");
        return -3;
    }

    u8 scratch[4096];

#if LEVEL == 18
    /* Read-only verification: every patch must match either orig or rep, consistently */
    int all_orig = 1;
    int all_rep = 1;
    for (int i = 0; i < SA_PATCH_COUNT; i++) {
        const sa_patch_t *p = &SA_PATCHES[i];
        u64 off = 0;
        while (off < p->len) {
            u64 chunk = p->len - off;
            if (chunk > sizeof(scratch)) chunk = sizeof(scratch);
            if (pread_exact(mem_fd, lo + p->va + off, scratch, chunk) != 0) {
                sys_close(mem_fd);
                write_log("ERR: A18 pread64 failed\n");
                return -4;
            }
            if (!mem_eq(scratch, p->orig + off, chunk)) all_orig = 0;
            if (!mem_eq(scratch, p->rep + off, chunk)) all_rep = 0;
            off += chunk;
        }
    }
    sys_close(mem_fd);
    if (!all_orig && !all_rep) {
        write_log("ERR: A18 unexpected bytes (neither stock nor shutter-angle)\n");
        return -5;
    }
    write_log(all_rep ? "OK: A18 readcheck PASSED (applied)\n" : "OK: A18 readcheck PASSED (stock)\n");
    return 0;

#elif LEVEL == 19
    /* Verify preconditions: all patches match orig (or already rep -> idempotent OK) */
    int already_applied = 1;
    for (int i = 0; i < SA_PATCH_COUNT; i++) {
        const sa_patch_t *p = &SA_PATCHES[i];
        u64 off = 0;
        while (off < p->len) {
            u64 chunk = p->len - off;
            if (chunk > sizeof(scratch)) chunk = sizeof(scratch);
            if (pread_exact(mem_fd, lo + p->va + off, scratch, chunk) != 0) {
                sys_close(mem_fd);
                write_log("ERR: A19 pread64 failed\n");
                return -4;
            }
            if (!mem_eq(scratch, p->rep + off, chunk)) already_applied = 0;
            if (!mem_eq(scratch, p->orig + off, chunk) && !mem_eq(scratch, p->rep + off, chunk)) {
                sys_close(mem_fd);
                write_log("ERR: A19 unexpected byte mismatch before apply\n");
                return -5;
            }
            off += chunk;
        }
    }
    if (already_applied) {
        sys_close(mem_fd);
        write_log("OK: A19 already applied\n");
        return 0;
    }

    /* Ordered apply: kind 0 (cave) -> kind 1 (data) -> kind 2 (text) */
    int applied[SA_PATCH_COUNT];
    for (int i = 0; i < SA_PATCH_COUNT; i++) applied[i] = 0;

    for (int kind = 0; kind <= 2; kind++) {
        for (int i = 0; i < SA_PATCH_COUNT; i++) {
            const sa_patch_t *p = &SA_PATCHES[i];
            if (p->kind != kind) continue;
            if (pwrite_exact(mem_fd, lo + p->va, p->rep, p->len) != 0) goto rollback19;
            if (kind != 1) ad_sync(lo + p->va, p->len);
            applied[i] = 1;
            /* Verify read-back */
            u64 off = 0;
            while (off < p->len) {
                u64 chunk = p->len - off;
                if (chunk > sizeof(scratch)) chunk = sizeof(scratch);
                if (pread_exact(mem_fd, lo + p->va + off, scratch, chunk) != 0 ||
                    !mem_eq(scratch, p->rep + off, chunk)) {
                    goto rollback19;
                }
                off += chunk;
            }
        }
    }
    sys_close(mem_fd);
    write_log("OK: A19 Shutter Angle applied (180 deg active)\n");
    return 0;

rollback19:
    for (int kind = 2; kind >= 0; kind--) {
        for (int i = SA_PATCH_COUNT - 1; i >= 0; i--) {
            const sa_patch_t *p = &SA_PATCHES[i];
            if (p->kind != kind || !applied[i]) continue;
            pwrite_exact(mem_fd, lo + p->va, p->orig, p->len);
            if (kind != 1) ad_sync(lo + p->va, p->len);
        }
    }
    sys_close(mem_fd);
    write_log("ERR: A19 write/verify failed, rolled back\n");
    return -6;

#else /* LEVEL == 20 */
    /* Pre-check & idempotency guard: cave/text must match orig or rep; skip if already 100% stock */
    int already_stock = 1;
    for (int i = 0; i < SA_PATCH_COUNT; i++) {
        const sa_patch_t *p = &SA_PATCHES[i];
        u64 off = 0;
        while (off < p->len) {
            u64 chunk = p->len - off;
            if (chunk > sizeof(scratch)) chunk = sizeof(scratch);
            if (pread_exact(mem_fd, lo + p->va + off, scratch, chunk) != 0) {
                sys_close(mem_fd);
                write_log("ERR: A20 pread64 precheck failed\n");
                return -4;
            }
            if (!mem_eq(scratch, p->orig + off, chunk)) already_stock = 0;
            /* Live RW state (kind == 1) may be mutated at runtime; cave/text must be known orig or rep */
            if (p->kind != 1 &&
                !mem_eq(scratch, p->orig + off, chunk) &&
                !mem_eq(scratch, p->rep + off, chunk)) {
                sys_close(mem_fd);
                write_log("ERR: A20 unexpected byte mismatch before putback\n");
                return -5;
            }
            off += chunk;
        }
    }
    if (already_stock) {
        sys_close(mem_fd);
        write_log("OK: A20 already stock\n");
        return 0;
    }

    /* Reverse ordered putback: kind 2 (text) -> kind 1 (data) -> kind 0 (cave) */
    for (int kind = 2; kind >= 0; kind--) {
        for (int i = SA_PATCH_COUNT - 1; i >= 0; i--) {
            const sa_patch_t *p = &SA_PATCHES[i];
            if (p->kind != kind) continue;
            if (pwrite_exact(mem_fd, lo + p->va, p->orig, p->len) != 0) {
                sys_close(mem_fd);
                write_log("ERR: A20 pwrite64 failed\n");
                return -6;
            }
            if (kind != 1) ad_sync(lo + p->va, p->len);
            u64 off = 0;
            while (off < p->len) {
                u64 chunk = p->len - off;
                if (chunk > sizeof(scratch)) chunk = sizeof(scratch);
                if (pread_exact(mem_fd, lo + p->va + off, scratch, chunk) != 0 ||
                    !mem_eq(scratch, p->orig + off, chunk)) {
                    sys_close(mem_fd);
                    write_log("ERR: A20 read-back verify failed\n");
                    return -7;
                }
                off += chunk;
            }
        }
    }
    sys_close(mem_fd);
    write_log("OK: A20 Shutter Angle putback complete (100% stock)\n");
    return 0;
#endif
}

__attribute__((constructor))
static void zv_shutter_ctor(void) {
    (void)jiritsu_main();
}

/* SPDX-License-Identifier: GPL-3.0-or-later */
/*
 * cineprobe_a6700.c: Freestanding read-only AArch64 Cinema Line unlock probe for ILCE-6700 2.00.
 *
 * Inspects live /usr/lib/appFw.so ELF segments, .dynsym cinema symbols,
 * string xrefs + referenced .bss/PT_LOAD[1] RAM windows, targeted code/data
 * windows, non-zero RW page hashes, and read-only coprocessor pages.
 *
 * Writes ONLY /tmp_wbshd/readcheck_result.txt on the camera RAM disk.
 * Performs ZERO writes to flash or camera memory.
 */

#define RESULT_PATH "/tmp_wbshd/readcheck_result.txt"
#define FILE_CAP   (64 * 1024)
#define MAPS_CAP   (384 * 1024)
#define TOTAL_CAP  (1536 * 1024)
#define CP_PAGE    4096U
#define MAX_VMAS   512
#define MAX_XREF_TARGETS 64
#define MAX_RAM_XREFS    128

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef unsigned long u64;
typedef long i64;
typedef int i32;

/* ------------------------------------------------------------------ per-body config */

struct id_file {
    const char *name;
    u8 sha256[32];
};

struct id_page {
    u32 address;
    u8 sha256[32];
};

struct cp_range {
    const char *name;
    u32 address;
    u32 pages;
};

struct target_win {
    const char *name;
    u64 va;
    u32 len;
};

#define PROBE_HEADER "a6700read cineprobe_v1 cineprobe for ILCE-6700 2.00; read-only\n"
#define FW_STR "2.00"
#define CP_LO 0xC0000U
#define CP_HI 0x10000000UL

static const struct id_file id_files[] = {
    { "/appFw.so",     { 0xe6,0x5f,0xd5,0x95,0x05,0x2b,0xe5,0xd0,0xe9,0x8c,0xe8,0x00,0x0d,0xfc,0xb9,0x4f,0x90,0xa2,0xf8,0x30,0x9d,0xe7,0x0e,0xf1,0x40,0x37,0x50,0x52,0x00,0x9b,0x0e,0xf3 } },
    { "/libmpr.so",    { 0x95,0x75,0x6a,0xe2,0x5a,0x7c,0xa0,0xfb,0xf2,0x26,0x91,0x8c,0xba,0x37,0x40,0x9e,0x0b,0x8c,0x61,0x9d,0x28,0xfb,0xa8,0xa1,0x1e,0x3c,0x73,0xc4,0x80,0x0e,0xb9,0x9d } },
    { "/libsencore.so",{ 0x62,0x24,0x17,0x44,0x56,0x5a,0xbf,0x87,0xa6,0x83,0xc9,0x4e,0xa8,0xe2,0x23,0x57,0xaa,0xf3,0xd5,0xb1,0x0a,0xde,0xcb,0x08,0x21,0xf0,0xa4,0x21,0x92,0x40,0x9b,0xa7 } },
    { "/libJiritsu.so",{ 0xf5,0x15,0xad,0xb3,0x0e,0x56,0x2b,0x98,0xb5,0xb4,0xdf,0xb4,0xf9,0x92,0x52,0x21,0xb7,0x8f,0x8a,0x2c,0xca,0xd1,0xe8,0xdf,0xba,0x62,0xa4,0x2d,0x41,0x57,0xdb,0x0e } },
};
static const struct id_page id_pages[] = {
    { 0x128000U, { 0x37,0x5f,0x20,0xa6,0x94,0xaa,0x58,0x07,0xa9,0xb4,0x2d,0xb9,0xcb,0x1c,0x42,0xcd,0x53,0x74,0x85,0x19,0x6c,0x28,0xa9,0x3f,0x96,0xc7,0xa2,0x88,0xc7,0xb3,0x0b,0x89 } },
    { 0x4ab000U, { 0xb1,0x7d,0x1d,0xfe,0xd6,0xb2,0x6f,0xf8,0xcc,0x9f,0x7b,0x51,0x0c,0x92,0x9a,0x47,0x29,0x0a,0xd5,0xed,0x33,0xa2,0x24,0x23,0xf7,0x1f,0xd7,0xd6,0x4a,0x97,0xf2,0x6e } },
    { 0x793000U, { 0xc2,0x64,0x29,0xd8,0xd3,0x2f,0xf0,0x68,0x6c,0x3c,0xce,0xb9,0x96,0x12,0x6d,0x0f,0xee,0xc6,0xb4,0x13,0x86,0x80,0x28,0x07,0xaf,0x56,0xeb,0xff,0xcc,0xd1,0xa7,0x0a } },
    { 0x970000U, { 0x59,0x18,0x62,0x5b,0x18,0xd8,0x65,0xdc,0xa4,0x4d,0x2b,0x52,0x34,0xad,0x20,0x88,0x0a,0x58,0x49,0xe2,0x94,0x2d,0xef,0x47,0xdf,0xe8,0xda,0x1b,0x6a,0x30,0x97,0x76 } },
};
static const struct cp_range cp_probe_ranges[] = {
    { "shadow",      0x0ff4000U, 2 },
    { "context",     0x117b000U, 4 },
    { "kprint_tail", 0x00f8000U, 8 },
};
static const struct target_win targeted_windows[] = {
    { "elf_hdr",            0x0000000UL, 64  },
    { "a6700_ptload0_tail", 0x4488e00UL, 192 },
    { "a6700_cineei_ro",    0x37da8a0UL, 128 },
    { "a6700_log_ro",       0x41b5160UL, 128 },
};

/* ------------------------------------------------------------------ syscalls (AArch64 Linux) */
#define NR_openat  56
#define NR_close   57
#define NR_read    63
#define NR_write   64
#define NR_pread64 67
#define NR_munmap  215
#define NR_mmap    222

#define AT_FDCWD      (-100)
#define F_RDONLY      0
#define F_RDONLY_SYNC (0 | 0x101000)
#define F_NEW         (1 | 0x40 | 0x80)

static i64 sc(i64 n, i64 a, i64 b, i64 c, i64 d, i64 e, i64 f)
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

static i64 sys_open(const char *p, int flags, int mode) { return sc(NR_openat, AT_FDCWD, (i64)p, flags, mode, 0, 0); }
static i64 sys_read(int fd, void *b, u64 n) { return sc(NR_read, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_pread64(int fd, void *b, u64 n, u64 off) { return sc(NR_pread64, fd, (i64)b, (i64)n, (i64)off, 0, 0); }
static i64 sys_write(int fd, const void *b, u64 n) { return sc(NR_write, fd, (i64)b, (i64)n, 0, 0, 0); }
static i64 sys_close(int fd) { return sc(NR_close, fd, 0, 0, 0, 0, 0); }
static i64 sys_mmap_ro(int fd, u64 len, u64 off)
{
    i64 r = sc(NR_mmap, 0, (i64)len, 1 /* PROT_READ */, 1 /* MAP_SHARED */, fd, (i64)off);
    return (r < 0 && r > -4096) ? -1 : r;
}
static i64 sys_munmap(void *p, u64 len) { return sc(NR_munmap, (i64)p, (i64)len, 0, 0, 0, 0); }

/* ------------------------------------------------------------------ output helpers */
static int out_fd = -1;
static u64 out_total;

static u64 slen(const char *s)
{
    u64 n = 0;
    while (s[n]) n++;
    return n;
}

static void put(const void *b, u64 n)
{
    if (out_fd < 0 || out_total >= TOTAL_CAP) return;
    if (n > TOTAL_CAP - out_total) n = TOTAL_CAP - out_total;
    const u8 *p = (const u8 *)b;
    while (n) {
        i64 w = sys_write(out_fd, p, n);
        if (w <= 0) { out_fd = -1; return; }
        p += w;
        n -= (u64)w;
        out_total += (u64)w;
    }
}

static void puts_(const char *s) { put(s, slen(s)); }

static void putnum(i64 v)
{
    char t[24];
    int i = 23;
    int neg = v < 0;
    u64 u = neg ? (u64)(-v) : (u64)v;
    t[i] = 0;
    do {
        t[--i] = (char)('0' + u % 10);
        u /= 10;
    } while (u);
    if (neg) t[--i] = '-';
    puts_(t + i);
}

static void puthex(const u8 *b, u64 n)
{
    static const char d[] = "0123456789abcdef";
    char line[128];
    u64 k = 0;
    for (u64 i = 0; i < n; i++) {
        line[k++] = d[b[i] >> 4];
        line[k++] = d[b[i] & 15];
        if (k == sizeof line) {
            put(line, k);
            k = 0;
        }
    }
    if (k) put(line, k);
}

static void putaddr(u64 v)
{
    u8 a[8];
    int k = 0;
    for (int i = 0; i < 8; i++) a[i] = (u8)(v >> (8 * (7 - i)));
    while (k < 7 && !a[k]) k++;
    puts_("0x");
    puthex(a + k, (u64)(8 - k));
}

static int same(const u8 *a, const u8 *b, u64 n)
{
    for (u64 i = 0; i < n; i++)
        if (a[i] != b[i]) return 0;
    return 1;
}

static char lower_ch(char c) { return (c >= 'A' && c <= 'Z') ? (char)(c + ('a' - 'A')) : c; }

static int str_contains_ci(const char *hay, const char *needle)
{
    u64 hlen = slen(hay), nlen = slen(needle);
    if (nlen == 0) return 1;
    if (hlen < nlen) return 0;
    for (u64 i = 0; i + nlen <= hlen; i++) {
        u64 j = 0;
        for (; j < nlen; j++)
            if (lower_ch(hay[i + j]) != lower_ch(needle[j])) break;
        if (j == nlen) return 1;
    }
    return 0;
}

static u16 rd_u16(const u8 *p) { return (u16)p[0] | ((u16)p[1] << 8); }
static u32 rd_u32(const u8 *p) { return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24); }
static u64 rd_u64(const u8 *p) { return (u64)rd_u32(p) | ((u64)rd_u32(p + 4) << 32); }

/* ------------------------------------------------------------------ SHA-256 */
struct sha {
    u32 h[8];
    u8 block[64];
    u64 len;
    u32 fill;
};
static const u32 K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
};
static u32 ror(u32 x, int n) { return (x >> n) | (x << (32 - n)); }
static void sha_block(struct sha *s, const u8 *p)
{
    u32 w[64], a, b, c, d, e, f, g, h;
    for (int i = 0; i < 16; i++)
        w[i] = (u32)p[4 * i] << 24 | (u32)p[4 * i + 1] << 16 | (u32)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (int i = 16; i < 64; i++)
        w[i] = w[i - 16] + (ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ (w[i - 15] >> 3)) + w[i - 7] +
               (ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ (w[i - 2] >> 10));
    a = s->h[0]; b = s->h[1]; c = s->h[2]; d = s->h[3];
    e = s->h[4]; f = s->h[5]; g = s->h[6]; h = s->h[7];
    for (int i = 0; i < 64; i++) {
        u32 t1 = h + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
        u32 t2 = (ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
        h = g; g = f; f = e; e = d + t1;
        d = c; c = b; b = a; a = t1 + t2;
    }
    s->h[0] += a; s->h[1] += b; s->h[2] += c; s->h[3] += d;
    s->h[4] += e; s->h[5] += f; s->h[6] += g; s->h[7] += h;
}
static void sha_init(struct sha *s)
{
    static const u32 iv[8] = {
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
        0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19
    };
    for (int i = 0; i < 8; i++) s->h[i] = iv[i];
    s->len = 0;
    s->fill = 0;
}
static void sha_add(struct sha *s, const u8 *p, u64 n)
{
    s->len += n;
    while (n) {
        s->block[s->fill++] = *p++;
        n--;
        if (s->fill == 64) {
            sha_block(s, s->block);
            s->fill = 0;
        }
    }
}
static void sha_end(struct sha *s, u8 out[32])
{
    u64 bits = s->len * 8;
    u8 pad = 0x80;
    sha_add(s, &pad, 1);
    pad = 0;
    while (s->fill != 56) sha_add(s, &pad, 1);
    for (int i = 7; i >= 0; i--) {
        u8 b = (u8)(bits >> (8 * i));
        sha_add(s, &b, 1);
    }
    for (int i = 0; i < 8; i++) {
        out[4 * i] = (u8)(s->h[i] >> 24);
        out[4 * i + 1] = (u8)(s->h[i] >> 16);
        out[4 * i + 2] = (u8)(s->h[i] >> 8);
        out[4 * i + 3] = (u8)s->h[i];
    }
}

/* ------------------------------------------------------------------ /proc/self/maps and VMA table */
static u8 iobuf[4096];
static char maps[MAPS_CAP];
static u64 maps_len;

static void copy_file(const char *path, u64 cap)
{
    puts_("== file "); puts_(path); puts_("\n");
    i64 fd = sys_open(path, F_RDONLY, 0);
    if (fd < 0) {
        puts_("!! open failed "); putnum(fd); puts_("\n");
        return;
    }
    u64 got = 0;
    for (;;) {
        u64 want = sizeof iobuf;
        if (want > cap - got) want = cap - got;
        if (!want) {
            puts_("\n!! truncated at "); putnum((i64)cap); puts_(" bytes\n");
            break;
        }
        i64 r = sys_read((int)fd, iobuf, want);
        if (r <= 0) break;
        put(iobuf, (u64)r);
        got += (u64)r;
    }
    sys_close((int)fd);
    puts_("\n== end "); putnum((i64)got); puts_(" bytes\n");
}

static u64 read_all(const char *path, char *dst, u64 cap)
{
    i64 fd = sys_open(path, F_RDONLY, 0);
    u64 got = 0;
    if (fd < 0) return 0;
    for (;;) {
        i64 r = sys_read((int)fd, dst + got, cap - 1 - got);
        if (r <= 0) break;
        got += (u64)r;
        if (got >= cap - 1) break;
    }
    sys_close((int)fd);
    dst[got] = 0;
    return got;
}

static u64 hexval(const char **p)
{
    u64 v = 0;
    for (;; (*p)++) {
        char c = **p;
        int d;
        if (c >= '0' && c <= '9') d = c - '0';
        else if (c >= 'a' && c <= 'f') d = c - 'a' + 10;
        else break;
        v = v << 4 | (u64)d;
    }
    return v;
}

static int ends_with(const char *s, u64 n, const char *suffix)
{
    u64 m = slen(suffix);
    if (n < m) return 0;
    return same((const u8 *)s + n - m, (const u8 *)suffix, m);
}

struct vma_entry {
    u64 lo;
    u64 hi;
    u64 foff;
    char perms[4];
    u32 name_off;
    u32 name_len;
};
static struct vma_entry vmas[MAX_VMAS];
static u32 n_vmas;

static void parse_vmas(void)
{
    n_vmas = 0;
    const char *p = maps, *end = maps + maps_len;
    while (p < end && n_vmas < MAX_VMAS) {
        const char *line = p, *q = p;
        while (p < end && *p != '\n') p++;
        u64 n = (u64)(p - line);
        if (p < end) p++;
        u64 lo = hexval(&q); if (*q != '-') continue; q++;
        u64 hi = hexval(&q); if (*q != ' ') continue; q++;
        if (q + 4 > line + n) continue;
        struct vma_entry *e = &vmas[n_vmas++];
        e->lo = lo;
        e->hi = hi;
        for (int k = 0; k < 4; k++) e->perms[k] = q[k];
        q += 5;
        e->foff = hexval(&q);
        const char *s = line + n;
        while (s > line && s[-1] != ' ') s--;
        if (s > line && s[0] != '[') {
            e->name_off = (u32)(s - maps);
            e->name_len = (u32)((line + n) - s);
        } else {
            e->name_off = 0;
            e->name_len = 0;
        }
    }
}

static u64 mapped_at(const char *name, u64 off, char *path, u64 pathcap)
{
    const char *p = maps, *end = maps + maps_len;
    u64 found = 0;
    while (p < end) {
        const char *line = p, *q = p;
        while (p < end && *p != '\n') p++;
        u64 n = (u64)(p - line);
        if (p < end) p++;
        if (!ends_with(line, n, name)) continue;
        u64 lo = hexval(&q); if (*q != '-') continue; q++;
        u64 hi = hexval(&q); if (*q != ' ') continue; q++;
        char r = q[0];
        q += 5;
        u64 fo = hexval(&q);
        if (path && !path[0]) {
            const char *s = line + n;
            while (s > line && s[-1] != ' ') s--;
            u64 k = 0;
            for (; s < line + n && k + 1 < pathcap; s++) path[k++] = *s;
            path[k] = 0;
        }
        if (!found && r == 'r' && off >= fo && off < fo + (hi - lo))
            found = lo + (off - fo);
    }
    return found;
}

static int pm_ro_fd = -1;
static int safe_read_va(u64 base, u64 rel_va, u8 *dst, u32 len)
{
    if (pm_ro_fd < 0 || !base || !len) return 0;
    u64 abs_lo = base + rel_va;
    u64 abs_hi = abs_lo + len;
    int covered = 0;
    for (u32 i = 0; i < n_vmas; i++) {
        if (vmas[i].lo <= abs_lo && abs_hi <= vmas[i].hi && vmas[i].perms[0] == 'r') {
            covered = 1;
            break;
        }
    }
    if (!covered) return 0;
    u64 done = 0;
    while (done < len) {
        i64 r = sys_pread64(pm_ro_fd, dst + done, len - done, abs_lo + done);
        if (r <= 0) return 0;
        done += (u64)r;
    }
    return 1;
}

/* ------------------------------------------------------------------ file identity */
static u64 appfw_base;
static char appfw_path[256];
static u32 identity_problems;

static int verify_file_identity(void)
{
    puts_("== identity: files\n");
    appfw_base = 0;
    appfw_path[0] = 0;
    int appfw_ok = 0;
    for (u64 i = 0; i < sizeof id_files / sizeof id_files[0]; i++) {
        char path[256];
        path[0] = 0;
        u64 at = mapped_at(id_files[i].name, 0, path, sizeof path);
        puts_("file "); puts_(id_files[i].name);
        if (!path[0] || !at) {
            puts_("  NOT MAPPED\n");
            identity_problems++;
            continue;
        }
        puts_(" path "); puts_(path); puts_(" mapped "); putaddr(at); puts_("\n");
        if (i == 0) {
            appfw_base = at;
            for (u64 k = 0; k < sizeof appfw_path; k++) {
                appfw_path[k] = path[k];
                if (!path[k]) break;
            }
        }
        i64 fd = sys_open(path, F_RDONLY, 0);
        if (fd < 0) {
            puts_("!! open failed "); putnum(fd); puts_("\n");
            identity_problems++;
            continue;
        }
        struct sha s;
        u8 dg[32];
        u64 total = 0;
        sha_init(&s);
        for (;;) {
            i64 r = sys_read((int)fd, iobuf, sizeof iobuf);
            if (r <= 0) break;
            sha_add(&s, iobuf, (u64)r);
            total += (u64)r;
        }
        sys_close((int)fd);
        sha_end(&s, dg);
        int ok = same(dg, id_files[i].sha256, 32);
        puts_("  bytes "); putnum((i64)total); puts_(" sha256 "); puthex(dg, 32);
        puts_(ok ? "  SAME as the " FW_STR " update\n" : "  DIFFERS from the " FW_STR " update\n");
        if (!ok) identity_problems++;
        else if (i == 0) appfw_ok = 1;
    }
    return appfw_ok;
}

/* ------------------------------------------------------------------ ELF segments */
static u64 p0_vaddr, p0_filesz, p0_memsz;
static u64 p1_vaddr, p1_filesz, p1_memsz;
static u64 elf_shoff;
static u16 elf_shentsize, elf_shnum;

static int inspect_elf_segments(void)
{
    u8 eh[64];
    puts_("== cineprobe: elf_segments\n");
    if (!safe_read_va(appfw_base, 0, eh, 64)) {
        puts_("!! failed to read appFw.so ELF header\n");
        identity_problems++;
        return 0;
    }
    if (eh[0] != 0x7f || eh[1] != 'E' || eh[2] != 'L' || eh[3] != 'F' || eh[4] != 2 || rd_u16(eh + 18) != 183) {
        puts_("!! appFw.so is not ELF64 AArch64\n");
        identity_problems++;
        return 0;
    }
    u64 e_phoff = rd_u64(eh + 32);
    elf_shoff = rd_u64(eh + 40);
    u16 e_phentsize = rd_u16(eh + 54);
    u16 e_phnum = rd_u16(eh + 56);
    elf_shentsize = rd_u16(eh + 58);
    elf_shnum = rd_u16(eh + 60);

    puts_("appfw_base "); putaddr(appfw_base);
    puts_(" e_phnum "); putnum(e_phnum);
    puts_(" e_shnum "); putnum(elf_shnum); puts_("\n");

    p0_vaddr = p0_filesz = p0_memsz = 0;
    p1_vaddr = p1_filesz = p1_memsz = 0;
    int load_idx = 0;
    for (u16 i = 0; i < e_phnum && i < 32; i++) {
        u8 ph[56];
        if (e_phentsize < 56 || !safe_read_va(appfw_base, e_phoff + (u64)i * e_phentsize, ph, 56)) break;
        u32 p_type = rd_u32(ph);
        u32 p_flags = rd_u32(ph + 4);
        u64 p_off = rd_u64(ph + 8);
        u64 p_va = rd_u64(ph + 16);
        u64 p_fsz = rd_u64(ph + 32);
        u64 p_msz = rd_u64(ph + 40);
        if (p_type == 1 || p_type == 2) {
            puts_("phdr idx "); putnum(i);
            puts_(" type "); putnum(p_type);
            puts_(" flags "); putaddr(p_flags);
            puts_(" off "); putaddr(p_off);
            puts_(" va "); putaddr(p_va);
            puts_(" filesz "); putaddr(p_fsz);
            puts_(" memsz "); putaddr(p_msz); puts_("\n");
        }
        if (p_type == 1) {
            if (load_idx == 0) { p0_vaddr = p_va; p0_filesz = p_fsz; p0_memsz = p_msz; }
            else if (load_idx == 1) { p1_vaddr = p_va; p1_filesz = p_fsz; p1_memsz = p_msz; }
            load_idx++;
        }
    }

    u64 span_hi = appfw_base + (p1_vaddr + p1_memsz + 0x200000UL);
    for (u32 i = 0; i < n_vmas; i++) {
        const struct vma_entry *v = &vmas[i];
        if (v->hi <= appfw_base || v->lo >= span_hi) continue;
        puts_("vma "); putaddr(v->lo - appfw_base);
        puts_("-"); putaddr(v->hi - appfw_base);
        puts_(" ");
        put(v->perms, 4);
        puts_(" foff "); putaddr(v->foff);
        puts_(" ");
        if (v->name_len) put(maps + v->name_off, v->name_len);
        else puts_("[anon]");
        puts_("\n");
    }
    return p0_filesz > 0;
}

/* ------------------------------------------------------------------ .dynsym matching */
static const char *const sym_needles[] = {
    "shutter", "angle", "cine_ei", "cineei", "base_iso", "baseiso", "iso_ei",
    "exposure_index", "log_shoot", "select_lut", "embed_lut", "flexible_iso",
    "flicker", "frame_rate", "framerate", "feature_manager", "product_model",
    "product_concept", "haita", "system_mode", "process_input_event",
};

static int match_sym_keywords(const char *name)
{
    for (u64 i = 0; i < sizeof sym_needles / sizeof sym_needles[0]; i++)
        if (str_contains_ci(name, sym_needles[i])) return 1;
    return 0;
}

static void inspect_dynsym(void)
{
    puts_("== cineprobe: dynsym_matches\n");
    i64 fd = sys_open(appfw_path, F_RDONLY, 0);
    if (fd < 0) {
        puts_("!! open appFw.so for dynsym failed "); putnum(fd); puts_("\n");
        return;
    }
    u64 dyn_off = 0, dyn_sz = 0, str_off = 0, str_sz = 0;
    u32 dyn_link = 0;
    for (u16 i = 0; i < elf_shnum && i < 256; i++) {
        u8 sh[64];
        if (elf_shentsize < 64 || sys_pread64((int)fd, sh, 64, elf_shoff + (u64)i * elf_shentsize) != 64) break;
        if (rd_u32(sh + 4) == 11 /* SHT_DYNSYM */) {
            dyn_off = rd_u64(sh + 24);
            dyn_sz = rd_u64(sh + 32);
            dyn_link = rd_u32(sh + 40);
            break;
        }
    }
    if (!dyn_off || !dyn_sz || dyn_link >= elf_shnum) {
        puts_("!! SHT_DYNSYM not found\n");
        sys_close((int)fd);
        return;
    }
    {
        u8 sh[64];
        if (sys_pread64((int)fd, sh, 64, elf_shoff + (u64)dyn_link * elf_shentsize) == 64) {
            str_off = rd_u64(sh + 24);
            str_sz = rd_u64(sh + 32);
        }
    }
    if (!str_off || !str_sz) {
        puts_("!! .dynstr not found\n");
        sys_close((int)fd);
        return;
    }

    static char str_cache[16384];
    u64 cache_off = (u64)-1, cache_len = 0;
    u32 total_syms = (u32)(dyn_sz / 24);
    u32 matched = 0, code_dumped = 0, sym_idx = 0;

    while (sym_idx < total_syms && matched < 450) {
        u32 batch = total_syms - sym_idx;
        if (batch > (u32)(sizeof iobuf / 24)) batch = (u32)(sizeof iobuf / 24);
        u64 bytes = (u64)batch * 24;
        if (sys_pread64((int)fd, iobuf, bytes, dyn_off + (u64)sym_idx * 24) != (i64)bytes) break;

        for (u32 b = 0; b < batch && matched < 450; b++) {
            const u8 *ent = iobuf + (u64)b * 24;
            u32 st_name = rd_u32(ent);
            u8 st_info = ent[4];
            u16 st_shndx = rd_u16(ent + 6);
            u64 st_val = rd_u64(ent + 8);
            u64 st_sz = rd_u64(ent + 16);
            if (!st_name || (u64)st_name >= str_sz) continue;

            if (cache_off == (u64)-1 || (u64)st_name < cache_off || (u64)st_name + 256 > cache_off + cache_len) {
                u64 new_off = (u64)st_name;
                u64 want = str_sz - new_off;
                if (want > sizeof str_cache) want = sizeof str_cache;
                i64 rd = sys_pread64((int)fd, str_cache, want, str_off + new_off);
                if (rd <= 0) continue;
                cache_off = new_off;
                cache_len = (u64)rd;
            }
            u64 rel = (u64)st_name - cache_off;
            char name[256];
            u64 k = 0;
            while (k + 1 < sizeof name && rel + k < cache_len && str_cache[rel + k]) {
                name[k] = str_cache[rel + k];
                k++;
            }
            name[k] = 0;
            if (!name[0] || !match_sym_keywords(name)) continue;

            matched++;
            puts_("sym "); putaddr(st_val);
            puts_(" "); putnum((i64)st_sz);
            puts_(" "); putaddr(st_info);
            puts_(" "); putnum(st_shndx);
            puts_(" "); puts_(name); puts_("\n");

            if ((st_info & 0xfU) == 2U && st_shndx != 0 && st_val >= 0x1000UL && st_val + 64 <= p0_filesz && code_dumped < 100) {
                u8 cbuf[64];
                if (safe_read_va(appfw_base, st_val, cbuf, 64)) {
                    puts_("sym_code "); putaddr(st_val); puts_(" "); puthex(cbuf, 64); puts_("\n");
                    code_dumped++;
                }
            }
        }
        sym_idx += batch;
    }
    puts_("dynsym_total "); putnum(total_syms);
    puts_(" matched "); putnum(matched);
    puts_(" code_dumped "); putnum(code_dumped); puts_("\n");
    sys_close((int)fd);
}

/* ------------------------------------------------------------------ rodata strings & ADRP xrefs */
static const char *const ro_tokens[] = {
    "ShutterAngle", "SHUTTER_ANGLE", "CINE_EI", "CineEI", "BASE_ISO", "BaseISO",
    "FLEXIBLE_ISO", "SELECT_LUT", "EMBED_LUT", "LOG_SHOOTING", "ONE_MOUNT", "Haita", "ProductConcept",
};

static u8 scanbuf[16384 + 64];
static u64 xref_targets[MAX_XREF_TARGETS];
static u32 n_xref_targets;
static u64 ram_xrefs[MAX_RAM_XREFS];
static u32 n_ram_xrefs;
static u64 page_bloom[16];

static void add_xref_target(u64 va)
{
    for (u32 i = 0; i < n_xref_targets; i++)
        if (xref_targets[i] == va) return;
    if (n_xref_targets >= MAX_XREF_TARGETS) return;
    xref_targets[n_xref_targets++] = va;
    u64 pg = va >> 12;
    u32 bit = (u32)(pg & 1023U);
    page_bloom[bit >> 6] |= 1UL << (bit & 63U);
}

static int page_maybe_hit(u64 page_va)
{
    u64 pg = page_va >> 12;
    u32 bit = (u32)(pg & 1023U);
    return (page_bloom[bit >> 6] >> (bit & 63U)) & 1U;
}

static void record_ram_xref(u64 ram_va, u64 from_pc)
{
    if (!p1_vaddr || ram_va < p1_vaddr || ram_va >= p1_vaddr + p1_memsz) return;
    for (u32 i = 0; i < n_ram_xrefs; i++)
        if (ram_xrefs[i] == ram_va) return;
    if (n_ram_xrefs >= MAX_RAM_XREFS) return;
    ram_xrefs[n_ram_xrefs++] = ram_va;

    u8 rbuf[64];
    u64 aligned = ram_va & ~0xfUL;
    if (safe_read_va(appfw_base, aligned, rbuf, 64)) {
        puts_("xref_ram va="); putaddr(ram_va);
        puts_(" from_pc="); putaddr(from_pc);
        puts_(" win_va="); putaddr(aligned);
        puts_(" hex="); puthex(rbuf, 64); puts_("\n");
    } else {
        puts_("xref_ram va="); putaddr(ram_va);
        puts_(" from_pc="); putaddr(from_pc);
        puts_(" UNMAPPED\n");
    }
}

static int decode_adrp(u32 insn, u64 pc, u32 *rd_out, u64 *page_out)
{
    if ((insn & 0x9f000000U) != 0x90000000U) return 0;
    u32 rd = insn & 31U;
    if (rd == 31U) return 0;
    u32 immlo = (insn >> 29) & 3U;
    u32 immhi = (insn >> 5) & 0x7ffffU;
    u32 imm21 = (immhi << 2) | immlo;
    i32 s_imm = (i32)(imm21 << 11) >> 11;
    *rd_out = rd;
    *page_out = (pc & ~0xfffUL) + (u64)((i64)s_imm << 12);
    return 1;
}

static int decode_page_off_pair(u32 i2, u32 expected_rn, u64 page_va, u64 *ea_out)
{
    if ((i2 & 0xffc00000U) == 0x91000000U) {
        u32 rn = (i2 >> 5) & 31U;
        if (rn == expected_rn) {
            *ea_out = page_va + ((i2 >> 10) & 0xfffU);
            return 1;
        }
    } else if ((i2 & 0x3f000000U) == 0x39000000U) {
        u32 rn = (i2 >> 5) & 31U;
        if (rn == expected_rn) {
            u32 sz = (i2 >> 30) & 3U;
            u64 imm12 = (i2 >> 10) & 0xfffU;
            *ea_out = page_va + (imm12 << sz);
            return 1;
        }
    }
    return 0;
}

static void scan_rodata_and_xrefs(void)
{
    puts_("== cineprobe: rodata_strings_and_xrefs\n");
    n_xref_targets = 0;
    n_ram_xrefs = 0;
    for (int i = 0; i < 16; i++) page_bloom[i] = 0;

    const u64 chunk = 16384, overlap = 64;
    u64 off = 0;
    while (off < p0_filesz && n_xref_targets < 48) {
        u64 rlen = p0_filesz - off;
        if (rlen > chunk + overlap) rlen = chunk + overlap;
        if (rlen < 16) break;
        if (!safe_read_va(appfw_base, off, scanbuf, (u32)rlen)) break;

        u64 limit = (rlen > chunk) ? chunk : rlen;
        for (u64 i = 0; i < limit && n_xref_targets < 48; i++) {
            for (u64 t = 0; t < sizeof ro_tokens / sizeof ro_tokens[0]; t++) {
                const char *tok = ro_tokens[t];
                u64 tlen = slen(tok);
                if (i + tlen > rlen) continue;
                if (!same(scanbuf + i, (const u8 *)tok, tlen)) continue;
                u64 start = i, back = 0;
                while (start > 0 && back < 64 && scanbuf[start - 1] >= 0x20 && scanbuf[start - 1] < 0x7f) {
                    start--;
                    back++;
                }
                u64 str_va = off + start;
                if (start > 0 && scanbuf[start - 1] == 0) {
                    char preview[96];
                    u64 pk = 0;
                    while (pk + 1 < sizeof preview && start + pk < rlen && scanbuf[start + pk] >= 0x20 && scanbuf[start + pk] < 0x7f) {
                        preview[pk] = (char)scanbuf[start + pk];
                        pk++;
                    }
                    preview[pk] = 0;
                    if (start + pk < rlen && scanbuf[start + pk] == 0) {
                        add_xref_target(str_va);
                        puts_("str "); putaddr(str_va); puts_(" "); puts_(preview); puts_("\n");
                    }
                }
                i += tlen - 1;
                break;
            }
        }
        off += chunk;
    }

    puts_("xref_targets "); putnum(n_xref_targets); puts_("\n");
    if (!n_xref_targets) return;

    u32 xref_hits = 0;
    u64 pc_off = 0;
    while (pc_off + 20 <= p0_filesz && xref_hits < 200) {
        u64 rlen = p0_filesz - pc_off;
        if (rlen > chunk + 16) rlen = chunk + 16;
        if (rlen < 20) break;
        if (!safe_read_va(appfw_base, pc_off, scanbuf, (u32)rlen)) break;

        u64 limit = (rlen > chunk) ? chunk : (rlen - 16);
        for (u64 i = 0; i < limit && xref_hits < 200; i += 4) {
            u32 insn = rd_u32(scanbuf + i);
            u32 rd = 0;
            u64 page_va = 0, pc = pc_off + i;
            if (!decode_adrp(insn, pc, &rd, &page_va)) continue;
            if (!page_maybe_hit(page_va)) continue;

            for (u32 k = 1; k <= 4 && i + (u64)k * 4 + 4 <= rlen; k++) {
                u32 i2 = rd_u32(scanbuf + i + (u64)k * 4);
                u64 ea = 0;
                if (!decode_page_off_pair(i2, rd, page_va, &ea)) continue;
                int matched = 0;
                for (u32 t = 0; t < n_xref_targets; t++)
                    if (xref_targets[t] == ea) { matched = 1; break; }
                if (!matched) continue;

                xref_hits++;
                u64 win_va = (pc >= 32) ? (pc - 32) : 0;
                u8 wbuf[96];
                if (safe_read_va(appfw_base, win_va, wbuf, 96)) {
                    puts_("xref target="); putaddr(ea);
                    puts_(" pc="); putaddr(pc);
                    puts_(" win_va="); putaddr(win_va);
                    puts_(" hex="); puthex(wbuf, 96); puts_("\n");
                    for (u32 wi = 0; wi + 20 <= 96; wi += 4) {
                        u32 wrd = 0;
                        u64 wpage = 0, wpc = win_va + wi;
                        if (!decode_adrp(rd_u32(wbuf + wi), wpc, &wrd, &wpage)) continue;
                        for (u32 wk = 1; wk <= 4 && wi + wk * 4 + 4 <= 96; wk++) {
                            u64 wea = 0;
                            if (decode_page_off_pair(rd_u32(wbuf + wi + wk * 4), wrd, wpage, &wea)) {
                                record_ram_xref(wea, wpc);
                                break;
                            }
                        }
                    }
                }
                break;
            }
        }
        pc_off += chunk;
    }
    puts_("xref_hits "); putnum(xref_hits); puts_(" ram_xrefs "); putnum(n_ram_xrefs); puts_("\n");
}

/* ------------------------------------------------------------------ targeted windows & RW hashes */
static void inspect_targeted_windows(void)
{
    puts_("== cineprobe: targeted_windows\n");
    static u8 wbuf[1024];
    for (u64 i = 0; i < sizeof targeted_windows / sizeof targeted_windows[0]; i++) {
        const struct target_win *w = &targeted_windows[i];
        u32 rlen = w->len;
        if (rlen > sizeof wbuf) rlen = sizeof wbuf;
        puts_("win "); puts_(w->name);
        puts_(" "); putaddr(w->va);
        puts_(" len "); putnum(rlen);
        if (safe_read_va(appfw_base, w->va, wbuf, rlen)) {
            puts_(" hex "); puthex(wbuf, rlen); puts_("\n");
        } else {
            puts_(" UNMAPPED\n");
        }
    }
}

static void inspect_rw_page_hashes(void)
{
    puts_("== cineprobe: rw_page_hashes\n");
    if (!p1_memsz) {
        puts_("rwpages 0\n");
        return;
    }
    static u8 pbuf[4096];
    u64 start = p1_vaddr & ~0xfffUL;
    u64 end = (p1_vaddr + p1_memsz + 0xfffUL) & ~0xfffUL;
    u32 emitted = 0;
    for (u64 rel = start; rel < end && emitted < 4096; rel += 4096) {
        if (!safe_read_va(appfw_base, rel, pbuf, 4096)) continue;
        int nonzero = 0;
        for (u32 k = 0; k < 4096; k += 8) {
            if (rd_u64(pbuf + k) != 0) { nonzero = 1; break; }
        }
        if (!nonzero) continue;
        struct sha s;
        u8 dg[32];
        sha_init(&s);
        sha_add(&s, pbuf, 4096);
        sha_end(&s, dg);
        puts_("rwpage "); putaddr(rel);
        puts_(" "); puthex(dg, 32); puts_("\n");
        emitted++;
    }
    puts_("rwpages "); putnum(emitted); puts_("\n");
}

/* ------------------------------------------------------------------ coprocessor probes */
extern u64 cam_dmm_alloc(u32 size, u32 *handle) __asm__("_Z9dmm_allocjPj");
extern u64 cam_dmm_free(u32 handle) __asm__("_Z8dmm_freej");
extern u32 sen_dma_transfer(u32 dir, u64 src, u64 dst, u32 size);

static const u8 *cp_buf;
static u64 cp_phys;
static int cp_ok;

static int cp_page(u32 page)
{
    if (!cp_ok) return 0;
    if ((page & 0xfffU) || page < CP_LO || page >= CP_HI) {
        puts_("!! coprocessor address out of range "); putaddr(page); puts_("\n");
        return 0;
    }
    u32 r = sen_dma_transfer(0, page, cp_phys, CP_PAGE);
    if (r) {
        puts_("!! transfer failed "); putnum(r); puts_(" at "); putaddr(page); puts_("\n");
        cp_ok = 0;
        return 0;
    }
    return 1;
}

static void inspect_coprocessor(void)
{
    u32 handle = 0;
    puts_("== coprocessor memory, read-only\n");
    cp_phys = cam_dmm_alloc(CP_PAGE, &handle);
    if (!cp_phys) {
        puts_("!! buffer allocation failed\n");
        identity_problems++;
        return;
    }
    if ((cp_phys & 0x3fUL) || cp_phys < 0x400000000UL || cp_phys + CP_PAGE > 0x500000000UL) {
        puts_("!! buffer address not usable "); putaddr(cp_phys); puts_("\n");
        cam_dmm_free(handle);
        identity_problems++;
        return;
    }
    i64 fd = sys_open("/dev/mem", F_RDONLY_SYNC, 0);
    if (fd < 0) {
        puts_("!! /dev/mem open failed "); putnum(fd); puts_("\n");
        cam_dmm_free(handle);
        identity_problems++;
        return;
    }
    u64 lead = cp_phys & 0xfffUL;
    u64 maplen = (lead + CP_PAGE + 0xfffUL) & ~0xfffUL;
    i64 m = sys_mmap_ro((int)fd, maplen, cp_phys - lead);
    if (m == -1) {
        puts_("!! mmap of coprocessor buffer failed\n");
        sys_close((int)fd);
        cam_dmm_free(handle);
        identity_problems++;
        return;
    }
    cp_buf = (const u8 *)m + lead;
    cp_ok = 1;

    puts_("== identity: coprocessor code pages\n");
    for (u64 i = 0; i < sizeof id_pages / sizeof id_pages[0] && cp_ok; i++) {
        puts_("page "); putaddr(id_pages[i].address);
        if (!cp_page(id_pages[i].address)) { identity_problems++; break; }
        struct sha s;
        u8 dg[32];
        sha_init(&s);
        sha_add(&s, cp_buf, CP_PAGE);
        sha_end(&s, dg);
        int ok = same(dg, id_pages[i].sha256, 32);
        puts_(" sha256 "); puthex(dg, 32);
        puts_(ok ? "  SAME as the " FW_STR " update\n" : "  DIFFERS from the " FW_STR " update\n");
        if (!ok) identity_problems++;
    }

    puts_("== cineprobe: coprocessor_state\n");
    for (u64 i = 0; i < sizeof cp_probe_ranges / sizeof cp_probe_ranges[0] && cp_ok; i++) {
        for (u32 p = 0; p < cp_probe_ranges[i].pages && cp_ok; p++) {
            u32 addr = cp_probe_ranges[i].address + p * CP_PAGE;
            if (!cp_page(addr)) { identity_problems++; break; }
            puts_("cppage "); puts_(cp_probe_ranges[i].name);
            puts_(" "); putaddr(addr);
            puts_(" "); puthex(cp_buf, CP_PAGE); puts_("\n");
        }
    }

    sys_munmap((void *)m, maplen);
    sys_close((int)fd);
    cam_dmm_free(handle);
}

/* ------------------------------------------------------------------ entrypoint */
static void run(void)
{
    i64 fd = sys_open(RESULT_PATH, F_NEW, 0600);
    if (fd < 0) return;
    out_fd = (int)fd;
    identity_problems = 0;

    puts_(PROBE_HEADER);
    copy_file("/proc/version", FILE_CAP);
    copy_file("/proc/cmdline", FILE_CAP);
    maps_len = read_all("/proc/self/maps", maps, sizeof maps);
    puts_("== file /proc/self/maps\n");
    put(maps, maps_len);
    puts_("\n== end "); putnum((i64)maps_len); puts_(" bytes\n");

    parse_vmas();
    pm_ro_fd = (int)sys_open("/proc/self/mem", F_RDONLY, 0);
    if (pm_ro_fd < 0) {
        puts_("!! /proc/self/mem open failed "); putnum(pm_ro_fd); puts_("\n");
        identity_problems++;
    }

    int appfw_ok = verify_file_identity();
    if (!appfw_ok || pm_ro_fd < 0) {
        puts_("!! /appFw.so identity failed; skipping appFw inspection\n");
    } else if (inspect_elf_segments()) {
        inspect_dynsym();
        scan_rodata_and_xrefs();
        inspect_targeted_windows();
        inspect_rw_page_hashes();
    }

    if (pm_ro_fd >= 0) {
        sys_close(pm_ro_fd);
        pm_ro_fd = -1;
    }

    inspect_coprocessor();

    puts_("== summary\nidentity_problems: "); putnum(identity_problems); puts_("\n");
    puts_(identity_problems == 0 ? "VERDICT CINEPROBE COMPLETE (read-only)\n" : "VERDICT NOT READY\n");
    puts_("== done\n");

    sys_close((int)fd);
    out_fd = -1;
}

__attribute__((constructor)) static void cineprobe_ctor(void) { run(); }

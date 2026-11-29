#include "wildcard_loader.h"

/*
 * Cross-Body Read-Only Wildcard Live Probe (FX3 7.02 / a7S III 5.01).
 * Strictly read-only on target libraries and memory: zero writes to target RAM,
 * zero pwrite64 syscalls, zero flash accesses.
 */

#if defined(WC_BODY_FX3)
#define WC_PROBE_BANNER         "FX3_WILDCARD_PROBE_RO_V1\n"
#define WC_PROBE_LOG_PATH       "/tmp/jiritsu/fx3_wc_probe.txt"
#define WC_SLOT_FREE_KEY        " SLOT12_FREE="
#define WC_LIBJIT_PLT_DLOPEN    FX3_LIBJIT_PLT_DLOPEN
#define WC_LIBJIT_PLT_DLCLOSE   FX3_LIBJIT_PLT_DLCLOSE
#define WC_GUARD_PLT_DLOPEN     FX3_GUARD_PLT_DLOPEN
#define WC_GUARD_PLT_DLCLOSE    FX3_GUARD_PLT_DLCLOSE
#define WC_GOT_MENU_TABLE       FX3_GOT_MENU_TABLE
#define WC_MENU_TABLE_OFF       FX3_MENU_TABLE_OFF
#define WC_CUSTOM_GROUP_OFF     FX3_CUSTOM_GROUP_OFF
#define WC_CUSTOM_FREE_SLOT_OFF FX3_CUSTOM_FREE_SLOT_OFF
#define WC_GOT_PAGE_TABLE       FX3_GOT_PAGE_TABLE
#define WC_PAGE_ENTRY_SIZE      FX3_PAGE_ENTRY_SIZE
#define WC_GOT_SET_STRING_CSTR  FX3_GOT_SET_STRING_CSTR
#define WC_GOT_SET_STRING_RID   FX3_GOT_SET_STRING_RID
#define WC_GOT_NONSETTING_TREE  FX3_GOT_NONSETTING_TREE
#define WC_VISIBILITY_OK_OFF    FX3_VISIBILITY_OK_OFF
#elif defined(WC_BODY_A7S3)
#define WC_PROBE_BANNER         "A7S3_WILDCARD_PROBE_RO_V1\n"
#define WC_PROBE_LOG_PATH       "/tmp/jiritsu/s3_wc_probe.txt"
#define WC_SLOT_FREE_KEY        " SLOT18_FREE="
#define WC_LIBJIT_PLT_DLOPEN    A7S3_LIBJIT_PLT_DLOPEN
#define WC_LIBJIT_PLT_DLCLOSE   A7S3_LIBJIT_PLT_DLCLOSE
#define WC_GUARD_PLT_DLOPEN     A7S3_GUARD_PLT_DLOPEN
#define WC_GUARD_PLT_DLCLOSE    A7S3_GUARD_PLT_DLCLOSE
#define WC_GOT_MENU_TABLE       A7S3_GOT_MENU_TABLE
#define WC_MENU_TABLE_OFF       A7S3_MENU_TABLE_OFF
#define WC_CUSTOM_GROUP_OFF     A7S3_CUSTOM_GROUP_OFF
#define WC_CUSTOM_FREE_SLOT_OFF A7S3_CUSTOM_FREE_SLOT_OFF
#define WC_GOT_PAGE_TABLE       A7S3_GOT_PAGE_TABLE
#define WC_PAGE_ENTRY_SIZE      A7S3_PAGE_ENTRY_SIZE
#define WC_GOT_SET_STRING_CSTR  A7S3_GOT_SET_STRING_CSTR
#define WC_GOT_SET_STRING_RID   A7S3_GOT_SET_STRING_RID
#define WC_GOT_NONSETTING_TREE  A7S3_GOT_NONSETTING_TREE
#define WC_VISIBILITY_OK_OFF    A7S3_VISIBILITY_OK_OFF
#else
#error "Define WC_BODY_FX3 or WC_BODY_A7S3"
#endif

static char g_maps[32768];
static char g_out[2048];
static u64  g_olen;

static void flush_probe(void) {
    i64 fd = wc_openat(WC_PROBE_LOG_PATH,
                       WC_O_WRONLY | WC_O_CREAT | WC_O_TRUNC, 0644);
    if (fd >= 0) {
        (void)wc_write(fd, g_out, g_olen);
        wc_close(fd);
    }
}

__attribute__((visibility("hidden"))) void _init(void) {
    g_olen = 0;
    g_out[0] = 0;
    wc_read_text_file("/proc/self/maps", g_maps, sizeof(g_maps));

    u64 appfw = wc_find_map_entry(g_maps, 0, "/appFw.so", 0, 0, 0, 0, 0);
    u64 libjit = wc_find_map_entry(g_maps, 0, "/libJiritsu.so", 0, 0, 0, 0, 0);

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_PROBE_BANNER);
    if (!appfw || !libjit) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_MAPS_MISSING\n");
        flush_probe();
        return;
    }

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "APPFW_BASE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, appfw);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " LIBJIT_BASE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, libjit);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\n");

    int plt_ok = wc_memeq((const u8 *)(libjit + WC_LIBJIT_PLT_DLOPEN), WC_GUARD_PLT_DLOPEN, 16) &&
                 wc_memeq((const u8 *)(libjit + WC_LIBJIT_PLT_DLCLOSE), WC_GUARD_PLT_DLCLOSE, 16);
    int vis_ok = wc_memeq((const u8 *)(appfw + WC_VISIBILITY_OK_OFF), ZV_GUARD_FN_ALWAYS_1, 8);
    u64 got_menu = *(volatile u64 *)(appfw + WC_GOT_MENU_TABLE);
    u64 got_page = *(volatile u64 *)(appfw + WC_GOT_PAGE_TABLE);
    u64 got_cstr = *(volatile u64 *)(appfw + WC_GOT_SET_STRING_CSTR);
    u64 got_rid  = *(volatile u64 *)(appfw + WC_GOT_SET_STRING_RID);
    u64 got_tree = *(volatile u64 *)(appfw + WC_GOT_NONSETTING_TREE);

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "PLT_OK=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, (u64)plt_ok);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " VIS_OK=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, (u64)vis_ok);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " PAGE_STRIDE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, WC_PAGE_ENTRY_SIZE);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " GOT_MENU=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, got_menu);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " GOT_PAGE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, got_page);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\nGOT_CSTR=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, got_cstr);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " GOT_RID=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, got_rid);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " GOT_TREE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, got_tree);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\n");

    u64 cgrp = appfw + WC_MENU_TABLE_OFF + WC_CUSTOM_GROUP_OFF;
    u32 gid = *(volatile u32 *)(cgrp);
    u32 rid = *(volatile u32 *)(cgrp + 4);
    u32 cnt = *(volatile u32 *)(cgrp + 8);
    u64 slot_q0 = *(volatile u64 *)(appfw + WC_MENU_TABLE_OFF + WC_CUSTOM_FREE_SLOT_OFF);
    u64 slot_q1 = *(volatile u64 *)(appfw + WC_MENU_TABLE_OFF + WC_CUSTOM_FREE_SLOT_OFF + 8);
    u64 slot_q2 = *(volatile u64 *)(appfw + WC_MENU_TABLE_OFF + WC_CUSTOM_FREE_SLOT_OFF + 16);

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "CUSTOM_GID=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, gid);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " CUSTOM_RID=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, rid);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " CUSTOM_CNT=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, cnt);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_SLOT_FREE_KEY);
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, (u64)((slot_q0 == 0 && slot_q1 == 0 && slot_q2 == 0) ? 1 : 0));
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\nRESULT=PROBE_OK\n");
    flush_probe();
}

__attribute__((visibility("default"))) int JNI_OnLoad(void *vm, void *reserved) {
    (void)vm;
    (void)reserved;
    return 0x00010006;
}

#include "wildcard_loader.h"

/*
 * ZV-E1 2.02 Read-Only Wildcard & Pro-Feature Live Probe (libJit_zv_Zprobe.so).
 * Strictly read-only on target libraries and memory: zero writes to target RAM,
 * zero pwrite64 syscalls, zero flash accesses. Logs findings to /tmp/jiritsu/zv_wc_probe.txt.
 */

static char g_maps[32768];
static char g_out[2048];
static u64  g_olen;

static const u16 ZV_FTP_PIDS[11] = {
    0x05A5U, 0x05A6U, 0x05A7U, 0x05A8U, 0x05A9U,
    0x05AAU, 0x05ABU, 0x05ACU, 0x05ADU, 0x05AFU, 0x086BU,
};

static void flush_probe(void) {
    i64 fd = wc_openat("/tmp/jiritsu/zv_wc_probe.txt",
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

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "ZV_WILDCARD_PROBE_RO_V1\n");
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

    /* Read-only PLT & GOT inspection */
    int plt_ok = wc_memeq((const u8 *)(libjit + ZV_LIBJIT_PLT_DLOPEN), ZV_GUARD_PLT_DLOPEN, 16) &&
                 wc_memeq((const u8 *)(libjit + ZV_LIBJIT_PLT_DLCLOSE), ZV_GUARD_PLT_DLCLOSE, 16);
    u64 got_menu = *(volatile u64 *)(appfw + ZV_GOT_MENU_TABLE);
    u64 got_page = *(volatile u64 *)(appfw + ZV_GOT_PAGE_TABLE);
    u64 got_cstr = *(volatile u64 *)(appfw + ZV_GOT_SET_STRING_CSTR);
    u64 got_rid  = *(volatile u64 *)(appfw + ZV_GOT_SET_STRING_RID);
    u64 got_tree = *(volatile u64 *)(appfw + ZV_GOT_NONSETTING_TREE);

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "PLT_OK=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, (u64)plt_ok);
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

    /* Read-only Setup -> Operation Customize inspection */
    u64 cgrp = appfw + ZV_MENU_TABLE_OFF + ZV_CUSTOM_GROUP_OFF;
    u32 gid = *(volatile u32 *)(cgrp);
    u32 rid = *(volatile u32 *)(cgrp + 4);
    u32 cnt = *(volatile u32 *)(cgrp + 8);
    u64 slot17_q0 = *(volatile u64 *)(appfw + ZV_MENU_TABLE_OFF + ZV_CUSTOM_FREE_SLOT_OFF);
    u64 slot17_q1 = *(volatile u64 *)(appfw + ZV_MENU_TABLE_OFF + ZV_CUSTOM_FREE_SLOT_OFF + 8);

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "CUSTOM_GID=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, gid);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " CUSTOM_RID=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, rid);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " CUSTOM_CNT=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, cnt);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " SLOT17_FREE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, (u64)((slot17_q0 == 0 && slot17_q1 == 0) ? 1 : 0));
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\n");

    /* Read-only ZV-E1 FTP gates + .bss probe */
    u32 model_idx = *(volatile u32 *)(appfw + ZV_MODEL_INDEX_OFF);
    u32 model_ftp = *(volatile u32 *)(appfw + ZV_MODEL_FTP_TBL_OFF + ((u64)ZV_MODEL_INDEX_EXP * 4ULL));
    u32 ftp_bss_state = *(volatile u32 *)(appfw + ZV_FTP_MENU_BSS_STATE_OFF);
    u64 rt_pid_map_hdr = *(volatile u64 *)(appfw + ZV_RUNTIME_PID_MAP_OFF);
    u32 sentinel_cnt = 0;
    for (u32 i = 0; i < 11U; i++) {
        u64 slot = appfw + ZV_PID_TABLE_OFF + (u64)ZV_FTP_PIDS[i] * ZV_PID_ENTRY_STRIDE;
        if (*(volatile u64 *)slot == appfw + ZV_PID_FN_SENTINEL_OFF) sentinel_cnt++;
    }

    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "MODEL_IDX=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, model_idx);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " MODEL_FTP_TBL=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, model_ftp);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " FTP_SENTINELS=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, sentinel_cnt);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\nFTP_BSS_STATE=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, ftp_bss_state);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, " RT_PID_HDR=");
    wc_buf_append_hex(g_out, sizeof(g_out), &g_olen, rt_pid_map_hdr);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\nRESULT=PROBE_OK\n");
    flush_probe();
}

__attribute__((visibility("default"))) int JNI_OnLoad(void *vm, void *reserved) {
    (void)vm;
    (void)reserved;
    return 0x00010006;
}

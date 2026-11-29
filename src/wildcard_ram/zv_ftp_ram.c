#include "wildcard_loader.h"

/*
 * ZV-E1 2.02 Experimental Volatile RAM Native FTP Support Helper (libJit_zv_Z19.so).
 * Patches ONLY statically verified PT_LOAD[1] PID slots (0x05a5..0x05ad, 0x05af, 0x086b)
 * and .rodata model FTP flag via COW mprotect after Pass-0/Pass-1 preimage verification.
 * Does NOT guess or mutate unprobed runtime .bss counters (fail-closed).
 */

static char g_maps[32768];
static char g_out[1024];
static u64  g_olen;

static const u16 ZV_FTP_PIDS[11] = {
    0x05A5U, 0x05A6U, 0x05A7U, 0x05A8U, 0x05A9U,
    0x05AAU, 0x05ABU, 0x05ACU, 0x05ADU, 0x05AFU, 0x086BU,
};

static void flush_ftp(void) {
    i64 fd = wc_openat("/tmp/jiritsu/zv_ftp_ram.txt",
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
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "ZV_FTP_RAM_V1\n");
    if (!appfw) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_MAPS_MISSING\n");
        flush_ftp();
        return;
    }

    /* Pass-0: Verify executable preimages in PT_LOAD[0] */
    if (!wc_memeq((const u8 *)(appfw + ZV_PID_FN_ALWAYS_1_OFF), ZV_GUARD_FN_ALWAYS_1, 8) ||
        !wc_memeq((const u8 *)(appfw + ZV_PID_FN_SENTINEL_OFF), ZV_GUARD_FN_SENTINEL, 16)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS0_FN_PREIMAGE\n");
        flush_ftp();
        return;
    }

    /* Pass-1: Verify model index and all 11 static PID preimages */
    u32 model_idx = *(volatile u32 *)(appfw + ZV_MODEL_INDEX_OFF);
    if (model_idx != ZV_MODEL_INDEX_EXP) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS1_MODEL_MISMATCH\n");
        flush_ftp();
        return;
    }

    u64 model_flag_va = appfw + ZV_MODEL_FTP_TBL_OFF + ((u64)ZV_MODEL_INDEX_EXP * 4ULL);
    u32 cur_model_flag = *(volatile u32 *)model_flag_va;

    u64 fn_sent   = appfw + ZV_PID_FN_SENTINEL_OFF;
    u64 fn_always = appfw + ZV_PID_FN_ALWAYS_1_OFF;
    u32 stock_cnt = 0;
    u32 active_cnt = 0;
    for (u32 i = 0; i < 11U; i++) {
        u64 slot = appfw + ZV_PID_TABLE_OFF + (u64)ZV_FTP_PIDS[i] * ZV_PID_ENTRY_STRIDE;
        u64 q0 = *(volatile u64 *)slot;
        u64 q1 = *(volatile u64 *)(slot + 8);
        u64 q2 = *(volatile u64 *)(slot + 16);
        if (q0 == fn_sent && q1 == 0 && q2 == 0) stock_cnt++;
        else if (q0 == fn_always && q1 == 0 && q2 == 0) active_cnt++;
    }

    if (active_cnt == 11U && cur_model_flag == 1U) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ALREADY_ACTIVE feature=zv_ftp_pid_ram\n");
        flush_ftp();
        return;
    }
    if (stock_cnt != 11U || cur_model_flag != 0U) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS1_PREIMAGE\n");
        flush_ftp();
        return;
    }

    /* Pass-2: Volatile COW mprotect write */
    if (!wc_cow_write_u32(model_flag_va, 1U, 1)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS2_RODATA_MPROTECT\n");
        flush_ftp();
        return;
    }
    for (u32 i = 0; i < 11U; i++) {
        u64 slot = appfw + ZV_PID_TABLE_OFF + (u64)ZV_FTP_PIDS[i] * ZV_PID_ENTRY_STRIDE;
        if (!wc_cow_write_u64(slot, fn_always, 0)) {
            wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS2_PID_WRITE\n");
            flush_ftp();
            return;
        }
    }

    /* Pass-3: Readback verification */
    u32 ok = (*(volatile u32 *)model_flag_va == 1U) ? 1U : 0U;
    for (u32 i = 0; i < 11U; i++) {
        u64 slot = appfw + ZV_PID_TABLE_OFF + (u64)ZV_FTP_PIDS[i] * ZV_PID_ENTRY_STRIDE;
        if (*(volatile u64 *)slot != fn_always) ok = 0U;
    }

    if (!ok) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS3_READBACK\n");
    } else {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen,
                          "RESULT=APPLY_OK feature=zv_ftp_pid_ram bss_probe_required=1\n");
    }
    flush_ftp();
}

__attribute__((visibility("default"))) int JNI_OnLoad(void *vm, void *reserved) {
    (void)vm;
    (void)reserved;
    return 0x00010006;
}

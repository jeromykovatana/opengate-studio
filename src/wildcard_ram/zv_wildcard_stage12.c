#include "wildcard_loader.h"

/*
 * ZV-E1 2.02 Stage-1 -> Stage-2 (/tmp_wbshd/libWcStage2.so) Zero-Flash Resident Menu Loader (libJit_zv_Z20.so).
 * Stage 1 (/tmp/jiritsu/libJit.so): copies self to volatile /tmp_wbshd/libWcStage2.so,
 * calls libJiritsu.so .plt dlopen(..., RTLD_NOW), immediately unlinks /tmp_wbshd/libWcStage2.so,
 * and unloads via .plt dlclose if Stage 2 did not publish GOT_MENU_TABLE.
 * Stage 2 (pinned in RAM): verifies stock Operation Customize preimage, clones MENU_TABLE
 * into static RW memory, appends Wildcard entry at slot 17 (+0x103a8), installs minimal
 * TextSprite::setString GOT hook, and publishes cloned MENU_TABLE GOT pointer last.
 */

static char g_maps[32768];
static char g_out[1024];
static u64  g_olen;

static u8  g_cloned_menu[ZV_MENU_TABLE_SIZE];
static u64 g_wc_desc[24];
static u64 g_orig_set_string_cstr;

typedef void (*wc_set_str_fn_t)(void *sprite, const char *s);

static void flush_s12(const char *path) {
    i64 fd = wc_openat(path, WC_O_WRONLY | WC_O_CREAT | WC_O_TRUNC, 0644);
    if (fd >= 0) {
        (void)wc_write(fd, g_out, g_olen);
        wc_close(fd);
    }
}

static void wc_set_string_cstr_hook(void *sprite, const char *s) {
    wc_set_str_fn_t orig = (wc_set_str_fn_t)g_orig_set_string_cstr;
    if (!orig) return;
    if (s && s[0] == 'W' && s[1] == 'C' && s[2] == '_' && s[3] == ':') {
        orig(sprite, "Wildcard Menu");
        return;
    }
    orig(sprite, s);
}

static void run_stage2(u64 appfw, const char *self_path) {
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "ZV_WILDCARD_STAGE2_V1 self=");
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, self_path);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\n");

    /* Pass-0/1: Verify visibility_ok preimage, stock MENU_TABLE GOT, and Operation Customize slot 17 */
    if (*(volatile u32 *)(appfw + ZV_VISIBILITY_OK_OFF) != 0x52800020U ||
        *(volatile u32 *)(appfw + ZV_VISIBILITY_OK_OFF + 4) != 0xD65F03C0U) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_VIS_PREIMAGE\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    u64 got_menu_va = appfw + ZV_GOT_MENU_TABLE;
    u64 stock_menu_va = appfw + ZV_MENU_TABLE_OFF;
    if (*(volatile u64 *)got_menu_va != stock_menu_va) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_MENU_GOT_CHANGED\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    u64 stock_cgrp = stock_menu_va + ZV_CUSTOM_GROUP_OFF;
    if (*(volatile u32 *)(stock_cgrp + 0) != ZV_CUSTOM_GROUP_ID ||
        *(volatile u32 *)(stock_cgrp + 4) != ZV_CUSTOM_GROUP_RID ||
        *(volatile u32 *)(stock_cgrp + 8) != ZV_CUSTOM_STOCK_CNT) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_CUSTOM_GRP_PREIMAGE\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    u64 stock_slot17 = stock_menu_va + ZV_CUSTOM_FREE_SLOT_OFF;
    if (*(volatile u64 *)(stock_slot17 + 0) != 0ULL ||
        *(volatile u64 *)(stock_slot17 + 8) != 0ULL ||
        *(volatile u64 *)(stock_slot17 + 16) != 0ULL) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_SLOT17_NONEMPTY\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    u64 got_cstr_va = appfw + ZV_GOT_SET_STRING_CSTR;
    u64 orig_cstr = *(volatile u64 *)got_cstr_va;
    if (!orig_cstr || (orig_cstr & 3ULL)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_GOT_CSTR_INVALID\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    /* Pass-2: Clone MENU_TABLE into Stage-2 RAM and wire Wildcard item descriptor */
    const u8 *src = (const u8 *)stock_menu_va;
    for (u64 i = 0; i < ZV_MENU_TABLE_SIZE; i++) {
        g_cloned_menu[i] = src[i];
    }

    /* Build clean descriptor matching ZV-E1 item descriptor (+0x70 visibility_ok) */
    for (u32 i = 0; i < 24U; i++) g_wc_desc[i] = 0ULL;
    g_wc_desc[0]  = 0xFFFFFFFF021C6065ULL;
    g_wc_desc[1]  = 0x02006065FFFFFFFFULL;
    g_wc_desc[2]  = 0x000009B8FFFFFFFFULL;
    g_wc_desc[5]  = 0x0000000000000101ULL;
    g_wc_desc[14] = appfw + ZV_VISIBILITY_OK_OFF;

    u8 *clone_cgrp = g_cloned_menu + ZV_CUSTOM_GROUP_OFF;
    *(volatile u32 *)(clone_cgrp + 8) = ZV_CUSTOM_STOCK_CNT + 1U;
    u8 *clone_slot17 = g_cloned_menu + ZV_CUSTOM_FREE_SLOT_OFF;
    *(volatile u32 *)(clone_slot17 + 0)  = ZV_CUSTOM_ITEM_ID_WILD;
    *(volatile u32 *)(clone_slot17 + 4)  = 0U;
    *(volatile u64 *)(clone_slot17 + 8)  = (u64)g_wc_desc;
    *(volatile u64 *)(clone_slot17 + 16) = 0ULL;

    g_orig_set_string_cstr = orig_cstr;
    u64 hook_va = (u64)wc_set_string_cstr_hook;
    if (!wc_cow_write_u64(got_cstr_va, hook_va, 0)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_GOT_CSTR_PATCH\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    /* Publish cloned MENU_TABLE GOT LAST */
    u64 cloned_va = (u64)g_cloned_menu;
    if (!wc_cow_write_u64(got_menu_va, cloned_va, 0)) {
        (void)wc_cow_write_u64(got_cstr_va, orig_cstr, 0);
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_GOT_MENU_PUBLISH\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
        return;
    }

    /* Pass-3: Readback verification */
    int pass3 = (*(volatile u64 *)got_menu_va == cloned_va) &&
                (*(volatile u64 *)got_cstr_va == hook_va) &&
                (*(volatile u32 *)(clone_cgrp + 8) == (ZV_CUSTOM_STOCK_CNT + 1U)) &&
                (*(volatile u32 *)(clone_slot17 + 0) == ZV_CUSTOM_ITEM_ID_WILD) &&
                (*(volatile u64 *)(clone_slot17 + 8) == (u64)g_wc_desc);

    if (!pass3) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS3_READBACK\n");
    } else {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen,
                          "RESULT=APPLY_OK stage=2 slot=Setup/OperationCustomize/17\n");
    }
    flush_s12("/tmp/jiritsu/zv_wc_stage2.txt");
}

__attribute__((visibility("hidden"))) void _init(void) {
    g_olen = 0;
    g_out[0] = 0;
    wc_read_text_file("/proc/self/maps", g_maps, sizeof(g_maps));

    char self_path[200];
    self_path[0] = 0;
    (void)wc_find_map_entry(g_maps, wc_cur_pc(), 0, (u64)-1, self_path, sizeof(self_path), 0, 0);

    u64 appfw  = wc_find_map_entry(g_maps, 0, "/appFw.so", 0, 0, 0, 0, 0);
    u64 libjit = wc_find_map_entry(g_maps, 0, "/libJiritsu.so", 0, 0, 0, 0, 0);
    if (!appfw || !libjit) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "ZV_WILDCARD_V1\nRESULT=ABORT_MAPS_MISSING\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage1.txt");
        return;
    }

    u64 sl = wc_strlen(self_path);
    if (wc_ends_with(self_path, sl, "/libJit.so")) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "ZV_WILDCARD_STAGE1_V1\n");
        if (*(volatile u64 *)(appfw + ZV_GOT_MENU_TABLE) != (appfw + ZV_MENU_TABLE_OFF)) {
            wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ALREADY_INSTALLED\n");
            flush_s12("/tmp/jiritsu/zv_wc_stage1.txt");
            return;
        }
        if (!wc_memeq((const u8 *)(libjit + ZV_LIBJIT_PLT_DLOPEN), ZV_GUARD_PLT_DLOPEN, 16) ||
            !wc_memeq((const u8 *)(libjit + ZV_LIBJIT_PLT_DLCLOSE), ZV_GUARD_PLT_DLCLOSE, 16)) {
            wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_LIBJIT_PLT_MISMATCH\n");
            flush_s12("/tmp/jiritsu/zv_wc_stage1.txt");
            return;
        }
        int ok = wc_stage1_copy_and_pin(
            self_path,
            "/tmp_wbshd/libWcStage2.so",
            libjit,
            ZV_LIBJIT_PLT_DLOPEN,
            ZV_LIBJIT_PLT_DLCLOSE,
            appfw,
            ZV_GOT_MENU_TABLE,
            ZV_MENU_TABLE_OFF
        );
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen,
                          ok ? "RESULT=STAGE1_PIN_OK\n" : "RESULT=ABORT_STAGE1_PIN_FAIL\n");
        flush_s12("/tmp/jiritsu/zv_wc_stage1.txt");
        return;
    }

    run_stage2(appfw, self_path);
}

__attribute__((visibility("default"))) int JNI_OnLoad(void *vm, void *reserved) {
    (void)vm;
    (void)reserved;
    return 0x00010006;
}

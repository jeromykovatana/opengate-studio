#include "wildcard_loader.h"

/*
 * Cross-Body Stage-1 -> Stage-2 (/tmp_wbshd/libWcStage2.so) Zero-Flash Resident Menu Loader
 * (FX3 7.02 slot 12 / a7S III 5.01 slot 18).
 */

#if defined(WC_BODY_FX3)
#define WC_STAGE1_BANNER        "FX3_WILDCARD_STAGE1_V1\n"
#define WC_STAGE2_BANNER        "FX3_WILDCARD_STAGE2_V1 self="
#define WC_STAGE1_LOG_PATH      "/tmp/jiritsu/fx3_wc_stage1.txt"
#define WC_STAGE2_LOG_PATH      "/tmp/jiritsu/fx3_wc_stage2.txt"
#define WC_ABORT_SLOT_LINE      "RESULT=ABORT_SLOT12_NONEMPTY\n"
#define WC_APPLY_OK_LINE        "RESULT=APPLY_OK stage=2 slot=Setup/OperationCustomize/12\n"
#define WC_LIBJIT_PLT_DLOPEN    FX3_LIBJIT_PLT_DLOPEN
#define WC_LIBJIT_PLT_DLCLOSE   FX3_LIBJIT_PLT_DLCLOSE
#define WC_GUARD_PLT_DLOPEN     FX3_GUARD_PLT_DLOPEN
#define WC_GUARD_PLT_DLCLOSE    FX3_GUARD_PLT_DLCLOSE
#define WC_GOT_MENU_TABLE       FX3_GOT_MENU_TABLE
#define WC_MENU_TABLE_OFF       FX3_MENU_TABLE_OFF
#define WC_MENU_TABLE_SIZE      FX3_MENU_TABLE_SIZE
#define WC_CUSTOM_GROUP_OFF     FX3_CUSTOM_GROUP_OFF
#define WC_CUSTOM_GROUP_ID      FX3_CUSTOM_GROUP_ID
#define WC_CUSTOM_GROUP_RID     FX3_CUSTOM_GROUP_RID
#define WC_CUSTOM_STOCK_CNT     FX3_CUSTOM_STOCK_CNT
#define WC_CUSTOM_FREE_SLOT_OFF FX3_CUSTOM_FREE_SLOT_OFF
#define WC_CUSTOM_ITEM_ID_WILD  FX3_CUSTOM_ITEM_ID_WILD
#define WC_GOT_SET_STRING_CSTR  FX3_GOT_SET_STRING_CSTR
#define WC_VISIBILITY_OK_OFF    FX3_VISIBILITY_OK_OFF
#define WC_DESC_VIS_INDEX       FX3_DESC_VIS_INDEX
#elif defined(WC_BODY_A7S3)
#define WC_STAGE1_BANNER        "A7S3_WILDCARD_STAGE1_V1\n"
#define WC_STAGE2_BANNER        "A7S3_WILDCARD_STAGE2_V1 self="
#define WC_STAGE1_LOG_PATH      "/tmp/jiritsu/s3_wc_stage1.txt"
#define WC_STAGE2_LOG_PATH      "/tmp/jiritsu/s3_wc_stage2.txt"
#define WC_ABORT_SLOT_LINE      "RESULT=ABORT_SLOT18_NONEMPTY\n"
#define WC_APPLY_OK_LINE        "RESULT=APPLY_OK stage=2 slot=Setup/OperationCustomize/18\n"
#define WC_LIBJIT_PLT_DLOPEN    A7S3_LIBJIT_PLT_DLOPEN
#define WC_LIBJIT_PLT_DLCLOSE   A7S3_LIBJIT_PLT_DLCLOSE
#define WC_GUARD_PLT_DLOPEN     A7S3_GUARD_PLT_DLOPEN
#define WC_GUARD_PLT_DLCLOSE    A7S3_GUARD_PLT_DLCLOSE
#define WC_GOT_MENU_TABLE       A7S3_GOT_MENU_TABLE
#define WC_MENU_TABLE_OFF       A7S3_MENU_TABLE_OFF
#define WC_MENU_TABLE_SIZE      A7S3_MENU_TABLE_SIZE
#define WC_CUSTOM_GROUP_OFF     A7S3_CUSTOM_GROUP_OFF
#define WC_CUSTOM_GROUP_ID      A7S3_CUSTOM_GROUP_ID
#define WC_CUSTOM_GROUP_RID     A7S3_CUSTOM_GROUP_RID
#define WC_CUSTOM_STOCK_CNT     A7S3_CUSTOM_STOCK_CNT
#define WC_CUSTOM_FREE_SLOT_OFF A7S3_CUSTOM_FREE_SLOT_OFF
#define WC_CUSTOM_ITEM_ID_WILD  A7S3_CUSTOM_ITEM_ID_WILD
#define WC_GOT_SET_STRING_CSTR  A7S3_GOT_SET_STRING_CSTR
#define WC_VISIBILITY_OK_OFF    A7S3_VISIBILITY_OK_OFF
#define WC_DESC_VIS_INDEX       A7S3_DESC_VIS_INDEX
#else
#error "Define WC_BODY_FX3 or WC_BODY_A7S3"
#endif

static char g_maps[32768];
static char g_out[1024];
static u64  g_olen;

static u8  g_cloned_menu[WC_MENU_TABLE_SIZE];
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
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_STAGE2_BANNER);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, self_path);
    wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "\n");

    /* Pass-0/1: Verify visibility_ok preimage, stock MENU_TABLE GOT, and free Operation Customize slot */
    if (!wc_memeq((const u8 *)(appfw + WC_VISIBILITY_OK_OFF), ZV_GUARD_FN_ALWAYS_1, 8)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_VIS_PREIMAGE\n");
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    u64 got_menu_va = appfw + WC_GOT_MENU_TABLE;
    u64 stock_menu_va = appfw + WC_MENU_TABLE_OFF;
    if (*(volatile u64 *)got_menu_va != stock_menu_va) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_MENU_GOT_CHANGED\n");
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    u64 stock_cgrp = stock_menu_va + WC_CUSTOM_GROUP_OFF;
    if (*(volatile u32 *)(stock_cgrp + 0) != WC_CUSTOM_GROUP_ID ||
        *(volatile u32 *)(stock_cgrp + 4) != WC_CUSTOM_GROUP_RID ||
        *(volatile u32 *)(stock_cgrp + 8) != WC_CUSTOM_STOCK_CNT) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_CUSTOM_GRP_PREIMAGE\n");
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    u64 stock_slot = stock_menu_va + WC_CUSTOM_FREE_SLOT_OFF;
    if (*(volatile u64 *)(stock_slot + 0) != 0ULL ||
        *(volatile u64 *)(stock_slot + 8) != 0ULL ||
        *(volatile u64 *)(stock_slot + 16) != 0ULL) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_ABORT_SLOT_LINE);
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    u64 got_cstr_va = appfw + WC_GOT_SET_STRING_CSTR;
    u64 orig_cstr = *(volatile u64 *)got_cstr_va;
    if (!orig_cstr || (orig_cstr & 3ULL)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_GOT_CSTR_INVALID\n");
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    /* Pass-2: Clone MENU_TABLE into Stage-2 RAM and wire Wildcard item descriptor */
    const u8 *src = (const u8 *)stock_menu_va;
    for (u64 i = 0; i < WC_MENU_TABLE_SIZE; i++) {
        g_cloned_menu[i] = src[i];
    }

    for (u32 i = 0; i < 24U; i++) g_wc_desc[i] = 0ULL;
    g_wc_desc[0]  = 0xFFFFFFFF00000000ULL | (u64)WC_CUSTOM_GROUP_RID;
    g_wc_desc[1]  = ((u64)WC_CUSTOM_GROUP_RID << 32) | 0xFFFFFFFFULL;
    g_wc_desc[2]  = 0x000009B8FFFFFFFFULL;
    g_wc_desc[5]  = 0x0000000000000101ULL;
    g_wc_desc[WC_DESC_VIS_INDEX] = appfw + WC_VISIBILITY_OK_OFF;

    u8 *clone_cgrp = g_cloned_menu + WC_CUSTOM_GROUP_OFF;
    *(volatile u32 *)(clone_cgrp + 8) = WC_CUSTOM_STOCK_CNT + 1U;
    u8 *clone_slot = g_cloned_menu + WC_CUSTOM_FREE_SLOT_OFF;
    *(volatile u32 *)(clone_slot + 0)  = WC_CUSTOM_ITEM_ID_WILD;
    *(volatile u32 *)(clone_slot + 4)  = 0U;
    *(volatile u64 *)(clone_slot + 8)  = (u64)g_wc_desc;
    *(volatile u64 *)(clone_slot + 16) = 0ULL;

    g_orig_set_string_cstr = orig_cstr;
    u64 hook_va = (u64)wc_set_string_cstr_hook;
    if (!wc_cow_write_u64(got_cstr_va, hook_va, 0)) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_GOT_CSTR_PATCH\n");
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    /* Publish cloned MENU_TABLE GOT LAST */
    u64 cloned_va = (u64)g_cloned_menu;
    if (!wc_cow_write_u64(got_menu_va, cloned_va, 0)) {
        (void)wc_cow_write_u64(got_cstr_va, orig_cstr, 0);
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_GOT_MENU_PUBLISH\n");
        flush_s12(WC_STAGE2_LOG_PATH);
        return;
    }

    /* Pass-3: Readback verification */
    int pass3 = (*(volatile u64 *)got_menu_va == cloned_va) &&
                (*(volatile u64 *)got_cstr_va == hook_va) &&
                (*(volatile u32 *)(clone_cgrp + 8) == (WC_CUSTOM_STOCK_CNT + 1U)) &&
                (*(volatile u32 *)(clone_slot + 0) == WC_CUSTOM_ITEM_ID_WILD) &&
                (*(volatile u64 *)(clone_slot + 8) == (u64)g_wc_desc);

    if (!pass3) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_PASS3_READBACK\n");
    } else {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_APPLY_OK_LINE);
    }
    flush_s12(WC_STAGE2_LOG_PATH);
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
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_STAGE1_BANNER);
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_MAPS_MISSING\n");
        flush_s12(WC_STAGE1_LOG_PATH);
        return;
    }

    u64 sl = wc_strlen(self_path);
    if (wc_ends_with(self_path, sl, "/libJit.so")) {
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen, WC_STAGE1_BANNER);
        if (*(volatile u64 *)(appfw + WC_GOT_MENU_TABLE) != (appfw + WC_MENU_TABLE_OFF)) {
            wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ALREADY_INSTALLED\n");
            flush_s12(WC_STAGE1_LOG_PATH);
            return;
        }
        if (!wc_memeq((const u8 *)(libjit + WC_LIBJIT_PLT_DLOPEN), WC_GUARD_PLT_DLOPEN, 16) ||
            !wc_memeq((const u8 *)(libjit + WC_LIBJIT_PLT_DLCLOSE), WC_GUARD_PLT_DLCLOSE, 16)) {
            wc_buf_append_str(g_out, sizeof(g_out), &g_olen, "RESULT=ABORT_LIBJIT_PLT_MISMATCH\n");
            flush_s12(WC_STAGE1_LOG_PATH);
            return;
        }
        int ok = wc_stage1_copy_and_pin(
            self_path,
            "/tmp_wbshd/libWcStage2.so",
            libjit,
            WC_LIBJIT_PLT_DLOPEN,
            WC_LIBJIT_PLT_DLCLOSE,
            appfw,
            WC_GOT_MENU_TABLE,
            WC_MENU_TABLE_OFF
        );
        wc_buf_append_str(g_out, sizeof(g_out), &g_olen,
                          ok ? "RESULT=STAGE1_PIN_OK\n" : "RESULT=ABORT_STAGE1_PIN_FAIL\n");
        flush_s12(WC_STAGE1_LOG_PATH);
        return;
    }

    run_stage2(appfw, self_path);
}

__attribute__((visibility("default"))) int JNI_OnLoad(void *vm, void *reserved) {
    (void)vm;
    (void)reserved;
    return 0x00010006;
}

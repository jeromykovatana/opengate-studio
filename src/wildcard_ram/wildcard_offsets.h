#ifndef WILDCARD_OFFSETS_H
#define WILDCARD_OFFSETS_H

#include <stdint.h>

typedef uint8_t  u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t  i64;

/*
 * Cross-body verified static identity and RAM/GOT offsets for Sony BIONZ XR.
 * Strictly zero persistent writes: every runtime mutation uses volatile COW
 * RAM mappings or /tmp_wbshd/ dlopen+unlink.
 */

/* --- ZV-E1 2.02 (32000_08.2025101101) --- */
#define ZV_FW_MAGIC_STR             "32000_08.2025101101"
#define ZV_LIBJIT_SIZE              237512ULL
#define ZV_LIBJIT_PLT_DLSYM         0x60E0ULL
#define ZV_LIBJIT_PLT_DLOPEN        0x63F0ULL
#define ZV_LIBJIT_PLT_DLCLOSE       0x64B0ULL

#define ZV_APP_PT0_SIZE             0x4AFA87DULL
#define ZV_APP_PT1_VA               0x4B0A8F8ULL
#define ZV_APP_PT1_FILESZ           0x1428F78ULL
#define ZV_APP_PT1_MEMSZ            0x4B874C0ULL

#define ZV_GOT_MENU_TABLE           0x5641048ULL
#define ZV_MENU_TABLE_OFF           0x4B30F18ULL
#define ZV_MENU_GROUP_STRIDE        0x2428ULL
#define ZV_MENU_TABLE_SIZE          0x12148ULL
#define ZV_CUSTOM_GROUP_OFF         0x10200ULL
#define ZV_CUSTOM_GROUP_ID          0x32U
#define ZV_CUSTOM_GROUP_RID         0x02006065U
#define ZV_CUSTOM_STOCK_CNT         17U
#define ZV_CUSTOM_ITEM_STRIDE       0x18ULL
#define ZV_CUSTOM_FREE_SLOT_OFF     0x103A8ULL
#define ZV_CUSTOM_ITEM_ID_WILD      0x1F00U

#define ZV_GOT_PAGE_TABLE           0x5610870ULL
#define ZV_PAGE_TABLE_OFF           0x4B454C0ULL
#define ZV_PAGE_ENTRY_SIZE          0x60ULL
#define ZV_PAGE_STOCK_CNT           0x347U
#define ZV_PAGE_LIST_ID             0x293U
#define ZV_PAGE_OPT_ID              0x2A7U
#define ZV_PAGE_BUSY_ID             0x260U

#define ZV_ACCESSOR_VTABLE_OFF      0x5453F90ULL
#define ZV_GOT_ISNAV_TABLE          0x5619D90ULL
#define ZV_GOT_SET_STRING_CSTR      0x567D010ULL
#define ZV_GOT_SET_STRING_RID       0x567DF48ULL
#define ZV_VISIBILITY_OK_OFF        0x1D2DCF4ULL
#define ZV_GOT_NONSETTING_TREE      0x565C260ULL
#define ZV_NONSETTING_TREE_OFF      0x75CA318ULL
#define ZV_TREE_INSERT_OFF          0x1D5DDF8ULL
#define ZV_GOT_CTRL_293_VT          0x562A910ULL
#define ZV_CTRL_293_VT_OFF          0x55D7DC0ULL
#define ZV_GOT_CTRL_2A7_VT          0x5611B90ULL
#define ZV_CTRL_2A7_VT_OFF          0x55DB910ULL

/* ZV-E1 Native FTP Support Gates (Static PT_LOAD[1] + .rodata; .bss probe gated) */
#define ZV_PID_TABLE_OFF            0x4FF4C00ULL
#define ZV_PID_ENTRY_STRIDE         0x18ULL
#define ZV_PID_MAX_ID               0x31D4U
#define ZV_PID_FN_ALWAYS_1_OFF      0x28F8E48ULL
#define ZV_PID_FN_SENTINEL_OFF      0x28F8E50ULL
#define ZV_IS_PID_ENABLED_OFF       0x28F9040ULL
#define ZV_CHECK_PID_MODE_OFF       0x28F8FB0ULL
#define ZV_MODEL_INDEX_OFF          0x567F480ULL
#define ZV_MODEL_INDEX_EXP          0x18U
#define ZV_MODEL_FTP_TBL_OFF        0x35732A8ULL
#define ZV_MODEL_FTP_FN_OFF         0x1914A24ULL
#define ZV_FTP_MENU_BSS_STATE_OFF   0x7E45B80ULL  /* READ-ONLY PROBE ONLY */
#define ZV_RUNTIME_PID_MAP_OFF      0x7E2A260ULL  /* READ-ONLY PROBE ONLY */

/* ZV-E1 De-Squeeze Display & Hardware Shutter Curtain Status */
#define ZV_DESQ_DESC_OFF            0x54E2EA8ULL
#define ZV_DESQ_OPT_OFF             0x54818C0ULL
#define ZV_DESQ_OPT_STRIDE          0xB8ULL
#define ZV_PID_SHUTTER_CURTAIN      0x06B2U       /* Hardware stripped on ZV-E1 */

/* Exact static preimage guards (<= 16 bytes each) */
static const u8 ZV_GUARD_FN_ALWAYS_1[8] = {
    0x20, 0x00, 0x80, 0x52, /* mov w0, #1 */
    0xC0, 0x03, 0x5F, 0xD6, /* ret */
};
static const u8 ZV_GUARD_FN_SENTINEL[16] = {
    0xFF, 0x43, 0x00, 0xD1, /* sub sp, sp, #0x10 */
    0x20, 0x00, 0x80, 0x52, /* mov w0, #1 */
    0xFF, 0x0F, 0x00, 0xB9, /* str wzr, [sp, #0xc] */
    0xFF, 0x43, 0x00, 0x91, /* add sp, sp, #0x10 */
};
static const u8 ZV_GUARD_PLT_DLOPEN[16] = {
    0x10, 0x02, 0x00, 0xF0, /* adrp x16, #0x49000 */
    0x11, 0xAA, 0x41, 0xF9, /* ldr x17, [x16, #0x350] */
    0x10, 0x42, 0x0D, 0x91, /* add x16, x16, #0x350 */
    0x20, 0x02, 0x1F, 0xD6, /* br x17 */
};
static const u8 ZV_GUARD_PLT_DLCLOSE[16] = {
    0x10, 0x02, 0x00, 0xF0, /* adrp x16, #0x49000 */
    0x11, 0xDA, 0x41, 0xF9, /* ldr x17, [x16, #0x3b0] */
    0x10, 0xC2, 0x0E, 0x91, /* add x16, x16, #0x3b0 */
    0x20, 0x02, 0x1F, 0xD6, /* br x17 */
};

/* --- FX3 7.02 (39180_21.2025122503) Cross-Body Reference --- */
#define FX3_FW_MAGIC_STR            "39180_21.2025122503"
#define FX3_LIBJIT_PLT_DLSYM        0x5E00ULL
#define FX3_LIBJIT_PLT_DLOPEN       0x6120ULL
#define FX3_LIBJIT_PLT_DLCLOSE      0x61F0ULL
#define FX3_GOT_MENU_TABLE          0x4755AD0ULL
#define FX3_MENU_TABLE_OFF          0x3D24150ULL
#define FX3_MENU_GROUP_STRIDE       0x1B30ULL
#define FX3_MENU_TABLE_SIZE         0xD988ULL
#define FX3_CUSTOM_GROUP_OFF        0xC248ULL
#define FX3_CUSTOM_GROUP_ID         0x2FU
#define FX3_CUSTOM_GROUP_RID        0x020061C4U
#define FX3_CUSTOM_STOCK_CNT        12U
#define FX3_CUSTOM_ITEM_STRIDE      0x18ULL
#define FX3_CUSTOM_FREE_SLOT_OFF    0xC378ULL
#define FX3_CUSTOM_ITEM_ID_WILD     0x1F00U
#define FX3_GOT_PAGE_TABLE          0x46F62E8ULL
#define FX3_PAGE_TABLE_OFF          0x3D33B18ULL
#define FX3_PAGE_ENTRY_SIZE         0x58ULL
#define FX3_PAGE_STOCK_CNT          0x2F5U
#define FX3_GOT_SET_STRING_CSTR     0x47CC010ULL
#define FX3_GOT_SET_STRING_RID      0x47CCD40ULL
#define FX3_GOT_NONSETTING_TREE     0x47ABE48ULL
#define FX3_VISIBILITY_OK_OFF       0x1E34B14ULL
#define FX3_DESC_VIS_INDEX          10U           /* +0x50 */

static const u8 FX3_GUARD_PLT_DLOPEN[16] = {
    0x10, 0x02, 0x00, 0x90, /* adrp x16, #0x46000 */
    0x11, 0xAE, 0x41, 0xF9, /* ldr x17, [x16, #0x358] */
    0x10, 0x62, 0x0D, 0x91, /* add x16, x16, #0x358 */
    0x20, 0x02, 0x1F, 0xD6, /* br x17 */
};
static const u8 FX3_GUARD_PLT_DLCLOSE[16] = {
    0x10, 0x02, 0x00, 0x90, /* adrp x16, #0x46000 */
    0x11, 0xE2, 0x41, 0xF9, /* ldr x17, [x16, #0x3c0] */
    0x10, 0x02, 0x0F, 0x91, /* add x16, x16, #0x3c0 */
    0x20, 0x02, 0x1F, 0xD6, /* br x17 */
};

/* --- a7S III 5.01 (39183_16.2026041504) Cross-Body Reference --- */
#define A7S3_FW_MAGIC_STR           "39183_16.2026041504"
#define A7S3_LIBJIT_PLT_DLSYM       0x5DC0ULL
#define A7S3_LIBJIT_PLT_DLOPEN      0x60E0ULL
#define A7S3_LIBJIT_PLT_DLCLOSE     0x61B0ULL
#define A7S3_GOT_MENU_TABLE         0x59617B0ULL
#define A7S3_MENU_TABLE_OFF         0x5062538ULL
#define A7S3_MENU_GROUP_STRIDE      0x2E10ULL
#define A7S3_MENU_TABLE_SIZE        0x17088ULL
#define A7S3_CUSTOM_GROUP_OFF       0x14848ULL
#define A7S3_CUSTOM_GROUP_ID        0x34U
#define A7S3_CUSTOM_GROUP_RID       0x02006065U
#define A7S3_CUSTOM_STOCK_CNT       18U
#define A7S3_CUSTOM_ITEM_STRIDE     0x18ULL
#define A7S3_CUSTOM_FREE_SLOT_OFF   0x14A08ULL
#define A7S3_CUSTOM_ITEM_ID_WILD    0x1F00U
#define A7S3_GOT_PAGE_TABLE         0x592C668ULL
#define A7S3_PAGE_TABLE_OFF         0x50846D8ULL
#define A7S3_PAGE_ENTRY_SIZE        0x60ULL
#define A7S3_PAGE_STOCK_CNT         0x36DU
#define A7S3_GOT_SET_STRING_CSTR    0x59A3010ULL
#define A7S3_GOT_SET_STRING_RID     0x59A40B0ULL
#define A7S3_GOT_NONSETTING_TREE    0x597F078ULL
#define A7S3_VISIBILITY_OK_OFF      0x1C5DD98ULL
#define A7S3_DESC_VIS_INDEX         14U           /* +0x70 */

static const u8 A7S3_GUARD_PLT_DLOPEN[16] = {
    0x10, 0x02, 0x00, 0xB0, /* adrp x16, #0x47000 */
    0x11, 0xAE, 0x41, 0xF9, /* ldr x17, [x16, #0x358] */
    0x10, 0x62, 0x0D, 0x91, /* add x16, x16, #0x358 */
    0x20, 0x02, 0x1F, 0xD6, /* br x17 */
};
static const u8 A7S3_GUARD_PLT_DLCLOSE[16] = {
    0x10, 0x02, 0x00, 0xB0, /* adrp x16, #0x47000 */
    0x11, 0xE2, 0x41, 0xF9, /* ldr x17, [x16, #0x3c0] */
    0x10, 0x02, 0x0F, 0x91, /* add x16, x16, #0x3c0 */
    0x20, 0x02, 0x1F, 0xD6, /* br x17 */
};

#endif

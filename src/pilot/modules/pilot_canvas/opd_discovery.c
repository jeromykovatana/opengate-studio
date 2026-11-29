/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "opd_discovery.h"

static uint16_t rd16(const uint8_t *p)
{
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static uint32_t rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t rd64(const uint8_t *p)
{
    return (uint64_t)rd32(p) | ((uint64_t)rd32(p + 4) << 32);
}

uint64_t pilot_opd_convert_pa(uint64_t pa)
{
    if (pa >= 0x0500000000ull && pa < 0x057E000000ull)
        return (pa - 0x0500000000ull) + 0x80000000ull;
    if (pa >= 0x0800000000ull && pa < 0x0880000000ull)
        return pa - 0x0800000000ull;
    return pa;
}

int pilot_opd_decode_entry(const uint8_t entry[PILOT_OPD_ENTRY_STRIDE],
                           uint64_t *bank0, uint64_t *bank1)
{
    if (!entry || !bank0 || !bank1)
        return 0;
    *bank0 = 0;
    *bank1 = 0;
    uint64_t pa = rd64(entry + 0x58);
    uint32_t size = rd32(entry + 0x60);
    if (!pa || size < PILOT_OPD_READ_BYTES || size > 0x1000000u)
        return 0;
    uint64_t converted = pilot_opd_convert_pa(pa);
    if (converted < 0x01000000ull || converted + size < converted)
        return 0;
    *bank0 = converted;
    if (size >= PILOT_OPD_BANK_STRIDE + PILOT_OPD_READ_BYTES)
        *bank1 = converted + PILOT_OPD_BANK_STRIDE;
    /* A nonzero entry count/descriptor marker is not required: Sony leaves
     * these runtime-populated fields zero on some bodies. */
    (void)rd16;
    return 1;
}

int pilot_opd_decode_table(const uint8_t *slot0, const uint8_t *slot2,
                           uint64_t *bank00, uint64_t *bank01,
                           uint64_t *bank20, uint64_t *bank21)
{
    int valid0 = pilot_opd_decode_entry(slot0, bank00, bank01);
    int valid2 = pilot_opd_decode_entry(slot2, bank20, bank21);
    return valid0 && valid2;
}

int pilot_opd_scan_page(const uint8_t *page, size_t size, uint64_t base_va,
                        uint64_t *table_va)
{
    if (!page || !table_va || base_va % 8u)
        return 0;
    *table_va = 0;
    size_t needed = 3u * PILOT_OPD_ENTRY_STRIDE;
    for (size_t off = 0; off + needed <= size; off += 8u) {
        uint64_t b00, b01, b20, b21;
        if (pilot_opd_decode_table(page + off, page + off + 2u * PILOT_OPD_ENTRY_STRIDE,
                                   &b00, &b01, &b20, &b21)) {
            *table_va = base_va + off;
            return 1;
        }
    }
    return 0;
}

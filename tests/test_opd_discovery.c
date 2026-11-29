/* SPDX-License-Identifier: GPL-3.0-or-later */
#include "../src/pilot/modules/pilot_canvas/opd_discovery.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static void put32(uint8_t *p, uint32_t value)
{
    for (unsigned i = 0; i < 4; ++i) p[i] = (uint8_t)(value >> (8 * i));
}

static void put64(uint8_t *p, uint64_t value)
{
    for (unsigned i = 0; i < 8; ++i) p[i] = (uint8_t)(value >> (8 * i));
}

static void make_entry(uint8_t *entry, uint64_t pa, uint32_t size)
{
    memset(entry, 0, PILOT_OPD_ENTRY_STRIDE);
    put64(entry + 0x58, pa);
    put32(entry + 0x60, size);
}

int main(void)
{
    assert(pilot_opd_convert_pa(0x0501234000ull) == 0x81234000ull);
    assert(pilot_opd_convert_pa(0x0801234000ull) == 0x01234000ull);
    assert(pilot_opd_convert_pa(0x01234567ull) == 0x01234567ull);

    uint8_t page[8192 + 3u * PILOT_OPD_ENTRY_STRIDE];
    memset(page, 0, sizeof(page));
    const size_t table_off = 4088; /* deliberately crosses the first 4 KiB page */
    const uint64_t pa0 = 0x0501234000ull, pa2 = 0x0805678000ull;
    const uint32_t size = PILOT_OPD_BANK_STRIDE + PILOT_OPD_READ_BYTES;
    make_entry(page + table_off, pa0, size);
    make_entry(page + table_off + 2u * PILOT_OPD_ENTRY_STRIDE, pa2, size);

    uint64_t b00, b01, b20, b21;
    assert(pilot_opd_decode_table(page + table_off,
                                  page + table_off + 2u * PILOT_OPD_ENTRY_STRIDE,
                                  &b00, &b01, &b20, &b21));
    assert(b00 == 0x81234000ull && b01 == 0x81234000ull + PILOT_OPD_BANK_STRIDE);
    assert(b20 == 0x05678000ull && b21 == 0x05678000ull + PILOT_OPD_BANK_STRIDE);

    uint64_t found = 0;
    assert(pilot_opd_scan_page(page, sizeof(page), 0x1000000ull, &found));
    assert(found == 0x1000000ull + table_off);

    /* Missing second slot, tiny buffers, and unaligned scans must all refuse. */
    memset(page + table_off + 2u * PILOT_OPD_ENTRY_STRIDE, 0, PILOT_OPD_ENTRY_STRIDE);
    assert(!pilot_opd_scan_page(page, sizeof(page), 0x1000000ull, &found));
    make_entry(page + table_off, pa0, PILOT_OPD_READ_BYTES - 1u);
    make_entry(page + table_off + 2u * PILOT_OPD_ENTRY_STRIDE, pa2, size);
    assert(!pilot_opd_scan_page(page, sizeof(page), 0x1000000ull, &found));
    assert(!pilot_opd_scan_page(page, sizeof(page), 0x1000001ull, &found));

    puts("PASS OPD discovery: PA conversion, two-slot validation, cross-page table, fail-closed rejects");
    return 0;
}

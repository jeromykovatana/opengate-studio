/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef PILOT_OPD_DISCOVERY_H
#define PILOT_OPD_DISCOVERY_H

#include <stddef.h>
#include <stdint.h>

#define PILOT_OPD_ENTRY_STRIDE 0x70u
#define PILOT_OPD_READ_BYTES 11264u
#define PILOT_OPD_BANK_STRIDE 0xA000ull

/* Pure, allocation-free helpers shared by camera code and host tests. */
uint64_t pilot_opd_convert_pa(uint64_t physical_address);
int pilot_opd_decode_entry(const uint8_t entry[PILOT_OPD_ENTRY_STRIDE],
                           uint64_t *bank0, uint64_t *bank1);
int pilot_opd_decode_table(const uint8_t *slot0, const uint8_t *slot2,
                           uint64_t *bank00, uint64_t *bank01,
                           uint64_t *bank20, uint64_t *bank21);
int pilot_opd_scan_page(const uint8_t *page, size_t size, uint64_t base_va,
                        uint64_t *table_va);

#endif

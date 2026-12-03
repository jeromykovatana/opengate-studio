#!/usr/bin/env python3
"""Generate ZV-E1 2.02 Cine EI / Cine EI Quick / Base ISO (800/12800) design JSONs and C header.

Outputs:
  - docs/designs/cineei_zv_202.json
  - sony-opengate-studio/designs/cineei_zv_202.json
  - sony-opengate-studio/src/zve1_202/expected_ap_cineei_zv_v1.h

100% volatile RAM design; zero eMMC/BK4 persistent modifications.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

STUDIO_SRC = Path(__file__).resolve().parent
STUDIO_ROOT = STUDIO_SRC.parent.parent
REPO_ROOT = Path(os.environ.get("STUDIO_WS_ROOT") or str(STUDIO_ROOT.parent))
TOOLS_DIR = Path(os.environ.get("STUDIO_TOOLS_DIR") or str(REPO_ROOT / "tools"))
sys.path.insert(0, str(TOOLS_DIR))
import re_zve1_cineei as re_zv  # noqa: E402

CAVE_VA = re_zv.CAVE_START
CAVE_LIMIT = re_zv.CAVE_END
BSS_UNDO_VA = re_zv.BSS_START
BSS_UNDO_SIZE = re_zv.BSS_END - re_zv.BSS_START

COND_EQ = 0
COND_NE = 1
COND_LS = 9


def _enc_cmp_w_imm(rn: int, imm12: int) -> int:
    assert 0 <= rn < 31 and 0 <= imm12 < 4096
    return 0x7100001F | (imm12 << 10) | (rn << 5)


def _enc_movz_w(rd: int, imm16: int) -> int:
    assert 0 <= rd < 31 and 0 <= imm16 < 65536
    return 0x52800000 | (imm16 << 5) | rd


def _enc_mov_w(rd: int, rm: int) -> int:
    assert 0 <= rd < 31 and 0 <= rm < 31
    return 0x2A0003E0 | (rm << 16) | rd


def _enc_csel_w(rd: int, rn: int, rm: int, cond: int) -> int:
    assert 0 <= rd < 31 and 0 <= rn < 31 and 0 <= rm < 31 and 0 <= cond < 16
    return 0x1A800000 | (rm << 16) | (cond << 12) | (rn << 5) | rd


def _enc_ldr_w(rt: int, rn: int, imm: int) -> int:
    assert 0 <= rt < 31 and 0 <= rn <= 31 and (imm % 4) == 0 and 0 <= (imm >> 2) < 4096
    return 0xB9400000 | ((imm >> 2) << 10) | (rn << 5) | rt


def _enc_str_w(rt: int, rn: int, imm: int) -> int:
    assert 0 <= rt < 31 and 0 <= rn <= 31 and (imm % 4) == 0 and 0 <= (imm >> 2) < 4096
    return 0xB9000000 | ((imm >> 2) << 10) | (rn << 5) | rt


def _enc_b(pc: int, target: int) -> int:
    delta = target - pc
    assert (delta % 4) == 0 and -(1 << 27) <= delta < (1 << 27), f"b out of range: {hex(pc)} -> {hex(target)}"
    return 0x14000000 | ((delta >> 2) & 0x03FFFFFF)


def _enc_bl(pc: int, target: int) -> int:
    delta = target - pc
    assert (delta % 4) == 0 and -(1 << 27) <= delta < (1 << 27), f"bl out of range: {hex(pc)} -> {hex(target)}"
    return 0x94000000 | ((delta >> 2) & 0x03FFFFFF)


def _enc_b_cond(pc: int, target: int, cond: int) -> int:
    delta = target - pc
    assert (delta % 4) == 0 and -(1 << 20) <= delta < (1 << 20)
    return 0x54000000 | (((delta >> 2) & 0x7FFFF) << 5) | cond


def _enc_adrp(pc: int, rd: int, target: int) -> int:
    delta_pages = ((target & ~0xFFF) - (pc & ~0xFFF)) >> 12
    assert -(1 << 20) <= delta_pages < (1 << 20)
    immlo = delta_pages & 3
    immhi = (delta_pages >> 2) & 0x7FFFF
    return 0x90000000 | (immlo << 29) | (immhi << 5) | rd


def _pack_words(words: list[int]) -> bytes:
    return b"".join(struct.pack("<I", w) for w in words)


def build_islands() -> tuple[bytes, list[dict]]:
    """Assemble all 12 AArch64 cave islands inside 0x17d4000..0x17d4fff."""
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    cursor = CAVE_VA
    blob = bytearray()
    hooks: list[dict] = []

    def emit_bk4_direct_call_clamp(name: str, hook_va: int, val_reg: int, stack_off: int) -> None:
        nonlocal cursor
        isl = cursor
        words = [
            _enc_cmp_w_imm(val_reg, 1),                 # +0x00: cmp wVal, #1
            _enc_b_cond(isl + 0x04, isl + 0x10, COND_LS),  # +0x04: b.ls +0x10
            _enc_movz_w(9, 1),                          # +0x08: mov w9, #1
            _enc_str_w(9, 29, stack_off),               # +0x0c: str w9, [x29, #stack_off]
            _enc_b(isl + 0x10, re_zv.BK4_WRITE_FN),     # +0x10: b 0x353ed90
        ]
        raw = _pack_words(words)
        assert len(list(md.disasm(raw, isl))) == len(words)
        blob.extend(raw)
        cursor += len(raw)
        hooks.append({"name": name, "hook_va": hook_va, "island_va": isl, "island_size": len(raw), "link": True})

    def emit_pu_direct_store_clamp(name: str, hook_va: int, val_reg: int, ret_va: int) -> None:
        nonlocal cursor
        isl = cursor
        words = [
            _enc_mov_w(9, val_reg),                     # +0x00: mov w9, wVal
            _enc_cmp_w_imm(9, 1),                       # +0x04: cmp w9, #1
            _enc_b_cond(isl + 0x08, isl + 0x10, COND_LS),  # +0x08: b.ls +0x10
            _enc_movz_w(9, 1),                          # +0x0c: mov w9, #1
            _enc_str_w(9, 0, 0),                        # +0x10: str w9, [x0]
            _enc_b(isl + 0x14, ret_va),                 # +0x14: b ret_va
        ]
        raw = _pack_words(words)
        assert len(list(md.disasm(raw, isl))) == len(words)
        blob.extend(raw)
        cursor += len(raw)
        hooks.append({"name": name, "hook_va": hook_va, "island_va": isl, "island_size": len(raw), "link": False})

    def emit_shared_pu_helper_clamp(name: str, hook_va: int, ret_va: int) -> None:
        """For 0x1d302d8 (0x1d302fc) & 0x1d301e4 (0x1d30208): [x0, #0x10] == prmid, str w2, [x1]."""
        nonlocal cursor
        isl = cursor
        words = [
            _enc_ldr_w(9, 0, 0x10),                     # +0x00: ldr w9, [x0, #0x10]
            _enc_cmp_w_imm(9, 0x569),                   # +0x04: cmp w9, #0x569
            _enc_b_cond(isl + 0x08, isl + 0x18, COND_NE),  # +0x08: b.ne store
            _enc_cmp_w_imm(2, 1),                       # +0x0c: cmp w2, #1
            _enc_b_cond(isl + 0x10, isl + 0x18, COND_LS),  # +0x10: b.ls store
            _enc_movz_w(2, 1),                          # +0x14: mov w2, #1
            _enc_str_w(2, 1, 0),                        # +0x18: str w2, [x1]
            _enc_b(isl + 0x1c, ret_va),                 # +0x1c: b ret_va
        ]
        raw = _pack_words(words)
        assert len(list(md.disasm(raw, isl))) == len(words)
        blob.extend(raw)
        cursor += len(raw)
        hooks.append({"name": name, "hook_va": hook_va, "island_va": isl, "island_size": len(raw), "link": False})

    def emit_shared_mr_bk4_clamp(name: str, hook_va: int) -> None:
        """For 0x2e4064c (0x2e40680): [x19, #0x10] == prmid, w20 == val, [x29, #0x2c] == bk4 buf."""
        nonlocal cursor
        isl = cursor
        words = [
            _enc_ldr_w(9, 19, 0x10),                    # +0x00: ldr w9, [x19, #0x10]
            _enc_cmp_w_imm(9, 0x569),                   # +0x04: cmp w9, #0x569
            _enc_b_cond(isl + 0x08, isl + 0x1c, COND_NE),  # +0x08: b.ne call_bk4
            _enc_cmp_w_imm(20, 1),                      # +0x0c: cmp w20, #1
            _enc_b_cond(isl + 0x10, isl + 0x1c, COND_LS),  # +0x10: b.ls call_bk4
            _enc_movz_w(9, 1),                          # +0x14: mov w9, #1
            _enc_str_w(9, 29, 0x2C),                    # +0x18: str w9, [x29, #0x2c]
            _enc_b(isl + 0x1c, re_zv.BK4_WRITE_FN),     # +0x1c: b 0x353ed90
        ]
        raw = _pack_words(words)
        assert len(list(md.disasm(raw, isl))) == len(words)
        blob.extend(raw)
        cursor += len(raw)
        hooks.append({"name": name, "hook_va": hook_va, "island_va": isl, "island_size": len(raw), "link": True})

    def emit_shared_mr_pu_clamp(name: str, hook_va: int, ret_va: int) -> None:
        """For 0x2e4064c (0x2e4068c): [x19, #0x10] == prmid, str min(w20,1), [x0] without altering w20."""
        nonlocal cursor
        isl = cursor
        words = [
            _enc_mov_w(9, 20),                          # +0x00: mov w9, w20
            _enc_ldr_w(10, 19, 0x10),                   # +0x04: ldr w10, [x19, #0x10]
            _enc_cmp_w_imm(10, 0x569),                  # +0x08: cmp w10, #0x569
            _enc_b_cond(isl + 0x0c, isl + 0x1c, COND_NE),  # +0x0c: b.ne store
            _enc_cmp_w_imm(9, 1),                       # +0x10: cmp w9, #1
            _enc_b_cond(isl + 0x14, isl + 0x1c, COND_LS),  # +0x14: b.ls store
            _enc_movz_w(9, 1),                          # +0x18: mov w9, #1
            _enc_str_w(9, 0, 0),                        # +0x1c: str w9, [x0]
            _enc_b(isl + 0x20, ret_va),                 # +0x20: b ret_va
        ]
        raw = _pack_words(words)
        assert len(list(md.disasm(raw, isl))) == len(words)
        blob.extend(raw)
        cursor += len(raw)
        hooks.append({"name": name, "hook_va": hook_va, "island_va": isl, "island_size": len(raw), "link": False})

    def emit_step8_snapshot_override(name: str, hook_va: int, log_off: int, iso_off: int, ret_va: int) -> None:
        """If [x19, #log_off] in {2, 3}, lock w0 to ISO 800 (7) or ISO 12800 (19) from Base ISO RAM."""
        nonlocal cursor
        isl = cursor
        base_iso_va = 0x7E4B0F8
        words = [
            _enc_ldr_w(9, 19, log_off),                 # +0x00: ldr w9, [x19, #log_off]
            _enc_cmp_w_imm(9, 2),                       # +0x04: cmp w9, #2
            _enc_b_cond(isl + 0x08, isl + 0x14, COND_EQ),  # +0x08: b.eq override
            _enc_cmp_w_imm(9, 3),                       # +0x0c: cmp w9, #3
            _enc_b_cond(isl + 0x10, isl + 0x2c, COND_NE),  # +0x10: b.ne store
            _enc_adrp(isl + 0x14, 10, base_iso_va),     # +0x14: adrp x10, 0x7e4b000
            _enc_ldr_w(10, 10, base_iso_va & 0xFFF),    # +0x18: ldr w10, [x10, #0xf8]
            _enc_movz_w(0, re_zv.ISO_ENUM_800),         # +0x1c: mov w0, #7 (ISO 800)
            _enc_movz_w(11, re_zv.ISO_ENUM_12800),      # +0x20: mov w11, #19 (ISO 12800)
            _enc_cmp_w_imm(10, 1),                      # +0x24: cmp w10, #1
            _enc_csel_w(0, 11, 0, COND_EQ),             # +0x28: csel w0, w11, w0, eq
            _enc_str_w(0, 19, iso_off),                 # +0x2c: str w0, [x19, #iso_off]
            _enc_b(isl + 0x30, ret_va),                 # +0x30: b ret_va
        ]
        raw = _pack_words(words)
        assert len(list(md.disasm(raw, isl))) == len(words)
        blob.extend(raw)
        cursor += len(raw)
        hooks.append({"name": name, "hook_va": hook_va, "island_va": isl, "island_size": len(raw), "link": False})

    # Emit all 12 islands
    emit_bk4_direct_call_clamp("bk4_clamp_2726efc", 0x2726F70, 21, 0x6C)
    emit_pu_direct_store_clamp("pu_clamp_2726efc", 0x2726F7C, 21, 0x2726F80)
    emit_bk4_direct_call_clamp("bk4_clamp_2b140f4", 0x2B14170, 19, 0x3C)
    emit_pu_direct_store_clamp("pu_clamp_2b140f4", 0x2B1417C, 19, 0x2B14180)
    emit_bk4_direct_call_clamp("bk4_clamp_1d3030c", 0x1D3036C, 19, 0x3C)
    emit_pu_direct_store_clamp("pu_clamp_1d3030c", 0x1D30378, 19, 0x1D3037C)
    emit_shared_pu_helper_clamp("pu_clamp_1d302d8", 0x1D302FC, 0x1D30300)
    emit_shared_pu_helper_clamp("pu_clamp_1d301e4", 0x1D30208, 0x1D3020C)
    emit_shared_mr_bk4_clamp("bk4_clamp_2e4064c", 0x2E40680)
    emit_shared_mr_pu_clamp("pu_clamp_2e4064c", 0x2E4068C, 0x2E40690)
    emit_step8_snapshot_override("step8_seq_set_iso_speed_rate", 0x307F0A4, 0x3C, 0x50, 0x307F0A8)
    emit_step8_snapshot_override("step8_seq_set_manual_exposure", 0x307E948, 0x58, 0x68, 0x307E94C)

    assert cursor <= CAVE_LIMIT, f"Cave overflow: {hex(cursor)} > {hex(CAVE_LIMIT)}"
    return bytes(blob), hooks


def collect_haita_runtime_targets(zv) -> list[dict]:
    """Return exact 76 static boot-inhibited (pid, nid, cnt_va, flag_va) tuples mirroring 0x02516c18."""
    # Exact (val, nid) descriptor tables verified from appFw.so .rodata & 0x3c592b0
    specs = [
        (0x569, 0x3C57388, 4, False),   # parent nid 812 is supported at boot; only vals 2, 3 inhibited
        (0x620, 0x3C573A8, 3, True),    # parent nid 816 + vals 0..2
        (0x621, 0x3C40D80, 6, True),    # parent nid 1300 + vals 8..13
        (0x622, 0x3C40BA0, 26, True),   # parent nid 1297 + vals 0..25
        (0x623, 0x3C40C70, 14, True),   # parent nid 1298 + vals 0..13
        (0x624, 0x3C40CE0, 20, True),   # parent nid 1299 + vals 6..25
    ]
    pid_set = {s[0] for s in specs}
    pid_to_nid: dict[int, int] = {}
    for a in range(0x3C4B000, 0x3C59000, 8):
        pr = zv.u32(a)
        nid = zv.u32(a + 4)
        if pr in pid_set and nid < 5000:
            pid_to_nid[pr] = nid

    static_nids: list[dict] = []
    seen_nids: set[int] = set()

    def add_entry(pid: int, nid: int, is_parent: bool, val: int, flag_va: int) -> None:
        assert nid not in seen_nids, f"Duplicate nid {nid}"
        seen_nids.add(nid)
        cnt_va = re_zv.HAITA_CNT_BASE + nid * 4
        assert re_zv.DATA_START <= cnt_va and cnt_va + 4 <= re_zv.BSS_VMA_END, (
            f"cnt_va {hex(cnt_va)} out of range for nid {nid}"
        )
        assert re_zv.DATA_START <= flag_va and flag_va + 1 <= re_zv.BSS_VMA_END, (
            f"flag_va {hex(flag_va)} out of range for nid {nid}"
        )
        static_nids.append({
            "pid": pid,
            "nid": nid,
            "is_parent": is_parent,
            "val": val,
            "cnt_va": cnt_va,
            "flag_va": flag_va,
        })

    for pid, arr_va, cnt, parent_inhibited in specs:
        info_ptr = zv.ptr(re_zv.HAITA_BSS_TABLE + pid * 16 + 8)
        bss_va = zv.ptr(info_ptr)
        bss_len = zv.u32(info_ptr + 8)
        pnid = pid_to_nid[pid]
        pk = zv.u32(0x3C592B0 + pnid * 8)
        pv = zv.u32(0x3C592B0 + pnid * 8 + 4)
        assert pk == 0 and pv == pid, f"Parent nid {pnid} mismatch: ({pk}, {hex(pv)})"

        if parent_inhibited:
            add_entry(pid, pnid, True, -1, bss_va)

        for i in range(cnt):
            val = zv.u32(arr_va + i * 8)
            nid = zv.u32(arr_va + i * 8 + 4)
            vk = zv.u32(0x3C592B0 + nid * 8)
            vv = zv.u32(0x3C592B0 + nid * 8 + 4)
            assert vk == 4 and vv == val, f"Value nid {nid} mismatch for pid {hex(pid)}: ({vk}, {vv}) != (4, {val})"
            assert 1 + val < bss_len + 1 and (1 + val) <= bss_len, (
                f"flag offset 1+{val} exceeds bss_len {bss_len} for pid {hex(pid)}"
            )
            if pid == 0x569 and zv.u8(0x4565220 + val) != 0:
                continue  # val=0 (Off) & val=1 (Flexible ISO) are supported at boot
            add_entry(pid, nid, False, val, bss_va + 1 + val)

    assert len(static_nids) == 76, f"Expected 76 static boot-inhibited NIDs, got {len(static_nids)}"
    return static_nids


def emit_header(
    out_path: Path,
    cave_expected: bytes,
    cave_patch: bytes,
    hooks: list[dict],
    ui_patches: list[dict],
    pred_patches: list[dict],
    static_nids: list[dict],
    zv,
) -> None:
    lines = [
        "/* Auto-generated by gen_zv_cineei.py -- DO NOT EDIT BY HAND. */",
        "#ifndef EXPECTED_AP_CINEEI_ZV_V1_H",
        "#define EXPECTED_AP_CINEEI_ZV_V1_H",
        "",
        f'#define CINEEI_FW_SHA256 "{re_zv.ZV_SHA256}"',
        f"#define CINEEI_CAVE_VA   0x{CAVE_VA:08x}ULL",
        f"#define CINEEI_CAVE_SIZE {len(cave_patch)}U",
        f"#define CINEEI_CAVE_LIMIT 0x{CAVE_LIMIT:08x}ULL",
        f"#define CINEEI_BSS_UNDO_VA 0x{BSS_UNDO_VA:08x}ULL",
        f"#define CINEEI_BSS_UNDO_SIZE {BSS_UNDO_SIZE}U",
        "#define CINEEI_RAM_LOG_VA 0x07e496e0ULL",
        "#define CINEEI_RAM_BASE_ISO_VA 0x07e4b0f8ULL",
        "#define CINEEI_RX_END    0x04afb000ULL",
        "#define CINEEI_RELRO_START 0x04b0a000ULL",
        "#define CINEEI_RELRO_END 0x0567d000ULL",
        "#define CINEEI_DATA_START 0x0567d000ULL",
        "#define CINEEI_BSS_END   0x09692000ULL",
        "",
        "struct cineei_hook_site {",
        "    u64 va;",
        "    u32 expected_insn;",
        "    u32 patch_insn;",
        "};",
        "",
        "struct cineei_byte_site {",
        "    u64 va;",
        "    u8 expected;",
        "    u8 patch;",
        "};",
        "",
        "struct cineei_u64_site {",
        "    u64 va;",
        "    u64 expected;",
        "    u64 patch;",
        "};",
        "",
        "struct cineei_static_nid {",
        "    u64 cnt_va;",
        "    u64 flag_va;",
        "    u16 pid;",
        "    u16 nid;",
        "};",
        "",
    ]

    def fmt_u8_array(name: str, data: bytes) -> None:
        lines.append(f"static const u8 {name}[{len(data)}] = {{")
        for i in range(0, len(data), 16):
            chunk = ", ".join(f"0x{b:02x}" for b in data[i : i + 16])
            lines.append(f"    {chunk},")
        lines.append("};")
        lines.append("")

    fmt_u8_array("CINEEI_CAVE_EXPECTED", cave_expected)
    fmt_u8_array("CINEEI_CAVE_PATCH", cave_patch)

    lines.append(f"#define CINEEI_HOOK_COUNT {len(hooks)}U")
    lines.append("static const struct cineei_hook_site CINEEI_HOOKS[CINEEI_HOOK_COUNT] = {")
    for h in hooks:
        va = h["hook_va"]
        exp_insn = zv.u32(va)
        pat_insn = _enc_bl(va, h["island_va"]) if h["link"] else _enc_b(va, h["island_va"])
        lines.append(f"    {{ 0x{va:08x}ULL, 0x{exp_insn:08x}U, 0x{pat_insn:08x}U }}, /* {h['name']} */")
    lines.append("};")
    lines.append("")

    lines.append(f"#define CINEEI_UI_COUNT {len(ui_patches)}U")
    lines.append("static const struct cineei_byte_site CINEEI_UI_BYTES[CINEEI_UI_COUNT] = {")
    for u in ui_patches:
        va = int(u["va"], 16)
        exp_b = int(u["expected"], 16)
        pat_b = int(u["patch"], 16)
        lines.append(f"    {{ 0x{va:08x}ULL, 0x{exp_b:02x}U, 0x{pat_b:02x}U }}, /* {u['desc']} */")
    lines.append("};")
    lines.append("")

    lines.append(f"#define CINEEI_PRED_COUNT {len(pred_patches)}U")
    lines.append("static const struct cineei_u64_site CINEEI_PREDS[CINEEI_PRED_COUNT] = {")
    for p in pred_patches:
        va = int(p["va"], 16)
        exp_q = struct.unpack("<Q", bytes.fromhex(p["expected"]))[0]
        pat_q = struct.unpack("<Q", bytes.fromhex(p["patch"]))[0]
        lines.append(f"    {{ 0x{va:08x}ULL, 0x{exp_q:016x}ULL, 0x{pat_q:016x}ULL }}, /* pid {p['pid']} */")
    lines.append("};")
    lines.append("")

    lines.append(f"#define CINEEI_STATIC_NID_COUNT {len(static_nids)}U")
    lines.append("static const struct cineei_static_nid CINEEI_STATIC_NIDS[CINEEI_STATIC_NID_COUNT] = {")
    for e in static_nids:
        role = "parent" if e["is_parent"] else f"val={e['val']}"
        lines.append(
            f"    {{ 0x{e['cnt_va']:08x}ULL, 0x{e['flag_va']:08x}ULL, 0x{e['pid']:04x}U, {e['nid']}U }}, /* {role} */"
        )
    lines.append("};")
    lines.append("")
    lines.append("#endif /* EXPECTED_AP_CINEEI_ZV_V1_H */")
    out_path.write_text("\n".join(lines) + "\n")


def main() -> int:
    appfw_path = (
        (Path(os.environ["SONY_FW_DIR"]) / "appFw.so")
        if os.environ.get("SONY_FW_DIR")
        else re_zv.ZV_APPFW_PATH
    )
    digest = hashlib.sha256(appfw_path.read_bytes()).hexdigest()
    assert digest == re_zv.ZV_SHA256
    zv = re_zv.AppElf(str(appfw_path))

    cave_meta = re_zv.check_rela_cave(zv)
    ui_patches = re_zv.collect_ui_col13_patches(zv)
    pred_patches, _ = re_zv.collect_haita_pred_patches(zv)
    hardened_pids = {0x569, 0x620, 0x621, 0x622, 0x623, 0x624}
    pred_patches = [p for p in pred_patches if int(p["pid"], 16) in hardened_pids]
    bk4_hooks = re_zv.verify_bk4_sites(zv)
    layer3 = re_zv.verify_layer3_sites(zv)

    cave_patch, hooks = build_islands()
    cave_off = zv.offset(CAVE_VA)
    cave_expected = zv.data[cave_off : cave_off + len(cave_patch)]

    static_nids = collect_haita_runtime_targets(zv)

    hook_records = []
    for h in hooks:
        va = h["hook_va"]
        pat_insn = _enc_bl(va, h["island_va"]) if h["link"] else _enc_b(va, h["island_va"])
        hook_records.append({
            "name": h["name"],
            "va": hex(va),
            "island_va": hex(h["island_va"]),
            "island_size": h["island_size"],
            "link": h["link"],
            "expected": zv.data[zv.offset(va) : zv.offset(va) + 4].hex(),
            "patch": struct.pack("<I", pat_insn).hex(),
        })

    design = {
        "name": "cineei_zv_202",
        "target": {
            "model": "ILCE-ZV-E1",
            "firmware": "2.02",
            "binary": "firmwares/zve1/ghidra_targets/appFw.so",
            "sha256": digest,
        },
        "safety": {
            "volatile_ram_only": True,
            "bk4_clamped_max": 1,
            "emmc_or_nvram_writes": 0,
            "drm_or_license_patches": 0,
        },
        "reservations": {
            **cave_meta,
            "cave_used_bytes": len(cave_patch),
            "disjoint_from": {
                "shutter_angle_cave": "0x17d2000..0x17d3fff",
                "shutter_angle_bss": "0x09691f00..0x09691fff",
                "lcdcycle_zv_v1_cave": "0x17d5fe8..0x17d65bf",
                "lcdcycle_zv_v1_hook": "0x1f7c61c",
            },
        },
        "cave": {
            "va": hex(CAVE_VA),
            "size": len(cave_patch),
            "expected_hex": cave_expected.hex(),
            "patch_hex": cave_patch.hex(),
        },
        "hooks": hook_records,
        "ui_col13_patches": ui_patches,
        "haita_pred_patches": pred_patches,
        "haita_runtime": {
            "static_nids": [
                {
                    "pid": hex(e["pid"]),
                    "nid": e["nid"],
                    "is_parent": e["is_parent"],
                    "val": e["val"],
                    "cnt_va": hex(e["cnt_va"]),
                    "flag_va": hex(e["flag_va"]),
                }
                for e in static_nids
            ],
        },
        "verified_re": {"bk4_hooks": bk4_hooks, "layer3": layer3},
    }

    json_text = json.dumps(design, indent=2) + "\n"
    design_dir = os.environ.get("STUDIO_DESIGNS_DIR")
    out_paths = (
        [Path(design_dir) / "cineei_zv_202.json"]
        if design_dir
        else [
            REPO_ROOT / "docs" / "designs" / "cineei_zv_202.json",
            STUDIO_ROOT / "designs" / "cineei_zv_202.json",
        ]
    )
    for p in out_paths:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json_text)

    hdr_path = STUDIO_SRC / "expected_ap_cineei_zv_v1.h"
    emit_header(hdr_path, cave_expected, cave_patch, hooks, ui_patches, pred_patches, static_nids, zv)

    print(json.dumps({
        "cave_used_bytes": len(cave_patch),
        "hooks": len(hook_records),
        "ui_col13": len(ui_patches),
        "haita_preds": len(pred_patches),
        "haita_static_nids": len(static_nids),
    }))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

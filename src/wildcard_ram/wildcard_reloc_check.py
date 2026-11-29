#!/usr/bin/env python3
"""
Pre-link (.o) and post-link (.so) AArch64 ELF relocation & safety checker.

Enforces:
  1. Zero absolute relocations in ET_REL (.o) SHF_ALLOC-targeting SHT_RELA sections
     and ET_DYN (.so) .rela.dyn/.rela.plt:
     - R_AARCH64_ABS64 (257), R_AARCH64_ABS32 (258), R_AARCH64_ABS16 (259)
     - R_AARCH64_MOVW_UABS_G0..G3 (263..269)
     - R_AARCH64_MOVW_SABS_G0..G2 (270..272)
  2. Binary size strictly < 65,520 bytes (MAX_BINARY_BYTES from reloc_guard).
  3. Zero pwrite64 syscalls (svc #0 preceded by mov w8, #68) and zero flash paths.
  4. Compiler comment check ("clang version 18.1.6") and shared reloc_guard checks.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.common.reloc_guard import (  # noqa: E402
    ELF_MAGIC,
    ELFCLASS64,
    ELFDATA2LSB,
    EM_AARCH64,
    ET_DYN,
    ET_REL,
    MAX_BINARY_BYTES,
    MAX_GUARD_BYTES,
    SHF_ALLOC,
    SHT_RELA,
    assert_no_abs_relocs,
    check_guard_caps,
)

EXTENDED_FORBIDDEN_AARCH64_RELOCS: dict[int, str] = {
    257: "R_AARCH64_ABS64",
    258: "R_AARCH64_ABS32",
    259: "R_AARCH64_ABS16",
    263: "R_AARCH64_MOVW_UABS_G0",
    264: "R_AARCH64_MOVW_UABS_G0_NC",
    265: "R_AARCH64_MOVW_UABS_G1",
    266: "R_AARCH64_MOVW_UABS_G1_NC",
    267: "R_AARCH64_MOVW_UABS_G2",
    268: "R_AARCH64_MOVW_UABS_G2_NC",
    269: "R_AARCH64_MOVW_UABS_G3",
    270: "R_AARCH64_MOVW_SABS_G0",
    271: "R_AARCH64_MOVW_SABS_G1",
    272: "R_AARCH64_MOVW_SABS_G2",
}

FORBIDDEN_FLASH_TOKENS: tuple[bytes, ...] = (
    b"nflasha",
    b"/dev/nflash",
    b"boot0",
    b"boot1",
    b"BACKUP.BIN",
    b"BODYDATA.DAT",
)

# Linux AArch64 SYS_pwrite64 = 68 (0x44); mov w8, #68 = 0x52800888, mov x8, #68 = 0xd2800888
MOV_W8_68 = 0x52800888
MOV_X8_68 = 0xD2800888
SVC_0 = 0xD4000001


def _parse_elf64_sections(data: bytes) -> tuple[int, list[dict[str, Any]]]:
    if len(data) < 64 or data[:4] != ELF_MAGIC:
        raise ValueError("Not a valid ELF binary")
    if data[4] != ELFCLASS64 or data[5] != ELFDATA2LSB:
        raise ValueError("Expected 64-bit little-endian ELF")
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if e_machine != EM_AARCH64:
        raise ValueError(f"Expected EM_AARCH64 ({EM_AARCH64}), got {e_machine}")
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    sections: list[dict[str, Any]] = []
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        fields = struct.unpack_from("<IIQQQQIIQQ", data, off)
        sections.append(
            {
                "idx": idx,
                "name_off": fields[0],
                "type": fields[1],
                "flags": fields[2],
                "addr": fields[3],
                "offset": fields[4],
                "size": fields[5],
                "link": fields[6],
                "info": fields[7],
                "entsize": fields[9],
                "name": "",
            }
        )
    if e_shstrndx < len(sections):
        shstr = sections[e_shstrndx]
        blob = data[shstr["offset"] : shstr["offset"] + shstr["size"]]
        for sec in sections:
            no = sec["name_off"]
            end = blob.find(b"\x00", no)
            sec["name"] = blob[no:end].decode("ascii", "replace") if end >= 0 else ""
    return e_type, sections


def inspect_prelink_or_shared(path: str | Path, *, max_bytes: int | None = MAX_BINARY_BYTES) -> dict[str, Any]:
    """Inspect an AArch64 .o (ET_REL) or .so (ET_DYN) for forbidden abs/movw relocs and safety violations."""
    p = Path(path)
    data = p.read_bytes()
    size = len(data)
    if max_bytes is not None and size >= max_bytes:
        raise AssertionError(f"{p.name} size {size} >= limit {max_bytes}")

    e_type, sections = _parse_elf64_sections(data)
    if e_type not in (ET_REL, ET_DYN):
        raise ValueError(f"{p.name}: expected ET_REL or ET_DYN, got {e_type}")

    forbidden_hits: list[dict[str, Any]] = []
    reloc_total = 0
    for sec in sections:
        if sec["type"] != SHT_RELA:
            continue
        if e_type == ET_REL:
            target_idx = sec["info"]
            target_alloc = (
                0 <= target_idx < len(sections) and bool(sections[target_idx]["flags"] & SHF_ALLOC)
            )
            if not target_alloc:
                continue
        else:
            if not (sec["flags"] & SHF_ALLOC):
                continue

        entsize = sec["entsize"] or 24
        off = sec["offset"]
        end = off + sec["size"]
        for cur in range(off, end, entsize):
            r_offset, r_info, r_addend = struct.unpack_from("<QQq", data, cur)
            rtype = r_info & 0xFFFFFFFF
            reloc_total += 1
            if rtype in EXTENDED_FORBIDDEN_AARCH64_RELOCS:
                forbidden_hits.append(
                    {
                        "section": sec["name"],
                        "r_offset": r_offset,
                        "r_type": EXTENDED_FORBIDDEN_AARCH64_RELOCS[rtype],
                        "r_addend": r_addend,
                    }
                )

    if forbidden_hits:
        detail = ", ".join(
            f"{h['section']}@{h['r_offset']:#x}:{h['r_type']}" for h in forbidden_hits
        )
        raise AssertionError(f"{p.name}: forbidden AArch64 relocations: {detail}")

    # Zero flash tokens
    low_data = data.lower()
    for tok in FORBIDDEN_FLASH_TOKENS:
        if tok.lower() in low_data:
            raise AssertionError(f"{p.name}: forbidden flash token {tok!r} present in binary")

    # Zero pwrite64 syscall sequences in executable code (4-instruction lookback)
    pwrite_hits: list[int] = []
    for sec in sections:
        if sec["name"] == ".text":
            tb = data[sec["offset"] : sec["offset"] + sec["size"]]
            for i in range(4, len(tb), 4):
                insn = struct.unpack_from("<I", tb, i)[0]
                if insn == SVC_0:
                    for back in range(i - 4, max(-1, i - 20), -4):
                        prev = struct.unpack_from("<I", tb, back)[0]
                        if prev == SVC_0 or prev == 0xD65F03C0:  # previous svc or ret
                            break
                        if prev in (MOV_W8_68, MOV_X8_68):
                            pwrite_hits.append(sec["addr"] + i)
                            break
    if pwrite_hits:
        raise AssertionError(f"{p.name}: forbidden pwrite64 syscall found at {[hex(a) for a in pwrite_hits]}")

    comment_ok = False
    for sec in sections:
        if sec["name"] == ".comment":
            c = data[sec["offset"] : sec["offset"] + sec["size"]]
            if b"clang version 18.1.6" in c:
                comment_ok = True

    if e_type == ET_DYN:
        assert_no_abs_relocs(p, max_bytes=max_bytes)

    return {
        "path": str(p),
        "size": size,
        "e_type": "ET_REL" if e_type == ET_REL else "ET_DYN",
        "alloc_rela_count": reloc_total,
        "forbidden_relocs": forbidden_hits,
        "pwrite64_hits": pwrite_hits,
        "clang_18_1_6": comment_ok,
    }


def verify_source_guards(path: str | Path) -> list[str]:
    """Verify source/header guard array sizes are <= MAX_GUARD_BYTES (16 bytes)."""
    return check_guard_caps(path, max_guard_bytes=MAX_GUARD_BYTES)

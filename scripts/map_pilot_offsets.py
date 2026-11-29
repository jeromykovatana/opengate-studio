#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fail-closed Pilot A6700 -> BIONZ XR AP offset mapper.

Static/offline research only. Exact data signatures, normalized AArch64 code
signatures, and GOT pointer targets are evidence for manual/emulated review;
they are never live-write approval.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from capstone.arm64 import (
    ARM64_INS_ADR, ARM64_INS_ADRP, ARM64_INS_B, ARM64_INS_BL,
    ARM64_INS_CBNZ, ARM64_INS_CBZ, ARM64_INS_LDR, ARM64_INS_LDRSW,
    ARM64_INS_TBNZ, ARM64_INS_TBZ,
)

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "research/Pilot"
SOURCES = [
    PILOT / "modules/menu_ui/pilot_menu_ui.c",
    PILOT / "modules/menu_ui/pilot_ui_navigation.inc",
    PILOT / "modules/menu_ui/pilot_ui_option_2a7.inc",
    PILOT / "modules/menu_ui/pilot_ui_busy_260.inc",
    PILOT / "modules/menu_ui/pilot_lv_text_widget.inc",
    PILOT / "modules/pilot_canvas/canvas_text.c",
    PILOT / "modules/pilot_canvas/canvas_panel.c",
]
DEFINE = re.compile(r"^#define\s+(APPFW_[A-Z0-9_]+)\s+(0x[0-9A-Fa-f]+)(?:ull|ULL|u|U)?", re.M)
EXPECTED_A6700 = "e65fd595052be5d0e98ce8000dfcb94f90a2f8309de70ef140375052009b0ef3"
EXPECTED_ZVE1 = "88146fa5f5844b45de9f20ab5f1750aa6e821e10658af37f88ce7d4d76a833f8"


@dataclass(frozen=True)
class Segment:
    offset: int
    va: int
    filesz: int
    memsz: int
    flags: int


class ElfImage:
    def __init__(self, path: Path, expected_sha: str):
        self.path = path
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        if self.sha256 != expected_sha:
            raise ValueError(f"{path}: SHA-256 {self.sha256} != {expected_sha}")
        if self.data[:4] != b"\x7fELF" or self.data[4:6] != b"\x02\x01":
            raise ValueError(f"{path}: expected little-endian ELF64")
        phoff = struct.unpack_from("<Q", self.data, 0x20)[0]
        phentsize, phnum = struct.unpack_from("<HH", self.data, 0x36)
        self.segments: list[Segment] = []
        for index in range(phnum):
            pt, flags, off, va, _pa, filesz, memsz, _align = struct.unpack_from(
                "<IIQQQQQQ", self.data, phoff + index * phentsize
            )
            if pt == 1:
                self.segments.append(Segment(off, va, filesz, memsz, flags))

    def file_offset(self, va: int, size: int = 1) -> int | None:
        for seg in self.segments:
            if seg.va <= va and va + size <= seg.va + seg.filesz:
                return seg.offset + va - seg.va
        return None

    def read(self, va: int, size: int) -> bytes | None:
        off = self.file_offset(va, size)
        return None if off is None else self.data[off:off + size]

    def pointer(self, va: int) -> int | None:
        raw = self.read(va, 8)
        return None if raw is None else struct.unpack("<Q", raw)[0]

    def relocation_symbols(self) -> dict[int, str]:
        """Map GOT/PLT virtual addresses to dynamic symbol names."""
        if hasattr(self, "_relocations"):
            return self._relocations
        self._relocations: dict[int, str] = {}
        shoff = struct.unpack_from("<Q", self.data, 0x28)[0]
        shentsize, shnum = struct.unpack_from("<HH", self.data, 0x3A)
        sections = [struct.unpack_from("<IIQQQQIIQQ", self.data, shoff + i * shentsize) for i in range(shnum)]
        for sec in sections:
            if sec[1] != 11:  # SHT_DYNSYM
                continue
            strings = sections[sec[6]]
            strtab = self.data[strings[4]:strings[4] + strings[5]]
            symbols: list[str] = []
            entsize = sec[9] or 24
            for pos in range(sec[4], sec[4] + sec[5], entsize):
                name_off = struct.unpack_from("<I", self.data, pos)[0]
                end = strtab.find(b"\0", name_off)
                symbols.append(strtab[name_off:end].decode("utf-8", "replace"))
            for other in sections:
                if other[1] != 4 or other[6] != sections.index(sec):  # SHT_RELA -> this dynsym
                    continue
                rentsize = other[9] or 24
                for pos in range(other[4], other[4] + other[5], rentsize):
                    address, info, _addend = struct.unpack_from("<QQq", self.data, pos)
                    symbol_index = info >> 32
                    if 0 < symbol_index < len(symbols) and symbols[symbol_index]:
                        self._relocations[address] = symbols[symbol_index]
        return self._relocations


def normalize_word(word: int, insn) -> int:
    """Mask only PC-relative immediates; preserve opcodes/registers/shape."""
    if insn.id in (ARM64_INS_B, ARM64_INS_BL):
        return word & 0xFC000000
    if insn.id in (ARM64_INS_ADR, ARM64_INS_ADRP):
        return word & 0x9F00001F
    if insn.id in (ARM64_INS_CBNZ, ARM64_INS_CBZ, ARM64_INS_TBNZ, ARM64_INS_TBZ):
        return word & 0x7F00001F
    if insn.id in (ARM64_INS_LDR, ARM64_INS_LDRSW) and insn.operands and insn.operands[0].type == 1:
        # Capstone register operand type is 1. Literal LDR has no base register.
        if len(insn.operands) == 2 and insn.operands[1].type == 2:
            return word & 0x3B00001F
    if insn.mnemonic == "b" and insn.op_str.startswith("0x"):
        return word & 0xFC000000
    return word


def code_signature(image: ElfImage, va: int, instructions: int = 8) -> tuple[list[int], list[int]] | None:
    raw = image.read(va, instructions * 4)
    if raw is None:
        return None
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    md.detail = True
    decoded = list(md.disasm(raw, va))
    if len(decoded) != instructions or any(insn.size != 4 for insn in decoded):
        return None
    words = list(struct.unpack(f"<{instructions}I", raw))
    return words, [normalize_word(word, insn) for word, insn in zip(words, decoded)]


def all_offsets(data: bytes, needle: bytes, limit: int = 10000) -> list[int]:
    result: list[int] = []
    start = 0
    while len(result) < limit:
        found = data.find(needle, start)
        if found < 0:
            break
        result.append(found)
        start = found + 1
    return result


def file_backed_candidates(image: ElfImage, file_offsets: list[int]) -> list[int]:
    candidates: list[int] = []
    for off in file_offsets:
        for seg in image.segments:
            if seg.offset <= off and off + 4 <= seg.offset + seg.filesz:
                candidates.append(seg.va + off - seg.offset)
                break
    return candidates


def map_code(source: ElfImage, target: ElfImage, va: int) -> tuple[str, list[int], list[int]]:
    signature = code_signature(source, va)
    if signature is None:
        return "unresolved", [], []
    words, normalized = signature
    direct = file_backed_candidates(target, all_offsets(target.data, struct.pack("<8I", *words), 100))
    if direct:
        return "exact_code", direct, []
    anchor_options: list[tuple[int, int, list[int]]] = []
    for index, word in enumerate(words):
        if word == normalized[index]:
            offsets = all_offsets(target.data, struct.pack("<I", word), 2000)
            if offsets:
                anchor_options.append((len(offsets), index, offsets))
    if not anchor_options:
        return "unresolved", [], []
    _, anchor_index, anchors = min(anchor_options, key=lambda item: item[0])
    candidates: list[int] = []
    for off in anchors:
        start = off - anchor_index * 4
        if start < 0 or start + 32 > len(target.data):
            continue
        target_words = struct.unpack_from("<8I", target.data, start)
        target_va_list = file_backed_candidates(target, [start])
        if not target_va_list:
            continue
        target_va = target_va_list[0]
        target_signature = code_signature(target, target_va)
        if target_signature is None:
            continue
        if target_signature[1] == normalized:
            candidates.append(target_va)
    return "normalized_code", sorted(set(candidates)), []


def is_pointer_symbol(name: str) -> bool:
    return "GOT" in name or "VTABLE_UPDATE" in name


def is_code_symbol(name: str) -> bool:
    data_tokens = ("TABLE", "DESC", "LAYOUT", "ITEMS", "TREE", "TYPE")
    return not any(token in name for token in data_tokens)


def collect_symbols() -> dict[str, dict]:
    symbols: dict[str, dict] = {}
    for source in SOURCES:
        text = source.read_text(encoding="utf-8")
        for name, value in DEFINE.findall(text):
            va = int(value, 16)
            if va < 0x100000 or name.endswith("SIZE"):
                continue
            symbols[name] = {"va": va, "source": str(source.relative_to(ROOT))}
    return symbols


def map_symbols(source: ElfImage, target: ElfImage) -> dict:
    output: dict[str, object] = {
        "scope": "static candidates only; manual/emulated review and read-only CT6 required",
        "source": {"path": str(source.path), "sha256": source.sha256},
        "target": {"path": str(target.path), "sha256": target.sha256},
        "symbols": {},
    }
    results: dict[str, dict] = output["symbols"]  # type: ignore[assignment]
    for name, info in sorted(collect_symbols().items()):
        va = info["va"]
        base = {"source_va": f"0x{va:x}", "source_file": info["source"]}
        if source.file_offset(va) is None:
            results[name] = {**base, "status": "runtime_only", "candidates": []}
            continue
        if is_pointer_symbol(name):
            relocation_name = source.relocation_symbols().get(va)
            if relocation_name:
                relocation_candidates = sorted(
                    address for address, symbol in target.relocation_symbols().items() if symbol == relocation_name
                )
                if relocation_candidates:
                    results[name] = {
                        **base,
                        "status": "relocation_symbol",
                        "relocation_symbol": relocation_name,
                        "candidates": [f"0x{value:x}" for value in relocation_candidates],
                    }
                    continue
            pointer = source.pointer(va)
            if pointer is None:
                results[name] = {**base, "status": "unresolved", "candidates": []}
                continue
            pointer_name = name.replace("GOT_", "").replace("VTABLE_UPDATE", "UPDATE_ORIG")
            if is_code_symbol(pointer_name):
                status, targets, _ = map_code(source, target, pointer)
            else:
                raw = source.read(pointer, 32)
                offsets = all_offsets(target.data, raw, 100) if raw else []
                status, targets = "exact_data", file_backed_candidates(target, offsets)
            got_candidates: list[int] = []
            for candidate in targets:
                got_candidates.extend(file_backed_candidates(target, all_offsets(target.data, struct.pack("<Q", candidate), 100)))
            results[name] = {
                **base,
                "status": "pointer_target" if got_candidates else status,
                "pointer_target_va": f"0x{pointer:x}",
                "target_candidates": [f"0x{value:x}" for value in targets],
                "candidates": [f"0x{value:x}" for value in sorted(set(got_candidates))],
            }
            continue
        if is_code_symbol(name):
            status, candidates, _ = map_code(source, target, va)
        else:
            raw = source.read(va, 32)
            offsets = all_offsets(target.data, raw, 100) if raw else []
            status, candidates = "exact_data", file_backed_candidates(target, offsets)
        results[name] = {
            **base,
            "status": status,
            "candidates": [f"0x{value:x}" for value in candidates],
        }
    output["summary"] = {
        "total": len(results),
        "unique": sum(len(item["candidates"]) == 1 for item in results.values()),
        "ambiguous": sum(len(item["candidates"]) > 1 for item in results.values()),
        "unresolved": sum(not item["candidates"] and item["status"] != "runtime_only" for item in results.values()),
        "runtime_only": sum(item["status"] == "runtime_only" for item in results.values()),
    }
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "firmwares/a6700/extracted/nflasha15_usr/lib/appFw.so")
    parser.add_argument("--target", type=Path, default=ROOT / "firmwares/zve1/extracted/nflasha15_usr/lib/appFw.so")
    parser.add_argument("--output", type=Path, default=ROOT / "research/pilot_zve1_ap_offset_map.json")
    args = parser.parse_args()
    report = map_symbols(ElfImage(args.source, EXPECTED_A6700), ElfImage(args.target, EXPECTED_ZVE1))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    for name, item in report["symbols"].items():
        if len(item["candidates"]) != 1 and item["status"] != "runtime_only":
            print(f"{item['status']:16s} {name}: {len(item['candidates'])} candidates")
    print(f"Wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

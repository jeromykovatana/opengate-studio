#!/usr/bin/env python3
"""ELF relocation, binary-size, and clean-room guard cap checker.

Ensures position-independent camera RAM helpers (``libJit_*.so`` and ``.o``
inputs) contain zero absolute relocations in ``SHF_ALLOC`` sections, fit below
Sony's ``65,520``-byte service-partition upload limit, and keep literal guard
byte slices at or below ``16`` bytes.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from pathlib import Path
from typing import Any

MAX_BINARY_BYTES = 65520
MAX_GUARD_BYTES = 16

ELF_MAGIC = b"\x7fELF"
ELFCLASS32 = 1
ELFCLASS64 = 2
ELFDATA2LSB = 1

ET_REL = 1
ET_EXEC = 2
ET_DYN = 3

EM_ARM = 40
EM_AARCH64 = 183

SHT_SYMTAB = 2
SHT_RELA = 4
SHT_REL = 9
SHT_DYNSYM = 11

SHF_ALLOC = 0x2

# Forbidden absolute relocations in SHF_ALLOC sections (AArch64 ELF64 ABI).
FORBIDDEN_AARCH64_RELOCS: dict[int, str] = {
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
}

# Forbidden absolute relocations in SHF_ALLOC sections (ARM32 ELF32 ABI).
FORBIDDEN_ARM_RELOCS: dict[int, str] = {
    2: "R_ARM_ABS32",
}


class RelocGuardError(ValueError):
    """Raised when an ELF binary or guard artifact violates reloc_guard policy."""


def _cstr(blob: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(blob):
        return ""
    end = blob.find(b"\x00", offset)
    if end == -1:
        end = len(blob)
    return blob[offset:end].decode("utf8", "replace")


def _parse_elf_sections(data: bytes) -> tuple[int, int, int, list[dict[str, Any]]]:
    if len(data) < 52 or data[:4] != ELF_MAGIC:
        raise RelocGuardError("Not an ELF file")
    ei_class, ei_data = data[4], data[5]
    if ei_data != ELFDATA2LSB:
        raise RelocGuardError(f"Expected little-endian ELF (ei_data=1), got {ei_data}")
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if ei_class == ELFCLASS64:
        if len(data) < 64:
            raise RelocGuardError("Truncated ELF64 header")
        if e_machine != EM_AARCH64:
            raise RelocGuardError(f"Expected EM_AARCH64(183) for ELF64, got {e_machine}")
        e_shoff, _, _, _, _, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<QIHHHHHH", data, 40)
        sh_fmt = "<IIQQQQIIQQ"
    elif ei_class == ELFCLASS32:
        if e_machine != EM_ARM:
            raise RelocGuardError(f"Expected EM_ARM(40) for ELF32, got {e_machine}")
        e_shoff, _, _, _, _, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<IIHHHHHH", data, 32)
        sh_fmt = "<10I"
    else:
        raise RelocGuardError(f"Unsupported ELF class: {ei_class}")

    if e_type not in (ET_REL, ET_EXEC, ET_DYN):
        raise RelocGuardError(f"Unsupported ELF e_type: {e_type}")
    if e_shoff == 0 or e_shnum == 0:
        return ei_class, e_type, e_machine, []
    if e_shoff + e_shnum * e_shentsize > len(data):
        raise RelocGuardError("Section header table extends past EOF")

    sections: list[dict[str, Any]] = []
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, sh_info, sh_addralign, sh_entsize = (
            struct.unpack_from(sh_fmt, data, off)
        )
        sections.append(
            {
                "index": idx,
                "name_off": sh_name,
                "name": "",
                "type": sh_type,
                "flags": sh_flags,
                "addr": sh_addr,
                "offset": sh_offset,
                "size": sh_size,
                "link": sh_link,
                "info": sh_info,
                "addralign": sh_addralign,
                "entsize": sh_entsize,
            }
        )

    if 0 <= e_shstrndx < len(sections):
        str_sec = sections[e_shstrndx]
        shstr = data[str_sec["offset"] : str_sec["offset"] + str_sec["size"]]
        for sec in sections:
            sec["name"] = _cstr(shstr, sec["name_off"])

    return ei_class, e_type, e_machine, sections


def _read_sym_names(data: bytes, ei_class: int, sections: list[dict[str, Any]], symtab_idx: int) -> list[str]:
    if symtab_idx <= 0 or symtab_idx >= len(sections):
        return []
    sym_sec = sections[symtab_idx]
    if sym_sec["type"] not in (SHT_SYMTAB, SHT_DYNSYM):
        return []
    str_idx = sym_sec["link"]
    if str_idx < 0 or str_idx >= len(sections):
        return []
    str_sec = sections[str_idx]
    strtab = data[str_sec["offset"] : str_sec["offset"] + str_sec["size"]]
    entsize = sym_sec["entsize"] or (24 if ei_class == ELFCLASS64 else 16)
    count = sym_sec["size"] // entsize
    names: list[str] = []
    for i in range(count):
        off = sym_sec["offset"] + i * entsize
        st_name = struct.unpack_from("<I", data, off)[0]
        names.append(_cstr(strtab, st_name))
    return names


def _target_is_alloc(
    rel_sec: dict[str, Any],
    r_offset: int,
    e_type: int,
    sections: list[dict[str, Any]],
) -> tuple[bool, str]:
    info = rel_sec["info"]
    if 0 < info < len(sections):
        tsec = sections[info]
        return bool(tsec["flags"] & SHF_ALLOC), tsec["name"] or f"sec[{info}]"

    # ET_DYN .rela.dyn / .rel.dyn typically sets sh_info = 0 and uses virtual addresses.
    if e_type != ET_REL:
        for sec in sections:
            addr = sec["addr"]
            size = sec["size"]
            if addr and size and addr <= r_offset < addr + size:
                return bool(sec["flags"] & SHF_ALLOC), sec["name"] or f"sec[{sec['index']}]"
        return bool(rel_sec["flags"] & SHF_ALLOC), rel_sec["name"]

    return bool(rel_sec["flags"] & SHF_ALLOC), rel_sec["name"]


def inspect_elf_relocs(
    elf_or_obj_path: str | Path,
    *,
    max_bytes: int | None = MAX_BINARY_BYTES,
) -> dict[str, Any]:
    """Inspect ELF relocation sections and binary size without raising on policy violations."""
    path = Path(elf_or_obj_path)
    data = path.read_bytes()
    ei_class, e_type, e_machine, sections = _parse_elf_sections(data)
    forbidden_map = FORBIDDEN_AARCH64_RELOCS if e_machine == EM_AARCH64 else FORBIDDEN_ARM_RELOCS

    violations: list[dict[str, Any]] = []
    alloc_relocs_checked = 0
    for sec in sections:
        if sec["type"] not in (SHT_RELA, SHT_REL):
            continue
        is_rela = sec["type"] == SHT_RELA
        if ei_class == ELFCLASS64:
            default_es = 24 if is_rela else 16
            entry_fmt = "<QQq" if is_rela else "<QQ"
        else:
            default_es = 12 if is_rela else 8
            entry_fmt = "<IIi" if is_rela else "<II"
        entsize = sec["entsize"] or default_es
        count = sec["size"] // entsize
        syms = _read_sym_names(data, ei_class, sections, sec["link"])

        for idx in range(count):
            off = sec["offset"] + idx * entsize
            fields = struct.unpack_from(entry_fmt, data, off)
            r_offset, r_info = fields[0], fields[1]
            if ei_class == ELFCLASS64:
                r_type = r_info & 0xFFFFFFFF
                r_sym = r_info >> 32
            else:
                r_type = r_info & 0xFF
                r_sym = r_info >> 8

            is_alloc, target_name = _target_is_alloc(sec, r_offset, e_type, sections)
            if not is_alloc:
                continue
            alloc_relocs_checked += 1
            if r_type in forbidden_map:
                sym_name = syms[r_sym] if 0 <= r_sym < len(syms) else ""
                violations.append(
                    {
                        "section": sec["name"],
                        "target_section": target_name,
                        "offset": hex(r_offset),
                        "type_id": r_type,
                        "type_name": forbidden_map[r_type],
                        "symbol": sym_name,
                    }
                )

    size_ok = True if max_bytes is None else len(data) < max_bytes
    return {
        "path": str(path),
        "size_bytes": len(data),
        "max_bytes": max_bytes,
        "size_ok": size_ok,
        "arch": "aarch64" if e_machine == EM_AARCH64 else "arm",
        "e_type": e_type,
        "alloc_relocs_checked": alloc_relocs_checked,
        "violations": violations,
        "ok": size_ok and len(violations) == 0,
    }


def assert_no_abs_relocs(
    elf_or_obj_path: str | Path,
    *,
    max_bytes: int | None = MAX_BINARY_BYTES,
) -> dict[str, Any]:
    """Assert zero forbidden absolute relocations in SHF_ALLOC sections and size < max_bytes.

    Raises RelocGuardError (a ValueError subclass) if any check fails.
    """
    report = inspect_elf_relocs(elf_or_obj_path, max_bytes=max_bytes)
    reasons: list[str] = []
    if not report["size_ok"]:
        reasons.append(
            f"binary size {report['size_bytes']} B >= {report['max_bytes']} B limit"
        )
    if report["violations"]:
        details = ", ".join(
            f"{v['type_name']}({v['type_id']})@{v['section']}->{v['target_section']}+{v['offset']}"
            + (f"({v['symbol']})" if v["symbol"] else "")
            for v in report["violations"]
        )
        reasons.append(f"forbidden SHF_ALLOC absolute relocations: {details}")
    if reasons:
        raise RelocGuardError(f"{report['path']}: {'; '.join(reasons)}")
    return report


def check_guard_caps(path: str | Path, *, max_guard_bytes: int = MAX_GUARD_BYTES) -> list[str]:
    """Check header/source/JSON files for guard byte slices exceeding max_guard_bytes (default 16 B)."""
    p = Path(path)
    errors: list[str] = []
    suffix = p.suffix.lower()

    if suffix in (".h", ".c"):
        text = p.read_text(encoding="utf8", errors="replace")
        for m in re.finditer(r"struct\s+\w*guard\w*\s*\{([^}]*)\}", text, re.S):
            body = m.group(1)
            for arr in re.finditer(r"\bu8\s+(?!sha256\b)(\w+)\[(\d+)\]", body):
                cap = int(arr.group(2))
                if cap > max_guard_bytes:
                    errors.append(
                        f"{p}: guard struct array {arr.group(1)}[{cap}] exceeds {max_guard_bytes}-byte cap"
                    )
        # Validate explicit { addr, len, { ... } } entries in ram_guard / cp_guard initializers.
        for blk in re.finditer(
            r"\b(?:ram_guards|cp_guards|guards)\s*\[\s*\]\s*=\s*\{(.*?)\};",
            text,
            re.S,
        ):
            for entry in re.finditer(
                r"\{\s*(?:0x[0-9a-fA-F]+|\d+)[uUlL]*\s*,\s*(0x[0-9a-fA-F]+|\d+)[uUlL]*\s*,\s*\{",
                blk.group(1),
            ):
                n = int(entry.group(1), 0)
                if n > max_guard_bytes:
                    errors.append(f"{p}: guard entry length {n} exceeds {max_guard_bytes}-byte cap")
    elif suffix == ".json":
        try:
            doc = json.loads(p.read_text(encoding="utf8"))
        except ValueError as exc:
            return [f"{p}: invalid JSON ({exc})"]
        if isinstance(doc, dict):
            for key in ("guards", "ram_guards", "cp_guards"):
                items = doc.get(key)
                if not isinstance(items, list):
                    continue
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    for lkey in ("len", "length", "size"):
                        if isinstance(item.get(lkey), int) and item[lkey] > max_guard_bytes:
                            errors.append(
                                f"{p}: {key}[{idx}].{lkey}={item[lkey]} exceeds {max_guard_bytes}-byte cap"
                            )
                    for hkey in ("bytes", "old", "new", "stock", "target", "hex"):
                        val = item.get(hkey)
                        if isinstance(val, str):
                            raw_len = len(bytes.fromhex(val.replace(" ", "")))
                            if raw_len > max_guard_bytes:
                                errors.append(
                                    f"{p}: {key}[{idx}].{hkey} ({raw_len} B) exceeds {max_guard_bytes}-byte cap"
                                )
    return errors


def _collect_targets(paths: list[Path]) -> tuple[list[Path], list[Path]]:
    elf_paths: list[Path] = []
    guard_paths: list[Path] = []
    for p in paths:
        if p.is_dir():
            for child in sorted(p.rglob("*")):
                if any(part in {".git", ".venv", ".build", "build"} for part in child.parts):
                    continue
                if not child.is_file():
                    continue
                if child.suffix.lower() in (".so", ".o"):
                    elf_paths.append(child)
                elif child.suffix.lower() in (".h", ".c", ".json"):
                    guard_paths.append(child)
        elif p.is_file():
            if p.suffix.lower() in (".so", ".o"):
                elf_paths.append(p)
            elif p.suffix.lower() in (".h", ".c", ".json"):
                guard_paths.append(p)
            else:
                # Treat explicit unknown-extension binary arguments as ELF inputs.
                elf_paths.append(p)
        else:
            raise FileNotFoundError(f"Path not found: {p}")
    return elf_paths, guard_paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Verify ELF binaries have zero SHF_ALLOC absolute relocations, size < 65,520 B, and <= 16 B guards."
    )
    ap.add_argument("paths", nargs="+", help="ELF .so/.o binaries, .h/.c/.json files, or directories to scan")
    ap.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_BINARY_BYTES,
        help=f"Strict exclusive upper size bound in bytes (default: {MAX_BINARY_BYTES})",
    )
    ap.add_argument("--no-size-check", action="store_true", help="Skip the < max-bytes binary size check")
    ap.add_argument(
        "--max-guard-bytes",
        type=int,
        default=MAX_GUARD_BYTES,
        help=f"Maximum allowed literal guard byte slice length (default: {MAX_GUARD_BYTES})",
    )
    ap.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = ap.parse_args(argv)

    try:
        elf_paths, guard_paths = _collect_targets([Path(x) for x in args.paths])
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    eff_max = None if args.no_size_check else args.max_bytes
    elf_reports: list[dict[str, Any]] = []
    errors: list[str] = []

    for ep in elf_paths:
        try:
            rep = assert_no_abs_relocs(ep, max_bytes=eff_max)
            elf_reports.append(rep)
        except RelocGuardError as exc:
            errors.append(str(exc))

    for gp in guard_paths:
        errors.extend(check_guard_caps(gp, max_guard_bytes=args.max_guard_bytes))

    result = {
        "ok": len(errors) == 0,
        "checked_elfs": len(elf_paths),
        "checked_guard_files": len(guard_paths),
        "max_bytes": eff_max,
        "max_guard_bytes": args.max_guard_bytes,
        "errors": errors,
        "elfs": elf_reports,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        status = "OK" if result["ok"] else "FAILED"
        print(
            f"reloc_guard: {status} "
            f"(checked {result['checked_elfs']} ELF, {result['checked_guard_files']} guard files)"
        )
        for err in errors:
            print(f"  ERROR: {err}", file=sys.stderr)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

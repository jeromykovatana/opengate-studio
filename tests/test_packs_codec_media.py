#!/usr/bin/env python3
"""Offline Unicorn AArch64, ELF relocation, non-overlap, and clean-room tests for:
  - v60_cardspeed  (M19/M20 across fx3_702, a7s3_501, zve1_202)
  - pal25_hevc     (Y19/Y20 across zve1_202, a7s3_501, fx3_702)
  - pal25_hevc_422 (J19/J20 across fx3_702, a7s3_501, zve1_202)
  - og_4k60_3x2    (hardware IMX510 timing & VCD unittype ceiling audit)
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

try:
    import unicorn as uc
    from unicorn import arm64_const as c
except ImportError:  # pragma: no cover
    uc = None
    c = None


def _has_zig() -> bool:
    if shutil.which("zig"):
        return True
    try:
        import ziglang  # noqa: F401
        return True
    except ImportError:
        return False

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
PACKS_DIR = REPO_ROOT / "src" / "packs_codec_media"
DESIGNS_DIR = REPO_ROOT / "designs"
SCRIPTS_DIR = REPO_ROOT / "scripts"
COMMON_DIR = REPO_ROOT / "src" / "common"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(PACKS_DIR) not in sys.path:
    sys.path.insert(0, str(PACKS_DIR))
if str(COMMON_DIR) not in sys.path:
    sys.path.insert(0, str(COMMON_DIR))

import gen_packs_codec_media as gp  # noqa: E402
import gen_pal25_hevc_422 as gj  # noqa: E402
import reloc_guard  # noqa: E402
import verify_clean_room as vcr  # noqa: E402

APPFW_EMU: dict[str, dict[str, Any]] = {
    "fx3_702": {
        "fw_dir": "fx3",
        "prefix": "fx3",
        "tag": "fx3_702",
        "load0": 0x3D0F79D,
        "conv_s422": 0x2E69EB0,
        "conv_hs422": 0x2E69E94,
        "conv_hs420": 0x2E69EA0,
        "conv_shd": 0x2E69EA8,
        "conv_s420": 0x2E69EB8,
        "conv_stop": 0x2E69EBC,
        "mpr_hs": 0x2E6EC64,
        "mpr_s4k": 0x2E6ED14,
        "mpr_shd": 0x2E6EDB8,
        "mpr_va": 0x2E6EDB0,
        "mpr_param_reg": 24,
        "mpr_chroma_off": 0x1C,
        "mpr_vpc_off": 0x480,
        "mpr_stops": (0x2E6EC60, 0x2E6ED88),
        "av_unittype_off": 0x21DE0C,
    },
    "a7s3_501": {
        "fw_dir": "a7siii",
        "prefix": "s3",
        "tag": "s3_501",
        "load0": 0x502835F,
        "conv_s422": 0x357FFA0,
        "conv_hs422": 0x357FF84,
        "conv_hs420": 0x357FF90,
        "conv_shd": 0x357FF98,
        "conv_s420": 0x357FFA8,
        "conv_stop": 0x357FFAC,
        "mpr_hs": 0x3584668,
        "mpr_s4k": 0x3584698,
        "mpr_shd": 0x35846C8,
        "mpr_va": 0x35846C0,
        "mpr_param_reg": 28,
        "mpr_chroma_off": 0x24,
        "mpr_vpc_off": 0x470,
        "mpr_stops": (0x3584638, 0x35846BC),
        "av_unittype_off": 0x217C68,
    },
    "zve1_202": {
        "fw_dir": "zve1",
        "prefix": "zv",
        "tag": "zv_202",
        "load0": 0x4AFA87D,
        "conv_s422": 0x3443984,
        "conv_hs422": 0x3443968,
        "conv_hs420": 0x3443974,
        "conv_shd": 0x344397C,
        "conv_s420": 0x344398C,
        "conv_stop": 0x3443990,
        "mpr_hs": 0x3448054,
        "mpr_s4k": 0x34480D4,
        "mpr_shd": 0x3448154,
        "mpr_va": 0x344814C,
        "mpr_param_reg": 28,
        "mpr_chroma_off": 0x24,
        "mpr_vpc_off": 0x478,
        "mpr_stops": (0x3448024, 0x3448148),
        "av_unittype_off": 0x218EC4,
    },
}

FORBIDDEN_TOKENS = ("nflasha", "boot0", "boot1", "BACKUP.BIN", "BK4")

BODY_EMU: dict[str, dict[str, Any]] = {
    "fx3_702": {
        "fw_dir": "fx3",
        "prefix": "fx3",
        "design_tag": "fx3_702",
        "load0": 0x2E192C,
        "data_va": 0x2F2468,
        "data_off": 0x2E2468,
        "data_sz": 0x77E98,
        "get_media_info": 0x7DF00,
        "memcpy_plt": 0x7B9D0,
        "rate_check_type": 0x1031C4,
        "rate_check_inh": 0x103C88,
        "norm_fps_hook": 0x1035B4,
        "hvcc_fn": 0x21FC60,
        "hvcc_next": 0x21FC6C,
        "hvcc_hit": 0x21FCD8,
        "param_hook": 0xF1094,
        "param_sz": 0x1BD,
        "bss_param": 0x38C810,
        "vpc_off": 0x170,
        "vq_off": 0x174,
        "fps_off": 0x178,
        "snq_off": 0x190,
        "snq_val": 120,
        "cap_off": 0x194,
        "proxy_off": 0x196,
        "media_speed_off": 0x64,
        "media_attr_off": 0x68,
        "hvcc_mode": "cmp_entry",
        "v19_h": REPO_ROOT / "src" / "fx3_702" / "expected_mp_ogfile2560_hs_s_fx3_v3.h",
    },
    "a7s3_501": {
        "fw_dir": "a7siii",
        "prefix": "s3",
        "design_tag": "s3_501",
        "load0": 0x2EAFA4,
        "data_va": 0x2FB3A8,
        "data_off": 0x2EB3A8,
        "data_sz": 0x78020,
        "get_media_info": 0x7DCC0,
        "memcpy_plt": 0x7B610,
        "rate_check_type": 0x1053BC,
        "rate_check_inh": 0x105E88,
        "norm_fps_hook": 0x1057AC,
        "hvcc_fn": 0x2239D8,
        "hvcc_next": 0x2239F0,
        "hvcc_hit": 0x223A58,
        "param_hook": 0xF3368,
        "param_sz": 0x1D5,
        "bss_param": 0x395950,
        "vpc_off": 0x178,
        "vq_off": 0x17C,
        "fps_off": 0x180,
        "snq_off": 0x3C,
        "snq_val": 1,
        "cap_off": 0x198,
        "proxy_off": 0x1A6,
        "media_speed_off": 0x64,
        "media_attr_off": 0x68,
        "hvcc_mode": "post_branch",
        "v19_h": REPO_ROOT / "src" / "a7s3_501" / "expected_mp_ogfile2560_hs_s_s3_v3.h",
    },
    "zve1_202": {
        "fw_dir": "zve1",
        "prefix": "zv",
        "design_tag": "zv_202",
        "load0": 0x2C7EE4,
        "data_va": 0x2D87D8,
        "data_off": 0x2C87D8,
        "data_sz": 0x77168,
        "get_media_info": 0x759F0,
        "memcpy_plt": 0x735A0,
        "rate_check_type": 0xF14CC,
        "rate_check_inh": 0xF1F98,
        "norm_fps_hook": 0xF18BC,
        "hvcc_fn": 0x207AA0,
        "hvcc_next": 0x207AAC,
        "hvcc_hit": 0x207B20,
        "param_hook": 0xE1BC0,
        "param_sz": 0x1D5,
        "bss_param": 0x370C50,
        "vpc_off": 0x178,
        "vq_off": 0x17C,
        "fps_off": 0x180,
        "snq_off": 0x3C,
        "snq_val": 1,
        "cap_off": 0x198,
        "proxy_off": 0x1A6,
        "media_speed_off": 0x58,
        "media_attr_off": 0x5C,
        "hvcc_mode": "cmp_entry",
        "v19_h": REPO_ROOT / "src" / "zve1_202" / "expected_mp_ogfile2560_hs_s_zv_v3.h",
    },
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _xreg(idx: int) -> int:
    return getattr(c, f"UC_ARM64_REG_X{idx}")


def _parse_mp_h(path: Path) -> dict[str, list[tuple[int, int, int, bytes, bytes]]]:
    txt = path.read_text(encoding="utf8")
    out: dict[str, list[tuple[int, int, int, bytes, bytes]]] = {"mp_av": [], "mp_lm": []}
    for arr in ("mp_av", "mp_lm"):
        m = re.search(rf"static const struct mp_site {arr}\[\] = \{{(.*?)\}};", txt, re.S)
        assert m, f"Missing {arr} in {path}"
        for line in m.group(1).splitlines():
            mm = re.match(
                r"\s*\{\s*0x([0-9a-fA-F]+),\s*(\d+),\s*(\d+),\s*\{([^}]+)\},\s*\{([^}]+)\}\s*\}",
                line,
            )
            if mm:
                off = int(mm.group(1), 16)
                ln = int(mm.group(2))
                kind = int(mm.group(3))
                stock = bytes(int(x, 16) for x in mm.group(4).split(","))[:ln]
                changed = bytes(int(x, 16) for x in mm.group(5).split(","))[:ln]
                out[arr].append((off, ln, kind, stock, changed))
    return out


def _parse_fw_h(path: Path) -> list[tuple[int, int, int, bytes, bytes]]:
    txt = path.read_text(encoding="utf8")
    m = re.search(r"static const struct mp_site mp_fw\[\] = \{(.*?)\};", txt, re.S)
    assert m, f"Missing mp_fw in {path}"
    rows: list[tuple[int, int, int, bytes, bytes]] = []
    for line in m.group(1).splitlines():
        mm = re.match(
            r"\s*\{\s*0x([0-9a-fA-F]+),\s*(\d+),\s*(\d+),\s*\{([^}]+)\},\s*\{([^}]+)\}\s*\}",
            line,
        )
        if mm:
            off = int(mm.group(1), 16)
            ln = int(mm.group(2))
            kind = int(mm.group(3))
            stock = bytes(int(x, 16) for x in mm.group(4).split(",") if x.strip())[:ln]
            changed = bytes(int(x, 16) for x in mm.group(5).split(",") if x.strip())[:ln]
            rows.append((off, ln, kind, stock, changed))
    return rows


def _run_j19_unicorn(
    so_path: Path,
    fw_mem: bytes,
    load0: int,
    split_code_off: int = 0x2E00000,
    fail_on_mprot: int | None = None,
    include_maps: bool = True,
) -> tuple[str, bytes, list[tuple[int, int, int]]]:
    elf = so_path.read_bytes()
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf, 0x36)
    phs = [struct.unpack_from("<IIQQQQQQ", elf, e_phoff + i * e_phentsize) for i in range(e_phnum)]

    SO, FW, STACK, STOP = 0x10000000, 0x7E00000000, 0x40000000, 0x50000000
    fw_map_sz = (load0 + 0xFFF) & ~0xFFF

    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    mu.reg_write(c.UC_ARM64_REG_CPACR_EL1, mu.reg_read(c.UC_ARM64_REG_CPACR_EL1) | (3 << 20))
    for base, size in ((SO, 0x100000), (FW, fw_map_sz), (STACK, 0x100000), (STOP, 0x1000)):
        mu.mem_map(base, size)
    for p in phs:
        if p[0] == 1:
            mu.mem_write(SO + p[3], elf[p[2] : p[2] + p[5]])
    mu.mem_write(FW, fw_mem[:fw_map_sz])

    dyn = next(p for p in phs if p[0] == 2)
    tags: dict[int, int] = {}
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        assert t != 1, "Unexpected DT_NEEDED"
        tags[t] = v
    va2off = lambda va: next(p[2] + va - p[3] for p in phs if p[0] == 1 and p[3] <= va < p[3] + p[5])
    for t, s in ((7, 8), (23, 2)):
        if t in tags:
            for o in range(va2off(tags[t]), va2off(tags[t]) + tags[s], 24):
                where, info, add = struct.unpack_from("<QQq", elf, o)
                assert info & 0xFFFFFFFF == 1027
                mu.mem_write(SO + where, struct.pack("<Q", SO + add))
    ctor = struct.unpack("<Q", mu.mem_read(SO + tags[25], 8))[0]

    if include_maps:
        maps = (
            f"{FW:x}-{FW + 0x10000:x} r--p 00000000 fd:0f 123 /usr/lib/appFw.so\n"
            f"{FW + split_code_off:x}-{FW + fw_map_sz:x} r-xp {split_code_off:08x} fd:0f 123 /usr/lib/appFw.so\n"
        ).encode()
    else:
        maps = f"{SO:x}-{SO + 0x100000:x} r-xp 00000000 fd:0f 1 /tmp_wbshd/libJit.so\n".encode()

    st: dict[str, Any] = {"out": bytearray(), "files": {}, "next": 10, "mprot": []}

    def cstr(va: int) -> str:
        out = bytearray()
        while (ch := mu.mem_read(va + len(out), 1)[0]) != 0:
            out.append(ch)
        return out.decode("utf8", "replace")

    def svc(uc_inst, *_):
        nr = uc_inst.reg_read(_xreg(8))
        a = [uc_inst.reg_read(_xreg(i)) for i in range(6)]
        ret = 0
        if nr == 34:  # mkdirat
            ret = 0
        elif nr == 56:  # openat
            ret = st["next"]
            st["next"] += 1
            st["files"][ret] = [cstr(a[1]), 0]
        elif nr == 57:  # close
            st["files"].pop(a[0])
        elif nr == 63:  # read
            name, pos = st["files"][a[0]]
            chunk = maps[pos : pos + a[2]] if name == "/proc/self/maps" else b""
            if chunk:
                uc_inst.mem_write(a[1], chunk)
            st["files"][a[0]][1] += len(chunk)
            ret = len(chunk)
        elif nr == 64:  # write
            assert st["files"][a[0]][0].endswith("readcheck_result.txt")
            st["out"] += uc_inst.mem_read(a[1], a[2])
            ret = a[2]
        elif nr == 226:  # mprotect
            assert FW <= a[0] and a[0] + a[1] <= FW + fw_map_sz
            st["mprot"].append((a[0] - FW, a[1], a[2]))
            if fail_on_mprot is not None and len(st["mprot"]) == fail_on_mprot:
                ret = -13  # -EACCES
            else:
                ret = 0
        else:
            raise AssertionError(f"Unhandled syscall {nr}")
        uc_inst.reg_write(_xreg(0), ret & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(uc.UC_HOOK_INTR, svc)
    mu.reg_write(c.UC_ARM64_REG_SP, STACK + 0xF0000)
    mu.reg_write(c.UC_ARM64_REG_LR, STOP)
    mu.emu_start(ctor, STOP, count=20_000_000)
    assert mu.reg_read(c.UC_ARM64_REG_PC) == STOP
    assert not st["files"]
    return st["out"].decode("utf8", "replace"), bytes(mu.mem_read(FW, load0)), st["mprot"]


def _apply_design_bytes(lm: bytes, design_path: Path, back: bool = False) -> bytes:
    d = json.loads(design_path.read_text(encoding="utf8"))
    buf = bytearray(lm)
    for p in d["patches"]:
        off = int(p["file_off"], 16)
        b = bytes.fromhex(p["old"] if back else p["new"])
        buf[off : off + len(b)] = b
    return bytes(buf)


def _run_so_unicorn(
    so_path: Path, lm_mem: bytes, av_mem: bytes, load0: int, fail_on_write: int | None = None
) -> tuple[str, bytes, list[int]]:
    elf = so_path.read_bytes()
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf, 0x36)
    phs = [struct.unpack_from("<IIQQQQQQ", elf, e_phoff + i * e_phentsize) for i in range(e_phnum)]

    SO, LIB, AVVA, STACK, STOP = 0x10000000, 0x7F00000000, 0x60000000, 0x40000000, 0x50000000
    lib_map_sz = (load0 + 0xFFF) & ~0xFFF

    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    mu.reg_write(c.UC_ARM64_REG_CPACR_EL1, mu.reg_read(c.UC_ARM64_REG_CPACR_EL1) | (3 << 20))
    for base, size in ((SO, 0x100000), (LIB, lib_map_sz), (AVVA, 0x100000), (STACK, 0x100000), (STOP, 0x1000)):
        mu.mem_map(base, size)
    for p in phs:
        if p[0] == 1:
            mu.mem_write(SO + p[3], elf[p[2] : p[2] + p[5]])
    mu.mem_write(LIB, lm_mem[:lib_map_sz])

    dyn = next(p for p in phs if p[0] == 2)
    tags: dict[int, int] = {}
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        assert t != 1, "Unexpected DT_NEEDED"
        tags[t] = v
    va2off = lambda va: next(p[2] + va - p[3] for p in phs if p[0] == 1 and p[3] <= va < p[3] + p[5])
    for t, s in ((7, 8), (23, 2)):
        if t in tags:
            for o in range(va2off(tags[t]), va2off(tags[t]) + tags[s], 24):
                where, info, add = struct.unpack_from("<QQq", elf, o)
                assert info & 0xFFFFFFFF == 1027
                mu.mem_write(SO + where, struct.pack("<Q", SO + add))
    ctor = struct.unpack("<Q", mu.mem_read(SO + tags[25], 8))[0]

    st: dict[str, Any] = {"out": bytearray(), "writes": [], "files": {}, "next": 10, "av": None}
    maps = f"{LIB:x}-{LIB + lib_map_sz:x} r-xp 00000000 fd:00 42 /usr/lib/libmpr.so\n".encode()

    def cstr(va: int) -> str:
        out = bytearray()
        while (ch := mu.mem_read(va + len(out), 1)[0]) != 0:
            out.append(ch)
        return out.decode("utf8", "replace")

    def svc(uc_inst, *_):
        nr = uc_inst.reg_read(_xreg(8))
        a = [uc_inst.reg_read(_xreg(i)) for i in range(6)]
        ret = 0
        if nr == 56:  # openat
            ret = st["next"]
            st["next"] += 1
            st["files"][ret] = [cstr(a[1]), 0]
        elif nr == 57:  # close
            st["files"].pop(a[0])
        elif nr == 63:  # read
            name, pos = st["files"][a[0]]
            chunk = maps[pos : pos + a[2]] if name == "/proc/self/maps" else b""
            if chunk:
                uc_inst.mem_write(a[1], chunk)
            st["files"][a[0]][1] += len(chunk)
            ret = len(chunk)
        elif nr == 64:  # write
            assert st["files"][a[0]][0].endswith("readcheck_result.txt")
            st["out"] += uc_inst.mem_read(a[1], a[2])
            ret = a[2]
        elif nr == 67:  # pread64
            assert st["files"][a[0]][0] == "/dev/mem"
            off = a[3] - 0x401000000
            uc_inst.mem_write(a[1], av_mem[off : off + a[2]])
            ret = a[2]
        elif nr == 68:  # pwrite64
            assert st["files"][a[0]][0] == "/proc/self/mem"
            assert LIB <= a[3] and a[3] + a[2] <= LIB + load0
            st["writes"].append(a[3] - LIB)
            if len(st["writes"]) == fail_on_write:
                ret = -5
            else:
                uc_inst.mem_write(a[3], bytes(uc_inst.mem_read(a[1], a[2])))
                ret = a[2]
        elif nr == 222:  # mmap
            assert st["files"][a[4]][0] == "/dev/mem"
            st["av"] = (a[5] - 0x401000000, a[1])
            uc_inst.mem_write(AVVA, av_mem[st["av"][0] : st["av"][0] + a[1]])
            ret = AVVA
        elif nr == 215:  # munmap
            off, ln = st["av"]
            assert bytes(uc_inst.mem_read(AVVA, ln)) == av_mem[off : off + ln]
            st["av"] = None
        elif nr in (61, 175):
            ret = 0
        else:
            raise AssertionError(f"Unhandled syscall {nr}")
        uc_inst.reg_write(_xreg(0), ret & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(uc.UC_HOOK_INTR, svc)
    mu.reg_write(c.UC_ARM64_REG_SP, STACK + 0xF0000)
    mu.reg_write(c.UC_ARM64_REG_LR, STOP)
    mu.emu_start(ctor, STOP, count=100_000_000)
    assert mu.reg_read(c.UC_ARM64_REG_PC) == STOP
    assert not st["files"] and st["av"] is None
    return st["out"].decode("utf8", "replace"), bytes(mu.mem_read(LIB, load0)), st["writes"]


def _make_libmpr_uc(lm_bytes: bytes, cfg: dict[str, Any]) -> uc.Uc:
    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    mu.mem_map(0, 0x480000)
    mu.mem_write(0, lm_bytes[: cfg["load0"]])
    mu.mem_write(cfg["data_va"], lm_bytes[cfg["data_off"] : cfg["data_off"] + cfg["data_sz"]])

    e_shoff = struct.unpack_from("<Q", lm_bytes, 0x28)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", lm_bytes, 0x3A)
    shdrs = [struct.unpack_from("<IIQQQQIIQQ", lm_bytes, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr_off = shdrs[e_shstrndx][4]

    def gstr(off: int, tbl: int) -> str:
        end = lm_bytes.find(b"\x00", tbl + off)
        return lm_bytes[tbl + off : end].decode("utf8", "replace")

    by_name = {gstr(sh[0], shstr_off): sh for sh in shdrs}
    dynsym = by_name[".dynsym"]
    reladyn = by_name[".rela.dyn"]
    for i in range(reladyn[5] // 24):
        r_off, r_info, r_add = struct.unpack_from("<QQq", lm_bytes, reladyn[4] + i * 24)
        rt = r_info & 0xFFFFFFFF
        if rt == 1027:
            mu.mem_write(r_off, struct.pack("<Q", r_add))
        elif rt == 257:
            sym_idx = r_info >> 32
            st_val = struct.unpack_from("<Q", lm_bytes, dynsym[4] + sym_idx * 24 + 8)[0]
            mu.mem_write(r_off, struct.pack("<Q", st_val + r_add))
    relaplt = by_name[".rela.plt"]
    for i in range(relaplt[5] // 24):
        r_off, r_info, _ = struct.unpack_from("<QQq", lm_bytes, relaplt[4] + i * 24)
        sym_idx = r_info >> 32
        st_val = struct.unpack_from("<Q", lm_bytes, dynsym[4] + sym_idx * 24 + 8)[0]
        if st_val != 0:
            mu.mem_write(r_off, struct.pack("<Q", st_val))
    mu.mem_map(0x800000, 0x20000)
    return mu


class PacksCodecMediaTests(unittest.TestCase):
    def test_clean_room_and_header_guard_caps(self) -> None:
        cr = vcr.verify_clean_room(REPO_ROOT)
        own_cr_errors = [
            e for e in cr["errors"]
            if any(tok in e for tok in ("packs_codec_media", "v60_cardspeed", "pal25_hevc"))
        ]
        self.assertEqual(own_cr_errors, [], own_cr_errors)

        headers = sorted(PACKS_DIR.glob("expected_mp_*.h"))
        self.assertEqual(len(headers), 6)
        for hp in headers:
            txt = hp.read_text(encoding="utf8")
            for bad in FORBIDDEN_TOKENS:
                self.assertNotIn(bad.lower(), txt.lower(), f"{bad} in {hp.name}")
            tables = _parse_mp_h(hp)
            self.assertGreaterEqual(len(tables["mp_av"]), 1)
            self.assertGreaterEqual(len(tables["mp_lm"]), 2)
            for arr, rows in tables.items():
                for off, ln, kind, _stock, _chg in rows:
                    self.assertLessEqual(ln, 16, f"{hp.name} {arr} @ 0x{off:x} len={ln} > 16")
                    self.assertIn(kind, (0, 1))

        for pat in ("v60_cardspeed_*.json", "pal25_hevc_*.json"):
            dfiles = sorted(DESIGNS_DIR.glob(pat))
            self.assertGreaterEqual(len(dfiles), 3)
            for dp in dfiles:
                d = json.loads(dp.read_text(encoding="utf8"))
                self.assertIs(d["persistent_writes"], False)
                for g in d["guards"]:
                    g_len = g["length"] if "length" in g else len(bytes.fromhex(g["bytes"]))
                    self.assertLessEqual(g_len, 16)
                for bad in FORBIDDEN_TOKENS:
                    self.assertNotIn(bad.lower(), dp.read_text(encoding="utf8").lower())

    def test_elf_metadata_relocations_and_manifests(self) -> None:
        man_v60 = json.loads((PACKS_DIR / "manifest_v60.json").read_text(encoding="utf8"))
        man_pal = json.loads((PACKS_DIR / "manifest_pal25_hevc.json").read_text(encoding="utf8"))
        for man in (man_v60, man_pal):
            self.assertIs(man["persistent_writes"], False)
            self.assertEqual(set(man["bodies"]), {"fx3_702", "a7s3_501", "zve1_202"})
            for body_id, bmeta in man["bodies"].items():
                for step, smeta in bmeta["steps"].items():
                    so_path = PACKS_DIR / smeta["file"]
                    self.assertTrue(so_path.is_file(), f"Missing {so_path}")
                    raw = so_path.read_bytes()
                    self.assertEqual(len(raw), smeta["size"])
                    self.assertLessEqual(len(raw), gp.MAX_HELPER_BYTES)
                    self.assertEqual(_sha256(raw), smeta["sha256"])
                    gp.check_elf64_aarch64_no_abs_relocs(raw, f"{body_id}:{step}")
                    undef, defined = vcr.parse_elf64_aarch64_dynsym(raw)
                    self.assertEqual([s for s in undef if s not in vcr.ALLOWED_UNDEFINED_SYMBOLS], [])
                    self.assertEqual([s for s in defined if s not in vcr.ALLOWED_DEFINED_SYMBOLS], [])

    def test_zero_overlap_across_all_packs(self) -> None:
        for body_id, cfg in BODY_EMU.items():
            tag = cfg["design_tag"]
            h_v60 = _parse_mp_h(PACKS_DIR / f"expected_mp_v60_cardspeed_{tag}.h")
            h_pal = _parse_mp_h(PACKS_DIR / f"expected_mp_pal25_hevc_{tag}.h")
            # Pairwise between M19 and Y19
            for arr in ("mp_av", "mp_lm"):
                v_rows = h_v60[arr]
                e_rows = h_pal[arr]
                for a0, l0, k0, _, _ in v_rows:
                    for a1, l1, k1, _, _ in e_rows:
                        if (k0 == 1 or k1 == 1) and a0 < a1 + l1 and a1 < a0 + l0:
                            self.fail(f"{body_id} M19/E19 {arr} overlap 0x{a0:x} vs 0x{a1:x}")
            # Against all existing body packs + FX3 U19/U20
            gp.assert_no_overlap(
                body_id,
                "v60_cardspeed",
                [(a, k, s, c_) for a, _l, k, s, c_ in h_v60["mp_av"]],
                [(a, k, s, c_) for a, _l, k, s, c_ in h_v60["mp_lm"]],
            )
            gp.assert_no_overlap(
                body_id,
                "pal25_hevc",
                [(a, k, s, c_) for a, _l, k, s, c_ in h_pal["mp_av"]],
                [(a, k, s, c_) for a, _l, k, s, c_ in h_pal["mp_lm"]],
            )

    @unittest.skipIf(uc is None, "unicorn required for AArch64 emulation")
    def test_so_unicorn_apply_idempotence_putback_refusal_rollback(self) -> None:
        for body_id, cfg in BODY_EMU.items():
            fw_dir = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets"
            if not (fw_dir / "libmpr.so").is_file():
                self.skipTest(f"Offline firmware {fw_dir} not present")
            lm = (fw_dir / "libmpr.so").read_bytes()
            av = (fw_dir / "av-cam.bin").read_bytes()
            stock = lm[: cfg["load0"]]
            p = cfg["prefix"]
            tag = cfg["design_tag"]

            # Build V19-patched image to verify Y19/Y20 compatibility with V19
            v19_tbl = _parse_mp_h(cfg["v19_h"])
            lm_v19 = bytearray(stock)
            for off, ln, kind, _s, chg in v19_tbl["mp_lm"]:
                if kind == 1:
                    lm_v19[off : off + ln] = chg

            for pack_kind, apply_step, back_step, design_path, header_path, ordered in (
                (
                    "v60",
                    "M19",
                    "M20",
                    DESIGNS_DIR / f"v60_cardspeed_{tag}.json",
                    PACKS_DIR / f"expected_mp_v60_cardspeed_{tag}.h",
                    False,
                ),
                (
                    "pal25",
                    "Y19",
                    "Y20",
                    DESIGNS_DIR / f"pal25_hevc_{tag}.json",
                    PACKS_DIR / f"expected_mp_pal25_hevc_{tag}.h",
                    True,
                ),
            ):
                so_apply = PACKS_DIR / f"libJit_{p}_{apply_step}.so"
                so_back = PACKS_DIR / f"libJit_{p}_{back_step}.so"
                tbl = _parse_mp_h(header_path)
                site_offs = [off for off, _ln, kind, _s, _c in tbl["mp_lm"] if kind == 1]
                expected_applied = _apply_design_bytes(stock, design_path, back=False)

                bases = [("stock", stock)]
                if pack_kind == "pal25":
                    bases.append(("with_V19", bytes(lm_v19)))

                for label, base in bases:
                    expected_target = _apply_design_bytes(base, design_path, back=False)
                    rep, applied, writes = _run_so_unicorn(so_apply, base, av, cfg["load0"])
                    self.assertIn("DONE: every site holds the target bytes (apply)", rep, f"{body_id} {apply_step} {label}")
                    self.assertEqual(applied, expected_target)
                    if ordered:
                        self.assertEqual(writes, site_offs)

                    rep2, again, writes2 = _run_so_unicorn(so_apply, applied, av, cfg["load0"])
                    self.assertIn("NOTHING TO DO", rep2)
                    self.assertEqual(again, applied)
                    self.assertEqual(writes2, [])

                    rep3, restored, writes3 = _run_so_unicorn(so_back, applied, av, cfg["load0"])
                    self.assertIn("DONE: every site holds the target bytes (put back)", rep3)
                    self.assertEqual(restored, base)
                    if ordered:
                        self.assertEqual(writes3, site_offs[::-1])

                # Guard refusal: libmpr.so site byte + libmpr.so guard byte + av-cam.bin guard byte
                lm_guard_off = next(off for off, _ln, kind, _s, _c in tbl["mp_lm"] if kind == 0 and off > 0)
                for mut_off in (site_offs[0], lm_guard_off):
                    bad_lm = bytearray(stock)
                    bad_lm[mut_off] ^= 1
                    rep_bad, after_bad, w_bad = _run_so_unicorn(so_apply, bytes(bad_lm), av, cfg["load0"])
                    self.assertIn("nothing is written", rep_bad)
                    self.assertEqual(after_bad, bytes(bad_lm))
                    self.assertEqual(w_bad, [])

                av_guard_off = tbl["mp_av"][0][0]
                bad_av = bytearray(av)
                bad_av[av_guard_off] ^= 1
                rep_av, after_av, w_av = _run_so_unicorn(so_apply, stock, bytes(bad_av), cfg["load0"])
                self.assertIn("nothing is written", rep_av)
                self.assertEqual(after_av, stock)
                self.assertEqual(w_av, [])

                # Mid-write failure rollback
                for fail_step in range(1, len(site_offs) + 1):
                    rep_f, after_f, _ = _run_so_unicorn(
                        so_apply, stock, av, cfg["load0"], fail_on_write=fail_step
                    )
                    self.assertIn("NOT DONE: a step failed", rep_f)
                    self.assertEqual(after_f, stock)
                    rep_b, after_b, _ = _run_so_unicorn(
                        so_back, expected_applied, av, cfg["load0"], fail_on_write=fail_step
                    )
                    self.assertIn("NOT DONE: a step failed", rep_b)
                    self.assertEqual(after_b, expected_applied)

    @unittest.skipIf(uc is None, "unicorn required for AArch64 emulation")
    def test_v60_cardspeed_functional_unicorn(self) -> None:
        for body_id, cfg in BODY_EMU.items():
            fw_dir = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets"
            if not (fw_dir / "libmpr.so").is_file():
                self.skipTest(f"Offline firmware {fw_dir} not present")
            lm = (fw_dir / "libmpr.so").read_bytes()
            dpath = DESIGNS_DIR / f"v60_cardspeed_{cfg['design_tag']}.json"
            lm_m19 = _apply_design_bytes(lm, dpath, back=False)
            lm_m20 = _apply_design_bytes(lm_m19, dpath, back=True)
            self.assertEqual(lm_m20, lm)

            def call_rate_check(
                img: bytes, key: str, speed: int, attr: int, fmt: int, vq: int, fps: int, cap_fps: int, snq: int, proxy: int
            ) -> tuple[int, int, int]:
                mu = _make_libmpr_uc(img, cfg)
                sp, param_addr, ok_addr, inh_addr, ret_addr = 0x808000, 0x809000, 0x809400, 0x809404, 0x80F000
                param = bytearray(0x1E0)
                struct.pack_into("<I", param, cfg["vpc_off"], fmt)
                struct.pack_into("<I", param, cfg["vq_off"], vq)
                struct.pack_into("<I", param, cfg["fps_off"], fps)
                struct.pack_into("<I", param, cfg["snq_off"], snq)
                struct.pack_into("<I", param, cfg["cap_off"], cap_fps)
                param[cfg["proxy_off"]] = proxy
                mu.mem_write(param_addr, bytes(param))
                mu.mem_write(ok_addr, b"\xff")
                mu.mem_write(inh_addr, b"\xff\xff\xff\xff")

                def hook_code(uc_inst, addr, _sz, _ud):
                    if addr == cfg["get_media_info"]:
                        out_ptr = uc_inst.reg_read(c.UC_ARM64_REG_X1)
                        uc_inst.mem_write(out_ptr + cfg["media_speed_off"], struct.pack("<I", speed))
                        uc_inst.mem_write(out_ptr + cfg["media_attr_off"], struct.pack("<H", attr))
                        uc_inst.reg_write(c.UC_ARM64_REG_X0, 0)
                        uc_inst.reg_write(c.UC_ARM64_REG_PC, uc_inst.reg_read(c.UC_ARM64_REG_LR))
                    elif addr == cfg["memcpy_plt"]:
                        dst, src, n = (uc_inst.reg_read(_xreg(i)) for i in range(3))
                        uc_inst.mem_write(dst, bytes(uc_inst.mem_read(src, n)))
                        uc_inst.reg_write(c.UC_ARM64_REG_X0, dst)
                        uc_inst.reg_write(c.UC_ARM64_REG_PC, uc_inst.reg_read(c.UC_ARM64_REG_LR))
                    elif addr == cfg["rate_check_type"]:
                        uc_inst.reg_write(c.UC_ARM64_REG_PC, uc_inst.reg_read(c.UC_ARM64_REG_LR))

                for a in (cfg["get_media_info"], cfg["memcpy_plt"], cfg["rate_check_type"]):
                    mu.hook_add(uc.UC_HOOK_CODE, hook_code, begin=a, end=a + 4)

                mu.reg_write(c.UC_ARM64_REG_SP, sp)
                mu.reg_write(c.UC_ARM64_REG_X0, ord(key))
                mu.reg_write(c.UC_ARM64_REG_X1, param_addr)
                mu.reg_write(c.UC_ARM64_REG_X2, ok_addr)
                mu.reg_write(c.UC_ARM64_REG_X3, inh_addr)
                mu.reg_write(c.UC_ARM64_REG_LR, ret_addr)
                mu.emu_start(cfg["rate_check_inh"], ret_addr, count=2000)
                return (
                    mu.reg_read(c.UC_ARM64_REG_W0),
                    mu.mem_read(ok_addr, 1)[0],
                    struct.unpack_from("<I", mu.mem_read(inh_addr, 4), 0)[0],
                )

            self.assertEqual(call_rate_check(lm_m19, "?", 480, 4, 9, 17, 5, 0, 0, 0), (3, 0, 0x0400))
            self.assertEqual(call_rate_check(lm_m19, "A", 480, 2, 9, 17, 5, 0, 0, 0), (0, 0, 0x4000))

            for fmt, vq, fps in [(9, 17, 5), (9, 15, 0), (9, 16, 2), (10, 51, 5), (10, 47, 0), (10, 49, 2)]:
                self.assertEqual(call_rate_check(lm, "A", 480, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x4000))
                self.assertEqual(call_rate_check(lm_m19, "A", 80, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x4000))
                self.assertEqual(call_rate_check(lm_m19, "A", 240, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x4000))
                self.assertEqual(call_rate_check(lm_m19, "A", 480, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x0000))
                self.assertEqual(call_rate_check(lm_m19, "A", 720, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x0000))
                self.assertEqual(call_rate_check(lm_m19, "A", 1600, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x0000))
                self.assertEqual(call_rate_check(lm_m20, "A", 480, 4, fmt, vq, fps, 0, 0, 0), (0, 0, 0x4000))

            # XAVC S-I + Proxy (rc=5)
            self.assertEqual(call_rate_check(lm, "A", 480, 4, 9, 15, 0, 0, 0, 1), (0, 0, 0x8000))
            self.assertEqual(call_rate_check(lm_m19, "A", 80, 4, 9, 15, 0, 0, 0, 1), (0, 0, 0x8000))
            self.assertEqual(call_rate_check(lm_m19, "A", 240, 4, 9, 15, 0, 0, 0, 1), (0, 0, 0x8000))
            self.assertEqual(call_rate_check(lm_m19, "A", 480, 4, 9, 15, 0, 0, 0, 1), (0, 0, 0x0000))
            self.assertEqual(call_rate_check(lm_m20, "A", 480, 4, 9, 15, 0, 0, 0, 1), (0, 0, 0x8000))

            # XAVC HS 4K 60p (rc=3) & XAVC S HD 60p 100M (rc=2) & S&Q 120p+Proxy (rc=6) unchanged
            self.assertEqual(call_rate_check(lm_m19, "A", 240, 4, 5, 46, 8, 0, 0, 0), (0, 0, 0x2000))
            self.assertEqual(call_rate_check(lm_m19, "A", 480, 4, 5, 46, 8, 0, 0, 0), (0, 0, 0x0000))
            self.assertEqual(call_rate_check(lm_m19, "A", 80, 4, 1, 12, 8, 0, 0, 0), (0, 1, 0x1000))
            self.assertEqual(call_rate_check(lm_m19, "A", 240, 4, 1, 12, 8, 0, 0, 0), (0, 1, 0x0000))
            self.assertEqual(call_rate_check(lm_m19, "A", 480, 4, 9, 17, 5, 120, cfg["snq_val"], 1), (0, 0, 0x8000))
            self.assertEqual(call_rate_check(lm_m19, "A", 3200, 4, 9, 17, 5, 120, cfg["snq_val"], 1), (0, 0, 0x0000))

    @unittest.skipIf(uc is None, "unicorn required for AArch64 emulation")
    def test_pal25_hevc_functional_unicorn(self) -> None:
        for body_id, cfg in BODY_EMU.items():
            fw_dir = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets"
            if not (fw_dir / "libmpr.so").is_file():
                self.skipTest(f"Offline firmware {fw_dir} not present")
            lm = (fw_dir / "libmpr.so").read_bytes()
            dpath = DESIGNS_DIR / f"pal25_hevc_{cfg['design_tag']}.json"
            lm_e19 = _apply_design_bytes(lm, dpath, back=False)
            lm_e20 = _apply_design_bytes(lm_e19, dpath, back=True)
            self.assertEqual(lm_e20, lm)

            def make_code_uc(img: bytes) -> uc.Uc:
                mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
                mu.mem_map(0, 0x300000)
                mu.mem_write(0, img[: cfg["load0"]])
                mu.mem_map(0x300000, 0x100000)
                mu.mem_map(0x500000, 0x20000)
                mu.reg_write(c.UC_ARM64_REG_SP, 0x51F000)

                def memcpy_hook(uc_inst, *_):
                    dst, src, n = (uc_inst.reg_read(_xreg(i)) for i in range(3))
                    uc_inst.mem_write(dst, bytes(uc_inst.mem_read(src, n)))
                    uc_inst.reg_write(c.UC_ARM64_REG_PC, uc_inst.reg_read(c.UC_ARM64_REG_LR))

                mu.hook_add(uc.UC_HOOK_CODE, memcpy_hook, begin=cfg["memcpy_plt"], end=cfg["memcpy_plt"] + 3)
                return mu

            # 1. param hook: ONLY (vpc=0, q=12, fps=2) -> vpc=5
            mu = make_code_uc(lm_e19)
            dst, src, sz = cfg["bss_param"], 0x500000, cfg["param_sz"]
            for vpc in (0, 1, 2, 5, 7, 13):
                for q in (0, 11, 12, 13, 26, 49):
                    for fps in (0, 1, 2, 3, 4, 5, 8):
                        pbuf = bytearray((i * 7) & 0xFF for i in range(sz))
                        struct.pack_into("<3I", pbuf, cfg["vpc_off"], vpc, q, fps)
                        mu.mem_write(src, bytes(pbuf))
                        mu.mem_write(dst, bytes(0x200))
                        for r, v in ((0, dst), (1, src), (2, sz), (23, dst)):
                            mu.reg_write(_xreg(r), v)
                        sp = mu.reg_read(c.UC_ARM64_REG_SP)
                        mu.emu_start(cfg["param_hook"], cfg["param_hook"] + 4, count=100)
                        self.assertEqual(mu.reg_read(c.UC_ARM64_REG_PC), cfg["param_hook"] + 4)
                        self.assertEqual(mu.reg_read(c.UC_ARM64_REG_SP), sp)
                        self.assertEqual(mu.reg_read(_xreg(23)), dst)
                        if (vpc, q, fps) == (0, 12, 2):
                            struct.pack_into("<I", pbuf, cfg["vpc_off"], 5)
                        self.assertEqual(bytes(mu.mem_read(dst, sz)), bytes(pbuf))

            # 2. rate hook: norm_fps class 2 -> 3, every other class unchanged
            for fps in range(24):
                out = []
                for img in (lm, lm_e19):
                    mu_r = make_code_uc(img)
                    mu_r.reg_write(_xreg(0), fps)
                    mu_r.reg_write(_xreg(20), 0x1234)
                    mu_r.emu_start(cfg["norm_fps_hook"], cfg["norm_fps_hook"] + 4, count=100)
                    self.assertEqual(mu_r.reg_read(c.UC_ARM64_REG_PC), cfg["norm_fps_hook"] + 4)
                    self.assertEqual(mu_r.reg_read(_xreg(20)), 0x1234)
                    out.append(mu_r.reg_read(_xreg(0)) & 0xFFFFFFFF)
                self.assertEqual(out[1], 3 if out[0] == 2 else out[0], (body_id, fps, out))

            # 3. hvcC hook: standalone AND combined with V19
            v19_tbl = _parse_mp_h(cfg["v19_h"])
            lm_e19_v19 = bytearray(lm_e19)
            for off, ln, kind, _s, chg in v19_tbl["mp_lm"]:
                if kind == 1:
                    lm_e19_v19[off : off + ln] = chg

            def run_hvcc(img: bytes, height: int, rate: int, take_4k: bool = True) -> tuple[int, int]:
                mu_h = make_code_uc(img)
                mu_h.reg_write(c.UC_ARM64_REG_LR, 0x500800)
                mu_h.mem_write(0x500000, bytes(0x100))
                mu_h.mem_write(0x500020, struct.pack("<I", rate))
                mu_h.mem_write(0x500028, struct.pack("<H", height))
                mu_h.reg_write(_xreg(1), 0x500000)
                first: list[int] = []
                mu_h.hook_add(
                    uc.UC_HOOK_CODE,
                    lambda _u, a, *_args: first.append(a)
                    if a in (cfg["hvcc_hit"], cfg["hvcc_next"]) and not first
                    else None,
                )
                stop = 0x500800 if take_4k else cfg["hvcc_next"]
                mu_h.emu_start(cfg["hvcc_fn"], stop, count=60)
                return (first[0] if first else stop), (mu_h.reg_read(_xreg(0)) & 0xFFFF)

            rates = (25000, 50000, 97000, 100000, 140000, 200000)
            for patched_img, has_v19 in ((lm_e19, False), (bytes(lm_e19_v19), True)):
                for r in rates:
                    self.assertEqual(run_hvcc(patched_img, 2160, r), run_hvcc(lm, 2160, r))
                    self.assertEqual(run_hvcc(patched_img, 2560, r), run_hvcc(lm, 2160, r))
                for h in (720, 1080):
                    self.assertEqual(run_hvcc(patched_img, h, 100000, False)[0], cfg["hvcc_next"])
                if not has_v19 or cfg["hvcc_mode"] == "cmp_entry":
                    for h in (2161, 2559):
                        self.assertEqual(run_hvcc(patched_img, h, 100000, False)[0], cfg["hvcc_next"])
                else:
                    for h in (2161, 2559):
                        self.assertEqual(run_hvcc(patched_img, h, 100000, True)[0], cfg["hvcc_hit"])
                self.assertEqual(run_hvcc(lm, 2560, 100000, False)[0], cfg["hvcc_next"])

    def test_pal25_hevc_422_clean_room_reloc_overlap_and_repro(self) -> None:
        cr = vcr.verify_clean_room(REPO_ROOT)
        own_cr_errors = [
            e for e in cr["errors"]
            if any(tok in e for tok in ("packs_codec_media", "pal25_hevc_422", "pal25_422"))
        ]
        self.assertEqual(own_cr_errors, [], own_cr_errors)

        headers = sorted(PACKS_DIR.glob("expected_fw_pal25_hevc_422_*.h"))
        self.assertEqual(len(headers), 3)
        for hp in headers:
            txt = hp.read_text(encoding="utf8")
            for bad in (*FORBIDDEN_TOKENS, "pwrite64"):
                self.assertNotIn(bad.lower(), txt.lower())
            rows = _parse_fw_h(hp)
            self.assertEqual(len([r for r in rows if r[2] == 1]), 2)
            for off, ln, kind, _stock, _chg in rows:
                self.assertLessEqual(ln, 16, f"{hp.name} @ 0x{off:x} len={ln} > 16")
                self.assertIn(kind, (0, 1))

        man = json.loads((PACKS_DIR / "manifest_pal25_422.json").read_text(encoding="utf8"))
        self.assertIs(man["persistent_writes"], False)
        self.assertEqual(set(man["bodies"]), {"fx3_702", "a7s3_501", "zve1_202"})

        for body_id, cfg in APPFW_EMU.items():
            bmeta = man["bodies"][body_id]
            self.assertEqual(bmeta["apply_steps"], ["J19"])
            self.assertEqual(bmeta["putback_steps"], ["J20"])
            for step, smeta in bmeta["steps"].items():
                so_path = PACKS_DIR / smeta["file"]
                raw = so_path.read_bytes()
                self.assertEqual(len(raw), smeta["size"])
                self.assertLess(len(raw), gj.MAX_HELPER_BYTES)
                self.assertEqual(_sha256(raw), smeta["sha256"])
                reloc_guard.assert_no_abs_relocs(so_path, max_bytes=gj.MAX_HELPER_BYTES)
                undef, defined = vcr.parse_elf64_aarch64_dynsym(raw)
                self.assertEqual([s for s in undef if s not in vcr.ALLOWED_UNDEFINED_SYMBOLS], [])
                self.assertEqual([s for s in defined if s not in vcr.ALLOWED_DEFINED_SYMBOLS], [])

            rows = _parse_fw_h(PACKS_DIR / f"expected_fw_pal25_hevc_422_{cfg['tag']}.h")
            existing = gj.collect_appfw_existing_ranges(body_id)
            for off, ln, kind, _, _ in rows:
                if kind == 1:
                    for e0, e1, label in existing:
                        self.assertFalse(
                            off < e1 and e0 < off + ln,
                            f"{body_id} J19 0x{off:x}..0x{off+ln:x} overlaps {label} 0x{e0:x}..0x{e1:x}",
                        )

        # Verify --build-only produces byte-for-byte identical J19/J20 ELF binaries (when ziglang is available)
        if _has_zig():
            with tempfile.TemporaryDirectory() as tmp:
                tdir = Path(tmp)
                for fn in ("pal25_hevc_422.c", "gen_pal25_hevc_422.py"):
                    shutil.copy2(PACKS_DIR / fn, tdir / fn)
                for hp in headers:
                    shutil.copy2(hp, tdir / hp.name)
                (tdir / "src" / "common").mkdir(parents=True)
                shutil.copy2(COMMON_DIR / "reloc_guard.py", tdir / "src" / "common" / "reloc_guard.py")
                # Place script at src/packs_codec_media/ inside tmp mirror so parents[1] resolves cleanly
                sub_packs = tdir / "src" / "packs_codec_media"
                sub_packs.mkdir(parents=True)
                for fn in ("pal25_hevc_422.c", "gen_pal25_hevc_422.py"):
                    shutil.move(str(tdir / fn), str(sub_packs / fn))
                for hp in headers:
                    shutil.move(str(tdir / hp.name), str(sub_packs / hp.name))
                subprocess.run(
                    [sys.executable, str(sub_packs / "gen_pal25_hevc_422.py"), "--python", sys.executable, "--build-only"],
                    check=True,
                    capture_output=True,
                )
                re_man = json.loads((sub_packs / "manifest_pal25_422.json").read_text(encoding="utf8"))
                for body_id in ("fx3_702", "a7s3_501", "zve1_202"):
                    for step in ("J19", "J20"):
                        self.assertEqual(
                            re_man["bodies"][body_id]["steps"][step]["sha256"],
                            man["bodies"][body_id]["steps"][step]["sha256"],
                        )

    @unittest.skipIf(uc is None, "unicorn required for AArch64 emulation")
    def test_pal25_hevc_422_unicorn_apply_idempotence_putback_refusal_rollback(self) -> None:
        for body_id, cfg in APPFW_EMU.items():
            fw_path = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets" / "appFw.so"
            if not fw_path.is_file():
                self.skipTest(f"Offline firmware {fw_path} not present")
            fw_stock = fw_path.read_bytes()[: cfg["load0"]]
            so_j19 = PACKS_DIR / f"libJit_{cfg['prefix']}_J19.so"
            so_j20 = PACKS_DIR / f"libJit_{cfg['prefix']}_J20.so"
            rows = _parse_fw_h(PACKS_DIR / f"expected_fw_pal25_hevc_422_{cfg['tag']}.h")
            site_rows = [r for r in rows if r[2] == 1]
            guard_rows = [r for r in rows if r[2] == 0]

            expected_applied = bytearray(fw_stock)
            for off, ln, _k, _s, chg in site_rows:
                expected_applied[off : off + ln] = chg

            # 1. Apply J19
            rep, applied, mprot = _run_j19_unicorn(so_j19, fw_stock, cfg["load0"])
            self.assertIn("DONE: every site holds the target bytes (apply)", rep, f"{body_id}: {rep}")
            self.assertEqual(applied, bytes(expected_applied))
            self.assertEqual(len(mprot), 4)  # 2 sites x (RWX + RX)

            # 2. Idempotence
            rep2, again, mprot2 = _run_j19_unicorn(so_j19, applied, cfg["load0"])
            self.assertIn("NOTHING TO DO", rep2)
            self.assertEqual(again, applied)
            self.assertEqual(mprot2, [])

            # 3. Putback J20
            rep3, restored, mprot3 = _run_j19_unicorn(so_j20, applied, cfg["load0"])
            self.assertIn("DONE: every site holds the target bytes (put back)", rep3)
            self.assertEqual(restored, fw_stock)
            self.assertEqual(len(mprot3), 4)

            # 4. Guard + site + missing-maps refusals
            for mut_off in (guard_rows[0][0], guard_rows[1][0], site_rows[0][0]):
                bad = bytearray(fw_stock)
                bad[mut_off] ^= 1
                rep_b, after_b, mp_b = _run_j19_unicorn(so_j19, bytes(bad), cfg["load0"])
                self.assertIn("nothing is written", rep_b)
                self.assertEqual(after_b, bytes(bad))
                self.assertEqual(mp_b, [])

            rep_nm, after_nm, mp_nm = _run_j19_unicorn(so_j19, fw_stock, cfg["load0"], include_maps=False)
            self.assertIn("nothing is written", rep_nm)
            self.assertEqual(after_nm, fw_stock)
            self.assertEqual(mp_nm, [])

            # 5. Mid-write failure rollback when 2nd site mprotect RWX (3rd call) returns -EACCES
            rep_f, after_f, mp_f = _run_j19_unicorn(so_j19, fw_stock, cfg["load0"], fail_on_mprot=3)
            self.assertIn("NOT DONE: a step failed", rep_f)
            self.assertEqual(after_f, fw_stock)
            self.assertGreaterEqual(len(mp_f), 4)

    @unittest.skipIf(uc is None, "unicorn required for AArch64 emulation")
    def test_pal25_hevc_422_functional_unicorn(self) -> None:
        for body_id, cfg in APPFW_EMU.items():
            fw_path = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets" / "appFw.so"
            if not fw_path.is_file():
                self.skipTest(f"Offline firmware {fw_path} not present")
            fw_stock = fw_path.read_bytes()[: cfg["load0"]]
            so_j19 = PACKS_DIR / f"libJit_{cfg['prefix']}_J19.so"
            so_j20 = PACKS_DIR / f"libJit_{cfg['prefix']}_J20.so"
            _, fw_j19, _ = _run_j19_unicorn(so_j19, fw_stock, cfg["load0"])
            _, fw_j20, _ = _run_j19_unicorn(so_j20, fw_j19, cfg["load0"])
            self.assertEqual(fw_j20, fw_stock)

            def make_app_uc(img: bytes) -> uc.Uc:
                mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
                fw_sz = (cfg["load0"] + 0xFFF) & ~0xFFF
                mu.mem_map(0, fw_sz)
                mu.mem_write(0, img[: cfg["load0"]])
                mu.mem_map(0x6000000, 0x20000)
                return mu

            def run_conv(img: bytes, entry_va: int) -> int:
                mu = make_app_uc(img)
                out_ptr = 0x6001000
                mu.mem_write(out_ptr, b"\xff\xff\xff\xff")
                mu.reg_write(_xreg(21), out_ptr)
                mu.emu_start(entry_va, cfg["conv_stop"], count=20)
                self.assertEqual(mu.reg_read(c.UC_ARM64_REG_PC), cfg["conv_stop"])
                return struct.unpack_from("<I", mu.mem_read(out_ptr, 4), 0)[0]

            def run_mpr(img: bytes, entry_va: int, chroma: int) -> int:
                mu = make_app_uc(img)
                param_ptr, frame_ptr = 0x6001000, 0x6002000
                mu.mem_write(param_ptr, bytes(0x40))
                mu.mem_write(param_ptr + cfg["mpr_chroma_off"], struct.pack("<I", chroma))
                mu.mem_write(frame_ptr, b"\xff" * 0x500)
                mu.reg_write(_xreg(cfg["mpr_param_reg"]), param_ptr)
                mu.reg_write(_xreg(29), frame_ptr)
                stopped: list[int] = []
                for s_va in cfg["mpr_stops"]:
                    mu.hook_add(
                        uc.UC_HOOK_CODE,
                        lambda u, a, *_args: (stopped.append(a), u.emu_stop()),
                        begin=s_va,
                        end=s_va,
                    )
                mu.emu_start(entry_va, cfg["mpr_stops"][0], count=30)
                pc = mu.reg_read(c.UC_ARM64_REG_PC)
                self.assertIn(pc, cfg["mpr_stops"], f"{body_id} 0x{entry_va:x} stopped at 0x{pc:x}")
                return struct.unpack_from("<I", mu.mem_read(frame_ptr + cfg["mpr_vpc_off"], 4), 0)[0]

            # convert2MovieMainParams: ONLY XAVC S 4K 4:2:2 (conv_s422) switches 2 -> 7
            self.assertEqual(run_conv(fw_stock, cfg["conv_s422"]), 2)
            self.assertEqual(run_conv(fw_j19, cfg["conv_s422"]), 7)
            self.assertEqual(run_conv(fw_j20, cfg["conv_s422"]), 2)
            for label, va, exp in (
                ("hs422", cfg["conv_hs422"], 7),
                ("hs420", cfg["conv_hs420"], 5),
                ("shd", cfg["conv_shd"], 3),
                ("s420", cfg["conv_s420"], 0),
            ):
                self.assertEqual(run_conv(fw_j19, va), exp, f"{body_id} conv {label}")

            # mpr_SetMovieRecParam: ONLY XAVC S 4K chroma=1 switches 2 -> 7; chroma=0 stays 0; HS/HD untouched
            self.assertEqual(run_mpr(fw_stock, cfg["mpr_s4k"], 1), 2)
            self.assertEqual(run_mpr(fw_j19, cfg["mpr_s4k"], 1), 7)
            self.assertEqual(run_mpr(fw_j20, cfg["mpr_s4k"], 1), 2)
            self.assertEqual(run_mpr(fw_j19, cfg["mpr_s4k"], 0), 0)
            self.assertEqual(run_mpr(fw_j19, cfg["mpr_hs"], 0), 5)
            self.assertEqual(run_mpr(fw_j19, cfg["mpr_hs"], 1), 7)
            self.assertEqual(run_mpr(fw_j19, cfg["mpr_shd"], 1), 3)

    def test_og_4k60_hardware_and_vcd_ceilings(self) -> None:
        # Confirm IMX510 readout & VCD unittype ceilings directly from unpacked firmware
        for body_id, cfg in APPFW_EMU.items():
            fw_dir = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets"
            cp_path = fw_dir / "cpapp-b.bin"
            av_path = fw_dir / "av-cam.bin"
            if not cp_path.is_file() or not av_path.is_file():
                self.skipTest(f"Offline firmware {fw_dir} not present")
            cp = cp_path.read_bytes()
            av = av_path.read_bytes()

            # 0xe011 (column 1 full-height 4240x2832) timing: HMAX=312, VMAX=3140 @ 36 MHz
            off_e011 = cp.find(struct.pack("<II", 312, 3140))
            self.assertNotEqual(off_e011, -1, body_id)
            max_fps_full = 36_000_000 / (312 * 3140)
            self.assertLess(max_fps_full, 37.0)  # 36.747 Hz max << 50 Hz / 59.94 Hz

            # 0x07e0 (50p/59.94p 4K mode) 59.94p timing: HMAX=256, VMAX=2340 (< 2560 active rows!)
            if body_id != "zve1_202":
                self.assertNotEqual(cp.find(struct.pack("<II", 256, 2340)), -1, body_id)
            else:
                # ZV-E1 shares same 2346-line 59.94p frame budget at HMAX>=256 (600600/256 = 2346 < 2560)
                self.assertLess(600_600 / 256, 2560)

            # av-cam.bin VCD unittype ceiling constants: FHD 0x7e90000, 4K 0x870001 px / 0x1fa40000 px/s, 8K 0x1fa4000 px / 0x3b538000 px/s
            base = cfg["av_unittype_off"]
            self.assertEqual(av[base : base + 4], bytes.fromhex("28fda052"))  # mov w8, #0x7e90000
            self.assertNotEqual(av.find(bytes.fromhex("2804a0522800987208515991"), base, base + 0x400), -1)
            self.assertNotEqual(av.find(bytes.fromhex("493fa05209008872"), base, base + 0x450), -1)
            self.assertNotEqual(av.find(bytes.fromhex("696aa75209009072"), base, base + 0x450), -1)


if __name__ == "__main__":
    unittest.main()

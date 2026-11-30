#!/usr/bin/env python3
"""Offline ELF32/Capstone gate, strict No-VFP Cortex-A5 Unicorn emulation, and Jiritsu MOUNT tests for a7c_203 Kit v6."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = REPO_ROOT.parent
CLI_DIR = REPO_ROOT / "cli"
CT1_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
CT6_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT6_memory_read_check"

for _p in (CLI_DIR, CT1_DIR, CT6_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import ct1_common as c  # noqa: E402
import ct6_level1_run as R  # noqa: E402
import studio_cli  # noqa: E402
import studio_step_run as ssr  # noqa: E402

STUDIO_CLI = CLI_DIR / "studio_cli.py"
KIT_DIR = REPO_ROOT / "kits" / "a7c_203"
FW_DIR = Path(os.environ.get("SONY_A7C_FW_DIR", str(WORKSPACE_ROOT / "firmwares" / "a7c" / "ghidra_targets")))

LIB_MAX = 65520
EXPECTED_HELPERS = (
    "libJit_a7c_check.so",
    "libJit_a7c_dump.so",
    "libJit_a7c_S1.so",
    "libJit_a7c_S2.so",
    "libJit_a7c_S16.so",
    "libJit_a7c_S17.so",
    "libJit_a7c_L5.so",
    "libJit_a7c_L6.so",
    "libJit_a7c_V19.so",
    "libJit_a7c_V20.so",
    "libJit_a7c_M1.so",
    "libJit_a7c_M2.so",
    "libJit_a7c_C1.so",
    "libJit_a7c_C2.so",
    "libJit_a7c_L16.so",
    "libJit_a7c_L17.so",
    "libJit_a7c_L19.so",
    "libJit_a7c_L20.so",
)

MPR_BASE = 0x40000000
SEN_BASE = 0x41000000
JIT_BASE = 0x42000000
LO_BASE = 0x43000000
VU_BASE = 0x45000000
LOW_DDR_MAP = 0x5F000000
DDR_PHYS = 0x035C6000
DDR_MAP = 0x60000000
AV_LOW_PHYS = 0x03500000

T14_OFF = 0xCCA514
T14_STRIDE = 0x78
T14_HMAX_OFF = 8


def _run_cli(*args: str) -> tuple[int, dict[str, Any]]:
    proc = subprocess.run(
        [sys.executable, "-B", str(STUDIO_CLI), *args],
        capture_output=True,
        text=True,
        encoding="utf8",
    )
    data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, data


def _parse_elf32_arm(blob: bytes) -> dict[str, Any]:
    if len(blob) < 52 or blob[:4] != b"\x7fELF":
        raise AssertionError("Not an ELF binary")
    ei_class, ei_data = blob[4], blob[5]
    if ei_class != 1 or ei_data != 1:
        raise AssertionError(f"Expected ELF32 LSB, got class={ei_class} data={ei_data}")
    e_type, e_machine = struct.unpack_from("<HH", blob, 16)
    if e_type != 3 or e_machine != 40:
        raise AssertionError(f"Expected ET_DYN(3)/EM_ARM(40), got type={e_type} machine={e_machine}")

    e_phoff, e_shoff = struct.unpack_from("<II", blob, 28)
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", blob, 42)

    exec_segments: list[tuple[int, int, int, int]] = []
    pt_loads: list[tuple[int, int, int, int]] = []
    pt_load_flags: list[tuple[int, int, int, int, int]] = []
    dyn_entries: dict[int, int] = {}
    for idx in range(e_phnum):
        off = e_phoff + idx * e_phentsize
        p_type, p_off, p_va, _p_pa, p_filesz, p_memsz, p_flags, _p_align = struct.unpack_from("<8I", blob, off)
        if p_type == 1:  # PT_LOAD
            pt_loads.append((p_off, p_va, p_filesz, p_memsz))
            pt_load_flags.append((p_off, p_va, p_filesz, p_memsz, p_flags))
            if p_flags & 1:  # PF_X
                exec_segments.append((p_off, p_va, p_filesz, p_memsz))
        elif p_type == 2:  # PT_DYNAMIC
            for j in range(0, p_filesz, 8):
                tag, val = struct.unpack_from("<ii", blob, p_off + j)
                if tag == 0:
                    break
                dyn_entries[tag] = val

    sections: list[tuple[int, int, int, int, int, int, int, int, int, int]] = []
    for idx in range(e_shnum):
        off = e_shoff + idx * e_shentsize
        sections.append(struct.unpack_from("<10I", blob, off))

    shstr = b""
    if 0 <= e_shstrndx < len(sections):
        sh = sections[e_shstrndx]
        shstr = blob[sh[4] : sh[4] + sh[5]]

    undef_syms: list[str] = []
    exec_sections: list[tuple[str, int, int, int]] = []
    for sh in sections:
        sh_name, sh_type, sh_flags, sh_addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize = sh
        end_null = shstr.find(b"\x00", sh_name)
        name = shstr[sh_name : end_null if end_null != -1 else len(shstr)].decode("utf8", "replace")
        if sh_flags & 4:  # SHF_EXECINSTR
            exec_sections.append((name, sh_offset, sh_addr, sh_size))
        if sh_type == 11:  # SHT_DYNSYM
            str_sh = sections[sh_link]
            strtab = blob[str_sh[4] : str_sh[4] + str_sh[5]]
            entsize = sh_entsize or 16
            for sym_idx in range(sh_size // entsize):
                st_name, _st_val, _st_sz, _st_info, _st_other, st_shndx = struct.unpack_from(
                    "<IIIBBH", blob, sh_offset + sym_idx * entsize
                )
                if sym_idx == 0 and st_name == 0:
                    continue
                s_end = strtab.find(b"\x00", st_name)
                sym_name = strtab[st_name : s_end if s_end != -1 else len(strtab)].decode("utf8", "replace")
                if st_shndx == 0:
                    undef_syms.append(sym_name)

    return {
        "pt_loads": pt_loads,
        "pt_load_flags": pt_load_flags,
        "exec_segments": exec_segments,
        "exec_sections": exec_sections,
        "dyn_entries": dyn_entries,
        "undef_syms": undef_syms,
    }


def _init_a7c_runtime_bss(avcam: bytearray, tv_mode: str) -> None:
    """Initialize runtime-populated T14 and camera-core .bss tables for offline Unicorn emulation."""
    if tv_mode == "ntsc":
        h28, h27 = 525, 1
    elif tv_mode == "pal":
        h28, h27 = 1, 525
    elif tv_mode == "invalid_neither":
        h28, h27 = 1, 1
    elif tv_mode == "invalid_both":
        h28, h27 = 525, 525
    else:
        raise ValueError(f"Unknown tv_mode: {tv_mode!r}")

    struct.pack_into("<I", avcam, T14_OFF + 28 * T14_STRIDE + T14_HMAX_OFF, h28)
    struct.pack_into("<I", avcam, T14_OFF + 27 * T14_STRIDE + T14_HMAX_OFF, h27)

    # Simulate live liro ft_backup mutation at 0x00d8..0x041c observed in hardware klog (635c60d8-635c641c).
    avcam[0xD8:0x41C] = bytes(((i * 37 + 0x5A) & 0xFF) for i in range(0x41C - 0xD8))

    # Stock PAL runtime state
    struct.pack_into("<I", avcam, 0xCCB20C, 3376)
    struct.pack_into("<II", avcam, 0xCCB224, 823, 1718)
    avcam[0xCCC050] = 0x26
    struct.pack_into("<H", avcam, 0xEFCCBC, 6308)
    struct.pack_into("<H", avcam, 0xEFCCC6, 6308)

    # Stock NTSC runtime state
    struct.pack_into("<I", avcam, 0xCCB284, 3376)
    struct.pack_into("<II", avcam, 0xCCB29C, 836, 1718)
    avcam[0xCCC080] = 0x26
    struct.pack_into("<H", avcam, 0xEFCCD0, 6302)
    struct.pack_into("<H", avcam, 0xEFCCDA, 6302)


def _is_arm32_fp_simd_word(w: int) -> bool:
    """Pure-Python ARM32 instruction word detector for VFP (CP10/CP11) and NEON."""
    top8 = (w >> 24) & 0xFF
    cond = (w >> 28) & 0xF
    if ((w >> 25) & 0x7) in (0b110, 0b111) and ((w >> 24) & 0xF) != 0xF:
        if ((w >> 8) & 0xF) in (10, 11):
            return True
    if cond == 0xF:
        if top8 in (0xF2, 0xF3) or (w & 0xFF100000) == 0xF4000000:
            return True
    return False


class TestA7cV2BinaryGate(unittest.TestCase):
    def test_manifest_elf32_and_zero_fp_simd_disassembly(self) -> None:
        self.assertTrue(_is_arm32_fp_simd_word(0xEE000A10))   # vmov s0, r0
        self.assertTrue(_is_arm32_fp_simd_word(0xF2000D40))   # vadd.f32 q0, q0, q0
        self.assertTrue(_is_arm32_fp_simd_word(0xF420070F))   # vld1.8 {d0}, [r0]
        self.assertFalse(_is_arm32_fp_simd_word(0xE3A00000))  # mov r0, #0
        self.assertFalse(_is_arm32_fp_simd_word(0xEF000000))  # svc #0

        try:
            from capstone import CS_ARCH_ARM, CS_MODE_ARM, Cs
            import capstone.arm_const as ac
        except ImportError:
            cs = None
            fp_groups: set[int] = set()
        else:
            cs = Cs(CS_ARCH_ARM, CS_MODE_ARM)
            cs.detail = True
            cs.skipdata = True
            fp_groups = {
                getattr(ac, name)
                for name in (
                    "ARM_GRP_VFP2",
                    "ARM_GRP_VFP3",
                    "ARM_GRP_VFP4",
                    "ARM_GRP_NEON",
                    "ARM_GRP_DPVFP",
                    "ARM_GRP_FPVMLX",
                    "ARM_GRP_FPARMV8",
                )
                if hasattr(ac, name)
            }

        man = json.loads((KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        self.assertIs(man["persistent_writes"], False)
        self.assertEqual(man["body_id"], "a7c_203")
        self.assertEqual(man["firmware"], "2.03")

        disk_sos = sorted(p.name for p in KIT_DIR.glob("*.so"))
        self.assertEqual(disk_sos, sorted(EXPECTED_HELPERS))

        entries: list[tuple[str, dict[str, Any]]] = list(man["readonly"].items()) + list(man["steps"].items())
        self.assertEqual(sorted(v["file"] for _, v in entries), sorted(EXPECTED_HELPERS))

        fp_prefixes = ("v", "fld", "fst", "fcp", "fmd", "fmr")

        for step_id, entry in entries:
            so_path = KIT_DIR / entry["file"]
            blob = so_path.read_bytes()
            self.assertLessEqual(len(blob), LIB_MAX, f"{step_id}: {entry['file']} exceeds {LIB_MAX} bytes")
            self.assertEqual(len(blob), entry["size"], f"{step_id}: size mismatch")
            self.assertEqual(hashlib.sha256(blob).hexdigest(), entry["sha256"], f"{step_id}: sha256 mismatch")

            elf = _parse_elf32_arm(blob)
            self.assertEqual(elf["undef_syms"], [], f"{step_id}: unexpected undefined symbols {elf['undef_syms']}")
            self.assertGreater(len(elf["exec_segments"]), 0, f"{step_id}: missing executable PT_LOAD segment")

            for p_off, p_va, p_filesz, _p_memsz in elf["exec_segments"]:
                seg = blob[p_off : p_off + p_filesz]
                for off in range(0, len(seg) - 3, 4):
                    w = struct.unpack_from("<I", seg, off)[0]
                    self.assertFalse(
                        _is_arm32_fp_simd_word(w),
                        f"{step_id}: forbidden ARM32 FP/SIMD word 0x{w:08x} @ 0x{p_va + off:x}",
                    )
                if cs is not None:
                    insns = list(cs.disasm(seg, p_va))
                    self.assertGreater(len(insns), 0, f"{step_id}: no instructions decoded in executable PT_LOAD")
                    for ins in insns:
                        if ins.mnemonic == ".byte":
                            continue
                        bad_grp = set(ins.groups) & fp_groups
                        self.assertFalse(
                            bad_grp or ins.mnemonic.startswith(fp_prefixes),
                            f"{step_id}: forbidden FP/SIMD insn {ins.mnemonic} {ins.op_str} @ {ins.address:#x}",
                        )


class TestA7cV2NoVfpUnicornEmu(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            import unicorn  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest("unicorn not installed in this Python interpreter") from exc
        if (
            not (FW_DIR / "av-cam.bin").is_file()
            or not (FW_DIR / "libmpr.so").is_file()
            or not (FW_DIR / "libObj.so").is_file()
            or not (FW_DIR / "viewUnified2.so").is_file()
        ):
            raise unittest.SkipTest(f"Offline a7C firmware binaries not present at {FW_DIR}")
        cls.raw_avcam = (FW_DIR / "av-cam.bin").read_bytes()
        cls.stock_libmpr = (FW_DIR / "libmpr.so").read_bytes()
        cls.stock_sencore = (FW_DIR / "libsencore.so").read_bytes()
        cls.stock_jiritsu = (FW_DIR / "libJiritsu.so").read_bytes()
        cls.stock_libobj = (FW_DIR / "libObj.so").read_bytes()
        cls.stock_viewunified = (FW_DIR / "viewUnified2.so").read_bytes()
        cls.libmpr_loads = _parse_elf32_arm(cls.stock_libmpr)["pt_load_flags"]
        cls.libobj_loads = _parse_elf32_arm(cls.stock_libobj)["pt_load_flags"]
        cls.viewunified_loads = _parse_elf32_arm(cls.stock_viewunified)["pt_load_flags"]
        assert len(cls.libmpr_loads) == 2, f"Expected 2 PT_LOAD segments in libmpr.so, got {cls.libmpr_loads}"
        assert len(cls.libobj_loads) == 2, f"Expected 2 PT_LOAD segments in libObj.so, got {cls.libobj_loads}"
        assert len(cls.viewunified_loads) == 2, f"Expected 2 PT_LOAD segments in viewUnified2.so, got {cls.viewunified_loads}"

    def _new_state(self, tv_mode: str = "ntsc") -> tuple[bytearray, bytes, bytearray]:
        avcam = bytearray(self.raw_avcam)
        _init_a7c_runtime_bss(avcam, tv_mode)
        return avcam, bytes(avcam), bytearray(self.stock_libmpr)

    def _run_helper_strict_no_vfp(
        self,
        so_name: str,
        avcam: bytearray,
        libmpr: bytearray,
        *,
        libobj: bytearray | None = None,
        viewunified: bytearray | None = None,
        result_fallback: bool = False,
        fail_av_pread_on_write_n: int | None = None,
        fail_lm_pwrite_n: int | None = None,
        fail_lo_pwrite_n: int | None = None,
        fail_vu_pwrite_n: int | None = None,
        cacheflush_calls: list[tuple[int, int]] | None = None,
    ) -> str:
        try:
            from unicorn import UC_ARCH_ARM, UC_HOOK_INTR, UC_MODE_ARM, Uc
            from unicorn.arm_const import (
                UC_ARM_REG_LR,
                UC_ARM_REG_R0,
                UC_ARM_REG_R1,
                UC_ARM_REG_R2,
                UC_ARM_REG_R4,
                UC_ARM_REG_R5,
                UC_ARM_REG_R7,
                UC_ARM_REG_SP,
            )
        except ImportError:
            self.skipTest("unicorn not installed")

        blob = (KIT_DIR / so_name).read_bytes()
        elf = _parse_elf32_arm(blob)
        dyn = elf["dyn_entries"]

        # Strict No-VFP ARM32 CPU: do NOT enable C1_C0_2 or FPEXC VFP bits.
        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        base = 0x10000000
        max_end = max(p_va + p_memsz for _po, p_va, _pf, p_memsz in elf["pt_loads"])
        uc.mem_map(base, ((max_end + 0xFFF) & ~0xFFF) + 0x10000)
        for p_off, p_va, p_filesz, _p_memsz in elf["pt_loads"]:
            uc.mem_write(base + p_va, blob[p_off : p_off + p_filesz])

        if libobj is None:
            libobj = bytearray(self.stock_libobj)
        if viewunified is None:
            viewunified = bytearray(self.stock_viewunified)

        # Map libmpr.so, libObj.so, and viewUnified2.so PT_LOAD segments accurately (with real +0x8000 VA bias on PT_LOAD[1]).
        maps_lines: list[str] = []
        proc_libs = (
            (MPR_BASE, libmpr, self.libmpr_loads, "/usr/lib/libmpr.so"),
            (LO_BASE, libobj, self.libobj_loads, "/usr/lib/libObj.so"),
            (VU_BASE, viewunified, self.viewunified_loads, "/usr/lib/viewUnified2.so"),
        )
        for lib_base, lib_buf, lib_loads, lib_path in proc_libs:
            lib_max_end = max(p_va + p_memsz for _po, p_va, _pf, p_memsz, _pfl in lib_loads)
            lib_map_sz = ((lib_max_end + 0xFFF) & ~0xFFF) + 0x1000
            uc.mem_map(lib_base, lib_map_sz)
            for p_off, p_va, p_filesz, p_memsz, p_flags in lib_loads:
                uc.mem_write(lib_base + p_va, bytes(lib_buf[p_off : p_off + p_filesz]))
                seg_lo = lib_base + (p_va & ~0xFFF)
                seg_hi = lib_base + ((p_va + p_memsz + 0xFFF) & ~0xFFF)
                seg_fo = p_off & ~0xFFF
                perm = (
                    ("r" if p_flags & 4 else "-")
                    + ("w" if p_flags & 2 else "-")
                    + ("x" if p_flags & 1 else "-")
                    + "p"
                )
                maps_lines.append(f"{seg_lo:08x}-{seg_hi:08x} {perm} {seg_fo:08x} 00:00 0 {lib_path}")

        uc.mem_map(LOW_DDR_MAP, 0x100000)
        ddr_sz = (len(avcam) + 0x10000 + 0xFFF) & ~0xFFF
        uc.mem_map(DDR_MAP, ddr_sz)
        uc.mem_write(DDR_MAP, bytes(avcam))

        if 17 in dyn:  # DT_REL
            rel_off = base + dyn[17]
            for j in range(0, dyn[18], 8):  # DT_RELSZ
                r_off, r_info = struct.unpack("<II", uc.mem_read(rel_off + j, 8))
                cur, = struct.unpack("<I", uc.mem_read(base + r_off, 4))
                if (r_info & 0xFF) == 23:  # R_ARM_RELATIVE
                    uc.mem_write(base + r_off, struct.pack("<I", base + cur))

        init_fn, = struct.unpack("<I", uc.mem_read(base + dyn[25], 4))  # DT_INIT_ARRAY
        uc.mem_map(0x20000000, 0x20000)
        uc.reg_write(UC_ARM_REG_SP, 0x2001F000)
        uc.reg_write(UC_ARM_REG_LR, 0xDEAD0000)

        out = bytearray()
        maps_txt = (
            "\n".join(maps_lines)
            + "\n"
            + f"{SEN_BASE:08x}-{SEN_BASE + len(self.stock_sencore):08x} r-xp 00000000 00:00 0 /usr/lib/libsencore.so\n"
            + f"{JIT_BASE:08x}-{JIT_BASE + len(self.stock_jiritsu):08x} r-xp 00000000 00:00 0 /usr/lib/libJiritsu.so\n"
        ).encode()
        file_blobs = {
            "/proc/cmdline": b"console=ttyAMA0 mem=976M@0x02E68000 memrsv=0x1A5E000@0x02E68000\n",
            "/proc/self/maps": maps_txt,
            "/usr/lib/libmpr.so": self.stock_libmpr,
            "/usr/lib/libsencore.so": self.stock_sencore,
            "/usr/lib/libJiritsu.so": self.stock_jiritsu,
            "/usr/lib/libObj.so": self.stock_libobj,
            "/usr/lib/viewUnified2.so": self.stock_viewunified,
            "/proc/version": b"Linux version 4.14.0\n",
            "/proc/iomem": b"",
            "/proc/mounts": b"",
            "/proc/modules": b"",
            "/proc/meminfo": b"",
            "/proc/self/status": b"",
        }
        fds: dict[int, list[Any]] = {}
        next_fd = [10]
        rw_mmap_count = [0]
        lm_pwrite_count = [0]
        lo_pwrite_count = [0]
        vu_pwrite_count = [0]
        injected_av_fail_done = [False]

        def read_cstr(addr: int) -> str:
            raw = bytearray()
            while True:
                ch = uc.mem_read(addr + len(raw), 1)[0]
                if ch == 0:
                    break
                raw.append(ch)
            return raw.decode("latin1", "replace")

        def on_intr(emu: Uc, _intno: int, _ud: object) -> None:
            nr = emu.reg_read(UC_ARM_REG_R7)
            if nr == 322:  # openat(AT_FDCWD, path, flags, mode)
                path = read_cstr(emu.reg_read(UC_ARM_REG_R1))
                fd = next_fd[0]
                next_fd[0] += 1
                if path in file_blobs:
                    fds[fd] = ["MEM", file_blobs[path], 0]
                elif path == "/dev/mem":
                    fds[fd] = ["DEVMEM"]
                elif path == "/proc/self/mem":
                    fds[fd] = ["PROCMEM"]
                elif path == "/tmp_network/readcheck_result.txt":
                    if result_fallback:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFE)  # -ENOENT
                        return
                    fds[fd] = ["RESULT"]
                elif path == "/tmp/jiritsu/readcheck_result.txt":
                    if not result_fallback:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFE)  # -ENOENT
                        return
                    fds[fd] = ["RESULT"]
                elif path.startswith(("/sys/", "/log")):
                    fds[fd] = ["MEM", b"", 0]
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFE)
                    return
                emu.reg_write(UC_ARM_REG_R0, fd)
            elif nr == 3:  # read
                fd = emu.reg_read(UC_ARM_REG_R0)
                buf = emu.reg_read(UC_ARM_REG_R1)
                cnt = emu.reg_read(UC_ARM_REG_R2)
                ent = fds.get(fd)
                if ent and ent[0] == "MEM":
                    data, pos = ent[1], ent[2]
                    chunk = data[pos : pos + cnt]
                    emu.mem_write(buf, chunk)
                    ent[2] = pos + len(chunk)
                    emu.reg_write(UC_ARM_REG_R0, len(chunk))
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 4:  # write
                fd = emu.reg_read(UC_ARM_REG_R0)
                buf = emu.reg_read(UC_ARM_REG_R1)
                cnt = emu.reg_read(UC_ARM_REG_R2)
                ent = fds.get(fd)
                if ent and ent[0] == "RESULT":
                    out.extend(bytes(emu.mem_read(buf, cnt)))
                emu.reg_write(UC_ARM_REG_R0, cnt)
            elif nr == 6:  # close
                emu.reg_write(UC_ARM_REG_R0, 0)
            elif nr == 180:  # pread64(fd, buf, count, pad, off_lo, off_hi)
                buf = emu.reg_read(UC_ARM_REG_R1)
                cnt = emu.reg_read(UC_ARM_REG_R2)
                phys = emu.reg_read(UC_ARM_REG_R4)
                off_av = phys - DDR_PHYS
                if (
                    fail_av_pread_on_write_n is not None
                    and not injected_av_fail_done[0]
                    and rw_mmap_count[0] == fail_av_pread_on_write_n
                ):
                    injected_av_fail_done[0] = True
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                    return
                if 0 <= off_av <= len(avcam) - cnt:
                    emu.mem_write(buf, bytes(emu.mem_read(DDR_MAP + off_av, cnt)))
                    emu.reg_write(UC_ARM_REG_R0, cnt)
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
            elif nr == 181:  # pwrite64(fd, buf, count, pad, off_lo, off_hi)
                buf = emu.reg_read(UC_ARM_REG_R1)
                cnt = emu.reg_read(UC_ARM_REG_R2)
                va = emu.reg_read(UC_ARM_REG_R4)
                in_mpr = any(
                    MPR_BASE + p_va <= va and va + cnt <= MPR_BASE + p_va + p_filesz
                    for _po, p_va, p_filesz, _pm, _pf in self.libmpr_loads
                )
                in_lo = any(
                    LO_BASE + p_va <= va and va + cnt <= LO_BASE + p_va + p_filesz
                    for _po, p_va, p_filesz, _pm, _pf in self.libobj_loads
                )
                in_vu = any(
                    VU_BASE + p_va <= va and va + cnt <= VU_BASE + p_va + p_filesz
                    for _po, p_va, p_filesz, _pm, _pf in self.viewunified_loads
                )
                if in_mpr:
                    lm_pwrite_count[0] += 1
                    if fail_lm_pwrite_n is not None and lm_pwrite_count[0] == fail_lm_pwrite_n:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                        return
                elif in_lo:
                    lo_pwrite_count[0] += 1
                    if fail_lo_pwrite_n is not None and lo_pwrite_count[0] == fail_lo_pwrite_n:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                        return
                elif in_vu:
                    vu_pwrite_count[0] += 1
                    if fail_vu_pwrite_n is not None and vu_pwrite_count[0] == fail_vu_pwrite_n:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                        return
                if in_mpr or in_lo or in_vu:
                    emu.mem_write(va, bytes(emu.mem_read(buf, cnt)))
                    emu.reg_write(UC_ARM_REG_R0, cnt)
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
            elif nr == 192:  # mmap2
                prot = emu.reg_read(UC_ARM_REG_R2)
                pgoff = emu.reg_read(UC_ARM_REG_R5)
                phys = pgoff << 12
                if (prot & 2) and (b"checks passed:" in out):  # PROT_WRITE during write phase
                    rw_mmap_count[0] += 1
                if DDR_PHYS <= phys < DDR_PHYS + len(avcam):
                    emu.reg_write(UC_ARM_REG_R0, DDR_MAP + (phys - DDR_PHYS))
                elif AV_LOW_PHYS <= phys < DDR_PHYS:
                    emu.reg_write(UC_ARM_REG_R0, LOW_DDR_MAP + (phys - AV_LOW_PHYS))
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
            elif nr == 0x0F0002:  # __ARM_NR_cacheflush(start, end, flags)
                if cacheflush_calls is not None:
                    cacheflush_calls.append((emu.reg_read(UC_ARM_REG_R0), emu.reg_read(UC_ARM_REG_R1)))
                emu.reg_write(UC_ARM_REG_R0, 0)
            else:
                emu.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)
        uc.emu_start(init_fn, 0xDEAD0000)
        for lib_base, lib_buf, lib_loads, _lib_path in proc_libs:
            for p_off, p_va, p_filesz, _p_memsz, _p_flags in lib_loads:
                lib_buf[p_off : p_off + p_filesz] = bytes(uc.mem_read(lib_base + p_va, p_filesz))
        avcam[:] = bytes(uc.mem_read(DDR_MAP, len(avcam)))
        return out.decode("latin1", "replace")

    def test_no_vfp_harness_traps_vfp_instruction(self) -> None:
        try:
            from unicorn import UC_ARCH_ARM, UC_ERR_INSN_INVALID, UC_MODE_ARM, Uc, UcError
        except ImportError:
            self.skipTest("unicorn not installed")

        uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc.mem_map(0x1000, 0x1000)
        uc.mem_write(0x1000, b"\x10\x0a\x00\xee\x00\x00\xa0\xe3")  # vmov s0, r0; mov r0, #0
        with self.assertRaises(UcError) as ctx:
            uc.emu_start(0x1000, 0x1008)
        self.assertEqual(ctx.exception.errno, UC_ERR_INSN_INVALID)

    def test_result_path_primary_and_jiritsu_fallback(self) -> None:
        avcam, stock_avcam, libmpr = self._new_state("ntsc")
        out_primary = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, result_fallback=False)
        self.assertIn("result_path /tmp_network/readcheck_result.txt", out_primary)
        self.assertIn("VERDICT READY (stock preflight)", out_primary)
        facts_p = ssr.parse_readonly_result("a7c_203", "check", out_primary.encode("utf8"))
        self.assertTrue(facts_p["s3"]["ready"], facts_p["s3"])
        self.assertEqual(facts_p["s3"]["state"], "stock")

        out_fallback = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, result_fallback=True)
        self.assertIn("result_path /tmp/jiritsu/readcheck_result.txt", out_fallback)
        self.assertIn("VERDICT READY (stock preflight)", out_fallback)
        facts_f = ssr.parse_readonly_result("a7c_203", "check", out_fallback.encode("utf8"))
        self.assertTrue(facts_f["s3"]["ready"], facts_f["s3"])

        # L5 & L6 also work via fallback path when /tmp_network returns -ENOENT
        out_l5 = self._run_helper_strict_no_vfp("libJit_a7c_L5.so", avcam, libmpr, result_fallback=True)
        self.assertIn("result_path /tmp/jiritsu/readcheck_result.txt", out_l5)
        self.assertIn("DONE: every site holds the target bytes", out_l5)
        out_l6 = self._run_helper_strict_no_vfp("libJit_a7c_L6.so", avcam, libmpr, result_fallback=True)
        self.assertIn("result_path /tmp/jiritsu/readcheck_result.txt", out_l6)
        self.assertIn("DONE: every site holds the target bytes", out_l6)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)

    def test_dump_ntsc_and_pal(self) -> None:
        for tv_mode, label in (("ntsc", "NTSC (59.94)"), ("pal", "PAL (50)")):
            avcam, stock_avcam, libmpr = self._new_state(tv_mode)
            out_dump = self._run_helper_strict_no_vfp("libJit_a7c_dump.so", avcam, libmpr)
            self.assertIn("a7cread a7cread_v2 dump for ILCE-7C 2.03; read-only", out_dump)
            self.assertIn(label, out_dump)
            self.assertIn("ddrpage sensor_geom ", out_dump)
            self.assertIn("ddrpage dfe_ports ", out_dump)
            self.assertIn("ddrpage t14_timing ", out_dump)
            self.assertIn("VERDICT READY (stock preflight)", out_dump)
            facts = ssr.parse_readonly_result("a7c_203", "dump", out_dump.encode("utf8"))
            self.assertTrue(facts["s3"]["ready"], facts["s3"])
            self.assertEqual(bytes(avcam), stock_avcam)

    def test_l5_refuses_when_t14_is_neither_or_both_525(self) -> None:
        for tv_mode in ("invalid_neither", "invalid_both"):
            avcam, stock_avcam, libmpr = self._new_state(tv_mode)
            out_l5 = self._run_helper_strict_no_vfp("libJit_a7c_L5.so", avcam, libmpr)
            self.assertIn("!! tv system not recognised", out_l5, out_l5)
            self.assertIn("nothing is written", out_l5, out_l5)
            parsed = ssr.parse_write_result("L5", "ogdfe_a7c_v5", out_l5.encode("utf8"))
            self.assertFalse(parsed["s3"]["ok"])
            self.assertEqual(bytes(avcam), stock_avcam)
            self.assertEqual(bytes(libmpr), self.stock_libmpr)

    def test_l5_l6_ntsc_and_pal_roundtrip_and_isolation(self) -> None:
        # NTSC (59.94)
        avcam, stock_avcam, libmpr = self._new_state("ntsc")
        out_l5 = self._run_helper_strict_no_vfp("libJit_a7c_L5.so", avcam, libmpr)
        self.assertIn("-> NTSC (59.94)", out_l5)
        self.assertIn("DONE: every site holds the target bytes", out_l5)
        # Verify ogdfe_a7c_v5 (D=+624 -> 4000 active / 4036 readout, y0=53, ny=2018, HMAX=726, VMAX=2030) + PAL untouched
        self.assertEqual(avcam[0x101E576], 0x34)  # IMX410 reg 0x0012 (0x30 -> 0x34)
        self.assertEqual(avcam[0x101E6F6], 0x00)  # reg 0x002c (0x04 -> 0x00)
        self.assertEqual(avcam[0x101E70E], 0x15)  # reg 0x002e (0x11 -> 0x15)
        self.assertEqual(avcam[0x101F536], 0x35)  # reg 0x0728 (y0=53, (373-53) % 32 == 0)
        self.assertEqual(avcam[0x101F54E], 0x00)  # reg 0x0729
        self.assertEqual(avcam[0x101F566], 0xE2)  # reg 0x072a (ny=2018 = 0x07E2)
        self.assertEqual(avcam[0x101F57E], 0x07)  # reg 0x072b
        self.assertEqual(struct.unpack_from("<H", avcam, 0x8B706C + 0x002)[0], 4050)
        self.assertEqual(struct.unpack_from("<H", avcam, 0x8B706C + 0x1E4)[0], 2023)
        self.assertEqual(struct.unpack_from("<H", avcam, 0x8B706C + 0x20E)[0], 6888)
        self.assertEqual(struct.unpack_from("<H", avcam, 0x8B706C + 0x250)[0], 1004)
        for off in (0x8C6F28, 0x8C7950, 0x8C2A24, 0x8C66F8):
            self.assertEqual(struct.unpack_from("<H", avcam, off)[0], 4179)
        for off in (0x8C4FA4, 0x8C5D54, 0x8C649C):
            self.assertEqual(struct.unpack_from("<H", avcam, off)[0], 4061)
        self.assertEqual(struct.unpack_from("<I", avcam, 0xCCB29C)[0], 726)
        self.assertEqual(struct.unpack_from("<I", avcam, 0xCCB2A0)[0], 2030)
        self.assertEqual(avcam[0xCCC080], 0x21)
        self.assertEqual(struct.unpack_from("<H", avcam, 0x8C3C54)[0], 4060)
        self.assertEqual(struct.unpack_from("<H", avcam, 0x8C3C56)[0], 725)
        self.assertEqual(struct.unpack_from("<I", avcam, 0xCCB224)[0], 823)  # PAL timing untouched
        self.assertEqual(struct.unpack_from("<I", avcam, 0xCCB228)[0], 1718)
        self.assertEqual(avcam[0x376CE6:0x376CE8], bytes.fromhex("10e0"))  # pure-.text norestart branch
        self.assertEqual(avcam[0xE21982], 0x00)  # CamShadow BKID 0x30072 left completely untouched
        self.assertEqual(avcam[0xB18242], 0x0F)  # DFELOG_VA

        out_chk = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr)
        self.assertIn("VERDICT READY (open gate applied)", out_chk)
        self.assertTrue(ssr.parse_readonly_result("a7c_203", "check", out_chk.encode("utf8"))["s3"]["ready"])

        out_l6 = self._run_helper_strict_no_vfp("libJit_a7c_L6.so", avcam, libmpr)
        self.assertIn("DONE: every site holds the target bytes", out_l6)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)

        # PAL (50)
        avcam_p, stock_avcam_p, libmpr_p = self._new_state("pal")
        out_l5_p = self._run_helper_strict_no_vfp("libJit_a7c_L5.so", avcam_p, libmpr_p)
        self.assertIn("-> PAL (50)", out_l5_p)
        self.assertIn("DONE: every site holds the target bytes", out_l5_p)
        for off in (0x8C6F28, 0x8C7950, 0x8C2A24, 0x8C66F8):
            self.assertEqual(struct.unpack_from("<H", avcam_p, off)[0], 4179)
        self.assertEqual(struct.unpack_from("<I", avcam_p, 0xCCB224)[0], 696)
        self.assertEqual(struct.unpack_from("<I", avcam_p, 0xCCB228)[0], 2030)
        self.assertEqual(avcam_p[0xCCC050], 0x20)
        self.assertEqual(struct.unpack_from("<H", avcam_p, 0x8C4574)[0], 4060)
        self.assertEqual(struct.unpack_from("<H", avcam_p, 0x8C4576)[0], 695)
        self.assertEqual(struct.unpack_from("<I", avcam_p, 0xCCB29C)[0], 836)  # NTSC timing untouched
        self.assertEqual(struct.unpack_from("<I", avcam_p, 0xCCB2A0)[0], 1718)

        out_chk_p = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam_p, libmpr_p)
        self.assertIn("VERDICT READY (open gate applied)", out_chk_p)
        out_l6_p = self._run_helper_strict_no_vfp("libJit_a7c_L6.so", avcam_p, libmpr_p)
        self.assertIn("DONE: every site holds the target bytes", out_l6_p)
        self.assertEqual(bytes(avcam_p), stock_avcam_p)
        self.assertEqual(bytes(libmpr_p), self.stock_libmpr)

    def test_s1_m1_c1_l16_l19_individual_and_combined_stack_roundtrip(self) -> None:
        # Individual S1/S2
        avcam, stock_avcam, libmpr = self._new_state("ntsc")
        libobj = bytearray(self.stock_libobj)
        viewunified = bytearray(self.stock_viewunified)
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_S1.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(avcam[0x376CE6:0x376CE8], bytes.fromhex("10e0"))
        self.assertEqual(avcam[0xE21982], 0x00)
        self.assertEqual(avcam[0xB18242], 0x0F)
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_S2.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(bytes(avcam), stock_avcam)

        # Individual M1/M2
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_M1.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(avcam[0x400CA6:0x400CA8], bytes.fromhex("03e0"))
        self.assertEqual(avcam[0x4011D0:0x4011D2], bytes.fromhex("0be0"))
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_M2.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(bytes(avcam), stock_avcam)

        # Individual C1/C2: 1025 x u16 strictly monotonic 0..65535 at 0x93a1cc & 0x93f1e2
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_C1.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        b0 = struct.unpack_from("<1025H", avcam, 0x93A1CC)
        b1 = struct.unpack_from("<1025H", avcam, 0x93F1E2)
        self.assertEqual(b0, b1)
        self.assertEqual(b0[0], 0)
        self.assertEqual(b0[-1], 65535)
        self.assertTrue(all(b0[i] < b0[i + 1] for i in range(1024)), "S-Cinetone LUT is not strictly monotonic")
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_C2.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(bytes(avcam), stock_avcam)

        # Individual V19/V20 (anamorphic_3x2 across libmpr.so PT_LOAD[0] + PT_LOAD[1], 0 av-cam.bin writes)
        out_v19 = self._run_helper_strict_no_vfp("libJit_a7c_V19.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("DONE: every site holds the target bytes", out_v19)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(libmpr[0x8006D8:0x8006DE], bytes.fromhex("00f0c4b800bf"))
        self.assertEqual(libmpr[0x800D36:0x800D40], bytes.fromhex("fff7a1bd00bf00bf00bf"))
        self.assertEqual(libmpr[0x9248FC:0x924900], bytes.fromhex("c8f6c2bc"))
        for comb_off in (0xC435F8, 0xC43B50, 0xC487AC, 0xC4D6D4):
            self.assertEqual(libmpr[comb_off : comb_off + 4], bytes.fromhex("20001b00"))
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_V20.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)

        # Individual S16/S17 (screen_3x2 / lcd32_a7c_v4 across libObj.so + viewUnified2.so, 0 av-cam.bin / libmpr.so writes)
        cf_s16: list[tuple[int, int]] = []
        out_s16 = self._run_helper_strict_no_vfp(
            "libJit_a7c_S16.so", avcam, libmpr, libobj=libobj, viewunified=viewunified, cacheflush_calls=cf_s16
        )
        self.assertIn("DONE: every site holds the target bytes", out_s16)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)
        # Verify __ARM_NR_cacheflush (0x0f0002) was called for all 16 libObj.so + 28 viewUnified2.so writes
        self.assertEqual(len(cf_s16), 44, f"Expected 44 cacheflush syscalls on S16, got {len(cf_s16)}")
        self.assertIn((LO_BASE + 0x24E398, LO_BASE + 0x24E39C), cf_s16)
        self.assertIn((LO_BASE + 0x24E440, LO_BASE + 0x24E444), cf_s16)
        self.assertIn((LO_BASE + 0x264540, LO_BASE + 0x264546), cf_s16)
        self.assertIn((VU_BASE + 0x76B5F2, VU_BASE + 0x76B600), cf_s16)
        self.assertEqual(libobj[0x1A7F20:0x1A7F30], bytes.fromhex("01b52046294600f00ef8bde80140697a"))
        self.assertEqual(libobj[0x1A7F84:0x1A7F8E], bytes.fromhex("002301936ff000030093"))
        self.assertEqual(libobj[0x24E398:0x24E39C], bytes.fromhex("59f7cdfd"))
        self.assertEqual(libobj[0x24E440:0x24E444], bytes.fromhex("59f779fd"))
        self.assertEqual(libobj[0x264540:0x264546], bytes.fromhex("43f7eefc00bf"))
        self.assertEqual(viewunified[0x76B5F2:0x76B600], bytes.fromhex("baf1100f03d2d4f80838022b03d1"))
        self.assertEqual(viewunified[0x98CA18:0x98CA20], bytes.fromhex("0000000000003a40"))
        self.assertEqual(viewunified[0x9AD810:0x9AD818], bytes.fromhex("0000000000003a40"))
        self.assertEqual(viewunified[0x9E1428:0x9E1438], bytes.fromhex("000000001a00000080020000ac010000"))
        self.assertEqual(viewunified[0x9EE878:0x9EE888], bytes.fromhex("000000001a00000080020000ac010000"))
        # 0x9EE8E8 is Stills 16:9 (g=1, r=4) and must remain stock on S16 apply
        self.assertEqual(viewunified[0x9EE8E8:0x9EE8F8], bytes.fromhex("000000003c0000008002000068010000"))
        cf_s17: list[tuple[int, int]] = []
        self.assertIn(
            "DONE: every site holds the target bytes",
            self._run_helper_strict_no_vfp(
                "libJit_a7c_S17.so", avcam, libmpr, libobj=libobj, viewunified=viewunified, cacheflush_calls=cf_s17
            ),
        )
        self.assertEqual(len(cf_s17), 44)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)
        self.assertEqual(bytes(libobj), self.stock_libobj)
        self.assertEqual(bytes(viewunified), self.stock_viewunified)

        # Individual L16/L17 and L19/L20
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_L16.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_L19.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_L20.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertIn("DONE: every site holds the target bytes", self._run_helper_strict_no_vfp("libJit_a7c_L17.so", avcam, libmpr, libobj=libobj, viewunified=viewunified))
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)
        self.assertEqual(bytes(libobj), self.stock_libobj)
        self.assertEqual(bytes(viewunified), self.stock_viewunified)

        # Incremental layer-on-top: Kit v3 live stack (L5 + V19 + M1 + C1) -> check -> S16 layered on top -> check -> reverse putback
        for step_so in (
            "libJit_a7c_L5.so",
            "libJit_a7c_V19.so",
            "libJit_a7c_M1.so",
            "libJit_a7c_C1.so",
        ):
            out = self._run_helper_strict_no_vfp(step_so, avcam, libmpr, libobj=libobj, viewunified=viewunified)
            self.assertIn("DONE: every site holds the target bytes", out, out)

        chk_before_s16 = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (open gate applied)", chk_before_s16, chk_before_s16[-600:])

        out_layer_s16 = self._run_helper_strict_no_vfp("libJit_a7c_S16.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("DONE: every site holds the target bytes", out_layer_s16, out_layer_s16)

        chk_after_s16 = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (open gate applied)", chk_after_s16, chk_after_s16[-600:])
        parsed_layer = ssr.parse_readonly_result("a7c_203", "check", chk_after_s16.encode("utf8"))
        self.assertTrue(parsed_layer["s3"]["ready"], parsed_layer["s3"])
        self.assertEqual(parsed_layer["s3"]["state"], "applied")

        for step_so in (
            "libJit_a7c_S17.so",
            "libJit_a7c_C2.so",
            "libJit_a7c_M2.so",
            "libJit_a7c_V20.so",
            "libJit_a7c_L6.so",
        ):
            out = self._run_helper_strict_no_vfp(step_so, avcam, libmpr, libobj=libobj, viewunified=viewunified)
            self.assertIn("DONE: every site holds the target bytes", out, out)

        chk_layer_stock = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (stock preflight)", chk_layer_stock, chk_layer_stock[-600:])
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)
        self.assertEqual(bytes(libobj), self.stock_libobj)
        self.assertEqual(bytes(viewunified), self.stock_viewunified)

        # Simultaneous recommended Kit v5 stack: L5 + V19 + S16 + M1 + C1 + S1 -> check -> S2 + C2 + M2 + S17 + V20 + L6 -> check
        for idx, step_so in enumerate(
            (
                "libJit_a7c_L5.so",
                "libJit_a7c_V19.so",
                "libJit_a7c_S16.so",
                "libJit_a7c_M1.so",
                "libJit_a7c_C1.so",
                "libJit_a7c_S1.so",
            )
        ):
            out = self._run_helper_strict_no_vfp(step_so, avcam, libmpr, libobj=libobj, viewunified=viewunified)
            if idx == 5:  # S1 after L5 shares GUARD_VA/DFELOG_VA
                self.assertIn("NOTHING TO DO", out, out)
            else:
                self.assertIn("DONE: every site holds the target bytes", out, out)

        chk_v5 = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (open gate applied)", chk_v5, chk_v5[-600:])
        parsed_v5 = ssr.parse_readonly_result("a7c_203", "check", chk_v5.encode("utf8"))
        self.assertTrue(parsed_v5["s3"]["ready"], parsed_v5["s3"])
        self.assertEqual(parsed_v5["s3"]["state"], "applied")

        for step_so in (
            "libJit_a7c_S2.so",
            "libJit_a7c_C2.so",
            "libJit_a7c_M2.so",
            "libJit_a7c_S17.so",
            "libJit_a7c_V20.so",
            "libJit_a7c_L6.so",
        ):
            out = self._run_helper_strict_no_vfp(step_so, avcam, libmpr, libobj=libobj, viewunified=viewunified)
            self.assertIn("DONE: every site holds the target bytes", out, out)

        chk_v5_stock = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (stock preflight)", chk_v5_stock, chk_v5_stock[-600:])
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)
        self.assertEqual(bytes(libobj), self.stock_libobj)
        self.assertEqual(bytes(viewunified), self.stock_viewunified)

        # Combined full stack (all 8 apply steps including L16/L19 + S16): L5 -> V19 -> S16 -> S1 -> M1 -> C1 -> L16 -> L19 -> check -> reverse putback -> check
        for idx, step_so in enumerate(
            (
                "libJit_a7c_L5.so",
                "libJit_a7c_V19.so",
                "libJit_a7c_S16.so",
                "libJit_a7c_S1.so",
                "libJit_a7c_M1.so",
                "libJit_a7c_C1.so",
                "libJit_a7c_L16.so",
                "libJit_a7c_L19.so",
            )
        ):
            out = self._run_helper_strict_no_vfp(step_so, avcam, libmpr, libobj=libobj, viewunified=viewunified)
            if idx == 3:  # S1 after L5 shares GUARD_VA/DFELOG_VA
                self.assertIn("NOTHING TO DO", out, out)
            else:
                self.assertIn("DONE: every site holds the target bytes", out, out)

        chk_all = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (open gate applied)", chk_all, chk_all[-600:])
        parsed_all = ssr.parse_readonly_result("a7c_203", "check", chk_all.encode("utf8"))
        self.assertTrue(parsed_all["s3"]["ready"], parsed_all["s3"])
        self.assertEqual(parsed_all["s3"]["state"], "applied")

        for step_so in (
            "libJit_a7c_L20.so",
            "libJit_a7c_L17.so",
            "libJit_a7c_C2.so",
            "libJit_a7c_M2.so",
            "libJit_a7c_S2.so",
            "libJit_a7c_S17.so",
            "libJit_a7c_V20.so",
            "libJit_a7c_L6.so",
        ):
            out = self._run_helper_strict_no_vfp(step_so, avcam, libmpr, libobj=libobj, viewunified=viewunified)
            self.assertIn("DONE: every site holds the target bytes", out, out)

        chk_stock = self._run_helper_strict_no_vfp("libJit_a7c_check.so", avcam, libmpr, libobj=libobj, viewunified=viewunified)
        self.assertIn("VERDICT READY (stock preflight)", chk_stock, chk_stock[-600:])
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)
        self.assertEqual(bytes(libobj), self.stock_libobj)
        self.assertEqual(bytes(viewunified), self.stock_viewunified)

    def test_atomic_rollback_on_injected_mid_write_failure(self) -> None:
        # 1. Fail pread64 verification on the 5th av-cam.bin site write of L5
        avcam, stock_avcam, libmpr = self._new_state("ntsc")
        out_l5_fail = self._run_helper_strict_no_vfp(
            "libJit_a7c_L5.so",
            avcam,
            libmpr,
            fail_av_pread_on_write_n=5,
        )
        self.assertIn("write not seen in both views", out_l5_fail)
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_l5_fail)
        self.assertFalse(ssr.parse_write_result("L5", "ogdfe_a7c_v5", out_l5_fail.encode("utf8"))["s3"]["ok"])
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), self.stock_libmpr)

        # 2a. Fail pwrite64 on the 4th libObj.so site write of S16
        avcam_lo, stock_avcam_lo, libmpr_lo = self._new_state("ntsc")
        libobj_lo = bytearray(self.stock_libobj)
        viewunified_lo = bytearray(self.stock_viewunified)
        out_s16_lo_fail = self._run_helper_strict_no_vfp(
            "libJit_a7c_S16.so",
            avcam_lo,
            libmpr_lo,
            libobj=libobj_lo,
            viewunified=viewunified_lo,
            fail_lo_pwrite_n=4,
        )
        self.assertIn("/proc/self/mem write failed", out_s16_lo_fail)
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_s16_lo_fail)
        self.assertFalse(ssr.parse_write_result("S16", "lcd32_a7c_v4", out_s16_lo_fail.encode("utf8"))["s3"]["ok"])
        self.assertEqual(bytes(avcam_lo), stock_avcam_lo)
        self.assertEqual(bytes(libmpr_lo), self.stock_libmpr)
        self.assertEqual(bytes(libobj_lo), self.stock_libobj)
        self.assertEqual(bytes(viewunified_lo), self.stock_viewunified)

        # 2b. Fail pwrite64 on the 4th viewUnified2.so site write of S16 (after all libObj.so writes succeeded)
        avcam_vu, stock_avcam_vu, libmpr_vu = self._new_state("ntsc")
        libobj_vu = bytearray(self.stock_libobj)
        viewunified_vu = bytearray(self.stock_viewunified)
        out_s16_vu_fail = self._run_helper_strict_no_vfp(
            "libJit_a7c_S16.so",
            avcam_vu,
            libmpr_vu,
            libobj=libobj_vu,
            viewunified=viewunified_vu,
            fail_vu_pwrite_n=4,
        )
        self.assertIn("/proc/self/mem write failed", out_s16_vu_fail)
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_s16_vu_fail)
        self.assertFalse(ssr.parse_write_result("S16", "lcd32_a7c_v4", out_s16_vu_fail.encode("utf8"))["s3"]["ok"])
        self.assertEqual(bytes(avcam_vu), stock_avcam_vu)
        self.assertEqual(bytes(libmpr_vu), self.stock_libmpr)
        self.assertEqual(bytes(libobj_vu), self.stock_libobj)
        self.assertEqual(bytes(viewunified_vu), self.stock_viewunified)

        # 3. Fail pwrite64 on the 5th libmpr.so site write of V19
        avcam_v, stock_avcam_v, libmpr_v = self._new_state("ntsc")
        out_v19_fail = self._run_helper_strict_no_vfp(
            "libJit_a7c_V19.so",
            avcam_v,
            libmpr_v,
            fail_lm_pwrite_n=5,
        )
        self.assertIn("/proc/self/mem write failed", out_v19_fail)
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_v19_fail)
        self.assertFalse(ssr.parse_write_result("V19", "mp4_3x2_a7c_v1", out_v19_fail.encode("utf8"))["s3"]["ok"])
        self.assertEqual(bytes(avcam_v), stock_avcam_v)
        self.assertEqual(bytes(libmpr_v), self.stock_libmpr)

        # 4. Fail pwrite64 on the 3rd libmpr.so site write of L19 (after all 20 av sites succeeded)
        avcam2, stock_avcam2, libmpr2 = self._new_state("ntsc")
        out_l19_fail = self._run_helper_strict_no_vfp(
            "libJit_a7c_L19.so",
            avcam2,
            libmpr2,
            fail_lm_pwrite_n=3,
        )
        self.assertIn("/proc/self/mem write failed", out_l19_fail)
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_l19_fail)
        self.assertFalse(ssr.parse_write_result("L19", "ogfile2560_a7c_v1", out_l19_fail.encode("utf8"))["s3"]["ok"])
        self.assertEqual(bytes(avcam2), stock_avcam2)
        self.assertEqual(bytes(libmpr2), self.stock_libmpr)

    def test_lcd32_v4_real_libobj_and_viewunified_layout_and_grid(self) -> None:
        try:
            from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_ALL, Uc
            from unicorn.arm_const import (
                UC_ARM_REG_C1_C0_2,
                UC_ARM_REG_CPSR,
                UC_ARM_REG_FPEXC,
                UC_ARM_REG_LR,
                UC_ARM_REG_R0,
                UC_ARM_REG_R1,
                UC_ARM_REG_R2,
                UC_ARM_REG_R3,
                UC_ARM_REG_SP,
            )
        except ImportError as exc:  # pragma: no cover
            raise unittest.SkipTest(f"unicorn unavailable: {exc}") from exc

        uc2_path = (
            WORKSPACE_ROOT
            / "firmwares"
            / "a7c"
            / "extracted"
            / "firmware_tar"
            / "0110_backup"
            / "SYSASTRA-DSLR"
            / "NB"
            / "CX88600_UC2.bin"
        )
        uc2 = uc2_path.read_bytes()
        avcam, _stock_avcam, libmpr = self._new_state("ntsc")
        libobj = bytearray(self.stock_libobj)
        viewunified = bytearray(self.stock_viewunified)
        out_s16 = self._run_helper_strict_no_vfp(
            "libJit_a7c_S16.so", avcam, libmpr, libobj=libobj, viewunified=viewunified
        )
        self.assertIn("DONE: every site holds the target bytes", out_s16)

        STOP = 0x7F000000

        def map_elf(uc: Uc, blob: bytes) -> None:
            e_phoff, = struct.unpack_from("<I", blob, 0x1C)
            e_phentsize, e_phnum = struct.unpack_from("<HH", blob, 0x2A)
            mapped: list[tuple[int, int]] = []
            for i in range(e_phnum):
                p_type, p_off, p_va, _, p_fsz, p_msz, _, _ = struct.unpack_from("<8I", blob, e_phoff + i * e_phentsize)
                if p_type != 1:
                    continue
                s, e = p_va & ~0xFFF, (p_va + p_msz + 0xFFF) & ~0xFFF
                for ms, me in mapped:
                    if not (e <= ms or s >= me):
                        s = max(s, me)
                if s < e:
                    uc.mem_map(s, e - s, UC_PROT_ALL)
                    mapped.append((s, e))
                uc.mem_write(p_va, blob[p_off : p_off + p_fsz])

        def call_thumb(uc: Uc, va: int, args: tuple[int, ...], sp_top: int, stop: int = STOP) -> int:
            sp = sp_top
            if len(args) > 4:
                extra = args[4:]
                sp = (sp - len(extra) * 4) & ~7
                for idx, val in enumerate(extra):
                    uc.mem_write(sp + idx * 4, struct.pack("<I", val & 0xFFFFFFFF))
            for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args[:4]):
                uc.reg_write(reg, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_SP, sp)
            uc.reg_write(UC_ARM_REG_LR, STOP)
            uc.reg_write(UC_ARM_REG_CPSR, uc.reg_read(UC_ARM_REG_CPSR) & ~0x20)
            uc.emu_start(va | 1, stop, count=200000)
            return uc.reg_read(UC_ARM_REG_R0)

        # --- Part 1: Patched libObj.so + real CX88600_UC2.bin ---
        uc_lo = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        map_elf(uc_lo, bytes(libobj))
        uc_lo.mem_map(STOP, 0x10000, UC_PROT_ALL)
        uc_lo.mem_map(0x20000000, 0x100000, UC_PROT_ALL)
        uc_lo.mem_map(0x30000000, 0x100000, UC_PROT_ALL)
        stack_top, alloc_ptr = 0x30100000, [0x20010000]
        w32 = lambda va, v: uc_lo.mem_write(va, struct.pack("<I", v & 0xFFFFFFFF))
        u32 = lambda va: struct.unpack("<I", uc_lo.mem_read(va, 4))[0]

        def alloc(sz: int) -> int:
            p = (alloc_ptr[0] + 15) & ~15
            alloc_ptr[0] = p + sz
            return p

        thunk_base = 0x20001000
        for i in range(64):
            w32(thunk_base + i * 4, 0xE12FFF1E)
        mgr_vt, accs_vt, sink_vt, seq_accs_vt = 0x20002000, 0x20002100, 0x20002200, 0x20002300
        for i in range(32):
            w32(mgr_vt + i * 4, thunk_base + i * 4)
            w32(accs_vt + i * 4, thunk_base + (32 + i) * 4)
            w32(sink_vt + i * 4, thunk_base + 53 * 4)
            w32(seq_accs_vt + i * 4, thunk_base + 53 * 4)
        w32(sink_vt + 0x0C, thunk_base + 50 * 4)
        w32(seq_accs_vt + 0x1C, thunk_base + 51 * 4)
        w32(seq_accs_vt + 0x3C, thunk_base + 52 * 4)
        mgr_obj, accs_obj, sink_obj, seq_accs_obj = 0x20003000, 0x20003100, 0x20003200, 0x20003300
        cb_obj, exec_this, state_obj = 0x20003600, 0x20003700, 0x20003800
        w32(mgr_obj, mgr_vt)
        w32(accs_obj, accs_vt)
        w32(sink_obj, sink_vt)
        w32(seq_accs_obj, seq_accs_vt)
        w32(seq_accs_obj + 0x14, seq_accs_obj)
        w32(cb_obj + 4, seq_accs_obj)
        cb_lcd40, cb_evf40, cb_hdmi40, cb_info = 0x20004000, 0x20004040, 0x20004080, 0x200040C0
        for o, p in ((0x14, cb_info), (0x18, cb_lcd40), (0x1C, cb_evf40), (0x20, cb_hdmi40),
                     (0x24, cb_info), (0x28, cb_lcd40), (0x2C, cb_evf40), (0x30, cb_hdmi40)):
            w32(cb_obj + o, p)
        w32(state_obj + 4, seq_accs_obj)
        w32(state_obj + 8, 1)
        w32(state_obj + 0x0C, 1)
        uc_lo.mem_write(state_obj + 0x5C, b"\x01")

        props: dict[int, int] = {
            0x1100: 0x2205, 0x1120: 0x2205, 0x111F: 0x1204, 0x1164: 0x2206, 0x1163: 0x2207, 0x1089: 0, 0x10DD: 0,
        }
        state_rc = [1, 1]  # (row, col) returned by 0x2b54f0 for State_YuvLayout
        mgr_written: dict[int, int] = {}
        osal_msgs: list[bytes] = []
        vdfch_msgs: list[bytes] = []
        lo_hooks: dict[int, Any] = {}
        ret0 = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, 0)
        lo_hooks[0x10E45C] = lambda uc, a, s, u: (
            uc.mem_write(uc.reg_read(UC_ARM_REG_R1), uc2[0xBD458 : 0xBD458 + uc.reg_read(UC_ARM_REG_R2)] if uc.reg_read(UC_ARM_REG_R2) == 0x16C else uc2[0xBF1B4 : 0xBF1B4 + uc.reg_read(UC_ARM_REG_R2)]),
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        for a in (0x10FA90, 0x10EB1C, 0x10AAE4, 0x10BAD8, 0x10EEC4, 0x109EF0, 0x10F660, 0x10B75C, 0x10A154,
                  0x109C6C, 0x10BC64, 0x10D848, 0x10D3F0):
            lo_hooks[a] = ret0
        for a in (0x17286C, 0x2CC668, 0x27E978, 0x241B24, 0x241B8C, 0x241D28):
            uc_lo.mem_write(a, struct.pack("<H", 0x4770))
            lo_hooks[a] = ret0
        uc_lo.mem_write(0x2B54F0, struct.pack("<H", 0x4770))
        lo_hooks[0x2B54F0] = lambda uc, a, s, u: (
            uc.mem_write(uc.reg_read(UC_ARM_REG_R1), bytes([state_rc[0]])),
            uc.mem_write(uc.reg_read(UC_ARM_REG_R2), bytes([state_rc[1]])),
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        lo_hooks[0x10B118] = lambda uc, a, s, u: (
            uc.mem_write(uc.reg_read(UC_ARM_REG_R0), bytes([uc.reg_read(UC_ARM_REG_R1) & 0xFF]) * uc.reg_read(UC_ARM_REG_R2)),
            uc.reg_write(UC_ARM_REG_R0, uc.reg_read(UC_ARM_REG_R0)),
        )
        lo_hooks[0x10AB58] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, accs_obj)
        lo_hooks[0x108ED4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, sink_obj)
        lo_hooks[0x10FAB8] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, cb_info)
        lo_hooks[0x10B2DC] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, uc.reg_read(UC_ARM_REG_R1))
        lo_hooks[0x10B3F4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, uc.reg_read(UC_ARM_REG_R2))
        lo_hooks[0x10DC90] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, u32(uc.reg_read(UC_ARM_REG_R0) + 4) if uc.reg_read(UC_ARM_REG_R1) == 0xE001 else 0)
        lo_hooks[0x10A1DC] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, u32(uc.reg_read(UC_ARM_REG_R0) + 4))
        lo_hooks[0x10843C] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, u32(uc.reg_read(UC_ARM_REG_R0)))
        lo_hooks[0x10D7B8] = lambda uc, a, s, u: (
            (szc := alloc(4)), w32(szc, uc.reg_read(UC_ARM_REG_R2)),
            w32(uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)),
            w32(uc.reg_read(UC_ARM_REG_R0) + 4, szc),
        )
        lo_hooks[0x10B304] = lambda uc, a, s, u: (
            w32(uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R2)),
            w32(uc.reg_read(UC_ARM_REG_R0) + 4, 0),
        )
        lo_hooks[0x10E404] = lambda uc, a, s, u: (
            (sp0 := u32(uc.reg_read(UC_ARM_REG_R2))),
            (ln := u32(u32(uc.reg_read(UC_ARM_REG_R2) + 4))),
            (cp := alloc(ln)), uc.mem_write(cp, bytes(uc.mem_read(sp0, ln))),
            (stc := alloc(8)), (szc := alloc(4)), w32(szc, ln), w32(stc, cp), w32(stc + 4, szc),
            w32(uc.reg_read(UC_ARM_REG_R0) + 4, stc), uc.reg_write(UC_ARM_REG_R0, 0),
        )
        lo_hooks[0x10A1C4] = lambda uc, a, s, u: (
            osal_msgs.append(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R2), uc.reg_read(UC_ARM_REG_R3)))),
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        lo_hooks[0x10B594] = lambda uc, a, s, u: (
            vdfch_msgs.append(bytes(uc.mem_read(uc.reg_read(UC_ARM_REG_R1), 0x28))),
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        for plt_a in (0x10E45C, 0x10FA90, 0x10EB1C, 0x10AAE4, 0x10BAD8, 0x10B118, 0x10AB58, 0x108ED4,
                      0x10FAB8, 0x10B2DC, 0x10B3F4, 0x109C6C, 0x10D7B8, 0x10843C, 0x10B304, 0x10E404,
                      0x10A1C4, 0x10DC90, 0x10A1DC, 0x10EEC4, 0x109EF0, 0x10F660, 0x10B75C, 0x10A154,
                      0x10B594, 0x10BC64, 0x10D848, 0x10D3F0):
            w32(plt_a, 0xE12FFF1E)
        lo_hooks[thunk_base + (32 + 14) * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, 1)
        lo_hooks[thunk_base + (32 + 15) * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, mgr_obj)
        lo_hooks[thunk_base + (32 + 7) * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, sink_obj)
        lo_hooks[thunk_base + 51 * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, sink_obj)
        lo_hooks[thunk_base + 52 * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, mgr_obj)
        lo_hooks[thunk_base + 53 * 4] = ret0
        lo_hooks[thunk_base + 50 * 4] = ret0
        lo_hooks[thunk_base + 5 * 4] = lambda uc, a, s, u: (
            mgr_written.__setitem__(uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2)) if uc.reg_read(UC_ARM_REG_R1) == 0x10ED else None,
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        lo_hooks[thunk_base + 7 * 4] = lambda uc, a, s, u: (
            mgr_written.__setitem__(uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2)),
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        lo_hooks[thunk_base + 12 * 4] = lambda uc, a, s, u: (
            uc.mem_write(uc.reg_read(UC_ARM_REG_R2), bytes([props.get(uc.reg_read(UC_ARM_REG_R1), 0) & 0xFF])),
            uc.reg_write(UC_ARM_REG_R0, 0),
        )
        lo_hooks[thunk_base + 18 * 4] = lambda uc, a, s, u: (w32(uc.reg_read(UC_ARM_REG_R2), props.get(uc.reg_read(UC_ARM_REG_R1), 0)), uc.reg_write(UC_ARM_REG_R0, 0))
        lo_hooks[thunk_base + 19 * 4] = lo_hooks[thunk_base + 18 * 4]
        lo_hooks[thunk_base + 14 * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, 1)
        lo_hooks[thunk_base + 15 * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, mgr_obj)
        uc_lo.hook_add(UC_HOOK_CODE, lambda uc, a, s, u: lo_hooks[a](uc, a, s, u) if a in lo_hooks else None)

        call_thumb(uc_lo, 0x26488C, (), stack_top)
        call_thumb(uc_lo, 0x264980, (), stack_top)

        def run_exec(buf_ptr: int) -> bytes:
            osal_msgs.clear()
            mgr_written.clear()
            szc = alloc(4)
            w32(szc, 0x28)
            st = alloc(8)
            w32(st, buf_ptr)
            w32(st + 4, szc)
            msg = alloc(8)
            w32(msg, 0x2733)
            w32(msg + 4, st)
            call_thumb(uc_lo, 0x264314, (exec_this, accs_obj, msg, 0, 0), stack_top)
            self.assertEqual(len(osal_msgs), 1)
            return osal_msgs[0]

        # 1a. Hook A: SequenceSetYuvAllLayoutCmd sel=7 -> sel=3, layout=0, opt=0, aspect=0, In=(0,0,640,480), Out=(0,26,640,428)
        w32(0x1455314, 0)
        b_all = alloc(0x28)
        call_thumb(uc_lo, 0x2404B8, (b_all,), stack_top)
        uc_lo.mem_write(b_all + 0x20, bytes([3]))
        uc_lo.mem_write(b_all + 0x0A, bytes([1]))
        uc_lo.mem_write(b_all + 0x1D, bytes([0]))
        w32(b_all + 0x24, 0)
        call_thumb(uc_lo, 0x266370, (seq_accs_obj, b_all, 1, 7, 1, 0, 0), stack_top)
        sent_all = run_exec(b_all)
        self.assertEqual((sent_all[8], sent_all[9], sent_all[10], sent_all[28], sent_all[29]), (3, 0, 0, 0, 0))
        self.assertEqual(struct.unpack_from("<4H", sent_all, 12), (0, 0, 640, 480))
        self.assertEqual(struct.unpack_from("<4H", sent_all, 20), (0, 26, 640, 428))
        self.assertEqual(mgr_written[0x10ED], 0)
        self.assertEqual([mgr_written[k] for k in range(0x1140, 0x1148)], [0, 0, 640, 480, 0, 26, 640, 428])

        # 1b. Hook A: Display]CallbackFuncRsrc case 1 clobber (0x280b24): LCD & EVF stay MAN 3:2 opt=0, HDMI stays AUTO
        w32(0x1455314, 0)
        uc_lo.mem_write(cb_info, bytes([1, 3, 2, 0]) + bytes(12))
        uc_lo.mem_write(cb_obj + 0x10, bytes([1, 1, 1]))
        uc_lo.reg_write(UC_ARM_REG_R0, cb_obj)
        uc_lo.reg_write(UC_ARM_REG_R1, 0)
        uc_lo.reg_write(UC_ARM_REG_R2, cb_info)
        uc_lo.reg_write(UC_ARM_REG_SP, stack_top)
        uc_lo.reg_write(UC_ARM_REG_LR, STOP)
        uc_lo.reg_write(UC_ARM_REG_CPSR, uc_lo.reg_read(UC_ARM_REG_CPSR) & ~0x20)
        uc_lo.emu_start(0x2807E8 | 1, 0x280B50, count=200000)
        for p, exp_sel, exp_layout in ((cb_lcd40, 1, 0), (cb_evf40, 2, 0), (cb_hdmi40, 4, 1)):
            m = run_exec(p)
            self.assertEqual((m[8], m[9]), (exp_sel, exp_layout))
            if exp_layout == 0:
                self.assertEqual((m[10], m[28], m[29]), (0, 0, 0))
                self.assertEqual(struct.unpack_from("<4H", m, 20), (0, 26, 640, 428))

        # 1c. Kit v7 regression: Stills Aspect Ratio (0x118c) pre-filled isCrop!=0 / Out!=0 on AUTO=1 AND 16:9 MAN=0 (0,60,640,360)
        for init_layout, init_opt, init_in, init_out, init_crop in (
            (1, 1, (0, 0, 640, 480), (0, 0, 0, 0), 1),        # 3:2 Stills Aspect (0x118c=0) + case 1 AUTO clobber
            (1, 1, (0, 0, 640, 480), (36, 0, 568, 426), 1),   # 16:9 Stills Aspect + case 1 AUTO clobber
            (1, 1, (0, 0, 640, 480), (0, 0, 640, 428), 3),    # 4:3/1:1 Stills Aspect + case 1 AUTO clobber
            (0, 1, (0, 0, 640, 480), (0, 60, 640, 360), 0),   # 16:9 MAN (0,60,640,360)
        ):
            b_fix = alloc(0x28)
            call_thumb(uc_lo, 0x2404B8, (b_fix,), stack_top)
            uc_lo.mem_write(b_fix + 8, bytes([1, init_layout, init_opt]))
            uc_lo.mem_write(b_fix + 12, struct.pack("<4H", *init_in))
            uc_lo.mem_write(b_fix + 20, struct.pack("<4H", *init_out))
            uc_lo.mem_write(b_fix + 0x1C, bytes([init_crop, 2]))
            m_fix = run_exec(b_fix)
            self.assertEqual((m_fix[8], m_fix[9], m_fix[10], m_fix[28], m_fix[29]), (1, 0, 0, 0, 0))
            self.assertEqual(struct.unpack_from("<4H", m_fix, 12), (0, 0, 640, 480))
            self.assertEqual(struct.unpack_from("<4H", m_fix, 20), (0, 26, 640, 428))

        # 1d. Kit v7 guard: non-16:9 MAN (e.g. FocusMag PiP) remains 100% untouched even in Movie mode
        b_pip = alloc(0x28)
        call_thumb(uc_lo, 0x2404B8, (b_pip,), stack_top)
        uc_lo.mem_write(b_pip + 8, bytes([3, 0, 1]))
        uc_lo.mem_write(b_pip + 12, struct.pack("<4H", 0, 0, 640, 480))
        uc_lo.mem_write(b_pip + 20, struct.pack("<4H", 160, 120, 320, 240))
        m_pip = run_exec(b_pip)
        self.assertEqual((m_pip[8], m_pip[9], m_pip[10]), (3, 0, 1))
        self.assertEqual(struct.unpack_from("<4H", m_pip, 20), (160, 120, 320, 240))

        # 1e. Hooks B (0x24e398 LCD) & C (0x24e440 EVF) via real State_YuvLayout<SequencePinDeliverProc> (0x24e1a0)
        vdfch_msgs.clear()
        w32(0x1455314, 0)
        state_rc[0], state_rc[1] = 1, 1
        props[0x1089] = 0
        call_thumb(uc_lo, 0x24E1A0, (state_obj, 0, 0), stack_top)
        self.assertEqual(len(vdfch_msgs), 2, f"Expected 2 VdfCh::setYUVLayout calls (LCD+EVF), got {len(vdfch_msgs)}")
        for idx, exp_sel in enumerate((1, 2)):
            vm = vdfch_msgs[idx]
            self.assertEqual((vm[8], vm[9], vm[10], vm[28], vm[29]), (exp_sel, 0, 0, 0, 0))
            self.assertEqual(struct.unpack_from("<4H", vm, 12), (0, 0, 640, 480))
            self.assertEqual(struct.unpack_from("<4H", vm, 20), (0, 26, 640, 428))

        # Focus Magnifier / 0x2b57e0 path inside State_YuvLayout (props[0x1089]=1): In=(0,60,640,360), Out=(0,0,640,480), isCrop=1 untouched!
        vdfch_msgs.clear()
        uc_lo.mem_write(state_obj + 0x10, b"\x00")
        props[0x1089] = 1
        call_thumb(uc_lo, 0x24E1A0, (state_obj, 0, 0), stack_top)
        self.assertEqual(len(vdfch_msgs), 2)
        for vm in vdfch_msgs:
            self.assertEqual((vm[9], vm[28]), (0, 1))
            self.assertEqual(struct.unpack_from("<4H", vm, 12), (0, 60, 640, 360))
            self.assertEqual(struct.unpack_from("<4H", vm, 20), (0, 0, 640, 480))
        props[0x1089] = 0

        # Stills negative control (0x1100 = 0x1204) remains untouched AUTO sel=7 (Hook A) and sel=1/2 AUTO (Hooks B+C)
        props[0x1100] = 0x1204
        w32(0x1455314, 0)
        b_st = alloc(0x28)
        call_thumb(uc_lo, 0x2404B8, (b_st,), stack_top)
        uc_lo.mem_write(b_st + 0x20, bytes([3]))
        uc_lo.mem_write(b_st + 0x0A, bytes([1]))
        uc_lo.mem_write(b_st + 0x1D, bytes([0]))
        w32(b_st + 0x24, 0)
        call_thumb(uc_lo, 0x266370, (seq_accs_obj, b_st, 0, 7, 1, 0, 0), stack_top)
        sent_st = run_exec(b_st)
        self.assertEqual((sent_st[8], sent_st[9]), (7, 1))
        self.assertEqual(struct.unpack_from("<4H", sent_st, 20), (0, 0, 0, 0))

        vdfch_msgs.clear()
        uc_lo.mem_write(state_obj + 0x10, b"\x00")
        state_rc[0], state_rc[1] = 0, 1
        call_thumb(uc_lo, 0x24E1A0, (state_obj, 0, 0), stack_top)
        self.assertEqual(len(vdfch_msgs), 2)
        self.assertEqual([(m[8], m[9]) for m in vdfch_msgs], [(1, 1), (2, 1)])

        # Failed ParamMgr query (0x1100 = 0) fails closed (remains AUTO untouched)
        props[0x1100] = 0
        b_fail = alloc(0x28)
        call_thumb(uc_lo, 0x2404B8, (b_fail,), stack_top)
        uc_lo.mem_write(b_fail + 8, bytes([7, 1, 1]))
        sent_fail = run_exec(b_fail)
        self.assertEqual((sent_fail[8], sent_fail[9]), (7, 1))
        self.assertEqual(struct.unpack_from("<4H", sent_fail, 20), (0, 0, 0, 0))

        # Failed-GetParameter stack sentinel check: pre-dirty stack with matching Movie words (0x2205),
        # fail vtable[0x4c] without writing *out, and verify State_YuvLayout (0x24e1a0) leaves layout=1 untouched.
        orig_get_param = lo_hooks[thunk_base + 19 * 4]
        try:
            props[0x1100] = 0x2205
            vdfch_msgs.clear()
            uc_lo.mem_write(state_obj + 0x10, b"\x00")
            state_rc[0], state_rc[1] = 1, 1
            props[0x1089] = 0
            uc_lo.mem_write(stack_top - 0x200, struct.pack("<I", 0x2205) * 0x80)
            lo_hooks[thunk_base + 19 * 4] = lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, 1)
            call_thumb(uc_lo, 0x24E1A0, (state_obj, 0, 0), stack_top)
            self.assertEqual(len(vdfch_msgs), 2)
            for idx, exp_sel in enumerate((1, 2)):
                vm = vdfch_msgs[idx]
                self.assertEqual((vm[8], vm[9], vm[28]), (exp_sel, 1, 0))
                self.assertEqual(struct.unpack_from("<4H", vm, 20), (0, 0, 0, 0))
        finally:
            lo_hooks[thunk_base + 19 * 4] = orig_get_param

        # --- Part 2: Patched viewUnified2.so ACT_IconGridLine (0x76b3a0) ---
        uc_vu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc_vu.reg_write(UC_ARM_REG_C1_C0_2, uc_vu.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
        uc_vu.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        map_elf(uc_vu, bytes(viewunified))
        uc_vu.mem_map(STOP, 0x10000, UC_PROT_ALL)
        uc_vu.mem_map(0x20000000, 0x100000, UC_PROT_ALL)
        uc_vu.mem_map(0x30000000, 0x100000, UC_PROT_ALL)
        this_obj, widget_obj, widget_vt, out_style, vu_thunk = 0x20002000, 0x200021D8, 0x20004000, 0x20004100, 0x20005000
        for i in range(256):
            uc_vu.mem_write(vu_thunk + i * 4, struct.pack("<I", 0xE12FFF1E))
            uc_vu.mem_write(widget_vt + i * 4, struct.pack("<I", vu_thunk + i * 4))
        for a in (0x183490, 0x1858F8, 0x1878D4):
            uc_vu.mem_write(a, struct.pack("<I", 0xE12FFF1E))
        for a in (0x1FEC48, 0x80CDB8):
            uc_vu.mem_write(a, struct.pack("<H", 0x4770))
        vu_state = [3, 26]
        vu_hooks = {
            0x183490: lambda uc, a, s, u: (uc.mem_write(uc.reg_read(UC_ARM_REG_R1), bytes([vu_state[1]])), uc.reg_write(UC_ARM_REG_R0, 1)),
            0x1FEC48: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, vu_state[0]),
            0x1858F8: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, 1),
            0x80CDB8: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, 0),
            0x1878D4: lambda uc, a, s, u: (uc.mem_write(uc.reg_read(UC_ARM_REG_R0), struct.pack("<II", uc.reg_read(UC_ARM_REG_R1), uc.reg_read(UC_ARM_REG_R2))), uc.reg_write(UC_ARM_REG_R0, uc.reg_read(UC_ARM_REG_R0))),
            vu_thunk + 0x24: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, struct.unpack("<I", struct.pack("<f", 640.0))[0]),
            vu_thunk + 0x28: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, struct.unpack("<I", struct.pack("<f", 480.0))[0]),
        }
        uc_vu.hook_add(
            UC_HOOK_CODE,
            lambda uc, a, s, u: vu_hooks[a](uc, a, s, u) if a in vu_hooks else (uc.reg_write(UC_ARM_REG_R0, 0) if vu_thunk <= a < vu_thunk + 1024 else None),
        )
        for disp_type, mode_808, sl_bkup, y_arg, exp_wy in (
            (3, 2, 26, 26, 26.0),  # Rear LCD Movie
            (0, 2, 25, 25, 26.0),  # EVF Movie (sl=25)
            (3, 0, 0, 0, 0.0),     # Rear LCD Stills
        ):
            vu_state[0], vu_state[1] = disp_type, sl_bkup
            uc_vu.mem_write(widget_obj, bytes(0x700))
            uc_vu.mem_write(widget_obj, struct.pack("<I", widget_vt))
            uc_vu.mem_write(widget_obj + 0x604, struct.pack("<I", 99))
            uc_vu.mem_write(this_obj + 0x808, struct.pack("<I", mode_808))
            uc_vu.mem_write(out_style, struct.pack("<I", 0xFFFFFFFF))
            call_thumb(uc_vu, 0x76B3A0, (this_obj, out_style, 428, 640, 0, y_arg), stack_top)
            ww, wh = struct.unpack("<ff", uc_vu.mem_read(widget_obj + 0x1E4, 8))
            _wx, wy = struct.unpack("<ff", uc_vu.mem_read(widget_obj + 0x610, 8))
            self.assertEqual((wy, ww, wh), (exp_wy, 640.0, 428.0))

        # --- Part 3: Unstubbed av-cam.bin scaling (0x743c82 + 0x743d84 -> 0x73774e/0x737752 -> 0x19020) ---
        uc_av = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        uc_av.mem_map(0x00000000, 0x01100000, UC_PROT_ALL)
        uc_av.mem_write(0x00000000, self.raw_avcam)
        uc_av.mem_map(STOP, 0x10000, UC_PROT_ALL)
        uc_av.mem_map(0x20000000, 0x100000, UC_PROT_ALL)
        uc_av.mem_map(0x30000000, 0x100000, UC_PROT_ALL)
        disp_obj, disp_vt = 0x20000000, 0x20000400
        lcd_panel_rect, evf_panel_rect = 0x20001000, 0x20001020
        av_out_rect, av_msg_cmd, av_in_area = 0x20002000, 0x20002100, 0x20002200
        av_thunk_lcd, av_thunk_evf = 0x20003000, 0x20003010
        uc_av.mem_write(disp_obj, struct.pack("<I", disp_vt))
        uc_av.mem_write(disp_vt + 0x1FC, struct.pack("<I", av_thunk_lcd))
        uc_av.mem_write(disp_vt + 0x204, struct.pack("<I", av_thunk_evf))
        for ta in (av_thunk_lcd, av_thunk_evf):
            uc_av.mem_write(ta, struct.pack("<I", 0xE12FFF1E))
        uc_av.mem_write(lcd_panel_rect, struct.pack("<4H", 0, 0, 640, 480))
        uc_av.mem_write(evf_panel_rect, struct.pack("<4H", 0, 0, 1024, 768))
        av_hooks = {
            av_thunk_lcd: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, lcd_panel_rect),
            av_thunk_evf: lambda uc, a, s, u: uc.reg_write(UC_ARM_REG_R0, evf_panel_rect),
        }
        uc_av.hook_add(UC_HOOK_CODE, lambda uc, a, s, u: av_hooks[a](uc, a, s, u) if a in av_hooks else None)

        uc_av.mem_write(av_msg_cmd, bytes(0x28))
        uc_av.mem_write(av_msg_cmd + 0x18, struct.pack("<2H", 0, 0))
        uc_av.mem_write(av_msg_cmd + 0x1C, struct.pack("<4H", 0, 26, 640, 428))
        uc_av.mem_write(av_in_area, bytes(0x20))
        uc_av.mem_write(av_in_area + 0x0C, struct.pack("<4H", 0, 0, 640, 480))

        # Note: 0x743c82 / 0x743d84 compute x=(w*panel.x)//640 + x, y=(h*panel.y)//480 + y, w=(w*panel.w)//640, h=(h*panel.h)//480
        # so with panel=(0,0,1024,768), EVF Output=(0, 26, 640, 428) maps to (0, 26, 1024, 684) here,
        # while the panel-ratio scaling helpers 0x73774e/0x737752/0x73772e/0x73773e (used by 0x164676) yield (0, 41, 1024, 684).
        for sel, exp_out, exp_in in (
            (1, (0, 26, 640, 428), (0, 0, 640, 480)),
            (2, (0, 26, 1024, 684), (0, 0, 1024, 768)),
        ):
            uc_av.mem_write(av_out_rect, bytes(0x20))
            call_thumb(uc_av, 0x743C82, (av_out_rect, av_msg_cmd, disp_obj, sel), stack_top)
            self.assertEqual(struct.unpack("<4H", uc_av.mem_read(av_out_rect + 8, 8)), exp_out)

            uc_av.mem_write(av_out_rect, bytes(0x20))
            call_thumb(uc_av, 0x743D84, (av_out_rect, av_msg_cmd, av_in_area, disp_obj, sel), stack_top)
            self.assertEqual(struct.unpack("<4H", uc_av.mem_read(av_out_rect + 8, 8)), exp_in)

            # Scale Out=(0, 26, 640, 428) through 0x743d84 (area path) -> exact same panel Out rect
            uc_av.mem_write(av_in_area + 0x0C, struct.pack("<4H", 0, 26, 640, 428))
            uc_av.mem_write(av_out_rect, bytes(0x20))
            call_thumb(uc_av, 0x743D84, (av_out_rect, av_msg_cmd, av_in_area, disp_obj, sel), stack_top)
            self.assertEqual(struct.unpack("<4H", uc_av.mem_read(av_out_rect + 8, 8)), exp_out)
            uc_av.mem_write(av_in_area + 0x0C, struct.pack("<4H", 0, 0, 640, 480))

        evf_scaled_out = (
            call_thumb(uc_av, 0x73774E, (1024, 0), stack_top),
            call_thumb(uc_av, 0x737752, (768, 26), stack_top),
            call_thumb(uc_av, 0x73772E, (1024, 640), stack_top),
            call_thumb(uc_av, 0x73773E, (768, 428), stack_top),
        )
        self.assertEqual(evf_scaled_out, (0, 41, 1024, 684))


class TestA7cV2JiritsuMountAndGuards(unittest.TestCase):
    def test_mock_cli_preflight_apply_all_packs_and_putback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "a7c_cli"
            rc_pre, pre = _run_cli(
                "preflight", "--body", "a7c_203", "--mock-camera", "--mock-state", "stock",
                "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_pre, 0, pre)
            self.assertTrue(pre["ready"], pre)

            # Default apply selects core_open_gate + anamorphic_3x2 + screen_3x2 -> ["L5", "V19", "S16"]
            rc_def, app_def = _run_cli(
                "apply", "--body", "a7c_203", "--mock-camera", "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_def, 0, app_def)
            self.assertEqual(app_def["steps_run"], ["L5", "V19", "S16"])
            self.assertEqual(app_def["active_packs"], ["core_open_gate", "anamorphic_3x2", "screen_3x2"])

            rc_put_def, put_def = _run_cli(
                "putback", "--body", "a7c_203", "--packs", "core_open_gate,anamorphic_3x2,screen_3x2",
                "--mock-camera", "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_put_def, 0, put_def)
            self.assertEqual(put_def["steps_run"], ["S17", "V20", "L6"])

            # Fresh preflight + full optional packs
            rc_pre2, _ = _run_cli(
                "preflight", "--body", "a7c_203", "--mock-camera", "--mock-state", "stock",
                "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_pre2, 0)
            rc_all, app_all = _run_cli(
                "apply", "--body", "a7c_203",
                "--packs", "anamorphic_3x2,screen_3x2,dfe_diag_guard,movie_nr_off,scinetone_gamma,raster_2560",
                "--mock-camera", "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_all, 0, app_all)
            self.assertEqual(app_all["steps_run"], ["L5", "V19", "S1", "M1", "C1", "L16", "L19", "S16"])
            self.assertEqual(
                app_all["active_packs"],
                ["core_open_gate", "anamorphic_3x2", "dfe_diag_guard", "movie_nr_off", "scinetone_gamma", "raster_2560", "screen_3x2"],
            )

            rc_put_all, put_all = _run_cli(
                "putback", "--body", "a7c_203", "--mock-camera", "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_put_all, 0, put_all)
            self.assertEqual(put_all["steps_run"], ["S17", "L20", "L17", "C2", "M2", "S2", "V20", "L6"])
            self.assertEqual(put_all["state"], "stock")

    def test_mock_cli_express_apply_and_putback_with_anamorphic_3x2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td) / "a7c_express_cli"
            rc_app, app = _run_cli(
                "express-apply", "--body", "a7c_203",
                "--packs", "core_open_gate,anamorphic_3x2,screen_3x2,movie_nr_off,scinetone_gamma",
                "--mock-camera", "--mock-state", "stock",
                "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_app, 0, app)
            self.assertTrue(app["ok"], app)
            self.assertEqual(app["state"], "applied")
            self.assertEqual(
                app["active_packs"],
                ["core_open_gate", "anamorphic_3x2", "movie_nr_off", "scinetone_gamma", "screen_3x2"],
            )
            self.assertEqual(app["steps_run"], ["L5", "V19", "M1", "C1", "S16"])

            rc_put, put = _run_cli(
                "express-putback", "--body", "a7c_203",
                "--packs", "core_open_gate,anamorphic_3x2,screen_3x2,movie_nr_off,scinetone_gamma",
                "--mock-camera", "--session-dir", str(sdir), "--json",
            )
            self.assertEqual(rc_put, 0, put)
            self.assertTrue(put["ok"], put)
            self.assertEqual(put["state"], "stock")
            self.assertEqual(put["steps_run"], ["S17", "C2", "M2", "V20", "L6"])

    def test_jiritsu_mount_ordering_fallback_and_finally_unmount_on_failure(self) -> None:
        kit_dir, man = ssr.load_body_manifest("a7c_203")
        pins, _ = ssr.step_pins(man)
        steps = ["check", "L5", "V19", "S16", "S1", "M1", "C1", "L16", "L19", "check"]
        libs = {sid: (kit_dir / pins[sid][0]).read_bytes() for sid in set(steps)}
        sha_to_sid = {c.sha256(blob): sid for sid, blob in libs.items()}

        def _make_recording_sim(**kwargs: Any) -> tuple[Any, list[tuple[str, Any]]]:
            sim = ssr.make_sim_multi(libs, body_id="a7c_203", **kwargs)
            events: list[tuple[str, Any]] = []
            orig_handle = sim._handle

            def _rec_handle(pfunc: int, body: bytes) -> tuple[int, bytes]:
                code = struct.unpack_from("<H", body, 2)[0] if len(body) >= 4 else None
                if code == R.JIRITSU_MOUNT:
                    events.append(("JIRITSU_MOUNT", bytes(body[4:])))
                elif code == R.SET_FILE_PATH:
                    events.append(("SET_FILE_PATH", body[5:].decode("utf8", "replace")))
                elif code == R.GET_FILE2:
                    events.append(("GET_FILE2", None))
                elif code == R.SET_FILE2:
                    events.append(("SET_FILE2", len(body) - 7))
                elif code == R.FILE_DELETE2:
                    events.append(("FILE_DELETE2", None))
                return orig_handle(pfunc, body)

            sim._handle = _rec_handle
            return sim, events

        # 1. Batch succeed with fallback result path (/tmp/jiritsu/readcheck_result.txt)
        sim_ok, ev_ok = _make_recording_sim(sim_result_path="/tmp/jiritsu/readcheck_result.txt")
        with contextlib.redirect_stdout(io.StringIO()):
            res_ok = ssr.run_batch_single_session(
                "a7c_203",
                steps,
                "2.03",
                writes_memory=True,
                express=True,
                sim_driver=sim_ok,
                settle_seconds=0.0,
            )
        self.assertTrue(res_ok["ok"], res_ok)
        self.assertEqual(sim_ok.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
        self.assertFalse(sim_ok.mounted)
        self.assertEqual(ev_ok[0], ("JIRITSU_MOUNT", R.MOUNT_WORK_AREA))
        self.assertEqual(ev_ok[1], ("SET_FILE_PATH", R.KNOWN_PATH.decode()))
        self.assertEqual(ev_ok[-1], ("JIRITSU_MOUNT", R.UNMOUNT_WORK_AREA))
        self.assertEqual(res_ok["step_results"][0]["out"]["result_path"], "/tmp/jiritsu/readcheck_result.txt")

        # 2. Failure during step load must still send JIRITSU_MOUNT 00 01 in finally
        sim_fail, ev_fail = _make_recording_sim(fault="load")
        with contextlib.redirect_stdout(io.StringIO()):
            res_fail = ssr.run_batch_single_session(
                "a7c_203",
                ["L5"],
                "2.03",
                writes_memory=True,
                express=True,
                sim_driver=sim_fail,
                settle_seconds=0.0,
            )
        self.assertFalse(res_fail["ok"])
        self.assertIn("no result file after L5", res_fail["stopped"] or "")
        self.assertEqual(sim_fail.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
        self.assertFalse(sim_fail.mounted)
        self.assertEqual(ev_fail[0], ("JIRITSU_MOUNT", R.MOUNT_WORK_AREA))
        self.assertEqual(ev_fail[-1], ("JIRITSU_MOUNT", R.UNMOUNT_WORK_AREA))

        # 3. Single-step body_run also mounts before DeviceInfo.xml and unmounts in finally even on DeviceInfo mismatch
        lib_l5 = ssr.use("a7c_203", "L5")
        s_bad, sim_bad, stopped_bad = R.simulate(
            lib_l5,
            ssr.body_run,
            files={"/usr/share/pmbp/DeviceInfo.xml": b"<wrong/>"},
            allow_mount=True,
            result_paths=(R.RESULT_PATH_NET, R.RESULT_PATH_JIT),
        )
        self.assertTrue(stopped_bad)
        self.assertEqual(R.sent(s_bad), ["JIRITSU_MOUNT", "SET_FILE_PATH", "GET_FILE2", "JIRITSU_MOUNT"])
        self.assertEqual(sim_bad.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
        self.assertFalse(sim_bad.mounted)

    def test_multistep_guard_mount_refusals_and_unmounted_error_code(self) -> None:
        from pmca.usb.sony import SonySenserAuthDevice, SonySenserDevice

        kit_dir, man = ssr.load_body_manifest("a7c_203")
        pins, _ = ssr.step_pins(man)
        lib_l5 = (kit_dir / pins["L5"][0]).read_bytes()
        sha_l5 = pins["L5"][1]

        sim = ssr.make_sim_multi({"L5": lib_l5}, body_id="a7c_203")
        c.use_pmca()
        sess = c.Session("a7c_guard_test", write=False, test="CT6")
        driver = c.GuardedDriver(sim, sess, "senser")
        auth = SonySenserAuthDevice(driver)
        auth.start()
        try:
            auth.authenticate()
            dev_guard = SonySenserDevice(driver)
            guard = R.MultiStepGuard(
                dev_guard,
                sess,
                lib_l5,
                sha_l5,
                allow_mount=True,
                result_paths=(R.RESULT_PATH_NET, R.RESULT_PATH_JIT),
            )
            # 1. MultiStepGuard refuses area 1 (01 00), 0x4003 format, and invalid mount payloads
            for bad_code, bad_payload in (
                (R.JIRITSU_MOUNT, b"\x01\x00"),
                (R.JIRITSU_MOUNT, b"\x00\x02"),
                (R.JIRITSU_MOUNT, b""),
                (0x4003, b"\x00\x00"),
                (0x4003, b"\x00"),
            ):
                with self.assertRaises(c.GuardRefusal):
                    guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, bad_code) + bad_payload)

            # 2. Unmounted file access returns 0x10000004 (WORK_AREA_UNMOUNTED) before mount and after unmount
            self.assertFalse(sim.mounted)
            resp_sel, st_sel = guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.SET_FILE_PATH) + b"\x00" + R.KNOWN_PATH)
            self.assertEqual(resp_sel, 0)
            self.assertEqual(struct.unpack("<I", st_sel)[0], R.ST_OK)
            resp_get, st_get = guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.GET_FILE2) + b"\x00\xff\x00")
            self.assertEqual(resp_get, 0)
            self.assertEqual(struct.unpack("<I", st_get[:4])[0], R.WORK_AREA_UNMOUNTED)
            self.assertEqual(R.WORK_AREA_UNMOUNTED, 0x10000004)

            # Mount allows file access, then unmount restores 0x10000004
            resp_m, st_m = guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.JIRITSU_MOUNT) + R.MOUNT_WORK_AREA)
            self.assertEqual((resp_m, struct.unpack("<I", st_m)[0]), (0, R.ST_OK))
            self.assertTrue(sim.mounted)
            guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.SET_FILE_PATH) + b"\x00" + R.KNOWN_PATH)
            _rg, st_ok = guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.GET_FILE2) + b"\x00\xff\x00")
            self.assertEqual(struct.unpack("<I", st_ok[:4])[0], R.ST_OK)

            resp_u, st_u = guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.JIRITSU_MOUNT) + R.UNMOUNT_WORK_AREA)
            self.assertEqual((resp_u, struct.unpack("<I", st_u)[0]), (0, R.ST_OK))
            self.assertFalse(sim.mounted)
            guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.SET_FILE_PATH) + b"\x00" + R.KNOWN_PATH)
            _ru, st_after = guard.send(c.PFUNC_ADJUST, struct.pack("<HH", 0x1001, R.GET_FILE2) + b"\x00\xff\x00")
            self.assertEqual(struct.unpack("<I", st_after[:4])[0], R.WORK_AREA_UNMOUNTED)
        finally:
            auth.stop()

    def test_last_saved_sha_reads_express_batch_steps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            priv = Path(td)
            batch = priv / "CT6_20261129T025250Z_a7c_express_batch"
            batch.mkdir(parents=True)
            manifest = {
                "results": {
                    "ct6": {
                        "express": True,
                        "steps": [
                            {"step_id": "check", "result": {"sha256": "aaa111"}},
                            {"step_id": "L5", "result": {"sha256": "bbb222"}},
                            {"step_id": "check", "result": {"sha256": "ccc333"}},
                        ],
                    }
                }
            }
            (batch / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
            with mock.patch.object(ssr, "private_root", return_value=priv):
                self.assertEqual(ssr.last_saved_sha(), "ccc333")


if __name__ == "__main__":
    unittest.main()

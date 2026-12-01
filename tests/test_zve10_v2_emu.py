#!/usr/bin/env python3
"""Offline ELF32/Capstone gate, strict No-VFP Cortex-A5 Unicorn emulation, Jiritsu MOUNT, and Windows USB tests for zve10_203."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import struct
import sys
import types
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
import ct1_stage2_service as s2  # noqa: E402
import ct6_level1_run as R  # noqa: E402
import studio_step_run as ssr  # noqa: E402

KIT_DIR = REPO_ROOT / "kits" / "zve10_203"
FW_DIR = Path(os.environ.get("SONY_ZVE10_FW_DIR", str(WORKSPACE_ROOT / "firmwares" / "zve10" / "ghidra_targets")))

LIB_MAX = 65520
EXPECTED_HELPERS = (
    "libJit_zve10_check.so",
    "libJit_zve10_dump.so",
    "libJit_zve10_L5.so",
    "libJit_zve10_L6.so",
    "libJit_zve10_L16.so",
    "libJit_zve10_L17.so",
    "libJit_zve10_L19.so",
    "libJit_zve10_L20.so",
)

MPR_BASE = 0x40000000
SEN_BASE = 0x41000000
JIT_BASE = 0x42000000
LOW_DDR_MAP = 0x5F000000
DDR_PHYS = 0x035C6000
DDR_MAP = 0x60000000
AV_LOW_PHYS = 0x03500000

ULOG_LOW_PHYS = 0x03170000
ULOG_LOW_MAP = 0x5D000000
ULOG_LOW_SIZE = 0x00080000
ULOG_SUB_PHYS = 0x03173054
ULOG_SUB_TOTAL = 0xB68B8
CAMLOG_LAST_PHYS = 0x031B30E4
CAMLOG_LAST_SIZE = 0x2024
CAMLOG_FIRST_PHYS = 0x031D512C
CAMLOG_FIRST_SIZE = 0xA044
PHYS_DELTA = 0x60000000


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
    dyn_entries: dict[int, int] = {}
    for idx in range(e_phnum):
        off = e_phoff + idx * e_phentsize
        p_type, p_off, p_va, _p_pa, p_filesz, p_memsz, p_flags, _p_align = struct.unpack_from("<8I", blob, off)
        if p_type == 1:  # PT_LOAD
            pt_loads.append((p_off, p_va, p_filesz, p_memsz))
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
    for sh in sections:
        _sh_name, sh_type, _sh_flags, _sh_addr, sh_offset, sh_size, sh_link, _info, _align, sh_entsize = sh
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
        "exec_segments": exec_segments,
        "dyn_entries": dyn_entries,
        "undef_syms": undef_syms,
    }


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


class TestZve10V2BinaryGate(unittest.TestCase):
    def test_manifest_elf32_clang18_and_zero_fp_simd_disassembly(self) -> None:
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
        self.assertEqual(man["body_id"], "zve10_203")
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
            self.assertIn(b"clang version 18.1.6", blob, f"{step_id}: missing clang version 18.1.6 marker")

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


class TestZve10V2NoVfpUnicornEmu(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            import unicorn  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest("unicorn not installed in this Python interpreter") from exc
        if not (FW_DIR / "av-cam.bin").is_file() or not (FW_DIR / "libmpr.so").is_file():
            raise unittest.SkipTest(f"Offline ZV-E10 firmware binaries not present at {FW_DIR}")
        cls.raw_avcam = (FW_DIR / "av-cam.bin").read_bytes()
        cls.stock_libmpr = (FW_DIR / "libmpr.so").read_bytes()
        cls.stock_sencore = (FW_DIR / "libsencore.so").read_bytes()
        cls.stock_jiritsu = (FW_DIR / "libJiritsu.so").read_bytes()

    def _new_state(self) -> tuple[bytearray, bytes, bytearray]:
        avcam = bytearray(self.raw_avcam)
        # Simulate live liro.ko ft_backup mutation at 0x00d8..0x041c observed on CXD90045 hardware.
        avcam[0xD8:0x41C] = bytes(((i * 37 + 0x5A) & 0xFF) for i in range(0x41C - 0xD8))
        return avcam, bytes(avcam), bytearray(self.stock_libmpr)

    def _run_helper_strict_no_vfp(
        self,
        so_name: str,
        avcam: bytearray,
        libmpr: bytearray,
        *,
        result_fallback: bool = False,
        fail_av_pread_on_write_n: int | None = None,
        fail_lm_pwrite_n: int | None = None,
        camlog_blob: bytes | None = None,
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

        mpr_sz = (len(libmpr) + 0xFFF) & ~0xFFF
        uc.mem_map(MPR_BASE, mpr_sz)
        uc.mem_write(MPR_BASE, bytes(libmpr))
        uc.mem_map(LOW_DDR_MAP, 0x100000)
        uc.mem_map(ULOG_LOW_MAP, ULOG_LOW_SIZE)
        if camlog_blob:
            uc.mem_write(ULOG_LOW_MAP, camlog_blob[:ULOG_LOW_SIZE])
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
            f"{MPR_BASE:08x}-{MPR_BASE + len(self.stock_libmpr):08x} r-xp 00000000 00:00 0 /usr/lib/libmpr.so\n"
            f"{SEN_BASE:08x}-{SEN_BASE + len(self.stock_sencore):08x} r-xp 00000000 00:00 0 /usr/lib/libsencore.so\n"
            f"{JIT_BASE:08x}-{JIT_BASE + len(self.stock_jiritsu):08x} r-xp 00000000 00:00 0 /usr/lib/libJiritsu.so\n"
        ).encode()
        file_blobs = {
            "/proc/cmdline": b"console=ttynull mem=1G@0 memrsv=0x1A5E000@0x02E68000\n",
            "/proc/self/maps": maps_txt,
            "/usr/lib/libmpr.so": self.stock_libmpr,
            "/usr/lib/libsencore.so": self.stock_sencore,
            "/usr/lib/libJiritsu.so": self.stock_jiritsu,
            "/proc/version": b"Linux version 3.0.27_nl-rt106+\n",
            "/proc/iomem": b"",
            "/proc/mounts": b"/dev/nflasha6 /tmp/jiritsu vfat rw 0 0\n",
            "/proc/modules": b"",
            "/proc/meminfo": b"",
            "/proc/self/status": b"",
        }
        fds: dict[int, list[Any]] = {}
        next_fd = [10]
        rw_mmap_count = [0]
        lm_pwrite_count = [0]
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
            elif nr == 180:  # pread64
                buf = emu.reg_read(UC_ARM_REG_R1)
                cnt = emu.reg_read(UC_ARM_REG_R2)
                phys = emu.reg_read(UC_ARM_REG_R4)
                if (
                    fail_av_pread_on_write_n is not None
                    and not injected_av_fail_done[0]
                    and rw_mmap_count[0] == fail_av_pread_on_write_n
                ):
                    injected_av_fail_done[0] = True
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                    return
                off_av = phys - DDR_PHYS
                if 0 <= off_av <= len(avcam) - cnt:
                    emu.mem_write(buf, bytes(emu.mem_read(DDR_MAP + off_av, cnt)))
                    emu.reg_write(UC_ARM_REG_R0, cnt)
                elif ULOG_LOW_PHYS <= phys and phys + cnt <= ULOG_LOW_PHYS + ULOG_LOW_SIZE:
                    emu.mem_write(buf, bytes(emu.mem_read(ULOG_LOW_MAP + (phys - ULOG_LOW_PHYS), cnt)))
                    emu.reg_write(UC_ARM_REG_R0, cnt)
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
            elif nr == 181:  # pwrite64
                lm_pwrite_count[0] += 1
                if fail_lm_pwrite_n is not None and lm_pwrite_count[0] == fail_lm_pwrite_n:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                    return
                buf = emu.reg_read(UC_ARM_REG_R1)
                cnt = emu.reg_read(UC_ARM_REG_R2)
                va = emu.reg_read(UC_ARM_REG_R4)
                if MPR_BASE <= va < MPR_BASE + len(libmpr):
                    emu.mem_write(va, bytes(emu.mem_read(buf, cnt)))
                    emu.reg_write(UC_ARM_REG_R0, cnt)
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
            elif nr == 192:  # mmap2
                prot = emu.reg_read(UC_ARM_REG_R2)
                pgoff = emu.reg_read(UC_ARM_REG_R5)
                phys = pgoff << 12
                if (prot & 2) and (b"checks passed:" in out):
                    rw_mmap_count[0] += 1
                if DDR_PHYS <= phys < DDR_PHYS + len(avcam):
                    emu.reg_write(UC_ARM_REG_R0, DDR_MAP + (phys - DDR_PHYS))
                elif AV_LOW_PHYS <= phys < DDR_PHYS:
                    emu.reg_write(UC_ARM_REG_R0, LOW_DDR_MAP + (phys - AV_LOW_PHYS))
                elif ULOG_LOW_PHYS <= phys < ULOG_LOW_PHYS + ULOG_LOW_SIZE:
                    emu.reg_write(UC_ARM_REG_R0, ULOG_LOW_MAP + (phys - ULOG_LOW_PHYS))
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
            else:
                emu.reg_write(UC_ARM_REG_R0, 0)

        uc.hook_add(UC_HOOK_INTR, on_intr)
        uc.emu_start(init_fn, 0xDEAD0000)
        libmpr[:] = bytes(uc.mem_read(MPR_BASE, len(libmpr)))
        avcam[:] = bytes(uc.mem_read(DDR_MAP, len(avcam)))
        return out.decode("latin1", "replace")

    def test_check_with_ft_backup_and_fallback_result_path(self) -> None:
        avcam, _stock_avcam, libmpr = self._new_state()
        out_primary = self._run_helper_strict_no_vfp("libJit_zve10_check.so", avcam, libmpr, result_fallback=False)
        self.assertIn("result_path /tmp_network/readcheck_result.txt", out_primary)
        self.assertIn("lirohdr phys 0x035c6000 bytes 0a0000ea4f52494c0400000044605c63  SAME as the 2.03 update", out_primary)
        self.assertIn("guard av_hdr 0x00 len 216  SAME", out_primary)
        self.assertIn("guard av_code0 0x1000 len 4096  SAME", out_primary)
        self.assertIn("VERDICT READY (stock preflight)", out_primary)
        facts_p = ssr.parse_readonly_result("zve10_203", "check", out_primary.encode("utf8"))
        self.assertTrue(facts_p["s3"]["ready"], facts_p["s3"])
        self.assertEqual(facts_p["s3"]["state"], "stock")
        self.assertEqual(facts_p["problems"], 0)

        out_fallback = self._run_helper_strict_no_vfp("libJit_zve10_check.so", avcam, libmpr, result_fallback=True)
        self.assertIn("result_path /tmp/jiritsu/readcheck_result.txt", out_fallback)
        self.assertIn("VERDICT READY (stock preflight)", out_fallback)
        facts_f = ssr.parse_readonly_result("zve10_203", "check", out_fallback.encode("utf8"))
        self.assertTrue(facts_f["s3"]["ready"], facts_f["s3"])

    def test_dump_captures_ddr_pages_and_camlog_with_mac_redaction(self) -> None:
        avcam, _stock_avcam, libmpr = self._new_state()
        camlog_blob = bytearray(ULOG_LOW_SIZE)
        struct.pack_into("<III", camlog_blob, ULOG_SUB_PHYS - ULOG_LOW_PHYS, 0x53554253, 3, ULOG_SUB_TOTAL)

        last_off = CAMLOG_LAST_PHYS - ULOG_LOW_PHYS
        last_buf_va = CAMLOG_LAST_PHYS + 0x24 + PHYS_DELTA
        struct.pack_into("<IIIIII", camlog_blob, last_off, 0x46554252, last_buf_va, CAMLOG_LAST_SIZE - 0x24, 0, last_buf_va, last_buf_va + 64)
        msg_last = b"CAMLOG_LAST wlan mac aa:bb:cc:dd:ee:ff ok\n"
        camlog_blob[last_off + 0x24 : last_off + 0x24 + len(msg_last)] = msg_last

        first_off = CAMLOG_FIRST_PHYS - ULOG_LOW_PHYS
        first_buf_va = CAMLOG_FIRST_PHYS + 0x24 + PHYS_DELTA
        struct.pack_into("<IIIIII", camlog_blob, first_off, 0x46554252, first_buf_va, CAMLOG_FIRST_SIZE - 0x24, 0, first_buf_va, first_buf_va + 64)
        msg_first = b"CAMLOG_FIRST DrvSgc0Start boot ok\n"
        camlog_blob[first_off + 0x24 : first_off + 0x24 + len(msg_first)] = msg_first

        out_dump = self._run_helper_strict_no_vfp(
            "libJit_zve10_dump.so",
            avcam,
            libmpr,
            camlog_blob=bytes(camlog_blob),
        )
        self.assertIn("VERDICT READY (stock preflight)", out_dump)
        self.assertIn("ddrpage sensor_geom ", out_dump)
        for tag in ("fe_rec_a", "fe_rec_b", "dfe_lists", "timing_rom", "refresh_state", "imx284_reg"):
            self.assertIn(f"ddrpage {tag} ", out_dump)
        facts_dump = ssr.parse_readonly_result("zve10_203", "dump", out_dump.encode("utf8"))
        self.assertTrue(facts_dump["s3"]["ready"], facts_dump["s3"])
        self.assertEqual(facts_dump["s3"]["pages"], 30)
        self.assertIn("camlog subsystem phys 0x03173054 header ", out_dump)
        self.assertIn("  as expected\n", out_dump)
        self.assertIn("CAMLOG_LAST wlan mac xx:xx:xx:xx:xx:xx ok", out_dump)
        self.assertNotIn("aa:bb:cc:dd:ee:ff", out_dump)
        self.assertIn("CAMLOG_FIRST DrvSgc0Start boot ok", out_dump)

    def test_l5_l16_l19_roundtrip_and_atomic_rollback(self) -> None:
        avcam, stock_avcam, libmpr = self._new_state()
        stock_libmpr = bytes(libmpr)

        # Core L5 -> check -> L6
        out_l5 = self._run_helper_strict_no_vfp("libJit_zve10_L5.so", avcam, libmpr)
        self.assertIn("DONE: every site holds the target bytes (apply)", out_l5)
        self.assertEqual(ssr.parse_write_result("L5", "L5", out_l5.encode("utf8"))["s3"]["outcome"], "DONE")
        out_chk1 = self._run_helper_strict_no_vfp("libJit_zve10_check.so", avcam, libmpr)
        self.assertIn("VERDICT READY (open gate applied)", out_chk1)
        out_l6 = self._run_helper_strict_no_vfp("libJit_zve10_L6.so", avcam, libmpr)
        self.assertIn("DONE: every site holds the target bytes (put back)", out_l6)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), stock_libmpr)

        # Full stack L5 + L16 + L19 -> check -> L20 + L17 + L6
        for so in ("libJit_zve10_L5.so", "libJit_zve10_L16.so", "libJit_zve10_L19.so"):
            out_app = self._run_helper_strict_no_vfp(so, avcam, libmpr)
            self.assertIn("DONE: every site holds the target bytes (apply)", out_app, f"{so}: {out_app}")
        out_chk2 = self._run_helper_strict_no_vfp("libJit_zve10_check.so", avcam, libmpr)
        self.assertIn("VERDICT READY (open gate applied)", out_chk2)
        for so in ("libJit_zve10_L20.so", "libJit_zve10_L17.so", "libJit_zve10_L6.so"):
            out_put = self._run_helper_strict_no_vfp(so, avcam, libmpr)
            self.assertIn("DONE: every site holds the target bytes (put back)", out_put, f"{so}: {out_put}")
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), stock_libmpr)

        # Injected mid-write av-cam failure on L5 rolls back atomically
        out_l5_fail = self._run_helper_strict_no_vfp(
            "libJit_zve10_L5.so",
            avcam,
            libmpr,
            fail_av_pread_on_write_n=4,
        )
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_l5_fail)
        self.assertEqual(bytes(avcam), stock_avcam)

        # Injected mid-write libmpr failure on L19 rolls back both libmpr and av-cam atomically
        out_l19_fail = self._run_helper_strict_no_vfp(
            "libJit_zve10_L19.so",
            avcam,
            libmpr,
            fail_lm_pwrite_n=5,
        )
        self.assertIn("NOT DONE: a step failed; every site touched was put back", out_l19_fail)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), stock_libmpr)


class TestZve10TransportAndWindowsDriver(unittest.TestCase):
    def test_zve10_selftest_and_jiritsu_mount_batch_and_fallback(self) -> None:
        lib_check = ssr.use("zve10_203", "check")
        done = ssr.selftest(lib_check)
        self.assertTrue(any("Jiritsu work area mounted first" in item for item in done), done)

        kit_dir, man = ssr.load_body_manifest("zve10_203")
        pins, _ = ssr.step_pins(man)
        steps = ["check", "L5", "L16", "L19", "check"]
        libs = {sid: (kit_dir / pins[sid][0]).read_bytes() for sid in set(steps)}

        def _make_recording_sim(**kwargs: Any) -> tuple[Any, list[tuple[str, Any]]]:
            sim = ssr.make_sim_multi(libs, body_id="zve10_203", **kwargs)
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

        # 1. Preflight + Express batch succeed via /tmp/jiritsu fallback with JIRITSU_MOUNT before DeviceInfo.xml
        sim_ok, ev_ok = _make_recording_sim(sim_result_path="/tmp/jiritsu/readcheck_result.txt")
        with contextlib.redirect_stdout(io.StringIO()):
            res_ok = ssr.run_batch_single_session(
                "zve10_203",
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

        # 2. Mid-session failure still sends JIRITSU_MOUNT unmount in finally
        sim_fail, ev_fail = _make_recording_sim(fault="load")
        with contextlib.redirect_stdout(io.StringIO()):
            res_fail = ssr.run_batch_single_session(
                "zve10_203",
                ["L5"],
                "2.03",
                writes_memory=True,
                express=True,
                sim_driver=sim_fail,
                settle_seconds=0.0,
            )
        self.assertFalse(res_fail["ok"])
        self.assertEqual(sim_fail.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
        self.assertFalse(sim_fail.mounted)
        self.assertEqual(ev_fail[0], ("JIRITSU_MOUNT", R.MOUNT_WORK_AREA))
        self.assertEqual(ev_fail[-1], ("JIRITSU_MOUNT", R.UNMOUNT_WORK_AREA))

    def test_windows_senser_libusb0_fallback_and_notimplemented_stoptest(self) -> None:
        c.use_pmca()
        from pmca.usb.driver.generic import libusb
        from pmca.usb.sony import SonySenserAuthDevice

        # (a) GuardedDriver converts NotImplementedError on START_SENSER into actionable WinUSB StopTest,
        #     while STOP_SENSER in finally: logs and returns cleanly without masking the StopTest.
        class _WinLibusb0Driver:
            def getId(self) -> tuple[int, int]:
                return (0x054C, 0x0336)

            def reset(self) -> None:
                pass

            def read(self, _length: int, ep: int = 0, timeout: int | None = None) -> bytes:
                raise NotImplementedError("libusb1 read unsupported on libusb0")

            def write(self, _data: bytes, ep: int = 0) -> None:
                raise NotImplementedError("libusb1 write unsupported on libusb0")

            def vendorRequestOut(self, _req: int, _val: int, _idx: int, _data: bytes = b"") -> None:
                raise NotImplementedError("libusb1 vendorRequestOut unsupported on libusb0")

        sess = c.Session("win_driver_test", write=False, test="CT1")
        gd = c.GuardedDriver(_WinLibusb0Driver(), sess, "senser")
        auth = SonySenserAuthDevice(gd)
        with self.assertRaises(c.StopTest) as ctx:
            try:
                auth.start()
            finally:
                auth.stop()  # Must not raise NotImplementedError or mask StopTest
        self.assertIn("WinUSB", str(ctx.exception))
        self.assertIn("054C:0336", str(ctx.exception))
        self.assertTrue(any(e.get("kind") == "senser_stop_unsupported" for e in sess.events), sess.events)

        # (b) _open_service_driver tries usb.backend.libusb0 on win32 when PnP shows service == "libusb0"
        class _FakeLibusb1Backend:
            pass
        _FakeLibusb1Backend.__module__ = "usb.backend.libusb1"

        class _FakeDev:
            def __init__(self, backend: Any) -> None:
                self.idVendor = 0x054C
                self.idProduct = 0x0336
                self.backend = backend

            def __iter__(self) -> Any:
                return iter([[types.SimpleNamespace(bInterfaceClass=libusb.USB_CLASS_VENDOR_SPECIFIC)]])

        handle1 = libusb.UsbDeviceHandle(_FakeDev(_FakeLibusb1Backend()), 0x054C, 0x0336)
        pnp_rows = [{"instance_id": r"USB\VID_054C&PID_0336\001", "service": "libusb0"}]
        fake_backend0 = object()
        fake_dev0 = _FakeDev(fake_backend0)
        fake_drv0 = object()

        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch("usb.backend.libusb0.get_backend", return_value=fake_backend0), \
             mock.patch("usb.core.find", return_value=[fake_dev0]), \
             mock.patch.object(libusb.VendorSpecificContext, "openDevice", return_value=fake_drv0) as m_open:
            got = s2._open_service_driver(sess, handle1, pnp_rows=pnp_rows)
        self.assertIs(got, fake_drv0)
        self.assertEqual(sess.results.get("libusb_backend"), "usb.backend.libusb0")
        self.assertEqual(m_open.call_count, 1)
        self.assertIs(m_open.call_args[0][0].handle, fake_dev0)

        # (c) When openDevice raises NotImplementedError and no libusb0 backend is present, raises StopTest mentioning WinUSB
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch("usb.backend.libusb0.get_backend", return_value=None), \
             mock.patch.object(libusb.VendorSpecificContext, "openDevice", side_effect=NotImplementedError("not supported")):
            with self.assertRaises(c.StopTest) as ctx2:
                s2._open_service_driver(sess, handle1, pnp_rows=[{"instance_id": r"USB\VID_054C&PID_0336\001", "service": "WinUSB"}])
        self.assertIn("WinUSB", str(ctx2.exception))
        self.assertIn("054C:0336", str(ctx2.exception))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Offline Unicorn AArch64 + ARM Thumb-2/VFP verification suite for packs_isp_hdmi.

Covers:
  1. Manifest SHA-256, < 65,520 B size bound, <= 16 B guard cap, zero R_AARCH64_ABS* relocs, clean-room audit.
  2. Cross-pack & existing-pack non-overlap (S16, H16, L5, L16, U16, N16, D16, X16, P16, G16).
  3. Unicorn AArch64 execution of ALL 26 compiled libJit_*.so helpers (apply, idempotence, putback,
     guard refusal, and mid-write DMA rollback).
  4. Unicorn Thumb-2/VFP emulation against unpacked offline cpapp-b.bin slices for:
     - nr_off (N16): CamNrv temporal NR + CAMNRS::job_YC_CalcParam spatial NR + ZV 0x382044 dead-end proof.
     - desqueeze_af (D16): cpActAfWindow / cpActAfWindowRemoteSend / cpActTrackingFrame + r0==2 HDMI bypass.
     - anamorphic_17_18x (X16): LCD + HDMI 1.7x and 1.8x adaptive 3:2 / 16:9 / 17:9 de-squeeze + SetDeSqueeze.
     - hdmi32_pro (P16): VDF HDMI Info. Display = On + Cinema OSD 3:2 layout preservation across all 3 bodies.
     - burst_zv (G16): ZV-E1 100 ms -> 80 ms (~12.5 fps) burst table + .data pointer cross-check.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
import unittest
from pathlib import Path
from typing import Any

try:
    import unicorn as uc
    from unicorn import arm64_const as c64
    from unicorn import arm_const as c32
    HAS_UNICORN = True
except ImportError:  # pragma: no cover
    uc = None  # type: ignore[assignment]
    c64 = None  # type: ignore[assignment]
    c32 = None  # type: ignore[assignment]
    HAS_UNICORN = False

TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
PACKS_DIR = STUDIO_ROOT / "src" / "packs_isp_hdmi"
DESIGNS_DIR = STUDIO_ROOT / "designs"

sys.path.insert(0, str(STUDIO_ROOT / "src" / "common"))
sys.path.insert(0, str(STUDIO_ROOT / "scripts"))
import reloc_guard  # noqa: E402
import verify_clean_room  # noqa: E402

LOAD_BASE = 0x108000
MANIFEST_PATH = PACKS_DIR / "manifest_isp_hdmi.json"

BODIES = {
    "fx3_702": {
        "short": "fx3",
        "fw_dir": "fx3",
        "design_tag": "fx3_702",
        "drv_global": 0x0127B520,
        "cp_lo": 0x000C0000,
        "cp_hi": 0x02100000,
    },
    "a7s3_501": {
        "short": "s3",
        "fw_dir": "a7siii",
        "design_tag": "s3_501",
        "drv_global": 0x012A4BA8,
        "cp_lo": 0x000C0000,
        "cp_hi": 0x02100000,
    },
    "zve1_202": {
        "short": "zv",
        "fw_dir": "zve1",
        "design_tag": "zv_202",
        "drv_global": 0x017F2728,
        "cp_lo": 0x000C0000,
        "cp_hi": 0x02700000,
    },
}

EXISTING_HEADERS_BY_BODY = {
    "fx3_702": [
        ("S16", STUDIO_ROOT / "src" / "fx3_702" / "expected_sites_ogsq_fx3_v2.h"),
        ("H16", STUDIO_ROOT / "src" / "fx3_702" / "expected_words_hdmi32_fx3_702.h"),
        ("L5", STUDIO_ROOT / "src" / "fx3_702" / "expected_words_lcd32dsq_fx3_v1.h"),
        ("L16", STUDIO_ROOT / "src" / "fx3_702" / "expected_words_outsz2560_fx3_v1.h"),
        ("U16", WORKSPACE_ROOT / "opengate-cores3" / "fx3_ultimate" / "unified" / "expected_words_unified_fx3_702.h"),
    ],
    "a7s3_501": [
        ("S16", STUDIO_ROOT / "src" / "a7s3_501" / "expected_sites_ogsq_s3_v6.h"),
        ("H16", STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_hdmi32_s3_501.h"),
        ("L5", STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_lcdratio32_s3_v1.h"),
        ("L16", STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_outsz2560_s3_v1.h"),
    ],
    "zve1_202": [
        ("S16", STUDIO_ROOT / "src" / "zve1_202" / "expected_sites_ogsq_zv_v3.h"),
        ("H16", STUDIO_ROOT / "src" / "zve1_202" / "expected_words_hdmi32_zv_202.h"),
        ("L5", STUDIO_ROOT / "src" / "zve1_202" / "expected_words_lcdfill_zv_v2.h"),
        ("L16", STUDIO_ROOT / "src" / "zve1_202" / "expected_words_outsz2560_zv_v1.h"),
    ],
}

HEADER_BY_STEP = {
    "N16": lambda tag: PACKS_DIR / f"expected_words_nr_off_{tag}.h",
    "N17": lambda tag: PACKS_DIR / f"expected_words_nr_off_{tag}.h",
    "D16": lambda tag: PACKS_DIR / f"expected_words_desqueeze_af_{tag}.h",
    "D17": lambda tag: PACKS_DIR / f"expected_words_desqueeze_af_{tag}.h",
    "X16": lambda tag: PACKS_DIR / f"expected_words_anamorphic_{tag}.h",
    "X17": lambda tag: PACKS_DIR / f"expected_words_anamorphic_{tag}.h",
    "P16": lambda tag: PACKS_DIR / f"expected_words_hdmi32_pro_{tag}.h",
    "P17": lambda tag: PACKS_DIR / f"expected_words_hdmi32_pro_{tag}.h",
    "G16": lambda _tag: PACKS_DIR / "expected_words_burst_zv_202.h",
    "G17": lambda _tag: PACKS_DIR / "expected_words_burst_zv_202.h",
}


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _xreg(idx: int) -> int:
    return getattr(c64, f"UC_ARM64_REG_X{idx}")


def _parse_words_h(path: Path) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    txt = path.read_text(encoding="utf8")
    words: list[tuple[int, bytes, bytes]] = []
    guards: list[tuple[int, bytes]] = []
    mode = None
    for line in txt.splitlines():
        if "ram_words[]" in line:
            mode = "w"
            continue
        if "ram_guards[]" in line:
            mode = "g"
            continue
        if "};" in line:
            mode = None
            continue
        if mode == "w":
            nums = re.findall(r"0x[0-9a-fA-F]+", line)
            if nums:
                addr = int(nums[0], 16)
                bs = bytes(int(x, 16) for x in nums[1:])
                assert len(bs) == 8
                words.append((addr, bs[:4], bs[4:]))
        elif mode == "g":
            m = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*,\s*\{([^}]+)\}", line)
            if m:
                addr = int(m.group(1), 16)
                ln = int(m.group(2))
                bs = bytes(int(x.strip(), 16) for x in m.group(3).split(","))[:ln]
                guards.append((addr, bs))
    return words, guards


def _parse_any_ranges(path: Path) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    txt = path.read_text(encoding="utf8")
    words: list[tuple[int, int]] = []
    guards: list[tuple[int, int]] = []
    mode = None
    for line in txt.splitlines():
        if "ram_words[]" in line or "cp_sites[]" in line:
            mode = "w"
            continue
        if "ram_guards[]" in line:
            mode = "g"
            continue
        if "};" in line:
            mode = None
            continue
        if mode == "w":
            ms = re.match(r'\s*\{\s*"[^"]+"\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*,', line)
            mr = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)\s*,", line)
            if ms:
                a = int(ms.group(1), 16)
                words.append((a, a + int(ms.group(2))))
            elif mr:
                a = int(mr.group(1), 16)
                words.append((a, a + 4))
        elif mode == "g":
            m = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*,", line)
            if m:
                a = int(m.group(1), 16)
                guards.append((a, a + int(m.group(2))))
    return words, guards


def _cp_bin_path(body_id: str) -> Path:
    return WORKSPACE_ROOT / "firmwares" / BODIES[body_id]["fw_dir"] / "ghidra_targets" / ("cpapp-" + "b.bin")


def _apply_words_to_ram(ram: dict[int, bytearray], words: list[tuple[int, bytes, bytes]], back: bool = False) -> None:
    seq = reversed(words) if back else words
    for addr, st, ch in seq:
        exp = ch if back else st
        rep = st if back else ch
        page = addr & ~0xFFF
        off = addr & 0xFFF
        buf = ram.setdefault(page, bytearray(0x1000))
        assert bytes(buf[off : off + 4]) == exp, f"{addr:#x}: {buf[off:off+4].hex()} != {exp.hex()}"
        buf[off : off + 4] = rep


def _run_l16_so_unicorn(
    so_path: Path,
    cp_ram: dict[int, bytearray],
    fail_on_write: int | None = None,
) -> tuple[str, int, int]:
    """Emulate a LEVEL=16/17 libJit_*.so helper in Unicorn AArch64 against sparse page-backed cp_ram."""
    elf = so_path.read_bytes()
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf, 0x36)
    phs = [struct.unpack_from("<IIQQQQQQ", elf, e_phoff + i * e_phentsize) for i in range(e_phnum)]

    SOB, STUB, BUF, PHYS, STACK, STOP = 0x10000000, 0x20000000, 0x30000000, 0x410000000, 0x40000000, 0x50000000
    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    mu.reg_write(c64.UC_ARM64_REG_CPACR_EL1, mu.reg_read(c64.UC_ARM64_REG_CPACR_EL1) | (3 << 20))
    for base, size in ((SOB, 0x100000), (STUB, 0x1000), (BUF, 0x2000), (STACK, 0x100000), (STOP, 0x1000)):
        mu.mem_map(base, size)
    for p in phs:
        if p[0] == 1:
            mu.mem_write(SOB + p[3], elf[p[2] : p[2] + p[5]])

    va2off = lambda va: next(p[2] + va - p[3] for p in phs if p[0] == 1 and p[3] <= va < p[3] + p[5])
    dyn = next(p for p in phs if p[0] == 2)
    tags: dict[int, int] = {}
    needed: list[int] = []
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        if t == 1:
            needed.append(v)
        else:
            tags[t] = v

    cstr = lambda o: elf[o : elf.index(b"\0", o)].decode("ascii", "replace")
    assert [cstr(va2off(tags[5]) + n) for n in needed] == ["libsencore.so"]
    sym_name = lambda i: cstr(va2off(tags[5]) + struct.unpack_from("<I", elf, va2off(tags[6]) + 24 * i)[0])
    stubs = {"_Z9dmm_allocjPj": STUB, "_Z8dmm_freej": STUB + 16, "sen_dma_transfer": STUB + 32}
    for addr in stubs.values():
        mu.mem_write(addr, struct.pack("<I", 0xD65F03C0))

    for t, s in ((7, 8), (23, 2)):
        if t in tags:
            for o in range(va2off(tags[t]), va2off(tags[t]) + tags[s], 24):
                where, info, add = struct.unpack_from("<QQq", elf, o)
                val = SOB + add if (info & 0xFFFFFFFF) == 1027 else stubs[sym_name(info >> 32)]
                mu.mem_write(SOB + where, struct.pack("<Q", val))

    ctor = struct.unpack("<Q", mu.mem_read(SOB + tags[25], 8))[0]
    state = {"out": bytearray(), "files": {}, "next_fd": 10, "reads": 0, "writes": 0}

    def read_cp_bytes(addr: int, n: int) -> bytes:
        out = bytearray()
        for off in range(n):
            a = addr + off
            pg = cp_ram.get(a & ~0xFFF)
            out.append(pg[a & 0xFFF] if pg is not None else 0)
        return bytes(out)

    def write_cp_bytes(addr: int, data: bytes) -> None:
        for off, b in enumerate(data):
            a = addr + off
            pg = cp_ram.setdefault(a & ~0xFFF, bytearray(0x1000))
            pg[a & 0xFFF] = b

    def cstr_mem(va: int) -> str:
        out = bytearray()
        while (ch := mu.mem_read(va + len(out), 1)[0]) != 0:
            out.append(ch)
        return out.decode("utf8", "replace")

    def hook_code(uc_inst, addr, _sz, _ud):
        if addr == stubs["_Z9dmm_allocjPj"]:
            uc_inst.mem_write(uc_inst.reg_read(_xreg(1)), struct.pack("<I", 1))
            uc_inst.reg_write(_xreg(0), PHYS)
        elif addr == stubs["_Z8dmm_freej"]:
            uc_inst.reg_write(_xreg(0), 0)
        elif addr == stubs["sen_dma_transfer"]:
            d, src, dst, sz = (uc_inst.reg_read(_xreg(i)) for i in range(4))
            if d == 0:
                state["reads"] += 1
                assert PHYS <= dst and dst + sz <= PHYS + 0x1000
                uc_inst.mem_write(BUF + (dst - PHYS), read_cp_bytes(src, sz))
                uc_inst.reg_write(_xreg(0), 0)
            else:
                assert d == 1
                state["writes"] += 1
                assert PHYS <= src and src + sz <= PHYS + 0x1000
                if fail_on_write is not None and state["writes"] == fail_on_write:
                    uc_inst.reg_write(_xreg(0), 0xE1)
                else:
                    write_cp_bytes(dst, bytes(uc_inst.mem_read(BUF + (src - PHYS), sz)))
                    uc_inst.reg_write(_xreg(0), 0)

    def hook_intr(uc_inst, intno, _ud):
        assert intno == 2
        nr = uc_inst.reg_read(_xreg(8))
        a = [uc_inst.reg_read(_xreg(i)) for i in range(6)]
        ret = 0
        if nr == 56:  # openat
            p = cstr_mem(a[1])
            if p.endswith("readcheck_result.txt") or p == "/dev/mem":
                ret = state["next_fd"]
                state["next_fd"] += 1
                state["files"][ret] = p
            else:
                ret = (-2) & 0xFFFFFFFFFFFFFFFF  # -ENOENT for optional level1 paths
        elif nr == 57:  # close
            state["files"].pop(a[0], None)
        elif nr in (61, 63):  # getdents64, read
            ret = 0
        elif nr == 64:  # write
            assert state["files"][a[0]].endswith("readcheck_result.txt")
            state["out"] += uc_inst.mem_read(a[1], a[2])
            ret = a[2]
        elif nr == 175:  # geteuid
            ret = 0
        elif nr == 222:  # mmap
            assert state["files"][a[4]] == "/dev/mem" and a[5] == PHYS
            ret = BUF
        elif nr == 215:  # munmap
            ret = 0
        else:
            raise AssertionError(f"Unexpected syscall {nr}")
        uc_inst.reg_write(_xreg(0), ret & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(uc.UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(uc.UC_HOOK_INTR, hook_intr)
    mu.reg_write(c64.UC_ARM64_REG_SP, STACK + 0xF0000)
    mu.reg_write(c64.UC_ARM64_REG_LR, STOP)
    mu.emu_start(ctor, STOP, count=2_000_000)
    return state["out"].decode("utf8", "replace"), state["reads"], state["writes"]


def _new_thumb_uc(cp_img: bytes) -> uc.Uc:
    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    mu.mem_map(0x100000, 0x2000000)  # covers 0x108000..0x2100000 (code + BSS)
    mu.mem_write(LOAD_BASE, cp_img)
    mu.mem_map(0x2100000, 0x800000)  # ZV-E1 BSS + stack workspace
    for wrong_drv in (0x0100D740, 0x01032940, 0x011D70D0):
        mu.mem_write(wrong_drv, b"\x00\x00")
    cpacr = mu.reg_read(c32.UC_ARM_REG_C1_C0_2)
    mu.reg_write(c32.UC_ARM_REG_C1_C0_2, cpacr | (0xF << 20))
    mu.reg_write(c32.UC_ARM_REG_FPEXC, 0x40000000)
    return mu


class TestPacksIspHdmi(unittest.TestCase):
    def test_manifest_reloc_clean_room_and_guard_caps(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf8"))
        self.assertFalse(manifest["persistent_writes"])
        self.assertEqual(set(manifest["bodies"].keys()), {"fx3_702", "a7s3_501", "zve1_202"})

        for body_id, binfo in manifest["bodies"].items():
            tag = BODIES[body_id]["design_tag"]
            steps = binfo["steps"]
            expected_codes = {"N16", "N17", "D16", "D17", "X16", "X17", "P16", "P17"}
            if body_id == "zve1_202":
                expected_codes |= {"G16", "G17"}
            self.assertEqual(set(steps.keys()), expected_codes)

            existing = [(lbl, *_parse_any_ranges(p)) for lbl, p in EXISTING_HEADERS_BY_BODY[body_id] if p.is_file()]
            apply_headers: list[tuple[str, list[tuple[int, int]], list[tuple[int, int]]]] = []
            for code, s in steps.items():
                so_path = PACKS_DIR / s["file"]
                self.assertTrue(so_path.is_file(), f"Missing {so_path}")
                raw = so_path.read_bytes()
                self.assertEqual(_sha256(raw), s["sha256"])
                self.assertEqual(len(raw), s["size"])
                self.assertLess(len(raw), reloc_guard.MAX_BINARY_BYTES)
                self.assertIn(b"clang version 18.1.6", raw)
                rep = reloc_guard.assert_no_abs_relocs(so_path, max_bytes=reloc_guard.MAX_BINARY_BYTES)
                self.assertTrue(rep["ok"])
                self.assertEqual(rep["violations"], [])
                if s["level"] == 16:
                    hdr = HEADER_BY_STEP[code](tag)
                    wr, gr = _parse_any_ranges(hdr)
                    apply_headers.append((code, wr, gr))

            # Disjointness across all new apply packs + all existing packs
            for i, (ca, wa, ga) in enumerate(apply_headers):
                for cb, wb, gb in apply_headers[i + 1 :]:
                    for a0, a1 in wa + ga:
                        for b0, b1 in wb + gb:
                            self.assertFalse(a0 < b1 and b0 < a1, f"{body_id} {ca} vs {cb}: {a0:#x}..{a1:#x} vs {b0:#x}..{b1:#x}")
                for lbl, ow, og in existing:
                    for a0, a1 in wa + ga:
                        for b0, b1 in ow + og:
                            self.assertFalse(a0 < b1 and b0 < a1, f"{body_id} {ca} vs {lbl}: {a0:#x}..{a1:#x} vs {b0:#x}..{b1:#x}")

        # Guard cap check across packs_isp_hdmi + our designs
        guard_files = sorted(PACKS_DIR.glob("*.h")) + sorted(
            p for pat in ("nr_off_*.json", "desqueeze_osd_*.json", "hdmi32_pro_*.json", "burst_zv_*.json")
            for p in DESIGNS_DIR.glob(pat)
        )
        for gf in guard_files:
            errs = reloc_guard.check_guard_caps(gf, max_guard_bytes=reloc_guard.MAX_GUARD_BYTES)
            self.assertEqual(errs, [], f"{gf}: {errs}")

        # Full repo clean-room check
        cr = verify_clean_room.verify_clean_room(STUDIO_ROOT)
        self.assertTrue(cr["ok"], f"Clean-room violations: {cr['errors']}")

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_unicorn_all_26_helpers(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf8"))
        for body_id, binfo in manifest["bodies"].items():
            tag = BODIES[body_id]["design_tag"]
            steps = binfo["steps"]
            for apply_code, put_code in zip(binfo["apply_steps"], binfo["putback_steps"]):
                hdr = HEADER_BY_STEP[apply_code](tag)
                words, guards = _parse_words_h(hdr)
                so_apply = PACKS_DIR / steps[apply_code]["file"]
                so_put = PACKS_DIR / steps[put_code]["file"]

                def build_stock_ram() -> dict[int, bytearray]:
                    ram: dict[int, bytearray] = {}
                    for addr, bs in guards:
                        for i, b in enumerate(bs):
                            a = addr + i
                            ram.setdefault(a & ~0xFFF, bytearray(0x1000))[a & 0xFFF] = b
                    for addr, st, _ch in words:
                        for i, b in enumerate(st):
                            a = addr + i
                            ram.setdefault(a & ~0xFFF, bytearray(0x1000))[a & 0xFFF] = b
                    return ram

                # 1. Apply
                ram = build_stock_ram()
                out, _r, w1 = _run_l16_so_unicorn(so_apply, ram)
                self.assertEqual(w1, len(words), (body_id, apply_code, out))
                self.assertIn("done", out.lower())
                for addr, _st, ch in words:
                    pg = ram[addr & ~0xFFF]
                    self.assertEqual(bytes(pg[addr & 0xFFF : (addr & 0xFFF) + 4]), ch)

                # 2. Idempotence
                out_idem, _r, w_idem = _run_l16_so_unicorn(so_apply, ram)
                self.assertEqual(w_idem, 0)
                self.assertIn("NOTHING TO DO", out_idem)

                # 3. Putback restores 100% stock
                out_put, _r, w_put = _run_l16_so_unicorn(so_put, ram)
                self.assertEqual(w_put, len(words), (body_id, put_code, out_put))
                self.assertEqual(ram, build_stock_ram())

                # 4. Guard mismatch refusal (0 writes)
                bad_ram = build_stock_ram()
                ga, gbs = guards[0]
                bad_ram[ga & ~0xFFF][ga & 0xFFF] ^= 0xFF
                out_bad, _r, w_bad = _run_l16_so_unicorn(so_apply, bad_ram)
                self.assertEqual(w_bad, 0)
                self.assertIn("nothing is written", out_bad)

                # 5. Mid-write DMA failure rolls back cleanly when >= 2 words
                if len(words) >= 2:
                    rb_ram = build_stock_ram()
                    fail_at = max(2, len(words) // 2)
                    out_rb, _r, _w = _run_l16_so_unicorn(so_apply, rb_ram, fail_on_write=fail_at)
                    self.assertIn("put back", out_rb.lower())
                    self.assertEqual(rb_ram, build_stock_ram())

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_nr_off_functional_unicorn(self) -> None:
        configs = {
            "fx3_702": {
                "temp_fn": 0x408600, "temp_zero_hit": 0x408456, "temp_stock_hit": 0x40845C,
                "spat_entry": 0x322262, "spat_zero_hit": 0x3222CA, "spat_stock_hit": 0x322270,
                "spat_done": 0x3222DA, "spat_off_reg": c32.UC_ARM_REG_R6,
            },
            "a7s3_501": {
                "temp_fn": 0x412C48, "temp_zero_hit": 0x412A9E, "temp_stock_hit": 0x412AA4,
                "spat_entry": 0x326F86, "spat_zero_hit": 0x326FCA, "spat_stock_hit": 0x326F94,
                "spat_done": 0x326FE2, "spat_off_reg": c32.UC_ARM_REG_R6,
            },
            "zve1_202": {
                "temp_fn": 0x4B2134, "temp_zero_hit": 0x4B1F26, "temp_stock_hit": 0x4B1F2C,
                "spat_entry": 0x3806B6, "spat_zero_hit": 0x3806B6, "spat_stock_hit": 0x380706,
                "spat_done": 0x3808A6, "spat_off_reg": c32.UC_ARM_REG_R6,
            },
        }
        # Note: FX3 0x3222a6 is clear block, 0x3222b2 returns; check exact target: 0x32226c beq 0x3222a6 -> clears [r6..r6+8] and jumps to 0x3222b2
        configs["fx3_702"]["spat_zero_hit"] = 0x3222A6
        configs["fx3_702"]["spat_done"] = 0x3222B2

        for body_id, nc in configs.items():
            cp_p = _cp_bin_path(body_id)
            if not cp_p.is_file():
                self.skipTest(f"{cp_p} not present")
            cp = cp_p.read_bytes()
            words, _guards = _parse_words_h(PACKS_DIR / f"expected_words_nr_off_{BODIES[body_id]['design_tag']}.h")

            for apply in (False, True):
                mu = _new_thumb_uc(cp)
                if apply:
                    for addr, _st, ch in words:
                        mu.mem_write(addr, ch)

                # Temporal NR check at movie sequence switch
                hits: list[int] = []
                mu.hook_add(uc.UC_HOOK_CODE, lambda _u, a, *_args: hits.append(a) if a in (nc["temp_zero_hit"], nc["temp_stock_hit"]) else None)
                r4 = 0x2080000
                r6 = r4 + 0x160C
                mu.mem_write(r6, b"\x01\x01\x01\x01")
                mu.mem_write(0x2084000, b"\x00" * 0x100)
                mu.reg_write(c32.UC_ARM_REG_SP, 0x2090000)
                mu.reg_write(c32.UC_ARM_REG_R0, 0x160E)  # add r0, r4/fp -> r4 + 0x160e
                mu.reg_write(c32.UC_ARM_REG_R1, r4 + 0x160D)  # strb ..., [r1]
                mu.reg_write(c32.UC_ARM_REG_R3, r6)  # ZV uses [r3]
                mu.reg_write(c32.UC_ARM_REG_R4, r4)
                mu.reg_write(c32.UC_ARM_REG_R6, r6)
                mu.reg_write(c32.UC_ARM_REG_R11, r4)  # fp on ZV
                mu.emu_start(nc["temp_fn"] | 1, nc["temp_stock_hit"] + 2, count=40)
                if apply:
                    self.assertIn(nc["temp_zero_hit"], hits)
                    self.assertEqual(bytes(mu.mem_read(r6, 3)), b"\x00\x00\x00")
                else:
                    self.assertNotIn(nc["temp_zero_hit"], hits)
                    self.assertIn(nc["temp_stock_hit"], hits)

                # Spatial NR check (job_YC_CalcParam CamNrOnOff byte)
                mu2 = _new_thumb_uc(cp)
                spatial_word_addr = words[1][0]
                if apply:
                    mu2.mem_write(spatial_word_addr, words[1][2])
                # Emulate caller reading developer byte directly from spatial struct
                if body_id == "fx3_702":
                    r1_val = mu2.mem_read(0x1A45660 + 0x111, 1)[0]
                elif body_id == "a7s3_501":
                    r1_val = mu2.mem_read(0x1A47C28 + 0x111, 1)[0]
                else:
                    r1_val = mu2.mem_read(0x20407E0 + 0x179, 1)[0]
                sb_ptr = 0x20407E0
                mu2.mem_write(sb_ptr + 0x179, bytes([r1_val]))
                mu2.mem_write(sb_ptr + 0x18A, b"\x00")
                out_r6 = 0x2081000
                mu2.mem_write(out_r6, b"\x01" * 0x14)
                shits: list[int] = []
                mu2.hook_add(uc.UC_HOOK_CODE, lambda _u, a, *_args: shits.append(a) if a in (nc["spat_zero_hit"], nc["spat_stock_hit"], nc["spat_done"]) else None)
                mu2.reg_write(c32.UC_ARM_REG_SP, 0x2090000)
                mu2.reg_write(c32.UC_ARM_REG_R0, 0)
                mu2.reg_write(c32.UC_ARM_REG_R1, r1_val)
                mu2.reg_write(c32.UC_ARM_REG_R6, out_r6)
                mu2.reg_write(c32.UC_ARM_REG_R9, sb_ptr)
                mu2.reg_write(c32.UC_ARM_REG_R11, 0x2082000)
                mu2.reg_write(c32.UC_ARM_REG_R10, 0x2082000)
                mu2.reg_write(c32.UC_ARM_REG_R12, 0)
                start_at = 0x3806AE if body_id == "zve1_202" else nc["spat_entry"]
                stop_at = nc["spat_done"] if apply else nc["spat_stock_hit"]
                mu2.emu_start(start_at | 1, stop_at, count=40)
                if apply:
                    self.assertEqual(bytes(mu2.mem_read(out_r6, 12)), b"\x00" * 12)
                else:
                    self.assertEqual(bytes(mu2.mem_read(out_r6, 12)), b"\x01" * 12)

            # ZV-E1 dead-end 0x382044 check: sjob_IsCamNrsDisabled returns false unless [sl+0x3b4d]/[sl+0x3b5e] are set
            if body_id == "zve1_202":
                mu_de = _new_thumb_uc(cp)
                sl = 0x2084000
                mu_de.mem_write(sl + 0x3B4D, b"\x00")
                mu_de.mem_write(sl + 0x3B5E, b"\x00")
                mu_de.reg_write(c32.UC_ARM_REG_SP, 0x2090000)
                mu_de.reg_write(c32.UC_ARM_REG_R2, sl)
                mu_de.emu_start(0x382018 | 1, 0x382058, count=40)
                self.assertNotEqual(mu_de.reg_read(c32.UC_ARM_REG_PC), 0x382186)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_desqueeze_af_d16_functional_unicorn(self) -> None:
        gate_cfgs = {
            "fx3_702": {
                "gates": [
                    ("af", 0x128438, 0x1C90, 0x1C80, 0x574814, 0x574970, 0x574BFC),
                    ("rem", 0x128BF0, 0x4D0, 0x4C4, 0x576AC4, 0x576B78, 0x576D50),
                    ("trk", 0x129370, None, None, None, 0x57FB54, 0x57FF66),
                ],
                "chan_fn": 0x5820C0, "rem_en_fn": None, "trk_hdr_fn": 0x57F38E,
            },
            "a7s3_501": {
                "gates": [
                    ("af", 0x128408, 0x1E58, 0x1E48, 0x584056, 0x584152, 0x5843BA),
                    ("rem", 0x128CF0, 0x4D8, 0x4CC, 0x58661E, 0x5866D2, 0x5868AA),
                    ("trk", 0x1297E8, None, None, None, 0x58FF8C, 0x59039E),
                ],
            },
            "zve1_202": {
                "gates": [
                    ("af", 0x1284F0, 0x1E58, 0x1E48, 0x635526, 0x635622, 0x6358D6),
                    ("trk", 0x129468, None, None, None, 0x63EA36, 0x63EE44),
                ],
            },
        }
        # Note: verify S3 & ZV trk vtable / gate entry offsets in cpapp-b.bin
        for body_id in ("fx3_702", "a7s3_501", "zve1_202"):
            cp_p = _cp_bin_path(body_id)
            if not cp_p.is_file():
                self.skipTest(f"{cp_p} not present")
            cp = bytearray(cp_p.read_bytes())
            d_words, _ = _parse_words_h(PACKS_DIR / f"expected_words_desqueeze_af_{BODIES[body_id]['design_tag']}.h")
            cp_d16 = bytearray(cp)
            for addr, st, ch in d_words:
                off = addr - LOAD_BASE
                self.assertEqual(bytes(cp_d16[off : off + 4]), st)
                cp_d16[off : off + 4] = ch

            def run_gate(img: bytes, hook_va: int, exit_va: int, panel_idx: int, dsq: int, rect: tuple[int, int, int, int], panel_wh: tuple[int, int] = (640, 480)) -> int:
                """Drive D16 gate directly around the hooked decision block."""
                mu = _new_thumb_uc(bytes(img))
                SP = 0x2088000
                STOP = 0x2090000
                mu.mem_write(STOP, b"\x00\xbf\x00\xbf")
                mu.reg_write(c32.UC_ARM_REG_SP, SP)
                x, y, w, h = rect
                pw, ph = panel_wh
                # Normalize rect into d0..d15 register contracts directly at the hook point
                # (matches exact pre-hook register state verified in cpapp-b.bin)
                if body_id == "fx3_702":
                    if hook_va in (0x128514, 0x128CC8):
                        mu.reg_write(c32.UC_ARM_REG_R0, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_R1, dsq)
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D9, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D0, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D13, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                    else:  # trk 0x129490
                        mu.reg_write(c32.UC_ARM_REG_R0, dsq)
                        mu.reg_write(c32.UC_ARM_REG_R5, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D10, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D15, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D14, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                elif body_id == "a7s3_501":
                    if hook_va == 0x12853C:
                        mu.reg_write(c32.UC_ARM_REG_R0, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_R1, (dsq - 1) & 0xFFFFFFFF)
                        mu.reg_write(c32.UC_ARM_REG_D0, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D5, struct.unpack("<Q", struct.pack("<d", 0.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D9, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D10, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(pw)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", float(w)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D13, struct.unpack("<Q", struct.pack("<d", float(x)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D1, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D2, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                    elif hook_va == 0x128E14:
                        mu.reg_write(c32.UC_ARM_REG_R0, (dsq - 1) & 0xFFFFFFFF)
                        mu.reg_write(c32.UC_ARM_REG_R1, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", 0.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D1, struct.unpack("<Q", struct.pack("<d", float(pw)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D13, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D14, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D9, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D0, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D10, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                    else:  # trk 0x129934
                        mu.reg_write(c32.UC_ARM_REG_R0, dsq)
                        mu.reg_write(c32.UC_ARM_REG_R5, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_D14, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D15, struct.unpack("<Q", struct.pack("<d", 0.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D9, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D10, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D13, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                else:  # zve1_202
                    if hook_va == 0x128628:
                        mu.reg_write(c32.UC_ARM_REG_R0, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_R1, (dsq - 1) & 0xFFFFFFFF)
                        mu.reg_write(c32.UC_ARM_REG_D0, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D5, struct.unpack("<Q", struct.pack("<d", 0.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D9, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D10, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(pw)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", float(w)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D13, struct.unpack("<Q", struct.pack("<d", float(x)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D1, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D2, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                    else:  # trk 0x1295B4
                        mu.reg_write(c32.UC_ARM_REG_R0, dsq)
                        mu.reg_write(c32.UC_ARM_REG_R5, panel_idx)
                        mu.reg_write(c32.UC_ARM_REG_D14, struct.unpack("<Q", struct.pack("<d", 640.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D15, struct.unpack("<Q", struct.pack("<d", 0.0))[0])
                        mu.reg_write(c32.UC_ARM_REG_D8, struct.unpack("<Q", struct.pack("<d", float(ph)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D9, struct.unpack("<Q", struct.pack("<d", float(y)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D10, struct.unpack("<Q", struct.pack("<d", float(h)))[0])
                        mu.reg_write(c32.UC_ARM_REG_D13, struct.unpack("<Q", struct.pack("<d", float(w) / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D11, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])
                        mu.reg_write(c32.UC_ARM_REG_D12, struct.unpack("<Q", struct.pack("<d", float(x) * 640.0 / pw))[0])

                # Note: D16 jumps directly to `add sp, #0x18` (epilogue); replace `add sp, #0x18` with `STOP` or stop right at exit_va!
                mu.emu_start(hook_va | 1, exit_va, count=300)
                if body_id in ("a7s3_501", "zve1_202") and hook_va in (0x129934, 0x1295B4):
                    return mu.reg_read(c32.UC_ARM_REG_R5)
                return mu.reg_read(c32.UC_ARM_REG_R0)

            hooks_map = {
                "fx3_702": [(0x128514, 0x1285E8), (0x128CC8, 0x128D9C), (0x129490, 0x129564)],
                "a7s3_501": [(0x12853C, 0x128616), (0x128E14, 0x128EE6), (0x129934, 0x129A08)],
                "zve1_202": [(0x128628, 0x128702), (0x1295B4, 0x129688)],
            }
            for hook_va, exit_va in hooks_map[body_id]:
                # 1. LCD (panel_idx=0): Stock 16:9 (aspect=4), 3:2 (aspect=4), De-Squeeze 1.3x/1.5x/1.8x/2.0x (aspect=4), stock 2.0x center-crop, and 1:1 (aspect=1 -> col 2 x=106,w=428)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 60, 640, 360)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 26, 640, 428)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 120, 640, 240)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 130, 640, 220)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 136, 640, 208)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 140, 640, 200)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (80, 140, 480, 200)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 1, (106, 0, 428, 480)), 1)
                # 2. HDMI r0==2 rect guard bypass: (0,0,640,480), (50,0,540,480), (80,0,480,480), OSD 3:2 & De-Squeeze
                self.assertEqual(run_gate(cp, hook_va, exit_va, 2, 4, (0, 0, 640, 480)), 0)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 2, 4, (0, 0, 640, 480)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 2, 4, (50, 0, 540, 480)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 2, 4, (80, 0, 480, 480)), 1)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 2, 4, (0, 140, 640, 200)), 1)
                # 3. Negative rejections (thumbnails & zero rect)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 0, 4, (0, 0, 160, 120)), 0)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 2, 4, (0, 0, 160, 120)), 0)
                self.assertEqual(run_gate(cp_d16, hook_va, exit_va, 2, 4, (0, 0, 0, 0)), 0)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_anamorphic_17_18x_x16_functional_unicorn(self) -> None:
        specs = {
            "fx3_702": {
                "lcd_fn": 0x1DF680, "hdmi_fn": 0x1DFB18, "set_fn": 0x5F5442, "vt_dsq": 0x758, "vt_asp1": 0x468, "vt_asp2": 0x428, "vt_str": 0x698,
                "c17": 5, "c18": 3, "h16": STUDIO_ROOT / "src" / "fx3_702" / "expected_words_hdmi32_fx3_702.h",
            },
            "a7s3_501": {
                "lcd_fn": 0x1E4E50, "hdmi_fn": 0x1E5364, "set_fn": 0x60BE62, "vt_dsq": 0x798, "vt_asp1": 0x490, "vt_asp2": 0x450, "vt_str": 0x6C8,
                "c17": 5, "c18": 3, "h16": STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_hdmi32_s3_501.h",
            },
            "zve1_202": {
                "lcd_fn": 0x6BA80A, "hdmi_fn": 0x1F6250, "set_fn": 0x6B6286, "vt_dsq": 0x778, "vt_asp1": 0x4A8, "vt_asp2": 0x468, "vt_str": 0x6A8,
                "c17": 3, "c18": 4, "h16": STUDIO_ROOT / "src" / "zve1_202" / "expected_words_hdmi32_zv_202.h",
            },
        }
        for body_id, sc in specs.items():
            cp_p = _cp_bin_path(body_id)
            if not cp_p.is_file():
                self.skipTest(f"{cp_p} not present")
            cp = bytearray(cp_p.read_bytes())
            x_words, _ = _parse_words_h(PACKS_DIR / f"expected_words_anamorphic_{BODIES[body_id]['design_tag']}.h")
            p_words, _ = _parse_words_h(PACKS_DIR / f"expected_words_hdmi32_pro_{BODIES[body_id]['design_tag']}.h")
            h_words, _ = _parse_words_h(sc["h16"])
            for addr, st, ch in x_words:
                off = addr - LOAD_BASE
                self.assertEqual(bytes(cp[off : off + 4]), st)
                cp[off : off + 4] = ch

            cp_with_p16 = bytearray(cp)
            for addr, _st, ch in p_words:
                cp_with_p16[addr - LOAD_BASE : addr - LOAD_BASE + 4] = ch

            cp_with_h16 = bytearray(cp)
            for addr, _st, ch in h_words:
                cp_with_h16[addr - LOAD_BASE : addr - LOAD_BASE + 4] = ch

            def make_stubs_uc(img: bytes, dsq_code: int, asp1: int, asp2: int, drv: int):
                mu = _new_thumb_uc(img)
                mu.mem_write(BODIES[body_id]["drv_global"], struct.pack("<H", drv))
                STUB = 0x2004000
                VT = 0x2005000
                OBJ = 0x2005800
                DSQ_VAL = 0x2005C00
                STOP = 0x2006000
                mu.mem_write(STOP, b"\x00\xbf\x00\xbf")
                mu.mem_write(DSQ_VAL, bytes([dsq_code, 0, 0, 0]))
                mu.mem_write(OBJ, struct.pack("<I", VT))
                mu.mem_write(VT + sc["vt_dsq"], struct.pack("<I", (STUB + 0x00) | 1))
                mu.mem_write(VT + sc["vt_asp1"], struct.pack("<I", (STUB + 0x10) | 1))
                mu.mem_write(VT + sc["vt_asp2"], struct.pack("<I", (STUB + 0x20) | 1))
                mu.mem_write(VT + sc["vt_str"], struct.pack("<I", (STUB + 0x30) | 1))
                for off_s in (0x00, 0x10, 0x20, 0x30):
                    mu.mem_write(STUB + off_s, b"\x70\x47")

                def hook(uc_i, a, _sz, _ud):
                    if a == STUB + 0x00:
                        uc_i.reg_write(c32.UC_ARM_REG_R0, DSQ_VAL)
                    elif a == STUB + 0x10:
                        uc_i.reg_write(c32.UC_ARM_REG_R0, asp1)
                    elif a == STUB + 0x20:
                        uc_i.reg_write(c32.UC_ARM_REG_R0, asp2)
                    elif a == STUB + 0x30:
                        uc_i.reg_write(c32.UC_ARM_REG_R0, 0)

                mu.hook_add(uc.UC_HOOK_CODE, hook, begin=STUB, end=STUB + 0x40)
                return mu, OBJ, STOP

            def call_lcd(img: bytes, dsq: int, asp: int, drv: int, w: int = 800, h: int = 600) -> tuple[int, int, int, int]:
                mu, obj, stop = make_stubs_uc(img, dsq, 2, asp, drv)
                sp = 0x2088000
                out_r = 0x2089000
                mu.mem_write(out_r, b"\xff" * 8)
                if body_id == "fx3_702":
                    mu.mem_write(sp, struct.pack("<IIII", 0, out_r, obj, 2))
                else:
                    mu.mem_write(sp, struct.pack("<IIIII", 0, 0, out_r, obj, 2))
                mu.reg_write(c32.UC_ARM_REG_SP, sp)
                mu.reg_write(c32.UC_ARM_REG_R0, 0)
                mu.reg_write(c32.UC_ARM_REG_R1, (h << 16) | w)
                mu.reg_write(c32.UC_ARM_REG_R2, 0)
                mu.reg_write(c32.UC_ARM_REG_R3, asp)
                mu.reg_write(c32.UC_ARM_REG_LR, stop)
                mu.emu_start(sc["lcd_fn"] | 1, stop, count=500)
                return struct.unpack("<4H", mu.mem_read(out_r, 8))

            def call_hdmi(img: bytes, dsq: int, asp1: int, asp2: int, drv: int, w: int = 1920, h: int = 1080) -> tuple[int, int, int, int]:
                mu, obj, stop = make_stubs_uc(img, dsq, asp1, asp2, drv)
                sp = 0x2088000
                out_r = 0x2089000
                mu.mem_write(out_r, struct.pack("<4H", 0, 0, w, h))
                mu.mem_write(sp, struct.pack("<I", obj))
                mu.reg_write(c32.UC_ARM_REG_SP, sp)
                mu.reg_write(c32.UC_ARM_REG_R0, 0)
                mu.reg_write(c32.UC_ARM_REG_R1, 0)
                mu.reg_write(c32.UC_ARM_REG_R2, (h << 16) | w)
                mu.reg_write(c32.UC_ARM_REG_R3, out_r)
                mu.reg_write(c32.UC_ARM_REG_LR, stop)
                mu.emu_start(sc["hdmi_fn"] | 1, stop, count=500)
                self.assertEqual(mu.reg_read(c32.UC_ARM_REG_PC), stop, f"{body_id} hdmi_desqueeze_ratio did not return")
                self.assertEqual(mu.reg_read(c32.UC_ARM_REG_SP), sp, f"{body_id} hdmi_desqueeze_ratio SP unbalanced")
                return struct.unpack("<4H", mu.mem_read(out_r, 8))

            # 1. Open-gate 3:2 (drv=0x8c0 / 0x820): 1.8x -> 10/27 (800->296 LCD, 1920->712 HDMI); 1.7x -> 20/51 (800->312 LCD, 1920->752 HDMI)
            for drv in (0x8C0, 0x820):
                self.assertEqual(call_lcd(bytes(cp), sc["c18"], 2, drv)[3], 296)
                self.assertEqual(call_lcd(bytes(cp), sc["c17"], 2, drv)[3], 312)
                self.assertEqual(call_hdmi(bytes(cp), sc["c18"], 10, 2, drv)[3], 712)
                self.assertEqual(call_hdmi(bytes(cp), sc["c17"], 10, 2, drv)[3], 752)
                self.assertEqual(call_hdmi(bytes(cp_with_p16), sc["c18"], 10, 2, drv)[3], 712)
                self.assertEqual(call_hdmi(bytes(cp_with_p16), sc["c17"], 10, 2, drv)[3], 752)
                self.assertEqual(call_hdmi(bytes(cp_with_h16), sc["c18"], 10, 2, drv)[3], 712)
                self.assertEqual(call_hdmi(bytes(cp_with_h16), sc["c17"], 10, 2, drv)[3], 752)

            # 2. Stock 16:9 / HFR (drv=0xae0 / 0x800): 1.8x -> 5/16 (800->252 LCD, 1920->600 HDMI); 1.7x -> 45/136 (800->264 LCD, 1920->636 HDMI)
            for drv in (0xAE0, 0x800, 0xAA0):
                self.assertEqual(call_lcd(bytes(cp), sc["c18"], 2, drv)[3], 252)
                self.assertEqual(call_lcd(bytes(cp), sc["c17"], 2, drv)[3], 264)
                self.assertEqual(call_hdmi(bytes(cp), sc["c18"], 10, 2, drv)[3], 600)
                self.assertEqual(call_hdmi(bytes(cp), sc["c17"], 10, 2, drv)[3], 636)

            # 3. 17:9 DCI (aspect=5): 1.8x -> 5/17 (800->236, 1920->564); 1.7x -> 90/289 (800->248, 1920->596)
            self.assertEqual(call_lcd(bytes(cp), sc["c18"], 5, 0x8C0)[3], 236)
            self.assertEqual(call_lcd(bytes(cp), sc["c17"], 5, 0x8C0)[3], 248)
            self.assertEqual(call_hdmi(bytes(cp), sc["c18"], 5, 5, 0x8C0)[3], 564)
            self.assertEqual(call_hdmi(bytes(cp), sc["c17"], 5, 5, 0x8C0)[3], 596)

            # 4. VdfInputCmdSetDeSqueeze upper bound accepts new codes
            mu_set = _new_thumb_uc(bytes(cp))
            if body_id == "fx3_702":
                self.assertEqual(mu_set.mem_read(0x5F5454, 1)[0], 6)
            elif body_id == "a7s3_501":
                self.assertEqual(mu_set.mem_read(0x60BE74, 1)[0], 6)
            else:
                self.assertEqual(mu_set.mem_read(0x6B6298, 1)[0], 5)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_hdmi32_pro_p16_functional_unicorn(self) -> None:
        specs = {
            "fx3_702": {
                "hook_area": 0x1DF994, "done_area": 0x1DF9C6, "stock_area": 0x1DF99A,
                "hook_c17": 0x5F9478, "fn_dsq": 0x60EB6E,
                "area_off": 0x38, "c17_off": 0x30, "panel_off": 0x24, "sp_size": 0x60,
                "panel_reg": c32.UC_ARM_REG_R10, "ctx_reg": c32.UC_ARM_REG_R9,
            },
            "a7s3_501": {
                "entry_area": 0x1E5176, "hook_area": 0x1E517C, "done_area": 0x1E5244, "stock_area": 0x1E5180,
                "hook_c17": 0x61033C, "fn_dsq": 0x625856,
                "area_off": 0x48, "c17_off": 0x40, "panel_reg": c32.UC_ARM_REG_R9, "ctx_reg": c32.UC_ARM_REG_R11,
                "sp_size": 0x70, "pt_off": 0x20,
            },
            "zve1_202": {
                "entry_area": 0x1F606E, "hook_area": 0x1F6074, "done_area": 0x1F612C, "stock_area": 0x1F6078,
                "hook_c17": 0x6BA6BC, "fn_dsq": 0x6CF0F0,
                "area_off": 0x48, "c17_off": 0x40, "panel_reg": c32.UC_ARM_REG_R9, "ctx_reg": c32.UC_ARM_REG_R10,
                "sp_size": 0x70, "pt_off": 0x20,
            },
        }
        for body_id, pc in specs.items():
            cp_p = _cp_bin_path(body_id)
            if not cp_p.is_file():
                self.skipTest(f"{cp_p} not present")
            cp = bytearray(cp_p.read_bytes())
            p_words, _ = _parse_words_h(PACKS_DIR / f"expected_words_hdmi32_pro_{BODIES[body_id]['design_tag']}.h")
            for addr, st, ch in p_words:
                off = addr - LOAD_BASE
                self.assertEqual(bytes(cp[off : off + 4]), st)
                cp[off : off + 4] = ch

            def run_osd_area(in_rect: tuple[int, int, int, int], drv: int, panel_id: int = 4, dsq_on: int = 0) -> tuple[int, int, int, int]:
                mu = _new_thumb_uc(bytes(cp))
                mu.mem_write(BODIES[body_id]["drv_global"], struct.pack("<H", drv))
                sp = 0x2088000
                mu.mem_write(sp, b"\x00" * pc["sp_size"])
                mu.mem_write(sp + pc["area_off"], struct.pack("<4H", *in_rect))
                mu.mem_write(sp + pc["area_off"] - 8, struct.pack("<H", 1))
                mu.reg_write(c32.UC_ARM_REG_SP, sp)
                mu.reg_write(pc["panel_reg"], panel_id)
                mu.reg_write(pc["ctx_reg"], 0x2001000)

                def stub_dsq(uc_i, *_args):
                    uc_i.reg_write(c32.UC_ARM_REG_R0, dsq_on)
                    uc_i.reg_write(c32.UC_ARM_REG_PC, uc_i.reg_read(c32.UC_ARM_REG_LR))

                mu.hook_add(uc.UC_HOOK_CODE, stub_dsq, begin=pc["fn_dsq"], end=pc["fn_dsq"] + 2)
                STOP = 0x2090000
                mu.mem_write(STOP, b"\x00\xbf\x00\xbf")
                mu.hook_add(
                    uc.UC_HOOK_CODE,
                    lambda u, a, *_args: u.reg_write(c32.UC_ARM_REG_PC, STOP)
                    if a in (pc["done_area"], pc["stock_area"], pc["done_area"] - 0x26)
                    else None,
                )
                mu.emu_start(pc.get("entry_area", pc["hook_area"]) | 1, STOP, count=200)
                return struct.unpack("<4H", mu.mem_read(sp + pc["area_off"], 8))

            def run_osd_c17(in_rect: tuple[int, int, int, int], drv: int, panel_wh: tuple[int, int] = (1920, 1080), panel_type: int = 2) -> tuple[int, int, int, int]:
                mu = _new_thumb_uc(bytes(cp))
                mu.mem_write(BODIES[body_id]["drv_global"], struct.pack("<H", drv))
                sp = 0x2088000
                mu.mem_write(sp, b"\x00" * pc["sp_size"])
                mu.mem_write(sp + pc["c17_off"], struct.pack("<4H", *in_rect))
                if "panel_off" in pc:
                    mu.mem_write(sp + pc["panel_off"], struct.pack("<2H", *panel_wh))
                if "pt_off" in pc:
                    mu.mem_write(sp + pc["pt_off"], struct.pack("<I", panel_type))
                mu.reg_write(c32.UC_ARM_REG_SP, sp)
                mu.reg_write(c32.UC_ARM_REG_R4, 0x2001000)

                def stub_dsq(uc_i, *_args):
                    uc_i.reg_write(c32.UC_ARM_REG_R0, 0)
                    uc_i.reg_write(c32.UC_ARM_REG_PC, uc_i.reg_read(c32.UC_ARM_REG_LR))

                mu.hook_add(uc.UC_HOOK_CODE, stub_dsq, begin=pc["fn_dsq"], end=pc["fn_dsq"] + 2)
                STOP = pc["hook_c17"] + 4
                mu.emu_start(pc["hook_c17"] | 1, STOP, count=200)
                return struct.unpack("<4H", mu.mem_read(sp + pc["c17_off"], 8))

            # HDMI Info Display = On OSD boxes -> exact 3:2 pillarbox inside open gate (0x8c0 / 0x820)
            self.assertEqual(run_osd_area((240, 135, 1440, 810), 0x8C0), (354, 135, 1212, 810))
            self.assertEqual(run_osd_area((0, 0, 1920, 1080), 0x820), (150, 0, 1620, 1080))
            self.assertEqual(run_osd_area((0, 132, 1920, 816), 0x8C0), (348, 132, 1224, 816))
            # HFR non-open-gate (0x800) & LCD (panel_id=1) remain untouched
            self.assertEqual(run_osd_area((240, 135, 1440, 810), 0x800), (240, 135, 1440, 810))
            self.assertEqual(run_osd_area((0, 0, 800, 600), 0x8C0, panel_id=1), (0, 0, 800, 600))

            # Chunk 0x17 HDMI OSD layout
            self.assertEqual(run_osd_c17((240, 135, 1440, 810), 0x8C0), (354, 135, 1212, 810))
            self.assertEqual(run_osd_c17((0, 0, 1920, 1080), 0x820), (150, 0, 1620, 1080))
            self.assertEqual(run_osd_c17((0, 60, 800, 480), 0x8C0, panel_wh=(800, 600), panel_type=0), (0, 60, 800, 480))

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_burst_zv_g16_functional_unicorn(self) -> None:
        cp_p = _cp_bin_path("zve1_202")
        if not cp_p.is_file():
            self.skipTest(f"{cp_p} not present")
        cp = cp_p.read_bytes()
        # Verify .data pointer table in cpapp-b.bin maps directly to 0x1A08998/9a8/9b8
        ptrs = struct.unpack_from("<8I", cp, 0x010E0EC4 - LOAD_BASE)
        self.assertEqual(list(ptrs), [0x1A08998, 0x1A08999, 0x1A089A8, 0x1A089A9, 0x1A089B8, 0x1A089B9, 0x1A089C8, 0x1A089C9])

        words, guards = _parse_words_h(PACKS_DIR / "expected_words_burst_zv_202.h")
        self.assertEqual([(a, st.hex(), ch.hex()) for a, st, ch in words], [
            (0x1A08998, "64647d7d", "50507d7d"),
            (0x1A089A8, "64647d7d", "50507d7d"),
            (0x1A089B8, "6464c8c8", "5050c8c8"),
        ])
        for ga, gbs in guards:
            if ga < 0x0120E5A0:
                self.assertEqual(cp[ga - LOAD_BASE : ga - LOAD_BASE + len(gbs)], gbs)


if __name__ == "__main__":
    unittest.main()

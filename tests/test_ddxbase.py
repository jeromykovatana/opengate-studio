#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verification suite for ddxbase (open-gate dead/hot-pixel BASE 0x8000 redirect).

Credits: Maximapple (jeromykovatana/opengate-studio#10, GPL-3.0-or-later).

Covers:
  1. Design JSON integrity, <= 16 B guard caps, C header parity, SHA-256 manifest pins,
     ELF64 clean-room symbol & zero-ABS-reloc checks across all 5 bodies (20 .so helpers).
  2. Strict zero overlap against all existing cpapp-b.bin packs/headers/designs per body.
  3. CLI pack-plan ordering (`U16 -> W16` apply, `W17 -> U17` putback) & mock workflows.
  4. Unicorn AArch64 emulation of all 20 compiled .so helpers (`U16, W16, W17, U17` x 5 bodies):
     apply, idempotence, reverse putback, guard/site flip refusals, and readback-failure rollback.
  5. Unicorn ARM32 Thumb-2 emulation on real local cpapp-b.bin images (`zve1_202`, `fx3_702`,
     `a7s3_501`, `fx30_601`), patched directly by the compiled AArch64 U16+W16 ELFs:
     stock fast-DMA untouched, unpatched open-gate bug reproduction, cave-only unreachable,
     patched open-gate exact BASE (0x8000) redirect across modes/heights/L+R/flips,
     factory-only BASE, missing-BASE fallback, still/crop pass-through, DDX disabled,
     and W17+U17 bit-exact restore.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
import tempfile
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

try:
    import capstone as cs
    HAS_CAPSTONE = True
except ImportError:  # pragma: no cover
    cs = None  # type: ignore[assignment]
    HAS_CAPSTONE = False

TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
DESIGNS_DIR = STUDIO_ROOT / "designs"
DDX_SRC_DIR = STUDIO_ROOT / "src" / "ddxbase"
KITS_DIR = STUDIO_ROOT / "kits"

for _p in (STUDIO_ROOT / "cli", STUDIO_ROOT / "src" / "common", STUDIO_ROOT / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import reloc_guard  # noqa: E402
import studio_cli  # noqa: E402
import studio_step_run as ssr  # noqa: E402
import verify_clean_room  # noqa: E402

LOAD_BASE = 0x108000

BODY_SPECS: dict[str, dict[str, Any]] = {
    "zve1_202": {
        "tag": "zv_202",
        "prefix": "zv",
        "fw_dir": "zve1",
        "hw_verified": True,
        "y_off_2848_fix": True,
        "cave_words": 44,
        "skip_rect_call": (0x8C1BA6, 0x8C1BAA),
        "slices": {1: (0, 2408), 2: (1672, 2592)},
        "stock_y": 220,
        "og_y_list": [0],
        "extra_modes": [(0xE011, (0, 0, 2152, 2848))],
        "stubs": {
            0x5DE38C: "twai_flg",
            0x5DD694: "set_flg",
            0x5DDB24: "clr_flg",
            0x522300: "tail_set_flg",
            0x778264: "dma_stop",
            0x35BD34: "log_start",
            0x7784BE: "set_hw_origin",
            0x8C0636: "log_fast",
            0x267494: "fast_dma330",
            0x8C0718: "log_mismatch",
            0x778476: "commit_sram",
            0x8C0740: "log_done",
            0x7784A4: "hw_enable",
            0xB268AC: "printf",
        },
        "factory_pixels": [
            (400, 60), (3200, 80),
            (1000, 1408), (2000, 1408), (3000, 1408),
            (500, 2760), (3500, 2760),
        ],
        "user_pixels": [
            (800, 120), (1200, 1600), (2800, 1600), (2900, 2780),
        ],
    },
    "fx3_702": {
        "tag": "fx3_702",
        "prefix": "fx3",
        "fw_dir": "fx3",
        "hw_verified": False,
        "y_off_2848_fix": True,
        "cave_words": 44,
        "skip_rect_call": (0x796548, 0x79654C),
        "slices": {1: (0, 2408), 2: (1672, 2592)},
        "stock_y": 220,
        "og_y_list": [0],
        "extra_modes": [(0xE011, (0, 0, 2152, 2848)), (0x07E0, (49, 340, 2000, 1600))],
        "stubs": {
            0x524324: "twai_flg",
            0x52362C: "set_flg",
            0x523ABC: "clr_flg",
            0x521F40: "tail_set_flg",
            0x6B6E9A: "dma_stop",
            0x2FF2CC: "log_start",
            0x6B70F4: "set_hw_origin",
            0x7950D8: "log_fast",
            0x24CC04: "fast_dma330",
            0x7951BA: "log_mismatch",
            0x6B70AC: "commit_sram",
            0x7951E2: "log_done",
            0x6B70DA: "hw_enable",
            0x9E6684: "printf",
        },
        "factory_pixels": [
            (400, 60), (3200, 80),
            (1000, 1408), (2000, 1408), (3000, 1408),
            (500, 2760), (3500, 2760),
        ],
        "user_pixels": [
            (800, 120), (1200, 1600), (2800, 1600), (2900, 2780),
        ],
    },
    "a7s3_501": {
        "tag": "s3_501",
        "prefix": "s3",
        "fw_dir": "a7siii",
        "hw_verified": False,
        "y_off_2848_fix": True,
        "cave_words": 44,
        "skip_rect_call": (0x7ABE22, 0x7ABE26),
        "slices": {1: (0, 2408), 2: (1672, 2592)},
        "stock_y": 220,
        "og_y_list": [0],
        "extra_modes": [(0xE011, (0, 0, 2152, 2848)), (0x07E0, (49, 340, 2000, 1600))],
        "stubs": {
            0x531C98: "twai_flg",
            0x530FA0: "set_flg",
            0x531430: "clr_flg",
            0x5220F8: "tail_set_flg",
            0x6CC212: "dma_stop",
            0x303FF0: "log_start",
            0x6CC46C: "set_hw_origin",
            0x7AA9B2: "log_fast",
            0x251874: "fast_dma330",
            0x7AAA94: "log_mismatch",
            0x6CC424: "commit_sram",
            0x7AAABC: "log_done",
            0x6CC452: "hw_enable",
            0x9FAA12: "printf",
        },
        "factory_pixels": [
            (400, 60), (3200, 80),
            (1000, 1408), (2000, 1408), (3000, 1408),
            (500, 2760), (3500, 2760),
        ],
        "user_pixels": [
            (800, 120), (1200, 1600), (2800, 1600), (2900, 2780),
        ],
    },
    "a7iv_602": {
        "tag": "a7iv_602",
        "prefix": "a7iv",
        "fw_dir": "a7iv",
        "hw_verified": False,
        "cave_words": 39,
    },
    "fx30_601": {
        "tag": "fx30_601",
        "prefix": "fx30",
        "fw_dir": "fx30",
        "hw_verified": True,
        "cave_words": 133,
        "commit_words": 2,
        "commit_guards": 4,
        "skip_rect_call": (0x825BA2, 0x825BA6),
        "slices": {1: (134, 3304), 2: (2782, 3328)},
        "stock_y": 406,
        "og_y_list": [94, 96],
        "extra_modes": [(0xA000, (0, 0, 3118, 4128)), (0x0830, (304, 502, 2840, 3164))],
        "stubs": {
            0x58C9A8: "twai_flg",
            0x58BCB0: "set_flg",
            0x58C140: "clr_flg",
            0x5220CC: "tail_set_flg",
            0x723B2C: "dma_stop",
            0x320010: "log_start",
            0x723D86: "set_hw_origin",
            0x8246AC: "log_fast",
            0x254740: "fast_dma330",
            0x82478E: "log_mismatch",
            0x723D3E: "commit_sram",
            0x8247B6: "log_done",
            0x723D6C: "hw_enable",
            0xA91E6C: "printf",
        },
        "factory_pixels": [
            (600, 140), (601, 142), (602, 144), (603, 146),
            (4801, 180),
            (1202, 2000), (3123, 2000), (4600, 2000),
            (803, 3920), (5402, 3960),
        ],
        "user_pixels": [
            (901, 240), (1602, 2400), (4403, 2400), (5200, 4000),
        ],
    },
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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
            code = line.split("/*", 1)[0]
            nums = re.findall(r"0x[0-9a-fA-F]+", code)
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


def _parse_any_cp_spans(path: Path) -> list[tuple[int, int]]:
    txt = path.read_text(encoding="utf8", errors="replace")
    spans: list[tuple[int, int]] = []
    for m in re.finditer(r"\{\s*(0x[0-9a-fA-F]+)\s*,", txt):
        addr = int(m.group(1), 16)
        if LOAD_BASE <= addr < 0x1800000:
            line = txt[m.start() : txt.find("\n", m.start())]
            ln = 16 if (", 16," in line or ", 16 }" in line) else 4
            spans.append((addr, addr + ln))
    return spans


def _parse_json_cp_spans(path: Path) -> list[tuple[int, int]]:
    doc = json.loads(path.read_text(encoding="utf8"))
    spans: list[tuple[int, int]] = []
    stack: list[Any] = [doc]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k in ("ram_address", "address", "addr"):
                v = cur.get(k)
                if isinstance(v, str) and v.startswith("0x"):
                    addr = int(v, 16)
                    if LOAD_BASE <= addr < 0x1800000:
                        ln = (
                            cur.get("length")
                            or cur.get("len")
                            or (len(bytes.fromhex(cur["old"])) if isinstance(cur.get("old"), str) else 4)
                        )
                        spans.append((addr, addr + int(ln)))
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return spans


def _find_cpapp(fw_dir: str) -> Path | None:
    env_key = f"{fw_dir.upper()}_CPAPP_B"
    candidates = []
    if os.environ.get(env_key):
        candidates.append(Path(os.environ[env_key]))
    candidates.append(WORKSPACE_ROOT / "firmwares" / fw_dir / "ghidra_targets" / ("cpapp-" + "b.bin"))
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _load_elf_arm64(so_path: Path):
    elf = so_path.read_bytes()
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf, 0x36)
    ph = [struct.unpack_from("<IIQQQQQQ", elf, e_phoff + k * e_phentsize) for k in range(e_phnum)]
    SOB, STUB, BUF, PHYS, STACK, STOP = 0x10000000, 0x20000000, 0x30000000, 0x410000000, 0x40000000, 0x50000000
    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    mu.reg_write(c64.UC_ARM64_REG_CPACR_EL1, mu.reg_read(c64.UC_ARM64_REG_CPACR_EL1) | (3 << 20))
    for base, size in ((SOB, 0x100000), (STUB, 0x1000), (BUF, 0x2000), (STACK, 0x100000), (STOP, 0x1000)):
        mu.mem_map(base, size)
    for p in ph:
        if p[0] == 1:
            mu.mem_write(SOB + p[3], elf[p[2] : p[2] + p[5]])

    def va2off(va: int) -> int:
        return next(p[2] + va - p[3] for p in ph if p[0] == 1 and p[3] <= va < p[3] + p[5])

    dyn = next(p for p in ph if p[0] == 2)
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

    def cstr(o: int) -> str:
        return elf[o : elf.index(b"\0", o)].decode()

    assert [cstr(va2off(tags[5]) + n) for n in needed] == ["libsencore.so"]
    stubs = {"_Z9dmm_allocjPj": STUB, "_Z8dmm_freej": STUB + 16, "sen_dma_transfer": STUB + 32}
    for a in stubs.values():
        mu.mem_write(a, struct.pack("<I", 0xD65F03C0))

    def sym_name(idx: int) -> str:
        return cstr(va2off(tags[5]) + struct.unpack_from("<I", elf, va2off(tags[6]) + 24 * idx)[0])

    for t, s in ((7, 8), (23, 2)):
        if t not in tags:
            continue
        for o in range(va2off(tags[t]), va2off(tags[t]) + tags[s], 24):
            where, info, add = struct.unpack_from("<QQq", elf, o)
            val = SOB + add if (info & 0xFFFFFFFF) == 1027 else stubs[sym_name(info >> 32)]
            mu.mem_write(SOB + where, struct.pack("<Q", val))
    init = [struct.unpack("<Q", mu.mem_read(SOB + tags[25] + o, 8))[0] for o in range(0, tags[27], 8)]
    return mu, STUB, BUF, PHYS, STACK, STOP, init


def _run_write_elf(so_path: Path, ram: bytearray, fail_readback_after: int | None = None) -> tuple[str, dict[str, Any]]:
    mu, STUB, BUF, PHYS, STACK, STOP, init = _load_elf_arm64(so_path)
    st: dict[str, Any] = {
        "out": bytearray(),
        "writes": [],
        "alloc": 0,
        "n_writes": 0,
        "corrupt_next_read": False,
        "fds": {},
    }

    def xreg(idx: int) -> int:
        return getattr(c64, f"UC_ARM64_REG_X{idx}")

    def hook_code(uc_inst: uc.Uc, addr: int, _sz: int, _ud: Any) -> None:
        if addr == STUB:
            uc_inst.mem_write(uc_inst.reg_read(xreg(1)), struct.pack("<I", 0x42))
            uc_inst.reg_write(xreg(0), PHYS)
            st["alloc"] += 1
        elif addr == STUB + 16:
            assert uc_inst.reg_read(xreg(0)) == 0x42
            uc_inst.reg_write(xreg(0), 0)
            st["alloc"] -= 1
        elif addr == STUB + 32:
            d, src, dst, n = (uc_inst.reg_read(xreg(i)) for i in range(4))
            if d == 0:
                assert dst == PHYS and src >= LOAD_BASE and src + n <= LOAD_BASE + len(ram)
                data = bytearray(ram[src - LOAD_BASE : src - LOAD_BASE + n])
                if st["corrupt_next_read"]:
                    for i in range(len(data)):
                        data[i] ^= 0x55
                    st["corrupt_next_read"] = False
                uc_inst.mem_write(BUF, bytes(data))
            elif d == 1:
                assert src == PHYS and n == 64 and (dst & 63) == 0
                old_line = bytes(ram[dst - LOAD_BASE : dst - LOAD_BASE + 64])
                new_line = bytes(uc_inst.mem_read(BUF, 64))
                diffs = [i for i in range(64) if old_line[i] != new_line[i]]
                ram[dst - LOAD_BASE : dst - LOAD_BASE + 64] = new_line
                st["writes"].append((dst, diffs))
                st["n_writes"] += 1
                if fail_readback_after is not None and st["n_writes"] == fail_readback_after:
                    st["corrupt_next_read"] = True
            else:
                raise AssertionError(f"bad DMA dir {d}")
            uc_inst.reg_write(xreg(0), 0)

    def hook_svc(uc_inst: uc.Uc, _intno: int, _ud: Any) -> None:
        nr, a0, a1, a2, _a3, a4, a5 = (uc_inst.reg_read(xreg(i)) for i in (8, 0, 1, 2, 3, 4, 5))
        if nr == 56:
            raw = bytes(uc_inst.mem_read(a1, 128))
            path = raw[: raw.index(0)].decode()
            if path == "/dev/mem":
                r = 4
            elif path.endswith("readcheck_result.txt"):
                r = 3
            elif path.startswith("/proc/"):
                r = 5
                st["fds"][5] = [b"im.elf\x00", 0]
            else:
                r = -2
        elif nr == 63:
            if a0 in st["fds"]:
                buf, pos = st["fds"][a0]
                chunk = buf[pos : pos + a2]
                if chunk:
                    uc_inst.mem_write(a1, chunk)
                st["fds"][a0][1] = pos + len(chunk)
                r = len(chunk)
            else:
                r = 0
        elif nr == 64:
            if a0 == 3:
                st["out"].extend(uc_inst.mem_read(a1, a2))
            r = a2
        elif nr == 57:
            st["fds"].pop(a0, None)
            r = 0
        elif nr == 222:
            assert a4 == 4 and a5 == PHYS
            r = BUF
        elif nr in (61, 78, 160, 215, 172, 173, 174, 175, 176, 177):
            r = 0 if nr != 172 else 100
        else:
            raise AssertionError(f"unexpected syscall {nr}")
        uc_inst.reg_write(xreg(0), r & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(uc.UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(uc.UC_HOOK_INTR, hook_svc)
    for fn in init:
        mu.reg_write(c64.UC_ARM64_REG_SP, STACK + 0xF0000)
        mu.reg_write(c64.UC_ARM64_REG_X30, STOP)
        mu.emu_start(fn, STOP)
    assert st["alloc"] == 0
    return st["out"].decode("utf8", "replace"), st


def _pack_ddx_list(pixels: list[tuple[int, int]]) -> bytes:
    grouped: dict[tuple[int, int], int] = {}
    for x, y in pixels:
        key = (y, x >> 2)
        grouped[key] = grouped.get(key, 0) | (1 << (x & 3))
    words = [((y & 0x3FFF) << 16) | ((x4 & 0xFFF) << 4) | (mask & 0xF) for (y, x4), mask in sorted(grouped.items())]
    words.append(0x3FFEFFE0)
    return struct.pack(f"<{len(words)}I", *words)


def _unpack_ddx_sram(raw: bytes, x_off: int = 0, y_off: int = 0, *, check_order: bool = False) -> list[tuple[int, int]]:
    pts: list[tuple[int, int]] = []
    prev_key = None
    for i in range(0, len(raw), 4):
        w = struct.unpack_from("<I", raw, i)[0]
        if w == 0 or w == 0x3FFEFFE0 or w == 0xFFFFFFFF:
            break
        y = (w >> 16) & 0x3FFF
        x4 = (w >> 4) & 0xFFF
        if check_order and prev_key is not None:
            assert (y, x4) > prev_key, f"Unsorted/duplicate SRAM word {(y, x4)} after {prev_key}"
        prev_key = (y, x4)
        for b in range(4):
            if w & (1 << b):
                pts.append(((x4 << 2) + b + x_off, y + y_off))
    return pts


def _build_backup_table(mu: uc.Uc, tbl_va: int, pool_va: int, entries: list[tuple[bytes, bytes, bytes]]) -> None:
    mu.mem_write(tbl_va, b"\x00" * 0x20F0)
    mu.mem_write(tbl_va + 0x08, struct.pack("<I", pool_va))
    mu.mem_write(tbl_va + 0x10, struct.pack("<I", len(entries)))
    mu.mem_write(tbl_va + 0x14, struct.pack("<I", len(entries)))
    mu.mem_write(tbl_va + 0x20E8, struct.pack("<I", 0))
    cur_off = 0
    for idx, (img5, attr12, ddx) in enumerate(entries):
        mu.mem_write(tbl_va + 0x18 + idx * 8, img5 + b"\x00" + struct.pack("<H", idx))
        mu.mem_write(tbl_va + 0x978 + idx * 8, struct.pack("<II", cur_off, len(ddx)))
        mu.mem_write(tbl_va + 0x12D8 + idx * 12, attr12)
        mu.mem_write(pool_va + cur_off, ddx)
        cur_off += len(ddx)


def _run_thumb_ddx(
    body_id: str,
    fw_bytes: bytes,
    design: dict[str, Any],
    mode: int,
    rect_h: int,
    split_ch: int,
    *,
    rect_y_override: int | None = None,
    include_base_factory: bool = True,
    include_base_user: bool = True,
    flip_h: int = 0,
    flip_v: int = 0,
    ddx_disabled: bool = False,
) -> tuple[dict[str, Any], list[tuple[int, int]], list[tuple[int, int]]]:
    spec = BODY_SPECS[body_id]
    syms = {k: int(v, 16) if isinstance(v, str) else v for k, v in design["ddx_symbols"].items()}
    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    fw_start = LOAD_BASE & ~0xFFF
    fw_size = (LOAD_BASE - fw_start + len(fw_bytes) + 0xFFF) & ~0xFFF
    mu.mem_map(fw_start, fw_size)
    mu.mem_write(LOAD_BASE, fw_bytes)
    fw_end = fw_start + fw_size

    mapped: set[int] = set()
    for key in ("tbl_factory", "tbl_user", "enable_flag", "disable_byte", "gen_byte", "sens_cfg_byte"):
        a = syms[key]
        pg = a & ~0xFFFF
        if pg >= fw_end and pg not in mapped:
            mu.mem_map(pg, 0x10000)
            mapped.add(pg)
        elif pg < fw_end:
            hi = (a + 0x3000 + 0xFFFF) & ~0xFFFF
            for p2 in range(fw_end, hi, 0x10000):
                if p2 not in mapped:
                    mu.mem_map(p2, 0x10000)
                    mapped.add(p2)
    for base_m, sz in ((0x20000000, 0x80000), (0xF3500000, 0x800000), (0xFF000000, 0x100000)):
        mu.mem_map(base_m, sz)

    mu.mem_write(syms["enable_flag"], struct.pack("<I", 0 if ddx_disabled else 1))
    mu.mem_write(syms["disable_byte"], b"\x00")
    mu.mem_write(syms["gen_byte"], b"\x07")
    mu.mem_write(syms["sens_cfg_byte"], b"\x01\x02")

    stock_h = int(design["trigger"]["stock_rect_h_threshold"])
    stock_y = spec["stock_y"]
    slices = spec["slices"]
    lx, lw = slices[1]
    rx, rw = slices[2]
    flip_bits = ((flip_v & 1) << 5) | ((flip_h & 1) << 6)
    attr_flip = ((flip_v & 1) << 2) | ((flip_h & 1) << 3)
    masked_modes = [int(x, 16) for x in design["trigger"]["drive_modes_masked_0x2000"]]

    def crop_slice(pxs: list[tuple[int, int]], x0: int, y0: int, w: int, h: int) -> list[tuple[int, int]]:
        return [(x - x0, y - y0) for (x, y) in pxs if x0 <= x < x0 + w and y0 <= y < y0 + h]

    def make_entries(pxs: list[tuple[int, int]], include_base: bool) -> list[tuple[bytes, bytes, bytes]]:
        ents: list[tuple[bytes, bytes, bytes]] = []
        for dm in masked_modes:
            for dm_var in (dm, dm | 0x2000):
                ents.append((
                    struct.pack("<IB", dm_var, 1 | flip_bits),
                    struct.pack("<BBHHHHBB", attr_flip, 0, lx, stock_y, lw, stock_h, 1, 0),
                    _pack_ddx_list(crop_slice(pxs, lx, stock_y, lw, stock_h)),
                ))
                ents.append((
                    struct.pack("<IB", dm_var, 2 | flip_bits),
                    struct.pack("<BBHHHHBB", attr_flip, 0, rx, stock_y, rw, stock_h, 1, 0),
                    _pack_ddx_list(crop_slice(pxs, rx, stock_y, rw, stock_h)),
                ))
        for em_mode, (ex, ey, ew, eh) in spec["extra_modes"]:
            ents.append((
                struct.pack("<IB", em_mode, 1 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip, 0, ex, ey, ew, eh, 1, 0),
                _pack_ddx_list(crop_slice(pxs, ex, ey, ew, eh)),
            ))
        if include_base:
            ents.append((
                struct.pack("<IB", 0x8000, 0x10 | flip_bits),
                struct.pack("<BBHHHHBB", attr_flip | 0x02, 0, 0, 0, 0, 0, 1, 0),
                _pack_ddx_list(pxs),
            ))
        return ents

    factory_px = spec["factory_pixels"]
    user_px = spec["user_pixels"]
    _build_backup_table(mu, syms["tbl_factory"], 0x20040000, make_entries(factory_px, include_base_factory))
    _build_backup_table(mu, syms["tbl_user"], 0x20050000, make_entries(user_px, include_base_user))

    CTX, HW, SB = 0x20020000, 0x20020100, 0x20020200
    mu.mem_write(CTX, struct.pack("<I", 0xFFFF) + b"\x00" * 0x3C)
    mu.mem_write(HW + 4, struct.pack("<I", 0xF3500000 if split_ch == 1 else 0xF3510000))
    mu.mem_write(SB, struct.pack("<IIII", 1, 0, 1, 0))

    RET_SENTINEL, SP = 0x2001FFF0, 0x2001FE00
    DESC, RECT, IMG5 = SP + 0x18, SP + 0x0C, 0x20020300
    mu.mem_write(SP, b"\x00" * 0x80)
    mu.mem_write(SP + 0x3C, struct.pack(
        "<9I", 0x11111111, 0x22222222, 0x33333333, 0x44444444,
        0x55555555, 0x66666666, 0x77777777, 0x88888888, RET_SENTINEL | 1,
    ))

    extra_map = dict(spec["extra_modes"])
    if mode in extra_map:
        rect_x, rect_y, rect_w, _ = extra_map[mode]
        slice_y = rect_y
    else:
        rect_x, rect_w = slices[split_ch]
        rect_y = rect_y_override if rect_y_override is not None else (stock_y if rect_h == stock_h else spec["og_y_list"][0])
        slice_y = 8 if (spec.get("y_off_2848_fix") and rect_h == 2832) else rect_y
    mu.mem_write(RECT, struct.pack("<HHii", rect_h, rect_w, rect_y, rect_x))
    mu.mem_write(IMG5, struct.pack("<IB", mode, split_ch | flip_bits))

    trace: dict[str, Any] = {
        "fast_dma_called": False,
        "mismatch_called": False,
        "hw_origin": None,
        "dma_lists": [],
        "sram_lens": [],
        "sram_offs": [],
        "cave_entered": False,
        "lookup_calls": 0,
    }
    cave_va = syms["cave"]
    fn_lookup = syms["fn_lookup_desc"]
    fn_get_ctx = syms["fn_get_ctx"]
    skip_from, skip_to = spec["skip_rect_call"]
    stubs = spec["stubs"]

    def hook_code(uc_inst: uc.Uc, addr: int, _sz: int, _ud: Any) -> None:
        if addr == cave_va:
            trace["cave_entered"] = True
        if addr == fn_lookup:
            trace["lookup_calls"] += 1
        if addr == skip_from:
            uc_inst.reg_write(c32.UC_ARM_REG_PC, skip_to | 1)
            return
        if addr == fn_get_ctx:
            uc_inst.reg_write(c32.UC_ARM_REG_R0, CTX)
            uc_inst.reg_write(c32.UC_ARM_REG_PC, uc_inst.reg_read(c32.UC_ARM_REG_LR))
            return
        if addr in stubs:
            name = stubs[addr]
            if name == "twai_flg":
                uc_inst.reg_write(c32.UC_ARM_REG_R0, 0)
            elif name == "set_hw_origin":
                trace["hw_origin"] = (uc_inst.reg_read(c32.UC_ARM_REG_R2) << 2, uc_inst.reg_read(c32.UC_ARM_REG_R1))
            elif name == "fast_dma330":
                trace["fast_dma_called"] = True
                p_arr, l_arr = uc_inst.reg_read(c32.UC_ARM_REG_R1), uc_inst.reg_read(c32.UC_ARM_REG_R2)
                for k in range(2):
                    ptr = struct.unpack("<I", uc_inst.mem_read(p_arr + k * 4, 4))[0]
                    ln = struct.unpack("<I", uc_inst.mem_read(l_arr + k * 4, 4))[0]
                    if ln > 0:
                        trace["dma_lists"].append(bytes(uc_inst.mem_read(ptr, ln)))
            elif name == "commit_sram":
                trace["mismatch_called"] = True
                trace["sram_lens"] = list(struct.unpack("<II", uc_inst.mem_read(uc_inst.reg_read(c32.UC_ARM_REG_R2), 8)))
                trace["sram_offs"] = list(struct.unpack("<II", uc_inst.mem_read(uc_inst.reg_read(c32.UC_ARM_REG_R1), 8)))
            uc_inst.reg_write(c32.UC_ARM_REG_PC, uc_inst.reg_read(c32.UC_ARM_REG_LR))

    mu.hook_add(uc.UC_HOOK_CODE, hook_code)
    mu.reg_write(c32.UC_ARM_REG_SP, SP)
    mu.reg_write(c32.UC_ARM_REG_R0, DESC)
    mu.reg_write(c32.UC_ARM_REG_R1, IMG5)
    mu.reg_write(c32.UC_ARM_REG_R2, SB)
    mu.reg_write(c32.UC_ARM_REG_R5, RECT)
    mu.reg_write(c32.UC_ARM_REG_R6, IMG5)
    mu.reg_write(c32.UC_ARM_REG_R7, SP + 0x58)
    mu.reg_write(c32.UC_ARM_REG_R8, HW)
    mu.reg_write(c32.UC_ARM_REG_R9, SB)
    mu.reg_write(c32.UC_ARM_REG_R11, DESC)
    mu.emu_start(syms["start_entry"] | 1, RET_SENTINEL, count=500000)

    assert mu.reg_read(c32.UC_ARM_REG_SP) == SP + 0x60
    for reg, val in (
        (c32.UC_ARM_REG_R4, 0x55555555), (c32.UC_ARM_REG_R5, 0x66666666),
        (c32.UC_ARM_REG_R6, 0x77777777), (c32.UC_ARM_REG_R7, 0x88888888),
        (c32.UC_ARM_REG_R8, 0x11111111), (c32.UC_ARM_REG_R9, 0x22222222),
        (c32.UC_ARM_REG_R10, 0x33333333), (c32.UC_ARM_REG_R11, 0x44444444),
    ):
        assert mu.reg_read(reg) == val

    corrected: list[tuple[int, int]] = []
    commit_row = design["step2_commit"]["sites"][-1]
    commit_addr = int(commit_row["ram_address"], 16)
    commit_new_b = bytes.fromhex(commit_row["new"])
    live_patched = fw_bytes[commit_addr - LOAD_BASE : commit_addr - LOAD_BASE + 4] == commit_new_b
    base_ok = include_base_factory or include_base_user
    if trace["fast_dma_called"]:
        assert trace["hw_origin"] == (0, 0)
        for buf in trace["dma_lists"]:
            corrected.extend(_unpack_ddx_sram(buf, rect_x, slice_y))
    elif trace["mismatch_called"]:
        exp_hw_x = (rect_x >> 2) << 2 if body_id == "fx30_601" else rect_x
        if spec.get("y_off_2848_fix") and live_patched and base_ok and (mode & ~0x2000) in (0x08C0, 0x0820) and rect_h > stock_h:
            exp_hw_y = slice_y
        else:
            exp_hw_y = rect_y
        assert trace["hw_origin"] == (exp_hw_x, exp_hw_y), (
            f"{body_id}: hw_origin={trace['hw_origin']} != expected {(exp_hw_x, exp_hw_y)}"
        )
        hw_ox, hw_oy = trace["hw_origin"]
        sram_base = 0xFF080000 if split_ch == 1 else 0xFF0B0000
        hw_base_off = 0 if split_ch == 1 else 0x30000
        for off, ln in zip(trace["sram_offs"], trace["sram_lens"]):
            if ln > 0:
                if body_id == "fx30_601" and live_patched:
                    assert ln % 8 == 0, f"unaligned SRAM write length {ln}"
                raw = bytes(mu.mem_read(sram_base + (off - hw_base_off), ln))
                corrected.extend(
                    _unpack_ddx_sram(
                        raw,
                        rect_x - hw_ox,
                        slice_y - hw_oy,
                        check_order=(body_id == "fx30_601" and live_patched),
                    )
                )

    expected_all = [
        (x, y)
        for (x, y) in (factory_px + user_px)
        if rect_x <= x < rect_x + rect_w and slice_y <= y < slice_y + rect_h
    ]
    return trace, sorted(set(corrected)), sorted(set(expected_all))


class TestDdxbase(unittest.TestCase):
    def test_designs_headers_pins_overlap_and_cli_wiring(self) -> None:
        self.assertEqual(ssr.step_level("U16"), 2516)
        self.assertEqual(ssr.step_level("U17"), 2517)
        self.assertEqual(ssr.step_level("W16"), 2616)
        self.assertEqual(ssr.step_level("W17"), 2617)
        self.assertIn("ddxbase", studio_cli.OPTIONAL_PACK_ORDER)

        notices = (STUDIO_ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf8")
        self.assertIn("Maximapple", notices)
        self.assertIn("GPL-3.0", notices)

        matrix = json.loads((STUDIO_ROOT / "docs" / "support_matrix.json").read_text(encoding="utf8"))
        self.assertIn("ddxbase", matrix["profiles"][2]["packs"])
        ddx_entries = {e["body_id"]: e for e in matrix["entries"] if e.get("pack") == "ddxbase"}

        for body_id, spec in BODY_SPECS.items():
            tag = spec["tag"]
            design_path = DESIGNS_DIR / f"ddxbase_{tag}.json"
            self.assertTrue(design_path.is_file(), design_path)
            self.assertEqual(reloc_guard.check_guard_caps(design_path), [], design_path)
            doc = json.loads(design_path.read_text(encoding="utf8"))
            self.assertFalse(doc["persistent_writes"])
            self.assertEqual(doc["credit"], "Maximapple (GPL-3.0-or-later)")
            self.assertEqual(doc["hw_verified"], spec["hw_verified"])
            self.assertEqual(len(doc["step1_cave"]["sites"]), spec["cave_words"])
            self.assertEqual(len(doc["step1_cave"]["guards"]), 2)
            self.assertEqual(len(doc["step2_commit"]["sites"]), spec.get("commit_words", 1))
            self.assertEqual(len(doc["step2_commit"]["guards"]), spec.get("commit_guards", 2))

            # Header parity
            ddx_spans: list[tuple[int, int]] = []
            for key, suffix in (("step1_cave", "cave"), ("step2_commit", "commit")):
                hdr = DDX_SRC_DIR / f"expected_words_ddxbase_{tag}_{suffix}.h"
                self.assertTrue(hdr.is_file(), hdr)
                self.assertEqual(reloc_guard.check_guard_caps(hdr), [], hdr)
                words, guards = _parse_words_h(hdr)
                sec = doc[key]
                self.assertEqual(len(words), len(sec["sites"]))
                self.assertEqual(len(guards), len(sec["guards"]))
                for (wa, wold, wnew), srow in zip(words, sec["sites"]):
                    self.assertEqual(wa, int(srow["ram_address"], 16))
                    self.assertEqual(wold, bytes.fromhex(srow["old"]))
                    self.assertEqual(wnew, bytes.fromhex(srow["new"]))
                    ddx_spans.append((wa, wa + 4))
                for (ga, gbytes), grow in zip(guards, sec["guards"]):
                    self.assertEqual(ga, int(grow["ram_address"], 16))
                    self.assertEqual(gbytes, bytes.fromhex(grow["bytes"]))
                    ddx_spans.append((ga, ga + len(gbytes)))

            # Zero overlap against all existing headers and design JSONs for this body
            pfx = spec["prefix"]
            existing_hdrs = list((STUDIO_ROOT / "src" / body_id).glob("*.h"))
            existing_hdrs += list((STUDIO_ROOT / "src" / "packs_isp_hdmi").glob(f"*_{pfx}_*.h"))
            existing_hdrs += list((STUDIO_ROOT / "src" / "packs_codec_media").glob(f"*_{pfx}_*.h"))
            for hdr in existing_hdrs:
                for a0, a1 in _parse_any_cp_spans(hdr):
                    for b0, b1 in ddx_spans:
                        self.assertFalse(a0 < b1 and b0 < a1, f"{body_id} overlap with {hdr.name}: {a0:#x}..{a1:#x} vs {b0:#x}..{b1:#x}")

            for dp in sorted(DESIGNS_DIR.glob("*.json")):
                if dp.name.startswith("ddxbase_"):
                    continue
                if f"_{pfx}_" in dp.name or f"_{tag}" in dp.name or f"_{body_id}" in dp.name:
                    for a0, a1 in _parse_json_cp_spans(dp):
                        for b0, b1 in ddx_spans:
                            self.assertFalse(a0 < b1 and b0 < a1, f"{body_id} overlap with {dp.name}: {a0:#x}..{a1:#x} vs {b0:#x}..{b1:#x}")

            # Manifest, .so pins, ELF checks, and pack-plan atomic order
            kit_dir = KITS_DIR / body_id
            man = json.loads((kit_dir / "manifest.json").read_text(encoding="utf8"))
            ddx_pack = man["packs"]["ddxbase"]
            self.assertEqual(ddx_pack["apply_steps"], ["U16", "W16"])
            self.assertEqual(ddx_pack["putback_steps"], ["W17", "U17"])
            self.assertEqual(ddx_pack["credit"], "Maximapple (GPL-3.0-or-later)")
            self.assertEqual(ddx_pack["hw_verified"], spec["hw_verified"])
            self.assertFalse(ddx_pack.get("default_enabled", True))

            for step in ("U16", "U17", "W16", "W17"):
                meta = man["steps"][step]
                so_path = kit_dir / meta["file"]
                self.assertTrue(so_path.is_file(), so_path)
                raw = so_path.read_bytes()
                self.assertEqual(_sha256(raw), meta["sha256"])
                self.assertEqual(len(raw), meta["size"])
                self.assertIn(b"clang version 18.1.6", raw)
                rep = reloc_guard.assert_no_abs_relocs(so_path, max_bytes=reloc_guard.MAX_BINARY_BYTES)
                self.assertTrue(rep["ok"])

            apply_steps, active = studio_cli.resolve_pack_plan(man, "apply", "mp4_3x2,screen_3x2,ddxbase")
            self.assertIn("ddxbase", active)
            self.assertLess(apply_steps.index("U16"), apply_steps.index("W16"))
            put_steps, _ = studio_cli.resolve_pack_plan(man, "putback", None, saved_active_packs=active)
            self.assertLess(put_steps.index("W17"), put_steps.index("U17"))

            with tempfile.TemporaryDirectory(prefix=f"og_ddx_cli_{body_id}_") as td:
                sdir = Path(td)
                rc, pre = studio_cli.cmd_preflight(body_id, "stock", sdir, live_usb=False)
                self.assertEqual(rc, 0, pre)
                rc, app = studio_cli.cmd_apply(body_id, "mp4_3x2,screen_3x2,ddxbase", sdir, live_usb=False)
                self.assertEqual(rc, 0, app)
                self.assertLess(app["steps_run"].index("U16"), app["steps_run"].index("W16"))
                rc, put = studio_cli.cmd_putback(body_id, None, sdir, live_usb=False)
                self.assertEqual(rc, 0, put)
                self.assertLess(put["steps_run"].index("W17"), put["steps_run"].index("U17"))

            # Support matrix entry check
            self.assertIn(body_id, ddx_entries)
            ev = ddx_entries[body_id]["evidence"]
            self.assertEqual(ev["byte_verified"], "yes")
            self.assertEqual(ev["emulator_verified"], "yes")
            self.assertEqual(ev["hardware_recorded"], "yes" if spec["hw_verified"] else "no")

        cr = verify_clean_room.verify_clean_room(STUDIO_ROOT)
        self.assertTrue(cr["ok"], cr["errors"])

    @unittest.skipUnless(HAS_CAPSTONE, "capstone not installed")
    def test_capstone_commit_and_cave_disassembly_all_5_bodies(self) -> None:
        md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB)
        for body_id, spec in BODY_SPECS.items():
            doc = json.loads((DESIGNS_DIR / f"ddxbase_{spec['tag']}.json").read_text(encoding="utf8"))
            cave_addr = int(doc["ddx_symbols"]["cave"], 16)
            expected_targets = {cave_addr}
            if "cave2_shift" in doc["ddx_symbols"]:
                expected_targets.add(int(doc["ddx_symbols"]["cave2_shift"], 16))
            for commit_row in doc["step2_commit"]["sites"]:
                live_addr = int(commit_row["ram_address"], 16)
                commit_new = bytes.fromhex(commit_row["new"])
                insns = list(md.disasm(commit_new, live_addr))
                self.assertEqual(len(insns), 1, body_id)
                self.assertEqual(insns[0].mnemonic, "b.w", body_id)
                self.assertIn(int(insns[0].op_str.lstrip("#"), 16), expected_targets, body_id)

            cave_bytes = b"".join(bytes.fromhex(s["new"]) for s in doc["step1_cave"]["sites"])
            cave_insns = list(md.disasm(cave_bytes, cave_addr))
            self.assertGreater(len(cave_insns), 30, body_id)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_unicorn_all_20_helpers(self) -> None:
        for body_id, spec in BODY_SPECS.items():
            tag = spec["tag"]
            pfx = spec["prefix"]
            doc = json.loads((DESIGNS_DIR / f"ddxbase_{tag}.json").read_text(encoding="utf8"))
            cave_rows = doc["step1_cave"]["sites"]
            commit_rows = doc["step2_commit"]["sites"]
            all_rows = cave_rows + commit_rows
            all_guards = doc["step1_cave"]["guards"] + doc["step2_commit"]["guards"]

            max_end = max(int(e["ram_address"], 16) + 16 for e in all_rows + all_guards)
            stock = bytearray((max_end - LOAD_BASE + 0x1FFF) & ~0xFFF)
            for s in all_rows:
                a = int(s["ram_address"], 16) - LOAD_BASE
                stock[a : a + 4] = bytes.fromhex(s["old"])
            for g in all_guards:
                a = int(g["ram_address"], 16) - LOAD_BASE
                gb = bytes.fromhex(g["bytes"])
                stock[a : a + len(gb)] = gb
            stock_bytes = bytes(stock)

            kit_dir = KITS_DIR / body_id
            u16 = kit_dir / f"libJit_{pfx}_U16.so"
            u17 = kit_dir / f"libJit_{pfx}_U17.so"
            w16 = kit_dir / f"libJit_{pfx}_W16.so"
            w17 = kit_dir / f"libJit_{pfx}_W17.so"

            ram = bytearray(stock_bytes)
            # 1. Step 1 apply (U16: cave)
            out, st = _run_write_elf(u16, ram)
            self.assertIn("DONE: every site holds the target bytes", out)
            self.assertEqual(len(st["writes"]), len(cave_rows))

            # 2. Step 2 apply (W16: atomic commit word(s))
            out, st = _run_write_elf(w16, ram)
            self.assertIn("DONE: every site holds the target bytes", out)
            self.assertEqual(len(st["writes"]), len(commit_rows))
            expected_commit_writes = sorted(
                (int(r["ram_address"], 16) & ~63, list(range(int(r["ram_address"], 16) & 63, (int(r["ram_address"], 16) & 63) + 4)))
                for r in commit_rows
            )
            self.assertEqual(sorted(st["writes"]), expected_commit_writes)

            expected_applied = bytearray(stock_bytes)
            for s in all_rows:
                a = int(s["ram_address"], 16) - LOAD_BASE
                expected_applied[a : a + 4] = bytes.fromhex(s["new"])
            self.assertEqual(bytes(ram), bytes(expected_applied))

            # 3. Idempotency
            out_u, st_u = _run_write_elf(u16, ram)
            out_w, st_w = _run_write_elf(w16, ram)
            self.assertEqual(len(st_u["writes"]), 0)
            self.assertEqual(len(st_w["writes"]), 0)
            self.assertIn("NOTHING TO DO", out_u)
            self.assertIn("NOTHING TO DO", out_w)

            # 4. Putback: W17 FIRST, then U17 SECOND (cave zeroed) -> bit-exact stock
            out, st = _run_write_elf(w17, ram)
            self.assertIn("DONE: every site holds the target bytes", out)
            self.assertEqual(len(st["writes"]), len(commit_rows))
            out, st = _run_write_elf(u17, ram)
            self.assertIn("DONE: every site holds the target bytes", out)
            self.assertEqual(len(st["writes"]), len(cave_rows))
            self.assertEqual(bytes(ram), stock_bytes)

            # 5. Guard-flip & site-flip refusals across all 4 helpers (0 writes)
            for so, sec, base_img in (
                (u16, doc["step1_cave"], stock_bytes),
                (w16, doc["step2_commit"], stock_bytes),
                (w17, doc["step2_commit"], bytes(expected_applied)),
                (u17, doc["step1_cave"], bytes(expected_applied)),
            ):
                for g in sec["guards"]:
                    ga = int(g["ram_address"], 16) - LOAD_BASE
                    for off in (0, 7, 15):
                        bad = bytearray(base_img)
                        bad[ga + off] ^= 0x01
                        snap = bytes(bad)
                        o, ws = _run_write_elf(so, bad)
                        self.assertEqual(len(ws["writes"]), 0)
                        self.assertEqual(bytes(bad), snap)
                        self.assertIn("nothing is written", o)
                for srow in sec["sites"][:2] + sec["sites"][-1:]:
                    sa = int(srow["ram_address"], 16) - LOAD_BASE
                    bad = bytearray(base_img)
                    bad[sa] ^= 0xFF
                    snap = bytes(bad)
                    o, ws = _run_write_elf(so, bad)
                    self.assertEqual(len(ws["writes"]), 0)
                    self.assertEqual(bytes(bad), snap)
                    self.assertIn("nothing is written", o)

            # 6. Readback-failure rollback restores bit-exact state
            for so, base_img, fail_pts in (
                (u16, stock_bytes, (1, len(cave_rows))),
                (w16, stock_bytes, (1, len(commit_rows)) if len(commit_rows) > 1 else (1,)),
                (w17, bytes(expected_applied), (1, len(commit_rows)) if len(commit_rows) > 1 else (1,)),
                (u17, bytes(expected_applied), (1, len(cave_rows))),
            ):
                for k in fail_pts:
                    bad = bytearray(base_img)
                    o, _ = _run_write_elf(so, bad, fail_readback_after=k)
                    self.assertEqual(bytes(bad), base_img)
                    self.assertTrue("put back" in o or "did not stick" in o, o)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_arm32_thumb2_cpapp_ddx_redirect_all_4_unpacked_bodies(self) -> None:
        ran_bodies = 0
        for body_id in ("zve1_202", "fx3_702", "a7s3_501", "fx30_601"):
            spec = BODY_SPECS[body_id]
            cp_path = _find_cpapp(spec["fw_dir"])
            if cp_path is None:
                continue
            ran_bodies += 1
            stock = cp_path.read_bytes()
            doc = json.loads((DESIGNS_DIR / f"ddxbase_{spec['tag']}.json").read_text(encoding="utf8"))
            self.assertEqual(_sha256(stock), doc["cpapp_sha256"], body_id)

            kit_dir = KITS_DIR / body_id
            pfx = spec["prefix"]
            u16 = kit_dir / f"libJit_{pfx}_U16.so"
            u17 = kit_dir / f"libJit_{pfx}_U17.so"
            w16 = kit_dir / f"libJit_{pfx}_W16.so"
            w17 = kit_dir / f"libJit_{pfx}_W17.so"

            ram = bytearray(stock)
            # Step 1 (U16 cave only) must stay unreachable and reproduce bug
            _run_write_elf(u16, ram)
            og_h = int(doc["trigger"]["open_gate_rect_h"][0])
            dm0 = int(doc["trigger"]["drive_modes_masked_0x2000"][0], 16)
            tr_cave, got_l, exp_l = _run_thumb_ddx(body_id, bytes(ram), doc, dm0, og_h, 1)
            self.assertFalse(tr_cave["cave_entered"], f"{body_id}: cave must be unreachable before W16")
            self.assertTrue(tr_cave["mismatch_called"])
            self.assertNotEqual(got_l, exp_l)
            tr_r, got_r, _ = _run_thumb_ddx(body_id, bytes(ram), doc, dm0, og_h, 2)
            self.assertEqual(len(got_r), 0, f"{body_id}: unpatched Right half should drop out")
            if spec.get("y_off_2848_fix"):
                tr_4k, got_4k, exp_4k = _run_thumb_ddx(body_id, bytes(ram), doc, 0x0820, 2832, 1)
                self.assertEqual(tr_4k["hw_origin"], (spec["slices"][1][0], 0))
                self.assertNotEqual(got_4k, exp_4k)

            # Step 2 (W16 commit) activates BASE redirect
            _run_write_elf(w16, ram)
            patched = bytes(ram)

            stock_h = int(doc["trigger"]["stock_rect_h_threshold"])
            for dm_s in doc["trigger"]["drive_modes_all"]:
                dm = int(dm_s, 16)
                for ch in (1, 2):
                    tr, got, exp = _run_thumb_ddx(body_id, patched, doc, dm, stock_h, ch)
                    self.assertTrue(tr["cave_entered"])
                    self.assertTrue(tr["fast_dma_called"])
                    self.assertEqual(tr["lookup_calls"], 1)
                    self.assertEqual(got, exp)

            for dm_s in doc["trigger"]["drive_modes_masked_0x2000"]:
                dm = int(dm_s, 16)
                for h in doc["trigger"]["open_gate_rect_h"]:
                    for y_ov in spec["og_y_list"]:
                        for ch in (1, 2):
                            for fh, fv in ((0, 0), (1, 1)):
                                tr, got, exp = _run_thumb_ddx(
                                    body_id, patched, doc, dm, int(h), ch,
                                    rect_y_override=y_ov, flip_h=fh, flip_v=fv,
                                )
                                self.assertTrue(tr["cave_entered"])
                                self.assertTrue(tr["mismatch_called"])
                                self.assertEqual(tr["lookup_calls"], 2)
                                if spec.get("y_off_2848_fix"):
                                    self.assertEqual(tr["hw_origin"][1], 8 if int(h) == 2832 else 0)
                                self.assertEqual(got, exp, (body_id, hex(dm), h, y_ov, ch, fh, fv))

            # Factory-only BASE & missing-BASE fallback & extra stock modes & DDX disabled
            tr_f, got_f, _ = _run_thumb_ddx(
                body_id, patched, doc, dm0, og_h, 2,
                include_base_factory=True, include_base_user=False,
            )
            self.assertTrue(tr_f["mismatch_called"])
            self.assertGreater(len(got_f), 0)

            tr_m, _, _ = _run_thumb_ddx(
                body_id, patched, doc, dm0, og_h, 1,
                include_base_factory=False, include_base_user=False,
            )
            self.assertTrue(tr_m["cave_entered"] and tr_m["mismatch_called"])
            self.assertEqual(tr_m["lookup_calls"], 2)

            for em_mode, (_ex, _ey, _ew, eh) in spec["extra_modes"]:
                tr_e, got_e, exp_e = _run_thumb_ddx(body_id, patched, doc, em_mode, eh, 1)
                self.assertTrue(tr_e["fast_dma_called"])
                self.assertEqual(tr_e["lookup_calls"], 1)
                self.assertEqual(got_e, exp_e)

            tr_off, _, _ = _run_thumb_ddx(body_id, patched, doc, dm0, og_h, 1, ddx_disabled=True)
            self.assertTrue(tr_off["cave_entered"])
            self.assertEqual(tr_off["lookup_calls"], 1)
            self.assertFalse(tr_off["fast_dma_called"])
            self.assertFalse(tr_off["mismatch_called"])

            # Putback W17 -> U17 restores bit-exact stock cpapp-b.bin
            _run_write_elf(w17, ram)
            _run_write_elf(u17, ram)
            self.assertEqual(bytes(ram), stock, f"{body_id}: putback failed to restore stock cpapp-b.bin")

        if ran_bodies == 0:
            self.skipTest("No offline cpapp-b.bin firmwares present")


if __name__ == "__main__":
    unittest.main()

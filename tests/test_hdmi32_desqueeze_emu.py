#!/usr/bin/env python3
"""Static, Capstone, Unicorn AArch64, and Unicorn Thumb-2 regression tests for hdmi32 packs.

Covers all five hdmi32 bodies (a7s3_501, fx3_702, fx3a_200, fx3a_202, zve1_202):
  1. Pure-stdlib structural checks (run under OPENGATE_STRICT_CI_DEPS=1):
     - Design JSON <-> expected_words_hdmi32_*.h <-> expected_fused_cinema_full_*.h parity.
     - persistent_writes == False, <= 16 B guards, exact and 4-byte-aligned word guard non-overlap.
     - fx3a_202 zero-delta patch/guard parity with fx3_702.
     - Kit manifest SHA-256 / size <= 65,520 B / zero R_AARCH64_ABS* relocs on H16/H17/F19/F20.
  2. Capstone Thumb-2 instruction boundary and disassembly match on both stock and patched spans.
  3. Unicorn AArch64 execution of H16/H17 libJit helpers across all 5 bodies (apply, idempotence,
     putback, guard refusal) on sparse page-backed RAM (no unpacked firmware required).
  4. Unicorn ARM32 Thumb-2 functional emulation of hdmi_desqueeze_ratio (both standalone H16 and
     fused F19 words) and picture_ratio across all unpacked bodies, strictly asserting PC == stop
     and balanced SP on every call, plus a negative regression test proving the pre-fix fallthrough
     sequence hangs at the 1.5x trampoline.
"""
from __future__ import annotations

import hashlib
import json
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

try:
    from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
    HAS_CAPSTONE = True
except ImportError:  # pragma: no cover
    Cs = None  # type: ignore[assignment]
    CS_ARCH_ARM = 0
    CS_MODE_THUMB = 0
    HAS_CAPSTONE = False

TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
DESIGNS_DIR = STUDIO_ROOT / "designs"
KITS_DIR = STUDIO_ROOT / "kits"

sys.path.insert(0, str(STUDIO_ROOT / "src" / "common"))
import reloc_guard  # noqa: E402

LOAD_BASE = 0x108000
MAX_SO_BYTES = 65520

BODIES: dict[str, dict[str, Any]] = {
    "a7s3_501": {
        "short": "s3",
        "fw_dir": "a7siii",
        "design": DESIGNS_DIR / "hdmi32_s3_501.json",
        "words_h": STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_hdmi32_s3_501.h",
        "fused_h": STUDIO_ROOT / "src" / "a7s3_501" / "expected_fused_cinema_full_s3.h",
        "kit_dir": KITS_DIR / "a7s3_501",
        "expected_words": 30,
        "expected_guards": 15,
        "has_15x_trampoline": True,
        "pict_fn": 0x1E4F64,
        "pict_3args": True,
        "hdmi_fn": 0x1E5364,
        "vt": {"dsq": 0x798, "asp1": 0x490, "asp2": 0x450, "str": 0x6C8},
        "dsq_1080": {1: (832, 984), 2: (720, 852), 3: (600, 712), 4: (720, 640)},
        "dsq_2160": {1: (1660, 1968), 2: (1440, 1708), 3: (1200, 1424), 4: (1440, 1280)},
        "dsq_ilace": {1: (832, 984), 2: (720, 856), 3: (600, 712), 4: (720, 640)},
        "dci_codes": (1, 2, 3),
        "bug_tail_start": 0x1E548E,
        "bug_tail_bytes": bytes.fromhex("a9f80600c0eb184000ebd0704008a9f8020004250924cfe7"),
    },
    "fx3_702": {
        "short": "fx3",
        "fw_dir": "fx3",
        "design": DESIGNS_DIR / "hdmi32_fx3_702.json",
        "words_h": STUDIO_ROOT / "src" / "fx3_702" / "expected_words_hdmi32_fx3_702.h",
        "fused_h": STUDIO_ROOT / "src" / "fx3_702" / "expected_fused_cinema_full_fx3.h",
        "kit_dir": KITS_DIR / "fx3_702",
        "expected_words": 20,
        "expected_guards": 7,
        "has_15x_trampoline": True,
        "pict_fn": 0x1DF794,
        "pict_3args": False,
        "hdmi_fn": 0x1DFB18,
        "vt": {"dsq": 0x758, "asp1": 0x468, "asp2": 0x428, "str": 0x698},
        "dsq_1080": {1: (832, 984), 2: (720, 852), 3: (656, 776), 4: (720, 640)},
        "dsq_2160": {1: (1660, 1968), 2: (1440, 1708), 3: (1308, 1552), 4: (1440, 1280)},
        "dsq_ilace": {1: (832, 984), 2: (720, 856), 3: (656, 776), 4: (720, 640)},
        "dci_codes": (1, 2, 3),
        "bug_tail_start": 0x1DFC42,
        "bug_tail_bytes": bytes.fromhex("a9f80600c0eb184000ebd0704008a9f8020004250924cfe7"),
    },
    "fx3a_200": {
        "short": "fx3a",
        "fw_dir": "fx3a",
        "design": DESIGNS_DIR / "hdmi32_fx3a_200.json",
        "words_h": STUDIO_ROOT / "src" / "fx3a_200" / "expected_words_hdmi32_fx3a_200.h",
        "fused_h": STUDIO_ROOT / "src" / "fx3a_200" / "expected_fused_cinema_full_fx3a.h",
        "kit_dir": KITS_DIR / "fx3a_200",
        "expected_words": 20,
        "expected_guards": 7,
        "has_15x_trampoline": True,
        "pict_fn": 0x1DF78C,
        "pict_3args": False,
        "hdmi_fn": 0x1DFB10,
        "vt": {"dsq": 0x758, "asp1": 0x468, "asp2": 0x428, "str": 0x698},
        "dsq_1080": {1: (832, 984), 2: (720, 852), 3: (656, 776), 4: (720, 640)},
        "dsq_2160": {1: (1660, 1968), 2: (1440, 1708), 3: (1308, 1552), 4: (1440, 1280)},
        "dsq_ilace": {1: (832, 984), 2: (720, 856), 3: (656, 776), 4: (720, 640)},
        "dci_codes": (1, 2, 3),
        "bug_tail_start": 0x1DFC3A,
        "bug_tail_bytes": bytes.fromhex("a9f80600c0eb184000ebd0704008a9f8020004250924cfe7"),
    },
    "fx3a_202": {
        "short": "fx3a",
        "fw_dir": "fx3a_202",
        "design": DESIGNS_DIR / "hdmi32_fx3a_202.json",
        "words_h": STUDIO_ROOT / "src" / "fx3a_202" / "expected_words_hdmi32_fx3a_202.h",
        "fused_h": STUDIO_ROOT / "src" / "fx3a_202" / "expected_fused_cinema_full_fx3a.h",
        "kit_dir": KITS_DIR / "fx3a_202",
        "expected_words": 20,
        "expected_guards": 7,
        "has_15x_trampoline": True,
        "pict_fn": 0x1DF794,
        "pict_3args": False,
        "hdmi_fn": 0x1DFB18,
        "vt": {"dsq": 0x758, "asp1": 0x468, "asp2": 0x428, "str": 0x698},
        "dsq_1080": {1: (832, 984), 2: (720, 852), 3: (656, 776), 4: (720, 640)},
        "dsq_2160": {1: (1660, 1968), 2: (1440, 1708), 3: (1308, 1552), 4: (1440, 1280)},
        "dsq_ilace": {1: (832, 984), 2: (720, 856), 3: (656, 776), 4: (720, 640)},
        "dci_codes": (1, 2, 3),
        "bug_tail_start": 0x1DFC42,
        "bug_tail_bytes": bytes.fromhex("a9f80600c0eb184000ebd0704008a9f8020004250924cfe7"),
    },
    "zve1_202": {
        "short": "zv",
        "fw_dir": "zve1",
        "design": DESIGNS_DIR / "hdmi32_zv_202.json",
        "words_h": STUDIO_ROOT / "src" / "zve1_202" / "expected_words_hdmi32_zv_202.h",
        "fused_h": STUDIO_ROOT / "src" / "zve1_202" / "expected_fused_cinema_full_zv.h",
        "kit_dir": KITS_DIR / "zve1_202",
        "expected_words": 16,
        "expected_guards": 13,
        "has_15x_trampoline": False,
        "pict_fn": 0x1F5E5C,
        "pict_3args": True,
        "hdmi_fn": 0x1F6250,
        "vt": {"dsq": 0x778, "asp1": 0x4A8, "asp2": 0x468, "str": 0x6A8},
        "dsq_1080": {1: (832, 984), 2: (720, 640)},
        "dsq_2160": {1: (1660, 1968), 2: (1440, 1280)},
        "dsq_ilace": {1: (832, 984), 2: (720, 640)},
        "dci_codes": (1,),
    },
}


def _cp_bin_path(body_id: str) -> Path:
    return WORKSPACE_ROOT / "firmwares" / BODIES[body_id]["fw_dir"] / "ghidra_targets" / ("cpapp-" + "b.bin")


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
            m = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)[Uu]?\s*,\s*(\d+)[Uu]?\s*,\s*\{([^}]+)\}", line)
            if m:
                addr = int(m.group(1), 16)
                ln = int(m.group(2))
                bs = bytes(int(x.strip(), 16) for x in m.group(3).split(","))[:ln]
                guards.append((addr, bs))
    return words, guards


def _xreg(idx: int) -> int:
    return getattr(c64, f"UC_ARM64_REG_X{idx}")


def _new_thumb_uc(img: bytes) -> Any:
    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    cp_size = (len(img) + 0xFFF) & ~0xFFF
    mu.mem_map(LOAD_BASE, cp_size)
    mu.mem_write(LOAD_BASE, img)
    mu.mem_map(0x02000000, 0x00100000)
    return mu


def _run_l16_so_unicorn(so_path: Path, cp_ram: dict[int, bytearray]) -> tuple[str, int, int]:
    """Emulate a LEVEL=16/17 libJit_*.so helper in Unicorn AArch64 against sparse cp_ram."""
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
    state: dict[str, Any] = {"out": bytearray(), "files": {}, "next_fd": 10, "reads": 0, "writes": 0}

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
                ret = (-2) & 0xFFFFFFFFFFFFFFFF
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
        elif nr in (215, 78, 82, 83):  # munmap, readlinkat, fsync, fdatasync
            ret = 0
        else:
            raise AssertionError(f"unexpected AArch64 syscall {nr}")
        uc_inst.reg_write(_xreg(0), ret)

    mu.hook_add(uc.UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(uc.UC_HOOK_INTR, hook_intr)
    mu.reg_write(c64.UC_ARM64_REG_SP, STACK + 0xF0000)
    mu.reg_write(c64.UC_ARM64_REG_X30, STOP)
    mu.emu_start(ctor, STOP, count=2_000_000)
    assert mu.reg_read(c64.UC_ARM64_REG_PC) == STOP
    return state["out"].decode("utf8", "replace"), state["reads"], state["writes"]


class TestHdmi32DesqueezeRegression(unittest.TestCase):
    def test_design_header_fused_and_kit_parity(self) -> None:
        """Pure-stdlib structural audit across all 5 hdmi32 bodies (runs in strict CI)."""
        for body_id, cfg in BODIES.items():
            with self.subTest(body=body_id):
                doc = json.loads(cfg["design"].read_text(encoding="utf8"))
                self.assertIs(doc["persistent_writes"], False)

                words, guards = _parse_words_h(cfg["words_h"])
                self.assertEqual(len(words), cfg["expected_words"])
                self.assertEqual(len(guards), cfg["expected_guards"])

                # Exact and 4B-aligned word guard non-overlap + <= 16 B guard cap.
                word_map = {a: (st, ch) for a, st, ch in words}
                for a, st, ch in words:
                    self.assertEqual(a % 4, 0)
                    self.assertNotEqual(st, ch)
                for ga, gb in guards:
                    self.assertTrue(1 <= len(gb) <= 16)
                    for a in word_map:
                        self.assertTrue(ga + len(gb) <= a or a + 4 <= ga, f"{body_id}: guard {ga:#x} hits word {a:#x}")

                # Verify every JSON patch byte matches stock/changed words in expected_words_hdmi32_*.h.
                for p in doc["patches"]:
                    ram = int(p["ram_address"], 16)
                    old_b = bytes.fromhex(p["old"])
                    new_b = bytes.fromhex(p["new"])
                    self.assertEqual(len(old_b), p["length"])
                    self.assertEqual(len(new_b), p["length"])
                    self.assertNotEqual(old_b, new_b)
                    for i, (ob, nb) in enumerate(zip(old_b, new_b)):
                        waddr = (ram + i) & ~3
                        off = (ram + i) & 3
                        self.assertIn(waddr, word_map, f"{body_id}: missing word {waddr:#x} for {p['id']}")
                        st_w, ch_w = word_map[waddr]
                        self.assertEqual(st_w[off], ob, f"{body_id}: stock byte mismatch at {ram + i:#x}")
                        self.assertEqual(ch_w[off], nb, f"{body_id}: patched byte mismatch at {ram + i:#x}")

                # Verify every JSON guard appears verbatim in expected_words_hdmi32_*.h.
                self.assertEqual(
                    [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in doc["guards"]],
                    guards,
                )

                # Verify expected_fused_cinema_full_*.h embeds every updated hdmi32 word and guard.
                fused_words, fused_guards = _parse_words_h(cfg["fused_h"])
                fused_word_map = {a: (st, ch) for a, st, ch in fused_words}
                for a, st, ch in words:
                    self.assertIn(a, fused_word_map, f"{body_id}: fused header missing hdmi32 word {a:#x}")
                    self.assertEqual(fused_word_map[a], (st, ch), f"{body_id}: fused word mismatch at {a:#x}")
                for ga, gb in guards:
                    # Every guard byte must be covered by fused ram_guards (possibly merged/split).
                    covered = bytearray()
                    for fga, fgb in fused_guards:
                        if fga <= ga and ga + len(gb) <= fga + len(fgb):
                            covered = bytearray(fgb[ga - fga : ga - fga + len(gb)])
                            break
                    self.assertEqual(bytes(covered), gb, f"{body_id}: fused guard missing {ga:#x}")

                # Verify manifest SHA-256, <= 65,520 B bound, and zero R_AARCH64_ABS* relocs on H16/H17/F19/F20.
                man = json.loads((cfg["kit_dir"] / "manifest.json").read_text(encoding="utf8"))
                for step in ("H16", "H17", "F19", "F20"):
                    entry = man["steps"][step]
                    so_p = cfg["kit_dir"] / entry["file"]
                    raw = so_p.read_bytes()
                    self.assertEqual(len(raw), entry["size"])
                    self.assertLessEqual(len(raw), MAX_SO_BYTES)
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), entry["sha256"])
                    reloc_guard.assert_no_abs_relocs(so_p)

                # Bodies with the 1.5x trampoline must have the bic compaction + b #pop epilogue jump.
                by_id = {p["id"]: p for p in doc["patches"]}
                if cfg["has_15x_trampoline"]:
                    self.assertIn("HDMI-hdsq-ilace-b", by_id)
                    self.assertEqual(by_id["HDMI-hdsq-ilace-b"]["old"], "0ae0")
                    self.assertEqual(by_id["HDMI-hdsq-ilace-b"]["new"], "09e0")
                    self.assertTrue(by_id["HDMI-hdsq-tail-1"]["new"].startswith("20f00300"))
                    self.assertEqual(by_id["HDMI-hdsq-tail-2"]["new"][12:16], "02e0")

    def test_fx3a_202_matches_fx3_702_zero_delta(self) -> None:
        """FX3A 2.02 shares exact 0-delta hdmi32 patch/guard layout with FX3 7.02."""
        d_fx3 = json.loads(BODIES["fx3_702"]["design"].read_text(encoding="utf8"))
        d_fx3a = json.loads(BODIES["fx3a_202"]["design"].read_text(encoding="utf8"))
        self.assertEqual(d_fx3["patches"], d_fx3a["patches"])
        self.assertEqual(d_fx3["guards"], d_fx3a["guards"])
        self.assertEqual(
            _parse_words_h(BODIES["fx3_702"]["words_h"]),
            _parse_words_h(BODIES["fx3a_202"]["words_h"]),
        )

    @unittest.skipUnless(HAS_CAPSTONE, "capstone not installed")
    def test_capstone_thumb2_boundaries_and_disasm(self) -> None:
        """Every hdmi32 code patch must align cleanly on Thumb-2 instruction boundaries."""
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        for body_id, cfg in BODIES.items():
            with self.subTest(body=body_id):
                doc = json.loads(cfg["design"].read_text(encoding="utf8"))
                for p in doc["patches"]:
                    if not p.get("code"):
                        continue
                    ram = int(p["ram_address"], 16)
                    ob = bytes.fromhex(p["old"])
                    nb = bytes.fromhex(p["new"])
                    old_ins = list(md.disasm(ob, ram))
                    new_ins = list(md.disasm(nb, ram))
                    self.assertEqual(sum(i.size for i in old_ins), len(ob), f"{body_id}:{p['id']} old split")
                    self.assertEqual(sum(i.size for i in new_ins), len(nb), f"{body_id}:{p['id']} new split")
                    self.assertEqual("; ".join(f"{i.mnemonic} {i.op_str}".strip() for i in old_ins), p["old_asm"])
                    self.assertEqual("; ".join(f"{i.mnemonic} {i.op_str}".strip() for i in new_ins), p["new_asm"])

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_h16_h17_apply_idempotent_putback_and_guard_refusal(self) -> None:
        """Emulate H16/H17 libJit helpers in AArch64 Unicorn on sparse RAM for all 5 bodies."""
        for body_id, cfg in BODIES.items():
            with self.subTest(body=body_id):
                words, guards = _parse_words_h(cfg["words_h"])
                man = json.loads((cfg["kit_dir"] / "manifest.json").read_text(encoding="utf8"))
                h16_so = cfg["kit_dir"] / man["steps"]["H16"]["file"]
                h17_so = cfg["kit_dir"] / man["steps"]["H17"]["file"]

                # Seed sparse CP RAM with stock words and exact guard bytes.
                cp_ram: dict[int, bytearray] = {}
                for ga, gb in guards:
                    for i, b in enumerate(gb):
                        a = ga + i
                        cp_ram.setdefault(a & ~0xFFF, bytearray(0x1000))[a & 0xFFF] = b
                for wa, st, _ch in words:
                    cp_ram.setdefault(wa & ~0xFFF, bytearray(0x1000))[wa & 0xFFF : (wa & 0xFFF) + 4] = st

                # 1. Apply H16: writes all words.
                out1, _r1, w1 = _run_l16_so_unicorn(h16_so, cp_ram)
                self.assertIn("DONE: every site holds the target bytes (apply)", out1)
                self.assertEqual(w1, len(words))
                for wa, _st, ch in words:
                    self.assertEqual(bytes(cp_ram[wa & ~0xFFF][wa & 0xFFF : (wa & 0xFFF) + 4]), ch)

                # 2. Idempotent re-apply H16: 0 writes.
                out2, _r2, w2 = _run_l16_so_unicorn(h16_so, cp_ram)
                self.assertIn("NOTHING TO DO: every site already holds the target bytes", out2)
                self.assertEqual(w2, 0)

                # 3. Put back H17: restores stock.
                out3, _r3, w3 = _run_l16_so_unicorn(h17_so, cp_ram)
                self.assertIn("DONE: every site holds the target bytes (put back)", out3)
                self.assertEqual(w3, len(words))
                for wa, st, _ch in words:
                    self.assertEqual(bytes(cp_ram[wa & ~0xFFF][wa & 0xFFF : (wa & 0xFFF) + 4]), st)

                # 4. Corrupt last guard byte: H16 must refuse with 0 writes.
                ga0, _gb0 = guards[-1]
                cp_ram[ga0 & ~0xFFF][ga0 & 0xFFF] ^= 0xFF
                out4, _r4, w4 = _run_l16_so_unicorn(h16_so, cp_ram)
                self.assertEqual(w4, 0)
                self.assertNotIn("DONE:", out4)

    def _emu_hdmi_desqueeze(
        self,
        img: bytes,
        cfg: dict[str, Any],
        dsq_code: int,
        asp1: int,
        asp2: int,
        w: int,
        h: int,
        stride_code: int = 0,
        expect_return: bool = True,
    ) -> tuple[tuple[int, int, int, int], bool]:
        mu = _new_thumb_uc(img)
        STUB, VT, OBJ, DSQ_VAL, STOP = 0x02004000, 0x02005000, 0x02005800, 0x02005C00, 0x02006000
        mu.mem_write(STOP, b"\x00\xbf\x00\xbf")
        mu.mem_write(DSQ_VAL, bytes([dsq_code, 0, 0, 0]))
        mu.mem_write(OBJ, struct.pack("<I", VT))
        vt = cfg["vt"]
        mu.mem_write(VT + vt["dsq"], struct.pack("<I", (STUB + 0x00) | 1))
        mu.mem_write(VT + vt["asp1"], struct.pack("<I", (STUB + 0x10) | 1))
        mu.mem_write(VT + vt["asp2"], struct.pack("<I", (STUB + 0x20) | 1))
        mu.mem_write(VT + vt["str"], struct.pack("<I", (STUB + 0x30) | 1))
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
                uc_i.reg_write(c32.UC_ARM_REG_R0, stride_code)

        mu.hook_add(uc.UC_HOOK_CODE, hook, begin=STUB, end=STUB + 0x40)
        sp, out_r = 0x02080000, 0x02081000
        mu.mem_write(out_r, struct.pack("<4H", 0, 0, w, h))
        mu.mem_write(sp, struct.pack("<I", OBJ))
        mu.reg_write(c32.UC_ARM_REG_SP, sp)
        mu.reg_write(c32.UC_ARM_REG_R0, 0)
        mu.reg_write(c32.UC_ARM_REG_R1, 0)
        mu.reg_write(c32.UC_ARM_REG_R2, (h << 16) | w)
        mu.reg_write(c32.UC_ARM_REG_R3, out_r)
        mu.reg_write(c32.UC_ARM_REG_LR, STOP | 1)
        mu.emu_start(cfg["hdmi_fn"] | 1, STOP, count=500)
        returned = mu.reg_read(c32.UC_ARM_REG_PC) == STOP
        if expect_return:
            self.assertTrue(returned, f"hdmi_desqueeze_ratio hung/looped at PC={mu.reg_read(c32.UC_ARM_REG_PC):#x}")
            self.assertEqual(mu.reg_read(c32.UC_ARM_REG_SP), sp, "hdmi_desqueeze_ratio SP unbalanced")
        return struct.unpack("<4H", mu.mem_read(out_r, 8)), returned

    def _emu_picture_ratio(
        self,
        img: bytes,
        cfg: dict[str, Any],
        panel_w: int,
        panel_h: int,
        panel_type: int,
        pic_aspect: int,
        fit_mode: int,
    ) -> tuple[int, int, int, int]:
        mu = _new_thumb_uc(img)
        sp, out_r, stop = 0x02080000, 0x02081000, 0x02090000
        mu.mem_write(stop, b"\x00\xbf\x00\xbf")
        mu.mem_write(out_r, b"\xee" * 8)
        if cfg["pict_3args"]:
            mu.mem_write(sp, struct.pack("<III", fit_mode, 0, out_r))
        else:
            mu.mem_write(sp, struct.pack("<II", fit_mode, out_r))
        mu.reg_write(c32.UC_ARM_REG_SP, sp)
        mu.reg_write(c32.UC_ARM_REG_R0, 0)
        mu.reg_write(c32.UC_ARM_REG_R1, (panel_h << 16) | panel_w)
        mu.reg_write(c32.UC_ARM_REG_R2, panel_type)
        mu.reg_write(c32.UC_ARM_REG_R3, pic_aspect)
        mu.reg_write(c32.UC_ARM_REG_LR, stop | 1)
        mu.emu_start(cfg["pict_fn"] | 1, stop, count=400)
        self.assertEqual(mu.reg_read(c32.UC_ARM_REG_PC), stop, "picture_ratio did not return")
        self.assertEqual(mu.reg_read(c32.UC_ARM_REG_SP), sp, "picture_ratio SP unbalanced")
        return struct.unpack("<4H", mu.mem_read(out_r, 8))

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_thumb2_hdmi_desqueeze_and_picture_ratio_all_unpacked_bodies(self) -> None:
        """Emulate stock, H16, F19 (fused), and negative pre-fix regression on unpacked images."""
        tested = 0
        for body_id, cfg in BODIES.items():
            cp_path = _cp_bin_path(body_id)
            if not cp_path.is_file():
                continue
            tested += 1
            with self.subTest(body=body_id):
                cp_stock = cp_path.read_bytes()
                h_words, _ = _parse_words_h(cfg["words_h"])
                f_words, _ = _parse_words_h(cfg["fused_h"])

                cp_h16 = bytearray(cp_stock)
                for wa, st, ch in h_words:
                    off = wa - LOAD_BASE
                    self.assertEqual(bytes(cp_h16[off : off + 4]), st)
                    cp_h16[off : off + 4] = ch

                # Also verify the fused Cinema Full header (F19) in-image words behave identically.
                cp_f19 = bytearray(cp_stock)
                for wa, st, ch in f_words:
                    off = wa - LOAD_BASE
                    if 0 <= off and off + 4 <= len(cp_f19):
                        self.assertEqual(bytes(cp_f19[off : off + 4]), st)
                        cp_f19[off : off + 4] = ch

                for label, img in (("H16", bytes(cp_h16)), ("F19", bytes(cp_f19))):
                    # 1. hdmi_desqueeze_ratio: 1080p, 2160p, interlaced (stride=8), DCI 17:9, invalid code.
                    for dsq, (exp_st, exp_nw) in cfg["dsq_1080"].items():
                        r_st, _ = self._emu_hdmi_desqueeze(cp_stock, cfg, dsq, 10, 2, 1920, 1080, 0)
                        r_nw, _ = self._emu_hdmi_desqueeze(img, cfg, dsq, 10, 2, 1920, 1080, 0)
                        self.assertEqual(r_st[3], exp_st, (body_id, label, "stock 1080p", dsq, r_st))
                        self.assertEqual(r_nw[3], exp_nw, (body_id, label, "new 1080p", dsq, r_nw))
                        self.assertEqual(r_nw[1], (1080 - exp_nw) >> 1)

                    for dsq, (exp_st, exp_nw) in cfg["dsq_2160"].items():
                        r_st, _ = self._emu_hdmi_desqueeze(cp_stock, cfg, dsq, 10, 2, 3840, 2160, 0)
                        r_nw, _ = self._emu_hdmi_desqueeze(img, cfg, dsq, 10, 2, 3840, 2160, 0)
                        self.assertEqual(r_st[3], exp_st, (body_id, label, "stock 2160p", dsq, r_st))
                        self.assertEqual(r_nw[3], exp_nw, (body_id, label, "new 2160p", dsq, r_nw))
                        self.assertEqual(r_nw[1], (2160 - exp_nw) >> 1)

                    for dsq, (exp_st, exp_nw) in cfg["dsq_ilace"].items():
                        r_st, _ = self._emu_hdmi_desqueeze(cp_stock, cfg, dsq, 10, 2, 1920, 1080, 8)
                        r_nw, _ = self._emu_hdmi_desqueeze(img, cfg, dsq, 10, 2, 1920, 1080, 8)
                        self.assertEqual(r_st[3], exp_st, (body_id, label, "stock ilace", dsq, r_st))
                        self.assertEqual(r_nw[3], exp_nw, (body_id, label, "new ilace", dsq, r_nw))
                        self.assertEqual(r_nw[1], (1080 - exp_nw) >> 1)

                    for dsq in cfg["dci_codes"]:
                        r_st, _ = self._emu_hdmi_desqueeze(cp_stock, cfg, dsq, 10, 5, 1920, 1080, 0)
                        r_nw, _ = self._emu_hdmi_desqueeze(img, cfg, dsq, 10, 5, 1920, 1080, 0)
                        self.assertEqual(r_nw, r_st, (body_id, label, "DCI 17:9", dsq))

                    r_inv, _ = self._emu_hdmi_desqueeze(img, cfg, 0, 10, 2, 1920, 1080, 0)
                    self.assertEqual(r_inv, (0, 0, 1920, 1080))

                    # 2. picture_ratio: 16:9 HDMI -> 3:2 pillarbox (1620x1080 / 3240x2160); overflow & invalid unchanged.
                    self.assertEqual(self._emu_picture_ratio(cp_stock, cfg, 1920, 1080, 2, 2, 0), (0, 0, 1920, 1080))
                    self.assertEqual(self._emu_picture_ratio(img, cfg, 1920, 1080, 2, 2, 0), (150, 0, 1620, 1080))
                    self.assertEqual(self._emu_picture_ratio(img, cfg, 3840, 2160, 2, 2, 0), (300, 0, 3240, 2160))
                    self.assertEqual(self._emu_picture_ratio(img, cfg, 1920, 1080, 2, 6, 0), (0, 0, 1920, 1080))
                    self.assertEqual(self._emu_picture_ratio(img, cfg, 800, 600, 2, 2, 2), (0, 0, 800, 600))

                # 3. Negative regression proof: pre-fix compacted tail (missing b #epilogue) hangs in loop.
                if cfg["has_15x_trampoline"]:
                    cp_bug = bytearray(cp_stock)
                    for wa, _st, ch in h_words:
                        cp_bug[wa - LOAD_BASE : wa - LOAD_BASE + 4] = ch
                    # Restore pre-fix tail bytes (no bic compaction, no b #pop before 1.5x trampoline).
                    doc = json.loads(cfg["design"].read_text(encoding="utf8"))
                    by_id = {p["id"]: p for p in doc["patches"]}
                    for pid in ("HDMI-hdsq-ilace-b", "HDMI-hdsq-tail-1", "HDMI-hdsq-tail-2"):
                        p = by_id[pid]
                        off = int(p["file_off"], 16)
                        cp_bug[off : off + p["length"]] = bytes.fromhex(p["old"])
                    b_off = cfg["bug_tail_start"] - LOAD_BASE
                    b_seq = cfg["bug_tail_bytes"]
                    cp_bug[b_off : b_off + len(b_seq)] = b_seq
                    _rect_bug, returned_bug = self._emu_hdmi_desqueeze(
                        bytes(cp_bug), cfg, 1, 10, 2, 1920, 1080, 0, expect_return=False
                    )
                    self.assertFalse(returned_bug, f"{body_id}: expected pre-fix fallthrough sequence to hang")

        if tested == 0:
            self.skipTest("no unpacked firmware images present in sibling firmwares/ directory")


if __name__ == "__main__":
    unittest.main()

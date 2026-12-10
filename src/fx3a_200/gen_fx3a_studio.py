#!/usr/bin/env python3
"""Clean-room generator for ILME-FX3A 2.00 (fx3a_200) designs and C headers.

Derives and verifies all offsets directly from firmwares/fx3a/ghidra_targets/
using FX3 7.02 (fx3_702) structural baselines where sections are shared,
re-assembles Thumb-2 CP-cave and AArch64 MPR-cave trampolines cleanly with
Capstone roundtrip verification, enforces <= 16 B guard caps and cross-pack
non-overlap, and writes:
  - designs/*fx3a_200*.json (13 design JSONs)
  - src/fx3a_200/expected_*.h (19 C headers)
  - src/fx3a_200/fx3a_expected.{h,json}
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_ARCH_ARM64, CS_MODE_ARM, CS_MODE_THUMB, Cs

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
WORKSPACE_ROOT = Path(os.environ.get("STUDIO_WS_ROOT") or str(STUDIO_ROOT.parent))

FW_DIR = Path(os.environ.get("SONY_FW_DIR", str(WORKSPACE_ROOT / "firmwares/fx3a/ghidra_targets")))
FX3_FW_DIR = WORKSPACE_ROOT / "firmwares/fx3/ghidra_targets"
DESIGNS_DIR = Path(os.environ.get("STUDIO_DESIGNS_DIR", str(STUDIO_ROOT / "designs")))
UPSTREAM_FX3A_LCD = WORKSPACE_ROOT / "fx3a-open-gate-test/windows/tools/modding/designs/lcd32dsq_fx3a_200.json"

BASE = 0x108000
LABEL = "fx3aread_v1"
CAMERA = "ILME-FX3A (FX3A), firmware 2.00"
VERSION_TXT = "39181_03.2025080201"
CP_LO, CP_HI = 0xC0000, 0x2100000
AVCAM_PHYS, AVCAM_RESERVE = 0x401000000, "@0x401000000"

ID_FILES = {
    "/libmpr.so": "libmpr.so",
    "/libsencore.so": "libsencore.so",
    "/libJiritsu.so": "libJiritsu.so",
}
ID_PAGES = (0x128000, 0x4A8000, 0x857000, 0xAEB000)

# FX3A av-cam.bin is byte-identical to FX3 7.02; libmpr.so shifts by verified section deltas.
UNIT, CLIP, DESC = 0x395068, 0x39335C, 0x395108
NDESC, PROFILES = 689, ((0x3AD498, 373), (0x3C4A98, 316))
COMB = 0x2C7418  # FX3 0x2CB108 - 0x3CF0

DUMP_RANGES = (
    ("shadow", 0xFF4000, 2),
    ("matrix", 0xF09000, 3),
    ("sizetable", 0x13C3000, 1),
    ("records", 0x1FDD000, 4),
    ("kprint", 0xE0000, 32),
    ("bootlog", 0xC0000, 8),
    ("context", 0x117B000, 5),
    ("resizework", 0x118E000, 1),
    ("resizestate", 0x13D5000, 5),
    ("wbuf", 0x1172000, 3),
    ("display", 0x1DF000, 1),
    ("crop", 0x5FA000, 1),
    ("frametab", 0xD2E000, 1),
    ("paneltype", 0x1490000, 1),
    ("desqueeze", 0x10A8000, 1),
)


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def c_bytes(b: bytes) -> str:
    return "{" + ",".join(str(x) for x in b) + "}"


def h16(b: bytes) -> str:
    return hx(b.ljust(16, b"\x00"))


def write_utf8_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf8", newline="\n") as f:
        f.write(text)


def write_json(path: Path, obj: dict) -> None:
    write_utf8_lf(path, json.dumps(obj, indent=2) + "\n")


# ------------------------------------------------------------------ Thumb-2 & AArch64 minimal assemblers

def t2_bw(src: int, dst: int) -> bytes:
    """Encode unconditional Thumb-2 32-bit B.W (T4 encoding)."""
    off = dst - (src + 4)
    assert (off & 1) == 0 and -16777216 <= off <= 16777214, f"B.W out of range: 0x{src:x}->0x{dst:x}"
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (~i1 ^ s) & 1
    j2 = (~i2 ^ s) & 1
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def t2_beq_16(src: int, dst: int) -> bytes:
    """Encode 16-bit Thumb B.EQ (T1 encoding)."""
    off = dst - (src + 4)
    assert (off & 1) == 0 and -256 <= off <= 254, f"B.EQ T1 out of range: 0x{src:x}->0x{dst:x}"
    return struct.pack("<H", 0xD000 | ((off >> 1) & 0xFF))


def t2_bne_16(src: int, dst: int) -> bytes:
    off = dst - (src + 4)
    assert (off & 1) == 0 and -256 <= off <= 254
    return struct.pack("<H", 0xD100 | ((off >> 1) & 0xFF))


def t2_movw(rd: int, imm16: int) -> bytes:
    i = (imm16 >> 11) & 1
    imm4 = (imm16 >> 12) & 0xF
    imm3 = (imm16 >> 8) & 0x7
    imm8 = imm16 & 0xFF
    hw1 = 0xF240 | (i << 10) | imm4
    hw2 = (imm3 << 12) | (rd << 8) | imm8
    return struct.pack("<HH", hw1, hw2)


def t2_movt(rd: int, imm16: int) -> bytes:
    i = (imm16 >> 11) & 1
    imm4 = (imm16 >> 12) & 0xF
    imm3 = (imm16 >> 8) & 0x7
    imm8 = imm16 & 0xFF
    hw1 = 0xF2C0 | (i << 10) | imm4
    hw2 = (imm3 << 12) | (rd << 8) | imm8
    return struct.pack("<HH", hw1, hw2)


def t2_cmp_w(rn: int, imm12: int) -> bytes:
    """Thumb-2 CMP.W Rn, #imm12 (modified immediate for constants <= 0xfff when 12-bit/rot fits)."""
    if imm12 <= 0xFF:
        imm = imm12
    else:
        # Find 8-bit shifted encoding in T2 modified immediate
        found = None
        for r in range(8, 32):
            v = ((imm12 << r) | (imm12 >> (32 - r))) & 0xFFFFFFFF
            if 0x80 <= v <= 0xFF:
                imm = (r << 7) | (v & 0x7F)
                found = imm
                break
        if found is None:
            raise ValueError(f"Unsupported T2 imm12: 0x{imm12:x}")
        imm = found
    i = (imm >> 11) & 1
    imm3 = (imm >> 8) & 0x7
    imm8 = imm & 0xFF
    hw1 = 0xF1B0 | (i << 10) | rn
    hw2 = (imm3 << 12) | 0x0F00 | imm8
    return struct.pack("<HH", hw1, hw2)


def a64_b(src: int, dst: int) -> bytes:
    off = dst - src
    assert (off & 3) == 0 and -(1 << 27) <= off < (1 << 27)
    return struct.pack("<I", 0x14000000 | ((off >> 2) & 0x3FFFFFF))


def a64_bcond(src: int, dst: int, cond: int) -> bytes:
    off = dst - src
    assert (off & 3) == 0 and -(1 << 20) <= off < (1 << 20)
    return struct.pack("<I", 0x54000000 | (((off >> 2) & 0x7FFFF) << 5) | cond)


def a64_cbz(src: int, dst: int, rt: int, is64: int = 0) -> bytes:
    off = dst - src
    assert (off & 3) == 0 and -(1 << 20) <= off < (1 << 20)
    return struct.pack("<I", (is64 << 31) | 0x34000000 | (((off >> 2) & 0x7FFFF) << 5) | rt)


def a64_movz(rd: int, imm16: int, shift: int = 0) -> bytes:
    assert shift in (0, 16)
    hw = shift // 16
    return struct.pack("<I", 0x52800000 | (hw << 21) | (imm16 << 5) | rd)


# ------------------------------------------------------------------ Relocation helpers

def cp_delta(ram: int) -> int:
    if 0x1DF000 <= ram < 0x1E0000:
        return -0x8
    if 0x400000 <= ram < 0x420000:
        return -0x8
    if 0x5FA000 <= ram < 0x5FB000:
        return -0x20
    raise ValueError(f"Unmapped FX3A cpapp delta for 0x{ram:x}")


def lm_delta(off: int) -> int:
    if off == 0 or off < 0x80000:
        return 0
    if off < 0x100000:
        return -0x19C
    if off < 0x120000:
        return -0x14AC
    if off < 0x221000:
        return -0x19B8
    if off < 0x240000:
        return -0x1AAC
    if off < 0x260000:
        return -0x1CF0
    return -0x3CF0


def check_libmpr_pt_load0(lm: bytes, entries: list[tuple[int, int, bytes, bytes]]) -> None:
    phoff = struct.unpack_from("<Q", lm, 0x20)[0]
    phentsize, phnum = struct.unpack_from("<HH", lm, 0x36)
    load0 = next(
        struct.unpack_from("<IIQQQQQQ", lm, phoff + k * phentsize)
        for k in range(phnum)
        if struct.unpack_from("<I", lm, phoff + k * phentsize)[0] == 1
    )
    assert load0[2] == 0 and load0[3] == 0
    max_end = max(a + len(o) for a, _, o, _ in entries)
    assert max_end <= load0[5], f"libmpr entry 0x{max_end:x} exceeds PT_LOAD[0] filesz 0x{load0[5]:x}"


# ------------------------------------------------------------------ Design Builders

def build_design_ogsq(cp: bytes) -> dict:
    src = json.loads((DESIGNS_DIR / "ogsq_fx3_v2.json").read_text(encoding="utf8"))
    for p in src["patches"]:
        a = int(p["addr"], 16)
        old = bytes.fromhex(p["old"])
        assert cp[a - BASE : a - BASE + len(old)] == old, f"ogsq mismatch at 0x{a:x}"
    out = dict(src)
    out["design"] = "ogsq_fx3a_200"
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["artifact_sha256"] = hashlib.sha256(cp).hexdigest()
    out["persistent_writes"] = False
    write_json(DESIGNS_DIR / "ogsq_fx3a_200.json", out)
    return out


def build_design_outsz(cp: bytes) -> dict:
    # Verified in FX3A cpapp-b.bin at 0x4008e4 (builds table at 0x13c3190 in coprocessor BSS)
    fn = cp[0x4008E4 - BASE : 0x400998 - BASE]
    assert b"\x43\xf2\x44\x10" not in fn  # 0x400908 has movw r4, #0x3144; movt r4, #0x13c
    assert cp[0x400908 - BASE : 0x400916 - BASE] == bytes.fromhex("43f24414294604223346c0f23c14")
    out = {
        "schema_version": 1,
        "design": "outsz2560_fx3a_200",
        "build": "fx3a_200",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "kind": "ram_words",
        "persistent_writes": False,
        "title": "Output size of the stock 4K movie request: 3840 x 2160 -> 3840 x 2560 (size class 3, second entry)",
        "emulated_image_sha256": hashlib.sha256(cp).hexdigest(),
        "sites": [
            {
                "ram_address": "0x13c31c8",
                "old": "000f7008",
                "new": "000f000a",
                "what": "size class 3, second entry: width, height",
            }
        ],
        "guards": [
            {
                "ram_address": "0x13c31c0",
                "bytes": "000f70083e040000",
                "what": "size class 3, first entry and raw write buffer id 0x43e",
            },
            {
                "ram_address": "0x13c31cc",
                "bytes": "d9020000",
                "what": "output buffer memory id 0x2d9",
            },
        ],
        "emulated": {
            "function": "0x4008e4",
            "table": "0x13c3190",
        },
    }
    write_json(DESIGNS_DIR / "outsz2560_fx3a_200.json", out)
    return out


def build_design_lcd32(cp: bytes) -> dict:
    lcd_src_path = UPSTREAM_FX3A_LCD if UPSTREAM_FX3A_LCD.is_file() else (DESIGNS_DIR / "lcd32dsq_fx3a_200.json")
    src = json.loads(lcd_src_path.read_text(encoding="utf8"))
    assert src["artifact_sha256"] == hashlib.sha256(cp).hexdigest()
    for s in src["sites"]:
        a = int(s["ram_address"], 16)
        old = bytes.fromhex(s["old"])
        assert len(old) == 4 and cp[a - BASE : a - BASE + 4] == old
    for g in src["guards"]:
        a = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and cp[a - BASE : a - BASE + len(gb)] == gb
    out = dict(src)
    out["version_txt"] = VERSION_TXT
    out["persistent_writes"] = False
    write_json(DESIGNS_DIR / "lcd32dsq_fx3a_200.json", out)
    return out


def build_design_hdmi32(cp: bytes, lcd_d: dict) -> dict:
    src = json.loads((DESIGNS_DIR / "hdmi32_fx3_702.json").read_text(encoding="utf8"))
    lcd_addrs = {int(s["ram_address"], 16) for s in lcd_d["sites"]}
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    patches = []
    for p in src["patches"]:
        ram = int(p["ram_address"], 16) + cp_delta(int(p["ram_address"], 16))
        old = bytes.fromhex(p["old"])
        new = bytes.fromhex(p["new"])
        assert cp[ram - BASE : ram - BASE + len(old)] == old
        assert (ram & ~3) not in lcd_addrs
        np = dict(p)
        np["ram_address"] = f"0x{ram:x}"
        np["file_off"] = f"0x{ram - BASE:x}"
        if np.get("code"):
            np["old_asm"] = "; ".join(f"{i.mnemonic} {i.op_str}".strip() for i in md.disasm(old, ram))
            np["new_asm"] = "; ".join(f"{i.mnemonic} {i.op_str}".strip() for i in md.disasm(new, ram))
        patches.append(np)
    guards = []
    for g in src["guards"]:
        ram = int(g["ram_address"], 16) + cp_delta(int(g["ram_address"], 16))
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and cp[ram - BASE : ram - BASE + len(gb)] == gb
        ng = dict(g)
        ng["ram_address"] = f"0x{ram:x}"
        ng["file_off"] = f"0x{ram - BASE:x}"
        guards.append(ng)
    out = dict(src)
    out["design"] = "hdmi32_fx3a_200"
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["artifact_sha256"] = {"cpapp-b.bin": hashlib.sha256(cp).hexdigest()}
    out["patches"] = patches
    out["guards"] = guards
    write_json(DESIGNS_DIR / "hdmi32_fx3a_200.json", out)
    return out


def build_design_ogfile(av: bytes, lm: bytes) -> dict:
    src = json.loads((DESIGNS_DIR / "ogfile2560_hs_s_fx3_v1.json").read_text(encoding="utf8"))
    patches = []
    for p in src["patches"]:
        np = dict(p)
        off = int(p["file_off"], 16)
        old = bytes.fromhex(p["old"])
        if p["binary"] == "av-cam.bin":
            assert av[off : off + len(old)] == old
        else:
            noff = off + lm_delta(off)
            assert lm[noff : noff + len(old)] == old
            np["file_off"] = f"0x{noff:x}"
            if "va" in np:
                np["va"] = f"0x{noff:x}"
        patches.append(np)
    out = dict(src)
    out["design"] = "ogfile2560_hs_s_fx3a_200"
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["artifact_sha256"] = {
        "av-cam.bin": hashlib.sha256(av).hexdigest(),
        "libmpr.so": hashlib.sha256(lm).hexdigest(),
    }
    out["patches"] = patches
    write_json(DESIGNS_DIR / "ogfile2560_hs_s_fx3a_200.json", out)
    return out


def build_design_mp4(lm: bytes) -> dict:
    src = json.loads((DESIGNS_DIR / "mp4_3x2_fx3_702.json").read_text(encoding="utf8"))
    patches = []
    for p in src["patches"]:
        off = int(p["file_off"], 16) + lm_delta(int(p["file_off"], 16))
        old = bytes.fromhex(p["old"])
        assert lm[off : off + len(old)] == old, f"mp4 mismatch {p['kind']} at 0x{off:x}"
        np = dict(p)
        np["file_off"] = f"0x{off:x}"
        np["va"] = f"0x{off:x}"
        patches.append(np)
    guards = []
    for g in src["guards"]:
        off = int(g["file_off"], 16) + lm_delta(int(g["file_off"], 16))
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and lm[off : off + len(gb)] == gb
        ng = dict(g)
        ng["file_off"] = f"0x{off:x}"
        ng["va"] = f"0x{off:x}"
        guards.append(ng)
    out = dict(src)
    out["design"] = "mp4_3x2_fx3a_200"
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["artifact_sha256"] = {"libmpr.so": hashlib.sha256(lm).hexdigest()}
    out["patches"] = patches
    out["guards"] = guards
    write_json(DESIGNS_DIR / "mp4_3x2_fx3a_200.json", out)
    return out


def build_design_avcam_clone(av: bytes, src_name: str, dst_name: str, lm: bytes | None = None) -> dict:
    src = json.loads((DESIGNS_DIR / src_name).read_text(encoding="utf8"))
    patches = []
    for p in src["patches"]:
        np = dict(p)
        off = int(p["file_off"], 16)
        old = bytes.fromhex(p["old"])
        if p["binary"] == "av-cam.bin":
            assert av[off : off + len(old)] == old
        else:
            assert lm is not None
            noff = off + lm_delta(off)
            assert lm[noff : noff + len(old)] == old
            np["file_off"] = f"0x{noff:x}"
            if "va" in np:
                np["va"] = f"0x{noff:x}"
        patches.append(np)
    guards = []
    for g in src["guards"]:
        ng = dict(g)
        off = int(g["file_off"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16
        if g["binary"] == "av-cam.bin":
            assert av[off : off + len(gb)] == gb
        else:
            assert lm is not None
            noff = off + lm_delta(off)
            assert lm[noff : noff + len(gb)] == gb
            ng["file_off"] = f"0x{noff:x}"
            if "va" in ng:
                ng["va"] = f"0x{noff:x}"
        guards.append(ng)
    out = dict(src)
    out["design"] = dst_name.replace(".json", "")
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    art = {"av-cam.bin": hashlib.sha256(av).hexdigest()}
    if lm is not None:
        art["libmpr.so"] = hashlib.sha256(lm).hexdigest()
    out["artifact_sha256"] = art
    out["patches"] = patches
    out["guards"] = guards
    write_json(DESIGNS_DIR / dst_name, out)
    return out


def _assemble_r16_cp_cave() -> bytes:
    """Re-assemble FX3A R16 CP-cave (176 B at 0xACAC00) targeting FX3A -0x8 return targets."""
    base = 0xACAC00
    buf = bytearray()
    # Entry 1 (size3 @ +0x00 -> 0x41c280): read target drive mode directly from [r6]
    # ldr r0,[r6]; nop*5; ubfx r0,r0,#0,#13
    # cmp.w r0,#0x8c0; beq +0x28; cmp.w r0,#0x820; beq +0x28
    # movw r0,#0xf00; movt r0,#0x870; b.w 0x41c280
    # +0x28: movw r0,#0xf00; movt r0,#0xa00; b.w 0x41c280
    buf += bytes.fromhex("306800bf00bf00bf00bf00bf") + bytes.fromhex("c0f30c00")
    buf += t2_cmp_w(0, 0x8C0) + t2_beq_16(base + len(buf) + 4, base + 0x28)
    buf += t2_cmp_w(0, 0x820) + t2_beq_16(base + len(buf) + 4, base + 0x28)
    buf += t2_movw(0, 0xF00) + t2_movt(0, 0x870) + t2_bw(base + len(buf) + 8, 0x41C280)
    assert len(buf) == 0x28
    buf += t2_movw(0, 0xF00) + t2_movt(0, 0xA00) + t2_bw(base + len(buf) + 8, 0x41C280)
    assert len(buf) == 0x34

    # Entry 2 (pict-ratio @ +0x34 -> 0x1df7c8): Imager + 0x530 (0x127b520)
    e2 = len(buf)
    buf += t2_movw(0, 0xB520) + t2_movt(0, 0x127) + bytes.fromhex("b0f80000c0f30c00")
    buf += t2_cmp_w(0, 0x8C0) + t2_beq_16(base + len(buf) + 4, base + e2 + 0x26)
    buf += t2_cmp_w(0, 0x820) + t2_beq_16(base + len(buf) + 4, base + e2 + 0x26)
    buf += bytes.fromhex("4ff0090e1020") + t2_bw(base + len(buf) + 6, 0x1DF7C8)
    assert len(buf) == e2 + 0x26
    buf += bytes.fromhex("4ff0020e0320") + t2_bw(base + len(buf) + 6, 0x1DF7C8)
    assert len(buf) == 0x64

    # Entry 3 (hdmi-pict @ +0x64 -> 0x1df842 / 0x1df7d2): Imager + 0x530 (0x127b520)
    e3 = len(buf)
    buf += bytes.fromhex("022a") + t2_bne_16(base + len(buf) + 2, base + e3 + 0x24)
    buf += bytes.fromhex("002b") + t2_bne_16(base + len(buf) + 2, base + e3 + 0x24)
    buf += t2_movw(0, 0xB520) + t2_movt(0, 0x127) + bytes.fromhex("b0f80000c0f30c00")
    buf += t2_cmp_w(0, 0x8C0) + t2_beq_16(base + len(buf) + 4, base + e3 + 0x34)
    buf += t2_cmp_w(0, 0x820) + t2_beq_16(base + len(buf) + 4, base + e3 + 0x34)
    assert len(buf) == e3 + 0x24
    buf += bytes.fromhex("0020acf80000acf80200080c") + t2_bw(base + len(buf) + 12, 0x1DF842)
    assert len(buf) == e3 + 0x34
    buf += bytes.fromhex("4ff0020e0320") + t2_bw(base + len(buf) + 6, 0x1DF7D2)
    while len(buf) < 176:
        buf += bytes.fromhex("00bf")
    assert len(buf) == 176
    return bytes(buf)


def _relocate_a64_cave(src: bytes, base: int) -> bytes:
    """Relocate every external AArch64 `b` instruction in an MPR-cave using lm_delta."""
    md_a = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    buf = bytearray(src)
    ext_targets: list[int] = []
    for ins in md_a.disasm(src, base):
        if ins.mnemonic == "b":
            tgt = int(ins.op_str.split("#")[-1], 16)
            if tgt < base or tgt >= base + len(src):
                new_tgt = tgt + lm_delta(tgt)
                off = ins.address - base
                buf[off : off + 4] = a64_b(ins.address, new_tgt)
                ext_targets.append(new_tgt)
    assert len(ext_targets) >= 6
    # Verify roundtrip disassembly has exact relocated targets and zero FX3 leftovers
    for ins in md_a.disasm(bytes(buf), base):
        if ins.mnemonic == "b":
            tgt = int(ins.op_str.split("#")[-1], 16)
            assert (base <= tgt < base + len(buf)) or (tgt in ext_targets)
    return bytes(buf)


def _assemble_r19_mpr_cave() -> bytes:
    """Re-assemble FX3A R19 MPR-cave (240 B at 0x6f020) for FX3A libmpr return targets."""
    src = bytes.fromhex(
        "690b4079600f40793f013c71410100541fc02171600000541f002871c1000054896e47b93f0d00710a4081520b0e815240918b1a35890114"
        "690b4079600f40793f013c71410100541fc02171600000541f002871c1000054898a47b93f0d00710a4081520b0e815240918b1ac5890114"
        "ff003c7141010054dfc0217160000054df002871c1000054291840b93f0d00710a4081520b0e815246918b1a06800079b8c30614"
        "891e41b93f0d0071e80000548a6e42796a0000345f7900716800005400408152cc9c0214000e8152ca9c0214"
        "a97740b93f012871e0079f1a64840714"
        "1f2003d51f2003d51f2003d51f2003d5"
    )
    out = _relocate_a64_cave(src, 0x6F020)
    assert len(out) == 240
    return out


def _assemble_k16_cp_cave() -> bytes:
    """Re-assemble FX3A K16 CP-cave (176 B at 0xACAB00) targeting FX3A -0x8 return targets."""
    base = 0xACAB00
    buf = bytearray()
    # Entry 1 (size5 @ +0x00 -> 0x41c280): read target drive mode directly from [r6]
    buf += bytes.fromhex("306800bf00bf00bf00bf00bf") + bytes.fromhex("c0f30c00")
    buf += t2_cmp_w(0, 0xAE0) + t2_beq_16(base + len(buf) + 4, base + 0x26)
    buf += t2_movw(0, 0x3144) + t2_movt(0, 0x13C) + bytes.fromhex("d0f8a400")
    buf += t2_bw(base + len(buf), 0x41C280)
    assert len(buf) == 0x26
    buf += t2_movw(0, 0x780) + t2_movt(0, 0x500) + t2_bw(base + len(buf) + 8, 0x41C280)
    assert len(buf) == 0x32

    # Entry 2 (pict-ratio @ +0x32 -> 0x1df7c8): Imager + 0x530 (0x127b520)
    e2 = len(buf)
    buf += t2_movw(0, 0xB520) + t2_movt(0, 0x127) + bytes.fromhex("b0f80000c0f30c00")
    buf += t2_cmp_w(0, 0xAE0) + t2_beq_16(base + len(buf) + 4, base + e2 + 0x20)
    buf += bytes.fromhex("4ff0090e1020") + t2_bw(base + len(buf) + 6, 0x1DF7C8)
    assert len(buf) == e2 + 0x20
    buf += bytes.fromhex("4ff0020e0320") + t2_bw(base + len(buf) + 6, 0x1DF7C8)
    assert len(buf) == 0x5C

    # Entry 3 (hdmi-pict @ +0x5C -> 0x1df842 / 0x1df7d2): Imager + 0x530 (0x127b520)
    e3 = len(buf)
    buf += bytes.fromhex("022a") + t2_bne_16(base + len(buf) + 2, base + e3 + 0x1E)
    buf += bytes.fromhex("002b") + t2_bne_16(base + len(buf) + 2, base + e3 + 0x1E)
    buf += t2_movw(0, 0xB520) + t2_movt(0, 0x127) + bytes.fromhex("b0f80000c0f30c00")
    buf += t2_cmp_w(0, 0xAE0) + t2_beq_16(base + len(buf) + 4, base + e3 + 0x2E)
    assert len(buf) == e3 + 0x1E
    buf += bytes.fromhex("0020acf80000acf80200080c") + t2_bw(base + len(buf) + 12, 0x1DF842)
    assert len(buf) == e3 + 0x2E
    buf += bytes.fromhex("4ff0020e0320") + t2_bw(base + len(buf) + 6, 0x1DF7D2)
    while len(buf) < 176:
        buf += bytes.fromhex("00bf")
    assert len(buf) == 176
    return bytes(buf)


def _assemble_k19_mpr_cave() -> bytes:
    """Re-assemble FX3A K19 MPR-cave (288 B at 0x6ec00) for FX3A libmpr return targets."""
    src = bytes.fromhex(
        "690b4079600f40793f011e71a10100541fe01071600000541f00147121010054896e47b93f150071a00000543f1d007160000054008780520200001400a080523a8a0114"
        "690b4079600f40793f011e71a10100541fe01071600000541f00147121010054898a47b93f150071a00000543f1d007160000054008780520200001400a08052c78a0114"
        "ff001e7161010054dfe0107160000054df001471e1000054291840b93f150071600000543f1d00714100005406a0805206800079b9c40614"
        "891e41b93f150071600000543f1d0071e10000548a6e42796a0000345ff100716800005400a08052cb9d021400878052c99d0214"
        "a97740b93f011471e0079f1a63850714"
        "41000054dec306141f00147141000054f1c3061408c406141f2003d5"
    )
    out = _relocate_a64_cave(src, 0x6EC00)
    assert len(out) == 288
    return out


def build_design_hfr_fallback(cp: bytes, lm: bytes) -> dict:
    src = json.loads((DESIGNS_DIR / "hfr_fallback_fx3_702.json").read_text(encoding="utf8"))
    cp_cave_new = _assemble_r16_cp_cave()
    lm_cave_new = _assemble_r19_mpr_cave()
    md_t = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    md_a = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    assert len(list(md_t.disasm(cp_cave_new, 0xACAC00))) > 30
    assert len(list(md_a.disasm(lm_cave_new, 0x6F020))) == 60

    patches = []
    for p in src["patches"]:
        np = dict(p)
        if p["binary"] == "cpapp-b.bin":
            if p["id"] == "CP-cave":
                ram = 0xACAC00
                assert all(b == 0 for b in cp[ram - BASE : ram - BASE + 176])
                np["new"] = cp_cave_new.hex()
            else:
                ram = int(p["ram_address"], 16) + cp_delta(int(p["ram_address"], 16))
                old = bytes.fromhex(p["old"])
                assert cp[ram - BASE : ram - BASE + len(old)] == old
                np["ram_address"] = f"0x{ram:x}"
                np["file_off"] = f"0x{ram - BASE:x}"
                target = {"CP-size3": 0xACAC00, "CP-pict-ratio": 0xACAC34, "CP-hdmi-pict": 0xACAC64}[p["id"]]
                pad = b"\x00\xbf" * ((len(old) - 4) // 2)
                np["new"] = (t2_bw(ram, target) + pad).hex()
        else:
            if p["id"] == "MPR-cave":
                off = 0x6F020
                for i in range(0, 240, 24):
                    assert (struct.unpack_from("<Q", lm, off + i + 8)[0] & 0xFFFFFFFF) == 257
                np["old"] = lm[off : off + 240].hex()
                np["new"] = lm_cave_new.hex()
            else:
                off = int(p["file_off"], 16) + lm_delta(int(p["file_off"], 16))
                old = bytes.fromhex(p["old"])
                assert lm[off : off + len(old)] == old
                np["file_off"] = f"0x{off:x}"
                np["va"] = f"0x{off:x}"
                if p["id"] in ("MPR-comb-1", "MPR-comb-2", "MPR-l2-mp4", "MPR-l3-nrt-vline", "MPR-l3-nrt-noasp"):
                    target = {
                        "MPR-comb-1": 0x6F020,
                        "MPR-comb-2": 0x6F058,
                        "MPR-l2-mp4": 0x6F090,
                        "MPR-l3-nrt-vline": 0x6F0C4,
                        "MPR-l3-nrt-noasp": 0x6F0F0,
                    }[p["id"]]
                    np["new"] = a64_b(off, target).hex()
        patches.append(np)

    opt = []
    for p in src.get("optional_sites", []):
        np = dict(p)
        off = int(p["file_off"], 16) + lm_delta(int(p["file_off"], 16))
        old = bytes.fromhex(p["old"])
        assert lm[off : off + len(old)] == old
        np["file_off"] = f"0x{off:x}"
        np["va"] = f"0x{off:x}"
        opt.append(np)

    guards = []
    for g in src["guards"]:
        ng = dict(g)
        if g["binary"] == "cpapp-b.bin":
            ram = int(g["ram_address"], 16)
            if ram in (0xACABF0, 0xACACC0):
                gb = bytes.fromhex(g["bytes"])
            else:
                ram = ram + cp_delta(ram)
                gb = bytes.fromhex(g["bytes"])
            assert 0 < len(gb) <= 16 and cp[ram - BASE : ram - BASE + len(gb)] == gb
            ng["ram_address"] = f"0x{ram:x}"
            ng["file_off"] = f"0x{ram - BASE:x}"
        else:
            off = int(g["file_off"], 16)
            if off in (0x6F010, 0x6F120):
                gb = lm[off : off + 16]
                ng["bytes"] = gb.hex()
            else:
                orig_gb = bytes.fromhex(g["bytes"])
                orig_off = off
                off = off + lm_delta(off)
                if orig_off in (0xD1510, 0xD1780, 0x116490):
                    # PC-relative bl/adrp displacement differs cleanly; verify instruction mnemonics match
                    gb = lm[off : off + len(orig_gb)]
                    assert [i.mnemonic for i in md_a.disasm(orig_gb, orig_off)] == [i.mnemonic for i in md_a.disasm(gb, off)]
                    ng["bytes"] = gb.hex()
                else:
                    gb = orig_gb
                    assert 0 < len(gb) <= 16 and lm[off : off + len(gb)] == gb
            ng["file_off"] = f"0x{off:x}"
            ng["va"] = f"0x{off:x}"
        guards.append(ng)

    out = dict(src)
    out["design"] = "hfr_fallback_fx3a_200"
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["artifact_sha256"] = {
        "cpapp-b.bin": hashlib.sha256(cp).hexdigest(),
        "libmpr.so": hashlib.sha256(lm).hexdigest(),
    }
    out["patches"] = patches
    out["optional_sites"] = opt
    out["guards"] = guards
    write_json(DESIGNS_DIR / "hfr_fallback_fx3a_200.json", out)
    return out


def build_design_fhd60(cp: bytes, av: bytes, lm: bytes) -> dict:
    src = json.loads((DESIGNS_DIR / "og_fhd60_3x2_fx3_702.json").read_text(encoding="utf8"))
    cp_cave_new = _assemble_k16_cp_cave()
    lm_cave_new = _assemble_k19_mpr_cave()
    md_t = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    md_a = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    assert len(list(md_t.disasm(cp_cave_new, 0xACAB00))) > 30
    assert len(list(md_a.disasm(lm_cave_new, 0x6EC00))) == 72

    patches = []
    for p in src["patches"]:
        np = dict(p)
        if p["binary"] == "av-cam.bin":
            off = int(p["file_off"], 16)
            old = bytes.fromhex(p["old"])
            assert av[off : off + len(old)] == old
        elif p["binary"] == "cpapp-b.bin":
            if p["id"] == "CP-cave":
                ram = 0xACAB00
                assert all(b == 0 for b in cp[ram - BASE : ram - BASE + 176])
                np["new"] = cp_cave_new.hex()
            elif p["id"] in ("CP-size5", "CP-pict-ratio", "CP-hdmi-pict"):
                ram = int(p["ram_address"], 16) + cp_delta(int(p["ram_address"], 16))
                old = bytes.fromhex(p["old"])
                assert cp[ram - BASE : ram - BASE + len(old)] == old
                np["ram_address"] = f"0x{ram:x}"
                np["file_off"] = f"0x{ram - BASE:x}"
                target = {"CP-size5": 0xACAB00, "CP-pict-ratio": 0xACAB32, "CP-hdmi-pict": 0xACAB5C}[p["id"]]
                pad = b"\x00\xbf" * ((len(old) - 4) // 2)
                np["new"] = (t2_bw(ram, target) + pad).hex()
            else:
                ram = int(p["ram_address"], 16)
                old = bytes.fromhex(p["old"])
                assert cp[ram - BASE : ram - BASE + len(old)] == old, f"fhd60 cp mismatch {p['id']}"
        else:
            if p["id"] == "MPR-cave":
                off = 0x6EC00
                for i in range(0, 288, 24):
                    assert (struct.unpack_from("<Q", lm, off + i + 8)[0] & 0xFFFFFFFF) == 257
                np["old"] = lm[off : off + 288].hex()
                np["new"] = lm_cave_new.hex()
            else:
                off = int(p["file_off"], 16) + lm_delta(int(p["file_off"], 16))
                old = bytes.fromhex(p["old"])
                assert lm[off : off + len(old)] == old, f"fhd60 lm mismatch {p['id']}"
                np["file_off"] = f"0x{off:x}"
                np["va"] = f"0x{off:x}"
                if p["id"] in ("MPR-comb-1", "MPR-comb-2", "MPR-l2-mp4", "MPR-l3-nrt-vline", "MPR-l3-nrt-noasp"):
                    target = {
                        "MPR-comb-1": 0x6EC00,
                        "MPR-comb-2": 0x6EC44,
                        "MPR-l2-mp4": 0x6EC88,
                        "MPR-l3-nrt-vline": 0x6ECC0,
                        "MPR-l3-nrt-noasp": 0x6ECF4,
                    }[p["id"]]
                    np["new"] = a64_b(off, target).hex()
                elif p["id"] == "L2-lvl-hevc":
                    np["new"] = a64_b(off, 0x6ED04).hex()
        patches.append(np)

    opt = []
    for p in src.get("optional_sites", []):
        np = dict(p)
        ram = 0x4009BC - 0x8  # 0x4009b4: movw r1, #0x295
        old = bytes.fromhex(p["old"])
        assert cp[ram - BASE : ram - BASE + len(old)] == old
        np["ram_address"] = f"0x{ram:x}"
        np["file_off"] = f"0x{ram - BASE:x}"
        opt.append(np)

    guards = []
    for g in src["guards"]:
        ng = dict(g)
        if g["binary"] == "av-cam.bin":
            off = int(g["file_off"], 16)
            gb = bytes.fromhex(g["bytes"])
            assert 0 < len(gb) <= 16 and av[off : off + len(gb)] == gb
        elif g["binary"] == "cpapp-b.bin":
            ram = int(g["ram_address"], 16)
            if 0x1DF000 <= ram < 0x1E0000 or 0x400000 <= ram < 0x420000:
                ram += cp_delta(ram)
            gb = bytes.fromhex(g["bytes"])
            assert 0 < len(gb) <= 16 and cp[ram - BASE : ram - BASE + len(gb)] == gb
            ng["ram_address"] = f"0x{ram:x}"
            ng["file_off"] = f"0x{ram - BASE:x}"
        else:
            off = int(g["file_off"], 16)
            if off in (0x6EBF0, 0x6ED20):
                gb = lm[off : off + 16]
                ng["bytes"] = gb.hex()
            else:
                orig_gb = bytes.fromhex(g["bytes"])
                orig_off = off
                off += lm_delta(off)
                if orig_off in (0xD1510, 0xD1780):
                    gb = lm[off : off + len(orig_gb)]
                    assert [i.mnemonic for i in md_a.disasm(orig_gb, orig_off)] == [i.mnemonic for i in md_a.disasm(gb, off)]
                    ng["bytes"] = gb.hex()
                else:
                    gb = orig_gb
                    assert 0 < len(gb) <= 16 and lm[off : off + len(gb)] == gb
            ng["file_off"] = f"0x{off:x}"
            ng["va"] = f"0x{off:x}"
        guards.append(ng)

    out = dict(src)
    out["design"] = "og_fhd60_3x2_fx3a_200"
    out["build"] = "fx3a_200"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["artifact_sha256"] = {
        "cpapp-b.bin": hashlib.sha256(cp).hexdigest(),
        "av-cam.bin": hashlib.sha256(av).hexdigest(),
        "libmpr.so": hashlib.sha256(lm).hexdigest(),
        "DmmCfg.bin": hashlib.sha256((FW_DIR / "DmmCfg.bin").read_bytes()).hexdigest(),
    }
    out["patches"] = patches
    out["optional_sites"] = opt
    out["guards"] = guards
    write_json(DESIGNS_DIR / "og_fhd60_3x2_fx3a_200.json", out)
    return out


def build_design_v60(av: bytes, lm: bytes) -> dict:
    p1_off, p2_off = 0x1038F0, 0x10391C
    assert lm[p1_off : p1_off + 4] == bytes.fromhex("004b8052")
    assert lm[p2_off : p2_off + 4] == bytes.fromhex("c0a88052")
    out = {
        "schema_version": 1,
        "design": "v60_cardspeed_fx3a_200",
        "build": "fx3a_200",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "V60 SD card unlock for XAVC S-I All-Intra (600/1350 -> 400 Mbps)",
        "persistent_writes": False,
        "artifact_sha256": {
            "av-cam.bin": hashlib.sha256(av).hexdigest(),
            "libmpr.so": hashlib.sha256(lm).hexdigest(),
        },
        "patches": [
            {
                "binary": "libmpr.so",
                "id": "v60-threshold-24p",
                "file_off": f"0x{p1_off:x}",
                "va": f"0x{p1_off:x}",
                "length": 4,
                "old": "004b8052",
                "new": "00328052",
                "old_asm": "mov w0, #0x258",
                "new_asm": "mov w0, #0x190",
                "code": True,
            },
            {
                "binary": "libmpr.so",
                "id": "v60-threshold-30p-60p",
                "file_off": f"0x{p2_off:x}",
                "va": f"0x{p2_off:x}",
                "length": 4,
                "old": "c0a88052",
                "new": "00328052",
                "old_asm": "mov w0, #0x546",
                "new_asm": "mov w0, #0x190",
                "code": True,
            },
        ],
        "guards": [
            {"binary": "av-cam.bin", "file_off": "0x395080", "length": 16, "bytes": av[0x395080 : 0x395090].hex()},
            {"binary": "libmpr.so", "file_off": "0x0", "va": "0x0", "length": 16, "bytes": lm[0:16].hex()},
            {"binary": "libmpr.so", "file_off": "0x1038d4", "va": "0x1038d4", "length": 16, "bytes": lm[0x1038D4 : 0x1038E4].hex()},
            {"binary": "libmpr.so", "file_off": "0x1038f4", "va": "0x1038f4", "length": 16, "bytes": lm[0x1038F4 : 0x103904].hex()},
            {"binary": "libmpr.so", "file_off": "0x103924", "va": "0x103924", "length": 16, "bytes": lm[0x103924 : 0x103934].hex()},
        ],
    }
    write_json(DESIGNS_DIR / "v60_cardspeed_fx3a_200.json", out)
    return out


def build_design_nr_off(cp: bytes) -> dict:
    # Verified addresses in FX3A cpapp-b.bin: 0x4085f8 (CamNrv), 0x32225a (CAMNRS), 0x801654 (CAMNRS caller)
    g1, g2, g3 = 0x4085F8, 0x32225A, 0x801654
    b1 = bytes.fromhex("45f636422044c0f2431292f8ad20032a")
    b2 = bytes.fromhex("02298bf8390002d001291bd001bb059b")
    b3 = bytes.fromhex("96f8111105f6a84006f53873324620f7")
    assert cp[g1 - BASE : g1 - BASE + 16] == b1
    assert cp[g2 - BASE : g2 - BASE + 16] == b2
    assert cp[g3 - BASE : g3 - BASE + 16] == b3
    out = {
        "schema_version": 1,
        "design": "nr_off_fx3a_200",
        "build": "fx3a_200",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "Spatial + Temporal Movie Noise Reduction Off (volatile cp RAM)",
        "persistent_writes": False,
        "cp_bounds": {
            "load_base": "0x108000",
            "ram_end": f"0x{BASE + len(cp):x}",
            "cp_lo": "0xc0000",
            "cp_hi": "0x2100000",
        },
        "artifact_sha256": {"cp_image": hashlib.sha256(cp).hexdigest()},
        "patches": [
            {
                "id": "NR-OFF-temporal",
                "binary": "runtime_bss",
                "ram_address": "0x1435ce0",
                "byte_address": "0x1435ce3",
                "length": 4,
                "old": "00000000",
                "new": "00000001",
                "runtime_bss_word": True,
                "note": "CamNrv movie sequence setup +0xad debug word = 1",
            },
            {
                "id": "NR-OFF-spatial",
                "binary": "runtime_bss",
                "ram_address": "0x1a45770",
                "byte_address": "0x1a45771",
                "length": 4,
                "old": "00000000",
                "new": "00010000",
                "runtime_bss_word": True,
                "note": "CAMNRS::job_YC_CalcParam CamNrOnOff developer switch [0x1a45660+0x111] = 1",
            },
        ],
        "guards": [
            {"binary": "cp_image", "file_off": f"0x{g1 - BASE:x}", "ram_address": f"0x{g1:x}", "length": 16, "bytes": b1.hex()},
            {"binary": "cp_image", "file_off": f"0x{g2 - BASE:x}", "ram_address": f"0x{g2:x}", "length": 16, "bytes": b2.hex()},
            {"binary": "cp_image", "file_off": f"0x{g3 - BASE:x}", "ram_address": f"0x{g3:x}", "length": 16, "bytes": b3.hex()},
        ],
    }
    write_json(DESIGNS_DIR / "nr_off_fx3a_200.json", out)
    return out


# ------------------------------------------------------------------ C Header Emitters

def emit_multi_rec_sites(cp: bytes, d: dict, header_name: str) -> None:
    sites = sorted((int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"])
    assert len(sites) == 40
    cp_end = BASE + len(cp)
    out = [
        f"/* Generated by src/fx3a_200/gen_fx3a_studio.py from designs/{d['design']}.json. Do not edit. */",
        f"/* {len(sites)} sites, MULTI_REC ({', '.join(d['mode_ids'])}). */",
    ]
    rows = []
    for k, (a, old, new) in enumerate(sites):
        assert len(old) == len(new) and old != new and cp[a - BASE : a - BASE + len(old)] == old
        lo, hi = a & ~63, (a + len(old) + 63) & ~63
        assert hi - lo <= 4096 and 0xAEA000 <= lo and hi <= cp_end
        out.append(f"static const u8 site{k}_old[{len(old)}] = {{ {hx(old)} }};")
        out.append(f"static const u8 site{k}_new[{len(new)}] = {{ {hx(new)} }};")
        rows.append(f"    {{ 0x{a:x}, {len(old)}, site{k}_old, site{k}_new, 0, 0 }},")
    assert all(a + len(o) <= b for (a, o, _), (b, _, _) in zip(sites, sites[1:]))

    modes = sorted(int(m, 16) for m in d["stored_records"])
    offs = [int(x, 16) for x in d["stored_records"][hex(modes[0])]["offsets_that_differ"]]
    stock_m, new_m = [], []
    for m in modes:
        sr = d["stored_records"][hex(m)]
        st_v, nw_v = [], []
        for v in ("ntsc", "pal"):
            s, n = bytes.fromhex(sr[v]["stock"]), bytes.fromhex(sr[v]["design"])
            st_v.append(bytes(s[i] for i in offs))
            nw_v.append(bytes(n[i] for i in offs))
        assert len(set(st_v + nw_v)) == 4
        stock_m.append(st_v)
        new_m.append(nw_v)
    arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
    out += [
        "#define MULTI_REC 1",
        f"#define N_RECS {len(modes)}",
        "#define REC_VARIANTS 2",
        '#define REC_VARIANTS_TEXT "NTSC 60 Hz or PAL 50 Hz"',
        f"#define REC_BYTES {len(offs)}",
        "static const u32 rec_modes[N_RECS] = { " + ", ".join(f"0x{m:x}" for m in modes) + " };",
        'static const char *const rec_mode_text[N_RECS] = { ' + ", ".join(f'"{m:#x}"' for m in modes) + " };",
        'static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };',
        f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(f'0x{k:x}' for k in offs)} }};",
        f"static const u8 rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = {arr(stock_m)};",
        f"static const u8 rec_new[N_RECS][REC_VARIANTS][REC_BYTES] = {arr(new_m)};",
        f'#define SITES_TEXT "{len(sites)}"',
        f'#define ALL_TEXT "{len(sites) + len(modes)}"',
        "struct cp_site { u64 address; u32 length; const u8 *stock; const u8 *changed; const unsigned short *offs; u32 noffs; };",
        "static const struct cp_site cp_sites[] = {",
        *rows,
        "};",
    ]
    write_utf8_lf(HERE / header_name, "\n".join(out) + "\n")


def emit_words_from_sites_json(d: dict, header_name: str, cp: bytes | None = None) -> None:
    words = []
    for s in d["sites"]:
        a = int(s["ram_address"], 16)
        st, ch = bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
        assert len(st) == len(ch) == 4 and st != ch
        if cp is not None:
            assert cp[a - BASE : a - BASE + 4] == st
        words.append((a, st, ch))
    guards = []
    for g in d["guards"]:
        a = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16
        if cp is not None:
            assert cp[a - BASE : a - BASE + len(gb)] == gb
        guards.append((a, gb))
    _write_words_header(d["design"], header_name, words, guards)


def _write_words_header(design: str, header_name: str, words: list[tuple[int, bytes, bytes]], guards: list[tuple[int, bytes]]) -> None:
    for w, _, _ in words:
        for ip in ID_PAGES:
            assert not (w < ip + 4096 and ip < w + 4), f"{design}: word 0x{w:x} hits ID_PAGE"
    for ga, gb in guards:
        assert 0 < len(gb) <= 16
        assert not any(ga < w + 4 and w < ga + len(gb) for w, _, _ in words), f"{design}: guard overlaps word"
        for ip in ID_PAGES:
            assert not (ga < ip + 4096 and ip < ga + len(gb)), f"{design}: guard hits ID_PAGE"
    out = [
        f"/* Generated by src/fx3a_200/gen_fx3a_studio.py from {design}. Do not edit. */",
        f"/* {len(words)} aligned 4-byte words, {len(guards)} guards. */",
        f'#define WORDS_DESIGN "{design}"',
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
        *[f"    {{ 0x{w:x}, {{ {hx(st)} }}, {{ {hx(ch)} }} }}," for w, st, ch in words],
        "};",
        "struct ram_guard { u32 address; u32 len; u8 bytes[16]; };",
        "static const struct ram_guard ram_guards[] = {",
        *[f"    {{ 0x{ga:x}, {len(gb)}, {{ {h16(gb)} }} }}," for ga, gb in guards],
        "};",
    ]
    write_utf8_lf(HERE / header_name, "\n".join(out) + "\n")


def _extract_patch_words_cp(cp: bytes, d: dict, ordered_ids: tuple[str, ...] | None = None) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    patched = bytearray(cp)
    cave_touched: set[int] = set()
    hook_touched: set[int] = set()
    for p in d["patches"]:
        if p.get("binary", "cpapp-b.bin") != "cpapp-b.bin":
            continue
        if ordered_ids is not None and p["id"] not in ordered_ids:
            continue
        ram = int(p["ram_address"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert cp[ram - BASE : ram - BASE + len(old)] == old
        tgt = cave_touched if (ordered_ids is not None and p["id"] == "CP-cave") else hook_touched
        for i in range(len(old)):
            tgt.add(ram + i)
            patched[ram - BASE + i] = new[i]
    cave_addrs = sorted({a & ~3 for a in cave_touched})
    hook_addrs = sorted({a & ~3 for a in hook_touched})
    assert not (set(cave_addrs) & set(hook_addrs))
    word_addrs = (cave_addrs + hook_addrs) if ordered_ids is not None else sorted(cave_touched | hook_touched)
    if ordered_ids is None:
        word_addrs = sorted({a & ~3 for a in hook_touched})
    words = [(w, cp[w - BASE : w - BASE + 4], bytes(patched[w - BASE : w - BASE + 4])) for w in word_addrs]
    assert all(st != ch for _, st, ch in words)
    guards = []
    for g in d["guards"]:
        if g.get("binary", "cpapp-b.bin") != "cpapp-b.bin":
            continue
        ga = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert cp[ga - BASE : ga - BASE + len(gb)] == gb
        guards.append((ga, gb))
    return words, guards


def emit_nr_off_words(cp: bytes, d: dict) -> None:
    words = [
        (int(p["ram_address"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"]))
        for p in d["patches"]
    ]
    guards = []
    for g in d["guards"]:
        ga = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert cp[ga - BASE : ga - BASE + len(gb)] == gb
        guards.append((ga, gb))
    _write_words_header(d["design"], "expected_words_nr_off_fx3a_200.h", words, guards)


def scan_rate30_longgop(av: bytes, existing_av: set[int]) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    prof_off: dict[int, int] = {}
    for pbase, pcnt in PROFILES:
        for i in range(pcnt):
            prof_off[struct.unpack_from("<I", av, pbase + i * 0x100 + 0x20)[0]] = pbase + i * 0x100
    fams = ((0xE, {(0, 1), (1, 1)}), (4, {(0, 0), (1, 1)}))
    new_sites: list[tuple[int, bytes, bytes]] = []
    new_guards: list[tuple[int, bytes]] = []
    seen_prof: set[int] = set()
    w, h0, h1 = 3840, 2160, 2560
    old_h, new_h = struct.pack("<H", h0), struct.pack("<H", h1)
    old_hi, new_hi = struct.pack("<I", h0), struct.pack("<I", h1)
    for codec, groups in fams:
        for k in range(NDESC):
            o = DESC + k * 0x90
            codecid, infr, codfr, _f0c, _cls, chroma, bitl = struct.unpack_from("<7I", av, o)
            if codecid != codec or infr != 0 or codfr != 2 or (chroma, bitl) not in groups:
                continue
            if struct.unpack_from("<HH", av, o + 0x7E) != (w, h0):
                continue
            key = struct.unpack_from("<I", av, o + 0x28)[0]
            assert (o + 0x80) not in existing_av and av[o + 0x80 : o + 0x82] == old_h
            new_sites.append((o + 0x80, old_h, new_h))
            new_guards.append((o + 0x28, av[o + 0x28 : o + 0x2C]))
            if key in seen_prof:
                continue
            seen_prof.add(key)
            po = prof_off[key]
            new_sites.append((po + 6, old_h, new_h))
            new_sites.append((po + 0x38, old_hi, new_hi))
            if struct.unpack_from("<HH", av, po + 0x8A) == (w, h0):
                new_sites.append((po + 0x8C, old_h, new_h))
    assert len(new_sites) == 48
    return new_sites, new_guards


def load_mp_v19(av: bytes, lm: bytes, v1: dict, mp4: dict, include_mp4: bool = True) -> dict:
    sites: dict[str, list[tuple[int, bytes, bytes]]] = {"av-cam.bin": [], "libmpr.so": []}
    for p in v1["patches"]:
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        sites[p["binary"]].append((off, old, new))
    existing_av = {off for off, _, _ in sites["av-cam.bin"]}
    r30_sites, r30_guards = scan_rate30_longgop(av, existing_av)
    sites["av-cam.bin"].extend(r30_sites)
    if include_mp4:
        for p in mp4["patches"]:
            off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
            sites["libmpr.so"].append((off, old, new))
    g_av = [(UNIT + 0x20, av[UNIT + 0x20 : UNIT + 0x30]), (CLIP + 0x50, av[CLIP + 0x50 : CLIP + 0x60])]
    for x in v1["descriptors"]:
        o = DESC + x["descriptor"] * 0x90 + 0x28
        g_av.append((o, av[o : o + 4]))
    g_av.extend(r30_guards)
    g_lm: list[tuple[int, bytes]] = []
    seen_lm: set[int] = set()
    if include_mp4:
        for g in mp4["guards"]:
            off, bs = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
            if off not in seen_lm:
                g_lm.append((off, bs))
                seen_lm.add(off)
    else:
        g_lm.append((0, lm[:16]))
        seen_lm.add(0)
    for p in v1["patches"]:
        if p["binary"] == "libmpr.so":
            off = int(p["file_off"], 16)
            assert (off - 6 - COMB) % 0x18 == 0 and struct.unpack_from("<H", lm, off - 2)[0] == 3840
            g_off = off - 6
            if g_off not in seen_lm:
                g_lm.append((g_off, lm[g_off:off]))
                seen_lm.add(g_off)
    return {
        "name": "ogfile2560_hs_s_fx3a_v3" if include_mp4 else "ogfile2560_hs_s_fx3a_nometa",
        "header": "expected_mp_ogfile2560_hs_s_fx3a_v3.h" if include_mp4 else "expected_mp_ogfile2560_hs_s_fx3a_nometa.h",
        "sites": sites,
        "guards": {"av-cam.bin": g_av, "libmpr.so": g_lm},
        "comment": "FX3A 2.00 Long-GOP 23.98p/25p/29.97p + mp4_3x2" if include_mp4 else "FX3A 2.00 Long-GOP fallback",
    }


def load_mp_generic(av: bytes, lm: bytes, d: dict, header: str, comment: str, exclude_keys: set[tuple[str, int]] | None = None) -> dict:
    sites: dict[str, list[tuple[int, bytes, bytes]]] = {"av-cam.bin": [], "libmpr.so": []}
    for p in d["patches"]:
        b = p["binary"]
        off = int(p["file_off"], 16)
        if exclude_keys and (b, off) in exclude_keys:
            continue
        sites[b].append((off, bytes.fromhex(p["old"]), bytes.fromhex(p["new"])))
    g_av, g_lm = [], []
    seen_av, seen_lm = set(), set()
    for g in d["guards"]:
        b = g["binary"]
        off, bs = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        if b == "av-cam.bin" and off not in seen_av:
            g_av.append((off, bs))
            seen_av.add(off)
        elif b == "libmpr.so" and off not in seen_lm:
            g_lm.append((off, bs))
            seen_lm.add(off)
    if 0 not in seen_lm:
        g_lm.append((0, lm[:16]))
    return {
        "name": d["design"],
        "header": header,
        "sites": sites,
        "guards": {"av-cam.bin": g_av, "libmpr.so": g_lm},
        "comment": comment,
    }


def trim_cross_pack_guards(packs: list[dict]) -> list[str]:
    all_sites = [(pk["name"], b, off, off + len(old)) for pk in packs for b in ("av-cam.bin", "libmpr.so") for off, old, _ in pk["sites"][b]]
    notes: list[str] = []
    for pk in packs:
        for b in ("av-cam.bin", "libmpr.so"):
            kept = []
            for goff, gbytes in pk["guards"][b]:
                gend = goff + len(gbytes)
                hits = [(sn, so, se) for sn, sb, so, se in all_sites if sb == b and goff < se and so < gend]
                if not hits:
                    kept.append((goff, gbytes))
                    continue
                intervals = [(goff, gend)]
                for _, so, se in hits:
                    nxt = []
                    for a, z in intervals:
                        if se <= a or z <= so:
                            nxt.append((a, z))
                        else:
                            if a < so:
                                nxt.append((a, so))
                            if se < z:
                                nxt.append((se, z))
                    intervals = nxt
                kept_pieces = [(a, gbytes[a - goff : z - goff]) for a, z in intervals if z - a >= 4]
                kept.extend(kept_pieces)
                notes.append(f"Trimmed {pk['name']} {b} 0x{goff:x}")
            pk["guards"][b] = kept
    return notes


def emit_mp_pack(pk: dict, av: bytes, lm: bytes, cross_notes: list[str]) -> None:
    tabs = {}
    for b in ("av-cam.bin", "libmpr.so"):
        entries = [(off, 1, old, new) for off, old, new in pk["sites"][b]] + [(go, 0, gb, b"") for go, gb in pk["guards"][b]]
        entries.sort(key=lambda e: (e[0], e[1]))
        for x, y in zip(entries, entries[1:]):
            assert x[0] + len(x[2]) <= y[0], f"{pk['name']} {b} overlap at 0x{x[0]:x}"
        tabs[b] = entries
    first = tabs["av-cam.bin"][0][0] & ~0xFFF
    last = max(a + len(o) for a, _, o, _ in tabs["av-cam.bin"])
    span = ((last - first) + 0xFFF) & ~0xFFF
    assert 0x392000 <= first and first + span <= 0x3DB000
    check_libmpr_pt_load0(lm, tabs["libmpr.so"])
    longest = max(len(tabs["av-cam.bin"]), len(tabs["libmpr.so"]))
    mp_max = max(160, (longest + 31) & ~31) if pk["name"].startswith("og_highbitrate") else ((longest + 31) & ~31)
    out = [
        f"/* Generated by src/fx3a_200/gen_fx3a_studio.py ({CAMERA}). Do not edit. */",
        f"/* {pk['comment']} */",
        *[f"/* {n} */" for n in cross_notes],
        f'#define MP_DESIGN "{pk["name"]}"',
        f"#define MP_AV_FIRST 0x{first:x}UL",
        f"#define MP_AV_BYTES 0x{span:x}UL",
    ]
    if mp_max > 96:
        out.append(f"#define MP_MAX {mp_max}")
    out.append("struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };")
    for b, var in (("av-cam.bin", "mp_av"), ("libmpr.so", "mp_lm")):
        out.append(f"static const struct mp_site {var}[] = {{")
        for a, kind, o, n in tabs[b]:
            out.append(f"    {{ 0x{a:x}, {len(o)}, {kind}, {{ {h16(o)} }}, {{ {h16(n)} }} }},")
        out.append("};")
    write_utf8_lf(HERE / pk["header"], "\n".join(out) + "\n")


def _build_ordered_lm_table(lm: bytes, d: dict) -> list[tuple[int, int, bytes, bytes]]:
    lm_guards = []
    seen_g: set[int] = set()
    for g in d["guards"]:
        if g["binary"] != "libmpr.so":
            continue
        off, bs = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        assert 0 < len(bs) <= 16 and lm[off : off + len(bs)] == bs
        if off not in seen_g:
            lm_guards.append((off, 0, bs, b""))
            seen_g.add(off)
    lm_guards.sort(key=lambda e: e[0])
    by_id = {p["id"]: p for p in d["patches"] if p["binary"] == "libmpr.so"}
    cave_p = by_id["MPR-cave"]
    c_off, c_old, c_new = int(cave_p["file_off"], 16), bytes.fromhex(cave_p["old"]), bytes.fromhex(cave_p["new"])
    assert lm[c_off : c_off + len(c_old)] == c_old
    cave_chunks = [(c_off + i, 1, c_old[i : i + 16], c_new[i : i + 16]) for i in range(0, len(c_old), 16)]
    mid_ids = ("L2-lvl-avc", "L2-lvl-hevc", "L4-play-w", "L4-play-h")
    hook_ids = ("MPR-comb-1", "MPR-comb-2", "MPR-l2-mp4", "MPR-l3-nrt-vline", "MPR-l3-nrt-noasp")
    mid_e, hook_e = [], []
    for pid, dst in [(x, mid_e) for x in mid_ids] + [(x, hook_e) for x in hook_ids]:
        p = by_id[pid]
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert lm[off : off + len(old)] == old
        dst.append((off, 1, old, new))
    lm_tab = lm_guards + cave_chunks + mid_e + hook_e
    by_off = sorted(lm_tab, key=lambda e: (e[0], e[1]))
    for a, b in zip(by_off, by_off[1:]):
        assert a[0] + len(a[2]) <= b[0]
    check_libmpr_pt_load0(lm, by_off)
    return lm_tab


def emit_ordered_mp_header(design: str, hdr: str, comment: str, av_tabs, lm_tabs, lm: bytes, mp_max: int = 384) -> None:
    av_s = sorted(av_tabs, key=lambda e: (e[0], e[1]))
    for a, b in zip(av_s, av_s[1:]):
        assert a[0] + len(a[2]) <= b[0]
    first = av_s[0][0] & ~0xFFF
    last = max(a + len(o) for a, _, o, _ in av_s)
    span = ((last - first) + 0xFFF) & ~0xFFF
    assert 0x392000 <= first and first + span <= 0x3DB000
    assert len(av_s) <= mp_max and len(lm_tabs) <= mp_max
    out = [
        f"/* Generated by src/fx3a_200/gen_fx3a_studio.py ({CAMERA}). Do not edit. */",
        f"/* {comment} */",
        f'#define MP_DESIGN "{design}"',
        f"#define MP_AV_FIRST 0x{first:x}UL",
        f"#define MP_AV_BYTES 0x{span:x}UL",
        "#define MP_LM_ORDERED 1",
        f"#define MP_MAX {mp_max}",
        "struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
    ]
    for var, entries in (("mp_av", av_s), ("mp_lm", lm_tabs)):
        out.append(f"static const struct mp_site {var}[] = {{")
        for a, kind, o, n in entries:
            out.append(f"    {{ 0x{a:x}, {len(o)}, {kind}, {{ {h16(o)} }}, {{ {h16(n)} }} }},")
        out.append("};")
    write_utf8_lf(HERE / hdr, "\n".join(out) + "\n")


def emit_fhd60_headers(cp: bytes, av: bytes, lm: bytes, d_k: dict, d_og: dict) -> None:
    # K5/K6 sites
    word_ids = {"CP-cave", "CP-size5", "CP-pict-ratio", "CP-hdmi-pict"}
    k_sites = sorted(
        ((p["id"], int(p["ram_address"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"]))
         for p in d_k["patches"] if p["binary"] == "cpapp-b.bin" and p["id"] not in word_ids),
        key=lambda x: x[1],
    )
    out = [f"/* Generated by src/fx3a_200/gen_fx3a_studio.py ({CAMERA}). Do not edit. */"]
    rows = []
    for k, (pid, a, old, new) in enumerate(k_sites):
        assert cp[a - BASE : a - BASE + len(old)] == old
        if pid == "CP-rec-ae0":
            offs_s = [i for i in range(len(old)) if old[i] != new[i]]
            out.append(f"static const unsigned short site{k}_offs[{len(offs_s)}] = {{ {', '.join(f'0x{x:x}' for x in offs_s)} }};")
            out.append(f"static const u8 site{k}_old[{len(offs_s)}] = {{ {hx(bytes(old[i] for i in offs_s))} }};")
            out.append(f"static const u8 site{k}_new[{len(offs_s)}] = {{ {hx(bytes(new[i] for i in offs_s))} }};")
            rows.append(f"    {{ 0x{a:x}, {len(old)}, site{k}_old, site{k}_new, site{k}_offs, {len(offs_s)} }},")
        else:
            out.append(f"static const u8 site{k}_old[{len(old)}] = {{ {hx(old)} }};")
            out.append(f"static const u8 site{k}_new[{len(new)}] = {{ {hx(new)} }};")
            rows.append(f"    {{ 0x{a:x}, {len(old)}, site{k}_old, site{k}_new, 0, 0 }},")
    sr = d_k["stored_records"]["0x0ae0"]
    offs = [int(x, 16) for x in sr["offsets_that_differ"]]
    st_v = [bytes(bytes.fromhex(sr[v]["stock"])[i] for i in offs) for v in ("ntsc", "pal")]
    nw_v = [bytes(bytes.fromhex(sr[v]["design"])[i] for i in offs) for v in ("ntsc", "pal")]
    arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
    out += [
        "#define MULTI_REC 1", "#define N_RECS 1", "#define REC_VARIANTS 2",
        '#define REC_VARIANTS_TEXT "NTSC 60 Hz or PAL 50 Hz"',
        f"#define REC_BYTES {len(offs)}",
        "static const u32 rec_modes[N_RECS] = { 0xae0 };",
        'static const char *const rec_mode_text[N_RECS] = { "0xae0" };',
        'static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };',
        f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(f'0x{k:x}' for k in offs)} }};",
        f"static const u8 rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = {arr([st_v])};",
        f"static const u8 rec_new[N_RECS][REC_VARIANTS][REC_BYTES] = {arr([nw_v])};",
        f'#define SITES_TEXT "{len(k_sites)}"', f'#define ALL_TEXT "{len(k_sites) + 1}"',
        "struct cp_site { u64 address; u32 length; const u8 *stock; const u8 *changed; const unsigned short *offs; u32 noffs; };",
        "static const struct cp_site cp_sites[] = {", *rows, "};",
    ]
    write_utf8_lf(HERE / "expected_sites_og_fhd60_3x2_fx3a_200.h", "\n".join(out) + "\n")

    # K16/K17 ordered words
    words_k, guards_k = _extract_patch_words_cp(cp, d_k, ordered_ids=("CP-cave", "CP-size5", "CP-pict-ratio", "CP-hdmi-pict"))
    _write_words_header("og_fhd60_3x2_fx3a_200", "expected_words_og_fhd60_3x2_fx3a_200.h", words_k, guards_k)

    # K29/K30 AD header
    code_page, data_page = 0x21D000, 0x393000
    a0 = [p for p in d_k["patches"] if p["binary"] == "av-cam.bin" and p.get("kind") == "A0-unit"]
    ad_code = [(int(p["file_off"], 16), 4, 1, bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in a0]
    a3 = next(p for p in d_k["patches"] if p["binary"] == "av-cam.bin" and p.get("kind") == "A3-clip")
    r_old, r_new = bytes.fromhex(a3["old"]), bytes.fromhex(a3["new"])
    g_3933c0 = next(bytes.fromhex(g["bytes"]) for g in d_k["guards"] if g["binary"] == "av-cam.bin" and int(g["file_off"], 16) == 0x3933C0)
    ad_data = [
        (0x3933C0, 16, 0, g_3933c0, b""),
        (0x3933DC, 4, 1, r_old[0:4], r_new[0:4]),
        (0x3933E0, 4, 0, r_old[4:8], b""),
        (0x3933E4, 4, 1, r_old[8:12], r_new[8:12]),
        (0x3933F0, 16, 0, av[0x3933F0 : 0x393400], b""),
    ]
    code_file = av[code_page : code_page + 4096]
    out_ad = [
        f"/* Generated by src/fx3a_200/gen_fx3a_studio.py ({CAMERA}). Do not edit. */",
        '#define AD_DESIGN "og_fhd60_3x2_fx3a_200"',
        "#define AD_KVA 0xffffffc001000000UL",
        f"#define AD_CODE_PAGE 0x{code_page:x}UL",
        f"#define AD_DATA_PAGE 0x{data_page:x}UL",
        "#define AD_ALIGN 0x200000UL",
        "struct ad_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
        "static const struct ad_site ad_code[] = {",
        *[f"    {{ 0x{o:x}, {ln}, {kd}, {{ {h16(st)} }}, {{ {h16(ch)} }} }}," for o, ln, kd, st, ch in ad_code],
        "};",
        "static const struct ad_site ad_data[] = {",
        *[f"    {{ 0x{o:x}, {ln}, {kd}, {{ {h16(st)} }}, {{ {h16(ch)} }} }}," for o, ln, kd, st, ch in ad_data],
        "};",
        "static const u8 ad_code_file[4096] = {",
        *["    " + hx(code_file[i : i + 16]) + "," for i in range(0, 4096, 16)],
        "};",
    ]
    write_utf8_lf(HERE / "expected_ad_og_fhd60_3x2_fx3a_200.h", "\n".join(out_ad) + "\n")

    # K19/K20 ordered MP
    av_tabs = [
        (int(p["file_off"], 16), 1, bytes.fromhex(p["old"]), bytes.fromhex(p["new"]))
        for p in d_k["patches"] if p["binary"] == "av-cam.bin" and p.get("kind") not in ("A0-unit", "A3-clip")
    ] + [
        (int(g["file_off"], 16), 0, bytes.fromhex(g["bytes"]), b"")
        for g in d_k["guards"] if g["binary"] == "av-cam.bin" and int(g["file_off"], 16) >= 0x395000
    ]
    emit_ordered_mp_header("og_fhd60_3x2_fx3a_200", "expected_mp_og_fhd60_3x2_fx3a_200.h", "FHD 50p/59.94p 3:2", av_tabs, _build_ordered_lm_table(lm, d_k), lm)


def emit_fx3a_expected(cp: bytes, av: bytes, lm: bytes, d_og: dict, d_oz: dict, d_sc: dict, d_fl: dict, d_mp4: dict) -> None:
    og_v1 = json.loads((DESIGNS_DIR / "ogsq_fx3_v1.json").read_text(encoding="utf8"))
    out, blobs = [], []

    def blob(b: bytes) -> str:
        blobs.append(f"static const unsigned char B{len(blobs)}[] = {c_bytes(b)};")
        return f"B{len(blobs) - 1}"

    mp4_hdr_offs = sorted(int(p["file_off"], 16) for p in d_mp4["patches"])
    hdr_expr = " || ".join(f"(off) == {o:#x}UL" for o in mp4_hdr_offs)
    out.append(
        f'#define FX3A_LABEL "{LABEL}"\n'
        f"#define CP_LO {CP_LO:#x}U\n"
        f"#define CP_HI {CP_HI:#x}U\n"
        f"#define AVCAM_PHYS {AVCAM_PHYS:#x}UL\n"
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"\n'
        f"#define IS_MP4_HDR(off) ({hdr_expr})"
    )
    out.append(
        "struct id_file { const char *name; unsigned char sha256[32]; };\n"
        "struct id_page { unsigned int address; unsigned char sha256[32]; };\n"
        "struct cp_site { const char *name; unsigned int address, length; const unsigned char *stock, *target; int soft; };\n"
        "struct mp_site { unsigned long offset; unsigned int length; const unsigned char *stock, *target; };\n"
        "struct av_guard { const char *name; unsigned long offset; unsigned int length; unsigned char sha256[32]; };\n"
        "struct dump_range { const char *name; unsigned int address, pages; };"
    )
    rows = [f'    {{"{n}", {c_bytes(hashlib.sha256((FW_DIR / p).read_bytes()).digest())}}},' for n, p in ID_FILES.items()]
    out.append("static const struct id_file id_files[] = {\n" + "\n".join(rows) + "\n};")
    rows = [f"    {{{a:#x}, {c_bytes(hashlib.sha256(cp[a - BASE:a - BASE + 4096]).digest())}}}," for a in ID_PAGES]
    out.append("static const struct id_page id_pages[] = {\n" + "\n".join(rows) + "\n};")

    sites = []
    for p in og_v1["patches"]:
        a, old, new = int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert cp[a - BASE : a - BASE + len(old)] == old
        name = p["note"].split(" ")[0] if p["kind"] == "S" else ("record_left" if "left" in p["note"] else "record_right")
        sites.append((name, a, old, new, 0))
    sr = og_v1["stored_record"]
    sites.append(("stored_record", int(sr["address"], 16), bytes.fromhex(sr["stock"]), bytes.fromhex(sr["design"]), 1))
    for s in d_oz["sites"]:
        sites.append(("outsize", int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"]), 1))
    for k, g in enumerate(d_oz["guards"]):
        sites.append((f"outsize_guard{k}", int(g["ram_address"], 16), bytes.fromhex(g["bytes"]), None, 1))
    for k, s in enumerate(d_sc["sites"]):
        a = int(s["ram_address"], 16)
        assert cp[a - BASE : a - BASE + 4] == bytes.fromhex(s["old"])
        sites.append((f"screen{k}", a, bytes.fromhex(s["old"]), bytes.fromhex(s["new"]), 1))
    rows = [
        f'    {{"{n}", {a:#x}, {len(o)}, {blob(o)}, {blob(t) if t is not None else "0"}, {sf}}},'
        for n, a, o, t, sf in sites
    ]
    out.append("static const struct cp_site cp_sites[] = {\n" + "\n".join(rows) + "\n};")

    lm_entries, avr, av_hi = [], [], 0
    for p in d_fl["patches"]:
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        if p["binary"] == "libmpr.so":
            lm_entries.append((off, old, new))
        else:
            avr.append(f"    {{{off:#x}UL, {len(old)}, {blob(old)}, {blob(new)}}},")
            av_hi = max(av_hi, off + len(old))
    for p in d_mp4["patches"]:
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        lm_entries.append((off, old, new))
    lmr = [f"    {{{o:#x}UL, {len(ol)}, {blob(ol)}, {blob(nw)}}}," for o, ol, nw in sorted(lm_entries, key=lambda x: x[0])]
    assert len(lmr) == 12 and len(avr) == 101
    out.append("static const struct mp_site lm_sites[] = {\n" + "\n".join(lmr) + "\n};")
    out.append("static const struct mp_site av_sites[] = {\n" + "\n".join(avr) + "\n};")

    guards = (("unit_rows_0_2", UNIT, 0x30), ("clip_rows_2_7", CLIP + 0x20, 0x60), ("descriptors_0_3", DESC, 4 * 0x90))
    rows = []
    for name, o, n in guards:
        rows.append(f'    {{"{name}", {o:#x}UL, {n}, {c_bytes(hashlib.sha256(av[o:o + n]).digest())}}},')
        av_hi = max(av_hi, o + n)
    out.append("static const struct av_guard av_guards[] = {\n" + "\n".join(rows) + "\n};")
    spans = [(int(p["file_off"], 16), len(p["old"]) // 2) for p in d_fl["patches"] if p["binary"] == "av-cam.bin"]
    av_lo = min([so for so, _ in spans] + [o for _, o, _ in guards]) & ~0xFFF
    out.append(f"#define AV_LO {av_lo:#x}UL\n#define AV_HI {av_hi:#x}UL")
    rows = [f'    {{"{n}", {a:#x}, {k}}},' for n, a, k in DUMP_RANGES]
    out.append("#if DUMP\nstatic const struct dump_range dump_ranges[] = {\n" + "\n".join(rows) + "\n};\n#endif")
    write_utf8_lf(
        HERE / "fx3a_expected.h",
        f"/* Generated by src/fx3a_200/gen_fx3a_studio.py ({CAMERA}). Do not edit. */\n"
        "#ifndef DUMP\n#define DUMP 0\n#endif\n" + "\n".join(blobs) + "\n" + "\n".join(out) + "\n",
    )
    facts = {
        "label": LABEL,
        "cp_lo": CP_LO,
        "cp_hi": CP_HI,
        "avcam_phys": AVCAM_PHYS,
        "avcam_reserve": AVCAM_RESERVE,
        "id_files": {n: hashlib.sha256((FW_DIR / p).read_bytes()).hexdigest() for n, p in ID_FILES.items()},
        "id_pages": {hex(a): hashlib.sha256(cp[a - BASE : a - BASE + 4096]).hexdigest() for a in ID_PAGES},
        "cp_sites": [{"name": n, "address": hex(a), "length": len(o), "soft": s} for n, a, o, _, s in sites],
        "lm_sites": len(lmr),
        "av_sites": len(avr),
        "mp4_hdr_offsets": [hex(o) for o in mp4_hdr_offs],
        "av_guards": [g[0] for g in guards],
        "dump_ranges": [[n, hex(a), k] for n, a, k in DUMP_RANGES],
    }
    write_utf8_lf(HERE / "fx3a_expected.json", json.dumps(facts, indent=1) + "\n")


def _merge_guards_nonoverlap(guards: list[tuple[int, bytes]], sites: list[tuple[int, bytes, bytes]]) -> list[tuple[int, bytes]]:
    site_spans = [(o, o + len(old)) for o, old, _ in sites]
    for go, gb in guards:
        ge = go + len(gb)
        for so, se in site_spans:
            assert not (go < se and so < ge), f"Fused guard 0x{go:x} collides with site 0x{so:x}"
    kept_iv: list[tuple[int, int, bytes]] = []
    for go, gb in sorted(set(guards), key=lambda x: (x[0], -len(x[1]))):
        ivs = [(go, go + len(gb))]
        for ka, ke, kb in kept_iv:
            nxt = []
            for a, z in ivs:
                if ke <= a or z <= ka:
                    nxt.append((a, z))
                else:
                    ova, ovz = max(a, ka), min(z, ke)
                    assert gb[ova - go : ovz - go] == kb[ova - ka : ovz - ka]
                    if a < ka:
                        nxt.append((a, ka))
                    if ke < z:
                        nxt.append((ke, z))
            ivs = nxt
        for a, z in ivs:
            if z > a:
                kept_iv.append((a, z, gb[a - go : z - go]))
    kept_iv.sort(key=lambda x: x[0])
    # Ensure every guard slice is <= 16 bytes
    out: list[tuple[int, bytes]] = []
    for a, _, b in kept_iv:
        for i in range(0, len(b), 16):
            out.append((a + i, b[i : i + 16]))
    return out


def _pack_mp_pool(tables: list[list[tuple[int, int, bytes, bytes]]]) -> tuple[bytes, list[list[tuple[int, int, int, int]]]]:
    pool = bytearray()
    cache: dict[bytes, int] = {}

    def intern(b: bytes) -> int:
        if not b:
            return 0
        off = cache.get(b)
        if off is not None:
            return off
        off = len(pool)
        pool.extend(b)
        cache[b] = off
        return off

    packed = []
    for tab in tables:
        rows = []
        for off, knd, st, ch in tab:
            blob = st if knd == 0 else st + ch
            rows.append((off, intern(blob), len(st), knd))
        packed.append(rows)
    return bytes(pool), packed


def emit_fused_fx3a(cp: bytes, lm: bytes, d_og: dict, d_oz: dict, d_sc: dict, d_hd: dict, v19: dict, b19: dict, i19: dict) -> None:
    cp_sites = sorted((int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d_og["patches"])
    modes = sorted(int(m, 16) for m in d_og["stored_records"])
    offs = [int(x, 16) for x in d_og["stored_records"][hex(modes[0])]["offsets_that_differ"]]
    stock_m, new_m = [], []
    for m in modes:
        sr = d_og["stored_records"][hex(m)]
        stock_m.append([bytes(bytes.fromhex(sr[v]["stock"])[i] for i in offs) for v in ("ntsc", "pal")])
        new_m.append([bytes(bytes.fromhex(sr[v]["design"])[i] for i in offs) for v in ("ntsc", "pal")])

    id_files = (
        ("/libmpr.so", hashlib.sha256(lm).digest()),
        ("/libsencore.so", hashlib.sha256((FW_DIR / "libsencore.so").read_bytes()).digest()),
        ("/libJiritsu.so", hashlib.sha256((FW_DIR / "libJiritsu.so").read_bytes()).digest()),
    )
    id_pages = [(a, hashlib.sha256(cp[a - BASE : a - BASE + 4096]).digest()) for a in ID_PAGES]

    w_out = [(int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in d_oz["sites"]]
    g_out = [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in d_oz["guards"]]
    w_lcd = [(int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in d_sc["sites"]]
    g_lcd = [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in d_sc["guards"]]
    w_hdmi, g_hdmi = _extract_patch_words_cp(cp, d_hd, ordered_ids=None)

    presets = [
        ("safe_daily", "expected_fused_safe_daily_fx3a.h", w_out + w_lcd, g_out + g_lcd, [v19]),
        ("cinema_full", "expected_fused_cinema_full_fx3a.h", w_out + w_lcd + w_hdmi, g_out + g_lcd + g_hdmi, [v19, b19, i19]),
    ]
    for pname, hdr, w_raw, wg_raw, mp_packs in presets:
        words_s = sorted(w_raw, key=lambda x: x[0])
        for a, b in zip(words_s, words_s[1:]):
            assert a[0] + 4 <= b[0]
        wguards = _merge_guards_nonoverlap(wg_raw, [(w, st, ch) for w, st, ch in words_s] + cp_sites)
        av_sites = sorted([s for pk in mp_packs for s in pk["sites"]["av-cam.bin"]], key=lambda x: x[0])
        lm_sites = sorted([s for pk in mp_packs for s in pk["sites"]["libmpr.so"]], key=lambda x: x[0])
        av_gc = _merge_guards_nonoverlap([g for pk in mp_packs for g in pk["guards"]["av-cam.bin"]], av_sites)
        lm_gc = _merge_guards_nonoverlap([g for pk in mp_packs for g in pk["guards"]["libmpr.so"]], lm_sites)
        av_tab = sorted([(o, 1, ol, nw) for o, ol, nw in av_sites] + [(o, 0, b, b"") for o, b in av_gc], key=lambda x: (x[0], x[1]))
        lm_tab = sorted([(o, 1, ol, nw) for o, ol, nw in lm_sites] + [(o, 0, b, b"") for o, b in lm_gc], key=lambda x: (x[0], x[1]))
        check_libmpr_pt_load0(lm, lm_tab)
        av_first = av_tab[0][0] & ~0xFFF
        av_last = max(o + len(old) for o, _, old, _ in av_tab)
        av_bytes = ((av_last - av_first) + 0xFFF) & ~0xFFF
        mp_pool, (av_p, lm_p) = _pack_mp_pool([av_tab, lm_tab])

        arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
        out = [
            f"/* Generated by src/fx3a_200/gen_fx3a_studio.py fused {pname}. Do not edit. */",
            f'#define FUSED_LABEL "{pname}_fx3a"',
            "#define CP_LO 0x108000UL", "#define CP_HI 0x10000000UL",
            f"#define AVCAM_PHYS {AVCAM_PHYS:#x}UL", f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"',
            "#define IMAGER 0x127ab68UL", "#define CTRL_DRVPARAM 0x698U", "#define REC 0x15cU",
            "#define MULTI_REC 1", f"#define N_RECS {len(modes)}", "#define REC_VARIANTS 2",
            f"#define REC_BYTES {len(offs)}",
            f"#define MP_AV_FIRST 0x{av_first:x}UL", f"#define MP_AV_BYTES 0x{av_bytes:x}UL",
            "static const struct fused_id_file fused_id_files[] = {",
            *[f'    {{ "{n}", {{ {hx(d)} }} }},' for n, d in id_files],
            "};",
            "static const struct fused_id_page fused_id_pages[] = {",
            *[f"    {{ 0x{a:x}U, {{ {hx(d)} }} }}," for a, d in id_pages],
            "};",
            f"static const u32 rec_modes[N_RECS] = {{ {', '.join(f'0x{m:x}' for m in modes)} }};",
            'static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };',
            f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(f'0x{k:x}' for k in offs)} }};",
            f"static const u8 rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = {arr(stock_m)};",
            f"static const u8 rec_new[N_RECS][REC_VARIANTS][REC_BYTES] = {arr(new_m)};",
        ]
        cp_rows = []
        for k, (a, old, new) in enumerate(cp_sites):
            out.append(f"static const u8 cp_s{k}_old[{len(old)}] = {{ {hx(old)} }};")
            out.append(f"static const u8 cp_s{k}_new[{len(new)}] = {{ {hx(new)} }};")
            cp_rows.append(f"    {{ 0x{a:x}, {len(old)}, cp_s{k}_old, cp_s{k}_new, 0, 0 }},")
        out += [
            "static const struct cp_site cp_sites[] = {", *cp_rows, "};",
            "static const struct ram_word ram_words[] = {",
            *[f"    {{ 0x{w:x}U, {{ {hx(st)} }}, {{ {hx(ch)} }} }}," for w, st, ch in words_s],
            "};",
            "static const struct ram_guard ram_guards[] = {",
            *[f"    {{ 0x{ga:x}U, {len(gb)}U, {{ {h16(gb)} }} }}," for ga, gb in wguards],
            "};",
            f"static const u8 mp_pool[{len(mp_pool)}] = {{ {hx(mp_pool)} }};",
            "static const struct mp_ent mp_av[] = {",
            *[f"    {{ 0x{off:x}U, {boff}U, {ln}U, {knd}U }}," for off, boff, ln, knd in av_p],
            "};",
            "static const struct mp_ent mp_lm[] = {",
            *[f"    {{ 0x{off:x}U, {boff}U, {ln}U, {knd}U }}," for off, boff, ln, knd in lm_p],
            "};",
        ]
        write_utf8_lf(HERE / hdr, "\n".join(out) + "\n")


def main() -> None:
    cp = (FW_DIR / "cpapp-b.bin").read_bytes()
    av = (FW_DIR / "av-cam.bin").read_bytes()
    lm = (FW_DIR / "libmpr.so").read_bytes()

    d_og = build_design_ogsq(cp)
    d_oz = build_design_outsz(cp)
    d_sc = build_design_lcd32(cp)
    d_hd = build_design_hdmi32(cp, d_sc)
    d_fl = build_design_ogfile(av, lm)
    d_mp4 = build_design_mp4(lm)
    d_hb = build_design_avcam_clone(av, "og_highbitrate_fx3_702.json", "og_highbitrate_fx3a_200.json")
    d_si = build_design_avcam_clone(av, "og_xavcsi_fx3_702.json", "og_xavcsi_fx3a_200.json", lm=lm)
    d_t19 = build_design_avcam_clone(av, "og_highbitrate_30p_fx3_702.json", "og_highbitrate_30p_fx3a_200.json")
    d_r = build_design_hfr_fallback(cp, lm)
    d_k = build_design_fhd60(cp, av, lm)
    d_v60 = build_design_v60(av, lm)
    d_nr = build_design_nr_off(cp)

    emit_multi_rec_sites(cp, d_og, "expected_sites_ogsq_fx3a_200.h")
    emit_words_from_sites_json(d_oz, "expected_words_outsz2560_fx3a_200.h", cp=None)
    emit_words_from_sites_json(d_sc, "expected_words_lcd32dsq_fx3a_200.h", cp=cp)
    w_hd, g_hd = _extract_patch_words_cp(cp, d_hd, ordered_ids=None)
    _write_words_header("hdmi32_fx3a_200", "expected_words_hdmi32_fx3a_200.h", w_hd, g_hd)

    nometa_pk = load_mp_v19(av, lm, d_fl, d_mp4, include_mp4=False)
    v19_pk = load_mp_v19(av, lm, d_fl, d_mp4, include_mp4=True)
    b19_pk = load_mp_generic(av, lm, d_hb, "expected_mp_og_highbitrate_fx3a_200.h", "FX3A 200M/300M Long-GOP")
    v19_keys = {(b, o) for b in ("av-cam.bin", "libmpr.so") for o, _, _ in v19_pk["sites"][b]}
    i19_pk = load_mp_generic(av, lm, d_si, "expected_mp_og_xavcsi_addon_fx3a_200.h", "FX3A XAVC S-I delta", exclude_keys=v19_keys)
    t19_pk = load_mp_generic(av, lm, d_t19, "expected_mp_og_highbitrate_30p_fx3a_200.h", "FX3A 29.97p 200M/300M")
    m19_pk = load_mp_generic(av, lm, d_v60, "expected_mp_v60_cardspeed_fx3a_200.h", "FX3A V60 card-speed unlock")

    # Cross-pack guard trimming across V19/L19/B19/I19/T19/M19
    notes = trim_cross_pack_guards([v19_pk, nometa_pk, b19_pk, i19_pk, t19_pk, m19_pk])
    for pk in (nometa_pk, v19_pk, b19_pk, i19_pk, t19_pk, m19_pk):
        emit_mp_pack(pk, av, lm, notes)

    # R16/R19 ordered
    w_r, g_r = _extract_patch_words_cp(cp, d_r, ordered_ids=("CP-cave", "CP-size3", "CP-pict-ratio", "CP-hdmi-pict"))
    _write_words_header("hfr_fallback_fx3a_200", "expected_words_hfr_fallback_fx3a_200.h", w_r, g_r)
    av_tabs_r = [(o, 1, ol, nw) for o, ol, nw in nometa_pk["sites"]["av-cam.bin"]] + [(go, 0, gb, b"") for go, gb in nometa_pk["guards"]["av-cam.bin"]]
    emit_ordered_mp_header("hfr_fallback_fx3a_200", "expected_mp_hfr_fallback_fx3a_200.h", "FX3A HFR 16:9 auto-fallback", av_tabs_r, _build_ordered_lm_table(lm, d_r), lm)

    emit_fhd60_headers(cp, av, lm, d_k, d_og)
    emit_nr_off_words(cp, d_nr)
    emit_fx3a_expected(cp, av, lm, d_og, d_oz, d_sc, d_fl, d_mp4)
    emit_fused_fx3a(cp, lm, d_og, d_oz, d_sc, d_hd, v19_pk, b19_pk, i19_pk)
    print("Generated all 13 designs/*fx3a_200*.json and 21 fx3a_200 headers/facts cleanly.")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Generate clean-room fx30_601 designs and C headers from verified offline FX30 6.01 targets.

Reads (read-only) the local FX30 6.01 firmware binaries and source research designs,
verifies every stock byte, offset, guard, alignment, and cross-pack non-overlap invariant,
and emits:
  - designs/*_fx30_601.json (14 self-contained designs)
  - src/fx30_601/expected_*.h (16 freestanding C headers for readcheck/fused_preset/fx30read)
  - src/fx30_601/fx30_expected.json (machine-readable preflight facts)
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
WORKSPACE_ROOT = STUDIO_ROOT.parent

FW_DIR = Path(os.environ.get("SONY_FW_DIR", str(WORKSPACE_ROOT / "firmwares/fx30/ghidra_targets")))
FX30_TEST_DESIGNS = Path(
    os.environ.get(
        "FX30_TEST_DESIGNS_DIR",
        str(WORKSPACE_ROOT / "fx30-open-gate-test/windows/tools/modding/designs"),
    )
)
FX30_XML_DIR = Path(
    os.environ.get(
        "FX30_XML_DIR",
        str(WORKSPACE_ROOT / "fx30-xml-worktree/contrib/fx30_nrt_xml"),
    )
)
FX30_SI_DIR = Path(
    os.environ.get(
        "FX30_SI_DIR",
        str(WORKSPACE_ROOT / "swarm-wt-fx30-si/contrib/fx30_xavc_si"),
    )
)
HDMI32_SRC = Path(
    os.environ.get(
        "HDMI32_SRC_JSON",
        str(WORKSPACE_ROOT / "sony-opengate-studio-hdmi32-fix/designs/hdmi32_fx3_702.json"),
    )
)
DESIGNS_DIR = Path(os.environ.get("STUDIO_DESIGNS_DIR", str(STUDIO_ROOT / "designs")))

BASE = 0x108000
LABEL = "fx30read_v2"
CAMERA = "ILME-FX30 (FX30), firmware 6.01"
VERSION_TXT = "31182_15.2025122501"
CP_LO = 0xC0000
CP_HI = 0x2700000
AVCAM_PHYS = 0x401000000
AVCAM_RESERVE = "@0x401000000"
IMAGER = 0x13BD0D8
CTRL_DRVPARAM = 0x690
REC = 0x160
RECS = 0x20D93A4

UNIT = 0x3926B8
CLIP = 0x39061C
DESC_BASE = 0x392758
DESC_STRIDE = 0x90
DESC_COUNT = 689
PROF_TABLES = ((0x3AAAE8, 373), (0x3C20E8, 316))
PROF_STRIDE = 0x100
COMB = 0x2CB138

ID_FILES = {
    "/appFw.so": "appFw.so",
    "/libmpr.so": "libmpr.so",
    "/libsencore.so": "libsencore.so",
    "/libJiritsu.so": "libJiritsu.so",
}
ID_PAGES = (0x128000, 0x464000, 0x73C000, 0x8E7000)
DUMP_RANGES = (
    ("shadow", 0x1123000, 2),
    ("matrix", 0x1038000, 2),
    ("crop", 0x0D10000, 2),
    ("stream", 0x0E02000, 2),
    ("kprint_tail", 0x00F8000, 8),
)


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def c_bytes(b: bytes) -> str:
    return "{" + ",".join(f"0x{x:02x}" for x in b) + "}"


def h16(b: bytes) -> str:
    return hx(b + bytes(16 - len(b)))


def write_utf8_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf8", newline="\n") as f:
        f.write(text)


def write_json(path: Path, obj: dict) -> None:
    write_utf8_lf(path, json.dumps(obj, indent=1) + "\n")


def elf_pt_load0_filesz(elf: bytes) -> int:
    assert elf[:4] == b"\x7fELF" and elf[4] == 2 and elf[5] == 1
    e_phoff = struct.unpack_from("<Q", elf, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf, 54)
    for i in range(e_phnum):
        ph = e_phoff + i * e_phentsize
        p_type = struct.unpack_from("<I", elf, ph)[0]
        if p_type == 1:
            p_offset, _p_vaddr, _p_paddr, p_filesz = struct.unpack_from("<QQQQ", elf, ph + 8)
            if p_offset == 0:
                return p_filesz
    raise AssertionError("No PT_LOAD[0] with p_offset == 0")


def check_libmpr_pt_load0(lm: bytes, entries: list[tuple[int, int, bytes, bytes]]) -> None:
    filesz = elf_pt_load0_filesz(lm)
    for off, kind, old, new in entries:
        assert 0 <= off and off + len(old) <= filesz, f"libmpr 0x{off:x} outside PT_LOAD[0]"
        assert lm[off : off + len(old)] == old, f"libmpr mismatch at 0x{off:x}"
        if kind:
            assert len(old) == len(new) and old != new


def build_prof_index(av: bytes) -> dict[int, list[int]]:
    idx: dict[int, list[int]] = {}
    for base, cnt in PROF_TABLES:
        for i in range(cnt):
            off = base + i * PROF_STRIDE
            key = struct.unpack_from("<I", av, off + 0x20)[0]
            idx.setdefault(key, []).append(off)
    return idx


def _clone_cp_design(cp: bytes, src_path: Path, design_name: str, check_cp_bytes: bool = True) -> dict:
    src = json.loads(src_path.read_text(encoding="utf8"))
    for s in src["sites"]:
        a = int(s["ram_address"], 16)
        old = bytes.fromhex(s["old"])
        assert len(old) == 4 and CP_LO <= a < CP_HI
        if check_cp_bytes:
            assert cp[a - BASE : a - BASE + 4] == old, f"{design_name} site mismatch at 0x{a:x}"
    for g in src["guards"]:
        a = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and CP_LO <= a < CP_HI
        if check_cp_bytes:
            assert cp[a - BASE : a - BASE + len(gb)] == gb, f"{design_name} guard mismatch at 0x{a:x}"
    out = dict(src)
    out["design"] = design_name
    out["build"] = "fx30_601"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["artifact"] = "cpapp-b.bin 6.01 (ILME-FX30), RAM-only volatile writes"
    out["artifact_sha256"] = hashlib.sha256(cp).hexdigest()
    out["persistent_writes"] = False
    return out


# ------------------------------------------------------------------ Design Builders


def build_design_ogsq(cp: bytes) -> dict:
    src = json.loads((FX30_TEST_DESIGNS / "ogsq_fx30_v2.json").read_text(encoding="utf8"))
    cp_sha = hashlib.sha256(cp).hexdigest()
    assert src["artifact_sha256"] == cp_sha
    for p in src["patches"]:
        a = int(p["addr"], 16)
        old = bytes.fromhex(p["old"])
        assert cp[a - BASE : a - BASE + len(old)] == old, f"ogsq mismatch at 0x{a:x}"
    out = dict(src)
    out["design"] = "ogsq_fx30_601"
    out["build"] = "fx30_601"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    write_json(DESIGNS_DIR / "ogsq_fx30_601.json", out)
    return out


def build_design_outsz(cp: bytes) -> dict:
    out = _clone_cp_design(cp, FX30_TEST_DESIGNS / "outsz2560_fx30_v1.json", "outsz2560_fx30_601", check_cp_bytes=False)
    out["emulated_image_sha256"] = hashlib.sha256(cp).hexdigest()
    write_json(DESIGNS_DIR / "outsz2560_fx30_601.json", out)
    return out


def build_design_lcd32(cp: bytes) -> dict:
    out = _clone_cp_design(cp, FX30_TEST_DESIGNS / "lcd32dsq_fx30_v1.json", "lcdfill_fx30_601")
    out["emulated_image_sha256"] = hashlib.sha256(cp).hexdigest()
    if isinstance(out.get("summary"), dict):
        summary = dict(out["summary"])
        summary["goes_with"] = ["ogsq_fx30_601", "outsz2560_fx30_601", "mp4_3x2_fx30_601"]
        out["summary"] = summary
    write_json(DESIGNS_DIR / "lcdfill_fx30_601.json", out)
    return out


def build_design_hdmi32(cp: bytes, lcd_d: dict) -> dict:
    src = json.loads(HDMI32_SRC.read_text(encoding="utf8"))
    shift = 0x3890
    lcd_addrs = {int(s["ram_address"], 16) for s in lcd_d["sites"]}
    patches = []
    for p in src["patches"]:
        ram = int(p["ram_address"], 16) + shift
        old = bytes.fromhex(p["old"])
        assert cp[ram - BASE : ram - BASE + len(old)] == old, f"hdmi32 mismatch at 0x{ram:x}"
        assert (ram & ~3) not in lcd_addrs
        np = dict(p)
        np["ram_address"] = f"0x{ram:x}"
        np["file_off"] = f"0x{ram - BASE:x}"
        patches.append(np)
    guards = []
    for g in src["guards"]:
        ram = int(g["ram_address"], 16) + shift
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and cp[ram - BASE : ram - BASE + len(gb)] == gb, f"hdmi32 guard mismatch at 0x{ram:x}"
        ng = dict(g)
        ng["ram_address"] = f"0x{ram:x}"
        ng["file_off"] = f"0x{ram - BASE:x}"
        guards.append(ng)
    out = dict(src)
    out["design"] = "hdmi32_fx30_601"
    out["build"] = "fx30_601"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["ported_from"] = {"design": "hdmi32_fx3_702", "shift": f"+0x{shift:x}"}
    out["artifact_sha256"] = {"cpapp-b.bin": hashlib.sha256(cp).hexdigest()}
    out["patches"] = patches
    out["guards"] = guards
    write_json(DESIGNS_DIR / "hdmi32_fx30_601.json", out)
    return out


def build_design_ogfile_nometa(av: bytes, lm: bytes) -> dict:
    """Build 3840x2560 Long-GOP encoder tables (23.98p/25p/29.97p/50p UseCore=2) without NRT/level/play."""
    src_v2 = json.loads((FX30_TEST_DESIGNS / "ogfile2560_hs_s_fx30_v2.json").read_text(encoding="utf8"))
    prof_by_key = build_prof_index(av)
    patches: list[dict] = []

    # libmpr.so L1-comb + L4-mp4size (exact base height sites from FX30 ogfile2560_hs_s_fx30_v2)
    for p in src_v2["patches"]:
        if p["binary"] == "libmpr.so":
            off = int(p["file_off"], 16)
            old = bytes.fromhex(p["old"])
            assert lm[off : off + len(old)] == old
            patches.append(dict(p))

    # A0-unit (row 3 := row 2 = 0x486, 0x474, 0x477, 0x47a) & A3-clip (clip row 1 -> 3840x2560 class 23)
    for p in src_v2["patches"]:
        if p["binary"] == "av-cam.bin" and p["kind"] in ("A0-unit", "A3-clip"):
            off = int(p["file_off"], 16)
            old = bytes.fromhex(p["old"])
            assert av[off : off + len(old)] == old
            patches.append(dict(p))

    # All 61 normal Long-GOP 3840x2160 descriptors (f04==0, codfr in {1,2,3,5}, codec in {4,0xE}, key>=100000)
    seen_keys: dict[int, tuple[int, int]] = {}
    matched_descs = 0
    for idx in range(DESC_COUNT):
        off = DESC_BASE + idx * DESC_STRIDE
        d = av[off : off + DESC_STRIDE]
        codec = struct.unpack_from("<I", d, 0x00)[0]
        f04 = struct.unpack_from("<I", d, 0x04)[0]
        codfr = struct.unpack_from("<I", d, 0x08)[0]
        key = struct.unpack_from("<I", d, 0x28)[0]
        w, h = struct.unpack_from("<HH", d, 0x7E)
        if codec in (4, 0xE) and codfr in (1, 2, 3, 5) and f04 == 0 and key >= 100000 and w == 3840 and h == 2160:
            matched_descs += 1
            if codfr == 1:
                # 50p requires UseCore=2 + 2-slice scheduling (note HS 4:2:2 50p stop/restart caveat)
                f38_old = d[0x38 : 0x40]
                assert f38_old == bytes.fromhex("0000000001000000"), f"desc#{idx} +0x38 unexpected"
                patches.append({
                    "binary": "av-cam.bin",
                    "kind": "A1-desc-50p-f38",
                    "file_off": f"0x{off + 0x38:x}",
                    "old": f38_old.hex(),
                    "new": "0200000006000000",
                    "note": f"descriptor #{idx} (50p codfr=1 key={key}): f38=(2, 6)",
                })
                uc_h_old = d[0x78 : 0x82]
                assert uc_h_old == bytes.fromhex("000001000000000f7008"), f"desc#{idx} +0x78 unexpected"
                patches.append({
                    "binary": "av-cam.bin",
                    "kind": "A1-desc",
                    "file_off": f"0x{off + 0x78:x}",
                    "old": uc_h_old.hex(),
                    "new": "020001000000000f000a",
                    "note": f"descriptor #{idx} (50p codfr=1 key={key}): UseCore=2, height->2560",
                })
            else:
                assert h == 2160
                patches.append({
                    "binary": "av-cam.bin",
                    "kind": "A1-desc",
                    "file_off": f"0x{off + 0x80:x}",
                    "old": "7008",
                    "new": "000a",
                    "note": f"descriptor #{idx} (codfr={codfr} key={key}): height->2560",
                })
            if key in seen_keys:
                assert seen_keys[key] == (codec, codfr), f"key {key} mixed across rates"
            seen_keys[key] = (codec, codfr)

    assert matched_descs == 61, f"expected 61 Long-GOP descriptors, got {matched_descs}"

    # Profiles for matched keys
    for key, (codec, codfr) in sorted(seen_keys.items()):
        for po in prof_by_key[key]:
            assert struct.unpack_from("<HH", av, po + 0x04) == (3840, 2160)
            patches.append({
                "binary": "av-cam.bin",
                "kind": "A2-profile",
                "file_off": f"0x{po + 0x06:x}",
                "old": "7008",
                "new": "000a",
                "note": f"profile key {key}: +0x06 height->2560",
            })
            assert struct.unpack_from("<I", av, po + 0x38)[0] == 2160
            patches.append({
                "binary": "av-cam.bin",
                "kind": "A2-profile",
                "file_off": f"0x{po + 0x38:x}",
                "old": "70080000",
                "new": "000a0000",
                "note": f"profile key {key}: +0x38 height->2560",
            })
            if codfr == 1:
                assert struct.unpack_from("<H", av, po + 0x56)[0] == 0
                patches.append({
                    "binary": "av-cam.bin",
                    "kind": "A2-profile",
                    "file_off": f"0x{po + 0x56:x}",
                    "old": "0000",
                    "new": "0005",
                    "note": f"profile key {key} (50p): +0x56 slice split=1280",
                })
            h_tail_off = 0x90 if codec == 4 else 0x8C
            assert struct.unpack_from("<H", av, po + h_tail_off)[0] == 2160
            patches.append({
                "binary": "av-cam.bin",
                "kind": "A2-profile",
                "file_off": f"0x{po + h_tail_off:x}",
                "old": "7008",
                "new": "000a",
                "note": f"profile key {key}: +0x{h_tail_off:x} height->2560",
            })
            if codfr == 1:
                if codec == 4:
                    assert av[po + 0xA7] == 0x34
                    patches.append({
                        "binary": "av-cam.bin",
                        "kind": "A2-level",
                        "file_off": f"0x{po + 0xA7:x}",
                        "old": "34",
                        "new": "3c",
                        "note": f"profile key {key} (AVC 50p): +0xa7 level 5.2->6.0",
                    })
                else:
                    assert av[po + 0x9E] == 0x99
                    patches.append({
                        "binary": "av-cam.bin",
                        "kind": "A2-level",
                        "file_off": f"0x{po + 0x9E:x}",
                        "old": "99",
                        "new": "b4",
                        "note": f"profile key {key} (HEVC 50p): +0x9e level 5.1->6.0",
                    })

    # Verify zero overlaps in av-cam.bin and libmpr.so
    for bin_name in ("av-cam.bin", "libmpr.so"):
        spans = sorted((int(p["file_off"], 16), int(p["file_off"], 16) + len(p["old"]) // 2) for p in patches if p["binary"] == bin_name)
        for a, b in zip(spans, spans[1:]):
            assert a[1] <= b[0], f"ogfile_nometa overlap in {bin_name}: 0x{a[0]:x}..0x{a[1]:x} vs 0x{b[0]:x}"

    out = {
        "schema_version": 1,
        "design": "ogfile2560_nometa_fx30_601",
        "build": "fx30_601",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "3840x2560 XAVC HS/S Long-GOP base encoder tables (23.98p/25p/29.97p/50p UseCore=2; stock 16:9 NRT/level/playback)",
        "persistent_writes": False,
        "notes": [
            "Covers all 61 normal Long-GOP 3840x2160 descriptors across 23.98p, 25p, 29.97p, and 50p.",
            "50p descriptors enable dual-core encoding (UseCore=2, f38=(2,6), +0x56=1280, Level 6.0); XAVC HS 4:2:2 50p may require stop/restart caveat on hardware.",
        ],
        "artifact_sha256": {
            "av-cam.bin": hashlib.sha256(av).hexdigest(),
            "libmpr.so": hashlib.sha256(lm).hexdigest(),
        },
        "patches": patches,
    }
    write_json(DESIGNS_DIR / "ogfile2560_nometa_fx30_601.json", out)
    return out


def build_design_mp4(lm: bytes) -> dict:
    """Merge non-NRT MP4/level/play sites with branchless guarded 14-insn NRT XML block."""
    src_mp4 = json.loads((FX30_XML_DIR / "mp4_3x2_fx30_601.json").read_text(encoding="utf8"))
    src_nrt = json.loads((FX30_XML_DIR / "nrt_xml_fx30_601_guarded.json").read_text(encoding="utf8"))

    patches = [dict(p) for p in src_mp4["patches"] if not p["kind"].startswith("L3-nrt-")]
    patches.extend(dict(p) for p in src_nrt["patches"])
    for p in patches:
        off = int(p["file_off"], 16)
        old = bytes.fromhex(p["old"])
        assert lm[off : off + len(old)] == old, f"mp4 mismatch {p['kind']} at 0x{off:x}"

    guards: list[dict] = []
    seen_g: set[int] = set()
    for g in src_mp4["guards"]:
        if "0x2502" in g["file_off"]:
            continue
        off = int(g["file_off"], 16)
        if off not in seen_g:
            guards.append(dict(g))
            seen_g.add(off)
    for g in src_nrt["guards"]:
        off = int(g["file_off"], 16)
        if off not in seen_g:
            guards.append(dict(g))
            seen_g.add(off)

    for g in guards:
        off = int(g["file_off"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and lm[off : off + len(gb)] == gb, f"mp4 guard mismatch at 0x{off:x}"

    out = dict(src_mp4)
    out["design"] = "mp4_3x2_fx30_601"
    out["build"] = "fx30_601"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["title"] = "Native 3:2 (3840x2560) XAVC MP4 container, codec level, branchless guarded NRT XML & playback patch (ILME-FX30 6.01)"
    out["persistent_writes"] = False
    out["nrt_xml_mode"] = "branchless_guarded_14_insn"
    out["artifact_sha256"] = {"libmpr.so": hashlib.sha256(lm).hexdigest()}
    out["patches"] = patches
    out["guards"] = guards
    write_json(DESIGNS_DIR / "mp4_3x2_fx30_601.json", out)
    return out


def build_design_xavcsi(av: bytes, lm: bytes) -> dict:
    src = json.loads((FX30_SI_DIR / "og_xavcsi_fx30_601.json").read_text(encoding="utf8"))
    patches = []
    for p in src["patches"]:
        off = int(p["file_off"], 16)
        old = bytes.fromhex(p["old"])
        blob = av if p["binary"] == "av-cam.bin" else lm
        assert blob[off : off + len(old)] == old, f"xavcsi mismatch {p['binary']} at 0x{off:x}"
        patches.append(dict(p))
    guards = []
    for g in src["guards"]:
        off = int(g["file_off"], 16)
        gb = bytes.fromhex(g["bytes"])
        blob = av if g["binary"] == "av-cam.bin" else lm
        assert 0 < len(gb) <= 16 and blob[off : off + len(gb)] == gb, f"xavcsi guard mismatch {g['binary']} at 0x{off:x}"
        guards.append(dict(g))
    out = dict(src)
    out["design"] = "og_xavcsi_fx30_601"
    out["build"] = "fx30_601"
    out["version_txt"] = VERSION_TXT
    out["camera"] = CAMERA
    out["persistent_writes"] = False
    out["artifact_sha256"] = {
        "av-cam.bin": hashlib.sha256(av).hexdigest(),
        "libmpr.so": hashlib.sha256(lm).hexdigest(),
    }
    out["patches"] = patches
    out["guards"] = guards
    write_json(DESIGNS_DIR / "og_xavcsi_fx30_601.json", out)
    return out


def build_design_v60(av: bytes, lm: bytes) -> dict:
    p1_off, p2_off = 0x103E7C, 0x103EA8
    assert lm[p1_off : p1_off + 4] == bytes.fromhex("004b8052")
    assert lm[p2_off : p2_off + 4] == bytes.fromhex("c0a88052")
    out = {
        "schema_version": 1,
        "design": "v60_cardspeed_fx30_601",
        "build": "fx30_601",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "Lower V60/V90 card-speed threshold to 400 Mbps in libmpr.so",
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
            {"binary": "av-cam.bin", "file_off": f"0x{UNIT:x}", "length": 16, "bytes": av[UNIT : UNIT + 16].hex()},
            {"binary": "libmpr.so", "file_off": "0x0", "va": "0x0", "length": 16, "bytes": lm[0:16].hex()},
            {"binary": "libmpr.so", "file_off": "0x103e60", "va": "0x103e60", "length": 16, "bytes": lm[0x103E60 : 0x103E70].hex()},
            {"binary": "libmpr.so", "file_off": "0x103e80", "va": "0x103e80", "length": 16, "bytes": lm[0x103E80 : 0x103E90].hex()},
            {"binary": "libmpr.so", "file_off": "0x103eac", "va": "0x103eac", "length": 16, "bytes": lm[0x103EAC : 0x103EBC].hex()},
        ],
    }
    write_json(DESIGNS_DIR / "v60_cardspeed_fx30_601.json", out)
    return out


def build_design_nr_off(cp: bytes) -> dict:
    # FX30 6.01 cpapp-b.bin: CamNrv 0x46c74e (+0xad), CAMNRS 0x343fde / caller 0x88ffea (+0x179)
    g1, g2, g3 = 0x46C74E, 0x343FDE, 0x88FFEA
    b1 = bytes.fromhex("92f8ad20032a1fd0022a21d0012a7ff4")
    b2 = bytes.fromhex("99f87911f1b102291cd00129f2d00ff6")
    b3 = bytes.fromhex("4df62066c0f2b316008ab080a0f5e060")
    assert cp[g1 - BASE : g1 - BASE + 16] == b1
    assert cp[g2 - BASE : g2 - BASE + 16] == b2
    assert cp[g3 - BASE : g3 - BASE + 16] == b3
    out = {
        "schema_version": 1,
        "design": "nr_off_fx30_601",
        "build": "fx30_601",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "Spatial + Temporal Movie Noise Reduction Off (volatile cp RAM)",
        "persistent_writes": False,
        "cp_bounds": {
            "load_base": f"0x{BASE:x}",
            "ram_end": f"0x{BASE + len(cp):x}",
            "cp_lo": f"0x{CP_LO:x}",
            "cp_hi": f"0x{CP_HI:x}",
        },
        "artifact_sha256": {"cp_image": hashlib.sha256(cp).hexdigest()},
        "patches": [
            {
                "id": "NR-OFF-temporal",
                "binary": "runtime_bss",
                "ram_address": "0x155d6cc",
                "byte_address": "0x155d6cd",
                "length": 4,
                "old": "00000000",
                "new": "00010000",
                "runtime_bss_word": True,
                "note": "CamNrv movie sequence setup [0x0155d620 + 0xad = 0x0155d6cd] = 1",
            },
            {
                "id": "NR-OFF-spatial",
                "binary": "runtime_bss",
                "ram_address": "0x1b3df98",
                "byte_address": "0x1b3df99",
                "length": 4,
                "old": "00000000",
                "new": "00010000",
                "runtime_bss_word": True,
                "note": "CAMNRS::job_YC_CalcParam [0x01b3de20 + 0x179 = 0x01b3df99] = 1",
            },
        ],
        "guards": [
            {"binary": "cp_image", "file_off": f"0x{g1 - BASE:x}", "ram_address": f"0x{g1:x}", "length": 16, "bytes": b1.hex()},
            {"binary": "cp_image", "file_off": f"0x{g2 - BASE:x}", "ram_address": f"0x{g2:x}", "length": 16, "bytes": b2.hex()},
            {"binary": "cp_image", "file_off": f"0x{g3 - BASE:x}", "ram_address": f"0x{g3:x}", "length": 16, "bytes": b3.hex()},
        ],
    }
    write_json(DESIGNS_DIR / "nr_off_fx30_601.json", out)
    return out


def build_design_fhd60_oversample(cp: bytes) -> dict:
    """Standalone 4-insn 1080p 59.94p/50p 6K oversampling patch (credit gudelgado1, GPL-3.0)."""
    sites_spec = (
        ("RecGetMode-0x46bd9c", 0x0046BD9C, "4ff43266", "4ff40266", "mov.w r6, #0xb20 -> mov.w r6, #0x820"),
        ("RecGetMode-0x46bda0", 0x0046BDA0, "4ff43261", "4ff40261", "mov.w r1, #0xb20 -> mov.w r1, #0x820"),
        ("LiveGetMode-0xa7c2b8", 0x00A7C2B8, "4ff43266", "4ff40266", "mov.w r6, #0xb20 -> mov.w r6, #0x820"),
        ("LiveGetMode-0xa7c2bc", 0x00A7C2BC, "4ff43261", "4ff40261", "mov.w r1, #0xb20 -> mov.w r1, #0x820"),
    )
    sites = []
    for name, ra, old_h, new_h, note in sites_spec:
        assert (ra & 3) == 0
        old_b = bytes.fromhex(old_h)
        assert cp[ra - BASE : ra - BASE + 4] == old_b, f"oversample mismatch at 0x{ra:x}"
        sites.append({
            "id": name,
            "ram_address": f"0x{ra:x}",
            "file_off": f"0x{ra - BASE:x}",
            "old": old_h,
            "new": new_h,
            "note": note,
        })
    # Stock sensor-window guards (MUST refuse Open Gate L5) + code anchors
    guards_spec = (
        (0x00D10E12, 2, "stock crop[2] row 406 guard (refuses Open Gate)"),
        (0x00E027F0, 2, "stock stream0[2] height 3348 guard (refuses Open Gate)"),
        (0x00E030E2, 2, "stock lc[2] reg row 406 guard (refuses Open Gate)"),
        (0x01038D5D, 1, "stock matrix col 1 first_row low byte 0xe7 guard (refuses Open Gate)"),
        (0x0046BD88, 16, "RecGetMode pre-anchor before 0x46bd9c"),
        (0x0046BDA4, 16, "RecGetMode post-anchor after 0x46bda0"),
        (0x00A7C2A8, 16, "LiveGetMode pre-anchor before 0xa7c2b8"),
    )
    guards = []
    for ra, ln, note in guards_spec:
        gb = cp[ra - BASE : ra - BASE + ln]
        guards.append({
            "ram_address": f"0x{ra:x}",
            "file_off": f"0x{ra - BASE:x}",
            "length": ln,
            "bytes": gb.hex(),
            "note": note,
        })
    out = {
        "schema_version": 1,
        "design": "fhd60_oversample_fx30_601",
        "build": "fx30_601",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "Standalone 1080p 59.94p/50p 6K-oversampling drive mode switch (0x0B20 -> 0x0820); credit gudelgado1",
        "credit": "gudelgado1 (GPL-3.0-or-later)",
        "standalone": True,
        "mutually_exclusive_with": ["core_open_gate"],
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": hashlib.sha256(cp).hexdigest()},
        "sites": sites,
        "guards": guards,
    }
    write_json(DESIGNS_DIR / "fhd60_oversample_fx30_601.json", out)
    return out


def build_design_avdec32(av: bytes) -> dict:
    """Port FX3/FX30 3:2 playback decoder patch (`fx30_playback`, 14 code words across 7 pages + 0xbf6570)."""
    code_spec = (
        (0x1C4CC8, "49515911", "49015e11", "avc/play guard dim -> 2560"),
        (0x21717C, "a28f8052", "828f8052", "dec alloc width"),
        (0x217188, "b48f8052", "948f8052", "dec alloc stride/buf"),
        (0x2171F8, "e28f8052", "c28f8052", "dec alloc secondary width"),
        (0x217204, "f58f8052", "d58f8052", "dec alloc secondary buf"),
        (0x218990, "e80b1f32", "a8018052", "dec capability aspect/size bit"),
        (0x236694, "e9525911", "e9025e11", "dec check A -> 2560"),
        (0x236758, "e9525911", "e9025e11", "dec check B -> 2560"),
        (0x236AE0, "4a515911", "4a015e11", "dec check C -> 2560"),
        (0x239FC4, "09535911", "09035e11", "dec check D -> 2560"),
        (0x23BD6C, "e00317aa", "17000014", "dec aspect accept branch"),
        (0x23E0F0, "081c8252", "08408152", "get_aspect_ratio 3840x2560 case"),
        (0x23E100, "e90f1732", "09e08152", "get_aspect_ratio h -> 2560"),
        (0x23E10C, "e9031f32", "29008052", "get_aspect_ratio return 1 (3:2)"),
    )
    code_sites = []
    for off, old_h, new_h, note in code_spec:
        assert (off & 3) == 0
        old_b = bytes.fromhex(old_h)
        assert av[off : off + 4] == old_b, f"avdec32 code mismatch at 0x{off:x}: {av[off:off+4].hex()}"
        code_sites.append({"file_off": f"0x{off:x}", "old": old_h, "new": new_h, "note": note})

    data_off = 0xBF6570
    assert av[data_off : data_off + 4] == bytes.fromhex("00107008")
    data_guards = [
        {"file_off": "0xbf6574", "bytes": av[0xBF6574 : 0xBF6580].hex()},
        {"file_off": "0xbf6580", "bytes": av[0xBF6580 : 0xBF6590].hex()},
        {"file_off": "0xbf6590", "bytes": av[0xBF6590 : 0xBF65A0].hex()},
        {"file_off": "0xbf65a0", "bytes": av[0xBF65A0 : 0xBF65AC].hex()},
    ]
    out = {
        "schema_version": 1,
        "design": "avdec32_fx30_601",
        "build": "fx30_601",
        "version_txt": VERSION_TXT,
        "camera": CAMERA,
        "title": "FX30 6.01 in-camera 3:2 playback decoder (14 av-cam.bin code words across 7 pages + table 0xbf6570)",
        "persistent_writes": False,
        "artifact_sha256": {"av-cam.bin": hashlib.sha256(av).hexdigest()},
        "ad_kva": "0xffffffc001000000",
        "ad_align": "0x200000",
        "ad_data_page": "0xbf6000",
        "code_sites": code_sites,
        "data_sites": [
            {"file_off": f"0x{data_off:x}", "old": "00107008", "new": "0a1ee010", "note": "play alloc cap table entry"},
        ],
        "data_guards": data_guards,
    }
    write_json(DESIGNS_DIR / "avdec32_fx30_601.json", out)
    return out


# ------------------------------------------------------------------ C Header Emitters


def emit_multi_rec_sites(cp: bytes, d: dict, header_name: str) -> None:
    sites = sorted((int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"])
    assert len(sites) == 9
    cp_end = BASE + len(cp)
    out = [
        f"/* Generated by src/fx30_601/gen_fx30_studio.py from designs/{d['design']}.json. Do not edit. */",
        f"/* {len(sites)} sites, MULTI_REC ({', '.join(d['modes'])}). */",
    ]
    rows = []
    for k, (a, old, new) in enumerate(sites):
        assert len(old) == len(new) and old != new and cp[a - BASE : a - BASE + len(old)] == old
        lo, hi = a & ~63, (a + len(old) + 63) & ~63
        assert hi - lo <= 4096 and BASE <= lo and hi <= cp_end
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


def _write_words_header(
    design: str,
    header_name: str,
    words: list[tuple[int, bytes, bytes]],
    guards: list[tuple[int, bytes]],
) -> None:
    for w, _, _ in words:
        assert (w & 3) == 0, f"{design}: unaligned word 0x{w:x}"
        for ip in ID_PAGES:
            assert not (w < ip + 4096 and ip < w + 4), f"{design}: word 0x{w:x} hits ID_PAGE"
    for ga, gb in guards:
        assert 0 < len(gb) <= 16
        assert not any(ga < w + 4 and w < ga + len(gb) for w, _, _ in words), f"{design}: guard 0x{ga:x} overlaps word"
        for ip in ID_PAGES:
            assert not (ga < ip + 4096 and ip < ga + len(gb)), f"{design}: guard hits ID_PAGE"
    out = [
        f"/* Generated by src/fx30_601/gen_fx30_studio.py from {design}. Do not edit. */",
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


def _extract_patch_words_cp(cp: bytes, d: dict) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    patched = bytearray(cp)
    touched: set[int] = set()
    for p in d["patches"]:
        if p.get("binary", "cpapp-b.bin") != "cpapp-b.bin":
            continue
        ram = int(p["ram_address"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert cp[ram - BASE : ram - BASE + len(old)] == old
        for i in range(len(old)):
            touched.add(ram + i)
            patched[ram - BASE + i] = new[i]
    word_addrs = sorted({a & ~3 for a in touched})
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
    words = [(int(p["ram_address"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"]]
    guards = [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in d["guards"]]
    for ga, gb in guards:
        assert cp[ga - BASE : ga - BASE + len(gb)] == gb
    _write_words_header(d["design"], "expected_words_nr_off_fx30_601.h", words, guards)


def load_mp_combined(
    av: bytes,
    lm: bytes,
    d_base: dict,
    d_mp4: dict | None,
    name: str,
    header: str,
    comment: str,
) -> dict:
    sites_map: dict[tuple[str, int], tuple[bytes, bytes]] = {}
    for p in d_base["patches"]:
        b = p["binary"]
        off = int(p["file_off"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        sites_map[(b, off)] = (old, new)
    if d_mp4 is not None:
        for p in d_mp4["patches"]:
            b = p["binary"]
            off = int(p["file_off"], 16)
            old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
            if (b, off) in sites_map:
                assert sites_map[(b, off)] == (old, new), f"mp4 overwrite conflict at 0x{off:x}"
            sites_map[(b, off)] = (old, new)

    sites: dict[str, list[tuple[int, bytes, bytes]]] = {"av-cam.bin": [], "libmpr.so": []}
    for (b, off), (old, new) in sorted(sites_map.items()):
        sites[b].append((off, old, new))

    g_av = [
        (UNIT, av[UNIT : UNIT + 16]),
        (CLIP + 0x20, av[CLIP + 0x20 : CLIP + 0x30]),
        (DESC_BASE, av[DESC_BASE : DESC_BASE + 16]),
    ]
    g_lm = [(0, lm[:16])]
    seen_lm = {0}
    if d_mp4 is not None:
        for g in d_mp4["guards"]:
            if g["binary"] == "libmpr.so":
                go = int(g["file_off"], 16)
                if go not in seen_lm:
                    g_lm.append((go, bytes.fromhex(g["bytes"])))
                    seen_lm.add(go)
    return {
        "name": name,
        "header": header,
        "sites": sites,
        "guards": {"av-cam.bin": g_av, "libmpr.so": g_lm},
        "comment": comment,
    }


def load_mp_generic(
    av: bytes,
    lm: bytes,
    d: dict,
    header: str,
    comment: str,
    exclude_keys: set[tuple[str, int]] | None = None,
) -> dict:
    sites: dict[str, list[tuple[int, bytes, bytes]]] = {"av-cam.bin": [], "libmpr.so": []}
    for p in d["patches"]:
        b = p["binary"]
        off = int(p["file_off"], 16)
        if exclude_keys and (b, off) in exclude_keys:
            continue
        sites[b].append((off, bytes.fromhex(p["old"]), bytes.fromhex(p["new"])))
    g_av, g_lm = [], []
    seen_av, seen_lm = set(), set()
    for g in d.get("guards", []):
        b = g["binary"]
        off, bs = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        if b == "av-cam.bin" and off not in seen_av:
            g_av.append((off, bs))
            seen_av.add(off)
        elif b == "libmpr.so" and off not in seen_lm:
            g_lm.append((off, bs))
            seen_lm.add(off)
    if not g_av:
        g_av = [(UNIT, av[UNIT : UNIT + 16])]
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
    all_sites = [
        (pk["name"], b, off, off + len(old))
        for pk in packs
        for b in ("av-cam.bin", "libmpr.so")
        for off, old, _ in pk["sites"][b]
    ]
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
                kept.extend((a, gbytes[a - goff : z - goff]) for a, z in intervals if z - a >= 4)
                notes.append(f"Trimmed {pk['name']} {b} 0x{goff:x}")
            pk["guards"][b] = kept
    return notes


def emit_mp_pack(pk: dict, av: bytes, lm: bytes, cross_notes: list[str]) -> None:
    tabs = {}
    for b in ("av-cam.bin", "libmpr.so"):
        entries = [(off, 1, old, new) for off, old, new in pk["sites"][b]] + [
            (go, 0, gb, b"") for go, gb in pk["guards"][b]
        ]
        entries.sort(key=lambda e: (e[0], e[1]))
        for x, y in zip(entries, entries[1:]):
            assert x[0] + len(x[2]) <= y[0], f"{pk['name']} {b} overlap at 0x{x[0]:x}"
        tabs[b] = entries
    first = tabs["av-cam.bin"][0][0] & ~0xFFF
    last = max(a + len(o) for a, _, o, _ in tabs["av-cam.bin"])
    span = ((last - first) + 0xFFF) & ~0xFFF
    assert 0x390000 <= first and first + span <= 0x3DB000, f"{pk['name']} av span 0x{first:x}..0x{first + span:x}"
    check_libmpr_pt_load0(lm, tabs["libmpr.so"])
    longest = max(len(tabs["av-cam.bin"]), len(tabs["libmpr.so"]))
    mp_max = (longest + 31) & ~31
    out = [
        f"/* Generated by src/fx30_601/gen_fx30_studio.py ({CAMERA}). Do not edit. */",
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


def emit_avdec32_header(av: bytes, d: dict) -> None:
    code_entries = sorted(
        (int(s["file_off"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in d["code_sites"]
    )
    pages_map: dict[int, list[tuple[int, bytes, bytes]]] = {}
    for off, old, new in code_entries:
        pages_map.setdefault(off & ~0xFFF, []).append((off, old, new))
    pages = sorted(pages_map.keys())
    assert len(pages) == 7

    cpage_rows = []
    ordered_code = []
    idx = 0
    for p in pages:
        ents = pages_map[p]
        cpage_rows.append(f"    {{ 0x{p:x}UL, {idx}, {len(ents)} }},")
        ordered_code.extend(ents)
        idx += len(ents)

    data_page = int(d["ad_data_page"], 16)
    data_entries = [(int(s["file_off"], 16), 1, bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in d["data_sites"]] + [
        (int(g["file_off"], 16), 0, bytes.fromhex(g["bytes"]), b"") for g in d["data_guards"]
    ]
    data_entries.sort(key=lambda e: (e[0], e[1]))
    for a, b in zip(data_entries, data_entries[1:]):
        assert a[0] + len(a[2]) <= b[0], f"avdec32 data overlap at 0x{a[0]:x}"

    out = [
        f"/* Generated by src/fx30_601/gen_fx30_studio.py from {d['design']}. Do not edit. */",
        f'#define AD_DESIGN "{d["design"]}"',
        f"#define AD_KVA {d['ad_kva']}UL",
        f"#define AD_NPAGES {len(pages)}",
        f"#define AD_DATA_PAGE 0x{data_page:x}UL",
        f"#define AD_ALIGN {d['ad_align']}UL",
        "struct ad_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
        "struct ad_cpage { u64 page; u32 start, count; };",
        "static const struct ad_cpage ad_cpages[AD_NPAGES] = {",
        *cpage_rows,
        "};",
        "static const struct ad_site ad_code[] = {",
        *[f"    {{ 0x{off:x}, 4, 1, {{ {h16(old)} }}, {{ {h16(new)} }} }}," for off, old, new in ordered_code],
        "};",
        "static const struct ad_site ad_data[] = {",
        *[f"    {{ 0x{off:x}, {len(old)}, {kind}, {{ {h16(old)} }}, {{ {h16(new)} }} }}," for off, kind, old, new in data_entries],
        "};",
        "static const u8 ad_code_files[AD_NPAGES][4096] = {",
    ]
    for p in pages:
        chunk = av[p : p + 4096]
        lines = [", ".join(f"0x{b:02x}" for b in chunk[k : k + 32]) for k in range(0, 4096, 32)]
        out.append("    {")
        out.extend("        " + ln + "," for ln in lines)
        out.append("    },")
    out.append("};")
    write_utf8_lf(HERE / "expected_ad_avdec32_fx30_601.h", "\n".join(out) + "\n")


def emit_fx30_expected(cp: bytes, av: bytes, lm: bytes, d_og: dict, d_oz: dict, d_sc: dict, nometa_pk: dict, d_mp4: dict) -> None:
    out: list[str] = []
    blobs: list[str] = []

    def blob(b: bytes) -> str:
        blobs.append(f"static const unsigned char B{len(blobs)}[] = {c_bytes(b)};")
        return f"B{len(blobs) - 1}"

    base_lm_offs = {off for off, _, _ in nometa_pk["sites"]["libmpr.so"]}
    mp4_extra_offs = sorted({int(p["file_off"], 16) for p in d_mp4["patches"]} - base_lm_offs)
    assert len(mp4_extra_offs) == 18, f"expected 18 extra mp4 libmpr sites, got {len(mp4_extra_offs)}"
    hdr_expr = " || ".join(f"(off) == {o:#x}UL" for o in mp4_extra_offs)

    sites = []
    for p in d_og["patches"]:
        a, old, new = int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert cp[a - BASE : a - BASE + len(old)] == old
        name = p["kind"] + "_" + hex(a)
        if "left picture" in p["note"]:
            name = "record_left"
        elif "right picture" in p["note"]:
            name = "record_right"
        elif "crop" in p["note"]:
            name = "crop"
        elif "stream-0" in p["note"]:
            name = "stream0"
        elif "stream-1" in p["note"]:
            name = "stream1"
        elif "LC table" in p["note"]:
            name = "lc"
        elif "read-out" in p["note"]:
            name = "readout"
        elif "geometry" in p["note"]:
            name = "geometry"
        elif "matrix" in p["note"]:
            name = "matrix"
        sites.append((name, a, old, new, 0))
    for m, sr in d_og["stored_records"].items():
        sites.append((f"stored_record_{m}", RECS + sr["index"] * REC, bytes.fromhex(sr["ntsc"]["stock"]), bytes.fromhex(sr["ntsc"]["design"]), 1))
    for s in d_oz["sites"]:
        sites.append(("outsize", int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"]), 1))
    for k, g in enumerate(d_oz["guards"]):
        sites.append((f"outsize_guard{k}", int(g["ram_address"], 16), bytes.fromhex(g["bytes"]), None, 1))
    for k, s in enumerate(d_sc["sites"]):
        a = int(s["ram_address"], 16)
        assert cp[a - BASE : a - BASE + 4] == bytes.fromhex(s["old"])
        sites.append((f"screen{k}", a, bytes.fromhex(s["old"]), bytes.fromhex(s["new"]), 1))

    mp_pool = bytearray()

    def add_mp_pair(ol: bytes, nw: bytes) -> tuple[int, int]:
        so = len(mp_pool)
        mp_pool.extend(ol)
        to = len(mp_pool)
        mp_pool.extend(nw)
        return so, to

    lm_map: dict[int, tuple[bytes, bytes]] = {off: (ol, nw) for off, ol, nw in nometa_pk["sites"]["libmpr.so"]}
    for p in d_mp4["patches"]:
        off = int(p["file_off"], 16)
        if off not in lm_map:
            lm_map[off] = (bytes.fromhex(p["old"]), bytes.fromhex(p["new"]))
    lmr = []
    for o, (ol, nw) in sorted(lm_map.items()):
        so, to = add_mp_pair(ol, nw)
        lmr.append(f"    {{{o:#x}UL, {len(ol)}, {so}, {to}}},")
    avr = []
    for o, ol, nw in nometa_pk["sites"]["av-cam.bin"]:
        so, to = add_mp_pair(ol, nw)
        avr.append(f"    {{{o:#x}UL, {len(ol)}, {so}, {to}}},")
    assert len(mp_pool) <= 8192, f"ro_mp_pool too large ({len(mp_pool)} > 8192)"

    mp_base_count = len(nometa_pk["sites"]["libmpr.so"]) + len(avr)
    out.append(
        f'#define FX30_LABEL "{LABEL}"\n'
        f"#define CP_LO {CP_LO:#x}U\n"
        f"#define CP_HI {CP_HI:#x}U\n"
        f"#define AVCAM_PHYS {AVCAM_PHYS:#x}UL\n"
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"\n'
        f"#define FX30_CP_OG_COUNT {len(d_og['patches'])}\n"
        f"#define FX30_SR_COUNT {len(d_og['stored_records'])}\n"
        f"#define FX30_SC_COUNT {len(d_sc['sites'])}\n"
        f"#define FX30_MP_BASE_COUNT {mp_base_count}\n"
        f"#define FX30_MP_HDR_COUNT {len(mp4_extra_offs)}\n"
        f"#define IS_MP4_HDR(off) ({hdr_expr})"
    )
    out.append(
        "struct id_file { const char *name; unsigned char sha256[32]; };\n"
        "struct id_page { unsigned int address; unsigned char sha256[32]; };\n"
        "struct cp_site { const char *name; unsigned int address, length; const unsigned char *stock, *target; int soft; };\n"
        "struct mp_site { unsigned long offset; unsigned int length, stock_off, target_off; };\n"
        "struct av_guard { const char *name; unsigned long offset; unsigned int length; unsigned char sha256[32]; };\n"
        "struct dump_range { const char *name; unsigned int address, pages; };"
    )
    rows = [f'    {{"{n}", {c_bytes(hashlib.sha256((FW_DIR / p).read_bytes()).digest())}}},' for n, p in ID_FILES.items()]
    out.append("static const struct id_file id_files[] = {\n" + "\n".join(rows) + "\n};")
    rows = [f"    {{{a:#x}, {c_bytes(hashlib.sha256(cp[a - BASE:a - BASE + 4096]).digest())}}}," for a in ID_PAGES]
    out.append("static const struct id_page id_pages[] = {\n" + "\n".join(rows) + "\n};")
    rows = [
        f'    {{"{n}", {a:#x}, {len(o)}, {blob(o)}, {blob(t) if t is not None else "0"}, {sf}}},'
        for n, a, o, t, sf in sites
    ]
    out.append("static const struct cp_site cp_sites[] = {\n" + "\n".join(rows) + "\n};")
    out.append(f"static const unsigned char ro_mp_pool[{len(mp_pool)}] = {c_bytes(bytes(mp_pool))};")
    out.append("static const struct mp_site lm_sites[] = {\n" + "\n".join(lmr) + "\n};")
    out.append("static const struct mp_site av_sites[] = {\n" + "\n".join(avr) + "\n};")

    guards = (("unit_rows_0_2", UNIT, 0x30), ("clip_rows_2_7", CLIP + 0x20, 0x60), ("descriptors_0_3", DESC_BASE, 4 * 0x90))
    av_hi = max(o + len(ol) for o, ol, _ in nometa_pk["sites"]["av-cam.bin"])
    rows = []
    for name, o, n in guards:
        rows.append(f'    {{"{name}", {o:#x}UL, {n}, {c_bytes(hashlib.sha256(av[o:o + n]).digest())}}},')
        av_hi = max(av_hi, o + n)
    out.append("static const struct av_guard av_guards[] = {\n" + "\n".join(rows) + "\n};")
    av_lo = min([o for o, _, _ in nometa_pk["sites"]["av-cam.bin"]] + [o for _, o, _ in guards]) & ~0xFFF
    out.append(f"#define AV_LO {av_lo:#x}UL\n#define AV_HI {av_hi:#x}UL")
    rows = [f'    {{"{n}", {a:#x}, {k}}},' for n, a, k in DUMP_RANGES]
    out.append("#if DUMP\nstatic const struct dump_range dump_ranges[] = {\n" + "\n".join(rows) + "\n};\n#endif")
    write_utf8_lf(
        HERE / "fx30_expected.h",
        f"/* Generated by src/fx30_601/gen_fx30_studio.py ({CAMERA}). Do not edit. */\n"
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
        "mp4_hdr_offsets": [hex(o) for o in mp4_extra_offs],
        "av_guards": [g[0] for g in guards],
        "dump_ranges": [[n, hex(a), k] for n, a, k in DUMP_RANGES],
    }
    write_utf8_lf(HERE / "fx30_expected.json", json.dumps(facts, indent=1) + "\n")


def _merge_guards_nonoverlap(guards: list[tuple[int, bytes]], sites: list[tuple[int, bytes, bytes]]) -> list[tuple[int, bytes]]:
    merged: list[tuple[int, bytes]] = []
    seen: set[int] = set()
    spans = [(a, a + len(o)) for a, o, _ in sites]
    for goff, gbytes in sorted(guards, key=lambda x: x[0]):
        if goff in seen:
            continue
        seen.add(goff)
        gend = goff + len(gbytes)
        intervals = [(goff, gend)]
        for so, se in spans:
            if not (goff < se and so < gend):
                continue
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
        for a, z in intervals:
            if z - a >= 4:
                merged.append((a, gbytes[a - goff : z - goff]))
    return merged


def _pack_mp_pool(tables: list[list[tuple[int, int, bytes, bytes]]]) -> tuple[bytes, list[list[tuple[int, int, int, int]]]]:
    pool = bytearray()
    packed_tabs: list[list[tuple[int, int, int, int]]] = []
    for tab in tables:
        pt = []
        for off, kind, old, new in tab:
            boff = len(pool)
            pool.extend(old)
            if kind:
                pool.extend(new)
            pt.append((off, boff, len(old), kind))
        packed_tabs.append(pt)
    assert len(pool) <= 8192, f"mp_pool too large ({len(pool)} > 8192)"
    return bytes(pool), packed_tabs


def emit_fused_fx30(cp: bytes, lm: bytes, d_og: dict, d_oz: dict, d_sc: dict, v19: dict) -> None:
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

    words_s = sorted(w_out + w_lcd, key=lambda x: x[0])
    for a, b in zip(words_s, words_s[1:]):
        assert a[0] + 4 <= b[0]
    wguards = _merge_guards_nonoverlap(g_out + g_lcd, [(w, st, ch) for w, st, ch in words_s] + cp_sites)

    av_sites = sorted(v19["sites"]["av-cam.bin"], key=lambda x: x[0])
    lm_sites = sorted(v19["sites"]["libmpr.so"], key=lambda x: x[0])
    av_gc = _merge_guards_nonoverlap(v19["guards"]["av-cam.bin"], av_sites)
    lm_gc = _merge_guards_nonoverlap(v19["guards"]["libmpr.so"], lm_sites)
    av_tab = sorted([(o, 1, ol, nw) for o, ol, nw in av_sites] + [(o, 0, b, b"") for o, b in av_gc], key=lambda x: (x[0], x[1]))
    lm_tab = sorted([(o, 1, ol, nw) for o, ol, nw in lm_sites] + [(o, 0, b, b"") for o, b in lm_gc], key=lambda x: (x[0], x[1]))
    check_libmpr_pt_load0(lm, lm_tab)
    av_first = av_tab[0][0] & ~0xFFF
    av_last = max(o + len(old) for o, _, old, _ in av_tab)
    av_bytes = ((av_last - av_first) + 0xFFF) & ~0xFFF
    mp_pool, (av_p, lm_p) = _pack_mp_pool([av_tab, lm_tab])

    arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
    out = [
        "/* Generated by src/fx30_601/gen_fx30_studio.py fused safe_daily. Do not edit. */",
        '#define FUSED_LABEL "safe_daily_fx30_601"',
        f"#define CP_LO 0x{BASE:x}UL",
        "#define CP_HI 0x10000000UL",
        f"#define AVCAM_PHYS {AVCAM_PHYS:#x}UL",
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"',
        f"#define IMAGER 0x{IMAGER:x}UL",
        f"#define CTRL_DRVPARAM 0x{CTRL_DRVPARAM:x}U",
        f"#define REC 0x{REC:x}U",
        "#define MULTI_REC 1",
        f"#define N_RECS {len(modes)}",
        "#define REC_VARIANTS 2",
        f"#define REC_BYTES {len(offs)}",
        f"#define MP_AV_FIRST 0x{av_first:x}UL",
        f"#define MP_AV_BYTES 0x{av_bytes:x}UL",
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
        "static const struct cp_site cp_sites[] = {",
        *cp_rows,
        "};",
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
    write_utf8_lf(HERE / "expected_fused_safe_daily_fx30.h", "\n".join(out) + "\n")


def main() -> None:
    assert (FW_DIR / "version.txt").read_text(encoding="utf8").strip() == VERSION_TXT
    cp = (FW_DIR / "cpapp-b.bin").read_bytes()
    av = (FW_DIR / "av-cam.bin").read_bytes()
    lm = (FW_DIR / "libmpr.so").read_bytes()

    d_og = build_design_ogsq(cp)
    d_oz = build_design_outsz(cp)
    d_sc = build_design_lcd32(cp)
    d_hd = build_design_hdmi32(cp, d_sc)
    d_fl = build_design_ogfile_nometa(av, lm)
    d_mp4 = build_design_mp4(lm)
    d_si = build_design_xavcsi(av, lm)
    d_v60 = build_design_v60(av, lm)
    d_nr = build_design_nr_off(cp)
    d_os = build_design_fhd60_oversample(cp)
    d_ad = build_design_avdec32(av)

    # Multi-rec sensor headers
    emit_multi_rec_sites(cp, d_og, "expected_sites_ogsq_fx30_601.h")

    # Word headers (verify cross-pack zero-overlap on shared RAM words)
    emit_words_from_sites_json(d_oz, "expected_words_outsz2560_fx30_601.h", cp=None)
    emit_words_from_sites_json(d_sc, "expected_words_lcdfill_fx30_601.h", cp=cp)
    w_hd, g_hd = _extract_patch_words_cp(cp, d_hd)
    _write_words_header("hdmi32_fx30_601", "expected_words_hdmi32_fx30_601.h", w_hd, g_hd)
    emit_nr_off_words(cp, d_nr)
    w_os, g_os = _extract_patch_words_cp(cp, {"patches": d_os["sites"], "guards": d_os["guards"]})
    _write_words_header("fhd60_oversample_fx30_601", "expected_words_fhd60_oversample_fx30_601.h", w_os, g_os)

    # MP packs
    nometa_pk = load_mp_combined(
        av, lm, d_fl, None,
        "ogfile2560_nometa_fx30_601",
        "expected_mp_ogfile2560_nometa_fx30_601.h",
        "FX30 3840x2560 Long-GOP encoder tables (no NRT/level/playback)",
    )
    v19_pk = load_mp_combined(
        av, lm, d_fl, d_mp4,
        "mp4_3x2_fx30_601",
        "expected_mp_mp4_3x2_fx30_601.h",
        "FX30 3840x2560 Long-GOP + branchless guarded NRT XML + level + playback",
    )
    v19_keys = {(b, o) for b in ("av-cam.bin", "libmpr.so") for o, _, _ in v19_pk["sites"][b]}
    i19_pk = load_mp_generic(av, lm, d_si, "expected_mp_og_xavcsi_addon_fx30_601.h", "FX30 XAVC S-I delta", exclude_keys=v19_keys)
    m19_pk = load_mp_generic(av, lm, d_v60, "expected_mp_v60_cardspeed_fx30_601.h", "FX30 V60 card-speed unlock")

    # Orthogonal non-standalone MP packs trim guards across each other
    notes = trim_cross_pack_guards([v19_pk, nometa_pk, i19_pk, m19_pk])
    for pk in (nometa_pk, v19_pk, i19_pk, m19_pk):
        emit_mp_pack(pk, av, lm, notes)

    emit_avdec32_header(av, d_ad)
    emit_fx30_expected(cp, av, lm, d_og, d_oz, d_sc, nometa_pk, d_mp4)
    emit_fused_fx30(cp, lm, d_og, d_oz, d_sc, v19_pk)
    print("Generated all 11 designs/*fx30_601*.json and 13 fx30_601 headers/facts cleanly.")


if __name__ == "__main__":
    main()

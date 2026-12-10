#!/usr/bin/env python3
"""Unicorn emulation + design-guard verification for branchless guarded NRT XML across all 7 BIONZ XR Studio bodies."""
from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

try:
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
    HAS_CAPSTONE = True
except ImportError:  # pragma: no cover
    Cs = None  # type: ignore[assignment]
    HAS_CAPSTONE = False

try:
    import unicorn as uc
    from unicorn import UC_HOOK_CODE
    from unicorn import arm64_const as c64
    HAS_UNICORN = True
except ImportError:  # pragma: no cover
    uc = None  # type: ignore[assignment]
    UC_HOOK_CODE = 0
    c64 = None  # type: ignore[assignment]
    HAS_UNICORN = False

TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
FW_ROOT = WORKSPACE_ROOT / "firmwares"
DESIGNS_DIR = STUDIO_ROOT / "designs"

ASPECT_ENUM_NAMES = {1: "16:9", 2: "256:135", 3: "4:3"}
ATTR_NAMES = {
    0x23: "pixel",
    0x24: "numOfVerticalLine",
    0x25: "aspectRatio",
    0x26: "pixelAspect",
    0x27: "videoLayoutExtra",
}

INIT_BL_ROLE_ORDER = (
    "init_hdr_struct",
    "nrt_set_header",
    "std_string_dispose",
    "convert_fps",
    "nrt_set_fps",
    "nrt_set_video_group",
    "std_string_dispose",
    "init_vframe_struct",
    "lookup_video_codec",
    "convert_capture_fps",
    "nrt_set_video_frame",
    "std_string_dispose",
    "nrt_set_video_layout",
    "std_string_dispose",
    "nrt_add_audio_track",
    "std_string_assign",
    "std_string_assign",
    "std_string_assign",
    "nrt_set_device",
    "dispose_device_struct",
    "nrt_set_rec_mode",
    "conv_to_mpr2",
    "init_hdr_struct",
)

SVL_BL_ROLE_ORDER = (
    "find_parent_node",
    "count_children",
    "create_video_layout_node",
    "ss_ctor",
    "ostream_put_u32",
    "ss_str",
    "str_move_assign",
    "str_dispose",
    "ss_dtor",
    "set_xml_attr",
    "str_dispose",
    "str_dispose",
    "ss_ctor",
    "ostream_put_u32",
    "ss_str",
    "str_move_assign",
    "str_dispose",
    "ss_dtor",
    "set_xml_attr",
    "str_dispose",
    "str_dispose",
    "aspect_enum_to_string",
    "set_xml_attr",
    "str_dispose",
    "str_dispose",
    "str_dup_extra",
    "set_xml_attr",
    "str_dispose",
    "conv_bool",
    "set_xml_attr",
    "str_dispose",
)

BODIES = (
    ("fx3_702", "fx3/ghidra_targets/libmpr.so", "mp4_3x2_fx3_702.json", 0x25027C, 0x2311C0, "ILME-FX3"),
    ("a7s3_501", "a7siii/ghidra_targets/libmpr.so", "mp4_3x2_s3_501.json", 0x254110, 0x234FB8, "ILCE-7SM3"),
    ("zve1_202", "zve1/ghidra_targets/libmpr.so", "mp4_3x2_zv_202.json", 0x238108, 0x218FE8, "ZV-E1"),
    ("fx3a_200", "fx3a/ghidra_targets/libmpr.so", "mp4_3x2_fx3a_200.json", 0x24E58C, 0x22F4D0, "ILME-FX3A"),
    ("fx3a_202", None, "mp4_3x2_fx3a_202.json", 0x25027C, None, "ILME-FX3A"),
    ("a6700_200", "a6700/ghidra_targets/libmpr.so", "ogfile2560_a6700_200.json", 0x21B5AC, 0x1FC7F8, "ILCE-6700"),
    ("a7iv_602", None, "mp4_3x2_a7iv_602.json", 0x252FDC, None, "ILCE-7M4"),
)

ASLR_BASE = 0x7F10000000
STACK_BASE = 0x7F20000000
STACK_TOP = STACK_BASE + 0x20000
HEAP_BASE = 0x7F30000000
RET_SENTINEL = 0x7F40000000
STUB_EXEC = 0x7F50000000

CASES = (
    # (width, height, aspect_enum, exp_vline, exp_bvalid, exp_aspect_attr)
    (3840, 2160, 1, 2560, 0, None),
    (4096, 2160, 2, 2160, 1, "256:135"),
    (1920, 1080, 1, 1080, 1, "16:9"),
    (1280, 720, 1, 720, 1, "16:9"),
)


def _extract_bl_stubs(lm: bytes, start: int, span: int, roles: tuple[str, ...]) -> dict[int, str]:
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    bls = []
    for ins in md.disasm(lm[start : start + span], start):
        if ins.mnemonic == "bl" and ins.op_str.startswith("#0x"):
            bls.append(int(ins.op_str[1:], 16))
    assert len(bls) == len(roles), f"Expected {len(roles)} BLs at 0x{start:x}, got {len(bls)}"
    mapping: dict[int, str] = {}
    for target, role in zip(bls, roles):
        prev = mapping.get(target)
        assert prev in (None, role), f"BL target 0x{target:x} role conflict: {prev} vs {role}"
        mapping[target] = role
    return mapping


def _make_uc(img: bytes, map_base: int = ASLR_BASE) -> "uc.Uc":
    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    img_sz = ((len(img) + 0xFFF) & ~0xFFF) + 0x4000
    mu.mem_map(map_base, img_sz)
    mu.mem_write(map_base, img)
    mu.mem_map(STACK_BASE, 0x30000)
    mu.mem_map(HEAP_BASE, 0x40000)
    mu.mem_map(RET_SENTINEL, 0x1000)
    mu.mem_map(STUB_EXEC, 0x1000)
    mu.reg_write(c64.UC_ARM64_REG_CPACR_EL1, 3 << 20)
    return mu


def _run_full_init_and_svl(
    lm: bytes, V: int, svl_off: int, model_name: str, *, width: int, height: int, aspect_enum: int
) -> tuple[dict, dict]:
    init_off = V - 0x1AC
    init_stubs = _extract_bl_stubs(lm, init_off, 0x38C, INIT_BL_ROLE_ORDER)
    svl_stubs = _extract_bl_stubs(lm, svl_off, 0x300, SVL_BL_ROLE_ORDER)

    # 1. Run NrtMetaWrapper::Init
    mu = _make_uc(lm)
    this_ptr = HEAP_BASE + 0x100
    inner_nrt_ptr = HEAP_BASE + 0x200
    param_ptr = HEAP_BASE + 0x400
    mu.mem_write(this_ptr + 8, struct.pack("<Q", inner_nrt_ptr))

    param = bytearray(0x140)
    param[0x20] = 1
    struct.pack_into("<I", param, 0x24, 5)
    struct.pack_into("<I", param, 0x48, aspect_enum)
    struct.pack_into("<IIII", param, 0x4C, 24000, 1001, 24000, 1001)
    struct.pack_into("<HH", param, 0x5C, width, height)
    struct.pack_into("<I", param, 0x68, 2)
    for t in range(2):
        struct.pack_into("<III", param, 0x6C + t * 12, 1, 16, 48000)
    for off_s, text in ((0xD0, b"Sony"), (0xF0, model_name.encode("ascii")), (0x110, b"")):
        sso = param_ptr + off_s + 0x10
        struct.pack_into("<QQ", param, off_s, sso, len(text))
        param[off_s + 0x10 : off_s + 0x10 + len(text)] = text
    mu.mem_write(param_ptr, bytes(param))

    stub_addrs = {ASLR_BASE + off: role for off, role in init_stubs.items()}
    vlayout_info: dict = {}

    def on_init_code(u: "uc.Uc", addr: int, _sz: int, _ud) -> None:
        role = stub_addrs.get(addr)
        if role is None:
            return
        lr = u.reg_read(c64.UC_ARM64_REG_LR)
        if role == "init_hdr_struct":
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            u.mem_write(x0, bytes(0x50))
            u.mem_write(x0 + 0x30, struct.pack("<QQ", x0 + 0x40, 0))
        elif role in ("nrt_set_header", "nrt_set_fps", "nrt_set_device", "nrt_set_rec_mode"):
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role in ("convert_fps", "convert_capture_fps"):
            u.reg_write(c64.UC_ARM64_REG_X0, 1)
        elif role == "nrt_set_video_group":
            u.mem_write(u.reg_read(c64.UC_ARM64_REG_X3), struct.pack("<I", 0))
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "init_vframe_struct":
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            u.mem_write(x0, bytes(0x60))
            u.mem_write(x0 + 0x40, struct.pack("<QQ", x0 + 0x50, 0))
        elif role == "lookup_video_codec":
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            w_s, h_s = struct.unpack("<HH", bytes(u.mem_read(x0 + 0x3C, 4)))
            assert (w_s, h_s) == (width, height), f"SetVideoFrame must see stock ({width},{height}), got ({w_s},{h_s})"
            u.reg_write(c64.UC_ARM64_REG_X0, 0x42)
        elif role == "nrt_set_video_frame":
            u.mem_write(u.reg_read(c64.UC_ARM64_REG_X3), struct.pack("<I", 0))
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "nrt_set_video_layout":
            x2 = u.reg_read(c64.UC_ARM64_REG_X2)
            raw = bytes(u.mem_read(x2, 0x40))
            vlayout_info["raw"] = raw
            vlayout_info["pixel"], vlayout_info["numOfVerticalLine"] = struct.unpack_from("<II", raw, 0x00)
            vlayout_info["b_aspectValid"] = raw[0x08]
            vlayout_info["aspectRatio"] = struct.unpack_from("<I", raw, 0x0C)[0]
            u.mem_write(u.reg_read(c64.UC_ARM64_REG_X3), struct.pack("<I", 0))
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "nrt_add_audio_track":
            u.mem_write(u.reg_read(c64.UC_ARM64_REG_X3), struct.pack("<I", 0))
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "conv_to_mpr2":
            u.reg_write(c64.UC_ARM64_REG_X0, u.reg_read(c64.UC_ARM64_REG_X0) & 0xFFFFFFFF)
        u.reg_write(c64.UC_ARM64_REG_PC, lr)

    mu.hook_add(UC_HOOK_CODE, on_init_code)
    mu.reg_write(c64.UC_ARM64_REG_SP, STACK_TOP)
    mu.reg_write(c64.UC_ARM64_REG_LR, RET_SENTINEL)
    mu.reg_write(c64.UC_ARM64_REG_X0, this_ptr)
    mu.reg_write(c64.UC_ARM64_REG_X1, param_ptr)
    mu.emu_start(ASLR_BASE + init_off, RET_SENTINEL, count=50000)
    assert "raw" in vlayout_info, "nrt_set_video_layout was not called"

    # 2. Run XmlWriter::SetVideoLayout
    mu2 = _make_uc(lm)
    obj_ptr = HEAP_BASE + 0x100
    val_ptr = HEAP_BASE + 0x200
    vt_ptr = HEAP_BASE + 0x300
    xml_root = HEAP_BASE + 0x400
    xml_node = HEAP_BASE + 0x500
    vlayout_ptr = HEAP_BASE + 0x600
    err_ptr = HEAP_BASE + 0x700

    mu2.mem_write(STUB_EXEC, bytes.fromhex("20008052c0035fd6"))  # mov w0, #1; ret
    mu2.mem_write(vt_ptr + 0x10, struct.pack("<Q", STUB_EXEC))
    mu2.mem_write(val_ptr, struct.pack("<Q", vt_ptr))
    mu2.mem_write(obj_ptr + 8, struct.pack("<QQ", val_ptr, xml_root))
    mu2.mem_write(vlayout_ptr, vlayout_info["raw"])

    ss_values: dict[int, str] = {}
    emitted_attrs: dict[int, str] = {}
    svl_addrs = {ASLR_BASE + off: role for off, role in svl_stubs.items()}

    def write_sso(u: "uc.Uc", str_obj: int, text: str) -> None:
        b = text.encode("ascii")
        buf = str_obj + 0x10
        u.mem_write(str_obj, struct.pack("<QQ", buf, len(b)))
        u.mem_write(buf, b + b"\x00" * (16 - len(b)))

    def read_sso(u: "uc.Uc", str_obj: int) -> str:
        ptr, ln = struct.unpack("<QQ", bytes(u.mem_read(str_obj, 16)))
        return bytes(u.mem_read(ptr, ln)).decode("ascii")

    def on_svl_code(u: "uc.Uc", addr: int, _sz: int, _ud) -> None:
        role = svl_addrs.get(addr)
        if role is None:
            return
        lr = u.reg_read(c64.UC_ARM64_REG_LR)
        if role == "find_parent_node":
            u.mem_write(u.reg_read(c64.UC_ARM64_REG_X4), struct.pack("<Q", xml_root))
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "count_children":
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "create_video_layout_node":
            u.mem_write(u.reg_read(c64.UC_ARM64_REG_X4), struct.pack("<Q", xml_node))
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        elif role == "ss_ctor":
            ss_values[u.reg_read(c64.UC_ARM64_REG_X0)] = ""
        elif role == "ostream_put_u32":
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            w1 = u.reg_read(c64.UC_ARM64_REG_X1) & 0xFFFFFFFF
            ss_values[x0 - 0x10] = str(w1)
            u.reg_write(c64.UC_ARM64_REG_X0, x0)
        elif role == "ss_str":
            x8 = u.reg_read(c64.UC_ARM64_REG_X8)
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            write_sso(u, x8, ss_values[x0 - 0x18])
        elif role == "str_move_assign":
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            x1 = u.reg_read(c64.UC_ARM64_REG_X1)
            write_sso(u, x0, read_sso(u, x1))
            u.reg_write(c64.UC_ARM64_REG_X0, x0)
        elif role == "aspect_enum_to_string":
            x8 = u.reg_read(c64.UC_ARM64_REG_X8)
            x0 = u.reg_read(c64.UC_ARM64_REG_X0)
            enum_val = struct.unpack("<I", bytes(u.mem_read(x0, 4)))[0]
            write_sso(u, x8, ASPECT_ENUM_NAMES.get(enum_val, "UNKNOWN"))
        elif role == "set_xml_attr":
            attr_id = u.reg_read(c64.UC_ARM64_REG_X2) & 0xFFFFFFFF
            x3 = u.reg_read(c64.UC_ARM64_REG_X3)
            emitted_attrs[attr_id] = read_sso(u, x3)
            u.reg_write(c64.UC_ARM64_REG_X0, 0)
        u.reg_write(c64.UC_ARM64_REG_PC, lr)

    mu2.hook_add(UC_HOOK_CODE, on_svl_code)
    mu2.reg_write(c64.UC_ARM64_REG_SP, STACK_TOP)
    mu2.reg_write(c64.UC_ARM64_REG_LR, RET_SENTINEL)
    mu2.reg_write(c64.UC_ARM64_REG_X0, obj_ptr)
    mu2.reg_write(c64.UC_ARM64_REG_X1, 0xFFFFFFFF)
    mu2.reg_write(c64.UC_ARM64_REG_X2, vlayout_ptr)
    mu2.reg_write(c64.UC_ARM64_REG_X3, err_ptr)
    mu2.emu_start(ASLR_BASE + svl_off, RET_SENTINEL, count=50000)

    svl_attrs = {ATTR_NAMES.get(k, hex(k)): v for k, v in emitted_attrs.items()}
    return vlayout_info, {"ret": mu2.reg_read(c64.UC_ARM64_REG_X0) & 0xFFFFFFFF, "attrs": svl_attrs}


class TestGuardedNrtXmlBackport(unittest.TestCase):
    @unittest.skipUnless(HAS_UNICORN and HAS_CAPSTONE, "unicorn and capstone required")
    def test_all_seven_bodies_snippet_and_guards(self) -> None:
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        for body_id, _fw_rel, design_name, V, _svl, _model in BODIES:
            with self.subTest(body=body_id):
                d = json.loads((DESIGNS_DIR / design_name).read_text(encoding="utf8"))
                nrt_patches = [
                    p for p in d["patches"]
                    if p["binary"] == "libmpr.so" and (V - 0x18) <= int(p["file_off"], 16) < (V + 0x24)
                ]
                self.assertEqual(len(nrt_patches), 14, f"{body_id} must have 14 guarded NRT patches")
                span = bytearray(0x60)
                base_off = V - 0x20
                for g in d["guards"]:
                    if g["binary"] == "libmpr.so":
                        go = int(g["file_off"], 16)
                        if base_off <= go < base_off + 0x60:
                            gb = bytes.fromhex(g["bytes"])
                            span[go - base_off : go - base_off + len(gb)] = gb
                for p in nrt_patches:
                    po = int(p["file_off"], 16)
                    nb = bytes.fromhex(p["new"])
                    self.assertEqual(len(list(md.disasm(nb, po))), 1)
                    span[po - base_off : po - base_off + 4] = nb

                for w, h, asp, exp_vline, exp_bvalid, _ in CASES:
                    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
                    code_va = 0x10000000
                    param_va = 0x20000000
                    frame_va = 0x20001000
                    mu.mem_map(code_va, 0x1000)
                    mu.mem_map(param_va, 0x4000)
                    mu.mem_write(code_va + (V - 0x20) - base_off, bytes(span))
                    param = bytearray(0x80)
                    struct.pack_into("<I", param, 0x48, asp)
                    struct.pack_into("<HH", param, 0x5C, w, h)
                    mu.mem_write(param_va, bytes(param))
                    mu.mem_write(frame_va, b"\xaa" * 0xC0)
                    mu.reg_write(c64.UC_ARM64_REG_X20, param_va)
                    mu.reg_write(c64.UC_ARM64_REG_X21, frame_va + 0x70)
                    mu.reg_write(c64.UC_ARM64_REG_X26, 0)
                    mu.reg_write(c64.UC_ARM64_REG_X29, frame_va)
                    mu.emu_start(code_va, code_va + 0x44)
                    out = bytes(mu.mem_read(frame_va, 0xB8))
                    self.assertEqual(struct.unpack_from("<II", out, 0x70), (w, exp_vline))
                    self.assertEqual(out[0x78], exp_bvalid)
                    self.assertEqual(struct.unpack_from("<I", out, 0x7C)[0], asp)
                    self.assertEqual(out[0x80], 0)
                    self.assertEqual(struct.unpack_from("<QQ", out, 0x88), (frame_va + 0x98, 0))
                    self.assertEqual(out[0x98], 0)
                    self.assertEqual(struct.unpack_from("<Q", out, 0xA8)[0], 0)

    @unittest.skipUnless(HAS_UNICORN and HAS_CAPSTONE, "unicorn and capstone required")
    def test_disk_bodies_full_nrt_init_and_set_video_layout(self) -> None:
        tested = 0
        for body_id, fw_rel, design_name, V, svl_off, model in BODIES:
            if fw_rel is None or svl_off is None:
                continue
            lm_path = FW_ROOT / fw_rel
            if not lm_path.is_file():
                continue
            tested += 1
            d = json.loads((DESIGNS_DIR / design_name).read_text(encoding="utf8"))
            lm = bytearray(lm_path.read_bytes())
            for g in d["guards"]:
                if g["binary"] == "libmpr.so":
                    go = int(g["file_off"], 16)
                    gb = bytes.fromhex(g["bytes"])
                    self.assertEqual(bytes(lm[go : go + len(gb)]), gb, f"{body_id} guard mismatch @ 0x{go:x}")
            for p in d["patches"]:
                if p["binary"] == "libmpr.so":
                    po = int(p["file_off"], 16)
                    ob, nb = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
                    self.assertEqual(bytes(lm[po : po + len(ob)]), ob, f"{body_id} stock mismatch @ 0x{po:x}")
                    lm[po : po + len(nb)] = nb
            lm_bytes = bytes(lm)
            for w, h, asp, exp_vline, exp_bvalid, exp_asp_attr in CASES:
                with self.subTest(body=body_id, w=w, h=h, asp=asp):
                    vl, svl = _run_full_init_and_svl(lm_bytes, V, svl_off, model, width=w, height=h, aspect_enum=asp)
                    self.assertEqual(vl["pixel"], w)
                    self.assertEqual(vl["numOfVerticalLine"], exp_vline)
                    self.assertEqual(vl["b_aspectValid"], exp_bvalid)
                    self.assertEqual(svl["ret"], 0)
                    self.assertEqual(svl["attrs"].get("pixel"), str(w))
                    self.assertEqual(svl["attrs"].get("numOfVerticalLine"), str(exp_vline))
                    self.assertEqual(svl["attrs"].get("aspectRatio"), exp_asp_attr)
        if tested == 0:
            self.skipTest("No local libmpr.so firmware targets present")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Offline header & in-place boot-hook generator for FX3 7.02 and ZV-E1 2.02.

Reads unpacked firmware binaries and verified upstream design JSONs, asserts exact
SHA-256 fingerprints and stock bytes on every file-backed patch/guard site, and emits:
  <target>/build/body_config.h
  <target>/build/og_sites.h
  <target>/build/og_l5_records.h
  <target>/build/og_dmmwb.h          (ZV-E1 only)
  <target>/build/bt_inplace.sh
  <target>/build/og_bt_stock.h
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
WS = REPO.parent

DOM_CP, DOM_CP_STORED, DOM_AVCAM, DOM_LIBMPR, DOM_AVCAM_CODE = 0, 1, 2, 3, 4
GRP_REC, GRP_PB = 1, 2
CP_BASE = 0x108000

TARGETS = {
    "fx3_702": {
        "short": "fx3",
        "body_name": "FX3 7.02",
        "fw_dir": WS / "firmwares" / "fx3" / "extracted",
        "design_dirs": [WS / "fx3-open-gate-test" / "windows" / "tools" / "modding" / "designs"],
        "sha": {
            "startBTCore.sh": "e3fabc3c31bafb472b5f3e83d36c2e0c0fa5d1c717e7de64ca75b9ab0f9117b1",
            "cpapp-b.bin":    "c90d00d807874a5309dc1b65b203287e83608ceee513cc57b53409333fb6bcba",
            "av-cam.bin":     "0cb7e03a59b4ec3d7633664ab0f7a9477892d1aaf442b9db83a7e9a62a49bdaf",
            "libmpr.so":      "9aeef3b9edb3d011c0c90cd2387b3a47bd3b506ebfa57be39ad1a9729771b57c",
        },
        "appfw_sysmode_off": 0x08226d90,
        "sysmode_movie": 3,
        "libobj_infra_ptr_off": 0x002cde48,
        "libobj_grm_ptr_off": 0x002ce528,
        "grm_sl0_off": 0x60,
        "grm_sl1_off": 0x68,
        "key_toggle": 0x00000066,
        "avcam_phys_base": 0x401000000,
        "avcam_kva": 0xffffffc001000000,
        "has_dmmwb": 0,
        "has_playback": 1,
        "l5": {
            "imager": 0x127ab68,
            "ctrl_drvparam": 0x698,
            "rec_size": 0x15c,
            "cp_lo": 0x108000,
            "cp_hi": 0x10000000,
        },
        "mp": {"desc": 0x395108, "dsize": 0x90, "unit": 0x395068, "clip": 0x39335c, "comb": 0x2cb108},
        "designs": {
            "ogsq":     "ogsq_fx3_v2.json",
            "outsz":    "outsz2560_fx3_v1.json",
            "lcd":      "lcd32dsq_fx3_v1.json",
            "ogfile":   "ogfile2560_hs_s_fx3_v3.json",
            "ogfilesi": "ogfilesi2560_fx3_v2.json",
            "avdec":    "avdec32_fx3_v2.json",
        },
        "bt_oldpatch_sha256": "5d351573fa20fd3fef39ef4d1704c56a5b866ea02f11f5f5de6e2988baf9a9d4",
    },
    "zve1_202": {
        "short": "zve1",
        "body_name": "ZV-E1 2.02",
        "fw_dir": WS / "firmwares" / "zve1" / "extracted",
        "design_dirs": [
            WS / "sony-opengate-studio" / "designs",
            WS / "zve1-open-gate-test" / "windows" / "tools" / "modding" / "designs",
        ],
        "sha": {
            "startBTCore.sh": "653e36790fa01309a8d082bc5c593075c873dfb2d2fb5782f4b5983ec54253fa",
            "cpapp-b.bin":    "8e1ee4c48ee1c94c9edd6fe71f6633b7ba689d71ca4998feb1a421bf7b49de2a",
            "DmmCfg.bin":     "602f44a9f5675c9706ce5ea8998541e4d761e35bdf8d79b661c5e7ba75ff3792",
            "av-cam.bin":     "36b49addab28db7010966b2ac2b89b75a0c99e8a8fa0e33c331f2733d15eb455",
            "libmpr.so":      "e45dde41291cf45dd80897e0d9fa03818c1cdc14ae4d466c64f3d48af419e7cd",
        },
        "appfw_sysmode_off": 0x07e388b8,
        "sysmode_movie": 3,
        "libobj_infra_ptr_off": 0x002ea6e8,
        "libobj_grm_ptr_off": 0x002eadc8,
        "grm_sl0_off": 0x68,
        "grm_sl1_off": 0x70,
        "key_toggle": 0x00000066,
        "avcam_phys_base": 0x401000000,
        "avcam_kva": 0xffffffc001000000,
        "has_dmmwb": 1,
        "has_playback": 0,
        "l5": {
            "imager": 0x17f1f64,
            "ctrl_drvparam": 0x684,
            "rec_size": 0x170,
            "cp_lo": 0x108000,
            "cp_hi": 0x10000000,
        },
        "dmmwb": {
            "design": "dmmwb_zv_v1.json",
            "globals": 0x019cf000,
            "g_workspace": 0x8f0,
            "g_units": 0x444,
            "ws_units_at": 0x107e0,
            "n_obj": 0x580,
            "obj": 0x50,
            "busy_key": 0x57f,
            "dmm_units_base": 0x257b07c,
            "parent_addrs": [0x0257da84, 0x0257da98],
        },
        "mp": {"desc": 0x38f8e8, "dsize": 0x88, "unit": 0x38f848, "clip": 0x38d7ec, "comb": 0x2d32b8 - 0x205c0},
        "designs": {
            "ogsq":     "ogsq_zv_v3.json",
            "outsz":    "outsz2560_zv_v1.json",
            "lcd":      "lcdfill_zv_v2.json",
            "ogfile":   "ogfile2560_hs_s_zv_v2.json",
            "ogfilesi": "ogfilesi2560_zv_v1.json",
        },
    },
}


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def find_design(cfg: dict, name: str) -> dict:
    for d in cfg["design_dirs"]:
        p = d / name
        if p.is_file():
            return json.loads(p.read_text(encoding="utf8"))
    raise FileNotFoundError(f"Design {name} not found in {cfg['design_dirs']}")


def emit_c_bytes(lines: list[str], name: str, data: bytes, include_sha_macro: bool = True):
    digest = hashlib.sha256(data).digest()
    lines.append(f"#define {name}_LEN {len(data)}u")
    if include_sha_macro:
        lines.append(f"static const uint8_t {name}_SHA256[32] = {{")
        lines.append("    " + ",".join(f"0x{b:02x}" for b in digest[:16]) + ",")
        lines.append("    " + ",".join(f"0x{b:02x}" for b in digest[16:]))
        lines.append("};")
    lines.append(f"static const uint8_t {name}[{len(data)}] = {{")
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        lines.append("    " + ",".join(f"0x{b:02x}" for b in chunk) + ",")
    lines.append("};")


def split_changed_runs(addr: int, old: bytes, new: bytes, max_chunk: int = 32):
    """Split a large patch block into minimal contiguous changed-byte runs (<= max_chunk)."""
    assert len(old) == len(new)
    runs = []
    i = 0
    n = len(old)
    while i < n:
        if old[i] != new[i]:
            j = i
            while j < n and (old[j] != new[j] or (j + 1 < n and old[j + 1] != new[j + 1])):
                j += 1
                if j - i >= max_chunk:
                    break
            runs.append((addr + i, old[i:j], new[i:j]))
            i = j
        else:
            i += 1
    return runs


def verify_cp_bytes(cp: bytes, addr: int, expect: bytes, label: str, allow_bss: bool = False):
    off = addr - CP_BASE
    if 0 <= off and off + len(expect) <= len(cp):
        got = cp[off:off + len(expect)]
        assert got == expect, f"cpapp mismatch at {hex(addr)} ({label}): got {got.hex()} want {expect.hex()}"
    else:
        assert allow_bss and off >= len(cp) and addr < 0x10000000, (
            f"cpapp address out of range at {hex(addr)} ({label})"
        )


def build_bt_inplace(target_name: str, stock_bt: bytes) -> bytes:
    if target_name == "fx3_702":
        patched = (
            b"#!/bin/sh\n"
            b"echo>/tmp/og_bt.log\n"
            b"(n=0;while [ ! -x /setting/opengated ] && [ $n -lt 60 ];do sleep 1;n=$((n+1));done;"
            b"/setting/opengated --from-fserr </dev/null >/dev/null 2>&1)&\n"
            b"/usr/bin/btproperty.elf &\n"
            b"while :\n"
            b"do\n"
            b"    pidof btproperty.elf > /tmp_bt/bsa_s_pid\n"
            b"    invalid=`cat /tmp_bt/bsa_s_pid | grep -c \"\\s\"`\n"
            b"    if [ \"$invalid\" = \"0\" ];\n"
            b"    then\n"
            b"        if [ -s /tmp_bt/bsa_s_pid ];\n"
            b"        then\n"
            b"            break\n"
            b"        else\n"
            b"            :\n"
            b"        fi\n"
            b"    else\n"
            b"        :\n"
            b"    fi\n"
            b"done\n"
        )
    elif target_name == "zve1_202":
        patched = (
            b"#!/bin/sh\n"
            b"echo>/tmp/og_bt.log\n"
            b"(n=0;while [ ! -x /setting/opengated ] && [ $n -lt 60 ];do sleep 1;n=$((n+1));done;"
            b"/setting/opengated --from-fserr </dev/null >/dev/null 2>&1)&\n"
            b"if [ -e /dev/ttyBT ];then BTDEV=\"/dev/ttyBT\";else BTDEV=\"/dev/ttyAMA3\";fi\n"
            b"if [ ! -e /tmp_bt/DEBUG ];then\n"
            b" if [ ! -e /tmp_bt/NOTLOAD ];then\n"
            b"  /usr/bin/bsa_server -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -p /usr/bin/bt_firm.hcd -all=0 &\n"
            b" else\n"
            b"  /usr/bin/bsa_server -r 14 -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -all=0 &\n"
            b" fi\n"
            b"else\n"
            b" if [ ! -e /tmp_bt/NOTLOAD ];then\n"
            b"  [ -e /log/snoop.cfa ] && mv -f /log/snoop.cfa /log/snoop_previous.cfa\n"
            b"  [ -e /log/bsa_log.txt ] && mv -f /log/bsa_log.txt /log/bsa_log_previous.txt\n"
            b"  /usr/bin/bsa_server -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -b /log/snoop.cfa -p /usr/bin/bt_firm.hcd -all=5 > /log/bsa_log.txt &\n"
            b" else\n"
            b"  [ -e /log/snoop.cfa ] && mv -f /log/snoop.cfa /log/snoop_previous.cfa\n"
            b"  [ -e /log/bsa_log.txt ] && mv -f /log/bsa_log.txt /log/bsa_log_previous.txt\n"
            b"  /usr/bin/bsa_server -r 14 -k /tmp_bt/ble_local_keys -u /tmp_bt/ -d $BTDEV -b /log/snoop.cfa -all=5 > /log/bsa_log.txt &\n"
            b" fi\n"
            b"fi\n"
        )
    else:
        raise ValueError(target_name)

    pad = len(stock_bt) - len(patched)
    assert pad >= 2, f"{target_name}: patched startBTCore.sh ({len(patched)} B) exceeds stock ({len(stock_bt)} B)"
    patched = patched + b"#" + b" " * (pad - 2) + b"\n"
    assert len(patched) == len(stock_bt)
    return patched


def generate_target(target_name: str):
    cfg = TARGETS[target_name]
    fw = cfg["fw_dir"]
    build_dir = REPO / target_name / "build"
    build_dir.mkdir(parents=True, exist_ok=True)

    # 1. Load & verify unpacked firmware binaries
    stock_bt = (fw / "nflasha15_usr" / "bin" / "startBTCore.sh").read_bytes()
    cp       = (fw / "nflasha8_cp" / "cpapp-b.bin").read_bytes()
    av       = (fw / "nflasha3_system" / "av-cam.bin").read_bytes()
    lm       = (fw / "nflasha15_usr" / "lib" / "libmpr.so").read_bytes()

    assert sha256_hex(stock_bt) == cfg["sha"]["startBTCore.sh"]
    assert sha256_hex(cp)       == cfg["sha"]["cpapp-b.bin"]
    assert sha256_hex(av)       == cfg["sha"]["av-cam.bin"]
    assert sha256_hex(lm)       == cfg["sha"]["libmpr.so"]
    if cfg["has_dmmwb"]:
        dmmcfg = (fw / "nflasha8_cp" / "DmmCfg.bin").read_bytes()
        assert sha256_hex(dmmcfg) == cfg["sha"]["DmmCfg.bin"]
    else:
        dmmcfg = b""

    # 2. Build & syntax-check bt_inplace.sh + emit og_bt_stock.h
    patched_bt = build_bt_inplace(target_name, stock_bt)
    bt_inplace_path = build_dir / "bt_inplace.sh"
    bt_inplace_path.write_bytes(patched_bt)
    subprocess.run(["sh", "-n", str(bt_inplace_path)], check=True)

    bt_stock_lines = [
        f"/* Auto-generated by gen_target.py -- factory-stock /usr/bin/startBTCore.sh ({len(stock_bt)} B) */",
        "#pragma once",
        "#include <stdint.h>",
    ]
    emit_c_bytes(bt_stock_lines, "OG_BT_STOCK", stock_bt, include_sha_macro=False)
    digest = hashlib.sha256(stock_bt).digest()
    bt_stock_lines.append("static const uint8_t OG_BT_STOCK_HEADER_SHA256[32] = {")
    bt_stock_lines.append("    " + ",".join(f"0x{b:02x}" for b in digest[:16]) + ",")
    bt_stock_lines.append("    " + ",".join(f"0x{b:02x}" for b in digest[16:]))
    bt_stock_lines.append("};")
    (build_dir / "og_bt_stock.h").write_text("\n".join(bt_stock_lines) + "\n", encoding="utf8")

    # 3. Collect sites & guards across all designs for this target
    sites = []   # (dom, grp, addr, old_b, new_b, step_idx)
    guards = []  # (dom, grp, addr, expect_b)

    # 3a. ogsq (sensor + stored records)
    ogsq = find_design(cfg, cfg["designs"]["ogsq"])
    assert ogsq["artifact_sha256"] == cfg["sha"]["cpapp-b.bin"]
    for p in ogsq["patches"]:
        addr = int(p["addr"], 16)
        old_b, new_b = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        verify_cp_bytes(cp, addr, old_b, f"ogsq@{hex(addr)}")
        for ra, ro, rn in split_changed_runs(addr, old_b, new_b, max_chunk=32):
            sites.append((DOM_CP, GRP_REC, ra, ro, rn, 1))

    # 3b. outsz2560 & lcd
    for step_idx, key in ((2, "outsz"), (4, "lcd")):
        d = find_design(cfg, cfg["designs"][key])
        assert d["kind"] == "ram_words"
        if "artifact_sha256" in d:
            assert d["artifact_sha256"] == cfg["sha"]["cpapp-b.bin"]
        for s in d["sites"]:
            addr = int(s["ram_address"], 16)
            old_b, new_b = bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
            assert len(old_b) == len(new_b) == 4
            verify_cp_bytes(cp, addr, old_b, f"{key}-site", allow_bss=True)
            sites.append((DOM_CP, GRP_REC, addr, old_b, new_b, step_idx))
        for g in d["guards"]:
            addr = int(g["ram_address"], 16)
            gb = bytes.fromhex(g["bytes"])
            assert 1 <= len(gb) <= 64
            verify_cp_bytes(cp, addr, gb, f"{key}-guard", allow_bss=True)
            guards.append((DOM_CP, GRP_REC, addr, gb))

    # 3c. ogfile & ogfilesi (av-cam.bin + libmpr.so)
    mp = cfg["mp"]
    assert struct.unpack("<4I", av[mp["unit"] + 0x20:mp["unit"] + 0x30]) == (0x486, 0x474, 0x477, 0x47A)
    assert struct.unpack("<4I", av[mp["clip"] + 0x50:mp["clip"] + 0x60]) == (1, 3840, 2160, 23)
    guards.append((DOM_AVCAM, GRP_REC, mp["unit"] + 0x20, av[mp["unit"] + 0x20:mp["unit"] + 0x30]))
    guards.append((DOM_AVCAM, GRP_REC, mp["clip"] + 0x50, av[mp["clip"] + 0x50:mp["clip"] + 0x60]))
    guards.append((DOM_LIBMPR, GRP_REC, 0, lm[:16]))

    for step_idx, key in ((3, "ogfile"), (5, "ogfilesi")):
        d = find_design(cfg, cfg["designs"][key])
        assert d["artifact_sha256"]["av-cam.bin"] == cfg["sha"]["av-cam.bin"]
        assert d["artifact_sha256"]["libmpr.so"]  == cfg["sha"]["libmpr.so"]
        code_ok = {int(g["site"], 16): g["guards"] for g in d.get("libmpr_code_guards", [])}
        code_offs = {int(p["file_off"], 16) for p in d["patches"] if p.get("binary") == "libmpr.so" and p.get("code")}

        for desc in d["descriptors"]:
            o = mp["desc"] + desc["descriptor"] * mp["dsize"] + 0x28
            assert struct.unpack_from("<I", av, o)[0] == desc["profile_key"]
            guards.append((DOM_AVCAM, GRP_REC, o, av[o:o + 4]))

        for p in d["patches"]:
            off = int(p["file_off"], 16)
            old_b, new_b = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
            assert 1 <= len(old_b) <= 16 and len(old_b) == len(new_b) and old_b != new_b
            if p["binary"] == "av-cam.bin":
                assert av[off:off + len(old_b)] == old_b
                sites.append((DOM_AVCAM, GRP_REC, off, old_b, new_b, step_idx))
            elif p["binary"] == "libmpr.so":
                assert lm[off:off + len(old_b)] == old_b
                sites.append((DOM_LIBMPR, GRP_REC, off, old_b, new_b, step_idx))
                if off in code_ok:
                    for cg in code_ok[off]:
                        ga, gb = int(cg["file_off"], 16), bytes.fromhex(cg["bytes"])
                        assert lm[ga:ga + len(gb)] == gb and 1 <= len(gb) <= 16
                        guards.append((DOM_LIBMPR, GRP_REC, ga, gb))
                elif p.get("code"):
                    for delta in (-8, -4, 4, 8):
                        ga = off + delta
                        if ga not in code_offs:
                            guards.append((DOM_LIBMPR, GRP_REC, ga, lm[ga:ga + 4]))
                else:
                    assert (off - 6 - mp["comb"]) % 0x18 == 0
                    guards.append((DOM_LIBMPR, GRP_REC, off - 6, lm[off - 6:off]))
            else:
                raise ValueError(p["binary"])

    # 3d. Playback (FX3 only)
    if cfg["has_playback"]:
        avd = find_design(cfg, cfg["designs"]["avdec"])
        assert avd["artifact_sha256"] == cfg["sha"]["av-cam.bin"]
        for s in avd["code_sites"]:
            off = int(s["file_off"], 16)
            old_b, new_b = bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
            assert len(old_b) == len(new_b) == 4 and av[off:off + 4] == old_b
            sites.append((DOM_AVCAM_CODE, GRP_PB, off, old_b, new_b, 6))
        for s in avd["data_sites"]:
            off = int(s["file_off"], 16)
            old_b, new_b = bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
            assert av[off:off + len(old_b)] == old_b
            sites.append((DOM_AVCAM, GRP_PB, off, old_b, new_b, 6))
        for g in avd["data_guards"]:
            off = int(g["file_off"], 16)
            gb = bytes.fromhex(g["bytes"])
            assert av[off:off + len(gb)] == gb
            guards.append((DOM_AVCAM, GRP_PB, off, gb))

    # Deduplicate guards and sort sites/guards; verify zero overlaps
    seen_sites = set()
    for dom, _grp, addr, old_b, _new, _step in sites:
        nd = DOM_AVCAM if dom == DOM_AVCAM_CODE else dom
        for k in range(len(old_b)):
            key = (nd, addr + k)
            assert key not in seen_sites, f"overlapping site dom={dom} addr={hex(addr + k)}"
            seen_sites.add(key)

    dedup_guards = {}
    for dom, grp, addr, gb in guards:
        nd = DOM_AVCAM if dom == DOM_AVCAM_CODE else dom
        assert not any((nd, addr + k) in seen_sites for k in range(len(gb))), f"guard overlaps site at {hex(addr)}"
        dedup_guards.setdefault((dom, addr, gb), grp)
    guards_unique = [(dom, grp, addr, gb) for (dom, addr, gb), grp in dedup_guards.items()]
    guards_unique.sort(key=lambda x: (x[0], x[2]))
    sites.sort(key=lambda x: (x[5], x[0], x[2]))

    # Pack OG_POOL
    pool = bytearray()
    guard_rows = []
    for dom, grp, addr, eb in guards_unique:
        assert 1 <= len(eb) <= 64
        off = len(pool)
        pool.extend(eb)
        guard_rows.append((dom, grp, len(eb), off, addr))
    site_rows = []
    for dom, grp, addr, ob, nb, step in sites:
        assert 1 <= len(ob) <= 64
        oo = len(pool)
        pool.extend(ob)
        no = len(pool)
        pool.extend(nb)
        site_rows.append((dom, grp, len(ob), step, oo, no, addr))
    assert len(pool) < 65536, f"OG_POOL too large ({len(pool)} B)"

    L = [
        f"/* Auto-generated by gen_target.py for {cfg['body_name']}. Do not edit. */",
        "#ifndef OG_SITES_H",
        "#define OG_SITES_H",
        "#include <stdint.h>",
        "",
        "enum { DOM_CP = 0, DOM_CP_STORED = 1, DOM_AVCAM = 2, DOM_LIBMPR = 3, DOM_AVCAM_CODE = 4 };",
        "enum { GRP_REC = 1, GRP_PB = 2 };",
        f"#define OG_GUARD_COUNT {len(guard_rows)}u",
        f"#define OG_SITE_COUNT  {len(site_rows)}u",
        "",
        "struct og_guard { uint8_t dom; uint8_t grp; uint8_t len; uint8_t _pad; uint16_t off; uint16_t _pad2; uint32_t addr; };",
        "struct og_site  { uint8_t dom; uint8_t grp; uint8_t len; uint8_t step; uint16_t old_off; uint16_t new_off; uint32_t addr; };",
        "",
        f"static const uint8_t OG_POOL[{len(pool)}] = {{",
    ]
    for i in range(0, len(pool), 16):
        L.append("    " + ", ".join(f"0x{b:02x}" for b in pool[i:i + 16]) + ",")
    L += ["};", "", f"static const struct og_guard OG_GUARDS[{len(guard_rows)}] = {{"]
    for dom, grp, ln, off, addr in guard_rows:
        L.append(f"    {{ {dom}, {grp}, {ln}, 0, {off}u, 0, 0x{addr:08x}u }},")
    L += ["};", "", f"static const struct og_site OG_SITES[{len(site_rows)}] = {{"]
    for dom, grp, ln, step, oo, no, addr in site_rows:
        L.append(f"    {{ {dom}, {grp}, {ln}, {step}, {oo}u, {no}u, 0x{addr:08x}u }},")
    L += ["};", "#endif"]
    (build_dir / "og_sites.h").write_text("\n".join(L) + "\n", encoding="utf8")

    # 4. Emit og_l5_records.h
    l5 = cfg["l5"]
    rec_sz = l5["rec_size"]
    assert ogsq["record_size"] == rec_sz
    modes = sorted(int(m, 16) for m in ogsq["stored_records"])
    assert len(modes) == 2
    offs = None
    stock_recs, new_recs = [], []
    for m in modes:
        sr = ogsq["stored_records"][hex(m)]
        o = [int(x, 16) for x in sr["offsets_that_differ"]]
        assert offs is None or o == offs
        offs = o
        stm, nwm = [], []
        for v in ("ntsc", "pal"):
            s, n = bytes.fromhex(sr[v]["stock"]), bytes.fromhex(sr[v]["design"])
            assert len(s) == len(n) == rec_sz and s[6] == s[7] == 1
            assert all(s[k] == n[k] for k in range(rec_sz) if k not in o)
            stm.append(bytes(s[k] for k in o))
            nwm.append(bytes(n[k] for k in o))
        assert len({stm[0], stm[1], nwm[0], nwm[1]}) == 4
        stock_recs.append(stm)
        new_recs.append(nwm)

    hx = lambda b: ", ".join(f"0x{x:02x}" for x in b)
    arr = lambda t: "{ " + ", ".join("{ " + ", ".join("{ " + hx(v) + " }" for v in m) + " }" for m in t) + " }"
    rL = [
        f"/* Auto-generated by gen_target.py for {cfg['body_name']} L5 stored records. Do not edit. */",
        "#ifndef OG_L5_RECORDS_H",
        "#define OG_L5_RECORDS_H",
        f"#define L5_IMAGER        0x{l5['imager']:08x}u",
        f"#define L5_CTRL_DRVPARAM 0x{l5['ctrl_drvparam']:03x}u",
        f"#define L5_REC           0x{rec_sz:03x}u",
        f"#define L5_CP_LO         0x{l5['cp_lo']:08x}u",
        f"#define L5_CP_HI         0x{l5['cp_hi']:08x}u",
        f"#define N_RECS {len(modes)}",
        "#define REC_VARIANTS 2",
        '#define REC_VARIANTS_TEXT "NTSC 60 Hz or PAL 50 Hz"',
        f"#define REC_BYTES {len(offs)}",
        f"static const uint32_t rec_modes[N_RECS] = {{ {', '.join(f'0x{m:x}' for m in modes)} }};",
        'static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };',
        f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(f'0x{k:x}' for k in offs)} }};",
        f"static const uint8_t rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = {arr(stock_recs)};",
        f"static const uint8_t rec_new[N_RECS][REC_VARIANTS][REC_BYTES]   = {arr(new_recs)};",
        "#endif",
    ]
    (build_dir / "og_l5_records.h").write_text("\n".join(rL) + "\n", encoding="utf8")

    # 5. Emit og_dmmwb.h if has_dmmwb
    if cfg["has_dmmwb"]:
        dm = cfg["dmmwb"]
        djson = find_design(cfg, dm["design"])
        assert len(djson["sites"]) == 1
        st = djson["sites"][0]
        s_addr = int(st["ram_address"], 16)
        s_old, s_new = bytes.fromhex(st["old"]), bytes.fromhex(st["new"])
        foff = int(st.get("file_offset") or st["file_offset_of_the_same_field"], 16)
        assert dmmcfg[foff:foff + 4] == s_old
        rec_foff = foff - 12
        rec_ram = s_addr - 12
        rec_bytes = dmmcfg[rec_foff:rec_foff + 20]
        # Locate the two parent key 0x38 records in DmmCfg.bin directly:
        # unit record layout: 20 bytes: u32 pad, u32 type=0x14, u32 key=0x38, u32 size, u32 flags=0x10f
        parent_pattern = struct.pack("<IIIII", 0, 0x14, 0x38, 28311552, 0x10f)
        assert dmmcfg.count(parent_pattern) == 2, (
            f"expected 2 parent 0x38 records in DmmCfg.bin, got {dmmcfg.count(parent_pattern)}"
        )
        parents = []
        for p_ram in dm["parent_addrs"]:
            assert (p_ram - dm["dmm_units_base"]) % 20 == 0
            parents.append((p_ram, parent_pattern))
        dL = [
            f"/* Auto-generated by gen_target.py for {cfg['body_name']} DMM raw write buffer. Do not edit. */",
            "#ifndef OG_DMMWB_H",
            "#define OG_DMMWB_H",
            "#include <stdint.h>",
            f"#define DMM_GLOBALS     0x{dm['globals']:08x}u",
            f"#define DMM_G_WORKSPACE 0x{dm['g_workspace']:03x}u",
            f"#define DMM_G_UNITS     0x{dm['g_units']:03x}u",
            f"#define DMM_WS_UNITS_AT 0x{dm['ws_units_at']:05x}u",
            f"#define DMM_N_OBJ       0x{dm['n_obj']:03x}u",
            f"#define DMM_OBJ         0x{dm['obj']:02x}u",
            f"#define DMM_BUSY_KEY    0x{dm['busy_key']:03x}u",
            "struct dmm_site { uint32_t address; uint8_t stock[4]; uint8_t changed[4]; };",
            "static const struct dmm_site dmm_sites[1] = {",
            f"    {{ 0x{s_addr:08x}u, {{ {hx(s_old)} }}, {{ {hx(s_new)} }} }},",
            "};",
            "struct dmm_rec { uint32_t address; uint32_t site_off; uint8_t file[20]; };",
            "static const struct dmm_rec dmm_recs[1] = {",
            f"    {{ 0x{rec_ram:08x}u, 12u, {{ {hx(rec_bytes)} }} }},",
            "};",
            "static const struct dmm_rec dmm_parents[2] = {",
        ]
        for pram, pb in parents:
            dL.append(f"    {{ 0x{pram:08x}u, 0xffu, {{ {hx(pb)} }} }},")
        dL += ["};", "#endif"]
        (build_dir / "og_dmmwb.h").write_text("\n".join(dL) + "\n", encoding="utf8")

    # 6. Emit body_config.h
    bt_digest = hashlib.sha256(stock_bt).digest()
    bc = [
        f"/* Auto-generated by gen_target.py for {cfg['body_name']}. Do not edit. */",
        "#pragma once",
        "#include <stdint.h>",
        f'#define OG_BODY_NAME            "{cfg["body_name"]}"',
        f"#define OG_APPFW_SYSMODE_OFF    0x{cfg['appfw_sysmode_off']:08x}ULL",
        f"#define OG_SYSMODE_MOVIE        {cfg['sysmode_movie']}u",
        f"#define OG_LIBOBJ_INFRA_PTR_OFF 0x{cfg['libobj_infra_ptr_off']:08x}ULL",
        f"#define OG_LIBOBJ_GRM_PTR_OFF   0x{cfg['libobj_grm_ptr_off']:08x}ULL",
        f"#define OG_GRM_SL0_OFF          0x{cfg['grm_sl0_off']:02x}ULL",
        f"#define OG_GRM_SL1_OFF          0x{cfg['grm_sl1_off']:02x}ULL",
        f"#define OG_KEY_TOGGLE           0x{cfg['key_toggle']:08x}u",
        f"#define OG_AVCAM_PHYS_BASE      0x{cfg['avcam_phys_base']:09x}ULL",
        f"#define OG_AVCAM_KVA            0x{cfg['avcam_kva']:016x}ULL",
        f"#define OG_HAS_DMMWB            {cfg['has_dmmwb']}",
        f"#define OG_HAS_PLAYBACK         {cfg['has_playback']}",
        "#define OG_TALLY_LEDS           { 0x6a, 0x83, 0x67, 0xd2 }",
        f"#define OG_BT_STOCK_SIZE        {len(stock_bt)}u",
        "static const uint8_t OG_BT_STOCK_SHA256[32] = {",
        "    " + ",".join(f"0x{b:02x}" for b in bt_digest[:16]) + ",",
        "    " + ",".join(f"0x{b:02x}" for b in bt_digest[16:]),
        "};",
    ]
    if "bt_oldpatch_sha256" in cfg:
        op = bytes.fromhex(cfg["bt_oldpatch_sha256"])
        bc.append("#define OG_HAS_BT_OLDPATCH 1")
        bc.append("static const uint8_t OG_BT_OLDPATCH_SHA256[32] = {")
        bc.append("    " + ",".join(f"0x{b:02x}" for b in op[:16]) + ",")
        bc.append("    " + ",".join(f"0x{b:02x}" for b in op[16:]))
        bc.append("};")
    (build_dir / "body_config.h").write_text("\n".join(bc) + "\n", encoding="utf8")

    print(
        f"GEN   {target_name}: guards={len(guard_rows)}, sites={len(site_rows)}, "
        f"pool={len(pool)} B, bt={len(stock_bt)} B (sha256={sha256_hex(patched_bt)[:12]}...)"
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=tuple(TARGETS.keys()))
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    if args.all:
        for t in TARGETS:
            generate_target(t)
    elif args.target:
        generate_target(args.target)
    else:
        ap.error("specify --target or --all")


if __name__ == "__main__":
    main()

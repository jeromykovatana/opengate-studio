#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate ZV-E1 2.02 volatile RAM patch headers for Open Gate Studio.

Generates in the current source directory:
  - expected_sites_ogsq_zv_v3.h             (L5/L6: 0x8c0 + 0x820 MULTI_REC NTSC/PAL, 40 cp_sites + 2 stored records)
  - expected_mp_ogfile2560_hs_s_zv_v3.h     (V19/V20: 23.98p/25p/29.97p 149 av-cam + 24 libmpr incl. mp4_3x2 = 173 sites)
  - expected_mp_ogfile2560_hs_s_zv_nometa.h (L19/L20: 23.98p/25p/29.97p fallback 149 av-cam + 4 libmpr = 153 sites)
  - expected_words_hdmi32_zv_202.h          (H16/H17: hdmi32_zv_202 Thumb-2 -> 4-byte ram_word)
  - expected_mp_og_highbitrate_zv_202.h     (B19/B20: og_highbitrate_zv_202)
  - expected_mp_og_xavcsi_addon_zv_202.h    (I19/I20: orthogonal delta of og_xavcsi_zv_202, 32 sites)
  - expected_words_hfr_fallback_zv_202.h    (R16/R17: hfr_fallback_zv_202 WORDS_ORDERED cpapp cave+hooks)
  - expected_mp_hfr_fallback_zv_202.h       (R19/R20: hfr_fallback_zv_202 MP_LM_ORDERED 149 av-cam + libmpr)
  - expected_mp_og_highbitrate_30p_zv_202.h (T19/T20: og_highbitrate_30p_zv_202 52 av-cam + 26 guards)
  - expected_sites_og_fhd60_3x2_zv_202.h    (K5/K6: 0x0ae0 MULTI_REC NTSC/PAL, 11 sensor/rec sites)
  - expected_words_og_fhd60_3x2_zv_202.h    (K16/K17: og_fhd60_3x2_zv_202 WORDS_ORDERED cpapp cave+hooks)
  - expected_ad_og_fhd60_3x2_zv_202.h       (K29/K30: og_fhd60_3x2_zv_202 A0-unit + A3-clip)
  - expected_mp_og_fhd60_3x2_zv_202.h       (K19/K20: og_fhd60_3x2_zv_202 MP_LM_ORDERED A1-desc/A2-prof + libmpr)

Enforces ELF64 PT_LOAD[0] bounds, cpapp-b.bin 0x108000 RAM bounds, av-cam.bin bounds,
internal non-overlap, and CRITICAL cross-pack guard-vs-site disjointness across V19, L19, B19, I19.
"""
import argparse
import hashlib
import json
import os
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
WS_ROOT = STUDIO_ROOT.parent
DEFAULT_FW_DIR = Path(
    os.environ.get("SONY_FW_DIR", str(WS_ROOT / "firmwares/zve1/ghidra_targets"))
)
STUDIO_DES = Path(os.environ.get("STUDIO_DESIGNS_DIR", str(STUDIO_ROOT / "designs")))

# av-cam.bin / libmpr.so constants for ZV-E1 2.02 (from ogfile2560_hs_s_zv_v1)
AV_DESC, AV_DSIZE, AV_DTAIL, AV_NDESC, AV_UNIT, AV_CLIP = 0x38F8E8, 0x88, 8, 647, 0x38F848, 0x38D7EC
AV_PROFILES = ((0x3A50A0, 350), (0x3BAEA0, 299))
AV_PROFILE_END = 0x3BAEA0 + 299 * 0x100
LIBMPR_COMB = 0x2D32B8 - 0x205C0
CPAPP_BASE = 0x108000


def scan_rate30_longgop_zv(av: bytes, existing_av: set[int]) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    """Build ZV-E1 av-cam 29.97p (rate code 2) Long-GOP descriptors/profiles and key guards."""
    df = lambda off: off - AV_DTAIL if off >= 0x5C else off
    prof_off: dict[int, int] = {}
    for pbase, pcnt in AV_PROFILES:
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
        for k in range(AV_NDESC):
            o = AV_DESC + k * AV_DSIZE
            codecid, infr, codfr, _f0c, _cls, chroma, bitl = struct.unpack_from("<7I", av, o)
            if codecid != codec or infr != 0 or codfr != 2 or (chroma, bitl) not in groups:
                continue
            if struct.unpack_from("<HH", av, o + df(0x7E)) != (w, h0):
                continue
            key = struct.unpack_from("<I", av, o + 0x28)[0]
            assert (o + df(0x80)) not in existing_av and av[o + df(0x80) : o + df(0x80) + 2] == old_h
            new_sites.append((o + df(0x80), old_h, new_h))
            new_guards.append((o + 0x28, av[o + 0x28 : o + 0x2C]))
            if key in seen_prof:
                continue
            seen_prof.add(key)
            po = prof_off[key]
            assert struct.unpack_from("<HH", av, po + 4) == (w, h0) and struct.unpack_from("<II", av, po + 0x34) == (w, h0)
            assert struct.unpack_from("<H", av, po + 0x56)[0] == 0
            new_sites.append((po + 6, old_h, new_h))
            new_sites.append((po + 0x38, old_hi, new_hi))
            if struct.unpack_from("<HH", av, po + 0x8A) == (w, h0):
                new_sites.append((po + 0x8C, old_h, new_h))
    assert len(new_sites) == 48, f"Expected 48 rate-2 Long-GOP sites on ZV-E1, got {len(new_sites)}"
    return new_sites, new_guards


def emit_multi_rec_sites_zv(cp: bytes, design_name: str = "ogsq_zv_v3", header_name: str = "expected_sites_ogsq_zv_v3.h") -> None:
    d = json.loads(resolve_design(design_name).read_text(encoding="utf8"))
    rec_size = 0x170
    assert d["artifact_sha256"] == hashlib.sha256(cp).hexdigest() and d["record_size"] == rec_size
    sites = sorted((int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d["patches"])
    assert len(sites) == 40
    cp_end = CPAPP_BASE + len(cp)
    out = [
        f"/* Generated by gen_zv_studio.py from designs/{design_name}.json (ZV-E1 2.02). Do not edit. */",
        f"/* {len(sites)} sites, {sum(len(o) for _, o, _ in sites)} bytes, MULTI_REC ({', '.join(d['mode_ids'])}). */",
    ]
    rows = []
    for k, (a, old, new) in enumerate(sites):
        assert len(old) == len(new) and old != new and cp[a - CPAPP_BASE : a - CPAPP_BASE + len(old)] == old
        lo, hi = a & ~63, (a + len(old) + 63) & ~63
        assert hi - lo <= 4096 and 0x788000 <= lo and hi <= cp_end
        out.append(f"static const u8 site{k}_old[{len(old)}] = {{ {hx(old)} }};")
        out.append(f"static const u8 site{k}_new[{len(new)}] = {{ {hx(new)} }};")
        rows.append(f"    {{ 0x{a:x}, {len(old)}, site{k}_old, site{k}_new, 0, 0 }},")
    assert all(a + len(o) <= b for (a, o, _), (b, _, _) in zip(sites, sites[1:])), "sites overlap"

    modes = sorted(int(m, 16) for m in d["stored_records"])
    assert [hex(m) for m in modes] == d["mode_ids"]
    offs: list[int] | None = None
    stock_m: list[list[bytes]] = []
    new_m: list[list[bytes]] = []
    for m in modes:
        sr = d["stored_records"][hex(m)]
        o = [int(x, 16) for x in sr["offsets_that_differ"]]
        assert offs is None or o == offs
        offs = o
        st_v, nw_v = [], []
        for v in ("ntsc", "pal"):
            s, n = bytes.fromhex(sr[v]["stock"]), bytes.fromhex(sr[v]["design"])
            assert len(s) == len(n) == rec_size and s[6] == s[7] == 1 and n[6:8] == bytes((16, 19))
            assert all(s[i] == n[i] for i in range(rec_size) if i not in o)
            st_v.append(bytes(s[i] for i in o))
            nw_v.append(bytes(n[i] for i in o))
        assert len(set(st_v + nw_v)) == 4
        stock_m.append(st_v)
        new_m.append(nw_v)
    assert offs is not None and offs[:2] == [6, 7] and 2 < len(offs) <= 128
    arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
    out += [
        "#define MULTI_REC 1",
        f"#define N_RECS {len(modes)}",
        "#define REC_VARIANTS 2",
        '#define REC_VARIANTS_TEXT "NTSC 60 Hz or PAL 50 Hz"',
        f"#define REC_BYTES {len(offs)}",
        'static const u32 rec_modes[N_RECS] = { ' + ", ".join(f"0x{m:x}" for m in modes) + " };",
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
    (HERE / header_name).write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(f"PASS {header_name}: {len(sites)} cp_sites + {len(modes)} MULTI_REC modes ({len(offs)} offs)")


def resolve_design(name: str, prefer_vdes: bool = False) -> Path:
    del prefer_vdes
    p = STUDIO_DES / f"{name}.json"
    if p.is_file():
        return p
    raise FileNotFoundError(f"Design JSON not found for {name}: expected {p}")


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def h16(b: bytes) -> str:
    return hx(b.ljust(16, b"\0"))


def first_pt_load(elf: bytes) -> tuple[int, int, int]:
    phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    phentsize, phnum = struct.unpack_from("<HH", elf, 0x36)
    for k in range(phnum):
        p_type, _flags, p_off, p_vaddr, _paddr, p_filesz, p_memsz, _align = struct.unpack_from(
            "<IIQQQQQQ", elf, phoff + k * phentsize
        )
        if p_type == 1:
            assert p_off == 0 and p_vaddr == 0, "unexpected PT_LOAD[0] base"
            return p_off, p_vaddr, p_filesz
    raise RuntimeError("No PT_LOAD segment found")


def av_base_guards(av: bytes) -> list[tuple[int, bytes]]:
    g = [(AV_UNIT + 0x20, av[AV_UNIT + 0x20 : AV_UNIT + 0x30]),
         (AV_CLIP + 0x50, av[AV_CLIP + 0x50 : AV_CLIP + 0x60])]
    assert struct.unpack("<4I", g[0][1]) == (0x486, 0x474, 0x477, 0x47A)
    assert struct.unpack("<4I", g[1][1]) == (1, 3840, 2160, 23)
    return g


def build_v19(av: bytes, lm: bytes, lm_filesz: int, include_mp4: bool = True) -> dict:
    v1 = json.loads(resolve_design("ogfile2560_hs_s_zv_v1", prefer_vdes=True).read_text(encoding="utf8"))
    mp4 = json.loads(resolve_design("mp4_3x2_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    lm_sha = hashlib.sha256(lm).hexdigest()
    assert v1["build"] == "zve1_202" and mp4["build"] == "zve1_202"
    assert v1["artifact_sha256"] == {"libmpr.so": lm_sha, "av-cam.bin": av_sha}
    assert mp4["artifact_sha256"] == {"libmpr.so": lm_sha}

    sites_av: list[tuple[int, bytes, bytes]] = []
    sites_lm: list[tuple[int, bytes, bytes]] = []
    seen = set()

    for p in v1["patches"]:
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        src = av if p["binary"] == "av-cam.bin" else lm
        assert len(old) == len(new) <= 16 and old != new and src[off : off + len(old)] == old
        key = (p["binary"], off)
        assert key not in seen
        seen.add(key)
        (sites_av if p["binary"] == "av-cam.bin" else sites_lm).append((off, old, new))

    existing_av = {off for off, _, _ in sites_av}
    r30_sites, r30_guards = scan_rate30_longgop_zv(av, existing_av)
    sites_av.extend(r30_sites)

    if include_mp4:
        for p in mp4["patches"]:
            assert p["binary"] == "libmpr.so"
            off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
            assert len(old) == len(new) <= 16 and old != new and lm[off : off + len(old)] == old
            assert off + len(old) <= lm_filesz
            key = ("libmpr.so", off)
            assert key not in seen
            seen.add(key)
            sites_lm.append((off, old, new))
        assert len(sites_lm) == 24
    else:
        assert len(sites_lm) == 4

    assert len(sites_av) == 149

    guards_av = av_base_guards(av)
    for x in v1["descriptors"]:
        o = AV_DESC + x["descriptor"] * AV_DSIZE + 0x28
        assert struct.unpack_from("<I", av, o)[0] == x["profile_key"]
        guards_av.append((o, av[o : o + 4]))
    guards_av.extend(r30_guards)

    guards_lm: list[tuple[int, bytes]] = []
    if include_mp4:
        for g in mp4["guards"]:
            off = int(g["file_off"], 16)
            b = bytes.fromhex(g["bytes"])
            assert lm[off : off + len(b)] == b and off + len(b) <= lm_filesz
            guards_lm.append((off, b))
    else:
        guards_lm.append((0, lm[:16]))
    for p in v1["patches"]:
        if p["binary"] == "libmpr.so":
            off = int(p["file_off"], 16)
            assert (off - 6 - LIBMPR_COMB) % 0x18 == 0
            assert struct.unpack_from("<H", lm, off - 2)[0] == 3840
            guards_lm.append((off - 6, lm[off - 6 : off]))

    return {
        "name": "ogfile2560_hs_s_zv_v3" if include_mp4 else "ogfile2560_hs_s_zv_nometa",
        "header": "expected_mp_ogfile2560_hs_s_zv_v3.h" if include_mp4 else "expected_mp_ogfile2560_hs_s_zv_nometa.h",
        "av_sites": sites_av,
        "lm_sites": sites_lm,
        "av_guards": guards_av,
        "lm_guards": guards_lm,
        "av_sha": av_sha,
        "lm_sha": lm_sha,
        "lm_filesz": lm_filesz,
        "av_page_bounds": (AV_CLIP & ~0xFFF, (AV_PROFILE_END + 0xFFF) & ~0xFFF),
    }


def build_b19(av: bytes, lm: bytes, lm_filesz: int) -> dict:
    hb = json.loads(resolve_design("og_highbitrate_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    assert hb["build"] == "zve1_202" and hb["persistent_writes"] is False
    assert hb["artifact_sha256"]["av-cam.bin"] == av_sha

    sites_av: list[tuple[int, bytes, bytes]] = []
    for p in hb["patches"]:
        assert p["binary"] == "av-cam.bin"
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert len(old) == len(new) <= 16 and old != new and av[off : off + len(old)] == old
        sites_av.append((off, old, new))

    guards_av: list[tuple[int, bytes]] = []
    for g in hb["guards"]:
        assert g["binary"] == "av-cam.bin"
        off, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        assert 0 < len(b) <= 16 and av[off : off + len(b)] == b
        guards_av.append((off, b))

    guards_lm = [(0, lm[:16])]
    assert len(sites_av) == 108 and len(guards_av) == 54
    return {
        "name": "og_highbitrate_zv_202",
        "header": "expected_mp_og_highbitrate_zv_202.h",
        "av_sites": sites_av,
        "lm_sites": [],
        "av_guards": guards_av,
        "lm_guards": guards_lm,
        "av_sha": av_sha,
        "lm_sha": hashlib.sha256(lm).hexdigest(),
        "lm_filesz": lm_filesz,
        "av_page_bounds": None,
    }


def build_i19(av: bytes, lm: bytes, lm_filesz: int, v19_keys: set[tuple[str, int]]) -> dict:
    xsi = json.loads(resolve_design("og_xavcsi_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    lm_sha = hashlib.sha256(lm).hexdigest()
    assert xsi["build"] == "zve1_202" and xsi["persistent_writes"] is False
    assert xsi["artifact_sha256"] == {"libmpr.so": lm_sha, "av-cam.bin": av_sha}

    sites_av: list[tuple[int, bytes, bytes]] = []
    sites_lm: list[tuple[int, bytes, bytes]] = []
    for p in xsi["patches"]:
        off = int(p["file_off"], 16)
        if (p["binary"], off) in v19_keys:
            continue
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        src = av if p["binary"] == "av-cam.bin" else lm
        assert len(old) == len(new) <= 16 and old != new and src[off : off + len(old)] == old
        if p["binary"] == "libmpr.so":
            assert off + len(old) <= lm_filesz
            sites_lm.append((off, old, new))
        else:
            sites_av.append((off, old, new))

    assert len(sites_av) == 36 and len(sites_lm) == 2

    guards_av: list[tuple[int, bytes]] = []
    guards_lm: list[tuple[int, bytes]] = []
    for g in xsi["guards"]:
        off, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        src = av if g["binary"] == "av-cam.bin" else lm
        assert 0 < len(b) <= 16 and src[off : off + len(b)] == b
        if g["binary"] == "libmpr.so":
            assert off + len(b) <= lm_filesz
            guards_lm.append((off, b))
        else:
            guards_av.append((off, b))

    return {
        "name": "og_xavcsi_addon_zv_202",
        "header": "expected_mp_og_xavcsi_addon_zv_202.h",
        "av_sites": sites_av,
        "lm_sites": sites_lm,
        "av_guards": guards_av,
        "lm_guards": guards_lm,
        "av_sha": av_sha,
        "lm_sha": lm_sha,
        "lm_filesz": lm_filesz,
        "av_page_bounds": None,
    }


def check_and_emit_mp_packs(packs: list[dict]) -> None:
    # Global cross-pack site-vs-site and guard-vs-site disjointness check
    all_sites: list[tuple[str, str, int, int]] = []
    for pk in packs:
        for bname, key in (("av-cam.bin", "av_sites"), ("libmpr.so", "lm_sites")):
            for off, old, _ in pk[key]:
                all_sites.append((pk["name"], bname, off, off + len(old)))

    # Assert no site overlaps any site of another pack (except intentional V19 vs L19 fallback pair)
    for i in range(len(all_sites)):
        n1, b1, s1, e1 = all_sites[i]
        for j in range(i + 1, len(all_sites)):
            n2, b2, s2, e2 = all_sites[j]
            if {n1, n2} == {"ogfile2560_hs_s_zv_v3", "ogfile2560_hs_s_zv_nometa"}:
                continue
            if b1 == b2 and s1 < e2 and s2 < e1:
                raise AssertionError(
                    f"Site overlap between {n1} {b1} {s1:#x}..{e1:#x} and {n2} {s2:#x}..{e2:#x}"
                )

    for pk in packs:
        filtered_notes = []
        for bname, gkey in (("av-cam.bin", "av_guards"), ("libmpr.so", "lm_guards")):
            kept = []
            for goff, gb in pk[gkey]:
                gend = goff + len(gb)
                coll = [
                    (sn, sb, ss, se)
                    for sn, sb, ss, se in all_sites
                    if sb == bname and goff < se and ss < gend
                ]
                if coll:
                    raise AssertionError(
                        f"Cross-pack guard collision in {pk['name']} {bname} {goff:#x}..{gend:#x} vs {coll}"
                    )
                kept.append((goff, gb))
            pk[gkey] = kept

        tabs = {}
        for bname, skey, gkey in (
            ("av-cam.bin", "av_sites", "av_guards"),
            ("libmpr.so", "lm_sites", "lm_guards"),
        ):
            entries = [(o, 1, old, new) for o, old, new in pk[skey]] + [
                (o, 0, b, b"") for o, b in pk[gkey]
            ]
            entries.sort(key=lambda r: (r[0], r[1]))
            for k in range(len(entries) - 1):
                a_end = entries[k][0] + len(entries[k][2])
                b_start = entries[k + 1][0]
                assert a_end <= b_start, (
                    f"Overlapping entries in {pk['name']} {bname}: {entries[k][0]:#x}..{a_end:#x} vs {b_start:#x}"
                )
            tabs[bname] = entries

        av_tab = tabs["av-cam.bin"]
        lm_tab = tabs["libmpr.so"]
        first = av_tab[0][0] & ~0xFFF
        last = max(o + len(old) for o, _, old, _ in av_tab)
        span = ((last - first) + 0xFFF) & ~0xFFF
        if pk["av_page_bounds"] is not None:
            lo_b, hi_b = pk["av_page_bounds"]
            assert lo_b <= first and first + span <= hi_b
        assert max(o + len(old) for o, _, old, _ in lm_tab) <= pk["lm_filesz"]

        longest = max(len(av_tab), len(lm_tab))
        mp_max = max(96, (longest + 31) & ~31)
        out = [
            f"/* Generated by gen_zv_studio.py for {pk['name']} (ZV-E1 2.02). Do not edit. */",
            f"/* av-cam.bin {pk['av_sha'][:16]}..., libmpr.so {pk['lm_sha'][:16]}... */",
            f"/* Cross-pack disjointness verified against V19/B19/I19: 0 guard-vs-site collisions. {'; '.join(filtered_notes)} */",
            f'#define MP_DESIGN "{pk["name"]}"',
            f"#define MP_AV_FIRST 0x{first:x}UL                 /* file offset of the first page read of av-cam.bin */",
            f"#define MP_AV_BYTES 0x{span:x}UL                  /* whole pages: every entry of mp_av lies inside */",
            f"#define MP_MAX {mp_max}                          /* room for {longest} entries (levels 19 and 20) */",
            "struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
        ]
        for bname, var in (("av-cam.bin", "mp_av"), ("libmpr.so", "mp_lm")):
            out.append(f"static const struct mp_site {var}[] = {{      /* {bname}: file offsets */")
            out += [
                f"    {{ 0x{o:x}, {len(old)}, {kind}, {{ {h16(old)} }}, {{ {h16(new)} }} }},"
                for o, kind, old, new in tabs[bname]
            ]
            out.append("};")
        (HERE / pk["header"]).write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
        print(
            f"PASS {pk['header']}: av={len(pk['av_sites'])}s/{len(pk['av_guards'])}g, "
            f"lm={len(pk['lm_sites'])}s/{len(pk['lm_guards'])}g, MP_MAX={mp_max}"
        )


def build_h16(cp: bytes) -> None:
    hd = json.loads(resolve_design("hdmi32_zv_202").read_text(encoding="utf8"))
    cp_sha = hashlib.sha256(cp).hexdigest()
    assert hd["build"] == "zve1_202" and hd["persistent_writes"] is False
    assert hd["artifact_sha256"]["cpapp-b.bin"] == cp_sha
    cp_end = CPAPP_BASE + len(cp)

    word_map: dict[int, tuple[bytes, bytearray]] = {}
    for p in hd["patches"]:
        assert p["binary"] == "cpapp-b.bin"
        ra = int(p["ram_address"], 16)
        old = bytes.fromhex(p["old"])
        new = bytes.fromhex(p["new"])
        assert len(old) == len(new) and old != new
        assert CPAPP_BASE <= ra and ra + len(old) <= cp_end
        assert cp[ra - CPAPP_BASE : ra - CPAPP_BASE + len(old)] == old
        for i in range(len(old)):
            addr = ra + i
            w = addr & ~3
            if w not in word_map:
                st = cp[w - CPAPP_BASE : w - CPAPP_BASE + 4]
                word_map[w] = (st, bytearray(st))
            word_map[w][1][addr & 3] = new[i]

    words = [(w, word_map[w][0], bytes(word_map[w][1])) for w in sorted(word_map)]
    assert len(words) == 16
    for w, st, ch in words:
        assert w % 4 == 0 and st != ch
        assert cp[w - CPAPP_BASE : w - CPAPP_BASE + 4] == st

    guards = []
    for g in hd["guards"]:
        assert g["binary"] == "cpapp-b.bin"
        ga = int(g["ram_address"], 16)
        b = bytes.fromhex(g["bytes"])
        assert 0 < len(b) <= 16 and CPAPP_BASE <= ga and ga + len(b) <= cp_end
        assert cp[ga - CPAPP_BASE : ga - CPAPP_BASE + len(b)] == b
        guards.append((ga, b))
    guards.sort(key=lambda x: x[0])

    for ga, gb in guards:
        for w, _, _ in words:
            assert not (ga < w + 4 and w < ga + len(gb)), f"H16 guard {ga:#x} overlaps word {w:#x}"
    for k in range(len(guards) - 1):
        assert guards[k][0] + len(guards[k][1]) <= guards[k + 1][0], "H16 guards overlap"

    out = [
        "/* Generated by gen_zv_studio.py from hdmi32_zv_202.json (ZV-E1 2.02). Do not edit. */",
        f"/* cpapp-b.bin {cp_sha[:16]}...: {len(words)} aligned 4B words, {len(guards)} guards. */",
        '#define WORDS_DESIGN "hdmi32_zv_202"',
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
    ]
    out += [f"    {{ 0x{w:x}, {{ {hx(st)} }}, {{ {hx(ch)} }} }}," for w, st, ch in words]
    out += [
        "};",
        "/* bytes beside the sites that must be as listed before anything is written */",
        "struct ram_guard { u32 address; u32 len; u8 bytes[16]; };",
        "static const struct ram_guard ram_guards[] = {",
    ]
    out += [f"    {{ 0x{ga:x}, {len(gb)}, {{ {h16(gb)} }} }}," for ga, gb in guards]
    out.append("};")
    (HERE / "expected_words_hdmi32_zv_202.h").write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(f"PASS expected_words_hdmi32_zv_202.h: words={len(words)}, guards={len(guards)}, 0 overlaps")


def _merge_mp_guards_nonoverlap(
    guards: list[tuple[int, bytes]],
    sites: list[tuple[int, bytes, bytes]],
) -> list[tuple[int, bytes]]:
    """Deduplicate and trim overlapping guards cleanly; assert zero site collisions."""
    site_spans = [(o, o + len(old)) for o, old, _ in sites]
    for go, gb in guards:
        ge = go + len(gb)
        for so, se in site_spans:
            assert not (go < se and so < ge), f"Fused guard 0x{go:x}..0x{ge:x} collides with site 0x{so:x}..0x{se:x}"

    # Sort longest-first per start offset, then trim any partial overlaps with already-kept guards
    kept_intervals: list[tuple[int, int, bytes]] = []
    for go, gb in sorted(set(guards), key=lambda x: (x[0], -len(x[1]))):
        intervals = [(go, go + len(gb))]
        for ka, ke, kb in kept_intervals:
            next_iv = []
            for a, z in intervals:
                if ke <= a or z <= ka:
                    next_iv.append((a, z))
                else:
                    ov_a, ov_z = max(a, ka), min(z, ke)
                    assert gb[ov_a - go : ov_z - go] == kb[ov_a - ka : ov_z - ka], (
                        f"Conflicting guard bytes at 0x{ov_a:x}..0x{ov_z:x}"
                    )
                    if a < ka:
                        next_iv.append((a, ka))
                    if ke < z:
                        next_iv.append((ke, z))
            intervals = next_iv
        for a, z in intervals:
            if z > a:
                kept_intervals.append((a, z, gb[a - go : z - go]))
    kept_intervals.sort(key=lambda x: x[0])
    for k in range(len(kept_intervals) - 1):
        assert kept_intervals[k][1] <= kept_intervals[k + 1][0], "Guard coalesce overlap"
    return [(a, b) for a, _, b in kept_intervals]


def _merge_words_and_guards(
    words: list[tuple[int, bytes, bytes]],
    guards: list[tuple[int, bytes]],
    cp_sites: list[tuple[int, bytes, bytes]],
    extra_sites: list[tuple[int, bytes, bytes]] | None = None,
) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    words_sorted = sorted(words, key=lambda x: x[0])
    for a, b in zip(words_sorted, words_sorted[1:]):
        assert a[0] + 4 <= b[0], f"Overlapping CP ram_word at 0x{a[0]:x} vs 0x{b[0]:x}"
    for w, _, _ in words_sorted:
        for co, col, _ in cp_sites:
            assert not (w < co + len(col) and co < w + 4), f"ram_word 0x{w:x} overlaps cp_site 0x{co:x}"
        for eo, eol, _ in extra_sites or ():
            assert not (w < eo + len(eol) and eo < w + 4), f"ram_word 0x{w:x} overlaps extra site 0x{eo:x}"
    site_as_mp = [(w, st, ch) for w, st, ch in words_sorted] + list(cp_sites) + list(extra_sites or ())
    guards_clean = _merge_mp_guards_nonoverlap(guards, site_as_mp)
    return words_sorted, guards_clean


def _load_words_json_zv(cp: bytes, name: str, in_file: bool) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    d = json.loads(resolve_design(name).read_text(encoding="utf8"))
    if in_file:
        assert d["artifact_sha256"] == hashlib.sha256(cp).hexdigest()
    words: list[tuple[int, bytes, bytes]] = []
    for s in d["sites"]:
        ra = int(s["ram_address"], 16)
        old, new = bytes.fromhex(s["old"]), bytes.fromhex(s["new"])
        assert ra % 4 == 0 and len(old) == len(new) == 4 and old != new
        if in_file:
            assert cp[ra - CPAPP_BASE : ra - CPAPP_BASE + 4] == old
        words.append((ra, old, new))
    guards: list[tuple[int, bytes]] = []
    for g in d["guards"]:
        ga = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16
        if in_file:
            assert cp[ga - CPAPP_BASE : ga - CPAPP_BASE + len(gb)] == gb
        guards.append((ga, gb))
    return words, guards


def _load_hdmi_words_zv(cp: bytes) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    hd = json.loads(resolve_design("hdmi32_zv_202").read_text(encoding="utf8"))
    assert hd["build"] == "zve1_202" and hd["persistent_writes"] is False
    assert hd["artifact_sha256"]["cpapp-b.bin"] == hashlib.sha256(cp).hexdigest()
    word_map: dict[int, tuple[bytes, bytearray]] = {}
    for p in hd["patches"]:
        ra = int(p["ram_address"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert cp[ra - CPAPP_BASE : ra - CPAPP_BASE + len(old)] == old
        for i in range(len(old)):
            addr = ra + i
            w = addr & ~3
            if w not in word_map:
                st = cp[w - CPAPP_BASE : w - CPAPP_BASE + 4]
                word_map[w] = (st, bytearray(st))
            word_map[w][1][addr & 3] = new[i]
    words = [(w, word_map[w][0], bytes(word_map[w][1])) for w in sorted(word_map)]
    guards = [(int(g["ram_address"], 16), bytes.fromhex(g["bytes"])) for g in hd["guards"]]
    return words, guards


def _load_appfw_zv(app: bytes, av: bytes) -> tuple[list[tuple[int, int, bytes, bytes]], list[tuple[int, bytes]]]:
    d = json.loads(resolve_design("lcdcycle_zv_v1").read_text(encoding="utf8"))
    assert d["artifact_sha256"]["appFw.so"] == hashlib.sha256(app).hexdigest()
    phoff = struct.unpack_from("<Q", app, 0x20)[0]
    phentsize, phnum = struct.unpack_from("<HH", app, 0x36)
    load0 = next(
        struct.unpack_from("<IIQQQQQQ", app, phoff + k * phentsize)
        for k in range(phnum)
        if struct.unpack_from("<I", app, phoff + k * phentsize)[0] == 1
    )
    app_seg_end = (load0[5] + 0xFFF) & ~0xFFF

    cave_from = int(d["cave"]["from"], 16)
    hooks = [p for p in d["patches"] if p["kind"] == "hook"]
    assert len(hooks) == 1
    hook_off = int(hooks[0]["file_off"], 16)

    guards = [
        (0, app[:16]),
        (cave_from - 0x18, app[cave_from - 0x18 : cave_from - 0x8]),
        (hook_off - 0x10, app[hook_off - 0x10 : hook_off]),
        (hook_off + 4, app[hook_off + 4 : hook_off + 20]),
        (int(d["calls"]["appfw_dlsym"], 16), app[int(d["calls"]["appfw_dlsym"], 16) : int(d["calls"]["appfw_dlsym"], 16) + 16]),
        (int(d["calls"]["appfw_system_mode"], 16), app[int(d["calls"]["appfw_system_mode"], 16) : int(d["calls"]["appfw_system_mode"], 16) + 16]),
        (int(d["calls"]["appfw_vdf_layout"], 16), app[int(d["calls"]["appfw_vdf_layout"], 16) : int(d["calls"]["appfw_vdf_layout"], 16) + 16]),
    ]
    sites: list[tuple[int, int, bytes, bytes]] = []
    for p in d["patches"]:
        assert p["binary"] == "appFw.so"
        off = int(p["file_off"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert 0 < len(old) == len(new) <= 16 and old != new and app[off : off + len(old)] == old
        assert off + len(old) <= app_seg_end
        sites.append((off, 1, old, new))
    assert d["patches"][-1]["kind"] == "hook"
    # Verify guards don't collide with any site or exceed PT_LOAD[0]
    entries = [(off, 0, gb, b"") for off, gb in guards] + sites
    for go, gb in guards:
        assert go + len(gb) <= app_seg_end
        for so, _, sold, _ in sites:
            assert not (go < so + len(sold) and so < go + len(gb))
    return entries, av_base_guards(av)


def _pack_mp_pool(tables: list[list[tuple[int, int, bytes, bytes]]]) -> tuple[bytes, list[list[tuple[int, int, int, int]]]]:
    pool = bytearray()
    blob_cache: dict[bytes, int] = {}
    packed_tables: list[list[tuple[int, int, int, int]]] = []
    for tab in tables:
        rows = []
        for off, kind, old, new in tab:
            blob = old if kind == 0 else (old + new)
            assert (kind == 0 and len(new) == 0) or (kind == 1 and len(old) == len(new))
            assert 0 < len(old) <= 16
            if blob not in blob_cache:
                blob_cache[blob] = len(pool)
                pool.extend(blob)
            rows.append((off, blob_cache[blob], len(old), kind))
        packed_tables.append(rows)
    return bytes(pool), packed_tables


def emit_fused_zv(fw: Path, cp: bytes, av: bytes, lm: bytes, lm_filesz: int, v19: dict, b19: dict, i19: dict) -> None:
    import re

    app = (fw / "appFw.so").read_bytes()
    d_og = json.loads(resolve_design("ogsq_zv_v3").read_text(encoding="utf8"))
    assert d_og["artifact_sha256"] == hashlib.sha256(cp).hexdigest()
    cp_sites = sorted((int(p["addr"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])) for p in d_og["patches"])
    assert len(cp_sites) == 40
    rec_size = 0x170
    modes = sorted(int(m, 16) for m in d_og["stored_records"])
    offs = [int(x, 16) for x in d_og["stored_records"][hex(modes[0])]["offsets_that_differ"]]
    stock_m, new_m = [], []
    for m in modes:
        sr = d_og["stored_records"][hex(m)]
        st_v, nw_v = [], []
        for v in ("ntsc", "pal"):
            s, n = bytes.fromhex(sr[v]["stock"]), bytes.fromhex(sr[v]["design"])
            st_v.append(bytes(s[i] for i in offs))
            nw_v.append(bytes(n[i] for i in offs))
        stock_m.append(st_v)
        new_m.append(nw_v)

    # DMM (dmmwb_zv_v1)
    dm_j = json.loads(resolve_design("dmmwb_zv_v1").read_text(encoding="utf8"))
    dm_h = (HERE / "expected_dmm_dmmwb_zv_v1.h").read_text(encoding="utf8")
    dmm_sites_parsed = []
    for m in re.finditer(r"\{\s*(0x[0-9a-fA-F]+),\s*\{\s*([^}]+)\},\s*\{\s*([^}]+)\}\s*\}", dm_h.split("dmm_sites[]")[1].split("};")[0]):
        dmm_sites_parsed.append((
            int(m.group(1), 16),
            bytes(int(x, 16) for x in m.group(2).split(",")),
            bytes(int(x, 16) for x in m.group(3).split(",")),
        ))
    assert len(dmm_sites_parsed) == 1 and dmm_sites_parsed[0][0] == int(dm_j["sites"][0]["ram_address"], 16)
    if (fw / "DmmCfg.bin").is_file():
        dmmcfg = (fw / "DmmCfg.bin").read_bytes()
        foff = int(dm_j["sites"][0]["file_offset_of_the_same_field"], 16)
        assert dmmcfg[foff : foff + 4] == dmm_sites_parsed[0][1]
    dmm_extra_sites = [(a, st, ch) for a, st, ch in dmm_sites_parsed]

    # ID files (including appFw.so) and ID pages
    id_files = (
        ("/libmpr.so", hashlib.sha256(lm).digest()),
        ("/libsencore.so", hashlib.sha256((fw / "libsencore.so").read_bytes()).digest()),
        ("/libJiritsu.so", hashlib.sha256((fw / "libJiritsu.so").read_bytes()).digest()),
        ("/appFw.so", hashlib.sha256(app).digest()),
    )
    id_page_addrs = (0x128000, 0x4AA000, 0x96D000, 0x788000)
    id_pages = [(a, hashlib.sha256(cp[a - CPAPP_BASE : a - CPAPP_BASE + 4096]).digest()) for a in id_page_addrs]

    w_out, g_out = _load_words_json_zv(cp, "outsz2560_zv_v1", in_file=False)
    w_lcd, g_lcd = _load_words_json_zv(cp, "lcdfill_zv_v2", in_file=True)
    w_hdmi, g_hdmi = _load_hdmi_words_zv(cp)
    app_lm_entries, c19_av_guards = _load_appfw_zv(app, av)

    presets = [
        (
            "safe_daily",
            "expected_fused_safe_daily_zv.h",
            w_out + w_lcd,
            g_out + g_lcd,
            [v19],
        ),
        (
            "cinema_full",
            "expected_fused_cinema_full_zv.h",
            w_out + w_lcd + w_hdmi,
            g_out + g_lcd + g_hdmi,
            [v19, b19, i19],
        ),
    ]

    for preset_name, hdr_name, words_raw, wguards_raw, mp_packs in presets:
        words, wguards = _merge_words_and_guards(words_raw, wguards_raw, cp_sites, dmm_extra_sites)

        av_sites, lm_sites, av_guards, lm_guards = [], [], list(c19_av_guards), []
        for pk in mp_packs:
            av_sites.extend(pk["av_sites"])
            lm_sites.extend(pk["lm_sites"])
            av_guards.extend(pk["av_guards"])
            lm_guards.extend(pk["lm_guards"])

        av_sites_s = sorted(av_sites, key=lambda x: x[0])
        lm_sites_s = sorted(lm_sites, key=lambda x: x[0])
        for x, y in zip(av_sites_s, av_sites_s[1:]):
            assert x[0] + len(x[1]) <= y[0], f"{preset_name} av overlap"
        for x, y in zip(lm_sites_s, lm_sites_s[1:]):
            assert x[0] + len(x[1]) <= y[0], f"{preset_name} lm overlap"

        av_guards_c = _merge_mp_guards_nonoverlap(av_guards, av_sites_s)
        lm_guards_c = _merge_mp_guards_nonoverlap(lm_guards, lm_sites_s)

        av_tab = sorted(
            [(o, 1, old, new) for o, old, new in av_sites_s] + [(o, 0, b, b"") for o, b in av_guards_c],
            key=lambda x: (x[0], x[1]),
        )
        lm_tab = sorted(
            [(o, 1, old, new) for o, old, new in lm_sites_s] + [(o, 0, b, b"") for o, b in lm_guards_c],
            key=lambda x: (x[0], x[1]),
        )
        for tab_name, tab in (("mp_av", av_tab), ("mp_lm", lm_tab)):
            for x, y in zip(tab, tab[1:]):
                assert x[0] + len(x[2]) <= y[0], f"{preset_name} {tab_name} overlap at 0x{x[0]:x}"
        assert max(o + len(old) for o, _, old, _ in lm_tab) <= lm_filesz

        av_first = av_tab[0][0] & ~0xFFF
        av_last = max(o + len(old) for o, _, old, _ in av_tab)
        av_bytes = ((av_last - av_first) + 0xFFF) & ~0xFFF

        mp_pool, (av_packed, lm_packed, app_packed) = _pack_mp_pool([av_tab, lm_tab, app_lm_entries])

        arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
        out = [
            f"/* Generated by gen_zv_studio.py for fused preset {preset_name} (ZV-E1 2.02). Do not edit. */",
            f'#define FUSED_LABEL "{preset_name}_zv"',
            "#define CP_LO 0x108000UL",
            "#define CP_HI 0x10000000UL",
            "#define AVCAM_PHYS 0x401000000UL",
            '#define AVCAM_RESERVE "@0x401000000"',
            "#define IMAGER 0x17f1f64UL",
            "#define CTRL_DRVPARAM 0x684U",
            "#define REC 0x170U",
            "#define MULTI_REC 1",
            f"#define N_RECS {len(modes)}",
            "#define REC_VARIANTS 2",
            f"#define REC_BYTES {len(offs)}",
            "#define FUSED_HAS_DMM 1",
            "#define DMM_GLOBALS 0x019cf000UL",
            "#define G_WORKSPACE 0x8f0U",
            "#define G_UNITS 0x444U",
            "#define FUSED_HAS_APPFW 1",
            f"#define MP_AV_FIRST 0x{av_first:x}UL",
            f"#define MP_AV_BYTES 0x{av_bytes:x}UL",
            "",
            "static const struct fused_id_file fused_id_files[] = {",
            *[f'    {{ "{n}", {{ {hx(d)} }} }},' for n, d in id_files],
            "};",
            "static const struct fused_id_page fused_id_pages[] = {",
            *[f"    {{ 0x{a:x}U, {{ {hx(d)} }} }}," for a, d in id_pages],
            "};",
            "",
            "/* DMM stage (dmmwb_zv_v1) */",
            re.search(r"static const u32 dmm_fit\[2\][^;]+;", dm_h).group(0),
            re.search(r"static const struct dmm_site dmm_sites\[\]\s*=\s*\{.*?\};", dm_h, re.S).group(0),
            re.search(r"static const struct dmm_rec dmm_recs\[\]\s*=\s*\{.*?\};", dm_h, re.S).group(0),
            re.search(r"static const struct dmm_rec dmm_parents\[\]\s*=\s*\{.*?\};", dm_h, re.S).group(0),
            re.search(r"static const u32 dmm_busy_keys\[\][^;]+;", dm_h).group(0),
            "",
            "/* Sensor MULTI_REC stage (ogsq_zv_v3) */",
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
            "",
            f"/* Merged CP words ({len(words)} words, {len(wguards)} guards) */",
            "static const struct ram_word ram_words[] = {",
            *[f"    {{ 0x{w:x}U, {{ {hx(st)} }}, {{ {hx(ch)} }} }}," for w, st, ch in words],
            "};",
            "static const struct ram_guard ram_guards[] = {",
            *[f"    {{ 0x{ga:x}U, {len(gb)}U, {{ {h16(gb)} }} }}," for ga, gb in wguards],
            "};",
            "",
            f"/* Compact deduplicated MP byte pool ({len(mp_pool)} bytes) */",
            f"static const u8 mp_pool[{len(mp_pool)}] = {{ {hx(mp_pool)} }};",
            f"static const struct mp_ent mp_av[] = {{",
            *[f"    {{ 0x{off:x}U, {boff}U, {ln}U, {knd}U }}," for off, boff, ln, knd in av_packed],
            "};",
            f"static const struct mp_ent mp_lm[] = {{",
            *[f"    {{ 0x{off:x}U, {boff}U, {ln}U, {knd}U }}," for off, boff, ln, knd in lm_packed],
            "};",
            f"static const struct mp_ent app_lm[] = {{",
            *[f"    {{ 0x{off:x}U, {boff}U, {ln}U, {knd}U }}," for off, boff, ln, knd in app_packed],
            "};",
        ]
        (HERE / hdr_name).write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
        print(
            f"PASS {hdr_name}: cp={len(cp_sites)}+{len(modes)}, words={len(words)}/{len(wguards)}g, "
            f"av={len(av_packed)}, lm={len(lm_packed)}, app={len(app_packed)}, pool={len(mp_pool)}B"
        )


ID_PAGE_ADDRS = (0x128000, 0x4AA000, 0x96D000, 0x788000)


def _patches_to_ordered_words(
    cp: bytes,
    patches: list[dict],
    cave_ids: tuple[str, ...] = ("CP-cave",),
) -> list[tuple[int, bytes, bytes]]:
    """Convert cpapp patches into aligned 4B ram_words with cave words FIRST and hooks LAST."""
    cp_end = CPAPP_BASE + len(cp)
    cave_words: dict[int, tuple[bytes, bytearray]] = {}
    hook_words: dict[int, tuple[bytes, bytearray]] = {}
    for p in patches:
        assert p["binary"] == "cpapp-b.bin"
        ra = int(p["ram_address"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert len(old) == len(new) and old != new
        assert CPAPP_BASE <= ra and ra + len(old) <= cp_end
        assert cp[ra - CPAPP_BASE : ra - CPAPP_BASE + len(old)] == old
        target = cave_words if p["id"] in cave_ids else hook_words
        for i in range(len(old)):
            addr = ra + i
            w = addr & ~3
            if w not in target:
                st = cp[w - CPAPP_BASE : w - CPAPP_BASE + 4]
                target[w] = (st, bytearray(st))
            target[w][1][addr & 3] = new[i]

    assert not (set(cave_words) & set(hook_words)), "CP cave and hook words share a 4B word"
    words = [(w, cave_words[w][0], bytes(cave_words[w][1])) for w in sorted(cave_words)]
    words += [(w, hook_words[w][0], bytes(hook_words[w][1])) for w in sorted(hook_words)]
    for w, st, ch in words:
        assert w % 4 == 0 and st != ch and cp[w - CPAPP_BASE : w - CPAPP_BASE + 4] == st
        assert all(not (ip <= w < ip + 4096) for ip in ID_PAGE_ADDRS), f"ram_word 0x{w:x} inside ID_PAGE"
    return words


def _emit_ordered_words_header(
    cp: bytes,
    design_name: str,
    header_name: str,
    patches: list[dict],
    guards_raw: list[dict],
    extra_excluded_spans: list[tuple[int, int]] | None = None,
) -> None:
    cp_sha = hashlib.sha256(cp).hexdigest()
    cp_end = CPAPP_BASE + len(cp)
    words = _patches_to_ordered_words(cp, patches)

    guards: list[tuple[int, bytes]] = []
    for g in guards_raw:
        assert g["binary"] == "cpapp-b.bin"
        ga = int(g["ram_address"], 16)
        gb = bytes.fromhex(g["bytes"])
        assert 0 < len(gb) <= 16 and CPAPP_BASE <= ga and ga + len(gb) <= cp_end
        assert cp[ga - CPAPP_BASE : ga - CPAPP_BASE + len(gb)] == gb
        assert all(not (ga < ip + 4096 and ip < ga + len(gb)) for ip in ID_PAGE_ADDRS), (
            f"ram_guard 0x{ga:x} overlaps ID_PAGE"
        )
        guards.append((ga, gb))
    guards.sort(key=lambda x: x[0])

    for ga, gb in guards:
        for w, _, _ in words:
            assert not (ga < w + 4 and w < ga + len(gb)), f"{design_name} guard 0x{ga:x} overlaps word 0x{w:x}"
        for sa, se in extra_excluded_spans or ():
            assert not (ga < se and sa < ga + len(gb)), f"{design_name} guard 0x{ga:x} overlaps span 0x{sa:x}..0x{se:x}"
    for k in range(len(guards) - 1):
        assert guards[k][0] + len(guards[k][1]) <= guards[k + 1][0], f"{design_name} guards overlap"

    out = [
        f"/* Generated by gen_zv_studio.py from {design_name}.json (ZV-E1 2.02). Do not edit. */",
        f"/* cpapp-b.bin {cp_sha[:16]}...: {len(words)} WORDS_ORDERED 4B words (cave first, hooks last), {len(guards)} guards. */",
        f'#define WORDS_DESIGN "{design_name}"',
        "#ifndef WORDS_ORDERED",
        "#define WORDS_ORDERED 1",
        "#endif",
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
    ]
    out += [f"    {{ 0x{w:x}, {{ {hx(st)} }}, {{ {hx(ch)} }} }}," for w, st, ch in words]
    out += [
        "};",
        "/* bytes beside the sites that must be as listed before anything is written */",
        "struct ram_guard { u32 address; u32 len; u8 bytes[16]; };",
        "static const struct ram_guard ram_guards[] = {",
    ]
    out += [f"    {{ 0x{ga:x}, {len(gb)}, {{ {h16(gb)} }} }}," for ga, gb in guards]
    out.append("};")
    (HERE / header_name).write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(f"PASS {header_name}: words={len(words)} (WORDS_ORDERED), guards={len(guards)}, 0 overlaps")


def build_r16(cp: bytes) -> None:
    d = json.loads(resolve_design("hfr_fallback_zv_202").read_text(encoding="utf8"))
    assert d["build"] == "zve1_202" and d["persistent_writes"] is False
    assert d["artifact_sha256"]["cpapp-b.bin"] == hashlib.sha256(cp).hexdigest()
    cp_patches = [p for p in d["patches"] if p["binary"] == "cpapp-b.bin"]
    cp_guards = [g for g in d["guards"] if g["binary"] == "cpapp-b.bin"]
    assert len(cp_patches) == 5 and len(cp_guards) == 6
    _emit_ordered_words_header(
        cp,
        "hfr_fallback_zv_202",
        "expected_words_hfr_fallback_zv_202.h",
        cp_patches,
        cp_guards,
    )


def _chunk_and_order_libmpr_patches(
    lm: bytes,
    lm_filesz: int,
    lm_patches: list[dict],
) -> list[tuple[int, bytes, bytes]]:
    """Order libmpr patches as: 16B-chunked MPR-cave FIRST, L2-lvl/L4-play NEXT, branch hooks LAST."""
    cave_chunks: list[tuple[int, bytes, bytes]] = []
    lvl_play: list[tuple[int, bytes, bytes]] = []
    hooks: list[tuple[int, bytes, bytes]] = []
    lvl_play_ids = {"L2-lvl-avc", "L2-lvl-hevc", "L4-play-w", "L4-play-h"}

    for p in lm_patches:
        assert p["binary"] == "libmpr.so"
        off = int(p["file_off"], 16)
        old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert len(old) == len(new) and old != new and lm[off : off + len(old)] == old
        assert off + len(old) <= lm_filesz
        if p["id"] == "MPR-cave":
            assert len(old) % 16 == 0
            for k in range(0, len(old), 16):
                cave_chunks.append((off + k, old[k : k + 16], new[k : k + 16]))
        elif p["id"] in lvl_play_ids:
            assert len(old) <= 16
            lvl_play.append((off, old, new))
        else:
            assert len(old) <= 16
            hooks.append((off, old, new))

    ordered = cave_chunks + lvl_play + hooks
    by_off = sorted(ordered, key=lambda x: x[0])
    for a, b in zip(by_off, by_off[1:]):
        assert a[0] + len(a[1]) <= b[0], f"Overlapping libmpr ordered sites at 0x{a[0]:x} vs 0x{b[0]:x}"
    return ordered


def _emit_ordered_mp_header(
    name: str,
    header_name: str,
    av_sha: str,
    lm_sha: str,
    av_sites: list[tuple[int, bytes, bytes]],
    av_guards: list[tuple[int, bytes]],
    lm_sites_ordered: list[tuple[int, bytes, bytes]],
    lm_guards: list[tuple[int, bytes]],
    lm_filesz: int,
    mp_max: int = 384,
) -> None:
    av_tab = [(o, 1, old, new) for o, old, new in av_sites] + [(o, 0, b, b"") for o, b in av_guards]
    av_tab.sort(key=lambda r: (r[0], r[1]))
    for k in range(len(av_tab) - 1):
        assert av_tab[k][0] + len(av_tab[k][2]) <= av_tab[k + 1][0], (
            f"Overlapping mp_av in {name}: 0x{av_tab[k][0]:x} vs 0x{av_tab[k + 1][0]:x}"
        )

    lm_guards_s = sorted(lm_guards, key=lambda r: r[0])
    for k in range(len(lm_guards_s) - 1):
        assert lm_guards_s[k][0] + len(lm_guards_s[k][1]) <= lm_guards_s[k + 1][0], f"Overlapping lm guards in {name}"
    for go, gb in lm_guards_s:
        for so, sold, _ in lm_sites_ordered:
            assert not (go < so + len(sold) and so < go + len(gb)), (
                f"libmpr guard 0x{go:x} collides with site 0x{so:x} in {name}"
            )

    # Guards (kind==0) first (read-only checks), then MP_LM_ORDERED sites (kind==1) in apply order.
    lm_tab = [(o, 0, b, b"") for o, b in lm_guards_s] + [
        (o, 1, old, new) for o, old, new in lm_sites_ordered
    ]
    assert max(o + len(old) for o, _, old, _ in lm_tab) <= lm_filesz
    assert len(av_tab) <= mp_max and len(lm_tab) <= mp_max

    first = av_tab[0][0] & ~0xFFF
    last = max(o + len(old) for o, _, old, _ in av_tab)
    span = ((last - first) + 0xFFF) & ~0xFFF

    out = [
        f"/* Generated by gen_zv_studio.py for {name} (ZV-E1 2.02). Do not edit. */",
        f"/* av-cam.bin {av_sha[:16]}..., libmpr.so {lm_sha[:16]}... */",
        f'#define MP_DESIGN "{name}"',
        "#define MP_LM_ORDERED 1",
        f"#define MP_AV_FIRST 0x{first:x}UL                 /* file offset of the first page read of av-cam.bin */",
        f"#define MP_AV_BYTES 0x{span:x}UL                  /* whole pages: every entry of mp_av lies inside */",
        f"#define MP_MAX {mp_max}                          /* room for {max(len(av_tab), len(lm_tab))} entries (levels 19 and 20) */",
        "struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
    ]
    for bname, var, tab in (("av-cam.bin", "mp_av", av_tab), ("libmpr.so", "mp_lm", lm_tab)):
        out.append(f"static const struct mp_site {var}[] = {{      /* {bname}: file offsets */")
        out += [
            f"    {{ 0x{o:x}, {len(old)}, {kind}, {{ {h16(old)} }}, {{ {h16(new)} }} }},"
            for o, kind, old, new in tab
        ]
        out.append("};")
    (HERE / header_name).write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(
        f"PASS {header_name}: av={len(av_sites)}s/{len(av_guards)}g, "
        f"lm={len(lm_sites_ordered)}s/{len(lm_guards_s)}g (MP_LM_ORDERED), MP_MAX={mp_max}"
    )


def build_r19(av: bytes, lm: bytes, lm_filesz: int, l19: dict) -> dict:
    d = json.loads(resolve_design("hfr_fallback_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    lm_sha = hashlib.sha256(lm).hexdigest()
    assert d["build"] == "zve1_202" and d["persistent_writes"] is False
    assert d["artifact_sha256"]["libmpr.so"] == lm_sha

    lm_patches = [p for p in d["patches"] if p["binary"] == "libmpr.so"]
    lm_sites_ordered = _chunk_and_order_libmpr_patches(lm, lm_filesz, lm_patches)
    lm_guards = []
    for g in d["guards"]:
        if g["binary"] != "libmpr.so":
            continue
        off, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        assert 0 < len(b) <= 16 and lm[off : off + len(b)] == b and off + len(b) <= lm_filesz
        lm_guards.append((off, b))

    _emit_ordered_mp_header(
        "hfr_fallback_zv_202",
        "expected_mp_hfr_fallback_zv_202.h",
        av_sha,
        lm_sha,
        list(l19["av_sites"]),
        list(l19["av_guards"]),
        lm_sites_ordered,
        lm_guards,
        lm_filesz,
        mp_max=384,
    )
    return {
        "name": "hfr_fallback_zv_202",
        "av_sites": list(l19["av_sites"]),
        "lm_sites": lm_sites_ordered,
        "av_guards": list(l19["av_guards"]),
        "lm_guards": lm_guards,
    }


def build_t19(av: bytes, lm: bytes, lm_filesz: int) -> dict:
    hb = json.loads(resolve_design("og_highbitrate_30p_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    assert hb["build"] == "zve1_202" and hb["persistent_writes"] is False
    assert hb["artifact_sha256"]["av-cam.bin"] == av_sha

    sites_av: list[tuple[int, bytes, bytes]] = []
    for p in hb["patches"]:
        assert p["binary"] == "av-cam.bin"
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert len(old) == len(new) <= 16 and old != new and av[off : off + len(old)] == old
        sites_av.append((off, old, new))

    guards_av: list[tuple[int, bytes]] = []
    for g in hb["guards"]:
        assert g["binary"] == "av-cam.bin"
        off, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        assert 0 < len(b) <= 16 and av[off : off + len(b)] == b
        guards_av.append((off, b))

    guards_lm = [(0, lm[:16])]
    assert len(sites_av) == 52 and len(guards_av) == 26
    return {
        "name": "og_highbitrate_30p_zv_202",
        "header": "expected_mp_og_highbitrate_30p_zv_202.h",
        "av_sites": sites_av,
        "lm_sites": [],
        "av_guards": guards_av,
        "lm_guards": guards_lm,
        "av_sha": av_sha,
        "lm_sha": hashlib.sha256(lm).hexdigest(),
        "lm_filesz": lm_filesz,
        "av_page_bounds": None,
    }


def emit_fhd60_sites_zv(cp: bytes) -> list[tuple[int, int]]:
    d = json.loads(resolve_design("og_fhd60_3x2_zv_202").read_text(encoding="utf8"))
    rec_size = 0x170
    assert d["build"] == "zve1_202" and d["persistent_writes"] is False
    assert d["artifact_sha256"]["cpapp-b.bin"] == hashlib.sha256(cp).hexdigest()

    word_hook_ids = {"CP-cave", "CP-size5", "CP-pict-ratio", "CP-hdmi-pict", "CP-lcdfill"}
    sensor_patches = [p for p in d["patches"] if p["binary"] == "cpapp-b.bin" and p["id"] not in word_hook_ids]
    sites = sorted(
        (p["id"], int(p["ram_address"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"]))
        for p in sensor_patches
    )
    sites.sort(key=lambda x: x[1])
    assert len(sites) == 11

    cp_end = CPAPP_BASE + len(cp)
    out = [
        "/* Generated by gen_zv_studio.py from designs/og_fhd60_3x2_zv_202.json (ZV-E1 2.02). Do not edit. */",
        f"/* {len(sites)} sites (incl. sparse rec_ae0), MULTI_REC (0x0ae0). */",
    ]
    rows = []
    spans: list[tuple[int, int]] = []
    for k, (pid, a, old, new) in enumerate(sites):
        assert len(old) == len(new) and old != new and cp[a - CPAPP_BASE : a - CPAPP_BASE + len(old)] == old
        lo, hi = a & ~63, (a + len(old) + 63) & ~63
        assert hi - lo <= 4096 and CPAPP_BASE <= lo and hi <= cp_end
        spans.append((a, a + len(old)))
        if pid == "CP-rec-ae0":
            diffs = [i for i in range(len(old)) if old[i] != new[i]]
            assert 0 < len(diffs) < len(old)
            s_old = bytes(old[i] for i in diffs)
            s_new = bytes(new[i] for i in diffs)
            out.append(f"static const unsigned short site{k}_offs[{len(diffs)}] = {{ {', '.join(f'0x{i:x}' for i in diffs)} }};")
            out.append(f"static const u8 site{k}_old[{len(s_old)}] = {{ {hx(s_old)} }};")
            out.append(f"static const u8 site{k}_new[{len(s_new)}] = {{ {hx(s_new)} }};")
            rows.append(f"    {{ 0x{a:x}, {len(old)}, site{k}_old, site{k}_new, site{k}_offs, {len(diffs)} }},")
        else:
            out.append(f"static const u8 site{k}_old[{len(old)}] = {{ {hx(old)} }};")
            out.append(f"static const u8 site{k}_new[{len(new)}] = {{ {hx(new)} }};")
            rows.append(f"    {{ 0x{a:x}, {len(old)}, site{k}_old, site{k}_new, 0, 0 }},")
    assert all(e <= b for (_, e), (b, _) in zip(spans, spans[1:])), "K5/K6 sites overlap"

    sr = d["stored_records"]["0x0ae0"]
    offs = [int(x, 16) for x in sr["offsets_that_differ"]]
    assert 0 < len(offs) <= 128
    st_v, nw_v = [], []
    for v in ("ntsc", "pal"):
        s, n = bytes.fromhex(sr[v]["stock"]), bytes.fromhex(sr[v]["design"])
        assert len(s) == len(n) == rec_size
        assert all(s[i] == n[i] for i in range(rec_size) if i not in offs)
        st_v.append(bytes(s[i] for i in offs))
        nw_v.append(bytes(n[i] for i in offs))
    assert len(set(st_v + nw_v)) == 4
    arr = lambda tbl: "{ " + ", ".join("{ " + ", ".join(f"{{ {hx(v)} }}" for v in row) + " }" for row in tbl) + " }"
    out += [
        "#define MULTI_REC 1",
        "#define N_RECS 1",
        "#define REC_VARIANTS 2",
        '#define REC_VARIANTS_TEXT "NTSC 60 Hz or PAL 50 Hz"',
        f"#define REC_BYTES {len(offs)}",
        "static const u32 rec_modes[N_RECS] = { 0x0ae0 };",
        'static const char *const rec_mode_text[N_RECS] = { "0x0ae0" };',
        'static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };',
        f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(f'0x{k:x}' for k in offs)} }};",
        f"static const u8 rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = {arr([st_v])};",
        f"static const u8 rec_new[N_RECS][REC_VARIANTS][REC_BYTES] = {arr([nw_v])};",
        f'#define SITES_TEXT "{len(sites)}"',
        f'#define ALL_TEXT "{len(sites) + 1}"',
        "struct cp_site { u64 address; u32 length; const u8 *stock; const u8 *changed; const unsigned short *offs; u32 noffs; };",
        "static const struct cp_site cp_sites[] = {",
        *rows,
        "};",
    ]
    (HERE / "expected_sites_og_fhd60_3x2_zv_202.h").write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(f"PASS expected_sites_og_fhd60_3x2_zv_202.h: {len(sites)} cp_sites + 1 MULTI_REC mode 0x0ae0 ({len(offs)} offs)")
    return spans


def build_k16(cp: bytes, k5_spans: list[tuple[int, int]]) -> None:
    d = json.loads(resolve_design("og_fhd60_3x2_zv_202").read_text(encoding="utf8"))
    word_hook_ids = {"CP-cave", "CP-size5", "CP-pict-ratio", "CP-hdmi-pict", "CP-lcdfill"}
    cp_patches = [p for p in d["patches"] if p["binary"] == "cpapp-b.bin" and p["id"] in word_hook_ids]
    cp_guards = [g for g in d["guards"] if g["binary"] == "cpapp-b.bin"]
    assert len(cp_patches) == 5 and len(cp_guards) == 9
    _emit_ordered_words_header(
        cp,
        "og_fhd60_3x2_zv_202",
        "expected_words_og_fhd60_3x2_zv_202.h",
        cp_patches,
        cp_guards,
        extra_excluded_spans=k5_spans,
    )


def build_k29(av: bytes) -> None:
    d = json.loads(resolve_design("og_fhd60_3x2_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    assert d["artifact_sha256"]["av-cam.bin"] == av_sha
    code_page = 0x218000
    data_page = 0x38D000

    ad_code: list[tuple[int, bytes, bytes]] = []
    ad_data: list[tuple[int, int, bytes, bytes]] = []
    for p in d["patches"]:
        if p["binary"] != "av-cam.bin":
            continue
        if p["kind"] == "A0-unit":
            off = int(p["file_off"], 16)
            old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
            assert len(old) == len(new) == 4 and off % 4 == 0
            assert code_page <= off and off + 4 <= code_page + 0x1000
            assert av[off : off + 4] == old
            ad_code.append((off, old, new))
        elif p["kind"] == "A3-clip":
            off = int(p["file_off"], 16)
            old, new = bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
            assert av[off : off + len(old)] == old and len(old) % 4 == 0
            for k in range(0, len(old), 4):
                w_off = off + k
                o4, n4 = old[k : k + 4], new[k : k + 4]
                if o4 != n4:
                    assert w_off % 4 == 0 and data_page <= w_off and w_off + 4 <= data_page + 0x1000
                    ad_data.append((w_off, 1, o4, n4))
    assert len(ad_code) == 2 and len(ad_data) == 2

    # Non-overlapping 16B guards in 0x38d000..0x38e000 bracketing A3-clip row 6 (0x38d86c..0x38d878)
    for g in d["guards"]:
        if g["binary"] == "av-cam.bin" and data_page <= int(g["file_off"], 16) < data_page + 0x1000:
            goff, gb = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
            assert len(gb) == 16 and av[goff : goff + 16] == gb
            ad_data.append((goff, 0, gb, b""))
    post_g_off = 0x38D880
    post_g_b = av[post_g_off : post_g_off + 16]
    ad_data.append((post_g_off, 0, post_g_b, b""))
    ad_data.sort(key=lambda r: r[0])
    for k in range(len(ad_data) - 1):
        assert ad_data[k][0] + len(ad_data[k][2]) <= ad_data[k + 1][0], "K29 ad_data overlap"
    assert 1 <= len(ad_code) <= 16 and 1 <= len(ad_data) <= 16

    code_page_bytes = av[code_page : code_page + 0x1000]
    out = [
        "/* Generated by gen_zv_studio.py from designs/og_fhd60_3x2_zv_202.json (ZV-E1 2.02). Do not edit. */",
        f"/* av-cam.bin {av_sha[:16]}...: {len(ad_code)} code sites in 0x{code_page:x}, {len(ad_data)} data entries in 0x{data_page:x}. */",
        '#define AD_DESIGN "og_fhd60_3x2_zv_202"',
        "#define AD_KVA 0xffffffc001000000UL",
        f"#define AD_CODE_PAGE 0x{code_page:x}UL",
        f"#define AD_DATA_PAGE 0x{data_page:x}UL",
        "#define AD_ALIGN 0x200000UL",
        "struct ad_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
        "static const struct ad_site ad_code[] = {",
        *[
            f"    {{ 0x{o:x}, {len(old)}, 1, {{ {h16(old)} }}, {{ {h16(new)} }} }},"
            for o, old, new in sorted(ad_code)
        ],
        "};",
        "static const struct ad_site ad_data[] = {",
        *[
            f"    {{ 0x{o:x}, {len(old)}, {kind}, {{ {h16(old)} }}, {{ {h16(new)} }} }},"
            for o, kind, old, new in ad_data
        ],
        "};",
        "static const u8 ad_code_file[4096] = {",
    ]
    for i in range(0, 4096, 16):
        out.append(f"    {hx(code_page_bytes[i : i + 16])},")
    out.append("};")
    (HERE / "expected_ad_og_fhd60_3x2_zv_202.h").write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")
    print(f"PASS expected_ad_og_fhd60_3x2_zv_202.h: ad_code={len(ad_code)}, ad_data={len(ad_data)}")


def build_k19(av: bytes, lm: bytes, lm_filesz: int) -> None:
    d = json.loads(resolve_design("og_fhd60_3x2_zv_202").read_text(encoding="utf8"))
    av_sha = hashlib.sha256(av).hexdigest()
    lm_sha = hashlib.sha256(lm).hexdigest()
    assert d["artifact_sha256"]["av-cam.bin"] == av_sha
    assert d["artifact_sha256"]["libmpr.so"] == lm_sha

    av_sites: list[tuple[int, bytes, bytes]] = []
    for p in d["patches"]:
        if p["binary"] != "av-cam.bin" or p["kind"] in ("A0-unit", "A3-clip"):
            continue
        off, old, new = int(p["file_off"], 16), bytes.fromhex(p["old"]), bytes.fromhex(p["new"])
        assert len(old) == len(new) <= 16 and old != new and av[off : off + len(old)] == old
        av_sites.append((off, old, new))
    assert len(av_sites) == 112

    av_guards: list[tuple[int, bytes]] = []
    for g in d["guards"]:
        if g["binary"] != "av-cam.bin":
            continue
        off, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        if off < 0x38E000:
            continue  # A0-unit & A3-clip guards belong to K29/K30
        assert 0 < len(b) <= 16 and av[off : off + len(b)] == b
        av_guards.append((off, b))
    assert len(av_guards) == 14

    lm_patches = [p for p in d["patches"] if p["binary"] == "libmpr.so"]
    lm_sites_ordered = _chunk_and_order_libmpr_patches(lm, lm_filesz, lm_patches)
    lm_guards: list[tuple[int, bytes]] = []
    for g in d["guards"]:
        if g["binary"] != "libmpr.so":
            continue
        off, b = int(g["file_off"], 16), bytes.fromhex(g["bytes"])
        assert 0 < len(b) <= 16 and lm[off : off + len(b)] == b and off + len(b) <= lm_filesz
        lm_guards.append((off, b))
    assert len(lm_guards) == 11

    _emit_ordered_mp_header(
        "og_fhd60_3x2_zv_202",
        "expected_mp_og_fhd60_3x2_zv_202.h",
        av_sha,
        lm_sha,
        av_sites,
        av_guards,
        lm_sites_ordered,
        lm_guards,
        lm_filesz,
        mp_max=384,
    )


def check_pair_disjoint(packs_a: list[dict], packs_b: list[dict]) -> None:
    """Assert zero site overlaps and zero guard-vs-site collisions between two compatible pack sets."""
    all_a = [
        (pk["name"], bname, off, off + len(old))
        for pk in packs_a
        for bname, key in (("av-cam.bin", "av_sites"), ("libmpr.so", "lm_sites"))
        for off, old, _ in pk[key]
    ]
    all_b = [
        (pk["name"], bname, off, off + len(old))
        for pk in packs_b
        for bname, key in (("av-cam.bin", "av_sites"), ("libmpr.so", "lm_sites"))
        for off, old, _ in pk[key]
    ]
    for n1, b1, s1, e1 in all_a:
        for n2, b2, s2, e2 in all_b:
            if b1 == b2 and s1 < e2 and s2 < e1:
                raise AssertionError(f"Compatible site overlap: {n1} {b1} {s1:#x} vs {n2} {s2:#x}")
    for pk in packs_a:
        for bname, gkey in (("av-cam.bin", "av_guards"), ("libmpr.so", "lm_guards")):
            for go, gb in pk[gkey]:
                ge = go + len(gb)
                for n2, b2, s2, e2 in all_b:
                    if bname == b2 and go < e2 and s2 < ge:
                        raise AssertionError(f"Compatible guard collision: {pk['name']} {bname} {go:#x} vs {n2} {s2:#x}")
    for pk in packs_b:
        for bname, gkey in (("av-cam.bin", "av_guards"), ("libmpr.so", "lm_guards")):
            for go, gb in pk[gkey]:
                ge = go + len(gb)
                for n1, b1, s1, e1 in all_a:
                    if bname == b1 and go < e1 and s1 < ge:
                        raise AssertionError(f"Compatible guard collision: {pk['name']} {bname} {go:#x} vs {n1} {s1:#x}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate ZV-E1 2.02 studio patch headers")
    ap.add_argument("--fw-dir", type=Path, default=DEFAULT_FW_DIR)
    args = ap.parse_args()

    fw = args.fw_dir
    av = (fw / "av-cam.bin").read_bytes()
    lm = (fw / "libmpr.so").read_bytes()
    cp = (fw / "cpapp-b.bin").read_bytes()
    _, _, lm_filesz = first_pt_load(lm)

    emit_multi_rec_sites_zv(cp)

    v19 = build_v19(av, lm, lm_filesz, include_mp4=True)
    l19 = build_v19(av, lm, lm_filesz, include_mp4=False)
    v19_keys = {("av-cam.bin", o) for o, _, _ in v19["av_sites"]} | {
        ("libmpr.so", o) for o, _, _ in v19["lm_sites"]
    }
    b19 = build_b19(av, lm, lm_filesz)
    i19 = build_i19(av, lm, lm_filesz, v19_keys)

    check_and_emit_mp_packs([v19, l19, b19, i19])
    build_h16(cp)
    emit_fused_zv(fw, cp, av, lm, lm_filesz, v19, b19, i19)

    # Track 1: HFR 50p/60p/120p 16:9 Auto-Fallback (R16/R17 + R19/R20)
    build_r16(cp)
    r19 = build_r19(av, lm, lm_filesz, l19)

    # Track 2: High-Bitrate 29.97p Long-GOP overlay (T19/T20)
    t19 = build_t19(av, lm, lm_filesz)
    check_and_emit_mp_packs([t19])
    check_pair_disjoint([t19], [v19, l19, b19, i19, r19])
    check_pair_disjoint([r19], [b19, i19, t19])

    # Track 3: Experimental 1920x1280 50p/59.94p 3:2 Binned Open Gate (K5/K6 + K16/K17 + K29/K30 + K19/K20)
    k5_spans = emit_fhd60_sites_zv(cp)
    build_k16(cp, k5_spans)
    build_k29(av)
    build_k19(av, lm, lm_filesz)


if __name__ == "__main__":
    main()

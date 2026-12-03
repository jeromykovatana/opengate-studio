#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Multi-body CT6 volatile RAM step runner for OpenGate Studio (zve1_202, a7s3_501, fx3_702, fx3a_200, fx3a_202, fx30_601, a6700_200, a7iv_602, a7c_203, zve10_203)."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import posixpath
import re
import struct
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
KITS_DIR = REPO_ROOT / "kits"
SRC_DIR = REPO_ROOT / "src"
CT1_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
CT6_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT6_memory_read_check"

for _p in (HERE, CT1_DIR, CT6_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import ct1_common as c  # noqa: E402
import ct1_sim  # noqa: E402
import ct6_level1_run as R  # noqa: E402
import studio_cineprobe  # noqa: E402

BODY_CONFIG: dict[str, dict[str, Any]] = {
    "zve1_202": {
        "prefix": "zv",
        "model": "ZV-E1",
        "header_model": "ZV-E1",
        "reader": "zvread",
        "firmware": "2.02",
        "expected_json": "zv_expected.json",
        "report_name": "zv_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "On the ZV-E1 the power switch undoes only part of it (the encoder side stays): keep the camera on between steps."
        ),
    },
    "a7s3_501": {
        "prefix": "s3",
        "model": "ILCE-7SM3",
        "header_model": "ILCE-7SM3",
        "reader": "s3read",
        "firmware": "5.01",
        "expected_json": "s3_expected.json",
        "report_name": "s3_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "On the a7S III (5.01), toggling the power switch resets coprocessor RAM while retaining encoder patches: always pull the battery >= 10s to restore stock, and keep the camera on between steps."
        ),
    },
    "fx3_702": {
        "prefix": "fx3",
        "model": "ILME-FX3",
        "header_model": "ILME-FX3",
        "reader": "fx3read",
        "firmware": "7.02",
        "expected_json": "fx3_expected.json",
        "report_name": "fx3_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "On the FX3 / a7S III coprocessor software the power switch may clear only part of it: keep the camera on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "fx3a_200": {
        "prefix": "fx3a",
        "model": "ILME-FX3A",
        "header_model": "ILME-FX3A",
        "reader": "fx3aread",
        "firmware": "2.00",
        "expected_json": "fx3a_expected.json",
        "report_name": "fx3a_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "fx3a_202": {
        "prefix": "fx3a",
        "model": "ILME-FX3A",
        "header_model": "ILME-FX3A",
        "reader": "fx3aread",
        "firmware": "2.02",
        "expected_json": "fx3a_expected.json",
        "report_name": "fx3a_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "fx30_601": {
        "prefix": "fx30",
        "model": "ILME-FX30",
        "header_model": "ILME-FX30",
        "reader": "fx30read",
        "firmware": "6.01",
        "expected_json": "fx30_expected.json",
        "report_name": "fx30_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "a6700_200": {
        "prefix": "a6700",
        "model": "ILCE-6700",
        "header_model": "ILCE-6700",
        "reader": "a6700read",
        "firmware": "2.00",
        "expected_json": "a6700_expected.json",
        "report_name": "a6700_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "a7iv_602": {
        "prefix": "a7iv",
        "model": "ILCE-7M4",
        "header_model": "ILCE-7M4",
        "reader": "a7ivread",
        "firmware": "6.02",
        "expected_json": "a7iv_expected.json",
        "report_name": "a7iv_report.txt",
        "jiritsu_mount": "fallback",
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "a7c_203": {
        "prefix": "a7c",
        "model": "ILCE-7C",
        "header_model": "ILCE-7C",
        "reader": "a7cread",
        "firmware": "2.03",
        "expected_json": "a7c_expected.json",
        "report_name": "a7c_report.txt",
        "jiritsu_mount": True,
        "result_paths": (R.RESULT_PATH_NET, R.RESULT_PATH_JIT),
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
    "zve10_203": {
        "prefix": "zve10",
        "model": "ZV-E10",
        "header_model": "ZV-E10",
        "reader": "zve10read",
        "firmware": "2.03",
        "expected_json": "zve10_expected.json",
        "report_name": "zve10_report.txt",
        "jiritsu_mount": True,
        "result_paths": (R.RESULT_PATH_NET, R.RESULT_PATH_JIT),
        "power_switch_note": (
            "This was a WRITE step. A cold boot (battery out for 10 seconds) undoes everything written. "
            "Keep the camera powered on between steps, and pull the battery >= 10s to restore stock."
        ),
    },
}

STEP_LEVEL_BASE: dict[str, int] = {
    "L": 200,
    "S": 300,
    "C": 400,
    "M": 500,
    "V": 600,
    "H": 700,
    "B": 800,
    "I": 900,
    "P": 1000,
    "Q": 1100,
    "F": 1200,
    "R": 1300,
    "T": 1400,
    "K": 1500,
    "Y": 1600,
    "D": 1700,
    "X": 1800,
    "G": 1900,
    "Z": 2000,
    "N": 2100,
    "A": 2200,
    "E": 2300,
    "J": 2400,
    "U": 2500,
    "W": 2600,
}

MultiStepGuard = R.MultiStepGuard
VALID_READER_PREFIXES: tuple[str, ...] = tuple(f"{cfg['reader']} " for cfg in BODY_CONFIG.values())

# Superseded studio + upstream ArcaneLantern helper SHA-256 hashes (auto-cleaned if left on /tmp/jiritsu/libJit.so).
EARLIER_LIBS: dict[str, str] = {
    # Superseded fx3_702 studio builds
    "9fd94c179f8c7b721600313a1e7a7f2a173a1a3dae24319fe4411cba4dac5946": "earlier fx3_702 L5 (libJit_fx3_L5.so)",
    "6c8544fb91879ba4c1b8ce9351826253b61557d797466f836e4e8e65b0acf3b6": "earlier fx3_702 L6 (libJit_fx3_L6.so)",
    "47400649ac29ac03fd77b4805e0a41c60b4a3cfa1ae5e3f384f0d33a0b503050": "earlier fx3_702 L19 (libJit_fx3_L19.so)",
    "6ca3ee7df282bda70bc50bb4f9284ccc622c2c20e6ab64b964a949148a33d836": "earlier fx3_702 L20 (libJit_fx3_L20.so)",
    "f134ab54bdd485eff7643df63b9f59d4d1d7ce9040273183788c2fdd687063b5": "earlier fx3_702 V19 (libJit_fx3_V19.so)",
    "cf215b6115089b9d860b5fc6b09f9e4d69919f6c90f60ae7f24fe9b33afd853e": "earlier fx3_702 V20 (libJit_fx3_V20.so)",
    "616d24d147dbf646deb0df3257ceeab39790e03bc301645b69852917c8e9813e": "earlier fx3_702 B19 (libJit_fx3_B19.so)",
    "040341f109d2b1ba956558cdaa665a839faef81dc53c8f3e4ba125949903e26d": "earlier fx3_702 B20 (libJit_fx3_B20.so)",
    "ccfd54779e384a5b903ca880d4f9a559d2a8b0077b03a72bdb8ac59cf8e19321": "earlier fx3_702 I19 (libJit_fx3_I19.so)",
    "32c4d2d168224ef16ba75025d92a79c135ac34437f3767e2b32fa67cd556161c": "earlier fx3_702 I20 (libJit_fx3_I20.so)",
    # Superseded a7s3_501 studio builds
    "5bc1bdcee924e1bd30e405fc29c269440b2c36548ede357d8e34c5d21cc4efa3": "earlier a7s3_501 L5 (libJit_s3_L5.so)",
    "5ea7f7cac2a2bda8628a3dda9012532c7c508f6ea5ce9603021474ee5249f69c": "earlier a7s3_501 L6 (libJit_s3_L6.so)",
    "85b5882d0fd2f2525a6eab109ed7ee8ea2f53be42351b56af52e2e7f7f47d588": "earlier a7s3_501 L19 (libJit_s3_L19.so)",
    "3683c64f54784cfb7fde5af0c4b4096cb6cd3d58cc9c3d988c92abd1c9358f86": "earlier a7s3_501 L20 (libJit_s3_L20.so)",
    "3ef580f51952b458f3191fb08190311544f5fdc188b0151c5c0a57737bfc52c3": "earlier a7s3_501 V19 (libJit_s3_V19.so)",
    "145af3e92df71648b15cd6fabd569963d3d990f1bd5f32df822a0a0688791653": "earlier a7s3_501 V20 (libJit_s3_V20.so)",
    "07afc62ff0fcfe6f3f207d90ed88e4b84e0edb1fd7c6a2ae02e9a4bc8c5888ba": "earlier a7s3_501 B19 (libJit_s3_B19.so)",
    "f1d6a368322019d19411948e74edba6ced6cf4f56dc95a2ebec1f825b72f218f": "earlier a7s3_501 B20 (libJit_s3_B20.so)",
    "dc3e9bec05aa6ea665a88e1c155ce6430c93c4c55a1ec118b4bf7e732dacbec7": "earlier a7s3_501 I19 (libJit_s3_I19.so)",
    "cdcccfee1a9ca2f0fb0c09c50dbd8c09561bdb644fe5a74c1e317a1d714bf371": "earlier a7s3_501 I20 (libJit_s3_I20.so)",
    # Superseded zve1_202 studio builds
    "5d419a3222f413b01a05c3dcf27f85c3cd2de16354f44d4feae79a084edfae47": "earlier zve1_202 L5 (libJit_zv_L5.so)",
    "0850515ead1d11214509974f30edc22889db23a6fa81cc4a67b236883f6dc9e6": "earlier zve1_202 L6 (libJit_zv_L6.so)",
    "4341773dcfb1cb922379075ed2760f75e9443e7a9127f9ae80ddd5ebff895c26": "earlier zve1_202 L19 (libJit_zv_L19.so)",
    "f54bb2855db9fe4e7d48c7eec06f67b9b9c218ebe8fb839ad4e219406df9a987": "earlier zve1_202 L20 (libJit_zv_L20.so)",
    "657ea733c8574c6a2d9ab6961f09c513c219a4a588375f34348e0e284da69f01": "earlier zve1_202 V19 (libJit_zv_V19.so)",
    "e77f71adfd1850944aeff91c5ba210f7cfeddadcb5582cc931bbd5c2e8ba98c3": "earlier zve1_202 V20 (libJit_zv_V20.so)",
    "974e2624d0cf34862deb2585606715893af026fc0201c2e47d5f65083a3637a6": "earlier zve1_202 B19 (libJit_zv_B19.so)",
    "7d1bfb6eaaa6d08438522fbf56138f572a49f431cea5b87dbf0599749837da72": "earlier zve1_202 B20 (libJit_zv_B20.so)",
    "8c9640e98f817420502b33d2723e8030f4a6db4d6bae007323fb38735db91f28": "earlier zve1_202 I19 (libJit_zv_I19.so)",
    "5a623fcdfd7ea86b8b8a65a640a3cd75fff58db9d0322053501d3eb5137d9466": "earlier zve1_202 I20 (libJit_zv_I20.so)",
    # Upstream ArcaneLantern prebuilt helpers (check/dump across fx3, a7siii, zve1)
    "fcf97a8ea56abee543734779b8cac10267b4b33adda863a4032c11436e6d78ce": "upstream fx3 check (libJit_fx3_check.so)",
    "ad2bae7922865dd7faf3bce59aa4114e53fe56ce4366b133c96ce91414592527": "upstream fx3 dump (libJit_fx3_dump.so)",
    "e8adeae97caab3b26958068de0dcf1dacd76ad8483333b5cf23f91743d6a91dc": "upstream a7siii check (libJit_s3_check.so)",
    "ad416c29151f435f45aa71c6bb8f4bb9cf24c85bf098945642e92bf76f37f91c": "upstream a7siii dump (libJit_s3_dump.so)",
    "c25e08bf01dbd4e314d91a54aa39ec450c2326e43030df6c8277e73b57a508e0": "upstream zve1 check (libJit_zv_check.so)",
    "30aab4055212647723c26e8d5332e926fe73cb6898370aa28496799576996421": "upstream zve1 dump (libJit_zv_dump.so)",
    # Superseded v0.1.3-alpha (417b28a) helpers before L3-nrt-vline NrtMetaWrapper::Init update
    "fd78700bec66c78cd13e421adfc52ea1b5d3c418711c69571cf0a1d9ad9cf627": "v0.1.3-alpha zve1_202 check (libJit_zv_check.so)",
    "2b676263ccb09969cd2f8fce985578593fd0756f11198e25faef840e88733cfe": "v0.1.3-alpha zve1_202 dump (libJit_zv_dump.so)",
    "a2c3cda80851abf0f6a592de817c365cdaf0143325d7f70af4fac114bb29f31a": "v0.1.3-alpha zve1_202 V19 (libJit_zv_ogfile2560_hs_s_v3.so)",
    "796f58d4ef240e90a9bda244f66da884c320f48d34ce19bbe87831c8cc279777": "v0.1.3-alpha zve1_202 V20 (libJit_zv_ogfile2560_hs_s_v3_60p.so)",
    "413c968dbc583d218594cd9d09e653305f04396e880c665a33eab6e1d0756d35": "v0.1.3-alpha zve1_202 I19 (libJit_zv_ogfile2560_i.so)",
    "058b41f320c49181df1d0dba4f42d340cc509eb6c81d12c09d3fab68191062e4": "v0.1.3-alpha zve1_202 I20 (libJit_zv_ogfile2560_i_60p.so)",
    "d80e4e951c33b9a3bdddc99a4996a666951eed9a276fe842534f57346328480a": "v0.1.3-alpha a7s3_501 check (libJit_s3_check.so)",
    "68790cda22525c1f54b270403c8aa611599e927518454416b4d7fb4f0e1e808f": "v0.1.3-alpha a7s3_501 dump (libJit_s3_dump.so)",
    "68a33c49b145cdfd39c28c390e669b34d24d74c78dc0f45d5ffadbd93a1e8d18": "v0.1.3-alpha a7s3_501 V19 (libJit_s3_ogfile2560_hs_s_v3.so)",
    "e78762128deeb703ed9b40f00397eeb0428722fe9761d0ab5a755c016dcda4c9": "v0.1.3-alpha a7s3_501 V20 (libJit_s3_ogfile2560_hs_s_v3_60p.so)",
    "ab4bdee0c1aaa38b4635a9c500680e66ebef5dffe2f7a6a9ee55119e3f041e47": "v0.1.3-alpha fx3_702 check (libJit_fx3_check.so)",
    "15e35b234e17a06a1ee72f51e20ab40fbcf8feabc6ccfa87c24834de7b0818b2": "v0.1.3-alpha fx3_702 dump (libJit_fx3_dump.so)",
    "4f3be4553237ded7091d88410ddc7b6b4b086308e956db7b64681ca31e8ffdbd": "v0.1.3-alpha fx3_702 V19 (libJit_fx3_ogfile2560_hs_s_v3.so)",
    "2670d65b38a3a17c0a5600e605afdc2f3697324aca2d81d395a02e50f89bd32e": "v0.1.3-alpha fx3_702 V20 (libJit_fx3_ogfile2560_hs_s_v3_60p.so)",
    "51cc4c86d2d2f40436dd02dc2b101bf0dcdb6ad88d726b64156c696695987941": "v0.1.3-alpha fx3_702 I19 (libJit_fx3_ogfile2560_i.so)",
    "9d0ea28bbd768315553d47486ed810c62518d7e00faf34033065a004a1a95f1c": "v0.1.3-alpha fx3_702 I20 (libJit_fx3_ogfile2560_i_60p.so)",
    "4c1892e449447d42d32d1e5d27ac2a9e6aa2a5520cd6d48f84ad71ae7cd912ac": "upstream a7c (libJit_a7c_L16.so)",
    "54efa61db10f1857a59c6d9d1b99af81b1fdbd7d99050c6358d552cec70431d0": "upstream a7c (libJit_a7c_L17.so)",
    "dc57b8b58487b68c8f11faf265106aa016c683bf8baedbc540335a313208b895": "upstream a7c (libJit_a7c_L19.so)",
    "c0bad2f024e05a0d8c4e4bbce69e35b15f7f525cdb3209133ecf2189583eb10b": "upstream a7c (libJit_a7c_L20.so)",
    "4deb370a3376a99477146afec7d8292462215a1f98f5716e3f841071f41ff5ba": "upstream a7c (libJit_a7c_L5.so)",
    "9606475c32a27999ed74748baac1a89616f92105857dff35eec01a03efa5f931": "upstream a7c (libJit_a7c_L6.so)",
    "41f1f28a0388ab9642b326b84f2d129cccdb4d2ec65abda0a58a6dfc46e04a81": "upstream a7c (libJit_a7c_check.so)",
    "4f88f9bc2615855b05dc340fb7549660c1e97f8a22bfc23298ed052765364090": "upstream a7c (libJit_a7c_dump.so)",
    "78b01eb1397f708d6aea397080ac33c6b6c6aee9cee7981627ebe949f3a731e5": "upstream zve10 (libJit_zve10_L16.so)",
    "f64e55b1348c8c6b7634bb6abf335d94aae07cf9b3eec3499adc698307ba8f62": "upstream zve10 (libJit_zve10_L17.so)",
    "714ffb1315280d019c53248cbd6ddc9af20701854aacc576818fb8e49edbf7d1": "upstream zve10 (libJit_zve10_L19.so)",
    "b89aa077025f2827a8eeffc95904c69891620a8b8efbd3380931f23cc6efb7be": "upstream zve10 (libJit_zve10_L20.so)",
    "971fa595d65cc518dd1615e7a1f2b7591dad1e75535da4b9104c164f4c2a3f77": "upstream zve10 (libJit_zve10_L5.so)",
    "196cdf731cd21860256cbb772467f20749ea6e3b1721841c70d51bf824e2ebf6": "upstream zve10 (libJit_zve10_L6.so)",
    "fc8dd57f6f373fb9695493b9d2e4c9260f846bfbc9b79f2a02be0b42a3959e46": "upstream zve10 (libJit_zve10_check.so)",
    "06f163b51d828b4bfb787816302b37cb2c4065bac60b70246da1139efaa1e678": "upstream zve10 (libJit_zve10_dump.so)",
    # Superseded v1 a7c_203 studio builds
    "48825211fa35c11e31690e070eafb282d491544ca033dd093a0f0b97a09a4a44": "earlier a7c_203 v1 check (libJit_a7c_check.so)",
    "25f7f9a9cef57b4a7d13a498b29fa25d769c0058738c8ab7836eaf4a2e6570b1": "earlier a7c_203 v1 dump (libJit_a7c_dump.so)",
    "aa9cbc84bf3beb86c1753d18588236e8b93829c7910c92c5c43c42f81bcfc1d8": "earlier a7c_203 v1 L5 (libJit_a7c_L5.so)",
    "726a32821e3c5d306eb86220655c2941916eb415925e7d9c2d6997dff1776beb": "earlier a7c_203 v1 L6 (libJit_a7c_L6.so)",
    "8748d2a053e22a9f37e04fe3c7b6b438280c9ccc8a5e1a1e108f210fd5eeabeb": "earlier a7c_203 v1 L16 (libJit_a7c_L16.so)",
    "87ab92a761a2e2e1bc9492b24ec219cd18a33bc6370fdfa29e5bb1a73db4c598": "earlier a7c_203 v1 L17 (libJit_a7c_L17.so)",
    "702b834fe66de9d82ea85e6cd5fb6eeed68e26f9d000b85ffe0871633dfeee5d": "earlier a7c_203 v1 L19 (libJit_a7c_L19.so)",
    "72ae948f0576ac06eafd7268b67cef13101bb7dcb3d4c1dcf4adf55617eab004": "earlier a7c_203 v1 L20 (libJit_a7c_L20.so)",
    # Superseded v2 read-only a7c_203 builds (before ft_backup 0xD8..0x41C av_hdr fix)
    "56e51eb0be20ca2e76c1c441453b59d7c978dad75cb3db458bd51ef01fddc4de": "earlier a7c_203 v2 check (libJit_a7c_check.so)",
    "4f56d2dad9fdffa63140354218d5377eb0246439854fe5d88346f3f53e8b4c9f": "earlier a7c_203 v2 dump (libJit_a7c_dump.so)",
    # Superseded v2 a7c_203 builds (before replacing CamShadow 0xE21982 with pure-.text 0x376CE6 norestart branch)
    "d3ee52ffd9dc92a0a3abcfd11f30f538da6ea596777e2c52c431a020cebf0a93": "earlier a7c_203 v2 check (libJit_a7c_check.so)",
    "37237bc91b24e5792d1704a3d5c86ce537296be1fc898e74d8bcd20b79170618": "earlier a7c_203 v2 dump (libJit_a7c_dump.so)",
    "dc169a83687e24ac10ffae0ad98646bd3413ca3a34cd79f95f235fe7d65b4dd8": "earlier a7c_203 v2 L5 (libJit_a7c_L5.so)",
    "73fbd3102db3489b43d41331951fb0455335d2c5544362c85b536ea2a66d2e8b": "earlier a7c_203 v2 L6 (libJit_a7c_L6.so)",
    "129d5aec3c86c6736ae8d817f6c409602d9870d45be74b830bb965f8dad65ce3": "earlier a7c_203 v2 S1 (libJit_a7c_S1.so)",
    "c94fb4c5db3ef3d34dcdae9f7ee1400baded892cbca74e63b078845423e36556": "earlier a7c_203 v2 S2 (libJit_a7c_S2.so)",
    # Superseded v2 (0x376ce6 Test 17) a7c_203 builds (before Test 16 + LnkSGC 0xfc0a1354/0xfc0a2354 window fix)
    "ebd342a087e4c3987f7ddf1ba1b9dd5ff3d1bc736e3f0c90385e087d399ad3fb": "earlier a7c_203 v2 check (libJit_a7c_check.so)",
    "22fbe0310f1983fae140348ba901cbf9c5d17cfe0b2fd687da146ef9c360afb7": "earlier a7c_203 v2 dump (libJit_a7c_dump.so)",
    "a89288f24cda420421c668f5793b4f350e0c5c63a85ef2d616dd32124dff0e9b": "earlier a7c_203 v2 L5 (libJit_a7c_L5.so)",
    "40f9e08e6290294007adb5b339c3bcca7868b2cb2e440cc7e2346071a38f2f23": "earlier a7c_203 v2 L6 (libJit_a7c_L6.so)",
    # Superseded v3 (ogdfe_a7c_v3 +92) a7c_203 builds (before ogdfe_a7c_v4 +264 PDAF-aligned readout)
    "0d3b85fa45333a8589a8a3b4c88adc2bf008593508061ef6ae426ac10e3b6710": "earlier a7c_203 v3 check (libJit_a7c_check.so)",
    "b98fad7abd5467eb9c2772380f7e7c653e3438d720db47c7c9c8f7ca6cb09a14": "earlier a7c_203 v3 dump (libJit_a7c_dump.so)",
    "d7fba0e5532c55c22f30eb1d650069e789c8073cd0aee8a92f563c18e367b64c": "earlier a7c_203 v3 L5 (libJit_a7c_L5.so)",
    "b910b71ceeed270caed9eb4b966b0e57b44287620daac94ca84adc07076527a2": "earlier a7c_203 v3 L6 (libJit_a7c_L6.so)",
    # Superseded v4 (ogdfe_a7c_v4 +264) a7c_203 builds (before ogdfe_a7c_v5 +624 full 3:2 + mp4_3x2_a7c_v1)
    "60ec4fea1a9465b012fa03816ea812bbdf04b5a31c8e74625b819afae2d31aa1": "earlier a7c_203 v4 check (libJit_a7c_check.so)",
    "f516a255b642b91cb0028f5607d034e61528d3efd10904515f4b7452b5ed9396": "earlier a7c_203 v4 dump (libJit_a7c_dump.so)",
    "ce8dd7d735b2a4e05ecae19d61eeb5c2cc84cc1832ffc8634c9d7c24097a64d8": "earlier a7c_203 v4 L5 (libJit_a7c_L5.so)",
    "defabb539469df44a2abfa7b0961c03d05bbb1fc34bc73a5cd189b889719bf8d": "earlier a7c_203 v4 L6 (libJit_a7c_L6.so)",
    # Superseded Kit v3 a7c_203 read-only builds (before Kit v4 screen_3x2 S16/S17)
    "65b5650c356542b24be3ea518e0351bf5ec4d06ee1e035bee828775ae13b22aa": "earlier a7c_203 Kit v3 check (libJit_a7c_check.so)",
    "01018eb5533938957dcdb0ef6d656eaf3b7f8be428b6e97f6b690e15226fb855": "earlier a7c_203 Kit v3 dump (libJit_a7c_dump.so)",
    # Superseded Kit v4 (lcd32_a7c_v1) a7c_203 builds (before Kit v5 lcd32_a7c_v2 libObj+viewUnified2)
    "347339b01d895a471a928fd06e06970f5e8297afe868a375b8dd3c37d0b35046": "earlier a7c_203 Kit v4 check (libJit_a7c_check.so)",
    "dfd2189fe9b110d3813f48d3e0f1478f6ba58eb5f1c2b43bcdc3e5d8b3453413": "earlier a7c_203 Kit v4 dump (libJit_a7c_dump.so)",
    "11604dbf6d53bfe1b9606c6d7e63ac1352983d2dd91b468b06775477d222580b": "earlier a7c_203 Kit v4 S16 (libJit_a7c_S16.so)",
    "2834c584b9edbbe181c0073c7c9465bcb3ff4b42525e5c61888b7d6dadda7813": "earlier a7c_203 Kit v4 S17 (libJit_a7c_S17.so)",
    # Superseded Kit v5 (lcd32_a7c_v2) a7c_203 builds (before Kit v6 lcd32_a7c_v3 ExecCommandSetYuvLayout)
    "8e9d870b5c8d04be5fb9e908eb5f701d2f03d9de3076df81b2e845b7c6a559da": "earlier a7c_203 Kit v5 check (libJit_a7c_check.so)",
    "1ab471d02a95f0511fa18242589ba5e0a13adad6daf90a01eb02f9ababb2126d": "earlier a7c_203 Kit v5 dump (libJit_a7c_dump.so)",
    "20b4ed86a5553075b3c09860affb603a188eac86c1f1db63f3e0d5f2eac06825": "earlier a7c_203 Kit v5 S16 (libJit_a7c_S16.so)",
    "91a04617016d7a4282e60b45844fe42c9708dada77248840ee1557a3cd831f86": "earlier a7c_203 Kit v5 S17 (libJit_a7c_S17.so)",
    # Superseded Kit v6 (lcd32_a7c_v3) a7c_203 builds (before Kit v7 lcd32_a7c_v4)
    "156a7b18cc7ef627cc3a1db2d21a8818a2f2998b879c5522646580a8455912be": "earlier a7c_203 Kit v6 check (libJit_a7c_check.so)",
    "48afdf5c80d823de0c5dd539451c23d6f55411687f3c5c081543ee073b06d9bb": "earlier a7c_203 Kit v6 dump (libJit_a7c_dump.so)",
    "5751538a2ef33af8a30418bf1493a7488f42ff54bd957fa7320a931422a7139d": "earlier a7c_203 Kit v6 S16 (libJit_a7c_S16.so)",
    "7672eef6fd76b197596cc8ba2b4bb08de8216733d10c23d930302705a7267c9d": "earlier a7c_203 Kit v6 S17 (libJit_a7c_S17.so)",
    # Superseded Kit v7 (lcd32_a7c_v4) a7c_203 builds (before Kit v8 lcd32_a7c_v5 av-cam OutYuv hook)
    "887193ee1b422bea5b749b93fdc16166b473ed4d9efdf0c6e52411add7a42d67": "earlier a7c_203 Kit v7 check (libJit_a7c_check.so)",
    "4984f8f37b2926df43484504e4d25f4db6ecff13c9ea29ecf53d39c32f7ddf0d": "earlier a7c_203 Kit v7 dump (libJit_a7c_dump.so)",
    "7f1095f4223de6067ac3eafac25f26c3f2606d47f85ae7f8e1f29a21b1787f8c": "earlier a7c_203 Kit v7 S16 (libJit_a7c_S16.so)",
    "49cc336aa66fd64f9b8f1268b0686567521b8e6927eac21b4934f59410c61739": "earlier a7c_203 Kit v7 S17 (libJit_a7c_S17.so)",
    # Superseded Kit v8 (lcd32_a7c_v5) a7c_203 builds (before Kit v9 lcd32_a7c_v6 VdfInputCmdSetYuvLayoutOption LCD+EVF slot hook)
    "788cfeb88ec908154ebdadfc3264cf9aad32bf3d22c4b8c8b92df36bc454c9b4": "earlier a7c_203 Kit v8 check (libJit_a7c_check.so)",
    "23b8547fbb4b27bbdaae5a8e1be1deef3e7444bf7d1471433310f52876140050": "earlier a7c_203 Kit v8 dump (libJit_a7c_dump.so)",
    "5d9189424f59215022518f1817654da54790e9a5824b31a7fd1034740f296dce": "earlier a7c_203 Kit v8 S16 (libJit_a7c_S16.so)",
    "bc2178d23eb4b13bac04e5420eb36ecba5094440de288ee76557fc3459ecacae": "earlier a7c_203 Kit v8 S17 (libJit_a7c_S17.so)",
    # Superseded Kit v9 (lcd32_a7c_v6) a7c_203 builds (before Kit v10 lcd32_a7c_v7 Movie-only 3:2 AF corner brackets)
    "e1c499544fceddb5f2a64214ed1f23dd27f773d0e9053422b69684272b3583e3": "earlier a7c_203 Kit v9 check (libJit_a7c_check.so)",
    "64de446fa779291e2e6f713fdf85c32c25a108d0ec70a5a3fc57663e31dc1768": "earlier a7c_203 Kit v9 dump (libJit_a7c_dump.so)",
    "900f2641b15327e9cc2079c21bb54d00263b3bc46bb620d5ec2c568d90d527b5": "earlier a7c_203 Kit v9 S16 (libJit_a7c_S16.so)",
    "4a72f4127e37e977357629324070173c85bb1f31f6cd6a96f8c85d81528083a6": "earlier a7c_203 Kit v9 S17 (libJit_a7c_S17.so)",
    # Superseded v1 zve10_203 studio builds (before Jiritsu MOUNT + /tmp_network + ft_backup av_hdr fix)
    "60b2485269c2dd7e2a9712564754fce7f93fe86277bb583f0693c0d6666fa001": "earlier zve10_203 v1 check (libJit_zve10_check.so)",
    "e2642232bf99ac551617ba3a65ad6a598ee23048388d2d99c8883229cca621ce": "earlier zve10_203 v1 dump (libJit_zve10_dump.so)",
    "a649649868719ff9af27e0bc484f4fdbf9c37455d495c872226d2a42e2bf7816": "earlier zve10_203 v1 L5 (libJit_zve10_L5.so)",
    "c37e3bbd5889b35751623e06062454d1c000db307b8fbe081bef3e2bd6966ffa": "earlier zve10_203 v1 L6 (libJit_zve10_L6.so)",
    "5e57462a79758a2ac022d698682efc249a7b33e2c001c8e9aaf6e88f81de3ea8": "earlier zve10_203 v1 L16 (libJit_zve10_L16.so)",
    "b31cd2aa356eaacde07b52fad1fcdce97693b70ab1e2974d030042871253a21b": "earlier zve10_203 v1 L17 (libJit_zve10_L17.so)",
    "d204ebd3d17dca9098f236642e728b901675762bba1ae76ff3dc9e62ee672733": "earlier zve10_203 v1 L19 (libJit_zve10_L19.so)",
    "16a6246b232af6a28095ed22afc0888788f1a9723a44948ff447b88ad58e02dc": "earlier zve10_203 v1 L20 (libJit_zve10_L20.so)",
    # Superseded v2 zve10_203 dump build (before adding IMX284/FE/DFE/timing_rom/refresh_state pages)
    "ac6e3a9f6cec848ffcf832cf58f071b03a67c64942c6ef72e37ef6709a70d277": "earlier zve10_203 v2 dump (libJit_zve10_dump.so)",
    # Superseded v2 zve10_203 read-only builds (before adding screen_3x2 lcd32_zve10_v1 S16/S17 & viewUnified2.so checks)
    "14683d600de5f9c231ca5e79b4a4729f72312182a1a307251dd33f01b25c9cba": "earlier zve10_203 v2 check (libJit_zve10_check.so)",
    "696fb047c883d0eae735630cc32c64113caeae834c9ac70c024dd476ccc90824": "earlier zve10_203 v2 dump (libJit_zve10_dump.so)",
    # Superseded v0.2.0-alpha zve1_202, a7s3_501, fx3_702 builds (prior to Phase-2 readcheck/fused hardening)
    "81f5faa2801c6b27fe2997cc9685e496fa9ab3180876f625ee24d1713b1c8cf6": "earlier v0.2.0 zve1_202 check (libJit_zv_check.so)",
    "107e5e0d816093945842e3514eee76cca55f3aac40b37900e63fb1dc0b7e278d": "earlier v0.2.0 zve1_202 dump (libJit_zv_dump.so)",
    "0438210013bb92964a283439c7bcf9a721985017309e125fed652dbd115febc2": "earlier v0.2.0 zve1_202 cineprobe (libJit_zv_cineprobe.so)",
    "5f2d902a11d8b0030d3557a3235dd436deadedc1d6c214b87f9ac86ce86c1a8c": "earlier v0.2.0 zve1_202 L13 (libJit_zv_L13.so)",
    "af27650a021bdbdb3ae0270663c8cee21f0b8c302450ea8b87c041ea74bd28c9": "earlier v0.2.0 zve1_202 L14 (libJit_zv_L14.so)",
    "24f6697f0dab5f5bea24933cc667aa490af2cb57841beb1d5f80f55fa40cfcc3": "earlier v0.2.0 zve1_202 L5 (libJit_zv_L5.so)",
    "40887db79186cc46988ee39ea488fe7a44d9eab210a084befe4ec999d0fd1142": "earlier v0.2.0 zve1_202 L6 (libJit_zv_L6.so)",
    "4261077b9c3b3b0534534d4926e4e38efdd05707b0b1a80959e18defc3d1e264": "earlier v0.2.0 zve1_202 L16 (libJit_zv_L16.so)",
    "8dbe4247edf49fbc3fdbc51a8bfdc6795212c83980469b5a8b9a8ec15de03c27": "earlier v0.2.0 zve1_202 L17 (libJit_zv_L17.so)",
    "91feca335466618d3a3c0c97942d848291829d166ac2840aa48854ceffeea77e": "earlier v0.2.0 zve1_202 L19 (libJit_zv_L19.so)",
    "461f9c66293096f73cd547c9f6435fa926285696984fb9374a20c413bfbea675": "earlier v0.2.0 zve1_202 L20 (libJit_zv_L20.so)",
    "511e8afec18ad02b598d12132f7c683d2661387cd4945fe8a8fdf7ea48b8c5a2": "earlier v0.2.0 zve1_202 V19 (libJit_zv_V19.so)",
    "77ce5c981f0f683c0db40e0ff790c0fbb9db68610e10cfa31f408c7e514a812b": "earlier v0.2.0 zve1_202 V20 (libJit_zv_V20.so)",
    "a82430f73be411ce2ea84ba53653d8460ad1855bf153eda83373adab82741683": "earlier v0.2.0 zve1_202 S16 (libJit_zv_S16.so)",
    "86087137ad4e513bd3eb0fdf2a787f794f75ba2df7031c3ec53637927454876c": "earlier v0.2.0 zve1_202 S17 (libJit_zv_S17.so)",
    "431c8b87cbf5ffaa8a769c1881765eac52af17e471c1e7c6f50cea96ba6fba7e": "earlier v0.2.0 zve1_202 C19 (libJit_zv_C19.so)",
    "d6d96e8a72f86375d3a27bf7bccfe05276b0c340edd4da11d1265c8b0791a35c": "earlier v0.2.0 zve1_202 C20 (libJit_zv_C20.so)",
    "001ecd26d0f63365cb4a072693a47bc8f5ae2d4860dc2b746e625ae48a0d2fe6": "earlier v0.2.0 zve1_202 H16 (libJit_zv_H16.so)",
    "4993539bbab698425b2b183ef0d202f9bcf9185f6ab58a12e275a18bfb5ab169": "earlier v0.2.0 zve1_202 H17 (libJit_zv_H17.so)",
    "d463d7bd9198ebfe0aa7d55e462e317b73836b76d97c8e883a5346f18ca56a97": "earlier v0.2.0 zve1_202 I19 (libJit_zv_I19.so)",
    "ed9ad7e0afca66e55d61f771d39db2c14b981e28fa18894094e0e3b8c00c7e39": "earlier v0.2.0 zve1_202 I20 (libJit_zv_I20.so)",
    "d682525538674745423e3f7f33dd09b2d8eb2c6a149ea857dbc27a1b1cb5e8e3": "earlier v0.2.0 zve1_202 Q19 (libJit_zv_Q19.so)",
    "684ac3a1bc1cf0ef95d9f1c8e57a5bb8e40c6b5cfa9b508977e90c62df9ec382": "earlier v0.2.0 zve1_202 Q20 (libJit_zv_Q20.so)",
    "07e12a02510bfc071339b18d7f371a54220699ae6673728f4fd91be9b6751d11": "earlier v0.2.0 zve1_202 F19 (libJit_zv_F19.so)",
    "5db1bd135b9102d5e292dac64e17b51b45cd331d4a31df43d2bdea2114bc85a8": "earlier v0.2.0 zve1_202 F20 (libJit_zv_F20.so)",
    "bf337c40a726059a2f38d3d2656fd6cb2a5663417ee7b4e5e3ef035335631fa9": "earlier v0.2.0 a7s3_501 check (libJit_s3_check.so)",
    "24a77b75a6fc8b8b47fa54c0171d232a728388979f135c262636a615f902e1ac": "earlier v0.2.0 a7s3_501 dump (libJit_s3_dump.so)",
    "0647b94e4320ee1536b8b4ae54cd880870b27be5e3250693fe4c668284c308a1": "earlier v0.2.0 a7s3_501 cineprobe (libJit_s3_cineprobe.so)",
    "371ded6d9cb66e8d8b26b582c2af171b9dd31c235bc6a2c4ffc8037d6e108947": "earlier v0.2.0 a7s3_501 L5 (libJit_s3_L5.so)",
    "1fdd3296387814c1fc577fad439059447c362e2eddbff20e7310b63a93707ac1": "earlier v0.2.0 a7s3_501 L6 (libJit_s3_L6.so)",
    "ff206663b7df61ef6e20d182bbefba3e5341f2ddf1df588ffb38123f70eadc67": "earlier v0.2.0 a7s3_501 L16 (libJit_s3_L16.so)",
    "b56744396d5035c3862b276c4e9a85e950c0bbe890accd849bb8102fee0533ba": "earlier v0.2.0 a7s3_501 L17 (libJit_s3_L17.so)",
    "b87e5fb342be98d50d8a01beb93d8ffc0bdaf205d4caa19844b4cf966947b216": "earlier v0.2.0 a7s3_501 L19 (libJit_s3_L19.so)",
    "526c85a73e37d763d4529c73ca3a36333eac323468b0b64c1b5432f7a0238583": "earlier v0.2.0 a7s3_501 L20 (libJit_s3_L20.so)",
    "99d99617e53bf8e3d5a9618ef82a0c6b25abcd3dd16e7018340cca7bd4f90e04": "earlier v0.2.0 a7s3_501 V19 (libJit_s3_V19.so)",
    "2217e5ea39158875ffbe8cb285bb55f30d487f3ca99cbe2681c107cb3252d94a": "earlier v0.2.0 a7s3_501 V20 (libJit_s3_V20.so)",
    "ffd20cf41d5bf2bc2376ef97f1d78dd1c9e4e307c4f1f4949d8af60e2de46333": "earlier v0.2.0 a7s3_501 S16 (libJit_s3_S16.so)",
    "1f3afee9fd04b0fa90a6455a8b8c65f108c348c6c4336339da9409a586d317fc": "earlier v0.2.0 a7s3_501 S17 (libJit_s3_S17.so)",
    "3a90cc6e280826c7f3aa70eb4aedef40aca63eb7c5b59957d9b6a6cfd88bde0f": "earlier v0.2.0 a7s3_501 C19 (libJit_s3_C19.so)",
    "9de9a4924d4bfc8a2c253168e13c121732dc9868f9a2f350c9eb97b4816ae069": "earlier v0.2.0 a7s3_501 C20 (libJit_s3_C20.so)",
    "7803f8dc4ada404cbb3a4ebf60ea20e10eedf87f12b7c0b5cfa5cf44b7030a11": "earlier v0.2.0 a7s3_501 H16 (libJit_s3_H16.so)",
    "39533ce5e9d20fff7040723e96d4ad7c973c8b962363ea7b6b46d268e9cf893e": "earlier v0.2.0 a7s3_501 H17 (libJit_s3_H17.so)",
    "12ea26beab58616a91add9aaff44abae7dd639309715a7dae39783c1cdfa4aea": "earlier v0.2.0 a7s3_501 I19 (libJit_s3_I19.so)",
    "9f9155559bd9c9864bb1dbb9d5c01256268f48a94d85ba07af8820a249294025": "earlier v0.2.0 a7s3_501 I20 (libJit_s3_I20.so)",
    "b247072218de50e431687f0cc783f04fb757623ade0126287edd0ba0d040a25d": "earlier v0.2.0 a7s3_501 Q19 (libJit_s3_Q19.so)",
    "837e280abdbbfeb197f0929cea1d00c1c7d8dc34de17fe0d7762188ead60f729": "earlier v0.2.0 a7s3_501 Q20 (libJit_s3_Q20.so)",
    "862b669adbf29deabc97b3c776b2b5e02469fa01c958b344f0d715b217976bc4": "earlier v0.2.0 a7s3_501 F19 (libJit_s3_F19.so)",
    "561570dbe98d134d3c021415ff5118e8401d16bcac50f224f4efcd65039308a3": "earlier v0.2.0 a7s3_501 F20 (libJit_s3_F20.so)",
    "0704afcb30c8bca13c98143b1754bc473d17ea1edb74ead5af9de3d72ee30ce0": "earlier v0.2.0 fx3_702 check (libJit_fx3_check.so)",
    "fc0d15039c4780bce0e6518f64b501b3d751d6326ed12fbf410910cd9374da00": "earlier v0.2.0 fx3_702 dump (libJit_fx3_dump.so)",
    "8863615a1f2cb6a684bf5937d23638da280ac8cf79d257d313089cbb51f0d864": "earlier v0.2.0 fx3_702 cineprobe (libJit_fx3_cineprobe.so)",
    "aaba9ec264b73d9f2cc28fa64b9ac5e3bc1001af41c801606e16b4d88ab903dd": "earlier v0.2.0 fx3_702 L5 (libJit_fx3_L5.so)",
    "16d14ae4b326614f6bdb11aec1c03b7d7db70e5bfc64be6ba1d76052e5ab3f4b": "earlier v0.2.0 fx3_702 L6 (libJit_fx3_L6.so)",
    "cf644fb3d893c54ed80bffdde74fc51d7a4aab90bd74486f240ae23aaf3f636f": "earlier v0.2.0 fx3_702 L16 (libJit_fx3_L16.so)",
    "5a3c16bf88a3f7f817df12ea0e9aea8dc8e694755af69ac86f6e8339c6eba0d4": "earlier v0.2.0 fx3_702 L17 (libJit_fx3_L17.so)",
    "745d95184a2ad10a91ad91775620ac8ae3c741c8f30ba5c350725dd1870f9561": "earlier v0.2.0 fx3_702 L19 (libJit_fx3_L19.so)",
    "6871dfa07ec82f90ab61fbcb0de76e6d7df45fcff04ac89b32fb3b5e9c6cb53b": "earlier v0.2.0 fx3_702 L20 (libJit_fx3_L20.so)",
    "4979e885241c0916b0b791fa3c3ba94b1785a8f468a87e6dd2d3cfad2f032695": "earlier v0.2.0 fx3_702 V19 (libJit_fx3_V19.so)",
    "c00045208cc411065d4e177145384aec6de434ec9315f153b5ceb508bd496cfc": "earlier v0.2.0 fx3_702 V20 (libJit_fx3_V20.so)",
    "bc40334bb9bd44b69f6f6eb268b90f37696e1126c773dfe483acb0f9b369beef": "earlier v0.2.0 fx3_702 S16 (libJit_fx3_S16.so)",
    "50a962685412467e2c9fb3f60440c2a8de5cf6d26ec71f1e4d7c305c4b396f0e": "earlier v0.2.0 fx3_702 S17 (libJit_fx3_S17.so)",
    "8000d194233c372ea7ac48c8c921199b9429cb92aca40850d68a505386926764": "earlier v0.2.0 fx3_702 H16 (libJit_fx3_H16.so)",
    "60de7b1265ed4fbf2884f66fff344d1d06dc5f80a64868ada5affed89f827ba9": "earlier v0.2.0 fx3_702 H17 (libJit_fx3_H17.so)",
    "14de1b6a43e93865770443edbac4cdc5f1955410c1401a5ad6029d2577df152c": "earlier v0.2.0 fx3_702 I19 (libJit_fx3_I19.so)",
    "886a013da25aa8e6fe01d02b9900590369046339c8ebf44b16aecc9a3bd69e44": "earlier v0.2.0 fx3_702 I20 (libJit_fx3_I20.so)",
    "c0ccb8c8fd80007cbc308720a78deec19fc132067ae5d04c78a555b27f63cc74": "earlier v0.2.0 fx3_702 P29 (libJit_fx3_P29.so)",
    "671de524a2848830c89764420b69f4417a92cc249b5f5a6726f9fbaac9080079": "earlier v0.2.0 fx3_702 P30 (libJit_fx3_P30.so)",
    "45dd2662ac0f9ead2bcce9c6be2a130f419896445f438689cdbb492eaabe9b26": "earlier v0.2.0 fx3_702 Q19 (libJit_fx3_Q19.so)",
    "b8f75fb098d1b540ac821a9540ad61391473be0a19d19dcd8b1f3b6fcd0a2615": "earlier v0.2.0 fx3_702 Q20 (libJit_fx3_Q20.so)",
    "36a943cc3dc103db75aa04fcdda7cdb7fceaa05643b3ee894adebe1890c5f1b6": "earlier v0.2.0 fx3_702 F19 (libJit_fx3_F19.so)",
    "54c65e682b6172e3604686f95064f4fbae6057f11bba3b005c8d05f0e0a0a7f5": "earlier v0.2.0 fx3_702 F20 (libJit_fx3_F20.so)",
}
EXTRA_LIBS: dict[str, str] = {}

# Active context configured by use()
CURRENT_BODY: str = "zve1_202"
CURRENT_WHICH: str = "check"
CURRENT_KIT_DIR: Path = KITS_DIR / "zve1_202"
CURRENT_MANIFEST: dict[str, Any] = {}
CURRENT_EXPECTED: dict[str, Any] = {}
CURRENT_WRITE_STEPS: dict[str, tuple[str, str, str]] = {}


def private_root() -> Path:
    return Path(os.environ.get("OPENGATE_CAMERA_PRIVATE") or c.PRIVATE_ROOT)


def load_body_manifest(body_id: str) -> tuple[Path, dict[str, Any]]:
    if body_id not in BODY_CONFIG:
        raise ValueError(f"Unsupported body_id: {body_id!r}")
    kit_dir = KITS_DIR / body_id
    man_path = kit_dir / "manifest.json"
    if not man_path.is_file():
        raise FileNotFoundError(f"Missing manifest: {man_path}")
    with man_path.open("r", encoding="utf8") as f:
        return kit_dir, json.load(f)


def load_body_expected(body_id: str) -> dict[str, Any]:
    cfg = BODY_CONFIG[body_id]
    exp_path = SRC_DIR / body_id / cfg["expected_json"]
    if not exp_path.is_file():
        raise FileNotFoundError(f"Missing expected JSON: {exp_path}")
    with exp_path.open("r", encoding="utf8") as f:
        spec = json.load(f)
    if "id_files" not in spec and "artifact_sha256" in spec:
        hdr_path = SRC_DIR / body_id / f"{cfg['prefix']}_expected.h"
        hdr_text = hdr_path.read_text(encoding="utf8") if hdr_path.is_file() else ""
        cp_sites: list[dict[str, Any]] = []
        cp_block = re.search(r"static const struct cp_site cp_sites\[\]\s*=\s*\{(.*?)\};", hdr_text, re.S)
        if cp_block:
            for name, addr, length, soft in re.findall(
                r'\{\s*"([^"]+)"\s*,\s*(0x[0-9a-fA-F]+)U?\s*,\s*(\d+)U?\s*,\s*[^,]+,\s*[^,]+,\s*(\d+)\s*\}',
                cp_block.group(1),
            ):
                cp_sites.append({
                    "name": name,
                    "address": hex(int(addr, 16)),
                    "length": int(length),
                    "soft": int(soft),
                })
        av_guards: list[str] = []
        guard_block = re.search(r"static const struct av_guard av_guards\[\]\s*=\s*\{(.*?)\};", hdr_text, re.S)
        if guard_block:
            av_guards = re.findall(r'\{\s*"([^"]+)"\s*,', guard_block.group(1))
        arts = spec["artifact_sha256"]
        raw_pages = spec.get("id_pages", {})
        if isinstance(raw_pages, list):
            id_pages = {str(row["address"]).lower(): str(row["sha256"]) for row in raw_pages}
        else:
            id_pages = raw_pages
        counts = spec.get("counts", {})
        spec = {
            **spec,
            "label": f"{cfg['reader']}_v1",
            "id_files": {
                f"/{name}": arts[name]
                for name in ("appFw.so", "libmpr.so", "libsencore.so", "libJiritsu.so")
                if name in arts
            },
            "id_pages": id_pages,
            "cp_sites": cp_sites,
            "lm_sites": int(counts.get("lm_comb", 0)) + int(counts.get("lm_hdr", 0)),
            "av_sites": int(counts.get("av_sites", 0)),
            "av_guards": av_guards,
        }
    return spec


def step_level(which: str) -> int:
    if which == "check":
        return 101
    if which == "dump":
        return 102
    if which == "cineprobe":
        return 103
    if which == "Zprobe":
        return 104
    if which == "A18":
        return 105
    if which == "E18":
        return 106
    if len(which) < 2 or which[0] not in STEP_LEVEL_BASE or not which[1:].isdigit():
        raise ValueError(f"Unsupported step name: {which!r}")
    return STEP_LEVEL_BASE[which[0]] + int(which[1:])


def step_pins(manifest: dict[str, Any]) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str, str]]]:
    pins: dict[str, tuple[str, str]] = {}
    for k in ("check", "dump", "cineprobe", "Zprobe", "A18", "E18"):
        entry = manifest.get("readonly", {}).get(k)
        if isinstance(entry, dict):
            pins[k] = (entry["file"], entry["sha256"])
    write_steps: dict[str, tuple[str, str, str]] = {}
    for k, entry in manifest.get("steps", {}).items():
        pins[k] = (entry["file"], entry["sha256"])
        write_steps[k] = (entry["file"], entry["sha256"], entry.get("summary", k))
    return pins, write_steps


_BENIGN_DIAG_SECTION_PREFIXES = (
    "== dir /proc/driver/pcie",
    "== file /proc/driver/pcie/",
    "== dir /sys/module/liro/parameters",
    "== file /sys/module/liro/parameters/",
    "== dir /log",
    "== file /log/",
)
_BENIGN_DIAG_BANG_RE = re.compile(
    r"^!! (?:read failed -21|open failed -\d+|truncated at \d+ bytes)$"
)


def _partition_problem_lines(lines: list[str]) -> tuple[list[str], list[str]]:
    """Split '!!' lines into (actionable_problems, benign_diagnostic_preamble_notices).

    Fail closed: any '!!' line inside action/verification sections ('== level ',
    '== identity:', '== coprocessor', '== main-processor', '== summary') or outside
    the known optional diagnostic directory dumps stays in actionable_problems.
    Inside an open diagnostic file dump ('== file /log/...', etc.), raw file lines
    beginning with '== ' cannot hijack section state until '== end ' closes the file.
    """
    problems: list[str] = []
    diag_problems: list[str] = []
    current_section = ""
    in_action_area = False
    in_diag_file = False
    for ln in lines:
        if in_diag_file:
            if ln.startswith("== end "):
                in_diag_file = False
            elif ln.startswith("!!"):
                if _BENIGN_DIAG_BANG_RE.match(ln):
                    diag_problems.append(ln)
                else:
                    problems.append(ln)
            continue
        if ln.startswith("== "):
            current_section = ln
            if ln.startswith("== file ") and ln.startswith(_BENIGN_DIAG_SECTION_PREFIXES):
                in_diag_file = True
            elif ln.startswith(("== level ", "== identity:", "== coprocessor", "== main-processor", "== summary")):
                in_action_area = True
        elif ln.startswith("!!"):
            if (
                not in_action_area
                and current_section.startswith(_BENIGN_DIAG_SECTION_PREFIXES)
                and _BENIGN_DIAG_BANG_RE.match(ln)
            ):
                diag_problems.append(ln)
            else:
                problems.append(ln)
    return problems, diag_problems


def parse_write_result(which: str, what: str, data: bytes) -> dict[str, Any]:
    text = data.decode("utf8", "replace")
    lines = text.split("\n")
    pick = lambda start: next((ln for ln in lines if ln.startswith(start)), None)
    if which in ("Z19", "Z20", "A19", "A20", "E19", "E20"):
        head = lines[0] if lines else ""
        if which == "Z19":
            header_ok = head == "ZV_FTP_RAM_V1"
            ok_prefixes = ("RESULT=APPLY_OK", "RESULT=ALREADY_ACTIVE")
            res_line = pick("RESULT=") or ""
            complete = header_ok and bool(res_line)
            if res_line.startswith(ok_prefixes[0]):
                outcome = "DONE"
            elif res_line.startswith(ok_prefixes[1]):
                outcome = "NOTHING TO DO"
            elif res_line.startswith("RESULT=ABORT_"):
                outcome = "NOTHING WRITTEN"
            else:
                outcome = "UNKNOWN"
        elif which == "Z20":
            header_ok = head.startswith((
                "ZV_WILDCARD_STAGE2_V1 ",
                "ZV_WILDCARD_STAGE1_V1",
                "FX3_WILDCARD_STAGE2_V1 ",
                "FX3_WILDCARD_STAGE1_V1",
                "A7S3_WILDCARD_STAGE2_V1 ",
                "A7S3_WILDCARD_STAGE1_V1",
            ))
            ok_prefixes = ("RESULT=APPLY_OK", "RESULT=ALREADY_INSTALLED")
            res_line = pick("RESULT=") or ""
            complete = header_ok and bool(res_line)
            if res_line.startswith(ok_prefixes[0]):
                outcome = "DONE"
            elif res_line.startswith(ok_prefixes[1]):
                outcome = "NOTHING TO DO"
            elif res_line.startswith("RESULT=ABORT_"):
                outcome = "NOTHING WRITTEN"
            else:
                outcome = "UNKNOWN"
        elif which in ("A19", "A20"):
            header_ok = head == f"shutter_angle_zv_202 level={which}"
            res_line = pick(f"OK: {which} ") or pick("ERR: ") or ""
            complete = header_ok and bool(res_line)
            if which == "A19":
                if res_line.startswith("OK: A19 Shutter Angle applied"):
                    outcome = "DONE"
                elif res_line.startswith("OK: A19 already applied"):
                    outcome = "NOTHING TO DO"
                elif res_line.startswith("ERR: A19 write/verify failed"):
                    outcome = "UNDO INCOMPLETE"
                elif res_line.startswith("ERR: "):
                    outcome = "NOTHING WRITTEN"
                else:
                    outcome = "UNKNOWN"
            else:
                if res_line.startswith("OK: A20 Shutter Angle putback complete"):
                    outcome = "DONE"
                elif res_line.startswith("OK: A20 already stock"):
                    outcome = "NOTHING TO DO"
                elif res_line.startswith(("ERR: A20 pwrite64 failed", "ERR: A20 read-back verify failed")):
                    outcome = "UNDO INCOMPLETE"
                elif res_line.startswith("ERR: "):
                    outcome = "NOTHING WRITTEN"
                else:
                    outcome = "UNKNOWN"
        else:  # E19 / E20
            header_ok = head == f"cineei_zv_202 level={which}"
            ok_tok = "APPLY_OK" if which == "E19" else "PUTBACK_OK"
            idem_tok = "APPLY_IDEMPOTENT_OK" if which == "E19" else "PUTBACK_IDEMPOTENT_OK"
            res_line = pick(ok_tok) or pick(idem_tok) or pick("ERR: ") or ""
            complete = header_ok and bool(res_line)
            if res_line.startswith(ok_tok):
                outcome = "DONE"
            elif res_line.startswith(idem_tok):
                outcome = "NOTHING TO DO"
            elif res_line.startswith(("ERR: apply failed", "ERR: putback failed")):
                outcome = "UNDO INCOMPLETE"
            elif res_line.startswith("ERR: "):
                outcome = "NOTHING WRITTEN"
            else:
                outcome = "UNKNOWN"
        ok = outcome in ("DONE", "NOTHING TO DO")
        problems = [] if ok else [res_line or f"missing RESULT= line in {which}"]
        return {
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "header_ok": header_ok,
            "euid": "0",
            "sections": [res_line] if res_line else [],
            "problems": len(problems),
            "complete": complete,
            "s3": {
                "step": which,
                "what": what,
                "outcome": outcome,
                "ok": ok,
                "outcome_line": res_line or None,
                "problem_lines": problems,
                "diagnostic_problem_lines": [],
            },
        }
    problems, diag_problems = _partition_problem_lines(lines)
    header_ok = bool(lines) and lines[0].startswith(f"readcheck 1 level {which[1:]}")
    has_level_section = any(ln.startswith(f"== level {which[1:]}") for ln in lines)
    complete = any(ln.startswith("== done") for ln in lines[-3:])
    has_bang_nothing_written = any(
        ln.startswith("!!") and "nothing is written" in ln.lower()
        for ln in lines
    )
    outcome = (
        "UNDO INCOMPLETE"
        if (pick("!! UNDO INCOMPLETE") or pick("UNDO INCOMPLETE"))
        else "DONE"
        if pick("DONE: ")
        else "NOTHING TO DO"
        if pick("NOTHING TO DO")
        else "NOT DONE (everything put back)"
        if pick("NOT DONE: ")
        else "NOTHING WRITTEN"
        if (header_ok and complete and has_bang_nothing_written)
        else "UNKNOWN"
    )
    ok = outcome in ("DONE", "NOTHING TO DO") and header_ok and has_level_section and complete and not problems
    return {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "header_ok": header_ok,
        "euid": "not read" if not lines else "see the result",
        "sections": [ln for ln in lines if ln.startswith("== ")],
        "problems": len(problems),
        "complete": complete,
        "s3": {
            "step": which,
            "what": what,
            "outcome": outcome,
            "ok": ok,
            "outcome_line": (
                pick("DONE: ")
                or pick("NOTHING TO DO")
                or pick("NOT DONE: ")
                or pick("!! UNDO INCOMPLETE")
                or pick("UNDO INCOMPLETE")
            ),
            "problem_lines": problems,
            "diagnostic_problem_lines": diag_problems,
        },
    }


def _parse_wildcard_probe_result(data: bytes) -> dict[str, Any]:
    text = data.decode("utf8", "replace")
    lines = text.split("\n")
    head = lines[0] if lines else ""
    header_ok = head in (
        "ZV_WILDCARD_PROBE_RO_V1",
        "FX3_WILDCARD_PROBE_RO_V1",
        "A7S3_WILDCARD_PROBE_RO_V1",
    )
    res_line = next((ln for ln in lines if ln.startswith("RESULT=")), "")
    complete = header_ok and res_line == "RESULT=PROBE_OK"
    problems = [] if complete else [res_line or "missing RESULT=PROBE_OK"]
    verdict = "VERDICT READY (wildcard probe ok)" if complete else "VERDICT NOT READY"
    return {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "header_ok": header_ok,
        "euid": "0",
        "sections": [res_line] if res_line else [],
        "problems": len(problems),
        "complete": complete,
        "s3": {
            "header": head,
            "verdict": verdict,
            "state": "stock" if complete else "not_ready",
            "ready": complete,
            "problem_lines": problems,
            "diagnostic_problem_lines": [],
            "result_line": res_line,
        },
        "_pages": {},
    }


def _parse_shutter_a18_result(data: bytes) -> dict[str, Any]:
    text = data.decode("utf8", "replace")
    lines = text.split("\n")
    head = lines[0] if lines else ""
    header_ok = head == "shutter_angle_zv_202 level=A18"
    res_line = next((ln for ln in lines if ln.startswith(("OK: A18 ", "ERR: "))), "")
    complete = header_ok and res_line.startswith("OK: A18 readcheck PASSED ")
    state = "applied" if "(applied)" in res_line else ("stock" if complete else "not_ready")
    problems = [] if complete else [res_line or "missing A18 readcheck status"]
    verdict = f"VERDICT READY (shutter_angle {state})" if complete else "VERDICT NOT READY"
    return {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "header_ok": header_ok,
        "euid": "0",
        "sections": [res_line] if res_line else [],
        "problems": len(problems),
        "complete": complete,
        "s3": {
            "header": head,
            "verdict": verdict,
            "state": state,
            "ready": complete,
            "problem_lines": problems,
            "diagnostic_problem_lines": [],
            "result_line": res_line,
        },
        "_pages": {},
    }


def _parse_cineei_e18_result(data: bytes) -> dict[str, Any]:
    text = data.decode("utf8", "replace")
    lines = text.split("\n")
    head = lines[0] if lines else ""
    header_ok = head == "cineei_zv_202 level=E18"
    ok_line = next((ln for ln in lines if ln.startswith("READCHECK_OK ")), "")
    err_lines = [ln for ln in lines if ln.startswith("ERR: ")]
    complete = header_ok and bool(ok_line) and not err_lines
    state = "applied" if (complete and "undo_applied=1" in ok_line) else ("stock" if complete else "not_ready")
    problems = err_lines if err_lines else ([] if complete else [ok_line or "missing READCHECK_OK"])
    verdict = f"VERDICT READY (cine_ei {state})" if complete else "VERDICT NOT READY"
    return {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "header_ok": header_ok,
        "euid": "0",
        "sections": [ok_line] if ok_line else [],
        "problems": len(problems),
        "complete": complete,
        "s3": {
            "header": head,
            "verdict": verdict,
            "state": state,
            "ready": complete,
            "problem_lines": problems,
            "diagnostic_problem_lines": [],
            "result_line": ok_line,
        },
        "_pages": {},
    }


def parse_readonly_result(
    body_id: str,
    which: str,
    data: bytes,
    spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if which == "cineprobe":
        return studio_cineprobe.parse_cineprobe_report(body_id, data, spec)
    if which == "Zprobe":
        return _parse_wildcard_probe_result(data)
    if which == "A18":
        return _parse_shutter_a18_result(data)
    if which == "E18":
        return _parse_cineei_e18_result(data)
    cfg = BODY_CONFIG[body_id]
    if spec is None:
        spec = load_body_expected(body_id)
    fw = cfg["firmware"]
    text = data.decode("utf8", "replace")
    lines = text.split("\n")
    head = lines[0] if lines else ""
    accepted_labels = [spec["label"]]
    if body_id == "a7c_203" and "a7cread_v2" not in accepted_labels:
        accepted_labels.append("a7cread_v2")
    elif body_id == "zve10_203" and "zve10read_v2" not in accepted_labels:
        accepted_labels.append("zve10read_v2")
    expected_headers = {
        f"{cfg['reader']} {lbl} {which} for {cfg['header_model']} {fw}; read-only"
        for lbl in accepted_labels
    }
    header_ok = head in expected_headers
    complete = "== done" in lines[-3:] and lines[-3:].count("== done") == 1
    problem_lines, diag_problems = _partition_problem_lines(lines)

    same_pat = re.compile(rf" sha256 ([0-9a-f]{{64}})  SAME as the {re.escape(fw)} update$", re.M)
    diff_pat = re.compile(rf"DIFFERS from the {re.escape(fw)} update$")
    same_hashes = same_pat.findall(text)
    identity_differs = sum(1 for ln in lines if diff_pat.search(ln))
    expected_id_hashes = [*spec["id_files"].values(), *spec["id_pages"].values()]
    identity_ok = identity_differs == 0 and sorted(same_hashes) == sorted(expected_id_hashes)

    pages: dict[int, tuple[str, bytes]] = {}
    for ln in lines:
        if ln.startswith(("cppage ", "ddrpage ")):
            _, name, addr, hx = ln.split(" ", 3)
            pages[int(addr, 16)] = (name, bytes.fromhex(hx.strip()))

    sites: list[dict[str, Any]] = []
    site_lines_count = 0
    for ln in lines:
        if ln.startswith("site "):
            site_lines_count += 1
            m = re.match(
                r"site (\S+) (0x[0-9a-f]+) len (\d+)(?: bytes (?:differing from stock )?(\S+))?  (STOCK|TARGET|OTHER.*|NOT READ)$",
                ln,
            )
            if m:
                sites.append({
                    "name": m.group(1),
                    "address": m.group(2),
                    "length": int(m.group(3)),
                    "shown": m.group(4),
                    "state": m.group(5),
                })

    cp_ok = len(sites) == site_lines_count == len(spec["cp_sites"])
    if cp_ok:
        expected_cp = {int(row["address"], 16): row for row in spec["cp_sites"]}
        for row in sites:
            want = expected_cp.pop(int(row["address"], 16), None)
            if not want or row["length"] != want["length"] or row["name"] != want["name"]:
                cp_ok = False
                break
            st = row["state"]
            is_fx3_screen = body_id == "fx3_702" and want["name"].startswith("screen")
            if not want["soft"] or is_fx3_screen:
                if st not in ("STOCK", "TARGET"):
                    cp_ok = False
                    break
            else:
                if st not in ("STOCK", "TARGET", "OTHER (not counted: filled at run time)"):
                    cp_ok = False
                    break
        if expected_cp:
            cp_ok = False

    lm_lines = [ln for ln in lines if ln.startswith("lm ")]
    av_lines = [ln for ln in lines if ln.startswith("av ")]
    lm_stock = sum(1 for ln in lm_lines if ln.endswith("  STOCK"))
    lm_target = sum(1 for ln in lm_lines if ln.endswith("  TARGET"))
    lm_other = len(lm_lines) - lm_stock - lm_target
    av_stock = sum(1 for ln in av_lines if ln.endswith("  STOCK"))
    av_target = sum(1 for ln in av_lines if ln.endswith("  TARGET"))
    av_other = len(av_lines) - av_stock - av_target
    mp_ok = (
        len(lm_lines) == spec["lm_sites"]
        and len(av_lines) == spec["av_sites"]
        and lm_other == 0
        and av_other == 0
    )

    guard_lines = [ln for ln in lines if ln.startswith("guard ")]
    same_guards = [ln.split()[1] for ln in guard_lines if ln.endswith("  SAME")]
    guards_ok = len(same_guards) == len(guard_lines) and sorted(same_guards) == sorted(spec["av_guards"])

    verdicts = [ln for ln in lines if ln.startswith("VERDICT ")]
    all_checks_ok = header_ok and complete and not problem_lines and identity_ok and cp_ok and mp_ok and guards_ok

    if all_checks_ok and verdicts == ["VERDICT READY (stock preflight)"]:
        ready, state, verdict = True, "stock", "VERDICT READY (stock preflight)"
    elif all_checks_ok and verdicts in (
        ["VERDICT READY (open gate applied)"],
        ["VERDICT READY (open-gate target active)"],
    ):
        ready, state, verdict = True, "applied", verdicts[0]
    else:
        ready, state, verdict = False, "not_ready", "VERDICT NOT READY"

    cmd = re.search(r"== file /proc/cmdline\n(.*?)\n== end", text, re.S)
    ver = re.search(r"== file /proc/version\n(.*?)\n== end", text, re.S)

    s3 = {
        "header": head,
        "verdict": verdict,
        "state": state,
        "ready": ready,
        "identity_same": len(same_hashes),
        "identity_differs": identity_differs,
        "coprocessor_sites": sites,
        "libmpr_sites": lm_lines,
        "avcam_stock": av_stock,
        "avcam_target": av_target,
        "avcam_other": av_other,
        "avcam_guards": guard_lines,
        "problem_lines": problem_lines,
        "diagnostic_problem_lines": diag_problems,
        "pages": len(pages),
        "kernel_command_line": cmd.group(1).strip() if cmd else None,
        "kernel_version": ver.group(1).strip() if ver else None,
    }
    return {
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "header_ok": header_ok,
        "euid": "not read",
        "sections": [ln for ln in lines if ln.startswith("== ")],
        "problems": len(problem_lines),
        "complete": complete,
        "s3": s3,
        "_pages": pages,
    }


def check_result(data: bytes) -> dict[str, Any]:
    if CURRENT_WHICH in CURRENT_WRITE_STEPS:
        return parse_write_result(CURRENT_WHICH, CURRENT_WRITE_STEPS[CURRENT_WHICH][2], data)
    return parse_readonly_result(CURRENT_BODY, CURRENT_WHICH, data, CURRENT_EXPECTED)


def has_valid_toolkit_result_header(data: bytes, body_id: str | None = None) -> bool:
    """Return True if data starts with a recognized OpenGate Studio / readcheck header."""
    head = data.split(b"\n", 1)[0].decode("utf8", "replace")
    if head.startswith((
        "readcheck 1 level ",
        "ZV_WILDCARD_PROBE_RO_V1",
        "ZV_FTP_RAM_V1",
        "ZV_WILDCARD_STAGE1_V1",
        "ZV_WILDCARD_STAGE2_V1 ",
        "ZV_WILDCARD_V1",
        "FX3_WILDCARD_PROBE_RO_V1",
        "FX3_WILDCARD_STAGE1_V1",
        "FX3_WILDCARD_STAGE2_V1 ",
        "A7S3_WILDCARD_PROBE_RO_V1",
        "A7S3_WILDCARD_STAGE1_V1",
        "A7S3_WILDCARD_STAGE2_V1 ",
        "cineei_zv_202 level=",
        "shutter_angle_zv_202 level=",
    )):
        return True
    if body_id and body_id in BODY_CONFIG:
        return head.startswith(f"{BODY_CONFIG[body_id]['reader']} ")
    return head.startswith(VALID_READER_PREFIXES)


def known_answer_for(session: Any, camera: Any, kit_dir: Path, manifest: dict[str, Any], cfg: dict[str, str]) -> None:
    with (kit_dir / "DeviceInfo.xml").open("rb") as f:
        want = f.read()
    dev_pin = manifest.get("device_info", {})
    if isinstance(dev_pin, dict) and dev_pin.get("sha256"):
        if c.sha256(want) != dev_pin["sha256"]:
            raise c.StopTest("Kit DeviceInfo.xml SHA-256 mismatch; nothing sent")
    R.select(camera, R.KNOWN_PATH)
    status, data = R.command(camera, R.GET_FILE2, b"\x00\xff\x00")
    if status == R.WORK_AREA_UNMOUNTED:
        guard = R._active_guard(camera)
        if guard is not None and (c.PFUNC_ADJUST, 0x1001, R.JIRITSU_MOUNT) in (guard.rules or {}):
            session.log("auto_mount_on_0x10000004", path=R.KNOWN_PATH.decode())
            session.say("DeviceInfo.xml returned 0x10000004; mounting service work area (Jiritsu MOUNT) and retrying")
            mount_rec = R.jiritsu_mount(session, camera, R.MOUNT_WORK_AREA, "mount")
            if mount_rec.get("error") or mount_rec.get("status") not in (None, R.ST_OK):
                raise c.StopTest(
                    f"Jiritsu MOUNT failed: {mount_rec.get('error') or R.text(mount_rec.get('status'))}"
                )
            guard.auto_mounted = True
            R.select(camera, R.KNOWN_PATH)
            status, data = R.command(camera, R.GET_FILE2, b"\x00\xff\x00")
    if status == R.ST_OK:
        there = True
    elif status == R.ST_NO_FILE:
        there, data = False, b""
    else:
        raise c.StopTest(f"reading {R.KNOWN_PATH.decode()}: status {R.text(status)}")
    if not there or data != want:
        detail = (
            "the camera returned no file"
            if not there
            else f"{len(data)} bytes, SHA-256 {c.sha256(data)[:16]}"
        )
        raise c.StopTest(
            f"DeviceInfo.xml is not the file of the {cfg['firmware']} update ({detail}); nothing else is sent"
        )
    session.say(f"Known-answer read: DeviceInfo.xml equals the {cfg['firmware']} file")


def known_answer(session: Any, camera: Any) -> None:
    known_answer_for(session, camera, CURRENT_KIT_DIR, CURRENT_MANIFEST, BODY_CONFIG[CURRENT_BODY])


def _wildcard_banner(body_id: str, which: str) -> bytes | None:
    prefix = {"fx3_702": "FX3", "a7s3_501": "A7S3"}.get(body_id, "ZV")
    if which == "Zprobe":
        return f"{prefix}_WILDCARD_PROBE_RO_V1\nRESULT=ABORT_SIMULATED_TRANSPORT_ONLY\n".encode("utf8")
    if which == "Z19":
        return b"ZV_FTP_RAM_V1\nRESULT=APPLY_OK feature=zv_ftp_pid_ram (canned)\n"
    if which == "Z20":
        return f"{prefix}_WILDCARD_STAGE2_V1 self=/tmp_wbshd/libWcStage2.so\nRESULT=APPLY_OK (canned)\n".encode("utf8")
    return None


def run_helper(data: bytes) -> tuple[bytes, str]:
    del data
    wc = _wildcard_banner(CURRENT_BODY, CURRENT_WHICH)
    if wc is not None:
        return wc, "canned"
    if CURRENT_WHICH == "A18":
        return b"shutter_angle_zv_202 level=A18\nERR: A18 simulated transport only\n", "canned"
    if CURRENT_WHICH == "E18":
        return b"cineei_zv_202 level=E18\nERR: simulated transport only\n", "canned"
    if CURRENT_WHICH == "A19":
        return b"shutter_angle_zv_202 level=A19\nOK: A19 Shutter Angle applied (180 deg active)\n", "canned"
    if CURRENT_WHICH == "A20":
        return b"shutter_angle_zv_202 level=A20\nOK: A20 Shutter Angle putback complete (100% stock)\n", "canned"
    if CURRENT_WHICH == "E19":
        return b"cineei_zv_202 level=E19\nAPPLY_OK\n", "canned"
    if CURRENT_WHICH == "E20":
        return b"cineei_zv_202 level=E20\nPUTBACK_OK\n", "canned"
    if CURRENT_WHICH in CURRENT_WRITE_STEPS:
        lvl = CURRENT_WHICH[1:]
        text = (
            f"readcheck 1 level {lvl}\n"
            "euid 0\n"
            f"== level {lvl}\n"
            "DONE: every site holds the target bytes (canned)\n"
            "== done, bytes written before this line: 0\n"
        )
        return text.encode("utf8"), "canned"
    cfg = BODY_CONFIG[CURRENT_BODY]
    if CURRENT_WHICH == "cineprobe":
        text = (
            f"{cfg['reader']} cineprobe_v1 cineprobe for {cfg['header_model']} {cfg['firmware']}; read-only\n"
            "== file /proc/version\n"
            "Linux (simulated)\n\n"
            "== end 18 bytes\n"
            "== summary\n"
            "VERDICT NOT READY (simulated transport only)\n"
            "== done\n"
        )
        return text.encode("utf8"), "canned"
    label = CURRENT_EXPECTED["label"]
    text = (
        f"{cfg['reader']} {label} {CURRENT_WHICH} for {cfg['header_model']} {cfg['firmware']}; read-only\n"
        "== file /proc/version\n"
        "Linux (simulated)\n\n"
        "== end 18 bytes\n"
        "== summary\n"
        "VERDICT NOT READY (simulated transport only)\n"
        "== done\n"
    )
    return text.encode("utf8"), "canned"


def _body_mount_mode(body_id: str) -> str:
    """Return Jiritsu work-area mount mode for a body: 'always', 'fallback', or 'never'."""
    val = BODY_CONFIG[body_id].get("jiritsu_mount", False)
    if val is True or val == "always":
        return "always"
    if val == "fallback":
        return "fallback"
    return "never"


def _body_allow_mount(body_id: str) -> bool:
    return _body_mount_mode(body_id) in ("always", "fallback")


def _body_proactive_mount(body_id: str) -> bool:
    return _body_mount_mode(body_id) == "always"


_WILDCARD_RESULT_PATHS_BY_BODY: dict[str, dict[str, tuple[bytes, ...]]] = {
    "zve1_202": {
        "Zprobe": (b"/tmp/jiritsu/zv_wc_probe.txt",),
        "Z19": (b"/tmp/jiritsu/zv_ftp_ram.txt",),
        "Z20": (b"/tmp/jiritsu/zv_wc_stage2.txt", b"/tmp/jiritsu/zv_wc_stage1.txt"),
    },
    "fx3_702": {
        "Zprobe": (b"/tmp/jiritsu/fx3_wc_probe.txt",),
        "Z20": (b"/tmp/jiritsu/fx3_wc_stage2.txt", b"/tmp/jiritsu/fx3_wc_stage1.txt"),
    },
    "a7s3_501": {
        "Zprobe": (b"/tmp/jiritsu/s3_wc_probe.txt",),
        "Z20": (b"/tmp/jiritsu/s3_wc_stage2.txt", b"/tmp/jiritsu/s3_wc_stage1.txt"),
    },
}


def _step_result_paths(body_id: str, which: str | None = None) -> tuple[bytes, ...]:
    if which:
        body_map = _WILDCARD_RESULT_PATHS_BY_BODY.get(body_id, {})
        if which in body_map:
            return body_map[which]
    return tuple(BODY_CONFIG[body_id].get("result_paths") or (R.RESULT_PATH,))


def _body_result_paths(body_id: str, step_ids: list[str] | tuple[str, ...] | None = None) -> tuple[bytes, ...]:
    base = tuple(BODY_CONFIG[body_id].get("result_paths") or (R.RESULT_PATH,))
    if not step_ids:
        return base
    out: list[bytes] = []
    for sid in step_ids:
        for p in _step_result_paths(body_id, sid):
            if p not in out:
                out.append(p)
    return tuple(out) or base


def _norm_cam_path(path: bytes) -> str:
    p = path.decode("utf8", "replace")
    return p if p.startswith("/tmp/jiritsu") else posixpath.normpath("/tmp/jiritsu/" + p)


def _sim_result_path(result_paths: tuple[bytes, ...]) -> str:
    return _norm_cam_path(result_paths[0])


class _BaseSimCamera(ct1_sim.SimDriver):
    """Shared Senser simulator handling optional Jiritsu MOUNT and path-guarded file ops."""

    def __init__(
        self,
        *,
        rules: dict[Any, Any],
        dev_info: bytes,
        files: dict[str, bytes] | None = None,
        fault: str | None = None,
        allow_mount: bool = False,
        start_unmounted: bool | None = None,
        mount_fail_status: int | None = None,
        sim_result_path: str = "/tmp_wbshd/readcheck_result.txt",
    ) -> None:
        super().__init__("senser", rules=rules)
        self.fs: dict[str, bytes] = {"/usr/share/pmbp/DeviceInfo.xml": dev_info}
        self.fs.update(files or {})
        self.loads = 0
        self.how: str | None = None
        self.dead = False
        self.allow_mount = bool(allow_mount)
        self.start_unmounted = self.allow_mount if start_unmounted is None else bool(start_unmounted)
        self.mounted = not self.start_unmounted
        self.mount_calls: list[bytes] = []
        self._mount_fail_status = mount_fail_status
        self._fault = fault
        self._sim_result_path = sim_result_path

    def write(self, data: bytes, ep: int = 0) -> Any:
        if self.dead:
            raise ct1_sim.SimUsbError("the simulated camera no longer answers")
        return super().write(data, ep)

    def _produce_result(self, lib_bytes: bytes) -> tuple[bytes, str]:
        return R.run_helper(lib_bytes)

    def _on_library_loaded(self, lib_bytes: bytes) -> None:
        if self._sim_result_path not in self.fs:
            self.fs[self._sim_result_path], self.how = self._produce_result(lib_bytes)

    def _handle(self, pfunc: int, body: bytes) -> tuple[int, bytes]:
        try:
            name = c.classify_service_packet(pfunc, body, self.rules)
        except c.GuardRefusal as exc:
            self.unexpected.append(("service packet", pfunc, body[:16].hex(), str(exc)))
            return 0xEE, b""
        st = lambda v: struct.pack("<I", v)
        if name == "JIRITSU_MOUNT":
            payload = bytes(body[4:])
            self.mount_calls.append(payload)
            if payload == R.MOUNT_WORK_AREA:
                if self._mount_fail_status is not None:
                    return 0, st(self._mount_fail_status)
                self.mounted = True
                return 0, st(R.ST_OK)
            if payload == R.UNMOUNT_WORK_AREA:
                self.mounted = False
                return 0, st(R.ST_OK)
            return 0, st(0x10000201)
        if name == "SET_FILE_PATH":
            p = body[5:].decode()
            self._path = p if p.startswith("/tmp/jiritsu") else posixpath.normpath("/tmp/jiritsu/" + p)
            return 0, st(R.ST_OK)
        path, self._path = self._path, None
        if path is None:
            return 0, st(0x10000201)
        if not self.mounted:
            return 0, st(R.WORK_AREA_UNMOUNTED)
        if name == "GET_FILE2":
            return (0, st(R.ST_OK) + self.fs[path]) if path in self.fs else (0, st(R.ST_NO_FILE))
        if name == "SET_FILE2":
            if body[4:7] != b"\x00\xff\x00":
                return 0, st(0x10000201)
            if path == R.LIB_PATH.decode() and "/tmp/jbusy" in self.fs:
                return 0, st(R.ST_BUSY)
            if self._fault == "dead":
                self.dead = True
                self.fs[path] = body[7:]
                raise ct1_sim.SimUsbError("the simulated camera died during the write")
            self.fs[path] = body[7:]
            if path != R.LIB_PATH.decode():
                return 0, st(R.ST_OK)
            if self._fault == "load":
                return 0, st(R.ST_LOAD_FAILED)
            self.loads += 1
            self._on_library_loaded(body[7:])
            return 0, st(R.ST_OK)
        if name == "FILE_DELETE2":
            if self._fault == "sticky" or path not in self.fs:
                return 0, st(R.ST_REMOVE_FAILED)
            del self.fs[path]
            return 0, st(R.ST_OK)
        raise AssertionError(name)


def make_sim(
    lib: bytes,
    files: dict[str, bytes] | None = None,
    fault: str | None = None,
    *,
    allow_mount: bool | None = None,
    start_unmounted: bool | None = None,
    result_paths: tuple[bytes, ...] | None = None,
) -> Any:
    with (CURRENT_KIT_DIR / "DeviceInfo.xml").open("rb") as f:
        dev_info = f.read()
    eff_mount = _body_allow_mount(CURRENT_BODY) if allow_mount is None else bool(allow_mount)
    eff_start_unmounted = _body_proactive_mount(CURRENT_BODY) if start_unmounted is None else bool(start_unmounted)
    eff_paths = _step_result_paths(CURRENT_BODY, CURRENT_WHICH) if result_paths is None else tuple(result_paths)

    class SimCamera(_BaseSimCamera):
        def __init__(self) -> None:
            super().__init__(
                rules=R.rules_for(lib, R.LIB_SHA256, allow_mount=eff_mount, result_paths=eff_paths),
                dev_info=dev_info,
                files=files,
                fault=fault,
                allow_mount=eff_mount,
                start_unmounted=eff_start_unmounted,
                sim_result_path=_sim_result_path(eff_paths),
            )

    return SimCamera()


def known_libs() -> dict[str, str]:
    """All toolkit .so SHA-256 hashes (all 3 manifests + superseded studio/upstream hashes + --remove-library)."""
    out: dict[str, str] = dict(EARLIER_LIBS)
    for bid in BODY_CONFIG:
        try:
            _, man = load_body_manifest(bid)
        except OSError:
            continue
        for k, entry in man.get("readonly", {}).items():
            if isinstance(entry, dict) and entry.get("sha256"):
                out[entry["sha256"]] = f"{bid} {k} ({entry['file']})"
        for k, entry in man.get("steps", {}).items():
            if isinstance(entry, dict) and entry.get("sha256"):
                out[entry["sha256"]] = f"{bid} {k} ({entry['file']})"
    out.update(EXTRA_LIBS)
    return out


def use(body_id: str, which: str) -> bytes:
    global CURRENT_BODY, CURRENT_WHICH, CURRENT_KIT_DIR, CURRENT_MANIFEST, CURRENT_EXPECTED, CURRENT_WRITE_STEPS
    kit_dir, manifest = load_body_manifest(body_id)
    expected = load_body_expected(body_id)
    pins, write_steps = step_pins(manifest)
    if which not in pins:
        raise SystemExit(f"{which!r} is not a valid step for {body_id}. Choices: {sorted(pins)}")

    CURRENT_BODY = body_id
    CURRENT_WHICH = which
    CURRENT_KIT_DIR = kit_dir
    CURRENT_MANIFEST = manifest
    CURRENT_EXPECTED = expected
    CURRENT_WRITE_STEPS = write_steps

    name, sha = pins[which]
    lib_path = kit_dir / name
    if not lib_path.is_file():
        raise SystemExit(f"{lib_path} is missing. Nothing was sent.")

    R.LEVEL = step_level(which)
    R.DESIGN = body_id
    R.LIB = lib_path
    R.LIB_SHA256 = sha
    R.KNOWN_LIBS = known_libs()
    R.check_result = check_result
    R.known_answer = known_answer
    R.run_helper = run_helper
    R.make_sim = make_sim
    c.EXPECTED_FIRMWARE = BODY_CONFIG[body_id]["firmware"]
    c.PRIVATE_ROOT = private_root()
    return R.library()


def _find_existing_results(camera: Any, result_paths: tuple[bytes, ...]) -> list[tuple[bytes, bytes]]:
    found: list[tuple[bytes, bytes]] = []
    for rpath in result_paths:
        there, data = R.read(camera, rpath)
        if there:
            found.append((rpath, data))
    return found


def _read_first_result(camera: Any, result_paths: tuple[bytes, ...]) -> tuple[bytes | None, bytes | None]:
    for rpath in result_paths:
        there, data = R.read(camera, rpath)
        if there:
            return rpath, data
    return None, None


def _clear_result_at(
    session: Any,
    camera: Any,
    guard: Any,
    rpath: bytes,
    reason_label: str,
) -> int | None:
    guard.allow_result_delete = True
    R.select(camera, rpath)
    del_status, _ = R.command(camera, R.FILE_DELETE2, b"\x00\xff")
    still_there = R.read(camera, rpath)[0]
    session.say(
        f"Cleared {reason_label} result file ({_norm_cam_path(rpath)}, status {R.text(del_status)}; "
        f"now {'STILL THERE' if still_there else 'gone'})"
    )
    if still_there:
        raise c.StopTest(f"could not clear {_norm_cam_path(rpath)} ({reason_label}); nothing was written.")
    return del_status


def body_run(session: Any, camera: Any, lib: bytes) -> None:
    proactive_mount = _body_proactive_mount(CURRENT_BODY)
    result_paths = _step_result_paths(CURRENT_BODY, CURRENT_WHICH)
    if proactive_mount:
        session.say("Mounting the service work area (Jiritsu MOUNT)")
        R.jiritsu_mount(session, camera, R.MOUNT_WORK_AREA, "mount")
    try:
        out = session.results["ct6"] = {
            "library_bytes": len(lib),
            "library_sha256": R.LIB_SHA256,
            "library_sent": False,
        }
        known_answer(session, camera)
        there, data = R.read(camera, R.LIB_PATH)
        if there and (R._known_label(c.sha256(data)) is not None or c.sha256(data) == R.LIB_SHA256):
            R.remove_leftover(session, camera, out, data)
            there = False
        if there:
            sha = c.sha256(data)
            raise c.StopTest(
                "a libJit.so is already on the service partition (%d bytes, SHA-256 %s). Nothing was written. "
                "It is NOT a known library from this toolkit and is left alone. "
                "If it is an earlier build of ours, pass --remove-library %s."
                % (len(data), sha, sha)
            )

        found_results = _find_existing_results(camera, result_paths)
        if R.REQUIRE_RESULT_SHA:
            if not found_results:
                raise c.StopTest(
                    f"preflight boot-binding check failed: {_norm_cam_path(result_paths[0])} is absent "
                    "(camera was power-cycled, cold-booted, or swapped since preflight). "
                    "Run fresh read-only preflight before apply. Nothing was written."
                )
            for rpath, old in found_results:
                found_sha = c.sha256(old)
                if found_sha != R.REQUIRE_RESULT_SHA:
                    raise c.StopTest(
                        "preflight boot-binding check failed: result on camera RAM disk (%s) does not match "
                        "authorized preflight (%s). Run fresh read-only preflight before apply. Nothing was written."
                        % (found_sha[:16], R.REQUIRE_RESULT_SHA[:16])
                    )
                session.say(
                    f"Boot-binding check passed: {_norm_cam_path(rpath)} holds authorized result ({len(old)} bytes); clearing it."
                )
                out["clear_status"] = _clear_result_at(session, camera, R.GUARDS[-1], rpath, "boot-bound")
        else:
            for rpath, old in found_results:
                if R.CLEAR_SHA and c.sha256(old) == R.CLEAR_SHA:
                    session.say(
                        f"An earlier result at {_norm_cam_path(rpath)} is the one already saved here ({len(old)} bytes). Deleting it."
                    )
                    out["clear_status"] = _clear_result_at(session, camera, R.GUARDS[-1], rpath, "prior saved")
                else:
                    raise c.StopTest(
                        "a result file is already on the RAM disk; the helper would do nothing. Cold boot the camera first, or pass --clear-result "
                        "with the SHA-256 of that result if it is one already saved here. Nothing was written."
                    )

        if R.read(camera, R.BUSY_PATH)[0]:
            raise c.StopTest("/tmp/jbusy exists; the camera would refuse the library. Nothing was written.")
        session.say("Checks passed: no library, no result, not busy")

        R.select(camera, R.LIB_PATH)
        session.say("Sending the library (%d bytes)" % len(lib))
        out["library_sent"] = True
        status = None
        try:
            status, _ = R.command(camera, R.SET_FILE2, b"\x00\xff\x00" + lib)
        except c.GuardRefusal:
            out["library_sent"] = False
            raise
        except Exception as exc:
            out["write_error"] = "%s: %s" % (type(exc).__name__, exc)
            session.say("The write got no answer (%s)" % out["write_error"])
        out["write_status"] = status
        if "write_error" not in out:
            session.say("Write and load: status %s" % R.text(status))

        R.remove(session, camera, out)
        if "write_error" in out:
            raise c.StopTest("the write got no answer; the result is not read")

        used_path, result = _read_first_result(camera, result_paths)
        out["result_found"] = result is not None
        if result is None or used_path is None:
            raise c.StopTest(
                "no result file: the helper did not get as far as creating it (status of the write: %s)"
                % R.text(status)
            )
        out["result_path"] = _norm_cam_path(used_path)
        session.save_bytes("readcheck_result.txt", result)
        facts = out["result"] = check_result(result)
        session.say(
            "Result saved: %d bytes, header %s, effective user id %s, %d sections, %d problem lines, %s"
            % (
                facts["bytes"],
                "ok" if facts["header_ok"] else "NOT as expected",
                facts["euid"],
                len(facts["sections"]),
                facts["problems"],
                "complete" if facts["complete"] else "NOT complete (the last line is missing or wrong)",
            )
        )
    finally:
        if proactive_mount:
            guard = R._active_guard(camera)
            if guard is not None:
                guard.auto_mounted = False
            session.say("Unmounting the service work area (Jiritsu MOUNT, unmount form)")
            R.jiritsu_mount(session, camera, R.UNMOUNT_WORK_AREA, "unmount")


def body_remove_only(session: Any, camera: Any, lib: bytes) -> None:
    proactive_mount = _body_proactive_mount(CURRENT_BODY)
    if proactive_mount:
        session.say("Mounting the service work area (Jiritsu MOUNT)")
        R.jiritsu_mount(session, camera, R.MOUNT_WORK_AREA, "mount")
    try:
        R.body_remove_only(session, camera, lib)
    finally:
        if proactive_mount:
            guard = R._active_guard(camera)
            if guard is not None:
                guard.auto_mounted = False
            session.say("Unmounting the service work area (Jiritsu MOUNT, unmount form)")
            R.jiritsu_mount(session, camera, R.UNMOUNT_WORK_AREA, "unmount")


def selftest(lib: bytes) -> list[str]:
    done: list[str] = []

    def check(cond: bool, what: str) -> None:
        if not cond:
            raise AssertionError("self-test failed: " + what)
        done.append(what)

    allow_mount = _body_allow_mount(CURRENT_BODY)
    proactive_mount = _body_proactive_mount(CURRENT_BODY)
    result_paths = _step_result_paths(CURRENT_BODY, CURRENT_WHICH)
    sim_res_path = _sim_result_path(result_paths)
    sim_kw = {"allow_mount": allow_mount, "result_paths": result_paths}

    w_cmd, d_cmd = "SET_FILE2", "FILE_DELETE2"
    s, sim, stopped = R.simulate(lib, body_run, **sim_kw)
    r = s.results.get("ct6", {})
    check(
        not stopped and not sim.unexpected and R.sent(s).count(w_cmd) == 1 and R.sent(s).count(d_cmd) == 1,
        "normal run: one write, one delete, nothing off the list",
    )
    if proactive_mount:
        check(
            R.sent(s)[0] == "JIRITSU_MOUNT"
            and R.sent(s)[-1] == "JIRITSU_MOUNT"
            and R.sent(s).index(d_cmd) < R.sent(s).index("GET_FILE2", R.sent(s).index(d_cmd))
            and sim.mount_calls == [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA],
            "normal run: Jiritsu work area mounted first, delete precedes result read, unmounted last",
        )
    else:
        check(
            R.sent(s).index(d_cmd) < len(R.sent(s)) - 2 and R.sent(s)[-1] == "GET_FILE2" and sim.mount_calls == [],
            "normal run: the delete comes before the result is read",
        )
    check(
        R.LIB_PATH.decode() not in sim.fs and sim.loads == 1,
        "normal run: the library was loaded once and is gone afterwards",
    )
    f = r.get("result", {}).get("s3", {})
    if CURRENT_WHICH in CURRENT_WRITE_STEPS:
        check(bool(f.get("ok")) and bool(r["result"]["header_ok"]), "normal run: the step's result is read as DONE")
    else:
        check(not f.get("ready"), "canned transport result has no measured sites and cannot certify READY")

    s, sim, stopped = R.simulate(lib, body_run, files={R.LIB_PATH.decode(): b"someone else's"}, **sim_kw)
    check(stopped and w_cmd not in R.sent(s) and d_cmd not in R.sent(s), "foreign libJit.so: stops, nothing written or deleted")
    s, sim, stopped = R.simulate(lib, body_run, files={R.LIB_PATH.decode(): lib}, **sim_kw)
    check(
        not stopped
        and R.sent(s).count(d_cmd) == 2
        and R.sent(s).count(w_cmd) == 1
        and bool(s.results.get("ct6", {}).get("leftover_removed", {}).get("gone"))
        and R.LIB_PATH.decode() not in sim.fs,
        "leftover known libJit.so: auto-deleted first, then normal run completes",
    )
    s, sim, stopped = R.simulate(lib, body_run, files={R.LIB_PATH.decode(): lib}, fault="sticky", **sim_kw)
    check(
        bool(stopped) and w_cmd not in R.sent(s),
        "leftover known libJit.so when delete fails: stops before writing anything",
    )
    s, sim, stopped = R.simulate(lib, body_remove_only, files={R.LIB_PATH.decode(): lib}, **sim_kw)
    check(not stopped and w_cmd not in R.sent(s) and R.LIB_PATH.decode() not in sim.fs, "--remove-only: removes known leftover without writing")
    s, sim, stopped = R.simulate(lib, body_remove_only, **sim_kw)
    check(not stopped and w_cmd not in R.sent(s) and d_cmd not in R.sent(s), "--remove-only: nothing present sends neither write nor delete")

    foreign_bytes = b"earlier local test build bytes"
    foreign_sha = hashlib.sha256(foreign_bytes).hexdigest()
    EXTRA_LIBS[foreign_sha] = "--remove-library simulation"
    saved_known = R.KNOWN_LIBS
    R.KNOWN_LIBS = known_libs()
    try:
        s, sim, stopped = R.simulate(lib, body_remove_only, files={R.LIB_PATH.decode(): foreign_bytes}, **sim_kw)
        check(
            not stopped
            and w_cmd not in R.sent(s)
            and bool(s.results.get("ct6", {}).get("leftover_removed", {}).get("gone"))
            and R.LIB_PATH.decode() not in sim.fs,
            "--remove-library: removes explicitly listed library cleanly",
        )
    finally:
        EXTRA_LIBS.pop(foreign_sha, None)
        R.KNOWN_LIBS = saved_known
    s, sim, stopped = R.simulate(lib, body_run, files={sim_res_path: b"old"}, **sim_kw)
    check(stopped and w_cmd not in R.sent(s), "existing result on RAM disk: stops, nothing written")
    s, sim, stopped = R.simulate(lib, body_run, files={"/tmp/jbusy": b""}, **sim_kw)
    check(stopped and w_cmd not in R.sent(s), "/tmp/jbusy present: stops, nothing written")
    s, sim, stopped = R.simulate(lib, body_run, files={"/usr/share/pmbp/DeviceInfo.xml": b"<other camera/>"}, **sim_kw)
    if proactive_mount:
        check(
            bool(stopped)
            and R.sent(s) == ["JIRITSU_MOUNT", "SET_FILE_PATH", "GET_FILE2", "JIRITSU_MOUNT"]
            and sim.mount_calls == [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA],
            "wrong DeviceInfo.xml: stops after known-answer read and unmounts work area",
        )
    else:
        check(stopped and len(R.sent(s)) == 2, "wrong DeviceInfo.xml: stops after known-answer read")
    if allow_mount and not proactive_mount:
        import contextlib as _ctx_fb
        import io as _io_fb

        c.use_pmca()
        sess_fb = c.Session("selftest_lazy_mount_fallback", write=False, test="CT6")
        sim_fb = make_sim(lib, allow_mount=True, start_unmounted=True, result_paths=result_paths)
        stopped_fb = None
        with _ctx_fb.redirect_stdout(_io_fb.StringIO()):
            try:
                R.service_session(
                    sess_fb,
                    sim_fb,
                    lambda cam: body_run(sess_fb, cam, lib),
                    lib,
                    allow_mount=True,
                    result_paths=result_paths,
                )
            except c.StopTest as exc:
                stopped_fb = str(exc)
        check(
            not stopped_fb
            and not sim_fb.unexpected
            and sim_fb.mount_calls == [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA]
            and not sim_fb.mounted
            and any(e.get("kind") == "auto_mount_on_0x10000004" for e in sess_fb.events)
            and R.LIB_PATH.decode() not in sim_fb.fs
            and sim_fb.loads == 1,
            "lazy fallback mount: 0x10000004 auto-mounts work area, completes, and unmounts in finally",
        )
    s, sim, stopped = R.simulate(lib, body_run, fault="load", **sim_kw)
    check(stopped and R.sent(s).count(d_cmd) == 1 and R.LIB_PATH.decode() not in sim.fs, "load failure: library still deleted")

    saved_req, saved_clr = R.REQUIRE_RESULT_SHA, R.CLEAR_SHA
    try:
        req_bytes = b"authorized preflight result"
        req_sha = hashlib.sha256(req_bytes).hexdigest()
        R.REQUIRE_RESULT_SHA = req_sha
        R.CLEAR_SHA = req_sha

        s, sim, stopped = R.simulate(lib, body_run, **sim_kw)
        check(bool(stopped) and w_cmd not in R.sent(s), "--require-result: missing result on RAM disk stops before writing")

        s, sim, stopped = R.simulate(lib, body_run, files={sim_res_path: b"wrong boot result"}, **sim_kw)
        check(bool(stopped) and w_cmd not in R.sent(s), "--require-result: mismatched result on RAM disk stops before writing")

        s, sim, stopped = R.simulate(lib, body_run, files={sim_res_path: req_bytes}, **sim_kw)
        check(
            not stopped and R.sent(s).count(d_cmd) == 2 and R.sent(s).count(w_cmd) == 1,
            "--require-result: matching RAM-disk result clears and completes",
        )
    finally:
        R.REQUIRE_RESULT_SHA = saved_req
        R.CLEAR_SHA = saved_clr

    refused = R.refusals(lib)
    check(len(refused) == 15, "guard refuses all 15 forbidden packet classes")

    # Verify single-step Guard still refuses a second file write in one session
    s_dup, _sim_dup, stopped_dup = R.simulate(
        lib,
        lambda _sess, cam, _lib: (
            R.select(cam, R.LIB_PATH),
            R.command(cam, R.SET_FILE2, b"\x00\xff\x00" + lib),
            R.select(cam, R.LIB_PATH),
            R.command(cam, R.SET_FILE2, b"\x00\xff\x00" + lib),
        ),
        **sim_kw,
    )
    check(
        bool(stopped_dup) and "second file write" in stopped_dup and R.sent(s_dup).count(w_cmd) == 1,
        "single-step Guard refuses a second write in one session",
    )

    # Verify MultiStepGuard batch execution & per-step re-arming
    batch_steps = ["check", CURRENT_WHICH] if CURRENT_WHICH != "check" else ["check", "dump"]
    pins, _ = step_pins(CURRENT_MANIFEST)
    batch_libs = {sid: (CURRENT_KIT_DIR / pins[sid][0]).read_bytes() for sid in batch_steps}
    sim_multi = make_sim_multi(
        batch_libs,
        body_id=CURRENT_BODY,
        files={sim_res_path: f"{BODY_CONFIG[CURRENT_BODY]['reader']} prior run\n".encode("utf8")},
    )
    seen_callbacks: list[str] = []
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        batch_res = run_batch_single_session(
            CURRENT_BODY,
            batch_steps,
            BODY_CONFIG[CURRENT_BODY]["firmware"],
            writes_memory=True,
            express=True,
            on_step_result=lambda _idx, _tot, sid, _facts, _out: seen_callbacks.append(sid) is None,
            sim_driver=sim_multi,
            settle_seconds=0.0,
        )
    check(
        batch_res["ok"]
        and seen_callbacks == batch_steps
        and sim_multi.loads == len(batch_steps)
        and not sim_multi.unexpected
        and R.LIB_PATH.decode() not in sim_multi.fs,
        "MultiStepGuard batch: clears valid toolkit result, executes all steps sequentially in 1 session",
    )

    # MultiStepGuard must reject writing step B's library while armed for step A
    step_a, step_b = batch_steps[0], batch_steps[1]
    lib_a, lib_b = batch_libs[step_a], batch_libs[step_b]
    if lib_a != lib_b:
        c.use_pmca()
        sess_mm = c.Session("selftest_multiguard_mismatch", write=False, test="CT6")
        sim_mm = make_sim_multi(batch_libs, body_id=CURRENT_BODY)
        mm_stopped = None
        try:
            def _bad_write(cam: Any, guard: MultiStepGuard) -> None:
                guard.arm_step(lib_a, c.sha256(lib_a))
                R.select(cam, R.LIB_PATH)
                R.command(cam, R.SET_FILE2, b"\x00\xff\x00" + lib_b)

            with contextlib.redirect_stdout(io.StringIO()):
                R.service_session_multi(sess_mm, sim_mm, _bad_write)
        except c.StopTest as exc:
            mm_stopped = str(exc)
        check(
            bool(mm_stopped) and sim_mm.loads == 0,
            "MultiStepGuard refuses writing unpinned/other-step library while armed for step A",
        )
    return done


def make_sim_multi(
    libs_by_step: dict[str, bytes],
    *,
    body_id: str = "zve1_202",
    files: dict[str, bytes] | None = None,
    fault: str | None = None,
    result_fn: Any = None,
    sim_result_path: str | None = None,
    start_unmounted: bool | None = None,
    mount_fail_status: int | None = None,
) -> Any:
    """Create a SimDriver that accepts any step library in libs_by_step for multi-step batch testing."""
    kit_dir, man = load_body_manifest(body_id)
    expected = load_body_expected(body_id)
    cfg = BODY_CONFIG[body_id]
    _, write_steps = step_pins(man)
    dev_info = (kit_dir / "DeviceInfo.xml").read_bytes()
    sha_to_step = {c.sha256(blob): sid for sid, blob in libs_by_step.items()}
    allowed_blobs = set(libs_by_step.values())
    allow_mount = _body_allow_mount(body_id)
    eff_start_unmounted = _body_proactive_mount(body_id) if start_unmounted is None else bool(start_unmounted)
    result_paths = _body_result_paths(body_id, list(libs_by_step.keys()))
    eff_sim_res = sim_result_path or _sim_result_path(result_paths)

    multi_rules = {
        **R.base_rules(allow_mount=allow_mount, result_paths=result_paths),
        (c.PFUNC_ADJUST, 0x1001, R.SET_FILE2): (
            "SET_FILE2",
            lambda p: p[:3] == b"\x00\xff\x00" and p[3:] in allowed_blobs,
        ),
    }

    def _default_result(lib_bytes: bytes) -> tuple[bytes, str]:
        if result_fn is not None:
            return result_fn(lib_bytes)
        sid = sha_to_step.get(c.sha256(lib_bytes), "check")
        wc = _wildcard_banner(body_id, sid)
        if wc is not None:
            return wc, "canned"
        if sid == "A18":
            return b"shutter_angle_zv_202 level=A18\nERR: A18 simulated transport only\n", "canned"
        if sid == "E18":
            return b"cineei_zv_202 level=E18\nERR: simulated transport only\n", "canned"
        if sid == "A19":
            return b"shutter_angle_zv_202 level=A19\nOK: A19 Shutter Angle applied (180 deg active)\n", "canned"
        if sid == "A20":
            return b"shutter_angle_zv_202 level=A20\nOK: A20 Shutter Angle putback complete (100% stock)\n", "canned"
        if sid == "E19":
            return b"cineei_zv_202 level=E19\nAPPLY_OK\n", "canned"
        if sid == "E20":
            return b"cineei_zv_202 level=E20\nPUTBACK_OK\n", "canned"
        if sid in write_steps:
            lvl = sid[1:]
            text = (
                f"readcheck 1 level {lvl}\n"
                "euid 0\n"
                f"== level {lvl}\n"
                "DONE: every site holds the target bytes (canned)\n"
                "== done, bytes written before this line: 0\n"
            )
            return text.encode("utf8"), "canned"
        text = (
            f"{cfg['reader']} {expected['label']} {sid} for {cfg['header_model']} {cfg['firmware']}; read-only\n"
            "== file /proc/version\n"
            "Linux (simulated)\n\n"
            "== end 18 bytes\n"
            "== summary\n"
            "VERDICT NOT READY (simulated transport only)\n"
            "== done\n"
        )
        return text.encode("utf8"), "canned"

    class SimMulti(_BaseSimCamera):
        def __init__(self) -> None:
            super().__init__(
                rules=multi_rules,
                dev_info=dev_info,
                files=files,
                fault=fault,
                allow_mount=allow_mount,
                start_unmounted=eff_start_unmounted,
                mount_fail_status=mount_fail_status,
                sim_result_path=eff_sim_res,
            )
            self.loaded_steps: list[str] = []

        def _produce_result(self, lib_bytes: bytes) -> tuple[bytes, str]:
            return _default_result(lib_bytes)

        def _on_library_loaded(self, lib_bytes: bytes) -> None:
            sid = sha_to_step.get(c.sha256(lib_bytes), "?")
            self.loaded_steps.append(sid)
            if sim_result_path is None:
                self._sim_result_path = _sim_result_path(_step_result_paths(body_id, sid))
            super()._on_library_loaded(lib_bytes)

    return SimMulti()


def _check_batch_guard_refusals(
    lib: bytes,
    sha: str,
    *,
    allow_mount: bool = False,
    result_paths: tuple[bytes, ...] = (R.RESULT_PATH,),
) -> None:
    """Verify MultiStepGuard rules refuse all 15 forbidden packet classes (plus forbidden mount/format when enabled)."""
    saved_sha = R.LIB_SHA256
    R.LIB_SHA256 = sha
    try:
        R.refusals(lib)
        if allow_mount:
            mount_rules = R.rules_for(lib, sha, allow_mount=True, result_paths=result_paths)
            for label, cat, code, payload in (
                ("memory-card mount", 0x1001, R.JIRITSU_MOUNT, b"\x01\x00"),
                ("mount invalid payload", 0x1001, R.JIRITSU_MOUNT, b"\x00\x02"),
                ("mount empty payload", 0x1001, R.JIRITSU_MOUNT, b""),
                ("service partition format", 0x1001, 0x4003, b"\x00"),
            ):
                try:
                    c.classify_service_packet(c.PFUNC_ADJUST, struct.pack("<HH", cat, code) + payload, mount_rules)
                except c.GuardRefusal:
                    continue
                raise AssertionError(f"the guard would allow: {label}")
    finally:
        R.LIB_SHA256 = saved_sha


def run_batch_single_session(
    body_id: str,
    step_ids: list[str],
    firmware: str,
    *,
    writes_memory: bool = True,
    express: bool = True,
    expect_serial_sha256: str | None = None,
    expect_msc_usb_id: str | None = None,
    remove_libraries: list[str] | None = None,
    on_step_start: Any = None,
    on_step_result: Any = None,
    cancel_check: Any = None,
    sim_driver: Any = None,
    connect_fn: Any = None,
    settle_seconds: float = 0.5,
    session_root: Path | None = None,
) -> dict[str, Any]:
    """Execute one or more pinned steps sequentially inside a single MSC->Service Mode USB session."""
    if not step_ids:
        raise ValueError("step_ids must not be empty")
    if body_id not in BODY_CONFIG:
        raise ValueError(f"Unsupported body_id: {body_id!r}")

    cfg = BODY_CONFIG[body_id]
    if firmware != cfg["firmware"]:
        raise SystemExit(
            f"A live run needs --firmware-shown {cfg['firmware']} "
            "(the version shown on the camera's menu). Nothing was sent."
        )

    kit_dir, manifest = load_body_manifest(body_id)
    expected = load_body_expected(body_id)
    pins, write_steps = step_pins(manifest)

    loaded_steps: dict[str, tuple[bytes, str, str]] = {}
    for sid in step_ids:
        if sid not in pins:
            raise ValueError(f"{sid!r} is not a valid step for {body_id}. Choices: {sorted(pins)}")
        if sid in write_steps and not writes_memory:
            raise SystemExit(
                f"{sid} is a write step ({write_steps[sid][2]}). "
                "It needs --writes-memory as well. Nothing was sent."
            )
        fname, want_sha = pins[sid]
        lib_path = kit_dir / fname
        if not lib_path.is_file():
            raise SystemExit(f"{lib_path} is missing. Nothing was sent.")
        lib_bytes = lib_path.read_bytes()
        if c.sha256(lib_bytes) != want_sha or not 0 < len(lib_bytes) <= R.LIB_MAX:
            raise SystemExit(
                f"{lib_path.name} is not the pinned build (SHA-256 {c.sha256(lib_bytes)}, {len(lib_bytes)} bytes). Nothing was sent."
            )
        summary = write_steps[sid][2] if sid in write_steps else str(manifest.get("readonly", {}).get(sid, {}).get("summary") or sid)
        loaded_steps[sid] = (lib_bytes, want_sha, summary)

    for extra in (remove_libraries or []):
        hx = extra.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", hx):
            raise SystemExit(f"Invalid --remove-library SHA-256: {extra!r} (expected 64 hex chars). Nothing was sent.")
        EXTRA_LIBS[hx] = "--remove-library argument"

    allow_mount = _body_allow_mount(body_id)
    proactive_mount = _body_proactive_mount(body_id)
    result_paths = _body_result_paths(body_id, step_ids)

    # Guard refusal check for every distinct pinned library before touching USB
    checked_shas: set[str] = set()
    for lib_bytes, want_sha, _summary in loaded_steps.values():
        if want_sha not in checked_shas:
            _check_batch_guard_refusals(
                lib_bytes,
                want_sha,
                allow_mount=allow_mount,
                result_paths=result_paths,
            )
            checked_shas.add(want_sha)

    saved_known = R.KNOWN_LIBS
    saved_expected_fw = c.EXPECTED_FIRMWARE
    saved_private = c.PRIVATE_ROOT
    R.KNOWN_LIBS = known_libs()
    c.EXPECTED_FIRMWARE = cfg["firmware"]
    eff_private = session_root if session_root is not None else private_root()
    c.PRIVATE_ROOT = eff_private

    step_results: list[dict[str, Any]] = []
    completed_steps: list[str] = []
    stopped_reason: str | None = None
    cancelled = False
    cancelled_step_index: int | None = None
    cancelled_step_id: str | None = None
    any_left_behind = False
    aborted_by_callback = False

    if sim_driver is not None:
        c.use_pmca()

    stage_name = f"{cfg['prefix']}_{step_ids[0]}" if len(step_ids) == 1 else f"{cfg['prefix']}_express_batch"
    write_session = sim_driver is None or session_root is not None
    ct6_session_name: str | None = None

    try:
        with c.Session(stage_name, write=write_session, test="CT6", root=eff_private) as session:
            if session.dir is not None:
                ct6_session_name = session.dir.name
            session.results.update(
                body_id=body_id,
                firmware_shown_on_camera=firmware,
                model=cfg["model"],
                which=step_ids[0] if len(step_ids) == 1 else "batch",
                steps_planned=list(step_ids),
                express=bool(express),
                library_sha256=loaded_steps[step_ids[0]][1],
                pc={"platform": platform.platform(), "python": sys.version.split()[0]},
            )
            batch_out: dict[str, Any] = {
                "express": bool(express),
                "steps": [],
                "library_sent": False,
                "library_on_camera_after": None,
            }
            session.results["ct6"] = batch_out

            if sim_driver is not None:
                inner = sim_driver
            else:
                import ct1_stage2_service as service

                inner = (connect_fn or service.connect)(session)
                verify_connected_camera_identity(
                    session.results,
                    expect_serial_sha256=expect_serial_sha256,
                    expect_msc_usb_id=expect_msc_usb_id,
                )

            def _run_batch(camera: Any, guard: MultiStepGuard) -> None:
                nonlocal any_left_behind, aborted_by_callback, cancelled, cancelled_step_index, cancelled_step_id
                if proactive_mount:
                    session.say("Mounting the service work area (Jiritsu MOUNT)")
                    R.jiritsu_mount(session, camera, R.MOUNT_WORK_AREA, "mount")
                try:
                    known_answer_for(session, camera, kit_dir, manifest, cfg)

                    there, data = R.read(camera, R.LIB_PATH)
                    if there and (R._known_label(c.sha256(data)) is not None or c.sha256(data) in checked_shas):
                        R.remove_leftover(session, camera, batch_out, data)
                        there = False
                    if there:
                        sha = c.sha256(data)
                        raise c.StopTest(
                            "a libJit.so is already on the service partition (%d bytes, SHA-256 %s). Nothing was written. "
                            "It is NOT a known library from this toolkit and is left alone. "
                            "If it is an earlier build of ours, pass --remove-library %s."
                            % (len(data), sha, sha)
                        )

                    for rpath, old in _find_existing_results(camera, result_paths):
                        if express and has_valid_toolkit_result_header(old, body_id):
                            session.say(
                                f"Found prior toolkit result at {_norm_cam_path(rpath)} "
                                f"({len(old)} bytes, sha256 {c.sha256(old)[:16]}...); clearing it."
                            )
                            _clear_result_at(session, camera, guard, rpath, "prior express")
                        else:
                            raise c.StopTest(
                                "a result file is already on the RAM disk with an unrecognized header; "
                                "cold boot the camera first. Nothing was written."
                            )

                    total = len(step_ids)
                    for idx, step_id in enumerate(step_ids, 1):
                        if cancel_check is not None and cancel_check():
                            cancelled = True
                            cancelled_step_index = idx
                            cancelled_step_id = step_id
                            raise c.StopTest(f"Cancelled safely before step {idx} ({step_id}).")

                        if R.read(camera, R.BUSY_PATH)[0]:
                            raise c.StopTest("/tmp/jbusy exists; the camera would refuse the library. Nothing was written.")

                        lib_bytes, sha, summary = loaded_steps[step_id]
                        if on_step_start is not None:
                            on_step_start(idx, total, step_id, summary)

                        step_out: dict[str, Any] = {
                            "step_id": step_id,
                            "step_index": idx,
                            "library_bytes": len(lib_bytes),
                            "library_sha256": sha,
                            "library_sent": False,
                        }
                        batch_out["steps"].append(step_out)

                        guard.arm_step(lib_bytes, sha)
                        try:
                            R.select(camera, R.LIB_PATH)
                            session.say(f"[{idx}/{total}] Sending {step_id} ({len(lib_bytes)} bytes)")
                            step_out["library_sent"] = True
                            batch_out["library_sent"] = True
                            status = None
                            try:
                                status, _ = R.command(camera, R.SET_FILE2, b"\x00\xff\x00" + lib_bytes)
                            except c.GuardRefusal:
                                step_out["library_sent"] = False
                                raise
                            except Exception as exc:
                                step_out["write_error"] = f"{type(exc).__name__}: {exc}"
                                session.say(f"The write got no answer ({step_out['write_error']})")
                            step_out["write_status"] = status
                            if "write_error" not in step_out:
                                session.say(f"[{idx}/{total}] Write and load: status {R.text(status)}")

                            R.remove(session, camera, step_out)
                            batch_out["library_on_camera_after"] = step_out.get("library_on_camera_after")
                            if step_out.get("library_on_camera_after") is True or (
                                step_out.get("library_on_camera_after") is None and step_out.get("library_sent")
                            ):
                                any_left_behind = True
                        finally:
                            guard.disarm_step()

                        if "write_error" in step_out:
                            raise c.StopTest("the write got no answer; the result is not read")

                        used_path, result = _read_first_result(camera, _step_result_paths(body_id, step_id))
                        step_out["result_found"] = result is not None
                        if result is None or used_path is None:
                            raise c.StopTest(
                                f"no result file after {step_id}: the helper did not create it (status: {R.text(status)})"
                            )
                        step_out["result_path"] = _norm_cam_path(used_path)

                        res_fname = f"{idx:02d}_{step_id}_readcheck_result.txt" if total > 1 else "readcheck_result.txt"
                        session.save_bytes(res_fname, result)
                        if step_id in write_steps:
                            facts = parse_write_result(step_id, summary, result)
                        else:
                            facts = parse_readonly_result(body_id, step_id, result, expected)
                        step_out["result"] = facts
                        batch_out["result"] = facts

                        pages = facts.pop("_pages", {})
                        facts.pop("_cineprobe_data", None)
                        for addr, (pname, blob) in sorted(pages.items()):
                            prefix = f"{idx:02d}_" if total > 1 else ""
                            session.save_bytes(f"{prefix}cp_{pname}_{addr:08x}.bin", blob)

                        step_entry = {
                            "step_id": step_id,
                            "step_index": idx,
                            "facts": facts,
                            "out": step_out,
                            "sha256": facts.get("sha256"),
                        }
                        step_results.append(step_entry)
                        completed_steps.append(step_id)

                        if on_step_result is not None:
                            keep_going = on_step_result(idx, total, step_id, facts, step_out)
                            if keep_going is False:
                                aborted_by_callback = True
                                break

                        if idx < total:
                            for clr_path, _old_blob in _find_existing_results(camera, _step_result_paths(body_id, step_id)):
                                _clear_result_at(session, camera, guard, clr_path, f"step {step_id}")
                finally:
                    if proactive_mount:
                        guard.auto_mounted = False
                        session.say("Unmounting the service work area (Jiritsu MOUNT, unmount form)")
                        R.jiritsu_mount(session, camera, R.UNMOUNT_WORK_AREA, "unmount")

            try:
                R.service_session_multi(
                    session,
                    inner,
                    _run_batch,
                    allow_mount=allow_mount,
                    result_paths=result_paths,
                )
            except c.StopTest as exc:
                stopped_reason = str(exc)
                raise
            finally:
                if settle_seconds > 0:
                    time.sleep(settle_seconds)
                if sim_driver is None:
                    c.print_pnp(session, "after the stop request")
    finally:
        R.KNOWN_LIBS = saved_known
        c.EXPECTED_FIRMWARE = saved_expected_fw
        c.PRIVATE_ROOT = saved_private

    ok = (
        not cancelled
        and stopped_reason is None
        and not aborted_by_callback
        and len(completed_steps) == len(step_ids)
    )
    return {
        "ok": ok,
        "body_id": body_id,
        "steps_planned": list(step_ids),
        "steps_run": completed_steps,
        "step_results": step_results,
        "ct6_session": ct6_session_name,
        "camera_usb_identity": session.results.get("camera_usb_identity") or {},
        "library_on_camera_after": any_left_behind,
        "stopped": stopped_reason,
        "cancelled": cancelled,
        "cancelled_step_index": cancelled_step_index,
        "cancelled_step_id": cancelled_step_id,
        "aborted": aborted_by_callback,
    }


def verify_connected_camera_identity(
    session_results: dict[str, Any],
    *,
    expect_serial_sha256: str | None = None,
    expect_msc_usb_id: str | None = None,
) -> None:
    cam_id = session_results.get("camera_usb_identity") or {}
    if expect_serial_sha256:
        got_serial = cam_id.get("serial_sha256")
        if got_serial and got_serial != expect_serial_sha256:
            raise c.StopTest(
                f"Connected camera USB serial ({got_serial[:12]}...) does not match preflight camera "
                f"({expect_serial_sha256[:12]}...). Run fresh preflight. Nothing was sent."
            )
    if expect_msc_usb_id:
        got_msc = cam_id.get("msc_usb_id")
        if got_msc and got_msc != expect_msc_usb_id:
            raise c.StopTest(
                f"Connected camera USB ID ({got_msc}) does not match preflight camera "
                f"({expect_msc_usb_id}). Run fresh preflight. Nothing was sent."
            )


def report(session: Any, facts: dict[str, Any], which: str) -> None:
    cfg = BODY_CONFIG[CURRENT_BODY]
    f = facts["s3"]
    if which in CURRENT_WRITE_STEPS:
        lines = [
            f"{cfg['model']} {cfg['firmware']} step {which}: {f['what']}",
            f"OUTCOME: {f['outcome']}",
            str(f["outcome_line"]),
            *["  " + ln for ln in f["problem_lines"]],
        ]
    elif which == "cineprobe":
        cp = f.get("cineprobe") or {}
        lines = [
            f"{cfg['model']} {cfg['firmware']} cineprobe, {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f["header"],
            f["verdict"],
            f"identity: {f['identity_same']} same, {f['identity_differs']} differ",
            (
                f"cineprobe: {cp.get('dynsym_matches', 0)} syms, "
                f"{cp.get('ro_strings', 0)} strings, "
                f"{cp.get('xrefs', 0)} xrefs, "
                f"{cp.get('xref_ram_blocks', 0)} ram_blocks, "
                f"{cp.get('rw_nonzero_pages', 0)} rw_pages"
            ),
            *(["problem lines:", *["  " + ln for ln in f["problem_lines"]]] if f["problem_lines"] else ["no problem lines"]),
        ]
    elif which in ("A18", "E18", "Zprobe"):
        lines = [
            f"{cfg['model']} {cfg['firmware']} {which}, {time.strftime('%Y-%m-%d %H:%M:%S')}",
            str(f.get("header") or ""),
            str(f.get("verdict") or ""),
        ]
        if f.get("result_line"):
            lines.append(f"result: {f['result_line']}")
        if f.get("problem_lines"):
            lines.extend(["problem lines:", *["  " + ln for ln in f["problem_lines"]]])
        else:
            lines.append("no problem lines")
    else:
        lines = [
            f"{cfg['model']} {cfg['firmware']} {which}, {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f["header"],
            f["verdict"],
            f"identity: {f['identity_same']} same, {f['identity_differs']} differ",
            f"kernel: {f['kernel_version']}",
            f"command line: {f['kernel_command_line']}",
            *[
                f"  coprocessor {s['name']:<16s} {s['address']} len {s['length']:<4d} {s['state']}"
                + ("" if s["shown"] is None else f"  ({s['shown']})")
                for s in f["coprocessor_sites"]
            ],
            *["  " + ln for ln in f["libmpr_sites"]],
            *["  " + ln for ln in f["avcam_guards"]],
            f"  av-cam.bin sites: {f['avcam_stock']} stock, {f['avcam_target']} target, {f['avcam_other']} other",
            *(["problem lines:", *["  " + ln for ln in f["problem_lines"]]] if f["problem_lines"] else ["no problem lines"]),
        ]
    session.save_bytes(cfg["report_name"], ("\n".join(lines) + "\n").encode("utf8"))
    for ln in lines[:8] + (lines[-6:] if len(lines) > 8 else []):
        session.say(ln)


def last_saved_sha() -> str | None:
    root = private_root()
    if not root.is_dir():
        return None
    for folder in sorted((p for p in root.iterdir() if p.is_dir() and p.name.startswith("CT6_")), reverse=True):
        try:
            with (folder / "manifest.json").open("r", encoding="utf8") as f:
                ct6 = json.load(f)["results"]["ct6"]
        except (OSError, KeyError, TypeError, ValueError):
            continue
        if not isinstance(ct6, dict):
            continue
        res = ct6.get("result")
        if isinstance(res, dict) and res.get("sha256"):
            return str(res["sha256"])
        steps = ct6.get("steps")
        if isinstance(steps, list):
            for step in reversed(steps):
                if isinstance(step, dict):
                    sres = step.get("result")
                    if isinstance(sres, dict) and sres.get("sha256"):
                        return str(sres["sha256"])
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--body", required=True, choices=tuple(BODY_CONFIG))
    ap.add_argument("which", help="check, dump, or a write step id from manifest.json (e.g. V19, H16, B19, I19, P29)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--remove-only", action="store_true")
    ap.add_argument("--clear-result", metavar="SHA256")
    ap.add_argument(
        "--require-result",
        metavar="SHA256",
        help="Require /tmp_wbshd/readcheck_result.txt on the camera to match this SHA-256 (same boot binding) before clearing",
    )
    ap.add_argument("--expect-serial-sha256", metavar="SHA256", help="Optional USB serial SHA-256 binding from preflight")
    ap.add_argument("--expect-msc-usb-id", metavar="VID:PID", help="Optional USB Mass Storage VID:PID binding from preflight")
    ap.add_argument("--firmware-shown")
    ap.add_argument("--writes-memory", action="store_true")
    ap.add_argument("--express", action="store_true", help="Allow clearing prior toolkit result headers and use 0.5s settle")
    ap.add_argument(
        "--remove-library",
        metavar="SHA256",
        action="append",
        default=[],
        help="Also remove an existing /tmp/jiritsu/libJit.so matching this SHA-256 (64 hex chars)",
    )
    args = ap.parse_args(argv)

    if args.require_result:
        req_hx = args.require_result.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", req_hx):
            raise SystemExit(f"Invalid --require-result SHA-256: {args.require_result!r}. Nothing was sent.")
        args.require_result = req_hx
    if args.expect_serial_sha256:
        ser_hx = args.expect_serial_sha256.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", ser_hx):
            raise SystemExit(f"Invalid --expect-serial-sha256: {args.expect_serial_sha256!r}. Nothing was sent.")
        args.expect_serial_sha256 = ser_hx
    if args.expect_msc_usb_id:
        msc_id = args.expect_msc_usb_id.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", msc_id):
            raise SystemExit(f"Invalid --expect-msc-usb-id: {args.expect_msc_usb_id!r}. Nothing was sent.")
        args.expect_msc_usb_id = msc_id

    for extra in args.remove_library:
        hx = extra.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", hx):
            raise SystemExit(f"Invalid --remove-library SHA-256: {extra!r} (expected 64 hex chars). Nothing was sent.")
        EXTRA_LIBS[hx] = "--remove-library argument"

    cfg = BODY_CONFIG[args.body]
    lib = use(args.body, args.which)

    if args.which in CURRENT_WRITE_STEPS and args.go and not (args.dry_run or args.selftest) and not args.writes_memory:
        raise SystemExit(
            f"{args.which} is a write step ({CURRENT_WRITE_STEPS[args.which][2]}). "
            "It needs --writes-memory as well. Use studio_live_apply.py. Nothing was sent."
        )

    if args.dry_run or args.selftest:
        if args.selftest:
            for line in selftest(lib):
                print("PASS  " + line)
            print(f"all checks passed for {args.body} {args.which}; nothing was sent to any device")
        else:
            print(
                "\n".join(
                    R.dry_run_lines(
                        lib,
                        body=body_run,
                        allow_mount=_body_allow_mount(args.body),
                        result_paths=_step_result_paths(args.body, args.which),
                    )
                )
            )
        return 0

    if not args.go or args.firmware_shown != cfg["firmware"]:
        raise SystemExit(
            f"A live run needs --go and --firmware-shown {cfg['firmware']} "
            "(the version shown on the camera's menu). Nothing was sent."
        )

    _check_batch_guard_refusals(
        lib,
        R.LIB_SHA256,
        allow_mount=_body_allow_mount(args.body),
        result_paths=_step_result_paths(args.body, args.which),
    )
    selftest(lib)

    is_express = bool(args.express or args.which[0] in ("Q", "F")) and not args.remove_only and not args.require_result
    if is_express:
        res = run_batch_single_session(
            args.body,
            [args.which],
            args.firmware_shown,
            writes_memory=args.writes_memory,
            express=True,
            expect_serial_sha256=args.expect_serial_sha256,
            expect_msc_usb_id=args.expect_msc_usb_id,
            remove_libraries=args.remove_library,
            settle_seconds=0.5,
        )
        if not res["ok"]:
            raise SystemExit(res.get("stopped") or f"Express step {args.which} failed.")
        return 0

    import ct1_stage2_service as service

    if args.require_result:
        R.REQUIRE_RESULT_SHA = args.require_result
        R.CLEAR_SHA = args.require_result
    else:
        R.REQUIRE_RESULT_SHA = None
        R.CLEAR_SHA = args.clear_result or last_saved_sha()
    body_fn = body_remove_only if args.remove_only else body_run
    stage_name = "remove_only" if args.remove_only else f"{cfg['prefix']}_{args.which}"
    with c.Session(stage_name, test="CT6", root=private_root()) as session:
        session.results.update(
            body_id=args.body,
            firmware_shown_on_camera=args.firmware_shown,
            model=cfg["model"],
            which=args.which,
            library_sha256=R.LIB_SHA256,
            pc={"platform": platform.platform(), "python": sys.version.split()[0]},
        )
        inner = service.connect(session)
        try:
            verify_connected_camera_identity(
                session.results,
                expect_serial_sha256=args.expect_serial_sha256,
                expect_msc_usb_id=args.expect_msc_usb_id,
            )
            R.service_session(
                session,
                inner,
                lambda cam: body_fn(session, cam, lib),
                lib,
                allow_mount=_body_allow_mount(args.body),
                result_paths=_step_result_paths(args.body, args.which),
            )
            facts = session.results.get("ct6", {}).get("result")
            if facts and not args.remove_only:
                pages = facts.pop("_pages", {})
                facts.pop("_cineprobe_data", None)
                for addr, (name, blob) in sorted(pages.items()):
                    session.save_bytes(f"cp_{name}_{addr:08x}.bin", blob)
                report(session, facts, args.which)
        finally:
            time.sleep(3)
            c.print_pnp(session, "after the stop request")
            out = session.results.get("ct6", {})
            if isinstance(out.get("leftover_removed"), dict):
                lr = out["leftover_removed"]
                print(
                    f"Leftover /tmp/jiritsu/libJit.so removed first: {lr.get('name')} "
                    f"({lr.get('sha256', '')[:16]}..., gone={lr.get('gone')})."
                )
            after_map = {
                False: "no (confirmed)",
                True: "YES",
                None: "not sent" if not out.get("library_sent") and not args.remove_only else "UNKNOWN",
            }
            print(
                f"Library sent: {'yes' if out.get('library_sent') else 'no'}. "
                f"On the camera now: {after_map[out.get('library_on_camera_after')]}."
            )
            if args.which in CURRENT_WRITE_STEPS:
                print(cfg["power_switch_note"])
            else:
                print(
                    "Nothing on the camera was changed. Unplug and replug the USB cable before another run; "
                    "a cold boot (battery out) clears the result file."
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())

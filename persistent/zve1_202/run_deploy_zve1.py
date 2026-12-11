#!/usr/bin/env python3
"""Guarded USB service-mode runner for ZV-E1 2.02 persistent open-gate tools.

Modes:
  compat     Read-only firmware/offset/DMM compatibility check (0 writes)
  probe      Read-only offset check + 4s live InfraInput button capture (0 writes)
  ramtest    Run full daemon from /tmp_wbshd tmpfs ONLY (0 flash writes, battery pull reverts)
  status     Read-only persistent install status diagnostic (0 flash writes)
  install    Guarded persistent install (/setting/opengated + exact-1475B in-place startBTCore.sh)
  uninstall  Restore factory-stock 1475B startBTCore.sh in-place and remove /setting/opengated

Uses OpenGate Studio's built-in vendored transport layer (no external kit clone required).
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
CLI_DIR = REPO_ROOT / "cli"
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

import studio_persistent  # noqa: E402

INSTALL_SHA256 = "3855356233936f1f48119c042a3209381f49f2f75edabf206b788d5f98c5ecbe"
UNINSTALL_SHA256 = "7ef164c43762f356863b715a2aab1b55164456a65cabdf04b6dbc9a269e202a8"
STATUS_SHA256 = "7765e8a28397cea18fd7dc1ead3b9a4a2a7a24e60d21640197ae0c6ca4023fe8"
RAMTEST_SHA256 = "74f89f0c966b79d790180e7884356047cfea2ba100ad44400c582603db128698"
PROBE_SHA256 = "a580e0f0ff63b66e076efb99902b6e71587dcd472f0f0f82efe4dfe5ce0d6930"
COMPAT_SHA256 = "9ac4a47209cf9b9537320d0349b5923296777aa92b1826021c48427fb2e191fe"


def main(argv: list[str] | None = None) -> int:
    return studio_persistent.run_cli_wrapper("zve1_202", argv)


if __name__ == "__main__":
    raise SystemExit(main())

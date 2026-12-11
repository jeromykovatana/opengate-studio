#!/usr/bin/env python3
"""Guarded USB service-mode runner for FX3 7.02 persistent open-gate tools.

Modes:
  compat     Read-only firmware/offset compatibility check (0 writes)
  probe      Read-only offset check + 4s live InfraInput button capture (0 writes)
  ramtest    Run full daemon from /tmp_wbshd tmpfs ONLY (0 flash writes, battery pull reverts)
  status     Read-only persistent install status diagnostic (0 flash writes)
  install    Guarded persistent install (/setting/opengated + exact-503B in-place startBTCore.sh)
  uninstall  Restore factory-stock 503B startBTCore.sh in-place and remove /setting/opengated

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

INSTALL_SHA256 = "255b38d8004c244c38acc2ffdc08506ab2bd682c96d70eb01056b7953688f891"
UNINSTALL_SHA256 = "b611b901fa8efaf27603ed4fbfaf0a73bc40339d600027a1ca4a68de9ff47208"
STATUS_SHA256 = "3a8813746cb30d255d512d6c2e7572c54f5499ff2491302d4d86e06f36612968"
RAMTEST_SHA256 = "5eb2e5d2bc4dd90c9245ff1af0323b7878dd2a6433472cc9755602616d5ed9bb"
PROBE_SHA256 = "3c90ac52696b69b5bb13f7a1d667a804ea3da20a4a5d680be2bea20e3fd61523"
COMPAT_SHA256 = "9a379ed67b86013855e5f1851434ede18fe5c1e930cc80d1028a5f7dcf94e861"


def main(argv: list[str] | None = None) -> int:
    return studio_persistent.run_cli_wrapper("fx3_702", argv)


if __name__ == "__main__":
    raise SystemExit(main())

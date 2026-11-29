#!/usr/bin/env python3
"""Zero-DMM sweet-spot 3:2 >4K raster enumeration & alignment scoring (Mechanism M4).

All candidate rasters are verified against:
  - Stock DMM 0x3f1 plane cap: 13,271,040 B (0x00ca8000) @ 10-bit packed 1.25 B/px
  - cpapp tcalc_isp / ispParallel constraints: imager valid >=16 px, YUV >=32 px
  - av-cam INPUT_BUFFER_WIDTH_RESTRICTION: 10-bit 4:2:0 YcCompress=5 >=64 px
  - Dual-core / Imola CTU alignment indicators: W%128, (W/2)%64, (W/2)%128, H%32, W<=4096
"""
from __future__ import annotations

from dataclasses import dataclass

from .dmm_solver import SLOT_03F1_STOCK_BYTES

BASELINE_3840X2560_PX = 3840 * 2560
OBSERVED_4224_SLACK_BYTES = 0x00E40000 - ((4224 * 2816 * 5) // 4)  # 73,728 B headroom observed in 0xe40000


@dataclass(frozen=True)
class RasterCandidate:
    width: int
    height: int
    pixels: int
    aspect_ratio: float
    bytes_10bit_packed: int
    slack_under_stock_03f1: int
    clears_observed_margin: bool
    passes_cpapp_32px: bool
    passes_avcam_64px: bool
    w_mod128: bool
    half_w_mod64: bool
    half_w_mod128: bool
    h_mod32: bool
    under_4096_single_tier: bool
    pixel_gain_vs_3840x2560: float


def evaluate_raster(width: int, height: int) -> RasterCandidate:
    px = width * height
    b10 = (px * 5) // 4
    slack = SLOT_03F1_STOCK_BYTES - b10
    half_w = width // 2
    return RasterCandidate(
        width=width,
        height=height,
        pixels=px,
        aspect_ratio=width / height,
        bytes_10bit_packed=b10,
        slack_under_stock_03f1=slack,
        clears_observed_margin=slack >= OBSERVED_4224_SLACK_BYTES,
        passes_cpapp_32px=(width % 32 == 0 and height % 16 == 0),
        passes_avcam_64px=(width % 64 == 0),
        w_mod128=(width % 128 == 0),
        half_w_mod64=(half_w % 64 == 0),
        half_w_mod128=(half_w % 128 == 0),
        h_mod32=(height % 32 == 0),
        under_4096_single_tier=(width <= 4096),
        pixel_gain_vs_3840x2560=px / BASELINE_3840X2560_PX,
    )


def enumerate_m4_sweet_spots(
    min_width: int = 3904,
    max_width: int = 4224,
    min_height: int = 2560,
    max_height: int = 2816,
    min_ar: float = 1.44,
    max_ar: float = 1.61,
    require_observed_margin: bool = True,
) -> list[RasterCandidate]:
    """Return sorted zero-DMM >4K 3:2 candidates fitting inside stock 0x3f1."""
    out: list[RasterCandidate] = []
    for w in range(min_width, max_width + 1, 64):
        for h in range(min_height, max_height + 1, 16):
            cand = evaluate_raster(w, h)
            if not (min_ar <= cand.aspect_ratio <= max_ar):
                continue
            if cand.pixels <= BASELINE_3840X2560_PX:
                continue
            if cand.slack_under_stock_03f1 < 0:
                continue
            if require_observed_margin and not cand.clears_observed_margin:
                continue
            if not (cand.passes_cpapp_32px and cand.passes_avcam_64px):
                continue
            out.append(cand)
    # Prefer candidates with W%128==0, H%32==0 (or near 3:2), then highest pixel count
    out.sort(
        key=lambda c: (
            not c.w_mod128,
            -c.pixels,
            abs(c.aspect_ratio - 1.5),
        )
    )
    return out

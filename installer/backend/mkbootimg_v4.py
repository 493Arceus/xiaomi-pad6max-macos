#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Minimal Android Boot Image v4 packer compatible with build_yudi_boot_image.py."""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

PAGE = 4096


def pad4k(data: bytes) -> bytes:
    rem = (-len(data)) % PAGE
    return data + (b"\x00" * rem)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--header_version", type=int, default=4)
    ap.add_argument("--kernel", required=True, type=Path)
    ap.add_argument("--ramdisk", required=True, type=Path)
    ap.add_argument("-o", "--output", required=True, type=Path)
    args = ap.parse_args()
    if args.header_version != 4:
        raise SystemExit("mkbootimg_v4.py only supports --header_version 4")

    kernel = args.kernel.read_bytes()
    ramdisk = args.ramdisk.read_bytes()
    hdr = bytearray(PAGE)
    # Exact Android boot v4 header matching Qualcomm SM8475 yudi ABL
    struct.pack_into("<8s4I", hdr, 0, b"ANDROID!", len(kernel), len(ramdisk), 0, 1584)
    struct.pack_into("<I", hdr, 40, 4)      # header_version = 4
    struct.pack_into("<I", hdr, 1580, 4096) # signature_size = 4096
    out = bytes(hdr) + pad4k(kernel) + pad4k(ramdisk) + (b"\x00" * PAGE)
    args.output.write_bytes(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

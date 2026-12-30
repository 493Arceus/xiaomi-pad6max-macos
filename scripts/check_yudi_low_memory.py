#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Audit SM8475 (yudi) low-bank (< 4 GiB) memory recovery safety invariants.

Verifies:
  1. Every non-disabled entry in configs/sm8475_yudi_forbidden.json is covered by
     SM8475_OUTSIDE_KEPT in scripts/patch_yudi_adt.py (so XNU never adopts it).
  2. Audio DMA / SError guard (0xF8000000..0x100000000) is strictly excluded.
  3. Zero C/C++/header driver sources in package/ or drivers/ hardcode any
     page-aligned physical address inside the recovered low-bank HLOS ranges.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import patch_yudi_adt as pa  # noqa: E402

UEFI_MAP_CANDIDATES = (
    ROOT.parent / "uefi-yudi/Platforms/Xiaomi/yudiPkg/Library/MemoryMapLib/MemoryMapLib.c",
)
# Fallback low-bank Conv/BsData entries when running in CI without sibling uefi-yudi checkout
FALLBACK_LOW_FREE = [
    (0x80640000, 0x001C0000),
    (0x8BC00000, 0x13200000),
    (0xA7000000, 0x01000000),
    (0xBB000000, 0x25000000),
    (0xE0B00000, 0x04A00000),
    (0xE5700000, 0x03100000),
    (0xF1400000, 0x06C00000),
    (0xF8000000, 0x07C00000),
]

NOT_BUFFERS = {
    ("package/QcomUcsi.h", 0xDBE70000): "UCSI notification enable bitmask",
}


def load_low_free() -> list[tuple[int, int]]:
    for cand in UEFI_MAP_CANDIDATES:
        if cand.is_file():
            txt = cand.read_text(encoding="utf-8")
            entries = [
                (int(m[1], 16), int(m[2], 16))
                for m in re.finditer(
                    r'\{"[^"]+"\s*,\s*(0x[0-9a-fA-F]+),\s*(0x[0-9a-fA-F]+),\s*AddMem,[^}]*\b(?:Conv|BsData)\b',
                    txt,
                )
                if int(m[1], 16) < (1 << 32)
            ]
            if entries:
                return entries
    return list(FALLBACK_LOW_FREE)


def handed_out_ranges() -> list[tuple[int, int]]:
    free = load_low_free()
    kept = list(pa.SM8475_OUTSIDE_KEPT)
    points = sorted({edge for base, size in free + kept for edge in (base, base + size) if edge <= (1 << 32)})
    out = []
    for lo, hi in zip(points, points[1:]):
        in_free = any(b <= lo and hi <= b + s for b, s in free)
        in_kept = any(b <= lo and hi <= b + s for b, s in kept)
        if in_free and not in_kept:
            out.append((lo, hi))
    return out


def main() -> int:
    ranges = handed_out_ranges()
    if not ranges:
        raise SystemExit("FAIL: no low-bank ranges recovered")

    # 1. Verify every active forbidden entry in sm8475_yudi_forbidden.json is excluded
    forb = json.loads((ROOT / "configs/sm8475_yudi_forbidden.json").read_text(encoding="utf-8"))
    for bucket in ("fixed_no_map", "entry40_extra"):
        for item in forb.get(bucket, []):
            if "mpss_region" in item["name"]:
                continue  # overlay status=disabled on Wi-Fi-only yudi; probed page-by-page by XNU
            b = int(item["base"], 16)
            e = b + int(item["size"], 16)
            for lo, hi in ranges:
                if max(b, lo) < min(e, hi):
                    raise SystemExit(f"FAIL: forbidden {item['name']} ({b:#x}-{e:#x}) overlaps recovered {lo:#x}-{hi:#x}")

    # 2. Verify Audio DMA & SError band 0xF8000000..0x100000000 is strictly excluded
    for lo, hi in ranges:
        if max(0xF8000000, lo) < min(0x100000000, hi):
            raise SystemExit(f"FAIL: 0xF8000000..0x100000000 Audio/SError band overlaps {lo:#x}-{hi:#x}")

    # 3. Verify zero driver sources hardcode a fixed page-aligned address inside recovered ranges
    errors = []
    for sub in ("package", "drivers"):
        for path in sorted((ROOT / sub).rglob("*")):
            if path.suffix not in (".c", ".cpp", ".h", ".hpp"):
                continue
            rel = path.relative_to(ROOT).as_posix()
            if "/tests/" in rel or rel.endswith(("_test.c", "_test.cpp")):
                continue
            text = re.sub(r"//[^\n]*|/\*.*?\*/", lambda m: "\n" * m[0].count("\n"), path.read_text(errors="replace"), flags=re.S)
            for m in re.finditer(r"\b0x([0-9a-fA-F]{8})(?:u|U)?(?:l|L){0,2}\b", text):
                val = int(m[1], 16)
                if val & 0xFFF:
                    continue
                if not any(lo <= val < hi for lo, hi in ranges):
                    continue
                if (rel, val) in NOT_BUFFERS:
                    continue
                ln = text.count("\n", 0, m.start()) + 1
                errors.append(f"{rel}:{ln}: hardcoded address {val:#x} inside recovered low-bank RAM")

    total_mib = sum(hi - lo for lo, hi in ranges) >> 20
    print(
        "PASS: yudi low-bank recovered = "
        + ", ".join(f"{lo:#x}-{hi:#x} ({(hi - lo) >> 20} MiB)" for lo, hi in ranges)
        + f" -> total {total_mib} MiB"
    )
    if errors:
        raise SystemExit("\n".join(errors))
    print("PASS: zero forbidden overlaps and zero hardcoded driver address collisions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

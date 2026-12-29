#!/usr/bin/env python3
"""Local post-processor for open-source GitHub Actions yudi XNU kernels.

1. Injects device-extracted Novatek NT36532 touch firmware (245,760 B) and
   Xiaomi yudi a730_zap.mbn (11,608 B) into their exact-length placeholder slots.
2. Runs pure-Python UniXNU XnuPrelink (emit_prelink.py) locally against the
   user's local decompressed macOS 27.3 (26C5035r) kernelcache.
3. Patches the single ARMv8.3-unsupported MSR (0xd51be228) to NOP (0xd503201f).
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import subprocess
import sys
from pathlib import Path

try:
    import tomllib  # type: ignore
except ModuleNotFoundError:
    try:
        import tomli as tomllib  # type: ignore
    except ModuleNotFoundError:
        tomllib = None  # type: ignore

NVT_MAGIC = b"YUDI_OSS_PLACEHOLDER_NVT_245760!"
NVT_LEN = 245760
NVT_SHA = "ae80f4f83041fb763293acc4cde7f656fcbacc5b566c3fe64f362dd8c8d7aae4"

ZAP_MAGIC = b"YUDI_OSS_PLACEHOLDER_ZAP_011608!"
ZAP_LEN = 11608
ZAP_SHA = "96d42f2177664daed1383a678e7689f12a15e3bbf2e89012c433b93654134e62"

KC_SHA = "d1003b5143ffd88439b4d45b6017f587171cfe6855660bed05370a2ea5db9fe9"


def inject_blob(buf: bytearray, magic: bytes, expected_len: int, fw_path: Path, expected_sha: str | None = None, require_elf: bool = False) -> None:
    fw = fw_path.read_bytes()
    actual_sha = hashlib.sha256(fw).hexdigest()
    if len(fw) != expected_len:
        if require_elf and fw[:4] == b"\x7fELF" and 4096 <= len(fw) < expected_len:
            fw = fw + bytes(expected_len - len(fw))
        else:
            raise SystemExit(
                f"Firmware {fw_path} length mismatch: got {len(fw)} B sha256={actual_sha}, "
                f"expected {expected_len} B"
            )
    if require_elf and fw[:4] != b"\x7fELF":
        raise SystemExit(f"Firmware {fw_path} is not a valid ELF MBN image")
    if expected_sha and actual_sha != expected_sha:
        print(f"Note: {fw_path.name} ROM revision sha256={actual_sha} (differs from ref {expected_sha[:12]}..., length={len(fw)} B valid)")
    first = buf.find(magic)
    if first < 0:
        raise SystemExit(f"Placeholder magic {magic!r} not found in unprelinked kernel")
    if buf.find(magic, first + 1) >= 0:
        raise SystemExit(f"Placeholder magic {magic!r} appears more than once!")
    tail = buf[first + len(magic) : first + expected_len]
    if any(tail):
        raise SystemExit(f"Non-zero bytes inside placeholder slot after {magic!r} at 0x{first:x}")
    buf[first : first + expected_len] = fw
    print(f"Injected {fw_path.name} ({expected_len} B, sha256={actual_sha[:16]}...) at file offset 0x{first:x}")


def inject_vroot_key(buf: bytearray, key_path: Path) -> bytes:
    """Replace the compiled-in 395-byte VROOTKEY trust anchor inside unprelinked XNU."""
    anchor = key_path.read_bytes()
    if (
        len(anchor) != 395
        or anchor[:8] != b"VROOTKEY"
        or not (anchor[8] & 0x80)
        or not (anchor[391] & 1)
        or anchor[392:395] != b"\x01\x00\x01"
    ):
        raise SystemExit(f"Invalid 395-byte VROOTKEY trust anchor: {key_path} ({len(anchor)} B)")
    first = buf.find(b"VROOTKEY")
    if first < 0:
        raise SystemExit("VROOTKEY trust anchor not found in unprelinked kernel")
    if buf.find(b"VROOTKEY", first + 1) >= 0:
        raise SystemExit("VROOTKEY magic appears more than once in unprelinked kernel!")
    if first + 395 > len(buf):
        raise SystemExit("VROOTKEY slot truncated at end of unprelinked kernel")
    old_sha = hashlib.sha256(bytes(buf[first : first + 395])).hexdigest()
    new_sha = hashlib.sha256(anchor).hexdigest()
    buf[first : first + 395] = anchor
    print(f"Injected VROOTKEY anchor at file offset 0x{first:x} (sha256 {old_sha[:12]}... -> {new_sha[:12]}...)")
    return anchor


def patch_msr_nop(path: Path) -> None:
    data = bytearray(path.read_bytes())
    target = struct.pack("<I", 0xD51BE228)
    nop = struct.pack("<I", 0xD503201F)
    hits = []
    pos = 0
    while True:
        idx = data.find(target, pos)
        if idx < 0:
            break
        if idx % 4 == 0:
            hits.append(idx)
            data[idx : idx + 4] = nop
        pos = idx + 4
    if hits:
        path.write_bytes(data)
        print(f"Patched {len(hits)} MSR 0xd51be228 -> NOP at {[hex(h) for h in hits]}")
    else:
        print("No MSR 0xd51be228 hits found (0 patched)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--unprelinked", required=True, type=Path, help="Downloaded mach.development.bcm2837.unstripped.noctf")
    ap.add_argument("--unixnu-dir", required=True, type=Path, help="Local UniXNU checkout containing kits/XnuPrelink & profiles/")
    ap.add_argument("--kernelcache", required=True, type=Path, help="Local decompressed 26C5035r kernelcache")
    ap.add_argument("--nvt-fw", required=True, type=Path, help="Local novatek_nt36532_m80_fw_csot.bin")
    ap.add_argument("--zap-fw", required=True, type=Path, help="Local a730_zap.mbn")
    ap.add_argument("--vroot-key", type=Path, default=None, help="Optional 395-byte VROOTKEY trust anchor to embed")
    ap.add_argument("--output", required=True, type=Path, help="Output prelinked kernel.macho")
    ap.add_argument("--page-size", type=int, default=4096, choices=(4096, 16384), help="Target kernel page size (4096 or 16384)")
    args = ap.parse_args()

    kc_sha = hashlib.sha256(args.kernelcache.read_bytes()).hexdigest()
    if kc_sha != KC_SHA:
        raise SystemExit(f"kernelcache sha256 mismatch: {kc_sha} != {KC_SHA}")

    buf = bytearray(args.unprelinked.read_bytes())
    inject_blob(buf, NVT_MAGIC, NVT_LEN, args.nvt_fw, NVT_SHA, require_elf=False)
    inject_blob(buf, ZAP_MAGIC, ZAP_LEN, args.zap_fw, ZAP_SHA, require_elf=True)
    expected_vroot_anchor: bytes | None = None
    if args.vroot_key is not None:
        expected_vroot_anchor = inject_vroot_key(buf, args.vroot_key)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    patched_native = args.output.with_suffix(".native.macho")
    patched_native.write_bytes(buf)

    profile_path = args.unixnu_dir / "profiles/os/macos-27.3-26C5035r/profile.toml"
    if tomllib is None:
        raise SystemExit("Python 3.11+ (tomllib) or tomli is required to parse profile.toml")
    profile = tomllib.loads(profile_path.read_text())
    prelink = profile["kernel"]["prelink"]

    cmd = [
        sys.executable,
        str(args.unixnu_dir / prelink["tool"]),
        "--kernel",
        str(patched_native),
        "--prelinked",
        str(args.kernelcache),
        "--slide",
        str(prelink.get("slide", "0x0")),
        "--page-size",
        str(args.page_size),
        "--output",
        str(args.output),
    ]
    roots = list(prelink["roots"])
    for extra_root in (
        "com.apple.driver.usb.networking",
        "com.apple.driver.AppleUSBDeviceNCM",
        "com.apple.driver.usb.cdc",
        "com.apple.driver.usb.cdc.ncm",
        "com.apple.driver.usb.cdc.ecm",
        "com.apple.driver.usb.ethernet.asix",
        "com.apple.driver.usb.realtek8153patcher",
    ):
        if extra_root not in roots:
            roots.append(extra_root)
    for root in roots:
        cmd += ["--root", root]
    esi = prelink.get("early_security_init")
    if esi:
        if isinstance(esi, str):
            cmd += ["--early-security-init", esi]
        else:
            for item in esi:
                cmd += ["--early-security-init", item]

    print("Running XnuPrelink:", " ".join(cmd[:8]), f"... ({len(prelink['roots'])} roots)")
    subprocess.run(cmd, check=True)
    patch_msr_nop(args.output)
    out_bytes = args.output.read_bytes()
    if expected_vroot_anchor is not None:
        cnt = out_bytes.count(expected_vroot_anchor)
        if cnt != 1:
            raise SystemExit(
                f"Post-prelink VROOTKEY verification failed: expected 1 embedded anchor in {args.output}, found {cnt}"
            )
        print(f"Verified embedded VROOTKEY anchor in prelinked {args.output.name} (sha256={hashlib.sha256(expected_vroot_anchor).hexdigest()[:16]}...)")
    sha = hashlib.sha256(out_bytes).hexdigest()
    print(f"DONE: {args.output} ({args.output.stat().st_size} bytes, sha256={sha})")


if __name__ == "__main__":
    main()

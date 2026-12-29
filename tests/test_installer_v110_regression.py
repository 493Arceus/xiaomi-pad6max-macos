#!/usr/bin/env python3
"""Regression tests for one-click installer bootloop root causes & v1.1.0 prebuilt invariants.

Covers:
  1. SHNGROOT v2 128-byte entry manifest packing & strict NativeUfs-parity verification
     (explicitly rejecting the legacy broken 80-byte layout).
  2. VROOTKEY trust-anchor injection into unprelinked XNU + end-to-end RSA-3072 VROOTB01
     binding verification (both fresh run_install and lossless run_update key preservation).
  3. 16K Mach-O AMFI codesign page-size enforcement (rejecting 4K-signed Mach-Os).
  4. v1.1.0 boot-args invariants (<= 1023 B DarwinBoot limit, gpu-turnip=1, zero AMFI bypass).
  5. Pre-flash Android boot v4 + PONGFAT1 CRC32 verification gate.
"""
from __future__ import annotations

import hashlib
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "installer/backend"))
sys.path.insert(0, str(REPO / "scripts"))

import local_prelink_yudi as prelink_mod  # noqa: E402
import yudi_assemble as ya  # noqa: E402


def _make_rsa3072_keypair(td: Path) -> tuple[Path, Path, Path]:
    priv = td / "owner.pem"
    pub = td / "owner-pub.pem"
    subprocess.run(
        ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", str(priv)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        ["openssl", "pkey", "-in", str(priv), "-pubout", "-out", str(pub)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    mod_line = subprocess.check_output(
        ["openssl", "rsa", "-pubin", "-in", str(pub), "-modulus", "-noout"], text=True
    )
    modulus = bytes.fromhex(mod_line.strip().split("=", 1)[1])
    anchor = b"VROOTKEY" + modulus + b"\x01\x00\x01"
    key_bin = td / "trusted-key.bin"
    key_bin.write_bytes(anchor)
    return priv, pub, key_bin


def _build_signed_vrootb01(td: Path, priv: Path, key_bin: Path) -> Path:
    anchor = key_bin.read_bytes()
    key_sha = hashlib.sha256(anchor).digest()
    items = []
    for idx, (vol_uuid, img_bytes) in enumerate([
        ("84581E99-85BE-4957-AC53-2947E887B3E4", 14493417472),
        ("6678E466-2F88-4C56-9408-DC7361BAA0BA", 2917138432),
        ("F2AEA010-C8EB-4AF8-92A9-4B90781CD668", 54525952),
    ]):
        import uuid
        blocks = (img_bytes + 4095) // 4096
        hdr = struct.pack(
            "<8s4I2Q16s32s32s32sQ",
            b"VROOT01\x00", 1, 160, 4096, 0,
            img_bytes, blocks, uuid.UUID(vol_uuid).bytes,
            bytes([idx + 1] * 32), bytes([idx + 9] * 32), key_sha, 1,
        )
        hp = td / f"h{idx}.bin"
        sp = td / f"s{idx}.bin"
        hp.write_bytes(hdr)
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(priv), "-out", str(sp), str(hp)],
            check=True,
        )
        items.append(hdr + sp.read_bytes())
    hdr_bytes = 32 + 16 * len(items)
    cursor = hdr_bytes
    bundle = bytearray(struct.pack("<8sQQQ", b"VROOTB01", 1, len(items), hdr_bytes + sum(len(x) for x in items)))
    for it in items:
        bundle.extend(struct.pack("<QQ", cursor, len(it)))
        cursor += len(it)
    for it in items:
        bundle.extend(it)
    out = td / "root-policies.bin"
    out.write_bytes(bytes(bundle))
    return out


class TestInstallerV110Regression(unittest.TestCase):
    def test_shngroot_v2_exact_128_byte_layout_and_rejects_broken_80_byte_layout(self) -> None:
        win_entries = [
            ("OS", 1048576, 14493417472, bytes.fromhex("40d8282eb8650da9b4d7437a981764c48d47ee4bdc5b8b362248f25ecbce0e70")),
            ("SystemOS", 14494466048, 2917138432, bytes.fromhex("14330ed990fe7022114b10718f4defe3049d49b6e5d52fd3ac71a487541cd1f3")),
            ("App", 17411604480, 54525952, bytes.fromhex("797bb1e07e354e80e75d3be2658d8f586b343dbdc05cb93cb880e772ab0d23d1")),
        ]
        obj_entries = [
            ("OS.vroot", 17466130432, 113229824, b"\x11" * 32),
            ("SystemOS.vroot", 17579376640, 22790144, b"\x22" * 32),
            ("App.vroot", 17602445312, 425984, b"\x33" * 32),
        ]
        hdr = ya.build_shngroot_v2_header(win_entries, obj_entries)
        self.assertEqual(len(hdr), 4096)
        self.assertEqual(hdr[:8], b"SHNGROOT")
        # Exact 128-byte offsets: 24, 152, 280, 408, 536, 664
        expected_names = ["OS", "SystemOS", "App", "OS.vroot", "SystemOS.vroot", "App.vroot"]
        for i, name in enumerate(expected_names):
            rec = hdr[24 + 128 * i : 24 + 128 * (i + 1)]
            self.assertEqual(rec[:32].split(b"\x00", 1)[0].decode(), name)
            blk, flg = struct.unpack_from("<II", rec, 48)
            self.assertEqual((blk, flg), (512, 1) if i < 3 else (4096, 3))
        parsed = ya.verify_shngroot_v2_header(hdr)
        self.assertEqual([e["name"] for e in parsed], expected_names)

        # Explicitly verify that the legacy broken 80-byte header is rejected!
        broken = bytearray(4096)
        struct.pack_into("<8sIIQ", broken, 0, b"SHNGROOT", 2, 6, ya.SHNGROOT_TOTAL_BYTES)
        pos = 24
        for ename, eoff, esz, esha in win_entries + obj_entries:
            struct.pack_into("<32sQQ32s", broken, pos, ename.encode().ljust(32, b"\x00"), eoff, esz, esha)
            pos += 80
        broken[4064:4096] = hashlib.sha256(broken[:4064]).digest()
        with self.assertRaises(RuntimeError):
            ya.verify_shngroot_v2_header(bytes(broken))

    def test_vrootkey_injection_and_cryptographic_binding_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            priv1, pub1, key1 = _make_rsa3072_keypair(tdp / "k1") if (tdp / "k1").mkdir() or True else (None, None, None)
            priv2, pub2, key2 = _make_rsa3072_keypair(tdp / "k2") if (tdp / "k2").mkdir() or True else (None, None, None)
            rp1 = _build_signed_vrootb01(tdp / "k1", priv1, key1)

            # Simulate an unprelinked XNU binary containing compile-time key2
            kernel_buf = bytearray(b"\x00" * 4096 + key2.read_bytes() + b"\x00" * 4096)
            fake_kernel = tdp / "kernel.macho"
            fake_kernel.write_bytes(bytes(kernel_buf))

            # Before patching VROOTKEY: binding verification MUST FAIL (this was the v1.0.2 bootloop!)
            with self.assertRaises(RuntimeError):
                ya.verify_kernel_vroot_binding(fake_kernel, rp1, key1, pub_pem=pub1)

            # Inject key1 via local_prelink_yudi.inject_vroot_key -> MUST PASS!
            prelink_mod.inject_vroot_key(kernel_buf, key1)
            fake_kernel.write_bytes(bytes(kernel_buf))
            ya.verify_kernel_vroot_binding(fake_kernel, rp1, key1, pub_pem=pub1)

            # Verify run_update key extraction roundtrip recovers exact key1
            extracted = ya.extract_vroot_key_from_kernel(fake_kernel)
            self.assertEqual(extracted, key1.read_bytes())

    def test_v110_kernel_args_and_16k_pagesize_gate(self) -> None:
        for mode_arg in ("aks-data-identity=1", "aks-data-identity=2"):
            full = f"{ya.V110_KERNEL_ARGS} {mode_arg}"
            self.assertLessEqual(len(full.encode("utf-8")), 1023)
            toks = set(full.split())
            self.assertIn("gpu-turnip=1", toks)
            self.assertIn("gpu-metal=1", toks)
            self.assertIn("use_contiguous_hint=0", toks)
            self.assertIn("ir3-debug=noaliastex", toks)
            self.assertIn("ci-mps=0", toks)
            for forbidden in ("cs_enforcement_disable", "amfi_get_out_of_my_way", "allow_unauthenticated_root"):
                self.assertNotIn(forbidden, full)

        # Synthetic arm64 Mach-O with LC_CODE_SIGNATURE pageSize = 12 (4096) vs 14 (16384)
        def synth_macho(page_shift: int) -> bytes:
            cd = bytearray(64)
            struct.pack_into(">II", cd, 0, 0xFADE0C02, len(cd))
            cd[37] = 2  # SHA-256
            cd[39] = page_shift
            sb = struct.pack(">III", 0xFADE0CC0, 20 + len(cd), 1) + struct.pack(">II", 0, 20) + bytes(cd)
            sig_off = 64
            hdr = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 1, 16, 0, 0)
            lc = struct.pack("<4I", 0x1D, 16, sig_off, len(sb))
            return hdr + lc + bytes(sig_off - len(hdr) - len(lc)) + sb

        self.assertEqual(ya.extract_macho_pagesize(synth_macho(12)), 4096)
        self.assertEqual(ya.extract_macho_pagesize(synth_macho(14)), 16384)
        self.assertIsNone(ya.extract_macho_pagesize(b"#!/bin/sh\necho hi\n"))

    def test_verify_boot_image_before_flash_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            fat = bytearray(4096)
            fat[510] = 0x55
            fat[511] = 0xAA
            crc = zlib.crc32(fat) & 0xFFFFFFFF
            pf = bytearray(4096)
            struct.pack_into("<8sIIQI", pf, 0, b"PONGFAT1", 1, 4096, len(fat), crc)
            rd = bytes(pf) + bytes(fat)
            k = b"FAKEKERNEL" * 100
            kp, rp, out = tdp / "k", tdp / "r", tdp / "boot.img"
            kp.write_bytes(k)
            rp.write_bytes(rd)
            subprocess.run(
                [sys.executable, str(REPO / "installer/backend/mkbootimg_v4.py"),
                 "--header_version", "4", "--kernel", str(kp), "--ramdisk", str(rp), "-o", str(out)],
                check=True,
            )
            ya.verify_boot_image_before_flash(out)

            # Corrupt one byte of FAT -> PONGFAT1 CRC gate MUST fail
            bad = bytearray(out.read_bytes())
            bad[4096 + 4096 + 4096 + 10] ^= 0xFF
            bad_p = tdp / "bad.img"
            bad_p.write_bytes(bytes(bad))
            with self.assertRaises(RuntimeError):
                ya.verify_boot_image_before_flash(bad_p)

    def test_sleepd_plist_path_matches_data_seed_install_path(self) -> None:
        import plistlib
        plist = plistlib.loads((REPO / "tools/com.yudi.sleepd.plist").read_bytes())
        prog = plist["ProgramArguments"][0].lstrip("/")
        seed_src = (REPO / "installer/backend/yudi_data_seed.py").read_text(encoding="utf-8")
        self.assertIn(f'"{prog}"', seed_src)

    def test_data_seed_auto_login_virtual_keyboard_and_no_disabled_securetoken(self) -> None:
        import yudi_data_seed as yds
        seed_src = (REPO / "installer/backend/yudi_data_seed.py").read_text(encoding="utf-8")
        code_only = "\n".join(l for l in seed_src.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("DisabledTags;SecureToken", code_only)
        self.assertIn('"autoLoginUser"', code_only)
        self.assertIn("encode_kcpassword", code_only)
        self.assertIn("virtualKeyboardOnOff", code_only)
        self.assertIn("virtualKeyboardEnabledByAccessibility", code_only)
        # Verify kcpassword encoding round-trips exact 12-byte padded XOR for "1234"
        enc = yds.encode_kcpassword("1234")
        self.assertEqual(len(enc), 12)
        dec = bytes(b ^ yds.KCPASSWORD_KEY[i % len(yds.KCPASSWORD_KEY)] for i, b in enumerate(enc))
        self.assertEqual(dec.split(b"\x00", 1)[0], b"1234")


if __name__ == "__main__":
    unittest.main()

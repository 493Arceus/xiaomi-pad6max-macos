#!/usr/bin/env python3
"""Unit tests for the yudi zero-operation one-click flash & lossless upgrade package builder."""
from __future__ import annotations

import hashlib
import json
import py_compile
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILDER = REPO / "scripts" / "build_yudi_oneclick_package.py"


def _make_fake_boot_img(path: Path, *, total_size: int = 70 * 1024 * 1024, probe_v2: bool = False) -> None:
    uefi = b"\x00" * 272 + (b"PROBE COMPLETE" if probe_v2 else b"DARWINBOOT-TEST-UEFI") + b"\x00" * 4096
    gz = zlib.compress(uefi, level=1)
    # Minimal gzip wrapper (1f 8b 08 ...)
    import gzip
    gz = gzip.compress(uefi, mtime=0)
    dtb = b"\xd0\x0d\xfe\xed" + b"\x00" * 420_000
    kernel = gz + dtb
    hdr = bytearray(4096)
    hdr[0:8] = b"ANDROID!"
    struct.pack_into("<I", hdr, 8, len(kernel))
    with path.open("wb") as f:
        f.write(hdr)
        f.write(kernel)
        if total_size > 4096 + len(kernel):
            f.truncate(total_size)


def _make_fake_userdata_img(path: Path, *, size: int = 2 * 1024 * 1024, corrupt_hash: bool = False) -> None:
    hdr = bytearray(4096)
    hdr[0:8] = b"SHNGROOT"
    struct.pack_into("<IIQ", hdr, 8, 2, 6, size)
    digest = hashlib.sha256(bytes(hdr[:4064])).digest()
    hdr[4064:4096] = bytes([digest[0] ^ 0xFF]) + digest[1:] if corrupt_hash else digest
    with path.open("wb") as f:
        f.write(hdr)
        f.truncate(size)


class TestOneClickPackageBuilder(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("build_yudi_oneclick_package", BUILDER)
        assert spec and spec.loader
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)

    def test_builder_compiles(self) -> None:
        py_compile.compile(str(BUILDER), doraise=True)

    def test_audit_boot_image_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            # 1. Valid image <= 192 MiB passes
            ok_img = p / "ok.img"
            _make_fake_boot_img(ok_img, total_size=70 * 1024 * 1024)
            ok_json = p / "ok.json"
            ok_json.write_text(json.dumps({"kernel_args": "use_contiguous_hint=0 " * 8}), encoding="utf-8")
            info = self.mod.audit_boot_image(ok_img, ok_json)
            self.assertEqual(info["bytes"], 70 * 1024 * 1024)

            # 2. Oversized image (> 192 MiB) MUST be rejected
            big_img = p / "big.img"
            _make_fake_boot_img(big_img, total_size=201_326_592 + 4096)
            with self.assertRaises(SystemExit):
                self.mod.audit_boot_image(big_img, ok_json)

            # 3. Probe-v2 UEFI MUST be rejected
            probe_img = p / "probe.img"
            _make_fake_boot_img(probe_img, total_size=70 * 1024 * 1024, probe_v2=True)
            with self.assertRaises(SystemExit):
                self.mod.audit_boot_image(probe_img, ok_json)

            # 4. Forbidden CS/AMFI bypass boot-arg MUST be rejected
            bad_json = p / "bad.json"
            bad_json.write_text(
                json.dumps({"kernel_args": "use_contiguous_hint=0 cs_enforcement_disable=1 " + "a=1 " * 30}),
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                self.mod.audit_boot_image(ok_img, bad_json)

    def test_audit_userdata_image_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            ok_ud = p / "userdata-ok.img"
            _make_fake_userdata_img(ok_ud)
            info = self.mod.audit_userdata_image(ok_ud)
            self.assertEqual(info["entries"], 6)

            bad_ud = p / "userdata-bad.img"
            _make_fake_userdata_img(bad_ud, corrupt_hash=True)
            with self.assertRaises(SystemExit):
                self.mod.audit_userdata_image(bad_ud)

    def test_generated_scripts_safety_and_syntax(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            # Check yudi_flasher.py compiles cleanly
            flasher = p / "yudi_flasher.py"
            flasher.write_text(self.mod.render_yudi_flasher_py(), encoding="utf-8")
            py_compile.compile(str(flasher), doraise=True)

            # Check Windows full / upgrade / ram-boot .bat invariants
            for mode in ("full", "upgrade", "ram-boot"):
                bat_path = p / f"{mode}.bat"
                self.mod.write_crlf(
                    bat_path,
                    self.mod.render_windows_bat(
                        mode=mode,
                        version="v1.1-stage132",
                        stage="stage132",
                        boot_bytes=193_777_664,
                        boot_sha256="a" * 64,
                        userdata_bytes=17_603_493_888 if mode == "full" else None,
                    ),
                )
                raw = bat_path.read_bytes()
                self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"{mode}.bat must NOT have UTF-8 BOM")
                self.assertIn(b"\r\n", raw, f"{mode}.bat must use CRLF")
                text = raw.decode("utf-8")
                self.assertIn("product: *yudi", text)
                self.assertIn("unlocked: *yes", text)
                self.assertNotIn("oem lock", text.lower())
                self.assertNotIn("flash persist", text.lower())
                if mode == "upgrade":
                    self.assertNotIn("flash userdata", text.lower(), "Upgrade script MUST NEVER touch userdata!")
                    self.assertIn("flash %TARGET_BOOT_PART%", text)
                elif mode == "ram-boot":
                    self.assertNotIn("flash userdata", text.lower())
                    self.assertNotIn("flash %TARGET_BOOT_PART%", text)
                    self.assertIn('boot "%BOOT_IMG%"', text)
                else:
                    self.assertIn("flash userdata", text)
                    self.assertIn("flash %TARGET_BOOT_PART%", text)

            # Check bash scripts syntax
            for name, content in (
                ("linux.sh", self.mod.render_linux_sh()),
                ("mac_full.command", self.mod.render_macos_command("full")),
                ("mac_upgrade.command", self.mod.render_macos_command("upgrade")),
            ):
                sp = p / name
                self.mod.write_exec(sp, content)
                subprocess.run(["bash", "-n", str(sp)], check=True)

    def test_yudi_faceid_and_flash_scripts_safety(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        flash_sh = repo / "scripts" / "flash_yudi_boot_a_now.sh"
        install_sh = repo / "scripts" / "install_yudi_faceid_and_tune.sh"
        deploy_sh = repo / "scripts" / "deploy_yudi_faceid_over_ssh.sh"
        prewarm_sh = repo / "tools" / "tuning" / "yudi-prewarm.sh"

        for sp in (flash_sh, install_sh, deploy_sh):
            self.assertTrue(sp.is_file(), f"Missing {sp}")
            subprocess.run(["bash", "-n", str(sp)], check=True)
        subprocess.run(["sh", "-n", str(prewarm_sh)], check=True)

        flash_txt = flash_sh.read_text(encoding="utf-8")
        self.assertIn("400eef14", flash_txt)
        self.assertIn('"$PRODUCT" = "yudi"', flash_txt)
        self.assertIn('"$UNLOCKED" = "yes"', flash_txt)
        self.assertIn("verify_and_boot_yudi.sh", flash_txt)
        self.assertIn('flash boot_a "$IMG"', flash_txt)
        self.assertNotIn("flash userdata", flash_txt)
        self.assertNotIn("3dbda492", flash_txt)

        install_txt = install_sh.read_text(encoding="utf-8")
        self.assertIn("YUDI-IMX596-FRONT", install_txt)
        self.assertIn("hardened-process", install_txt)
        self.assertIn("com.apple.wallpaper.choice.aerials", install_txt)
        self.assertIn("com.yudi.bootlock.plist", install_txt)
        self.assertIn("ExitTimeOut", install_txt)
        self.assertIn("shutdown_stall", install_txt)

        prewarm_txt = prewarm_sh.read_text(encoding="utf-8")
        self.assertIn("trap 'exit 0' TERM", prewarm_txt)
        self.assertIn("RecognizeMe.app", prewarm_txt)


if __name__ == "__main__":
    unittest.main()

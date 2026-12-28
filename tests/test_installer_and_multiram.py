#!/usr/bin/env python3
"""Unit tests for yudi on-tablet installer & 8/12/16 GB multi-RAM adaptation."""
from __future__ import annotations

import pathlib
import struct
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "installer/kernel"))

import patch_yudi_adt as pa  # noqa: E402
import patch_sm8475_pcie_phy as phy_patch  # noqa: E402


class InstallerAndMultiRamTests(unittest.TestCase):
    def test_sm8475_dts_has_ufs_300mhz_and_sm8475_pcie_phy_and_capep_regulators(self) -> None:
        dts = (REPO / "installer/kernel/sm8475-xiaomi-yudi.dts").read_text(encoding="utf-8")
        self.assertIn('compatible = "qcom,sm8475-qmp-gen3x1-pcie-phy";', dts)
        self.assertIn("<75000000 300000000>", dts)
        self.assertIn("xo-clk-gpios = <&tlmm 204 GPIO_ACTIVE_HIGH>;", dts)
        self.assertIn("regulator-min-microvolt = <966000>;", dts)
        self.assertIn("regulator-min-microvolt = <1350000>;", dts)
        self.assertIn("regulator-min-microvolt = <880000>;", dts)
        self.assertIn("regulator-min-microvolt = <2504000>;", dts)
        self.assertIn("regulator-min-microvolt = <1012000>;", dts)

    def test_nt36532_always_polls_and_reports_abs_xy(self) -> None:
        src = (REPO / "installer/kernel/yudi_nt36532.c").read_text(encoding="utf-8")
        self.assertIn("input_set_abs_params(ts->input, ABS_X,", src)
        self.assertIn("input_set_abs_params(ts->input, ABS_Y,", src)
        self.assertIn("input_set_capability(ts->input, EV_KEY, BTN_TOUCH);", src)
        self.assertIn("schedule_delayed_work(&ts->poll_work, msecs_to_jiffies(10));", src)
        self.assertNotIn("if (!ts->irq_enabled)\n\t\tschedule_delayed_work", src)

    def test_yudi_net_shebang_no_usr_bin_env(self) -> None:
        first_line = (REPO / "installer/backend/yudi-net").read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first_line, "#!/bin/python3")

    def test_init_and_workflow_wifi_hw21_qrtr_and_losetup(self) -> None:
        init_src = (REPO / "installer/backend/init").read_text(encoding="utf-8")
        wf_src = (REPO / ".github/workflows/build-yudi-installer.yml").read_text(encoding="utf-8")
        asm_src = (REPO / "installer/backend/yudi_assemble.py").read_text(encoding="utf-8")
        setup_src = (REPO / "installer/backend/yudi_setup.py").read_text(encoding="utf-8")
        aea_src = (REPO / "installer/backend/apple_aea.py").read_text(encoding="utf-8")
        self.assertIn("modprobe pci-pwrctrl-pwrseq", init_src)
        self.assertIn("modprobe qrtr-mhi", init_src)
        self.assertIn("michael_mic", init_src)
        self.assertIn("CRYPTOGRAPHY_OPENSSL_NO_LEGACY=1", init_src)
        self.assertIn("SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt", init_src)
        self.assertIn("GCONV_PATH=/usr/lib/aarch64-linux-gnu/gconv", init_src)
        self.assertIn('"/bin/losetup"', init_src)
        self.assertNotIn('os.system(f"losetup', init_src)
        self.assertIn('"/bin/losetup"', asm_src)
        self.assertNotIn('["losetup"', asm_src)
        self.assertIn("WCN6855/hw2.1", wf_src)
        self.assertIn("WCN6855/hw2.1", init_src)
        self.assertIn("submodule update --init", wf_src)
        self.assertIn("6a8a3639b16b2bae452034e3701b03d8d9a4b111", wf_src)
        self.assertIn("emit_prelink.py", wf_src)
        self.assertIn("fileset-26C5035r-symbols.json", wf_src)
        self.assertNotIn("{.git,fixtures,test_*.py}", wf_src)
        self.assertIn("IBM850.so", wf_src)
        self.assertIn("linux-apfs-rw", wf_src)
        self.assertIn("apfsprogs", wf_src)
        self.assertIn('"wifi_connect"', setup_src)
        self.assertIn('"wifi_scan"', setup_src)
        self.assertIn('msg.get("psk")', setup_src)
        self.assertIn('msg.get("value")', setup_src)
        self.assertIn("stat.S_ISBLK", aea_src)
        self.assertIn("os.O_RDWR", aea_src)
        self.assertIn("build_data_seed_from_os_window", asm_src)
        self.assertIn("LOCAL_PREBUILTS = Path(\"/opt/yudi/prebuilts\")", asm_src)
        self.assertIn("GITHUB_MIRRORS", asm_src)
        self.assertIn("$ROOT/opt/yudi/prebuilts", wf_src)
        ui_src = (REPO / "installer/ui/ui.c").read_text(encoding="utf-8")
        self.assertIn("%.1f / %.1f MiB%s", ui_src)

    def test_fetch_github_prebuilts_uses_local_verified_bundle_without_network(self) -> None:
        import hashlib
        import subprocess
        import tarfile

        sys.path.insert(0, str(REPO / "installer/backend"))
        import yudi_assemble as ya  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            local = root / "prebuilts"
            work = root / "work"
            src = root / "src"
            local.mkdir()
            work.mkdir()
            src.mkdir()

            # Build tiny fake kernel .tar.zst and boot .tar.gz
            (src / "mach.development.bcm2837.unstripped.noctf").write_bytes(b"FAKEKRNL")
            k_tar = root / "k.tar"
            with tarfile.open(k_tar, "w") as tf:
                tf.add(src / "mach.development.bcm2837.unstripped.noctf", arcname="mach.development.bcm2837.unstripped.noctf")
            k_zst = local / "yudi-prebuilt-kernel-v1.0.1.tar.zst"
            if subprocess.run(["which", "zstd"], capture_output=True).returncode != 0:
                self.skipTest("zstd not installed on host")
            subprocess.run(["zstd", "-q", "-f", str(k_tar), "-o", str(k_zst)], check=True)

            (src / "BootShim.bin").write_bytes(b"SHIM")
            (src / "SILICIUM_UEFI_yudi_darwinboot_multiram_16k.fd").write_bytes(b"UEFI")
            b_tgz = local / "yudi-prebuilt-boot-v1.0.2.tar.gz"
            with tarfile.open(b_tgz, "w:gz") as tf:
                tf.add(src / "BootShim.bin", arcname="BootShim.bin")
                tf.add(src / "SILICIUM_UEFI_yudi_darwinboot_multiram_16k.fd", arcname="SILICIUM_UEFI_yudi_darwinboot_multiram_16k.fd")

            sums_text = (
                f"{hashlib.sha256(k_zst.read_bytes()).hexdigest()}  {k_zst.name}\n"
                f"{hashlib.sha256(b_tgz.read_bytes()).hexdigest()}  {b_tgz.name}\n"
            )
            (local / "PREBUILT-SHA256SUMS").write_text(sums_text, encoding="utf-8")

            old_local = ya.LOCAL_PREBUILTS
            old_dl = ya.download_url
            try:
                ya.LOCAL_PREBUILTS = local
                def _fail_net(*args, **kwargs):
                    raise AssertionError("network must not be called when verified local prebuilts exist")
                ya.download_url = _fail_net
                res = ya.fetch_github_prebuilts(work, need_userland=False)
                self.assertEqual(res["unprelinked"].read_bytes(), b"FAKEKRNL")
                self.assertEqual(res["uefi_fd"].read_bytes(), b"UEFI")
                self.assertEqual(res["bootshim"].read_bytes(), b"SHIM")
            finally:
                ya.LOCAL_PREBUILTS = old_local
                ya.download_url = old_dl

    def test_pcie_phy_patch_idempotent(self) -> None:
        sample = (
            "static const struct qmp_phy_cfg sm8450_qmp_gen3x1_pciephy_cfg = {\n};\n"
            "static const struct of_device_id m[] = {\n\t{\n"
            '\t\t.compatible = "qcom,sm8450-qmp-gen3x1-pcie-phy",\n\t},\n};\n'
        )
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "phy-qcom-qmp-pcie.c"
            p.write_text(sample, encoding="utf-8")
            old_argv = sys.argv
            try:
                sys.argv = ["patch_sm8475_pcie_phy.py", str(p)]
                self.assertEqual(phy_patch.main(), 0)
                after1 = p.read_text(encoding="utf-8")
                self.assertIn("sm8475_qmp_gen3x1_pciephy_cfg", after1)
                self.assertIn('"qcom,sm8475-qmp-gen3x1-pcie-phy"', after1)
                # Second call must be idempotent
                self.assertEqual(phy_patch.main(), 0)
                self.assertEqual(p.read_text(encoding="utf-8"), after1)
            finally:
                sys.argv = old_argv

    def test_ram_sku_classification(self) -> None:
        def classify(gib: float) -> int:
            return 8 if gib <= 6.8 else (12 if gib <= 10.8 else 16)

        self.assertEqual(classify(5.5), 8)
        self.assertEqual(classify(6.4), 8)
        self.assertEqual(classify(9.22), 12)
        self.assertEqual(classify(10.1), 12)
        self.assertEqual(classify(13.2), 16)
        self.assertEqual(classify(14.5), 16)

    def test_adt_roundtrip_with_memory_excluded(self) -> None:
        chosen = pa.AdtNode(
            properties=[
                ("name", 0, b"chosen\x00"),
                ("darwinboot-memory-size", 0, struct.pack("<Q", 0x280000000)),
                ("darwinboot-memory-excluded", 0, bytes(1024)),
                ("unique-chip-id", 0, b"12345678"),
            ]
        )
        root = pa.AdtNode(
            properties=[("name", 0, b"device-tree\x00"), ("serial-number", 0, b"C02YD6MAX140\x00")],
            children=[chosen],
        )
        blob = pa.serialize_adt(root)
        parsed = pa.parse_adt(blob)
        self.assertEqual(pa.serialize_adt(parsed), blob)
        self.assertIsNotNone(parsed.find("/chosen"))


if __name__ == "__main__":
    unittest.main()

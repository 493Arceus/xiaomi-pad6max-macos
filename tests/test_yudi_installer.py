#!/usr/bin/env python3
"""Unit tests for the Xiaomi Pad 6 Max 14 (yudi) on-tablet Linux installer."""
from __future__ import annotations

import hashlib
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "installer"


class TestYudiOnTabletInstaller(unittest.TestCase):
    def test_dts_hardware_bindings_match_yudi(self) -> None:
        dts = (INSTALLER / "kernel/sm8475-xiaomi-yudi.dts").read_text(encoding="utf-8")
        for token in (
            'compatible = "xiaomi,yudi", "qcom,sm8475"',
            "qcom,msm-id = <0x213 0x10000>",
            'compatible = "simple-framebuffer"',
            "width = <2880>",
            "height = <1800>",
            "stride = <(2880 * 4)>",
            "wlan-enable-gpios = <&tlmm 80 GPIO_ACTIVE_HIGH>",
            'compatible = "pci17cb,1103"',
            'compatible = "xiaomi,yudi-nt36532"',
            "interrupts = <21 IRQ_TYPE_EDGE_RISING>",
            "&ufs_mem_hc",
            "&usb_1_dwc3",
            "clk_ignore_unused pd_ignore_unused",
        ):
            self.assertIn(token, dts)

    def test_nt36532_driver_and_ui_2880x1800_invariants(self) -> None:
        drv = (INSTALLER / "kernel/yudi_nt36532.c").read_text(encoding="utf-8")
        self.assertIn("xiaomi,yudi-nt36532", drv)
        self.assertIn("novatek_nt36532_m80_fw_csot.bin", drv)
        self.assertIn("#define YUDI_SCREEN_W        2880u", drv)
        self.assertIn("#define YUDI_SCREEN_H        1800u", drv)
        self.assertIn("EVENT_FW_STATUS", drv)

        main_c = (INSTALLER / "ui/main.c").read_text(encoding="utf-8")
        self.assertIn("#define SCREEN_W 2880", main_c)
        self.assertIn("#define SCREEN_H 1800", main_c)
        ui_c = (INSTALLER / "ui/ui.c").read_text(encoding="utf-8")
        self.assertIn("#define PHYS_W 2880", ui_c)
        self.assertIn("#define PHYS_H 1800", ui_c)
        self.assertIn("小米平板 6 Max 14", ui_c)
        self.assertNotIn("erhai / yzddmr6", ui_c)

    def test_mkbootimg_v4_produces_exact_android_v4_header(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            k = p / "kernel"
            r = p / "ramdisk"
            o = p / "boot.img"
            k.write_bytes(b"K" * 5000)
            r.write_bytes(b"R" * 9000)
            subprocess.run(
                [sys.executable, str(INSTALLER / "backend/mkbootimg_v4.py"),
                 "--header_version", "4", "--kernel", str(k), "--ramdisk", str(r), "-o", str(o)],
                check=True,
            )
            raw = o.read_bytes()
            magic, ksz, rsz, osv, hsz = struct.unpack_from("<8s4I", raw, 0)
            hv = struct.unpack_from("<I", raw, 40)[0]
            sig_sz = struct.unpack_from("<I", raw, 1580)[0]
            self.assertEqual(magic, b"ANDROID!")
            self.assertEqual(ksz, 5000)
            self.assertEqual(rsz, 9000)
            self.assertEqual(osv, 0)
            self.assertEqual(hsz, 1584)
            self.assertEqual(hv, 4)
            self.assertEqual(sig_sz, 4096)
            self.assertEqual(raw[4096 : 4096 + 5000], b"K" * 5000)
            self.assertEqual(raw[4096 + 8192 : 4096 + 8192 + 9000], b"R" * 9000)

    def test_workflow_and_backend_syntax(self) -> None:
        wf = (REPO / ".github/workflows/build-yudi-installer.yml").read_text(encoding="utf-8")
        self.assertIn("ubuntu-24.04-arm", wf)
        self.assertIn("sm8475-xiaomi-yudi.dtb", wf)
        self.assertIn("yudi_nt36532", wf)
        self.assertIn("yudi-installer-ui", wf)
        self.assertIn("vroot_fast", wf)
        self.assertIn("UniXNU", wf)
        self.assertIn("qcom,sm8475-tlmm", wf)
        self.assertIn("PONGFAT1", wf)
        kcfg = (INSTALLER / "kernel/yudi_installer.config").read_text(encoding="utf-8")
        for sym in (
            "CONFIG_PINCTRL_SM8475=y",
            "CONFIG_PHY_QCOM_I2C_EUSB2_REPEATER=y",
            "CONFIG_PCI_PWRCTL_PWRSEQ=y",
            "CONFIG_USB_F_ACM=y",
            "CONFIG_FB_EFI=y",
        ):
            self.assertIn(sym, kcfg)
        for py in ("apple_aea.py", "yudi_setup.py", "yudi_assemble.py", "mkbootimg_v4.py", "yudi-net"):
            subprocess.run([sys.executable, "-m", "py_compile", str(INSTALLER / "backend" / py)], check=True)

    def test_vroot_fast_handles_linux_block_device_size(self):
        c_src = (INSTALLER / "vroot" / "vroot_fast_window.c").read_text(encoding="utf-8")
        self.assertIn("S_ISBLK(st.st_mode)", c_src)
        self.assertIn("BLKGETSIZE64", c_src)
        asm = (INSTALLER / "backend" / "yudi_assemble.py").read_text(encoding="utf-8")
        self.assertIn('"sbin/"', asm)


if __name__ == "__main__":
    unittest.main()

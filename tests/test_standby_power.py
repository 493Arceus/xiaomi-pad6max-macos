#!/usr/bin/env python3
"""Standby / screen-off power policy tests for Xiaomi Pad 6 Max 14 (yudi / SM8475)."""
from __future__ import annotations

import importlib.util
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class TestStandbyPower(unittest.TestCase):
    def test_policy_header_and_redlines(self) -> None:
        hdr = (REPO / "package/YudiStandbyPolicy.h").read_text(encoding="utf-8")
        self.assertIn("yudi-standby=1", hdr)
        self.assertIn("platform-sleep", hdr)
        self.assertIn("__atomic_load_n(&cached, __ATOMIC_RELAXED)", hdr)
        self.assertIn("__atomic_store_n(&cached, val, __ATOMIC_RELAXED)", hdr)
        self.assertIn("YUDI_SB_LEGACY_CHARGE_THERMAL_MS  = 10000u", hdr)
        self.assertIn("YUDI_SB_OPT_CHARGE_THERMAL_MS     = 15000u", hdr)
        self.assertNotIn("0x0C3F0000", hdr)
        self.assertNotIn("0x16520000", hdr)
        self.assertNotIn("0x0B220000", hdr)
        deploy = (REPO / "scripts/deploy_yudi_kernel.py").read_text(encoding="utf-8")
        assemble = (REPO / "installer/backend/yudi_assemble.py").read_text(encoding="utf-8")
        self.assertIn("platform-sleep=0", deploy)
        self.assertIn("platform-sleep=0", assemble)
        self.assertNotIn("wifi-standby-ps=1", deploy)
        self.assertNotIn("CONFIG_XNU_NATIVE_AES", hdr)

    def test_drivers_consume_shared_policy(self) -> None:
        files = {
            "package/YudiWifiPlatform.cpp": "YudiStandbyPolicy.h",
            "package/YudiPanelEsd.cpp": "YUDI_SB_OPT_ESD_ASLEEP_MS",
            "package/YudiTouchProbe.cpp": "YUDI_SB_OPT_TOUCH_MS",
            "package/YudiUsbCdc.cpp": "YUDI_SB_OPT_CDC_MS",
            "package/YudiTurnipA730.cpp": "YUDI_SB_OPT_TURNIP_MS",
            "package/YudiSlpi.h": "slpiSyncStandbySensors(",
            "scripts/yudi_patches/cpufreq_thermal.py": "YUDI_SB_OPT_CPUFREQ_MS",
            "scripts/yudi_patches/adsp.py": "YUDI_SB_OPT_ADSP_IDLE_TICK_NS",
            "scripts/yudi_patches/bluetooth.py": "YUDI_SB_OPT_BT_NS",
            "scripts/yudi_patches/keyboard.py": "YUDI_SB_OPT_KEYBOARD_MS",
            "scripts/yudi_patches/battery_fastcharge.py": "YUDI_SB_OPT_CHARGE_THERMAL_MS",
            "scripts/stage_yudi_device.py": "YUDI_SB_OPT_GPU_DCVS_MS",
        }
        for rel, needle in files.items():
            text = (REPO / rel).read_text(encoding="utf-8")
            self.assertIn(needle, text, rel)
        wifi = (REPO / "package/YudiWifiPlatform.cpp").read_text(encoding="utf-8")
        self.assertIn("unsigned wifiStandbyPs = 0u;", wifi)
        self.assertIn("freezes SM8475 PCIe NOC", wifi)

    def test_wakeup_frequency_before_after_host(self) -> None:
        src = REPO / "tests/yudi_standby_wakeup_host_test.c"
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "standby_wakeup"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)],
                check=True,
            )
            out = subprocess.check_output([str(exe)], text=True)
        self.assertIn("before=105.0 Hz", out)
        self.assertIn("after=42.2 Hz", out)
        self.assertIn("reduction=59.8%", out)

    def test_cpp17_policy_and_qsh_disable_encoding_host(self) -> None:
        pkg = REPO / "package"
        cpp_src = textwrap.dedent(
            r"""
            #include <cassert>
            #include <cstdint>
            #include <cstring>

            static unsigned g_fake_bootarg = 1u;
            static int g_parse_calls = 0;

            extern "C" int PE_parse_boot_argn(const char *arg_string, void *arg_ptr, int max_len) {
                if (arg_string && std::strcmp(arg_string, "yudi-standby") == 0 &&
                    arg_ptr && max_len >= (int)sizeof(unsigned)) {
                    ++g_parse_calls;
                    *static_cast<unsigned *>(arg_ptr) = g_fake_bootarg;
                    return 1;
                }
                return 0;
            }

            #define YUDI_STANDBY_WITH_BOOTARG 1
            #include "YudiStandbyPolicy.h"
            #include "YudiQshAls.h"

            int main() {
                /* Atomic cached boot-arg parse runs once even across repeated calls. */
                assert(yudi_standby_optimized() == 1);
                assert(yudi_standby_optimized() == 1);
                assert(g_parse_calls == 1);

                /* Verify QSH_MSGID_CLIENT_DISABLE_REQ + restore QMI/PB encoding for ALS and Accel SUIDs. */
                const QshSuid als_suid = {0x1122334455667788ULL, 0x99aabbccddeeff00ULL};
                const QshSuid accel_suid = {0xabcdef0123456789ULL, 0x0102030405060708ULL};
                uint8_t pb[128] = {};
                uint8_t qmi[256] = {};

                const size_t n_als_dis = qsh_pb_encode_client_req_ex(
                    pb, sizeof(pb), als_suid, QSH_MSGID_CLIENT_DISABLE_REQ,
                    QSH_CLIENT_PROC_APSS, QSH_DELIVERY_WAKEUP, nullptr, 0u);
                assert(n_als_dis > 0u && n_als_dis <= sizeof(pb));
                const size_t q_als_dis = qsh_qmi_encode_sns_req(qmi, sizeof(qmi), 1u, pb, (uint16_t)n_als_dis);
                assert(q_als_dis > n_als_dis);

                const size_t n_acc_dis = qsh_pb_encode_client_req_ex(
                    pb, sizeof(pb), accel_suid, QSH_MSGID_CLIENT_DISABLE_REQ,
                    QSH_CLIENT_PROC_APSS, QSH_DELIVERY_WAKEUP, nullptr, 0u);
                assert(n_acc_dis > 0u && n_acc_dis <= sizeof(pb));
                const size_t q_acc_dis = qsh_qmi_encode_sns_req(qmi, sizeof(qmi), 2u, pb, (uint16_t)n_acc_dis);
                assert(q_acc_dis > n_acc_dis);

                const size_t n_als_en = qsh_pb_encode_client_req_ex(
                    pb, sizeof(pb), als_suid, QSH_MSGID_STD_ON_CHANGE_CFG,
                    QSH_CLIENT_PROC_APSS, QSH_DELIVERY_WAKEUP, nullptr, 0u);
                assert(n_als_en > 0u);

                const size_t n_acc_en = qsh_pb_encode_sensor_cfg_ex(
                    pb, sizeof(pb), accel_suid, 0x40a00000u,
                    QSH_CLIENT_PROC_APSS, QSH_DELIVERY_WAKEUP);
                assert(n_acc_en > 0u);
                return 0;
            }
            """
        )
        with tempfile.TemporaryDirectory() as td:
            pexpert_dir = Path(td) / "pexpert"
            pexpert_dir.mkdir()
            (pexpert_dir / "pexpert.h").write_text(
                'extern "C" int PE_parse_boot_argn(const char *, void *, int);\n',
                encoding="utf-8",
            )
            src = Path(td) / "test_cpp17.cpp"
            exe = Path(td) / "test_cpp17"
            src.write_text(cpp_src, encoding="utf-8")
            subprocess.run(
                [
                    "c++",
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    f"-I{td}",
                    f"-I{pkg}",
                    str(src),
                    "-o",
                    str(exe),
                ],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_h1_turnip_keeps_device_tick_and_resyncs_clock_on_wake(self) -> None:
        src = (REPO / "package/YudiTurnipA730.cpp").read_text(encoding="utf-8")
        fn_start = src.index("void turnipTickThread(")
        fn_end = src.index("/* Smoke-test", fn_start)
        fn = src[fn_start:fn_end]
        tick_pos = fn.index("gTurnip.device->tick();")
        gate_pos = fn.index("if (panelOff && standbyOpt)")
        clock_pos = fn.index("readClockPair(&gpu, &cpu)")
        self.assertLess(tick_pos, gate_pos, "device->tick() must remain active during panelOff")
        self.assertLess(gate_pos, clock_pos, "readClockPair() must be gated during panelOff")
        self.assertIn("wasPanelOff", fn)
        self.assertIn("gTurnip.recovering", fn)
        self.assertIn("sheng_system_sleeping", fn)

    def test_h2_slpi_qsh_pause_resume_and_unconditional_fastrpc(self) -> None:
        slpi = (REPO / "package/YudiSlpi.h").read_text(encoding="utf-8")
        # Include must be outside extern "C"
        self.assertLess(slpi.index('#include "YudiStandbyPolicy.h"'), slpi.index('extern "C" {'))
        self.assertIn("#define YUDI_STANDBY_WITH_BOOTARG 1", slpi)
        self.assertNotIn('PE_parse_boot_argn("yudi-standby"', slpi)
        self.assertIn("QSH_MSGID_CLIENT_DISABLE_REQ", slpi)
        self.assertIn("QSH_MSGID_STD_ON_CHANGE_CFG", slpi)
        self.assertIn("0x40a00000u", slpi)
        self.assertIn("if (n && slpiSendPb(kSlpiPortAls, req, n) == 0) gSlpiAlsPaused = true;", slpi)
        self.assertIn("if (n && slpiSendPb(kSlpiPortAccel, req, n) == 0) gSlpiAccelPaused = true;", slpi)
        self.assertIn("if (n && slpiSendPb(kSlpiPortAls, req, n) == 0) gSlpiAlsPaused = false;", slpi)
        self.assertIn("if (n && slpiSendPb(kSlpiPortAccel, req, n) == 0) gSlpiAccelPaused = false;", slpi)
        tick_fn = slpi[slpi.index("static void yudi_slpi_tick()"):]
        self.assertLess(tick_fn.index("slpiFrpcTick();"), tick_fn.index("slpiSyncStandbySensors("))

    def test_h3_adreno_mailbox_once_parse_and_double_run_idempotency(self) -> None:
        patcher_path = REPO / "scripts/patch_unixnu_sm8475.py"
        spec = importlib.util.spec_from_file_location("patch_unixnu_sm8475", patcher_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        upstream_pub = textwrap.dedent(
            """\
            void nativeAdrenoMailboxPoller(void *,wait_result_t)
            {
                thread_set_thread_name(current_thread(),"gpu-mailbox");
                uint32_t last=0;
                for(;;) {
                    /* A request is a store into the shared page, so nothing can signal it; the page being mapped can. */
                    if(!gMailboxMapped) {
                        IOLockLock(g.lock);
                        while(!gMailboxMapped)IOLockSleep(g.lock,&gMailboxMapped,THREAD_UNINT);
                        IOLockUnlock(g.lock);
                    }
                    IOSleep(1);
                }
            }
            """
        )
        legacy_pub = textwrap.dedent(
            """\
            extern "C" volatile uint32_t native_legacy_panel_off __attribute__((weak_import));
            void nativeAdrenoMailboxPoller(void *,wait_result_t)
            {
                thread_set_thread_name(current_thread(),"gpu-mailbox");
                uint32_t last=0;
                for(;;) {
                    /* A request is a store into the shared page, so nothing can signal it; the page being mapped can. */
                    if(!gMailboxMapped) {
                        IOLockLock(g.lock);
                        while(!gMailboxMapped)IOLockSleep(g.lock,&gMailboxMapped,THREAD_UNINT);
                        IOLockUnlock(g.lock);
                    }
                    const bool panelOff=(&native_legacy_panel_off &&
                        __atomic_load_n(&native_legacy_panel_off,__ATOMIC_ACQUIRE)!=0u);
                    IOSleep(panelOff?100u:1u);
                }
            }
            """
        )
        for name, initial in (("upstream", upstream_pub), ("legacy_v110", legacy_pub)):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                adreno_dir = root / "drivers" / "Adreno740"
                adreno_dir.mkdir(parents=True)
                (adreno_dir / "ShengGmu.c").write_text("/* [YUDI-GMU] stub */\n", encoding="utf-8")
                pub = adreno_dir / "NativeAdrenoPublish.cpp"
                pub.write_text(initial, encoding="utf-8")
                mod.patch_adreno_and_gmu(root)
                first = pub.read_text(encoding="utf-8")
                mod.patch_adreno_and_gmu(root)
                second = pub.read_text(encoding="utf-8")
                self.assertEqual(first, second, f"double-run must be idempotent for {name}")
                self.assertIn("const uint32_t standbyMs=yudiStandby?250u:100u;", first)
                self.assertIn("IOSleep(panelOff?standbyMs:1u);", first)
                self.assertLess(
                    first.index('PE_parse_boot_argn("yudi-standby"'),
                    first.index("for(;;)"),
                    f"boot-arg must be parsed once before loop ({name})",
                )

    def test_h4_touch_event_wait_battery_policy_and_cdc_burst_hold(self) -> None:
        touch = (REPO / "package/YudiTouchProbe.cpp").read_text(encoding="utf-8")
        panel_off_start = touch.index("if (&native_legacy_panel_off && __atomic_load_n(&native_legacy_panel_off, __ATOMIC_ACQUIRE) != 0)")
        panel_off_end = touch.index("if (irqArmed)", panel_off_start)
        panel_off_block = touch[panel_off_start:panel_off_end]
        self.assertIn("assert_wait_deadline((event_t)&gTouchIrqEvents, THREAD_UNINT, deadline);", panel_off_block)
        self.assertIn("clear_wait(current_thread(), THREAD_AWAKENED);", panel_off_block)
        self.assertIn("thread_block(THREAD_CONTINUE_NULL);", panel_off_block)
        self.assertNotIn("__atomic_load_n(&gTouchAliveCheckReq, __ATOMIC_ACQUIRE) != 0u", panel_off_block)
        self.assertIn(
            "if (__atomic_load_n(&native_legacy_panel_off, __ATOMIC_ACQUIRE) != 0 &&\n"
            "                __atomic_load_n(&gTouchAliveCheckReq, __ATOMIC_ACQUIRE) == 0u) {\n"
            "                seenIrq = __atomic_load_n(&gTouchIrqEvents, __ATOMIC_ACQUIRE);",
            panel_off_block,
        )
        self.assertNotIn("IOSleep(yudi_standby_pick_u32", panel_off_block)

        irq_armed_end = touch.index("// Adaptive polling:", panel_off_end)
        irq_armed_block = touch[panel_off_end:irq_armed_end]
        self.assertIn("__atomic_load_n(&gTouchIrqEvents, __ATOMIC_ACQUIRE) != seenIrq", irq_armed_block)
        self.assertIn("__atomic_load_n(&gTouchAliveCheckReq, __ATOMIC_ACQUIRE) != 0u", irq_armed_block)
        self.assertIn("__atomic_load_n(&gTouchReloadReq, __ATOMIC_ACQUIRE) != 0u", irq_armed_block)
        self.assertIn("seenIrq = __atomic_load_n(&gTouchIrqEvents, __ATOMIC_ACQUIRE);", irq_armed_block)

        batt = (REPO / "scripts/yudi_patches/battery_fastcharge.py").read_text(encoding="utf-8")
        self.assertIn('#include "YudiStandbyPolicy.h"', batt)
        self.assertIn("YUDI_SB_LEGACY_CHARGE_THERMAL_MS", batt)
        self.assertIn("YUDI_SB_OPT_CHARGE_THERMAL_MS", batt)
        self.assertNotIn('PE_parse_boot_argn("yudi-standby"', batt)

        cdc = (REPO / "package/YudiUsbCdc.cpp").read_text(encoding="utf-8")
        self.assertIn("panelOff && activeDtr && (burst > 0u || idleSpins < 20u)", cdc)

    def test_h5_ci_drv_patch_hash_covers_package_and_patcher(self) -> None:
        wf = (REPO / ".github/workflows/build-yudi-selfhosted.yml").read_text(encoding="utf-8")
        self.assertIn("adreno740-accelerator", wf)
        self.assertIn("*/tree/drivers/Adreno740", wf)
        m = re.search(r"DRV_PATCH_HASH=\$\(python3 - <<'PYDRVSTAMP'\n(.*?)\n\s*PYDRVSTAMP", wf, re.S)
        self.assertIsNotNone(m, "DRV_PATCH_HASH python snippet missing")
        snippet = textwrap.dedent(m.group(1))
        for expected in (
            "yudi-port-lab/package",
            "yudi-port-lab/scripts/patch_unixnu_sm8475.py",
            "yudi-port-lab/scripts/build-yudi-adreno730-kits.py",
            "yudi-port-lab/scripts/build-yudi-ath11k.py",
            "yudi-port-lab/scripts/patch_turnipmetal_a730.py",
            "yudi-port-lab/drivers/YudiAth11k",
        ):
            self.assertIn(expected, snippet)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "yudi-port-lab/package").mkdir(parents=True)
            (root / "yudi-port-lab/scripts/yudi_patches").mkdir(parents=True)
            (root / "yudi-port-lab/drivers/YudiAth11k").mkdir(parents=True)
            pol = root / "yudi-port-lab/package/YudiStandbyPolicy.h"
            patcher = root / "yudi-port-lab/scripts/patch_unixnu_sm8475.py"
            pol.write_text("v1\n", encoding="utf-8")
            patcher.write_text("p1\n", encoding="utf-8")
            h0 = subprocess.check_output(["python3", "-c", snippet], cwd=td, text=True).strip()
            pol.write_text("v2\n", encoding="utf-8")
            h1 = subprocess.check_output(["python3", "-c", snippet], cwd=td, text=True).strip()
            patcher.write_text("p2\n", encoding="utf-8")
            h2 = subprocess.check_output(["python3", "-c", snippet], cwd=td, text=True).strip()
            self.assertNotEqual(h0, h1, "DRV_PATCH_HASH must change when package/YudiStandbyPolicy.h changes")
            self.assertNotEqual(h1, h2, "DRV_PATCH_HASH must change when scripts/patch_unixnu_sm8475.py changes")

    def test_wake_latency_guards_unchanged(self) -> None:
        btn = (REPO / "scripts/yudi_patches/buttons.py").read_text(encoding="utf-8")
        self.assertIn("pOff ? 100ull : 50ull", btn)
        wifi = (REPO / "package/YudiWifiPlatform.cpp").read_text(encoding="utf-8")
        self.assertIn("YUDI_SB_LEGACY_WIFI_BURST_US", (REPO / "package/YudiStandbyPolicy.h").read_text())
        self.assertIn("trafficMoved ? 100u", wifi)
        esd = (REPO / "package/YudiPanelEsd.cpp").read_text(encoding="utf-8")
        self.assertIn("sheng_display_standby_notify", esd)
        self.assertIn("wait_awake", esd)


if __name__ == "__main__":
    unittest.main()

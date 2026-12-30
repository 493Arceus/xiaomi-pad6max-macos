#!/usr/bin/env python3
"""Host gates for the yudi built-in Goodix fingerprint / Touch ID stack."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


class TestYudiFingerprint(unittest.TestCase):
    def test_host_c_state_machine(self) -> None:
        src = REPO / "tests" / "yudi_fingerprint_host.c"
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "yudi_fingerprint_host"
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_board_facts_and_tz_boundary(self) -> None:
        hdr = (REPO / "package" / "YudiFingerprint.h").read_text(encoding="utf-8")
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        dts = (REPO / "installer" / "kernel" / "sm8475-xiaomi-yudi.dts").read_text(encoding="utf-8")
        self.assertIn('compatible = "goodix,fingerprint"', hdr)
        self.assertIn("ldoc9", hdr)
        self.assertIn("YUDI_FP_GPIO_IRQ        40u", hdr)
        self.assertIn("YUDI_FP_GPIO_RESET      41u", hdr)
        self.assertIn("gpio-reserved-ranges = <28 4>, <36 4>", dts)
        self.assertIn("TrustZone-owned SE/FP GPIOs", dts)
        self.assertNotIn("kFpcTaFirmware", probe)
        self.assertNotIn("/fpcsheng.mbn", probe)
        self.assertNotIn("0x00a80000", probe)
        self.assertNotIn("0x00a88000", probe)
        self.assertIn("fingerprint", probe)
        self.assertIn("sheng_fingerprint_probe", probe)
        self.assertIn("YUDI_FP_TA_STATUS_BLOCKED", probe)
        self.assertIn("ENODEV", probe)

    def test_p0_1_map_region_16k_page_alignment(self) -> None:
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        self.assertIn("#include <mach/vm_param.h>", probe)
        mr_start = probe.index("bool mapRegion(uint64_t phys, uint64_t length, Region &region)")
        mr_end = probe.index("uint32_t rd32(", mr_start)
        mr_body = probe[mr_start:mr_end]
        self.assertIn("PAGE_SIZE", mr_body)
        self.assertIn("const uint64_t off = phys & mask;", mr_body)
        self.assertIn("const uint64_t base = phys - off;", mr_body)
        self.assertIn("const uint64_t span = (length + off + mask) & ~mask;", mr_body)
        self.assertIn("IODeviceMemory::withRange(base, span)", mr_body)
        self.assertIn("getVirtualAddress() + off", mr_body)
        self.assertNotIn("IODeviceMemory::withRange(phys, length)", mr_body)

    def test_f1_tcs4_lock_retry_and_completion_poll(self) -> None:
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        self.assertNotIn("AppsSmmuLock tcsOwner;", probe)
        self.assertIn("sm8550_apps_smmu_lock", probe)
        self.assertIn("sm8550_apps_smmu_unlock", probe)
        self.assertIn("if (!tcsOwner.ready()) return -16;", probe)
        send_start = probe.index("auto send = [&](uint32_t address, uint32_t value) -> bool {")
        send_end = probe.index("if (enable) {", send_start)
        send_body = probe[send_start:send_end]
        self.assertIn("constexpr unsigned kTcs = 4u;", send_body)
        self.assertIn("hw->layout.tcs_stride * kTcs", send_body)
        self.assertIn("hw->layout.status", send_body)
        self.assertIn("hw->layout.cmd_data + 4u", send_body)
        self.assertIn("hw->layout.irq_status", send_body)
        self.assertIn("0x10100u", send_body)
        self.assertIn("IODelay(100)", send_body)
        # Pre-flight TCS 4 idle check strictly before qcom_rpmh_active_request
        pre_idle_idx = send_body.index("if (!preIdle) return false;")
        req_idx = send_body.index("qcom_rpmh_active_request(&hw->layout, kTcs")
        self.assertLess(pre_idle_idx, req_idx)
        # Completion poll strictly before idle-guarded qcom_rpmh_finish
        poll_idx = send_body.index("if (idle && (irqHit || (progressed && cmdDone)))")
        guard_idx = send_body.index("if ((rd32(hw->rsc.va, statusOff) & 1u) != 0u) {\n            const unsigned m = qcom_rpmh_finish(")
        self.assertLess(req_idx, poll_idx)
        self.assertLess(poll_idx, guard_idx)

    def test_f2_atomic_probe_guard_and_post_ready_mesa(self) -> None:
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        self.assertIn("__atomic_exchange_n(&started, 1u, __ATOMIC_ACQ_REL)", probe)
        self.assertIn('"fingerprint-mesa"', probe)
        run_idx = probe.index("yudi_fp_run(&io, &nextState, steps, n)")
        mesa_call_idx = probe.index("if (publishMesa != 0u) yudi_fingerprint_publish_mesa_node();")
        probe_fn_idx = probe.index('extern "C" void sheng_fingerprint_probe(void)')
        self.assertLess(run_idx, mesa_call_idx)
        self.assertLess(mesa_call_idx, probe_fn_idx)
        self.assertNotIn("yudi_fingerprint_publish_mesa_node();", probe[probe_fn_idx:])

    def test_f3_gpio_glitch_ctl_concurrency_and_sysctl(self) -> None:
        hdr = (REPO / "package" / "YudiFingerprint.h").read_text(encoding="utf-8")
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        stage = (REPO / "scripts" / "stage_yudi_device.py").read_text(encoding="utf-8")
        # Subtraction form in header
        self.assertIn("frame_len - YUDI_FP_CTL_REQ_HDR_BYTES != (size_t)payload_len", hdr)
        # GPIO 41 pre-rail clear strictly before OE
        clr_idx = probe.index("wr32(gFp.rst.va, 4, 0);")
        oe_idx = probe.index("wr32(gFp.rst.va, 0, 1u << 9);")
        self.assertLess(clr_idx, oe_idx)
        # fpCtlConnect / fpCtlSend / fpCtlGetOpt / yudi_fp_status_text hardening
        self.assertIn("if (unitinfo) *unitinfo = nullptr;", probe)
        self.assertIn("if (!m) return EINVAL;", probe)
        getopt_start = probe.index("errno_t fpCtlGetOpt(")
        setopt_start = probe.index("errno_t fpCtlSetOpt(")
        getopt_body = probe[getopt_start:setopt_start]
        self.assertIn("if (*len < sizeof(YudiFpCtlStatus)) return EMSGSIZE;", getopt_body)
        self.assertIn("gFp.cmdLock", getopt_body)
        self.assertIn("IOLockLock(lock)", getopt_body)
        self.assertIn("hwIrqRead(&gFp, &lvl)", getopt_body)
        self.assertIn("yudi_fp_observe_irq(&gFp.state", getopt_body)
        status_start = probe.index('extern "C" int yudi_fp_status_text(')
        status_body = probe[status_start:]
        self.assertIn("gFp.cmdLock", status_body)
        self.assertIn("YudiFpState snap{};", status_body)
        # sysctl kern.yudi_fingerprint in BOOT_DIAG_EXPORT_C
        self.assertIn("extern int yudi_fp_status_text(char *out, size_t cap) __attribute__((weak_import));", stage)
        self.assertIn("SYSCTL_PROC(_kern, OID_AUTO, yudi_fingerprint, CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_LOCKED", stage)

    def test_f6_ctl_getopt_xnu_panic_guard_and_irq_pulldown(self) -> None:
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        getopt_start = probe.index("errno_t fpCtlGetOpt(")
        setopt_start = probe.index("errno_t fpCtlSetOpt(")
        getopt_body = probe[getopt_start:setopt_start]
        # NULL-buffer size query returns 0 with *len = sizeof(YudiFpCtlStatus)
        self.assertIn("if (!data) {\n        *len = sizeof(YudiFpCtlStatus);\n        return 0;\n    }", getopt_body)
        # Short non-NULL buffer returns EMSGSIZE WITHOUT growing *len (prevents XNU _ctl_ctloutput panic)
        self.assertIn("if (*len < sizeof(YudiFpCtlStatus)) return EMSGSIZE;", getopt_body)
        self.assertNotIn("*len = sizeof(YudiFpCtlStatus);\n        return EMSGSIZE;", getopt_body)
        # GPIO 40 uses TLMM weak pull-down (GPIO_PULL=1) rather than floating input (0)
        self.assertIn("wr32(gFp.irq.va, 0, 1u);", probe)
        self.assertNotIn("wr32(gFp.irq.va, 0, 0);", probe)
        # IRQ IOLog is rate-limited
        self.assertIn("if (edge && (edges <= 8u || (edges & 63u) == 0u)) IOLog(", probe)

    def test_f4_standby_poller_coalescing(self) -> None:
        probe = (REPO / "package" / "YudiFingerprintProbe.cpp").read_text(encoding="utf-8")
        self.assertIn("#define YUDI_STANDBY_WITH_BOOTARG 1", probe)
        self.assertIn('#include "YudiStandbyPolicy.h"', probe)
        self.assertIn("native_legacy_panel_off", probe)
        self.assertIn("yudi_standby_pick_u32", probe)
        self.assertIn("YUDI_SB_LEGACY_TOUCH_MS", probe)
        self.assertIn("YUDI_SB_OPT_TOUCH_MS", probe)

    def test_f5_native_touchid_hygiene_and_docs(self) -> None:
        ntid = REPO / "drivers" / "NativeTouchID"
        self.assertFalse((ntid / "FingerprintBio.h").exists())
        self.assertFalse((ntid / "FingerprintDb.h").exists())
        policy = (ntid / "FingerprintPolicy.h").read_text(encoding="utf-8")
        daemon = (ntid / "sheng_biometricd.m").read_text(encoding="utf-8")
        readme = (ntid / "README.md").read_text(encoding="utf-8")
        doc = (REPO / "docs" / "FINGERPRINT_UNLOCK.md").read_text(encoding="utf-8")

        self.assertIn("/var/db/yudi-fp/owner_uid", policy)
        self.assertIn("/var/run/yudi-fp-operation.lock", policy)
        self.assertNotIn("sheng-fp", policy)

        self.assertIn("/private/var/db/yudi-touchid", daemon)
        self.assertIn("/var/db/yudi-fp/db.bin", daemon)
        self.assertIn("/var/db/yudi-fp/owner_uid", daemon)
        self.assertNotIn("/private/var/db/sheng-touchid", daemon)
        self.assertNotIn("/var/db/sheng-fp/", daemon)
        self.assertIn("info->sensor_id = 0u;", daemon)
        self.assertNotIn("0x1020", daemon)

        self.assertIn("yudi-biometricd", readme)
        self.assertIn("yudi_goodix_bridge.c", readme)
        self.assertNotIn("sheng_fpc_bridge.c", readme)
        self.assertNotIn("FingerprintBio.h", readme)
        self.assertNotIn("FingerprintDb.h", readme)
        self.assertIn("does NOT", readme)

        self.assertIn("kern.yudi_fingerprint", doc)
        self.assertIn("fingerprint-mesa=0", doc)

    def test_build_wires_probe_not_sheng_fpc(self) -> None:
        bld = (REPO / "scripts" / "build-yudi-legacy-display-27.py").read_text(encoding="utf-8")
        self.assertIn("YudiFingerprintProbe.cpp", bld)
        self.assertIn("sheng_fingerprint_probe", bld)
        self.assertIn("must not be staged on yudi", bld)
        self.assertNotIn("compile_cpp(KITS / 'FingerprintProbe.cpp'", bld)
        self.assertNotIn("/fpcsheng.mbn", bld)

    def test_default_boot_args_keep_fingerprint_off(self) -> None:
        deploy = (REPO / "scripts" / "deploy_yudi_kernel.py").read_text(encoding="utf-8")
        self.assertNotIn("fingerprint=1", deploy)
        self.assertNotIn("CONFIG_XNU_NATIVE_AES", deploy)

    def test_bridge_never_sets_match(self) -> None:
        bridge = (REPO / "drivers" / "NativeTouchID" / "yudi_goodix_bridge.c").read_text(encoding="utf-8")
        self.assertIn("if (matched) *matched = 0;", bridge)
        self.assertIn("never become a match", bridge)
        self.assertNotIn("fpcsheng", bridge)
        self.assertNotIn("*matched = 1", bridge)

    def test_native_touchid_is_biometrickit_daemon(self) -> None:
        daemon = (REPO / "drivers" / "NativeTouchID" / "sheng_biometricd.m").read_text(encoding="utf-8")
        readme = (REPO / "drivers" / "NativeTouchID" / "README.md").read_text(encoding="utf-8")
        self.assertIn("BiometricKitXPCServer", daemon)
        self.assertIn("/usr/libexec/biometrickitd", readme)
        self.assertIn("YudiFingerprint.h", daemon)
        build = (REPO / "scripts" / "build-yudi-fingerprint-app.py").read_text(encoding="utf-8")
        self.assertIn("yudi_goodix_bridge.c", build)
        self.assertNotIn("sheng_fpc_bridge.c", build)

    @unittest.skipUnless(sys.platform == "darwin", "macOS-only clang + 16K codesign verification")
    def test_macos_build_yudi_fingerprint_app_arm64e_and_arm64(self) -> None:
        script = REPO / "scripts" / "build-yudi-fingerprint-app.py"
        for arch in ("arm64e", "arm64"):
            with tempfile.TemporaryDirectory() as td:
                env = os.environ.copy()
                env["YUDI_FP_ARCH"] = arch
                env["UNIXNU_PAGE_SIZE"] = "16384"
                subprocess.run([sys.executable, str(script), td], env=env, check=True)
                binary = Path(td) / "yudi-biometricd"
                self.assertTrue(binary.is_file())
                self.assertTrue((Path(td) / "SHA256SUMS").is_file())
                subprocess.run(["codesign", "--verify", "--strict", str(binary)], check=True)

    @unittest.skipUnless(sys.platform == "darwin", "macOS kern_control headers required for yudi_goodix_bridge.c")
    def test_goodix_bridge_live_fail_closed_harness(self) -> None:
        bridge = REPO / "drivers" / "NativeTouchID" / "yudi_goodix_bridge.c"
        harness_c = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "sheng_fpc_bridge.h"

int main(void) {
    sheng_fpc_client c;
    memset(&c, 0, sizeof(c));
    c.fd = -1;
    c.lock_fd = -1;

    int32_t ta = 0;
    uint32_t u32 = 99u;
    uint32_t matched_fid = 77u;
    uint32_t matched = 1u;
    int updated = 1;
    int lost = 1;
    sheng_fpc_fid fids[4];
    sheng_fpc_acm_match acm;
    memset(&acm, 0, sizeof(acm));

    assert(sheng_fpc_open(NULL, NULL) == -1);
    assert(sheng_fpc_save_db(&c) == -1);
    assert(sheng_fpc_prepare_sensor(&c) == -1);
    assert(sheng_fpc_ensure_ready(&c) == -1);
    assert(c.ready == 0);

    ta = 0;
    assert(sheng_fpc_capture_image(&c, &ta) == -1);
    assert(ta == -19);

    ta = 0;
    assert(sheng_fpc_wait_finger_ex(&c, 10, 5, NULL, NULL, &ta) == -1);
    assert(sheng_fpc_wait_touch_ex(&c, 10, 5, NULL, NULL, &ta) == -1);
    assert(sheng_fpc_wait_touch(&c, 10, &ta) == -1);
    assert(sheng_fpc_check_lost(&c, &lost, &ta) == -1);
    assert(lost == 0);
    assert(sheng_fpc_wait_release(&c, 10) == 1);

    ta = 0;
    assert(sheng_fpc_prepare_enroll(&c, &ta) == -1);
    assert(ta == -19);

    ta = 0; u32 = 99u;
    assert(sheng_fpc_enroll_step(&c, &u32, &ta) == -1);
    assert(u32 == 0u && ta == -19);

    ta = 0; u32 = 99u;
    assert(sheng_fpc_end_enroll(&c, &u32, &ta) == -1);
    assert(u32 == 0u && ta == -19);

    ta = 0; u32 = 99u;
    assert(sheng_fpc_begin_identify(&c, &u32, &ta) == -1);
    assert(u32 == 0u && ta == -19);

    ta = 0; matched_fid = 77u; matched = 1u;
    assert(sheng_fpc_identify(&c, &matched_fid, &matched, &ta) == -1);
    assert(matched_fid == 0u && matched == 0u && ta == -19);

    updated = 1;
    assert(sheng_fpc_identify_update(&c, &updated) == -1);
    assert(updated == 0);

    ta = 0; u32 = 99u;
    assert(sheng_fpc_list(&c, fids, 4, &u32, &ta) == -1);
    assert(u32 == 0u && ta == -19);

    ta = 0;
    assert(sheng_fpc_delete(&c, 1u, &ta) == -1);
    assert(ta == -19);

    assert(sheng_fpc_arm_bio_unlock(&c) == -1);
    assert(sheng_fpc_add_acm_match(&c, &acm) == -1);

    assert(sheng_fpc_cancel(&c) == 0);
    sheng_fpc_unlock(&c);
    sheng_fpc_close(&c);

    puts("yudi_goodix_bridge_host: PASS");
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            harness_src = Path(td) / "bridge_harness.c"
            harness_exe = Path(td) / "bridge_harness"
            harness_src.write_text(harness_c, encoding="utf-8")
            subprocess.run(
                [
                    "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                    "-I", str(REPO / "package"),
                    "-I", str(REPO / "drivers" / "NativeTouchID"),
                    str(bridge), str(harness_src),
                    "-o", str(harness_exe),
                ],
                check=True,
            )
            subprocess.run([str(harness_exe)], check=True)


if __name__ == "__main__":
    unittest.main()

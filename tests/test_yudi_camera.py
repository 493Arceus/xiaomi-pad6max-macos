#!/usr/bin/env python3
"""Host tests for yudi SM8475 camera topology, fail-closed probe, and frame path."""
from __future__ import annotations

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOPOLOGY_H = REPO / "package" / "YudiCamTopology.h"
PROBE_CPP = REPO / "package" / "YudiCameraProbe.cpp"
UVC_CPP = REPO / "package" / "ShengVirtualUvc.cpp"
UVC_PROTO = REPO / "package" / "ShengUvcProto.h"
CAM_PY = REPO / "scripts" / "yudi_patches" / "camera.py"
STAGE_PY = REPO / "scripts" / "stage_yudi_device.py"
SENSOR_H = REPO / "package" / "YudiCamSensorTables.h"
ISP_C = REPO / "package" / "YudiCamIsp.c"
BOARD_DTS = REPO / "configs" / "yudi-macos-26C5035r.dts"


def _header_defines(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in re.findall(r"#define\s+(YUDI_CAM_[A-Z0-9_]+)\s+(\S+)", text):
        out[name] = value.rstrip("ULul")
    return out


class TestYudiCameraTopology(unittest.TestCase):
    def test_topology_header_matches_stock_yudi_dts(self) -> None:
        defs = _header_defines(TOPOLOGY_H.read_text(encoding="utf-8"))
        expected = {
            "YUDI_CAM_PA_CAMCC": "0x0ADE0000",
            "YUDI_CAM_PA_TITAN_TOP_GDSCR": "0x0ADF31DC",
            "YUDI_CAM_OFF_TITAN_TOP_GDSCR": "0x000131DC",
            "YUDI_CAM_PA_CCI0": "0x0AC15000",
            "YUDI_CAM_PA_CCI1": "0x0AC16000",
            "YUDI_CAM_SPI_CCI0": "460",
            "YUDI_CAM_SPI_CCI1": "271",
            "YUDI_CAM_PA_CSIPHY1": "0x0ACE6000",
            "YUDI_CAM_PA_CSIPHY2": "0x0ACE8000",
            "YUDI_CAM_PA_CSIPHY3": "0x0ACEA000",
            "YUDI_CAM_SPI_CSIPHY1": "478",
            "YUDI_CAM_SPI_CSIPHY2": "479",
            "YUDI_CAM_SPI_CSIPHY3": "448",
            "YUDI_CAM_PA_CSID_LITE0": "0x0ACC6000",
            "YUDI_CAM_PA_VFE_LITE0": "0x0ACC7000",
            "YUDI_CAM_PA_CSID_LITE1": "0x0ACCA000",
            "YUDI_CAM_PA_VFE_LITE1": "0x0ACCB000",
            "YUDI_CAM_SZ_VFE_LITE": "0x00001800",
            "YUDI_CAM_SPI_CSID_LITE1": "359",
            "YUDI_CAM_SPI_VFE_LITE1": "360",
            "YUDI_CAM_MCLK_HZ": "19200000",
            "YUDI_CAM_GPIO_MCLK2": "102",
            "YUDI_CAM_GPIO_MCLK5": "105",
            "YUDI_CAM_GPIO_RST_REAR": "126",
            "YUDI_CAM_GPIO_RST_FRONT": "127",
            "YUDI_CAM_GPIO_RST_DEPTH": "24",
            "YUDI_CAM_GPIO_REAR_AVDD": "52",
            "YUDI_CAM_GPIO_REAR_DVDD": "85",
            "YUDI_CAM_GPIO_FRONT_AVDD": "119",
            "YUDI_CAM_GPIO_FRONT_DVDD": "74",
            "YUDI_CAM_GPIO_DEPTH_AVDD": "118",
            "YUDI_CAM_FRONT_CHIP_ID": "0x0596",
            "YUDI_CAM_REAR_CHIP_ID": "0x38E1",
            "YUDI_CAM_DEPTH_I2C_ADDR7": "0x36",
            "YUDI_CAM_DEPTH_CHIP_ID": "0xEB52",
            "YUDI_CAM_FRONT_CSIPHY": "2",
            "YUDI_CAM_REAR_CSIPHY": "3",
            "YUDI_CAM_DEPTH_CSIPHY": "1",
            "YUDI_CAM_FRONT_CCI_MASTER": "0",
            "YUDI_CAM_REAR_CCI_MASTER": "1",
        }
        for key, value in expected.items():
            self.assertEqual(defs.get(key), value, key)

        self.assertEqual(int(defs["YUDI_CAM_PA_CSID_LITE0"], 16) + 0x1000,
                         int(defs["YUDI_CAM_PA_VFE_LITE0"], 16))
        self.assertEqual(int(defs["YUDI_CAM_PA_CSID_LITE1"], 16) + 0x1000,
                         int(defs["YUDI_CAM_PA_VFE_LITE1"], 16))
        self.assertEqual(int(defs["YUDI_CAM_PA_CAMCC"], 16) + int(defs["YUDI_CAM_OFF_TITAN_TOP_GDSCR"], 16),
                         int(defs["YUDI_CAM_PA_TITAN_TOP_GDSCR"], 16))

    def test_board_dts_records_verified_camera_nodes(self) -> None:
        dts = BOARD_DTS.read_text(encoding="utf-8")
        for token in (
            "camcc@ade0000",
            "cci@ac15000",
            "cci@ac16000",
            "csiphy@ace6000",
            "csiphy@ace8000",
            "csiphy@acea000",
            "csid-lite@acc6000",
            "ife-lite@acc7000",
            "csid-lite@acca000",
            "ife-lite@accb000",
            "interrupts = <0 479 1>",
            "interrupts = <0 448 1>",
            "interrupts = <0 359 1>",
        ):
            self.assertIn(token, dts)

    def test_patch_tables_use_yudi_not_sheng_addresses(self) -> None:
        cam = CAM_PY.read_text(encoding="utf-8")
        self.assertIn('shutil.copy2(kits_dir / "YudiCamTopology.h"', cam)
        self.assertIn("0x0ACE8000ULL /* SM8475 CSIPHY2 (Front IMX596) */", cam)
        self.assertIn("#define SM8550_CAM_SPI_CSIPHY4       479U /* SM8475 CSIPHY2 */", cam)
        self.assertIn("#define CAMCC_TITAN_TOP_GDSCR        0x131DCU", cam)
        self.assertIn("#define CAMCC_MCLK4_RCGR             0x1508CU /* SM8475 MCLK5 (Front IMX596) */", cam)
        self.assertIn("#define CAMCC_CSIPHY4_CBCR           0x15140U /* SM8475 CSIPHY2_CBCR */", cam)
        self.assertIn("YUDI_CAM_GPIO_CCI0_0_SDA     110U", cam)
        self.assertIn("0x0596U", cam)
        self.assertIn("0x38E1U", cam)
        self.assertNotIn("out->rear_probed  = 1u;", cam)
        self.assertNotIn("out->front_probed = 1u;", cam)
        self.assertIn("out->rear_probed  = 0u;", cam)
        self.assertIn("out->front_probed = 0u;", cam)
        self.assertNotIn("0x0ACEC000ULL /* SM8475", cam)

    def test_sensor_tables_keep_imx596_and_s5kjn1_ids(self) -> None:
        tables = SENSOR_H.read_text(encoding="utf-8")
        self.assertIn("kImx596InitRegs[364]", tables)
        self.assertIn("kImx596Mode2592x1472Regs[75]", tables)
        self.assertIn("kS5kjn1InitRegs[36]", tables)
        self.assertIn("kS5kjn1Mode4080x2296Regs[277]", tables)
        self.assertIn("{ 0x034CU, 0x000AU, 1U }", tables)  # IMX596 2592
        self.assertIn("{ 0x034EU, 0x0005U, 1U }", tables)  # IMX596 1472
        self.assertIn("{ 0x034CU, 0x0FF0U, 2U }", tables)  # S5KJN1 4080
        self.assertIn("{ 0x034EU, 0x08F8U, 2U }", tables)  # S5KJN1 2296

    def test_probe_and_uvc_fail_closed(self) -> None:
        probe = PROBE_CPP.read_text(encoding="utf-8")
        self.assertIn("qcom_camera_probe()", probe)
        self.assertIn("sheng_uvc_start()", probe)
        self.assertIn("refusing UVC publish", probe)
        self.assertIn("YUDI_CAM_FRONT_CHIP_ID", probe)
        self.assertNotIn("publish Virtual UVC Front/Rear immediately", probe)

        uvc = UVC_CPP.read_text(encoding="utf-8")
        self.assertNotIn("fillNeutralBlackYuy2", uvc)
        self.assertIn("refusing synthetic frame", uvc)
        self.assertIn("kIOReturnUnderrun", uvc)
        self.assertIn("IMX596", uvc)
        self.assertIn("YUDI_CAM_FRONT_CHIP_ID", uvc)
        self.assertIn("YUDI_CAM_REAR_CHIP_ID", uvc)

        proto = UVC_PROTO.read_text(encoding="utf-8")
        self.assertIn("Sony IMX596", proto)
        self.assertIn("CSIPHY2", proto)

    def test_host_c_topology_and_frame_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "cam_topology_test.c"
            exe = Path(td) / "cam_topology_test"
            src.write_text(
                r'''
                #include <assert.h>
                #include "YudiCamTopology.h"
                int main(void) {
                    assert(YUDI_CAM_PA_CAMCC == 0x0ADE0000ULL);
                    assert(YUDI_CAM_PA_TITAN_TOP_GDSCR == YUDI_CAM_PA_CAMCC + YUDI_CAM_OFF_TITAN_TOP_GDSCR);
                    assert(YUDI_CAM_PA_VFE_LITE1 == YUDI_CAM_PA_CSID_LITE1 + 0x1000ULL);
                    assert(YUDI_CAM_FRONT_CSIPHY == 2U);
                    assert(YUDI_CAM_REAR_CSIPHY == 3U);
                    assert(YUDI_CAM_DEPTH_CSIPHY == 1U);
                    assert(YUDI_CAM_FRONT_CHIP_ID == 0x0596U);
                    assert(YUDI_CAM_REAR_CHIP_ID == 0x38E1U);
                    assert(YUDI_CAM_SZ_VFE_LITE == 0x00001800U);
                    assert(YUDI_CAM_DEPTH_I2C_ADDR7 == 0x36U);
                    assert(YUDI_CAM_DEPTH_CHIP_ID == 0xEB52U);
                    assert(yudi_cam_sensor_id_ok(0x0596U, YUDI_CAM_FRONT_CHIP_ID) == 0);
                    assert(yudi_cam_sensor_id_ok(0x563244U, YUDI_CAM_FRONT_CHIP_ID) == -1);
                    return 0;
                }
                ''',
                encoding="utf-8",
            )
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                 "-I", str(REPO / "package"), str(src), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_host_c_isp_rejects_short_stride_and_emits_yuy2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "QcomCamIsp.h").write_text(
                "#ifndef QCOM_CAM_ISP_H\n#define QCOM_CAM_ISP_H\n"
                "#include <stddef.h>\n#include <stdint.h>\n"
                "#define QCOM_CAM_RO_DATA\n"
                "typedef enum { QCOM_CAM_BAYER_RGGB=0, QCOM_CAM_BAYER_GRBG=1, "
                "QCOM_CAM_BAYER_GBRG=2, QCOM_CAM_BAYER_BGGR=3 } QcomCamBayerFmt;\n"
                "int qcom_cam_debayer_raw10_to_yuy2(const uint8_t *raw, uint32_t rw, uint32_t rh, "
                "uint32_t rs, QcomCamBayerFmt fmt, uint8_t *dst, uint32_t dw, uint32_t dh);\n"
                "#endif\n",
                encoding="utf-8",
            )
            src = tdp / "isp_test.c"
            exe = tdp / "isp_test"
            src.write_text(
                r'''
                #include <assert.h>
                #include <stdint.h>
                #include <string.h>
                #include "QcomCamIsp.h"
                int main(void) {
                    uint8_t raw[4 * 5 * 4];
                    uint8_t yuy2[8 * 4 * 2];
                    memset(raw, 0x80, sizeof(raw));
                    memset(yuy2, 0, sizeof(yuy2));
                    assert(qcom_cam_debayer_raw10_to_yuy2(raw, 16, 4, 4, QCOM_CAM_BAYER_BGGR,
                                                          yuy2, 8, 4) == -2);
                    assert(qcom_cam_debayer_raw10_to_yuy2(raw, 16, 4, 20, QCOM_CAM_BAYER_BGGR,
                                                          yuy2, 8, 4) == 0);
                    int nonzero = 0;
                    for (unsigned i = 0; i < sizeof(yuy2); ++i) nonzero |= yuy2[i];
                    assert(nonzero != 0);
                    return 0;
                }
                ''',
                encoding="utf-8",
            )
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                 "-I", str(tdp), str(ISP_C), str(src), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_stage_yudi_device_wires_readonly_kern_yudi_camera_sysctl(self) -> None:
        stage = STAGE_PY.read_text(encoding="utf-8")
        self.assertIn(
            "extern int yudi_camera_status_text(char *out, size_t cap) __attribute__((weak_import));",
            stage,
        )
        self.assertIn(
            "SYSCTL_PROC(_kern, OID_AUTO, yudi_camera, CTLTYPE_STRING | CTLFLAG_RD | CTLFLAG_LOCKED,",
            stage,
        )
        self.assertIn("yudi_camera_sysctl", stage)

    def test_host_cpp_real_probe_c1_and_c5_status_text(self) -> None:
        """Compile and run REAL package/YudiCameraProbe.cpp with host stubs for C1 & C5."""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "IOKit").mkdir()
            (tdp / "kern").mkdir()
            (tdp / "pexpert").mkdir()

            (tdp / "IOKit" / "IOLib.h").write_text(
                "#ifndef STUB_IOLIB_H\n#define STUB_IOLIB_H\n"
                "#include <stdint.h>\n#include <stddef.h>\n#include <stdio.h>\n"
                "#ifdef __cplusplus\nextern \"C\" {\n#endif\n"
                "void IOLog(const char *fmt, ...);\n"
                "void IOSleep(unsigned ms);\n"
                "#ifdef __cplusplus\n}\n#endif\n"
                "#endif\n",
                encoding="utf-8",
            )
            (tdp / "kern" / "thread.h").write_text(
                "#ifndef STUB_THREAD_H\n#define STUB_THREAD_H\n"
                "#include <stdint.h>\n"
                "typedef int wait_result_t;\n"
                "typedef int kern_return_t;\n"
                "typedef void *thread_t;\n"
                "typedef void (*thread_continue_t)(void *, wait_result_t);\n"
                "#define KERN_SUCCESS 0\n"
                "#define KERN_FAILURE 5\n"
                "#ifdef __cplusplus\nextern \"C\" {\n#endif\n"
                "kern_return_t kernel_thread_start(thread_continue_t fn, void *arg, thread_t *out);\n"
                "void thread_deallocate(thread_t t);\n"
                "thread_t current_thread(void);\n"
                "void thread_terminate(thread_t t);\n"
                "#ifdef __cplusplus\n}\n#endif\n"
                "#endif\n",
                encoding="utf-8",
            )
            (tdp / "pexpert" / "pexpert.h").write_text(
                "#ifndef STUB_PEXPERT_H\n#define STUB_PEXPERT_H\n"
                "#ifdef __cplusplus\nextern \"C\" {\n#endif\n"
                "int PE_parse_boot_argn(const char *arg_string, void *arg_ptr, int max_len);\n"
                "#ifdef __cplusplus\n}\n#endif\n"
                "#endif\n",
                encoding="utf-8",
            )
            (tdp / "QcomCameraDarwin.h").write_text(
                "#ifndef STUB_QCOM_CAM_DARWIN_H\n#define STUB_QCOM_CAM_DARWIN_H\n"
                "#include <stdint.h>\n"
                "#ifdef __cplusplus\nextern \"C\" {\n#endif\n"
                "typedef struct QcomCameraInfo {\n"
                "    uint32_t powered_up, sensors_awake, smmu_cb, cci0_ver, cci1_ver;\n"
                "    uint32_t rear_probed, rear_chip_id, rear_probe_err;\n"
                "    uint32_t front_probed, front_chip_id, front_probe_err;\n"
                "    uint32_t depth_probed, depth_chip_id;\n"
                "    uint32_t rear_frames, front_frames, rear_isr_count, front_isr_count;\n"
                "    uint32_t rear_streaming, front_streaming;\n"
                "    int32_t  bringup_error;\n"
                "} QcomCameraInfo;\n"
                "extern volatile int32_t native_camera_stats[16];\n"
                "int qcom_camera_prepare_smmu_only(void);\n"
                "int qcom_camera_probe(void);\n"
                "void qcom_camera_get_info(QcomCameraInfo *out);\n"
                "#ifdef __cplusplus\n}\n#endif\n"
                "#endif\n",
                encoding="utf-8",
            )

            harness = tdp / "probe_harness.cpp"
            harness.write_text(
                r'''
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <kern/thread.h>
#include "QcomCameraDarwin.h"
#include "YudiCamTopology.h"

extern "C" {
volatile int32_t native_camera_stats[16];
void sheng_camera_probe(void);
int yudi_camera_status_text(char *out, size_t cap);

static int gHasCamArg = 0;
static unsigned gCamArgVal = 0;
static int gHasLazyArg = 0;
static unsigned gLazyArgVal = 1;
static int gFailThreadStart = 0;
static int gThreadStarts = 0;
static int gSmmuRc = 0;
static int gSmmuCalls = 0;
static int gProbeRc = 0;
static int gProbeCalls = 0;
static int gUvcStarts = 0;
static int gThreadTerms = 0;
static QcomCameraInfo gInfo{};

void IOLog(const char *, ...) {}
void IOSleep(unsigned) {}
void thread_deallocate(thread_t) {}
thread_t current_thread(void) { return reinterpret_cast<thread_t>(0x1); }
void thread_terminate(thread_t) { gThreadTerms++; }

int PE_parse_boot_argn(const char *name, void *ptr, int max_len) {
    if (strcmp(name, "cam") == 0 && gHasCamArg && max_len >= (int)sizeof(unsigned)) {
        *static_cast<unsigned *>(ptr) = gCamArgVal;
        return 1;
    }
    if (strcmp(name, "cam-lazy") == 0 && gHasLazyArg && max_len >= (int)sizeof(unsigned)) {
        *static_cast<unsigned *>(ptr) = gLazyArgVal;
        return 1;
    }
    return 0;
}

kern_return_t kernel_thread_start(thread_continue_t fn, void *arg, thread_t *out) {
    gThreadStarts++;
    if (gFailThreadStart) return KERN_FAILURE;
    if (out) *out = reinterpret_cast<thread_t>(0x2);
    fn(arg, 0);
    return KERN_SUCCESS;
}

int qcom_camera_prepare_smmu_only(void) { gSmmuCalls++; return gSmmuRc; }
int qcom_camera_probe(void) { gProbeCalls++; return gProbeRc; }
void qcom_camera_get_info(QcomCameraInfo *out) { *out = gInfo; }
void sheng_uvc_start(void) { gUvcStarts++; }
size_t sheng_uvc_report(char *dst, size_t cap) {
    if (!dst || !cap) return 0;
    int n = snprintf(dst, cap, "uvc: stage=11 bulk=4 frames=2 underruns=0\n");
    return n > 0 ? ((size_t)n < cap ? (size_t)n : cap - 1u) : 0u;
}
}

static void check_status_buffers(void) {
    /* cap=0 must not touch buffer or return nonzero */
    char guard[32];
    memset(guard, 0x5A, sizeof(guard));
    assert(yudi_camera_status_text(guard, 0) == 0);
    assert((unsigned char)guard[0] == 0x5Au);

    /* cap=1 writes only NUL and leaves canary untouched */
    memset(guard, 0x5A, sizeof(guard));
    assert(yudi_camera_status_text(guard, 1) == 0);
    assert(guard[0] == '\0');
    assert((unsigned char)guard[1] == 0x5Au);

    /* cap=16 truncates cleanly, NUL-terminates, and leaves canary untouched */
    memset(guard, 0x5A, sizeof(guard));
    int n16 = yudi_camera_status_text(guard, 16);
    assert(n16 == 15);
    assert(guard[15] == '\0');
    assert((unsigned char)guard[16] == 0x5Au);

    /* Full buffer contains expected fields */
    char full[512];
    memset(full, 0x5A, sizeof(full));
    int nf = yudi_camera_status_text(full, sizeof(full));
    assert(nf > 0 && (size_t)nf < sizeof(full));
    assert(strstr(full, "enabled=") != nullptr);
    assert(strstr(full, "stage=") != nullptr);
    assert(strstr(full, "uvc: stage=11") != nullptr);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const char *mode = argv[1];
    if (strcmp(mode, "omitted") == 0) {
        gHasCamArg = 0;
        sheng_camera_probe();
        assert(gThreadStarts == 0 && gSmmuCalls == 0 && gProbeCalls == 0 && gUvcStarts == 0);
        char buf[512];
        int n = yudi_camera_status_text(buf, sizeof(buf));
        assert(n > 0 && strstr(buf, "enabled=0 stage=0") != nullptr);
        check_status_buffers();
    } else if (strcmp(mode, "cam0") == 0) {
        gHasCamArg = 1; gCamArgVal = 0;
        sheng_camera_probe();
        assert(gThreadStarts == 0 && gUvcStarts == 0);
        check_status_buffers();
    } else if (strcmp(mode, "rollback_and_single_start") == 0) {
        gHasCamArg = 1; gCamArgVal = 1;
        gFailThreadStart = 1;
        sheng_camera_probe();
        assert(gThreadStarts == 1 && gUvcStarts == 0);
        /* Because kernel_thread_start failed, single-start latch rolled back to 0 */
        gFailThreadStart = 0;
        gInfo.front_probed = 1; gInfo.front_chip_id = YUDI_CAM_FRONT_CHIP_ID;
        gInfo.rear_probed = 1; gInfo.rear_chip_id = YUDI_CAM_REAR_CHIP_ID;
        sheng_camera_probe();
        assert(gThreadStarts == 2 && gSmmuCalls == 1 && gProbeCalls == 1 && gUvcStarts == 1);
        /* Duplicate call must be a no-op */
        sheng_camera_probe();
        assert(gThreadStarts == 2 && gUvcStarts == 1);
    } else if (strcmp(mode, "wrong_ids") == 0) {
        gHasCamArg = 1; gCamArgVal = 1;
        gInfo.front_probed = 1; gInfo.front_chip_id = 0x563244U;
        gInfo.rear_probed = 1; gInfo.rear_chip_id = 0x0000U;
        sheng_camera_probe();
        assert(gProbeCalls == 1 && gUvcStarts == 0 && gThreadTerms == 1);
        native_camera_stats[0] = 2;
        native_camera_stats[2] = 1; native_camera_stats[3] = 0x0000;
        native_camera_stats[5] = 1; native_camera_stats[6] = 0x563244;
        char buf[512];
        int n = yudi_camera_status_text(buf, sizeof(buf));
        assert(n > 0 && strstr(buf, "front=1(ok=0 id=0x563244") != nullptr);
        assert(strstr(buf, "rear=1(ok=0 id=0x0") != nullptr);
    } else if (strcmp(mode, "partial_1_of_2") == 0) {
        gHasCamArg = 1; gCamArgVal = 1;
        gInfo.front_probed = 1; gInfo.front_chip_id = YUDI_CAM_FRONT_CHIP_ID;
        gInfo.rear_probed = 1; gInfo.rear_chip_id = 0xFFFFU;
        sheng_camera_probe();
        assert(gProbeCalls == 1 && gUvcStarts == 1 && gThreadTerms == 1);
        native_camera_stats[0] = 2;
        native_camera_stats[2] = 1; native_camera_stats[3] = 0xFFFF;
        native_camera_stats[5] = 1; native_camera_stats[6] = YUDI_CAM_FRONT_CHIP_ID;
        char buf[512];
        int n = yudi_camera_status_text(buf, sizeof(buf));
        assert(n > 0 && strstr(buf, "enabled=1 stage=2") != nullptr);
        assert(strstr(buf, "front=1(ok=1 id=0x596") != nullptr);
        assert(strstr(buf, "rear=1(ok=0 id=0xffff") != nullptr);
    } else if (strcmp(mode, "smmu_fail") == 0) {
        gHasCamArg = 1; gCamArgVal = 1;
        gSmmuRc = -5;
        sheng_camera_probe();
        assert(gSmmuCalls == 1 && gProbeCalls == 0 && gUvcStarts == 0 && gThreadTerms == 1);
    } else if (strcmp(mode, "probe_fail") == 0) {
        gHasCamArg = 1; gCamArgVal = 1;
        gProbeRc = -11;
        sheng_camera_probe();
        assert(gSmmuCalls == 1 && gProbeCalls == 1 && gUvcStarts == 0 && gThreadTerms == 1);
    } else {
        return 2;
    }
    return 0;
}
''',
                encoding="utf-8",
            )
            exe = tdp / "probe_harness"
            subprocess.run(
                [
                    "c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                    "-DXNU_TARGET_OS_OSX=1",
                    "-I", str(tdp), "-I", str(REPO / "package"),
                    str(PROBE_CPP), str(harness), "-o", str(exe),
                ],
                check=True,
            )
            for mode in (
                "omitted",
                "cam0",
                "rollback_and_single_start",
                "wrong_ids",
                "partial_1_of_2",
                "smmu_fail",
                "probe_fail",
            ):
                subprocess.run([str(exe), mode], check=True)

    def test_host_c_c3_rpmh_tcs_stale_completion_and_smmu_lock_retry(self) -> None:
        """Compile and run the exact C3 patched TCS & opsSmmuLock logic from camera.py."""
        import sys

        scripts_dir = str(REPO / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from yudi_patches import camera as mod

        tcs_body = None
        for _, repl in mod.CAM_HW_C_REPLS:
            if "if (!idle || !cmd_done) progressed = 1;" in repl:
                tcs_body = repl
                break
        self.assertIsNotNone(tcs_body, "C3 TCS replacement missing from CAM_HW_C_REPLS")

        smmu_lock_fn = None
        for _, repl in mod.CAM_DARWIN_CPP_REPLS:
            if "int opsSmmuLock(void *)" in repl and "attempt < 200u" in repl:
                smmu_lock_fn = repl
                break
        self.assertIsNotNone(smmu_lock_fn, "C3 opsSmmuLock replacement missing from CAM_DARWIN_CPP_REPLS")

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            tcs_src = tdp / "tcs_test.c"
            tcs_exe = tdp / "tcs_test"
            tcs_src.write_text(
                r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>

#define QCOM_CAM_REG_APPS_RSC 0

typedef struct { int mode; uint32_t polls; uint32_t irq_en; uint32_t stat; uint32_t cstat;
                 uint32_t irq_st; uint32_t ctrl_writes; uint32_t cmden_writes;
                 uint32_t last_ctrl; uint32_t last_cmden; int triggered; } MockRsc;

typedef struct { MockRsc *rsc; } QcomCamOps;

static uint32_t rd32(const QcomCamOps *ops, int reg, uint32_t off) {
    (void)reg;
    MockRsc *r = ops->rsc;
    const uint32_t top = 0x0D00U;
    const uint32_t base = top + 672U * 4U;
    if (off == 0U) return (3U << 16); /* drv_major = 3 */
    if (off == top + 0x00U) return r->irq_en;
    if (off == top + 0x04U) return r->irq_st;
    if (off == base + 0x24U) return r->last_ctrl;
    if (off == base + 0x28U) return r->stat;
    if (off == base + 0x40U) return r->cstat;
    return 0U;
}

static void wr32(const QcomCamOps *ops, int reg, uint32_t off, uint32_t val) {
    (void)reg;
    MockRsc *r = ops->rsc;
    const uint32_t top = 0x0D00U;
    const uint32_t base = top + 672U * 4U;
    if (off == top + 0x00U) { r->irq_en = val; return; }
    if (off == top + 0x08U) { r->irq_st &= ~val; return; }
    if (off == base + 0x24U) {
        r->last_ctrl = val;
        if (r->triggered) r->ctrl_writes++;
        if ((val & ((1U << 24) | (1U << 16))) == ((1U << 24) | (1U << 16))) {
            r->triggered = 1;
            if (r->mode == 2) {
                /* Busy until timeout */
                r->stat = 0U;
                r->cstat = 0U;
            }
        }
        return;
    }
    if (off == base + 0x2CU) {
        r->last_cmden = val;
        if (r->triggered) r->cmden_writes++;
        return;
    }
}

static void uwait(const QcomCamOps *ops, uint32_t us) {
    (void)us;
    MockRsc *r = ops->rsc;
    r->polls++;
    if (r->mode == 1) {
        /* Progress on poll 1 (busy + cleared), then complete on poll 2 */
        if (r->polls == 1U) { r->stat = 0U; r->cstat = 0U; }
        else if (r->polls == 2U) { r->stat = 1U; r->cstat = 0x10100U; }
    }
}

static int run_tcs(const QcomCamOps *ops, uint32_t tcs_idx, uint32_t addr, uint32_t data) {
    int acked = 0;
    const uint32_t drv_major = (rd32(ops, QCOM_CAM_REG_APPS_RSC, 0U) >> 16) & 0xFFU;
    const uint32_t tcs_bit   = (1U << (tcs_idx & 31U));
    const uint32_t top       = 0x0D00U;
    const uint32_t base      = top + 672U * tcs_idx;
    const uint32_t irqst     = 0x04U;
    const uint32_t irqclr    = 0x08U;
    const uint32_t wait      = (drv_major >= 3U) ? 0x20U : 0x10U;
    const uint32_t ctrl      = (drv_major >= 3U) ? 0x24U : 0x14U;
    const uint32_t stat      = (drv_major >= 3U) ? 0x28U : 0x18U;
    const uint32_t cmden     = (drv_major >= 3U) ? 0x2CU : 0x1CU;
    const uint32_t msgid     = (drv_major >= 3U) ? 0x34U : 0x30U;
    const uint32_t caddr     = (drv_major >= 3U) ? 0x38U : 0x34U;
    const uint32_t cdata     = (drv_major >= 3U) ? 0x3CU : 0x38U;
    const uint32_t cstat     = cdata + 4U;
''' + tcs_body + r'''
    return acked;
}

int main(void) {
    /* 1. Stale CMD_STATUS_COMPL (0x10100) with idle=1 and no progress MUST NOT false-complete */
    MockRsc r0 = { .mode = 0, .irq_en = (1U << 4), .stat = 1U, .cstat = 0x10100U, .irq_st = 0U };
    QcomCamOps ops0 = { &r0 };
    assert(run_tcs(&ops0, 4U, 0x30000U, 1U) == 0);
    assert((r0.irq_en & (1U << 4)) == 0U); /* IRQ_ENABLE bit masked */
    assert(r0.polls == 1000U);

    /* 2. Progress (busy/cleared) followed by idle + 0x10100 succeeds and cleans up */
    MockRsc r1 = { .mode = 1, .irq_en = (1U << 4), .stat = 1U, .cstat = 0x10100U, .irq_st = 0U };
    QcomCamOps ops1 = { &r1 };
    assert(run_tcs(&ops1, 4U, 0x30000U, 1U) == 1);
    assert(r1.polls == 2U);
    assert(r1.last_ctrl == 0U && r1.last_cmden == 0U);

    /* 3. Timeout while TCS still busy (stat=0) MUST NOT clobber ctrl/cmden */
    MockRsc r2 = { .mode = 2, .irq_en = 0U, .stat = 1U, .cstat = 0x10100U, .irq_st = 0U };
    QcomCamOps ops2 = { &r2 };
    assert(run_tcs(&ops2, 4U, 0x30000U, 1U) == 0);
    assert(r2.ctrl_writes == 0U && r2.cmden_writes == 0U);
    return 0;
}
''',
                encoding="utf-8",
            )
            subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", str(tcs_src), "-o", str(tcs_exe)],
                check=True,
            )
            subprocess.run([str(tcs_exe)], check=True)

            # Test opsSmmuLock retry (3 fails then succeed) and exhaust (200 fails)
            lock_src = tdp / "smmu_lock_test.cpp"
            lock_exe = tdp / "smmu_lock_test"
            lock_src.write_text(
                r'''
#include <assert.h>
#include <stdint.h>
static int gFailsBeforeOk = 0;
static int gAttempts = 0;
static int gSleeps = 0;
static void IOSleep(unsigned) { gSleeps++; }
extern "C" {
bool sm8550_apps_smmu_lock(void) { gAttempts++; return gAttempts > gFailsBeforeOk; }
void sm8550_apps_smmu_unlock(void) {}
}
''' + smmu_lock_fn + r'''
int main(void) {
    gFailsBeforeOk = 3; gAttempts = 0; gSleeps = 0;
    assert(opsSmmuLock(nullptr) == 1);
    assert(gAttempts == 4 && gSleeps == 3);

    gFailsBeforeOk = 500; gAttempts = 0; gSleeps = 0;
    assert(opsSmmuLock(nullptr) == 0);
    assert(gAttempts == 200 && gSleeps == 199);
    return 0;
}
''',
                encoding="utf-8",
            )
            subprocess.run(
                ["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", str(lock_src), "-o", str(lock_exe)],
                check=True,
            )
            subprocess.run([str(lock_exe)], check=True)

            # Test opsSmmuLock fail-closed when sm8550_apps_smmu_lock exists WITHOUT unlock
            missing_unlock_src = tdp / "smmu_missing_unlock.cpp"
            missing_unlock_exe = tdp / "smmu_missing_unlock"
            missing_unlock_src.write_text(
                r'''
#include <assert.h>
#include <stdint.h>
static int gAttempts = 0;
static void IOSleep(unsigned) {}
extern "C" {
bool sm8550_apps_smmu_lock(void) { gAttempts++; return true; }
void sm8550_apps_smmu_unlock(void) __attribute__((weak_import));
}
''' + smmu_lock_fn + r'''
int main(void) {
    assert(opsSmmuLock(nullptr) == 0);
    assert(gAttempts == 0);
    return 0;
}
''',
                encoding="utf-8",
            )
            subprocess.run(
                [
                    "c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                    "-Wl,-undefined,dynamic_lookup",
                    str(missing_unlock_src), "-o", str(missing_unlock_exe),
                ],
                check=True,
            )
            subprocess.run([str(missing_unlock_exe)], check=True)

    def test_c2_stream_reopen_frameseq_reset_and_uvc_underrun_backoff(self) -> None:
        """Verify C2 invariants in camera.py and ShengVirtualUvc.cpp + compiled UVC backoff behavior."""
        cam = CAM_PY.read_text(encoding="utf-8")
        self.assertIn("__atomic_store_n(&gCam.frameSeq[idx], 0u, __ATOMIC_RELEASE);", cam)
        self.assertIn("qcom_cam_sensor_set_exposure(&gCam.pipe.ops, d->id, exp)", cam)
        # Ensure gCam.lock is acquired before reading aeExpLines[idx] in qcom_camera_copy_yuy2
        ae_block = cam[cam.index("const uint32_t avgG = yudi_cam_isp_stats.avg_g;"):]
        self.assertLess(
            ae_block.index("IOLockLock(gCam.lock);"),
            ae_block.index("uint32_t exp = gCam.aeExpLines[idx];"),
        )

        uvc = UVC_CPP.read_text(encoding="utf-8")
        self.assertNotIn("fillNeutralBlackYuy2", uvc)
        self.assertIn("kFirstFrameWaitMs = 400u", uvc)
        self.assertIn("kFrameWaitMs = 100u", uvc)
        self.assertIn("bulkUnderruns", uvc)
        self.assertIn("underruns=%u", uvc)
        self.assertIn("IOSleep(33u)", uvc)
        self.assertIn("(failIdx == 0u || (failIdx & 63u) == 0u)", uvc)
        self.assertIn("kRetryBackoffNs = 5000000000ULL", uvc)
        self.assertIn("kMaxStartRetries = 3u", uvc)
        self.assertIn("kBulkBatchMax = 8", uvc)
        self.assertIn("completeReqBatchOnWorkLoop", uvc)

        # Compile and verify the C2 grab-failure backoff & IOLog rate-limit state machine
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            src = tdp / "uvc_c2_test.cpp"
            exe = tdp / "uvc_c2_test"
            src.write_text(
                r'''
#include <assert.h>
#include <stdint.h>

constexpr uint32_t kCamCount = 2u;
constexpr uint32_t kFirstFrameWaitMs = 400u;
constexpr uint32_t kFrameWaitMs = 100u;
constexpr uint64_t kFastFailThreshNs = 15000000ULL;

static uint64_t gNowNs = 0;
static uint32_t gLogs = 0;
static uint32_t gSleeps = 0;
static uint32_t gUnderruns = 0;
static uint32_t gLastWaitMs = 0;

static int mockGrab(uint32_t, uint32_t *lastSeq, uint32_t waitMs, uint64_t blockNs, int rc) {
    gLastWaitMs = waitMs;
    gNowNs += blockNs;
    if (rc >= 0 && lastSeq) (*lastSeq)++;
    return rc;
}

static void runUnderrunStep(uint32_t openCam, uint32_t &lastSeq, uint32_t &grabFailCount,
                            uint64_t grabBlockNs, int mockRc) {
    const uint64_t startNs = gNowNs;
    int grabRc = -1;
    if (openCam < kCamCount) {
        const uint32_t waitMs = (lastSeq == 0u) ? kFirstFrameWaitMs : kFrameWaitMs;
        grabRc = mockGrab(openCam, &lastSeq, waitMs, grabBlockNs, mockRc);
    }
    const uint64_t elapsedNs = gNowNs - startNs;
    if (grabRc < 0) {
        gUnderruns++;
        const uint32_t failIdx = grabFailCount++;
        if (failIdx == 0u || (failIdx & 63u) == 0u) gLogs++;
        if (openCam >= kCamCount || elapsedNs < kFastFailThreshNs) gSleeps++;
        return;
    }
    grabFailCount = 0u;
}

int main(void) {
    uint32_t lastSeq = 0, fails = 0;
    /* 1. Failed start (openCam == UINT32_MAX): 130 underruns -> sleeps every time, logs 3 times (1st, 65th, 129th) */
    for (int i = 0; i < 130; ++i) runUnderrunStep(UINT32_MAX, lastSeq, fails, 0, -1);
    assert(gUnderruns == 130u && gSleeps == 130u && gLogs == 3u);

    /* 2. First frame after open (lastSeq == 0) uses 400ms warmup; slow fail (>=15ms) does NOT extra-sleep */
    gLogs = gSleeps = gUnderruns = 0; fails = 0;
    runUnderrunStep(1u, lastSeq, fails, 400000000ULL, -2);
    assert(gLastWaitMs == 400u && gUnderruns == 1u && gSleeps == 0u && gLogs == 1u);

    /* 3. Fast fail (<15ms) sleeps 33ms */
    runUnderrunStep(1u, lastSeq, fails, 1000000ULL, -2);
    assert(gSleeps == 1u && gLogs == 1u);

    /* 4. Steady-state grab (lastSeq > 0) uses 100ms timeout and resets grabFailCount */
    runUnderrunStep(1u, lastSeq, fails, 5000000ULL, 1);
    assert(lastSeq == 1u && fails == 0u);
    runUnderrunStep(1u, lastSeq, fails, 5000000ULL, -2);
    assert(gLastWaitMs == 100u && gLogs == 2u);
    return 0;
}
''',
                encoding="utf-8",
            )
            subprocess.run(
                ["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True)


if __name__ == "__main__":
    unittest.main()

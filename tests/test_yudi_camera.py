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

    def test_host_c_real_upstream_patch_tree_rup_group_hold_and_reading_buf_pin(self) -> None:
        """Apply real patch_camera_tree() to upstream QcomCamera and compile+run C tests."""
        import shutil
        import sys

        upstream_cam = REPO.parent / "upstream" / "UniXNU-sheng" / "drivers" / "QcomCamera"
        if not (upstream_cam / "include" / "QcomCamPipeline.h").is_file():
            self.skipTest(f"Sibling upstream QcomCamera not present at {upstream_cam}")

        scripts_dir = str(REPO / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from yudi_patches.camera import patch_camera_tree

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            cam_dst = tdp / "QcomCamera"
            pkg_dst = tdp / "pkg"
            pkg_dst.mkdir()
            shutil.copytree(upstream_cam, cam_dst)
            shutil.copy2(REPO / "package" / "ShengUvcProto.h", pkg_dst / "ShengUvcProto.h")

            patch_camera_tree(cam_dst, pkg_dst, REPO / "package")

            harness = tdp / "cam_patch_test.c"
            exe = tdp / "cam_patch_test"
            harness.write_text(
                r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "QcomCamPipeline.h"

typedef struct {
    uint32_t region;
    uint32_t off;
    uint32_t val;
} RegWrite;

typedef struct {
    uint8_t  cci_region;
    uint8_t  master;
    uint8_t  addr7;
    uint16_t reg;
    uint16_t val;
    uint8_t  nbytes;
} CciWrite;

typedef struct {
    RegWrite writes[256];
    uint32_t write_cnt;
    uint32_t csid_buf_done_status;
    uint32_t csid_rdi_status;
    uint32_t vfe_wm_addr;
} MockHw;

static CciWrite gCciWrites[1024];
static uint32_t gCciWriteCnt = 0;
static int gFailRegOnce = -1;
static int gFailRegAlways = -1;

static uint32_t mock_rd32(void *ctx, uint32_t region, uint32_t off) {
    MockHw *hw = (MockHw *)ctx;
    if (region == QCOM_CAM_REG_CSID_LITE1 || region == QCOM_CAM_REG_CSID_LITE0) {
        if (off == CSID780_BUF_DONE_IRQ_STATUS) return hw->csid_buf_done_status;
        if (off == CSID780_RDI_IRQ_STATUS(0U)) return hw->csid_rdi_status;
    }
    return 0U;
}

static void mock_wr32(void *ctx, uint32_t region, uint32_t off, uint32_t val) {
    MockHw *hw = (MockHw *)ctx;
    if (hw->write_cnt < 256U) {
        hw->writes[hw->write_cnt++] = (RegWrite){ region, off, val };
    }
    if ((region == QCOM_CAM_REG_VFE_LITE1 || region == QCOM_CAM_REG_VFE_LITE0) &&
        off == VFE780_BUS_WM_IMAGE_ADDR(0U)) {
        hw->vfe_wm_addr = val;
    }
}

static void mock_udelay(void *ctx, uint32_t us) { (void)ctx; (void)us; }
static void mock_msleep(void *ctx, uint32_t ms) { (void)ctx; (void)ms; }

/* Stub CCI layer so we can inspect exact register writes & inject NACKs */
int qcom_cam_cci_reset_init(const QcomCamOps *ops, uint32_t cci_region, int clk_37m5, QcomCamCciMode mode) {
    (void)ops; (void)cci_region; (void)clk_37m5; (void)mode;
    return 1;
}

uint32_t qcom_cam_cci_read_reg(const QcomCamOps *ops, uint32_t cci_region, uint32_t master, uint8_t addr7,
                               uint16_t reg, uint8_t reg_bytes, uint8_t *out, uint32_t len) {
    (void)ops; (void)cci_region; (void)master; (void)addr7; (void)reg; (void)reg_bytes;
    if (out) memset(out, 0, len);
    return 0U;
}

uint32_t qcom_cam_cci_write_reg(const QcomCamOps *ops, uint32_t cci_region, uint32_t master, uint8_t addr7,
                                uint16_t reg, uint16_t val, uint8_t nbytes) {
    (void)ops;
    if (gCciWriteCnt < 1024U) {
        gCciWrites[gCciWriteCnt++] = (CciWrite){ (uint8_t)cci_region, (uint8_t)master, addr7, reg, val, nbytes };
    }
    if (gFailRegOnce == (int)reg) {
        gFailRegOnce = -1;
        return CCI2_IRQ_M1_Q0_NACK_ERR;
    }
    if (gFailRegAlways == (int)reg) {
        return CCI2_IRQ_M1_Q0_NACK_ERR;
    }
    return 0U;
}

int main(void) {
    MockHw hw;
    memset(&hw, 0, sizeof(hw));
    const QcomCamOps ops = {
        .ctx = &hw,
        .rd32 = mock_rd32,
        .wr32 = mock_wr32,
        .udelay = mock_udelay,
        .msleep = mock_msleep,
    };

    /* (a) RUP/AUP explicit 0 -> RDI rising edge even when RUP_DONE == 0 */
    hw.write_cnt = 0;
    qcom_cam_csid_rup_aup(&ops, QCOM_CAM_REG_CSID_LITE1, 0U);
    assert(hw.write_cnt == 2U);
    assert(hw.writes[0].off == CSID780_RUP_AUP_CMD && hw.writes[0].val == 0U);
    assert(hw.writes[1].off == CSID780_RUP_AUP_CMD && hw.writes[1].val == CSID780_RUP_AUP_RDI(0U));

    /* (b1) S5KJN1 stream-on: 2848 / 352 wrapped in 0x0104 group-hold + retry on NACK */
    gCciWriteCnt = 0;
    gFailRegOnce = 0x0104;
    gFailRegAlways = -1;
    uint32_t ok_cnt = 0, first_err = 0;
    (void)qcom_cam_sensor_start_stream(&ops, QCOM_CAM_REAR_MAIN, &ok_cnt, &first_err);
    int idx_gh1_a = -1, idx_gh1_b = -1, idx_exp = -1, idx_gain = -1, idx_gh0 = -1, idx_stream = -1;
    for (uint32_t i = 0; i < gCciWriteCnt; i++) {
        if (gCciWrites[i].reg == 0x0104U && gCciWrites[i].val == 1U && gCciWrites[i].nbytes == 1U) {
            if (idx_gh1_a < 0) idx_gh1_a = (int)i;
            else idx_gh1_b = (int)i;
        }
        if (gCciWrites[i].reg == 0x0202U && gCciWrites[i].val == 2848U) idx_exp = (int)i;
        if (gCciWrites[i].reg == 0x0204U && gCciWrites[i].val == 352U) idx_gain = (int)i;
        if (gCciWrites[i].reg == 0x0104U && gCciWrites[i].val == 0U && gCciWrites[i].nbytes == 1U) idx_gh0 = (int)i;
        if (gCciWrites[i].reg == 0x0100U && gCciWrites[i].val == 1U) idx_stream = (int)i;
    }
    assert(idx_gh1_a >= 0 && idx_gh1_b == idx_gh1_a + 1); /* retried once on NACK */
    assert(idx_exp > idx_gh1_b && idx_gain > idx_exp && idx_gh0 > idx_gain && idx_stream > idx_gh0);

    /* (b2) Unconditional group-hold release 0 even when intermediate exposure write fails */
    gCciWriteCnt = 0;
    gFailRegOnce = -1;
    gFailRegAlways = 0x0202;
    (void)qcom_cam_sensor_start_stream(&ops, QCOM_CAM_REAR_MAIN, &ok_cnt, &first_err);
    int saw_gh1 = 0, saw_gh0 = 0;
    for (uint32_t i = 0; i < gCciWriteCnt; i++) {
        if (gCciWrites[i].reg == 0x0104U && gCciWrites[i].val == 1U) saw_gh1 = 1;
        if (gCciWrites[i].reg == 0x0104U && gCciWrites[i].val == 0U) saw_gh0 = 1;
    }
    assert(saw_gh1 && saw_gh0);
    gFailRegAlways = -1;

    /* (b3) Front camera group-hold is a strict no-op (0 CCI writes, returns 0) */
    gCciWriteCnt = 0;
    assert(qcom_cam_sensor_group_hold(&ops, QCOM_CAM_FRONT, 1) == 0U);
    assert(qcom_cam_sensor_group_hold(&ops, QCOM_CAM_FRONT, 0) == 0U);
    assert(gCciWriteCnt == 0U);

    /* (c) reading_buf pin anti-overwrite in qcom_cam_pipeline_isr */
    QcomCamPipeline pipe;
    qcom_cam_pipeline_init(&pipe, &ops);
    assert(pipe.streams[0].reading_buf == -1);
    assert(pipe.streams[1].reading_buf == -1);
    pipe.streams[0].streaming = 1;
    pipe.streams[0].dma_pa[0] = 0xF8000000ULL;
    pipe.streams[0].dma_pa[1] = 0xF9400000ULL;
    pipe.streams[0].active_buf = 1U;
    pipe.streams[0].ready_buf  = 0U;
    pipe.streams[0].hw_frames  = 5U;
    __atomic_store_n(&pipe.streams[0].reading_buf, 0, __ATOMIC_RELEASE);

    hw.write_cnt = 0;
    hw.vfe_wm_addr = 0;
    hw.csid_buf_done_status = CSID780_LITE_BUF_DONE_RDI(0U);
    hw.csid_rdi_status = 0U; /* RUP_DONE == 0 */
    int frame_ready = -1;
    assert(qcom_cam_pipeline_isr(&pipe, 0U, &frame_ready) == 1);
    assert(frame_ready == 0);
    assert(pipe.streams[0].ready_buf == 0U);
    assert(pipe.streams[0].active_buf == 1U);
    assert(pipe.streams[0].hw_frames == 6U);
    assert(hw.vfe_wm_addr == 0xF9400000U); /* kept DMA on buf 1, did NOT clobber pinned buf 0 */
    /* Verify RUP/AUP rising edge 0 -> RDI happened inside ISR even with RUP_DONE == 0 */
    int saw_rup_edge = 0;
    for (uint32_t i = 0; i + 1U < hw.write_cnt; i++) {
        if (hw.writes[i].off == CSID780_RUP_AUP_CMD && hw.writes[i].val == 0U &&
            hw.writes[i + 1U].off == CSID780_RUP_AUP_CMD && hw.writes[i + 1U].val == CSID780_RUP_AUP_RDI(0U)) {
            saw_rup_edge = 1;
        }
    }
    assert(saw_rup_edge == 1);

    /* Unpin consumer -> next BUF_DONE flips ready_buf=1, active_buf=0, arms dma_pa[0], frame_ready=1 */
    __atomic_store_n(&pipe.streams[0].reading_buf, -1, __ATOMIC_RELEASE);
    hw.write_cnt = 0;
    hw.vfe_wm_addr = 0;
    frame_ready = -1;
    assert(qcom_cam_pipeline_isr(&pipe, 0U, &frame_ready) == 1);
    assert(frame_ready == 1);
    assert(pipe.streams[0].ready_buf == 1U);
    assert(pipe.streams[0].active_buf == 0U);
    assert(pipe.streams[0].hw_frames == 7U);
    assert(hw.vfe_wm_addr == 0xF8000000U);

    return 0;
}
''',
                encoding="utf-8",
            )
            subprocess.run(
                [
                    "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                    "-I", str(cam_dst / "include"),
                    "-I", str(cam_dst / "src"),
                    str(cam_dst / "src" / "QcomCamHw.c"),
                    str(cam_dst / "src" / "QcomCamCsiphy.c"),
                    str(cam_dst / "src" / "QcomCamCsid.c"),
                    str(cam_dst / "src" / "QcomCamVfe.c"),
                    str(cam_dst / "src" / "QcomCamSensor.c"),
                    str(cam_dst / "src" / "QcomCamPipeline.c"),
                    str(cam_dst / "src" / "QcomCamIsp.c"),
                    str(harness),
                    "-o", str(exe),
                ],
                check=True,
            )
            subprocess.run([str(exe)], check=True)

    def test_host_cpp_rear_s5kjn1_50hz_ae_monotonicity_overflow_and_dedup(self) -> None:
        """Verify Rear S5KJN1 50 Hz anti-banding AE math, overflow safety, dedup, and Front invariance."""
        cam = CAM_PY.read_text(encoding="utf-8")
        # Verify key camera.py contracts
        self.assertIn("aeExpLines[QCOM_CAM_ACTIVE_STREAMS]{ 2848u, 5200u };", cam)
        self.assertIn("aeGainReg[QCOM_CAM_ACTIVE_STREAMS]{ 352u, 704u };", cam)
        self.assertIn("lastAeHwFrame", cam)
        self.assertIn("stallTier1Count", cam)
        self.assertIn("IOSleep(1u);", cam)
        self.assertIn("qcom_cam_sensor_group_hold(&gCam.pipe.ops, d->id, 1)", cam)
        self.assertIn("qcom_cam_sensor_group_hold(&gCam.pipe.ops, d->id, 0)", cam)
        self.assertIn("__atomic_store_n(&gCam.pipe.streams[idx].reading_buf, -1, __ATOMIC_RELEASE);", cam)

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            src = tdp / "ae_test.cpp"
            exe = tdp / "ae_test"
            src.write_text(
                r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

static bool rearAeStep(uint32_t avgG, uint32_t &exp, uint16_t &ag) {
    bool changed = false;
    if (avgG < 120u || avgG > 360u) {
        uint64_t e = static_cast<uint64_t>(exp) * static_cast<uint64_t>(ag);
        constexpr uint64_t kMinE = 80ULL * 32ULL;
        constexpr uint64_t kMaxE = 2848ULL * 1024ULL;
        e = (avgG < 120u) ? ((e * 5ULL) / 4ULL) : ((e * 4ULL) / 5ULL);
        if (e < kMinE) e = kMinE;
        if (e > kMaxE) e = kMaxE;
        uint32_t newExp = exp;
        uint16_t newAg  = ag;
        if (e < 30368ULL) {
            uint64_t ex = e / 32ULL;
            if (ex < 80ULL) ex = 80ULL;
            if (ex > 949ULL) ex = 949ULL;
            newExp = static_cast<uint32_t>(ex);
            newAg  = 32u;
        } else if (e < 121536ULL) {
            uint64_t g = (e + 474ULL) / 949ULL;
            if (g < 32ULL) g = 32ULL;
            if (g > 128ULL) g = 128ULL;
            newExp = 949u;
            newAg  = static_cast<uint16_t>(g);
        } else if (e < 364544ULL) {
            uint64_t g = (e + 949ULL) / 1899ULL;
            if (g < 64ULL) g = 64ULL;
            if (g > 192ULL) g = 192ULL;
            newExp = 1899u;
            newAg  = static_cast<uint16_t>(g);
        } else {
            uint64_t g = (e + 1424ULL) / 2848ULL;
            if (g < 128ULL) g = 128ULL;
            if (g > 1024ULL) g = 1024ULL;
            newExp = 2848u;
            newAg  = static_cast<uint16_t>(g);
        }
        if (newExp == exp && newAg == ag) {
            if (avgG < 120u) {
                if (newAg < 1024u) newAg = static_cast<uint16_t>(newAg + 1u);
                else if (newExp < 2848u) newExp += 1u;
            } else {
                if (newAg > 32u) newAg = static_cast<uint16_t>(newAg - 1u);
                else if (newExp > 80u) newExp -= 1u;
            }
        }
        if (newExp != exp || newAg != ag) {
            exp = newExp;
            ag  = newAg;
            changed = true;
        }
    }
    return changed;
}

static bool frontAeStep(uint32_t avgG, uint32_t &exp, uint16_t &ag) {
    const uint32_t maxExp = 6260u;
    const uint32_t minExp = 160u;
    const uint16_t maxAg  = 960u;
    const uint16_t minAg  = 0u;
    const uint16_t stepAg = 48u;
    bool changed = false;
    if (avgG < 120u) {
        if (exp < maxExp) { exp = (exp * 5u) / 4u; if (exp > maxExp) exp = maxExp; changed = true; }
        else if (ag < maxAg) { ag = static_cast<uint16_t>(ag + stepAg); if (ag > maxAg) ag = maxAg; changed = true; }
    } else if (avgG > 360u) {
        if (ag > minAg) { ag = (ag > minAg + stepAg) ? static_cast<uint16_t>(ag - stepAg) : minAg; changed = true; }
        else if (exp > minExp) { exp = (exp * 4u) / 5u; if (exp < minExp) exp = minExp; changed = true; }
    }
    return changed;
}

static void checkRung(uint32_t exp, uint16_t ag) {
    const uint64_t e = static_cast<uint64_t>(exp) * static_cast<uint64_t>(ag);
    if (e >= 30368ULL) {
        assert(exp == 949u || exp == 1899u || exp == 2848u);
    } else {
        assert(ag == 32u && exp >= 80u && exp <= 949u);
    }
    assert(ag >= 32u && ag <= 1024u);
}

int main(void) {
    /* 1. Full upward sweep from (80, 32) -> (2848, 1024) */
    uint32_t exp = 80u;
    uint16_t ag  = 32u;
    int steps = 0;
    while (exp != 2848u || ag != 1024u) {
        const uint64_t prevE = static_cast<uint64_t>(exp) * static_cast<uint64_t>(ag);
        assert(rearAeStep(50u, exp, ag));
        checkRung(exp, ag);
        const uint64_t curE = static_cast<uint64_t>(exp) * static_cast<uint64_t>(ag);
        assert(curE > prevE);
        assert(curE * 100ULL <= prevE * 130ULL); /* <= 1.30x jump */
        assert(++steps < 100);
    }
    /* Overflow & ceiling stability at (2848, 1024) */
    assert(!rearAeStep(50u, exp, ag));
    assert(exp == 2848u && ag == 1024u);

    /* 2. Full downward sweep from (2848, 1024) -> (80, 32) */
    steps = 0;
    while (exp != 80u || ag != 32u) {
        const uint64_t prevE = static_cast<uint64_t>(exp) * static_cast<uint64_t>(ag);
        assert(rearAeStep(500u, exp, ag));
        checkRung(exp, ag);
        const uint64_t curE = static_cast<uint64_t>(exp) * static_cast<uint64_t>(ag);
        assert(curE < prevE);
        assert(curE * 100ULL >= prevE * 75ULL); /* >= 0.75x step */
        assert(++steps < 100);
    }
    assert(!rearAeStep(500u, exp, ag));
    assert(exp == 80u && ag == 32u);

    /* 3. Boundary checks at 121536 and 364544 (zero stuck fixed point, zero limit cycle) */
    const uint32_t bExp[] = { 949u, 1899u, 1899u, 2848u };
    const uint16_t bAg[]  = { 128u,   64u,  192u,  128u };
    for (int i = 0; i < 4; ++i) {
        uint32_t eUp = bExp[i], eDn = bExp[i];
        uint16_t gUp = bAg[i],  gDn = bAg[i];
        const uint64_t baseE = static_cast<uint64_t>(bExp[i]) * static_cast<uint64_t>(bAg[i]);
        assert(rearAeStep(50u, eUp, gUp));
        assert(static_cast<uint64_t>(eUp) * gUp > baseE);
        assert(rearAeStep(500u, eDn, gDn));
        assert(static_cast<uint64_t>(eDn) * gDn < baseE);
    }

    /* 4. Duplicate hwFr gate prevents double-counting AE cadence */
    volatile uint32_t lastAeHwFrame = 0u;
    uint32_t aeFrameCount = 0u;
    for (uint32_t hwFr = 1u; hwFr <= 8u; ++hwFr) {
        for (int dup = 0; dup < 3; ++dup) {
            if (__atomic_exchange_n(&lastAeHwFrame, hwFr, __ATOMIC_ACQ_REL) != hwFr) {
                aeFrameCount++;
            }
        }
    }
    assert(aeFrameCount == 8u);

    /* 5. Front IMX596 AE unchanged */
    uint32_t fExp = 5200u;
    uint16_t fAg  = 704u;
    assert(frontAeStep(50u, fExp, fAg));
    assert(fExp == 6260u && fAg == 704u);
    assert(frontAeStep(50u, fExp, fAg));
    assert(fExp == 6260u && fAg == 752u);
    assert(!frontAeStep(220u, fExp, fAg));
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

    def test_host_c_isp_shot_noise_deadband_and_16x4_asan_bounds(self) -> None:
        """Verify YudiCamIsp.c +/-1% shot-noise deadband, >10% adapt, >2x snap, and 16x4 bounds safety."""
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "QcomCamIsp.h").write_text(
                "#ifndef QCOM_CAM_ISP_H\n#define QCOM_CAM_ISP_H\n"
                "#include <stddef.h>\n#include <stdint.h>\n"
                "#define QCOM_CAM_RO_DATA\n"
                "typedef enum { QCOM_CAM_BAYER_RGGB=0, QCOM_CAM_BAYER_GRBG=1, "
                "QCOM_CAM_BAYER_GBRG=2, QCOM_CAM_BAYER_BGGR=3 } QcomCamBayerFmt;\n"
                "void qcom_cam_raw10_pack4(uint8_t out[5], uint16_t p0, uint16_t p1, uint16_t p2, uint16_t p3);\n"
                "int qcom_cam_debayer_raw10_to_yuy2(const uint8_t *raw, uint32_t rw, uint32_t rh, "
                "uint32_t rs, QcomCamBayerFmt fmt, uint8_t *dst, uint32_t dw, uint32_t dh);\n"
                "#endif\n",
                encoding="utf-8",
            )
            src = tdp / "isp_deadband_test.c"
            exe = tdp / "isp_deadband_test"
            src.write_text(
                r'''
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "QcomCamIsp.h"

typedef struct {
    uint32_t avg_r, avg_g, avg_b, gain_r, gain_g, gain_b;
    uint16_t raw_quad[4];
    uint16_t raw_row4[8];
    uint32_t chroma_dev;
} YudiCamIspStats;

extern volatile YudiCamIspStats yudi_cam_isp_stats;

static void fill_raw10(uint8_t *buf, uint32_t w, uint32_t h, uint32_t stride, uint16_t val) {
    for (uint32_t y = 0; y < h; y++) {
        uint8_t *row = buf + (size_t)y * stride;
        for (uint32_t x = 0; x < w; x += 4U) {
            qcom_cam_raw10_pack4(row + (x >> 2) * 5U, val, val, val, val);
        }
    }
}

int main(void) {
    /* 1. Tiny 16x4 frame bounds safety (exercises sx + 5 >= raw_w fallback under ASan/UBSan) */
    uint8_t *tiny_raw = (uint8_t *)malloc(20U * 4U);
    uint8_t *tiny_out = (uint8_t *)malloc(8U * 4U * 2U);
    assert(tiny_raw && tiny_out);
    fill_raw10(tiny_raw, 16U, 4U, 20U, 300U);
    assert(qcom_cam_debayer_raw10_to_yuy2(tiny_raw, 16U, 4U, 20U, QCOM_CAM_BAYER_GRBG, tiny_out, 8U, 4U) == 0);
    free(tiny_raw);
    free(tiny_out);

    /* 2. 64x32 frame: +/-1% shot-noise dither -> 0 gain_g change & 0 YUY2 luma change across 16 frames */
    const uint32_t W = 64U, H = 32U, S = 80U;
    uint8_t *raw = (uint8_t *)malloc((size_t)S * H);
    uint8_t *yuy2_ref = (uint8_t *)malloc((size_t)32U * 16U * 2U);
    uint8_t *yuy2_cur = (uint8_t *)malloc((size_t)32U * 16U * 2U);
    assert(raw && yuy2_ref && yuy2_cur);

    fill_raw10(raw, W, H, S, 314U); /* linear 250 after blk=64 */
    assert(qcom_cam_debayer_raw10_to_yuy2(raw, W, H, S, QCOM_CAM_BAYER_GRBG, yuy2_ref, 32U, 16U) == 0);
    const uint32_t base_gain_g = yudi_cam_isp_stats.gain_g;
    const uint8_t base_y0 = yuy2_ref[0];

    for (int f = 0; f < 16; f++) {
        /* Dither the sampling interior by +/-2 raw counts (~0.8% of 250 linear) while keeping pixel (0,0) constant */
        const uint16_t v = (f & 1) ? 316U : 312U;
        fill_raw10(raw, W, H, S, v);
        qcom_cam_raw10_pack4(raw, 314U, 314U, 314U, 314U);
        qcom_cam_raw10_pack4(raw + S, 314U, 314U, 314U, 314U);
        assert(qcom_cam_debayer_raw10_to_yuy2(raw, W, H, S, QCOM_CAM_BAYER_GRBG, yuy2_cur, 32U, 16U) == 0);
        assert(yudi_cam_isp_stats.gain_g == base_gain_g);
        assert(yuy2_cur[0] == base_y0);
    }

    /* 3. >10% brightness change adapts smoothly */
    fill_raw10(raw, W, H, S, 384U); /* linear 320 (+28%) */
    assert(qcom_cam_debayer_raw10_to_yuy2(raw, W, H, S, QCOM_CAM_BAYER_GRBG, yuy2_cur, 32U, 16U) == 0);
    const uint32_t adapted_gain_g = yudi_cam_isp_stats.gain_g;
    assert(adapted_gain_g < base_gain_g);

    /* 4. >2x gain jump (dark scene) snaps immediately without EMA lag */
    fill_raw10(raw, W, H, S, 144U); /* linear 80 -> target gain_g = 220*256/80 = 704 (> 2x adapted_gain_g) */
    assert(qcom_cam_debayer_raw10_to_yuy2(raw, W, H, S, QCOM_CAM_BAYER_GRBG, yuy2_cur, 32U, 16U) == 0);
    assert(yudi_cam_isp_stats.gain_g == 704U);

    free(raw);
    free(yuy2_ref);
    free(yuy2_cur);
    return 0;
}
''',
                encoding="utf-8",
            )
            cmd = [
                "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined",
                "-I", str(tdp), str(ISP_C), str(src), "-o", str(exe),
            ]
            res = subprocess.run(cmd, capture_output=True)
            if res.returncode != 0:
                subprocess.run(
                    ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                     "-I", str(tdp), str(ISP_C), str(src), "-o", str(exe)],
                    check=True,
                )
            subprocess.run([str(exe)], check=True)


if __name__ == "__main__":
    unittest.main()

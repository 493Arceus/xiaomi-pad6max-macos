/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host tests for package/YudiFingerprint.h: stock yudi Goodix constants,
 * TZ SPI reservation, bring-up/rollback, IRQ debounce, fail-closed match. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../package/YudiFingerprint.h"

struct MockHw {
    uint32_t rail_on;
    uint32_t rail_mv;
    uint32_t rst_high;
    uint32_t irq_level;
    uint32_t total_delay_ms;
    int fail_rail;
    int fail_reset_high;
};

static int mock_rail(void *ctx, uint32_t mv, uint32_t enable) {
    struct MockHw *m = (struct MockHw *)ctx;
    if (enable && m->fail_rail) return -5;
    m->rail_on = enable ? 1u : 0u;
    m->rail_mv = enable ? mv : 0u;
    return 0;
}
static int mock_reset(void *ctx, uint32_t high) {
    struct MockHw *m = (struct MockHw *)ctx;
    if (high && m->fail_reset_high) return -6;
    m->rst_high = high ? 1u : 0u;
    return 0;
}
static int mock_irq(void *ctx, uint32_t *level) {
    struct MockHw *m = (struct MockHw *)ctx;
    *level = m->irq_level;
    return 0;
}
static void mock_delay(void *ctx, uint32_t ms) {
    ((struct MockHw *)ctx)->total_delay_ms += ms;
}

int main(void) {
    assert(strcmp(YUDI_FP_SENSOR_NAME, "goodix") == 0);
    assert(strcmp(YUDI_FP_COMPATIBLE, "goodix,fingerprint") == 0);
    assert(strcmp(YUDI_FP_SUPPLY_NAME, "ldoc9") == 0);
    assert(YUDI_FP_SUPPLY_MV == 3300u);
    assert(YUDI_FP_GPIO_IRQ == 40u);
    assert(YUDI_FP_GPIO_RESET == 41u);
    assert(YUDI_FP_CMD_DB_BASE == 0x80860000ULL);
    assert(YUDI_FP_RSC_BASE == 0x17a20000ULL);
    assert(YUDI_FP_TLMM_BASE == 0x0f100000ULL);
    assert(yudi_fp_spi_owned_by_tz() == 1);
    assert(yudi_fp_gpio_is_tz_reserved(28) && yudi_fp_gpio_is_tz_reserved(31));
    assert(yudi_fp_gpio_is_tz_reserved(36) && yudi_fp_gpio_is_tz_reserved(39));
    assert(!yudi_fp_gpio_is_tz_reserved(40) && !yudi_fp_gpio_is_tz_reserved(41));
    assert(!yudi_fp_gpio_is_tz_reserved(21));

    struct MockHw hw = {0};
    YudiFpState st = {0};
    YudiFpIo io = {&hw, mock_rail, mock_reset, mock_irq, mock_delay};
    YudiFpStep up[8];
    unsigned n = yudi_fp_power_on_program(up);
    assert(n == 8);
    assert(yudi_fp_run(&io, &st, up, n) == 0);
    assert(st.stage == YudiFpStageReady);
    assert(st.powered == 1 && hw.rail_on == 1 && hw.rail_mv == 3300u);
    assert(hw.rst_high == 1 && st.reset_count == 1);
    assert(hw.total_delay_ms == YUDI_FP_POWER_SETTLE_MS + YUDI_FP_RESET_LOW_MS + YUDI_FP_RESET_HIGH_MS);

    assert(yudi_fp_observe_irq(&st, 0, 100) == 0);
    assert(yudi_fp_observe_irq(&st, 1, 120) == 1);
    assert(st.irq_edges == 1 && st.irq_level == 1);
    assert(yudi_fp_observe_irq(&st, 1, 125) == 0);
    assert(yudi_fp_observe_irq(&st, 0, 130) == 0);
    assert(yudi_fp_observe_irq(&st, 1, 135) == 0);
    assert(yudi_fp_observe_irq(&st, 0, 138) == 0);
    assert(yudi_fp_observe_irq(&st, 1, 140) == 1);
    assert(st.irq_edges == 2);

    char text[192];
    int len = yudi_fp_format_status(&st, text, sizeof(text));
    assert(len > 0 && strstr(text, "sensor=goodix") != NULL);
    assert(strstr(text, "ldoc9(3300mV)") != NULL);
    assert(strstr(text, "spi=tz-blocked") != NULL);
    assert(strstr(text, "fpc1020") == NULL);
    assert(strstr(text, "fpcsheng") == NULL);

    /* IRQ edges must never become a match: full 2x2x2x2 fail-closed matrix. */
    const uint32_t ta_vals[2] = {0u, 1u};
    const int rc_vals[2] = {-1, 0};
    const uint32_t matched_vals[2] = {0u, 1u};
    const uint32_t fid_vals[2] = {0u, 7u};
    for (unsigned a = 0; a < 2; ++a) {
        for (unsigned b = 0; b < 2; ++b) {
            for (unsigned c = 0; c < 2; ++c) {
                for (unsigned d = 0; d < 2; ++d) {
                    const int expect = (ta_vals[a] == 1u && rc_vals[b] == 0 &&
                                        matched_vals[c] == 1u && fid_vals[d] != 0u) ? 1 : 0;
                    assert(yudi_fp_match_accepted(ta_vals[a], rc_vals[b],
                                                  matched_vals[c], fid_vals[d]) == expect);
                }
            }
        }
    }

    YudiFpCtlStatus ctl;
    st.qsee_stage = YUDI_FP_QSEE_BLOCKED;
    st.ta_ready = 0;
    yudi_fp_fill_ctl_status(&st, &ctl);
    assert(ctl.version == YUDI_FP_CTL_VERSION);
    assert(ctl.irq_edges == 2);
    assert(ctl.qsee_ta_obj == 0);
    assert(ctl.reserved == 0);
    assert(sizeof(YudiFpCtlStatus) == sizeof(ShengFpCtlStatus));

    /* yudi_fp_ctl_parse_req boundary, overflow, and null rejection tests. */
    uint8_t hdr[4];
    uint32_t payload = 0;
    assert(yudi_fp_ctl_parse_req(NULL, 20, YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    assert(yudi_fp_ctl_parse_req(hdr, 20, YUDI_FP_CTL_MAX_CMD_BYTES, NULL) != 0);
    yudi_fp_put_le32(hdr, 16);
    assert(yudi_fp_ctl_parse_req(hdr, 0, YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    assert(yudi_fp_ctl_parse_req(hdr, 3, YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    assert(yudi_fp_ctl_parse_req(hdr, 20, YUDI_FP_CTL_MAX_CMD_BYTES, &payload) == 0);
    assert(payload == 16);
    assert(yudi_fp_ctl_parse_req(hdr, 19, YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    assert(yudi_fp_ctl_parse_req(hdr, 21, YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    /* Min and max valid payload boundaries */
    yudi_fp_put_le32(hdr, YUDI_FP_CTL_MIN_CMD_BYTES - 1u);
    assert(yudi_fp_ctl_parse_req(hdr, YUDI_FP_CTL_REQ_HDR_BYTES + YUDI_FP_CTL_MIN_CMD_BYTES - 1u,
                                 YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    yudi_fp_put_le32(hdr, YUDI_FP_CTL_MIN_CMD_BYTES);
    assert(yudi_fp_ctl_parse_req(hdr, YUDI_FP_CTL_REQ_HDR_BYTES + YUDI_FP_CTL_MIN_CMD_BYTES,
                                 YUDI_FP_CTL_MAX_CMD_BYTES, &payload) == 0);
    assert(payload == YUDI_FP_CTL_MIN_CMD_BYTES);
    yudi_fp_put_le32(hdr, YUDI_FP_CTL_MAX_CMD_BYTES);
    assert(yudi_fp_ctl_parse_req(hdr, YUDI_FP_CTL_REQ_HDR_BYTES + YUDI_FP_CTL_MAX_CMD_BYTES,
                                 YUDI_FP_CTL_MAX_CMD_BYTES, &payload) == 0);
    assert(payload == YUDI_FP_CTL_MAX_CMD_BYTES);
    yudi_fp_put_le32(hdr, YUDI_FP_CTL_MAX_CMD_BYTES + 1u);
    assert(yudi_fp_ctl_parse_req(hdr, YUDI_FP_CTL_REQ_HDR_BYTES + YUDI_FP_CTL_MAX_CMD_BYTES + 1u,
                                 YUDI_FP_CTL_MAX_CMD_BYTES, &payload) != 0);
    /* 32-bit wrap / overflow attempt: payload_len = 0xfffffffcu, frame_len = 0 or 4 */
    yudi_fp_put_le32(hdr, 0xfffffffcu);
    assert(yudi_fp_ctl_parse_req(hdr, 4, 0xffffffffu, &payload) != 0);
    assert(yudi_fp_ctl_parse_req(hdr, (size_t)-1, 0xffffffffu, &payload) != 0);
    yudi_fp_put_le32(hdr, 0xffffffffu);
    assert(yudi_fp_ctl_parse_req(hdr, 3, 0xffffffffu, &payload) != 0);

    YudiFpStep down[3];
    assert(yudi_fp_run(&io, &st, down, yudi_fp_power_off_program(down)) == 0);
    assert(st.stage == YudiFpStageOff && st.powered == 0 && hw.rail_on == 0 && hw.rst_high == 0);

    /* Early failure (rail enable fails) */
    struct MockHw bad = {0};
    bad.fail_rail = 1;
    YudiFpState st2 = {0};
    YudiFpIo io2 = {&bad, mock_rail, mock_reset, mock_irq, mock_delay};
    assert(yudi_fp_run(&io2, &st2, up, n) != 0);
    assert(st2.stage < 0 && st2.powered == 0 && bad.rail_on == 0);

    /* Mid-sequence failure rollback: rail powered on, then reset_high fails -> must roll back rail & reset */
    struct MockHw mid_bad = {0};
    mid_bad.fail_reset_high = 1;
    YudiFpState st3 = {0};
    YudiFpIo io3 = {&mid_bad, mock_rail, mock_reset, mock_irq, mock_delay};
    assert(yudi_fp_run(&io3, &st3, up, n) == -6);
    assert(st3.stage == -6 && st3.last_error == 6u);
    assert(st3.powered == 0 && mid_bad.rail_on == 0 && mid_bad.rail_mv == 0 && mid_bad.rst_high == 0);

    puts("yudi_fingerprint_host: PASS");
    return 0;
}

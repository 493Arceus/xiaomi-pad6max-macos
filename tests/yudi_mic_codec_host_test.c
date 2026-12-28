/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host C unit test for SM8475 (yudi) WCD938x SWRM v1.7 mic codec (package/YudiMicCodec.h)
 * and AudioReach READ_DONE V2 offset=0 parsing (package/YudiAudioReach.c).
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "YudiMicCodec.h"
#include "YudiAudioReach.h"
#include "ShengGpr.h"

/* Minimal GPR encoder/decoder matching UniXNU-sheng ShengGpr.c so YudiAudioReach.c links standalone. */
static uint32_t gpr_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}
int gpr_decode(const uint8_t *in, uint32_t length, GprPacket *p) {
    if (!in || !p || length < GPR_HEADER_BYTES) return -1;
    const uint32_t h0 = gpr_le32(in);
    const uint32_t hdr_bytes = ((h0 >> 4) & 0xfu) * 4u;
    const uint32_t pkt_bytes = (h0 >> 8) & 0xfffu;
    if ((h0 & 0xfu) != GPR_VERSION || hdr_bytes != GPR_HEADER_BYTES || pkt_bytes > length || pkt_bytes < hdr_bytes) {
        return -1;
    }
    const uint32_t dom = gpr_le32(in + 4);
    p->dst_domain = (uint8_t)(dom & 0xffu);
    p->src_domain = (uint8_t)((dom >> 8) & 0xffu);
    p->src_port = gpr_le32(in + 8);
    p->dst_port = gpr_le32(in + 12);
    p->token = gpr_le32(in + 16);
    p->opcode = gpr_le32(in + 20);
    p->payload = in + hdr_bytes;
    p->payload_bytes = pkt_bytes - hdr_bytes;
    return GprOk;
}

typedef struct {
    uint32_t tlmm[4];
    uint32_t lpi[16];
    uint32_t slew;
    uint32_t mux;
    uint32_t va[0x40];
    uint32_t tx[0x200];
    uint32_t swrm[0x500];
    uint8_t wcd[0x4000];
    uint32_t rd_fifo[16];
    unsigned rd_head, rd_count;
    unsigned swrm_bank_switch_seen;
    unsigned delay_calls, sleep_calls;
} FakeHw;

static uint32_t f_tlmm_rd(void *c, uint32_t o) { return ((FakeHw *)c)->tlmm[o / 4u]; }
static void f_tlmm_wr(void *c, uint32_t o, uint32_t v) { ((FakeHw *)c)->tlmm[o / 4u] = v; }
static uint32_t f_lpi_rd(void *c, uint32_t o) { return ((FakeHw *)c)->lpi[o / 0x1000u]; }
static void f_lpi_wr(void *c, uint32_t o, uint32_t v) { ((FakeHw *)c)->lpi[o / 0x1000u] = v; }
static uint32_t f_slew_rd(void *c, uint32_t o) { (void)o; return ((FakeHw *)c)->slew; }
static void f_slew_wr(void *c, uint32_t o, uint32_t v) { (void)o; ((FakeHw *)c)->slew = v; }
static uint32_t f_mux_rd(void *c, uint32_t o) { (void)o; return ((FakeHw *)c)->mux; }
static void f_mux_wr(void *c, uint32_t o, uint32_t v) { (void)o; ((FakeHw *)c)->mux = v; }
static uint32_t f_va_rd(void *c, uint32_t o) { return ((FakeHw *)c)->va[o / 4u]; }
static void f_va_wr(void *c, uint32_t o, uint32_t v) { ((FakeHw *)c)->va[o / 4u] = v; }
static uint32_t f_tx_rd(void *c, uint32_t o) { return ((FakeHw *)c)->tx[o / 4u]; }
static void f_tx_wr(void *c, uint32_t o, uint32_t v) { ((FakeHw *)c)->tx[o / 4u] = v; }
static void f_delay_us(void *c, unsigned us) { (void)us; ((FakeHw *)c)->delay_calls++; }
static void f_sleep_ms(void *c, unsigned ms) { (void)ms; ((FakeHw *)c)->sleep_calls++; }

static uint32_t f_swrm_rd(void *c, uint32_t o) {
    FakeHw *h = (FakeHw *)c;
    if (o == 0x0328u) {
        return ((uint32_t)h->rd_count & 0x1fu) << 16;
    }
    if (o == 0x0334u) {
        if (h->rd_count == 0) return 0;
        const uint32_t v = h->rd_fifo[h->rd_head];
        h->rd_head = (h->rd_head + 1u) % 16u;
        h->rd_count--;
        return v;
    }
    return h->swrm[o / 4u];
}

static void f_swrm_wr(void *c, uint32_t o, uint32_t v) {
    FakeHw *h = (FakeHw *)c;
    h->swrm[o / 4u] = v;
    if (o == 0x0004u && v == 3u) {
        h->swrm[0x0014u / 4u] = 1u; /* CLK_STATUS ready */
    } else if (o == 0x031cu) {
        const uint16_t reg = (uint16_t)(v & 0xffffu);
        const uint8_t id   = (uint8_t)((v >> 16) & 0xfu);
        const uint8_t dev  = (uint8_t)((v >> 20) & 0xfu);
        const uint8_t data = (uint8_t)((v >> 24) & 0xffu);
        if (dev == 0x0fu && id == 0x0fu && (reg == 0x0060u || reg == 0x0070u)) {
            h->swrm_bank_switch_seen++;
            h->swrm[0x104cu / 4u] ^= 1u; /* toggle current active bank */
        } else if (reg < sizeof(h->wcd)) {
            h->wcd[reg] = data;
        }
    } else if (o == 0x0320u) {
        const uint16_t reg = (uint16_t)(v & 0xffffu);
        const uint8_t id   = (uint8_t)((v >> 16) & 0xfu);
        const uint8_t data = (reg < sizeof(h->wcd)) ? h->wcd[reg] : 0u;
        if (h->rd_count < 16u) {
            h->rd_fifo[(h->rd_head + h->rd_count) % 16u] = (uint32_t)data | ((uint32_t)id << 8);
            h->rd_count++;
        }
    }
}

static void init_fake_hw(FakeHw *h, uint32_t swrm_ver, int present_wcd) {
    memset(h, 0, sizeof(*h));
    h->tlmm[0] = 0x123u;
    h->tlmm[1] = 0x000u;
    h->lpi[0] = 0x11u; h->lpi[1] = 0x22u; h->lpi[2] = 0x33u; h->lpi[14] = 0x44u;
    h->slew = 0xaa00u;
    h->mux = 0x0007u;
    h->swrm[0x0000u / 4u] = swrm_ver;
    if (present_wcd) {
        /* Device 1 attached with WCD938x TX slave ID 0x0d:0x01170223 */
        h->swrm[0x1090u / 4u] = 1u << 2;
        h->swrm[(0x0530u + 8u) / 4u] = 0x01170223u;
        h->swrm[(0x0534u + 8u) / 4u] = 0x000du;
    }
    h->wcd[0x0050u] = 0x0du;
    h->wcd[0x0051u] = 0x01u;
    h->wcd[0x34b0u] = 0x5au;
    h->wcd[0x34ceu] = 0x05u;
}

static YudiMicHwOps make_ops(FakeHw *h) {
    YudiMicHwOps ops = {
        h,
        f_tlmm_rd, f_tlmm_wr,
        f_lpi_rd,  f_lpi_wr,
        f_slew_rd, f_slew_wr,
        f_mux_rd,  f_mux_wr,
        f_va_rd,   f_va_wr,
        f_tx_rd,   f_tx_wr,
        f_swrm_rd, f_swrm_wr,
        f_delay_us, f_sleep_ms
    };
    return ops;
}

static void test_route_amic1(void) {
    FakeHw h;
    init_fake_hw(&h, 0x01070000u, 1);
    YudiMicHwOps ops = make_ops(&h);
    YudiMicHwState st;

    assert(yudi_mic_hw_bringup_cfg(&ops, &st, YudiMicRouteAmic1, 0u, 16u, 24u) == 1);
    assert(st.stage == YudiMicStageReady);
    assert(st.slave_dev == 1u);
    assert(st.dev_id == 0x010du);
    assert(st.efuse == 0x5au);
    assert(st.bank_after == 1u);
    assert(st.channel_mask == 1u);
    assert(st.fifo_timeouts == 0u);
    assert(h.swrm_bank_switch_seen == 1u);

    /* LPI pins 0/1/2/14 with 4 mA + slew rate 1 */
    assert(h.lpi[0] == ((1u << 6) | (1u << 2) | 0u));
    assert(h.lpi[1] == ((1u << 6) | (1u << 2) | 2u));
    assert(h.lpi[2] == ((1u << 6) | (1u << 2) | 2u));
    assert(h.lpi[14] == ((1u << 6) | (1u << 2) | 2u));
    assert((h.slew & 0xffu) == 0x55u);
    assert((h.mux & 2u) == 0u);

    /* WCD938x AMIC1 / MICBIAS1 / ADC1 / DP1 ch1 lane 1 / Master Port 2 / TX_MACRO SWR_MIC4 */
    assert(h.wcd[0x3022u] == 0x63u);
    assert(h.wcd[0x3405u] == 0x11u);
    assert((h.wcd[0x3410u] & 0x0fu) == 0x05u);
    assert(h.wcd[0x300eu] == (0x20u | 16u));
    assert(h.wcd[0x0105u] == 0x01u);
    assert(h.wcd[0x0120u] == 0x01u && h.wcd[0x0130u] == 0x01u);
    assert(h.wcd[0x0128u] == 0x01u && h.wcd[0x0138u] == 0x01u);
    assert(h.swrm[0x1224u / 4u] == 0x01000001u && h.swrm[0x1264u / 4u] == 0x01000001u);
    assert((h.tx[0x0100u / 4u] & 0xfu) == 0x05u); /* SWR_MIC4 */
    assert(h.tx[0x0404u / 4u] == 24u);
    assert(h.tx[0x0400u / 4u] == 0x34u); /* initially muted */

    /* Unmute clears bit 0x10 */
    yudi_mic_hw_unmute(&ops, &st);
    assert(st.stage == YudiMicStageUnmuted);
    assert(h.tx[0x0400u / 4u] == 0x24u);

    /* Reverse teardown restores saved TLMM/LPI/slew/mux */
    yudi_mic_hw_teardown(&ops, &st);
    assert(st.teardown_ok == 1u);
    assert(st.stage == YudiMicStageStopped);
    assert(h.tlmm[0] == 0x123u && h.tlmm[1] == 0x000u);
    assert(h.lpi[0] == 0x11u && h.lpi[14] == 0x44u);
    assert(h.slew == 0xaa00u && h.mux == 0x0007u);
    assert(h.wcd[0x3022u] == 0x23u);
}

static void test_route_amic3(void) {
    FakeHw h;
    init_fake_hw(&h, 0x01070000u, 1);
    YudiMicHwOps ops = make_ops(&h);
    YudiMicHwState st;

    assert(yudi_mic_hw_bringup_cfg(&ops, &st, YudiMicRouteAmic3, 0u, 18u, 20u) == 1);
    assert(st.stage == YudiMicStageReady);
    assert(h.wcd[0x3025u] == 0x63u);
    assert((h.wcd[0x3127u] & 0x80u) == 0x80u);
    assert((h.wcd[0x3410u] & 0xf0u) == 0x30u);
    assert((h.wcd[0x300fu] & 0x1fu) == 18u);
    assert(h.wcd[0x0105u] == 0x02u);
    assert(h.wcd[0x0130u] == 0x02u && h.wcd[0x0138u] == 0x02u);
    assert(h.swrm[0x1264u / 4u] == 0x02000001u);
    assert((h.tx[0x0100u / 4u] & 0xfu) == 0x06u); /* SWR_MIC5 */

    yudi_mic_hw_teardown(&ops, &st);
    assert(st.teardown_ok == 1u);
    assert(h.wcd[0x3025u] == 0x23u);
}

static void test_error_rollback(void) {
    FakeHw h;
    YudiMicHwState st;

    /* Wrong SWRM version (v2.0 instead of SM8475 v1.7) fails cleanly and restores pins */
    init_fake_hw(&h, 0x02000000u, 1);
    YudiMicHwOps ops = make_ops(&h);
    assert(yudi_mic_hw_bringup_cfg(&ops, &st, YudiMicRouteAmic1, 0u, 16u, 24u) == 0);
    assert(st.stage == -YudiMicStageSwrmInit);
    assert(st.teardown_ok == 1u);
    assert(h.tlmm[0] == 0x123u && h.lpi[14] == 0x44u && h.slew == 0xaa00u && h.mux == 0x0007u);

    /* Missing slave fails at enumerate and restores pins */
    init_fake_hw(&h, 0x01070000u, 0);
    ops = make_ops(&h);
    assert(yudi_mic_hw_bringup_cfg(&ops, &st, YudiMicRouteAmic1, 0u, 16u, 24u) == 0);
    assert(st.stage == -YudiMicStageEnumerate);
    assert(st.teardown_ok == 1u);
    assert(h.tlmm[0] == 0x123u && h.lpi[0] == 0x11u);
}

static void put_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24);
}

static void test_audioreach_read_done_v2_offset_zero(void) {
    /* RD_SH_MEM_EP_DATA_BUFFER_DONE_V2 payload:
     *   +0 status=0, +4/+8 addr=0x1fb008000, +12 handle=0xb0f456a8,
     *   +16 data_size=960, +20 timestamp_lsw=0x12345678, +24 timestamp_msw=0x00000001
     * Upstream UniXNU-sheng PR #162: d+20/d+24 are timestamp, NOT offset; a.offset MUST be 0!
     */
    uint8_t pkt[GPR_HEADER_BYTES + 28];
    memset(pkt, 0, sizeof(pkt));
    const uint32_t total = (uint32_t)sizeof(pkt);
    put_le32(pkt + 0,  (GPR_VERSION & 0xfu) | ((GPR_HEADER_BYTES / 4u) << 4) | (total << 8));
    put_le32(pkt + 4,  GPR_DOMAIN_APPS | (GPR_DOMAIN_ADSP << 8));
    put_le32(pkt + 8,  YAR_IID_CAP_SHMEM);
    put_le32(pkt + 12, 0x2001u);
    put_le32(pkt + 16, 0x79000001u);
    put_le32(pkt + 20, YAR_OP_READ_DONE);

    uint8_t *d = pkt + GPR_HEADER_BYTES;
    put_le32(d + 0,  0u);           /* status */
    put_le32(d + 4,  0xfb008000u);  /* addr_lsw */
    put_le32(d + 8,  1u);           /* addr_msw */
    put_le32(d + 12, 0xb0f456a8u);  /* handle */
    put_le32(d + 16, 960u);         /* data_size */
    put_le32(d + 20, 0x12345678u);  /* timestamp_lsw (must NOT be parsed as offset!) */
    put_le32(d + 24, 0x00000001u);  /* timestamp_msw */

    YArAnswer a;
    assert(yar_parse(pkt, total, &a) == YArReadDone);
    assert(a.status == 0u);
    assert(a.address == 0x1fb008000ULL);
    assert(a.handle == 0xb0f456a8u);
    assert(a.data_bytes == 960u);
    assert(a.offset == 0u);
}

int main(void) {
    test_route_amic1();
    test_route_amic3();
    test_error_rollback();
    test_audioreach_read_done_v2_offset_zero();
    printf("yudi_mic_codec_host_test: ALL 4 SUITES PASS\n");
    return 0;
}

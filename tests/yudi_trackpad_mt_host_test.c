/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit tests for YudiTrackpadMtFrame (Item #10: magnetic keyboard cover
 * native Apple Multitouch MTCompactV7 0x31 framing for Xiaomi Pad 6 Max 14).
 *
 * Build & run:
 *   clang -std=c11 -O2 -Wall -Wextra -Werror \
 *     -I/Users/apple/.gemini/antigravity/brain/f45193ab-1d6a-4271-abf1-5ec673141e97/scratch/p0_refs/batch_d \
 *     -Ipackage tests/yudi_trackpad_mt_host_test.c package/YudiTrackpadMtFrame.c -o /tmp/yudi_tp_test && /tmp/yudi_tp_test
 */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "YudiTrackpadMtFrame.h"

struct decoded_contact {
    int32_t phys_x;
    int32_t phys_y;
    uint8_t cstate;
    uint8_t pressure;
    uint8_t slot_id;
};

static int32_t sign_ext13(uint32_t v) {
    v &= 0x1fffu;
    if (v & 0x1000u) return (int32_t)(v | ~0x1fffu);
    return (int32_t)v;
}

static void decode_contact(const uint8_t c[9], struct decoded_contact *out) {
    const uint32_t ux = (uint32_t)c[0] | (((uint32_t)c[1] & 0x1fu) << 8);
    const uint32_t uy = ((uint32_t)c[1] >> 5) | ((uint32_t)c[2] << 3) | (((uint32_t)c[3] & 0x03u) << 11);
    const int32_t raw_x = sign_ext13(ux);
    const int32_t raw_y = sign_ext13(uy);
    /* Apple HSTFrameParser mapping: phys_x = 2*raw_x, phys_y = 2*raw_y + 5000 */
    out->phys_x = 2 * raw_x;
    out->phys_y = 2 * raw_y + 5000;
    out->cstate = (uint8_t)((c[3] >> 5) & 0x07u);
    out->pressure = c[7];
    out->slot_id = (uint8_t)(c[8] & 0x0fu);
}

static uint32_t decode_ts21(const uint8_t hdr[4]) {
    const uint32_t w = (uint32_t)hdr[1] | ((uint32_t)hdr[2] << 8) | ((uint32_t)hdr[3] << 16);
    return (w >> 3) & 0x1fffffu;
}

static void set_finger(uint8_t *pkt, uint32_t idx, uint8_t active, uint8_t id, uint16_t x, uint16_t y) {
    uint8_t *p = pkt + 2 + 6 * idx;
    p[0] = active ? 0x07u : 0x00u;
    p[1] = id;
    p[2] = (uint8_t)(x & 0xffu);
    p[3] = (uint8_t)(x >> 8);
    p[4] = (uint8_t)(y & 0xffu);
    p[5] = (uint8_t)(y >> 8);
}

static void test_single_finger_bounds_and_release(void) {
    struct yudi_mt st;
    memset(&st, 0, sizeof(st));
    struct yudi_mt_batch out;

    /* Corner (0,0) press -> phys (-5200, 0), cstate=3 (start), pressure=100 */
    uint8_t pkt[WN8030_TOUCHPAD_REPORT] = {0};
    pkt[0] = WN8030_TOUCHPAD_ID;
    pkt[1] = 0x01u; /* left click */
    set_finger(pkt, 0, 1, 10, 0, 0);
    pkt[WN8030_TOUCHPAD_REPORT - 1] = 1;

    assert(yudi_mt_report(&st, pkt, 100, &out) == 1);
    assert(out.length[0] == 4 + 9);
    assert(out.data[0][0] == YUDI_MT_ID);
    assert((out.data[0][1] & 1u) == 1u);
    struct decoded_contact dc;
    decode_contact(out.data[0] + 4, &dc);
    assert(dc.phys_x == -5200 && dc.phys_y == 0);
    assert(dc.cstate == 3 && dc.pressure == 100 && dc.slot_id == 1);

    /* Opposite corner (2880,1800) move -> phys (+5200, +6500), cstate=4 (touching) */
    uint32_t ts1 = decode_ts21(out.data[0]);
    pkt[1] = 0x00u;
    set_finger(pkt, 0, 1, 10, YUDI_TP_X_MAX, YUDI_TP_Y_MAX);
    assert(yudi_mt_report(&st, pkt, 113, &out) == 1);
    uint32_t ts2 = decode_ts21(out.data[0]);
    assert(ts2 > ts1);
    decode_contact(out.data[0] + 4, &dc);
    assert(dc.phys_x == 5200 && dc.phys_y == 6500);
    assert(dc.cstate == 4 && dc.pressure == 10 && dc.slot_id == 1);

    /* Lift -> retirement frame (cstate=7) + empty 4-byte frame with monotonic ts */
    memset(pkt, 0, sizeof(pkt));
    pkt[0] = WN8030_TOUCHPAD_ID;
    assert(yudi_mt_report(&st, pkt, 126, &out) == 2);
    assert(out.length[0] == 4 + 9);
    decode_contact(out.data[0] + 4, &dc);
    assert(dc.cstate == 7 && dc.pressure == 0 && dc.slot_id == 1);
    assert(out.length[1] == 4);
    assert(decode_ts21(out.data[1]) > decode_ts21(out.data[0]));
    assert(st.fingers_down == 0);
    printf("PASS: test_single_finger_bounds_and_release\n");
}

static void test_five_finger_split_reassembly(void) {
    struct yudi_mt st;
    memset(&st, 0, sizeof(st));
    struct yudi_mt_batch out;

    /* Packet 1: count=5, 3 fingers */
    uint8_t p1[WN8030_TOUCHPAD_REPORT] = {0};
    p1[0] = WN8030_TOUCHPAD_ID;
    set_finger(p1, 0, 1, 1, 300, 400);
    set_finger(p1, 1, 1, 2, 900, 500);
    set_finger(p1, 2, 1, 3, 1500, 600);
    p1[WN8030_TOUCHPAD_REPORT - 1] = 5;
    assert(yudi_mt_report(&st, p1, 500, &out) == 0); /* staged, awaiting continuation */
    assert(st.staged_packets_left == 1);

    /* Packet 2: count=0 continuation within 25 ms with remaining 2 fingers */
    uint8_t p2[WN8030_TOUCHPAD_REPORT] = {0};
    p2[0] = WN8030_TOUCHPAD_ID;
    set_finger(p2, 0, 1, 4, 2100, 700);
    set_finger(p2, 1, 1, 5, 2600, 800);
    p2[WN8030_TOUCHPAD_REPORT - 1] = 0;
    assert(yudi_mt_report(&st, p2, 504, &out) == 1);
    assert(out.length[0] == 4 + 9 * 5);
    assert(st.fingers_down == 5 && st.max_fingers == 5 && st.wide >= 1);

    for (unsigned i = 0; i < 5; ++i) {
        struct decoded_contact dc;
        decode_contact(out.data[0] + 4 + 9 * i, &dc);
        assert(dc.cstate == 3);
        assert(dc.slot_id >= 1 && dc.slot_id <= 15);
        assert(dc.phys_x >= -5200 && dc.phys_x <= 5200);
        assert(dc.phys_y >= 0 && dc.phys_y <= 6500);
    }
    printf("PASS: test_five_finger_split_reassembly\n");
}

static void test_single_wide_five_finger_packet(void) {
    struct yudi_mt st;
    memset(&st, 0, sizeof(st));
    struct yudi_mt_batch out;

    /* 33-byte single wide packet carrying 5 slots directly */
    uint8_t wide[3 + 6 * 5] = {0};
    wide[0] = WN8030_TOUCHPAD_ID;
    for (uint8_t i = 0; i < 5; ++i) {
        set_finger(wide, i, 1, (uint8_t)(20 + i), (uint16_t)(200 + i * 500), (uint16_t)(300 + i * 200));
    }
    wide[sizeof(wide) - 1] = 5;

    assert(yudi_mt_report_len(&st, wide, sizeof(wide), 700, &out) == 1);
    assert(out.length[0] == 4 + 9 * 5);
    assert(st.single_wide == 1 && st.max_fingers == 5);
    printf("PASS: test_single_wide_five_finger_packet\n");
}

static void test_jump_after_gap_retires_and_avoids_slot_reuse(void) {
    struct yudi_mt st;
    memset(&st, 0, sizeof(st));
    struct yudi_mt_batch out;

    uint8_t pkt[WN8030_TOUCHPAD_REPORT] = {0};
    pkt[0] = WN8030_TOUCHPAD_ID;
    set_finger(pkt, 0, 1, 7, 200, 200);
    pkt[WN8030_TOUCHPAD_REPORT - 1] = 1;
    assert(yudi_mt_report(&st, pkt, 1000, &out) == 1);
    struct decoded_contact first;
    decode_contact(out.data[0] + 4, &first);
    assert(first.slot_id == 1);

    /* Same contact_id jumps by >300 counts after >60 ms gap -> retire old slot 1, assign slot 2 */
    set_finger(pkt, 0, 1, 7, 2000, 1500);
    assert(yudi_mt_report(&st, pkt, 1100, &out) == 1);
    assert(st.restarts == 1);
    assert(out.length[0] == 4 + 9 * 2);
    struct decoded_contact retired, reborn;
    decode_contact(out.data[0] + 4, &retired);
    decode_contact(out.data[0] + 4 + 9, &reborn);
    assert(retired.cstate == 7 && retired.slot_id == 1);
    assert(reborn.cstate == 3 && reborn.slot_id != 1);
    printf("PASS: test_jump_after_gap_retires_and_avoids_slot_reuse\n");
}

int main(void) {
    test_single_finger_bounds_and_release();
    test_five_finger_split_reassembly();
    test_single_wide_five_finger_packet();
    test_jump_after_gap_retires_and_avoids_slot_reuse();
    printf("ALL 4 YudiTrackpadMtFrame host tests PASSED!\n");
    return 0;
}

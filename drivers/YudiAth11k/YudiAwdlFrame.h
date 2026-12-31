/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host-testable AWDL frame classification for WCN6855 / ath11k.
 * Apple AWDL uses the vendor-specific action OUI 00:17:F2. */
#ifndef YUDI_AWDL_FRAME_H
#define YUDI_AWDL_FRAME_H
#include <stddef.h>
#include <stdint.h>
#include <string.h>

enum {
    YUDI_AWDL_SOCIAL_CH6 = 2437,
    YUDI_AWDL_SOCIAL_CH44 = 5220,
    YUDI_AWDL_SOCIAL_CH149 = 5745,
};

static const uint8_t yudi_awdl_bssid[6] = {0x00, 0x25, 0x00, 0xff, 0x94, 0x73};
static const uint8_t yudi_awdl_oui[3] = {0x00, 0x17, 0xf2};

static inline int yudi_awdl_is_social_freq(uint32_t mhz)
{
    return mhz == 2437u || mhz == 5220u || mhz == 5745u;
}

static inline void yudi_awdl_derive_mac(const uint8_t primary[6], uint8_t out[6])
{
    memcpy(out, primary, 6);
    out[0] = (uint8_t)(((primary[0] ^ 0x04u) & 0xfcu) | 0x02u);
}

/* 802.11 management action with Apple OUI. Returns 1 when the frame is AWDL. */
static inline int yudi_awdl_is_action(const uint8_t *dot11, size_t len)
{
    if (!dot11 || len < 24u + 4u) {
        return 0;
    }
    const uint16_t fc = (uint16_t)(dot11[0] | ((uint16_t)dot11[1] << 8));
    if ((fc & 0x00fcu) != 0x00d0u) { /* management action */
        return 0;
    }
    const uint8_t *body = dot11 + 24;
    /* category 127 = vendor specific */
    if (body[0] != 127u) {
        return 0;
    }
    return body[1] == yudi_awdl_oui[0] && body[2] == yudi_awdl_oui[1] && body[3] == yudi_awdl_oui[2];
}

/* Software TX window used while a remain-on-channel dwell is active.
 * 32 frames * 1500 B is a queue depth, not a measured AirDrop rate. */
enum { YUDI_AWDL_TX_INFLIGHT = 32 };

/* Decapsulate an 802.11 AWDL Data frame (non-QoS 0x0008, QoS 0x0088, QoS+HTC 0x8088,
 * or 4-addr) carrying an LLC/SNAP header (AA AA 03 ...) into an Ethernet II frame.
 * Returns Ethernet frame length (14 + payload) on success, or 0 on invalid/truncated input. */
static inline size_t yudi_awdl_data_to_eth(const uint8_t *dot11, size_t len,
                                           uint8_t *eth_out, size_t eth_cap)
{
    if (!dot11 || !eth_out || len < 24u || eth_cap < 14u) {
        return 0u;
    }
    const uint16_t fc = (uint16_t)(dot11[0] | ((uint16_t)dot11[1] << 8));
    if ((fc & 0x000cu) != 0x0008u) { /* must be 802.11 Data */
        return 0u;
    }
    const uint8_t subtype = (uint8_t)((fc >> 4) & 0x0fu);
    if ((subtype & 0x04u) != 0u) { /* Null / CF-Ack / CF-Poll carry no MSDU */
        return 0u;
    }
    if (memcmp(dot11 + 16, yudi_awdl_bssid, 6) != 0) {
        return 0u;
    }
    size_t hdr_len = 24u;
    if ((fc & 0x0300u) == 0x0300u) { /* 4-address frame (ToDS=1 && FromDS=1) */
        hdr_len += 6u;
    }
    if ((subtype & 0x08u) != 0u) { /* QoS Data */
        /* WCN6855 DP_RX_DECAP_TYPE_NATIVE_WIFI strips the 2-byte QoS Control field
         * while keeping FC bit 0x0080 set, placing LLC/SNAP directly at byte +24. */
        if ((fc & 0x0300u) != 0x0300u && (fc & 0x8000u) == 0u &&
            len >= 32u &&
            dot11[24] == 0xaau && dot11[25] == 0xaau && dot11[26] == 0x03u &&
            !(len >= 34u && dot11[26] == 0xaau && dot11[27] == 0xaau && dot11[28] == 0x03u)) {
            hdr_len = 24u;
        } else {
            hdr_len += 2u;
            if ((fc & 0x8000u) != 0u) { /* +HTC / Order bit */
                hdr_len += 4u;
            }
        }
    }
    if (len < hdr_len + 8u) {
        return 0u;
    }
    const uint8_t *llc = dot11 + hdr_len;
    if (llc[0] != 0xaau || llc[1] != 0xaau || llc[2] != 0x03u) {
        return 0u;
    }
    uint8_t et0, et1;
    const uint8_t *payload;
    size_t payload_len;
    if (llc[3] == yudi_awdl_oui[0] && llc[4] == yudi_awdl_oui[1] && llc[5] == yudi_awdl_oui[2] &&
        llc[6] == 0x08u && llc[7] == 0x00u) {
        /* Apple AWDL LLC/SNAP (AA AA 03 00 17 F2 08 00) + 8-byte AWDL data subheader
         * (03 04 <seq_le16> 00 00 <ethertype_be16>). */
        if (len < hdr_len + 16u) {
            return 0u;
        }
        et0 = llc[14];
        et1 = llc[15];
        payload = llc + 16u;
        payload_len = len - (hdr_len + 16u);
    } else {
        et0 = llc[6];
        et1 = llc[7];
        payload = llc + 8u;
        payload_len = len - (hdr_len + 8u);
    }
    if (payload_len > 1500u || 14u + payload_len > eth_cap) {
        return 0u;
    }
    memcpy(eth_out, dot11 + 4, 6);
    memcpy(eth_out + 6, dot11 + 10, 6);
    eth_out[12] = et0;
    eth_out[13] = et1;
    if (payload_len > 0u) {
        memcpy(eth_out + 14, payload, payload_len);
    }
    return 14u + payload_len;
}

#endif

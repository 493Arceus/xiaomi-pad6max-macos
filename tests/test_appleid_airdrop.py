#!/usr/bin/env python3
"""Host checks (T1..T5) for yudi Apple ID NVV3 identity and WCN6855 software AWDL."""
from __future__ import annotations

import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import patch_yudi_adt  # noqa: E402
import yudi_identity  # noqa: E402


class TestAppleIdAirdrop(unittest.TestCase):
    # ------------------------------------------------------------------
    # T1: YudiAwdlFrame.h under ASan + UBSan
    # ------------------------------------------------------------------
    def test_t1_awdl_frame_asan_ubsan(self) -> None:
        src = r"""
#include "YudiAwdlFrame.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static void fill_addrs(uint8_t *f) {
    uint8_t da[6] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0x01};
    uint8_t sa[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    memcpy(f + 4, da, 6);
    memcpy(f + 10, sa, 6);
    memcpy(f + 16, yudi_awdl_bssid, 6);
}

static void fill_snap(uint8_t *p, uint8_t et0, uint8_t et1, const uint8_t *pay, size_t plen) {
    p[0] = 0xaa; p[1] = 0xaa; p[2] = 0x03;
    p[3] = 0x00; p[4] = 0x00; p[5] = 0x00;
    p[6] = et0;  p[7] = et1;
    if (plen) memcpy(p + 8, pay, plen);
}

int main(void) {
    uint8_t primary[6] = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55};
    uint8_t awdl[6];
    yudi_awdl_derive_mac(primary, awdl);
    assert((awdl[0] & 0x03u) == 0x02u);
    assert(yudi_awdl_is_social_freq(2437));
    assert(yudi_awdl_is_social_freq(5220));
    assert(yudi_awdl_is_social_freq(5745));
    assert(!yudi_awdl_is_social_freq(5180));

    /* Action frame positive + negative */
    uint8_t act[32] = {0};
    act[0] = 0xd0;
    act[24] = 127;
    act[25] = 0x00; act[26] = 0x17; act[27] = 0xf2;
    assert(yudi_awdl_is_action(act, sizeof act) == 1);
    assert(yudi_awdl_is_action(act, 27) == 0);
    act[26] = 0x00;
    assert(yudi_awdl_is_action(act, sizeof act) == 0);
    assert(YUDI_AWDL_TX_INFLIGHT == 32);

    const uint8_t pay[4] = {0x60, 0x00, 0xde, 0xad};
    uint8_t eth[1600];

    /* 1. Non-QoS Data (fc=0x0008, 24+8 = 32B hdr) */
    uint8_t f_nonqos[32 + 4] = {0};
    f_nonqos[0] = 0x08; f_nonqos[1] = 0x00;
    fill_addrs(f_nonqos);
    fill_snap(f_nonqos + 24, 0x86, 0xdd, pay, sizeof pay);
    size_t n = yudi_awdl_data_to_eth(f_nonqos, sizeof f_nonqos, eth, sizeof eth);
    assert(n == 14u + sizeof pay);
    assert(eth[12] == 0x86 && eth[13] == 0xdd);
    assert(memcmp(eth + 14, pay, sizeof pay) == 0);

    /* 2. Apple QoS Data (fc=0x0088, 26+8 = 34B hdr) */
    uint8_t f_qos[34 + 4] = {0};
    f_qos[0] = 0x88; f_qos[1] = 0x00;
    fill_addrs(f_qos);
    fill_snap(f_qos + 26, 0x86, 0xdd, pay, sizeof pay);
    n = yudi_awdl_data_to_eth(f_qos, sizeof f_qos, eth, sizeof eth);
    assert(n == 14u + sizeof pay);
    assert(eth[12] == 0x86 && eth[13] == 0xdd);
    assert(memcmp(eth + 14, pay, sizeof pay) == 0);

    /* 3. QoS + HTC Data (fc=0x8088, 30+8 = 38B hdr) */
    uint8_t f_htc[38 + 4] = {0};
    f_htc[0] = 0x88; f_htc[1] = 0x80;
    fill_addrs(f_htc);
    fill_snap(f_htc + 30, 0x08, 0x00, pay, sizeof pay);
    n = yudi_awdl_data_to_eth(f_htc, sizeof f_htc, eth, sizeof eth);
    assert(n == 14u + sizeof pay);
    assert(eth[12] == 0x08 && eth[13] == 0x00);
    assert(memcmp(eth + 14, pay, sizeof pay) == 0);

    /* 4. 4-addr QoS Data (fc=0x0388, 32+8 = 40B hdr) */
    uint8_t f_4a[40 + 4] = {0};
    f_4a[0] = 0x88; f_4a[1] = 0x03;
    fill_addrs(f_4a);
    fill_snap(f_4a + 32, 0x86, 0xdd, pay, sizeof pay);
    n = yudi_awdl_data_to_eth(f_4a, sizeof f_4a, eth, sizeof eth);
    assert(n == 14u + sizeof pay);
    assert(memcmp(eth + 14, pay, sizeof pay) == 0);

    /* 5. Truncated frames -> 0, zero OOB reads */
    assert(yudi_awdl_data_to_eth(f_nonqos, 23, eth, sizeof eth) == 0);
    assert(yudi_awdl_data_to_eth(f_nonqos, 31, eth, sizeof eth) == 0);
    assert(yudi_awdl_data_to_eth(f_qos, 33, eth, sizeof eth) == 0);
    assert(yudi_awdl_data_to_eth(f_htc, 37, eth, sizeof eth) == 0);

    /* 6. Null / QoS-Null subtypes -> 0 */
    uint8_t f_null[40] = {0};
    fill_addrs(f_null);
    f_null[0] = 0x48;
    assert(yudi_awdl_data_to_eth(f_null, sizeof f_null, eth, sizeof eth) == 0);
    f_null[0] = 0xc8;
    assert(yudi_awdl_data_to_eth(f_null, sizeof f_null, eth, sizeof eth) == 0);

    /* 7. Wrong BSSID -> 0 */
    uint8_t f_bad_bssid[34 + 4];
    memcpy(f_bad_bssid, f_qos, sizeof f_qos);
    f_bad_bssid[16] ^= 0xff;
    assert(yudi_awdl_data_to_eth(f_bad_bssid, sizeof f_bad_bssid, eth, sizeof eth) == 0);

    /* 8. Non-SNAP LLC -> 0 */
    uint8_t f_bad_llc[34 + 4];
    memcpy(f_bad_llc, f_qos, sizeof f_qos);
    f_bad_llc[26 + 2] = 0x04;
    assert(yudi_awdl_data_to_eth(f_bad_llc, sizeof f_bad_llc, eth, sizeof eth) == 0);

    /* 9. Oversized payload (> 1500 B) -> 0 */
    uint8_t f_big[34 + 1501] = {0};
    f_big[0] = 0x88; f_big[1] = 0x00;
    fill_addrs(f_big);
    fill_snap(f_big + 26, 0x86, 0xdd, NULL, 0);
    assert(yudi_awdl_data_to_eth(f_big, sizeof f_big, eth, sizeof eth) == 0);

    /* 10. Small eth_cap -> 0 */
    assert(yudi_awdl_data_to_eth(f_qos, sizeof f_qos, eth, 14 + sizeof pay - 1) == 0);

    puts("T1_PASS");
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            c = Path(td) / "t1.c"
            exe = Path(td) / "t1"
            c.write_text(src, encoding="utf-8")
            subprocess.run(
                [
                    "clang", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                    "-Wall", "-Wextra", "-Werror",
                    "-I", str(ROOT / "drivers/YudiAth11k"),
                    str(c), "-o", str(exe),
                ],
                check=True,
            )
            res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertIn("T1_PASS", res.stdout)

    # ------------------------------------------------------------------
    # T2: Real YudiAwdlRadio.c under mock mac80211/lx_plat + ASan/UBSan
    #     AND static .bss + .data < 2048 B check on YudiAwdlRadio.o
    # ------------------------------------------------------------------
    def test_t2_awdl_radio_harness_and_bss_budget(self) -> None:
        mock_headers = {
            "lx_pci.h": "#ifndef LX_PCI_H\n#define LX_PCI_H\n#endif\n",
            "lx_plat.h": """
#ifndef LX_PLAT_H
#define LX_PLAT_H
#include <stddef.h>
#include <stdint.h>
struct lx_platform {
    uint64_t (*now_ms)(void);
    void *(*alloc)(size_t);
    void (*free)(void *);
};
extern const struct lx_platform *lx_plat;
#endif
""",
            "nw_abi.h": """
#ifndef NW_ABI_H
#define NW_ABI_H
#include <stdint.h>
enum { NW_STA_OFF, NW_STA_IDLE, NW_STA_SCANNING, NW_STA_AUTH, NW_STA_ASSOC, NW_STA_KEYS, NW_STA_UP };
struct nw_wifi_status { uint32_t state; };
void nw_wifi_status_get(struct nw_wifi_status *st);
#endif
""",
            "nw_mac80211.h": """
#ifndef NW_MAC80211_H
#define NW_MAC80211_H
struct ieee80211_hw;
struct ieee80211_ops;
struct ieee80211_hw *nw_wifi_hw(void);
const struct ieee80211_ops *nw_wifi_ops(void);
#endif
""",
            "linux/ieee80211.h": "#ifndef LINUX_IEEE80211_H\n#define LINUX_IEEE80211_H\n#endif\n",
            "net/mac80211.h": """
#ifndef NET_MAC80211_H
#define NET_MAC80211_H
#include <stddef.h>
#include <stdint.h>
enum nl80211_band { NL80211_BAND_2GHZ = 0, NL80211_BAND_5GHZ = 1, NUM_NL80211_BANDS = 2 };
enum ieee80211_roc_type { IEEE80211_ROC_TYPE_NORMAL = 0 };
struct ieee80211_channel { uint16_t center_freq; };
struct ieee80211_supported_band { int n_channels; struct ieee80211_channel *channels; };
struct wiphy { struct ieee80211_supported_band *bands[NUM_NL80211_BANDS]; };
struct ieee80211_hw { struct wiphy *wiphy; };
struct ieee80211_vif { uint8_t addr[6]; };
struct ieee80211_tx_control { int dummy; };
struct ieee80211_tx_info { struct { struct ieee80211_vif *vif; } control; };
struct sk_buff {
    uint8_t *head;
    uint8_t *data;
    unsigned len;
    uint8_t cb[64];
};
#define IEEE80211_SKB_CB(skb) ((struct ieee80211_tx_info *)((skb)->cb))
struct ieee80211_ops {
    int (*remain_on_channel)(struct ieee80211_hw *hw, struct ieee80211_vif *vif,
                             struct ieee80211_channel *chan, int duration,
                             enum ieee80211_roc_type type);
    int (*cancel_remain_on_channel)(struct ieee80211_hw *hw, struct ieee80211_vif *vif);
    void (*tx)(struct ieee80211_hw *hw, struct ieee80211_tx_control *ctl, struct sk_buff *skb);
};
struct sk_buff *alloc_skb(unsigned size, int gfp);
void skb_reserve(struct sk_buff *skb, unsigned len);
uint8_t *skb_put(struct sk_buff *skb, unsigned len);
#endif
""",
        }
        harness = r"""
#include "lx_plat.h"
#include "nw_abi.h"
#include "nw_mac80211.h"
#include <net/mac80211.h>
#include "YudiAwdlAbi.h"
#include "YudiAwdlFrame.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void yudi_awdl_roc_ready(void);
extern void yudi_awdl_roc_expired(void);
extern void yudi_awdl_step(void);
extern int yudi_awdl_tx_pending(void);
extern int yudi_awdl_rx_frame(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz);

static uint64_t g_now_ms = 1000;
static int g_coex_busy = 0;
static uint32_t g_sta_state = NW_STA_UP;
static int g_roc_calls = 0;
static uint32_t g_last_roc_freq = 0;
static int g_cancel_calls = 0;
static int g_tx_calls = 0;
static int g_alloc_skb_calls = 0;
static int g_bt_edges[16];
static int g_bt_edge_n = 0;
static int g_rx_data_calls = 0;
static size_t g_rx_data_len = 0;
static uint64_t g_last_act_ts = 0;

static uint64_t mock_now_ms(void) { return g_now_ms; }
static void *mock_alloc(size_t n) { return malloc(n); }
static void mock_free(void *p) { free(p); }
static const struct lx_platform g_plat = { mock_now_ms, mock_alloc, mock_free };
const struct lx_platform *lx_plat = &g_plat;

static struct ieee80211_channel g_ch2[] = { {2437} };
static struct ieee80211_channel g_ch5[] = { {5220}, {5745} };
static struct ieee80211_supported_band g_sb2 = { 1, g_ch2 };
static struct ieee80211_supported_band g_sb5 = { 2, g_ch5 };
static struct wiphy g_wiphy = { { &g_sb2, &g_sb5 } };
static struct ieee80211_hw g_hw = { &g_wiphy };
static struct ieee80211_vif g_vif = { { 0x02, 0x11, 0x22, 0x33, 0x44, 0x55 } };

static int mock_roc(struct ieee80211_hw *hw, struct ieee80211_vif *vif,
                    struct ieee80211_channel *chan, int duration, enum ieee80211_roc_type type) {
    (void)hw; (void)vif; (void)type;
    assert(duration == 50);
    g_roc_calls++;
    g_last_roc_freq = chan->center_freq;
    return 0;
}
static int mock_cancel(struct ieee80211_hw *hw, struct ieee80211_vif *vif) {
    (void)hw; (void)vif;
    g_cancel_calls++;
    return 0;
}
static void mock_tx(struct ieee80211_hw *hw, struct ieee80211_tx_control *ctl, struct sk_buff *skb) {
    (void)hw; (void)ctl;
    g_tx_calls++;
    free(skb->head);
    free(skb);
}
static const struct ieee80211_ops g_ops = { mock_roc, mock_cancel, mock_tx };

struct ieee80211_hw *nw_wifi_hw(void) { return &g_hw; }
const struct ieee80211_ops *nw_wifi_ops(void) { return &g_ops; }
struct ieee80211_vif *nw_wifi_sta_vif(void) { return &g_vif; }
int nw_sta_coex_busy(void) { return g_coex_busy; }
void nw_wifi_status_get(struct nw_wifi_status *st) { st->state = g_sta_state; }

struct sk_buff *alloc_skb(unsigned size, int gfp) {
    (void)gfp;
    g_alloc_skb_calls++;
    struct sk_buff *s = (struct sk_buff *)calloc(1, sizeof *s);
    s->head = (uint8_t *)calloc(1, size);
    s->data = s->head;
    return s;
}
void skb_reserve(struct sk_buff *skb, unsigned len) { skb->data += len; }
uint8_t *skb_put(struct sk_buff *skb, unsigned len) {
    uint8_t *p = skb->data + skb->len;
    skb->len += len;
    return p;
}

static void on_bt(int active) {
    if (g_bt_edge_n < 16) g_bt_edges[g_bt_edge_n++] = active;
}
static void on_rx(const uint8_t *eth, size_t len) {
    (void)eth;
    g_rx_data_calls++;
    g_rx_data_len = len;
}
static void on_act(const struct nw_wifi_awdl_action_meta *meta, const uint8_t *body, size_t len) {
    (void)body; (void)len;
    g_last_act_ts = meta->rx_ts_us;
}

int main(void) {
    struct nw_wifi_awdl_events ev = { on_rx, NULL, on_bt, on_act };
    nw_wifi_awdl_set_events(&ev);
    uint16_t seq[4] = { 2437, 0, 5220, 5745 };
    assert(nw_wifi_awdl_set_chanseq(seq, 4) == 0);

    uint8_t mac[6] = {0x06, 0x11, 0x22, 0x33, 0x44, 0x55};
    /* 1. Zero synchronous mac80211/alloc_skb calls from XNU callers */
    assert(nw_wifi_awdl_configure(1, 2, mac) == 0);
    assert(g_roc_calls == 0 && g_cancel_calls == 0 && g_tx_calls == 0 && g_alloc_skb_calls == 0);

    uint8_t dst[6] = {0xff, 0xff, 0xff, 0xff, 0xff, 0xff};
    uint8_t body[16] = {0x7f, 0x00, 0x17, 0xf2, 0x08, 0x01};
    assert(nw_wifi_awdl_tx_action(dst, 2437, body, sizeof body) == 0);
    uint8_t eth[64] = {0};
    eth[12] = 0x86; eth[13] = 0xdd;
    assert(nw_wifi_awdl_tx(eth, sizeof eth) == 0);
    assert(g_roc_calls == 0 && g_cancel_calls == 0 && g_tx_calls == 0 && g_alloc_skb_calls == 0);

    /* 2. First worker step starts ROC on 2437 and fires bt_coex_changed(1) */
    yudi_awdl_step();
    assert(g_roc_calls == 1 && g_last_roc_freq == 2437);
    assert(g_bt_edge_n == 1 && g_bt_edges[0] == 1);
    assert(g_tx_calls == 0);

    /* 3. ROC ready -> tx_pending=1 -> step drains queued action + data frames */
    yudi_awdl_roc_ready();
    assert(yudi_awdl_tx_pending() == 1);
    yudi_awdl_step();
    assert(g_tx_calls == 2);
    assert(yudi_awdl_tx_pending() == 0);

    /* 4. coex_busy=1 preempts active ROC + fires bt_coex_changed(0) */
    g_coex_busy = 1;
    g_now_ms += 10;
    yudi_awdl_step();
    assert(g_cancel_calls == 1);
    assert(g_bt_edge_n == 2 && g_bt_edges[1] == 0);

    /* Stays preempted while coex_busy=1 */
    g_now_ms += 500;
    yudi_awdl_step();
    assert(g_roc_calls == 1);
    g_coex_busy = 0;

    /* 5. After coex clears, rotates across non-zero chanseq: 2437 -> 5220 -> 5745 -> 2437 */
    yudi_awdl_step();
    assert(g_roc_calls == 2 && g_last_roc_freq == 2437);
    assert(g_bt_edge_n == 3 && g_bt_edges[2] == 1);

    /* yudi_awdl_roc_expired() must NEVER reentrantly call ops->remain_on_channel */
    g_now_ms += 50;
    yudi_awdl_roc_expired();
    assert(g_roc_calls == 2);
    assert(g_bt_edge_n == 4 && g_bt_edges[3] == 0);

    /* 6. Associated idle gap >= 192 ms */
    g_now_ms += 191;
    yudi_awdl_step();
    assert(g_roc_calls == 2);
    g_now_ms += 1;
    yudi_awdl_step();
    assert(g_roc_calls == 3 && g_last_roc_freq == 5220);

    /* Next rotation -> 5745 */
    g_now_ms += 50;
    yudi_awdl_roc_expired();
    g_now_ms += 192;
    yudi_awdl_step();
    assert(g_roc_calls == 4 && g_last_roc_freq == 5745);

    /* 7. Active TX pending uses 56 ms gap and wraps back to 2437 */
    g_now_ms += 50;
    yudi_awdl_roc_expired();
    assert(nw_wifi_awdl_tx(eth, sizeof eth) == 0);
    g_now_ms += 55;
    yudi_awdl_step();
    assert(g_roc_calls == 4);
    g_now_ms += 1;
    yudi_awdl_step();
    assert(g_roc_calls == 5 && g_last_roc_freq == 2437);

    /* 8. RX action sets rx_ts_us = now_ms * 1000, RX Apple QoS Data (0x0088) decapsulates */
    uint8_t rx_act[40] = {0};
    rx_act[0] = 0xd0;
    rx_act[24] = 127; rx_act[25] = 0x00; rx_act[26] = 0x17; rx_act[27] = 0xf2;
    assert(yudi_awdl_rx_frame(rx_act, sizeof rx_act, -45, 2437) == 1);
    assert(g_last_act_ts == g_now_ms * 1000ULL);

    uint8_t rx_qos[34 + 8] = {0};
    rx_qos[0] = 0x88; rx_qos[1] = 0x00;
    memcpy(rx_qos + 16, yudi_awdl_bssid, 6);
    rx_qos[26] = 0xaa; rx_qos[27] = 0xaa; rx_qos[28] = 0x03;
    rx_qos[32] = 0x86; rx_qos[33] = 0xdd;
    assert(yudi_awdl_rx_frame(rx_qos, sizeof rx_qos, -40, 2437) == 1);
    assert(g_rx_data_calls == 1 && g_rx_data_len == 14 + 8);

    /* Truncated QoS Data increments rx_dropped without OOB read */
    assert(yudi_awdl_rx_frame(rx_qos, 30, -40, 2437) == 1);
    struct nw_wifi_awdl_status st;
    nw_wifi_awdl_status_get(&st);
    assert(st.rx_dropped == 1);

    /* 9. Sleep quiesce schedules cancel asynchronously (never synchronous) */
    int cancels_before = g_cancel_calls;
    nw_wifi_awdl_sleep_quiesce();
    assert(g_cancel_calls == cancels_before);
    assert(yudi_awdl_tx_pending() == 1);
    yudi_awdl_step();
    assert(g_cancel_calls == cancels_before + 1);

    puts("T2_PASS");
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as td:
            inc = Path(td) / "mock_inc"
            for rel, content in mock_headers.items():
                p = inc / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            harness_c = Path(td) / "t2.c"
            harness_c.write_text(harness, encoding="utf-8")
            radio_o = Path(td) / "YudiAwdlRadio.o"
            exe = Path(td) / "t2"

            # Compile standalone YudiAwdlRadio.o (no sanitizers) to check exact static .data + .bss budget
            subprocess.run(
                [
                    "clang", "-O2", "-Wall", "-Wextra", "-Werror",
                    "-I", str(inc),
                    "-I", str(ROOT / "package"),
                    "-I", str(ROOT / "drivers/YudiAth11k"),
                    "-c", str(ROOT / "drivers/YudiAth11k/YudiAwdlRadio.c"),
                    "-o", str(radio_o),
                ],
                check=True,
            )
            size_out = subprocess.check_output(["size", "-m", str(radio_o)], text=True)
            data_bss = 0
            for m in re.finditer(r"Section (?:\((?:__DATA|__DATA_DIRTY),\s*)?__(?:data|bss|common)\)?:\s*(\d+)", size_out):
                data_bss += int(m.group(1))
            self.assertGreater(data_bss, 0, f"YudiAwdlRadio.o static .data+.bss parser matched 0 bytes:\n{size_out}")
            self.assertLess(data_bss, 2048, f"YudiAwdlRadio.o static .data+.bss={data_bss} >= 2048:\n{size_out}")

            # Compile & run full harness with ASan + UBSan
            subprocess.run(
                [
                    "clang", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                    "-Wall", "-Wextra", "-Werror",
                    "-I", str(inc),
                    "-I", str(ROOT / "package"),
                    "-I", str(ROOT / "drivers/YudiAth11k"),
                    str(ROOT / "drivers/YudiAth11k/YudiAwdlRadio.c"),
                    str(harness_c),
                    "-o", str(exe),
                ],
                check=True,
            )
            res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertIn("T2_PASS", res.stdout)

    # ------------------------------------------------------------------
    # T3: WifiAwdlIoucRing.h + WifiAwdlCore.h under ASan + UBSan
    # ------------------------------------------------------------------
    def test_t3_iouc_ring_and_awdl_core_asan_ubsan(self) -> None:
        src = r"""
#include "YudiAwdlAbi.h"
#include "WifiAwdlIoucRing.h"
#include "WifiAwdlCore.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_cfg_calls = 0;
static int g_last_en = -1;
static int g_quiesce_calls = 0;
static int g_link_up = -1;

static int mock_cfg(void *ctx, int en, uint32_t mode, const uint8_t *mac) {
    (void)ctx; (void)mode; (void)mac;
    g_cfg_calls++;
    g_last_en = en;
    return 0;
}
static int mock_chanseq(void *ctx, const uint16_t *f, size_t n) { (void)ctx; (void)f; (void)n; return 0; }
static void mock_status(void *ctx, struct nw_wifi_awdl_status *st) { (void)ctx; memset(st, 0, sizeof *st); }
static void mock_cc(void *ctx, char cc[3]) { (void)ctx; cc[0] = 'U'; cc[1] = 'S'; cc[2] = '\0'; }
static void mock_quiesce(void *ctx) { (void)ctx; g_quiesce_calls++; }
static void mock_link(void *ctx, int up) { (void)ctx; g_link_up = up; }

int main(void) {
    /* 1. Hostile userspace IOUC ring fuzzing */
    const uint32_t ring_sz = 4096u;
    uint8_t *ring = (uint8_t *)calloc(1, ring_sz);
    struct sheng_awdl_iouc_ring_state st = { 0u, 0u };
    uint16_t seq = 0u;
    uint8_t payload[20] = { 1, 2, 3, 4 };

    assert(sheng_awdl_iouc_ring_write(ring, ring_sz, &st, &seq, 0x30u, "awdl0", payload, sizeof payload, 1, 2) == 1);
    assert(st.write_offset > 0u && st.write_offset < ring_sz);

    const uint32_t hostile_vals[] = { 0xffffffffu, 3u, ring_sz, ring_sz + 4u, 0x80000000u };
    for (size_t i = 0; i < sizeof(hostile_vals) / sizeof(hostile_vals[0]); i++) {
        st.read_offset = hostile_vals[i];
        assert(sheng_awdl_iouc_ring_write(ring, ring_sz, &st, &seq, 0x30u, "awdl0", payload, sizeof payload, 1, 2) == 0);
        st.read_offset = 0u;
        st.write_offset = hostile_vals[i];
        assert(sheng_awdl_iouc_ring_write(ring, ring_sz, &st, &seq, 0x30u, "awdl0", payload, sizeof payload, 1, 2) == 0);
    }
    /* Edge: write_offset == ring_size - 4 with read_offset == 0 (full wraparound rejected safely) */
    st.read_offset = 0u;
    st.write_offset = ring_sz - 4u;
    assert(sheng_awdl_iouc_ring_write(ring, ring_sz, &st, &seq, 0x30u, "awdl0", payload, sizeof payload, 1, 2) == 0);
    /* Edge: write_offset == ring_size - 4 with read_offset == 256 (wraps cleanly with PAD word) */
    st.read_offset = 256u;
    st.write_offset = ring_sz - 4u;
    assert(sheng_awdl_iouc_ring_write(ring, ring_sz, &st, &seq, 0x30u, "awdl0", payload, sizeof payload, 1, 2) == 1);
    uint32_t pad_word = 0;
    memcpy(&pad_word, ring + ring_sz - 4u, 4);
    assert(pad_word == SHENG_AWDL_IOUC_STATE_PAD);
    free(ring);

    /* 2. WifiAwdlCore.h: NAN rejection, INFRA_SUPPRESS, sleep & radio_power quiesce */
    struct sheng_awdl_ioctl_state *awdl = (struct sheng_awdl_ioctl_state *)calloc(1, sizeof *awdl);
    uint8_t primary[6] = { 0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee };
    sheng_awdl_state_init(awdl, primary);
    struct sheng_awdl_ops ops;
    memset(&ops, 0, sizeof ops);
    ops.configure = mock_cfg;
    ops.set_chanseq = mock_chanseq;
    ops.status_get = mock_status;
    ops.country_get = mock_cc;
    ops.sleep_quiesce = mock_quiesce;
    ops.set_link = mock_link;
    struct sheng_awdl_errnos errs = { 22, 45 };

    int32_t rval = 0;
    uint32_t rlen = 0;
    uint8_t iobuf[256] = {0};
    assert(sheng_awdl_handle_ioctl(awdl, &ops, &errs, 0, 275 /* NAN */, &rval, &rlen, iobuf, sizeof iobuf) == 45);
    assert(awdl->nan_rejects == 1u);

    /* INFRA_SUPPRESS traffic classification */
    const char airplay_svc[] = "AirPlay";
    assert(sheng_awdl_classify_traffic(airplay_svc, 7u) == SHENG_AWDL_TRAFFIC_INFRA_SUPPRESS);

    /* Sleep & radio power quiesce + panel_off/panel_on wake invariants (D3) */
    sheng_awdl_handle_radio_power(awdl, &ops, 0);
    assert(awdl->power_on == 0u && awdl->power_before_sleep == 0u);
    assert(g_quiesce_calls >= 1);
    assert(g_link_up == 0);
    /* Panel off -> panel on while Wi-Fi radio is OFF must NOT re-enable AWDL */
    sheng_awdl_handle_sleep(awdl, &ops);
    assert(awdl->sleeping == 1u);
    sheng_awdl_handle_wake(awdl, &ops);
    assert(awdl->sleeping == 0u);
    assert(awdl->power_on == 0u);
    /* Radio ON -> panel off -> panel on restores power_on == 1 */
    sheng_awdl_handle_radio_power(awdl, &ops, 1);
    assert(awdl->power_on == 1u && awdl->power_before_sleep == 1u);
    sheng_awdl_handle_sleep(awdl, &ops);
    assert(awdl->sleeping == 1u && awdl->power_on == 0u && awdl->power_before_sleep == 1u);
    sheng_awdl_handle_wake(awdl, &ops);
    assert(awdl->sleeping == 0u && awdl->power_on == 1u);

    /* 3. sheng_awdl_build_af_rx_event positive + negative */
    struct nw_wifi_awdl_action_meta meta;
    memset(&meta, 0, sizeof meta);
    meta.freq_mhz = 5745u;
    meta.rssi_dbm = -42;
    meta.rx_ts_us = 12345678ULL;
    uint8_t good_af[24] = { 0x7f, 0x00, 0x17, 0xf2, 0x08, 0x01 };
    uint8_t out_ev[256];
    size_t out_len = 0;
    assert(sheng_awdl_build_af_rx_event(&meta, good_af, sizeof good_af, out_ev, sizeof out_ev, &out_len) == 1);
    assert(out_len == SHENG_AWDL_ACT_FRM_HDR_BYTES + sizeof good_af);

    /* Negative: bad OUI, ver=0, short len (<16), small out_cap */
    uint8_t bad_af[24];
    memcpy(bad_af, good_af, sizeof bad_af);
    bad_af[3] = 0x00;
    assert(sheng_awdl_build_af_rx_event(&meta, bad_af, sizeof bad_af, out_ev, sizeof out_ev, &out_len) == 0);
    memcpy(bad_af, good_af, sizeof bad_af);
    bad_af[5] = 0x00; /* ver==0 */
    assert(sheng_awdl_build_af_rx_event(&meta, bad_af, sizeof bad_af, out_ev, sizeof out_ev, &out_len) == 0);
    assert(sheng_awdl_build_af_rx_event(&meta, good_af, 15u, out_ev, sizeof out_ev, &out_len) == 0);
    assert(sheng_awdl_build_af_rx_event(&meta, good_af, sizeof good_af, out_ev, SHENG_AWDL_ACT_FRM_HDR_BYTES + 10u, &out_len) == 0);

    free(awdl);
    puts("T3_PASS");
    return 0;
}
"""
        mock_wifiscan = """
#ifndef SHENG_WIFI_SCAN_H
#define SHENG_WIFI_SCAN_H
#include <stdint.h>
#include <string.h>
enum {
    SHENG_APPLE80211_C_FLAG_ACTIVE = 0x0040u,
};
struct sheng_wifi_channel {
    uint32_t version;
    uint32_t channel;
    uint32_t flags;
};
static inline uint32_t sheng_wifi_channel_mhz(uint32_t ch, uint32_t flags) {
    if (flags & 0x0010u) return 5000u + ch * 5u;
    if (ch == 14u) return 2484u;
    if (ch >= 1u && ch <= 13u) return 2407u + ch * 5u;
    return 0u;
}
static inline void sheng_wifi_caps_fill(uint8_t *out) {
    memset(out, 0, 12);
}
#endif
"""
        with tempfile.TemporaryDirectory() as td:
            inc = Path(td) / "inc"
            inc.mkdir()
            (inc / "nw_abi.h").write_text("#ifndef NW_ABI_H\n#define NW_ABI_H\n#endif\n", encoding="utf-8")
            (inc / "WifiScan.h").write_text(mock_wifiscan, encoding="utf-8")
            (inc / "WifiScanResult.h").write_text("#ifndef SHENG_WIFI_SCAN_RESULT_H\n#define SHENG_WIFI_SCAN_RESULT_H\n#endif\n", encoding="utf-8")
            c = Path(td) / "t3.c"
            exe = Path(td) / "t3"
            c.write_text(src, encoding="utf-8")
            subprocess.run(
                [
                    "clang", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                    "-Wall", "-Wextra",
                    "-I", str(inc),
                    "-I", str(ROOT / "package"),
                    str(c), "-o", str(exe),
                ],
                check=True,
            )
            res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertIn("T3_PASS", res.stdout)

    # ------------------------------------------------------------------
    # T4: ShengEthernet.cpp, PongAth11k.c, YudiWifiPlatform.cpp,
    #     stage_yudi_device.py, build-yudi-legacy-display-27.py invariants
    # ------------------------------------------------------------------
    def test_t4_kernel_datapath_and_staging_invariants(self) -> None:
        eth = (ROOT / "package/ShengEthernet.cpp").read_text(encoding="utf-8")
        self.assertIn("if (isOutput || isAwdl || checksumFamily != kChecksumFamilyTCPIP) return kIOReturnUnsupported;", eth)
        self.assertIn("*checksumMask = static_cast<UInt32>(kChecksumIP | kChecksumTCP | kChecksumUDP);", eth)
        self.assertNotIn("kChecksumTCPIPv6", eth)
        self.assertIn("bpf_tap_in(ifp, DLT_EN10MB, p, nullptr, 0);", eth)
        self.assertIn("mbuf_pkthdr_setheader(p, mbuf_data(p));", eth)
        self.assertIn("mbuf_adj(p, 14);", eth)
        self.assertIn("if (mbuf_len(p) < 14u)", eth)
        self.assertIn("ifnet_stat_increment_in(ifp, count, bytes, 0);", eth)
        self.assertIn("ifnet_stat_increment_out(ifp, 1, pktBytes, 0);", eth)
        self.assertIn("unsigned awdl = 0;", eth)
        self.assertIn('PE_parse_boot_argn("awdl", &awdl, sizeof awdl)', eth)

        pong = (ROOT / "drivers/YudiAth11k/PongAth11k.c").read_text(encoding="utf-8")
        m_recv = re.search(r"static void receive\(.*?\n\}", pong, re.S)
        self.assertIsNotNone(m_recv)
        recv_body = re.sub(r"/\*.*?\*/", "", m_recv.group(0), flags=re.S)
        self.assertNotIn("kfree_skb(", recv_body)
        self.assertNotIn("dev_kfree_skb(", recv_body)
        self.assertIn("yudi_awdl_step();", pong)
        self.assertIn("yudi_awdl_tx_pending()", pong)
        self.assertLess(pong.index("yudi_awdl_step();"), pong.index("nw_sta_run();"))

        plat = (ROOT / "package/YudiWifiPlatform.cpp").read_text(encoding="utf-8")
        self.assertIn("sheng_wifi_awdl_start", plat)
        self.assertIn("sheng_wifi_awdl_panel_power", plat)

        awdl_cpp = (ROOT / "package/WifiAwdl.cpp").read_text(encoding="utf-8")
        m_panel = re.search(r'extern "C" void sheng_wifi_awdl_panel_power\(int on\)\s*\{.*?\n\}', awdl_cpp, re.S)
        self.assertIsNotNone(m_panel)
        self.assertIn("sheng_wifi_awdl_sleep_quiesce();", m_panel.group(0))
        self.assertIn("sheng_awdl_handle_wake(gAwdlState, &kAwdlOps);", m_panel.group(0))
        self.assertNotIn("sheng_wifi_awdl_radio_power(", m_panel.group(0))

        # D2: verify nw_abi.h + YudiAwdlAbi.h + WifiLink.h compile cleanly under clang++
        # with both a newer nw_abi.h (defining NW_PHY_*/NW_BW_* + NW_WIFI_AWDL_MAX_PEERS)
        # and a minimal older nw_abi.h lacking AWDL defs.
        newer_nw_abi = """
#ifndef NW_ABI_H
#define NW_ABI_H
#include <stddef.h>
#include <stdint.h>
enum { NW_PHY_NONE = 0, NW_PHY_11A = 1, NW_PHY_11B = 2, NW_PHY_11G = 3, NW_PHY_11N = 4, NW_PHY_11AC = 5, NW_PHY_11AX = 6, NW_PHY_11BE = 7 };
enum { NW_BW_UNKNOWN = 0, NW_BW_20 = 1, NW_BW_40 = 2, NW_BW_80 = 3, NW_BW_160 = 4, NW_BW_320 = 5 };
#define NW_WIFI_AWDL_MAX_PEERS 16
struct nw_wifi_awdl_status { uint8_t enabled; };
#endif
"""
        older_nw_abi = "#ifndef NW_ABI_H\n#define NW_ABI_H\n#endif\n"
        with tempfile.TemporaryDirectory() as td:
            for tag, hdr in (("newer", newer_nw_abi), ("older", older_nw_abi)):
                inc = Path(td) / tag
                inc.mkdir()
                (inc / "nw_abi.h").write_text(hdr, encoding="utf-8")
                src = inc / "abi_check.cpp"
                src.write_text('#include "nw_abi.h"\n#include "YudiAwdlAbi.h"\n#include "WifiLink.h"\n', encoding="utf-8")
                subprocess.run(
                    ["clang++", "-fsyntax-only", "-Wall", "-Wextra", "-Werror", "-I", str(inc), "-I", str(ROOT / "package"), str(src)],
                    check=True,
                )

        stage = (ROOT / "scripts/stage_yudi_device.py").read_text(encoding="utf-8")
        self.assertIn("sheng_wifi_awdl_radio_power", stage)
        self.assertIn("WifiAwdl.cpp", stage)
        self.assertIn("ShengEthernet.cpp", stage)
        self.assertIn("YudiFingerprintProbe.cpp", stage)

        bld = (ROOT / "scripts/build-yudi-legacy-display-27.py").read_text(encoding="utf-8")
        self.assertIn("WifiAwdl.cpp", bld)
        self.assertIn("YudiFingerprintProbe.o", bld)
        self.assertIn("*cam_objs", bld)

        core = (ROOT / "package/WifiAwdlCore.h").read_text(encoding="utf-8")
        self.assertIn('static const char kHwVer[] SHENG_AWDL_DC = "WCN6855";', core)
        radio = (ROOT / "drivers/YudiAth11k/YudiAwdlRadio.c").read_text(encoding="utf-8")
        self.assertIn("remain_on_channel", radio)
        self.assertNotIn("0x44050001", radio)
        self.assertNotIn("WCN7860 firmware", radio)

        assemble = (ROOT / "installer/backend/yudi_assemble.py").read_text(encoding="utf-8")
        self.assertIn("awdl=1", assemble)
        self.assertIn("--identity-nvram", assemble)
        self.assertIn('opts.set_property("ROM", mac)', assemble)
        deploy = (ROOT / "scripts/deploy_yudi_kernel.py").read_text(encoding="utf-8")
        self.assertIn("awdl=1", deploy)
        seed = (ROOT / "installer/backend/yudi_data_seed.py").read_text(encoding="utf-8")
        self.assertIn("PINPairingAirDrop", seed)

    # ------------------------------------------------------------------
    # T5: patch_yudi_adt.py --identity-nvram 5-property contract &
    #     run_update/live_boot_a fallback + negative tests
    # ------------------------------------------------------------------
    def test_t5_identity_nvram_5props_and_fallback(self) -> None:
        chip = bytes.fromhex("1122334455667788")
        mac = yudi_identity.wifi_mac_from_chip_id(chip)
        serial_raw = yudi_identity.pad_serial("YUDI6MAX14")
        mlb = "C024ABCDEFGHJKLMN"
        mlb_raw = yudi_identity.pad_mlb(mlb)

        # Case A: Fresh install ADT with mac-address-wifi0
        root_a = patch_yudi_adt.AdtNode(
            properties=[
                ("name", 0, b"device-tree\x00"),
                ("serial-number", 0, serial_raw),
                ("mlb-serial-number", 0, mlb_raw),
            ],
            children=[
                patch_yudi_adt.AdtNode(
                    properties=[
                        ("name", 0, b"chosen\x00"),
                        ("unique-chip-id", 0, chip),
                        ("mac-address-wifi0", 0, mac),
                    ]
                )
            ],
        )
        # Case B: v1.1.0 run_update / live_boot_a ADT WITHOUT mac-address-wifi0 or /options
        root_b = patch_yudi_adt.AdtNode(
            properties=[
                ("name", 0, b"device-tree\x00"),
                ("serial-number", 0, serial_raw),
                ("mlb-serial-number", 0, mlb_raw),
            ],
            children=[
                patch_yudi_adt.AdtNode(
                    properties=[
                        ("name", 0, b"chosen\x00"),
                        ("unique-chip-id", 0, chip),
                    ]
                )
            ],
        )

        with tempfile.TemporaryDirectory() as td:
            for label, root_in in (("fresh", root_a), ("update", root_b)):
                inp = Path(td) / f"{label}-in.adt"
                out = Path(td) / f"{label}-out.adt"
                inp.write_bytes(patch_yudi_adt.serialize_adt(root_in))
                subprocess.run(
                    [sys.executable, str(ROOT / "scripts/patch_yudi_adt.py"), str(inp), "-o", str(out), "--identity-nvram"],
                    check=True,
                    capture_output=True,
                )
                parsed = patch_yudi_adt.parse_adt(out.read_bytes())
                root_props = {name: val for name, _f, val in parsed.properties}
                # Identity immutability check
                self.assertEqual(root_props["serial-number"], serial_raw)
                self.assertEqual(root_props["mlb-serial-number"], mlb_raw)

                chosen = parsed.find("/chosen")
                self.assertIsNotNone(chosen)
                cprops = {name: val for name, _f, val in chosen.properties}
                self.assertEqual(cprops["unique-chip-id"], chip)
                self.assertEqual(cprops["mac-address-wifi0"][:6], mac)
                # All 5 IONVRAMV3Handler properties
                self.assertEqual(len(cprops["nvram-proxy-data"]), 65536)
                self.assertEqual(yudi_identity.nvv3_names(cprops["nvram-proxy-data"]), ["MLB", "ROM"])
                self.assertEqual(struct.unpack("<I", cprops["nvram-bank-size"])[0], 65536)
                self.assertEqual(struct.unpack("<I", cprops["nvram-bank-count"])[0], 1)
                self.assertEqual(struct.unpack("<I", cprops["nvram-current-bank"])[0], 0)
                self.assertEqual(struct.unpack("<I", cprops["nvram-raw"])[0], 0)

                opts = parsed.find("/options")
                self.assertIsNotNone(opts)
                oprops = {name: val for name, _f, val in opts.properties}
                self.assertEqual(oprops["ROM"], mac)
                self.assertEqual(oprops["MLB"], mlb.encode("ascii"))

            # Negative 1: corrupted NVV3 CRC32 and signature
            bank = bytearray(yudi_identity.nvv3_build(mlb, mac))
            bad_crc = bytearray(bank)
            bad_crc[yudi_identity.NVV3_STORE_HDR + yudi_identity.NVV3_VAR_HDR + 4] ^= 0xFF
            with self.assertRaises(ValueError):
                yudi_identity.nvv3_names(bytes(bad_crc))
            bad_sig = bytearray(bank)
            bad_sig[0] ^= 0xFF
            with self.assertRaises(ValueError):
                yudi_identity.nvv3_names(bytes(bad_sig))

            # Negative 2: missing both mac-address-wifi0 and unique-chip-id -> fail closed
            root_missing = patch_yudi_adt.AdtNode(
                properties=[
                    ("name", 0, b"device-tree\x00"),
                    ("serial-number", 0, serial_raw),
                    ("mlb-serial-number", 0, mlb_raw),
                ],
                children=[patch_yudi_adt.AdtNode(properties=[("name", 0, b"chosen\x00")])],
            )
            inp_bad = Path(td) / "missing-in.adt"
            out_bad = Path(td) / "missing-out.adt"
            inp_bad.write_bytes(patch_yudi_adt.serialize_adt(root_missing))
            res = subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch_yudi_adt.py"), str(inp_bad), "-o", str(out_bad), "--identity-nvram"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertFalse(out_bad.exists())

    def test_kernel_arg_budget_with_awdl(self) -> None:
        sys.path.insert(0, str(ROOT / "installer/backend"))
        import yudi_assemble  # noqa: E402
        full = f"{yudi_assemble.V110_KERNEL_ARGS} aks-data-identity=2"
        self.assertIn("awdl=1", full)
        self.assertLess(len(full.encode("utf-8")), 900)

    # ------------------------------------------------------------------
    # A6: ArmDTPlatform::excludeList() -> "('options')" patcher & CI gate
    # ------------------------------------------------------------------
    def _armdt_snippet(self, eol: str = "\r\n", delete_val: str = "()", exclude_val: str = "()") -> bytes:
        body = (
            "// Device tree is preserved.\n"
            "const char *ArmDTPlatform::deleteList (void)\n"
            "{\n"
            f'  return "{delete_val}";\n'
            "}\n"
            "\n"
            "const char *ArmDTPlatform::excludeList (void)\n"
            "{\n"
            f'  return "{exclude_val}";\n'
            "}\n"
        )
        return body.replace("\n", eol).encode("utf-8")

    def test_a6_armdt_platform_nvram_options_crlf_and_lf_idempotent(self) -> None:
        import patch_unixnu_sm8475  # noqa: E402
        import stage_yudi_device  # noqa: E402

        for fn in (
            stage_yudi_device.patch_armdt_platform_nvram_options,
            patch_unixnu_sm8475.patch_armdt_platform_nvram_options,
        ):
            for eol in ("\r\n", "\n"):
                with tempfile.TemporaryDirectory() as td:
                    unixnu = Path(td) / "UniXNU"
                    src = unixnu / "drivers" / "ArmDTPlatform" / "ArmDTPlatform.cpp"
                    src.parent.mkdir(parents=True, exist_ok=True)
                    src.write_bytes(self._armdt_snippet(eol=eol))

                    self.assertTrue(fn(unixnu))
                    after = src.read_bytes()
                    expected = self._armdt_snippet(eol=eol, delete_val="()", exclude_val="('options')")
                    self.assertEqual(after, expected)
                    # Second invocation is a clean no-op
                    self.assertFalse(fn(unixnu))
                    self.assertEqual(src.read_bytes(), expected)

    def test_a6_armdt_platform_cache_invalidation_only_on_transition(self) -> None:
        import patch_unixnu_sm8475  # noqa: E402
        import stage_yudi_device  # noqa: E402

        for fn in (
            stage_yudi_device.patch_armdt_platform_nvram_options,
            patch_unixnu_sm8475.patch_armdt_platform_nvram_options,
        ):
            with tempfile.TemporaryDirectory() as td:
                unixnu = Path(td) / "UniXNU"
                src = unixnu / "drivers" / "ArmDTPlatform" / "ArmDTPlatform.cpp"
                src.parent.mkdir(parents=True, exist_ok=True)
                src.write_bytes(self._armdt_snippet(eol="\r\n"))

                arc = (
                    unixnu
                    / "out/yudi/macos-27.3-26C5035r/yudi_macos27_16k/tree/build/armdt-platform/libArmDTPlatform.a"
                )
                arc.parent.mkdir(parents=True, exist_ok=True)
                arc.write_bytes(b"!<arch>\n")

                # First call transitions "()" -> "('options')" and removes cached archive dir
                self.assertTrue(fn(unixnu))
                self.assertFalse(arc.exists())
                self.assertFalse(arc.parent.exists())

                # Recreated archive must NOT be deleted on idempotent second call
                arc.parent.mkdir(parents=True, exist_ok=True)
                arc.write_bytes(b"!<arch>\nrebuilt")
                self.assertFalse(fn(unixnu))
                self.assertTrue(arc.is_file())
                self.assertEqual(arc.read_bytes(), b"!<arch>\nrebuilt")

    def test_a6_armdt_platform_negative_absent_and_drifted(self) -> None:
        import patch_unixnu_sm8475  # noqa: E402
        import stage_yudi_device  # noqa: E402

        for fn in (
            stage_yudi_device.patch_armdt_platform_nvram_options,
            patch_unixnu_sm8475.patch_armdt_platform_nvram_options,
        ):
            # 1. Absent file -> False (no-op)
            with tempfile.TemporaryDirectory() as td:
                self.assertFalse(fn(Path(td) / "UniXNU"))

            # 2. Drifted excludeList -> RuntimeError
            with tempfile.TemporaryDirectory() as td:
                unixnu = Path(td) / "UniXNU"
                src = unixnu / "drivers" / "ArmDTPlatform" / "ArmDTPlatform.cpp"
                src.parent.mkdir(parents=True, exist_ok=True)
                src.write_bytes(self._armdt_snippet(exclude_val="('foo')"))
                with self.assertRaises(RuntimeError):
                    fn(unixnu)

            # 3. Missing excludeList -> RuntimeError
            with tempfile.TemporaryDirectory() as td:
                unixnu = Path(td) / "UniXNU"
                src = unixnu / "drivers" / "ArmDTPlatform" / "ArmDTPlatform.cpp"
                src.parent.mkdir(parents=True, exist_ok=True)
                src.write_text('const char *ArmDTPlatform::deleteList (void)\n{\n  return "()";\n}\n', encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    fn(unixnu)

            # 4. Corrupted deleteList -> RuntimeError
            with tempfile.TemporaryDirectory() as td:
                unixnu = Path(td) / "UniXNU"
                src = unixnu / "drivers" / "ArmDTPlatform" / "ArmDTPlatform.cpp"
                src.parent.mkdir(parents=True, exist_ok=True)
                src.write_bytes(self._armdt_snippet(delete_val="('options')"))
                with self.assertRaises(RuntimeError):
                    fn(unixnu)

    def test_a6_selfhosted_workflow_armdt_invalidation_and_pydata_gate(self) -> None:
        wf = (ROOT / ".github/workflows/build-yudi-selfhosted.yml").read_text(encoding="utf-8")
        self.assertIn('-o -name "armdt-platform"', wf)
        self.assertIn('-o -path "*/tree/drivers/ArmDTPlatform"', wf)
        self.assertNotIn('-path "*/tree/drivers/ArmDTPlatform" \\) -type d', wf)
        self.assertIn('assert b"(\'options\')" in kb', wf)


if __name__ == "__main__":
    unittest.main()

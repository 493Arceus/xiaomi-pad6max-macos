#!/usr/bin/env python3
"""Host ASan/UBSan & patch-anchor verification suite for Track A Real AirDrop (yudi ath11k)."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _has_ath11k_sources(p: Path) -> bool:
    return p.is_dir() and all((p / f).is_file() for f in ("wmi.c", "mac.c", "dp_rx.c"))


def resolve_linux_ath11k_ref() -> tuple[Path | None, str | None]:
    env_val = os.environ.get("YUDI_LINUX_ATH11K_REF", "").strip()
    if env_val:
        cand = Path(env_val)
        if _has_ath11k_sources(cand):
            return cand, None
        return None, f"YUDI_LINUX_ATH11K_REF={env_val!r} missing wmi.c/mac.c/dp_rx.c"

    candidates: list[Path] = [
        ROOT.parent / "linux-ath11k/drivers/net/wireless/ath/ath11k",
    ]
    ws_root = os.environ.get("WS_ROOT", "").strip()
    if ws_root:
        candidates.append(Path(ws_root) / "linux-ath11k/drivers/net/wireless/ath/ath11k")
    candidates.extend([
        ROOT.parent / "linux/drivers/net/wireless/ath/ath11k",
        Path("/Users/apple/.gemini/antigravity/brain/f45193ab-1d6a-4271-abf1-5ec673141e97/scratch/linux-ath11k-ref/drivers/net/wireless/ath/ath11k"),
    ])
    for cand in candidates:
        if _has_ath11k_sources(cand):
            return cand, None
    return None, None

MOCK_HEADERS = {
    "lx_pci.h": "#ifndef LX_PCI_H\n#define LX_PCI_H\n#endif\n",
    "lx_plat.h": """
#ifndef LX_PLAT_H
#define LX_PLAT_H
#include <stddef.h>
#include <stdint.h>
struct lx_platform {
    uint64_t (*now_ms)(void);
    uint64_t (*now_ns)(void);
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
struct nw_bss_info {
    uint8_t bssid[6]; uint8_t ssid_len; uint8_t ssid[32];
    uint32_t freq_mhz; int8_t signal_dbm; uint16_t caps, beacon_int; uint32_t age_ms;
    uint16_t ie_len; uint8_t ie[384];
};
struct nw_wifi_status { uint32_t state; uint32_t freq_mhz; };
struct nw_wifi_stats { uint32_t stage, scans, frames, beacons, bss_seen; int last_err; };
extern struct nw_wifi_stats nw_wifi_stats;
void nw_wifi_status_get(struct nw_wifi_status *st);
int nw_wifi_bss_count(void);
int nw_wifi_bss_get(int i, struct nw_bss_info *out);
#endif
""",
    "nw_mac80211.h": """
#ifndef NW_MAC80211_H
#define NW_MAC80211_H
struct ieee80211_hw;
struct ieee80211_vif;
struct ieee80211_ops;
struct ieee80211_hw *nw_wifi_hw(void);
const struct ieee80211_ops *nw_wifi_ops(void);
void nw_wifi_vif_add(struct ieee80211_vif *v);
void nw_wifi_vif_del(struct ieee80211_vif *v);
#endif
""",
    "linux/ieee80211.h": "#ifndef LINUX_IEEE80211_H\n#define LINUX_IEEE80211_H\n#endif\n",
    "net/mac80211.h": """
#ifndef NET_MAC80211_H
#define NET_MAC80211_H
#include <stddef.h>
#include <stdint.h>
enum nl80211_band { NL80211_BAND_2GHZ = 0, NL80211_BAND_5GHZ = 1, NUM_NL80211_BANDS = 2 };
enum nl80211_iftype { NL80211_IFTYPE_STATION = 2, NL80211_IFTYPE_P2P_DEVICE = 10 };
enum ieee80211_roc_type { IEEE80211_ROC_TYPE_NORMAL = 0 };
#define IEEE80211_TX_CTL_NO_ACK     (1u << 1)
#define IEEE80211_TX_CTL_TX_OFFCHAN (1u << 2)
struct ieee80211_channel { uint16_t center_freq; };
struct ieee80211_supported_band { int n_channels; struct ieee80211_channel *channels; };
struct wiphy { struct ieee80211_supported_band *bands[NUM_NL80211_BANDS]; };
struct ieee80211_hw { struct wiphy *wiphy; int vif_data_size; };
struct ieee80211_vif { enum nl80211_iftype type; uint8_t addr[6]; };
struct ieee80211_tx_control { int dummy; };
struct ieee80211_tx_info { uint32_t flags; struct { struct ieee80211_vif *vif; } control; };
struct sk_buff {
    uint8_t *head;
    uint8_t *data;
    unsigned len;
    _Alignas(8) uint8_t cb[64];
};
#define IEEE80211_SKB_CB(skb) ((struct ieee80211_tx_info *)((skb)->cb))
struct ieee80211_ops {
    int (*add_interface)(struct ieee80211_hw *hw, struct ieee80211_vif *vif);
    void (*remove_interface)(struct ieee80211_hw *hw, struct ieee80211_vif *vif);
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

HARNESS_PREAMBLE = r"""
#include "lx_plat.h"
#include "nw_abi.h"
#include "nw_mac80211.h"
#include <net/mac80211.h>
#include "YudiAwdlAbi.h"
#include "YudiAwdlFrame.h"
#include "nw_p2p_awdl.h"
#include "nw_awdl_proto.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void yudi_awdl_roc_ready(void);
extern void yudi_awdl_roc_expired(void);
extern void yudi_awdl_step(void);
extern int yudi_awdl_tx_pending(void);
extern int yudi_awdl_rx_frame(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz);
extern void yudi_awdl_scan_event_hook(int event_kind, uint32_t freq_mhz);
extern void yudi_awdl_wmi_tx_compl_hook(uint32_t status, int offchan);
extern int yudi_awdl_wmi_mgmt_rx_hook(const uint8_t *frame, size_t len, uint32_t freq_mhz, int8_t rssi_dbm);
extern int yudi_awdl_dp_rx_dot11_hook(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz, int path_tag);
extern int yudi_awdl_is_p2p_vdev(uint32_t vdev_id);
extern int yudi_awdl_reinject_allowed(void);
extern int yudi_awdl_sta_reinject_seen(uint16_t peer_id, uint8_t tid, uint16_t seq, uint64_t now_ns);
extern void yudi_awdl_note_sta_reinject(void);
extern int yudi_awdl_roc_flags(void);
extern int yudi_awdl_is_dot11_data(const uint8_t *frame, size_t len);

struct nw_wifi_stats nw_wifi_stats;
static uint64_t g_now_ms = 10000;
static int g_coex_busy = 0;
static int g_sta_tx_pend = 0;
static uint32_t g_sta_state = NW_STA_UP;
static uint32_t g_sta_home_freq = 5180u;
static char g_mock_cc[3] = "CN";
static int g_add_if_calls = 0;
static int g_remove_if_calls = 0;
static enum nl80211_iftype g_last_add_iftype = NL80211_IFTYPE_STATION;
static struct nw_bss_info g_mock_bss[2];
static int g_mock_bss_n = 0;
static int g_vif_add_calls = 0;
static int g_roc_calls = 0;
static uint32_t g_last_roc_freq = 0;
static int g_last_roc_dur = 0;
static int g_cancel_calls = 0;
static int g_tx_calls = 0;
static uint32_t g_last_tx_flags = 0;
static uint8_t g_last_tx_frame[2048];
static size_t g_last_tx_len = 0;
static int g_rxf_calls = 0;
static int g_last_rxf_mode = -1;
static int g_last_rxf_cfg = -1;
static int g_bt_edges[32];
static int g_bt_edge_n = 0;
static int g_state_events = 0;
static struct nw_wifi_awdl_status g_last_state;
static int g_act_rx_calls = 0;
static int g_data_rx_calls = 0;
static uint8_t g_last_rx_eth[1600];
static size_t g_last_rx_eth_len = 0;
static int g_auto_tx_compl = 1;

static uint64_t mock_now_ms(void) { return g_now_ms; }
static uint64_t mock_now_ns(void) { return g_now_ms * 1000000ULL; }
static void *mock_alloc(size_t n) { return malloc(n); }
static void mock_free(void *p) { free(p); }
static const struct lx_platform g_plat = { mock_now_ms, mock_now_ns, mock_alloc, mock_free };
const struct lx_platform *lx_plat = &g_plat;

static struct ieee80211_channel g_ch2[] = { {2437} };
static struct ieee80211_channel g_ch5[] = { {5220}, {5745} };
static struct ieee80211_supported_band g_sb2 = { 1, g_ch2 };
static struct ieee80211_supported_band g_sb5 = { 2, g_ch5 };
static struct wiphy g_wiphy = { { &g_sb2, &g_sb5 } };
static struct ieee80211_hw g_hw = { &g_wiphy, 64 };
static struct ieee80211_vif g_sta_vif = { NL80211_IFTYPE_STATION, { 0x02, 0x11, 0x22, 0x33, 0x44, 0x55 } };

static int mock_add_if(struct ieee80211_hw *hw, struct ieee80211_vif *vif) {
    (void)hw;
    g_add_if_calls++;
    g_last_add_iftype = vif->type;
    return 0;
}
static void mock_remove_if(struct ieee80211_hw *hw, struct ieee80211_vif *vif) {
    (void)hw; (void)vif;
    g_remove_if_calls++;
}
static int mock_roc(struct ieee80211_hw *hw, struct ieee80211_vif *vif,
                    struct ieee80211_channel *chan, int duration, enum ieee80211_roc_type type) {
    (void)hw; (void)type;
    assert(vif->type == NL80211_IFTYPE_P2P_DEVICE);
    g_roc_calls++;
    g_last_roc_freq = chan->center_freq;
    g_last_roc_dur = duration;
    return 0;
}
static int mock_cancel(struct ieee80211_hw *hw, struct ieee80211_vif *vif) {
    (void)hw; (void)vif;
    g_cancel_calls++;
    return 0;
}
static void mock_tx(struct ieee80211_hw *hw, struct ieee80211_tx_control *ctl, struct sk_buff *skb) {
    (void)hw; (void)ctl;
    struct ieee80211_tx_info *info = IEEE80211_SKB_CB(skb);
    assert(info->control.vif && info->control.vif->type == NL80211_IFTYPE_P2P_DEVICE);
    g_tx_calls++;
    g_last_tx_flags = info->flags;
    g_last_tx_len = skb->len < sizeof(g_last_tx_frame) ? skb->len : sizeof(g_last_tx_frame);
    memcpy(g_last_tx_frame, skb->data, g_last_tx_len);
    int offchan = !!(info->flags & IEEE80211_TX_CTL_TX_OFFCHAN);
    free(skb->head);
    free(skb);
    if (g_auto_tx_compl) {
        yudi_awdl_wmi_tx_compl_hook(0u, offchan);
    }
}
static const struct ieee80211_ops g_ops = { mock_add_if, mock_remove_if, mock_roc, mock_cancel, mock_tx };

struct ieee80211_hw *nw_wifi_hw(void) { return &g_hw; }
const struct ieee80211_ops *nw_wifi_ops(void) { return &g_ops; }
struct ieee80211_vif *nw_wifi_sta_vif(void) { return &g_sta_vif; }
void nw_wifi_vif_add(struct ieee80211_vif *v) { (void)v; g_vif_add_calls++; }
void nw_wifi_vif_del(struct ieee80211_vif *v) { (void)v; }
int nw_sta_coex_busy(void) { return g_coex_busy; }
int nw_sta_tx_pending(void) { return g_sta_tx_pend; }
void nw_wifi_status_get(struct nw_wifi_status *st) { st->state = g_sta_state; st->freq_mhz = g_sta_home_freq; }
int nw_wifi_bss_count(void) { return g_mock_bss_n; }
int nw_wifi_bss_get(int i, struct nw_bss_info *out) {
    if (i < 0 || i >= g_mock_bss_n || !out) return -1;
    *out = g_mock_bss[i];
    return 0;
}

int yudi_ath11k_vdev_id_for_vif(struct ieee80211_vif *vif) {
    return (vif && vif->type == NL80211_IFTYPE_P2P_DEVICE) ? 1 : 0;
}
int yudi_ath11k_reg_alpha2(char out[3]) {
    out[0] = g_mock_cc[0]; out[1] = g_mock_cc[1]; out[2] = '\0';
    return (g_mock_cc[0] >= 'A' && g_mock_cc[0] <= 'Z' && !(g_mock_cc[0] == 'X' && g_mock_cc[1] == 'X')) ? 0 : -1;
}
int yudi_ath11k_set_awdl_rx_filter(int mode, int rxcfg) {
    g_rxf_calls++;
    g_last_rxf_mode = mode;
    g_last_rxf_cfg = rxcfg;
    return 0;
}

struct sk_buff *alloc_skb(unsigned size, int gfp) {
    (void)gfp;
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

static __attribute__((unused)) void on_bt(int active) { if (g_bt_edge_n < 32) g_bt_edges[g_bt_edge_n++] = active; }
static __attribute__((unused)) void on_state(const struct nw_wifi_awdl_status *st) { g_state_events++; g_last_state = *st; }
static __attribute__((unused)) void on_act(const struct nw_wifi_awdl_action_meta *meta, const uint8_t *body, size_t len) {
    (void)meta; (void)body; (void)len; g_act_rx_calls++;
}
static __attribute__((unused)) void on_rx(const uint8_t *eth, size_t len) {
    g_data_rx_calls++;
    g_last_rx_eth_len = len < sizeof(g_last_rx_eth) ? len : sizeof(g_last_rx_eth);
    memcpy(g_last_rx_eth, eth, g_last_rx_eth_len);
}
"""


def run_full_proto_harness(main_body: str, tag: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        inc = Path(td) / "inc"
        for rel, content in MOCK_HEADERS.items():
            p = inc / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        c = Path(td) / f"{tag}.c"
        exe = Path(td) / tag
        c.write_text(HARNESS_PREAMBLE + "\n" + main_body + "\n", encoding="utf-8")
        subprocess.run(
            [
                "clang", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
                "-Wall", "-Wextra", "-Werror",
                "-DYUDI_AWDL_FULL_PROTO=1",
                "-I", str(inc),
                "-I", str(ROOT / "package"),
                "-I", str(ROOT / "drivers/YudiAth11k"),
                str(ROOT / "drivers/YudiAth11k/nw_p2p_awdl.c"),
                str(ROOT / "drivers/YudiAth11k/nw_awdl_proto.c"),
                str(ROOT / "drivers/YudiAth11k/YudiAwdlRadio.c"),
                str(c),
                "-o", str(exe),
            ],
            check=True,
        )
        res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
        return res.stdout


class TestYudiAwdl(unittest.TestCase):
    def test_t_bss_budget(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            inc = Path(td) / "inc"
            for rel, content in MOCK_HEADERS.items():
                p = inc / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            sources = [
                ("nw_p2p_awdl.c", []),
                ("nw_awdl_proto.c", []),
                ("YudiAwdlRadio.c", ["-DYUDI_AWDL_FULL_PROTO=1"]),
            ]
            total_data_bss = 0
            breakdown: dict[str, int] = {}
            for src_name, extra in sources:
                obj = Path(td) / (Path(src_name).stem + ".o")
                subprocess.run(
                    [
                        "clang", "-O2", "-fno-common", "-Wall", "-Wextra", "-Werror",
                        *extra,
                        "-I", str(inc),
                        "-I", str(ROOT / "package"),
                        "-I", str(ROOT / "drivers/YudiAth11k"),
                        "-c", str(ROOT / "drivers/YudiAth11k" / src_name),
                        "-o", str(obj),
                    ],
                    check=True,
                )
                size_out = subprocess.check_output(["size", "-m", str(obj)], text=True)
                sec_bytes = 0
                for m in re.finditer(r"Section (?:\((?:__DATA|__DATA_DIRTY),\s*)?__(?:data|bss|common)\)?:\s*(\d+)", size_out):
                    sec_bytes += int(m.group(1))
                breakdown[src_name] = sec_bytes
                total_data_bss += sec_bytes
            print(f"T_BSS_BUDGET breakdown={breakdown} total={total_data_bss} B")
            self.assertLess(total_data_bss, 2048, f"Combined .data+.bss={total_data_bss} >= 2048: {breakdown}")
            self.assertEqual(breakdown["nw_awdl_proto.c"], 0)
            self.assertLessEqual(breakdown["nw_p2p_awdl.c"], 16)

    def test_t_p2p_vif_and_sync_heartbeat(self) -> None:
        body = r"""
int main(void) {
    struct nw_wifi_awdl_events ev = { on_rx, on_state, on_bt, on_act };
    nw_wifi_awdl_set_events(&ev);
    uint8_t mac[6] = { 0x06, 0x11, 0x22, 0x33, 0x44, 0x55 };

    /* 2048 B service TLVs accepted (> 512 B) */
    uint8_t big_tlv[1200];
    memset(big_tlv, 0, sizeof big_tlv);
    assert(nw_wifi_awdl_set_service_tlvs(big_tlv, sizeof big_tlv) == 0);
    assert(nw_wifi_awdl_set_service_tlvs(big_tlv, 2049) == -EINVAL);

    /* Configure enable=1 -> zero synchronous mac80211 calls */
    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, mac) == 0);
    assert(g_add_if_calls == 0 && g_roc_calls == 0 && g_tx_calls == 0);

    /* First step lazily creates P2P_DEVICE vif + starts ROC, NOT ready until FOREIGN_CHAN */
    yudi_awdl_step();
    assert(g_add_if_calls == 1 && g_last_add_iftype == NL80211_IFTYPE_P2P_DEVICE);
    assert(g_vif_add_calls == 1);
    assert(yudi_awdl_is_p2p_vdev(1) == 1);
    assert(yudi_awdl_is_p2p_vdev(0) == 0);
    assert(g_roc_calls == 1);
    assert(g_tx_calls == 0); /* No premature TX before FOREIGN_CHAN! */

    /* Another step before FOREIGN_CHAN still sends 0 frames */
    yudi_awdl_step();
    assert(g_tx_calls == 0);

    /* FOREIGN_CHAN event -> step marks roc_ready, sets HTT filter mode 1, emits PSF + MIF */
    yudi_awdl_scan_event_hook(1, g_last_roc_freq);
    yudi_awdl_step();
    assert(g_last_rxf_mode == 1);
    assert(g_tx_calls >= 2);
    assert((g_last_tx_flags & IEEE80211_TX_CTL_TX_OFFCHAN) != 0u);
    assert((g_last_tx_flags & IEEE80211_TX_CTL_NO_ACK) != 0u);

    /* 1476 B action TX accepted (with valid Apple AWDL header 7f 00 17 f2 08 10) */
    uint8_t dst[6] = { 0xff, 0xff, 0xff, 0xff, 0xff, 0xff };
    uint8_t act_body[1400];
    memset(act_body, 0, sizeof act_body);
    act_body[0] = 0x7f; act_body[1] = 0x00; act_body[2] = 0x17; act_body[3] = 0xf2;
    act_body[4] = 0x08; act_body[5] = 0x10; act_body[6] = 0x03;
    assert(nw_wifi_awdl_tx_action(dst, g_last_roc_freq, act_body, sizeof act_body) == 0);
    int before_tx = g_tx_calls;
    yudi_awdl_step();
    assert(g_tx_calls == before_tx + 1);

    /* WMI TX in-flight cap <= 6 on normal dwell (< 68 ms) + D5: Action frame not dropped when full */
    g_auto_tx_compl = 0;
    uint8_t eth[128] = {0};
    eth[0] = 0x02; eth[1] = 0xaa; eth[6] = 0x06; eth[12] = 0x86; eth[13] = 0xdd;
    for (int i = 0; i < 10; i++) assert(nw_wifi_awdl_tx(eth, sizeof eth) == 0);
    before_tx = g_tx_calls;
    yudi_awdl_step();
    assert(g_tx_calls - before_tx == 6);
    /* Queue an action frame while in-flight is saturated (6/6): must stay queued, not dropped */
    assert(nw_wifi_awdl_tx_action(dst, g_last_roc_freq, act_body, sizeof act_body) == 0);
    yudi_awdl_step();
    assert(g_tx_calls - before_tx == 6);
    /* Release all 6 in-flight completions -> next step sends the preserved action frame + remaining data */
    for (int i = 0; i < 6; i++) yudi_awdl_wmi_tx_compl_hook(0u, 1);
    g_auto_tx_compl = 1;
    before_tx = g_tx_calls;
    yudi_awdl_step();
    assert(g_tx_calls - before_tx == 5); /* 1 preserved action + 4 remaining data */

    /* Disable + re-enable reuses existing P2P_DEVICE vif (add_interface stays 1!) */
    assert(nw_wifi_awdl_configure(0, 0, NULL) == 0);
    yudi_awdl_step();
    assert(g_last_rxf_mode == 0);
    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, mac) == 0);
    g_now_ms += 200;
    yudi_awdl_step();
    assert(g_add_if_calls == 1);

    puts("T_P2P_VIF_AND_SYNC_HEARTBEAT_PASS");
    return 0;
}
"""
        out = run_full_proto_harness(body, "t_p2p_vif")
        self.assertIn("T_P2P_VIF_AND_SYNC_HEARTBEAT_PASS", out)

    def test_t_master_election_and_peer_discovery(self) -> None:
        body = r"""
int main(void) {
    struct nw_wifi_awdl_events ev = { on_rx, on_state, on_bt, on_act };
    nw_wifi_awdl_set_events(&ev);
    /* S5-3: Distinct higher MAC (FE:EE:DD:CC:BB:AA > peer 02:AA:BB:CC:DD:EE) configured
     * AFTER nw_wifi_awdl_set_service_tlvs() already allocated g_awdl with default MAC! */
    uint8_t distinct_mac[6] = { 0xfe, 0xee, 0xdd, 0xcc, 0xbb, 0xaa };
    uint8_t peer_mac[6] = { 0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee };

    uint8_t tlv_init[8] = { 0x06, 0x05, 0x00, 0, 0, 0, 0, 0 };
    assert(nw_wifi_awdl_set_service_tlvs(tlv_init, sizeof tlv_init) == 0);
    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, distinct_mac) == 0);
    yudi_awdl_step();

    struct nw_wifi_awdl_status st;
    nw_wifi_awdl_status_get(&st);
    assert(st.is_master == 1);
    assert(memcmp(st.master_mac, distinct_mac, 6) == 0);
    assert(st.self_metric == 50u);

    /* Build a real Apple peer PSF with standard metric == 60 (beats yudi metric 50 even with lower MAC!) */
    struct nw_awdl_proto *peer = (struct nw_awdl_proto *)calloc(1, sizeof *peer);
    assert(peer != NULL);
    assert(nw_awdl_proto_init(peer, peer_mac, g_now_ms) == 0);
    nw_awdl_proto_set_country(peer, "CN");
    peer->election.self_metric = 60u;
    peer->election.master_metric = 60u;
    nw_awdl_proto_set_enabled(peer, true, NW_AWDL_OPER_MODE_AUTO, g_now_ms);
    uint8_t psf[1500];
    size_t psf_len = 0;
    assert(nw_awdl_proto_build_psf(peer, g_now_ms * 1000ULL, psf, sizeof psf, &psf_len) == 0);
    assert(psf_len >= NW_AWDL_MIN_ACTION_FRAME_LEN);

    /* Inject via WMI mgmt RX hook and step -> yudi subordinates to Apple peer */
    assert(yudi_awdl_wmi_mgmt_rx_hook(psf, psf_len, 5745u, -45) == 1);
    yudi_awdl_step();

    nw_wifi_awdl_status_get(&st);
    assert(st.peer_count == 1);
    assert(st.is_master == 0);
    assert(memcmp(st.master_mac, peer_mac, 6) == 0);
    assert(g_act_rx_calls == 1);

    /* Expire peer after > 5000 ms -> return to self-master with distinct_mac */
    g_now_ms += 6000;
    yudi_awdl_step();
    nw_wifi_awdl_status_get(&st);
    assert(st.peer_count == 0);
    assert(st.is_master == 1);
    assert(memcmp(st.master_mac, distinct_mac, 6) == 0);

    free(peer);
    puts("T_MASTER_ELECTION_AND_PEER_DISCOVERY_PASS");
    return 0;
}
"""
        out = run_full_proto_harness(body, "t_election")
        self.assertIn("T_MASTER_ELECTION_AND_PEER_DISCOVERY_PASS", out)

    def test_t_data_encap_decap_and_dedup(self) -> None:
        body = r"""
int main(void) {
    struct nw_wifi_awdl_events ev = { on_rx, on_state, on_bt, on_act };
    nw_wifi_awdl_set_events(&ev);
    uint8_t self_mac[6] = { 0x06, 0x11, 0x22, 0x33, 0x44, 0x55 };
    uint8_t peer_mac[6] = { 0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee };

    /* 1. Direct YudiAwdlFrame.h Apple AWDL LLC/SNAP + 8B subheader test */
    uint8_t apple_qos[26 + 8 + 8 + 4] = {0};
    apple_qos[0] = 0x88; apple_qos[1] = 0x00;
    memcpy(apple_qos + 4, self_mac, 6);
    memcpy(apple_qos + 10, peer_mac, 6);
    memcpy(apple_qos + 16, yudi_awdl_bssid, 6);
    /* AA AA 03 00 17 F2 08 00 */
    apple_qos[26] = 0xaa; apple_qos[27] = 0xaa; apple_qos[28] = 0x03;
    apple_qos[29] = 0x00; apple_qos[30] = 0x17; apple_qos[31] = 0xf2;
    apple_qos[32] = 0x08; apple_qos[33] = 0x00;
    /* 03 04 <seq> 00 00 86 dd */
    apple_qos[34] = 0x03; apple_qos[35] = 0x04;
    apple_qos[40] = 0x86; apple_qos[41] = 0xdd;
    apple_qos[42] = 0x60; apple_qos[43] = 0x00; apple_qos[44] = 0xbe; apple_qos[45] = 0xef;
    uint8_t eth_out[1600];
    size_t elen = yudi_awdl_data_to_eth(apple_qos, sizeof apple_qos, eth_out, sizeof eth_out);
    assert(elen == 14u + 4u);
    assert(eth_out[12] == 0x86 && eth_out[13] == 0xdd);
    assert(eth_out[14] == 0x60 && eth_out[17] == 0xef);
    /* Truncated Apple subheader -> 0 */
    assert(yudi_awdl_data_to_eth(apple_qos, 26 + 15, eth_out, sizeof eth_out) == 0);

    /* 1b. S5-2: NATIVE_WIFI QoS-stripped Data frame (fc=0x0088, AA AA 03 00 17 F2 08 00 at +24) */
    uint8_t nwifi_qos[24 + 8 + 8 + 40];
    memset(nwifi_qos, 0, sizeof nwifi_qos);
    nwifi_qos[0] = 0x88; nwifi_qos[1] = 0x00;
    memcpy(nwifi_qos + 4, self_mac, 6);
    memcpy(nwifi_qos + 10, peer_mac, 6);
    memcpy(nwifi_qos + 16, yudi_awdl_bssid, 6);
    nwifi_qos[22] = 0x10; nwifi_qos[23] = 0x00;
    nwifi_qos[24] = 0xaa; nwifi_qos[25] = 0xaa; nwifi_qos[26] = 0x03;
    nwifi_qos[27] = 0x00; nwifi_qos[28] = 0x17; nwifi_qos[29] = 0xf2;
    nwifi_qos[30] = 0x08; nwifi_qos[31] = 0x00;
    nwifi_qos[32] = 0x03; nwifi_qos[33] = 0x04;
    nwifi_qos[38] = 0x86; nwifi_qos[39] = 0xdd;
    nwifi_qos[40] = 0x60; /* IPv6 version 6, payload len = 0 */
    elen = yudi_awdl_data_to_eth(nwifi_qos, sizeof nwifi_qos, eth_out, sizeof eth_out);
    assert(elen == 14u + 40u);
    assert(eth_out[12] == 0x86 && eth_out[13] == 0xdd && eth_out[14] == 0x60);

    /* 2. Full TX encap -> DP RX decap -> retry dedup + NATIVE_WIFI QoS-stripped DP RX */
    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, self_mac) == 0);
    yudi_awdl_step();
    yudi_awdl_scan_event_hook(1, g_last_roc_freq);
    yudi_awdl_step();

    assert(yudi_awdl_dp_rx_dot11_hook(nwifi_qos, sizeof nwifi_qos, -42, 5745u, 1) == 1);
    yudi_awdl_step();
    assert(g_data_rx_calls == 1 && g_last_rx_eth_len == 14u + 40u);

    uint8_t tx_eth[14 + 40];
    memset(tx_eth, 0, sizeof tx_eth);
    memcpy(tx_eth, peer_mac, 6);
    memcpy(tx_eth + 6, self_mac, 6);
    tx_eth[12] = 0x86; tx_eth[13] = 0xdd;
    tx_eth[14] = 0x60; /* IPv6 version 6, payload len = 0 */
    assert(nw_wifi_awdl_tx(tx_eth, sizeof tx_eth) == 0);
    yudi_awdl_step();
    assert(g_last_tx_len >= 40u);
    assert(memcmp(g_last_tx_frame + 16, yudi_awdl_bssid, 6) == 0);

    /* Feed captured 802.11 AWDL Data frame into DP RX hook */
    uint8_t rx_dot11[2048];
    size_t rx_len = g_last_tx_len;
    memcpy(rx_dot11, g_last_tx_frame, rx_len);
    assert(yudi_awdl_dp_rx_dot11_hook(rx_dot11, rx_len, -40, 5745u, 1) == 1);
    yudi_awdl_step();
    assert(g_data_rx_calls == 2);
    assert(g_last_rx_eth_len == sizeof tx_eth);
    assert(memcmp(g_last_rx_eth, tx_eth, sizeof tx_eth) == 0);

    /* Exact retry duplicate (same sa + sc + tid) must be dedup-dropped! */
    assert(yudi_awdl_dp_rx_dot11_hook(rx_dot11, rx_len, -40, 5745u, 1) == 1);
    yudi_awdl_step();
    assert(g_data_rx_calls == 2);

    /* 3. S5-3: Unicast Data TX held on ch 6 (2437) for peer whose chanseq is all 149 (5745),
     * then transmitted cleanly once ROC switches to 5745! */
    struct nw_awdl_proto *peer = (struct nw_awdl_proto *)calloc(1, sizeof *peer);
    assert(peer != NULL);
    assert(nw_awdl_proto_init(peer, peer_mac, g_now_ms) == 0);
    uint16_t all_149[16];
    for (int i = 0; i < 16; i++) all_149[i] = 5745u;
    assert(nw_awdl_proto_set_chanseq_mhz(peer, all_149, 16) == 0);
    nw_awdl_proto_set_enabled(peer, true, NW_AWDL_OPER_MODE_AUTO, g_now_ms);
    uint8_t psf[1500];
    size_t psf_len = 0;
    assert(nw_awdl_proto_build_psf(peer, g_now_ms * 1000ULL, psf, sizeof psf, &psf_len) == 0);
    assert(yudi_awdl_wmi_mgmt_rx_hook(psf, psf_len, 5745u, -45) == 1);
    yudi_awdl_step();

    /* Force our next ROC to 2437 (ch 6) by expiring current ROC and setting chanseq to {2437, 5745, ...} */
    yudi_awdl_scan_event_hook(2, g_last_roc_freq);
    yudi_awdl_step();
    uint16_t ch6_only[16];
    for (int i = 0; i < 16; i++) ch6_only[i] = (i == 0) ? 2437u : 5745u;
    assert(nw_wifi_awdl_set_chanseq(ch6_only, 16) == 0);
    g_now_ms += 200;
    /* Align to slot 0 (2437 MHz) by re-configuring with ch6_only */
    uint8_t dummy_act[16] = { 0x7f, 0x00, 0x17, 0xf2, 0x08, 0x10, 0x03 };
    assert(nw_wifi_awdl_tx_action(peer_mac, 2437u, dummy_act, sizeof dummy_act) == 0);
    yudi_awdl_step();
    assert(g_last_roc_freq == 2437u);
    yudi_awdl_scan_event_hook(1, 2437u);
    yudi_awdl_step(); /* drains dummy_act */

    /* Queue unicast Data to peer_mac while on 2437 -> must NOT transmit (held in tx_q!) */
    struct nw_wifi_awdl_status st_before;
    nw_wifi_awdl_status_get(&st_before);
    assert(nw_wifi_awdl_tx(tx_eth, sizeof tx_eth) == 0);
    yudi_awdl_step();
    struct nw_wifi_awdl_status st_on_ch6;
    nw_wifi_awdl_status_get(&st_on_ch6);
    assert(st_on_ch6.tx_data == st_before.tx_data);

    /* Now switch ROC to 5745 (ch 149) -> held unicast Data transmits cleanly! */
    yudi_awdl_scan_event_hook(2, 2437u);
    yudi_awdl_step();
    g_now_ms += 200;
    assert(nw_wifi_awdl_tx_action(peer_mac, 5745u, dummy_act, sizeof dummy_act) == 0);
    yudi_awdl_step();
    assert(g_last_roc_freq == 5745u);
    yudi_awdl_scan_event_hook(1, 5745u);
    yudi_awdl_step();
    struct nw_wifi_awdl_status st_on_149;
    nw_wifi_awdl_status_get(&st_on_149);
    assert(st_on_149.tx_data == st_before.tx_data + 1u);
    free(peer);

    puts("T_DATA_ENCAP_DECAP_AND_DEDUP_PASS");
    return 0;
}
"""
        out = run_full_proto_harness(body, "t_data_dedup")
        self.assertIn("T_DATA_ENCAP_DECAP_AND_DEDUP_PASS", out)

    def test_t_sta_coex_and_sleep_quiesce(self) -> None:
        body = r"""
int main(void) {
    struct nw_wifi_awdl_events ev = { on_rx, on_state, on_bt, on_act };
    nw_wifi_awdl_set_events(&ev);
    uint8_t self_mac[6] = { 0x06, 0x11, 0x22, 0x33, 0x44, 0x55 };

    /* Disabled -> next_wait_us returns default untouched */
    assert(nw_wifi_awdl_next_wait_us(25000u) == 25000u);

    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, self_mac) == 0);
    yudi_awdl_step();
    yudi_awdl_scan_event_hook(1, g_last_roc_freq);
    yudi_awdl_step();
    assert(g_last_rxf_mode >= 1);
    assert(nw_wifi_awdl_next_wait_us(25000u) == 2000u);

    /* STA coex busy immediately cancels ROC and reverts HTT RX filter to mode 0 */
    g_coex_busy = 1;
    g_now_ms += 10;
    yudi_awdl_step();
    assert(g_cancel_calls == 1);
    assert(g_last_rxf_mode == 0);
    g_coex_busy = 0;

    /* Mandatory home-channel gap while en0 is NW_STA_UP (>= 32 ms even with TX queued) */
    uint8_t eth[64] = {0};
    eth[0] = 0x02; eth[12] = 0x86; eth[13] = 0xdd;
    assert(nw_wifi_awdl_tx(eth, sizeof eth) == 0);
    int rocs_before = g_roc_calls;
    g_now_ms += 31;
    yudi_awdl_step();
    assert(g_roc_calls == rocs_before);
    assert(g_last_rxf_mode == 0);
    g_now_ms += 1;
    yudi_awdl_step();
    assert(g_roc_calls == rocs_before + 1);

    /* Sleep quiesce: zero synchronous cancel, async cancel + mode 0 on next step */
    int cancels_before = g_cancel_calls;
    nw_wifi_awdl_sleep_quiesce();
    assert(g_cancel_calls == cancels_before);
    assert(yudi_awdl_tx_pending() == 1);
    assert(nw_wifi_awdl_next_wait_us(25000u) == 25000u);
    yudi_awdl_step();
    assert(g_cancel_calls == cancels_before + 1);
    assert(g_last_rxf_mode == 0);

    puts("T_STA_COEX_AND_SLEEP_QUIESCE_PASS");
    return 0;
}
"""
        out = run_full_proto_harness(body, "t_coex_sleep")
        self.assertIn("T_STA_COEX_AND_SLEEP_QUIESCE_PASS", out)

    def test_t_country_and_diag(self) -> None:
        body = r"""
int main(void) {
    char cc[3] = {0};
    /* S5-3: Cached AP beacon Country IE (id 7) fallback when reg_alpha2 is unavailable ("XX") */
    g_mock_cc[0] = 'X'; g_mock_cc[1] = 'X';
    g_mock_bss_n = 1;
    memset(&g_mock_bss[0], 0, sizeof g_mock_bss[0]);
    g_mock_bss[0].signal_dbm = -48;
    g_mock_bss[0].ie_len = 8;
    g_mock_bss[0].ie[0] = 7u; g_mock_bss[0].ie[1] = 6u;
    g_mock_bss[0].ie[2] = 'C'; g_mock_bss[0].ie[3] = 'N';
    nw_wifi_country_get(cc);
    assert(strcmp(cc, "CN") == 0);
    g_mock_bss_n = 0;

    g_mock_cc[0] = 'C'; g_mock_cc[1] = 'N';
    nw_wifi_country_get(cc);
    assert(strcmp(cc, "CN") == 0);

    uint8_t self_mac[6] = { 0x06, 0x11, 0x22, 0x33, 0x44, 0x55 };
    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, self_mac) == 0);
    yudi_awdl_step();

    struct nw_wifi_awdl_status st;
    nw_wifi_awdl_status_get(&st);
    int has_149 = 0, has_44 = 0;
    for (int i = 0; i < 16; i++) {
        if (st.chanseq[i] == 149) has_149 = 1;
        if (st.chanseq[i] == 44) has_44 = 1;
    }
    assert(has_149 == 1 && has_44 == 0);

    /* Switch regulatory alpha2 to US -> chanseq updates to include ch 44 as primary social */
    g_mock_cc[0] = 'U'; g_mock_cc[1] = 'S';
    yudi_awdl_step();
    nw_wifi_awdl_status_get(&st);
    has_44 = 0;
    for (int i = 0; i < 16; i++) {
        if (st.chanseq[i] == 44) has_44 = 1;
    }
    assert(has_44 == 1 && st.chanseq[0] == 44);

    /* rxcfg get/set & diag text */
    assert(nw_wifi_awdl_rxcfg(0, 0) == 0);
    assert(nw_wifi_awdl_rxcfg(1, 3) == 3);
    assert(nw_wifi_awdl_rxcfg(0, 0) == 3);
    char diag[384] = {0};
    assert(nw_wifi_awdl_diag_text(diag, sizeof diag) == 0);
    assert(strstr(diag, "en=1") != NULL);
    assert(strstr(diag, "cc=US") != NULL);
    assert(strstr(diag, "vdev=1") != NULL);
    assert(strstr(diag, "rxcfg=3") != NULL);
    assert(strstr(diag, "wmi=(") != NULL);
    assert(strstr(diag, "rxpath=(") != NULL);

    puts("T_COUNTRY_AND_DIAG_PASS");
    return 0;
}
"""
        out = run_full_proto_harness(body, "t_country_diag")
        self.assertIn("T_COUNTRY_AND_DIAG_PASS", out)

    def test_t_ath11k_patch_anchors(self) -> None:
        # 1. Unconditional build-script, BootDiagExport.c, and package/*.cpp wiring checks
        bld_path = ROOT / "scripts/build-yudi-ath11k.py"
        subprocess.run(["python3", "-m", "py_compile", str(bld_path)], check=True)
        spec = importlib.util.spec_from_file_location("build_yudi_ath11k", bld_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        stage_py = (ROOT / "scripts/stage_yudi_device.py").read_text(encoding="utf-8")
        subprocess.run(["python3", "-m", "py_compile", str(ROOT / "scripts/stage_yudi_device.py")], check=True)
        stage_tree = ast.parse(stage_py)
        bde_val = None
        for node in stage_tree.body:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "BOOT_DIAG_EXPORT_C":
                        bde_val = ast.literal_eval(node.value)
        self.assertIsInstance(bde_val, str)
        self.assertNotIn("\x00", bde_val)
        self.assertIn("SYSCTL_PROC(_kern, OID_AUTO, yudi_awdl,", bde_val)
        self.assertIn("SYSCTL_PROC(_kern, OID_AUTO, yudi_awdl_rxcfg,", bde_val)
        self.assertIn("nw_wifi_awdl_diag_text(", bde_val)
        self.assertIn("nw_wifi_awdl_rxcfg(", bde_val)

        plat = (ROOT / "package/YudiWifiPlatform.cpp").read_text(encoding="utf-8")
        self.assertIn("nw_wifi_awdl_next_wait_us(waitUs)", plat)
        awdl_cpp = (ROOT / "package/WifiAwdl.cpp").read_text(encoding="utf-8")
        self.assertNotIn("SYSCTL_PROC(", awdl_cpp)
        cdc = (ROOT / "package/YudiUsbCdc.cpp").read_text(encoding="utf-8")
        self.assertIn('!strcmp(cmd, "awdl")', cdc)
        self.assertIn('!strncmp(cmd, "awdl rxcfg", 10)', cdc)

        # 2. Linux v7.0 ath11k patch-anchor verification
        ref_dir, err = resolve_linux_ath11k_ref()
        if err is not None:
            self.fail(err)
        if ref_dir is None:
            self.skipTest("No Linux v7.0 ath11k checkout found in sibling/WS_ROOT/dev-scratch paths")

        wmi_patched = mod.patch_ath11k_wmi((ref_dir / "wmi.c").read_text(encoding="utf-8"))
        self.assertIn("[WMI_TAG_OFFCHAN_DATA_TX_COMPL_EVENT]\n\t\t= { .min_len = 3 * sizeof(u32) },", wmi_patched)
        self.assertIn("WMI_OFFCHAN_DATA_TX_SEND_CMDID", wmi_patched)
        self.assertIn("WMI_TAG_OFFCHAN_DATA_TX_SEND_CMD", wmi_patched)
        self.assertIn("case WMI_OFFCHAN_DATA_TX_COMPLETION_EVENTID:", wmi_patched)
        offchan_compl_fn = wmi_patched.split("static void ath11k_offchan_data_tx_compl_event(")[1].split("static void ath11k_mgmt_tx_compl_event(")[0]
        self.assertIn("tx_compl_param.ack_rssi = 0;", offchan_compl_fn)
        self.assertNotIn("ev->ack_rssi", offchan_compl_fn)
        self.assertIn("yudi_awdl_wmi_mgmt_rx_hook(", wmi_patched)
        foreign_fn = wmi_patched.split("static void ath11k_wmi_event_scan_foreign_chan(")[1].split("static const char *")[0]
        self.assertIn("yudi_awdl_scan_event_hook(1, freq);", foreign_fn)
        self.assertNotIn("ieee80211_ready_on_channel(", foreign_fn)
        self.assertIn("if (!yudi_awdl_is_p2p_vdev(ar->scan.vdev_id))", wmi_patched)

        mac_patched = mod.patch_ath11k_mac((ref_dir / "mac.c").read_text(encoding="utf-8"))
        self.assertIn("arg->scan_f_promisc_mode = !(y_rf & 1);", mac_patched)
        self.assertIn("arg->scan_f_offchan_mgmt_tx = 1;", mac_patched)
        self.assertIn("arg->scan_f_offchan_data_tx = 1;", mac_patched)
        self.assertIn("arg->adaptive_dwell_time_mode = SCAN_DWELL_MODE_STATIC;", mac_patched)
        self.assertIn("arg->dwell_time_active_2g = stay;", mac_patched)
        self.assertIn("arg->burst_duration = 0;", mac_patched)
        self.assertIn("msecs_to_jiffies(150)", mac_patched)
        self.assertIn("vif->type == NL80211_IFTYPE_P2P_DEVICE", mac_patched)
        self.assertIn("yudi_awdl_is_dot11_data(skb->data, skb->len)", mac_patched)
        self.assertGreaterEqual(mac_patched.count("arvif->vdev_subtype == WMI_VDEV_SUBTYPE_NONE"), 3)
        self.assertIn("yudi_ath11k_reg_alpha2(", mac_patched)
        scan_fin_fn = mac_patched.split("void __ath11k_mac_scan_finish(")[1].split("void ath11k_mac_scan_finish(")[0]
        self.assertIn("if (!yudi_awdl_is_p2p_vdev(ar->scan.vdev_id))\n\t\t\t\tieee80211_remain_on_channel_expired(ar->hw);", scan_fin_fn)

        dp_rx_patched = mod.patch_ath11k_dp_rx((ref_dir / "dp_rx.c").read_text(encoding="utf-8"))
        rxf_fn = dp_rx_patched.split("int yudi_ath11k_set_awdl_rx_filter(")[1].split("static u32 yudi_ath11k_rx_freq")[0]
        self.assertNotIn("ATH11K_FLAG_MONITOR_STARTED", rxf_fn)
        self.assertNotIn("mon_reap_timer", rxf_fn)
        self.assertNotIn("WMI_VDEV_TYPE_MONITOR", rxf_fn)
        self.assertIn("yudi_rxf_changed", rxf_fn)
        self.assertIn("DP_RX_BUFFER_SIZE", rxf_fn)
        self.assertIn("HAL_RXDMA_BUF", rxf_fn)
        self.assertIn("HAL_RXDMA_MONITOR_STATUS", rxf_fn)
        # WCN6855 dp_rxdma_ring_sel_cfg_li FP baseline + MD/MO unicast AirDrop filters
        self.assertIn("HTT_RX_FP_DATA_PKT_FILTER_TLV_FLASG3_UCAST", rxf_fn)
        self.assertIn("HTT_RX_MD_MGMT_PKT_FILTER_TLV_FLAGS1_ACTION", rxf_fn)
        self.assertIn("HTT_RX_MD_DATA_PKT_FILTER_TLV_FLASG3_UCAST", rxf_fn)

        # WCN6855 RSSI, FCS/len/overflow rejection, RAW FCS strip, safe ETHERNET2_DIX reconstruction
        rx_msdu_fn = dp_rx_patched.split("static enum yudi_awdl_verdict yudi_ath11k_rx_msdu(")[1].split("static void yudi_ath11k_reinject_sta(")[0]
        self.assertIn("DP_RX_MPDU_ERR_FCS", rx_msdu_fn)
        self.assertIn("len -= FCS_LEN;", rx_msdu_fn)
        self.assertLess(rx_msdu_fn.index("mpdu_copy = mpdu->u.wcn6855.mpdu_start;"), rx_msdu_fn.index("yudi_ath11k_from_ethernet("))

        deliver_fn = dp_rx_patched.split("static void ath11k_dp_rx_deliver_msdu(")[-1].split("static int ath11k_dp_rx_process_msdu(")[0]
        self.assertLess(deliver_fn.index("struct hal_rx_desc *y_rx_desc ="), deliver_fn.index("*rx_status = *status;"))
        self.assertIn("RX_FLAG_FAILED_FCS_CRC", deliver_fn)
        self.assertIn("(rx_status->flag & RX_FLAG_8023) && y_rx_desc", deliver_fn)
        self.assertIn("u8 awdl_buf[1552];", deliver_fn)
        self.assertIn("msdu->len <= 1536u", deliver_fn)
        self.assertNotIn("rxcb->rx_desc", deliver_fn.split("*rx_status = *status;")[1])

    def test_t_bug1_single_pdev_replenish_anchor(self) -> None:
        bld_path = ROOT / "scripts/build-yudi-ath11k.py"
        spec = importlib.util.spec_from_file_location("build_yudi_ath11k_b1", bld_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        ref_dir, err = resolve_linux_ath11k_ref()
        if err is not None:
            self.fail(err)
        if ref_dir is None:
            self.skipTest("No Linux v7.0 ath11k checkout found")

        dp_patched = mod.patch_ath11k_dp((ref_dir / "dp.c").read_text(encoding="utf-8"))
        self.assertIn("yudi_ath11k_process_rxdma(ab, id, napi, budget)", dp_patched)
        self.assertIn("ath11k_dp_rxbufs_replenish(ab, dp->mac_id, rx_ring, 0,", dp_patched)
        self.assertNotIn("ath11k_dp_rxbufs_replenish(ab, id, rx_ring, 0,", dp_patched)

        dp_rx_patched = mod.patch_ath11k_dp_rx((ref_dir / "dp_rx.c").read_text(encoding="utf-8"))
        rxdma_err_fn = dp_rx_patched.split("int ath11k_dp_process_rxdma_err(")[1].split("void ath11k_dp_process_reo_status(")[0]
        self.assertIn("ath11k_dp_rxbufs_replenish(ab, ar->dp.mac_id, rx_ring, num_buf_freed,", rxdma_err_fn)
        self.assertNotIn("ath11k_dp_rxbufs_replenish(ab, mac_id, rx_ring, num_buf_freed,", rxdma_err_fn)

        proc_rxdma_fn = dp_rx_patched.split("int yudi_ath11k_process_rxdma(")[1].split("static void ath11k_dp_rx_deliver_msdu(")[0]
        self.assertIn("ath11k_dp_rxbufs_replenish(ab, ar->dp.mac_id, rx_ring, taken,", proc_rxdma_fn)
        self.assertLess(proc_rxdma_fn.index("spin_unlock_bh(&srng->lock);"), proc_rxdma_fn.index("yudi_ath11k_rx_mpdu("))

        from_eth_fn = dp_rx_patched.split("static u8 *yudi_ath11k_from_ethernet(")[1].split("static enum yudi_awdl_verdict yudi_ath11k_rx_msdu(")[0]
        self.assertIn("headroom < grow", from_eth_fn)

    def test_t_bug2_boot_panel_radio_power(self) -> None:
        plat = (ROOT / "package/YudiWifiPlatform.cpp").read_text(encoding="utf-8")
        self.assertLess(plat.index("sheng_wifi_awdl_start(st.mac);"), plat.index("sheng_wifi_net_start(st.mac);"))

        awdl_cpp = (ROOT / "package/WifiAwdl.cpp").read_text(encoding="utf-8")
        m_panel = re.search(r'extern "C" void sheng_wifi_awdl_panel_power\(int on\)\s*\{.*?\n\}', awdl_cpp, re.S)
        self.assertIsNotNone(m_panel)
        assert m_panel is not None
        self.assertIn("gAwdlState->power_on || gAwdlState->power_before_sleep", m_panel.group(0))
        self.assertIn("sheng_awdl_handle_wake(gAwdlState, &kAwdlOps);", m_panel.group(0))
        self.assertIn("SHENG_A80211_EV_POWER_CHANGED", m_panel.group(0))

        # Host ASan/UBSan check of boot panel_power(1) vs explicit Wi-Fi-off preservation
        src = r"""
#include "YudiAwdlAbi.h"
#include "WifiAwdlCore.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_cfg_en = -1, g_cfg_calls = 0;
static int mock_cfg(void *c, int en, uint32_t m, const uint8_t *mac) { (void)c;(void)m;(void)mac; g_cfg_en = en; g_cfg_calls++; return 0; }
static int mock_cs(void *c, const uint16_t *f, size_t n) { (void)c;(void)f;(void)n; return 0; }
static void mock_st(void *c, struct nw_wifi_awdl_status *s) { (void)c; memset(s, 0, sizeof *s); }
static void mock_cc(void *c, char cc[3]) { (void)c; cc[0]='C'; cc[1]='N'; cc[2]=0; }
static void mock_q(void *c) { (void)c; g_cfg_en = 0; }

int main(void) {
    struct sheng_awdl_ioctl_state *st = (struct sheng_awdl_ioctl_state *)calloc(1, sizeof *st);
    uint8_t mac[6] = { 0x02, 0x11, 0x22, 0x33, 0x44, 0x55 };
    sheng_awdl_state_init(st, mac);
    struct sheng_awdl_ops ops;
    memset(&ops, 0, sizeof ops);
    ops.configure = mock_cfg; ops.set_chanseq = mock_cs; ops.status_get = mock_st;
    ops.country_get = mock_cc; ops.sleep_quiesce = mock_q;

    /* 1. Boot state: power_on=1, sleeping=0, sync_requested=1 -> panel_power(1) triggers wake + configure(1) */
    st->sync_requested = 1u;
    assert(st->power_on == 1u && st->sleeping == 0u && st->sync_enabled == 0u);
    if (st->sleeping || st->power_on || st->power_before_sleep) {
        sheng_awdl_handle_wake(st, &ops);
    }
    assert(g_cfg_calls >= 1 && g_cfg_en == 1);

    /* 2. Explicit Wi-Fi off -> panel_power(0) -> panel_power(1) must NOT re-enable AWDL */
    sheng_awdl_handle_radio_power(st, &ops, 0);
    assert(st->power_on == 0u && st->power_before_sleep == 0u);
    sheng_awdl_handle_sleep(st, &ops);
    assert(st->sleeping == 1u);
    if (st->sleeping || st->power_on || st->power_before_sleep) {
        sheng_awdl_handle_wake(st, &ops);
    }
    assert(st->sleeping == 0u && st->power_on == 0u);

    free(st);
    puts("T_BUG2_PASS");
    return 0;
}
"""
        mock_ws = """
#ifndef SHENG_WIFI_SCAN_H
#define SHENG_WIFI_SCAN_H
#include <stdint.h>
#include <string.h>
enum { SHENG_APPLE80211_C_FLAG_ACTIVE = 0x0040u };
struct sheng_wifi_channel { uint32_t version, channel, flags; };
static inline uint32_t sheng_wifi_channel_mhz(uint32_t ch, uint32_t fl) { return (fl & 0x10u) ? 5000u + ch*5u : 2407u + ch*5u; }
static inline void sheng_wifi_caps_fill(uint8_t *o) { memset(o, 0, 12); }
#endif
"""
        with tempfile.TemporaryDirectory() as td:
            inc = Path(td) / "inc"
            inc.mkdir()
            (inc / "nw_abi.h").write_text("#ifndef NW_ABI_H\n#define NW_ABI_H\n#endif\n", encoding="utf-8")
            (inc / "WifiScan.h").write_text(mock_ws, encoding="utf-8")
            (inc / "WifiScanResult.h").write_text("#ifndef SHENG_WIFI_SCAN_RESULT_H\n#define SHENG_WIFI_SCAN_RESULT_H\n#endif\n", encoding="utf-8")
            c = Path(td) / "b2.c"
            exe = Path(td) / "b2"
            c.write_text(src, encoding="utf-8")
            subprocess.run(
                ["clang", "-fsanitize=address,undefined", "-Wall", "-Wextra",
                 "-I", str(inc), "-I", str(ROOT / "package"), str(c), "-o", str(exe)],
                check=True,
            )
            res = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
            self.assertIn("T_BUG2_PASS", res.stdout)

    def test_t_bug3_filter_refresh_sta_reinject_and_adaptive_gap(self) -> None:
        body = r"""
int main(void) {
    struct nw_wifi_awdl_events ev = { on_rx, on_state, on_bt, on_act };
    nw_wifi_awdl_set_events(&ev);
    uint8_t self_mac[6] = { 0x06, 0x11, 0x22, 0x33, 0x44, 0x55 };

    /* 1. Filter refresh on every FOREIGN_CHAN */
    assert(nw_wifi_awdl_configure(1, NW_AWDL_OPER_MODE_AUTO, self_mac) == 0);
    yudi_awdl_step();
    int rxf_before = g_rxf_calls;
    yudi_awdl_scan_event_hook(1, g_last_roc_freq);
    yudi_awdl_step();
    assert(g_rxf_calls == rxf_before + 1 && g_last_rxf_mode == 1);
    /* Second FOREIGN_CHAN on same mode=1 MUST re-invoke yudi_ath11k_set_awdl_rx_filter! */
    rxf_before = g_rxf_calls;
    yudi_awdl_scan_event_hook(1, g_last_roc_freq);
    yudi_awdl_step();
    assert(g_rxf_calls == rxf_before + 1 && g_last_rxf_mode == 1);

    /* 2. Heap-backed 64-entry STA reinject dedup + rxcfg bit 14 gate + diag counters */
    assert(yudi_awdl_reinject_allowed() == 1);
    assert(yudi_awdl_sta_reinject_seen(7u, 0u, 42u, 1000000000ULL) == 0);
    assert(yudi_awdl_sta_reinject_seen(7u, 0u, 42u, 1100000000ULL) == 1); /* dup within 250 ms */
    assert(yudi_awdl_sta_reinject_seen(7u, 0u, 42u, 1300000000ULL) == 0); /* allowed after 250 ms */
    yudi_awdl_note_sta_reinject();
    nw_wifi_awdl_rxcfg(1, 0x4000);
    assert(yudi_awdl_reinject_allowed() == 0);
    nw_wifi_awdl_rxcfg(1, 0);

    /* 3. 6 ms dwell-tail TX guard: hold TX when within 6 ms of dwell end */
    int tx_before = g_tx_calls;
    uint8_t eth[64] = {0};
    eth[0] = 0x02; eth[12] = 0x86; eth[13] = 0xdd;
    assert(nw_wifi_awdl_tx(eth, sizeof eth) == 0);
    g_now_ms += (uint64_t)(g_last_roc_dur - 5);
    yudi_awdl_step();
    assert(g_tx_calls == tx_before); /* held by 6 ms tail guard */

    /* End ROC and let discovery boost expire (> 3000 ms) */
    yudi_awdl_scan_event_hook(2, g_last_roc_freq);
    yudi_awdl_step();
    /* Clear queued TX by disabling/re-enabling past cooldown, or draining on next ROC */
    g_now_ms += 4000;
    yudi_awdl_step(); /* starts ROC & drains eth */
    yudi_awdl_scan_event_hook(1, g_last_roc_freq);
    yudi_awdl_step();
    yudi_awdl_scan_event_hook(2, g_last_roc_freq);
    yudi_awdl_step();

    /* 4a. Beacon-only ticks (frames += 1; beacons += 1 every 100 ms) must keep sta_busy == 0
     * and allow the 640 ms idle !sta_busy gap (never pinned to 960 ms by AP beacons!). */
    g_sta_home_freq = 5180u;
    int rocs_before = g_roc_calls;
    for (int i = 0; i < 6; i++) {
        g_now_ms += 100;
        nw_wifi_stats.frames += 1u;
        nw_wifi_stats.beacons += 1u;
        yudi_awdl_step();
    }
    assert(g_roc_calls == rocs_before); /* 600 ms < 640 ms */
    char diag_idle[384] = {0};
    assert(nw_wifi_awdl_diag_text(diag_idle, sizeof diag_idle) == 0);
    assert(strstr(diag_idle, "sta_busy=0") != NULL);
    g_now_ms += 40;
    nw_wifi_stats.frames += 1u;
    nw_wifi_stats.beacons += 1u;
    yudi_awdl_step();
    assert(g_roc_calls == rocs_before + 1); /* 640 ms -> ROC starts under beacon-only traffic! */

    /* End that ROC cleanly */
    yudi_awdl_scan_event_hook(2, g_last_roc_freq);
    yudi_awdl_step();

    /* 4b. Real non-beacon STA data ticks (frames += 10 without beacons) set sta_busy == 1
     * and enforce the 960 ms STA-busy quiet gap! */
    nw_wifi_stats.frames += 10u;
    rocs_before = g_roc_calls;
    g_now_ms += 500;
    yudi_awdl_step(); /* refreshes sta_busy */
    assert(g_roc_calls == rocs_before);
    g_now_ms += 459;
    nw_wifi_stats.frames += 10u;
    yudi_awdl_step();
    assert(g_roc_calls == rocs_before); /* 959 ms < 960 ms */
    g_now_ms += 1;
    yudi_awdl_step();
    assert(g_roc_calls == rocs_before + 1); /* 960 ms -> ROC starts */

    /* Diag text includes reinj=1 and sta_busy=1 */
    char diag[384] = {0};
    assert(nw_wifi_awdl_diag_text(diag, sizeof diag) == 0);
    assert(strstr(diag, "reinj=1") != NULL);
    assert(strstr(diag, "sta_busy=1") != NULL);

    /* 5. Same-channel home_freq == next_freq -> 0 ms gap! */
    uint32_t same_freq = g_last_roc_freq;
    yudi_awdl_scan_event_hook(2, same_freq);
    yudi_awdl_step();
    g_sta_home_freq = same_freq;
    rocs_before = g_roc_calls;
    yudi_awdl_step(); /* 0 ms elapsed -> starts immediately! */
    assert(g_roc_calls == rocs_before + 1);
    yudi_awdl_scan_event_hook(2, g_last_roc_freq);
    yudi_awdl_step();

    /* 6. S5-v2-1: 1 Hz en0 ping under synced US Apple Master peer:
     *    - sta_busy=1 holds at +500 ms and +900 ms (1100 ms hold)
     *    - off-channel ROCs use 36 ms dwell, land on social channels only, total <= 250 ms / 5000 ms (>= 95% en0 airtime)
     *    - synced Apple peer stays alive (peer_count == 1) across the entire 5000 ms run! */
    g_mock_cc[0] = 'U'; g_mock_cc[1] = 'S';
    g_sta_home_freq = 5180u;
    uint8_t peer_mac[6] = { 0x02, 0xaa, 0xbb, 0xcc, 0xdd, 0xee };
    struct nw_awdl_proto *peer = (struct nw_awdl_proto *)calloc(1, sizeof *peer);
    assert(peer != NULL);
    assert(nw_awdl_proto_init(peer, peer_mac, g_now_ms) == 0);
    nw_awdl_proto_set_country(peer, "US");
    peer->election.self_metric = 60u;
    peer->election.master_metric = 60u;
    nw_awdl_proto_set_enabled(peer, true, NW_AWDL_OPER_MODE_AUTO, g_now_ms);
    uint8_t psf[1500];
    size_t psf_len = 0;
    assert(nw_awdl_proto_build_psf(peer, g_now_ms * 1000ULL, psf, sizeof psf, &psf_len) == 0);
    assert(yudi_awdl_wmi_mgmt_rx_hook(psf, psf_len, 5220u, -45) == 1);
    yudi_awdl_step();

    struct nw_wifi_awdl_status st6;
    nw_wifi_awdl_status_get(&st6);
    assert(st6.peer_count == 1 && st6.is_master == 0);

    /* Ensure discovery boost has expired before starting the 5000 ms 1 Hz ping window */
    g_now_ms += 1000;
    nw_wifi_stats.frames += 2u; /* 1 Hz ping starts */
    yudi_awdl_step();
    if (g_roc_calls > 0) {
        yudi_awdl_scan_event_hook(2, g_last_roc_freq);
        yudi_awdl_step();
    }

    uint64_t total_offchan_ms = 0;
    int active_roc = 0;
    uint64_t active_roc_end_ms = 0;
    int checked_500 = 0, checked_900 = 0;
    for (uint64_t elapsed = 20; elapsed <= 5000; elapsed += 20) {
        g_now_ms += 20;
        if ((elapsed % 1000u) == 0u) {
            nw_wifi_stats.frames += 2u; /* 1 Hz en0 ping */
        }
        int prev_rocs = g_roc_calls;
        if (active_roc && g_now_ms >= active_roc_end_ms) {
            yudi_awdl_scan_event_hook(2, g_last_roc_freq);
            active_roc = 0;
        }
        yudi_awdl_step();
        if (g_roc_calls > prev_rocs) {
            assert(g_last_roc_dur == 36);
            assert(g_last_roc_freq == 2437u || g_last_roc_freq == 5220u || g_last_roc_freq == 5745u);
            total_offchan_ms += (uint64_t)g_last_roc_dur;
            active_roc = 1;
            active_roc_end_ms = g_now_ms + (uint64_t)g_last_roc_dur;
            yudi_awdl_scan_event_hook(1, g_last_roc_freq);
            /* Feed a fresh peer PSF on this active AW social slot */
            psf_len = 0;
            assert(nw_awdl_proto_build_psf(peer, g_now_ms * 1000ULL, psf, sizeof psf, &psf_len) == 0);
            assert(yudi_awdl_wmi_mgmt_rx_hook(psf, psf_len, g_last_roc_freq, -45) == 1);
            yudi_awdl_step();
        }
        if (elapsed == 1500u) {
            char d500[384] = {0};
            assert(nw_wifi_awdl_diag_text(d500, sizeof d500) == 0);
            assert(strstr(d500, "sta_busy=1") != NULL);
            checked_500 = 1;
        }
        if (elapsed == 1900u) {
            char d900[384] = {0};
            assert(nw_wifi_awdl_diag_text(d900, sizeof d900) == 0);
            assert(strstr(d900, "sta_busy=1") != NULL);
            checked_900 = 1;
        }
    }
    assert(checked_500 == 1 && checked_900 == 1);
    assert(total_offchan_ms > 0u && total_offchan_ms <= 250u);
    nw_wifi_awdl_status_get(&st6);
    assert(st6.peer_count == 1);
    free(peer);

    puts("T_BUG3_PASS");
    return 0;
}
"""
        out = run_full_proto_harness(body, "t_bug3")
        self.assertIn("T_BUG3_PASS", out)


if __name__ == "__main__":
    unittest.main()

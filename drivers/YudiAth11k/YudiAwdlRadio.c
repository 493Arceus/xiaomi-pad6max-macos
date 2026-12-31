/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* WCN6855 / QCA6490 software AWDL radio bridge for yudi (Linux v7.0 ath11k).
 *
 * Production path (#if defined(CONFIG_ATH11K_PCI) || defined(YUDI_AWDL_FULL_PROTO)):
 *   - Drives upstream pure-C11 nw_awdl_proto.{c,h} + nw_p2p_awdl.{c,h} over a
 *     lazily-created NL80211_IFTYPE_P2P_DEVICE vif (awdl0 LAA MAC) alongside en0.
 *   - All runtime state (protocol engine, 32-slot mgmt RX ring, 2048 B service
 *     TLVs, 1476 B action TX queue, 64-slot data TX/RX queues, dedup tables) is
 *     heap-allocated via lx_plat->alloc so static (__DATA, __data + __bss) stays
 *     well under 256 bytes (16K XNU __DATA ceiling protection).
 *   - All mac80211 / ath11k ops and 3-mode HTT RXDMA filter updates execute
 *     strictly on wifiWorker inside yudi_awdl_step() — NEVER inside WMI/SRNG
 *     spinlocks or XNU caller threads.
 *   - Compact #else mock path is preserved solely for host unit test
 *     tests/test_appleid_airdrop.py (T2). */
#include "lx_pci.h"
#include "lx_plat.h"
#include "nw_abi.h"
#include "nw_mac80211.h"
#include <net/mac80211.h>
#include <linux/ieee80211.h>
#include "YudiAwdlAbi.h"
#include "YudiAwdlFrame.h"
#include <errno.h>
#include <stdio.h>
#include <string.h>

struct ieee80211_vif *nw_wifi_sta_vif(void);
int nw_sta_coex_busy(void);
int nw_sta_tx_pending(void);
void yudi_awdl_roc_ready(void);
void yudi_awdl_roc_expired(void);
void yudi_awdl_step(void);
int yudi_awdl_tx_pending(void);
int yudi_awdl_rx_frame(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz);

#if defined(CONFIG_ATH11K_PCI) || defined(YUDI_AWDL_FULL_PROTO)

#include "nw_p2p_awdl.h"
#include "nw_awdl_proto.h"

/* Internal ath11k hooks defined in patched ath11k/mac.c and ath11k/dp_rx.c */
int yudi_ath11k_vdev_id_for_vif(struct ieee80211_vif *vif);
int yudi_ath11k_reg_alpha2(char out[3]);
int yudi_ath11k_set_awdl_rx_filter(int mode, int rxcfg);

enum {
    YUDI_AWDL_ACT_QUEUE_CAP = 8,
    YUDI_AWDL_DATA_TX_CAP = 64,
    YUDI_AWDL_DATA_RX_CAP = 64,
    YUDI_AWDL_DATA_DEDUP_SLOTS = 16,
    YUDI_AWDL_ACT_BODY_MAX = NW_AWDL_MAX_FRAME_LEN - NW_IEEE80211_HDR_LEN, /* 1476 B */
    YUDI_AWDL_WMI_INFLIGHT_NORM = 6,
    YUDI_AWDL_WMI_INFLIGHT_LONG = 12,
    YUDI_AWDL_LONG_DWELL_MS = 68,
    YUDI_AWDL_WMI_STALE_MS = 200,
    YUDI_AWDL_ROC_WATCHDOG_MS = 250,
    YUDI_AWDL_DISC_DWELL_MS = 48,
    YUDI_AWDL_STA_BUSY_DWELL_MS = 36,
    YUDI_AWDL_MAX_BURST_DWELL_MS = 96,
    YUDI_AWDL_GAP_SINGLE_MS = 32,
    YUDI_AWDL_GAP_BURST_MS = 48,
    YUDI_AWDL_GAP_PEER_IDLE_MS = 56,
    YUDI_AWDL_GAP_STA_BUSY_XFER_MS = 80,
    YUDI_AWDL_GAP_IDLE_ASSOC_MS = 640,
    YUDI_AWDL_GAP_STA_BUSY_IDLE_MS = 960,
    YUDI_AWDL_DISC_BOOST_MS = 3000,
    YUDI_AWDL_DISC_COOLDOWN_MS = 1500,
    YUDI_AWDL_STA_BUSY_HOLD_MS = 1100,
    YUDI_AWDL_DWELL_TAIL_GUARD_MS = 6,
    YUDI_AWDL_STA_SEEN_SLOTS = 64,
    YUDI_AWDL_SELF_METRIC = 50,
};

struct yudi_awdl_sta_seen {
    uint64_t when_ns;
    uint16_t peer_id;
    uint16_t seq;
    uint8_t tid;
};

struct yudi_awdl_act_slot {
    uint8_t dst_mac[6];
    uint16_t len;
    uint32_t freq_mhz;
    uint8_t body[YUDI_AWDL_ACT_BODY_MAX];
};

struct yudi_awdl_eth_slot {
    uint16_t len;
    uint8_t eth[NW_AWDL_MAX_ETH_FRAME];
};

struct yudi_awdl_rx_dedup {
    uint8_t sa[6];
    uint16_t sc;
    uint8_t tid;
    uint8_t valid;
};

struct yudi_awdl_runtime {
    struct nw_awdl_proto proto;
    struct nw_awdl_rx_ring mgmt_rx;
    struct nw_vdev_table vdevs;
    struct nw_roc_engine roc;

    struct ieee80211_vif *p2p_vif;
    int p2p_vdev_id;
    int p2p_added;

    int rx_filter_mode;
    int roc_active;
    int roc_ready;
    int cancel_req;
    int have_roc_end;
    uint32_t roc_freq;
    uint32_t roc_dwell_ms;
    uint64_t roc_start_ms;
    uint64_t last_roc_end_ms;
    uint32_t last_roc_dwell_ms;

    /* Lock-free scan event latches set from WMI under ar->data_lock */
    volatile int scan_ev_foreign;
    volatile uint32_t scan_ev_foreign_freq;
    volatile int scan_ev_complete;
    volatile int scan_ev_error;

    /* WMI off-channel TX in-flight window & completion telemetry */
    volatile uint32_t wmi_tx_inflight;
    uint64_t wmi_tx_last_submit_ms;
    uint32_t wmi_tx_submit_ok;
    uint32_t wmi_tx_submit_err;
    volatile uint32_t wmi_tx_compl_ok;
    volatile uint32_t wmi_tx_compl_err;
    volatile uint32_t wmi_tx_compl_last_status;

    /* Cached notification & country state */
    int bt_coex_ch6;
    char last_cc[2];
    uint8_t last_enabled;
    uint8_t last_is_master;
    uint8_t last_peer_count;
    uint32_t last_peer_events;
    uint64_t last_mif_ms;

    /* Diagnostics counters */
    uint32_t roc_starts;
    uint32_t roc_ready_cnt;
    uint32_t roc_errs;
    uint32_t rx_wmi_cnt;
    uint32_t rx_rxdma_cnt;
    uint32_t rx_wbm_cnt;
    uint32_t rx_dp_cnt;
    uint32_t rx_mon_ppdu;
    uint32_t rx_mon_mpdu;
    uint32_t data_dedup_drops;
    uint32_t sta_reinj_cnt;

    /* STA-priority adaptive off-channel pacing & discovery boost */
    uint32_t sta_last_frames;
    int sta_frames_init;
    uint64_t sta_busy_until_ms;
    uint64_t discovery_boost_until_ms;
    uint64_t discovery_boost_cooldown_until_ms;

    /* Heap-backed 64-entry STA reinject dedup table (zero static .bss!) */
    struct yudi_awdl_sta_seen sta_seen[YUDI_AWDL_STA_SEEN_SLOTS];
    uint32_t sta_seen_next;

    /* Queues & scratch buffers */
    struct yudi_awdl_act_slot act_q[YUDI_AWDL_ACT_QUEUE_CAP];
    unsigned act_head;
    unsigned act_tail;
    unsigned act_count;

    struct yudi_awdl_eth_slot tx_q[YUDI_AWDL_DATA_TX_CAP];
    unsigned tx_head;
    unsigned tx_tail;
    unsigned tx_count;

    struct yudi_awdl_eth_slot rx_q[YUDI_AWDL_DATA_RX_CAP];
    unsigned rx_head;
    unsigned rx_tail;
    unsigned rx_count;

    struct yudi_awdl_rx_dedup rx_dedup[YUDI_AWDL_DATA_DEDUP_SLOTS];
    uint8_t rx_dedup_next;

    uint8_t tx_dot11[NW_AWDL_MAX_DOT11_DATA_FRAME + 32];
    uint8_t act_frame[NW_AWDL_MAX_FRAME_LEN];
    uint8_t rx_eth[1536];
};

/* Minimal static footprint (~64 bytes total) to protect 16K XNU __DATA ceiling. */
static volatile uint32_t g_awdl_lock;
static struct yudi_awdl_runtime *g_awdl;
static struct nw_wifi_awdl_events g_ev;
static volatile int g_awdl_rxcfg;
static volatile int g_awdl_active;
static volatile int g_awdl_p2p_vdev_id = -1;
static volatile uint32_t g_awdl_active_roc_freq;

static inline void awdl_lock(void)
{
    while (__atomic_exchange_n(&g_awdl_lock, 1u, __ATOMIC_ACQUIRE)) {
    }
}

static inline void awdl_unlock(void)
{
    __atomic_store_n(&g_awdl_lock, 0u, __ATOMIC_RELEASE);
}

static uint64_t awdl_now_ms(void)
{
    return (lx_plat && lx_plat->now_ms) ? lx_plat->now_ms() : 0ULL;
}

static uint64_t awdl_now_us(void)
{
    if (lx_plat && lx_plat->now_ns) {
        return lx_plat->now_ns() / 1000ULL;
    }
    return awdl_now_ms() * 1000ULL;
}

static struct yudi_awdl_runtime *yudi_awdl_rt_ensure(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (rt) {
        return rt;
    }
    if (!lx_plat || !lx_plat->alloc) {
        return 0;
    }
    rt = (struct yudi_awdl_runtime *)lx_plat->alloc(sizeof(*rt));
    if (!rt) {
        return 0;
    }
    memset(rt, 0, sizeof(*rt));
    rt->p2p_vdev_id = -1;
    rt->last_cc[0] = 'X';
    rt->last_cc[1] = 'X';
    uint8_t default_mac[6] = { 0x02u, 0x11u, 0x22u, 0x33u, 0x44u, 0x55u };
    struct ieee80211_vif *sta_vif = nw_wifi_sta_vif();
    if (sta_vif && nw_p2p_mac_is_valid_unicast(sta_vif->addr)) {
        yudi_awdl_derive_mac(sta_vif->addr, default_mac);
        (void)nw_vdev_table_init(&rt->vdevs, sta_vif->addr, 0u);
    } else {
        (void)nw_vdev_table_init(&rt->vdevs, default_mac, 0u);
    }
    (void)nw_awdl_proto_init(&rt->proto, default_mac, awdl_now_ms());
    rt->proto.election.self_metric = YUDI_AWDL_SELF_METRIC;
    rt->proto.election.master_metric = YUDI_AWDL_SELF_METRIC;
    nw_awdl_rx_ring_init(&rt->mgmt_rx, 0, 0);
    nw_roc_init(&rt->roc, 0, 0);

    struct yudi_awdl_runtime *expected = 0;
    if (!__atomic_compare_exchange_n(&g_awdl, &expected, rt, 0, __ATOMIC_RELEASE, __ATOMIC_ACQUIRE)) {
        if (lx_plat->free) {
            lx_plat->free(rt);
        }
        return expected;
    }
    return rt;
}

static struct ieee80211_channel *find_chan(struct ieee80211_hw *hw, uint32_t mhz)
{
    if (!hw || !hw->wiphy) {
        return 0;
    }
    for (enum nl80211_band band = 0; band < NUM_NL80211_BANDS; band++) {
        struct ieee80211_supported_band *sb = hw->wiphy->bands[band];
        if (!sb) {
            continue;
        }
        for (int i = 0; i < sb->n_channels; i++) {
            if ((uint32_t)sb->channels[i].center_freq == mhz) {
                return &sb->channels[i];
            }
        }
    }
    return 0;
}

/* Lazily create and reuse one NL80211_IFTYPE_P2P_DEVICE vif on wifiWorker. */
static struct ieee80211_vif *ensure_p2p_vif_worker(struct yudi_awdl_runtime *rt)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    if (!hw || !ops) {
        return 0;
    }
    if (rt->p2p_vif && rt->p2p_added) {
        if (memcmp(rt->p2p_vif->addr, rt->proto.self_mac, 6) == 0) {
            return rt->p2p_vif;
        }
        /* MAC changed via mac_override: re-add P2P_DEVICE vif cleanly with new address. */
        nw_wifi_vif_del(rt->p2p_vif);
        if (ops->remove_interface) {
            ops->remove_interface(hw, rt->p2p_vif);
        }
        rt->p2p_added = 0;
        rt->p2p_vdev_id = -1;
        __atomic_store_n(&g_awdl_p2p_vdev_id, -1, __ATOMIC_RELEASE);
    }
    if (!ops->add_interface || !lx_plat || !lx_plat->alloc) {
        return nw_wifi_sta_vif();
    }
    if (!rt->p2p_vif) {
        size_t sz = sizeof(struct ieee80211_vif) + (size_t)hw->vif_data_size;
        struct ieee80211_vif *vif = (struct ieee80211_vif *)lx_plat->alloc(sz);
        if (!vif) {
            return 0;
        }
        memset(vif, 0, sz);
        vif->type = NL80211_IFTYPE_P2P_DEVICE;
        memcpy(vif->addr, rt->proto.self_mac, 6);
        rt->p2p_vif = vif;
    } else {
        memcpy(rt->p2p_vif->addr, rt->proto.self_mac, 6);
    }
    int rc = ops->add_interface(hw, rt->p2p_vif);
    if (rc != 0) {
        return 0;
    }
    nw_wifi_vif_add(rt->p2p_vif);
    rt->p2p_added = 1;
    rt->p2p_vdev_id = yudi_ath11k_vdev_id_for_vif(rt->p2p_vif);
    __atomic_store_n(&g_awdl_p2p_vdev_id, rt->p2p_vdev_id, __ATOMIC_RELEASE);
    return rt->p2p_vif;
}

static void set_rx_filter_worker(struct yudi_awdl_runtime *rt, int want_mode)
{
    int rxcfg = __atomic_load_n(&g_awdl_rxcfg, __ATOMIC_RELAXED);
    if (rt->rx_filter_mode == want_mode) {
        return;
    }
    if (yudi_ath11k_set_awdl_rx_filter(want_mode, rxcfg) == 0) {
        rt->rx_filter_mode = want_mode;
    } else if (want_mode == 0) {
        rt->rx_filter_mode = 0;
    }
}

static int start_roc_worker(struct yudi_awdl_runtime *rt, uint32_t mhz, uint32_t dwell_ms)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    struct ieee80211_vif *vif = ensure_p2p_vif_worker(rt);
    struct ieee80211_channel *chan;
    if (!hw || !ops || !vif || !ops->remain_on_channel) {
        return -ENODEV;
    }
    chan = find_chan(hw, mhz);
    if (!chan) {
        return -EINVAL;
    }
    return ops->remain_on_channel(hw, vif, chan, (int)dwell_ms, IEEE80211_ROC_TYPE_NORMAL);
}

static void cancel_roc_worker(struct yudi_awdl_runtime *rt)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    struct ieee80211_vif *vif = (rt->p2p_vif && rt->p2p_added) ? rt->p2p_vif : nw_wifi_sta_vif();
    if (hw && ops && vif && ops->cancel_remain_on_channel) {
        (void)ops->cancel_remain_on_channel(hw, vif);
    }
}

static uint32_t wmi_inflight_cap(const struct yudi_awdl_runtime *rt)
{
    return (rt->roc_dwell_ms >= YUDI_AWDL_LONG_DWELL_MS)
        ? (uint32_t)YUDI_AWDL_WMI_INFLIGHT_LONG
        : (uint32_t)YUDI_AWDL_WMI_INFLIGHT_NORM;
}

static int tx_dot11_worker(struct yudi_awdl_runtime *rt, const uint8_t *frame, size_t len, int no_ack)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    struct ieee80211_vif *vif = (rt->p2p_vif && rt->p2p_added) ? rt->p2p_vif : nw_wifi_sta_vif();
    struct sk_buff *skb;
    struct ieee80211_tx_info *info;
    struct ieee80211_tx_control ctl;
    uint64_t now_ms = awdl_now_ms();
    uint32_t inflight = __atomic_load_n(&rt->wmi_tx_inflight, __ATOMIC_ACQUIRE);

    if (!hw || !ops || !ops->tx || !vif) {
        return -ENODEV;
    }
    if (inflight > 0u && rt->wmi_tx_last_submit_ms &&
        now_ms >= rt->wmi_tx_last_submit_ms &&
        (now_ms - rt->wmi_tx_last_submit_ms) >= YUDI_AWDL_WMI_STALE_MS) {
        __atomic_store_n(&rt->wmi_tx_inflight, 0u, __ATOMIC_RELEASE);
        inflight = 0u;
    }
    if (inflight >= wmi_inflight_cap(rt)) {
        return -EBUSY;
    }
    skb = alloc_skb((unsigned)len + 64u, 0);
    if (!skb) {
        rt->wmi_tx_submit_err++;
        return -ENOMEM;
    }
    skb_reserve(skb, 32);
    memcpy(skb_put(skb, (unsigned)len), frame, len);
    info = IEEE80211_SKB_CB(skb);
    memset(info, 0, sizeof *info);
    info->control.vif = vif;
    info->flags = IEEE80211_TX_CTL_TX_OFFCHAN;
    if (no_ack) {
        info->flags |= IEEE80211_TX_CTL_NO_ACK;
    }
    memset(&ctl, 0, sizeof ctl);
    __atomic_fetch_add(&rt->wmi_tx_inflight, 1u, __ATOMIC_ACQ_REL);
    rt->wmi_tx_last_submit_ms = now_ms ? now_ms : 1ULL;
    ops->tx(hw, &ctl, skb);
    rt->wmi_tx_submit_ok++;
    return 0;
}

static void fill_status_locked(const struct yudi_awdl_runtime *rt, struct nw_wifi_awdl_status *out, uint64_t now_ms)
{
    memset(out, 0, sizeof *out);
    out->enabled = rt->proto.enabled ? 1u : 0u;
    out->sync_enabled = rt->proto.sync_enabled ? 1u : 0u;
    out->is_master = nw_awdl_proto_is_master(&rt->proto) ? 1u : 0u;
    out->ch6_active = rt->bt_coex_ch6 ? 1u : 0u;
    out->oper_mode = rt->proto.oper_mode;
    out->current_freq_mhz = rt->roc_active ? rt->roc_freq : nw_awdl_proto_current_freq_mhz(&rt->proto, now_ms);
    memcpy(out->self_mac, rt->proto.self_mac, 6);
    memcpy(out->master_mac, rt->proto.election.master_addr, 6);
    memcpy(out->sync_mac, rt->proto.election.sync_addr, 6);
    out->dist_to_master = rt->proto.election.dist_to_master;
    out->self_metric = rt->proto.election.self_metric;
    out->master_metric = rt->proto.election.master_metric;
    out->master_counter = rt->proto.election.master_counter;
    out->escalated = nw_awdl_proto_is_escalated(&rt->proto, now_ms) ? 1u : 0u;
    out->tx_psf = rt->proto.stats.tx_psf;
    out->tx_mif = rt->proto.stats.tx_mif;
    out->rx_psf = rt->proto.stats.rx_psf;
    out->rx_mif = rt->proto.stats.rx_mif;
    out->tx_data = rt->proto.stats.tx_data;
    out->rx_data = rt->proto.stats.rx_data;
    out->rx_dropped = rt->proto.stats.rx_data_dropped;
    const uint8_t *seq = out->escalated ? rt->proto.active_chanseq : rt->proto.idle_chanseq;
    memcpy(out->chanseq, seq, NW_AWDL_CHANSEQ_LEN);

    uint8_t count = 0;
    for (uint8_t i = 0; i < NW_AWDL_MAX_PEERS && count < NW_WIFI_AWDL_MAX_PEERS; i++) {
        const struct nw_awdl_peer *p = &rt->proto.peers[i];
        if (!p->in_use) {
            continue;
        }
        struct nw_wifi_awdl_peer_info *dst = &out->peers[count++];
        memcpy(dst->mac, p->mac, 6);
        dst->rssi_dbm = p->rssi_dbm;
        dst->version = p->version;
        dst->devclass = p->devclass;
        dst->aw_seq = p->aw_seq;
        dst->last_freq_mhz = p->last_freq_mhz;
        dst->age_ms = (now_ms >= p->last_seen_ms) ? (uint32_t)(now_ms - p->last_seen_ms) : 0u;
        dst->metric = p->election.self_metric;
    }
    out->peer_count = count;
}

static int data_rx_is_dup_locked(struct yudi_awdl_runtime *rt, const uint8_t *dot11, size_t len)
{
    if (len < 24u) {
        return 0;
    }
    uint16_t fc = (uint16_t)(dot11[0] | ((uint16_t)dot11[1] << 8));
    uint16_t sc = (uint16_t)(dot11[22] | ((uint16_t)dot11[23] << 8));
    uint8_t tid = 0u;
    if ((fc & 0x0080u) != 0u && len >= 26u) {
        size_t qos_off = ((fc & 0x0300u) == 0x0300u) ? 30u : 24u;
        if (len >= qos_off + 2u) {
            tid = (uint8_t)(dot11[qos_off] & 0x0fu);
        }
    }
    const uint8_t *sa = dot11 + 10;
    for (uint8_t i = 0; i < YUDI_AWDL_DATA_DEDUP_SLOTS; i++) {
        struct yudi_awdl_rx_dedup *e = &rt->rx_dedup[i];
        if (e->valid && e->sc == sc && e->tid == tid && memcmp(e->sa, sa, 6) == 0) {
            rt->data_dedup_drops++;
            return 1;
        }
    }
    struct yudi_awdl_rx_dedup *slot = &rt->rx_dedup[rt->rx_dedup_next % YUDI_AWDL_DATA_DEDUP_SLOTS];
    rt->rx_dedup_next = (uint8_t)((rt->rx_dedup_next + 1u) % YUDI_AWDL_DATA_DEDUP_SLOTS);
    memcpy(slot->sa, sa, 6);
    slot->sc = sc;
    slot->tid = tid;
    slot->valid = 1u;
    return 0;
}

static void enqueue_rx_eth_locked(struct yudi_awdl_runtime *rt, const uint8_t *eth, size_t len, uint64_t now_ms)
{
    if (len < 14u || len > NW_AWDL_MAX_ETH_FRAME) {
        rt->proto.stats.rx_data_dropped++;
        return;
    }
    if (rt->rx_count >= YUDI_AWDL_DATA_RX_CAP) {
        rt->proto.stats.rx_data_dropped++;
        return;
    }
    struct yudi_awdl_eth_slot *s = &rt->rx_q[rt->rx_tail];
    s->len = (uint16_t)len;
    memcpy(s->eth, eth, len);
    rt->rx_tail = (rt->rx_tail + 1u) % YUDI_AWDL_DATA_RX_CAP;
    rt->rx_count++;
    rt->proto.stats.rx_data++;
    nw_awdl_proto_touch_peer(&rt->proto, eth + 6, now_ms);
    (void)nw_awdl_proto_note_rx_eth(&rt->proto, eth, len, now_ms);
}

/* ---- Hooks called from patched ath11k wmi.c / mac.c / dp_rx.c ---- */

int yudi_awdl_is_active(void)
{
    return __atomic_load_n(&g_awdl_active, __ATOMIC_ACQUIRE);
}

int yudi_awdl_reinject_allowed(void)
{
    return (__atomic_load_n(&g_awdl_rxcfg, __ATOMIC_RELAXED) & 0x4000) == 0 ? 1 : 0;
}

int yudi_awdl_sta_reinject_seen(uint16_t peer_id, uint8_t tid, uint16_t seq, uint64_t now_ns)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return 0;
    }
    awdl_lock();
    for (unsigned i = 0; i < YUDI_AWDL_STA_SEEN_SLOTS; i++) {
        struct yudi_awdl_sta_seen *e = &rt->sta_seen[i];
        if (e->when_ns && e->peer_id == peer_id && e->tid == tid && e->seq == seq &&
            now_ns >= e->when_ns && (now_ns - e->when_ns) < 250000000ULL) {
            awdl_unlock();
            return 1;
        }
    }
    struct yudi_awdl_sta_seen *slot = &rt->sta_seen[rt->sta_seen_next++ % YUDI_AWDL_STA_SEEN_SLOTS];
    slot->when_ns = now_ns ? now_ns : 1ULL;
    slot->peer_id = peer_id;
    slot->tid = tid;
    slot->seq = seq;
    awdl_unlock();
    return 0;
}

void yudi_awdl_note_sta_reinject(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (rt) {
        __atomic_fetch_add(&rt->sta_reinj_cnt, 1u, __ATOMIC_RELAXED);
    }
}

int yudi_awdl_roc_flags(void)
{
    return (__atomic_load_n(&g_awdl_rxcfg, __ATOMIC_RELAXED) >> 4) & 3;
}

int yudi_awdl_is_dot11_data(const uint8_t *frame, size_t len)
{
    if (!frame || len < 24u) {
        return 0;
    }
    uint16_t fc = (uint16_t)(frame[0] | ((uint16_t)frame[1] << 8));
    return ((fc & 0x000cu) == 0x0008u && memcmp(frame + 16, yudi_awdl_bssid, 6) == 0) ? 1 : 0;
}

int yudi_awdl_is_p2p_vdev(uint32_t vdev_id)
{
    int p2p = __atomic_load_n(&g_awdl_p2p_vdev_id, __ATOMIC_ACQUIRE);
    return (p2p >= 0 && (uint32_t)p2p == vdev_id) ? 1 : 0;
}

uint32_t yudi_awdl_active_roc_freq(void)
{
    return __atomic_load_n(&g_awdl_active_roc_freq, __ATOMIC_ACQUIRE);
}

/* Called under ar->data_lock in wmi.c/mac.c: MUST be strictly lock-free & non-blocking!
 * event_kind: 1 = FOREIGN_CHAN, 2 = COMPLETE, 3 = ERROR. */
void yudi_awdl_scan_event_hook(int event_kind, uint32_t freq_mhz)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return;
    }
    if (event_kind == 1) {
        __atomic_store_n(&rt->scan_ev_foreign_freq, freq_mhz, __ATOMIC_RELAXED);
        __atomic_store_n(&rt->scan_ev_foreign, 1, __ATOMIC_RELEASE);
    } else if (event_kind == 2) {
        __atomic_store_n(&rt->scan_ev_complete, 1, __ATOMIC_RELEASE);
    } else if (event_kind == 3) {
        __atomic_store_n(&rt->scan_ev_error, 1, __ATOMIC_RELEASE);
        __atomic_store_n(&rt->scan_ev_complete, 1, __ATOMIC_RELEASE);
    }
}

void yudi_awdl_wmi_tx_compl_hook(uint32_t status, int offchan)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt || !offchan) {
        return;
    }
    uint32_t cur = __atomic_load_n(&rt->wmi_tx_inflight, __ATOMIC_ACQUIRE);
    while (cur > 0u) {
        if (__atomic_compare_exchange_n(&rt->wmi_tx_inflight, &cur, cur - 1u, 0,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            break;
        }
    }
    __atomic_store_n(&rt->wmi_tx_compl_last_status, status, __ATOMIC_RELAXED);
    if (status == 0u) {
        __atomic_fetch_add(&rt->wmi_tx_compl_ok, 1u, __ATOMIC_RELAXED);
    } else {
        __atomic_fetch_add(&rt->wmi_tx_compl_err, 1u, __ATOMIC_RELAXED);
    }
}

int yudi_awdl_wmi_mgmt_rx_hook(const uint8_t *frame, size_t len, uint32_t freq_mhz, int8_t rssi_dbm)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt || !__atomic_load_n(&g_awdl_active, __ATOMIC_ACQUIRE)) {
        return 0;
    }
    if (!nw_awdl_is_action_frame(frame, len)) {
        return 0;
    }
    uint64_t ts_us = awdl_now_us();
    awdl_lock();
    if (!rt->proto.enabled) {
        awdl_unlock();
        return 0;
    }
    uint32_t f = freq_mhz ? freq_mhz : rt->roc_freq;
    enum nw_mgmt_rx_class cls = nw_awdl_rx_ring_ingest(&rt->mgmt_rx, frame, len, f, rssi_dbm, ts_us);
    rt->rx_wmi_cnt++;
    awdl_unlock();
    return (cls != NW_MGMT_RX_OTHER) ? 1 : 0;
}

int yudi_awdl_dp_rx_dot11_hook(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz, int path_tag)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt || !__atomic_load_n(&g_awdl_active, __ATOMIC_ACQUIRE) || !dot11 || len < 24u) {
        return 0;
    }
    if (nw_awdl_is_action_frame(dot11, len)) {
        uint64_t ts_us = awdl_now_us();
        awdl_lock();
        if (!rt->proto.enabled) {
            awdl_unlock();
            return 0;
        }
        uint32_t f = freq_mhz ? freq_mhz : rt->roc_freq;
        enum nw_mgmt_rx_class cls = nw_awdl_rx_ring_ingest(&rt->mgmt_rx, dot11, len, f, rssi, ts_us);
        if (path_tag == 1) rt->rx_rxdma_cnt++;
        else if (path_tag == 2) rt->rx_wbm_cnt++;
        else rt->rx_dp_cnt++;
        awdl_unlock();
        return (cls != NW_MGMT_RX_OTHER) ? 1 : 0;
    }
    uint16_t fc = (uint16_t)(dot11[0] | ((uint16_t)dot11[1] << 8));
    if ((fc & 0x000cu) == 0x0008u && memcmp(dot11 + 16, yudi_awdl_bssid, 6) == 0) {
        uint64_t now_ms = awdl_now_ms();
        awdl_lock();
        if (!rt->proto.enabled) {
            awdl_unlock();
            return 0;
        }
        if (path_tag == 1) rt->rx_rxdma_cnt++;
        else if (path_tag == 2) rt->rx_wbm_cnt++;
        else rt->rx_dp_cnt++;
        if (data_rx_is_dup_locked(rt, dot11, len)) {
            awdl_unlock();
            return 1;
        }
        size_t eth_len = 0u;
        int decap_rc = -1;
        /* Handle WCN6855 NATIVE_WIFI QoS-stripped Data frames (fc=0x0088 with LLC/SNAP at +24). */
        if ((fc & 0x0088u) == 0x0088u && (fc & 0x0300u) != 0x0300u && (fc & 0x8000u) == 0u &&
            len >= 32u && len <= sizeof rt->tx_dot11 &&
            dot11[24] == 0xaau && dot11[25] == 0xaau && dot11[26] == 0x03u &&
            !(len >= 34u && dot11[26] == 0xaau && dot11[27] == 0xaau && dot11[28] == 0x03u)) {
            memcpy(rt->tx_dot11, dot11, len);
            rt->tx_dot11[0] = (uint8_t)(rt->tx_dot11[0] & ~0x80u);
            decap_rc = nw_awdl_data_decap(rt->tx_dot11, len, rt->rx_eth, sizeof rt->rx_eth, &eth_len);
        } else {
            decap_rc = nw_awdl_data_decap(dot11, len, rt->rx_eth, sizeof rt->rx_eth, &eth_len);
        }
        if (decap_rc != 0) {
            eth_len = yudi_awdl_data_to_eth(dot11, len, rt->rx_eth, sizeof rt->rx_eth);
        }
        if (eth_len == 0u) {
            rt->proto.stats.rx_data_dropped++;
        } else {
            enqueue_rx_eth_locked(rt, rt->rx_eth, eth_len, now_ms);
        }
        awdl_unlock();
        return 1;
    }
    return 0;
}

int yudi_awdl_dp_rx_eth_hook(const uint8_t *eth, size_t len, int8_t rssi, uint32_t freq_mhz, int path_tag)
{
    (void)rssi;
    (void)freq_mhz;
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt || !__atomic_load_n(&g_awdl_active, __ATOMIC_ACQUIRE) || !eth || len < 14u || len > NW_AWDL_MAX_ETH_FRAME) {
        return 0;
    }
    uint64_t now_ms = awdl_now_ms();
    awdl_lock();
    if (!rt->proto.enabled) {
        awdl_unlock();
        return 0;
    }
    if (path_tag == 1) rt->rx_rxdma_cnt++;
    else if (path_tag == 2) rt->rx_wbm_cnt++;
    else rt->rx_dp_cnt++;
    enqueue_rx_eth_locked(rt, eth, len, now_ms);
    awdl_unlock();
    return 1;
}

void yudi_awdl_mon_status_hook(uint8_t rssi_comb, uint32_t num_mpdu_fcs_ok)
{
    (void)rssi_comb;
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return;
    }
    rt->rx_mon_ppdu++;
    rt->rx_mon_mpdu += num_mpdu_fcs_ok;
}

/* ---- Public nw_wifi_awdl_* ABI (survives _pong11_ symbol prefixing) ---- */

void nw_wifi_awdl_set_events(const struct nw_wifi_awdl_events *ev)
{
    awdl_lock();
    if (ev) {
        g_ev = *ev;
    } else {
        memset(&g_ev, 0, sizeof g_ev);
    }
    awdl_unlock();
}

int nw_wifi_awdl_configure(int enable, uint32_t oper_mode, const uint8_t *mac_override)
{
    struct nw_wifi_awdl_status st_snap;
    struct nw_wifi_awdl_events ev_snap;
    int notify_bt_off = 0;
    uint64_t now_ms = awdl_now_ms();
    struct yudi_awdl_runtime *rt = 0;

    if (enable) {
        rt = yudi_awdl_rt_ensure();
        if (!rt) {
            return -ENOMEM;
        }
    } else {
        rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    }

    awdl_lock();
    if (!rt) {
        memset(&st_snap, 0, sizeof st_snap);
        ev_snap = g_ev;
        __atomic_store_n(&g_awdl_active, 0, __ATOMIC_RELEASE);
        awdl_unlock();
        if (ev_snap.state_changed) {
            ev_snap.state_changed(&st_snap);
        }
        return 0;
    }
    if (enable) {
        if (mac_override && nw_p2p_mac_is_valid_unicast(mac_override)) {
            int mac_changed = (memcmp(rt->proto.self_mac, mac_override, 6) != 0);
            memcpy(rt->proto.self_mac, mac_override, 6);
            nw_awdl_mac_to_ipv6_ll(mac_override, rt->proto.self_ipv6_ll);
            if (mac_changed) {
                nw_awdl_proto_set_enabled(&rt->proto, false, 0u, now_ms);
            }
        }
        rt->proto.election.self_metric = YUDI_AWDL_SELF_METRIC;
        if (rt->proto.peer_count == 0u) {
            memcpy(rt->proto.election.master_addr, rt->proto.self_mac, 6);
            memcpy(rt->proto.election.sync_addr, rt->proto.self_mac, 6);
            rt->proto.election.dist_to_master = 0u;
            rt->proto.election.master_metric = YUDI_AWDL_SELF_METRIC;
        }
        nw_awdl_proto_set_enabled(&rt->proto, true, oper_mode ? oper_mode : NW_AWDL_OPER_MODE_AUTO, now_ms);
        nw_awdl_rx_ring_set_enabled(&rt->mgmt_rx, true);
        rt->cancel_req = 0;
        if (now_ms >= rt->discovery_boost_cooldown_until_ms) {
            rt->discovery_boost_until_ms = now_ms + YUDI_AWDL_DISC_BOOST_MS;
            rt->discovery_boost_cooldown_until_ms = rt->discovery_boost_until_ms + YUDI_AWDL_DISC_COOLDOWN_MS;
        }
        __atomic_store_n(&g_awdl_active, 1, __ATOMIC_RELEASE);
    } else {
        nw_awdl_proto_set_enabled(&rt->proto, false, oper_mode, now_ms);
        rt->proto.election.self_metric = YUDI_AWDL_SELF_METRIC;
        rt->proto.election.master_metric = YUDI_AWDL_SELF_METRIC;
        nw_awdl_rx_ring_set_enabled(&rt->mgmt_rx, false);
        nw_awdl_rx_ring_flush(&rt->mgmt_rx);
        __atomic_store_n(&g_awdl_active, 0, __ATOMIC_RELEASE);
        __atomic_store_n(&g_awdl_active_roc_freq, 0u, __ATOMIC_RELEASE);
        if (rt->roc_active) {
            rt->cancel_req = 1;
        }
        rt->roc_ready = 0;
        rt->act_head = rt->act_tail = rt->act_count = 0;
        rt->tx_head = rt->tx_tail = rt->tx_count = 0;
        rt->rx_head = rt->rx_tail = rt->rx_count = 0;
        if (rt->bt_coex_ch6) {
            rt->bt_coex_ch6 = 0;
            notify_bt_off = 1;
        }
    }
    fill_status_locked(rt, &st_snap, now_ms);
    rt->last_enabled = st_snap.enabled;
    rt->last_is_master = st_snap.is_master;
    rt->last_peer_count = st_snap.peer_count;
    rt->last_peer_events = rt->proto.stats.peers_added + rt->proto.stats.peers_expired;
    ev_snap = g_ev;
    awdl_unlock();

    if (ev_snap.state_changed) {
        ev_snap.state_changed(&st_snap);
    }
    if (notify_bt_off && ev_snap.bt_coex_changed) {
        ev_snap.bt_coex_changed(0);
    }
    return 0;
}

int nw_wifi_awdl_set_chanseq(const uint16_t *freqs_mhz, size_t count)
{
    if (count > NW_AWDL_CHANSEQ_LEN || (count && !freqs_mhz)) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = yudi_awdl_rt_ensure();
    if (!rt) {
        return -ENOMEM;
    }
    awdl_lock();
    int rc = nw_awdl_proto_set_chanseq_mhz(&rt->proto, freqs_mhz, count);
    awdl_unlock();
    return rc == 0 ? 0 : -EINVAL;
}

void nw_wifi_awdl_status_get(struct nw_wifi_awdl_status *out)
{
    if (!out) {
        return;
    }
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        memset(out, 0, sizeof *out);
        return;
    }
    uint64_t now_ms = awdl_now_ms();
    awdl_lock();
    fill_status_locked(rt, out, now_ms);
    awdl_unlock();
}

void nw_wifi_awdl_sleep_quiesce(void)
{
    (void)nw_wifi_awdl_configure(0, 0, 0);
}

int nw_wifi_awdl_set_service_tlvs(const uint8_t *tlvs, size_t len)
{
    if (len > NW_AWDL_MAX_SERVICE_TLVS || (len && !tlvs)) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = yudi_awdl_rt_ensure();
    if (!rt) {
        return -ENOMEM;
    }
    awdl_lock();
    int rc = nw_awdl_proto_set_service_tlvs(&rt->proto, tlvs, len);
    if (rc == 0) {
        uint64_t now_ms = awdl_now_ms();
        if (now_ms >= rt->discovery_boost_cooldown_until_ms) {
            rt->discovery_boost_until_ms = now_ms + YUDI_AWDL_DISC_BOOST_MS;
            rt->discovery_boost_cooldown_until_ms = rt->discovery_boost_until_ms + YUDI_AWDL_DISC_COOLDOWN_MS;
        }
    }
    awdl_unlock();
    return rc == 0 ? 0 : -EINVAL;
}

int nw_wifi_awdl_tx_action(const uint8_t *dst_mac, uint32_t freq_mhz, const uint8_t *action_body, size_t len)
{
    if (!dst_mac || !action_body || len == 0u || len > YUDI_AWDL_ACT_BODY_MAX) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    awdl_lock();
    if (!rt || !rt->proto.enabled) {
        awdl_unlock();
        return -ENETDOWN;
    }
    if (rt->act_count >= YUDI_AWDL_ACT_QUEUE_CAP) {
        awdl_unlock();
        return -ENOBUFS;
    }
    struct yudi_awdl_act_slot *slot = &rt->act_q[rt->act_tail];
    memcpy(slot->dst_mac, dst_mac, 6);
    slot->freq_mhz = freq_mhz;
    slot->len = (uint16_t)len;
    memcpy(slot->body, action_body, len);
    rt->act_tail = (rt->act_tail + 1u) % YUDI_AWDL_ACT_QUEUE_CAP;
    rt->act_count++;
    awdl_unlock();
    return 0;
}

int nw_wifi_awdl_tx(const uint8_t *eth, size_t len)
{
    if (!eth || len < 14u || len > NW_AWDL_MAX_ETH_FRAME) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    uint64_t now_ms = awdl_now_ms();
    awdl_lock();
    if (!rt || !rt->proto.enabled) {
        awdl_unlock();
        return -ENETDOWN;
    }
    if (rt->tx_count >= YUDI_AWDL_DATA_TX_CAP) {
        awdl_unlock();
        return -ENOBUFS;
    }
    struct yudi_awdl_eth_slot *slot = &rt->tx_q[rt->tx_tail];
    slot->len = (uint16_t)len;
    memcpy(slot->eth, eth, len);
    rt->tx_tail = (rt->tx_tail + 1u) % YUDI_AWDL_DATA_TX_CAP;
    rt->tx_count++;
    (void)nw_awdl_proto_note_tx_eth(&rt->proto, eth, len, now_ms);
    awdl_unlock();
    return 0;
}

void yudi_awdl_roc_ready(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return;
    }
    awdl_lock();
    if (rt->roc_active && !rt->roc_ready) {
        rt->roc_ready = 1;
        rt->roc_ready_cnt++;
    }
    awdl_unlock();
}

void yudi_awdl_roc_expired(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return;
    }
    void (*bt_cb)(int) = 0;
    int notify_bt_off = 0;
    uint64_t now_ms = awdl_now_ms();

    awdl_lock();
    rt->roc_ready = 0;
    rt->roc_active = 0;
    rt->have_roc_end = 1;
    rt->last_roc_end_ms = now_ms;
    rt->last_roc_dwell_ms = rt->roc_dwell_ms;
    __atomic_store_n(&g_awdl_active_roc_freq, 0u, __ATOMIC_RELEASE);
    if (rt->bt_coex_ch6) {
        rt->bt_coex_ch6 = 0;
        notify_bt_off = 1;
        bt_cb = g_ev.bt_coex_changed;
    }
    awdl_unlock();

    if (notify_bt_off && bt_cb) {
        bt_cb(0);
    }
}

int yudi_awdl_tx_pending(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return 0;
    }
    int pending = 0;
    awdl_lock();
    if (rt->cancel_req || rt->rx_count > 0u || nw_awdl_rx_ring_count(&rt->mgmt_rx) > 0u) {
        pending = 1;
    } else if (rt->proto.enabled && rt->roc_ready && (rt->act_count > 0u || rt->tx_count > 0u)) {
        pending = 1;
    }
    awdl_unlock();
    return pending;
}

int yudi_awdl_rx_frame(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz)
{
    return yudi_awdl_dp_rx_dot11_hook(dot11, len, rssi, freq_mhz, 3);
}

uint32_t nw_wifi_awdl_next_wait_us(uint32_t default_us)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt || !__atomic_load_n(&g_awdl_active, __ATOMIC_ACQUIRE)) {
        return default_us;
    }
    uint32_t cap = default_us;
    awdl_lock();
    if (rt->proto.enabled) {
        if (rt->roc_active && rt->roc_ready) {
            if (cap > 2000u) cap = 2000u;
        } else if (rt->roc_active || rt->act_count > 0u || rt->tx_count > 0u || rt->rx_count > 0u ||
                   nw_awdl_rx_ring_count(&rt->mgmt_rx) > 0u) {
            if (cap > 4000u) cap = 4000u;
        } else if (cap > 8000u) {
            cap = 8000u;
        }
    }
    awdl_unlock();
    return cap;
}

int nw_wifi_awdl_rxcfg(int set, int val)
{
    if (set) {
        __atomic_store_n(&g_awdl_rxcfg, val, __ATOMIC_RELEASE);
    }
    return __atomic_load_n(&g_awdl_rxcfg, __ATOMIC_ACQUIRE);
}

int nw_awdl_diag_rxcfg(void)
{
    return __atomic_load_n(&g_awdl_active, __ATOMIC_ACQUIRE) ? 1 : 0;
}

void nw_wifi_country_get(char cc[3])
{
    if (!cc) {
        return;
    }
    if (yudi_ath11k_reg_alpha2(cc) == 0) {
        return;
    }
    /* Fallback before 11d converges: inspect cached AP beacons' Country IE (id 7)
     * so CN social channels ({6, 149}) activate immediately on boot scan #1. */
    int best_sig = -200;
    char best_cc[2] = { 'X', 'X' };
    int n = nw_wifi_bss_count();
    for (int i = 0; i < n; i++) {
        struct nw_bss_info b;
        memset(&b, 0, sizeof b);
        if (nw_wifi_bss_get(i, &b) != 0 || b.signal_dbm <= best_sig) {
            continue;
        }
        for (unsigned o = 0; o + 2u <= b.ie_len && o + 2u + b.ie[o + 1] <= b.ie_len; o += 2u + b.ie[o + 1]) {
            if (b.ie[o] == 7u && b.ie[o + 1] >= 2u) {
                uint8_t c0 = b.ie[o + 2];
                uint8_t c1 = b.ie[o + 3];
                if (c0 >= 'A' && c0 <= 'Z' && c1 >= 'A' && c1 <= 'Z' &&
                    !(c0 == 'X' && c1 == 'X')) {
                    best_cc[0] = (char)c0;
                    best_cc[1] = (char)c1;
                    best_sig = b.signal_dbm;
                    break;
                }
            }
        }
    }
    cc[0] = best_cc[0];
    cc[1] = best_cc[1];
    cc[2] = '\0';
}

int nw_wifi_awdl_diag_text(char *out, size_t cap)
{
    if (!out || cap == 0u) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    char cc[3] = { 'X', 'X', '\0' };
    nw_wifi_country_get(cc);
    if (!rt) {
        snprintf(out, cap, "en=0 cc=%s rxcfg=%d (uninitialized)", cc,
                 __atomic_load_n(&g_awdl_rxcfg, __ATOMIC_RELAXED));
        return 0;
    }
    awdl_lock();
    uint64_t diag_now_ms = awdl_now_ms();
    snprintf(out, cap,
             "en=%u master=%u cc=%c%c freq=%u vdev=%d rxf=%d rxcfg=%d peers=%u "
             "roc=(s=%u r=%u e=%u) psf=(t=%u r=%u) mif=(t=%u r=%u) "
             "data=(t=%u r=%u d=%u dedup=%u) wmi=(inf=%u ok=%u err=%u st=%u) "
             "rxpath=(wmi=%u rxdma=%u wbm=%u dp=%u mon=%u/%u) reinj=%u sta_busy=%u",
             rt->proto.enabled ? 1u : 0u,
             nw_awdl_proto_is_master(&rt->proto) ? 1u : 0u,
             rt->proto.country_code[0] ? rt->proto.country_code[0] : cc[0],
             rt->proto.country_code[1] ? rt->proto.country_code[1] : cc[1],
             rt->roc_active ? rt->roc_freq : rt->proto.current_slot_freq_mhz,
             rt->p2p_vdev_id,
             rt->rx_filter_mode,
             __atomic_load_n(&g_awdl_rxcfg, __ATOMIC_RELAXED),
             (unsigned)rt->proto.peer_count,
             rt->roc_starts, rt->roc_ready_cnt, rt->roc_errs,
             rt->proto.stats.tx_psf, rt->proto.stats.rx_psf,
             rt->proto.stats.tx_mif, rt->proto.stats.rx_mif,
             rt->proto.stats.tx_data, rt->proto.stats.rx_data,
             rt->proto.stats.rx_data_dropped, rt->data_dedup_drops,
             __atomic_load_n(&rt->wmi_tx_inflight, __ATOMIC_RELAXED),
             __atomic_load_n(&rt->wmi_tx_compl_ok, __ATOMIC_RELAXED),
             __atomic_load_n(&rt->wmi_tx_compl_err, __ATOMIC_RELAXED),
             __atomic_load_n(&rt->wmi_tx_compl_last_status, __ATOMIC_RELAXED),
             rt->rx_wmi_cnt, rt->rx_rxdma_cnt, rt->rx_wbm_cnt, rt->rx_dp_cnt,
             rt->rx_mon_ppdu, rt->rx_mon_mpdu,
             __atomic_load_n(&rt->sta_reinj_cnt, __ATOMIC_RELAXED),
             (diag_now_ms < rt->sta_busy_until_ms) ? 1u : 0u);
    awdl_unlock();
    return 0;
}

void yudi_awdl_step(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_awdl, __ATOMIC_ACQUIRE);
    if (!rt) {
        return;
    }

    uint64_t now_ms = awdl_now_ms();
    uint64_t now_us = awdl_now_us();
    int coex_busy = nw_sta_coex_busy();
    struct nw_wifi_status sta_st;
    memset(&sta_st, 0, sizeof sta_st);
    nw_wifi_status_get(&sta_st);
    int sta_up = (sta_st.state == NW_STA_UP);
    uint32_t sta_home_freq = sta_up ? sta_st.freq_mhz : 0u;
    uint32_t sta_data_frames = nw_wifi_stats.frames - nw_wifi_stats.beacons;
    if (!sta_up || !rt->sta_frames_init) {
        rt->sta_last_frames = sta_data_frames;
        rt->sta_frames_init = 1;
    } else if (sta_data_frames != rt->sta_last_frames || nw_sta_tx_pending()) {
        rt->sta_last_frames = sta_data_frames;
        rt->sta_busy_until_ms = now_ms + YUDI_AWDL_STA_BUSY_HOLD_MS;
    }

    /* 0. Consume lock-free WMI scan event latches from ar->data_lock context. */
    if (__atomic_exchange_n(&rt->scan_ev_foreign, 0, __ATOMIC_ACQ_REL)) {
        uint32_t f = __atomic_load_n(&rt->scan_ev_foreign_freq, __ATOMIC_RELAXED);
        awdl_lock();
        if (rt->roc_active && (!f || f == rt->roc_freq)) {
            if (!rt->roc_ready) {
                rt->roc_ready = 1;
                rt->roc_ready_cnt++;
                rt->roc_start_ms = awdl_now_ms();
            }
            /* Force HTT filter re-apply on every FOREIGN_CHAN (FW resets scan filter). */
            rt->rx_filter_mode = -1;
        }
        awdl_unlock();
    }
    if (__atomic_exchange_n(&rt->scan_ev_complete, 0, __ATOMIC_ACQ_REL)) {
        int had_err = __atomic_exchange_n(&rt->scan_ev_error, 0, __ATOMIC_ACQ_REL);
        if (had_err) {
            rt->roc_errs++;
        }
        yudi_awdl_roc_expired();
    }

    /* 1. Sync regulatory country code into nw_awdl_proto ("CN" -> {6,149}, else {6,44}). */
    {
        char cc[3] = { 'X', 'X', '\0' };
        nw_wifi_country_get(cc);
        if (cc[0] >= 'A' && cc[0] <= 'Z' && cc[1] >= 'A' && cc[1] <= 'Z' &&
            !(cc[0] == 'X' && cc[1] == 'X') &&
            (cc[0] != rt->last_cc[0] || cc[1] != rt->last_cc[1])) {
            awdl_lock();
            nw_awdl_proto_set_country(&rt->proto, cc);
            rt->last_cc[0] = cc[0];
            rt->last_cc[1] = cc[1];
            awdl_unlock();
        }
    }

    /* 2. Drain management RX ring into nw_awdl_proto + action_rx callback. */
    {
        struct nw_wifi_awdl_events ev_snap;
        awdl_lock();
        ev_snap = g_ev;
        awdl_unlock();

        for (unsigned n = 0; n < NW_AWDL_RX_RING_SLOTS; n++) {
            struct nw_awdl_rx_meta meta;
            size_t flen = 0u;
            awdl_lock();
            int got = nw_awdl_rx_ring_pop(&rt->mgmt_rx, &meta, rt->act_frame, sizeof rt->act_frame, &flen);
            if (got == 0 && rt->proto.enabled) {
                (void)nw_awdl_proto_ingest_rx(&rt->proto, &meta, rt->act_frame, flen, now_ms);
            }
            awdl_unlock();
            if (got != 0) {
                break;
            }
            if (ev_snap.action_rx && flen > NW_IEEE80211_HDR_LEN) {
                struct nw_wifi_awdl_action_meta am;
                memset(&am, 0, sizeof am);
                memcpy(am.src_mac, meta.sa, 6);
                memcpy(am.dst_mac, meta.da, 6);
                memcpy(am.bssid, meta.bssid, 6);
                am.rssi_dbm = meta.rssi_dbm;
                am.subtype = meta.awdl_subtype;
                am.freq_mhz = meta.freq_mhz;
                am.rx_ts_us = meta.rx_ts_us;
                ev_snap.action_rx(&am, rt->act_frame + NW_IEEE80211_HDR_LEN, flen - NW_IEEE80211_HDR_LEN);
            }
        }

        /* Drain data RX queue to awdl0 rx callback (strictly outside awdl_lock). */
        for (unsigned n = 0; n < YUDI_AWDL_DATA_RX_CAP; n++) {
            uint16_t dlen = 0u;
            awdl_lock();
            if (rt->rx_count > 0u) {
                struct yudi_awdl_eth_slot *s = &rt->rx_q[rt->rx_head];
                dlen = s->len;
                if (dlen >= 14u && dlen <= sizeof rt->rx_eth) {
                    memcpy(rt->rx_eth, s->eth, dlen);
                } else {
                    dlen = 0u;
                }
                rt->rx_head = (rt->rx_head + 1u) % YUDI_AWDL_DATA_RX_CAP;
                rt->rx_count--;
            }
            awdl_unlock();
            if (dlen == 0u) {
                break;
            }
            if (ev_snap.rx) {
                ev_snap.rx(rt->rx_eth, dlen);
            }
        }
    }

    /* 3. Peer expiry, election recompute, and state_changed notification. */
    {
        int notify_state = 0;
        struct nw_wifi_awdl_status st_snap;
        struct nw_wifi_awdl_events ev_snap;
        awdl_lock();
        if (rt->proto.enabled) {
            (void)nw_awdl_proto_expire_peers(&rt->proto, now_ms);
            nw_awdl_proto_recompute_election(&rt->proto, now_ms);
            uint32_t peer_ev = rt->proto.stats.peers_added + rt->proto.stats.peers_expired;
            uint8_t cur_master = nw_awdl_proto_is_master(&rt->proto) ? 1u : 0u;
            if (cur_master != rt->last_is_master ||
                rt->proto.peer_count != rt->last_peer_count ||
                peer_ev != rt->last_peer_events) {
                fill_status_locked(rt, &st_snap, now_ms);
                rt->last_is_master = cur_master;
                rt->last_peer_count = rt->proto.peer_count;
                rt->last_peer_events = peer_ev;
                ev_snap = g_ev;
                notify_state = 1;
            }
        }
        awdl_unlock();
        if (notify_state && ev_snap.state_changed) {
            ev_snap.state_changed(&st_snap);
        }
    }

    /* 4. Preempt / cancel active ROC on disable, sleep quiesce, or STA coex busy; revert HTT filter to mode 0! */
    int do_cancel = 0;
    int notify_bt = 0;
    int bt_val = 0;
    void (*bt_cb)(int) = 0;
    int enabled = 0;
    int roc_active = 0;
    int roc_ready = 0;

    awdl_lock();
    if (rt->cancel_req || (rt->roc_active && (!rt->proto.enabled || coex_busy))) {
        rt->cancel_req = 0;
        if (rt->roc_active) {
            do_cancel = 1;
            rt->roc_active = 0;
            rt->roc_ready = 0;
            rt->have_roc_end = 1;
            rt->last_roc_end_ms = now_ms;
            rt->last_roc_dwell_ms = rt->roc_dwell_ms;
            __atomic_store_n(&g_awdl_active_roc_freq, 0u, __ATOMIC_RELEASE);
        }
        if (rt->bt_coex_ch6) {
            rt->bt_coex_ch6 = 0;
            notify_bt = 1;
            bt_val = 0;
            bt_cb = g_ev.bt_coex_changed;
        }
    } else if (rt->roc_active && now_ms >= rt->roc_start_ms &&
               (now_ms - rt->roc_start_ms) >= (rt->roc_dwell_ms + YUDI_AWDL_ROC_WATCHDOG_MS)) {
        rt->roc_active = 0;
        rt->roc_ready = 0;
        rt->have_roc_end = 1;
        rt->last_roc_end_ms = now_ms;
        rt->last_roc_dwell_ms = rt->roc_dwell_ms;
        rt->roc_errs++;
        __atomic_store_n(&g_awdl_active_roc_freq, 0u, __ATOMIC_RELEASE);
        if (rt->bt_coex_ch6) {
            rt->bt_coex_ch6 = 0;
            notify_bt = 1;
            bt_val = 0;
            bt_cb = g_ev.bt_coex_changed;
        }
    }
    enabled = rt->proto.enabled ? 1 : 0;
    roc_active = rt->roc_active;
    roc_ready = rt->roc_ready;
    awdl_unlock();

    if (do_cancel) {
        set_rx_filter_worker(rt, 0);
        cancel_roc_worker(rt);
    }
    if (notify_bt && bt_cb) {
        bt_cb(bt_val);
    }
    if (!enabled || coex_busy) {
        if (rt->rx_filter_mode != 0) {
            set_rx_filter_worker(rt, 0);
        }
        return;
    }

    /* 5. Active on-channel ROC: engage 3-mode HTT filter, send PSF/MIF heartbeat, drain Action & Data TX. */
    if (roc_active && roc_ready) {
        int want_filter = 1;
        awdl_lock();
        if (rt->proto.peer_count > 0u || rt->tx_count > 0u || nw_awdl_proto_is_escalated(&rt->proto, now_ms)) {
            want_filter = 2;
        }
        awdl_unlock();
        set_rx_filter_worker(rt, want_filter);

        /* 6 ms dwell-tail TX guard: avoid firmware TX drops at the end of a ROC dwell. */
        if (rt->roc_dwell_ms > YUDI_AWDL_DWELL_TAIL_GUARD_MS &&
            now_ms >= rt->roc_start_ms &&
            (now_ms - rt->roc_start_ms) + YUDI_AWDL_DWELL_TAIL_GUARD_MS >= rt->roc_dwell_ms) {
            return;
        }

        /* 5a. Periodic Sync Frame (PSF) every NW_AWDL_PSF_PERIOD_MS (110 ms) */
        size_t psf_len = 0u;
        awdl_lock();
        if (rt->proto.sync_enabled &&
            (rt->proto.last_psf_ms == 0ULL || now_ms >= rt->proto.last_psf_ms + NW_AWDL_PSF_PERIOD_MS)) {
            if (nw_awdl_proto_build_psf(&rt->proto, now_us, rt->act_frame, sizeof rt->act_frame, &psf_len) == 0) {
                rt->proto.last_psf_ms = now_ms ? now_ms : 1ULL;
            } else {
                psf_len = 0u;
            }
        }
        awdl_unlock();
        if (psf_len > 0u) {
            (void)tx_dot11_worker(rt, rt->act_frame, psf_len, 1);
        }

        /* 5b. Master Indication Frame (MIF) heartbeat */
        size_t mif_len = 0u;
        awdl_lock();
        uint64_t mif_period = nw_awdl_proto_is_master(&rt->proto) ? NW_AWDL_MIF_PERIOD_MS : 48ULL;
        if (rt->proto.sync_enabled &&
            (rt->last_mif_ms == 0ULL || now_ms >= rt->last_mif_ms + mif_period)) {
            if (nw_awdl_proto_build_mif(&rt->proto, now_us, rt->act_frame, sizeof rt->act_frame, &mif_len) == 0) {
                rt->last_mif_ms = now_ms ? now_ms : 1ULL;
            } else {
                mif_len = 0u;
            }
        }
        awdl_unlock();
        if (mif_len > 0u) {
            (void)tx_dot11_worker(rt, rt->act_frame, mif_len, 1);
        }

        /* 5c. Queued userspace Action frames (up to 1476 B) */
        for (unsigned n = 0; n < YUDI_AWDL_ACT_QUEUE_CAP; n++) {
            if (__atomic_load_n(&rt->wmi_tx_inflight, __ATOMIC_ACQUIRE) >= wmi_inflight_cap(rt)) {
                break;
            }
            size_t flen = 0u;
            int no_ack = 0;
            awdl_lock();
            if (rt->act_count > 0u) {
                struct yudi_awdl_act_slot *s = &rt->act_q[rt->act_head];
                uint16_t seq = rt->proto.action_seq++;
                no_ack = nw_p2p_mac_is_broadcast(s->dst_mac) ? 1 : 0;
                if (nw_awdl_wrap_raw_action_frame(s->dst_mac, rt->proto.self_mac, yudi_awdl_bssid,
                                                  seq, s->body, s->len,
                                                  rt->act_frame, sizeof rt->act_frame, &flen) == 0) {
                    rt->act_head = (rt->act_head + 1u) % YUDI_AWDL_ACT_QUEUE_CAP;
                    rt->act_count--;
                } else {
                    rt->act_head = (rt->act_head + 1u) % YUDI_AWDL_ACT_QUEUE_CAP;
                    rt->act_count--;
                    flen = 0u;
                }
            }
            awdl_unlock();
            if (flen == 0u) {
                break;
            }
            if (tx_dot11_worker(rt, rt->act_frame, flen, no_ack) == -EBUSY) {
                break;
            }
        }

        /* 5d. Queued Ethernet II Data frames -> Apple AWDL LLC/SNAP + 8B subheader */
        for (unsigned n = 0; n < YUDI_AWDL_DATA_TX_CAP; n++) {
            if (__atomic_load_n(&rt->wmi_tx_inflight, __ATOMIC_ACQUIRE) >= wmi_inflight_cap(rt)) {
                break;
            }
            size_t dlen = 0u;
            int no_ack = 0;
            int hold_for_peer_chan = 0;
            awdl_lock();
            if (rt->tx_count > 0u) {
                struct yudi_awdl_eth_slot *s = &rt->tx_q[rt->tx_head];
                no_ack = (s->eth[0] & 1u) ? 1 : 0;
                if (!no_ack && !nw_awdl_proto_peer_ready_on_chan_ex(&rt->proto, s->eth, rt->roc_freq, now_us, true)) {
                    hold_for_peer_chan = 1;
                } else if (nw_awdl_data_encap(&rt->proto, s->eth, s->len,
                                              rt->tx_dot11, sizeof rt->tx_dot11, &dlen) == 0) {
                    rt->tx_head = (rt->tx_head + 1u) % YUDI_AWDL_DATA_TX_CAP;
                    rt->tx_count--;
                } else {
                    rt->tx_head = (rt->tx_head + 1u) % YUDI_AWDL_DATA_TX_CAP;
                    rt->tx_count--;
                    dlen = 0u;
                }
            }
            awdl_unlock();
            if (hold_for_peer_chan || dlen == 0u) {
                break;
            }
            if (tx_dot11_worker(rt, rt->tx_dot11, dlen, no_ack) == -EBUSY) {
                break;
            }
        }
        return;
    }

    /* 6. Idle between ROCs: keep HTT RX filter at mode 0 and enforce STA-priority adaptive home-channel gap. */
    if (!roc_active) {
        if (rt->rx_filter_mode != 0) {
            set_rx_filter_worker(rt, 0);
        }

        uint32_t next_freq = 0u;
        uint32_t next_dwell = YUDI_AWDL_DISC_DWELL_MS;
        int can_start = 0;
        int from_act_freq = 0;

        awdl_lock();
        int tx_queued = (rt->act_count > 0u || rt->tx_count > 0u);
        int escalated = nw_awdl_proto_is_escalated(&rt->proto, now_ms) ? 1 : 0;
        int sta_busy = (sta_up && now_ms < rt->sta_busy_until_ms) ? 1 : 0;
        int in_boost = (now_ms < rt->discovery_boost_until_ms) ? 1 : 0;

        if (rt->act_count > 0u && rt->act_q[rt->act_head].freq_mhz != 0u) {
            next_freq = rt->act_q[rt->act_head].freq_mhz;
            from_act_freq = 1;
        } else {
            next_freq = nw_awdl_proto_current_freq_mhz(&rt->proto, now_ms);
            if (next_freq == 0u &&
                (tx_queued || !rt->proto.has_master_sync || rt->proto.peer_count == 0u)) {
                next_freq = nw_awdl_chan_to_freq(nw_awdl_proto_master_channel(&rt->proto));
            }
        }

        uint64_t min_gap = 0ULL;
        int offchan_sta = (sta_up && !(sta_home_freq != 0u && next_freq == sta_home_freq)) ? 1 : 0;
        if (offchan_sta) {
            if (sta_busy) {
                if (tx_queued || escalated) {
                    min_gap = YUDI_AWDL_GAP_STA_BUSY_XFER_MS; /* 80 ms balanced gap under active STA */
                } else if (in_boost) {
                    min_gap = 192ULL;
                } else {
                    min_gap = YUDI_AWDL_GAP_STA_BUSY_IDLE_MS; /* 960 ms (>95% STA airtime) */
                }
            } else if (rt->last_roc_dwell_ms >= 64u) {
                min_gap = YUDI_AWDL_GAP_BURST_MS; /* >= 48 ms after <= 96 ms burst */
            } else if (tx_queued || escalated || in_boost) {
                min_gap = YUDI_AWDL_GAP_SINGLE_MS; /* >= 32 ms after single discovery dwell */
            } else if (rt->proto.peer_count > 0u) {
                min_gap = YUDI_AWDL_GAP_PEER_IDLE_MS; /* 56 ms settled peer idle */
            } else {
                min_gap = YUDI_AWDL_GAP_IDLE_ASSOC_MS; /* 640 ms quiet idle en0 */
            }
        }
        if (next_freq != 0u && (!rt->have_roc_end ||
            (now_ms >= rt->last_roc_end_ms && (now_ms - rt->last_roc_end_ms) >= min_gap))) {
            can_start = 1;
            if (tx_queued || escalated) {
                uint32_t multi = nw_awdl_proto_multi_slot_dwell_ms(&rt->proto, now_ms, 2u);
                if (multi > YUDI_AWDL_MAX_BURST_DWELL_MS) {
                    multi = YUDI_AWDL_MAX_BURST_DWELL_MS;
                }
                next_dwell = (multi >= YUDI_AWDL_DISC_DWELL_MS) ? multi : YUDI_AWDL_DISC_DWELL_MS;
            } else if (sta_busy && offchan_sta) {
                next_dwell = YUDI_AWDL_STA_BUSY_DWELL_MS; /* 36 ms brief probe under active STA */
            }
        }
        awdl_unlock();

        if (can_start && next_freq != 0u) {
            int rc = start_roc_worker(rt, next_freq, next_dwell);
            if (rc != 0 && from_act_freq) {
                awdl_lock();
                next_freq = nw_awdl_chan_to_freq(nw_awdl_proto_master_channel(&rt->proto));
                awdl_unlock();
                rc = start_roc_worker(rt, next_freq, next_dwell);
            }
            notify_bt = 0;
            bt_cb = 0;
            awdl_lock();
            if (rc == 0) {
                uint64_t started_ms = awdl_now_ms();
                rt->roc_active = 1;
                rt->roc_ready = 0;
                rt->roc_freq = next_freq;
                rt->roc_dwell_ms = next_dwell;
                rt->roc_start_ms = started_ms;
                rt->roc_starts++;
                rt->proto.current_slot_freq_mhz = next_freq;
                __atomic_store_n(&g_awdl_active_roc_freq, next_freq, __ATOMIC_RELEASE);
                int next_ch6 = (next_freq == YUDI_AWDL_SOCIAL_CH6) ? 1 : 0;
                if (next_ch6 != rt->bt_coex_ch6) {
                    rt->bt_coex_ch6 = next_ch6;
                    notify_bt = 1;
                    bt_val = next_ch6;
                    bt_cb = g_ev.bt_coex_changed;
                }
            } else {
                rt->roc_errs++;
                rt->have_roc_end = 1;
                rt->last_roc_end_ms = now_ms;
            }
            awdl_unlock();
            if (notify_bt && bt_cb) {
                bt_cb(bt_val);
            }
        }
    }
}

#else /* Compact host-test mock path for untouched tests/test_appleid_airdrop.py (T2) */

enum {
    YUDI_AWDL_ACT_QUEUE_CAP = 8,
    YUDI_AWDL_ROC_DWELL_MS = 50,
    YUDI_AWDL_ROC_WATCHDOG_MS = 250,
    YUDI_AWDL_GAP_ASSOC_IDLE_MS = 192,
    YUDI_AWDL_GAP_ACTIVE_MS = 56,
};

struct yudi_awdl_act_slot {
    uint8_t dst_mac[6];
    uint16_t len;
    uint32_t freq_mhz;
    uint8_t body[512];
};

struct yudi_awdl_data_slot {
    uint16_t len;
    uint8_t eth[1514];
};

struct yudi_awdl_runtime {
    struct yudi_awdl_act_slot act_q[YUDI_AWDL_ACT_QUEUE_CAP];
    unsigned act_head;
    unsigned act_tail;
    unsigned act_count;
    struct yudi_awdl_data_slot data_q[YUDI_AWDL_TX_INFLIGHT];
    unsigned data_head;
    unsigned data_tail;
    unsigned data_count;
    uint8_t rx_eth[1536];
    uint8_t tx_frame[32 + 1536];
    uint8_t tlvs[512];
    size_t tlv_len;
};

static volatile uint32_t g_awdl_lock;
static struct nw_wifi_awdl_events g_ev;
static struct nw_wifi_awdl_status g_st;
static uint16_t g_chanseq[16];
static size_t g_chanseq_n;
static size_t g_chanseq_idx;
static struct yudi_awdl_runtime *g_rt;
static int g_roc_active;
static int g_roc_ready;
static int g_cancel_req;
static int g_have_roc_end;
static uint32_t g_roc_freq;
static uint64_t g_roc_start_ms;
static uint64_t g_last_roc_end_ms;
static volatile int g_mock_rxcfg;

static inline void awdl_lock(void)
{
    while (__atomic_exchange_n(&g_awdl_lock, 1u, __ATOMIC_ACQUIRE)) {
    }
}

static inline void awdl_unlock(void)
{
    __atomic_store_n(&g_awdl_lock, 0u, __ATOMIC_RELEASE);
}

static uint64_t awdl_now_ms(void)
{
    return (lx_plat && lx_plat->now_ms) ? lx_plat->now_ms() : 0ULL;
}

static struct yudi_awdl_runtime *yudi_awdl_rt_ensure(void)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);
    if (rt) {
        return rt;
    }
    if (!lx_plat || !lx_plat->alloc) {
        return 0;
    }
    rt = (struct yudi_awdl_runtime *)lx_plat->alloc(sizeof(*rt));
    if (!rt) {
        return 0;
    }
    memset(rt, 0, sizeof(*rt));
    struct yudi_awdl_runtime *expected = 0;
    if (!__atomic_compare_exchange_n(&g_rt, &expected, rt, 0, __ATOMIC_RELEASE, __ATOMIC_ACQUIRE)) {
        if (lx_plat->free) {
            lx_plat->free(rt);
        }
        return expected;
    }
    return rt;
}

static uint8_t freq_to_chan(uint16_t mhz)
{
    if (mhz >= 5000u && mhz <= 5900u) {
        return (uint8_t)((mhz - 5000u) / 5u);
    }
    if (mhz == 2484u) {
        return 14u;
    }
    if (mhz >= 2412u && mhz <= 2472u) {
        return (uint8_t)((mhz - 2407u) / 5u);
    }
    return 0u;
}

static uint32_t next_chanseq_freq_locked(void)
{
    if (g_chanseq_n == 0u) {
        return YUDI_AWDL_SOCIAL_CH149;
    }
    for (size_t tries = 0; tries < g_chanseq_n; tries++) {
        size_t idx = g_chanseq_idx % g_chanseq_n;
        g_chanseq_idx = (idx + 1u) % g_chanseq_n;
        if (g_chanseq[idx] != 0u) {
            return (uint32_t)g_chanseq[idx];
        }
    }
    return YUDI_AWDL_SOCIAL_CH149;
}

static struct ieee80211_channel *find_chan(struct ieee80211_hw *hw, uint32_t mhz)
{
    if (!hw || !hw->wiphy) {
        return 0;
    }
    for (enum nl80211_band band = 0; band < NUM_NL80211_BANDS; band++) {
        struct ieee80211_supported_band *sb = hw->wiphy->bands[band];
        if (!sb) {
            continue;
        }
        for (int i = 0; i < sb->n_channels; i++) {
            if ((uint32_t)sb->channels[i].center_freq == mhz) {
                return &sb->channels[i];
            }
        }
    }
    return 0;
}

static int start_roc_worker(uint32_t mhz)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    struct ieee80211_vif *vif = nw_wifi_sta_vif();
    struct ieee80211_channel *chan;
    if (!hw || !ops || !vif || !ops->remain_on_channel) {
        return -ENODEV;
    }
    chan = find_chan(hw, mhz);
    if (!chan) {
        return -EINVAL;
    }
    return ops->remain_on_channel(hw, vif, chan, YUDI_AWDL_ROC_DWELL_MS, IEEE80211_ROC_TYPE_NORMAL);
}

static void cancel_roc_worker(void)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    struct ieee80211_vif *vif = nw_wifi_sta_vif();
    if (hw && ops && vif && ops->cancel_remain_on_channel) {
        (void)ops->cancel_remain_on_channel(hw, vif);
    }
}

static int tx_dot11_worker(const uint8_t *frame, size_t len)
{
    struct ieee80211_hw *hw = nw_wifi_hw();
    const struct ieee80211_ops *ops = nw_wifi_ops();
    struct ieee80211_vif *vif = nw_wifi_sta_vif();
    struct sk_buff *skb;
    struct ieee80211_tx_info *info;
    struct ieee80211_tx_control ctl;
    if (!hw || !ops || !ops->tx || !vif) {
        return -ENODEV;
    }
    skb = alloc_skb((unsigned)len + 64u, 0);
    if (!skb) {
        return -ENOMEM;
    }
    skb_reserve(skb, 32);
    memcpy(skb_put(skb, (unsigned)len), frame, len);
    info = IEEE80211_SKB_CB(skb);
    memset(info, 0, sizeof *info);
    info->control.vif = vif;
    memset(&ctl, 0, sizeof ctl);
    ops->tx(hw, &ctl, skb);
    return 0;
}

void nw_wifi_awdl_set_events(const struct nw_wifi_awdl_events *ev)
{
    awdl_lock();
    if (ev) {
        g_ev = *ev;
    } else {
        memset(&g_ev, 0, sizeof g_ev);
    }
    awdl_unlock();
}

int nw_wifi_awdl_configure(int enable, uint32_t oper_mode, const uint8_t *mac_override)
{
    struct nw_wifi_awdl_status st_snap;
    struct nw_wifi_awdl_events ev_snap;
    int notify_bt_off = 0;
    struct yudi_awdl_runtime *rt = 0;

    if (enable) {
        rt = yudi_awdl_rt_ensure();
        if (!rt) {
            return -ENOMEM;
        }
    } else {
        rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);
    }

    awdl_lock();
    g_st.oper_mode = oper_mode;
    if (!enable) {
        g_st.enabled = 0;
        g_st.sync_enabled = 0;
        if (g_roc_active) {
            g_cancel_req = 1;
        }
        g_roc_ready = 0;
        if (rt) {
            rt->act_head = rt->act_tail = rt->act_count = 0;
            rt->data_head = rt->data_tail = rt->data_count = 0;
        }
        if (g_st.ch6_active) {
            g_st.ch6_active = 0;
            notify_bt_off = 1;
        }
    } else {
        if (mac_override) {
            memcpy(g_st.self_mac, mac_override, 6);
        }
        g_st.enabled = 1;
        g_st.sync_enabled = 1;
        g_cancel_req = 0;
        if (g_st.current_freq_mhz == 0u) {
            g_st.current_freq_mhz = g_chanseq_n && g_chanseq[0] ? (uint32_t)g_chanseq[0] : YUDI_AWDL_SOCIAL_CH149;
        }
    }
    st_snap = g_st;
    ev_snap = g_ev;
    awdl_unlock();

    if (ev_snap.state_changed) {
        ev_snap.state_changed(&st_snap);
    }
    if (notify_bt_off && ev_snap.bt_coex_changed) {
        ev_snap.bt_coex_changed(0);
    }
    return 0;
}

int nw_wifi_awdl_set_chanseq(const uint16_t *freqs_mhz, size_t count)
{
    if (count > 16u || (count && !freqs_mhz)) {
        return -EINVAL;
    }
    awdl_lock();
    g_chanseq_n = count;
    g_chanseq_idx = 0;
    memset(g_chanseq, 0, sizeof g_chanseq);
    memset(g_st.chanseq, 0, sizeof g_st.chanseq);
    for (size_t i = 0; i < count; i++) {
        g_chanseq[i] = freqs_mhz[i];
        g_st.chanseq[i] = freq_to_chan(freqs_mhz[i]);
    }
    awdl_unlock();
    return 0;
}

void nw_wifi_awdl_status_get(struct nw_wifi_awdl_status *out)
{
    if (!out) {
        return;
    }
    awdl_lock();
    *out = g_st;
    awdl_unlock();
}

void nw_wifi_awdl_sleep_quiesce(void)
{
    (void)nw_wifi_awdl_configure(0, 0, 0);
}

int nw_wifi_awdl_set_service_tlvs(const uint8_t *tlvs, size_t len)
{
    if (len > 512u || (len && !tlvs)) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = yudi_awdl_rt_ensure();
    if (!rt) {
        return -ENOMEM;
    }
    awdl_lock();
    rt->tlv_len = len;
    if (len) {
        memcpy(rt->tlvs, tlvs, len);
    }
    awdl_unlock();
    return 0;
}

int nw_wifi_awdl_tx_action(const uint8_t *dst_mac, uint32_t freq_mhz, const uint8_t *action_body, size_t len)
{
    if (!dst_mac || !action_body || len == 0u || len > 512u) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);
    awdl_lock();
    if (!g_st.enabled || !rt) {
        awdl_unlock();
        return -ENETDOWN;
    }
    if (rt->act_count >= YUDI_AWDL_ACT_QUEUE_CAP) {
        awdl_unlock();
        return -ENOBUFS;
    }
    struct yudi_awdl_act_slot *slot = &rt->act_q[rt->act_tail];
    memcpy(slot->dst_mac, dst_mac, 6);
    slot->freq_mhz = freq_mhz;
    slot->len = (uint16_t)len;
    memcpy(slot->body, action_body, len);
    rt->act_tail = (rt->act_tail + 1u) % YUDI_AWDL_ACT_QUEUE_CAP;
    rt->act_count++;
    awdl_unlock();
    return 0;
}

int nw_wifi_awdl_tx(const uint8_t *eth, size_t len)
{
    if (!eth || len < 14u || len > 1514u) {
        return -EINVAL;
    }
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);
    awdl_lock();
    if (!g_st.enabled || !rt) {
        awdl_unlock();
        return -ENETDOWN;
    }
    if (rt->data_count >= YUDI_AWDL_TX_INFLIGHT) {
        awdl_unlock();
        return -ENOBUFS;
    }
    struct yudi_awdl_data_slot *slot = &rt->data_q[rt->data_tail];
    slot->len = (uint16_t)len;
    memcpy(slot->eth, eth, len);
    rt->data_tail = (rt->data_tail + 1u) % YUDI_AWDL_TX_INFLIGHT;
    rt->data_count++;
    awdl_unlock();
    return 0;
}

void yudi_awdl_roc_ready(void)
{
    awdl_lock();
    if (g_roc_active) {
        g_roc_ready = 1;
    }
    awdl_unlock();
}

void yudi_awdl_roc_expired(void)
{
    void (*bt_cb)(int) = 0;
    int notify_bt_off = 0;
    const uint64_t now_ms = awdl_now_ms();

    awdl_lock();
    g_roc_ready = 0;
    g_roc_active = 0;
    g_have_roc_end = 1;
    g_last_roc_end_ms = now_ms;
    if (g_st.ch6_active) {
        g_st.ch6_active = 0;
        notify_bt_off = 1;
        bt_cb = g_ev.bt_coex_changed;
    }
    awdl_unlock();

    if (notify_bt_off && bt_cb) {
        bt_cb(0);
    }
}

int yudi_awdl_tx_pending(void)
{
    int pending = 0;
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);
    awdl_lock();
    if (g_cancel_req) {
        pending = 1;
    } else if (g_st.enabled && g_roc_ready && rt && (rt->act_count > 0u || rt->data_count > 0u)) {
        pending = 1;
    }
    awdl_unlock();
    return pending;
}

void yudi_awdl_step(void)
{
    const uint64_t now_ms = awdl_now_ms();
    const int coex_busy = nw_sta_coex_busy();
    struct nw_wifi_status sta_st;
    memset(&sta_st, 0, sizeof sta_st);
    nw_wifi_status_get(&sta_st);
    const int sta_up = (sta_st.state == NW_STA_UP);
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);

    int do_cancel = 0;
    int notify_bt = 0;
    int bt_val = 0;
    void (*bt_cb)(int) = 0;
    int enabled = 0;
    int roc_active = 0;
    int roc_ready = 0;
    uint8_t self_mac[6];

    awdl_lock();
    if (g_cancel_req || (g_roc_active && (!g_st.enabled || coex_busy))) {
        g_cancel_req = 0;
        if (g_roc_active) {
            do_cancel = 1;
            g_roc_active = 0;
            g_roc_ready = 0;
            g_have_roc_end = 1;
            g_last_roc_end_ms = now_ms;
        }
        if (g_st.ch6_active) {
            g_st.ch6_active = 0;
            notify_bt = 1;
            bt_val = 0;
            bt_cb = g_ev.bt_coex_changed;
        }
    } else if (g_roc_active && now_ms >= g_roc_start_ms && (now_ms - g_roc_start_ms) >= YUDI_AWDL_ROC_WATCHDOG_MS) {
        g_roc_active = 0;
        g_roc_ready = 0;
        g_have_roc_end = 1;
        g_last_roc_end_ms = now_ms;
        if (g_st.ch6_active) {
            g_st.ch6_active = 0;
            notify_bt = 1;
            bt_val = 0;
            bt_cb = g_ev.bt_coex_changed;
        }
    }
    enabled = g_st.enabled;
    roc_active = g_roc_active;
    roc_ready = g_roc_ready;
    memcpy(self_mac, g_st.self_mac, 6);
    awdl_unlock();

    if (do_cancel) {
        cancel_roc_worker();
    }
    if (notify_bt && bt_cb) {
        bt_cb(bt_val);
    }
    if (!enabled || coex_busy || !rt) {
        return;
    }

    if (roc_active && roc_ready) {
        for (unsigned n = 0; n < YUDI_AWDL_ACT_QUEUE_CAP; n++) {
            uint8_t dst[6];
            uint16_t alen = 0;
            awdl_lock();
            if (rt->act_count > 0u) {
                struct yudi_awdl_act_slot *s = &rt->act_q[rt->act_head];
                memcpy(dst, s->dst_mac, 6);
                alen = s->len;
                if (alen <= 512u) {
                    memcpy(rt->tx_frame + 24, s->body, alen);
                } else {
                    alen = 0;
                }
                rt->act_head = (rt->act_head + 1u) % YUDI_AWDL_ACT_QUEUE_CAP;
                rt->act_count--;
            }
            awdl_unlock();
            if (alen == 0u) {
                break;
            }
            memset(rt->tx_frame, 0, 24);
            rt->tx_frame[0] = 0xd0;
            memcpy(rt->tx_frame + 4, dst, 6);
            memcpy(rt->tx_frame + 10, self_mac, 6);
            memcpy(rt->tx_frame + 16, yudi_awdl_bssid, 6);
            if (tx_dot11_worker(rt->tx_frame, 24u + alen) == 0) {
                awdl_lock();
                g_st.tx_mif++;
                awdl_unlock();
            }
        }
        for (unsigned n = 0; n < YUDI_AWDL_TX_INFLIGHT; n++) {
            uint16_t dlen = 0;
            uint8_t dst[6];
            uint8_t et0 = 0, et1 = 0;
            awdl_lock();
            if (rt->data_count > 0u) {
                struct yudi_awdl_data_slot *s = &rt->data_q[rt->data_head];
                dlen = s->len;
                if (dlen >= 14u && dlen <= 1514u) {
                    memcpy(dst, s->eth, 6);
                    et0 = s->eth[12];
                    et1 = s->eth[13];
                    memcpy(rt->tx_frame + 32, s->eth + 14, dlen - 14u);
                } else {
                    dlen = 0;
                }
                rt->data_head = (rt->data_head + 1u) % YUDI_AWDL_TX_INFLIGHT;
                rt->data_count--;
            }
            awdl_unlock();
            if (dlen < 14u) {
                break;
            }
            memset(rt->tx_frame, 0, 24);
            rt->tx_frame[0] = 0x08;
            memcpy(rt->tx_frame + 4, dst, 6);
            memcpy(rt->tx_frame + 10, self_mac, 6);
            memcpy(rt->tx_frame + 16, yudi_awdl_bssid, 6);
            rt->tx_frame[24] = 0xaa;
            rt->tx_frame[25] = 0xaa;
            rt->tx_frame[26] = 0x03;
            rt->tx_frame[27] = 0x00;
            rt->tx_frame[28] = 0x00;
            rt->tx_frame[29] = 0x00;
            rt->tx_frame[30] = et0;
            rt->tx_frame[31] = et1;
            if (tx_dot11_worker(rt->tx_frame, 32u + (dlen - 14u)) == 0) {
                awdl_lock();
                g_st.tx_data++;
                awdl_unlock();
            }
        }
        return;
    }

    if (!roc_active) {
        uint32_t next_freq = 0;
        int can_start = 0;
        int from_act_freq = 0;
        awdl_lock();
        const int tx_queued = (rt->act_count > 0u || rt->data_count > 0u);
        const uint64_t min_gap = (sta_up && !tx_queued) ? YUDI_AWDL_GAP_ASSOC_IDLE_MS : YUDI_AWDL_GAP_ACTIVE_MS;
        if (!g_have_roc_end || (now_ms >= g_last_roc_end_ms && (now_ms - g_last_roc_end_ms) >= min_gap)) {
            can_start = 1;
            if (rt->act_count > 0u && rt->act_q[rt->act_head].freq_mhz != 0u) {
                next_freq = rt->act_q[rt->act_head].freq_mhz;
                from_act_freq = 1;
            } else {
                next_freq = next_chanseq_freq_locked();
            }
        }
        awdl_unlock();

        if (can_start && next_freq != 0u) {
            int rc = start_roc_worker(next_freq);
            if (rc != 0 && from_act_freq) {
                awdl_lock();
                next_freq = next_chanseq_freq_locked();
                awdl_unlock();
                rc = start_roc_worker(next_freq);
            }
            notify_bt = 0;
            bt_cb = 0;
            awdl_lock();
            if (rc == 0) {
                g_roc_active = 1;
                g_roc_ready = 0;
                g_roc_freq = next_freq;
                g_roc_start_ms = now_ms;
                g_st.current_freq_mhz = next_freq;
                const uint8_t next_ch6 = (next_freq == YUDI_AWDL_SOCIAL_CH6) ? 1u : 0u;
                if (next_ch6 != g_st.ch6_active) {
                    g_st.ch6_active = next_ch6;
                    notify_bt = 1;
                    bt_val = next_ch6;
                    bt_cb = g_ev.bt_coex_changed;
                }
            } else {
                g_have_roc_end = 1;
                g_last_roc_end_ms = now_ms;
            }
            awdl_unlock();
            if (notify_bt && bt_cb) {
                bt_cb(bt_val);
            }
        }
    }
}

int yudi_awdl_rx_frame(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz)
{
    struct yudi_awdl_runtime *rt = __atomic_load_n(&g_rt, __ATOMIC_ACQUIRE);
    int enabled = 0;
    uint32_t cur_freq = 0;
    struct nw_wifi_awdl_events ev_snap;

    awdl_lock();
    enabled = g_st.enabled;
    cur_freq = g_st.current_freq_mhz;
    ev_snap = g_ev;
    awdl_unlock();

    if (!enabled || !rt || !dot11 || len < 24u) {
        return 0;
    }
    if (yudi_awdl_is_action(dot11, len)) {
        struct nw_wifi_awdl_action_meta meta;
        memset(&meta, 0, sizeof meta);
        memcpy(meta.dst_mac, dot11 + 4, 6);
        memcpy(meta.src_mac, dot11 + 10, 6);
        memcpy(meta.bssid, dot11 + 16, 6);
        meta.rssi_dbm = rssi;
        meta.freq_mhz = freq_mhz ? freq_mhz : cur_freq;
        meta.rx_ts_us = awdl_now_ms() * 1000ULL;
        awdl_lock();
        g_st.rx_mif++;
        awdl_unlock();
        if (ev_snap.action_rx) {
            ev_snap.action_rx(&meta, dot11 + 24, len - 24u);
        }
        return 1;
    }
    const uint16_t fc = (uint16_t)(dot11[0] | ((uint16_t)dot11[1] << 8));
    if ((fc & 0x000cu) == 0x0008u && memcmp(dot11 + 16, yudi_awdl_bssid, 6) == 0) {
        const size_t eth_len = yudi_awdl_data_to_eth(dot11, len, rt->rx_eth, sizeof rt->rx_eth);
        if (eth_len == 0u) {
            awdl_lock();
            g_st.rx_dropped++;
            awdl_unlock();
            return 1;
        }
        awdl_lock();
        g_st.rx_data++;
        awdl_unlock();
        if (ev_snap.rx) {
            ev_snap.rx(rt->rx_eth, eth_len);
        }
        return 1;
    }
    return 0;
}

uint32_t nw_wifi_awdl_next_wait_us(uint32_t default_us)
{
    return default_us;
}

int nw_wifi_awdl_diag_text(char *out, size_t cap)
{
    if (!out || cap == 0u) {
        return -EINVAL;
    }
    snprintf(out, cap, "en=%u (mock)", (unsigned)g_st.enabled);
    return 0;
}

int nw_wifi_awdl_rxcfg(int set, int val)
{
    if (set) {
        __atomic_store_n(&g_mock_rxcfg, val, __ATOMIC_RELEASE);
    }
    return __atomic_load_n(&g_mock_rxcfg, __ATOMIC_ACQUIRE);
}

int nw_awdl_diag_rxcfg(void)
{
    int enabled;
    awdl_lock();
    enabled = g_st.enabled ? 1 : 0;
    awdl_unlock();
    return enabled;
}

void nw_wifi_country_get(char cc[3])
{
    if (!cc) {
        return;
    }
    cc[0] = 'X';
    cc[1] = 'X';
    cc[2] = '\0';
}

#endif /* CONFIG_ATH11K_PCI || YUDI_AWDL_FULL_PROTO */

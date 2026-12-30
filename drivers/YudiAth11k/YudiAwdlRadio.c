/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* WCN6855 / QCA6490 software AWDL radio ABI for yudi.
 *
 * Uses only public Linux ath11k mac80211 ops already compiled into
 * YudiAth11k: remain_on_channel, cancel_remain_on_channel, and .tx.
 * All mac80211/ath11k ops execute strictly on wifiWorker inside
 * yudi_awdl_step() to preserve lx_pump() single-thread serialization.
 * Runtime TX/action/RX buffers are heap-allocated on first enable=1 to keep
 * static .bss/.data well below 2048 bytes (protecting 16K XNU __DATA). */
#include "lx_pci.h"
#include "lx_plat.h"
#include "nw_abi.h"
#include "nw_mac80211.h"
#include <net/mac80211.h>
#include <linux/ieee80211.h>
#include "YudiAwdlAbi.h"
#include "YudiAwdlFrame.h"
#include <errno.h>
#include <string.h>

struct ieee80211_vif *nw_wifi_sta_vif(void);
int nw_sta_coex_busy(void);
void yudi_awdl_roc_ready(void);
void yudi_awdl_roc_expired(void);
void yudi_awdl_step(void);
int yudi_awdl_tx_pending(void);
int yudi_awdl_rx_frame(const uint8_t *dot11, size_t len, int8_t rssi, uint32_t freq_mhz);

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

    /* 1. Cancel any active ROC on disable, explicit cancel request, or en0 scan/assoc coexistence. */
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
        /* Watchdog recovery if firmware never delivered roc_expired. */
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

    /* 2. Drain queued action & data frames while ROC is ready on wifiWorker. */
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
            rt->tx_frame[0] = 0xd0; /* management action */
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

    /* 3. Start next ROC after enforcing en0 home-channel coexistence gap. */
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
                /* Fall back to social chanseq if an action frame asked for an unavailable channel. */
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

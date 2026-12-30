/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Weak-charger reserve & critical battery protection policy for SM8475 (yudi).
 *
 * Adapted from fangjiejiee/xiaomi-pad-6pro-2-macos `BatteryReserve.h`
 * (origin: yzddmr6/onepluspad-2pro-macos `PowerValues.h`).
 *
 * Ensures:
 *   1. `IsCharging` is true ONLY when externally connected, firmware reports charging,
 *      not full, AND net battery current > 0 mA (eliminates false "charging" on weak 5V USB ports).
 *   2. After 30 s (`YUDI_BATTERY_SETTLE_MS`) of net drain on a weak external source, if SoC <= 10%,
 *      `ExternalConnected` drops to false so macOS powerd displays the low-battery warning.
 *   3. At SoC <= 2% with cell voltage > 0 and < 3800 mV (off-AC or settled weak-source drain),
 *      `critical` asserts so ShengBattery notifies `IOPMrootDomain` (`kIOPMPowerEmergency`).
 */
#ifndef YUDI_BATTERY_RESERVE_H
#define YUDI_BATTERY_RESERVE_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    YUDI_BATTERY_WARN_PERCENT     = 10,
    YUDI_BATTERY_CRITICAL_PERCENT = 2,
    YUDI_BATTERY_CRITICAL_MV      = 3800,   /* healthy cell above 3.80 V is not empty */
    YUDI_BATTERY_SETTLE_MS        = 30000,  /* longer than USB-C PD / MiPPS negotiation */
    YUDI_BATTERY_UNKNOWN_MIN      = 0xffff,
};

typedef struct {
    bool online;
    bool charging;      /* firmware's raw status == CHARGING */
    bool full;
    int  percent;
    int  millivolts;
    int  milliamperes;  /* positive = charging into pack, negative = discharging */
    int  to_empty_min;  /* < 0 unknown */
    int  to_full_min;   /* < 0 unknown */
} yudi_battery_state_t;

typedef struct {
    bool     draining;
    bool     drawn;
    uint64_t since_ms;
} yudi_battery_reserve_t;

/* Clear weak-source drain settle latch on sleep wake or ADSP/PMIC channel reset (erhai 1675322),
 * so a negotiating charger on the first sample after wake/reset gets a fresh 30 s window. */
static inline void yudi_battery_reserve_reset(yudi_battery_reserve_t *r) {
    if (!r) return;
    r->draining = false;
    r->drawn = false;
    r->since_ms = 0;
}

typedef struct {
    bool external;
    bool charging;
    bool warn;
    bool critical;
    int  remaining_min;
} yudi_battery_view_t;

static inline yudi_battery_view_t yudi_battery_reserve_next(
    yudi_battery_reserve_t *r,
    const yudi_battery_state_t *b,
    uint64_t now_ms
) {
    yudi_battery_view_t v = {false, false, false, false, YUDI_BATTERY_UNKNOWN_MIN};
    if (!r || !b) return v;
    v.charging = b->online && b->charging && !b->full && b->milliamperes > 0;
    const bool draining = b->online && !v.charging && b->milliamperes < 0;
    if (draining && !r->draining) r->since_ms = now_ms;
    r->draining = draining;
    const bool settled = draining && (now_ms >= r->since_ms) && ((now_ms - r->since_ms) >= YUDI_BATTERY_SETTLE_MS);
    if (!b->online || v.charging) r->drawn = false;
    else if (settled && b->percent <= YUDI_BATTERY_WARN_PERCENT) r->drawn = true;
    v.external = b->online && !r->drawn;
    v.warn = !v.external && b->percent <= YUDI_BATTERY_WARN_PERCENT;
    const bool empty = b->percent <= YUDI_BATTERY_CRITICAL_PERCENT && b->millivolts > 0 && b->millivolts < YUDI_BATTERY_CRITICAL_MV;
    v.critical = empty && (!b->online || settled);
    const int minutes = v.charging ? b->to_full_min : (v.external ? -1 : b->to_empty_min);
    v.remaining_min = (minutes >= 0) ? minutes : YUDI_BATTERY_UNKNOWN_MIN;
    return v;
}

#ifdef __cplusplus
}
#endif
#endif /* YUDI_BATTERY_RESERVE_H */

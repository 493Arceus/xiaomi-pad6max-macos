/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* SM8475 (Xiaomi Pad 6 Max 14 / yudi) active 85 C die thermal ceiling & macOS Low Power Mode
 * frequency caps, shared by ThermalProbe.cpp, CpuFreqProbe.cpp, GpuPowerProbe.cpp, and host tests.
 *
 * Adapted from fangjiejiee/xiaomi-pad-6pro-2-macos (SM8475 liuqin) `package/HeatLimit.h`.
 * Pure freestanding C11/C++17 header: integer-only, zero allocations.
 */
#ifndef YUDI_HEAT_LIMIT_H
#define YUDI_HEAT_LIMIT_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
    YUDI_HEAT_PERIOD_MS  = 250u,
    YUDI_HEAT_CPU_MC     = 85000,   /* 85.0 C sustained hold ceiling for passive-cooled tablet */
    YUDI_HEAT_GPU_MC     = 85000,   /* 85.0 C GPU hold ceiling */
    YUDI_HEAT_FAR_MC     = 5000,    /* >= hold + 5 C -> drop 3 steps (150 pm) per tick */
    YUDI_HEAT_REST_MC    = 3000,    /* < hold - 3 C -> eligible to step back up */
    YUDI_HEAT_ALARM_MC   = 105000,  /* >= 105 C -> emergency floor immediately */
    YUDI_HEAT_FULL       = 1000u,   /* per-mille (100.0%) */
    YUDI_HEAT_LEAST      = 400u,    /* 40.0% floor for sustained throttling */
    YUDI_HEAT_STEP       = 50u,     /* 5.0% step per 250 ms tick */
    YUDI_HEAT_REST_LOOKS = 4u,      /* 4 consecutive cool ticks (1.0 s) before stepping up */
};

typedef struct {
    uint32_t pm;
    uint32_t cool;
} yudi_heat_limit_t;

/* Update per-mille ceiling for one thermal domain. mc == INT32_MIN means sensor unavailable (not cool). */
static inline void yudi_heat_limit_next(yudi_heat_limit_t *s, int32_t hold_mc, int32_t mc) {
    if (mc != INT32_MIN && mc < hold_mc - YUDI_HEAT_REST_MC) {
        if (s->pm == YUDI_HEAT_FULL || ++s->cool < YUDI_HEAT_REST_LOOKS) return;
        s->pm += YUDI_HEAT_STEP;
        if (s->pm < YUDI_HEAT_LEAST) s->pm = YUDI_HEAT_LEAST;
        if (s->pm > YUDI_HEAT_FULL) s->pm = YUDI_HEAT_FULL;
    } else if (mc >= YUDI_HEAT_ALARM_MC) {
        s->pm = 0u;
    } else if (mc >= hold_mc && s->pm > YUDI_HEAT_LEAST) {
        const uint32_t step = (mc >= hold_mc + YUDI_HEAT_FAR_MC) ? (3u * YUDI_HEAT_STEP) : YUDI_HEAT_STEP;
        s->pm = (s->pm > step) ? (s->pm - step) : 0u;
        if (s->pm < YUDI_HEAT_LEAST) s->pm = YUDI_HEAT_LEAST;
    }
    s->cool = 0u;
}

/* Return highest index in [low..top] of an ascending frequency table whose value <= freq[top] * pm / 1000. */
static inline unsigned yudi_heat_limit_top(const uint32_t *freq, unsigned low, unsigned top, uint32_t pm) {
    const uint64_t most = (uint64_t)freq[top] * (uint64_t)pm;
    while (top > low && (uint64_t)freq[top] * (uint64_t)YUDI_HEAT_FULL > most) --top;
    return top;
}

/* Effective temperature for part i (0=d0 E-cluster, 1=d1 M-cluster, 2=d2 X2-Prime, 3=GPU).
 * SM8475 clusters d1 (CPU 4-6) and d2 (CPU 7) share silicon proximity & VDD_APC1 rail, so they share max(mc[1], mc[2]). */
static inline int32_t yudi_heat_limit_by(unsigned i, const int32_t mc[4]) {
    if (i != 1u && i != 2u) return mc[i];
    return (mc[1] > mc[2]) ? mc[1] : mc[2];
}

/* macOS Low Power Mode caps (per-mille): keep efficient A510 E-cluster at 100%, cap M=65%, X2=60%, GPU=45%. */
static inline uint32_t yudi_heat_limit_saver(unsigned part) {
    return (part == 0u) ? YUDI_HEAT_FULL : (part == 1u) ? 650u : (part == 2u) ? 600u : 450u;
}

#ifdef __cplusplus
}
#endif
#endif /* YUDI_HEAT_LIMIT_H */

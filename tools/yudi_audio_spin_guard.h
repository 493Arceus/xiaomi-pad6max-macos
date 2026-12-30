/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Pure-C11 state machine guarding `audiomxd` against the macOS UID 0
 * lock-screen 0ms-backoff spin bug (adapted from OPPO-Pad-Mini OPDAudioSpinGuard.h).
 *
 * Defense-in-depth invariants:
 *   1. Zero polling overhead when unlocked and not paused (`yudi_asg_should_poll == 0`).
 *   2. Engages ONLY while console user is UID 0 (`loginwindow` / empty / NULL).
 *   3. Sends SIGSTOP only after `audiomxd` sustains >= 30.0% CPU (300 permille)
 *      across >= 2 consecutive valid intervals (>= 250 ms, <= 30 s).
 *   4. Breath window: paused `audiomxd` is resumed for 50 ms every second so XPC
 *      queries answer promptly; once CPU drops below threshold during a breath,
 *      it is left running permanently.
 *   5. Fail-safe SIGCONT guarantees:
 *        - Startup self-heal if `audiomxd` is found in SSTOP
 *        - Immediate resume on console user transition to Aqua user (UID != 0)
 *        - Immediate resume before system sleep (`IOPMSleepSystem`)
 *        - Unconditional resume on daemon shutdown (SIGTERM / SIGINT)
 *        - Strict PID identity verification (`comm == "audiomxd"` AND exec basename)
 */
#ifndef YUDI_AUDIO_SPIN_GUARD_H
#define YUDI_AUDIO_SPIN_GUARD_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    uint32_t spin_threshold_permille;     /* default 300 (>= 30.0% of 1 core) */
    uint32_t consecutive_samples_to_stop; /* default 2 */
    uint64_t min_sample_interval_ns;      /* default 250 ms */
    uint64_t max_sample_interval_ns;      /* default 30 s */
    uint32_t breath_ms;                   /* default 50 ms */
    uint64_t external_resume_slack_ns;    /* default 20 ms */
} yudi_asg_config_t;

typedef enum {
    YUDI_ASG_NONE = 0,
    YUDI_ASG_STOP_TARGET = 1,
    YUDI_ASG_RESUME_TARGET = 2,
} yudi_asg_action_t;

typedef struct {
    uint64_t now_ns;
    bool     console_is_uid0;
    int32_t  target_pid;
    uint64_t target_cpu_time_ns;
    bool     target_cpu_time_valid;
    bool     target_is_stopped;
} yudi_asg_sample_t;

typedef struct {
    yudi_asg_action_t action;
    int32_t           action_pid;
    uint32_t          cpu_permille;
    uint32_t          consecutive_high;
    bool              paused_by_guard;
} yudi_asg_decision_t;

typedef struct {
    yudi_asg_config_t cfg;
    int32_t           tracked_pid;
    uint64_t          last_sample_ns;
    uint64_t          last_cpu_time_ns;
    bool              has_baseline;
    uint32_t          consecutive_high;
    uint32_t          last_cpu_permille;
    bool              paused_by_guard;
    int32_t           paused_pid;
} yudi_asg_state_t;

static inline yudi_asg_config_t yudi_asg_default_config(void) {
    yudi_asg_config_t c;
    c.spin_threshold_permille = 300u;
    c.consecutive_samples_to_stop = 2u;
    c.min_sample_interval_ns = 250000000ULL;
    c.max_sample_interval_ns = 30000000000ULL;
    c.breath_ms = 50u;
    c.external_resume_slack_ns = 20000000ULL;
    return c;
}

static inline void yudi_asg_reset_sampling(yudi_asg_state_t *st) {
    st->tracked_pid = -1;
    st->last_sample_ns = 0;
    st->last_cpu_time_ns = 0;
    st->has_baseline = false;
    st->consecutive_high = 0;
    st->last_cpu_permille = 0;
}

static inline void yudi_asg_set_baseline(yudi_asg_state_t *st, int32_t pid,
                                         uint64_t now_ns, uint64_t cpu_ns) {
    st->tracked_pid = pid;
    st->last_sample_ns = now_ns;
    st->last_cpu_time_ns = cpu_ns;
    st->has_baseline = true;
    st->consecutive_high = 0;
    st->last_cpu_permille = 0;
}

static inline void yudi_asg_init(yudi_asg_state_t *st, const yudi_asg_config_t *cfg) {
    memset(st, 0, sizeof(*st));
    st->cfg = cfg ? *cfg : yudi_asg_default_config();
    if (st->cfg.consecutive_samples_to_stop == 0u) {
        st->cfg.consecutive_samples_to_stop = 1u;
    }
    st->tracked_pid = -1;
    st->paused_pid = -1;
}

static inline bool yudi_asg_is_console_loginwindow(bool has_user, uint32_t uid, const char *user) {
    if (!has_user || !user || user[0] == '\0') return true;
    if (strcmp(user, "loginwindow") == 0) return true;
    return uid == 0u;
}

static inline bool yudi_asg_is_expected_audiomxd(const char *comm, const char *exec_path) {
    if (!comm || strcmp(comm, "audiomxd") != 0) return false;
    if (!exec_path || exec_path[0] == '\0') return false;
    const char *slash = strrchr(exec_path, '/');
    const char *base = slash ? (slash + 1) : exec_path;
    return strcmp(base, "audiomxd") == 0;
}

static inline uint64_t yudi_asg_mach_ticks_to_ns(uint64_t ticks, uint32_t numer, uint32_t denom) {
    if (ticks == 0 || numer == 0 || denom == 0) return 0;
    unsigned __int128 prod = (unsigned __int128)ticks * (unsigned __int128)numer;
    unsigned __int128 ns = prod / (unsigned __int128)denom;
    if (ns > (unsigned __int128)UINT64_MAX) return UINT64_MAX;
    return (uint64_t)ns;
}

static inline bool yudi_asg_should_poll(const yudi_asg_state_t *st, bool console_is_uid0) {
    return console_is_uid0 || st->paused_by_guard;
}

static inline yudi_asg_decision_t yudi_asg_empty_decision(void) {
    yudi_asg_decision_t d;
    memset(&d, 0, sizeof(d));
    d.action_pid = -1;
    return d;
}

static inline yudi_asg_decision_t yudi_asg_on_startup(yudi_asg_state_t *st,
                                                      int32_t live_pid,
                                                      bool live_stopped) {
    yudi_asg_reset_sampling(st);
    st->paused_by_guard = false;
    st->paused_pid = -1;
    yudi_asg_decision_t d = yudi_asg_empty_decision();
    if (live_pid > 0 && live_stopped) {
        d.action = YUDI_ASG_RESUME_TARGET;
        d.action_pid = live_pid;
    }
    return d;
}

static inline yudi_asg_decision_t yudi_asg_release(yudi_asg_state_t *st,
                                                   int32_t live_pid,
                                                   bool live_stopped) {
    yudi_asg_reset_sampling(st);
    yudi_asg_decision_t d = yudi_asg_empty_decision();
    const bool was_same = (st->paused_by_guard && live_pid > 0 && live_pid == st->paused_pid);
    st->paused_by_guard = false;
    st->paused_pid = -1;
    if (was_same || (live_pid > 0 && live_stopped)) {
        d.action = YUDI_ASG_RESUME_TARGET;
        d.action_pid = live_pid;
    }
    return d;
}

static inline yudi_asg_decision_t yudi_asg_on_console_changed(yudi_asg_state_t *st,
                                                              bool console_is_uid0,
                                                              int32_t live_pid,
                                                              bool live_stopped) {
    if (!console_is_uid0) {
        return yudi_asg_release(st, live_pid, live_stopped);
    }
    yudi_asg_decision_t d = yudi_asg_empty_decision();
    d.paused_by_guard = st->paused_by_guard;
    d.consecutive_high = st->consecutive_high;
    d.cpu_permille = st->last_cpu_permille;
    return d;
}

static inline yudi_asg_decision_t yudi_asg_on_shutdown(yudi_asg_state_t *st,
                                                       int32_t live_pid,
                                                       bool live_stopped) {
    return yudi_asg_release(st, live_pid, live_stopped);
}

static inline void yudi_asg_on_stop_failed(yudi_asg_state_t *st) {
    st->paused_by_guard = false;
    st->paused_pid = -1;
    yudi_asg_reset_sampling(st);
}

static inline yudi_asg_decision_t yudi_asg_on_breath_end(yudi_asg_state_t *st,
                                                         int32_t live_pid,
                                                         uint64_t start_ns,
                                                         uint64_t start_cpu_ns,
                                                         uint64_t now_ns,
                                                         uint64_t now_cpu_ns) {
    yudi_asg_decision_t d = yudi_asg_empty_decision();
    if (!st->paused_by_guard || live_pid <= 0 || live_pid != st->paused_pid) return d;
    const uint64_t dt_ns = now_ns > start_ns ? (now_ns - start_ns) : 1ULL;
    const uint64_t dcpu_ns = now_cpu_ns > start_cpu_ns ? (now_cpu_ns - start_cpu_ns) : 0ULL;
    const unsigned __int128 p128 = ((unsigned __int128)dcpu_ns * 1000u) / (unsigned __int128)dt_ns;
    d.cpu_permille = (p128 > UINT32_MAX) ? UINT32_MAX : (uint32_t)p128;
    yudi_asg_set_baseline(st, live_pid, now_ns, now_cpu_ns);
    st->last_cpu_permille = d.cpu_permille;
    if (d.cpu_permille < st->cfg.spin_threshold_permille) {
        st->paused_by_guard = false;
        st->paused_pid = -1;
        return d;
    }
    d.action = YUDI_ASG_STOP_TARGET;
    d.action_pid = live_pid;
    d.paused_by_guard = true;
    return d;
}

static inline yudi_asg_decision_t yudi_asg_evaluate_sample(yudi_asg_state_t *st,
                                                           const yudi_asg_sample_t *s) {
    yudi_asg_decision_t d = yudi_asg_empty_decision();

    if (!s->console_is_uid0) {
        return yudi_asg_release(st, s->target_pid, s->target_is_stopped);
    }
    if (s->target_pid <= 0) {
        yudi_asg_reset_sampling(st);
        st->paused_by_guard = false;
        st->paused_pid = -1;
        return d;
    }
    if (st->paused_by_guard) {
        if (s->target_pid != st->paused_pid) {
            st->paused_by_guard = false;
            st->paused_pid = -1;
            if (s->target_cpu_time_valid) {
                yudi_asg_set_baseline(st, s->target_pid, s->now_ns, s->target_cpu_time_ns);
            } else {
                yudi_asg_reset_sampling(st);
            }
            return d;
        }
        if (s->target_cpu_time_valid && st->has_baseline &&
            s->target_cpu_time_ns > st->last_cpu_time_ns + st->cfg.external_resume_slack_ns) {
            st->paused_by_guard = false;
            st->paused_pid = -1;
            yudi_asg_set_baseline(st, s->target_pid, s->now_ns, s->target_cpu_time_ns);
            return d;
        }
        d.paused_by_guard = true;
        d.cpu_permille = st->last_cpu_permille;
        return d;
    }

    if (!s->target_cpu_time_valid) return d;

    if (!st->has_baseline || s->target_pid != st->tracked_pid ||
        s->now_ns <= st->last_sample_ns || s->target_cpu_time_ns < st->last_cpu_time_ns) {
        yudi_asg_set_baseline(st, s->target_pid, s->now_ns, s->target_cpu_time_ns);
        return d;
    }

    const uint64_t dt_ns = s->now_ns - st->last_sample_ns;
    if (dt_ns < st->cfg.min_sample_interval_ns) {
        d.consecutive_high = st->consecutive_high;
        d.cpu_permille = st->last_cpu_permille;
        return d;
    }
    if (dt_ns > st->cfg.max_sample_interval_ns) {
        yudi_asg_set_baseline(st, s->target_pid, s->now_ns, s->target_cpu_time_ns);
        return d;
    }

    const uint64_t dcpu_ns = s->target_cpu_time_ns - st->last_cpu_time_ns;
    const unsigned __int128 p128 = ((unsigned __int128)dcpu_ns * 1000u) / (unsigned __int128)dt_ns;
    const uint32_t permille = (p128 > UINT32_MAX) ? UINT32_MAX : (uint32_t)p128;

    st->last_sample_ns = s->now_ns;
    st->last_cpu_time_ns = s->target_cpu_time_ns;
    st->last_cpu_permille = permille;

    if (permille >= st->cfg.spin_threshold_permille) {
        st->consecutive_high++;
        if (st->consecutive_high >= st->cfg.consecutive_samples_to_stop) {
            st->paused_by_guard = true;
            st->paused_pid = s->target_pid;
            st->consecutive_high = 0u;
            d.action = YUDI_ASG_STOP_TARGET;
            d.action_pid = s->target_pid;
            d.cpu_permille = permille;
            d.consecutive_high = 0u;
            d.paused_by_guard = true;
            return d;
        }
    } else {
        st->consecutive_high = 0u;
    }

    d.cpu_permille = permille;
    d.consecutive_high = st->consecutive_high;
    return d;
}

#endif /* YUDI_AUDIO_SPIN_GUARD_H */

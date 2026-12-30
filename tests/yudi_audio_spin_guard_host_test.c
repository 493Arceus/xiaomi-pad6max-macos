/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for tools/yudi_audio_spin_guard.h (#06 lock-screen audiomxd guard). */
#include <assert.h>
#include <stdio.h>
#include "../tools/yudi_audio_spin_guard.h"

int main(void) {
    /* 1. Console classification & PID verification */
    assert(yudi_asg_is_console_loginwindow(false, 501, "yudi") == true);
    assert(yudi_asg_is_console_loginwindow(true, 0, "loginwindow") == true);
    assert(yudi_asg_is_console_loginwindow(true, 0, "") == true);
    assert(yudi_asg_is_console_loginwindow(true, 501, "yudi") == false);

    assert(yudi_asg_is_expected_audiomxd("audiomxd", "/usr/sbin/audiomxd") == true);
    assert(yudi_asg_is_expected_audiomxd("audiomxd", "/tmp/fake") == false);
    assert(yudi_asg_is_expected_audiomxd("coreaudiod", "/usr/sbin/audiomxd") == false);
    assert(yudi_asg_is_expected_audiomxd("audiomxd", "") == false);

    /* 2. Overflow-safe mach tick conversion */
    assert(yudi_asg_mach_ticks_to_ns(24000000ULL, 125u, 3u) == 1000000000ULL);
    assert(yudi_asg_mach_ticks_to_ns(0ULL, 125u, 3u) == 0ULL);
    assert(yudi_asg_mach_ticks_to_ns(100ULL, 1u, 0u) == 0ULL);

    /* 3. Startup self-heal resumes stopped audiomxd */
    yudi_asg_state_t st;
    yudi_asg_init(&st, NULL);
    assert(yudi_asg_should_poll(&st, false) == false);
    assert(yudi_asg_should_poll(&st, true) == true);

    yudi_asg_decision_t d = yudi_asg_on_startup(&st, 222, true);
    assert(d.action == YUDI_ASG_RESUME_TARGET && d.action_pid == 222);

    /* 4. Two consecutive >=30% CPU intervals at UID 0 trigger SIGSTOP */
    const uint64_t sec = 1000000000ULL;
    yudi_asg_sample_t s = {
        .now_ns = 10 * sec,
        .console_is_uid0 = true,
        .target_pid = 222,
        .target_cpu_time_ns = 1 * sec,
        .target_cpu_time_valid = true,
        .target_is_stopped = false,
    };
    d = yudi_asg_evaluate_sample(&st, &s); /* baseline */
    assert(d.action == YUDI_ASG_NONE);

    s.now_ns = 11 * sec;
    s.target_cpu_time_ns = 1 * sec + 750000000ULL; /* 75% CPU */
    d = yudi_asg_evaluate_sample(&st, &s);
    assert(d.action == YUDI_ASG_NONE && d.consecutive_high == 1u && d.cpu_permille == 750u);

    s.now_ns = 12 * sec;
    s.target_cpu_time_ns = 1 * sec + 1500000000ULL; /* 75% CPU again -> STOP */
    d = yudi_asg_evaluate_sample(&st, &s);
    assert(d.action == YUDI_ASG_STOP_TARGET && d.action_pid == 222 && d.paused_by_guard == true);
    assert(st.paused_by_guard == true && st.paused_pid == 222);

    /* 5. Breath window: still spinning (>=30%) -> re-stop */
    d = yudi_asg_on_breath_end(&st, 222, 13 * sec, 2500000000ULL,
                               13 * sec + 50000000ULL, 2500000000ULL + 40000000ULL); /* 80% during 50ms breath */
    assert(d.action == YUDI_ASG_STOP_TARGET && d.paused_by_guard == true);

    /* 6. Breath window: calm (<30%) -> leave running permanently */
    d = yudi_asg_on_breath_end(&st, 222, 14 * sec, 2540000000ULL,
                               14 * sec + 50000000ULL, 2540000000ULL + 1000000ULL); /* 2% during 50ms breath */
    assert(d.action == YUDI_ASG_NONE && d.paused_by_guard == false && st.paused_by_guard == false);

    /* 7. Re-trigger stop, then unlock console -> immediate SIGCONT */
    s.now_ns = 15 * sec; s.target_cpu_time_ns = 2541000000ULL + 600000000ULL;
    assert(yudi_asg_evaluate_sample(&st, &s).action == YUDI_ASG_NONE);
    s.now_ns = 16 * sec; s.target_cpu_time_ns += 600000000ULL;
    assert(yudi_asg_evaluate_sample(&st, &s).action == YUDI_ASG_STOP_TARGET);

    d = yudi_asg_on_console_changed(&st, false, 222, true);
    assert(d.action == YUDI_ASG_RESUME_TARGET && d.action_pid == 222 && st.paused_by_guard == false);
    assert(yudi_asg_should_poll(&st, false) == false);

    /* 8. Shutdown unconditionally resumes paused audiomxd */
    s.now_ns = 17 * sec; s.target_cpu_time_ns = 5 * sec;
    yudi_asg_evaluate_sample(&st, &s);
    s.now_ns = 18 * sec; s.target_cpu_time_ns = 5 * sec + 500000000ULL;
    yudi_asg_evaluate_sample(&st, &s);
    s.now_ns = 19 * sec; s.target_cpu_time_ns = 6 * sec;
    assert(yudi_asg_evaluate_sample(&st, &s).action == YUDI_ASG_STOP_TARGET);
    d = yudi_asg_on_shutdown(&st, 222, true);
    assert(d.action == YUDI_ASG_RESUME_TARGET && d.action_pid == 222 && st.paused_by_guard == false);

    puts("PASS: yudi_audio_spin_guard_host_test (all 8 scenarios verified)");
    return 0;
}

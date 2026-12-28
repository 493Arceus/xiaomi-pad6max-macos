/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Zero-polling, 0%-CPU IOKit interest listener for Xiaomi Pad 6 Max 14 (yudi)
 * physical short-press Power button display sleep (Desktop + Lock Screen).
 *
 * ButtonProbe.cpp publishes "YudiPowerSleepSeq" on IOService::getPlatform()
 * (ArmDTPlatform / IOPlatformExpert) and calls messageClients(kIOMessageServicePropertyChange)
 * on every clean short physical Power press (< 2.0 s). This daemon blocks inside
 * CFRunLoopRun() (zero polling, zero wakeups/sec) and spawns `/usr/bin/pmset displaysleepnow`
 * (SkyLight _SLSDisplayManagerRequestDisplaysIdle) whenever the sequence advances.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/IOMessage.h>
#include <dispatch/dispatch.h>
#include <libproc.h>
#include <signal.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static uint32_t g_last_seq = 0;
static int g_have_seq = 0;

/* Verified across 3/3 macOS 27.3 shutdown_stall spindumps on yudi:
 * duetexpertd (same UID 501) deadlocks in -[ATXLocationManagerGPSCoreLocation
 * updateLocationWithTimeout:] waiting on already-exited locationd during logout/shutdown,
 * causing launchd to stall shutdown for 10-20s and invoke spindump. Keep duetexpertd 100%
 * intact during normal runtime (so Apps.app/Launchpad works normally), and reap it swiftly
 * ONLY once launchd delivers SIGTERM to begin session shutdown/reboot. */
static void fast_shutdown_reap_stalled_user_agents(void) {
    uid_t my_uid = getuid();
    pid_t my_pid = getpid();
    int bytes = proc_listallpids(NULL, 0);
    if (bytes <= 0) return;
    int cap = (bytes / (int)sizeof(pid_t)) + 64;
    if (cap > 4096) cap = 4096;
    pid_t pids[4096];
    int got_bytes = proc_listallpids(pids, cap * (int)sizeof(pid_t));
    if (got_bytes <= 0) return;
    int count = got_bytes / (int)sizeof(pid_t);
    for (int i = 0; i < count; i++) {
        pid_t pid = pids[i];
        if (pid <= 1 || pid == my_pid) continue;
        struct proc_bsdinfo info;
        if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, (int)sizeof(info)) != (int)sizeof(info))
            continue;
        if (info.pbi_uid != my_uid) continue;
        if (strcmp(info.pbi_comm, "duetexpertd") == 0) {
            (void)kill(pid, SIGKILL);
        }
    }
}

static int read_power_sleep_seq(io_service_t service, uint32_t *out) {
    CFTypeRef prop = IORegistryEntryCreateCFProperty(
        service, CFSTR("YudiPowerSleepSeq"), kCFAllocatorDefault, 0);
    if (!prop) return 0;
    int ok = 0;
    if (CFGetTypeID(prop) == CFNumberGetTypeID()) {
        int64_t val = 0;
        if (CFNumberGetValue((CFNumberRef)prop, kCFNumberSInt64Type, &val) && val >= 0) {
            *out = (uint32_t)val;
            ok = 1;
        }
    }
    CFRelease(prop);
    return ok;
}

static void trigger_display_sleep(void) {
    char *argv[] = {"/usr/bin/pmset", "displaysleepnow", NULL};
    pid_t pid = 0;
    if (posix_spawn(&pid, "/usr/bin/pmset", NULL, NULL, argv, environ) == 0 && pid > 0) {
        int status = 0;
        (void)waitpid(pid, &status, 0);
    }
}

/* Folded from legacy com.yudi.virtualkeyboard.plist (eliminates redundant "sh" Login Item):
 * if Accessibility Virtual Keyboard is enabled, ensure AssistiveControl is running at login. */
static void maybe_start_virtual_keyboard(void) {
    CFTypeRef pref = CFPreferencesCopyAppValue(
        CFSTR("virtualKeyboardOnOff"), CFSTR("com.apple.universalaccess"));
    if (!pref) return;
    int enabled = 0;
    if (CFGetTypeID(pref) == CFBooleanGetTypeID()) {
        enabled = CFBooleanGetValue((CFBooleanRef)pref) ? 1 : 0;
    } else if (CFGetTypeID(pref) == CFNumberGetTypeID()) {
        int val = 0;
        if (CFNumberGetValue((CFNumberRef)pref, kCFNumberIntType, &val)) {
            enabled = (val == 1);
        }
    }
    CFRelease(pref);
    if (!enabled) return;

    char target[64];
    snprintf(target, sizeof(target), "gui/%u/com.apple.AssistiveControl", (unsigned)getuid());
    char *kargv[] = {"/bin/launchctl", "kickstart", "-k", target, NULL};
    pid_t pid = 0;
    int ok = 0;
    if (posix_spawn(&pid, "/bin/launchctl", NULL, NULL, kargv, environ) == 0 && pid > 0) {
        int status = 0;
        if (waitpid(pid, &status, 0) > 0 && WIFEXITED(status) && WEXITSTATUS(status) == 0) {
            ok = 1;
        }
    }
    if (!ok) {
        char *oargv[] = {
            "/usr/bin/open", "-g", "-a",
            "/System/Library/Input Methods/Assistive Control.app", NULL
        };
        pid_t opid = 0;
        if (posix_spawn(&opid, "/usr/bin/open", NULL, NULL, oargv, environ) == 0 && opid > 0) {
            int status = 0;
            (void)waitpid(opid, &status, 0);
        }
    }
}

static void on_platform_interest(void *refcon, io_service_t service,
                                 natural_t message_type, void *message_arg) {
    (void)refcon;
    (void)message_arg;
    if (message_type != kIOMessageServicePropertyChange) return;
    uint32_t seq = 0;
    if (!read_power_sleep_seq(service, &seq)) return;
    if (!g_have_seq) {
        g_have_seq = 1;
        g_last_seq = seq;
        if (seq > 0) trigger_display_sleep();
        return;
    }
    if (seq != g_last_seq) {
        g_last_seq = seq;
        trigger_display_sleep();
    }
}

int main(void) {
    io_service_t service = IOServiceGetMatchingService(
        kIOMainPortDefault, IOServiceMatching("IOPlatformExpert"));
    if (!service) {
        fprintf(stderr, "yudi-powerbtn: IOPlatformExpert not found\n");
        return 1;
    }

    uint32_t initial = 0;
    if (read_power_sleep_seq(service, &initial)) {
        g_have_seq = 1;
        g_last_seq = initial;
    }

    IONotificationPortRef port = IONotificationPortCreate(kIOMainPortDefault);
    if (!port) {
        IOObjectRelease(service);
        return 1;
    }
    CFRunLoopSourceRef src = IONotificationPortGetRunLoopSource(port);
    CFRunLoopAddSource(CFRunLoopGetCurrent(), src, kCFRunLoopDefaultMode);

    io_object_t notif = IO_OBJECT_NULL;
    kern_return_t kr = IOServiceAddInterestNotification(
        port, service, kIOGeneralInterest, on_platform_interest, NULL, &notif);
    if (kr != KERN_SUCCESS) {
        fprintf(stderr, "yudi-powerbtn: IOServiceAddInterestNotification failed: 0x%x\n", kr);
        IONotificationPortDestroy(port);
        IOObjectRelease(service);
        return 1;
    }

    signal(SIGTERM, SIG_IGN);
    signal(SIGINT, SIG_IGN);
    dispatch_source_t term_src = dispatch_source_create(
        DISPATCH_SOURCE_TYPE_SIGNAL, SIGTERM, 0, dispatch_get_main_queue());
    if (term_src) {
        dispatch_source_set_event_handler(term_src, ^{
            fast_shutdown_reap_stalled_user_agents();
            _exit(0);
        });
        dispatch_resume(term_src);
    }
    dispatch_source_t int_src = dispatch_source_create(
        DISPATCH_SOURCE_TYPE_SIGNAL, SIGINT, 0, dispatch_get_main_queue());
    if (int_src) {
        dispatch_source_set_event_handler(int_src, ^{
            _exit(0);
        });
        dispatch_resume(int_src);
    }

    dispatch_after(
        dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2 * NSEC_PER_SEC)),
        dispatch_get_main_queue(),
        ^{
            maybe_start_virtual_keyboard();
        });

    CFRunLoopRun();

    if (notif) IOObjectRelease(notif);
    IONotificationPortDestroy(port);
    IOObjectRelease(service);
    return 0;
}

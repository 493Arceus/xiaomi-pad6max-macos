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
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static uint32_t g_last_seq = 0;
static int g_have_seq = 0;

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

    CFRunLoopRun();

    if (notif) IOObjectRelease(notif);
    IONotificationPortDestroy(port);
    IOObjectRelease(service);
    return 0;
}

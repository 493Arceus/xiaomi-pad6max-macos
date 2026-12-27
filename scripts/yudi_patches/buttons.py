"""Board-level (yudi / SM8475) physical Volume & Power button patches for ButtonProbe.cpp.

1. 16 KiB PAGE_SIZE-safe MMIO mapping in mapWindow(): kCnfg (0x0c42d000) is only 4 KiB aligned;
   mask down to PAGE_SIZE and add pageOff to w.va so APID ownership lookups are always exact.
2. SM8475 PDC v2.7 (0x20700) crash-proof pure-poll mode: do NOT unmask PDC pin 1 or attach
   level-triggered hard-IRQ SPI 481 (which caused TZ/non-owned APID XPU aborts & unmaskable
   PDC v2.7 IRQ storms on physical Volume Up/Down press -> watchdog reset to fastboot). Instead,
   keep PDC pin 1 masked and poll read-only observer kRtSts cleanly in buttonsThread (20 ms active,
   50 ms screen-on idle, 100 ms screen-off standby), and make sheng_buttons_sleep_check() strictly
   read-only on gPon (kRtSts).
3. Stage 138 unified Power button display toggle (desktop + lock screen + screen-off wake):
   - When the display is off (native_legacy_panel_off != 0 or backlight == 0), a physical Power press
     immediately calls IOPMrootDomain::requestUserActive(root, "sheng power key") and swallows
     kReportPower so macOS never re-sleeps the waking display.
   - When the display is on (BOTH unlocked desktop and Lock Screen, at any brightness), a clean short
     Power press-and-release (< 2.0 s, past the 800 ms wake guard) triggers IODisplayWrangler
     IORequestIdle = true (identical to pmset displaysleepnow). Holding >= 2.0 s passes kReportPower
     through to macOS so long-press shutdown still works.
"""

BTN_REPLS = [
    (
        '#include <kern/thread.h>\n'
        '#include <pexpert/pexpert.h>',
        '#include <kern/thread.h>\n'
        '#include <mach/vm_param.h>\n'
        '#include <pexpert/pexpert.h>',
    ),
    (
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '#include <IOKit/IOService.h>\n'
        '#include <IOKit/pwr_mgt/RootDomain.h>\n'
        '#endif',
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '#include <IOKit/IOService.h>\n'
        '#include <IOKit/pwr_mgt/IOPM.h>\n'
        '#include <IOKit/pwr_mgt/RootDomain.h>\n'
        'extern "C" {\n'
        'extern volatile uint32_t yudi_aks_screen_locked __attribute__((weak_import));\n'
        'extern volatile uint32_t native_legacy_panel_off __attribute__((weak_import));\n'
        'extern volatile int32_t native_backlight_stats[16] __attribute__((weak_import));\n'
        'extern volatile uint32_t sheng_system_sleeping __attribute__((weak_import));\n'
        'extern volatile int32_t sheng_sleep_stats[8] __attribute__((weak_import));\n'
        '}\n'
        '#endif',
    ),
    (
        'bool mapWindow(Window &w, uint64_t base, uint64_t size) {\n'
        '    IODeviceMemory *memory = IODeviceMemory::withRange(base, size);\n'
        '    w.map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;\n'
        '    if (memory) memory->release();\n'
        '    w.va = w.map ? reinterpret_cast<volatile uint32_t *>(w.map->getVirtualAddress()) : nullptr;\n'
        '    return w.va != nullptr;\n'
        '}',
        'bool mapWindow(Window &w, uint64_t base, uint64_t size) {\n'
        '    const uint64_t mask = static_cast<uint64_t>(PAGE_SIZE) - 1ull;\n'
        '    const uint64_t alignedBase = base & ~mask;\n'
        '    const uint64_t pageOff = base - alignedBase;\n'
        '    const uint64_t alignedSize = (size + pageOff + mask) & ~mask;\n'
        '    IODeviceMemory *memory = IODeviceMemory::withRange(alignedBase, alignedSize);\n'
        '    w.map = memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;\n'
        '    if (memory) memory->release();\n'
        '    const uintptr_t va = w.map ? static_cast<uintptr_t>(w.map->getVirtualAddress()) : 0u;\n'
        '    w.va = va ? reinterpret_cast<volatile uint32_t *>(va + pageOff) : nullptr;\n'
        '    return w.va != nullptr;\n'
        '}',
    ),
    (
        '    int rc = armPeripheral(gPon, kPowerBit | kResinBit);\n'
        '    if (!rc && gGpio >= 0) rc = armPeripheral(gGpio, kGpioBit);\n'
        '    if (rc) {fail(5, rc); return false;}   // stats[8]: (step << 2) | rc, the peripheral\'s first failing command\n'
        '    // PDC pin 1: level high, enabled.\n'
        '    const uint32_t pdcVersion = gPdc.va[kPdcVersion / 4];\n'
        '    native_buttons_stats[7] = (int32_t)pdcVersion;\n'
        '    if (pdcVersion >= 0x30200) {\n'
        '        gPdc.va[(kPdcCfg + 4 * kPdcPin) / 4] = (1u << 3) | 4u;\n'
        '    } else {\n'
        '        gPdc.va[(kPdcCfg + 4 * kPdcPin) / 4] = 4u;\n'
        '        gPdc.va[(kPdcEnableBank + 4 * (kPdcPin / 32)) / 4] |= 1u << (kPdcPin % 32);\n'
        '    }\n'
        '    __asm__ volatile("dsb sy" ::: "memory");\n'
        '    native_buttons_stats[0] = 2;\n'
        '    if (!armcpu_spi_attach) {fail(6, -78); return false;}\n'
        '    // The probe runs before the interrupt controller driver has started (int-228: kIOReturnNotReady at 4 s), so wait for it, up to a minute.\n'
        '    for (unsigned tries = 0;; ++tries) {\n'
        '        rc = armcpu_spi_attach(32 + kSpi, false, buttonsIrq, nullptr, nullptr, nullptr);\n'
        '        if (rc != kIOReturnNotReady || tries == 240) break;\n'
        '        IOSleep(250);\n'
        '    }\n'
        '    if (rc) {fail(6, rc); return false;}\n'
        '    native_buttons_stats[0] = 3;\n'
        '    return true;',
        '    // SM8475 (yudi): keep PDC pin 1 masked and drive Power/Vol+/Vol- via clean\n'
        '    // read-only observer polls (kRtSts). Attaching level-triggered SPI 481 on PDC v2.7\n'
        '    // (0x20700) triggered TZ XPU aborts / unmaskable hard-IRQ storms on physical volume press.\n'
        '    (void)&armPeripheral;\n'
        '    (void)&buttonsIrq;\n'
        '    (void)kSpi;\n'
        '    const uint32_t pdcVersion = gPdc.va[kPdcVersion / 4];\n'
        '    native_buttons_stats[7] = (int32_t)pdcVersion;\n'
        '    if (pdcVersion >= 0x30200) {\n'
        '        gPdc.va[(kPdcCfg + 4 * kPdcPin) / 4] = 4u;\n'
        '    } else {\n'
        '        gPdc.va[(kPdcEnableBank + 4 * (kPdcPin / 32)) / 4] &= ~(1u << (kPdcPin % 32));\n'
        '    }\n'
        '    __asm__ volatile("dsb sy" ::: "memory");\n'
        '    native_buttons_stats[0] = 3;\n'
        '    return true;',
    ),
    (
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '    // macOS loginwindow ignores a power button press shorter than its 350 ms debounce; hold a brief tap to 420 ms so a short press sleeps.\n'
        '    uint64_t powerHoldUntil = 0, powerHoldDelta = 0;\n'
        '    nanoseconds_to_absolutetime(420ull * NSEC_PER_MSEC, &powerHoldDelta);\n'
        '#endif',
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '    // macOS unified display-sleep/wake power toggle (< 2.0 s short press toggles IODisplayWrangler / requestUserActive;\n'
        '    // >= 2.0 s long press passes HID Consumer Power through to macOS).\n'
        '    uint64_t powerHoldUntil = 0, powerHoldDelta = 0, lockSleepMaxDelta = 0, wakeGuardDelta = 0;\n'
        '    uint64_t powerDownAbs = 0, lastWakeAbs = 0;\n'
        '    bool prevPhysicalPower = false, powerDownForSleep = false, powerWakeSwallow = false;\n'
        '    nanoseconds_to_absolutetime(420ull * NSEC_PER_MSEC, &powerHoldDelta);\n'
        '    nanoseconds_to_absolutetime(2000ull * NSEC_PER_MSEC, &lockSleepMaxDelta);\n'
        '    nanoseconds_to_absolutetime(800ull * NSEC_PER_MSEC, &wakeGuardDelta);\n'
        '#endif',
    ),
    (
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '        const bool physicalPower = (mask & kReportPower) != 0;\n'
        '        if (__atomic_exchange_n(&gWakeUserActive, 0, __ATOMIC_ACQ_REL)) {\n'
        '            if (IOPMrootDomain *root = IOService::getPMRootDomain()) root->requestUserActive(root, "sheng power key");\n'
        '        }\n'
        '#endif',
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '        const bool physicalPower = (mask & kReportPower) != 0;\n'
        '        if (__atomic_exchange_n(&gWakeUserActive, 0, __ATOMIC_ACQ_REL)) {\n'
        '            lastWakeAbs = mach_absolute_time();\n'
        '            powerDownForSleep = false;\n'
        '            powerWakeSwallow = false;\n'
        '            if (IOPMrootDomain *root = IOService::getPMRootDomain()) root->requestUserActive(root, "sheng power key");\n'
        '        }\n'
        '#endif',
    ),
    (
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '        const uint64_t nowAbs = mach_absolute_time();\n'
        '        if (!swallow) {\n'
        '            if ((mask & kReportPower) && !(last & kReportPower)) {\n'
        '                powerHoldUntil = nowAbs + powerHoldDelta;\n'
        '            } else if (!(mask & kReportPower) && (last & kReportPower) && powerHoldUntil && nowAbs < powerHoldUntil) {\n'
        '                mask |= kReportPower;\n'
        '            } else if (!(mask & kReportPower) || nowAbs >= powerHoldUntil) {\n'
        '                if (!(mask & kReportPower)) powerHoldUntil = 0;\n'
        '            }\n'
        '        }\n'
        '#endif',
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '        const uint64_t nowAbs = mach_absolute_time();\n'
        '        const bool panelOffNow = (&native_legacy_panel_off &&\n'
        '            __atomic_load_n(&native_legacy_panel_off, __ATOMIC_ACQUIRE) != 0u);\n'
        '        bool triggerDisplaySleep = false;\n'
        '        bool triggerDisplayWake = false;\n'
        '        if (swallow) {\n'
        '            powerDownForSleep = false;\n'
        '            powerWakeSwallow = false;\n'
        '        } else {\n'
        '            if (physicalPower && !prevPhysicalPower) {\n'
        '                const bool blZero = (&native_backlight_stats && native_backlight_stats[0] >= 3 && native_backlight_stats[2] == 0);\n'
        '                const bool notSleeping = !&sheng_system_sleeping || __atomic_load_n(&sheng_system_sleeping, __ATOMIC_ACQUIRE) == 0u;\n'
        '                const bool pastWakeGuard = (lastWakeAbs == 0) || (nowAbs > lastWakeAbs && (nowAbs - lastWakeAbs) > wakeGuardDelta);\n'
        '                powerDownAbs = nowAbs;\n'
        '                if (panelOffNow || blZero) {\n'
        '                    // Display is off: wake immediately and swallow HID Power for this press+release.\n'
        '                    triggerDisplayWake = true;\n'
        '                    powerWakeSwallow = true;\n'
        '                    powerDownForSleep = false;\n'
        '                    lastWakeAbs = nowAbs;\n'
        '                } else if (notSleeping && pastWakeGuard) {\n'
        '                    // Display is on (desktop or lock screen): arm short-tap display sleep toggle.\n'
        '                    powerDownForSleep = true;\n'
        '                    powerWakeSwallow = false;\n'
        '                } else {\n'
        '                    // Inside wake debounce guard: swallow accidental bounce.\n'
        '                    powerWakeSwallow = true;\n'
        '                    powerDownForSleep = false;\n'
        '                }\n'
        '            } else if (physicalPower && powerDownForSleep && nowAbs >= powerDownAbs && (nowAbs - powerDownAbs) >= lockSleepMaxDelta) {\n'
        '                // Long press (>= 2.0 s): release interception so macOS shutdown/sleep UI sees HID Power.\n'
        '                powerDownForSleep = false;\n'
        '            } else if (!physicalPower && prevPhysicalPower) {\n'
        '                if (powerDownForSleep) {\n'
        '                    powerDownForSleep = false;\n'
        '                    if (nowAbs >= powerDownAbs && (nowAbs - powerDownAbs) < lockSleepMaxDelta) {\n'
        '                        triggerDisplaySleep = true;\n'
        '                        powerHoldUntil = 0;\n'
        '                    }\n'
        '                }\n'
        '                powerWakeSwallow = false;\n'
        '            }\n'
        '            if (triggerDisplayWake || triggerDisplaySleep || powerDownForSleep || powerWakeSwallow) {\n'
        '                mask &= ~kReportPower;\n'
        '                powerHoldUntil = 0;\n'
        '            } else {\n'
        '                if ((mask & kReportPower) && !(last & kReportPower)) {\n'
        '                    powerHoldUntil = nowAbs + powerHoldDelta;\n'
        '                } else if (!(mask & kReportPower) && (last & kReportPower) && powerHoldUntil && nowAbs < powerHoldUntil) {\n'
        '                    mask |= kReportPower;\n'
        '                } else if (!(mask & kReportPower) || nowAbs >= powerHoldUntil) {\n'
        '                    if (!(mask & kReportPower)) powerHoldUntil = 0;\n'
        '                }\n'
        '            }\n'
        '        }\n'
        '        prevPhysicalPower = physicalPower;\n'
        '        if (triggerDisplayWake) {\n'
        '            native_buttons_stats[6] = native_buttons_stats[6] + 1;\n'
        '            if (IOPMrootDomain *root = IOService::getPMRootDomain()) {\n'
        '                root->requestUserActive(root, "sheng power key");\n'
        '            }\n'
        '        } else if (triggerDisplaySleep) {\n'
        '            native_buttons_stats[9] = native_buttons_stats[9] + 1;\n'
        '            // SM8475 PDC pin 1 is masked (pure-poll mode), so full Software Sleep cannot wake\n'
        '            // from the power button. Trigger IODisplayWrangler::setProperties({"IORequestIdle": true}),\n'
        '            // identical to pmset displaysleepnow (works on both desktop and Lock Screen).\n'
        '            if (OSDictionary *match = IOService::serviceMatching("IODisplayWrangler")) {\n'
        '                if (IOService *wrangler = IOService::copyMatchingService(match)) {\n'
        '                    if (OSDictionary *props = OSDictionary::withCapacity(1)) {\n'
        '                        props->setObject("IORequestIdle", kOSBooleanTrue);\n'
        '                        wrangler->setProperties(props);\n'
        '                        props->release();\n'
        '                    }\n'
        '                    wrangler->release();\n'
        '                }\n'
        '                match->release();\n'
        '            }\n'
        '        }\n'
        '#endif',
    ),
    (
        '        } else {\n'
        '            assert_wait((event_t)&gEvents, THREAD_UNINT);\n'
        '        }',
        '        } else {\n'
        '            uint64_t pollDelta = 0;\n'
        '            const bool pOff = (&native_legacy_panel_off &&\n'
        '                __atomic_load_n(&native_legacy_panel_off, __ATOMIC_ACQUIRE) != 0u);\n'
        '            const uint64_t pollMs = (mask || last || physicalPower) ? 20ull : (pOff ? 100ull : 50ull);\n'
        '            nanoseconds_to_absolutetime(pollMs * NSEC_PER_MSEC, &pollDelta);\n'
        '            assert_wait_deadline((event_t)&gEvents, THREAD_UNINT, mach_absolute_time() + pollDelta);\n'
        '        }',
    ),
    (
        'extern "C" int sheng_buttons_sleep_check(void) {\n'
        '    if (native_buttons_stats[0] != 3 || gPon < 0) return 0;\n'
        '    int wake = 0;\n'
        '    for (uint32_t word = 0; word * 32 < gApids; ++word) {\n'
        '        uint32_t pending = gIntr.va[word];\n'
        '        while (pending) {\n'
        '            const int apid = (int)(word * 32 + __builtin_ctz(pending));\n'
        '            pending &= pending - 1;\n'
        '            if (apid != gPon && apid != gGpio) {\n'
        '                *apidReg(apid, kIrqClear) = 0xff;\n'
        '                native_buttons_stats[6] = native_buttons_stats[6] + 1;\n'
        '                continue;\n'
        '            }\n'
        '            const uint32_t status = *apidReg(apid, kIrqStatus);\n'
        '            uint8_t rt = 0;\n'
        '            if (apid == gPon && (br_read8(gObs.va, &gArb, gPon, kRtSts, &rt), sheng_sleep_power_wakes(rt, status))) {wake = 1; continue;}\n'
        '            *apidReg(apid, kIrqClear) = status;\n'
        '            if (status) br_write8(gChn.va, apid, kLatchedClr, (uint8_t)status);\n'
        '        }\n'
        '    }\n'
        '    __asm__ volatile("dsb sy" ::: "memory");\n'
        '    if (wake) {\n'
        '        __atomic_store_n(&gSwallowPower, 1, __ATOMIC_RELEASE);\n'
        '        __atomic_store_n(&gWakeUserActive, 1, __ATOMIC_RELEASE);\n'
        '    }\n'
        '    return wake;\n'
        '}',
        'extern "C" int sheng_buttons_sleep_check(void) {\n'
        '    if (native_buttons_stats[0] != 3 || gPon < 0 || !gObs.va) return 0;\n'
        '    uint8_t rt = 0;\n'
        '    const int wake = (!br_read8(gObs.va, &gArb, gPon, kRtSts, &rt) && (rt & kPowerBit)) ? 1 : 0;\n'
        '    if (wake) {\n'
        '        __atomic_store_n(&gSwallowPower, 1, __ATOMIC_RELEASE);\n'
        '        __atomic_store_n(&gWakeUserActive, 1, __ATOMIC_RELEASE);\n'
        '    }\n'
        '    return wake;\n'
        '}',
    ),
]

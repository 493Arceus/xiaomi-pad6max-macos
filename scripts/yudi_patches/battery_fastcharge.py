"""Board-level (yudi / SM8475) Xiaomi MiPPS 40W-67W fast charging & UCSI battery patches.

Upgrades yudi from read-only YudiBattery to full SharkyWoA-aligned ShengBattmgr + ShengChargeAuth
(dual-gauge HMAC-SHA256 auth + Xiaomi SVID 0x2717 MiPPS VDM auth over UCSI 1.2/2.0 DR_Swap with
3x retries, 3x PDO2 exponential backoff re-probes, 15s late FG1 retry, 500ms VDM5 digest settle,
and ICL PD/PPS guard) + ShengChargeThermal (official Xiaomi [MONITOR-BAT] + [SIC-BAT] incremental
PID FCC up to 22000 mA + pack JEITA safety backstop) + ShengBattery, with SM8475 refinements:
1. observeCable() accepts EITHER UCSI PD sink OR Xiaomi RealType 6..8 (PD / PD_DRP / PD_PPS).
2. Adaptive refresh cadence: 10 s while externally powered, 60 s on battery.
3. IOPMrootDomain AC state sync on first reading & AC edges so macOS engages battery power-saving
   policies immediately when unplugged instead of staying stuck in AC mode from boot.
4. Live IORegistry "XiaomiChargeStats" telemetry dictionary (UsbMv, UsbMa, AdapterWatts,
   ChargeCurrentMa, InputLimitMa, RealType, ThermalLevel, FccMa, AuthState, GaugeVerified,
   AdapterVerified, PdVerified, PowerMaxW, FastMode, QuickType, Cp1/Cp2, BatteryPowerMw) for
   cable-free Wi-Fi SSH monitoring of 40W-67W wall charging and 1.4W idle battery draw.
"""
from __future__ import annotations

from pathlib import Path

from . import apply_replacements

SHENG_BATTERY_YUDI_REPLS = [
    (
        '#include <IOKit/pwr_mgt/IOPMPowerSource.h>\n',
        '#include <IOKit/pwr_mgt/IOPMPowerSource.h>\n'
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '#include <IOKit/pwr_mgt/RootDomain.h>\n'
        '#endif\n',
    ),
    (
        '#include "ShengChargeAuth.h"\n'
        '}',
        '#include "ShengChargeAuth.h"\n'
        '#include "ShengChargeThermal.h"\n'
        '}\n'
        'extern "C" volatile uint32_t native_legacy_panel_off __attribute__((weak_import));',
    ),
    (
        'constexpr uint32_t kRequestMs = 2000, kRefreshMs = 60000, kSlowEvery = 10, kRing = 16, kMessage = 560;',
        'constexpr uint32_t kRequestMs = 2000, kRefreshMs = 60000, kRefreshChgMs = 10000, kSlowEvery = 10, kRing = 16, kMessage = 560;',
    ),
    (
        '    bool ucsiPending = false;',
        '    bool ucsiPending = false;\n'
        '    ShengChargeThermal chargeThermal = {};\n'
        '    uint64_t ctLastMs = 0;\n'
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '    int rootAcSent = -1;\n'
        '#endif',
    ),
    (
        '        const int connected = ((status >> 19) & 1) && !usbDisconnected;\n'
        '        const int pd_sink = ((status >> 16) & 7) == 3 && !((status >> 20) & 1);\n'
        '        sheng_charge_auth_observe(&auth, connected, pd_sink ? 6 : 5, now);',
        '        const int connected = ((status >> 19) & 1) && !usbDisconnected;\n'
        '        const int pd_sink = ((status >> 16) & 7) == 3 && !((status >> 20) & 1);\n'
        '        const int real_type = ((bm.valid >> BmRealType) & 1ull) ? bm.value[BmRealType] : 0;\n'
        '        const int xm_pd = ((bm.valid >> BmUsbOnline) & 1ull) && bm.value[BmUsbOnline] != 0 &&\n'
        '                          real_type >= 6 && real_type <= 8;\n'
        '        sheng_charge_auth_observe(&auth, connected, (pd_sink || xm_pd) ? 6 : 5, now);',
    ),
    (
        '        recordRaw();\n'
        '        if (!published && !s.charge_known) return;',
        '        recordRaw();\n'
        '        if (OSDictionary *xm = OSDictionary::withCapacity(24)) {\n'
        '            auto putI32 = [&](const char *k, int64_t v) {\n'
        '                if (OSNumber *n = OSNumber::withNumber((unsigned long long)v, 64)) {\n'
        '                    xm->setObject(k, n); n->release();\n'
        '                }\n'
        '            };\n'
        '            putI32("UsbOnline", native_charger_stats[0]);\n'
        '            putI32("UsbType", native_charger_stats[1]);\n'
        '            putI32("RealType", native_charger_stats[3]);\n'
        '            putI32("InputLimitMa", native_charger_stats[4]);\n'
        '            putI32("UsbMaxMa", native_charger_stats[5]);\n'
        '            putI32("UsbMv", native_charger_stats[6]);\n'
        '            putI32("UsbMa", native_charger_stats[7]);\n'
        '            putI32("ThermalLevel", native_charger_stats[10]);\n'
        '            putI32("ThermalLevelMax", ((bm.valid >> BmThermalLevelMax) & 1ull) ? bm.value[BmThermalLevelMax] : -1);\n'
        '            putI32("ChargeCurrentMa", native_charger_stats[11]);\n'
        '            putI32("AdapterWatts", native_charger_stats[12]);\n'
        '            putI32("AuthFlags", native_charger_stats[13]);\n'
        '            putI32("AuthState", (int64_t)auth.state);\n'
        '            putI32("AuthResult", (int64_t)auth.result);\n'
        '            putI32("GaugeVerified", (int64_t)auth.gauge_verified);\n'
        '            putI32("AdapterVerified", (int64_t)auth.adapter_verified);\n'
        '            putI32("PdVerified", ((bm.valid >> BmPdVerified) & 1ull) ? bm.value[BmPdVerified] : -1);\n'
        '            putI32("FccMa", (int64_t)(chargeThermal.applied_fcc_ua / 1000u));\n'
        '            putI32("BatteryPowerMw", ((int64_t)s.voltage_mv * (int64_t)s.current_ma) / 1000);\n'
        '            auto diagAt = [&](unsigned idx) -> int64_t {\n'
        '                return ((auth.diagnostic_valid >> idx) & 1u) ? (int64_t)auth.diagnostic[idx] : -1;\n'
        '            };\n'
        '            putI32("PowerMaxW", diagAt(ChargePowerMax));\n'
        '            putI32("FastMode", diagAt(ChargeFastMode));\n'
        '            putI32("QuickType", diagAt(ChargeQuickType));\n'
        '            putI32("Cp1Ok", diagAt(ChargePump1Ok));\n'
        '            putI32("Cp2Ok", diagAt(ChargePump2Ok));\n'
        '            putI32("Cp1Ma", diagAt(ChargePump1Current));\n'
        '            putI32("Cp2Ma", diagAt(ChargePump2Current));\n'
        '            const OSSymbol *xmKey = OSSymbol::withCString("XiaomiChargeStats");\n'
        '            if (xmKey) { setPSProperty(xmKey, xm); xmKey->release(); }\n'
        '            xm->release();\n'
        '        }\n'
        '#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX\n'
        '        if (IOPMrootDomain *root = IOService::getPMRootDomain()) {\n'
        '            if (sheng_battmgr_root_ac_sync(&rootAcSent, s.external_known, s.external, 1)) {\n'
        '                constexpr UInt32 kAcNotify = kIOPMSetACAdaptorConnected;\n'
        '                constexpr UInt32 kSetValue = kIOPMSetValue;\n'
        '                root->receivePowerNotification(s.external ? (kAcNotify | kSetValue) : kAcNotify);\n'
        '            }\n'
        '        }\n'
        '#endif\n'
        '        if (wasUp && s.external_known) {\n'
        '            const uint64_t nowMs = chargeNowMs();\n'
        '            const uint32_t dtMs = (ctLastMs && nowMs >= ctLastMs) ? (uint32_t)(nowMs - ctLastMs) : SHENG_CT_POLL_MS;\n'
        '            ctLastMs = nowMs;\n'
        '            ShengCtInput ctIn = {};\n'
        '            ctIn.battery_mc = s.temperature_valid ? (int32_t)((s.temperature - 27315) * 10) : SHENG_CT_TEMP_NONE;\n'
        '            ctIn.board_valid = 0;\n'
        '            ctIn.usb_valid = 0;\n'
        '            ctIn.external = s.external ? 1u : 0u;\n'
        '            ctIn.panel_off = (&native_legacy_panel_off && __atomic_load_n(&native_legacy_panel_off, __ATOMIC_ACQUIRE) != 0) ? 1u : 0u;\n'
        '            ctIn.dt_ms = dtMs > 60000u ? 60000u : dtMs;\n'
        '            ctIn.max_level = sheng_battmgr_thermal_level_max(&bm);\n'
        '            ShengCtOutput ctOut = {};\n'
        '            sheng_ct_step(&chargeThermal, &ctIn, &ctOut);\n'
        '            if (ctOut.write_due) {\n'
        '                /* SM8475 yudi: drive both BATT_CONSTANT_CURRENT (prop 12) and BATT_CHG_CTRL_LIM (prop 10)\n'
        '                 * in microamps (clamped to ThermalLevelMax = 12400000 uA -> unlocks 40W-67W MiPPS fast charge). */\n'
        '                sheng_battmgr_set_fcc_ua(&bm, ctOut.fcc_ua);\n'
        '                sheng_battmgr_set_thermal_ua(&bm, ctOut.fcc_ua);\n'
        '            } else if (s.external && chargeThermal.applied_fcc_ua >= 300000u && bm.thermal_wanted < 0) {\n'
        '                sheng_battmgr_set_thermal_ua(&bm, chargeThermal.applied_fcc_ua);\n'
        '            }\n'
        '        }\n'
        '        if (!published && !s.charge_known) return;',
    ),
    (
        '        self->handle(BmAnswer);\n'
        '        sender->setTimeoutMS(kRefreshMs);',
        '        self->handle(BmAnswer);\n'
        '        const bool ext = ((self->bm.valid >> BmUsbOnline) & 1ull) && self->bm.value[BmUsbOnline] != 0;\n'
        '        sender->setTimeoutMS(ext ? kRefreshChgMs : kRefreshMs);',
    ),
    (
        '                self->pump();\n'
        '                self->refresh->setTimeoutMS(kRefreshMs);',
        '                sheng_ct_init(&self->chargeThermal);\n'
        '                self->ctLastMs = 0;\n'
        '                self->pump();\n'
        '                self->refresh->setTimeoutMS(kRefreshChgMs);',
    ),
]


def build_battery_fastcharge(
    *,
    out_root: Path,
    kits_dir: Path,
    llvm_dir: Path,
    run_fn,
    require_fn,
    compile_c_fn,
    compile_cpp_fn,
) -> list[Path]:
    """Build SM8475 Xiaomi MiPPS fast-charge battery stack (ShengBattmgr + ShengChargeAuth + ShengBattery)."""
    batt_out = out_root / 'yudi-battery'
    batt_out.mkdir(parents=True, exist_ok=True)

    for req in (
        'ShengBattmgr.c', 'ShengBattmgr.h',
        'ShengChargeAuth.c', 'ShengChargeAuth.h',
        'ShengChargeThermal.h',
        'ShengBattery.cpp', 'YudiBatteryProbe.cpp',
    ):
        require_fn((kits_dir / req).is_file(), f'Missing battery source {kits_dir / req}')

    patched_batt = batt_out / 'ShengBattery.cpp'
    batt_txt = apply_replacements((kits_dir / 'ShengBattery.cpp').read_text(), SHENG_BATTERY_YUDI_REPLS, 'ShengBattery.cpp')
    patched_batt.write_text(batt_txt)

    compile_c_fn(kits_dir / 'ShengBattmgr.c', batt_out / 'ShengBattmgr.o', extra=('-I', str(kits_dir)))
    compile_c_fn(kits_dir / 'ShengChargeAuth.c', batt_out / 'ShengChargeAuth.o', extra=('-I', str(kits_dir)))
    cxx_flags = ('-I', str(kits_dir), '-DXNU_TARGET_OS_OSX=1', '-mgeneral-regs-only', '-Wno-unused-function')
    compile_cpp_fn(kits_dir / 'YudiBatteryProbe.cpp', batt_out / 'YudiBatteryProbe.o', cxx_flags)
    compile_cpp_fn(patched_batt, batt_out / 'ShengBattery.o', cxx_flags)

    batt_late = batt_out / 'ShengBattery.late.o'
    run_fn([
        llvm_dir / 'llvm-objcopy',
        '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_ShengBattery.cpp',
        batt_out / 'ShengBattery.o',
        batt_late,
    ])
    print('Battery (SM8475 Xiaomi MiPPS v2 40W-67W + PID ChargeThermal + UCSI 2.0 + SSH Telemetry): 4 objects')
    return [
        batt_out / 'ShengBattmgr.o',
        batt_out / 'ShengChargeAuth.o',
        batt_out / 'YudiBatteryProbe.o',
        batt_late,
    ]

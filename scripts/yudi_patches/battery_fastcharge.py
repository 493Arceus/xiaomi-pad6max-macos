"""Board-level (yudi / SM8475) Xiaomi MiPPS 40W-67W fast charging & UCSI battery patches.

Upgrades yudi from read-only YudiBattery to upstream ShengBattmgr + ShengChargeAuth (dual-gauge
HMAC-SHA256 authentication + Xiaomi SVID 0x2717 MiPPS VDM authentication over UCSI DR_Swap) +
ShengBattery, with two SM8475 / Xiaomi Pad 6 Max 14 refinements:
1. observeCable() accepts EITHER UCSI PD sink OR Xiaomi RealType 6..8 (PD / PD_DRP / PD_PPS),
   matching upstream SharkyWoA bm_auth_should_start_mipps() so MiPPS fast charge always triggers
   reliably on 40W-67W Xiaomi & USB-PD PPS chargers.
2. Adaptive refresh cadence: 10 s while externally powered (responsive wattage & rising %),
   60 s on battery (minimizes ADSP GLINK wakeups for low idle power).
3. Safe JEITA-guarded thermal throttle sync: while externally powered and battery is cool
   (< 38.0 C) with ADSP reporting thermal_level > 0, clears BATT_CHG_CTRL_LIM (prop 10) to 0 so
   ADSP unlocks full 40W-67W charge pump current; if battery >= 42 C / 45 C, steps up safely.
"""
from __future__ import annotations

from pathlib import Path

from . import apply_replacements

SHENG_BATTERY_YUDI_REPLS = [
    (
        'constexpr uint32_t kRequestMs = 2000, kRefreshMs = 60000, kSlowEvery = 10, kRing = 16, kMessage = 560;',
        'constexpr uint32_t kRequestMs = 2000, kRefreshMs = 60000, kRefreshChgMs = 10000, kSlowEvery = 10, kRing = 16, kMessage = 560;',
    ),
    (
        '        const int connected = ((status >> 19) & 1) && !usbDisconnected;\n'
        '        const int pd_sink = ((status >> 16) & 7) == 3 && !((status >> 20) & 1);\n'
        '        sheng_charge_auth_observe(&auth, connected, pd_sink ? 6 : 5, now);',
        '        const int connected = ((status >> 19) & 1) && !usbDisconnected;\n'
        '        const int pd_sink = ((status >> 16) & 7) == 3 && !((status >> 20) & 1);\n'
        '        const int real_type = ((bm.valid >> BmRealType) & 1u) ? bm.value[BmRealType] : 0;\n'
        '        const int xm_pd = ((bm.valid >> BmUsbOnline) & 1u) && bm.value[BmUsbOnline] != 0 &&\n'
        '                          real_type >= 6 && real_type <= 8;\n'
        '        sheng_charge_auth_observe(&auth, connected, (pd_sink || xm_pd) ? 6 : 5, now);',
    ),
    (
        '        self->handle(BmAnswer);\n'
        '        sender->setTimeoutMS(kRefreshMs);',
        '        self->handle(BmAnswer);\n'
        '        const bool ext = ((self->bm.valid >> BmUsbOnline) & 1u) && self->bm.value[BmUsbOnline] != 0;\n'
        '        sender->setTimeoutMS(ext ? kRefreshChgMs : kRefreshMs);',
    ),
    (
        '                self->pump();\n'
        '                self->refresh->setTimeoutMS(kRefreshMs);',
        '                self->pump();\n'
        '                self->refresh->setTimeoutMS(kRefreshChgMs);',
    ),
    (
        '        if (result == BmCycleDone) {\n'
        '            publish();',
        '        if (result == BmCycleDone) {\n'
        '            publish();\n'
        '            if (wasUp && ((bm.valid >> BmUsbOnline) & 1u) && bm.value[BmUsbOnline] != 0 &&\n'
        '                ((bm.valid >> BmThermalLevel) & 1u) && ((bm.valid >> BmTemperature) & 1u)) {\n'
        '                const int temp = bm.value[BmTemperature];\n'
        '                const int curLvl = bm.value[BmThermalLevel];\n'
        '                int wantLvl = -1;\n'
        '                if (temp > 0 && temp < 3800 && curLvl > 0) wantLvl = 0;\n'
        '                else if (temp >= 4500 && curLvl < 10) wantLvl = 10;\n'
        '                else if (temp >= 4200 && temp < 4500 && curLvl < 5) wantLvl = 5;\n'
        '                if (wantLvl >= 0 && channel) {\n'
        '                    uint8_t setMsg[24] = {};\n'
        '                    const uint32_t w[6] = {SHENG_BATTMGR_OWNER, SHENG_BATTMGR_TYPE_REQUEST, 0x31u, 0u, 10u, (uint32_t)wantLvl};\n'
        '                    memcpy(setMsg, w, sizeof(w));\n'
        '                    (void)sheng_adsp_send(channel, setMsg, sizeof(setMsg));\n'
        '                }\n'
        '            }',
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

    for req in ('ShengBattmgr.c', 'ShengBattmgr.h', 'ShengChargeAuth.c', 'ShengChargeAuth.h', 'ShengBattery.cpp', 'YudiBatteryProbe.cpp'):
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
    print('Battery (SM8475 Xiaomi MiPPS 40W-67W + Dual-Gauge Auth + UCSI): 4 objects')
    return [
        batt_out / 'ShengBattmgr.o',
        batt_out / 'ShengChargeAuth.o',
        batt_out / 'YudiBatteryProbe.o',
        batt_late,
    ]

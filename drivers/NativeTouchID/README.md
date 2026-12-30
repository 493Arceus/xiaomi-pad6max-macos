# NativeTouchID (yudi)

Fail-closed Mesa BiometricKit XPC daemon (`yudi-biometricd`) for Xiaomi Pad 6 Max 14 (`yudi`, SM8475) on macOS.

## Architecture

- `sheng_biometricd.m` — Mesa BiometricKit XPC server daemon built as `yudi-biometricd`. It implements the BiometricKit XPC protocol through `BiometricSupport`'s `BiometricKitXPCServer` so native macOS Touch ID UI flows can be exercised, while storing state under `/private/var/db/yudi-touchid` and `/var/db/yudi-fp/`.
- `yudi_goodix_bridge.c` / `sheng_fpc_bridge.h` — Fail-closed Goodix control-channel bridge talking to the privileged `org.unixnu.fingerprint` kernel control (`package/YudiFingerprintProbe.cpp`). All enroll, identify, template DB, BIO unlock, and ACM match operations fail closed (`-1` / `ta_status=-19`) until a verified yudi Goodix QSEE TA protocol exists. IRQ edges never synthesize a biometric match.
- `sheng_auth_alignment.h`, `sheng_auth_policy.h`, `sheng_auth_private.h` — Private BiometricKit/BiometricSupport declarations and authorization policy helpers used by the daemon.
- `FingerprintPolicy.h` — Owner UID (`/var/db/yudi-fp/owner_uid`) and operation lock (`/var/run/yudi-fp-operation.lock`) helpers.
- `stubs/` — BiometricKit and BiometricSupport framework stubs used at build time.

## Build & Deployment Boundary

- Built via `scripts/build-yudi-fingerprint-app.py <OUTPUT>` (supports `YUDI_FP_ARCH=arm64e` or `arm64`, `UNIXNU_PAGE_SIZE=16384`).
- The build script compiles and ad-hoc signs `yudi-biometricd` into `<OUTPUT>` only; it **does NOT** install or replace `/usr/libexec/biometrickitd` on the host or device.
- Proprietary QSEE TA firmware blobs are never committed to this repository, and `sheng` FPC1020 (`fpcsheng.mbn` / `0x1020`) paths are never used on `yudi`.

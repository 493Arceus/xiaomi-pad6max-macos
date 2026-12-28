#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Guarded one-click host flasher for Xiaomi Pad 6 Max 14 (yudi, serial 400eef14) boot_a ONLY.
#
# Hard safety invariants:
#   - Strictly locks target serial to `400eef14` (refuses any other fastboot device).
#   - Verifies `product == yudi`, `unlocked == yes`, `current-slot == a`.
#   - Runs Gate 1 (Mach-O / UEFI / DTB / args audit) + Gate 2 (FAT32 6-file audit).
#   - Verifies image size <= `partition-size:boot_a` (<= 192 MiB) and SHA-256 against manifest JSON.
#   - Flashes ONLY `boot_a`; NEVER touches `userdata`, `persist`, `vbmeta`, `devinfo`, or BL lock.
set -euo pipefail

FASTBOOT="${FASTBOOT:-/Users/apple/platform-tools/fastboot}"
TARGET_SERIAL="${YUDI_SERIAL:-400eef14}"
STAGE_DIR="${1:-/Users/apple/.gemini/antigravity/scratch/assets/flashable-26C5035r/stage153-16k-daily-gold}"
REPO_DIR="/Users/apple/.gemini/antigravity/scratch/yudi-port-lab"
IMG="$STAGE_DIR/boot-yudi-macos-26C5035r.img"
META="$STAGE_DIR/boot-yudi-macos-26C5035r.json"

if [ ! -x "$FASTBOOT" ]; then
  echo "ABORT: fastboot not found at $FASTBOOT" >&2
  exit 1
fi
if [ ! -f "$IMG" ] || [ ! -f "$META" ]; then
  echo "ABORT: missing boot image or metadata in $STAGE_DIR" >&2
  exit 1
fi

echo "=== [1/4] Verify SHA-256 & run Gate 1 + Gate 2 ==="
EXPECTED_SHA="$(/usr/bin/python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["boot_image_sha256"])' "$META")"
ACTUAL_SHA="$(shasum -a 256 "$IMG" | awk '{print $1}')"
if [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
  echo "ABORT: SHA-256 mismatch! expected=$EXPECTED_SHA actual=$ACTUAL_SHA" >&2
  exit 1
fi
IMG_BYTES="$(stat -f%z "$IMG")"
echo "Verified boot.img: $IMG_BYTES B ($(/usr/bin/python3 -c "print(f'{$IMG_BYTES/1048576:.2f}')") MiB), sha256=$ACTUAL_SHA"
bash "$REPO_DIR/scripts/verify_and_boot_yudi.sh" "$STAGE_DIR" --no-boot

echo "=== [2/4] Verify fastboot target serial ($TARGET_SERIAL) ==="
if ! "$FASTBOOT" devices | awk '{print $1}' | grep -Fxq "$TARGET_SERIAL"; then
  echo "ABORT: target yudi ($TARGET_SERIAL) not detected in fastboot!" >&2
  echo "Detected devices:" >&2
  "$FASTBOOT" devices >&2 || true
  echo "Put Xiaomi Pad 6 Max 14 into Fastboot (Vol- + Power) and retry." >&2
  exit 1
fi

getvar() {
  "$FASTBOOT" -s "$TARGET_SERIAL" getvar "$1" 2>&1 | awk -F': ' -v k="$1" '$1==k{print $2; exit}' | tr -d '\r'
}

PRODUCT="$(getvar product)"
UNLOCKED="$(getvar unlocked)"
SLOT="$(getvar current-slot)"
PART_HEX="$(getvar partition-size:boot_a)"
echo "Device check: serial=$TARGET_SERIAL product=$PRODUCT unlocked=$UNLOCKED slot=$SLOT boot_a_size=$PART_HEX"

[ "$PRODUCT" = "yudi" ] || { echo "ABORT: product='$PRODUCT' != 'yudi'!" >&2; exit 1; }
[ "$UNLOCKED" = "yes" ] || { echo "ABORT: unlocked='$UNLOCKED' != 'yes'!" >&2; exit 1; }
[ "$SLOT" = "a" ] || { echo "ABORT: current-slot='$SLOT' != 'a'!" >&2; exit 1; }
PART_BYTES="$(/usr/bin/python3 -c 'import sys; print(int(sys.argv[1], 16))' "$PART_HEX")"
if [ "$IMG_BYTES" -gt "$PART_BYTES" ]; then
  echo "ABORT: boot.img ($IMG_BYTES B) > partition-size:boot_a ($PART_BYTES B)!" >&2
  exit 1
fi

echo "=== [3/4] Flash boot_a ONLY (userdata & fastboot untouched) ==="
"$FASTBOOT" -s "$TARGET_SERIAL" flash boot_a "$IMG"

echo "=== [4/4] Reboot cleanly into macOS ==="
"$FASTBOOT" -s "$TARGET_SERIAL" reboot
echo "DONE: Xiaomi Pad 6 Max 14 ($TARGET_SERIAL) flashed with clean boot.img ($ACTUAL_SHA) and rebooting into macOS."

#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
FB="$(command -v fastboot || true)"
IMG="./yudi-installer.img"
if [ -z "$FB" ]; then
  echo "[ERROR] fastboot not found. Install android-tools-fastboot / android-tools first."
  exit 1
fi
if [ ! -f "$IMG" ]; then
  echo "[DOWNLOAD] Fetching yudi-installer.img from GitHub Release v1.0.2..."
  curl -fSL --retry 3 -o "$IMG.tmp" \
    "https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/download/v1.0.2/yudi-installer.img"
  mv -f "$IMG.tmp" "$IMG"
fi
echo "Waiting for Xiaomi Pad 6 Max 14 (yudi) in Fastboot mode..."
SERIAL=""
while [ -z "$SERIAL" ]; do
  SERIAL="$("$FB" devices | awk '$2=="fastboot"{print $1; exit}')"
  [ -n "$SERIAL" ] || sleep 2
done
PROD="$("$FB" -s "$SERIAL" getvar product 2>&1 | awk -F': ' '/product:/{print $2; exit}' | tr -d '\r')"
UNLK="$("$FB" -s "$SERIAL" getvar unlocked 2>&1 | awk -F': ' '/unlocked:/{print $2; exit}' | tr -d '\r')"
if [ "$PROD" != "yudi" ] || [ "$UNLK" != "yes" ]; then
  echo "[ABORT] Safety guard rejected device: product=$PROD unlocked=$UNLK"
  exit 1
fi
"$FB" -s "$SERIAL" boot "$IMG"
echo "Booted yudi-installer.img into RAM. Continue on the tablet's 2880x1800 touchscreen!"

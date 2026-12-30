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
  echo "[DOWNLOAD] Fetching yudi-installer.img (~96 MB)..."
  URL="https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/download/v1.1.0/yudi-installer.img"
  DL_OK=0
  for PREFIX in "" "https://ghfast.top/" "https://gh-proxy.org/"; do
    if curl -fSL --connect-timeout 15 --retry 2 -o "$IMG.tmp" "${PREFIX}${URL}"; then
      DL_OK=1
      break
    fi
    rm -f "$IMG.tmp"
  done
  if [ "$DL_OK" != "1" ]; then
    echo "[ERROR] Download failed. Please download yudi-installer.img manually from GitHub Release v1.1.0."
    exit 1
  fi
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
SLOT="$("$FB" -s "$SERIAL" getvar current-slot 2>&1 | awk -F': ' '/current-slot:/{print $2; exit}' | tr -d '\r ' || true)"
if [ "$SLOT" = "a" ] || [ "$SLOT" = "b" ]; then
  UNBOOTABLE="$("$FB" -s "$SERIAL" getvar "slot-unbootable:$SLOT" 2>&1 | awk -F': ' -v k="slot-unbootable:$SLOT:" 'index($0,k){print $2; exit}' | tr -d '\r ' || true)"
  SUCCESSFUL="$("$FB" -s "$SERIAL" getvar "slot-successful:$SLOT" 2>&1 | awk -F': ' -v k="slot-successful:$SLOT:" 'index($0,k){print $2; exit}' | tr -d '\r ' || true)"
  RETRIES="$("$FB" -s "$SERIAL" getvar "slot-retry-count:$SLOT" 2>&1 | awk -F': ' -v k="slot-retry-count:$SLOT:" 'index($0,k){print $2; exit}' | tr -d '\r ' || true)"
  if [ "$UNBOOTABLE" = "yes" ] || { [ "$SUCCESSFUL" = "no" ] && [ "$RETRIES" = "0" ]; }; then
    "$FB" -s "$SERIAL" set_active "$SLOT" >/dev/null 2>&1 || true
  fi
fi
"$FB" -s "$SERIAL" boot "$IMG"
echo "Booted yudi-installer.img into RAM. Continue on the tablet's 2880x1800 touchscreen!"

#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# One-click macOS system setup & optimization script for Xiaomi Pad 6 Max 14 (yudi, macOS 27.3):
#   1. Installs RecognizeMe-yudi Face ID (/Applications/RecognizeMe.app + /Library/PreferencePanes/RecognizeMe.prefPane)
#      with strict arm64, CoreML weight, and zero hardened-process entitlement verification.
#   2. Switches desktop wallpaper from heavy 4K Aerial video to crisp static wallpaper (eliminates 19s black desktop).
#   3. Removes legacy yudi-bootlock daemon/agent (eliminates 3 "App后台活动" notifications & desktop flash)
#      and disables autoLoginUser for clean native macOS Lock Screen.
#   4. Diagnoses shutdown_stall logs and lowers ExitTimeOut on slow third-party/yudi LaunchDaemons (fixes 13s shutdown stall).
#   5. Updates /var/ngpu/bin/yudi-prewarm.sh (adds Dock/Finder/WallpaperAgent/Face ID CoreML prewarm + fast SIGTERM trap).
#
# Usage (on tablet or over SSH):
#   sudo bash install_yudi_faceid_and_tune.sh [path/to/yudi-faceid-arm64.tar.gz]
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "Please run with sudo: sudo bash $0 [yudi-faceid-arm64.tar.gz]" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TARBALL="${1:-$SCRIPT_DIR/yudi-faceid-arm64.tar.gz}"
CONSOLE_USER="${SUDO_USER:-$(stat -f '%Su' /dev/console 2>/dev/null || true)}"
if [ -z "$CONSOLE_USER" ] || [ "$CONSOLE_USER" = "root" ] || [ "$CONSOLE_USER" = "loginwindow" ]; then
  CONSOLE_USER="yudi"
fi
CONSOLE_UID="$(id -u "$CONSOLE_USER")"
CONSOLE_HOME="$(dscl . -read "/Users/$CONSOLE_USER" NFSHomeDirectory | awk '/^NFSHomeDirectory:/{sub(/^NFSHomeDirectory:[[:space:]]*/, ""); print}')"

run_as_user() {
  /bin/launchctl asuser "$CONSOLE_UID" /usr/bin/sudo -n -H -u "$CONSOLE_USER" -- "$@"
}

echo "============================================================"
echo " Xiaomi Pad 6 Max 14 (yudi) — Face ID + 系统减负一键安装脚本"
echo " Target user: $CONSOLE_USER (uid=$CONSOLE_UID, home=$CONSOLE_HOME)"
echo "============================================================"

# ----------------------------------------------------------------------------
# 1. Verify yudi Front Camera hardware anchor (ShengVirtualUvcController)
# ----------------------------------------------------------------------------
echo ""
echo "=== [1/5] Checking Xiaomi Pad 6 Max 14 Front Camera hardware anchor ==="
if ioreg -r -c ShengVirtualUvcController -d 3 2>/dev/null | grep -q "YUDI-IMX596-FRONT"; then
  echo "OK: Kernel ShengVirtualUvcController + Sony IMX596 Front Camera (YUDI-IMX596-FRONT) active!"
else
  echo "WARNING: YUDI-IMX596-FRONT not seen in ioreg right now (ensure latest yudi boot.img is booted)."
fi

# ----------------------------------------------------------------------------
# 2. Install RecognizeMe.app & RecognizeMe.prefPane (Face ID / 面容 ID)
# ----------------------------------------------------------------------------
echo ""
echo "=== [2/5] Installing RecognizeMe-yudi (Face ID / 面容 ID) ==="
if [ -f "$TARBALL" ]; then
  SHA_FILE="$(dirname "$TARBALL")/SHA256SUMS"
  if [ -f "$SHA_FILE" ]; then
    EXPECTED_TAR_SHA="$(awk '/yudi-faceid-arm64\.tar\.gz/{print $1; exit}' "$SHA_FILE")"
    ACTUAL_TAR_SHA="$(shasum -a 256 "$TARBALL" | awk '{print $1}')"
    if [ -n "$EXPECTED_TAR_SHA" ] && [ "$ACTUAL_TAR_SHA" != "$EXPECTED_TAR_SHA" ]; then
      echo "ABORT: Tarball SHA-256 mismatch! expected=$EXPECTED_TAR_SHA actual=$ACTUAL_TAR_SHA" >&2
      exit 1
    fi
    echo "OK: Verified tarball SHA-256=$ACTUAL_TAR_SHA"
  fi

  # Gracefully stop any running RecognizeMe agent
  if pgrep -u "$CONSOLE_UID" -x "RecognizeMe" >/dev/null 2>&1; then
    pkill -TERM -u "$CONSOLE_UID" -x "RecognizeMe" || true
    for _ in 1 2 3 4 5 6 7 8; do
      pgrep -u "$CONSOLE_UID" -x "RecognizeMe" >/dev/null 2>&1 || break
      sleep 0.25
    done
    pkill -KILL -u "$CONSOLE_UID" -x "RecognizeMe" 2>/dev/null || true
  fi

  TMP_STAGE="$(mktemp -d /tmp/yudi-faceid-stage.XXXXXX)"
  trap 'rm -rf "$TMP_STAGE"' EXIT
  tar -xzf "$TARBALL" -C "$TMP_STAGE"

  # Gate: arm64 Mach-O, real 87MB FacePrintArcFace weights, zero hardened-process entitlements
  file "$TMP_STAGE/RecognizeMe.app/Contents/MacOS/RecognizeMe" | grep -q "arm64"
  file "$TMP_STAGE/RecognizeMe.prefPane/Contents/MacOS/RecognizeMe" | grep -q "arm64"
  for B in "$TMP_STAGE/RecognizeMe.app" "$TMP_STAGE/RecognizeMe.prefPane"; do
    if codesign -d --entitlements - "$B" 2>&1 | grep -q "hardened-process"; then
      echo "ABORT: Forbidden hardened-process entitlement in $B!" >&2
      exit 1
    fi
  done
  WEIGHT_PATH="$(find "$TMP_STAGE/RecognizeMe.app/Contents/Resources" -path '*FacePrintArcFace.mlmodelc/weights/weight.bin' | head -n 1)"
  WEIGHT_SZ="$(stat -f%z "$WEIGHT_PATH")"
  if [ "$WEIGHT_SZ" -lt 80000000 ]; then
    echo "ABORT: FacePrintArcFace weight.bin looks invalid ($WEIGHT_SZ B)!" >&2
    exit 1
  fi
  echo "OK: Verified arm64 binaries, FacePrintArcFace ($WEIGHT_SZ B), zero hardened-process entitlements."

  mkdir -p /Library/PreferencePanes
  rm -rf /Applications/RecognizeMe.app /Library/PreferencePanes/RecognizeMe.prefPane
  ditto "$TMP_STAGE/RecognizeMe.app" /Applications/RecognizeMe.app
  ditto "$TMP_STAGE/RecognizeMe.prefPane" /Library/PreferencePanes/RecognizeMe.prefPane

  chown -R root:wheel /Applications/RecognizeMe.app /Library/PreferencePanes/RecognizeMe.prefPane
  chmod -R a+rX /Applications/RecognizeMe.app /Library/PreferencePanes/RecognizeMe.prefPane
  xattr -dr com.apple.quarantine /Applications/RecognizeMe.app /Library/PreferencePanes/RecognizeMe.prefPane >/dev/null 2>&1 || true

  LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
  if [ -x "$LSREG" ]; then
    run_as_user "$LSREG" -f -R -trusted /Applications/RecognizeMe.app >/dev/null 2>&1 || true
    run_as_user "$LSREG" -f -R -trusted /Library/PreferencePanes/RecognizeMe.prefPane >/dev/null 2>&1 || true
  fi
  echo "OK: Installed /Applications/RecognizeMe.app and /Library/PreferencePanes/RecognizeMe.prefPane"
else
  echo "SKIP: $TARBALL not found; proceeding with system optimization steps."
fi

# ----------------------------------------------------------------------------
# 3. Disable 4K dynamic Aerial wallpaper -> crisp static wallpaper (0s black desktop)
# ----------------------------------------------------------------------------
echo ""
echo "=== [3/5] Switching Desktop from 4K Aerial video to crisp static wallpaper ==="
STATIC_PIC=""
for cand in \
  "/System/Library/Desktop Pictures/Sequoia Sunrise.heic" \
  "/System/Library/Desktop Pictures/Sequoia.heic" \
  "/System/Library/Desktop Pictures/Sonoma.heic" \
  "/System/Library/Desktop Pictures/Ventura Graphic.heic" \
  "/System/Library/Desktop Pictures/Monterey Graphic.heic" \
  "/System/Library/Desktop Pictures/Hello.heic" \
  "/System/Library/Desktop Pictures/Solid Colors/Black.png"; do
  if [ -f "$cand" ]; then
    STATIC_PIC="$cand"
    break
  fi
done
if [ -z "$STATIC_PIC" ]; then
  STATIC_PIC="$(find "/System/Library/Desktop Pictures" -maxdepth 2 -type f \( -name "*.heic" -o -name "*.jpg" -o -name "*.png" \) 2>/dev/null | head -n 1 || true)"
fi

if [ -n "$STATIC_PIC" ]; then
  echo "Selected static wallpaper: $STATIC_PIC"
  WP_PLIST="$CONSOLE_HOME/Library/Application Support/com.apple.wallpaper/Store/Index.plist"
  if [ -f "$WP_PLIST" ] && [ ! -f "${WP_PLIST}.aerial-backup" ]; then
    cp -p "$WP_PLIST" "${WP_PLIST}.aerial-backup"
  fi
  run_as_user /usr/bin/osascript -e "tell application \"System Events\" to set picture of every desktop to POSIX file \"$STATIC_PIC\"" >/dev/null 2>&1 || true
  # Also ensure Idle/Desktop wallpaper store does not stay pinned to com.apple.wallpaper.choice.aerials
  /usr/bin/python3 - "$WP_PLIST" "$STATIC_PIC" <<'PY' || true
import pathlib, plistlib, sys, urllib.parse
plist_path = pathlib.Path(sys.argv[1])
pic_path = sys.argv[2]
if not plist_path.is_file():
    sys.exit(0)
data = plistlib.loads(plist_path.read_bytes())
pic_url = "file://" + urllib.parse.quote(pic_path)
cfg_blob = plistlib.dumps({"type": "imageFile", "url": {"relative": pic_url}}, fmt=plistlib.FMT_BINARY)
changed = 0
def patch_node(obj):
    global changed
    if isinstance(obj, dict):
        if obj.get("Provider") == "com.apple.wallpaper.choice.aerials":
            obj["Provider"] = "com.apple.wallpaper.choice.image"
            obj["Configuration"] = cfg_blob
            changed += 1
        for v in obj.values():
            patch_node(v)
    elif isinstance(obj, list):
        for item in obj:
            patch_node(item)
patch_node(data)
if changed:
    plist_path.write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
    print(f"OK: Converted {changed} Aerial wallpaper provider slot(s) -> static imageFile.")
else:
    print("OK: Wallpaper store already uses static image provider.")
PY
  chown "$CONSOLE_USER":staff "$WP_PLIST" 2>/dev/null || true
  pkill -u "$CONSOLE_UID" -x WallpaperAgent 2>/dev/null || true
  pkill -u "$CONSOLE_UID" -x WallpaperAerialsExtension 2>/dev/null || true
else
  echo "WARNING: No static image found under /System/Library/Desktop Pictures; please pick a static picture in 系统设置 -> 墙纸."
fi

# ----------------------------------------------------------------------------
# 4. Remove legacy yudi-bootlock (eliminates 3 "登录项" notifications & desktop flash)
#    and disable autoLoginUser for clean native macOS Lock Screen
# ----------------------------------------------------------------------------
echo ""
echo "=== [4/5] Cleaning legacy yudi-bootlock & restoring clean native Lock Screen ==="
if [ -f /Library/LaunchDaemons/com.yudi.bootlock.plist ]; then
  launchctl bootout system/com.yudi.bootlock.boot 2>/dev/null || true
  rm -f /Library/LaunchDaemons/com.yudi.bootlock.plist
  echo "OK: Removed /Library/LaunchDaemons/com.yudi.bootlock.plist"
fi
if [ -f "$CONSOLE_HOME/Library/LaunchAgents/com.yudi.bootlock.plist" ]; then
  launchctl bootout "gui/$CONSOLE_UID/com.yudi.bootlock" 2>/dev/null || true
  rm -f "$CONSOLE_HOME/Library/LaunchAgents/com.yudi.bootlock.plist"
  echo "OK: Removed ~/Library/LaunchAgents/com.yudi.bootlock.plist"
fi
rm -f "$CONSOLE_HOME/.local/bin/yudi-bootlock" "$CONSOLE_HOME/.local/bin/install-bootlock.sh" /tmp/yudi-bootlock.log

# Disable autoLoginUser so cold boot goes straight from Apple logo -> native Lock Screen (zero desktop flash)
defaults delete /Library/Preferences/com.apple.loginwindow autoLoginUser 2>/dev/null || true
if [ -f /etc/kcpassword ]; then
  mv -f /etc/kcpassword /etc/kcpassword.disabled-by-yudi 2>/dev/null || true
fi
# Keep login/logout fast: no relaunch window restoration overhead
run_as_user defaults write com.apple.loginwindow TALLogoutSavesState -bool false || true
run_as_user defaults write com.apple.loginwindow LoginwindowLaunchesRelaunchApps -bool false || true
echo "OK: Native macOS Lock Screen enabled (zero desktop flash, zero bootlock login-item popups)."

# ----------------------------------------------------------------------------
# 5. Diagnose & fix 13-second shutdown stall + upgrade yudi-prewarm.sh
# ----------------------------------------------------------------------------
echo ""
echo "=== [5/5] Diagnosing & fixing 13-second shutdown stall ==="
LATEST_STALL="$(ls -t /Library/Logs/DiagnosticReports/shutdown_stall* 2>/dev/null | head -n 1 || true)"
if [ -n "$LATEST_STALL" ]; then
  echo "Latest shutdown_stall report: $LATEST_STALL"
  grep -E "^Process:|^Path:|still running|sigkill|timed out|Event:|Duration:" "$LATEST_STALL" 2>/dev/null | head -n 25 || true
else
  echo "No shutdown_stall report currently present."
fi

# Lower ExitTimeOut to 2s on custom/third-party LaunchDaemons & LaunchAgents (never touches /System/Library)
for plist in /Library/LaunchDaemons/*.plist /Library/LaunchAgents/*.plist "$CONSOLE_HOME"/Library/LaunchAgents/*.plist; do
  [ -f "$plist" ] || continue
  case "$(basename "$plist")" in
    com.apple.*) continue ;;
  esac
  /usr/libexec/PlistBuddy -c "Set :ExitTimeOut 2" "$plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :ExitTimeOut integer 2" "$plist" 2>/dev/null \
    || true
  echo "  Set ExitTimeOut=2s -> $plist"
done

# Upgrade /var/ngpu/bin/yudi-prewarm.sh if companion file is alongside script
if [ -f "$SCRIPT_DIR/yudi-prewarm.sh" ] && [ -d /var/ngpu/bin ]; then
  install -m 0755 "$SCRIPT_DIR/yudi-prewarm.sh" /var/ngpu/bin/yudi-prewarm.sh
  echo "OK: Upgraded /var/ngpu/bin/yudi-prewarm.sh (with SIGTERM trap + Dock/Finder/Face ID prewarm)."
fi

echo ""
echo "============================================================"
echo " ALL DONE! 接下来仅需在平板上完成 3 步开启面容 ID（仅首次）："
echo "  1. 打开 /Applications/RecognizeMe.app（面容 ID 设置向导）"
echo "  2. 系统设置 → 隐私与安全性："
echo "     • 允许「摄像头」权限"
echo "     • 打开「系统与 App 保护覆盖」→ 选中 Face ID → 允许完全控制（锁屏自动解锁必需）"
echo "  3. 系统设置 → 面容 ID（绿色面容图标）→ 保存登录密码并录入面容！"
echo "============================================================"

if [ -d /Applications/RecognizeMe.app ]; then
  run_as_user /usr/bin/open -a /Applications/RecognizeMe.app --args --open-setup >/dev/null 2>&1 || true
fi

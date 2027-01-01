#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
xattr -dr com.apple.quarantine . >/dev/null 2>&1 || true

FB="./bin/macos/fastboot"
[ -x "$FB" ] || FB="$(command -v fastboot || true)"
ADB="./bin/macos/adb"
[ -x "$ADB" ] || ADB="$(command -v adb || true)"
IMG="./yudi-installer.img"

clear
echo "===================================================================="
echo "  小米平板 6 Max 14 (yudi) — 平板端在线安装器一键启动 (零编译)"
echo "===================================================================="
echo "  * 电脑只负责 5 秒送入 yudi-installer.img 到平板内存（不改写分区）"
echo "  * 随后在平板 2880x1800 触控屏上连 Wi-Fi，平板自动下载并安装 macOS"
echo "===================================================================="
echo ""

if [ -z "$FB" ]; then
  echo "[错误] 未找到 fastboot！请确保已完整解压，或运行 brew install android-platform-tools"
  read -r -p "按回车退出..." _
  exit 1
fi
if [ ! -f "$IMG" ]; then
  echo "[自动下载] 当前目录未发现 yudi-installer.img，正在自动下载（约 96 MB）..."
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
    echo "[错误] 自动下载失败！请手动从 GitHub Release 下载 yudi-installer.img 放到本目录。"
    read -r -p "按回车退出..." _
    exit 1
  fi
  mv -f "$IMG.tmp" "$IMG"
fi

echo "请将小米平板 6 Max 14 关机后按住【音量减 + 电源键】约 8 秒进入 FASTBOOT 并插线..."
SERIAL=""
while [ -z "$SERIAL" ]; do
  SERIAL="$("$FB" devices | awk '$2=="fastboot"{print $1; exit}')"
  if [ -z "$SERIAL" ] && [ -n "$ADB" ]; then
    if "$ADB" devices | awk '$2=="device"{found=1} END{exit !found}'; then
      echo "[自动切换] 检测到 ADB 设备，正在重启进 Fastboot..."
      "$ADB" reboot bootloader >/dev/null 2>&1 || true
    fi
  fi
  [ -n "$SERIAL" ] || sleep 2
done

echo "[已连接] Fastboot 设备: $SERIAL — 正在校验机型与 BL 状态..."
PROD="$("$FB" -s "$SERIAL" getvar product 2>&1 | awk -F': ' '/product:/{print $2; exit}' | tr -d '\r')"
UNLK="$("$FB" -s "$SERIAL" getvar unlocked 2>&1 | awk -F': ' '/unlocked:/{print $2; exit}' | tr -d '\r')"
if [ "$PROD" != "yudi" ] || [ "$UNLK" != "yes" ]; then
  echo "[安全拦截] product=$PROD unlocked=$UNLK (仅限已解 BL 的小米平板 6 Max 14 yudi)"
  read -r -p "按回车退出..." _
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

echo "[校验通过] 正在发送 yudi-installer.img 到平板内存（约 5 秒）..."
"$FB" -s "$SERIAL" boot "$IMG"
echo ""
echo "===================================================================="
echo "  ✅ 启动成功！请看平板屏幕（约 8~15 秒进入中文触控安装界面）"
echo "  接下来在平板上连 Wi-Fi、点确认即可全自动下载并安装 macOS！"
echo "===================================================================="
read -r -p "按回车关闭窗口..." _

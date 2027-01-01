@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 小米平板 6 Max 14 — 一键启动平板端在线安装器 (零编译小白版)

set "ROOT=%~dp0"
set "FB=%ROOT%bin\windows\fastboot.exe"
set "ADB=%ROOT%bin\windows\adb.exe"
set "IMG=%ROOT%yudi-installer.img"

cls
echo ====================================================================
echo   小米平板 6 Max 14 (yudi) — 平板端在线安装器一键启动 (零编译)
echo ====================================================================
echo   * 对标一加平板 2 Pro 体验：电脑只负责 5 秒送入安装器到平板内存
echo   * 绝不改写原厂分区，后续全部在平板 2880x1800 触控屏上点选完成
echo   * 平板自己连 Wi-Fi 从 Apple 官方服务器拉取原版系统并就地安装
echo ====================================================================
echo.

if not exist "%FB%" (
    echo [错误] 缺少内置 fastboot 工具: bin\windows\fastboot.exe
    echo 请确保已经【完整解压】压缩包，不要在压缩软件里直接双击运行！
    pause
    exit /b 1
)
if not exist "%IMG%" (
    echo [自动下载] 当前目录未找到 yudi-installer.img，正在自动下载（约 96 MB）...
    curl.exe -fSL --connect-timeout 15 --retry 2 -o "%IMG%.tmp" "https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/download/v1.1.0/yudi-installer.img"
    if errorlevel 1 (
        del /f /q "%IMG%.tmp" 2>nul
        echo [切换镜像] 直连超时，正在通过国内加速节点重试...
        curl.exe -fSL --connect-timeout 15 --retry 2 -o "%IMG%.tmp" "https://ghfast.top/https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/download/v1.1.0/yudi-installer.img"
    )
    if errorlevel 1 (
        del /f /q "%IMG%.tmp" 2>nul
        echo [错误] 自动下载失败！请手动从 GitHub Release 下载 yudi-installer.img 放到本脚本同级目录！
        pause
        exit /b 1
    )
    move /y "%IMG%.tmp" "%IMG%" >nul
)

echo 请把小米平板 6 Max 14 关机后按住【音量减 + 电源键】约 8 秒进入橙色 FASTBOOT，
echo 然后用支持数据传输的 USB-C 数据线直连电脑 USB 口...
echo.
:WAIT_DEV
"%FB%" devices 2>nul | findstr /i "fastboot" >nul
if errorlevel 1 (
    if exist "%ADB%" (
        "%ADB%" devices 2>nul | findstr /r /c:"	device$" >nul
        if not errorlevel 1 (
            echo [自动切换] 检测到已开启 USB 调试的平板，正在自动重启进入 Fastboot...
            "%ADB%" reboot bootloader >nul 2>&1
        )
    )
    timeout /t 2 /nobreak >nul
    goto WAIT_DEV
)

echo [已连接] 正在执行防变砖机型与 BL 解锁状态校验...
"%FB%" getvar product 2>&1 | findstr /r /i /c:"product: *yudi" >nul
if errorlevel 1 (
    echo [安全拦截] 机型不是小米平板 6 Max 14 (yudi)，已自动中止！
    pause
    exit /b 1
)
"%FB%" getvar unlocked 2>&1 | findstr /r /i /c:"unlocked: *yes" >nul
if errorlevel 1 (
    echo [安全拦截] 平板尚未解锁 Bootloader (BL锁)，请先解锁 BL！
    pause
    exit /b 1
)
set "SLOT="
for /f "tokens=2 delims=: " %%S in ('^""%FB%" getvar current-slot 2^>^&1 ^| findstr /i "current-slot:"^"') do set "SLOT=%%S"
if /i "%SLOT%"=="a" set "SLOT=a"
if /i "%SLOT%"=="b" set "SLOT=b"
if "%SLOT%"=="a" goto CHECK_SLOT_HEALTH
if "%SLOT%"=="b" goto CHECK_SLOT_HEALTH
goto SKIP_SET_ACTIVE
:CHECK_SLOT_HEALTH
set "SLOT_UNBOOTABLE="
set "SLOT_SUCCESSFUL="
set "SLOT_RETRIES="
for /f "tokens=3 delims=: " %%V in ('^""%FB%" getvar slot-unbootable:%SLOT% 2^>^&1 ^| findstr /i "slot-unbootable:%SLOT%:"^"') do set "SLOT_UNBOOTABLE=%%V"
for /f "tokens=3 delims=: " %%V in ('^""%FB%" getvar slot-successful:%SLOT% 2^>^&1 ^| findstr /i "slot-successful:%SLOT%:"^"') do set "SLOT_SUCCESSFUL=%%V"
for /f "tokens=3 delims=: " %%V in ('^""%FB%" getvar slot-retry-count:%SLOT% 2^>^&1 ^| findstr /i "slot-retry-count:%SLOT%:"^"') do set "SLOT_RETRIES=%%V"
set "NEED_RECOVERY=0"
if /i "%SLOT_UNBOOTABLE%"=="yes" set "NEED_RECOVERY=1"
if /i "%SLOT_SUCCESSFUL%"=="no" if "%SLOT_RETRIES%"=="0" set "NEED_RECOVERY=1"
if "%NEED_RECOVERY%"=="1" "%FB%" set_active %SLOT% >nul 2>&1
:SKIP_SET_ACTIVE

echo [校验通过] yudi + BL 已解锁！正在发送 yudi-installer.img 到平板内存（约 5 秒）...
echo.
"%FB%" boot "%IMG%"
if errorlevel 1 (
    echo [失败] 引导失败，请换主板后置 USB 口或重新进入 Fastboot 后重试。
    pause
    exit /b 1
)

echo.
echo ====================================================================
echo   ✅ 启动成功！请看平板屏幕（约 8~15 秒出现中文触控安装界面）
echo   接下来在平板上：连接 Wi-Fi -> 点击开始 -> 等待自动下载安装即可！
echo ====================================================================
pause
exit /b 0

<p align="center">
  <a href="https://github.com/UniXNU/UniXNU"><img alt="Upstream UniXNU" src="https://img.shields.io/badge/upstream-UniXNU-111111?logo=github&logoColor=white"></a>
  <a href="#支持状态与真实情况"><img alt="Device" src="https://img.shields.io/badge/device-Xiaomi%20Pad%206%20Max%2014%20(yudi)-FF6900"></a>
  <a href="#支持状态与真实情况"><img alt="SoC" src="https://img.shields.io/badge/SoC-Snapdragon%208+%20Gen%201%20(SM8475)-3253DC"></a>
  <a href="#支持状态与真实情况"><img alt="OS" src="https://img.shields.io/badge/OS-macOS%2027.3%2016K%20(26C5035r)-0A84FF"></a>
  <a href="https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/tag/v1.0.1"><img alt="Release" src="https://img.shields.io/badge/release-v1.0.1-238636"></a>
  <a href="#赞赏支持"><img alt="Sponsor" src="https://img.shields.io/badge/sponsor-WeChat-07C160?logo=wechat&logoColor=white"></a>
</p>

# xiaomi-pad6max-macos (`v1.0.1`)

**小米平板 6 Max 14（`yudi` / 骁龙 8+ Gen 1 / SM8475）裸机原生运行 macOS 27.3（`26C5035r`，16 KiB 页，XNU `12377.121.6`）。**

不是虚拟机、不是远程串流：macOS 的 XNU 内核直接驱动平板硬件，支持 14 英寸 2.8K 120 Hz 触控屏、五档 Retina HiDPI、Adreno 730 Metal GPU、8 扬声器、Wi-Fi/蓝牙、磁吸键盘盖以及前置 10-bit 摄像头与原生面容 ID 刷脸解锁。

> **合规与诚实声明：**
> 1. **零专有文件、零个人隐私**：本公开仓库与 GitHub Release 仅发布纯开源代码、开源预构建驱动/内核与一键刷机工具箱，**绝不包含** Apple 系统镜像、小米/高通闭源固件或任何个人账号/隐私数据。
> 2. **全部数据来自真机实测**：下方的「支持状态与真实情况」严格区分 **✅ 已跑通**、**🟡 部分可用/有局限**、**❌ 暂不支持**，不回避待机功耗、快充、视频硬解、外接屏等当前真实短板。

[核心更新 (`v1.0.1`)](#v101-核心更新实机验证) · [支持状态与真实情况](#支持状态与真实情况) · [小白一键刷机指南](docs/INSTALL.md) · [实机截图](#实机截图) · [合规与致谢](#合规与安全声明)

---

## `v1.0.1` 核心更新（实机验证）

相比 `v1.0-ultimate-16k`，本版聚焦 **日常可用性、速度与系统减负**：

1. **原生面容 ID 刷脸解锁（`RecognizeMe-yudi`）**：
   - 基于 Sony IMX596 前摄 + ArcFace CoreML，`Attempt-1` 极速唤醒（`warmup=4f/300ms`），通过持久化 `LaunchAgent` 开机自启，重启不丢失面容配置。
2. **Wi-Fi 3.2× 极速扫描 & 小程序加载提速**：
   - 内核打通 `nw_wifi_scan_frequencies` 定向单信道扫描 + 优化 WMI 驻留参数；`system_profiler SPAirPortDataType` 扫描耗时从 **`6.075 s → 1.87 s`**，单信道自动重连 ~`0.1 s`；默认配置 Wi-Fi IPv6 Link-local 消除 105 ms AAAA 等待（保留 AirDrop 链路本地地址）。
3. **纯净无代码引导 + 根治关机卡死 + VFS 缓存翻倍**：
   - 彻底消除开机顶条/代码闪现与桌面先闪后锁屏；`yudi-powerbtn` 在关机 `SIGTERM` 时自动清理死锁的 `duetexpertd`（日常运行不杀、完整保留 Launchpad），实测 **`0` 次 `shutdown_stall`**。
   - `kern.maxvnodes` 翻倍至 **`131,072`**（开机第 2 分钟已活跃 `82,034` 节点），系统设置冷启从 `2753 ms → 2081 ms`（`-672 ms`）。
4. **Adreno 730 马赛克修复 + 五档 2x Retina HiDPI + Display P3 + 动态底频**：
   - 修复 A730 SIMD32/UCHE 渲染马赛克；内置 `1024×640`～`1920×1200` 五档 2x HiDPI @ 120 Hz 与 Display P3 广色域；GPU 活跃底频提升至 `opp=3 (415 MHz)`，空闲自动回落 `opp=1 (220 MHz)`。
5. **Apple TV (9099) & Apple Music 修复 + 霍尔合盖休眠 + 后台极简清理**：
   - 内核永久保留 `AMPLibraryAgent` 并补全 `vmm-hide`，彻底解决重启后 Apple TV 报 `9099` 错误。
   - 磁吸键盘盖霍尔传感器接入 `ButtonProbe` 合盖熄屏/开盖唤醒；电池默认 5 分钟自动熄屏、插电常亮。
   - 合并/剔除 6 个冗余 `sh`/`bash`/`true` 后台登录项（含内核插件包内 3 个废旧 `org.unixnu.*` plist），「登录项 → 允许在后台运行」精简至仅 **`yudi-init` / `yudi-powerbtn` / `YudiStats` / `RecognizeMe`**；`YudiStats` 空载 CPU 降至 `0.1–0.7%`。
6. **小白无脑一键刷机向导（Windows / macOS / Linux）**：
   - 新增总向导脚本 `00-一键刷机向导`（内置官方 `fastboot`/`adb`、只读机型/BL 锁自检、全新安装 / 15 秒保留数据无损升级 / 临时试玩菜单），零命令行上手，详情见 [**安装与一键刷机指南 (`docs/INSTALL.md`)**](docs/INSTALL.md)。

---

## 支持状态与真实情况

> 严格按 2026-12-28 `stage153-16k-daily-gold` 真机实测填写：✅ = 日常稳定可用，🟡 = 可用但有客观局限，❌ = 暂不支持。

### 系统、存储与性能

| 状态 | 项目 | 实测情况与客观说明 |
| :---: | --- | --- |
| ✅ | **核心与内存** | 骁龙 8+ Gen 1 8 核全开，16 KiB 页模式；12 GB 物理机型受高通 XBL/TZ/PIL 保留区限制，OS 可用物理内存 `9.125 GiB`（`Swapouts = 0`）；`kern.maxvnodes = 131,072` |
| ✅ | **开关机体验** | 纯黑极简启动进度条直达锁屏；已根治 `shutdown_stall` 关机卡死（`0` 份 stall 日志） |
| ✅ | **面容 ID 解锁** | `RecognizeMe-yudi`（`4f/300ms`），开机自启、重启保留已录入人脸与权限 |
| ✅ | **Apple TV / Music** | 内核持久化 `AMPLibraryAgent` + `vmm-hide`，Apple TV 播放正常（不再报 `9099`） |
| 🟡 | **Apple ID / App Store** | 受苹果服务端 Absinthe / FairPlay 硬件校验策略限制，非 Apple 芯片设备登录部分云服务仍可能受限，属社区共性现象 |
| ❌ | **OTA 更新 / FileVault / x86** | 暂不支持系统在线更新、FileVault 磁盘加密与 Rosetta 2 (x86_64) 应用；仅支持原生 `arm64` 应用 |
| ❌ | **Android 双系统共存** | 暂未实现类似一加平板 2 Pro 的分区表级三系统菜单；首次安装写入 `userdata` 会清空原厂数据，随时可用小米官方线刷包无损刷回澎湃 OS |

### 显示、图形与多媒体

| 状态 | 项目 | 实测情况与客观说明 |
| :---: | --- | --- |
| ✅ | **内置屏幕** | 14 英寸 `2880×1800` **真 120 Hz** 硬件直出（`dpu81 err=0`）、五档 2x Retina HiDPI、Display P3 广色域、零刘海占位 |
| ✅ | **Adreno 730 GPU** | `NativeAdrenoMetal V2` (v16 16K) 硬件加速，已修复马赛克；活跃底频 `415 MHz`，空闲回落 `220 MHz` |
| ✅ | **8 扬声器 + 4 麦克风** | Hexagon ADSP + 8× `CS35L43` SmartPA + 4× DMIC + `ShengAudio.driver` CoreAudio 全双工收放 |
| ✅ | **前置摄像头** | Sony IMX596 10-bit RAW10 -> 3×3 CCM 彩色 ISP -> 虚拟 UVC，Photo Booth / Face ID 实测 **`30 fps`**，与 CDSP NPU 零冲突共存 |
| 🟡 | **视频播放与解码** | 网页与本地视频通过软件 VideoToolbox 在 120 Hz 流畅播放；高通 Venus VPU 2.0 硬件编解码闭环尚未完全打通 |
| ❌ | **USB-C 外接显示器** | DP Alt-Mode 外接视频输出暂未适配 |

### 输入、连接与电源

| 状态 | 项目 | 实测情况与客观说明 |
| :---: | --- | --- |
| ✅ | **Wi-Fi (WCN6855)** | 5 GHz 开机自连，全信道扫描 **`1.87 s`**，定向重连 ~`0.1 s`，实测下载 `127.8 Mbps` / 上传 `104.0 Mbps` |
| ✅ | **蓝牙 (WCN6855)** | 3.2 Mbps HCI，原生识别 `State: On`，支持 A2DP 音频 / HID 键鼠 / GATT |
| ✅ | **触控屏与实体按键** | NT36532 精准触控；音量+/音量-/电源键 PDC v2.7 轮询零冲突，支持电源键短按熄屏/唤醒 |
| ✅ | **传感器与 NPU** | SLPI 光感（自动亮度）+ 重力（自动旋转）；Hexagon v69 CDSP NPU（`FastRPC 2.9–3.7 ms`，1 MiB 零拷贝 SMMU Tensor） |
| 🟡 | **磁吸键盘 & 触控板** | 键盘输入与霍尔合盖休眠/开盖唤醒正常；触控板原生多指手势仍在持续调优；手写笔压感暂未适配 |
| 🟡 | **待机功耗与休眠** | 当前为轻量锁屏息屏待机（电池默认 5 分钟熄屏 + GPU 降频至 220 MHz），尚未实现 SoC 深度断电 S3 休眠，隔夜长待机耗电高于深度睡眠方案，长时间不用建议直接关机 |
| 🟡 | **电池与快充** | PMIC GLINK 实时电量/电压/电流/温度遥测完整；小米私有 67W MiPPS 快充握手尚未完全接管，充电功率受默认 USB PD 协商限制（暂未达稳定 40W） |
| 🟡 | **定位服务 (CoreLocation)** | 非官方设备缺乏 Apple Wi-Fi 定位票据，依赖精确系统定位的第三方应用仍受限 |

---

## 小白安装与无损升级

请阅读完整的新手向导：[**安装、一键刷机与恢复指南 (`docs/INSTALL.md`)**](docs/INSTALL.md)

- **公开 GitHub Release [`v1.0.1`](https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/tag/v1.0.1)** 提供：
  - `yudi-oneclick-flasher-v1.0.1.zip`（Windows / macOS / Linux 总向导 + 官方 `fastboot` + `YudiStats` + `ShengAudio` + `yudi-powerbtn` + `yudi-init`）
  - `yudi-prebuilt-kernel-v1.0.1.tar.zst`（纯开源 Stage 153 内核 Mach-O）
  - `yudi-prebuilt-boot-v1.0.1.tar.gz`（纯开源 16K DarwinBoot UEFI + 128K-vnode ADT）
  - `yudi-prebuilt-userland-v1.0.1.tar.gz`（纯开源 `NativeAdrenoMetal` v16 + 工具集）
  - `yudi-faceid-arm64-v1.0.1.tar.gz`（开源 `RecognizeMe-yudi` 面容 ID）
- 准备好合法本地镜像放入 `images/` 后，双击 **`00-Windows一键刷机向导(小白双击这个).bat`** 或 **`00-macOS一键刷机向导(小白双击这个).command`**，全程菜单数字选择、防变砖硬件自检，小白也能直接刷入与 15 秒保留数据无损升级。

> 与 [onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos) 的差异说明：该项目在平板端内置了联网直连 Apple 服务器下载组装的图形化 `installer.img`；本项目目前采用电脑端 `00-一键刷机向导` 自动写入 `userdata` + `boot`（≤ 192 MiB）的架构，后续将探索把端侧在线组装器引入 `yudi`。

---

## 实机截图

| UniXNU 16K UEFI 引导 | 桌面 + 虚拟键盘 + YudiStats |
| :---: | :---: |
| <img src="docs/assets/yudi_01_unixnu_boot.jpg" alt="UniXNU 16K Boot" width="410"> | <img src="docs/assets/yudi_02_desktop_virtual_kb.jpg" alt="macOS 27.3 Desktop and Virtual Keyboard" width="410"> |
| **2880×1800 五档 Retina HiDPI 设置** | **Adreno 730 NativeMetal + 磁吸键盘** |
| <img src="docs/assets/yudi_03_display_settings.jpg" alt="Display Retina HiDPI Settings" width="410"> | <img src="docs/assets/yudi_04_metal_gpu_testufo.jpg" alt="Adreno 730 NativeMetal Safari TestUFO" width="410"> |

<p align="center">
  <img src="docs/assets/yudi_05_yudistats_telemetry.jpg" alt="YudiStats Live Hardware Telemetry" width="540">
</p>

---

## 快速自检（Python 3.9+，零第三方依赖）

```sh
python3 -m unittest discover -s tests -t . -v
```

---

## 合规与安全声明

- **Pure Source / Zero Proprietary Blobs**：本仓库与公开 Release 严格排除 Apple macOS 系统文件（IPSW / DMG / `.aea` / `userdata-root.img` / 预链接 `kernel.macho` / `trustcache`）、小米/高通/联咏/Nanosic 闭源固件、本机序列号、SSH 私钥与任何个人隐私信息。
- **Bring Your Own Files**：所有构建与打包脚本均要求用户自行提供合法获取的本地系统文件，并仅做完整性校验。
- **Security Intact（安全红线）**：绝不弱化或禁用 Code Signing / AMFI / SIP / APFS Seal（禁止 `cs_enforcement_disable`、`amfi_get_out_of_my_way`、`CONFIG_XNU_NATIVE_AES`）。详见 [NOTICE](NOTICE)。

---

## 致谢

本项目深度受益于以下开源项目与社区探索：

- [UniXNU](https://github.com/UniXNU/UniXNU) 及 [UniXNU-sheng](https://github.com/UniXNU/UniXNU-sheng) 核心团队
- [onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos) 在文档透明度、模块化架构与用户引导上的开源范式
- [RecognizeMe-piano](https://github.com/mccding/RecognizeMe-piano) 在非 Apple 芯片 macOS 面容解锁上的开源工作
- [unixnu-huanmeng](https://github.com/zus12873/unixnu-huanmeng)、[macOS-DroidVM](https://github.com/Droid-VM/macOS-DroidVM) 与 [CrossDarwin](https://github.com/CrossDarwin) 社区

---

## 赞赏支持

如果本项目对你的 ARM64 / Qualcomm 移植探索有所帮助，欢迎扫码请我喝杯咖啡。

<p align="left">
  <img src="docs/assets/wechat_sponsor.jpg" alt="微信赞赏码" width="260">
</p>

## 许可证

本仓原创脚本、工具、配置与文档采用 [MIT 许可证](LICENSE)；内核驱动与 UEFI 衍生代码采用 `BSD-2-Clause-Patent`，完整第三方归属见 [NOTICE](NOTICE)。

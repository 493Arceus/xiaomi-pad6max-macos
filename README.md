<p align="center">
  <a href="https://github.com/UniXNU/UniXNU"><img alt="Upstream UniXNU" src="https://img.shields.io/badge/upstream-UniXNU-111111?logo=github&logoColor=white"></a>
  <a href="#支持状态与真实情况"><img alt="Device" src="https://img.shields.io/badge/device-Xiaomi%20Pad%206%20Max%2014%20(yudi)-FF6900"></a>
  <a href="#支持状态与真实情况"><img alt="SoC" src="https://img.shields.io/badge/SoC-Snapdragon%208+%20Gen%201%20(SM8475)-3253DC"></a>
  <a href="#支持状态与真实情况"><img alt="OS" src="https://img.shields.io/badge/OS-macOS%2027.3%2016K%20(26C5035r)-0A84FF"></a>
  <a href="https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/tag/v1.0.2"><img alt="Release" src="https://img.shields.io/badge/release-v1.0.2-238636"></a>
  <a href="#赞赏支持"><img alt="Sponsor" src="https://img.shields.io/badge/sponsor-WeChat-07C160?logo=wechat&logoColor=white"></a>
</p>

# xiaomi-pad6max-macos (`v1.0.2`)

> [!WARNING]
> **【暂停刷入公告】当前 `v1.0.2` 平板端一键在线安装器存在已知问题（全新安装后引导重启循环 / 首次登录卡在管理员授权弹窗），正在加急修复与实机全量验证中，暂时请勿使用 `v1.0.2` 一键刷入！**
> 修复版（`v1.1.0`：已修复 `VROOTKEY`/`SHNGROOT v2` 重启循环、支持无键盘自动直进桌面与触控虚拟键盘、集成 `TurnipMetal A730`）将在全量实机冒烟测试通过后正式发布，请耐心等待。

**小米平板 6 Max 14（`yudi` / 骁龙 8+ Gen 1 / SM8475）裸机原生运行 macOS 27.3（`26C5035r`，16 KiB 页，XNU `12377.121.6`）。**

不是虚拟机、不是远程串流：macOS 的 XNU 内核直接驱动平板硬件，支持 14 英寸 2.8K 120 Hz 触控屏、五档 Retina HiDPI、Adreno 730 Metal GPU、8 扬声器、Wi-Fi/蓝牙、磁吸键盘盖以及前置 10-bit 摄像头与原生面容 ID 刷脸解锁。

> **合规与诚实声明：**
> 1. **纯 GitHub 零编译安装、零专有文件、零个人隐私**：本公开仓库与 GitHub Release 仅发布纯开源代码、平板端在线安装器 `yudi-installer.img` 与开源预构建件，**绝不包含** Apple 系统镜像、小米/高通闭源固件或任何个人账号/隐私数据。
> 2. **全部数据来自真机实测**：下方的「支持状态与真实情况」严格区分 **✅ 已跑通**、**🟡 部分可用/有局限**、**❌ 暂不支持**，不回避待机功耗、快充、多内存 SKU、视频硬解、外接屏等当前真实短板。

[核心更新 (`v1.0.2`)](#v102-核心更新纯-github-零编译平板端在线安装器) · [支持状态与真实情况](#支持状态与真实情况) · [小白一键刷机指南](docs/INSTALL.md) · [实机截图](#实机截图) · [合规与致谢](#合规与安全声明)

---

## `v1.0.2` 核心更新（纯 GitHub 零编译平板端在线安装器）

- **对标 [onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos) 的平板端图形化触控安装器（`yudi-installer.img`）**：
  - 电脑只需下载 [`yudi-installer-launcher-v1.0.2.zip`](https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/tag/v1.0.2) 双击运行（自动校验 `product=yudi` + `unlocked=yes`，仅 2 秒纯内存启动 `fastboot boot yudi-installer.img`，**零编译、零 Python、零命令行**）。
  - 平板点亮原生 **`2880×1800` 中文 LVGL 9.6.1 触控安装界面**（实机跑通 UFS 3.1 @ 300 MHz + NT36532 触控 + SM8475 PCIe0 WCN6855 `hw2.1` 2.4G/5G Wi-Fi）：在平板上直接连 Wi-Fi（支持 HTTP 代理），从 Apple 官方服务器直拉 `macOS 27.3 (26C5035r)`，从平板自身只读分区提取合法固件与 DTB，就地完成 `apple_aea` 解密、`vroot_fast` 哈希签名、`UniXNU/XnuPrelink` 链接与写入；已装机用户自动支持 **保留数据无损更新**。
- **单固件多内存动态 UEFI 适配（8 GB / 12 GB / 16 GB）**：
  - 移除原 `SILICIUM_UEFI` 静态硬编码的 12 GB 高内存表，新增 `PongBootMemoryDxe` 启动期实时解析高通 ABL FDT `/memory` 并扣除 `/reserved-memory`、动态注册 64 KiB 对齐干净 DRAM + `DarwinBoot` 动态高窗（支持至 16 GiB）；**12 GB 实机已验证通过**（Linux 安装器可用 `9.54 GiB`，比静态表多出 `+324 MiB`），8 GB / 16 GB 由同一份固件动态适配（详见下方状态表）。
- **内置 `v1.0.1` 全部实机优化**：原生面容 ID（`RecognizeMe-yudi`）、Wi-Fi 3.2× 极速扫描（`1.87 s`）、纯净无代码引导与 `0` 次 `shutdown_stall`、`kern.maxvnodes=131,072`、A730 马赛克修复 + 五档 2x HiDPI + Display P3、Apple TV 9099 修复、霍尔合盖休眠与极简登录项。

## `v1.0.1` 底层与日用优化摘要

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
| ✅ | **核心与内存** | 骁龙 8+ Gen 1 8 核全开，16 KiB 页模式；**12 GB 机型**实机满血跑通（动态多内存 UEFI `SILICIUM_UEFI_yudi_darwinboot_multiram_16k.fd`，`Swapouts = 0`）；`kern.maxvnodes = 131,072` |
| 🟡 | **多内存版本适配** | 单份动态 FDT UEFI 固件自动按高通 ABL `/memory` 扩展高内存（`DarwinBoot` 动态高窗最高支持 16 GiB）：**12 GB** ✅ 实机验证通过；**8 GB / 16 GB** 🟡 架构已动态适配（作者仅持 12 GB 真机，暂未手测 8 GB / 16 GB 物理机，欢迎先纯内存启动验证反馈） |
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

## 小白零编译一键安装与无损升级

请阅读完整的新手向导：[**安装、一键刷机与恢复指南 (`docs/INSTALL.md`)**](docs/INSTALL.md)

- **公开 GitHub Release [`v1.0.2`](https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/tag/v1.0.2)** 提供：
  - **`yudi-installer-launcher-v1.0.2.zip`**（Windows / macOS / Linux 小白双击启动包，内置官方 `fastboot` 并支持自动拉取 `yudi-installer.img`）
  - **`yudi-installer.img`**（纯开源平板端 `2880×1800` 中文触控在线安装器：Wi-Fi 直连 Apple 官方 CDN 下载组装，支持全新安装与保留数据更新）
  - **`yudi-prebuilt-kernel-v1.0.1.tar.zst`** / **`yudi-prebuilt-boot-v1.0.2.tar.gz`**（多内存动态 UEFI + 干净基础 ADT）/ **`yudi-prebuilt-userland-v1.0.2.tar.gz`**（纯开源预构建件，由平板端安装器自动按 SHA-256 校验拉取）
  - **`yudi-faceid-arm64-v1.0.1.tar.gz`**（开源 `RecognizeMe-yudi` 面容 ID）
- 仅需解压启动包、平板进 Fastboot、双击 **`00-Windows一键启动平板在线安装器(小白双击这个).bat`** 或 **`00-macOS一键启动平板在线安装器(小白双击这个).command`**，余下全在平板触控屏完成。

---

## 实机截图

| 平板端 2880×1800 在线触控安装器 | 桌面 + 虚拟键盘 + YudiStats |
| :---: | :---: |
| <img src="docs/assets/yudi_06_on_tablet_installer.jpg" alt="On-Tablet 2880x1800 LVGL Installer" width="410"> | <img src="docs/assets/yudi_02_desktop_virtual_kb.jpg" alt="macOS 27.3 Desktop and Virtual Keyboard" width="410"> |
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

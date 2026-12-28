# 小米平板 6 Max 14 (`yudi`) — 小白零基础一键安装、升级与恢复指南 (`v1.0.1`)

> [!CAUTION]
> **首次全新安装会清空平板上现有的 Android 数据！** 请务必提前备份照片、聊天记录与重要文件。
> 脚本内置硬件防变砖门禁：**绝不触碰** `persist` / 基带 / `devinfo` / `vbmeta`，**绝不回锁 Bootloader**，随时可用小米官方线刷包无损刷回澎湃 OS。

---

## 一、刷机前准备（仅需确认 3 点）

| 项目 | 要求 |
| --- | --- |
| **平板型号** | **小米平板 6 Max 14**（代号 `yudi`，仅支持本机型，脚本会自动拦截误插的其他机型） |
| **Bootloader (BL 锁)** | **必须已解锁**（`fastboot getvar unlocked` 为 `yes`） |
| **电脑与数据线** | Windows / macOS / Linux 均可；使用**支持数据传输的 USB-C 线直连主板 USB 口**（避免仅充电线或廉价扩展坞）；平板电量建议 ≥ 40% |

---

## 二、获取刷机包与镜像说明（纯净合规说明）

本工程分为两层组件：

1. **公开 GitHub Release [`v1.0.1`](https://github.com/a414339491-source/xiaomi-pad6max-macos/releases/tag/v1.0.1)**（100% 纯开源、零个人隐私、合规不含 Apple 专有系统文件）：
   - **`yudi-oneclick-flasher-v1.0.1.zip`**：Windows / macOS / Linux 小白一键刷机总向导（内置官方 `fastboot`/`adb`、防变砖门禁与装后优化工具）
   - **`yudi-prebuilt-kernel-v1.0.1.tar.zst`**：纯开源 Stage 153 16K 内核 Mach-O
   - **`yudi-prebuilt-boot-v1.0.1.tar.gz`**：纯开源 16K DarwinBoot UEFI + BootShim + 128K-vnode ADT
   - **`yudi-prebuilt-userland-v1.0.1.tar.gz`**：纯开源 `NativeAdrenoMetal` v16 GPU 插件 + `YudiStats.app` + `ShengAudio.driver` + `yudi-powerbtn` + `yudi-init`
   - **`yudi-faceid-arm64-v1.0.1.tar.gz`**：开源 `RecognizeMe-yudi` 面容 ID 应用与偏好设置面板
2. **本地组装待刷镜像**（按 [REBUILD_AND_RESTORE.md](REBUILD_AND_RESTORE.md) 结合合法获取的 macOS 27.3 `26C5035r` 系统文件本地生成，放入刷机包 `images/` 目录）：
   - `images/userdata-root.img`（出厂纯净 `SHNGROOT v2`，仅首次全新安装需要，零个人数据）
   - `images/boot-yudi-macos.img`（≤ 192 MiB 引导镜像，支持永久写入与临时内存试玩）

---

## 三、小白 3 步无脑刷入（零命令行）

### 第 1 步：完整解压并打开总向导
1. 将刷机包压缩文件**完整解压**到硬盘目录（**不要**在压缩软件窗口里直接双击）。
2. 双击对应系统的总向导：
   - **Windows**：双击 **`00-Windows一键刷机向导(小白双击这个).bat`**（纯原生批处理 + 内置 `fastboot.exe`，**无需装 Python**）
   - **macOS**：双击 **`00-macOS一键刷机向导(小白双击这个).command`**（首次若提示未验证开发者：按住 `Control` 点击 -> 打开 -> 仍要打开）
   - **Linux**：终端运行 `./flash-linux.sh`

### 第 2 步：让平板进入 Fastboot 并连接电脑
- 平板关机 -> 同时按住 **【音量减 + 电源键】** 约 8 秒，直到屏幕出现橙色 `FASTBOOT` 字样后松手，插上 USB-C 数据线。
- （如果你在安卓下打开了 USB 调试，或在 macOS 下用 Mac 连线，脚本会自动把平板重启进 Fastboot，连按键都不用按。）

### 第 3 步：按菜单数字选择操作
- 建议先输入 **`5`** 做一次只读连接/机型/BL 锁自检（确认 `product=yudi`、`unlocked=yes`、`is-userspace=no`）。
- **首次全新安装**：输入 **`1`** -> 5 秒倒计时后全自动校验并写入 `userdata`（约 3–8 分钟）+ `boot`（约 10 秒）-> 自动重启进入 macOS 27.3！
- **老用户无损升级**：将新版 `boot-yudi-macos.img` 放进 `update/`（或直接解压新版轻量升级包），输入 **`2`** -> 约 15 秒仅更新 `boot` 并重启，**100% 保留你的全部应用、文件、Wi-Fi 与系统设置**。
- **仅临时试玩**：输入 **`3`** -> `fastboot boot` 内存启动，不改写原厂任何分区，重启即恢复。

---

## 四、首次进入桌面后的一键优化 & 面容 ID 配置

纯净版镜像首次开机自动进入出厂默认账户 `yudi`（零个人数据）。建议在桌面完成以下 2 步：

1. **修改个人登录密码**：打开 `系统设置 → 用户与群组`，设置你自己的开机密码。
2. **一键安装面容 ID + 日用省电/流畅优化**（约 10 秒）：
   将刷机包 `extras/yudi-faceid-arm64/`（或 Release 的 `yudi-faceid-arm64-v1.0.1.tar.gz` + `install_yudi_faceid_and_tune.sh`）拷到平板任意目录，在平板终端执行：
   ```bash
   sudo bash install_yudi_faceid_and_tune.sh
   ```
   该脚本会自动完成：
   - 安装 `RecognizeMe.app` 与 `系统设置 → 面容 ID` 面板，并配置开机自启 `LaunchAgent`；
   - 关闭自动登录（开机直达纯净锁屏界面），关闭动态 4K 壁纸黑屏，配置电池 5 分钟自动熄屏、Wi-Fi IPv6 Link-local 提速、统一 `yudi-init` 与 `yudi-powerbtn`；
   - 按屏幕提示在 `系统设置 → 隐私与安全性` 允许相机与「系统与 App 保护覆盖」权限后，在 `系统设置 → 面容 ID` 录入人脸即可刷脸秒解。

---

## 五、常见问题与无损恢复原厂澎湃 OS

| 问题 | 解决方法 |
| --- | --- |
| **Windows 一直停在「等待平板连接」** | 换确认支持数据传输的 USB-C 线直连主机后置口；打开 `Windows 设置 → Windows 更新 → 高级选项 → 可选更新 → 驱动程序更新` 安装 Android Fastboot 驱动（或安装小米 MiFlash 驱动）。 |
| **Windows 刷 `userdata` 画面不动** | 如果鼠标误点进黑框触发了「快速编辑暂停」，按一下键盘**回车键**即可继续；16.4 GB 正常需要 3–8 分钟。 |
| **升级后想回退旧内核** | 把 `backup/boot-previous.img` 复制进 `update/`，在向导里选 **`2`** 即可 15 秒无损回退。 |
| **想彻底刷回原厂小米澎湃 OS** | 下载小米平板 6 Max 14 官方线刷包，用小米 MiFlash 选 **「全部删除」**（**切勿选「全部删除并 Lock」**除非你确定要回锁 BL）线刷即可完整恢复，绝不变砖。 |

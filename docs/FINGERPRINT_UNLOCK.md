# 小米平板 6 Max 14（yudi）内置指纹 / Touch ID 说明

本文只记录仓库内可核对的硬件与软件边界。未在真机跑通的匹配、录入、锁屏解锁一律视为未完成。

## 硬件结论

- 传感器：Goodix，`compatible = "goodix,fingerprint"`（stock runtime DTB `yudi.dts`，固件 `V816.0.8.0.UMHCNXM`）。
- 供电：`l9c_vdd-supply = <&L9C>`，RPMh 资源名 `ldoc9`，3.3 V（SM8475 RSC v2.7 Active TCS 4）。
- IRQ / RESET：TLMM GPIO 40 / 41（16K 页对齐 MMIO 映射，RESET 先清零后使能 OE）。
- SPI：QUP SE10 `@0xa88000`（GPIO 36–39，`g_spi_device_id=10`）与 SE8 `@0xa80000`（GPIO 28–31）在 stock DTB 中均 `status = "disabled"`，由 TrustZone 保留；EL1 XNU 不直接操作 SPI，所有采图与匹配均运行在设备自带 `modem_a` 分区签名的 `image/gfyudi.mdt` + `b00..b08`（`5,799,544 B`，`V00.04.06.26`）QSEE TA 内。
- 本仓库**不分发、不内嵌**任何闭源 TA 固件；内核在 `fingerprint=1` 时从设备本地 UFS `modem_a` 实时重组加载 `modem:gfyudi`。

Pad 6S Pro（sheng）走的是 **FPC1020 + `fpcsheng.mbn`**，与 yudi 不是同一套传感器/TA，禁止把 sheng 的 FPC 协议套到 yudi。

## 已内置、可编译的层

1. 内核 `YudiFingerprintProbe`（`fingerprint=1` 显式启用，默认关闭）：
   - 上电、复位、观察 GPIO 40 IRQ，并通过 `QTEE SMCInvoke + SHMBridge + CAppLoader (UID 122)` 加载 `modem:gfyudi`（加载期间使用临时 `6.25 MiB` `LOAD_BUF` DMA，加载完毕立即 `SHM_DELETE` 并释放；常驻命令缓冲为严格 `< 4 GiB` 的 `384 KiB` DMA）。
   - 注册 UFS RPMB（`0x2000`）与 GPFS/FTS（`0x5000`）CBO 监听器，静态 `.data + .bss < 2,048 B`。
   - 探测完成后发布 `/arm-io/mesa`（可通过 `fingerprint-mesa=0` 关闭），注册特权控制 `org.unixnu.fingerprint`，并通过只读 `sysctl kern.yudi_fingerprint` 导出状态。
   - 通过 `YUDI_FP_CTL_ACM_MATCH` / `yudi_fp_consume_acm_match`（15 s TTL、一次性消费、禁止解锁冷启动锁定态 keybag）与 `AppleKeyStoreState` (`sel=9`/`sel=42`) 对接。
2. 用户态 `yudi-biometricd`（`BiometricKitXPCServer` + `yudi_goodix_bridge.c`）：
   - 实现 `DETECT_SENSOR (1000)`、`TEST_SET_CONFIG (1059)`、`INIT (1001)`、`INIT_FINISHED (1005)`、`SET_ACTIVE_GROUP (1014)`、`ENUMERATE (1015)`、`PRE_ENROLL (1006)`、`ENROLL (1007)`、`IRQ (1016, 0x50000 B 多步状态机)`、`SAVE (1012)`、`POST_ENROLL (1008)`、`AUTHENTICATE (1010)`、`CANCEL (1009)`、`REMOVE (1013)` 及 `/private/var/db/unixnu_goodix_fts/` FTS 同步。
   - 严格通过 `yudi_fp_match_accepted()` 校验匹配结果，**不会**把 IRQ 边沿当成匹配成功。

默认启动参数不打开 `fingerprint=1`。可通过 `sysctl kern.yudi_fingerprint` 查看当前状态，或在真机测试时追加 `fingerprint=1`（以及可选的 `fingerprint-mesa=0` 以抑制 `/arm-io/mesa` 节点发布）。

## 待真机（400eef14）实测验证项

- 真机 `fingerprint=1` 启动后确认 `sysctl kern.yudi_fingerprint` 报告 `stage=4`、`qsee>=7`、`fw=5799544`、`ver=V00.04.06.26`。
- 确认 SM8475 `tz.img` 下 `qsee_fts_*` 回调服务 ID（`0x5000` GPFS / `0x2000` RPMB）与 QUP SE10 时钟/权限。
- 确认 `yudi-biometricd` 在 `/usr/libexec/biometrickitd` 下完成录入、重启持久化与锁屏/系统设置 Touch ID 验证。

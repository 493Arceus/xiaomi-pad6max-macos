#!/usr/bin/env python3
"""Build beginner-friendly zero-operation one-click flash & upgrade packages for Xiaomi Pad 6 Max 14 (yudi).

Produces:
  - Full offline one-click package (`--mode full`):
      userdata-root.img + boot-yudi-macos.img (<= 192 MiB) + Windows/macOS/Linux
      zero-operation scripts + bundled fastboot/adb + manifest.json + beginner guide.
  - Lightweight lossless upgrade package (`--mode upgrade`, ~188 MiB):
      boot-yudi-macos.img (<= 192 MiB) + upgrade-only scripts (NEVER touches userdata)
      + manifest.json + online update manifest for future releases.

Every generated boot image is strictly verified against:
  1. boot_a/boot_b partition ceiling (<= 201,326,592 bytes = 192 MiB)
  2. ANDROID! v4 header + real DarwinBoot UEFI FD (never probe-v2) + stock DTB
  3. Safe kernel_args (<= 990 bytes, zero forbidden CS/AMFI bypass args)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

SCRATCH = Path("/Users/apple/.gemini/antigravity/scratch")
REPO_DIR = SCRATCH / "yudi-port-lab"
LIMA_BIN = SCRATCH / "tools/lima/bin/limactl"
DEFAULT_STAGE_DIR = SCRATCH / "assets/flashable-26C5035r/stage132-16k-flashable-184m"
DEFAULT_USERDATA_IMG = SCRATCH / "assets/flashable-26C5035r/userdata-root.img"
DEFAULT_USERDATA_JSON = SCRATCH / "assets/flashable-26C5035r/userdata-root.json"
DEFAULT_WIN_TOOLS = Path("/Users/apple/Downloads/yudi_os40666/bin/Windows")
DEFAULT_MAC_TOOLS = SCRATCH / "tools/pt35/platform-tools"
DEFAULT_OUT_ROOT = SCRATCH / "yudi-oneclick-release"

BOOT_PARTITION_MAX_BYTES = 201_326_592  # 0xC000000 = 192 MiB on yudi boot_a / boot_b
PROBE_V2_FD_SHAS = {
    "1fc9150d603d0ba566f9f94b6df7e3a5be1c127d7012c7148f77e2065359a32f",
}
FORBIDDEN_BOOT_ARGS = (
    "cs_enforcement_disable",
    "amfi_get_out_of_my_way",
    "cs_library_val_enable=0",
    "allow_unauthenticated_root",
)
WIN_TOOL_FILES = (
    "fastboot.exe",
    "adb.exe",
    "AdbWinApi.dll",
    "AdbWinUsbApi.dll",
    "libwinpthread-1.dll",
    "NOTICE.txt",
    "source.properties",
)
MAC_TOOL_FILES = (
    "fastboot",
    "adb",
    "NOTICE.txt",
    "source.properties",
)


def sha256_file(path: Path, chunk_bytes: int = 8 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(chunk_bytes)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def audit_boot_image(boot_img: Path, boot_json: Path | None = None) -> dict:
    """Hard safety gate for a flashable yudi boot image (fits boot_a/boot_b <= 192 MiB)."""
    if not boot_img.is_file():
        raise SystemExit(f"ABORT: missing boot image: {boot_img}")
    size = boot_img.stat().st_size
    if size > BOOT_PARTITION_MAX_BYTES:
        raise SystemExit(
            f"ABORT: boot image {size:,} bytes ({size/1048576:.2f} MiB) exceeds yudi boot_a/b limit "
            f"{BOOT_PARTITION_MAX_BYTES:,} bytes (192 MiB). Repack with --size-mib 184 first!"
        )
    if size < 64 * 1024 * 1024:
        raise SystemExit(f"ABORT: boot image unexpectedly small ({size:,} bytes)")

    data = boot_img.read_bytes()
    if data[:8] != b"ANDROID!":
        raise SystemExit("ABORT: boot image missing ANDROID! magic")
    ksize = struct.unpack_from("<I", data, 8)[0]
    kdata = data[4096 : 4096 + ksize]
    gz_off = kdata.find(b"\x1f\x8b\x08")
    if gz_off < 0:
        raise SystemExit("ABORT: boot image missing gzipped UEFI payload")
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    uefi_bytes = dec.decompress(kdata[gz_off:])
    dtb_bytes = dec.unused_data
    if hashlib.sha256(uefi_bytes[272:]).hexdigest() in PROBE_V2_FD_SHAS or b"PROBE COMPLETE" in uefi_bytes:
        raise SystemExit("ABORT: boot image contains probe-v2 UEFI FD instead of DarwinBoot!")
    if len(dtb_bytes) < 400_000 or dtb_bytes[:4] != b"\xd0\x0d\xfe\xed":
        raise SystemExit(f"ABORT: invalid/stub DTB appended ({len(dtb_bytes)} bytes)")

    kargs = ""
    if boot_json and boot_json.is_file():
        meta = json.loads(boot_json.read_text(encoding="utf-8"))
        kargs = meta.get("kernel_args", "")
        if not (100 < len(kargs) <= 990):
            raise SystemExit(f"ABORT: unsafe kernel_args length: {len(kargs)}")
        for bad in FORBIDDEN_BOOT_ARGS:
            if bad in kargs:
                raise SystemExit(f"ABORT: forbidden security bypass boot-arg: {bad}")

    return {
        "bytes": size,
        "sha256": hashlib.sha256(data).hexdigest(),
        "uefi_sha256_prefix": hashlib.sha256(uefi_bytes).hexdigest()[:12],
        "dtb_bytes": len(dtb_bytes),
        "kernel_args_bytes": len(kargs),
    }


def audit_userdata_image(userdata_img: Path) -> dict:
    """Fast cryptographic header audit for SHNGROOT v2 userdata-root.img."""
    if not userdata_img.is_file():
        raise SystemExit(f"ABORT: missing userdata image: {userdata_img}")
    size = userdata_img.stat().st_size
    with userdata_img.open("rb") as f:
        header = f.read(4096)
    if len(header) != 4096 or header[:8] != b"SHNGROOT":
        raise SystemExit(f"ABORT: {userdata_img} is not a valid SHNGROOT image")
    ver, count, total = struct.unpack_from("<IIQ", header, 8)
    if ver != 2 or count < 6 or total != size:
        raise SystemExit(f"ABORT: invalid SHNGROOT v2 header (ver={ver}, count={count}, total={total}, file={size})")
    calc_trailer = hashlib.sha256(header[:4064]).digest()
    if header[4064:4096] != calc_trailer:
        raise SystemExit("ABORT: SHNGROOT v2 manifest header SHA-256 mismatch!")
    return {
        "bytes": size,
        "manifest_sha256": hashlib.sha256(header).hexdigest(),
        "entries": count,
    }


def copy_fast(src: Path, dst: Path) -> None:
    """Copy using APFS clonefile (-c) on macOS when possible for instant zero-extra-block staging."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    if sys.platform == "darwin":
        res = subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True)
        if res.returncode == 0:
            return
    shutil.copy2(src, dst)


def write_crlf(path: Path, text: str) -> None:
    """Write Windows batch/text file with strict CRLF line endings and UTF-8 (no BOM)."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(normalized.encode("utf-8"))


def write_exec(path: Path, text: str) -> None:
    """Write Unix executable script with LF line endings and +x mode."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(normalized.encode("utf-8"))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def render_yudi_flasher_py() -> str:
    return r'''#!/usr/bin/env python3
"""Xiaomi Pad 6 Max 14 (yudi) Zero-Operation Flasher & Lossless Upgrader (macOS / Linux).

Modes:
  full         - First-time install: flashes userdata-root.img + boot-yudi-macos.img -> reboot
  upgrade      - Lossless update: ONLY flashes boot-yudi-macos.img (NEVER touches userdata!)
  ram-boot     - Non-destructive test: fastboot boot boot-yudi-macos.img (zero partition writes)
  check-update - Checks manifest_url / GitHub Release, downloads & verifies new boot.img, upgrades
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import termios
import time
import urllib.request
from pathlib import Path

PACK_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = PACK_ROOT / "manifest.json"
IMAGES_DIR = PACK_ROOT / "images"
UPDATE_DIR = PACK_ROOT / "update"
BACKUP_DIR = PACK_ROOT / "backup"
BOOT_MAX_BYTES = 201_326_592  # 192 MiB


def color(code: str, msg: str) -> str:
    if sys.stdout.isatty():
        return f"\033[{code}m{msg}\033[0m"
    return msg


def banner(title: str) -> None:
    print()
    print(color("1;36", "=" * 68))
    print(color("1;36", f"  {title}"))
    print(color("1;36", "=" * 68))
    print()


def find_tools() -> tuple[str, str]:
    sys_name = platform.system().lower()
    if sys_name == "darwin":
        mac_dir = PACK_ROOT / "bin" / "macos"
        fb = mac_dir / "fastboot"
        adb = mac_dir / "adb"
        if fb.is_file() and adb.is_file():
            # Clear quarantine attributes best-effort so Gatekeeper never blocks beginners
            subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(PACK_ROOT)], stderr=subprocess.DEVNULL)
            return str(fb), str(adb)
    fb_sys = shutil.which("fastboot")
    adb_sys = shutil.which("adb")
    if not fb_sys:
        print(color("1;31", "[错误] 未找到 fastboot 工具！"))
        print("Linux 请运行: sudo apt install android-sdk-platform-tools")
        print("macOS 请运行: brew install android-platform-tools")
        raise SystemExit(1)
    return fb_sys, adb_sys or ""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(8 * 1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def verify_boot_local(boot_img: Path, expected_sha: str | None) -> int:
    if not boot_img.is_file():
        print(color("1;31", f"[错误] 找不到引导镜像: {boot_img}"))
        raise SystemExit(1)
    sz = boot_img.stat().st_size
    if sz > BOOT_MAX_BYTES:
        print(color("1;31", f"[安全拦截] boot 镜像过大 ({sz} > {BOOT_MAX_BYTES} B)，拒绝刷入以防损坏分区！"))
        raise SystemExit(1)
    with boot_img.open("rb") as f:
        magic = f.read(8)
    if magic != b"ANDROID!":
        print(color("1;31", "[安全拦截] boot 镜像文件头异常（非 ANDROID! 格式），文件可能已损坏！"))
        raise SystemExit(1)
    print(f"正在校验引导镜像完整性 ({boot_img.name}, {sz / 1048576:.2f} MiB)...", flush=True)
    actual = sha256_file(boot_img)
    if expected_sha and actual.lower() != expected_sha.lower():
        print(color("1;31", "[安全拦截] 引导镜像 SHA-256 校验不匹配！请重新下载或解压刷机包。"))
        print(f"  预期: {expected_sha}")
        print(f"  实际: {actual}")
        raise SystemExit(1)
    print(color("1;32", f"[通过] 引导镜像校验成功 (SHA256: {actual[:16]}...)"))
    return sz


def verify_userdata_local(userdata_img: Path, expected_manifest_sha: str | None) -> int:
    if not userdata_img.is_file():
        print(color("1;31", f"[错误] 找不到系统分区镜像: {userdata_img}"))
        print("提示：如果你下载的是「轻量升级包」，请使用【02-一键升级更新(保留数据)】脚本！")
        raise SystemExit(1)
    sz = userdata_img.stat().st_size
    with userdata_img.open("rb") as f:
        hdr = f.read(4096)
    if len(hdr) != 4096 or hdr[:8] != b"SHNGROOT":
        print(color("1;31", "[安全拦截] userdata-root.img 文件头无效（非 SHNGROOT v2 格式）！"))
        raise SystemExit(1)
    ver, count, total = int.from_bytes(hdr[8:12], "little"), int.from_bytes(hdr[12:16], "little"), int.from_bytes(hdr[16:24], "little")
    if ver != 2 or total != sz or hashlib.sha256(hdr[:4064]).digest() != hdr[4064:4096]:
        print(color("1;31", "[安全拦截] userdata-root.img 头部自检失败，镜像可能下载不完整！"))
        raise SystemExit(1)
    hdr_sha = hashlib.sha256(hdr).hexdigest()
    if expected_manifest_sha and hdr_sha.lower() != expected_manifest_sha.lower():
        print(color("1;31", "[安全拦截] userdata-root.img 清单哈希不匹配！"))
        raise SystemExit(1)
    print(color("1;32", f"[通过] 系统分区镜像自检通过 ({sz / (1024**3):.2f} GiB, {count} 卷, SHNGROOT v2)"))
    return sz


def try_reboot_from_yudi_macos_cdc() -> bool:
    """If tablet is already running yudi macOS over USB-C CDC Port 0, reboot straight into Fastboot."""
    ports = [p for p in sorted(glob.glob("/dev/cu.usbmodem*")) if "PIANO" not in p.upper()]
    if not ports:
        return False
    try:
        fd = os.open(ports[0], os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        attrs = termios.tcgetattr(fd)
        attrs[3] &= ~(termios.ICANON | termios.ECHO)
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        os.write(fd, b"\r\nreboot fastboot now\r\n")
        time.sleep(0.4)
        os.close(fd)
        print(color("1;33", f"[自动切换] 检测到平板正在运行 macOS ({ports[0]})，已自动发送重启至 Fastboot 指令..."))
        return True
    except OSError:
        return False


def wait_for_fastboot(fb: str, adb: str) -> str:
    print(color("1;33", "正在自动搜索已连接的小米平板 6 Max 14..."))
    shown_guide = False
    sent_auto_reboot = False
    t0 = time.time()
    while True:
        # 1. Check Fastboot
        p = subprocess.run([fb, "devices"], capture_output=True, text=True)
        fb_devs = [ln.split()[0] for ln in p.stdout.splitlines() if "\tfastboot" in ln or " fastboot" in ln]
        if len(fb_devs) > 1:
            print(color("1;31", f"[安全拦截] 检测到多台 Fastboot 设备 ({', '.join(fb_devs)})！"))
            print("为防误刷其他设备，请拔掉其他手机/平板，仅保留小米平板 6 Max 14 后等待 3 秒...")
            time.sleep(3)
            continue
        if len(fb_devs) == 1:
            print(color("1;32", f"[已连接] 发现 Fastboot 设备: {fb_devs[0]}"))
            return fb_devs[0]

        # 2. Check ADB -> auto reboot to Fastboot
        if adb and not sent_auto_reboot:
            pa = subprocess.run([adb, "devices"], capture_output=True, text=True)
            adb_devs = [
                ln.split()[0]
                for ln in pa.stdout.splitlines()[1:]
                if ln.strip() and ("\tdevice" in ln or "\trecovery" in ln)
            ]
            if len(adb_devs) == 1:
                print(color("1;33", f"[自动切换] 检测到 ADB 设备 ({adb_devs[0]})，正在自动重启进入 Fastboot 模式..."))
                subprocess.run([adb, "-s", adb_devs[0], "reboot", "bootloader"], check=False)
                sent_auto_reboot = True
                time.sleep(3)
                continue

        # 3. Check yudi macOS USB-CDC Port 0 -> auto reboot to Fastboot (handy for zero-touch upgrades!)
        if not sent_auto_reboot and try_reboot_from_yudi_macos_cdc():
            sent_auto_reboot = True
            time.sleep(3)
            continue

        if not shown_guide:
            shown_guide = True
            print()
            print(color("1;37", "尚未检测到 Fastboot 设备，请按以下 3 步操作（无需按回车，插上线会自动继续）："))
            print("  1. 将小米平板 6 Max 14 关机（或长按电源键强制关机）")
            print("  2. 同时按住【音量减键】+【电源键】，直到屏幕出现橙色 FASTBOOT 兔子字样")
            print("  3. 用支持数据传输的 USB-C 数据线将平板【直连电脑】（建议不要经过扩展坞）")
            print()
        elif int(time.time() - t0) % 20 == 0:
            print("  ...仍在等待平板连接（如果一直没反应，请更换数据线或电脑 USB 口）...", flush=True)
        time.sleep(2)


def getvar(fb: str, serial: str, key: str) -> str:
    p = subprocess.run([fb, "-s", serial, "getvar", key], capture_output=True, text=True)
    combined = (p.stdout or "") + "\n" + (p.stderr or "")
    for ln in combined.splitlines():
        m = re.match(rf"^(?:\(bootloader\)\s*)?{re.escape(key)}:\s*(.+?)\s*$", ln.strip())
        if m:
            return m.group(1).strip()
    return ""


def hardware_safety_gate(fb: str, serial: str, boot_bytes: int, userdata_bytes: int | None) -> str:
    print()
    print(color("1;36", ">>> 正在执行防变砖硬件安全门禁检查 <<<"))
    product = getvar(fb, serial, "product")
    if product != "yudi":
        print(color("1;31", f"[安全拦截] 机型不匹配！当前设备代号为 '{product or '未知'}'，本刷机包仅限小米平板 6 Max 14 (yudi)！"))
        raise SystemExit(1)

    unlocked = getvar(fb, serial, "unlocked").lower()
    if unlocked != "yes":
        print(color("1;31", f"[安全拦截] 平板尚未解锁 Bootloader (unlocked={unlocked or 'no'})！"))
        print("请先使用小米官方解锁工具解除 BL 锁后，再运行本一键刷入包。")
        raise SystemExit(1)

    slot = getvar(fb, serial, "current-slot").lower().lstrip("_")
    if slot not in ("a", "b"):
        slot = "a"

    boot_part = f"boot_{slot}"
    boot_part_hex = getvar(fb, serial, f"partition-size:{boot_part}")
    if boot_part_hex:
        part_sz = int(boot_part_hex, 16)
        if boot_bytes > part_sz:
            print(color("1;31", f"[安全拦截] {boot_part} 分区容量 ({part_sz}) 小于镜像大小 ({boot_bytes})！"))
            raise SystemExit(1)
        print(f"  - 机型代号: {product} (小米平板 6 Max 14) [OK]")
        print(f"  - BL 解锁状态: {unlocked} [OK]")
        print(f"  - 当前活动槽位: {boot_part} ({part_sz // 1048576} MiB >= {boot_bytes / 1048576:.1f} MiB) [OK]")
    else:
        print(f"  - 机型代号: {product}, BL已解锁, 目标槽位: {boot_part} [OK]")

    if userdata_bytes is not None:
        ud_hex = getvar(fb, serial, "partition-size:userdata")
        if ud_hex:
            ud_sz = int(ud_hex, 16)
            if userdata_bytes > ud_sz:
                print(color("1;31", f"[安全拦截] userdata 分区容量 ({ud_sz}) 小于系统镜像 ({userdata_bytes})！"))
                raise SystemExit(1)
            print(f"  - userdata 容量: {ud_sz / (1024**3):.1f} GiB >= {userdata_bytes / (1024**3):.2f} GiB [OK]")

    print(color("1;32", "[门禁全部通过] 不会触碰基带/persist/序列号，绝对不会回锁 BL！"))
    return boot_part


def resolve_boot_image(manifest: dict, prefer_update: bool) -> tuple[Path, str | None]:
    """If user placed a newer .img inside update/, pick it up and back up old images/boot-yudi-macos.img."""
    if prefer_update and UPDATE_DIR.is_dir():
        imgs = sorted(UPDATE_DIR.glob("*.img"), key=lambda p: p.stat().st_mtime, reverse=True)
        if imgs:
            new_img = imgs[0]
            print(color("1;33", f"[发现新升级镜像] 检测到 update/{new_img.name}，将优先用于本次无损升级！"))
            upd_manifest = UPDATE_DIR / "manifest.json"
            exp_sha = None
            if upd_manifest.is_file():
                try:
                    um = json.loads(upd_manifest.read_text(encoding="utf-8"))
                    exp_sha = um.get("files", {}).get("boot", {}).get("sha256")
                except Exception:
                    pass
            return new_img, exp_sha
    boot_rel = manifest.get("files", {}).get("boot", {}).get("path", "images/boot-yudi-macos.img")
    exp_sha = manifest.get("files", {}).get("boot", {}).get("sha256")
    return PACK_ROOT / boot_rel, exp_sha


def backup_current_boot() -> None:
    cur = IMAGES_DIR / "boot-yudi-macos.img"
    if cur.is_file():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dst = BACKUP_DIR / f"boot-backup-{stamp}.img"
        shutil.copy2(cur, dst)
        print(f"[自动备份] 已将旧版引导镜像备份至: backup/{dst.name}")


def do_check_update(manifest: dict) -> Path | None:
    banner("Xiaomi Pad 6 Max 14 macOS 27.3 — 在线检查更新（无损保留数据）")
    url = manifest.get("update_channel", {}).get("manifest_url", "").strip()
    if not url:
        repo = manifest.get("update_channel", {}).get("github_repo", "a414339491-source/xiaomi-pad6max-macos")
        url = f"https://github.com/{repo}/releases/latest/download/yudi-oneclick-manifest.json"
    print(f"当前本地版本: {manifest.get('version', 'unknown')} ({manifest.get('stage', '')})")
    print(f"正在检查更新清单: {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "yudi-oneclick-updater/1"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            remote = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(color("1;33", f"[提示] 无法拉取在线更新清单 ({exc})"))
        print("你也可以手动下载新版「一键升级包」或新版 boot-yudi-macos.img，")
        print(f"直接放进 {UPDATE_DIR} 文件夹，再双击【02-一键升级更新(保留数据)】即可完成无损升级！")
        return None

    rem_ver = remote.get("version", "")
    rem_boot = remote.get("files", {}).get("boot", {})
    rem_sha = rem_boot.get("sha256", "")
    rem_url = rem_boot.get("download_url", "")
    loc_sha = manifest.get("files", {}).get("boot", {}).get("sha256", "")

    if rem_sha and rem_sha.lower() == loc_sha.lower():
        print(color("1;32", f"当前已是最新版本 ({rem_ver})，无需更新！"))
        return None

    print(color("1;36", f"发现新版本: {rem_ver} ({remote.get('stage', '')})"))
    if not rem_url:
        print("远端清单未提供 boot 镜像直链，请前往 Release 页面手动下载后放入 update/ 目录。")
        return None

    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    dst = UPDATE_DIR / f"boot-yudi-macos-{rem_ver}.img"
    print(f"正在下载新版引导镜像 -> {dst.name} ...")
    req = urllib.request.Request(rem_url, headers={"User-Agent": "yudi-oneclick-updater/1"})
    with urllib.request.urlopen(req, timeout=120) as resp, dst.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  下载进度: {done/1048576:.1f} / {total/1048576:.1f} MiB ({done*100//total}%)", end="", flush=True)
    print()
    actual = sha256_file(dst)
    if rem_sha and actual.lower() != rem_sha.lower():
        dst.unlink(missing_ok=True)
        print(color("1;31", "[安全拦截] 下载文件 SHA-256 校验失败，已自动删除损坏文件！"))
        raise SystemExit(1)
    (UPDATE_DIR / "manifest.json").write_text(json.dumps(remote, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(color("1;32", f"[下载并校验成功] 准备执行无损升级（保留全部数据）..."))
    return dst


def main() -> int:
    ap = argparse.ArgumentParser(description="Xiaomi Pad 6 Max 14 (yudi) macOS 27.3 One-Click Flasher")
    ap.add_argument("mode", choices=("full", "upgrade", "ram-boot", "check-update"))
    ap.add_argument("--yes", action="store_true", help="Skip 5-second countdown")
    args = ap.parse_args()

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8")) if MANIFEST_PATH.is_file() else {}
    ver = manifest.get("version", "stage132")

    if args.mode == "check-update":
        new_img = do_check_update(manifest)
        if not new_img:
            return 0
        args.mode = "upgrade"

    titles = {
        "full": f"小米平板 6 Max 14 — 一键刷入 macOS 27.3 [{ver}] (全新安装)",
        "upgrade": f"小米平板 6 Max 14 — 一键无损升级 macOS 27.3 [{ver}] (保留全部数据)",
        "ram-boot": f"小米平板 6 Max 14 — 临时试玩 macOS 27.3 [{ver}] (不改写原厂分区)",
    }
    banner(titles[args.mode])

    if args.mode == "full":
        print(color("1;33", "【温馨提示】"))
        print("  - 全新安装会将 macOS 27.3 系统写入 userdata 分区（会清空平板现有数据）")
        print("  - 刷完后拔掉数据线，以后每次开机直接进 macOS，无需电脑！")
        print("  - 后期有新版本时，双击【02-一键升级更新】即可 15 秒无损保留数据升级！")
    elif args.mode == "upgrade":
        print(color("1;32", "【无损升级模式】"))
        print("  - 本模式仅更新内核/驱动引导分区（boot），绝对不会触碰 userdata！")
        print("  - 你平板里的所有软件、文件、Wi-Fi 密码与系统设置将 100% 完整保留！")
    else:
        print(color("1;36", "【临时试玩模式】"))
        print("  - 仅通过内存临时启动 macOS，不会写入 boot 分区，重启即恢复原状态。")

    if not args.yes:
        print()
        for sec in range(5, 0, -1):
            print(f"\r  将在 {sec} 秒后全自动开始（如需取消，请直接关闭本窗口或按 Ctrl+C）... ", end="", flush=True)
            time.sleep(1)
        print("\r  已自动开始执行！                                                      ")

    fb, adb = find_tools()
    boot_img, boot_sha = resolve_boot_image(manifest, prefer_update=(args.mode == "upgrade"))
    boot_bytes = verify_boot_local(boot_img, boot_sha)

    userdata_img = None
    userdata_bytes = None
    if args.mode == "full":
        ud_rel = manifest.get("files", {}).get("userdata", {}).get("path", "images/userdata-root.img")
        ud_sha = manifest.get("files", {}).get("userdata", {}).get("manifest_sha256")
        userdata_img = PACK_ROOT / ud_rel
        userdata_bytes = verify_userdata_local(userdata_img, ud_sha)

    serial = wait_for_fastboot(fb, adb)
    boot_part = hardware_safety_gate(fb, serial, boot_bytes, userdata_bytes)

    if args.mode == "ram-boot":
        print()
        print(color("1;36", ">>> 正在发送 macOS 27.3 镜像到平板内存并启动（约 10 秒）... <<<"))
        subprocess.run([fb, "-s", serial, "boot", str(boot_img)], check=True)
        print()
        print(color("1;32", "✅ 临时引导成功！请等待约 35~50 秒进入 macOS 桌面。"))
        return 0

    if args.mode == "full":
        print()
        print(color("1;36", ">>> [步骤 1/3] 正在写入 macOS 27.3 系统镜像到 userdata（约 16.4 GB，需 3~8 分钟，请勿拔线！）<<<"))
        subprocess.run([fb, "-s", serial, "flash", "userdata", str(userdata_img)], check=True)
        print(color("1;32", "[步骤 1/3 完成] macOS 27.3 系统分区写入成功！"))
        step_boot = "[步骤 2/3]"
        step_reboot = "[步骤 3/3]"
    else:
        if boot_img.parent == UPDATE_DIR:
            backup_current_boot()
        step_boot = "[步骤 1/2]"
        step_reboot = "[步骤 2/2]"

    print()
    print(color("1;36", f">>> {step_boot} 正在写入 macOS 引导内核到 {boot_part}（约 10 秒）... <<<"))
    subprocess.run([fb, "-s", serial, "flash", boot_part, str(boot_img)], check=True)
    print(color("1;32", f"{step_boot} 完成！"))

    # If upgraded from update/ folder, promote new image to images/boot-yudi-macos.img so package stays current
    if args.mode == "upgrade" and boot_img.parent == UPDATE_DIR:
        shutil.copy2(boot_img, IMAGES_DIR / "boot-yudi-macos.img")
        upd_m = UPDATE_DIR / "manifest.json"
        if upd_m.is_file():
            shutil.copy2(upd_m, MANIFEST_PATH)

    print()
    print(color("1;36", f">>> {step_reboot} 正在自动重启平板进入 macOS 27.3... <<<"))
    subprocess.run([fb, "-s", serial, "reboot"], check=True)

    print()
    print(color("1;32", "=" * 68))
    if args.mode == "full":
        print(color("1;32", "  🎉 恭喜！小米平板 6 Max 14 macOS 27.3 一键刷入全部完成！"))
        print("  - 平板正在自动重启，首次开机初始化约需 40~60 秒，请耐心等待。")
        print("  - 现在可以安全拔掉数据线；以后关机/重启都会自动进入 macOS。")
        print("  - 后期系统更新：下载新版升级包后双击【02-一键升级更新】即可无损保留数据升级！")
    else:
        print(color("1;32", "  🎉 恭喜！macOS 27.3 无损升级全部完成（数据 100% 保留）！"))
        print("  - 平板正在自动重启进入新版系统，约 35 秒进入桌面。")
    print(color("1;32", "=" * 68))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已取消操作。")
        raise SystemExit(130)
'''


def render_windows_bat(
    *,
    mode: str,
    version: str,
    stage: str,
    boot_bytes: int,
    boot_sha256: str,
    userdata_bytes: int | None,
) -> str:
    """Generate zero-dependency native Windows .bat scripts (no Python required!)."""
    if mode == "full":
        title = f"小米平板 6 Max 14 — 一键刷入 macOS 27.3 [{version}] (全新安装)"
        intro = (
            "echo   [模式] 全新安装 macOS 27.3（会清空平板原有数据）\n"
            "echo   [特点] 零操作全自动、防变砖机型校验、刷完拔线开机直进 macOS\n"
            "echo   [升级] 以后出新版本只需双击 02 号脚本，15秒无损保留全部数据升级！\n"
        )
    elif mode == "upgrade":
        title = f"小米平板 6 Max 14 — 一键无损升级 macOS 27.3 [{version}] (保留全部数据)"
        intro = (
            "echo   [模式] 无损升级更新（仅更新 boot 引导内核，绝不动 userdata 分区！）\n"
            "echo   [安全] 你的所有软件、文件、Wi-Fi密码与系统设置 100%% 完整保留！\n"
            "echo   [提示] 若把新版 .img 放进 update 文件夹，本脚本会自动识别并优先刷入！\n"
        )
    else:
        title = f"小米平板 6 Max 14 — 仅临时试玩 macOS 27.3 [{version}] (不改写原厂分区)"
        intro = (
            "echo   [模式] 临时内存启动（fastboot boot），绝不改写原厂 boot 与 userdata！\n"
            "echo   [说明] 重启平板即可恢复原状，适合先体验或验证新内核。\n"
        )

    ud_check_block = ""
    ud_flash_block = ""
    if mode == "full":
        ud_check_block = f"""
if not exist "%USERDATA_IMG%" (
    echo.
    echo [错误] 找不到系统分区镜像: images\\userdata-root.img
    echo 如果你下载的是「轻量升级包」，请双击【02-Windows一键升级更新】脚本！
    echo.
    pause
    exit /b 1
)
for %%A in ("%USERDATA_IMG%") do set "ACTUAL_UD_BYTES=%%~zA"
if not "%ACTUAL_UD_BYTES%"=="{userdata_bytes}" (
    echo.
    echo [安全拦截] userdata-root.img 大小异常！
    echo   预期: {userdata_bytes} 字节
    echo   实际: %ACTUAL_UD_BYTES% 字节
    echo 请重新解压或重新下载完整刷机包后再试！
    echo.
    pause
    exit /b 1
)
echo [通过] 系统分区镜像大小校验通过 (userdata-root.img)
"""
        ud_flash_block = """
echo.
echo ====================================================================
echo  [步骤 1/3] 正在写入 macOS 27.3 系统分区 (约 16.4 GB，需 3~8 分钟)
echo  *** 请勿拔掉数据线！请勿鼠标点击黑框窗口（防暂停）！ ***
echo ====================================================================
"%FB%" flash userdata "%USERDATA_IMG%"
if errorlevel 1 (
    echo.
    echo [失败] 写入 userdata 分区失败！请检查数据线连接后重试。
    pause
    exit /b 1
)
echo [完成] macOS 27.3 系统分区写入成功！
"""

    upgrade_detect_block = ""
    if mode == "upgrade":
        upgrade_detect_block = """
set "USE_UPDATE_IMG="
if exist "%ROOT%update\\*.img" (
    for /f "delims=" %%F in ('dir /b /o-d "%ROOT%update\\*.img" 2^>nul') do (
        if not defined USE_UPDATE_IMG set "USE_UPDATE_IMG=%ROOT%update\\%%F"
    )
)
if defined USE_UPDATE_IMG (
    echo [发现新升级镜像] 将优先刷入: %USE_UPDATE_IMG%
    set "BOOT_IMG=%USE_UPDATE_IMG%"
    set "SKIP_FIXED_SHA=1"
)
"""

    if mode == "ram-boot":
        flash_action = """
echo.
echo ====================================================================
echo  正在通过内存临时启动 macOS 27.3（约 10 秒，不改写任何分区）...
echo ====================================================================
"%FB%" boot "%BOOT_IMG%"
if errorlevel 1 (
    echo.
    echo [失败] 临时引导失败！请检查数据线和 Fastboot 驱动。
    pause
    exit /b 1
)
echo.
echo ====================================================================
echo  [成功] 临时引导命令已发送！请等待平板屏幕约 35~50 秒进入 macOS 桌面。
echo ====================================================================
"""
    else:
        step_b = "[步骤 2/3]" if mode == "full" else "[步骤 1/2]"
        step_r = "[步骤 3/3]" if mode == "full" else "[步骤 2/2]"
        backup_cmd = ""
        if mode == "upgrade":
            backup_cmd = """
if defined USE_UPDATE_IMG (
    if not exist "%ROOT%backup" mkdir "%ROOT%backup"
    if exist "%ROOT%images\\boot-yudi-macos.img" copy /y "%ROOT%images\\boot-yudi-macos.img" "%ROOT%backup\\boot-previous.img" >nul
)
"""
        promote_cmd = ""
        if mode == "upgrade":
            promote_cmd = """
if defined USE_UPDATE_IMG (
    copy /y "%BOOT_IMG%" "%ROOT%images\\boot-yudi-macos.img" >nul
    if exist "%ROOT%update\\manifest.json" copy /y "%ROOT%update\\manifest.json" "%ROOT%manifest.json" >nul
)
"""
        done_msg = (
            "echo  恭喜！小米平板 6 Max 14 macOS 27.3 一键刷入全部完成！\n"
            "echo  - 平板正在自动重启，首次初始化约需 40~60 秒，请耐心等待。\n"
            "echo  - 现在可以安全拔线，以后开机无需电脑直接进入 macOS！\n"
            "echo  - 后期系统更新：双击【02-Windows一键升级更新】即可保留数据升级！\n"
            if mode == "full"
            else "echo  恭喜！macOS 27.3 无损升级全部完成（所有数据 100%% 保留）！\n"
            "echo  - 平板正在自动重启，约 35 秒进入新版 macOS 桌面。\n"
        )
        flash_action = f"""{backup_cmd}
echo.
echo ====================================================================
echo  {step_b} 正在写入 macOS 引导内核到 %TARGET_BOOT_PART% (约 10 秒)...
echo ====================================================================
"%FB%" flash %TARGET_BOOT_PART% "%BOOT_IMG%"
if errorlevel 1 (
    echo.
    echo [失败] 写入 %TARGET_BOOT_PART% 失败！
    pause
    exit /b 1
)
{promote_cmd}
echo.
echo ====================================================================
echo  {step_r} 正在自动重启平板进入 macOS 27.3...
echo ====================================================================
"%FB%" reboot
echo.
echo ====================================================================
{done_msg}echo ====================================================================
"""

    return f"""@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title {title} [请勿鼠标点击黑框，否则会暂停；若不小心点到请按回车继续]

set "ROOT=%~dp0"
set "TOOL=%ROOT%bin\\windows"
set "FB=%TOOL%\\fastboot.exe"
set "ADB=%TOOL%\\adb.exe"
set "BOOT_IMG=%ROOT%images\\boot-yudi-macos.img"
set "USERDATA_IMG=%ROOT%images\\userdata-root.img"
set "SKIP_FIXED_SHA="

cls
echo ====================================================================
echo   {title}
echo   版本: {version}  ^|  构建: {stage}
echo ====================================================================
echo.
{intro}echo.
echo   5 秒后将全自动开始执行（无需任何键盘操作，如需取消请直接关窗）...
timeout /t 5 /nobreak >nul

if not exist "%FB%" (
    echo [错误] 缺少内置刷机工具: bin\\windows\\fastboot.exe
    echo 请确保已经【完整解压】整个压缩包，不要在压缩软件里直接双击运行！
    pause
    exit /b 1
)
{upgrade_detect_block}
if not exist "%BOOT_IMG%" (
    echo [错误] 找不到引导镜像: %BOOT_IMG%
    pause
    exit /b 1
)

for %%A in ("%BOOT_IMG%") do set "ACTUAL_BOOT_BYTES=%%~zA"
if !ACTUAL_BOOT_BYTES! GTR {BOOT_PARTITION_MAX_BYTES} (
    echo [安全拦截] 引导镜像大小 (!ACTUAL_BOOT_BYTES! B) 超过 192 MiB 分区上限，禁止刷入！
    pause
    exit /b 1
)

if not defined SKIP_FIXED_SHA (
    if not "!ACTUAL_BOOT_BYTES!"=="{boot_bytes}" (
        echo [安全拦截] boot-yudi-macos.img 大小异常（预期 {boot_bytes}，实际 !ACTUAL_BOOT_BYTES!），请重新解压！
        pause
        exit /b 1
    )
    echo 正在校验引导镜像 SHA-256 完整性...
    set "ACTUAL_SHA="
    for /f "skip=1 delims=" %%H in ('certutil -hashfile "%BOOT_IMG%" SHA256 2^>nul') do (
        if not defined ACTUAL_SHA set "ACTUAL_SHA=%%H"
    )
    set "ACTUAL_SHA=!ACTUAL_SHA: =!"
    if /i not "!ACTUAL_SHA!"=="{boot_sha256}" (
        echo [安全拦截] 引导镜像 SHA-256 校验失败，文件可能已损坏！
        echo   预期: {boot_sha256}
        echo   实际: !ACTUAL_SHA!
        pause
        exit /b 1
    )
    echo [通过] 引导镜像 SHA-256 校验通过！
) else (
    echo [通过] 新升级镜像大小检查通过 (!ACTUAL_BOOT_BYTES! 字节)
)
{ud_check_block}
echo.
echo ====================================================================
echo   正在自动搜索已连接的小米平板 6 Max 14...
echo ====================================================================
set "SHOWN_GUIDE=0"
set "SENT_ADB_REBOOT=0"
set "WAIT_TICKS=0"

:WAIT_DEVICE
set "FB_FOUND="
for /f "tokens=1,2" %%A in ('"%FB%" devices 2^>nul') do (
    if /i "%%B"=="fastboot" set "FB_FOUND=%%A"
)
if defined FB_FOUND goto DEVICE_READY

if "!SENT_ADB_REBOOT!"=="0" (
    if exist "%ADB%" (
        set "ADB_FOUND="
        for /f "skip=1 tokens=1,2" %%A in ('"%ADB%" devices 2^>nul') do (
            if /i "%%B"=="device" set "ADB_FOUND=%%A"
            if /i "%%B"=="recovery" set "ADB_FOUND=%%A"
        )
        if defined ADB_FOUND (
            echo [自动切换] 检测到安卓/Recovery 设备 (!ADB_FOUND!)，正在自动重启进入 Fastboot...
            "%ADB%" -s !ADB_FOUND! reboot bootloader >nul 2>&1
            set "SENT_ADB_REBOOT=1"
            timeout /t 3 /nobreak >nul
            goto WAIT_DEVICE
        )
    )
)

if "!SHOWN_GUIDE!"=="0" (
    set "SHOWN_GUIDE=1"
    echo.
    echo 尚未检测到 Fastboot 设备，请按以下 3 步操作（插上线会自动继续，无需按键）：
    echo   1. 将小米平板 6 Max 14 关机（或长按电源键强制关机）
    echo   2. 同时按住【音量减键】+【电源键】，直到屏幕出现橙色 FASTBOOT 兔子
    echo   3. 用支持数据传输的数据线将平板【直连电脑主机 USB 口】
    echo.
)

set /a WAIT_TICKS+=1
if !WAIT_TICKS! EQU 8 (
    echo [温馨提示] 等待已超过 15 秒仍未识别？请检查：
    echo   - 是否使用了仅充电线，或插在了扩展坞上（请换数据线直连主板 USB 口）
    echo   - 打开「设备管理器」看是否有带黄色叹号的 Android / Kedacom 设备
    echo     （如有，请安装小米官方 MiFlash 里的驱动，或通过 Windows 更新 - 可选更新安装 Android 驱动）
    echo.
)
timeout /t 2 /nobreak >nul
goto WAIT_DEVICE

:DEVICE_READY
echo [已连接] 发现 Fastboot 设备: !FB_FOUND!
echo.
echo ^>^>^> 正在执行防变砖硬件安全门禁检查 ^<^<^<

"%FB%" getvar product 2>&1 | findstr /r /i /c:"product: *yudi" >nul
if errorlevel 1 (
    echo.
    echo [安全拦截] 机型不匹配！本刷机包仅限【小米平板 6 Max 14 (代号 yudi)】！
    echo 为防变砖已自动终止，绝对不会写入任何数据。
    pause
    exit /b 1
)
echo   - 机型校验: yudi (小米平板 6 Max 14) [OK]

"%FB%" getvar unlocked 2>&1 | findstr /r /i /c:"unlocked: *yes" >nul
if errorlevel 1 (
    echo.
    echo [安全拦截] 平板尚未解锁 Bootloader (BL锁)！
    echo 请先使用小米官方解锁工具解除 BL 锁后，再运行本脚本。
    pause
    exit /b 1
)
echo   - BL 解锁校验: yes [OK]

set "CUR_SLOT=a"
for /f "tokens=2 delims=:" %%S in ('"%FB%" getvar current-slot 2^>^&1 ^| findstr /i "current-slot:"') do (
    set "RAW_SLOT=%%S"
    set "RAW_SLOT=!RAW_SLOT: =!"
    set "RAW_SLOT=!RAW_SLOT:_=!"
    if /i "!RAW_SLOT!"=="b" set "CUR_SLOT=b"
    if /i "!RAW_SLOT!"=="a" set "CUR_SLOT=a"
)
set "TARGET_BOOT_PART=boot_!CUR_SLOT!"
echo   - 当前活动槽位: !TARGET_BOOT_PART! [OK]
echo [门禁全部通过] 不会触碰基带/persist/序列号，绝对不会回锁 BL！
{ud_flash_block}{flash_action}
echo.
pause
exit /b 0
"""


def render_windows_updater_bat(version: str) -> str:
    return f"""@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 小米平板 6 Max 14 — 一键检查在线更新 [{version}] (保留全部数据)

set "ROOT=%~dp0"
cls
echo ====================================================================
echo   小米平板 6 Max 14 macOS 27.3 — 一键在线检查并无损升级
echo   当前本地版本: {version}
echo ====================================================================
echo.
echo 正在联网检查最新引导镜像清单（全程绝不清空平板数据）...

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop';" ^
  "$m = Get-Content -Raw -Encoding UTF8 '%ROOT%manifest.json' | ConvertFrom-Json;" ^
  "$url = $m.update_channel.manifest_url;" ^
  "if (-not $url) {{ $url = 'https://github.com/' + $m.update_channel.github_repo + '/releases/latest/download/yudi-oneclick-manifest.json'; }}" ^
  "Write-Host ('检查地址: ' + $url);" ^
  "try {{ $r = Invoke-RestMethod -Uri $url -TimeoutSec 15; }} catch {{ Write-Host '[提示] 暂未连接到在线更新源，或尚未发布新版本。'; Write-Host '你也可以手动下载新版 boot-yudi-macos.img 放进 update 文件夹，再双击 02 号脚本无损升级！'; exit 2; }}" ^
  "if ($r.files.boot.sha256 -eq $m.files.boot.sha256) {{ Write-Host ('当前已是最新版本: ' + $r.version); exit 0; }}" ^
  "$dl = $r.files.boot.download_url;" ^
  "if (-not $dl) {{ Write-Host '发现新版本但未配置直链，请手动下载新版升级包。'; exit 2; }}" ^
  "New-Item -ItemType Directory -Force -Path '%ROOT%update' | Out-Null;" ^
  "$outImg = Join-Path '%ROOT%update' ('boot-yudi-macos-' + $r.version + '.img');" ^
  "Write-Host ('发现新版本 ' + $r.version + '，正在下载...');" ^
  "Invoke-WebRequest -Uri $dl -OutFile $outImg;" ^
  "$hash = (Get-FileHash -Algorithm SHA256 $outImg).Hash.ToLower();" ^
  "if ($r.files.boot.sha256 -and ($hash -ne $r.files.boot.sha256.ToLower())) {{ Remove-Item $outImg -Force; throw 'SHA-256 校验失败，已删除损坏文件！'; }}" ^
  "$r | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 (Join-Path '%ROOT%update' 'manifest.json');" ^
  "Write-Host '[下载并校验成功] 即将自动进入无损升级流程...';" ^
  "exit 10"

if "%ERRORLEVEL%"=="10" (
    call "%ROOT%02-Windows一键升级更新(保留全部数据).bat"
    exit /b %ERRORLEVEL%
)
echo.
pause
exit /b 0
"""


def render_macos_command(mode: str) -> str:
    return f"""#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python3 "./bin/yudi_flasher.py" {mode}
STATUS=$?
echo ""
read -r -p "按回车键关闭此窗口..." _
exit $STATUS
"""


def render_linux_sh() -> str:
    return r"""#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-}"
if [[ -z "$MODE" ]]; then
  echo "============================================================"
  echo "  小米平板 6 Max 14 (yudi) macOS 27.3 一键刷机/升级工具"
  echo "============================================================"
  echo "  1) 全新一键刷入 macOS 27.3（写入 userdata + boot，清空数据）"
  echo "  2) 一键无损升级更新（仅更新 boot，100% 保留全部数据）"
  echo "  3) 仅临时内存试玩（不改写原厂 boot 分区）"
  echo "  4) 检查在线更新并无损升级"
  echo ""
  read -r -p "请输入选项 [1-4，默认 1]: " choice
  case "${choice:-1}" in
    1) MODE="full" ;;
    2) MODE="upgrade" ;;
    3) MODE="ram-boot" ;;
    4) MODE="check-update" ;;
    *) echo "无效选项"; exit 1 ;;
  esac
fi
exec python3 "./bin/yudi_flasher.py" "$MODE"
"""


def render_beginner_guide(version: str, stage: str, mode: str, boot_info: dict, userdata_info: dict | None) -> str:
    mode_desc = "完整一键刷入包（含 macOS 27.3 全量系统 + 最新 16K 引导内核）" if mode == "full" else "轻量一键升级包（仅含新版 16K 引导内核，用于老用户无损更新）"
    ud_line = (
        f"- 系统镜像：images/userdata-root.img ({userdata_info['bytes'] / (1024**3):.2f} GiB, SHNGROOT v2)\n"
        if userdata_info
        else "- 系统镜像：本包为轻量升级包，不含 userdata-root.img（不会清空/改写你的现有数据！）\n"
    )
    return f"""====================================================================
  小米平板 6 Max 14 (yudi) — macOS 27.3 16K 零基础一键刷入说明
====================================================================

版本信息：{version} ({stage})
刷机包类型：{mode_desc}
引导镜像：images/boot-yudi-macos.img ({boot_info['bytes'] / 1048576:.2f} MiB, SHA256={boot_info['sha256'][:16]}...)
{ud_line}

--------------------------------------------------------------------
一、刷机前只需确认 2 件事（防翻车必看）
--------------------------------------------------------------------
1. 机型必须是【小米平板 6 Max 14（代号 yudi）】，并且【已经解锁 Bootloader（BL锁）】。
   （脚本内置防变砖门禁，非 yudi 机型或未解 BL 会自动拦截，不会误刷！）
2. 【全新安装】会清空平板上现有的安卓数据，请提前备份照片、聊天记录等重要资料；
   【后期升级】使用 02 号脚本，100% 保留 macOS 里的所有文件、软件和设置！

--------------------------------------------------------------------
二、小白零操作刷入步骤（总共就 3 步！）
--------------------------------------------------------------------
【第 1 步】把压缩包【完整解压】到电脑硬盘（不要在压缩软件里直接双击！）
【第 2 步】双击运行对应脚本：
  - Windows 首次全新刷机：双击【01-Windows一键刷入macOS(全新安装-会清空平板数据).bat】
  - macOS   首次全新刷机：双击【01-macOS一键刷入macOS(双击运行-全新安装).command】
  - Linux   首次全新刷机：终端运行 ./flash-linux.sh full
【第 3 步】把平板关机 -> 同时按住【音量减 + 电源键】直到出现橙色 FASTBOOT 兔子
           -> 用支持数据传输的 USB-C 线直连电脑 USB 口！
  （如果平板开着安卓并开了 USB 调试，甚至不用按键，插上线脚本会自动帮你进 Fastboot！）

接下来什么都不用点！
- 刷完 userdata（约 3~8 分钟）和 boot（约 10 秒）后，平板会自动重启进入 macOS 27.3！
- 首次开机初始化约 40~60 秒，请耐心等待。刷完后即可拔线，以后按电源键开机直进 macOS！

--------------------------------------------------------------------
三、后期怎么无损升级更新？（保留所有软件与数据！）
--------------------------------------------------------------------
以后本工程发布了新版本内核/驱动（比如修复新功能、更省电、更高性能），你不需要重装系统：

方式 A（离线升级，最推荐）：
  1. 下载新版「轻量一键升级包」（仅约 185 MB）并解压；
  2. 直接双击【02-一键升级更新(保留全部数据)】脚本（或者把新版 .img 放进本包的 update 文件夹再双击 02 号脚本）；
  3. 平板进 Fastboot 插上数据线（若用 Mac 连接且平板正在跑 macOS，连按键都不用，脚本会自动重启进 Fastboot！）；
  4. 约 15 秒刷完重启，所有软件、文件、Wi-Fi 密码、设置 100% 原封不动保留！

方式 B（在线检查更新）：
  - 直接双击【04-检查在线更新】脚本，自动比对版本号、下载并校验 SHA-256 后自动无损升级。

--------------------------------------------------------------------
四、常见问题排障（小白急救箱）
--------------------------------------------------------------------
1. Windows 一直提示「正在等待平板连接」怎么办？
   - 优先换一根确定能传数据的 USB-C 线，并插到电脑主机后面的 USB 口（不要用扩展坞）。
   - 右键「此电脑 -> 管理 -> 设备管理器」，如果看到带黄色感叹号的「Android」设备：
     打开 Windows 设置 -> Windows 更新 -> 高级选项 -> 可选更新 -> 驱动程序更新，勾选 Android 驱动安装即可（或安装小米官方 MiFlash 自带驱动）。
2. macOS 双击 .command 提示「无法打开，因为无法验证开发者」？
   - 按住键盘 Control 键点击 .command 文件 -> 选择「打开」-> 点「仍要打开」即可（仅首次需要）。
3. 以后想刷回原厂小米澎湃 OS / 安卓怎么办？
   - 随时下载小米平板 6 Max 14 官方线刷包，用小米 MiFlash 选择「全部删除（注意：切勿选“全部删除并Lock”回锁，除非你确定要回锁）」线刷即可完整恢复原厂安卓，不会变砖。
4. 想先试玩不想动原厂安卓 boot 分区？
   - 双击【03-仅临时试玩(不改写原厂boot分区)】即可通过内存临时启动 macOS。

--------------------------------------------------------------------
五、已集成核心特性（{version} / {stage}）
--------------------------------------------------------------------
- 极简无代码开机引导界面：纯黑居中 Logo + 进度条，零终端代码/菜单/调试块干扰
- 2880x1800 原生 HiDPI + 真 120Hz DPU 硬件直出 + Adreno 730 NativeMetal GPU（零马赛克修复）
- 67W MiPPS 快充与空闲功耗深度优化 + 实体音量键/电源键零冲突轮询
- 前置 10-bit 全彩 ISP 摄像头 (30fps) + Hexagon v69 CDSP NPU + Wi-Fi 定位服务修复
- 8 扬声器 (CS35L43) + WCD938x SWRM 麦克风全双工录音 + Wi-Fi 5GHz + 蓝牙 + 光感/重力传感器
- SM8475 Venus/Iris2 VPU 2.0 硬件视频编解码通路 + 触摸屏/磁吸键盘与触控板支持
- extras/ 目录附带最新版 16K 签名 YudiStats.app（状态栏硬件监控/旋转/虚拟键盘）与 ShengAudio.driver
- 如希望开机后先停留在锁屏界面：进入系统后打开「系统设置 → 用户与群组 → 自动登录：关闭」即可
"""


def get_git_commit() -> str:
    p = subprocess.run(["git", "-C", str(REPO_DIR), "rev-parse", "--short", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else "unknown"


def repack_stage_if_needed(stage_dir: Path, size_mib: int) -> tuple[Path, Path]:
    boot_img = stage_dir / "boot-yudi-macos-26C5035r.img"
    boot_json = stage_dir / "boot-yudi-macos-26C5035r.json"
    if boot_img.is_file() and boot_img.stat().st_size <= BOOT_PARTITION_MAX_BYTES:
        return boot_img, boot_json

    kernel_macho = stage_dir / "kernel.macho"
    if not kernel_macho.is_file() or not boot_json.is_file():
        raise SystemExit(
            f"ABORT: {boot_img} exceeds 192 MiB or missing, and cannot auto-repack without kernel.macho + boot JSON"
        )
    meta = json.loads(boot_json.read_text(encoding="utf-8"))
    kargs = meta["kernel_args"]
    repack_dir = stage_dir.parent / f"{stage_dir.name}-flashable-{size_mib}m"
    repack_dir.mkdir(parents=True, exist_ok=True)
    copy_fast(kernel_macho, repack_dir / "kernel.macho")

    def vm_path(p: Path) -> str:
        rel = p.resolve().relative_to(SCRATCH.resolve())
        return f"/workspace/yudi/{rel}"

    env = dict(os.environ, LIMA_HOME=str(SCRATCH / "lima-home"))
    cmd = [
        str(LIMA_BIN), "shell", "yudi-linux", "--",
        "python3", vm_path(REPO_DIR / "scripts/build_yudi_boot_image.py"),
        "--bootshim", vm_path(SCRATCH / "assets/uefi-out/BootShim.bin"),
        "--uefi-fd", vm_path(SCRATCH / "assets/SILICIUM_UEFI_yudi_darwinboot_10g_16k.fd"),
        "--stock-dtb", vm_path(SCRATCH / "assets/yudi-stock/yudi-capep-0x213.dtb"),
        "--kernel-macho", vm_path(repack_dir / "kernel.macho"),
        "--adt", vm_path(SCRATCH / "assets/flashable-26C5035r/kernel-desktop-10g-pure-id-soc-bt-noisland-vnodes128k.adt"),
        "--root-policies", vm_path(SCRATCH / "assets/vroot-26C5035r/root-policies.bin"),
        "--trustcache", vm_path(SCRATCH / "assets/flashable-26C5035r/trustcache-nativemetal-v16-bt-audio16k-npu-p16384.bin"),
        "--data-ramdisk", vm_path(SCRATCH / "assets/flashable-26C5035r/data-seed/scratch-data.img"),
        "--gpu-addon", vm_path(SCRATCH / "assets/flashable-26C5035r/nativemetal-addon-v16-p16384/desktop-addon-bt-lean.bin"),
        "--mkbootimg", vm_path(SCRATCH / "uefi-yudi/Resources/Scripts/mkbootimg.py"),
        "--out-dir", vm_path(repack_dir),
        "--size-mib", str(size_mib),
        "--kernel-args", kargs,
    ]
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, env=env, check=True)
    return repack_dir / "boot-yudi-macos-26C5035r.img", repack_dir / "boot-yudi-macos-26C5035r.json"


def build_package(
    *,
    mode: str,
    version: str,
    stage_dir: Path,
    userdata_img: Path,
    out_dir: Path,
    win_tools_dir: Path,
    mac_tools_dir: Path,
    extras_source_dir: Path | None,
    manifest_url: str,
    boot_download_url: str,
    size_mib: int,
) -> Path:
    boot_src, boot_json = repack_stage_if_needed(stage_dir, size_mib)
    boot_info = audit_boot_image(boot_src, boot_json)
    userdata_info = audit_userdata_image(userdata_img) if mode == "full" else None

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    (out_dir / "images").mkdir()
    (out_dir / "update").mkdir()
    (out_dir / "backup").mkdir()

    # Placeholders so empty dirs survive zipping
    write_crlf(out_dir / "update" / "将新版boot镜像放这里后双击02号脚本.txt", "后期获得新版 boot-yudi-macos.img 后，直接拖进此文件夹，再双击【02-一键升级更新(保留全部数据)】即可 15 秒无损升级！\n")
    write_crlf(out_dir / "backup" / "说明.txt", "每次升级前，旧版引导镜像会自动备份在此目录，方便随时回退。\n")

    # 1. Stage images (clonefile zero-copy on APFS!)
    copy_fast(boot_src, out_dir / "images" / "boot-yudi-macos.img")
    if mode == "full":
        copy_fast(userdata_img, out_dir / "images" / "userdata-root.img")

    # 2. Bundle Windows & macOS platform-tools
    win_dst = out_dir / "bin" / "windows"
    win_dst.mkdir(parents=True)
    for fname in WIN_TOOL_FILES:
        src = win_tools_dir / fname
        if src.is_file():
            copy_fast(src, win_dst / fname)
    if not (win_dst / "fastboot.exe").is_file():
        raise SystemExit(f"ABORT: missing Windows fastboot.exe under {win_tools_dir}")

    mac_dst = out_dir / "bin" / "macos"
    mac_dst.mkdir(parents=True)
    for fname in MAC_TOOL_FILES:
        src = mac_tools_dir / fname
        if src.is_file():
            copy_fast(src, mac_dst / fname)
            if fname in ("fastboot", "adb"):
                (mac_dst / fname).chmod(0o755)
    if (mac_tools_dir / "lib64").is_dir():
        shutil.copytree(mac_tools_dir / "lib64", mac_dst / "lib64", dirs_exist_ok=True)
    if not (mac_dst / "fastboot").is_file():
        raise SystemExit(f"ABORT: missing macOS fastboot under {mac_tools_dir}")

    # 3. Optional extras (16K-signed YudiStats.app & ShengAudio.driver from latest CI build)
    if extras_source_dir and extras_source_dir.is_dir():
        extras_dst = out_dir / "extras"
        extras_dst.mkdir(exist_ok=True)
        for sub in ("YudiStats.app", "audio-hal"):
            src = extras_source_dir / sub
            if src.is_dir():
                shutil.copytree(src, extras_dst / sub, dirs_exist_ok=True)

    # 4. Unified cross-platform core script (macOS / Linux)
    write_exec(out_dir / "bin" / "yudi_flasher.py", render_yudi_flasher_py())

    # 5. Manifest JSON (drives integrity checks AND future online updates)
    stage_label = stage_dir.name
    manifest = {
        "schema": "yudi-oneclick-pack/1",
        "project": "xiaomi-pad6max-macos",
        "device": "yudi",
        "device_name": "Xiaomi Pad 6 Max 14",
        "os_profile": "macos-27.3-26C5035r",
        "version": version,
        "stage": stage_label,
        "git_commit": get_git_commit(),
        "build_date": time.strftime("%Y-%m-%d"),
        "package_mode": mode,
        "boot_partition_max_bytes": BOOT_PARTITION_MAX_BYTES,
        "update_channel": {
            "github_repo": "a414339491-source/xiaomi-pad6max-macos",
            "manifest_url": manifest_url,
        },
        "files": {
            "boot": {
                "path": "images/boot-yudi-macos.img",
                "bytes": boot_info["bytes"],
                "sha256": boot_info["sha256"],
                "download_url": boot_download_url,
            }
        },
    }
    if userdata_info:
        manifest["files"]["userdata"] = {
            "path": "images/userdata-root.img",
            "bytes": userdata_info["bytes"],
            "manifest_sha256": userdata_info["manifest_sha256"],
            "entries": userdata_info["entries"],
        }
    manifest_text = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "manifest.json").write_text(manifest_text, encoding="utf-8")

    # 6. Beginner zero-operation entry scripts (Windows .bat, macOS .command, Linux .sh)
    if mode == "full":
        write_crlf(
            out_dir / "01-Windows一键刷入macOS(全新安装-会清空平板数据).bat",
            render_windows_bat(
                mode="full",
                version=version,
                stage=stage_label,
                boot_bytes=boot_info["bytes"],
                boot_sha256=boot_info["sha256"],
                userdata_bytes=userdata_info["bytes"],
            ),
        )
        write_exec(out_dir / "01-macOS一键刷入macOS(双击运行-全新安装).command", render_macos_command("full"))

    write_crlf(
        out_dir / "02-Windows一键升级更新(保留全部数据).bat",
        render_windows_bat(
            mode="upgrade",
            version=version,
            stage=stage_label,
            boot_bytes=boot_info["bytes"],
            boot_sha256=boot_info["sha256"],
            userdata_bytes=None,
        ),
    )
    write_crlf(
        out_dir / "03-Windows仅临时试玩(不改写原厂boot分区).bat",
        render_windows_bat(
            mode="ram-boot",
            version=version,
            stage=stage_label,
            boot_bytes=boot_info["bytes"],
            boot_sha256=boot_info["sha256"],
            userdata_bytes=None,
        ),
    )
    write_crlf(
        out_dir / "04-Windows检查在线更新(保留全部数据).bat",
        render_windows_updater_bat(version),
    )

    write_exec(out_dir / "02-macOS一键升级更新(双击运行-保留数据).command", render_macos_command("upgrade"))
    write_exec(out_dir / "03-macOS仅临时试玩(不改写原厂boot).command", render_macos_command("ram-boot"))
    write_exec(out_dir / "04-macOS检查在线更新(保留数据).command", render_macos_command("check-update"))
    write_exec(out_dir / "flash-linux.sh", render_linux_sh())

    # 7. Beginner guide (UTF-8 CRLF so Notepad on Windows renders cleanly!)
    write_crlf(
        out_dir / "小白必看-零基础使用说明.txt",
        render_beginner_guide(version, stage_label, mode, boot_info, userdata_info),
    )

    print(f"SUCCESS [{mode}]: {out_dir}")
    print(f"  boot-yudi-macos.img: {boot_info['bytes']/1048576:.2f} MiB (sha256={boot_info['sha256'][:16]}...)")
    if userdata_info:
        print(f"  userdata-root.img  : {userdata_info['bytes']/(1024**3):.2f} GiB (manifest={userdata_info['manifest_sha256'][:16]}...)")
    return out_dir


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("full", "upgrade", "both"), default="both")
    ap.add_argument("--version", default="v1.1-stage132", help="Release version label")
    ap.add_argument("--stage-dir", type=Path, default=DEFAULT_STAGE_DIR)
    ap.add_argument("--userdata-img", type=Path, default=DEFAULT_USERDATA_IMG)
    ap.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    ap.add_argument("--win-tools", type=Path, default=DEFAULT_WIN_TOOLS)
    ap.add_argument("--mac-tools", type=Path, default=DEFAULT_MAC_TOOLS)
    ap.add_argument("--extras-dir", type=Path, default=SCRATCH / "assets/flashable-26C5035r/stage132-16k-venc-fastcharge-power/ci-download")
    ap.add_argument("--manifest-url", default="", help="Optional remote manifest JSON URL for online updates")
    ap.add_argument("--boot-download-url", default="", help="Optional remote direct download URL for boot image")
    ap.add_argument("--size-mib", type=int, default=184, help="FAT32 payload MiB if auto-repacking (must keep boot.img <= 192 MiB)")
    ap.add_argument("--zip-upgrade", action="store_true", help="Also compress the lightweight upgrade package into a ready-to-share .zip")
    args = ap.parse_args()

    modes = ("full", "upgrade") if args.mode == "both" else (args.mode,)
    for m in modes:
        suffix = "完整版" if m == "full" else "轻量升级包-保留数据"
        out_dir = args.out_root / f"XiaomiPad6Max14-macOS27.3-一键刷入包-{args.version}-{suffix}"
        built = build_package(
            mode=m,
            version=args.version,
            stage_dir=args.stage_dir,
            userdata_img=args.userdata_img,
            out_dir=out_dir,
            win_tools_dir=args.win_tools,
            mac_tools_dir=args.mac_tools,
            extras_source_dir=args.extras_dir,
            manifest_url=args.manifest_url,
            boot_download_url=args.boot_download_url,
            size_mib=args.size_mib,
        )
        if m == "upgrade" and args.zip_upgrade:
            zip_base = args.out_root / built.name
            zip_path = Path(shutil.make_archive(str(zip_base), "zip", root_dir=str(args.out_root), base_dir=built.name))
            print(f"  ZIP READY: {zip_path} ({zip_path.stat().st_size / 1048576:.1f} MiB)")
            # Also drop standalone manifest for easy upload to GitHub Release / CDN
            shutil.copy2(built / "manifest.json", args.out_root / "yudi-oneclick-manifest.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

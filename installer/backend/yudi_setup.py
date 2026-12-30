#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""On-tablet LVGL Touch Installer controller for Xiaomi Pad 6 Max 14 (yudi).

Drives /bin/yudi-installer-ui via line-delimited JSON on stdin/stdout (protocol adapted
from yzddmr6/onepluspad-2pro-macos), joins Wi-Fi via /bin/yudi-net, and executes
zero-compile on-tablet macOS 27.3 assembly & flashing via yudi_assemble.py.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

os.environ.setdefault("CRYPTOGRAPHY_OPENSSL_NO_LEGACY", "1")
os.environ.setdefault("SSL_CERT_FILE", "/etc/ssl/certs/ca-certificates.crt")
os.environ.setdefault("GCONV_PATH", "/usr/lib/aarch64-linux-gnu/gconv")

sys.path.insert(0, "/opt/yudi")
import boot_slot  # noqa: E402
import yudi_assemble  # noqa: E402

UI_BIN = "/bin/yudi-installer-ui"
FONT_PATH = "/opt/yudi/NotoSansCJKsc-Regular.otf"
LOG_PATH = Path("/run/yudi/setup.log")
VERSION = "1.1.0"
MACOS_LABEL = "27.3 (26C5035r)"


def read_device_info() -> dict:
    ram_gb = 12
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                gib = int(line.split()[1]) / (1024 * 1024)
                # Map UEFI-exposed high DRAM back to Xiaomi Pad 6 Max 14 physical SKU (8 / 12 / 16 GB)
                if gib <= 6.8:
                    ram_gb = 8
                elif gib <= 10.8:
                    ram_gb = 12
                else:
                    ram_gb = 16
                break
    except Exception:
        pass

    disk_gb = 256
    try:
        sec = int(Path("/sys/class/block/sda/size").read_text().strip())
        gb = round(sec * 512 / (1000 ** 3))
        disk_gb = 1024 if gb > 700 else (512 if gb > 350 else 256)
    except Exception:
        pass

    installed = None
    systems = ["android"]
    ud = Path("/dev/disk/by-partlabel/userdata")
    try:
        if ud.exists():
            with ud.open("rb") as f:
                hdr = f.read(16)
            if hdr[:8] == b"SHNGROOT":
                installed = {"version": "1.0.x", "layout": "macos", "finished": True}
                systems = ["macos"]
    except Exception:
        pass

    return {
        "model": "yudi (SM8475)",
        "ram_gb": ram_gb,
        "disk_gb": disk_gb,
        "battery": None,
        "charging": True,
        "systems": systems,
        "installed": installed,
    }


class InstallerApp:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.info = read_device_info()
        self.mode = "install"
        self.cur_screen = "welcome"
        self.networks: list[dict] = []
        self.connected_ssid: str | None = None
        self.proxy: str = ""
        self.cancel_evt = threading.Event()
        self._tx_active = False
        self._tx_phase = "idle"
        self._tx_ever_wrote = False
        self._want_wifi_after_cancel = False
        self._gpt_damaged = False

        cmd = [UI_BIN, "--lang", "zh"]
        if Path(FONT_PATH).is_file():
            cmd += ["--font", FONT_PATH]
        self.ui = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True,
            bufsize=1,
        )

    def send(self, obj: dict) -> None:
        with self.lock:
            if "screen" in obj:
                self.cur_screen = obj["screen"]
            if self.ui.stdin:
                self.ui.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                self.ui.stdin.flush()

    def show_welcome(self, update_check: dict | None = None) -> None:
        modes = ["update", "install"] if self.info["installed"] else ["install"]
        self.send({
            "screen": "welcome",
            "device": {
                "model": self.info["model"],
                "ram_gb": self.info["ram_gb"],
                "disk_gb": self.info["disk_gb"],
                "battery": self.info["battery"],
                "charging": self.info["charging"],
                "systems": self.info["systems"],
            },
            "version": VERSION,
            "macos": MACOS_LABEL,
            "installed": self.info["installed"],
            "modes": modes,
            "change": None,
            "update_check": update_check,
        })

    def scan_wifi(self) -> list[dict]:
        nets = []
        try:
            out = subprocess.check_output(["/bin/yudi-net", "scan"], text=True, stderr=subprocess.PIPE, timeout=25)
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    nets.append(json.loads(line))
        except Exception as e:
            print(f"[wifi] scan error: {e}", flush=True)
        self.networks = nets
        return nets

    def show_wifi(self, connecting: str | None = None, error: str | None = None) -> None:
        dl_mib = 32 if self.mode == "update" else 13900
        self.send({
            "screen": "wifi",
            "networks": self.networks,
            "connecting": connecting,
            "error": error,
            "download_mib": dl_mib,
        })

    def show_confirm(self) -> None:
        if self.mode == "update":
            self.send({
                "screen": "confirm",
                "mode": "update",
                "erase": [],
                "keep": ["macos_data"],
                "sizes": [["macos", self.info["disk_gb"]]],
                "minutes": 3,
                "reserved": [],
                "change": None,
                "target_version": None,
            })
        else:
            self.send({
                "screen": "confirm",
                "mode": "install",
                "erase": ["android_data"],
                "keep": ["android_system"],
                "sizes": [["macos", self.info["disk_gb"]]],
                "minutes": 20,
                "reserved": [],
                "change": None,
                "target_version": None,
            })

    def run_connect_bg(self, ssid: str, password: str, proxy: str) -> None:
        with self.lock:
            if self._tx_active or self._gpt_damaged:
                return
            proxy = (proxy or "").strip()
            env = dict(os.environ)
            if proxy:
                url = proxy if "://" in proxy else f"http://{proxy}"
                env["http_proxy"] = url
                env["https_proxy"] = url
                os.environ["http_proxy"] = url
                os.environ["https_proxy"] = url
            else:
                for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
                    env.pop(k, None)
                    os.environ.pop(k, None)
        self.show_wifi(connecting=ssid, error=None)
        args = ["/bin/yudi-net", "connect", ssid]
        if password:
            args.append(password)
        p = subprocess.run(args, env=env, capture_output=True, text=True)
        with self.lock:
            if self._tx_active or self._gpt_damaged:
                return
        if p.returncode == 0:
            self.connected_ssid = ssid
            self.show_confirm()
        else:
            reason = (p.stderr or p.stdout or "timeout").strip().split(":")[0].strip()
            if reason not in ("auth", "dhcp", "dns", "proxy", "timeout"):
                reason = "timeout"
            self.show_wifi(connecting=None, error=reason)

    def run_transaction_bg(self) -> None:
        steps = ["check", "download", "assemble", "boot"]
        step_state = {s: "pending" for s in steps}

        def report(step_id: str, percent: int, done_b: int = 0, total_b: int = 0, rate_bps: int | None = None, eta_s: int | None = None) -> None:
            for s in steps:
                if s == step_id:
                    step_state[s] = "active"
                    break
                step_state[s] = "done"
            slist = []
            for s in steps:
                item: dict = {"id": s, "state": step_state[s]}
                if s == "download" and step_state[s] == "active":
                    item.update(done_bytes=done_b, total_bytes=total_b, rate_bps=rate_bps)
                slist.append(item)
            self.send({
                "screen": "progress",
                "battery": self.info["battery"],
                "charging": True,
                "mode": self.mode,
                "percent": max(0, min(100, int(percent))),
                "eta_s": eta_s,
                "steps": slist,
            })

        cur_step = "check"
        show_wifi_on_exit = False
        try:
            def wrapped_report(step_id: str, percent: int, done_b: int = 0, total_b: int = 0, rate_bps: int | None = None, eta_s: int | None = None) -> None:
                nonlocal cur_step
                cur_step = step_id
                with self.lock:
                    self._tx_phase = step_id
                    if step_id in ("assemble", "boot"):
                        self._tx_ever_wrote = True
                report(step_id, percent, done_b, total_b, rate_bps, eta_s)

            if self.mode == "update":
                unmarked = bool(yudi_assemble.run_update(wrapped_report, self.cancel_evt))
            else:
                unmarked = bool(yudi_assemble.run_install(wrapped_report, self.cancel_evt))

            self.send({
                "screen": "done",
                "mode": self.mode,
                "reboot_in": 10,
                "reserved": [],
                "unmarked": unmarked,
            })
        except boot_slot.Damaged as e:
            traceback.print_exc()
            with self.lock:
                self._gpt_damaged = True
            self.send({
                "screen": "error",
                "step": cur_step,
                "detail": boot_slot.DAMAGED.format(err=e)[:400],
                "log": str(LOG_PATH),
                "no_reboot": True,
            })
        except Exception as e:
            with self.lock:
                cancelled_for_wifi = self._want_wifi_after_cancel and self.cancel_evt.is_set()
            if cancelled_for_wifi:
                print(f"[tx] cleanly cancelled during {cur_step} to switch Wi-Fi", flush=True)
                show_wifi_on_exit = True
            else:
                traceback.print_exc()
                self.send({
                    "screen": "error",
                    "step": cur_step,
                    "detail": str(e)[:400],
                    "log": str(LOG_PATH),
                })
        finally:
            with self.lock:
                self._tx_active = False
                self._tx_phase = "idle"
                self._tx_ever_wrote = False
                self._want_wifi_after_cancel = False
        if show_wifi_on_exit:
            self.show_wifi()

    def loop(self) -> int:
        self.show_welcome()
        assert self.ui.stdout is not None
        for raw in self.ui.stdout:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            act = msg.get("action")
            safe_msg = {k: ("***" if k in ("psk", "password") and v else v) for k, v in msg.items()}
            print(f"[ui->backend] {safe_msg}", flush=True)
            with self.lock:
                if self._gpt_damaged:
                    print(f"[ui->backend] BLOCKED action {act!r} because GPT rollback failed (boot_slot.Damaged)", flush=True)
                    continue
            if act in ("start", "mode"):
                with self.lock:
                    if self._tx_active:
                        continue
                chosen = msg.get("value") or msg.get("mode")
                self.mode = chosen if chosen in ("update", "install") else ("update" if self.info["installed"] else "install")
                self.show_wifi(connecting=None, error=None)
                def _scan_refresh():
                    self.scan_wifi()
                    with self.lock:
                        can_show = (self.cur_screen == "wifi" and not self._tx_active and not self._gpt_damaged)
                    if can_show:
                        self.show_wifi()
                threading.Thread(target=_scan_refresh, daemon=True).start()
            elif act in ("wifi_scan", "scan"):
                with self.lock:
                    if self._tx_active:
                        continue
                def _scan_again():
                    self.scan_wifi()
                    with self.lock:
                        can_show = (self.cur_screen == "wifi" and not self._tx_active and not self._gpt_damaged)
                    if can_show:
                        self.show_wifi()
                threading.Thread(target=_scan_again, daemon=True).start()
            elif act in ("wifi_connect", "connect"):
                with self.lock:
                    if self._tx_active:
                        continue
                ssid = msg.get("ssid", "")
                pw = msg.get("psk") if "psk" in msg else msg.get("password", "")
                proxy = msg.get("proxy", "")
                threading.Thread(target=self.run_connect_bg, args=(ssid, pw or "", proxy or ""), daemon=True).start()
            elif act == "check_update":
                with self.lock:
                    if self._tx_active:
                        continue
                self.show_welcome(update_check={"state": "up_to_date", "version": VERSION})
            elif act == "confirm":
                with self.lock:
                    if self._tx_active:
                        print("[ui->backend] ignored duplicate confirm while transaction active", flush=True)
                        continue
                    self.cancel_evt.clear()
                    self._tx_active = True
                    self._tx_phase = "check"
                    self._tx_ever_wrote = False
                    self._want_wifi_after_cancel = False
                threading.Thread(target=self.run_transaction_bg, daemon=True).start()
            elif act == "back":
                with self.lock:
                    if self._tx_active:
                        continue
                if self.cur_screen == "confirm":
                    self.show_wifi()
                else:
                    self.show_welcome()
            elif act == "change_network":
                with self.lock:
                    if self._tx_active:
                        if self._tx_ever_wrote or self._tx_phase not in ("check", "download"):
                            print(f"[ui->backend] ignored change_network during {self._tx_phase} (wrote={self._tx_ever_wrote})", flush=True)
                            continue
                        self._want_wifi_after_cancel = True
                        self.cancel_evt.set()
                        continue
                self.show_wifi()
            elif act == "retry":
                with self.lock:
                    if self._tx_active:
                        continue
                self.show_welcome()
            elif act == "reboot":
                with self.lock:
                    if self._tx_active:
                        continue
                subprocess.run(["sync"])
                subprocess.run(["reboot", "-f"])
            elif act == "poweroff":
                with self.lock:
                    if self._tx_active:
                        continue
                subprocess.run(["sync"])
                subprocess.run(["poweroff", "-f"])
        return self.ui.wait()


if __name__ == "__main__":
    raise SystemExit(InstallerApp().loop())

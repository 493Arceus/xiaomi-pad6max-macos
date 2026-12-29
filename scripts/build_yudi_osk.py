#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build & 16K-sign unixnu-osk and UnixNUTouchKeyboard.app for Xiaomi Pad 6 Max 14 (yudi).

Adapted from fangjiejiee/xiaomi-pad-6pro-2-macos `scripts/liuqin_osk.py` (with erhai eb92e70
AssistiveControl process-state check in `tools/osk/unixnu-osk.m`).
"""
from __future__ import annotations

import argparse
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "tools/osk"
LABEL = "org.unixnu.osk"
KEYBOARD_ID = "org.unixnu.inputmethod.touchkeyboard"
KEYBOARD = "UnixNUTouchKeyboard"
JOB_RIGHTS = {
    "com.apple.private.accessibility.visuals": True,
    "com.apple.private.security.storage.universalaccess": True,
}
KEYBOARD_RIGHTS = {
    "com.apple.developer.hid.virtual.device": True,
    "com.apple.private.tcc.allow": ["kTCCServicePostEvent"],
}
APPLICATION = f"Input Methods/{KEYBOARD}.app"
TITLE = {"en": "On-Screen Keyboard", "zh-Hans": "屏幕键盘"}
VERSION = "1.0"


def compile_program(source: str, target: str, binary: Path, *frameworks: str) -> None:
    binary.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "xcrun", "--sdk", "macosx", "clang",
            "-target", target,
            "-Wall", "-Wextra", "-Werror", "-O2",
            "-fobjc-arc", "-fblocks",
            f'-DTOUCH_KEYBOARD_ID="{KEYBOARD_ID}"',
            f'-DTOUCH_KEYBOARD_PRODUCT="{KEYBOARD}"',
            f'-DTOUCH_KEYBOARD_APP="/Library/{APPLICATION}"',
            "-Wl,-fatal_warnings",
            str(SOURCE / source),
            *(
                word
                for name in ("AppKit", "Carbon", "CoreFoundation", "CoreGraphics", "Foundation", "IOKit", *frameworks)
                for word in ("-framework", name)
            ),
            "-o", str(binary),
        ],
        check=True,
    )
    binary.chmod(0o755)


def sign(target: Path, page_size: int, entitlements: Path, *options: str) -> None:
    subprocess.run(
        [
            "codesign", "--force", "--sign", "-",
            "--pagesize", str(page_size),
            *options,
            "--entitlements", str(entitlements),
            str(target),
        ],
        check=True,
    )
    subprocess.run(["codesign", "--verify", "--strict", str(target)], check=True)


def write_rights(work: Path, name: str, entitlements: dict) -> Path:
    path = work / f"{name}.entitlements.plist"
    path.write_bytes(plistlib.dumps(entitlements))
    return path


def stage(work: Path, out_root: Path, page_size: int, target: str = "arm64e-apple-macos27.0") -> None:
    """Build signed `bin/unixnu-osk`, `Library/LaunchAgents/org.unixnu.osk.plist`, and `Library/Input Methods/UnixNUTouchKeyboard.app`."""
    binary = out_root / "bin/unixnu-osk"
    compile_program("unixnu-osk.m", target, binary)
    sign(binary, page_size, write_rights(work, "osk", JOB_RIGHTS), "--identifier", LABEL)

    plist = SOURCE / f"{LABEL}.plist"
    job = plistlib.loads(plist.read_bytes())
    if job.get("Label") != LABEL or job.get("ProgramArguments") != [f"/private/var/ngpu/bin/{binary.name}"]:
        raise SystemExit(f"{plist}: unexpected label or ProgramArguments")
    agents = out_root / "Library/LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(plist, agents / plist.name)
    (agents / plist.name).chmod(0o644)

    application = out_root / "Library" / APPLICATION
    shutil.rmtree(application, ignore_errors=True)
    compile_program("TouchKeyboard.m", target, application / "Contents/MacOS" / KEYBOARD, "InputMethodKit", "QuartzCore")
    info = dict(
        CFBundleDevelopmentRegion="en",
        CFBundleDisplayName=TITLE["en"],
        CFBundleExecutable=KEYBOARD,
        CFBundleIdentifier=KEYBOARD_ID,
        CFBundleName=TITLE["en"],
        CFBundlePackageType="APPL",
        CFBundleInfoDictionaryVersion="6.0",
        CFBundleVersion=VERSION,
        CFBundleShortVersionString=VERSION,
        LSMinimumSystemVersion="27.0",
        LSUIElement=True,
        InputMethodType="palette",
        ComponentInvisibleInSystemUI=True,
        InputMethodConnectionName=f"{KEYBOARD_ID}_Connection",
        InputMethodServerControllerClass="TouchKeyboardController",
        tsInputMethodCharacterRepertoireKey=["Latn"],
    )
    (application / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    for language, title in TITLE.items():
        strings = application / f"Contents/Resources/{language}.lproj/InfoPlist.strings"
        strings.parent.mkdir(parents=True, exist_ok=True)
        strings.write_bytes(plistlib.dumps({"CFBundleDisplayName": title, "CFBundleName": title}))
    sign(application, page_size, write_rights(work, "touch-keyboard", KEYBOARD_RIGHTS))
    print(f"Built signed OSK userland (page={page_size}): {binary}, {application}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True, help="Staging root receiving bin/ and Library/")
    ap.add_argument("--pagesize", type=int, default=16384, choices=(4096, 16384))
    ap.add_argument("--target", default="arm64e-apple-macos27.0")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="yudi-osk-") as td:
        stage(Path(td), args.output.resolve(), args.pagesize, args.target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Pack TurnipMetal.bundle + test programs into an NGPUADD2 addon and merge 16K CDHashes into trustcache.

Keeps NativeAdrenoMetal.bundle intact beside TurnipMetal.bundle so `gpu-turnip=1` and `gpu-turnip=0`
can be toggled purely via boot-args without modifying the Data volume.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import build_yudi_v15_addon as addon_mod  # noqa: E402
import merge_addon_trustcache as tc_mod  # noqa: E402


BUNDLE_REL_FILES: list[tuple[str, int]] = [
    ("Contents/Info.plist", 0o644),
    ("Contents/MacOS/TurnipMetal", 0o755),
    ("Contents/Resources/libAdrenoCompiler.dylib", 0o755),
    ("Contents/Resources/compiler.identity", 0o644),
    ("Contents/_CodeSignature/CodeResources", 0o644),
]

PROGRAM_FILES: list[str] = [
    "metal-conformance",
    "metal-bench",
    "metal-rays",
]


def pack_dual_addon(base_addon: Path, turnip_dir: Path, out_addon: Path) -> dict:
    base_files = addon_mod.read_addon(base_addon)
    bundle_root = turnip_dir / "TurnipMetal.bundle"
    if not (bundle_root / "Contents/MacOS/TurnipMetal").is_file():
        raise SystemExit(f"Missing TurnipMetal.bundle under {turnip_dir}")

    new_entries: list[tuple[str, int, bytes]] = []
    for rel, mode in BUNDLE_REL_FILES:
        src = bundle_root / rel
        if not src.is_file():
            raise SystemExit(f"Missing required bundle file: {src}")
        new_entries.append((f"GPUBundles/TurnipMetal.bundle/{rel}", mode, src.read_bytes()))

    prog_root = turnip_dir / "programs"
    for prog in PROGRAM_FILES:
        src = prog_root / prog
        if src.is_file():
            new_entries.append((f"bin/{prog}", 0o755, src.read_bytes()))

    new_names = {n for n, _, _ in new_entries}
    merged = [e for e in base_files if e[0] not in new_names] + new_entries
    addon_mod.write_addon(out_addon, merged)
    return {
        "base_entries": len(base_files),
        "added_entries": len(new_entries),
        "total_entries": len(merged),
        "output_bytes": out_addon.stat().st_size,
    }


def collect_cdhashes(trust_jsons: list[Path]) -> list[str]:
    hashes: list[str] = []
    seen: set[str] = set()
    for p in trust_jsons:
        data = json.loads(p.read_text(encoding="utf-8"))
        candidates: list[str] = []
        if "cdhashes" in data:
            candidates.extend(data["cdhashes"])
        if "cdhash" in data:
            candidates.append(data["cdhash"])
        for entry in data.get("entries", []):
            if "cdhash" in entry:
                candidates.append(entry["cdhash"])
        for h in candidates:
            hl = h.strip().lower()
            if len(hl) != 40:
                raise SystemExit(f"Invalid CDHash {h!r} in {p}")
            if hl not in seen:
                seen.add(hl)
                hashes.append(hl)
    return hashes


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-addon", type=Path, required=True)
    ap.add_argument("--turnip-dir", type=Path, required=True)
    ap.add_argument("--out-addon", type=Path, required=True)
    ap.add_argument("--base-trustcache", type=Path, required=True)
    ap.add_argument("--out-trustcache", type=Path, required=True)
    ap.add_argument("--extra-trust-json", type=Path, action="append", default=[])
    args = ap.parse_args()

    addon_stats = pack_dual_addon(args.base_addon, args.turnip_dir, args.out_addon)
    trust_jsons = [args.turnip_dir / "trust.json", *args.extra_trust_json]
    cdhashes = collect_cdhashes([p for p in trust_jsons if p.is_file()])
    if not cdhashes:
        raise SystemExit("No CDHashes found in trust.json inputs")

    with tempfile.TemporaryDirectory() as td:
        cd_file = Path(td) / "cdhashes.json"
        cd_file.write_text(json.dumps({"cdhashes": cdhashes}, indent=2), encoding="utf-8")
        tc_stats = tc_mod.merge_trustcache(args.base_trustcache, cd_file, args.out_trustcache)

    print(json.dumps({"addon": addon_stats, "trustcache": tc_stats}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

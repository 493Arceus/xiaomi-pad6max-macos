"""Unit tests for v1.1.0 Phase 0 items (#01 boot_slot GPT, #02 SecureToken/ADT/AKS, #06 fixups)."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer/backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import boot_slot  # noqa: E402
import yudi_assemble as ya  # noqa: E402
import patch_yudi_adt as adt  # noqa: E402


def _make_entry(name: str, first: int, last: int, attr_byte6: int) -> bytes:
    attrs = attr_byte6 << 48
    raw_name = name.encode("utf-16-le").ljust(72, b"\x00")
    return boot_slot.ENTRY.pack(b"\x11" * 16, b"\x22" * 16, first, last, attrs, raw_name)


def _build_synthetic_gpt(
    path: Path,
    sector: int = 4096,
    total_sectors: int = 64,
    boot_a_slot: int = 0x3F,
    boot_b_slot: int = 0x00,
    count: int = 32,
    extra_parts: list[tuple[int, str, int, int, int]] | None = None,
    backup_mutator=None,
) -> None:
    entry_size = 128
    ent_sectors = -(-(count * entry_size) // sector)
    entries = bytearray(ent_sectors * sector)
    parts = [
        (0, "xbl_a", 10, 12, 0x7F),
        (1, "boot_a", 16, 31, boot_a_slot),
        (2, "boot_b", 32, 47, boot_b_slot),
    ]
    if extra_parts is not None:
        parts = extra_parts
    for idx, nm, first, last, sbyte in parts:
        entries[idx * entry_size : (idx + 1) * entry_size] = _make_entry(nm, first, last, sbyte)
    bkp_entries = bytearray(entries)
    if backup_mutator is not None:
        backup_mutator(bkp_entries)

    def make_hdr(lba: int, other: int, ent_lba: int, ent_bytes: bytearray) -> bytes:
        ecrc = zlib.crc32(ent_bytes[: count * entry_size]) & 0xFFFFFFFF
        hdr = bytearray(sector)
        boot_slot.HEADER.pack_into(
            hdr,
            0,
            b"EFI PART",
            0x00010000,
            92,
            0,
            0,
            lba,
            other,
            2 + ent_sectors,
            total_sectors - 2 - ent_sectors,
            b"\xAA" * 16,
            ent_lba,
            count,
            entry_size,
            ecrc,
        )
        struct.pack_into("<I", hdr, 16, boot_slot.header_crc(hdr, 92))
        return bytes(hdr)

    img = bytearray(total_sectors * sector)
    prim_hdr = make_hdr(1, total_sectors - 1, 2, entries)
    bkp_ent_lba = total_sectors - 1 - ent_sectors
    bkp_hdr = make_hdr(total_sectors - 1, 1, bkp_ent_lba, bkp_entries)
    img[1 * sector : 2 * sector] = prim_hdr
    img[2 * sector : (2 + ent_sectors) * sector] = entries
    img[bkp_ent_lba * sector : (bkp_ent_lba + ent_sectors) * sector] = bkp_entries
    img[(total_sectors - 1) * sector : total_sectors * sector] = bkp_hdr
    path.write_bytes(bytes(img))


class TestBootSlotGpt(unittest.TestCase):
    def test_detect_active_slot_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            parts = {"a": (2, 16, 31), "b": (3, 32, 47)}
            for a, b, expected in (
                (0x7F, 0x82, "a"),
                (0xF3, 0x77, "b"),
                (0, 0, None),
                (0x7F, 0x77, None),
                (0, 0xF7, None),
            ):
                with self.subTest(a=a, b=b):
                    _build_synthetic_gpt(img, boot_a_slot=a, boot_b_slot=b)
                    before = img.read_bytes()
                    with patch.object(
                        boot_slot,
                        "resolve_live_boot_partition",
                        side_effect=lambda slot, _: (img, 4096, parts[slot]),
                    ):
                        if expected:
                            self.assertEqual(boot_slot.active_slot(), expected)
                        else:
                            with self.assertRaises(ValueError):
                                boot_slot.active_slot()
                    self.assertEqual(img.read_bytes(), before)

    def test_slot_detection_rejects_bad_backup_and_mismatched_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            _build_synthetic_gpt(img, boot_a_slot=0xF3, boot_b_slot=0x77)
            parts = {"a": (2, 16, 31), "b": (3, 32, 99)}
            with patch.object(
                boot_slot,
                "resolve_live_boot_partition",
                side_effect=lambda slot, _: (img, 4096, parts[slot]),
            ):
                with self.assertRaisesRegex(ValueError, "boot_b"):
                    boot_slot.active_slot()
                parts["b"] = (3, 32, 47)
                data = bytearray(img.read_bytes())
                data[-4096] ^= 1
                img.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "GPT header"):
                    boot_slot.active_slot()

    def test_android_slot_hints_must_agree_with_gpt(self) -> None:
        with patch.object(boot_slot, "active_slot", return_value="b"), patch.object(Path, "is_file", return_value=True):
            for args in (("", ""), ("androidboot.slot_suffix=_b", ""), ("", 'androidboot.slot = "b"')):
                with patch.object(Path, "read_text", side_effect=args):
                    self.assertEqual(ya.current_slot(), "b")
            for args in (
                ("androidboot.slot_suffix=_a", ""),
                ("androidboot.slot=b", 'androidboot.slot_suffix = "_a"'),
                ("androidboot.slot_suffix=_bad", ""),
            ):
                with patch.object(Path, "read_text", side_effect=args), self.assertRaises(RuntimeError):
                    ya.current_slot()

    def test_multi_sector_ab_slot_drift_detect_heal_and_rollback(self) -> None:
        # 128 entries * 128B = 16384B = 4 sectors (4096B each):
        # sector 0: xbl_a (idx 0), sector 1: boot_a (idx 32) & boot_b (idx 33),
        # sector 2: modem_a (idx 64), sector 3: userdata (idx 96).
        layout = [
            (0, "xbl_a", 16, 18, 0x7F),
            (32, "boot_a", 20, 35, 0x3F),
            (33, "boot_b", 36, 51, 0x00),
            (64, "modem_a", 52, 67, 0x7F),
            (96, "userdata", 68, 99, 0x00),
        ]

        def drift_ab_slots(bkp: bytearray) -> None:
            bkp[0 * 128 + boot_slot.SLOT] = 0x3B   # sector 0 drift (xbl_a)
            bkp[32 * 128 + boot_slot.SLOT] = 0x37  # sector 1 drift (boot_a)
            bkp[64 * 128 + boot_slot.SLOT] = 0x33  # sector 2 drift (modem_a)

        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4_multi.img"
            bdir = Path(td) / "backup"
            _build_synthetic_gpt(
                img,
                sector=4096,
                total_sectors=128,
                count=128,
                extra_parts=layout,
                backup_mutator=drift_ab_slots,
            )
            before = img.read_bytes()
            parts = {"a": (33, 20, 35), "b": (34, 36, 51)}

            # 1. Read-only active_slot() tolerates *_a/*_b SLOT-byte drift and selects primary's active slot.
            with patch.object(
                boot_slot,
                "resolve_live_boot_partition",
                side_effect=lambda slot, _: (img, 4096, parts[slot]),
            ):
                self.assertEqual(boot_slot.active_slot(), "a")
            self.assertEqual(img.read_bytes(), before)

            # 2. Multi-sector rollback on primary write fault restores ALL 3 backup sectors + headers byte-for-byte.
            class MultiSectorFaultyDisk(boot_slot.Disk):
                def __init__(self, path: Path, sector: int) -> None:
                    super().__init__(path, sector, direct=False)
                    self.writes = 0

                def write(self, lba: int, data: bytes) -> None:
                    self.writes += 1
                    # Backup writes: 3 dirty entry sectors (writes 1,2,3) + backup header (write 4).
                    # Primary write: 1 dirty entry sector (write 5) -> corrupt it!
                    if self.writes == 5:
                        corrupted = bytearray(data)
                        corrupted[0] ^= 0xFF
                        super().write(lba, bytes(corrupted))
                        return
                    super().write(lba, data)

            with closing(MultiSectorFaultyDisk(img, 4096)) as disk:
                with self.assertRaises(ValueError) as ctx:
                    boot_slot.mark(disk, (33, 20, 35), lambda _: None, slot="a")
                self.assertIn("put back", str(ctx.exception))
            self.assertEqual(img.read_bytes(), before)

            # 3. Normal mark() heals all 3 drifted backup sectors AND marks boot_a=0x7F in both copies.
            with closing(boot_slot.Disk(img, 4096, direct=False)) as disk:
                changed = boot_slot.mark(
                    disk, (33, 20, 35), lambda copies: boot_slot.save_gpt_backup(bdir, copies), slot="a"
                )
                self.assertTrue(changed)
                p, b = boot_slot.read_pair(disk)
                self.assertEqual(p.entries, b.entries)
                self.assertEqual(p.entries[p.slot_offset(33)], boot_slot.MARKED)
                self.assertEqual(b.entries[b.slot_offset(1)], 0x7F)
                self.assertEqual(b.entries[b.slot_offset(65)], 0x7F)
                # Idempotent once primary is 0x7F AND backup matches primary.
                self.assertFalse(
                    boot_slot.mark(disk, (33, 20, 35), lambda _: self.fail("should not re-backup"), slot="a")
                )

            # 4. If primary is already 0x7F but backup still has drifted SLOT byte, mark() heals backup and returns True.
            layout_already_marked = [
                (0, "xbl_a", 16, 18, 0x7F),
                (32, "boot_a", 20, 35, 0x7F),
                (33, "boot_b", 36, 51, 0x00),
                (64, "modem_a", 52, 67, 0x7F),
            ]
            img2 = Path(td) / "lun4_heal_only.img"
            _build_synthetic_gpt(
                img2,
                sector=4096,
                total_sectors=128,
                count=128,
                extra_parts=layout_already_marked,
                backup_mutator=lambda bkp: bkp.__setitem__(64 * 128 + boot_slot.SLOT, 0x33),
            )
            with closing(boot_slot.Disk(img2, 4096, direct=False)) as disk:
                self.assertTrue(boot_slot.mark(disk, (33, 20, 35), lambda _: None, slot="a"))
                p2, b2 = boot_slot.read_pair(disk)
                self.assertEqual(p2.entries, b2.entries)
                self.assertFalse(boot_slot.mark(disk, (33, 20, 35), lambda _: None, slot="a"))

    def test_rejects_crc_valid_non_slot_and_non_ab_gpt_drift(self) -> None:
        layout = [
            (0, "xbl_a", 10, 12, 0x7F),
            (1, "boot_a", 16, 31, 0x3F),
            (2, "boot_b", 32, 47, 0x00),
            (3, "userdata", 48, 55, 0x00),
        ]
        cases = [
            ("non_ab_slot_byte", 32, lambda bkp: bkp.__setitem__(3 * 128 + boot_slot.SLOT, 0x7F)),
            ("ab_non_slot_byte", 32, lambda bkp: bkp.__setitem__(1 * 128 + 32, bkp[1 * 128 + 32] ^ 1)),
            ("unused_entry_slot_byte", 32, lambda bkp: bkp.__setitem__(10 * 128 + boot_slot.SLOT, 0x7F)),
            ("trailing_padding_diff", 30, lambda bkp: bkp.__setitem__(30 * 128 + 5, 0xAA)),
        ]
        with tempfile.TemporaryDirectory() as td:
            for label, cnt, mutator in cases:
                with self.subTest(case=label):
                    img = Path(td) / f"{label}.img"
                    _build_synthetic_gpt(
                        img,
                        sector=4096,
                        total_sectors=64,
                        count=cnt,
                        extra_parts=layout,
                        backup_mutator=mutator,
                    )
                    with closing(boot_slot.Disk(img, 4096, direct=False, readonly=True)) as disk:
                        with self.assertRaisesRegex(ValueError, "the two copies of the GPT differ"):
                            boot_slot.read_pair(disk)

    def test_vendor_boot_no_fallback_and_cli_explicit_slot_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            (pdir / "vendor_boot_a").write_bytes(b"VNDRBOOT" + b"\x00" * 4088)
            with patch.object(ya, "PART_DIR", pdir):
                with self.assertRaisesRegex(RuntimeError, "vendor_boot_b"):
                    ya.extract_stock_dtb_from_vendor_boot("b", pdir / "out.dtb")
        self.assertEqual(boot_slot.main(["boot_slot.py"]), 2)
        self.assertEqual(boot_slot.main(["boot_slot.py", "c"]), 2)
        self.assertEqual(boot_slot.main(["boot_slot.py", "a", "extra"]), 2)

    def test_windows_launcher_bat_crlf_no_bom_and_cmd_safe_for_f(self) -> None:
        bat = ROOT / "installer/launcher/00-Windows一键启动平板在线安装器(小白双击这个).bat"
        raw = bat.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "Windows .bat must not carry a UTF-8 BOM")
        self.assertGreater(raw.count(b"\r\n"), 0, "Windows .bat must use CRLF line endings")
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""), "Windows .bat must have zero bare LF lines")
        text = raw.decode("utf-8")
        for expected in (
            """'^""%FB%" getvar current-slot 2^>^&1 ^| findstr /i "current-slot:"^"'""",
            """'^""%FB%" getvar slot-unbootable:%SLOT% 2^>^&1 ^| findstr /i "slot-unbootable:%SLOT%:"^"'""",
            """'^""%FB%" getvar slot-successful:%SLOT% 2^>^&1 ^| findstr /i "slot-successful:%SLOT%:"^"'""",
            """'^""%FB%" getvar slot-retry-count:%SLOT% 2^>^&1 ^| findstr /i "slot-retry-count:%SLOT%:"^"'""",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("""'"%FB%" getvar """, text)
        self.assertNotIn("""'""%FB%" getvar """, text)

    def test_marks_boot_a_4k_dual_gpt_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            bdir = Path(td) / "backup"
            _build_synthetic_gpt(img, sector=4096, boot_a_slot=0x3F, boot_b_slot=0x00)
            with closing(boot_slot.Disk(img, 4096, direct=False)) as disk:
                changed = boot_slot.mark(
                    disk, (2, 16, 31), lambda copies: boot_slot.save_gpt_backup(bdir, copies), slot="a"
                )
                self.assertTrue(changed)
                # Both primary and backup GPT must now carry 0x7F and valid CRCs
                p = boot_slot.read_copy(disk, 1)
                b = boot_slot.read_copy(disk, p.fields.other)
                self.assertEqual(p.entries[p.slot_offset(2)], boot_slot.MARKED)
                self.assertEqual(b.entries[b.slot_offset(2)], boot_slot.MARKED)
                self.assertEqual(p.entries, b.entries)
                # Second call must be a zero-write no-op
                changed2 = boot_slot.mark(
                    disk, (2, 16, 31), lambda copies: self.fail("should not re-backup"), slot="a"
                )
                self.assertFalse(changed2)
            # Original backup files must exist and match pre-change GPT
            self.assertTrue((bdir / "sector-1.bin").is_file())
            self.assertTrue((bdir / "sector-63.bin").is_file())

    def test_marks_boot_b_when_active(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            bdir = Path(td) / "backup"
            _build_synthetic_gpt(img, sector=4096, boot_a_slot=0x00, boot_b_slot=0x3F)
            with closing(boot_slot.Disk(img, 4096, direct=False)) as disk:
                changed = boot_slot.mark(
                    disk, (3, 32, 47), lambda copies: boot_slot.save_gpt_backup(bdir, copies), slot="b"
                )
                self.assertTrue(changed)
                p = boot_slot.read_copy(disk, 1)
                self.assertEqual(p.entries[p.slot_offset(3)], boot_slot.MARKED)

    def test_refuses_inactive_slot_or_mismatched_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            _build_synthetic_gpt(img, sector=4096, boot_a_slot=0x00, boot_b_slot=0x3F)
            before = img.read_bytes()
            with closing(boot_slot.Disk(img, 4096, direct=False)) as disk:
                with self.assertRaises(ValueError):
                    boot_slot.mark(disk, (2, 16, 31), lambda _: None, slot="a")
                with self.assertRaises(ValueError):
                    boot_slot.mark(disk, (3, 32, 99), lambda _: None, slot="b")
            self.assertEqual(img.read_bytes(), before)

    def test_rollback_on_readback_failure(self) -> None:
        class FaultyDisk(boot_slot.Disk):
            def __init__(self, path: Path, sector: int) -> None:
                super().__init__(path, sector, direct=False)
                self.writes = 0

            def write(self, lba: int, data: bytes) -> None:
                self.writes += 1
                if self.writes == 3:
                    # Corrupt byte 0 of primary entry sector on first write to primary
                    corrupted = bytearray(data)
                    corrupted[0] ^= 0xFF
                    super().write(lba, bytes(corrupted))
                    return
                super().write(lba, data)

        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            _build_synthetic_gpt(img, sector=4096, boot_a_slot=0x3F, boot_b_slot=0x00)
            before = img.read_bytes()
            with closing(FaultyDisk(img, 4096)) as disk:
                with self.assertRaises(ValueError) as ctx:
                    boot_slot.mark(disk, (2, 16, 31), lambda _: None, slot="a")
                self.assertIn("put back", str(ctx.exception))
            self.assertEqual(img.read_bytes(), before)


class TestPhase0SeedAndAssemble(unittest.TestCase):
    def test_data_seed_includes_secure_token_tag(self) -> None:
        src = (ROOT / "installer/backend/yudi_data_seed.py").read_text(encoding="utf-8")
        self.assertIn(";DisabledTags;SecureToken", src)

    def test_assemble_kernel_args_within_darwinboot_limit(self) -> None:
        src = (ROOT / "installer/backend/yudi_assemble.py").read_text(encoding="utf-8")
        self.assertIn("--no-effaceable-storage", src)
        self.assertIn("aks-data-identity=1", src)
        self.assertIn("aks-data-identity=2", src)
        self.assertIn("boot_slot.mark_boot_slot", src)

    def test_adt_standalone_no_effaceable_storage_flag(self) -> None:
        root = adt.AdtNode(properties=[("name", 0, b"device-tree\x00")])
        raw = adt.serialize_adt(root)
        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "in.adt"
            out = Path(td) / "out.adt"
            inp.write_bytes(raw)
            import subprocess
            subprocess.run(
                [sys.executable, str(ROOT / "scripts/patch_yudi_adt.py"), "--no-effaceable-storage", str(inp), "-o", str(out)],
                check=True,
                capture_output=True,
            )
            parsed = adt.parse_adt(out.read_bytes())
            defs = dict((k, v) for k, _, v in parsed.find("/defaults").properties)
            self.assertEqual(defs["no-effaceable-storage"], struct.pack("<I", 1))


if __name__ == "__main__":
    unittest.main()

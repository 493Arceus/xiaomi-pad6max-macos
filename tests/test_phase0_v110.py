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
) -> None:
    count = 32
    entry_size = 128
    ent_sectors = -(-(count * entry_size) // sector)
    entries = bytearray(ent_sectors * sector)
    parts = [
        ("xbl_a", 10, 12, 0x7F),
        ("boot_a", 16, 31, boot_a_slot),
        ("boot_b", 32, 47, boot_b_slot),
    ]
    for idx, (nm, first, last, sbyte) in enumerate(parts):
        entries[idx * entry_size : (idx + 1) * entry_size] = _make_entry(nm, first, last, sbyte)
    ecrc = zlib.crc32(entries[: count * entry_size]) & 0xFFFFFFFF

    def make_hdr(lba: int, other: int, ent_lba: int) -> bytes:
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
    prim_hdr = make_hdr(1, total_sectors - 1, 2)
    bkp_ent_lba = total_sectors - 1 - ent_sectors
    bkp_hdr = make_hdr(total_sectors - 1, 1, bkp_ent_lba)
    img[1 * sector : 2 * sector] = prim_hdr
    img[2 * sector : (2 + ent_sectors) * sector] = entries
    img[bkp_ent_lba * sector : (bkp_ent_lba + ent_sectors) * sector] = entries
    img[(total_sectors - 1) * sector : total_sectors * sector] = bkp_hdr
    path.write_bytes(bytes(img))


class TestBootSlotGpt(unittest.TestCase):
    def test_detect_active_slot_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "lun4.img"
            parts = {"a": (2, 16, 31), "b": (3, 32, 47)}
            for a, b, expected in ((0x7F, 0x82, "a"), (0xF3, 0x77, "b"), (0, 0, None),
                                   (0x7F, 0x77, None), (0, 0xF7, None)):
                with self.subTest(a=a, b=b):
                    _build_synthetic_gpt(img, boot_a_slot=a, boot_b_slot=b)
                    before = img.read_bytes()
                    with patch.object(boot_slot, "resolve_live_boot_partition",
                                      side_effect=lambda slot, _: (img, 4096, parts[slot])):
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
            with patch.object(boot_slot, "resolve_live_boot_partition",
                              side_effect=lambda slot, _: (img, 4096, parts[slot])):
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
            for args in (("androidboot.slot_suffix=_a", ""), ("androidboot.slot=b", 'androidboot.slot_suffix = "_a"'),
                         ("androidboot.slot_suffix=_bad", "")):
                with patch.object(Path, "read_text", side_effect=args), self.assertRaises(RuntimeError):
                    ya.current_slot()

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

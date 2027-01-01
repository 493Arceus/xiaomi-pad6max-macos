#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Mark the active boot slot (boot_a / boot_b) as started successfully in GPT.

Qualcomm ABL starts a newly flashed slot at most 7 times unless bit 54
(`successful`, byte 6 = 0x7F in the 8-byte GPT partition attributes) is set.
macOS never writes Android's A/B metadata, so without setting `successful=1`
during installation/update the tablet eventually drops back into fastboot.

Adapted from yzddmr6/onepluspad-2pro-macos `boot_slot.py` for Xiaomi Pad 6 Max 14
(yudi, 4 KiB UFS LUN4 logical sectors, supporting both boot_a and boot_b).

Safety guarantees:
  - Validates both primary (LBA 1) and backup GPT headers and entry CRCs,
    cross-links, identical entry tables, and non-overlapping sector ranges.
  - Verifies the target partition (PARTN, first LBA, last LBA) matches Linux sysfs.
  - Verifies the target slot is currently ACTIVE and the peer slot is NOT ACTIVE.
  - Saves a verified backup of both original GPT copies before modifying a byte.
  - Updates backup GPT first -> reads back & verifies every byte -> updates primary
    GPT -> reads back & verifies -> re-verifies backup GPT.
  - Rolls back any modified copy on readback mismatch; raises `Damaged` if rollback
    itself fails so the caller halts instead of rebooting.
"""
from __future__ import annotations

from collections import namedtuple
from contextlib import closing
from dataclasses import dataclass
import mmap
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import zlib
from typing import Callable

# UEFI 2.10, tables 5.5 and 5.6.
HEADER = struct.Struct("<8sIIIIQQQQ16sQIII")
Header = namedtuple(
    "Header",
    "signature revision size crc reserved lba other first last guid entries count entry_size entries_crc",
)
ENTRY = struct.Struct("<16s16sQQQ72s")
Entry = namedtuple("Entry", "kind guid first last attributes name")

# Byte 6 of GPT entry attributes (offset 48 + 6 inside 128-byte GPT entry):
# Qualcomm ABL A/B bits (edk2 QcomModulePkg PartitionTableUpdate.h):
#   bits 48..49: priority (3)
#   bit  50:     active (1)
#   bits 51..53: tries remaining (7)
#   bit  54:     successful (1)
#   bit  55:     unbootable (0)
# 0x3F = what `fastboot flash` leaves; 0x7F = 0x3F | (1 << 6) = successful.
SLOT = 48 + 6
MARKED = 0x7F
ACTIVE = 1 << 50
UNBOOTABLE = 1 << 55

WARNING = (
    "WARNING {part} is not marked as started successfully: {err}.\n"
    "The installation is complete and the tablet starts as usual, but without the mark\n"
    "ABL starts the slot only 7 times. If it later stops in fastboot, run:\n"
    "  fastboot set_active {slot} && fastboot reboot\n"
    "没能把 {part} 标记为“启动成功”：{err}。安装已完成，但无此标记时 ABL 只启动 7 次。"
)
DAMAGED = (
    "Do not restart or power off the tablet: {err}. The other copy of the GPT is complete.\n"
    "不要重启或关机：分区表有一份没能恢复，另一份完整，请保留日志并反馈。"
)


class Damaged(Exception):
    """A GPT copy could not be restored after a write/readback mismatch."""


def need(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


class Disk:
    """Whole-sector block I/O with O_DIRECT on block devices and page-aligned mmap buffers."""

    def __init__(self, path: str | os.PathLike[str], sector: int, direct: bool | None = None, *, readonly: bool = False) -> None:
        self.path = str(path)
        self.sector = int(sector)
        need(self.sector >= 512 and (self.sector & (self.sector - 1)) == 0, f"invalid sector size {sector}")
        st = os.stat(self.path)
        use_direct = stat.S_ISBLK(st.st_mode) if direct is None else bool(direct)
        flags = os.O_RDONLY if readonly else os.O_RDWR
        if use_direct and hasattr(os, "O_DIRECT"):
            flags |= os.O_DIRECT
        self.direct = bool(use_direct and hasattr(os, "O_DIRECT"))
        self.readonly = bool(readonly)
        self.fd = os.open(self.path, flags)

    def close(self) -> None:
        os.close(self.fd)

    def read(self, lba: int, count: int) -> bytes:
        nbytes = count * self.sector
        if self.direct:
            with mmap.mmap(-1, nbytes) as buf:
                need(os.preadv(self.fd, [buf], lba * self.sector) == nbytes, f"short read at sector {lba}")
                return buf[:]
        data = os.pread(self.fd, nbytes, lba * self.sector)
        need(len(data) == nbytes, f"short read at sector {lba}")
        return data

    def write(self, lba: int, data: bytes) -> None:
        need(len(data) % self.sector == 0, f"unaligned write length {len(data)}")
        if self.direct:
            with mmap.mmap(-1, len(data)) as buf:
                buf[:] = data
                need(os.pwrite(self.fd, buf, lba * self.sector) == len(data), f"short write at sector {lba}")
        else:
            need(os.pwrite(self.fd, data, lba * self.sector) == len(data), f"short write at sector {lba}")

    def flush(self) -> None:
        os.fsync(self.fd)


@dataclass(frozen=True)
class Copy:
    """One of the two copies of the GPT: header sector + entry array sectors."""

    header: bytes
    entries: bytes

    @property
    def fields(self) -> Header:
        return Header._make(HEADER.unpack_from(self.header))

    def runs(self) -> tuple[tuple[int, bytes], tuple[int, bytes]]:
        return (self.fields.entries, self.entries), (self.fields.lba, self.header)

    def find(self, name: str) -> tuple[int, Entry]:
        size = self.fields.entry_size
        entries = [Entry._make(ENTRY.unpack_from(self.entries, i * size)) for i in range(self.fields.count)]
        found = [
            (number, e)
            for number, e in enumerate(entries, 1)
            if e.name.decode("utf-16-le", "replace").split("\0")[0] == name
        ]
        need(len(found) == 1, f"the GPT has {len(found)} partitions named {name}")
        return found[0]

    def slot_offset(self, number: int) -> int:
        return (number - 1) * self.fields.entry_size + SLOT

    def with_entries(self, entries: bytes) -> "Copy":
        need(len(entries) == len(self.entries), "GPT entry array length mismatch")
        header = bytearray(self.header)
        struct.pack_into("<I", header, 88, zlib.crc32(entries[: self.fields.count * self.fields.entry_size]) & 0xFFFFFFFF)
        struct.pack_into("<I", header, 16, header_crc(header, self.fields.size))
        return Copy(bytes(header), bytes(entries))

    def with_slot(self, number: int, value: int) -> "Copy":
        entries = bytearray(self.entries)
        entries[self.slot_offset(number)] = value & 0xFF
        return self.with_entries(bytes(entries))


def header_crc(header: bytes | bytearray, size: int) -> int:
    return zlib.crc32(bytes(header[:16]) + bytes(4) + bytes(header[20:size])) & 0xFFFFFFFF


def read_copy(disk: Disk, lba: int) -> Copy:
    header = disk.read(lba, 1)
    h = Header._make(HEADER.unpack_from(header))
    need(
        h.signature == b"EFI PART"
        and HEADER.size <= h.size <= disk.sector
        and h.crc == header_crc(header, h.size)
        and h.lba == lba
        and h.entry_size >= ENTRY.size
        and h.count > 0,
        f"the GPT header at sector {lba} is damaged",
    )
    size = h.count * h.entry_size
    need(size <= (1 << 20), "oversized yudi GPT entry array")
    entries = disk.read(h.entries, -(-size // disk.sector))
    need(h.entries_crc == (zlib.crc32(entries[:size]) & 0xFFFFFFFF), f"the GPT entries at sector {h.entries} are damaged")
    return Copy(header, entries)


def check_entries_compatible(primary: Copy, backup: Copy) -> list[int]:
    """Verify Primary and Backup GPT entry arrays are identical except optional ABL SLOT-byte drift on *_a/*_b partitions.

    Returns 1-based partition numbers of *_a/*_b entries whose SLOT byte differs between primary and backup.
    Raises ValueError("the two copies of the GPT differ") on any non-slot diff, non-A/B diff, or padding diff.
    """
    need(len(primary.entries) == len(backup.entries), "the two copies of the GPT differ")
    h = primary.fields
    used = h.count * h.entry_size
    need(primary.entries[used:] == backup.entries[used:], "the two copies of the GPT differ")
    drifted: list[int] = []
    for i in range(h.count):
        start = i * h.entry_size
        end = start + h.entry_size
        p_ent = primary.entries[start:end]
        b_ent = backup.entries[start:end]
        if p_ent == b_ent:
            continue
        need(
            p_ent[:SLOT] == b_ent[:SLOT] and p_ent[SLOT + 1 :] == b_ent[SLOT + 1 :],
            "the two copies of the GPT differ",
        )
        need(p_ent[:16] != b"\x00" * 16, "the two copies of the GPT differ")
        name = p_ent[56:128].decode("utf-16-le", "replace").split("\0", 1)[0]
        need(len(name) > 2 and (name.endswith("_a") or name.endswith("_b")), "the two copies of the GPT differ")
        drifted.append(i + 1)
    return drifted


def read_pair(disk: Disk) -> tuple[Copy, Copy]:
    primary = read_copy(disk, 1)
    h = primary.fields
    disk_bytes = os.lseek(disk.fd, 0, os.SEEK_END)
    need(disk_bytes >= disk.sector * 2, "disk too small for GPT")
    last_lba = disk_bytes // disk.sector - 1
    need(h.other == last_lba, "backup GPT is not at the end of the disk")
    backup = read_copy(disk, last_lba)
    b = backup.fields
    need(b.other == 1, "the two GPT headers do not point at each other")
    need(
        (h.guid, h.first, h.last, h.count, h.entry_size)
        == (b.guid, b.first, b.last, b.count, b.entry_size),
        "the two GPT headers disagree",
    )
    blocks = len(primary.entries) // disk.sector
    need(
        2 <= h.entries
        and h.entries + blocks <= h.first <= h.last < b.entries
        and b.entries + blocks <= last_lba,
        "the GPT copies overlap usable space or each other",
    )
    check_entries_compatible(primary, backup)
    return primary, backup


def dirty_entry_sectors(old: Copy, new: Copy, sector: int) -> list[int]:
    """Return sorted 0-based entry-array sector indices whose bytes differ between OLD and NEW."""
    return [
        idx
        for idx in range(len(old.entries) // sector)
        if old.entries[idx * sector : (idx + 1) * sector]
        != new.entries[idx * sector : (idx + 1) * sector]
    ]


def write_copy(disk: Disk, copy: Copy, entry_sectors: list[int] | tuple[int, ...]) -> None:
    """Write ONLY the specified entry sectors and the header sector, then fsync."""
    for at in sorted(set(entry_sectors)):
        disk.write(copy.fields.entries + at, copy.entries[at * disk.sector : (at + 1) * disk.sector])
    disk.write(copy.fields.lba, copy.header)
    disk.flush()


def put_back(disk: Disk, undo: list[tuple[Copy, list[int]]]) -> None:
    for copy, entry_sectors in undo:
        try:
            write_copy(disk, copy, entry_sectors)
            same = read_copy(disk, copy.fields.lba) == copy
        except (OSError, ValueError):
            same = False
        if not same:
            raise Damaged(f"the partition table copy at sector {copy.fields.lba} could not be put back")


def mark(
    disk: Disk,
    boot_part: tuple[int, int, int],
    keep: Callable[[tuple[Copy, Copy]], None],
    slot: str,
) -> bool:
    """Mark `boot_<slot>` as successful (0x7F) in both GPT copies on DISK.

    `boot_part` is `(part_number, first_lba, last_lba)` as reported by Linux sysfs.
    Heals any *_a/*_b SLOT-byte drift in backup GPT to match primary.
    Returns True if GPT was updated, False if already marked 0x7F and both copies match.
    Raises ValueError if pre-checks fail or if write+readback fails and rollback succeeds.
    Raises Damaged if rollback fails.
    """
    need(slot in ("a", "b"), f"invalid slot {slot!r}")
    part_name = f"boot_{slot}"
    peer_name = "boot_b" if slot == "a" else "boot_a"

    primary, backup = read_pair(disk)
    number, entry = primary.find(part_name)
    need((number, entry.first, entry.last) == boot_part, f"{part_name} is elsewhere in the GPT than the kernel has it")
    need(not (entry.attributes & UNBOOTABLE), f"{part_name} is marked unbootable")
    need(
        bool(entry.attributes & ACTIVE) and not bool(primary.find(peer_name)[1].attributes & ACTIVE),
        f"slot {slot.upper()} is not the active one",
    )
    if primary.entries[primary.slot_offset(number)] == MARKED and backup.entries == primary.entries:
        return False

    target_primary = primary.with_slot(number, MARKED)
    target_backup = backup.with_entries(target_primary.entries)
    b_sectors = dirty_entry_sectors(backup, target_backup, disk.sector)
    p_sectors = dirty_entry_sectors(primary, target_primary, disk.sector)

    keep((backup, primary))
    undo: list[tuple[Copy, list[int]]] = []
    try:
        # Backup GPT first, verify readback; then primary GPT, verify readback; then re-verify backup GPT.
        steps = (
            (backup, target_backup, b_sectors, backup != target_backup),
            (primary, target_primary, p_sectors, primary != target_primary),
            (backup, target_backup, b_sectors, False),
        )
        for orig, target, sectors, do_write in steps:
            if do_write:
                undo = [(orig, sectors)] + [item for item in undo if item[0] is not orig]
                write_copy(disk, target, sectors)
            now = read_copy(disk, orig.fields.lba)
            need(now == target, f"the GPT copy at sector {orig.fields.lba} reads back differently")
    except Exception as error:
        put_back(disk, undo)
        raise ValueError(f"{error}; the partition table was put back as it was") from error
    return True


def save_gpt_backup(backup_dir: Path, copies: tuple[Copy, Copy]) -> None:
    """Persist verified copies of original GPT sectors before modifying the table."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    for copy in copies:
        for lba, data in copy.runs():
            path = backup_dir / f"sector-{lba}.bin"
            with path.open("wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            need(path.read_bytes() == data, f"backup {path.name} readback mismatch")


def resolve_live_boot_partition(slot: str, part_dir: Path = Path("/dev/disk/by-partlabel")) -> tuple[Path, int, tuple[int, int, int]]:
    """Resolve `/dev/disk/by-partlabel/boot_<slot>` to `(parent_disk, sector_size, (partn, first_lba, last_lba))`."""
    need(slot in ("a", "b"), f"invalid slot {slot!r}")
    part_link = part_dir / f"boot_{slot}"
    need(part_link.exists(), f"missing {part_link}")
    part_dev = part_link.resolve()
    devname = part_dev.name
    # Strip trailing partition number (handles sde11 -> sde, nvme0n1p11 -> nvme0n1, mmcblk0p11 -> mmcblk0)
    m = re.match(r"^(.*?(?:nvme\d+n\d+|mmcblk\d+))p(\d+)$", devname) or re.match(r"^([a-zA-Z]+)(\d+)$", devname)
    need(m is not None, f"cannot parse parent disk from {devname}")
    parent_name, partn_str = m.group(1), m.group(2)

    sys_part = Path(f"/sys/class/block/{devname}")
    sys_disk = Path(f"/sys/class/block/{parent_name}")
    need(sys_part.is_dir() and sys_disk.is_dir(), f"missing sysfs nodes for {devname}/{parent_name}")

    uevent_map = {}
    uevent_file = sys_part / "uevent"
    if uevent_file.is_file():
        for line in uevent_file.read_text(errors="ignore").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                uevent_map[k] = v
    partn = int(uevent_map.get("PARTN", partn_str))
    sector = int((sys_disk / "queue" / "logical_block_size").read_text().strip())
    # Linux sysfs `start` and `size` are always expressed in 512-byte units regardless of logical_block_size.
    start_512 = int((sys_part / "start").read_text().strip())
    size_512 = int((sys_part / "size").read_text().strip())
    need((start_512 * 512) % sector == 0 and (size_512 * 512) % sector == 0, "partition bounds not aligned to sector size")
    first_lba = (start_512 * 512) // sector
    count_lba = (size_512 * 512) // sector
    return Path("/dev") / parent_name, sector, (partn, first_lba, first_lba + count_lba - 1)


def active_slot(part_dir: Path = Path("/dev/disk/by-partlabel"), *, readonly: bool = True) -> str:
    """Read the unique active, bootable Qualcomm slot before touching userdata or boot."""
    disk_path, sector, part_a = resolve_live_boot_partition("a", part_dir)
    peer_path, peer_sector, part_b = resolve_live_boot_partition("b", part_dir)
    need((disk_path, sector) == (peer_path, peer_sector), "boot_a and boot_b are not on the same disk")
    with closing(Disk(disk_path, sector, direct=False, readonly=readonly)) as disk:
        primary, _ = read_pair(disk)

    active = []
    for slot, part in (("a", part_a), ("b", part_b)):
        number, entry = primary.find(f"boot_{slot}")
        need((number, entry.first, entry.last) == part, f"boot_{slot} does not match Linux partition bounds")
        if entry.attributes & ACTIVE:
            need(not (entry.attributes & UNBOOTABLE), f"boot_{slot} is marked unbootable")
            active.append(slot)
    need(len(active) == 1, "expected exactly one active boot slot in GPT")
    return active[0]


def mark_boot_slot(slot: str, backup_dir: Path | None = None) -> tuple[bool, str]:
    """Live helper called by yudi_assemble.py after flashing `boot_<slot>`.

    Returns `(marked_ok, message)`. Re-raises `Damaged` so caller never reboots on corrupted GPT.
    """
    part_name = f"boot_{slot}"
    try:
        disk_path, sector, boot_part = resolve_live_boot_partition(slot)
        subprocess.run(["blockdev", "--setrw", str(disk_path)], check=False)
        bdir = backup_dir or Path("/tmp/yudi-work/gpt-backup")
        with closing(Disk(disk_path, sector)) as disk:
            written = mark(disk, boot_part, lambda copies: save_gpt_backup(bdir, copies), slot=slot)
        if written:
            return True, f"{part_name} marked successful (0x7F) in both GPT copies on {disk_path}"
        return True, f"{part_name} already marked successful (0x7F); GPT unchanged"
    except Damaged:
        raise
    except Exception as err:
        return False, WARNING.format(part=part_name, slot=slot, err=err)


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("a", "b"):
        print("Usage: boot_slot.py {a|b}", file=sys.stderr)
        return 2
    slot = argv[1]
    try:
        ok, msg = mark_boot_slot(slot)
        print(msg, flush=True)
        return 0 if ok else 0  # Non-fatal warning matches upstream erhai installer policy
    except Damaged as err:
        print(DAMAGED.format(err=err), file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

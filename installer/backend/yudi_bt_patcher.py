#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pure-Python on-tablet macOS 27.3 (26C5035r) bluetoothd patcher & 16K ad-hoc Mach-O codesigner.

Operates strictly on the tablet's own decrypted Apple OS volume (`usr/sbin/bluetoothd`) during
on-tablet installation so ZERO Apple binaries are ever shipped in the repository or installer.
Preserves the original identifier, flags, XML entitlements (slot 5), and DER entitlements (slot 7)
while re-signing with 16 KiB (pageSize=14) SHA-256 AMFI CodeDirectory hashes for 16K XNU.
"""
from __future__ import annotations

import hashlib
import struct
import sys
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent / "qca_bt_tools"

FAT_MAGIC = 0xCAFEBABE
FAT_MAGIC_64 = 0xCAFEBABF
MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
CPU_SUBTYPE_ARM64E = 2

LC_SEGMENT_64 = 0x19
LC_CODE_SIGNATURE = 0x1D

CSMAGIC_EMBEDDED_SIGNATURE = 0xFADE0CC0
CSMAGIC_CODEDIRECTORY = 0xFADE0C02
CSMAGIC_EMBEDDED_ENTITLEMENTS = 0xFADE7171
CSMAGIC_EMBEDDED_DER_ENTITLEMENTS = 0xFADE7172

CSSLOT_CODEDIRECTORY = 0
CSSLOT_ENTITLEMENTS = 5
CSSLOT_DER_ENTITLEMENTS = 7

CS_ADHOC = 0x00000002
CS_EXECSEG_MAIN_BINARY = 0x1
# Flags preserved by Apple's `codesign --preserve-metadata=flags` (excludes runtime/platform/adhoc/linker bits).
_PRESERVE_FLAGS_MASK = 0x00010F00


def extract_arm64e_slice(raw: bytes) -> bytes:
    """Thin a Universal (FAT) Mach-O to its arm64e slice in pure Python (no `lipo` needed)."""
    if len(raw) < 32:
        raise ValueError("Mach-O input too short")
    le_magic = struct.unpack_from("<I", raw, 0)[0]
    if le_magic == MH_MAGIC_64:
        cputype, cpusub = struct.unpack_from("<II", raw, 4)
        if cputype != CPU_TYPE_ARM64 or (cpusub & 0x00FFFFFF) != CPU_SUBTYPE_ARM64E:
            raise ValueError(f"Thin Mach-O is not arm64e (cpu={cputype:#x}, sub={cpusub:#x})")
        return raw
    be_magic = struct.unpack_from(">I", raw, 0)[0]
    if be_magic not in (FAT_MAGIC, FAT_MAGIC_64):
        raise ValueError(f"Unsupported Mach-O magic {le_magic:#x}/{be_magic:#x}")
    nfat = struct.unpack_from(">I", raw, 4)[0]
    off = 8
    for _ in range(nfat):
        if be_magic == FAT_MAGIC:
            cputype, cpusub, foff, fsz, _align = struct.unpack_from(">IIIII", raw, off)
            off += 20
        else:
            cputype, cpusub, foff, fsz, _align, _res = struct.unpack_from(">IIQQII", raw, off)
            off += 32
        if cputype == CPU_TYPE_ARM64 and (cpusub & 0x00FFFFFF) == CPU_SUBTYPE_ARM64E:
            if foff + fsz > len(raw):
                raise ValueError("Truncated FAT arm64e slice")
            return raw[foff : foff + fsz]
    raise ValueError("Universal Mach-O does not contain an arm64e slice")


def _parse_existing_signature(macho: bytes) -> tuple[str, int, bytes | None, bytes | None, int | None]:
    """Return `(identifier, flags, xml_ent_blob, der_ent_blob, sig_dataoff)` from LC_CODE_SIGNATURE."""
    ncmds = struct.unpack_from("<I", macho, 16)[0]
    off = 32
    sig_off = sig_sz = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", macho, off)
        if cmd == LC_CODE_SIGNATURE:
            sig_off, sig_sz = struct.unpack_from("<II", macho, off + 8)
            break
        off += cmdsize
    if sig_off is None or sig_sz is None or sig_off + sig_sz > len(macho):
        return "", 0, None, None, None
    sb = macho[sig_off : sig_off + sig_sz]
    if len(sb) < 12 or struct.unpack_from(">I", sb, 0)[0] != CSMAGIC_EMBEDDED_SIGNATURE:
        return "", 0, None, None, sig_off
    count = struct.unpack_from(">I", sb, 8)[0]
    ident = ""
    flags = 0
    xml_ent: bytes | None = None
    der_ent: bytes | None = None
    for i in range(count):
        slot, boff = struct.unpack_from(">II", sb, 12 + i * 8)
        if boff + 8 > len(sb):
            continue
        bmagic, blen = struct.unpack_from(">II", sb, boff)
        blob = sb[boff : boff + blen]
        if slot == CSSLOT_CODEDIRECTORY and bmagic == CSMAGIC_CODEDIRECTORY and len(blob) >= 40:
            flags = struct.unpack_from(">I", blob, 12)[0]
            ident_off = struct.unpack_from(">I", blob, 20)[0]
            if ident_off < len(blob):
                ident = blob[ident_off:].split(b"\x00", 1)[0].decode("utf-8", "replace")
        elif slot == CSSLOT_ENTITLEMENTS and bmagic == CSMAGIC_EMBEDDED_ENTITLEMENTS:
            xml_ent = blob
        elif slot == CSSLOT_DER_ENTITLEMENTS and bmagic == CSMAGIC_EMBEDDED_DER_ENTITLEMENTS:
            der_ent = blob
    return ident, flags, xml_ent, der_ent, sig_off


def codesign_adhoc_16k_preserve(
    macho_bytes: bytes,
    *,
    page_size: int = 16384,
    identifier_override: str | None = None,
) -> tuple[bytes, bytes]:
    """Ad-hoc sign a 64-bit arm64/arm64e Mach-O with 16 KiB pages, preserving identifier, flags & entitlements.

    Returns `(signed_macho_bytes, cdhash_20_bytes)`.
    """
    if page_size not in (4096, 16384):
        raise ValueError(f"Unsupported page_size: {page_size}")
    page_shift = 14 if page_size == 16384 else 12

    if len(macho_bytes) < 64 or struct.unpack_from("<I", macho_bytes, 0)[0] != MH_MAGIC_64:
        raise ValueError("Expected 64-bit thin Mach-O")

    orig_ident, orig_flags, xml_ent, der_ent, orig_sig_off = _parse_existing_signature(macho_bytes)
    ident = identifier_override if identifier_override is not None else (orig_ident or "adhoc")
    ident_raw = ident.encode("utf-8") + b"\x00"
    new_flags = (orig_flags & _PRESERVE_FLAGS_MASK) | CS_ADHOC

    filetype, ncmds, sizeofcmds = struct.unpack_from("<III", macho_bytes, 12)
    off = 32
    text_fileoff = 0
    text_filesize = 0
    linkedit_cmd_off: int | None = None
    linkedit_fileoff = 0
    linkedit_vmsize = 0
    cs_cmd_off: int | None = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", macho_bytes, off)
        if cmd == LC_SEGMENT_64:
            segname = macho_bytes[off + 8 : off + 24].split(b"\x00", 1)[0]
            _vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<QQQQ", macho_bytes, off + 24)
            if segname == b"__TEXT":
                text_fileoff = fileoff
                text_filesize = filesize
            elif segname == b"__LINKEDIT":
                linkedit_cmd_off = off
                linkedit_fileoff = fileoff
                linkedit_vmsize = vmsize
        elif cmd == LC_CODE_SIGNATURE:
            cs_cmd_off = off
        off += cmdsize
    if linkedit_cmd_off is None:
        raise ValueError("Mach-O missing __LINKEDIT segment")

    # Truncate old signature if present at the tail of the file
    base_len = orig_sig_off if (orig_sig_off is not None and orig_sig_off <= len(macho_bytes)) else len(macho_bytes)
    sig_off = (base_len + 15) & ~15
    buf = bytearray(macho_bytes[:base_len])
    if len(buf) < sig_off:
        buf.extend(bytes(sig_off - len(buf)))

    # Ensure LC_CODE_SIGNATURE exists (add at end of load commands if absent)
    if cs_cmd_off is None:
        lc_end = 32 + sizeofcmds
        cs_cmd_off = lc_end
        if any(buf[lc_end : lc_end + 16]):
            raise ValueError("No room in Mach-O header for LC_CODE_SIGNATURE")
        struct.pack_into("<II", buf, 16, ncmds + 1, sizeofcmds + 16)
        struct.pack_into("<IIII", buf, cs_cmd_off, LC_CODE_SIGNATURE, 16, sig_off, 0)

    # Pre-calculate exact SuperBlob size so Mach-O header fields (__LINKEDIT / LC_CODE_SIGNATURE)
    # are finalized BEFORE hashing code pages!
    code_limit = sig_off
    n_code_slots = (code_limit + page_size - 1) // page_size
    n_special_slots = 7 if der_ent is not None else (5 if xml_ent is not None else 0)
    cd_hdr_size = 88  # CS_CodeDirectory version 0x20400
    ident_offset = cd_hdr_size
    hash_offset = ident_offset + len(ident_raw) + n_special_slots * 32
    cd_size = hash_offset + n_code_slots * 32

    extra_blobs: list[tuple[int, bytes]] = []
    if xml_ent is not None:
        extra_blobs.append((CSSLOT_ENTITLEMENTS, xml_ent))
    if der_ent is not None:
        extra_blobs.append((CSSLOT_DER_ENTITLEMENTS, der_ent))
    n_blobs = 1 + len(extra_blobs)
    sb_hdr_size = 12 + 8 * n_blobs
    sb_total_size = sb_hdr_size + cd_size + sum(len(b) for _, b in extra_blobs)

    new_file_end = sig_off + sb_total_size
    new_le_filesize = new_file_end - linkedit_fileoff
    new_le_vmsize = max(linkedit_vmsize, (new_le_filesize + 16383) & ~16383)

    # Patch Mach-O header fields BEFORE hashing code slots!
    struct.pack_into("<II", buf, cs_cmd_off + 8, sig_off, sb_total_size)
    struct.pack_into("<Q", buf, linkedit_cmd_off + 32, new_le_vmsize)
    struct.pack_into("<Q", buf, linkedit_cmd_off + 48, new_le_filesize)

    # Build special slots (-n_special_slots .. -1)
    special_hashes = bytearray()
    for slot_num in range(n_special_slots, 0, -1):
        if slot_num == CSSLOT_DER_ENTITLEMENTS and der_ent is not None:
            special_hashes.extend(hashlib.sha256(der_ent).digest())
        elif slot_num == CSSLOT_ENTITLEMENTS and xml_ent is not None:
            special_hashes.extend(hashlib.sha256(xml_ent).digest())
        else:
            special_hashes.extend(bytes(32))

    # Build code page hashes (page_size = 16384 or 4096)
    mv = memoryview(buf)
    code_hashes = bytearray()
    for idx in range(n_code_slots):
        start = idx * page_size
        end = min(code_limit, start + page_size)
        code_hashes.extend(hashlib.sha256(mv[start:end]).digest())
    mv.release()

    exec_seg_flags = CS_EXECSEG_MAIN_BINARY if filetype == 2 else 0
    cd_hdr = struct.pack(
        ">IIIIIIIII4BIIIIQQQQ",
        CSMAGIC_CODEDIRECTORY,
        cd_size,
        0x00020400,          # version 2.4 (execSegBase/Limit/Flags)
        new_flags,
        hash_offset,
        ident_offset,
        n_special_slots,
        n_code_slots,
        code_limit if code_limit < (1 << 32) else 0,
        32,                  # hashSize (SHA-256)
        2,                   # hashType = CS_HASHTYPE_SHA256
        0,                   # platform
        page_shift,          # pageSize (log2)
        0,                   # spare2
        0,                   # scatterOffset
        0,                   # teamOffset
        0,                   # spare3
        0 if code_limit < (1 << 32) else code_limit,
        text_fileoff,
        text_filesize,
        exec_seg_flags,
    )
    assert len(cd_hdr) == cd_hdr_size
    cd_blob = cd_hdr + ident_raw + bytes(special_hashes) + bytes(code_hashes)
    assert len(cd_blob) == cd_size

    # Assemble SuperBlob
    index_entries: list[tuple[int, int]] = [(CSSLOT_CODEDIRECTORY, sb_hdr_size)]
    cursor = sb_hdr_size + cd_size
    for slot_id, blob in extra_blobs:
        index_entries.append((slot_id, cursor))
        cursor += len(blob)
    assert cursor == sb_total_size

    sb = bytearray(struct.pack(">III", CSMAGIC_EMBEDDED_SIGNATURE, sb_total_size, n_blobs))
    for slot_id, boff in index_entries:
        sb.extend(struct.pack(">II", slot_id, boff))
    sb.extend(cd_blob)
    for _, blob in extra_blobs:
        sb.extend(blob)
    assert len(sb) == sb_total_size

    buf.extend(sb)
    cdhash = hashlib.sha256(cd_blob).digest()[:20]
    return bytes(buf), cdhash


def patch_and_sign_bluetoothd(
    apple_bluetoothd_path: Path,
    work_dir: Path,
    *,
    page_size: int = 16384,
) -> tuple[bytes, bytes]:
    """Thin, apply QcaBluetooth macOS 27.3 Type0 native patches, and 16K ad-hoc sign Apple's bluetoothd.

    Returns `(signed_bluetoothd_bytes, cdhash_20_bytes)`.
    """
    if str(_TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(_TOOLS_DIR))
    import native_macos27  # noqa: E402

    work_dir.mkdir(parents=True, exist_ok=True)
    thin_path = work_dir / "bluetoothd.arm64e"
    thin_bytes = extract_arm64e_slice(apple_bluetoothd_path.read_bytes())
    thin_path.write_bytes(thin_bytes)

    image = (
        native_macos27.NativeImage(thin_path)
        .vendor_routing()
        .volatile_root_keys()
        .h4_shutdown()
        .capability_adapter()
    )
    patched = bytes(image.data)
    if patched.count(native_macos27.NATIVE_DYLIB + b"\x00") != 1:
        raise RuntimeError("Patched bluetoothd missing /usr/lib/QcaBTType0.dylib load command")

    signed, cdhash = codesign_adhoc_16k_preserve(patched, page_size=page_size)
    thin_path.unlink(missing_ok=True)
    return signed, cdhash

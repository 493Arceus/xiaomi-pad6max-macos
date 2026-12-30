"""Unit tests for shared CI staging & SM8475 patching scripts (DRY single source of truth)."""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


STAGE = _load("stage_yudi_device", ROOT / "scripts" / "stage_yudi_device.py")
PATCH = _load("patch_unixnu_sm8475", ROOT / "scripts" / "patch_unixnu_sm8475.py")


class TestPatchUnixnuSm8475(unittest.TestCase):
    def test_profile_toml_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            u = Path(td) / "UniXNU"
            prof = u / "profiles/os/macos-27.3-26C5035r/profile.toml"
            prof.parent.mkdir(parents=True)
            prof.write_text(
                'roots = ["com.apple.driver.AppleUSBDeviceMux", "com.apple.filesystems.lifs", "com.apple.driver.FairPlayIOKit"]\n',
                encoding="utf-8",
            )
            self.assertTrue(PATCH.patch_profile_toml(u))
            txt = prof.read_text(encoding="utf-8")
            self.assertIn("com.apple.driver.AppleUSBDeviceNCM", txt)
            self.assertIn("com.apple.filesystems.smbfs", txt)
            self.assertIn("com.apple.kec.Compression", txt)
            self.assertIn("com.apple.kext.triggers", txt)
            # Second run must be a strict no-op (idempotent)
            self.assertFalse(PATCH.patch_profile_toml(u))

    def test_post_fetch_patches_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            u = Path(td) / "UniXNU"
            (u / "drivers/ShengUfs").mkdir(parents=True)
            (u / "drivers/ShengUfs/NativeUfs.cpp").write_text(
                "smmuBypassStream (0x60, 0);\n"
                "(((smr ^ 0x60U) & 0x7fff) == 0);\n"
                "const unsigned groups = (idr0 & 255) > 128 ? 128 : (idr0 & 255);\n"
                "((smr ^ (0x1c00U + 2 * k)) & 0x7fff & ~mask);\n"
                "static uintptr_t gDpuLiveCb;\n"
                "  // Normal non-cacheable (attribute 0 = 0x44), not shareable, access flag, readable and writable at both privilege levels.\n"
                "  const uint64_t attrs = (1ULL << 10) | (1ULL << 6);\n"
                "  write32 (cb, 0x38, 0x44);                           // MAIR attribute 0: normal non-cacheable\n"
                "  const uint64_t attrs = (1ULL << 10) | (1ULL << 6);\n"
                "  for (unsigned i = 0; i < count; ++i) {}\n",
                encoding="utf-8",
            )
            (u / "drivers/ShengUfs/SmmuTakeover.h").write_text(
                "if (count > 128) count = 128;\np.bank = banks - 1 - bankFromTop;\n",
                encoding="utf-8",
            )
            (u / "drivers/Adreno740").mkdir(parents=True)
            (u / "drivers/Adreno740/NativeAdrenoA740HwInit.h").write_text(
                "{0x000b4,0x22022222}, {0x000c8,0x22222222}, {0x00260,0x00000222},\n",
                encoding="utf-8",
            )
            (u / "drivers/Adreno740/ShengGmu.c").write_text(
                '#include "ShengGmuSource.h"\n'
                "if(now-start>=10000)return ShengGmuTimeout;\n"
                "    r->phase=1;uint32_t value;\n"
                "    for(unsigned i=0;i<SHENG_GMU_RSC_SETUP_COUNT;++i) {\n"
                "    if(core_write(d,REG_GPU_GMU_CX_GMU_CX_FALNEXT_INTF,1,r) ||\n"
                "    r->phase=3;\n"
                "    r->phase=4;\n"
                "    for(unsigned i=0;i<4;++i)if(write32(d,ShengGmuGpu,(REG_GBIF_QSB_SIDE0+i)*4,0x71620,r)) {status=ShengGmuIoError;goto failed;}\n"
                "    if(core_write(d,REG_GMU_CM3_SYSRESET,0,r) || d->io.barrier(d->io.cookie)) {status=ShengGmuIoError;goto failed;}\n"
                "    r->firmware_ready_observed=1;\n"
                "    r->hfi_ready_observed=1;r->phase=7;return ShengGmuSuccess;\n",
                encoding="utf-8",
            )
            (u / "drivers/Adreno740/NativeAdrenoGmuContext.cpp").write_text(
                "        const ArmSmmu4KStream route{slot,sid};\n        status=smmu_.attach(&route,1);\n",
                encoding="utf-8",
            )
            (u / "drivers/Adreno740/NativeAdrenoGpuContext.cpp").write_text(
                "        const ArmSmmu4KStream routes[2]={{slots[0],sids[0]},{slots[1],sids[1]}};\n        status=smmu_.attach(routes,2);\n",
                encoding="utf-8",
            )
            (u / "patches/xnu-12377").mkdir(parents=True)
            (u / "patches/xnu-12377/native-4k-bootstrap-capacity.patch").write_text(
                "+#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * 16)\n", encoding="utf-8"
            )
            (u / "scripts").mkdir(parents=True)
            (u / "scripts/build-xnu-4k-baseline.sh").write_text(
                '  EXTRA_MAKE_ARGS+=("LD_KERNEL_ARCHIVES=$KERNEL_EXTRA_ARCHIVES")\n', encoding="utf-8"
            )

            PATCH.patch_native_ufs_and_smmu(u)
            PATCH.patch_adreno_and_gmu(u)
            PATCH.patch_bootstrap_and_sectalign(u)

            # Verify patched values
            self.assertIn("0xe0", (u / "drivers/ShengUfs/NativeUfs.cpp").read_text())
            self.assertIn("0x2800U", (u / "drivers/ShengUfs/NativeUfs.cpp").read_text())
            self.assertIn("count > 120", (u / "drivers/ShengUfs/SmmuTakeover.h").read_text())
            self.assertIn("0x02022222", (u / "drivers/Adreno740/NativeAdrenoA740HwInit.h").read_text())
            self.assertIn("[YUDI-GMU]", (u / "drivers/Adreno740/ShengGmu.c").read_text())
            self.assertIn("sid|0x400u", (u / "drivers/Adreno740/NativeAdrenoGmuContext.cpp").read_text())
            self.assertIn("ARM_PGBYTES * 32", (u / "patches/xnu-12377/native-4k-bootstrap-capacity.patch").read_text())
            self.assertIn("__copyio_vectors,0x8", (u / "scripts/build-xnu-4k-baseline.sh").read_text())

            # Double-apply must succeed cleanly (idempotent)
            PATCH.patch_native_ufs_and_smmu(u)
            PATCH.patch_adreno_and_gmu(u)
            PATCH.patch_bootstrap_and_sectalign(u)

    def test_stage_gpu_replacements_match_pinned_sheng_if_present(self) -> None:
        sheng = Path("/Users/apple/.gemini/antigravity/scratch/upstream/UniXNU-sheng")
        if not (sheng / ".git").exists():
            self.skipTest("local upstream/UniXNU-sheng checkout not present")
        import subprocess
        pin = "632d260efe314b07a481d260367b4d4984a2c4b2"
        gpb_src = subprocess.check_output(["git", "-C", str(sheng), "show", f"{pin}:package/GpuPowerBoard.h"], text=True)
        gpp_src = subprocess.check_output(["git", "-C", str(sheng), "show", f"{pin}:package/GpuPowerProbe.cpp"], text=True)
        with tempfile.TemporaryDirectory() as td:
            dev = Path(td) / "yudi-device"
            (dev / "package").mkdir(parents=True)
            (dev / "package/GpuPowerBoard.h").write_text(gpb_src, encoding="utf-8")
            (dev / "package/GpuPowerProbe.cpp").write_text(gpp_src, encoding="utf-8")
            STAGE.patch_gpu_sources(dev)
            gpp = (dev / "package/GpuPowerProbe.cpp").read_text(encoding="utf-8")
            self.assertIn('accelerator->setProperty("model", "Adreno 730")', gpp)
            self.assertIn('gpuNode->setName("sgx")', gpp)
            self.assertIn("0x07030002u", gpp)
            # Idempotent second pass
            STAGE.patch_gpu_sources(dev)

    def test_aks_two_stage_patch_idempotency_and_partial_tree_upgrade(self) -> None:
        import subprocess
        patch_01 = ROOT / "patches/applekeystore/01-pr10-macos27-keybag-passcode-classes.patch"
        patch_02 = ROOT / "patches/applekeystore/02-keybag-offstack-slot-io.patch"
        self.assertTrue(patch_01.is_file())
        self.assertTrue(patch_02.is_file())
        # Verify 01-pr10 patch is well-formed
        stat01 = subprocess.run(["git", "apply", "--stat", str(patch_01)], check=True, capture_output=True, text=True)
        self.assertIn("NativeKeyStoreKeybag.h", stat01.stdout)

        # Build a half-patched AppleKeyStoreState git repo (01-pr10 already applied) matching 02's exact context
        kb_h_post01 = (
            "// AfterFirstUnlock (3, 7, 10)\n"
            "class KeybagEngine {\n"
            "    void dummy() {\n"
            "    }\n\n"
            "    bool persistLocked(const KeybagCallbacks &cb, const SlotImage &next, uint32_t &targetSlot) const {\n"
            "        if (!cb.writeSlot) return false;\n"
            "        targetSlot = (generation_ == 0u) ? 0u : (1u - activeSlot_);\n"
            "        uint8_t raw[kSlotSize];\n"
            "        next.encode(raw);\n"
            "        const bool ok = cb.writeSlot(cb.ctx, targetSlot, raw);\n"
            "        aks_crypto::wipeMemory(raw, sizeof raw);\n"
            "        return ok;\n"
            "    }\n\n"
            "public:\n\n"
            "    // Wipes both slots and returns to clean passwordless state (passcode_reset=1 recovery).\n"
            "    int32_t reset(const KeybagCallbacks &cb) {\n"
            "        clearSecretsLocked();\n"
            "        slot_.clear();\n"
            "        if (cb.writeSlot) {\n"
            "            uint8_t zeros[kSlotSize];\n"
            "            memset(zeros, 0, sizeof zeros);\n"
            "            if (!cb.writeSlot(cb.ctx, 0u, zeros) || !cb.writeSlot(cb.ctx, 1u, zeros)) {\n"
            "                return kStatusError;\n"
            "            }\n"
            "        }\n"
            "        initialized_ = true;\n"
            "        corrupted_ = false;\n"
            "        return 0;\n"
            "    }\n"
            "};\n"
        )
        kbf_h_post01 = (
            '#include "NativeKeyStoreKeybag.h"\n\n'
            "#if defined(KERNEL) && !defined(NATIVE_AKS_HOST_TEST)\n"
            "#include <sys/errno.h>\n"
            "#include <sys/fcntl.h>\n"
            "#include <sys/mount.h>\n"
            "inline int writeSlot() {\n"
            "    uint64_t sz = 0;\n"
            "    err = checkVnode(vp, ctx, expectedDev, true, sz);\n"
            "    if (!err && sz == 0u) {\n"
            "        uint8_t zeros[unixnu::aks_keybag::kSlotSize];\n"
            "        memset(zeros, 0, sizeof zeros);\n"
            "        int resid = 0;\n"
            "        for (uint32_t s = 0; s < 2u && !err; ++s) {\n"
            "            err = vn_rdwr(UIO_WRITE, vp, reinterpret_cast<char *>(zeros),\n"
            "                          static_cast<int>(sizeof zeros),\n"
            "                          static_cast<off_t>(s) * static_cast<off_t>(sizeof zeros),\n"
            "                          UIO_SYSSPACE, IO_UNIT, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));\n"
            "            if (!err && resid != 0) err = EIO;\n"
            "        }\n"
            "    }\n"
            "    if (!err) {\n"
            "    }\n"
            "    return err;\n"
            "}\n"
            "#endif\n"
        )
        events_cpp_post01 = (
            "IOReturn refKeyCall(IOExternalMethodArguments *args) {\n"
            "    const unixnu::aks_refkey::CryptoOps crypto = {\n"
            "        wrapStream,\n"
            "        refKeyRandomBytes,\n"
            "    };\n"
            "    uint8_t outRaw[3584];\n"
            "    unixnu::aks_refkey::DerBuf outBuf{outRaw, sizeof outRaw};\n"
            "    int32_t bag = static_cast<int32_t>(static_cast<uint32_t>(args->scalarInput[0]));\n"
            "    int32_t rc = unixnu::aks_refkey::handleRefKeyMethod(\n"
            "        crypto, bag, static_cast<const uint8_t *>(args->structureInput), args->structureInputSize, outBuf);\n"
            "    if (rc != unixnu::aks_refkey::kReturnSuccess) {\n"
            "        unixnu::aks_refkey::wipeBytes(outRaw, sizeof outRaw);\n"
            "        return static_cast<IOReturn>(rc);\n"
            "    }\n"
            "    IOReturn writeRc = kIOReturnSuccess;\n"
            "    if (outBuf.len > 0) {\n"
            "        writeRc = writeOutput(args, outBuf.data, outBuf.len);\n"
            "    } else if (args->structureOutputDescriptor) {\n"
            "        args->structureOutputDescriptorSize = 0;\n"
            "    } else {\n"
            "        args->structureOutputSize = 0;\n"
            "    }\n"
            "    unixnu::aks_refkey::wipeBytes(outRaw, sizeof outRaw);\n"
            "    return writeRc;\n"
            "}\n\n"
        )

        with tempfile.TemporaryDirectory() as td:
            u = Path(td) / "UniXNU"
            aks = u / "drivers/AppleKeyStoreState"
            aks.mkdir(parents=True)
            (aks / "NativeKeyStoreKeybag.h").write_text(kb_h_post01, encoding="utf-8")
            (aks / "NativeKeyStoreKeybagFile.h").write_text(kbf_h_post01, encoding="utf-8")
            (aks / "NativeKeyStoreEvents.cpp").write_text(events_cpp_post01, encoding="utf-8")
            subprocess.run(["git", "-C", str(aks), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(aks), "add", "."], check=True)
            subprocess.run(["git", "-C", str(aks), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "post01"], check=True)

            # Seed cached build artifacts under out/
            arc_dir = u / "out/yudi/applekeystore"
            arc_dir.mkdir(parents=True)
            (arc_dir / "libAppleKeyStoreState.a").write_bytes(b"archive")
            probe_obj = u / "out/yudi/pkg/KeyStoreProbe.o"
            probe_obj.parent.mkdir(parents=True)
            probe_obj.write_bytes(b"obj")
            ev_obj = u / "out/yudi/pkg/NativeKeyStoreEvents.o"
            ev_obj.write_bytes(b"obj")

            # Partial-tree upgrade: 01 already present -> must still apply 02 and clear all cached AKS artifacts
            PATCH.patch_apple_keystore_pr10(u)
            self.assertIn("cb.allocScratch(cb.ctx, kSlotSize)", (aks / "NativeKeyStoreKeybag.h").read_text())
            self.assertIn("IOMallocData(unixnu::aks_keybag::kSlotSize)", (aks / "NativeKeyStoreKeybagFile.h").read_text())
            self.assertIn("native_aks_keybag_alloc_scratch(kOutCap)", (aks / "NativeKeyStoreEvents.cpp").read_text())
            self.assertFalse(arc_dir.exists())
            self.assertFalse(probe_obj.exists())
            self.assertFalse(ev_obj.exists())

            # Idempotent 2nd call: must NOT re-apply or delete freshly rebuilt objects
            probe_obj.write_bytes(b"fresh")
            PATCH.patch_apple_keystore_pr10(u)
            self.assertTrue(probe_obj.exists())


if __name__ == "__main__":
    unittest.main()

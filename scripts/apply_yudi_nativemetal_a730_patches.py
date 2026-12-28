#!/usr/bin/env python3
"""Apply yudi Adreno 730v3 (0x07030002, 2 MiB GMEM, 4 CCUs) patches to UniXNU/NativeMetal & Mesa ir3."""
import json
import shutil
import sys
from pathlib import Path


def patch_replace(path: Path, old: str, new: str, label: str) -> None:
    text = path.read_text()
    if new in text:
        print(f"SKIP (already applied): {label}")
        return
    if old not in text:
        raise SystemExit(f"ANCHOR MISSING for {label} in {path}")
    path.write_text(text.replace(old, new, 1))
    print(f"PATCHED: {label}")


def main() -> None:
    root = Path.cwd()
    nm = root / "UniXNU/drivers/NativeMetal"
    if not nm.is_dir():
        nm = Path(sys.argv[1]) if len(sys.argv) > 1 else nm
    if not nm.is_dir():
        raise SystemExit(f"NativeMetal directory not found: {nm}")

    # 1. Schema Rust: add ADRENO730_CHIP_ID (0x07030002) and allow it in is_supported_adreno_chip()
    patch_replace(
        nm / "schema/rust/src/resource.rs",
        "pub const ADRENO740_CHIP_ID: u32 = 0x4305_0A01;\n"
        "pub const ADRENO750_CHIP_ID: u32 = 0x4305_1401;\n\n"
        "#[inline]\n"
        "pub const fn is_supported_adreno_chip(chip_id: u32) -> bool {\n"
        "    chip_id == ADRENO740_CHIP_ID || chip_id == ADRENO750_CHIP_ID\n"
        "}",
        "pub const ADRENO730_CHIP_ID: u32 = 0x0703_0002;\n"
        "pub const ADRENO740_CHIP_ID: u32 = 0x4305_0A01;\n"
        "pub const ADRENO750_CHIP_ID: u32 = 0x4305_1401;\n\n"
        "#[inline]\n"
        "pub const fn is_supported_adreno_chip(chip_id: u32) -> bool {\n"
        "    chip_id == ADRENO730_CHIP_ID || chip_id == ADRENO740_CHIP_ID || chip_id == ADRENO750_CHIP_ID\n"
        "}",
        "schema/rust/src/resource.rs ADRENO730_CHIP_ID",
    )

    # 2. Schema C header: add NM_ADRENO730_CHIP_ID
    patch_replace(
        nm / "schema/include/native_metal/resource_contract.h",
        "#define NM_ADRENO740_CHIP_ID              UINT32_C(0x43050a01)",
        "#define NM_ADRENO730_CHIP_ID              UINT32_C(0x07030002)\n"
        "#define NM_ADRENO740_CHIP_ID              UINT32_C(0x43050a01)",
        "schema/include/native_metal/resource_contract.h NM_ADRENO730_CHIP_ID",
    )

    # 3. air-to-nir C ABI header & compiler create: allow NM_AIR_CHIP_ADRENO_730 + PR #108 SIMD32
    patch_replace(
        nm / "cpp/air-to-nir/include/air_to_nir/air_to_nir_cabi.h",
        "#define NM_AIR_CHIP_ADRENO_740      UINT32_C(0x43050a01)",
        "#define NM_AIR_CHIP_ADRENO_730      UINT32_C(0x07030002)\n"
        "#define NM_AIR_CHIP_ADRENO_740      UINT32_C(0x43050a01)",
        "air_to_nir_cabi.h NM_AIR_CHIP_ADRENO_730",
    )
    patch_replace(
        nm / "cpp/air-to-nir/include/air_to_nir/air_to_nir_cabi.h",
        "    NM_AIR_REFL_USES_SIMDGROUP_MATRIX = 1u << 26, /* Uses simdgroup_matrix_8x8 / async_copy (virtual 32-lane simdgroup) */",
        "    NM_AIR_REFL_USES_SIMDGROUP_MATRIX = 1u << 26, /* Compute kernel sees virtual 32-lane simdgroups (any subgroup op) */",
        "air_to_nir_cabi.h PR #108 SIMD32 flag comment",
    )
    patch_replace(
        nm / "cpp/air-to-nir/src/air_to_nir_cabi.cpp",
        "if (chip_id != NM_AIR_CHIP_ADRENO_740 && chip_id != NM_AIR_CHIP_ADRENO_750) {",
        "if (chip_id != NM_AIR_CHIP_ADRENO_730 && chip_id != NM_AIR_CHIP_ADRENO_740 && chip_id != NM_AIR_CHIP_ADRENO_750) {",
        "air_to_nir_cabi.cpp allow A730",
    )
    patch_replace(
        nm / "cpp/air-to-nir/src/air_to_nir_cabi.cpp",
        "    } else if (chip_id == NM_AIR_CHIP_ADRENO_740 &&\n"
        "               (!a740_early_preamble_enabled() || early_preamble_disabled())) {",
        "    } else if ((chip_id == NM_AIR_CHIP_ADRENO_740 || chip_id == NM_AIR_CHIP_ADRENO_730) &&\n"
        "               (!a740_early_preamble_enabled() || early_preamble_disabled())) {",
        "air_to_nir_cabi.cpp A730 early_preamble guard",
    )
    patch_replace(
        nm / "cpp/air-to-nir/src/air_to_nir_cabi.cpp",
        "        (chip_id == NM_AIR_CHIP_ADRENO_750 ||\n"
        "         (chip_id == NM_AIR_CHIP_ADRENO_740 && a740_preamble_consts_enabled()))) {",
        "        (chip_id == NM_AIR_CHIP_ADRENO_750 ||\n"
        "         ((chip_id == NM_AIR_CHIP_ADRENO_740 || chip_id == NM_AIR_CHIP_ADRENO_730) && a740_preamble_consts_enabled()))) {",
        "air_to_nir_cabi.cpp A730 preamble_consts parity",
    )
    patch_replace(
        nm / "cpp/air-to-nir/src/air_to_nir_cabi.cpp",
        '        if (env_off("NM_AIR_UBO_DIV_SPEC")) tag += "-noubodiv";',
        '        if (env_off("NM_AIR_UBO_DIV_SPEC")) tag += "-noubodiv";\n'
        '        if (env_off("NM_AIR_CS_SIMD32")) tag += "-nosimd32";',
        "air_to_nir_cabi.cpp PR #108 -nosimd32 cache tag",
    )
    patch_replace(
        nm / "cpp/air-to-nir/src/air_to_nir_cabi.cpp",
        "        std::string base(no_pre ? (no_alias ? kRevisionNoAliasRtNoPre : kRevisionAliasRtNoPre)\n"
        "                                : (no_alias ? kRevisionNoAliasRtPre : kRevisionAliasRtPre));",
        "        std::string base(no_pre ? (no_alias ? kRevisionNoAliasRtNoPre : kRevisionAliasRtNoPre)\n"
        "                                : (no_alias ? kRevisionNoAliasRtPre : kRevisionAliasRtPre));\n"
        "        base += \"+a730simd32\";",
        "air_to_nir_cabi.cpp bump compiler revision (+a730simd32)",
    )
    air_cpp = nm / "cpp/air-to-nir/src/air_to_nir.cpp"
    patch_replace(
        air_cpp,
        "        in_static_init_ = false;\n\n"
        "        scan_entry_uses_sgm(*entry_fn);",
        "        in_static_init_ = false;\n\n"
        "        cs_simd32_ = entry_.stage == AirStage::Compute && cs_simd32_enabled();\n"
        "        scan_entry_uses_sgm(*entry_fn);",
        "air_to_nir.cpp PR #108 enable cs_simd32_ for compute kernels",
    )
    patch_replace(
        air_cpp,
        "        if (mip_write_tex_index_ >= 0) {\n"
        "            NmAirBinding mb{};\n"
        "            mb.kind = NM_AIR_BIND_TEX_MIP_TABLE;\n"
        "            mb.access = NM_AIR_ACCESS_WRITE;\n"
        "            mb.metal_index = static_cast<uint32_t>(mip_write_tex_index_);\n"
        "            mb.desc_set = stage_desc_set();\n"
        "            mb.desc_slot = 232u;\n"
        "            mb.buffer_size = 16u;\n"
        "            std::snprintf(mb.name, sizeof(mb.name), \"%s\", \"__nm_tex_mip_table\");\n"
        "            meta_.bindings.push_back(mb);\n"
        "        }\n\n"
        "        out.status = NM_AIR_OK;",
        "        if (mip_write_tex_index_ >= 0) {\n"
        "            NmAirBinding mb{};\n"
        "            mb.kind = NM_AIR_BIND_TEX_MIP_TABLE;\n"
        "            mb.access = NM_AIR_ACCESS_WRITE;\n"
        "            mb.metal_index = static_cast<uint32_t>(mip_write_tex_index_);\n"
        "            mb.desc_set = stage_desc_set();\n"
        "            mb.desc_slot = 232u;\n"
        "            mb.buffer_size = 16u;\n"
        "            std::snprintf(mb.name, sizeof(mb.name), \"%s\", \"__nm_tex_mip_table\");\n"
        "            meta_.bindings.push_back(mb);\n"
        "        }\n\n"
        "        // PR #108: threadExecutionWidth is derived from uses_simdgroup_matrix and must match 32-lane CS.\n"
        "        if (cs_simd32_ && meta_.uses_subgroups) meta_.uses_simdgroup_matrix = true;\n\n"
        "        out.status = NM_AIR_OK;",
        "air_to_nir.cpp PR #108 reflect uses_simdgroup_matrix for compute subgroup ops",
    )
    patch_replace(
        air_cpp,
        "    bool in_static_init_ = false;\n"
        "    bool func_uses_sgm_ = false;",
        "    bool in_static_init_ = false;\n"
        "    bool func_uses_sgm_ = false;\n"
        "    bool cs_simd32_ = false;",
        "air_to_nir.cpp PR #108 cs_simd32_ field",
    )
    patch_replace(
        air_cpp,
        "        return et.kind == TypeKind::Opaque && contains(et.name, \"simdgroup_event\");\n"
        "    }\n\n"
        "    void scan_entry_uses_sgm(const AirFunction &entry_fn) {",
        "        return et.kind == TypeKind::Opaque && contains(et.name, \"simdgroup_event\");\n"
        "    }\n\n"
        "    // PR #108: Apple GPUs always run 32-wide compute SIMD-groups; CoreImage / MPS / RenderBox\n"
        "    // hardcode 32 lanes per simdgroup. Expose virtual 32-lane SIMD-groups on 64/128-wide Adreno waves.\n"
        "    bool simd32() const { return func_uses_sgm_ || cs_simd32_; }\n\n"
        "    static bool cs_simd32_enabled() {\n"
        "        static const bool s = []() {\n"
        "            const char *e = std::getenv(\"NM_AIR_CS_SIMD32\");\n"
        "            return !e || e[0] != '0';\n"
        "        }();\n"
        "        return s && !legacy_v34_mode();\n"
        "    }\n\n"
        "    nir_def *simd32_masked(nir_op rop, nir_def *c, const std::function<nir_def *(nir_def *)> &wave_op) {\n"
        "        const nir_const_value id = nir_alu_binop_identity(rop, c->bit_size);\n"
        "        nir_def *identity = nir_build_imm(&b_, 1, c->bit_size, &id);\n"
        "        nir_def *group = nir_ushr_imm(&b_, nir_load_subgroup_invocation(&b_), 5);\n"
        "        const uint32_t groups = compiler_->info->props.supports_double_threadsize ? 4u : 2u;\n"
        "        nir_def *res = nullptr;\n"
        "        for (uint32_t g = 0; g < groups; ++g) {\n"
        "            nir_def *mine = nir_ieq_imm(&b_, group, g);\n"
        "            nir_def *r = wave_op(nir_bcsel(&b_, mine, c, identity));\n"
        "            res = res ? nir_bcsel(&b_, mine, r, res) : r;\n"
        "        }\n"
        "        return res;\n"
        "    }\n\n"
        "    nir_def *simd32_ballot(nir_def *cond) {\n"
        "        nir_def *wave = _nir_build_ballot(&b_, 4, 32, cond);\n"
        "        return nir_vector_extract(&b_, wave, nir_ushr_imm(&b_, nir_load_subgroup_invocation(&b_), 5));\n"
        "    }\n\n"
        "    nir_def *simd32_first_lane() {\n"
        "        return nir_find_lsb(&b_, simd32_ballot(nir_imm_true(&b_)));\n"
        "    }\n\n"
        "    nir_def *simd32_vote_all(nir_def *cond) {\n"
        "        return simd32() ? nir_ieq_imm(&b_, simd32_ballot(nir_inot(&b_, cond)), 0) : _nir_build_vote_all(&b_, 1, cond);\n"
        "    }\n\n"
        "    void scan_entry_uses_sgm(const AirFunction &entry_fn) {",
        "air_to_nir.cpp PR #108 simd32 helpers",
    )
    patch_replace(
        air_cpp,
        "            case AirArgKind::ThreadIndexInSimdgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                av.ssa = cast_sysval_to_type(\n"
        "                    func_uses_sgm_ ? nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31)\n"
        "                                   : nir_load_subgroup_invocation(&b_),\n"
        "                    tid);\n"
        "                break;\n"
        "            case AirArgKind::SimdgroupIndexInThreadgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                av.ssa = cast_sysval_to_type(\n"
        "                    func_uses_sgm_ ? nir_ushr_imm(&b_, nir_load_local_invocation_index(&b_), 5)\n"
        "                                   : nir_load_subgroup_id(&b_),\n"
        "                    tid);\n"
        "                break;\n"
        "            case AirArgKind::ThreadsPerSimdgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                av.ssa = cast_sysval_to_type(\n"
        "                    func_uses_sgm_ ? nir_imm_int(&b_, 32)\n"
        "                                   : nir_load_subgroup_size(&b_),\n"
        "                    tid);\n"
        "                break;\n"
        "            case AirArgKind::SimdgroupsPerThreadgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                if (func_uses_sgm_) {",
        "            case AirArgKind::ThreadIndexInSimdgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                av.ssa = cast_sysval_to_type(\n"
        "                    simd32() ? nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31)\n"
        "                             : nir_load_subgroup_invocation(&b_),\n"
        "                    tid);\n"
        "                break;\n"
        "            case AirArgKind::SimdgroupIndexInThreadgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                av.ssa = cast_sysval_to_type(\n"
        "                    simd32() ? nir_ushr_imm(&b_, nir_load_local_invocation_index(&b_), 5)\n"
        "                             : nir_load_subgroup_id(&b_),\n"
        "                    tid);\n"
        "                break;\n"
        "            case AirArgKind::ThreadsPerSimdgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                av.ssa = cast_sysval_to_type(\n"
        "                    simd32() ? nir_imm_int(&b_, 32)\n"
        "                             : nir_load_subgroup_size(&b_),\n"
        "                    tid);\n"
        "                break;\n"
        "            case AirArgKind::SimdgroupsPerThreadgroup:\n"
        "                meta_.uses_subgroups = true;\n"
        "                if (simd32()) {",
        "air_to_nir.cpp PR #108 simdgroup entry sysvals",
    )
    patch_replace(
        air_cpp,
        "                idx.memory_scope = (is_simd && func_uses_sgm_ && mscope < SCOPE_WORKGROUP)",
        "                idx.memory_scope = (is_simd && simd32() && mscope < SCOPE_WORKGROUP)",
        "air_to_nir.cpp PR #108 simdgroup barrier memory scope",
    )
    patch_replace(
        air_cpp,
        "            if (!is_quad && func_uses_sgm_) {\n"
        "                // Virtual 32-lane simdgroup reduction on 64/128-lane Adreno wave:\n"
        "                // XOR masks {16, 8, 4, 2, 1} stay strictly within each 32-lane half-wave.\n"
        "                out.ssa = apply_per_comp(v, [&](nir_def *c) {\n"
        "                    nir_def *acc = c;\n"
        "                    for (uint32_t mask : {16u, 8u, 4u, 2u, 1u}) {\n"
        "                        nir_def *peer = _nir_build_shuffle_xor(&b_, acc, nir_imm_int(&b_, mask));\n"
        "                        acc = nir_build_alu2(&b_, rop, acc, peer);\n"
        "                    }\n"
        "                    return acc;\n"
        "                });\n"
        "                return true;\n"
        "            }\n"
        "            struct _nir_reduce_indices ridx{};\n"
        "            ridx.reduction_op = static_cast<unsigned>(rop);\n"
        "            ridx.cluster_size = is_quad ? 4u : 0u;\n"
        "            out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_reduce(&b_, c, ridx); });\n"
        "            return true;\n"
        "        }\n"
        "        // 2. Subgroup prefix scans: simd_prefix_{inclusive,exclusive}_{sum,product}\n"
        "        if ((starts_with(op, \"air.simd_prefix_inclusive_sum.\") ||\n"
        "             starts_with(op, \"air.simd_prefix_exclusive_sum.\") ||\n"
        "             starts_with(op, \"air.simd_prefix_inclusive_product.\") ||\n"
        "             starts_with(op, \"air.simd_prefix_exclusive_product.\")) && a0()) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *v = a0();\n"
        "            const bool is_inc = contains(op, \"_inclusive_\");\n"
        "            const bool is_prod = contains(op, \"_product.\");\n"
        "            const bool is_fp = contains(op, \"f32\") || contains(op, \"f16\");\n"
        "            const nir_op rop = is_prod ? (is_fp ? nir_op_fmul : nir_op_imul)\n"
        "                                       : (is_fp ? nir_op_fadd : nir_op_iadd);\n"
        "            if (is_inc) {\n"
        "                struct _nir_inclusive_scan_indices sidx{};\n"
        "                sidx.reduction_op = static_cast<unsigned>(rop);\n"
        "                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_inclusive_scan(&b_, c, sidx); });\n"
        "            } else {\n"
        "                struct _nir_exclusive_scan_indices sidx{};\n"
        "                sidx.reduction_op = static_cast<unsigned>(rop);\n"
        "                out.ssa = apply_per_comp(v, [&](nir_def *c) { return _nir_build_exclusive_scan(&b_, c, sidx); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        // 3. Subgroup shuffles & broadcasts\n"
        "        auto sgm_mask_lane = [&](nir_def *idx) -> nir_def * {\n"
        "            nir_def *hw = nir_load_subgroup_invocation(&b_);\n"
        "            return nir_ior(&b_, nir_iand_imm(&b_, hw, ~31), nir_iand_imm(&b_, idx, 31));\n"
        "        };\n"
        "        if (starts_with(op, \"air.simd_shuffle.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *lane = as_u32(a1());\n"
        "            if (func_uses_sgm_) lane = sgm_mask_lane(lane);\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_shuffle_down.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *delta = as_u32(a1());\n"
        "            if (func_uses_sgm_) {\n"
        "                nir_def *hw = nir_load_subgroup_invocation(&b_);\n"
        "                nir_def *tgt = sgm_mask_lane(nir_iadd(&b_, nir_iand_imm(&b_, hw, 31), delta));\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, tgt); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_down(&b_, c, delta); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_shuffle_up.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *delta = as_u32(a1());\n"
        "            if (func_uses_sgm_) {\n"
        "                nir_def *hw = nir_load_subgroup_invocation(&b_);\n"
        "                nir_def *tgt = sgm_mask_lane(nir_isub(&b_, nir_iand_imm(&b_, hw, 31), delta));\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, tgt); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_up(&b_, c, delta); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_shuffle_xor.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *mask = as_u32(a1());\n"
        "            if (func_uses_sgm_) mask = nir_iand_imm(&b_, mask, 31);\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_xor(&b_, c, mask); });\n"
        "            return true;\n"
        "        }\n"
        "        auto emit_shuffle_and_fill = [&](bool is_down, bool is_quad) -> bool {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *data_v = a0();\n"
        "            nir_def *fill_v = a1();\n"
        "            nir_def *delta = as_u32(a2());\n"
        "            nir_def *max_mod = is_quad\n"
        "                                   ? nir_imm_int(&b_, 4)\n"
        "                                   : (func_uses_sgm_ ? nir_imm_int(&b_, 32) : nir_load_subgroup_size(&b_));",
        "            struct _nir_reduce_indices ridx{};\n"
        "            ridx.reduction_op = static_cast<unsigned>(rop);\n"
        "            ridx.cluster_size = is_quad ? 4u : 0u;\n"
        "            auto reduce = [&](nir_def *c) { return _nir_build_reduce(&b_, c, ridx); };\n"
        "            out.ssa = apply_per_comp(v, [&](nir_def *c) {\n"
        "                return (!is_quad && simd32()) ? simd32_masked(rop, c, reduce) : reduce(c);\n"
        "            });\n"
        "            return true;\n"
        "        }\n"
        "        // 2. Subgroup prefix scans: simd_prefix_{inclusive,exclusive}_{sum,product}\n"
        "        if ((starts_with(op, \"air.simd_prefix_inclusive_sum.\") ||\n"
        "             starts_with(op, \"air.simd_prefix_exclusive_sum.\") ||\n"
        "             starts_with(op, \"air.simd_prefix_inclusive_product.\") ||\n"
        "             starts_with(op, \"air.simd_prefix_exclusive_product.\")) && a0()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *v = a0();\n"
        "            const bool is_inc = contains(op, \"_inclusive_\");\n"
        "            const bool is_prod = contains(op, \"_product.\");\n"
        "            const bool is_fp = contains(op, \"f32\") || contains(op, \"f16\");\n"
        "            const nir_op rop = is_prod ? (is_fp ? nir_op_fmul : nir_op_imul)\n"
        "                                       : (is_fp ? nir_op_fadd : nir_op_iadd);\n"
        "            if (is_inc) {\n"
        "                struct _nir_inclusive_scan_indices sidx{};\n"
        "                sidx.reduction_op = static_cast<unsigned>(rop);\n"
        "                auto scan = [&](nir_def *c) { return _nir_build_inclusive_scan(&b_, c, sidx); };\n"
        "                out.ssa = apply_per_comp(v, [&](nir_def *c) { return simd32() ? simd32_masked(rop, c, scan) : scan(c); });\n"
        "            } else {\n"
        "                struct _nir_exclusive_scan_indices sidx{};\n"
        "                sidx.reduction_op = static_cast<unsigned>(rop);\n"
        "                auto scan = [&](nir_def *c) { return _nir_build_exclusive_scan(&b_, c, sidx); };\n"
        "                out.ssa = apply_per_comp(v, [&](nir_def *c) { return simd32() ? simd32_masked(rop, c, scan) : scan(c); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        // 3. Subgroup shuffles & broadcasts\n"
        "        auto sgm_mask_lane = [&](nir_def *idx) -> nir_def * {\n"
        "            nir_def *hw = nir_load_subgroup_invocation(&b_);\n"
        "            return nir_ior(&b_, nir_iand_imm(&b_, hw, ~31), nir_iand_imm(&b_, idx, 31));\n"
        "        };\n"
        "        if (starts_with(op, \"air.simd_shuffle.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *lane = as_u32(a1());\n"
        "            if (simd32()) lane = sgm_mask_lane(lane);\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, lane); });\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_shuffle_down.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *delta = as_u32(a1());\n"
        "            if (simd32()) {\n"
        "                nir_def *hw = nir_load_subgroup_invocation(&b_);\n"
        "                nir_def *tgt = sgm_mask_lane(nir_iadd(&b_, nir_iand_imm(&b_, hw, 31), delta));\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, tgt); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_down(&b_, c, delta); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_shuffle_up.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *delta = as_u32(a1());\n"
        "            if (simd32()) {\n"
        "                nir_def *hw = nir_load_subgroup_invocation(&b_);\n"
        "                nir_def *tgt = sgm_mask_lane(nir_isub(&b_, nir_iand_imm(&b_, hw, 31), delta));\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, tgt); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_up(&b_, c, delta); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_shuffle_xor.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *mask = as_u32(a1());\n"
        "            if (simd32()) mask = nir_iand_imm(&b_, mask, 31);\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle_xor(&b_, c, mask); });\n"
        "            return true;\n"
        "        }\n"
        "        auto emit_shuffle_and_fill = [&](bool is_down, bool is_quad) -> bool {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *data_v = a0();\n"
        "            nir_def *fill_v = a1();\n"
        "            nir_def *delta = as_u32(a2());\n"
        "            nir_def *max_mod = is_quad\n"
        "                                   ? nir_imm_int(&b_, 4)\n"
        "                                   : (simd32() ? nir_imm_int(&b_, 32) : nir_load_subgroup_size(&b_));",
        "air_to_nir.cpp PR #108 simd32 reductions, prefix scans, shuffles",
    )
    patch_replace(
        air_cpp,
        "            if (func_uses_sgm_) {\n"
        "                nir_def *sg = nir_iand_imm(&b_, inv, 31);\n"
        "                target = sgm_mask_lane(is_down ? nir_iadd(&b_, sg, d) : nir_isub(&b_, sg, d));\n"
        "            } else {\n"
        "                nir_def *sz_m1 = nir_iadd_imm(&b_, nir_load_subgroup_size(&b_), -1);\n"
        "                target = nir_iand(&b_, is_down ? nir_iadd(&b_, inv, d) : nir_isub(&b_, inv, d), sz_m1);\n"
        "            }\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, target); });\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_broadcast.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *lane = as_u32(a1());\n"
        "            if (func_uses_sgm_) {\n"
        "                nir_def *tgt = sgm_mask_lane(lane);\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, tgt); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_invocation(&b_, c, lane); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_broadcast_first.\") && a0()) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_first_invocation(&b_, c); });\n"
        "            return true;\n"
        "        }\n"
        "        // 4. Subgroup votes, ballot, active_threads_mask, elect\n"
        "        if (op == \"air.simd_all\" && a0()) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);\n"
        "            out.ssa = _nir_build_vote_all(&b_, 1, cond);\n"
        "            return true;\n"
        "        }\n"
        "        if (op == \"air.simd_any\" && a0()) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);\n"
        "            out.ssa = _nir_build_vote_any(&b_, 1, cond);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_ballot\") && a0()) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            uint32_t dnc = 1, dbs = 64; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);\n"
        "            out.ssa = _nir_build_ballot(&b_, 1, dbs, cond);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_active_threads_mask\")) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            uint32_t dnc = 1, dbs = 64; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            out.ssa = _nir_build_ballot(&b_, 1, dbs, nir_imm_true(&b_));\n"
        "            return true;\n"
        "        }\n"
        "        if (op == \"air.simd_is_first\") {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = _nir_build_elect(&b_, 1);\n"
        "            return true;\n"
        "        }\n"
        "        if (op == \"air.simd_is_helper_thread\") {\n"
        "            nir_def *h = (entry_.stage == AirStage::Fragment)\n"
        "                             ? nir_is_helper_invocation(&b_, 1)\n"
        "                             : nir_imm_false(&b_);\n"
        "            uint32_t dnc = 1, dbs = 1; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            out.ssa = (dbs == 1) ? h : nir_b2iN(&b_, h, dbs);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.is_uniform.\") && a0()) {\n"
        "            if (func_uses_sgm_) {\n"
        "                return fail(NM_AIR_ERR_UNSUPPORTED_INTRINSIC,\n"
        "                            op + \" is unsupported in virtual 32-lane simdgroup_matrix kernel\");\n"
        "            }\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *v = a0();\n"
        "            const unsigned nc = std::min<unsigned>(v->num_components, 16u);\n"
        "            nir_def *all_eq = nullptr;\n"
        "            for (unsigned ci = 0; ci < nc; ++ci) {\n"
        "                nir_def *c = nir_channel(&b_, v, ci);\n"
        "                if (c->bit_size == 1) c = nir_b2i32(&b_, c);\n"
        "                nir_def *first = _nir_build_read_first_invocation(&b_, c);\n"
        "                nir_def *eq = nir_ieq(&b_, c, first);\n"
        "                all_eq = all_eq ? nir_iand(&b_, all_eq, eq) : eq;\n"
        "            }\n"
        "            nir_def *voted = _nir_build_vote_all(&b_, 1, all_eq ? all_eq : nir_imm_true(&b_));\n"
        "            uint32_t dnc = 1, dbs = 1; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            out.ssa = (dbs == 1) ? voted : nir_b2iN(&b_, voted, dbs);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_simdgroup_size\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = cast_sysval_to_type(\n"
        "                func_uses_sgm_ ? nir_imm_int(&b_, 32) : nir_load_subgroup_size(&b_),\n"
        "                inst.type_id);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_thread_index_in_simdgroup\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = cast_sysval_to_type(\n"
        "                func_uses_sgm_ ? nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31)\n"
        "                               : nir_load_subgroup_invocation(&b_),\n"
        "                inst.type_id);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_simdgroup_index_in_threadgroup\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = cast_sysval_to_type(\n"
        "                func_uses_sgm_ ? nir_ushr_imm(&b_, nir_load_local_invocation_index(&b_), 5)\n"
        "                               : nir_load_subgroup_id(&b_),\n"
        "                inst.type_id);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_simdgroups_per_threadgroup\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            if (func_uses_sgm_) {",
        "            if (simd32()) {\n"
        "                nir_def *sg = nir_iand_imm(&b_, inv, 31);\n"
        "                target = sgm_mask_lane(is_down ? nir_iadd(&b_, sg, d) : nir_isub(&b_, sg, d));\n"
        "            } else {\n"
        "                nir_def *sz_m1 = nir_iadd_imm(&b_, nir_load_subgroup_size(&b_), -1);\n"
        "                target = nir_iand(&b_, is_down ? nir_iadd(&b_, inv, d) : nir_isub(&b_, inv, d), sz_m1);\n"
        "            }\n"
        "            out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, target); });\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_broadcast.\") && a0() && a1()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *lane = as_u32(a1());\n"
        "            if (simd32()) {\n"
        "                nir_def *tgt = sgm_mask_lane(lane);\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, tgt); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_invocation(&b_, c, lane); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_broadcast_first.\") && a0()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            if (simd32()) {\n"
        "                nir_def *first = sgm_mask_lane(simd32_first_lane());\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_shuffle(&b_, c, first); });\n"
        "            } else {\n"
        "                out.ssa = apply_per_comp(a0(), [&](nir_def *c) { return _nir_build_read_first_invocation(&b_, c); });\n"
        "            }\n"
        "            return true;\n"
        "        }\n"
        "        // 4. Subgroup votes, ballot, active_threads_mask, elect\n"
        "        if (op == \"air.simd_all\" && a0()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);\n"
        "            out.ssa = simd32_vote_all(cond);\n"
        "            return true;\n"
        "        }\n"
        "        if (op == \"air.simd_any\" && a0()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);\n"
        "            out.ssa = simd32() ? nir_ine_imm(&b_, simd32_ballot(cond), 0) : _nir_build_vote_any(&b_, 1, cond);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_ballot\") && a0()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            uint32_t dnc = 1, dbs = 64; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            nir_def *cond = (a0()->bit_size == 1) ? a0() : nir_ine_imm(&b_, a0(), 0);\n"
        "            out.ssa = simd32() ? nir_u2uN(&b_, simd32_ballot(cond), dbs) : _nir_build_ballot(&b_, 1, dbs, cond);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.simd_active_threads_mask\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            uint32_t dnc = 1, dbs = 64; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            out.ssa = simd32() ? nir_u2uN(&b_, simd32_ballot(nir_imm_true(&b_)), dbs)\n"
        "                               : _nir_build_ballot(&b_, 1, dbs, nir_imm_true(&b_));\n"
        "            return true;\n"
        "        }\n"
        "        if (op == \"air.simd_is_first\") {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = simd32() ? nir_ieq(&b_, nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31), simd32_first_lane())\n"
        "                               : _nir_build_elect(&b_, 1);\n"
        "            return true;\n"
        "        }\n"
        "        if (op == \"air.simd_is_helper_thread\") {\n"
        "            nir_def *h = (entry_.stage == AirStage::Fragment)\n"
        "                             ? nir_is_helper_invocation(&b_, 1)\n"
        "                             : nir_imm_false(&b_);\n"
        "            uint32_t dnc = 1, dbs = 1; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            out.ssa = (dbs == 1) ? h : nir_b2iN(&b_, h, dbs);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.is_uniform.\") && a0()) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            nir_def *first_lane = simd32() ? sgm_mask_lane(simd32_first_lane()) : nullptr;\n"
        "            nir_def *v = a0();\n"
        "            const unsigned nc = std::min<unsigned>(v->num_components, 16u);\n"
        "            nir_def *all_eq = nullptr;\n"
        "            for (unsigned ci = 0; ci < nc; ++ci) {\n"
        "                nir_def *c = nir_channel(&b_, v, ci);\n"
        "                if (c->bit_size == 1) c = nir_b2i32(&b_, c);\n"
        "                nir_def *first = first_lane ? _nir_build_shuffle(&b_, c, first_lane)\n"
        "                                            : _nir_build_read_first_invocation(&b_, c);\n"
        "                nir_def *eq = nir_ieq(&b_, c, first);\n"
        "                all_eq = all_eq ? nir_iand(&b_, all_eq, eq) : eq;\n"
        "            }\n"
        "            nir_def *voted = simd32_vote_all(all_eq ? all_eq : nir_imm_true(&b_));\n"
        "            uint32_t dnc = 1, dbs = 1; bool dfp = false;\n"
        "            get_vec_info(inst.type_id, dnc, dbs, dfp);\n"
        "            out.ssa = (dbs == 1) ? voted : nir_b2iN(&b_, voted, dbs);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_simdgroup_size\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = cast_sysval_to_type(\n"
        "                simd32() ? nir_imm_int(&b_, 32) : nir_load_subgroup_size(&b_),\n"
        "                inst.type_id);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_thread_index_in_simdgroup\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = cast_sysval_to_type(\n"
        "                simd32() ? nir_iand_imm(&b_, nir_load_subgroup_invocation(&b_), 31)\n"
        "                         : nir_load_subgroup_invocation(&b_),\n"
        "                inst.type_id);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_simdgroup_index_in_threadgroup\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            out.ssa = cast_sysval_to_type(\n"
        "                simd32() ? nir_ushr_imm(&b_, nir_load_local_invocation_index(&b_), 5)\n"
        "                         : nir_load_subgroup_id(&b_),\n"
        "                inst.type_id);\n"
        "            return true;\n"
        "        }\n"
        "        if (starts_with(op, \"air.get_simdgroups_per_threadgroup\")) {\n"
        "            meta_.uses_subgroups = true;\n"
        "            if (simd32()) {",
        "air_to_nir.cpp PR #108 simd32 rotate, broadcast, votes, ballot, getters",
    )
    patch_replace(
        nm / "cpp/air-to-nir/src/air_to_nir.cpp",
        "            case AirArgKind::FrontFacing:\n"
        "                av.ssa = cast_sysval_to_type(nir_load_front_face(&b_, 1), tid);\n"
        "                break;",
        "            case AirArgKind::FrontFacing: {\n"
        "                // Adreno 730v3 (a7xx_gen1, has_implicit_fragface_fragcoord_ij_linear=false)\n"
        "                // requires a live SYSTEM_VALUE_BARYCENTRIC_LINEAR_PIXEL sysval allocated in ir3\n"
        "                // (matching GRAS/RB ij_linear_pixel + SP_REG_PROG_ID_1.ij_linear_pixel) for\n"
        "                // hardware to populate hrN.x (faceness). Without it, [[front_facing]] reads\n"
        "                // stale register state and breaks RenderBox path_interior signed winding\n"
        "                // (Lock Screen Liquid Glass clock bowtie artifacts).\n"
        "                nir_def *ff = nir_load_front_face(&b_, 1);\n"
        "                struct _nir_load_barycentric_pixel_indices lbi{};\n"
        "                lbi.interp_mode = INTERP_MODE_NOPERSPECTIVE;\n"
        "                nir_def *lin_ij = _nir_build_load_barycentric_pixel(&b_, 32, lbi);\n"
        "                nir_def *lin_x = nir_channel(&b_, lin_ij, 0);\n"
        "                nir_def *never_true = nir_feq(&b_, lin_x, nir_imm_float(&b_, -1.234567e+30f));\n"
        "                ff = nir_ixor(&b_, ff, never_true);\n"
        "                av.ssa = cast_sysval_to_type(ff, tid);\n"
        "                break;\n"
        "            }",
        "air_to_nir.cpp A730v3 FrontFacing IJ_LINEAR_PIXEL sysval fix",
    )

    # 3b. Rust metal-plan layout.rs: exact A730 2 MiB GMEM usable budget (0x1F8000 = 2 MiB - 4*8 KiB CCU)
    patch_replace(
        nm / "rust/metal-plan/src/layout.rs",
        "    ADRENO740_CHIP_ID, ADRENO740_LINEAR_ALIGN_BGRA8, ADRENO740_LINEAR_ALIGN_RGBA16F,\n"
        "    ADRENO750_CHIP_ID, GOP_SCANOUT_HEIGHT, GOP_SCANOUT_STRIDE_BYTES, GOP_SCANOUT_WIDTH,",
        "    ADRENO730_CHIP_ID, ADRENO740_CHIP_ID, ADRENO740_LINEAR_ALIGN_BGRA8, ADRENO740_LINEAR_ALIGN_RGBA16F,\n"
        "    ADRENO750_CHIP_ID, GOP_SCANOUT_HEIGHT, GOP_SCANOUT_STRIDE_BYTES, GOP_SCANOUT_WIDTH,",
        "rust/metal-plan/src/layout.rs import ADRENO730_CHIP_ID",
    )
    patch_replace(
        nm / "rust/metal-plan/src/layout.rs",
        "pub const ADRENO740_GMEM_USABLE_BYTES: u32 = 0x002F_4000; // 3 MiB - 48 KiB color CCU @ 0x2F4000\n"
        "pub const ADRENO750_GMEM_USABLE_BYTES: u32 = 0x002A_C000; // 3 MiB - 6*48 KiB VPC attr buf - 48 KiB color CCU\n\n"
        "#[inline]\n"
        "pub const fn gmem_usable_bytes_for_chip(chip_id: u32) -> u32 {\n"
        "    if chip_id == ADRENO750_CHIP_ID {\n"
        "        ADRENO750_GMEM_USABLE_BYTES\n"
        "    } else {\n"
        "        ADRENO740_GMEM_USABLE_BYTES\n"
        "    }\n"
        "}",
        "pub const ADRENO730_GMEM_USABLE_BYTES: u32 = 0x001F_8000; // 2 MiB - 4*8 KiB color CCU @ 0x1F8000\n"
        "pub const ADRENO740_GMEM_USABLE_BYTES: u32 = 0x002F_4000; // 3 MiB - 48 KiB color CCU @ 0x2F4000\n"
        "pub const ADRENO750_GMEM_USABLE_BYTES: u32 = 0x002A_C000; // 3 MiB - 6*48 KiB VPC attr buf - 48 KiB color CCU\n\n"
        "#[inline]\n"
        "pub const fn gmem_usable_bytes_for_chip(chip_id: u32) -> u32 {\n"
        "    match chip_id {\n"
        "        ADRENO730_CHIP_ID => ADRENO730_GMEM_USABLE_BYTES,\n"
        "        ADRENO750_CHIP_ID => ADRENO750_GMEM_USABLE_BYTES,\n"
        "        _ => ADRENO740_GMEM_USABLE_BYTES,\n"
        "    }\n"
        "}",
        "rust/metal-plan/src/layout.rs A730 2 MiB GMEM usable bytes",
    )

    # 4. compiler-shim: allow NM_ADRENO730_CHIP_ID
    patch_replace(
        nm / "cpp/compiler-shim/src/compiler_shim.cpp",
        "if (chip_id != NM_ADRENO740_CHIP_ID) {",
        "if (chip_id != NM_ADRENO730_CHIP_ID && chip_id != NM_ADRENO740_CHIP_ID) {",
        "compiler_shim.cpp allow A730",
    )

    # 5. pm4-a740 GMEM & CCU constants for Adreno 730 (2 MiB GMEM, 4 CCUs, tile_align_w=64, CCU @ 0x1F8000)
    patch_replace(
        nm / "cpp/pm4-a740/include/pm4_a740/gmem_a740.h",
        "#define NM_A740_GMEM_TOTAL_BYTES        UINT32_C(0x00300000) /* 3 MiB */\n"
        "#define NM_A740_GMEM_COLOR_CCU_OFFSET   UINT32_C(0x002F4000) /* 3 MiB - 6 * 8 KiB */\n"
        "#define NM_A740_GMEM_USABLE_BYTES       UINT32_C(0x002F4000)",
        "#define NM_A730_GMEM_TOTAL_BYTES        UINT32_C(0x00200000) /* 2 MiB */\n"
        "#define NM_A730_GMEM_COLOR_CCU_OFFSET   UINT32_C(0x001F8000) /* 2 MiB - 4 * 8 KiB */\n"
        "#define NM_A730_GMEM_USABLE_BYTES       UINT32_C(0x001F8000)\n"
        "#define NM_A730_SYSMEM_COLOR_CCU_OFFSET UINT32_C(0x00100000) /* 4 CCUs * 256 KiB depth */\n"
        "#define NM_A730_TILE_ALIGN_W            UINT32_C(64)\n"
        "#define NM_A730_TILE_MAX_W              UINT32_C(1024) /* Mesa FD725/A730v3 hardware bin limit */\n"
        "#define NM_A730_TILE_MAX_H              UINT32_C(1024)\n"
        "#define NM_A740_GMEM_TOTAL_BYTES        UINT32_C(0x00300000) /* 3 MiB */\n"
        "#define NM_A740_GMEM_COLOR_CCU_OFFSET   UINT32_C(0x002F4000) /* 3 MiB - 6 * 8 KiB */\n"
        "#define NM_A740_GMEM_USABLE_BYTES       UINT32_C(0x002F4000)",
        "gmem_a740.h A730 2 MiB GMEM & 1024x1024 tile_max constants",
    )
    patch_replace(
        nm / "cpp/pm4-a740/include/pm4_a740/ib_writer.hpp",
        "[[nodiscard]] bool is_a750() const { return limits_.chip_id == NM_ADRENO750_CHIP_ID; }",
        "[[nodiscard]] bool is_a730() const { return limits_.chip_id == NM_ADRENO730_CHIP_ID; }\n"
        "    [[nodiscard]] bool is_a750() const { return limits_.chip_id == NM_ADRENO750_CHIP_ID; }",
        "ib_writer.hpp is_a730()",
    )
    patch_replace(
        nm / "cpp/pm4-a740/src/gmem_a740.cpp",
        "    uint32_t tile_align_w = NM_A740_TILE_ALIGN_W;\n"
        "    uint32_t block_align_shift = 3u;\n"
        "    if (min_cpp == 1u && (tile_align_w % 64u) != 0u) {\n"
        "        tile_align_w *= 2u;\n"
        "        block_align_shift -= 1u;\n"
        "    }\n"
        "    const uint32_t tile_align_h = NM_A740_TILE_ALIGN_H;\n"
        "    const uint32_t gmem_align = (1u << block_align_shift) * tile_align_w * tile_align_h;\n"
        "    const uint32_t usable_gmem_bytes =\n"
        "        (chip_id == NM_ADRENO750_CHIP_ID) ? NM_A750_GMEM_USABLE_BYTES : NM_A740_GMEM_USABLE_BYTES;",
        "    uint32_t tile_align_w = (chip_id == NM_ADRENO730_CHIP_ID) ? NM_A730_TILE_ALIGN_W : NM_A740_TILE_ALIGN_W;\n"
        "    uint32_t block_align_shift = 3u;\n"
        "    if (min_cpp == 1u && (tile_align_w % 64u) != 0u) {\n"
        "        tile_align_w *= 2u;\n"
        "        block_align_shift -= 1u;\n"
        "    }\n"
        "    const uint32_t tile_align_h = NM_A740_TILE_ALIGN_H;\n"
        "    const uint32_t gmem_align = (1u << block_align_shift) * tile_align_w * tile_align_h;\n"
        "    const uint32_t usable_gmem_bytes =\n"
        "        (chip_id == NM_ADRENO750_CHIP_ID) ? NM_A750_GMEM_USABLE_BYTES :\n"
        "        (chip_id == NM_ADRENO730_CHIP_ID) ? NM_A730_GMEM_USABLE_BYTES : NM_A740_GMEM_USABLE_BYTES;",
        "gmem_a740.cpp A730 tile_align_w & usable_gmem_bytes",
    )
    patch_replace(
        nm / "cpp/pm4-a740/src/gmem_a740.cpp",
        "    const uint32_t max_w =\n"
        "        (std::min(NM_A740_TILE_MAX_W, align_up_u32(rp->render_width, tile_align_w)) / tile_align_w) *\n"
        "        tile_align_w;\n"
        "    const uint32_t max_h =\n"
        "        (std::min(NM_A740_TILE_MAX_H, align_up_u32(rp->render_height, tile_align_h)) / tile_align_h) *\n"
        "        tile_align_h;",
        "    const uint32_t tile_max_w = (chip_id == NM_ADRENO730_CHIP_ID) ? NM_A730_TILE_MAX_W : NM_A740_TILE_MAX_W;\n"
        "    const uint32_t tile_max_h = (chip_id == NM_ADRENO730_CHIP_ID) ? NM_A730_TILE_MAX_H : NM_A740_TILE_MAX_H;\n"
        "    const uint32_t max_w =\n"
        "        (std::min(tile_max_w, align_up_u32(rp->render_width, tile_align_w)) / tile_align_w) *\n"
        "        tile_align_w;\n"
        "    const uint32_t max_h =\n"
        "        (std::min(tile_max_h, align_up_u32(rp->render_height, tile_align_h)) / tile_align_h) *\n"
        "        tile_align_h;",
        "gmem_a740.cpp A730 tile_max_w/tile_max_h = 1024x1024",
    )
    patch_replace(
        nm / "cpp/pm4-a740/src/gmem_a740.cpp",
        "        const uint32_t gmem_ccu_offset =\n"
        "            writer.is_a750() ? NM_A750_GMEM_COLOR_CCU_OFFSET : NM_A740_GMEM_COLOR_CCU_OFFSET;",
        "        const uint32_t gmem_ccu_offset =\n"
        "            writer.is_a750() ? NM_A750_GMEM_COLOR_CCU_OFFSET :\n"
        "            writer.is_a730() ? NM_A730_GMEM_COLOR_CCU_OFFSET : NM_A740_GMEM_COLOR_CCU_OFFSET;",
        "gmem_a740.cpp A730 CCU offset 0x1F8000",
    )
    patch_replace(
        nm / "cpp/pm4-a740/src/gmem_a740.cpp",
        "    const auto ccu_sys = RB_CCU_CACHE_CNTL(\n"
        "        A7XX,\n"
        "        .depth_offset_hi = 0,\n"
        "        .color_offset_hi = 0,\n"
        "        .depth_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .depth_offset = 0,\n"
        "        .color_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .color_offset = 0x180000u,\n"
        "    );",
        "    const auto ccu_sys = RB_CCU_CACHE_CNTL(\n"
        "        A7XX,\n"
        "        .depth_offset_hi = 0,\n"
        "        .color_offset_hi = 0,\n"
        "        .depth_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .depth_offset = 0,\n"
        "        .color_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .color_offset = writer.is_a730() ? NM_A730_SYSMEM_COLOR_CCU_OFFSET : 0x180000u,\n"
        "    );",
        "gmem_a740.cpp A730 sysmem CCU color_offset 0x100000",
    )
    patch_replace(
        nm / "cpp/pm4-a740/src/sysmem_3d.cpp",
        "    const auto ccu_cache = RB_CCU_CACHE_CNTL(\n"
        "        A7XX,\n"
        "        .depth_offset_hi = 0,\n"
        "        .color_offset_hi = 0,\n"
        "        .depth_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .depth_offset = 0,\n"
        "        .color_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .color_offset = 0x180000u,\n"
        "    );",
        "    const auto ccu_cache = RB_CCU_CACHE_CNTL(\n"
        "        A7XX,\n"
        "        .depth_offset_hi = 0,\n"
        "        .color_offset_hi = 0,\n"
        "        .depth_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .depth_offset = 0,\n"
        "        .color_cache_size = CCU_CACHE_SIZE_FULL,\n"
        "        .color_offset = writer.is_a730() ? NM_A730_SYSMEM_COLOR_CCU_OFFSET : 0x180000u,\n"
        "    );",
        "sysmem_3d.cpp A730 sysmem CCU color_offset 0x100000",
    )

    # 5b. ib_writer.cpp: A730 UCHE_CACHE_WAYS=0 + full A2D sysmem clear-sync blit/UCHE/depth cache coherency
    #     (fixes RenderBox STENCIL8 stencil-then-cover Lock Screen 16:12 Big Clock triangle artifacts!)
    ib_writer_path = nm / "cpp/pm4-a740/src/ib_writer.cpp"
    patch_replace(
        ib_writer_path,
        "    NmEmitStatus st = emit_ev(CCU_CLEAN_COLOR);\n"
        "    if (st != NM_EMIT_OK) return st;\n"
        "    if (ds_cleared) {\n"
        "        st = emit_ev(CCU_CLEAN_DEPTH);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    static const bool sSplitAllBarriersClr = []() {\n"
        "        const char *e = getenv(\"NATIVE_METAL_SPLIT_ALL_BARRIERS\");\n"
        "        return e && e[0] != '\\0' && e[0] != '0';\n"
        "    }();\n"
        "    const bool split_clr_sync = sSplitAllBarriersClr || is_a750();\n"
        "    if (split_clr_sync) {\n"
        "        st = emit_pkt7(CP_WAIT_MEM_WRITES, nullptr, 0);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "        st = emit_pkt7(CP_WAIT_FOR_IDLE, nullptr, 0);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (ds_cleared) {\n"
        "        st = emit_ev(CCU_INVALIDATE_DEPTH);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (color_cleared) {\n"
        "        st = emit_ev(CCU_INVALIDATE_COLOR);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    st = emit_pkt7(CP_WAIT_FOR_IDLE, nullptr, 0);\n"
        "    if (st != NM_EMIT_OK) return st;\n"
        "    dirty_domains_ &= ~(NM_DIRTY_CCU_COLOR | NM_DIRTY_BLIT_CACHE);\n"
        "    ccu_color_multi_mrt_or_layered_ = false;\n"
        "    if (ds_cleared) {\n"
        "        dirty_domains_ &= ~NM_DIRTY_CCU_DEPTH;\n"
        "        barrier_depth_ccu_invalidated_ = true;\n"
        "    }\n"
        "    if (color_cleared) {\n"
        "        barrier_color_ccu_invalidated_ = true;\n"
        "    }\n"
        "    if (barrier_color_ccu_invalidated_ && barrier_depth_ccu_invalidated_) {\n"
        "        barrier_ccu_invalidated_ = true;\n"
        "    }\n"
        "    // Keep barrier_uche_invalidated_ = false so a subsequent TPL1 read of a clear-only pass\n"
        "    // still invalidates stale UCHE lines on the next read barrier.\n"
        "    barrier_uche_invalidated_ = false;\n"
        "    barrier_wfi_done_ = true;",
        "    const bool clean_blit = (dirty_domains_ & NM_DIRTY_BLIT_CACHE) != 0u;\n"
        "    const bool a730_inv_uche = is_a730();\n"
        "    const bool clean_depth = ds_cleared || (a730_inv_uche && (dirty_domains_ & NM_DIRTY_CCU_DEPTH) != 0u);\n"
        "    const bool dirty_color = (dirty_domains_ & NM_DIRTY_CCU_COLOR) != 0u;\n"
        "    const bool cp_mem_dirty = (dirty_domains_ & NM_DIRTY_CP_MEM_WRITE) != 0u;\n"
        "    const bool clean_uche = a730_inv_uche && has_dirty_uche();\n"
        "    const bool inv_depth = clean_depth;\n"
        "    const bool inv_color = color_cleared || (a730_inv_uche && dirty_color);\n"
        "    // Always invalidate UCHE on A730 sysmem clears so TPL1 never samples stale texture lines.\n"
        "    const bool inv_uche = a730_inv_uche;\n"
        "    NmEmitStatus st = emit_ev(CCU_CLEAN_COLOR);\n"
        "    if (st != NM_EMIT_OK) return st;\n"
        "    if (clean_depth) {\n"
        "        st = emit_ev(CCU_CLEAN_DEPTH);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (clean_blit) {\n"
        "        st = emit_ev(CCU_RESOLVE_CLEAN);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (clean_uche) {\n"
        "        st = emit_ev(cp_mem_dirty ? CACHE_FLUSH7 : CACHE_CLEAN);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    static const bool sSplitAllBarriersClr = []() {\n"
        "        const char *e = getenv(\"NATIVE_METAL_SPLIT_ALL_BARRIERS\");\n"
        "        return e && e[0] != '\\0' && e[0] != '0';\n"
        "    }();\n"
        "    const bool split_clr_sync = sSplitAllBarriersClr || is_a750() || clean_uche;\n"
        "    if (split_clr_sync) {\n"
        "        st = emit_pkt7(CP_WAIT_MEM_WRITES, nullptr, 0);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "        st = emit_pkt7(CP_WAIT_FOR_IDLE, nullptr, 0);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (inv_depth) {\n"
        "        st = emit_ev(CCU_INVALIDATE_DEPTH);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (inv_color) {\n"
        "        st = emit_ev(CCU_INVALIDATE_COLOR);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (inv_uche) {\n"
        "        st = emit_ev(CACHE_INVALIDATE7);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    if (!split_clr_sync) {\n"
        "        st = emit_pkt7(CP_WAIT_MEM_WRITES, nullptr, 0);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    st = emit_pkt7(CP_WAIT_FOR_IDLE, nullptr, 0);\n"
        "    if (st != NM_EMIT_OK) return st;\n"
        "    if (a730_inv_uche && cp_mem_dirty) {\n"
        "        st = emit_pkt7(CP_WAIT_FOR_ME, nullptr, 0);\n"
        "        if (st != NM_EMIT_OK) return st;\n"
        "    }\n"
        "    dirty_domains_ &= ~(NM_DIRTY_CCU_COLOR | NM_DIRTY_BLIT_CACHE);\n"
        "    ccu_color_multi_mrt_or_layered_ = false;\n"
        "    barrier_color_ccu_flushed_ = true;\n"
        "    if (clean_uche) {\n"
        "        dirty_domains_ &= ~(NM_DIRTY_UCHE_WRITE | NM_DIRTY_IMAGE_WRITE);\n"
        "        barrier_uche_flushed_ = true;\n"
        "    }\n"
        "    if (a730_inv_uche) {\n"
        "        dirty_domains_ &= ~NM_DIRTY_CP_MEM_WRITE;\n"
        "    }\n"
        "    if (clean_depth) {\n"
        "        dirty_domains_ &= ~NM_DIRTY_CCU_DEPTH;\n"
        "    }\n"
        "    if ((dirty_domains_ & (NM_DIRTY_CCU_COLOR | NM_DIRTY_CCU_DEPTH | NM_DIRTY_BLIT_CACHE)) == 0u) {\n"
        "        barrier_ccu_flushed_ = true;\n"
        "    }\n"
        "    if (inv_depth) {\n"
        "        barrier_depth_ccu_invalidated_ = true;\n"
        "    }\n"
        "    if (inv_color) {\n"
        "        barrier_color_ccu_invalidated_ = true;\n"
        "    }\n"
        "    if (barrier_color_ccu_invalidated_ && barrier_depth_ccu_invalidated_) {\n"
        "        barrier_ccu_invalidated_ = true;\n"
        "    }\n"
        "    barrier_uche_invalidated_ = inv_uche;\n"
        "    if (inv_uche) {\n"
        "        barrier_cche_invalidated_ = true;\n"
        "    }\n"
        "    barrier_wfi_done_ = true;",
        "ib_writer.cpp A730 emit_a740_sysmem_clear_sync blit/UCHE/stencil coherency",
    )
    patch_replace(
        ib_writer_path,
        "        UCHE_CACHE_WAYS(A7XX, .dword = a750 ? sA750UcheWays : 0x00040004u),\n"
        "        A6XX_TPL1_DBG_ECO_CNTL(.linear_mipmap_fallback_in_blocks = true, .dword = 0x11100000u),\n"
        "        // Preserve 0x000c0700 (TP_UBWC_FLAG_HINT | bit 19) on Adreno 750 so TPL1\n"
        "        // and BLIT_OP_SCALE match RB_CMP_DBG_ECO_CNTL bit 19 when decoding UBWC 4.0 flag buffers.\n"
        "        A6XX_TPL1_DBG_ECO_CNTL1(.dword = a750 ? 0x000c0700u : 0x00000724u),\n"
        "        A6XX_SP_CHICKEN_BITS(.eolm_enable = true, .dword = a750 ? 0x10000400u : 0x10001400u),\n"
        "        SP_CHICKEN_BITS_1(A7XX, .dword = a750 ? 0x00400000u : 0x00400400u),\n"
        "        SP_CHICKEN_BITS_2(A7XX, .dword = a750 ? 0x00431800u : 0x00430800u),\n"
        "        SP_CHICKEN_BITS_3(A7XX, .dword = a750 ? 0x00800000u : 0u),\n"
        "        SP_HLSQ_DBG_ECO_CNTL(A7XX, .dword = 0u),\n"
        "        A6XX_SP_DBG_ECO_CNTL(.dword = 0x10000000u),\n"
        "        PC_MODE_CNTL(A7XX, .dword = a750 ? 0x00003f1fu : 0x00001f1fu),\n"
        "        PC_DBG_ECO_CNTL(A7XX, .dword = 0x00100000u),\n"
        "        PC_UNKNOWN_9E24(A7XX, .dword = a750 ? 0x01585600u : 0x21585600u),\n"
        "        VFD_DBG_ECO_CNTL(A7XX, .dword = 0x00008000u),\n"
        "        SP_ISDB_CNTL(A7XX, .dword = 0u),\n"
        "        SP_UNKNOWN_AE6A(A7XX, .dword = 0u),\n"
        "        SP_HLSQ_TIMEOUT_THRESHOLD_DP(A7XX, .dword = 0x00000080u),\n"
        "        SP_HLSQ_DBG_ECO_CNTL_1(A7XX, .dword = 0u),\n"
        "        A6XX_SP_NC_MODE_CNTL_2(.dword = 0u),\n"
        "        A6XX_SP_PERFCTR_SHADER_MASK(.dword = 0x3fu),\n"
        "        GRAS_DBG_ECO_CNTL(A7XX, .dword = 0x00004800u),",
        "        UCHE_CACHE_WAYS(A7XX, .dword = a750 ? sA750UcheWays : (is_a730() ? 0x00000000u : 0x00040004u)),\n"
        "        // Exact Mesa freedreno_devices.py a730_raw_magic_regs on Adreno 730 (0x07030002).\n"
        "        A6XX_TPL1_DBG_ECO_CNTL(.linear_mipmap_fallback_in_blocks = true, .dword = is_a730() ? 0x01000000u : 0x11100000u),\n"
        "        // Preserve 0x000c0700 (TP_UBWC_FLAG_HINT | bit 19) on Adreno 750 so TPL1\n"
        "        // and BLIT_OP_SCALE match RB_CMP_DBG_ECO_CNTL bit 19 when decoding UBWC 4.0 flag buffers.\n"
        "        A6XX_TPL1_DBG_ECO_CNTL1(.dword = a750 ? 0x000c0700u : 0x00000724u),\n"
        "        A6XX_SP_CHICKEN_BITS(.eolm_enable = true, .dword = a750 ? 0x10000400u : (is_a730() ? 0x00001400u : 0x10001400u)),\n"
        "        SP_CHICKEN_BITS_1(A7XX, .dword = a750 ? 0x00400000u : (is_a730() ? 0x00402400u : 0x00400400u)),\n"
        "        SP_CHICKEN_BITS_2(A7XX, .dword = a750 ? 0x00431800u : (is_a730() ? 0x00000000u : 0x00430800u)),\n"
        "        SP_CHICKEN_BITS_3(A7XX, .dword = a750 ? 0x00800000u : 0u),\n"
        "        SP_HLSQ_DBG_ECO_CNTL(A7XX, .dword = is_a730() ? 0x00008000u : 0u),\n"
        "        A6XX_SP_DBG_ECO_CNTL(.dword = 0x10000000u),\n"
        "        PC_MODE_CNTL(A7XX, .dword = a750 ? 0x00003f1fu : 0x00001f1fu),\n"
        "        PC_DBG_ECO_CNTL(A7XX, .dword = is_a730() ? 0x20080000u : 0x00100000u),\n"
        "        PC_UNKNOWN_9E24(A7XX, .dword = a750 ? 0x01585600u : (is_a730() ? 0x21fc7f00u : 0x21585600u)),\n"
        "        VFD_DBG_ECO_CNTL(A7XX, .dword = is_a730() ? 0x00000000u : 0x00008000u),\n"
        "        SP_ISDB_CNTL(A7XX, .dword = 0u),\n"
        "        SP_UNKNOWN_AE6A(A7XX, .dword = 0u),\n"
        "        SP_HLSQ_TIMEOUT_THRESHOLD_DP(A7XX, .dword = 0x00000080u),\n"
        "        SP_HLSQ_DBG_ECO_CNTL_1(A7XX, .dword = 0u),\n"
        "        A6XX_SP_NC_MODE_CNTL_2(.dword = 0u),\n"
        "        A6XX_SP_PERFCTR_SHADER_MASK(.dword = 0x3fu),\n"
        "        GRAS_DBG_ECO_CNTL(A7XX, .dword = is_a730() ? 0x00000800u : 0x00004800u),",
        "ib_writer.cpp FD730 exact a730_raw_magic_regs + UCHE_CACHE_WAYS=0",
    )
    patch_replace(
        ib_writer_path,
        "    const uint32_t uche_0e10_to_0e12[3] = {\n"
        "        0u,\n"
        "        a750 ? 0x00000080u : 0u,\n"
        "        a750 ? 0x40000000u : 0u,\n"
        "    };",
        "    const uint32_t uche_0e10_to_0e12[3] = {\n"
        "        0u,\n"
        "        a750 ? 0x00000080u : (is_a730() ? 0x00000040u : 0u),\n"
        "        a750 ? 0x40000000u : (is_a730() ? 0x03200000u : 0u),\n"
        "    };",
        "ib_writer.cpp FD730 exact UCHE_UNKNOWN_0E11/0E12 magic regs",
    )

    # 5c. emitter.cpp: enable UBWC-UCHE coherent barriers & silicon-tuned A730 SYSMEM-first 120 Hz policy
    #     (full A740 parity for high-tile & persistent 1x FB-fetch SYSMEM demotion — live A730 benchmarks
    #      proved SYSMEM is 2.0x faster on UBWC FB-fetch [0.77ms vs 1.53ms] and 1.76x faster on 48-draw
    #      LINEAR FB-fetch [1.52ms vs 2.67ms] without HW-VSC! Keep only compact <=16-draw full-screen
    #      LINEAR FB-fetch Glass passes in 2 MiB GMEM, and reset primitive_restart across tiles.)
    emitter_path = nm / "cpp/pm4-a740/src/emitter.cpp"
    for old_e, new_e, lbl in [
        (
            "    const bool a740_ubwc_uche_ok =\n"
            "        (limits.chip_id == NM_ADRENO740_CHIP_ID) && !sDisableUbwcUcheCoherent;",
            "    const bool a740_ubwc_uche_ok =\n"
            "        (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) && !sDisableUbwcUcheCoherent;",
            "emitter.cpp a740_ubwc_uche_ok A730 parity",
        ),
        (
            "                        const bool a740_prefer_sysmem_1x =\n"
            "                            (limits.chip_id == NM_ADRENO740_CHIP_ID) &&",
            "                        const bool a740_prefer_sysmem_1x =\n"
            "                            (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&",
            "emitter.cpp a740_prefer_sysmem_1x A730 parity",
        ),
        (
            "                                const bool a740_gmem_clear_ubwc =\n"
            "                                    (limits.chip_id == NM_ADRENO740_CHIP_ID) &&\n"
            "                                    a740_gmem_clear_ubwc_enabled() &&\n"
            "                                    has_tiled_or_ubwc && !has_stored_linear_color &&\n"
            "                                    any_clear && !any_load && !has_indirect_draw &&\n"
            "                                    ((plan.total_tiles <= 4u && early_draw_count <= 2048u) ||\n"
            "                                     (early_draw_count <= 8u));",
            "                                static const bool sDisableA730UiGmem = []() {\n"
            "                                    const char *e = getenv(\"NATIVE_METAL_DISABLE_A730_UI_GMEM\");\n"
            "                                    return e && e[0] != '\\0' && e[0] != '0';\n"
            "                                }();\n"
            "                                // A730 2 MiB on-chip GMEM UI Blend optimization: keep 1x color-only\n"
            "                                // clear-without-load UBWC/TILE6_3 compositing passes (<=16 tiles, <=128\n"
            "                                // draws, e.g. 2880x1800 WindowServer/UI blend) in >300 GB/s GMEM SRAM.\n"
            "                                const bool a730_ui_clear_ubwc =\n"
            "                                    (limits.chip_id == NM_ADRENO730_CHIP_ID) && !sDisableA730UiGmem &&\n"
            "                                    !rp.has_depth_stencil && (rp.color_count == 1u) &&\n"
            "                                    (plan.total_tiles <= 16u) && (early_draw_count <= 128u);\n"
            "                                const bool a740_gmem_clear_ubwc =\n"
            "                                    (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&\n"
            "                                    a740_gmem_clear_ubwc_enabled() &&\n"
            "                                    has_tiled_or_ubwc && !has_stored_linear_color &&\n"
            "                                    any_clear && !any_load && !has_indirect_draw &&\n"
            "                                    ((plan.total_tiles <= 4u && early_draw_count <= 2048u) ||\n"
            "                                     (early_draw_count <= 8u) ||\n"
            "                                     a730_ui_clear_ubwc);",
            "emitter.cpp a740_gmem_clear_ubwc A730 parity + 2 MiB GMEM UI blend",
        ),
        (
            "                                const bool a740_high_tile_color_early =\n"
            "                                    limits.chip_id == NM_ADRENO740_CHIP_ID &&",
            "                                const bool a740_high_tile_color_early =\n"
            "                                    (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&",
            "emitter.cpp a740_high_tile_color_early A730 parity",
        ),
        (
            "                                const bool a740_zero_draw_linear_multi_tile =\n"
            "                                    limits.chip_id == NM_ADRENO740_CHIP_ID && !sDisableZeroDrawSysmem &&",
            "                                const bool a740_zero_draw_linear_multi_tile =\n"
            "                                    (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) && !sDisableZeroDrawSysmem &&",
            "emitter.cpp a740_zero_draw_linear_multi_tile A730 parity",
        ),
        (
            "                                const bool a740_3d_sysmem_1x =\n"
            "                                    (limits.chip_id == NM_ADRENO740_CHIP_ID) &&",
            "                                const bool a740_3d_sysmem_1x =\n"
            "                                    (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&",
            "emitter.cpp a740_3d_sysmem_1x A730 parity",
        ),
        (
            "                            bool fb_persistent_1x_ok = false;\n"
            "                            if (limits.chip_id == NM_ADRENO740_CHIP_ID &&\n"
            "                                a740_prefer_sysmem_1x_active(limits.lrz_tracker != nullptr) &&",
            "                            bool fb_persistent_1x_ok = false;\n"
            "                            if ((limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&\n"
            "                                a740_prefer_sysmem_1x_active(limits.lrz_tracker != nullptr) &&",
            "emitter.cpp fb_persistent_1x_ok A730 parity (SYSMEM for multi-tile UBWC/high-draw FB-fetch)",
        ),
        (
            "                        if (limits.chip_id == NM_ADRENO740_CHIP_ID &&\n"
            "                            a740_gmem_clear_ubwc_enabled() &&",
            "                        if ((limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&\n"
            "                            a740_gmem_clear_ubwc_enabled() &&",
            "emitter.cpp post_a740_gmem_clear_ubwc A730 parity",
        ),
        (
            "                            post_a740_gmem_clear_ubwc =\n"
            "                                p_has_tiled_or_ubwc && !p_has_stored_linear_color &&\n"
            "                                p_any_clear && !p_any_load &&\n"
            "                                ((gmem_active_tiles <= 4u && pass_draw_count <= 2048u) ||\n"
            "                                 (pass_draw_count <= 8u));",
            "                            static const bool sDisableA730UiGmemPost = []() {\n"
            "                                const char *e = getenv(\"NATIVE_METAL_DISABLE_A730_UI_GMEM\");\n"
            "                                return e && e[0] != '\\0' && e[0] != '0';\n"
            "                            }();\n"
            "                            const bool a730_ui_clear_ubwc_post =\n"
            "                                (limits.chip_id == NM_ADRENO730_CHIP_ID) && !sDisableA730UiGmemPost &&\n"
            "                                !rp.has_depth_stencil && (rp.color_count == 1u) &&\n"
            "                                (gmem_active_tiles <= 16u) && (pass_draw_count <= 128u);\n"
            "                            post_a740_gmem_clear_ubwc =\n"
            "                                p_has_tiled_or_ubwc && !p_has_stored_linear_color &&\n"
            "                                p_any_clear && !p_any_load &&\n"
            "                                ((gmem_active_tiles <= 4u && pass_draw_count <= 2048u) ||\n"
            "                                 (pass_draw_count <= 8u) ||\n"
            "                                 a730_ui_clear_ubwc_post);",
            "emitter.cpp post_a740_gmem_clear_ubwc A730 2 MiB GMEM UI blend",
        ),
        (
            "                        const bool a740_linear_mrt_ls_demote =\n"
            "                            limits.chip_id == NM_ADRENO740_CHIP_ID &&",
            "                        const bool a740_linear_mrt_ls_demote =\n"
            "                            (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&",
            "emitter.cpp a740_linear_mrt_ls_demote A730 parity",
        ),
        (
            "                        const bool a740_high_tile_color_demote =\n"
            "                            limits.chip_id == NM_ADRENO740_CHIP_ID &&",
            "                        const bool a740_high_tile_color_demote =\n"
            "                            (limits.chip_id == NM_ADRENO740_CHIP_ID || limits.chip_id == NM_ADRENO730_CHIP_ID) &&",
            "emitter.cpp a740_high_tile_color_demote A730 parity",
        ),
        (
            "                                        case NM_CMD_DRAW_PRIMITIVES:\n"
            "                                        case NM_CMD_DRAW_INDEXED_PRIMITIVES:\n"
            "                                        case NM_CMD_DRAW_PRIMITIVES_INDIRECT:\n"
            "                                        case NM_CMD_DRAW_INDEXED_PRIMITIVES_INDIRECT:\n"
            "                                            seen_first_draw = true;\n"
            "                                            break;",
            "                                        case NM_CMD_DRAW_INDEXED_PRIMITIVES:\n"
            "                                        case NM_CMD_DRAW_INDEXED_PRIMITIVES_INDIRECT:\n"
            "                                            mask |= NM_DYN_RESET_PRIM_RESTART;\n"
            "                                            seen_first_draw = true;\n"
            "                                            break;\n"
            "                                        case NM_CMD_DRAW_PRIMITIVES:\n"
            "                                        case NM_CMD_DRAW_PRIMITIVES_INDIRECT:\n"
            "                                            seen_first_draw = true;\n"
            "                                            break;",
            "emitter.cpp compute_tile_reset_mask NM_DYN_RESET_PRIM_RESTART",
        ),
        (
            "                            if (!pre_vsc_fb_guard_disabled() &&\n"
            "                                !a750_linear_heavy_fb_keep_gmem &&\n"
            "                                !a750_vsc_fb_keep_gmem &&",
            "                            // Keep only compact (<=16 draws) full-screen LINEAR FB-fetch passes\n"
            "                            // (e.g. Liquid Glass full-screen backdrop blend) in 2 MiB GMEM; all\n"
            "                            // UBWC/TILE6_3 and >16-draw UI FB-fetch passes take faster SYSMEM.\n"
            "                            const bool a730_compact_linear_fb_keep_gmem =\n"
            "                                (limits.chip_id == NM_ADRENO730_CHIP_ID) &&\n"
            "                                ((rp.sample_count ? rp.sample_count : 1u) == 1u) &&\n"
            "                                !rp.has_depth_stencil &&\n"
            "                                (rp.color_count == 1u) &&\n"
            "                                (rp.colors[0].layout == NM_LAYOUT_LINEAR) &&\n"
            "                                fb_has_loaded_color &&\n"
            "                                (fb_rp_pixels >= 1500000ULL) &&\n"
            "                                (gmem_active_tiles <= 12u) &&\n"
            "                                (fb_fetch_barrier_count >= 1u) &&\n"
            "                                (pass_draw_count <= 16u);\n"
            "                            if (!pre_vsc_fb_guard_disabled() &&\n"
            "                                !a730_compact_linear_fb_keep_gmem &&\n"
            "                                !a750_linear_heavy_fb_keep_gmem &&\n"
            "                                !a750_vsc_fb_keep_gmem &&",
            "emitter.cpp keep only compact <=16-draw LINEAR FB-fetch Glass passes in A730 2 MiB GMEM",
        ),
    ]:
        patch_replace(emitter_path, old_e, new_e, lbl)

    # 5d. NativeAdrenoMetalV2.mm: report accurate Qualcomm Adreno 730 device & product name,
    #     enable TILE6_3 mipmaps, and raise trivial-present spin-loop pace ceiling from 60 Hz
    #     (16.67 ms) to ~133 Hz (7.5 ms).
    #     NOTE (Stage 135 root-cause fix): Do NOT enable ca-free-wakeup by default, single-ring A730
    #     scheduled present, or WindowServer commitAndWaitUntilSubmitted offloading of _hasEventWaits
    #     CBs — on SM8475 + macOS 27.3 those caused "[Watchdog] display 1 has become stuck after
    #     10.00s of unreadiness (2380 failures)" + CoreAnimation synchronize timeouts!
    objc_mm = nm / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
    patch_replace(
        objc_mm,
        "                            constexpr uint64_t kPaceNs = 16666667ULL; // 60 Hz\n"
        "                            const uint64_t elapsed = nowNs - prevNs;\n"
        "                            if (elapsed < kPaceNs) {\n"
        "                                const useconds_t sleepUs = static_cast<useconds_t>((kPaceNs - elapsed) / 1000ULL);\n"
        "                                if (sleepUs >= 200u && sleepUs <= 16667u) {",
        "                            constexpr uint64_t kPaceNs = 7500000ULL; // ~133 Hz cap (preserves 120 Hz, blocks 400+ FPS spin loops)\n"
        "                            const uint64_t elapsed = nowNs - prevNs;\n"
        "                            if (elapsed < kPaceNs) {\n"
        "                                const useconds_t sleepUs = static_cast<useconds_t>((kPaceNs - elapsed) / 1000ULL);\n"
        "                                if (sleepUs >= 200u && sleepUs <= 7500u) {",
        "NativeAdrenoMetalV2.mm raise loading-screen spin pace cap from 60Hz to 133Hz (unblocks 120Hz apps)",
    )
    patch_replace(
        objc_mm,
        "static inline BOOL nm_v2_tiled63_mips_enabled(uint32_t chipId) {\n"
        "    static const int sEnv = []() -> int {\n"
        "        const char *e = getenv(\"NATIVE_METAL_DISABLE_TILED_MIPS\");\n"
        "        if (e != nullptr && e[0] != '\\0') return (strcmp(e, \"0\") == 0) ? 1 : 0;\n"
        "        return -1;\n"
        "    }();\n"
        "    return (sEnv >= 0) ? (sEnv != 0 ? YES : NO) : ((chipId == NM_ADRENO750_CHIP_ID) ? YES : NO);\n"
        "}",
        "static inline BOOL nm_v2_tiled63_mips_enabled(uint32_t chipId) {\n"
        "    static const int sEnv = []() -> int {\n"
        "        const char *e = getenv(\"NATIVE_METAL_DISABLE_TILED_MIPS\");\n"
        "        if (e != nullptr && e[0] != '\\0') return (strcmp(e, \"0\") == 0) ? 1 : 0;\n"
        "        return -1;\n"
        "    }();\n"
        "    return (sEnv >= 0) ? (sEnv != 0 ? YES : NO)\n"
        "                       : ((chipId == NM_ADRENO750_CHIP_ID || chipId == NM_ADRENO730_CHIP_ID) ? YES : NO);\n"
        "}",
        "NativeAdrenoMetalV2.mm enable TILE6_3 macrotiled mipmaps on A730",
    )
    patch_replace(
        objc_mm,
        "static inline BOOL nm_v2_small_cs_tile63_enabled(uint32_t chipId) {\n"
        "    static const int sEnv = []() -> int {\n"
        "        const char *e = getenv(\"NM_A750_SMALL_CS_TILE63\");\n"
        "        if (e != nullptr && e[0] != '\\0') return (strcmp(e, \"0\") != 0) ? 1 : 0;\n"
        "        return -1;\n"
        "    }();\n"
        "    return (sEnv >= 0) ? (sEnv != 0 ? YES : NO) : ((chipId == NM_ADRENO750_CHIP_ID) ? YES : NO);\n"
        "}",
        "static inline BOOL nm_v2_small_cs_tile63_enabled(uint32_t chipId) {\n"
        "    static const int sEnv = []() -> int {\n"
        "        const char *e = getenv(\"NM_A750_SMALL_CS_TILE63\");\n"
        "        if (e != nullptr && e[0] != '\\0') return (strcmp(e, \"0\") != 0) ? 1 : 0;\n"
        "        return -1;\n"
        "    }();\n"
        "    return (sEnv >= 0) ? (sEnv != 0 ? YES : NO)\n"
        "                       : ((chipId == NM_ADRENO750_CHIP_ID || chipId == NM_ADRENO730_CHIP_ID) ? YES : NO);\n"
        "}",
        "NativeAdrenoMetalV2.mm enable small CS TILE6_3 macrotiling on A730",
    )
    patch_replace(
        objc_mm,
        "- (NSString *)name {\n"
        "    NMV2DeviceState *st = nm_v2_state(self);\n"
        "    return (st && st->_devInfo.chip_id == NM_ADRENO750_CHIP_ID)\n"
        "        ? @\"Qualcomm Adreno 750 (NativeMetal V2)\"\n"
        "        : @\"Qualcomm Adreno 740 (NativeMetal V2)\";\n"
        "}",
        "- (NSString *)name {\n"
        "    NMV2DeviceState *st = nm_v2_state(self);\n"
        "    if (st && st->_devInfo.chip_id == NM_ADRENO730_CHIP_ID) return @\"Qualcomm Adreno 730 (NativeMetal V2)\";\n"
        "    return (st && st->_devInfo.chip_id == NM_ADRENO750_CHIP_ID)\n"
        "        ? @\"Qualcomm Adreno 750 (NativeMetal V2)\"\n"
        "        : @\"Qualcomm Adreno 740 (NativeMetal V2)\";\n"
        "}",
        "NativeAdrenoMetalV2.mm A730 device name",
    )
    patch_replace(
        objc_mm,
        "- (NSString *)productName {\n"
        "    NMV2DeviceState *st = nm_v2_state(self);\n"
        "    return (st && st->_devInfo.chip_id == NM_ADRENO750_CHIP_ID)\n"
        "        ? @\"Qualcomm Adreno 750\"\n"
        "        : @\"Qualcomm Adreno 740\";\n"
        "}",
        "- (NSString *)productName {\n"
        "    NMV2DeviceState *st = nm_v2_state(self);\n"
        "    if (st && st->_devInfo.chip_id == NM_ADRENO730_CHIP_ID) return @\"Qualcomm Adreno 730\";\n"
        "    return (st && st->_devInfo.chip_id == NM_ADRENO750_CHIP_ID)\n"
        "        ? @\"Qualcomm Adreno 750\"\n"
        "        : @\"Qualcomm Adreno 740\";\n"
        "}",
        "NativeAdrenoMetalV2.mm A730 productName",
    )
    patch_replace(
        objc_mm,
        "- (NSString *)familyName {\n"
        "    NMV2DeviceState *st = nm_v2_state(self);\n"
        "    return (st && st->_devInfo.chip_id == NM_ADRENO750_CHIP_ID) ? @\"Adreno750\" : @\"Adreno740\";\n"
        "}",
        "- (NSString *)familyName {\n"
        "    NMV2DeviceState *st = nm_v2_state(self);\n"
        "    if (st && st->_devInfo.chip_id == NM_ADRENO730_CHIP_ID) return @\"Adreno730\";\n"
        "    return (st && st->_devInfo.chip_id == NM_ADRENO750_CHIP_ID) ? @\"Adreno750\" : @\"Adreno740\";\n"
        "}",
        "NativeAdrenoMetalV2.mm A730 familyName",
    )

    # 6. Register yudi A730 Mesa ir3 errata patch (QCTDD07824087) if running in full CI workspace
    src_patch = root / "yudi-port-lab/patches/yudi-a730-errata.patch"
    pins_path = root / "UniXNU/scripts/data/adreno-compiler-inputs.json"
    if src_patch.is_file() and pins_path.is_file():
        dst_patch = root / "UniXNU/patches/mesa/yudi-a730-errata.patch"
        shutil.copy2(src_patch, dst_patch)
        pins = json.loads(pins_path.read_text())
        if "patches/mesa/yudi-a730-errata.patch" not in pins["patches"]:
            pins["patches"].append("patches/mesa/yudi-a730-errata.patch")
        pins_path.write_text(json.dumps(pins, indent=2) + "\n")
        print("PATCHED: UniXNU/scripts/data/adreno-compiler-inputs.json (+yudi-a730-errata.patch)")

    print("ALL NativeMetal Adreno 730 patches applied cleanly.")


if __name__ == "__main__":
    main()

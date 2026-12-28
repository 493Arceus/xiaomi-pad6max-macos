#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Patch Linux drivers/phy/qualcomm/phy-qcom-qmp-pcie.c with SM8475 (Cape) Gen3x1 PCIe0 PHY tables.

SM8475 (Snapdragon 8+ Gen 1 / Cape) PCIe0 QMP PHY at 0x1c06000 uses a different QSERDES
register offset map from SM8450 (Waipio): e.g. SSC_EN_CENTER at 0x0c0, DEC_START_MODE0 at 0x088,
SYSCLK_BUF_ENABLE at 0x0f4. Writing SM8450 tables causes PCS_STATUS1 bit 6 to time out (-110),
whereas writing the hardware-verified SM8475 Gen3x1 sequence transitions PCS_STATUS1 to 0x86 (ready)
and brings up the WCN6855 PCIe0 Wi-Fi link cleanly.
"""
from __future__ import annotations

import pathlib
import sys

SM8475_PATCH_BLOCK = """
/* SM8475 (Cape / Snapdragon 8+ Gen 1) Gen3x1 PCIe0 QMP PHY init tables */
static const struct qmp_phy_init_tbl sm8475_qmp_gen3x1_pcie_serdes_tbl[] = {
\tQMP_PHY_INIT_CFG(0x0c0, 0x01),
\tQMP_PHY_INIT_CFG(0x0cc, 0x31),
\tQMP_PHY_INIT_CFG(0x0d0, 0x01),
\tQMP_PHY_INIT_CFG(0x060, 0xff),
\tQMP_PHY_INIT_CFG(0x064, 0x06),
\tQMP_PHY_INIT_CFG(0x000, 0x4c),
\tQMP_PHY_INIT_CFG(0x004, 0x06),
\tQMP_PHY_INIT_CFG(0x0e0, 0x90),
\tQMP_PHY_INIT_CFG(0x0e4, 0x82),
\tQMP_PHY_INIT_CFG(0x0f4, 0x07),
\tQMP_PHY_INIT_CFG(0x070, 0x02),
\tQMP_PHY_INIT_CFG(0x010, 0x02),
\tQMP_PHY_INIT_CFG(0x074, 0x16),
\tQMP_PHY_INIT_CFG(0x014, 0x16),
\tQMP_PHY_INIT_CFG(0x078, 0x36),
\tQMP_PHY_INIT_CFG(0x018, 0x36),
\tQMP_PHY_INIT_CFG(0x110, 0x08),
\tQMP_PHY_INIT_CFG(0x0bc, 0x0e),
\tQMP_PHY_INIT_CFG(0x120, 0x42),
\tQMP_PHY_INIT_CFG(0x080, 0x0a),
\tQMP_PHY_INIT_CFG(0x084, 0x1a),
\tQMP_PHY_INIT_CFG(0x020, 0x14),
\tQMP_PHY_INIT_CFG(0x024, 0x34),
\tQMP_PHY_INIT_CFG(0x088, 0x82),
\tQMP_PHY_INIT_CFG(0x028, 0x68),
\tQMP_PHY_INIT_CFG(0x090, 0xab),
\tQMP_PHY_INIT_CFG(0x094, 0xea),
\tQMP_PHY_INIT_CFG(0x098, 0x02),
\tQMP_PHY_INIT_CFG(0x030, 0xab),
\tQMP_PHY_INIT_CFG(0x034, 0xaa),
\tQMP_PHY_INIT_CFG(0x038, 0x02),
\tQMP_PHY_INIT_CFG(0x140, 0x14),
\tQMP_PHY_INIT_CFG(0x164, 0x34),
\tQMP_PHY_INIT_CFG(0x03c, 0x01),
\tQMP_PHY_INIT_CFG(0x01c, 0x04),
\tQMP_PHY_INIT_CFG(0x174, 0x16),
\tQMP_PHY_INIT_CFG(0x1bc, 0x0f),
\tQMP_PHY_INIT_CFG(0x170, 0xa0),
};

static const struct qmp_phy_init_tbl sm8475_qmp_gen3x1_pcie_tx_tbl[] = {
\tQMP_PHY_INIT_CFG(0x084, 0x15),
\tQMP_PHY_INIT_CFG(0x090, 0x3f),
\tQMP_PHY_INIT_CFG(0x0e4, 0x02),
\tQMP_PHY_INIT_CFG(0x040, 0x06),
\tQMP_PHY_INIT_CFG(0x03c, 0x18),
};

static const struct qmp_phy_init_tbl sm8475_qmp_gen3x1_pcie_rx_tbl[] = {
\tQMP_PHY_INIT_CFG(0x1a4, 0x38),
\tQMP_PHY_INIT_CFG(0x0dc, 0x11),
\tQMP_PHY_INIT_CFG(0x160, 0xbf),
\tQMP_PHY_INIT_CFG(0x164, 0xbf),
\tQMP_PHY_INIT_CFG(0x168, 0xb7),
\tQMP_PHY_INIT_CFG(0x16c, 0xea),
\tQMP_PHY_INIT_CFG(0x15c, 0x3f),
\tQMP_PHY_INIT_CFG(0x174, 0x5c),
\tQMP_PHY_INIT_CFG(0x178, 0x9c),
\tQMP_PHY_INIT_CFG(0x17c, 0x1a),
\tQMP_PHY_INIT_CFG(0x180, 0x89),
\tQMP_PHY_INIT_CFG(0x170, 0xdc),
\tQMP_PHY_INIT_CFG(0x188, 0x94),
\tQMP_PHY_INIT_CFG(0x18c, 0x5b),
\tQMP_PHY_INIT_CFG(0x190, 0x1a),
\tQMP_PHY_INIT_CFG(0x194, 0x89),
\tQMP_PHY_INIT_CFG(0x0cc, 0xf0),
\tQMP_PHY_INIT_CFG(0x008, 0x09),
\tQMP_PHY_INIT_CFG(0x014, 0x05),
\tQMP_PHY_INIT_CFG(0x04c, 0x08),
\tQMP_PHY_INIT_CFG(0x050, 0x08),
\tQMP_PHY_INIT_CFG(0x0d8, 0x0f),
\tQMP_PHY_INIT_CFG(0x118, 0x1c),
\tQMP_PHY_INIT_CFG(0x0f8, 0x07),
\tQMP_PHY_INIT_CFG(0x1f8, 0x08),
\tQMP_PHY_INIT_CFG(0x424, 0x01),
\tQMP_PHY_INIT_CFG(0x428, 0x01),
};

static const struct qmp_phy_init_tbl sm8475_qmp_gen3x1_pcie_pcs_tbl[] = {
\tQMP_PHY_INIT_CFG(0x0dc, 0x05),
\tQMP_PHY_INIT_CFG(0x188, 0x77),
\tQMP_PHY_INIT_CFG(0x198, 0x0b),
\tQMP_PHY_INIT_CFG(0x1e0, 0x0f),
\tQMP_PHY_INIT_CFG(0x1d0, 0x8c),
};

static const struct qmp_phy_init_tbl sm8475_qmp_gen3x1_pcie_pcs_misc_tbl[] = {
\tQMP_PHY_INIT_CFG(0x00c, 0x1d),
\tQMP_PHY_INIT_CFG(0x014, 0x07),
\tQMP_PHY_INIT_CFG(0x020, 0xc1),
\tQMP_PHY_INIT_CFG(0x094, 0x00),
};

static const struct qmp_phy_cfg sm8475_qmp_gen3x1_pciephy_cfg = {
\t.lanes\t\t\t= 1,
\t.offsets\t\t= &qmp_pcie_offsets_v5,
\t.tbls = {
\t\t.serdes\t\t= sm8475_qmp_gen3x1_pcie_serdes_tbl,
\t\t.serdes_num\t= ARRAY_SIZE(sm8475_qmp_gen3x1_pcie_serdes_tbl),
\t\t.tx\t\t= sm8475_qmp_gen3x1_pcie_tx_tbl,
\t\t.tx_num\t\t= ARRAY_SIZE(sm8475_qmp_gen3x1_pcie_tx_tbl),
\t\t.rx\t\t= sm8475_qmp_gen3x1_pcie_rx_tbl,
\t\t.rx_num\t\t= ARRAY_SIZE(sm8475_qmp_gen3x1_pcie_rx_tbl),
\t\t.pcs\t\t= sm8475_qmp_gen3x1_pcie_pcs_tbl,
\t\t.pcs_num\t= ARRAY_SIZE(sm8475_qmp_gen3x1_pcie_pcs_tbl),
\t\t.pcs_misc\t= sm8475_qmp_gen3x1_pcie_pcs_misc_tbl,
\t\t.pcs_misc_num\t= ARRAY_SIZE(sm8475_qmp_gen3x1_pcie_pcs_misc_tbl),
\t},
\t.reset_list\t\t= sdm845_pciephy_reset_l,
\t.num_resets\t\t= ARRAY_SIZE(sdm845_pciephy_reset_l),
\t.vreg_list\t\t= qmp_phy_vreg_l,
\t.num_vregs\t\t= ARRAY_SIZE(qmp_phy_vreg_l),
\t.regs\t\t\t= pciephy_v5_regs_layout,
\t.pwrdn_ctrl\t\t= SW_PWRDN | REFCLK_DRV_DSBL,
\t.phy_status\t\t= PHYSTATUS,
};
"""


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_sm8475_pcie_phy.py <path/to/phy-qcom-qmp-pcie.c>")
    path = pathlib.Path(sys.argv[1])
    src = path.read_text(encoding="utf-8")
    if "sm8475_qmp_gen3x1_pciephy_cfg" in src:
        print(f"Already patched: {path}")
        return 0

    anchor_cfg = "static const struct qmp_phy_cfg sm8450_qmp_gen3x1_pciephy_cfg = {"
    assert anchor_cfg in src, f"Missing anchor {anchor_cfg!r} in {path}"
    src = src.replace(anchor_cfg, SM8475_PATCH_BLOCK + "\n" + anchor_cfg, 1)

    anchor_match = '\t\t.compatible = "qcom,sm8450-qmp-gen3x1-pcie-phy",'
    assert anchor_match in src, f"Missing match anchor {anchor_match!r} in {path}"
    match_insert = (
        '\t\t.compatible = "qcom,sm8475-qmp-gen3x1-pcie-phy",\n'
        '\t\t.data = &sm8475_qmp_gen3x1_pciephy_cfg,\n'
        '\t}, {\n'
    )
    src = src.replace(anchor_match, match_insert + anchor_match, 1)

    path.write_text(src, encoding="utf-8")
    print(f"Patched SM8475 Gen3x1 PCIe0 PHY config cleanly into {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

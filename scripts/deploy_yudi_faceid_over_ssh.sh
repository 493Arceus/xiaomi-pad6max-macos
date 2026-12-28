#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-2-Clause-Patent
# Host-side helper: copies the verified RecognizeMe-yudi Face ID bundle + tuning script
# to Xiaomi Pad 6 Max 14 over SSH and prepares one-command installation on the tablet.
#
# Usage:
#   bash scripts/deploy_yudi_faceid_over_ssh.sh [yudi@192.168.2.162] [--tune-only]
set -euo pipefail

TARGET="${1:-yudi@192.168.2.162}"
TUNE_ONLY="${2:-}"
SSH_KEY="${YUDI_SSH_KEY:-$HOME/.ssh/yudi_ed25519}"
REPO_DIR="/Users/apple/.gemini/antigravity/scratch/yudi-port-lab"
BUNDLE_DIR="/Users/apple/.gemini/antigravity/scratch/yudi-oneclick-release/yudi-faceid-arm64"
TARBALL="$BUNDLE_DIR/yudi-faceid-arm64.tar.gz"
SHASUMS="$BUNDLE_DIR/SHA256SUMS"

FILES=("$REPO_DIR/scripts/install_yudi_faceid_and_tune.sh" "$REPO_DIR/tools/tuning/yudi-prewarm.sh")
if [ "$TUNE_ONLY" != "--tune-only" ]; then
  FILES+=("$TARBALL" "$SHASUMS")
fi
for extra in "$BUNDLE_DIR/yudi-powerbtn" "$BUNDLE_DIR/YudiStats"; do
  [ -x "$extra" ] && FILES+=("$extra")
done

for f in "${FILES[@]}"; do
  if [ ! -f "$f" ]; then
    echo "ABORT: missing required file: $f" >&2
    exit 1
  fi
done

echo "=== [1/3] Checking SSH connectivity to $TARGET ==="
ssh -i "$SSH_KEY" -o BatchMode=yes -o ConnectTimeout=5 "$TARGET" "echo SSH_OK; hostname; uptime"

echo "=== [2/3] Staging Face ID & Stage 152 optimization bundle to ~/yudi-faceid-install/ ==="
ssh -i "$SSH_KEY" -o BatchMode=yes "$TARGET" "mkdir -p ~/yudi-faceid-install"
scp -i "$SSH_KEY" "${FILES[@]}" "$TARGET:~/yudi-faceid-install/"
ssh -i "$SSH_KEY" -o BatchMode=yes "$TARGET" "chmod +x ~/yudi-faceid-install/install_yudi_faceid_and_tune.sh ~/yudi-faceid-install/yudi-prewarm.sh ~/yudi-faceid-install/yudi-powerbtn ~/yudi-faceid-install/YudiStats 2>/dev/null || true"

echo "=== [3/3] Ready! ==="
if [ "$TUNE_ONLY" = "--tune-only" ]; then
  echo "Run this single command on the tablet to apply Stage 152 optimizations (zero re-download):"
  echo "  sudo bash ~/yudi-faceid-install/install_yudi_faceid_and_tune.sh --tune-only"
else
  echo "Run this single command on the tablet (or in an interactive SSH terminal) to install Face ID + optimize:"
  echo "  sudo bash ~/yudi-faceid-install/install_yudi_faceid_and_tune.sh"
fi

#!/usr/bin/env bash
set -euo pipefail

BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
SYSTEMD_DIR="$CFG_DIR/systemd/user"

systemctl --user disable --now live-transcribe.service voxtype-proxy.service >/dev/null 2>&1 || true
rm -f "$SYSTEMD_DIR/live-transcribe.service" "$SYSTEMD_DIR/voxtype-proxy.service"
systemctl --user daemon-reload

for name in voxtype-proxy live-transcribe dictation-ctl voxtype-keys voxtype-retry voxflow-ui; do
  rm -f "$BIN_DIR/$name"
done
rm -rf "$DATA_DIR/voxflow" "$DATA_DIR/applications/voxflow.desktop"
echo "VoxFlow binaries and services removed. User configs in $CFG_DIR/voxtype were preserved."

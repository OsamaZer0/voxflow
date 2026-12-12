#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
CFG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}"
VOXFLOW_SHARE="$DATA_DIR/voxflow"
SYSTEMD_DIR="$CFG_DIR/systemd/user"
APPS_DIR="$DATA_DIR/applications"

echo "Installing VoxFlow from $REPO_DIR..."

for cmd in python3 ffmpeg voxtype wl-copy wl-paste wtype parec; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "WARNING: '$cmd' not found on PATH. Some features require it."
  fi
done

mkdir -p "$BIN_DIR" "$VOXFLOW_SHARE" "$SYSTEMD_DIR" "$APPS_DIR" "$CFG_DIR/voxtype" "$DATA_DIR/voxtype/recordings"

# 1. Install voxflow Python package
rm -rf "$VOXFLOW_SHARE/voxflow"
cp -r "$REPO_DIR/voxflow" "$VOXFLOW_SHARE/voxflow"

# 2. Install executable CLI / daemon wrappers
for f in "$REPO_DIR/bin/"*; do
  name="$(basename "$f")"
  install -m 0755 "$f" "$BIN_DIR/$name"
done

# 3. Install Quickshell single-capsule OSD if voxtype quickshell is available
if command -v voxtype >/dev/null 2>&1; then
  if [ ! -d "$DATA_DIR/voxtype/quickshell" ]; then
    voxtype setup quickshell --skip-bridge >/dev/null 2>&1 || true
  fi
  if [ -d "$DATA_DIR/voxtype/quickshell" ]; then
    cp "$REPO_DIR/quickshell/OsdSurface.qml" "$DATA_DIR/voxtype/quickshell/OsdSurface.qml"
  fi
fi

# 4. Seed default user config files only if missing (preserve existing user data/keys)
[ -f "$CFG_DIR/voxtype/settings.json" ] || cp "$REPO_DIR/config/settings.example.json" "$CFG_DIR/voxtype/settings.json"
[ -f "$CFG_DIR/voxtype/snippets.json" ] || cp "$REPO_DIR/config/snippets.example.json" "$CFG_DIR/voxtype/snippets.json"
[ -f "$CFG_DIR/voxtype/dictionary.txt" ] || cp "$REPO_DIR/config/dictionary.example.txt" "$CFG_DIR/voxtype/dictionary.txt"

# 5. Install desktop entry with resolved Exec path
sed "s|^Exec=voxflow-ui|Exec=$BIN_DIR/voxflow-ui|" "$REPO_DIR/config/voxflow.desktop" > "$APPS_DIR/voxflow.desktop"
update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true

# 6. Install & start systemd user services
cp "$REPO_DIR/systemd/voxtype-proxy.service" "$SYSTEMD_DIR/voxtype-proxy.service"
cp "$REPO_DIR/systemd/live-transcribe.service" "$SYSTEMD_DIR/live-transcribe.service"
systemctl --user daemon-reload
systemctl --user enable voxtype-proxy.service live-transcribe.service
systemctl --user restart voxtype-proxy.service live-transcribe.service
systemctl --user restart voxtype.service >/dev/null 2>&1 || true

echo ""
echo "VoxFlow installed successfully!"
echo "  - Configure keys: $BIN_DIR/voxtype-keys set-gemini <KEY>"
echo "  - Launch Hub GUI: $BIN_DIR/voxflow-ui"
echo "  - Keybindings snippet: $REPO_DIR/hyprland/bindings.example.lua"

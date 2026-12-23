#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="$ROOT_DIR/dist/FolderCleanup.app"
ICNS_PATH="$APP_DIR/Contents/Resources/AppIcon.icns"
DMG_PATH="$ROOT_DIR/dist/FolderCleanup-arm64.dmg"

if [[ ! -d "$APP_DIR" ]]; then
  echo "Error: $APP_DIR not found. Run ./scripts/build_mac_app.sh first." >&2
  exit 1
fi

STAGE_DIR="/tmp/fc_dmg_$$"
trap 'rm -rf "$STAGE_DIR"' EXIT
DMG_STAGE="$STAGE_DIR/dmg_root"
mkdir -p "$DMG_STAGE"

cp -R "$APP_DIR" "$DMG_STAGE/FolderCleanup.app"
ln -s /Applications "$DMG_STAGE/Applications"
if [[ -f "$ICNS_PATH" ]]; then
  cp "$ICNS_PATH" "$DMG_STAGE/.VolumeIcon.icns"
  SetFile -a C "$DMG_STAGE" || true
fi

rm -f "$DMG_PATH"
hdiutil create -volname "Folder Cleanup" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_PATH" >/dev/null

if [[ -f "$ICNS_PATH" ]]; then
  mkdir -p /tmp/swift-module-cache /tmp/clang-module-cache
  CLANG_MODULE_CACHE_PATH=/tmp/clang-module-cache swift \
    -module-cache-path /tmp/swift-module-cache \
    "$ROOT_DIR/scripts/generate_icon.swift" --apply-icon "$DMG_PATH" "$ICNS_PATH"
fi

echo "Installer DMG: $DMG_PATH"

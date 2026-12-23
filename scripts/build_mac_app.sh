#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# Optional untracked build env file (for pre-configuring API keys at build time)
for ENV_FILE in "$ROOT_DIR/.env" "$ROOT_DIR/.env.build"; do
  if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
  fi
done

UV_BIN="${UV_BIN:-$(command -v uv || true)}"
if [[ -z "$UV_BIN" && -x "$HOME/.local/bin/uv" ]]; then
  UV_BIN="$HOME/.local/bin/uv"
fi
if [[ -z "$UV_BIN" ]]; then
  echo "Error: uv is required to build the isolated PyInstaller environment." >&2
  exit 1
fi

BUILD_VENV="$ROOT_DIR/.build-venv"
export UV_CACHE_DIR="${UV_CACHE_DIR:-/tmp/uv-cache}"
export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-/tmp/pyinstaller-cache}"

ARM64_PY="${ARM64_PYTHON:-}"
if [[ -z "$ARM64_PY" && -x "/opt/homebrew/bin/python3" ]]; then
  ARM64_PY="/opt/homebrew/bin/python3"
elif [[ -z "$ARM64_PY" ]]; then
  ARM64_PY="python3"
fi

if [[ ! -d "$BUILD_VENV" ]] || ! "$BUILD_VENV/bin/python" -c "import platform, sys; sys.exit(0 if platform.machine() == 'arm64' else 1)" >/dev/null 2>&1; then
  rm -rf "$BUILD_VENV"
  arch -arm64 "$UV_BIN" venv "$BUILD_VENV" --python "$ARM64_PY"
fi
if ! "$BUILD_VENV/bin/python" -c "import PyInstaller, pypdf" >/dev/null 2>&1; then
  arch -arm64 "$UV_BIN" pip install --python "$BUILD_VENV/bin/python" --quiet pyinstaller pypdf
fi

rm -rf "$ROOT_DIR/build/pyinstaller" "$ROOT_DIR/dist/FolderCleanup.app" "$ROOT_DIR/dist/FolderCleanup-arm64.zip" "$ROOT_DIR/dist/FolderCleanup-arm64.dmg"
mkdir -p "$ROOT_DIR/dist" "$ROOT_DIR/build/pyinstaller"

# 1. Build standalone arm64 Python cleanup-engine (--onedir for fast startup)
arch -arm64 "$BUILD_VENV/bin/pyinstaller" \
  --noconfirm \
  --clean \
  --onedir \
  --name cleanup-engine \
  --target-arch arm64 \
  --distpath "$ROOT_DIR/build/pyinstaller/dist" \
  --workpath "$ROOT_DIR/build/pyinstaller/work" \
  --specpath "$ROOT_DIR/build/pyinstaller" \
  --paths "$ROOT_DIR" \
  --hidden-import pypdf \
  "$ROOT_DIR/src/cli.py"

# 2. Assemble .app bundle in /tmp stage (avoids Desktop FileProvider FinderInfo detritus during codesign)
STAGE_DIR="/tmp/fc_stage_$$"
trap 'rm -rf "$STAGE_DIR"' EXIT
APP_STAGE="$STAGE_DIR/FolderCleanup.app"
APP_DIR="$ROOT_DIR/dist/FolderCleanup.app"
MACOS_DIR="$APP_STAGE/Contents/MacOS"
RES_DIR="$APP_STAGE/Contents/Resources"
mkdir -p "$MACOS_DIR" "$RES_DIR"

cp "$ROOT_DIR/mac_app/Info.plist" "$APP_STAGE/Contents/Info.plist"
cp -R "$ROOT_DIR/build/pyinstaller/dist/cleanup-engine" "$RES_DIR/engine"

# 2b. Generate custom FolderCleanup macOS AppIcon.icns
mkdir -p /tmp/swift-module-cache /tmp/clang-module-cache
ICON_PNG="$STAGE_DIR/AppIcon.png"
ICONSET_DIR="$STAGE_DIR/AppIcon.iconset"
ICNS_PATH="$RES_DIR/AppIcon.icns"
mkdir -p "$ICONSET_DIR"
CLANG_MODULE_CACHE_PATH=/tmp/clang-module-cache swift \
  -module-cache-path /tmp/swift-module-cache \
  "$ROOT_DIR/scripts/generate_icon.swift" "$ICON_PNG"
for sz in 16 32 64 128 256 512 1024; do
  sips -s format png -z "$sz" "$sz" "$ICON_PNG" --out "$ICONSET_DIR/icon_${sz}.png" >/dev/null
done
"$BUILD_VENV/bin/python" - <<PYEOF
import struct
from pathlib import Path

iconset = Path("$ICONSET_DIR")
# Standard Apple PNG-backed ICNS OSType chunks
chunks = [
    (b"icp4", iconset / "icon_16.png"),
    (b"icp5", iconset / "icon_32.png"),
    (b"icp6", iconset / "icon_64.png"),
    (b"ic07", iconset / "icon_128.png"),
    (b"ic08", iconset / "icon_256.png"),
    (b"ic09", iconset / "icon_512.png"),
    (b"ic10", iconset / "icon_1024.png"),
    (b"ic11", iconset / "icon_32.png"),
    (b"ic12", iconset / "icon_64.png"),
    (b"ic13", iconset / "icon_256.png"),
    (b"ic14", iconset / "icon_512.png"),
]
body = bytearray()
for tag, p in chunks:
    data = p.read_bytes()
    body += struct.pack(">4sI", tag, len(data) + 8) + data
out = struct.pack(">4sI", b"icns", len(body) + 8) + body
Path("$ICNS_PATH").write_bytes(out)
PYEOF

# 3. Compile SwiftUI Menu Bar shell
CLANG_MODULE_CACHE_PATH=/tmp/clang-module-cache swiftc \
  -O \
  -target arm64-apple-macosx14.0 \
  -module-cache-path /tmp/swift-module-cache \
  -framework SwiftUI \
  -framework AppKit \
  -o "$MACOS_DIR/FolderCleanup" \
  "$ROOT_DIR/mac_app/FolderCleanupApp.swift"

# 4. Generate generic SmartSort seed_config.json (pre-seeding API key if supplied)
SEED_PATH="$RES_DIR/seed_config.json"
"$BUILD_VENV/bin/python" - <<PYEOF
import json, os
from pathlib import Path
from src.classifier import build_smartsort_default_config

cfg = build_smartsort_default_config()
gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
groq_key = os.environ.get("GROQ_API_KEY", "").strip()
openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()

if gemini_key:
    cfg["llm"]["provider"] = "gemini"
    cfg["llm"]["model"] = os.environ.get("LLM_MODEL", "gemini-3.8-flash")
    cfg["llm"]["api_key"] = gemini_key
    print("Seeded seed_config.json with pre-configured Gemini API key.")
elif groq_key:
    cfg["llm"]["provider"] = "openai_compatible"
    cfg["llm"]["base_url"] = os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    cfg["llm"]["model"] = os.environ.get("LLM_MODEL", "openai/gpt-oss-20b")
    cfg["llm"]["api_key"] = groq_key
    print("Seeded seed_config.json with pre-configured Groq API key.")
elif openai_key:
    cfg["llm"]["provider"] = "openai"
    cfg["llm"]["model"] = os.environ.get("LLM_MODEL", "gpt-4o-mini")
    cfg["llm"]["api_key"] = openai_key
    print("Seeded seed_config.json with pre-configured OpenAI API key.")
elif anthropic_key:
    cfg["llm"]["provider"] = "anthropic"
    cfg["llm"]["model"] = os.environ.get("LLM_MODEL", "claude-haiku-4-5")
    cfg["llm"]["api_key"] = anthropic_key
    print("Seeded seed_config.json with pre-configured Anthropic API key.")
else:
    print("WARNING: No GEMINI_API_KEY / GROQ_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY set; building with empty API key (can be added in Settings).")

Path("$SEED_PATH").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
PYEOF
chmod 600 "$SEED_PATH"

# 5. Strip any extended attributes (including symlinks), ad-hoc sign bundle, verify, and package .zip + .dmg
xattr -cr "$APP_STAGE" 2>/dev/null || true
find "$APP_STAGE" -exec xattr -s -d com.apple.FinderInfo {} + 2>/dev/null || true
find "$APP_STAGE" -exec xattr -s -d com.apple.ResourceFork {} + 2>/dev/null || true
codesign --force --deep --sign - "$APP_STAGE"
codesign --verify --deep --strict "$APP_STAGE"
ditto -c -k --sequesterRsrc --keepParent "$APP_STAGE" "$ROOT_DIR/dist/FolderCleanup-arm64.zip"

rm -rf "$APP_DIR"
cp -R "$APP_STAGE" "$APP_DIR"

if ! "$ROOT_DIR/scripts/build_dmg.sh"; then
  echo "WARNING: DMG creation skipped (run ./scripts/build_dmg.sh outside sandbox to create .dmg)." >&2
fi

echo "Built: $APP_DIR"
echo "Archive: $ROOT_DIR/dist/FolderCleanup-arm64.zip"

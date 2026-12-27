#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODE="dmg"
STANDALONE=0

usage() {
  cat <<'EOF'
Usage: ./build-mac-app.sh [--standalone] [--dir]

Options:
  (default)            Build frontend + macOS arm64 .app & .dmg ringan
  --dir                Build frontend + unpacked macOS arm64 .app saja
  --standalone         Stage runtime mandiri (FFmpeg + Python 3.12) ke desktop/vendor/
                       lalu kemas KlipDesk.app + .dmg tanpa prasyarat sistem
  --standalone --dir   Stage runtime mandiri lalu kemas unpacked KlipDesk.app saja
  -h, --help           Tampilkan bantuan ini
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      MODE="dir"
      shift
      ;;
    --standalone)
      STANDALONE=1
      shift
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Argumen tidak dikenal: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

TOTAL_STEPS=3
STEP=1
if [[ "$STANDALONE" -eq 1 ]]; then
  TOTAL_STEPS=4
  echo "==> [${STEP}/${TOTAL_STEPS}] Menyiapkan runtime mandiri macOS (FFmpeg + Python 3.12)..."
  bash "$ROOT_DIR/desktop/scripts/stage-standalone.sh"
  STEP=$((STEP + 1))
elif [[ -d "$ROOT_DIR/desktop/vendor" ]]; then
  echo "INFO: desktop/vendor terdeteksi; electron-builder akan ikut membundelnya. Hapus desktop/vendor jika ingin build ringan tanpa runtime terbundel."
fi

echo "==> [${STEP}/${TOTAL_STEPS}] Membangun frontend produksi (pnpm build)..."
(cd "$ROOT_DIR/frontend" && pnpm build)
STEP=$((STEP + 1))

echo "==> [${STEP}/${TOTAL_STEPS}] Memastikan dependensi Electron & electron-builder siap..."
if [[ ! -d "$ROOT_DIR/desktop/node_modules/electron-builder" ]]; then
  (cd "$ROOT_DIR/desktop" && pnpm install)
fi

# Pastikan binary Electron macOS ter-extract utuh (guard untuk Node v26 + extract-zip)
ELECTRON_DIR="$ROOT_DIR/desktop/node_modules/electron"
if [[ -d "$ELECTRON_DIR" && ! -f "$ELECTRON_DIR/path.txt" ]]; then
  CACHED_ZIP="$(ls "$HOME"/Library/Caches/electron/*/electron-*-darwin-*.zip 2>/dev/null | head -n 1 || true)"
  if [[ -n "$CACHED_ZIP" ]]; then
    echo "Memperbaiki ekstraksi Electron.app macOS..."
    rm -rf "$ELECTRON_DIR/dist" && mkdir -p "$ELECTRON_DIR/dist"
    unzip -q "$CACHED_ZIP" -d "$ELECTRON_DIR/dist"
    printf "Electron.app/Contents/MacOS/Electron" > "$ELECTRON_DIR/path.txt"
  fi
fi
STEP=$((STEP + 1))

if [[ "$MODE" == "dir" ]]; then
  echo "==> [${STEP}/${TOTAL_STEPS}] Mengemas macOS arm64 .app (mode --dir)..."
  (cd "$ROOT_DIR/desktop" && pnpm run pack:mac)
else
  echo "==> [${STEP}/${TOTAL_STEPS}] Mengemas macOS arm64 .app dan .dmg..."
  (cd "$ROOT_DIR/desktop" && pnpm run dist:mac)
fi

APP_PATH="$ROOT_DIR/desktop/dist/mac-arm64/KlipDesk.app"
DMG_PATH="$(ls "$ROOT_DIR"/desktop/dist/*.dmg 2>/dev/null | head -n 1 || true)"

echo ""
echo "Build macOS KlipDesk selesai!"
if [[ -d "$APP_PATH" ]]; then
  APP_SIZE="$(du -sh "$APP_PATH" | awk '{print $1}')"
  echo "  .app : $APP_PATH ($APP_SIZE)"
  if [[ "$STANDALONE" -eq 1 ]]; then
    VENDOR_RES="$APP_PATH/Contents/Resources/vendor"
    if [[ -x "$VENDOR_RES/bin/ffmpeg" && -x "$VENDOR_RES/python-runtime/bin/python3" ]]; then
      echo "  standalone runtime : OK (FFmpeg + Python terbundel di Resources/vendor)"
    else
      echo "  WARNING: Runtime standalone tidak lengkap di $VENDOR_RES" >&2
    fi
  fi
else
  echo "  .app : tidak ditemukan di $APP_PATH"
fi

if [[ -n "$DMG_PATH" && -f "$DMG_PATH" ]]; then
  DMG_SIZE="$(du -sh "$DMG_PATH" | awk '{print $1}')"
  echo "  .dmg : $DMG_PATH ($DMG_SIZE)"
elif [[ "$MODE" == "dmg" ]]; then
  echo "  .dmg : tidak ditemukan di $ROOT_DIR/desktop/dist/"
fi

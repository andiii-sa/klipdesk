#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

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

if [[ "${1:-}" == "--dev" ]]; then
  echo "Menjalankan KlipDesk macOS Desktop (Dev HMR mode)..."
  (cd "$ROOT_DIR/frontend" && pnpm dev --host 127.0.0.1 --port 5173) &
  VITE_PID=$!
  cleanup() {
    kill "$VITE_PID" 2>/dev/null || true
  }
  trap cleanup EXIT INT TERM

  # Tunggu Vite siap
  for _ in $(seq 1 40); do
    if curl -sf http://127.0.0.1:5173 >/dev/null 2>&1; then
      break
    fi
    sleep 0.25
  done

  cd "$ROOT_DIR/desktop"
  KLIPDESK_DEV_URL="http://127.0.0.1:5173" pnpm start
else
  echo "Membangun UI terbaru dan membuka aplikasi desktop macOS KlipDesk..."
  (cd "$ROOT_DIR/frontend" && pnpm build)
  cd "$ROOT_DIR/desktop"
  pnpm start
fi

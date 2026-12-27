#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "Menjalankan KlipDesk Backend (http://127.0.0.1:8000)..."
(cd "$ROOT_DIR/backend" && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload) &
BACK_PID=$!

echo "Menjalankan KlipDesk Frontend (http://localhost:5173)..."
(cd "$ROOT_DIR/frontend" && pnpm dev) &
FRONT_PID=$!

cleanup() {
  echo ""
  echo "Menghentikan KlipDesk..."
  kill "$BACK_PID" "$FRONT_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

wait

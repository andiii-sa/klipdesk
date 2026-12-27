#!/usr/bin/env bash
set -euo pipefail

# KlipDesk 1-Click macOS Demo Video Recorder for TikTok Direct Post Audit
# Records with native macOS screencapture and compresses to < 25 MB H.264 MP4.

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

OUT_MP4="${1:-$HOME/Desktop/klipdesk-tiktok-demo.mp4}"
TMP_DIR="$(mktemp -d /tmp/klipdesk-tiktok-demo.XXXXXX)"
RAW_MOV="$TMP_DIR/klipdesk-tiktok-raw.mov"

cleanup() {
  if [[ -d "$TMP_DIR" ]]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: Skrip ini khusus untuk macOS (membutuhkan screencapture)." >&2
  exit 1
fi

if ! command -v screencapture >/dev/null 2>&1; then
  echo "Error: screencapture tidak ditemukan." >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  echo "Error: ffmpeg dan ffprobe dibutuhkan untuk kompresi MP4." >&2
  echo "Install via Homebrew: brew install ffmpeg" >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT_MP4")"

cat <<EOF
========================================================================
  KlipDesk - Perekam Video Demo Audit TikTok Direct Post (macOS 1-Klik)
========================================================================

Panduan Skenario Klik 45 Detik (agar lulus TikTok Direct Post Audit):

  1. Buka jendela KlipDesk (pastikan terlihat penuh di layar).
  2. Buka Settings -> OAuth 1-Klik -> TikTok
     (perlihatkan akun Sandbox terhubung / alur Hubungkan 1-Klik + scope user.info.basic).
  3. Buka Kalender -> Tambah Jadwal TikTok:
     - Perlihatkan nama akun kreator TikTok
     - Pilih Privasi Video TikTok
     - Centang Izinkan Komentar / Duet / Stitch sesuai kebutuhan
     - Centang Konfirmasi Musik TikTok (TikTok Music Usage Confirmation)
     - Klik Tambahkan ke Kalender (Simpan Jadwal)
  4. Klik Publish Sekarang -> tunggu status sukses -> klik Cek Status TikTok
     (perlihatkan badge SEND_TO_USER_INBOX / PUBLISH_COMPLETE).
  5. Tekan Ctrl + C di terminal ini untuk berhenti merekam!

Output final: $OUT_MP4 (target < 25 MB, H.264 30fps)
========================================================================
EOF

read -r -p "Tekan [Enter] untuk mulai merekam layar sekarang (atau Ctrl + C untuk batal)... "

echo ""
printf "Mulai merekam dalam "
for n in 3 2 1; do
  printf "%s... " "$n"
  sleep 1
done
echo ""
echo "[REC] Sedang merekam layar macOS! Jalankan skenario di KlipDesk, lalu tekan Ctrl + C di terminal ini untuk berhenti."

# Non-empty INT trap ensures bash does not exit on Ctrl+C while allowing
# foreground screencapture -v to receive SIGINT and finalize the .mov cleanly.
STOPPED_BY_USER=0
on_record_sigint() {
  STOPPED_BY_USER=1
}
trap on_record_sigint INT

set +e
screencapture -v -T 0 "$RAW_MOV"
REC_EXIT=$?
set -e

trap - INT

if (( STOPPED_BY_USER == 1 )); then
  echo ""
  echo "Rekaman layar dihentikan. Menyiapkan kompresi MP4..."
elif (( REC_EXIT != 0 )); then
  echo ""
  echo "Peringatan: screencapture keluar dengan kode $REC_EXIT." >&2
fi

if [[ ! -s "$RAW_MOV" ]]; then
  echo ""
  echo "Error: File rekaman sementara kosong atau gagal direkam." >&2
  echo "Pastikan Terminal/IDE memiliki izin Screen Recording di:" >&2
  echo "  System Settings -> Privacy & Security -> Screen & System Audio Recording" >&2
  exit 1
fi

echo "Mengompres video ke H.264 MP4 (max 1920x1080 proporsional, 30fps, faststart)..."

SCALE_FILTER="scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2"

ffmpeg -y -hide_banner -loglevel error \
  -i "$RAW_MOV" \
  -vf "$SCALE_FILTER" \
  -r 30 \
  -c:v libx264 \
  -preset medium \
  -crf 24 \
  -maxrate 3500k \
  -bufsize 7000k \
  -pix_fmt yuv420p \
  -c:a aac -b:a 128k \
  -movflags +faststart \
  "$OUT_MP4"

# Pastikan ukuran file pasti < 25 MB (batas TikTok adalah 50 MB)
SIZE_BYTES="$(stat -f%z "$OUT_MP4")"
MAX_TARGET_BYTES=$((25 * 1024 * 1024))

if (( SIZE_BYTES > MAX_TARGET_BYTES )); then
  echo "Ukuran awal > 25 MB, melakukan kompresi ulang agar lebih ringkas (< 25 MB)..."
  ffmpeg -y -hide_banner -loglevel error \
    -i "$RAW_MOV" \
    -vf "scale='min(1280,iw)':'min(720,ih)':force_original_aspect_ratio=decrease,scale=trunc(iw/2)*2:trunc(ih/2)*2" \
    -r 30 \
    -c:v libx264 \
    -preset slow \
    -crf 28 \
    -maxrate 1800k \
    -bufsize 3600k \
    -pix_fmt yuv420p \
    -c:a aac -b:a 96k \
    -movflags +faststart \
    "$OUT_MP4"
  SIZE_BYTES="$(stat -f%z "$OUT_MP4")"
fi

DURATION_SEC="$(ffprobe -v error -show_entries format=duration -of default=noprint_wrappers=1:nokey=1 "$OUT_MP4" 2>/dev/null || echo "0")"
RESOLUTION="$(ffprobe -v error -select_streams v:0 -show_entries stream=width,height -of csv=s=x:p=0 "$OUT_MP4" 2>/dev/null || echo "unknown")"
SIZE_MB="$(awk -v b="$SIZE_BYTES" 'BEGIN { printf "%.2f", b / 1048576 }')"
DURATION_FMT="$(awk -v d="${DURATION_SEC:-0}" 'BEGIN { printf "%.1f", d }')"

rm -rf "$TMP_DIR"

echo ""
echo "========================================================================"
echo "  Rekaman Demo TikTok Selesai!"
echo "========================================================================"
echo "  File     : $OUT_MP4"
echo "  Resolusi : $RESOLUTION @ 30fps (H.264 yuv420p)"
echo "  Durasi   : ${DURATION_FMT} detik"
echo "  Ukuran   : ${SIZE_MB} MB (batas TikTok: 50 MB)"
echo "========================================================================"

open -R "$OUT_MP4" || true

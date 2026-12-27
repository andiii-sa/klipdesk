# KlipDesk (macOS Desktop)

Aplikasi desktop macOS lokal untuk mengubah video panjang (YouTube atau file lokal) menjadi klip pendek siap tayang (**9:16**, **4:5**, **1:1**, **16:9**) untuk TikTok, Instagram Reels, dan YouTube Shorts.

## Fitur Utama

- **AI Clipping & Pencarian Momen**: Analisis konteks 2 tahap (*Map-Reduce* untuk podcast 2-3 jam), skor viral, **Cari Momen AI by Prompt**, 3 variasi Hook + **A/B Hook Fast-Render**, **Cold-Open Teaser**, **Clip Stitcher**, serta **Repurpose Kit** (YouTube Chapters, Thread X, Carousel LinkedIn, Show Notes & Newsletter).
- **Multi-Speaker Tracking Halus**: Voiceprint Diarization 128-dim offline + Lip-Aperture Optical Flow tracking (`single`, `split-2`, `wide-2`, `split-3`, `grid-4`) dengan override shot kamera langsung di monitor & **Mini Multitrack Timeline + Undo/Redo (`Cmd+Z`)**.
- **Editing Cepat & Audio Broadcast**: **Text-Based Cut** (coret kata di transkrip -> potong video & audio), auto hapus *filler words* ID/EN, auto jump-cut jeda diam, **AI Voice Denoise & De-Reverb**, mastering `-14 LUFS`, SFX transisi, dan BGM auto-ducking.
- **Subtitle, Dubbing & Brand Kit**: Caption kinetik berwarna per pembicara, **Animated Emoji**, **Retention Progress Bar**, **Subtitle Bilingual / Auto-Translate**, **AI Voice Dubbing** (OpenAI TTS / Edge / macOS offline), **Multi-Ratio Export sekaligus**, serta **Brand Kit** (Watermark, **Custom Font `.ttf`/`.otf`**, dan **Intro/Outro Video Bumper**).
- **Otomatisasi & Distribusi**: **Auto-Pilot Queue & Watch Folder**, **Content Calendar & OAuth 1-Klik** (YouTube Shorts, TikTok, Instagram Reels + Export CSV Buffer/Metricool), serta **Backup/Impor Proyek (`.klipdesk`)**.

## Arsitektur

- **Desktop Shell (`desktop/`)**: Electron macOS (`sandbox: true`, titlebar native, Keychain `safeStorage`, manajemen lifecycle proses backend, crash watchdog, log rotasi di `~/Library/Logs/KlipDesk/klipdesk.log`).
- **Backend (`backend/`)**: FastAPI + SQLite WAL + SSE real-time + `yt-dlp` + `faster-whisper` / `mlx-whisper` + Multi-provider LLM (**Antigravity CLI `agy` lokal tanpa API key**, Gemini, OpenAI, Anthropic) + Hybrid B-roll (AI Image + Stock Video Pexels/Pixabay) + FFmpeg (`h264_videotoolbox` Apple Silicon).
- **Frontend (`frontend/`)**: React 19 + Vite 6 + TypeScript (tema *Dark Broadcast Suite*).
- **Data Lokal (`data/`)**: Video, SQLite `klipdesk.db`, transkrip, font, bumper, B-roll, hasil render, dan `settings.json` tersimpan 100% lokal.

---

## Prasyarat

- **macOS** (disarankan Apple Silicon `arm64`)
- **Homebrew** (untuk instalasi tool CLI)
- **FFmpeg & FFprobe** (`ffmpeg`)
- **uv** (manajer paket & environment Python 3.12)
- **Node.js** & **pnpm**
- *(Opsional)* **Antigravity CLI (`agy`)** jika ingin memakai LLM & AI B-roll lokal tanpa API key

---

## Tutorial Instalasi

### 1. Install Prasyarat di macOS

```bash
brew install ffmpeg uv node pnpm
```

Verifikasi seluruh tool sudah terpasang:

```bash
ffmpeg -version | head -n 1
uv --version
node -v
pnpm -v
```

### 2. Masuk ke Folder Proyek

```bash
cd /path/to/clipper
```

### 3. Install Dependensi Backend (Python)

```bash
cd backend
uv sync
cd ..
```

*(Opsional untuk pengguna Apple Silicon yang ingin akselerasi MLX Whisper: `cd backend && uv pip install mlx-whisper`.)*

### 4. Install Dependensi Frontend (React + Vite)

```bash
cd frontend
pnpm install
cd ..
```

### 5. Install Dependensi Desktop Shell (Electron)

```bash
cd desktop
pnpm install
cd ..
```

### 6. Beri Izin Eksekusi Skrip

```bash
chmod +x start-desktop.sh start.sh build-mac-app.sh desktop/scripts/stage-standalone.sh
```

---

## Cara Menjalankan (Running)

### Opsi 1: Aplikasi Desktop macOS (Disarankan)

Membangun UI terbaru lalu membuka jendela native **KlipDesk** (backend otomatis menyala dan otomatis berhenti saat aplikasi ditutup):

```bash
./start-desktop.sh
```

### Opsi 2: Aplikasi Desktop macOS Mode Development (Hot Reload)

Cocok saat sedang mengembangkan UI React dengan Vite HMR di `http://127.0.0.1:5173`:

```bash
./start-desktop.sh --dev
```

### Opsi 3: Mode Browser Web (Tanpa Electron)

Menjalankan backend (`http://127.0.0.1:8000`) dan frontend (`http://localhost:5173`) bersamaan di terminal:

```bash
./start.sh
```

Lalu buka `http://localhost:5173` di browser Anda.

### Opsi 4: Menjalankan Bundle Standalone `.app` (Setelah Build)

Jika sudah membangun paket `.app` (lihat bagian Build di bawah):

```bash
open desktop/dist/mac-arm64/KlipDesk.app
```

### Cara Menghentikan Aplikasi

- **Mode Desktop**: Tekan **`Cmd + Q`** (atau menu `KlipDesk -> Quit KlipDesk`). Seluruh proses Electron, backend Uvicorn, dan subprocess FFmpeg akan dihentikan bersih otomatis.
- **Mode Web (`./start.sh`)**: Tekan **`Ctrl + C`** di terminal.

---

## Konfigurasi Awal di Dalam Aplikasi

Setelah aplikasi terbuka, tekan **`Cmd + ,`** (atau klik ikon **Settings**) untuk mengatur:

1. **Provider AI (LLM & B-Roll)**:
   - Default menggunakan **Antigravity CLI (`agy`)** lokal tanpa API key.
   - Atau pilih **Gemini**, **OpenAI**, maupun **Anthropic Claude** lalu isi API key Anda.
2. **Stock Video B-Roll (Opsional)**:
   - Isi **Pexels API Key** atau **Pixabay API Key** agar B-roll bisa otomatis memakai cuplikan video `.mp4`.
3. **OAuth 1-Klik (YouTube Shorts, TikTok, Instagram Reels)**:
   - Buka bagian **Konfigurasi OAuth App (Client ID & Secret)**, masukkan kredensial app developer Anda, lalu klik **Hubungkan 1-Klik**.
   - Daftarkan Redirect URI lokal berikut pada console developer masing-masing platform:
     - YouTube: `http://127.0.0.1:8000/api/oauth/youtube/callback`
     - TikTok: `http://127.0.0.1:8000/api/oauth/tiktok/callback`
     - Instagram: `http://127.0.0.1:8000/api/oauth/instagram/callback`
   - Alternatif tanpa OAuth: gunakan **Publish Webhook URL** (Zapier/Make/n8n) atau **Export CSV Buffer / Metricool** dari menu **Kalender**.

---

## Build Aplikasi macOS (`.app` & `.dmg`)

### Build Standalone (Tanpa Prasyarat `uv`/`ffmpeg` di Mac Tujuan)

Membundel Python 3.12 + semua paket ML/CV + `ffmpeg`/`ffprobe` relocatable ke dalam `KlipDesk.app`:

```bash
# Hasilkan KlipDesk.app + installer .dmg standalone
./build-mac-app.sh --standalone

# Atau hanya folder KlipDesk.app (lebih cepat)
./build-mac-app.sh --standalone --dir
```

### Build Ringan (Dev/Lokal)

```bash
# Hasilkan .app & .dmg ringan
./build-mac-app.sh

# Atau hanya unpacked .app
./build-mac-app.sh --dir
```

Hasil build tersimpan di `desktop/dist/mac-arm64/KlipDesk.app` dan `desktop/dist/*.dmg`.

---

## Menjalankan Test Suite

### Backend (`pytest`)

```bash
cd backend
uv run pytest -v
```

### Frontend (`vitest` & Build Check)

```bash
cd frontend
pnpm test
pnpm build
```

Seluruh pengujian backend berjalan terisolasi di direktori temporer (`tmp_path`) sehingga tidak pernah mengubah data proyek nyata Anda di folder `data/`.

---

## Troubleshooting

- **Port `8000` masih terpakai oleh sesi lama**:
  ```bash
  lsof -ti :8000 | xargs -r kill -TERM
  ```
- **Error `Electron failed to install correctly` (umum pada Node v26 + pnpm)**:
  Jalankan `./start-desktop.sh`: skrip sudah dilengkapi perbaikan otomatis (*self-heal*) untuk mengekstrak ulang `Electron.app` dan menulis `path.txt`.
- **Melihat log aplikasi desktop**:
  Buka menu **`Help -> Buka Folder Log...`** di aplikasi atau cek langsung di `~/Library/Logs/KlipDesk/klipdesk.log`.
- **Lokasi data saat mode packaged `.app`**:
  Data otomatis disimpan di `~/Library/Application Support/KlipDesk/data` (sementara mode dev memakai folder `./data` di root proyek).

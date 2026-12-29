# KlipDesk Viral Finder

## 1. Tujuan

Fitur ini mencari video YouTube yang sedang populer atau mengalami pertumbuhan tinggi berdasarkan keyword, channel, kategori, wilayah, dan rentang waktu.

Output utama: **link YouTube** beserta metadata, statistik, histori snapshot, dan skor momentum.

Fitur ini **tidak** mengunduh video, membuat transcript, menghasilkan clip, merender, atau mempublikasikan konten.

## 2. Scope

### Termasuk

- Konfigurasi radar berdasarkan keyword dan channel.
- Pencarian video publik melalui YouTube Data API v3.
- Filter wilayah, bahasa, kategori, tanggal publikasi, dan durasi.
- Penyimpanan metadata video dan link YouTube.
- Penyimpanan snapshot views, likes, dan comments.
- Perhitungan Momentum Score.
- Daftar video dengan sorting dan filter.
- Refresh manual.
- Refresh terjadwal lokal.
- Bookmark dan dismiss.
- Buka link YouTube.
- Export link CSV/JSON, opsional setelah MVP.

### Tidak termasuk

- Download atau cache file video.
- Transcript atau analisis momen.
- Generate clip.
- Subtitle, rendering, atau dubbing.
- Auto-publish.
- OAuth akun YouTube.
- Klaim bahwa video bebas copyright.
- Prediksi viral absolut.
- Scraping YouTube di luar API resmi.

## 3. Definisi produk

**Popular:** video memiliki jumlah views tinggi.

**Rising:** video memiliki pertumbuhan views tinggi relatif terhadap umur video.

**Momentum Score:** ranking internal KlipDesk berdasarkan statistik yang tersedia. Score bukan probabilitas viral dan bukan jaminan performa.

## 4. Prasyarat manual

### Wajib

1. Google account.
2. Google Cloud Project.
3. YouTube Data API v3 aktif pada project.
4. YouTube Data API key.
5. API key dibatasi hanya ke YouTube Data API v3.
6. Keputusan lokasi penyimpanan credential: macOS Keychain/Electron `safeStorage`.
7. Default region dan bahasa produk.
8. Daftar keyword awal atau channel ID awal untuk pengujian.

### Tidak diperlukan untuk MVP

- Google OAuth Client ID.
- Google OAuth Client Secret.
- Billing account untuk fitur ini.
- LLM API key.
- FFmpeg.
- Whisper.
- YouTube upload permission.
- Server atau database cloud.

## 5. Data manual yang diminta dari product owner

### A. Konfigurasi produk

```text
Nama fitur di UI
Bahasa UI
Default region code, contoh: ID
Default language, contoh: id
Timezone, contoh: Asia/Jakarta
Interval refresh default
Batas maksimum radar aktif
Batas maksimum keyword per radar
Batas maksimum hasil per query
```

### B. Sumber awal

```text
Nama radar awal
Keyword awal
Exclude keyword
Channel ID yang dipantau, jika ada
Kategori YouTube, jika ada
```

Channel harus diberikan sebagai **channel ID**, bukan hanya nama channel.

### C. Filter awal

```text
Rentang umur video
Durasi minimum
Durasi maksimum
Minimum views, jika diperlukan
Jumlah hasil per query
```

### D. Kebijakan refresh

```text
Manual saja atau terjadwal
Interval minimum
Refresh otomatis saat aplikasi dibuka: ya/tidak
Refresh saat offline: ya/tidak
```

### E. Perilaku user

```text
Apakah bookmark diperlukan pada MVP
Apakah dismiss diperlukan pada MVP
Apakah export CSV diperlukan pada MVP
Apakah video yang sama boleh muncul di beberapa radar
Berapa lama histori snapshot disimpan
```

## 6. Data credential manual

Input manual pertama:

```text
YOUTUBE_DATA_API_KEY
```

Credential disimpan melalui secure storage desktop. Jangan menyimpan API key di repository, frontend bundle, SQLite biasa, atau `data/settings.json` plaintext.

OAuth tidak diperlukan karena MVP hanya membaca metadata video publik dan membuka URL YouTube.

## 7. API resmi

Dokumentasi utama:

- YouTube Data API overview: https://developers.google.com/youtube/v3/getting-started
- `search.list`: https://developers.google.com/youtube/v3/docs/search/list
- `videos.list`: https://developers.google.com/youtube/v3/docs/videos/list
- `channels.list`: https://developers.google.com/youtube/v3/docs/channels/list
- Quota calculator: https://developers.google.com/youtube/v3/determine_quota_cost
- API policies: https://developers.google.com/youtube/terms/api-services-terms-of-service

Endpoint yang digunakan:

```text
search.list
videos.list
channels.list, opsional
videoCategories.list, opsional/cache
```

Peran endpoint:

- `search.list`: menemukan video ID berdasarkan keyword atau channel.
- `videos.list`: mengambil snippet, statistics, dan contentDetails untuk video ID.
- `channels.list`: mengambil metadata channel bila diperlukan.
- `videoCategories.list`: mengambil daftar kategori dan menyimpannya sebagai cache.

## 8. Quota

Default quota YouTube Data API umumnya 10.000 units per Google Cloud project per hari. Nilai aktual harus diperiksa di Google Cloud Console.

Biaya penting:

```text
search.list  = 100 units/request
videos.list  = 1 unit/request
channels.list = 1 unit/request
```

Implikasi desain:

- Cache hasil search.
- Deduplikasi video ID sebelum meminta detail.
- Batch banyak video ID dalam satu `videos.list`.
- Hindari refresh per menit.
- Batasi pagination.
- Tampilkan error quota secara jelas.
- Sediakan batas request harian internal.

Perkiraan konfigurasi awal:

```text
10 keyword
refresh setiap 6 jam
4 refresh/hari
40 search request/hari
4.000 quota units/hari untuk search
```

Sisa quota digunakan untuk metadata, retry terbatas, dan refresh manual.

Quota milik project, bukan API key. Membuat API key tambahan pada project yang sama tidak menambah quota.

## 9. Konfigurasi radar

```json
{
  "name": "Podcast Indonesia",
  "status": "active",
  "sources": {
    "keywords": ["podcast bisnis", "startup Indonesia"],
    "exclude_keywords": [],
    "channel_ids": [],
    "category_ids": [],
    "region_code": "ID",
    "language_code": "id"
  },
  "filters": {
    "published_within_hours": 168,
    "min_duration_seconds": 180,
    "max_duration_seconds": 10800,
    "min_views": 0,
    "max_results": 50
  },
  "refresh": {
    "mode": "manual",
    "interval_minutes": 360
  }
}
```

## 10. Data video

```text
youtube_video_id
youtube_url
title
description, opsional
channel_id
channel_title
thumbnail_url
published_at
duration_seconds
category_id
view_count
like_count
comment_count
first_seen_at
last_checked_at
momentum_score
is_bookmarked
is_dismissed
```

URL dibentuk dari video ID:

```text
https://www.youtube.com/watch?v={youtube_video_id}
```

## 11. Data snapshot

```text
video_id
captured_at
view_count
like_count
comment_count
```

Snapshot diperlukan untuk menghitung pertumbuhan. Tanpa snapshot, sistem hanya dapat mengurutkan video berdasarkan statistik saat ini.

Simpan minimal:

```text
first_seen_at
last_seen_at
previous_view_count
current_view_count
views_delta
elapsed_hours
views_per_hour
```

## 12. Skor awal

```text
age_hours = max((now - published_at), 1 hour)
views_per_hour = view_count / age_hours
engagement_rate = (like_count + 4 * comment_count) / max(view_count, 1)
```

Score awal:

```text
momentum_score =
  0.70 * normalized(views_per_hour)
+ 0.20 * normalized(engagement_rate)
+ 0.10 * freshness_score
```

Bobot dan formula harus versioned agar perubahan algoritma tidak merusak perbandingan lama.

## 13. Model penyimpanan minimum

### `viral_radars`

```text
id
name
status
config_json
last_run_at
last_error
created_at
updated_at
```

### `viral_candidates`

```text
id
radar_id
youtube_video_id
youtube_url
title
channel_id
channel_title
published_at
duration_seconds
thumbnail_url
current_score
is_bookmarked
is_dismissed
first_seen_at
last_seen_at
created_at
updated_at
```

Constraint:

```text
UNIQUE(radar_id, youtube_video_id)
```

### `viral_metric_snapshots`

```text
id
candidate_id
captured_at
view_count
like_count
comment_count
```

Index:

```text
(candidate_id, captured_at)
```

## 14. API internal yang diperlukan

```text
POST   /api/viral-radars
GET    /api/viral-radars
GET    /api/viral-radars/{id}
PATCH  /api/viral-radars/{id}
DELETE /api/viral-radars/{id}

POST   /api/viral-radars/{id}/refresh
GET    /api/viral-radars/{id}/candidates

GET    /api/viral-candidates/{id}
GET    /api/viral-candidates/{id}/metrics
PATCH  /api/viral-candidates/{id}/bookmark
PATCH  /api/viral-candidates/{id}/dismiss
```

## 15. UI minimum

### Radar setup

- Nama radar.
- Keyword.
- Channel ID opsional.
- Negara.
- Bahasa.
- Kategori.
- Rentang publikasi.
- Durasi video.
- Jumlah hasil.
- Mode refresh.

### Candidate list

- Thumbnail.
- Judul.
- Channel.
- Waktu publikasi.
- Views.
- Views/hour.
- Momentum Score.
- Tombol buka YouTube.
- Bookmark.
- Dismiss.

### Candidate detail

- URL lengkap.
- Statistik saat ini.
- Riwayat views.
- Alasan score.
- Waktu terakhir diperiksa.
- Status bookmark.

## 16. Error handling

Wajib ditangani:

```text
API key kosong
API key invalid
YouTube API disabled
quota exceeded
rate limit
network timeout
video deleted
video private
response field hilang
invalid channel ID
empty search result
```

Tidak ada fallback scraping. Jika API gagal, tampilkan error dan data cache terakhir bila tersedia.

## 17. Acceptance criteria MVP

- User dapat membuat satu radar dengan keyword.
- Radar dapat mengambil video publik dari YouTube.
- Setiap kandidat memiliki URL YouTube valid.
- Kandidat duplikat tidak dibuat pada radar yang sama.
- Statistik video tersimpan.
- Candidate list dapat diurutkan berdasarkan Momentum Score.
- User dapat membuka link YouTube.
- Refresh manual tidak membuat request tak terbatas.
- API key tidak muncul di UI log, frontend bundle, atau file plaintext.
- Error API dan quota terlihat di UI.
- Data cache tetap dapat ditampilkan saat refresh gagal.
- Tidak ada download atau pemrosesan video.


## 18. Urutan pengerjaan

### Phase 1: API smoke test

- Buat project Google Cloud.
- Aktifkan YouTube Data API v3.
- Buat dan restrict API key.
- Uji `search.list` dengan keyword `podcast`.
- Uji `videos.list`.
- Pastikan quota terlihat.

### Phase 2: Data dan backend

- Tambah tabel radar, candidate, snapshot.
- Implementasi credential secure storage.
- Implementasi client YouTube.
- Implementasi deduplikasi dan cache.
- Implementasi score dasar.

### Phase 3: UI

- Form **Viral Radar**.
- Candidate list.
- Candidate detail.
- Bookmark/dismiss.
- Buka link YouTube.

### Phase 4: Refresh dan hardening

- Manual refresh.
- Quota guard.
- Retry terbatas.
- Offline cache.


## 19. Keputusan produk
```text
Nama fitur UI: Viral Radar
Keyword smoke test: podcast
Default region: Indonesia (ID)
Default language: Indonesian (id)
Kategori: semua kategori
Rentang publikasi default: 7 hari terakhir
Bookmark: masuk MVP
Dismiss: masuk MVP
Scheduler: tidak masuk MVP
Export CSV: tidak masuk MVP
Batas radar aktif: 5
Batas keyword per radar: 10
Batas hasil per keyword: 50
Snapshot: disimpan sampai user menghapusnya
Histori: tersedia tombol Hapus Histori
Durasi minimum: 5 menit (300 detik)
Durasi maksimum: tidak dibatasi
Sorting default: Momentum Score
Sorting tambahan: terbaru dan views terbanyak
```

### API key

UI menyediakan form **Settings → Viral Radar → YouTube Data API key** dengan field masked/password, tombol simpan, tombol uji koneksi, indikator configured/unconfigured, dan tombol hapus key.

Key disimpan menggunakan macOS Keychain melalui Electron `safeStorage`. Key tidak boleh ditulis ke frontend bundle, log, SQLite biasa, repository, atau `data/settings.json` plaintext.

### Hapus histori

Tombol **Hapus Histori** meminta konfirmasi. Penghapusan mencakup metric snapshots dan kandidat histori pada radar yang dipilih. Konfigurasi radar, API key, bookmark aktif, dan dismiss aktif tidak ikut terhapus kecuali user menghapus radar.

Rasional batas MVP:

- Lima radar cukup untuk beberapa niche tanpa memperluas quota terlalu cepat.
- Sepuluh keyword per radar menjaga konfigurasi tetap terkendali.
- Lima puluh hasil per keyword memberi cakupan memadai tanpa pagination agresif.
- Refresh manual menghindari biaya quota scheduler sebelum pola penggunaan diketahui.
- Snapshot permanen mendukung histori momentum; penghapusan mengikuti tindakan user.
- Momentum Score menjadi sorting default karena tujuan fitur adalah menemukan video yang sedang naik, bukan hanya video dengan views kumulatif tertinggi.

Konfigurasi default:

```json
{
  "name": "Podcast Indonesia",
  "sources": {
    "keywords": ["podcast"],
    "channel_ids": [],
    "region_code": "ID",
    "language_code": "id",
    "category_ids": []
  },
  "filters": {
    "published_within_hours": 168,
    "min_duration_seconds": 300,
    "max_duration_seconds": null,
    "max_results": 50
  },
  "refresh": {
    "mode": "manual"
  },
  "sorting": "momentum_score"
}
```

## 20. Prinsip privacy dan copyright

Fitur hanya mengumpulkan metadata publik dan link YouTube. Video yang ditemukan tidak otomatis boleh digunakan ulang. UI harus menyatakan bahwa hak penggunaan dan publikasi merupakan tanggung jawab user.

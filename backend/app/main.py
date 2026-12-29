from __future__ import annotations

import asyncio
import hmac
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
import zipfile
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Literal, Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app import config as app_config
from app import events
from app.config import (
    BGM_DIR,
    BUMPERS_DIR,
    FONTS_DIR,
    PROJECTS_DIR,
    WATERMARKS_DIR,
    get_ffprobe_bin,
    load_settings,
    save_settings,
)
from app.models import (
    AddBrollCueRequest,
    AnalyzeRequest,
    AppSettings,
    BatchApplyStyleRequest,
    BatchClipsRequest,
    BrandKit,
    BrollCue,
    BumperAssetItem,
    CleanupStorageRequest,
    ClipItem,
    ClipSearchRequest,
    ClipStyle,
    ClipUpdate,
    CreateBrandKitRequest,
    CreateManualClipRequest,
    CreateScheduledPostRequest,
    EnqueueBatchJobsRequest,
    FontAssetItem,
    GenerateDubRequest,
    LocalFileIngestRequest,
    OAuthConnectionStatus,
    OAuthProvider,
    OverrideShotRequest,
    Project,
    RenderMultiRatioRequest,
    ScheduledPost,
    SettingsUpdate,
    StitchClipRequest,
    StitchSegment,
    TikTokCreatorInfo,
    TranscriptSegment,
    TranslateClipRequest,
    UpdateScheduledPostRequest,
    UpdateTranscriptSegmentRequest,
    WatermarkConfig,
    WordCutRange,
    WordCutsUpdateRequest,
    WordTimestamp,
    YouTubeIngestRequest,
)
from app.pipeline import (
    run_autopilot_job,
    run_batch_captions,
    run_batch_render,
    run_generate_broll_cue,
    run_ingest_pipeline,
    run_re_diarize_project,
    run_reanalyze_pipeline,
    run_render_ab_hooks,
    run_render_clip,
    run_render_multi_ratio,
    spawn_background_task,
)
from app.services import archive, dubbing, oauth, publisher, text_edit
from app.services.autopilot import autopilot_manager
from app.services.llm import (
    generate_clip_social_copy,
    generate_repurpose_kit,
    resolve_agy_binary,
    search_moments_by_prompt,
    suggest_cold_open_window,
    test_llm_connection,
    translate_clip_transcript,
)
from app.services.publisher import export_calendar_csv, publish_scheduled_post
from app.services.renderer import build_export_pack_zip, export_clip_srt, generate_clip_cover_jpg
from app.services.tracker import rebuild_track_points_from_shots, track_podcast_speakers
from app.services.waveform import extract_waveform_peaks
from app.store import (
    cleanup_storage,
    delete_brand_kit,
    delete_project,
    delete_scheduled_post,
    get_project,
    get_scheduled_post,
    get_storage_stats,
    list_brand_kits,
    list_projects,
    list_scheduled_posts,
    mutate_project,
    project_dir,
    recover_interrupted_jobs,
    save_brand_kit,
    save_project,
    save_scheduled_post,
    utc_now_iso,
)

_ALLOWED_BGM_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}
_ALLOWED_FONT_EXTS = {".ttf", ".otf", ".ttc", ".woff2"}
_FONT_VALIDATE_PIL_EXTS = {".ttf", ".otf", ".ttc"}
_FONT_MEDIA_TYPES = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff2": "font/woff2",
    ".ttc": "application/octet-stream",
}
_MAX_FONT_BYTES = 15 * 1024 * 1024

_ALLOWED_BUMPER_EXTS = {".mp4", ".mov", ".webm"}
_BUMPER_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}
_MAX_BUMPER_BYTES = 200 * 1024 * 1024

_OAUTH_SECRET_FIELDS = {
    "youtube_client_secret",
    "tiktok_client_secret",
    "meta_app_secret",
}
_OAUTH_PROVIDER_LABELS = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "instagram": "Instagram",
    "facebook": "Facebook",
}

_INITIAL_FONTS_DIR = FONTS_DIR
_INITIAL_BUMPERS_DIR = BUMPERS_DIR


def _get_fonts_dir() -> Path:
    if FONTS_DIR != _INITIAL_FONTS_DIR:
        return Path(FONTS_DIR)
    return Path(app_config.FONTS_DIR)


def _get_bumpers_dir() -> Path:
    if BUMPERS_DIR != _INITIAL_BUMPERS_DIR:
        return Path(BUMPERS_DIR)
    return Path(app_config.BUMPERS_DIR)


class ImportBgmPathRequest(BaseModel):
    file_path: str


class DetectFillersRequest(BaseModel):
    apply: bool = False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    recover_interrupted_jobs()
    autopilot_manager.set_run_job_callback(run_autopilot_job)
    autopilot_manager.start_worker()
    try:
        yield
    finally:
        await autopilot_manager.stop_worker()


app = FastAPI(title="KlipDesk AI Video Clipper API", version="0.1.0", lifespan=lifespan)

_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def auth_token_middleware(request: Request, call_next):
    expected = os.getenv("KLIPDESK_AUTH_TOKEN", "").strip()
    if expected and request.method in _MUTATING_METHODS and request.url.path.startswith("/api/"):
        provided = request.headers.get("X-KlipDesk-Token", "").strip()
        if not provided or not hmac.compare_digest(provided, expected):
            return JSONResponse(
                status_code=401,
                content={"detail": "Akses ditolak: token autentikasi tidak valid."},
            )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _link_or_copy_file(src: Path, dest: Path) -> bool:
    """Try instant hardlink on same volume; fallback to shutil.copy2 on OSError."""
    try:
        os.link(src, dest)
        return True
    except OSError:
        shutil.copy2(src, dest)
        return False


def _save_broll_upload_png(raw: bytes, dest_path: Path) -> None:
    from PIL import Image

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.open(BytesIO(raw)).convert("RGB")
    img.save(dest_path, format="PNG")


def _save_watermark_upload_png(raw: bytes, dest_path: Path) -> tuple[int, int]:
    from PIL import Image

    img = Image.open(BytesIO(raw)).convert("RGBA")
    max_dim = 1024
    if max(img.width, img.height) > max_dim:
        img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest_path, format="PNG", optimize=True)
    return img.width, img.height


def _redistribute_segment_words(seg: TranscriptSegment, new_text: str) -> list[WordTimestamp]:
    tokens = new_text.split()
    if not tokens:
        return []
    start = float(seg.start)
    end = max(start + 0.01, float(seg.end))
    total_dur = end - start
    weights = [max(1, len(tok)) for tok in tokens]
    total_weight = float(sum(weights))
    cursor = start
    words: list[WordTimestamp] = []
    for idx, (tok, w) in enumerate(zip(tokens, weights)):
        dur = total_dur * (w / total_weight)
        w_start = round(cursor, 3)
        w_end = round(end, 3) if idx == len(tokens) - 1 else round(min(end, cursor + dur), 3)
        if w_end < w_start:
            w_end = w_start
        words.append(WordTimestamp(word=tok, start=w_start, end=w_end))
        cursor += dur
    return words


def _safe_filename_stem(raw: str, fallback: str = "file") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.strip()).strip("_")
    return cleaned[:64] if cleaned else fallback


def _unlink_safe(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _normalize_export_relname(raw_name: str) -> Optional[str]:
    rel = raw_name.strip()
    if rel.startswith("exports/"):
        rel = rel[len("exports/") :]
    if not rel or rel.startswith(("/", "\\")) or "\\" in rel or ".." in Path(rel).parts:
        return None
    return rel


def _safe_delete_export_file(exports_dir: Path, raw_name: Optional[str]) -> tuple[int, int]:
    if not raw_name:
        return 0, 0
    rel = _normalize_export_relname(raw_name)
    if not rel:
        return 0, 0
    exports_root = exports_dir.resolve()
    target = (exports_root / rel).resolve()
    if not target.is_relative_to(exports_root) or target == exports_root:
        return 0, 0
    if not target.exists() or not target.is_file():
        return 0, 0
    try:
        size = target.stat().st_size
        target.unlink()
        return size, 1
    except OSError:
        return 0, 0


def _delete_clip_render_files(
    exports_dir: Path,
    clip: ClipItem,
    scope: Literal["main", "ab", "multi_ratio", "all"] = "all",
    filename: Optional[str] = None,
) -> tuple[int, int]:
    """Delete rendered export files for a clip inside exports_dir and reset corresponding metadata."""
    freed_bytes = 0
    removed_files = 0

    target_rel: Optional[str] = None
    if filename is not None and filename.strip():
        target_rel = _normalize_export_relname(filename)
        if not target_rel:
            raise HTTPException(status_code=400, detail="Path file tidak valid.")
        exports_root = exports_dir.resolve()
        candidate = (exports_root / target_rel).resolve()
        if not candidate.is_relative_to(exports_root) or candidate == exports_root:
            raise HTTPException(status_code=400, detail="Path file tidak valid.")

    def _unlink_one(raw_name: Optional[str]) -> None:
        nonlocal freed_bytes, removed_files
        b, n = _safe_delete_export_file(exports_dir, raw_name)
        freed_bytes += b
        removed_files += n

    if scope in ("main", "all"):
        _unlink_one(clip.render_output)
        _unlink_one(f"clip_{clip.id}_pack.zip")
        _unlink_one(f"pack_{clip.id}.zip")
        clip.render_status = "idle"
        clip.render_progress = 0
        clip.render_output = None
        clip.render_error = None

    if scope == "ab":
        if target_rel is not None:
            remaining_ab = []
            for item in clip.ab_renders:
                if _normalize_export_relname(item.filename) == target_rel:
                    _unlink_one(item.filename)
                else:
                    remaining_ab.append(item)
            clip.ab_renders = remaining_ab
        else:
            for item in clip.ab_renders:
                _unlink_one(item.filename)
            clip.ab_renders = []

    if scope == "multi_ratio":
        if target_rel is not None:
            remaining_mr = []
            for item in clip.multi_ratio_renders:
                if _normalize_export_relname(item.filename) == target_rel:
                    _unlink_one(item.filename)
                else:
                    remaining_mr.append(item)
            clip.multi_ratio_renders = remaining_mr
        else:
            for item in clip.multi_ratio_renders:
                _unlink_one(item.filename)
            clip.multi_ratio_renders = []

    if scope == "all":
        for item in clip.ab_renders:
            _unlink_one(item.filename)
        clip.ab_renders = []

        for item in clip.multi_ratio_renders:
            _unlink_one(item.filename)
        clip.multi_ratio_renders = []

        _unlink_one(clip.cover_filename)
        clip.cover_filename = None

    return freed_bytes, removed_files


def _font_display_name(filename: str) -> str:
    stem = Path(filename).stem
    stripped = re.sub(r"^[0-9a-fA-F]{6,16}[_-]+", "", stem)
    cleaned = re.sub(r"[_-]+", " ", stripped or stem)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or stem


def _validate_font_file(path: Path) -> None:
    from PIL import ImageFont

    ImageFont.truetype(str(path), 24)


def _probe_bumper_meta(path: Path) -> tuple[float, int, int]:
    """Read (duration, width, height) of a bumper video via ffprobe; non-fatal fallback (0.0, 0, 0)."""
    cmd = [
        get_ffprobe_bin(),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        if res.returncode != 0 or not res.stdout.strip():
            return 0.0, 0, 0
        info = json.loads(res.stdout)
        fmt_dur = (info.get("format") or {}).get("duration")
        duration = float(fmt_dur) if fmt_dur not in (None, "", "N/A") else 0.0
        width = 0
        height = 0
        for stream in info.get("streams") or []:
            if stream.get("codec_type") == "video":
                width = int(stream.get("width") or 0)
                height = int(stream.get("height") or 0)
                if duration <= 0.0:
                    s_dur = stream.get("duration")
                    if s_dur not in (None, "", "N/A"):
                        duration = float(s_dur)
                break
        return round(max(0.0, duration), 2), max(0, width), max(0, height)
    except Exception:
        return 0.0, 0, 0


def _render_oauth_callback_html(
    *,
    success: bool,
    provider_label: str,
    title: str,
    message: str,
    account_name: str = "",
) -> str:
    safe_provider = html.escape(provider_label)
    safe_title = html.escape(title)
    safe_message = html.escape(message)
    safe_account = html.escape(account_name.strip())
    badge_text = "TERHUBUNG" if success else "OTORISASI GAGAL"
    badge_bg = "rgba(232, 106, 51, 0.16)" if success else "rgba(239, 68, 68, 0.16)"
    badge_fg = "#e86a33" if success else "#f87171"
    account_block = (
        f'<p class="account">Akun: <strong>{safe_account}</strong></p>'
        if safe_account
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>KlipDesk — {safe_title}</title>
  <style>
    :root {{ color-scheme: dark; }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
      background: #0d0f12;
      color: #f3f1ec;
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif;
    }}
    .card {{
      width: 100%;
      max-width: 460px;
      background: #161a20;
      border: 1px solid rgba(243, 241, 236, 0.1);
      border-radius: 16px;
      padding: 28px;
      box-shadow: 0 24px 64px rgba(0, 0, 0, 0.45);
    }}
    .eyebrow {{
      display: inline-flex;
      align-items: center;
      gap: 8px;
      padding: 5px 10px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.08em;
      background: {badge_bg};
      color: {badge_fg};
      margin-bottom: 16px;
    }}
    h1 {{
      font-size: 20px;
      line-height: 1.3;
      font-weight: 650;
      margin-bottom: 10px;
      color: #f3f1ec;
    }}
    p {{
      font-size: 14px;
      line-height: 1.6;
      color: rgba(243, 241, 236, 0.78);
    }}
    .account {{
      margin-top: 12px;
      padding: 10px 12px;
      border-radius: 10px;
      background: rgba(243, 241, 236, 0.04);
      border: 1px solid rgba(243, 241, 236, 0.08);
      color: #f3f1ec;
    }}
    .actions {{
      margin-top: 22px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
    }}
    .brand {{
      font-size: 12px;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: rgba(243, 241, 236, 0.45);
    }}
    button {{
      appearance: none;
      border: 0;
      border-radius: 10px;
      padding: 10px 16px;
      font-size: 13px;
      font-weight: 600;
      cursor: pointer;
      background: #e86a33;
      color: #0d0f12;
    }}
  </style>
</head>
<body>
  <main class="card">
    <div class="eyebrow">{safe_provider} &middot; {badge_text}</div>
    <h1>{safe_title}</h1>
    <p>{safe_message}</p>
    {account_block}
    <div class="actions">
      <span class="brand">KlipDesk Broadcast Suite</span>
      <button type="button" onclick="window.close()">Tutup Tab</button>
    </div>
  </main>
</body>
</html>"""


def _mask_settings(settings: AppSettings) -> dict:
    data = settings.model_dump()
    resolved_agy = resolve_agy_binary(settings.agy_cli_path)
    data["has_agy_cli"] = resolved_agy is not None
    data["agy_cli_resolved"] = resolved_agy or ""
    data["has_gemini_key"] = bool(settings.gemini_api_key.strip())
    data["has_openai_key"] = bool(settings.openai_api_key.strip())
    data["has_anthropic_key"] = bool(settings.anthropic_api_key.strip())
    data["has_pexels_key"] = bool(settings.pexels_api_key.strip())
    data["has_pixabay_key"] = bool(settings.pixabay_api_key.strip())
    data["has_youtube_token"] = bool((settings.youtube_oauth_token or "").strip())
    data["has_youtube_client_secret"] = bool((settings.youtube_client_secret or "").strip())
    data["has_tiktok_client_secret"] = bool((settings.tiktok_client_secret or "").strip())
    data["has_meta_app_secret"] = bool((settings.meta_app_secret or "").strip())
    # Keep masked preview so user can confirm saved key without exposing full secret on wire
    for field in (
        "gemini_api_key",
        "openai_api_key",
        "anthropic_api_key",
        "pexels_api_key",
        "pixabay_api_key",
        "youtube_oauth_token",
    ):
        val = getattr(settings, field, "") or ""
        data[field] = f"{val[:4]}...{val[-4:]}" if len(val) > 10 else ("***" if val else "")
    # Always mask OAuth client secrets to empty string on GET responses
    for secret_field in (
        "youtube_client_secret",
        "tiktok_client_secret",
        "meta_app_secret",
    ):
        data[secret_field] = ""
    return data


@app.get("/api/health")
def health():
    return {"status": "ok", "ffmpeg": shutil.which("ffmpeg") is not None}


@app.get("/api/events")
async def stream_events_endpoint(request: Request):
    q = events.subscribe()

    async def event_generator():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield events.format_sse(ev)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            events.unsubscribe(q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/storage/stats")
def storage_stats_endpoint():
    return get_storage_stats()


@app.post("/api/storage/cleanup")
async def storage_cleanup_endpoint(req: CleanupStorageRequest):
    result = await asyncio.to_thread(
        cleanup_storage,
        delete_audio_wavs=req.delete_audio_wavs,
        delete_unused_watermarks=req.delete_unused_watermarks,
        delete_temp_renders=req.delete_temp_renders,
        delete_exports=req.delete_exports,
    )
    events.publish("storage_updated", result)
    return result


@app.get("/api/settings")
def get_settings_endpoint():
    return _mask_settings(load_settings())


@app.put("/api/settings")
def update_settings_endpoint(payload: SettingsUpdate):
    current = load_settings()
    updates = payload.model_dump(exclude_none=True)
    for k, v in updates.items():
        # Ignore masked placeholder values sent back untouched from UI
        if k.endswith("_api_key") and isinstance(v, str) and ("..." in v or v == "***"):
            continue
        if k == "youtube_oauth_token" and isinstance(v, str) and (not v.strip() or "..." in v or v == "***"):
            continue
        if k in _OAUTH_SECRET_FIELDS and isinstance(v, str) and (not v.strip() or "..." in v or v == "***"):
            continue
        setattr(current, k, v)
    saved = save_settings(current)
    return _mask_settings(saved)


@app.post("/api/settings/test")
async def test_settings_endpoint():
    settings = load_settings()
    try:
        result = await test_llm_connection(settings)
        return {"ok": True, **result}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/brand-kits")
def list_brand_kits_endpoint():
    return list_brand_kits()


@app.post("/api/brand-kits")
def create_brand_kit_endpoint(req: CreateBrandKitRequest):
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nama brand kit wajib diisi.")
    kit = BrandKit(id=uuid.uuid4().hex[:10], **{**req.model_dump(), "name": name})
    return save_brand_kit(kit)


@app.delete("/api/brand-kits/{kit_id}")
def delete_brand_kit_endpoint(kit_id: str):
    ok = delete_brand_kit(kit_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Brand kit tidak ditemukan.")
    return {"deleted": True, "id": kit_id}


@app.get("/api/projects")
def get_projects_endpoint():
    return list_projects()


@app.get("/api/projects/{project_id}")
def get_project_endpoint(project_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return proj


@app.delete("/api/projects/{project_id}")
def delete_project_endpoint(project_id: str):
    ok = delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return {"deleted": True, "id": project_id}


@app.get("/api/projects/{project_id}/export-archive")
async def export_project_archive_endpoint(project_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    fd, tmp_name = tempfile.mkstemp(prefix=f"klipdesk_export_{project_id}_", suffix=".klipdesk")
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        await asyncio.to_thread(archive.export_project_archive, project_id, tmp_path)
    except FileNotFoundError as exc:
        _unlink_safe(tmp_path)
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        _unlink_safe(tmp_path)
        raise HTTPException(status_code=500, detail=f"Gagal mengekspor arsip proyek: {exc}")

    safe_slug = _safe_filename_stem(proj.title, fallback="project")
    return FileResponse(
        path=tmp_path,
        media_type="application/octet-stream",
        filename=f"klipdesk-{safe_slug}-{project_id}.klipdesk",
        background=BackgroundTask(_unlink_safe, tmp_path),
    )


@app.post("/api/projects/import-archive")
async def import_project_archive_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File arsip .klipdesk belum dipilih.")

    fd, tmp_name = tempfile.mkstemp(prefix="klipdesk_import_", suffix=".klipdesk")
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        total_written = 0
        out = await asyncio.to_thread(tmp_path.open, "wb")
        try:
            while chunk := await file.read(1024 * 1024):
                total_written += len(chunk)
                await asyncio.to_thread(out.write, chunk)
        finally:
            await asyncio.to_thread(out.close)

        if total_written == 0:
            raise HTTPException(status_code=400, detail="File arsip .klipdesk kosong.")

        imported_proj = await asyncio.to_thread(archive.import_project_archive, tmp_path)
        events.publish(
            "project_updated",
            {"project_id": imported_proj.id, "kind": "import_archive"},
        )
        return imported_proj
    except HTTPException:
        raise
    except (ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Gagal mengimpor arsip proyek: {exc}")
    finally:
        _unlink_safe(tmp_path)


@app.post("/api/projects/youtube")
async def ingest_youtube_endpoint(req: YouTubeIngestRequest):
    url = req.url.strip()
    if not url or ("youtube.com" not in url and "youtu.be" not in url and not url.startswith("http")):
        raise HTTPException(status_code=400, detail="Masukkan URL YouTube yang valid.")

    pid = uuid.uuid4().hex[:10]
    now = utc_now_iso()
    proj = Project(
        id=pid,
        title="Mengambil info YouTube...",
        source_type="youtube",
        source_url=url,
        status="queued",
        stage_message="Antrean unduhan YouTube...",
        progress=2,
        created_at=now,
        updated_at=now,
    )
    save_project(proj)
    spawn_background_task(run_ingest_pipeline(pid, target_clips=req.target_clips, youtube_url=url))
    return proj


@app.post("/api/projects/upload")
async def ingest_upload_endpoint(
    file: UploadFile = File(...),
    target_clips: int = Form(5),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File video belum dipilih.")
    ext = Path(file.filename).suffix.lower() or ".mp4"
    if ext not in {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}:
        raise HTTPException(status_code=400, detail="Format video tidak didukung. Gunakan MP4, MOV, MKV, atau WebM.")

    pid = uuid.uuid4().hex[:10]
    pdir = project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    dest_path = pdir / f"source{ext}"

    out = await asyncio.to_thread(dest_path.open, "wb")
    try:
        while chunk := await file.read(1024 * 1024):
            await asyncio.to_thread(out.write, chunk)
    finally:
        await asyncio.to_thread(out.close)

    now = utc_now_iso()
    title = Path(file.filename).stem
    proj = Project(
        id=pid,
        title=title,
        source_type="upload",
        status="queued",
        stage_message="Video diterima. Memulai ekstraksi audio & transkrip...",
        progress=15,
        created_at=now,
        updated_at=now,
        video_filename=dest_path.name,
    )
    save_project(proj)
    spawn_background_task(run_ingest_pipeline(pid, target_clips=target_clips, uploaded_video_path=dest_path))
    return proj


@app.post("/api/projects/local-path")
async def ingest_local_path_endpoint(req: LocalFileIngestRequest):
    src = Path(req.file_path).expanduser().resolve()
    if not src.exists() or not src.is_file():
        raise HTTPException(status_code=400, detail="File video lokal tidak ditemukan.")
    ext = src.suffix.lower() or ".mp4"
    if ext not in {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}:
        raise HTTPException(status_code=400, detail="Format video tidak didukung. Gunakan MP4, MOV, MKV, atau WebM.")

    pid = uuid.uuid4().hex[:10]
    pdir = project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    dest_path = pdir / f"source{ext}"
    linked = await asyncio.to_thread(_link_or_copy_file, src, dest_path)

    now = utc_now_iso()
    proj = Project(
        id=pid,
        title=src.stem,
        source_type="upload",
        status="queued",
        stage_message=(
            "Video lokal ditautkan ke workspace. Memulai ekstraksi audio & transkrip..."
            if linked
            else "Video lokal disalin ke workspace. Memulai ekstraksi audio & transkrip..."
        ),
        progress=15,
        created_at=now,
        updated_at=now,
        video_filename=dest_path.name,
    )
    save_project(proj)
    spawn_background_task(run_ingest_pipeline(pid, target_clips=req.target_clips, uploaded_video_path=dest_path))
    return proj


@app.get("/api/projects/{project_id}/clips/{clip_id}/output-path")
def get_clip_output_path_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip or not clip.render_output:
        raise HTTPException(status_code=404, detail="File hasil render belum tersedia.")
    base = project_dir(project_id).resolve()
    target = (base / clip.render_output).resolve()
    if not target.is_relative_to(base) or not target.exists():
        raise HTTPException(status_code=404, detail="File hasil render tidak ditemukan di disk.")
    return {"path": str(target)}


@app.post("/api/projects/{project_id}/analyze")
async def analyze_project_endpoint(project_id: str, req: AnalyzeRequest):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    if not proj.transcript:
        raise HTTPException(status_code=400, detail="Transkrip belum tersedia untuk dianalisis.")
    spawn_background_task(
        run_reanalyze_pipeline(project_id, target_clips=req.target_clips, custom_angle=req.custom_angle)
    )
    return {"started": True, "project_id": project_id}


@app.post("/api/projects/{project_id}/retry")
async def retry_project_endpoint(project_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    pdir = project_dir(project_id)
    existing_video = (pdir / proj.video_filename) if proj.video_filename else None
    if existing_video and existing_video.exists():
        def _reset_local(p: Project) -> None:
            p.status = "queued"
            p.error = None
            p.progress = 20
            p.stage_message = "Mengulang transkripsi & analisis dari file lokal..."

        mutate_project(project_id, _reset_local)
        spawn_background_task(run_ingest_pipeline(project_id, target_clips=5, uploaded_video_path=existing_video))
        return {"started": True, "mode": "local_resume"}
    if proj.source_type == "youtube" and proj.source_url:
        source_url = proj.source_url

        def _reset_yt(p: Project) -> None:
            p.status = "queued"
            p.error = None
            p.progress = 2
            p.stage_message = "Mengulang unduhan YouTube..."

        mutate_project(project_id, _reset_yt)
        spawn_background_task(run_ingest_pipeline(project_id, target_clips=5, youtube_url=source_url))
        return {"started": True, "mode": "youtube_retry"}
    raise HTTPException(status_code=400, detail="File video sumber tidak ditemukan untuk diulang.")


@app.post("/api/projects/{project_id}/clips")
def create_manual_clip_endpoint(project_id: str, req: CreateManualClipRequest):
    if req.end_time <= req.start_time:
        raise HTTPException(status_code=400, detail="Waktu selesai klip harus lebih besar dari waktu mulai.")

    created: list[ClipItem] = []

    def _add_clip(proj: Project) -> None:
        if proj.duration > 0:
            start_t = max(0.0, min(req.start_time, max(0.0, proj.duration - 1.0)))
            end_t = max(start_t + 1.0, min(req.end_time, proj.duration))
        else:
            start_t = max(0.0, req.start_time)
            end_t = max(start_t + 1.0, req.end_time)

        default_source = f"{proj.title} ({proj.source_url})" if proj.source_url else proj.title
        clip = ClipItem(
            id=uuid.uuid4().hex[:8],
            title=req.title.strip() or f"Klip Manual #{len(proj.clips) + 1}",
            start_time=round(start_t, 2),
            end_time=round(end_t, 2),
            hook_text=req.hook_text.strip(),
            hook_subtext=req.hook_subtext.strip(),
            source_credit=default_source,
            style=ClipStyle(),
        )
        proj.clips.append(clip)
        created.append(clip)

    proj = mutate_project(project_id, _add_clip)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return created[0]


@app.post("/api/projects/{project_id}/clips/stitch")
async def stitch_clips_endpoint(project_id: str, req: StitchClipRequest):
    if len(req.segments) < 2:
        raise HTTPException(status_code=400, detail="Minimal 2 segmen diperlukan untuk menggabungkan klip (stitch).")
    for seg in req.segments:
        if seg.end_time <= seg.start_time:
            raise HTTPException(status_code=400, detail="Setiap segmen stitch harus memiliki end_time > start_time.")

    proj_check = get_project(project_id)
    if not proj_check:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    normalized_segments: list[StitchSegment] = []
    for seg in req.segments:
        if proj_check.duration > 0:
            s_t = max(0.0, min(float(seg.start_time), max(0.0, proj_check.duration - 0.5)))
            e_t = max(s_t + 0.5, min(float(seg.end_time), proj_check.duration))
        else:
            s_t = max(0.0, float(seg.start_time))
            e_t = max(s_t + 0.5, float(seg.end_time))
        normalized_segments.append(
            StitchSegment(start_time=round(s_t, 2), end_time=round(e_t, 2), label=(seg.label or "").strip())
        )

    created: list[ClipItem] = []

    def _add_stitched(proj: Project) -> None:
        title = req.title.strip() or f"Klip Stitch #{len(proj.clips) + 1}"
        default_source = f"{proj.title} ({proj.source_url})" if proj.source_url else proj.title
        clip = ClipItem(
            id=uuid.uuid4().hex[:8],
            title=title,
            start_time=round(min(s.start_time for s in normalized_segments), 2),
            end_time=round(max(s.end_time for s in normalized_segments), 2),
            hook_text=(req.hook_text or "").strip() or title,
            hook_subtext=(req.hook_subtext or "").strip(),
            source_credit=default_source,
            stitch_segments=normalized_segments,
            style=ClipStyle(),
        )
        proj.clips.append(clip)
        created.append(clip)

    proj = mutate_project(project_id, _add_stitched)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    result_clip = created[0]

    # Run speaker tracking best-effort if source video exists
    pdir = project_dir(project_id)
    source_video = (pdir / proj.video_filename) if proj.video_filename else None
    audio_path = (pdir / proj.audio_filename) if proj.audio_filename else None
    if source_video and source_video.is_file():
        try:
            shots, track_points = await asyncio.to_thread(
                track_podcast_speakers,
                source_video,
                audio_path,
                result_clip.start_time,
                result_clip.end_time,
                result_clip.style.podcast_framing,
                result_clip.style.two_speaker_mode,
                transcript=proj.transcript,
            )
            tracked_clip: list[ClipItem] = []

            def _save_tracks(latest: Project) -> None:
                c_l = next((c for c in latest.clips if c.id == result_clip.id), None)
                if c_l:
                    c_l.camera_shots = shots
                    c_l.track_points = track_points
                    tracked_clip.append(c_l)

            mutate_project(project_id, _save_tracks)
            if tracked_clip:
                result_clip = tracked_clip[0]
        except Exception:
            pass

    events.publish("project_updated", {"project_id": project_id, "clip_id": result_clip.id, "kind": "stitch"})
    return result_clip


@app.delete("/api/projects/{project_id}/clips/{clip_id}")
def delete_clip_endpoint(project_id: str, clip_id: str):
    def _remove_clip(proj: Project) -> None:
        before = len(proj.clips)
        proj.clips = [c for c in proj.clips if c.id != clip_id]
        if len(proj.clips) == before:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    proj = mutate_project(project_id, _remove_clip)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return {"deleted": True, "clip_id": clip_id}


@app.patch("/api/projects/{project_id}/transcript/{segment_id}")
def update_transcript_segment_endpoint(
    project_id: str,
    segment_id: int,
    req: UpdateTranscriptSegmentRequest,
):
    updated_seg: list[TranscriptSegment] = []

    def _edit_segment(proj: Project) -> None:
        seg = next((s for s in proj.transcript if s.id == segment_id), None)
        if not seg:
            raise HTTPException(status_code=404, detail="Segmen transkrip tidak ditemukan.")
        new_text = req.text.strip()
        seg.text = new_text
        seg.words = _redistribute_segment_words(seg, new_text)
        updated_seg.append(seg)

    proj = mutate_project(project_id, _edit_segment)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return updated_seg[0]


@app.post("/api/projects/{project_id}/batch/render")
async def batch_render_clips_endpoint(project_id: str, req: BatchClipsRequest):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    existing_ids = {c.id for c in proj.clips}
    valid_ids: list[str] = []
    for cid in req.clip_ids:
        if cid in existing_ids and cid not in valid_ids:
            valid_ids.append(cid)
    if not valid_ids:
        raise HTTPException(status_code=400, detail="Pilih minimal satu klip yang valid untuk di-render.")
    spawn_background_task(run_batch_render(project_id, valid_ids))
    return {"started": True, "project_id": project_id, "clip_ids": valid_ids, "count": len(valid_ids)}


@app.post("/api/projects/{project_id}/batch/captions")
async def batch_captions_clips_endpoint(project_id: str, req: BatchClipsRequest):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    existing_ids = {c.id for c in proj.clips}
    valid_ids: list[str] = []
    for cid in req.clip_ids:
        if cid in existing_ids and cid not in valid_ids:
            valid_ids.append(cid)
    if not valid_ids:
        raise HTTPException(status_code=400, detail="Pilih minimal satu klip yang valid untuk generate caption.")
    spawn_background_task(run_batch_captions(project_id, valid_ids))
    return {"started": True, "project_id": project_id, "clip_ids": valid_ids, "count": len(valid_ids)}


@app.post("/api/projects/{project_id}/batch/delete-renders")
def batch_delete_renders_endpoint(
    project_id: str,
    req: BatchClipsRequest = Body(default_factory=BatchClipsRequest),
):
    total_freed = 0
    total_removed = 0
    exports_dir = project_dir(project_id) / "exports"

    def _delete_batch(proj: Project) -> None:
        nonlocal total_freed, total_removed
        target_set = set(req.clip_ids) if req.clip_ids else None
        for clip in proj.clips:
            if target_set is not None and clip.id not in target_set:
                continue
            if clip.render_status == "rendering":
                continue
            freed, removed = _delete_clip_render_files(exports_dir, clip, scope="all")
            total_freed += freed
            total_removed += removed

    updated_project = mutate_project(project_id, _delete_batch)
    if not updated_project:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    events.publish(
        "project_updated",
        {
            "project_id": project_id,
            "kind": "batch_delete_renders",
            "freed_bytes": total_freed,
            "removed_files": total_removed,
        },
    )
    return {
        "freed_bytes": total_freed,
        "removed_files": total_removed,
        "project": updated_project.model_dump(),
    }


@app.post("/api/projects/{project_id}/batch/apply-style")
def batch_apply_style_endpoint(project_id: str, req: BatchApplyStyleRequest):
    updated_count = 0

    def _apply_style(proj: Project) -> None:
        nonlocal updated_count
        source_clip = next((c for c in proj.clips if c.id == req.source_clip_id), None)
        if not source_clip:
            raise HTTPException(status_code=404, detail="Klip sumber tidak ditemukan.")

        target_set = set(req.target_clip_ids) if req.target_clip_ids else None
        for clip in proj.clips:
            if clip.id == source_clip.id:
                continue
            if target_set is not None and clip.id not in target_set:
                continue
            framing_changed = (
                clip.style.aspect_ratio != source_clip.style.aspect_ratio
                or clip.style.podcast_framing != source_clip.style.podcast_framing
                or clip.style.two_speaker_mode != source_clip.style.two_speaker_mode
                or clip.style.framing_mode != source_clip.style.framing_mode
            )
            clip.style = source_clip.style.model_copy(deep=True)
            if framing_changed:
                clip.camera_shots = []
                clip.track_points = []
            updated_count += 1

    proj = mutate_project(project_id, _apply_style)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return {"updated": updated_count, "project": proj}


@app.patch("/api/projects/{project_id}/clips/{clip_id}")
def update_clip_endpoint(project_id: str, clip_id: str, payload: ClipUpdate):
    updated_clip: list[ClipItem] = []

    def _update(proj: Project) -> None:
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

        nullable_clip_fields = {"cover_filename", "dub_audio_filename"}
        for field_name in payload.model_fields_set:
            val = getattr(payload, field_name)
            if field_name == "style" and isinstance(val, ClipStyle):
                for style_field in val.model_fields_set:
                    setattr(clip.style, style_field, getattr(val, style_field))
            elif val is not None or field_name in nullable_clip_fields:
                setattr(clip, field_name, val)

        # Clamp start/end safely
        if proj.duration > 0:
            clip.start_time = max(0.0, min(clip.start_time, proj.duration - 1.0))
            clip.end_time = max(clip.start_time + 1.5, min(clip.end_time, proj.duration))
        updated_clip.append(clip)

    proj = mutate_project(project_id, _update)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return updated_clip[0]


@app.post("/api/projects/{project_id}/clips/{clip_id}/track-faces")
async def track_clip_faces_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj or not proj.video_filename:
        raise HTTPException(status_code=404, detail="Proyek atau file video tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    pdir = project_dir(project_id)
    source_video = pdir / proj.video_filename
    audio_path = (pdir / proj.audio_filename) if proj.audio_filename else None
    podcast_framing = getattr(clip.style, "podcast_framing", "auto-director") or "auto-director"
    two_speaker_mode = getattr(clip.style, "two_speaker_mode", "split-2") or "split-2"

    try:
        shots, track_points = await asyncio.to_thread(
            track_podcast_speakers,
            source_video,
            audio_path,
            clip.start_time,
            clip.end_time,
            podcast_framing,
            two_speaker_mode,
            transcript=proj.transcript,
        )
        saved_clip: list[ClipItem] = []

        def _save_tracks(latest: Project) -> None:
            c_latest = next((c for c in latest.clips if c.id == clip_id), None)
            if not c_latest:
                raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
            c_latest.camera_shots = shots
            c_latest.track_points = track_points
            saved_clip.append(c_latest)

        mutate_project(project_id, _save_tracks)
        events.publish("project_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "shots"})
        return saved_clip[0]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Gagal mendeteksi wajah pembicara: {exc}")


@app.patch("/api/projects/{project_id}/clips/{clip_id}/shots")
def override_clip_shots_endpoint(project_id: str, clip_id: str, req: OverrideShotRequest):
    saved_clip: list[ClipItem] = []

    def _override_shots(proj: Project) -> None:
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        clip_dur = max(0.5, clip.end_time - clip.start_time)
        clip.camera_shots = req.shots
        clip.track_points = rebuild_track_points_from_shots(req.shots, clip_dur)
        saved_clip.append(clip)

    proj = mutate_project(project_id, _override_shots)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    events.publish("project_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "shots"})
    return saved_clip[0]


@app.get("/api/projects/{project_id}/clips/{clip_id}/waveform")
async def get_clip_waveform_endpoint(project_id: str, clip_id: str, bars: int = 160):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    clamped_bars = max(16, min(1000, int(bars)))
    pdir = project_dir(project_id)
    media_path = pdir / "audio.wav"
    if proj.audio_filename and (pdir / proj.audio_filename).is_file():
        media_path = pdir / proj.audio_filename
    elif not media_path.is_file() and proj.video_filename and (pdir / proj.video_filename).is_file():
        media_path = pdir / proj.video_filename

    try:
        peaks = await asyncio.to_thread(
            extract_waveform_peaks,
            media_path,
            clip.start_time,
            clip.end_time,
            clamped_bars,
        )
    except Exception:
        peaks = [0.05] * clamped_bars
    return {"peaks": peaks, "count": len(peaks)}


@app.post("/api/projects/{project_id}/clips/{clip_id}/cover")
async def generate_clip_cover_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    if not proj.video_filename:
        raise HTTPException(status_code=404, detail="File video sumber belum tersedia.")

    pdir = project_dir(project_id)
    source_video = pdir / proj.video_filename
    if not source_video.is_file():
        raise HTTPException(status_code=404, detail="File video sumber tidak ditemukan di disk.")

    rel_cover = f"exports/cover_{clip_id}.jpg"
    dest_jpg = pdir / rel_cover
    try:
        await asyncio.to_thread(generate_clip_cover_jpg, source_video, clip, dest_jpg)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Gagal membuat cover thumbnail: {exc}")

    saved_clip: list[ClipItem] = []

    def _save_cover(latest: Project) -> None:
        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
        if not c_latest:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        c_latest.cover_filename = rel_cover
        saved_clip.append(c_latest)

    mutate_project(project_id, _save_cover)
    events.publish("project_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "cover"})
    return saved_clip[0]


@app.get("/api/projects/{project_id}/clips/{clip_id}/srt")
async def export_clip_srt_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    pdir = project_dir(project_id)
    dest_srt = pdir / f"exports/clip_{clip_id}.srt"
    await asyncio.to_thread(export_clip_srt, proj.transcript, clip, dest_srt)
    download_name = f"{_safe_filename_stem(clip.title, fallback=f'clip_{clip_id}')}.srt"
    return FileResponse(
        path=dest_srt,
        media_type="application/x-subrip",
        filename=download_name,
        headers={"Content-Disposition": f'attachment; filename="{download_name}"'},
    )


@app.post("/api/projects/{project_id}/clips/{clip_id}/export-pack")
async def export_clip_pack_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    pdir = project_dir(project_id)
    rel_zip = f"exports/pack_{clip_id}.zip"
    dest_zip = pdir / rel_zip
    try:
        await asyncio.to_thread(build_export_pack_zip, pdir, proj, clip, dest_zip)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Gagal membuat export pack ZIP: {exc}")

    return {
        "zip_filename": rel_zip,
        "download_url": f"/api/media/{project_id}/{rel_zip}",
    }


@app.post("/api/projects/{project_id}/clips/{clip_id}/reset-camera")
def reset_clip_camera_endpoint(project_id: str, clip_id: str):
    updated_clip: list[ClipItem] = []

    def _reset(proj: Project) -> None:
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        clip.camera_shots = []
        clip.track_points = []
        clip.style.podcast_framing = "auto-director"
        clip.style.two_speaker_mode = "split-2"
        clip.style.framing_mode = "crop"
        clip.style.crop_offset_x = 0.0
        clip.style.camera_motion = "dynamic"
        clip.style.transition_style = "zoom-through"
        updated_clip.append(clip)

    proj = mutate_project(project_id, _reset)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return updated_clip[0]


@app.post("/api/projects/{project_id}/clips/{clip_id}/generate-caption")
async def generate_clip_caption_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    settings = load_settings()
    try:
        caption, hashtags, source_credit, platform_copy = await generate_clip_social_copy(
            settings=settings,
            video_title=proj.title,
            source_url=proj.source_url,
            language=proj.language or "id",
            clip=clip,
            transcript=proj.transcript,
        )
        saved_clip: list[ClipItem] = []

        def _save_caption(latest: Project) -> None:
            c_latest = next((c for c in latest.clips if c.id == clip_id), None)
            if not c_latest:
                raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
            c_latest.social_caption = caption
            c_latest.hashtags = hashtags
            c_latest.source_credit = source_credit
            c_latest.platform_copy = platform_copy
            saved_clip.append(c_latest)

        mutate_project(project_id, _save_caption)
        events.publish("project_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "caption"})
        return saved_clip[0]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/projects/{project_id}/clips/{clip_id}/broll")
def add_broll_cue_endpoint(project_id: str, clip_id: str, req: AddBrollCueRequest):
    created_cue: list[BrollCue] = []

    def _add_cue(proj: Project) -> None:
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        clip_dur = max(2.0, clip.end_time - clip.start_time)
        start_off = max(0.0, min(req.start_offset, clip_dur - 1.0))
        end_off = max(start_off + 1.0, min(req.end_offset, clip_dur))
        cue = BrollCue(
            id=uuid.uuid4().hex[:8],
            start_offset=round(start_off, 2),
            end_offset=round(end_off, 2),
            prompt=req.prompt.strip(),
            reason=req.reason.strip(),
            motion=req.motion,
            layout=req.layout,
            source_type=req.source_type,
            stock_query=req.stock_query.strip(),
            video_filename=req.video_filename,
        )
        clip.broll_cues.append(cue)
        created_cue.append(cue)

    proj = mutate_project(project_id, _add_cue)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    events.publish("project_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "broll"})
    return created_cue[0]


@app.delete("/api/projects/{project_id}/clips/{clip_id}/broll/{cue_id}")
def delete_broll_cue_endpoint(project_id: str, clip_id: str, cue_id: str):
    def _delete_cue(proj: Project) -> None:
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        before = len(clip.broll_cues)
        clip.broll_cues = [b for b in clip.broll_cues if b.id != cue_id]
        if len(clip.broll_cues) == before:
            raise HTTPException(status_code=404, detail="B-roll cue tidak ditemukan.")

    proj = mutate_project(project_id, _delete_cue)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return {"deleted": True, "cue_id": cue_id}


@app.post("/api/projects/{project_id}/clips/{clip_id}/broll/{cue_id}/generate")
async def generate_broll_endpoint(project_id: str, clip_id: str, cue_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    cue = next((b for b in clip.broll_cues if b.id == cue_id), None)
    if not cue:
        raise HTTPException(status_code=404, detail="B-roll cue tidak ditemukan.")

    spawn_background_task(run_generate_broll_cue(project_id, clip_id, cue_id))
    return {"started": True, "cue_id": cue_id}


@app.post("/api/projects/{project_id}/clips/{clip_id}/broll/{cue_id}/upload")
async def upload_broll_image_endpoint(
    project_id: str,
    clip_id: str,
    cue_id: str,
    file: UploadFile = File(...),
):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    cue = next((b for b in clip.broll_cues if b.id == cue_id), None)
    if not cue:
        raise HTTPException(status_code=404, detail="B-roll cue tidak ditemukan.")

    pdir = project_dir(project_id)
    rel_name = f"broll/{clip_id}_{cue_id}_custom.png"
    dest_path = pdir / rel_name
    raw = await file.read()
    try:
        await asyncio.to_thread(_save_broll_upload_png, raw, dest_path)
    except Exception:
        raise HTTPException(status_code=400, detail="Format gambar B-roll tidak valid.")

    saved_cue: list[BrollCue] = []

    def _update_cue(latest: Project) -> None:
        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
        b_latest = next((b for b in c_latest.broll_cues if b.id == cue_id), None) if c_latest else None
        if not b_latest:
            raise HTTPException(status_code=404, detail="B-roll cue tidak ditemukan.")
        b_latest.image_filename = rel_name
        b_latest.video_filename = None
        b_latest.status = "ready"
        b_latest.error = None
        saved_cue.append(b_latest)

    mutate_project(project_id, _update_cue)
    events.publish("project_updated", {"project_id": project_id, "clip_id": clip_id, "cue_id": cue_id, "kind": "broll"})
    return saved_cue[0]


@app.post("/api/projects/{project_id}/clips/{clip_id}/render")
async def render_clip_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    spawn_background_task(run_render_clip(project_id, clip_id))
    return {"started": True, "clip_id": clip_id}


@app.delete("/api/projects/{project_id}/clips/{clip_id}/render")
def delete_clip_render_endpoint(
    project_id: str,
    clip_id: str,
    scope: Literal["main", "ab", "multi_ratio", "all"] = "all",
    filename: Optional[str] = None,
):
    freed_bytes = 0
    removed_files = 0
    saved_clip: list[ClipItem] = []
    exports_dir = project_dir(project_id) / "exports"

    def _delete_render(proj: Project) -> None:
        nonlocal freed_bytes, removed_files
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        if clip.render_status == "rendering":
            raise HTTPException(
                status_code=409,
                detail="Klip sedang dirender. Tunggu hingga selesai sebelum menghapus hasil render.",
            )
        freed_bytes, removed_files = _delete_clip_render_files(
            exports_dir,
            clip,
            scope=scope,
            filename=filename,
        )
        saved_clip.append(clip)

    updated_proj = mutate_project(project_id, _delete_render)
    if not updated_proj or not saved_clip:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    events.publish(
        "clip_updated",
        {
            "project_id": project_id,
            "clip_id": clip_id,
            "kind": "delete_render",
            "scope": scope,
            "freed_bytes": freed_bytes,
            "removed_files": removed_files,
        },
    )
    return {
        "freed_bytes": freed_bytes,
        "removed_files": removed_files,
        "clip": saved_clip[0].model_dump(),
    }


@app.post("/api/projects/{project_id}/clips/{clip_id}/detect-fillers")
def detect_clip_fillers_endpoint(
    project_id: str,
    clip_id: str,
    req: Optional[DetectFillersRequest] = Body(default=None),
    apply: Optional[bool] = None,
):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    should_apply = bool(apply) if apply is not None else bool(req.apply if req is not None else False)
    fillers = text_edit.detect_filler_word_ranges(proj.transcript, clip.start_time, clip.end_time)
    clip_dur = max(0.0, float(clip.end_time) - float(clip.start_time))

    updated_clip: ClipItem = clip
    if should_apply:
        saved_holder: list[ClipItem] = []

        def _apply_fillers(latest: Project) -> None:
            c_latest = next((c for c in latest.clips if c.id == clip_id), None)
            if not c_latest:
                raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
            manual_cuts = [r for r in c_latest.excluded_word_ranges if r.reason == "manual"]
            combined = sorted([*manual_cuts, *fillers], key=lambda r: (r.start, r.end))
            c_latest.excluded_word_ranges = combined
            c_latest.style.auto_remove_fillers = True
            saved_holder.append(c_latest)

        mutate_project(project_id, _apply_fillers)
        if saved_holder:
            updated_clip = saved_holder[0]
        events.publish("clip_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "word_cuts"})
        current_excluded = updated_clip.excluded_word_ranges
        ranges_for_trim = current_excluded
    else:
        current_excluded = clip.excluded_word_ranges
        manual_cuts = [r for r in current_excluded if r.reason == "manual"]
        ranges_for_trim = [*manual_cuts, *fillers]

    merged_tuples = text_edit.merge_excluded_ranges(ranges_for_trim, clip_dur)
    trimmed_seconds = round(sum(max(0.0, e - s) for s, e in merged_tuples), 2)
    return {
        "filler_ranges": [r.model_dump() for r in fillers],
        "excluded_word_ranges": [r.model_dump() for r in current_excluded],
        "trimmed_seconds": trimmed_seconds,
        "clip": updated_clip.model_dump(),
    }


@app.patch("/api/projects/{project_id}/clips/{clip_id}/word-cuts")
def update_clip_word_cuts_endpoint(project_id: str, clip_id: str, req: WordCutsUpdateRequest):
    saved_clip: list[ClipItem] = []

    def _update_cuts(proj: Project) -> None:
        clip = next((c for c in proj.clips if c.id == clip_id), None)
        if not clip:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        clip_dur = max(0.0, float(clip.end_time) - float(clip.start_time))
        cleaned: list[WordCutRange] = []
        for r in req.excluded_word_ranges:
            s = max(0.0, min(clip_dur, float(r.start))) if clip_dur > 0 else max(0.0, float(r.start))
            e = max(0.0, min(clip_dur, float(r.end))) if clip_dur > 0 else max(0.0, float(r.end))
            if e > s:
                cleaned.append(
                    WordCutRange(
                        start=round(s, 3),
                        end=round(e, 3),
                        reason=r.reason,
                        text=r.text,
                    )
                )
        cleaned.sort(key=lambda item: (item.start, item.end))
        clip.excluded_word_ranges = cleaned
        if req.auto_remove_fillers is not None:
            clip.style.auto_remove_fillers = req.auto_remove_fillers
        saved_clip.append(clip)

    proj = mutate_project(project_id, _update_cuts)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    events.publish("clip_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "word_cuts"})
    return saved_clip[0]


@app.post("/api/projects/{project_id}/clips/{clip_id}/render-ab-hooks")
async def render_ab_hooks_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    if not proj.video_filename:
        raise HTTPException(status_code=400, detail="File video sumber proyek belum tersedia.")
    spawn_background_task(run_render_ab_hooks(project_id, clip_id))
    return {"status": "rendering", "clip_id": clip_id}


@app.get("/api/projects/{project_id}/clips/{clip_id}/ab/{filename:path}")
def serve_ab_hook_video_endpoint(project_id: str, clip_id: str, filename: str):
    projects_root = PROJECTS_DIR.resolve()
    proj_base = (projects_root / project_id).resolve()
    if not proj_base.is_relative_to(projects_root) or proj_base == projects_root:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    rel_name = filename[len("exports/") :] if filename.startswith("exports/") else filename
    if not rel_name or rel_name.startswith(("/", "\\")) or "\\" in rel_name or ".." in Path(rel_name).parts:
        raise HTTPException(status_code=400, detail="Path file tidak valid.")

    exports_dir = (proj_base / "exports").resolve()
    target = (exports_dir / rel_name).resolve()
    if not target.is_relative_to(exports_dir) or target == exports_dir or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File A/B hook tidak ditemukan.")
    return FileResponse(path=target, media_type="video/mp4")


@app.post("/api/projects/{project_id}/clips/{clip_id}/render-multi-ratio")
async def render_multi_ratio_endpoint(
    project_id: str,
    clip_id: str,
    req: RenderMultiRatioRequest = Body(default_factory=RenderMultiRatioRequest),
):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
    if not proj.video_filename:
        raise HTTPException(status_code=400, detail="File video sumber proyek belum tersedia.")
    ratios = list(dict.fromkeys(req.ratios))
    if not ratios:
        raise HTTPException(status_code=400, detail="Pilih minimal satu rasio aspek untuk di-render.")
    spawn_background_task(run_render_multi_ratio(project_id, clip_id, ratios))
    return {"status": "rendering", "clip_id": clip_id, "ratios": ratios}


@app.get("/api/projects/{project_id}/clips/{clip_id}/ratio/{filename:path}")
def serve_multi_ratio_video_endpoint(project_id: str, clip_id: str, filename: str):
    projects_root = PROJECTS_DIR.resolve()
    proj_base = (projects_root / project_id).resolve()
    if not proj_base.is_relative_to(projects_root) or proj_base == projects_root:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")

    rel_name = filename[len("exports/") :] if filename.startswith("exports/") else filename
    if not rel_name or rel_name.startswith(("/", "\\")) or "\\" in rel_name or ".." in Path(rel_name).parts:
        raise HTTPException(status_code=400, detail="Path file tidak valid.")

    exports_dir = (proj_base / "exports").resolve()
    target = (exports_dir / rel_name).resolve()
    if not target.is_relative_to(exports_dir) or target == exports_dir or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File hasil render multi-rasio tidak ditemukan.")
    return FileResponse(path=target, media_type="video/mp4")


@app.post("/api/projects/{project_id}/clips/{clip_id}/generate-dub")
async def generate_clip_dub_endpoint(project_id: str, clip_id: str, req: GenerateDubRequest):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    settings = load_settings()
    clip_for_dub = clip
    newly_translated = None

    if not clip.translated_captions or clip.style.subtitle_translate_lang != req.target_lang:
        try:
            translated = await translate_clip_transcript(
                proj.transcript,
                clip.start_time,
                clip.end_time,
                req.target_lang,
                settings,
            )
            if translated:
                newly_translated = translated
                clip_for_dub = clip.model_copy(deep=True)
                clip_for_dub.translated_captions = translated
        except Exception:
            # Non-fatal: continue dubbing with existing translated_captions or transcript
            pass

    try:
        result = await asyncio.to_thread(
            dubbing.generate_clip_dub,
            proj,
            clip_for_dub,
            req.target_lang,
            settings,
            req.voice,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Gagal membuat audio dubbing AI: {exc}")

    saved_clip: list[ClipItem] = []

    def _save_dub(latest: Project) -> None:
        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
        if not c_latest:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        c_latest.dub_audio_filename = result["filename"]
        c_latest.style.dub_enabled = True
        c_latest.style.dub_language = req.target_lang
        c_latest.style.dub_voice = req.voice
        c_latest.style.dub_mix_mode = req.mix_mode
        if newly_translated is not None:
            c_latest.translated_captions = newly_translated
        saved_clip.append(c_latest)

    updated_proj = mutate_project(project_id, _save_dub)
    if not updated_proj or not saved_clip:
        raise HTTPException(status_code=404, detail="Proyek atau klip tidak ditemukan.")

    events.publish(
        "clip_updated",
        {
            "project_id": project_id,
            "clip_id": clip_id,
            "kind": "dub",
            "filename": result["filename"],
            "language": req.target_lang,
        },
    )
    return {
        "filename": result["filename"],
        "engine": result["engine"],
        "segments_count": result["segments_count"],
        "duration": result["duration"],
        "clip": saved_clip[0].model_dump(),
    }


@app.post("/api/projects/{project_id}/re-diarize")
async def re_diarize_project_endpoint(project_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    if not proj.transcript:
        raise HTTPException(status_code=400, detail="Transkrip belum tersedia untuk diarization ulang.")
    try:
        return await run_re_diarize_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Gagal menjalankan diarization ulang: {exc}")


@app.post("/api/projects/{project_id}/clips/{clip_id}/suggest-cold-open")
async def suggest_cold_open_endpoint(project_id: str, clip_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    settings = load_settings()
    start_off, end_off = await asyncio.to_thread(
        suggest_cold_open_window,
        proj.transcript,
        clip.start_time,
        clip.end_time,
        settings,
    )
    cold_start = round(max(0.0, float(start_off)), 2)
    cold_dur = round(max(0.5, float(end_off) - float(start_off)), 2)

    saved_clip: list[ClipItem] = []

    def _save_cold_open(latest: Project) -> None:
        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
        if not c_latest:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        c_latest.style.cold_open_start = cold_start
        c_latest.style.cold_open_duration = cold_dur
        c_latest.style.cold_open_enabled = True
        saved_clip.append(c_latest)

    updated_proj = mutate_project(project_id, _save_cold_open)
    if not updated_proj or not saved_clip:
        raise HTTPException(status_code=404, detail="Proyek atau klip tidak ditemukan.")
    events.publish("clip_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "cold_open"})
    return {
        "cold_open_start": cold_start,
        "cold_open_duration": cold_dur,
        "clip": saved_clip[0].model_dump(),
    }


@app.post("/api/projects/{project_id}/search-clips")
async def search_clips_endpoint(project_id: str, req: ClipSearchRequest):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    if not proj.transcript:
        raise HTTPException(status_code=400, detail="Transkrip belum tersedia untuk pencarian momen.")
    query = req.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Kata kunci pencarian tidak boleh kosong.")

    settings = load_settings()
    results = await search_moments_by_prompt(
        proj.transcript,
        proj.duration,
        query,
        settings,
        proj.context_brief,
        req.max_results,
    )

    added: list[ClipItem] = []
    if req.auto_add and results:
        def _append_found(latest: Project) -> None:
            default_source = f"{latest.title} ({latest.source_url})" if latest.source_url else latest.title
            for item in results:
                s_t = round(max(0.0, float(item.get("start_time", 0.0))), 2)
                e_t = round(max(s_t + 1.0, float(item.get("end_time", s_t + 15.0))), 2)
                if latest.duration > 0:
                    e_t = min(e_t, latest.duration)
                    s_t = min(s_t, max(0.0, e_t - 1.0))
                new_clip = ClipItem(
                    id=uuid.uuid4().hex[:8],
                    title=str(item.get("title") or query)[:100],
                    start_time=round(s_t, 2),
                    end_time=round(e_t, 2),
                    viral_score=int(item.get("viral_score", 80)),
                    viral_reason=str(item.get("viral_reason") or item.get("match_reason") or ""),
                    hook_text=str(item.get("hook_text") or ""),
                    hook_subtext=str(item.get("hook_subtext") or ""),
                    hook_variants=list(item.get("hook_variants") or []),
                    source_credit=default_source,
                    style=ClipStyle(),
                )
                latest.clips.append(new_clip)
                added.append(new_clip)

        mutate_project(project_id, _append_found)
        events.publish(
            "project_updated",
            {"project_id": project_id, "kind": "search_clips", "added_count": len(added)},
        )

    return {
        "query": req.query,
        "results": results,
        "added_clips": [c.model_dump() for c in added],
    }


@app.post("/api/projects/{project_id}/clips/{clip_id}/translate")
async def translate_clip_endpoint(project_id: str, clip_id: str, req: TranslateClipRequest):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")

    settings = load_settings()
    translated_lines = await translate_clip_transcript(
        proj.transcript,
        clip.start_time,
        clip.end_time,
        req.target_lang,
        settings,
    )

    saved_clip: list[ClipItem] = []

    def _save_translation(latest: Project) -> None:
        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
        if not c_latest:
            raise HTTPException(status_code=404, detail="Klip tidak ditemukan.")
        c_latest.translated_captions = translated_lines
        c_latest.style.subtitle_translate_lang = req.target_lang
        c_latest.style.subtitle_bilingual = req.bilingual
        saved_clip.append(c_latest)

    updated_proj = mutate_project(project_id, _save_translation)
    if not updated_proj or not saved_clip:
        raise HTTPException(status_code=404, detail="Proyek atau klip tidak ditemukan.")
    events.publish("clip_updated", {"project_id": project_id, "clip_id": clip_id, "kind": "translate"})
    return saved_clip[0]


@app.get("/api/projects/{project_id}/repurpose")
def get_repurpose_kit_endpoint(project_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return {"repurpose_kit": proj.repurpose_kit.model_dump() if proj.repurpose_kit else None}


@app.post("/api/projects/{project_id}/repurpose")
async def generate_repurpose_kit_endpoint(project_id: str):
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    if not proj.transcript:
        raise HTTPException(status_code=400, detail="Transkrip belum tersedia untuk membuat Repurpose Kit.")

    settings = load_settings()
    kit = await generate_repurpose_kit(
        proj.transcript,
        proj.duration,
        proj.title,
        settings,
        proj.context_brief,
    )

    def _save_kit(latest: Project) -> None:
        latest.repurpose_kit = kit

    mutate_project(project_id, _save_kit)
    events.publish("project_updated", {"project_id": project_id, "kind": "repurpose"})
    return {"repurpose_kit": kit.model_dump()}


@app.get("/api/autopilot/queue")
def list_autopilot_queue_endpoint():
    settings = load_settings()
    return {
        "jobs": [j.model_dump() for j in autopilot_manager.list_jobs()],
        "watch_folder_enabled": settings.watch_folder_enabled,
        "watch_folder_path": settings.watch_folder_path,
    }


@app.post("/api/autopilot/queue")
async def enqueue_autopilot_jobs_endpoint(req: EnqueueBatchJobsRequest):
    added = autopilot_manager.enqueue_jobs(req.items)
    autopilot_manager.set_run_job_callback(run_autopilot_job)
    autopilot_manager.start_worker()
    return {"jobs": [j.model_dump() for j in added]}


@app.post("/api/autopilot/queue/clear")
def clear_autopilot_queue_endpoint():
    count = autopilot_manager.clear_finished_jobs()
    return {"removed": count}


@app.delete("/api/autopilot/queue/{job_id}")
def delete_autopilot_job_endpoint(job_id: str):
    ok = autopilot_manager.cancel_or_delete_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Job Auto-Pilot tidak ditemukan.")
    return {"deleted": True}


@app.post("/api/autopilot/watch-folder/scan")
async def scan_watch_folder_endpoint():
    added = await asyncio.to_thread(autopilot_manager.scan_watch_folder_once)
    if added:
        autopilot_manager.set_run_job_callback(run_autopilot_job)
        autopilot_manager.start_worker()
    return {"enqueued": len(added), "jobs": [j.model_dump() for j in added]}


@app.get("/api/calendar")
def list_calendar_posts_endpoint():
    return list_scheduled_posts()


@app.get("/api/calendar/export-csv")
def export_calendar_csv_endpoint(format: Literal["buffer", "metricool"] = "buffer"):
    posts = list_scheduled_posts()
    csv_text = export_calendar_csv(posts, format_type=format)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="klipdesk-calendar-{format}.csv"'},
    )


@app.post("/api/calendar")
def create_calendar_post_endpoint(req: CreateScheduledPostRequest):
    proj = get_project(req.project_id)
    clip = next((c for c in proj.clips if c.id == req.clip_id), None) if proj else None

    title = (req.title or "").strip()
    caption = (req.caption or "").strip()
    hashtags = list(req.hashtags or [])

    if clip is not None:
        if not title:
            title = clip.title or clip.hook_text or f"Klip {clip.id}"
        if not caption:
            plat_map = {
                "tiktok": "tiktok",
                "instagram_reels": "reels",
                "facebook_reels": "reels",
                "youtube_shorts": "shorts",
            }
            plat_key = plat_map.get(req.platform, "tiktok")
            plat_text = (clip.platform_copy or {}).get(plat_key, "") if isinstance(clip.platform_copy, dict) else ""
            caption = (plat_text or "").strip() or clip.social_caption or clip.hook_text or title
        if not hashtags and clip.hashtags:
            hashtags = list(clip.hashtags)

    if not title:
        title = f"Klip {req.clip_id}"

    now = utc_now_iso()
    post = ScheduledPost(
        id=uuid.uuid4().hex[:10],
        project_id=req.project_id,
        clip_id=req.clip_id,
        platform=req.platform,
        scheduled_at=req.scheduled_at,
        title=title,
        caption=caption,
        hashtags=hashtags,
        status="scheduled",
        tiktok_privacy_level=req.tiktok_privacy_level,
        tiktok_allow_comment=req.tiktok_allow_comment,
        tiktok_allow_duet=req.tiktok_allow_duet,
        tiktok_allow_stitch=req.tiktok_allow_stitch,
        tiktok_music_consent=req.tiktok_music_consent,
        created_at=now,
        updated_at=now,
    )
    saved = save_scheduled_post(post)
    events.publish("calendar_updated", {"post_id": saved.id, "action": "created"})
    return saved


@app.patch("/api/calendar/{post_id}")
def update_calendar_post_endpoint(post_id: str, req: UpdateScheduledPostRequest):
    post = get_scheduled_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Jadwal post tidak ditemukan.")

    for field_name in req.model_fields_set:
        val = getattr(req, field_name)
        if val is not None:
            setattr(post, field_name, val)

    saved = save_scheduled_post(post)
    events.publish("calendar_updated", {"post_id": saved.id, "action": "updated"})
    return saved


@app.delete("/api/calendar/{post_id}")
def delete_calendar_post_endpoint(post_id: str):
    ok = delete_scheduled_post(post_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Jadwal post tidak ditemukan.")
    events.publish("calendar_updated", {"post_id": post_id, "action": "deleted"})
    return {"deleted": True}


@app.post("/api/calendar/{post_id}/publish")
async def publish_calendar_post_endpoint(post_id: str):
    post = get_scheduled_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Jadwal post tidak ditemukan.")
    proj = get_project(post.project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek terkait tidak ditemukan.")
    clip = next((c for c in proj.clips if c.id == post.clip_id), None)
    if not clip:
        raise HTTPException(status_code=404, detail="Klip terkait tidak ditemukan.")
    if not clip.render_output:
        raise HTTPException(
            status_code=400,
            detail="Klip belum di-render. Render klip terlebih dahulu sebelum mempublikasikan.",
        )

    pdir = project_dir(post.project_id).resolve()
    video_path = (pdir / clip.render_output).resolve()
    if not video_path.is_relative_to(pdir) or not video_path.is_file():
        raise HTTPException(
            status_code=400,
            detail="File video hasil render tidak ditemukan di disk. Silakan render ulang klip.",
        )

    cover_path: Optional[Path] = None
    if clip.cover_filename:
        cand_cover = (pdir / clip.cover_filename).resolve()
        if cand_cover.is_relative_to(pdir) and cand_cover.is_file():
            cover_path = cand_cover

    settings = load_settings()
    updated = await publish_scheduled_post(post, video_path, cover_path, settings)
    saved = save_scheduled_post(updated)
    events.publish("calendar_updated", {"post_id": saved.id, "action": "published", "status": saved.status})
    return saved


@app.post("/api/calendar/{post_id}/tiktok-status")
async def fetch_calendar_post_tiktok_status_endpoint(post_id: str):
    post = get_scheduled_post(post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Jadwal post tidak ditemukan.")
    if not post.tiktok_publish_id:
        raise HTTPException(
            status_code=400,
            detail="Jadwal post ini belum memiliki TikTok publish_id (belum dipublish ke TikTok).",
        )
    try:
        status_info = await publisher.fetch_tiktok_publish_status(
            post.tiktok_publish_id,
            load_settings(),
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    post.tiktok_publish_status = status_info["status"]
    saved = save_scheduled_post(post)
    events.publish(
        "calendar_updated",
        {
            "post_id": saved.id,
            "action": "tiktok_status",
            "tiktok_publish_status": saved.tiktok_publish_status,
        },
    )
    return {"post": saved.model_dump(), "tiktok_status": status_info}


@app.post("/api/watermarks/upload")
async def upload_watermark_logo_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File logo belum dipilih.")
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="File logo kosong.")

    fname = f"wm_{uuid.uuid4().hex[:10]}.png"
    dest = WATERMARKS_DIR / fname
    try:
        width, height = await asyncio.to_thread(_save_watermark_upload_png, raw, dest)
    except Exception:
        raise HTTPException(status_code=400, detail="Format gambar logo tidak valid. Gunakan PNG, JPG, atau WebM/WebP.")

    return {"filename": fname, "width": width, "height": height}


@app.get("/api/watermarks/{filename}")
def serve_watermark_logo_endpoint(filename: str):
    base = WATERMARKS_DIR.resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File watermark tidak ditemukan.")
    return FileResponse(path=target)


@app.get("/api/bgm")
def list_bgm_endpoint():
    BGM_DIR.mkdir(parents=True, exist_ok=True)
    items: list[dict] = []
    for entry in BGM_DIR.iterdir():
        if not entry.is_file() or entry.suffix.lower() not in _ALLOWED_BGM_EXTS:
            continue
        try:
            st = entry.stat()
            items.append(
                {
                    "filename": entry.name,
                    "size_bytes": st.st_size,
                    "_mtime": st.st_mtime,
                }
            )
        except OSError:
            continue
    items.sort(key=lambda x: x["_mtime"], reverse=True)
    return [{"filename": x["filename"], "size_bytes": x["size_bytes"]} for x in items]


@app.post("/api/bgm/upload")
async def upload_bgm_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File audio BGM belum dipilih.")
    ext = Path(file.filename).suffix.lower()
    if ext not in _ALLOWED_BGM_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Format BGM tidak didukung. Gunakan MP3, WAV, M4A, AAC, atau OGG.",
        )

    BGM_DIR.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename_stem(Path(file.filename).stem, fallback="bgm")
    fname = f"{stem}_{uuid.uuid4().hex[:6]}{ext}"
    dest = BGM_DIR / fname

    total_written = 0
    out = await asyncio.to_thread(dest.open, "wb")
    try:
        while chunk := await file.read(1024 * 1024):
            total_written += len(chunk)
            await asyncio.to_thread(out.write, chunk)
    finally:
        await asyncio.to_thread(out.close)

    if total_written == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="File audio BGM kosong.")

    return {"filename": fname, "size_bytes": total_written}


@app.post("/api/bgm/import-path")
async def import_bgm_path_endpoint(req: ImportBgmPathRequest):
    src = Path(req.file_path).expanduser().resolve()
    if not src.exists() or not src.is_file():
        raise HTTPException(status_code=400, detail="File audio BGM lokal tidak ditemukan.")
    ext = src.suffix.lower()
    if ext not in _ALLOWED_BGM_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Format BGM tidak didukung. Gunakan MP3, WAV, M4A, AAC, atau OGG.",
        )

    BGM_DIR.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename_stem(src.stem, fallback="bgm")
    fname = f"{stem}_{uuid.uuid4().hex[:6]}{ext}"
    dest = BGM_DIR / fname
    await asyncio.to_thread(_link_or_copy_file, src, dest)
    return {"filename": fname, "size_bytes": dest.stat().st_size}


@app.delete("/api/bgm/{filename}")
def delete_bgm_endpoint(filename: str):
    base = BGM_DIR.resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File BGM tidak ditemukan.")
    target.unlink()
    return {"deleted": True, "filename": filename}


@app.get("/api/bgm/{filename}")
def serve_bgm_endpoint(filename: str):
    base = BGM_DIR.resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File BGM tidak ditemukan.")
    return FileResponse(path=target)


@app.get("/api/fonts", response_model=list[FontAssetItem])
def list_fonts_endpoint():
    fonts_dir = _get_fonts_dir()
    fonts_dir.mkdir(parents=True, exist_ok=True)
    items: list[FontAssetItem] = []
    for entry in sorted(fonts_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file() or entry.suffix.lower() not in _ALLOWED_FONT_EXTS:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        items.append(
            FontAssetItem(
                filename=entry.name,
                display_name=_font_display_name(entry.name),
                size_bytes=st.st_size,
            )
        )
    return items


@app.post("/api/fonts/upload", response_model=FontAssetItem)
async def upload_font_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File font belum dipilih.")
    ext = Path(file.filename).suffix.lower()
    if ext not in _ALLOWED_FONT_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Format font tidak didukung. Gunakan TTF, OTF, TTC, atau WOFF2.",
        )

    fonts_dir = _get_fonts_dir()
    fonts_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename_stem(Path(file.filename).stem, fallback="font")
    dest = fonts_dir / f"{stem}{ext}"
    while dest.exists():
        dest = fonts_dir / f"{stem}_{uuid.uuid4().hex[:6]}{ext}"

    total_written = 0
    out = await asyncio.to_thread(dest.open, "wb")
    try:
        while chunk := await file.read(1024 * 1024):
            total_written += len(chunk)
            if total_written > _MAX_FONT_BYTES:
                await asyncio.to_thread(out.close)
                _unlink_safe(dest)
                raise HTTPException(
                    status_code=400,
                    detail="Ukuran file font melebihi batas maksimum 15 MB.",
                )
            await asyncio.to_thread(out.write, chunk)
    except HTTPException:
        raise
    except Exception:
        await asyncio.to_thread(out.close)
        _unlink_safe(dest)
        raise
    else:
        await asyncio.to_thread(out.close)

    if total_written == 0:
        _unlink_safe(dest)
        raise HTTPException(status_code=400, detail="File font kosong.")

    if ext in _FONT_VALIDATE_PIL_EXTS:
        try:
            await asyncio.to_thread(_validate_font_file, dest)
        except Exception:
            _unlink_safe(dest)
            raise HTTPException(status_code=400, detail="File font tidak valid atau korup.")

    return FontAssetItem(
        filename=dest.name,
        display_name=_font_display_name(dest.name),
        size_bytes=total_written,
    )


@app.get("/api/fonts/{filename}")
def serve_font_endpoint(filename: str):
    base = _get_fonts_dir().resolve()
    if not filename or "/" in filename or "\\" in filename or ".." in Path(filename).parts:
        raise HTTPException(status_code=404, detail="File font tidak ditemukan.")
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File font tidak ditemukan.")
    media_type = _FONT_MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return FileResponse(path=target, media_type=media_type)


@app.delete("/api/fonts/{filename}")
def delete_font_endpoint(filename: str):
    base = _get_fonts_dir().resolve()
    if not filename or "/" in filename or "\\" in filename or ".." in Path(filename).parts:
        raise HTTPException(status_code=404, detail="File font tidak ditemukan.")
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File font tidak ditemukan.")
    target.unlink()
    return {"deleted": True}


@app.get("/api/bumpers", response_model=list[BumperAssetItem])
async def list_bumpers_endpoint():
    bumpers_dir = _get_bumpers_dir()
    bumpers_dir.mkdir(parents=True, exist_ok=True)
    items: list[BumperAssetItem] = []
    for entry in sorted(bumpers_dir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_file() or entry.suffix.lower() not in _ALLOWED_BUMPER_EXTS:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        duration, width, height = await asyncio.to_thread(_probe_bumper_meta, entry)
        items.append(
            BumperAssetItem(
                filename=entry.name,
                size_bytes=st.st_size,
                duration=duration,
                width=width,
                height=height,
            )
        )
    return items


@app.post("/api/bumpers/upload", response_model=BumperAssetItem)
async def upload_bumper_endpoint(file: UploadFile = File(...)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File video bumper belum dipilih.")
    ext = Path(file.filename).suffix.lower()
    if ext not in _ALLOWED_BUMPER_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Format video bumper tidak didukung. Gunakan MP4, MOV, atau WebM.",
        )

    bumpers_dir = _get_bumpers_dir()
    bumpers_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_filename_stem(Path(file.filename).stem, fallback="bumper")
    dest = bumpers_dir / f"{stem}{ext}"
    while dest.exists():
        dest = bumpers_dir / f"{stem}_{uuid.uuid4().hex[:6]}{ext}"

    total_written = 0
    out = await asyncio.to_thread(dest.open, "wb")
    try:
        while chunk := await file.read(1024 * 1024):
            total_written += len(chunk)
            if total_written > _MAX_BUMPER_BYTES:
                await asyncio.to_thread(out.close)
                _unlink_safe(dest)
                raise HTTPException(
                    status_code=400,
                    detail="Ukuran file video bumper melebihi batas maksimum 200 MB.",
                )
            await asyncio.to_thread(out.write, chunk)
    except HTTPException:
        raise
    except Exception:
        await asyncio.to_thread(out.close)
        _unlink_safe(dest)
        raise
    else:
        await asyncio.to_thread(out.close)

    if total_written == 0:
        _unlink_safe(dest)
        raise HTTPException(status_code=400, detail="File video bumper kosong.")

    duration, width, height = await asyncio.to_thread(_probe_bumper_meta, dest)
    if width <= 0 or height <= 0:
        _unlink_safe(dest)
        raise HTTPException(status_code=400, detail="File video bumper tidak valid.")

    return BumperAssetItem(
        filename=dest.name,
        size_bytes=total_written,
        duration=duration,
        width=width,
        height=height,
    )


@app.get("/api/bumpers/{filename}")
def serve_bumper_endpoint(filename: str):
    base = _get_bumpers_dir().resolve()
    if not filename or "/" in filename or "\\" in filename or ".." in Path(filename).parts:
        raise HTTPException(status_code=404, detail="File video bumper tidak ditemukan.")
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File video bumper tidak ditemukan.")
    media_type = _BUMPER_MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
    return FileResponse(path=target, media_type=media_type)


@app.delete("/api/bumpers/{filename}")
def delete_bumper_endpoint(filename: str):
    base = _get_bumpers_dir().resolve()
    if not filename or "/" in filename or "\\" in filename or ".." in Path(filename).parts:
        raise HTTPException(status_code=404, detail="File video bumper tidak ditemukan.")
    target = (base / filename).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File video bumper tidak ditemukan.")
    target.unlink()
    return {"deleted": True}


@app.get("/api/oauth/status", response_model=list[OAuthConnectionStatus])
def oauth_status_endpoint():
    return oauth.get_oauth_statuses(load_settings())


@app.get("/api/oauth/tiktok/creator-info", response_model=TikTokCreatorInfo)
async def oauth_tiktok_creator_info_endpoint():
    return await publisher.fetch_tiktok_creator_info(load_settings())


@app.post("/api/oauth/{provider}/start")
def oauth_start_endpoint(provider: OAuthProvider, request: Request):
    if provider in ("instagram", "facebook"):
        redirect_uri = (
            os.getenv("KLIPDESK_META_REDIRECT_URI", "").strip()
            or os.getenv("KLIPDESK_INSTAGRAM_REDIRECT_URI", "").strip()
            or "https://andiii-sa.github.io/klipdesk/oauth-callback.html"
        )
    else:
        redirect_uri = f"{str(request.base_url).rstrip('/')}/api/oauth/{provider}/callback"
    try:
        result = oauth.create_auth_url(provider, load_settings(), redirect_uri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "auth_url": result["auth_url"],
        "state": result["state"],
        "redirect_uri": result["redirect_uri"],
    }


@app.get("/api/oauth/{provider}/callback", response_class=HTMLResponse)
async def oauth_callback_endpoint(
    provider: OAuthProvider,
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    error_description: Optional[str] = None,
):
    provider_label = _OAUTH_PROVIDER_LABELS.get(provider, provider.title())
    if error:
        err_msg = (error_description or error).strip() or "Otorisasi dibatalkan oleh pengguna."
        return HTMLResponse(
            content=_render_oauth_callback_html(
                success=False,
                provider_label=provider_label,
                title=f"Gagal menghubungkan {provider_label}",
                message=err_msg,
            ),
            status_code=400,
        )

    if not code or not state:
        return HTMLResponse(
            content=_render_oauth_callback_html(
                success=False,
                provider_label=provider_label,
                title=f"Gagal menghubungkan {provider_label}",
                message="Parameter otorisasi OAuth tidak lengkap (code atau state tidak ditemukan).",
            ),
            status_code=400,
        )

    redirect_uri = f"{str(request.base_url).rstrip('/')}/api/oauth/{provider}/callback"
    try:
        status = await oauth.exchange_code_for_token(
            provider,
            code,
            state,
            load_settings(),
            redirect_uri,
        )
    except Exception as exc:
        return HTMLResponse(
            content=_render_oauth_callback_html(
                success=False,
                provider_label=provider_label,
                title=f"Gagal menghubungkan {provider_label}",
                message=str(exc) or "Penukaran token OAuth gagal.",
            ),
            status_code=400,
        )

    events.publish("oauth_updated", {"provider": provider, "connected": True})
    return HTMLResponse(
        content=_render_oauth_callback_html(
            success=True,
            provider_label=provider_label,
            title=f"{provider_label} Terhubung",
            message="Berhasil terhubung ke KlipDesk! Anda boleh menutup tab ini dan kembali ke aplikasi.",
            account_name=status.account_name,
        ),
        status_code=200,
    )


@app.post("/api/oauth/{provider}/disconnect")
def oauth_disconnect_endpoint(provider: OAuthProvider):
    oauth.disconnect_provider(provider)
    events.publish("oauth_updated", {"provider": provider, "connected": False})
    return {"disconnected": True, "provider": provider}


@app.post("/api/projects/{project_id}/apply-watermark")
def apply_watermark_to_project_endpoint(project_id: str, watermark: WatermarkConfig):
    def _apply_wm(proj: Project) -> None:
        for clip in proj.clips:
            clip.style.watermark = watermark.model_copy(deep=True)

    proj = mutate_project(project_id, _apply_wm)
    if not proj:
        raise HTTPException(status_code=404, detail="Proyek tidak ditemukan.")
    return {"updated": len(proj.clips), "project": proj}


@app.get("/api/media/{project_id}/{asset_path:path}")
def serve_media_endpoint(project_id: str, asset_path: str):
    projects_root = PROJECTS_DIR.resolve()
    base = (projects_root / project_id).resolve()
    if not base.is_relative_to(projects_root) or base == projects_root:
        raise HTTPException(status_code=404, detail="File media tidak ditemukan.")
    target = (base / asset_path).resolve()
    if not target.is_relative_to(base) or target == base or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File media tidak ditemukan.")
    return FileResponse(path=target)
from app.services import viral_radar
from app.store import get_store_connection
viral_radar.init(get_store_connection())
class RadarRequest(BaseModel):
    name: str = "Podcast Indonesia"
    sources: dict = {"keywords": ["podcast"], "region_code": "ID", "language_code": "id"}
    filters: dict = {"published_within_hours": 168, "min_duration_seconds": 300, "max_results": 50}
@app.get("/api/viral-radars")
async def list_viral_radars(): return viral_radar.list_radars(get_store_connection())
@app.post("/api/viral-radars")
async def create_viral_radar(req: RadarRequest): return {"id": viral_radar.create_radar(get_store_connection(), req.model_dump())}
@app.post("/api/viral-radars/{radar_id}/refresh")
async def refresh_viral_radar(radar_id: str):
    encrypted = getattr(load_settings(), "youtube_data_api_key_encrypted", "")
    if not encrypted:
        raise HTTPException(status_code=400, detail="YouTube Data API key belum dikonfigurasi.")
    raise HTTPException(status_code=503, detail="Electron safeStorage bridge required; key is never stored plaintext.")
    try: return await viral_radar.refresh(get_store_connection(), radar_id, key)
    except RuntimeError as exc: raise HTTPException(status_code=429, detail=str(exc)) from exc
    except Exception as exc: raise HTTPException(status_code=502, detail="Refresh YouTube gagal; data cache tetap tersedia.") from exc
@app.get("/api/viral-radars/{radar_id}/videos")
async def viral_videos(radar_id: str, sort: str = "momentum"): return viral_radar.list_videos(get_store_connection(), radar_id, sort)
@app.post("/api/viral-radars/{radar_id}/candidates")
async def persist_viral_candidates(radar_id: str, payload: list[dict]):
    viral_radar.persist_candidates(get_store_connection(), radar_id, payload); return {"count": min(len(payload),50)}
@app.patch("/api/viral-radars/{radar_id}/videos/{video_id}")
async def flag_viral_video(radar_id: str, video_id: str, payload: dict):
    field = "is_bookmarked" if payload.get("bookmark") is not None else "is_dismissed"
    viral_radar.set_flag(get_store_connection(), radar_id, video_id, field, payload.get("bookmark", payload.get("dismiss", False)))
    return {"ok": True}
@app.delete("/api/viral-radars/{radar_id}/history")
async def clear_viral_history(radar_id: str): viral_radar.delete_history(get_store_connection(), radar_id); return {"ok": True}

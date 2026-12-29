from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.config import BGM_DIR, BRAND_KITS_PATH, DATA_DIR, DB_PATH, PROJECTS_DIR, WATERMARKS_DIR
from app.models import (
    BatchJobItem,
    BrandKit,
    ContextBrief,
    Project,
    ProjectSummary,
    RepurposeKit,
    ScheduledPost,
    TranscriptSegment,
)

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None
_conn_db_path: Optional[Path] = None
_blob_hashes: dict[str, str] = {}

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_url TEXT,
    status TEXT NOT NULL,
    stage_message TEXT NOT NULL DEFAULT '',
    progress INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    duration REAL NOT NULL DEFAULT 0.0,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    language TEXT,
    video_filename TEXT,
    audio_filename TEXT,
    thumbnail_filename TEXT,
    clip_count INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_projects_created_at ON projects(created_at DESC);

CREATE TABLE IF NOT EXISTS scheduled_posts (
    id TEXT PRIMARY KEY,
    scheduled_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'scheduled',
    data_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scheduled_posts_at ON scheduled_posts(scheduled_at ASC);

CREATE TABLE IF NOT EXISTS batch_jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'queued',
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_batch_jobs_created ON batch_jobs(created_at ASC);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def project_dir(project_id: str) -> Path:
    return PROJECTS_DIR / project_id


def project_json_path(project_id: str) -> Path:
    return project_dir(project_id) / "project.json"


def transcript_json_path(project_id: str) -> Path:
    return project_dir(project_id) / "transcript.json"


def tracks_dir_path(project_id: str) -> Path:
    return project_dir(project_id) / "tracks"


def track_json_path(project_id: str, clip_id: str) -> Path:
    return tracks_dir_path(project_id) / f"{clip_id}.json"


def _atomic_write_text(path: Path, content: str, cache_key: Optional[str] = None) -> None:
    if cache_key is not None:
        digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
        if _blob_hashes.get(cache_key) == digest and path.exists():
            return
    else:
        digest = ""

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)
    if cache_key is not None:
        _blob_hashes[cache_key] = digest


def _clear_blob_cache_for_project(project_id: str) -> None:
    prefix = f"{project_id}:"
    for key in [k for k in _blob_hashes if k.startswith(prefix)]:
        _blob_hashes.pop(key, None)


def _save_project_locked(
    conn: sqlite3.Connection,
    project: Project,
    touch_updated_at: bool = True,
) -> Project:
    pdir = project_dir(project.id)
    pdir.mkdir(parents=True, exist_ok=True)
    if touch_updated_at:
        project.updated_at = utc_now_iso()

    # 1. Persist transcript blob separately on disk
    t_path = transcript_json_path(project.id)
    t_payload = json.dumps(
        [seg.model_dump() for seg in project.transcript],
        ensure_ascii=False,
    )
    _atomic_write_text(t_path, t_payload, cache_key=f"{project.id}:transcript")

    # 2. Persist per-clip track_points blobs separately on disk
    tdir = tracks_dir_path(project.id)
    active_clip_ids: set[str] = set()
    for clip in project.clips:
        active_clip_ids.add(clip.id)
        tp_path = track_json_path(project.id, clip.id)
        cache_key = f"{project.id}:track:{clip.id}"
        if clip.track_points:
            tp_payload = json.dumps(
                [tp.model_dump() for tp in clip.track_points],
                ensure_ascii=False,
            )
            _atomic_write_text(tp_path, tp_payload, cache_key=cache_key)
        else:
            if tp_path.exists():
                tp_path.unlink(missing_ok=True)
            _blob_hashes.pop(cache_key, None)

    if tdir.exists():
        for existing in tdir.glob("*.json"):
            if existing.stem not in active_clip_ids:
                existing.unlink(missing_ok=True)
                _blob_hashes.pop(f"{project.id}:track:{existing.stem}", None)

    # 3. Persist lightweight metadata + clips (without heavy track_points) in SQLite
    meta = {
        "context_brief": project.context_brief.model_dump() if project.context_brief is not None else None,
        "repurpose_kit": project.repurpose_kit.model_dump() if project.repurpose_kit is not None else None,
        "clips": [clip.model_dump(exclude={"track_points"}) for clip in project.clips],
    }
    meta_json = json.dumps(meta, ensure_ascii=False)

    conn.execute(
        """
        INSERT OR REPLACE INTO projects (
            id, title, source_type, source_url, status, stage_message, progress, error,
            created_at, updated_at, duration, width, height, language,
            video_filename, audio_filename, thumbnail_filename, clip_count, meta_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            project.id,
            project.title,
            project.source_type,
            project.source_url,
            project.status,
            project.stage_message,
            int(project.progress),
            project.error,
            project.created_at,
            project.updated_at,
            float(project.duration),
            int(project.width),
            int(project.height),
            project.language,
            project.video_filename,
            project.audio_filename,
            project.thumbnail_filename,
            len(project.clips),
            meta_json,
        ),
    )
    conn.commit()
    return project


def _migrate_legacy_projects_locked(conn: sqlite3.Connection) -> int:
    """Auto-migrate any legacy data/projects/*/project.json not yet present in SQLite."""
    if not PROJECTS_DIR.exists():
        return 0

    existing_ids = {
        row[0] for row in conn.execute("SELECT id FROM projects").fetchall()
    }
    migrated = 0
    for child in PROJECTS_DIR.iterdir():
        if not child.is_dir():
            continue
        pfile = child / "project.json"
        if not pfile.exists():
            continue
        if child.name in existing_ids:
            continue
        try:
            raw = json.loads(pfile.read_text(encoding="utf-8"))
            proj = Project(**raw)
            if proj.id in existing_ids:
                continue
            _save_project_locked(conn, proj, touch_updated_at=False)
            existing_ids.add(proj.id)
            migrated += 1
        except Exception:
            continue
    return migrated


def _get_conn_locked() -> sqlite3.Connection:
    global _conn, _conn_db_path
    if _conn is not None and _conn_db_path == DB_PATH:
        return _conn

    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
        _conn = None

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.executescript(_SCHEMA_SQL)
    conn.commit()

    _conn = conn
    _conn_db_path = DB_PATH
    _migrate_legacy_projects_locked(conn)
    return conn
def get_store_connection() -> sqlite3.Connection:
    with _lock:
        return _get_conn_locked()


def init_db() -> None:
    """Explicitly initialize SQLite WAL database and auto-migrate legacy JSON projects."""
    with _lock:
        _get_conn_locked()


_init_db = init_db


def _load_project_from_row_locked(row: sqlite3.Row) -> Project:
    pid = str(row["id"])
    meta: dict[str, Any] = {}
    try:
        meta = json.loads(row["meta_json"] or "{}")
    except Exception:
        meta = {}

    # Load transcript from dedicated blob file
    transcript: list[TranscriptSegment] = []
    t_path = transcript_json_path(pid)
    if t_path.exists():
        try:
            raw_t = json.loads(t_path.read_text(encoding="utf-8"))
            if isinstance(raw_t, list):
                transcript = [TranscriptSegment(**seg) for seg in raw_t]
        except Exception:
            transcript = []

    # Rehydrate clips with their per-clip track_points blob
    raw_clips = meta.get("clips") or []
    clips_data: list[dict[str, Any]] = []
    for clip_dict in raw_clips:
        if not isinstance(clip_dict, dict):
            continue
        c_copy = dict(clip_dict)
        cid = str(c_copy.get("id") or "")
        if cid:
            tp_path = track_json_path(pid, cid)
            if tp_path.exists():
                try:
                    raw_tp = json.loads(tp_path.read_text(encoding="utf-8"))
                    if isinstance(raw_tp, list):
                        c_copy["track_points"] = raw_tp
                except Exception:
                    c_copy.setdefault("track_points", [])
            else:
                c_copy.setdefault("track_points", [])
        clips_data.append(c_copy)

    raw_brief = meta.get("context_brief")
    brief = ContextBrief(**raw_brief) if isinstance(raw_brief, dict) else None
    raw_repurpose = meta.get("repurpose_kit")
    repurpose = RepurposeKit(**raw_repurpose) if isinstance(raw_repurpose, dict) else None

    return Project(
        id=pid,
        title=row["title"],
        source_type=row["source_type"],
        source_url=row["source_url"],
        status=row["status"],
        stage_message=row["stage_message"] or "",
        progress=int(row["progress"] or 0),
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        duration=float(row["duration"] or 0.0),
        width=int(row["width"] or 0),
        height=int(row["height"] or 0),
        language=row["language"],
        video_filename=row["video_filename"],
        audio_filename=row["audio_filename"],
        thumbnail_filename=row["thumbnail_filename"],
        transcript=transcript,
        context_brief=brief,
        repurpose_kit=repurpose,
        clips=clips_data,
    )


def save_project(project: Project) -> Project:
    with _lock:
        conn = _get_conn_locked()
        return _save_project_locked(conn, project, touch_updated_at=True)


def get_project(project_id: str) -> Optional[Project]:
    with _lock:
        conn = _get_conn_locked()
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if row is not None:
            return _load_project_from_row_locked(row)

        # On-the-fly fallback migration if a legacy project.json appeared after startup
        legacy = project_json_path(project_id)
        if legacy.exists():
            try:
                proj = Project(**json.loads(legacy.read_text(encoding="utf-8")))
                _save_project_locked(conn, proj, touch_updated_at=False)
                return proj
            except Exception:
                return None
        return None


def mutate_project(project_id: str, fn: Callable[[Project], Any]) -> Optional[Project]:
    """Atomically read-modify-write a project inside `_lock` to prevent lost updates."""
    with _lock:
        proj = get_project(project_id)
        if not proj:
            return None
        fn(proj)
        return save_project(proj)


def list_projects() -> list[ProjectSummary]:
    with _lock:
        conn = _get_conn_locked()
        rows = conn.execute(
            """
            SELECT id, title, source_type, source_url, status, stage_message, progress, error,
                   created_at, updated_at, duration, width, height, language,
                   thumbnail_filename, clip_count
            FROM projects
            ORDER BY created_at DESC
            """
        ).fetchall()
        items: list[ProjectSummary] = []
        for row in rows:
            try:
                items.append(
                    ProjectSummary(
                        id=row["id"],
                        title=row["title"],
                        source_type=row["source_type"],
                        source_url=row["source_url"],
                        status=row["status"],
                        stage_message=row["stage_message"] or "",
                        progress=int(row["progress"] or 0),
                        error=row["error"],
                        created_at=row["created_at"],
                        updated_at=row["updated_at"],
                        duration=float(row["duration"] or 0.0),
                        width=int(row["width"] or 0),
                        height=int(row["height"] or 0),
                        language=row["language"],
                        thumbnail_filename=row["thumbnail_filename"],
                        clip_count=int(row["clip_count"] or 0),
                    )
                )
            except Exception:
                continue
        return items


def delete_project(project_id: str) -> bool:
    with _lock:
        conn = _get_conn_locked()
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        conn.commit()
        deleted_row = cur.rowcount > 0

        pdir = project_dir(project_id)
        existed_dir = pdir.exists()
        if existed_dir:
            shutil.rmtree(pdir, ignore_errors=True)
        _clear_blob_cache_for_project(project_id)
        return deleted_row or existed_dir


def _write_brand_kits_locked(kits: list[BrandKit]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = BRAND_KITS_PATH.with_suffix(".tmp")
    payload = [kit.model_dump() for kit in kits]
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(BRAND_KITS_PATH)


def list_brand_kits() -> list[BrandKit]:
    with _lock:
        if not BRAND_KITS_PATH.exists():
            return []
        try:
            raw = json.loads(BRAND_KITS_PATH.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return []
            kits: list[BrandKit] = []
            for item in raw:
                try:
                    kits.append(BrandKit(**item))
                except Exception:
                    continue
            return kits
        except Exception:
            return []


def save_brand_kit(kit: BrandKit) -> BrandKit:
    with _lock:
        kits = list_brand_kits()
        replaced = False
        for idx, existing in enumerate(kits):
            if existing.id == kit.id:
                kits[idx] = kit
                replaced = True
                break
        if not replaced:
            kits.append(kit)
        _write_brand_kits_locked(kits)
        return kit


def delete_brand_kit(kit_id: str) -> bool:
    with _lock:
        kits = list_brand_kits()
        remaining = [k for k in kits if k.id != kit_id]
        if len(remaining) == len(kits):
            return False
        _write_brand_kits_locked(remaining)
        return True


def list_scheduled_posts() -> list[ScheduledPost]:
    with _lock:
        conn = _get_conn_locked()
        rows = conn.execute(
            "SELECT data_json FROM scheduled_posts ORDER BY scheduled_at ASC, updated_at DESC"
        ).fetchall()
        posts: list[ScheduledPost] = []
        for row in rows:
            try:
                posts.append(ScheduledPost(**json.loads(row["data_json"])))
            except Exception:
                continue
        return posts


def get_scheduled_post(post_id: str) -> Optional[ScheduledPost]:
    with _lock:
        conn = _get_conn_locked()
        row = conn.execute(
            "SELECT data_json FROM scheduled_posts WHERE id = ?",
            (post_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            return ScheduledPost(**json.loads(row["data_json"]))
        except Exception:
            return None


def save_scheduled_post(post: ScheduledPost) -> ScheduledPost:
    with _lock:
        conn = _get_conn_locked()
        now = utc_now_iso()
        if not post.created_at:
            post.created_at = now
        post.updated_at = now
        data_json = post.model_dump_json()
        conn.execute(
            """
            INSERT OR REPLACE INTO scheduled_posts (id, scheduled_at, status, data_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (post.id, post.scheduled_at, post.status, data_json, post.updated_at),
        )
        conn.commit()
        return post


def delete_scheduled_post(post_id: str) -> bool:
    with _lock:
        conn = _get_conn_locked()
        cur = conn.execute("DELETE FROM scheduled_posts WHERE id = ?", (post_id,))
        conn.commit()
        return cur.rowcount > 0


def list_batch_jobs() -> list[BatchJobItem]:
    with _lock:
        conn = _get_conn_locked()
        rows = conn.execute(
            "SELECT data_json FROM batch_jobs ORDER BY created_at ASC"
        ).fetchall()
        jobs: list[BatchJobItem] = []
        for row in rows:
            try:
                jobs.append(BatchJobItem(**json.loads(row["data_json"])))
            except Exception:
                continue
        return jobs


def get_batch_job(job_id: str) -> Optional[BatchJobItem]:
    with _lock:
        conn = _get_conn_locked()
        row = conn.execute(
            "SELECT data_json FROM batch_jobs WHERE id = ?",
            (job_id,),
        ).fetchone()
        if row is None:
            return None
        try:
            return BatchJobItem(**json.loads(row["data_json"]))
        except Exception:
            return None


def save_batch_job(job: BatchJobItem) -> BatchJobItem:
    with _lock:
        conn = _get_conn_locked()
        now = utc_now_iso()
        if not job.created_at:
            job.created_at = now
        job.updated_at = now
        data_json = job.model_dump_json()
        conn.execute(
            """
            INSERT OR REPLACE INTO batch_jobs (id, status, created_at, data_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (job.id, job.status, job.created_at, data_json, job.updated_at),
        )
        conn.commit()
        return job


def delete_batch_job(job_id: str) -> bool:
    with _lock:
        conn = _get_conn_locked()
        cur = conn.execute("DELETE FROM batch_jobs WHERE id = ?", (job_id,))
        conn.commit()
        return cur.rowcount > 0


def clear_finished_batch_jobs() -> int:
    with _lock:
        conn = _get_conn_locked()
        cur = conn.execute("DELETE FROM batch_jobs WHERE status IN ('done', 'error')")
        conn.commit()
        return int(cur.rowcount or 0)


def _iter_temp_render_roots() -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()
    for cand in (Path("/tmp"), Path(tempfile.gettempdir())):
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved not in seen and resolved.exists() and resolved.is_dir():
            seen.add(resolved)
            roots.append(resolved)
    return roots


def _dir_size_and_count(path: Path) -> tuple[int, int]:
    """Fast recursive disk usage (bytes, file_count) using os.scandir."""
    if not path.exists():
        return 0, 0
    if path.is_file():
        try:
            return path.stat().st_size, 1
        except OSError:
            return 0, 0
    total = 0
    count = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, count


def _dir_size_bytes(path: Path) -> int:
    return _dir_size_and_count(path)[0]


def get_storage_stats() -> dict[str, Any]:
    """Return disk breakdown across projects, watermarks, BGM, audio WAVs, and temp renders."""
    with _lock:
        conn = _get_conn_locked()
        rows = conn.execute(
            "SELECT id, title, audio_filename FROM projects ORDER BY created_at DESC"
        ).fetchall()

    project_entries: list[dict[str, Any]] = []
    total_audio_wav_bytes = 0
    total_exports_bytes = 0
    seen_pids: set[str] = set()

    for row in rows:
        pid = str(row["id"])
        seen_pids.add(pid)
        pdir = project_dir(pid)
        p_total = _dir_size_bytes(pdir)

        wav_bytes = 0
        audio_fname = row["audio_filename"] or "audio.wav"
        wav_path = pdir / audio_fname
        if wav_path.is_file() and wav_path.suffix.lower() == ".wav":
            try:
                wav_bytes = wav_path.stat().st_size
            except OSError:
                wav_bytes = 0
        elif (pdir / "audio.wav").is_file():
            try:
                wav_bytes = (pdir / "audio.wav").stat().st_size
            except OSError:
                wav_bytes = 0

        exports_bytes = _dir_size_bytes(pdir / "exports")
        total_audio_wav_bytes += wav_bytes
        total_exports_bytes += exports_bytes
        project_entries.append(
            {
                "id": pid,
                "title": str(row["title"] or pid),
                "total_bytes": p_total,
                "audio_wav_bytes": wav_bytes,
                "exports_bytes": exports_bytes,
            }
        )

    project_entries.sort(key=lambda x: x["total_bytes"], reverse=True)

    projects_bytes = _dir_size_bytes(PROJECTS_DIR)
    watermarks_bytes = _dir_size_bytes(WATERMARKS_DIR)
    bgm_bytes = _dir_size_bytes(BGM_DIR)

    temp_render_bytes = 0
    for root in _iter_temp_render_roots():
        try:
            for item in root.glob("clipper_render_*"):
                temp_render_bytes += _dir_size_bytes(item)
        except OSError:
            continue

    total_bytes = projects_bytes + watermarks_bytes + bgm_bytes + temp_render_bytes
    return {
        "total_bytes": total_bytes,
        "projects_bytes": projects_bytes,
        "watermarks_bytes": watermarks_bytes,
        "bgm_bytes": bgm_bytes,
        "audio_wav_bytes": total_audio_wav_bytes,
        "exports_bytes": total_exports_bytes,
        "temp_render_bytes": temp_render_bytes,
        "projects": project_entries,
    }


def cleanup_storage(
    delete_audio_wavs: bool = True,
    delete_unused_watermarks: bool = True,
    delete_temp_renders: bool = True,
    delete_exports: bool = False,
) -> dict[str, int]:
    """Safely reclaim disk space from finished audio WAVs, orphan watermarks, and temp renders."""
    freed_bytes = 0
    removed_files = 0

    with _lock:
        conn = _get_conn_locked()
        rows = conn.execute(
            "SELECT id, status, audio_filename, meta_json FROM projects"
        ).fetchall()

        referenced_watermarks: set[str] = set()
        for kit in list_brand_kits():
            if kit.watermark and kit.watermark.logo_filename:
                referenced_watermarks.add(Path(kit.watermark.logo_filename).name)

        for row in rows:
            pid = str(row["id"])
            try:
                meta = json.loads(row["meta_json"] or "{}")
            except Exception:
                meta = {}

            for clip in meta.get("clips") or []:
                if not isinstance(clip, dict):
                    continue
                style = clip.get("style") or {}
                wm = style.get("watermark") or {}
                logo = wm.get("logo_filename")
                if logo:
                    referenced_watermarks.add(Path(str(logo)).name)

            if delete_audio_wavs and row["status"] == "ready":
                # Verify non-empty transcript before deleting audio.wav
                t_path = transcript_json_path(pid)
                has_transcript = False
                if t_path.exists():
                    try:
                        raw_t = json.loads(t_path.read_text(encoding="utf-8"))
                        has_transcript = isinstance(raw_t, list) and len(raw_t) > 0
                    except Exception:
                        has_transcript = False

                if has_transcript:
                    pdir = project_dir(pid)
                    candidates: list[Path] = []
                    audio_fname = row["audio_filename"]
                    if audio_fname and str(audio_fname).lower().endswith(".wav"):
                        candidates.append(pdir / str(audio_fname))
                    default_wav = pdir / "audio.wav"
                    if default_wav not in candidates:
                        candidates.append(default_wav)

                    deleted_any_wav = False
                    for wav_p in candidates:
                        if wav_p.is_file():
                            try:
                                sz = wav_p.stat().st_size
                                wav_p.unlink()
                                freed_bytes += sz
                                removed_files += 1
                                deleted_any_wav = True
                            except OSError:
                                pass
                    if deleted_any_wav and row["audio_filename"]:
                        conn.execute(
                            "UPDATE projects SET audio_filename = NULL, updated_at = ? WHERE id = ?",
                            (utc_now_iso(), pid),
                        )
                        conn.commit()

            if delete_exports:
                exports_dir = project_dir(pid) / "exports"
                deleted_any_export = False
                if exports_dir.exists() and exports_dir.is_dir():
                    exports_root = exports_dir.resolve()
                    for item in list(exports_dir.iterdir()):
                        try:
                            resolved_item = item.resolve()
                            if not resolved_item.is_relative_to(exports_root) or resolved_item == exports_root:
                                continue
                            if item.is_symlink():
                                item.unlink(missing_ok=True)
                                removed_files += 1
                                deleted_any_export = True
                            elif item.is_file():
                                sz = item.stat().st_size
                                item.unlink()
                                freed_bytes += sz
                                removed_files += 1
                                deleted_any_export = True
                            elif item.is_dir():
                                sz, cnt = _dir_size_and_count(item)
                                shutil.rmtree(item, ignore_errors=True)
                                freed_bytes += sz
                                removed_files += cnt
                                deleted_any_export = True
                        except OSError:
                            continue

                has_render_state = any(
                    isinstance(c, dict)
                    and (
                        c.get("render_status") not in (None, "idle")
                        or c.get("render_progress") not in (None, 0)
                        or c.get("render_output") is not None
                        or c.get("render_error") is not None
                        or bool(c.get("ab_renders"))
                        or bool(c.get("multi_ratio_renders"))
                        or c.get("cover_filename") is not None
                    )
                    for c in (meta.get("clips") or [])
                )
                if deleted_any_export or has_render_state:
                    def _reset_project_renders(proj: Project) -> None:
                        for clip in proj.clips:
                            clip.render_status = "idle"
                            clip.render_progress = 0
                            clip.render_output = None
                            clip.render_error = None
                            clip.ab_renders = []
                            clip.multi_ratio_renders = []
                            clip.cover_filename = None

                    mutate_project(pid, _reset_project_renders)

        if delete_unused_watermarks and WATERMARKS_DIR.exists():
            for wm_file in WATERMARKS_DIR.iterdir():
                if not wm_file.is_file():
                    continue
                if wm_file.name not in referenced_watermarks:
                    try:
                        sz = wm_file.stat().st_size
                        wm_file.unlink()
                        freed_bytes += sz
                        removed_files += 1
                    except OSError:
                        continue

    if delete_temp_renders:
        for root in _iter_temp_render_roots():
            try:
                for item in root.glob("clipper_render_*"):
                    sz, cnt = _dir_size_and_count(item)
                    if item.is_dir():
                        shutil.rmtree(item, ignore_errors=True)
                    else:
                        try:
                            item.unlink(missing_ok=True)
                        except OSError:
                            pass
                    freed_bytes += sz
                    removed_files += max(1, cnt) if sz > 0 or not item.exists() else 0
            except OSError:
                continue

    return {
        "freed_bytes": freed_bytes,
        "removed_files": removed_files,
    }


def recover_interrupted_jobs() -> dict[str, int]:
    """Reset zombie in-progress jobs on startup and sweep leftover render temp directories."""
    recovered_projects = 0
    recovered_clips = 0
    recovered_broll = 0
    swept_temp_dirs = 0

    with _lock:
        conn = _get_conn_locked()
        rows = conn.execute("SELECT id FROM projects").fetchall()
        for row in rows:
            proj = get_project(str(row["id"]))
            if not proj:
                continue

            changed = False
            if proj.status in ("downloading", "transcribing", "analyzing", "queued"):
                proj.status = "error"
                proj.stage_message = "Proses terhenti saat aplikasi ditutup. Klik Coba Ulang."
                proj.error = "Proses terhenti saat aplikasi ditutup. Klik Coba Ulang."
                recovered_projects += 1
                changed = True

            for clip in proj.clips:
                if clip.render_status == "rendering":
                    clip.render_status = "idle"
                    clip.render_progress = 0
                    recovered_clips += 1
                    changed = True
                for cue in clip.broll_cues:
                    if cue.status == "generating":
                        cue.status = "pending"
                        recovered_broll += 1
                        changed = True

            if changed:
                _save_project_locked(conn, proj, touch_updated_at=True)

        # Reset any interrupted batch jobs stuck in 'running' state
        running_jobs = conn.execute(
            "SELECT id, data_json FROM batch_jobs WHERE status = 'running'"
        ).fetchall()
        for jrow in running_jobs:
            try:
                job = BatchJobItem(**json.loads(jrow["data_json"]))
                job.status = "error"
                job.error = "Proses Auto-Pilot terhenti saat aplikasi ditutup."
                job.message = "Terhenti saat aplikasi ditutup."
                job.updated_at = utc_now_iso()
                conn.execute(
                    "UPDATE batch_jobs SET status = ?, data_json = ?, updated_at = ? WHERE id = ?",
                    (job.status, job.model_dump_json(), job.updated_at, job.id),
                )
            except Exception:
                continue
        if running_jobs:
            conn.commit()

    for root in _iter_temp_render_roots():
        try:
            for d in root.glob("clipper_render_*"):
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)
                    swept_temp_dirs += 1
        except OSError:
            continue

    return {
        "recovered_projects": recovered_projects,
        "recovered_clips": recovered_clips,
        "recovered_broll": recovered_broll,
        "swept_temp_dirs": swept_temp_dirs,
    }

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, Optional

from app import events
from app.config import get_ffmpeg_bin, load_settings
from app.models import AbHookRender, BatchJobItem, ClipStyle, MultiRatioRender, Project
from app.services.broll import generate_broll_asset
from app.services.diarize import diarize_transcript
from app.services.ingest import (
    download_youtube_video,
    extract_audio_wav,
    extract_thumbnail,
    probe_video,
)
from app.services.llm import (
    analyze_video_clips,
    generate_clip_social_copy,
    resolve_agy_binary,
)
from app.services.renderer import (
    generate_clip_cover_jpg,
    render_ab_hook_variants,
    render_clip_mp4,
    render_multi_ratio_clips,
)
from app.services.tracker import track_podcast_speakers
from app.services.transcribe import transcribe_audio
from app.store import (
    get_batch_job,
    get_project,
    list_brand_kits,
    mutate_project,
    project_dir,
    save_batch_job,
    save_project,
    utc_now_iso,
)

_ingest_sem = asyncio.Semaphore(1)
_render_sem = asyncio.Semaphore(1)
_broll_sem = asyncio.Semaphore(1)
_caption_sem = asyncio.Semaphore(1)

_active_render_keys: set[str] = set()
_active_broll_keys: set[str] = set()
_background_tasks: set[asyncio.Task[Any]] = set()


def spawn_background_task(coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
    """Create a background asyncio.Task with strong-ref retention until completion."""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def _update_project(project_id: str, **fields: Any) -> Optional[Project]:
    def _apply(proj: Project) -> None:
        for k, v in fields.items():
            setattr(proj, k, v)

    updated = mutate_project(project_id, _apply)
    if updated is not None:
        events.publish(
            "project_updated",
            {
                "project_id": project_id,
                "status": updated.status,
                "progress": updated.progress,
            },
        )
    return updated


async def run_ingest_pipeline(
    project_id: str,
    target_clips: int = 5,
    youtube_url: Optional[str] = None,
    uploaded_video_path: Optional[Path] = None,
) -> None:
    async with _ingest_sem:
        pdir = project_dir(project_id)
        pdir.mkdir(parents=True, exist_ok=True)
        settings = load_settings()

        try:
            # 1. Ingest video
            if youtube_url:
                _update_project(
                    project_id,
                    status="downloading",
                    progress=5,
                    stage_message="Menghubungi YouTube...",
                    error=None,
                )

                last_dl_time = 0.0
                last_dl_pct = -100

                def dl_cb(pct: int, msg: str) -> None:
                    nonlocal last_dl_time, last_dl_pct
                    now = time.monotonic()
                    if pct >= 99 or (now - last_dl_time) >= 1.0 or abs(pct - last_dl_pct) >= 3:
                        last_dl_time = now
                        last_dl_pct = pct
                        _update_project(
                            project_id,
                            status="downloading",
                            progress=min(30, int(pct * 0.30)),
                            stage_message=msg,
                        )

                video_path, title = await asyncio.to_thread(download_youtube_video, youtube_url, pdir, dl_cb)
                _update_project(project_id, title=title, video_filename=video_path.name)
            elif uploaded_video_path:
                video_path = uploaded_video_path
                _update_project(
                    project_id,
                    status="downloading",
                    progress=22,
                    stage_message="Memeriksa metadata file video...",
                    video_filename=video_path.name,
                    error=None,
                )
            else:
                raise ValueError("Sumber video tidak valid.")

            # 2. Probe + Thumbnail + Audio WAV
            meta = await asyncio.to_thread(probe_video, video_path)
            thumb_path = pdir / "thumb.jpg"
            thumb = await asyncio.to_thread(extract_thumbnail, video_path, thumb_path, meta["duration"])

            audio_path = pdir / "audio.wav"
            _update_project(
                project_id,
                duration=meta["duration"],
                width=meta["width"],
                height=meta["height"],
                thumbnail_filename=thumb.name if thumb else None,
                progress=32,
                stage_message="Mengekstrak track audio untuk Whisper lokal...",
            )
            await asyncio.to_thread(extract_audio_wav, video_path, audio_path)
            _update_project(project_id, audio_filename=audio_path.name)

            # 3. Local Whisper transcription
            _update_project(
                project_id,
                status="transcribing",
                progress=36,
                stage_message=f"Menjalankan Whisper lokal ({settings.whisper_model})...",
            )

            last_tr_time = 0.0
            last_tr_pct = -100

            def tr_cb(pct: int, msg: str) -> None:
                nonlocal last_tr_time, last_tr_pct
                now = time.monotonic()
                if pct >= 99 or (now - last_tr_time) >= 1.0 or abs(pct - last_tr_pct) >= 3:
                    last_tr_time = now
                    last_tr_pct = pct
                    mapped = 36 + int(pct * 0.34)
                    _update_project(
                        project_id,
                        status="transcribing",
                        progress=min(70, mapped),
                        stage_message=msg,
                    )

            segments, detected_lang = await asyncio.to_thread(
                transcribe_audio,
                audio_path,
                settings.whisper_model,
                settings.whisper_language,
                meta["duration"],
                tr_cb,
                asr_engine=settings.asr_engine,
            )
            _update_project(
                project_id,
                transcript=segments,
                language=detected_lang,
                progress=72,
                stage_message="Transkripsi selesai. Mengidentifikasi pembicara...",
            )

            # 3b. Offline speaker diarization (non-fatal)
            try:
                segments = await asyncio.to_thread(diarize_transcript, audio_path, segments)
            except Exception:
                # Diarization is best-effort; proceed with transcript even if it fails
                pass

            proj = _update_project(
                project_id,
                transcript=segments,
                language=detected_lang,
                progress=75,
                stage_message="Transkripsi & identifikasi pembicara selesai.",
            )

            # 4. Context Analysis & Viral Clip Discovery (LLM)
            has_key = _has_llm_key(settings)
            if not has_key:
                _update_project(
                    project_id,
                    status="ready",
                    progress=100,
                    stage_message="Transkripsi selesai. Isi API key LLM di Settings lalu klik Analisis Klip Viral.",
                )
                return

            _update_project(
                project_id,
                status="analyzing",
                progress=78,
                stage_message=f"Membaca konteks penuh video & menilai kandidat klip viral ({settings.llm_provider})...",
            )
            brief, clips = await analyze_video_clips(
                settings=settings,
                title=proj.title if proj else "Video",
                duration=meta["duration"],
                language=detected_lang,
                segments=segments,
                target_clips=target_clips,
                source_url=proj.source_url if proj else None,
            )
            _update_project(
                project_id,
                context_brief=brief,
                clips=clips,
                status="ready",
                progress=100,
                stage_message=f"Selesai. Ditemukan {len(clips)} kandidat klip berpotensi viral.",
                error=None,
            )
        except Exception as exc:
            _update_project(
                project_id,
                status="error",
                stage_message="Terjadi kesalahan pada pipeline.",
                error=str(exc),
            )


def _has_llm_key(settings) -> bool:
    if settings.llm_provider == "antigravity_cli":
        return resolve_agy_binary(settings.agy_cli_path) is not None
    if settings.llm_provider == "gemini":
        return bool(settings.gemini_api_key.strip())
    if settings.llm_provider == "openai":
        return bool(settings.openai_api_key.strip())
    if settings.llm_provider == "anthropic":
        return bool(settings.anthropic_api_key.strip())
    return False


async def run_reanalyze_pipeline(project_id: str, target_clips: int = 5, custom_angle: str = "") -> None:
    proj = get_project(project_id)
    if not proj:
        return
    settings = load_settings()
    try:
        _update_project(
            project_id,
            status="analyzing",
            progress=75,
            stage_message=f"Menganalisis ulang konteks video ({settings.llm_provider})...",
            error=None,
        )
        brief, clips = await analyze_video_clips(
            settings=settings,
            title=proj.title,
            duration=proj.duration,
            language=proj.language or "id",
            segments=proj.transcript,
            target_clips=target_clips,
            custom_angle=custom_angle,
            source_url=proj.source_url,
        )
        _update_project(
            project_id,
            context_brief=brief,
            clips=clips,
            status="ready",
            progress=100,
            stage_message=f"Analisis ulang selesai ({len(clips)} klip ditemukan).",
            error=None,
        )
    except Exception as exc:
        _update_project(
            project_id,
            status="ready",
            stage_message="Analisis AI gagal.",
            error=str(exc),
        )


async def run_generate_broll_cue(project_id: str, clip_id: str, cue_id: str) -> None:
    key = f"{project_id}:{clip_id}:{cue_id}"
    if key in _active_broll_keys:
        return
    _active_broll_keys.add(key)

    try:
        # Mark generating immediately so UI shows queued/generating status
        found_prompt: list[tuple[str, str]] = []

        def _mark_generating(proj: Project) -> None:
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return
            cue = next((b for b in clip.broll_cues if b.id == cue_id), None)
            if not cue:
                return
            cue.status = "generating"
            cue.error = None
            found_prompt.append((cue.prompt, clip.style.aspect_ratio))

        mutate_project(project_id, _mark_generating)
        if not found_prompt:
            return
        events.publish(
            "project_updated",
            {"project_id": project_id, "clip_id": clip_id, "cue_id": cue_id, "kind": "broll"},
        )

        async with _broll_sem:
            # Re-read latest prompt & aspect_ratio in case edited while queued
            proj = get_project(project_id)
            if not proj:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            cue = next((b for b in clip.broll_cues if b.id == cue_id), None) if clip else None
            if not clip or not cue:
                return

            settings = load_settings()
            pdir = project_dir(project_id)

            try:
                kind, filename = await generate_broll_asset(
                    settings=settings,
                    cue=cue,
                    dest_dir=pdir / "broll",
                    aspect_ratio=clip.style.aspect_ratio,
                    file_prefix=clip_id,
                )
                rel_name = f"broll/{filename}"

                def _mark_ready(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    b_latest = next((b for b in c_latest.broll_cues if b.id == cue_id), None) if c_latest else None
                    if b_latest:
                        b_latest.status = "ready"
                        if kind == "video":
                            b_latest.video_filename = rel_name
                            b_latest.image_filename = None
                        else:
                            b_latest.image_filename = rel_name
                            b_latest.video_filename = None
                        b_latest.error = None

                mutate_project(project_id, _mark_ready)
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "cue_id": cue_id, "kind": "broll"},
                )
            except Exception as exc:
                err_msg = str(exc)

                def _mark_error(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    b_latest = next((b for b in c_latest.broll_cues if b.id == cue_id), None) if c_latest else None
                    if b_latest:
                        b_latest.status = "error"
                        b_latest.error = err_msg

                mutate_project(project_id, _mark_error)
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "cue_id": cue_id, "kind": "broll"},
                )
    finally:
        _active_broll_keys.discard(key)


async def run_render_clip(project_id: str, clip_id: str) -> None:
    key = f"{project_id}:{clip_id}"
    if key in _active_render_keys:
        return
    _active_render_keys.add(key)

    try:
        valid_clip = False

        def _mark_queued_render(proj: Project) -> None:
            nonlocal valid_clip
            if not proj.video_filename:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return
            clip.render_status = "rendering"
            clip.render_progress = 2
            clip.render_error = None
            valid_clip = True

        mutate_project(project_id, _mark_queued_render)
        if not valid_clip:
            return
        events.publish(
            "project_updated",
            {"project_id": project_id, "clip_id": clip_id, "kind": "render"},
        )

        async with _render_sem:
            proj = get_project(project_id)
            if not proj or not proj.video_filename:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return

            def _mark_started(latest: Project) -> None:
                c_l = next((c for c in latest.clips if c.id == clip_id), None)
                if c_l:
                    c_l.render_status = "rendering"
                    c_l.render_progress = 5
                    c_l.render_error = None

            mutate_project(project_id, _mark_started)
            events.publish(
                "project_updated",
                {"project_id": project_id, "clip_id": clip_id, "kind": "render"},
            )

            pdir = project_dir(project_id)
            source_video = pdir / proj.video_filename
            audio_path = (pdir / proj.audio_filename) if proj.audio_filename else None
            rel_out = f"exports/clip_{clip_id}.mp4"
            out_path = pdir / rel_out

            # Auto-run Podcast Active Speaker Face Tracking before render if enabled & not yet tracked
            podcast_framing = getattr(clip.style, "podcast_framing", "auto-director") or "auto-director"
            two_speaker_mode = getattr(clip.style, "two_speaker_mode", "split-2") or "split-2"
            if podcast_framing != "manual" and not clip.track_points and clip.style.aspect_ratio == "9:16":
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
                    clip.camera_shots = shots
                    clip.track_points = track_points

                    def _save_tracks(latest_t: Project) -> None:
                        c_t = next((c for c in latest_t.clips if c.id == clip_id), None)
                        if c_t:
                            c_t.camera_shots = shots
                            c_t.track_points = track_points
                            c_t.render_progress = 12

                    mutate_project(project_id, _save_tracks)
                    events.publish(
                        "project_updated",
                        {"project_id": project_id, "clip_id": clip_id, "kind": "render"},
                    )
                except Exception:
                    # Non-fatal fallback to standard framing if face tracking fails
                    pass

            last_prog_time = 0.0
            last_prog_pct = -100

            def prog_cb(pct: int) -> None:
                nonlocal last_prog_time, last_prog_pct
                now = time.monotonic()
                if pct >= 99 or (now - last_prog_time) >= 1.0 or abs(pct - last_prog_pct) >= 3:
                    last_prog_time = now
                    last_prog_pct = pct

                    def _set_prog(latest: Project) -> None:
                        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                        if c_latest:
                            c_latest.render_progress = pct

                    mutate_project(project_id, _set_prog)
                    events.publish(
                        "project_updated",
                        {"project_id": project_id, "clip_id": clip_id, "kind": "render", "progress": pct},
                    )

            try:
                await asyncio.to_thread(
                    render_clip_mp4,
                    source_video,
                    pdir,
                    clip,
                    proj.transcript,
                    out_path,
                    prog_cb,
                )

                def _mark_ready(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    if c_latest:
                        c_latest.render_status = "ready"
                        c_latest.render_progress = 100
                        c_latest.render_output = rel_out
                        c_latest.render_error = None

                mutate_project(project_id, _mark_ready)
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "render", "progress": 100},
                )
            except Exception as exc:
                err_msg = str(exc)

                def _mark_error(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    if c_latest:
                        c_latest.render_status = "error"
                        c_latest.render_error = err_msg

                mutate_project(project_id, _mark_error)
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "render", "error": err_msg},
                )
    finally:
        _active_render_keys.discard(key)


async def run_batch_render(project_id: str, clip_ids: list[str]) -> None:
    """Render selected clips sequentially through the render semaphore."""
    seen: set[str] = set()
    for cid in clip_ids:
        if cid in seen:
            continue
        seen.add(cid)
        await run_render_clip(project_id, cid)


async def run_batch_captions(project_id: str, clip_ids: list[str]) -> None:
    """Generate social captions and hashtags sequentially for selected clips."""
    seen: set[str] = set()
    settings = load_settings()

    for cid in clip_ids:
        if cid in seen:
            continue
        seen.add(cid)

        async with _caption_sem:
            proj = get_project(project_id)
            if not proj:
                return
            clip = next((c for c in proj.clips if c.id == cid), None)
            if not clip:
                continue
            try:
                caption, hashtags, source_credit, platform_copy = await generate_clip_social_copy(
                    settings=settings,
                    video_title=proj.title,
                    source_url=proj.source_url,
                    language=proj.language or "id",
                    clip=clip,
                    transcript=proj.transcript,
                )

                def _save_copy(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == cid), None)
                    if c_latest:
                        c_latest.social_caption = caption
                        c_latest.hashtags = hashtags
                        c_latest.source_credit = source_credit
                        c_latest.platform_copy = platform_copy

                mutate_project(project_id, _save_copy)
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": cid, "kind": "caption"},
                )
            except Exception:
                # Continue remaining clips in the batch even if one fails
                continue


async def run_render_ab_hooks(project_id: str, clip_id: str) -> None:
    """Fast-render up to 3 A/B Hook variants under the render semaphore with deduplication."""
    key = f"ab:{project_id}:{clip_id}"
    if key in _active_render_keys:
        return
    _active_render_keys.add(key)

    try:
        valid_clip = False

        def _mark_queued(proj: Project) -> None:
            nonlocal valid_clip
            if not proj.video_filename:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return
            clip.render_status = "rendering"
            clip.render_progress = 2
            clip.render_error = None
            valid_clip = True

        mutate_project(project_id, _mark_queued)
        if not valid_clip:
            return
        events.publish(
            "clip_updated",
            {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "progress": 2},
        )
        events.publish(
            "project_updated",
            {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "progress": 2},
        )

        async with _render_sem:
            proj = get_project(project_id)
            if not proj or not proj.video_filename:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return

            def _mark_started(latest: Project) -> None:
                c_l = next((c for c in latest.clips if c.id == clip_id), None)
                if c_l:
                    c_l.render_status = "rendering"
                    c_l.render_progress = 5
                    c_l.render_error = None

            mutate_project(project_id, _mark_started)
            events.publish(
                "clip_updated",
                {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "progress": 5},
            )

            pdir = project_dir(project_id)
            source_video = pdir / proj.video_filename
            exports_dir = pdir / "exports"

            last_prog_time = 0.0
            last_prog_pct = -100

            def prog_cb(pct: int) -> None:
                nonlocal last_prog_time, last_prog_pct
                now = time.monotonic()
                if pct >= 99 or (now - last_prog_time) >= 1.0 or abs(pct - last_prog_pct) >= 3:
                    last_prog_time = now
                    last_prog_pct = pct

                    def _set_prog(latest: Project) -> None:
                        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                        if c_latest:
                            c_latest.render_progress = pct

                    mutate_project(project_id, _set_prog)
                    events.publish(
                        "clip_updated",
                        {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "progress": pct},
                    )

            try:
                raw_variants = await asyncio.to_thread(
                    render_ab_hook_variants,
                    proj,
                    clip,
                    source_video,
                    exports_dir,
                    prog_cb,
                )
                ab_renders = [AbHookRender(**item) for item in raw_variants]

                def _mark_ready(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    if c_latest:
                        c_latest.ab_renders = ab_renders
                        c_latest.render_status = "ready"
                        c_latest.render_progress = 100
                        c_latest.render_error = None

                mutate_project(project_id, _mark_ready)
                events.publish(
                    "clip_updated",
                    {
                        "project_id": project_id,
                        "clip_id": clip_id,
                        "kind": "ab_hooks",
                        "progress": 100,
                        "ab_count": len(ab_renders),
                    },
                )
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "progress": 100},
                )
            except Exception as exc:
                err_msg = str(exc)

                def _mark_error(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    if c_latest:
                        c_latest.render_status = "error"
                        c_latest.render_error = err_msg

                mutate_project(project_id, _mark_error)
                events.publish(
                    "clip_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "error": err_msg},
                )
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "ab_hooks", "error": err_msg},
                )
    finally:
        _active_render_keys.discard(key)


async def run_render_multi_ratio(project_id: str, clip_id: str, ratios: list[str]) -> None:
    """Render a clip across multiple aspect ratios under the render semaphore with deduplication."""
    key = f"mr:{project_id}:{clip_id}"
    if key in _active_render_keys:
        return
    _active_render_keys.add(key)

    try:
        valid_clip = False

        def _mark_queued(proj: Project) -> None:
            nonlocal valid_clip
            if not proj.video_filename:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return
            clip.render_status = "rendering"
            clip.render_progress = 2
            clip.render_error = None
            valid_clip = True

        mutate_project(project_id, _mark_queued)
        if not valid_clip:
            return
        events.publish(
            "clip_updated",
            {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "progress": 2},
        )
        events.publish(
            "project_updated",
            {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "progress": 2},
        )

        async with _render_sem:
            proj = get_project(project_id)
            if not proj or not proj.video_filename:
                return
            clip = next((c for c in proj.clips if c.id == clip_id), None)
            if not clip:
                return

            def _mark_started(latest: Project) -> None:
                c_l = next((c for c in latest.clips if c.id == clip_id), None)
                if c_l:
                    c_l.render_status = "rendering"
                    c_l.render_progress = 5
                    c_l.render_error = None

            mutate_project(project_id, _mark_started)
            events.publish(
                "clip_updated",
                {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "progress": 5},
            )

            pdir = project_dir(project_id)
            source_video = pdir / proj.video_filename
            exports_dir = pdir / "exports"

            last_prog_time = 0.0
            last_prog_pct = -100

            def prog_cb(pct: int) -> None:
                nonlocal last_prog_time, last_prog_pct
                now = time.monotonic()
                if pct >= 99 or (now - last_prog_time) >= 1.0 or abs(pct - last_prog_pct) >= 3:
                    last_prog_time = now
                    last_prog_pct = pct

                    def _set_prog(latest: Project) -> None:
                        c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                        if c_latest:
                            c_latest.render_progress = pct

                    mutate_project(project_id, _set_prog)
                    events.publish(
                        "clip_updated",
                        {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "progress": pct},
                    )

            try:
                raw_renders = await asyncio.to_thread(
                    render_multi_ratio_clips,
                    proj,
                    clip,
                    source_video,
                    exports_dir,
                    ratios,
                    prog_cb,
                )
                multi_renders = [MultiRatioRender(**item) for item in raw_renders]

                def _mark_ready(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    if c_latest:
                        c_latest.multi_ratio_renders = multi_renders
                        c_latest.render_status = "ready"
                        c_latest.render_progress = 100
                        c_latest.render_error = None

                mutate_project(project_id, _mark_ready)
                events.publish(
                    "clip_updated",
                    {
                        "project_id": project_id,
                        "clip_id": clip_id,
                        "kind": "multi_ratio",
                        "progress": 100,
                        "ratios_count": len(multi_renders),
                    },
                )
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "progress": 100},
                )
            except Exception as exc:
                err_msg = str(exc)

                def _mark_error(latest: Project) -> None:
                    c_latest = next((c for c in latest.clips if c.id == clip_id), None)
                    if c_latest:
                        c_latest.render_status = "error"
                        c_latest.render_error = err_msg

                mutate_project(project_id, _mark_error)
                events.publish(
                    "clip_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "error": err_msg},
                )
                events.publish(
                    "project_updated",
                    {"project_id": project_id, "clip_id": clip_id, "kind": "multi_ratio", "error": err_msg},
                )
    finally:
        _active_render_keys.discard(key)


def _extract_temp_wav_for_diarize(source_video: Path, dest_wav: Path) -> Path:
    cmd = [
        get_ffmpeg_bin(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source_video),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(dest_wav),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return dest_wav


async def run_re_diarize_project(project_id: str) -> Project:
    """Re-run offline Voiceprint + HMM speaker diarization on a project's transcript."""
    proj = get_project(project_id)
    if not proj:
        raise ValueError("Proyek tidak ditemukan.")
    if not proj.transcript:
        raise ValueError("Transkrip proyek masih kosong.")

    pdir = project_dir(project_id)
    audio_path: Optional[Path] = None
    if proj.audio_filename:
        cand = pdir / proj.audio_filename
        if cand.is_file():
            audio_path = cand
    if audio_path is None and (pdir / "audio.wav").is_file():
        audio_path = pdir / "audio.wav"

    temp_wav: Optional[Path] = None
    try:
        if audio_path is None:
            source_video = (pdir / proj.video_filename) if proj.video_filename else None
            if not source_video or not source_video.is_file():
                raise FileNotFoundError("File audio.wav maupun video sumber proyek tidak ditemukan.")
            fd, tmp_name = tempfile.mkstemp(prefix=f"klipdesk_diarize_{project_id}_", suffix=".wav")
            os.close(fd)
            temp_wav = Path(tmp_name)
            await asyncio.to_thread(_extract_temp_wav_for_diarize, source_video, temp_wav)
            audio_path = temp_wav

        transcript_copy = [seg.model_copy(deep=True) for seg in proj.transcript]
        diarized_segments = await asyncio.to_thread(diarize_transcript, audio_path, transcript_copy)

        def _save_transcript(latest: Project) -> None:
            latest.transcript = diarized_segments

        updated = mutate_project(project_id, _save_transcript)
        if not updated:
            raise ValueError("Proyek tidak ditemukan saat menyimpan hasil diarization.")
        events.publish(
            "project_updated",
            {"project_id": project_id, "kind": "re_diarize"},
        )
        return updated
    finally:
        if temp_wav is not None:
            temp_wav.unlink(missing_ok=True)


def _link_or_copy_local_video(src: Path, dest: Path) -> bool:
    try:
        os.link(src, dest)
        return True
    except OSError:
        shutil.copy2(src, dest)
        return False


def _apply_brand_kit_to_project(project_id: str, brand_kit_id: str) -> bool:
    kit = next((k for k in list_brand_kits() if k.id == brand_kit_id), None)
    if not kit:
        return False

    shared_fields = (set(type(kit).model_fields.keys()) & set(ClipStyle.model_fields.keys())) - {"watermark"}
    framing_fields = {"aspect_ratio", "podcast_framing", "two_speaker_mode", "framing_mode"}

    def _apply(proj: Project) -> None:
        for clip in proj.clips:
            framing_changed = any(
                getattr(clip.style, f, None) != getattr(kit, f, None)
                for f in (shared_fields & framing_fields)
            )
            for field_name in shared_fields:
                setattr(clip.style, field_name, getattr(kit, field_name))
            if kit.watermark is not None:
                clip.style.watermark = kit.watermark.model_copy(deep=True)
            if framing_changed:
                clip.camera_shots = []
                clip.track_points = []

    updated = mutate_project(project_id, _apply)
    if updated is not None:
        events.publish("project_updated", {"project_id": project_id, "kind": "brand_kit"})
        return True
    return False


def _save_job_if_exists(job: BatchJobItem) -> None:
    if get_batch_job(job.id) is not None:
        save_batch_job(job)


async def run_autopilot_job(job: BatchJobItem) -> str:
    """Execute one Auto-Pilot batch job: ingest -> optional Brand Kit -> optional top-N render + cover + copy."""
    pid = uuid.uuid4().hex[:10]
    now = utc_now_iso()
    target_clips = max(1, min(12, int(job.target_clips or 5)))

    if job.source_type == "youtube":
        url = (job.source or "").strip()
        if not url:
            raise ValueError("URL YouTube kosong pada job Auto-Pilot.")
        proj = Project(
            id=pid,
            title="Mengambil info YouTube...",
            source_type="youtube",
            source_url=url,
            status="queued",
            stage_message="Antrean Auto-Pilot YouTube...",
            progress=2,
            created_at=now,
            updated_at=now,
        )
        save_project(proj)
        job.project_id = pid
        job.message = "Mengunduh & menganalisis video YouTube..."
        _save_job_if_exists(job)

        await run_ingest_pipeline(pid, target_clips=target_clips, youtube_url=url)
    elif job.source_type == "file":
        src = Path(job.source).expanduser().resolve()
        if not src.exists() or not src.is_file():
            raise FileNotFoundError(f"File video lokal tidak ditemukan: {job.source}")
        ext = src.suffix.lower() or ".mp4"
        if ext not in {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}:
            raise ValueError(f"Format video tidak didukung: {ext}")

        pdir = project_dir(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        dest_path = pdir / f"source{ext}"
        await asyncio.to_thread(_link_or_copy_local_video, src, dest_path)

        proj = Project(
            id=pid,
            title=src.stem,
            source_type="upload",
            status="queued",
            stage_message="Auto-Pilot: memulai ekstraksi audio & transkrip...",
            progress=15,
            created_at=now,
            updated_at=now,
            video_filename=dest_path.name,
        )
        save_project(proj)
        job.project_id = pid
        job.message = f"Mentranskripsi & menganalisis {src.name}..."
        _save_job_if_exists(job)

        await run_ingest_pipeline(pid, target_clips=target_clips, uploaded_video_path=dest_path)
    else:
        raise ValueError(f"Tipe sumber Auto-Pilot tidak dikenal: {job.source_type}")

    proj_after = get_project(pid)
    if not proj_after:
        raise RuntimeError("Proyek tidak ditemukan setelah ingest selesai.")
    if proj_after.status != "ready":
        raise RuntimeError(proj_after.error or f"Ingest gagal dengan status '{proj_after.status}'.")

    # Apply Brand Kit styling to all discovered clips if configured
    if job.brand_kit_id:
        _apply_brand_kit_to_project(pid, job.brand_kit_id)

    # Auto-render top-N clips sorted by viral_score descending (+ cover & social copy if needed)
    top_n = max(0, int(job.auto_render_top_n or 0))
    if top_n > 0:
        latest_proj = get_project(pid)
        if latest_proj and latest_proj.clips:
            top_clips = sorted(
                latest_proj.clips,
                key=lambda c: int(c.viral_score or 0),
                reverse=True,
            )[:top_n]

            pdir = project_dir(pid)
            source_video = (pdir / latest_proj.video_filename) if latest_proj.video_filename else None
            settings = load_settings()
            caption_ids: list[str] = []

            for idx, clip in enumerate(top_clips, start=1):
                job.message = f"Merender klip teratas {idx}/{len(top_clips)}: {clip.title[:40]}"
                _save_job_if_exists(job)
                await run_render_clip(pid, clip.id)

                refreshed_proj = get_project(pid)
                refreshed_clip = (
                    next((c for c in refreshed_proj.clips if c.id == clip.id), clip)
                    if refreshed_proj
                    else clip
                )

                # Generate cover thumbnail if missing (non-fatal)
                if source_video and source_video.is_file() and not refreshed_clip.cover_filename:
                    rel_cover = f"exports/cover_{clip.id}.jpg"
                    dest_jpg = pdir / rel_cover
                    try:
                        await asyncio.to_thread(generate_clip_cover_jpg, source_video, refreshed_clip, dest_jpg)

                        def _save_cover(p_cov: Project, _cid: str = clip.id, _rel: str = rel_cover) -> None:
                            c_cov = next((c for c in p_cov.clips if c.id == _cid), None)
                            if c_cov:
                                c_cov.cover_filename = _rel

                        mutate_project(pid, _save_cover)
                        events.publish("project_updated", {"project_id": pid, "clip_id": clip.id, "kind": "cover"})
                    except Exception:
                        pass

                if _has_llm_key(settings) and not (refreshed_clip.social_caption or "").strip():
                    caption_ids.append(clip.id)

            if caption_ids:
                job.message = f"Menulis caption sosial untuk {len(caption_ids)} klip teratas..."
                _save_job_if_exists(job)
                await run_batch_captions(pid, caption_ids)

    return pid

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from app import store
from app.models import (
    BatchJobItem,
    BrandKit,
    ClipItem,
    ClipStyle,
    MultiRatioRender,
    Project,
    RenderMultiRatioRequest,
    ScheduledPost,
    TrackPoint,
    TranscriptSegment,
    WatermarkConfig,
)


def test_legacy_json_backward_compatibility() -> None:
    """Minimal legacy JSON for Project, ClipItem, and ClipStyle deserializes cleanly with defaults."""
    legacy_style = ClipStyle(**{"aspect_ratio": "9:16"})
    assert legacy_style.caption_emojis is False
    assert legacy_style.progress_bar_enabled is False
    assert legacy_style.progress_bar_position == "bottom"
    assert legacy_style.dub_enabled is False
    assert legacy_style.dub_language == "off"
    assert legacy_style.dub_mix_mode == "duck_original"
    assert legacy_style.voice_denoise == "off"
    assert legacy_style.voice_dereverb is False
    assert legacy_style.auto_remove_fillers is False

    legacy_clip = ClipItem(
        **{
            "id": "legacy01",
            "title": "Klip Lama",
            "start_time": 5.0,
            "end_time": 25.0,
        }
    )
    assert legacy_clip.style.aspect_ratio == "9:16"
    assert legacy_clip.hook_variants == []
    assert legacy_clip.excluded_word_ranges == []
    assert legacy_clip.ab_renders == []
    assert legacy_clip.multi_ratio_renders == []
    assert legacy_clip.stitch_segments == []
    assert legacy_clip.translated_captions == []
    assert legacy_clip.dub_audio_filename is None

    legacy_project = Project(
        **{
            "id": "legproj1",
            "title": "Proyek Legacy",
            "source_type": "upload",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
            "clips": [legacy_clip.model_dump(include={"id", "title", "start_time", "end_time"})],
        }
    )
    assert legacy_project.status == "queued"
    assert legacy_project.transcript == []
    assert legacy_project.repurpose_kit is None
    assert len(legacy_project.clips) == 1
    assert legacy_project.clips[0].style.aspect_ratio == "9:16"


@pytest.mark.parametrize("ratio", ["9:16", "4:5", "1:1", "16:9"])
def test_valid_aspect_ratios_accepted(ratio: str) -> None:
    style = ClipStyle(aspect_ratio=ratio)  # type: ignore[arg-type]
    kit = BrandKit(id="bk1", name="Test Kit", aspect_ratio=ratio)  # type: ignore[arg-type]
    mr = MultiRatioRender(aspect_ratio=ratio, filename="out.mp4")  # type: ignore[arg-type]
    req = RenderMultiRatioRequest(ratios=[ratio])  # type: ignore[list-item]
    assert style.aspect_ratio == ratio
    assert kit.aspect_ratio == ratio
    assert mr.aspect_ratio == ratio
    assert req.ratios == [ratio]


@pytest.mark.parametrize("bad_ratio", ["21:9", "3:4", "4:3", "square", ""])
def test_invalid_aspect_ratios_rejected(bad_ratio: str) -> None:
    with pytest.raises(ValidationError):
        ClipStyle(aspect_ratio=bad_ratio)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        BrandKit(id="bk_bad", name="Bad", aspect_ratio=bad_ratio)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        MultiRatioRender(aspect_ratio=bad_ratio, filename="bad.mp4")  # type: ignore[arg-type]


def test_sqlite_wal_project_crud_and_atomic_mutate(isolated_env: dict[str, Path]) -> None:
    # Verify WAL journal mode on isolated DB
    with sqlite3.connect(str(isolated_env["db_path"])) as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
    assert str(mode).lower() == "wal"

    now = store.utc_now_iso()
    proj = Project(
        id="p_crud_01",
        title="Proyek CRUD",
        source_type="upload",
        status="ready",
        created_at=now,
        updated_at=now,
        duration=30.0,
        transcript=[TranscriptSegment(id=1, start=0.0, end=3.0, text="Halo semua")],
        clips=[
            ClipItem(
                id="c1",
                title="Klip 1",
                start_time=0.0,
                end_time=10.0,
                track_points=[TrackPoint(t=0.5, x=0.45, y=0.40)],
            )
        ],
    )
    store.save_project(proj)

    # Separate transcript & track blob files should exist on disk
    assert (isolated_env["projects_dir"] / "p_crud_01" / "transcript.json").is_file()
    assert (isolated_env["projects_dir"] / "p_crud_01" / "tracks" / "c1.json").is_file()

    loaded = store.get_project("p_crud_01")
    assert loaded is not None
    assert loaded.title == "Proyek CRUD"
    assert len(loaded.transcript) == 1
    assert len(loaded.clips) == 1
    assert len(loaded.clips[0].track_points) == 1
    assert loaded.clips[0].track_points[0].x == pytest.approx(0.45)

    summaries = store.list_projects()
    assert [s.id for s in summaries] == ["p_crud_01"]
    assert summaries[0].clip_count == 1

    # Atomic mutate_project
    def _mutate(p: Project) -> None:
        p.title = "Proyek Updated Atomic"
        p.clips[0].title = "Klip Updated"

    updated = store.mutate_project("p_crud_01", _mutate)
    assert updated is not None
    assert updated.title == "Proyek Updated Atomic"
    reloaded = store.get_project("p_crud_01")
    assert reloaded is not None
    assert reloaded.title == "Proyek Updated Atomic"
    assert reloaded.clips[0].title == "Klip Updated"

    # Non-existent project mutate returns None
    assert store.mutate_project("nonexistent", _mutate) is None

    # Delete project removes DB row and directory
    assert store.delete_project("p_crud_01") is True
    assert store.get_project("p_crud_01") is None
    assert not (isolated_env["projects_dir"] / "p_crud_01").exists()
    assert store.delete_project("p_crud_01") is False


def test_brand_kit_crud(isolated_env: dict[str, Path]) -> None:
    assert store.list_brand_kits() == []

    kit = BrandKit(
        id="kit001",
        name="Editorial Gold",
        aspect_ratio="4:5",
        caption_emojis=True,
        progress_bar_enabled=True,
        dub_enabled=True,
        dub_language="en",
        dub_mix_mode="replace",
        watermark=WatermarkConfig(enabled=True, mode="logo", logo_filename="keep_logo.png"),
    )
    store.save_brand_kit(kit)
    kits = store.list_brand_kits()
    assert len(kits) == 1
    assert kits[0].aspect_ratio == "4:5"
    assert kits[0].caption_emojis is True
    assert kits[0].dub_mix_mode == "replace"

    # Update in place by ID
    kit.name = "Editorial Gold v2"
    store.save_brand_kit(kit)
    kits = store.list_brand_kits()
    assert len(kits) == 1
    assert kits[0].name == "Editorial Gold v2"

    assert store.delete_brand_kit("kit001") is True
    assert store.delete_brand_kit("kit001") is False
    assert store.list_brand_kits() == []


def test_scheduled_post_and_batch_job_crud(isolated_env: dict[str, Path]) -> None:
    # ScheduledPost CRUD
    post = ScheduledPost(
        id="post01",
        project_id="p1",
        clip_id="c1",
        platform="tiktok",
        scheduled_at="2026-12-30T10:00:00Z",
        title="Jadwal Demo",
        caption="Caption uji coba",
        hashtags=["#demo"],
    )
    store.save_scheduled_post(post)
    got_post = store.get_scheduled_post("post01")
    assert got_post is not None
    assert got_post.title == "Jadwal Demo"
    assert len(store.list_scheduled_posts()) == 1

    post.status = "published"
    store.save_scheduled_post(post)
    assert store.get_scheduled_post("post01").status == "published"  # type: ignore[union-attr]
    assert store.delete_scheduled_post("post01") is True
    assert store.get_scheduled_post("post01") is None

    # BatchJobItem CRUD + clear_finished_batch_jobs
    j_queued = BatchJobItem(id="j1", source_type="file", source="/tmp/a.mp4", status="queued")
    j_done = BatchJobItem(id="j2", source_type="youtube", source="https://youtu.be/abc", status="done")
    j_err = BatchJobItem(id="j3", source_type="file", source="/tmp/b.mp4", status="error")
    for job in (j_queued, j_done, j_err):
        store.save_batch_job(job)

    assert len(store.list_batch_jobs()) == 3
    assert store.get_batch_job("j2") is not None
    removed = store.clear_finished_batch_jobs()
    assert removed == 2
    remaining = store.list_batch_jobs()
    assert [j.id for j in remaining] == ["j1"]
    assert store.delete_batch_job("j1") is True
    assert store.list_batch_jobs() == []


def test_storage_stats_and_cleanup(isolated_env: dict[str, Path], sample_project: Project) -> None:
    # Seed watermarks: one referenced by brand kit, one orphan
    keep_wm = isolated_env["watermarks_dir"] / "keep.png"
    orphan_wm = isolated_env["watermarks_dir"] / "orphan.png"
    keep_wm.write_bytes(b"PNGDATA_KEEP" * 100)
    orphan_wm.write_bytes(b"PNGDATA_ORPHAN" * 100)
    store.save_brand_kit(
        BrandKit(
            id="kit_wm",
            name="WM Kit",
            watermark=WatermarkConfig(enabled=True, mode="logo", logo_filename="keep.png"),
        )
    )

    # Seed BGM file and isolated temp render directory
    (isolated_env["bgm_dir"] / "track.mp3").write_bytes(b"MP3DATA" * 100)
    temp_render = isolated_env["temp_renders_dir"] / "clipper_render_test123"
    temp_render.mkdir(parents=True, exist_ok=True)
    (temp_render / "frame.bin").write_bytes(b"0" * 4096)

    stats = store.get_storage_stats()
    assert stats["projects_bytes"] > 0
    assert stats["audio_wav_bytes"] > 0
    assert stats["watermarks_bytes"] == keep_wm.stat().st_size + orphan_wm.stat().st_size
    assert stats["bgm_bytes"] > 0
    assert stats["temp_render_bytes"] >= 4096
    assert len(stats["projects"]) == 1
    assert stats["projects"][0]["id"] == sample_project.id

    cleaned = store.cleanup_storage(
        delete_audio_wavs=True,
        delete_unused_watermarks=True,
        delete_temp_renders=True,
    )
    assert cleaned["freed_bytes"] > 0
    assert cleaned["removed_files"] >= 3

    # Audio WAV deleted because project is ready & has non-empty transcript
    assert not (isolated_env["projects_dir"] / sample_project.id / "audio.wav").exists()
    # Referenced watermark preserved, orphan deleted
    assert keep_wm.exists()
    assert not orphan_wm.exists()
    # Isolated temp render cleaned up
    assert not temp_render.exists()

    # Reloaded project cleared audio_filename
    reloaded = store.get_project(sample_project.id)
    assert reloaded is not None
    assert reloaded.audio_filename is None

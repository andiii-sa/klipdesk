from __future__ import annotations

import asyncio
import csv
import io
import json
import wave
import zipfile
from pathlib import Path

import numpy as np
import pytest

from app import store
from app.models import AppSettings, ClipItem, Project, ScheduledPost, TranscriptSegment
from app.services import archive, dubbing, publisher
from app.services.autopilot import AutopilotManager


def test_archive_roundtrip_and_security_rejections(
    isolated_env: dict[str, Path],
    sample_project: Project,
    tmp_path: Path,
) -> None:
    # Add an extra nested file inside project exports to verify deep preservation
    orig_dir = isolated_env["projects_dir"] / sample_project.id
    extra_file = orig_dir / "exports" / "notes.txt"
    extra_file.parent.mkdir(parents=True, exist_ok=True)
    extra_file.write_text("catatan arsip klipdesk", encoding="utf-8")

    archive_path = tmp_path / "exported.klipdesk"
    exported = archive.export_project_archive(sample_project.id, archive_path)
    assert exported.is_file()

    imported = archive.import_project_archive(exported)
    assert imported.id != sample_project.id
    assert store.get_project(sample_project.id) is not None  # original untouched
    assert store.get_project(imported.id) is not None

    # Verify transcript, clips, and media files are intact in imported project
    assert len(imported.transcript) == len(sample_project.transcript)
    assert imported.transcript[0].words[0].word == sample_project.transcript[0].words[0].word
    assert len(imported.clips) == len(sample_project.clips)
    assert imported.clips[0].hook_variants == sample_project.clips[0].hook_variants

    imp_dir = isolated_env["projects_dir"] / imported.id
    assert (imp_dir / "source.mp4").is_file()
    assert (imp_dir / "audio.wav").is_file()
    assert (imp_dir / "exports" / "notes.txt").read_text(encoding="utf-8") == "catatan arsip klipdesk"

    # Reject Zip-Slip: relative traversal "../evil.txt"
    zip_slip_rel = tmp_path / "zipslip_rel.klipdesk"
    with zipfile.ZipFile(zip_slip_rel, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": archive.ARCHIVE_FORMAT, "version": 1}))
        zf.writestr("project.json", sample_project.model_dump_json())
        zf.writestr("../evil.txt", "pwned")
    with pytest.raises(ValueError, match="Zip-Slip|traversal|tidak aman"):
        archive.import_project_archive(zip_slip_rel)
    assert not (isolated_env["projects_dir"] / "evil.txt").exists()

    # Reject Zip-Slip: absolute path "/abs/path"
    zip_slip_abs = tmp_path / "zipslip_abs.klipdesk"
    with zipfile.ZipFile(zip_slip_abs, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": archive.ARCHIVE_FORMAT, "version": 1}))
        zf.writestr("project.json", sample_project.model_dump_json())
        zf.writestr("/abs/path", "pwned")
    with pytest.raises(ValueError, match="absolut|tidak diizinkan"):
        archive.import_project_archive(zip_slip_abs)

    # Reject non-ZIP file
    bad_file = tmp_path / "not_a_zip.klipdesk"
    bad_file.write_text("ini bukan file zip", encoding="utf-8")
    with pytest.raises(ValueError, match="ZIP"):
        archive.import_project_archive(bad_file)


def test_dubbing_offline_macos_say_produces_48k_stereo_wav(
    isolated_env: dict[str, Path],
) -> None:
    now = store.utc_now_iso()
    pid = "dubproj01"
    (isolated_env["projects_dir"] / pid).mkdir(parents=True, exist_ok=True)
    clip = ClipItem(id="dubc1", title="Short Dub", start_time=0.0, end_time=3.0)
    proj = Project(
        id=pid,
        title="Dub Test",
        source_type="upload",
        status="ready",
        created_at=now,
        updated_at=now,
        duration=3.0,
        transcript=[
            TranscriptSegment(id=1, start=0.0, end=2.5, text="Hello world from KlipDesk."),
        ],
        clips=[clip],
    )

    result = dubbing.generate_clip_dub(
        project=proj,
        clip=clip,
        target_lang="en",
        settings=AppSettings(),
        voice="macos",
    )
    assert result["engine"] == "macos_say"
    assert result["segments_count"] == 1
    assert result["filename"] == "dub_dubc1_en.wav"

    wav_path = isolated_env["projects_dir"] / pid / result["filename"]
    assert wav_path.is_file()
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getnframes() == int(round(3.0 * 48000))
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16)
    assert int(np.max(np.abs(pcm))) > 100


def test_publisher_csv_export_and_no_credentials_error(tmp_path: Path) -> None:
    posts = [
        ScheduledPost(
            id="sp1",
            project_id="p1",
            clip_id="c1",
            platform="tiktok",
            scheduled_at="2026-12-30T14:30:00Z",
            title="Hook Kuat",
            caption='Halo, ini baris 1\nBaris 2 dengan "kutipan" & koma, mantap!',
            hashtags=["#klipdesk", "viral"],
            status="scheduled",
        ),
        ScheduledPost(
            id="sp2",
            project_id="p1",
            clip_id="c2",
            platform="youtube_shorts",
            scheduled_at="2026-12-31T08:15:00Z",
            title="YT Draft",
            caption="Draft video pendek",
            hashtags=["shorts"],
            status="draft",
        ),
    ]

    # Buffer CSV format
    buf_csv = publisher.export_calendar_csv(posts, format_type="buffer")
    buf_rows = list(csv.reader(io.StringIO(buf_csv)))
    assert buf_rows[0] == ["Text", "Image URL", "Tags", "Posting Time"]
    assert len(buf_rows) == 3
    assert 'Halo, ini baris 1\nBaris 2 dengan "kutipan" & koma, mantap!' in buf_rows[1][0]
    assert buf_rows[1][2] == "klipdesk, viral"
    assert buf_rows[1][3] == "2026-12-30 14:30"

    # Metricool CSV format
    met_csv = publisher.export_calendar_csv(posts, format_type="metricool")
    met_rows = list(csv.reader(io.StringIO(met_csv)))
    assert met_rows[0] == [
        "Text",
        "Date",
        "Time",
        "Draft",
        "Facebook",
        "Twitter",
        "LinkedIn",
        "Instagram",
        "TikTok",
        "YouTube",
    ]
    assert len(met_rows) == 3
    # Row 1: TikTok scheduled
    assert met_rows[1][1] == "2026-12-30"
    assert met_rows[1][2] == "14:30"
    assert met_rows[1][3] == "false"
    assert met_rows[1][8] == "true"
    assert met_rows[1][9] == "false"
    # Row 2: YouTube draft
    assert met_rows[2][3] == "true"
    assert met_rows[2][8] == "false"
    assert met_rows[2][9] == "true"

    # Publishing without credentials returns Indonesian error message
    dummy_video = tmp_path / "dummy.mp4"
    dummy_video.write_bytes(b"fake-video")
    res = asyncio.run(
        publisher.publish_scheduled_post(
            post=posts[0].model_copy(deep=True),
            video_path=dummy_video,
            cover_path=None,
            settings=AppSettings(youtube_oauth_token="", publish_webhook_url=""),
        )
    )
    assert res.status == "failed"
    assert res.error is not None
    assert "Settings" in res.error
    assert "Buffer/Metricool" in res.error


def test_autopilot_watch_folder_scan_deduplicates(
    isolated_env: dict[str, Path],
    tmp_path: Path,
) -> None:
    watch_dir = tmp_path / "watch"
    watch_dir.mkdir(parents=True, exist_ok=True)
    video_file = watch_dir / "episode_01.mp4"
    video_file.write_bytes(b"FAKE_MP4_BYTES_FOR_WATCH_TEST")
    # Non-video & hidden files must be ignored
    (watch_dir / "notes.txt").write_text("ignore me", encoding="utf-8")
    (watch_dir / ".hidden.mp4").write_bytes(b"HIDDEN_MP4")

    mgr = AutopilotManager()
    first_scan = mgr.scan_watch_folder_once(
        folder_path=str(watch_dir),
        target_clips=4,
        auto_render_top_n=2,
        stability_wait_sec=0.0,
    )
    assert len(first_scan) == 1
    assert first_scan[0].source_type == "file"
    assert Path(first_scan[0].source).name == "episode_01.mp4"
    assert first_scan[0].target_clips == 4
    assert first_scan[0].auto_render_top_n == 2

    # Second scan must NOT enqueue duplicates
    second_scan = mgr.scan_watch_folder_once(
        folder_path=str(watch_dir),
        stability_wait_sec=0.0,
    )
    assert second_scan == []
    assert len(store.list_batch_jobs()) == 1

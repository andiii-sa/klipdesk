from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Iterator

import numpy as np
import pytest
from fastapi.testclient import TestClient

# Bootstrap a temporary KLIPDESK_DATA_DIR *before* importing app.config so even
# module import never touches the real workspace data/ directory.
_BOOT_DATA_DIR = Path(tempfile.mkdtemp(prefix="klipdesk_pytest_boot_"))
os.environ["KLIPDESK_DATA_DIR"] = str(_BOOT_DATA_DIR)
atexit.register(shutil.rmtree, _BOOT_DATA_DIR, True)

from app import config, main, store  # noqa: E402
from app.models import (  # noqa: E402
    CameraShot,
    ClipItem,
    ClipStyle,
    ContextBrief,
    Project,
    TrackPoint,
    TranscriptSegment,
    WordTimestamp,
)
from app.services import archive, autopilot, broll, dubbing, llm, oauth, renderer  # noqa: E402


def write_synthetic_wav(
    path: Path,
    duration_sec: float = 2.0,
    sample_rate: int = 16000,
    channels: int = 1,
    freq_hz: float = 440.0,
    quiet_first_half: bool = False,
) -> Path:
    """Create a deterministic 16-bit PCM WAV file quickly using NumPy."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = max(1, int(round(duration_sec * sample_rate)))
    t = np.arange(n_samples, dtype=np.float32) / float(sample_rate)
    wave_sig = 0.45 * np.sin(2.0 * np.pi * freq_hz * t)
    if quiet_first_half:
        half = n_samples // 2
        wave_sig[:half] *= 0.12
        wave_sig[half:] *= 1.0
    pcm_mono = np.clip(np.round(wave_sig * 32767.0), -32768, 32767).astype(np.int16)
    if channels > 1:
        pcm = np.repeat(pcm_mono[:, None], channels, axis=1).reshape(-1)
    else:
        pcm = pcm_mono

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def write_synthetic_mp4(path: Path, duration_sec: float = 2.0) -> Path:
    """Create a tiny valid MP4 (160x90 @ 10fps + sine audio) using FFmpeg."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = config.get_ffmpeg_bin()
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=0x1e293b:s=160x90:r=10:d={duration_sec:.2f}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=16000:duration={duration_sec:.2f}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-shortest",
        str(path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if res.returncode != 0 or not path.is_file():
        raise RuntimeError(f"Failed to create synthetic MP4: {res.stderr[-300:]}")
    return path


@pytest.fixture(scope="session")
def _media_templates(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Generate small synthetic WAV & MP4 templates once per test session."""
    tpl_dir = tmp_path_factory.mktemp("media_templates")
    wav_2s = write_synthetic_wav(tpl_dir / "audio_2s.wav", duration_sec=2.0, sample_rate=16000, quiet_first_half=True)
    mp4_2s = write_synthetic_mp4(tpl_dir / "source_2s.mp4", duration_sec=2.0)
    return {"wav": wav_2s, "mp4": mp4_2s}


def _close_store_conn() -> None:
    with store._lock:
        if store._conn is not None:
            try:
                store._conn.close()
            except Exception:
                pass
            store._conn = None
            store._conn_db_path = None
        store._blob_hashes.clear()


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Path]]:
    """Redirect every config/store/service path into tmp_path and initialize a clean SQLite WAL DB."""
    data_dir = tmp_path / "data"
    projects_dir = data_dir / "projects"
    watermarks_dir = data_dir / "watermarks"
    bgm_dir = data_dir / "bgm"
    fonts_dir = data_dir / "fonts"
    bumpers_dir = data_dir / "bumpers"
    temp_renders_dir = tmp_path / "temp_renders"
    db_path = data_dir / "klipdesk.db"
    settings_path = data_dir / "settings.json"
    brand_kits_path = data_dir / "brand_kits.json"
    oauth_tokens_path = data_dir / "oauth_tokens.json"

    for d in (data_dir, projects_dir, watermarks_dir, bgm_dir, fonts_dir, bumpers_dir, temp_renders_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Clear sensitive/external env vars for deterministic offline tests
    monkeypatch.setenv("KLIPDESK_DATA_DIR", str(data_dir))
    for env_key in (
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "PEXELS_API_KEY",
        "PIXABAY_API_KEY",
        "KLIPDESK_AUTH_TOKEN",
    ):
        monkeypatch.delenv(env_key, raising=False)

    # Patch app.config
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "PROJECTS_DIR", projects_dir)
    monkeypatch.setattr(config, "WATERMARKS_DIR", watermarks_dir)
    monkeypatch.setattr(config, "BGM_DIR", bgm_dir)
    monkeypatch.setattr(config, "FONTS_DIR", fonts_dir)
    monkeypatch.setattr(config, "BUMPERS_DIR", bumpers_dir)
    monkeypatch.setattr(config, "DB_PATH", db_path)
    monkeypatch.setattr(config, "SETTINGS_PATH", settings_path)
    monkeypatch.setattr(config, "BRAND_KITS_PATH", brand_kits_path)
    monkeypatch.setattr(config, "OAUTH_TOKENS_PATH", oauth_tokens_path)

    # Patch app.store direct imports & temp render roots
    monkeypatch.setattr(store, "DATA_DIR", data_dir)
    monkeypatch.setattr(store, "PROJECTS_DIR", projects_dir)
    monkeypatch.setattr(store, "WATERMARKS_DIR", watermarks_dir)
    monkeypatch.setattr(store, "BGM_DIR", bgm_dir)
    monkeypatch.setattr(store, "DB_PATH", db_path)
    monkeypatch.setattr(store, "BRAND_KITS_PATH", brand_kits_path)
    monkeypatch.setattr(store, "_iter_temp_render_roots", lambda: [temp_renders_dir])

    # Patch services & main direct imports
    monkeypatch.setattr(archive, "PROJECTS_DIR", projects_dir)
    monkeypatch.setattr(dubbing, "PROJECTS_DIR", projects_dir)
    monkeypatch.setattr(main, "PROJECTS_DIR", projects_dir)
    monkeypatch.setattr(main, "WATERMARKS_DIR", watermarks_dir)
    monkeypatch.setattr(main, "BGM_DIR", bgm_dir)
    monkeypatch.setattr(main, "FONTS_DIR", fonts_dir)
    monkeypatch.setattr(main, "BUMPERS_DIR", bumpers_dir)
    monkeypatch.setattr(renderer, "DATA_DIR", data_dir)
    monkeypatch.setattr(renderer, "PROJECTS_DIR", projects_dir)
    monkeypatch.setattr(renderer, "WATERMARKS_DIR", watermarks_dir)
    monkeypatch.setattr(renderer, "FONTS_DIR", fonts_dir)
    monkeypatch.setattr(renderer, "BUMPERS_DIR", bumpers_dir)
    monkeypatch.setattr(llm, "DATA_DIR", data_dir)
    monkeypatch.setattr(broll, "DATA_DIR", data_dir)

    # Reset autopilot seen files, OAuth pending states & SQLite connection, then re-init schema in tmp_path
    autopilot.autopilot_manager._seen_files.clear()
    with oauth._STATE_LOCK:
        oauth._PENDING_STATES.clear()
    _close_store_conn()
    store.init_db()

    yield {
        "data_dir": data_dir,
        "projects_dir": projects_dir,
        "watermarks_dir": watermarks_dir,
        "bgm_dir": bgm_dir,
        "fonts_dir": fonts_dir,
        "bumpers_dir": bumpers_dir,
        "temp_renders_dir": temp_renders_dir,
        "db_path": db_path,
        "settings_path": settings_path,
        "brand_kits_path": brand_kits_path,
        "oauth_tokens_path": oauth_tokens_path,
    }

    _close_store_conn()
    autopilot.autopilot_manager._seen_files.clear()
    with oauth._STATE_LOCK:
        oauth._PENDING_STATES.clear()


@pytest.fixture()
def client(isolated_env: dict[str, Path]) -> Iterator[TestClient]:
    """FastAPI TestClient running 100% inside isolated tmp_path."""
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture()
def sample_project(
    isolated_env: dict[str, Path],
    _media_templates: dict[str, Path],
) -> Project:
    """Save a complete synthetic project with transcript, words, clips, hook_variants, WAV & MP4."""
    pid = "testproj01"
    pdir = isolated_env["projects_dir"] / pid
    pdir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(_media_templates["mp4"], pdir / "source.mp4")
    shutil.copy2(_media_templates["wav"], pdir / "audio.wav")

    now = store.utc_now_iso()
    transcript = [
        TranscriptSegment(
            id=1,
            start=0.0,
            end=4.0,
            text="Eh jadi jadi strategi bisnis ini rahasia sukses",
            speaker="Speaker 1",
            words=[
                WordTimestamp(word="Eh", start=0.10, end=0.35, speaker="Speaker 1"),
                WordTimestamp(word="jadi", start=0.50, end=0.80, speaker="Speaker 1"),
                WordTimestamp(word="jadi", start=0.90, end=1.20, speaker="Speaker 1"),
                WordTimestamp(word="strategi", start=1.35, end=1.90, speaker="Speaker 1"),
                WordTimestamp(word="bisnis", start=2.00, end=2.50, speaker="Speaker 1"),
                WordTimestamp(word="ini", start=2.60, end=2.90, speaker="Speaker 1"),
                WordTimestamp(word="rahasia", start=3.00, end=3.45, speaker="Speaker 1"),
                WordTimestamp(word="sukses", start=3.50, end=3.95, speaker="Speaker 1"),
            ],
        ),
        TranscriptSegment(
            id=2,
            start=4.1,
            end=9.5,
            text="Um you know profit naik 300% dalam 30 hari!",
            speaker="Speaker 2",
            words=[
                WordTimestamp(word="Um", start=4.20, end=4.45, speaker="Speaker 2"),
                WordTimestamp(word="you", start=4.60, end=4.80, speaker="Speaker 2"),
                WordTimestamp(word="know", start=4.85, end=5.10, speaker="Speaker 2"),
                WordTimestamp(word="profit", start=5.30, end=5.90, speaker="Speaker 2"),
                WordTimestamp(word="naik", start=6.00, end=6.50, speaker="Speaker 2"),
                WordTimestamp(word="300%", start=6.60, end=7.30, speaker="Speaker 2"),
                WordTimestamp(word="dalam", start=7.40, end=7.90, speaker="Speaker 2"),
                WordTimestamp(word="30", start=8.00, end=8.50, speaker="Speaker 2"),
                WordTimestamp(word="hari!", start=8.60, end=9.30, speaker="Speaker 2"),
            ],
        ),
    ]

    clip = ClipItem(
        id="clip0001",
        title="Rahasia Bisnis Naik 300%",
        start_time=0.0,
        end_time=9.5,
        viral_score=91,
        viral_reason="Hook angka kuat dan kontras jelas",
        hook_text="PROFIT NAIK 300%!",
        hook_subtext="Strategi praktis untuk kreator",
        hook_variants=[
            "PROFIT NAIK 300%!",
            "RAHASIA BISNIS 30 HARI",
            "JANGAN LEWATKAN STRATEGI INI",
        ],
        social_caption="Strategi bisnis yang sering dilewatkan kreator.",
        platform_copy={
            "tiktok": "Strategi cuan 30 hari! #bisnis",
            "reels": "Simpan video ini sebelum lupa.",
            "shorts": "Rahasia profit naik 300%",
        },
        hashtags=["#bisnis", "#podcast", "#klipdesk"],
        source_credit="Podcast Demo",
        camera_shots=[
            CameraShot(start_offset=0.0, end_offset=4.0, mode="single", target_x=0.35, label="Speaker 1"),
            CameraShot(start_offset=4.0, end_offset=9.5, mode="split-2", label="Speaker 1 + 2"),
        ],
        track_points=[
            TrackPoint(t=0.0, x=0.35, y=0.42, mode="single"),
            TrackPoint(t=4.5, x=0.65, y=0.42, mode="split-2"),
        ],
        style=ClipStyle(aspect_ratio="9:16", caption_emojis=True),
    )

    project = Project(
        id=pid,
        title="Podcast Strategi Bisnis Demo",
        source_type="upload",
        source_url="https://youtube.com/watch?v=demo123",
        status="ready",
        stage_message="Selesai",
        progress=100,
        created_at=now,
        updated_at=now,
        duration=10.0,
        width=160,
        height=90,
        language="id",
        video_filename="source.mp4",
        audio_filename="audio.wav",
        transcript=transcript,
        context_brief=ContextBrief(
            core_topic="Strategi bisnis digital",
            summary="Pembahasan cara menaikkan profit 300% secara organik.",
            target_audience="Kreator & founder",
            tone="Energik",
            key_themes=["bisnis", "profit", "konten"],
            narrative_arc="Masalah -> Rahasia -> Hasil",
        ),
        clips=[clip],
    )
    return store.save_project(project)

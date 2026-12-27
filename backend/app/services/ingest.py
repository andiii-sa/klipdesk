from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

import yt_dlp


def _ffmpeg_bin() -> str:
    try:
        from app.config import get_ffmpeg_bin

        val = get_ffmpeg_bin()
        if val:
            return str(val)
    except Exception:
        pass
    return os.getenv("KLIPDESK_FFMPEG_BIN", "").strip() or shutil.which("ffmpeg") or "ffmpeg"


def _ffprobe_bin() -> str:
    try:
        from app.config import get_ffprobe_bin

        val = get_ffprobe_bin()
        if val:
            return str(val)
    except Exception:
        pass
    return os.getenv("KLIPDESK_FFPROBE_BIN", "").strip() or shutil.which("ffprobe") or "ffprobe"


def probe_video(video_path: Path) -> dict:
    cmd = [
        _ffprobe_bin(),
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    info = json.loads(res.stdout)
    duration = float(info.get("format", {}).get("duration", 0.0) or 0.0)
    width = 0
    height = 0
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video":
            width = int(stream.get("width", 0) or 0)
            height = int(stream.get("height", 0) or 0)
            if duration <= 0 and stream.get("duration"):
                duration = float(stream["duration"])
            break
    return {"duration": duration, "width": width, "height": height}


def extract_audio_wav(video_path: Path, audio_path: Path) -> Path:
    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(audio_path),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return audio_path


def extract_thumbnail(video_path: Path, thumb_path: Path, duration: float) -> Optional[Path]:
    seek = min(5.0, max(0.5, duration * 0.2)) if duration > 1.0 else 0.0
    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-ss",
        f"{seek:.2f}",
        "-i",
        str(video_path),
        "-vframes",
        "1",
        "-vf",
        "scale=640:-2",
        "-q:v",
        "3",
        str(thumb_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode == 0 and thumb_path.exists():
        return thumb_path
    return None


def download_youtube_video(
    url: str,
    dest_dir: Path,
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> tuple[Path, str]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    output_template = str(dest_dir / "source.%(ext)s")

    def hook(d: dict) -> None:
        if not progress_cb:
            return
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = int((downloaded / total) * 100) if total > 0 else 10
            pct = max(5, min(95, pct))
            progress_cb(pct, f"Mengunduh video YouTube ({pct}%)...")
        elif status == "finished":
            progress_cb(96, "Menggabungkan audio & video...")

    ydl_opts: dict = {
        "format": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
    }
    ffmpeg_path = _ffmpeg_bin()
    if Path(ffmpeg_path).is_file():
        ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = info.get("title") or "YouTube Video"
        prepared = Path(ydl.prepare_filename(info))
        mp4_candidate = dest_dir / "source.mp4"
        if mp4_candidate.exists():
            return mp4_candidate, title
        if prepared.exists():
            return prepared, title
        # Fallback: find any source.* video file
        for p in sorted(dest_dir.glob("source.*")):
            if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}:
                return p, title
        raise RuntimeError("File video hasil unduhan YouTube tidak ditemukan.")

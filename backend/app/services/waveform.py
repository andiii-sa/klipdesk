from __future__ import annotations

import os
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Optional

import numpy as np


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


def _read_pcm_from_wav(wav_path: Path, start_time: float, clip_dur: float) -> Optional[np.ndarray]:
    """Fast direct seek & read of uncompressed PCM WAV into 1D float32 [-1..1]."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            nframes = wf.getnframes()
            if sr <= 0 or ch <= 0 or nframes <= 0 or sw not in (2, 4):
                return None

            start_frame = min(nframes, max(0, int(round(start_time * sr))))
            read_frames = max(1, int(round(clip_dur * sr)))
            end_frame = min(nframes, start_frame + read_frames)
            if end_frame <= start_frame:
                return np.zeros(0, dtype=np.float32)

            wf.setpos(start_frame)
            raw = wf.readframes(end_frame - start_frame)
    except Exception:
        return None

    if not raw:
        return np.zeros(0, dtype=np.float32)

    if sw == 2:
        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        pcm = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0

    if ch > 1:
        usable = (len(pcm) // ch) * ch
        if usable <= 0:
            return np.zeros(0, dtype=np.float32)
        pcm = pcm[:usable].reshape(-1, ch).mean(axis=1)
    return pcm


def _read_pcm_via_ffmpeg(media_path: Path, start_time: float, clip_dur: float) -> Optional[np.ndarray]:
    """Fallback FFmpeg fast-seek PCM extractor when WAV is missing or non-PCM."""
    cmd = [
        _ffmpeg_bin(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{start_time:.3f}",
        "-t",
        f"{clip_dur:.3f}",
        "-i",
        str(media_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "8000",
        "-f",
        "s16le",
        "pipe:1",
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=15)
        if res.returncode != 0 or not res.stdout:
            return None
        usable = (len(res.stdout) // 2) * 2
        if usable <= 0:
            return None
        return np.frombuffer(res.stdout[:usable], dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return None


def _resolve_fallback_media(audio_path: Path) -> Optional[Path]:
    """If audio.wav does not exist yet, look for sibling video file in the same project dir."""
    parent = audio_path.parent
    if not parent.is_dir():
        return None
    for candidate_name in ("source.mp4", "video.mp4", "source.mkv", "source.mov", "source.webm"):
        cand = parent / candidate_name
        if cand.is_file():
            return cand
    for ext in ("*.mp4", "*.mov", "*.mkv", "*.webm", "*.m4a", "*.mp3"):
        found = next(parent.glob(ext), None)
        if found and found.is_file():
            return found
    return None


def extract_waveform_peaks(
    audio_path: Path,
    start_time: float,
    end_time: float,
    num_bars: int = 160,
) -> list[float]:
    """Extract `num_bars` RMS waveform peaks normalized to [0.05 .. 1.0] for [start_time .. end_time].

    Reads directly from 16kHz (or any PCM) WAV in < 30ms via vectorized NumPy cumsum,
    with automatic FFmpeg fallback when the WAV file is missing or encoded differently.
    """
    bars = max(1, int(num_bars))
    clip_start = max(0.0, float(start_time))
    clip_end = max(clip_start + 0.05, float(end_time))
    clip_dur = clip_end - clip_start

    path = Path(audio_path)
    pcm: Optional[np.ndarray] = None

    if path.is_file():
        if path.suffix.lower() == ".wav":
            pcm = _read_pcm_from_wav(path, clip_start, clip_dur)
        if pcm is None:
            pcm = _read_pcm_via_ffmpeg(path, clip_start, clip_dur)
    else:
        fallback = _resolve_fallback_media(path)
        if fallback is not None:
            pcm = _read_pcm_via_ffmpeg(fallback, clip_start, clip_dur)

    if pcm is None or len(pcm) == 0:
        return [0.05] * bars

    n = len(pcm)
    if n < bars:
        # Upsample sparse audio cleanly across bars
        indices = np.linspace(0, n - 1, bars)
        rms = np.abs(np.interp(indices, np.arange(n), pcm))
    else:
        edges = np.linspace(0, n, bars + 1, dtype=np.int64)
        cs = np.empty(n + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(pcm.astype(np.float64) ** 2, out=cs[1:])
        counts = np.maximum(1, edges[1:] - edges[:-1])
        mean_sq = np.maximum(0.0, (cs[edges[1:]] - cs[edges[:-1]]) / counts)
        rms = np.sqrt(mean_sq)

    max_rms = float(np.max(rms))
    if max_rms <= 1e-6:
        return [0.05] * bars

    # Normalize cleanly to [0.05 .. 1.0] with slight perceptual lift for quiet speech visibility
    norm = np.clip(rms / max_rms, 0.0, 1.0)
    scaled = 0.05 + 0.95 * np.power(norm, 0.80)
    return [round(float(v), 4) for v in np.clip(scaled, 0.05, 1.0)]

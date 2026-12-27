from __future__ import annotations

import gc
import importlib
import platform
import sys
import threading
import wave
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from faster_whisper import WhisperModel

from app.models import TranscriptSegment, WordTimestamp

_MLX_REPO_MAP: dict[str, str] = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
}


def _is_apple_silicon() -> bool:
    return sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64")


def _try_import_mlx_whisper() -> Optional[Any]:
    if not _is_apple_silicon():
        return None
    try:
        return importlib.import_module("mlx_whisper")
    except Exception:
        return None


def _mlx_repo_for_model(model_size: str) -> str:
    return _MLX_REPO_MAP.get(model_size, f"mlx-community/whisper-{model_size}-mlx")


def detect_available_asr_engines() -> dict[str, bool]:
    """Return availability flags for supported local Whisper engines."""
    return {
        "faster-whisper": True,
        "mlx-whisper": _try_import_mlx_whisper() is not None,
    }


def _load_pcm16_wav_as_float32(audio_path: Path) -> np.ndarray:
    """Read 16kHz mono PCM16 WAV directly into float32 numpy array for faster-whisper.

    Avoids PyAV 19+ incompatibility where faster-whisper passes removed `metadata_errors`
    to `av.open(...)`.
    """
    with wave.open(str(audio_path), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"Format audio WAV tidak didukung (sample width={sampwidth}).")

    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    if sample_rate != 16000 and len(pcm) > 0:
        # Linear resample fallback if ever non-16kHz
        new_len = int(round(len(pcm) * 16000 / sample_rate))
        old_idx = np.linspace(0, len(pcm) - 1, num=len(pcm))
        new_idx = np.linspace(0, len(pcm) - 1, num=max(1, new_len))
        pcm = np.interp(new_idx, old_idx, pcm).astype(np.float32)
    return pcm


_model_cache: dict[str, WhisperModel] = {}
_model_lock = threading.Lock()


def _get_whisper_model(model_size: str) -> WhisperModel:
    with _model_lock:
        if model_size not in _model_cache:
            if _model_cache:
                _model_cache.clear()
                gc.collect()
            _model_cache[model_size] = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
            )
        return _model_cache[model_size]


def _transcribe_with_mlx(
    mlx_whisper: Any,
    audio_path: Path,
    model_size: str,
    lang_arg: Optional[str],
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> tuple[list[TranscriptSegment], str]:
    repo = _mlx_repo_for_model(model_size)
    if progress_cb:
        progress_cb(10, f"Mentranskrip audio via Apple Silicon MLX Whisper ({model_size})...")

    kwargs: dict[str, Any] = {
        "path_or_hf_repo": repo,
        "word_timestamps": True,
    }
    if lang_arg is not None:
        kwargs["language"] = lang_arg

    raw_result = mlx_whisper.transcribe(str(audio_path), **kwargs)
    detected_lang = str(raw_result.get("language") or (lang_arg or "id"))
    raw_segments = raw_result.get("segments") or []

    results: list[TranscriptSegment] = []
    for idx, seg in enumerate(raw_segments):
        words: list[WordTimestamp] = []
        for w in seg.get("words") or []:
            clean = str(w.get("word") or "").strip()
            if not clean:
                continue
            words.append(
                WordTimestamp(
                    word=clean,
                    start=round(float(w.get("start", seg.get("start", 0.0))), 3),
                    end=round(float(w.get("end", seg.get("end", 0.0))), 3),
                )
            )
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        results.append(
            TranscriptSegment(
                id=idx + 1,
                start=round(float(seg.get("start", 0.0)), 3),
                end=round(float(seg.get("end", 0.0)), 3),
                text=text,
                words=words,
            )
        )

    if progress_cb:
        progress_cb(99, f"Transkripsi MLX selesai ({len(results)} segmen, bahasa: {detected_lang}).")
    return results, detected_lang


def transcribe_audio(
    audio_path: Path,
    model_size: str = "small",
    language: str = "auto",
    total_duration: float = 0.0,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    asr_engine: str = "auto",
) -> tuple[list[TranscriptSegment], str]:
    lang_arg = None if language == "auto" else language

    # Optional Apple Silicon MLX acceleration when mlx_whisper is installed
    if asr_engine in ("auto", "mlx-whisper"):
        mlx_mod = _try_import_mlx_whisper()
        if mlx_mod is not None:
            try:
                return _transcribe_with_mlx(
                    mlx_whisper=mlx_mod,
                    audio_path=audio_path,
                    model_size=model_size,
                    lang_arg=lang_arg,
                    progress_cb=progress_cb,
                )
            except Exception:
                # Seamlessly fall back to faster-whisper if MLX fails (e.g. offline HF model fetch)
                if progress_cb:
                    progress_cb(8, "MLX Whisper gagal, beralih otomatis ke faster-whisper...")

    if progress_cb:
        progress_cb(5, f"Memuat model Whisper lokal ({model_size})...")

    model = _get_whisper_model(model_size)

    if progress_cb:
        progress_cb(12, "Mentranskrip audio dengan timestamp per kata...")

    audio_input = _load_pcm16_wav_as_float32(audio_path)

    segments_iter, info = model.transcribe(
        audio_input,
        language=lang_arg,
        beam_size=5,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
    )

    detected_lang = info.language or (lang_arg or "id")
    dur = total_duration or float(getattr(info, "duration", 0.0) or 0.0)

    results: list[TranscriptSegment] = []
    for idx, seg in enumerate(segments_iter):
        words: list[WordTimestamp] = []
        if seg.words:
            for w in seg.words:
                clean = (w.word or "").strip()
                if not clean:
                    continue
                words.append(
                    WordTimestamp(
                        word=clean,
                        start=round(float(w.start), 3),
                        end=round(float(w.end), 3),
                    )
                )
        text = (seg.text or "").strip()
        if not text:
            continue
        results.append(
            TranscriptSegment(
                id=idx + 1,
                start=round(float(seg.start), 3),
                end=round(float(seg.end), 3),
                text=text,
                words=words,
            )
        )
        if progress_cb and dur > 0:
            pct = 15 + int(min(1.0, seg.end / dur) * 82)
            progress_cb(pct, f"Mentranskrip audio ({pct}%)...")

    if progress_cb:
        progress_cb(99, f"Transkripsi selesai ({len(results)} segmen, bahasa: {detected_lang}).")

    return results, detected_lang

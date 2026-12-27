from __future__ import annotations

import asyncio
import functools
import importlib.util
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np

from app.config import PROJECTS_DIR, get_ffmpeg_bin
from app.models import AppSettings, ClipItem, Project

TARGET_SAMPLE_RATE = 48000
TARGET_CHANNELS = 2
FADE_SECONDS = 0.012  # 12ms anti-click fade-in/out
PEAK_TARGET_DBFS = -1.5
PEAK_TARGET_LINEAR = float(10.0 ** (PEAK_TARGET_DBFS / 20.0))  # ~0.8414
MAX_ATEMPO = 1.45
MIN_ATEMPO = 1.0

_OPENAI_VOICES: frozenset[str] = frozenset(
    {"alloy", "ash", "ballad", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer", "verse"}
)

_OPENAI_DEFAULT_VOICE: dict[str, str] = {
    "en": "coral",
    "id": "nova",
    "ms": "nova",
    "ja": "shimmer",
    "ko": "nova",
    "es": "coral",
}

_EDGE_TTS_VOICES: dict[str, str] = {
    "en": "en-US-AndrewMultilingualNeural",
    "id": "id-ID-ArdiNeural",
    "ms": "ms-MY-OsmanNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
    "es": "es-ES-AlvaroNeural",
}

# Verified macOS `say` voices per target language (first installed voice wins).
_MACOS_SAY_VOICES: dict[str, tuple[str, ...]] = {
    "id": ("Damayanti",),
    "en": ("Samantha", "Eddy (English (US))", "Daniel"),
    "ms": ("Amira",),
    "ja": ("Kyoko", "Eddy (Japanese (Japan))"),
    "ko": ("Yuna", "Eddy (Korean (South Korea))"),
    "es": ("Mónica", "Eddy (Spanish (Spain))", "Monica", "Paulina"),
}


@functools.lru_cache(maxsize=1)
def _list_macos_voices() -> frozenset[str]:
    say_bin = shutil.which("say") or ("/usr/bin/say" if Path("/usr/bin/say").is_file() else "")
    if not say_bin:
        return frozenset()
    try:
        res = subprocess.run([say_bin, "-v", "?"], capture_output=True, text=True, timeout=10)
        if res.returncode != 0:
            return frozenset()
        voices: set[str] = set()
        for line in res.stdout.splitlines():
            # Format: "Voice Name     xx_YY    # sample..."
            m = re.match(r"^(.*?)\s+[a-z]{2,3}_[A-Z]{2,3}\s+#", line)
            if m:
                vname = m.group(1).strip()
                if vname:
                    voices.add(vname)
        return frozenset(voices)
    except Exception:
        return frozenset()


def _resolve_macos_voice(target_lang: str, requested_voice: str) -> Optional[str]:
    installed = _list_macos_voices()
    if not installed:
        return None

    req = (requested_voice or "").strip()
    if req and req.lower() not in {"auto", "macos", "default"}:
        if req in installed:
            return req
        # Case-insensitive exact match
        lower_map = {v.lower(): v for v in installed}
        if req.lower() in lower_map:
            return lower_map[req.lower()]

    lang_key = (target_lang or "en").strip().lower()
    for candidate in _MACOS_SAY_VOICES.get(lang_key, _MACOS_SAY_VOICES["en"]):
        if candidate in installed:
            return candidate
    return None


def _convert_to_wav_48k_stereo(src_path: Path, dst_wav: Path, atempo: float = 1.0) -> Path:
    ffmpeg = get_ffmpeg_bin()
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_path),
        "-vn",
    ]
    tempo = float(atempo)
    if abs(tempo - 1.0) > 1e-3:
        clamped = max(0.5, min(2.0, tempo))
        cmd.extend(["-af", f"atempo={clamped:.4f}"])
    cmd.extend(
        [
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(TARGET_SAMPLE_RATE),
            "-ac",
            str(TARGET_CHANNELS),
            str(dst_wav),
        ]
    )
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if res.returncode != 0 or not dst_wav.exists():
        raise RuntimeError(f"FFmpeg konversi audio dubbing gagal: {res.stderr[-300:]}")
    return dst_wav


def _read_wav_float32_stereo(wav_path: Path) -> np.ndarray:
    with wave.open(str(wav_path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2 or sr != TARGET_SAMPLE_RATE or ch != TARGET_CHANNELS:
        raise ValueError(f"WAV format tidak sesuai 48kHz/16-bit/stereo: sr={sr}, ch={ch}, sw={sw}")
    if not raw:
        return np.zeros((0, TARGET_CHANNELS), dtype=np.float32)
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    usable = (len(pcm) // TARGET_CHANNELS) * TARGET_CHANNELS
    return pcm[:usable].reshape(-1, TARGET_CHANNELS)


def _write_wav_float32_stereo(samples: np.ndarray, dst_wav: Path) -> Path:
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_wav = dst_wav.with_name(f"{dst_wav.stem}.tmp{dst_wav.suffix}")
    pcm_i16 = np.clip(np.round(samples * 32767.0), -32768, 32767).astype(np.int16)
    try:
        with wave.open(str(tmp_wav), "wb") as wf:
            wf.setnchannels(TARGET_CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SAMPLE_RATE)
            wf.writeframes(pcm_i16.tobytes())
        tmp_wav.replace(dst_wav)
        return dst_wav
    except Exception:
        tmp_wav.unlink(missing_ok=True)
        raise


def _synthesize_openai_tts(
    text: str,
    target_lang: str,
    settings: AppSettings,
    voice: str,
    tmp_dir: Path,
    seg_idx: int,
) -> Path:
    api_key = (settings.openai_api_key or "").strip()
    if not api_key:
        raise RuntimeError("OpenAI API key tidak tersedia")

    base_url = (settings.openai_base_url or "https://api.openai.com/v1").strip().rstrip("/")
    url = f"{base_url}/audio/speech"
    req_voice = (voice or "").strip().lower()
    oa_voice = req_voice if req_voice in _OPENAI_VOICES else _OPENAI_DEFAULT_VOICE.get(target_lang, "coral")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    last_err: Optional[Exception] = None
    for model_name in ("gpt-4o-mini-tts", "tts-1"):
        payload = {
            "model": model_name,
            "voice": oa_voice,
            "input": text,
            "response_format": "wav",
        }
        try:
            with httpx.Client(timeout=45.0) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 200 and resp.content:
                raw_path = tmp_dir / f"seg_{seg_idx}_openai.wav"
                raw_path.write_bytes(resp.content)
                out_wav = tmp_dir / f"seg_{seg_idx}_48k.wav"
                return _convert_to_wav_48k_stereo(raw_path, out_wav)
            last_err = RuntimeError(f"OpenAI TTS HTTP {resp.status_code}: {resp.text[:200]}")
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"OpenAI TTS gagal: {last_err}")


def _run_coro_sync(coro: Any) -> Any:
    """Run an async coroutine safely whether or not an event loop is already running."""
    try:
        asyncio.get_running_loop()
        loop_running = True
    except RuntimeError:
        loop_running = False

    if not loop_running:
        return asyncio.run(coro)

    result_box: dict[str, Any] = {}
    err_box: dict[str, BaseException] = {}

    def _runner() -> None:
        try:
            result_box["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001
            err_box["err"] = exc

    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout=45.0)
    if t.is_alive():
        raise TimeoutError("edge-tts coroutine timeout")
    if "err" in err_box:
        raise err_box["err"]
    return result_box.get("value")


def _synthesize_edge_tts(
    text: str,
    target_lang: str,
    voice: str,
    tmp_dir: Path,
    seg_idx: int,
) -> Path:
    if importlib.util.find_spec("edge_tts") is None:
        raise RuntimeError("Modul edge_tts tidak terpasang")
    import edge_tts  # type: ignore[import-not-found]

    req = (voice or "").strip()
    if req and req.lower() not in {"auto", "macos"} and "Neural" in req:
        edge_voice = req
    else:
        edge_voice = _EDGE_TTS_VOICES.get(target_lang, _EDGE_TTS_VOICES["en"])

    raw_mp3 = tmp_dir / f"seg_{seg_idx}_edge.mp3"

    async def _save() -> None:
        comm = edge_tts.Communicate(text=text, voice=edge_voice)
        await comm.save(str(raw_mp3))

    _run_coro_sync(_save())
    if not raw_mp3.exists() or raw_mp3.stat().st_size == 0:
        raise RuntimeError("edge-tts tidak menghasilkan audio")
    out_wav = tmp_dir / f"seg_{seg_idx}_48k.wav"
    return _convert_to_wav_48k_stereo(raw_mp3, out_wav)


def _synthesize_macos_say(
    text: str,
    target_lang: str,
    voice: str,
    tmp_dir: Path,
    seg_idx: int,
) -> Path:
    say_bin = shutil.which("say") or ("/usr/bin/say" if Path("/usr/bin/say").is_file() else "")
    if not say_bin:
        raise RuntimeError("Binary macOS `say` tidak ditemukan di sistem ini.")

    txt_path = tmp_dir / f"seg_{seg_idx}.txt"
    txt_path.write_text(text, encoding="utf-8")
    raw_aiff = tmp_dir / f"seg_{seg_idx}_say.aiff"

    chosen_voice = _resolve_macos_voice(target_lang, voice)

    def _run_say(vname: Optional[str]) -> subprocess.CompletedProcess[str]:
        cmd = [say_bin]
        if vname:
            cmd.extend(["-v", vname])
        cmd.extend(["-f", str(txt_path), "-o", str(raw_aiff)])
        return subprocess.run(cmd, capture_output=True, text=True, timeout=45)

    res = _run_say(chosen_voice)
    if (res.returncode != 0 or not raw_aiff.exists()) and chosen_voice is not None:
        # Fallback to system default voice if the selected voice fails
        res = _run_say(None)
    if res.returncode != 0 or not raw_aiff.exists():
        raise RuntimeError(f"macOS say gagal: {res.stderr[-250:]}")

    out_wav = tmp_dir / f"seg_{seg_idx}_48k.wav"
    return _convert_to_wav_48k_stereo(raw_aiff, out_wav)


def _synthesize_segment_wav(
    text: str,
    target_lang: str,
    settings: AppSettings,
    voice: str,
    tmp_dir: Path,
    seg_idx: int,
) -> tuple[Path, str]:
    """Synthesize a single text segment via 3-layer fallback: OpenAI TTS -> edge-tts -> macOS say."""
    voice_norm = (voice or "auto").strip().lower()
    errors: list[str] = []

    # Layer 1: OpenAI TTS API
    if (settings.openai_api_key or "").strip() and voice_norm != "macos":
        try:
            wav_path = _synthesize_openai_tts(text, target_lang, settings, voice, tmp_dir, seg_idx)
            return wav_path, "openai_tts"
        except Exception as exc:
            errors.append(f"openai_tts: {exc}")

    # Layer 2: edge-tts (when installed & reachable)
    if voice_norm != "macos" and importlib.util.find_spec("edge_tts") is not None:
        try:
            wav_path = _synthesize_edge_tts(text, target_lang, voice, tmp_dir, seg_idx)
            return wav_path, "edge_tts"
        except Exception as exc:
            errors.append(f"edge_tts: {exc}")

    # Layer 3: macOS offline `say`
    try:
        wav_path = _synthesize_macos_say(text, target_lang, voice, tmp_dir, seg_idx)
        return wav_path, "macos_say"
    except Exception as exc:
        errors.append(f"macos_say: {exc}")

    raise RuntimeError("Semua engine dubbing gagal: " + " | ".join(errors))


def _collect_dub_segments(project: Project, clip: ClipItem) -> list[tuple[float, float, str]]:
    """Extract clip-relative (start, end, text) segments, prioritizing clip.translated_captions."""
    clip_start = float(clip.start_time)
    clip_end = float(clip.end_time)
    clip_dur = max(0.5, clip_end - clip_start)

    segments: list[tuple[float, float, str]] = []

    if clip.translated_captions:
        for line in clip.translated_captions:
            txt = (line.translated or line.original or "").strip()
            if not txt:
                continue
            s = float(line.start)
            e = float(line.end)
            # Detect project-absolute timestamps and convert to clip-relative
            if clip_start > 0.0 and s >= clip_start - 0.1 and e > clip_dur + 0.15:
                s -= clip_start
                e -= clip_start
            s = max(0.0, min(clip_dur, s))
            e = max(s + 0.1, min(clip_dur, e))
            if s < clip_dur - 0.02:
                segments.append((s, e, txt))

    if not segments and project.transcript:
        for seg in project.transcript:
            if seg.end <= clip_start or seg.start >= clip_end:
                continue
            txt = (seg.text or "").strip()
            if not txt:
                continue
            s = max(0.0, float(seg.start) - clip_start)
            e = min(clip_dur, float(seg.end) - clip_start)
            if e <= s:
                e = min(clip_dur, s + 0.2)
            if s < clip_dur - 0.02:
                segments.append((s, e, txt))

    segments.sort(key=lambda item: item[0])
    return segments


def _apply_edge_fades(audio: np.ndarray, fade_samples: int) -> np.ndarray:
    n = len(audio)
    if n == 0 or fade_samples <= 1:
        return audio
    f = min(fade_samples, n // 2)
    if f <= 1:
        return audio
    out = audio.copy()
    ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)[:, None]
    out[:f] *= ramp
    out[-f:] *= ramp[::-1]
    return out


def generate_clip_dub(
    project: Project,
    clip: ClipItem,
    target_lang: str,
    settings: AppSettings,
    voice: str = "auto",
) -> dict[str, Any]:
    """Generate a synchronized 48kHz stereo WAV dub track for a clip using 3-layer TTS fallback."""
    lang_clean = (target_lang or "en").strip().lower()
    if lang_clean not in {"en", "id", "ms", "ja", "ko", "es"}:
        lang_clean = "en"

    clip_duration = max(0.5, float(clip.end_time) - float(clip.start_time))
    segments = _collect_dub_segments(project, clip)
    if not segments:
        raise ValueError("Tidak ada segmen teks (translated_captions maupun transcript) untuk di-dub pada klip ini.")

    total_samples = max(1, int(round(clip_duration * TARGET_SAMPLE_RATE)))
    mix_buf = np.zeros((total_samples, TARGET_CHANNELS), dtype=np.float32)
    fade_samples = int(round(FADE_SECONDS * TARGET_SAMPLE_RATE))

    engine_counts: dict[str, int] = {}
    placed_count = 0

    with tempfile.TemporaryDirectory(prefix="klipdesk_dub_") as tmp_str:
        tmp_dir = Path(tmp_str)

        for idx, (seg_start, seg_end, text) in enumerate(segments):
            wav_path, engine = _synthesize_segment_wav(
                text=text,
                target_lang=lang_clean,
                settings=settings,
                voice=voice,
                tmp_dir=tmp_dir,
                seg_idx=idx,
            )
            seg_audio = _read_wav_float32_stereo(wav_path)
            if len(seg_audio) == 0:
                continue

            audio_dur = len(seg_audio) / float(TARGET_SAMPLE_RATE)
            slot_budget = max(0.35, (seg_end - seg_start) + 0.35)

            if audio_dur > slot_budget:
                raw_tempo = audio_dur / slot_budget
                tempo = max(MIN_ATEMPO, min(MAX_ATEMPO, raw_tempo))
                if tempo > 1.01:
                    sped_path = tmp_dir / f"seg_{idx}_tempo.wav"
                    _convert_to_wav_48k_stereo(wav_path, sped_path, atempo=tempo)
                    seg_audio = _read_wav_float32_stereo(sped_path)

            if len(seg_audio) == 0:
                continue

            start_idx = max(0, min(total_samples - 1, int(round(seg_start * TARGET_SAMPLE_RATE))))
            # Prevent overlap into the next segment's start offset
            if idx + 1 < len(segments):
                next_start_idx = int(round(segments[idx + 1][0] * TARGET_SAMPLE_RATE))
                max_end_idx = min(total_samples, max(start_idx + fade_samples * 2, next_start_idx))
            else:
                max_end_idx = total_samples

            avail = max_end_idx - start_idx
            if avail <= 0:
                continue
            if len(seg_audio) > avail:
                seg_audio = seg_audio[:avail]

            seg_audio = _apply_edge_fades(seg_audio, fade_samples)
            end_idx = start_idx + len(seg_audio)
            mix_buf[start_idx:end_idx] += seg_audio

            engine_counts[engine] = engine_counts.get(engine, 0) + 1
            placed_count += 1

    if placed_count == 0:
        raise RuntimeError("Tidak ada segmen audio dubbing yang berhasil disintesis.")

    # Smooth peak normalization to -1.5 dBFS
    peak = float(np.max(np.abs(mix_buf)))
    if peak > 1e-6:
        gain = PEAK_TARGET_LINEAR / peak
        # Avoid amplifying ultra-quiet noise floor excessively while normalizing normal speech cleanly
        gain = min(gain, 6.0)
        mix_buf = np.clip(mix_buf * gain, -1.0, 1.0)

    filename = f"dub_{clip.id}_{lang_clean}.wav"
    out_path = PROJECTS_DIR / project.id / filename
    _write_wav_float32_stereo(mix_buf, out_path)

    primary_engine = max(engine_counts.items(), key=lambda kv: kv[1])[0]
    return {
        "filename": filename,
        "engine": primary_engine,
        "segments_count": placed_count,
        "duration": round(clip_duration, 2),
    }

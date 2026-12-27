from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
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


BROADCAST_POLISH_FILTERS: tuple[str, ...] = (
    "highpass=f=80",
    "equalizer=f=280:t=q:w=1.2:g=-2",
    "equalizer=f=3200:t=q:w=1.0:g=2.5",
    "acompressor=threshold=-18dB:ratio=3:attack=10:release=120:makeup=2",
    "loudnorm=I=-14:TP=-1.5:LRA=9",
    "alimiter=limit=-1.0dB",
    "aresample=48000",
)


def build_voice_enhancement_filters(
    voice_denoise: str = "off",
    voice_dereverb: bool = False,
    audio_polish: bool = True,
) -> list[str]:
    """Build tested FFmpeg 9.x audio filter list for offline voice denoise, de-reverb, and broadcast mastering."""
    denoise_mode = str(voice_denoise or "off").strip().lower()
    filters: list[str] = []

    if denoise_mode == "light":
        filters.extend(
            [
                "adeclick=w=55:o=75",
                "afftdn=nf=-22:tn=1",
            ]
        )
    elif denoise_mode == "studio":
        filters.extend(
            [
                "adeclick=w=55:o=75",
                "afftdn=nf=-28:tn=1",
                "anlmdn=s=0.002:p=0.002:r=0.006:m=15",
                "speechnorm=e=6:r=0.0001:l=1",
            ]
        )

    if bool(voice_dereverb):
        # Spectral-gate + room-mode low-mid cleanup to attenuate room tail without chopping vocals
        filters.extend(
            [
                "agate=threshold=-38dB:ratio=2.2:attack=8:release=160:knee=4",
                "equalizer=f=320:t=q:w=1.4:g=-2.8",
                "equalizer=f=650:t=q:w=1.6:g=-1.5",
            ]
        )

    if bool(audio_polish):
        filters.extend(BROADCAST_POLISH_FILTERS)

    return filters


def build_voice_enhancement_chain(
    voice_denoise: str = "off",
    voice_dereverb: bool = False,
    audio_polish: bool = True,
) -> str:
    """Join voice enhancement filters into a comma-separated FFmpeg filtergraph string."""
    return ",".join(
        build_voice_enhancement_filters(
            voice_denoise=voice_denoise,
            voice_dereverb=voice_dereverb,
            audio_polish=audio_polish,
        )
    )


def _dereverb_channel_stft(
    signal: np.ndarray,
    sr: int,
    rt60_decay: float = 0.72,
    oversubtraction: float = 0.65,
    spectral_floor: float = 0.14,
) -> np.ndarray:
    """Pure-NumPy STFT spectral subtraction of exponential late-reverberation tail."""
    n_samples = len(signal)
    if n_samples < 512:
        return signal.astype(np.float32, copy=True)

    n_fft = 1024 if sr >= 24000 else 512
    hop = n_fft // 4
    win = np.hanning(n_fft).astype(np.float32)

    pad_len = n_fft
    padded = np.pad(signal.astype(np.float32), (pad_len, pad_len), mode="reflect")
    n_frames = max(1, 1 + (len(padded) - n_fft) // hop)

    # Frame extraction via stride trick
    frame_indices = np.arange(n_fft)[None, :] + (np.arange(n_frames) * hop)[:, None]
    frames = padded[frame_indices] * win[None, :]
    spec = np.fft.rfft(frames, axis=1)
    power = (spec.real * spec.real + spec.imag * spec.imag).astype(np.float32)

    # Estimate late reverberation power recursively with ~2-frame delay to preserve direct speech & early reflections
    delay_frames = 2
    decay = float(np.clip(rt60_decay, 0.30, 0.94))
    alpha_sub = float(np.clip(oversubtraction, 0.10, 1.25))
    floor = float(np.clip(spectral_floor, 0.05, 0.50))

    late_rev = np.zeros_like(power)
    prev_rev = np.zeros(power.shape[1], dtype=np.float32)
    for t in range(n_frames):
        src_t = t - delay_frames
        ref_pow = power[src_t] if src_t >= 0 else 0.0
        prev_rev = decay * prev_rev + (1.0 - decay) * ref_pow
        late_rev[t] = prev_rev

    # Wiener-style spectral gain with mild temporal smoothing to avoid musical noise
    raw_gain = np.clip(1.0 - alpha_sub * (late_rev / (power + 1e-10)), floor, 1.0)
    smooth_gain = np.empty_like(raw_gain)
    smooth_gain[0] = raw_gain[0]
    for t in range(1, n_frames):
        smooth_gain[t] = 0.65 * raw_gain[t] + 0.35 * smooth_gain[t - 1]

    enhanced_spec = spec * np.sqrt(smooth_gain)
    inv_frames = np.fft.irfft(enhanced_spec, n=n_fft, axis=1).astype(np.float32) * win[None, :]

    out = np.zeros(len(padded), dtype=np.float32)
    win_norm = np.zeros(len(padded), dtype=np.float32)
    win_sq = win * win
    for t in range(n_frames):
        st = t * hop
        out[st : st + n_fft] += inv_frames[t]
        win_norm[st : st + n_fft] += win_sq

    valid = win_norm > 1e-6
    out[valid] /= win_norm[valid]
    trimmed = out[pad_len : pad_len + n_samples]
    return np.clip(trimmed, -1.0, 1.0)


def apply_spectral_dereverb_wav(
    input_wav: Path,
    output_wav: Path,
    rt60_decay: float = 0.72,
    oversubtraction: float = 0.65,
    spectral_floor: float = 0.14,
) -> Path:
    """Apply pure-NumPy STFT exponential-tail spectral de-reverb to a PCM WAV file."""
    src_path = Path(input_wav)
    dst_path = Path(output_wav)
    dst_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_pcm: Optional[Path] = None
    read_path = src_path
    try:
        try:
            with wave.open(str(read_path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                raw = wf.readframes(wf.getnframes())
            if sw != 2:
                raise ValueError("Convert non-16bit WAV via FFmpeg")
        except Exception:
            # Transcode any input audio/WAV format cleanly to 16-bit PCM WAV first
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tmp_pcm = Path(tf.name)
            cmd = [
                _ffmpeg_bin(),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(src_path),
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "48000",
                str(tmp_pcm),
            ]
            subprocess.run(cmd, capture_output=True, text=True, check=True)
            with wave.open(str(tmp_pcm), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                raw = wf.readframes(wf.getnframes())

        pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if len(pcm) == 0:
            shutil.copy2(src_path, dst_path)
            return dst_path

        if ch > 1:
            usable = (len(pcm) // ch) * ch
            mat = pcm[:usable].reshape(-1, ch)
            out_mat = np.empty_like(mat)
            for c_i in range(ch):
                out_mat[:, c_i] = _dereverb_channel_stft(
                    mat[:, c_i],
                    sr=sr,
                    rt60_decay=rt60_decay,
                    oversubtraction=oversubtraction,
                    spectral_floor=spectral_floor,
                )
            out_pcm = out_mat.reshape(-1)
        else:
            out_pcm = _dereverb_channel_stft(
                pcm,
                sr=sr,
                rt60_decay=rt60_decay,
                oversubtraction=oversubtraction,
                spectral_floor=spectral_floor,
            )

        out_i16 = np.clip(np.round(out_pcm * 32767.0), -32768, 32767).astype(np.int16)
        with wave.open(str(dst_path), "wb") as wf_out:
            wf_out.setnchannels(ch)
            wf_out.setsampwidth(2)
            wf_out.setframerate(sr)
            wf_out.writeframes(out_i16.tobytes())
        return dst_path
    finally:
        if tmp_pcm and tmp_pcm.exists():
            tmp_pcm.unlink(missing_ok=True)


def enhance_audio_file(
    input_media: Path,
    output_audio: Path,
    voice_denoise: str = "off",
    voice_dereverb: bool = False,
    audio_polish: bool = True,
    use_spectral_dereverb: bool = False,
) -> Path:
    """Process an audio/video file through offline voice denoise, de-reverb, and broadcast mastering via FFmpeg."""
    src = Path(input_media)
    dst = Path(output_audio)
    dst.parent.mkdir(parents=True, exist_ok=True)

    filters = build_voice_enhancement_filters(
        voice_denoise=voice_denoise,
        voice_dereverb=voice_dereverb,
        audio_polish=audio_polish,
    )

    tmp_derev: Optional[Path] = None
    try:
        effective_input = src
        if use_spectral_dereverb and voice_dereverb:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                tmp_derev = Path(tf.name)
            apply_spectral_dereverb_wav(src, tmp_derev)
            effective_input = tmp_derev

        cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(effective_input),
            "-vn",
        ]
        if filters:
            cmd.extend(["-af", ",".join(filters)])
        if dst.suffix.lower() == ".wav":
            cmd.extend(["-acodec", "pcm_s16le", "-ar", "48000"])
        else:
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000"])
        cmd.append(str(dst))

        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg audio enhancement gagal: {res.stderr[-400:]}")
        return dst
    finally:
        if tmp_derev and tmp_derev.exists():
            tmp_derev.unlink(missing_ok=True)

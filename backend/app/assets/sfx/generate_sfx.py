from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000
OUT_DIR = Path(__file__).resolve().parent


def _write_stereo_wav(path: Path, left: np.ndarray, right: np.ndarray, sr: int = SR) -> None:
    stereo = np.stack([left, right], axis=1)
    peak = float(np.max(np.abs(stereo)))
    if peak > 0.99:
        stereo = stereo * (0.95 / peak)
    pcm = np.clip(np.round(stereo * 32767.0), -32768, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _stft_bandpass_sweep(
    noise: np.ndarray,
    center_freqs: np.ndarray,
    bandwidth_ratio: float,
    sr: int = SR,
    n_fft: int = 512,
    hop: int = 128,
) -> np.ndarray:
    """Apply a smooth time-varying Gaussian bandpass filter in STFT domain (zero instability)."""
    n = len(noise)
    pad = n_fft // 2
    padded = np.pad(noise, (pad, pad + n_fft), mode="constant")
    window = np.hanning(n_fft).astype(np.float64)
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)
    out = np.zeros(len(padded), dtype=np.float64)
    norm = np.zeros(len(padded), dtype=np.float64)

    n_frames = 1 + (n + pad) // hop
    for frame_i in range(n_frames):
        pos = frame_i * hop
        if pos + n_fft > len(padded):
            break
        seg = padded[pos : pos + n_fft] * window
        spec = np.fft.rfft(seg)

        t_idx = min(n - 1, max(0, pos))
        fc = max(60.0, float(center_freqs[t_idx]))
        sigma = max(45.0, fc * bandwidth_ratio)
        # Smooth Gaussian bandpass in log-frequency space for warm analog sweep
        log_dist = np.log2(np.maximum(freqs, 20.0) / fc)
        bw_oct = max(0.28, bandwidth_ratio * 1.45)
        gain = np.exp(-0.5 * (log_dist / bw_oct) ** 2)
        gain[freqs < 40.0] = 0.0
        # Gentle high-frequency rolloff above 12kHz to prevent harsh hiss
        hi_roll = 1.0 / (1.0 + (freqs / 11500.0) ** 4)
        filtered = np.fft.irfft(spec * gain * hi_roll, n=n_fft) * window

        out[pos : pos + n_fft] += filtered
        norm[pos : pos + n_fft] += window * window

    valid = norm > 1e-8
    out[valid] /= norm[valid]
    return out[pad : pad + n]


def _fade_edges(sig: np.ndarray, fade_in_ms: float = 4.0, fade_out_ms: float = 12.0, sr: int = SR) -> np.ndarray:
    out = sig.copy()
    fi = min(len(out) // 3, max(1, int(sr * fade_in_ms / 1000.0)))
    fo = min(len(out) // 2, max(1, int(sr * fade_out_ms / 1000.0)))
    out[:fi] *= 0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, fi)))
    out[-fo:] *= 0.5 * (1.0 + np.cos(np.pi * np.linspace(0.0, 1.0, fo)))
    return out


def generate_hook_pop(path: Path) -> None:
    """~0.18s subtle modern pitch-sweep pop + soft sub thump."""
    dur = 0.18
    n = int(SR * dur)
    t = np.linspace(0.0, dur, n, endpoint=False)

    # Layer 1: Clean upward-snap then settle pitch-sweep pop (210 -> 780 -> 390 Hz)
    f_pop = 360.0 + 440.0 * np.exp(-((t - 0.018) / 0.016) ** 2) - 150.0 * np.exp(-t / 0.008)
    phase_pop = 2.0 * np.pi * np.cumsum(f_pop) / SR
    env_pop = (1.0 - np.exp(-t / 0.0025)) * np.exp(-t / 0.032)
    pop_l = np.sin(phase_pop) * env_pop
    pop_r = np.sin(phase_pop * 1.003 + 0.08) * env_pop

    # Layer 2: Soft warm sub thump (135 Hz -> 52 Hz)
    f_sub = 52.0 + 83.0 * np.exp(-t / 0.028)
    phase_sub = 2.0 * np.pi * np.cumsum(f_sub) / SR
    env_sub = (1.0 - np.exp(-t / 0.004)) * np.exp(-t / 0.055)
    sub = np.tanh(1.35 * np.sin(phase_sub)) * env_sub * 0.62

    # Layer 3: Subtle tactile air transient
    rng = np.random.default_rng(4201)
    n_l = rng.standard_normal(n)
    n_r = rng.standard_normal(n)
    air_fc = np.full(n, 4200.0)
    air_l = _stft_bandpass_sweep(n_l, air_fc, 0.55) * np.exp(-t / 0.014) * 0.14
    air_r = _stft_bandpass_sweep(n_r, air_fc, 0.55) * np.exp(-t / 0.014) * 0.14

    left = _fade_edges(pop_l * 0.78 + sub + air_l, fade_in_ms=2.0, fade_out_ms=16.0)
    right = _fade_edges(pop_r * 0.78 + sub + air_r, fade_in_ms=2.0, fade_out_ms=16.0)

    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    target_peak = 0.72  # ~ -2.8 dBFS
    _write_stereo_wav(path, left * (target_peak / peak), right * (target_peak / peak))


def generate_whoosh_whip(path: Path) -> None:
    """~0.28s bandpass-filtered noise velocity whoosh with stereo motion sweep."""
    dur = 0.28
    n = int(SR * dur)
    t = np.linspace(0.0, dur, n, endpoint=False)
    u = t / dur

    # Peak velocity at 44% of duration (matching cut-the-curve power4 acceleration/deceleration)
    peak_u = 0.44
    bell = np.where(
        u <= peak_u,
        np.power(np.clip(u / peak_u, 0.0, 1.0), 2.1),
        np.power(np.clip((1.0 - u) / (1.0 - peak_u), 0.0, 1.0), 1.8),
    )

    center_freqs = 260.0 + 2450.0 * (bell ** 1.35)

    rng = np.random.default_rng(4202)
    raw_mid = rng.standard_normal(n)
    raw_side = rng.standard_normal(n)

    filt_mid = _stft_bandpass_sweep(raw_mid, center_freqs, bandwidth_ratio=0.42)
    filt_side = _stft_bandpass_sweep(raw_side, center_freqs * 1.12, bandwidth_ratio=0.52)

    # Subtle resonant air-core body sweep
    f_core = 160.0 + 460.0 * bell
    core = np.sin(2.0 * np.pi * np.cumsum(f_core) / SR) * (bell ** 1.4) * 0.16

    # Gentle L -> R pan across the whip
    pan = -0.32 + 0.64 * u  # -0.32 .. +0.32
    gain_l = np.sqrt(0.5 * (1.0 - pan))
    gain_r = np.sqrt(0.5 * (1.0 + pan))

    left = (filt_mid * 0.85 + filt_side * 0.25 + core) * bell * gain_l
    right = (filt_mid * 0.85 - filt_side * 0.25 + core) * bell * gain_r

    left = _fade_edges(left, fade_in_ms=6.0, fade_out_ms=22.0)
    right = _fade_edges(right, fade_in_ms=6.0, fade_out_ms=22.0)

    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    target_peak = 0.70  # ~ -3.1 dBFS
    _write_stereo_wav(path, left * (target_peak / peak), right * (target_peak / peak))


def generate_whoosh_soft(path: Path) -> None:
    """~0.32s airy soft optical whoosh."""
    dur = 0.32
    n = int(SR * dur)
    t = np.linspace(0.0, dur, n, endpoint=False)
    u = t / dur

    env = np.power(np.sin(np.pi * u), 1.55)
    center_freqs = 340.0 + 1120.0 * (env ** 1.15)

    rng = np.random.default_rng(4203)
    # Pink-ish gentle spectrum via 1-pole lowpass shaping on white noise
    w_l = rng.standard_normal(n)
    w_r = rng.standard_normal(n)

    band_l = _stft_bandpass_sweep(w_l, center_freqs, bandwidth_ratio=0.68)
    band_r = _stft_bandpass_sweep(w_r, center_freqs, bandwidth_ratio=0.68)

    # Airy upper shimmer layer (2.8k - 5.2k gentle breeze)
    shimmer_fc = 2800.0 + 1600.0 * env
    shim_l = _stft_bandpass_sweep(w_l, shimmer_fc, bandwidth_ratio=0.55) * 0.22
    shim_r = _stft_bandpass_sweep(w_r, shimmer_fc, bandwidth_ratio=0.55) * 0.22

    # 75% correlated mid + 25% airy stereo spread
    mid = 0.5 * ((band_l + shim_l) + (band_r + shim_r))
    side = 0.5 * ((band_l + shim_l) - (band_r + shim_r))

    left = _fade_edges((mid * 0.82 + side * 0.38) * env, fade_in_ms=10.0, fade_out_ms=28.0)
    right = _fade_edges((mid * 0.82 - side * 0.38) * env, fade_in_ms=10.0, fade_out_ms=28.0)

    peak = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-6)
    target_peak = 0.58  # ~ -4.7 dBFS (soft & airy)
    _write_stereo_wav(path, left * (target_peak / peak), right * (target_peak / peak))


def main() -> None:
    generate_hook_pop(OUT_DIR / "hook_pop.wav")
    generate_whoosh_whip(OUT_DIR / "whoosh_whip.wav")
    generate_whoosh_soft(OUT_DIR / "whoosh_soft.wav")


if __name__ == "__main__":
    main()

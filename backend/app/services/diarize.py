from __future__ import annotations

import wave
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np

from app.models import TranscriptSegment

_TARGET_SR = 16000
_N_FFT = 512
_FRAME_LEN = 400  # 25ms @ 16kHz
_HOP_LEN = 160    # 10ms @ 16kHz
_N_MELS = 26
_N_MFCC = 20
_MIN_SEG_DURATION = 0.4
_MAX_ANALYSIS_SEC = 4.0
_MAX_SPEAKERS_CAP = 6


def _hz_to_mel(hz: np.ndarray | float) -> np.ndarray | float:
    return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)


def _mel_to_hz(mel: np.ndarray | float) -> np.ndarray | float:
    return 700.0 * (10.0 ** (np.asarray(mel, dtype=np.float64) / 2595.0) - 1.0)


@lru_cache(maxsize=4)
def _mel_filterbank_and_dct(
    sample_rate: int = _TARGET_SR,
    n_fft: int = _N_FFT,
    n_mels: int = _N_MELS,
    n_mfcc: int = _N_MFCC,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build cached triangular mel filterbank (n_mels, n_bins), DCT-II (n_mfcc, n_mels), and freq bins."""
    n_bins = n_fft // 2 + 1
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)

    mel_low = float(_hz_to_mel(80.0))
    mel_high = float(_hz_to_mel(min(7600.0, sample_rate * 0.48)))
    mel_points = np.linspace(mel_low, mel_high, n_mels + 2)
    hz_points = _mel_to_hz(mel_points)
    bin_points = np.floor((n_fft + 1) * hz_points / sample_rate).astype(int)
    bin_points = np.clip(bin_points, 0, n_bins - 1)

    fb = np.zeros((n_mels, n_bins), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left = bin_points[m - 1]
        center = bin_points[m]
        right = bin_points[m + 1]
        if center <= left:
            center = min(n_bins - 1, left + 1)
        if right <= center:
            right = min(n_bins - 1, center + 1)
        if center > left:
            fb[m - 1, left:center] = np.linspace(0.0, 1.0, center - left, endpoint=False)
        if right > center:
            fb[m - 1, center:right] = np.linspace(1.0, 0.0, right - center, endpoint=False)
        if center < n_bins and fb[m - 1, center] == 0.0:
            fb[m - 1, center] = 1.0

    # Orthonormal DCT-II rows k = 1 .. n_mfcc (skipping c0 loudness energy)
    k = np.arange(1, n_mfcc + 1, dtype=np.float64)[:, None]
    n = np.arange(n_mels, dtype=np.float64)[None, :]
    dct = np.sqrt(2.0 / n_mels) * np.cos(np.pi * k * (n + 0.5) / n_mels)

    return fb.astype(np.float32), dct.astype(np.float32), freqs.astype(np.float32)


@lru_cache(maxsize=2)
def _hann_window(frame_len: int = _FRAME_LEN) -> np.ndarray:
    return np.hanning(frame_len).astype(np.float32)


def _load_wav_mono_float32(audio_path: Path) -> tuple[np.ndarray, int]:
    """Read PCM16 WAV into mono float32 numpy array (resampled to 16kHz if needed)."""
    with wave.open(str(audio_path), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if n_frames == 0 or not raw:
        return np.zeros(0, dtype=np.float32), _TARGET_SR
    if sampwidth != 2:
        raise ValueError(f"Format audio WAV tidak didukung untuk diarization (sample width={sampwidth}).")

    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    if sample_rate != _TARGET_SR and len(pcm) > 1:
        new_len = max(1, int(round(len(pcm) * _TARGET_SR / sample_rate)))
        old_idx = np.linspace(0, len(pcm) - 1, num=len(pcm))
        new_idx = np.linspace(0, len(pcm) - 1, num=new_len)
        pcm = np.interp(new_idx, old_idx, pcm).astype(np.float32)
        sample_rate = _TARGET_SR
    return pcm, sample_rate


def _compute_deltas(feat: np.ndarray, width: int = 2) -> np.ndarray:
    """Fast vectorized regression delta (first/second derivative) along time axis 0."""
    t_len = feat.shape[0]
    if t_len <= 1:
        return np.zeros_like(feat, dtype=np.float32)
    if t_len == 2:
        diff = feat[1:2] - feat[0:1]
        return np.vstack([diff, diff]).astype(np.float32)

    w = min(width, t_len - 1)
    padded = np.pad(feat, ((w, w), (0, 0)), mode="edge")
    num = np.zeros_like(feat, dtype=np.float64)
    denom = 0.0
    for step in range(1, w + 1):
        num += step * (padded[w + step : w + step + t_len] - padded[w - step : w - step + t_len])
        denom += 2.0 * step * step
    return (num / max(denom, 1.0)).astype(np.float32)


def _estimate_log_pitch_stats(frames: np.ndarray, sample_rate: int = _TARGET_SR) -> tuple[float, float]:
    """Fast vectorized autocorrelation log2-pitch estimator across voiced frames (70Hz - 400Hz).

    Returns (median_log2_f0_rel_160hz, std_log2_f0).
    """
    if frames.shape[0] == 0:
        return 0.0, 0.0
    if frames.shape[0] > 24:
        idx = np.linspace(0, frames.shape[0] - 1, num=24, dtype=int)
        sub = frames[idx]
    else:
        sub = frames

    sub = sub - sub.mean(axis=1, keepdims=True)
    n_len = sub.shape[1]
    fft_size = 1 << (2 * n_len - 1).bit_length()
    spec = np.fft.rfft(sub, n=fft_size, axis=1)
    acf = np.fft.irfft(spec * np.conj(spec), n=fft_size, axis=1)[:, :n_len]

    lag_min = max(1, int(sample_rate / 400.0))  # 400 Hz
    lag_max = min(n_len - 1, int(sample_rate / 70.0))  # 70 Hz
    if lag_max <= lag_min:
        return 0.0, 0.0

    r0 = acf[:, 0] + 1e-10
    search = acf[:, lag_min:lag_max]
    best_rel = np.argmax(search, axis=1)
    peak_val = search[np.arange(search.shape[0]), best_rel] / r0
    voiced = peak_val > 0.25
    if not np.any(voiced):
        return 0.0, 0.0

    lags = (best_rel[voiced] + lag_min).astype(np.float64)
    pitches = np.maximum(sample_rate / lags, 60.0)
    log_pitches = np.log2(pitches / 160.0)
    return float(np.median(log_pitches)), float(np.std(log_pitches))


def extract_segment_embedding(samples: np.ndarray, sample_rate: int = _TARGET_SR) -> Optional[np.ndarray]:
    """Extract a 128-dim L2-normalized Voiceprint Embedding Supervector from a speech segment.

    Features (128 dims total, pure NumPy):
      - 20 MFCC (c1..c20) mean + std (40 dims)
      - 20 Delta-MFCC (first derivative) mean + std (40 dims)
      - 20 Delta2-MFCC (second derivative) mean + std (40 dims)
      - Log2 pitch F0 (median + std), ZCR (mean + std),
        Log2 spectral centroid (mean + std), Log2 spectral rolloff 85% (mean + std) (8 dims)
    """
    if samples.size < _FRAME_LEN:
        return None

    # Cap analyzed window to _MAX_ANALYSIS_SEC from the middle of long segments for speed
    max_samples = int(_MAX_ANALYSIS_SEC * sample_rate)
    if samples.size > max_samples:
        start = (samples.size - max_samples) // 2
        samples = samples[start : start + max_samples]

    overall_rms = float(np.sqrt(np.mean(samples * samples)))
    if overall_rms < 1e-4:
        return None

    hop = _HOP_LEN
    n_frames = 1 + (samples.size - _FRAME_LEN) // hop
    if n_frames <= 0:
        return None

    if n_frames > 160:
        step_frames = max(1, n_frames // 160)
        hop = _HOP_LEN * step_frames
        n_frames = 1 + (samples.size - _FRAME_LEN) // hop

    itemsize = samples.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        samples,
        shape=(n_frames, _FRAME_LEN),
        strides=(hop * itemsize, itemsize),
    )

    # Voice activity filter: keep frames above 20% of median RMS
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1))
    med_rms = float(np.median(frame_rms))
    active_mask = frame_rms >= max(1e-4, med_rms * 0.20)
    if not np.any(active_mask):
        return None
    active_frames = np.array(frames[active_mask], dtype=np.float32, copy=True)

    # 1. Pitch F0 (log2 median + std)
    log_f0_med, log_f0_std = _estimate_log_pitch_stats(active_frames, sample_rate)

    # 2. Zero-crossing rate (mean + std)
    signs = active_frames >= 0.0
    zcr_per_frame = np.mean(signs[:, 1:] != signs[:, :-1], axis=1)
    zcr_mean = float(np.mean(zcr_per_frame))
    zcr_std = float(np.std(zcr_per_frame))

    # 3. Pre-emphasis + Hann window -> power spectrum -> 20 MFCC + Δ + Δ²
    window = _hann_window(_FRAME_LEN)
    emphasized = np.empty_like(active_frames)
    emphasized[:, 0] = active_frames[:, 0]
    emphasized[:, 1:] = active_frames[:, 1:] - 0.97 * active_frames[:, :-1]
    windowed = emphasized * window[None, :]

    spec = np.fft.rfft(windowed, n=_N_FFT, axis=1)
    mag = np.abs(spec)
    power = (mag * mag) / _N_FFT

    fb, dct, freqs = _mel_filterbank_and_dct(sample_rate, _N_FFT, _N_MELS, _N_MFCC)

    mel_energy = np.maximum(power @ fb.T, 1e-10)
    log_mel = np.log(mel_energy)
    log_mel = log_mel - np.mean(log_mel, axis=1, keepdims=True)
    mfcc = log_mel @ dct.T  # (T, 20)

    delta1 = _compute_deltas(mfcc, width=2)
    delta2 = _compute_deltas(delta1, width=2)

    mfcc_mean = np.mean(mfcc, axis=0)
    mfcc_mean[0] *= 0.65  # Temper c1 spectral tilt so formant peaks dominate identity
    mfcc_std = np.std(mfcc, axis=0) * 0.35

    d1_mean = np.mean(delta1, axis=0) * 0.25
    d1_std = np.std(delta1, axis=0) * 0.30

    d2_mean = np.mean(delta2, axis=0) * 0.18
    d2_std = np.std(delta2, axis=0) * 0.22

    # 4. Spectral centroid & 85% rolloff (log2 mean + std) on un-emphasized spectrum
    raw_spec = np.abs(np.fft.rfft(active_frames * window[None, :], n=_N_FFT, axis=1))
    mag_sum = np.sum(raw_spec, axis=1) + 1e-10
    centroid_per_frame = np.maximum((raw_spec @ freqs) / mag_sum, 100.0)
    log_centroid = np.log2(centroid_per_frame / 1500.0)
    cent_mean = float(np.mean(log_centroid))
    cent_std = float(np.std(log_centroid))

    cum_energy = np.cumsum(raw_spec, axis=1)
    thresh = 0.85 * cum_energy[:, -1:]
    rolloff_idx = np.argmax(cum_energy >= thresh, axis=1)
    rolloff_per_frame = np.maximum(freqs[rolloff_idx], 200.0)
    log_rolloff = np.log2(rolloff_per_frame / 3500.0)
    roll_mean = float(np.mean(log_rolloff))
    roll_std = float(np.std(log_rolloff))

    aux = np.array(
        [
            3.2 * log_f0_med,
            1.2 * log_f0_std,
            7.5 * (zcr_mean - 0.12),
            3.5 * zcr_std,
            2.2 * cent_mean,
            1.0 * cent_std,
            2.2 * roll_mean,
            1.0 * roll_std,
        ],
        dtype=np.float32,
    )

    vec = np.concatenate(
        [
            mfcc_mean.astype(np.float32),
            mfcc_std.astype(np.float32),
            d1_mean.astype(np.float32),
            d1_std.astype(np.float32),
            d2_mean.astype(np.float32),
            d2_std.astype(np.float32),
            aux,
        ]
    )
    norm = float(np.linalg.norm(vec))
    if norm < 1e-8 or not np.isfinite(norm):
        return None
    return (vec / norm).astype(np.float32)


def _compute_cluster_centroids(
    embeddings: np.ndarray,
    durations: np.ndarray,
    labels: list[int],
    k: int,
) -> np.ndarray:
    dim = embeddings.shape[1]
    centroids = np.zeros((k, dim), dtype=np.float64)
    for cid in range(k):
        mask = np.array([lbl == cid for lbl in labels], dtype=bool)
        if not np.any(mask):
            continue
        weighted = np.sum(embeddings[mask] * durations[mask, None], axis=0)
        nrm = float(np.linalg.norm(weighted))
        if nrm > 1e-10:
            centroids[cid] = weighted / nrm
    return centroids


def _refine_kmedoids_cosine(
    embeddings: np.ndarray,
    durations: np.ndarray,
    labels: list[int],
    n_iters: int = 4,
) -> list[int]:
    """Refine agglomerative clusters using duration-weighted cosine k-medoids + centroid blend."""
    unique_ids = sorted(set(labels))
    k = len(unique_ids)
    n = embeddings.shape[0]
    if k <= 1 or n <= k:
        return labels

    remap = {old: idx for idx, old in enumerate(unique_ids)}
    cur_labels = [remap[lbl] for lbl in labels]

    # Precompute pairwise cosine similarity only if n is reasonable (<= 1200 segments)
    use_medoids = n <= 1200
    sim_mat = (embeddings @ embeddings.T) if use_medoids else None

    for _ in range(n_iters):
        centroids = _compute_cluster_centroids(embeddings, durations, cur_labels, k)
        anchors = centroids.copy()

        if use_medoids and sim_mat is not None:
            for cid in range(k):
                members = [idx for idx, lbl in enumerate(cur_labels) if lbl == cid]
                if not members:
                    continue
                sub_sim = sim_mat[np.ix_(members, members)]
                sub_w = durations[members]
                scores = sub_sim @ sub_w
                medoid_idx = members[int(np.argmax(scores))]
                blended = 0.65 * centroids[cid] + 0.35 * embeddings[medoid_idx]
                b_norm = float(np.linalg.norm(blended))
                if b_norm > 1e-10:
                    anchors[cid] = blended / b_norm

        sims = embeddings @ anchors.T  # (n, k)
        new_labels = [int(x) for x in np.argmax(sims, axis=1)]

        # Guard against collapsing an existing cluster to empty
        if len(set(new_labels)) < k:
            break
        if new_labels == cur_labels:
            break
        cur_labels = new_labels

    return cur_labels


def _agglomerative_cluster_cosine(
    embeddings: np.ndarray,
    durations: np.ndarray,
    max_speakers: int = _MAX_SPEAKERS_CAP,
    merge_threshold: float = 0.28,
) -> list[int]:
    """Duration-weighted cosine agglomerative clustering into 1..max_speakers (up to 6) + k-medoids refinement."""
    n = embeddings.shape[0]
    if n <= 1:
        return [0] * n

    max_speakers = max(1, min(_MAX_SPEAKERS_CAP, int(max_speakers)))

    clusters: list[list[int]] = [[i] for i in range(n)]
    sums = embeddings.astype(np.float64) * durations[:, None]
    weights = durations.astype(np.float64).copy()

    def _centroids_from_sums(s_mat: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(s_mat, axis=1, keepdims=True)
        return s_mat / np.maximum(norms, 1e-10)

    while len(clusters) > 1:
        centroids = _centroids_from_sums(sums)
        sim = centroids @ centroids.T
        np.fill_diagonal(sim, -2.0)
        flat_idx = int(np.argmax(sim))
        k = len(clusters)
        i, j = divmod(flat_idx, k)
        min_dist = 1.0 - float(sim[i, j])

        if len(clusters) <= max_speakers and min_dist > merge_threshold:
            break

        if i > j:
            i, j = j, i
        clusters[i].extend(clusters[j])
        sums[i] = sums[i] + sums[j]
        weights[i] = weights[i] + weights[j]
        del clusters[j]
        sums = np.delete(sums, j, axis=0)
        weights = np.delete(weights, j, axis=0)

    # Absorb tiny noise outlier clusters (< 1.5s and < 4% of speech) into nearest cluster
    total_dur = float(np.sum(durations))
    while len(clusters) > 1:
        tiny_idx = -1
        for idx, w in enumerate(weights):
            if w < 1.5 and total_dur > 0 and (w / total_dur) < 0.04:
                tiny_idx = idx
                break
        if tiny_idx == -1:
            break
        centroids = _centroids_from_sums(sums)
        sims = centroids @ centroids[tiny_idx]
        sims[tiny_idx] = -2.0
        target = int(np.argmax(sims))
        if (1.0 - float(sims[target])) > 0.62:
            break
        clusters[target].extend(clusters[tiny_idx])
        sums[target] = sums[target] + sums[tiny_idx]
        weights[target] = weights[target] + weights[tiny_idx]
        del clusters[tiny_idx]
        sums = np.delete(sums, tiny_idx, axis=0)
        weights = np.delete(weights, tiny_idx, axis=0)

    labels = [0] * n
    for cid, members in enumerate(clusters):
        for m in members:
            labels[m] = cid

    return _refine_kmedoids_cosine(embeddings, durations, labels)


def _viterbi_hmm_smooth(
    embeddings: np.ndarray,
    durations: np.ndarray,
    starts: list[float],
    ends: list[float],
    labels: list[int],
) -> tuple[list[int], np.ndarray]:
    """Viterbi temporal HMM smoothing to prevent speaker flicker on brief interjections.

    Returns (smoothed_labels, speaker_centroids).
    """
    unique_ids = sorted(set(labels))
    k = len(unique_ids)
    n = embeddings.shape[0]
    remap = {old: idx for idx, old in enumerate(unique_ids)}
    mapped = [remap[lbl] for lbl in labels]
    centroids = _compute_cluster_centroids(embeddings, durations, mapped, k)

    if k <= 1 or n < 3:
        return mapped, centroids

    # Cosine similarity emissions scaled to log-likelihood domain
    beta = 6.5
    emit = beta * (embeddings.astype(np.float64) @ centroids.T)  # (n, k)

    dp = np.full((n, k), -1e18, dtype=np.float64)
    back = np.zeros((n, k), dtype=np.int32)
    dp[0] = emit[0]

    for t in range(1, n):
        gap = max(0.0, starts[t] - ends[t - 1])
        seg_dur = float(durations[t])
        # Stronger stay bias on very short interjections so brief laughter/uh-huh doesn't flicker
        if seg_dur < 1.2 and gap < 0.45:
            switch_penalty = 0.65
        elif seg_dur < 2.2 and gap < 0.8:
            switch_penalty = 0.30
        else:
            switch_penalty = 0.12

        for cur_s in range(k):
            scores = dp[t - 1] - switch_penalty
            scores[cur_s] = dp[t - 1, cur_s]  # No penalty for staying on same speaker
            best_prev = int(np.argmax(scores))
            dp[t, cur_s] = scores[best_prev] + emit[t, cur_s]
            back[t, cur_s] = best_prev

    path = [0] * n
    path[n - 1] = int(np.argmax(dp[n - 1]))
    for t in range(n - 2, -1, -1):
        path[t] = int(back[t + 1, path[t + 1]])

    return path, centroids


def _detect_segment_overlap(
    pcm: np.ndarray,
    sr: int,
    seg_start: float,
    seg_end: float,
    emb: np.ndarray,
    centroids: np.ndarray,
) -> bool:
    """Detect probable cross-talk/overlap inside a segment via dual-centroid affinity + energy transition."""
    k = centroids.shape[0]
    if k < 2:
        return False
    dur = seg_end - seg_start
    if dur < 0.8:
        return False

    sims = np.sort(emb.astype(np.float64) @ centroids.T)
    top1 = float(sims[-1])
    top2 = float(sims[-2])
    # Only run deeper split-window check if acoustic signature sits close to >= 2 speakers
    if top2 < 0.48 or (top1 - top2) > 0.065:
        return False

    s_idx = max(0, int(round(seg_start * sr)))
    e_idx = min(pcm.size, int(round(seg_end * sr)))
    mid_idx = (s_idx + e_idx) // 2
    if (mid_idx - s_idx) < _FRAME_LEN or (e_idx - mid_idx) < _FRAME_LEN:
        return False

    emb_a = extract_segment_embedding(pcm[s_idx:mid_idx], sr)
    emb_b = extract_segment_embedding(pcm[mid_idx:e_idx], sr)
    if emb_a is None or emb_b is None:
        return False

    split_dist = 1.0 - float(np.dot(emb_a, emb_b))
    if split_dist <= 0.22:
        return False

    # Check rapid energy transition across 50ms sub-windows
    win = max(1, int(0.05 * sr))
    seg_pcm = pcm[s_idx:e_idx]
    n_sub = seg_pcm.size // win
    if n_sub < 4:
        return False
    sub_rms = np.sqrt(np.mean(seg_pcm[: n_sub * win].reshape(n_sub, win) ** 2, axis=1))
    mean_rms = float(np.mean(sub_rms)) + 1e-8
    energy_flux = float(np.mean(np.abs(np.diff(sub_rms)))) / mean_rms
    return energy_flux >= 0.35


def diarize_transcript(
    audio_path: Path,
    segments: list[TranscriptSegment],
    max_speakers: int = _MAX_SPEAKERS_CAP,
    merge_threshold: float = 0.28,
) -> list[TranscriptSegment]:
    """Assign SPEAKER_00..SPEAKER_05 labels offline using Voiceprint Supervectors + HMM smoothing.

    Updates `seg.speaker`, `seg.overlap`, and propagates speaker to every `w.speaker` in `seg.words`.
    100% backward-compatible with existing pipeline callers; never crashes on silence or missing audio.
    """
    if not segments:
        return segments

    def _assign_default() -> list[TranscriptSegment]:
        for seg in segments:
            seg.speaker = "SPEAKER_00"
            seg.overlap = False
            for w in seg.words:
                w.speaker = "SPEAKER_00"
        return segments

    if not audio_path or not Path(audio_path).is_file():
        return _assign_default()

    try:
        pcm, sr = _load_wav_mono_float32(Path(audio_path))
    except Exception:
        return _assign_default()

    if pcm.size < _FRAME_LEN:
        return _assign_default()

    embedded_indices: list[int] = []
    embedded_vecs: list[np.ndarray] = []
    embedded_durs: list[float] = []
    embedded_starts: list[float] = []
    embedded_ends: list[float] = []
    embedded_midpoints: list[float] = []

    for idx, seg in enumerate(segments):
        s_t = float(seg.start)
        e_t = float(seg.end)
        dur = e_t - s_t
        if dur < _MIN_SEG_DURATION:
            continue
        s_idx = max(0, int(round(s_t * sr)))
        e_idx = min(pcm.size, int(round(e_t * sr)))
        if e_idx - s_idx < _FRAME_LEN:
            continue
        emb = extract_segment_embedding(pcm[s_idx:e_idx], sr)
        if emb is None:
            continue
        embedded_indices.append(idx)
        embedded_vecs.append(emb)
        embedded_durs.append(dur)
        embedded_starts.append(s_t)
        embedded_ends.append(e_t)
        embedded_midpoints.append(0.5 * (s_t + e_t))

    if len(embedded_vecs) <= 1:
        return _assign_default()

    emb_matrix = np.vstack(embedded_vecs)
    dur_array = np.array(embedded_durs, dtype=np.float64)

    raw_labels = _agglomerative_cluster_cosine(
        emb_matrix,
        dur_array,
        max_speakers=max_speakers,
        merge_threshold=merge_threshold,
    )

    smoothed_labels, centroids = _viterbi_hmm_smooth(
        emb_matrix,
        dur_array,
        embedded_starts,
        embedded_ends,
        raw_labels,
    )

    # Order speaker labels by chronological first appearance (SPEAKER_00, SPEAKER_01, ...)
    order_map: dict[int, str] = {}
    seg_speakers: dict[int, str] = {}
    seg_overlaps: dict[int, bool] = {}

    for pos, (seg_idx, cid) in enumerate(zip(embedded_indices, smoothed_labels)):
        if cid not in order_map:
            order_map[cid] = f"SPEAKER_{len(order_map):02d}"
        seg_speakers[seg_idx] = order_map[cid]
        seg_overlaps[seg_idx] = _detect_segment_overlap(
            pcm,
            sr,
            embedded_starts[pos],
            embedded_ends[pos],
            emb_matrix[pos],
            centroids,
        )

    # Assign labels to every segment (short/silent segments inherit nearest embedded segment)
    mid_arr = np.array(embedded_midpoints, dtype=np.float64)
    for idx, seg in enumerate(segments):
        if idx in seg_speakers:
            spk = seg_speakers[idx]
            ov = seg_overlaps.get(idx, False)
        else:
            mid = 0.5 * (float(seg.start) + float(seg.end))
            nearest_pos = int(np.argmin(np.abs(mid_arr - mid)))
            nearest_seg_idx = embedded_indices[nearest_pos]
            spk = seg_speakers[nearest_seg_idx]
            ov = False
        seg.speaker = spk
        seg.overlap = ov
        for w in seg.words:
            w.speaker = spk

    # Also mark explicit timestamp overlap between adjacent distinct speakers
    for idx in range(1, len(segments)):
        prev_seg = segments[idx - 1]
        cur_seg = segments[idx]
        if prev_seg.speaker != cur_seg.speaker and float(cur_seg.start) < float(prev_seg.end) - 0.05:
            prev_seg.overlap = True
            cur_seg.overlap = True

    return segments

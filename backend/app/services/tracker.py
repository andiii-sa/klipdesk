from __future__ import annotations

import math
import os
import shutil
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, get_args

import cv2
import numpy as np

from app.models import CameraShot, TrackPoint, TranscriptSegment

YUNET_MODEL_PATH = Path(__file__).resolve().parents[1] / "assets" / "face_detection_yunet_2023mar.onnx"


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


def _try_init_mediapipe_facemesh() -> Any:
    """Safely initialize optional MediaPipe FaceMesh hook if mediapipe is installed locally."""
    try:
        import mediapipe as mp  # type: ignore

        solutions = getattr(mp, "solutions", None)
        if solutions is None or not hasattr(solutions, "face_mesh"):
            return None
        return solutions.face_mesh.FaceMesh(
            static_image_mode=True,
            max_num_faces=1,
            refine_landmarks=False,
            min_detection_confidence=0.45,
        )
    except Exception:
        return None


@dataclass
class _DetectedFace:
    cx: float  # normalized 0..1
    cy: float  # normalized 0..1
    w: float   # normalized 0..1
    h: float   # normalized 0..1
    score: float
    mouth_patch: Optional[np.ndarray]
    mouth_open_score: float
    mouth_roi_u8: Optional[np.ndarray] = None  # calibrated 48x32 uint8 grayscale ROI
    lip_aperture_ratio: float = 0.0


@dataclass
class _FrameDecision:
    t: float
    scene_id: int
    mode: str  # "single" | "split-2" | "wide-2" | "split-3" | "grid-4"
    target_x: float
    target_y: float
    speaker_1_x: float
    speaker_1_y: float
    speaker_2_x: float
    speaker_2_y: float
    label: str
    target_zoom: float = 1.0
    speakers: list[dict[str, float]] = field(default_factory=list)
    active_speaker: Optional[str] = None


def _allowed_modes(model_cls: type) -> set[str]:
    mode_field = model_cls.model_fields.get("mode")
    if mode_field is None:
        return {"single", "split-2", "wide-2"}
    args = get_args(mode_field.annotation)
    return {str(a) for a in args} if args else {"single", "split-2", "wide-2"}


def _supports_layout_mode(mode: str) -> bool:
    return mode in _allowed_modes(TrackPoint) and mode in _allowed_modes(CameraShot)


def _load_audio_energy_buckets(
    audio_path: Optional[Path],
    clip_start: float,
    clip_dur: float,
    sample_fps: float,
    source_video: Optional[Path] = None,
) -> list[float]:
    n_buckets = max(1, int(round(clip_dur * sample_fps)))
    pcm: Optional[np.ndarray] = None
    sr = 16000

    if audio_path and audio_path.exists():
        try:
            with wave.open(str(audio_path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                if sw == 2 and sr > 0:
                    start_frame = max(0, int(clip_start * sr))
                    total_frames = int(clip_dur * sr)
                    wf.setpos(min(start_frame, wf.getnframes()))
                    raw = wf.readframes(total_frames)
                    if raw:
                        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                        if ch > 1:
                            usable = (len(arr) // ch) * ch
                            arr = arr[:usable].reshape(-1, ch).mean(axis=1) if usable > 0 else arr[:0]
                        if len(arr) > 0:
                            pcm = arr
        except Exception:
            pcm = None

    # Fallback via bundled FFmpeg directly from source_video when WAV is absent/unreadable
    if pcm is None and source_video and source_video.exists():
        try:
            sr = 8000
            cmd = [
                _ffmpeg_bin(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-ss",
                f"{max(0.0, clip_start):.3f}",
                "-t",
                f"{max(0.2, clip_dur):.3f}",
                "-i",
                str(source_video),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(sr),
                "-f",
                "s16le",
                "pipe:1",
            ]
            res = subprocess.run(cmd, capture_output=True, timeout=15)
            if res.returncode == 0 and res.stdout:
                usable = (len(res.stdout) // 2) * 2
                if usable > 0:
                    pcm = np.frombuffer(res.stdout[:usable], dtype=np.int16).astype(np.float32) / 32768.0
        except Exception:
            pcm = None

    if pcm is None or len(pcm) == 0:
        return [1.0] * n_buckets

    step = max(1, int(round(sr / sample_fps)))
    rms_vals: list[float] = []
    for i in range(n_buckets):
        seg = pcm[i * step : (i + 1) * step]
        rms_vals.append(float(np.sqrt(np.mean(seg * seg))) if len(seg) > 0 else 0.0)

    # Normalize against active-speech reference (70th percentile / median floor) so silence stays near 0
    arr_rms = np.array(rms_vals, dtype=np.float32)
    ref_level = float(np.percentile(arr_rms, 70)) if len(arr_rms) > 0 else 0.0
    if ref_level <= 1e-5:
        ref_level = float(np.max(arr_rms))
    if ref_level <= 1e-5:
        return [0.0] * n_buckets
    return [min(2.0, float(v) / (ref_level + 1e-5)) for v in rms_vals]


def _extract_speaker_timeline(
    transcript: Optional[list[TranscriptSegment]],
    clip_start: float,
    clip_end: float,
) -> list[tuple[float, float, str]]:
    """Build sorted, merged relative-time intervals `(start, end, speaker_id)` from transcript."""
    if not transcript:
        return []

    clip_dur = max(0.5, clip_end - clip_start)
    raw: list[tuple[float, float, str]] = []

    for seg in transcript:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        seg_sp = getattr(seg, "speaker", None)
        used_words = False
        if seg.words:
            for w in seg.words:
                w_sp = getattr(w, "speaker", None) or seg_sp
                if not w_sp:
                    continue
                if w.end <= clip_start or w.start >= clip_end:
                    continue
                used_words = True
                rs = max(0.0, float(w.start) - clip_start)
                re_ = min(clip_dur, max(rs + 0.05, float(w.end) - clip_start))
                raw.append((rs, re_, str(w_sp).strip()))
        if not used_words and seg_sp:
            rs = max(0.0, float(seg.start) - clip_start)
            re_ = min(clip_dur, max(rs + 0.05, float(seg.end) - clip_start))
            raw.append((rs, re_, str(seg_sp).strip()))

    if not raw:
        return []

    raw.sort(key=lambda item: item[0])
    merged: list[tuple[float, float, str]] = [raw[0]]
    for rs, re_, sp in raw[1:]:
        ps, pe, psp = merged[-1]
        if sp == psp and rs <= pe + 0.18:
            merged[-1] = (ps, max(pe, re_), psp)
        else:
            merged.append((rs, re_, sp))
    return merged


def _active_audio_speaker_at(
    timeline: list[tuple[float, float, str]],
    t_rel: float,
    tol: float = 0.08,
) -> Optional[str]:
    if not timeline:
        return None
    for s, e, sp in timeline:
        if (s - tol) <= t_rel <= (e + tol):
            return sp
    return None


def _cluster_faces_2d(
    faces: list[_DetectedFace],
    dx_thresh: float = 0.11,
    dy_thresh: float = 0.14,
) -> list[list[_DetectedFace]]:
    """Cluster faces in 2D `(cx, cy)` so 2-row / depth-arranged 4-6 person podcasts never merge seats."""
    if not faces:
        return []

    sorted_f = sorted(faces, key=lambda f: (f.cx, f.cy))
    clusters: list[list[_DetectedFace]] = []
    centers: list[tuple[float, float]] = []

    for f in sorted_f:
        best_idx = -1
        best_d2 = float("inf")
        for idx, (mcx, mcy) in enumerate(centers):
            dx = abs(f.cx - mcx)
            dy = abs(f.cy - mcy)
            if dx < dx_thresh and dy < dy_thresh:
                d2 = (dx / dx_thresh) ** 2 + (dy / dy_thresh) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    best_idx = idx
        if best_idx >= 0:
            clusters[best_idx].append(f)
            cl = clusters[best_idx]
            centers[best_idx] = (
                float(np.median([c.cx for c in cl])),
                float(np.median([c.cy for c in cl])),
            )
        else:
            clusters.append([f])
            centers.append((f.cx, f.cy))
    return clusters


def _extract_mediapipe_lip_aperture(
    mp_facemesh: Any,
    frame_bgr: Optional[np.ndarray],
    det: np.ndarray,
) -> Optional[float]:
    """Optional MediaPipe FaceMesh inner-lip aperture ratio (landmarks 13/14 vs corners 61/291)."""
    if mp_facemesh is None or frame_bgr is None:
        return None
    try:
        h_img, w_img = frame_bgr.shape[:2]
        fx, fy, fw, fh = float(det[0]), float(det[1]), float(det[2]), float(det[3])
        pad_x = fw * 0.22
        pad_y = fh * 0.22
        x1 = max(0, int(round(fx - pad_x)))
        y1 = max(0, int(round(fy - pad_y)))
        x2 = min(w_img, int(round(fx + fw + pad_x)))
        y2 = min(h_img, int(round(fy + fh + pad_y)))
        if x2 - x1 < 20 or y2 - y1 < 20:
            return None
        crop_rgb = cv2.cvtColor(frame_bgr[y1:y2, x1:x2], cv2.COLOR_BGR2RGB)
        res = mp_facemesh.process(crop_rgb)
        if not res or not getattr(res, "multi_face_landmarks", None):
            return None
        lms = res.multi_face_landmarks[0].landmark
        cw, ch = float(x2 - x1), float(y2 - y1)
        up = lms[13]
        lo = lms[14]
        lc = lms[61]
        rc = lms[291]
        lip_h = math.hypot((up.x - lo.x) * cw, (up.y - lo.y) * ch)
        mouth_w = max(4.0, math.hypot((lc.x - rc.x) * cw, (lc.y - rc.y) * ch))
        return min(1.5, (lip_h / mouth_w) * 2.4)
    except Exception:
        return None


def _extract_mouth_features(
    gray: np.ndarray,
    det: np.ndarray,
    frame_bgr: Optional[np.ndarray] = None,
    mp_facemesh: Any = None,
) -> tuple[Optional[np.ndarray], Optional[np.ndarray], float]:
    """Extract calibrated 48x32 deskewed mouth & jaw ROI from YuNet mouth corners + inner-mouth aperture ratio."""
    h_img, w_img = gray.shape[:2]
    x, y, fw, fh = float(det[0]), float(det[1]), float(det[2]), float(det[3])

    # YuNet landmarks: [10,11]=right mouth corner, [12,13]=left mouth corner
    p1x, p1y = float(det[10]), float(det[11])
    p2x, p2y = float(det[12]), float(det[13])
    margin = max(fw, fh) * 0.25
    corners_valid = (
        (x - margin) <= p1x <= (x + fw + margin)
        and (y - margin) <= p1y <= (y + fh + margin)
        and (x - margin) <= p2x <= (x + fw + margin)
        and (y - margin) <= p2y <= (y + fh + margin)
    )

    if corners_valid:
        if p2x >= p1x:
            lx, ly, rx, ry = p1x, p1y, p2x, p2y
        else:
            lx, ly, rx, ry = p2x, p2y, p1x, p1y
        mx = (lx + rx) * 0.5
        my = (ly + ry) * 0.5
        dx_m = rx - lx
        dy_m = ry - ly
        mouth_span = max(math.hypot(dx_m, dy_m), fw * 0.30, 8.0)
        angle_rad = max(-0.55, min(0.55, math.atan2(dy_m, max(1.0, dx_m))))
    else:
        mx = x + fw * 0.50
        my = y + fh * 0.74
        mouth_span = max(fw * 0.42, 8.0)
        angle_rad = 0.0

    # Calibrated 48x32 affine crop centered on lips & lower jaw (mouth corners sit near x=10 & x=38)
    out_w, out_h = 48, 32
    roi_w_src = max(10.0, mouth_span * 1.72)
    roi_h_src = max(8.0, max(mouth_span * 1.15, fh * 0.32))
    scale_x = out_w / roi_w_src
    scale_y = out_h / roi_h_src
    cos_a = math.cos(-angle_rad)
    sin_a = math.sin(-angle_rad)

    # Shift anchor slightly below lip line (+0.10 * mouth_span) to capture jaw articulation
    anchor_x = mx - math.sin(angle_rad) * (mouth_span * 0.10)
    anchor_y = my + math.cos(angle_rad) * (mouth_span * 0.10)

    # Affine matrix mapping source -> deskewed 48x32 ROI
    a00 = scale_x * cos_a
    a01 = -scale_x * sin_a
    a10 = scale_y * sin_a
    a11 = scale_y * cos_a
    tx = (out_w * 0.5) - (a00 * anchor_x + a01 * anchor_y)
    ty = (out_h * 0.46) - (a10 * anchor_x + a11 * anchor_y)

    if anchor_x < 0 or anchor_x >= w_img or anchor_y < 0 or anchor_y >= h_img:
        return None, None, 0.0

    mat = np.array([[a00, a01, tx], [a10, a11, ty]], dtype=np.float32)
    roi_u8 = cv2.warpAffine(
        gray,
        mat,
        (out_w, out_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )

    patch_f = roi_u8.astype(np.float32)

    # Signal 2: Inner-Mouth Aperture Ratio (dark mouth cavity pixels normalized by lip/skin reference & mouth span)
    upper_ref = patch_f[2:7, 8:40]
    lower_ref = patch_f[25:30, 8:40]
    ref_luma = float(np.median(np.concatenate([upper_ref.ravel(), lower_ref.ravel()])))
    inner_cavity = patch_f[10:22, 10:38]  # width=28px aligns with mouth corner span

    dark_thresh = ref_luma - max(12.0, ref_luma * 0.24)
    dark_pixel_ratio = float(np.mean(inner_cavity < dark_thresh))
    cavity_contrast = max(0.0, (ref_luma - float(np.mean(inner_cavity))) / (ref_luma + 14.0))
    aperture_ratio = min(1.5, dark_pixel_ratio * 1.15 + cavity_contrast * 0.85)

    # Optional MediaPipe FaceMesh refinement when available
    mp_aperture = _extract_mediapipe_lip_aperture(mp_facemesh, frame_bgr, det)
    if mp_aperture is not None:
        aperture_ratio = 0.65 * mp_aperture + 0.35 * aperture_ratio

    std = float(patch_f.std())
    if std > 1.0:
        patch_norm = (patch_f - float(patch_f.mean())) / std
    else:
        patch_norm = patch_f - float(patch_f.mean())

    return patch_norm, roi_u8, aperture_ratio


def _detect_faces_yunet(
    detector: cv2.FaceDetectorYN,
    frame_bgr: np.ndarray,
    gray: np.ndarray,
    mp_facemesh: Any = None,
) -> list[_DetectedFace]:
    h, w = frame_bgr.shape[:2]
    detector.setInputSize((w, h))
    _, raw = detector.detect(frame_bgr)
    if raw is None or len(raw) == 0:
        return []

    faces: list[_DetectedFace] = []
    # Allow wide podcast table faces down to ~2.5% of frame width (~24px at 960p)
    min_fw = max(18.0, w * 0.025)
    for det in raw:
        fx, fy, fw, fh = float(det[0]), float(det[1]), float(det[2]), float(det[3])
        score = float(det[14])
        if fw < min_fw or fh < min_fw or score < 0.50:
            continue
        cx = max(0.05, min(0.95, (fx + fw * 0.5) / w))
        # Eye-line target (using eye landmarks if valid, else 42% down box)
        eye_y = (float(det[5]) + float(det[7])) * 0.5
        cy_raw = eye_y / h if (fy <= eye_y <= fy + fh) else (fy + fh * 0.42) / h
        cy = max(0.10, min(0.85, cy_raw))
        patch, roi_u8, aperture_ratio = _extract_mouth_features(
            gray,
            det,
            frame_bgr=frame_bgr,
            mp_facemesh=mp_facemesh,
        )
        faces.append(
            _DetectedFace(
                cx=cx,
                cy=cy,
                w=fw / w,
                h=fh / h,
                score=score,
                mouth_patch=patch,
                mouth_open_score=aperture_ratio,
                mouth_roi_u8=roi_u8,
                lip_aperture_ratio=aperture_ratio,
            )
        )

    # Keep up to 6 prominent foreground faces (supports 1, 2, 3, 4+ person podcasts!)
    faces.sort(key=lambda f: (f.w * f.h) * f.score, reverse=True)
    if not faces:
        return []
    max_w = faces[0].w
    primary = [f for f in faces[:6] if f.w >= max_w * 0.36]
    primary.sort(key=lambda f: (f.cx, f.cy))
    return primary


def _compute_lip_vertical_flow(
    prev_roi_u8: Optional[np.ndarray],
    cur_roi_u8: Optional[np.ndarray],
) -> float:
    """Signal 1: Vertical optical flow (dy) on calibrated 48x32 lip ROI, immune to horizontal head turns & rigid nods."""
    if prev_roi_u8 is None or cur_roi_u8 is None:
        return 0.0
    if prev_roi_u8.shape != cur_roi_u8.shape or prev_roi_u8.shape != (32, 48):
        return 0.0
    flow = cv2.calcOpticalFlowFarneback(
        prev_roi_u8,
        cur_roi_u8,
        None,
        pyr_scale=0.5,
        levels=2,
        winsize=9,
        iterations=2,
        poly_n=5,
        poly_sigma=1.1,
        flags=0,
    )
    dy = flow[..., 1]

    # Estimate rigid vertical head-nod translation from outer top/bottom borders
    border_dy = np.concatenate([dy[:5, 6:42].ravel(), dy[28:, 6:42].ravel()])
    nod_baseline = float(np.median(border_dy)) if border_dy.size > 0 else 0.0

    # Central lip & jaw vertical velocity minus rigid head-nod baseline
    lip_dy = dy[7:26, 9:39] - nod_baseline
    mag_dy = float(np.mean(np.abs(lip_dy)))

    # Opposing vertical articulation between upper lip and lower lip/jaw (opening/closing signature)
    upper_dy = float(np.mean(dy[7:15, 11:37]))
    lower_dy = float(np.mean(dy[16:26, 11:37]))
    jaw_divergence = abs(lower_dy - upper_dy)

    return min(2.5, 0.55 * mag_dy + 0.45 * jaw_divergence)


def _mouth_motion_diff(prev_patch: Optional[np.ndarray], cur_patch: Optional[np.ndarray]) -> float:
    if prev_patch is None or cur_patch is None:
        return 0.0
    if prev_patch.shape != cur_patch.shape:
        return 0.0
    h, w = cur_patch.shape[:2]
    y1, y2 = int(h * 0.20), int(h * 0.82)
    x1, x2 = int(w * 0.16), int(w * 0.84)
    diff = np.abs(cur_patch[y1:y2, x1:x2] - prev_patch[y1:y2, x1:x2])
    return float(np.mean(diff))


def _is_camera_cut(
    prev_bgr_small: Optional[np.ndarray],
    cur_bgr_small: np.ndarray,
) -> bool:
    """Detect camera angle switches reliably even in dark-walled podcast studios."""
    if prev_bgr_small is None:
        return False

    # 1. HSV color histogram correlation catches framing & shirt/table swaps cleanly
    hsv_prev = cv2.cvtColor(prev_bgr_small, cv2.COLOR_BGR2HSV)
    hsv_cur = cv2.cvtColor(cur_bgr_small, cv2.COLOR_BGR2HSV)
    hist_prev = cv2.calcHist([hsv_prev], [0, 1], None, [24, 16], [0, 180, 0, 256])
    hist_cur = cv2.calcHist([hsv_cur], [0, 1], None, [24, 16], [0, 180, 0, 256])
    cv2.normalize(hist_prev, hist_prev)
    cv2.normalize(hist_cur, hist_cur)
    corr = float(cv2.compareHist(hist_prev, hist_cur, cv2.HISTCMP_CORREL))
    if corr < 0.72:
        return True

    # 2. Structural spatial L1 diff on center 70% region (ignores static dark top/side studio walls)
    h, w = cur_bgr_small.shape[:2]
    c_prev = prev_bgr_small[int(h * 0.15) : int(h * 0.90), int(w * 0.10) : int(w * 0.90)].astype(np.float32)
    c_cur = cur_bgr_small[int(h * 0.15) : int(h * 0.90), int(w * 0.10) : int(w * 0.90)].astype(np.float32)
    l1 = float(np.mean(np.abs(c_cur - c_prev))) / 255.0
    return l1 > 0.115


def _smooth_series_zero_phase(values: list[float], alpha: float = 0.24) -> list[float]:
    """Forward-backward exponential smoother: silky smooth motion with ZERO lag behind the face."""
    n = len(values)
    if n <= 2:
        return list(values)
    fwd = [values[0]] * n
    for i in range(1, n):
        fwd[i] = fwd[i - 1] * (1.0 - alpha) + values[i] * alpha
    bwd = [fwd[-1]] * n
    for i in range(n - 2, -1, -1):
        bwd[i] = bwd[i + 1] * (1.0 - alpha) + fwd[i] * alpha
    return bwd


def _compute_adaptive_portrait_zoom(face_w: float) -> float:
    """Compute gentle portrait punch-in zoom when a single speaker is far from the camera."""
    if face_w <= 0.0:
        return 1.0
    # In a 16:9 -> 9:16 crop, visible width is ~31.6% of source width.
    # Target face width ~9.5% of 16:9 frame (~30% of portrait frame), clamped cleanly to 1.0..1.65.
    target_face_w = 0.095
    raw_zoom = target_face_w / max(0.03, float(face_w))
    return max(1.0, min(1.65, raw_zoom))


def _make_track_point(
    *,
    t: float,
    x: float,
    y: float,
    mode: str,
    s1x: float = 0.28,
    s1y: float = 0.42,
    s2x: float = 0.72,
    s2y: float = 0.42,
    cut: bool = False,
    zoom: float = 1.0,
    speakers: Optional[list[dict[str, float]]] = None,
    active_speaker: Optional[str] = None,
    allow_unvalidated_mode: bool = False,
) -> TrackPoint:
    allowed = _allowed_modes(TrackPoint)
    effective_mode = mode if (mode in allowed or allow_unvalidated_mode) else "wide-2"
    kwargs: dict[str, Any] = {
        "t": t,
        "x": x,
        "y": y,
        "mode": effective_mode,
        "s1x": s1x,
        "s1y": s1y,
        "s2x": s2x,
        "s2y": s2y,
        "cut": cut,
    }
    if "zoom" in TrackPoint.model_fields:
        kwargs["zoom"] = round(max(1.0, min(1.65, float(zoom))), 3)
    if "speakers" in TrackPoint.model_fields:
        kwargs["speakers"] = speakers or []
    if "active_speaker" in TrackPoint.model_fields:
        kwargs["active_speaker"] = active_speaker

    if effective_mode in allowed:
        pt = TrackPoint(**kwargs)
    else:
        pt = TrackPoint.model_construct(**kwargs)
        if speakers and "speakers" not in TrackPoint.model_fields:
            object.__setattr__(pt, "speakers", speakers)
        if active_speaker is not None and "active_speaker" not in TrackPoint.model_fields:
            object.__setattr__(pt, "active_speaker", active_speaker)
    return pt


def _make_camera_shot(
    *,
    start_offset: float,
    end_offset: float,
    mode: str,
    target_x: float,
    target_y: float,
    speaker_1_x: float = 0.28,
    speaker_1_y: float = 0.42,
    speaker_2_x: float = 0.72,
    speaker_2_y: float = 0.42,
    label: str = "Speaker 1",
    speakers: Optional[list[dict[str, float]]] = None,
) -> CameraShot:
    allowed = _allowed_modes(CameraShot)
    effective_mode = mode if mode in allowed else "wide-2"
    kwargs: dict[str, Any] = {
        "start_offset": start_offset,
        "end_offset": end_offset,
        "mode": effective_mode,
        "target_x": target_x,
        "target_y": target_y,
        "speaker_1_x": speaker_1_x,
        "speaker_1_y": speaker_1_y,
        "speaker_2_x": speaker_2_x,
        "speaker_2_y": speaker_2_y,
        "label": label,
    }
    if "speakers" in CameraShot.model_fields:
        kwargs["speakers"] = speakers or []
    return CameraShot(**kwargs)


def _solve_speaker_to_seat_mapping(
    corr_matrix: dict[str, list[float]],
    frame_counts: dict[str, int],
    n_seats: int,
) -> dict[str, int]:
    """Solve greedy 1-to-1 speaker-to-seat correlation mapping from mouth-motion evidence."""
    if not corr_matrix or n_seats <= 0:
        return {}

    candidates: list[tuple[float, str, int]] = []
    for sp, seat_sums in corr_matrix.items():
        cnt = frame_counts.get(sp, 0)
        total = float(sum(seat_sums))
        if cnt < 2 or total <= 0.15:
            continue
        mean_val = total / max(1, n_seats)
        for si, val in enumerate(seat_sums):
            if val > 0.08 and val >= mean_val * 1.08:
                # Score rewards both absolute mouth motion evidence and dominance over other seats
                others = [seat_sums[j] for j in range(n_seats) if j != si]
                second_best = max(others) if others else 0.0
                ratio = (val + 1e-4) / (second_best + 0.08)
                candidates.append((val * min(3.0, ratio), sp, si))

    candidates.sort(key=lambda item: item[0], reverse=True)
    assigned_speakers: dict[str, int] = {}
    used_seats: set[int] = set()
    for _score, sp, si in candidates:
        if sp in assigned_speakers or si in used_seats:
            continue
        assigned_speakers[sp] = si
        used_seats.add(si)

    return assigned_speakers


def _build_smooth_track_points(
    decisions: list[_FrameDecision],
    shots: list[CameraShot],
    clip_dur: float,
) -> list[TrackPoint]:
    """Generate continuous 5Hz zero-phase-smoothed trajectory points synchronized with shot modes."""
    if not decisions:
        return [
            _make_track_point(t=0.0, x=0.5, y=0.42, mode="single", zoom=1.0),
            _make_track_point(t=round(clip_dur, 2), x=0.5, y=0.42, mode="single", zoom=1.0),
        ]

    # Assign each decision the final hysteresis-cleaned mode from `shots` so mode switches never flicker
    def shot_at(t: float) -> Optional[CameraShot]:
        for sh in shots:
            if sh.start_offset <= t <= sh.end_offset:
                return sh
        return shots[-1] if shots else None

    # Group by camera scene_id so smoothing NEVER bleeds across a hard camera cut!
    scene_runs: list[list[_FrameDecision]] = []
    for d in decisions:
        if not scene_runs or scene_runs[-1][0].scene_id != d.scene_id:
            scene_runs.append([d])
        else:
            scene_runs[-1].append(d)

    points: list[TrackPoint] = []
    for run_idx, run in enumerate(scene_runs):
        xs = _smooth_series_zero_phase([d.target_x for d in run], alpha=0.22)
        ys = _smooth_series_zero_phase([d.target_y for d in run], alpha=0.20)
        s1xs = _smooth_series_zero_phase([d.speaker_1_x for d in run], alpha=0.20)
        s1ys = _smooth_series_zero_phase([d.speaker_1_y for d in run], alpha=0.18)
        s2xs = _smooth_series_zero_phase([d.speaker_2_x for d in run], alpha=0.20)
        s2ys = _smooth_series_zero_phase([d.speaker_2_y for d in run], alpha=0.18)
        zooms = _smooth_series_zero_phase([d.target_zoom for d in run], alpha=0.14)

        # Smooth multi-speaker coordinate slots when slot count is consistent within the run
        max_slots = max((len(d.speakers) for d in run), default=0)
        smoothed_slots: list[tuple[list[float], list[float]]] = []
        if max_slots >= 2:
            for slot_i in range(max_slots):
                raw_sx: list[float] = []
                raw_sy: list[float] = []
                last_sx = 0.5
                last_sy = 0.42
                for d in run:
                    if slot_i < len(d.speakers):
                        last_sx = float(d.speakers[slot_i].get("x", last_sx))
                        last_sy = float(d.speakers[slot_i].get("y", last_sy))
                    raw_sx.append(last_sx)
                    raw_sy.append(last_sy)
                smoothed_slots.append(
                    (
                        _smooth_series_zero_phase(raw_sx, alpha=0.20),
                        _smooth_series_zero_phase(raw_sy, alpha=0.18),
                    )
                )

        for idx, d in enumerate(run):
            sh = shot_at(d.t)
            mode = sh.mode if sh is not None else "single"
            pt_zoom = zooms[idx] if mode == "single" else 1.0

            pt_speakers: list[dict[str, float]] = []
            if d.speakers and smoothed_slots:
                n_sp = min(len(d.speakers), len(smoothed_slots))
                for slot_i in range(n_sp):
                    sx_s, sy_s = smoothed_slots[slot_i]
                    pt_speakers.append(
                        {
                            "x": round(max(0.05, min(0.95, sx_s[idx])), 4),
                            "y": round(max(0.10, min(0.85, sy_s[idx])), 4),
                        }
                    )
            elif sh is not None:
                sh_sp = getattr(sh, "speakers", None)
                if sh_sp:
                    pt_speakers = [dict(item) for item in sh_sp]

            points.append(
                _make_track_point(
                    t=round(d.t, 3),
                    x=round(max(0.05, min(0.95, xs[idx])), 4),
                    y=round(max(0.10, min(0.85, ys[idx])), 4),
                    mode=mode,
                    s1x=round(max(0.05, min(0.95, s1xs[idx])), 4),
                    s1y=round(max(0.10, min(0.85, s1ys[idx])), 4),
                    s2x=round(max(0.05, min(0.95, s2xs[idx])), 4),
                    s2y=round(max(0.10, min(0.85, s2ys[idx])), 4),
                    cut=(run_idx > 0 and idx == 0),
                    zoom=pt_zoom,
                    speakers=pt_speakers,
                    active_speaker=d.active_speaker,
                )
            )

    if points and points[0].t > 0.0:
        first = points[0].model_copy(update={"t": 0.0, "cut": False})
        points.insert(0, first)
    if points and points[-1].t < clip_dur - 0.05:
        last = points[-1].model_copy(update={"t": round(clip_dur, 3), "cut": False})
        points.append(last)
    return points


def rebuild_track_points_from_shots(
    shots: list[CameraShot],
    clip_dur: float,
    sample_fps: float = 5.0,
) -> list[TrackPoint]:
    """Rebuild smooth 5Hz `TrackPoint` list immediately from manual Timeline Shot Overrides."""
    dur = max(0.5, float(clip_dur))
    fps = max(1.0, float(sample_fps))
    dt = 1.0 / fps

    valid_shots = sorted(
        [s for s in (shots or []) if float(s.end_offset) > float(s.start_offset) + 0.02],
        key=lambda s: float(s.start_offset),
    )
    if not valid_shots:
        return [
            _make_track_point(t=0.0, x=0.5, y=0.42, mode="single", zoom=1.0),
            _make_track_point(t=round(dur, 3), x=0.5, y=0.42, mode="single", zoom=1.0),
        ]

    points: list[TrackPoint] = []
    n_shots = len(valid_shots)

    for idx, sh in enumerate(valid_shots):
        st = 0.0 if idx == 0 else max(0.0, min(dur, float(sh.start_offset)))
        et = dur if idx == n_shots - 1 else max(st + 0.02, min(dur, float(sh.end_offset)))

        sh_speakers_raw = getattr(sh, "speakers", None) or []
        sh_speakers = [
            {
                "x": round(max(0.05, min(0.95, float(item.get("x", 0.5)))), 4),
                "y": round(max(0.10, min(0.85, float(item.get("y", 0.42)))), 4),
            }
            for item in sh_speakers_raw
            if isinstance(item, dict)
        ]

        t_cur = st
        first_in_shot = True
        while t_cur < et - 1e-4:
            if points and abs(points[-1].t - round(t_cur, 3)) < 1e-3 and not first_in_shot:
                t_cur += dt
                continue
            points.append(
                _make_track_point(
                    t=round(t_cur, 3),
                    x=round(max(0.05, min(0.95, float(sh.target_x))), 4),
                    y=round(max(0.10, min(0.85, float(sh.target_y))), 4),
                    mode=str(sh.mode),
                    s1x=round(max(0.05, min(0.95, float(sh.speaker_1_x))), 4),
                    s1y=round(max(0.10, min(0.85, float(sh.speaker_1_y))), 4),
                    s2x=round(max(0.05, min(0.95, float(sh.speaker_2_x))), 4),
                    s2y=round(max(0.10, min(0.85, float(sh.speaker_2_y))), 4),
                    cut=(idx > 0 and first_in_shot),
                    zoom=1.0,
                    speakers=sh_speakers,
                    allow_unvalidated_mode=True,
                )
            )
            first_in_shot = False
            t_cur += dt

    # Ensure terminal point aligns exactly to clip_dur
    last_sh = valid_shots[-1]
    last_sp_raw = getattr(last_sh, "speakers", None) or []
    last_sp = [
        {
            "x": round(max(0.05, min(0.95, float(item.get("x", 0.5)))), 4),
            "y": round(max(0.10, min(0.85, float(item.get("y", 0.42)))), 4),
        }
        for item in last_sp_raw
        if isinstance(item, dict)
    ]
    if not points or points[-1].t < round(dur, 3) - 0.01:
        points.append(
            _make_track_point(
                t=round(dur, 3),
                x=round(max(0.05, min(0.95, float(last_sh.target_x))), 4),
                y=round(max(0.10, min(0.85, float(last_sh.target_y))), 4),
                mode=str(last_sh.mode),
                s1x=round(max(0.05, min(0.95, float(last_sh.speaker_1_x))), 4),
                s1y=round(max(0.10, min(0.85, float(last_sh.speaker_1_y))), 4),
                s2x=round(max(0.05, min(0.95, float(last_sh.speaker_2_x))), 4),
                s2y=round(max(0.10, min(0.85, float(last_sh.speaker_2_y))), 4),
                cut=False,
                zoom=1.0,
                speakers=last_sp,
                allow_unvalidated_mode=True,
            )
        )
    return points


def track_podcast_speakers(
    source_video: Path,
    audio_path: Optional[Path],
    clip_start: float,
    clip_end: float,
    podcast_framing: str = "auto-director",
    two_speaker_mode: str = "split-2",
    sample_fps: float = 5.0,
    transcript: Optional[list[TranscriptSegment]] = None,
) -> tuple[list[CameraShot], list[TrackPoint]]:
    """Analyze clip frames with 960p YuNet + mouth ASD + speaker diarization correlation to build Podcast Director trajectories."""
    clip_dur = max(1.0, clip_end - clip_start)
    if podcast_framing == "manual":
        return [], []

    if not YUNET_MODEL_PATH.exists():
        raise RuntimeError(f"Model deteksi wajah YuNet tidak ditemukan di {YUNET_MODEL_PATH}.")

    detector = cv2.FaceDetectorYN.create(
        str(YUNET_MODEL_PATH),
        "",
        (960, 540),
        score_threshold=0.50,
        nms_threshold=0.30,
        top_k=12,
    )

    # 10Hz local audio RMS energy curve for Audio-Visual Sync Weighting
    audio_fps = 10.0
    audio_energy_10hz = _load_audio_energy_buckets(
        audio_path,
        clip_start,
        clip_dur,
        audio_fps,
        source_video=source_video,
    )
    speaker_timeline = _extract_speaker_timeline(transcript, clip_start, clip_end)
    mp_facemesh = _try_init_mediapipe_facemesh()

    cap = cv2.VideoCapture(str(source_video))
    if not cap.isOpened():
        if mp_facemesh is not None:
            try:
                mp_facemesh.close()
            except Exception:
                pass
        raise RuntimeError(f"Gagal membuka video untuk face tracking: {source_video}")

    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_step = max(1, int(round(src_fps / sample_fps)))
    start_frame_idx = max(0, int(round(clip_start * src_fps)))
    end_frame_idx = int(round(clip_end * src_fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame_idx)

    samples: list[dict[str, Any]] = []
    prev_bgr_small: Optional[np.ndarray] = None
    prev_faces: list[_DetectedFace] = []
    scene_id = 0
    frame_idx = start_frame_idx
    sample_idx = 0

    try:
        while frame_idx < end_frame_idx:
            if (frame_idx - start_frame_idx) % frame_step != 0:
                if not cap.grab():
                    break
                frame_idx += 1
                continue

            ret, frame = cap.read()
            if not ret or frame is None:
                break

            rel_t = (frame_idx - start_frame_idx) / src_fps
            h0, w0 = frame.shape[:2]
            # 960px wide keeps wide-shot podcast faces crisp while running fast on CPU
            scale = min(1.0, 960.0 / max(1, w0))
            resized = (
                cv2.resize(frame, (int(w0 * scale), int(h0 * scale)), interpolation=cv2.INTER_AREA)
                if scale < 1.0
                else frame
            )
            bgr_small = cv2.resize(resized, (96, 54), interpolation=cv2.INTER_AREA)
            is_cut = _is_camera_cut(prev_bgr_small, bgr_small)
            if is_cut:
                scene_id += 1
                prev_faces = []
            prev_bgr_small = bgr_small

            gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
            faces = _detect_faces_yunet(detector, resized, gray, mp_facemesh=mp_facemesh)

            # Signal 3: 10Hz local audio RMS energy (+/- 100ms window) + silence gate
            e_idx = int(round(rel_t * audio_fps))
            e_lo = max(0, e_idx - 1)
            e_hi = min(len(audio_energy_10hz), e_idx + 2)
            local_rms = max(audio_energy_10hz[e_lo:e_hi]) if e_lo < e_hi else 1.0
            if local_rms < 0.22:
                # Near-silence gate: suppresses silent head nods / silent smiles from stealing camera
                audio_sync_weight = 0.08
            else:
                audio_sync_weight = min(1.55, 0.42 + 0.72 * local_rms)

            # Compute 3-signal Lip-Aperture & Micro-Motion active-speaker score per face
            mouth_scores: list[float] = []
            raw_lip_scores: list[float] = []
            for f in faces:
                best_prev: Optional[_DetectedFace] = None
                best_dist = 0.14
                for pf in prev_faces:
                    d = abs(f.cx - pf.cx) + abs(f.cy - pf.cy)
                    if d < best_dist:
                        best_dist = d
                        best_prev = pf

                vert_flow = _compute_lip_vertical_flow(
                    best_prev.mouth_roi_u8 if best_prev else None,
                    f.mouth_roi_u8,
                )
                aperture_delta = (
                    abs(f.lip_aperture_ratio - best_prev.lip_aperture_ratio)
                    if best_prev is not None
                    else 0.0
                )
                raw_lip = (
                    vert_flow * 0.85
                    + f.lip_aperture_ratio * 0.75
                    + aperture_delta * 1.15
                )
                raw_lip_scores.append(raw_lip)
                mouth_scores.append(raw_lip * audio_sync_weight)

            samples.append(
                {
                    "t": round(rel_t, 3),
                    "scene_id": scene_id,
                    "is_cut": is_cut,
                    "faces": faces,
                    "mouth_scores": mouth_scores,
                    "raw_lip_scores": raw_lip_scores,
                    "local_rms": local_rms,
                    "audio_speaker": _active_audio_speaker_at(speaker_timeline, rel_t),
                }
            )
            prev_faces = faces
            sample_idx += 1
            frame_idx += 1
    finally:
        cap.release()
        if mp_facemesh is not None:
            try:
                mp_facemesh.close()
            except Exception:
                pass

    if not samples:
        fallback_shot = _make_camera_shot(
            start_offset=0.0,
            end_offset=round(clip_dur, 2),
            mode="single",
            target_x=0.5,
            target_y=0.42,
            label="Tengah",
        )
        fallback_pts = [
            _make_track_point(t=0.0, x=0.5, y=0.42, mode="single"),
            _make_track_point(t=round(clip_dur, 2), x=0.5, y=0.42, mode="single"),
        ]
        return [fallback_shot], fallback_pts

    # Group samples by detected camera scene so framing decisions are rock-steady per podcast camera angle!
    scene_groups: list[list[int]] = []
    for idx, s in enumerate(samples):
        if not scene_groups or samples[scene_groups[-1][0]]["scene_id"] != s["scene_id"]:
            scene_groups.append([idx])
        else:
            scene_groups[-1].append(idx)

    # First pass: compute 2D seat clusters per scene + global multi-seat speaker-to-seat correlation matrix
    scene_infos: list[dict[str, Any]] = []
    global_multi_faces: list[_DetectedFace] = []

    for idxs in scene_groups:
        scene_face_counts = [len(samples[k]["faces"]) for k in idxs]
        multi_face_ratio = sum(1 for c in scene_face_counts if c >= 2) / max(1, len(scene_face_counts))
        crowd_ratio = sum(1 for c in scene_face_counts if c >= 3) / max(1, len(scene_face_counts))
        quad_ratio = sum(1 for c in scene_face_counts if c >= 4) / max(1, len(scene_face_counts))
        avg_face_w = (
            float(np.median([f.w for k in idxs for f in samples[k]["faces"]]))
            if any(scene_face_counts)
            else 0.08
        )
        is_wide_group_scene = multi_face_ratio >= 0.35 and avg_face_w < 0.045

        # 2D `(cx, cy)` seat clustering (`dx < 0.11 and dy < 0.14`) for 2-row / depth-arranged podcasts
        all_scene_faces = [f for k in idxs for f in samples[k]["faces"]]
        seat_centers: list[tuple[float, float]] = []
        seat_widths: list[float] = []
        if all_scene_faces:
            clusters = _cluster_faces_2d(all_scene_faces, dx_thresh=0.11, dy_thresh=0.14)
            min_occ = max(1, int(len(idxs) * 0.20))
            valid_clusters = [c for c in clusters if len(c) >= min_occ] or clusters
            seat_meta = [
                (
                    float(np.median([f.cx for f in cl])),
                    float(np.median([f.cy for f in cl])),
                    float(np.median([f.w for f in cl])),
                )
                for cl in valid_clusters
            ]
            seat_meta.sort(key=lambda pt: (pt[0], pt[1]))
            seat_centers = [(m[0], m[1]) for m in seat_meta]
            seat_widths = [m[2] for m in seat_meta]

        n_seats = len(seat_centers)
        if multi_face_ratio >= 0.35 and n_seats >= 2:
            global_multi_faces.extend(all_scene_faces)

        # Map each frame's detected faces to the stable 2D scene seat indices (0 .. n_seats-1)
        frame_seat_scores: dict[int, list[float]] = {}
        frame_seat_raw_lip: dict[int, list[float]] = {}
        frame_seat_coords: dict[int, list[Optional[tuple[float, float]]]] = {}
        frame_seat_widths: dict[int, list[Optional[float]]] = {}
        if n_seats >= 2:
            for k in idxs:
                sc_vec = [0.0] * n_seats
                raw_vec = [0.0] * n_seats
                coord_vec: list[Optional[tuple[float, float]]] = [None] * n_seats
                width_vec: list[Optional[float]] = [None] * n_seats
                for f_idx, f in enumerate(samples[k]["faces"]):
                    best_seat = min(
                        range(n_seats),
                        key=lambda si: ((f.cx - seat_centers[si][0]) / 0.14) ** 2
                        + ((f.cy - seat_centers[si][1]) / 0.18) ** 2,
                    )
                    if (
                        abs(f.cx - seat_centers[best_seat][0]) < 0.14
                        and abs(f.cy - seat_centers[best_seat][1]) < 0.18
                    ):
                        sc = samples[k]["mouth_scores"][f_idx] if f_idx < len(samples[k]["mouth_scores"]) else 0.0
                        rl = samples[k]["raw_lip_scores"][f_idx] if f_idx < len(samples[k].get("raw_lip_scores", [])) else 0.0
                        if sc >= sc_vec[best_seat]:
                            sc_vec[best_seat] = sc
                            raw_vec[best_seat] = rl
                            coord_vec[best_seat] = (f.cx, f.cy)
                            width_vec[best_seat] = f.w
                frame_seat_scores[k] = sc_vec
                frame_seat_raw_lip[k] = raw_vec
                frame_seat_coords[k] = coord_vec
                frame_seat_widths[k] = width_vec

            # Audio-Visual temporal sync weighting: reward seats whose lip-aperture envelope tracks 10Hz audio RMS
            if len(idxs) >= 6:
                rms_arr = np.array([float(samples[k].get("local_rms", 1.0)) for k in idxs], dtype=np.float32)
                rms_std = float(np.std(rms_arr))
                if rms_std > 0.08:
                    half_w = max(3, int(round(sample_fps * 1.2)))
                    for pos, k in enumerate(idxs):
                        w_lo = max(0, pos - half_w)
                        w_hi = min(len(idxs), pos + half_w + 1)
                        if w_hi - w_lo < 4:
                            continue
                        a_seg = rms_arr[w_lo:w_hi]
                        a_std = float(np.std(a_seg))
                        if a_std <= 0.06:
                            continue
                        a_zero = a_seg - float(np.mean(a_seg))
                        for si in range(n_seats):
                            v_seg = np.array([frame_seat_raw_lip[idxs[p]][si] for p in range(w_lo, w_hi)], dtype=np.float32)
                            v_std = float(np.std(v_seg))
                            if v_std <= 1e-4:
                                continue
                            v_zero = v_seg - float(np.mean(v_seg))
                            corr = float(np.dot(a_zero, v_zero) / (len(a_seg) * a_std * v_std + 1e-6))
                            corr_mult = float(np.clip(1.0 + 0.35 * corr, 0.65, 1.35))
                            frame_seat_scores[k][si] *= corr_mult

        scene_infos.append(
            {
                "idxs": idxs,
                "multi_face_ratio": multi_face_ratio,
                "crowd_ratio": crowd_ratio,
                "quad_ratio": quad_ratio,
                "avg_face_w": avg_face_w,
                "is_wide_group_scene": is_wide_group_scene,
                "seat_centers": seat_centers,
                "seat_widths": seat_widths,
                "n_seats": n_seats,
                "frame_seat_scores": frame_seat_scores,
                "frame_seat_coords": frame_seat_coords,
                "frame_seat_widths": frame_seat_widths,
            }
        )

    # Global Speaker-to-Seat correlation across the entire clip when transcript has diarized `.speaker` labels
    global_seat_centers: list[tuple[float, float]] = []
    global_sp_to_seat: dict[str, int] = {}
    if speaker_timeline and global_multi_faces:
        g_clusters = _cluster_faces_2d(global_multi_faces, dx_thresh=0.11, dy_thresh=0.14)
        global_seat_centers = sorted(
            [
                (float(np.median([f.cx for f in cl])), float(np.median([f.cy for f in cl])))
                for cl in g_clusters
            ],
            key=lambda pt: (pt[0], pt[1]),
        )
        n_gseats = len(global_seat_centers)
        if n_gseats >= 2:
            g_corr: dict[str, list[float]] = {}
            g_counts: dict[str, int] = {}
            for info in scene_infos:
                if info["multi_face_ratio"] < 0.35 or info["n_seats"] < 2:
                    continue
                for k in info["idxs"]:
                    sp = samples[k]["audio_speaker"]
                    if not sp:
                        continue
                    if sp not in g_corr:
                        g_corr[sp] = [0.0] * n_gseats
                        g_counts[sp] = 0
                    g_counts[sp] += 1
                    for f_idx, f in enumerate(samples[k]["faces"]):
                        best_gs = min(
                            range(n_gseats),
                            key=lambda gi: ((f.cx - global_seat_centers[gi][0]) / 0.14) ** 2
                            + ((f.cy - global_seat_centers[gi][1]) / 0.18) ** 2,
                        )
                        if (
                            abs(f.cx - global_seat_centers[best_gs][0]) < 0.14
                            and abs(f.cy - global_seat_centers[best_gs][1]) < 0.18
                        ):
                            sc = samples[k]["mouth_scores"][f_idx] if f_idx < len(samples[k]["mouth_scores"]) else 0.0
                            g_corr[sp][best_gs] += sc
            global_sp_to_seat = _solve_speaker_to_seat_mapping(g_corr, g_counts, n_gseats)

    win = max(3, int(round(sample_fps * 1.2)))
    decisions: list[_FrameDecision] = []
    last_x, last_y = 0.5, 0.42
    last_zoom = 1.0
    last_s1_x, last_s1_y = 0.28, 0.42
    last_s2_x, last_s2_y = 0.72, 0.42
    last_active_idx = 0

    can_split_3 = _supports_layout_mode("split-3")
    can_grid_4 = _supports_layout_mode("grid-4")

    for info in scene_infos:
        idxs: list[int] = info["idxs"]
        multi_face_ratio: float = info["multi_face_ratio"]
        crowd_ratio: float = info["crowd_ratio"]
        quad_ratio: float = info["quad_ratio"]
        avg_face_w: float = info["avg_face_w"]
        is_wide_group_scene: bool = info["is_wide_group_scene"]
        seat_centers: list[tuple[float, float]] = info["seat_centers"]
        seat_widths: list[float] = info["seat_widths"]
        n_seats: int = info["n_seats"]
        frame_seat_scores: dict[int, list[float]] = info["frame_seat_scores"]
        frame_seat_coords: dict[int, list[Optional[tuple[float, float]]]] = info["frame_seat_coords"]
        frame_seat_widths: dict[int, list[Optional[float]]] = info["frame_seat_widths"]

        scene_solo_x, scene_solo_y = seat_centers[0] if n_seats >= 1 else (last_x, last_y)
        scene_solo_w = seat_widths[0] if seat_widths else avg_face_w

        # Build scene-level speaker-to-seat mapping (projected from global correlation + local scene fallback)
        scene_sp_to_seat: dict[str, int] = {}
        if speaker_timeline and n_seats >= 2:
            if global_sp_to_seat and global_seat_centers:
                for sp, g_idx in global_sp_to_seat.items():
                    gx, gy = global_seat_centers[g_idx]
                    best_local = min(
                        range(n_seats),
                        key=lambda si: ((seat_centers[si][0] - gx) / 0.14) ** 2
                        + ((seat_centers[si][1] - gy) / 0.18) ** 2,
                    )
                    if (
                        abs(seat_centers[best_local][0] - gx) < 0.14
                        and abs(seat_centers[best_local][1] - gy) < 0.18
                    ):
                        scene_sp_to_seat[sp] = best_local

            # Fill any unmapped speakers from local scene evidence
            local_corr: dict[str, list[float]] = {}
            local_counts: dict[str, int] = {}
            for k in idxs:
                sp = samples[k]["audio_speaker"]
                if not sp or k not in frame_seat_scores:
                    continue
                if sp not in local_corr:
                    local_corr[sp] = [0.0] * n_seats
                    local_counts[sp] = 0
                local_counts[sp] += 1
                for si in range(n_seats):
                    local_corr[sp][si] += frame_seat_scores[k][si]
            local_map = _solve_speaker_to_seat_mapping(local_corr, local_counts, n_seats)
            used_local = set(scene_sp_to_seat.values())
            for sp, si in local_map.items():
                if sp not in scene_sp_to_seat and si not in used_local:
                    scene_sp_to_seat[sp] = si
                    used_local.add(si)

        if last_active_idx >= max(1, n_seats):
            last_active_idx = 0

        for i in idxs:
            s = samples[i]
            sid = s["scene_id"]
            faces: list[_DetectedFace] = s["faces"]
            cur_audio_sp: Optional[str] = s["audio_speaker"]

            # 1. Single-person close-up camera angle -> continuously follow the face smoothly!
            if multi_face_ratio < 0.35 or n_seats <= 1:
                if len(faces) >= 1:
                    tx, ty = faces[0].cx, faces[0].cy
                    tz = _compute_adaptive_portrait_zoom(faces[0].w)
                else:
                    tx = last_x if (last_x != 0.5 or not seat_centers) else scene_solo_x
                    ty = last_y if seat_centers else scene_solo_y
                    tz = last_zoom if seat_centers else _compute_adaptive_portrait_zoom(scene_solo_w)
                last_x, last_y, last_zoom = tx, ty, tz
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode="single",
                        target_x=tx,
                        target_y=ty,
                        speaker_1_x=tx,
                        speaker_1_y=ty,
                        speaker_2_x=last_s2_x,
                        speaker_2_y=last_s2_y,
                        label="Speaker Utama",
                        target_zoom=tz,
                        speakers=[{"x": round(tx, 4), "y": round(ty, 4)}],
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            # 2. Multi-person shot (2, 3, 4+ people!) -> evaluate rolling mouth score for EVERY seated person
            lo = max(idxs[0], i - win // 2)
            hi = min(idxs[-1] + 1, i + win // 2 + 1)
            seat_means = [
                float(np.mean([frame_seat_scores[k][si] for k in range(lo, hi) if k in frame_seat_scores]))
                for si in range(n_seats)
            ]

            # Apply speaker-diarization correlation lock when audio speaker is confidently mapped to a seat!
            locked_seat: Optional[int] = scene_sp_to_seat.get(cur_audio_sp) if cur_audio_sp else None
            effective_means = list(seat_means)
            if locked_seat is not None:
                # Guarantee locked speaker leads active seat selection even if mic blocks mouth or head turns sideways
                max_visual = max(seat_means) if seat_means else 0.0
                effective_means[locked_seat] = max(effective_means[locked_seat] + 0.35, max_visual * 1.15 + 0.15)

            ranked_seats = sorted(range(n_seats), key=lambda si: effective_means[si], reverse=True)
            top1_idx = ranked_seats[0]
            top2_idx = ranked_seats[1] if n_seats >= 2 else top1_idx
            top1_score = effective_means[top1_idx]
            top2_score = seat_means[top2_idx]
            top3_score = seat_means[ranked_seats[2]] if n_seats >= 3 else 0.0
            top4_score = seat_means[ranked_seats[3]] if n_seats >= 4 else 0.0

            c_vec = frame_seat_coords.get(i, [None] * n_seats)

            def _seat_xy(seat_i: int) -> tuple[float, float]:
                coord = c_vec[seat_i] if seat_i < len(c_vec) else None
                return coord if coord is not None else seat_centers[seat_i]

            # Pair of most active speakers sorted left-to-right for split-2
            pair_sorted = sorted([top1_idx, top2_idx])
            p1_idx, p2_idx = pair_sorted[0], pair_sorted[1]
            s1x, s1y = _seat_xy(p1_idx)
            s2x, s2y = _seat_xy(p2_idx)
            last_s1_x, last_s1_y, last_s2_x, last_s2_y = s1x, s1y, s2x, s2y

            def _build_split3_speakers(active_i: int) -> list[dict[str, float]]:
                others = [si for si in ranked_seats if si != active_i][:2]
                others.sort(key=lambda si: seat_centers[si][0])
                order = [active_i, *others]
                return [{"x": round(_seat_xy(si)[0], 4), "y": round(_seat_xy(si)[1], 4)} for si in order]

            def _build_grid4_speakers() -> list[dict[str, float]]:
                chosen = list(ranked_seats[:4])
                # Sort into reading order: top row L->R, bottom row L->R (or simply L->R if single row)
                ys_c = [seat_centers[si][1] for si in chosen]
                if (max(ys_c) - min(ys_c)) > 0.16:
                    mid_y = float(np.median(ys_c))
                    top_row = sorted([si for si in chosen if seat_centers[si][1] <= mid_y], key=lambda si: seat_centers[si][0])
                    bot_row = sorted([si for si in chosen if seat_centers[si][1] > mid_y], key=lambda si: seat_centers[si][0])
                    ordered = top_row + bot_row
                else:
                    ordered = sorted(chosen, key=lambda si: seat_centers[si][0])
                return [{"x": round(_seat_xy(si)[0], 4), "y": round(_seat_xy(si)[1], 4)} for si in ordered]

            # Wide room/table master shot (3-4+ people far away, avg_face_w < 0.045) -> show full wide group unless user forced split
            if is_wide_group_scene:
                mode_wide = "split-2" if podcast_framing == "split-2" else "wide-2"
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode=mode_wide,
                        target_x=0.5,
                        target_y=0.45,
                        speaker_1_x=s1x,
                        speaker_1_y=s1y,
                        speaker_2_x=s2x,
                        speaker_2_y=s2y,
                        label=f"Split Speaker {p1_idx + 1} & {p2_idx + 1}" if mode_wide == "split-2" else f"Wide {n_seats} Pembicara",
                        speakers=[{"x": round(s1x, 4), "y": round(s1y, 4)}, {"x": round(s2x, 4), "y": round(s2y, 4)}],
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            if podcast_framing == "split-2":
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode="split-2",
                        target_x=(s1x + s2x) * 0.5,
                        target_y=(s1y + s2y) * 0.5,
                        speaker_1_x=s1x,
                        speaker_1_y=s1y,
                        speaker_2_x=s2x,
                        speaker_2_y=s2y,
                        label=f"Split Speaker {p1_idx + 1} & {p2_idx + 1}",
                        speakers=[{"x": round(s1x, 4), "y": round(s1y, 4)}, {"x": round(s2x, 4), "y": round(s2y, 4)}],
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            if podcast_framing == "wide-2":
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode="wide-2",
                        target_x=0.5,
                        target_y=0.45,
                        speaker_1_x=s1x,
                        speaker_1_y=s1y,
                        speaker_2_x=s2x,
                        speaker_2_y=s2y,
                        label=f"Wide {n_seats} Pembicara",
                        speakers=[{"x": round(_seat_xy(si)[0], 4), "y": round(_seat_xy(si)[1], 4)} for si in range(min(4, n_seats))],
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            if podcast_framing == "split-3" and n_seats >= 3:
                sp3 = _build_split3_speakers(top1_idx)
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode="split-3" if can_split_3 else "wide-2",
                        target_x=sp3[0]["x"],
                        target_y=sp3[0]["y"],
                        speaker_1_x=sp3[0]["x"],
                        speaker_1_y=sp3[0]["y"],
                        speaker_2_x=sp3[1]["x"],
                        speaker_2_y=sp3[1]["y"],
                        label="Split 3 Pembicara",
                        speakers=sp3,
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            if podcast_framing == "grid-4" and n_seats >= 4:
                sp4 = _build_grid4_speakers()
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode="grid-4" if can_grid_4 else "wide-2",
                        target_x=0.5,
                        target_y=0.45,
                        speaker_1_x=sp4[0]["x"],
                        speaker_1_y=sp4[0]["y"],
                        speaker_2_x=sp4[1]["x"],
                        speaker_2_y=sp4[1]["y"],
                        label="Grid 4 Pembicara",
                        speakers=sp4,
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            # Auto Podcast Director for 2, 3, 4+ people:
            # - 4 prominent active speakers simultaneously reacting -> grid-4 (2x2)
            visual_top1 = max(seat_means) if seat_means else 0.0
            four_active = (
                n_seats >= 4
                and avg_face_w >= 0.045
                and quad_ratio >= 0.30
                and visual_top1 > 0.28
                and (top4_score / (visual_top1 + 1e-6)) >= 0.52
            )
            if four_active:
                sp4 = _build_grid4_speakers()
                mode_4 = "grid-4" if can_grid_4 else "wide-2"
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode=mode_4,
                        target_x=0.5,
                        target_y=0.45,
                        speaker_1_x=sp4[0]["x"],
                        speaker_1_y=sp4[0]["y"],
                        speaker_2_x=sp4[1]["x"],
                        speaker_2_y=sp4[1]["y"],
                        label="Grid 4 Pembicara" if mode_4 == "grid-4" else f"Wide {n_seats} Pembicara",
                        speakers=sp4,
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            # - 3 prominent active speakers simultaneously reacting -> split-3 (1 top active + 2 bottom reaction)
            three_active = (
                n_seats >= 3
                and crowd_ratio >= 0.30
                and visual_top1 > 0.28
                and (top3_score / (visual_top1 + 1e-6)) >= 0.56
            )
            if three_active:
                if avg_face_w >= 0.045 and can_split_3:
                    sp3 = _build_split3_speakers(top1_idx)
                    decisions.append(
                        _FrameDecision(
                            t=s["t"],
                            scene_id=sid,
                            mode="split-3",
                            target_x=sp3[0]["x"],
                            target_y=sp3[0]["y"],
                            speaker_1_x=sp3[0]["x"],
                            speaker_1_y=sp3[0]["y"],
                            speaker_2_x=sp3[1]["x"],
                            speaker_2_y=sp3[1]["y"],
                            label="Split 3 Pembicara",
                            speakers=sp3,
                            active_speaker=cur_audio_sp,
                        )
                    )
                else:
                    decisions.append(
                        _FrameDecision(
                            t=s["t"],
                            scene_id=sid,
                            mode="wide-2",
                            target_x=0.5,
                            target_y=0.45,
                            speaker_1_x=s1x,
                            speaker_1_y=s1y,
                            speaker_2_x=s2x,
                            speaker_2_y=s2y,
                            label=f"Wide {n_seats} Pembicara",
                            speakers=[{"x": round(_seat_xy(si)[0], 4), "y": round(_seat_xy(si)[1], 4)} for si in ranked_seats[:3]],
                            active_speaker=cur_audio_sp,
                        )
                    )
                continue

            # - If 2 people are both strongly speaking/reacting -> user's chosen two_speaker_mode (split-2 or wide-2)
            two_active = visual_top1 > 0.34 and (top2_score / (visual_top1 + 1e-6)) >= 0.78
            if two_active:
                dual_mode = "wide-2" if two_speaker_mode == "wide-2" else "split-2"
                decisions.append(
                    _FrameDecision(
                        t=s["t"],
                        scene_id=sid,
                        mode=dual_mode,
                        target_x=(s1x + s2x) * 0.5,
                        target_y=(s1y + s2y) * 0.5,
                        speaker_1_x=s1x,
                        speaker_1_y=s1y,
                        speaker_2_x=s2x,
                        speaker_2_y=s2y,
                        label=f"Wide {n_seats} Pembicara" if dual_mode == "wide-2" else f"Split Speaker {p1_idx + 1} & {p2_idx + 1}",
                        speakers=[{"x": round(s1x, 4), "y": round(s1y, 4)}, {"x": round(s2x, 4), "y": round(s2y, 4)}],
                        active_speaker=cur_audio_sp,
                    )
                )
                continue

            # - Single dominant speaker out of N seated people (uses diarization lock when available!)
            if locked_seat is not None:
                last_active_idx = locked_seat
            elif top1_score > top2_score * 1.18 and top1_score > 0.12:
                last_active_idx = top1_idx

            chosen_x, chosen_y = _seat_xy(last_active_idx)
            w_vec = frame_seat_widths.get(i, [None] * n_seats)
            chosen_w = w_vec[last_active_idx] if w_vec[last_active_idx] is not None else seat_widths[last_active_idx]
            chosen_zoom = _compute_adaptive_portrait_zoom(chosen_w)
            last_x, last_y, last_zoom = chosen_x, chosen_y, chosen_zoom
            decisions.append(
                _FrameDecision(
                    t=s["t"],
                    scene_id=sid,
                    mode="single",
                    target_x=chosen_x,
                    target_y=chosen_y,
                    speaker_1_x=s1x,
                    speaker_1_y=s1y,
                    speaker_2_x=s2x,
                    speaker_2_y=s2y,
                    label=f"Speaker {last_active_idx + 1}",
                    target_zoom=chosen_zoom,
                    speakers=[{"x": round(chosen_x, 4), "y": round(chosen_y, 4)}],
                    active_speaker=cur_audio_sp,
                )
            )

    raw_shots = _collapse_decisions_to_shots(decisions, clip_dur)
    shots = _apply_hysteresis_and_merge(
        raw_shots,
        clip_dur,
        two_speaker_mode=two_speaker_mode,
        podcast_framing=podcast_framing,
    )
    track_points = _build_smooth_track_points(decisions, shots, clip_dur)
    return shots, track_points


def _median_speakers(grp: list[_FrameDecision]) -> list[dict[str, float]]:
    non_empty = [d.speakers for d in grp if d.speakers]
    if not non_empty:
        return []
    n_slots = min(len(sp) for sp in non_empty)
    out: list[dict[str, float]] = []
    for slot_i in range(n_slots):
        mx = float(np.median([sp[slot_i]["x"] for sp in non_empty]))
        my = float(np.median([sp[slot_i]["y"] for sp in non_empty]))
        out.append({"x": round(max(0.05, min(0.95, mx)), 3), "y": round(max(0.10, min(0.85, my)), 3)})
    return out


def _collapse_decisions_to_shots(decisions: list[_FrameDecision], clip_dur: float) -> list[dict[str, Any]]:
    if not decisions:
        return []

    groups: list[list[_FrameDecision]] = [[decisions[0]]]
    for d in decisions[1:]:
        prev = groups[-1][-1]
        same_scene = d.scene_id == prev.scene_id
        same_mode = d.mode == prev.mode
        close_target = abs(d.target_x - prev.target_x) < 0.14 and abs(d.target_y - prev.target_y) < 0.16
        if same_scene and same_mode and (d.mode != "single" or close_target):
            groups[-1].append(d)
        else:
            groups.append([d])

    shots: list[dict[str, Any]] = []
    for idx, grp in enumerate(groups):
        start_t = 0.0 if idx == 0 else grp[0].t
        end_t = clip_dur if idx == len(groups) - 1 else groups[idx + 1][0].t
        shots.append(
            {
                "scene_id": grp[0].scene_id,
                "start": start_t,
                "end": end_t,
                "mode": grp[0].mode,
                "target_x": float(np.median([x.target_x for x in grp])),
                "target_y": float(np.median([x.target_y for x in grp])),
                "speaker_1_x": float(np.median([x.speaker_1_x for x in grp])),
                "speaker_1_y": float(np.median([x.speaker_1_y for x in grp])),
                "speaker_2_x": float(np.median([x.speaker_2_x for x in grp])),
                "speaker_2_y": float(np.median([x.speaker_2_y for x in grp])),
                "speakers": _median_speakers(grp),
                "label": grp[0].label,
            }
        )
    return shots


def _apply_hysteresis_and_merge(
    shots: list[dict[str, Any]],
    clip_dur: float,
    two_speaker_mode: str,
    podcast_framing: str,
    min_hold_sec: float = 1.6,
) -> list[CameraShot]:
    if not shots:
        return []

    # Convert rapid back-and-forth switches in the SAME scene into a clean 2-speaker shot
    if podcast_framing == "auto-director" and len(shots) >= 3:
        dual_mode = "wide-2" if two_speaker_mode == "wide-2" else "split-2"
        dual_label = "Wide 2 Wajah" if dual_mode == "wide-2" else "Split 2 Pembicara"
        for i in range(1, len(shots) - 1):
            cur = shots[i]
            prev = shots[i - 1]
            nxt = shots[i + 1]
            if (
                cur["scene_id"] == prev["scene_id"] == nxt["scene_id"]
                and cur["mode"] == "single"
                and (cur["end"] - cur["start"]) < 2.0
                and abs(cur["target_x"] - prev["target_x"]) > 0.16
            ):
                cur["mode"] = dual_mode
                cur["label"] = dual_label

    # Absorb short flicker shots (< min_hold_sec) ONLY within same scene (preserve real camera cuts!)
    cleaned: list[dict[str, Any]] = []
    for sh in shots:
        dur = sh["end"] - sh["start"]
        if cleaned and dur < min_hold_sec and cleaned[-1]["scene_id"] == sh["scene_id"]:
            cleaned[-1]["end"] = sh["end"]
        else:
            cleaned.append(dict(sh))

    # Merge adjacent shots that have identical mode + similar framing
    final_dicts: list[dict[str, Any]] = []
    for sh in cleaned:
        if (
            final_dicts
            and final_dicts[-1]["mode"] == sh["mode"]
            and (
                sh["mode"] != "single"
                or (
                    abs(final_dicts[-1]["target_x"] - sh["target_x"]) < 0.10
                    and abs(final_dicts[-1]["target_y"] - sh["target_y"]) < 0.14
                )
            )
        ):
            final_dicts[-1]["end"] = sh["end"]
        else:
            final_dicts.append(sh)

    if final_dicts:
        final_dicts[0]["start"] = 0.0
        final_dicts[-1]["end"] = clip_dur

    return [
        _make_camera_shot(
            start_offset=round(max(0.0, s["start"]), 2),
            end_offset=round(min(clip_dur, max(s["start"] + 0.2, s["end"])), 2),
            mode=s["mode"],
            target_x=round(max(0.05, min(0.95, s["target_x"])), 3),
            target_y=round(max(0.10, min(0.85, s["target_y"])), 3),
            speaker_1_x=round(max(0.05, min(0.95, s["speaker_1_x"])), 3),
            speaker_1_y=round(max(0.10, min(0.85, s["speaker_1_y"])), 3),
            speaker_2_x=round(max(0.05, min(0.95, s["speaker_2_x"])), 3),
            speaker_2_y=round(max(0.10, min(0.85, s["speaker_2_y"])), 3),
            label=s["label"],
            speakers=s.get("speakers") or [],
        )
        for s in final_dicts
        if s["end"] - s["start"] >= 0.2
    ]

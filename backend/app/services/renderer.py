from __future__ import annotations

import bisect
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, get_args

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app import config as _app_config
from app.config import DATA_DIR, PROJECTS_DIR, WATERMARKS_DIR
from app.models import BrollCue, CameraShot, ClipItem, Project, TrackPoint, TranscriptSegment, WatermarkConfig, WordTimestamp
from app.services.audio_fx import build_voice_enhancement_filters

_INITIAL_DATA_DIR = Path(DATA_DIR)
_INITIAL_FONTS_DIR = Path(getattr(_app_config, "FONTS_DIR", DATA_DIR / "fonts"))
_INITIAL_BUMPERS_DIR = Path(getattr(_app_config, "BUMPERS_DIR", DATA_DIR / "bumpers"))
FONTS_DIR: Path = _INITIAL_FONTS_DIR
BUMPERS_DIR: Path = _INITIAL_BUMPERS_DIR
_ALLOWED_CUSTOM_FONT_EXTS: frozenset[str] = frozenset({".ttf", ".otf", ".ttc"})


def _get_fonts_dir() -> Path:
    if Path(FONTS_DIR) != _INITIAL_FONTS_DIR:
        return Path(FONTS_DIR)
    cfg_dir = getattr(_app_config, "FONTS_DIR", None)
    if cfg_dir is not None:
        return Path(cfg_dir)
    if Path(DATA_DIR) != _INITIAL_DATA_DIR:
        return Path(DATA_DIR) / "fonts"
    return Path(getattr(_app_config, "DATA_DIR", DATA_DIR)) / "fonts"


def _get_bumpers_dir() -> Path:
    if Path(BUMPERS_DIR) != _INITIAL_BUMPERS_DIR:
        return Path(BUMPERS_DIR)
    cfg_dir = getattr(_app_config, "BUMPERS_DIR", None)
    if cfg_dir is not None:
        return Path(cfg_dir)
    if Path(DATA_DIR) != _INITIAL_DATA_DIR:
        return Path(DATA_DIR) / "bumpers"
    return Path(getattr(_app_config, "DATA_DIR", DATA_DIR)) / "bumpers"


def _resolve_custom_font_path(custom_font_filename: Optional[str]) -> Optional[Path]:
    """Safely resolve a user-uploaded custom brand font (.ttf/.otf/.ttc) inside FONTS_DIR."""
    if not custom_font_filename:
        return None
    fn = str(custom_font_filename).strip()
    if not fn or "\x00" in fn or Path(fn).is_absolute():
        return None
    fonts_root = _get_fonts_dir().resolve()
    try:
        candidate = (fonts_root / fn).resolve()
    except Exception:
        return None
    if not candidate.is_relative_to(fonts_root) or candidate == fonts_root:
        return None
    if candidate.suffix.lower() not in _ALLOWED_CUSTOM_FONT_EXTS:
        return None
    try:
        if not candidate.is_file() or candidate.stat().st_size <= 0:
            return None
    except OSError:
        return None
    return candidate


def _resolve_bumper_path(filename: Optional[str]) -> Optional[Path]:
    """Safely resolve an intro/outro video bumper inside BUMPERS_DIR, rejecting path traversal."""
    if not filename:
        return None
    fn = str(filename).strip()
    if not fn or "\x00" in fn or Path(fn).is_absolute():
        return None
    bumpers_root = _get_bumpers_dir().resolve()
    try:
        candidate = (bumpers_root / fn).resolve()
    except Exception:
        return None
    if not candidate.is_relative_to(bumpers_root) or candidate == bumpers_root:
        return None
    try:
        if not candidate.is_file() or candidate.stat().st_size <= 0:
            return None
    except OSError:
        return None
    return candidate

try:
    from app.services.caption_emojis import pick_contextual_emoji, render_emoji_rgba
except ImportError:
    _FALLBACK_EMOJI_FONT_CACHE: Optional[ImageFont.FreeTypeFont] = None
    _FALLBACK_EMOJI_FONT_TRIED = False

    _FALLBACK_EMOJI_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
        (re.compile(r"\b(uang|duit|money|profit|cuan|kaya|rich|juta|miliar|revenue|income|cash|harga|mahal|gaji|dollar|rupiah)\b", re.I), "💰"),
        (re.compile(r"\b(api|viral|panas|fire|gila|pecah|meledak|booming|lit|hot|insane|crazy)\b", re.I), "🔥"),
        (re.compile(r"\b(rahasia|secret|fakta|shock|kaget|mind|otak|ternyata|wow|serius|beneran)\b", re.I), "🤯"),
        (re.compile(r"\b(roket|naik|growth|tumbuh|boost|scale|melejit|sukses|launch|cepat)\b", re.I), "🚀"),
        (re.compile(r"\b(ide|idea|tips|cara|strategi|belajar|trik|hack|solusi|insight)\b", re.I), "💡"),
        (re.compile(r"\b(bahaya|salah|jangan|stop|warning|rugi|gagal|jebakan|awas|risk|mistake)\b", re.I), "⚠️"),
        (re.compile(r"\b(menang|win|juara|trophy|target|goal|berhasil|champion|best)\b", re.I), "🏆"),
        (re.compile(r"\b(cinta|love|hati|sayang|passion|suka|heart)\b", re.I), "❤️"),
        (re.compile(r"\b(tertawa|lucu|ngakak|haha|funny|lol|kocak)\b", re.I), "😂"),
        (re.compile(r"\b(waktu|time|detik|menit|jam|deadline|telat|tunggu)\b", re.I), "⏱️"),
        (re.compile(r"\b(mikir|think|tanya|kenapa|why|gimana|bagaimana)\b", re.I), "🤔"),
        (re.compile(r"\b(100|persen|bener|setuju|valid|fakta|exact|true)\b", re.I), "💯"),
        (re.compile(r"\b(keren|mantap|bagus|hebat|amazing|great|top|bintang)\b", re.I), "⭐"),
    )

    def pick_contextual_emoji(text: str) -> Optional[str]:
        cleaned = (text or "").strip()
        if not cleaned:
            return None
        for pattern, emoji in _FALLBACK_EMOJI_RULES:
            if pattern.search(cleaned):
                return emoji
        return None

    def _load_fallback_emoji_font() -> Optional[ImageFont.FreeTypeFont]:
        global _FALLBACK_EMOJI_FONT_CACHE, _FALLBACK_EMOJI_FONT_TRIED
        if _FALLBACK_EMOJI_FONT_TRIED:
            return _FALLBACK_EMOJI_FONT_CACHE
        _FALLBACK_EMOJI_FONT_TRIED = True
        candidates = (
            "/System/Library/Fonts/Apple Color Emoji.ttc",
            "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
            "C:/Windows/Fonts/seguiemj.ttf",
        )
        for path in candidates:
            if not Path(path).exists():
                continue
            for strike in (160, 96, 64, 48, 32):
                try:
                    _FALLBACK_EMOJI_FONT_CACHE = ImageFont.truetype(path, size=strike)
                    return _FALLBACK_EMOJI_FONT_CACHE
                except Exception:
                    continue
        return None

    def render_emoji_rgba(emoji: str, size_px: int) -> Optional[Image.Image]:
        em = (emoji or "").strip()
        size = max(16, int(size_px))
        if not em:
            return None
        font = _load_fallback_emoji_font()
        if font is None:
            return None
        try:
            strike = int(getattr(font, "size", 160) or 160)
            pad = max(24, strike // 4)
            canvas_dim = strike + pad * 2
            tmp = Image.new("RGBA", (canvas_dim, canvas_dim), (0, 0, 0, 0))
            draw = ImageDraw.Draw(tmp)
            draw.text((pad, pad), em, font=font, embedded_color=True)
            bbox = tmp.getbbox()
            if not bbox:
                return None
            cropped = tmp.crop(bbox)
            cw, ch = cropped.size
            if cw <= 0 or ch <= 0:
                return None
            scale = size / float(max(cw, ch))
            new_w = max(1, int(round(cw * scale)))
            new_h = max(1, int(round(ch * scale)))
            resized = cropped.resize((new_w, new_h), Image.Resampling.LANCZOS)
            out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            out.alpha_composite(resized, ((size - new_w) // 2, (size - new_h) // 2))
            return out
        except Exception:
            return None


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


_FILLER_WORDS = {
    "uh", "um", "umm", "uhh", "uhhh", "er", "err", "eh", "ehh", "ehm",
    "em", "emm", "hmm", "hm", "anu", "eung", "ee", "eee", "aa", "aaa", "ahh",
}

ASSETS_FONTS_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
ASSETS_SFX_DIR = Path(__file__).resolve().parents[1] / "assets" / "sfx"
SPEAKER_CAPTION_EXTRA_COLORS = ("#38BDF8", "#4ADE80", "#F472B6", "#FB923C", "#A78BFA")

FONT_CANDIDATES_BOLD = [
    str(ASSETS_FONTS_DIR / "Montserrat-ExtraBold.ttf"),
    str(ASSETS_FONTS_DIR / "Montserrat-Black.ttf"),
    str(ASSETS_FONTS_DIR / "Poppins-ExtraBold.ttf"),
    str(ASSETS_FONTS_DIR / "Inter-ExtraBold.ttf"),
    "/System/Library/Fonts/Supplemental/Arial Black.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]

FONT_CANDIDATES_MEDIUM = [
    str(ASSETS_FONTS_DIR / "Montserrat-Bold.ttf"),
    str(ASSETS_FONTS_DIR / "Poppins-Bold.ttf"),
    str(ASSETS_FONTS_DIR / "Inter-Bold.ttf"),
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]

BROADCAST_AUDIO_CHAIN = (
    "highpass=f=80,"
    "equalizer=f=280:t=q:w=1.2:g=-2,"
    "equalizer=f=3200:t=q:w=1.0:g=2.5,"
    "acompressor=threshold=-18dB:ratio=3:attack=10:release=120:makeup=2,"
    "loudnorm=I=-14:TP=-1.0:LRA=7,"
    "alimiter=limit=-1.0dB,"
    "aresample=48000"
)

_VIDEOTOOLBOX_AVAILABLE: Optional[bool] = None


def _has_videotoolbox() -> bool:
    """Detect once at runtime whether Apple Silicon h264_videotoolbox encoder is available."""
    global _VIDEOTOOLBOX_AVAILABLE
    if _VIDEOTOOLBOX_AVAILABLE is not None:
        return _VIDEOTOOLBOX_AVAILABLE
    try:
        res = subprocess.run(
            [_ffmpeg_bin(), "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        _VIDEOTOOLBOX_AVAILABLE = (
            res.returncode == 0
            and bool(re.search(r"\bh264_videotoolbox\b", res.stdout))
        )
    except Exception:
        _VIDEOTOOLBOX_AVAILABLE = False
    return _VIDEOTOOLBOX_AVAILABLE


def _detect_h264_encoder() -> str:
    """Return active H.264 encoder name ('h264_videotoolbox' on Apple Silicon when available, else 'libx264')."""
    return "h264_videotoolbox" if _has_videotoolbox() else "libx264"


def _video_encoder_args(intermediate: bool = False, use_hw: Optional[bool] = None) -> list[str]:
    hw = _has_videotoolbox() if use_hw is None else use_hw
    if hw:
        if intermediate:
            return ["-c:v", "h264_videotoolbox", "-b:v", "12M", "-allow_sw", "1"]
        return [
            "-c:v",
            "h264_videotoolbox",
            "-b:v",
            "8M",
            "-maxrate",
            "12M",
            "-bufsize",
            "16M",
            "-allow_sw",
            "1",
        ]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]


def _probe_video_info(source_video: Path) -> tuple[int, int, bool]:
    """Probe display dimensions (accounting for rotation metadata) and audio stream presence via ffprobe."""
    cmd = [
        _ffprobe_bin(),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        str(source_video),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe gagal membaca metadata video: {res.stderr[-300:]}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v_stream:
        raise RuntimeError(f"Stream video tidak ditemukan di {source_video}")
    w = int(v_stream.get("width") or 0)
    h = int(v_stream.get("height") or 0)
    if w <= 0 or h <= 0:
        raise RuntimeError(f"Dimensi video tidak valid ({w}x{h}) pada {source_video}")

    rot = 0
    tags = v_stream.get("tags") or {}
    if "rotate" in tags:
        try:
            rot = int(round(float(tags["rotate"])))
        except Exception:
            rot = 0
    if rot == 0:
        for sd in v_stream.get("side_data_list") or []:
            if "rotation" in sd:
                try:
                    rot = int(round(float(sd["rotation"])))
                    break
                except Exception:
                    pass
    if abs(rot) % 180 == 90:
        w, h = h, w

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    return w, h, has_audio


def _read_exact(stream, n: int) -> Optional[bytes]:
    """Read exactly n bytes from a binary pipe, or return None on EOF."""
    chunks: list[bytes] = []
    remaining = n
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    if remaining != 0:
        return None
    return chunks[0] if len(chunks) == 1 else b"".join(chunks)


def _load_font(
    size: int,
    heavy: bool = True,
    custom_font_path: Optional[Path] = None,
    *,
    bold: Optional[bool] = None,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if custom_font_path is not None:
        try:
            cp = Path(custom_font_path)
            if cp.is_file():
                return ImageFont.truetype(str(cp), size=size)
        except Exception:
            pass
    use_heavy = heavy if bold is None else bool(bold)
    candidates = FONT_CANDIDATES_BOLD if use_heavy else FONT_CANDIDATES_MEDIUM
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return (245, 183, 59, alpha)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16), alpha)


SUPPORTED_ASPECT_RATIOS: tuple[str, ...] = ("9:16", "4:5", "1:1", "16:9")


def _target_dimensions(aspect_ratio: str) -> tuple[int, int]:
    ratio = (aspect_ratio or "9:16").strip()
    if ratio == "16:9":
        return 1920, 1080
    if ratio == "4:5":
        return 1080, 1350
    if ratio == "1:1":
        return 1080, 1080
    return 1080, 1920


def _layout_ref_dim(width: int, height: Optional[int] = None) -> int:
    """Responsive reference dimension so text/cards scale cleanly across 9:16, 4:5, 1:1, and 16:9."""
    if height is None:
        return min(width, 1080)
    return max(360, min(width, int(round(height * 0.88))))


def _progress_bar_geometry(width: int, height: int, position: str = "bottom") -> tuple[int, int]:
    """Compute (y0, bar_h) for the retention progress bar (10px at 1080w, proportional & even)."""
    bar_h = max(6, int(round(10.0 * (width / 1080.0))))
    bar_h += bar_h % 2
    pos = (position or "bottom").strip().lower()
    y0 = 0 if pos == "top" else max(0, height - bar_h)
    return y0, bar_h


def _draw_retention_progress_bar_bgr(
    frame: np.ndarray,
    t: float,
    total_dur: float,
    position: str = "bottom",
    bar_color: str = "#E86A33",
) -> np.ndarray:
    """Draw a viral short-form retention progress bar directly onto a numpy BGR frame (<0.1ms/frame)."""
    h, w = frame.shape[:2]
    y0, bar_h = _progress_bar_geometry(w, h, position)
    y1 = min(h, y0 + bar_h)
    if y1 <= y0 or w <= 0:
        return frame

    p = min(max(float(t) / max(float(total_dur), 0.1), 0.0), 1.0)
    eased_p = p ** 0.82
    fill_w = max(0, min(w, int(w * eased_p)))

    r, g, b, _ = _hex_to_rgba(bar_color, 255)
    # Semi-transparent dark track rgba(10, 12, 16, 0.55) in BGR order
    roi = frame[y0:y1, :, :]
    track_bgr = np.array([16.0, 12.0, 10.0], dtype=np.float32)
    blended = (roi.astype(np.float32) * 0.45 + track_bgr * 0.55).astype(np.uint8)
    frame[y0:y1, :, :] = blended

    if fill_w > 0:
        frame[y0:y1, :fill_w, 0] = b
        frame[y0:y1, :fill_w, 1] = g
        frame[y0:y1, :fill_w, 2] = r
        tip_w = min(2, fill_w)
        tip_x1 = max(0, fill_w - tip_w)
        hi_b = min(255, int(round(b * 0.30 + 255 * 0.70)))
        hi_g = min(255, int(round(g * 0.30 + 255 * 0.70)))
        hi_r = min(255, int(round(r * 0.30 + 255 * 0.70)))
        frame[y0:y1, tip_x1:fill_w, 0] = hi_b
        frame[y0:y1, tip_x1:fill_w, 1] = hi_g
        frame[y0:y1, tip_x1:fill_w, 2] = hi_r
    return frame


def _render_progress_bar_overlay_mov(
    dest_mov: Path,
    width: int,
    height: int,
    total_dur: float,
    fps: int,
    position: str = "bottom",
    bar_color: str = "#E86A33",
) -> tuple[Path, int, int]:
    """Generate a tiny lossless alpha overlay strip (`width x bar_h`) for the retention progress bar."""
    y0, bar_h = _progress_bar_geometry(width, height, position)
    n_frames = max(2, int(round(max(0.1, total_dur) * fps)) + 2)
    r, g, b, _ = _hex_to_rgba(bar_color, 255)
    hi_r = min(255, int(round(r * 0.30 + 255 * 0.70)))
    hi_g = min(255, int(round(g * 0.30 + 255 * 0.70)))
    hi_b = min(255, int(round(b * 0.30 + 255 * 0.70)))

    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{width}x{bar_h}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "qtrle",
        "-pix_fmt",
        "argb",
        str(dest_mov),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    buf = np.empty((bar_h, width, 4), dtype=np.uint8)
    track_rgba = (10, 12, 16, 140)  # rgba(10, 12, 16, 0.55)
    fill_rgba = (r, g, b, 255)
    hi_rgba = (hi_r, hi_g, hi_b, 255)
    safe_dur = max(float(total_dur), 0.1)

    try:
        assert proc.stdin is not None
        for i in range(n_frames):
            t = i / float(fps)
            p = min(max(t / safe_dur, 0.0), 1.0)
            eased_p = p ** 0.82
            fill_w = max(0, min(width, int(width * eased_p)))
            buf[:, :, :] = track_rgba
            if fill_w > 0:
                buf[:, :fill_w, :] = fill_rgba
                tip_w = min(2, fill_w)
                tip_x1 = max(0, fill_w - tip_w)
                buf[:, tip_x1:fill_w, :] = hi_rgba
            proc.stdin.write(buf.tobytes())
    finally:
        if proc.stdin:
            try:
                proc.stdin.close()
            except Exception:
                pass
        stderr_txt = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()

    if rc != 0 or not dest_mov.is_file():
        raise RuntimeError(f"Gagal merender retention progress bar overlay: {stderr_txt[-400:]}")
    return dest_mov, y0, bar_h


def _resolve_dub_audio_path(clip: ClipItem, source_video: Path, project_dir: Path) -> Optional[Path]:
    """Resolve optional AI voice dubbing audio file path safely across source_video.parent and PROJECTS_DIR."""
    dub_fn = getattr(clip, "dub_audio_filename", None)
    if not dub_fn:
        return None
    dub_str = str(dub_fn).strip()
    if not dub_str:
        return None
    dub_rel = Path(dub_str)
    candidates: list[Path] = [
        source_video.parent / dub_str,
        project_dir / dub_str,
        PROJECTS_DIR / project_dir.name / dub_str,
    ]
    if dub_rel.is_absolute():
        candidates.append(dub_rel)
    for cand in candidates:
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                return cand
        except OSError:
            continue
    return None


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    words = text.strip().split()
    if not words:
        return []
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        trial = " ".join(current + [word])
        bbox = draw.textbbox((0, 0), trial, font=font)
        if (bbox[2] - bbox[0]) <= max_width or not current:
            current.append(word)
        else:
            lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def _render_hook_overlay_png(
    dest_path: Path,
    width: int,
    hook_text: str,
    hook_subtext: str = "",
    hook_style: str = "broadcast-card",
    accent_hex: str = "#F5B73B",
    height: Optional[int] = None,
    custom_font_path: Optional[Path] = None,
) -> tuple[Path, int]:
    style_key = (hook_style or "broadcast-card").strip().lower()
    accent_rgba = _hex_to_rgba(accent_hex, 255)
    sub_clean = hook_subtext.strip()
    ref = _layout_ref_dim(width, height)
    is_landscape = bool(height is not None and width > height)

    if style_key == "kinetic-bold":
        # Huge bold centered typography + amber highlight pill behind key phrase, zero heavy dark box
        margin_x = int(width * 0.06)
        max_text_w = min(width - (margin_x * 2) - 40, int(ref * 1.24)) if is_landscape else (width - (margin_x * 2) - 40)
        title_font_size = max(40, int(ref * 0.058))
        sub_font_size = max(18, int(ref * 0.024))
        title_font = _load_font(title_font_size, heavy=True, custom_font_path=custom_font_path)
        sub_font = _load_font(sub_font_size, heavy=True, custom_font_path=custom_font_path)

        dummy = Image.new("RGBA", (width, 120), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dummy)
        lines = _wrap_text(dd, hook_text.strip().upper(), title_font, max_text_w)[:3]
        if not lines:
            lines = [hook_text.strip().upper() or "HIGHLIGHT"]

        line_h = int(title_font_size * 1.30)
        sub_h = (int(sub_font_size * 1.9) + 14) if sub_clean else 0
        pad_top = 18
        pad_bot = 24
        canvas_h = pad_top + sub_h + len(lines) * line_h + pad_bot
        canvas_h += canvas_h % 2

        img = Image.new("RGBA", (width, canvas_h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        y_cursor = pad_top

        if sub_clean:
            sub_upper = sub_clean.upper()
            sb = d.textbbox((0, 0), sub_upper, font=sub_font)
            sw = sb[2] - sb[0]
            sh = sb[3] - sb[1]
            sx = (width - sw) // 2
            d.rounded_rectangle(
                [sx - 20, y_cursor, sx + sw + 20, y_cursor + sh + 16],
                radius=12,
                fill=(14, 16, 20, 210),
                outline=(accent_rgba[0], accent_rgba[1], accent_rgba[2], 190),
                width=2,
            )
            d.text((sx, y_cursor + 6), sub_upper, font=sub_font, fill=accent_rgba)
            y_cursor += sub_h

        stroke_w = max(5, int(title_font_size * 0.13))
        pill_line_idx = len(lines) - 1  # Highlight punchline phrase on final line
        for idx, line in enumerate(lines):
            lb = d.textbbox((0, 0), line, font=title_font)
            lw = lb[2] - lb[0]
            lh = lb[3] - lb[1]
            lx = (width - lw) // 2
            if idx == pill_line_idx:
                d.rounded_rectangle(
                    [lx - 24, y_cursor - 8, lx + lw + 24, y_cursor + lh + 18],
                    radius=16,
                    fill=(0, 0, 0, 120),
                )
                d.rounded_rectangle(
                    [lx - 22, y_cursor - 12, lx + lw + 22, y_cursor + lh + 14],
                    radius=16,
                    fill=accent_rgba,
                )
                d.text((lx, y_cursor - 2), line, font=title_font, fill=(14, 16, 20, 255))
            else:
                d.text(
                    (lx + 4, y_cursor + 5),
                    line,
                    font=title_font,
                    fill=(0, 0, 0, 185),
                    stroke_width=stroke_w,
                    stroke_fill=(0, 0, 0, 225),
                )
                d.text(
                    (lx, y_cursor),
                    line,
                    font=title_font,
                    fill=(252, 250, 246, 255),
                    stroke_width=stroke_w,
                    stroke_fill=(12, 14, 18, 255),
                )
            y_cursor += line_h

        img.save(dest_path, format="PNG")
        return dest_path, canvas_h

    if style_key == "quote-callout":
        # Editorial podcast quote card with oversized quotation glyph + clean accent top rule
        card_w = min(width - int(width * 0.15), int(ref * 1.22)) if is_landscape else (width - int(width * 0.075) * 2)
        card_margin_x = (width - card_w) // 2
        pad_x = int(ref * 0.05)
        pad_y = int(ref * 0.036)

        title_font_size = max(30, int(ref * 0.044))
        sub_font_size = max(18, int(ref * 0.023))
        glyph_font_size = max(62, int(ref * 0.095))
        title_font = _load_font(title_font_size, heavy=True, custom_font_path=custom_font_path)
        sub_font = _load_font(sub_font_size, heavy=False, custom_font_path=custom_font_path)
        glyph_font = _load_font(glyph_font_size, heavy=True, custom_font_path=custom_font_path)

        dummy = Image.new("RGBA", (width, 120), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dummy)
        quote_indent = int(ref * 0.065)
        lines = _wrap_text(dd, hook_text.strip(), title_font, card_w - pad_x * 2 - quote_indent)[:4]
        if not lines:
            lines = [hook_text.strip() or "Quote"]

        line_h = int(title_font_size * 1.28)
        sub_h = (int(sub_font_size * 1.7) + 8) if sub_clean else 0
        card_h = pad_y * 2 + 10 + len(lines) * line_h + sub_h
        canvas_h = card_h + 24
        canvas_h += canvas_h % 2

        img = Image.new("RGBA", (width, canvas_h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        # Soft drop shadow
        d.rounded_rectangle(
            [card_margin_x, 14, card_margin_x + card_w, 14 + card_h],
            radius=18,
            fill=(0, 0, 0, 125),
        )
        # Editorial dark card
        d.rounded_rectangle(
            [card_margin_x, 6, card_margin_x + card_w, 6 + card_h],
            radius=18,
            fill=(15, 17, 22, 232),
            outline=(243, 241, 236, 46),
            width=2,
        )
        # Clean accent top rule
        rule_inset = 26
        d.rounded_rectangle(
            [card_margin_x + rule_inset, 6, card_margin_x + card_w - rule_inset, 12],
            radius=3,
            fill=accent_rgba,
        )
        # Oversized editorial quotation glyph
        d.text(
            (card_margin_x + pad_x - 8, 6 + pad_y - 18),
            "\u201c",
            font=glyph_font,
            fill=accent_rgba,
        )

        x_text = card_margin_x + pad_x + quote_indent
        y_cursor = 6 + pad_y + 6
        for line in lines:
            d.text((x_text, y_cursor), line, font=title_font, fill=(248, 246, 241, 255))
            y_cursor += line_h

        if sub_clean:
            y_cursor += 8
            d.text(
                (x_text, y_cursor),
                f"\u2014 {sub_clean}",
                font=sub_font,
                fill=(accent_rgba[0], accent_rgba[1], accent_rgba[2], 235),
            )

        img.save(dest_path, format="PNG")
        return dest_path, canvas_h

    if style_key == "stat-impact":
        # High-impact oversized headline banner with strong contrast backing
        banner_w = min(width - int(width * 0.08), int(ref * 1.28)) if is_landscape else (width - int(width * 0.04) * 2)
        margin_x = (width - banner_w) // 2
        pad_x = int(ref * 0.042)
        pad_y = int(ref * 0.032)

        title_font_size = max(38, int(ref * 0.054))
        kicker_font_size = max(18, int(ref * 0.023))
        title_font = _load_font(title_font_size, heavy=True, custom_font_path=custom_font_path)
        kicker_font = _load_font(kicker_font_size, heavy=True, custom_font_path=custom_font_path)

        dummy = Image.new("RGBA", (width, 120), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dummy)
        lines = _wrap_text(dd, hook_text.strip().upper(), title_font, banner_w - pad_x * 2)[:3]
        if not lines:
            lines = [hook_text.strip().upper() or "KEY INSIGHT"]

        line_h = int(title_font_size * 1.22)
        kicker_text = (sub_clean or "KEY INSIGHT").upper()
        kicker_h = int(kicker_font_size * 1.65)
        banner_h = pad_y * 2 + kicker_h + len(lines) * line_h + 10
        canvas_h = banner_h + 24
        canvas_h += canvas_h % 2

        img = Image.new("RGBA", (width, canvas_h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        # High-contrast shadow + near-opaque solid dark banner
        d.rounded_rectangle(
            [margin_x, 14, margin_x + banner_w, 14 + banner_h],
            radius=12,
            fill=(0, 0, 0, 165),
        )
        d.rounded_rectangle(
            [margin_x, 6, margin_x + banner_w, 6 + banner_h],
            radius=12,
            fill=(10, 12, 16, 246),
        )
        # Bold accent top & bottom impact bars
        d.rectangle([margin_x + 12, 6, margin_x + banner_w - 12, 13], fill=accent_rgba)
        d.rectangle([margin_x + 12, 6 + banner_h - 7, margin_x + banner_w - 12, 6 + banner_h], fill=accent_rgba)

        # Kicker pill centered at top
        kb = d.textbbox((0, 0), kicker_text, font=kicker_font)
        kw = kb[2] - kb[0]
        kh = kb[3] - kb[1]
        kx = (width - kw) // 2
        ky = 6 + pad_y - 2
        d.rounded_rectangle([kx - 16, ky - 4, kx + kw + 16, ky + kh + 8], radius=6, fill=accent_rgba)
        d.text((kx, ky), kicker_text, font=kicker_font, fill=(12, 14, 18, 255))

        y_cursor = ky + kicker_h + 6
        for line in lines:
            tokens = line.split()
            space_w = int(d.textlength(" ", font=title_font))
            tok_ws = [int(d.textlength(tok, font=title_font)) for tok in tokens]
            total_w = sum(tok_ws) + space_w * max(0, len(tokens) - 1)
            cx_tok = (width - total_w) // 2
            for tok, tw in zip(tokens, tok_ws):
                is_stat = bool(re.search(r"[\d%$xX+]", tok)) and any(ch.isdigit() for ch in tok)
                fill_col = accent_rgba if is_stat else (250, 248, 244, 255)
                d.text((cx_tok, y_cursor), tok, font=title_font, fill=fill_col)
                cx_tok += tw + space_w
            y_cursor += line_h

        img.save(dest_path, format="PNG")
        return dest_path, canvas_h

    # Default: broadcast-card (dark broadcast slate + warm vermilion tally bar)
    card_w = min(width - int(width * 0.13), int(ref * 1.24)) if is_landscape else (width - int(width * 0.065) * 2)
    card_margin_x = (width - card_w) // 2
    pad_x = int(ref * 0.042)
    pad_y = int(ref * 0.032)

    title_font_size = max(32, int(ref * 0.048))
    sub_font_size = max(18, int(ref * 0.023))
    title_font = _load_font(title_font_size, heavy=True, custom_font_path=custom_font_path)
    sub_font = _load_font(sub_font_size, heavy=False, custom_font_path=custom_font_path)

    dummy = Image.new("RGBA", (width, 100), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)
    text_max_w = card_w - (pad_x * 2) - 18
    lines = _wrap_text(draw, hook_text, title_font, text_max_w)[:4]

    line_h = int(title_font_size * 1.24)
    sub_h = int(sub_font_size * 1.55) if sub_clean else 0
    card_h = pad_y * 2 + sub_h + (len(lines) * line_h)
    canvas_h = card_h + 24
    canvas_h += canvas_h % 2

    img = Image.new("RGBA", (width, canvas_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    # Drop shadow
    d.rounded_rectangle(
        [card_margin_x, 12, card_margin_x + card_w, 12 + card_h],
        radius=20,
        fill=(0, 0, 0, 125),
    )
    # Broadcast slate card
    d.rounded_rectangle(
        [card_margin_x, 6, card_margin_x + card_w, 6 + card_h],
        radius=20,
        fill=(16, 19, 23, 238),
        outline=(243, 241, 236, 58),
        width=2,
    )
    # Warm vermilion broadcast tally bar on left
    d.rounded_rectangle(
        [card_margin_x + 14, 6 + pad_y - 4, card_margin_x + 22, 6 + card_h - pad_y + 4],
        radius=4,
        fill=(232, 106, 51, 255),
    )

    y_cursor = 6 + pad_y
    x_text = card_margin_x + pad_x + 12

    if sub_clean:
        d.text(
            (x_text, y_cursor),
            sub_clean,
            font=sub_font,
            fill=(245, 183, 59, 255),
        )
        y_cursor += sub_h

    for line in lines:
        d.text(
            (x_text, y_cursor),
            line,
            font=title_font,
            fill=(248, 246, 241, 255),
        )
        y_cursor += line_h

    img.save(dest_path, format="PNG")
    return dest_path, canvas_h


def _render_watermark_overlay_png(
    dest_path: Path,
    target_w: int,
    wm: WatermarkConfig,
    target_h: Optional[int] = None,
    custom_font_path: Optional[Path] = None,
) -> Optional[tuple[Path, int, int]]:
    if not wm.enabled:
        return None

    show_logo = wm.mode in ("logo", "both") and bool(wm.logo_filename)
    show_text = wm.mode in ("text", "both") and bool(wm.text.strip())
    ref_dim = min(target_w, target_h) if target_h else min(target_w, 1080)

    logo_img: Optional[Image.Image] = None
    if show_logo and wm.logo_filename:
        logo_path = (WATERMARKS_DIR / wm.logo_filename).resolve()
        if logo_path.is_file():
            raw_logo = Image.open(logo_path).convert("RGBA")
            scale = max(0.06, min(0.50, float(wm.scale)))
            logo_max_w = max(48, int(ref_dim * scale))
            logo_max_h = max(48, int(logo_max_w * 0.72)) if wm.mode == "both" and wm.layout == "horizontal" else logo_max_w
            raw_logo.thumbnail((logo_max_w, logo_max_h), Image.Resampling.LANCZOS)
            logo_img = raw_logo

    if not logo_img and not show_text:
        return None

    scale = max(0.06, min(0.50, float(wm.scale)))
    font_size = max(20, int(ref_dim * scale * 0.22))
    font = _load_font(font_size, heavy=True, custom_font_path=custom_font_path)
    text_str = wm.text.strip()
    stroke_w = max(2, int(font_size * 0.09))

    text_w = 0
    text_h = 0
    if show_text:
        dummy = Image.new("RGBA", (target_w, 200), (0, 0, 0, 0))
        dd = ImageDraw.Draw(dummy)
        bbox = dd.textbbox((0, 0), text_str, font=font, stroke_width=stroke_w)
        text_w = max(1, bbox[2] - bbox[0]) + 8
        text_h = max(1, bbox[3] - bbox[1]) + 8

    gap = max(10, int(font_size * 0.45)) if (logo_img and show_text) else 0
    pad = 8

    if logo_img and show_text:
        if wm.layout == "stacked":
            comp_w = max(logo_img.width, text_w) + pad * 2
            comp_h = logo_img.height + gap + text_h + pad * 2
        else:
            comp_w = logo_img.width + gap + text_w + pad * 2
            comp_h = max(logo_img.height, text_h) + pad * 2
    elif logo_img:
        comp_w = logo_img.width + pad * 2
        comp_h = logo_img.height + pad * 2
    else:
        comp_w = text_w + pad * 2
        comp_h = text_h + pad * 2

    # Ensure even dimensions for clean FFmpeg alpha compositing
    comp_w += comp_w % 2
    comp_h += comp_h % 2

    canvas = Image.new("RGBA", (comp_w, comp_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    text_rgba = _hex_to_rgba(wm.text_color, 255)

    if logo_img and show_text:
        if wm.layout == "stacked":
            lx = (comp_w - logo_img.width) // 2
            ly = pad
            canvas.alpha_composite(logo_img, (lx, ly))
            tx = (comp_w - text_w) // 2 + 4
            ty = pad + logo_img.height + gap
        else:
            lx = pad
            ly = (comp_h - logo_img.height) // 2
            canvas.alpha_composite(logo_img, (lx, ly))
            tx = pad + logo_img.width + gap
            ty = (comp_h - text_h) // 2 + 2
        draw.text((tx + 2, ty + 3), text_str, font=font, fill=(0, 0, 0, 150), stroke_width=stroke_w, stroke_fill=(0, 0, 0, 180))
        draw.text((tx, ty), text_str, font=font, fill=text_rgba, stroke_width=stroke_w, stroke_fill=(12, 14, 17, 220))
    elif logo_img:
        canvas.alpha_composite(logo_img, ((comp_w - logo_img.width) // 2, (comp_h - logo_img.height) // 2))
    elif show_text:
        tx = (comp_w - text_w) // 2 + 4
        ty = (comp_h - text_h) // 2 + 2
        draw.text((tx + 2, ty + 3), text_str, font=font, fill=(0, 0, 0, 150), stroke_width=stroke_w, stroke_fill=(0, 0, 0, 180))
        draw.text((tx, ty), text_str, font=font, fill=text_rgba, stroke_width=stroke_w, stroke_fill=(12, 14, 17, 220))

    # Apply global watermark opacity cleanly to alpha channel
    opacity = max(0.05, min(1.0, float(wm.opacity)))
    if opacity < 0.999:
        r, g, b, a = canvas.split()
        a = a.point(lambda p: int(round(p * opacity)))
        canvas = Image.merge("RGBA", (r, g, b, a))

    canvas.save(dest_path, format="PNG")
    return dest_path, comp_w, comp_h


def _make_word_timestamp(
    word: str,
    start: float,
    end: float,
    speaker: Optional[str] = None,
) -> WordTimestamp:
    if "speaker" in WordTimestamp.model_fields:
        return WordTimestamp(word=word, start=start, end=end, speaker=speaker)
    wt = WordTimestamp(word=word, start=start, end=end)
    if speaker is not None:
        object.__setattr__(wt, "speaker", speaker)
    return wt


def _resolve_speaker_accent_color(
    speaker: Optional[str],
    default_accent: str,
    speaker_map: dict[str, str],
) -> str:
    if not speaker:
        return default_accent
    sp = str(speaker).strip().upper()
    if not sp:
        return default_accent
    if sp in speaker_map:
        return speaker_map[sp]
    palette = (default_accent, *SPEAKER_CAPTION_EXTRA_COLORS)
    m = re.match(r"^SPEAKER[_\-\s]*(\d+)$", sp)
    if m:
        color = palette[int(m.group(1)) % len(palette)]
    else:
        color = palette[len(speaker_map) % len(palette)]
    speaker_map[sp] = color
    return color


def _collect_clip_words(
    transcript: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
) -> list[WordTimestamp]:
    words: list[WordTimestamp] = []
    clip_dur = max(0.5, clip_end - clip_start)

    for seg in transcript:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        seg_speaker = getattr(seg, "speaker", None)
        if seg.words:
            for w in seg.words:
                if w.end <= clip_start or w.start >= clip_end:
                    continue
                s = max(0.0, w.start - clip_start)
                e = min(clip_dur, max(s + 0.08, w.end - clip_start))
                w_speaker = getattr(w, "speaker", None) or seg_speaker
                words.append(_make_word_timestamp(word=w.word.strip(), start=s, end=e, speaker=w_speaker))
        else:
            tokens = seg.text.strip().split()
            if not tokens:
                continue
            seg_s = max(0.0, seg.start - clip_start)
            seg_e = min(clip_dur, seg.end - clip_start)
            step = max(0.1, (seg_e - seg_s) / len(tokens))
            for i, tok in enumerate(tokens):
                s = seg_s + i * step
                e = min(clip_dur, s + step)
                words.append(_make_word_timestamp(word=tok, start=s, end=e, speaker=seg_speaker))

    words.sort(key=lambda w: w.start)
    return words


def _group_words_into_phrases(
    words: list[WordTimestamp],
    max_words: int = 4,
    max_chars: int = 24,
    break_on_speaker: bool = True,
) -> list[list[WordTimestamp]]:
    phrases: list[list[WordTimestamp]] = []
    buf: list[WordTimestamp] = []
    for w in words:
        tok = w.word.strip()
        if not tok:
            continue
        candidate_len = sum(len(x.word) + 1 for x in buf) + len(tok)
        gap = (w.start - buf[-1].end) if buf else 0.0
        prev_sp = getattr(buf[-1], "speaker", None) if buf else None
        cur_sp = getattr(w, "speaker", None)
        speaker_changed = bool(break_on_speaker and prev_sp and cur_sp and prev_sp != cur_sp)
        if buf and (len(buf) >= max_words or candidate_len > max_chars or gap > 0.75 or speaker_changed):
            phrases.append(buf)
            buf = [w]
        else:
            buf.append(w)

        # Break phrases cleanly at sentence/clause punctuation
        cleaned_tail = tok.rstrip('"\'”’)]}')
        if cleaned_tail.endswith((".", "?", "!", ",")):
            phrases.append(buf)
            buf = []
    if buf:
        phrases.append(buf)
    return phrases


def _phrase_in_windows(
    phrase: list[WordTimestamp],
    windows: Optional[list[tuple[float, float]]],
) -> bool:
    if not phrase or not windows:
        return False
    p_start = phrase[0].start
    p_end = max(p_start + 0.05, phrase[-1].end)
    p_dur = p_end - p_start
    p_mid = (p_start + p_end) * 0.5
    overlap = 0.0
    for ws, we in windows:
        if ws <= p_mid <= we:
            return True
        ov = min(p_end, we) - max(p_start, ws)
        if ov > 0.0:
            overlap += ov
    return overlap >= (p_dur * 0.5)


def _normalize_translated_captions(
    raw_translations: Any,
    lang: str,
    clip_start: float,
    clip_dur: float,
) -> list[tuple[float, float, str]]:
    """Normalize `clip.translated_captions` (list of dicts/models or lang-keyed dict) to [(start, end, text)]."""
    if not raw_translations:
        return []

    lang_key = str(lang or "").strip().lower()
    items: Any = raw_translations
    if isinstance(raw_translations, dict):
        if lang_key and lang_key in raw_translations and isinstance(raw_translations[lang_key], list):
            items = raw_translations[lang_key]
        else:
            # Fallback to first list value if dict is keyed by language code
            list_val = next((v for v in raw_translations.values() if isinstance(v, list)), None)
            if list_val is None:
                return []
            items = list_val

    if not isinstance(items, (list, tuple)):
        return []

    out: list[tuple[float, float, str]] = []
    for item in items:
        if isinstance(item, dict):
            s_raw = item.get("start_offset", item.get("start"))
            e_raw = item.get("end_offset", item.get("end"))
            txt_raw = item.get("translated_text") or item.get("translation") or item.get("text") or ""
        else:
            s_raw = getattr(item, "start_offset", getattr(item, "start", None))
            e_raw = getattr(item, "end_offset", getattr(item, "end", None))
            txt_raw = (
                getattr(item, "translated_text", None)
                or getattr(item, "translation", None)
                or getattr(item, "text", None)
                or ""
            )

        txt = str(txt_raw).strip()
        if not txt or s_raw is None or e_raw is None:
            continue
        try:
            s = float(s_raw)
            e = float(e_raw)
        except Exception:
            continue

        # Convert project-absolute timestamps to clip-relative if clearly outside [0 .. clip_dur]
        if clip_start > 0.0 and s >= clip_start - 0.1 and e > clip_dur + 0.15:
            s -= clip_start
            e -= clip_start

        s = max(0.0, min(clip_dur, s))
        e = max(s + 0.05, min(clip_dur, e))
        if s < clip_dur - 0.02:
            out.append((s, e, txt))

    out.sort(key=lambda x: x[0])
    return out


def _remap_translated_captions(
    translations: list[tuple[float, float, str]],
    keep_intervals: list[tuple[float, float]],
    remap_t: Callable[[float], float],
    compact_dur: float,
) -> list[tuple[float, float, str]]:
    if not translations:
        return []
    out: list[tuple[float, float, str]] = []
    for s, e, txt in translations:
        dur = max(0.05, e - s)
        ov = sum(max(0.0, min(e, ke) - max(s, ks)) for ks, ke in keep_intervals)
        if ov < dur * 0.25:
            continue
        ns = max(0.0, min(compact_dur, remap_t(s)))
        ne = max(ns + 0.05, min(compact_dur, remap_t(e)))
        if ns < compact_dur - 0.02:
            out.append((round(ns, 4), round(ne, 4), txt))
    return out


def _match_translation_for_phrase(
    phrase: list[WordTimestamp],
    translations: list[tuple[float, float, str]],
) -> Optional[str]:
    if not phrase or not translations:
        return None
    p_start = float(phrase[0].start)
    p_end = max(p_start + 0.05, float(phrase[-1].end))
    p_mid = (p_start + p_end) * 0.5

    best_txt: Optional[str] = None
    best_score = 0.0
    for ts, te, txt in translations:
        ov = min(p_end, te) - max(p_start, ts)
        if ov > best_score:
            best_score = ov
            best_txt = txt
        elif ov <= 0.0 and ts <= p_mid <= te and best_txt is None:
            best_txt = txt
    return best_txt


def _render_caption_plate(
    dest_path: Path,
    width: int,
    plate_h: int,
    phrase: list[WordTimestamp],
    active_idx: int,
    preset: str,
    accent_hex: str,
    center_y: Optional[int] = None,
    active_scale: Optional[float] = None,
    translation_line: Optional[str] = None,
    height: Optional[int] = None,
    emoji_img: Optional[Image.Image] = None,
    emoji_base_px: int = 0,
    custom_font_path: Optional[Path] = None,
) -> Path:
    img = Image.new("RGBA", (width, plate_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    accent_rgba = _hex_to_rgba(accent_hex, 255)
    ref_w = _layout_ref_dim(width, height)

    if preset == "hormozi":
        font_size = max(40, int(ref_w * 0.055))
        layout_scale = 1.10
        render_scale = active_scale if active_scale is not None else 1.10
        font = _load_font(font_size, heavy=True, custom_font_path=custom_font_path)
        layout_active_font = _load_font(int(font_size * layout_scale), heavy=True, custom_font_path=custom_font_path)
        render_active_font = _load_font(int(font_size * render_scale), heavy=True, custom_font_path=custom_font_path)
        display_words = [w.word.upper() for w in phrase]
        stroke_w = max(5, int(font_size * 0.14))
    elif preset == "broadcast":
        font_size = max(34, int(ref_w * 0.044))
        layout_scale = 1.0
        render_scale = 1.0
        font = _load_font(font_size, heavy=True, custom_font_path=custom_font_path)
        layout_active_font = font
        render_active_font = font
        display_words = [w.word for w in phrase]
        stroke_w = 0
    else:  # minimal
        font_size = max(32, int(ref_w * 0.041))
        layout_scale = 1.06
        render_scale = active_scale if active_scale is not None else 1.06
        font = _load_font(font_size, heavy=False, custom_font_path=custom_font_path)
        layout_active_font = _load_font(int(font_size * layout_scale), heavy=True, custom_font_path=custom_font_path)
        render_active_font = _load_font(int(font_size * render_scale), heavy=True, custom_font_path=custom_font_path)
        display_words = [w.word for w in phrase]
        stroke_w = max(3, int(font_size * 0.08))

    space_w = int(d.textlength(" ", font=font) * 1.2)
    word_widths = [
        int(d.textlength(tok, font=layout_active_font if idx == active_idx else font))
        for idx, tok in enumerate(display_words)
    ]
    total_w = sum(word_widths) + space_w * max(0, len(display_words) - 1)

    # Reserve margin for max pop scale (1.18x) so popped active words stay safely inside 88% width
    pop_pad_px = int(font_size * 0.35) if preset == "hormozi" else 0
    max_line_w = min(int(width * 0.88), int(ref_w * 1.28)) - pop_pad_px
    if total_w > max_line_w and font_size > 24:
        scale = max_line_w / max(1, total_w)
        font_size = max(24, int(font_size * scale))
        font = _load_font(font_size, heavy=(preset != "minimal"), custom_font_path=custom_font_path)
        layout_active_font = _load_font(max(26, int(font_size * layout_scale)), heavy=True, custom_font_path=custom_font_path)
        render_active_font = _load_font(max(26, int(font_size * render_scale)), heavy=True, custom_font_path=custom_font_path)
        space_w = int(d.textlength(" ", font=font) * 1.2)
        word_widths = [
            int(d.textlength(tok, font=layout_active_font if idx == active_idx else font))
            for idx, tok in enumerate(display_words)
        ]
        total_w = sum(word_widths) + space_w * max(0, len(display_words) - 1)

    # Pre-measure optional bilingual translation pill (second line below main caption)
    trans_clean = (translation_line or "").strip()
    trans_lines: list[str] = []
    trans_font: Optional[ImageFont.ImageFont] = None
    trans_font_size = 0
    trans_block_h = 0
    trans_line_h = 0
    trans_pad_x = 24
    trans_pad_y = 10
    trans_gap = 18
    if trans_clean:
        trans_font_size = max(20, int(font_size * 0.56))
        trans_font = _load_font(trans_font_size, heavy=False, custom_font_path=custom_font_path)
        trans_lines = _wrap_text(d, trans_clean, trans_font, min(int(width * 0.84), int(ref_w * 1.18)))[:2]
        if trans_lines:
            trans_line_h = int(trans_font_size * 1.28)
            trans_block_h = trans_pad_y * 2 + len(trans_lines) * trans_line_h

    render_active_size = max(26, int(font_size * render_scale))
    emoji_slot_h = max(emoji_base_px, emoji_img.height) if emoji_img is not None else 0
    emoji_gap = 14 if emoji_slot_h > 0 else 0
    pill_headroom = 18 if preset == "hormozi" else 12
    need_above = (render_active_size // 2) + pill_headroom + (emoji_slot_h + emoji_gap if emoji_slot_h > 0 else 0)
    need_below = (render_active_size // 2) + pill_headroom + ((trans_block_h + trans_gap) if trans_lines else 0)

    base_cy = (plate_h // 2) if center_y is None else center_y
    if trans_lines and emoji_slot_h > 0:
        cy = base_cy + (emoji_slot_h - trans_block_h) // 4
    elif trans_lines:
        cy = base_cy - (trans_block_h + trans_gap) // 2
    elif emoji_slot_h > 0:
        cy = base_cy + (emoji_slot_h + emoji_gap) // 4
    else:
        cy = base_cy

    min_cy = need_above + 4
    max_cy = plate_h - need_below - 4
    if min_cy <= max_cy:
        cy = max(min_cy, min(max_cy, cy))
    else:
        cy = max(int(render_active_size * 0.75), min(plate_h - int(render_active_size * 0.75), base_cy))

    start_x = (width - total_w) // 2
    y_text = cy - (font_size // 2) - 4

    # Composite contextual animated pop-in emoji cleanly above the caption line
    if emoji_img is not None:
        em_rgba = emoji_img if emoji_img.mode == "RGBA" else emoji_img.convert("RGBA")
        if em_rgba.width > width or em_rgba.height > plate_h:
            em_rgba = em_rgba.copy()
            em_rgba.thumbnail((max(16, width - 8), max(16, plate_h - 8)), Image.Resampling.LANCZOS)
        text_top = cy - (render_active_size // 2) - pill_headroom
        em_anchor_h = emoji_base_px if emoji_base_px > 0 else em_rgba.height
        em_cy = text_top - emoji_gap - (em_anchor_h // 2)
        ex = max(0, min(width - em_rgba.width, (width - em_rgba.width) // 2))
        ey = max(2, min(max(2, plate_h - em_rgba.height - 2), em_cy - em_rgba.height // 2))
        img.alpha_composite(em_rgba, (ex, ey))

    if preset == "broadcast":
        pad_x = 30
        pad_y = 18
        d.rounded_rectangle(
            [start_x - pad_x, y_text - pad_y, start_x + total_w + pad_x, y_text + font_size + pad_y + 6],
            radius=14,
            fill=(14, 16, 19, 224),
            outline=(243, 241, 236, 42),
            width=2,
        )

    cursor_x = start_x
    for idx, tok in enumerate(display_words):
        slot_w = word_widths[idx]
        is_active = idx == active_idx
        use_font = render_active_font if is_active else font
        if is_active:
            actual_w = int(d.textlength(tok, font=use_font))
            draw_x = cursor_x + (slot_w - actual_w) // 2
            y_draw = cy - (render_active_size // 2) - (8 if preset == "hormozi" else 4)
        else:
            actual_w = slot_w
            draw_x = cursor_x
            y_draw = y_text

        if preset == "hormozi" and is_active:
            pill_pad_x = 18 if render_scale > 1.13 else 16
            pill_pad_y = 12 if render_scale > 1.13 else 10
            d.rounded_rectangle(
                [draw_x - pill_pad_x, y_draw - pill_pad_y, draw_x + actual_w + pill_pad_x, y_draw + render_active_size + pill_pad_y + 4],
                radius=15,
                fill=accent_rgba,
            )
            d.text(
                (draw_x, y_draw),
                tok,
                font=use_font,
                fill=(16, 18, 22, 255),
            )
        elif preset == "hormozi":
            d.text(
                (draw_x + 3, y_draw + 4),
                tok,
                font=use_font,
                fill=(0, 0, 0, 175),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 220),
            )
            d.text(
                (draw_x, y_draw),
                tok,
                font=use_font,
                fill=(252, 250, 246, 255),
                stroke_width=stroke_w,
                stroke_fill=(12, 14, 17, 255),
            )
        elif preset == "broadcast":
            d.text(
                (draw_x, y_draw),
                tok,
                font=use_font,
                fill=accent_rgba if is_active else (245, 243, 238, 255),
            )
        else:  # minimal
            d.text(
                (draw_x, y_draw),
                tok,
                font=use_font,
                fill=accent_rgba if is_active else (250, 248, 243, 255),
                stroke_width=stroke_w,
                stroke_fill=(10, 12, 15, 230),
            )

        cursor_x += slot_w + space_w

    # Render bilingual translation pill cleanly underneath main caption line
    if trans_lines and trans_font is not None:
        line_ws = [int(d.textlength(ln, font=trans_font)) for ln in trans_lines]
        pill_w = min(int(width * 0.90), max(line_ws) + trans_pad_x * 2)
        pill_x1 = (width - pill_w) // 2
        pill_x2 = pill_x1 + pill_w
        pill_y1 = min(
            plate_h - trans_block_h - 6,
            cy + (render_active_size // 2) + trans_gap,
        )
        pill_y2 = pill_y1 + trans_block_h
        d.rounded_rectangle(
            [pill_x1, pill_y1 + 3, pill_x2, pill_y2 + 3],
            radius=13,
            fill=(0, 0, 0, 115),
        )
        d.rounded_rectangle(
            [pill_x1, pill_y1, pill_x2, pill_y2],
            radius=13,
            fill=(12, 14, 19, 226),
            outline=(243, 241, 236, 62),
            width=2,
        )
        ty_cur = pill_y1 + trans_pad_y
        for ln, lw in zip(trans_lines, line_ws):
            lx = (width - lw) // 2
            d.text((lx, ty_cur), ln, font=trans_font, fill=(246, 244, 238, 255))
            ty_cur += trans_line_h

    img.save(dest_path, format="PNG")
    return dest_path


def _build_captions_ffconcat(
    work_dir: Path,
    width: int,
    height: int,
    clip_duration: float,
    transcript: list[TranscriptSegment],
    clip: ClipItem,
    words_override: Optional[list[WordTimestamp]] = None,
    split2_windows: Optional[list[tuple[float, float]]] = None,
    translations_override: Optional[list[tuple[float, float, str]]] = None,
    custom_font_path: Optional[Path] = None,
) -> Optional[tuple[Path, int, int]]:
    if clip.style.subtitle_preset == "off":
        return None
    if custom_font_path is None:
        custom_font_path = _resolve_custom_font_path(getattr(clip.style, "custom_font_filename", None))

    words = words_override if words_override is not None else _collect_clip_words(transcript, clip.start_time, clip.end_time)
    if not words:
        return None

    phrases = _group_words_into_phrases(
        words,
        break_on_speaker=bool(getattr(clip.style, "speaker_colored_captions", True)),
    )
    if not phrases:
        return None

    translate_lang = str(getattr(clip.style, "subtitle_translate_lang", "off") or "off").strip().lower()
    bilingual_mode = bool(getattr(clip.style, "subtitle_bilingual", False))
    translations: list[tuple[float, float, str]] = []
    if translate_lang != "off":
        if translations_override is not None:
            translations = translations_override
        else:
            translations = _normalize_translated_captions(
                getattr(clip, "translated_captions", None),
                lang=translate_lang,
                clip_start=clip.start_time,
                clip_dur=clip_duration,
            )

    # Match translation per phrase; in non-bilingual translate mode, replace primary words with translated words
    phrase_translations: list[Optional[str]] = []
    effective_phrases: list[list[WordTimestamp]] = []
    for phrase in phrases:
        matched_tr = _match_translation_for_phrase(phrase, translations) if translations else None
        if translations and not bilingual_mode and matched_tr:
            tokens = matched_tr.split()
            if tokens:
                p_start = float(phrase[0].start)
                p_end = max(p_start + 0.08, float(phrase[-1].end))
                sp = getattr(phrase[0], "speaker", None)
                weights = [max(1, len(tok)) for tok in tokens]
                w_sum = float(sum(weights))
                cur_t = p_start
                tr_words: list[WordTimestamp] = []
                for ti, (tok, wt) in enumerate(zip(tokens, weights)):
                    dur_t = (p_end - p_start) * (wt / w_sum)
                    ws = cur_t
                    we = p_end if ti == len(tokens) - 1 else min(p_end, cur_t + dur_t)
                    tr_words.append(_make_word_timestamp(tok, ws, max(ws + 0.05, we), speaker=sp))
                    cur_t += dur_t
                effective_phrases.append(tr_words)
                phrase_translations.append(None)
                continue
        effective_phrases.append(phrase)
        phrase_translations.append(matched_tr if bilingual_mode else None)

    has_bilingual_lines = any(bool(t) for t in phrase_translations)
    speaker_colored = bool(getattr(clip.style, "speaker_colored_captions", True))
    speaker_color_map: dict[str, str] = {}

    caption_emojis_enabled = bool(getattr(clip.style, "caption_emojis", False))
    phrase_emojis: list[Optional[str]] = []
    for phrase in effective_phrases:
        em: Optional[str] = None
        if caption_emojis_enabled:
            group_text = " ".join(w.word.strip() for w in phrase if w.word.strip())
            try:
                em = pick_contextual_emoji(group_text)
            except Exception:
                em = None
        phrase_emojis.append(em)
    has_emojis = any(bool(e) for e in phrase_emojis)

    # Dynamic safe-zone Y placement adapted cleanly across 9:16, 4:5, 1:1, and 16:9:
    # - Respect caption_y_override if explicitly configured
    # - Automatically move to 0.50 (center divider) during split-2/split-3/grid-4 shots
    # - Adapt default lower-third safe zone per aspect ratio so faces & bottom UI stay clear
    aspect_h_over_w = height / float(max(1, width))
    if aspect_h_over_w > 1.50:
        default_y_ratio = 0.70  # 9:16 (safe above TikTok/Reels bottom UI)
    elif aspect_h_over_w > 1.10:
        default_y_ratio = 0.75  # 4:5 (IG Feed portrait safe lower third)
    elif aspect_h_over_w >= 0.85:
        default_y_ratio = 0.77  # 1:1 (Square feed safe lower third)
    else:
        default_y_ratio = 0.81  # 16:9 (Landscape broadcast lower third)

    y_override = getattr(clip.style, "caption_y_override", None)
    phrase_y_ratios: list[float] = []
    for phrase in effective_phrases:
        if y_override is not None:
            phrase_y_ratios.append(max(0.15, min(0.88, float(y_override))))
        elif _phrase_in_windows(phrase, split2_windows):
            phrase_y_ratios.append(0.50)
        else:
            phrase_y_ratios.append(default_y_ratio)

    ref_w = _layout_ref_dim(width, height)
    text_band_h = max(210, int(ref_w * 0.26))
    if has_bilingual_lines:
        text_band_h += max(100, int(ref_w * 0.10))
    if has_emojis:
        text_band_h += max(116, int(ref_w * 0.14))
    text_band_h = min(height - (height % 2), text_band_h)

    y_centers_px = [int(round(height * r)) for r in phrase_y_ratios]
    band_top = max(0, min(y_centers_px) - text_band_h // 2)
    band_top -= band_top % 2
    band_bottom = min(height, max(y_centers_px) + text_band_h // 2)
    band_h = max(text_band_h, band_bottom - band_top)
    band_h += band_h % 2
    if band_h > height:
        band_h = height - (height % 2)
    if band_top + band_h > height:
        band_top = max(0, height - band_h)
        band_top -= band_top % 2

    emoji_base_px = max(46, int(ref_w * 0.068))
    emoji_cache: dict[tuple[str, int], Optional[Image.Image]] = {}

    def _get_emoji_img(emoji_char: Optional[str], scale: float) -> Optional[Image.Image]:
        if not emoji_char:
            return None
        sz = max(24, int(round(emoji_base_px * scale)))
        key = (emoji_char, sz)
        if key not in emoji_cache:
            try:
                emoji_cache[key] = render_emoji_rgba(emoji_char, sz)
            except Exception:
                emoji_cache[key] = None
        return emoji_cache[key]

    def _emoji_pop_scale(elapsed_s: float) -> float:
        # Crisp 150ms pop-in curve: 0.65 -> 1.15 -> 1.05 -> 1.00
        if elapsed_s < 0.05:
            return 0.65
        if elapsed_s < 0.11:
            return 1.15
        if elapsed_s < 0.15:
            return 1.05
        return 1.0

    cap_dir = work_dir / "captions"
    cap_dir.mkdir(parents=True, exist_ok=True)

    blank_path = cap_dir / "blank.png"
    Image.new("RGBA", (width, band_h), (0, 0, 0, 0)).save(blank_path, format="PNG")

    entries: list[tuple[Path, float]] = []
    cursor = 0.0
    frame_idx = 0

    for phrase, y_center_px, tr_line, phrase_emoji in zip(
        effective_phrases, y_centers_px, phrase_translations, phrase_emojis
    ):
        center_in_plate = max(text_band_h // 2, min(band_h - text_band_h // 2, y_center_px - band_top))
        phrase_start = max(cursor, float(phrase[0].start))
        for w_idx, w in enumerate(phrase):
            w_start = max(cursor, w.start)
            if w_start >= clip_duration - 0.02:
                break
            next_start = phrase[w_idx + 1].start if (w_idx + 1) < len(phrase) else w.end
            w_end = min(clip_duration, max(w_start + 0.05, min(w.end, next_start)))
            if w_start > cursor + 0.02:
                entries.append((blank_path, w_start - cursor))

            word_dur = max(0.05, w_end - w_start)
            w_speaker = getattr(w, "speaker", None)
            word_accent = (
                _resolve_speaker_accent_color(w_speaker, clip.style.subtitle_accent_color, speaker_color_map)
                if speaker_colored and w_speaker
                else clip.style.subtitle_accent_color
            )

            # Build synchronized sub-frame timeline combining Hormozi word-pop & 150ms emoji pop-in
            raw_cuts: list[float] = [w_start, w_end]
            if clip.style.subtitle_preset == "hormozi" and word_dur >= 0.11:
                raw_cuts.append(w_start + 0.06)
            if phrase_emoji:
                for dt in (0.05, 0.11, 0.15):
                    kt = phrase_start + dt
                    if w_start + 0.025 < kt < w_end - 0.025:
                        raw_cuts.append(kt)

            raw_cuts.sort()
            cuts: list[float] = [raw_cuts[0]]
            for t_cut in raw_cuts[1:-1]:
                if t_cut - cuts[-1] >= 0.025 and (w_end - t_cut) >= 0.025:
                    cuts.append(t_cut)
            cuts.append(w_end)

            for seg_s, seg_e in zip(cuts[:-1], cuts[1:]):
                seg_dur = max(0.025, seg_e - seg_s)
                mid_t = (seg_s + seg_e) * 0.5
                if clip.style.subtitle_preset == "hormozi":
                    if word_dur >= 0.11:
                        active_sc: Optional[float] = 1.18 if (mid_t - w_start) < 0.06 else 1.10
                    else:
                        active_sc = 1.12
                else:
                    active_sc = None

                em_img = _get_emoji_img(phrase_emoji, _emoji_pop_scale(max(0.0, mid_t - phrase_start))) if phrase_emoji else None
                plate_path = cap_dir / f"cap_{frame_idx:04d}.png"
                _render_caption_plate(
                    dest_path=plate_path,
                    width=width,
                    plate_h=band_h,
                    phrase=phrase,
                    active_idx=w_idx,
                    preset=clip.style.subtitle_preset,
                    accent_hex=word_accent,
                    center_y=center_in_plate,
                    active_scale=active_sc,
                    translation_line=tr_line,
                    height=height,
                    emoji_img=em_img,
                    emoji_base_px=emoji_base_px if em_img is not None else 0,
                    custom_font_path=custom_font_path,
                )
                entries.append((plate_path, seg_dur))
                frame_idx += 1

            cursor = w_end

    if cursor < clip_duration:
        entries.append((blank_path, max(0.05, clip_duration - cursor)))

    if not entries:
        return None

    manifest_path = work_dir / "captions.ffconcat"
    lines = ["ffconcat version 1.0"]
    for path, dur in entries:
        lines.append(f"file '{path.as_posix()}'")
        lines.append(f"duration {dur:.4f}")
    lines.append(f"file '{entries[-1][0].as_posix()}'")
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path, band_top, band_h


def _compute_beat_cuts(
    transcript: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    min_interval: float = 5.0,
) -> list[float]:
    """Select natural sentence/segment boundaries inside the clip for punch-in camera cuts."""
    clip_dur = max(1.0, clip_end - clip_start)
    cuts: list[float] = [0.0]
    last_t = 0.0

    for seg in transcript:
        rel_start = seg.start - clip_start
        if rel_start <= 2.8 or rel_start >= clip_dur - 2.0:
            continue
        if rel_start - last_t >= min_interval:
            cuts.append(round(rel_start, 3))
            last_t = rel_start

    # Fallback evenly spaced rhythmic beats if transcript segments are sparse
    if len(cuts) == 1 and clip_dur > 8.0:
        t = 5.5
        while t < clip_dur - 2.2:
            cuts.append(round(t, 3))
            t += 5.5

    return cuts


def _compute_jump_cut_intervals(
    words: list[WordTimestamp],
    clip_dur: float,
    mode: str,
    fps: int = 30,
) -> list[tuple[float, float]]:
    """Detect long silent gaps between speech words and return frame-snapped keep intervals."""
    mode_norm = (mode or "off").strip().lower()
    if mode_norm not in ("natural", "tight") or not words or clip_dur <= 1.0:
        return []

    gap_threshold = 0.35 if mode_norm == "tight" else 0.55
    breath_total = 0.18
    breath_half = breath_total * 0.5  # 0.09s tail + 0.09s lead = 0.18s natural breath

    # Build monotonic speech blocks from sorted word timestamps
    spans: list[tuple[float, float]] = []
    for w in sorted(words, key=lambda item: item.start):
        s = max(0.0, min(clip_dur, float(w.start)))
        e = max(s + 0.04, min(clip_dur, float(w.end)))
        if spans and s <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], e))
        else:
            spans.append((s, e))

    if not spans:
        return []

    raw_keeps: list[tuple[float, float]] = []
    first_s = spans[0][0]
    cur_start = max(0.0, first_s - breath_total) if first_s > gap_threshold else 0.0
    cur_end = spans[0][1]

    for nxt_s, nxt_e in spans[1:]:
        gap = nxt_s - cur_end
        if gap > gap_threshold:
            seg_end = min(clip_dur, cur_end + breath_half)
            next_start = max(seg_end, nxt_s - breath_half)
            if next_start - seg_end > 0.12:
                raw_keeps.append((cur_start, seg_end))
                cur_start = next_start
        cur_end = max(cur_end, nxt_e)

    trailing_gap = clip_dur - cur_end
    final_end = min(clip_dur, cur_end + breath_total) if trailing_gap > gap_threshold else clip_dur
    raw_keeps.append((cur_start, final_end))

    # Snap keep intervals to exact frame boundaries so video & audio stay 100% locked
    snapped: list[tuple[float, float]] = []
    for s, e in raw_keeps:
        sf = max(0, int(round(s * fps)))
        ef = min(int(round(clip_dur * fps)), int(round(e * fps)))
        if ef <= sf + 3:  # at least ~0.10s per kept segment
            continue
        s_snap = sf / fps
        e_snap = ef / fps
        if snapped and s_snap <= snapped[-1][1] + (2.0 / fps):
            snapped[-1] = (snapped[-1][0], max(snapped[-1][1], e_snap))
        else:
            snapped.append((s_snap, e_snap))

    if not snapped:
        return []

    total_kept = sum(e - s for s, e in snapped)
    saved = clip_dur - total_kept
    # Skip jump-cut overhead cleanly when there are no meaningful silences to trim
    if saved < 0.15 or total_kept < 0.8:
        return []
    if len(snapped) == 1 and snapped[0][0] <= 0.05 and snapped[0][1] >= clip_dur - 0.05:
        return []
    return snapped


def _build_time_remapper(
    keep_intervals: list[tuple[float, float]],
) -> tuple[Callable[[float], float], float]:
    """Build monotonic remap_t(orig_t) -> compact_t mapping for jump-cut timelines."""
    offsets: list[tuple[float, float, float]] = []
    acc = 0.0
    for s, e in keep_intervals:
        offsets.append((s, e, acc))
        acc += max(0.0, e - s)
    compact_dur = acc

    def remap_t(orig_t: float) -> float:
        if not offsets:
            return orig_t
        if orig_t <= offsets[0][0]:
            return 0.0
        for s, e, base in offsets:
            if orig_t < s:
                return base
            if orig_t <= e:
                return base + (orig_t - s)
        return compact_dur

    return remap_t, compact_dur


def _extract_excluded_word_ranges(
    clip: ClipItem,
    clip_words: list[WordTimestamp],
    clip_dur: float,
) -> list[tuple[float, float]]:
    """Collect and merge clip-relative excluded ranges from `excluded_word_ranges` and optional `auto_remove_fillers`."""
    raw_ranges = getattr(clip, "excluded_word_ranges", None) or getattr(clip.style, "excluded_word_ranges", None) or []
    auto_fillers = bool(
        getattr(clip.style, "auto_remove_fillers", False)
        or getattr(clip, "auto_remove_fillers", False)
    )
    clip_start = float(getattr(clip, "start_time", 0.0) or 0.0)

    intervals: list[tuple[float, float]] = []
    for item in raw_ranges:
        s_raw: Any = None
        e_raw: Any = None
        if isinstance(item, dict):
            s_raw = item.get("start_offset", item.get("start"))
            e_raw = item.get("end_offset", item.get("end"))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            s_raw, e_raw = item[0], item[1]
        else:
            s_raw = getattr(item, "start_offset", getattr(item, "start", None))
            e_raw = getattr(item, "end_offset", getattr(item, "end", None))

        if s_raw is None or e_raw is None:
            continue
        try:
            s = float(s_raw)
            e = float(e_raw)
        except Exception:
            continue

        # Support project-absolute timestamps seamlessly when clearly outside [0..clip_dur]
        if clip_start > 0.0 and s >= clip_start - 0.1 and e > clip_dur + 0.15:
            s -= clip_start
            e -= clip_start

        s = max(0.0, min(clip_dur, s))
        e = max(0.0, min(clip_dur, e))
        if e > s + 0.03:
            intervals.append((s, e))

    if auto_fillers and clip_words:
        for w in clip_words:
            cleaned = re.sub(r"^[^a-zA-Z0-9]+|[^a-zA-Z0-9]+$", "", w.word.strip().lower())
            if cleaned in _FILLER_WORDS:
                s = max(0.0, min(clip_dur, float(w.start)))
                e = max(0.0, min(clip_dur, float(w.end)))
                if e > s + 0.03:
                    intervals.append((s, e))

    if not intervals:
        return []

    intervals.sort(key=lambda x: x[0])
    merged: list[tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        if s <= merged[-1][1] + 0.06:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _compute_unified_keep_intervals(
    clip: ClipItem,
    clip_words: list[WordTimestamp],
    clip_dur: float,
    jump_cut_mode: str,
    fps: int = 30,
) -> list[tuple[float, float]]:
    """Unify `excluded_word_ranges` + `auto_remove_fillers` + `jump_cut_silence` into frame-snapped keep ranges."""
    excluded = _extract_excluded_word_ranges(clip, clip_words, clip_dur)
    jc_keeps = _compute_jump_cut_intervals(clip_words, clip_dur, jump_cut_mode, fps=fps)

    if not excluded:
        return jc_keeps

    base_keeps = jc_keeps if jc_keeps else [(0.0, clip_dur)]

    # Subtract excluded intervals from base_keeps
    remaining: list[tuple[float, float]] = []
    for ks, ke in base_keeps:
        pieces = [(ks, ke)]
        for es, ee in excluded:
            next_pieces: list[tuple[float, float]] = []
            for ps, pe in pieces:
                if ee <= ps or es >= pe:
                    next_pieces.append((ps, pe))
                else:
                    if es > ps + 0.03:
                        next_pieces.append((ps, es))
                    if ee < pe - 0.03:
                        next_pieces.append((ee, pe))
            pieces = next_pieces
            if not pieces:
                break
        remaining.extend(pieces)

    # Snap keep intervals strictly to video frame boundaries so video & audio stay 0.000s locked
    total_frames = max(1, int(round(clip_dur * fps)))
    snapped: list[tuple[float, float]] = []
    for s, e in remaining:
        sf = max(0, min(total_frames, int(round(s * fps))))
        ef = max(0, min(total_frames, int(round(e * fps))))
        if ef <= sf + 2:
            continue
        s_snap = sf / fps
        e_snap = ef / fps
        if snapped and s_snap <= snapped[-1][1] + (1.5 / fps):
            snapped[-1] = (snapped[-1][0], max(snapped[-1][1], e_snap))
        else:
            snapped.append((s_snap, e_snap))

    if not snapped:
        return []
    total_kept = sum(e - s for s, e in snapped)
    if total_kept < 0.35 or (clip_dur - total_kept) < 0.06:
        return []
    if len(snapped) == 1 and snapped[0][0] <= (1.5 / fps) and snapped[0][1] >= clip_dur - (1.5 / fps):
        return []
    return snapped


def _remap_words(
    words: list[WordTimestamp],
    remap_t: Callable[[float], float],
    compact_dur: float,
    keep_intervals: Optional[list[tuple[float, float]]] = None,
) -> list[WordTimestamp]:
    remapped: list[WordTimestamp] = []
    for w in words:
        if keep_intervals:
            w_dur = max(0.04, float(w.end) - float(w.start))
            ov = sum(max(0.0, min(float(w.end), ke) - max(float(w.start), ks)) for ks, ke in keep_intervals)
            if ov < w_dur * 0.35:
                continue
        ns = max(0.0, min(compact_dur, remap_t(w.start)))
        ne = max(ns + 0.05, min(compact_dur, remap_t(w.end)))
        if ns < compact_dur - 0.02:
            remapped.append(
                _make_word_timestamp(
                    word=w.word,
                    start=round(ns, 4),
                    end=round(ne, 4),
                    speaker=getattr(w, "speaker", None),
                )
            )
    return remapped


def _remap_broll_cues(
    cues: list[BrollCue],
    remap_t: Callable[[float], float],
    compact_dur: float,
) -> list[BrollCue]:
    out: list[BrollCue] = []
    for cue in cues:
        ns = max(0.0, min(compact_dur, remap_t(cue.start_offset)))
        ne = max(0.0, min(compact_dur, remap_t(cue.end_offset)))
        if ne > ns + 0.3 and ns < compact_dur - 0.2:
            out.append(cue.model_copy(update={"start_offset": round(ns, 3), "end_offset": round(ne, 3)}))
    return out


def _remap_camera_shots(
    shots: list[CameraShot],
    remap_t: Callable[[float], float],
    compact_dur: float,
) -> list[CameraShot]:
    out: list[CameraShot] = []
    for sh in shots:
        ns = max(0.0, min(compact_dur, remap_t(sh.start_offset)))
        ne = max(0.0, min(compact_dur, remap_t(sh.end_offset)))
        if ne > ns + 0.05:
            out.append(sh.model_copy(update={"start_offset": round(ns, 3), "end_offset": round(ne, 3)}))
    if out:
        out[0] = out[0].model_copy(update={"start_offset": 0.0})
        out[-1] = out[-1].model_copy(update={"end_offset": round(compact_dur, 3)})
    return out


def _remap_track_points(
    track_points: list[TrackPoint],
    keep_intervals: list[tuple[float, float]],
    remap_t: Callable[[float], float],
    compact_dur: float,
) -> list[TrackPoint]:
    if not track_points:
        return []
    orig_times = [p.t for p in track_points]
    remapped: list[TrackPoint] = []
    for idx, (s, e) in enumerate(keep_intervals):
        c_start = remap_t(s)
        c_end = remap_t(e)
        start_pt = _sample_track_point(track_points, orig_times, s).model_copy(
            update={"t": round(c_start, 4), "cut": (idx > 0)}
        )
        remapped.append(start_pt)
        for p in track_points:
            if s + 0.005 < p.t < e - 0.005:
                remapped.append(p.model_copy(update={"t": round(remap_t(p.t), 4)}))
        end_t = c_end if idx == len(keep_intervals) - 1 else max(c_start + 0.002, c_end - 0.002)
        end_pt = _sample_track_point(track_points, orig_times, e).model_copy(
            update={"t": round(min(compact_dur, end_t), 4), "cut": False}
        )
        remapped.append(end_pt)
    return remapped


def _remap_beat_cuts(
    beat_cuts: list[float],
    remap_t: Callable[[float], float],
    compact_dur: float,
    min_interval: float = 4.5,
) -> list[float]:
    out: list[float] = [0.0]
    last_t = 0.0
    for bt in beat_cuts[1:]:
        nt = round(remap_t(bt), 3)
        if nt <= 2.4 or nt >= compact_dur - 1.8:
            continue
        if nt - last_t >= min_interval:
            out.append(nt)
            last_t = nt
    return out


def _extract_mode_windows(
    track_points: list[TrackPoint],
    camera_shots: list[CameraShot],
    clip_dur: float,
    modes: set[str],
) -> list[tuple[float, float]]:
    """Extract merged time intervals where framing mode is in `modes` (e.g. split-2, wide-2)."""
    raw: list[tuple[float, float]] = []
    if len(track_points) >= 2:
        for i, pt in enumerate(track_points):
            if pt.mode in modes:
                ws = max(0.0, float(pt.t))
                we = float(track_points[i + 1].t) if (i + 1) < len(track_points) else clip_dur
                we = min(clip_dur, we)
                if we > ws + 0.02:
                    raw.append((ws, we))
    elif camera_shots:
        for sh in camera_shots:
            if sh.mode in modes:
                ws = max(0.0, float(sh.start_offset))
                we = min(clip_dur, float(sh.end_offset))
                if we > ws + 0.02:
                    raw.append((ws, we))

    if not raw:
        return []
    raw.sort(key=lambda item: item[0])
    merged: list[tuple[float, float]] = [raw[0]]
    for ws, we in raw[1:]:
        if ws <= merged[-1][1] + 0.06:
            merged[-1] = (merged[-1][0], max(merged[-1][1], we))
        else:
            merged.append((ws, we))
    return merged


def _trackpoint_allowed_modes() -> set[str]:
    mode_field = TrackPoint.model_fields.get("mode")
    if mode_field is None:
        return {"single", "split-2", "wide-2"}
    args = get_args(mode_field.annotation)
    return {str(a) for a in args} if args else {"single", "split-2", "wide-2"}


def _sample_track_point(points: list[TrackPoint], times: list[float], t: float) -> TrackPoint:
    if len(points) == 1 or t <= times[0]:
        return points[0]
    if t >= times[-1]:
        return points[-1]
    idx = bisect.bisect_right(times, t) - 1
    idx = max(0, min(len(points) - 2, idx))
    p0 = points[idx]
    p1 = points[idx + 1]
    # Hard camera cut in source video -> snap cleanly without sliding across different camera angles
    if p1.cut or p0.mode != p1.mode:
        return p0
    span = max(1e-4, p1.t - p0.t)
    u = max(0.0, min(1.0, (t - p0.t) / span))
    pt_kwargs: dict[str, Any] = {
        "t": t,
        "x": p0.x + (p1.x - p0.x) * u,
        "y": p0.y + (p1.y - p0.y) * u,
        "mode": p0.mode,
        "s1x": p0.s1x + (p1.s1x - p0.s1x) * u,
        "s1y": p0.s1y + (p1.s1y - p0.s1y) * u,
        "s2x": p0.s2x + (p1.s2x - p0.s2x) * u,
        "s2y": p0.s2y + (p1.s2y - p0.s2y) * u,
        "cut": False,
    }
    if "zoom" in TrackPoint.model_fields:
        z0 = float(getattr(p0, "zoom", 1.0))
        z1 = float(getattr(p1, "zoom", 1.0))
        pt_kwargs["zoom"] = z0 + (z1 - z0) * u

    sp0 = getattr(p0, "speakers", None) or []
    sp1 = getattr(p1, "speakers", None) or []
    interp_speakers: list[dict[str, float]] = []
    if sp0 and len(sp0) == len(sp1):
        for a, b in zip(sp0, sp1):
            ax, ay = float(a.get("x", 0.5)), float(a.get("y", 0.42))
            bx, by = float(b.get("x", ax)), float(b.get("y", ay))
            interp_speakers.append({"x": ax + (bx - ax) * u, "y": ay + (by - ay) * u})
    elif sp0:
        interp_speakers = [dict(item) for item in sp0]

    active_sp = getattr(p0, "active_speaker", None)
    if "speakers" in TrackPoint.model_fields:
        pt_kwargs["speakers"] = interp_speakers
    if "active_speaker" in TrackPoint.model_fields:
        pt_kwargs["active_speaker"] = active_sp

    if str(p0.mode) in _trackpoint_allowed_modes():
        pt = TrackPoint(**pt_kwargs)
    else:
        pt = TrackPoint.model_construct(**pt_kwargs)
    if interp_speakers and "speakers" not in TrackPoint.model_fields:
        object.__setattr__(pt, "speakers", interp_speakers)
    if active_sp is not None and "active_speaker" not in TrackPoint.model_fields:
        object.__setattr__(pt, "active_speaker", active_sp)
    return pt


def _extract_speaker_slots(
    obj: Any,
    count: int,
    defaults: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Extract normalized `(x, y)` tuples for `split-3` / `grid-4` with clean fallback."""
    raw = getattr(obj, "speakers", None) or []
    coords: list[tuple[float, float]] = []
    for item in raw:
        if isinstance(item, dict):
            x = max(0.05, min(0.95, float(item.get("x", 0.5))))
            y = max(0.10, min(0.85, float(item.get("y", 0.42))))
            coords.append((x, y))
        elif hasattr(item, "x") and hasattr(item, "y"):
            x = max(0.05, min(0.95, float(getattr(item, "x", 0.5))))
            y = max(0.10, min(0.85, float(getattr(item, "y", 0.42))))
            coords.append((x, y))

    if not coords:
        # Derive initial slots from standard TrackPoint / CameraShot fields
        tx = float(getattr(obj, "x", getattr(obj, "target_x", 0.5)))
        ty = float(getattr(obj, "y", getattr(obj, "target_y", 0.42)))
        s1x = float(getattr(obj, "s1x", getattr(obj, "speaker_1_x", 0.25)))
        s1y = float(getattr(obj, "s1y", getattr(obj, "speaker_1_y", 0.42)))
        s2x = float(getattr(obj, "s2x", getattr(obj, "speaker_2_x", 0.75)))
        s2y = float(getattr(obj, "s2y", getattr(obj, "speaker_2_y", 0.42)))
        if count == 3:
            coords = [(tx, ty), (s1x, s1y), (s2x, s2y)]
        else:
            coords = [(s1x, s1y), (tx, ty), (s2x, s2y)]

    while len(coords) < count:
        coords.append(defaults[len(coords) % len(defaults)])
    return coords[:count]


def _subpixel_face_crop(
    frame: np.ndarray,
    cx_norm: float,
    cy_norm: float,
    out_w: int,
    out_h: int,
    zoom: float = 1.0,
    eye_ratio: float = 0.38,
) -> np.ndarray:
    """Sub-pixel smooth scale+crop via warpAffine (zero 1px integer stepping jitter!)."""
    src_h, src_w = frame.shape[:2]
    base_scale = max(out_w / max(1, src_w), out_h / max(1, src_h))
    scale = base_scale * max(1.0, zoom)
    scaled_w = src_w * scale
    scaled_h = src_h * scale

    left = max(0.0, min(scaled_w - out_w, cx_norm * scaled_w - out_w * 0.5))
    top = max(0.0, min(scaled_h - out_h, cy_norm * scaled_h - out_h * eye_ratio))

    mat = np.array([[scale, 0.0, -left], [0.0, scale, -top]], dtype=np.float32)
    return cv2.warpAffine(
        frame,
        mat,
        (out_w, out_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _render_wide_2_frame(frame: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    """Render clean full-width 2-face/table wide shot over dark blurred studio backdrop."""
    # Blurred cover backdrop (fast downsample -> blur -> upsample)
    bg_small = _subpixel_face_crop(frame, 0.5, 0.5, out_w // 8, out_h // 8, zoom=1.05, eye_ratio=0.5)
    bg_blur = cv2.GaussianBlur(bg_small, (15, 15), 0)
    bg = cv2.resize(bg_blur, (out_w, out_h), interpolation=cv2.INTER_LINEAR)
    bg = (bg.astype(np.float32) * 0.58).astype(np.uint8)

    src_h, src_w = frame.shape[:2]
    fit_scale = min(out_w / max(1, src_w), out_h / max(1, src_h))
    fg_w = max(2, int(round(src_w * fit_scale)))
    fg_h = max(2, int(round(src_h * fit_scale)))
    fg = cv2.resize(frame, (fg_w, fg_h), interpolation=cv2.INTER_AREA)

    x0 = (out_w - fg_w) // 2
    y0 = (out_h - fg_h) // 2
    bg[y0 : y0 + fg_h, x0 : x0 + fg_w] = fg
    return bg


def _render_smooth_tracked_base_video(
    source_video: Path,
    track_points: list[TrackPoint],
    clip_start: float,
    clip_dur: float,
    target_w: int,
    target_h: int,
    fps: int,
    dest_mp4: Path,
    keep_intervals: Optional[list[tuple[float, float]]] = None,
    src_w: Optional[int] = None,
    src_h: Optional[int] = None,
) -> Path:
    """Render a 30fps sub-pixel smooth face-tracked video stream via FFmpeg rawvideo decode -> encode pipe."""
    if src_w is None or src_h is None:
        src_w, src_h, _ = _probe_video_info(source_video)

    frame_bytes = src_w * src_h * 3
    times = [p.t for p in track_points]

    if keep_intervals:
        keep_frame_ranges = [
            (max(0, int(round(s * fps))), max(1, int(round(e * fps))))
            for s, e in keep_intervals
            if int(round(e * fps)) > int(round(s * fps))
        ]
    else:
        keep_frame_ranges = [(0, max(1, int(round(clip_dur * fps))))]

    if not keep_frame_ranges:
        keep_frame_ranges = [(0, max(1, int(round(clip_dur * fps))))]

    total_decode_frames = keep_frame_ranges[-1][1]

    divider_h = 4
    divider_w = 4
    half_h = (target_h - divider_h) // 2
    half_h -= half_h % 2
    bottom_h = target_h - half_h - divider_h
    half_w = (target_w - divider_w) // 2
    half_w -= half_w % 2
    right_w = target_w - half_w - divider_w
    divider_strip = np.full((divider_h, target_w, 3), (18, 15, 13), dtype=np.uint8)
    v_divider_top = np.full((half_h, divider_w, 3), (18, 15, 13), dtype=np.uint8)
    v_divider_bot = np.full((bottom_h, divider_w, 3), (18, 15, 13), dtype=np.uint8)

    def _run_pipe(use_hw: bool) -> None:
        decode_cmd = [
            _ffmpeg_bin(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{clip_start:.3f}",
            "-t",
            f"{clip_dur:.3f}",
            "-i",
            str(source_video),
            "-vf",
            f"fps={fps}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "pipe:1",
        ]
        encode_cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{target_w}x{target_h}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
            *_video_encoder_args(intermediate=True, use_hw=use_hw),
            "-pix_fmt",
            "yuv420p",
            str(dest_mp4),
        ]

        dec = subprocess.Popen(decode_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        enc = subprocess.Popen(encode_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

        last_frame: Optional[np.ndarray] = None
        smoothed_split_zoom: Optional[float] = None
        prev_mode: Optional[str] = None
        prev_pt_idx = 0
        seg_idx = 0
        emitted_i = 0
        just_jumped = False
        pipe_broken = False

        try:
            assert dec.stdout is not None
            assert enc.stdin is not None
            for src_f in range(total_decode_frames):
                raw = _read_exact(dec.stdout, frame_bytes)
                if raw is not None:
                    last_frame = np.frombuffer(raw, dtype=np.uint8).reshape((src_h, src_w, 3))
                if last_frame is None:
                    break

                while seg_idx < len(keep_frame_ranges) and src_f >= keep_frame_ranges[seg_idx][1]:
                    seg_idx += 1
                    just_jumped = True
                if seg_idx >= len(keep_frame_ranges):
                    break
                if src_f < keep_frame_ranges[seg_idx][0]:
                    just_jumped = True
                    continue

                t_rel = emitted_i / fps
                cur_pt_idx = max(0, min(len(track_points) - 1, bisect.bisect_right(times, t_rel) - 1))
                crossed_cut = any(
                    track_points[k].cut for k in range(prev_pt_idx + 1, cur_pt_idx + 1)
                ) if cur_pt_idx > prev_pt_idx else False
                prev_pt_idx = cur_pt_idx

                pt = _sample_track_point(track_points, times, t_rel)
                if pt.mode == "split-2":
                    sep = max(0.22, abs(pt.s2x - pt.s1x))
                    raw_split_zoom = max(1.45, min(2.20, 0.56 / sep))
                    if smoothed_split_zoom is None or prev_mode != "split-2" or crossed_cut or just_jumped:
                        smoothed_split_zoom = raw_split_zoom
                    elif abs(raw_split_zoom - smoothed_split_zoom) > 0.015:
                        smoothed_split_zoom = smoothed_split_zoom * 0.97 + raw_split_zoom * 0.03
                    top_img = _subpixel_face_crop(last_frame, pt.s1x, pt.s1y, target_w, half_h, zoom=smoothed_split_zoom, eye_ratio=0.42)
                    bot_img = _subpixel_face_crop(last_frame, pt.s2x, pt.s2y, target_w, bottom_h, zoom=smoothed_split_zoom, eye_ratio=0.42)
                    out_frame = np.vstack([top_img, divider_strip, bot_img])
                elif pt.mode == "split-3":
                    smoothed_split_zoom = None
                    sp3 = _extract_speaker_slots(pt, 3, [(0.50, 0.42), (0.25, 0.44), (0.75, 0.44)])
                    top_img = _subpixel_face_crop(last_frame, sp3[0][0], sp3[0][1], target_w, half_h, zoom=1.55, eye_ratio=0.40)
                    bl_img = _subpixel_face_crop(last_frame, sp3[1][0], sp3[1][1], half_w, bottom_h, zoom=1.42, eye_ratio=0.42)
                    br_img = _subpixel_face_crop(last_frame, sp3[2][0], sp3[2][1], right_w, bottom_h, zoom=1.42, eye_ratio=0.42)
                    bot_row = np.hstack([bl_img, v_divider_bot, br_img])
                    out_frame = np.vstack([top_img, divider_strip, bot_row])
                elif pt.mode == "grid-4":
                    smoothed_split_zoom = None
                    sp4 = _extract_speaker_slots(pt, 4, [(0.20, 0.40), (0.42, 0.40), (0.62, 0.40), (0.82, 0.40)])
                    tl_img = _subpixel_face_crop(last_frame, sp4[0][0], sp4[0][1], half_w, half_h, zoom=1.45, eye_ratio=0.42)
                    tr_img = _subpixel_face_crop(last_frame, sp4[1][0], sp4[1][1], right_w, half_h, zoom=1.45, eye_ratio=0.42)
                    bl_img = _subpixel_face_crop(last_frame, sp4[2][0], sp4[2][1], half_w, bottom_h, zoom=1.45, eye_ratio=0.42)
                    br_img = _subpixel_face_crop(last_frame, sp4[3][0], sp4[3][1], right_w, bottom_h, zoom=1.45, eye_ratio=0.42)
                    top_row = np.hstack([tl_img, v_divider_top, tr_img])
                    bot_row = np.hstack([bl_img, v_divider_bot, br_img])
                    out_frame = np.vstack([top_row, divider_strip, bot_row])
                elif pt.mode == "wide-2":
                    smoothed_split_zoom = None
                    out_frame = _render_wide_2_frame(last_frame, target_w, target_h)
                else:
                    smoothed_split_zoom = None
                    single_zoom = max(1.0, min(1.85, float(getattr(pt, "zoom", 1.0))))
                    out_frame = _subpixel_face_crop(last_frame, pt.x, pt.y, target_w, target_h, zoom=single_zoom, eye_ratio=0.38)

                try:
                    enc.stdin.write(out_frame.tobytes())
                except BrokenPipeError:
                    pipe_broken = True
                    break

                prev_mode = pt.mode
                just_jumped = False
                emitted_i += 1
        finally:
            if dec.stdout:
                dec.stdout.close()
            if dec.poll() is None:
                dec.terminate()
            dec_stderr = dec.stderr.read().decode("utf-8", errors="replace") if dec.stderr else ""
            dec.wait()

            if enc.stdin:
                try:
                    enc.stdin.close()
                except Exception:
                    pass
            enc_stderr = enc.stderr.read().decode("utf-8", errors="replace") if enc.stderr else ""
            enc_rc = enc.wait()

        if emitted_i == 0:
            raise RuntimeError(f"Smooth base video decode menghasilkan 0 frame: {dec_stderr[-400:]}")
        if pipe_broken or enc_rc != 0:
            raise RuntimeError(f"Smooth base video encode gagal (hw={use_hw}): {enc_stderr[-400:]}")

    attempts = [True, False] if _has_videotoolbox() else [False]
    last_err: Optional[Exception] = None
    for idx, use_hw in enumerate(attempts):
        try:
            _run_pipe(use_hw=use_hw)
            return dest_mp4
        except RuntimeError as exc:
            last_err = exc
            if idx + 1 < len(attempts):
                continue
            raise
    if last_err:
        raise last_err
    return dest_mp4


def _build_podcast_director_framing(
    shots: list[CameraShot],
    target_w: int,
    target_h: int,
    fps: int,
    clip_dur: float,
    in_tag: str = "0:v",
) -> list[str]:
    """Build FFmpeg filtergraph rendering tracked single-speaker, 2-section split-screen, and wide-2 shots."""
    valid_shots = [s for s in shots if s.end_offset > s.start_offset + 0.05]
    if not valid_shots:
        return [
            f"[{in_tag}]fps={fps},scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h},format=yuv420p[vframed]"
        ]

    parts: list[str] = []
    n = len(valid_shots)
    if n == 1:
        parts.append(f"[{in_tag}]fps={fps}[shot_in_0]")
    else:
        split_outs = "".join(f"[shot_in_{i}]" for i in range(n))
        parts.append(f"[{in_tag}]fps={fps},split={n}{split_outs}")

    concat_inputs: list[str] = []
    for i, sh in enumerate(valid_shots):
        st = max(0.0, sh.start_offset)
        et = clip_dur if i == n - 1 else min(clip_dur, sh.end_offset)
        if et <= st + 0.04:
            et = min(clip_dur, st + 0.1)
        trim_tag = f"sht_{i}"
        out_tag = f"sho_{i}"
        parts.append(f"[shot_in_{i}]trim=start={st:.3f}:end={et:.3f},setpts=PTS-STARTPTS[{trim_tag}]")

        if sh.mode == "split-2":
            divider_h = 4
            half_h = (target_h - divider_h) // 2
            half_h -= half_h % 2
            bottom_h = target_h - half_h - divider_h
            s1x = max(0.05, min(0.95, float(sh.speaker_1_x)))
            s1y = max(0.10, min(0.85, float(sh.speaker_1_y)))
            s2x = max(0.05, min(0.95, float(sh.speaker_2_x)))
            s2y = max(0.10, min(0.85, float(sh.speaker_2_y)))

            # Tight per-speaker zoom based on horizontal separation so Speaker 1 & Speaker 2 each get a clean solo portrait
            sep = max(0.22, abs(s2x - s1x))
            split_zoom = max(1.45, min(2.25, 0.56 / sep))
            sc_w = int(round(target_w * split_zoom))
            sc_w -= sc_w % 2
            sc_h = int(round(half_h * split_zoom))
            sc_h -= sc_h % 2

            parts.append(f"[{trim_tag}]split=2[sp_a_{i}][sp_b_{i}]")
            parts.append(
                f"[sp_a_{i}]scale={sc_w}:{sc_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{half_h}:'max(0,min(iw-{target_w},iw*{s1x:.3f}-{target_w}/2))':"
                f"'max(0,min(ih-{half_h},ih*{s1y:.3f}-{half_h}*0.42))',"
                f"pad={target_w}:{half_h + divider_h}:0:0:color=#0D0F12,setsar=1[sp_top_{i}]"
            )
            parts.append(
                f"[sp_b_{i}]scale={sc_w}:{sc_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{bottom_h}:'max(0,min(iw-{target_w},iw*{s2x:.3f}-{target_w}/2))':"
                f"'max(0,min(ih-{bottom_h},ih*{s2y:.3f}-{bottom_h}*0.42))',setsar=1[sp_bot_{i}]"
            )
            parts.append(f"[sp_top_{i}][sp_bot_{i}]vstack=inputs=2,setsar=1,format=yuv420p[{out_tag}]")

        elif sh.mode == "split-3":
            divider = 4
            half_h = (target_h - divider) // 2
            half_h -= half_h % 2
            bottom_h = target_h - half_h - divider
            half_w = (target_w - divider) // 2
            half_w -= half_w % 2
            right_w = target_w - half_w - divider
            sp3 = _extract_speaker_slots(sh, 3, [(0.50, 0.42), (0.25, 0.44), (0.75, 0.44)])
            top_sc_w = int(round(target_w * 1.55)) & ~1
            top_sc_h = int(round(half_h * 1.55)) & ~1
            bot_sc_w = int(round(half_w * 1.42)) & ~1
            bot_sc_h = int(round(bottom_h * 1.42)) & ~1

            parts.append(f"[{trim_tag}]split=3[s3a_{i}][s3b_{i}][s3c_{i}]")
            parts.append(
                f"[s3a_{i}]scale={top_sc_w}:{top_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{half_h}:'max(0,min(iw-{target_w},iw*{sp3[0][0]:.3f}-{target_w}/2))':"
                f"'max(0,min(ih-{half_h},ih*{sp3[0][1]:.3f}-{half_h}*0.40))',"
                f"pad={target_w}:{half_h + divider}:0:0:color=#0D0F12,setsar=1[s3_top_{i}]"
            )
            parts.append(
                f"[s3b_{i}]scale={bot_sc_w}:{bot_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={half_w}:{bottom_h}:'max(0,min(iw-{half_w},iw*{sp3[1][0]:.3f}-{half_w}/2))':"
                f"'max(0,min(ih-{bottom_h},ih*{sp3[1][1]:.3f}-{bottom_h}*0.42))',"
                f"pad={half_w + divider}:{bottom_h}:0:0:color=#0D0F12,setsar=1[s3_bl_{i}]"
            )
            parts.append(
                f"[s3c_{i}]scale={bot_sc_w}:{bot_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={right_w}:{bottom_h}:'max(0,min(iw-{right_w},iw*{sp3[2][0]:.3f}-{right_w}/2))':"
                f"'max(0,min(ih-{bottom_h},ih*{sp3[2][1]:.3f}-{bottom_h}*0.42))',setsar=1[s3_br_{i}]"
            )
            parts.append(f"[s3_bl_{i}][s3_br_{i}]hstack=inputs=2,setsar=1[s3_bot_{i}]")
            parts.append(f"[s3_top_{i}][s3_bot_{i}]vstack=inputs=2,setsar=1,format=yuv420p[{out_tag}]")

        elif sh.mode == "grid-4":
            divider = 4
            half_h = (target_h - divider) // 2
            half_h -= half_h % 2
            bottom_h = target_h - half_h - divider
            half_w = (target_w - divider) // 2
            half_w -= half_w % 2
            right_w = target_w - half_w - divider
            sp4 = _extract_speaker_slots(sh, 4, [(0.20, 0.40), (0.42, 0.40), (0.62, 0.40), (0.82, 0.40)])
            g_sc_w = int(round(half_w * 1.45)) & ~1
            g_sc_h = int(round(half_h * 1.45)) & ~1

            parts.append(f"[{trim_tag}]split=4[g4a_{i}][g4b_{i}][g4c_{i}][g4d_{i}]")
            parts.append(
                f"[g4a_{i}]scale={g_sc_w}:{g_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={half_w}:{half_h}:'max(0,min(iw-{half_w},iw*{sp4[0][0]:.3f}-{half_w}/2))':"
                f"'max(0,min(ih-{half_h},ih*{sp4[0][1]:.3f}-{half_h}*0.42))',"
                f"pad={half_w + divider}:{half_h}:0:0:color=#0D0F12,setsar=1[g4_tl_{i}]"
            )
            parts.append(
                f"[g4b_{i}]scale={g_sc_w}:{g_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={right_w}:{half_h}:'max(0,min(iw-{right_w},iw*{sp4[1][0]:.3f}-{right_w}/2))':"
                f"'max(0,min(ih-{half_h},ih*{sp4[1][1]:.3f}-{half_h}*0.42))',setsar=1[g4_tr_{i}]"
            )
            parts.append(
                f"[g4c_{i}]scale={g_sc_w}:{g_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={half_w}:{bottom_h}:'max(0,min(iw-{half_w},iw*{sp4[2][0]:.3f}-{half_w}/2))':"
                f"'max(0,min(ih-{bottom_h},ih*{sp4[2][1]:.3f}-{bottom_h}*0.42))',"
                f"pad={half_w + divider}:{bottom_h}:0:0:color=#0D0F12,setsar=1[g4_bl_{i}]"
            )
            parts.append(
                f"[g4d_{i}]scale={g_sc_w}:{g_sc_h}:force_original_aspect_ratio=increase,"
                f"crop={right_w}:{bottom_h}:'max(0,min(iw-{right_w},iw*{sp4[3][0]:.3f}-{right_w}/2))':"
                f"'max(0,min(ih-{bottom_h},ih*{sp4[3][1]:.3f}-{bottom_h}*0.42))',setsar=1[g4_br_{i}]"
            )
            parts.append(
                f"[g4_tl_{i}][g4_tr_{i}]hstack=inputs=2,pad={target_w}:{half_h + divider}:0:0:color=#0D0F12,setsar=1[g4_top_{i}]"
            )
            parts.append(f"[g4_bl_{i}][g4_br_{i}]hstack=inputs=2,setsar=1[g4_bot_{i}]")
            parts.append(f"[g4_top_{i}][g4_bot_{i}]vstack=inputs=2,setsar=1,format=yuv420p[{out_tag}]")

        elif sh.mode == "wide-2":
            parts.append(f"[{trim_tag}]split=2[wbg_{i}][wfg_{i}]")
            parts.append(
                f"[wbg_{i}]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{target_h},boxblur=26:2,eq=brightness=-0.14,setsar=1[wbg_b_{i}]"
            )
            parts.append(
                f"[wfg_{i}]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease,setsar=1[wfg_s_{i}]"
            )
            parts.append(f"[wbg_b_{i}][wfg_s_{i}]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[{out_tag}]")

        else:
            tx = max(0.05, min(0.95, float(sh.target_x)))
            ty = max(0.10, min(0.85, float(sh.target_y)))
            parts.append(
                f"[{trim_tag}]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                f"crop={target_w}:{target_h}:'max(0,min(iw-{target_w},iw*{tx:.3f}-{target_w}/2))':"
                f"'max(0,min(ih-{target_h},ih*{ty:.3f}-{target_h}*0.38))',setsar=1,format=yuv420p[{out_tag}]"
            )

        concat_inputs.append(f"[{out_tag}]")

    if n == 1:
        parts.append(f"{concat_inputs[0]}copy[vframed]")
    else:
        parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=0,format=yuv420p[vframed]")

    return parts


def _build_main_camera_motion_chain(
    in_tag: str,
    out_tag: str,
    target_w: int,
    target_h: int,
    clip_dur: float,
    camera_motion: str,
    transition_style: str,
    beat_cuts: list[float],
    ready_cues: list[BrollCue],
    non_single_windows: Optional[list[tuple[float, float]]] = None,
) -> list[str]:
    """Apply purposeful camera punch-ins, smooth push-ins, and velocity-matched B-roll seam motion.

    Automatically suppresses beat-cut zoom/pan during `split-2` and `wide-2` windows so speaker heads
    and the split-screen divider are never cropped or shifted.
    """
    has_seam_motion = bool(ready_cues) and transition_style in ("zoom-through", "whip-pan", "slide-up")
    if camera_motion == "static" and not has_seam_motion:
        return [f"[{in_tag}]copy[{out_tag}]"]

    ns_windows = [
        (max(0.0, ws), min(clip_dur, we))
        for ws, we in (non_single_windows or [])
        if we > ws + 0.02
    ]
    # Short-circuit when the entire clip is split-2 / wide-2
    if len(ns_windows) == 1 and ns_windows[0][0] <= 0.02 and ns_windows[0][1] >= clip_dur - 0.02:
        return [f"[{in_tag}]copy[{out_tag}]"]

    motion_zoom_terms: list[str] = []
    pan_x_terms: list[str] = []
    pan_y_terms: list[str] = []
    blur_windows: list[str] = []

    if camera_motion == "dynamic":
        # Opening arrival punch-in (expo-like fast push settle over first 0.42s)
        motion_zoom_terms.append("if(lt(t,0.42), 0.14*pow(1-t/0.42,3), 0)")

        # Rhythmic alternating Medium (1.00->1.06) and Close-Up Punch-In (1.13->1.19) on real beats
        for idx, start_t in enumerate(beat_cuts):
            end_t = beat_cuts[idx + 1] if (idx + 1) < len(beat_cuts) else clip_dur + 0.5
            seg_dur = max(0.5, end_t - start_t)
            is_closeup = (idx % 2) == 1
            base_z = 0.13 if is_closeup else 0.01
            drift_z = 0.05
            # Smooth continuous push within each beat so camera always moves with intent
            motion_zoom_terms.append(
                f"if(between(t,{start_t:.3f},{end_t:.3f}), {base_z:.3f}+{drift_z:.3f}*(t-{start_t:.3f})/{seg_dur:.3f}, 0)"
            )
            # Subtle directional drift on close-up beats
            pan_sign = 1.0 if (idx % 4) < 2 else -1.0
            pan_x_terms.append(
                f"if(between(t,{start_t:.3f},{end_t:.3f}), {pan_sign * 0.018:.4f}*((t-{start_t:.3f})/{seg_dur:.3f}-0.5), 0)"
            )

    elif camera_motion == "cinematic":
        # Continuous slow purposeful push-in + gentle horizontal drift
        motion_zoom_terms.append(f"0.02+0.12*(t/{clip_dur:.3f})")
        pan_x_terms.append(f"0.025*((t/{clip_dur:.3f})-0.5)")

    # Velocity-matched seam acceleration BEFORE B-roll enters & deceleration AFTER B-roll exits
    if has_seam_motion:
        for cue in ready_cues:
            s_in = max(0.0, cue.start_offset - 0.24)
            e_in = cue.start_offset
            s_out = cue.end_offset
            e_out = min(clip_dur, cue.end_offset + 0.30)

            if transition_style == "zoom-through":
                # Outgoing accelerates forward (growing scale: power3.in)
                if e_in > s_in + 0.04:
                    dur_in = e_in - s_in
                    motion_zoom_terms.append(
                        f"if(between(t,{s_in:.3f},{e_in:.3f}), 0.22*pow((t-{s_in:.3f})/{dur_in:.3f},3), 0)"
                    )
                    blur_windows.append(f"between(t,{max(0.0, e_in - 0.12):.3f},{e_in:.3f})")
                # Returning catches the forward Z-push sign (growing cleanly into focal plane)
                if e_out > s_out + 0.04:
                    dur_out = e_out - s_out
                    motion_zoom_terms.append(
                        f"if(between(t,{s_out:.3f},{e_out:.3f}), 0.09*(1-pow(1-(t-{s_out:.3f})/{dur_out:.3f},3)), 0)"
                    )
                    blur_windows.append(f"between(t,{s_out:.3f},{min(clip_dur, s_out + 0.10):.3f})")

            elif transition_style == "whip-pan":
                # Cut-the-curve leftward current: whip left -14% (power4.in) before cut, arrive from +14% (power4.out) after
                if e_in > s_in + 0.04:
                    dur_in = e_in - s_in
                    motion_zoom_terms.append(f"if(between(t,{s_in:.3f},{e_in:.3f}), 0.18, 0)")
                    pan_x_terms.append(
                        f"if(between(t,{s_in:.3f},{e_in:.3f}), 0.08*pow((t-{s_in:.3f})/{dur_in:.3f},4), 0)"
                    )
                    blur_windows.append(f"between(t,{max(0.0, e_in - 0.13):.3f},{e_in:.3f})")
                if e_out > s_out + 0.04:
                    dur_out = e_out - s_out
                    motion_zoom_terms.append(f"if(between(t,{s_out:.3f},{e_out:.3f}), 0.18*pow(1-(t-{s_out:.3f})/{dur_out:.3f},2), 0)")
                    pan_x_terms.append(
                        f"if(between(t,{s_out:.3f},{e_out:.3f}), -0.08*pow(1-(t-{s_out:.3f})/{dur_out:.3f},4), 0)"
                    )
                    blur_windows.append(f"between(t,{s_out:.3f},{min(clip_dur, s_out + 0.12):.3f})")

            elif transition_style == "slide-up":
                if e_in > s_in + 0.04:
                    dur_in = e_in - s_in
                    motion_zoom_terms.append(f"if(between(t,{s_in:.3f},{e_in:.3f}), 0.16, 0)")
                    pan_y_terms.append(
                        f"if(between(t,{s_in:.3f},{e_in:.3f}), 0.07*pow((t-{s_in:.3f})/{dur_in:.3f},4), 0)"
                    )
                    blur_windows.append(f"between(t,{max(0.0, e_in - 0.10):.3f},{e_in:.3f})")
                if e_out > s_out + 0.04:
                    dur_out = e_out - s_out
                    motion_zoom_terms.append(f"if(between(t,{s_out:.3f},{e_out:.3f}), 0.16*pow(1-(t-{s_out:.3f})/{dur_out:.3f},2), 0)")
                    pan_y_terms.append(
                        f"if(between(t,{s_out:.3f},{e_out:.3f}), -0.07*pow(1-(t-{s_out:.3f})/{dur_out:.3f},4), 0)"
                    )

    if not motion_zoom_terms and not pan_x_terms and not pan_y_terms:
        return [f"[{in_tag}]copy[{out_tag}]"]

    single_mask: Optional[str] = None
    if ns_windows:
        in_non_single = "+".join(f"between(t,{ws:.3f},{we:.3f})" for ws, we in ns_windows)
        single_mask = f"eq({in_non_single},0)"

    if single_mask:
        zoom_delta = f"({single_mask})*({'+'.join(motion_zoom_terms)})" if motion_zoom_terms else "0.0"
        zoom_expr = f"min(1.38, max(1.0, 1.0+{zoom_delta}))"
        pan_x_expr = f"({single_mask})*({'+'.join(pan_x_terms)})" if pan_x_terms else "0.0"
        pan_y_expr = f"({single_mask})*({'+'.join(pan_y_terms)})" if pan_y_terms else "0.0"
    else:
        zoom_delta = "+".join(motion_zoom_terms) if motion_zoom_terms else "0.0"
        zoom_expr = f"min(1.38, max(1.0, 1.0+{zoom_delta}))"
        pan_x_expr = "+".join(pan_x_terms) if pan_x_terms else "0.0"
        pan_y_expr = "+".join(pan_y_terms) if pan_y_terms else "0.0"

    # Frame-evaluated scale + clamped dynamic crop guarantees zero out-of-bounds jitter
    crop_x = f"max(0, min(iw-{target_w}, (iw-{target_w})/2 + ({pan_x_expr})*{target_w}))"
    crop_y = f"max(0, min(ih-{target_h}, (ih-{target_h})/2 + ({pan_y_expr})*{target_h}))"

    chain = (
        f"[{in_tag}]scale=w='trunc({target_w}*({zoom_expr})/2)*2':"
        f"h='trunc({target_h}*({zoom_expr})/2)*2':eval=frame:flags=bilinear,"
        f"crop={target_w}:{target_h}:'{crop_x}':'{crop_y}'"
    )

    if blur_windows:
        raw_enable = "+".join(blur_windows)
        enable_expr = f"({single_mask})*({raw_enable})" if single_mask else raw_enable
        if transition_style == "whip-pan":
            chain += f",avgblur=sizeX=18:sizeY=1:enable='{enable_expr}'"
        elif transition_style == "slide-up":
            chain += f",avgblur=sizeX=1:sizeY=16:enable='{enable_expr}'"
        else:
            chain += f",gblur=sigma=9:enable='{enable_expr}'"

    chain += f",format=yuv420p[{out_tag}]"
    return [chain]


def _prepare_broll_ken_burns_video(
    image_path: Path,
    dest_video: Path,
    cue: BrollCue,
    target_w: int,
    target_h: int,
    transition_style: str = "zoom-through",
    fps: int = 30,
) -> tuple[Path, int, int]:
    dur = max(1.0, cue.end_offset - cue.start_offset)
    frames = max(fps, int(round(dur * fps)))

    if cue.layout == "pip-top":
        out_w, out_h, overlay_x, overlay_y = _broll_layout_box(cue.layout, target_w, target_h)
    else:
        out_w, out_h = target_w, target_h
        overlay_x, overlay_y = 0, 0

    # Generous 1.42x high-res cover canvas so fast zoom-through & whip-pan never run out of margin
    src_w = int(out_w * 1.42)
    src_h = int(out_h * 1.42)
    src_w -= src_w % 2
    src_h -= src_h % 2

    img = Image.open(image_path).convert("RGB")
    img_ratio = img.width / max(1, img.height)
    canvas_ratio = src_w / max(1, src_h)
    if img_ratio > canvas_ratio:
        new_h = src_h
        new_w = int(round(new_h * img_ratio))
    else:
        new_w = src_w
        new_h = int(round(new_w / img_ratio))
    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = max(0, (new_w - src_w) // 2)
    top = max(0, (new_h - src_h) // 2)
    img = img.crop((left, top, left + src_w, top + src_h))

    prepared_img = dest_video.with_suffix(".prep.png")
    img.save(prepared_img, format="PNG")

    # Eased entry (first 10 frames ~0.33s) + purposeful drift + eased exit (last 7 frames ~0.23s)
    f_in = min(11, max(4, frames // 4))
    f_out = min(8, max(4, frames // 5))
    out_start = max(f_in, frames - f_out)

    # Base drift per cue.motion
    if cue.motion == "zoom-out":
        base_z = f"(1.20 - 0.14*(on/{frames}))"
        base_x = "iw/2-(iw/zoom/2)"
        base_y = "ih/2-(ih/zoom/2)"
    elif cue.motion == "pan-left":
        base_z = "1.18"
        base_x = f"(iw-iw/zoom)*(0.75 - 0.50*(on/{frames}))"
        base_y = "ih/2-(ih/zoom/2)"
    elif cue.motion == "pan-right":
        base_z = "1.18"
        base_x = f"(iw-iw/zoom)*(0.25 + 0.50*(on/{frames}))"
        base_y = "ih/2-(ih/zoom/2)"
    else:  # zoom-in
        base_z = f"(1.05 + 0.14*(on/{frames}))"
        base_x = "iw/2-(iw/zoom/2)"
        base_y = "ih/2-(ih/zoom/2)"

    # Velocity-matched seam choreography on entry & exit
    if transition_style == "zoom-through":
        # Same-sign Z push: enters growing fast (expo-like out), drifts, then accelerates forward (power3.in) into cut
        z_expr = (
            f"min(1.40, max(1.0, "
            f"if(lt(on,{f_in}), 1.00 + 0.08*(1-pow(1-on/{f_in},3)), "
            f"if(gt(on,{out_start}), ({base_z}) + 0.22*pow((on-{out_start})/{f_out},3), {base_z}))))"
        )
        x_expr = base_x
        y_expr = base_y
        blur_filter = (
            f",gblur=sigma=12:enable='lt(t,0.12)+gt(t,{max(0.2, dur - 0.14):.3f})'"
        )
        alpha_filter = f",fade=t=in:st=0:d=0.07:alpha=1,fade=t=out:st={max(0.15, dur - 0.08):.3f}:d=0.08:alpha=1"

    elif transition_style == "whip-pan":
        # Cut-the-curve leftward momentum: enters sliding from right (+16% -> 0 power4.out), whips out left (0 -> -16% power4.in)
        z_expr = f"max(1.20, {base_z})"
        x_expr = (
            f"max(0, min(iw-iw/zoom, ({base_x}) "
            f"+ if(lt(on,{f_in}), (iw-iw/zoom)*0.48*pow(1-on/{f_in},4), 0) "
            f"- if(gt(on,{out_start}), (iw-iw/zoom)*0.48*pow((on-{out_start})/{f_out},4), 0)))"
        )
        y_expr = base_y
        blur_filter = (
            f",avgblur=sizeX=22:sizeY=1:enable='lt(t,0.13)+gt(t,{max(0.2, dur - 0.14):.3f})'"
        )
        alpha_filter = f",fade=t=in:st=0:d=0.07:alpha=1,fade=t=out:st={max(0.15, dur - 0.08):.3f}:d=0.08:alpha=1"

    elif transition_style == "slide-up":
        z_expr = f"max(1.18, {base_z})"
        x_expr = base_x
        y_expr = (
            f"max(0, min(ih-ih/zoom, ({base_y}) "
            f"+ if(lt(on,{f_in}), (ih-ih/zoom)*0.46*pow(1-on/{f_in},4), 0) "
            f"- if(gt(on,{out_start}), (ih-ih/zoom)*0.46*pow((on-{out_start})/{f_out},4), 0)))"
        )
        blur_filter = (
            f",avgblur=sizeX=1:sizeY=18:enable='lt(t,0.12)+gt(t,{max(0.2, dur - 0.13):.3f})'"
        )
        alpha_filter = f",fade=t=in:st=0:d=0.08:alpha=1,fade=t=out:st={max(0.15, dur - 0.09):.3f}:d=0.09:alpha=1"

    else:  # fade / optical rack-focus
        z_expr = base_z
        x_expr = base_x
        y_expr = base_y
        blur_filter = f",gblur=sigma=6:enable='lt(t,0.14)+gt(t,{max(0.2, dur - 0.14):.3f})'"
        fade_out_start = max(0.25, dur - 0.25)
        alpha_filter = f",fade=t=in:st=0:d=0.22:alpha=1,fade=t=out:st={fade_out_start:.3f}:d=0.24:alpha=1"

    zp = f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={out_w}x{out_h}:fps={fps}"
    vf = f"{zp}{blur_filter},format=rgba{alpha_filter}"

    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-i",
        str(prepared_img),
        "-vf",
        vf,
        "-t",
        f"{dur:.3f}",
        "-c:v",
        "png",
        "-pix_fmt",
        "rgba",
        str(dest_video),
    ]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    return dest_video, overlay_x, overlay_y


def _resolve_broll_asset(project_dir: Path, cue: BrollCue) -> tuple[Optional[str], Optional[Path]]:
    """Resolve whether a B-roll cue is a stock video (.mp4/.mov) or still image."""
    vid_fn = getattr(cue, "video_filename", None)
    if vid_fn:
        vp = project_dir / str(vid_fn)
        if vp.is_file():
            return "video", vp
    if cue.image_filename:
        ip = project_dir / cue.image_filename
        if ip.is_file():
            if ip.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv"):
                return "video", ip
            return "image", ip
    return None, None


def _broll_layout_box(layout: str, target_w: int, target_h: int) -> tuple[int, int, int, int]:
    if layout == "pip-top":
        out_w = int(target_w * 0.84)
        out_h = min(int(out_w * 0.62), int(target_h * 0.46))
        out_w = min(out_w, int(round(out_h / 0.62)))
        out_w = max(64, out_w - (out_w % 2))
        out_h = max(64, out_h - (out_h % 2))
        overlay_x = max(0, (target_w - out_w) // 2)
        y_ratio = 0.09 if target_h <= 1350 else 0.14
        overlay_y = max(16, min(max(16, target_h - out_h - 16), int(target_h * y_ratio)))
        return out_w, out_h, overlay_x, overlay_y
    return target_w, target_h, 0, 0


def _build_stock_broll_filter(
    input_idx: int,
    tag_out: str,
    cue: BrollCue,
    start_s: float,
    end_s: float,
    target_w: int,
    target_h: int,
    transition_style: str,
    fps: int,
) -> tuple[str, int, int]:
    """Build inline FFmpeg filter chain for stock video B-roll (crop + velocity transition fade/blur)."""
    dur = max(0.4, end_s - start_s)
    out_w, out_h, ox, oy = _broll_layout_box(cue.layout, target_w, target_h)

    if transition_style == "whip-pan":
        blur_f = f",avgblur=sizeX=18:sizeY=1:enable='lt(t,0.12)+gt(t,{max(0.18, dur - 0.13):.3f})'"
        fade_in_d, fade_out_d = 0.08, 0.09
    elif transition_style == "slide-up":
        blur_f = f",avgblur=sizeX=1:sizeY=16:enable='lt(t,0.12)+gt(t,{max(0.18, dur - 0.13):.3f})'"
        fade_in_d, fade_out_d = 0.08, 0.09
    elif transition_style == "fade":
        blur_f = f",gblur=sigma=6:enable='lt(t,0.14)+gt(t,{max(0.20, dur - 0.14):.3f})'"
        fade_in_d, fade_out_d = 0.22, 0.24
    else:  # zoom-through
        blur_f = f",gblur=sigma=10:enable='lt(t,0.11)+gt(t,{max(0.18, dur - 0.13):.3f})'"
        fade_in_d, fade_out_d = 0.08, 0.09

    fade_out_st = max(0.12, dur - fade_out_d)
    chain = (
        f"[{input_idx}:v]fps={fps},scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
        f"crop={out_w}:{out_h},setsar=1{blur_f},format=rgba,"
        f"fade=t=in:st=0:d={fade_in_d:.3f}:alpha=1,"
        f"fade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f}:alpha=1,"
        f"setpts=PTS-STARTPTS+{start_s:.3f}/TB[{tag_out}]"
    )
    return chain, ox, oy


def _extract_stitch_segments(clip: ClipItem) -> list[tuple[float, float]]:
    """Extract valid (start_time, end_time) segments from `clip.stitch_segments`."""
    raw = getattr(clip, "stitch_segments", None) or []
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        return []
    out: list[tuple[float, float]] = []
    for item in raw:
        s_raw: Any = None
        e_raw: Any = None
        if isinstance(item, dict):
            s_raw = item.get("start_time", item.get("start"))
            e_raw = item.get("end_time", item.get("end"))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            s_raw, e_raw = item[0], item[1]
        else:
            s_raw = getattr(item, "start_time", getattr(item, "start", None))
            e_raw = getattr(item, "end_time", getattr(item, "end", None))
        if s_raw is None or e_raw is None:
            continue
        try:
            s = max(0.0, float(s_raw))
            e = float(e_raw)
        except Exception:
            continue
        if e > s + 0.20:
            out.append((s, e))
    return out if len(out) >= 2 else []


def _precompose_stitched_source(
    source_video: Path,
    segments: list[tuple[float, float]],
    dest_mp4: Path,
    has_audio: bool,
    fps: int = 30,
) -> tuple[Path, list[tuple[float, float, float, float]]]:
    """Concat multiple source segments into one frame-accurate MP4 with 30ms clickless audio micro-fades.

    Returns `(dest_mp4, seg_layout)` where each tuple in `seg_layout` is `(src_start, src_end, dst_start, dst_dur)`.
    """
    inputs: list[str] = []
    filter_parts: list[str] = []
    v_concat: list[str] = []
    a_concat: list[str] = []
    seg_layout: list[tuple[float, float, float, float]] = []

    n = len(segments)
    acc = 0.0
    for i, (s, e) in enumerate(segments):
        # Snap each segment duration to exact video frame boundaries so video & audio never drift
        n_frames = max(6, int(round((e - s) * fps)))
        dur_i = n_frames / fps
        inputs.extend(["-ss", f"{s:.4f}", "-t", f"{dur_i + 0.05:.4f}", "-i", str(source_video)])
        filter_parts.append(
            f"[{i}:v]fps={fps},trim=start=0:end={dur_i:.6f},setpts=PTS-STARTPTS,format=yuv420p[sv_{i}]"
        )
        v_concat.append(f"[sv_{i}]")

        if has_audio:
            # 15ms out + 15ms in = 30ms smooth cross-envelope across the splice with 0.000s A/V drift
            fade_d = min(0.015, dur_i * 0.25)
            fades: list[str] = []
            if i > 0:
                fades.append(f"afade=t=in:st=0:d={fade_d:.4f}")
            if i < n - 1:
                fades.append(f"afade=t=out:st={max(0.0, dur_i - fade_d):.4f}:d={fade_d:.4f}")
            fade_suffix = ("," + ",".join(fades)) if fades else ""
            filter_parts.append(
                f"[{i}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"atrim=start=0:end={dur_i:.6f},asetpts=PTS-STARTPTS{fade_suffix}[sa_{i}]"
            )
            a_concat.append(f"[sa_{i}]")

        seg_layout.append((s, s + dur_i, acc, dur_i))
        acc += dur_i

    filter_parts.append(f"{''.join(v_concat)}concat=n={n}:v=1:a=0[vstitch]")
    map_args = ["-map", "[vstitch]"]
    if has_audio:
        filter_parts.append(f"{''.join(a_concat)}concat=n={n}:v=0:a=1[astitch]")
        map_args.extend(["-map", "[astitch]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"])
    else:
        map_args.append("-an")

    filter_complex = ";".join(filter_parts)
    attempts = [True, False] if _has_videotoolbox() else [False]
    last_stderr = ""
    for use_hw in attempts:
        cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            filter_complex,
            *map_args,
            *_video_encoder_args(intermediate=True, use_hw=use_hw),
            "-pix_fmt",
            "yuv420p",
            str(dest_mp4),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and dest_mp4.is_file():
            return dest_mp4, seg_layout
        last_stderr = res.stderr
    raise RuntimeError(f"FFmpeg gagal menggabungkan stitch_segments: {last_stderr[-500:]}")


def _remap_transcript_for_stitch(
    transcript: list[TranscriptSegment],
    seg_layout: list[tuple[float, float, float, float]],
) -> list[TranscriptSegment]:
    stitched: list[TranscriptSegment] = []
    seg_id = 0
    for src_s, src_e, dst_s, dst_dur in seg_layout:
        for seg in transcript:
            if seg.end <= src_s or seg.start >= src_e:
                continue
            seg_speaker = getattr(seg, "speaker", None)
            new_words: list[WordTimestamp] = []
            if seg.words:
                for w in seg.words:
                    if w.end <= src_s or w.start >= src_e:
                        continue
                    ws = dst_s + max(0.0, float(w.start) - src_s)
                    we = dst_s + min(dst_dur, max(float(w.start) - src_s + 0.05, float(w.end) - src_s))
                    new_words.append(
                        _make_word_timestamp(
                            word=w.word,
                            start=round(ws, 4),
                            end=round(max(ws + 0.05, we), 4),
                            speaker=getattr(w, "speaker", None) or seg_speaker,
                        )
                    )
            ns = dst_s + max(0.0, float(seg.start) - src_s)
            ne = dst_s + min(dst_dur, max(0.05, float(seg.end) - src_s))
            if new_words or seg.text.strip():
                text = " ".join(w.word.strip() for w in new_words if w.word.strip()) if new_words else seg.text
                stitched.append(
                    TranscriptSegment(
                        id=seg_id,
                        start=round(ns, 4),
                        end=round(max(ns + 0.05, ne), 4),
                        text=text,
                        speaker=seg_speaker,
                        words=new_words,
                    )
                )
                seg_id += 1
    return stitched


def _remap_tracks_for_stitch(
    track_points: list[TrackPoint],
    camera_shots: list[CameraShot],
    orig_clip_start: float,
    seg_layout: list[tuple[float, float, float, float]],
) -> tuple[list[TrackPoint], list[CameraShot]]:
    total_dur = sum(item[3] for item in seg_layout)
    new_pts: list[TrackPoint] = []
    if track_points:
        orig_times = [p.t for p in track_points]
        for idx, (src_s, src_e, dst_s, dst_dur) in enumerate(seg_layout):
            rel_s = max(0.0, src_s - orig_clip_start)
            rel_e = max(rel_s + 0.05, src_e - orig_clip_start)
            sp = _sample_track_point(track_points, orig_times, rel_s).model_copy(
                update={"t": round(dst_s, 4), "cut": (idx > 0)}
            )
            new_pts.append(sp)
            for p in track_points:
                if rel_s + 0.01 < p.t < rel_e - 0.01:
                    new_pts.append(p.model_copy(update={"t": round(dst_s + (p.t - rel_s), 4)}))
            ep_t = dst_s + dst_dur if idx == len(seg_layout) - 1 else max(dst_s + 0.002, dst_s + dst_dur - 0.002)
            ep = _sample_track_point(track_points, orig_times, rel_e).model_copy(
                update={"t": round(min(total_dur, ep_t), 4), "cut": False}
            )
            new_pts.append(ep)

    new_shots: list[CameraShot] = []
    if camera_shots:
        for src_s, src_e, dst_s, dst_dur in seg_layout:
            rel_s = max(0.0, src_s - orig_clip_start)
            rel_e = max(rel_s + 0.05, src_e - orig_clip_start)
            for sh in camera_shots:
                ov_s = max(rel_s, float(sh.start_offset))
                ov_e = min(rel_e, float(sh.end_offset))
                if ov_e > ov_s + 0.05:
                    new_shots.append(
                        sh.model_copy(
                            update={
                                "start_offset": round(dst_s + (ov_s - rel_s), 3),
                                "end_offset": round(dst_s + (ov_e - rel_s), 3),
                            }
                        )
                    )
        if new_shots:
            new_shots[0] = new_shots[0].model_copy(update={"start_offset": 0.0})
            new_shots[-1] = new_shots[-1].model_copy(update={"end_offset": round(total_dur, 3)})
    return new_pts, new_shots


def _render_cold_open_badge_png(
    dest_path: Path,
    width: int,
    accent_hex: str = "#F5B73B",
    label: str = "COMING UP",
    custom_font_path: Optional[Path] = None,
) -> tuple[Path, int, int]:
    """Render a compact broadcast 'COMING UP' teaser pill badge PNG."""
    accent_rgba = _hex_to_rgba(accent_hex, 255)
    font_size = max(22, int(width * 0.026))
    font = _load_font(font_size, heavy=True, custom_font_path=custom_font_path)
    text = (label or "COMING UP").strip().upper()

    dummy = Image.new("RGBA", (width, 120), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dummy)
    tb = dd.textbbox((0, 0), text, font=font)
    tw = tb[2] - tb[0]
    th = tb[3] - tb[1]

    dot_r = max(6, font_size // 4)
    dot_gap = max(12, font_size // 2)
    pad_x = max(22, int(font_size * 0.85))
    pad_y = max(12, int(font_size * 0.48))

    pill_w = pad_x * 2 + dot_r * 2 + dot_gap + tw
    pill_h = pad_y * 2 + th + 4
    canvas_w = pill_w + 16
    canvas_h = pill_h + 16
    canvas_w += canvas_w % 2
    canvas_h += canvas_h % 2

    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    px1 = (canvas_w - pill_w) // 2
    py1 = (canvas_h - pill_h) // 2 - 2
    px2 = px1 + pill_w
    py2 = py1 + pill_h
    radius = pill_h // 2

    # Soft shadow + broadcast pill
    d.rounded_rectangle([px1, py1 + 4, px2, py2 + 4], radius=radius, fill=(0, 0, 0, 140))
    d.rounded_rectangle(
        [px1, py1, px2, py2],
        radius=radius,
        fill=(14, 17, 22, 232),
        outline=(accent_rgba[0], accent_rgba[1], accent_rgba[2], 210),
        width=2,
    )

    # Live tally dot
    dot_cx = px1 + pad_x + dot_r
    dot_cy = (py1 + py2) // 2
    d.ellipse(
        [dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r],
        fill=(232, 82, 51, 255),
    )

    tx = dot_cx + dot_r + dot_gap
    ty = py1 + (pill_h - th) // 2 - tb[1]
    d.text((tx, ty), text, font=font, fill=(250, 248, 244, 255))

    img.save(dest_path, format="PNG")
    return dest_path, canvas_w, canvas_h


def _prepend_cold_open_teaser(
    main_mp4: Path,
    output_path: Path,
    work_dir: Path,
    clip_dur: float,
    target_w: int,
    target_h: int,
    fps: int,
    has_audio: bool,
    teaser_start: float,
    teaser_dur: float,
    accent_hex: str,
    sfx_enabled: bool = True,
    sfx_volume_db: float = -14.0,
    progress_bar_enabled: bool = False,
    progress_bar_position: str = "bottom",
    progress_bar_color: str = "#E86A33",
    custom_font_path: Optional[Path] = None,
) -> Path:
    """Slice a teaser highlight from `main_mp4`, overlay 'COMING UP' badge + 0.18s flash/whoosh transition, and prepend."""
    badge_png, badge_w, _badge_h = _render_cold_open_badge_png(
        work_dir / "cold_open_badge.png",
        width=target_w,
        accent_hex=accent_hex,
        label="COMING UP",
        custom_font_path=custom_font_path,
    )
    badge_x = max(0, (target_w - badge_w) // 2)
    badge_y = max(18, int(target_h * 0.075))

    # 0.18s flash seam: 0.09s white fade-out on teaser end + 0.09s white fade-in on main start
    half_flash = 0.09
    t_fade_out = max(0.10, teaser_dur - half_flash)
    total_out_dur = teaser_dur + clip_dur

    inputs: list[str] = [
        "-ss",
        f"{teaser_start:.4f}",
        "-t",
        f"{teaser_dur:.4f}",
        "-i",
        str(main_mp4),
        "-i",
        str(main_mp4),
        "-loop",
        "1",
        "-t",
        f"{teaser_dur:.4f}",
        "-i",
        str(badge_png),
    ]
    next_idx = 3
    filter_parts: list[str] = [
        f"[0:v]fps={fps},trim=start=0:end={teaser_dur:.6f},setpts=PTS-STARTPTS,format=yuv420p[tv_raw]",
        f"[2:v]fps={fps},format=rgba,fade=t=in:st=0:d=0.14:alpha=1,fade=t=out:st={max(0.1, teaser_dur - 0.14):.3f}:d=0.14:alpha=1[tbadge]",
        f"[tv_raw][tbadge]overlay=x={badge_x}:y={badge_y}:shortest=1,"
        f"fade=t=out:st={t_fade_out:.4f}:d={half_flash:.4f}:color=white,format=yuv420p[tv_out]",
        f"[1:v]fps={fps},setpts=PTS-STARTPTS,fade=t=in:st=0:d={half_flash:.4f}:color=white,format=yuv420p[mv_out]",
        "[tv_out][mv_out]concat=n=2:v=1:a=0,format=yuv420p[v_cold_cat]",
    ]

    final_v_tag = "v_cold_cat"
    if progress_bar_enabled:
        bar_mov, bar_y, _bar_h = _render_progress_bar_overlay_mov(
            dest_mov=work_dir / "cold_open_progress_bar.mov",
            width=target_w,
            height=target_h,
            total_dur=total_out_dur,
            fps=fps,
            position=progress_bar_position,
            bar_color=progress_bar_color,
        )
        inputs.extend(["-i", str(bar_mov)])
        bar_idx = next_idx
        next_idx += 1
        filter_parts.append(f"[{bar_idx}:v]fps={fps},format=rgba[v_cold_bar]")
        filter_parts.append(
            f"[{final_v_tag}][v_cold_bar]overlay=x=0:y={bar_y}:shortest=1,format=yuv420p[v_cold_final]"
        )
        final_v_tag = "v_cold_final"

    whoosh_wav = ASSETS_SFX_DIR / "whoosh_whip.wav"
    use_whoosh = bool(sfx_enabled and whoosh_wav.is_file())

    audio_args: list[str]
    if has_audio:
        fade_a = min(0.025, teaser_dur * 0.2)
        filter_parts.append(
            f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"atrim=start=0:end={teaser_dur:.6f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:st=0:d=0.02,afade=t=out:st={max(0.0, teaser_dur - fade_a):.4f}:d={fade_a:.4f}[ta_out]"
        )
        filter_parts.append(
            f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
            f"asetpts=PTS-STARTPTS,afade=t=in:st=0:d={fade_a:.4f}[ma_out]"
        )
        filter_parts.append("[ta_out][ma_out]concat=n=2:v=0:a=1[a_cold_base]")
        if use_whoosh:
            sfx_idx = next_idx
            next_idx += 1
            inputs.extend(["-i", str(whoosh_wav)])
            delay_ms = max(0, int(round((teaser_dur - half_flash) * 1000.0)))
            vol_db = max(-36.0, min(0.0, float(sfx_volume_db)))
            filter_parts.append(
                f"[{sfx_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"volume={vol_db:.1f}dB,adelay={delay_ms}|{delay_ms}[a_whoosh]"
            )
            filter_parts.append(
                f"[a_cold_base][a_whoosh]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                f"apad,atrim=start=0:end={total_out_dur:.6f},asetpts=PTS-STARTPTS,"
                f"alimiter=limit=-1.0dB,aresample=48000[a_cold_final]"
            )
        else:
            filter_parts.append(
                f"[a_cold_base]apad,atrim=start=0:end={total_out_dur:.6f},asetpts=PTS-STARTPTS,"
                f"aresample=48000[a_cold_final]"
            )
        audio_args = ["-map", "[a_cold_final]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:
        audio_args = ["-an"]

    filter_complex = ";".join(filter_parts)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    attempts = [True, False] if _has_videotoolbox() else [False]
    last_stderr = ""
    for use_hw in attempts:
        cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            f"[{final_v_tag}]",
            *audio_args,
            *_video_encoder_args(intermediate=False, use_hw=use_hw),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-t",
            f"{total_out_dur:.3f}",
            str(output_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and output_path.is_file():
            return output_path
        last_stderr = res.stderr
    raise RuntimeError(f"FFmpeg gagal menyambung cold-open teaser: {last_stderr[-500:]}")


def _probe_segment_av_info(media_path: Path) -> tuple[bool, float]:
    """Probe whether a media segment has an audio stream and its duration via ffprobe."""
    audio_cmd = [
        _ffprobe_bin(),
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=codec_type",
        "-of",
        "csv=p=0",
        str(media_path),
    ]
    res_a = subprocess.run(audio_cmd, capture_output=True, text=True, timeout=15)
    has_audio = res_a.returncode == 0 and "audio" in (res_a.stdout or "").lower()

    dur_cmd = [
        _ffprobe_bin(),
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(media_path),
    ]
    res_d = subprocess.run(dur_cmd, capture_output=True, text=True, timeout=15)
    dur = 0.0
    if res_d.returncode == 0 and res_d.stdout:
        try:
            info = json.loads(res_d.stdout)
            for s in info.get("streams") or []:
                if s.get("codec_type") == "video":
                    raw_sd = s.get("duration")
                    if raw_sd is not None and str(raw_sd).strip() not in ("", "N/A"):
                        dur = max(0.0, float(raw_sd))
                        break
            if dur <= 0.0:
                raw_fd = (info.get("format") or {}).get("duration")
                if raw_fd is not None and str(raw_fd).strip() not in ("", "N/A"):
                    dur = max(0.0, float(raw_fd))
        except Exception:
            dur = 0.0
    if dur <= 0.0:
        dur = _probe_media_duration(media_path)
    return has_audio, dur


def _concat_intro_outro_bumpers(
    main_mp4: Path,
    out_mp4: Path,
    intro_path: Optional[Path],
    outro_path: Optional[Path],
    width: int,
    height: int,
    fps: int = 30,
) -> Path:
    """Concatenate optional intro and/or outro video bumpers around `main_mp4` with full A/V normalization."""
    main_mp4 = Path(main_mp4)
    out_mp4 = Path(out_mp4)
    if intro_path is None and outro_path is None:
        if main_mp4.resolve() != out_mp4.resolve():
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(main_mp4, out_mp4)
        return out_mp4

    segments: list[Path] = []
    if intro_path is not None:
        segments.append(Path(intro_path))
    segments.append(main_mp4)
    if outro_path is not None:
        segments.append(Path(outro_path))

    inputs: list[str] = []
    filter_parts: list[str] = []
    concat_inputs: list[str] = []

    for i, seg in enumerate(segments):
        inputs.extend(["-i", str(seg)])
        seg_has_audio, seg_dur = _probe_segment_av_info(seg)
        filter_parts.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},setsar=1,fps={fps},format=yuv420p,setpts=PTS-STARTPTS[v{i}]"
        )
        if seg_has_audio:
            if seg_dur > 0.0:
                filter_parts.append(
                    f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"apad,atrim=duration={seg_dur:.6f},asetpts=PTS-STARTPTS[a{i}]"
                )
            else:
                filter_parts.append(
                    f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                    f"asetpts=PTS-STARTPTS[a{i}]"
                )
        else:
            safe_dur = max(0.05, seg_dur)
            filter_parts.append(
                f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"atrim=duration={safe_dur:.6f},asetpts=PTS-STARTPTS[a{i}]"
            )
        concat_inputs.append(f"[v{i}][a{i}]")

    n_segs = len(segments)
    filter_parts.append(f"{''.join(concat_inputs)}concat=n={n_segs}:v=1:a=1[vout][aout]")
    filter_complex = ";".join(filter_parts)

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    in_place = main_mp4.resolve() == out_mp4.resolve()
    render_target = out_mp4.with_name(f".{out_mp4.stem}_bumper_tmp{out_mp4.suffix}") if in_place else out_mp4

    attempts = [True, False] if _detect_h264_encoder() == "h264_videotoolbox" else [False]
    last_stderr = ""
    try:
        for use_hw in attempts:
            cmd = [
                _ffmpeg_bin(),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                *inputs,
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                *_video_encoder_args(intermediate=False, use_hw=use_hw),
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-movflags",
                "+faststart",
                str(render_target),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0 and render_target.is_file():
                if in_place:
                    os.replace(render_target, out_mp4)
                return out_mp4
            last_stderr = res.stderr
        raise RuntimeError(f"FFmpeg gagal menyambung intro/outro bumper: {last_stderr[-500:]}")
    finally:
        if in_place and render_target.exists():
            render_target.unlink(missing_ok=True)


def render_clip_mp4(
    source_video: Path,
    project_dir: Path,
    clip: ClipItem,
    transcript: list[TranscriptSegment],
    output_path: Path,
    progress_cb: Optional[Callable[[int], None]] = None,
) -> Path:
    target_w, target_h = _target_dimensions(clip.style.aspect_ratio)
    fps = 30

    if progress_cb:
        progress_cb(10)

    src_w, src_h, has_audio = _probe_video_info(source_video)
    work_dir = Path(tempfile.mkdtemp(prefix=f"clipper_render_{clip.id}_"))
    try:
        # Step 0: Optional Multi-Segment Clip Stitcher (Poin 5)
        effective_source = source_video
        effective_clip = clip
        effective_transcript = transcript
        stitch_segs = _extract_stitch_segments(clip)
        if len(stitch_segs) >= 2:
            stitched_mp4 = work_dir / "stitched_source.mp4"
            stitched_mp4, seg_layout = _precompose_stitched_source(
                source_video=source_video,
                segments=stitch_segs,
                dest_mp4=stitched_mp4,
                has_audio=has_audio,
                fps=fps,
            )
            total_stitched_dur = sum(item[3] for item in seg_layout)
            effective_transcript = _remap_transcript_for_stitch(transcript, seg_layout)
            remapped_pts, remapped_shots = _remap_tracks_for_stitch(
                list(getattr(clip, "track_points", None) or []),
                list(clip.camera_shots or []),
                float(clip.start_time),
                seg_layout,
            )
            effective_clip = clip.model_copy(
                update={
                    "start_time": 0.0,
                    "end_time": round(total_stitched_dur, 4),
                    "track_points": remapped_pts,
                    "camera_shots": remapped_shots,
                }
            )
            effective_source = stitched_mp4
            src_w, src_h, has_audio = _probe_video_info(effective_source)

        orig_clip_dur = max(1.0, effective_clip.end_time - effective_clip.start_time)

        # Collect clip words upfront so Text-Cut, Filler Removal, Jump-Cut Silence & Captions share exact timing
        clip_words = _collect_clip_words(effective_transcript, effective_clip.start_time, effective_clip.end_time)
        jump_cut_mode = str(getattr(effective_clip.style, "jump_cut_silence", "off") or "off").strip().lower()
        keep_intervals = _compute_unified_keep_intervals(
            clip=effective_clip,
            clip_words=clip_words,
            clip_dur=orig_clip_dur,
            jump_cut_mode=jump_cut_mode,
            fps=fps,
        )

        # Normalize optional translated captions (Poin 7)
        translate_lang = str(getattr(effective_clip.style, "subtitle_translate_lang", "off") or "off").strip().lower()
        raw_translations = (
            _normalize_translated_captions(
                getattr(effective_clip, "translated_captions", None),
                lang=translate_lang,
                clip_start=effective_clip.start_time,
                clip_dur=orig_clip_dur,
            )
            if translate_lang != "off"
            else []
        )

        # Collect active ready B-roll cues (both stock .mp4 video & AI image) so camera seams match timing!
        ready_cues = [
            c
            for c in effective_clip.broll_cues
            if c.status == "ready"
            and _resolve_broll_asset(project_dir, c)[1] is not None
            and c.end_offset > c.start_offset + 0.3
            and c.start_offset < orig_clip_dur - 0.2
        ]
        raw_track_points = list(getattr(effective_clip, "track_points", None) or [])
        raw_camera_shots = list(effective_clip.camera_shots or [])
        beat_cuts = _compute_beat_cuts(effective_transcript, effective_clip.start_time, effective_clip.end_time)

        # Apply unified Text-Cut + Filler Removal + Jump-Cut Silence time remapping across all timelines
        if keep_intervals:
            remap_t, clip_dur = _build_time_remapper(keep_intervals)
            active_words = _remap_words(clip_words, remap_t, clip_dur, keep_intervals=keep_intervals)
            ready_cues = _remap_broll_cues(ready_cues, remap_t, clip_dur)
            track_points = _remap_track_points(raw_track_points, keep_intervals, remap_t, clip_dur)
            camera_shots = _remap_camera_shots(raw_camera_shots, remap_t, clip_dur)
            beat_cuts = _remap_beat_cuts(beat_cuts, remap_t, clip_dur)
            active_translations = _remap_translated_captions(raw_translations, keep_intervals, remap_t, clip_dur)
        else:
            clip_dur = orig_clip_dur
            active_words = clip_words
            track_points = raw_track_points
            camera_shots = raw_camera_shots
            active_translations = raw_translations

        inputs: list[str] = [
            "-ss",
            f"{effective_clip.start_time:.3f}",
            "-t",
            f"{orig_clip_dur:.3f}",
            "-i",
            str(effective_source),
        ]
        filter_parts: list[str] = []

        # Step 1: Base video framing (30fps Sub-Pixel Smooth Tracked Base vs Podcast Director FFmpeg vs manual)
        offset_norm = max(-1.0, min(1.0, float(effective_clip.style.crop_offset_x)))
        podcast_framing = getattr(effective_clip.style, "podcast_framing", "auto-director") or "auto-director"
        supports_smart_framing = effective_clip.style.aspect_ratio in ("9:16", "4:5", "1:1")
        use_smooth_cv_base = (
            podcast_framing != "manual"
            and len(track_points) >= 2
            and supports_smart_framing
        )
        use_director_shots = (
            not use_smooth_cv_base
            and podcast_framing != "manual"
            and bool(camera_shots)
            and supports_smart_framing
        )

        audio_src_idx = 0
        next_input_idx = 1

        if use_smooth_cv_base:
            base_tracked_mp4 = work_dir / "base_tracked.mp4"
            _render_smooth_tracked_base_video(
                source_video=effective_source,
                track_points=track_points,
                clip_start=effective_clip.start_time,
                clip_dur=orig_clip_dur,
                target_w=target_w,
                target_h=target_h,
                fps=fps,
                dest_mp4=base_tracked_mp4,
                keep_intervals=keep_intervals or None,
                src_w=src_w,
                src_h=src_h,
            )
            # Input 0 = smooth tracked video (already jump-cut if active); Input 1 = original source audio
            inputs = [
                "-i",
                str(base_tracked_mp4),
                "-ss",
                f"{effective_clip.start_time:.3f}",
                "-t",
                f"{orig_clip_dur:.3f}",
                "-i",
                str(effective_source),
            ]
            filter_parts.append(f"[0:v]fps={fps},format=yuv420p[vframed]")
            audio_src_idx = 1
            next_input_idx = 2
        else:
            video_in_tag = "0:v"
            if keep_intervals:
                if len(keep_intervals) == 1:
                    s, e = keep_intervals[0]
                    filter_parts.append(f"[0:v]fps={fps},trim=start={s:.4f}:end={e:.4f},setpts=PTS-STARTPTS[vsrc]")
                else:
                    k = len(keep_intervals)
                    vsplits = "".join(f"[vj_in_{i}]" for i in range(k))
                    filter_parts.append(f"[0:v]fps={fps},split={k}{vsplits}")
                    vconcat_inputs: list[str] = []
                    for i, (s, e) in enumerate(keep_intervals):
                        filter_parts.append(f"[vj_in_{i}]trim=start={s:.4f}:end={e:.4f},setpts=PTS-STARTPTS[vj_out_{i}]")
                        vconcat_inputs.append(f"[vj_out_{i}]")
                    filter_parts.append(f"{''.join(vconcat_inputs)}concat=n={k}:v=1:a=0[vsrc]")
                video_in_tag = "vsrc"

            if use_director_shots:
                filter_parts.extend(
                    _build_podcast_director_framing(
                        shots=camera_shots,
                        target_w=target_w,
                        target_h=target_h,
                        fps=fps,
                        clip_dur=clip_dur,
                        in_tag=video_in_tag,
                    )
                )
            elif effective_clip.style.framing_mode == "blur-fit":
                filter_parts.append(f"[{video_in_tag}]fps={fps},split=2[bf_bg_in][bf_fg_in]")
                filter_parts.append(
                    f"[bf_bg_in]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                    f"crop={target_w}:{target_h},boxblur=24:2[bg]"
                )
                filter_parts.append(
                    f"[bf_fg_in]scale={target_w}:{target_h}:force_original_aspect_ratio=decrease[fg]"
                )
                filter_parts.append("[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vframed]")
            else:
                crop_x_expr = f"(in_w-{target_w})/2 + ((in_w-{target_w})/2)*({offset_norm:.3f})"
                filter_parts.append(
                    f"[{video_in_tag}]fps={fps},scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
                    f"crop={target_w}:{target_h}:'{crop_x_expr}':(in_h-{target_h})/2,format=yuv420p[vframed]"
                )

        # Compute multi-pane / wide windows for camera motion suppression & dynamic caption safe-zone
        if podcast_framing != "manual" and supports_smart_framing:
            non_single_windows = _extract_mode_windows(
                track_points=track_points if use_smooth_cv_base else [],
                camera_shots=camera_shots,
                clip_dur=clip_dur,
                modes={"split-2", "wide-2", "split-3", "grid-4"},
            )
            split2_windows = _extract_mode_windows(
                track_points=track_points if use_smooth_cv_base else [],
                camera_shots=camera_shots,
                clip_dur=clip_dur,
                modes={"split-2", "split-3", "grid-4"},
            )
        else:
            non_single_windows = []
            split2_windows = []

        # Step 1b: Dynamic main camera motion (suppressed during split-2 / wide-2 windows)
        camera_motion = getattr(effective_clip.style, "camera_motion", "dynamic") or "dynamic"
        transition_style = getattr(effective_clip.style, "transition_style", "zoom-through") or "zoom-through"

        filter_parts.extend(
            _build_main_camera_motion_chain(
                in_tag="vframed",
                out_tag="vbase",
                target_w=target_w,
                target_h=target_h,
                clip_dur=clip_dur,
                camera_motion=camera_motion,
                transition_style=transition_style,
                beat_cuts=beat_cuts,
                ready_cues=ready_cues,
                non_single_windows=non_single_windows,
            )
        )

        current_v = "vbase"

        if progress_cb:
            progress_cb(25)

        # Step 2: AI Image & Stock Video (.mp4) B-roll velocity-matched overlays
        for idx, cue in enumerate(ready_cues):
            asset_kind, asset_path = _resolve_broll_asset(project_dir, cue)
            if asset_path is None:
                continue
            tag_b = f"br{idx}"
            tag_out = f"vbr{idx}"
            start_s = max(0.0, cue.start_offset)
            end_s = min(clip_dur, cue.end_offset)
            cue_dur = max(0.4, end_s - start_s)

            if asset_kind == "video":
                inputs.extend(["-stream_loop", "-1", "-t", f"{cue_dur:.3f}", "-i", str(asset_path)])
                stock_chain, ox, oy = _build_stock_broll_filter(
                    input_idx=next_input_idx,
                    tag_out=tag_b,
                    cue=cue,
                    start_s=start_s,
                    end_s=end_s,
                    target_w=target_w,
                    target_h=target_h,
                    transition_style=transition_style,
                    fps=fps,
                )
                filter_parts.append(stock_chain)
            else:
                broll_mov = work_dir / f"broll_{idx}.mov"
                mov_path, ox, oy = _prepare_broll_ken_burns_video(
                    image_path=asset_path,
                    dest_video=broll_mov,
                    cue=cue,
                    target_w=target_w,
                    target_h=target_h,
                    transition_style=transition_style,
                    fps=fps,
                )
                inputs.extend(["-i", str(mov_path)])
                filter_parts.append(f"[{next_input_idx}:v]setpts=PTS-STARTPTS+{start_s:.3f}/TB[{tag_b}]")

            filter_parts.append(
                f"[{current_v}][{tag_b}]overlay={ox}:{oy}:eof_action=pass:enable='between(t,{start_s:.3f},{end_s:.3f})'[{tag_out}]"
            )
            current_v = tag_out
            next_input_idx += 1

        if progress_cb:
            progress_cb(52)

        custom_font_path = _resolve_custom_font_path(
            getattr(effective_clip.style, "custom_font_filename", None)
            or getattr(clip.style, "custom_font_filename", None)
        )

        # Step 3: Opening Hook card overlay with Waterfall Entry (power4.out whip-in from below + crisp upward exit)
        if effective_clip.style.show_hook and effective_clip.hook_text.strip():
            hook_dur = max(1.2, min(clip_dur, float(effective_clip.style.hook_duration or 3.2)))
            hook_style = str(getattr(effective_clip.style, "hook_style", "broadcast-card") or "broadcast-card")
            hook_png, hook_h = _render_hook_overlay_png(
                dest_path=work_dir / "hook.png",
                width=target_w,
                hook_text=effective_clip.hook_text,
                hook_subtext=effective_clip.hook_subtext,
                hook_style=hook_style,
                accent_hex=effective_clip.style.subtitle_accent_color,
                height=target_h,
                custom_font_path=custom_font_path,
            )
            inputs.extend(["-loop", "1", "-t", f"{hook_dur:.3f}", "-i", str(hook_png)])
            fade_out_st = max(0.25, hook_dur - 0.22)
            top_ratio = 0.075 if target_h <= 1350 else 0.11
            raw_y = int(target_h * top_ratio) if effective_clip.style.hook_position == "top" else (target_h - hook_h) // 2
            y_pos = max(16, min(max(16, target_h - hook_h - 16), raw_y))
            y_anim = (
                f"{y_pos} + if(lt(t,0.26), 74*pow(1-t/0.26,4), 0) "
                f"- if(gt(t,{fade_out_st:.3f}), 46*pow((t-{fade_out_st:.3f})/0.22,3), 0)"
            )
            filter_parts.append(
                f"[{next_input_idx}:v]fps={fps},format=rgba,"
                f"fade=t=in:st=0:d=0.10:alpha=1,fade=t=out:st={fade_out_st:.3f}:d=0.20:alpha=1[vhook]"
            )
            filter_parts.append(
                f"[{current_v}][vhook]overlay=x=0:y='{y_anim}':eof_action=pass:enable='between(t,0,{hook_dur:.3f})'[vwithhook]"
            )
            current_v = "vwithhook"
            next_input_idx += 1

        if progress_cb:
            progress_cb(66)

        # Step 3b: Persistent Watermark overlay (logo, text, or both at free X/Y position)
        wm_cfg = getattr(effective_clip.style, "watermark", None)
        if wm_cfg and wm_cfg.enabled:
            wm_res = _render_watermark_overlay_png(
                dest_path=work_dir / "watermark.png",
                target_w=target_w,
                wm=wm_cfg,
                target_h=target_h,
                custom_font_path=custom_font_path,
            )
            if wm_res:
                wm_png, wm_w, wm_h = wm_res
                safe_margin = max(14, int(min(target_w, target_h) * 0.02))
                px = max(0.0, min(1.0, float(wm_cfg.pos_x)))
                py = max(0.0, min(1.0, float(wm_cfg.pos_y)))
                wm_x = int(round(safe_margin + px * max(0, target_w - wm_w - safe_margin * 2)))
                wm_y = int(round(safe_margin + py * max(0, target_h - wm_h - safe_margin * 2)))
                inputs.extend(["-loop", "1", "-t", f"{clip_dur:.3f}", "-i", str(wm_png)])
                filter_parts.append(f"[{next_input_idx}:v]fps={fps},format=rgba[vwm]")
                filter_parts.append(
                    f"[{current_v}][vwm]overlay=x={wm_x}:y={wm_y}:shortest=1[vwithwm]"
                )
                current_v = "vwithwm"
                next_input_idx += 1

        # Step 4: Kinetic Word-Level Subtitles overlay with Dynamic Safe-Zone Y, Animated Emojis & Optional Bilingual Mode
        cap_result = _build_captions_ffconcat(
            work_dir=work_dir,
            width=target_w,
            height=target_h,
            clip_duration=clip_dur,
            transcript=effective_transcript,
            clip=effective_clip,
            words_override=active_words,
            split2_windows=split2_windows,
            translations_override=active_translations if translate_lang != "off" else None,
            custom_font_path=custom_font_path,
        )
        if cap_result:
            manifest_path, band_top, _band_h = cap_result
            inputs.extend(["-f", "concat", "-safe", "0", "-i", str(manifest_path)])
            filter_parts.append(f"[{next_input_idx}:v]fps={fps},format=rgba[vcap]")
            filter_parts.append(f"[{current_v}][vcap]overlay=0:{band_top}:shortest=1[vfinal]")
            current_v = "vfinal"
            next_input_idx += 1

        cold_open_enabled = bool(getattr(effective_clip.style, "cold_open_enabled", False)) and clip_dur >= 2.0

        # Step 4b: Retention Progress Bar overlay (Poin 5; deferred to cold-open pass when cold_open is enabled)
        progress_bar_enabled = bool(getattr(effective_clip.style, "progress_bar_enabled", False))
        progress_bar_position = str(getattr(effective_clip.style, "progress_bar_position", "bottom") or "bottom").strip().lower()
        progress_bar_color = str(getattr(effective_clip.style, "progress_bar_color", "#E86A33") or "#E86A33").strip()
        if progress_bar_enabled and not cold_open_enabled:
            bar_mov, bar_y, _bar_h = _render_progress_bar_overlay_mov(
                dest_mov=work_dir / "progress_bar.mov",
                width=target_w,
                height=target_h,
                total_dur=clip_dur,
                fps=fps,
                position=progress_bar_position,
                bar_color=progress_bar_color,
            )
            inputs.extend(["-i", str(bar_mov)])
            filter_parts.append(f"[{next_input_idx}:v]fps={fps},format=rgba[vbar]")
            filter_parts.append(f"[{current_v}][vbar]overlay=x=0:y={bar_y}:shortest=1[vwithbar]")
            current_v = "vwithbar"
            next_input_idx += 1

        # Step 5: Audio Jump-Cut Concat, AI Voice Dubbing Mix, Voice Denoise/De-Reverb + Broadcast Mastering (-14 LUFS), SFX & Auto-Ducked BGM
        audio_polish = bool(getattr(effective_clip.style, "audio_polish", True))
        voice_denoise = str(getattr(effective_clip.style, "voice_denoise", "off") or "off").strip().lower()
        voice_dereverb = bool(getattr(effective_clip.style, "voice_dereverb", False))
        voice_fx_filters = build_voice_enhancement_filters(
            voice_denoise=voice_denoise,
            voice_dereverb=voice_dereverb,
            audio_polish=audio_polish,
        )
        voice_fx_chain = ",".join(voice_fx_filters)

        dub_enabled = bool(getattr(effective_clip.style, "dub_enabled", False))
        dub_mix_mode = str(getattr(effective_clip.style, "dub_mix_mode", "duck_original") or "duck_original").strip().lower()
        if dub_mix_mode not in ("replace", "duck_original"):
            dub_mix_mode = "duck_original"
        dub_path: Optional[Path] = (
            _resolve_dub_audio_path(effective_clip, source_video, project_dir)
            or _resolve_dub_audio_path(clip, source_video, project_dir)
            if dub_enabled
            else None
        )
        use_dub = dub_path is not None

        sfx_enabled = bool(getattr(effective_clip.style, "sfx_enabled", False))
        sfx_volume_db = max(-36.0, min(0.0, float(getattr(effective_clip.style, "sfx_volume_db", -12.0))))
        bgm_filename = getattr(effective_clip.style, "bgm_filename", None)
        bgm_volume_db = max(-42.0, min(0.0, float(getattr(effective_clip.style, "bgm_volume_db", -18.0))))

        bgm_path: Optional[Path] = None
        if bgm_filename:
            cand_bgm = (DATA_DIR / "bgm" / Path(str(bgm_filename)).name).resolve()
            if cand_bgm.is_file():
                bgm_path = cand_bgm

        # Build scheduled SFX events (hook pop + B-roll entry/exit whooshes)
        sfx_events: list[tuple[Path, float]] = []
        if sfx_enabled and ASSETS_SFX_DIR.is_dir():
            hook_pop_wav = ASSETS_SFX_DIR / "hook_pop.wav"
            whoosh_whip_wav = ASSETS_SFX_DIR / "whoosh_whip.wav"
            whoosh_soft_wav = ASSETS_SFX_DIR / "whoosh_soft.wav"
            if effective_clip.style.show_hook and effective_clip.hook_text.strip() and hook_pop_wav.is_file():
                sfx_events.append((hook_pop_wav, 0.02))
            for cue in ready_cues:
                in_sfx = (
                    whoosh_whip_wav
                    if transition_style in ("whip-pan", "zoom-through") and whoosh_whip_wav.is_file()
                    else whoosh_soft_wav
                )
                out_sfx = whoosh_soft_wav if whoosh_soft_wav.is_file() else whoosh_whip_wav
                t_in = max(0.0, float(cue.start_offset) - 0.08)
                t_out = max(0.0, float(cue.end_offset) - 0.08)
                if in_sfx.is_file() and t_in < clip_dur - 0.10:
                    sfx_events.append((in_sfx, t_in))
                if out_sfx.is_file() and t_out < clip_dur - 0.10 and t_out > t_in + 0.35:
                    sfx_events.append((out_sfx, t_out))

        has_voice_source = bool(has_audio or use_dub)
        has_extra_audio = bool(bgm_path or sfx_events)
        audio_output_args: list[str]
        if has_voice_source or has_extra_audio:
            voice_mix_tag: Optional[str] = None
            voice_sc_tag: Optional[str] = None

            if has_voice_source:
                current_a_tag: Optional[str] = None
                if has_audio and not (use_dub and dub_mix_mode == "replace"):
                    current_a_tag = f"{audio_src_idx}:a"
                    if keep_intervals:
                        if len(keep_intervals) == 1:
                            s, e = keep_intervals[0]
                            filter_parts.append(f"[{current_a_tag}]atrim=start={s:.4f}:end={e:.4f},asetpts=PTS-STARTPTS[acut]")
                        else:
                            k = len(keep_intervals)
                            asplits = "".join(f"[aj_in_{i}]" for i in range(k))
                            filter_parts.append(f"[{current_a_tag}]asplit={k}{asplits}")
                            aconcat_inputs: list[str] = []
                            for i, (s, e) in enumerate(keep_intervals):
                                seg_dur = max(0.05, e - s)
                                fade_d = min(0.012, seg_dur * 0.25)
                                fades: list[str] = []
                                if i > 0:
                                    fades.append(f"afade=t=in:st=0:d={fade_d:.4f}")
                                if i < k - 1:
                                    fades.append(f"afade=t=out:st={max(0.0, seg_dur - fade_d):.4f}:d={fade_d:.4f}")
                                fade_suffix = ("," + ",".join(fades)) if fades else ""
                                filter_parts.append(
                                    f"[aj_in_{i}]atrim=start={s:.4f}:end={e:.4f},asetpts=PTS-STARTPTS{fade_suffix}[aj_out_{i}]"
                                )
                                aconcat_inputs.append(f"[aj_out_{i}]")
                            filter_parts.append(f"{''.join(aconcat_inputs)}concat=n={k}:v=0:a=1[acut]")
                        current_a_tag = "acut"

                if use_dub and dub_path is not None:
                    inputs.extend(["-i", str(dub_path)])
                    dub_in_idx = next_input_idx
                    next_input_idx += 1
                    # Strictly pad/trim dub track to exact clip_dur so video & audio stay 0.000s locked
                    filter_parts.append(
                        f"[{dub_in_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                        f"apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS[adub_norm]"
                    )
                    if dub_mix_mode == "replace" or current_a_tag is None:
                        current_a_tag = "adub_norm"
                    else:
                        filter_parts.append(
                            f"[{current_a_tag}]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                            f"apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS,volume=-18dB[aorig_duck]"
                        )
                        filter_parts.append(
                            "[adub_norm][aorig_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                            f"atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS[avoice_dubmix]"
                        )
                        current_a_tag = "avoice_dubmix"

                assert current_a_tag is not None
                if not has_extra_audio:
                    if voice_fx_chain:
                        filter_parts.append(
                            f"[{current_a_tag}]{voice_fx_chain},"
                            f"apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS[afinal]"
                        )
                        audio_output_args = ["-map", "[afinal]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
                    elif current_a_tag != f"{audio_src_idx}:a":
                        filter_parts.append(
                            f"[{current_a_tag}]apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS,aresample=48000[afinal]"
                        )
                        audio_output_args = ["-map", "[afinal]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
                    else:
                        audio_output_args = ["-map", f"{audio_src_idx}:a?", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
                else:
                    voice_chain = (
                        f"{voice_fx_chain},aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                        f"apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS"
                        if voice_fx_chain
                        else f"aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                        f"apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS"
                    )
                    if bgm_path:
                        filter_parts.append(f"[{current_a_tag}]{voice_chain},asplit=2[avoice_mix][avoice_sc]")
                        voice_mix_tag = "avoice_mix"
                        voice_sc_tag = "avoice_sc"
                    else:
                        filter_parts.append(f"[{current_a_tag}]{voice_chain}[avoice_mix]")
                        voice_mix_tag = "avoice_mix"

            if has_extra_audio:
                mix_inputs: list[str] = []
                if voice_mix_tag:
                    mix_inputs.append(f"[{voice_mix_tag}]")

                if bgm_path:
                    inputs.extend(["-stream_loop", "-1", "-t", f"{clip_dur:.3f}", "-i", str(bgm_path)])
                    bgm_idx = next_input_idx
                    next_input_idx += 1
                    fade_out_bgm = max(0.15, clip_dur - 0.65)
                    filter_parts.append(
                        f"[{bgm_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                        f"volume={bgm_volume_db:.1f}dB,"
                        f"afade=t=in:st=0:d=0.35,"
                        f"afade=t=out:st={fade_out_bgm:.3f}:d=0.60[abgm_lvl]"
                    )
                    if voice_sc_tag:
                        filter_parts.append(
                            "[abgm_lvl][avoice_sc]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=350[abgm_ducked]"
                        )
                        mix_inputs.append("[abgm_ducked]")
                    else:
                        mix_inputs.append("[abgm_lvl]")

                if sfx_events:
                    sfx_tags: list[str] = []
                    for s_i, (sfx_path, trig_t) in enumerate(sfx_events):
                        inputs.extend(["-i", str(sfx_path)])
                        sfx_in_idx = next_input_idx
                        next_input_idx += 1
                        delay_ms = max(0, int(round(trig_t * 1000.0)))
                        sfx_tag = f"asfx_{s_i}"
                        filter_parts.append(
                            f"[{sfx_in_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                            f"volume={sfx_volume_db:.1f}dB,adelay={delay_ms}|{delay_ms}[{sfx_tag}]"
                        )
                        sfx_tags.append(f"[{sfx_tag}]")
                    if len(sfx_tags) == 1:
                        mix_inputs.append(sfx_tags[0])
                    else:
                        filter_parts.append(
                            f"{''.join(sfx_tags)}amix=inputs={len(sfx_tags)}:duration=longest:dropout_transition=0:normalize=0[asfx_bus]"
                        )
                        mix_inputs.append("[asfx_bus]")

                if len(mix_inputs) == 1:
                    filter_parts.append(
                        f"{mix_inputs[0]}apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS,"
                        f"alimiter=limit=-1.0dB,aresample=48000[afinal]"
                    )
                else:
                    amix_dur = "first" if voice_mix_tag else "longest"
                    filter_parts.append(
                        f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration={amix_dur}:dropout_transition=0:normalize=0,"
                        f"apad,atrim=start=0:end={clip_dur:.6f},asetpts=PTS-STARTPTS,"
                        f"alimiter=limit=-1.0dB,aresample=48000[afinal]"
                    )
                audio_output_args = ["-map", "[afinal]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
        else:
            audio_output_args = ["-an"]

        if progress_cb:
            progress_cb(76)

        intro_path = _resolve_bumper_path(
            getattr(effective_clip.style, "intro_bumper_filename", None)
            or getattr(clip.style, "intro_bumper_filename", None)
        )
        outro_path = _resolve_bumper_path(
            getattr(effective_clip.style, "outro_bumper_filename", None)
            or getattr(clip.style, "outro_bumper_filename", None)
        )
        has_bumpers = (intro_path is not None) or (outro_path is not None)

        pre_bumper_dest = (work_dir / "pre_bumper.mp4") if has_bumpers else output_path
        main_dest = (work_dir / "main_rendered.mp4") if cold_open_enabled else pre_bumper_dest
        main_dest.parent.mkdir(parents=True, exist_ok=True)
        filter_complex = ";".join(filter_parts)

        attempts = [True, False] if _has_videotoolbox() else [False]
        last_stderr = ""
        rendered_ok = False
        for use_hw in attempts:
            cmd = [
                _ffmpeg_bin(),
                "-y",
                *inputs,
                "-filter_complex",
                filter_complex,
                "-map",
                f"[{current_v}]",
                *audio_output_args,
                *_video_encoder_args(intermediate=False, use_hw=use_hw),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-t",
                f"{clip_dur:.3f}",
                str(main_dest),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode == 0:
                rendered_ok = True
                break
            last_stderr = res.stderr

        if not rendered_ok:
            raise RuntimeError(f"FFmpeg gagal merender klip: {last_stderr[-700:]}")

        # Step 6: Optional Cold-Open Teaser (Poin 5)
        if cold_open_enabled:
            if progress_cb:
                progress_cb(86)
            raw_co_dur = getattr(effective_clip.style, "cold_open_duration", 2.6)
            co_dur = max(1.5, min(4.5, float(raw_co_dur if raw_co_dur is not None else 2.6)))
            co_dur = min(co_dur, max(1.0, clip_dur - 0.1))
            co_dur = max(1, int(round(co_dur * fps))) / fps

            raw_co_start = getattr(effective_clip.style, "cold_open_start", None)
            if raw_co_start is None:
                co_start = max(0.0, min(clip_dur - co_dur, clip_dur * 0.55))
            else:
                co_start = max(0.0, min(clip_dur - co_dur, float(raw_co_start)))

            _prepend_cold_open_teaser(
                main_mp4=main_dest,
                output_path=pre_bumper_dest,
                work_dir=work_dir,
                clip_dur=clip_dur,
                target_w=target_w,
                target_h=target_h,
                fps=fps,
                has_audio=(has_voice_source or has_extra_audio),
                teaser_start=co_start,
                teaser_dur=co_dur,
                accent_hex=effective_clip.style.subtitle_accent_color,
                sfx_enabled=sfx_enabled,
                sfx_volume_db=sfx_volume_db,
                progress_bar_enabled=progress_bar_enabled,
                progress_bar_position=progress_bar_position,
                progress_bar_color=progress_bar_color,
                custom_font_path=custom_font_path,
            )

        # Step 7: Optional Intro & Outro Video Bumper Concat
        if has_bumpers:
            if progress_cb:
                progress_cb(93)
            _concat_intro_outro_bumpers(
                main_mp4=pre_bumper_dest,
                out_mp4=output_path,
                intro_path=intro_path,
                outro_path=outro_path,
                width=target_w,
                height=target_h,
                fps=fps,
            )

        if progress_cb:
            progress_cb(100)
        return output_path
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _extract_bgr_frame_at(source_video: Path, timestamp_sec: float) -> Optional[np.ndarray]:
    """Extract a single crisp BGR frame at `timestamp_sec` using OpenCV with FFmpeg fallback."""
    t_sec = max(0.0, float(timestamp_sec))
    cap = cv2.VideoCapture(str(source_video))
    try:
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_POS_MSEC, t_sec * 1000.0)
            ok, frame = cap.read()
            if ok and frame is not None and frame.size > 0:
                return frame
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
            if ok and frame is not None and frame.size > 0:
                return frame
    finally:
        cap.release()

    # FFmpeg fallback if OpenCV couldn't seek container cleanly
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp_png = Path(tmp.name)
    try:
        cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{t_sec:.3f}",
            "-i",
            str(source_video),
            "-frames:v",
            "1",
            str(tmp_png),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if res.returncode == 0 and tmp_png.exists():
            frame = cv2.imread(str(tmp_png), cv2.IMREAD_COLOR)
            if frame is not None and frame.size > 0:
                return frame
    finally:
        tmp_png.unlink(missing_ok=True)
    return None


def generate_clip_cover_jpg(
    source_video: Path,
    clip: ClipItem,
    dest_jpg: Path,
) -> Path:
    """Generate a 9:16 (1080x1920) grid-safe cover thumbnail centered on the active speaker face."""
    clip_dur = max(0.5, clip.end_time - clip.start_time)
    rel_t = min(1.5, max(0.25, clip_dur * 0.35))
    if clip.style.show_hook and clip.style.hook_duration:
        rel_t = min(clip_dur - 0.15, max(0.35, min(1.5, float(clip.style.hook_duration) * 0.45)))
    abs_t = clip.start_time + max(0.0, rel_t)

    frame = _extract_bgr_frame_at(source_video, abs_t)
    if frame is None:
        raise RuntimeError(f"Gagal mengekstrak frame cover dari {source_video}")

    # Determine active speaker framing center
    cx, cy, zoom = 0.5 + max(-1.0, min(1.0, float(clip.style.crop_offset_x))) * 0.25, 0.40, 1.08
    t_pts = list(getattr(clip, "track_points", None) or [])
    if t_pts:
        times = [p.t for p in t_pts]
        pt = _sample_track_point(t_pts, times, rel_t)
        if pt.mode == "single":
            cx, cy = pt.x, pt.y
            zoom = max(1.04, min(1.55, float(getattr(pt, "zoom", 1.08))))
        elif pt.mode in ("split-2", "split-3"):
            cx, cy = pt.s1x, pt.s1y
            zoom = 1.25
        else:
            cx, cy = pt.x, pt.y
            zoom = 1.12
    elif clip.camera_shots:
        active_sh = next(
            (sh for sh in clip.camera_shots if sh.start_offset <= rel_t <= sh.end_offset),
            clip.camera_shots[0],
        )
        cx, cy = active_sh.target_x, active_sh.target_y

    target_w, target_h = 1080, 1920
    cropped_bgr = _subpixel_face_crop(frame, cx, cy, target_w, target_h, zoom=zoom, eye_ratio=0.34)
    rgb = cv2.cvtColor(cropped_bgr, cv2.COLOR_BGR2RGB)
    img = Image.fromarray(rgb, mode="RGB").convert("RGBA")

    # Apply subtle broadcast vignette gradient (keeps grid center vivid, boosts text readability)
    grad = np.zeros((target_h, target_w, 4), dtype=np.uint8)
    y_norm = np.linspace(0.0, 1.0, target_h, dtype=np.float32)[:, None]
    # Darken gently in lower-center grid-safe band (0.48..0.82) + soft top/bottom edges
    alpha_band = (
        0.58 * np.exp(-((y_norm - 0.64) / 0.16) ** 2)
        + 0.30 * np.clip((y_norm - 0.72) / 0.28, 0.0, 1.0)
        + 0.22 * np.clip((0.18 - y_norm) / 0.18, 0.0, 1.0)
    )
    alpha_u8 = np.clip(alpha_band * 255.0, 0, 210).astype(np.uint8)
    grad[:, :, 0] = 10
    grad[:, :, 1] = 12
    grad[:, :, 2] = 16
    grad[:, :, 3] = np.broadcast_to(alpha_u8, (target_h, target_w))
    img = Image.alpha_composite(img, Image.fromarray(grad, mode="RGBA"))

    # Render bold grid-safe cover headline inside the central 4:5 / 1:1 profile-grid zone
    headline = (clip.hook_text or clip.title or "HIGHLIGHT").strip().upper()
    accent_rgba = _hex_to_rgba(clip.style.subtitle_accent_color, 255)
    d = ImageDraw.Draw(img)

    custom_font_path = _resolve_custom_font_path(getattr(clip.style, "custom_font_filename", None))
    title_size = 76
    font = _load_font(title_size, heavy=True, custom_font_path=custom_font_path)
    max_text_w = int(target_w * 0.84)
    lines = _wrap_text(d, headline, font, max_text_w)[:4]
    if len(lines) >= 4:
        title_size = 64
        font = _load_font(title_size, heavy=True, custom_font_path=custom_font_path)
        lines = _wrap_text(d, headline, font, max_text_w)[:4]

    line_h = int(title_size * 1.24)
    block_h = len(lines) * line_h
    # Place centered around y = 62% (strictly inside IG 4:5 & TikTok 3:4 profile grid crop!)
    block_top = int(target_h * 0.62) - block_h // 2

    # Optional subtext kicker pill above headline
    kicker = (clip.hook_subtext or "").strip().upper()
    if kicker:
        k_font = _load_font(28, heavy=True, custom_font_path=custom_font_path)
        kb = d.textbbox((0, 0), kicker, font=k_font)
        kw, kh = kb[2] - kb[0], kb[3] - kb[1]
        kx = (target_w - kw) // 2
        ky = block_top - kh - 38
        d.rounded_rectangle([kx - 20, ky - 8, kx + kw + 20, ky + kh + 10], radius=10, fill=accent_rgba)
        d.text((kx, ky), kicker, font=k_font, fill=(14, 16, 20, 255))

    stroke_w = max(6, int(title_size * 0.12))
    y_cur = block_top
    for idx, line in enumerate(lines):
        lb = d.textbbox((0, 0), line, font=font)
        lw, lh = lb[2] - lb[0], lb[3] - lb[1]
        lx = (target_w - lw) // 2
        if idx == len(lines) - 1 and len(lines) >= 2:
            d.rounded_rectangle(
                [lx - 24, y_cur - 10, lx + lw + 24, y_cur + lh + 16],
                radius=16,
                fill=accent_rgba,
            )
            d.text((lx, y_cur - 2), line, font=font, fill=(14, 16, 20, 255))
        else:
            d.text(
                (lx + 4, y_cur + 6),
                line,
                font=font,
                fill=(0, 0, 0, 195),
                stroke_width=stroke_w,
                stroke_fill=(0, 0, 0, 235),
            )
            d.text(
                (lx, y_cur),
                line,
                font=font,
                fill=(252, 250, 246, 255),
                stroke_width=stroke_w,
                stroke_fill=(12, 14, 18, 255),
            )
        y_cur += line_h

    dest_jpg.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(dest_jpg, format="JPEG", quality=92, optimize=True)
    return dest_jpg


def _format_srt_timestamp(sec: float) -> str:
    ms_total = max(0, int(round(float(sec) * 1000.0)))
    hours = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    minutes = rem // 60_000
    rem %= 60_000
    seconds = rem // 1000
    millis = rem % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def export_clip_srt(
    transcript: list[TranscriptSegment],
    clip: ClipItem,
    dest_srt: Path,
) -> Path:
    """Export standard UTF-8 `.srt` subtitle file aligned to `[0 .. clip_dur]`, with bilingual & cut support."""
    fps = 30
    stitch_segs = _extract_stitch_segments(clip)
    effective_transcript = transcript
    eff_start = float(clip.start_time)
    eff_end = float(clip.end_time)
    if len(stitch_segs) >= 2:
        seg_layout: list[tuple[float, float, float, float]] = []
        acc = 0.0
        for s, e in stitch_segs:
            n_frames = max(6, int(round((e - s) * fps)))
            dur_i = n_frames / fps
            seg_layout.append((s, s + dur_i, acc, dur_i))
            acc += dur_i
        effective_transcript = _remap_transcript_for_stitch(transcript, seg_layout)
        eff_start = 0.0
        eff_end = acc

    orig_clip_dur = max(0.5, eff_end - eff_start)
    words = _collect_clip_words(effective_transcript, eff_start, eff_end)

    jump_cut_mode = str(getattr(clip.style, "jump_cut_silence", "off") or "off").strip().lower()
    keep_intervals = _compute_unified_keep_intervals(
        clip=clip,
        clip_words=words,
        clip_dur=orig_clip_dur,
        jump_cut_mode=jump_cut_mode,
        fps=fps,
    )

    translate_lang = str(getattr(clip.style, "subtitle_translate_lang", "off") or "off").strip().lower()
    bilingual_mode = bool(getattr(clip.style, "subtitle_bilingual", False))
    translations = (
        _normalize_translated_captions(
            getattr(clip, "translated_captions", None),
            lang=translate_lang,
            clip_start=eff_start,
            clip_dur=orig_clip_dur,
        )
        if translate_lang != "off"
        else []
    )

    if keep_intervals:
        remap_t, clip_dur = _build_time_remapper(keep_intervals)
        words = _remap_words(words, remap_t, clip_dur, keep_intervals=keep_intervals)
        translations = _remap_translated_captions(translations, keep_intervals, remap_t, clip_dur)
    else:
        clip_dur = orig_clip_dur

    phrases = _group_words_into_phrases(words, max_words=7, max_chars=42, break_on_speaker=True)

    blocks: list[str] = []
    prev_end = 0.0
    block_idx = 1
    for phrase in phrases:
        text = " ".join(w.word.strip() for w in phrase if w.word.strip()).strip()
        if not text:
            continue
        start_s = max(prev_end, max(0.0, float(phrase[0].start)))
        end_s = min(clip_dur, max(start_s + 0.12, float(phrase[-1].end)))
        if start_s >= clip_dur:
            break
        prev_end = end_s

        tr_text = _match_translation_for_phrase(phrase, translations) if translations else None
        if tr_text:
            body = f"{text}\n{tr_text}" if bilingual_mode else tr_text
        else:
            body = text

        blocks.append(f"{block_idx}\n{_format_srt_timestamp(start_s)} --> {_format_srt_timestamp(end_s)}\n{body}")
        block_idx += 1

    dest_srt.parent.mkdir(parents=True, exist_ok=True)
    content = ("\n\n".join(blocks) + "\n") if blocks else ""
    dest_srt.write_text(content, encoding="utf-8")
    return dest_srt


def _probe_media_duration(media_path: Path) -> float:
    cmd = [
        _ffprobe_bin(),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if res.returncode != 0:
        return 0.0
    try:
        return max(0.0, float((res.stdout or "").strip()))
    except Exception:
        return 0.0


def _collect_ab_hook_texts(clip: ClipItem) -> list[str]:
    """Build up to 3 distinct hook texts from `clip.hook_variants`, `clip.hook_text`, and concise fallbacks."""
    raw_variants = [str(v).strip() for v in (getattr(clip, "hook_variants", None) or []) if str(v).strip()]
    seen: set[str] = set()
    chosen: list[str] = []

    def _add(txt: str) -> None:
        cleaned = txt.strip()
        if not cleaned:
            return
        key = cleaned.lower()
        if key not in seen and len(chosen) < 3:
            seen.add(key)
            chosen.append(cleaned)

    for v in raw_variants:
        _add(v)

    base_hook = (clip.hook_text or "").strip()
    base_title = (clip.title or "").strip()
    _add(base_hook)
    _add(base_title)

    anchor = base_hook or base_title or "Momen Paling Krusial"
    fallback_templates = [
        f"Ternyata: {anchor}",
        f"Fakta di balik {anchor}",
        f"Jangan lewatkan: {anchor}",
    ]
    for fb in fallback_templates:
        if len(chosen) >= 3:
            break
        _add(fb)

    return chosen[:3]


def _render_hook_overlay_on_segment(
    head_mp4: Path,
    dest_mp4: Path,
    work_dir: Path,
    variant_idx: int,
    hook_text: str,
    clip: ClipItem,
    target_w: int,
    target_h: int,
    head_dur: float,
    has_audio: bool,
    fps: int = 30,
) -> Path:
    """Fast-overlay one A/B hook variant card onto the short pre-rendered hookless head clip (0..hook_cut)."""
    hook_dur = max(1.0, min(head_dur, float(clip.style.hook_duration or 3.2)))
    hook_style = str(getattr(clip.style, "hook_style", "broadcast-card") or "broadcast-card")
    custom_font_path = _resolve_custom_font_path(getattr(clip.style, "custom_font_filename", None))
    hook_png, hook_h = _render_hook_overlay_png(
        dest_path=work_dir / f"ab_hook_{variant_idx}.png",
        width=target_w,
        hook_text=hook_text,
        hook_subtext=clip.hook_subtext,
        hook_style=hook_style,
        accent_hex=clip.style.subtitle_accent_color,
        height=target_h,
        custom_font_path=custom_font_path,
    )

    fade_out_st = max(0.25, hook_dur - 0.22)
    top_ratio = 0.075 if target_h <= 1350 else 0.11
    raw_y = int(target_h * top_ratio) if clip.style.hook_position == "top" else (target_h - hook_h) // 2
    y_pos = max(16, min(max(16, target_h - hook_h - 16), raw_y))
    y_anim = (
        f"{y_pos} + if(lt(t,0.26), 74*pow(1-t/0.26,4), 0) "
        f"- if(gt(t,{fade_out_st:.3f}), 46*pow((t-{fade_out_st:.3f})/0.22,3), 0)"
    )

    filter_parts = [
        f"[0:v]fps={fps},format=yuv420p[basev]",
        f"[1:v]fps={fps},format=rgba,"
        f"fade=t=in:st=0:d=0.10:alpha=1,fade=t=out:st={fade_out_st:.3f}:d=0.20:alpha=1[vhook]",
        f"[basev][vhook]overlay=x=0:y='{y_anim}':eof_action=pass:enable='between(t,0,{hook_dur:.3f})',format=yuv420p[vout]",
    ]
    map_audio = (
        ["-map", "0:a", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        if has_audio
        else ["-an"]
    )
    filter_complex = ";".join(filter_parts)

    attempts = [True, False] if _has_videotoolbox() else [False]
    last_stderr = ""
    for use_hw in attempts:
        cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(head_mp4),
            "-loop",
            "1",
            "-t",
            f"{hook_dur:.3f}",
            "-i",
            str(hook_png),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            *map_audio,
            *_video_encoder_args(intermediate=False, use_hw=use_hw),
            "-video_track_timescale",
            "90000",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(dest_mp4),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and dest_mp4.is_file():
            return dest_mp4
        last_stderr = res.stderr
    raise RuntimeError(f"FFmpeg gagal merender A/B hook head #{variant_idx + 1}: {last_stderr[-400:]}")


def _encode_aligned_segment(
    src_mp4: Path,
    dest_mp4: Path,
    start_s: float,
    dur_s: Optional[float],
    has_audio: bool,
    fps: int = 30,
) -> Path:
    """Slice a segment with identical H.264/AAC/timebase(90000) parameters so concat `-c copy` is freeze-free."""
    in_args: list[str] = ["-ss", f"{start_s:.6f}"]
    if dur_s is not None:
        in_args.extend(["-t", f"{dur_s:.6f}"])
    in_args.extend(["-i", str(src_mp4)])
    audio_args = (
        ["-map", "0:a", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        if has_audio
        else ["-an"]
    )
    attempts = [True, False] if _has_videotoolbox() else [False]
    last_stderr = ""
    for use_hw in attempts:
        cmd = [
            _ffmpeg_bin(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *in_args,
            "-map",
            "0:v:0",
            "-vf",
            f"fps={fps},format=yuv420p",
            *audio_args,
            *_video_encoder_args(intermediate=False, use_hw=use_hw),
            "-video_track_timescale",
            "90000",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(dest_mp4),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode == 0 and dest_mp4.is_file():
            return dest_mp4
        last_stderr = res.stderr
    raise RuntimeError(f"FFmpeg gagal memotong segmen A/B aligned: {last_stderr[-400:]}")


def _slice_clip_for_head(clip: ClipItem, head_dur: float) -> ClipItem:
    """Create a truncated hookless ClipItem covering only [0..head_dur] for fast A/B head rendering."""
    new_style = clip.style.model_copy(update={"show_hook": False})
    new_broll = [
        c.model_copy(update={"end_offset": min(head_dur, c.end_offset)})
        for c in (clip.broll_cues or [])
        if c.start_offset < head_dur - 0.15 and min(head_dur, c.end_offset) > c.start_offset + 0.3
    ]
    raw_pts = list(getattr(clip, "track_points", None) or [])
    new_pts: list[TrackPoint] = []
    if raw_pts:
        times = [p.t for p in raw_pts]
        new_pts = [p for p in raw_pts if p.t <= head_dur]
        if not new_pts or new_pts[-1].t < head_dur - 0.02:
            new_pts.append(_sample_track_point(raw_pts, times, head_dur).model_copy(update={"t": round(head_dur, 4), "cut": False}))

    new_shots = [
        sh.model_copy(update={"end_offset": round(min(head_dur, sh.end_offset), 3)})
        for sh in (clip.camera_shots or [])
        if sh.start_offset < head_dur - 0.05
    ]
    return clip.model_copy(
        update={
            "end_time": round(float(clip.start_time) + head_dur, 4),
            "style": new_style,
            "broll_cues": new_broll,
            "track_points": new_pts,
            "camera_shots": new_shots,
        }
    )


def render_ab_hook_variants(
    project: Project,
    clip: ClipItem,
    source_video: Path,
    exports_dir: Path,
    progress_cb: Optional[Callable[[int], None]] = None,
) -> list[dict[str, Any]]:
    """Fast-render up to 3 A/B Hook video variants by re-rendering only the opening hook head and concatenating the tail."""
    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    pdir = exports_dir.parent if exports_dir.name == "exports" else Path(source_video).parent

    variants = _collect_ab_hook_texts(clip)
    target_w, target_h = _target_dimensions(clip.style.aspect_ratio)
    fps = 30

    if progress_cb:
        progress_cb(8)

    work_dir = Path(tempfile.mkdtemp(prefix=f"clipper_ab_{clip.id}_"))
    try:
        # Check whether an existing valid rendered base exists & can supply the tail directly
        existing_base: Optional[Path] = None
        if clip.render_output:
            for cand in (pdir / clip.render_output, exports_dir / Path(clip.render_output).name):
                if cand.is_file() and cand.stat().st_size > 1024:
                    try:
                        bw, bh, _ = _probe_video_info(cand)
                        if bw == target_w and bh == target_h and _probe_media_duration(cand) >= 1.5:
                            existing_base = cand
                            break
                    except Exception:
                        continue

        has_timeline_remap = bool(
            str(getattr(clip.style, "jump_cut_silence", "off") or "off").strip().lower() != "off"
            or getattr(clip, "excluded_word_ranges", None)
            or getattr(clip.style, "excluded_word_ranges", None)
            or getattr(clip.style, "auto_remove_fillers", False)
            or getattr(clip, "auto_remove_fillers", False)
            or len(_extract_stitch_segments(clip)) >= 2
            or getattr(clip.style, "cold_open_enabled", False)
        )

        clean_head_mp4 = work_dir / "clean_head.mp4"
        tail_mp4 = work_dir / "tail.mp4"
        use_split_concat = False

        if existing_base is not None and not has_timeline_remap:
            base_dur = _probe_media_duration(existing_base)
            _, _, base_has_audio = _probe_video_info(existing_base)
            hook_dur = max(1.2, min(base_dur, float(clip.style.hook_duration or 3.2)))
            hook_cut = min(max(hook_dur + 0.5, 3.0), base_dur - 1.0)
            hook_cut = max(1, int(round(hook_cut * fps))) / fps

            if base_dur > 4.2 and hook_cut < base_dur - 0.8:
                # Ultra-fast path: render ONLY [0..hook_cut] hookless head + slice aligned tail once from existing_base!
                head_clip = _slice_clip_for_head(clip, hook_cut)
                render_clip_mp4(
                    source_video=source_video,
                    project_dir=pdir,
                    clip=head_clip,
                    transcript=project.transcript,
                    output_path=clean_head_mp4,
                )
                if progress_cb:
                    progress_cb(36)
                _encode_aligned_segment(
                    src_mp4=existing_base,
                    dest_mp4=tail_mp4,
                    start_s=hook_cut,
                    dur_s=None,
                    has_audio=base_has_audio,
                    fps=fps,
                )
                use_split_concat = True
                head_dur = hook_cut
                has_audio = base_has_audio
            else:
                hookless_clip = clip.model_copy(update={"style": clip.style.model_copy(update={"show_hook": False})})
                render_clip_mp4(
                    source_video=source_video,
                    project_dir=pdir,
                    clip=hookless_clip,
                    transcript=project.transcript,
                    output_path=clean_head_mp4,
                )
                _, _, has_audio = _probe_video_info(clean_head_mp4)
                head_dur = _probe_media_duration(clean_head_mp4)
        else:
            # Render hookless clean base ONCE (works with jump-cuts, text-cuts, stitcher, cold-open, etc.)
            clean_base_mp4 = work_dir / "clean_base.mp4"
            hookless_clip = clip.model_copy(update={"style": clip.style.model_copy(update={"show_hook": False})})
            render_clip_mp4(
                source_video=source_video,
                project_dir=pdir,
                clip=hookless_clip,
                transcript=project.transcript,
                output_path=clean_base_mp4,
            )
            if progress_cb:
                progress_cb(42)

            base_dur = _probe_media_duration(clean_base_mp4)
            _, _, has_audio = _probe_video_info(clean_base_mp4)
            hook_dur = max(1.2, min(base_dur, float(clip.style.hook_duration or 3.2)))
            hook_cut = min(max(hook_dur + 0.5, 3.0), base_dur - 1.0)
            hook_cut = max(1, int(round(hook_cut * fps))) / fps

            if base_dur > 4.2 and hook_cut < base_dur - 0.8:
                _encode_aligned_segment(
                    src_mp4=clean_base_mp4,
                    dest_mp4=clean_head_mp4,
                    start_s=0.0,
                    dur_s=hook_cut,
                    has_audio=has_audio,
                    fps=fps,
                )
                _encode_aligned_segment(
                    src_mp4=clean_base_mp4,
                    dest_mp4=tail_mp4,
                    start_s=hook_cut,
                    dur_s=None,
                    has_audio=has_audio,
                    fps=fps,
                )
                use_split_concat = True
                head_dur = hook_cut
            else:
                clean_head_mp4 = clean_base_mp4
                head_dur = base_dur

        if progress_cb:
            progress_cb(55)

        results: list[dict[str, Any]] = []
        n_var = len(variants)
        for idx, hook_txt in enumerate(variants):
            out_name = f"clip_{clip.id}_ab_{idx + 1}.mp4"
            out_path = exports_dir / out_name
            rel_filename = f"exports/{out_name}" if exports_dir.name == "exports" else out_name

            if use_split_concat:
                var_head_mp4 = work_dir / f"var_head_{idx}.mp4"
                _render_hook_overlay_on_segment(
                    head_mp4=clean_head_mp4,
                    dest_mp4=var_head_mp4,
                    work_dir=work_dir,
                    variant_idx=idx,
                    hook_text=hook_txt,
                    clip=clip,
                    target_w=target_w,
                    target_h=target_h,
                    head_dur=head_dur,
                    has_audio=has_audio,
                    fps=fps,
                )
                concat_list = work_dir / f"concat_{idx}.txt"
                concat_list.write_text(
                    f"file '{var_head_mp4.as_posix()}'\nfile '{tail_mp4.as_posix()}'\n",
                    encoding="utf-8",
                )
                # Fast keyframe-aligned stream-copy concat (identical H.264/AAC/timebase 90000!)
                concat_cmd = [
                    _ffmpeg_bin(),
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list),
                    "-c",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(out_path),
                ]
                res = subprocess.run(concat_cmd, capture_output=True, text=True)
                if res.returncode != 0 or not out_path.is_file():
                    raise RuntimeError(f"FFmpeg concat A/B variant #{idx + 1} gagal: {res.stderr[-400:]}")
            else:
                _render_hook_overlay_on_segment(
                    head_mp4=clean_head_mp4,
                    dest_mp4=out_path,
                    work_dir=work_dir,
                    variant_idx=idx,
                    hook_text=hook_txt,
                    clip=clip,
                    target_w=target_w,
                    target_h=target_h,
                    head_dur=head_dur,
                    has_audio=has_audio,
                    fps=fps,
                )

            results.append(
                {
                    "variant_index": idx + 1,
                    "hook_text": hook_txt,
                    "filename": rel_filename,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            if progress_cb:
                progress_cb(55 + int(round(((idx + 1) / max(1, n_var)) * 45)))

        return results
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _clone_clip_with_ratio(clip: ClipItem, ratio: str) -> ClipItem:
    """Deep-copy `clip` with `style.aspect_ratio = ratio`, preserving any dynamic fields pre-schema update."""
    style_copy = clip.style.model_copy(deep=True)
    for k, v in clip.style.__dict__.items():
        if k not in style_copy.__dict__:
            object.__setattr__(style_copy, k, v)
    object.__setattr__(style_copy, "aspect_ratio", ratio)

    clip_copy = clip.model_copy(deep=True)
    for k, v in clip.__dict__.items():
        if k not in clip_copy.__dict__:
            object.__setattr__(clip_copy, k, v)
    object.__setattr__(clip_copy, "style", style_copy)
    return clip_copy


def render_multi_ratio_clips(
    project: Project,
    clip: ClipItem,
    source_video: Path,
    exports_dir: Path,
    ratios: list[str],
    progress_cb: Optional[Callable[[int], None]] = None,
) -> list[dict[str, Any]]:
    """Render the same clip simultaneously across multiple valid aspect ratios (`9:16`, `4:5`, `1:1`, `16:9`)."""
    exports_dir = Path(exports_dir)
    exports_dir.mkdir(parents=True, exist_ok=True)
    source_video = Path(source_video)
    pdir = exports_dir.parent if exports_dir.name == "exports" else source_video.parent

    valid_ratios: list[str] = []
    seen: set[str] = set()
    for raw_r in (ratios or []):
        r = str(raw_r or "").strip()
        if r in SUPPORTED_ASPECT_RATIOS and r not in seen:
            seen.add(r)
            valid_ratios.append(r)

    if not valid_ratios:
        if progress_cb:
            progress_cb(100)
        return []

    results: list[dict[str, Any]] = []
    n_ratios = len(valid_ratios)
    if progress_cb:
        progress_cb(2)

    for idx, ratio in enumerate(valid_ratios):
        clip_for_ratio = _clone_clip_with_ratio(clip, ratio)
        out_name = f"clip_{clip.id}_{ratio.replace(':', 'x')}.mp4"
        out_path = exports_dir / out_name
        rel_filename = f"exports/{out_name}" if exports_dir.name == "exports" else out_name

        def _sub_progress(pct: int, _idx: int = idx) -> None:
            if not progress_cb:
                return
            clamped = max(0, min(100, int(pct)))
            overall = int(round(((_idx + clamped / 100.0) / float(n_ratios)) * 100.0))
            progress_cb(max(1, min(99 if _idx < n_ratios - 1 else 100, overall)))

        render_clip_mp4(
            source_video=source_video,
            project_dir=pdir,
            clip=clip_for_ratio,
            transcript=project.transcript,
            output_path=out_path,
            progress_cb=_sub_progress if progress_cb else None,
        )

        w, h = _target_dimensions(ratio)
        results.append(
            {
                "aspect_ratio": ratio,
                "filename": rel_filename,
                "width": w,
                "height": h,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )

    if progress_cb:
        progress_cb(100)
    return results


def _extract_platform_text(platform_copy: Any, key: str) -> Optional[str]:
    if not platform_copy:
        return None
    val = platform_copy.get(key) if isinstance(platform_copy, dict) else getattr(platform_copy, key, None)
    if val is None:
        return None
    if isinstance(val, str):
        return val.strip() or None
    if isinstance(val, dict):
        parts = [str(val.get(k, "")).strip() for k in ("title", "caption", "description") if str(val.get(k, "")).strip()]
        tags = val.get("hashtags") or []
        if tags:
            parts.append(" ".join(t if str(t).startswith("#") else f"#{t}" for t in tags))
        return "\n\n".join(parts).strip() or None
    parts = [str(getattr(val, k, "")).strip() for k in ("title", "caption", "description") if str(getattr(val, k, "")).strip()]
    tags = getattr(val, "hashtags", None) or []
    if tags:
        parts.append(" ".join(t if str(t).startswith("#") else f"#{t}" for t in tags))
    return "\n\n".join(parts).strip() or None


def build_export_pack_zip(
    project_dir: Path,
    project: Project,
    clip: ClipItem,
    dest_zip: Path,
) -> Path:
    """Bundle `video.mp4`, `cover.jpg`, `subtitles.srt`, and TikTok/Reels/Shorts captions into one `.zip`."""
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"clipper_pack_{clip.id}_"))
    try:
        # 1. Subtitles SRT
        srt_path = tmp_dir / "subtitles.srt"
        export_clip_srt(project.transcript, clip, srt_path)

        # 2. Cover JPG (reuse existing cover if present, else generate from source video)
        cover_path: Optional[Path] = None
        cover_fn = getattr(clip, "cover_filename", None)
        if cover_fn and (project_dir / str(cover_fn)).is_file():
            cover_path = project_dir / str(cover_fn)
        elif project.video_filename and (project_dir / project.video_filename).is_file():
            cover_path = generate_clip_cover_jpg(project_dir / project.video_filename, clip, tmp_dir / "cover.jpg")

        # 3. Multi-platform captions
        platform_copy = getattr(clip, "platform_copy", None)
        tags = [t if t.startswith("#") else f"#{t}" for t in (clip.hashtags or []) if t.strip()]
        hook = (clip.hook_text or clip.title or "").strip()
        base_caption = (clip.social_caption or hook).strip()
        credit = (clip.source_credit or "").strip()

        tiktok_txt = _extract_platform_text(platform_copy, "tiktok")
        if not tiktok_txt:
            tt_lines = [base_caption]
            if credit:
                tt_lines.append(credit)
            tt_tags = tags[:5] if tags else ["#podcast", "#clips", "#fyp"]
            tt_lines.append(" ".join(tt_tags))
            tiktok_txt = "\n\n".join(p for p in tt_lines if p)

        reels_txt = _extract_platform_text(platform_copy, "reels")
        if not reels_txt:
            rl_lines = [hook] if (hook and hook != base_caption) else []
            rl_lines.append(base_caption)
            if credit:
                rl_lines.append(credit)
            rl_tags = tags[:12] if tags else ["#reels", "#podcastclips", "#insights"]
            rl_lines.append(" ".join(rl_tags))
            reels_txt = "\n\n".join(p for p in rl_lines if p)

        shorts_txt = _extract_platform_text(platform_copy, "shorts")
        if not shorts_txt:
            yt_title = (hook or clip.title or "Podcast Highlight").strip()[:95]
            sh_tags = list(dict.fromkeys(["#Shorts", *tags[:8]]))
            sh_lines = [f"Title: {yt_title}", "", base_caption]
            if credit:
                sh_lines.extend(["", credit])
            sh_lines.extend(["", " ".join(sh_tags)])
            shorts_txt = "\n".join(sh_lines).strip()

        with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if clip.render_output:
                vid_path = project_dir / clip.render_output
                if vid_path.is_file():
                    zf.write(vid_path, arcname="video.mp4", compress_type=zipfile.ZIP_STORED)
            if cover_path and cover_path.is_file():
                zf.write(cover_path, arcname="cover.jpg", compress_type=zipfile.ZIP_STORED)
            zf.write(srt_path, arcname="subtitles.srt")
            zf.writestr("caption_tiktok.txt", tiktok_txt + "\n")
            zf.writestr("caption_reels.txt", reels_txt + "\n")
            zf.writestr("caption_shorts.txt", shorts_txt + "\n")

        return dest_zip
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

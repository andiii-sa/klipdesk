from __future__ import annotations

import functools
import os
import re
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

# Contextual Indonesian & English keyword-to-emoji rules for viral podcast captions.
# Ordered by priority when multiple keywords appear in the same phrase.
EMOJI_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 1. Money, business & wealth
    (
        "💰",
        (
            "uang",
            "duit",
            "cuan",
            "gaji",
            "bisnis",
            "profit",
            "omzet",
            "investasi",
            "invest",
            "saham",
            "kaya",
            "sultan",
            "modal",
            "rupiah",
            "dollar",
            "dolar",
            "money",
            "cash",
            "rich",
            "wealth",
            "income",
            "revenue",
            "salary",
            "business",
            "crypto",
            "bitcoin",
            "funding",
        ),
    ),
    # 2. Viral, fire & hype
    (
        "🔥",
        (
            "viral",
            "panas",
            "gila",
            "parah",
            "edan",
            "meledak",
            "pecah",
            "mantul",
            "fire",
            "hot",
            "insane",
            "crazy",
            "lit",
            "trending",
            "hype",
            "banger",
            "savage",
        ),
    ),
    # 3. Warning, mistake & danger
    (
        "⚠️",
        (
            "red flag",
            "hati-hati",
            "hati hati",
            "bahaya",
            "jangan",
            "salah",
            "jebakan",
            "fatal",
            "waspada",
            "risiko",
            "resiko",
            "larangan",
            "warning",
            "danger",
            "dangerous",
            "wrong",
            "mistake",
            "mistakes",
            "risk",
            "trap",
            "avoid",
            "stop",
            "alert",
        ),
    ),
    # 4. Emergency / breaking
    (
        "🚨",
        (
            "darurat",
            "kritis",
            "gawat",
            "breaking",
            "emergency",
            "urgent",
            "critical",
            "siren",
        ),
    ),
    # 5. Mind-blown / shock
    (
        "🤯",
        (
            "mind blown",
            "plot twist",
            "bikin kaget",
            "kaget",
            "shock",
            "syok",
            "serius",
            "gokil",
            "takjub",
            "mustahil",
            "wow",
            "shocked",
            "shocking",
            "mindblowing",
            "unbelievable",
            "speechless",
            "whoa",
            "omg",
        ),
    ),
    # 6. Brain, AI & strategy
    (
        "🧠",
        (
            "ide",
            "otak",
            "ai",
            "strategi",
            "pintar",
            "cerdas",
            "mikir",
            "pikiran",
            "logika",
            "mindset",
            "psikologi",
            "brain",
            "smart",
            "strategy",
            "idea",
            "ideas",
            "think",
            "thinking",
            "logic",
            "genius",
            "intelligence",
        ),
    ),
    # 7. Secret, insight & tips
    (
        "💡",
        (
            "rahasia",
            "fakta",
            "kunci",
            "tips",
            "trik",
            "solusi",
            "insight",
            "hack",
            "pelajaran",
            "secret",
            "secrets",
            "fact",
            "facts",
            "key",
            "tip",
            "trick",
            "solution",
            "lesson",
            "breakthrough",
            "eureka",
        ),
    ),
    # 8. Laughter & humor
    (
        "😂",
        (
            "tawa",
            "ketawa",
            "lucu",
            "ngakak",
            "kocak",
            "haha",
            "hahaha",
            "wkwk",
            "wkwkwk",
            "lawak",
            "canda",
            "bercanda",
            "komedi",
            "funny",
            "laugh",
            "laughing",
            "hilarious",
            "joke",
            "comedy",
            "lmao",
            "lol",
        ),
    ),
    # 9. Target, success & goals
    (
        "🎯",
        (
            "sukses",
            "menang",
            "juara",
            "target",
            "tujuan",
            "fokus",
            "gol",
            "prestasi",
            "pencapaian",
            "konsisten",
            "success",
            "win",
            "winning",
            "winner",
            "goal",
            "goals",
            "focus",
            "achieve",
            "achievement",
            "mission",
        ),
    ),
    # 10. Speed, energy & power
    (
        "⚡",
        (
            "cepat",
            "kilat",
            "energi",
            "power",
            "instan",
            "ngebut",
            "produktif",
            "semangat",
            "fast",
            "quick",
            "speed",
            "energy",
            "instant",
            "boost",
            "turbo",
            "electric",
            "momentum",
        ),
    ),
    # 11. Rocket / startup / launch
    (
        "🚀",
        (
            "roket",
            "melesat",
            "startup",
            "launch",
            "peluncuran",
            "akselerasi",
            "ekspansi",
            "rocket",
            "skyrocket",
            "scaleup",
            "accelerate",
            "liftoff",
        ),
    ),
    # 12. Growth / upward trend
    (
        "📈",
        (
            "naik daun",
            "naik",
            "tumbuh",
            "pertumbuhan",
            "meroket",
            "meningkat",
            "berkembang",
            "untung",
            "scaling",
            "scale",
            "growth",
            "grow",
            "growing",
            "rising",
            "surge",
            "spike",
            "stonks",
            "upgrade",
        ),
    ),
    # 13. Crash / loss / drop
    (
        "📉",
        (
            "turun",
            "rugi",
            "jatuh",
            "anjlok",
            "bangkrut",
            "krisis",
            "resesi",
            "gagal",
            "kalah",
            "loss",
            "drop",
            "crash",
            "bankrupt",
            "recession",
            "decline",
            "fail",
            "failure",
            "slump",
        ),
    ),
    # 14. Heartbreak / sadness
    (
        "💔",
        (
            "patah hati",
            "sakit hati",
            "sedih",
            "galau",
            "kecewa",
            "putus",
            "luka",
            "trauma",
            "nangis",
            "menangis",
            "heartbreak",
            "heartbroken",
            "sad",
            "pain",
            "hurt",
            "breakup",
            "cry",
            "crying",
            "grief",
        ),
    ),
    # 15. Love & family
    (
        "❤️",
        (
            "cinta",
            "sayang",
            "hati",
            "peduli",
            "keluarga",
            "pasangan",
            "tulus",
            "nikah",
            "pernikahan",
            "romantis",
            "love",
            "heart",
            "care",
            "family",
            "relationship",
            "marriage",
            "passion",
            "grateful",
            "gratitude",
        ),
    ),
    # 16. Podcast / mic / voice
    (
        "🎙️",
        (
            "podcast",
            "ngobrol",
            "obrolan",
            "suara",
            "mic",
            "mikrofon",
            "wawancara",
            "interview",
            "episode",
            "host",
            "speaker",
            "audio",
            "voice",
            "studio",
        ),
    ),
    # 17. Time / urgency
    (
        "⏱️",
        (
            "waktu",
            "jam",
            "menit",
            "detik",
            "telat",
            "terlambat",
            "deadline",
            "buru-buru",
            "sibuk",
            "time",
            "clock",
            "late",
            "hurry",
            "schedule",
            "hours",
            "minutes",
        ),
    ),
    # 18. Praise / agreement / gratitude
    (
        "🙌",
        (
            "terima kasih",
            "luar biasa",
            "mantap",
            "bagus",
            "setuju",
            "hebat",
            "makasih",
            "syukur",
            "berkah",
            "alhamdulillah",
            "yes",
            "awesome",
            "amazing",
            "great",
            "agree",
            "bravo",
            "kudos",
            "thanks",
            "congrats",
            "congratulations",
        ),
    ),
    # 19. Anger / toxic
    (
        "😡",
        (
            "marah",
            "emosi",
            "kesel",
            "kesal",
            "benci",
            "toxic",
            "toksik",
            "geram",
            "muak",
            "angry",
            "mad",
            "furious",
            "hate",
            "rage",
            "annoyed",
            "frustrated",
        ),
    ),
    # 20. Reveal / watch closely
    (
        "👀",
        (
            "rahasia umum",
            "lihat",
            "liat",
            "cek",
            "perhatikan",
            "ternyata",
            "ketahuan",
            "bocor",
            "look",
            "watch",
            "notice",
            "eyes",
            "reveal",
            "exposed",
            "caught",
        ),
    ),
    # 21. Trophy / best / champion
    (
        "🏆",
        (
            "nomor satu",
            "juara satu",
            "piala",
            "penghargaan",
            "terbaik",
            "rekor",
            "legendaris",
            "trophy",
            "award",
            "champion",
            "best",
            "legend",
            "goat",
            "record",
            "victory",
        ),
    ),
    # 22. Strength / discipline / hustle
    (
        "💪",
        (
            "kerja keras",
            "kuat",
            "mental",
            "disiplin",
            "latihan",
            "olahraga",
            "gym",
            "sehat",
            "berjuang",
            "perjuangan",
            "strong",
            "strength",
            "discipline",
            "hustle",
            "grind",
            "workout",
            "fitness",
            "resilient",
        ),
    ),
    # 23. Books, learning & research
    (
        "📚",
        (
            "buku",
            "baca",
            "membaca",
            "riset",
            "penelitian",
            "studi",
            "sekolah",
            "kuliah",
            "kampus",
            "guru",
            "dosen",
            "belajar",
            "ilmu",
            "edukasi",
            "book",
            "books",
            "read",
            "reading",
            "study",
            "research",
            "university",
            "learn",
            "learning",
        ),
    ),
    # 24. Tech, software & coding
    (
        "💻",
        (
            "coding",
            "kode",
            "software",
            "aplikasi",
            "teknologi",
            "tech",
            "laptop",
            "komputer",
            "digital",
            "internet",
            "website",
            "developer",
            "programmer",
            "engineer",
            "saas",
            "code",
            "app",
        ),
    ),
    # 25. Social media & mobile
    (
        "📱",
        (
            "hp",
            "hape",
            "ponsel",
            "sosmed",
            "tiktok",
            "instagram",
            "youtube",
            "konten",
            "algoritma",
            "followers",
            "phone",
            "smartphone",
            "social",
            "content",
            "algorithm",
            "reels",
            "shorts",
        ),
    ),
    # 26. Partnership & teamwork
    (
        "🤝",
        (
            "kerja sama",
            "kolaborasi",
            "partner",
            "tim",
            "relasi",
            "koneksi",
            "jaringan",
            "deal",
            "sepakat",
            "partnership",
            "collaborate",
            "collaboration",
            "team",
            "network",
            "networking",
            "handshake",
            "trust",
        ),
    ),
    # 27. Data & analytics
    (
        "📊",
        (
            "data",
            "statistik",
            "angka",
            "persen",
            "survei",
            "laporan",
            "grafik",
            "analisis",
            "analitik",
            "stats",
            "statistics",
            "numbers",
            "percent",
            "survey",
            "report",
            "analytics",
            "metrics",
        ),
    ),
    # 28. Security & privacy
    (
        "🔒",
        (
            "aman",
            "keamanan",
            "privasi",
            "lindungi",
            "proteksi",
            "password",
            "security",
            "privacy",
            "safe",
            "lock",
            "locked",
            "protect",
        ),
    ),
    # 29. Freedom / unlock
    (
        "🔓",
        (
            "terbuka",
            "bebas",
            "kebebasan",
            "merdeka",
            "unlock",
            "freedom",
            "liberate",
        ),
    ),
    # 30. Controversy / scandal / drama
    (
        "💣",
        (
            "bom",
            "kontroversi",
            "skandal",
            "drama",
            "bomb",
            "explode",
            "controversy",
            "scandal",
            "explosive",
        ),
    ),
    # 31. Fake / acting / hypocrisy
    (
        "🎭",
        (
            "pura-pura",
            "pura pura",
            "palsu",
            "akting",
            "topeng",
            "munafik",
            "fake",
            "pretend",
            "acting",
            "mask",
            "persona",
            "hypocrite",
        ),
    ),
    # 32. Law, fairness & contracts
    (
        "⚖️",
        (
            "adil",
            "keadilan",
            "hukum",
            "aturan",
            "pajak",
            "kontrak",
            "seimbang",
            "balance",
            "law",
            "legal",
            "justice",
            "fair",
            "rule",
            "rules",
            "tax",
            "contract",
        ),
    ),
    # 33. Health & medical
    (
        "🏥",
        (
            "rumah sakit",
            "dokter",
            "kesehatan",
            "obat",
            "terapi",
            "medis",
            "doctor",
            "hospital",
            "health",
            "medical",
            "medicine",
            "therapy",
            "clinic",
        ),
    ),
    # 34. Rare, premium & valuable
    (
        "💎",
        (
            "langka",
            "berharga",
            "kualitas",
            "premium",
            "emas",
            "berlian",
            "aset",
            "rare",
            "valuable",
            "diamond",
            "gem",
            "gold",
            "luxury",
            "quality",
        ),
    ),
    # 35. Career, vision & direction
    (
        "🧭",
        (
            "arah",
            "kompas",
            "visi",
            "misi",
            "perjalanan",
            "karier",
            "karir",
            "direction",
            "compass",
            "vision",
            "path",
            "career",
            "journey",
            "guide",
        ),
    ),
    # 36. World & global
    (
        "🌍",
        (
            "dunia",
            "global",
            "negara",
            "indonesia",
            "internasional",
            "bumi",
            "world",
            "earth",
            "international",
            "country",
            "planet",
        ),
    ),
    # 37. Travel & flights
    (
        "✈️",
        (
            "keluar negeri",
            "jalan-jalan",
            "jalan jalan",
            "pesawat",
            "liburan",
            "terbang",
            "flight",
            "travel",
            "trip",
            "vacation",
            "airport",
            "abroad",
        ),
    ),
    # 38. Coffee & morning routine
    (
        "☕",
        (
            "kopi",
            "ngopi",
            "kafe",
            "pagi",
            "begadang",
            "coffee",
            "espresso",
            "latte",
            "cafe",
            "morning",
            "caffeine",
        ),
    ),
    # 39. Film, camera & editing
    (
        "🎬",
        (
            "film",
            "video",
            "kamera",
            "syuting",
            "editing",
            "sutradara",
            "sinema",
            "movie",
            "cinema",
            "camera",
            "director",
        ),
    ),
    # 40. Music & audio rhythm
    (
        "🎵",
        (
            "musik",
            "lagu",
            "nyanyi",
            "konser",
            "nada",
            "irama",
            "music",
            "song",
            "sing",
            "concert",
            "rhythm",
            "melody",
        ),
    ),
    # 41. Magic, sparkle & inspiration
    (
        "✨",
        (
            "ajaib",
            "spesial",
            "bersinar",
            "magis",
            "inspirasi",
            "indah",
            "magic",
            "magical",
            "sparkle",
            "shine",
            "inspire",
            "inspiring",
            "special",
            "glow",
        ),
    ),
    # 42. Fear, chills & intense
    (
        "🥶",
        (
            "dingin",
            "beku",
            "merinding",
            "serem",
            "ngeri",
            "takut",
            "cold",
            "freeze",
            "chilling",
            "scary",
            "goosebumps",
        ),
    ),
    # 43. Sleep, fatigue & burnout
    (
        "😴",
        (
            "tidur",
            "ngantuk",
            "bosan",
            "capek",
            "lelah",
            "istirahat",
            "burnout",
            "sleep",
            "tired",
            "bored",
            "boring",
            "exhausted",
            "rest",
            "nap",
        ),
    ),
)

# Flat keyword -> emoji mapping exported for inspection / customization.
EMOJI_KEYWORD_MAP: dict[str, str] = {}
_PHRASE_RULES: list[tuple[str, str]] = []
_WORD_TO_EMOJI: dict[str, tuple[int, str]] = {}

for _priority, (_emoji_char, _keywords) in enumerate(EMOJI_RULES):
    for _kw in _keywords:
        _norm_kw = _kw.strip().lower()
        if not _norm_kw:
            continue
        EMOJI_KEYWORD_MAP.setdefault(_norm_kw, _emoji_char)
        if " " in _norm_kw or "-" in _norm_kw:
            _PHRASE_RULES.append((_norm_kw, _emoji_char))
        else:
            _WORD_TO_EMOJI.setdefault(_norm_kw, (_priority, _emoji_char))

_TOKEN_RE = re.compile(r"[a-z0-9']+")
_WHITESPACE_RE = re.compile(r"\s+")

_EMOJI_FONT_CANDIDATES: tuple[str, ...] = (
    "/System/Library/Fonts/Apple Color Emoji.ttc",
    "/Library/Fonts/Apple Color Emoji.ttc",
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/usr/share/fonts/opentype/noto/NotoColorEmoji.ttf",
    "C:/Windows/Fonts/seguiemj.ttf",
)

# Valid sbix bitmap strike sizes for Apple Color Emoji.ttc on macOS (plus Noto/Segoe fallback).
_STRIKE_SIZES: tuple[int, ...] = (137, 96, 64, 48, 160, 32)


def pick_contextual_emoji(text: str) -> Optional[str]:
    """Return at most 1 contextually relevant emoji for a caption phrase (ID & EN)."""
    if not text or not isinstance(text, str):
        return None

    normalized = _WHITESPACE_RE.sub(" ", text.strip().lower())
    if not normalized:
        return None

    # 1. Multi-word / hyphenated phrases take precedence for precision.
    padded = f" {normalized} "
    for phrase, emoji in _PHRASE_RULES:
        if f" {phrase} " in padded or re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", normalized):
            return emoji

    # 2. Word-token match: pick highest-priority matched keyword (never spam multiple).
    tokens = _TOKEN_RE.findall(normalized)
    if not tokens:
        return None

    best_priority: Optional[int] = None
    best_emoji: Optional[str] = None
    for tok in tokens:
        match = _WORD_TO_EMOJI.get(tok)
        if match is None:
            continue
        prio, emoji = match
        if best_priority is None or prio < best_priority:
            best_priority = prio
            best_emoji = emoji

    return best_emoji


def _load_emoji_font(preferred_min_size: int) -> Optional[tuple[ImageFont.FreeTypeFont, int]]:
    """Load system color emoji font at a valid bitmap strike size."""
    env_font = os.getenv("KLIPDESK_EMOJI_FONT", "").strip()
    candidates = [env_font] if env_font else []
    candidates.extend(_EMOJI_FONT_CANDIDATES)

    # Order strike sizes so we pick the smallest strike >= preferred_min_size first,
    # falling back to largest available strikes for crisp LANCZOS downscaling.
    ordered_strikes = [s for s in _STRIKE_SIZES if s >= preferred_min_size] + [
        s for s in _STRIKE_SIZES if s < preferred_min_size
    ]
    # Deduplicate preserving order
    seen: set[int] = set()
    strikes: list[int] = []
    for s in ordered_strikes:
        if s not in seen:
            seen.add(s)
            strikes.append(s)

    for font_path in candidates:
        if not font_path or not Path(font_path).is_file():
            continue
        for strike in strikes:
            try:
                font = ImageFont.truetype(font_path, size=strike)
                return font, strike
            except Exception:
                continue
    return None


def _render_fallback_badge(emoji: str, size_px: int) -> Image.Image:
    """Broadcast-style circular accent badge fallback if color emoji font rendering fails."""
    # Render at 2x and downsample for clean anti-aliased edges
    ss = max(32, size_px * 2)
    img = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Deterministic warm broadcast palette tint per emoji
    palette = (
        (232, 106, 51, 255),  # KlipDesk coral
        (245, 183, 59, 255),  # Broadcast amber
        (56, 189, 248, 255),  # Cyan highlight
        (52, 211, 153, 255),  # Emerald
        (244, 114, 182, 255),  # Rose
    )
    fill = palette[sum(ord(ch) for ch in emoji) % len(palette)]

    pad = max(2, ss // 14)
    # Soft outer shadow
    draw.ellipse((pad, pad + max(1, ss // 24), ss - pad, ss - pad + max(1, ss // 24)), fill=(0, 0, 0, 95))
    # Main badge body
    draw.ellipse((pad, pad, ss - pad, ss - pad), fill=fill, outline=(255, 255, 255, 235), width=max(2, ss // 22))
    # Inner broadcast spark/diamond
    cx = ss / 2.0
    cy = ss / 2.0
    r_outer = ss * 0.24
    r_inner = ss * 0.09
    star_pts = [
        (cx, cy - r_outer),
        (cx + r_inner, cy - r_inner),
        (cx + r_outer, cy),
        (cx + r_inner, cy + r_inner),
        (cx, cy + r_outer),
        (cx - r_inner, cy + r_inner),
        (cx - r_outer, cy),
        (cx - r_inner, cy - r_inner),
    ]
    draw.polygon(star_pts, fill=(255, 255, 255, 245))

    return img.resize((size_px, size_px), Image.Resampling.LANCZOS)


@functools.lru_cache(maxsize=256)
def _render_emoji_rgba_cached(emoji: str, size_px: int) -> Image.Image:
    loaded = _load_emoji_font(size_px)
    if loaded is not None:
        font, strike = loaded
        canvas_dim = max(strike * 2, 128)
        canvas = Image.new("RGBA", (canvas_dim, canvas_dim), (0, 0, 0, 0))
        draw = ImageDraw.Draw(canvas)
        anchor_xy = (canvas_dim // 4, canvas_dim // 4)
        try:
            draw.text(anchor_xy, emoji, font=font, embedded_color=True)
            bbox = canvas.getbbox()
            if bbox is not None:
                cropped = canvas.crop(bbox)
                cw, ch = cropped.size
                if cw > 0 and ch > 0:
                    # Place centered inside a square with a subtle safe margin (~4%)
                    side = max(cw, ch)
                    margin = max(2, int(round(side * 0.04)))
                    sq_dim = side + margin * 2
                    sq = Image.new("RGBA", (sq_dim, sq_dim), (0, 0, 0, 0))
                    ox = (sq_dim - cw) // 2
                    oy = (sq_dim - ch) // 2
                    sq.alpha_composite(cropped, (ox, oy))
                    return sq.resize((size_px, size_px), Image.Resampling.LANCZOS)
        except Exception:
            pass

    return _render_fallback_badge(emoji, size_px)


def render_emoji_rgba(emoji: str, size_px: int = 56) -> Optional[Image.Image]:
    """Render an emoji into a crisp RGBA Pillow Image of size (size_px, size_px)."""
    if not emoji or not isinstance(emoji, str) or not emoji.strip():
        return None
    target_size = max(8, int(size_px))
    return _render_emoji_rgba_cached(emoji.strip(), target_size).copy()

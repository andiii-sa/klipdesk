from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from app.models import AppSettings

ROOT_DIR = Path(__file__).resolve().parents[2]
_env_data_dir = os.getenv("KLIPDESK_DATA_DIR", "").strip()
DATA_DIR = Path(_env_data_dir).expanduser().resolve() if _env_data_dir else (ROOT_DIR / "data")
PROJECTS_DIR = DATA_DIR / "projects"
WATERMARKS_DIR = DATA_DIR / "watermarks"
BGM_DIR = DATA_DIR / "bgm"
FONTS_DIR = DATA_DIR / "fonts"
BUMPERS_DIR = DATA_DIR / "bumpers"
DB_PATH = DATA_DIR / "klipdesk.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
BRAND_KITS_PATH = DATA_DIR / "brand_kits.json"
OAUTH_TOKENS_PATH = DATA_DIR / "oauth_tokens.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
WATERMARKS_DIR.mkdir(parents=True, exist_ok=True)
BGM_DIR.mkdir(parents=True, exist_ok=True)
FONTS_DIR.mkdir(parents=True, exist_ok=True)
BUMPERS_DIR.mkdir(parents=True, exist_ok=True)


def _resolve_binary(env_var: str, fallback_name: str) -> str:
    env_val = os.getenv(env_var, "").strip()
    if env_val:
        candidate = Path(env_val).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(fallback_name) or fallback_name


def get_ffmpeg_bin() -> str:
    return _resolve_binary("KLIPDESK_FFMPEG_BIN", "ffmpeg")


def get_ffprobe_bin() -> str:
    return _resolve_binary("KLIPDESK_FFPROBE_BIN", "ffprobe")


FFMPEG_BIN = get_ffmpeg_bin()
FFPROBE_BIN = get_ffprobe_bin()


def load_settings() -> AppSettings:
    data: dict = {}
    if SETTINGS_PATH.exists():
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}

    # Allow env fallbacks if not set in local settings.json
    if not data.get("gemini_api_key") and os.getenv("GEMINI_API_KEY"):
        data["gemini_api_key"] = os.getenv("GEMINI_API_KEY", "")
    if not data.get("openai_api_key") and os.getenv("OPENAI_API_KEY"):
        data["openai_api_key"] = os.getenv("OPENAI_API_KEY", "")
    if not data.get("anthropic_api_key") and os.getenv("ANTHROPIC_API_KEY"):
        data["anthropic_api_key"] = os.getenv("ANTHROPIC_API_KEY", "")
    if not data.get("pexels_api_key") and os.getenv("PEXELS_API_KEY"):
        data["pexels_api_key"] = os.getenv("PEXELS_API_KEY", "")
    if not data.get("pixabay_api_key") and os.getenv("PIXABAY_API_KEY"):
        data["pixabay_api_key"] = os.getenv("PIXABAY_API_KEY", "")

    return AppSettings(**data)


def save_settings(settings: AppSettings) -> AppSettings:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_PATH.with_suffix(".tmp")
    tmp.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_PATH)
    return settings

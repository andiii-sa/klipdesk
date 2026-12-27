from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from app.config import DATA_DIR
from app.models import AppSettings, BrollCue
from app.services.llm import ANSI_ESCAPE_RE, resolve_agy_binary

_STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "and", "or",
    "cinematic", "vertical", "editorial", "shot", "photorealistic", "moody",
    "lighting", "shallow", "depth", "field", "no", "text", "watermarks", "high",
    "contrast", "visual", "frame", "camera", "angle", "close", "up", "dramatic",
}


def _derive_stock_query_from_prompt(prompt: str) -> str:
    tokens = re.findall(r"[a-zA-Z]{3,}", prompt.lower())
    keywords: list[str] = []
    for tok in tokens:
        if tok in _STOPWORDS:
            continue
        if tok not in keywords:
            keywords.append(tok)
        if len(keywords) >= 3:
            break
    return " ".join(keywords) if keywords else "cinematic studio"


def _orientation_matches(width: int, height: int, aspect_ratio: str) -> bool:
    if width <= 0 or height <= 0:
        return False
    if aspect_ratio == "9:16":
        return height > width
    if aspect_ratio == "16:9":
        return width > height
    return abs(width - height) <= max(width, height) * 0.25


async def _download_mp4_atomic(client: httpx.AsyncClient, url: str, dest_mp4: Path) -> Path:
    dest_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest_mp4.with_suffix(".mp4.tmp")
    try:
        async with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                raise RuntimeError(f"Gagal mengunduh file stock video (HTTP {resp.status_code}).")
            chunks: list[bytes] = []
            async for chunk in resp.aiter_bytes(chunk_size=128 * 1024):
                if chunk:
                    chunks.append(chunk)
        data = b"".join(chunks)
        if len(data) < 1024:
            raise RuntimeError("File stock video hasil unduhan kosong atau tidak valid.")
        await asyncio.to_thread(tmp.write_bytes, data)
        await asyncio.to_thread(tmp.replace, dest_mp4)
        return dest_mp4
    finally:
        if tmp.exists():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


async def _fetch_pexels_stock_video(
    api_key: str,
    query: str,
    aspect_ratio: str,
    dest_mp4: Path,
) -> Path:
    key = api_key.strip()
    if not key:
        raise ValueError("Pexels API key belum diisi di Settings.")
    clean_query = query.strip() or "cinematic studio"
    orientation = (
        "portrait" if aspect_ratio == "9:16"
        else ("landscape" if aspect_ratio == "16:9" else "square")
    )

    headers = {"Authorization": key}
    params = {
        "query": clean_query,
        "orientation": orientation,
        "per_page": 8,
        "size": "medium",
    }
    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        resp = await client.get("https://api.pexels.com/videos/search", headers=headers, params=params)
        if resp.status_code >= 400:
            raise RuntimeError(f"Pexels API error ({resp.status_code}): {resp.text[:300]}")
        payload = resp.json()
        videos = payload.get("videos") or []
        if not videos:
            raise RuntimeError(f"Pexels tidak menemukan stock video untuk query '{clean_query}'.")

        best_url: str = ""
        best_score = -1e9
        for vid in videos:
            for vf in vid.get("video_files") or []:
                link = str(vf.get("link") or "").strip()
                ftype = str(vf.get("file_type") or "").lower()
                if not link or ("mp4" not in ftype and not link.lower().endswith(".mp4")):
                    continue
                w = int(vf.get("width") or 0)
                h = int(vf.get("height") or 0)
                short_side = min(w, h)
                score = 0.0
                if _orientation_matches(w, h, aspect_ratio):
                    score += 100.0
                if 720 <= short_side <= 1080:
                    score += 50.0
                elif 480 <= short_side < 720:
                    score += 25.0
                elif short_side > 1080:
                    score += 15.0  # avoid oversized 4K if 1080p exists
                if str(vf.get("quality") or "").lower() == "hd":
                    score += 10.0
                if score > best_score:
                    best_score = score
                    best_url = link

        if not best_url:
            raise RuntimeError(f"Pexels tidak mengembalikan file MP4 yang valid untuk '{clean_query}'.")
        return await _download_mp4_atomic(client, best_url, dest_mp4)


async def _fetch_pixabay_stock_video(
    api_key: str,
    query: str,
    aspect_ratio: str,
    dest_mp4: Path,
) -> Path:
    key = api_key.strip()
    if not key:
        raise ValueError("Pixabay API key belum diisi di Settings.")
    clean_query = query.strip() or "cinematic studio"

    params = {
        "key": key,
        "q": clean_query,
        "per_page": 10,
        "safesearch": "true",
    }
    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        resp = await client.get("https://pixabay.com/api/videos/", params=params)
        if resp.status_code >= 400:
            raise RuntimeError(f"Pixabay API error ({resp.status_code}): {resp.text[:300]}")
        payload = resp.json()
        hits = payload.get("hits") or []
        if not hits:
            raise RuntimeError(f"Pixabay tidak menemukan stock video untuk query '{clean_query}'.")

        best_url = ""
        best_score = -1e9
        for hit in hits:
            vids: dict[str, Any] = hit.get("videos") or {}
            for tier, tier_bonus in (("medium", 35.0), ("large", 30.0), ("small", 15.0), ("tiny", 5.0)):
                entry = vids.get(tier)
                if not isinstance(entry, dict):
                    continue
                url = str(entry.get("url") or "").strip()
                if not url:
                    continue
                w = int(entry.get("width") or 0)
                h = int(entry.get("height") or 0)
                score = tier_bonus
                if _orientation_matches(w, h, aspect_ratio):
                    score += 100.0
                if score > best_score:
                    best_score = score
                    best_url = url

        if not best_url:
            raise RuntimeError(f"Pixabay tidak mengembalikan URL MP4 yang valid untuk '{clean_query}'.")
        return await _download_mp4_atomic(client, best_url, dest_mp4)


def _find_generated_image_in_agy_brain(
    candidate_paths: list[str],
    started_at: float,
) -> Path | None:
    # 1. Exact path match
    for raw in candidate_paths:
        p = Path(raw)
        if p.is_file():
            return p

    brain_root = Path.home() / ".gemini" / "antigravity-cli" / "brain"
    if not brain_root.exists():
        return None

    # 2. Exact filename match inside any subagent brain directory
    for raw in candidate_paths:
        fname = Path(raw).name
        if not fname:
            continue
        matches = list(brain_root.glob(f"*/{fname}"))
        if matches:
            matches.sort(key=lambda m: m.stat().st_mtime, reverse=True)
            return matches[0]

    # 3. Stem prefix match or newest image generated after this call started
    recent: list[Path] = []
    for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
        for p in brain_root.glob(f"*/{ext}"):
            try:
                if p.stat().st_mtime >= started_at - 2.0:
                    recent.append(p)
            except OSError:
                continue
    if recent:
        recent.sort(key=lambda m: m.stat().st_mtime, reverse=True)
        return recent[0]

    return None


async def _generate_antigravity_cli_image(
    settings: AppSettings,
    prompt: str,
    aspect_ratio: str,
) -> bytes:
    agy_bin = resolve_agy_binary(settings.agy_cli_path)
    if not agy_bin:
        raise ValueError(
            "CLI Antigravity (`agy`) tidak ditemukan untuk generate B-roll. Pastikan `agy` terpasang di ~/.local/bin/agy."
        )

    runner_model = settings.llm_model.strip() if settings.llm_provider == "antigravity_cli" else "gemini-4-hydrogen-medium"
    if not runner_model:
        runner_model = "gemini-4-hydrogen-medium"

    cli_prompt = (
        f"Use your built-in image-generator subagent (Nano Banana) to generate ONE {aspect_ratio} high-contrast "
        f"cinematic editorial visual matching this brief: {prompt}. "
        "Strictly no text, no captions, no watermarks, no logos inside the image. "
        "Wait for the image-generator subagent to finish and copy the EXACT verbatim absolute file path it returns "
        "(do NOT change the UUID folder name). "
        'Then return ONLY valid JSON: {"image_path": "<exact verbatim absolute path returned by image-generator>"}'
    )

    cmd = [
        agy_bin,
        "--model",
        runner_model,
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--output-format",
        "text",
        "--print-timeout",
        "180s",
        f"--print={cli_prompt}",
    ]

    started_at = time.time()
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(DATA_DIR),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_bytes, stderr_bytes = await proc.communicate()
    stdout_text = ANSI_ESCAPE_RE.sub("", stdout_bytes.decode("utf-8", errors="replace")).strip()
    stderr_text = ANSI_ESCAPE_RE.sub("", stderr_bytes.decode("utf-8", errors="replace")).strip()

    if proc.returncode != 0:
        err = stderr_text or stdout_text or f"exit code {proc.returncode}"
        raise RuntimeError(f"Antigravity CLI gagal membuat B-roll: {err[:400]}")

    candidates: list[str] = []
    json_match = re.search(r"\{[^{}]*\"image_path\"[^{}]*\}", stdout_text, re.DOTALL)
    if json_match:
        try:
            parsed = json.loads(json_match.group(0))
            cand = str(parsed.get("image_path") or "").strip()
            if cand:
                candidates.append(cand)
        except Exception:
            pass

    for m in re.finditer(r"(/[^\s\"'`<>]+?\.(?:png|jpg|jpeg|webp))", stdout_text, re.IGNORECASE):
        val = m.group(1)
        if val not in candidates:
            candidates.append(val)

    img_path = await asyncio.to_thread(_find_generated_image_in_agy_brain, candidates, started_at)
    if img_path is None:
        raise RuntimeError(
            f"Antigravity CLI selesai tetapi path gambar hasil generate tidak ditemukan. Output: {stdout_text[:280]}"
        )

    return await asyncio.to_thread(img_path.read_bytes)


async def _generate_gemini_image(
    settings: AppSettings,
    prompt: str,
    aspect_ratio: str,
) -> bytes:
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        raise ValueError("Gemini API key belum diisi di Settings untuk generate B-roll.")

    model = settings.image_model.strip() or "gemini-2.5-flash-image"
    styled_prompt = (
        f"{prompt}. Aspect ratio {aspect_ratio}, high contrast cinematic editorial visual, "
        "clean composition, strictly no text, no watermarks, no logos."
    )

    async with httpx.AsyncClient(timeout=120.0) as client:
        if model.lower().startswith("imagen"):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:predict"
            payload = {
                "instances": [{"prompt": styled_prompt}],
                "parameters": {
                    "sampleCount": 1,
                    "aspectRatio": aspect_ratio,
                },
            }
            resp = await client.post(url, params={"key": api_key}, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini Imagen error ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
            preds = data.get("predictions") or []
            if not preds or not preds[0].get("bytesBase64Encoded"):
                raise RuntimeError("Gemini Imagen tidak mengembalikan data gambar.")
            return base64.b64decode(preds[0]["bytesBase64Encoded"])

        # Gemini native image generation models (e.g. gemini-2.5-flash-image, gemini-2.0-flash-exp-image-generation)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": styled_prompt}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE", "TEXT"],
            },
        }
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini Image error ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()
        for cand in data.get("candidates") or []:
            for part in cand.get("content", {}).get("parts", []):
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    return base64.b64decode(inline["data"])
        raise RuntimeError("Model Gemini tidak mengembalikan output gambar. Pastikan model gambar valid.")


async def _generate_openai_image(
    settings: AppSettings,
    prompt: str,
    aspect_ratio: str,
) -> bytes:
    api_key = settings.openai_api_key.strip()
    if not api_key:
        raise ValueError("OpenAI API key belum diisi di Settings untuk generate B-roll.")

    base_url = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
    model = settings.image_model.strip() or "gpt-image-1"

    if model.startswith("dall-e"):
        size = "1024x1792" if aspect_ratio == "9:16" else ("1792x1024" if aspect_ratio == "16:9" else "1024x1024")
        payload: dict = {
            "model": model,
            "prompt": f"{prompt}. Strictly no text or watermarks.",
            "n": 1,
            "size": size,
            "response_format": "b64_json",
        }
    else:
        size = "1024x1536" if aspect_ratio == "9:16" else ("1536x1024" if aspect_ratio == "16:9" else "1024x1024")
        payload = {
            "model": model,
            "prompt": f"{prompt}. Strictly no text or watermarks.",
            "n": 1,
            "size": size,
        }

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(f"{base_url}/images/generations", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI Image error ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()
        item = (data.get("data") or [{}])[0]
        if item.get("b64_json"):
            return base64.b64decode(item["b64_json"])
        if item.get("url"):
            img_resp = await client.get(item["url"])
            img_resp.raise_for_status()
            return img_resp.content
        raise RuntimeError("OpenAI tidak mengembalikan data gambar.")


def _save_broll_png(raw_bytes: bytes, dest_path: Path) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.open(BytesIO(raw_bytes)).convert("RGB")
    img.save(dest_path, format="PNG", optimize=True)
    return dest_path


async def generate_broll_image(
    settings: AppSettings,
    prompt: str,
    dest_path: Path,
    aspect_ratio: str = "9:16",
) -> Path:
    if settings.image_provider == "antigravity_cli":
        raw_bytes = await _generate_antigravity_cli_image(settings, prompt, aspect_ratio)
    elif settings.image_provider == "gemini":
        raw_bytes = await _generate_gemini_image(settings, prompt, aspect_ratio)
    elif settings.image_provider == "openai":
        raw_bytes = await _generate_openai_image(settings, prompt, aspect_ratio)
    else:
        raise ValueError(f"Image provider tidak didukung: {settings.image_provider}")

    return await asyncio.to_thread(_save_broll_png, raw_bytes, dest_path)


async def generate_broll_asset(
    settings: AppSettings,
    cue: BrollCue,
    dest_dir: Path,
    aspect_ratio: str = "9:16",
    file_prefix: str = "",
) -> tuple[str, str]:
    """Generate or fetch a B-roll asset (HD stock MP4 video or AI editorial PNG image).

    Returns:
        Tuple of `(kind, filename)` where `kind` is `"video"` or `"image"` and
        `filename` is the saved filename inside `dest_dir`.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{file_prefix}_{cue.id}" if file_prefix else f"broll_{cue.id}"

    if cue.source_type == "stock_video":
        query = (cue.stock_query or "").strip() or _derive_stock_query_from_prompt(cue.prompt)
        filename = f"{stem}.mp4"
        dest_mp4 = dest_dir / filename
        pexels_key = settings.pexels_api_key.strip()
        pixabay_key = settings.pixabay_api_key.strip()

        if not pexels_key and not pixabay_key:
            raise ValueError(
                "Isi Pexels API Key atau Pixabay API Key di Settings untuk menggunakan Stock Video B-roll."
            )

        errors: list[str] = []
        if pexels_key:
            try:
                await _fetch_pexels_stock_video(pexels_key, query, aspect_ratio, dest_mp4)
                return "video", filename
            except Exception as exc:
                errors.append(f"Pexels: {exc}")

        if pixabay_key:
            try:
                await _fetch_pixabay_stock_video(pixabay_key, query, aspect_ratio, dest_mp4)
                return "video", filename
            except Exception as exc:
                errors.append(f"Pixabay: {exc}")

        raise RuntimeError("Gagal mengambil stock video B-roll. " + " | ".join(errors))

    filename = f"{stem}.png"
    dest_png = dest_dir / filename
    await generate_broll_image(
        settings=settings,
        prompt=cue.prompt,
        dest_path=dest_png,
        aspect_ratio=aspect_ratio,
    )
    return "image", filename

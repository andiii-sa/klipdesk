from __future__ import annotations

import asyncio
import bisect
from datetime import datetime, timezone
import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Optional

import httpx

from app.config import DATA_DIR
from app.models import (
    AppSettings,
    BrollCue,
    ClipItem,
    ClipStyle,
    ContextBrief,
    RepurposeKit,
    TranscriptSegment,
    TranslatedCaptionLine,
    ViralScoreBreakdown,
)


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

_MAP_REDUCE_DURATION_SEC = 1500.0
_MAP_REDUCE_CHAR_LIMIT = 28_000
_CHUNK_DURATION_SEC = 1080.0  # 18 minutes
_CHUNK_OVERLAP_SEC = 60.0     # 60 seconds overlap


def resolve_agy_binary(custom_path: str = "") -> Optional[str]:
    candidates = [
        custom_path.strip(),
        shutil.which("agy") or "",
        str(Path.home() / ".local" / "bin" / "agy"),
        "/opt/homebrew/bin/agy",
        "/usr/local/bin/agy",
    ]
    for cand in candidates:
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _format_transcript_for_llm(segments: list[TranscriptSegment]) -> str:
    lines: list[str] = []
    for seg in segments:
        if seg.speaker:
            lines.append(f"[{seg.start:.2f}s - {seg.end:.2f}s] [{seg.speaker}] {seg.text}")
        else:
            lines.append(f"[{seg.start:.2f}s - {seg.end:.2f}s] {seg.text}")
    return "\n".join(lines)


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    # Strip markdown fences if present
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def _split_transcript_chunks(
    segments: list[TranscriptSegment],
    chunk_seconds: float = _CHUNK_DURATION_SEC,
    overlap_seconds: float = _CHUNK_OVERLAP_SEC,
) -> list[list[TranscriptSegment]]:
    """Split a long transcript into overlapping time windows (default 18m with 60s overlap)."""
    if not segments:
        return []
    t_start = float(segments[0].start)
    t_end = max(float(s.end) for s in segments)
    if t_end - t_start <= chunk_seconds:
        return [segments]

    step = max(60.0, chunk_seconds - overlap_seconds)
    chunks: list[list[TranscriptSegment]] = []
    cursor = t_start
    while cursor < t_end:
        win_end = cursor + chunk_seconds
        chunk = [s for s in segments if float(s.end) >= cursor and float(s.start) <= win_end]
        if chunk:
            chunks.append(chunk)
        if win_end >= t_end:
            break
        # Merge very short trailing tail (< 120s) into the last chunk to avoid wasted calls
        if (t_end - (cursor + step)) < 120.0:
            tail = [s for s in segments if float(s.end) >= (cursor + step)]
            if tail and chunks:
                existing_ids = {s.id for s in chunks[-1]}
                chunks[-1].extend(s for s in tail if s.id not in existing_ids)
            break
        cursor += step

    return chunks or [segments]


def _build_analysis_prompts(
    title: str,
    duration: float,
    language: str,
    segments: list[TranscriptSegment],
    target_clips: int,
    custom_angle: str = "",
) -> tuple[str, str]:
    system_prompt = (
        "You are an elite short-form video producer, viral content strategist, and broadcast editor. "
        "You read full long-form video transcripts to understand the complete narrative context, "
        "audience psychology, and sharpest self-contained moments for TikTok, Instagram Reels, and YouTube Shorts.\n\n"
        "STRICT OUTPUT RULES:\n"
        "- Return ONLY valid JSON matching the requested schema. No extra commentary.\n"
        "- Preserve the video's primary spoken language for title, summary, viral_reason, hook_text, hook_subtext, "
        "hook_variants, social_caption, platform_copy, and hashtags.\n"
        "- For each clip, generate `hook_variants`: exactly 3 distinct punchy opening hook lines (5-10 words each): "
        "[Contrarian angle, Curiosity Gap angle, Direct Payoff angle].\n"
        "- For each clip, write a ready-to-post `social_caption` (2-4 short punchy lines with a conversation-starter CTA), "
        "a `platform_copy` object with tailored copy for `tiktok`, `reels`, and `shorts`, and 5-8 relevant `hashtags` (each starting with `#`, no spaces).\n"
        "- Write every B-roll image `prompt` in vivid cinematic English optimized for photorealistic/editorial AI image generation "
        "(describe subject, lighting, camera framing, mood, depth of field; explicitly avoid text/watermarks inside the image).\n"
        "- For every B-roll cue, ALSO include `stock_query`: 2-4 simple English keywords for Pexels/Pixabay portrait stock footage search.\n"
        "- Every clip `start_time` and `end_time` MUST align cleanly to real transcript timestamps and stay strictly within video duration.\n"
        "- Prefer clips between 20 and 75 seconds (or shorter if the entire source video is shorter).\n"
        "- Each clip must stand on its own without missing context, open with high tension/curiosity or bold insight, and end on a clean payoff.\n"
        "- For each clip, design 1 to 3 strategic `broll_cues` using `start_offset` and `end_offset` relative to the clip start (e.g. 4.0 to 7.5), "
        "each lasting 2.5 to 5.0 seconds, placed on concrete visual moments or metaphors to spike viewer retention.\n"
        "- Do not use em dash characters in copy."
    )

    transcript_text = _format_transcript_for_llm(segments)
    angle_clause = f"\nAdditional creator focus / angle: {custom_angle}\n" if custom_angle.strip() else ""

    user_prompt = f"""Analyze this video deeply and return the Context Brief plus the top {target_clips} viral short-form clip candidates.

VIDEO METADATA:
- Title: {title}
- Total Duration: {duration:.2f} seconds
- Detected Language: {language}{angle_clause}

FULL TIMESTAMPED TRANSCRIPT:
{transcript_text}

RETURN THIS EXACT JSON STRUCTURE:
{{
  "context_brief": {{
    "core_topic": "1-sentence core thesis of the whole video",
    "summary": "2-3 sentence synthesis of the video's full context and message",
    "target_audience": "who gets the highest value from this content",
    "tone": "speaking style / emotional register",
    "key_themes": ["theme 1", "theme 2", "theme 3"],
    "narrative_arc": "how the discussion progresses from opening to climax"
  }},
  "clips": [
    {{
      "title": "Short punchy internal clip title",
      "start_time": 12.4,
      "end_time": 54.8,
      "viral_score": 91,
      "score_breakdown": {{
        "hook_strength": 94,
        "retention_pacing": 88,
        "emotional_trigger": 90,
        "standalone_clarity": 92
      }},
      "viral_reason": "Concrete explanation citing what is said and why viewers stop scrolling, watch to the end, and share",
      "hook_text": "Punchy 5-10 word visual hook headline for the first 3 seconds",
      "hook_subtext": "2-4 word context tag",
      "hook_variants": [
        "Contrarian hook variant (5-10 words)",
        "Curiosity gap hook variant (5-10 words)",
        "Direct payoff hook variant (5-10 words)"
      ],
      "social_caption": "Ready-to-post TikTok/Reels/Shorts caption (2-3 punchy sentences + light CTA question)",
      "platform_copy": {{
        "tiktok": "Casual punchy TikTok caption with comment-bait question",
        "reels": "Value-focused Instagram Reels caption encouraging saves and shares",
        "shorts": "Tight curiosity-driven YouTube Shorts description line"
      }},
      "hashtags": ["#topikutama", "#relevan1", "#relevan2", "#tips", "#shorts"],
      "broll_cues": [
        {{
          "start_offset": 4.2,
          "end_offset": 8.0,
          "prompt": "Cinematic vertical editorial shot of ..., moody tungsten lighting, shallow depth of field, photorealistic, no text",
          "stock_query": "coffee shop laptop",
          "reason": "Visualizes the key metaphor right when tension rises",
          "motion": "zoom-in",
          "layout": "fullscreen"
        }}
      ]
    }}
  ]
}}

Allowed values:
- broll_cues[].motion: "zoom-in" | "zoom-out" | "pan-left" | "pan-right"
- broll_cues[].layout: "fullscreen" | "pip-top"
"""
    return system_prompt, user_prompt


def _build_map_chunk_prompts(
    title: str,
    total_duration: float,
    language: str,
    chunk_index: int,
    total_chunks: int,
    chunk_segments: list[TranscriptSegment],
    candidates_per_chunk: int = 4,
    custom_angle: str = "",
) -> tuple[str, str]:
    c_start = chunk_segments[0].start
    c_end = chunk_segments[-1].end
    system_prompt = (
        "You are an elite podcast editor running Stage 1 (Chapter Map) of a long-form video analysis pipeline. "
        "Summarize this chapter and extract the top 3-4 self-contained viral short-form clip candidates strictly within this chunk's timestamps.\n\n"
        "STRICT OUTPUT RULES:\n"
        "- Return ONLY valid JSON matching the requested schema. No extra commentary.\n"
        "- Preserve the spoken language for chapter_summary, title, viral_reason, hook_text, hook_subtext, hook_variants, social_caption, platform_copy, and hashtags.\n"
        "- Include 3 `hook_variants` (Contrarian, Curiosity Gap, Direct Payoff), `platform_copy` (`tiktok`, `reels`, `shorts`), "
        "and `stock_query` (2-4 English keywords) on every B-roll cue.\n"
        "- Keep clip start_time/end_time strictly aligned to real timestamps in this chapter (20-75 seconds preferred).\n"
        "- Do not use em dash characters in copy."
    )
    transcript_text = _format_transcript_for_llm(chunk_segments)
    angle_clause = f"\nAdditional creator focus / angle: {custom_angle}\n" if custom_angle.strip() else ""

    user_prompt = f"""Analyze Chapter {chunk_index + 1} of {total_chunks} ({c_start:.1f}s to {c_end:.1f}s) from this long video.

VIDEO METADATA:
- Title: {title}
- Total Video Duration: {total_duration:.2f} seconds
- Chapter Window: {c_start:.2f}s - {c_end:.2f}s
- Detected Language: {language}{angle_clause}

CHAPTER TIMESTAMPED TRANSCRIPT:
{transcript_text}

RETURN THIS EXACT JSON STRUCTURE:
{{
  "chapter_summary": {{
    "window": "{c_start:.0f}s-{c_end:.0f}s",
    "summary": "2-3 sentence summary of key arguments/stories in this chapter",
    "themes": ["theme 1", "theme 2"],
    "tone": "emotional tone in this chapter"
  }},
  "clips": [
    {{
      "title": "Short punchy clip title",
      "start_time": {c_start:.1f},
      "end_time": {min(c_end, c_start + 45.0):.1f},
      "viral_score": 88,
      "score_breakdown": {{
        "hook_strength": 90,
        "retention_pacing": 86,
        "emotional_trigger": 88,
        "standalone_clarity": 89
      }},
      "viral_reason": "Why viewers watch and share this exact moment",
      "hook_text": "Punchy 5-10 word hook headline",
      "hook_subtext": "2-4 word context tag",
      "hook_variants": ["Contrarian hook", "Curiosity gap hook", "Direct payoff hook"],
      "social_caption": "2-3 punchy lines + CTA question",
      "platform_copy": {{
        "tiktok": "TikTok caption",
        "reels": "Instagram Reels caption",
        "shorts": "YouTube Shorts line"
      }},
      "hashtags": ["#tag1", "#tag2", "#tag3", "#tag4", "#tag5"],
      "broll_cues": [
        {{
          "start_offset": 4.0,
          "end_offset": 8.0,
          "prompt": "Cinematic vertical editorial shot ..., photorealistic, no text",
          "stock_query": "podcast studio microphone",
          "reason": "Reinforces key visual metaphor",
          "motion": "zoom-in",
          "layout": "fullscreen"
        }}
      ]
    }}
  ]
}}

Extract up to {candidates_per_chunk} strongest candidate clips from this chapter.
"""
    return system_prompt, user_prompt


def _build_reduce_prompts(
    title: str,
    total_duration: float,
    language: str,
    chapter_summaries: list[dict[str, Any]],
    candidate_clips: list[dict[str, Any]],
    target_clips: int,
    custom_angle: str = "",
) -> tuple[str, str]:
    system_prompt = (
        "You are an elite executive short-form producer running Stage 2 (Global Reduce) of a long-form podcast analysis pipeline. "
        "Synthesize all chapter summaries into ONE coherent global `context_brief`, deduplicate overlapping candidate clips "
        "(especially near chapter boundaries), and rank/select the top global viral clips.\n\n"
        "STRICT OUTPUT RULES:\n"
        "- Return ONLY valid JSON matching the requested schema. No extra commentary.\n"
        "- Preserve the exact spoken language of the video.\n"
        "- Preserve accurate `start_time`, `end_time`, `broll_cues` (with `stock_query`), `hook_variants` (3 variants), and `platform_copy` (`tiktok`, `reels`, `shorts`).\n"
        "- Ensure selected clips do NOT overlap in time and represent diverse high-impact moments across the entire episode.\n"
        "- Do not use em dash characters in copy."
    )
    angle_clause = f"\nAdditional creator focus / angle: {custom_angle}\n" if custom_angle.strip() else ""
    chapters_json = json.dumps(chapter_summaries, ensure_ascii=False, indent=2)
    candidates_json = json.dumps(candidate_clips, ensure_ascii=False, indent=2)

    user_prompt = f"""Synthesize the full episode Context Brief and select the top {target_clips} non-overlapping clips globally.

VIDEO METADATA:
- Title: {title}
- Total Duration: {total_duration:.2f} seconds
- Detected Language: {language}{angle_clause}

CHAPTER SUMMARIES:
{chapters_json}

CANDIDATE CLIPS FROM ALL CHAPTERS:
{candidates_json}

RETURN THIS EXACT JSON STRUCTURE:
{{
  "context_brief": {{
    "core_topic": "1-sentence global core thesis",
    "summary": "2-3 sentence synthesis of the entire video",
    "target_audience": "who gets the highest value",
    "tone": "overall speaking style / emotional register",
    "key_themes": ["theme 1", "theme 2", "theme 3", "theme 4"],
    "narrative_arc": "how the entire discussion unfolds from start to finish"
  }},
  "clips": [
    ... up to {target_clips} best deduplicated clip objects using the exact same clip schema (including hook_variants, platform_copy, and broll_cues[].stock_query) ...
  ]
}}
"""
    return system_prompt, user_prompt


async def _call_gemini_json(settings: AppSettings, system_prompt: str, user_prompt: str) -> str:
    if not settings.gemini_api_key.strip():
        raise ValueError("Gemini API key belum diisi di Settings.")
    model = settings.llm_model.strip() or "gemini-2.5-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.4,
            "responseMimeType": "application/json",
        },
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, params={"key": settings.gemini_api_key.strip()}, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini API error ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError("Gemini tidak mengembalikan kandidat respons.")
    parts = candidates[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


async def _call_openai_json(settings: AppSettings, system_prompt: str, user_prompt: str) -> str:
    if not settings.openai_api_key.strip():
        raise ValueError("OpenAI API key belum diisi di Settings.")
    base_url = (settings.openai_base_url or "https://api.openai.com/v1").rstrip("/")
    model = settings.llm_model.strip() or "gpt-4.1-mini"
    payload = {
        "model": model,
        "temperature": 0.4,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.openai_api_key.strip()}",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI API error ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()
    return data["choices"][0]["message"]["content"]


async def _call_anthropic_json(settings: AppSettings, system_prompt: str, user_prompt: str) -> str:
    if not settings.anthropic_api_key.strip():
        raise ValueError("Anthropic API key belum diisi di Settings.")
    model = settings.llm_model.strip() or "claude-sonnet-4-5"
    payload = {
        "model": model,
        "max_tokens": 8192,
        "temperature": 0.4,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    headers = {
        "x-api-key": settings.anthropic_api_key.strip(),
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"Anthropic API error ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()
    blocks = data.get("content") or []
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


async def _call_antigravity_cli_json(settings: AppSettings, system_prompt: str, user_prompt: str) -> str:
    agy_bin = resolve_agy_binary(settings.agy_cli_path)
    if not agy_bin:
        raise ValueError(
            "CLI Antigravity (`agy`) tidak ditemukan. Pastikan `agy` terpasang di ~/.local/bin/agy atau isi path manual di Settings."
        )

    model = settings.llm_model.strip() or "gemini-4-neon-medium"
    combined_prompt = (
        "IMPORTANT EXECUTION CONSTRAINT: Do NOT call any tools, do NOT read or write files, and do NOT run shell commands. "
        "Answer directly in one turn with ONLY the raw valid JSON object requested below.\n\n"
        f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\n"
        f"TASK:\n{user_prompt}"
    )

    prompt_file: Optional[Path] = None
    cli_prompt = combined_prompt
    if len(combined_prompt.encode("utf-8")) > 100_000:
        tmp_dir = DATA_DIR / "tmp_prompts"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        prompt_file = tmp_dir / f"prompt_{uuid.uuid4().hex[:12]}.txt"
        file_payload = f"SYSTEM INSTRUCTIONS:\n{system_prompt}\n\nTASK:\n{user_prompt}"
        await asyncio.to_thread(prompt_file.write_text, file_payload, "utf-8")
        cli_prompt = (
            f"Read the full instructions and transcript from this exact file path: {prompt_file}\n"
            "Do NOT write or edit any files and do NOT run shell commands. "
            "After reading the file, output ONLY the raw valid JSON object requested inside it."
        )

    cmd = [
        agy_bin,
        "--model",
        model,
        "--disable-slash-commands",
        "--output-format",
        "text",
        "--print-timeout",
        "240s",
        f"--print={cli_prompt}",
    ]

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(DATA_DIR),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
    finally:
        if prompt_file is not None:
            try:
                prompt_file.unlink(missing_ok=True)
            except OSError:
                pass

    stdout_text = ANSI_ESCAPE_RE.sub("", stdout_bytes.decode("utf-8", errors="replace")).strip()
    stderr_text = ANSI_ESCAPE_RE.sub("", stderr_bytes.decode("utf-8", errors="replace")).strip()

    if proc.returncode != 0:
        err_msg = stderr_text or stdout_text or f"exit code {proc.returncode}"
        raise RuntimeError(f"Antigravity CLI (`agy`) gagal: {err_msg[:400]}")
    if not stdout_text:
        raise RuntimeError("Antigravity CLI (`agy`) mengembalikan output kosong.")
    return stdout_text


async def call_llm_json(settings: AppSettings, system_prompt: str, user_prompt: str) -> dict[str, Any]:
    if settings.llm_provider == "antigravity_cli":
        raw = await _call_antigravity_cli_json(settings, system_prompt, user_prompt)
    elif settings.llm_provider == "gemini":
        raw = await _call_gemini_json(settings, system_prompt, user_prompt)
    elif settings.llm_provider == "openai":
        raw = await _call_openai_json(settings, system_prompt, user_prompt)
    elif settings.llm_provider == "anthropic":
        raw = await _call_anthropic_json(settings, system_prompt, user_prompt)
    else:
        raise ValueError(f"Provider LLM tidak dikenal: {settings.llm_provider}")
    return _extract_json_object(raw)


async def test_llm_connection(settings: AppSettings) -> dict[str, str]:
    res = await call_llm_json(
        settings,
        'Return ONLY valid JSON: {"ok": true, "note": "connected"}',
        "Reply with JSON confirming connection.",
    )
    return {
        "provider": settings.llm_provider,
        "model": settings.llm_model,
        "status": "connected" if res.get("ok") else "responded",
    }


def _collect_boundary_timestamps(segments: list[TranscriptSegment]) -> tuple[list[float], list[float]]:
    starts: set[float] = set()
    ends: set[float] = set()
    for seg in segments:
        starts.add(float(seg.start))
        ends.add(float(seg.end))
        for w in seg.words:
            starts.add(float(w.start))
            ends.add(float(w.end))
    return sorted(starts), sorted(ends)


def _snap_to_boundary(ts: float, boundaries: list[float], max_delta: float = 1.5) -> float:
    if not boundaries:
        return ts
    idx = bisect.bisect_left(boundaries, ts)
    candidates: list[float] = []
    if idx < len(boundaries):
        candidates.append(boundaries[idx])
    if idx > 0:
        candidates.append(boundaries[idx - 1])
    best = min(candidates, key=lambda b: abs(b - ts))
    if abs(best - ts) <= max_delta:
        return best
    return ts


def _parse_platform_copy(raw: Any, fallback_caption: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for key in ("tiktok", "reels", "shorts"):
            val = str(raw.get(key) or "").strip()
            if val:
                out[key] = val
    if not out and fallback_caption:
        out = {
            "tiktok": fallback_caption,
            "reels": fallback_caption,
            "shorts": fallback_caption,
        }
    return out


def _parse_hook_variants(raw: Any, fallback_hook: str = "") -> list[str]:
    variants: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            txt = str(item or "").strip()
            if txt and txt not in variants:
                variants.append(txt)
    if not variants and fallback_hook:
        variants.append(fallback_hook)
    return variants[:3]


def _parse_clips_from_items(
    raw_items: list[dict[str, Any]],
    title: str,
    duration: float,
    segments: list[TranscriptSegment],
    source_url: Optional[str] = None,
) -> list[ClipItem]:
    max_dur = max(duration, segments[-1].end if segments else 1.0)
    start_boundaries, end_boundaries = _collect_boundary_timestamps(segments)
    clips: list[ClipItem] = []

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_start = max(0.0, min(float(item.get("start_time", 0.0)), max_dur - 1.0))
        raw_end = max(raw_start + 3.0, min(float(item.get("end_time", raw_start + 30.0)), max_dur))
        snapped_start = max(0.0, min(_snap_to_boundary(raw_start, start_boundaries, 1.5), max_dur - 1.0))
        snapped_end = max(0.0, min(_snap_to_boundary(raw_end, end_boundaries, 1.5), max_dur))
        if snapped_end - snapped_start >= 2.0:
            start_t, end_t = snapped_start, snapped_end
        else:
            start_t, end_t = raw_start, raw_end
        clip_len = end_t - start_t
        if clip_len < 2.0:
            continue

        raw_bd = item.get("score_breakdown") or {}
        breakdown = ViralScoreBreakdown(
            hook_strength=_clamp_score(raw_bd.get("hook_strength", item.get("viral_score", 80))),
            retention_pacing=_clamp_score(raw_bd.get("retention_pacing", item.get("viral_score", 80))),
            emotional_trigger=_clamp_score(raw_bd.get("emotional_trigger", item.get("viral_score", 80))),
            standalone_clarity=_clamp_score(raw_bd.get("standalone_clarity", item.get("viral_score", 80))),
        )

        cues: list[BrollCue] = []
        for raw_cue in item.get("broll_cues") or []:
            if not isinstance(raw_cue, dict):
                continue
            c_start = max(0.5, min(float(raw_cue.get("start_offset", 3.5)), max(0.5, clip_len - 1.5)))
            c_end = max(c_start + 1.5, min(float(raw_cue.get("end_offset", c_start + 3.5)), clip_len - 0.2))
            if c_end - c_start < 1.0:
                continue
            motion = raw_cue.get("motion", "zoom-in")
            if motion not in ("zoom-in", "zoom-out", "pan-left", "pan-right"):
                motion = "zoom-in"
            layout = raw_cue.get("layout", "fullscreen")
            if layout not in ("fullscreen", "pip-top"):
                layout = "fullscreen"
            source_type = raw_cue.get("source_type", "ai_image")
            if source_type not in ("ai_image", "stock_video", "upload"):
                source_type = "ai_image"
            prompt_txt = str(raw_cue.get("prompt") or "").strip()
            if not prompt_txt:
                continue
            stock_query = str(raw_cue.get("stock_query") or "").strip()
            cues.append(
                BrollCue(
                    id=uuid.uuid4().hex[:8],
                    start_offset=round(c_start, 2),
                    end_offset=round(c_end, 2),
                    prompt=prompt_txt,
                    reason=str(raw_cue.get("reason") or ""),
                    motion=motion,
                    layout=layout,
                    source_type=source_type,
                    stock_query=stock_query,
                )
            )

        default_source = f"{title} ({source_url})" if source_url else title
        raw_tags = item.get("hashtags") or []
        clean_tags: list[str] = []
        for tag in raw_tags:
            t = re.sub(r"\s+", "", str(tag).strip())
            if not t:
                continue
            if not t.startswith("#"):
                t = f"#{t}"
            if t not in clean_tags:
                clean_tags.append(t)

        hook_text = str(item.get("hook_text") or "").strip()
        social_caption = str(item.get("social_caption") or "").strip()
        hook_variants = _parse_hook_variants(item.get("hook_variants"), fallback_hook=hook_text)
        platform_copy = _parse_platform_copy(item.get("platform_copy"), fallback_caption=social_caption)

        clips.append(
            ClipItem(
                id=uuid.uuid4().hex[:8],
                title=str(item.get("title") or f"Klip #{len(clips) + 1}"),
                start_time=round(start_t, 2),
                end_time=round(end_t, 2),
                viral_score=_clamp_score(item.get("viral_score", 80)),
                score_breakdown=breakdown,
                viral_reason=str(item.get("viral_reason") or ""),
                hook_text=hook_text,
                hook_subtext=str(item.get("hook_subtext") or ""),
                hook_variants=hook_variants,
                social_caption=social_caption,
                platform_copy=platform_copy,
                hashtags=clean_tags[:10],
                source_credit=default_source,
                broll_cues=cues,
                style=ClipStyle(),
            )
        )

    clips.sort(key=lambda c: c.viral_score, reverse=True)
    return clips


def _deduplicate_overlapping_clips(clips: list[ClipItem], max_clips: int) -> list[ClipItem]:
    """Keep highest-scoring clips while dropping heavy temporal overlaps (>35% overlap)."""
    ordered = sorted(clips, key=lambda c: c.viral_score, reverse=True)
    kept: list[ClipItem] = []
    for cand in ordered:
        cand_dur = max(0.1, cand.end_time - cand.start_time)
        overlaps = False
        for existing in kept:
            inter = max(0.0, min(cand.end_time, existing.end_time) - max(cand.start_time, existing.start_time))
            ex_dur = max(0.1, existing.end_time - existing.start_time)
            if inter / min(cand_dur, ex_dur) > 0.35:
                overlaps = True
                break
        if not overlaps:
            kept.append(cand)
        if len(kept) >= max_clips:
            break
    return kept


def _parse_context_brief(raw_brief: Any) -> ContextBrief:
    if not isinstance(raw_brief, dict):
        return ContextBrief()
    return ContextBrief(
        core_topic=str(raw_brief.get("core_topic") or ""),
        summary=str(raw_brief.get("summary") or ""),
        target_audience=str(raw_brief.get("target_audience") or ""),
        tone=str(raw_brief.get("tone") or ""),
        key_themes=[str(x) for x in (raw_brief.get("key_themes") or [])][:8],
        narrative_arc=str(raw_brief.get("narrative_arc") or ""),
    )


async def _analyze_long_video_map_reduce(
    settings: AppSettings,
    title: str,
    duration: float,
    language: str,
    segments: list[TranscriptSegment],
    target_clips: int,
    custom_angle: str = "",
    source_url: Optional[str] = None,
) -> tuple[ContextBrief, list[ClipItem]]:
    """2-Stage Map-Reduce analysis for long podcasts (>25 min or >28k chars)."""
    chunks = _split_transcript_chunks(segments, _CHUNK_DURATION_SEC, _CHUNK_OVERLAP_SEC)
    sem = asyncio.Semaphore(3)
    per_chunk_target = max(3, min(4, (target_clips + len(chunks) - 1) // max(1, len(chunks)) + 1))

    async def _run_map_chunk(idx: int, chunk_segs: list[TranscriptSegment]) -> dict[str, Any]:
        async with sem:
            sys_p, usr_p = _build_map_chunk_prompts(
                title=title,
                total_duration=duration,
                language=language,
                chunk_index=idx,
                total_chunks=len(chunks),
                chunk_segments=chunk_segs,
                candidates_per_chunk=per_chunk_target,
                custom_angle=custom_angle,
            )
            return await call_llm_json(settings, sys_p, usr_p)

    map_results = await asyncio.gather(
        *[_run_map_chunk(i, ch) for i, ch in enumerate(chunks)],
        return_exceptions=True,
    )

    chapter_summaries: list[dict[str, Any]] = []
    candidate_raw_clips: list[dict[str, Any]] = []
    first_error: Optional[Exception] = None

    for res in map_results:
        if isinstance(res, Exception):
            if first_error is None:
                first_error = res
            continue
        if isinstance(res, dict):
            ch_sum = res.get("chapter_summary")
            if isinstance(ch_sum, dict):
                chapter_summaries.append(ch_sum)
            for c in res.get("clips") or []:
                if isinstance(c, dict):
                    candidate_raw_clips.append(c)

    if not chapter_summaries and not candidate_raw_clips:
        if first_error is not None:
            raise first_error
        raise RuntimeError("Analisis Map-Reduce tidak menghasilkan kandidat klip.")

    # Stage 2: Global Reduce
    try:
        red_sys, red_usr = _build_reduce_prompts(
            title=title,
            total_duration=duration,
            language=language,
            chapter_summaries=chapter_summaries,
            candidate_clips=candidate_raw_clips,
            target_clips=target_clips,
            custom_angle=custom_angle,
        )
        reduced = await call_llm_json(settings, red_sys, red_usr)
        brief = _parse_context_brief(reduced.get("context_brief"))
        clips = _parse_clips_from_items(
            reduced.get("clips") or [],
            title=title,
            duration=duration,
            segments=segments,
            source_url=source_url,
        )
        if clips:
            return brief, _deduplicate_overlapping_clips(clips, target_clips)
    except Exception:
        pass

    # Deterministic fallback if Reduce call fails or returns empty clips
    all_themes: list[str] = []
    summary_parts: list[str] = []
    for ch in chapter_summaries:
        s_txt = str(ch.get("summary") or "").strip()
        if s_txt:
            summary_parts.append(s_txt)
        for th in ch.get("themes") or []:
            th_s = str(th).strip()
            if th_s and th_s not in all_themes:
                all_themes.append(th_s)

    fallback_brief = ContextBrief(
        core_topic=title,
        summary=" ".join(summary_parts[:4]),
        key_themes=all_themes[:8],
        tone=str(chapter_summaries[0].get("tone") or "") if chapter_summaries else "",
    )
    parsed_candidates = _parse_clips_from_items(
        candidate_raw_clips,
        title=title,
        duration=duration,
        segments=segments,
        source_url=source_url,
    )
    return fallback_brief, _deduplicate_overlapping_clips(parsed_candidates, target_clips)


async def analyze_video_clips(
    settings: AppSettings,
    title: str,
    duration: float,
    language: str,
    segments: list[TranscriptSegment],
    target_clips: int = 5,
    custom_angle: str = "",
    source_url: Optional[str] = None,
) -> tuple[ContextBrief, list[ClipItem]]:
    if not segments:
        raise ValueError("Transkrip kosong, tidak ada ucapan yang dapat dianalisis.")

    effective_dur = max(float(duration or 0.0), float(segments[-1].end))
    transcript_text = _format_transcript_for_llm(segments)

    # Use 2-stage Map-Reduce for long podcasts (> 25 minutes or > 28,000 transcript chars)
    if effective_dur > _MAP_REDUCE_DURATION_SEC or len(transcript_text) > _MAP_REDUCE_CHAR_LIMIT:
        return await _analyze_long_video_map_reduce(
            settings=settings,
            title=title,
            duration=effective_dur,
            language=language,
            segments=segments,
            target_clips=target_clips,
            custom_angle=custom_angle,
            source_url=source_url,
        )

    system_prompt, user_prompt = _build_analysis_prompts(
        title=title,
        duration=effective_dur,
        language=language,
        segments=segments,
        target_clips=target_clips,
        custom_angle=custom_angle,
    )
    parsed = await call_llm_json(settings, system_prompt, user_prompt)
    brief = _parse_context_brief(parsed.get("context_brief"))
    clips = _parse_clips_from_items(
        parsed.get("clips") or [],
        title=title,
        duration=effective_dur,
        segments=segments,
        source_url=source_url,
    )
    return brief, clips


async def generate_clip_social_copy(
    settings: AppSettings,
    video_title: str,
    source_url: Optional[str],
    language: str,
    clip: ClipItem,
    transcript: list[TranscriptSegment],
) -> tuple[str, list[str], str, dict[str, str]]:
    clip_lines = [
        f"[{seg.speaker}] {seg.text}" if seg.speaker else seg.text
        for seg in transcript
        if seg.end >= clip.start_time and seg.start <= clip.end_time
    ]
    excerpt = " ".join(clip_lines).strip() or clip.hook_text or clip.title

    system_prompt = (
        "You are an expert short-form social media strategist for TikTok, Instagram Reels, and YouTube Shorts. "
        "Return ONLY valid JSON with keys `social_caption` (string), `platform_copy` (object with `tiktok`, `reels`, `shorts`), "
        "and `hashtags` (array of 6-8 strings starting with `#`). "
        "Match the spoken language of the clip. Do not use em dash characters."
    )
    user_prompt = f"""Create high-engagement ready-to-post captions (universal + platform-specific for TikTok, Instagram Reels, and YouTube Shorts) and hashtags for this short video clip.

Source Video Title: {video_title}
Clip Title: {clip.title}
Opening Hook: {clip.hook_text}
Viral Reason: {clip.viral_reason}
Language: {language}
Clip Transcript Excerpt:
{excerpt}

Return ONLY valid JSON:
{{
  "social_caption": "2-3 short punchy lines that spark curiosity + 1 engaging question CTA",
  "platform_copy": {{
    "tiktok": "Casual punchy TikTok caption with comment-driving question",
    "reels": "Value-focused Instagram Reels caption encouraging saves and shares",
    "shorts": "Tight searchable curiosity-driven YouTube Shorts caption"
  }},
  "hashtags": ["#tag1", "#tag2", "#tag3", "#tag4", "#tag5", "#tag6"]
}}
"""
    parsed = await call_llm_json(settings, system_prompt, user_prompt)
    caption = str(parsed.get("social_caption") or "").strip()
    platform_copy = _parse_platform_copy(parsed.get("platform_copy"), fallback_caption=caption)
    clean_tags: list[str] = []
    for tag in parsed.get("hashtags") or []:
        t = re.sub(r"\s+", "", str(tag).strip())
        if not t:
            continue
        if not t.startswith("#"):
            t = f"#{t}"
        if t not in clean_tags:
            clean_tags.append(t)
    default_source = f"{video_title} ({source_url})" if source_url else video_title
    return caption, clean_tags[:10], clip.source_credit or default_source, platform_copy


def _clamp_score(value: Any) -> int:
    try:
        return max(0, min(100, int(round(float(value)))))
    except Exception:
        return 75


_SEARCH_STOPWORDS = {
    "yang", "dan", "di", "ke", "dari", "ini", "itu", "untuk", "dengan", "pada",
    "adalah", "akan", "atau", "juga", "tidak", "bisa", "ada", "jadi", "kalau",
    "soal", "tentang", "mengenai", "cari", "momen", "bagian", "klip", "clip",
    "the", "and", "for", "that", "this", "with", "from", "about", "into",
    "what", "when", "where", "how", "are", "was", "were", "have", "has",
    "you", "your", "they", "their", "but", "not", "all", "can", "just",
}

_COLD_OPEN_TRIGGERS = {
    "rahasia", "jangan", "ternyata", "parah", "gila", "kunci", "salah", "bohong",
    "juta", "miliar", "triliun", "persen", "bukti", "fakta", "bahaya", "gagal",
    "sukses", "untung", "rugi", "gratis", "wajib", "harus", "paling", "pertama",
    "terakhir", "menyesal", "kaget", "shock", "viral", "rekor", "uang", "duit",
    "secret", "never", "mistake", "truth", "crazy", "insane", "million", "billion",
    "percent", "proof", "fact", "danger", "failed", "stop", "actually", "wrong",
    "shocking", "money", "rule", "worst", "best", "reason", "warning",
}

_LANG_NAMES = {
    "en": "English",
    "id": "Indonesian (Bahasa Indonesia)",
    "ms": "Malay (Bahasa Melayu)",
    "ja": "Japanese",
    "ko": "Korean",
    "es": "Spanish",
}


def _tokenize_query(text: str) -> list[str]:
    tokens = re.findall(r"[a-zA-Z0-9\u00C0-\u024F]+", (text or "").lower())
    filtered = [t for t in tokens if len(t) >= 2 and t not in _SEARCH_STOPWORDS]
    return filtered or [t for t in tokens if len(t) >= 2]


def _score_segment_lexical(seg_text: str, query_raw: str, query_tokens: list[str]) -> tuple[float, list[str]]:
    lowered = (seg_text or "").lower()
    if not lowered or not query_tokens:
        return 0.0, []
    matched: list[str] = []
    score = 0.0
    q_clean = query_raw.strip().lower()
    if len(q_clean) >= 4 and q_clean in lowered:
        score += 4.0
    words_in_seg = set(re.findall(r"[a-zA-Z0-9\u00C0-\u024F]+", lowered))
    for tok in query_tokens:
        if tok in words_in_seg:
            score += 2.0
            matched.append(tok)
        elif len(tok) >= 4 and tok in lowered:
            score += 1.2
            matched.append(tok)
    return score, matched


def _fallback_lexical_search_moments(
    transcript: list[TranscriptSegment],
    duration: float,
    query: str,
    max_results: int = 5,
) -> list[dict[str, Any]]:
    max_dur = max(float(duration or 0.0), float(transcript[-1].end) if transcript else 1.0)
    query_tokens = _tokenize_query(query)
    start_bounds, end_bounds = _collect_boundary_timestamps(transcript)

    scored: list[tuple[float, int, list[str]]] = []
    for idx, seg in enumerate(transcript):
        sc, matched = _score_segment_lexical(seg.text, query, query_tokens)
        if sc > 0:
            # Small neighborhood boost if adjacent segments also match
            for nb in (idx - 1, idx + 1):
                if 0 <= nb < len(transcript):
                    nb_sc, nb_m = _score_segment_lexical(transcript[nb].text, query, query_tokens)
                    sc += 0.45 * nb_sc
                    for m in nb_m:
                        if m not in matched:
                            matched.append(m)
            scored.append((sc, idx, matched))

    if not scored:
        # Even when exact tokens don't match, pick evenly spaced highlight windows so UI gets valid fallback
        step = max(1, len(transcript) // max(1, max_results))
        for idx in range(0, len(transcript), step):
            scored.append((0.5, idx, []))

    scored.sort(key=lambda item: item[0], reverse=True)
    max_score = max((s[0] for s in scored), default=1.0) or 1.0

    results: list[dict[str, Any]] = []
    used_ranges: list[tuple[float, float]] = []

    for sc, idx, matched in scored:
        if len(results) >= max_results:
            break
        center_seg = transcript[idx]
        raw_s = max(0.0, float(center_seg.start) - 8.0)
        raw_e = min(max_dur, max(float(center_seg.end) + 18.0, raw_s + 28.0))
        if raw_e - raw_s < 12.0:
            raw_s = max(0.0, raw_e - 24.0)
        snapped_s = max(0.0, min(_snap_to_boundary(raw_s, start_bounds, 1.5), max_dur - 1.0))
        snapped_e = max(snapped_s + 3.0, min(_snap_to_boundary(raw_e, end_bounds, 1.5), max_dur))

        # Avoid > 35% overlap with already selected windows
        cand_dur = max(0.1, snapped_e - snapped_s)
        if any(
            max(0.0, min(snapped_e, ue) - max(snapped_s, us)) / min(cand_dur, max(0.1, ue - us)) > 0.35
            for us, ue in used_ranges
        ):
            continue
        used_ranges.append((snapped_s, snapped_e))

        excerpt = center_seg.text.strip()
        short_hook = " ".join(excerpt.split()[:9]).strip() or f"Momen: {query.strip()[:40]}"
        norm_score = _clamp_score(68 + 24 * (sc / max_score))
        matched_str = ", ".join(matched[:5])
        match_reason = (
            f"Cocok dengan kata kunci pencarian ({matched_str}): \"{excerpt[:110]}\""
            if matched_str
            else f"Kandidat momen relevan untuk \"{query.strip()}\": \"{excerpt[:110]}\""
        )

        results.append(
            {
                "title": f"{query.strip()[:36]} #{len(results) + 1}".strip(),
                "start_time": round(snapped_s, 2),
                "end_time": round(snapped_e, 2),
                "viral_score": norm_score,
                "viral_reason": match_reason,
                "hook_text": short_hook,
                "hook_subtext": query.strip()[:28] or "Highlight",
                "hook_variants": [
                    short_hook,
                    f"Ini bagian penting soal {query.strip()[:30]}",
                    f"Dengar penjelasan ini tentang {query.strip()[:28]}",
                ],
                "match_reason": match_reason,
            }
        )

    return results


async def search_moments_by_prompt(
    transcript: list[TranscriptSegment],
    duration: float,
    query: str,
    settings: AppSettings,
    context_brief: Optional[ContextBrief] = None,
    max_results: int = 5,
) -> list[dict[str, Any]]:
    """Search a full transcript for specific moments matching a user's natural-language prompt.

    Supports all configured LLM providers with lexical pre-filtering for long transcripts
    and a clean deterministic lexical fallback if the LLM call fails.
    """
    if not transcript or not (query or "").strip():
        return []

    max_results = max(1, min(10, int(max_results)))
    max_dur = max(float(duration or 0.0), float(transcript[-1].end))
    start_bounds, end_bounds = _collect_boundary_timestamps(transcript)

    # Pre-filter long transcripts around top lexical matches + sampled global context
    full_text = _format_transcript_for_llm(transcript)
    if len(full_text) > 18_000:
        query_tokens = _tokenize_query(query)
        scored_idxs = []
        for idx, seg in enumerate(transcript):
            sc, _ = _score_segment_lexical(seg.text, query, query_tokens)
            if sc > 0:
                scored_idxs.append((sc, idx))
        scored_idxs.sort(key=lambda item: item[0], reverse=True)

        selected_ids: set[int] = set()
        for _, idx in scored_idxs[:12]:
            center_t = float(transcript[idx].start)
            for seg in transcript:
                if abs(float(seg.start) - center_t) <= 30.0:
                    selected_ids.add(seg.id)

        # Ensure broad fallback coverage if lexical hits were sparse
        if len(selected_ids) < min(40, len(transcript)):
            stride = max(1, len(transcript) // 40)
            for seg in transcript[::stride]:
                selected_ids.add(seg.id)

        candidate_segments = [s for s in transcript if s.id in selected_ids]
    else:
        candidate_segments = transcript

    brief_block = ""
    if context_brief and (context_brief.core_topic or context_brief.summary):
        brief_block = (
            f"\nVIDEO CONTEXT BRIEF:\n"
            f"- Core Topic: {context_brief.core_topic}\n"
            f"- Summary: {context_brief.summary}\n"
        )

    system_prompt = (
        "You are an expert short-form video researcher and podcast clip producer. "
        "Find the exact timestamped moments in the transcript that best answer the user's search prompt. "
        "Return ONLY valid JSON matching the requested schema. "
        "Preserve the spoken language of the transcript. Keep clip windows self-contained (15-75 seconds) "
        "aligned to real transcript timestamps. Do not use em dash characters."
    )
    user_prompt = f"""Find up to {max_results} best matching moments for the creator's query.

USER SEARCH QUERY: {query.strip()}
TOTAL DURATION: {max_dur:.2f} seconds{brief_block}

TIMESTAMPED TRANSCRIPT CANDIDATES:
{_format_transcript_for_llm(candidate_segments)}

RETURN THIS EXACT JSON STRUCTURE:
{{
  "moments": [
    {{
      "title": "Short punchy clip title",
      "start_time": 12.4,
      "end_time": 48.0,
      "viral_score": 89,
      "viral_reason": "Why this moment holds viewer retention",
      "hook_text": "Punchy 5-10 word opening hook",
      "hook_subtext": "2-4 word context tag",
      "hook_variants": ["Contrarian hook", "Curiosity gap hook", "Direct payoff hook"],
      "match_reason": "Specific explanation of how this moment matches the search query"
    }}
  ]
}}
"""

    try:
        parsed = await call_llm_json(settings, system_prompt, user_prompt)
        raw_moments = parsed.get("moments") or parsed.get("clips") or []
        results: list[dict[str, Any]] = []
        for item in raw_moments:
            if not isinstance(item, dict):
                continue
            raw_s = max(0.0, min(float(item.get("start_time", 0.0)), max_dur - 1.0))
            raw_e = max(raw_s + 3.0, min(float(item.get("end_time", raw_s + 30.0)), max_dur))
            snap_s = max(0.0, min(_snap_to_boundary(raw_s, start_bounds, 1.5), max_dur - 1.0))
            snap_e = max(0.0, min(_snap_to_boundary(raw_e, end_bounds, 1.5), max_dur))
            start_t, end_t = (snap_s, snap_e) if (snap_e - snap_s) >= 2.0 else (raw_s, raw_e)
            if end_t - start_t < 2.0:
                continue

            hook_text = str(item.get("hook_text") or "").strip()
            results.append(
                {
                    "title": str(item.get("title") or f"{query.strip()[:32]} #{len(results) + 1}").strip(),
                    "start_time": round(start_t, 2),
                    "end_time": round(end_t, 2),
                    "viral_score": _clamp_score(item.get("viral_score", 82)),
                    "viral_reason": str(item.get("viral_reason") or "").strip(),
                    "hook_text": hook_text,
                    "hook_subtext": str(item.get("hook_subtext") or "").strip(),
                    "hook_variants": _parse_hook_variants(item.get("hook_variants"), fallback_hook=hook_text),
                    "match_reason": str(item.get("match_reason") or item.get("viral_reason") or "").strip(),
                }
            )
            if len(results) >= max_results:
                break

        if results:
            results.sort(key=lambda r: r["viral_score"], reverse=True)
            return results[:max_results]
    except Exception:
        pass

    return _fallback_lexical_search_moments(transcript, max_dur, query, max_results=max_results)


async def translate_clip_transcript(
    segments: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    target_lang: str,
    settings: AppSettings,
) -> list[TranslatedCaptionLine]:
    """Translate clip transcript lines into concise, natural short-form subtitles.

    Preserves clip-relative timestamps (`0.0 .. clip_duration`) and speaker labels.
    Falls back cleanly to original text if the LLM provider fails.
    """
    clip_s = float(clip_start)
    clip_e = float(clip_end)
    clip_dur = max(0.0, clip_e - clip_s)
    if clip_dur <= 0.0 or not segments:
        return []

    clip_rows: list[dict[str, Any]] = []
    for seg in segments:
        if float(seg.end) <= clip_s or float(seg.start) >= clip_e:
            continue
        text = (seg.text or "").strip()
        if not text:
            continue
        rel_s = round(max(0.0, float(seg.start) - clip_s), 3)
        rel_e = round(min(clip_dur, float(seg.end) - clip_s), 3)
        if rel_e <= rel_s:
            continue
        clip_rows.append(
            {
                "index": len(clip_rows),
                "start": rel_s,
                "end": rel_e,
                "original": text,
                "speaker": seg.speaker,
            }
        )

    if not clip_rows:
        return []

    lang_label = _LANG_NAMES.get(target_lang, target_lang)
    system_prompt = (
        f"You are an expert short-form video subtitle translator translating spoken captions into {lang_label}. "
        "Keep every line concise, natural, idiomatic, and easy to read on mobile vertical video. "
        "Preserve the exact number of lines and their `index` values. "
        "Return ONLY valid JSON. Do not use em dash characters."
    )
    payload_lines = [{"index": r["index"], "text": r["original"]} for r in clip_rows]
    user_prompt = f"""Translate these subtitle lines into {lang_label} (`{target_lang}`).

LINES:
{json.dumps(payload_lines, ensure_ascii=False, indent=2)}

RETURN THIS EXACT JSON STRUCTURE:
{{
  "lines": [
    {{"index": 0, "translated": "Concise natural translation"}}
  ]
}}
"""

    translated_map: dict[int, str] = {}
    try:
        parsed = await call_llm_json(settings, system_prompt, user_prompt)
        for item in parsed.get("lines") or []:
            if not isinstance(item, dict):
                continue
            try:
                idx = int(item.get("index"))
            except (TypeError, ValueError):
                continue
            tr_text = str(item.get("translated") or "").strip()
            if tr_text:
                translated_map[idx] = tr_text
    except Exception:
        translated_map = {}

    output: list[TranslatedCaptionLine] = []
    for r in clip_rows:
        output.append(
            TranslatedCaptionLine(
                start=r["start"],
                end=r["end"],
                original=r["original"],
                translated=translated_map.get(r["index"], r["original"]),
                speaker=r["speaker"],
            )
        )
    return output


def _format_mm_ss(seconds: float) -> str:
    sec = max(0, int(round(float(seconds))))
    hours, rem = divmod(sec, 3600)
    mins, s = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{s:02d}"
    return f"{mins:02d}:{s:02d}"


def _fallback_repurpose_kit(
    transcript: list[TranscriptSegment],
    duration: float,
    title: str,
    context_brief: Optional[ContextBrief] = None,
) -> RepurposeKit:
    now_iso = datetime.now(timezone.utc).isoformat()
    max_dur = max(float(duration or 0.0), float(transcript[-1].end) if transcript else 60.0)
    n_chapters = min(6, max(3, int(max_dur // 120) + 2))

    chapters: list[dict[str, Any]] = []
    if transcript:
        step = max(1, len(transcript) // n_chapters)
        for idx in range(0, len(transcript), step):
            seg = transcript[idx]
            sec = 0.0 if not chapters else float(seg.start)
            snippet = " ".join(seg.text.strip().split()[:7]).strip(".,!? ")
            chapters.append(
                {
                    "timestamp": _format_mm_ss(sec),
                    "start_sec": round(sec, 2),
                    "title": snippet or f"Bagian {len(chapters) + 1}",
                }
            )
            if len(chapters) >= n_chapters:
                break
    else:
        chapters.append({"timestamp": "00:00", "start_sec": 0.0, "title": title or "Intro"})

    highlights = [seg.text.strip() for seg in transcript if len(seg.text.strip().split()) >= 6]
    sample_stride = max(1, len(highlights) // 6) if highlights else 1
    picked = highlights[::sample_stride][:6]

    core_topic = (context_brief.core_topic if context_brief and context_brief.core_topic else title) or "Topik Utama"
    summary = (
        context_brief.summary
        if context_brief and context_brief.summary
        else (" ".join(picked[:2]) if picked else f"Ringkasan pembahasan dari {core_topic}.")
    )

    x_thread = [f"1/ {core_topic}: rangkuman poin paling penting yang wajib kamu catat."]
    for i, line in enumerate(picked[:5], start=2):
        x_thread.append(f"{i}/ {line[:230]}")
    while len(x_thread) < 5:
        x_thread.append(f"{len(x_thread) + 1}/ Poin kunci dari pembahasan {core_topic}.")
    x_thread.append(f"{len(x_thread) + 1}/ Simpan thread ini dan bagikan ke teman yang butuh insight soal {core_topic}.")

    carousel: list[dict[str, Any]] = [
        {"slide_number": 1, "headline": core_topic[:70], "body": summary[:180]}
    ]
    for idx, line in enumerate(picked[:5], start=2):
        words = line.split()
        headline = " ".join(words[:6]).strip(".,!? ") or f"Poin #{idx - 1}"
        carousel.append({"slide_number": idx, "headline": headline, "body": line[:200]})
    while len(carousel) < 6:
        carousel.append(
            {
                "slide_number": len(carousel) + 1,
                "headline": f"Takeaway #{len(carousel)}",
                "body": f"Terapkan insight ini langsung dari episode {title}.",
            }
        )

    bullet_lines = "\n".join(f"- {p}" for p in picked[:5]) or f"- Pembahasan utama mengenai {core_topic}."
    chapter_lines = "\n".join(f"- **{c['timestamp']}** {c['title']}" for c in chapters)
    show_notes = (
        f"### Ringkasan Episode: {title}\n\n"
        f"{summary}\n\n"
        f"### Poin Utama\n{bullet_lines}\n\n"
        f"### Daftar Bab\n{chapter_lines}"
    )

    newsletter = (
        f"Subject: Insight utama dari \"{title}\"\n\n"
        f"Halo,\n\n"
        f"{summary}\n\n"
        f"Beberapa catatan penting yang langsung bisa dipraktikkan:\n"
        f"{bullet_lines}\n\n"
        f"Semoga bermanfaat untuk minggu ini."
    )

    return RepurposeKit(
        generated_at=now_iso,
        youtube_chapters=chapters,
        x_thread=x_thread[:8],
        linkedin_carousel=carousel[:8],
        show_notes=show_notes,
        newsletter_draft=newsletter,
    )


async def generate_repurpose_kit(
    transcript: list[TranscriptSegment],
    duration: float,
    title: str,
    settings: AppSettings,
    context_brief: Optional[ContextBrief] = None,
) -> RepurposeKit:
    """Generate a full multi-channel content repurposing kit in one structured LLM call.

    Produces YouTube chapters, X thread (5-8 posts), LinkedIn carousel (6-8 slides),
    markdown show notes, and a ready-to-send newsletter draft, with deterministic fallback.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    max_dur = max(float(duration or 0.0), float(transcript[-1].end) if transcript else 1.0)

    # Condense transcript cleanly if very long
    full_text = _format_transcript_for_llm(transcript)
    if len(full_text) > 26_000 and transcript:
        stride = max(1, len(transcript) // 180)
        sampled = transcript[::stride]
        if transcript[-1].id != sampled[-1].id:
            sampled.append(transcript[-1])
        transcript_block = _format_transcript_for_llm(sampled)
    else:
        transcript_block = full_text

    brief_block = ""
    if context_brief and (context_brief.core_topic or context_brief.summary):
        brief_block = (
            f"\nCONTEXT BRIEF:\n"
            f"- Core Topic: {context_brief.core_topic}\n"
            f"- Summary: {context_brief.summary}\n"
            f"- Audience: {context_brief.target_audience}\n"
            f"- Themes: {', '.join(context_brief.key_themes)}\n"
        )

    system_prompt = (
        "You are a senior content strategist and editorial writer turning long-form video/podcast episodes "
        "into high-performing multi-platform content assets. "
        "Return ONLY valid JSON matching the exact requested schema. "
        "Write all copy in the video's primary spoken language. Do not use em dash characters."
    )
    user_prompt = f"""Create a complete Content Repurposing Kit for this video.

VIDEO TITLE: {title}
TOTAL DURATION: {max_dur:.2f} seconds{brief_block}

TIMESTAMPED TRANSCRIPT:
{transcript_block}

RETURN THIS EXACT JSON STRUCTURE:
{{
  "youtube_chapters": [
    {{"timestamp": "00:00", "start_sec": 0.0, "title": "Opening chapter title"}}
  ],
  "x_thread": [
    "1/ Hook tweet that grabs attention",
    "2/ Core insight...",
    "3/ ...",
    "4/ ...",
    "5/ Closing takeaway + CTA"
  ],
  "linkedin_carousel": [
    {{"slide_number": 1, "headline": "Cover slide headline", "body": "Short punchy subheadline"}}
  ],
  "show_notes": "Markdown summary with bulleted key takeaways",
  "newsletter_draft": "Subject: Ready-to-send subject line\\n\\nWarm readable newsletter body..."
}}

REQUIREMENTS:
- youtube_chapters: 4 to 10 chronological chapters starting at 00:00 with real timestamps within {max_dur:.1f}s.
- x_thread: 5 to 8 punchy posts.
- linkedin_carousel: 6 to 8 structured slides with slide_number, headline, body.
- show_notes: concise markdown summary with bulleted takeaways.
- newsletter_draft: ready-to-send email draft starting with "Subject: ...".
"""

    try:
        parsed = await call_llm_json(settings, system_prompt, user_prompt)

        chapters: list[dict[str, Any]] = []
        for ch in parsed.get("youtube_chapters") or []:
            if not isinstance(ch, dict):
                continue
            try:
                start_sec = max(0.0, min(max_dur, float(ch.get("start_sec", 0.0))))
            except (TypeError, ValueError):
                start_sec = 0.0
            ts = str(ch.get("timestamp") or _format_mm_ss(start_sec)).strip()
            ch_title = str(ch.get("title") or "").strip()
            if ch_title:
                chapters.append({"timestamp": ts, "start_sec": round(start_sec, 2), "title": ch_title})

        x_thread = [str(p).strip() for p in (parsed.get("x_thread") or []) if str(p).strip()][:10]

        carousel: list[dict[str, Any]] = []
        for idx, slide in enumerate(parsed.get("linkedin_carousel") or [], start=1):
            if not isinstance(slide, dict):
                continue
            headline = str(slide.get("headline") or "").strip()
            body = str(slide.get("body") or "").strip()
            if headline or body:
                try:
                    num = int(slide.get("slide_number", idx))
                except (TypeError, ValueError):
                    num = idx
                carousel.append({"slide_number": num, "headline": headline, "body": body})

        show_notes = str(parsed.get("show_notes") or "").strip()
        newsletter_draft = str(parsed.get("newsletter_draft") or "").strip()

        if chapters or x_thread or carousel or show_notes or newsletter_draft:
            fallback = _fallback_repurpose_kit(transcript, max_dur, title, context_brief)
            return RepurposeKit(
                generated_at=now_iso,
                youtube_chapters=chapters or fallback.youtube_chapters,
                x_thread=x_thread or fallback.x_thread,
                linkedin_carousel=carousel or fallback.linkedin_carousel,
                show_notes=show_notes or fallback.show_notes,
                newsletter_draft=newsletter_draft or fallback.newsletter_draft,
            )
    except Exception:
        pass

    return _fallback_repurpose_kit(transcript, max_dur, title, context_brief)


def suggest_cold_open_window(
    transcript: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    settings: Optional[AppSettings] = None,
) -> tuple[float, float]:
    """Select an automatic 2.4-3.0s climax teaser window (clip-relative offsets) for Cold Open.

    Avoids the first 4 seconds of the clip and scores middle/late candidate windows by
    emotional/punchy vocabulary, punctuation emphasis, numeric hooks, and speech density.
    Returns `(start_offset, end_offset)` relative to `clip_start`.
    """
    _ = settings  # Reserved for optional provider-aware extensions while keeping execution instant
    clip_s = float(clip_start)
    clip_e = float(clip_end)
    clip_dur = max(0.0, clip_e - clip_s)
    if clip_dur <= 0.5:
        return (0.0, round(clip_dur, 2))

    target_dur = min(2.6, max(1.0, clip_dur * 0.25)) if clip_dur < 6.0 else 2.6
    min_offset = min(4.0, clip_dur * 0.35) if clip_dur >= 7.0 else max(0.0, clip_dur * 0.30)
    max_start = max(min_offset, clip_dur - target_dur)

    # Collect candidate segments/word spans inside [clip_s + min_offset, clip_e]
    candidates: list[tuple[float, float, str]] = []
    for seg in transcript:
        if float(seg.end) <= clip_s + min_offset or float(seg.start) >= clip_e:
            continue
        rel_s = max(min_offset, float(seg.start) - clip_s)
        rel_e = min(clip_dur, float(seg.end) - clip_s)
        if rel_e - rel_s < 0.8:
            continue

        # If segment is longer than 3.2s and has word timestamps, build sliding 2.6s word windows
        if (rel_e - rel_s) > 3.2 and seg.words:
            valid_words = [
                w for w in seg.words
                if float(w.start) >= clip_s + min_offset and float(w.end) <= clip_e
            ]
            for idx in range(0, len(valid_words), 2):
                w_start = float(valid_words[idx].start) - clip_s
                if w_start > max_start:
                    break
                win_words: list[str] = []
                w_end = w_start
                for w in valid_words[idx:]:
                    cand_end = float(w.end) - clip_s
                    if cand_end - w_start > 3.0 and len(win_words) >= 3:
                        break
                    win_words.append(w.word)
                    w_end = cand_end
                    if cand_end - w_start >= 2.4:
                        break
                if win_words and (w_end - w_start) >= 1.2:
                    candidates.append((w_start, w_end, " ".join(win_words)))
        else:
            candidates.append((rel_s, rel_e, seg.text or ""))

    if not candidates:
        # Clean deterministic fallback in the 55%-75% climax band
        fallback_s = min(max_start, max(min_offset, clip_dur * 0.55))
        fallback_e = min(clip_dur, fallback_s + target_dur)
        return (round(fallback_s, 2), round(fallback_e, 2))

    best_score = -1.0
    best_span = (min(max_start, max(min_offset, clip_dur * 0.55)), min(clip_dur, min(max_start, max(min_offset, clip_dur * 0.55)) + target_dur))

    for rel_s, rel_e, text in candidates:
        tokens = re.findall(r"[a-zA-Z0-9\u00C0-\u024F]+", text.lower())
        if not tokens:
            continue
        dur = max(0.5, rel_e - rel_s)
        trigger_hits = sum(1 for tok in tokens if tok in _COLD_OPEN_TRIGGERS)
        has_number = 1.0 if re.search(r"\d+", text) else 0.0
        punct_bonus = (1.5 if "?" in text else 0.0) + (1.5 if "!" in text else 0.0)
        wps = len(tokens) / dur
        density_bonus = min(2.5, wps * 0.6)

        mid_frac = ((rel_s + rel_e) * 0.5) / max(clip_dur, 0.1)
        # Prefer middle-to-late climax (45%..88%) over the opening
        pos_bonus = 2.0 if 0.45 <= mid_frac <= 0.88 else (1.0 if mid_frac > 0.35 else 0.2)

        score = trigger_hits * 3.0 + has_number * 1.8 + punct_bonus + density_bonus + pos_bonus
        if score > best_score:
            best_score = score
            win_s = max(min_offset, min(rel_s, max_start))
            desired_end = max(win_s + 2.4, min(rel_e, win_s + 3.0))
            if clip_dur < 6.0:
                desired_end = min(clip_dur, win_s + target_dur)
            else:
                desired_end = min(clip_dur, max(win_s + 2.4, min(desired_end, win_s + 3.0)))
                if desired_end - win_s < 2.4:
                    win_s = max(min_offset, desired_end - 2.6)
            best_span = (win_s, desired_end)

    return (round(best_span[0], 2), round(best_span[1], 2))

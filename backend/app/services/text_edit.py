from __future__ import annotations

import re
from typing import Optional

from app.models import TranscriptSegment, WordCutRange, WordTimestamp

SINGLE_WORD_FILLERS: set[str] = {
    "ee",
    "eee",
    "eeee",
    "eh",
    "ehm",
    "em",
    "emm",
    "hm",
    "hmm",
    "hmmm",
    "uh",
    "uhh",
    "um",
    "umm",
    "er",
    "erm",
    "anu",
    "eung",
    "yaa",
    "nahh",
}

MULTI_WORD_FILLERS: tuple[tuple[str, ...], ...] = (
    ("kayak", "apa", "ya"),
    ("you", "know"),
    ("gitu", "loh"),
    ("apa", "ya"),
)

_ELONGATED_FILLER_RE = re.compile(
    r"^(?:e{2,}|e+h+m*|e+m+|h+m+|u+h+|u+m+|e+r+m*|a+n+u+|y+a{2,}|n+a+h{2,})$"
)
_TOKEN_CLEAN_RE = re.compile(r"[^\w']+", re.UNICODE)

_FILLER_PAD_SEC = 0.02
_DEFAULT_MERGE_GAP_SEC = 0.08
_MULTI_WORD_MAX_GAP_SEC = 0.45
_REPEAT_MAX_GAP_SEC = 0.55


def _normalize_word(text: str) -> str:
    cleaned = _TOKEN_CLEAN_RE.sub("", (text or "").strip().lower())
    return cleaned.strip("'")


def _is_single_filler(norm: str) -> bool:
    if not norm:
        return False
    if norm in SINGLE_WORD_FILLERS:
        return True
    return bool(_ELONGATED_FILLER_RE.match(norm))


def _collect_clip_words(
    transcript: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
) -> list[WordTimestamp]:
    words: list[WordTimestamp] = []
    for seg in transcript:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        if seg.words:
            for w in seg.words:
                if w.end <= clip_start or w.start >= clip_end:
                    continue
                if w.end > w.start:
                    words.append(w)
        else:
            tokens = [tok for tok in (seg.text or "").split() if tok.strip()]
            if not tokens:
                continue
            seg_dur = max(0.05, float(seg.end) - float(seg.start))
            step = seg_dur / len(tokens)
            for idx, tok in enumerate(tokens):
                ws = float(seg.start) + idx * step
                we = float(seg.start) + (idx + 1) * step
                if we <= clip_start or ws >= clip_end:
                    continue
                words.append(
                    WordTimestamp(word=tok, start=ws, end=we, speaker=seg.speaker)
                )

    words.sort(key=lambda item: (float(item.start), float(item.end)))
    return words


def detect_filler_word_ranges(
    transcript: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
) -> list[WordCutRange]:
    """Detect Indonesian & English filler words, multi-word fillers, and immediate stutters.

    Returns cut ranges in clip-relative seconds (0.0 .. clip_duration) with smooth
    0.02s padding and merging of ranges separated by less than 0.08s.
    """
    clip_start_f = float(clip_start)
    clip_end_f = float(clip_end)
    clip_duration = max(0.0, clip_end_f - clip_start_f)
    if clip_duration <= 0.0 or not transcript:
        return []

    words = _collect_clip_words(transcript, clip_start_f, clip_end_f)
    if not words:
        return []

    norms = [_normalize_word(w.word) for w in words]
    raw_hits: list[WordCutRange] = []

    i = 0
    n = len(words)
    while i < n:
        matched_phrase = False
        # 1. Check multi-word filler phrases (longest first)
        for phrase in MULTI_WORD_FILLERS:
            plen = len(phrase)
            if i + plen > n:
                continue
            if tuple(norms[i : i + plen]) != phrase:
                continue
            # Ensure words in the phrase are spoken consecutively without a long pause
            contiguous = True
            for k in range(plen - 1):
                gap = float(words[i + k + 1].start) - float(words[i + k].end)
                if gap > _MULTI_WORD_MAX_GAP_SEC:
                    contiguous = False
                    break
            if not contiguous:
                continue

            rel_s = max(0.0, float(words[i].start) - clip_start_f - _FILLER_PAD_SEC)
            rel_e = min(
                clip_duration,
                float(words[i + plen - 1].end) - clip_start_f + _FILLER_PAD_SEC,
            )
            if rel_e > rel_s:
                phrase_text = " ".join(w.word.strip() for w in words[i : i + plen]).strip()
                raw_hits.append(
                    WordCutRange(
                        start=round(rel_s, 3),
                        end=round(rel_e, 3),
                        reason="filler",
                        text=phrase_text,
                    )
                )
            i += plen
            matched_phrase = True
            break

        if matched_phrase:
            continue

        # 2. Check single-word filler
        if _is_single_filler(norms[i]):
            rel_s = max(0.0, float(words[i].start) - clip_start_f - _FILLER_PAD_SEC)
            rel_e = min(
                clip_duration,
                float(words[i].end) - clip_start_f + _FILLER_PAD_SEC,
            )
            if rel_e > rel_s:
                raw_hits.append(
                    WordCutRange(
                        start=round(rel_s, 3),
                        end=round(rel_e, 3),
                        reason="filler",
                        text=words[i].word.strip(),
                    )
                )
            i += 1
            continue

        # 3. Check immediate consecutive repetition (e.g. "jadi jadi", "yang yang", "like like")
        if (
            i + 1 < n
            and len(norms[i]) >= 2
            and norms[i] == norms[i + 1]
            and (float(words[i + 1].start) - float(words[i].end)) <= _REPEAT_MAX_GAP_SEC
        ):
            rel_s = max(0.0, float(words[i].start) - clip_start_f - _FILLER_PAD_SEC)
            rel_e = min(
                clip_duration,
                float(words[i].end) - clip_start_f + _FILLER_PAD_SEC,
            )
            if rel_e > rel_s:
                raw_hits.append(
                    WordCutRange(
                        start=round(rel_s, 3),
                        end=round(rel_e, 3),
                        reason="filler",
                        text=f"{words[i].word.strip()} (repeat)",
                    )
                )
            i += 1
            continue

        i += 1

    if not raw_hits:
        return []

    # Merge hits closer than _DEFAULT_MERGE_GAP_SEC (0.08s)
    raw_hits.sort(key=lambda r: (r.start, r.end))
    merged: list[WordCutRange] = [raw_hits[0]]
    for cur in raw_hits[1:]:
        prev = merged[-1]
        if cur.start - prev.end < _DEFAULT_MERGE_GAP_SEC:
            combined_text = prev.text
            if cur.text:
                combined_text = f"{prev.text} {cur.text}".strip() if prev.text else cur.text
            merged[-1] = WordCutRange(
                start=prev.start,
                end=max(prev.end, cur.end),
                reason="filler",
                text=combined_text,
            )
        else:
            merged.append(cur)

    return merged


def merge_excluded_ranges(
    ranges: list[WordCutRange],
    duration: float,
    min_gap: float = _DEFAULT_MERGE_GAP_SEC,
) -> list[tuple[float, float]]:
    """Clamp, sort, and merge excluded WordCutRange entries separated by < min_gap."""
    dur = max(0.0, float(duration))
    if dur <= 0.0 or not ranges:
        return []

    cleaned: list[tuple[float, float]] = []
    for item in ranges:
        s = max(0.0, min(dur, float(item.start)))
        e = max(0.0, min(dur, float(item.end)))
        if e - s > 1e-4:
            cleaned.append((s, e))

    if not cleaned:
        return []

    cleaned.sort(key=lambda pair: (pair[0], pair[1]))
    merged: list[tuple[float, float]] = [cleaned[0]]
    gap_thresh = max(0.0, float(min_gap))
    for s, e in cleaned[1:]:
        ps, pe = merged[-1]
        if s - pe < gap_thresh:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))

    return [(round(s, 3), round(e, 3)) for s, e in merged]


def compute_keep_ranges(
    duration: float,
    excluded_ranges: list[tuple[float, float]],
    min_keep: float = 0.15,
) -> list[tuple[float, float]]:
    """Compute valid non-empty (keep_start, keep_end) segments after removing excluded ranges.

    Falls back to [(0.0, duration)] if cuts remove virtually all content so rendering never breaks.
    """
    dur = max(0.0, float(duration))
    if dur <= 0.0:
        return []

    if not excluded_ranges:
        return [(0.0, round(dur, 3))]

    # Normalize & merge excluded ranges defensively
    norm_ex: list[tuple[float, float]] = []
    for s, e in excluded_ranges:
        cs = max(0.0, min(dur, float(s)))
        ce = max(0.0, min(dur, float(e)))
        if ce - cs > 1e-4:
            norm_ex.append((cs, ce))

    if not norm_ex:
        return [(0.0, round(dur, 3))]

    norm_ex.sort(key=lambda pair: (pair[0], pair[1]))
    merged_ex: list[tuple[float, float]] = [norm_ex[0]]
    for s, e in norm_ex[1:]:
        ps, pe = merged_ex[-1]
        if s <= pe:
            merged_ex[-1] = (ps, max(pe, e))
        else:
            merged_ex.append((s, e))

    keeps: list[tuple[float, float]] = []
    cursor = 0.0
    min_k = max(0.01, float(min_keep))
    for ex_s, ex_e in merged_ex:
        if ex_s - cursor >= min_k:
            keeps.append((round(cursor, 3), round(ex_s, 3)))
        cursor = max(cursor, ex_e)

    if dur - cursor >= min_k:
        keeps.append((round(cursor, 3), round(dur, 3)))

    # Never return empty list if too much was cut
    if not keeps:
        return [(0.0, round(dur, 3))]

    return keeps


def remap_time_through_keep_ranges(
    t: float,
    keep_ranges: list[tuple[float, float]],
) -> Optional[float]:
    """Map an original clip-relative timestamp `t` to its compacted post-cut timeline position.

    Returns None if `t` falls inside a removed/excluded region.
    """
    if not keep_ranges:
        return None

    tf = float(t)
    acc = 0.0
    eps = 1e-6
    for start, end in keep_ranges:
        s = float(start)
        e = float(end)
        if e <= s:
            continue
        if s - eps <= tf <= e + eps:
            clamped = max(s, min(e, tf))
            return round(acc + (clamped - s), 4)
        acc += e - s

    return None

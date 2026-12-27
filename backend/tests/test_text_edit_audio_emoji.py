from __future__ import annotations

import itertools
import wave
from pathlib import Path

import numpy as np
import pytest

from app.models import TranscriptSegment, WordCutRange, WordTimestamp
from app.services import audio_fx, caption_emojis, text_edit, waveform
from tests.conftest import write_synthetic_wav


def test_text_edit_detect_fillers_id_en_and_repetitions() -> None:
    transcript = [
        TranscriptSegment(
            id=1,
            start=0.0,
            end=10.0,
            text="Eh kayak apa ya jadi jadi ini um you know like like bagus",
            words=[
                WordTimestamp(word="Eh", start=0.20, end=0.40),
                WordTimestamp(word="kayak", start=1.00, end=1.20),
                WordTimestamp(word="apa", start=1.25, end=1.40),
                WordTimestamp(word="ya", start=1.45, end=1.60),
                WordTimestamp(word="jadi", start=2.20, end=2.45),
                WordTimestamp(word="jadi", start=2.55, end=2.80),
                WordTimestamp(word="ini", start=3.10, end=3.40),
                WordTimestamp(word="um", start=4.00, end=4.25),
                WordTimestamp(word="you", start=5.00, end=5.20),
                WordTimestamp(word="know", start=5.25, end=5.50),
                WordTimestamp(word="like", start=6.20, end=6.45),
                WordTimestamp(word="like", start=6.55, end=6.80),
                WordTimestamp(word="bagus", start=7.10, end=7.60),
            ],
        )
    ]

    hits = text_edit.detect_filler_word_ranges(transcript, clip_start=0.0, clip_end=10.0)
    texts = [h.text.lower() for h in hits]
    assert any("eh" in t for t in texts)
    assert any("kayak apa ya" in t for t in texts)
    assert any("jadi (repeat)" in t for t in texts)
    assert any("um" in t for t in texts)
    assert any("you know" in t for t in texts)
    assert any("like (repeat)" in t for t in texts)
    assert not any("bagus" in t for t in texts)
    assert all(h.reason == "filler" and h.end > h.start for h in hits)


def test_text_edit_merge_keep_and_remap() -> None:
    raw = [
        WordCutRange(start=-1.0, end=1.0, reason="manual"),
        WordCutRange(start=1.05, end=2.0, reason="filler"),  # gap 0.05 < 0.08 -> merges
        WordCutRange(start=4.0, end=5.0, reason="manual"),
        WordCutRange(start=12.0, end=15.0, reason="manual"),  # beyond duration -> clamped out
    ]
    merged = text_edit.merge_excluded_ranges(raw, duration=10.0, min_gap=0.08)
    assert merged == [(0.0, 2.0), (4.0, 5.0)]

    keeps = text_edit.compute_keep_ranges(duration=10.0, excluded_ranges=merged, min_keep=0.15)
    assert keeps == [(2.0, 4.0), (5.0, 10.0)]

    # Timestamps inside excluded regions map to None; kept regions compact cleanly
    assert text_edit.remap_time_through_keep_ranges(1.0, keeps) is None
    assert text_edit.remap_time_through_keep_ranges(2.0, keeps) == pytest.approx(0.0)
    assert text_edit.remap_time_through_keep_ranges(3.5, keeps) == pytest.approx(1.5)
    assert text_edit.remap_time_through_keep_ranges(4.5, keeps) is None
    assert text_edit.remap_time_through_keep_ranges(6.0, keeps) == pytest.approx(3.0)

    # Fallback non-empty when all duration is excluded
    fallback_keeps = text_edit.compute_keep_ranges(duration=8.0, excluded_ranges=[(0.0, 8.0)])
    assert fallback_keeps == [(0.0, 8.0)]


@pytest.mark.parametrize(
    ("voice_denoise", "voice_dereverb", "audio_polish"),
    list(itertools.product(["off", "light", "studio"], [False, True], [False, True])),
)
def test_audio_fx_filter_combinations(
    voice_denoise: str,
    voice_dereverb: bool,
    audio_polish: bool,
) -> None:
    filters = audio_fx.build_voice_enhancement_filters(
        voice_denoise=voice_denoise,
        voice_dereverb=voice_dereverb,
        audio_polish=audio_polish,
    )
    chain = audio_fx.build_voice_enhancement_chain(
        voice_denoise=voice_denoise,
        voice_dereverb=voice_dereverb,
        audio_polish=audio_polish,
    )
    assert chain == ",".join(filters)

    if voice_denoise == "off":
        assert not any(f.startswith("afftdn") for f in filters)
        assert not any(f.startswith("anlmdn") for f in filters)
    elif voice_denoise == "light":
        assert any(f.startswith("afftdn=nf=-22") for f in filters)
        assert not any(f.startswith("anlmdn") for f in filters)
    elif voice_denoise == "studio":
        assert any(f.startswith("afftdn=nf=-28") for f in filters)
        assert any(f.startswith("anlmdn=") for f in filters)
        assert any(f.startswith("speechnorm=") for f in filters)

    assert any(f.startswith("agate=") for f in filters) is voice_dereverb
    assert any(f.startswith("loudnorm=") for f in filters) is audio_polish


@pytest.mark.parametrize(
    ("voice_denoise", "voice_dereverb", "audio_polish"),
    [
        ("off", False, True),
        ("light", True, True),
        ("studio", True, True),
    ],
)
def test_audio_fx_real_ffmpeg_filter_execution(
    tmp_path: Path,
    voice_denoise: str,
    voice_dereverb: bool,
    audio_polish: bool,
) -> None:
    src_wav = write_synthetic_wav(tmp_path / "in_1s.wav", duration_sec=1.0, sample_rate=16000)
    out_wav = tmp_path / f"out_{voice_denoise}_{int(voice_dereverb)}.wav"

    result = audio_fx.enhance_audio_file(
        input_media=src_wav,
        output_audio=out_wav,
        voice_denoise=voice_denoise,
        voice_dereverb=voice_dereverb,
        audio_polish=audio_polish,
    )
    assert result.is_file()
    with wave.open(str(result), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getsampwidth() == 2
        assert wf.getnframes() > 24000
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16)
    assert int(np.max(np.abs(pcm))) > 0


def test_caption_emojis_id_en_neutral_and_render() -> None:
    # Indonesian phrases
    assert caption_emojis.pick_contextual_emoji("Cuan bisnis investasi makin besar") == "💰"
    assert caption_emojis.pick_contextual_emoji("Hati-hati bahaya jebakan utang") == "⚠️"
    assert caption_emojis.pick_contextual_emoji("Ini rahasia sukses kreator") == "💡"
    assert caption_emojis.pick_contextual_emoji("Patah hati banget waktu itu") == "💔"

    # English phrases
    assert caption_emojis.pick_contextual_emoji("This viral video is straight fire") == "🔥"
    assert caption_emojis.pick_contextual_emoji("Smart AI strategy for builders") == "🧠"
    assert caption_emojis.pick_contextual_emoji("Startup launch will skyrocket") == "🚀"

    # Neutral phrases return None
    assert caption_emojis.pick_contextual_emoji("Kucing duduk di kursi kayu") is None
    assert caption_emojis.pick_contextual_emoji("The wooden chair sits near the window") is None
    assert caption_emojis.pick_contextual_emoji("") is None

    # Render RGBA (48, 48) non-transparent
    img = caption_emojis.render_emoji_rgba("🔥", 48)
    assert img is not None
    assert img.mode == "RGBA"
    assert img.size == (48, 48)
    alpha = np.asarray(img)[:, :, 3]
    assert int(alpha.max()) > 0


def test_waveform_extract_peaks(tmp_path: Path) -> None:
    wav_path = write_synthetic_wav(
        tmp_path / "wave.wav",
        duration_sec=2.0,
        sample_rate=16000,
        quiet_first_half=True,
    )
    peaks = waveform.extract_waveform_peaks(wav_path, start_time=0.0, end_time=2.0, num_bars=64)
    assert len(peaks) == 64
    assert all(0.0 <= p <= 1.0 for p in peaks)
    # Second half is much louder than first half
    first_half_mean = sum(peaks[:30]) / 30.0
    second_half_mean = sum(peaks[34:]) / 30.0
    assert second_half_mean > first_half_mean * 2.0

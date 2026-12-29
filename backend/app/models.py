from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


class AppSettings(BaseModel):
    llm_provider: Literal["antigravity_cli", "gemini", "openai", "anthropic"] = "antigravity_cli"
    llm_model: str = "gemini-4-neon-medium"
    image_provider: Literal["antigravity_cli", "gemini", "openai"] = "antigravity_cli"
    image_model: str = "nano-banana"
    agy_cli_path: str = ""
    gemini_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str = ""
    whisper_model: Literal["tiny", "base", "small", "medium", "large-v3"] = "small"
    whisper_language: Literal["auto", "id", "en"] = "auto"
    asr_engine: Literal["auto", "mlx-whisper", "faster-whisper"] = "auto"
    pexels_api_key: str = ""
    pixabay_api_key: str = ""
    watch_folder_enabled: bool = False
    watch_folder_path: str = ""
    watch_folder_brand_kit_id: Optional[str] = None
    watch_folder_auto_render_top_n: int = 3
    publish_webhook_url: str = ""
    youtube_oauth_token: str = ""
    youtube_client_id: str = ""
    youtube_client_secret: str = ""
    tiktok_client_key: str = ""
    tiktok_client_secret: str = ""
    meta_app_id: str = ""
    meta_app_secret: str = ""
    youtube_data_api_key_encrypted: str = ""


class SettingsUpdate(BaseModel):
    llm_provider: Optional[Literal["antigravity_cli", "gemini", "openai", "anthropic"]] = None
    llm_model: Optional[str] = None
    image_provider: Optional[Literal["antigravity_cli", "gemini", "openai"]] = None
    image_model: Optional[str] = None
    agy_cli_path: Optional[str] = None
    gemini_api_key: Optional[str] = None
    openai_api_key: Optional[str] = None
    openai_base_url: Optional[str] = None
    anthropic_api_key: Optional[str] = None
    whisper_model: Optional[Literal["tiny", "base", "small", "medium", "large-v3"]] = None
    whisper_language: Optional[Literal["auto", "id", "en"]] = None
    asr_engine: Optional[Literal["auto", "mlx-whisper", "faster-whisper"]] = None
    pexels_api_key: Optional[str] = None
    pixabay_api_key: Optional[str] = None
    watch_folder_enabled: Optional[bool] = None
    watch_folder_path: Optional[str] = None
    watch_folder_brand_kit_id: Optional[str] = None
    watch_folder_auto_render_top_n: Optional[int] = None
    publish_webhook_url: Optional[str] = None
    youtube_oauth_token: Optional[str] = None
    youtube_client_id: Optional[str] = None
    youtube_client_secret: Optional[str] = None
    tiktok_client_key: Optional[str] = None
    tiktok_client_secret: Optional[str] = None
    youtube_data_api_key_encrypted: Optional[str] = None
    meta_app_secret: Optional[str] = None


class WordTimestamp(BaseModel):
    word: str
    start: float
    end: float
    speaker: Optional[str] = None


class TranscriptSegment(BaseModel):
    id: int
    start: float
    end: float
    text: str
    speaker: Optional[str] = None
    overlap: bool = False
    words: list[WordTimestamp] = Field(default_factory=list)


class WordCutRange(BaseModel):
    start: float
    end: float
    reason: Literal["manual", "filler"] = "manual"
    text: str = ""


class AbHookRender(BaseModel):
    variant_index: int
    hook_text: str
    filename: str
    created_at: str = ""


class MultiRatioRender(BaseModel):
    aspect_ratio: Literal["9:16", "4:5", "16:9", "1:1"]
    filename: str
    width: int = 1080
    height: int = 1920
    created_at: str = ""


class StitchSegment(BaseModel):
    start_time: float
    end_time: float
    label: str = ""


class TranslatedCaptionLine(BaseModel):
    start: float
    end: float
    original: str
    translated: str
    speaker: Optional[str] = None


class RepurposeKit(BaseModel):
    generated_at: str = ""
    youtube_chapters: list[dict] = Field(default_factory=list)
    x_thread: list[str] = Field(default_factory=list)
    linkedin_carousel: list[dict] = Field(default_factory=list)
    show_notes: str = ""
    newsletter_draft: str = ""


TikTokPrivacyLevel = Literal[
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
    "INBOX_DRAFT",
]


class TikTokCreatorInfo(BaseModel):
    connected: bool = False
    creator_username: str = ""
    creator_nickname: str = ""
    creator_avatar_url: str = ""
    privacy_level_options: list[str] = Field(default_factory=list)
    comment_disabled: bool = False
    duet_disabled: bool = False
    stitch_disabled: bool = False
    max_video_post_duration_sec: int = 600
    error: Optional[str] = None


class ScheduledPost(BaseModel):
    id: str
    project_id: str
    clip_id: str
    platform: Literal["youtube_shorts", "tiktok", "instagram_reels", "facebook_reels"] = "tiktok"
    scheduled_at: str
    title: str
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    status: Literal["draft", "scheduled", "published", "failed"] = "scheduled"
    publish_url: Optional[str] = None
    error: Optional[str] = None
    tiktok_privacy_level: TikTokPrivacyLevel = "SELF_ONLY"
    tiktok_allow_comment: bool = False
    tiktok_allow_duet: bool = False
    tiktok_allow_stitch: bool = False
    tiktok_music_consent: bool = False
    tiktok_publish_id: Optional[str] = None
    tiktok_publish_status: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class BatchJobItem(BaseModel):
    id: str
    source_type: Literal["youtube", "file"]
    source: str
    target_clips: int = 5
    brand_kit_id: Optional[str] = None
    auto_render_top_n: int = 0
    status: Literal["queued", "running", "done", "error"] = "queued"
    project_id: Optional[str] = None
    message: str = ""
    error: Optional[str] = None
    created_at: str = ""
    updated_at: str = ""


class ContextBrief(BaseModel):
    core_topic: str = ""
    summary: str = ""
    target_audience: str = ""
    tone: str = ""
    key_themes: list[str] = Field(default_factory=list)
    narrative_arc: str = ""


class ViralScoreBreakdown(BaseModel):
    hook_strength: int = 80
    retention_pacing: int = 80
    emotional_trigger: int = 80
    standalone_clarity: int = 80


class BrollCue(BaseModel):
    id: str
    start_offset: float
    end_offset: float
    prompt: str
    reason: str = ""
    motion: Literal["zoom-in", "zoom-out", "pan-left", "pan-right"] = "zoom-in"
    layout: Literal["fullscreen", "pip-top"] = "fullscreen"
    source_type: Literal["ai_image", "stock_video", "upload"] = "ai_image"
    stock_query: str = ""
    status: Literal["pending", "generating", "ready", "error"] = "pending"
    image_filename: Optional[str] = None
    video_filename: Optional[str] = None
    error: Optional[str] = None


class WatermarkConfig(BaseModel):
    enabled: bool = False
    mode: Literal["logo", "text", "both"] = "text"
    text: str = ""
    logo_filename: Optional[str] = None
    pos_x: float = 0.92
    pos_y: float = 0.06
    scale: float = 0.16
    opacity: float = 0.8
    text_color: str = "#F3F1EC"
    layout: Literal["horizontal", "stacked"] = "horizontal"


class TrackPoint(BaseModel):
    t: float
    x: float = 0.5
    y: float = 0.42
    mode: Literal["single", "split-2", "split-3", "grid-4", "wide-2"] = "single"
    s1x: float = 0.28
    s1y: float = 0.42
    s2x: float = 0.72
    s2y: float = 0.42
    speakers: list[dict] = Field(default_factory=list)
    active_speaker: Optional[str] = None
    cut: bool = False
    zoom: float = 1.0


class CameraShot(BaseModel):
    start_offset: float
    end_offset: float
    mode: Literal["single", "split-2", "split-3", "grid-4", "wide-2"] = "single"
    target_x: float = 0.5
    target_y: float = 0.42
    speaker_1_x: float = 0.28
    speaker_1_y: float = 0.42
    speaker_2_x: float = 0.72
    speaker_2_y: float = 0.42
    speakers: list[dict] = Field(default_factory=list)
    active_speaker: Optional[str] = None
    label: str = "Speaker 1"


class ClipStyle(BaseModel):
    aspect_ratio: Literal["9:16", "4:5", "16:9", "1:1"] = "9:16"
    framing_mode: Literal["crop", "blur-fit"] = "crop"
    crop_offset_x: float = 0.0
    podcast_framing: Literal["auto-director", "split-2", "wide-2", "manual"] = "auto-director"
    two_speaker_mode: Literal["split-2", "wide-2"] = "split-2"
    camera_motion: Literal["dynamic", "cinematic", "static"] = "dynamic"
    transition_style: Literal["zoom-through", "whip-pan", "slide-up", "fade"] = "zoom-through"
    show_hook: bool = True
    hook_duration: float = 3.2
    hook_position: Literal["top", "center"] = "top"
    hook_style: Literal["broadcast-card", "kinetic-bold", "quote-callout", "stat-impact"] = "broadcast-card"
    subtitle_preset: Literal["hormozi", "broadcast", "minimal", "off"] = "hormozi"
    subtitle_accent_color: str = "#F5B73B"
    speaker_colored_captions: bool = True
    caption_emojis: bool = False
    progress_bar_enabled: bool = False
    progress_bar_position: Literal["top", "bottom"] = "bottom"
    progress_bar_color: str = "#E86A33"
    dub_enabled: bool = False
    dub_language: Literal["off", "en", "id", "ms", "ja", "ko", "es"] = "off"
    dub_voice: str = "auto"
    dub_mix_mode: Literal["duck_original", "replace"] = "duck_original"
    audio_polish: bool = True
    sfx_enabled: bool = True
    sfx_volume_db: float = -15.0
    bgm_filename: Optional[str] = None
    bgm_volume_db: float = -22.0
    jump_cut_silence: Literal["off", "natural", "tight"] = "off"
    voice_denoise: Literal["off", "light", "studio"] = "off"
    voice_dereverb: bool = False
    cold_open_enabled: bool = False
    cold_open_start: Optional[float] = None
    cold_open_duration: float = 2.6
    subtitle_translate_lang: Literal["off", "en", "id", "ms", "ja", "ko", "es"] = "off"
    subtitle_bilingual: bool = True
    auto_remove_fillers: bool = False
    caption_y_override: Optional[float] = None
    custom_font_filename: Optional[str] = None
    intro_bumper_filename: Optional[str] = None
    outro_bumper_filename: Optional[str] = None
    watermark: WatermarkConfig = Field(default_factory=WatermarkConfig)


class BrandKit(BaseModel):
    id: str
    name: str
    aspect_ratio: Literal["9:16", "4:5", "16:9", "1:1"] = "9:16"
    podcast_framing: Literal["auto-director", "split-2", "wide-2", "manual"] = "auto-director"
    two_speaker_mode: Literal["split-2", "wide-2"] = "split-2"
    camera_motion: Literal["dynamic", "cinematic", "static"] = "dynamic"
    transition_style: Literal["zoom-through", "whip-pan", "slide-up", "fade"] = "zoom-through"
    subtitle_preset: Literal["hormozi", "broadcast", "minimal", "off"] = "hormozi"
    subtitle_accent_color: str = "#F5B73B"
    speaker_colored_captions: bool = True
    caption_emojis: bool = False
    progress_bar_enabled: bool = False
    progress_bar_position: Literal["top", "bottom"] = "bottom"
    progress_bar_color: str = "#E86A33"
    dub_enabled: bool = False
    dub_language: Literal["off", "en", "id", "ms", "ja", "ko", "es"] = "off"
    dub_voice: str = "auto"
    dub_mix_mode: Literal["duck_original", "replace"] = "duck_original"
    audio_polish: bool = True
    sfx_enabled: bool = True
    sfx_volume_db: float = -15.0
    bgm_filename: Optional[str] = None
    bgm_volume_db: float = -22.0
    jump_cut_silence: Literal["off", "natural", "tight"] = "off"
    voice_denoise: Literal["off", "light", "studio"] = "off"
    voice_dereverb: bool = False
    cold_open_enabled: bool = False
    cold_open_duration: float = 2.6
    subtitle_translate_lang: Literal["off", "en", "id", "ms", "ja", "ko", "es"] = "off"
    subtitle_bilingual: bool = True
    auto_remove_fillers: bool = False
    show_hook: bool = True
    hook_duration: float = 3.2
    hook_position: Literal["top", "center"] = "top"
    hook_style: Literal["broadcast-card", "kinetic-bold", "quote-callout", "stat-impact"] = "broadcast-card"
    custom_font_filename: Optional[str] = None
    intro_bumper_filename: Optional[str] = None
    outro_bumper_filename: Optional[str] = None
    watermark: WatermarkConfig = Field(default_factory=WatermarkConfig)


class CreateBrandKitRequest(BaseModel):
    name: str
    aspect_ratio: Literal["9:16", "4:5", "16:9", "1:1"] = "9:16"
    podcast_framing: Literal["auto-director", "split-2", "wide-2", "manual"] = "auto-director"
    two_speaker_mode: Literal["split-2", "wide-2"] = "split-2"
    camera_motion: Literal["dynamic", "cinematic", "static"] = "dynamic"
    transition_style: Literal["zoom-through", "whip-pan", "slide-up", "fade"] = "zoom-through"
    subtitle_preset: Literal["hormozi", "broadcast", "minimal", "off"] = "hormozi"
    subtitle_accent_color: str = "#F5B73B"
    speaker_colored_captions: bool = True
    caption_emojis: bool = False
    progress_bar_enabled: bool = False
    progress_bar_position: Literal["top", "bottom"] = "bottom"
    progress_bar_color: str = "#E86A33"
    dub_enabled: bool = False
    dub_language: Literal["off", "en", "id", "ms", "ja", "ko", "es"] = "off"
    dub_voice: str = "auto"
    dub_mix_mode: Literal["duck_original", "replace"] = "duck_original"
    audio_polish: bool = True
    sfx_enabled: bool = True
    sfx_volume_db: float = -15.0
    bgm_filename: Optional[str] = None
    bgm_volume_db: float = -22.0
    jump_cut_silence: Literal["off", "natural", "tight"] = "off"
    voice_denoise: Literal["off", "light", "studio"] = "off"
    voice_dereverb: bool = False
    cold_open_enabled: bool = False
    cold_open_duration: float = 2.6
    subtitle_translate_lang: Literal["off", "en", "id", "ms", "ja", "ko", "es"] = "off"
    subtitle_bilingual: bool = True
    auto_remove_fillers: bool = False
    show_hook: bool = True
    hook_duration: float = 3.2
    hook_position: Literal["top", "center"] = "top"
    hook_style: Literal["broadcast-card", "kinetic-bold", "quote-callout", "stat-impact"] = "broadcast-card"
    custom_font_filename: Optional[str] = None
    intro_bumper_filename: Optional[str] = None
    outro_bumper_filename: Optional[str] = None
    watermark: WatermarkConfig = Field(default_factory=WatermarkConfig)


class ClipItem(BaseModel):
    id: str
    title: str
    start_time: float
    end_time: float
    viral_score: int = 80
    score_breakdown: ViralScoreBreakdown = Field(default_factory=ViralScoreBreakdown)
    viral_reason: str = ""
    hook_text: str = ""
    hook_subtext: str = ""
    hook_variants: list[str] = Field(default_factory=list)
    cover_filename: Optional[str] = None
    social_caption: str = ""
    platform_copy: dict[str, str] = Field(default_factory=dict)
    hashtags: list[str] = Field(default_factory=list)
    source_credit: str = ""
    broll_cues: list[BrollCue] = Field(default_factory=list)
    camera_shots: list[CameraShot] = Field(default_factory=list)
    track_points: list[TrackPoint] = Field(default_factory=list)
    excluded_word_ranges: list[WordCutRange] = Field(default_factory=list)
    ab_renders: list[AbHookRender] = Field(default_factory=list)
    multi_ratio_renders: list[MultiRatioRender] = Field(default_factory=list)
    dub_audio_filename: Optional[str] = None
    stitch_segments: list[StitchSegment] = Field(default_factory=list)
    translated_captions: list[TranslatedCaptionLine] = Field(default_factory=list)
    style: ClipStyle = Field(default_factory=ClipStyle)
    render_status: Literal["idle", "rendering", "ready", "error"] = "idle"
    render_progress: int = 0
    render_output: Optional[str] = None
    render_error: Optional[str] = None


class ClipUpdate(BaseModel):
    title: Optional[str] = None
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    hook_text: Optional[str] = None
    hook_subtext: Optional[str] = None
    hook_variants: Optional[list[str]] = None
    cover_filename: Optional[str] = None
    social_caption: Optional[str] = None
    platform_copy: Optional[dict[str, str]] = None
    hashtags: Optional[list[str]] = None
    source_credit: Optional[str] = None
    broll_cues: Optional[list[BrollCue]] = None
    camera_shots: Optional[list[CameraShot]] = None
    track_points: Optional[list[TrackPoint]] = None
    excluded_word_ranges: Optional[list[WordCutRange]] = None
    ab_renders: Optional[list[AbHookRender]] = None
    multi_ratio_renders: Optional[list[MultiRatioRender]] = None
    dub_audio_filename: Optional[str] = None
    stitch_segments: Optional[list[StitchSegment]] = None
    translated_captions: Optional[list[TranslatedCaptionLine]] = None
    style: Optional[ClipStyle] = None


class ProjectSummary(BaseModel):
    id: str
    title: str
    source_type: Literal["youtube", "upload"]
    source_url: Optional[str] = None
    status: Literal["queued", "downloading", "transcribing", "analyzing", "ready", "error"]
    stage_message: str = ""
    progress: int = 0
    error: Optional[str] = None
    created_at: str
    updated_at: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    language: Optional[str] = None
    thumbnail_filename: Optional[str] = None
    clip_count: int = 0


class Project(BaseModel):
    id: str
    title: str
    source_type: Literal["youtube", "upload"]
    source_url: Optional[str] = None
    status: Literal["queued", "downloading", "transcribing", "analyzing", "ready", "error"] = "queued"
    stage_message: str = "Menyiapkan proyek..."
    progress: int = 0
    error: Optional[str] = None
    created_at: str
    updated_at: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    language: Optional[str] = None
    video_filename: Optional[str] = None
    audio_filename: Optional[str] = None
    thumbnail_filename: Optional[str] = None
    transcript: list[TranscriptSegment] = Field(default_factory=list)
    context_brief: Optional[ContextBrief] = None
    repurpose_kit: Optional[RepurposeKit] = None
    clips: list[ClipItem] = Field(default_factory=list)


class YouTubeIngestRequest(BaseModel):
    url: str
    target_clips: int = Field(default=5, ge=1, le=12)
    clip_language: Optional[str] = None


class LocalFileIngestRequest(BaseModel):
    file_path: str
    target_clips: int = Field(default=5, ge=1, le=12)


class AnalyzeRequest(BaseModel):
    target_clips: int = Field(default=5, ge=1, le=12)
    custom_angle: str = ""


class AddBrollCueRequest(BaseModel):
    start_offset: float
    end_offset: float
    prompt: str
    reason: str = ""
    motion: Literal["zoom-in", "zoom-out", "pan-left", "pan-right"] = "zoom-in"
    layout: Literal["fullscreen", "pip-top"] = "fullscreen"
    source_type: Literal["ai_image", "stock_video", "upload"] = "ai_image"
    stock_query: str = ""
    video_filename: Optional[str] = None


class OverrideShotRequest(BaseModel):
    shots: list[CameraShot]


class CleanupStorageRequest(BaseModel):
    delete_audio_wavs: bool = True
    delete_unused_watermarks: bool = True
    delete_temp_renders: bool = True
    delete_exports: bool = False


class CreateManualClipRequest(BaseModel):
    title: str
    start_time: float
    end_time: float
    hook_text: str = ""
    hook_subtext: str = ""


class UpdateTranscriptSegmentRequest(BaseModel):
    text: str


class BatchClipsRequest(BaseModel):
    clip_ids: list[str] = Field(default_factory=list)


class BatchApplyStyleRequest(BaseModel):
    source_clip_id: str
    target_clip_ids: list[str] = Field(default_factory=list)


class WordCutsUpdateRequest(BaseModel):
    excluded_word_ranges: list[WordCutRange]
    auto_remove_fillers: Optional[bool] = None


class ClipSearchRequest(BaseModel):
    query: str
    max_results: int = Field(default=5, ge=1, le=10)
    auto_add: bool = False


class TranslateClipRequest(BaseModel):
    target_lang: Literal["en", "id", "ms", "ja", "ko", "es"] = "en"
    bilingual: bool = True


class StitchClipRequest(BaseModel):
    title: str
    segments: list[StitchSegment]
    hook_text: str = ""
    hook_subtext: str = ""


class CreateScheduledPostRequest(BaseModel):
    project_id: str
    clip_id: str
    platform: Literal["youtube_shorts", "tiktok", "instagram_reels", "facebook_reels"] = "tiktok"
    scheduled_at: str
    title: str = ""
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    tiktok_privacy_level: TikTokPrivacyLevel = "SELF_ONLY"
    tiktok_allow_comment: bool = False
    tiktok_allow_duet: bool = False
    tiktok_allow_stitch: bool = False
    tiktok_music_consent: bool = False


class UpdateScheduledPostRequest(BaseModel):
    platform: Optional[Literal["youtube_shorts", "tiktok", "instagram_reels", "facebook_reels"]] = None
    scheduled_at: Optional[str] = None
    title: Optional[str] = None
    caption: Optional[str] = None
    hashtags: Optional[list[str]] = None
    status: Optional[Literal["draft", "scheduled", "published", "failed"]] = None
    tiktok_privacy_level: Optional[TikTokPrivacyLevel] = None
    tiktok_allow_comment: Optional[bool] = None
    tiktok_allow_duet: Optional[bool] = None
    tiktok_allow_stitch: Optional[bool] = None
    tiktok_music_consent: Optional[bool] = None


class EnqueueBatchJobsRequest(BaseModel):
    items: list[dict]


class RenderMultiRatioRequest(BaseModel):
    ratios: list[Literal["9:16", "4:5", "16:9", "1:1"]] = Field(
        default_factory=lambda: ["9:16", "4:5", "1:1", "16:9"]
    )


class GenerateDubRequest(BaseModel):
    target_lang: Literal["en", "id", "ms", "ja", "ko", "es"] = "en"
    voice: str = "auto"
    mix_mode: Literal["duck_original", "replace"] = "duck_original"


OAuthProvider = Literal["youtube", "tiktok", "instagram", "facebook"]


class OAuthConnectionStatus(BaseModel):
    provider: OAuthProvider
    connected: bool = False
    account_name: str = ""
    expires_at: Optional[str] = None
    has_client_config: bool = False
    scopes: list[str] = Field(default_factory=list)


class FontAssetItem(BaseModel):
    filename: str
    display_name: str
    size_bytes: int


class BumperAssetItem(BaseModel):
    filename: str
    size_bytes: int
    duration: float = 0.0
    width: int = 0
    height: int = 0

export type LlmProvider = "antigravity_cli" | "gemini" | "openai" | "anthropic";
export type ImageProvider = "antigravity_cli" | "gemini" | "openai";
export type WhisperModel = "tiny" | "base" | "small" | "medium" | "large-v3";
export type WhisperLanguage = "auto" | "id" | "en";
export type AsrEngine = "auto" | "mlx-whisper" | "faster-whisper";
export type HookStyle = "broadcast-card" | "kinetic-bold" | "quote-callout" | "stat-impact";
export type CameraShotMode = "single" | "split-2" | "split-3" | "grid-4" | "wide-2";
export type BrollSourceType = "ai_image" | "stock_video" | "upload";
export type VoiceDenoiseMode = "off" | "light" | "studio";
export type TranslateLang = "off" | "en" | "id" | "ms" | "ja" | "ko" | "es";
export type PublishPlatform = "youtube_shorts" | "tiktok" | "instagram_reels" | "facebook_reels";
export type AspectRatio = "9:16" | "4:5" | "16:9" | "1:1";
export type DubMixMode = "duck_original" | "replace";
export type OAuthProvider = "youtube" | "tiktok" | "instagram" | "facebook";

export type TikTokPrivacyLevel =
  | "PUBLIC_TO_EVERYONE"
  | "MUTUAL_FOLLOW_FRIENDS"
  | "FOLLOWER_OF_CREATOR"
  | "SELF_ONLY"
  | "INBOX_DRAFT";

export interface TikTokCreatorInfo {
  connected: boolean;
  creator_username: string;
  creator_nickname: string;
  creator_avatar_url: string;
  privacy_level_options: string[];
  comment_disabled: boolean;
  duet_disabled: boolean;
  stitch_disabled: boolean;
  max_video_post_duration_sec: number;
  error?: string | null;
}

export interface OAuthConnectionStatus {
  provider: OAuthProvider;
  connected: boolean;
  account_name: string;
  expires_at?: string | null;
  has_client_config: boolean;
  scopes: string[];
}

export interface FontAssetItem {
  filename: string;
  display_name: string;
  size_bytes: number;
}

export interface BumperAssetItem {
  filename: string;
  size_bytes: number;
  duration: number;
  width: number;
  height: number;
}

export interface AppSettings {
  llm_provider: LlmProvider;
  llm_model: string;
  image_provider: ImageProvider;
  image_model: string;
  agy_cli_path: string;
  gemini_api_key: string;
  openai_api_key: string;
  openai_base_url: string;
  anthropic_api_key: string;
  whisper_model: WhisperModel;
  whisper_language: WhisperLanguage;
  asr_engine: AsrEngine;
  pexels_api_key: string;
  pixabay_api_key: string;
  has_agy_cli: boolean;
  agy_cli_resolved: string;
  has_gemini_key: boolean;
  has_openai_key: boolean;
  has_anthropic_key: boolean;
  has_pexels_key: boolean;
  has_pixabay_key: boolean;
  watch_folder_enabled?: boolean;
  watch_folder_path?: string;
  watch_folder_brand_kit_id?: string | null;
  watch_folder_auto_render_top_n?: number;
  publish_webhook_url?: string;
  youtube_oauth_token?: string;
  has_youtube_token?: boolean;
  youtube_client_id?: string;
  youtube_client_secret?: string;
  has_youtube_client_secret?: boolean;
  youtube_data_api_key_encrypted?: string;
  tiktok_client_key?: string;
  tiktok_client_secret?: string;
  has_tiktok_client_secret?: boolean;
  meta_app_id?: string;
  meta_app_secret?: string;
  has_meta_app_secret?: boolean;
}

export interface WordTimestamp {
  word: string;
  start: number;
  end: number;
  speaker?: string | null;
}

export interface TranscriptSegment {
  id: number;
  start: number;
  end: number;
  text: string;
  speaker?: string | null;
  overlap?: boolean;
  words: WordTimestamp[];
}

export interface WordCutRange {
  start: number;
  end: number;
  reason: "manual" | "filler";
  text: string;
}

export interface AbHookRender {
  variant_index: number;
  hook_text: string;
  filename: string;
  created_at?: string;
}

export interface MultiRatioRender {
  aspect_ratio: AspectRatio;
  filename: string;
  width: number;
  height: number;
  created_at?: string;
}

export interface StitchSegment {
  start_time: number;
  end_time: number;
  label?: string;
}

export interface TranslatedCaptionLine {
  start: number;
  end: number;
  original: string;
  translated: string;
  speaker?: string | null;
}

export interface YoutubeChapter {
  timestamp: string;
  start_sec: number;
  title: string;
}

export interface LinkedinSlide {
  slide_number: number;
  headline: string;
  body: string;
}

export interface RepurposeKit {
  generated_at?: string;
  youtube_chapters: YoutubeChapter[];
  x_thread: string[];
  linkedin_carousel: LinkedinSlide[];
  show_notes: string;
  newsletter_draft: string;
}

export interface ScheduledPost {
  id: string;
  project_id: string;
  clip_id: string;
  platform: PublishPlatform;
  scheduled_at: string;
  title: string;
  caption: string;
  hashtags: string[];
  status: "draft" | "scheduled" | "published" | "failed";
  publish_url?: string | null;
  error?: string | null;
  tiktok_privacy_level?: TikTokPrivacyLevel;
  tiktok_allow_comment?: boolean;
  tiktok_allow_duet?: boolean;
  tiktok_allow_stitch?: boolean;
  tiktok_music_consent?: boolean;
  tiktok_publish_id?: string | null;
  tiktok_publish_status?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface BatchJobItem {
  id: string;
  source_type: "youtube" | "file";
  source: string;
  target_clips: number;
  brand_kit_id?: string | null;
  auto_render_top_n: number;
  status: "queued" | "running" | "done" | "error";
  project_id?: string | null;
  message: string;
  error?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface ClipSearchResultItem {
  title: string;
  start_time: number;
  end_time: number;
  viral_score: number;
  viral_reason: string;
  hook_text: string;
  hook_subtext: string;
  hook_variants?: string[];
  match_reason?: string;
}

export interface DesktopRuntimeInfo {
  version: string;
  isPackaged: boolean;
  bundledFfmpeg: boolean;
  bundledPython: boolean;
  mode: string;
}

export interface ContextBrief {
  core_topic: string;
  summary: string;
  target_audience: string;
  tone: string;
  key_themes: string[];
  narrative_arc: string;
}

export interface ViralScoreBreakdown {
  hook_strength: number;
  retention_pacing: number;
  emotional_trigger: number;
  standalone_clarity: number;
}

export interface BrollCue {
  id: string;
  start_offset: number;
  end_offset: number;
  prompt: string;
  reason: string;
  motion: "zoom-in" | "zoom-out" | "pan-left" | "pan-right";
  layout: "fullscreen" | "pip-top";
  source_type?: BrollSourceType;
  stock_query?: string;
  status: "pending" | "generating" | "ready" | "error";
  image_filename: string | null;
  video_filename?: string | null;
  error: string | null;
}

export interface WatermarkConfig {
  enabled: boolean;
  mode: "logo" | "text" | "both";
  text: string;
  logo_filename: string | null;
  pos_x: number;
  pos_y: number;
  scale: number;
  opacity: number;
  text_color: string;
  layout: "horizontal" | "stacked";
}

export interface SpeakerCoord {
  x: number;
  y: number;
  label?: string;
}

export interface TrackPoint {
  t: number;
  x: number;
  y: number;
  mode: CameraShotMode;
  s1x: number;
  s1y: number;
  s2x: number;
  s2y: number;
  speakers?: SpeakerCoord[];
  active_speaker?: string | null;
  cut: boolean;
  zoom?: number;
}

export interface CameraShot {
  start_offset: number;
  end_offset: number;
  mode: CameraShotMode;
  target_x: number;
  target_y: number;
  speaker_1_x: number;
  speaker_1_y: number;
  speaker_2_x: number;
  speaker_2_y: number;
  speakers?: SpeakerCoord[];
  active_speaker?: string | null;
  label: string;
}

export interface ClipStyle {
  aspect_ratio: AspectRatio;
  framing_mode: "crop" | "blur-fit";
  crop_offset_x: number;
  podcast_framing?: "auto-director" | "split-2" | "wide-2" | "manual";
  two_speaker_mode?: "split-2" | "wide-2";
  camera_motion?: "dynamic" | "cinematic" | "static";
  transition_style?: "zoom-through" | "whip-pan" | "slide-up" | "fade";
  show_hook: boolean;
  hook_duration: number;
  hook_position: "top" | "center";
  hook_style?: HookStyle;
  subtitle_preset: "hormozi" | "broadcast" | "minimal" | "off";
  subtitle_accent_color: string;
  speaker_colored_captions?: boolean;
  caption_emojis?: boolean;
  progress_bar_enabled?: boolean;
  progress_bar_position?: "top" | "bottom";
  progress_bar_color?: string;
  dub_enabled?: boolean;
  dub_language?: TranslateLang;
  dub_voice?: string;
  dub_mix_mode?: DubMixMode;
  audio_polish?: boolean;
  sfx_enabled?: boolean;
  sfx_volume_db?: number;
  bgm_filename?: string | null;
  bgm_volume_db?: number;
  jump_cut_silence?: "off" | "natural" | "tight";
  voice_denoise?: VoiceDenoiseMode;
  voice_dereverb?: boolean;
  cold_open_enabled?: boolean;
  cold_open_start?: number | null;
  cold_open_duration?: number;
  subtitle_translate_lang?: TranslateLang;
  subtitle_bilingual?: boolean;
  auto_remove_fillers?: boolean;
  caption_y_override?: number | null;
  custom_font_filename?: string | null;
  intro_bumper_filename?: string | null;
  outro_bumper_filename?: string | null;
  watermark?: WatermarkConfig;
}

export interface BrandKit {
  id: string;
  name: string;
  aspect_ratio: AspectRatio;
  podcast_framing: "auto-director" | "split-2" | "wide-2" | "manual";
  two_speaker_mode: "split-2" | "wide-2";
  camera_motion: "dynamic" | "cinematic" | "static";
  transition_style: "zoom-through" | "whip-pan" | "slide-up" | "fade";
  subtitle_preset: "hormozi" | "broadcast" | "minimal" | "off";
  subtitle_accent_color: string;
  speaker_colored_captions?: boolean;
  caption_emojis?: boolean;
  progress_bar_enabled?: boolean;
  progress_bar_position?: "top" | "bottom";
  progress_bar_color?: string;
  dub_enabled?: boolean;
  dub_language?: TranslateLang;
  dub_voice?: string;
  dub_mix_mode?: DubMixMode;
  audio_polish: boolean;
  sfx_enabled?: boolean;
  sfx_volume_db?: number;
  bgm_filename?: string | null;
  bgm_volume_db?: number;
  jump_cut_silence: "off" | "natural" | "tight";
  voice_denoise?: VoiceDenoiseMode;
  voice_dereverb?: boolean;
  cold_open_enabled?: boolean;
  cold_open_start?: number | null;
  cold_open_duration?: number;
  subtitle_translate_lang?: TranslateLang;
  subtitle_bilingual?: boolean;
  auto_remove_fillers?: boolean;
  show_hook: boolean;
  hook_duration: number;
  hook_position: "top" | "center";
  hook_style?: HookStyle;
  custom_font_filename?: string | null;
  intro_bumper_filename?: string | null;
  outro_bumper_filename?: string | null;
  watermark: WatermarkConfig;
}

export interface ClipItem {
  id: string;
  title: string;
  start_time: number;
  end_time: number;
  viral_score: number;
  score_breakdown: ViralScoreBreakdown;
  viral_reason: string;
  hook_text: string;
  hook_subtext: string;
  hook_variants?: string[];
  cover_filename?: string | null;
  social_caption?: string;
  platform_copy?: Record<string, string>;
  hashtags?: string[];
  source_credit?: string;
  broll_cues: BrollCue[];
  camera_shots?: CameraShot[];
  track_points?: TrackPoint[];
  excluded_word_ranges?: WordCutRange[];
  ab_renders?: AbHookRender[];
  multi_ratio_renders?: MultiRatioRender[];
  dub_audio_filename?: string | null;
  stitch_segments?: StitchSegment[];
  translated_captions?: TranslatedCaptionLine[];
  style: ClipStyle;
  render_status: "idle" | "rendering" | "ready" | "error";
  render_progress: number;
  render_output: string | null;
  render_error: string | null;
}

export interface StorageProjectStat {
  id: string;
  title: string;
  total_bytes: number;
  audio_wav_bytes: number;
  exports_bytes: number;
}

export interface StorageStats {
  total_bytes: number;
  projects_bytes: number;
  watermarks_bytes: number;
  bgm_bytes: number;
  audio_wav_bytes: number;
  temp_render_bytes: number;
  exports_bytes?: number;
  projects: StorageProjectStat[];
}

export interface StorageCleanupResult {
  freed_bytes: number;
  removed_files: number;
}

export interface DeleteRenderResult {
  freed_bytes: number;
  removed_files: number;
  clip: ClipItem;
}

export interface BatchDeleteRendersResult {
  freed_bytes: number;
  removed_files: number;
  project: Project;
}

export interface BgmItem {
  filename: string;
  size_bytes: number;
}

export interface WaveformResponse {
  peaks: number[];
  count: number;
}

export interface ExportPackResponse {
  zip_filename: string;
  download_url: string;
}

export type ProjectStatus =
  | "queued"
  | "downloading"
  | "transcribing"
  | "analyzing"
  | "ready"
  | "error";

export interface ProjectSummary {
  id: string;
  title: string;
  source_type: "youtube" | "upload";
  source_url: string | null;
  status: ProjectStatus;
  stage_message: string;
  progress: number;
  error: string | null;
  created_at: string;
  updated_at: string;
  duration: number;
  width: number;
  height: number;
  language: string | null;
  thumbnail_filename: string | null;
  clip_count: number;
}

export interface Project {
  id: string;
  title: string;
  source_type: "youtube" | "upload";
  source_url: string | null;
  status: ProjectStatus;
  stage_message: string;
  progress: number;
  error: string | null;
  created_at: string;
  updated_at: string;
  duration: number;
  width: number;
  height: number;
  language: string | null;
  video_filename: string | null;
  audio_filename: string | null;
  thumbnail_filename: string | null;
  transcript: TranscriptSegment[];
  context_brief: ContextBrief | null;
  repurpose_kit?: RepurposeKit | null;
  clips: ClipItem[];
}

export interface DesktopPickedFile {
  path: string;
  name: string;
  size: number;
}

export interface KlipDeskDesktopBridge {
  isDesktop: boolean;
  platform: string;
  version?: string;
  apiBaseUrl: string;
  pickVideoFile: () => Promise<DesktopPickedFile | null>;
  pickAudioFile?: () => Promise<DesktopPickedFile | null>;
  pickFolder?: () => Promise<string | null>;
  checkUpdates?: () => Promise<{
    version: string;
    status: string;
    message: string;
    isPackaged?: boolean;
    bundledFfmpeg?: boolean;
    bundledPython?: boolean;
  }>;
  getRuntimeInfo?: () => Promise<DesktopRuntimeInfo>;
  revealInFinder: (filePath: string) => Promise<boolean>;
  openExternal: (url: string) => Promise<boolean>;
  openLogsFolder?: () => Promise<boolean>;
  setYouTubeApiKey?: (key: string) => Promise<{ configured: boolean }>;
  testYouTubeApiKey?: () => Promise<{ configured: boolean }>;
  clearYouTubeApiKey?: () => Promise<{ configured: boolean }>;
  refreshViralRadar?: (request: {
    keywords: string[];
    region_code: string;
    language_code: string;
    max_results?: number;
    published_within?: string;
    min_duration_seconds?: number;
    max_duration_seconds?: number;
    category_id?: string;
    radar?: unknown;
  }) => Promise<Array<Record<string, unknown>>>;
  onMenuAction: (cb: (action: "open-settings" | "new-video" | "pick-video") => void) => () => void;
}

declare global {
  interface Window {
    klipdeskDesktop?: KlipDeskDesktopBridge;
  }
}

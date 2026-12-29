import type {
  AbHookRender,
  AppSettings,
  AspectRatio,
  BatchDeleteRendersResult,
  BatchJobItem,
  BgmItem,
  BrandKit,
  BrollCue,
  BumperAssetItem,
  CameraShot,
  ClipItem,
  ClipSearchResultItem,
  DeleteRenderResult,
  DubMixMode,
  ExportPackResponse,
  FontAssetItem,
  MultiRatioRender,
  OAuthConnectionStatus,
  OAuthProvider,
  Project,
  ProjectSummary,
  PublishPlatform,
  RepurposeKit,
  ScheduledPost,
  StitchSegment,
  StorageCleanupResult,
  StorageStats,
  TikTokCreatorInfo,
  TikTokPrivacyLevel,
  TranscriptSegment,
  TranslateLang,
  WatermarkConfig,
  WaveformResponse,
  WordCutRange,
} from "../types";
export interface ViralVideo { video_id:string; title:string; youtube_url:string; channel_title:string; view_count:number; momentum_score:number; is_bookmarked?:boolean }
export const viralRadarApi = {
  list: () => request<any[]>('/api/viral-radars'),
  videos: (id:string, sort:string) => request<ViralVideo[]>(`/api/viral-radars/${id}/videos?sort=${sort}`),
  refresh: (id:string) => request<ViralVideo[]>(`/api/viral-radars/${id}/refresh`, {method:'POST'}),
  flag: (id:string, video:string, payload:object) => request(`/api/viral-radars/${id}/videos/${video}`, {method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}),
};
export const viralRadar = viralRadarApi;

function apiOrigin(): string {
  return window.klipdeskDesktop?.apiBaseUrl || "";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${apiOrigin()}${path}`, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    const bodyText = typeof res.text === "function" ? await res.text().catch(() => "") : "";
    if (bodyText) {
      try {
        const data = JSON.parse(bodyText);
        detail = data.detail || data.message || detail;
      } catch {
        detail = bodyText.slice(0, 240);
      }
    } else if (typeof res.json === "function") {
      try {
        const data = await res.json();
        detail = data.detail || data.message || detail;
      } catch {
        // keep HTTP status fallback
      }
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export function mediaUrl(projectId: string, filename: string | null | undefined): string {
  if (!filename) return "";
  return `${apiOrigin()}/api/media/${encodeURIComponent(projectId)}/${filename}`;
}

export const getMediaUrl = mediaUrl;

export function watermarkUrl(filename: string | null | undefined): string {
  if (!filename) return "";
  return `${apiOrigin()}/api/watermarks/${encodeURIComponent(filename)}`;
}

export function bgmUrl(filename: string | null | undefined): string {
  if (!filename) return "";
  return `${apiOrigin()}/api/bgm/${encodeURIComponent(filename)}`;
}

export function getFontUrl(filename: string | null | undefined): string {
  if (!filename) return "";
  return `${apiOrigin()}/api/fonts/${encodeURIComponent(filename)}`;
}

export function getBumperUrl(filename: string | null | undefined): string {
  if (!filename) return "";
  return `${apiOrigin()}/api/bumpers/${encodeURIComponent(filename)}`;
}

export function resolveApiUrl(path: string): string {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  return `${apiOrigin()}${path}`;
}

export interface DetectFillersResponse {
  filler_ranges: WordCutRange[];
  excluded_word_ranges: WordCutRange[];
  trimmed_seconds: number;
  clip: ClipItem;
  ranges?: WordCutRange[];
  detected?: WordCutRange[];
  fillers?: WordCutRange[];
  count?: number;
  applied?: boolean;
}

export interface RenderAbHooksResponse {
  status?: string;
  started?: boolean;
  clip_id?: string;
  count?: number;
  renders?: AbHookRender[];
  clip?: ClipItem;
}

export interface RenderMultiRatioResponse {
  status?: string;
  started?: boolean;
  project_id?: string;
  clip_id?: string;
  ratios?: AspectRatio[];
  renders?: MultiRatioRender[];
  clip?: ClipItem;
}

export interface GenerateClipDubResponse {
  filename?: string;
  dub_audio_filename?: string | null;
  engine?: string;
  segments_count?: number;
  duration?: number;
  clip?: ClipItem;
}

export interface SuggestColdOpenResponse {
  cold_open_start: number;
  cold_open_duration: number;
  clip?: ClipItem;
  start_offset?: number;
  end_offset?: number;
  duration?: number;
}

export interface ClipSearchResponse {
  query?: string;
  results: ClipSearchResultItem[];
  added_clips?: ClipItem[];
}

export interface EnqueueAutopilotJobInput {
  source_type: "youtube" | "file";
  source: string;
  target_clips?: number;
  brand_kit_id?: string | null;
  auto_render_top_n?: number;
}

export interface CreateScheduledPostInput {
  project_id: string;
  clip_id: string;
  platform: PublishPlatform;
  scheduled_at: string;
  title?: string;
  caption?: string;
  hashtags?: string[];
  tiktok_privacy_level?: TikTokPrivacyLevel;
  tiktok_allow_comment?: boolean;
  tiktok_allow_duet?: boolean;
  tiktok_allow_stitch?: boolean;
  tiktok_music_consent?: boolean;
}

export interface UpdateScheduledPostInput {
  platform?: PublishPlatform;
  scheduled_at?: string;
  title?: string;
  caption?: string;
  hashtags?: string[];
  status?: ScheduledPost["status"];
  tiktok_privacy_level?: TikTokPrivacyLevel;
  tiktok_allow_comment?: boolean;
  tiktok_allow_duet?: boolean;
  tiktok_allow_stitch?: boolean;
  tiktok_music_consent?: boolean;
}

export interface RefreshTikTokPublishStatusResponse {
  post: ScheduledPost;
  tiktok_status: {
    publish_id: string;
    status: string;
    fail_reason?: string | null;
  };
}

function unwrapArray<T>(raw: unknown, keys: string[]): T[] {
  if (Array.isArray(raw)) return raw as T[];
  if (raw && typeof raw === "object") {
    const record = raw as Record<string, unknown>;
    for (const key of keys) {
      if (Array.isArray(record[key])) {
        return record[key] as T[];
      }
    }
  }
  return [];
}

function unwrapRepurposeKit(raw: unknown): RepurposeKit | null {
  if (!raw || typeof raw !== "object") return null;
  const record = raw as Record<string, unknown>;
  if ("repurpose_kit" in record) {
    return (record.repurpose_kit as RepurposeKit | null) ?? null;
  }
  if ("youtube_chapters" in record || "x_thread" in record || "show_notes" in record) {
    return raw as RepurposeKit;
  }
  return null;
}

export const api = {
  viralRadarList: viralRadarApi.list,
  listViralRadars: viralRadarApi.list,
  listViralVideos: viralRadarApi.videos,
  refreshViralRadar: viralRadarApi.refresh,
  flagViralVideo: viralRadarApi.flag,
  health: () => request<{ status: string; ffmpeg: boolean }>("/api/health"),

  eventsUrl: () => `${apiOrigin()}/api/events`,

  getStorageStats: () => request<StorageStats>("/api/storage/stats"),

  cleanupStorage: (options?: {
    delete_audio_wavs?: boolean;
    delete_unused_watermarks?: boolean;
    delete_temp_renders?: boolean;
    delete_exports?: boolean;
  }) =>
    request<StorageCleanupResult>("/api/storage/cleanup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(options ?? {}),
    }),

  getSettings: () => request<AppSettings>("/api/settings"),

  updateSettings: (payload: Partial<AppSettings>) =>
    request<AppSettings>("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  testSettings: () =>
    request<{ ok: boolean; provider: string; model: string; status: string }>(
      "/api/settings/test",
      { method: "POST" },
    ),

  listProjects: () => request<ProjectSummary[]>("/api/projects"),

  getProject: (id: string) => request<Project>(`/api/projects/${encodeURIComponent(id)}`),

  deleteProject: (id: string) =>
    request<{ deleted: boolean; id: string }>(`/api/projects/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),

  ingestYouTube: (url: string, target_clips: number) =>
    request<Project>("/api/projects/youtube", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, target_clips }),
    }),

  ingestUpload: (file: File, targetClips: number) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("target_clips", String(targetClips));
    return request<Project>("/api/projects/upload", {
      method: "POST",
      body: fd,
    });
  },

  ingestLocalPath: (file_path: string, target_clips: number) =>
    request<Project>("/api/projects/local-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_path, target_clips }),
    }),

  getClipOutputPath: (projectId: string, clipId: string) =>
    request<{ path: string }>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/output-path`,
    ),

  reanalyzeProject: (projectId: string, target_clips: number, custom_angle: string) =>
    request<{ started: boolean }>(`/api/projects/${encodeURIComponent(projectId)}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target_clips, custom_angle }),
    }),

  retryProject: (projectId: string) =>
    request<{ started: boolean }>(`/api/projects/${encodeURIComponent(projectId)}/retry`, {
      method: "POST",
    }),

  updateClip: (
    projectId: string,
    clipId: string,
    payload: Partial<
      Pick<
        ClipItem,
        | "title"
        | "start_time"
        | "end_time"
        | "hook_text"
        | "hook_subtext"
        | "hook_variants"
        | "cover_filename"
        | "social_caption"
        | "platform_copy"
        | "hashtags"
        | "source_credit"
        | "broll_cues"
        | "camera_shots"
        | "track_points"
        | "excluded_word_ranges"
        | "ab_renders"
        | "multi_ratio_renders"
        | "dub_audio_filename"
        | "stitch_segments"
        | "translated_captions"
        | "style"
      >
    >,
  ) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  generateClipCaption: (projectId: string, clipId: string) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/generate-caption`,
      { method: "POST" },
    ),

  trackClipFaces: (projectId: string, clipId: string) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/track-faces`,
      { method: "POST" },
    ),

  resetClipCamera: (projectId: string, clipId: string) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/reset-camera`,
      { method: "POST" },
    ),

  getClipWaveform: (projectId: string, clipId: string, bars = 160) =>
    request<WaveformResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/waveform?bars=${encodeURIComponent(String(bars))}`,
    ),

  overrideClipShots: (projectId: string, clipId: string, shots: CameraShot[]) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/shots`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ shots }),
      },
    ),

  generateClipCover: (projectId: string, clipId: string) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/cover`,
      { method: "POST" },
    ),

  srtDownloadUrl: (projectId: string, clipId: string) =>
    `${apiOrigin()}/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/srt`,

  createExportPack: (projectId: string, clipId: string) =>
    request<ExportPackResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/export-pack`,
      { method: "POST" },
    ),

  listBgm: () => request<BgmItem[]>("/api/bgm"),

  uploadBgm: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<BgmItem>("/api/bgm/upload", {
      method: "POST",
      body: fd,
    });
  },

  importBgmPath: (filePath: string) =>
    request<BgmItem>("/api/bgm/import-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ file_path: filePath }),
    }),

  deleteBgm: (filename: string) =>
    request<{ deleted: boolean; filename: string }>(`/api/bgm/${encodeURIComponent(filename)}`, {
      method: "DELETE",
    }),

  addBrollCue: (
    projectId: string,
    clipId: string,
    payload: {
      start_offset: number;
      end_offset: number;
      prompt: string;
      reason: string;
      motion: BrollCue["motion"];
      layout: BrollCue["layout"];
      source_type?: BrollCue["source_type"];
      stock_query?: string;
      video_filename?: string | null;
    },
  ) =>
    request<BrollCue>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/broll`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  deleteBrollCue: (projectId: string, clipId: string, cueId: string) =>
    request<{ deleted: boolean }>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/broll/${encodeURIComponent(cueId)}`,
      { method: "DELETE" },
    ),

  generateBroll: (projectId: string, clipId: string, cueId: string) =>
    request<{ started: boolean }>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/broll/${encodeURIComponent(cueId)}/generate`,
      { method: "POST" },
    ),

  uploadBrollImage: (projectId: string, clipId: string, cueId: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<BrollCue>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/broll/${encodeURIComponent(cueId)}/upload`,
      { method: "POST", body: fd },
    );
  },

  uploadWatermarkLogo: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<{ filename: string; width: number; height: number }>("/api/watermarks/upload", {
      method: "POST",
      body: fd,
    });
  },

  applyWatermarkToProject: (projectId: string, watermark: WatermarkConfig) =>
    request<{ updated: number; project: Project }>(
      `/api/projects/${encodeURIComponent(projectId)}/apply-watermark`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(watermark),
      },
    ),

  renderClip: (projectId: string, clipId: string) =>
    request<{ started: boolean }>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/render`,
      { method: "POST" },
    ),

  deleteClipRender: (
    projectId: string,
    clipId: string,
    scope: "main" | "ab" | "multi_ratio" | "all" = "all",
    filename?: string,
  ): Promise<DeleteRenderResult> =>
    request<DeleteRenderResult>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/render?scope=${scope}${filename ? `&filename=${encodeURIComponent(filename)}` : ""}`,
      { method: "DELETE" },
    ),

  listBrandKits: () => request<BrandKit[]>("/api/brand-kits"),

  createBrandKit: (payload: Omit<BrandKit, "id">) =>
    request<BrandKit>("/api/brand-kits", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteBrandKit: (kitId: string) =>
    request<{ deleted: boolean; id: string }>(`/api/brand-kits/${encodeURIComponent(kitId)}`, {
      method: "DELETE",
    }),

  createManualClip: (
    projectId: string,
    payload: {
      title: string;
      start_time: number;
      end_time: number;
      hook_text?: string;
      hook_subtext?: string;
    },
  ) =>
    request<ClipItem>(`/api/projects/${encodeURIComponent(projectId)}/clips`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteClip: (projectId: string, clipId: string) =>
    request<{ deleted: boolean; clip_id: string }>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}`,
      { method: "DELETE" },
    ),

  updateTranscriptSegment: (projectId: string, segmentId: number, text: string) =>
    request<TranscriptSegment>(
      `/api/projects/${encodeURIComponent(projectId)}/transcript/${encodeURIComponent(String(segmentId))}`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      },
    ),

  batchRender: (projectId: string, clipIds: string[]) =>
    request<{ started: boolean; project_id: string; clip_ids: string[]; count: number }>(
      `/api/projects/${encodeURIComponent(projectId)}/batch/render`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_ids: clipIds }),
      },
    ),

  batchCaptions: (projectId: string, clipIds: string[]) =>
    request<{ started: boolean; project_id: string; clip_ids: string[]; count: number }>(
      `/api/projects/${encodeURIComponent(projectId)}/batch/captions`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_ids: clipIds }),
      },
    ),

  batchApplyStyle: (projectId: string, sourceClipId: string, targetClipIds: string[]) =>
    request<{ updated: number; project: Project }>(
      `/api/projects/${encodeURIComponent(projectId)}/batch/apply-style`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_clip_id: sourceClipId, target_clip_ids: targetClipIds }),
      },
    ),

  batchDeleteClipRenders: (
    projectId: string,
    clipIds: string[],
  ): Promise<BatchDeleteRendersResult> =>
    request<BatchDeleteRendersResult>(
      `/api/projects/${encodeURIComponent(projectId)}/batch/delete-renders`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip_ids: clipIds }),
      },
    ),

  // Wave 2 Studio Pro REST endpoints
  detectFillers: (projectId: string, clipId: string, apply = false) =>
    request<DetectFillersResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/detect-fillers`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ apply }),
      },
    ),

  updateWordCuts: (
    projectId: string,
    clipId: string,
    excluded_word_ranges: WordCutRange[],
    auto_remove_fillers?: boolean,
  ) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/word-cuts`,
      {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          auto_remove_fillers === undefined
            ? { excluded_word_ranges }
            : { excluded_word_ranges, auto_remove_fillers },
        ),
      },
    ),

  renderAbHooks: (projectId: string, clipId: string) =>
    request<RenderAbHooksResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/render-ab-hooks`,
      { method: "POST" },
    ),

  getAbHookVideoUrl: (projectId: string, clipId: string, filename: string) =>
    `${apiOrigin()}/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/ab/${encodeURIComponent(filename)}`,

  reDiarizeProject: (projectId: string) =>
    request<Project>(`/api/projects/${encodeURIComponent(projectId)}/re-diarize`, {
      method: "POST",
    }),

  suggestColdOpen: (projectId: string, clipId: string) =>
    request<SuggestColdOpenResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/suggest-cold-open`,
      { method: "POST" },
    ),

  createStitchedClip: (
    projectId: string,
    payload: {
      title: string;
      segments: StitchSegment[];
      hook_text?: string;
      hook_subtext?: string;
    },
  ) =>
    request<ClipItem>(`/api/projects/${encodeURIComponent(projectId)}/clips/stitch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  searchClipsByPrompt: async (
    projectId: string,
    query: string,
    max_results = 5,
    auto_add = false,
  ): Promise<ClipSearchResponse> => {
    const raw = await request<unknown>(
      `/api/projects/${encodeURIComponent(projectId)}/search-clips`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, max_results, auto_add }),
      },
    );
    if (Array.isArray(raw)) {
      return { query, results: raw as ClipSearchResultItem[] };
    }
    const record = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
    const results = unwrapArray<ClipSearchResultItem>(record, ["results", "moments", "items"]);
    const added = unwrapArray<ClipItem>(record, ["added_clips", "clips"]);
    return {
      query: typeof record.query === "string" ? record.query : query,
      results,
      added_clips: added.length > 0 ? added : undefined,
    };
  },

  translateClipSubtitles: (
    projectId: string,
    clipId: string,
    target_lang: Exclude<TranslateLang, "off">,
    bilingual = true,
  ) =>
    request<ClipItem>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/translate`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target_lang, bilingual }),
      },
    ),

  getRepurposeKit: async (projectId: string): Promise<RepurposeKit | null> => {
    const raw = await request<unknown>(
      `/api/projects/${encodeURIComponent(projectId)}/repurpose`,
    );
    return unwrapRepurposeKit(raw);
  },

  generateRepurposeKit: async (projectId: string): Promise<RepurposeKit> => {
    const raw = await request<unknown>(
      `/api/projects/${encodeURIComponent(projectId)}/repurpose`,
      { method: "POST" },
    );
    const kit = unwrapRepurposeKit(raw);
    if (!kit) {
      throw new Error("Respons Repurpose Kit dari server kosong.");
    }
    return kit;
  },

  getAutopilotQueue: async (): Promise<BatchJobItem[]> => {
    const raw = await request<unknown>("/api/autopilot/queue");
    return unwrapArray<BatchJobItem>(raw, ["jobs", "items", "queue"]);
  },

  enqueueAutopilotJobs: async (items: EnqueueAutopilotJobInput[]): Promise<BatchJobItem[]> => {
    const raw = await request<unknown>("/api/autopilot/queue", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    return unwrapArray<BatchJobItem>(raw, ["jobs", "created", "items", "enqueued"]);
  },

  deleteAutopilotJob: (jobId: string) =>
    request<{ deleted: boolean; id?: string; job_id?: string }>(
      `/api/autopilot/queue/${encodeURIComponent(jobId)}`,
      { method: "DELETE" },
    ),

  clearFinishedAutopilotJobs: () =>
    request<{ cleared?: number; removed?: number }>("/api/autopilot/queue/clear", {
      method: "POST",
    }),

  scanWatchFolderNow: async (): Promise<{ enqueued: BatchJobItem[]; jobs: BatchJobItem[]; count: number }> => {
    const raw = await request<unknown>("/api/autopilot/watch-folder/scan", {
      method: "POST",
    });
    const list = unwrapArray<BatchJobItem>(raw, ["jobs", "enqueued", "added", "items"]);
    const rec = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
    const count =
      typeof rec.enqueued === "number"
        ? rec.enqueued
        : typeof rec.count === "number"
          ? rec.count
          : list.length;
    return { enqueued: list, jobs: list, count };
  },

  listScheduledPosts: async (): Promise<ScheduledPost[]> => {
    const raw = await request<unknown>("/api/calendar");
    return unwrapArray<ScheduledPost>(raw, ["posts", "items"]);
  },

  createScheduledPost: (payload: CreateScheduledPostInput) =>
    request<ScheduledPost>("/api/calendar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  updateScheduledPost: (postId: string, payload: UpdateScheduledPostInput) =>
    request<ScheduledPost>(`/api/calendar/${encodeURIComponent(postId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),

  deleteScheduledPost: (postId: string) =>
    request<{ deleted: boolean; id?: string }>(`/api/calendar/${encodeURIComponent(postId)}`, {
      method: "DELETE",
    }),

  publishScheduledPostNow: (postId: string) =>
    request<ScheduledPost>(`/api/calendar/${encodeURIComponent(postId)}/publish`, {
      method: "POST",
    }),

  refreshTikTokPublishStatus: (postId: string) =>
    request<RefreshTikTokPublishStatusResponse>(
      `/api/calendar/${encodeURIComponent(postId)}/tiktok-status`,
      { method: "POST" },
    ),

  getCalendarCsvExportUrl: (format: "buffer" | "metricool") =>
    `${apiOrigin()}/api/calendar/export-csv?format=${encodeURIComponent(format)}`,

  // Wave 2A: Multi-Ratio Export, AI Voice Dubbing, and .klipdesk Project Archive
  renderMultiRatio: (projectId: string, clipId: string, ratios: AspectRatio[]) =>
    request<RenderMultiRatioResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/render-multi-ratio`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ratios }),
      },
    ),

  getMultiRatioVideoUrl: (projectId: string, clipId: string, filename: string) =>
    `${apiOrigin()}/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/ratio/${encodeURIComponent(filename)}`,

  generateClipDub: (
    projectId: string,
    clipId: string,
    payload: { target_lang: Exclude<TranslateLang, "off">; voice?: string; mix_mode?: DubMixMode },
  ) =>
    request<GenerateClipDubResponse>(
      `/api/projects/${encodeURIComponent(projectId)}/clips/${encodeURIComponent(clipId)}/generate-dub`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    ),

  getProjectArchiveExportUrl: (projectId: string) =>
    `${apiOrigin()}/api/projects/${encodeURIComponent(projectId)}/export-archive`,

  importProjectArchive: (file: File): Promise<Project> => {
    const fd = new FormData();
    fd.append("file", file);
    return request<Project>("/api/projects/import-archive", {
      method: "POST",
      body: fd,
    });
  },

  // Wave 2B: Brand Kit Custom Fonts, Intro/Outro Bumpers, and 1-Click OAuth
  listFonts: async (): Promise<FontAssetItem[]> => {
    const raw = await request<unknown>("/api/fonts");
    return unwrapArray<FontAssetItem>(raw, ["fonts", "items"]);
  },

  uploadFont: (file: File): Promise<FontAssetItem> => {
    const fd = new FormData();
    fd.append("file", file);
    return request<FontAssetItem>("/api/fonts/upload", {
      method: "POST",
      body: fd,
    });
  },

  deleteFont: (filename: string) =>
    request<{ deleted: boolean; filename: string }>(`/api/fonts/${encodeURIComponent(filename)}`, {
      method: "DELETE",
    }),

  getFontUrl,

  listBumpers: async (): Promise<BumperAssetItem[]> => {
    const raw = await request<unknown>("/api/bumpers");
    return unwrapArray<BumperAssetItem>(raw, ["bumpers", "items"]);
  },

  uploadBumper: (file: File): Promise<BumperAssetItem> => {
    const fd = new FormData();
    fd.append("file", file);
    return request<BumperAssetItem>("/api/bumpers/upload", {
      method: "POST",
      body: fd,
    });
  },

  deleteBumper: (filename: string) =>
    request<{ deleted: boolean; filename: string }>(`/api/bumpers/${encodeURIComponent(filename)}`, {
      method: "DELETE",
    }),

  getBumperUrl,

  getOAuthStatus: async (): Promise<OAuthConnectionStatus[]> => {
    const raw = await request<unknown>("/api/oauth/status");
    return unwrapArray<OAuthConnectionStatus>(raw, ["connections", "providers", "items", "status"]);
  },

  startOAuth: (provider: OAuthProvider) =>
    request<{ auth_url: string; state: string; redirect_uri: string }>(
      `/api/oauth/${encodeURIComponent(provider)}/start`,
      { method: "POST" },
    ),

  disconnectOAuth: (provider: OAuthProvider) =>
    request<{ disconnected: boolean; provider: OAuthProvider }>(
      `/api/oauth/${encodeURIComponent(provider)}/disconnect`,
      { method: "POST" },
    ),

  getTikTokCreatorInfo: () => request<TikTokCreatorInfo>("/api/oauth/tiktok/creator-info"),
};

export const cleanupStorage = api.cleanupStorage;
export const deleteClipRender = api.deleteClipRender;
export const batchDeleteClipRenders = api.batchDeleteClipRenders;
export const detectFillers = api.detectFillers;
export const updateWordCuts = api.updateWordCuts;
export const renderAbHooks = api.renderAbHooks;
export const getAbHookVideoUrl = api.getAbHookVideoUrl;
export const reDiarizeProject = api.reDiarizeProject;
export const suggestColdOpen = api.suggestColdOpen;
export const createStitchedClip = api.createStitchedClip;
export const searchClipsByPrompt = api.searchClipsByPrompt;
export const translateClipSubtitles = api.translateClipSubtitles;
export const getRepurposeKit = api.getRepurposeKit;
export const generateRepurposeKit = api.generateRepurposeKit;
export const getAutopilotQueue = api.getAutopilotQueue;
export const enqueueAutopilotJobs = api.enqueueAutopilotJobs;
export const deleteAutopilotJob = api.deleteAutopilotJob;
export const clearFinishedAutopilotJobs = api.clearFinishedAutopilotJobs;
export const scanWatchFolderNow = api.scanWatchFolderNow;
export const listScheduledPosts = api.listScheduledPosts;
export const createScheduledPost = api.createScheduledPost;
export const updateScheduledPost = api.updateScheduledPost;
export const deleteScheduledPost = api.deleteScheduledPost;
export const publishScheduledPostNow = api.publishScheduledPostNow;
export const refreshTikTokPublishStatus = api.refreshTikTokPublishStatus;
export const getCalendarCsvExportUrl = api.getCalendarCsvExportUrl;
export const renderMultiRatio = api.renderMultiRatio;
export const getMultiRatioVideoUrl = api.getMultiRatioVideoUrl;
export const generateClipDub = api.generateClipDub;
export const getProjectArchiveExportUrl = api.getProjectArchiveExportUrl;
export const importProjectArchive = api.importProjectArchive;
export const listFonts = api.listFonts;
export const uploadFont = api.uploadFont;
export const deleteFont = api.deleteFont;
export const listBumpers = api.listBumpers;
export const uploadBumper = api.uploadBumper;
export const deleteBumper = api.deleteBumper;
export const getOAuthStatus = api.getOAuthStatus;
export const startOAuth = api.startOAuth;
export const disconnectOAuth = api.disconnectOAuth;
export const getTikTokCreatorInfo = api.getTikTokCreatorInfo;

export function formatTimecode(sec: number): string {
  const safe = Math.max(0, Number.isFinite(sec) ? sec : 0);
  const mins = Math.floor(safe / 60);
  const secs = Math.floor(safe % 60);
  const tenths = Math.floor((safe % 1) * 10);
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${tenths}`;
}

export function formatDurationShort(sec: number): string {
  const safe = Math.max(0, Math.round(Number.isFinite(sec) ? sec : 0));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  if (mins === 0) return `${secs}d`;
  return `${mins}m ${String(secs).padStart(2, "0")}d`;
}

export function formatBytes(bytes: number): string {
  const safe = Math.max(0, Number.isFinite(bytes) ? bytes : 0);
  if (safe < 1024) return `${safe} B`;
  if (safe < 1024 * 1024) return `${(safe / 1024).toFixed(1)} KB`;
  if (safe < 1024 * 1024 * 1024) return `${(safe / (1024 * 1024)).toFixed(1)} MB`;
  return `${(safe / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

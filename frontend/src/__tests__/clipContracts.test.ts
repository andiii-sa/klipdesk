import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, expectTypeOf, it } from "vitest";
import {
  api,
  clearFinishedAutopilotJobs,
  createScheduledPost,
  createStitchedClip,
  deleteAutopilotJob,
  deleteScheduledPost,
  detectFillers,
  enqueueAutopilotJobs,
  formatBytes,
  formatDurationShort,
  formatTimecode,
  generateClipDub,
  generateRepurposeKit,
  getAbHookVideoUrl,
  getAutopilotQueue,
  getCalendarCsvExportUrl,
  getMediaUrl,
  getMultiRatioVideoUrl,
  getProjectArchiveExportUrl,
  getRepurposeKit,
  importProjectArchive,
  listScheduledPosts,
  mediaUrl,
  publishScheduledPostNow,
  reDiarizeProject,
  renderAbHooks,
  renderMultiRatio,
  scanWatchFolderNow,
  searchClipsByPrompt,
  suggestColdOpen,
  translateClipSubtitles,
  updateScheduledPost,
  updateWordCuts,
} from "../api/client";
import {
  useClipHistory,
  useUndoRedoShortcut,
  type ClipHistoryState,
} from "../hooks/useClipHistory";
import type {
  AspectRatio,
  BatchJobItem,
  BrandKit,
  ClipItem,
  ClipStyle,
  DubMixMode,
  MultiRatioRender,
  OAuthProvider,
  PublishPlatform,
  RepurposeKit,
  ScheduledPost,
  VoiceDenoiseMode,
  WatermarkConfig,
  WordCutRange,
} from "../types";

const ALL_ASPECT_RATIOS: AspectRatio[] = ["9:16", "4:5", "1:1", "16:9"];
const ALL_DENOISE_MODES: VoiceDenoiseMode[] = ["off", "light", "studio"];
const ALL_DUB_MIX_MODES: DubMixMode[] = ["duck_original", "replace"];

const SAMPLE_WATERMARK: WatermarkConfig = {
  enabled: true,
  mode: "both",
  text: "@klipdesk",
  logo_filename: "logo.png",
  pos_x: 0.85,
  pos_y: 0.08,
  scale: 0.14,
  opacity: 0.9,
  text_color: "#FFFFFF",
  layout: "horizontal",
};

const SAMPLE_STYLE: ClipStyle = {
  aspect_ratio: "9:16",
  framing_mode: "crop",
  crop_offset_x: 0,
  podcast_framing: "auto-director",
  two_speaker_mode: "split-2",
  camera_motion: "dynamic",
  transition_style: "zoom-through",
  show_hook: true,
  hook_duration: 3.5,
  hook_position: "top",
  hook_style: "broadcast-card",
  subtitle_preset: "hormozi",
  subtitle_accent_color: "#FACC15",
  speaker_colored_captions: true,
  caption_emojis: true,
  progress_bar_enabled: true,
  progress_bar_position: "bottom",
  progress_bar_color: "#FACC15",
  dub_enabled: true,
  dub_language: "en",
  dub_voice: "en-US-AndrewNeural",
  dub_mix_mode: "duck_original",
  audio_polish: true,
  sfx_enabled: true,
  sfx_volume_db: -10,
  bgm_filename: "beat.mp3",
  bgm_volume_db: -22,
  jump_cut_silence: "natural",
  voice_denoise: "studio",
  voice_dereverb: true,
  cold_open_enabled: true,
  cold_open_start: 18.5,
  cold_open_duration: 4.0,
  subtitle_translate_lang: "en",
  subtitle_bilingual: true,
  auto_remove_fillers: true,
  caption_y_override: null,
  watermark: SAMPLE_WATERMARK,
};

describe("Domain data contracts and invariants", () => {
  it("supports all 4 AspectRatio variants and MultiRatioRender dimensions", () => {
    expect(ALL_ASPECT_RATIOS).toEqual(["9:16", "4:5", "1:1", "16:9"]);
    expectTypeOf<AspectRatio>().toEqualTypeOf<"9:16" | "4:5" | "16:9" | "1:1">();

    const renders: MultiRatioRender[] = [
      { aspect_ratio: "9:16", filename: "clip_9x16.mp4", width: 1080, height: 1920 },
      { aspect_ratio: "4:5", filename: "clip_4x5.mp4", width: 1080, height: 1350 },
      { aspect_ratio: "1:1", filename: "clip_1x1.mp4", width: 1080, height: 1080 },
      { aspect_ratio: "16:9", filename: "clip_16x9.mp4", width: 1920, height: 1080 },
    ];

    expect(renders.map((r) => r.aspect_ratio)).toEqual(ALL_ASPECT_RATIOS);
    for (const r of renders) {
      expect(r.width).toBeGreaterThan(0);
      expect(r.height).toBeGreaterThan(0);
      expect(r.filename.endsWith(".mp4")).toBe(true);
    }
  });

  it("validates ClipStyle, BrandKit, and ClipItem Studio Pro fields", () => {
    expectTypeOf<ClipStyle["voice_denoise"]>().toEqualTypeOf<VoiceDenoiseMode | undefined>();
    expectTypeOf<ClipStyle["dub_mix_mode"]>().toEqualTypeOf<DubMixMode | undefined>();
    expectTypeOf<ClipStyle["progress_bar_position"]>().toEqualTypeOf<
      "top" | "bottom" | undefined
    >();
    expectTypeOf<ClipItem["excluded_word_ranges"]>().toEqualTypeOf<
      WordCutRange[] | undefined
    >();

    expect(ALL_DENOISE_MODES).toContain(SAMPLE_STYLE.voice_denoise);
    expect(ALL_DUB_MIX_MODES).toContain(SAMPLE_STYLE.dub_mix_mode);
    expect(["top", "bottom"]).toContain(SAMPLE_STYLE.progress_bar_position);

    const brandKit: BrandKit = {
      id: "kit-studio-1",
      name: "Podcast Pro",
      aspect_ratio: "4:5",
      podcast_framing: "auto-director",
      two_speaker_mode: "split-2",
      camera_motion: "cinematic",
      transition_style: "whip-pan",
      subtitle_preset: "broadcast",
      subtitle_accent_color: "#38BDF8",
      progress_bar_enabled: true,
      progress_bar_position: "top",
      progress_bar_color: "#38BDF8",
      dub_enabled: false,
      dub_language: "off",
      dub_mix_mode: "replace",
      audio_polish: true,
      jump_cut_silence: "tight",
      voice_denoise: "light",
      voice_dereverb: false,
      show_hook: true,
      hook_duration: 3,
      hook_position: "center",
      hook_style: "kinetic-bold",
      watermark: SAMPLE_WATERMARK,
    };

    const wordCuts: WordCutRange[] = [
      { start: 1.2, end: 1.55, reason: "filler", text: "umm" },
      { start: 5.0, end: 6.1, reason: "manual", text: "actually nevermind" },
    ];

    const clip: ClipItem = {
      id: "clip-42",
      title: "Why Retention Beats Reach",
      start_time: 120.0,
      end_time: 168.5,
      viral_score: 94,
      score_breakdown: {
        hook_strength: 95,
        retention_pacing: 92,
        emotional_trigger: 90,
        standalone_clarity: 96,
      },
      viral_reason: "Clear framework with strong opener",
      hook_text: "Reach is vanity",
      hook_subtext: "Retention compounds",
      broll_cues: [],
      excluded_word_ranges: wordCuts,
      multi_ratio_renders: [
        { aspect_ratio: "9:16", filename: "c42_9x16.mp4", width: 1080, height: 1920 },
      ],
      dub_audio_filename: "c42_dub_en.wav",
      style: SAMPLE_STYLE,
      render_status: "ready",
      render_progress: 100,
      render_output: "c42.mp4",
      render_error: null,
    };

    expect(brandKit.aspect_ratio).toBe("4:5");
    expect(clip.end_time).toBeGreaterThan(clip.start_time);
    expect(clip.excluded_word_ranges).toHaveLength(2);
    for (const cut of clip.excluded_word_ranges ?? []) {
      expect(cut.end).toBeGreaterThan(cut.start);
      expect(["manual", "filler"]).toContain(cut.reason);
    }
  });

  it("validates RepurposeKit, ScheduledPost, and BatchJobItem contracts", () => {
    const kit: RepurposeKit = {
      generated_at: "2026-12-27T02:00:00Z",
      youtube_chapters: [
        { timestamp: "00:00", start_sec: 0, title: "Intro" },
        { timestamp: "03:15", start_sec: 195, title: "Core Framework" },
      ],
      x_thread: ["1/ Most creators optimize the wrong metric.", "2/ Watch time wins."],
      linkedin_carousel: [
        { slide_number: 1, headline: "Retention First", body: "Start with the payoff." },
      ],
      show_notes: "Episode summary and resources.",
      newsletter_draft: "Weekly creator breakdown.",
    };

    const post: ScheduledPost = {
      id: "post-101",
      project_id: "proj-1",
      clip_id: "clip-42",
      platform: "tiktok",
      scheduled_at: "2026-12-29T12:00:00Z",
      title: "Retention Framework",
      caption: "Save this for your next upload.",
      hashtags: ["#creator", "#editing"],
      status: "scheduled",
      publish_url: null,
      error: null,
    };

    const fbPost: ScheduledPost = {
      id: "post-102",
      project_id: "proj-1",
      clip_id: "clip-42",
      platform: "facebook_reels",
      scheduled_at: "2026-12-29T13:00:00Z",
      title: "Retention Framework FB Reels",
      caption: "Share this with your Facebook Page audience.",
      hashtags: ["#facebookreels", "#klipdesk"],
      status: "scheduled",
      publish_url: null,
      error: null,
    };

    const job: BatchJobItem = {
      id: "job-7",
      source_type: "file",
      source: "/Volumes/Media/ep42.mp4",
      target_clips: 6,
      brand_kit_id: "kit-studio-1",
      auto_render_top_n: 3,
      status: "running",
      project_id: "proj-1",
      message: "Transcribing audio",
      error: null,
    };

    expectTypeOf<PublishPlatform>().toEqualTypeOf<
      "youtube_shorts" | "tiktok" | "instagram_reels" | "facebook_reels"
    >();
    expectTypeOf<OAuthProvider>().toEqualTypeOf<"youtube" | "tiktok" | "instagram" | "facebook">();
    expect(kit.youtube_chapters[1].start_sec).toBe(195);
    expect(kit.linkedin_carousel[0].slide_number).toBe(1);
    expect(["youtube_shorts", "tiktok", "instagram_reels", "facebook_reels"]).toContain(post.platform);
    expect(["youtube_shorts", "tiktok", "instagram_reels", "facebook_reels"]).toContain(fbPost.platform);
    expect(["draft", "scheduled", "published", "failed"]).toContain(post.status);
    expect(["youtube", "file"]).toContain(job.source_type);
    expect(["queued", "running", "done", "error"]).toContain(job.status);
  });
});

describe("Exported utility functions from api/client.ts", () => {
  it("formatTimecode formats normal, edge, and non-finite inputs safely", () => {
    expect(formatTimecode(0)).toBe("00:00.0");
    expect(formatTimecode(5.45)).toBe("00:05.4");
    expect(formatTimecode(65.9)).toBe("01:05.9");
    expect(formatTimecode(600.0)).toBe("10:00.0");
    expect(formatTimecode(-12.5)).toBe("00:00.0");
    expect(formatTimecode(Number.NaN)).toBe("00:00.0");
    expect(formatTimecode(Number.POSITIVE_INFINITY)).toBe("00:00.0");
  });

  it("formatDurationShort formats seconds and minutes in Indonesian short format", () => {
    expect(formatDurationShort(0)).toBe("0d");
    expect(formatDurationShort(42)).toBe("42d");
    expect(formatDurationShort(59.6)).toBe("1m 00d");
    expect(formatDurationShort(65)).toBe("1m 05d");
    expect(formatDurationShort(125)).toBe("2m 05d");
    expect(formatDurationShort(-5)).toBe("0d");
    expect(formatDurationShort(Number.NaN)).toBe("0d");
  });

  it("formatBytes formats B, KB, MB, GB, and clamps invalid values", () => {
    expect(formatBytes(0)).toBe("0 B");
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1024)).toBe("1.0 KB");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(1024 * 1024)).toBe("1.0 MB");
    expect(formatBytes(2.5 * 1024 * 1024)).toBe("2.5 MB");
    expect(formatBytes(1024 * 1024 * 1024)).toBe("1.00 GB");
    expect(formatBytes(-99)).toBe("0 B");
    expect(formatBytes(Number.NaN)).toBe("0 B");
  });

  it("exports named convenience wrappers matching api object methods", () => {
    expect(getMediaUrl).toBe(mediaUrl);
    expect(detectFillers).toBe(api.detectFillers);
    expect(updateWordCuts).toBe(api.updateWordCuts);
    expect(renderAbHooks).toBe(api.renderAbHooks);
    expect(getAbHookVideoUrl).toBe(api.getAbHookVideoUrl);
    expect(reDiarizeProject).toBe(api.reDiarizeProject);
    expect(suggestColdOpen).toBe(api.suggestColdOpen);
    expect(createStitchedClip).toBe(api.createStitchedClip);
    expect(searchClipsByPrompt).toBe(api.searchClipsByPrompt);
    expect(translateClipSubtitles).toBe(api.translateClipSubtitles);
    expect(getRepurposeKit).toBe(api.getRepurposeKit);
    expect(generateRepurposeKit).toBe(api.generateRepurposeKit);
    expect(getAutopilotQueue).toBe(api.getAutopilotQueue);
    expect(enqueueAutopilotJobs).toBe(api.enqueueAutopilotJobs);
    expect(deleteAutopilotJob).toBe(api.deleteAutopilotJob);
    expect(clearFinishedAutopilotJobs).toBe(api.clearFinishedAutopilotJobs);
    expect(scanWatchFolderNow).toBe(api.scanWatchFolderNow);
    expect(listScheduledPosts).toBe(api.listScheduledPosts);
    expect(createScheduledPost).toBe(api.createScheduledPost);
    expect(updateScheduledPost).toBe(api.updateScheduledPost);
    expect(deleteScheduledPost).toBe(api.deleteScheduledPost);
    expect(publishScheduledPostNow).toBe(api.publishScheduledPostNow);
    expect(getCalendarCsvExportUrl).toBe(api.getCalendarCsvExportUrl);
    expect(renderMultiRatio).toBe(api.renderMultiRatio);
    expect(getMultiRatioVideoUrl).toBe(api.getMultiRatioVideoUrl);
    expect(generateClipDub).toBe(api.generateClipDub);
    expect(getProjectArchiveExportUrl).toBe(api.getProjectArchiveExportUrl);
    expect(importProjectArchive).toBe(api.importProjectArchive);
  });
});

describe("useClipHistory hook exports and snapshot stack behavior", () => {
  it("exports useClipHistory and useUndoRedoShortcut hooks with expected contract", () => {
    expect(typeof useClipHistory).toBe("function");
    expect(typeof useUndoRedoShortcut).toBe("function");

    let captured: ClipHistoryState<{ title: string; style: { aspect_ratio: AspectRatio } }> | null =
      null;

    function Probe() {
      captured = useClipHistory("clip-1", {
        title: "Initial",
        style: { aspect_ratio: "9:16" },
      });
      return null;
    }

    renderToStaticMarkup(createElement(Probe));

    expect(captured).not.toBeNull();
    const history = captured!;
    expect(history.past).toEqual([]);
    expect(history.future).toEqual([]);
    expect(history.canUndo).toBe(false);
    expect(history.canRedo).toBe(false);
    expect(history.historyCount).toBe(0);

    // Undo and redo on empty stacks return null
    expect(history.undo()).toBeNull();
    expect(history.redo()).toBeNull();

    // Push snapshot and verify deep-clone isolation on undo/redo
    const snap1 = { title: "V1", style: { aspect_ratio: "9:16" as AspectRatio } };
    history.pushSnapshot(snap1);
    snap1.title = "Mutated After Push";

    const restoredFromUndo = history.undo({
      title: "V2",
      style: { aspect_ratio: "4:5" },
    });
    expect(restoredFromUndo).toEqual({
      title: "V1",
      style: { aspect_ratio: "9:16" },
    });

    const restoredFromRedo = history.redo(restoredFromUndo);
    expect(restoredFromRedo).toEqual({
      title: "V2",
      style: { aspect_ratio: "4:5" },
    });

    history.clearHistory();
    expect(history.undo()).toBeNull();
    expect(history.redo()).toBeNull();
  });
});

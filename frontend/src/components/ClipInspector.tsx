import { useCallback, useEffect, useRef, useState } from "react";
import { api, formatBytes, mediaUrl, resolveApiUrl, watermarkUrl } from "../api/client";
import type {
  AspectRatio,
  BgmItem,
  BrandKit,
  BrollCue,
  BrollSourceType,
  BumperAssetItem,
  ClipItem,
  ClipStyle,
  DubMixMode,
  FontAssetItem,
  HookStyle,
  Project,
  TranslateLang,
  VoiceDenoiseMode,
  WatermarkConfig,
} from "../types";

interface ClipInspectorProps {
  project: Project;
  clip: ClipItem;
  currentPlayheadAbs: number;
  externalSyncNonce?: number;
  onClipMutated: (updated: ClipItem) => void;
  onProjectReplaced?: (updated: Project) => void;
  onRefreshProject: () => void;
  onScheduleClip?: (clipId: string) => void;
  onToast: (msg: string, isError?: boolean) => void;
}

type InspectorTab = "hook" | "broll" | "camera" | "watermark" | "export";
type SaveState = "saved" | "dirty" | "saving" | "error";

const ACCENT_SWATCHES = ["#F5B73B", "#E86A33", "#4ADE80", "#38BDF8", "#FFFFFF"];

const MULTI_RATIO_OPTIONS: Array<{ ratio: AspectRatio; label: string; res: string }> = [
  { ratio: "9:16", label: "9:16 Reels/TikTok", res: "1080x1920" },
  { ratio: "4:5", label: "4:5 IG Feed", res: "1080x1350" },
  { ratio: "1:1", label: "1:1 Square", res: "1080x1080" },
  { ratio: "16:9", label: "16:9 YouTube", res: "1920x1080" },
];

const DUB_LANG_OPTIONS: Array<{ value: Exclude<TranslateLang, "off">; label: string }> = [
  { value: "en", label: "Inggris (en)" },
  { value: "id", label: "Indonesia (id)" },
  { value: "ms", label: "Melayu (ms)" },
  { value: "ja", label: "Jepang (ja)" },
  { value: "ko", label: "Korea (ko)" },
  { value: "es", label: "Spanyol (es)" },
];

function formatDubEngineLabel(engine?: string | null): string {
  const norm = (engine || "").trim().toLowerCase();
  if (!norm) return "Otomatis (OpenAI / Edge / macOS Offline)";
  if (norm.includes("openai")) return "OpenAI TTS";
  if (norm.includes("edge")) return "Edge TTS";
  if (norm.includes("macos") || norm.includes("say")) return "macOS Offline";
  return engine || "Otomatis";
}

const DEFAULT_WATERMARK: WatermarkConfig = {
  enabled: false,
  mode: "text",
  text: "",
  logo_filename: null,
  pos_x: 0.92,
  pos_y: 0.06,
  scale: 0.16,
  opacity: 0.8,
  text_color: "#F3F1EC",
  layout: "horizontal",
};

const WM_ANCHORS: Array<{ label: string; x: number; y: number }> = [
  { label: "Kiri Atas", x: 0.0, y: 0.0 },
  { label: "Tengah Atas", x: 0.5, y: 0.0 },
  { label: "Kanan Atas", x: 1.0, y: 0.0 },
  { label: "Kiri Bawah", x: 0.0, y: 1.0 },
  { label: "Tengah", x: 0.5, y: 0.5 },
  { label: "Kanan Bawah", x: 1.0, y: 1.0 },
];

export function ClipInspector({
  project,
  clip,
  currentPlayheadAbs,
  externalSyncNonce = 0,
  onClipMutated,
  onProjectReplaced,
  onRefreshProject,
  onScheduleClip,
  onToast,
}: ClipInspectorProps) {
  const [tab, setTab] = useState<InspectorTab>("hook");
  const [uploadingLogo, setUploadingLogo] = useState(false);
  const [applyingAllWm, setApplyingAllWm] = useState(false);
  const [applyingStyleAll, setApplyingStyleAll] = useState(false);
  const [trackingFaces, setTrackingFaces] = useState(false);
  const [resettingCamera, setResettingCamera] = useState(false);

  // Studio Pro actions state (A/B Hook, Cold-Open, Filler, Translation, Multi-Ratio, AI Dubbing)
  const [renderingAbHooks, setRenderingAbHooks] = useState(false);
  const [suggestingColdOpen, setSuggestingColdOpen] = useState(false);
  const [detectingFillers, setDetectingFillers] = useState(false);
  const [translatingSubtitles, setTranslatingSubtitles] = useState(false);
  const [selectedMultiRatios, setSelectedMultiRatios] = useState<AspectRatio[]>(["9:16", "4:5", "1:1"]);
  const [renderingMultiRatio, setRenderingMultiRatio] = useState(false);
  const [generatingDub, setGeneratingDub] = useState(false);
  const [dubEngineUsed, setDubEngineUsed] = useState<string | null>(null);
  const [dubAudioCacheBust, setDubAudioCacheBust] = useState(0);

  // Sound Design / BGM library state
  const [bgmList, setBgmList] = useState<BgmItem[]>([]);
  const [loadingBgm, setLoadingBgm] = useState(false);
  const [uploadingBgm, setUploadingBgm] = useState(false);
  const [deletingBgm, setDeletingBgm] = useState(false);
  const bgmFileInputRef = useRef<HTMLInputElement>(null);

  // Brand Kit Custom Fonts & Intro/Outro Video Bumpers library state
  const [fonts, setFonts] = useState<FontAssetItem[]>([]);
  const [loadingFonts, setLoadingFonts] = useState(false);
  const [uploadingFont, setUploadingFont] = useState(false);
  const [deletingFont, setDeletingFont] = useState(false);
  const fontFileInputRef = useRef<HTMLInputElement>(null);

  const [bumpers, setBumpers] = useState<BumperAssetItem[]>([]);
  const [loadingBumpers, setLoadingBumpers] = useState(false);
  const [uploadingBumper, setUploadingBumper] = useState(false);
  const [deletingBumper, setDeletingBumper] = useState<string | null>(null);
  const bumperFileInputRef = useRef<HTMLInputElement>(null);

  // Cover & Export Pack state
  const [generatingCover, setGeneratingCover] = useState(false);
  const [coverCacheBust, setCoverCacheBust] = useState(0);
  const [creatingPack, setCreatingPack] = useState(false);
  const [exportPackUrl, setExportPackUrl] = useState<string | null>(null);
  const [deletingRenderKey, setDeletingRenderKey] = useState<string | null>(null);

  // Brand Kit state
  const [brandKits, setBrandKits] = useState<BrandKit[]>([]);
  const [loadingKits, setLoadingKits] = useState(false);
  const [selectedKitId, setSelectedKitId] = useState("");
  const [newKitName, setNewKitName] = useState("");
  const [savingKit, setSavingKit] = useState(false);
  const [deletingKit, setDeletingKit] = useState(false);

  // Local draft state for Hook & Trim + Style
  const [title, setTitle] = useState(clip.title);
  const [startTime, setStartTime] = useState(clip.start_time);
  const [endTime, setEndTime] = useState(clip.end_time);
  const [hookText, setHookText] = useState(clip.hook_text);
  const [hookSubtext, setHookSubtext] = useState(clip.hook_subtext);
  const [style, setStyle] = useState<ClipStyle>(clip.style);
  const [cues, setCues] = useState<BrollCue[]>(clip.broll_cues);
  const [saving, setSaving] = useState(false);
  const [saveState, setSaveState] = useState<SaveState>("saved");
  const [autoSaveSeq, setAutoSaveSeq] = useState(0);

  // Add new B-roll cue form
  const [showAddCue, setShowAddCue] = useState(false);
  const [newStart, setNewStart] = useState(4.0);
  const [newEnd, setNewEnd] = useState(7.5);
  const [newPrompt, setNewPrompt] = useState("");
  const [newSourceType, setNewSourceType] = useState<BrollSourceType>("ai_image");
  const [newStockQuery, setNewStockQuery] = useState("");
  const [newMotion, setNewMotion] = useState<BrollCue["motion"]>("zoom-in");
  const [newLayout, setNewLayout] = useState<BrollCue["layout"]>("fullscreen");

  // Always hold the latest draft values for debounced auto-save without stale closures
  const latestDraftRef = useRef({
    clipId: clip.id,
    clipTitleFallback: clip.title,
    title,
    startTime,
    endTime,
    hookText,
    hookSubtext,
    style,
    cues,
  });
  latestDraftRef.current = {
    clipId: clip.id,
    clipTitleFallback: clip.title,
    title,
    startTime,
    endTime,
    hookText,
    hookSubtext,
    style,
    cues,
  };

  const loadBgmLibrary = useCallback(async () => {
    setLoadingBgm(true);
    try {
      const items = await api.listBgm();
      setBgmList(items);
    } catch {
      // Non-blocking if BGM list fails to load
    } finally {
      setLoadingBgm(false);
    }
  }, []);

  const loadFontsLibrary = useCallback(async () => {
    setLoadingFonts(true);
    try {
      const items = await api.listFonts();
      setFonts(items);
    } catch {
      // Non-blocking if font list fails to load
    } finally {
      setLoadingFonts(false);
    }
  }, []);

  const loadBumpersLibrary = useCallback(async () => {
    setLoadingBumpers(true);
    try {
      const items = await api.listBumpers();
      setBumpers(items);
    } catch {
      // Non-blocking if bumper list fails to load
    } finally {
      setLoadingBumpers(false);
    }
  }, []);

  // Load Brand Kits, BGM, Custom Fonts & Bumpers library on mount
  useEffect(() => {
    let cancelled = false;
    setLoadingKits(true);
    api
      .listBrandKits()
      .then((list) => {
        if (cancelled) return;
        setBrandKits(list);
        if (list.length > 0) {
          setSelectedKitId((prev) => (list.some((k) => k.id === prev) ? prev : list[0].id));
        }
      })
      .catch(() => {
        // Non-blocking: Brand Kit list can stay empty if backend has none yet
      })
      .finally(() => {
        if (!cancelled) setLoadingKits(false);
      });
    void loadBgmLibrary();
    void loadFontsLibrary();
    void loadBumpersLibrary();
    return () => {
      cancelled = true;
    };
  }, [loadBgmLibrary, loadFontsLibrary, loadBumpersLibrary]);

  // Reset ALL local drafts ONLY when switching to a different clip
  useEffect(() => {
    setTitle(clip.title);
    setStartTime(clip.start_time);
    setEndTime(clip.end_time);
    setHookText(clip.hook_text);
    setHookSubtext(clip.hook_subtext);
    setStyle(clip.style);
    setCues(clip.broll_cues);
    setSaveState("saved");
    setAutoSaveSeq(0);
    setExportPackUrl(null);
    setDubEngineUsed(null);
    setDubAudioCacheBust(0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clip.id]);

  // Sync local drafts when Undo/Redo or MultitrackTimeline explicitly mutates the clip externally
  useEffect(() => {
    if (externalSyncNonce === 0) return;
    setTitle(clip.title);
    setStartTime(clip.start_time);
    setEndTime(clip.end_time);
    setHookText(clip.hook_text);
    setHookSubtext(clip.hook_subtext);
    setStyle(clip.style);
    setCues(clip.broll_cues);
    setSaveState("saved");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [externalSyncNonce]);

  // Sync ONLY watermark pos_x / pos_y when dragged in MonitorPreview, preserving text drafts
  const extWmPosX = clip.style.watermark?.pos_x;
  const extWmPosY = clip.style.watermark?.pos_y;
  const prevClipIdForWmRef = useRef(clip.id);
  useEffect(() => {
    if (prevClipIdForWmRef.current !== clip.id) {
      prevClipIdForWmRef.current = clip.id;
      return;
    }
    if (extWmPosX === undefined || extWmPosY === undefined) return;
    const curWm = { ...DEFAULT_WATERMARK, ...(latestDraftRef.current.style.watermark || {}) };
    if (curWm.pos_x === extWmPosX && curWm.pos_y === extWmPosY) return;
    setStyle((prev) => ({
      ...prev,
      watermark: {
        ...DEFAULT_WATERMARK,
        ...(prev.watermark || {}),
        pos_x: extWmPosX,
        pos_y: extWmPosY,
      },
    }));
    setSaveState("dirty");
    setAutoSaveSeq((n) => n + 1);
  }, [clip.id, extWmPosX, extWmPosY]);

  // Sync B-roll cue server status/image/video updates without overwriting Hook text drafts
  useEffect(() => {
    setCues((prev) => {
      const prevMap = new Map(prev.map((c) => [c.id, c]));
      const sameLength = prev.length === clip.broll_cues.length;
      const changed =
        !sameLength ||
        clip.broll_cues.some((incoming) => {
          const existing = prevMap.get(incoming.id);
          if (!existing) return true;
          return (
            existing.status !== incoming.status ||
            existing.image_filename !== incoming.image_filename ||
            existing.video_filename !== incoming.video_filename ||
            existing.error !== incoming.error
          );
        });
      if (!changed) return prev;
      return clip.broll_cues.map((incoming) => {
        const existing = prevMap.get(incoming.id);
        if (!existing) return incoming;
        return {
          ...existing,
          status: incoming.status,
          image_filename: incoming.image_filename,
          video_filename: incoming.video_filename,
          error: incoming.error,
        };
      });
    });
  }, [clip.broll_cues]);

  const watermark: WatermarkConfig = { ...DEFAULT_WATERMARK, ...(style.watermark || {}) };
  const audioPolishEnabled = style.audio_polish ?? true;
  const sfxEnabled = style.sfx_enabled ?? true;
  const sfxVolumeDb = style.sfx_volume_db ?? -15;
  const bgmFilename = style.bgm_filename || "";
  const bgmVolumeDb = style.bgm_volume_db ?? -22;
  const speakerColoredCaptions = style.speaker_colored_captions ?? true;
  const captionEmojis = style.caption_emojis ?? false;
  const progressBarEnabled = style.progress_bar_enabled ?? false;
  const progressBarPosition: "top" | "bottom" = style.progress_bar_position ?? "bottom";
  const progressBarColor = style.progress_bar_color || "#E86A33";
  const dubEnabled = style.dub_enabled ?? false;
  const dubTargetLang: Exclude<TranslateLang, "off"> =
    style.dub_language && style.dub_language !== "off" ? style.dub_language : "en";
  const dubMixMode: DubMixMode = style.dub_mix_mode ?? "duck_original";
  const hookStyle: HookStyle = style.hook_style || "broadcast-card";
  const jumpCutSilence = style.jump_cut_silence ?? "off";
  const voiceDenoise: VoiceDenoiseMode = style.voice_denoise ?? "off";
  const voiceDereverb = style.voice_dereverb ?? false;
  const coldOpenEnabled = style.cold_open_enabled ?? false;
  const coldOpenStart = style.cold_open_start ?? 0;
  const coldOpenDuration = style.cold_open_duration ?? 2.6;
  const subtitleTranslateLang: TranslateLang = style.subtitle_translate_lang ?? "off";
  const subtitleBilingual = style.subtitle_bilingual ?? true;
  const autoRemoveFillers = style.auto_remove_fillers ?? false;
  const customFontFilename = style.custom_font_filename || "";
  const introBumperFilename = style.intro_bumper_filename || "";
  const outroBumperFilename = style.outro_bumper_filename || "";
  const selectedFontAsset = fonts.find((f) => f.filename === customFontFilename) || null;
  const selectedIntroBumper = bumpers.find((b) => b.filename === introBumperFilename) || null;
  const selectedOutroBumper = bumpers.find((b) => b.filename === outroBumperFilename) || null;
  const clipDur = Math.max(2, endTime - startTime);

  const persistClip = useCallback(
    async (override?: { style?: ClipStyle; cues?: BrollCue[]; silent?: boolean }) => {
      const draft = latestDraftRef.current;
      const targetClipId = draft.clipId;
      setSaving(true);
      setSaveState("saving");
      try {
        const updated = await api.updateClip(project.id, targetClipId, {
          title: draft.title.trim() || draft.clipTitleFallback,
          start_time: Number(draft.startTime),
          end_time: Number(draft.endTime),
          hook_text: draft.hookText,
          hook_subtext: draft.hookSubtext,
          style: override?.style ?? draft.style,
          broll_cues: override?.cues ?? draft.cues,
        });
        if (latestDraftRef.current.clipId === targetClipId) {
          onClipMutated(updated);
          setSaveState("saved");
        }
        if (!override?.silent) {
          onToast("Perubahan klip disimpan.");
        }
        return updated;
      } catch (err) {
        if (latestDraftRef.current.clipId === targetClipId) {
          setSaveState("error");
        }
        onToast(err instanceof Error ? err.message : "Gagal menyimpan klip.", true);
        return null;
      } finally {
        if (latestDraftRef.current.clipId === targetClipId) {
          setSaving(false);
        }
      }
    },
    [project.id, onClipMutated, onToast],
  );

  // Debounced 900ms auto-save for style and watermark changes
  useEffect(() => {
    if (autoSaveSeq === 0) return;
    const scheduledClipId = latestDraftRef.current.clipId;
    const timer = window.setTimeout(() => {
      if (latestDraftRef.current.clipId !== scheduledClipId) return;
      void persistClip({ silent: true });
    }, 900);
    return () => window.clearTimeout(timer);
  }, [autoSaveSeq, persistClip]);

  const scheduleAutoSave = () => {
    setSaveState("dirty");
    setAutoSaveSeq((n) => n + 1);
  };

  const updateStyleImmediate = (patch: Partial<ClipStyle>) => {
    const next = { ...style, ...patch };
    setStyle(next);
    // Live preview updates immediately via optimistic parent update
    onClipMutated({
      ...clip,
      title,
      start_time: startTime,
      end_time: endTime,
      hook_text: hookText,
      hook_subtext: hookSubtext,
      style: next,
      broll_cues: cues,
    });
    scheduleAutoSave();
  };

  const updateWatermarkImmediate = (patch: Partial<WatermarkConfig>) => {
    const nextWm: WatermarkConfig = { ...watermark, ...patch };
    updateStyleImmediate({ watermark: nextWm });
  };

  const handleUploadWatermarkLogo = async (file: File) => {
    setUploadingLogo(true);
    try {
      const res = await api.uploadWatermarkLogo(file);
      const nextMode: WatermarkConfig["mode"] =
        watermark.mode === "text" && !watermark.text.trim()
          ? "logo"
          : watermark.mode === "text"
            ? "both"
            : watermark.mode;
      const nextWm: WatermarkConfig = {
        ...watermark,
        enabled: true,
        mode: nextMode,
        logo_filename: res.filename,
      };
      const nextStyle: ClipStyle = { ...style, watermark: nextWm };
      setStyle(nextStyle);
      onClipMutated({ ...clip, style: nextStyle });
      await persistClip({ style: nextStyle, silent: true });
      onToast("Logo watermark berhasil diunggah.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mengunggah logo watermark.", true);
    } finally {
      setUploadingLogo(false);
    }
  };

  const handleApplyWatermarkAll = async () => {
    setApplyingAllWm(true);
    try {
      const res = await api.applyWatermarkToProject(project.id, watermark);
      if (onProjectReplaced) onProjectReplaced(res.project);
      onToast(`Watermark diterapkan ke semua ${res.updated} klip di proyek ini.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menerapkan watermark ke semua klip.", true);
    } finally {
      setApplyingAllWm(false);
    }
  };

  const handleApplyStyleToAll = async () => {
    const targetIds = project.clips.filter((c) => c.id !== clip.id).map((c) => c.id);
    if (targetIds.length === 0) {
      onToast("Hanya ada 1 klip di proyek ini.", true);
      return;
    }
    setApplyingStyleAll(true);
    try {
      const saved = await persistClip({ silent: true });
      if (!saved) return;
      const res = await api.batchApplyStyle(project.id, clip.id, targetIds);
      if (onProjectReplaced) onProjectReplaced(res.project);
      onToast(`Gaya klip ini diterapkan ke ${res.updated} klip lainnya.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menerapkan gaya ke semua klip.", true);
    } finally {
      setApplyingStyleAll(false);
    }
  };

  const buildStyleFromBrandKit = (kit: BrandKit): ClipStyle => ({
    ...style,
    aspect_ratio: kit.aspect_ratio,
    podcast_framing: kit.podcast_framing,
    two_speaker_mode: kit.two_speaker_mode,
    camera_motion: kit.camera_motion,
    transition_style: kit.transition_style,
    subtitle_preset: kit.subtitle_preset,
    subtitle_accent_color: kit.subtitle_accent_color,
    speaker_colored_captions: kit.speaker_colored_captions ?? true,
    caption_emojis: kit.caption_emojis ?? false,
    progress_bar_enabled: kit.progress_bar_enabled ?? false,
    progress_bar_position: kit.progress_bar_position ?? "bottom",
    progress_bar_color: kit.progress_bar_color ?? "#E86A33",
    dub_enabled: kit.dub_enabled ?? false,
    dub_language: kit.dub_language ?? "off",
    dub_voice: kit.dub_voice ?? "auto",
    dub_mix_mode: kit.dub_mix_mode ?? "duck_original",
    audio_polish: kit.audio_polish,
    sfx_enabled: kit.sfx_enabled ?? true,
    sfx_volume_db: kit.sfx_volume_db ?? -15,
    bgm_filename: kit.bgm_filename ?? null,
    bgm_volume_db: kit.bgm_volume_db ?? -22,
    jump_cut_silence: kit.jump_cut_silence,
    voice_denoise: kit.voice_denoise ?? "off",
    voice_dereverb: kit.voice_dereverb ?? false,
    cold_open_enabled: kit.cold_open_enabled ?? false,
    cold_open_start: kit.cold_open_start ?? null,
    cold_open_duration: kit.cold_open_duration ?? 2.6,
    subtitle_translate_lang: kit.subtitle_translate_lang ?? "off",
    subtitle_bilingual: kit.subtitle_bilingual ?? true,
    auto_remove_fillers: kit.auto_remove_fillers ?? false,
    show_hook: kit.show_hook,
    hook_duration: kit.hook_duration,
    hook_position: kit.hook_position,
    hook_style: kit.hook_style ?? "broadcast-card",
    custom_font_filename: kit.custom_font_filename ?? null,
    intro_bumper_filename: kit.intro_bumper_filename ?? null,
    outro_bumper_filename: kit.outro_bumper_filename ?? null,
    watermark: { ...DEFAULT_WATERMARK, ...kit.watermark },
  });

  const handleApplyBrandKit = async (applyToAll: boolean) => {
    const kit = brandKits.find((k) => k.id === selectedKitId);
    if (!kit) {
      onToast("Pilih Brand Kit terlebih dahulu.", true);
      return;
    }
    const nextStyle = buildStyleFromBrandKit(kit);
    const framingChanged =
      style.aspect_ratio !== nextStyle.aspect_ratio ||
      style.podcast_framing !== nextStyle.podcast_framing ||
      style.two_speaker_mode !== nextStyle.two_speaker_mode;

    setStyle(nextStyle);
    onClipMutated({
      ...clip,
      style: nextStyle,
      camera_shots: framingChanged ? [] : clip.camera_shots,
      track_points: framingChanged ? [] : clip.track_points,
    });

    const saved = await persistClip({ style: nextStyle, silent: true });
    if (!saved) return;

    if (applyToAll) {
      const targetIds = project.clips.filter((c) => c.id !== clip.id).map((c) => c.id);
      if (targetIds.length > 0) {
        try {
          const res = await api.batchApplyStyle(project.id, clip.id, targetIds);
          if (onProjectReplaced) onProjectReplaced(res.project);
          onToast(`Brand Kit "${kit.name}" diterapkan ke semua ${res.updated + 1} klip.`);
          return;
        } catch (err) {
          onToast(err instanceof Error ? err.message : "Gagal menerapkan Brand Kit ke semua klip.", true);
          return;
        }
      }
    }
    onToast(`Brand Kit "${kit.name}" diterapkan ke klip ini.`);
  };

  const handleSaveBrandKit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newKitName.trim();
    if (!trimmed) {
      onToast("Masukkan nama Brand Kit terlebih dahulu.", true);
      return;
    }
    setSavingKit(true);
    try {
      const created = await api.createBrandKit({
        name: trimmed,
        aspect_ratio: style.aspect_ratio,
        podcast_framing: style.podcast_framing || "auto-director",
        two_speaker_mode: style.two_speaker_mode || "split-2",
        camera_motion: style.camera_motion || "dynamic",
        transition_style: style.transition_style || "zoom-through",
        subtitle_preset: style.subtitle_preset,
        subtitle_accent_color: style.subtitle_accent_color,
        speaker_colored_captions: speakerColoredCaptions,
        caption_emojis: captionEmojis,
        progress_bar_enabled: progressBarEnabled,
        progress_bar_position: progressBarPosition,
        progress_bar_color: progressBarColor,
        dub_enabled: dubEnabled,
        dub_language: style.dub_language ?? "off",
        dub_voice: style.dub_voice ?? "auto",
        dub_mix_mode: dubMixMode,
        audio_polish: audioPolishEnabled,
        sfx_enabled: sfxEnabled,
        sfx_volume_db: sfxVolumeDb,
        bgm_filename: bgmFilename || null,
        bgm_volume_db: bgmVolumeDb,
        jump_cut_silence: jumpCutSilence,
        voice_denoise: voiceDenoise,
        voice_dereverb: voiceDereverb,
        cold_open_enabled: coldOpenEnabled,
        cold_open_start: style.cold_open_start ?? null,
        cold_open_duration: coldOpenDuration,
        subtitle_translate_lang: subtitleTranslateLang,
        subtitle_bilingual: subtitleBilingual,
        auto_remove_fillers: autoRemoveFillers,
        show_hook: style.show_hook,
        hook_duration: style.hook_duration,
        hook_position: style.hook_position,
        hook_style: hookStyle,
        custom_font_filename: customFontFilename || null,
        intro_bumper_filename: introBumperFilename || null,
        outro_bumper_filename: outroBumperFilename || null,
        watermark,
      });
      setBrandKits((prev) => [...prev, created]);
      setSelectedKitId(created.id);
      setNewKitName("");
      onToast(`Brand Kit "${created.name}" disimpan.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menyimpan Brand Kit.", true);
    } finally {
      setSavingKit(false);
    }
  };

  const handleDeleteBrandKit = async () => {
    const kit = brandKits.find((k) => k.id === selectedKitId);
    if (!kit) return;
    if (!window.confirm(`Hapus Brand Kit "${kit.name}"?`)) return;
    setDeletingKit(true);
    try {
      await api.deleteBrandKit(kit.id);
      const next = brandKits.filter((k) => k.id !== kit.id);
      setBrandKits(next);
      setSelectedKitId(next[0]?.id ?? "");
      onToast(`Brand Kit "${kit.name}" dihapus.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus Brand Kit.", true);
    } finally {
      setDeletingKit(false);
    }
  };

  const handleCueFieldChange = <K extends keyof BrollCue>(cueId: string, key: K, val: BrollCue[K]) => {
    const next = cues.map((c) => (c.id === cueId ? { ...c, [key]: val } : c));
    setCues(next);
    setSaveState("dirty");
  };

  const handleGenerateOneBroll = async (cueId: string) => {
    await persistClip({ cues, silent: true });
    try {
      await api.generateBroll(project.id, clip.id, cueId);
      onToast("Membuat visual B-roll dengan AI...");
      onRefreshProject();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai generate B-roll.", true);
    }
  };

  const handleGenerateAllBroll = async () => {
    const pending = cues.filter((c) => c.status !== "generating");
    if (pending.length === 0) return;
    await persistClip({ cues, silent: true });
    try {
      for (const cue of pending) {
        await api.generateBroll(project.id, clip.id, cue.id);
      }
      onToast(`Membuat ${pending.length} visual B-roll dengan AI...`);
      onRefreshProject();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal generate semua B-roll.", true);
    }
  };

  const handleUploadCustomBroll = async (cueId: string, file: File) => {
    try {
      await api.uploadBrollImage(project.id, clip.id, cueId, file);
      onToast("Gambar B-roll berhasil diunggah.");
      onRefreshProject();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mengunggah gambar B-roll.", true);
    }
  };

  const handleDeleteCue = async (cueId: string) => {
    try {
      await api.deleteBrollCue(project.id, clip.id, cueId);
      const next = cues.filter((c) => c.id !== cueId);
      setCues(next);
      onRefreshProject();
      onToast("Cue B-roll dihapus.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus cue.", true);
    }
  };

  const handleAddCue = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newSourceType === "stock_video") {
      if (!newStockQuery.trim() && !newPrompt.trim()) {
        onToast("Isi kata kunci Stock Video atau deskripsi visual terlebih dahulu.", true);
        return;
      }
    } else if (!newPrompt.trim()) {
      onToast("Isi deskripsi visual B-roll terlebih dahulu.", true);
      return;
    }
    try {
      await api.addBrollCue(project.id, clip.id, {
        start_offset: Number(newStart),
        end_offset: Number(newEnd),
        prompt: newPrompt.trim() || newStockQuery.trim(),
        reason: "Ditambahkan manual di studio",
        motion: newMotion,
        layout: newLayout,
        source_type: newSourceType,
        stock_query: newStockQuery.trim(),
      });
      setNewPrompt("");
      setNewStockQuery("");
      setNewSourceType("ai_image");
      setShowAddCue(false);
      onRefreshProject();
      onToast("Cue B-roll ditambahkan.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menambah cue B-roll.", true);
    }
  };

  const handleResetCamera = async () => {
    setResettingCamera(true);
    try {
      const updated = await api.resetClipCamera(project.id, clip.id);
      setStyle(updated.style);
      setSaveState("saved");
      onClipMutated(updated);
      onToast("Tracking wajah dan pengaturan kamera direset ke bawaan.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mereset pengaturan kamera.", true);
    } finally {
      setResettingCamera(false);
    }
  };

  const handleTrackFaces = async () => {
    setTrackingFaces(true);
    try {
      await persistClip({ silent: true });
      const updated = await api.trackClipFaces(project.id, clip.id);
      onClipMutated(updated);
      const count = updated.camera_shots?.length || 0;
      onToast(`Deteksi wajah selesai: ${count} shot kamera pembicara disusun.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mendeteksi wajah pembicara.", true);
    } finally {
      setTrackingFaces(false);
    }
  };

  const handleRenderMp4 = async () => {
    const saved = await persistClip({ silent: true });
    if (!saved) return;
    try {
      await api.renderClip(project.id, clip.id);
      onToast("Render MP4 dimulai dengan FFmpeg...");
      onRefreshProject();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai render MP4.", true);
    }
  };

  const handleRenderAbHooks = async () => {
    setRenderingAbHooks(true);
    try {
      const saved = await persistClip({ silent: true });
      if (!saved) return;
      await api.renderAbHooks(project.id, clip.id);
      onToast("Render 3 variasi A/B Hook dimulai di latar belakang.");
      onRefreshProject();
      window.setTimeout(() => onRefreshProject(), 2500);
      window.setTimeout(() => onRefreshProject(), 6500);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai render 3 variasi A/B Hook.", true);
    } finally {
      setRenderingAbHooks(false);
    }
  };

  const handleSuggestColdOpen = async () => {
    setSuggestingColdOpen(true);
    try {
      const res = await api.suggestColdOpen(project.id, clip.id);
      const nextStyle: ClipStyle = {
        ...style,
        cold_open_enabled: true,
        cold_open_start: res.cold_open_start,
        cold_open_duration: res.cold_open_duration,
      };
      setStyle(nextStyle);
      setSaveState("saved");
      if (res.clip) {
        onClipMutated(res.clip);
      } else {
        onClipMutated({ ...clip, style: nextStyle });
      }
      onToast(
        `Klimaks Cold-Open dipilih di ${res.cold_open_start.toFixed(1)}d (durasi ${res.cold_open_duration.toFixed(1)}d).`,
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memilih klimaks Cold-Open otomatis.", true);
    } finally {
      setSuggestingColdOpen(false);
    }
  };

  const handleDetectRemoveFillers = async () => {
    setDetectingFillers(true);
    try {
      const res = await api.detectFillers(project.id, clip.id, true);
      const nextStyle: ClipStyle = { ...style, auto_remove_fillers: true };
      setStyle(nextStyle);
      setSaveState("saved");
      if (res.clip) {
        onClipMutated(res.clip);
      }
      const found = res.filler_ranges?.length ?? 0;
      onToast(
        found > 0
          ? `${found} kata filler terdeteksi & dipotong (${res.trimmed_seconds.toFixed(1)}d terpangkas).`
          : "Tidak ditemukan kata filler di klip ini.",
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mendeteksi kata filler.", true);
    } finally {
      setDetectingFillers(false);
    }
  };

  const handleTranslateSubtitles = async () => {
    if (subtitleTranslateLang === "off") {
      onToast("Pilih bahasa target terjemahan terlebih dahulu.", true);
      return;
    }
    setTranslatingSubtitles(true);
    try {
      const updated = await api.translateClipSubtitles(
        project.id,
        clip.id,
        subtitleTranslateLang,
        subtitleBilingual,
      );
      setStyle(updated.style);
      setSaveState("saved");
      onClipMutated(updated);
      const count = updated.translated_captions?.length ?? 0;
      onToast(`Subtitle berhasil diterjemahkan (${count} baris).`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menerjemahkan subtitle.", true);
    } finally {
      setTranslatingSubtitles(false);
    }
  };

  const toggleMultiRatio = (ratio: AspectRatio) => {
    setSelectedMultiRatios((prev) =>
      prev.includes(ratio) ? prev.filter((r) => r !== ratio) : [...prev, ratio],
    );
  };

  const handleRenderMultiRatio = async () => {
    if (selectedMultiRatios.length === 0) {
      onToast("Pilih minimal 1 rasio untuk dirender.", true);
      return;
    }
    setRenderingMultiRatio(true);
    try {
      const saved = await persistClip({ silent: true });
      if (!saved) return;
      const res = await api.renderMultiRatio(project.id, clip.id, selectedMultiRatios);
      if (res.clip) {
        onClipMutated(res.clip);
      } else if (res.renders && res.renders.length > 0) {
        onClipMutated({ ...clip, multi_ratio_renders: res.renders });
      }
      onToast(`Render multi-rasio dimulai untuk ${selectedMultiRatios.join(", ")}.`);
      onRefreshProject();
      window.setTimeout(() => onRefreshProject(), 2500);
      window.setTimeout(() => onRefreshProject(), 6500);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai render multi-rasio.", true);
    } finally {
      setRenderingMultiRatio(false);
    }
  };

  const handleGenerateDub = async () => {
    setGeneratingDub(true);
    try {
      const saved = await persistClip({ silent: true });
      if (!saved) return;
      const res = await api.generateClipDub(project.id, clip.id, {
        target_lang: dubTargetLang,
        voice: style.dub_voice || "auto",
        mix_mode: dubMixMode,
      });
      if (res.engine) {
        setDubEngineUsed(res.engine);
      }
      setDubAudioCacheBust(Date.now());
      if (res.clip) {
        setStyle(res.clip.style);
        setSaveState("saved");
        onClipMutated(res.clip);
      } else {
        const nextStyle: ClipStyle = {
          ...style,
          dub_enabled: true,
          dub_language: dubTargetLang,
          dub_mix_mode: dubMixMode,
        };
        setStyle(nextStyle);
        onClipMutated({
          ...clip,
          dub_audio_filename: res.filename ?? res.dub_audio_filename ?? clip.dub_audio_filename ?? null,
          style: nextStyle,
        });
      }
      onRefreshProject();
      const engineLabel = formatDubEngineLabel(res.engine);
      onToast(`Dubbing AI (${dubTargetLang.toUpperCase()}) siap melalui ${engineLabel}.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal membuat AI Voice Dubbing.", true);
    } finally {
      setGeneratingDub(false);
    }
  };

  const handleAddBgmClick = async () => {
    if (window.klipdeskDesktop?.pickAudioFile) {
      setUploadingBgm(true);
      try {
        const picked = await window.klipdeskDesktop.pickAudioFile();
        if (!picked) return;
        const imported = await api.importBgmPath(picked.path);
        await loadBgmLibrary();
        updateStyleImmediate({ bgm_filename: imported.filename });
        onToast(`Musik latar "${imported.filename}" ditambahkan.`);
      } catch (err) {
        onToast(err instanceof Error ? err.message : "Gagal mengimpor file musik latar.", true);
      } finally {
        setUploadingBgm(false);
      }
      return;
    }
    bgmFileInputRef.current?.click();
  };

  const handleUploadBgmFile = async (file: File) => {
    setUploadingBgm(true);
    try {
      const uploaded = await api.uploadBgm(file);
      await loadBgmLibrary();
      updateStyleImmediate({ bgm_filename: uploaded.filename });
      onToast(`Musik latar "${uploaded.filename}" diunggah.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mengunggah musik latar.", true);
    } finally {
      setUploadingBgm(false);
    }
  };

  const handleDeleteSelectedBgm = async () => {
    if (!bgmFilename) return;
    if (!window.confirm(`Hapus file musik latar "${bgmFilename}" dari pustaka lokal?`)) return;
    setDeletingBgm(true);
    try {
      await api.deleteBgm(bgmFilename);
      updateStyleImmediate({ bgm_filename: null });
      await loadBgmLibrary();
      onToast("File musik latar dihapus.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus musik latar.", true);
    } finally {
      setDeletingBgm(false);
    }
  };

  const handleUploadFontFile = async (file: File) => {
    setUploadingFont(true);
    try {
      const uploaded = await api.uploadFont(file);
      await loadFontsLibrary();
      updateStyleImmediate({ custom_font_filename: uploaded.filename });
      onToast(`Font brand "${uploaded.display_name || uploaded.filename}" berhasil diunggah dan dipilih.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mengunggah font brand.", true);
    } finally {
      setUploadingFont(false);
    }
  };

  const handleDeleteSelectedFont = async () => {
    if (!customFontFilename) return;
    const label = selectedFontAsset?.display_name || customFontFilename;
    if (!window.confirm(`Hapus file font "${label}" dari pustaka lokal?`)) return;
    setDeletingFont(true);
    try {
      await api.deleteFont(customFontFilename);
      updateStyleImmediate({ custom_font_filename: null });
      await loadFontsLibrary();
      onToast("Font brand dihapus dari pustaka lokal.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus font brand.", true);
    } finally {
      setDeletingFont(false);
    }
  };

  const handleUploadBumperFile = async (file: File) => {
    setUploadingBumper(true);
    try {
      const uploaded = await api.uploadBumper(file);
      await loadBumpersLibrary();
      if (!introBumperFilename) {
        updateStyleImmediate({ intro_bumper_filename: uploaded.filename });
        onToast(`Bumper "${uploaded.filename}" diunggah dan dipasang sebagai Intro Bumper.`);
      } else if (!outroBumperFilename) {
        updateStyleImmediate({ outro_bumper_filename: uploaded.filename });
        onToast(`Bumper "${uploaded.filename}" diunggah dan dipasang sebagai Outro Bumper.`);
      } else {
        onToast(`Bumper "${uploaded.filename}" berhasil ditambahkan ke pustaka bumper.`);
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal mengunggah video bumper.", true);
    } finally {
      setUploadingBumper(false);
    }
  };

  const handleDeleteBumperFile = async (filename: string) => {
    if (!filename) return;
    if (!window.confirm(`Hapus file video bumper "${filename}" dari pustaka lokal?`)) return;
    setDeletingBumper(filename);
    try {
      await api.deleteBumper(filename);
      const patch: Partial<ClipStyle> = {};
      if (introBumperFilename === filename) patch.intro_bumper_filename = null;
      if (outroBumperFilename === filename) patch.outro_bumper_filename = null;
      if (Object.keys(patch).length > 0) {
        updateStyleImmediate(patch);
      }
      await loadBumpersLibrary();
      onToast(`Video bumper "${filename}" dihapus.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus video bumper.", true);
    } finally {
      setDeletingBumper(null);
    }
  };

  const handleGenerateCover = async () => {
    setGeneratingCover(true);
    try {
      await persistClip({ silent: true });
      const updated = await api.generateClipCover(project.id, clip.id);
      onClipMutated(updated);
      setCoverCacheBust(Date.now());
      onToast("Cover thumbnail (cover.jpg) berhasil dibuat.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal membuat cover thumbnail.", true);
    } finally {
      setGeneratingCover(false);
    }
  };

  const handleCreateExportPack = async () => {
    setCreatingPack(true);
    try {
      await persistClip({ silent: true });
      const res = await api.createExportPack(project.id, clip.id);
      const url = resolveApiUrl(res.download_url);
      setExportPackUrl(url);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_")}_pack.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      onToast("Export Pack (.zip) selesai dibuat dan mulai diunduh.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal membuat Export Pack (.zip).", true);
    } finally {
      setCreatingPack(false);
    }
  };

  const handleDeleteClipRender = async (
    scope: "main" | "ab" | "multi_ratio" | "all",
    filename?: string,
    confirmMessage?: string,
  ) => {
    const promptText =
      confirmMessage ||
      (scope === "all"
        ? `Hapus semua hasil render untuk klip "${clip.title}"? Video sumber dan pengaturan klip tetap aman.`
        : `Hapus file hasil render "${filename || ""}"?`);
    if (!window.confirm(promptText)) return;
    const key = filename ? `${scope}:${filename}` : scope;
    setDeletingRenderKey(key);
    try {
      const res = await api.deleteClipRender(project.id, clip.id, scope, filename);
      onClipMutated(res.clip);
      onRefreshProject();
      if (scope === "all") {
        setExportPackUrl(null);
      }
      const freedText = formatBytes(res.freed_bytes);
      onToast(
        res.removed_files > 0
          ? `Berhasil menghapus ${res.removed_files} file render (${freedText} dibebaskan).`
          : "Tidak ada file hasil render yang tersisa untuk dihapus.",
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus hasil render.", true);
    } finally {
      setDeletingRenderKey(null);
    }
  };

  const hasRenderArtifacts = Boolean(
    clip.render_output ||
      (clip.ab_renders && clip.ab_renders.length > 0) ||
      (clip.multi_ratio_renders && clip.multi_ratio_renders.length > 0) ||
      clip.cover_filename,
  );

  const downloadUrl = mediaUrl(project.id, clip.render_output);
  const dubAudioUrl = clip.dub_audio_filename
    ? `${mediaUrl(project.id, clip.dub_audio_filename)}${dubAudioCacheBust ? `?v=${dubAudioCacheBust}` : ""}`
    : "";
  const coverUrl = clip.cover_filename
    ? `${mediaUrl(project.id, clip.cover_filename)}${coverCacheBust ? `?v=${coverCacheBust}` : ""}`
    : "";
  const srtUrl = api.srtDownloadUrl(project.id, clip.id);
  const isDesktop = Boolean(window.klipdeskDesktop?.isDesktop);

  const handleRevealInFinder = async () => {
    if (!window.klipdeskDesktop) return;
    try {
      const { path } = await api.getClipOutputPath(project.id, clip.id);
      const ok = await window.klipdeskDesktop.revealInFinder(path);
      if (!ok) onToast("File hasil render tidak ditemukan di Finder.", true);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal membuka lokasi file.", true);
    }
  };

  const saveLabel =
    saveState === "saving"
      ? "Menyimpan..."
      : saveState === "dirty"
        ? "Belum disimpan"
        : saveState === "error"
          ? "Gagal menyimpan"
          : "Tersimpan";

  return (
    <aside className="inspector-panel" aria-label="Inspektor pengaturan klip">
      <div className="inspector-tabs" role="tablist" aria-label="Bagian editor klip">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "hook"}
          className={`inspector-tab ${tab === "hook" ? "active" : ""}`}
          onClick={() => setTab("hook")}
        >
          Hook
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "broll"}
          className={`inspector-tab ${tab === "broll" ? "active" : ""}`}
          onClick={() => setTab("broll")}
        >
          B-Roll{cues.length > 0 ? ` (${cues.length})` : ""}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "camera"}
          className={`inspector-tab ${tab === "camera" ? "active" : ""}`}
          onClick={() => setTab("camera")}
        >
          Kamera
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "watermark"}
          className={`inspector-tab ${tab === "watermark" ? "active" : ""}`}
          onClick={() => setTab("watermark")}
        >
          Watermark
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "export"}
          className={`inspector-tab ${tab === "export" ? "active" : ""}`}
          onClick={() => setTab("export")}
        >
          Export
        </button>
      </div>

      <div className="inspector-status-bar" aria-live="polite">
        <span className={`autosave-indicator state-${saveState}`}>
          <span className="autosave-dot" aria-hidden="true" />
          <span>{saveLabel}</span>
        </span>
        {saveState === "dirty" && (
          <button
            type="button"
            className="btn btn-ghost btn-xs"
            onClick={() => void persistClip()}
            disabled={saving}
          >
            Simpan Sekarang
          </button>
        )}
      </div>

      <div className="inspector-body">
        {tab === "hook" && (
          <>
            <div className="field-group">
              <label className="field-label" htmlFor="clip-title-in">
                Judul Klip
              </label>
              <input
                id="clip-title-in"
                type="text"
                className="text-input"
                value={title}
                onChange={(e) => {
                  setTitle(e.target.value);
                  setSaveState("dirty");
                }}
              />
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="clip-start-in">
                  Mulai (detik)
                </label>
                <input
                  id="clip-start-in"
                  type="number"
                  step="0.1"
                  min={0}
                  max={Math.max(0, project.duration - 1)}
                  className="text-input mono"
                  value={startTime}
                  onChange={(e) => {
                    setStartTime(Number(e.target.value));
                    setSaveState("dirty");
                  }}
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setStartTime(Number(currentPlayheadAbs.toFixed(2)));
                    setSaveState("dirty");
                  }}
                >
                  Set Playhead
                </button>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="clip-end-in">
                  Selesai (detik)
                </label>
                <input
                  id="clip-end-in"
                  type="number"
                  step="0.1"
                  min={1}
                  max={project.duration || 9999}
                  className="text-input mono"
                  value={endTime}
                  onChange={(e) => {
                    setEndTime(Number(e.target.value));
                    setSaveState("dirty");
                  }}
                />
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => {
                    setEndTime(Number(currentPlayheadAbs.toFixed(2)));
                    setSaveState("dirty");
                  }}
                >
                  Set Playhead
                </button>
              </div>
            </div>

            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={style.show_hook}
                onChange={(e) => updateStyleImmediate({ show_hook: e.target.checked })}
              />
              <span>Tampilkan Kartu Hook di Awal Klip</span>
            </label>

            <div className="field-group">
              <label className="field-label" htmlFor="hook-text-in">
                Teks Hook Pembuka (3 detik pertama)
              </label>
              <textarea
                id="hook-text-in"
                className="text-area"
                value={hookText}
                onChange={(e) => {
                  const val = e.target.value;
                  setHookText(val);
                  setSaveState("dirty");
                  onClipMutated({ ...clip, hook_text: val, hook_subtext: hookSubtext, style });
                }}
                placeholder="Tulis kalimat pembuka singkat yang menahan penonton..."
              />
            </div>

            {clip.hook_variants && clip.hook_variants.length > 0 && (
              <div className="field-group">
                <span className="field-label">Variasi Hook AI (klik untuk pakai)</span>
                <div className="hook-variants-list" role="group" aria-label="Pilihan variasi hook AI">
                  {clip.hook_variants.map((variant, vIdx) => {
                    const isCurrent = hookText.trim() === variant.trim();
                    const angleLabels = ["Kontrarian", "Penasaran", "Langsung"];
                    return (
                      <button
                        key={`${vIdx}-${variant.slice(0, 16)}`}
                        type="button"
                        className={`hook-variant-chip ${isCurrent ? "active" : ""}`}
                        onClick={() => {
                          setHookText(variant);
                          onClipMutated({ ...clip, hook_text: variant, hook_subtext: hookSubtext, style });
                          scheduleAutoSave();
                        }}
                      >
                        <span className="hook-variant-tag mono">
                          {angleLabels[vIdx] || `Opsi ${vIdx + 1}`}
                        </span>
                        <span className="hook-variant-text">{variant}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="field-group">
              <label className="field-label" htmlFor="hook-style-sel">
                Gaya Visual Hook
              </label>
              <select
                id="hook-style-sel"
                className="select-input"
                value={hookStyle}
                onChange={(e) => updateStyleImmediate({ hook_style: e.target.value as HookStyle })}
              >
                <option value="broadcast-card">Broadcast Card (Kartu gelap + garis oranye)</option>
                <option value="kinetic-bold">Kinetic Bold (Tipografi besar + highlight pill)</option>
                <option value="quote-callout">Quote Callout (Kutipan editorial podcast)</option>
                <option value="stat-impact">Stat Impact (Banner kontras + sorotan angka)</option>
              </select>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="hook-sub-in">
                Label Konteks Hook (opsional)
              </label>
              <input
                id="hook-sub-in"
                type="text"
                className="text-input"
                value={hookSubtext}
                onChange={(e) => {
                  const val = e.target.value;
                  setHookSubtext(val);
                  setSaveState("dirty");
                  onClipMutated({ ...clip, hook_text: hookText, hook_subtext: val, style });
                }}
                placeholder="Mis. STRATEGI RETENSI"
              />
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="hook-dur-in">
                  Durasi Hook (detik)
                </label>
                <input
                  id="hook-dur-in"
                  type="number"
                  step="0.2"
                  min={1.2}
                  max={8}
                  className="text-input mono"
                  value={style.hook_duration}
                  onChange={(e) => updateStyleImmediate({ hook_duration: Number(e.target.value) })}
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="hook-pos-sel">
                  Posisi Hook
                </label>
                <select
                  id="hook-pos-sel"
                  className="select-input"
                  value={style.hook_position}
                  onChange={(e) => updateStyleImmediate({ hook_position: e.target.value as ClipStyle["hook_position"] })}
                >
                  <option value="top">Atas (aman untuk wajah)</option>
                  <option value="center">Tengah layar</option>
                </select>
              </div>
            </div>

            <button type="button" className="btn btn-primary" onClick={() => void persistClip()} disabled={saving}>
              {saving ? "Menyimpan..." : "Simpan Hook & Trim"}
            </button>

            <div className="broll-card">
              <div className="panel-header-row">
                <strong style={{ fontSize: 13 }}>A/B Hook Fast-Render (3 Variasi)</strong>
                {(clip.ab_renders?.length ?? 0) > 0 && (
                  <span className="field-hint mono">{clip.ab_renders!.length} varian siap</span>
                )}
              </div>
              <span className="field-hint">
                Render cepat 3 variasi pembuka hook sekaligus (tanpa re-encode penuh) untuk A/B testing retensi.
              </span>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleRenderAbHooks()}
                disabled={renderingAbHooks || saving}
              >
                {renderingAbHooks ? "Memulai Render A/B..." : "Render 3 Variasi A/B Hook"}
              </button>

              {clip.ab_renders && clip.ab_renders.length > 0 && (
                <div className="ab-render-list">
                  {clip.ab_renders.map((item) => {
                    const abUrl = api.getAbHookVideoUrl(project.id, clip.id, item.filename);
                    return (
                      <div key={`${item.variant_index}-${item.filename}`} className="ab-render-item">
                        <div className="ab-render-item-head">
                          <span className="ab-render-variant-badge mono">Varian {item.variant_index}</span>
                          <div className="ab-render-actions">
                            <a
                              href={abUrl}
                              target="_blank"
                              rel="noreferrer"
                              className="btn btn-ghost btn-xs"
                            >
                              Buka
                            </a>
                            <a
                              href={abUrl}
                              download={`${clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_")}_v${item.variant_index}.mp4`}
                              className="btn btn-xs"
                            >
                              Unduh MP4
                            </a>
                            <button
                              type="button"
                              className="btn btn-danger btn-xs"
                              disabled={deletingRenderKey !== null || saving}
                              aria-label={`Hapus varian A/B Hook ${item.variant_index}`}
                              onClick={() =>
                                void handleDeleteClipRender(
                                  "ab",
                                  item.filename,
                                  `Hapus file render A/B Hook Varian ${item.variant_index}?`,
                                )
                              }
                            >
                              {deletingRenderKey === `ab:${item.filename}` ? "..." : "Hapus"}
                            </button>
                          </div>
                        </div>
                        <div className="ab-render-hook-text">{item.hook_text}</div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="broll-card">
              <div className="panel-header-row">
                <strong style={{ fontSize: 13 }}>Cold-Open Teaser</strong>
                <button
                  type="button"
                  className="btn btn-ghost btn-xs"
                  onClick={() => void handleSuggestColdOpen()}
                  disabled={suggestingColdOpen || saving}
                >
                  {suggestingColdOpen ? "Mencari..." : "Pilih Klimaks Otomatis"}
                </button>
              </div>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={coldOpenEnabled}
                  onChange={(e) => updateStyleImmediate({ cold_open_enabled: e.target.checked })}
                />
                <span>Aktifkan Cold-Open Teaser di Awal Klip</span>
              </label>
              <div className="two-col">
                <div className="field-group">
                  <label className="field-label" htmlFor="cold-open-start-in">
                    Mulai (detik)
                  </label>
                  <input
                    id="cold-open-start-in"
                    type="number"
                    step="0.2"
                    min={0}
                    max={Math.max(0, clipDur - 1)}
                    className="text-input mono"
                    value={coldOpenStart}
                    onChange={(e) => updateStyleImmediate({ cold_open_start: Number(e.target.value) })}
                  />
                </div>
                <div className="field-group">
                  <label className="field-label" htmlFor="cold-open-dur-in">
                    Durasi (1.5-4.5s)
                  </label>
                  <input
                    id="cold-open-dur-in"
                    type="number"
                    step="0.1"
                    min={1.5}
                    max={4.5}
                    className="text-input mono"
                    value={coldOpenDuration}
                    onChange={(e) =>
                      updateStyleImmediate({
                        cold_open_duration: Math.max(1.5, Math.min(4.5, Number(e.target.value))),
                      })
                    }
                  />
                </div>
              </div>
              <span className="field-hint">
                Menaruh cuplikan klimaks terbaik di detik 0 untuk menahan penonton agar tidak skip.
              </span>
            </div>
          </>
        )}

        {tab === "broll" && (
          <>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={handleGenerateAllBroll}
                disabled={cues.length === 0}
              >
                Generate Semua B-Roll
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => {
                  setNewStart(Math.max(1, Number((currentPlayheadAbs - clip.start_time).toFixed(1))));
                  setNewEnd(
                    Math.min(clipDur, Math.max(3, Number((currentPlayheadAbs - clip.start_time + 3.5).toFixed(1)))),
                  );
                  setShowAddCue((v) => !v);
                }}
              >
                {showAddCue ? "Tutup Form" : "+ Tambah Cue"}
              </button>
            </div>

            {showAddCue && (
              <form className="broll-card" onSubmit={handleAddCue}>
                <strong style={{ fontSize: 13 }}>Tambah Cue B-Roll Baru</strong>
                <div className="two-col">
                  <div className="field-group">
                    <label className="field-label" htmlFor="new-cue-start">
                      Mulai Offset (d)
                    </label>
                    <input
                      id="new-cue-start"
                      type="number"
                      step="0.2"
                      min={0}
                      max={clipDur}
                      className="text-input mono"
                      value={newStart}
                      onChange={(e) => setNewStart(Number(e.target.value))}
                    />
                  </div>
                  <div className="field-group">
                    <label className="field-label" htmlFor="new-cue-end">
                      Selesai Offset (d)
                    </label>
                    <input
                      id="new-cue-end"
                      type="number"
                      step="0.2"
                      min={0.5}
                      max={clipDur}
                      className="text-input mono"
                      value={newEnd}
                      onChange={(e) => setNewEnd(Number(e.target.value))}
                    />
                  </div>
                </div>
                <div className="field-group">
                  <label className="field-label" htmlFor="new-cue-source">
                    Sumber B-Roll
                  </label>
                  <select
                    id="new-cue-source"
                    className="select-input"
                    value={newSourceType}
                    onChange={(e) => setNewSourceType(e.target.value as BrollSourceType)}
                  >
                    <option value="ai_image">Gambar AI (Ken Burns)</option>
                    <option value="stock_video">Stock Video HD (Pexels/Pixabay)</option>
                  </select>
                </div>
                {newSourceType === "stock_video" && (
                  <div className="field-group">
                    <label className="field-label" htmlFor="new-cue-stock-query">
                      Kata Kunci Stock Video (Inggris, 2-4 kata)
                    </label>
                    <input
                      id="new-cue-stock-query"
                      type="text"
                      className="text-input"
                      value={newStockQuery}
                      onChange={(e) => setNewStockQuery(e.target.value)}
                      placeholder="coffee shop laptop typing"
                    />
                  </div>
                )}
                <div className="field-group">
                  <label className="field-label" htmlFor="new-cue-prompt">
                    Prompt Visual AI (Inggris direkomendasikan)
                  </label>
                  <textarea
                    id="new-cue-prompt"
                    className="text-area"
                    value={newPrompt}
                    onChange={(e) => setNewPrompt(e.target.value)}
                    placeholder="Cinematic close-up of a studio desk with warm tungsten lighting..."
                  />
                </div>
                <div className="two-col">
                  <select
                    className="select-input"
                    value={newMotion}
                    onChange={(e) => setNewMotion(e.target.value as BrollCue["motion"])}
                    aria-label="Efek gerak Ken Burns"
                  >
                    <option value="zoom-in">Ken Burns: Zoom In</option>
                    <option value="zoom-out">Ken Burns: Zoom Out</option>
                    <option value="pan-left">Ken Burns: Pan Kiri</option>
                    <option value="pan-right">Ken Burns: Pan Kanan</option>
                  </select>
                  <select
                    className="select-input"
                    value={newLayout}
                    onChange={(e) => setNewLayout(e.target.value as BrollCue["layout"])}
                    aria-label="Tata letak B-roll"
                  >
                    <option value="fullscreen">Fullscreen Overlay</option>
                    <option value="pip-top">Frame Atas (PIP)</option>
                  </select>
                </div>
                <button type="submit" className="btn btn-primary btn-sm">
                  Simpan Cue Baru
                </button>
              </form>
            )}

            {cues.length === 0 ? (
              <div className="rail-empty">
                Belum ada cue B-roll di klip ini. Klik <strong>+ Tambah Cue</strong> untuk menyisipkan visual AI dengan
                gerak Ken Burns.
              </div>
            ) : (
              cues.map((cue, idx) => {
                const imgSrc = mediaUrl(project.id, cue.image_filename);
                const videoSrc = mediaUrl(project.id, cue.video_filename);
                const cueSource: BrollSourceType = cue.source_type || "ai_image";
                const isStockVideo = cueSource === "stock_video";
                return (
                  <div key={cue.id} className="broll-card">
                    <div className="panel-header-row">
                      <strong style={{ fontSize: 12.5 }}>
                        Cue #{idx + 1}{" "}
                        <span className="mono" style={{ color: "var(--accent)", fontWeight: 500 }}>
                          {cue.start_offset}d - {cue.end_offset}d
                        </span>
                      </strong>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        onClick={() => handleDeleteCue(cue.id)}
                        aria-label={`Hapus B-roll cue ${idx + 1}`}
                      >
                        Hapus
                      </button>
                    </div>

                    <div className="field-group">
                      <label className="field-label" htmlFor={`cue-source-${cue.id}`}>
                        Sumber B-Roll
                      </label>
                      <select
                        id={`cue-source-${cue.id}`}
                        className="select-input"
                        value={cueSource === "upload" ? "ai_image" : cueSource}
                        onChange={(e) =>
                          handleCueFieldChange(cue.id, "source_type", e.target.value as BrollSourceType)
                        }
                      >
                        <option value="ai_image">Gambar AI (Ken Burns)</option>
                        <option value="stock_video">Stock Video HD (Pexels/Pixabay)</option>
                      </select>
                    </div>

                    {isStockVideo && (
                      <div className="field-group">
                        <label className="field-label" htmlFor={`cue-stock-${cue.id}`}>
                          Kata Kunci Stock Video (Inggris)
                        </label>
                        <input
                          id={`cue-stock-${cue.id}`}
                          type="text"
                          className="text-input"
                          value={cue.stock_query || ""}
                          onChange={(e) => handleCueFieldChange(cue.id, "stock_query", e.target.value)}
                          placeholder="Mis. city traffic night neon"
                        />
                      </div>
                    )}

                    <div className="broll-thumb-row">
                      {videoSrc && cue.status === "ready" ? (
                        <video
                          src={videoSrc}
                          muted
                          autoPlay
                          loop
                          playsInline
                          width={76}
                          height={104}
                          className="broll-thumb"
                        />
                      ) : imgSrc && cue.status === "ready" ? (
                        <img src={imgSrc} alt={cue.prompt} width={76} height={104} className="broll-thumb" />
                      ) : (
                        <div className="broll-thumb">
                          {cue.status === "generating" ? "Membuat..." : "Belum dibuat"}
                        </div>
                      )}

                      <div className="field-group">
                        <label className="field-label" htmlFor={`cue-prompt-${cue.id}`}>
                          Prompt Visual AI
                        </label>
                        <textarea
                          id={`cue-prompt-${cue.id}`}
                          className="text-area"
                          style={{ minHeight: 74, fontSize: 12.5 }}
                          value={cue.prompt}
                          onChange={(e) => handleCueFieldChange(cue.id, "prompt", e.target.value)}
                        />
                      </div>
                    </div>

                    {cue.reason && <span className="field-hint">{cue.reason}</span>}

                    {cue.error && (
                      <div className="banner-notice banner-error" style={{ padding: "8px 10px", fontSize: 12 }}>
                        <span>{cue.error}</span>
                      </div>
                    )}

                    <div className="two-col">
                      <select
                        className="select-input"
                        value={cue.motion}
                        onChange={(e) =>
                          handleCueFieldChange(cue.id, "motion", e.target.value as BrollCue["motion"])
                        }
                        aria-label={`Efek gerak cue ${idx + 1}`}
                      >
                        <option value="zoom-in">Zoom In</option>
                        <option value="zoom-out">Zoom Out</option>
                        <option value="pan-left">Pan Kiri</option>
                        <option value="pan-right">Pan Kanan</option>
                      </select>
                      <select
                        className="select-input"
                        value={cue.layout}
                        onChange={(e) =>
                          handleCueFieldChange(cue.id, "layout", e.target.value as BrollCue["layout"])
                        }
                        aria-label={`Tata letak cue ${idx + 1}`}
                      >
                        <option value="fullscreen">Fullscreen</option>
                        <option value="pip-top">Frame Atas</option>
                      </select>
                    </div>

                    <div className="two-col">
                      <input
                        type="number"
                        step="0.2"
                        min={0}
                        max={clipDur}
                        className="text-input mono"
                        value={cue.start_offset}
                        onChange={(e) => handleCueFieldChange(cue.id, "start_offset", Number(e.target.value))}
                        aria-label={`Detik mulai cue ${idx + 1}`}
                      />
                      <input
                        type="number"
                        step="0.2"
                        min={0.5}
                        max={clipDur}
                        className="text-input mono"
                        value={cue.end_offset}
                        onChange={(e) => handleCueFieldChange(cue.id, "end_offset", Number(e.target.value))}
                        aria-label={`Detik selesai cue ${idx + 1}`}
                      />
                    </div>

                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        style={{ flex: 1 }}
                        disabled={cue.status === "generating"}
                        onClick={() => handleGenerateOneBroll(cue.id)}
                      >
                        {cue.status === "generating"
                          ? isStockVideo
                            ? "Mengunduh Stock..."
                            : "Sedang Generate..."
                          : isStockVideo
                            ? cue.status === "ready"
                              ? "Cari Ulang Stock HD"
                              : "Ambil Stock Video HD"
                            : cue.status === "ready"
                              ? "Generate Ulang AI"
                              : "Generate Visual AI"}
                      </button>

                      <label className="btn btn-sm" style={{ margin: 0 }}>
                        <span>Upload</span>
                        <input
                          type="file"
                          accept="image/*"
                          style={{ display: "none" }}
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) void handleUploadCustomBroll(cue.id, f);
                          }}
                        />
                      </label>
                    </div>
                  </div>
                );
              })
            )}
          </>
        )}

        {tab === "camera" && (
          <>
            <div className="field-group">
              <label className="field-label" htmlFor="aspect-sel">
                Rasio Video Output
              </label>
              <select
                id="aspect-sel"
                className="select-input"
                value={style.aspect_ratio}
                onChange={(e) => updateStyleImmediate({ aspect_ratio: e.target.value as ClipStyle["aspect_ratio"] })}
              >
                <option value="9:16">9:16 Vertikal (TikTok, Reels, Shorts)</option>
                <option value="4:5">4:5 (Feed Instagram / LinkedIn)</option>
                <option value="1:1">1:1 Kotak (Feed)</option>
                <option value="16:9">16:9 Lanskap (Original)</option>
              </select>
            </div>

            {style.aspect_ratio === "9:16" && (
              <div className="broll-card">
                <div className="panel-header-row">
                  <strong style={{ fontSize: 13 }}>Podcast Multi-Speaker Tracking</strong>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => void handleResetCamera()}
                    disabled={resettingCamera || trackingFaces || saving}
                    title="Hapus hasil tracking dan kembalikan pengaturan kamera ke default"
                  >
                    {resettingCamera ? "Mereset..." : "Reset Kamera"}
                  </button>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="podcast-framing-sel">
                    Mode Tracking Wajah (1, 2, 3, 4+ Orang)
                  </label>
                  <select
                    id="podcast-framing-sel"
                    className="select-input"
                    value={style.podcast_framing || "auto-director"}
                    onChange={(e) => {
                      const nextMode = e.target.value as ClipStyle["podcast_framing"];
                      const nextStyle: ClipStyle = { ...style, podcast_framing: nextMode };
                      setStyle(nextStyle);
                      onClipMutated({
                        ...clip,
                        style: nextStyle,
                        camera_shots: [],
                        track_points: [],
                      });
                      scheduleAutoSave();
                    }}
                  >
                    <option value="auto-director">Auto Director (ikut pembicara aktif + 2/3+ orang otomatis)</option>
                    <option value="split-2">Selalu Split-Screen (2 Pembicara Paling Aktif)</option>
                    <option value="wide-2">Selalu Zoom-Out Wide (Semua Pembicara Utuh)</option>
                    <option value="manual">Manual Crop (atur posisi sendiri)</option>
                  </select>
                </div>

                {(style.podcast_framing || "auto-director") === "auto-director" && (
                  <div className="field-group">
                    <label className="field-label" htmlFor="two-speaker-sel">
                      Saat 2 Orang Berbicara Bersamaan (3+ orang otomatis Wide)
                    </label>
                    <select
                      id="two-speaker-sel"
                      className="select-input"
                      value={style.two_speaker_mode || "split-2"}
                      onChange={(e) => {
                        const nextTwo = e.target.value as ClipStyle["two_speaker_mode"];
                        const nextStyle: ClipStyle = { ...style, two_speaker_mode: nextTwo };
                        setStyle(nextStyle);
                        onClipMutated({
                          ...clip,
                          style: nextStyle,
                          camera_shots: [],
                          track_points: [],
                        });
                        scheduleAutoSave();
                      }}
                    >
                      <option value="split-2">2-Section Split-Screen (2 Pembicara Paling Aktif)</option>
                      <option value="wide-2">Zoom-Out Wide Semua Pembicara dalam 1 Frame</option>
                    </select>
                  </div>
                )}

                {(style.podcast_framing || "auto-director") !== "manual" && (
                  <>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ flex: 1 }}
                        onClick={() => void handleTrackFaces()}
                        disabled={trackingFaces || resettingCamera || saving}
                      >
                        {trackingFaces
                          ? "Mendeteksi Wajah & Pembicara..."
                          : (clip.camera_shots?.length || 0) > 0
                            ? `Deteksi Ulang (${clip.camera_shots?.length} shot)`
                            : "Deteksi Wajah"}
                      </button>
                      {((clip.camera_shots?.length || 0) > 0 || (clip.track_points?.length || 0) > 0) && (
                        <button
                          type="button"
                          className="btn btn-danger btn-sm"
                          onClick={() => void handleResetCamera()}
                          disabled={resettingCamera || trackingFaces || saving}
                        >
                          Reset
                        </button>
                      )}
                    </div>
                    {(clip.camera_shots?.length || 0) > 0 ? (
                      <span className="field-hint">
                        Rencana shot aktif:{" "}
                        {(clip.camera_shots || [])
                          .slice(0, 5)
                          .map((s) => s.label)
                          .join(" -> ")}
                        {(clip.camera_shots?.length || 0) > 5 ? " ..." : ""}
                      </span>
                    ) : (
                      <span className="field-hint">
                        Mendukung 1 hingga 6 pembicara. Klik Deteksi Wajah untuk preview halus 60 FPS, atau otomatis
                        berjalan saat Render MP4.
                      </span>
                    )}
                  </>
                )}
              </div>
            )}

            {((style.podcast_framing || "auto-director") === "manual" || style.aspect_ratio !== "9:16") && (
              <>
                <div className="field-group">
                  <label className="field-label" htmlFor="framing-sel">
                    Mode Framing Manual
                  </label>
                  <select
                    id="framing-sel"
                    className="select-input"
                    value={style.framing_mode}
                    onChange={(e) =>
                      updateStyleImmediate({ framing_mode: e.target.value as ClipStyle["framing_mode"] })
                    }
                  >
                    <option value="crop">Smart Crop Penuh</option>
                    <option value="blur-fit">Fit dengan Latar Blur</option>
                  </select>
                </div>

                {style.framing_mode === "crop" && (
                  <div className="field-group">
                    <label className="field-label" htmlFor="crop-offset-range">
                      Geser Posisi Crop Horizontal ({Math.round(style.crop_offset_x * 100)}%)
                    </label>
                    <input
                      id="crop-offset-range"
                      type="range"
                      min={-1}
                      max={1}
                      step={0.05}
                      value={style.crop_offset_x}
                      onChange={(e) => updateStyleImmediate({ crop_offset_x: Number(e.target.value) })}
                    />
                  </div>
                )}
              </>
            )}

            <div className="field-group">
              <label className="field-label" htmlFor="cam-motion-sel">
                Gerak Kamera Utama
              </label>
              <select
                id="cam-motion-sel"
                className="select-input"
                value={style.camera_motion || "dynamic"}
                onChange={(e) =>
                  updateStyleImmediate({ camera_motion: e.target.value as ClipStyle["camera_motion"] })
                }
              >
                <option value="dynamic">Dinamis (Opening Punch-In + Beat Close-Up)</option>
                <option value="cinematic">Sinematik Halus (Slow Push-In Kontinu)</option>
                <option value="static">Statis (Kamera Terkunci)</option>
              </select>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="trans-style-sel">
                Transisi Kamera & B-Roll
              </label>
              <select
                id="trans-style-sel"
                className="select-input"
                value={style.transition_style || "zoom-through"}
                onChange={(e) =>
                  updateStyleImmediate({ transition_style: e.target.value as ClipStyle["transition_style"] })
                }
              >
                <option value="zoom-through">Zoom-Through (Velocity Push + Motion Blur)</option>
                <option value="whip-pan">Whip Pan (Cut-the-Curve Horizontal)</option>
                <option value="slide-up">Slide Up (Vertical Elevation Cut)</option>
                <option value="fade">Halus (Optical Rack-Focus)</option>
              </select>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="sub-preset-sel">
                Gaya Subtitle Dinamis (Per Kata)
              </label>
              <select
                id="sub-preset-sel"
                className="select-input"
                value={style.subtitle_preset}
                onChange={(e) =>
                  updateStyleImmediate({ subtitle_preset: e.target.value as ClipStyle["subtitle_preset"] })
                }
              >
                <option value="hormozi">Bold Highlight Pill (gaya CapCut / Hormozi)</option>
                <option value="broadcast">Broadcast Lower-Third Strip</option>
                <option value="minimal">Minimalis Bersih</option>
                <option value="off">Matikan Subtitle</option>
              </select>
            </div>

            {style.subtitle_preset !== "off" && (
              <>
                <div className="field-group">
                  <span className="field-label">Warna Aksen Kata Aktif</span>
                  <div className="color-swatches">
                    {ACCENT_SWATCHES.map((hex) => (
                      <button
                        key={hex}
                        type="button"
                        className={`color-swatch ${style.subtitle_accent_color.toLowerCase() === hex.toLowerCase() ? "active" : ""}`}
                        style={{ backgroundColor: hex }}
                        aria-label={`Pilih warna aksen ${hex}`}
                        onClick={() => updateStyleImmediate({ subtitle_accent_color: hex })}
                      />
                    ))}
                  </div>
                </div>

                <label className="checkbox-row">
                  <input
                    type="checkbox"
                    checked={speakerColoredCaptions}
                    onChange={(e) => updateStyleImmediate({ speaker_colored_captions: e.target.checked })}
                  />
                  <span>Warna Subtitle Otomatis Beda per Pembicara</span>
                </label>
              </>
            )}

            <div className="broll-card">
              <strong style={{ fontSize: 13 }}>Font Brand Kustom (.ttf / .otf)</strong>
              <div className="field-group">
                <label className="field-label" htmlFor="custom-font-sel">
                  Pilih Font Brand
                </label>
                <div className="asset-picker-row">
                  <select
                    id="custom-font-sel"
                    className="select-input"
                    value={customFontFilename}
                    disabled={loadingFonts || uploadingFont}
                    onChange={(e) => updateStyleImmediate({ custom_font_filename: e.target.value || null })}
                  >
                    <option value="">Bawaan Sistem</option>
                    {fonts.map((item) => (
                      <option key={item.filename} value={item.filename}>
                        {item.display_name || item.filename} ({formatBytes(item.size_bytes)})
                      </option>
                    ))}
                    {customFontFilename && !fonts.some((f) => f.filename === customFontFilename) && (
                      <option value={customFontFilename}>{customFontFilename}</option>
                    )}
                  </select>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={uploadingFont}
                    onClick={() => fontFileInputRef.current?.click()}
                  >
                    {uploadingFont ? "Mengunggah..." : "Upload Font"}
                  </button>
                  {customFontFilename && (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={deletingFont}
                      aria-label={`Hapus font ${customFontFilename}`}
                      title="Hapus font terpilih"
                      onClick={() => void handleDeleteSelectedFont()}
                    >
                      Hapus
                    </button>
                  )}
                </div>
                <input
                  ref={fontFileInputRef}
                  type="file"
                  accept=".ttf,.otf,.ttc,.woff2"
                  style={{ display: "none" }}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleUploadFontFile(f);
                    e.target.value = "";
                  }}
                />
              </div>
              {selectedFontAsset ? (
                <div className="asset-upload-meta mono">
                  <span>{selectedFontAsset.display_name || selectedFontAsset.filename}</span>
                  <span>{formatBytes(selectedFontAsset.size_bytes)}</span>
                </div>
              ) : (
                <span className="field-hint">
                  Font kustom diterapkan otomatis ke Subtitle, Kartu Hook, dan teks Watermark saat preview live dan render MP4.
                </span>
              )}
            </div>

            <div className="broll-card">
              <strong style={{ fontSize: 13 }}>Animated Emoji & Retention Progress Bar</strong>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={captionEmojis}
                  onChange={(e) => updateStyleImmediate({ caption_emojis: e.target.checked })}
                />
                <span>Animated Emoji Kontekstual</span>
              </label>
              <span className="field-hint">
                Tampilkan emoji pop-in otomatis sesuai kata kunci di baris caption saat preview dan render.
              </span>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={progressBarEnabled}
                  onChange={(e) => updateStyleImmediate({ progress_bar_enabled: e.target.checked })}
                />
                <span>Retention Progress Bar</span>
              </label>

              {progressBarEnabled && (
                <div className="two-col">
                  <div className="field-group">
                    <label className="field-label" htmlFor="progress-bar-pos-sel">
                      Posisi Bar
                    </label>
                    <select
                      id="progress-bar-pos-sel"
                      className="select-input"
                      value={progressBarPosition}
                      onChange={(e) =>
                        updateStyleImmediate({
                          progress_bar_position: e.target.value as "top" | "bottom",
                        })
                      }
                    >
                      <option value="top">Atas</option>
                      <option value="bottom">Bawah</option>
                    </select>
                  </div>

                  <div className="field-group">
                    <label className="field-label" htmlFor="progress-bar-color-in">
                      Warna Bar
                    </label>
                    <div className="color-picker-row">
                      <input
                        id="progress-bar-color-in"
                        type="color"
                        className="color-picker-input"
                        value={progressBarColor}
                        onChange={(e) => updateStyleImmediate({ progress_bar_color: e.target.value })}
                      />
                      <span className="field-hint mono">{progressBarColor.toUpperCase()}</span>
                    </div>
                  </div>
                </div>
              )}
              <span className="field-hint">
                Garis progres memakai kurva momentum (cepat di awal) agar penonton bertahan hingga akhir klip.
              </span>
            </div>

            <div className="broll-card">
              <strong style={{ fontSize: 13 }}>Filler Words & Terjemahan Bilingual</strong>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={autoRemoveFillers}
                  onChange={(e) => updateStyleImmediate({ auto_remove_fillers: e.target.checked })}
                />
                <span>Auto-Hapus Filler Words (uh, um, eee, anu)</span>
              </label>

              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleDetectRemoveFillers()}
                disabled={detectingFillers || saving}
              >
                {detectingFillers ? "Mendeteksi Filler..." : "Deteksi & Hapus Filler"}
              </button>

              <div className="field-group">
                <label className="field-label" htmlFor="sub-translate-lang">
                  Terjemahan Subtitle
                </label>
                <select
                  id="sub-translate-lang"
                  className="select-input"
                  value={subtitleTranslateLang}
                  onChange={(e) =>
                    updateStyleImmediate({ subtitle_translate_lang: e.target.value as TranslateLang })
                  }
                >
                  <option value="off">Off (Bahasa Asli Saja)</option>
                  <option value="en">Inggris (English)</option>
                  <option value="id">Indonesia</option>
                  <option value="ms">Melayu</option>
                  <option value="ja">Jepang (Japanese)</option>
                  <option value="ko">Korea (Korean)</option>
                  <option value="es">Spanyol (Spanish)</option>
                </select>
              </div>

              {subtitleTranslateLang !== "off" && (
                <>
                  <label className="checkbox-row">
                    <input
                      type="checkbox"
                      checked={subtitleBilingual}
                      onChange={(e) => updateStyleImmediate({ subtitle_bilingual: e.target.checked })}
                    />
                    <span>Tampilkan 2 Baris (Bilingual)</span>
                  </label>

                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={() => void handleTranslateSubtitles()}
                      disabled={translatingSubtitles || saving}
                    >
                      {translatingSubtitles ? "Menerjemahkan..." : "Terjemahkan Subtitle"}
                    </button>
                    {(clip.translated_captions?.length ?? 0) > 0 && (
                      <span className="status-badge-pill is-ready mono">
                        {clip.translated_captions!.length} baris
                      </span>
                    )}
                  </div>
                </>
              )}
            </div>
          </>
        )}

        {tab === "watermark" && (
          <>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={watermark.enabled}
                onChange={(e) => updateWatermarkImmediate({ enabled: e.target.checked })}
              />
              <span>Aktifkan Watermark di Video</span>
            </label>

            <div className="field-group">
              <label className="field-label" htmlFor="wm-mode-sel">
                Tipe Watermark
              </label>
              <select
                id="wm-mode-sel"
                className="select-input"
                value={watermark.mode}
                onChange={(e) =>
                  updateWatermarkImmediate({ mode: e.target.value as WatermarkConfig["mode"] })
                }
              >
                <option value="text">Teks saja</option>
                <option value="logo">Logo saja</option>
                <option value="both">Logo + Teks bersamaan</option>
              </select>
            </div>

            {watermark.mode !== "text" && (
              <div className="broll-card">
                <span className="field-label">Upload Logo Watermark (PNG Transparan / JPG / WebP)</span>
                <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                  <div className="wm-logo-preview-well">
                    {watermark.logo_filename ? (
                      <img src={watermarkUrl(watermark.logo_filename)} alt="Pratinjau logo watermark" />
                    ) : (
                      <span className="field-hint" style={{ fontSize: 11, textAlign: "center" }}>
                        Kosong
                      </span>
                    )}
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: 8, flex: 1 }}>
                    <label className="btn btn-primary btn-sm" style={{ margin: 0 }}>
                      <span>
                        {uploadingLogo ? "Mengunggah..." : watermark.logo_filename ? "Ganti Logo" : "Upload Logo"}
                      </span>
                      <input
                        type="file"
                        accept="image/png,image/jpeg,image/webp,image/*"
                        style={{ display: "none" }}
                        disabled={uploadingLogo}
                        onChange={(e) => {
                          const f = e.target.files?.[0];
                          if (f) void handleUploadWatermarkLogo(f);
                          e.target.value = "";
                        }}
                      />
                    </label>
                    {watermark.logo_filename && (
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        onClick={() => updateWatermarkImmediate({ logo_filename: null })}
                      >
                        Hapus Logo
                      </button>
                    )}
                  </div>
                </div>
              </div>
            )}

            {watermark.mode !== "logo" && (
              <>
                <div className="field-group">
                  <label className="field-label" htmlFor="wm-text-in">
                    Teks Watermark
                  </label>
                  <input
                    id="wm-text-in"
                    type="text"
                    className="text-input"
                    value={watermark.text}
                    onChange={(e) => updateWatermarkImmediate({ text: e.target.value, enabled: true })}
                    placeholder="Contoh: @namachannel atau Brand Studio"
                  />
                </div>

                <div className="field-group">
                  <span className="field-label">Warna Teks Watermark</span>
                  <div className="color-swatches">
                    {["#F3F1EC", "#F5B73B", "#E86A33", "#38BDF8", "#111317"].map((hex) => (
                      <button
                        key={hex}
                        type="button"
                        className={`color-swatch ${watermark.text_color.toLowerCase() === hex.toLowerCase() ? "active" : ""}`}
                        style={{ backgroundColor: hex, border: hex === "#111317" ? "1px solid #4a576b" : undefined }}
                        aria-label={`Pilih warna teks watermark ${hex}`}
                        onClick={() => updateWatermarkImmediate({ text_color: hex })}
                      />
                    ))}
                  </div>
                </div>
              </>
            )}

            {watermark.mode === "both" && (
              <div className="field-group">
                <label className="field-label" htmlFor="wm-layout-sel">
                  Susunan Logo & Teks
                </label>
                <select
                  id="wm-layout-sel"
                  className="select-input"
                  value={watermark.layout}
                  onChange={(e) =>
                    updateWatermarkImmediate({ layout: e.target.value as WatermarkConfig["layout"] })
                  }
                >
                  <option value="horizontal">Sejajar (Logo di kiri, Teks di kanan)</option>
                  <option value="stacked">Bertumpuk (Logo di atas, Teks di bawah)</option>
                </select>
              </div>
            )}

            <div className="field-group">
              <span className="field-label">Posisi Bebas (atau seret langsung di Monitor Preview)</span>
              <div className="anchor-grid">
                {WM_ANCHORS.map((a) => (
                  <button
                    key={a.label}
                    type="button"
                    className="btn btn-sm"
                    onClick={() => updateWatermarkImmediate({ pos_x: a.x, pos_y: a.y, enabled: true })}
                  >
                    {a.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="wm-pos-x">
                  Posisi X ({Math.round(watermark.pos_x * 100)}%)
                </label>
                <input
                  id="wm-pos-x"
                  type="range"
                  min={0}
                  max={1}
                  step={0.01}
                  value={watermark.pos_x}
                  onChange={(e) => updateWatermarkImmediate({ pos_x: Number(e.target.value) })}
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="wm-pos-y">
                  Posisi Y ({Math.round(watermark.pos_y * 100)}%)
                </label>
                <input
                  id="wm-pos-y"
                  type="range"
                  min={0}
                  max={1}
                  step={0.01}
                  value={watermark.pos_y}
                  onChange={(e) => updateWatermarkImmediate({ pos_y: Number(e.target.value) })}
                />
              </div>
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="wm-scale">
                  Ukuran ({Math.round(watermark.scale * 100)}%)
                </label>
                <input
                  id="wm-scale"
                  type="range"
                  min={0.06}
                  max={0.45}
                  step={0.01}
                  value={watermark.scale}
                  onChange={(e) => updateWatermarkImmediate({ scale: Number(e.target.value) })}
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="wm-opacity">
                  Opasitas ({Math.round(watermark.opacity * 100)}%)
                </label>
                <input
                  id="wm-opacity"
                  type="range"
                  min={0.1}
                  max={1}
                  step={0.05}
                  value={watermark.opacity}
                  onChange={(e) => updateWatermarkImmediate({ opacity: Number(e.target.value) })}
                />
              </div>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              <button type="button" className="btn btn-primary" onClick={() => void persistClip()} disabled={saving}>
                {saving ? "Menyimpan..." : "Simpan Watermark Klip Ini"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={handleApplyWatermarkAll}
                disabled={applyingAllWm || saving}
              >
                {applyingAllWm ? "Menerapkan..." : "Terapkan ke Semua Klip Proyek"}
              </button>
            </div>
          </>
        )}

        {tab === "export" && (
          <>
            <div className="broll-card">
              <strong style={{ fontSize: 13 }}>Audio & Pacing Output</strong>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={audioPolishEnabled}
                  onChange={(e) => updateStyleImmediate({ audio_polish: e.target.checked })}
                />
                <span>Audio Mastering Podcast</span>
              </label>
              <span className="field-hint">
                Normalisasi -14 LUFS, Highpass 80Hz, Vocal EQ & Compressor agar suara vokal jernih di ponsel.
              </span>

              <div className="field-group">
                <span className="field-label">AI Voice Denoise</span>
                <div className="segmented-control" role="group" aria-label="Level AI Voice Denoise">
                  {(
                    [
                      { value: "off", label: "Off" },
                      { value: "light", label: "Ringan" },
                      { value: "studio", label: "Studio" },
                    ] as Array<{ value: VoiceDenoiseMode; label: string }>
                  ).map((opt) => (
                    <button
                      key={opt.value}
                      type="button"
                      className={`segmented-btn ${voiceDenoise === opt.value ? "active" : ""}`}
                      aria-pressed={voiceDenoise === opt.value}
                      onClick={() => updateStyleImmediate({ voice_denoise: opt.value })}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
              </div>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={voiceDereverb}
                  onChange={(e) => updateStyleImmediate({ voice_dereverb: e.target.checked })}
                />
                <span>De-Reverb Ruangan</span>
              </label>
              <span className="field-hint">
                Redam gema ruangan sebelum mastering -14 LUFS agar vokal terdengar dekat seperti studio.
              </span>

              <div className="field-group">
                <label className="field-label" htmlFor="jump-cut-sel">
                  Auto Silence Jump-Cut
                </label>
                <select
                  id="jump-cut-sel"
                  className="select-input"
                  value={jumpCutSilence}
                  onChange={(e) =>
                    updateStyleImmediate({
                      jump_cut_silence: e.target.value as NonNullable<ClipStyle["jump_cut_silence"]>,
                    })
                  }
                >
                  <option value="off">Off (Jeda asli dipertahankan)</option>
                  <option value="natural">Natural (Potong hening panjang, ritme wajar)</option>
                  <option value="tight">Tight (Potong cepat untuk retensi tinggi)</option>
                </select>
              </div>
            </div>

            <div className="broll-card">
              <strong style={{ fontSize: 13 }}>Sound Design & Musik Latar</strong>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={sfxEnabled}
                  onChange={(e) => updateStyleImmediate({ sfx_enabled: e.target.checked })}
                />
                <span>SFX Transisi & Hook (Whoosh / Pop)</span>
              </label>

              {sfxEnabled && (
                <div className="field-group">
                  <label className="field-label" htmlFor="sfx-vol-range">
                    Volume SFX ({sfxVolumeDb} dB)
                  </label>
                  <input
                    id="sfx-vol-range"
                    type="range"
                    min={-28}
                    max={-6}
                    step={1}
                    value={sfxVolumeDb}
                    onChange={(e) => updateStyleImmediate({ sfx_volume_db: Number(e.target.value) })}
                  />
                </div>
              )}

              <div className="field-group">
                <label className="field-label" htmlFor="bgm-track-sel">
                  Background Music (Auto-Ducking)
                </label>
                <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <select
                    id="bgm-track-sel"
                    className="select-input"
                    value={bgmFilename}
                    disabled={loadingBgm || uploadingBgm}
                    onChange={(e) => updateStyleImmediate({ bgm_filename: e.target.value || null })}
                  >
                    <option value="">Tanpa Musik Latar</option>
                    {bgmList.map((item) => (
                      <option key={item.filename} value={item.filename}>
                        {item.filename} ({formatBytes(item.size_bytes)})
                      </option>
                    ))}
                    {bgmFilename && !bgmList.some((b) => b.filename === bgmFilename) && (
                      <option value={bgmFilename}>{bgmFilename}</option>
                    )}
                  </select>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={uploadingBgm}
                    onClick={() => void handleAddBgmClick()}
                  >
                    {uploadingBgm ? "Mengunggah..." : "+ Tambah Musik"}
                  </button>
                  {bgmFilename && (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={deletingBgm}
                      aria-label={`Hapus musik latar ${bgmFilename}`}
                      title="Hapus file BGM ini"
                      onClick={() => void handleDeleteSelectedBgm()}
                    >
                      Hapus
                    </button>
                  )}
                </div>
                <input
                  ref={bgmFileInputRef}
                  type="file"
                  accept=".mp3,.wav,.m4a,.aac,.ogg,audio/*"
                  style={{ display: "none" }}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) void handleUploadBgmFile(f);
                    e.target.value = "";
                  }}
                />
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="bgm-vol-range">
                  Volume Musik Latar ({bgmVolumeDb} dB)
                </label>
                <input
                  id="bgm-vol-range"
                  type="range"
                  min={-32}
                  max={-10}
                  step={1}
                  disabled={!bgmFilename}
                  value={bgmVolumeDb}
                  onChange={(e) => updateStyleImmediate({ bgm_volume_db: Number(e.target.value) })}
                />
                <span className="field-hint">
                  Volume musik otomatis mengecil (sidechain auto-ducking) saat pembicara berbicara.
                </span>
              </div>
            </div>

            <div className="broll-card">
              <div className="panel-header-row">
                <strong style={{ fontSize: 13 }}>AI Voice Dubbing</strong>
                {dubEngineUsed && (
                  <span className="status-badge-pill is-ready mono">{formatDubEngineLabel(dubEngineUsed)}</span>
                )}
              </div>

              <div className="two-col">
                <div className="field-group">
                  <label className="field-label" htmlFor="dub-lang-sel">
                    Bahasa Dubbing
                  </label>
                  <select
                    id="dub-lang-sel"
                    className="select-input"
                    value={dubTargetLang}
                    onChange={(e) =>
                      updateStyleImmediate({
                        dub_language: e.target.value as Exclude<TranslateLang, "off">,
                      })
                    }
                  >
                    {DUB_LANG_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="dub-mix-sel">
                    Mode Campuran
                  </label>
                  <select
                    id="dub-mix-sel"
                    className="select-input"
                    value={dubMixMode}
                    onChange={(e) => updateStyleImmediate({ dub_mix_mode: e.target.value as DubMixMode })}
                  >
                    <option value="duck_original">Duck Suara Asli</option>
                    <option value="replace">Ganti Total</option>
                  </select>
                </div>
              </div>

              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void handleGenerateDub()}
                disabled={generatingDub || saving}
              >
                {generatingDub ? "Membuat Dubbing AI..." : "Generate Dubbing AI"}
              </button>

              <span className="field-hint">
                Engine aktif:{" "}
                <strong>
                  {dubEngineUsed ? formatDubEngineLabel(dubEngineUsed) : "OpenAI TTS / Edge TTS / macOS Offline"}
                </strong>
                . Fallback otomatis menjaga dubbing tetap berjalan meski offline.
              </span>

              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={dubEnabled}
                  disabled={!clip.dub_audio_filename}
                  onChange={(e) => updateStyleImmediate({ dub_enabled: e.target.checked })}
                />
                <span>Aktifkan Dubbing di Render</span>
              </label>

              {dubAudioUrl && (
                <div className="field-group">
                  <span className="field-label">Pratinjau Audio Dubbing</span>
                  <audio controls className="dub-audio-preview" src={dubAudioUrl} preload="metadata" />
                </div>
              )}
            </div>

            <div className="broll-card">
              <div className="panel-header-row">
                <strong style={{ fontSize: 13 }}>Intro & Outro Video Bumper (.mp4 / .mov)</strong>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={uploadingBumper}
                  onClick={() => bumperFileInputRef.current?.click()}
                >
                  {uploadingBumper ? "Mengunggah..." : "Upload Bumper"}
                </button>
              </div>
              <input
                ref={bumperFileInputRef}
                type="file"
                accept=".mp4,.mov,.webm,video/*"
                style={{ display: "none" }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleUploadBumperFile(f);
                  e.target.value = "";
                }}
              />

              <div className="field-group">
                <label className="field-label" htmlFor="intro-bumper-sel">
                  Intro Bumper (pembuka sebelum klip)
                </label>
                <div className="asset-picker-row">
                  <select
                    id="intro-bumper-sel"
                    className="select-input"
                    value={introBumperFilename}
                    disabled={loadingBumpers || uploadingBumper}
                    onChange={(e) => updateStyleImmediate({ intro_bumper_filename: e.target.value || null })}
                  >
                    <option value="">Tanpa Intro</option>
                    {bumpers.map((item) => (
                      <option key={`intro-${item.filename}`} value={item.filename}>
                        {item.filename} ({item.duration > 0 ? `${item.duration.toFixed(1)}d` : "video"})
                      </option>
                    ))}
                    {introBumperFilename && !bumpers.some((b) => b.filename === introBumperFilename) && (
                      <option value={introBumperFilename}>{introBumperFilename}</option>
                    )}
                  </select>
                  {introBumperFilename && (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={deletingBumper === introBumperFilename}
                      aria-label={`Hapus bumper ${introBumperFilename}`}
                      title="Hapus file bumper ini"
                      onClick={() => void handleDeleteBumperFile(introBumperFilename)}
                    >
                      Hapus
                    </button>
                  )}
                </div>
                {selectedIntroBumper && (
                  <div className="asset-upload-meta mono">
                    <span>
                      Durasi {selectedIntroBumper.duration.toFixed(1)}d |{" "}
                      {selectedIntroBumper.width > 0 && selectedIntroBumper.height > 0
                        ? `${selectedIntroBumper.width}x${selectedIntroBumper.height}`
                        : "Resolusi otomatis"}
                    </span>
                    <span>{formatBytes(selectedIntroBumper.size_bytes)}</span>
                  </div>
                )}
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="outro-bumper-sel">
                  Outro Bumper (penutup setelah klip)
                </label>
                <div className="asset-picker-row">
                  <select
                    id="outro-bumper-sel"
                    className="select-input"
                    value={outroBumperFilename}
                    disabled={loadingBumpers || uploadingBumper}
                    onChange={(e) => updateStyleImmediate({ outro_bumper_filename: e.target.value || null })}
                  >
                    <option value="">Tanpa Outro</option>
                    {bumpers.map((item) => (
                      <option key={`outro-${item.filename}`} value={item.filename}>
                        {item.filename} ({item.duration > 0 ? `${item.duration.toFixed(1)}d` : "video"})
                      </option>
                    ))}
                    {outroBumperFilename && !bumpers.some((b) => b.filename === outroBumperFilename) && (
                      <option value={outroBumperFilename}>{outroBumperFilename}</option>
                    )}
                  </select>
                  {outroBumperFilename && (
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      disabled={deletingBumper === outroBumperFilename}
                      aria-label={`Hapus bumper ${outroBumperFilename}`}
                      title="Hapus file bumper ini"
                      onClick={() => void handleDeleteBumperFile(outroBumperFilename)}
                    >
                      Hapus
                    </button>
                  )}
                </div>
                {selectedOutroBumper && (
                  <div className="asset-upload-meta mono">
                    <span>
                      Durasi {selectedOutroBumper.duration.toFixed(1)}d |{" "}
                      {selectedOutroBumper.width > 0 && selectedOutroBumper.height > 0
                        ? `${selectedOutroBumper.width}x${selectedOutroBumper.height}`
                        : "Resolusi otomatis"}
                    </span>
                    <span>{formatBytes(selectedOutroBumper.size_bytes)}</span>
                  </div>
                )}
              </div>

              <span className="field-hint">
                Intro dan Outro Bumper otomatis disesuaikan rasio & digabung mulus saat render MP4, serta ikut tersimpan di Brand Kit.
              </span>
            </div>

            <div className="broll-card">
              <div className="panel-header-row">
                <strong style={{ fontSize: 13 }}>Brand Kit Preset</strong>
                <span className="field-hint mono">{brandKits.length} preset</span>
              </div>

              {loadingKits ? (
                <span className="field-hint">Memuat Brand Kit...</span>
              ) : brandKits.length > 0 ? (
                <>
                  <div className="field-group">
                    <label className="field-label" htmlFor="brand-kit-sel">
                      Pilih Brand Kit Tersimpan
                    </label>
                    <div style={{ display: "flex", gap: 6 }}>
                      <select
                        id="brand-kit-sel"
                        className="select-input"
                        value={selectedKitId}
                        onChange={(e) => setSelectedKitId(e.target.value)}
                      >
                        {brandKits.map((kit) => (
                          <option key={kit.id} value={kit.id}>
                            {kit.name} ({kit.aspect_ratio}, {kit.subtitle_preset})
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className="btn btn-danger btn-sm"
                        onClick={() => void handleDeleteBrandKit()}
                        disabled={deletingKit || !selectedKitId}
                        aria-label="Hapus Brand Kit terpilih"
                        title="Hapus Brand Kit terpilih"
                      >
                        Hapus
                      </button>
                    </div>
                  </div>
                  <div className="two-col">
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void handleApplyBrandKit(false)}
                      disabled={saving || !selectedKitId}
                    >
                      Terapkan ke Klip Ini
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void handleApplyBrandKit(true)}
                      disabled={saving || !selectedKitId}
                    >
                      Terapkan ke Semua Klip
                    </button>
                  </div>
                </>
              ) : (
                <span className="field-hint">
                  Belum ada Brand Kit tersimpan. Simpan kombinasi kamera, subtitle, audio, dan watermark klip ini di
                  bawah.
                </span>
              )}

              <form onSubmit={handleSaveBrandKit} className="brand-kit-save-row">
                <div className="field-group" style={{ flex: 1 }}>
                  <label className="field-label" htmlFor="new-brand-kit-in">
                    Simpan Gaya Klip Saat Ini
                  </label>
                  <input
                    id="new-brand-kit-in"
                    type="text"
                    className="text-input"
                    value={newKitName}
                    onChange={(e) => setNewKitName(e.target.value)}
                    placeholder="Mis. Podcast Utama 9:16"
                    disabled={savingKit}
                  />
                </div>
                <button type="submit" className="btn btn-sm" disabled={savingKit || !newKitName.trim()}>
                  {savingKit ? "Menyimpan..." : "Simpan Gaya Ini ke Brand Kit"}
                </button>
              </form>
            </div>

            <button
              type="button"
              className="btn"
              onClick={() => void handleApplyStyleToAll()}
              disabled={applyingStyleAll || saving || project.clips.length <= 1}
            >
              {applyingStyleAll
                ? "Menerapkan ke Semua Klip..."
                : "Terapkan Gaya Klip Ini ke Semua Klip"}
            </button>

            <div style={{ display: "flex", flexDirection: "column", gap: 10, paddingTop: 4 }}>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleRenderMp4}
                disabled={clip.render_status === "rendering" || saving}
              >
                {clip.render_status === "rendering"
                  ? `Merender MP4 (${clip.render_progress}%)...`
                  : clip.render_status === "ready"
                    ? "Render Ulang MP4"
                    : "Render Klip ke MP4"}
              </button>

              {clip.render_status === "rendering" && (
                <div className="progress-track" aria-label="Progres render FFmpeg">
                  <div className="progress-fill" style={{ width: `${Math.max(8, clip.render_progress)}%` }} />
                </div>
              )}

              {clip.render_status === "error" && clip.render_error && (
                <div className="banner-notice banner-error" role="alert">
                  <span>{clip.render_error}</span>
                </div>
              )}

              {clip.render_status === "ready" && downloadUrl && (
                <div className="export-ready-box">
                  <strong style={{ fontSize: 13 }}>File MP4 siap diunduh</strong>
                  <span className="field-hint">
                    Sudah termasuk framing {style.aspect_ratio}, kartu hook, visual B-roll Ken Burns, audio mastering,
                    dan subtitle dinamis.
                  </span>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    {isDesktop && (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        style={{ flex: 1 }}
                        onClick={() => void handleRevealInFinder()}
                      >
                        Buka di Finder
                      </button>
                    )}
                    <a
                      href={downloadUrl}
                      download={`${clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_")}.mp4`}
                      className={`btn btn-sm ${isDesktop ? "" : "btn-primary"}`}
                      style={{ flex: 1 }}
                    >
                      Unduh File MP4
                    </a>
                  </div>
                </div>
              )}

              {hasRenderArtifacts && (
                <button
                  type="button"
                  className="btn btn-danger btn-sm"
                  onClick={() => void handleDeleteClipRender("all")}
                  disabled={clip.render_status === "rendering" || deletingRenderKey !== null || saving}
                >
                  {deletingRenderKey === "all" ? "Menghapus Hasil Render..." : "Hapus Hasil Render"}
                </button>
              )}

              <div className="broll-card">
                <div className="panel-header-row">
                  <strong style={{ fontSize: 13 }}>Export Multi-Rasio Sekaligus</strong>
                  {(clip.multi_ratio_renders?.length ?? 0) > 0 && (
                    <span className="field-hint mono">{clip.multi_ratio_renders!.length} file siap</span>
                  )}
                </div>

                <div className="multi-ratio-grid" role="group" aria-label="Pilih rasio untuk render multi-rasio">
                  {MULTI_RATIO_OPTIONS.map((opt) => {
                    const checked = selectedMultiRatios.includes(opt.ratio);
                    return (
                      <label
                        key={opt.ratio}
                        className={`multi-ratio-option ${checked ? "is-checked" : ""}`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleMultiRatio(opt.ratio)}
                        />
                        <span className="multi-ratio-option-body">
                          <span>{opt.label}</span>
                          <span className="field-hint mono">{opt.res}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>

                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => void handleRenderMultiRatio()}
                  disabled={renderingMultiRatio || selectedMultiRatios.length === 0 || saving}
                >
                  {renderingMultiRatio
                    ? `Merender ${selectedMultiRatios.length} Rasio...`
                    : `Render Multi-Rasio (${selectedMultiRatios.length})`}
                </button>

                {renderingMultiRatio && (
                  <div className="progress-track" aria-label="Progres render multi-rasio">
                    <div className="progress-fill" style={{ width: "45%" }} />
                  </div>
                )}

                {clip.multi_ratio_renders && clip.multi_ratio_renders.length > 0 && (
                  <div className="multi-ratio-list">
                    {clip.multi_ratio_renders.map((item) => {
                      const ratioUrl = api.getMultiRatioVideoUrl(project.id, clip.id, item.filename);
                      const safeSlug = clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_");
                      const ratioSlug = item.aspect_ratio.replace(":", "x");
                      return (
                        <div key={`${item.aspect_ratio}-${item.filename}`} className="multi-ratio-item">
                          <div className="multi-ratio-item-meta">
                            <span className="multi-ratio-chip mono">{item.aspect_ratio}</span>
                            <span className="multi-ratio-chip is-res mono">
                              {item.width}x{item.height}
                            </span>
                          </div>
                          <div className="ab-render-actions">
                            <a
                              href={ratioUrl}
                              download={`${safeSlug}_${ratioSlug}.mp4`}
                              className="btn btn-xs"
                            >
                              Unduh MP4
                            </a>
                            <button
                              type="button"
                              className="btn btn-danger btn-xs"
                              disabled={deletingRenderKey !== null || saving}
                              aria-label={`Hapus render rasio ${item.aspect_ratio}`}
                              onClick={() =>
                                void handleDeleteClipRender(
                                  "multi_ratio",
                                  item.filename,
                                  `Hapus file render rasio ${item.aspect_ratio}?`,
                                )
                              }
                            >
                              {deletingRenderKey === `multi_ratio:${item.filename}` ? "..." : "Hapus"}
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="broll-card">
                <strong style={{ fontSize: 13 }}>Cover & Multi-Platform Export Pack</strong>

                <div className="cover-preview-row">
                  {coverUrl ? (
                    <img
                      src={coverUrl}
                      alt={`Cover thumbnail ${clip.title}`}
                      width={68}
                      height={120}
                      className="cover-thumb"
                    />
                  ) : (
                    <div className="cover-thumb" aria-hidden="true">
                      Belum ada cover
                    </div>
                  )}

                  <div style={{ display: "flex", flexDirection: "column", gap: 8, flex: 1, minWidth: 0 }}>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void handleGenerateCover()}
                      disabled={generatingCover || saving}
                    >
                      {generatingCover
                        ? "Membuat Cover..."
                        : coverUrl
                          ? "Buat Ulang Cover (cover.jpg)"
                          : "Generate Cover (cover.jpg)"}
                    </button>
                    {coverUrl && (
                      <a
                        href={coverUrl}
                        download={`${clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_")}_cover.jpg`}
                        className="btn btn-ghost btn-xs"
                        style={{ alignSelf: "flex-start" }}
                      >
                        Unduh Cover JPG
                      </a>
                    )}
                    <span className="field-hint">
                      Frame vertikal dengan tipografi judul untuk thumbnail TikTok, Reels, dan Shorts.
                    </span>
                  </div>
                </div>

                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <a
                    href={srtUrl}
                    download={`${clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_")}.srt`}
                    className="btn btn-sm"
                  >
                    Unduh Subtitle .srt
                  </a>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => void handleCreateExportPack()}
                    disabled={creatingPack || saving}
                  >
                    {creatingPack ? "Mengemas Export Pack..." : "Buat & Unduh Export Pack (.zip)"}
                  </button>
                  {onScheduleClip && (
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => onScheduleClip(clip.id)}
                    >
                      Jadwalkan ke Kalender Publish
                    </button>
                  )}
                  {exportPackUrl && (
                    <a
                      href={exportPackUrl}
                      download={`${clip.title.replace(/[^a-zA-Z0-9_-]+/g, "_")}_pack.zip`}
                      className="field-hint"
                      style={{ color: "var(--status-ready)", textDecoration: "underline" }}
                    >
                      Klik di sini jika unduhan Export Pack (.zip) tidak otomatis mulai
                    </a>
                  )}
                  <span className="field-hint">
                    Berisi MP4 (jika sudah dirender), cover.jpg, subtitle .srt, serta teks copy khusus TikTok, IG Reels,
                    dan YT Shorts.
                  </span>
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </aside>
  );
}

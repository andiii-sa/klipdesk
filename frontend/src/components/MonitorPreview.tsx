import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, formatTimecode, getFontUrl, mediaUrl, watermarkUrl } from "../api/client";
import type {
  CameraShot,
  ClipItem,
  HookStyle,
  Project,
  SpeakerCoord,
  TrackPoint,
  WordCutRange,
  WordTimestamp,
} from "../types";

interface MonitorPreviewProps {
  project: Project;
  clip: ClipItem;
  seekRequest: { time: number; seq: number } | null;
  offsetSeekRequest?: { offset: number; nonce: number } | null;
  onPlayheadChange: (absoluteSeconds: number) => void;
  onOffsetChange?: (offset: number) => void;
  onWaveformLoaded?: (peaks: number[]) => void;
  onWatermarkPositionChange?: (posX: number, posY: number) => void;
  onClipMutated?: (updated: ClipItem) => void;
  onToast?: (msg: string, isError?: boolean) => void;
  timelineSlot?: React.ReactNode;
}

type SafeZonePlatform = "off" | "tiktok" | "reels" | "shorts";
type PlaybackSpeed = 1 | 1.5 | 2;
type CopyPlatformTab = "general" | "tiktok" | "reels" | "shorts";
type ShotOverridePreset = "speaker-1" | "speaker-2" | "split-2" | "split-3" | "grid-4" | "wide-2";

const SAFE_ZONE_OPTIONS: Array<{ key: SafeZonePlatform; label: string }> = [
  { key: "off", label: "Off" },
  { key: "tiktok", label: "TikTok" },
  { key: "reels", label: "IG Reels" },
  { key: "shorts", label: "YT Shorts" },
];

const COPY_PLATFORM_TABS: Array<{ key: CopyPlatformTab; label: string }> = [
  { key: "general", label: "Umum" },
  { key: "tiktok", label: "TikTok" },
  { key: "reels", label: "IG Reels" },
  { key: "shorts", label: "YT Shorts" },
];

const SHOT_OVERRIDE_OPTIONS: Array<{ key: ShotOverridePreset; label: string }> = [
  { key: "speaker-1", label: "Speaker 1" },
  { key: "speaker-2", label: "Speaker 2" },
  { key: "split-2", label: "Split-2" },
  { key: "split-3", label: "Split-3" },
  { key: "grid-4", label: "Grid-4" },
  { key: "wide-2", label: "Wide" },
];

const SPEAKER_CAPTION_EXTRA_COLORS = ["#38BDF8", "#4ADE80", "#F472B6", "#FB923C", "#A78BFA"];

const PLAYBACK_SPEEDS: PlaybackSpeed[] = [1, 1.5, 2];

const PREVIEW_EMOJI_RULES: Array<{ emoji: string; keywords: string[] }> = [
  { emoji: "💰", keywords: ["uang", "duit", "cuan", "bisnis", "money", "cash", "gaji", "kaya", "harga", "juta", "miliar"] },
  { emoji: "📈", keywords: ["naik", "profit", "tumbuh", "growth", "omzet", "grafik", "saham", "investasi", "scale"] },
  { emoji: "🔥", keywords: ["viral", "panas", "gila", "fire", "hot", "gokil", "meledak", "trending", "seru"] },
  { emoji: "🧠", keywords: ["ide", "otak", "ai", "brain", "mind", "pintar", "cerdas", "strategi", "pikir", "belajar"] },
  { emoji: "💡", keywords: ["rahasia", "fakta", "tips", "secret", "fact", "insight", "trik", "cara", "solusi"] },
  { emoji: "⚠️", keywords: ["bahaya", "jangan", "salah", "warning", "danger", "awas", "error", "jebakan", "risiko"] },
  { emoji: "😂", keywords: ["lucu", "ngakak", "haha", "ketawa", "funny", "lol", "kocak", "canda"] },
  { emoji: "🎯", keywords: ["sukses", "target", "goal", "juara", "menang", "fokus", "tepat", "hasil"] },
  { emoji: "⚡", keywords: ["cepat", "energi", "kilat", "fast", "energy", "power", "boost", "instan"] },
  { emoji: "❤️", keywords: ["cinta", "hati", "love", "sayang", "suka", "keluarga", "bahagia"] },
  { emoji: "🎙️", keywords: ["podcast", "mic", "suara", "audio", "ngobrol", "studio", "wawancara"] },
];

function pickPreviewEmoji(text: string): string | null {
  const cleaned = text
    .toLowerCase()
    .replace(/[^a-z0-9\s-]/g, " ")
    .trim();
  if (!cleaned) return null;
  const tokens = cleaned.split(/\s+/);
  for (const token of tokens) {
    for (const rule of PREVIEW_EMOJI_RULES) {
      if (rule.keywords.includes(token)) {
        return rule.emoji;
      }
    }
  }
  return null;
}

function inferShotPreset(shot: CameraShot): ShotOverridePreset {
  if (shot.mode === "split-2") return "split-2";
  if (shot.mode === "split-3") return "split-3";
  if (shot.mode === "grid-4") return "grid-4";
  if (shot.mode === "wide-2") return "wide-2";
  const d1 = Math.abs(shot.target_x - shot.speaker_1_x);
  const d2 = Math.abs(shot.target_x - shot.speaker_2_x);
  return d2 < d1 ? "speaker-2" : "speaker-1";
}

function buildOverriddenShot(shot: CameraShot, preset: ShotOverridePreset): CameraShot {
  const s1x = shot.speaker_1_x ?? 0.28;
  const s1y = shot.speaker_1_y ?? 0.42;
  const s2x = shot.speaker_2_x ?? 0.72;
  const s2y = shot.speaker_2_y ?? 0.42;
  const existingSpeakers = shot.speakers && shot.speakers.length > 0 ? shot.speakers : [];

  if (preset === "speaker-1") {
    return {
      ...shot,
      mode: "single",
      target_x: s1x,
      target_y: s1y,
      label: "Speaker 1",
    };
  }
  if (preset === "speaker-2") {
    return {
      ...shot,
      mode: "single",
      target_x: s2x,
      target_y: s2y,
      label: "Speaker 2",
    };
  }
  if (preset === "split-2") {
    return {
      ...shot,
      mode: "split-2",
      target_x: 0.5,
      target_y: (s1y + s2y) / 2,
      label: "Split 2 Pembicara",
    };
  }
  if (preset === "split-3") {
    const speakers3: SpeakerCoord[] =
      existingSpeakers.length >= 3
        ? existingSpeakers.slice(0, 3)
        : [
            { x: s1x, y: s1y, label: "Speaker 1" },
            { x: 0.5, y: 0.42, label: "Speaker 2" },
            { x: s2x, y: s2y, label: "Speaker 3" },
          ];
    return {
      ...shot,
      mode: "split-3",
      target_x: 0.5,
      target_y: 0.42,
      speakers: speakers3,
      label: "Split 3 Pembicara",
    };
  }
  if (preset === "grid-4") {
    const speakers4: SpeakerCoord[] =
      existingSpeakers.length >= 4
        ? existingSpeakers.slice(0, 4)
        : [
            { x: 0.22, y: 0.36, label: "Speaker 1" },
            { x: 0.42, y: 0.36, label: "Speaker 2" },
            { x: 0.62, y: 0.36, label: "Speaker 3" },
            { x: 0.82, y: 0.36, label: "Speaker 4" },
          ];
    return {
      ...shot,
      mode: "grid-4",
      target_x: 0.5,
      target_y: 0.42,
      speakers: speakers4,
      label: "Grid 4 Pembicara",
    };
  }
  return {
    ...shot,
    mode: "wide-2",
    target_x: 0.5,
    target_y: 0.42,
    label: "Wide Semua Wajah",
  };
}

function buildSpeakerColorLookup(phrases: PhraseGroup[], defaultAccent: string): Map<string, string> {
  const palette = [defaultAccent, ...SPEAKER_CAPTION_EXTRA_COLORS];
  const map = new Map<string, string>();
  for (const grp of phrases) {
    for (const w of grp.words) {
      const sp = w.speaker?.trim().toUpperCase();
      if (!sp || map.has(sp)) continue;
      const m = /^SPEAKER[_\-\s]*(\d+)$/.exec(sp);
      const color = m ? palette[Number(m[1]) % palette.length] : palette[map.size % palette.length];
      map.set(sp, color);
    }
  }
  return map;
}

interface PhraseGroup {
  start: number;
  end: number;
  words: WordTimestamp[];
}

function centerTargetToObjectPositionPct(targetNorm: number, srcAspect: number, boxAspect: number): number {
  // Exact CSS object-position % that places `targetNorm` (0..1 of source width) dead center inside `boxAspect`
  if (srcAspect <= boxAspect * 1.01) return 50;
  const visibleFrac = boxAspect / srcAspect;
  const denom = Math.max(0.001, 1 - visibleFrac);
  const pos = (targetNorm - visibleFrac / 2) / denom;
  return Math.max(0, Math.min(100, Math.round(pos * 1000) / 10));
}

function centerTargetYToObjectPositionPct(targetYNorm: number, srcAspect: number, boxAspect: number): number {
  if (srcAspect >= boxAspect * 0.99) return 50;
  const visibleFrac = srcAspect / boxAspect;
  const denom = Math.max(0.001, 1 - visibleFrac);
  const pos = (targetYNorm - visibleFrac * 0.42) / denom;
  return Math.max(0, Math.min(100, Math.round(pos * 1000) / 10));
}

function sampleSmoothTrackPoint(points: TrackPoint[], t: number): TrackPoint | null {
  if (!points || points.length === 0) return null;
  if (points.length === 1 || t <= points[0].t) return points[0];
  if (t >= points[points.length - 1].t) return points[points.length - 1];

  // Binary search for bracket [p0, p1]
  let lo = 0;
  let hi = points.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].t <= t) lo = mid;
    else hi = mid;
  }
  const p0 = points[lo];
  const p1 = points[lo + 1];
  if (p1.cut || p0.mode !== p1.mode) return p0;

  const span = Math.max(0.0001, p1.t - p0.t);
  const u = Math.max(0, Math.min(1, (t - p0.t) / span));
  const z0 = p0.zoom ?? 1;
  const z1 = p1.zoom ?? 1;
  return {
    t,
    x: p0.x + (p1.x - p0.x) * u,
    y: p0.y + (p1.y - p0.y) * u,
    mode: p0.mode,
    s1x: p0.s1x + (p1.s1x - p0.s1x) * u,
    s1y: p0.s1y + (p1.s1y - p0.s1y) * u,
    s2x: p0.s2x + (p1.s2x - p0.s2x) * u,
    s2y: p0.s2y + (p1.s2y - p0.s2y) * u,
    speakers: p0.speakers,
    active_speaker: p0.active_speaker,
    cut: false,
    zoom: z0 + (z1 - z0) * u,
  };
}

const COMMON_FILLER_TOKENS = new Set([
  "uh",
  "uhh",
  "um",
  "umm",
  "er",
  "erm",
  "eh",
  "ehh",
  "em",
  "emm",
  "eee",
  "ee",
  "hmm",
  "hm",
  "anu",
  "eee...",
]);

function normalizeWordToken(raw: string): string {
  return raw
    .toLowerCase()
    .replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, "");
}

function findMatchingCutIndex(start: number, end: number, cuts: WordCutRange[]): number {
  const mid = (start + end) / 2;
  const dur = Math.max(0.01, end - start);
  for (let i = 0; i < cuts.length; i++) {
    const cut = cuts[i];
    if (mid >= cut.start - 0.01 && mid <= cut.end + 0.01) return i;
    const overlap = Math.min(end, cut.end) - Math.max(start, cut.start);
    if (overlap > dur * 0.45) return i;
  }
  return -1;
}

function computeTrimmedSeconds(cuts: WordCutRange[], clipDuration: number): number {
  if (!cuts.length) return 0;
  const clamped = cuts
    .map((c) => [Math.max(0, Math.min(clipDuration, c.start)), Math.max(0, Math.min(clipDuration, c.end))] as const)
    .filter(([s, e]) => e > s)
    .sort((a, b) => a[0] - b[0]);
  if (!clamped.length) return 0;
  let total = 0;
  let curS = clamped[0][0];
  let curE = clamped[0][1];
  for (let i = 1; i < clamped.length; i++) {
    const [s, e] = clamped[i];
    if (s <= curE + 0.01) {
      curE = Math.max(curE, e);
    } else {
      total += curE - curS;
      curS = s;
      curE = e;
    }
  }
  total += curE - curS;
  return Math.round(total * 10) / 10;
}

function extractWordsForClip(project: Project, clip: ClipItem): WordTimestamp[] {
  const words: WordTimestamp[] = [];
  const clipDur = Math.max(0.5, clip.end_time - clip.start_time);

  for (const seg of project.transcript) {
    if (seg.end <= clip.start_time || seg.start >= clip.end_time) continue;
    const segSpeaker = seg.speaker ?? null;
    if (seg.words && seg.words.length > 0) {
      for (const w of seg.words) {
        if (w.end <= clip.start_time || w.start >= clip.end_time) continue;
        const text = w.word.trim();
        if (!text) continue;
        const s = Math.max(0, w.start - clip.start_time);
        const e = Math.min(clipDur, Math.max(s + 0.08, w.end - clip.start_time));
        words.push({
          word: text,
          start: Math.round(s * 1000) / 1000,
          end: Math.round(e * 1000) / 1000,
          speaker: w.speaker ?? segSpeaker,
        });
      }
    } else {
      const toks = seg.text.trim().split(/\s+/).filter(Boolean);
      if (toks.length === 0) continue;
      const segS = Math.max(0, seg.start - clip.start_time);
      const segE = Math.min(clipDur, seg.end - clip.start_time);
      const step = Math.max(0.1, (segE - segS) / toks.length);
      toks.forEach((tok, idx) => {
        const s = segS + idx * step;
        words.push({
          word: tok,
          start: Math.round(s * 1000) / 1000,
          end: Math.round(Math.min(clipDur, s + step) * 1000) / 1000,
          speaker: segSpeaker,
        });
      });
    }
  }

  words.sort((a, b) => a.start - b.start);
  return words;
}

function buildPhrasesForClip(project: Project, clip: ClipItem): PhraseGroup[] {
  const cuts = clip.excluded_word_ranges ?? [];
  const words = extractWordsForClip(project, clip).filter(
    (w) => findMatchingCutIndex(w.start, w.end, cuts) === -1,
  );
  const groups: PhraseGroup[] = [];
  let buf: WordTimestamp[] = [];

  for (const w of words) {
    const candidateLen = buf.reduce((acc, x) => acc + x.word.length + 1, 0) + w.word.length;
    const gap = buf.length > 0 ? w.start - buf[buf.length - 1].end : 0;
    if (buf.length > 0 && (buf.length >= 4 || candidateLen > 24 || gap > 0.75)) {
      groups.push({ start: buf[0].start, end: buf[buf.length - 1].end, words: buf });
      buf = [w];
    } else {
      buf.push(w);
    }
  }
  if (buf.length > 0) {
    groups.push({ start: buf[0].start, end: buf[buf.length - 1].end, words: buf });
  }
  return groups;
}

export function MonitorPreview({
  project,
  clip,
  seekRequest,
  offsetSeekRequest = null,
  onPlayheadChange,
  onOffsetChange,
  onWaveformLoaded,
  onWatermarkPositionChange,
  onClipMutated,
  onToast,
  timelineSlot,
}: MonitorPreviewProps) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const splitSecondVideoRef = useRef<HTMLVideoElement>(null);
  const splitThirdVideoRef = useRef<HTMLVideoElement>(null);
  const splitFourthVideoRef = useRef<HTMLVideoElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const wmBoxRef = useRef<HTMLDivElement>(null);
  const [draggingWm, setDraggingWm] = useState(false);
  const dragOffsetRef = useRef<{ dx: number; dy: number }>({ dx: 0, dy: 0 });
  const [viewMode, setViewMode] = useState<"live" | "rendered">("live");
  const [safeZone, setSafeZone] = useState<SafeZonePlatform>("off");
  const [playbackRate, setPlaybackRate] = useState<PlaybackSpeed>(1);
  const [playing, setPlaying] = useState(false);
  const [loopClip, setLoopClip] = useState(true);
  const [relTime, setRelTime] = useState(0);
  const [absTime, setAbsTime] = useState(clip.start_time);
  const [freeInspectMode, setFreeInspectMode] = useState(false);

  // Audio waveform peaks for timeline backdrop
  const [waveformPeaks, setWaveformPeaks] = useState<number[]>([]);

  // Interactive camera shot override state
  const [selectedShotIdx, setSelectedShotIdx] = useState<number | null>(null);
  const [shotOverridePreset, setShotOverridePreset] = useState<ShotOverridePreset>("speaker-1");
  const [savingShotOverride, setSavingShotOverride] = useState(false);

  // Text-based cut & auto filler removal state
  const [detectingFillers, setDetectingFillers] = useState(false);
  const [updatingWordCuts, setUpdatingWordCuts] = useState(false);

  // Dynamically loaded Custom Brand Font via browser FontFace API
  const [customFontFamily, setCustomFontFamily] = useState<string | undefined>(undefined);

  useEffect(() => {
    const filename = clip.style.custom_font_filename?.trim();
    if (!filename) {
      setCustomFontFamily(undefined);
      return;
    }
    if (typeof FontFace === "undefined" || typeof document === "undefined" || !("fonts" in document)) {
      return;
    }
    let cancelled = false;
    const safeId = filename.replace(/[^a-zA-Z0-9_-]/g, "_");
    const familyName = `KlipDeskBrandFont_${safeId}`;
    const alreadyLoaded = Array.from(document.fonts).some(
      (f) => f.family.replace(/^["']|["']$/g, "") === familyName && f.status === "loaded",
    );
    if (alreadyLoaded) {
      setCustomFontFamily(`"${familyName}", var(--font-sans)`);
      return;
    }
    const fontUrl = getFontUrl(filename);
    if (!fontUrl) {
      setCustomFontFamily(undefined);
      return;
    }
    const face = new FontFace(familyName, `url("${fontUrl}")`);
    face
      .load()
      .then((loaded) => {
        document.fonts.add(loaded);
        if (!cancelled) {
          setCustomFontFamily(`"${familyName}", var(--font-sans)`);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCustomFontFamily(undefined);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [clip.style.custom_font_filename]);

  const defaultSourceCredit = project.source_url
    ? `${project.title} (${project.source_url})`
    : project.title;
  const [copyPlatform, setCopyPlatform] = useState<CopyPlatformTab>("general");
  const [captionDraft, setCaptionDraft] = useState(clip.social_caption || "");
  const [platformCopyDraft, setPlatformCopyDraft] = useState<Record<string, string>>(clip.platform_copy || {});
  const [hashtagsDraft, setHashtagsDraft] = useState((clip.hashtags || []).join(" "));
  const [sourceDraft, setSourceDraft] = useState(clip.source_credit || defaultSourceCredit);
  const [genCaptionLoading, setGenCaptionLoading] = useState(false);
  const [savingCopy, setSavingCopy] = useState(false);

  useEffect(() => {
    setCaptionDraft(clip.social_caption || "");
    setPlatformCopyDraft(clip.platform_copy || {});
    setHashtagsDraft((clip.hashtags || []).join(" "));
    setSourceDraft(clip.source_credit || defaultSourceCredit);
  }, [clip.id, clip.social_caption, clip.platform_copy, clip.hashtags, clip.source_credit, defaultSourceCredit]);

  // Fetch audio waveform peaks whenever clip or trim range changes
  useEffect(() => {
    let cancelled = false;
    api
      .getClipWaveform(project.id, clip.id, 160)
      .then((res) => {
        if (!cancelled && Array.isArray(res.peaks)) {
          setWaveformPeaks(res.peaks);
          onWaveformLoaded?.(res.peaks);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setWaveformPeaks([]);
          onWaveformLoaded?.([]);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [project.id, clip.id, clip.start_time, clip.end_time, onWaveformLoaded]);

  // Clear shot selection if clip or shot count shrinks
  useEffect(() => {
    setSelectedShotIdx(null);
  }, [clip.id]);

  const parseHashtagsInput = (raw: string): string[] => {
    return raw
      .split(/[\s,]+/)
      .map((t) => t.trim())
      .filter(Boolean)
      .map((t) => (t.startsWith("#") ? t : `#${t}`));
  };

  const activePlatformCaptionText =
    copyPlatform === "general" ? captionDraft : platformCopyDraft[copyPlatform] || "";

  const handleActivePlatformCaptionChange = (value: string) => {
    if (copyPlatform === "general") {
      setCaptionDraft(value);
    } else {
      setPlatformCopyDraft((prev) => ({ ...prev, [copyPlatform]: value }));
    }
  };

  const handleGenerateCaption = async () => {
    setGenCaptionLoading(true);
    try {
      const updated = await api.generateClipCaption(project.id, clip.id);
      if (onClipMutated) onClipMutated(updated);
      setCaptionDraft(updated.social_caption || "");
      setPlatformCopyDraft(updated.platform_copy || {});
      setHashtagsDraft((updated.hashtags || []).join(" "));
      setSourceDraft(updated.source_credit || defaultSourceCredit);
      if (onToast) onToast("Caption multi-platform & hashtag berhasil dibuat dengan AI.");
    } catch (err) {
      if (onToast) onToast(err instanceof Error ? err.message : "Gagal membuat caption AI.", true);
    } finally {
      setGenCaptionLoading(false);
    }
  };

  const handleSaveSocialCopy = async () => {
    setSavingCopy(true);
    try {
      const cleanedPlatformCopy: Record<string, string> = {};
      for (const key of ["tiktok", "reels", "shorts"]) {
        const val = (platformCopyDraft[key] || "").trim();
        if (val) cleanedPlatformCopy[key] = val;
      }
      const updated = await api.updateClip(project.id, clip.id, {
        social_caption: captionDraft.trim(),
        platform_copy: cleanedPlatformCopy,
        hashtags: parseHashtagsInput(hashtagsDraft),
        source_credit: sourceDraft.trim(),
      });
      if (onClipMutated) onClipMutated(updated);
      if (onToast) onToast("Caption multi-platform, hashtag, dan sumber klip disimpan.");
    } catch (err) {
      if (onToast) onToast(err instanceof Error ? err.message : "Gagal menyimpan caption.", true);
    } finally {
      setSavingCopy(false);
    }
  };

  const handleCopyFullPost = async () => {
    const tags = parseHashtagsInput(hashtagsDraft).join(" ");
    const chosenText = activePlatformCaptionText.trim() || captionDraft.trim();
    const parts = [
      chosenText,
      sourceDraft.trim() ? `Sumber: ${sourceDraft.trim()}` : "",
      tags,
    ].filter(Boolean);
    const combined = parts.join("\n\n");
    if (!combined) {
      if (onToast) onToast("Caption masih kosong. Klik Buat dengan AI terlebih dahulu.", true);
      return;
    }
    const platformLabel =
      COPY_PLATFORM_TABS.find((t) => t.key === copyPlatform)?.label || "Umum";
    try {
      await navigator.clipboard.writeText(combined);
      if (onToast) onToast(`Caption (${platformLabel}), sumber klip, dan hashtag disalin ke clipboard.`);
    } catch {
      if (onToast) onToast("Gagal menyalin ke clipboard.", true);
    }
  };

  const handleSelectShotMarker = (idx: number, shot: CameraShot, e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    setSelectedShotIdx(idx);
    setShotOverridePreset(inferShotPreset(shot));
    setFreeInspectMode(false);
    const offset = Math.max(0, Math.min(clipDuration, shot.start_offset + 0.05));
    const v = videoRef.current;
    if (v) {
      if (viewMode === "rendered") {
        v.currentTime = offset;
      } else {
        v.currentTime = clip.start_time + offset;
        setAbsTime(clip.start_time + offset);
        onPlayheadChange(clip.start_time + offset);
      }
    }
    setRelTime(offset);
  };

  const handleApplyShotOverride = async () => {
    const shots = clip.camera_shots || [];
    if (selectedShotIdx === null || !shots[selectedShotIdx]) return;
    setSavingShotOverride(true);
    try {
      const nextShots = shots.map((sh, idx) =>
        idx === selectedShotIdx ? buildOverriddenShot(sh, shotOverridePreset) : sh,
      );
      const updated = await api.overrideClipShots(project.id, clip.id, nextShots);
      if (onClipMutated) onClipMutated(updated);
      const presetLabel =
        SHOT_OVERRIDE_OPTIONS.find((o) => o.key === shotOverridePreset)?.label || shotOverridePreset;
      if (onToast) onToast(`Shot #${selectedShotIdx + 1} diubah ke ${presetLabel}.`);
    } catch (err) {
      if (onToast) onToast(err instanceof Error ? err.message : "Gagal menerapkan override shot.", true);
    } finally {
      setSavingShotOverride(false);
    }
  };

  const clipDuration = Math.max(1, clip.end_time - clip.start_time);
  const sourceVideoUrl = mediaUrl(project.id, project.video_filename);
  const renderedVideoUrl = mediaUrl(project.id, clip.render_output);

  // Sync playbackRate to primary and multi-pane video elements
  useEffect(() => {
    if (videoRef.current) videoRef.current.playbackRate = playbackRate;
    if (splitSecondVideoRef.current) splitSecondVideoRef.current.playbackRate = playbackRate;
    if (splitThirdVideoRef.current) splitThirdVideoRef.current.playbackRate = playbackRate;
    if (splitFourthVideoRef.current) splitFourthVideoRef.current.playbackRate = playbackRate;
  }, [playbackRate, viewMode, clip.id]);

  // Reset to clip start when clip changes
  useEffect(() => {
    setViewMode("live");
    setFreeInspectMode(false);
    setRelTime(0);
    setAbsTime(clip.start_time);
    setPlaying(false);
    const v = videoRef.current;
    if (v) {
      v.pause();
      v.currentTime = clip.start_time;
      v.playbackRate = playbackRate;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clip.id]);

  const lastSeekSeqRef = useRef<number | null>(null);
  const lastOffsetSeekNonceRef = useRef<number | null>(null);
  const pendingSeekTimeRef = useRef<number | null>(null);

  useEffect(() => {
    onOffsetChange?.(relTime);
  }, [relTime, onOffsetChange]);

  // Handle relative-offset seek requests (e.g. from MultitrackTimeline)
  useEffect(() => {
    if (!offsetSeekRequest || offsetSeekRequest.nonce === lastOffsetSeekNonceRef.current) return;
    lastOffsetSeekNonceRef.current = offsetSeekRequest.nonce;

    const clamped = Math.max(0, Math.min(clipDuration, offsetSeekRequest.offset));
    setFreeInspectMode(false);
    const v = videoRef.current;
    if (v) {
      if (viewMode === "rendered") {
        v.currentTime = clamped;
      } else {
        v.currentTime = clip.start_time + clamped;
      }
    }
    setRelTime(clamped);
    setAbsTime(clip.start_time + clamped);
    onPlayheadChange(clip.start_time + clamped);
  }, [offsetSeekRequest, clip.start_time, clipDuration, viewMode, onPlayheadChange]);

  // Handle external seek requests (e.g. from transcript drawer) without hard-clamping to clip range
  useEffect(() => {
    if (!seekRequest || seekRequest.seq === lastSeekSeqRef.current) return;
    lastSeekSeqRef.current = seekRequest.seq;

    const v = videoRef.current;
    const maxDur = project.duration > 0 ? project.duration : v?.duration || Number.MAX_SAFE_INTEGER;
    const target = Math.max(0, Math.min(maxDur, seekRequest.time));
    const isOutside = target < clip.start_time - 0.05 || target > clip.end_time + 0.05;
    setFreeInspectMode(isOutside);

    if (viewMode !== "live") {
      pendingSeekTimeRef.current = target;
      setViewMode("live");
      setPlaying(false);
    } else if (v) {
      v.currentTime = target;
    }

    setAbsTime(target);
    setRelTime(Math.max(0, Math.min(clipDuration, target - clip.start_time)));
    onPlayheadChange(target);
  }, [seekRequest, clip.start_time, clip.end_time, clipDuration, project.duration, viewMode, onPlayheadChange]);

  const clipWords = useMemo(
    () => extractWordsForClip(project, clip),
    [project.transcript, clip.start_time, clip.end_time],
  );

  const wordCuts = clip.excluded_word_ranges ?? [];

  const trimmedSeconds = useMemo(
    () => computeTrimmedSeconds(wordCuts, clipDuration),
    [wordCuts, clipDuration],
  );

  const handleToggleWordCut = async (word: WordTimestamp) => {
    const existingIdx = findMatchingCutIndex(word.start, word.end, wordCuts);
    const nextRanges: WordCutRange[] =
      existingIdx >= 0
        ? wordCuts.filter((_, i) => i !== existingIdx)
        : [
            ...wordCuts,
            {
              start: Math.round(Math.max(0, word.start) * 1000) / 1000,
              end: Math.round(Math.min(clipDuration, word.end) * 1000) / 1000,
              reason: "manual" as const,
              text: word.word,
            },
          ].sort((a, b) => a.start - b.start);

    onClipMutated?.({ ...clip, excluded_word_ranges: nextRanges });
    setUpdatingWordCuts(true);
    try {
      const updated = await api.updateWordCuts(project.id, clip.id, nextRanges);
      onClipMutated?.(updated);
    } catch (err) {
      onToast?.(err instanceof Error ? err.message : "Gagal menyimpan potongan kata.", true);
    } finally {
      setUpdatingWordCuts(false);
    }
  };

  const handleDetectAndRemoveFillers = async () => {
    setDetectingFillers(true);
    try {
      const res = await api.detectFillers(project.id, clip.id, true);
      if (res.clip) {
        onClipMutated?.(res.clip);
      }
      const fillerCount = res.filler_ranges?.length ?? 0;
      if (fillerCount > 0) {
        onToast?.(`${fillerCount} kata filler dipotong otomatis (${res.trimmed_seconds.toFixed(1)}d terpangkas).`);
      } else {
        onToast?.("Tidak ditemukan kata filler di klip ini.");
      }
    } catch (err) {
      onToast?.(err instanceof Error ? err.message : "Gagal mendeteksi kata filler.", true);
    } finally {
      setDetectingFillers(false);
    }
  };

  const handleResetWordCuts = async () => {
    if (wordCuts.length === 0) return;
    setUpdatingWordCuts(true);
    try {
      const updated = await api.updateWordCuts(project.id, clip.id, [], false);
      onClipMutated?.(updated);
      onToast?.("Semua potongan kata direset.");
    } catch (err) {
      onToast?.(err instanceof Error ? err.message : "Gagal mereset potongan kata.", true);
    } finally {
      setUpdatingWordCuts(false);
    }
  };

  const phrases = useMemo(
    () => buildPhrasesForClip(project, clip),
    [project.transcript, clip.start_time, clip.end_time, clip.excluded_word_ranges],
  );

  const translateLang = clip.style.subtitle_translate_lang ?? "off";
  const hasTranslation =
    translateLang !== "off" && (clip.translated_captions?.length ?? 0) > 0;
  const isBilingualSubtitle = clip.style.subtitle_bilingual !== false;

  const activeTranslatedLine = useMemo(() => {
    if (!hasTranslation || freeInspectMode || clip.style.subtitle_preset === "off") return null;
    const lines = clip.translated_captions ?? [];
    for (const line of lines) {
      if (relTime >= line.start - 0.05 && relTime <= line.end + 0.12) {
        return line;
      }
    }
    return null;
  }, [hasTranslation, freeInspectMode, clip.style.subtitle_preset, clip.translated_captions, relTime]);

  const speakerColorMap = useMemo(
    () => buildSpeakerColorLookup(phrases, clip.style.subtitle_accent_color || "#F5B73B"),
    [phrases, clip.style.subtitle_accent_color],
  );
  const speakerColoredCaptions = clip.style.speaker_colored_captions ?? true;

  const activeCaption = useMemo(() => {
    if (clip.style.subtitle_preset === "off" || freeInspectMode) return null;
    for (const grp of phrases) {
      if (relTime >= grp.start - 0.05 && relTime <= grp.end + 0.12) {
        let activeIdx = 0;
        for (let i = 0; i < grp.words.length; i++) {
          if (relTime >= grp.words[i].start - 0.03) activeIdx = i;
        }
        return { words: grp.words, activeIdx, phraseStart: grp.start };
      }
    }
    return null;
  }, [phrases, relTime, clip.style.subtitle_preset, freeInspectMode]);

  const activeCaptionEmoji = useMemo(() => {
    if (
      viewMode !== "live" ||
      freeInspectMode ||
      !clip.style.caption_emojis ||
      clip.style.subtitle_preset === "off"
    ) {
      return null;
    }
    const textParts: string[] = [];
    if (activeCaption) {
      textParts.push(activeCaption.words.map((w) => w.word).join(" "));
    }
    if (activeTranslatedLine) {
      textParts.push(activeTranslatedLine.translated, activeTranslatedLine.original);
    }
    const joined = textParts.join(" ").trim();
    if (!joined) return null;
    return pickPreviewEmoji(joined);
  }, [
    viewMode,
    freeInspectMode,
    clip.style.caption_emojis,
    clip.style.subtitle_preset,
    activeCaption,
    activeTranslatedLine,
  ]);

  const retentionProgressPct = useMemo(() => {
    const raw = Math.max(0, Math.min(1, relTime / Math.max(0.1, clipDuration)));
    return Math.pow(raw, 0.82) * 100;
  }, [relTime, clipDuration]);

  const activeBroll = useMemo(() => {
    if (freeInspectMode) return undefined;
    return clip.broll_cues.find(
      (cue) =>
        cue.status === "ready" &&
        Boolean(cue.video_filename || cue.image_filename) &&
        relTime >= cue.start_offset &&
        relTime <= cue.end_offset,
    );
  }, [clip.broll_cues, relTime, freeInspectMode]);

  const showHookNow =
    viewMode === "live" &&
    !freeInspectMode &&
    clip.style.show_hook &&
    clip.hook_text.trim().length > 0 &&
    relTime <= clip.style.hook_duration;

  // High-frequency 60fps playback ticker so live face tracking glides smoothly
  useEffect(() => {
    if (!playing) return;
    let rafId = 0;
    const cuts = clip.excluded_word_ranges ?? [];
    const tick = () => {
      const v = videoRef.current;
      if (v && !v.paused) {
        if (viewMode === "rendered") {
          setRelTime(v.currentTime);
        } else if (freeInspectMode) {
          setAbsTime(v.currentTime);
          setRelTime(Math.max(0, Math.min(clipDuration, v.currentTime - clip.start_time)));
        } else if (v.currentTime >= clip.end_time) {
          if (loopClip) {
            v.currentTime = clip.start_time;
            setRelTime(0);
            setAbsTime(clip.start_time);
          } else {
            v.pause();
            setPlaying(false);
            v.currentTime = clip.end_time;
            setRelTime(clipDuration);
            setAbsTime(clip.end_time);
            return;
          }
        } else {
          const r = Math.max(0, v.currentTime - clip.start_time);
          const hitCut = cuts.find((c) => r >= c.start && r < c.end - 0.01);
          if (hitCut) {
            const jumpOffset = hitCut.end + 0.02;
            if (jumpOffset >= clipDuration - 0.02) {
              if (loopClip) {
                v.currentTime = clip.start_time;
                setRelTime(0);
                setAbsTime(clip.start_time);
              } else {
                v.pause();
                setPlaying(false);
                v.currentTime = clip.end_time;
                setRelTime(clipDuration);
                setAbsTime(clip.end_time);
                return;
              }
            } else {
              const nextAbs = clip.start_time + jumpOffset;
              v.currentTime = nextAbs;
              setRelTime(jumpOffset);
              setAbsTime(nextAbs);
            }
          } else {
            setRelTime(r);
            setAbsTime(v.currentTime);
          }
        }
      }
      rafId = window.requestAnimationFrame(tick);
    };
    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [playing, viewMode, freeInspectMode, clip.start_time, clip.end_time, clip.excluded_word_ranges, clipDuration, loopClip]);

  const handleTimeUpdate = () => {
    const v = videoRef.current;
    if (!v) return;
    if (viewMode === "rendered") {
      setRelTime(v.currentTime);
      return;
    }
    if (freeInspectMode) {
      setAbsTime(v.currentTime);
      setRelTime(Math.max(0, Math.min(clipDuration, v.currentTime - clip.start_time)));
      onPlayheadChange(v.currentTime);
      return;
    }
    if (v.currentTime >= clip.end_time) {
      if (loopClip) {
        v.currentTime = clip.start_time;
        setRelTime(0);
        setAbsTime(clip.start_time);
      } else {
        v.pause();
        setPlaying(false);
        v.currentTime = clip.end_time;
        setRelTime(clipDuration);
        setAbsTime(clip.end_time);
      }
      return;
    }
    const r = Math.max(0, v.currentTime - clip.start_time);
    const hitCut = (clip.excluded_word_ranges ?? []).find((c) => r >= c.start && r < c.end - 0.01);
    if (hitCut && !v.paused) {
      const jumpOffset = Math.min(clipDuration, hitCut.end + 0.02);
      const nextAbs = clip.start_time + jumpOffset;
      v.currentTime = nextAbs;
      setRelTime(jumpOffset);
      setAbsTime(nextAbs);
      onPlayheadChange(nextAbs);
      return;
    }
    setRelTime(r);
    setAbsTime(v.currentTime);
    onPlayheadChange(v.currentTime);
  };

  const pauseVideo = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    v.pause();
    setPlaying(false);
  }, []);

  const togglePlay = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      if (
        viewMode === "live" &&
        !freeInspectMode &&
        (v.currentTime < clip.start_time || v.currentTime >= clip.end_time - 0.05)
      ) {
        v.currentTime = clip.start_time;
      }
      v.playbackRate = playbackRate;
      void v.play();
      setPlaying(true);
    } else {
      v.pause();
      setPlaying(false);
    }
  }, [viewMode, freeInspectMode, clip.start_time, clip.end_time, playbackRate]);

  const nudgeTime = useCallback(
    (delta: number) => {
      const v = videoRef.current;
      if (!v) return;
      if (viewMode === "rendered") {
        const next = Math.max(0, Math.min(v.duration || clipDuration, v.currentTime + delta));
        v.currentTime = next;
        setRelTime(next);
        return;
      }
      if (freeInspectMode) {
        const maxDur = project.duration > 0 ? project.duration : v.duration || 9999;
        const target = Math.max(0, Math.min(maxDur, v.currentTime + delta));
        v.currentTime = target;
        setAbsTime(target);
        setRelTime(Math.max(0, Math.min(clipDuration, target - clip.start_time)));
        onPlayheadChange(target);
        return;
      }
      const target = Math.max(clip.start_time, Math.min(clip.end_time, v.currentTime + delta));
      v.currentTime = target;
      setAbsTime(target);
      setRelTime(target - clip.start_time);
      onPlayheadChange(target);
    },
    [viewMode, freeInspectMode, clip.start_time, clip.end_time, clipDuration, project.duration, onPlayheadChange],
  );

  const returnToClipRange = () => {
    setFreeInspectMode(false);
    const v = videoRef.current;
    if (v) {
      v.currentTime = clip.start_time;
    }
    setAbsTime(clip.start_time);
    setRelTime(0);
    onPlayheadChange(clip.start_time);
  };

  const cyclePlaybackRate = () => {
    const idx = PLAYBACK_SPEEDS.indexOf(playbackRate);
    const next = PLAYBACK_SPEEDS[(idx + 1) % PLAYBACK_SPEEDS.length];
    setPlaybackRate(next);
  };

  // Global keyboard shortcuts: Space (Play/Pause), J (-2s), K (Pause), L (+2s)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) {
        return;
      }
      if (e.code === "Space") {
        // Keep native keyboard activation on focused buttons, links, tabs, or sliders
        if (
          tag === "BUTTON" ||
          tag === "A" ||
          target?.getAttribute("role") === "tab" ||
          target?.getAttribute("role") === "slider"
        ) {
          return;
        }
        e.preventDefault();
        togglePlay();
        return;
      }
      const key = e.key.toLowerCase();
      if (key === "j") {
        e.preventDefault();
        nudgeTime(-2);
      } else if (key === "l") {
        e.preventDefault();
        nudgeTime(2);
      } else if (key === "k") {
        e.preventDefault();
        pauseVideo();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [togglePlay, nudgeTime, pauseVideo]);

  const handleTimelineClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const offset = ratio * clipDuration;
    setFreeInspectMode(false);
    const v = videoRef.current;
    if (v) {
      if (viewMode === "rendered") {
        v.currentTime = offset;
      } else {
        v.currentTime = clip.start_time + offset;
        setAbsTime(clip.start_time + offset);
        onPlayheadChange(clip.start_time + offset);
      }
    }
    setRelTime(offset);
  };

  const ratioClass =
    clip.style.aspect_ratio === "16:9"
      ? "ratio-16-9"
      : clip.style.aspect_ratio === "1:1"
        ? "ratio-1-1"
        : clip.style.aspect_ratio === "4:5"
          ? "ratio-4-5 stage-4x5"
          : "ratio-9-16";

  const cropPosPercent = Math.round(50 + clip.style.crop_offset_x * 50);
  const cameraMotion = clip.style.camera_motion || "dynamic";
  const transitionStyle = clip.style.transition_style || "zoom-through";

  // Live preview camera transform matching FFmpeg beat-synced punch-ins + velocity-matched B-roll seams
  const beatCuts = useMemo(() => {
    const cuts: number[] = [0];
    let last = 0;
    for (const seg of project.transcript) {
      const rs = seg.start - clip.start_time;
      if (rs <= 2.8 || rs >= clipDuration - 2.0) continue;
      if (rs - last >= 5.0) {
        cuts.push(rs);
        last = rs;
      }
    }
    if (cuts.length === 1 && clipDuration > 8.0) {
      for (let t = 5.5; t < clipDuration - 2.2; t += 5.5) cuts.push(t);
    }
    return cuts;
  }, [project.transcript, clip.start_time, clipDuration]);

  const podcastFraming = clip.style.podcast_framing || "auto-director";
  const activeShot = useMemo(() => {
    if (viewMode !== "live" || freeInspectMode || podcastFraming === "manual" || clip.style.aspect_ratio !== "9:16") {
      return null;
    }
    const shots = clip.camera_shots || [];
    if (shots.length === 0) return null;
    return (
      shots.find((s) => relTime >= s.start_offset && relTime <= s.end_offset) ||
      shots[shots.length - 1]
    );
  }, [viewMode, freeInspectMode, podcastFraming, clip.style.aspect_ratio, clip.camera_shots, relTime]);

  const smoothPt = useMemo(() => {
    if (viewMode !== "live" || freeInspectMode || podcastFraming === "manual" || clip.style.aspect_ratio !== "9:16") {
      return null;
    }
    return sampleSmoothTrackPoint(clip.track_points || [], relTime);
  }, [viewMode, freeInspectMode, podcastFraming, clip.style.aspect_ratio, clip.track_points, relTime]);

  const activeMode = smoothPt?.mode || activeShot?.mode || "single";
  const hasMultiShot = Boolean(smoothPt || activeShot);
  const isSplit2Shot = Boolean(hasMultiShot && activeMode === "split-2");
  const isSplit3Shot = Boolean(hasMultiShot && activeMode === "split-3");
  const isGrid4Shot = Boolean(hasMultiShot && activeMode === "grid-4");
  const isAnyMultiPaneShot = isSplit2Shot || isSplit3Shot || isGrid4Shot;
  const isWideShot = Boolean(hasMultiShot && activeMode === "wide-2");

  const trackTargetX = smoothPt ? smoothPt.x : (activeShot?.target_x ?? 0.5);
  const trackTargetY = smoothPt ? smoothPt.y : (activeShot?.target_y ?? 0.42);
  const trackS1X = smoothPt ? smoothPt.s1x : (activeShot?.speaker_1_x ?? 0.28);
  const trackS1Y = smoothPt ? smoothPt.s1y : (activeShot?.speaker_1_y ?? 0.42);
  const trackS2X = smoothPt ? smoothPt.s2x : (activeShot?.speaker_2_x ?? 0.72);
  const trackS2Y = smoothPt ? smoothPt.s2y : (activeShot?.speaker_2_y ?? 0.42);

  const multiSpeakers: SpeakerCoord[] = useMemo(() => {
    const raw = (smoothPt?.speakers && smoothPt.speakers.length > 0
      ? smoothPt.speakers
      : activeShot?.speakers) || [];
    if (isGrid4Shot) {
      if (raw.length >= 4) return raw.slice(0, 4);
      return [
        raw[0] || { x: 0.22, y: 0.38 },
        raw[1] || { x: 0.42, y: 0.38 },
        raw[2] || { x: 0.62, y: 0.38 },
        raw[3] || { x: 0.82, y: 0.38 },
      ];
    }
    if (isSplit3Shot) {
      if (raw.length >= 3) return raw.slice(0, 3);
      return [
        raw[0] || { x: trackS1X, y: trackS1Y },
        raw[1] || { x: 0.5, y: 0.42 },
        raw[2] || { x: trackS2X, y: trackS2Y },
      ];
    }
    return [
      { x: trackS1X, y: trackS1Y },
      { x: trackS2X, y: trackS2Y },
    ];
  }, [smoothPt?.speakers, activeShot?.speakers, isGrid4Shot, isSplit3Shot, trackS1X, trackS1Y, trackS2X, trackS2Y]);

  const srcAspect = project.width > 0 && project.height > 0 ? project.width / project.height : 16 / 9;
  const boxAspect =
    clip.style.aspect_ratio === "16:9"
      ? 16 / 9
      : clip.style.aspect_ratio === "1:1"
        ? 1
        : clip.style.aspect_ratio === "4:5"
          ? 4 / 5
          : 9 / 16;
  const wmPreviewRefWidth =
    clip.style.aspect_ratio === "16:9"
      ? 560
      : clip.style.aspect_ratio === "1:1"
        ? 420
        : clip.style.aspect_ratio === "4:5"
          ? 340
          : 285;

  // Keep secondary multi-pane videos synchronized with primary playhead without unmounting primary audio
  useEffect(() => {
    const v1 = videoRef.current;
    if (!v1) return;
    const syncPeer = (peer: HTMLVideoElement | null, active: boolean) => {
      if (!peer) return;
      if (!active) {
        if (!peer.paused) peer.pause();
        return;
      }
      peer.playbackRate = playbackRate;
      if (Math.abs(peer.currentTime - v1.currentTime) > 0.14) {
        peer.currentTime = v1.currentTime;
      }
      if (!v1.paused && peer.paused) {
        void peer.play().catch(() => {});
      } else if (v1.paused && !peer.paused) {
        peer.pause();
      }
    };
    syncPeer(splitSecondVideoRef.current, isSplit2Shot || isSplit3Shot || isGrid4Shot);
    syncPeer(splitThirdVideoRef.current, isSplit3Shot || isGrid4Shot);
    syncPeer(splitFourthVideoRef.current, isGrid4Shot);
  }, [isSplit2Shot, isSplit3Shot, isGrid4Shot, playing, relTime, playbackRate]);

  const splitPaneStyle = (sx: number, sy: number, paneAspect = 1080 / 958) => {
    const sep = Math.max(0.22, Math.abs(trackS2X - trackS1X));
    const zoom = isGrid4Shot ? 1.55 : isSplit3Shot ? 1.48 : Math.max(1.45, Math.min(2.15, 0.56 / sep));
    const objX = centerTargetToObjectPositionPct(sx, srcAspect, paneAspect);
    const objY = centerTargetYToObjectPositionPct(sy, srcAspect, paneAspect);
    return {
      objectPosition: `${objX}% ${objY}%`,
      transformOrigin: `${Math.round(sx * 100)}% ${Math.round(sy * 100)}%`,
      transform: `scale(${zoom.toFixed(3)})`,
    };
  };

  const liveCameraStyle = useMemo(() => {
    if (viewMode !== "live") return undefined;
    let scale = 1.0;
    let tx = 0;
    let ty = 0;
    let blurPx = 0;

    if (!freeInspectMode) {
      if (cameraMotion === "dynamic") {
        if (relTime < 0.42) {
          scale += 0.14 * Math.pow(1 - relTime / 0.42, 3);
        }
        let beatIdx = 0;
        for (let i = 0; i < beatCuts.length; i++) {
          if (relTime >= beatCuts[i]) beatIdx = i;
        }
        const bStart = beatCuts[beatIdx] ?? 0;
        const bEnd = beatCuts[beatIdx + 1] ?? clipDuration;
        const bProg = Math.max(0, Math.min(1, (relTime - bStart) / Math.max(0.5, bEnd - bStart)));
        const isClose = beatIdx % 2 === 1;
        scale += (isClose ? 0.13 : 0.01) + 0.05 * bProg;
        tx += (beatIdx % 4 < 2 ? 1 : -1) * 1.4 * (bProg - 0.5);
      } else if (cameraMotion === "cinematic") {
        const prog = Math.max(0, Math.min(1, relTime / Math.max(1, clipDuration)));
        scale += 0.02 + 0.12 * prog;
        tx += 2.0 * (prog - 0.5);
      }

      // Seam acceleration into/out of ready B-roll cues
      for (const cue of clip.broll_cues) {
        if (cue.status !== "ready" || (!cue.image_filename && !cue.video_filename)) continue;
        if (relTime >= cue.start_offset - 0.24 && relTime <= cue.start_offset) {
          const p = (relTime - (cue.start_offset - 0.24)) / 0.24;
          if (transitionStyle === "zoom-through") {
            scale += 0.22 * Math.pow(p, 3);
            if (p > 0.5) blurPx = Math.max(blurPx, (p - 0.5) * 14);
          } else if (transitionStyle === "whip-pan") {
            scale = Math.max(scale, 1.18);
            tx -= 12 * Math.pow(p, 4);
            if (p > 0.45) blurPx = Math.max(blurPx, (p - 0.45) * 12);
          } else if (transitionStyle === "slide-up") {
            scale = Math.max(scale, 1.16);
            ty -= 10 * Math.pow(p, 4);
          }
        } else if (relTime >= cue.end_offset && relTime <= cue.end_offset + 0.3) {
          const p = (relTime - cue.end_offset) / 0.3;
          if (transitionStyle === "zoom-through") {
            scale += 0.09 * (1 - Math.pow(1 - p, 3));
            if (p < 0.35) blurPx = Math.max(blurPx, (0.35 - p) * 18);
          } else if (transitionStyle === "whip-pan") {
            scale = Math.max(scale, 1.18);
            tx += 12 * Math.pow(1 - p, 4);
            if (p < 0.4) blurPx = Math.max(blurPx, (0.4 - p) * 14);
          } else if (transitionStyle === "slide-up") {
            scale = Math.max(scale, 1.16);
            ty += 10 * Math.pow(1 - p, 4);
          }
        }
      }
    }

    const hasTrack = Boolean(smoothPt || activeShot);
    if (hasTrack && activeMode === "single" && smoothPt?.zoom && smoothPt.zoom > 1.01) {
      scale *= Math.min(1.6, smoothPt.zoom);
    }

    const posX =
      hasTrack && activeMode === "single"
        ? centerTargetToObjectPositionPct(trackTargetX, srcAspect, boxAspect)
        : cropPosPercent;
    const posY =
      hasTrack && activeMode === "single"
        ? centerTargetYToObjectPositionPct(trackTargetY, srcAspect, boxAspect)
        : 50;

    return {
      objectPosition: !isWideShot && clip.style.framing_mode === "crop" ? `${posX}% ${posY}%` : undefined,
      transform: `scale(${scale.toFixed(4)}) translate3d(${tx.toFixed(2)}%, ${ty.toFixed(2)}%, 0)`,
      filter: blurPx > 0.2 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
    };
  }, [
    viewMode,
    freeInspectMode,
    cameraMotion,
    transitionStyle,
    relTime,
    beatCuts,
    clipDuration,
    clip.broll_cues,
    clip.style.framing_mode,
    cropPosPercent,
    smoothPt,
    activeShot,
    activeMode,
    trackTargetX,
    trackTargetY,
    isWideShot,
    srcAspect,
    boxAspect,
  ]);

  const wm = clip.style.watermark;
  const showWm =
    viewMode === "live" &&
    Boolean(wm?.enabled) &&
    ((wm?.mode !== "text" && Boolean(wm?.logo_filename)) || (wm?.mode !== "logo" && Boolean(wm?.text.trim())));

  const handleWmPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!onWatermarkPositionChange || !viewportRef.current || !wmBoxRef.current) return;
    e.stopPropagation();
    e.currentTarget.setPointerCapture(e.pointerId);
    const boxRect = wmBoxRef.current.getBoundingClientRect();
    dragOffsetRef.current = {
      dx: e.clientX - boxRect.left,
      dy: e.clientY - boxRect.top,
    };
    setDraggingWm(true);
  };

  const handleWmPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingWm || !onWatermarkPositionChange || !viewportRef.current || !wmBoxRef.current) return;
    const vp = viewportRef.current.getBoundingClientRect();
    const box = wmBoxRef.current.getBoundingClientRect();
    const pad = Math.max(4, vp.width * 0.02);
    const availW = Math.max(1, vp.width - box.width - pad * 2);
    const availH = Math.max(1, vp.height - box.height - pad * 2);
    const leftPx = e.clientX - vp.left - dragOffsetRef.current.dx;
    const topPx = e.clientY - vp.top - dragOffsetRef.current.dy;
    const nextX = Math.max(0, Math.min(1, (leftPx - pad) / availW));
    const nextY = Math.max(0, Math.min(1, (topPx - pad) / availH));
    onWatermarkPositionChange(Number(nextX.toFixed(3)), Number(nextY.toFixed(3)));
  };

  const handleWmPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!draggingWm) return;
    e.currentTarget.releasePointerCapture(e.pointerId);
    setDraggingWm(false);
  };

  const isVertical916 = clip.style.aspect_ratio === "9:16";
  const showSafeZoneGuide = isVertical916 && safeZone !== "off";
  const hookStyle: HookStyle = clip.style.hook_style || "broadcast-card";
  const hookAccent = clip.style.subtitle_accent_color || "#F5B73B";
  const selectedShot =
    selectedShotIdx !== null && (clip.camera_shots || [])[selectedShotIdx]
      ? (clip.camera_shots || [])[selectedShotIdx]
      : null;

  const paneAspectForMode = isGrid4Shot ? 540 / 960 : isSplit3Shot ? 1080 / 640 : 1080 / 958;
  const multiLayoutClass = isGrid4Shot
    ? "is-grid-4"
    : isSplit3Shot
      ? "is-split-3"
      : isSplit2Shot
        ? "is-split"
        : "";

  const renderHookOverlay = () => {
    if (!showHookNow) return null;
    const textClean = clip.hook_text.trim();
    const subClean = clip.hook_subtext.trim();

    if (hookStyle === "kinetic-bold") {
      const words = textClean.split(/\s+/).filter(Boolean);
      const splitAt = words.length > 3 ? Math.max(1, words.length - 2) : Math.max(1, words.length - 1);
      const leadLine = words.length > 1 ? words.slice(0, splitAt).join(" ") : "";
      const punchLine = words.length > 1 ? words.slice(splitAt).join(" ") : textClean;
      return (
        <div
          className={`preview-hook-card style-kinetic-bold pos-${clip.style.hook_position}`}
          style={customFontFamily ? { fontFamily: customFontFamily } : undefined}
        >
          {subClean && (
            <div className="preview-hook-kicker" style={{ borderColor: hookAccent, color: hookAccent }}>
              {subClean}
            </div>
          )}
          {leadLine && <div className="preview-hook-kinetic-lead">{leadLine}</div>}
          <div className="preview-hook-kinetic-pill" style={{ backgroundColor: hookAccent }}>
            {punchLine}
          </div>
        </div>
      );
    }

    if (hookStyle === "quote-callout") {
      return (
        <div
          className={`preview-hook-card style-quote-callout pos-${clip.style.hook_position}`}
          style={{
            borderTopColor: hookAccent,
            ...(customFontFamily ? { fontFamily: customFontFamily } : {}),
          }}
        >
          <span className="preview-hook-quote-glyph" style={{ color: hookAccent }} aria-hidden="true">
            &ldquo;
          </span>
          <div className="preview-hook-quote-body">
            <div className="preview-hook-title">{textClean}</div>
            {subClean && (
              <div className="preview-hook-quote-attr" style={{ color: hookAccent }}>
                {subClean}
              </div>
            )}
          </div>
        </div>
      );
    }

    if (hookStyle === "stat-impact") {
      const tokens = textClean.toUpperCase().split(/\s+/).filter(Boolean);
      return (
        <div
          className={`preview-hook-card style-stat-impact pos-${clip.style.hook_position}`}
          style={{
            borderTopColor: hookAccent,
            borderBottomColor: hookAccent,
            ...(customFontFamily ? { fontFamily: customFontFamily } : {}),
          }}
        >
          <div className="preview-hook-stat-kicker" style={{ backgroundColor: hookAccent }}>
            {(subClean || "KEY INSIGHT").toUpperCase()}
          </div>
          <div className="preview-hook-stat-headline">
            {tokens.map((tok, i) => {
              const isStat = /[\d%$xX+]/.test(tok) && /\d/.test(tok);
              return (
                <span key={`${tok}-${i}`} style={isStat ? { color: hookAccent } : undefined}>
                  {tok}{" "}
                </span>
              );
            })}
          </div>
        </div>
      );
    }

    return (
      <div
        className={`preview-hook-card style-broadcast-card pos-${clip.style.hook_position}`}
        style={customFontFamily ? { fontFamily: customFontFamily } : undefined}
      >
        <span className="preview-hook-bar" aria-hidden="true" />
        {subClean && <div className="preview-hook-sub">{subClean}</div>}
        <div className="preview-hook-title">{textClean}</div>
      </div>
    );
  };

  const hasIntroBumper = Boolean(clip.style.intro_bumper_filename);
  const hasOutroBumper = Boolean(clip.style.outro_bumper_filename);
  const bumperBadgeLabel =
    hasIntroBumper && hasOutroBumper
      ? "Intro + Outro Bumper"
      : hasIntroBumper
        ? "Intro Bumper"
        : hasOutroBumper
          ? "Outro Bumper"
          : null;

  return (
    <div className="monitor-column">
      <section className="monitor-shell" aria-label="Monitor pratinjau klip">
        <div className="monitor-header-stack">
          <div className="panel-header-row" style={{ flexWrap: "wrap" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", minWidth: 0 }}>
              <h2 className="panel-heading">{clip.title}</h2>
              <span className="field-hint mono">{clip.style.aspect_ratio}</span>
              {activeShot && <span className="director-shot-tag">{activeShot.label}</span>}
            </div>

            <div className="segmented-control" role="tablist" aria-label="Mode tampilan monitor">
              <button
                type="button"
                role="tab"
                aria-selected={viewMode === "live"}
                className={`segmented-btn ${viewMode === "live" ? "active" : ""}`}
                onClick={() => {
                  setViewMode("live");
                  setPlaying(false);
                }}
              >
                Preview Live
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={viewMode === "rendered"}
                className={`segmented-btn ${viewMode === "rendered" ? "active" : ""}`}
                disabled={!renderedVideoUrl || clip.render_status !== "ready"}
                onClick={() => {
                  setViewMode("rendered");
                  setFreeInspectMode(false);
                  setPlaying(false);
                }}
              >
                Hasil Render MP4
              </button>
            </div>
          </div>

          <div className="monitor-subbar">
            <div className="safe-zone-bar">
              <span className="field-hint">Safe Zone:</span>
              <div className="safe-zone-group" role="group" aria-label="Overlay panduan safe zone">
                {SAFE_ZONE_OPTIONS.map((opt) => {
                  const disabled = opt.key !== "off" && !isVertical916;
                  const active = (isVertical916 ? safeZone : "off") === opt.key;
                  return (
                    <button
                      key={opt.key}
                      type="button"
                      className={`safe-zone-btn ${active ? "active" : ""}`}
                      aria-pressed={active}
                      disabled={disabled}
                      title={disabled ? "Safe zone khusus rasio 9:16" : `Panduan safe zone ${opt.label}`}
                      onClick={() => setSafeZone(opt.key)}
                    >
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {freeInspectMode && (
              <div className="inspect-mode-pill">
                <span className="mono">Video Penuh: {formatTimecode(absTime)}</span>
                <button type="button" className="btn btn-ghost btn-xs" onClick={returnToClipRange}>
                  Kembali ke Klip
                </button>
              </div>
            )}
          </div>
        </div>

        <div className="monitor-stage-wrap">
          <div ref={viewportRef} className={`monitor-viewport ${ratioClass}`}>
            {viewMode === "live" && (clip.style.framing_mode === "blur-fit" || isWideShot) && !isAnyMultiPaneShot && (
              <div className="monitor-blur-backdrop" aria-hidden="true" />
            )}

            {/* Persistent primary video never unmounts across single / split-2 / split-3 / grid-4 / wide-2 -> zero audio interruption */}
            <div className={`monitor-split-stack ${multiLayoutClass}`} onClick={togglePlay}>
              <div className="monitor-split-pane">
                <video
                  key={viewMode === "rendered" ? renderedVideoUrl : sourceVideoUrl}
                  ref={videoRef}
                  src={viewMode === "rendered" ? renderedVideoUrl : sourceVideoUrl}
                  className={`monitor-video ${
                    viewMode === "rendered"
                      ? "fit-crop"
                      : isAnyMultiPaneShot
                        ? "fit-crop"
                        : clip.style.framing_mode === "blur-fit" || isWideShot
                          ? "fit-blur"
                          : "fit-crop"
                  }`}
                  style={
                    isAnyMultiPaneShot
                      ? splitPaneStyle(multiSpeakers[0]?.x ?? trackS1X, multiSpeakers[0]?.y ?? trackS1Y, paneAspectForMode)
                      : liveCameraStyle
                  }
                  playsInline
                  preload="metadata"
                  onLoadedMetadata={() => {
                    if (videoRef.current) {
                      videoRef.current.playbackRate = playbackRate;
                      if (viewMode === "live") {
                        if (pendingSeekTimeRef.current !== null) {
                          videoRef.current.currentTime = pendingSeekTimeRef.current;
                          pendingSeekTimeRef.current = null;
                        } else if (!freeInspectMode) {
                          videoRef.current.currentTime = clip.start_time;
                        }
                      }
                    }
                  }}
                  onTimeUpdate={handleTimeUpdate}
                  onEnded={() => setPlaying(false)}
                />
              </div>

              {isSplit2Shot && <div className="monitor-split-divider" aria-hidden="true" />}

              <div className={isAnyMultiPaneShot ? "monitor-split-pane" : "monitor-split-secondary-hidden"}>
                <video
                  key={`split-secondary-${sourceVideoUrl}`}
                  ref={splitSecondVideoRef}
                  src={sourceVideoUrl}
                  muted
                  className="monitor-video fit-crop"
                  style={
                    isAnyMultiPaneShot
                      ? splitPaneStyle(multiSpeakers[1]?.x ?? trackS2X, multiSpeakers[1]?.y ?? trackS2Y, paneAspectForMode)
                      : undefined
                  }
                  playsInline
                  preload="metadata"
                />
              </div>

              <div className={isSplit3Shot || isGrid4Shot ? "monitor-split-pane" : "monitor-split-secondary-hidden"}>
                <video
                  key={`split-third-${sourceVideoUrl}`}
                  ref={splitThirdVideoRef}
                  src={sourceVideoUrl}
                  muted
                  className="monitor-video fit-crop"
                  style={
                    isSplit3Shot || isGrid4Shot
                      ? splitPaneStyle(multiSpeakers[2]?.x ?? 0.5, multiSpeakers[2]?.y ?? 0.42, paneAspectForMode)
                      : undefined
                  }
                  playsInline
                  preload="metadata"
                />
              </div>

              <div className={isGrid4Shot ? "monitor-split-pane" : "monitor-split-secondary-hidden"}>
                <video
                  key={`split-fourth-${sourceVideoUrl}`}
                  ref={splitFourthVideoRef}
                  src={sourceVideoUrl}
                  muted
                  className="monitor-video fit-crop"
                  style={
                    isGrid4Shot
                      ? splitPaneStyle(multiSpeakers[3]?.x ?? 0.82, multiSpeakers[3]?.y ?? 0.38, paneAspectForMode)
                      : undefined
                  }
                  playsInline
                  preload="metadata"
                />
              </div>
            </div>

            {/* Live AI / Stock Video B-roll overlay */}
            {viewMode === "live" && activeBroll && (activeBroll.video_filename || activeBroll.image_filename) && (
              <div
                key={`${activeBroll.id}-${transitionStyle}`}
                className={`preview-broll-layer trans-${transitionStyle} ${activeBroll.layout === "pip-top" ? "pip-top" : ""}`}
              >
                {activeBroll.video_filename ? (
                  <video
                    src={mediaUrl(project.id, activeBroll.video_filename)}
                    muted
                    autoPlay
                    loop
                    playsInline
                    className="preview-broll-video"
                  />
                ) : (
                  <img
                    src={mediaUrl(project.id, activeBroll.image_filename)}
                    alt={activeBroll.prompt}
                    className={`preview-broll-img motion-${activeBroll.motion}`}
                  />
                )}
              </div>
            )}

            {/* Live Hook Card Overlay (4 visual styles) */}
            {renderHookOverlay()}

            {/* Draggable Live Watermark Overlay */}
            {showWm && wm && (
              <div
                ref={wmBoxRef}
                className={`preview-watermark-box ${wm.layout === "stacked" ? "layout-stacked" : ""} ${draggingWm ? "dragging" : ""}`}
                style={{
                  left: `calc(2% + ${Math.max(0, Math.min(1, wm.pos_x)) * 96}%)`,
                  top: `calc(2% + ${Math.max(0, Math.min(1, wm.pos_y)) * 96}%)`,
                  transform: `translate(${-Math.max(0, Math.min(1, wm.pos_x)) * 100}%, ${-Math.max(0, Math.min(1, wm.pos_y)) * 100}%)`,
                  opacity: wm.opacity,
                }}
                title="Seret bebas untuk mengatur posisi watermark"
                onPointerDown={handleWmPointerDown}
                onPointerMove={handleWmPointerMove}
                onPointerUp={handleWmPointerUp}
                onClick={(e) => e.stopPropagation()}
              >
                {wm.mode !== "text" && wm.logo_filename && (
                  <img
                    src={watermarkUrl(wm.logo_filename)}
                    alt="Logo watermark"
                    className="preview-watermark-logo"
                    style={{
                      width: `${Math.round(Math.max(20, Math.min(160, wmPreviewRefWidth * wm.scale)))}px`,
                      maxHeight: `${Math.round(Math.max(20, Math.min(120, wmPreviewRefWidth * wm.scale * (wm.mode === "both" && wm.layout === "horizontal" ? 0.72 : 1))))}px`,
                    }}
                  />
                )}
                {wm.mode !== "logo" && wm.text.trim() && (
                  <span
                    className="preview-watermark-text"
                    style={{
                      color: wm.text_color,
                      fontSize: `${Math.max(9, Math.round(wmPreviewRefWidth * wm.scale * 0.22))}px`,
                      ...(customFontFamily ? { fontFamily: customFontFamily } : {}),
                    }}
                  >
                    {wm.text}
                  </span>
                )}
              </div>
            )}

            {/* Cold-Open, Stitched, Bumper & AI Dubbing Status Badges */}
            {(clip.style.cold_open_enabled ||
              (clip.stitch_segments?.length ?? 0) >= 2 ||
              (clip.style.dub_enabled && Boolean(clip.dub_audio_filename)) ||
              Boolean(bumperBadgeLabel)) && (
              <div className="monitor-status-badges" aria-label="Status mode klip">
                {clip.style.cold_open_enabled && (
                  <span className="monitor-status-pill is-cold-open mono">
                    Cold-Open {Number(clip.style.cold_open_start ?? 0).toFixed(1)}s
                  </span>
                )}
                {(clip.stitch_segments?.length ?? 0) >= 2 && (
                  <span className="monitor-status-pill is-stitched mono">
                    Gabungan {clip.stitch_segments!.length} Segmen
                  </span>
                )}
                {clip.style.dub_enabled && clip.dub_audio_filename && (
                  <span className="monitor-status-pill is-dubbing mono">
                    Dubbing AI ({(clip.style.dub_language && clip.style.dub_language !== "off" ? clip.style.dub_language : "en").toUpperCase()})
                  </span>
                )}
                {bumperBadgeLabel && (
                  <span className="monitor-status-pill is-bumper mono">
                    {bumperBadgeLabel}
                  </span>
                )}
              </div>
            )}

            {/* Live Kinetic Subtitles Overlay (with Animated Emoji, Speaker-Colored & Bilingual Captions) */}
            {viewMode === "live" && (activeCaption || activeTranslatedLine) && (
              <div
                className={`preview-caption-wrap ${isSplit2Shot || isGrid4Shot ? "pos-split-center" : ""}`}
                style={{
                  ...(!(isSplit2Shot || isGrid4Shot) && clip.style.caption_y_override != null
                    ? {
                        top: `${Math.round(Math.max(0.1, Math.min(0.9, clip.style.caption_y_override)) * 100)}%`,
                        bottom: "auto",
                        transform: "translateY(-50%)",
                      }
                    : {}),
                  ...(customFontFamily ? { fontFamily: customFontFamily } : {}),
                }}
              >
                {activeCaptionEmoji && (
                  <span
                    key={`${activeCaption?.phraseStart ?? activeTranslatedLine?.start ?? 0}-${activeCaptionEmoji}`}
                    className="caption-emoji-pop"
                    aria-hidden="true"
                  >
                    {activeCaptionEmoji}
                  </span>
                )}
                {hasTranslation && activeTranslatedLine && !isBilingualSubtitle ? (
                  <div className={`preview-caption-line preset-${clip.style.subtitle_preset}`}>
                    <span className="cap-word">{activeTranslatedLine.translated}</span>
                  </div>
                ) : (
                  <>
                    {activeCaption ? (
                      <div className={`preview-caption-line preset-${clip.style.subtitle_preset}`}>
                        {activeCaption.words.map((w, idx) => {
                          const isActive = idx === activeCaption.activeIdx;
                          const spKey = w.speaker?.trim().toUpperCase() || "";
                          const wordAccent =
                            speakerColoredCaptions && spKey && speakerColorMap.has(spKey)
                              ? speakerColorMap.get(spKey)!
                              : clip.style.subtitle_accent_color;
                          const activeStyle =
                            isActive && clip.style.subtitle_preset === "hormozi"
                              ? { backgroundColor: wordAccent }
                              : isActive
                                ? { color: wordAccent }
                                : undefined;
                          return (
                            <span
                              key={`${w.word}-${idx}`}
                              className={`cap-word ${isActive ? "active" : ""}`}
                              style={activeStyle}
                            >
                              {w.word}
                            </span>
                          );
                        })}
                      </div>
                    ) : activeTranslatedLine ? (
                      <div className={`preview-caption-line preset-${clip.style.subtitle_preset}`}>
                        <span className="cap-word">{activeTranslatedLine.original}</span>
                      </div>
                    ) : null}
                    {hasTranslation && activeTranslatedLine && isBilingualSubtitle && (
                      <div className="bilingual-sub-line">{activeTranslatedLine.translated}</div>
                    )}
                  </>
                )}
              </div>
            )}

            {/* Live Retention Progress Bar (60fps momentum curve) */}
            {viewMode === "live" && !freeInspectMode && clip.style.progress_bar_enabled && (
              <div
                className={`retention-progress-track pos-${clip.style.progress_bar_position === "top" ? "top" : "bottom"}`}
                aria-hidden="true"
              >
                <div
                  className="retention-progress-fill"
                  style={{
                    width: `${retentionProgressPct.toFixed(2)}%`,
                    backgroundColor: clip.style.progress_bar_color || "#E86A33",
                  }}
                />
              </div>
            )}

            {/* Broadcast Safe-Zone Guides (9:16 TikTok / IG Reels / YT Shorts) */}
            {showSafeZoneGuide && (
              <div className={`safe-zone-overlay platform-${safeZone}`} aria-hidden="true">
                <div className="safe-zone-top">
                  <span>{safeZone === "tiktok" ? "TikTok Top UI" : safeZone === "reels" ? "Reels Header" : "Shorts Top UI"}</span>
                </div>
                <div className="safe-zone-right">
                  <span>Aksi</span>
                </div>
                <div className="safe-zone-bottom">
                  <span>Caption & Deskripsi Platform</span>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Interactive Timeline & Transport */}
        <div className="transport-bar">
          <div
            className="timeline-track-wrap"
            onClick={handleTimelineClick}
            role="slider"
            tabIndex={0}
            aria-label="Timeline klip"
            aria-valuemin={0}
            aria-valuemax={Math.round(clipDuration)}
            aria-valuenow={Math.round(relTime)}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight") nudgeTime(1);
              if (e.key === "ArrowLeft") nudgeTime(-1);
              if (e.key === " ") {
                e.preventDefault();
                togglePlay();
              }
            }}
          >
            {waveformPeaks.length > 0 && (
              <svg
                className="timeline-waveform"
                viewBox={`0 0 ${waveformPeaks.length} 36`}
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                {waveformPeaks.map((peak, i) => {
                  const clamped = Math.max(0.06, Math.min(1, peak));
                  const barH = Math.max(2, clamped * 26);
                  const y = (36 - barH) / 2;
                  return (
                    <rect
                      key={i}
                      x={i + 0.18}
                      y={y}
                      width={0.64}
                      height={barH}
                      rx={0.25}
                      fill="rgba(181, 188, 198, 0.34)"
                    />
                  );
                })}
              </svg>
            )}
            {(clip.camera_shots || []).map((sh, idx) => {
              const leftPct = Math.max(0, Math.min(100, (sh.start_offset / clipDuration) * 100));
              const widthPct = Math.max(
                2,
                Math.min(100 - leftPct, ((sh.end_offset - sh.start_offset) / clipDuration) * 100),
              );
              const modeCls =
                sh.mode === "split-2"
                  ? "split"
                  : sh.mode === "split-3"
                    ? "split3"
                    : sh.mode === "grid-4"
                      ? "grid4"
                      : sh.mode === "wide-2"
                        ? "wide"
                        : "";
              const isSelected = selectedShotIdx === idx;
              return (
                <button
                  key={`sh-${idx}`}
                  type="button"
                  className={`timeline-shot-marker ${modeCls} ${isSelected ? "selected" : ""}`}
                  style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  aria-label={`Ubah mode shot kamera ${idx + 1}: ${sh.label}`}
                  title={`Klik untuk override shot (${sh.start_offset}d - ${sh.end_offset}d): ${sh.label}`}
                  onClick={(e) => handleSelectShotMarker(idx, sh, e)}
                />
              );
            })}
            {clip.style.show_hook && (
              <div
                className="timeline-hook-zone"
                style={{ width: `${Math.min(100, (clip.style.hook_duration / clipDuration) * 100)}%` }}
                title={`Zona Hook: 0s - ${clip.style.hook_duration}s`}
              />
            )}
            {clip.broll_cues.map((cue) => {
              const leftPct = Math.max(0, Math.min(100, (cue.start_offset / clipDuration) * 100));
              const widthPct = Math.max(
                2,
                Math.min(100 - leftPct, ((cue.end_offset - cue.start_offset) / clipDuration) * 100),
              );
              return (
                <div
                  key={cue.id}
                  className={`timeline-broll-zone ${cue.status === "ready" ? "" : "pending"}`}
                  style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  title={`B-Roll (${cue.start_offset}s - ${cue.end_offset}s): ${cue.prompt}`}
                />
              );
            })}
            <div
              className="timeline-playhead"
              style={{ left: `${Math.min(100, (relTime / clipDuration) * 100)}%` }}
            />
          </div>

          {selectedShot && selectedShotIdx !== null && (
            <div className="shot-override-strip" role="region" aria-label="Override shot kamera">
              <div className="shot-override-meta">
                <strong style={{ fontSize: 12 }}>
                  Shot #{selectedShotIdx + 1}: {selectedShot.label}
                </strong>
                <span className="field-hint mono">
                  {formatTimecode(selectedShot.start_offset)} - {formatTimecode(selectedShot.end_offset)}
                </span>
              </div>
              <div className="shot-override-controls">
                <div className="shot-override-pills" role="group" aria-label="Pilih mode kamera untuk shot ini">
                  {SHOT_OVERRIDE_OPTIONS.map((opt) => (
                    <button
                      key={opt.key}
                      type="button"
                      className={`safe-zone-btn ${shotOverridePreset === opt.key ? "active" : ""}`}
                      aria-pressed={shotOverridePreset === opt.key}
                      onClick={() => setShotOverridePreset(opt.key)}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>
                <div style={{ display: "flex", gap: 6 }}>
                  <button
                    type="button"
                    className="btn btn-primary btn-xs"
                    disabled={savingShotOverride}
                    onClick={() => void handleApplyShotOverride()}
                  >
                    {savingShotOverride ? "Menerapkan..." : "Terapkan Shot"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-xs"
                    onClick={() => setSelectedShotIdx(null)}
                  >
                    Tutup
                  </button>
                </div>
              </div>
            </div>
          )}

          <div className="transport-controls">
            <div className="transport-left">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={togglePlay}
                title="Putar / Jeda (Space)"
              >
                {playing ? "Jeda" : "Putar"}
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => nudgeTime(-2)}
                title="Mundur 2 detik (J)"
              >
                -2d
              </button>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => nudgeTime(2)}
                title="Maju 2 detik (L)"
              >
                +2d
              </button>
              <button
                type="button"
                className="btn btn-sm mono"
                onClick={cyclePlaybackRate}
                title="Ubah kecepatan putar (1x / 1.5x / 2x)"
                aria-label={`Kecepatan putar ${playbackRate}x`}
              >
                {playbackRate}x
              </button>
              <label className="checkbox-row" style={{ fontSize: 12, fontWeight: 500, marginLeft: 4 }}>
                <input
                  type="checkbox"
                  checked={loopClip}
                  onChange={(e) => setLoopClip(e.target.checked)}
                />
                <span>Loop</span>
              </label>
            </div>

            <div className="timecode-display mono" title="Pintasan keyboard: Space Putar/Jeda, J -2d, K Jeda, L +2d">
              {freeInspectMode
                ? `${formatTimecode(absTime)} / ${formatTimecode(project.duration || clip.end_time)}`
                : `${formatTimecode(relTime)} / ${formatTimecode(clipDuration)}`}
            </div>
          </div>
        </div>
      </section>

      {timelineSlot}

      {/* Text-Based Video Cut & Auto Filler Removal */}
      <section className="viral-analysis-card word-cut-panel" aria-label="Edit video lewat teks dan hapus filler">
        <div className="panel-header-row" style={{ flexWrap: "wrap" }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <h3 className="panel-heading">Edit Video Lewat Teks</h3>
            {trimmedSeconds > 0 ? (
              <span className="word-cut-badge mono">
                Terpangkas {trimmedSeconds.toFixed(1)}d ({wordCuts.length} cut)
              </span>
            ) : (
              <span className="field-hint">Klik kata untuk coret & potong dari video</span>
            )}
          </div>
          <div className="word-cut-toolbar">
            <button
              type="button"
              className="btn btn-primary btn-xs"
              onClick={() => void handleDetectAndRemoveFillers()}
              disabled={detectingFillers || updatingWordCuts}
            >
              {detectingFillers ? "Mendeteksi..." : "Hapus Filler Otomatis"}
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-xs"
              onClick={() => void handleResetWordCuts()}
              disabled={wordCuts.length === 0 || updatingWordCuts || detectingFillers}
            >
              Reset Potongan
            </button>
          </div>
        </div>

        {clipWords.length === 0 ? (
          <span className="field-hint">
            Belum ada timestamp per kata pada rentang klip ini.
          </span>
        ) : (
          <div className="word-cut-cloud" role="group" aria-label="Daftar kata interaktif klip">
            {clipWords.map((w, idx) => {
              const cutIdx = findMatchingCutIndex(w.start, w.end, wordCuts);
              const isCut = cutIdx >= 0;
              const cutReason = isCut ? wordCuts[cutIdx].reason : null;
              const isFiller = cutReason === "filler" || COMMON_FILLER_TOKENS.has(normalizeWordToken(w.word));
              const isCurrent = relTime >= w.start && relTime <= w.end;
              return (
                <button
                  key={`${w.start}-${idx}-${w.word}`}
                  type="button"
                  className={`word-token${isCut ? " is-cut" : ""}${isFiller ? " is-filler" : ""}${isCurrent ? " is-current" : ""}`}
                  aria-pressed={isCut}
                  disabled={updatingWordCuts}
                  onClick={() => void handleToggleWordCut(w)}
                  title={
                    isCut
                      ? `Dipotong (${cutReason === "filler" ? "Filler" : "Manual"}: ${formatTimecode(w.start)}). Klik untuk pulihkan.`
                      : `Klik untuk potong kata ini (${formatTimecode(w.start)} - ${formatTimecode(w.end)})`
                  }
                >
                  {w.word}
                </button>
              );
            })}
          </div>
        )}
      </section>

      {/* Real AI Viral Telemetry */}
      <section className="viral-analysis-card" aria-label="Evaluasi potensi viral AI">
        <div className="panel-header-row">
          <h3 className="panel-heading">Alasan Potensi Viral</h3>
          <span className={`score-readout ${clip.viral_score >= 85 ? "high" : ""}`}>
            Skor {clip.viral_score}/100
          </span>
        </div>
        <p className="context-text">{clip.viral_reason || "Belum ada catatan evaluasi AI untuk klip ini."}</p>

        <div className="score-bars-grid">
          {[
            { label: "Hook Awal", val: clip.score_breakdown.hook_strength },
            { label: "Pacing", val: clip.score_breakdown.retention_pacing },
            { label: "Emosi", val: clip.score_breakdown.emotional_trigger },
            { label: "Mandiri", val: clip.score_breakdown.standalone_clarity },
          ].map((m) => (
            <div key={m.label} className="metric-item">
              <div className="metric-top">
                <span>{m.label}</span>
                <span className="mono">{m.val}</span>
              </div>
              <div className="metric-bar-bg">
                <div className="metric-bar-fill" style={{ width: `${m.val}%` }} />
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Ready-to-Post Caption, Hashtags & Clip Source Attribution */}
      <section className="viral-analysis-card" aria-label="Caption, hashtag, dan sumber klip">
        <div className="panel-header-row" style={{ flexWrap: "wrap" }}>
          <h3 className="panel-heading">Caption, Hashtag & Sumber Klip</h3>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void handleGenerateCaption()}
              disabled={genCaptionLoading}
            >
              {genCaptionLoading
                ? "Membuat..."
                : captionDraft.trim()
                  ? "Buat Ulang AI"
                  : "Buat Caption & Hashtag AI"}
            </button>
            <button type="button" className="btn btn-primary btn-sm" onClick={() => void handleCopyFullPost()}>
              Salin Semua
            </button>
          </div>
        </div>

        <div className="platform-copy-tabs" role="tablist" aria-label="Pilih variasi caption per platform">
          {COPY_PLATFORM_TABS.map((pt) => {
            const hasContent =
              pt.key === "general"
                ? captionDraft.trim().length > 0
                : Boolean((platformCopyDraft[pt.key] || "").trim());
            return (
              <button
                key={pt.key}
                type="button"
                role="tab"
                aria-selected={copyPlatform === pt.key}
                className={`platform-copy-tab ${copyPlatform === pt.key ? "active" : ""}`}
                onClick={() => setCopyPlatform(pt.key)}
              >
                <span>{pt.label}</span>
                {hasContent && <span className="platform-copy-dot" aria-hidden="true" />}
              </button>
            );
          })}
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="clip-social-caption">
            {copyPlatform === "general"
              ? "Caption Siap Posting (Umum)"
              : copyPlatform === "tiktok"
                ? "Caption Khusus TikTok (Santai & Pancing Komentar)"
                : copyPlatform === "reels"
                  ? "Caption Khusus Instagram Reels (Simpan & Bagikan)"
                  : "Deskripsi Khusus YouTube Shorts (Ringkas & Penasaran)"}
          </label>
          <textarea
            id="clip-social-caption"
            className="text-area"
            value={activePlatformCaptionText}
            onChange={(e) => handleActivePlatformCaptionChange(e.target.value)}
            placeholder={
              copyPlatform === "general"
                ? "Klik 'Buat Caption & Hashtag AI' atau tulis caption untuk posting..."
                : `Belum ada copy khusus ${COPY_PLATFORM_TABS.find((t) => t.key === copyPlatform)?.label}. Klik 'Buat Ulang AI' untuk menghasilkan otomatis atau tulis manual...`
            }
          />
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="clip-hashtags-in">
            Hashtag (pisahkan dengan spasi)
          </label>
          <input
            id="clip-hashtags-in"
            type="text"
            className="text-input mono"
            value={hashtagsDraft}
            onChange={(e) => setHashtagsDraft(e.target.value)}
            placeholder="#videopendek #reels #tiktok #tips"
          />
          {parseHashtagsInput(hashtagsDraft).length > 0 && (
            <div className="theme-tags" aria-label="Daftar hashtag klip">
              {parseHashtagsInput(hashtagsDraft).map((tag, i) => (
                <span key={`${tag}-${i}`} className="theme-tag mono" style={{ fontSize: 11.5 }}>
                  {tag}
                </span>
              ))}
            </div>
          )}
        </div>

        <div className="field-group">
          <label className="field-label" htmlFor="clip-source-credit">
            Sumber Klip
          </label>
          <input
            id="clip-source-credit"
            type="text"
            className="text-input"
            value={sourceDraft}
            onChange={(e) => setSourceDraft(e.target.value)}
            placeholder="Judul video / channel / URL sumber"
          />
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
            <span className="field-hint mono">
              Segmen asal: {formatTimecode(clip.start_time)} - {formatTimecode(clip.end_time)}
              {project.source_type === "youtube" ? " (YouTube)" : " (File Lokal)"}
            </span>
            {project.source_url && (
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                onClick={() => {
                  const urlWithTime = `${project.source_url}${project.source_url!.includes("?") ? "&" : "?"}t=${Math.floor(clip.start_time)}s`;
                  if (window.klipdeskDesktop?.openExternal) {
                    void window.klipdeskDesktop.openExternal(urlWithTime);
                  } else {
                    window.open(urlWithTime, "_blank", "noopener,noreferrer");
                  }
                }}
              >
                Buka Sumber di Detik Ini
              </button>
            )}
          </div>
        </div>

        <div style={{ display: "flex", justifyContent: "flex-end" }}>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void handleSaveSocialCopy()}
            disabled={savingCopy}
          >
            {savingCopy ? "Menyimpan..." : "Simpan Caption & Sumber"}
          </button>
        </div>
      </section>
    </div>
  );
}

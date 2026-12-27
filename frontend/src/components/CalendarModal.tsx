import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  ClipItem,
  OAuthConnectionStatus,
  OAuthProvider,
  Project,
  PublishPlatform,
  ScheduledPost,
  TikTokCreatorInfo,
  TikTokPrivacyLevel,
} from "../types";

export interface CalendarModalProps {
  open: boolean;
  project?: Project | null;
  defaultClipId?: string | null;
  oauthRefreshNonce?: number;
  onClose: () => void;
  onToast?: (msg: string, isError?: boolean) => void;
}

export type CalendarListTab = "pending" | "published";
export type PendingStatusFilter = "all" | "scheduled" | "draft" | "failed";

export const ALL_PUBLISH_PLATFORMS: PublishPlatform[] = [
  "tiktok",
  "instagram_reels",
  "facebook_reels",
  "youtube_shorts",
];

const COMPACT_OAUTH_PLATFORMS: Array<{ provider: OAuthProvider; label: string }> = [
  { provider: "youtube", label: "YouTube" },
  { provider: "tiktok", label: "TikTok" },
  { provider: "instagram", label: "Instagram" },
  { provider: "facebook", label: "Facebook" },
];

const PLATFORM_LABELS: Record<PublishPlatform, string> = {
  tiktok: "TikTok",
  instagram_reels: "Instagram Reels",
  facebook_reels: "Facebook Reels",
  youtube_shorts: "YouTube Shorts",
};

const STATUS_LABELS: Record<ScheduledPost["status"], string> = {
  draft: "Draft",
  scheduled: "Terjadwal",
  published: "Terpublikasi",
  failed: "Gagal / Error",
};

const ALL_TIKTOK_PRIVACY_LEVELS: TikTokPrivacyLevel[] = [
  "SELF_ONLY",
  "INBOX_DRAFT",
  "PUBLIC_TO_EVERYONE",
  "MUTUAL_FOLLOW_FRIENDS",
  "FOLLOWER_OF_CREATOR",
];

const TIKTOK_PRIVACY_LABELS: Record<TikTokPrivacyLevel, string> = {
  SELF_ONLY: "Hanya Saya (Private / Direct Post Sandbox)",
  INBOX_DRAFT: "Kirim ke Inbox Draft TikTok (Akun Publik / Sandbox)",
  PUBLIC_TO_EVERYONE: "Publik (Semua Orang)",
  MUTUAL_FOLLOW_FRIENDS: "Teman (Saling Mengikuti)",
  FOLLOWER_OF_CREATOR: "Pengikut",
};

const TIKTOK_PRIVACY_SHORT_LABELS: Record<TikTokPrivacyLevel, string> = {
  SELF_ONLY: "Hanya Saya (Private)",
  INBOX_DRAFT: "Inbox Draft TikTok",
  PUBLIC_TO_EVERYONE: "Publik",
  MUTUAL_FOLLOW_FRIENDS: "Teman",
  FOLLOWER_OF_CREATOR: "Pengikut",
};

function isTikTokPrivacyLevel(val: string): val is TikTokPrivacyLevel {
  return val in TIKTOK_PRIVACY_LABELS;
}

function getTikTokStatusTone(status?: string | null): "is-success" | "is-failed" | "is-pending" {
  const upper = (status || "").toUpperCase();
  if (upper === "PUBLISH_COMPLETE" || upper === "SEND_TO_USER_INBOX") return "is-success";
  if (upper.includes("FAIL") || upper.includes("ERROR")) return "is-failed";
  return "is-pending";
}

function formatTikTokMaxDuration(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return "";
  if (sec < 60) return `${Math.round(sec)} dtk`;
  const mins = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return rem === 0 ? `${mins} menit` : `${mins}m ${rem}d`;
}

function defaultScheduleDateTimeLocal(): string {
  const dt = new Date(Date.now() + 2 * 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

function statusBadgeStyle(status: ScheduledPost["status"]): React.CSSProperties {
  switch (status) {
    case "published":
      return {
        background: "var(--status-ready-wash)",
        border: "1px solid rgba(59, 178, 115, 0.55)",
        color: "#9ef0c2",
      };
    case "scheduled":
      return {
        background: "var(--accent-wash)",
        border: "1px solid var(--accent-border)",
        color: "#ffd5c2",
      };
    case "failed":
      return {
        background: "var(--status-error-wash)",
        border: "1px solid rgba(232, 92, 92, 0.65)",
        color: "#ffb3b3",
      };
    default:
      return {
        background: "var(--bg-desk)",
        border: "1px solid var(--border-strong)",
        color: "var(--ink-secondary)",
      };
  }
}

export function pickCaptionForPlatform(clip: ClipItem, platform: PublishPlatform): string {
  if (platform === "facebook_reels") {
    return (
      clip.platform_copy?.facebook?.trim() ||
      clip.platform_copy?.instagram?.trim() ||
      clip.social_caption?.trim() ||
      clip.platform_copy?.reels?.trim() ||
      clip.hook_text?.trim() ||
      clip.title
    );
  }
  const mapKey =
    platform === "tiktok" ? "tiktok" : platform === "instagram_reels" ? "reels" : "shorts";
  const platCopy = clip.platform_copy?.[mapKey]?.trim();
  if (platCopy) return platCopy;
  return clip.social_caption?.trim() || clip.hook_text?.trim() || clip.title;
}

export function resolveCaptionForBatch(
  clip: ClipItem | undefined,
  platform: PublishPlatform,
  manualCaption: string,
  captionDirty: boolean,
): string {
  if (captionDirty || !clip) {
    return manualCaption.trim();
  }
  return pickCaptionForPlatform(clip, platform);
}

export function getPostSortKey(post: ScheduledPost): string {
  return post.updated_at || post.created_at || post.scheduled_at || "";
}

export function sortPostsNewestFirst(list: ScheduledPost[]): ScheduledPost[] {
  return [...list].sort((a, b) => getPostSortKey(b).localeCompare(getPostSortKey(a)));
}

export function splitPostsByTab(list: ScheduledPost[]): {
  pending: ScheduledPost[];
  published: ScheduledPost[];
} {
  const pending: ScheduledPost[] = [];
  const published: ScheduledPost[] = [];
  for (const post of list) {
    if (post.status === "published") {
      published.push(post);
    } else {
      pending.push(post);
    }
  }
  return {
    pending: sortPostsNewestFirst(pending),
    published: sortPostsNewestFirst(published),
  };
}

function parseHashtags(raw: string): string[] {
  return raw
    .split(/[\s,]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
    .map((tag) => (tag.startsWith("#") ? tag : `#${tag}`));
}

function formatScheduleReadable(value: string): string {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("id-ID", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function CalendarModal({
  open,
  project = null,
  defaultClipId = null,
  oauthRefreshNonce = 0,
  onClose,
  onToast,
}: CalendarModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  const clips = project?.clips ?? [];
  const [selectedClipId, setSelectedClipId] = useState<string>("");
  const [selectedPlatforms, setSelectedPlatforms] = useState<PublishPlatform[]>(() => [
    ...ALL_PUBLISH_PLATFORMS,
  ]);
  const [scheduledAt, setScheduledAt] = useState<string>(defaultScheduleDateTimeLocal);
  const [title, setTitle] = useState<string>("");
  const [caption, setCaption] = useState<string>("");
  const [captionDirty, setCaptionDirty] = useState<boolean>(false);
  const [hashtagsText, setHashtagsText] = useState<string>("");

  // TikTok Direct Post compliance settings (unchecked by default per TikTok guidelines)
  const [tiktokPrivacyLevel, setTiktokPrivacyLevel] = useState<TikTokPrivacyLevel>("SELF_ONLY");
  const [tiktokAllowComment, setTiktokAllowComment] = useState<boolean>(false);
  const [tiktokAllowDuet, setTiktokAllowDuet] = useState<boolean>(false);
  const [tiktokAllowStitch, setTiktokAllowStitch] = useState<boolean>(false);
  const [tiktokMusicConsent, setTiktokMusicConsent] = useState<boolean>(false);
  const [tiktokCreatorInfo, setTiktokCreatorInfo] = useState<TikTokCreatorInfo | null>(null);
  const [loadingCreatorInfo, setLoadingCreatorInfo] = useState<boolean>(false);

  const [posts, setPosts] = useState<ScheduledPost[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [formProgress, setFormProgress] = useState<string | null>(null);
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const [batchPublishing, setBatchPublishing] = useState<boolean>(false);
  const [batchProgress, setBatchProgress] = useState<string | null>(null);
  const [checkingStatusId, setCheckingStatusId] = useState<string | null>(null);
  const [consentPromptPostId, setConsentPromptPostId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<CalendarListTab>("pending");
  const [filterPlatform, setFilterPlatform] = useState<PublishPlatform | "all">("all");
  const [pendingStatusFilter, setPendingStatusFilter] = useState<PendingStatusFilter>("all");
  const [selectedPendingIds, setSelectedPendingIds] = useState<string[]>([]);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [oauthStatuses, setOauthStatuses] = useState<OAuthConnectionStatus[]>([]);
  const [connectingProvider, setConnectingProvider] = useState<OAuthProvider | null>(null);

  const includesTikTok = selectedPlatforms.includes("tiktok");
  const allPlatformsSelected = selectedPlatforms.length === ALL_PUBLISH_PLATFORMS.length;
  const isBusyGlobal = creating || batchPublishing;

  const applyClipDefaults = useCallback(
    (clipId: string, previewPlatform: PublishPlatform = "tiktok") => {
      const clip = clips.find((c) => c.id === clipId);
      if (!clip) return;
      setTitle(clip.title || clip.hook_text || "");
      setCaption(pickCaptionForPlatform(clip, previewPlatform));
      setCaptionDirty(false);
      setHashtagsText((clip.hashtags ?? []).join(" "));
    },
    [clips],
  );

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      setFeedback(null);
      setConsentPromptPostId(null);
      setFormProgress(null);
      setBatchProgress(null);
      setSelectedPendingIds([]);
      setSelectedPlatforms([...ALL_PUBLISH_PLATFORMS]);
      setScheduledAt(defaultScheduleDateTimeLocal());
      setTiktokPrivacyLevel("SELF_ONLY");
      setTiktokAllowComment(false);
      setTiktokAllowDuet(false);
      setTiktokAllowStitch(false);
      setTiktokMusicConsent(false);
      const initialId =
        (defaultClipId && clips.some((c) => c.id === defaultClipId) ? defaultClipId : clips[0]?.id) || "";
      setSelectedClipId(initialId);
      if (initialId) {
        applyClipDefaults(initialId, "tiktok");
      }
      dlg.showModal();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open, defaultClipId, clips, applyClipDefaults]);

  // Light-dismiss fallback where <dialog closedby="any"> is unsupported
  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg || "closedBy" in HTMLDialogElement.prototype) return;
    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const onDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) dlg.close();
    };
    dlg.addEventListener("pointerdown", onDown);
    dlg.addEventListener("pointerup", onUp);
    return () => {
      dlg.removeEventListener("pointerdown", onDown);
      dlg.removeEventListener("pointerup", onUp);
    };
  }, []);

  const loadPosts = useCallback(async () => {
    setLoading(true);
    try {
      const list = await api.listScheduledPosts();
      setPosts(list);
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Gagal memuat daftar jadwal publikasi.",
      });
    } finally {
      setLoading(false);
    }
  }, []);

  const loadTikTokCreatorInfo = useCallback(async () => {
    setLoadingCreatorInfo(true);
    try {
      const info = await api.getTikTokCreatorInfo();
      setTiktokCreatorInfo(info);
      if (info.comment_disabled) setTiktokAllowComment(false);
      if (info.duet_disabled) setTiktokAllowDuet(false);
      if (info.stitch_disabled) setTiktokAllowStitch(false);
    } catch {
      setTiktokCreatorInfo(null);
    } finally {
      setLoadingCreatorInfo(false);
    }
  }, []);

  const loadOauthStatuses = useCallback(async () => {
    try {
      const list = await api.getOAuthStatus();
      setOauthStatuses(list);
      const tiktokSt = list.find((s) => s.provider === "tiktok");
      if (tiktokSt?.connected) {
        void loadTikTokCreatorInfo();
      } else {
        setTiktokCreatorInfo(null);
      }
    } catch {
      // Non-blocking in calendar bar if status endpoint is unavailable
    }
  }, [loadTikTokCreatorInfo]);

  const tiktokOAuthStatus = useMemo(
    () => oauthStatuses.find((s) => s.provider === "tiktok"),
    [oauthStatuses],
  );

  const availableTikTokPrivacyOptions = useMemo<TikTokPrivacyLevel[]>(() => {
    const rawOpts = tiktokCreatorInfo?.privacy_level_options ?? [];
    const validFromApi = rawOpts.filter(isTikTokPrivacyLevel);
    if (validFromApi.length === 0) {
      return ALL_TIKTOK_PRIVACY_LEVELS;
    }
    const merged: TikTokPrivacyLevel[] = [];
    for (const opt of validFromApi) {
      if (!merged.includes(opt)) merged.push(opt);
    }
    if (!merged.includes("INBOX_DRAFT")) {
      merged.push("INBOX_DRAFT");
    }
    return merged;
  }, [tiktokCreatorInfo]);

  useEffect(() => {
    if (!availableTikTokPrivacyOptions.includes(tiktokPrivacyLevel)) {
      setTiktokPrivacyLevel(
        availableTikTokPrivacyOptions.includes("SELF_ONLY")
          ? "SELF_ONLY"
          : availableTikTokPrivacyOptions[0] || "SELF_ONLY",
      );
    }
  }, [availableTikTokPrivacyOptions, tiktokPrivacyLevel]);

  useEffect(() => {
    if (!open) return;
    void loadPosts();
    void loadOauthStatuses();
  }, [open, loadPosts, loadOauthStatuses]);

  useEffect(() => {
    if (!open || oauthRefreshNonce === 0) return;
    void loadOauthStatuses();
  }, [open, oauthRefreshNonce, loadOauthStatuses]);

  const handleQuickConnectOAuth = async (provider: OAuthProvider, copyOnly = false) => {
    const label = COMPACT_OAUTH_PLATFORMS.find((p) => p.provider === provider)?.label || provider;
    const status = oauthStatuses.find((s) => s.provider === provider);
    if (status && !status.has_client_config) {
      const msg = `Client ID & Secret ${label} belum diatur. Buka Pengaturan -> Direct Publish & Koneksi OAuth 1-Klik terlebih dahulu.`;
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
      return;
    }
    setConnectingProvider(provider);
    setFeedback(null);
    try {
      const res = await api.startOAuth(provider);
      if (copyOnly) {
        try {
          await navigator.clipboard?.writeText(res.auth_url);
        } catch {
          // Ignore clipboard error; user can still copy from Settings
        }
        const msg = `Link login ${label} disalin ke clipboard. Tempel di browser atau jendela Incognito.`;
        setFeedback({ kind: "ok", text: msg });
        onToast?.(msg);
      } else {
        if (window.klipdeskDesktop?.openExternal) {
          await window.klipdeskDesktop.openExternal(res.auth_url);
        } else {
          window.open(res.auth_url, "_blank", "noopener,noreferrer");
        }
        const msg = `Otorisasi ${label} dibuka di browser. Status akan otomatis diperbarui setelah izin disetujui.`;
        setFeedback({ kind: "ok", text: msg });
        onToast?.(msg);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : `Gagal memulai koneksi OAuth ${label}.`;
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setConnectingProvider(null);
    }
  };

  const handleClipChange = (nextClipId: string) => {
    setSelectedClipId(nextClipId);
    const previewPlatform = selectedPlatforms[0] || "tiktok";
    applyClipDefaults(nextClipId, previewPlatform);
  };

  const handleTogglePlatform = (target: PublishPlatform) => {
    setSelectedPlatforms((prev) => {
      const next = prev.includes(target)
        ? prev.filter((p) => p !== target)
        : ALL_PUBLISH_PLATFORMS.filter((p) => p === target || prev.includes(p));
      if (!captionDirty && selectedClipId && next.length > 0) {
        const clip = clips.find((c) => c.id === selectedClipId);
        if (clip) {
          setCaption(pickCaptionForPlatform(clip, next[0]));
        }
      }
      return next;
    });
  };

  const handleToggleAllPlatforms = () => {
    setSelectedPlatforms((prev) => {
      const next: PublishPlatform[] =
        prev.length === ALL_PUBLISH_PLATFORMS.length
          ? [ALL_PUBLISH_PLATFORMS[0]]
          : [...ALL_PUBLISH_PLATFORMS];
      if (!captionDirty && selectedClipId) {
        const clip = clips.find((c) => c.id === selectedClipId);
        if (clip) {
          setCaption(pickCaptionForPlatform(clip, next[0]));
        }
      }
      return next;
    });
  };

  const handleSubmitMultiPlatform = async (publishImmediately: boolean) => {
    if (!project || !selectedClipId) {
      setFeedback({ kind: "error", text: "Pilih proyek dan klip terlebih dahulu untuk dijadwalkan." });
      return;
    }
    if (selectedPlatforms.length === 0) {
      const msg = "Pilih minimal 1 platform tujuan terlebih dahulu sebelum menyimpan jadwal.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
      return;
    }
    if (!scheduledAt.trim()) {
      setFeedback({ kind: "error", text: "Tentukan tanggal dan jam publikasi." });
      return;
    }
    if (includesTikTok && !tiktokMusicConsent) {
      const msg =
        "Centang TikTok Music Usage Confirmation terlebih dahulu sebelum menyimpan atau mempublish jadwal TikTok.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
      return;
    }

    const selectedClip = clips.find((c) => c.id === selectedClipId);
    const isoDate = new Date(scheduledAt);
    const scheduledIso = Number.isNaN(isoDate.getTime()) ? scheduledAt : isoDate.toISOString();
    const parsedTags = parseHashtags(hashtagsText);
    const targetPlatforms = [...selectedPlatforms];
    const total = targetPlatforms.length;

    setCreating(true);
    setFeedback(null);
    setFormProgress(null);

    let savedCount = 0;
    let publishedCount = 0;
    let failedCount = 0;
    const failedNotes: string[] = [];
    const succeededLabels: string[] = [];

    try {
      for (let i = 0; i < total; i += 1) {
        const plat = targetPlatforms[i];
        const platLabel = PLATFORM_LABELS[plat];
        setFormProgress(
          publishImmediately
            ? `Mempublish ${i + 1}/${total}: ${platLabel}...`
            : `Menyimpan ${i + 1}/${total}: ${platLabel}...`,
        );

        const resolvedCaption = resolveCaptionForBatch(selectedClip, plat, caption, captionDirty);
        let created: ScheduledPost;
        try {
          created = await api.createScheduledPost({
            project_id: project.id,
            clip_id: selectedClipId,
            platform: plat,
            scheduled_at: scheduledIso,
            title: title.trim(),
            caption: resolvedCaption,
            hashtags: parsedTags,
            ...(plat === "tiktok"
              ? {
                  tiktok_privacy_level: tiktokPrivacyLevel,
                  tiktok_allow_comment: tiktokCreatorInfo?.comment_disabled
                    ? false
                    : tiktokAllowComment,
                  tiktok_allow_duet: tiktokCreatorInfo?.duet_disabled ? false : tiktokAllowDuet,
                  tiktok_allow_stitch: tiktokCreatorInfo?.stitch_disabled
                    ? false
                    : tiktokAllowStitch,
                  tiktok_music_consent: tiktokMusicConsent,
                }
              : {}),
          });
          savedCount += 1;
          setPosts((prev) => [created, ...prev.filter((p) => p.id !== created.id)]);
        } catch (err) {
          failedCount += 1;
          const reason = err instanceof Error ? err.message : "Gagal menyimpan jadwal";
          failedNotes.push(`${platLabel}: ${reason}`);
          continue;
        }

        if (!publishImmediately) {
          succeededLabels.push(platLabel);
          continue;
        }

        try {
          const published = await api.publishScheduledPostNow(created.id);
          setPosts((prev) => prev.map((p) => (p.id === published.id ? published : p)));
          if (published.status === "published") {
            publishedCount += 1;
            succeededLabels.push(platLabel);
          } else {
            failedCount += 1;
            failedNotes.push(
              `${platLabel}: ${published.error || "Publikasi gagal, cek koneksi OAuth/Webhook"}`,
            );
          }
        } catch (err) {
          failedCount += 1;
          const reason = err instanceof Error ? err.message : "Gagal mempublish";
          failedNotes.push(`${platLabel}: ${reason}`);
        }
      }

      if (!publishImmediately) {
        setActiveTab("pending");
        if (failedCount === 0) {
          const msg = `${savedCount} jadwal publikasi berhasil disimpan (${succeededLabels.join(", ")}).`;
          setFeedback({ kind: "ok", text: msg });
          onToast?.(msg);
        } else {
          const msg = `${savedCount} jadwal tersimpan, ${failedCount} gagal (${failedNotes.join("; ")}).`;
          setFeedback({ kind: "error", text: msg });
          onToast?.(msg, true);
        }
      } else {
        if (failedCount === 0) {
          setActiveTab("published");
          const msg = `${publishedCount} berhasil dipublikasikan (${succeededLabels.join(", ")}).`;
          setFeedback({ kind: "ok", text: msg });
          onToast?.(msg);
        } else {
          setActiveTab("pending");
          const msg = `${publishedCount} berhasil dipublikasikan, ${failedCount} gagal (cek detail di tab Belum Terpublikasi & Error).`;
          setFeedback({ kind: "error", text: msg });
          onToast?.(msg, true);
        }
      }
    } finally {
      setCreating(false);
      setFormProgress(null);
    }
  };

  const handleCreate = (e: React.FormEvent) => {
    e.preventDefault();
    void handleSubmitMultiPlatform(false);
  };

  const handlePublishNow = async (post: ScheduledPost, confirmedMusicConsent = false) => {
    if (post.platform === "tiktok" && !post.tiktok_music_consent && !confirmedMusicConsent) {
      setConsentPromptPostId(post.id);
      setFeedback({
        kind: "error",
        text: "Setujui TikTok Music Usage Confirmation pada kartu jadwal sebelum memposting ke TikTok.",
      });
      return;
    }

    setConsentPromptPostId(null);
    setPublishingId(post.id);
    setFeedback(null);
    try {
      if (post.platform === "tiktok" && !post.tiktok_music_consent && confirmedMusicConsent) {
        const consentedPost = await api.updateScheduledPost(post.id, {
          tiktok_music_consent: true,
        });
        setPosts((prev) => prev.map((p) => (p.id === consentedPost.id ? consentedPost : p)));
      }
      const updated = await api.publishScheduledPostNow(post.id);
      setPosts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      if (updated.status === "published") {
        setSelectedPendingIds((prev) => prev.filter((id) => id !== updated.id));
        const statusSuffix = updated.tiktok_publish_status
          ? ` (Status TikTok: ${updated.tiktok_publish_status})`
          : "";
        const msg = updated.publish_url
          ? `Berhasil dipublikasikan ke ${PLATFORM_LABELS[updated.platform]}: ${updated.publish_url}${statusSuffix}`
          : `Berhasil dipublikasikan ke ${PLATFORM_LABELS[updated.platform]}${statusSuffix}.`;
        setFeedback({ kind: "ok", text: msg });
        onToast?.(msg);
      } else {
        const msg =
          updated.error ||
          "Publikasi gagal. Pastikan akun OAuth atau Webhook Publish sudah terhubung di Pengaturan.";
        setFeedback({ kind: "error", text: msg });
        onToast?.(msg, true);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menjalankan publikasi langsung.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setPublishingId(null);
    }
  };

  const handleBatchPublish = async (targets: ScheduledPost[]) => {
    if (targets.length === 0 || isBusyGlobal) return;

    setBatchPublishing(true);
    setFeedback(null);
    setConsentPromptPostId(null);

    let successCount = 0;
    let failedCount = 0;
    let skippedConsentCount = 0;
    const total = targets.length;

    try {
      for (let i = 0; i < total; i += 1) {
        const post = targets[i];
        const platLabel = PLATFORM_LABELS[post.platform];
        setBatchProgress(`Mempublish ${i + 1}/${total}: ${platLabel} (${post.title || "Tanpa Judul"})...`);

        if (post.platform === "tiktok" && !post.tiktok_music_consent) {
          skippedConsentCount += 1;
          continue;
        }

        setPublishingId(post.id);
        try {
          const updated = await api.publishScheduledPostNow(post.id);
          setPosts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
          if (updated.status === "published") {
            successCount += 1;
            setSelectedPendingIds((prev) => prev.filter((id) => id !== updated.id));
          } else {
            failedCount += 1;
          }
        } catch {
          failedCount += 1;
        } finally {
          setPublishingId(null);
        }
      }

      const parts: string[] = [];
      parts.push(`${successCount} berhasil dipublikasikan`);
      if (failedCount > 0) {
        parts.push(`${failedCount} gagal (cek detail error di bawah)`);
      }
      if (skippedConsentCount > 0) {
        parts.push(
          `${skippedConsentCount} jadwal TikTok dilewati karena perlu TikTok Music Usage Confirmation`,
        );
      }
      const summary = `${parts.join(", ")}.`;
      const hasIssues = failedCount > 0 || skippedConsentCount > 0;
      setFeedback({ kind: hasIssues ? "error" : "ok", text: summary });
      onToast?.(summary, hasIssues);
      if (!hasIssues && successCount > 0) {
        setActiveTab("published");
      }
    } finally {
      setBatchPublishing(false);
      setBatchProgress(null);
      setPublishingId(null);
    }
  };

  const handleRefreshTikTokStatus = async (post: ScheduledPost) => {
    setCheckingStatusId(post.id);
    setFeedback(null);
    try {
      const res = await api.refreshTikTokPublishStatus(post.id);
      setPosts((prev) => prev.map((p) => (p.id === res.post.id ? res.post : p)));
      const stLabel = res.tiktok_status?.status || res.post.tiktok_publish_status || "UNKNOWN";
      const failReason = res.tiktok_status?.fail_reason;
      if (failReason) {
        const msg = `Status TikTok (${stLabel}): ${failReason}`;
        setFeedback({ kind: "error", text: msg });
        onToast?.(msg, true);
      } else {
        const msg = `Status TikTok diperbarui: ${stLabel}`;
        setFeedback({ kind: "ok", text: msg });
        onToast?.(msg);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal memeriksa status publikasi TikTok.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setCheckingStatusId(null);
    }
  };

  const handleStatusChange = async (postId: string, nextStatus: ScheduledPost["status"]) => {
    setUpdatingId(postId);
    try {
      const updated = await api.updateScheduledPost(postId, { status: nextStatus });
      setPosts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      if (updated.status === "published") {
        setSelectedPendingIds((prev) => prev.filter((id) => id !== updated.id));
      }
      onToast?.(`Status diubah menjadi ${STATUS_LABELS[nextStatus]}.`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal memperbarui status jadwal.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setUpdatingId(null);
    }
  };

  const handleDelete = async (postId: string) => {
    setDeletingId(postId);
    try {
      await api.deleteScheduledPost(postId);
      setPosts((prev) => prev.filter((p) => p.id !== postId));
      setSelectedPendingIds((prev) => prev.filter((id) => id !== postId));
      onToast?.("Jadwal dihapus dari kalender.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menghapus jadwal.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setDeletingId(null);
    }
  };

  const { pending: pendingAllPosts, published: publishedAllPosts } = useMemo(
    () => splitPostsByTab(posts),
    [posts],
  );

  const visiblePendingPosts = useMemo(() => {
    return pendingAllPosts
      .filter((p) => (filterPlatform === "all" ? true : p.platform === filterPlatform))
      .filter((p) => (pendingStatusFilter === "all" ? true : p.status === pendingStatusFilter));
  }, [pendingAllPosts, filterPlatform, pendingStatusFilter]);

  const visiblePublishedPosts = useMemo(() => {
    return publishedAllPosts.filter((p) =>
      filterPlatform === "all" ? true : p.platform === filterPlatform,
    );
  }, [publishedAllPosts, filterPlatform]);

  const visiblePosts = activeTab === "pending" ? visiblePendingPosts : visiblePublishedPosts;

  const selectedVisiblePendingPosts = useMemo(() => {
    const idSet = new Set(selectedPendingIds);
    return visiblePendingPosts.filter((p) => idSet.has(p.id));
  }, [visiblePendingPosts, selectedPendingIds]);

  const allVisiblePendingSelected =
    visiblePendingPosts.length > 0 &&
    selectedVisiblePendingPosts.length === visiblePendingPosts.length;

  const handleTogglePendingSelect = (postId: string) => {
    setSelectedPendingIds((prev) =>
      prev.includes(postId) ? prev.filter((id) => id !== postId) : [...prev, postId],
    );
  };

  const handleToggleSelectAllVisiblePending = () => {
    if (allVisiblePendingSelected) {
      const visibleSet = new Set(visiblePendingPosts.map((p) => p.id));
      setSelectedPendingIds((prev) => prev.filter((id) => !visibleSet.has(id)));
    } else {
      const nextSet = new Set(selectedPendingIds);
      for (const p of visiblePendingPosts) {
        nextSet.add(p.id);
      }
      setSelectedPendingIds(Array.from(nextSet));
    }
  };

  const platformCount = selectedPlatforms.length;
  const submitBlockedByTikTok = includesTikTok && !tiktokMusicConsent;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog calendar-modal"
      aria-labelledby="calendar-dialog-title"
      style={{ width: "min(900px, calc(100vw - 24px))" }}
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="dialog-head" style={{ flexWrap: "wrap" }}>
        <div>
          <h2 id="calendar-dialog-title">Kalender Konten & Direct Publish</h2>
          <span className="field-hint" style={{ display: "block", marginTop: 2 }}>
            Jadwalkan dan publish klip serentak ke TikTok, Instagram Reels, Facebook Reels, YouTube Shorts, atau ekspor
            CSV ke Buffer/Metricool.
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <a
            href={api.getCalendarCsvExportUrl("buffer")}
            download="klipdesk-calendar-buffer.csv"
            className="btn btn-sm"
          >
            Export CSV Buffer
          </a>
          <a
            href={api.getCalendarCsvExportUrl("metricool")}
            download="klipdesk-calendar-metricool.csv"
            className="btn btn-sm"
          >
            Export CSV Metricool
          </a>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => dialogRef.current?.close()}
            aria-label="Tutup Kalender Konten"
          >
            Tutup
          </button>
        </div>
      </div>

      <div className="dialog-body">
        <div className="oauth-bar-compact" role="region" aria-label="Status koneksi akun Direct Publish">
          {COMPACT_OAUTH_PLATFORMS.map((item) => {
            const st = oauthStatuses.find((s) => s.provider === item.provider);
            const connected = Boolean(st?.connected);
            const isBusy = connectingProvider === item.provider;
            return (
              <div key={item.provider} className="oauth-bar-item">
                <div className="oauth-bar-meta">
                  <strong>{item.label}</strong>
                  {connected && st?.account_name && (
                    <span className="field-hint mono" title={st.account_name}>
                      {st.account_name}
                    </span>
                  )}
                </div>
                {connected ? (
                  <span className="oauth-status-badge connected mono">Terhubung</span>
                ) : (
                  <div style={{ display: "flex", gap: 4 }}>
                    <button
                      type="button"
                      className="btn btn-primary btn-xs"
                      disabled={isBusy}
                      onClick={() => void handleQuickConnectOAuth(item.provider, false)}
                    >
                      {isBusy ? "Membuka..." : "Hubungkan 1-Klik"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-xs"
                      disabled={isBusy}
                      onClick={() => void handleQuickConnectOAuth(item.provider, true)}
                      title="Salin link login OAuth ke clipboard"
                    >
                      Salin Link
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {feedback && (
          <div className={feedback.kind === "error" ? "banner-notice banner-error" : "export-ready-box"} role="status">
            <span>{feedback.text}</span>
          </div>
        )}

        {/* Form Tambah Jadwal Baru */}
        <section className="dialog-section">
          <h3>1. Tambah Jadwal Publikasi</h3>
          {!project || clips.length === 0 ? (
            <span className="field-hint">
              Buka proyek yang sudah memiliki klip untuk menjadwalkan publikasi baru. Anda tetap dapat mengelola jadwal
              yang sudah ada di bawah.
            </span>
          ) : (
            <form onSubmit={handleCreate} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="two-col">
                <div className="field-group">
                  <label className="field-label" htmlFor="cal-clip-select">
                    Pilih Klip ({project.title})
                  </label>
                  <select
                    id="cal-clip-select"
                    className="select-input"
                    value={selectedClipId}
                    disabled={isBusyGlobal}
                    onChange={(e) => handleClipChange(e.target.value)}
                  >
                    {clips.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.title} {c.render_output ? "(Siap Publish)" : "(Belum Render)"}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="cal-datetime-input">
                    Tanggal & Jam
                  </label>
                  <input
                    id="cal-datetime-input"
                    type="datetime-local"
                    className="text-input mono"
                    value={scheduledAt}
                    disabled={isBusyGlobal}
                    onChange={(e) => setScheduledAt(e.target.value)}
                    required
                  />
                </div>
              </div>

              <div className="field-group">
                <div className="platform-picker-head">
                  <span className="field-label">Platform Tujuan (Multi-Platform)</span>
                  <div className="platform-picker-controls">
                    <span className="field-hint mono" aria-live="polite">
                      {platformCount} platform dipilih
                    </span>
                    <button
                      type="button"
                      className={`btn btn-xs platform-toggle-all-btn${allPlatformsSelected ? " is-active" : ""}`}
                      disabled={isBusyGlobal}
                      onClick={handleToggleAllPlatforms}
                      aria-pressed={allPlatformsSelected}
                      title={allPlatformsSelected ? "Sisakan 1 platform" : "Centang semua platform"}
                    >
                      Semua Platform
                    </button>
                  </div>
                </div>
                <div
                  className="platform-checkbox-group"
                  role="group"
                  aria-label="Pilih platform tujuan publikasi"
                >
                  {ALL_PUBLISH_PLATFORMS.map((plat) => {
                    const checked = selectedPlatforms.includes(plat);
                    return (
                      <label
                        key={plat}
                        className={`platform-check-pill${checked ? " is-checked" : ""}`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          disabled={isBusyGlobal}
                          onChange={() => handleTogglePlatform(plat)}
                        />
                        <span>{PLATFORM_LABELS[plat]}</span>
                      </label>
                    );
                  })}
                </div>
                {platformCount === 0 && (
                  <span className="tiktok-consent-hint" role="alert">
                    Pilih minimal 1 platform tujuan sebelum menyimpan atau mempublish jadwal.
                  </span>
                )}
              </div>

              <div className="two-col">
                <div className="field-group">
                  <label className="field-label" htmlFor="cal-title-input">
                    Judul Post
                  </label>
                  <input
                    id="cal-title-input"
                    type="text"
                    className="text-input"
                    value={title}
                    disabled={isBusyGlobal}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="Judul singkat yang menarik perhatian..."
                  />
                </div>
                <div className="field-group">
                  <label className="field-label" htmlFor="cal-hashtags-input">
                    Hashtag (pisahkan dengan spasi)
                  </label>
                  <input
                    id="cal-hashtags-input"
                    type="text"
                    className="text-input mono"
                    value={hashtagsText}
                    disabled={isBusyGlobal}
                    onChange={(e) => setHashtagsText(e.target.value)}
                    placeholder="#podcast #shorts #klipdesk"
                  />
                </div>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="cal-caption-input">
                  Caption
                </label>
                <textarea
                  id="cal-caption-input"
                  className="text-area"
                  rows={2}
                  value={caption}
                  disabled={isBusyGlobal}
                  onChange={(e) => {
                    setCaption(e.target.value);
                    setCaptionDirty(true);
                  }}
                  placeholder="Tulis caption dan CTA untuk audiens..."
                />
                {platformCount > 1 && !captionDirty && (
                  <span className="field-hint">
                    Caption otomatis menyesuaikan copy masing-masing platform dari klip (kecuali Anda ubah manual).
                  </span>
                )}
              </div>

              {includesTikTok && (
                <div
                  className="tiktok-compliance-panel"
                  role="region"
                  aria-label="Pengaturan Posting TikTok Direct Post Guidelines"
                >
                  <div className="tiktok-compliance-head">
                    <strong>Pengaturan Posting TikTok (Direct Post Guidelines)</strong>
                    {tiktokOAuthStatus?.connected && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        disabled={loadingCreatorInfo || isBusyGlobal}
                        onClick={() => void loadTikTokCreatorInfo()}
                      >
                        {loadingCreatorInfo ? "Memuat Info..." : "Segarkan Info Kreator"}
                      </button>
                    )}
                  </div>

                  <div className="tiktok-creator-bar">
                    {tiktokCreatorInfo?.connected || tiktokOAuthStatus?.connected ? (
                      <>
                        {tiktokCreatorInfo?.creator_avatar_url ? (
                          <img
                            src={tiktokCreatorInfo.creator_avatar_url}
                            alt={tiktokCreatorInfo.creator_nickname || "Avatar kreator TikTok"}
                            className="tiktok-creator-avatar"
                          />
                        ) : (
                          <span className="tiktok-creator-avatar is-placeholder" aria-hidden="true">
                            TT
                          </span>
                        )}
                        <div className="tiktok-creator-identity">
                          <span className="tiktok-creator-label">Akun Kreator TikTok</span>
                          <div className="tiktok-creator-name-row">
                            <strong>
                              {tiktokCreatorInfo?.creator_nickname ||
                                tiktokOAuthStatus?.account_name ||
                                "Akun TikTok Terhubung"}
                            </strong>
                            {tiktokCreatorInfo?.creator_username && (
                              <span className="mono tiktok-creator-handle">
                                @{tiktokCreatorInfo.creator_username.replace(/^@/, "")}
                              </span>
                            )}
                          </div>
                        </div>
                        {tiktokCreatorInfo && tiktokCreatorInfo.max_video_post_duration_sec > 0 && (
                          <span className="tiktok-status-pill is-pending mono">
                            Maks. {formatTikTokMaxDuration(tiktokCreatorInfo.max_video_post_duration_sec)}
                          </span>
                        )}
                      </>
                    ) : (
                      <span className="field-hint">
                        Akun Kreator TikTok: Hubungkan akun TikTok di atas terlebih dahulu untuk memuat
                        nama kreator dan batas privasi resmi TikTok.
                      </span>
                    )}
                  </div>

                  {tiktokCreatorInfo?.error && (
                    <span className="tiktok-consent-hint">{tiktokCreatorInfo.error}</span>
                  )}

                  <div className="field-group">
                    <label className="field-label" htmlFor="cal-tiktok-privacy-select">
                      Privasi Video TikTok
                    </label>
                    <select
                      id="cal-tiktok-privacy-select"
                      className="select-input"
                      value={tiktokPrivacyLevel}
                      disabled={isBusyGlobal}
                      onChange={(e) => setTiktokPrivacyLevel(e.target.value as TikTokPrivacyLevel)}
                    >
                      {availableTikTokPrivacyOptions.map((opt) => (
                        <option key={opt} value={opt}>
                          {TIKTOK_PRIVACY_LABELS[opt]}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="field-group">
                    <span className="field-label">Pengaturan Interaksi (Default nonaktif sesuai aturan TikTok)</span>
                    <div className="tiktok-toggles-row">
                      <label
                        className={`tiktok-toggle-item${tiktokAllowComment ? " is-checked" : ""}${
                          tiktokCreatorInfo?.comment_disabled ? " is-disabled" : ""
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={tiktokAllowComment}
                          disabled={Boolean(tiktokCreatorInfo?.comment_disabled) || isBusyGlobal}
                          onChange={(e) => setTiktokAllowComment(e.target.checked)}
                        />
                        <span>Izinkan Komentar</span>
                      </label>

                      <label
                        className={`tiktok-toggle-item${tiktokAllowDuet ? " is-checked" : ""}${
                          tiktokCreatorInfo?.duet_disabled ? " is-disabled" : ""
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={tiktokAllowDuet}
                          disabled={Boolean(tiktokCreatorInfo?.duet_disabled) || isBusyGlobal}
                          onChange={(e) => setTiktokAllowDuet(e.target.checked)}
                        />
                        <span>Izinkan Duet</span>
                      </label>

                      <label
                        className={`tiktok-toggle-item${tiktokAllowStitch ? " is-checked" : ""}${
                          tiktokCreatorInfo?.stitch_disabled ? " is-disabled" : ""
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={tiktokAllowStitch}
                          disabled={Boolean(tiktokCreatorInfo?.stitch_disabled) || isBusyGlobal}
                          onChange={(e) => setTiktokAllowStitch(e.target.checked)}
                        />
                        <span>Izinkan Stitch</span>
                      </label>
                    </div>
                  </div>

                  <label
                    className={`tiktok-consent-check${tiktokMusicConsent ? " is-accepted" : ""}`}
                    htmlFor="cal-tiktok-music-consent"
                  >
                    <input
                      id="cal-tiktok-music-consent"
                      type="checkbox"
                      checked={tiktokMusicConsent}
                      disabled={isBusyGlobal}
                      onChange={(e) => setTiktokMusicConsent(e.target.checked)}
                    />
                    <span>
                      Dengan memposting ke TikTok, saya menyetujui TikTok Music Usage Confirmation dan
                      memahami video akan diunggah ke akun TikTok saya.
                    </span>
                  </label>

                  {!tiktokMusicConsent && (
                    <span className="tiktok-consent-hint" role="alert">
                      Wajib centang Konfirmasi Musik & Persetujuan Posting di atas sebelum menyimpan
                      atau mempublish jadwal TikTok.
                    </span>
                  )}
                </div>
              )}

              {formProgress && (
                <div className="calendar-live-progress mono" role="status" aria-live="polite">
                  {formProgress}
                </div>
              )}

              <div className="calendar-form-actions">
                <button
                  type="submit"
                  className="btn"
                  disabled={isBusyGlobal || submitBlockedByTikTok}
                >
                  {creating && !formProgress?.startsWith("Mempublish")
                    ? "Menyimpan Jadwal..."
                    : `Simpan Jadwal (${platformCount} Platform)`}
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={isBusyGlobal || submitBlockedByTikTok}
                  onClick={() => void handleSubmitMultiPlatform(true)}
                >
                  {creating && formProgress?.startsWith("Mempublish")
                    ? "Mempublish..."
                    : `Simpan & Publish Sekarang (${platformCount} Platform)`}
                </button>
              </div>
            </form>
          )}
        </section>

        {/* Daftar Jadwal */}
        <section className="dialog-section">
          <div className="calendar-section-head">
            <h3>2. Daftar Jadwal Publikasi</h3>
            <div className="calendar-toolbar">
              <select
                aria-label="Filter berdasarkan platform"
                className="select-input"
                style={{ width: 152, minHeight: 32, padding: "4px 8px", fontSize: 12 }}
                value={filterPlatform}
                onChange={(e) => setFilterPlatform(e.target.value as PublishPlatform | "all")}
              >
                <option value="all">Semua Platform</option>
                <option value="tiktok">TikTok</option>
                <option value="instagram_reels">Instagram Reels</option>
                <option value="facebook_reels">Facebook Reels</option>
                <option value="youtube_shorts">YouTube Shorts</option>
              </select>

              {activeTab === "pending" && (
                <select
                  aria-label="Filter status belum terpublikasi"
                  className="select-input"
                  style={{ width: 146, minHeight: 32, padding: "4px 8px", fontSize: 12 }}
                  value={pendingStatusFilter}
                  onChange={(e) => setPendingStatusFilter(e.target.value as PendingStatusFilter)}
                >
                  <option value="all">Semua Status</option>
                  <option value="scheduled">Terjadwal</option>
                  <option value="draft">Draft</option>
                  <option value="failed">Gagal / Error</option>
                </select>
              )}

              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => void loadPosts()}
                disabled={loading || isBusyGlobal}
              >
                {loading ? "Memuat..." : "Muat Ulang"}
              </button>
            </div>
          </div>

          <div className="calendar-tabs" role="tablist" aria-label="Kategori status publikasi">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "pending"}
              className={`calendar-tab-btn${activeTab === "pending" ? " is-active" : ""}`}
              onClick={() => setActiveTab("pending")}
            >
              <span>Belum Terpublikasi & Error</span>
              <span className="calendar-tab-count mono">{pendingAllPosts.length}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "published"}
              className={`calendar-tab-btn${activeTab === "published" ? " is-active" : ""}`}
              onClick={() => setActiveTab("published")}
            >
              <span>Sudah Terpublikasi</span>
              <span className="calendar-tab-count mono">{publishedAllPosts.length}</span>
            </button>
          </div>

          {activeTab === "pending" && visiblePendingPosts.length > 0 && (
            <div className="calendar-batch-bar">
              <label className="calendar-batch-select-all">
                <input
                  type="checkbox"
                  checked={allVisiblePendingSelected}
                  disabled={isBusyGlobal}
                  onChange={handleToggleSelectAllVisiblePending}
                />
                <span>
                  {selectedVisiblePendingPosts.length > 0
                    ? `${selectedVisiblePendingPosts.length} dari ${visiblePendingPosts.length} dipilih`
                    : `Pilih Semua (${visiblePendingPosts.length})`}
                </span>
              </label>

              <div className="calendar-batch-actions">
                {selectedVisiblePendingPosts.length > 0 && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={isBusyGlobal}
                    onClick={() => void handleBatchPublish(selectedVisiblePendingPosts)}
                  >
                    {batchPublishing
                      ? "Mempublish..."
                      : `Publish Terpilih (${selectedVisiblePendingPosts.length})`}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  disabled={isBusyGlobal}
                  onClick={() => void handleBatchPublish(visiblePendingPosts)}
                >
                  {batchPublishing
                    ? "Mempublish..."
                    : `Publish Semua (${visiblePendingPosts.length})`}
                </button>
              </div>
            </div>
          )}

          {batchProgress && (
            <div className="calendar-live-progress mono" role="status" aria-live="polite">
              {batchProgress}
            </div>
          )}

          {loading && posts.length === 0 ? (
            <span className="field-hint">Memuat daftar jadwal publikasi...</span>
          ) : visiblePosts.length === 0 ? (
            <div
              style={{
                padding: "20px 14px",
                borderRadius: "var(--radius-sm)",
                border: "1px dashed var(--border-strong)",
                background: "var(--bg-desk)",
                textAlign: "center",
                color: "var(--ink-muted)",
                fontSize: 13,
              }}
            >
              {activeTab === "pending"
                ? "Tidak ada jadwal belum terpublikasi atau error yang sesuai filter."
                : "Belum ada konten yang sudah terpublikasi untuk filter ini."}
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {visiblePosts.map((post) => {
                const isPublishing = publishingId === post.id;
                const isCheckingStatus = checkingStatusId === post.id;
                const isDeleting = deletingId === post.id;
                const isUpdating = updatingId === post.id;
                const isFailed = post.status === "failed";
                const isPublished = post.status === "published";
                const isSelected = selectedPendingIds.includes(post.id);
                const showConsentPrompt = consentPromptPostId === post.id;
                const postPrivacy = post.tiktok_privacy_level || "SELF_ONLY";
                const allowedInteractions = [
                  post.tiktok_allow_comment ? "Komentar" : null,
                  post.tiktok_allow_duet ? "Duet" : null,
                  post.tiktok_allow_stitch ? "Stitch" : null,
                ].filter(Boolean) as string[];
                const cardClassName = `calendar-post-card${isFailed ? " is-failed" : ""}${
                  isPublished ? " is-published" : ""
                }`;
                return (
                  <article key={post.id} className={cardClassName}>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "flex-start",
                        justifyContent: "space-between",
                        gap: 10,
                        flexWrap: "wrap",
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "flex-start", gap: 10, minWidth: 0, flex: 1 }}>
                        {!isPublished && (
                          <input
                            type="checkbox"
                            className="calendar-post-checkbox"
                            aria-label={`Pilih jadwal ${post.title || PLATFORM_LABELS[post.platform]}`}
                            checked={isSelected}
                            disabled={isBusyGlobal || isPublishing}
                            onChange={() => handleTogglePendingSelect(post.id)}
                          />
                        )}
                        <div style={{ display: "flex", flexDirection: "column", gap: 4, minWidth: 0, flex: 1 }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 7, flexWrap: "wrap" }}>
                            <span
                              className="mono"
                              style={{
                                ...statusBadgeStyle(post.status),
                                padding: "2px 7px",
                                borderRadius: "var(--radius-xs)",
                                fontSize: 11,
                                fontWeight: 700,
                              }}
                            >
                              {STATUS_LABELS[post.status]}
                            </span>
                            <span className="theme-tag" style={{ fontSize: 11, padding: "2px 7px" }}>
                              {PLATFORM_LABELS[post.platform]}
                            </span>
                            <span className="field-hint mono">{formatScheduleReadable(post.scheduled_at)}</span>
                          </div>
                          <strong style={{ fontSize: 14, color: "var(--ink-primary)" }}>{post.title}</strong>
                        </div>
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        {!isPublished && (
                          <select
                            aria-label={`Ubah status jadwal ${post.title}`}
                            className="select-input"
                            style={{ width: 124, minHeight: 28, padding: "2px 7px", fontSize: 11.5 }}
                            value={post.status}
                            disabled={isUpdating || isPublishing || isBusyGlobal}
                            onChange={(e) =>
                              void handleStatusChange(post.id, e.target.value as ScheduledPost["status"])
                            }
                          >
                            <option value="draft">Draft</option>
                            <option value="scheduled">Terjadwal</option>
                            <option value="published">Terpublikasi</option>
                            <option value="failed">Gagal / Error</option>
                          </select>
                        )}
                        {!isPublished && (
                          <button
                            type="button"
                            className="btn btn-primary btn-xs"
                            onClick={() => void handlePublishNow(post)}
                            disabled={isPublishing || isDeleting || isBusyGlobal}
                          >
                            {isPublishing
                              ? "Mempublikasikan..."
                              : isFailed
                                ? "Coba Publish Lagi"
                                : "Publish Sekarang"}
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-danger btn-xs"
                          onClick={() => void handleDelete(post.id)}
                          disabled={isDeleting || isPublishing || isBusyGlobal}
                        >
                          {isDeleting ? "..." : isPublished ? "Hapus Riwayat" : "Hapus"}
                        </button>
                      </div>
                    </div>

                    {post.caption && (
                      <p style={{ margin: 0, fontSize: 12.5, color: "var(--ink-secondary)", whiteSpace: "pre-wrap" }}>
                        {post.caption}
                      </p>
                    )}

                    {post.platform === "tiktok" && (
                      <div className="tiktok-post-meta">
                        <span className="field-hint">
                          Privasi:{" "}
                          <strong style={{ color: "var(--ink-primary)" }}>
                            {TIKTOK_PRIVACY_SHORT_LABELS[postPrivacy]}
                          </strong>
                        </span>
                        <span className="field-hint">
                          Interaksi:{" "}
                          <strong style={{ color: "var(--ink-primary)" }}>
                            {allowedInteractions.length > 0
                              ? allowedInteractions.join(", ")
                              : "Komentar/Duet/Stitch nonaktif"}
                          </strong>
                        </span>
                        {post.tiktok_publish_id && (
                          <div className="tiktok-post-status-row">
                            <span
                              className={`tiktok-status-pill mono ${getTikTokStatusTone(
                                post.tiktok_publish_status,
                              )}`}
                              title={`Publish ID: ${post.tiktok_publish_id}`}
                            >
                              {post.tiktok_publish_status || "PROCESSING_UPLOAD"}
                            </span>
                            <button
                              type="button"
                              className="btn btn-xs"
                              disabled={isCheckingStatus || isPublishing || isBusyGlobal}
                              onClick={() => void handleRefreshTikTokStatus(post)}
                            >
                              {isCheckingStatus ? "Mengecek..." : "Cek Status TikTok"}
                            </button>
                          </div>
                        )}
                      </div>
                    )}

                    {showConsentPrompt && (
                      <div className="tiktok-consent-confirm" role="alert">
                        <span>
                          Dengan memposting ke TikTok, saya menyetujui TikTok Music Usage Confirmation
                          dan memahami video akan diunggah ke akun TikTok saya.
                        </span>
                        <div className="tiktok-consent-confirm-actions">
                          <button
                            type="button"
                            className="btn btn-primary btn-xs"
                            disabled={isPublishing}
                            onClick={() => void handlePublishNow(post, true)}
                          >
                            Setujui & Publish Sekarang
                          </button>
                          <button
                            type="button"
                            className="btn btn-ghost btn-xs"
                            onClick={() => setConsentPromptPostId(null)}
                          >
                            Batal
                          </button>
                        </div>
                      </div>
                    )}

                    {post.hashtags.length > 0 && (
                      <div className="theme-tags">
                        {post.hashtags.map((tag, idx) => (
                          <span key={`${post.id}-tag-${idx}`} className="theme-tag mono" style={{ fontSize: 11 }}>
                            {tag}
                          </span>
                        ))}
                      </div>
                    )}

                    {post.publish_url && (
                      <div style={{ fontSize: 12, color: "#9ef0c2" }}>
                        Tautan publikasi:{" "}
                        <a
                          href={post.publish_url}
                          target="_blank"
                          rel="noreferrer"
                          className="mono"
                          style={{ color: "#9ef0c2", textDecoration: "underline" }}
                        >
                          {post.publish_url}
                        </a>
                      </div>
                    )}

                    {post.error && (
                      <div className="banner-notice banner-error" style={{ padding: "8px 10px", fontSize: 12 }}>
                        <span>{post.error}</span>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </div>

      <div className="dialog-foot">
        <span className="field-hint">
          Direct Publish mendukung TikTok Content Posting API, YouTube OAuth, Instagram Reels, Facebook Reels, dan
          Webhook (Make/Zapier/n8n) yang diatur di Pengaturan.
        </span>
        <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
          Selesai
        </button>
      </div>
    </dialog>
  );
}

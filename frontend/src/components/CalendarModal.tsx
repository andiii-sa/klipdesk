import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type {
  ClipItem,
  OAuthConnectionStatus,
  OAuthProvider,
  Project,
  PublishPlatform,
  ScheduledPost,
} from "../types";

export interface CalendarModalProps {
  open: boolean;
  project?: Project | null;
  defaultClipId?: string | null;
  oauthRefreshNonce?: number;
  onClose: () => void;
  onToast?: (msg: string, isError?: boolean) => void;
}

const COMPACT_OAUTH_PLATFORMS: Array<{ provider: OAuthProvider; label: string }> = [
  { provider: "youtube", label: "YouTube" },
  { provider: "tiktok", label: "TikTok" },
  { provider: "instagram", label: "Instagram" },
];

const PLATFORM_LABELS: Record<PublishPlatform, string> = {
  tiktok: "TikTok",
  instagram_reels: "Instagram Reels",
  youtube_shorts: "YouTube Shorts",
};

const STATUS_LABELS: Record<ScheduledPost["status"], string> = {
  draft: "Draft",
  scheduled: "Terjadwal",
  published: "Terpublikasi",
  failed: "Gagal",
};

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
        border: "1px solid rgba(232, 92, 92, 0.55)",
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

function pickCaptionForPlatform(clip: ClipItem, platform: PublishPlatform): string {
  const mapKey =
    platform === "tiktok" ? "tiktok" : platform === "instagram_reels" ? "reels" : "shorts";
  const platCopy = clip.platform_copy?.[mapKey]?.trim();
  if (platCopy) return platCopy;
  return clip.social_caption?.trim() || clip.hook_text?.trim() || clip.title;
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
  const [platform, setPlatform] = useState<PublishPlatform>("tiktok");
  const [scheduledAt, setScheduledAt] = useState<string>(defaultScheduleDateTimeLocal);
  const [title, setTitle] = useState<string>("");
  const [caption, setCaption] = useState<string>("");
  const [hashtagsText, setHashtagsText] = useState<string>("");

  const [posts, setPosts] = useState<ScheduledPost[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [publishingId, setPublishingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [updatingId, setUpdatingId] = useState<string | null>(null);

  const [filterPlatform, setFilterPlatform] = useState<PublishPlatform | "all">("all");
  const [filterStatus, setFilterStatus] = useState<ScheduledPost["status"] | "all">("all");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [oauthStatuses, setOauthStatuses] = useState<OAuthConnectionStatus[]>([]);
  const [connectingProvider, setConnectingProvider] = useState<OAuthProvider | null>(null);

  const applyClipDefaults = useCallback(
    (clipId: string, plat: PublishPlatform) => {
      const clip = clips.find((c) => c.id === clipId);
      if (!clip) return;
      setTitle(clip.title || clip.hook_text || "");
      setCaption(pickCaptionForPlatform(clip, plat));
      setHashtagsText((clip.hashtags ?? []).join(" "));
    },
    [clips],
  );

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      setFeedback(null);
      setScheduledAt(defaultScheduleDateTimeLocal());
      const initialId =
        (defaultClipId && clips.some((c) => c.id === defaultClipId) ? defaultClipId : clips[0]?.id) || "";
      setSelectedClipId(initialId);
      if (initialId) {
        applyClipDefaults(initialId, platform);
      }
      dlg.showModal();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open, defaultClipId, clips, platform, applyClipDefaults]);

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

  const loadOauthStatuses = useCallback(async () => {
    try {
      const list = await api.getOAuthStatus();
      setOauthStatuses(list);
    } catch {
      // Non-blocking in calendar bar if status endpoint is unavailable
    }
  }, []);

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
    applyClipDefaults(nextClipId, platform);
  };

  const handlePlatformChange = (nextPlatform: PublishPlatform) => {
    setPlatform(nextPlatform);
    if (selectedClipId) {
      const clip = clips.find((c) => c.id === selectedClipId);
      if (clip) {
        setCaption(pickCaptionForPlatform(clip, nextPlatform));
      }
    }
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!project || !selectedClipId) {
      setFeedback({ kind: "error", text: "Pilih proyek dan klip terlebih dahulu untuk dijadwalkan." });
      return;
    }
    if (!scheduledAt.trim()) {
      setFeedback({ kind: "error", text: "Tentukan tanggal dan jam publikasi." });
      return;
    }

    setCreating(true);
    setFeedback(null);
    try {
      const isoDate = new Date(scheduledAt);
      const scheduledIso = Number.isNaN(isoDate.getTime()) ? scheduledAt : isoDate.toISOString();
      const created = await api.createScheduledPost({
        project_id: project.id,
        clip_id: selectedClipId,
        platform,
        scheduled_at: scheduledIso,
        title: title.trim(),
        caption: caption.trim(),
        hashtags: parseHashtags(hashtagsText),
      });
      setPosts((prev) => [...prev, created]);
      const msg = `Jadwal ${PLATFORM_LABELS[platform]} berhasil disimpan.`;
      setFeedback({ kind: "ok", text: msg });
      onToast?.(msg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menyimpan jadwal publikasi.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setCreating(false);
    }
  };

  const handlePublishNow = async (post: ScheduledPost) => {
    setPublishingId(post.id);
    setFeedback(null);
    try {
      const updated = await api.publishScheduledPostNow(post.id);
      setPosts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      if (updated.status === "published") {
        const msg = updated.publish_url
          ? `Berhasil dipublikasikan ke ${PLATFORM_LABELS[updated.platform]}: ${updated.publish_url}`
          : `Berhasil dipublikasikan ke ${PLATFORM_LABELS[updated.platform]}.`;
        setFeedback({ kind: "ok", text: msg });
        onToast?.(msg);
      } else {
        const msg =
          updated.error ||
          "Publikasi gagal. Pastikan Webhook Publish atau Token OAuth YouTube sudah diisi di Pengaturan.";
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

  const handleStatusChange = async (postId: string, nextStatus: ScheduledPost["status"]) => {
    setUpdatingId(postId);
    try {
      const updated = await api.updateScheduledPost(postId, { status: nextStatus });
      setPosts((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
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
      onToast?.("Jadwal dihapus dari kalender.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menghapus jadwal.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setDeletingId(null);
    }
  };

  const filteredPosts = useMemo(() => {
    return posts
      .filter((p) => (filterPlatform === "all" ? true : p.platform === filterPlatform))
      .filter((p) => (filterStatus === "all" ? true : p.status === filterStatus))
      .sort((a, b) => a.scheduled_at.localeCompare(b.scheduled_at));
  }, [posts, filterPlatform, filterStatus]);

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog calendar-modal"
      aria-labelledby="calendar-dialog-title"
      style={{ width: "min(880px, calc(100vw - 24px))" }}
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
            Jadwalkan klip ke TikTok, Instagram Reels, YouTube Shorts, atau ekspor massal ke Buffer/Metricool.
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
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
                  gap: 10,
                }}
              >
                <div className="field-group">
                  <label className="field-label" htmlFor="cal-clip-select">
                    Pilih Klip ({project.title})
                  </label>
                  <select
                    id="cal-clip-select"
                    className="select-input"
                    value={selectedClipId}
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
                  <label className="field-label" htmlFor="cal-platform-select">
                    Platform Tujuan
                  </label>
                  <select
                    id="cal-platform-select"
                    className="select-input"
                    value={platform}
                    onChange={(e) => handlePlatformChange(e.target.value as PublishPlatform)}
                  >
                    <option value="tiktok">TikTok</option>
                    <option value="instagram_reels">Instagram Reels</option>
                    <option value="youtube_shorts">YouTube Shorts</option>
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
                    onChange={(e) => setScheduledAt(e.target.value)}
                    required
                  />
                </div>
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
                  onChange={(e) => setCaption(e.target.value)}
                  placeholder="Tulis caption dan CTA untuk audiens..."
                />
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="submit" className="btn btn-primary" disabled={creating}>
                  {creating ? "Menyimpan Jadwal..." : "Tambahkan ke Kalender"}
                </button>
              </div>
            </form>
          )}
        </section>

        {/* Daftar Jadwal */}
        <section className="dialog-section">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
            <h3>2. Daftar Jadwal ({filteredPosts.length})</h3>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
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
                <option value="youtube_shorts">YouTube Shorts</option>
              </select>

              <select
                aria-label="Filter berdasarkan status"
                className="select-input"
                style={{ width: 146, minHeight: 32, padding: "4px 8px", fontSize: 12 }}
                value={filterStatus}
                onChange={(e) => setFilterStatus(e.target.value as ScheduledPost["status"] | "all")}
              >
                <option value="all">Semua Status</option>
                <option value="draft">Draft</option>
                <option value="scheduled">Terjadwal</option>
                <option value="published">Terpublikasi</option>
                <option value="failed">Gagal</option>
              </select>

              <button type="button" className="btn btn-ghost btn-xs" onClick={() => void loadPosts()} disabled={loading}>
                {loading ? "Memuat..." : "Muat Ulang"}
              </button>
            </div>
          </div>

          {loading && posts.length === 0 ? (
            <span className="field-hint">Memuat daftar jadwal publikasi...</span>
          ) : filteredPosts.length === 0 ? (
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
              Belum ada jadwal yang sesuai filter. Tambahkan jadwal baru dari form di atas.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {filteredPosts.map((post) => {
                const isPublishing = publishingId === post.id;
                const isDeleting = deletingId === post.id;
                const isUpdating = updatingId === post.id;
                return (
                  <article
                    key={post.id}
                    style={{
                      background: "var(--bg-well)",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-md)",
                      padding: 12,
                      display: "flex",
                      flexDirection: "column",
                      gap: 8,
                    }}
                  >
                    <div
                      style={{
                        display: "flex",
                        alignItems: "flex-start",
                        justifyContent: "space-between",
                        gap: 10,
                        flexWrap: "wrap",
                      }}
                    >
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

                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                        <select
                          aria-label={`Ubah status jadwal ${post.title}`}
                          className="select-input"
                          style={{ width: 118, minHeight: 28, padding: "2px 7px", fontSize: 11.5 }}
                          value={post.status}
                          disabled={isUpdating || isPublishing}
                          onChange={(e) => void handleStatusChange(post.id, e.target.value as ScheduledPost["status"])}
                        >
                          <option value="draft">Draft</option>
                          <option value="scheduled">Terjadwal</option>
                          <option value="published">Terpublikasi</option>
                          <option value="failed">Gagal</option>
                        </select>
                        <button
                          type="button"
                          className="btn btn-primary btn-xs"
                          onClick={() => void handlePublishNow(post)}
                          disabled={isPublishing || isDeleting}
                        >
                          {isPublishing ? "Mempublikasikan..." : "Publish Sekarang"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger btn-xs"
                          onClick={() => void handleDelete(post.id)}
                          disabled={isDeleting || isPublishing}
                        >
                          {isDeleting ? "..." : "Hapus"}
                        </button>
                      </div>
                    </div>

                    {post.caption && (
                      <p style={{ margin: 0, fontSize: 12.5, color: "var(--ink-secondary)", whiteSpace: "pre-wrap" }}>
                        {post.caption}
                      </p>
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
          Direct Publish menggunakan YouTube OAuth atau Webhook (Make/Zapier/n8n) yang diatur di Pengaturan.
        </span>
        <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
          Selesai
        </button>
      </div>
    </dialog>
  );
}

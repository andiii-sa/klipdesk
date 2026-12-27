import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { RepurposeKit } from "../types";

export interface RepurposeModalProps {
  open: boolean;
  projectId: string;
  projectTitle?: string;
  initialKit?: RepurposeKit | null;
  onClose: () => void;
  onKitUpdated?: (kit: RepurposeKit) => void;
  onSeekTo?: (sec: number) => void;
  onToast?: (msg: string, isError?: boolean) => void;
}

type RepurposeTab = "chapters" | "thread" | "carousel" | "notes";

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function downloadMarkdown(filename: string, content: string): void {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function slugifyFilename(title: string): string {
  const cleaned = title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return cleaned || "klipdesk-repurpose";
}

export function RepurposeModal({
  open,
  projectId,
  projectTitle,
  initialKit = null,
  onClose,
  onKitUpdated,
  onSeekTo,
  onToast,
}: RepurposeModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [activeTab, setActiveTab] = useState<RepurposeTab>("chapters");
  const [kit, setKit] = useState<RepurposeKit | null>(initialKit);
  const [loading, setLoading] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  useEffect(() => {
    setKit(initialKit);
  }, [initialKit, projectId]);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      setError(null);
      dlg.showModal();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open]);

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

  useEffect(() => {
    if (!open || !projectId) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getRepurposeKit(projectId)
      .then((fetched) => {
        if (!cancelled && fetched) {
          setKit(fetched);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Gagal memuat Repurpose Kit.");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, projectId]);

  const triggerCopy = async (id: string, text: string, label: string) => {
    const ok = await copyText(text);
    if (ok) {
      setCopiedId(id);
      onToast?.(`${label} disalin ke clipboard.`);
      window.setTimeout(() => {
        setCopiedId((prev) => (prev === id ? null : prev));
      }, 1800);
    } else {
      onToast?.("Gagal menyalin ke clipboard.", true);
    }
  };

  const handleGenerate = async () => {
    setGenerating(true);
    setError(null);
    try {
      const generated = await api.generateRepurposeKit(projectId);
      setKit(generated);
      onKitUpdated?.(generated);
      onToast?.("Repurpose Kit berhasil dibuat.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal membuat Repurpose Kit.";
      setError(msg);
      onToast?.(msg, true);
    } finally {
      setGenerating(false);
    }
  };

  const chapters = kit?.youtube_chapters ?? [];
  const threadPosts = kit?.x_thread ?? [];
  const slides = kit?.linkedin_carousel ?? [];
  const showNotes = kit?.show_notes ?? "";
  const newsletter = kit?.newsletter_draft ?? "";

  const chaptersBlock = chapters.map((ch) => `${ch.timestamp} ${ch.title}`).join("\n");
  const fullThreadBlock = threadPosts.map((post, idx) => `${idx + 1}/${threadPosts.length}\n${post}`).join("\n\n");
  const fullCarouselBlock = slides
    .map((sl) => `Slide ${sl.slide_number}: ${sl.headline}\n${sl.body}`)
    .join("\n\n");
  const fullMarkdown = [
    `# ${projectTitle || "KlipDesk Episode"}`,
    "",
    "## YouTube Chapters",
    chaptersBlock || "(Belum ada chapters)",
    "",
    "## Show Notes",
    showNotes || "(Belum ada show notes)",
    "",
    "## Draft Newsletter",
    newsletter || "(Belum ada draft newsletter)",
  ].join("\n");

  const tabs: Array<{ id: RepurposeTab; label: string; count?: number }> = [
    { id: "chapters", label: "YouTube Chapters", count: chapters.length },
    { id: "thread", label: "Thread X / Threads", count: threadPosts.length },
    { id: "carousel", label: "Carousel LinkedIn / IG", count: slides.length },
    { id: "notes", label: "Show Notes & Newsletter" },
  ];

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog repurpose-modal"
      aria-labelledby="repurpose-dialog-title"
      style={{ width: "min(840px, calc(100vw - 24px))" }}
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="dialog-head">
        <div>
          <h2 id="repurpose-dialog-title">Repurpose Kit (1 Podcast ke Semua Konten)</h2>
          {projectTitle && (
            <span className="field-hint" style={{ display: "block", marginTop: 2 }}>
              Proyek: {projectTitle}
            </span>
          )}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => void handleGenerate()}
            disabled={generating || loading}
          >
            {generating
              ? "Sedang Meracik..."
              : kit
                ? "Generate Ulang Repurpose Kit"
                : "Generate Repurpose Kit"}
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => dialogRef.current?.close()}
            aria-label="Tutup Repurpose Kit"
          >
            Tutup
          </button>
        </div>
      </div>

      <div className="dialog-body">
        {error && (
          <div className="banner-notice banner-error" role="alert">
            <span>{error}</span>
          </div>
        )}

        {/* Tab Bar */}
        <div className="platform-copy-tabs" role="tablist" aria-label="Format konten repurpose">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              className={`platform-copy-tab ${activeTab === tab.id ? "active" : ""}`}
              onClick={() => setActiveTab(tab.id)}
            >
              <span>{tab.label}</span>
              {typeof tab.count === "number" && tab.count > 0 && (
                <span className="mono" style={{ fontSize: 10.5, opacity: 0.78 }}>
                  ({tab.count})
                </span>
              )}
            </button>
          ))}
        </div>

        {loading && !kit ? (
          <div
            style={{
              padding: "24px 16px",
              borderRadius: "var(--radius-sm)",
              border: "1px solid var(--border-subtle)",
              background: "var(--bg-well)",
              textAlign: "center",
              color: "var(--ink-secondary)",
              fontSize: 13,
            }}
          >
            Memuat Repurpose Kit...
          </div>
        ) : generating && !kit ? (
          <div
            style={{
              padding: "24px 16px",
              borderRadius: "var(--radius-sm)",
              border: "1px solid var(--border-subtle)",
              background: "var(--bg-well)",
              textAlign: "center",
              color: "var(--ink-secondary)",
              fontSize: 13,
            }}
          >
            AI sedang menyusun YouTube Chapters, Thread X, Carousel, Show Notes, dan Newsletter dari transkrip...
          </div>
        ) : !kit ? (
          <div
            style={{
              padding: "26px 18px",
              borderRadius: "var(--radius-md)",
              border: "1px dashed var(--border-strong)",
              background: "var(--bg-desk)",
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 10,
              textAlign: "center",
            }}
          >
            <strong style={{ fontSize: 14, color: "var(--ink-primary)" }}>
              Repurpose Kit belum dibuat untuk episode ini
            </strong>
            <span className="field-hint" style={{ maxWidth: "52ch" }}>
              Ubah 1 transkrip podcast menjadi YouTube Chapters siap tempel, Thread X/Threads bernomor, Carousel
              LinkedIn/IG, Show Notes, dan draft Newsletter dalam satu klik.
            </span>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => void handleGenerate()}
              disabled={generating}
            >
              {generating ? "Sedang Meracik..." : "Generate Repurpose Kit Sekarang"}
            </button>
          </div>
        ) : (
          <>
            {/* Tab 1: YouTube Chapters */}
            {activeTab === "chapters" && (
              <section className="dialog-section" role="tabpanel" aria-label="YouTube Chapters">
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                  <div>
                    <h3>YouTube Chapters ({chapters.length})</h3>
                    <span className="field-hint">Siap tempel langsung ke kolom deskripsi YouTube.</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={chapters.length === 0}
                    onClick={() => void triggerCopy("all-chapters", chaptersBlock, "YouTube Chapters")}
                  >
                    {copiedId === "all-chapters" ? "Tersalin" : "Salin Semua Chapters"}
                  </button>
                </div>

                {chapters.length === 0 ? (
                  <span className="field-hint">Belum ada chapter terdeteksi.</span>
                ) : (
                  <div
                    style={{
                      display: "flex",
                      flexDirection: "column",
                      gap: 6,
                      background: "var(--bg-desk)",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-sm)",
                      padding: 10,
                    }}
                  >
                    {chapters.map((ch, idx) => (
                      <div
                        key={`${ch.timestamp}-${idx}`}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 10,
                          padding: "6px 8px",
                          borderRadius: "var(--radius-xs)",
                          background: "var(--bg-well)",
                          border: "1px solid var(--border-subtle)",
                        }}
                      >
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs mono"
                          disabled={!onSeekTo}
                          onClick={() => onSeekTo?.(ch.start_sec)}
                          style={{ color: "var(--accent-hover)", minWidth: 56 }}
                          title="Lompat ke menit ini di video"
                        >
                          {ch.timestamp}
                        </button>
                        <span style={{ fontSize: 13, color: "var(--ink-primary)", flex: 1 }}>{ch.title}</span>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            )}

            {/* Tab 2: Thread X / Threads */}
            {activeTab === "thread" && (
              <section className="dialog-section" role="tabpanel" aria-label="Thread X atau Threads">
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                  <div>
                    <h3>Thread X / Threads ({threadPosts.length} post)</h3>
                    <span className="field-hint">Salin per post atau sekaligus seluruh urutan thread.</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={threadPosts.length === 0}
                    onClick={() => void triggerCopy("all-thread", fullThreadBlock, "Seluruh Thread")}
                  >
                    {copiedId === "all-thread" ? "Tersalin" : "Salin Seluruh Thread"}
                  </button>
                </div>

                {threadPosts.length === 0 ? (
                  <span className="field-hint">Belum ada konten thread.</span>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    {threadPosts.map((post, idx) => {
                      const postId = `thread-${idx}`;
                      return (
                        <article
                          key={postId}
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
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                            <span
                              className="mono"
                              style={{
                                fontSize: 11.5,
                                fontWeight: 700,
                                color: "var(--accent-hover)",
                                padding: "2px 7px",
                                borderRadius: "var(--radius-xs)",
                                background: "var(--bg-desk)",
                                border: "1px solid var(--border-subtle)",
                              }}
                            >
                              {idx + 1}/{threadPosts.length}
                            </span>
                            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                              <span className="field-hint mono">{post.length} kar</span>
                              <button
                                type="button"
                                className="btn btn-ghost btn-xs"
                                onClick={() => void triggerCopy(postId, post, `Post ${idx + 1}/${threadPosts.length}`)}
                              >
                                {copiedId === postId ? "Tersalin" : "Salin"}
                              </button>
                            </div>
                          </div>
                          <p style={{ margin: 0, fontSize: 13.5, color: "var(--ink-primary)", whiteSpace: "pre-wrap" }}>
                            {post}
                          </p>
                        </article>
                      );
                    })}
                  </div>
                )}
              </section>
            )}

            {/* Tab 3: Carousel LinkedIn / IG */}
            {activeTab === "carousel" && (
              <section className="dialog-section" role="tabpanel" aria-label="Carousel LinkedIn atau Instagram">
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                  <div>
                    <h3>Carousel LinkedIn / Instagram ({slides.length} slide)</h3>
                    <span className="field-hint">Struktur headline + isi per slide untuk Canva, Figma, atau PDF carousel.</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={slides.length === 0}
                    onClick={() => void triggerCopy("all-carousel", fullCarouselBlock, "Semua Slide Carousel")}
                  >
                    {copiedId === "all-carousel" ? "Tersalin" : "Salin Semua Slide"}
                  </button>
                </div>

                {slides.length === 0 ? (
                  <span className="field-hint">Belum ada slide carousel.</span>
                ) : (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))",
                      gap: 10,
                    }}
                  >
                    {slides.map((slide, idx) => {
                      const slideId = `slide-${slide.slide_number}-${idx}`;
                      const slideCopyText = `${slide.headline}\n\n${slide.body}`;
                      return (
                        <article
                          key={slideId}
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
                          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                            <span
                              className="mono"
                              style={{
                                fontSize: 11,
                                fontWeight: 700,
                                color: "var(--accent-hover)",
                                background: "var(--bg-desk)",
                                border: "1px solid var(--border-subtle)",
                                padding: "2px 7px",
                                borderRadius: "var(--radius-xs)",
                              }}
                            >
                              Slide {slide.slide_number}
                            </span>
                            <button
                              type="button"
                              className="btn btn-ghost btn-xs"
                              onClick={() => void triggerCopy(slideId, slideCopyText, `Slide ${slide.slide_number}`)}
                            >
                              {copiedId === slideId ? "Tersalin" : "Salin"}
                            </button>
                          </div>
                          <strong style={{ fontSize: 13.5, color: "var(--ink-primary)", lineHeight: 1.35 }}>
                            {slide.headline}
                          </strong>
                          <p style={{ margin: 0, fontSize: 12.5, color: "var(--ink-secondary)", whiteSpace: "pre-wrap" }}>
                            {slide.body}
                          </p>
                        </article>
                      );
                    })}
                  </div>
                )}
              </section>
            )}

            {/* Tab 4: Show Notes & Newsletter */}
            {activeTab === "notes" && (
              <section className="dialog-section" role="tabpanel" aria-label="Show Notes dan Newsletter">
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
                  <div>
                    <h3>Show Notes & Draft Newsletter</h3>
                    <span className="field-hint">Siap tempel ke Spotify/Apple Podcasts, Substack, atau unduh sebagai Markdown.</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => {
                      downloadMarkdown(`${slugifyFilename(projectTitle || "episode")}-repurpose.md`, fullMarkdown);
                      onToast?.("File Markdown Repurpose Kit berhasil diunduh.");
                    }}
                  >
                    Unduh .md
                  </button>
                </div>

                <div
                  style={{
                    background: "var(--bg-well)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "var(--radius-md)",
                    padding: 14,
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <strong style={{ fontSize: 13.5, color: "var(--ink-primary)" }}>Show Notes Podcast</strong>
                    <button
                      type="button"
                      className="btn btn-ghost btn-xs"
                      disabled={!showNotes}
                      onClick={() => void triggerCopy("show-notes", showNotes, "Show Notes")}
                    >
                      {copiedId === "show-notes" ? "Tersalin" : "Salin Show Notes"}
                    </button>
                  </div>
                  <pre
                    style={{
                      margin: 0,
                      whiteSpace: "pre-wrap",
                      fontFamily: "var(--font-sans)",
                      fontSize: 13,
                      lineHeight: 1.55,
                      color: "var(--ink-secondary)",
                      background: "var(--bg-desk)",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-sm)",
                      padding: 12,
                    }}
                  >
                    {showNotes || "Belum ada show notes."}
                  </pre>
                </div>

                <div
                  style={{
                    background: "var(--bg-well)",
                    border: "1px solid var(--border-subtle)",
                    borderRadius: "var(--radius-md)",
                    padding: 14,
                    display: "flex",
                    flexDirection: "column",
                    gap: 8,
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <strong style={{ fontSize: 13.5, color: "var(--ink-primary)" }}>Draft Newsletter</strong>
                    <button
                      type="button"
                      className="btn btn-ghost btn-xs"
                      disabled={!newsletter}
                      onClick={() => void triggerCopy("newsletter", newsletter, "Draft Newsletter")}
                    >
                      {copiedId === "newsletter" ? "Tersalin" : "Salin Newsletter"}
                    </button>
                  </div>
                  <pre
                    style={{
                      margin: 0,
                      whiteSpace: "pre-wrap",
                      fontFamily: "var(--font-sans)",
                      fontSize: 13,
                      lineHeight: 1.55,
                      color: "var(--ink-secondary)",
                      background: "var(--bg-desk)",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-sm)",
                      padding: 12,
                    }}
                  >
                    {newsletter || "Belum ada draft newsletter."}
                  </pre>
                </div>
              </section>
            )}
          </>
        )}
      </div>

      <div className="dialog-foot">
        <span className="field-hint">
          {kit?.generated_at
            ? `Terakhir dibuat: ${new Date(kit.generated_at).toLocaleString("id-ID")}`
            : "Disimpan otomatis bersama data proyek lokal."}
        </span>
        <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
          Selesai
        </button>
      </div>
    </dialog>
  );
}

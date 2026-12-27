import { useCallback, useEffect, useRef, useState } from "react";
import { api, type EnqueueAutopilotJobInput } from "../api/client";
import type { AppSettings, BatchJobItem, BrandKit } from "../types";

export interface AutopilotModalProps {
  open: boolean;
  settings: AppSettings | null;
  brandKits: BrandKit[];
  onClose: () => void;
  onSettingsUpdated?: (updated: AppSettings) => void;
  onOpenProject?: (projectId: string) => void;
  onToast?: (msg: string, isError?: boolean) => void;
}

function statusMeta(status: BatchJobItem["status"]): { label: string; style: React.CSSProperties } {
  switch (status) {
    case "done":
      return {
        label: "Selesai",
        style: {
          background: "var(--status-ready-wash)",
          border: "1px solid rgba(59, 178, 115, 0.55)",
          color: "#9ef0c2",
        },
      };
    case "running":
      return {
        label: "Memproses",
        style: {
          background: "var(--accent-wash)",
          border: "1px solid var(--accent-border)",
          color: "#ffd5c2",
        },
      };
    case "error":
      return {
        label: "Gagal",
        style: {
          background: "var(--status-error-wash)",
          border: "1px solid rgba(232, 92, 92, 0.55)",
          color: "#ffb3b3",
        },
      };
    default:
      return {
        label: "Antre",
        style: {
          background: "var(--status-warn-wash)",
          border: "1px solid rgba(240, 180, 59, 0.45)",
          color: "#fde68a",
        },
      };
  }
}

export function AutopilotModal({
  open,
  settings,
  brandKits,
  onClose,
  onSettingsUpdated,
  onOpenProject,
  onToast,
}: AutopilotModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  // Section 1: Batch Queue form
  const [urlsText, setUrlsText] = useState("");
  const [localFiles, setLocalFiles] = useState<string[]>([]);
  const [manualFilePath, setManualFilePath] = useState("");
  const [brandKitId, setBrandKitId] = useState<string>("");
  const [targetClips, setTargetClips] = useState<number>(5);
  const [autoRenderTopN, setAutoRenderTopN] = useState<number>(3);
  const [enqueuing, setEnqueuing] = useState(false);

  // Section 2: Watch Folder config
  const [watchEnabled, setWatchEnabled] = useState<boolean>(false);
  const [watchPath, setWatchPath] = useState<string>("");
  const [watchBrandKitId, setWatchBrandKitId] = useState<string>("");
  const [watchAutoRenderTopN, setWatchAutoRenderTopN] = useState<number>(3);
  const [savingWatch, setSavingWatch] = useState(false);
  const [scanningWatch, setScanningWatch] = useState(false);

  // Section 3: Live Queue
  const [jobs, setJobs] = useState<BatchJobItem[]>([]);
  const [loadingQueue, setLoadingQueue] = useState(false);
  const [busyJobId, setBusyJobId] = useState<string | null>(null);
  const [clearing, setClearing] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  useEffect(() => {
    if (!settings) return;
    setWatchEnabled(Boolean(settings.watch_folder_enabled));
    setWatchPath(settings.watch_folder_path || "");
    setWatchBrandKitId(settings.watch_folder_brand_kit_id || "");
    setWatchAutoRenderTopN(
      typeof settings.watch_folder_auto_render_top_n === "number"
        ? settings.watch_folder_auto_render_top_n
        : 3,
    );
  }, [settings, open]);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      setFeedback(null);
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

  const loadQueue = useCallback(async (silent = false) => {
    if (!silent) setLoadingQueue(true);
    try {
      const list = await api.getAutopilotQueue();
      setJobs(list);
    } catch (err) {
      if (!silent) {
        setFeedback({
          kind: "error",
          text: err instanceof Error ? err.message : "Gagal memuat antrean Auto-Pilot.",
        });
      }
    } finally {
      if (!silent) setLoadingQueue(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void loadQueue();
  }, [open, loadQueue]);

  // Poll queue automatically while modal is open and jobs are active
  useEffect(() => {
    if (!open) return;
    const hasActive = jobs.some((j) => j.status === "queued" || j.status === "running");
    if (!hasActive) return;
    const timer = window.setInterval(() => {
      void loadQueue(true);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [open, jobs, loadQueue]);

  const handlePickLocalVideo = async () => {
    if (!window.klipdeskDesktop?.pickVideoFile) {
      setFeedback({
        kind: "error",
        text: "Dialog file lokal tersedia di aplikasi desktop KlipDesk. Di browser, tempel path file secara manual.",
      });
      return;
    }
    const picked = await window.klipdeskDesktop.pickVideoFile();
    if (picked?.path) {
      setLocalFiles((prev) => (prev.includes(picked.path) ? prev : [...prev, picked.path]));
    }
  };

  const handleAddManualPath = () => {
    const trimmed = manualFilePath.trim();
    if (!trimmed) return;
    setLocalFiles((prev) => (prev.includes(trimmed) ? prev : [...prev, trimmed]));
    setManualFilePath("");
  };

  const handleRemoveLocalFile = (filePath: string) => {
    setLocalFiles((prev) => prev.filter((item) => item !== filePath));
  };

  const handleEnqueue = async (e: React.FormEvent) => {
    e.preventDefault();
    const urlLines = urlsText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);

    const payload: EnqueueAutopilotJobInput[] = [
      ...urlLines.map((url) => ({
        source_type: "youtube" as const,
        source: url,
        target_clips: targetClips,
        brand_kit_id: brandKitId || null,
        auto_render_top_n: autoRenderTopN,
      })),
      ...localFiles.map((filePath) => ({
        source_type: "file" as const,
        source: filePath,
        target_clips: targetClips,
        brand_kit_id: brandKitId || null,
        auto_render_top_n: autoRenderTopN,
      })),
    ];

    if (payload.length === 0) {
      setFeedback({
        kind: "error",
        text: "Masukkan minimal 1 URL YouTube atau pilih file video lokal terlebih dahulu.",
      });
      return;
    }

    setEnqueuing(true);
    setFeedback(null);
    try {
      const added = await api.enqueueAutopilotJobs(payload);
      setUrlsText("");
      setLocalFiles([]);
      await loadQueue(true);
      const msg = `${added.length} video dimasukkan ke antrean Auto-Pilot.`;
      setFeedback({ kind: "ok", text: msg });
      onToast?.(msg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menambahkan antrean Auto-Pilot.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setEnqueuing(false);
    }
  };

  const handlePickWatchFolder = async () => {
    if (!window.klipdeskDesktop?.pickFolder) {
      setFeedback({
        kind: "error",
        text: "Pemilih folder tersedia di aplikasi desktop. Ketik path folder secara manual di kolom sebelah.",
      });
      return;
    }
    const picked = await window.klipdeskDesktop.pickFolder();
    if (picked) {
      setWatchPath(picked);
    }
  };

  const handleSaveWatchFolder = async () => {
    setSavingWatch(true);
    setFeedback(null);
    try {
      const updated = await api.updateSettings({
        watch_folder_enabled: watchEnabled,
        watch_folder_path: watchPath.trim(),
        watch_folder_brand_kit_id: watchBrandKitId || null,
        watch_folder_auto_render_top_n: watchAutoRenderTopN,
      });
      onSettingsUpdated?.(updated);
      const msg = watchEnabled
        ? "Pengaturan Watch Folder disimpan dan pemantauan otomatis aktif."
        : "Pengaturan Watch Folder disimpan (mode nonaktif).";
      setFeedback({ kind: "ok", text: msg });
      onToast?.(msg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menyimpan pengaturan Watch Folder.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setSavingWatch(false);
    }
  };

  const handleScanNow = async () => {
    setScanningWatch(true);
    setFeedback(null);
    try {
      const res = await api.scanWatchFolderNow();
      await loadQueue(true);
      const msg =
        res.count > 0
          ? `Scan selesai: ${res.count} video baru dari Watch Folder dimasukkan ke antrean.`
          : "Scan selesai: belum ada video baru di Watch Folder.";
      setFeedback({ kind: "ok", text: msg });
      onToast?.(msg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal memindai Watch Folder.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setScanningWatch(false);
    }
  };

  const handleDeleteJob = async (jobId: string) => {
    setBusyJobId(jobId);
    try {
      await api.deleteAutopilotJob(jobId);
      setJobs((prev) => prev.filter((j) => j.id !== jobId));
      onToast?.("Job dihapus dari antrean.");
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menghapus job.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setBusyJobId(null);
    }
  };

  const handleClearFinished = async () => {
    setClearing(true);
    try {
      const res = await api.clearFinishedAutopilotJobs();
      await loadQueue(true);
      const removed = res.removed ?? res.cleared ?? 0;
      const msg =
        removed > 0
          ? `${removed} job yang sudah selesai/gagal dibersihkan.`
          : "Tidak ada job selesai untuk dibersihkan.";
      setFeedback({ kind: "ok", text: msg });
      onToast?.(msg);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal membersihkan antrean.";
      setFeedback({ kind: "error", text: msg });
      onToast?.(msg, true);
    } finally {
      setClearing(false);
    }
  };

  const finishedCount = jobs.filter((j) => j.status === "done" || j.status === "error").length;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog autopilot-modal"
      aria-labelledby="autopilot-dialog-title"
      style={{ width: "min(840px, calc(100vw - 24px))" }}
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="dialog-head">
        <div>
          <h2 id="autopilot-dialog-title">Auto-Pilot: Antrean Multi-Video & Watch Folder</h2>
          <span className="field-hint" style={{ display: "block", marginTop: 2 }}>
            Proses banyak episode sekaligus tanpa perlu menunggu satu per satu.
          </span>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => dialogRef.current?.close()}
          aria-label="Tutup Auto-Pilot"
        >
          Tutup
        </button>
      </div>

      <div className="dialog-body">
        {feedback && (
          <div className={feedback.kind === "error" ? "banner-notice banner-error" : "export-ready-box"} role="status">
            <span>{feedback.text}</span>
          </div>
        )}

        {/* Section 1: Multi-Video Batch Queue */}
        <section className="dialog-section">
          <h3>1. Tambah Antrean Multi-Video</h3>
          <form onSubmit={handleEnqueue} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="field-group">
              <label className="field-label" htmlFor="autopilot-urls-input">
                URL YouTube (1 URL per baris)
              </label>
              <textarea
                id="autopilot-urls-input"
                className="text-area mono"
                rows={3}
                value={urlsText}
                onChange={(e) => setUrlsText(e.target.value)}
                placeholder={"https://www.youtube.com/watch?v=...\nhttps://youtu.be/..."}
              />
            </div>

            <div className="field-group">
              <span className="field-label">File Video Lokal</span>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                {window.klipdeskDesktop?.pickVideoFile && (
                  <button type="button" className="btn btn-sm" onClick={() => void handlePickLocalVideo()}>
                    Pilih File Lokal...
                  </button>
                )}
                <input
                  type="text"
                  className="text-input mono"
                  style={{ flex: "1 1 260px", minHeight: 34, padding: "6px 10px" }}
                  value={manualFilePath}
                  onChange={(e) => setManualFilePath(e.target.value)}
                  placeholder="/path/ke/episode-podcast.mp4"
                  aria-label="Path file video lokal manual"
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={handleAddManualPath}
                  disabled={!manualFilePath.trim()}
                >
                  + Tambah Path
                </button>
              </div>
              {localFiles.length > 0 && (
                <div className="theme-tags" style={{ marginTop: 4 }}>
                  {localFiles.map((fp) => (
                    <span
                      key={fp}
                      className="theme-tag mono"
                      style={{ display: "inline-flex", alignItems: "center", gap: 6, maxWidth: "100%" }}
                    >
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {fp.split(/[\\/]/).pop() || fp}
                      </span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        style={{ minHeight: 20, padding: "0 4px" }}
                        onClick={() => handleRemoveLocalFile(fp)}
                        aria-label={`Hapus file ${fp}`}
                      >
                        x
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>

            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
                gap: 10,
              }}
            >
              <div className="field-group">
                <label className="field-label" htmlFor="autopilot-brand-kit">
                  Brand Kit Otomatis
                </label>
                <select
                  id="autopilot-brand-kit"
                  className="select-input"
                  value={brandKitId}
                  onChange={(e) => setBrandKitId(e.target.value)}
                >
                  <option value="">Default KlipDesk</option>
                  {brandKits.map((kit) => (
                    <option key={kit.id} value={kit.id}>
                      {kit.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="autopilot-target-clips">
                  Target Klip / Video
                </label>
                <select
                  id="autopilot-target-clips"
                  className="select-input"
                  value={targetClips}
                  onChange={(e) => setTargetClips(Number(e.target.value))}
                >
                  <option value={3}>3 klip terbaik</option>
                  <option value={5}>5 klip terbaik</option>
                  <option value={8}>8 klip terbaik</option>
                </select>
              </div>

              <div className="field-group">
                <label className="field-label" htmlFor="autopilot-auto-render">
                  Auto-Render Top N Klip
                </label>
                <select
                  id="autopilot-auto-render"
                  className="select-input"
                  value={autoRenderTopN}
                  onChange={(e) => setAutoRenderTopN(Number(e.target.value))}
                >
                  <option value={0}>0 (tanpa auto-render)</option>
                  <option value={1}>Top 1 klip (render otomatis)</option>
                  <option value={3}>Top 3 klip (render otomatis)</option>
                  <option value={5}>Top 5 klip (render otomatis)</option>
                </select>
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button type="submit" className="btn btn-primary" disabled={enqueuing}>
                {enqueuing ? "Memasukkan Antrean..." : "Masukkan ke Antrean Auto-Pilot"}
              </button>
            </div>
          </form>
        </section>

        {/* Section 2: Watch Folder Otomatis */}
        <section className="dialog-section">
          <h3>2. Watch Folder Otomatis</h3>
          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={watchEnabled}
              onChange={(e) => setWatchEnabled(e.target.checked)}
            />
            <span>Aktifkan Watch Folder (proses otomatis setiap ada file video baru masuk)</span>
          </label>

          <div className="field-group">
            <label className="field-label" htmlFor="autopilot-watch-path">
              Path Folder Pantauan
            </label>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input
                id="autopilot-watch-path"
                type="text"
                className="text-input mono"
                style={{ flex: "1 1 280px" }}
                value={watchPath}
                onChange={(e) => setWatchPath(e.target.value)}
                placeholder="/Users/nama/Movies/Podcast-Masuk"
              />
              <button type="button" className="btn" onClick={() => void handlePickWatchFolder()}>
                Pilih Folder...
              </button>
            </div>
          </div>

          <div className="two-col">
            <div className="field-group">
              <label className="field-label" htmlFor="autopilot-watch-kit">
                Brand Kit Watch Folder
              </label>
              <select
                id="autopilot-watch-kit"
                className="select-input"
                value={watchBrandKitId}
                onChange={(e) => setWatchBrandKitId(e.target.value)}
              >
                <option value="">Default KlipDesk</option>
                {brandKits.map((kit) => (
                  <option key={kit.id} value={kit.id}>
                    {kit.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="autopilot-watch-render">
                Auto-Render Watch Folder
              </label>
              <select
                id="autopilot-watch-render"
                className="select-input"
                value={watchAutoRenderTopN}
                onChange={(e) => setWatchAutoRenderTopN(Number(e.target.value))}
              >
                <option value={0}>0 (tanpa auto-render)</option>
                <option value={1}>Top 1 klip</option>
                <option value={3}>Top 3 klip</option>
                <option value={5}>Top 5 klip</option>
              </select>
            </div>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => void handleSaveWatchFolder()}
              disabled={savingWatch}
            >
              {savingWatch ? "Menyimpan..." : "Simpan Pengaturan"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void handleScanNow()}
              disabled={scanningWatch || !watchPath.trim()}
            >
              {scanningWatch ? "Memindai..." : "Scan Sekarang"}
            </button>
          </div>
        </section>

        {/* Section 3: Live Queue */}
        <section className="dialog-section">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, flexWrap: "wrap" }}>
            <h3>3. Daftar Antrean Live ({jobs.length})</h3>
            <div style={{ display: "flex", gap: 6 }}>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => void loadQueue()}
                disabled={loadingQueue}
              >
                {loadingQueue ? "Memuat..." : "Muat Ulang"}
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => void handleClearFinished()}
                disabled={clearing || finishedCount === 0}
              >
                {clearing ? "Membersihkan..." : `Bersihkan Selesai (${finishedCount})`}
              </button>
            </div>
          </div>

          {jobs.length === 0 ? (
            <div
              style={{
                padding: "18px 14px",
                borderRadius: "var(--radius-sm)",
                border: "1px dashed var(--border-strong)",
                background: "var(--bg-desk)",
                textAlign: "center",
                color: "var(--ink-muted)",
                fontSize: 13,
              }}
            >
              Antrean Auto-Pilot masih kosong. Tambahkan URL YouTube, file lokal, atau aktifkan Watch Folder di atas.
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {jobs.map((job) => {
                const badge = statusMeta(job.status);
                const isBusy = busyJobId === job.id;
                const displaySource =
                  job.source_type === "file" ? job.source.split(/[\\/]/).pop() || job.source : job.source;
                return (
                  <article
                    key={job.id}
                    style={{
                      background: "var(--bg-well)",
                      border: "1px solid var(--border-subtle)",
                      borderRadius: "var(--radius-md)",
                      padding: 11,
                      display: "flex",
                      flexDirection: "column",
                      gap: 7,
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
                              ...badge.style,
                              padding: "2px 7px",
                              borderRadius: "var(--radius-xs)",
                              fontSize: 11,
                              fontWeight: 700,
                            }}
                          >
                            {badge.label}
                          </span>
                          <span className="theme-tag mono" style={{ fontSize: 10.5, padding: "1px 6px" }}>
                            {job.source_type === "youtube" ? "YouTube" : "File Lokal"}
                          </span>
                          <span className="field-hint mono">
                            {job.target_clips} klip | Auto-render: {job.auto_render_top_n}
                          </span>
                        </div>
                        <strong
                          className="mono"
                          title={job.source}
                          style={{
                            fontSize: 12.5,
                            color: "var(--ink-primary)",
                            overflow: "hidden",
                            textOverflow: "ellipsis",
                            whiteSpace: "nowrap",
                          }}
                        >
                          {displaySource}
                        </strong>
                        {job.message && <span className="field-hint">{job.message}</span>}
                        {job.error && (
                          <span style={{ fontSize: 12, color: "#ffb3b3" }}>Error: {job.error}</span>
                        )}
                      </div>

                      <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                        {job.status === "done" && job.project_id && onOpenProject && (
                          <button
                            type="button"
                            className="btn btn-primary btn-xs"
                            onClick={() => {
                              onOpenProject(job.project_id!);
                              dialogRef.current?.close();
                            }}
                          >
                            Buka Proyek
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-danger btn-xs"
                          onClick={() => void handleDeleteJob(job.id)}
                          disabled={isBusy}
                          aria-label={`Hapus job ${displaySource}`}
                        >
                          {isBusy ? "..." : "Hapus"}
                        </button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </div>

      <div className="dialog-foot">
        <span className="field-hint">
          Antrean berjalan di latar belakang sehingga Anda tetap bisa mengedit proyek lain di Studio.
        </span>
        <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
          Selesai
        </button>
      </div>
    </dialog>
  );
}

import { useMemo, useRef, useState } from "react";
import { api, formatDurationShort, mediaUrl } from "../api/client";
import type { ProjectSummary } from "../types";

interface ProjectRailProps {
  projects: ProjectSummary[];
  activeProjectId: string | null;
  mobileOpen: boolean;
  loading: boolean;
  onSelectProject: (id: string) => void;
  onNewProject: () => void;
  onDeleteProject: (id: string, title: string) => void;
  onCloseMobile: () => void;
}

type RailStatusFilter = "all" | "ready" | "busy";

const STATUS_LABEL: Record<ProjectSummary["status"], string> = {
  queued: "Antrean",
  downloading: "Mengunduh",
  transcribing: "Whisper",
  analyzing: "Analisis AI",
  ready: "Siap",
  error: "Gagal",
};

export function ProjectRail({
  projects,
  activeProjectId,
  mobileOpen,
  loading,
  onSelectProject,
  onNewProject,
  onDeleteProject,
  onCloseMobile,
}: ProjectRailProps) {
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<RailStatusFilter>("all");
  const [importingArchive, setImportingArchive] = useState(false);
  const [importFeedback, setImportFeedback] = useState<{ text: string; isError: boolean } | null>(null);
  const importInputRef = useRef<HTMLInputElement>(null);

  const handleImportArchiveFile = async (file: File) => {
    setImportingArchive(true);
    setImportFeedback(null);
    try {
      const imported = await api.importProjectArchive(file);
      setImportFeedback({ text: `Proyek "${imported.title}" berhasil diimpor.`, isError: false });
      onSelectProject(imported.id);
      onCloseMobile();
      window.setTimeout(() => {
        setImportFeedback((prev) => (prev && !prev.isError ? null : prev));
      }, 4000);
    } catch (err) {
      setImportFeedback({
        text: err instanceof Error ? err.message : "Gagal mengimpor arsip .klipdesk.",
        isError: true,
      });
    } finally {
      setImportingArchive(false);
    }
  };

  const filteredProjects = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return projects.filter((proj) => {
      if (statusFilter === "ready" && proj.status !== "ready") return false;
      if (statusFilter === "busy" && (proj.status === "ready" || proj.status === "error")) return false;
      if (!q) return true;
      const inTitle = proj.title.toLowerCase().includes(q);
      const inUrl = (proj.source_url || "").toLowerCase().includes(q);
      return inTitle || inUrl;
    });
  }, [projects, searchQuery, statusFilter]);

  const hasFilterActive = searchQuery.trim().length > 0 || statusFilter !== "all";

  return (
    <aside className={`project-rail ${mobileOpen ? "open" : ""}`} aria-label="Daftar proyek video">
      <div className="rail-header">
        <h2 className="rail-title">
          Pustaka Video ({hasFilterActive ? `${filteredProjects.length}/${projects.length}` : projects.length})
        </h2>
        <button type="button" className="btn btn-sm" onClick={onNewProject}>
          + Baru
        </button>
      </div>

      <div className="rail-controls">
        <input
          type="search"
          className="text-input rail-search-input"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="Cari judul proyek..."
          aria-label="Cari proyek di pustaka video"
        />
        <select
          className="select-input rail-filter-select"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value as RailStatusFilter)}
          aria-label="Filter status proyek"
        >
          <option value="all">Semua</option>
          <option value="ready">Siap</option>
          <option value="busy">Proses</option>
        </select>
      </div>

      <div className="rail-import-bar">
        <input
          ref={importInputRef}
          type="file"
          accept=".klipdesk,.zip"
          style={{ display: "none" }}
          disabled={importingArchive}
          onChange={(e) => {
            const picked = e.target.files?.[0];
            if (picked) void handleImportArchiveFile(picked);
            e.target.value = "";
          }}
        />
        <button
          type="button"
          className="btn btn-sm rail-import-btn"
          disabled={importingArchive}
          onClick={() => importInputRef.current?.click()}
          title="Impor proyek backup dari file arsip .klipdesk atau .zip"
        >
          {importingArchive ? "Mengimpor Arsip..." : "Impor .klipdesk"}
        </button>
        {importFeedback && (
          <div
            className={`rail-import-status ${importFeedback.isError ? "is-error" : "is-ok"}`}
            role={importFeedback.isError ? "alert" : "status"}
          >
            <span>{importFeedback.text}</span>
            <button
              type="button"
              className="rail-import-dismiss"
              aria-label="Tutup pesan impor"
              onClick={() => setImportFeedback(null)}
            >
              ×
            </button>
          </div>
        )}
      </div>

      <div className="rail-list">
        {loading && projects.length === 0 ? (
          <div className="rail-empty">Memuat daftar proyek lokal...</div>
        ) : projects.length === 0 ? (
          <div className="rail-empty">
            Belum ada proyek video. Tempel tautan YouTube atau unggah file video di panel kanan untuk memulai.
          </div>
        ) : filteredProjects.length === 0 ? (
          <div className="rail-empty" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <span>Tidak ada proyek yang cocok dengan pencarian atau filter saat ini.</span>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setSearchQuery("");
                setStatusFilter("all");
              }}
            >
              Reset Filter
            </button>
          </div>
        ) : (
          filteredProjects.map((proj) => {
            const isActive = proj.id === activeProjectId;
            const thumb = mediaUrl(proj.id, proj.thumbnail_filename);
            return (
              <div
                key={proj.id}
                className={`project-item ${isActive ? "active" : ""}`}
                style={{ alignItems: "center" }}
              >
                <button
                  type="button"
                  onClick={() => {
                    onSelectProject(proj.id);
                    onCloseMobile();
                  }}
                  style={{
                    display: "flex",
                    gap: 10,
                    flex: 1,
                    minWidth: 0,
                    background: "transparent",
                    border: "none",
                    padding: 0,
                    textAlign: "left",
                    alignItems: "center",
                  }}
                >
                  {thumb ? (
                    <img
                      src={thumb}
                      alt={`Thumbnail ${proj.title}`}
                      width={64}
                      height={48}
                      className="project-thumb"
                    />
                  ) : (
                    <div className="project-thumb mono" aria-hidden="true">
                      {proj.source_type === "youtube" ? "YT" : "VID"}
                    </div>
                  )}

                  <div className="project-meta">
                    <span className="project-title" title={proj.title}>
                      {proj.title}
                    </span>
                    <div className="project-sub">
                      <span
                        className={`status-dot ${
                          proj.status === "error" ? "error" : proj.status === "ready" ? "" : "warn"
                        }`}
                        aria-hidden="true"
                      />
                      <span>{STATUS_LABEL[proj.status]}</span>
                      {proj.duration > 0 && <span className="mono">{formatDurationShort(proj.duration)}</span>}
                      {proj.clip_count > 0 && <span className="mono">{proj.clip_count} klip</span>}
                    </div>
                  </div>
                </button>

                <button
                  type="button"
                  className="project-delete-btn"
                  aria-label={`Hapus proyek ${proj.title}`}
                  title="Hapus proyek"
                  onClick={() => onDeleteProject(proj.id, proj.title)}
                >
                  ×
                </button>
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}

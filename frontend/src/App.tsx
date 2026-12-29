import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api/client";
import { AutopilotModal } from "./components/AutopilotModal";
import { CalendarModal } from "./components/CalendarModal";
import { IngestDeck } from "./components/IngestDeck";
import { ProjectRail } from "./components/ProjectRail";
import { SettingsModal } from "./components/SettingsModal";
import { StudioView } from "./components/StudioView";
import { ViralRadar } from './components/ViralRadar';
import type { AppSettings, BrandKit, Project, ProjectSummary } from "./types";

export default function App() {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [brandKits, setBrandKits] = useState<BrandKit[]>([]);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string | null>(null);
  const [activeProject, setActiveProject] = useState<Project | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [showAutopilot, setShowAutopilot] = useState(false);
  const [showCalendar, setShowCalendar] = useState(false);
  const [calendarInitialClip, setCalendarInitialClip] = useState<{
    projectId: string;
    clipId: string;
  } | null>(null);
  const [autopilotRev, setAutopilotRev] = useState(0);
  const [calendarRev, setCalendarRev] = useState(0);
  const [oauthRefreshNonce, setOauthRefreshNonce] = useState(0);
  const [mobileRailOpen, setMobileRailOpen] = useState(false);
  const [pickTriggerSeq, setPickTriggerSeq] = useState(0);
  const [toast, setToast] = useState<{ text: string; isError: boolean } | null>(null);
  const [sseConnected, setSseConnected] = useState(false);

  const activeProjectIdRef = useRef<string | null>(activeProjectId);
  activeProjectIdRef.current = activeProjectId;

  const isMacDesktop = window.klipdeskDesktop?.platform === "darwin";

  useEffect(() => {
    if (!window.klipdeskDesktop?.onMenuAction) return;
    return window.klipdeskDesktop.onMenuAction((action) => {
      if (action === "open-settings") setSettingsOpen(true);
      if (action === "new-video") {
        setActiveProjectId(null);
        setMobileRailOpen(false);
      }
      if (action === "pick-video") {
        setActiveProjectId(null);
        setMobileRailOpen(false);
        setPickTriggerSeq((n) => n + 1);
      }
    });
  }, []);

  const showToast = useCallback((text: string, isError = false) => {
    setToast({ text, isError });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 4200);
    return () => window.clearTimeout(t);
  }, [toast]);

  const loadBootstrap = useCallback(async () => {
    setLoadingList(true);
    try {
      const [cfg, list, kits] = await Promise.all([
        api.getSettings(),
        api.listProjects(),
        api.listBrandKits().catch(() => [] as BrandKit[]),
      ]);
      setSettings(cfg);
      setProjects(list);
      setBrandKits(kits);
      setBackendError(null);
    } catch (err) {
      setBackendError(
        err instanceof Error
          ? `Backend lokal belum terhubung: ${err.message}`
          : "Backend lokal belum terhubung di http://127.0.0.1:8000.",
      );
    } finally {
      setLoadingList(false);
    }
  }, []);

  useEffect(() => {
    void loadBootstrap();
  }, [loadBootstrap]);

  useEffect(() => {
    if (!showAutopilot) return;
    void api.listBrandKits().then(setBrandKits).catch(() => {});
  }, [showAutopilot]);

  const loadProjectDetail = useCallback(async (id: string) => {
    try {
      const proj = await api.getProject(id);
      setActiveProject(proj);
      setBackendError(null);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Gagal memuat proyek.", true);
    }
  }, [showToast]);

  useEffect(() => {
    if (!activeProjectId) {
      setActiveProject(null);
      return;
    }
    void loadProjectDetail(activeProjectId);
  }, [activeProjectId, loadProjectDetail]);

  const hasBusyProject = projects.some(
    (p) => p.status !== "ready" && p.status !== "error",
  );
  const hasBusyActive =
    activeProject !== null &&
    ((activeProject.status !== "ready" && activeProject.status !== "error") ||
      activeProject.clips.some(
        (c) =>
          c.render_status === "rendering" ||
          c.broll_cues.some((b) => b.status === "generating"),
      ));
  const isBusy = hasBusyProject || hasBusyActive;

  // Real-time Server-Sent Events (SSE) subscription with 300ms debounce
  useEffect(() => {
    if (typeof EventSource === "undefined") return;

    let closed = false;
    let debounceTimer: number | null = null;
    let pendingListRefresh = false;
    let pendingActiveRefresh = false;

    const flushRefresh = async () => {
      debounceTimer = null;
      if (closed) return;
      const shouldRefreshList = pendingListRefresh;
      const shouldRefreshActive = pendingActiveRefresh;
      pendingListRefresh = false;
      pendingActiveRefresh = false;

      try {
        if (shouldRefreshList) {
          const list = await api.listProjects();
          if (!closed) {
            setProjects(list);
            setBackendError(null);
          }
        }
        const curActiveId = activeProjectIdRef.current;
        if (shouldRefreshActive && curActiveId) {
          const detail = await api.getProject(curActiveId);
          if (!closed && activeProjectIdRef.current === curActiveId) {
            setActiveProject(detail);
          }
        }
      } catch {
        // Ignore transient refresh errors during SSE bursts
      }
    };

    const scheduleRefresh = (projectId?: string) => {
      pendingListRefresh = true;
      if (projectId && projectId === activeProjectIdRef.current) {
        pendingActiveRefresh = true;
      }
      if (debounceTimer !== null) {
        window.clearTimeout(debounceTimer);
      }
      debounceTimer = window.setTimeout(() => {
        void flushRefresh();
      }, 300);
    };

    const es = new EventSource(api.eventsUrl());
    es.onopen = () => {
      if (!closed) setSseConnected(true);
    };
    es.onerror = () => {
      if (!closed && es.readyState !== EventSource.OPEN) {
        setSseConnected(false);
      }
    };
    es.addEventListener("project_updated", (evt) => {
      if (closed) return;
      setSseConnected(true);
      try {
        const payload = JSON.parse((evt as MessageEvent<string>).data || "{}") as { project_id?: string };
        scheduleRefresh(payload.project_id);
      } catch {
        scheduleRefresh(activeProjectIdRef.current ?? undefined);
      }
    });
    es.addEventListener("clip_updated", (evt) => {
      if (closed) return;
      setSseConnected(true);
      try {
        const payload = JSON.parse((evt as MessageEvent<string>).data || "{}") as { project_id?: string };
        scheduleRefresh(payload.project_id ?? activeProjectIdRef.current ?? undefined);
      } catch {
        scheduleRefresh(activeProjectIdRef.current ?? undefined);
      }
    });
    es.addEventListener("autopilot_updated", (evt) => {
      if (closed) return;
      setSseConnected(true);
      setAutopilotRev((n) => n + 1);
      try {
        const payload = JSON.parse((evt as MessageEvent<string>).data || "{}") as { project_id?: string };
        scheduleRefresh(payload.project_id);
      } catch {
        scheduleRefresh();
      }
    });
    es.addEventListener("calendar_updated", () => {
      if (closed) return;
      setSseConnected(true);
      setCalendarRev((n) => n + 1);
    });
    es.addEventListener("oauth_updated", () => {
      if (closed) return;
      setSseConnected(true);
      setOauthRefreshNonce((n) => n + 1);
    });

    return () => {
      closed = true;
      setSseConnected(false);
      if (debounceTimer !== null) {
        window.clearTimeout(debounceTimer);
      }
      es.close();
    };
  }, []);

  // Lightweight fallback polling ONLY while tasks are busy and SSE is disconnected
  useEffect(() => {
    if (!isBusy || sseConnected) return;

    const timer = window.setInterval(async () => {
      try {
        const list = await api.listProjects();
        setProjects(list);
        if (activeProjectId) {
          const detail = await api.getProject(activeProjectId);
          setActiveProject(detail);
        }
      } catch {
        // Ignore transient poll errors
      }
    }, 2000);

    return () => window.clearInterval(timer);
  }, [isBusy, sseConnected, activeProjectId]);

  const handleProjectCreated = (proj: Project) => {
    setActiveProjectId(proj.id);
    setActiveProject(proj);
    void api.listProjects().then(setProjects).catch(() => {});
    showToast("Proyek dibuat. Pipeline lokal sedang berjalan.");
  };

  const handleDeleteProject = async (id: string, title: string) => {
    if (!window.confirm(`Hapus proyek "${title}" beserta seluruh file klip lokalnya?`)) return;
    try {
      await api.deleteProject(id);
      setProjects((prev) => prev.filter((p) => p.id !== id));
      if (activeProjectId === id) {
        setActiveProjectId(null);
        setActiveProject(null);
      }
      showToast("Proyek dihapus.");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Gagal menghapus proyek.", true);
    }
  };

  const hasActiveKey = settings
    ? (settings.llm_provider === "antigravity_cli" && settings.has_agy_cli) ||
      (settings.llm_provider === "gemini" && settings.has_gemini_key) ||
      (settings.llm_provider === "openai" && settings.has_openai_key) ||
      (settings.llm_provider === "anthropic" && settings.has_anthropic_key)
    : false;

  const providerShortLabel = settings
    ? settings.llm_provider === "antigravity_cli"
      ? "agy lokal"
      : settings.llm_provider
    : "";

  return (
    <div
      className={`app-shell ${isMacDesktop ? "desktop-macos" : ""}`}
      data-autopilot-rev={autopilotRev}
      data-calendar-rev={calendarRev}
    >
      <header className="top-bar">
        <div className="brand-group">
          <button
            type="button"
            className="rail-toggle-btn"
            aria-label="Buka atau tutup daftar proyek"
            aria-expanded={mobileRailOpen}
            onClick={() => setMobileRailOpen((v) => !v)}
          >
            ☰
          </button>

          <button
            type="button"
            className="brand-wordmark"
            onClick={() => {
              setActiveProjectId(null);
              setMobileRailOpen(false);
            }}
          >
            <span className="tally-dot" aria-hidden="true" />
            <span>KlipDesk</span>
          </button>
        </div>

        <nav className="top-bar-actions" aria-label="Aksi utama">
          <button
            type="button"
            className="provider-readout"
            onClick={() => setSettingsOpen(true)}
            title="Klik untuk mengubah provider AI dan Whisper"
          >
            <span className={`status-dot ${backendError ? "error" : hasActiveKey ? "" : "warn"}`} aria-hidden="true" />
            <span className="mono">
              {settings
                ? `${providerShortLabel} / whisper ${settings.whisper_model}`
                : "Menghubungkan..."}
            </span>
          </button>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setShowAutopilot(true)}
            title="Buka Antrean Multi-Video & Watch Folder Auto-Pilot"
          >
            Auto-Pilot
          </button>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setCalendarInitialClip(null);
              setShowCalendar(true);
            }}
            title="Buka Kalender Konten & Direct Publish"
          >
            Kalender
          </button>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setActiveProjectId(null);
              setMobileRailOpen(false);
            }}
          >
            + Video Baru
          </button>

          <button type="button" className="btn btn-sm" onClick={() => setSettingsOpen(true)}>
            Settings
          </button>
        </nav>
      </header>

      <div className="workspace-body">
        <ProjectRail
          projects={projects}
          activeProjectId={activeProjectId}
          mobileOpen={mobileRailOpen}
          loading={loadingList}
          onSelectProject={(id) => setActiveProjectId(id)}
          onNewProject={() => {
            setActiveProjectId(null);
            setMobileRailOpen(false);
          }}
          onDeleteProject={handleDeleteProject}
          onCloseMobile={() => setMobileRailOpen(false)}
        />

        <main className="main-stage">
          {backendError && (
            <div className="banner-notice banner-error" role="alert">
              <span>{backendError}</span>
              <button type="button" className="btn btn-sm" onClick={() => void loadBootstrap()}>
                Coba Lagi
              </button>
            </div>
          )}

          {activeProject ? (
            <StudioView
              project={activeProject}
              onProjectUpdate={setActiveProject}
              onRefreshProject={() => {
                if (activeProjectId) void loadProjectDetail(activeProjectId);
                void api.listProjects().then(setProjects).catch(() => {});
              }}
              onOpenSettings={() => setSettingsOpen(true)}
              onOpenCalendarForClip={(projectId, clipId) => {
                setCalendarInitialClip({ projectId, clipId });
                setShowCalendar(true);
              }}
              onToast={showToast}
            />
          ) : (
            <>
              <ViralRadar />
              <IngestDeck
              settings={settings}
              pickTriggerSeq={pickTriggerSeq}
              onOpenSettings={() => setSettingsOpen(true)}
              onProjectCreated={handleProjectCreated}
            />
            </>
          )}
        </main>
      </div>

      <SettingsModal
        open={settingsOpen}
        settings={settings}
        oauthRefreshNonce={oauthRefreshNonce}
        onClose={() => setSettingsOpen(false)}
        onSaved={(updated) => {
          setSettings(updated);
          showToast("Pengaturan AI & Whisper diperbarui.");
        }}
      />

      <AutopilotModal
        open={showAutopilot}
        settings={settings}
        brandKits={brandKits}
        onClose={() => setShowAutopilot(false)}
        onSettingsUpdated={(updated) => setSettings(updated)}
        onOpenProject={(projectId) => {
          setActiveProjectId(projectId);
          setMobileRailOpen(false);
        }}
        onToast={showToast}
      />

      <CalendarModal
        open={showCalendar}
        project={activeProject}
        defaultClipId={
          calendarInitialClip && activeProject && calendarInitialClip.projectId === activeProject.id
            ? calendarInitialClip.clipId
            : null
        }
        oauthRefreshNonce={oauthRefreshNonce}
        onClose={() => {
          setShowCalendar(false);
          setCalendarInitialClip(null);
        }}
        onToast={showToast}
      />

      {toast && (
        <div className={`toast-bar ${toast.isError ? "error" : ""}`} role="status" aria-live="polite">
          {toast.text}
        </div>
      )}
    </div>
  );
}

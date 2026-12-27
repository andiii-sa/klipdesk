import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, formatBytes, formatDurationShort, formatTimecode } from "../api/client";
import { useClipHistory, useUndoRedoShortcut } from "../hooks/useClipHistory";
import type {
  BrollCue,
  CameraShot,
  CameraShotMode,
  ClipItem,
  ClipStyle,
  Project,
  RepurposeKit,
  SpeakerCoord,
  TranscriptSegment,
  WordCutRange,
} from "../types";
import { ClipInspector } from "./ClipInspector";
import { ClipSearchModal } from "./ClipSearchModal";
import { ContextBriefDrawer } from "./ContextBriefDrawer";
import { MonitorPreview } from "./MonitorPreview";
import { MultitrackTimeline } from "./MultitrackTimeline";
import { RepurposeModal } from "./RepurposeModal";
import { StitchModal } from "./StitchModal";

interface StudioViewProps {
  project: Project;
  onProjectUpdate: (updated: Project) => void;
  onRefreshProject: () => void;
  onOpenSettings: () => void;
  onOpenCalendarForClip?: (projectId: string, clipId: string) => void;
  onToast: (msg: string, isError?: boolean) => void;
}

interface ClipSnapshot {
  style: ClipStyle;
  hook_text: string;
  hook_subtext: string;
  start_time: number;
  end_time: number;
  broll_cues: BrollCue[];
  camera_shots?: CameraShot[];
  excluded_word_ranges?: WordCutRange[];
}

const CAMERA_MODE_CYCLE: CameraShotMode[] = ["single", "split-2", "wide-2", "split-3", "grid-4"];

function toClipSnapshot(clip: ClipItem): ClipSnapshot {
  return {
    style: clip.style,
    hook_text: clip.hook_text,
    hook_subtext: clip.hook_subtext,
    start_time: clip.start_time,
    end_time: clip.end_time,
    broll_cues: clip.broll_cues,
    camera_shots: clip.camera_shots,
    excluded_word_ranges: clip.excluded_word_ranges,
  };
}

function snapshotsEqual(a: ClipSnapshot, b: ClipSnapshot): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

function cycleShotMode(shot: CameraShot): CameraShot {
  const curIdx = CAMERA_MODE_CYCLE.indexOf(shot.mode);
  const nextMode = CAMERA_MODE_CYCLE[(curIdx + 1) % CAMERA_MODE_CYCLE.length];
  const s1x = shot.speaker_1_x ?? 0.28;
  const s1y = shot.speaker_1_y ?? 0.42;
  const s2x = shot.speaker_2_x ?? 0.72;
  const s2y = shot.speaker_2_y ?? 0.42;
  const existingSpeakers = shot.speakers && shot.speakers.length > 0 ? shot.speakers : [];

  if (nextMode === "single") {
    return {
      ...shot,
      mode: "single",
      target_x: s1x,
      target_y: s1y,
      label: "Speaker 1",
    };
  }
  if (nextMode === "split-2") {
    return {
      ...shot,
      mode: "split-2",
      target_x: 0.5,
      target_y: (s1y + s2y) / 2,
      label: "Split 2 Pembicara",
    };
  }
  if (nextMode === "wide-2") {
    return {
      ...shot,
      mode: "wide-2",
      target_x: 0.5,
      target_y: 0.42,
      label: "Wide Semua Wajah",
    };
  }
  if (nextMode === "split-3") {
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

export function StudioView({
  project,
  onProjectUpdate,
  onRefreshProject,
  onOpenSettings,
  onOpenCalendarForClip,
  onToast,
}: StudioViewProps) {
  const [selectedClipId, setSelectedClipId] = useState<string | null>(project.clips[0]?.id ?? null);
  const [showContextDrawer, setShowContextDrawer] = useState(false);
  const [showClipSearch, setShowClipSearch] = useState(false);
  const [showStitch, setShowStitch] = useState(false);
  const [showRepurpose, setShowRepurpose] = useState(false);
  const [reDiarizing, setReDiarizing] = useState(false);
  const [playheadAbs, setPlayheadAbs] = useState(0);
  const [currentOffset, setCurrentOffset] = useState(0);
  const [waveformPeaks, setWaveformPeaks] = useState<number[]>([]);
  const [seekReq, setSeekReq] = useState<{ time: number; seq: number } | null>(null);
  const [offsetSeekReq, setOffsetSeekReq] = useState<{ offset: number; nonce: number } | null>(null);
  const [inspectorSyncNonce, setInspectorSyncNonce] = useState(0);
  const [reanalyzing, setReanalyzing] = useState(false);

  // Batch selection & clip deletion state
  const [selectedBatchIds, setSelectedBatchIds] = useState<string[]>([]);
  const [batchRendering, setBatchRendering] = useState(false);
  const [batchCaptioning, setBatchCaptioning] = useState(false);
  const [batchDeletingRenders, setBatchDeletingRenders] = useState(false);
  const [deletingClipId, setDeletingClipId] = useState<string | null>(null);

  const isApplyingHistoryRef = useRef(false);
  const lastHistoryPushAtRef = useRef(0);
  const projectRef = useRef(project);
  projectRef.current = project;

  useEffect(() => {
    if (!project.clips.some((c) => c.id === selectedClipId)) {
      setSelectedClipId(project.clips[0]?.id ?? null);
    }
  }, [project.id, project.clips, selectedClipId]);

  useEffect(() => {
    setSelectedBatchIds((prev) => prev.filter((id) => project.clips.some((c) => c.id === id)));
  }, [project.id, project.clips]);

  const activeClip = project.clips.find((c) => c.id === selectedClipId) ?? project.clips[0] ?? null;

  const activeClipSnapshot = useMemo(
    () => (activeClip ? toClipSnapshot(activeClip) : null),
    [activeClip],
  );

  const clipHistory = useClipHistory<ClipSnapshot>(activeClip?.id ?? null, activeClipSnapshot);

  const handleClipMutated = useCallback(
    (updatedClip: ClipItem) => {
      const curProj = projectRef.current;
      const existing = curProj.clips.find((c) => c.id === updatedClip.id);
      if (existing && activeClip && updatedClip.id === activeClip.id && !isApplyingHistoryRef.current) {
        const prevSnap = toClipSnapshot(existing);
        const nextSnap = toClipSnapshot(updatedClip);
        if (!snapshotsEqual(prevSnap, nextSnap)) {
          const now = Date.now();
          if (now - lastHistoryPushAtRef.current > 500) {
            clipHistory.pushSnapshot(prevSnap);
            lastHistoryPushAtRef.current = now;
          }
        }
      }
      const nextClips = curProj.clips.map((c) => (c.id === updatedClip.id ? updatedClip : c));
      onProjectUpdate({ ...curProj, clips: nextClips });
    },
    [activeClip, clipHistory, onProjectUpdate],
  );

  const applyHistorySnapshot = useCallback(
    async (restored: ClipSnapshot, mode: "undo" | "redo") => {
      if (!activeClip) return;
      const prevClip = activeClip;
      const restoredClip: ClipItem = {
        ...prevClip,
        style: restored.style,
        hook_text: restored.hook_text,
        hook_subtext: restored.hook_subtext,
        start_time: restored.start_time,
        end_time: restored.end_time,
        broll_cues: restored.broll_cues,
        camera_shots: restored.camera_shots ?? prevClip.camera_shots,
        excluded_word_ranges: restored.excluded_word_ranges ?? [],
      };

      isApplyingHistoryRef.current = true;
      try {
        const curProj = projectRef.current;
        const nextClips = curProj.clips.map((c) => (c.id === restoredClip.id ? restoredClip : c));
        onProjectUpdate({ ...curProj, clips: nextClips });
        setInspectorSyncNonce((n) => n + 1);
      } finally {
        isApplyingHistoryRef.current = false;
      }

      try {
        let serverClip = await api.updateClip(project.id, prevClip.id, {
          style: restored.style,
          hook_text: restored.hook_text,
          hook_subtext: restored.hook_subtext,
          start_time: restored.start_time,
          end_time: restored.end_time,
          broll_cues: restored.broll_cues,
          excluded_word_ranges: restored.excluded_word_ranges ?? [],
          camera_shots: restored.camera_shots,
        });

        const wordCutsChanged =
          JSON.stringify(prevClip.excluded_word_ranges ?? []) !==
          JSON.stringify(restored.excluded_word_ranges ?? []);
        if (wordCutsChanged) {
          serverClip = await api.updateWordCuts(
            project.id,
            prevClip.id,
            restored.excluded_word_ranges ?? [],
            restored.style.auto_remove_fillers,
          );
        }

        const shotsChanged =
          JSON.stringify(prevClip.camera_shots ?? []) !== JSON.stringify(restored.camera_shots ?? []);
        if (shotsChanged && restored.camera_shots && restored.camera_shots.length > 0) {
          serverClip = await api.overrideClipShots(project.id, prevClip.id, restored.camera_shots);
        }

        isApplyingHistoryRef.current = true;
        try {
          const curProj = projectRef.current;
          onProjectUpdate({
            ...curProj,
            clips: curProj.clips.map((c) => (c.id === serverClip.id ? serverClip : c)),
          });
          setInspectorSyncNonce((n) => n + 1);
        } finally {
          isApplyingHistoryRef.current = false;
        }
        onToast(mode === "undo" ? "Perubahan dibatalkan (Undo)." : "Perubahan dikembalikan (Redo).");
      } catch (err) {
        onToast(err instanceof Error ? err.message : "Gagal menyinkronkan riwayat klip.", true);
      }
    },
    [activeClip, onProjectUpdate, onToast, project.id],
  );

  const handleUndo = useCallback(() => {
    if (!activeClip) return;
    const restored = clipHistory.undo(toClipSnapshot(activeClip));
    if (restored) {
      void applyHistorySnapshot(restored, "undo");
    }
  }, [activeClip, clipHistory, applyHistorySnapshot]);

  const handleRedo = useCallback(() => {
    if (!activeClip) return;
    const restored = clipHistory.redo(toClipSnapshot(activeClip));
    if (restored) {
      void applyHistorySnapshot(restored, "redo");
    }
  }, [activeClip, clipHistory, applyHistorySnapshot]);

  useUndoRedoShortcut(
    handleUndo,
    handleRedo,
    Boolean(activeClip) && !showClipSearch && !showStitch && !showRepurpose,
  );

  const handleTimelineSeek = useCallback((offset: number) => {
    setCurrentOffset(offset);
    setOffsetSeekReq({ offset, nonce: Date.now() });
  }, []);

  const handleTimelineUpdateHookDuration = useCallback(
    async (newDuration: number) => {
      if (!activeClip) return;
      const nextStyle: ClipStyle = { ...activeClip.style, hook_duration: newDuration };
      const optimistic: ClipItem = { ...activeClip, style: nextStyle };
      handleClipMutated(optimistic);
      setInspectorSyncNonce((n) => n + 1);
      try {
        const updated = await api.updateClip(project.id, activeClip.id, { style: nextStyle });
        isApplyingHistoryRef.current = true;
        try {
          const curProj = projectRef.current;
          onProjectUpdate({
            ...curProj,
            clips: curProj.clips.map((c) => (c.id === updated.id ? updated : c)),
          });
        } finally {
          isApplyingHistoryRef.current = false;
        }
      } catch (err) {
        onToast(err instanceof Error ? err.message : "Gagal menyimpan durasi hook.", true);
      }
    },
    [activeClip, handleClipMutated, onProjectUpdate, onToast, project.id],
  );

  const handleTimelineUpdateBrollRange = useCallback(
    async (cueId: string, startOffset: number, endOffset: number) => {
      if (!activeClip) return;
      const nextCues = activeClip.broll_cues.map((cue) =>
        cue.id === cueId ? { ...cue, start_offset: startOffset, end_offset: endOffset } : cue,
      );
      handleClipMutated({ ...activeClip, broll_cues: nextCues });
      setInspectorSyncNonce((n) => n + 1);
      try {
        const updated = await api.updateClip(project.id, activeClip.id, { broll_cues: nextCues });
        isApplyingHistoryRef.current = true;
        try {
          const curProj = projectRef.current;
          onProjectUpdate({
            ...curProj,
            clips: curProj.clips.map((c) => (c.id === updated.id ? updated : c)),
          });
        } finally {
          isApplyingHistoryRef.current = false;
        }
      } catch (err) {
        onToast(err instanceof Error ? err.message : "Gagal mengubah posisi B-Roll.", true);
      }
    },
    [activeClip, handleClipMutated, onProjectUpdate, onToast, project.id],
  );

  const handleTimelineCycleCameraShot = useCallback(
    async (shotIndex: number) => {
      if (!activeClip || !activeClip.camera_shots?.[shotIndex]) return;
      const nextShots = activeClip.camera_shots.map((shot, idx) =>
        idx === shotIndex ? cycleShotMode(shot) : shot,
      );
      handleClipMutated({ ...activeClip, camera_shots: nextShots });
      setInspectorSyncNonce((n) => n + 1);
      try {
        const updated = await api.overrideClipShots(project.id, activeClip.id, nextShots);
        isApplyingHistoryRef.current = true;
        try {
          const curProj = projectRef.current;
          onProjectUpdate({
            ...curProj,
            clips: curProj.clips.map((c) => (c.id === updated.id ? updated : c)),
          });
        } finally {
          isApplyingHistoryRef.current = false;
        }
        onToast(`Shot #${shotIndex + 1} diubah ke ${nextShots[shotIndex].label}.`);
      } catch (err) {
        onToast(err instanceof Error ? err.message : "Gagal mengganti mode kamera shot.", true);
      }
    },
    [activeClip, handleClipMutated, onProjectUpdate, onToast, project.id],
  );

  const handleTimelineRemoveWordCut = useCallback(
    async (cutIndex: number) => {
      if (!activeClip) return;
      const currentCuts = activeClip.excluded_word_ranges ?? [];
      if (cutIndex < 0 || cutIndex >= currentCuts.length) return;
      const nextCuts = currentCuts.filter((_, idx) => idx !== cutIndex);
      handleClipMutated({ ...activeClip, excluded_word_ranges: nextCuts });
      try {
        const updated = await api.updateWordCuts(project.id, activeClip.id, nextCuts);
        isApplyingHistoryRef.current = true;
        try {
          const curProj = projectRef.current;
          onProjectUpdate({
            ...curProj,
            clips: curProj.clips.map((c) => (c.id === updated.id ? updated : c)),
          });
        } finally {
          isApplyingHistoryRef.current = false;
        }
        onToast("Potongan kata dibatalkan.");
      } catch (err) {
        onToast(err instanceof Error ? err.message : "Gagal membatalkan potongan kata.", true);
      }
    },
    [activeClip, handleClipMutated, onProjectUpdate, onToast, project.id],
  );

  const handleReDiarize = async () => {
    setReDiarizing(true);
    try {
      const updatedProject = await api.reDiarizeProject(project.id);
      onProjectUpdate(updatedProject);
      onToast("Identifikasi pembicara diperbarui dengan mesin Voiceprint 128-dim.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menjalankan Re-Diarize pembicara.", true);
    } finally {
      setReDiarizing(false);
    }
  };

  const handleBackupProjectArchive = () => {
    const url = api.getProjectArchiveExportUrl(project.id);
    const safeStem = (project.title || project.id).replace(/[^a-zA-Z0-9_-]+/g, "_").slice(0, 60);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${safeStem || "klipdesk_project"}.klipdesk`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    onToast("Mengunduh backup arsip proyek (.klipdesk)...");
  };

  const handleTranscriptUpdated = (updatedSeg: TranscriptSegment) => {
    const nextTranscript = project.transcript.map((seg) => (seg.id === updatedSeg.id ? updatedSeg : seg));
    onProjectUpdate({ ...project, transcript: nextTranscript });
  };

  const handleManualClipCreated = (createdClip: ClipItem) => {
    onProjectUpdate({ ...project, clips: [...project.clips, createdClip] });
    setSelectedClipId(createdClip.id);
  };

  const handleDeleteClip = async (clip: ClipItem) => {
    if (!window.confirm(`Hapus klip "${clip.title}" dari proyek ini?`)) return;
    setDeletingClipId(clip.id);
    try {
      await api.deleteClip(project.id, clip.id);
      const remaining = project.clips.filter((c) => c.id !== clip.id);
      onProjectUpdate({ ...project, clips: remaining });
      setSelectedBatchIds((prev) => prev.filter((id) => id !== clip.id));
      if (selectedClipId === clip.id) {
        setSelectedClipId(remaining[0]?.id ?? null);
      }
      onToast(`Klip "${clip.title}" dihapus.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus klip.", true);
    } finally {
      setDeletingClipId(null);
    }
  };

  const toggleBatchClip = (clipId: string) => {
    setSelectedBatchIds((prev) =>
      prev.includes(clipId) ? prev.filter((id) => id !== clipId) : [...prev, clipId],
    );
  };

  const allSelected = project.clips.length > 0 && selectedBatchIds.length === project.clips.length;

  const handleToggleSelectAll = () => {
    if (allSelected) {
      setSelectedBatchIds([]);
    } else {
      setSelectedBatchIds(project.clips.map((c) => c.id));
    }
  };

  const handleBatchRender = async () => {
    if (selectedBatchIds.length === 0) return;
    setBatchRendering(true);
    try {
      const res = await api.batchRender(project.id, selectedBatchIds);
      onToast(`Batch render dimulai untuk ${res.count} klip terpilih.`);
      onRefreshProject();
      window.setTimeout(() => onRefreshProject(), 600);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai batch render.", true);
    } finally {
      setBatchRendering(false);
    }
  };

  const handleBatchCaptions = async () => {
    if (selectedBatchIds.length === 0) return;
    setBatchCaptioning(true);
    try {
      const res = await api.batchCaptions(project.id, selectedBatchIds);
      onToast(`Pembuatan caption AI dimulai untuk ${res.count} klip terpilih.`);
      onRefreshProject();
      window.setTimeout(() => onRefreshProject(), 3500);
      window.setTimeout(() => onRefreshProject(), 8500);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai batch caption AI.", true);
    } finally {
      setBatchCaptioning(false);
    }
  };

  const handleBatchDeleteRenders = async () => {
    if (selectedBatchIds.length === 0) return;
    if (
      !window.confirm(
        `Hapus semua file hasil render untuk ${selectedBatchIds.length} klip terpilih? Video sumber dan pengaturan klip tetap aman.`,
      )
    ) {
      return;
    }
    setBatchDeletingRenders(true);
    try {
      const res = await api.batchDeleteClipRenders(project.id, selectedBatchIds);
      onProjectUpdate(res.project);
      const freedText = formatBytes(res.freed_bytes);
      onToast(
        res.removed_files > 0
          ? `Berhasil menghapus ${res.removed_files} file render (${freedText} dibebaskan).`
          : "Tidak ada file hasil render pada klip terpilih.",
      );
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal menghapus hasil render batch.", true);
    } finally {
      setBatchDeletingRenders(false);
    }
  };

  const handleReanalyze = async (targetClips: number, customAngle: string) => {
    setReanalyzing(true);
    try {
      await api.reanalyzeProject(project.id, targetClips, customAngle);
      onToast("Analisis ulang AI dimulai...");
      onRefreshProject();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memulai analisis ulang.", true);
    } finally {
      setReanalyzing(false);
    }
  };

  // Pipeline in-progress monitor
  if (project.status !== "ready") {
    const stages: Array<{ key: Project["status"]; label: string }> = [
      { key: "downloading", label: "1. Ingest Video" },
      { key: "transcribing", label: "2. Whisper Lokal" },
      { key: "analyzing", label: "3. Analisis AI" },
      { key: "ready", label: "4. Siap di Studio" },
    ];
    const order = ["queued", "downloading", "transcribing", "analyzing", "ready"];
    const curIdx = order.indexOf(project.status);

    return (
      <section className="pipeline-monitor" aria-label="Status pemrosesan video">
        <div className="panel-header-row">
          <div>
            <h1 style={{ margin: "0 0 6px", fontSize: 20 }}>{project.title}</h1>
            <span className="field-hint">{project.stage_message}</span>
          </div>
          <span className="mono" style={{ fontSize: 16, fontWeight: 700, color: "var(--accent)" }}>
            {project.progress}%
          </span>
        </div>

        <div className="progress-track">
          <div className="progress-fill" style={{ width: `${Math.max(4, project.progress)}%` }} />
        </div>

        <div className="stage-pills">
          {stages.map((st) => {
            const idx = order.indexOf(st.key);
            const cls =
              project.status === "error"
                ? ""
                : idx < curIdx
                  ? "done"
                  : idx === curIdx
                    ? "active"
                    : "";
            return (
              <div key={st.key} className={`stage-cell ${cls}`}>
                {st.label}
              </div>
            );
          })}
        </div>

        {project.status === "error" && (
          <div className="banner-notice banner-error" role="alert">
            <span>{project.error || "Pipeline gagal dijalankan."}</span>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={async () => {
                  try {
                    await api.retryProject(project.id);
                    onToast("Mengulang proses pipeline...");
                    onRefreshProject();
                  } catch (err) {
                    onToast(err instanceof Error ? err.message : "Gagal mengulang pipeline.", true);
                  }
                }}
              >
                Coba Ulang
              </button>
              <button type="button" className="btn btn-sm" onClick={onOpenSettings}>
                Periksa Settings
              </button>
            </div>
          </div>
        )}
      </section>
    );
  }

  return (
    <>
      <header className="studio-header">
        <div className="studio-title-block">
          <h1>{project.title}</h1>
          <div className="studio-meta-line">
            <span className="mono">{formatDurationShort(project.duration)}</span>
            {project.width > 0 && (
              <span className="mono">
                {project.width}x{project.height}
              </span>
            )}
            {project.language && <span>Bahasa: {project.language.toUpperCase()}</span>}
            <span>{project.clips.length} kandidat klip</span>
          </div>
        </div>

        <div className="studio-header-actions">
          <div className="studio-toolbar-group" role="toolbar" aria-label="Aksi Studio Pro">
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowClipSearch(true)}
              title="Cari momen spesifik dari transkrip memakai prompt AI"
            >
              Cari Momen AI
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowStitch(true)}
              title="Gabungkan beberapa segmen podcast menjadi 1 klip utuh"
            >
              Gabung Klip
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setShowRepurpose(true)}
              title="Buat YouTube Chapters, Thread X, Carousel, Show Notes & Newsletter"
            >
              Repurpose
            </button>
            {onOpenCalendarForClip && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onOpenCalendarForClip(project.id, activeClip?.id ?? "")}
                disabled={!activeClip}
                title="Jadwalkan klip aktif ke Kalender Publish"
              >
                Jadwalkan
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => void handleReDiarize()}
              disabled={reDiarizing}
              title="Identifikasi ulang pembicara menggunakan Voiceprint 128-dim"
            >
              {reDiarizing ? "Re-Diarize..." : "Re-Diarize"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              onClick={handleBackupProjectArchive}
              title="Unduh paket backup lengkap proyek (.klipdesk) untuk dipindahkan ke perangkat lain"
            >
              Backup .klipdesk
            </button>
          </div>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setShowContextDrawer((v) => !v)}
            aria-expanded={showContextDrawer}
          >
            {showContextDrawer ? "Sembunyikan Konteks & Transkrip" : "Tampilkan Konteks & Transkrip"}
          </button>
        </div>
      </header>

      {project.error && (
        <div className="banner-notice banner-error" role="alert">
          <span>{project.error}</span>
          <button type="button" className="btn btn-sm" onClick={onOpenSettings}>
            Cek API Key
          </button>
        </div>
      )}

      {showContextDrawer && (
        <ContextBriefDrawer
          projectId={project.id}
          projectDuration={project.duration}
          brief={project.context_brief}
          transcript={project.transcript}
          analyzing={reanalyzing}
          onSeekVideo={(sec) => setSeekReq({ time: sec, seq: Date.now() })}
          onReanalyze={handleReanalyze}
          onTranscriptUpdated={handleTranscriptUpdated}
          onClipCreated={handleManualClipCreated}
          onToast={onToast}
        />
      )}

      {project.clips.length === 0 ? (
        <section className="ingest-card" style={{ maxWidth: 680 }}>
          <h2 className="panel-heading">Transkrip sudah siap, klip viral belum dianalisis</h2>
          <p className="context-text">
            Audio sudah ditranskrip oleh Whisper lokal ({project.transcript.length} segmen). Masukkan API key Gemini,
            OpenAI, atau Claude di Settings, atau buka panel Konteks & Transkrip untuk membuat klip manual.
          </p>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
            <button type="button" className="btn btn-primary" onClick={onOpenSettings}>
              Buka Pengaturan API Key
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => handleReanalyze(5, "")}
              disabled={reanalyzing}
            >
              {reanalyzing ? "Menganalisis..." : "Jalankan Analisis Sekarang"}
            </button>
            <button type="button" className="btn" onClick={() => setShowContextDrawer(true)}>
              + Buat Klip Manual dari Transkrip
            </button>
          </div>
        </section>
      ) : (
        <div className="studio-grid">
          {/* Left: Ranked Viral Clips */}
          <section className="clip-queue" aria-label="Daftar kandidat klip viral">
            <div className="panel-header-row">
              <h2 className="panel-heading">Ranking Klip Viral</h2>
              <span className="field-hint mono">Top {project.clips.length}</span>
            </div>

            <div className="batch-bar">
              <div className="batch-bar-top">
                <button
                  type="button"
                  className="btn btn-ghost btn-xs"
                  onClick={handleToggleSelectAll}
                >
                  {allSelected ? "Batal Pilih" : "Pilih Semua"}
                </button>
                <span className="field-hint mono">
                  {selectedBatchIds.length > 0 ? `${selectedBatchIds.length} dipilih` : "Batch"}
                </span>
              </div>

              {selectedBatchIds.length > 0 && (
                <div className="batch-actions-row">
                  <button
                    type="button"
                    className="btn btn-primary btn-xs"
                    onClick={() => void handleBatchRender()}
                    disabled={batchRendering || batchDeletingRenders}
                  >
                    {batchRendering ? "Merender..." : "Render Terpilih"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-xs"
                    onClick={() => void handleBatchCaptions()}
                    disabled={batchCaptioning || batchDeletingRenders}
                  >
                    {batchCaptioning ? "Membuat..." : "Caption AI Terpilih"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-xs"
                    onClick={() => void handleBatchDeleteRenders()}
                    disabled={
                      selectedBatchIds.length === 0 ||
                      batchDeletingRenders ||
                      batchRendering ||
                      batchCaptioning
                    }
                  >
                    {batchDeletingRenders ? "Menghapus..." : "Hapus Render"}
                  </button>
                </div>
              )}
            </div>

            {project.clips.map((clip, idx) => {
              const isSelected = activeClip?.id === clip.id;
              const isBatchChecked = selectedBatchIds.includes(clip.id);
              const dur = Math.max(1, clip.end_time - clip.start_time);
              const readyBroll = clip.broll_cues.filter((b) => b.status === "ready").length;
              return (
                <div key={clip.id} className={`clip-card ${isSelected ? "active" : ""}`}>
                  <div className="clip-card-top">
                    <div className="clip-card-top-left">
                      <input
                        type="checkbox"
                        className="clip-batch-checkbox"
                        checked={isBatchChecked}
                        onChange={() => toggleBatchClip(clip.id)}
                        aria-label={`Pilih klip ${clip.title} untuk aksi batch`}
                      />
                      <span className="mono" style={{ fontSize: 11.5, color: "var(--ink-muted)" }}>
                        #{idx + 1} ({formatTimecode(clip.start_time)})
                      </span>
                    </div>
                    <div className="clip-card-top-right">
                      <span className={`score-readout ${clip.viral_score >= 85 ? "high" : ""}`}>
                        {clip.viral_score}
                      </span>
                      <button
                        type="button"
                        className="clip-delete-btn"
                        aria-label={`Hapus klip ${clip.title}`}
                        title="Hapus klip ini"
                        disabled={deletingClipId === clip.id}
                        onClick={() => void handleDeleteClip(clip)}
                      >
                        ×
                      </button>
                    </div>
                  </div>

                  <button
                    type="button"
                    className="clip-card-body-btn"
                    onClick={() => setSelectedClipId(clip.id)}
                    aria-current={isSelected ? "true" : undefined}
                  >
                    <div className="clip-card-title">{clip.title}</div>
                    {clip.hook_text && <div className="clip-card-hook">Hook: {clip.hook_text}</div>}
                    <div className="clip-card-foot">
                      <span className="mono">{formatDurationShort(dur)}</span>
                      <span>
                        B-Roll {readyBroll}/{clip.broll_cues.length}
                      </span>
                      {clip.render_status === "rendering" ? (
                        <span style={{ color: "var(--accent)", fontWeight: 700 }}>
                          Render {clip.render_progress}%
                        </span>
                      ) : clip.render_status === "ready" ? (
                        <span style={{ color: "var(--status-ready)", fontWeight: 700 }}>MP4 Siap</span>
                      ) : null}
                    </div>
                  </button>
                </div>
              );
            })}
          </section>

          {/* Center: Broadcast Preview Monitor + Mini Multitrack Timeline */}
          {activeClip && (
            <MonitorPreview
              project={project}
              clip={activeClip}
              seekRequest={seekReq}
              offsetSeekRequest={offsetSeekReq}
              onPlayheadChange={setPlayheadAbs}
              onOffsetChange={setCurrentOffset}
              onWaveformLoaded={setWaveformPeaks}
              onWatermarkPositionChange={(posX, posY) => {
                const prevWm = activeClip.style.watermark || {
                  enabled: true,
                  mode: "text" as const,
                  text: "",
                  logo_filename: null,
                  pos_x: posX,
                  pos_y: posY,
                  scale: 0.16,
                  opacity: 0.8,
                  text_color: "#F3F1EC",
                  layout: "horizontal" as const,
                };
                handleClipMutated({
                  ...activeClip,
                  style: {
                    ...activeClip.style,
                    watermark: { ...prevWm, pos_x: posX, pos_y: posY },
                  },
                });
              }}
              onClipMutated={handleClipMutated}
              onToast={onToast}
              timelineSlot={
                <MultitrackTimeline
                  clip={activeClip}
                  currentOffset={currentOffset}
                  duration={Math.max(0.5, activeClip.end_time - activeClip.start_time)}
                  waveformPeaks={waveformPeaks}
                  onSeek={handleTimelineSeek}
                  onUpdateHookDuration={(dur) => void handleTimelineUpdateHookDuration(dur)}
                  onUpdateBrollRange={(cueId, s, e) => void handleTimelineUpdateBrollRange(cueId, s, e)}
                  onCycleCameraShot={(idx) => void handleTimelineCycleCameraShot(idx)}
                  onRemoveWordCut={(idx) => void handleTimelineRemoveWordCut(idx)}
                  canUndo={clipHistory.canUndo}
                  canRedo={clipHistory.canRedo}
                  onUndo={handleUndo}
                  onRedo={handleRedo}
                />
              }
            />
          )}

          {/* Right: Hook, AI B-Roll, Camera, Watermark & Export Inspector */}
          {activeClip && (
            <ClipInspector
              project={project}
              clip={activeClip}
              currentPlayheadAbs={playheadAbs}
              externalSyncNonce={inspectorSyncNonce}
              onClipMutated={handleClipMutated}
              onProjectReplaced={onProjectUpdate}
              onRefreshProject={onRefreshProject}
              onScheduleClip={
                onOpenCalendarForClip ? (clipId) => onOpenCalendarForClip(project.id, clipId) : undefined
              }
              onToast={onToast}
            />
          )}
        </div>
      )}

      <ClipSearchModal
        open={showClipSearch}
        projectId={project.id}
        projectTitle={project.title}
        onClose={() => setShowClipSearch(false)}
        onAddClip={handleManualClipCreated}
        onSeekTo={(sec) => setSeekReq({ time: sec, seq: Date.now() })}
        onToast={onToast}
      />

      <StitchModal
        open={showStitch}
        project={project}
        onClose={() => setShowStitch(false)}
        onCreated={handleManualClipCreated}
        onToast={onToast}
      />

      <RepurposeModal
        open={showRepurpose}
        projectId={project.id}
        projectTitle={project.title}
        initialKit={project.repurpose_kit ?? null}
        onClose={() => setShowRepurpose(false)}
        onKitUpdated={(kit: RepurposeKit) => onProjectUpdate({ ...project, repurpose_kit: kit })}
        onSeekTo={(sec) => setSeekReq({ time: sec, seq: Date.now() })}
        onToast={onToast}
      />
    </>
  );
}

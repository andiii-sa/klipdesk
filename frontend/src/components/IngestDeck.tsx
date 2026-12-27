import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { AppSettings, DesktopPickedFile, Project } from "../types";

interface IngestDeckProps {
  settings: AppSettings | null;
  pickTriggerSeq?: number;
  onOpenSettings: () => void;
  onProjectCreated: (project: Project) => void;
}

export function IngestDeck({ settings, pickTriggerSeq = 0, onOpenSettings, onProjectCreated }: IngestDeckProps) {
  const [mode, setMode] = useState<"youtube" | "upload">("youtube");
  const [url, setUrl] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [desktopFile, setDesktopFile] = useState<DesktopPickedFile | null>(null);
  const [targetClips, setTargetClips] = useState(5);
  const [dragging, setDragging] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const isDesktop = Boolean(window.klipdeskDesktop?.isDesktop);

  const handleChooseFile = async () => {
    if (isDesktop && window.klipdeskDesktop) {
      const picked = await window.klipdeskDesktop.pickVideoFile();
      if (picked) {
        setMode("upload");
        setDesktopFile(picked);
        setFile(null);
        setError(null);
      }
      return;
    }
    fileInputRef.current?.click();
  };

  useEffect(() => {
    if (pickTriggerSeq > 0) {
      void handleChooseFile();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pickTriggerSeq]);

  const hasActiveLlmKey = settings
    ? (settings.llm_provider === "antigravity_cli" && settings.has_agy_cli) ||
      (settings.llm_provider === "gemini" && settings.has_gemini_key) ||
      (settings.llm_provider === "openai" && settings.has_openai_key) ||
      (settings.llm_provider === "anthropic" && settings.has_anthropic_key)
    : false;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (mode === "youtube") {
      if (!url.trim()) {
        setError("Tempel tautan YouTube terlebih dahulu.");
        return;
      }
      setSubmitting(true);
      try {
        const proj = await api.ingestYouTube(url.trim(), targetClips);
        setUrl("");
        onProjectCreated(proj);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Gagal memproses tautan YouTube.");
      } finally {
        setSubmitting(false);
      }
      return;
    }

    if (!file && !desktopFile) {
      setError("Pilih atau seret file video dari komputer Anda.");
      return;
    }
    setSubmitting(true);
    try {
      const proj = desktopFile
        ? await api.ingestLocalPath(desktopFile.path, targetClips)
        : await api.ingestUpload(file!, targetClips);
      setFile(null);
      setDesktopFile(null);
      onProjectCreated(proj);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Gagal mengunggah file video.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    const dropped = e.dataTransfer.files?.[0];
    if (dropped) {
      setFile(dropped);
      setDesktopFile(null);
      setError(null);
    }
  };

  return (
    <section className="ingest-deck" aria-labelledby="ingest-heading">
      <div className="ingest-heading">
        <h1 id="ingest-heading">Ubah video panjang jadi klip pendek siap tayang</h1>
        <p>
          Masukkan tautan YouTube atau file video lokal. Whisper lokal mentranskrip audio per kata, lalu AI membaca
          konteks penuh untuk memilih klip berpotensi viral lengkap dengan hook pembuka dan ide B-roll visual.
        </p>
      </div>

      {settings && !hasActiveLlmKey && (
        <div className="banner-notice" role="status">
          <span>
            API key untuk provider aktif (<strong>{settings.llm_provider}</strong>) belum diisi. Whisper lokal tetap
            bisa mentranskrip, tetapi analisis klip viral dan B-roll butuh API key.
          </span>
          <button type="button" className="btn btn-sm" onClick={onOpenSettings}>
            Isi API Key
          </button>
        </div>
      )}

      <form className="ingest-card" onSubmit={handleSubmit}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <div className="segmented-control" role="tablist" aria-label="Sumber video">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "youtube"}
              className={`segmented-btn ${mode === "youtube" ? "active" : ""}`}
              onClick={() => {
                setMode("youtube");
                setError(null);
              }}
            >
              Tautan YouTube
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "upload"}
              className={`segmented-btn ${mode === "upload" ? "active" : ""}`}
              onClick={() => {
                setMode("upload");
                setError(null);
              }}
            >
              File Video Lokal
            </button>
          </div>
          {settings && (
            <span className="field-hint mono">
              Whisper: {settings.whisper_model} | LLM: {settings.llm_provider}
            </span>
          )}
        </div>

        {mode === "youtube" ? (
          <div className="field-group">
            <label className="field-label" htmlFor="youtube-url-input">
              URL Video YouTube
            </label>
            <input
              id="youtube-url-input"
              type="url"
              className="text-input"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://www.youtube.com/watch?v=..."
              disabled={submitting}
            />
            <span className="field-hint">
              Diunduh lokal hingga 1080p MP4 memakai yt-dlp. Video podcast, wawancara, atau edukasi bekerja paling optimal.
            </span>
          </div>
        ) : (
          <div className="field-group">
            <label className="field-label" htmlFor="local-video-input">
              File Video (MP4, MOV, MKV, WebM)
            </label>
            <div
              className={`upload-dropzone ${dragging ? "dragging" : ""}`}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={handleDrop}
            >
              <input
                ref={fileInputRef}
                id="local-video-input"
                type="file"
                accept="video/*,.mp4,.mov,.mkv,.webm"
                style={{ display: "none" }}
                onChange={(e) => {
                  const chosen = e.target.files?.[0] || null;
                  setFile(chosen);
                  setError(null);
                }}
              />
              {desktopFile || file ? (
                <>
                  <strong>{desktopFile ? desktopFile.name : file!.name}</strong>
                  <span className="field-hint mono">
                    {(((desktopFile ? desktopFile.size : file!.size) || 0) / (1024 * 1024)).toFixed(1)} MB
                    {desktopFile ? " (akses disk lokal langsung)" : ""}
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => void handleChooseFile()}
                    disabled={submitting}
                  >
                    Ganti File
                  </button>
                </>
              ) : (
                <>
                  <strong>Seret file video ke sini</strong>
                  <span className="field-hint">
                    {isDesktop
                      ? "Atau buka lewat dialog Finder macOS (langsung diproses tanpa upload ulang)."
                      : "Atau pilih langsung dari folder lokal di Mac Anda."}
                  </span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => void handleChooseFile()}
                    disabled={submitting}
                  >
                    {isDesktop ? "Pilih dari Finder" : "Pilih File Video"}
                  </button>
                </>
              )}
            </div>
          </div>
        )}

        {error && (
          <div className="banner-notice banner-error" role="alert">
            <span>{error}</span>
          </div>
        )}

        <div className="ingest-footer">
          <div className="field-group" style={{ minWidth: 180 }}>
            <label className="field-label" htmlFor="target-clips-select">
              Jumlah Kandidat Klip
            </label>
            <select
              id="target-clips-select"
              className="select-input"
              value={targetClips}
              onChange={(e) => setTargetClips(Number(e.target.value))}
              disabled={submitting}
            >
              <option value={3}>3 klip terbaik</option>
              <option value={5}>5 klip terbaik</option>
              <option value={8}>8 klip terbaik</option>
              <option value={10}>10 klip terbaik</option>
            </select>
          </div>

          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting
              ? "Memulai Pipeline..."
              : mode === "youtube"
                ? "Unduh & Analisis Video"
                : "Unggah & Analisis Video"}
          </button>
        </div>

        <div className="pipeline-preview-row" aria-label="Tahapan pemrosesan otomatis">
          <div className="pipeline-step-note">
            <strong>1. Ingest Lokal</strong>
            <span>Unduh YouTube atau salin file ke workspace lokal</span>
          </div>
          <div className="pipeline-step-note">
            <strong>2. Whisper Lokal</strong>
            <span>Transkrip otomatis + timestamp per kata untuk subtitle</span>
          </div>
          <div className="pipeline-step-note">
            <strong>3. Konteks & Viral</strong>
            <span>AI menilai skor viral, hook 3 detik, dan cue B-roll</span>
          </div>
          <div className="pipeline-step-note">
            <strong>4. Render FFmpeg</strong>
            <span>Crop 9:16, B-roll Ken Burns, hook, dan caption MP4</span>
          </div>
        </div>
      </form>
    </section>
  );
}

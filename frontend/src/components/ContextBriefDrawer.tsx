import { useMemo, useState } from "react";
import { api, formatTimecode } from "../api/client";
import type { ClipItem, ContextBrief, TranscriptSegment } from "../types";

interface ContextBriefDrawerProps {
  projectId: string;
  projectDuration: number;
  brief: ContextBrief | null;
  transcript: TranscriptSegment[];
  analyzing: boolean;
  onSeekVideo: (seconds: number) => void;
  onReanalyze: (targetClips: number, customAngle: string) => void;
  onTranscriptUpdated: (updated: TranscriptSegment) => void;
  onClipCreated: (created: ClipItem) => void;
  onToast: (msg: string, isError?: boolean) => void;
}

export function ContextBriefDrawer({
  projectId,
  projectDuration,
  brief,
  transcript,
  analyzing,
  onSeekVideo,
  onReanalyze,
  onTranscriptUpdated,
  onClipCreated,
  onToast,
}: ContextBriefDrawerProps) {
  const [query, setQuery] = useState("");
  const [customAngle, setCustomAngle] = useState("");
  const [targetClips, setTargetClips] = useState(5);

  // Inline transcript segment edit state
  const [editingSegId, setEditingSegId] = useState<number | null>(null);
  const [editingText, setEditingText] = useState("");
  const [savingSegId, setSavingSegId] = useState<number | null>(null);

  // Manual clip creation state
  const [showManualForm, setShowManualForm] = useState(false);
  const [manualTitle, setManualTitle] = useState("");
  const [manualStart, setManualStart] = useState(0);
  const [manualEnd, setManualEnd] = useState(Math.min(30, Math.max(5, Math.round(projectDuration || 30))));
  const [manualHookText, setManualHookText] = useState("");
  const [manualHookSubtext, setManualHookSubtext] = useState("");
  const [creatingClip, setCreatingClip] = useState(false);

  const filteredTranscript = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return transcript;
    return transcript.filter((seg) => seg.text.toLowerCase().includes(q));
  }, [transcript, query]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onReanalyze(targetClips, customAngle.trim());
  };

  const handleStartEditSeg = (seg: TranscriptSegment) => {
    setEditingSegId(seg.id);
    setEditingText(seg.text);
  };

  const handleSaveSeg = async (segId: number) => {
    const trimmed = editingText.trim();
    if (!trimmed) {
      onToast("Teks transkrip tidak boleh kosong.", true);
      return;
    }
    setSavingSegId(segId);
    try {
      const updated = await api.updateTranscriptSegment(projectId, segId, trimmed);
      onTranscriptUpdated(updated);
      setEditingSegId(null);
      onToast("Segmen transkrip diperbarui untuk subtitle.");
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal memperbarui transkrip.", true);
    } finally {
      setSavingSegId(null);
    }
  };

  const handlePickStart = (seg: TranscriptSegment) => {
    const nextStart = Number(seg.start.toFixed(2));
    setManualStart(nextStart);
    if (manualEnd <= nextStart + 1) {
      const fallbackEnd = Math.min(projectDuration || seg.end + 20, Math.max(seg.end, nextStart + 20));
      setManualEnd(Number(fallbackEnd.toFixed(2)));
    }
    setShowManualForm(true);
    onSeekVideo(seg.start);
  };

  const handlePickEnd = (seg: TranscriptSegment) => {
    const nextEnd = Number(seg.end.toFixed(2));
    setManualEnd(nextEnd);
    if (manualStart >= nextEnd - 1) {
      setManualStart(Number(Math.max(0, seg.start).toFixed(2)));
    }
    setShowManualForm(true);
  };

  const handleCreateManualClip = async (e: React.FormEvent) => {
    e.preventDefault();
    const startVal = Number(manualStart);
    const endVal = Number(manualEnd);
    if (!Number.isFinite(startVal) || !Number.isFinite(endVal) || endVal <= startVal + 0.5) {
      onToast("Waktu selesai harus lebih besar minimal 1 detik dari waktu mulai.", true);
      return;
    }
    setCreatingClip(true);
    try {
      const created = await api.createManualClip(projectId, {
        title: manualTitle.trim() || `Klip Manual (${formatTimecode(startVal)})`,
        start_time: startVal,
        end_time: endVal,
        hook_text: manualHookText.trim(),
        hook_subtext: manualHookSubtext.trim(),
      });
      onClipCreated(created);
      setManualTitle("");
      setManualHookText("");
      setManualHookSubtext("");
      setShowManualForm(false);
      onToast(`Klip manual "${created.title}" berhasil dibuat.`);
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Gagal membuat klip manual.", true);
    } finally {
      setCreatingClip(false);
    }
  };

  return (
    <section className="context-drawer" aria-label="Ringkasan konteks video dan transkrip">
      <div className="context-brief-col">
        <div className="panel-header-row">
          <h2 className="panel-heading">Pembacaan Konteks Video</h2>
        </div>

        {brief ? (
          <>
            <p className="context-topic">{brief.core_topic}</p>
            <p className="context-text">{brief.summary}</p>
            <div className="two-col">
              <div>
                <span className="field-label">Target Audiens</span>
                <p className="context-text">{brief.target_audience || "Umum"}</p>
              </div>
              <div>
                <span className="field-label">Gaya & Nada Bicara</span>
                <p className="context-text">{brief.tone || "Informatif"}</p>
              </div>
            </div>
            {brief.narrative_arc && (
              <div>
                <span className="field-label">Alur Narasi</span>
                <p className="context-text">{brief.narrative_arc}</p>
              </div>
            )}
            {brief.key_themes.length > 0 && (
              <div className="theme-tags" aria-label="Tema utama">
                {brief.key_themes.map((t, i) => (
                  <span key={`${t}-${i}`} className="theme-tag">
                    {t}
                  </span>
                ))}
              </div>
            )}
          </>
        ) : (
          <p className="context-text">
            Konteks AI belum dibuat. Pastikan API key LLM sudah diatur di Settings lalu jalankan analisis di bawah.
          </p>
        )}

        <form onSubmit={handleSubmit} style={{ display: "flex", gap: 8, flexWrap: "wrap", paddingTop: 6 }}>
          <input
            type="text"
            className="text-input"
            style={{ flex: "1 1 200px" }}
            value={customAngle}
            onChange={(e) => setCustomAngle(e.target.value)}
            placeholder="Fokus sudut pandang (opsional, mis. cari momen kontroversial / tips praktis)"
            aria-label="Fokus sudut pandang analisis ulang"
          />
          <select
            className="select-input"
            style={{ width: 112 }}
            value={targetClips}
            onChange={(e) => setTargetClips(Number(e.target.value))}
            aria-label="Jumlah kandidat klip"
          >
            <option value={3}>3 klip</option>
            <option value={5}>5 klip</option>
            <option value={8}>8 klip</option>
          </select>
          <button type="submit" className="btn btn-primary" disabled={analyzing}>
            {analyzing ? "Menganalisis..." : brief ? "Analisis Ulang Klip" : "Analisis Klip Viral"}
          </button>
        </form>
      </div>

      <div className="transcript-box">
        <div className="transcript-search-bar">
          <input
            type="search"
            className="text-input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`Cari di transkrip (${transcript.length} segmen)...`}
            aria-label="Cari teks di transkrip video"
          />
          <button
            type="button"
            className={`btn btn-sm ${showManualForm ? "" : "btn-primary"}`}
            onClick={() => setShowManualForm((v) => !v)}
          >
            {showManualForm ? "Tutup Form" : "+ Buat Klip Manual"}
          </button>
        </div>

        {showManualForm && (
          <form className="manual-clip-form" onSubmit={handleCreateManualClip}>
            <div className="field-group">
              <label className="field-label" htmlFor="manual-clip-title">
                Judul Klip Manual
              </label>
              <input
                id="manual-clip-title"
                type="text"
                className="text-input"
                value={manualTitle}
                onChange={(e) => setManualTitle(e.target.value)}
                placeholder="Mis. Poin Utama Cara Scale Bisnis"
              />
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="manual-clip-start">
                  Mulai (detik)
                </label>
                <input
                  id="manual-clip-start"
                  type="number"
                  step="0.1"
                  min={0}
                  max={Math.max(0, projectDuration || 99999)}
                  className="text-input mono"
                  value={manualStart}
                  onChange={(e) => setManualStart(Number(e.target.value))}
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="manual-clip-end">
                  Selesai (detik)
                </label>
                <input
                  id="manual-clip-end"
                  type="number"
                  step="0.1"
                  min={1}
                  max={Math.max(1, projectDuration || 99999)}
                  className="text-input mono"
                  value={manualEnd}
                  onChange={(e) => setManualEnd(Number(e.target.value))}
                />
              </div>
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="manual-clip-hook">
                  Teks Hook (opsional)
                </label>
                <input
                  id="manual-clip-hook"
                  type="text"
                  className="text-input"
                  value={manualHookText}
                  onChange={(e) => setManualHookText(e.target.value)}
                  placeholder="Kalimat pembuka 3 detik..."
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="manual-clip-sub">
                  Label Hook (opsional)
                </label>
                <input
                  id="manual-clip-sub"
                  type="text"
                  className="text-input"
                  value={manualHookSubtext}
                  onChange={(e) => setManualHookSubtext(e.target.value)}
                  placeholder="Mis. TIPS PRAKTIS"
                />
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <span className="field-hint mono">
                Durasi: {Math.max(0, manualEnd - manualStart).toFixed(1)}d (klik Mulai / Selesai pada baris transkrip)
              </span>
              <button type="submit" className="btn btn-primary btn-sm" disabled={creatingClip}>
                {creatingClip ? "Membuat..." : "Buat Klip"}
              </button>
            </div>
          </form>
        )}

        <div className="transcript-lines">
          {filteredTranscript.length === 0 ? (
            <div style={{ padding: 12, color: "var(--ink-muted)", fontSize: 12.5 }}>
              Tidak ada baris transkrip yang cocok.
            </div>
          ) : (
            filteredTranscript.map((seg) => {
              const isEditing = editingSegId === seg.id;
              const inManualRange =
                showManualForm && seg.start >= manualStart - 0.05 && seg.end <= manualEnd + 0.05;
              return (
                <div key={seg.id} className={`transcript-row ${inManualRange ? "in-range" : ""}`}>
                  {isEditing ? (
                    <div className="transcript-edit-row">
                      <span className="mono transcript-ts-static">{formatTimecode(seg.start)}</span>
                      <input
                        type="text"
                        className="text-input transcript-edit-input"
                        value={editingText}
                        aria-label={`Edit teks segmen ${formatTimecode(seg.start)}`}
                        autoFocus
                        onChange={(e) => setEditingText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void handleSaveSeg(seg.id);
                          } else if (e.key === "Escape") {
                            setEditingSegId(null);
                          }
                        }}
                      />
                      <button
                        type="button"
                        className="btn btn-primary btn-xs"
                        disabled={savingSegId === seg.id}
                        onClick={() => void handleSaveSeg(seg.id)}
                      >
                        {savingSegId === seg.id ? "..." : "Simpan"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        onClick={() => setEditingSegId(null)}
                      >
                        Batal
                      </button>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="transcript-line-btn"
                        onClick={() => onSeekVideo(seg.start)}
                        title="Lompat pemutar video ke detik ini"
                      >
                        <span className="mono">{formatTimecode(seg.start)}</span>
                        <span>{seg.text}</span>
                      </button>
                      <div className="transcript-row-actions">
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() => handleStartEditSeg(seg)}
                          aria-label={`Edit transkrip pada ${formatTimecode(seg.start)}`}
                          title="Edit teks transkrip (perbaiki typo subtitle)"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() => handlePickStart(seg)}
                          title="Jadikan titik mulai klip manual"
                        >
                          Mulai
                        </button>
                        <button
                          type="button"
                          className="btn btn-ghost btn-xs"
                          onClick={() => handlePickEnd(seg)}
                          title="Jadikan titik selesai klip manual"
                        >
                          Selesai
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </div>
    </section>
  );
}

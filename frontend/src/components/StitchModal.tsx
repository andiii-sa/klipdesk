import { useEffect, useMemo, useRef, useState } from "react";
import { api, formatDurationShort, formatTimecode } from "../api/client";
import type { ClipItem, Project, StitchSegment, TranscriptSegment } from "../types";

export interface StitchModalProps {
  open: boolean;
  project: Project;
  onClose: () => void;
  onCreated: (clip: ClipItem) => void;
  onToast?: (msg: string, isError?: boolean) => void;
}

const MIN_SEGMENTS = 2;
const MAX_SEGMENTS = 5;

function roundTwo(n: number): number {
  return Math.round(n * 100) / 100;
}

export function StitchModal({
  open,
  project,
  onClose,
  onCreated,
  onToast,
}: StitchModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  const [searchText, setSearchText] = useState("");
  const [segments, setSegments] = useState<StitchSegment[]>([]);
  const [manualStart, setManualStart] = useState("0");
  const [manualEnd, setManualEnd] = useState("15");
  const [manualLabel, setManualLabel] = useState("");
  const [title, setTitle] = useState("");
  const [hookText, setHookText] = useState("");
  const [hookSubtext, setHookSubtext] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const maxDur = Math.max(1, project.duration || 0);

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

  const filteredTranscript = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (!q) return project.transcript;
    return project.transcript.filter(
      (seg) =>
        seg.text.toLowerCase().includes(q) ||
        (seg.speaker && seg.speaker.toLowerCase().includes(q)),
    );
  }, [project.transcript, searchText]);

  const totalDuration = useMemo(() => {
    return segments.reduce((acc, seg) => acc + Math.max(0, seg.end_time - seg.start_time), 0);
  }, [segments]);

  const hasInvalidSegment = segments.some(
    (s) => !Number.isFinite(s.start_time) || !Number.isFinite(s.end_time) || s.end_time <= s.start_time,
  );

  const canSubmit =
    segments.length >= MIN_SEGMENTS &&
    segments.length <= MAX_SEGMENTS &&
    !hasInvalidSegment &&
    !creating;

  const handleAddFromTranscript = (tSeg: TranscriptSegment) => {
    setError(null);
    if (segments.length >= MAX_SEGMENTS) {
      setError(`Maksimal ${MAX_SEGMENTS} segmen per klip gabungan.`);
      return;
    }
    const start = roundTwo(Math.max(0, tSeg.start));
    const end = roundTwo(Math.max(start + 0.5, tSeg.end));
    const label = tSeg.text.trim().slice(0, 68);
    setSegments((prev) => [...prev, { start_time: start, end_time: end, label }]);
  };

  const handleAddManual = () => {
    setError(null);
    if (segments.length >= MAX_SEGMENTS) {
      setError(`Maksimal ${MAX_SEGMENTS} segmen per klip gabungan.`);
      return;
    }
    const s = Number.parseFloat(manualStart);
    const e = Number.parseFloat(manualEnd);
    if (!Number.isFinite(s) || !Number.isFinite(e) || s < 0 || e <= s) {
      setError("Waktu selesai segmen manual harus lebih besar dari waktu mulai.");
      return;
    }
    const clampedS = roundTwo(Math.min(s, Math.max(0, maxDur - 0.5)));
    const clampedE = roundTwo(Math.min(Math.max(e, clampedS + 0.5), maxDur > 1 ? maxDur : e));
    setSegments((prev) => [
      ...prev,
      {
        start_time: clampedS,
        end_time: clampedE,
        label: manualLabel.trim() || `Segmen ${prev.length + 1}`,
      },
    ]);
    setManualLabel("");
  };

  const handleMoveSegment = (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= segments.length) return;
    setSegments((prev) => {
      const next = [...prev];
      const [item] = next.splice(index, 1);
      next.splice(target, 0, item);
      return next;
    });
  };

  const handleRemoveSegment = (index: number) => {
    setSegments((prev) => prev.filter((_, idx) => idx !== index));
  };

  const handleUpdateSegmentTime = (index: number, field: "start_time" | "end_time", rawValue: string) => {
    const num = Number.parseFloat(rawValue);
    if (!Number.isFinite(num)) return;
    setSegments((prev) =>
      prev.map((seg, idx) => (idx === index ? { ...seg, [field]: Math.max(0, roundTwo(num)) } : seg)),
    );
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (segments.length < MIN_SEGMENTS) {
      setError(`Tambahkan minimal ${MIN_SEGMENTS} segmen untuk digabungkan.`);
      return;
    }
    if (hasInvalidSegment) {
      setError("Periksa kembali waktu mulai & selesai di setiap segmen.");
      return;
    }

    setCreating(true);
    setError(null);
    try {
      const created = await api.createStitchedClip(project.id, {
        title: title.trim() || `Kompilasi ${segments.length} Momen`,
        segments,
        hook_text: hookText.trim() || undefined,
        hook_subtext: hookSubtext.trim() || undefined,
      });
      onCreated(created);
      onToast?.(`Klip gabungan "${created.title}" berhasil dibuat.`);
      setSegments([]);
      setTitle("");
      setHookText("");
      setHookSubtext("");
      dialogRef.current?.close();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal membuat klip gabungan.";
      setError(msg);
      onToast?.(msg, true);
    } finally {
      setCreating(false);
    }
  };

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog stitch-modal"
      aria-labelledby="stitch-dialog-title"
      style={{ width: "min(940px, calc(100vw - 24px))" }}
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="dialog-head">
        <div>
          <h2 id="stitch-dialog-title">Multi-Segment Clip Stitcher</h2>
          <span className="field-hint" style={{ display: "block", marginTop: 2 }}>
            Gabungkan {MIN_SEGMENTS} sampai {MAX_SEGMENTS} momen berbeda dari podcast menjadi 1 klip utuh.
          </span>
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => dialogRef.current?.close()}
          aria-label="Tutup Clip Stitcher"
        >
          Tutup
        </button>
      </div>

      <form onSubmit={handleCreate}>
        <div className="dialog-body">
          {error && (
            <div className="banner-notice banner-error" role="alert">
              <span>{error}</span>
            </div>
          )}

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
              gap: 16,
              alignItems: "start",
            }}
          >
            {/* Left Column: Searchable Transcript Picker */}
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                <strong style={{ fontSize: 13.5, color: "var(--ink-primary)" }}>
                  1. Pilih Momen dari Transkrip
                </strong>
                <span className="field-hint mono">{filteredTranscript.length} baris</span>
              </div>

              <div className="transcript-box" style={{ maxHeight: 360 }}>
                <div className="transcript-search-bar">
                  <input
                    type="search"
                    className="text-input"
                    value={searchText}
                    onChange={(e) => setSearchText(e.target.value)}
                    placeholder="Cari kata atau pembicara di transkrip..."
                    aria-label="Cari transkrip untuk stitch"
                  />
                </div>

                <div className="transcript-lines">
                  {filteredTranscript.length === 0 ? (
                    <div style={{ padding: 14, color: "var(--ink-muted)", fontSize: 12.5, textAlign: "center" }}>
                      {project.transcript.length === 0
                        ? "Transkrip belum tersedia. Gunakan form tambah segmen manual di sebelah kanan."
                        : "Tidak ada baris transkrip yang cocok."}
                    </div>
                  ) : (
                    filteredTranscript.slice(0, 120).map((seg) => (
                      <div key={seg.id} className="transcript-row" style={{ padding: "4px 6px" }}>
                        <div style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", gap: 2 }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                            <span className="mono" style={{ fontSize: 11, color: "var(--accent-hover)" }}>
                              {formatTimecode(seg.start)} - {formatTimecode(seg.end)}
                            </span>
                            {seg.speaker && (
                              <span className="theme-tag" style={{ fontSize: 10, padding: "1px 5px" }}>
                                {seg.speaker}
                              </span>
                            )}
                          </div>
                          <span style={{ fontSize: 12.5, color: "var(--ink-secondary)", lineHeight: 1.4 }}>
                            {seg.text}
                          </span>
                        </div>
                        <button
                          type="button"
                          className="btn btn-xs"
                          disabled={segments.length >= MAX_SEGMENTS}
                          onClick={() => handleAddFromTranscript(seg)}
                        >
                          + Tambah
                        </button>
                      </div>
                    ))
                  )}
                </div>
              </div>

              {/* Manual Segment Entry */}
              <div
                style={{
                  background: "var(--bg-well)",
                  border: "1px solid var(--border-subtle)",
                  borderRadius: "var(--radius-sm)",
                  padding: 10,
                  display: "flex",
                  flexDirection: "column",
                  gap: 8,
                }}
              >
                <span className="field-label">Atau Tambah Rentang Manual (detik)</span>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr minmax(100px, 1.4fr) auto", gap: 6 }}>
                  <input
                    type="number"
                    step="0.5"
                    min="0"
                    className="text-input mono"
                    style={{ minHeight: 34, padding: "5px 8px", fontSize: 12 }}
                    value={manualStart}
                    onChange={(e) => setManualStart(e.target.value)}
                    placeholder="Mulai"
                    aria-label="Waktu mulai segmen manual (detik)"
                  />
                  <input
                    type="number"
                    step="0.5"
                    min="0.5"
                    className="text-input mono"
                    style={{ minHeight: 34, padding: "5px 8px", fontSize: 12 }}
                    value={manualEnd}
                    onChange={(e) => setManualEnd(e.target.value)}
                    placeholder="Selesai"
                    aria-label="Waktu selesai segmen manual (detik)"
                  />
                  <input
                    type="text"
                    className="text-input"
                    style={{ minHeight: 34, padding: "5px 8px", fontSize: 12 }}
                    value={manualLabel}
                    onChange={(e) => setManualLabel(e.target.value)}
                    placeholder="Label (opsional)"
                    aria-label="Label segmen manual"
                  />
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={segments.length >= MAX_SEGMENTS}
                    onClick={handleAddManual}
                  >
                    + Tambah
                  </button>
                </div>
              </div>
            </div>

            {/* Right Column: Compilation Order + Clip Metadata */}
            <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                <strong style={{ fontSize: 13.5, color: "var(--ink-primary)" }}>
                  2. Daftar Kompilasi ({segments.length}/{MAX_SEGMENTS} segmen)
                </strong>
                <span
                  className="mono"
                  style={{
                    fontSize: 12,
                    fontWeight: 700,
                    padding: "2px 8px",
                    borderRadius: "var(--radius-xs)",
                    background: "var(--bg-desk)",
                    border: "1px solid var(--border-subtle)",
                    color: "var(--accent-hover)",
                  }}
                >
                  Total: {formatDurationShort(totalDuration)}
                </span>
              </div>

              {segments.length === 0 ? (
                <div
                  style={{
                    padding: "22px 14px",
                    borderRadius: "var(--radius-sm)",
                    border: "1px dashed var(--border-strong)",
                    background: "var(--bg-desk)",
                    textAlign: "center",
                    color: "var(--ink-muted)",
                    fontSize: 12.5,
                  }}
                >
                  Klik "+ Tambah" pada minimal 2 baris transkrip di sebelah kiri atau masukkan rentang waktu manual.
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {segments.map((seg, idx) => {
                    const segDur = Math.max(0, seg.end_time - seg.start_time);
                    const invalid = seg.end_time <= seg.start_time;
                    return (
                      <article
                        key={`${idx}-${seg.start_time}-${seg.end_time}`}
                        style={{
                          background: "var(--bg-well)",
                          border: invalid
                            ? "1px solid rgba(232, 92, 92, 0.7)"
                            : "1px solid var(--border-subtle)",
                          borderRadius: "var(--radius-sm)",
                          padding: 10,
                          display: "flex",
                          flexDirection: "column",
                          gap: 7,
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                          <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                            <span
                              className="mono"
                              style={{
                                fontSize: 11,
                                fontWeight: 700,
                                padding: "1px 6px",
                                borderRadius: "var(--radius-xs)",
                                background: "var(--accent-wash)",
                                border: "1px solid var(--accent-border)",
                                color: "#ffd5c2",
                              }}
                            >
                              #{idx + 1}
                            </span>
                            <span
                              style={{
                                fontSize: 12.5,
                                color: "var(--ink-primary)",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                                whiteSpace: "nowrap",
                              }}
                              title={seg.label || `Segmen ${idx + 1}`}
                            >
                              {seg.label || `Segmen ${idx + 1}`}
                            </span>
                          </div>
                          <div style={{ display: "flex", alignItems: "center", gap: 4, flexShrink: 0 }}>
                            <button
                              type="button"
                              className="btn btn-ghost btn-xs"
                              onClick={() => handleMoveSegment(idx, -1)}
                              disabled={idx === 0}
                              aria-label={`Pindah segmen ${idx + 1} ke atas`}
                              title="Geser naik"
                            >
                              Naik
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-xs"
                              onClick={() => handleMoveSegment(idx, 1)}
                              disabled={idx === segments.length - 1}
                              aria-label={`Pindah segmen ${idx + 1} ke bawah`}
                              title="Geser turun"
                            >
                              Turun
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger btn-xs"
                              onClick={() => handleRemoveSegment(idx)}
                              aria-label={`Hapus segmen ${idx + 1}`}
                            >
                              Hapus
                            </button>
                          </div>
                        </div>

                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                          <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5 }}>
                            <span className="field-hint">Mulai (d)</span>
                            <input
                              type="number"
                              step="0.5"
                              min="0"
                              className="text-input mono"
                              style={{ width: 84, minHeight: 28, padding: "3px 6px", fontSize: 12 }}
                              value={seg.start_time}
                              onChange={(e) => handleUpdateSegmentTime(idx, "start_time", e.target.value)}
                            />
                          </label>
                          <label style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11.5 }}>
                            <span className="field-hint">Selesai (d)</span>
                            <input
                              type="number"
                              step="0.5"
                              min="0.5"
                              className="text-input mono"
                              style={{ width: 84, minHeight: 28, padding: "3px 6px", fontSize: 12 }}
                              value={seg.end_time}
                              onChange={(e) => handleUpdateSegmentTime(idx, "end_time", e.target.value)}
                            />
                          </label>
                          <span className="field-hint mono">
                            {formatTimecode(seg.start_time)} - {formatTimecode(seg.end_time)} ({formatDurationShort(segDur)})
                          </span>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}

              <div
                style={{
                  borderTop: "1px solid var(--border-subtle)",
                  paddingTop: 10,
                  display: "flex",
                  flexDirection: "column",
                  gap: 10,
                }}
              >
                <div className="field-group">
                  <label className="field-label" htmlFor="stitch-title-input">
                    Judul Klip Gabungan
                  </label>
                  <input
                    id="stitch-title-input"
                    type="text"
                    className="text-input"
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    placeholder="Contoh: 3 Poin Penting Soal Karier Tech"
                  />
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="stitch-hook-input">
                    Teks Hook Pembuka (opsional)
                  </label>
                  <input
                    id="stitch-hook-input"
                    type="text"
                    className="text-input"
                    value={hookText}
                    onChange={(e) => setHookText(e.target.value)}
                    placeholder="Headline singkat di 3 detik pertama..."
                  />
                </div>

                <div className="field-group">
                  <label className="field-label" htmlFor="stitch-subhook-input">
                    Sub-Hook (opsional)
                  </label>
                  <input
                    id="stitch-subhook-input"
                    type="text"
                    className="text-input"
                    value={hookSubtext}
                    onChange={(e) => setHookSubtext(e.target.value)}
                    placeholder="Konteks tambahan di bawah hook..."
                  />
                </div>
              </div>
            </div>
          </div>
        </div>

        <div className="dialog-foot">
          <span className="field-hint">
            Saat dirender, setiap segmen otomatis disambung berurutan dengan transisi halus dan subtitle tersinkronisasi.
          </span>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
              Batal
            </button>
            <button type="submit" className="btn btn-primary" disabled={!canSubmit}>
              {creating ? "Membuat Klip Gabungan..." : `Buat Klip Gabungan (${segments.length} segmen)`}
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}

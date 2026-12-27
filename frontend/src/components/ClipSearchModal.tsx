import { useEffect, useRef, useState } from "react";
import { api, formatDurationShort, formatTimecode } from "../api/client";
import type { ClipItem, ClipSearchResultItem } from "../types";

export interface ClipSearchModalProps {
  open: boolean;
  projectId: string;
  projectTitle?: string;
  onClose: () => void;
  onAddClip?: (clip: ClipItem) => void;
  onClipsAdded?: (clips: ClipItem[]) => void;
  onSeekTo?: (startTime: number) => void;
  onToast?: (msg: string, isError?: boolean) => void;
}

const EXAMPLE_PROMPTS = [
  "Bagian mereka debat soal AI",
  "Tips mengatur keuangan atau bisnis",
  "Momen paling lucu atau spontan",
  "Cerita kegagalan dan pelajaran penting",
  "Kutipan paling tajam dan kontroversial",
];

function scoreBadgeStyle(score: number): React.CSSProperties {
  if (score >= 85) {
    return {
      background: "var(--status-ready-wash)",
      border: "1px solid rgba(59, 178, 115, 0.55)",
      color: "#9ef0c2",
    };
  }
  if (score >= 70) {
    return {
      background: "var(--status-warn-wash)",
      border: "1px solid rgba(240, 180, 59, 0.5)",
      color: "#fde68a",
    };
  }
  return {
    background: "var(--bg-well)",
    border: "1px solid var(--border-strong)",
    color: "var(--ink-secondary)",
  };
}

export function ClipSearchModal({
  open,
  projectId,
  projectTitle,
  onClose,
  onAddClip,
  onClipsAdded,
  onSeekTo,
  onToast,
}: ClipSearchModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const [maxResults, setMaxResults] = useState<number>(5);
  const [searching, setSearching] = useState(false);
  const [addingKey, setAddingKey] = useState<string | null>(null);
  const [addingAll, setAddingAll] = useState(false);
  const [results, setResults] = useState<ClipSearchResultItem[]>([]);
  const [addedKeys, setAddedKeys] = useState<Record<string, boolean>>({});
  const [hasSearched, setHasSearched] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  const itemKey = (item: ClipSearchResultItem, idx: number) =>
    `${idx}-${item.start_time.toFixed(2)}-${item.end_time.toFixed(2)}`;

  const runSearch = async (promptText: string) => {
    const trimmed = promptText.trim();
    if (!trimmed) {
      setError("Masukkan topik atau momen yang ingin dicari di podcast.");
      return;
    }
    setSearching(true);
    setError(null);
    setHasSearched(true);
    setAddedKeys({});
    try {
      const res = await api.searchClipsByPrompt(projectId, trimmed, maxResults, false);
      setResults(res.results ?? []);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal mencari momen di transkrip.";
      setError(msg);
      setResults([]);
    } finally {
      setSearching(false);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await runSearch(query);
  };

  const handleAddSingle = async (item: ClipSearchResultItem, idx: number) => {
    const key = itemKey(item, idx);
    if (addedKeys[key]) return;
    setAddingKey(key);
    setError(null);
    try {
      const created = await api.createManualClip(projectId, {
        title: item.title,
        start_time: item.start_time,
        end_time: item.end_time,
        hook_text: item.hook_text,
        hook_subtext: item.hook_subtext,
      });
      setAddedKeys((prev) => ({ ...prev, [key]: true }));
      onAddClip?.(created);
      onToast?.(`Klip "${created.title}" ditambahkan ke proyek.`);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Gagal menambahkan klip.";
      setError(msg);
      onToast?.(msg, true);
    } finally {
      setAddingKey(null);
    }
  };

  const handleAddAll = async () => {
    const pending = results
      .map((item, idx) => ({ item, idx, key: itemKey(item, idx) }))
      .filter((entry) => !addedKeys[entry.key]);
    if (pending.length === 0) return;

    setAddingAll(true);
    setError(null);
    const createdList: ClipItem[] = [];
    try {
      for (const entry of pending) {
        const created = await api.createManualClip(projectId, {
          title: entry.item.title,
          start_time: entry.item.start_time,
          end_time: entry.item.end_time,
          hook_text: entry.item.hook_text,
          hook_subtext: entry.item.hook_subtext,
        });
        createdList.push(created);
        setAddedKeys((prev) => ({ ...prev, [entry.key]: true }));
        onAddClip?.(created);
      }
      if (createdList.length > 0) {
        onClipsAdded?.(createdList);
        onToast?.(`${createdList.length} klip baru berhasil ditambahkan.`);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Sebagian klip gagal ditambahkan.";
      setError(msg);
      onToast?.(msg, true);
    } finally {
      setAddingAll(false);
    }
  };

  const remainingCount = results.filter((item, idx) => !addedKeys[itemKey(item, idx)]).length;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog clip-search-modal"
      aria-labelledby="clip-search-dialog-title"
      style={{ width: "min(760px, calc(100vw - 24px))" }}
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="dialog-head">
        <div>
          <h2 id="clip-search-dialog-title">Cari Momen dengan Prompt AI</h2>
          {projectTitle && (
            <span className="field-hint" style={{ display: "block", marginTop: 2 }}>
              Proyek: {projectTitle}
            </span>
          )}
        </div>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => dialogRef.current?.close()}
          aria-label="Tutup pencarian momen"
        >
          Tutup
        </button>
      </div>

      <div className="dialog-body">
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="field-group">
            <label className="field-label" htmlFor="clip-search-prompt-input">
              Momen apa yang ingin kamu temukan di podcast ini?
            </label>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <input
                id="clip-search-prompt-input"
                type="text"
                className="text-input"
                style={{ flex: "1 1 320px" }}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Contoh: bagian mereka debat soal AI atau tips finansial..."
                autoFocus
              />
              <select
                aria-label="Jumlah maksimal hasil"
                className="select-input"
                style={{ width: 124 }}
                value={maxResults}
                onChange={(e) => setMaxResults(Number(e.target.value))}
              >
                <option value={3}>3 hasil</option>
                <option value={5}>5 hasil</option>
                <option value={8}>8 hasil</option>
              </select>
              <button type="submit" className="btn btn-primary" disabled={searching}>
                {searching ? "Mencari..." : "Cari Momen"}
              </button>
            </div>
          </div>

          <div className="field-group">
            <span className="field-hint">Prompt cepat:</span>
            <div className="theme-tags">
              {EXAMPLE_PROMPTS.map((example) => (
                <button
                  key={example}
                  type="button"
                  className="theme-tag"
                  onClick={() => {
                    setQuery(example);
                    void runSearch(example);
                  }}
                  disabled={searching}
                  style={{
                    cursor: "pointer",
                    transition: "border-color 0.14s ease, color 0.14s ease",
                  }}
                >
                  {example}
                </button>
              ))}
            </div>
          </div>
        </form>

        {error && (
          <div className="banner-notice banner-error" role="alert">
            <span>{error}</span>
          </div>
        )}

        {searching && (
          <div
            style={{
              padding: "20px 14px",
              borderRadius: "var(--radius-sm)",
              border: "1px solid var(--border-subtle)",
              background: "var(--bg-well)",
              textAlign: "center",
              color: "var(--ink-secondary)",
              fontSize: 13,
            }}
          >
            AI sedang memindai transkrip untuk menemukan segmen paling cocok...
          </div>
        )}

        {!searching && results.length > 0 && (
          <section className="dialog-section" style={{ gap: 10 }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 10,
                flexWrap: "wrap",
              }}
            >
              <h3>Ditemukan {results.length} Momen Potensial</h3>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void handleAddAll()}
                disabled={addingAll || remainingCount === 0}
              >
                {addingAll
                  ? "Menambahkan..."
                  : remainingCount === 0
                    ? "Semua Sudah Ditambahkan"
                    : `Tambah Semua (${remainingCount})`}
              </button>
            </div>

            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {results.map((item, idx) => {
                const key = itemKey(item, idx);
                const isAdded = Boolean(addedKeys[key]);
                const isAdding = addingKey === key;
                const clipDur = Math.max(0, item.end_time - item.start_time);

                return (
                  <article
                    key={key}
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
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                          <span
                            className="mono"
                            style={{
                              ...scoreBadgeStyle(item.viral_score),
                              padding: "2px 7px",
                              borderRadius: "var(--radius-xs)",
                              fontSize: 11.5,
                              fontWeight: 700,
                            }}
                          >
                            Skor {item.viral_score}
                          </span>
                          <strong style={{ fontSize: 14, color: "var(--ink-primary)" }}>{item.title}</strong>
                        </div>

                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className="btn btn-ghost btn-xs mono"
                            onClick={() => onSeekTo?.(item.start_time)}
                            disabled={!onSeekTo}
                            style={{ padding: "0 6px", color: "var(--accent-hover)" }}
                            title="Lompat ke posisi ini di player"
                          >
                            {formatTimecode(item.start_time)} - {formatTimecode(item.end_time)}
                          </button>
                          <span className="field-hint mono">{formatDurationShort(clipDur)}</span>
                        </div>
                      </div>

                      <button
                        type="button"
                        className={isAdded ? "btn btn-sm" : "btn btn-primary btn-sm"}
                        onClick={() => void handleAddSingle(item, idx)}
                        disabled={isAdded || isAdding || addingAll}
                      >
                        {isAdding
                          ? "Menambahkan..."
                          : isAdded
                            ? "Sudah Ditambahkan"
                            : "Tambahkan ke Klip"}
                      </button>
                    </div>

                    {item.match_reason && (
                      <div
                        style={{
                          fontSize: 12.5,
                          color: "var(--ink-primary)",
                          background: "var(--bg-desk)",
                          border: "1px solid var(--border-subtle)",
                          borderRadius: "var(--radius-xs)",
                          padding: "7px 10px",
                        }}
                      >
                        <strong style={{ color: "var(--accent-hover)" }}>Alasan cocok: </strong>
                        {item.match_reason}
                      </div>
                    )}

                    {(item.hook_text || item.viral_reason) && (
                      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        {item.hook_text && (
                          <div style={{ fontSize: 12.5, color: "var(--ink-secondary)" }}>
                            <strong style={{ color: "var(--ink-primary)" }}>Hook: </strong>
                            "{item.hook_text}"
                            {item.hook_subtext ? ` (${item.hook_subtext})` : ""}
                          </div>
                        )}
                        {item.viral_reason && (
                          <div className="field-hint">{item.viral_reason}</div>
                        )}
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          </section>
        )}

        {!searching && hasSearched && results.length === 0 && !error && (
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
            Belum ada momen yang cocok dengan kata kunci tersebut. Coba frasa yang lebih luas atau topik lain.
          </div>
        )}
      </div>

      <div className="dialog-foot">
        <span className="field-hint">
          Klip yang ditambahkan langsung muncul di daftar klip Studio dan siap diedit atau dirender.
        </span>
        <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
          Selesai
        </button>
      </div>
    </dialog>
  );
}

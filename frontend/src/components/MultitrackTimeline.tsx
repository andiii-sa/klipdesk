import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatTimecode } from "../api/client";
import type { BrollCue, CameraShotMode, ClipItem } from "../types";

export interface MultitrackTimelineProps {
  clip: ClipItem;
  currentOffset: number;
  duration: number;
  waveformPeaks: number[];
  onSeek: (offset: number) => void;
  onUpdateHookDuration: (newDuration: number) => void;
  onUpdateBrollRange: (cueId: string, startOffset: number, endOffset: number) => void;
  onCycleCameraShot: (shotIndex: number) => void;
  onRemoveWordCut?: (cutIndex: number) => void;
  canUndo?: boolean;
  canRedo?: boolean;
  onUndo?: () => void;
  onRedo?: () => void;
}

const CAMERA_MODE_COLORS: Record<CameraShotMode, { bg: string; border: string; text: string; short: string }> = {
  single: {
    bg: "rgba(59, 130, 246, 0.28)",
    border: "rgba(96, 165, 250, 0.72)",
    text: "#dbeafe",
    short: "Single",
  },
  "split-2": {
    bg: "rgba(232, 106, 51, 0.28)",
    border: "rgba(232, 106, 51, 0.78)",
    text: "#ffe4d6",
    short: "Split 2",
  },
  "wide-2": {
    bg: "rgba(20, 184, 166, 0.28)",
    border: "rgba(45, 212, 191, 0.72)",
    text: "#ccfbf1",
    short: "Wide 2",
  },
  "split-3": {
    bg: "rgba(168, 85, 247, 0.28)",
    border: "rgba(192, 132, 252, 0.72)",
    text: "#f3e8ff",
    short: "Split 3",
  },
  "grid-4": {
    bg: "rgba(234, 179, 8, 0.28)",
    border: "rgba(250, 204, 21, 0.72)",
    text: "#fef9c3",
    short: "Grid 4",
  },
};

const HOOK_MIN_SEC = 1.5;
const HOOK_MAX_SEC = 6.0;
const BROLL_MIN_LEN_SEC = 0.5;

type DragState =
  | {
      kind: "hook";
      initialDuration: number;
      startX: number;
      laneWidth: number;
    }
  | {
      kind: "broll";
      cueId: string;
      edge: "move" | "left" | "right";
      initialStart: number;
      initialEnd: number;
      startX: number;
      laneWidth: number;
    };

function clamp(val: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, val));
}

function roundTenth(val: number): number {
  return Math.round(val * 10) / 10;
}

function roundHundredth(val: number): number {
  return Math.round(val * 100) / 100;
}

function computeRulerStep(duration: number): number {
  if (duration <= 15) return 2;
  if (duration <= 35) return 5;
  if (duration <= 90) return 10;
  if (duration <= 180) return 15;
  return 30;
}

export function MultitrackTimeline({
  clip,
  currentOffset,
  duration,
  waveformPeaks,
  onSeek,
  onUpdateHookDuration,
  onUpdateBrollRange,
  onCycleCameraShot,
  onRemoveWordCut,
  canUndo = false,
  canRedo = false,
  onUndo,
  onRedo,
}: MultitrackTimelineProps) {
  const safeDuration = Math.max(0.5, Number.isFinite(duration) && duration > 0 ? duration : Math.max(0.5, clip.end_time - clip.start_time));
  const clampedOffset = clamp(currentOffset, 0, safeDuration);
  const playheadPct = (clampedOffset / safeDuration) * 100;

  const lanesContainerRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<DragState | null>(null);
  const [draftHookDur, setDraftHookDur] = useState<number | null>(null);
  const [draftBroll, setDraftBroll] = useState<{ cueId: string; start: number; end: number } | null>(null);

  const effectiveHookDur = clamp(
    draftHookDur ?? (clip.style.hook_duration || 3.2),
    0.5,
    safeDuration,
  );

  const rulerTicks = useMemo(() => {
    const step = computeRulerStep(safeDuration);
    const ticks: number[] = [];
    for (let t = 0; t <= safeDuration + 0.001; t += step) {
      ticks.push(Math.min(t, safeDuration));
    }
    if (ticks.length > 0 && safeDuration - ticks[ticks.length - 1] > step * 0.35) {
      ticks.push(safeDuration);
    }
    return ticks;
  }, [safeDuration]);

  const seekFromClientX = useCallback(
    (clientX: number, targetEl: HTMLElement | null) => {
      const laneEl = targetEl ?? lanesContainerRef.current;
      if (!laneEl) return;
      const rect = laneEl.getBoundingClientRect();
      if (rect.width <= 0) return;
      const ratio = clamp((clientX - rect.left) / rect.width, 0, 1);
      onSeek(roundHundredth(ratio * safeDuration));
    },
    [onSeek, safeDuration],
  );

  useEffect(() => {
    const handlePointerMove = (event: PointerEvent) => {
      const drag = dragRef.current;
      if (!drag || drag.laneWidth <= 0) return;
      const deltaSec = ((event.clientX - drag.startX) / drag.laneWidth) * safeDuration;

      if (drag.kind === "hook") {
        const maxAllowed = Math.min(HOOK_MAX_SEC, safeDuration);
        const minAllowed = Math.min(HOOK_MIN_SEC, maxAllowed);
        const nextDur = roundTenth(clamp(drag.initialDuration + deltaSec, minAllowed, maxAllowed));
        setDraftHookDur(nextDur);
      } else {
        let nextStart = drag.initialStart;
        let nextEnd = drag.initialEnd;
        const cueSpan = Math.max(BROLL_MIN_LEN_SEC, drag.initialEnd - drag.initialStart);

        if (drag.edge === "move") {
          nextStart = clamp(drag.initialStart + deltaSec, 0, Math.max(0, safeDuration - cueSpan));
          nextEnd = nextStart + cueSpan;
        } else if (drag.edge === "left") {
          nextStart = clamp(drag.initialStart + deltaSec, 0, Math.max(0, drag.initialEnd - BROLL_MIN_LEN_SEC));
        } else {
          nextEnd = clamp(drag.initialEnd + deltaSec, Math.min(safeDuration, drag.initialStart + BROLL_MIN_LEN_SEC), safeDuration);
        }

        setDraftBroll({
          cueId: drag.cueId,
          start: roundHundredth(nextStart),
          end: roundHundredth(nextEnd),
        });
      }
    };

    const handlePointerUp = () => {
      const drag = dragRef.current;
      if (!drag) return;
      dragRef.current = null;

      if (drag.kind === "hook") {
        setDraftHookDur((latest) => {
          if (latest !== null && Math.abs(latest - drag.initialDuration) >= 0.05) {
            onUpdateHookDuration(latest);
          }
          return null;
        });
      } else {
        setDraftBroll((latest) => {
          if (
            latest &&
            latest.cueId === drag.cueId &&
            (Math.abs(latest.start - drag.initialStart) >= 0.02 || Math.abs(latest.end - drag.initialEnd) >= 0.02)
          ) {
            onUpdateBrollRange(drag.cueId, latest.start, latest.end);
          }
          return null;
        });
      }
    };

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerUp);
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", handlePointerUp);
    };
  }, [onUpdateBrollRange, onUpdateHookDuration, safeDuration]);

  const startHookDrag = (event: React.PointerEvent<HTMLDivElement>) => {
    event.stopPropagation();
    event.preventDefault();
    const laneWidth = lanesContainerRef.current?.getBoundingClientRect().width ?? 0;
    if (laneWidth <= 0) return;
    const initDur = clamp(clip.style.hook_duration || 3.2, HOOK_MIN_SEC, Math.min(HOOK_MAX_SEC, safeDuration));
    dragRef.current = {
      kind: "hook",
      initialDuration: initDur,
      startX: event.clientX,
      laneWidth,
    };
    setDraftHookDur(initDur);
  };

  const startBrollDrag = (
    event: React.PointerEvent<HTMLDivElement>,
    cue: BrollCue,
    edge: "move" | "left" | "right",
  ) => {
    event.stopPropagation();
    event.preventDefault();
    const laneWidth = lanesContainerRef.current?.getBoundingClientRect().width ?? 0;
    if (laneWidth <= 0) return;
    dragRef.current = {
      kind: "broll",
      cueId: cue.id,
      edge,
      initialStart: clamp(cue.start_offset, 0, safeDuration),
      initialEnd: clamp(cue.end_offset, 0, safeDuration),
      startX: event.clientX,
      laneWidth,
    };
    setDraftBroll({
      cueId: cue.id,
      start: clamp(cue.start_offset, 0, safeDuration),
      end: clamp(cue.end_offset, 0, safeDuration),
    });
  };

  const wordCuts = clip.excluded_word_ranges ?? [];
  const cameraShots = clip.camera_shots ?? [];
  const brollCues = clip.broll_cues ?? [];

  const coldOpenActive =
    Boolean(clip.style.cold_open_enabled) &&
    typeof clip.style.cold_open_start === "number" &&
    Number.isFinite(clip.style.cold_open_start);
  const coldOpenStart = coldOpenActive ? clamp(clip.style.cold_open_start ?? 0, 0, safeDuration) : 0;
  const coldOpenDur = Math.max(0.5, clip.style.cold_open_duration ?? 2.6);
  const coldOpenEnd = coldOpenActive ? clamp(coldOpenStart + coldOpenDur, coldOpenStart, safeDuration) : 0;

  const peaks = waveformPeaks.length > 0 ? waveformPeaks : Array.from({ length: 64 }, () => 0.14);

  return (
    <section
      className="multitrack-timeline"
      aria-label="Multitrack timeline klip"
      style={{
        background: "var(--bg-panel)",
        border: "1px solid var(--border-subtle)",
        borderRadius: "var(--radius-md)",
        padding: "10px 12px",
        display: "flex",
        flexDirection: "column",
        gap: 8,
        userSelect: "none",
      }}
    >
      {/* Header: Title, Timecode, Undo/Redo */}
      <div
        className="mt-header"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 10,
          flexWrap: "wrap",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <span style={{ fontSize: 12, fontWeight: 700, color: "var(--ink-primary)", letterSpacing: "0.01em" }}>
            Multitrack Timeline
          </span>
          <span
            className="mono"
            style={{
              fontSize: 11.5,
              padding: "2px 7px",
              borderRadius: "var(--radius-xs)",
              background: "var(--bg-desk)",
              border: "1px solid var(--border-subtle)",
              color: "var(--ink-primary)",
            }}
          >
            {formatTimecode(clampedOffset)} / {formatTimecode(safeDuration)}
          </span>
          {wordCuts.length > 0 && (
            <span className="field-hint" style={{ fontSize: 11, color: "#fca5a5" }}>
              {wordCuts.length} potongan kata (klik blok merah untuk batal)
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <button
            type="button"
            className="btn btn-ghost btn-xs"
            onClick={() => onUndo?.()}
            disabled={!canUndo || !onUndo}
            title="Batalkan perubahan terakhir (Cmd+Z)"
            aria-label="Undo perubahan (Cmd+Z)"
          >
            Undo <span className="mono" style={{ opacity: 0.72, fontSize: 10.5 }}>Cmd+Z</span>
          </button>
          <button
            type="button"
            className="btn btn-ghost btn-xs"
            onClick={() => onRedo?.()}
            disabled={!canRedo || !onRedo}
            title="Ulangi perubahan (Cmd+Shift+Z)"
            aria-label="Redo perubahan (Cmd+Shift+Z)"
          >
            Redo <span className="mono" style={{ opacity: 0.72, fontSize: 10.5 }}>Shift+Z</span>
          </button>
        </div>
      </div>

      {/* Grid: Fixed Track Labels + Synchronized Interactive Lanes */}
      <div
        className="mt-grid"
        style={{
          display: "grid",
          gridTemplateColumns: "82px minmax(0, 1fr)",
          gap: 0,
          background: "var(--bg-desk)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "var(--radius-sm)",
          overflow: "hidden",
        }}
      >
        {/* Left Label Column */}
        <div
          className="mt-labels"
          style={{
            display: "flex",
            flexDirection: "column",
            borderRight: "1px solid var(--border-subtle)",
            background: "var(--bg-well)",
          }}
        >
          <div
            style={{
              height: 22,
              padding: "0 8px",
              display: "flex",
              alignItems: "center",
              fontSize: 10,
              color: "var(--ink-muted)",
              borderBottom: "1px solid var(--border-subtle)",
            }}
            className="mono"
          >
            RULER
          </div>
          {[
            { label: "Audio", height: 42 },
            { label: "Hook", height: 28 },
            { label: "Kamera", height: 30 },
            { label: "B-Roll", height: 32 },
          ].map((row, idx) => (
            <div
              key={row.label}
              style={{
                height: row.height,
                padding: "0 8px",
                display: "flex",
                alignItems: "center",
                fontSize: 11,
                fontWeight: 600,
                color: "var(--ink-secondary)",
                borderBottom: idx < 3 ? "1px solid var(--border-subtle)" : "none",
              }}
            >
              {row.label}
            </div>
          ))}
        </div>

        {/* Right Lanes Column with Shared Playhead */}
        <div
          ref={lanesContainerRef}
          className="mt-lanes"
          style={{
            position: "relative",
            display: "flex",
            flexDirection: "column",
            minWidth: 0,
          }}
        >
          {/* Ruler */}
          <div
            className="mt-ruler"
            role="slider"
            tabIndex={0}
            aria-label="Seek timeline klip"
            aria-valuemin={0}
            aria-valuemax={roundTenth(safeDuration)}
            aria-valuenow={roundTenth(clampedOffset)}
            onClick={(e) => seekFromClientX(e.clientX, e.currentTarget)}
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft") {
                e.preventDefault();
                onSeek(clamp(clampedOffset - 1, 0, safeDuration));
              } else if (e.key === "ArrowRight") {
                e.preventDefault();
                onSeek(clamp(clampedOffset + 1, 0, safeDuration));
              }
            }}
            style={{
              position: "relative",
              height: 22,
              borderBottom: "1px solid var(--border-subtle)",
              background: "var(--bg-panel)",
              cursor: "pointer",
              overflow: "hidden",
            }}
          >
            {rulerTicks.map((tick) => {
              const leftPct = (tick / safeDuration) * 100;
              const isEnd = leftPct > 94;
              return (
                <div
                  key={tick}
                  style={{
                    position: "absolute",
                    left: `${leftPct}%`,
                    top: 0,
                    bottom: 0,
                    borderLeft: "1px solid var(--border-strong)",
                    paddingLeft: 3,
                    fontSize: 9.5,
                    color: "var(--ink-muted)",
                    display: "flex",
                    alignItems: "center",
                    transform: isEnd ? "translateX(-100%)" : undefined,
                    pointerEvents: "none",
                  }}
                  className="mono"
                >
                  {Math.round(tick)}s
                </div>
              );
            })}
          </div>

          {/* Track 1: Audio Waveform + Text Cuts + Cold Open */}
          <div
            className="mt-lane mt-lane-audio"
            onClick={(e) => seekFromClientX(e.clientX, e.currentTarget)}
            style={{
              position: "relative",
              height: 42,
              borderBottom: "1px solid var(--border-subtle)",
              cursor: "pointer",
              overflow: "hidden",
            }}
          >
            <svg
              viewBox={`0 0 ${peaks.length * 4} 40`}
              preserveAspectRatio="none"
              aria-hidden="true"
              style={{ width: "100%", height: "100%", display: "block", pointerEvents: "none" }}
            >
              {peaks.map((rawPeak, idx) => {
                const amp = clamp(rawPeak, 0.06, 1);
                const barH = Math.max(3, amp * 32);
                const y = (40 - barH) / 2;
                return (
                  <rect
                    key={idx}
                    x={idx * 4 + 0.8}
                    y={y}
                    width={2.4}
                    height={barH}
                    rx={1}
                    fill="rgba(181, 188, 198, 0.42)"
                  />
                );
              })}
            </svg>

            {/* Cold Open Amber Indicator */}
            {coldOpenActive && coldOpenEnd > coldOpenStart && (
              <div
                title={`Cold Open: ${formatTimecode(coldOpenStart)} - ${formatTimecode(coldOpenEnd)}`}
                style={{
                  position: "absolute",
                  top: 2,
                  bottom: 2,
                  left: `${(coldOpenStart / safeDuration) * 100}%`,
                  width: `${Math.max(1.2, ((coldOpenEnd - coldOpenStart) / safeDuration) * 100)}%`,
                  background: "rgba(240, 180, 59, 0.25)",
                  border: "1px solid rgba(240, 180, 59, 0.85)",
                  borderRadius: 3,
                  zIndex: 2,
                  pointerEvents: "none",
                  display: "flex",
                  alignItems: "flex-start",
                  padding: "1px 3px",
                  overflow: "hidden",
                }}
              >
                <span
                  className="mono"
                  style={{
                    fontSize: 8.5,
                    fontWeight: 700,
                    color: "#fde68a",
                    whiteSpace: "nowrap",
                    letterSpacing: "0.02em",
                  }}
                >
                  COLD OPEN
                </span>
              </div>
            )}

            {/* Excluded Word Cuts (Red Blocks - Click to Restore) */}
            {wordCuts.map((cut, idx) => {
              const s = clamp(cut.start, 0, safeDuration);
              const e = clamp(cut.end, s, safeDuration);
              const wPct = Math.max(0.8, ((e - s) / safeDuration) * 100);
              const reasonLabel = cut.reason === "filler" ? "Filler" : "Manual";
              return (
                <button
                  key={`${cut.start}-${cut.end}-${idx}`}
                  type="button"
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onRemoveWordCut?.(idx);
                  }}
                  title={`Potongan ${reasonLabel}: "${cut.text || "..."}" (${formatTimecode(s)} - ${formatTimecode(e)}). Klik untuk batalkan cut.`}
                  aria-label={`Batalkan potongan ${reasonLabel} ${cut.text || ""}`}
                  style={{
                    position: "absolute",
                    top: 3,
                    bottom: 3,
                    left: `${(s / safeDuration) * 100}%`,
                    width: `${wPct}%`,
                    background: "rgba(232, 92, 92, 0.44)",
                    border: "1px solid rgba(248, 113, 113, 0.9)",
                    borderRadius: 2,
                    padding: 0,
                    zIndex: 3,
                    cursor: onRemoveWordCut ? "pointer" : "default",
                  }}
                />
              );
            })}
          </div>

          {/* Track 2: Hook Block with Right Resize Handle */}
          <div
            className="mt-lane mt-lane-hook"
            onClick={(e) => seekFromClientX(e.clientX, e.currentTarget)}
            style={{
              position: "relative",
              height: 28,
              borderBottom: "1px solid var(--border-subtle)",
              cursor: "pointer",
              overflow: "hidden",
            }}
          >
            {clip.style.show_hook ? (
              <div
                style={{
                  position: "absolute",
                  top: 3,
                  bottom: 3,
                  left: 0,
                  width: `${clamp((effectiveHookDur / safeDuration) * 100, 3, 100)}%`,
                  background: "rgba(232, 106, 51, 0.34)",
                  border: "1px solid var(--accent)",
                  borderRadius: 4,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  paddingLeft: 6,
                  paddingRight: 10,
                  overflow: "hidden",
                  zIndex: 2,
                }}
              >
                <span
                  className="mono"
                  style={{
                    fontSize: 10.5,
                    fontWeight: 700,
                    color: "#ffe4d6",
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  Hook {effectiveHookDur.toFixed(1)}s
                </span>
                <div
                  role="separator"
                  aria-orientation="vertical"
                  aria-label="Geser untuk ubah durasi hook"
                  onPointerDown={startHookDrag}
                  onClick={(e) => e.stopPropagation()}
                  title="Tarik tepi kanan untuk atur durasi hook (1.5s - 6.0s)"
                  style={{
                    position: "absolute",
                    top: 0,
                    right: 0,
                    bottom: 0,
                    width: 10,
                    cursor: "ew-resize",
                    background: "rgba(232, 106, 51, 0.85)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                  }}
                >
                  <span style={{ width: 2, height: 10, borderRadius: 2, background: "#110d0b" }} />
                </div>
              </div>
            ) : (
              <span
                style={{
                  position: "absolute",
                  left: 8,
                  top: "50%",
                  transform: "translateY(-50%)",
                  fontSize: 11,
                  color: "var(--ink-muted)",
                }}
              >
                Hook nonaktif
              </span>
            )}
          </div>

          {/* Track 3: Camera Shots */}
          <div
            className="mt-lane mt-lane-camera"
            onClick={(e) => seekFromClientX(e.clientX, e.currentTarget)}
            style={{
              position: "relative",
              height: 30,
              borderBottom: "1px solid var(--border-subtle)",
              cursor: "pointer",
              overflow: "hidden",
            }}
          >
            {cameraShots.length > 0 ? (
              cameraShots.map((shot, idx) => {
                const s = clamp(shot.start_offset, 0, safeDuration);
                const e = clamp(shot.end_offset, s, safeDuration);
                const wPct = Math.max(1.5, ((e - s) / safeDuration) * 100);
                const theme = CAMERA_MODE_COLORS[shot.mode] ?? CAMERA_MODE_COLORS.single;
                return (
                  <button
                    key={`${shot.start_offset}-${idx}`}
                    type="button"
                    onClick={(ev) => {
                      ev.stopPropagation();
                      onCycleCameraShot(idx);
                    }}
                    title={`${theme.short} (${shot.label || "Auto"}: ${formatTimecode(s)} - ${formatTimecode(e)}). Klik untuk ganti mode kamera.`}
                    aria-label={`Segmen kamera ${idx + 1}: ${theme.short}. Klik untuk ganti mode.`}
                    style={{
                      position: "absolute",
                      top: 3,
                      bottom: 3,
                      left: `${(s / safeDuration) * 100}%`,
                      width: `calc(${wPct}% - 1px)`,
                      background: theme.bg,
                      border: `1px solid ${theme.border}`,
                      color: theme.text,
                      borderRadius: 3,
                      padding: "0 5px",
                      fontSize: 10,
                      fontWeight: 700,
                      textAlign: "left",
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      zIndex: 2,
                    }}
                  >
                    {theme.short}
                  </button>
                );
              })
            ) : (
              <span
                style={{
                  position: "absolute",
                  left: 8,
                  top: "50%",
                  transform: "translateY(-50%)",
                  fontSize: 11,
                  color: "var(--ink-muted)",
                }}
              >
                Kamera: {clip.style.podcast_framing || "auto-director"} (belum ada shot terdeteksi)
              </span>
            )}
          </div>

          {/* Track 4: B-Roll Cues (Draggable & Resizable) */}
          <div
            className="mt-lane mt-lane-broll"
            onClick={(e) => seekFromClientX(e.clientX, e.currentTarget)}
            style={{
              position: "relative",
              height: 32,
              cursor: "pointer",
              overflow: "hidden",
            }}
          >
            {brollCues.length > 0 ? (
              brollCues.map((cue, idx) => {
                const isDrafting = draftBroll?.cueId === cue.id;
                const s = clamp(isDrafting ? draftBroll.start : cue.start_offset, 0, safeDuration);
                const e = clamp(isDrafting ? draftBroll.end : cue.end_offset, s + 0.1, safeDuration);
                const wPct = Math.max(2.4, ((e - s) / safeDuration) * 100);
                const isReady = cue.status === "ready";
                const isErr = cue.status === "error";
                const bg = isErr
                  ? "rgba(232, 92, 92, 0.3)"
                  : isReady
                    ? "rgba(59, 178, 115, 0.34)"
                    : "rgba(240, 180, 59, 0.28)";
                const border = isErr
                  ? "rgba(232, 92, 92, 0.85)"
                  : isReady
                    ? "rgba(59, 178, 115, 0.85)"
                    : "rgba(240, 180, 59, 0.85)";
                return (
                  <div
                    key={cue.id}
                    onPointerDown={(ev) => startBrollDrag(ev, cue, "move")}
                    onClick={(ev) => ev.stopPropagation()}
                    title={`B-Roll #${idx + 1}: ${cue.prompt || cue.stock_query || "Visual"} (${formatTimecode(s)} - ${formatTimecode(e)}). Geser untuk pindah posisi atau tarik tepi kiri/kanan.`}
                    style={{
                      position: "absolute",
                      top: 3,
                      bottom: 3,
                      left: `${(s / safeDuration) * 100}%`,
                      width: `${wPct}%`,
                      background: bg,
                      border: `1px solid ${border}`,
                      borderRadius: 4,
                      display: "flex",
                      alignItems: "center",
                      padding: "0 9px",
                      cursor: isDrafting ? "grabbing" : "grab",
                      overflow: "hidden",
                      zIndex: isDrafting ? 4 : 2,
                    }}
                  >
                    <div
                      role="separator"
                      aria-orientation="vertical"
                      aria-label={`Ubah awal B-Roll ${idx + 1}`}
                      onPointerDown={(ev) => startBrollDrag(ev, cue, "left")}
                      style={{
                        position: "absolute",
                        left: 0,
                        top: 0,
                        bottom: 0,
                        width: 7,
                        cursor: "ew-resize",
                        background: "rgba(255, 255, 255, 0.14)",
                      }}
                    />
                    <span
                      style={{
                        fontSize: 10,
                        fontWeight: 700,
                        color: "var(--ink-primary)",
                        whiteSpace: "nowrap",
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        pointerEvents: "none",
                      }}
                    >
                      B{idx + 1}: {cue.prompt || cue.stock_query || "B-Roll"}
                    </span>
                    <div
                      role="separator"
                      aria-orientation="vertical"
                      aria-label={`Ubah akhir B-Roll ${idx + 1}`}
                      onPointerDown={(ev) => startBrollDrag(ev, cue, "right")}
                      style={{
                        position: "absolute",
                        right: 0,
                        top: 0,
                        bottom: 0,
                        width: 7,
                        cursor: "ew-resize",
                        background: "rgba(255, 255, 255, 0.14)",
                      }}
                    />
                  </div>
                );
              })
            ) : (
              <span
                style={{
                  position: "absolute",
                  left: 8,
                  top: "50%",
                  transform: "translateY(-50%)",
                  fontSize: 11,
                  color: "var(--ink-muted)",
                }}
              >
                Belum ada B-Roll di klip ini
              </span>
            )}
          </div>

          {/* Synchronized Vertical Playhead */}
          <div
            className="mt-playhead"
            aria-hidden="true"
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: `${clamp(playheadPct, 0, 100)}%`,
              width: 2,
              background: "var(--accent)",
              zIndex: 10,
              pointerEvents: "none",
              boxShadow: "0 0 8px rgba(232, 106, 51, 0.65)",
            }}
          >
            <div
              style={{
                position: "absolute",
                top: 0,
                left: -4,
                width: 10,
                height: 7,
                background: "var(--accent)",
                borderRadius: "2px 2px 4px 4px",
              }}
            />
          </div>
        </div>
      </div>
    </section>
  );
}

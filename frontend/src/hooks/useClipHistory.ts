import { useCallback, useEffect, useRef, useState } from "react";

const MAX_HISTORY_ENTRIES = 40;

function cloneSnapshot<T>(value: T): T {
  try {
    if (typeof structuredClone === "function") {
      return structuredClone(value);
    }
  } catch {
    // Fallback to JSON deep copy below
  }
  return JSON.parse(JSON.stringify(value)) as T;
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") {
    return true;
  }
  if (target.isContentEditable) return true;
  return Boolean(target.closest('[contenteditable="true"]'));
}

export interface ClipHistoryState<T> {
  past: T[];
  future: T[];
  canUndo: boolean;
  canRedo: boolean;
  historyCount: number;
  pushSnapshot: (snapshot: T) => void;
  undo: (currentSnapshot?: T | null) => T | null;
  redo: (currentSnapshot?: T | null) => T | null;
  clearHistory: () => void;
}

export function useClipHistory<T>(
  clipId: string | null,
  initialSnapshot: T | null,
): ClipHistoryState<T> {
  const [stacks, setStacks] = useState<{ past: T[]; future: T[] }>({
    past: [],
    future: [],
  });
  const stacksRef = useRef<{ past: T[]; future: T[] }>({ past: [], future: [] });
  const latestSnapshotRef = useRef<T | null>(initialSnapshot);
  const lastClipIdRef = useRef<string | null>(clipId);

  // Track latest live snapshot so undo/redo can store current state without stale closures
  latestSnapshotRef.current = initialSnapshot;

  useEffect(() => {
    if (lastClipIdRef.current !== clipId) {
      lastClipIdRef.current = clipId;
      const empty = { past: [] as T[], future: [] as T[] };
      stacksRef.current = empty;
      setStacks(empty);
    }
  }, [clipId]);

  const pushSnapshot = useCallback((snapshot: T) => {
    const cloned = cloneSnapshot(snapshot);
    const nextPast = [...stacksRef.current.past, cloned];
    if (nextPast.length > MAX_HISTORY_ENTRIES) {
      nextPast.splice(0, nextPast.length - MAX_HISTORY_ENTRIES);
    }
    const next = { past: nextPast, future: [] as T[] };
    stacksRef.current = next;
    setStacks(next);
  }, []);

  const undo = useCallback((currentSnapshot?: T | null): T | null => {
    const curStacks = stacksRef.current;
    if (curStacks.past.length === 0) return null;

    const previous = curStacks.past[curStacks.past.length - 1];
    const nextPast = curStacks.past.slice(0, -1);
    const liveCurrent = currentSnapshot !== undefined ? currentSnapshot : latestSnapshotRef.current;
    const nextFuture =
      liveCurrent !== null && liveCurrent !== undefined
        ? [cloneSnapshot(liveCurrent), ...curStacks.future].slice(0, MAX_HISTORY_ENTRIES)
        : curStacks.future;

    const restored = cloneSnapshot(previous);
    latestSnapshotRef.current = restored;

    const next = { past: nextPast, future: nextFuture };
    stacksRef.current = next;
    setStacks(next);
    return restored;
  }, []);

  const redo = useCallback((currentSnapshot?: T | null): T | null => {
    const curStacks = stacksRef.current;
    if (curStacks.future.length === 0) return null;

    const [nextTarget, ...restFuture] = curStacks.future;
    const liveCurrent = currentSnapshot !== undefined ? currentSnapshot : latestSnapshotRef.current;
    const nextPast =
      liveCurrent !== null && liveCurrent !== undefined
        ? [...curStacks.past, cloneSnapshot(liveCurrent)].slice(-MAX_HISTORY_ENTRIES)
        : curStacks.past;

    const restored = cloneSnapshot(nextTarget);
    latestSnapshotRef.current = restored;

    const next = { past: nextPast, future: restFuture };
    stacksRef.current = next;
    setStacks(next);
    return restored;
  }, []);

  const clearHistory = useCallback(() => {
    const empty = { past: [] as T[], future: [] as T[] };
    stacksRef.current = empty;
    setStacks(empty);
  }, []);

  return {
    past: stacks.past,
    future: stacks.future,
    canUndo: stacks.past.length > 0,
    canRedo: stacks.future.length > 0,
    historyCount: stacks.past.length,
    pushSnapshot,
    undo,
    redo,
    clearHistory,
  };
}

export function useUndoRedoShortcut(
  onUndo: () => void,
  onRedo: () => void,
  enabled = true,
): void {
  const undoRef = useRef(onUndo);
  const redoRef = useRef(onRedo);
  undoRef.current = onUndo;
  redoRef.current = onRedo;

  useEffect(() => {
    if (!enabled) return;

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey) return;
      if (!(event.metaKey || event.ctrlKey)) return;
      if (isEditableTarget(event.target)) return;

      const key = event.key.toLowerCase();
      if (key === "z" && !event.shiftKey) {
        event.preventDefault();
        undoRef.current();
      } else if ((key === "z" && event.shiftKey) || (key === "y" && event.ctrlKey && !event.metaKey)) {
        event.preventDefault();
        redoRef.current();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [enabled]);
}

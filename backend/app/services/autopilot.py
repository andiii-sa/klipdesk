from __future__ import annotations

import asyncio
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from app import events
from app.config import load_settings
from app.models import BatchJobItem
from app.store import (
    clear_finished_batch_jobs,
    delete_batch_job,
    get_batch_job,
    list_batch_jobs,
    save_batch_job,
    utc_now_iso,
)

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".mkv", ".webm", ".m4v"})
WATCH_POLL_INTERVAL_SEC: float = 15.0

RunJobCallback = Callable[[BatchJobItem], Awaitable[Optional[str]]]


def _emit_autopilot_event(reason: str, job_id: Optional[str] = None) -> None:
    payload: dict[str, Any] = {"reason": reason}
    if job_id:
        payload["job_id"] = job_id
    pub_fn = getattr(events, "publish_event", None) or getattr(events, "publish", None)
    if callable(pub_fn):
        try:
            pub_fn("autopilot_updated", payload)
        except Exception:
            pass


class AutopilotManager:
    """Singleton batch queue & watch-folder Auto-Pilot manager."""

    def __init__(self) -> None:
        self._run_job_callback: Optional[RunJobCallback] = None
        self._worker_task: Optional[asyncio.Task[Any]] = None
        self._watcher_task: Optional[asyncio.Task[Any]] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._wake_event: Optional[asyncio.Event] = None
        self._seen_files: dict[str, tuple[int, float]] = {}
        self._running: bool = False

    def set_run_job_callback(self, callback: Optional[RunJobCallback]) -> None:
        self._run_job_callback = callback

    @property
    def is_running(self) -> bool:
        return self._running

    def list_jobs(self) -> list[BatchJobItem]:
        return list_batch_jobs()

    def enqueue_jobs(self, items: list[dict[str, Any]]) -> list[BatchJobItem]:
        created: list[BatchJobItem] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            source_type = str(raw.get("source_type") or "file").strip()
            if source_type not in ("youtube", "file"):
                source_type = "file"
            source = str(raw.get("source") or "").strip()
            if not source:
                continue
            try:
                target_clips = max(1, min(12, int(raw.get("target_clips", 5))))
            except (TypeError, ValueError):
                target_clips = 5
            try:
                auto_render_top_n = max(0, min(12, int(raw.get("auto_render_top_n", 0))))
            except (TypeError, ValueError):
                auto_render_top_n = 0
            brand_kit_id = raw.get("brand_kit_id")
            if brand_kit_id is not None:
                brand_kit_id = str(brand_kit_id).strip() or None

            now = utc_now_iso()
            job = BatchJobItem(
                id=uuid.uuid4().hex[:10],
                source_type=source_type,  # type: ignore[arg-type]
                source=source,
                target_clips=target_clips,
                brand_kit_id=brand_kit_id,
                auto_render_top_n=auto_render_top_n,
                status="queued",
                message="Menunggu giliran di antrean Auto-Pilot...",
                created_at=now,
                updated_at=now,
            )
            save_batch_job(job)
            created.append(job)

        if created:
            self._signal_wake()
            _emit_autopilot_event("enqueued", created[0].id)
        return created

    def cancel_or_delete_job(self, job_id: str) -> bool:
        deleted = delete_batch_job(job_id)
        if deleted:
            _emit_autopilot_event("deleted", job_id)
        return deleted

    def clear_finished_jobs(self) -> int:
        removed = clear_finished_batch_jobs()
        if removed > 0:
            _emit_autopilot_event("cleared")
        return removed

    def _signal_wake(self) -> None:
        if self._wake_event is not None:
            try:
                self._wake_event.set()
            except RuntimeError:
                pass

    def _is_file_stable(self, path: Path, stability_wait_sec: float = 0.08) -> Optional[tuple[int, float]]:
        """Verify file exists, is non-empty, and its byte size does not change (not mid-copy)."""
        try:
            st1 = path.stat()
        except OSError:
            return None
        if st1.st_size <= 0:
            return None

        if stability_wait_sec > 0:
            time.sleep(stability_wait_sec)
            try:
                st2 = path.stat()
            except OSError:
                return None
            if st2.st_size != st1.st_size or st2.st_mtime != st1.st_mtime:
                return None
            return (st2.st_size, st2.st_mtime)

        return (st1.st_size, st1.st_mtime)

    def scan_watch_folder_once(
        self,
        folder_path: Optional[str] = None,
        brand_kit_id: Optional[str] = None,
        auto_render_top_n: Optional[int] = None,
        target_clips: int = 5,
        stability_wait_sec: float = 0.08,
    ) -> list[BatchJobItem]:
        """Scan watch folder once and enqueue any newly detected, stable video files without duplicates."""
        settings = load_settings()
        if folder_path is None:
            if not settings.watch_folder_enabled:
                return []
            folder_path = settings.watch_folder_path
            if brand_kit_id is None:
                brand_kit_id = settings.watch_folder_brand_kit_id
            if auto_render_top_n is None:
                auto_render_top_n = settings.watch_folder_auto_render_top_n
        else:
            if auto_render_top_n is None:
                auto_render_top_n = settings.watch_folder_auto_render_top_n

        raw_dir = (folder_path or "").strip()
        if not raw_dir:
            return []

        watch_dir = Path(raw_dir).expanduser()
        if not watch_dir.exists() or not watch_dir.is_dir():
            return []

        # Deduplicate against both in-memory cache and persisted batch_jobs in SQLite
        existing_sources: set[str] = set()
        for existing_job in list_batch_jobs():
            if existing_job.source_type == "file" and existing_job.source:
                try:
                    existing_sources.add(str(Path(existing_job.source).expanduser().resolve()))
                except OSError:
                    existing_sources.add(existing_job.source)

        new_items: list[dict[str, Any]] = []
        pending_marks: list[tuple[str, tuple[int, float]]] = []

        try:
            entries = sorted(watch_dir.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return []

        for entry in entries:
            if entry.name.startswith(".") or not entry.is_file():
                continue
            if entry.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            try:
                resolved = str(entry.resolve())
            except OSError:
                resolved = str(entry)

            if resolved in existing_sources:
                try:
                    st = entry.stat()
                    self._seen_files[resolved] = (st.st_size, st.st_mtime)
                except OSError:
                    pass
                continue

            stable_sig = self._is_file_stable(entry, stability_wait_sec=stability_wait_sec)
            if stable_sig is None:
                continue

            if self._seen_files.get(resolved) == stable_sig:
                continue

            pending_marks.append((resolved, stable_sig))
            new_items.append(
                {
                    "source_type": "file",
                    "source": resolved,
                    "target_clips": target_clips,
                    "brand_kit_id": brand_kit_id,
                    "auto_render_top_n": auto_render_top_n or 0,
                }
            )

        if not new_items:
            return []

        enqueued = self.enqueue_jobs(new_items)
        for resolved, sig in pending_marks:
            self._seen_files[resolved] = sig
        return enqueued

    def start_worker(self, run_job_callback: Optional[RunJobCallback] = None) -> None:
        if run_job_callback is not None:
            self._run_job_callback = run_job_callback

        if self._running and self._worker_task and not self._worker_task.done():
            return

        self._stop_event = asyncio.Event()
        self._wake_event = asyncio.Event()
        self._running = True
        self._worker_task = asyncio.create_task(self._worker_loop(), name="klipdesk-autopilot-worker")
        self._watcher_task = asyncio.create_task(self._watch_folder_loop(), name="klipdesk-watch-folder")

    async def stop_worker(self) -> None:
        self._running = False
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wake_event is not None:
            self._wake_event.set()

        tasks = [t for t in (self._worker_task, self._watcher_task) if t is not None]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._worker_task = None
        self._watcher_task = None

    async def _worker_loop(self) -> None:
        while self._stop_event is not None and not self._stop_event.is_set():
            next_job = self._pick_next_queued_job()
            if next_job is None or self._run_job_callback is None:
                if self._wake_event is not None:
                    self._wake_event.clear()
                    try:
                        await asyncio.wait_for(self._wake_event.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
                else:
                    await asyncio.sleep(2.0)
                continue

            await self._execute_job(next_job)

    def _pick_next_queued_job(self) -> Optional[BatchJobItem]:
        for job in list_batch_jobs():
            if job.status == "queued":
                return job
        return None

    async def _execute_job(self, job: BatchJobItem) -> None:
        job.status = "running"
        job.error = None
        job.message = "Memproses video melalui pipeline Auto-Pilot..."
        save_batch_job(job)
        _emit_autopilot_event("started", job.id)

        try:
            assert self._run_job_callback is not None
            project_id = await self._run_job_callback(job)
            # Re-check if job was deleted while running
            latest = get_batch_job(job.id)
            if latest is None:
                return
            if project_id:
                latest.project_id = str(project_id)
            latest.status = "done"
            latest.error = None
            latest.message = "Selesai diproses Auto-Pilot."
            save_batch_job(latest)
            _emit_autopilot_event("done", latest.id)
        except Exception as exc:
            latest = get_batch_job(job.id)
            if latest is None:
                return
            latest.status = "error"
            latest.error = str(exc)
            latest.message = f"Gagal: {str(exc)[:180]}"
            save_batch_job(latest)
            _emit_autopilot_event("error", latest.id)

    async def _watch_folder_loop(self) -> None:
        while self._stop_event is not None and not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self.scan_watch_folder_once)
            except Exception:
                pass

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=WATCH_POLL_INTERVAL_SEC)
            except asyncio.TimeoutError:
                continue


autopilot_manager = AutopilotManager()

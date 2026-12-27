from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any


class EventBus:
    """Thread-safe async pub/sub bus for real-time Server-Sent Events (SSE)."""

    def __init__(self, max_queue_size: int = 256) -> None:
        self._max_queue_size = max_queue_size
        self._lock = threading.Lock()
        self._subscribers: dict[asyncio.Queue[dict[str, Any]], asyncio.AbstractEventLoop] = {}

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subscribers[q] = loop
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers.pop(q, None)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    @staticmethod
    def _enqueue_drop_oldest(q: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        """Publish an event to all subscribers. Safe to call from sync threads or async coroutines."""
        event: dict[str, Any] = {
            "type": event_type,
            "data": data,
            "ts": round(time.time(), 3),
        }
        with self._lock:
            items = list(self._subscribers.items())

        if not items:
            return

        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        dead: list[asyncio.Queue[dict[str, Any]]] = []
        for q, sub_loop in items:
            if sub_loop.is_closed():
                dead.append(q)
                continue
            if running_loop is sub_loop:
                self._enqueue_drop_oldest(q, event)
            else:
                try:
                    sub_loop.call_soon_threadsafe(self._enqueue_drop_oldest, q, event)
                except RuntimeError:
                    dead.append(q)

        if dead:
            with self._lock:
                for q in dead:
                    self._subscribers.pop(q, None)


event_bus = EventBus()


def subscribe() -> asyncio.Queue[dict[str, Any]]:
    return event_bus.subscribe()


def unsubscribe(q: asyncio.Queue[dict[str, Any]]) -> None:
    event_bus.unsubscribe(q)


def publish(event_type: str, data: dict[str, Any]) -> None:
    event_bus.publish(event_type, data)


def format_sse(event: dict[str, Any]) -> str:
    ev_type = str(event.get("type") or "message")
    payload = json.dumps(event.get("data") or {}, ensure_ascii=False)
    return f"event: {ev_type}\ndata: {payload}\n\n"

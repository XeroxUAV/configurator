"""Thread-safe ring buffer and zero-lag async pub/sub hub for real-time FC logs."""

import asyncio
import contextlib
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from real_time_cam.domain.fc_logs import (
    DEFAULT_LOG_RING_CAPACITY,
    FcLogEntry,
    RawFcLogEvent,
)

SUBSCRIBER_QUEUE_MAX: Final[int] = 256


def default_utc_ms_now() -> str:
    """Return UTC ISO-8601 timestamp with millisecond precision."""
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _push_bounded(queue: asyncio.Queue[FcLogEntry], entry: FcLogEntry) -> None:
    """Enqueue ``entry`` on the event loop thread, dropping oldest if full."""
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(entry)


@dataclass(frozen=True, slots=True, eq=False)
class FcLogSubscription:
    """Active subscriber handle bundling initial backlog and live async queue."""

    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[FcLogEntry]
    backlog: tuple[FcLogEntry, ...]


class FcLogHub:
    """Bounded O(1)-memory log buffer with thread-safe asyncio fan-out."""

    def __init__(
        self,
        capacity: int = DEFAULT_LOG_RING_CAPACITY,
        utc_clock: Callable[[], str] = default_utc_ms_now,
    ) -> None:
        """Create an empty log hub with ``capacity`` max retained entries."""
        self._entries: deque[FcLogEntry] = deque(maxlen=capacity)
        self._utc_clock = utc_clock
        self._lock = threading.Lock()
        self._next_seq: int = 1
        self._subscribers: set[FcLogSubscription] = set()

    def publish(self, event: RawFcLogEvent) -> FcLogEntry:
        """Record ``event`` from any thread and push immediately to subscribers."""
        timestamp_iso = self._utc_clock()
        with self._lock:
            entry = FcLogEntry(
                seq=self._next_seq,
                timestamp_iso=timestamp_iso,
                severity=event.severity,
                source=event.source,
                text=event.text,
            )
            self._next_seq += 1
            self._entries.append(entry)
            targets = tuple(self._subscribers)
        for sub in targets:
            with contextlib.suppress(RuntimeError):
                sub.loop.call_soon_threadsafe(_push_bounded, sub.queue, entry)
        return entry

    def get_entries_after(
        self, after_seq: int = 0
    ) -> tuple[tuple[FcLogEntry, ...], int]:
        """Return buffered entries with ``seq > after_seq`` and latest seq."""
        with self._lock:
            matched = tuple(item for item in self._entries if item.seq > after_seq)
            latest_seq = self._next_seq - 1
        return matched, latest_seq

    def subscribe(self, after_seq: int = 0) -> FcLogSubscription:
        """Atomically snapshot backlog ``seq > after_seq`` and open live queue."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[FcLogEntry] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX)
        with self._lock:
            backlog = tuple(item for item in self._entries if item.seq > after_seq)
            sub = FcLogSubscription(loop=loop, queue=queue, backlog=backlog)
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, subscription: FcLogSubscription) -> None:
        """Detach ``subscription`` so no further entries are pushed to it."""
        with self._lock:
            self._subscribers.discard(subscription)

    def clear(self) -> None:
        """Clear buffered history while keeping sequence numbers monotonic."""
        with self._lock:
            self._entries.clear()

"""Application service turning raw link state into a 10 Hz telemetry stream."""

import asyncio
from collections.abc import Callable
from typing import Final

from real_time_cam.domain.ports import VehicleLinkPort
from real_time_cam.domain.telemetry import (
    TELEMETRY_PERIOD_S,
    TelemetryFrame,
    compute_link_state,
)

# A slow browser must see fresh data, not a backlog: keep only two frames.
SUBSCRIBER_QUEUE_MAX_FRAMES: Final[int] = 2

MonotonicClock = Callable[[], float]
TelemetryQueue = asyncio.Queue[TelemetryFrame]


class VehicleMonitor:
    """Samples the vehicle link and fans frames out to subscribers."""

    def __init__(self, link: VehicleLinkPort, clock: MonotonicClock) -> None:
        """Create a monitor.

        Args:
            link: Source of vehicle snapshots.
            clock: Returns monotonic time in seconds (injectable for tests).
        """
        self._link = link
        self._clock = clock
        self._subscribers: set[TelemetryQueue] = set()

    def build_frame(self) -> TelemetryFrame:
        """Build one frame from the newest snapshot without side effects."""
        snapshot = self._link.get_latest_snapshot()
        packet_loss_percent = self._link.get_packet_loss_percent()
        if snapshot is None:
            return TelemetryFrame(
                link_state=compute_link_state(None),
                snapshot=None,
                data_age_s=None,
                packet_loss_percent=packet_loss_percent,
            )
        now_s = self._clock()
        return TelemetryFrame(
            link_state=compute_link_state(now_s - snapshot.heartbeat_at_monotonic_s),
            snapshot=snapshot,
            data_age_s=now_s - snapshot.received_at_monotonic_s,
            packet_loss_percent=packet_loss_percent,
        )

    def subscribe(self) -> TelemetryQueue:
        """Register a new subscriber and return its bounded frame queue."""
        queue: TelemetryQueue = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX_FRAMES)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: TelemetryQueue) -> None:
        """Remove a subscriber; unknown queues are ignored."""
        self._subscribers.discard(queue)

    def publish_frame(self) -> None:
        """Push one fresh frame to every subscriber, dropping their oldest."""
        frame = self.build_frame()
        for queue in self._subscribers:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(frame)

    async def run(self) -> None:
        """Publish frames at ``TELEMETRY_RATE_HZ`` until the task is cancelled."""
        while True:
            self.publish_frame()
            await asyncio.sleep(TELEMETRY_PERIOD_S)

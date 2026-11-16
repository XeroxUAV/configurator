"""Tests for VehicleMonitor using the fake link and an injected clock."""

import asyncio
import contextlib

from real_time_cam.application.vehicle_monitor import (
    SUBSCRIBER_QUEUE_MAX_FRAMES,
    VehicleMonitor,
)
from real_time_cam.domain.telemetry import (
    HEARTBEAT_LOST_AFTER_S,
    HEARTBEAT_STALE_AFTER_S,
    LinkState,
    VehicleSnapshot,
)
from real_time_cam.infrastructure.mavlink.fake_link import (
    DemoVehicleLink,
    FakeVehicleLink,
)

HEARTBEAT_TIME_S: float = 100.0
LAST_MESSAGE_TIME_S: float = 100.4
SMALL_DELAY_S: float = 0.5
REPORTED_LOSS_PERCENT: float = 2.5


class ManualClock:
    """Clock advanced by hand so time-based rules are deterministic."""

    def __init__(self, now_s: float) -> None:
        self.now_s = now_s

    def __call__(self) -> float:
        return self.now_s


def _make_snapshot() -> VehicleSnapshot:
    return VehicleSnapshot(
        is_armed=False,
        flight_mode_name="STABILIZE",
        heartbeat_at_monotonic_s=HEARTBEAT_TIME_S,
        received_at_monotonic_s=LAST_MESSAGE_TIME_S,
    )


def _make_monitor(clock: ManualClock) -> tuple[FakeVehicleLink, VehicleMonitor]:
    link = FakeVehicleLink()
    return link, VehicleMonitor(link=link, clock=clock)


def test_build_frame_is_disconnected_before_first_heartbeat() -> None:
    """Verify an empty link yields a DISCONNECTED frame without a snapshot."""
    link, monitor = _make_monitor(ManualClock(HEARTBEAT_TIME_S))
    link.set_packet_loss_percent(REPORTED_LOSS_PERCENT)

    frame = monitor.build_frame()

    assert frame.link_state is LinkState.DISCONNECTED
    assert frame.snapshot is None
    assert frame.data_age_s is None
    assert frame.packet_loss_percent == REPORTED_LOSS_PERCENT


def test_link_goes_stale_then_disconnected_then_recovers() -> None:
    """Verify heartbeat loss and recovery walk through all three states."""
    clock = ManualClock(HEARTBEAT_TIME_S + SMALL_DELAY_S)
    link, monitor = _make_monitor(clock)
    link.set_snapshot(_make_snapshot())

    online_frame = monitor.build_frame()
    clock.now_s = HEARTBEAT_TIME_S + HEARTBEAT_STALE_AFTER_S
    stale_frame = monitor.build_frame()
    clock.now_s = HEARTBEAT_TIME_S + HEARTBEAT_LOST_AFTER_S
    lost_frame = monitor.build_frame()
    link.set_snapshot(
        VehicleSnapshot(
            is_armed=True,
            flight_mode_name="LOITER",
            heartbeat_at_monotonic_s=clock.now_s,
            received_at_monotonic_s=clock.now_s,
        )
    )
    recovered_frame = monitor.build_frame()

    assert online_frame.link_state is LinkState.ONLINE
    assert online_frame.data_age_s is not None
    assert abs(online_frame.data_age_s - 0.1) < 1e-9  # noqa: PLR2004
    assert stale_frame.link_state is LinkState.STALE
    assert lost_frame.link_state is LinkState.DISCONNECTED
    assert lost_frame.snapshot is not None
    assert recovered_frame.link_state is LinkState.ONLINE


def test_slow_subscriber_keeps_only_newest_frames() -> None:
    """Verify a full subscriber queue drops its oldest frame, not the newest."""
    clock = ManualClock(HEARTBEAT_TIME_S)
    link, monitor = _make_monitor(clock)
    link.set_snapshot(_make_snapshot())
    queue = monitor.subscribe()
    publish_count = SUBSCRIBER_QUEUE_MAX_FRAMES + 3

    for step in range(publish_count):
        clock.now_s = HEARTBEAT_TIME_S + step
        monitor.publish_frame()

    assert queue.qsize() == SUBSCRIBER_QUEUE_MAX_FRAMES
    frames = [queue.get_nowait() for _ in range(SUBSCRIBER_QUEUE_MAX_FRAMES)]
    newest_age_s = (HEARTBEAT_TIME_S + publish_count - 1) - LAST_MESSAGE_TIME_S
    assert frames[-1].data_age_s == newest_age_s


def test_unsubscribed_queue_receives_nothing() -> None:
    """Verify publishing skips queues that unsubscribed."""
    _link, monitor = _make_monitor(ManualClock(HEARTBEAT_TIME_S))
    queue = monitor.subscribe()
    monitor.unsubscribe(queue)

    monitor.publish_frame()

    assert queue.empty()


def test_run_publishes_until_cancelled() -> None:
    """Verify the run loop delivers frames and stops cleanly on cancel."""

    async def scenario() -> LinkState:
        clock = ManualClock(HEARTBEAT_TIME_S)
        monitor = VehicleMonitor(link=DemoVehicleLink(clock=clock), clock=clock)
        queue = monitor.subscribe()
        task = asyncio.create_task(monitor.run())
        frame = await queue.get()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return frame.link_state

    assert asyncio.run(scenario()) is LinkState.ONLINE


def test_fake_and_demo_links_report_lifecycle_and_values() -> None:
    """Verify fake link start/stop flags and demo link synthetic output."""
    fake_link = FakeVehicleLink()
    fake_link.start()
    was_running = fake_link.is_running
    fake_link.stop()
    demo_link = DemoVehicleLink(clock=ManualClock(HEARTBEAT_TIME_S))
    demo_link.start()
    demo_link.stop()

    demo_snapshot = demo_link.get_latest_snapshot()

    assert was_running
    assert not fake_link.is_running
    assert demo_snapshot.flight_mode_name == "DEMO"
    assert not demo_snapshot.is_armed
    assert demo_link.get_packet_loss_percent() == 0.0

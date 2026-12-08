"""Tests for STATUSTEXT reassembly, FcLogHub ring buffer, and /ws/logs streaming."""

import asyncio
import threading

from fastapi import status
from fastapi.testclient import TestClient
from pymavlink.dialects.v20 import ardupilotmega as mavlink

from real_time_cam.application.fc_log_hub import FcLogHub
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.fc_logs import (
    FcLogSeverity,
    FcLogSource,
    RawFcLogEvent,
    severity_from_mavlink,
)
from real_time_cam.domain.telemetry import VehicleSnapshot
from real_time_cam.infrastructure.mavlink.fake_link import FakeVehicleLink
from real_time_cam.infrastructure.mavlink.pymavlink_link import (
    PymavlinkLink,
    create_pymavlink_decoder,
)
from real_time_cam.infrastructure.mavlink.statustext_assembler import (
    AutopilotTransitionTracker,
    StatustextChunkAssembler,
)
from real_time_cam.presentation.api.app import ApiDependencies, create_app

RING_TEST_CAPACITY: int = 3
MULTI_CHUNK_ID: int = 42
UNKNOWN_SEVERITY_CODE: int = 99
EXPECTED_TWO_EVENTS: int = 2


def _snap(*, armed: bool = False, mode: str = "STABILIZE") -> VehicleSnapshot:
    return VehicleSnapshot(
        is_armed=armed,
        flight_mode_name=mode,
        heartbeat_at_monotonic_s=10.0,
        received_at_monotonic_s=10.0,
        battery_voltage_v=16.0,
        battery_remaining_percent=80,
        roll_rad=0.0,
        pitch_rad=0.0,
        yaw_rad=0.0,
        latitude_deg=None,
        longitude_deg=None,
        relative_altitude_m=0.0,
        ground_speed_mps=0.0,
    )


def test_statustext_assembler_handles_single_and_multichunk_v2() -> None:
    assembler = StatustextChunkAssembler()
    single = assembler.feed(
        mavlink.MAV_SEVERITY_WARNING, b"PreArm: Compass not healthy\x00\x00"
    )
    assert single is not None
    assert single.severity == FcLogSeverity.WARNING
    assert single.text == "PreArm: Compass not healthy"

    part0 = "A" * 50
    part1 = "B" * 18
    assert assembler.feed(mavlink.MAV_SEVERITY_ERROR, part0, MULTI_CHUNK_ID, 0) is None
    joined = assembler.feed(mavlink.MAV_SEVERITY_ERROR, part1, MULTI_CHUNK_ID, 1)
    assert joined is not None
    assert joined.severity == FcLogSeverity.ERROR
    assert joined.text == part0 + part1


def test_severity_fallback_and_transition_tracker() -> None:
    assert severity_from_mavlink(UNKNOWN_SEVERITY_CODE) == FcLogSeverity.INFO

    tracker = AutopilotTransitionTracker()
    initial = tracker.observe(_snap(armed=False, mode="STABILIZE"))
    assert len(initial) == 1
    assert "STABILIZE" in initial[0].text

    assert tracker.observe(_snap(armed=False, mode="STABILIZE")) == ()

    both = tracker.observe(_snap(armed=True, mode="LOITER"))
    assert len(both) == EXPECTED_TWO_EVENTS
    assert both[0].severity == FcLogSeverity.WARNING

    disarmed = tracker.observe(_snap(armed=False, mode="LOITER"))
    assert len(disarmed) == 1
    assert disarmed[0].severity == FcLogSeverity.NOTICE


def test_fc_log_hub_ring_buffer_and_async_subscription() -> None:
    hub = FcLogHub(
        capacity=RING_TEST_CAPACITY, utc_clock=lambda: "2026-11-14T12:00:00.000Z"
    )
    for idx in range(1, 5):
        hub.publish(
            RawFcLogEvent(FcLogSeverity.INFO, FcLogSource.AUTOPILOT, f"msg-{idx}")
        )
    retained, latest_seq = hub.get_entries_after(0)
    assert len(retained) == RING_TEST_CAPACITY
    assert retained[0].text == "msg-2"
    assert latest_seq == 4  # noqa: PLR2004

    async def _exercise_live_sub() -> str:
        sub = hub.subscribe(after_seq=3)
        try:
            assert len(sub.backlog) == 1
            assert sub.backlog[0].text == "msg-4"
            worker = threading.Thread(
                target=lambda: hub.publish(
                    RawFcLogEvent(
                        FcLogSeverity.WARNING,
                        FcLogSource.AUTOPILOT,
                        "PreArm: Battery low",
                    )
                )
            )
            worker.start()
            worker.join()
            live_item = await asyncio.wait_for(sub.queue.get(), timeout=1.0)
            return live_item.text
        finally:
            hub.unsubscribe(sub)

    assert asyncio.run(_exercise_live_sub()) == "PreArm: Battery low"


def test_ws_and_http_logs_endpoints_stream_history_and_live_entries() -> None:
    link = FakeVehicleLink(clock=lambda: 10.0)
    monitor = VehicleMonitor(link=link, clock=lambda: 10.0)
    app = create_app(
        ApiDependencies(link=link, monitor=monitor, extra_allowed_origins=frozenset())
    )
    with TestClient(app) as client:
        link.emit_log(
            RawFcLogEvent(
                FcLogSeverity.INFO, FcLogSource.AUTOPILOT, "ArduCopter V4.5.7"
            )
        )
        rest_resp = client.get("/api/logs")
        assert rest_resp.status_code == status.HTTP_200_OK
        assert len(rest_resp.json()["entries"]) == 1

        with client.websocket_connect("/ws/logs?after_seq=0") as ws:
            history_frame = ws.receive_json()
            assert history_frame["frame_type"] == "history"
            assert history_frame["entries"][0]["text"] == "ArduCopter V4.5.7"

            link.emit_log(
                RawFcLogEvent(
                    FcLogSeverity.CRITICAL,
                    FcLogSource.AUTOPILOT,
                    "Battery Failsafe",
                )
            )
            live_frame = ws.receive_json()
            assert live_frame["frame_type"] == "entry"
            assert live_frame["entry"]["severity_label"] == "CRITICAL"
            assert live_frame["entry"]["text"] == "Battery Failsafe"

        del_resp = client.delete("/api/logs")
        assert del_resp.status_code == status.HTTP_200_OK
        assert del_resp.json()["entries"] == []


def test_pymavlink_link_forwards_statustext_to_log_sink() -> None:
    hb = mavlink.MAVLink_heartbeat_message(
        mavlink.MAV_TYPE_QUADROTOR,
        mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
        mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
        0,
        mavlink.MAV_STATE_STANDBY,
        3,
    )
    hb._header.srcSystem = 1
    hb._header.srcComponent = 1

    st = mavlink.MAVLink_statustext_message(
        mavlink.MAV_SEVERITY_WARNING, b"PreArm: Gyros not calibrated", 0, 0
    )
    st._header.srcSystem = 1
    st._header.srcComponent = 1

    incoming = [hb, st]

    class _MiniSender:
        def send(self, mavmsg: object) -> None:
            _ = mavmsg

    class _MiniConn:
        def __init__(self) -> None:
            self.mav = _MiniSender()

        def recv_match(self, *, blocking: bool, timeout: float) -> object | None:
            _ = (blocking, timeout)
            return incoming.pop(0) if incoming else None

        def packet_loss(self) -> float:
            return 0.0

        def close(self) -> None:
            pass

    received: list[RawFcLogEvent] = []
    done = threading.Event()

    def _sink(ev: RawFcLogEvent) -> None:
        received.append(ev)
        if ev.source == FcLogSource.AUTOPILOT:
            done.set()

    link = PymavlinkLink(
        open_connection=_MiniConn,
        decoder=create_pymavlink_decoder(),
        clock=lambda: 20.0,
    )
    link.set_log_sink(_sink)
    link.start()
    try:
        assert done.wait(timeout=1.0)
    finally:
        link.stop()

    texts = [item.text for item in received]
    assert any("Gyros not calibrated" in t for t in texts)

"""Tests for MAVLink decoding and the reader thread, with no real socket."""

import math
import threading
from collections.abc import Callable
from typing import Any

import pytest
from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink

from real_time_cam.infrastructure.mavlink import pymavlink_link
from real_time_cam.infrastructure.mavlink.pymavlink_link import (
    GCS_SOURCE_COMPONENT_ID,
    GCS_SOURCE_SYSTEM_ID,
    MAVLINK_DIALECT,
    PymavlinkLink,
    create_pymavlink_decoder,
    open_mavlink_connection,
)
from real_time_cam.infrastructure.mavlink.telemetry_decoder import TelemetryDecoder

VEHICLE_SYSTEM_ID: int = 1
AUTOPILOT_COMPONENT_ID: int = 1
GCS_SYSTEM_ID: int = 255
OTHER_VEHICLE_SYSTEM_ID: int = 2
COPTER_STABILIZE_MODE: int = 0
COPTER_LOITER_MODE: int = 5
ARMED_BASE_MODE: int = (
    mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED | mavlink.MAV_MODE_FLAG_SAFETY_ARMED
)
DISARMED_BASE_MODE: int = mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
BATTERY_MV: int = 15900
BATTERY_V: float = 15.9
BATTERY_PERCENT: int = 76
UNKNOWN_VOLTAGE_MV: int = 65535
UNKNOWN_REMAINING_PERCENT: int = -1
LATITUDE_DEGE7: int = 358012000
LONGITUDE_DEGE7: int = 513947000
RELATIVE_ALT_MM: int = 12500
NORTH_SPEED_CMPS: int = 300
EAST_SPEED_CMPS: int = 400
GROUND_SPEED_MPS: float = 5.0
ROLL_RAD: float = 0.1
PITCH_RAD: float = -0.2
YAW_RAD: float = 1.5
T0_S: float = 10.0
T1_S: float = 10.3
T_COOLDOWN_S: float = 11.0
T_SILENT_REBOOT_S: float = 15.0
LOSS_PERCENT: float = 4.0
WAIT_TIMEOUT_S: float = 2.0
IDLE_POLL_S: float = 0.01
MESSAGES_PER_WAKEUP_BURST: int = 5


def _stamp(message: Any, system_id: int = VEHICLE_SYSTEM_ID) -> Any:
    """Set the source address the way the MAVLink parser would."""
    message._header.srcSystem = system_id
    message._header.srcComponent = AUTOPILOT_COMPONENT_ID
    return message


def _heartbeat(
    base_mode: int = DISARMED_BASE_MODE,
    custom_mode: int = COPTER_STABILIZE_MODE,
    system_id: int = VEHICLE_SYSTEM_ID,
) -> Any:
    message = mavlink.MAVLink_heartbeat_message(
        mavlink.MAV_TYPE_QUADROTOR,
        mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
        base_mode,
        custom_mode,
        mavlink.MAV_STATE_STANDBY,
        3,
    )
    return _stamp(message, system_id)


def _gcs_heartbeat() -> Any:
    message = mavlink.MAVLink_heartbeat_message(
        mavlink.MAV_TYPE_GCS, mavlink.MAV_AUTOPILOT_INVALID, 0, 0, 0, 3
    )
    return _stamp(message, GCS_SYSTEM_ID)


def _sys_status(voltage_mv: int, remaining_percent: int) -> Any:
    message = mavlink.MAVLink_sys_status_message(
        0, 0, 0, 0, voltage_mv, 0, remaining_percent, 0, 0, 0, 0, 0, 0
    )
    return _stamp(message)


def _attitude(system_id: int = VEHICLE_SYSTEM_ID) -> Any:
    message = mavlink.MAVLink_attitude_message(
        0, ROLL_RAD, PITCH_RAD, YAW_RAD, 0.0, 0.0, 0.0
    )
    return _stamp(message, system_id)


def _global_position() -> Any:
    message = mavlink.MAVLink_global_position_int_message(
        0,
        LATITUDE_DEGE7,
        LONGITUDE_DEGE7,
        0,
        RELATIVE_ALT_MM,
        NORTH_SPEED_CMPS,
        EAST_SPEED_CMPS,
        0,
        0,
    )
    return _stamp(message)


def _decode_all(messages: list[Any]) -> TelemetryDecoder:
    decoder = create_pymavlink_decoder()
    for message in messages:
        decoder.decode(message, T0_S)
    return decoder


def test_decoder_ignores_everything_before_autopilot_heartbeat() -> None:
    """Verify GCS heartbeats and early telemetry never create a snapshot."""
    decoder = _decode_all([_gcs_heartbeat(), _attitude()])

    assert decoder.get_snapshot() is None
    assert decoder.get_vehicle_address() is None
    assert decoder.get_last_stream_at_s() is None


def test_decoder_reads_arming_and_mode_from_heartbeat() -> None:
    """Verify HEARTBEAT yields arming state, mode name and both timestamps."""
    decoder = _decode_all([_heartbeat()])
    decoder.decode(_heartbeat(ARMED_BASE_MODE, COPTER_LOITER_MODE), T1_S)

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.is_armed
    assert snapshot.flight_mode_name == "LOITER"
    assert snapshot.heartbeat_at_monotonic_s == T1_S
    assert snapshot.received_at_monotonic_s == T1_S
    assert decoder.get_vehicle_address() == (VEHICLE_SYSTEM_ID, AUTOPILOT_COMPONENT_ID)


def test_decoder_converts_wire_units_to_si() -> None:
    """Verify mV, degE7, mm and cm/s become V, deg, m and m/s."""
    decoder = _decode_all([_heartbeat(), _sys_status(BATTERY_MV, BATTERY_PERCENT)])
    decoder.decode(_attitude(), T1_S)
    decoder.decode(_global_position(), T1_S)

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.battery_voltage_v == pytest.approx(BATTERY_V)
    assert snapshot.battery_remaining_percent == BATTERY_PERCENT
    assert snapshot.roll_rad == pytest.approx(ROLL_RAD)
    assert snapshot.pitch_rad == pytest.approx(PITCH_RAD)
    assert snapshot.yaw_rad == pytest.approx(YAW_RAD)
    assert snapshot.latitude_deg == pytest.approx(LATITUDE_DEGE7 / 1e7)
    assert snapshot.longitude_deg == pytest.approx(LONGITUDE_DEGE7 / 1e7)
    assert snapshot.relative_altitude_m == pytest.approx(RELATIVE_ALT_MM / 1000)
    assert snapshot.ground_speed_mps == pytest.approx(GROUND_SPEED_MPS)
    assert snapshot.heartbeat_at_monotonic_s == T0_S
    assert snapshot.received_at_monotonic_s == T1_S
    assert decoder.get_last_stream_at_s() == T1_S


def test_decoder_maps_unknown_battery_sentinels_to_none() -> None:
    """Verify MAVLink 'unknown' sentinels do not leak out as fake numbers."""
    decoder = _decode_all(
        [_heartbeat(), _sys_status(UNKNOWN_VOLTAGE_MV, UNKNOWN_REMAINING_PERCENT)]
    )

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.battery_voltage_v is None
    assert snapshot.battery_remaining_percent is None


def test_decoder_ignores_other_vehicles_and_unknown_messages() -> None:
    """Verify only the first autopilot seen can change the snapshot."""
    foreign_heartbeat = _heartbeat(ARMED_BASE_MODE, system_id=OTHER_VEHICLE_SYSTEM_ID)
    unknown_message = _stamp(mavlink.MAVLink_system_time_message(0, 0))
    decoder = _decode_all(
        [
            _heartbeat(),
            foreign_heartbeat,
            _attitude(system_id=OTHER_VEHICLE_SYSTEM_ID),
            unknown_message,
        ]
    )

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert not snapshot.is_armed
    assert snapshot.roll_rad is None


class RecordingSender:
    """Fake ``connection.mav`` recording outbound stream-request messages."""

    def __init__(self) -> None:
        self.sent_messages: list[Any] = []

    def send(self, mavmsg: Any) -> None:
        self.sent_messages.append(mavmsg)


class ScriptedConnection:
    """Fake pymavlink connection replaying a fixed list of messages."""

    def __init__(self, messages: list[Any]) -> None:
        self._messages = list(messages)
        self._mav = RecordingSender()
        self.drained = threading.Event()
        self._idle = threading.Event()
        self.is_closed = False
        self.should_fail = False

    @property
    def mav(self) -> RecordingSender:
        return self._mav

    def recv_match(self, *, blocking: bool, timeout: float) -> Any | None:
        assert blocking
        if self._messages:
            return self._messages.pop(0)
        if self.should_fail:
            raise OSError("socket closed")
        self.drained.set()
        self._idle.wait(min(timeout, IDLE_POLL_S))
        return None

    def packet_loss(self) -> float:
        return LOSS_PERCENT

    def close(self) -> None:
        self.is_closed = True


def _make_link(
    connection: ScriptedConnection,
    clock: Callable[[], float] = lambda: T0_S,
) -> PymavlinkLink:
    return PymavlinkLink(
        open_connection=lambda: connection,
        decoder=create_pymavlink_decoder(),
        clock=clock,
    )


def test_link_thread_publishes_snapshot_and_wakes_uart_streams() -> None:
    """Verify start/stop lifecycle, snapshot hand-off and stream wake-up."""
    connection = ScriptedConnection([_heartbeat(), _attitude()])
    link = _make_link(connection)
    link.stop()

    link.start()
    link.start()
    assert connection.drained.wait(timeout=WAIT_TIMEOUT_S)
    snapshot = link.get_latest_snapshot()
    link.stop()
    link.stop()

    assert snapshot is not None
    assert snapshot.roll_rad == pytest.approx(ROLL_RAD)
    assert link.get_packet_loss_percent() == LOSS_PERCENT
    assert len(connection.mav.sent_messages) == MESSAGES_PER_WAKEUP_BURST
    assert connection.is_closed


def test_link_throttles_stream_requests_and_rewakes_after_fc_reboot() -> None:
    """Verify stream wake-up stops while streaming and fires again if FC reboots."""
    times = iter([T0_S, T1_S, T1_S, T_COOLDOWN_S, T_SILENT_REBOOT_S])
    messages = [
        _heartbeat(),  # T0_S -> 1st wake-up burst
        _heartbeat(),  # T1_S -> throttled (< cooldown)
        _attitude(),  # T1_S -> stream now active
        _heartbeat(),  # T_COOLDOWN_S -> skipped because stream is fresh
        _heartbeat(),  # T_SILENT_REBOOT_S -> stream silent > 3s -> 2nd wake-up burst
    ]
    connection = ScriptedConnection(messages)
    link = _make_link(connection, clock=lambda: next(times, T_SILENT_REBOOT_S))

    link.start()
    assert connection.drained.wait(timeout=WAIT_TIMEOUT_S)
    link.stop()

    assert len(connection.mav.sent_messages) == 2 * MESSAGES_PER_WAKEUP_BURST


def test_link_thread_survives_socket_error_by_exiting() -> None:
    """Verify a socket error ends the reader without raising into stop()."""
    connection = ScriptedConnection([_heartbeat()])
    connection.should_fail = True
    link = _make_link(connection)

    link.start()
    link.stop()

    assert connection.is_closed
    assert math.isclose(link.get_packet_loss_percent(), LOSS_PERCENT)


def test_open_mavlink_connection_requests_ardupilot_dialect_and_gcs_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify the factory sets dialect and GCS source IDs (255/190)."""
    calls: list[tuple[str, str, int, int]] = []
    sentinel = ScriptedConnection([])

    def fake_connect(
        url: str,
        dialect: str,
        source_system: int,
        source_component: int,
    ) -> ScriptedConnection:
        calls.append((url, dialect, source_system, source_component))
        return sentinel

    monkeypatch.setattr(mavutil, "mavlink_connection", fake_connect)

    connection = open_mavlink_connection("udpin:127.0.0.1:14550")

    assert connection is sentinel
    assert calls == [
        (
            "udpin:127.0.0.1:14550",
            MAVLINK_DIALECT,
            GCS_SOURCE_SYSTEM_ID,
            GCS_SOURCE_COMPONENT_ID,
        )
    ]
    assert pymavlink_link.DEFAULT_MAVLINK_URL.startswith("udpin:")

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
    TARGET_STREAM_INTERVALS_US,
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
BATTERY_CA: int = 1250
BATTERY_A: float = 12.5
BATTERY_PERCENT: int = 76
CPU_LOAD_DPERCENT: int = 345
CPU_LOAD_PERCENT: float = 34.5
CONSUMED_MAH: int = 840
UNKNOWN_VOLTAGE_MV: int = 65535
UNKNOWN_CURRENT_CA: int = -1
UNKNOWN_REMAINING_PERCENT: int = -1
LATITUDE_DEGE7: int = 358012000
LONGITUDE_DEGE7: int = 513947000
AMSL_ALT_MM: int = 1540000
RELATIVE_ALT_MM: int = 12500
NORTH_SPEED_CMPS: int = 300
EAST_SPEED_CMPS: int = 400
DOWN_SPEED_CMPS: int = -150
GROUND_SPEED_MPS: float = 5.0
CLIMB_RATE_MPS: float = 1.5
AIRSPEED_MPS: float = 6.2
THROTTLE_PERCENT: int = 48
GPS_FIX_3D: int = 3
GPS_SATS: int = 15
GPS_EPH: int = 85
GPS_HDOP: float = 0.85
VIBE_X: float = 3.2
VIBE_Y: float = 4.1
VIBE_Z: float = 5.8
TOTAL_CLIPS: int = 6
RAW_RSSI_HALF: int = 127
EXPECTED_RSSI_PERCENT: int = 50
WP_DIST_M: int = 42
ALT_ERR_M: float = -0.35
ROLL_RAD: float = 0.1
PITCH_RAD: float = -0.2
YAW_RAD: float = 1.5
ROLL_SPEED_RADPS: float = 0.05
PITCH_SPEED_RADPS: float = -0.04
YAW_SPEED_RADPS: float = 0.12
T0_S: float = 10.0
T1_S: float = 10.3
T_COOLDOWN_S: float = 11.0
T_SILENT_REBOOT_S: float = 15.0
PRE_REBOOT_BOOT_MS: int = 480_000
POST_REBOOT_BOOT_MS: int = 1_200
LOSS_PERCENT: float = 4.0
WAIT_TIMEOUT_S: float = 2.0
IDLE_POLL_S: float = 0.01
MESSAGES_PER_WAKEUP_BURST: int = 2 + len(TARGET_STREAM_INTERVALS_US)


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


def _sys_status(
    voltage_mv: int,
    remaining_percent: int,
    current_ca: int = BATTERY_CA,
    load_dpercent: int = CPU_LOAD_DPERCENT,
) -> Any:
    message = mavlink.MAVLink_sys_status_message(
        0,
        0,
        0,
        load_dpercent,
        voltage_mv,
        current_ca,
        remaining_percent,
        0,
        0,
        0,
        0,
        0,
        0,
    )
    return _stamp(message)


def _attitude(system_id: int = VEHICLE_SYSTEM_ID) -> Any:
    message = mavlink.MAVLink_attitude_message(
        0,
        ROLL_RAD,
        PITCH_RAD,
        YAW_RAD,
        ROLL_SPEED_RADPS,
        PITCH_SPEED_RADPS,
        YAW_SPEED_RADPS,
    )
    return _stamp(message, system_id)


def _global_position() -> Any:
    message = mavlink.MAVLink_global_position_int_message(
        0,
        LATITUDE_DEGE7,
        LONGITUDE_DEGE7,
        AMSL_ALT_MM,
        RELATIVE_ALT_MM,
        NORTH_SPEED_CMPS,
        EAST_SPEED_CMPS,
        DOWN_SPEED_CMPS,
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
    assert decoder.get_last_attitude_at_s() is None


def test_decoder_reads_arming_and_mode_from_heartbeat() -> None:
    """Verify HEARTBEAT yields arming state, mode name, state and timestamps."""
    decoder = _decode_all([_heartbeat()])
    decoder.decode(_heartbeat(ARMED_BASE_MODE, COPTER_LOITER_MODE), T1_S)

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.is_armed
    assert snapshot.flight_mode_name == "LOITER"
    assert snapshot.system_status_name == "STANDBY"
    assert snapshot.heartbeat_at_monotonic_s == T1_S
    assert snapshot.received_at_monotonic_s == T1_S
    assert decoder.get_vehicle_address() == (VEHICLE_SYSTEM_ID, AUTOPILOT_COMPONENT_ID)


def test_decoder_converts_core_wire_units_to_si() -> None:
    """Verify SYS_STATUS, BATTERY_STATUS, ATTITUDE, and GLOBAL_POSITION_INT decode."""
    batt_status = _stamp(
        mavlink.MAVLink_battery_status_message(
            0, 0, 0, 0, [0] * 10, 0, CONSUMED_MAH, -1, BATTERY_PERCENT
        )
    )
    decoder = _decode_all(
        [
            _heartbeat(),
            _sys_status(BATTERY_MV, BATTERY_PERCENT),
            batt_status,
            _attitude(),
            _global_position(),
        ]
    )

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.battery_voltage_v == pytest.approx(BATTERY_V)
    assert snapshot.battery_current_a == pytest.approx(BATTERY_A)
    assert snapshot.battery_consumed_mah == CONSUMED_MAH
    assert snapshot.battery_remaining_percent == BATTERY_PERCENT
    assert snapshot.cpu_load_percent == pytest.approx(CPU_LOAD_PERCENT)
    assert snapshot.roll_rad == pytest.approx(ROLL_RAD)
    assert snapshot.pitch_rad == pytest.approx(PITCH_RAD)
    assert snapshot.yaw_rad == pytest.approx(YAW_RAD)
    assert snapshot.roll_speed_radps == pytest.approx(ROLL_SPEED_RADPS)
    assert snapshot.pitch_speed_radps == pytest.approx(PITCH_SPEED_RADPS)
    assert snapshot.yaw_speed_radps == pytest.approx(YAW_SPEED_RADPS)
    assert snapshot.latitude_deg == pytest.approx(LATITUDE_DEGE7 / 1e7)
    assert snapshot.longitude_deg == pytest.approx(LONGITUDE_DEGE7 / 1e7)
    assert snapshot.amsl_altitude_m == pytest.approx(AMSL_ALT_MM / 1000)
    assert snapshot.relative_altitude_m == pytest.approx(RELATIVE_ALT_MM / 1000)
    assert snapshot.home_distance_m == pytest.approx(0.0)
    assert decoder.get_last_attitude_at_s() == T0_S


def test_decoder_converts_extended_sensor_streams_to_si() -> None:
    """Verify VFR_HUD, GPS_RAW_INT, VIBRATION, RC_CHANNELS, and NAV decode."""
    vfr_hud = _stamp(
        mavlink.MAVLink_vfr_hud_message(
            AIRSPEED_MPS, GROUND_SPEED_MPS, 90, THROTTLE_PERCENT, 1540.0, CLIMB_RATE_MPS
        )
    )
    gps_raw = _stamp(
        mavlink.MAVLink_gps_raw_int_message(
            0,
            GPS_FIX_3D,
            LATITUDE_DEGE7,
            LONGITUDE_DEGE7,
            AMSL_ALT_MM,
            GPS_EPH,
            100,
            500,
            0,
            GPS_SATS,
        )
    )
    vibration = _stamp(
        mavlink.MAVLink_vibration_message(0, VIBE_X, VIBE_Y, VIBE_Z, 1, 2, 3)
    )
    rc_channels = _stamp(
        mavlink.MAVLink_rc_channels_message(
            0, 8, *(1500 for _ in range(18)), RAW_RSSI_HALF
        )
    )
    nav_ctrl = _stamp(
        mavlink.MAVLink_nav_controller_output_message(
            0.0, 0.0, 90, 95, WP_DIST_M, ALT_ERR_M, 0.0, 0.0
        )
    )

    decoder = _decode_all(
        [_heartbeat(), vfr_hud, gps_raw, vibration, rc_channels, nav_ctrl]
    )
    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.ground_speed_mps == pytest.approx(GROUND_SPEED_MPS)
    assert snapshot.airspeed_mps == pytest.approx(AIRSPEED_MPS)
    assert snapshot.climb_rate_mps == pytest.approx(CLIMB_RATE_MPS)
    assert snapshot.throttle_percent == THROTTLE_PERCENT
    assert snapshot.gps_fix_type == GPS_FIX_3D
    assert snapshot.gps_satellites == GPS_SATS
    assert snapshot.gps_hdop == pytest.approx(GPS_HDOP)
    assert snapshot.vibe_x_mps2 == pytest.approx(VIBE_X)
    assert snapshot.vibe_y_mps2 == pytest.approx(VIBE_Y)
    assert snapshot.vibe_z_mps2 == pytest.approx(VIBE_Z)
    assert snapshot.vibe_clipping_count == TOTAL_CLIPS
    assert snapshot.rc_rssi_percent == EXPECTED_RSSI_PERCENT
    assert snapshot.wp_distance_m == pytest.approx(WP_DIST_M)
    assert snapshot.alt_error_m == pytest.approx(ALT_ERR_M)


def test_decoder_maps_unknown_battery_sentinels_to_none() -> None:
    """Verify MAVLink 'unknown' sentinels do not leak out as fake numbers."""
    decoder = _decode_all(
        [
            _heartbeat(),
            _sys_status(
                UNKNOWN_VOLTAGE_MV,
                UNKNOWN_REMAINING_PERCENT,
                current_ca=UNKNOWN_CURRENT_CA,
                load_dpercent=9999,
            ),
        ]
    )

    snapshot = decoder.get_snapshot()

    assert snapshot is not None
    assert snapshot.battery_voltage_v is None
    assert snapshot.battery_current_a is None
    assert snapshot.battery_remaining_percent is None
    assert snapshot.cpu_load_percent is None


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


def test_link_throttles_stream_requests_and_rewakes_when_attitude_stops() -> None:
    """Verify stream wake-up re-fires even if SYS_STATUS arrives without ATTITUDE."""
    times = iter([T0_S, T1_S, T1_S, T_COOLDOWN_S, T_SILENT_REBOOT_S, T_SILENT_REBOOT_S])
    messages = [
        _heartbeat(),  # T0_S -> 1st wake-up burst
        _heartbeat(),  # T1_S -> throttled (< cooldown)
        _attitude(),  # T1_S -> ATTITUDE stream now active
        _heartbeat(),  # T_COOLDOWN_S -> skipped because ATTITUDE is fresh
        _sys_status(BATTERY_MV, BATTERY_PERCENT),  # T_SILENT_REBOOT_S -> no ATTITUDE!
        _heartbeat(),  # T_SILENT_REBOOT_S -> ATTITUDE silent > 3s -> 2nd wake-up burst
    ]
    connection = ScriptedConnection(messages)
    link = _make_link(connection, clock=lambda: next(times, T_SILENT_REBOOT_S))

    link.start()
    assert connection.drained.wait(timeout=WAIT_TIMEOUT_S)
    link.stop()

    assert len(connection.mav.sent_messages) == 2 * MESSAGES_PER_WAKEUP_BURST


def test_link_detects_fc_reboot_via_boot_ms_rollback_and_rewakes_immediately() -> None:
    """Verify time_boot_ms rollback clears cached params and re-wakes streams."""
    att_before = _stamp(
        mavlink.MAVLink_attitude_message(
            PRE_REBOOT_BOOT_MS, ROLL_RAD, PITCH_RAD, YAW_RAD, 0.0, 0.0, 0.0
        )
    )
    param_msg = _stamp(
        mavlink.MAVLink_param_value_message(
            b"RTL_ALT\x00", 1500.0, mavlink.MAV_PARAM_TYPE_REAL32, 10, 0
        )
    )
    att_after = _stamp(
        mavlink.MAVLink_attitude_message(
            POST_REBOOT_BOOT_MS, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        )
    )
    times = iter([T0_S, T1_S, T1_S, T_COOLDOWN_S])
    logs: list[str] = []
    connection = ScriptedConnection([_heartbeat(), att_before, param_msg, att_after])
    link = _make_link(connection, clock=lambda: next(times, T_COOLDOWN_S))
    link.set_log_sink(lambda event: logs.append(event.text))

    link.start()
    assert connection.drained.wait(timeout=WAIT_TIMEOUT_S)
    link.stop()

    assert link.get_cached_param("RTL_ALT") is None
    assert any("FC reboot detected" in line for line in logs)
    assert len(connection.mav.sent_messages) == 2 * MESSAGES_PER_WAKEUP_BURST


def test_link_detects_external_fc_reboot_via_boot_heartbeat_state() -> None:
    """Verify Mission Planner reboot (STANDBY -> BOOT) re-wakes Pi UART streams."""
    boot_hb = _stamp(
        mavlink.MAVLink_heartbeat_message(
            mavlink.MAV_TYPE_QUADROTOR,
            mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
            DISARMED_BASE_MODE,
            COPTER_STABILIZE_MODE,
            mavlink.MAV_STATE_BOOT,
            3,
        )
    )
    times = iter([T0_S, T1_S, T_COOLDOWN_S])
    connection = ScriptedConnection([_heartbeat(), _attitude(), boot_hb])
    link = _make_link(connection, clock=lambda: next(times, T_COOLDOWN_S))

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

"""Translate raw MAVLink messages into an SI-unit ``VehicleSnapshot``.

This is the only module that knows MAVLink wire units (mV, cA, degE7, mm, cm/s).
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any, Final

from real_time_cam.domain.telemetry import (
    VehicleSnapshot,
    compute_horizontal_distance_m,
)

MAV_MODE_FLAG_SAFETY_ARMED: Final[int] = 128
MAV_TYPE_GCS: Final[int] = 6
MAV_AUTOPILOT_INVALID: Final[int] = 8

MILLIVOLTS_PER_VOLT: Final[float] = 1000.0
CENTIAMPS_PER_AMP: Final[float] = 100.0
DECIPERCENT_PER_PERCENT: Final[float] = 10.0
MAX_VALID_CPU_LOAD_DPERCENT: Final[int] = 1000
BATTERY_VOLTAGE_UNKNOWN_MV: Final[int] = 65535
BATTERY_CURRENT_UNKNOWN_CA: Final[int] = -1
BATTERY_CONSUMED_UNKNOWN_MAH: Final[int] = -1
BATTERY_REMAINING_UNKNOWN_PERCENT: Final[int] = -1
DEGE7_PER_DEGREE: Final[float] = 1e7
MILLIMETERS_PER_METER: Final[float] = 1000.0
CENTIMETERS_PER_METER: Final[float] = 100.0
HDOP_SCALE: Final[float] = 100.0
GPS_HDOP_UNKNOWN: Final[int] = 65535
GPS_SATELLITES_UNKNOWN: Final[int] = 255
RC_RSSI_UNKNOWN: Final[int] = 255
RC_RSSI_MAX_RAW: Final[float] = 254.0
MIN_NONZERO_COORD_DEG: Final[float] = 1e-4

HEARTBEAT_MESSAGE_TYPE: Final[str] = "HEARTBEAT"
ATTITUDE_MESSAGE_TYPE: Final[str] = "ATTITUDE"
SYS_STATUS_MESSAGE_TYPE: Final[str] = "SYS_STATUS"
BOOT_ROLLBACK_TOLERANCE_MS: Final[int] = 1000
REBOOT_GAP_MIN_S: Final[float] = 1.5
BOOTING_STATE_NAMES: Final[frozenset[str]] = frozenset({"UNINIT", "BOOT"})
OPERATIONAL_STATE_NAMES: Final[frozenset[str]] = frozenset(
    {"CALIBRATING", "STANDBY", "ACTIVE", "CRITICAL", "EMERGENCY"}
)

MAV_STATE_NAMES: Final[Mapping[int, str]] = MappingProxyType(
    {
        0: "UNINIT",
        1: "BOOT",
        2: "CALIBRATING",
        3: "STANDBY",
        4: "ACTIVE",
        5: "CRITICAL",
        6: "EMERGENCY",
        7: "POWEROFF",
        8: "TERMINATED",
    }
)

# pymavlink ships no type stubs and builds message fields dynamically, so a raw
# message is ``Any`` here and nowhere else.
RawMessage = Any
ModeNameResolver = Callable[[RawMessage], str]
FieldDecoder = Callable[[VehicleSnapshot, RawMessage], VehicleSnapshot]
SourceAddress = tuple[int, int]


def _apply_sys_status(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode SYS_STATUS: voltage (mV), current (cA), remaining (%), load (0.1%)."""
    voltage_mv: int = message.voltage_battery
    current_ca: int = message.current_battery
    remaining_percent: int = message.battery_remaining
    raw_load: int = message.load
    voltage_v = (
        voltage_mv / MILLIVOLTS_PER_VOLT
        if voltage_mv != BATTERY_VOLTAGE_UNKNOWN_MV
        else None
    )
    current_a = (
        current_ca / CENTIAMPS_PER_AMP
        if current_ca != BATTERY_CURRENT_UNKNOWN_CA
        else None
    )
    cpu_load = (
        raw_load / DECIPERCENT_PER_PERCENT
        if 0 <= raw_load <= MAX_VALID_CPU_LOAD_DPERCENT
        else None
    )
    return replace(
        snapshot,
        battery_voltage_v=voltage_v,
        battery_current_a=current_a,
        battery_remaining_percent=(
            remaining_percent
            if remaining_percent != BATTERY_REMAINING_UNKNOWN_PERCENT
            else None
        ),
        cpu_load_percent=cpu_load,
    )


def _apply_battery_status(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode BATTERY_STATUS: cumulative consumed charge in mAh."""
    consumed_mah = int(message.current_consumed)
    return replace(
        snapshot,
        battery_consumed_mah=(
            consumed_mah if consumed_mah != BATTERY_CONSUMED_UNKNOWN_MAH else None
        ),
    )


def _apply_attitude(snapshot: VehicleSnapshot, message: RawMessage) -> VehicleSnapshot:
    """Decode ATTITUDE: Euler angles (rad) and body angular rates (rad/s)."""
    return replace(
        snapshot,
        roll_rad=float(message.roll),
        pitch_rad=float(message.pitch),
        yaw_rad=float(message.yaw),
        roll_speed_radps=float(message.rollspeed),
        pitch_speed_radps=float(message.pitchspeed),
        yaw_speed_radps=float(message.yawspeed),
    )


def _apply_global_position(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode GLOBAL_POSITION_INT: degE7, millimeters and cm/s (NED frame)."""
    north_speed_mps = message.vx / CENTIMETERS_PER_METER
    east_speed_mps = message.vy / CENTIMETERS_PER_METER
    down_speed_mps = message.vz / CENTIMETERS_PER_METER
    return replace(
        snapshot,
        latitude_deg=message.lat / DEGE7_PER_DEGREE,
        longitude_deg=message.lon / DEGE7_PER_DEGREE,
        amsl_altitude_m=message.alt / MILLIMETERS_PER_METER,
        relative_altitude_m=message.relative_alt / MILLIMETERS_PER_METER,
        ground_speed_mps=math.hypot(north_speed_mps, east_speed_mps),
        climb_rate_mps=-down_speed_mps,
    )


def _apply_vfr_hud(snapshot: VehicleSnapshot, message: RawMessage) -> VehicleSnapshot:
    """Decode VFR_HUD: airspeed, ground speed, climb rate and throttle %."""
    return replace(
        snapshot,
        airspeed_mps=float(message.airspeed),
        ground_speed_mps=float(message.groundspeed),
        climb_rate_mps=float(message.climb),
        throttle_percent=int(message.throttle),
    )


def _apply_gps_raw(snapshot: VehicleSnapshot, message: RawMessage) -> VehicleSnapshot:
    """Decode GPS_RAW_INT: GNSS fix type, satellite count and HDOP."""
    sats = int(message.satellites_visible)
    eph = int(message.eph)
    return replace(
        snapshot,
        gps_fix_type=int(message.fix_type),
        gps_satellites=sats if sats != GPS_SATELLITES_UNKNOWN else None,
        gps_hdop=eph / HDOP_SCALE if eph != GPS_HDOP_UNKNOWN else None,
    )


def _apply_vibration(snapshot: VehicleSnapshot, message: RawMessage) -> VehicleSnapshot:
    """Decode VIBRATION: 3-axis IMU vibration (m/s^2) and total clip count."""
    clips = int(message.clipping_0) + int(message.clipping_1) + int(message.clipping_2)
    return replace(
        snapshot,
        vibe_x_mps2=float(message.vibration_x),
        vibe_y_mps2=float(message.vibration_y),
        vibe_z_mps2=float(message.vibration_z),
        vibe_clipping_count=clips,
    )


def _apply_rc_channels(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode RC_CHANNELS: receiver link RSSI scaled from [0..254] to [0..100]%."""
    raw_rssi = int(message.rssi)
    rssi_pct = (
        min(100, round(raw_rssi * 100.0 / RC_RSSI_MAX_RAW))
        if raw_rssi != RC_RSSI_UNKNOWN
        else None
    )
    return replace(snapshot, rc_rssi_percent=rssi_pct)


def _apply_nav_controller(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode NAV_CONTROLLER_OUTPUT: active waypoint distance and altitude error."""
    return replace(
        snapshot,
        wp_distance_m=float(message.wp_dist),
        alt_error_m=float(message.alt_error),
    )


FIELD_DECODERS: Final[Mapping[str, FieldDecoder]] = MappingProxyType(
    {
        "SYS_STATUS": _apply_sys_status,
        "BATTERY_STATUS": _apply_battery_status,
        "ATTITUDE": _apply_attitude,
        "GLOBAL_POSITION_INT": _apply_global_position,
        "VFR_HUD": _apply_vfr_hud,
        "GPS_RAW_INT": _apply_gps_raw,
        "VIBRATION": _apply_vibration,
        "RC_CHANNELS": _apply_rc_channels,
        "NAV_CONTROLLER_OUTPUT": _apply_nav_controller,
    }
)


def is_autopilot_heartbeat(message: RawMessage) -> bool:
    """Return ``True`` for a HEARTBEAT sent by a flight controller."""
    if message.get_type() != HEARTBEAT_MESSAGE_TYPE:
        return False
    return message.type != MAV_TYPE_GCS and message.autopilot != MAV_AUTOPILOT_INVALID


def _has_valid_coords(lat_deg: float | None, lon_deg: float | None) -> bool:
    if lat_deg is None or lon_deg is None:
        return False
    return abs(lat_deg) > MIN_NONZERO_COORD_DEG or abs(lon_deg) > MIN_NONZERO_COORD_DEG


class TelemetryDecoder:
    """Accumulates MAVLink messages from one vehicle into a snapshot."""

    def __init__(self, resolve_mode_name: ModeNameResolver) -> None:
        """Create a decoder."""
        self._resolve_mode_name = resolve_mode_name
        self._vehicle_address: SourceAddress | None = None
        self._snapshot: VehicleSnapshot | None = None
        self._last_stream_at_s: float | None = None
        self._last_attitude_at_s: float | None = None
        self._last_health_at_s: float | None = None
        self._ever_saw_health: bool = False
        self._last_boot_ms: int | None = None
        self._reboot_requested_at_s: float | None = None
        self._reboot_detected: bool = False
        self._home_coords: tuple[float, float] | None = None

    def get_snapshot(self) -> VehicleSnapshot | None:
        """Return the newest snapshot, or ``None`` before any heartbeat."""
        return self._snapshot

    def get_vehicle_address(self) -> SourceAddress | None:
        """Return ``(sysid, compid)`` of the tracked autopilot, if seen."""
        return self._vehicle_address

    def get_last_stream_at_s(self) -> float | None:
        """Return monotonic time (s) of the newest non-heartbeat telemetry."""
        return self._last_stream_at_s

    def get_last_attitude_at_s(self) -> float | None:
        """Return monotonic time (s) of the newest ``ATTITUDE`` packet."""
        return self._last_attitude_at_s

    def notify_reboot_requested(self, now_s: float) -> None:
        """Arm reboot detection after sending ``MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN``."""
        self._reboot_requested_at_s = now_s
        self._last_stream_at_s = None
        self._last_attitude_at_s = None
        self._last_health_at_s = None
        self._last_boot_ms = None

    def consume_reboot_detected(self) -> bool:
        """Return ``True`` once when an autopilot reboot has been observed."""
        if not self._reboot_detected:
            return False
        self._reboot_detected = False
        return True

    def needs_stream_wakeup(self, now_s: float, silence_threshold_s: float) -> bool:
        """Return ``True`` when core telemetry streams are missing or stale."""
        if (
            self._last_stream_at_s is None
            or (now_s - self._last_stream_at_s) >= silence_threshold_s
        ):
            return True
        if (
            self._last_attitude_at_s is None
            or (now_s - self._last_attitude_at_s) >= silence_threshold_s
        ):
            return True
        return self._ever_saw_health and (
            self._last_health_at_s is None
            or (now_s - self._last_health_at_s) >= silence_threshold_s
        )

    def decode(self, message: RawMessage, now_s: float) -> None:
        """Fold one MAVLink message into the snapshot."""
        address: SourceAddress = (message.get_srcSystem(), message.get_srcComponent())
        if is_autopilot_heartbeat(message):
            self._decode_heartbeat(message, address, now_s)
            return
        if self._snapshot is None or address != self._vehicle_address:
            return
        msg_type = message.get_type()
        apply_fields = FIELD_DECODERS.get(msg_type)
        if apply_fields is None:
            return
        self._observe_boot_clock(message)
        updated = self._update_home_distance(apply_fields(self._snapshot, message))
        self._snapshot = replace(updated, received_at_monotonic_s=now_s)
        self._record_stream_timestamps(msg_type, now_s)

    def _observe_boot_clock(self, message: RawMessage) -> None:
        raw_boot_ms = getattr(message, "time_boot_ms", None)
        if not isinstance(raw_boot_ms, int) or raw_boot_ms <= 0:
            return
        if (
            self._last_boot_ms is not None
            and raw_boot_ms + BOOT_ROLLBACK_TOLERANCE_MS < self._last_boot_ms
        ):
            self._mark_reboot_detected()
        self._last_boot_ms = raw_boot_ms

    def _record_stream_timestamps(self, msg_type: str, now_s: float) -> None:
        self._last_stream_at_s = now_s
        if msg_type == ATTITUDE_MESSAGE_TYPE:
            self._last_attitude_at_s = now_s
        elif msg_type == SYS_STATUS_MESSAGE_TYPE:
            self._last_health_at_s = now_s
            self._ever_saw_health = True

    def _mark_reboot_detected(self) -> None:
        self._last_stream_at_s = None
        self._last_attitude_at_s = None
        self._last_health_at_s = None
        self._last_boot_ms = None
        self._reboot_requested_at_s = None
        self._reboot_detected = True

    def _update_home_distance(self, snapshot: VehicleSnapshot) -> VehicleSnapshot:
        lat_deg = snapshot.latitude_deg
        lon_deg = snapshot.longitude_deg
        if not _has_valid_coords(lat_deg, lon_deg):
            return snapshot
        assert lat_deg is not None and lon_deg is not None
        if self._home_coords is None or not snapshot.is_armed:
            self._home_coords = (lat_deg, lon_deg)
        home_lat, home_lon = self._home_coords
        dist_m = compute_horizontal_distance_m(home_lat, home_lon, lat_deg, lon_deg)
        return replace(snapshot, home_distance_m=dist_m)

    def _decode_heartbeat(
        self, message: RawMessage, address: SourceAddress, now_s: float
    ) -> None:
        if self._vehicle_address is None:
            self._vehicle_address = address
        if address != self._vehicle_address:
            return
        is_armed = bool(message.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
        flight_mode_name = self._resolve_mode_name(message)
        status_code = int(getattr(message, "system_status", 0))
        system_status_name = MAV_STATE_NAMES.get(status_code, f"STATE_{status_code}")
        if self._snapshot is None:
            self._snapshot = VehicleSnapshot(
                is_armed=is_armed,
                flight_mode_name=flight_mode_name,
                system_status_name=system_status_name,
                heartbeat_at_monotonic_s=now_s,
                received_at_monotonic_s=now_s,
            )
            return
        self._check_heartbeat_reboot(self._snapshot, system_status_name, now_s)
        self._snapshot = replace(
            self._snapshot,
            is_armed=is_armed,
            flight_mode_name=flight_mode_name,
            system_status_name=system_status_name,
            heartbeat_at_monotonic_s=now_s,
            received_at_monotonic_s=now_s,
        )

    def _check_heartbeat_reboot(
        self,
        previous: VehicleSnapshot,
        new_status_name: str,
        now_s: float,
    ) -> None:
        prev_status = previous.system_status_name
        entered_boot = (
            prev_status in OPERATIONAL_STATE_NAMES
            and new_status_name in BOOTING_STATE_NAMES
        )
        completed_requested_reboot = (
            self._reboot_requested_at_s is not None
            and (now_s - self._reboot_requested_at_s) >= REBOOT_GAP_MIN_S
        )
        if entered_boot or completed_requested_reboot:
            self._mark_reboot_detected()

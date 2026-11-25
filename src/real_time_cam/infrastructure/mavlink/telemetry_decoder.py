"""Translate raw MAVLink messages into an SI-unit ``VehicleSnapshot``.

This is the only module that knows MAVLink wire units (mV, degE7, mm, cm/s).
"""

import math
from collections.abc import Callable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any, Final

from real_time_cam.domain.telemetry import VehicleSnapshot

MAV_MODE_FLAG_SAFETY_ARMED: Final[int] = 128
MAV_TYPE_GCS: Final[int] = 6
MAV_AUTOPILOT_INVALID: Final[int] = 8

MILLIVOLTS_PER_VOLT: Final[float] = 1000.0
BATTERY_VOLTAGE_UNKNOWN_MV: Final[int] = 65535
BATTERY_REMAINING_UNKNOWN_PERCENT: Final[int] = -1
DEGE7_PER_DEGREE: Final[float] = 1e7
MILLIMETERS_PER_METER: Final[float] = 1000.0
CENTIMETERS_PER_METER: Final[float] = 100.0

HEARTBEAT_MESSAGE_TYPE: Final[str] = "HEARTBEAT"

# pymavlink ships no type stubs and builds message fields dynamically, so a raw
# message is ``Any`` here and nowhere else.
RawMessage = Any
ModeNameResolver = Callable[[RawMessage], str]
FieldDecoder = Callable[[VehicleSnapshot, RawMessage], VehicleSnapshot]
SourceAddress = tuple[int, int]


def _apply_sys_status(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode SYS_STATUS: voltage in mV and remaining charge in percent."""
    voltage_mv: int = message.voltage_battery
    remaining_percent: int = message.battery_remaining
    is_voltage_known = voltage_mv != BATTERY_VOLTAGE_UNKNOWN_MV
    is_remaining_known = remaining_percent != BATTERY_REMAINING_UNKNOWN_PERCENT
    return replace(
        snapshot,
        battery_voltage_v=voltage_mv / MILLIVOLTS_PER_VOLT
        if is_voltage_known
        else None,
        battery_remaining_percent=remaining_percent if is_remaining_known else None,
    )


def _apply_attitude(snapshot: VehicleSnapshot, message: RawMessage) -> VehicleSnapshot:
    """Decode ATTITUDE: roll, pitch and yaw are already in radians."""
    return replace(
        snapshot,
        roll_rad=message.roll,
        pitch_rad=message.pitch,
        yaw_rad=message.yaw,
    )


def _apply_global_position(
    snapshot: VehicleSnapshot, message: RawMessage
) -> VehicleSnapshot:
    """Decode GLOBAL_POSITION_INT: degE7, millimeters and cm/s (NED frame)."""
    north_speed_mps = message.vx / CENTIMETERS_PER_METER
    east_speed_mps = message.vy / CENTIMETERS_PER_METER
    return replace(
        snapshot,
        latitude_deg=message.lat / DEGE7_PER_DEGREE,
        longitude_deg=message.lon / DEGE7_PER_DEGREE,
        relative_altitude_m=message.relative_alt / MILLIMETERS_PER_METER,
        ground_speed_mps=math.hypot(north_speed_mps, east_speed_mps),
    )


FIELD_DECODERS: Final[Mapping[str, FieldDecoder]] = MappingProxyType(
    {
        "SYS_STATUS": _apply_sys_status,
        "ATTITUDE": _apply_attitude,
        "GLOBAL_POSITION_INT": _apply_global_position,
    }
)


def is_autopilot_heartbeat(message: RawMessage) -> bool:
    """Return ``True`` for a HEARTBEAT sent by a flight controller.

    Ground stations, routers and cameras also send heartbeats; only the
    autopilot's heartbeat may drive arming state and link health.
    """
    if message.get_type() != HEARTBEAT_MESSAGE_TYPE:
        return False
    return message.type != MAV_TYPE_GCS and message.autopilot != MAV_AUTOPILOT_INVALID


class TelemetryDecoder:
    """Accumulates MAVLink messages from one vehicle into a snapshot."""

    def __init__(self, resolve_mode_name: ModeNameResolver) -> None:
        """Create a decoder.

        Args:
            resolve_mode_name: Maps a HEARTBEAT message to a flight mode name.
        """
        self._resolve_mode_name = resolve_mode_name
        self._vehicle_address: SourceAddress | None = None
        self._snapshot: VehicleSnapshot | None = None
        self._last_stream_at_s: float | None = None

    def get_snapshot(self) -> VehicleSnapshot | None:
        """Return the newest snapshot, or ``None`` before any heartbeat."""
        return self._snapshot

    def get_vehicle_address(self) -> SourceAddress | None:
        """Return ``(sysid, compid)`` of the tracked autopilot, if seen."""
        return self._vehicle_address

    def get_last_stream_at_s(self) -> float | None:
        """Return monotonic time (s) of the newest non-heartbeat telemetry."""
        return self._last_stream_at_s

    def decode(self, message: RawMessage, now_s: float) -> None:
        """Fold one MAVLink message into the snapshot.

        Messages from sources other than the first autopilot seen, and
        message types without a decoder, are ignored.

        Args:
            message: A parsed pymavlink message.
            now_s: Monotonic receive time in seconds.
        """
        address: SourceAddress = (message.get_srcSystem(), message.get_srcComponent())
        if is_autopilot_heartbeat(message):
            self._decode_heartbeat(message, address, now_s)
            return
        if self._snapshot is None or address != self._vehicle_address:
            return
        apply_fields = FIELD_DECODERS.get(message.get_type())
        if apply_fields is None:
            return
        updated = apply_fields(self._snapshot, message)
        self._snapshot = replace(updated, received_at_monotonic_s=now_s)
        self._last_stream_at_s = now_s

    def _decode_heartbeat(
        self, message: RawMessage, address: SourceAddress, now_s: float
    ) -> None:
        if self._vehicle_address is None:
            self._vehicle_address = address
        if address != self._vehicle_address:
            return
        is_armed = bool(message.base_mode & MAV_MODE_FLAG_SAFETY_ARMED)
        flight_mode_name = self._resolve_mode_name(message)
        if self._snapshot is None:
            self._snapshot = VehicleSnapshot(
                is_armed=is_armed,
                flight_mode_name=flight_mode_name,
                heartbeat_at_monotonic_s=now_s,
                received_at_monotonic_s=now_s,
            )
            return
        self._snapshot = replace(
            self._snapshot,
            is_armed=is_armed,
            flight_mode_name=flight_mode_name,
            heartbeat_at_monotonic_s=now_s,
            received_at_monotonic_s=now_s,
        )

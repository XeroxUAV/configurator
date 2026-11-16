"""Pure domain model of live vehicle telemetry and MAVLink link health."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

TELEMETRY_RATE_HZ: Final[float] = 10.0
TELEMETRY_PERIOD_S: Final[float] = 1.0 / TELEMETRY_RATE_HZ

# ArduPilot emits HEARTBEAT at 1 Hz: 1.5 s means one beat is overdue,
# 3.0 s means three consecutive beats were lost.
HEARTBEAT_STALE_AFTER_S: Final[float] = 1.5
HEARTBEAT_LOST_AFTER_S: Final[float] = 3.0


class LinkState(StrEnum):
    """Health of the MAVLink link judged from autopilot heartbeats."""

    DISCONNECTED = "disconnected"
    ONLINE = "online"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class VehicleSnapshot:
    """Latest known vehicle state, already converted to SI units.

    Optional fields stay ``None`` until the matching MAVLink message arrives.

    Attributes:
        is_armed: ``True`` while the motors are armed.
        flight_mode_name: ArduPilot flight mode name, e.g. ``STABILIZE``.
        heartbeat_at_monotonic_s: Monotonic clock time of the last autopilot
            HEARTBEAT, in seconds.
        received_at_monotonic_s: Monotonic clock time of the last decoded
            message of any kind, in seconds.
        battery_voltage_v: Battery voltage in volts.
        battery_remaining_percent: Remaining battery charge in ``[0, 100]``.
        roll_rad: Roll angle in radians (body frame, right wing down positive).
        pitch_rad: Pitch angle in radians (nose up positive).
        yaw_rad: Heading in radians in ``[-pi, pi]`` (0 = north, clockwise).
        latitude_deg: WGS84 latitude in degrees.
        longitude_deg: WGS84 longitude in degrees.
        relative_altitude_m: Altitude above the home position in meters.
        ground_speed_mps: Horizontal speed over ground in meters per second.
    """

    is_armed: bool
    flight_mode_name: str
    heartbeat_at_monotonic_s: float
    received_at_monotonic_s: float
    battery_voltage_v: float | None = None
    battery_remaining_percent: int | None = None
    roll_rad: float | None = None
    pitch_rad: float | None = None
    yaw_rad: float | None = None
    latitude_deg: float | None = None
    longitude_deg: float | None = None
    relative_altitude_m: float | None = None
    ground_speed_mps: float | None = None


@dataclass(frozen=True, slots=True)
class TelemetryFrame:
    """One 10 Hz update delivered to every telemetry subscriber.

    Attributes:
        link_state: Link health at the moment the frame was built.
        snapshot: Latest vehicle state, or ``None`` before the first heartbeat.
        data_age_s: Seconds since the last decoded message, or ``None``.
        packet_loss_percent: Lost MAVLink packets in ``[0, 100]`` percent.
    """

    link_state: LinkState
    snapshot: VehicleSnapshot | None
    data_age_s: float | None
    packet_loss_percent: float


def compute_link_state(heartbeat_age_s: float | None) -> LinkState:
    """Classify link health from the age of the last autopilot heartbeat.

    Args:
        heartbeat_age_s: Seconds since the last heartbeat, or ``None`` when
            no heartbeat has ever been received.

    Returns:
        ``DISCONNECTED``, ``STALE`` or ``ONLINE``.
    """
    if heartbeat_age_s is None or heartbeat_age_s >= HEARTBEAT_LOST_AFTER_S:
        return LinkState.DISCONNECTED
    if heartbeat_age_s >= HEARTBEAT_STALE_AFTER_S:
        return LinkState.STALE
    return LinkState.ONLINE

"""Pure domain model of live vehicle telemetry and MAVLink link health."""

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

TELEMETRY_RATE_HZ: Final[float] = 10.0
TELEMETRY_PERIOD_S: Final[float] = 1.0 / TELEMETRY_RATE_HZ

# ArduPilot emits HEARTBEAT at 1 Hz: 1.5 s means one beat is overdue,
# 3.0 s means three consecutive beats were lost.
HEARTBEAT_STALE_AFTER_S: Final[float] = 1.5
HEARTBEAT_LOST_AFTER_S: Final[float] = 3.0

EARTH_MEAN_RADIUS_M: Final[float] = 6_371_000.0


class LinkState(StrEnum):
    """Health of the MAVLink link judged from autopilot heartbeats."""

    DISCONNECTED = "disconnected"
    ONLINE = "online"
    STALE = "stale"


@dataclass(frozen=True, slots=True)
class VehicleSnapshot:
    """Latest known vehicle state, already converted to SI/engineering units.

    Optional fields stay ``None`` until the matching MAVLink message arrives.
    """

    is_armed: bool
    flight_mode_name: str
    heartbeat_at_monotonic_s: float
    received_at_monotonic_s: float
    system_status_name: str | None = None
    battery_voltage_v: float | None = None
    battery_current_a: float | None = None
    battery_consumed_mah: int | None = None
    battery_remaining_percent: int | None = None
    cpu_load_percent: float | None = None
    roll_rad: float | None = None
    pitch_rad: float | None = None
    yaw_rad: float | None = None
    roll_speed_radps: float | None = None
    pitch_speed_radps: float | None = None
    yaw_speed_radps: float | None = None
    latitude_deg: float | None = None
    longitude_deg: float | None = None
    relative_altitude_m: float | None = None
    amsl_altitude_m: float | None = None
    ground_speed_mps: float | None = None
    airspeed_mps: float | None = None
    climb_rate_mps: float | None = None
    throttle_percent: int | None = None
    gps_fix_type: int | None = None
    gps_satellites: int | None = None
    gps_hdop: float | None = None
    home_distance_m: float | None = None
    wp_distance_m: float | None = None
    alt_error_m: float | None = None
    rc_rssi_percent: int | None = None
    vibe_x_mps2: float | None = None
    vibe_y_mps2: float | None = None
    vibe_z_mps2: float | None = None
    vibe_clipping_count: int | None = None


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
    """Classify link health from the age of the last autopilot heartbeat."""
    if heartbeat_age_s is None or heartbeat_age_s >= HEARTBEAT_LOST_AFTER_S:
        return LinkState.DISCONNECTED
    if heartbeat_age_s >= HEARTBEAT_STALE_AFTER_S:
        return LinkState.STALE
    return LinkState.ONLINE


def compute_horizontal_distance_m(
    lat1_deg: float,
    lon1_deg: float,
    lat2_deg: float,
    lon2_deg: float,
) -> float:
    """Compute great-circle ground distance in meters between two WGS84 points."""
    lat1_rad = math.radians(lat1_deg)
    lat2_rad = math.radians(lat2_deg)
    dlat_rad = lat2_rad - lat1_rad
    dlon_rad = math.radians(lon2_deg - lon1_deg)
    sin_half_lat = math.sin(dlat_rad * 0.5)
    sin_half_lon = math.sin(dlon_rad * 0.5)
    hav = (
        sin_half_lat * sin_half_lat
        + math.cos(lat1_rad) * math.cos(lat2_rad) * sin_half_lon * sin_half_lon
    )
    clamped = min(1.0, max(0.0, hav))
    return 2.0 * EARTH_MEAN_RADIUS_M * math.asin(math.sqrt(clamped))

"""In-memory vehicle link for tests and for demo mode without hardware."""

import math
from collections.abc import Callable
from typing import Final

from real_time_cam.domain.telemetry import VehicleSnapshot

DEMO_ROLL_AMPLITUDE_RAD: Final[float] = 0.35
DEMO_PITCH_AMPLITUDE_RAD: Final[float] = 0.15
DEMO_YAW_RATE_RADPS: Final[float] = 0.2
DEMO_BATTERY_FULL_V: Final[float] = 16.8
DEMO_BATTERY_SAG_V: Final[float] = 0.4
DEMO_BATTERY_REMAINING_PERCENT: Final[int] = 87
DEMO_LATITUDE_DEG: Final[float] = 35.8012
DEMO_LONGITUDE_DEG: Final[float] = 51.3947
DEMO_ALTITUDE_M: Final[float] = 12.0
DEMO_ALTITUDE_SWING_M: Final[float] = 2.0
DEMO_GROUND_SPEED_MPS: Final[float] = 3.5


def build_demo_snapshot(now_s: float) -> VehicleSnapshot:
    """Build a smoothly moving synthetic snapshot for UI development.

    Args:
        now_s: Monotonic clock time in seconds.

    Returns:
        A disarmed vehicle whose attitude and altitude oscillate over time.
    """
    yaw_rad = math.remainder(DEMO_YAW_RATE_RADPS * now_s, math.tau)
    return VehicleSnapshot(
        is_armed=False,
        flight_mode_name="DEMO",
        heartbeat_at_monotonic_s=now_s,
        received_at_monotonic_s=now_s,
        battery_voltage_v=DEMO_BATTERY_FULL_V
        - DEMO_BATTERY_SAG_V * abs(math.sin(now_s)),
        battery_remaining_percent=DEMO_BATTERY_REMAINING_PERCENT,
        roll_rad=DEMO_ROLL_AMPLITUDE_RAD * math.sin(now_s),
        pitch_rad=DEMO_PITCH_AMPLITUDE_RAD * math.cos(now_s),
        yaw_rad=yaw_rad,
        latitude_deg=DEMO_LATITUDE_DEG,
        longitude_deg=DEMO_LONGITUDE_DEG,
        relative_altitude_m=DEMO_ALTITUDE_M + DEMO_ALTITUDE_SWING_M * math.sin(now_s),
        ground_speed_mps=DEMO_GROUND_SPEED_MPS,
    )


class FakeVehicleLink:
    """Vehicle link whose snapshot is set by hand, with no I/O at all."""

    def __init__(self) -> None:
        """Create a stopped link with no snapshot."""
        self._snapshot: VehicleSnapshot | None = None
        self._packet_loss_percent: float = 0.0
        self.is_running: bool = False

    def start(self) -> None:
        """Mark the link as running."""
        self.is_running = True

    def stop(self) -> None:
        """Mark the link as stopped."""
        self.is_running = False

    def set_snapshot(self, snapshot: VehicleSnapshot | None) -> None:
        """Replace the snapshot returned to callers."""
        self._snapshot = snapshot

    def set_packet_loss_percent(self, packet_loss_percent: float) -> None:
        """Replace the reported packet loss in ``[0, 100]`` percent."""
        self._packet_loss_percent = packet_loss_percent

    def get_latest_snapshot(self) -> VehicleSnapshot | None:
        """Return the snapshot set by ``set_snapshot``."""
        return self._snapshot

    def get_packet_loss_percent(self) -> float:
        """Return the loss set by ``set_packet_loss_percent``."""
        return self._packet_loss_percent


class DemoVehicleLink:
    """Vehicle link that synthesizes a live snapshot from the clock."""

    def __init__(self, clock: Callable[[], float]) -> None:
        """Create a demo link.

        Args:
            clock: Returns monotonic time in seconds.
        """
        self._clock = clock

    def start(self) -> None:
        """Do nothing: the demo link needs no resources."""

    def stop(self) -> None:
        """Do nothing: the demo link holds no resources."""

    def get_latest_snapshot(self) -> VehicleSnapshot:
        """Return a synthetic snapshot for the current clock time."""
        return build_demo_snapshot(self._clock())

    def get_packet_loss_percent(self) -> float:
        """Return zero: a synthetic link never loses packets."""
        return 0.0

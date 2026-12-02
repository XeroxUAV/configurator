"""In-memory vehicle link for tests and for demo mode without hardware."""

import math
from collections.abc import Callable
from typing import Final

from real_time_cam.domain.fc_logs import (
    FcLogSeverity,
    FcLogSource,
    RawFcLogEvent,
)
from real_time_cam.domain.params import (
    MAV_CMD_REBOOT_AUTOPILOT_ID,
    MAV_RESULT_ACCEPTED_CODE,
    ParamSpec,
)
from real_time_cam.domain.ports import (
    CachedParamSample,
    CommandAckSample,
    FcLogSink,
)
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

DEMO_BOOT_LOGS: Final[tuple[tuple[FcLogSeverity, str], ...]] = (
    (FcLogSeverity.INFO, "ArduCopter V4.5.7 (demo-sim)"),
    (FcLogSeverity.INFO, "ChibiOS: 6a85082c — RCOut: PWM:1-4"),
    (FcLogSeverity.INFO, "IMU0: fast sampling enabled 8.0kHz/1.0kHz"),
    (FcLogSeverity.NOTICE, "EKF3 IMU0 initialised — using GPS"),
    (FcLogSeverity.WARNING, "PreArm: Fence alt-max check active (DEMO)"),
)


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
    """Vehicle link whose snapshot and parameters are controlled in memory."""

    def __init__(self, clock: Callable[[], float] = lambda: 0.0) -> None:
        """Create a stopped link with no snapshot."""
        self._clock = clock
        self._snapshot: VehicleSnapshot | None = None
        self._packet_loss_percent: float = 0.0
        self._params: dict[str, CachedParamSample] = {}
        self._command_acks: dict[int, CommandAckSample] = {}
        self._log_sink: FcLogSink | None = None
        self.read_requests: list[str] = []
        self.set_requests: list[tuple[str, float]] = []
        self.reboot_count: int = 0
        self.next_reboot_ack_result: int | None = MAV_RESULT_ACCEPTED_CODE
        self.should_drop_param_writes: bool = False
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

    def seed_param(self, param_id: str, value: float, received_at_s: float) -> None:
        """Seed one parameter value in the fake cache."""
        self._params[param_id] = CachedParamSample(value, received_at_s)

    def get_latest_snapshot(self) -> VehicleSnapshot | None:
        """Return the snapshot set by ``set_snapshot``."""
        return self._snapshot

    def get_packet_loss_percent(self) -> float:
        """Return the loss set by ``set_packet_loss_percent``."""
        return self._packet_loss_percent

    def set_log_sink(self, sink: FcLogSink | None) -> None:
        """Attach or detach a callback receiving simulated FC logs."""
        self._log_sink = sink

    def emit_log(self, event: RawFcLogEvent) -> None:
        """Push a synthetic ``RawFcLogEvent`` to the attached sink if any."""
        if self._log_sink is not None:
            self._log_sink(event)

    def get_cached_param(self, param_id: str) -> CachedParamSample | None:
        """Return cached parameter sample if seeded or written."""
        return self._params.get(param_id)

    def request_param_read(self, param_id: str) -> None:
        """Record read request; existing seeded value remains available."""
        self.read_requests.append(param_id)

    def send_param_set(self, param_id: str, value: float) -> None:
        """Record write request and echo ``PARAM_VALUE`` unless simulated drop."""
        self.set_requests.append((param_id, value))
        if not self.should_drop_param_writes:
            self._params[param_id] = CachedParamSample(value, self._clock())

    def wait_for_param_value(
        self,
        param_id: str,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CachedParamSample | None:
        """Return sample immediately if newer than ``min_received_at_s``."""
        del timeout_s
        sample = self._params.get(param_id)
        if sample is not None and sample.received_at_monotonic_s >= min_received_at_s:
            return sample
        return None

    def send_reboot_autopilot(self) -> None:
        """Record reboot request and synthesize ``COMMAND_ACK`` if configured."""
        self.reboot_count += 1
        self._command_acks.pop(MAV_CMD_REBOOT_AUTOPILOT_ID, None)
        if self.next_reboot_ack_result is not None:
            self._command_acks[MAV_CMD_REBOOT_AUTOPILOT_ID] = CommandAckSample(
                command_id=MAV_CMD_REBOOT_AUTOPILOT_ID,
                result_code=self.next_reboot_ack_result,
                received_at_monotonic_s=self._clock(),
            )

    def wait_for_command_ack(
        self,
        command_id: int,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CommandAckSample | None:
        """Return command ACK immediately if newer than ``min_received_at_s``."""
        del timeout_s
        ack = self._command_acks.get(command_id)
        if ack is not None and ack.received_at_monotonic_s >= min_received_at_s:
            return ack
        return None


class DemoVehicleLink:
    """Vehicle link that synthesizes telemetry and stores demo parameters."""

    def __init__(
        self,
        clock: Callable[[], float],
        catalog: tuple[ParamSpec, ...] = (),
    ) -> None:
        """Create a demo link pre-populated with catalog default values."""
        self._clock = clock
        now_s = clock()
        self._params: dict[str, CachedParamSample] = {
            spec.param_id: CachedParamSample(spec.default_value, now_s)
            for spec in catalog
        }
        self._last_reboot_ack: CommandAckSample | None = None
        self._log_sink: FcLogSink | None = None

    def start(self) -> None:
        """Emit synthetic ArduCopter boot banner into the log sink."""
        for severity, line in DEMO_BOOT_LOGS:
            self._emit(severity, FcLogSource.AUTOPILOT, line)

    def stop(self) -> None:
        """Do nothing: the demo link holds no resources."""

    def set_log_sink(self, sink: FcLogSink | None) -> None:
        """Attach or detach a callback receiving demo FC logs."""
        self._log_sink = sink

    def _emit(self, severity: FcLogSeverity, source: FcLogSource, text: str) -> None:
        if self._log_sink is not None:
            self._log_sink(RawFcLogEvent(severity=severity, source=source, text=text))

    def get_latest_snapshot(self) -> VehicleSnapshot:
        """Return a synthetic snapshot for the current clock time."""
        return build_demo_snapshot(self._clock())

    def get_packet_loss_percent(self) -> float:
        """Return zero: a synthetic link never loses packets."""
        return 0.0

    def get_cached_param(self, param_id: str) -> CachedParamSample | None:
        """Return current simulated parameter sample."""
        return self._params.get(param_id)

    def request_param_read(self, param_id: str) -> None:
        """Refresh simulated receive timestamp on read request."""
        existing = self._params.get(param_id)
        if existing is not None:
            self._params[param_id] = CachedParamSample(existing.value, self._clock())

    def send_param_set(self, param_id: str, value: float) -> None:
        """Store updated parameter value immediately with current timestamp."""
        self._params[param_id] = CachedParamSample(float(value), self._clock())
        self._emit(
            FcLogSeverity.INFO,
            FcLogSource.AUTOPILOT,
            f"Param updated: {param_id} = {value:g}",
        )

    def wait_for_param_value(
        self,
        param_id: str,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CachedParamSample | None:
        """Return simulated ``PARAM_VALUE`` echo immediately."""
        del timeout_s
        sample = self._params.get(param_id)
        if sample is not None and sample.received_at_monotonic_s >= min_received_at_s:
            return sample
        return None

    def send_reboot_autopilot(self) -> None:
        """Simulate immediate acceptance of an autopilot reboot command."""
        self._last_reboot_ack = CommandAckSample(
            command_id=MAV_CMD_REBOOT_AUTOPILOT_ID,
            result_code=MAV_RESULT_ACCEPTED_CODE,
            received_at_monotonic_s=self._clock(),
        )
        self._emit(
            FcLogSeverity.NOTICE,
            FcLogSource.AUTOPILOT,
            "Rebooting autopilot (simulated DEMO)...",
        )

    def wait_for_command_ack(
        self,
        command_id: int,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CommandAckSample | None:
        """Return simulated ``COMMAND_ACK`` immediately."""
        del timeout_s
        ack = self._last_reboot_ack
        if (
            ack is not None
            and ack.command_id == command_id
            and ack.received_at_monotonic_s >= min_received_at_s
        ):
            return ack
        return None

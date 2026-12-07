"""Abstract domain port protocols (Hexagonal Architecture inward boundaries)."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from real_time_cam.domain.entities import (
    EncoderKind,
    RtspPublishEndpoint,
    StreamConfig,
)
from real_time_cam.domain.fc_logs import RawFcLogEvent
from real_time_cam.domain.params import ParamAuditRecord
from real_time_cam.domain.telemetry import VehicleSnapshot

FcLogSink = Callable[[RawFcLogEvent], object]


@dataclass(frozen=True, slots=True)
class CpuTickSnapshot:
    """Cumulative kernel CPU ticks parsed from the aggregate ``cpu`` line."""

    total_ticks: int
    idle_ticks: int


@dataclass(frozen=True, slots=True)
class CachedParamSample:
    """Latest ``PARAM_VALUE`` received from the autopilot with receive time."""

    value: float
    received_at_monotonic_s: float


@dataclass(frozen=True, slots=True)
class CommandAckSample:
    """Latest ``COMMAND_ACK`` received from the autopilot with receive time."""

    command_id: int
    result_code: int
    received_at_monotonic_s: float


class EncoderStrategy(Protocol):
    """Strategy interface for converting raw camera frames into H.264 NAL units."""

    @property
    def kind(self) -> EncoderKind:
        """Return the unique identifier of this encoder strategy."""
        ...

    def build_encoder_tokens(self, config: StreamConfig) -> tuple[str, ...]:
        """Build GStreamer argv tokens from raw video input through ``h264parse``."""
        ...


class EncoderLookupPort(Protocol):
    """Port for looking up registered H.264 encoder strategies without if/elif."""

    def get_encoder(self, kind: EncoderKind) -> EncoderStrategy:
        """Return registered strategy for ``kind``."""
        ...

    def list_supported_kinds(self) -> tuple[EncoderKind, ...]:
        """Return all registered encoder kinds."""
        ...


class SystemMetricsPort(Protocol):
    """Port for reading host CPU tick counters and SoC temperature."""

    def read_cpu_snapshot(self) -> CpuTickSnapshot | None:
        """Return current CPU tick snapshot, or ``None`` when unsupported."""
        ...

    def read_cpu_temp_celsius(self) -> float | None:
        """Return SoC temperature in Celsius, or ``None`` when unsupported."""
        ...


class PipelineBuilderPort(Protocol):
    """Port for translating validated ``StreamConfig`` into GStreamer commands."""

    def build_rtsp_command(
        self,
        config: StreamConfig,
        device_path: str,
        endpoint: RtspPublishEndpoint,
    ) -> tuple[str, ...]:
        """Build ``gst-launch-1.0`` argv tokens pushing RTSP to MediaMTX."""
        ...

    def build_benchmark_command(
        self,
        config: StreamConfig,
        device_path: str,
    ) -> tuple[str, ...]:
        """Build ``gst-launch-1.0`` argv tokens encoding locally into ``fakesink``."""
        ...


class AsyncProcessHandle(Protocol):
    """Minimal async OS subprocess handle for non-blocking GStreamer supervision."""

    @property
    def returncode(self) -> int | None:
        """Process exit code, or ``None`` while running."""
        ...

    async def read_line(self) -> str | None:
        """Read next line from merged stdout/stderr, or ``None`` on EOF."""
        ...

    def send_sigint(self) -> None:
        """Send ``SIGINT`` for clean GStreamer EOS shutdown."""
        ...

    def kill_process(self) -> None:
        """Forcefully kill an unresponsive process."""
        ...

    async def wait_exit(self) -> int:
        """Wait until process exits and return its exit code."""
        ...


ProcessSpawner = Callable[[tuple[str, ...]], Awaitable[AsyncProcessHandle]]


class VehicleLinkPort(Protocol):
    """Port for a MAVLink telemetry link to one vehicle."""

    def start(self) -> None:
        """Open the link and begin receiving telemetry."""
        ...

    def stop(self) -> None:
        """Stop receiving and release the link."""
        ...

    def get_latest_snapshot(self) -> VehicleSnapshot | None:
        """Return the newest vehicle state, or ``None`` before any heartbeat."""
        ...

    def get_packet_loss_percent(self) -> float:
        """Return lost MAVLink packets in ``[0, 100]`` percent."""
        ...

    def set_log_sink(self, sink: FcLogSink | None) -> None:
        """Attach or detach a real-time callback for decoded FC log events."""
        ...


class ParamTransportPort(Protocol):
    """Port for reading and confirming MAVLink parameters and ground commands."""

    def get_cached_param(self, param_id: str) -> CachedParamSample | None:
        """Return the newest cached ``PARAM_VALUE`` for ``param_id``, if any."""
        ...

    def request_param_read(self, param_id: str) -> None:
        """Send ``PARAM_REQUEST_READ`` for ``param_id`` without blocking."""
        ...

    def send_param_set(self, param_id: str, value: float) -> None:
        """Send one ``PARAM_SET`` frame using ArduPilot C-float encoding."""
        ...

    def wait_for_param_value(
        self,
        param_id: str,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CachedParamSample | None:
        """Block up to ``timeout_s`` until a fresh ``PARAM_VALUE`` arrives."""
        ...

    def send_compass_reset(
        self,
        yaw_deg: float,
        latitude_deg: float,
        longitude_deg: float,
    ) -> None:
        """Send a single ``MAV_CMD_FIXED_MAG_CAL_YAW`` command to align compass."""
        ...

    def send_fc_soft_reset(self) -> None:
        """Send a single ``MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN`` (param1=1) frame."""
        ...

    def wait_for_command_ack(
        self,
        command_id: int,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CommandAckSample | None:
        """Block up to ``timeout_s`` until a fresh ``COMMAND_ACK`` arrives."""
        ...


class ParamAuditPort(Protocol):
    """Port for pre-write parameter backups and append-only write logs."""

    def save_backup(
        self,
        values: tuple[tuple[str, float], ...],
        timestamp_iso: str,
    ) -> None:
        """Persist a snapshot of known parameter values before modifying FC."""
        ...

    def append_record(self, record: ParamAuditRecord) -> None:
        """Append one immutable audit entry to persistent storage."""
        ...

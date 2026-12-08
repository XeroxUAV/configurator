"""Pydantic DTOs for on-demand camera quality control and Pi-Agent telemetry."""

from pydantic import BaseModel, ConfigDict

from real_time_cam.application.camera_hub import AgentDesiredState
from real_time_cam.domain.camera_control import (
    CameraAgentReport,
    CameraDiagnostic,
    CameraErrorCode,
    CameraStatusSnapshot,
    CameraStreamState,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.constants import DEFAULT_BITRATE_KBPS, DEFAULT_FPS_HZ
from real_time_cam.domain.entities import (
    DEFAULT_ENCODER_KIND,
    DEFAULT_RTSP_TRANSPORT,
    RESOLUTION_960X600,
    EncoderKind,
    RtspTransport,
    StreamConfig,
    parse_frame_resolution,
)


class CameraConfigDto(BaseModel):
    """Validated live camera encoding configuration JSON contract."""

    model_config = ConfigDict(frozen=True)

    resolution: str = RESOLUTION_960X600.get_label()
    fps_hz: int = DEFAULT_FPS_HZ
    bitrate_kbps: int = DEFAULT_BITRATE_KBPS
    encoder_kind: EncoderKind = DEFAULT_ENCODER_KIND
    rtsp_transport: RtspTransport = DEFAULT_RTSP_TRANSPORT


class CameraDemandRequestDto(BaseModel):
    """Operator request to start or pause on-demand Pi camera streaming."""

    model_config = ConfigDict(frozen=True)

    want_stream: bool


class CameraDiagnosticDto(BaseModel):
    """Actionable camera error diagnosis sent to the browser UI."""

    model_config = ConfigDict(frozen=True)

    code: CameraErrorCode
    title_fa: str
    fix_fa: str
    raw_detail: str = ""


class CameraStatusDto(BaseModel):
    """Aggregated camera state and Pi health sent to the browser UI."""

    model_config = ConfigDict(frozen=True)

    agent_online: bool
    viewer_count: int
    operator_wants_stream: bool
    should_stream: bool
    stream_state: CameraStreamState
    config: CameraConfigDto
    device_path: str | None = None
    camera_name: str | None = None
    usb_speed_mbps: int | None = None
    cpu_percent: float | None = None
    cpu_temp_celsius: float | None = None
    pi_rtt_ms: float | None = None
    usb_warning: str | None = None
    diagnostic: CameraDiagnosticDto | None = None


class PiAgentReportWireDto(BaseModel):
    """JSON frame pushed by ``xerox-cam-agent`` on the Pi to ``/ws/pi-agent``."""

    model_config = ConfigDict(frozen=True)

    stream_state: CameraStreamState
    config: CameraConfigDto
    device_path: str | None = None
    camera_name: str | None = None
    usb_speed_mbps: int | None = None
    cpu_percent: float | None = None
    cpu_temp_celsius: float | None = None
    echo_gcs_mono_ms: float | None = None
    diagnostic: CameraDiagnosticDto | None = None


class PiAgentCommandWireDto(BaseModel):
    """JSON command pushed by ``xerox-gcs`` to ``xerox-cam-agent`` on the Pi."""

    model_config = ConfigDict(frozen=True)

    should_stream: bool
    config: CameraConfigDto
    gcs_mono_ms: float | None = None


def to_domain_stream_config(dto: CameraConfigDto) -> StreamConfig:
    """Validate a ``CameraConfigDto`` into a domain ``StreamConfig``."""
    return StreamConfig(
        resolution=parse_frame_resolution(dto.resolution),
        fps_hz=dto.fps_hz,
        bitrate_kbps=dto.bitrate_kbps,
        encoder_kind=dto.encoder_kind,
        rtsp_transport=dto.rtsp_transport,
    )


def build_camera_config_dto(config: StreamConfig) -> CameraConfigDto:
    """Convert domain ``StreamConfig`` into its JSON representation."""
    return CameraConfigDto(
        resolution=config.resolution.get_label(),
        fps_hz=config.fps_hz,
        bitrate_kbps=config.bitrate_kbps,
        encoder_kind=config.encoder_kind,
        rtsp_transport=config.rtsp_transport,
    )


def build_camera_diagnostic_dto(
    diag: CameraDiagnostic | None,
) -> CameraDiagnosticDto | None:
    """Convert optional domain ``CameraDiagnostic`` into a DTO."""
    if diag is None:
        return None
    return CameraDiagnosticDto(
        code=diag.code,
        title_fa=diag.title_fa,
        fix_fa=diag.fix_fa,
        raw_detail=diag.raw_detail,
    )


def build_camera_status_dto(snapshot: CameraStatusSnapshot) -> CameraStatusDto:
    """Convert domain ``CameraStatusSnapshot`` into browser JSON contract."""
    cam = snapshot.camera
    return CameraStatusDto(
        agent_online=snapshot.agent_online,
        viewer_count=snapshot.viewer_count,
        operator_wants_stream=snapshot.operator_wants_stream,
        should_stream=snapshot.should_stream,
        stream_state=snapshot.stream_state,
        config=build_camera_config_dto(snapshot.desired_config),
        device_path=cam.device_path if cam is not None else None,
        camera_name=cam.card_name if cam is not None else None,
        usb_speed_mbps=cam.usb_speed_mbps if cam is not None else None,
        cpu_percent=snapshot.cpu_percent,
        cpu_temp_celsius=snapshot.cpu_temp_celsius,
        pi_rtt_ms=snapshot.pi_rtt_ms,
        usb_warning=snapshot.usb_warning,
        diagnostic=build_camera_diagnostic_dto(snapshot.diagnostic),
    )


def build_agent_command_wire_dto(
    cmd: AgentDesiredState, gcs_mono_ms: float | None = None
) -> PiAgentCommandWireDto:
    """Convert ``AgentDesiredState`` into wire JSON for the Pi agent."""
    return PiAgentCommandWireDto(
        should_stream=cmd.should_stream,
        config=build_camera_config_dto(cmd.config),
        gcs_mono_ms=gcs_mono_ms,
    )


def build_agent_report_wire_dto(
    report: CameraAgentReport, echo_gcs_mono_ms: float | None = None
) -> PiAgentReportWireDto:
    """Convert ``CameraAgentReport`` into wire JSON sent by the Pi agent."""
    cam = report.camera
    return PiAgentReportWireDto(
        stream_state=report.stream_state,
        config=build_camera_config_dto(report.active_config),
        device_path=cam.device_path if cam is not None else None,
        camera_name=cam.card_name if cam is not None else None,
        usb_speed_mbps=cam.usb_speed_mbps if cam is not None else None,
        cpu_percent=report.cpu_percent,
        cpu_temp_celsius=report.cpu_temp_celsius,
        echo_gcs_mono_ms=echo_gcs_mono_ms,
        diagnostic=build_camera_diagnostic_dto(report.diagnostic),
    )


def parse_agent_report_wire_dto(
    dto: PiAgentReportWireDto, pi_rtt_ms: float | None = None
) -> CameraAgentReport:
    """Convert Pi agent wire JSON into a domain ``CameraAgentReport``."""
    cam = (
        DiscoveredCameraDevice(
            device_path=dto.device_path,
            card_name=dto.camera_name or dto.device_path,
            usb_speed_mbps=dto.usb_speed_mbps,
        )
        if dto.device_path
        else None
    )
    diag = (
        CameraDiagnostic(
            code=dto.diagnostic.code,
            title_fa=dto.diagnostic.title_fa,
            fix_fa=dto.diagnostic.fix_fa,
            raw_detail=dto.diagnostic.raw_detail,
        )
        if dto.diagnostic is not None
        else None
    )
    return CameraAgentReport(
        stream_state=dto.stream_state,
        active_config=to_domain_stream_config(dto.config),
        camera=cam,
        cpu_percent=dto.cpu_percent,
        cpu_temp_celsius=dto.cpu_temp_celsius,
        pi_rtt_ms=pi_rtt_ms,
        diagnostic=diag,
    )

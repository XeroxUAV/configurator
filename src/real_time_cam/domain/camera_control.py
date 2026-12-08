"""Pure domain entities for on-demand Pi camera supervision and diagnostics."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from real_time_cam.domain.entities import RESOLUTION_1920X1200, StreamConfig

AUTO_CAMERA_DEVICE: Final[str] = "auto"
DEFAULT_GCS_HTTP_PORT: Final[int] = 8080
DEFAULT_GCS_DISCOVERY_PORT: Final[int] = 14551
DISCOVERY_PROBE_MAGIC: Final[bytes] = b"XEROXUAV_GCS_WHO"
USB3_SUPERSPEED_MIN_MBPS: Final[int] = 5000
POST_ENCODE_QUEUE_BUFFERS: Final[int] = 1


class CameraStreamState(StrEnum):
    """Lifecycle states of the Raspberry Pi on-demand camera pipeline."""

    AGENT_OFFLINE = "agent_offline"
    STANDBY = "standby"
    STARTING = "starting"
    STREAMING = "streaming"
    STOPPING = "stopping"
    ERROR = "error"


class CameraErrorCode(StrEnum):
    """Classified root-cause codes for camera capture and RTSP transport errors."""

    NONE = "none"
    CAMERA_NOT_FOUND = "camera_not_found"
    WRONG_VIDEO_NODE = "wrong_video_node"
    CAMERA_BUSY = "camera_busy"
    PERMISSION_DENIED = "permission_denied"
    MEDIAMTX_UNREACHABLE = "mediamtx_unreachable"
    RTSP_WIFI_TIMEOUT = "rtsp_wifi_timeout"
    MISSING_GST_ELEMENT = "missing_gst_element"
    ENCODER_FAILURE = "encoder_failure"
    PIPELINE_CRASHED = "pipeline_crashed"


@dataclass(frozen=True, slots=True)
class CameraDiagnostic:
    """Actionable operator-facing diagnosis when the camera pipeline fails."""

    code: CameraErrorCode
    title_fa: str
    fix_fa: str
    raw_detail: str = ""


@dataclass(frozen=True, slots=True)
class DiscoveredCameraDevice:
    """Validated V4L2 video capture node discovered on the Raspberry Pi."""

    device_path: str
    card_name: str
    usb_speed_mbps: int | None = None

    def check_usb_bandwidth_warning(self, config: StreamConfig) -> str | None:
        """Warn when a USB 3.0 camera is plugged into a 480 Mbps USB 2.0 port."""
        if (
            self.usb_speed_mbps is None
            or self.usb_speed_mbps >= USB3_SUPERSPEED_MIN_MBPS
        ):
            return None
        if config.resolution == RESOLUTION_1920X1200:
            return (
                f"دوربین به پورت USB 2.0 ({self.usb_speed_mbps} Mbps) وصل است؛ "
                "برای رزولوشن 1920x1200 کابل را به پورت آبی USB 3.0 وصل کنید."
            )
        return (
            f"دوربین روی پورت USB 2.0 ({self.usb_speed_mbps} Mbps) شناسایی شد "
            "(پورت آبی USB 3.0 پایدارتر است)."
        )


@dataclass(frozen=True, slots=True)
class CameraAgentReport:
    """Periodic telemetry and state frame reported by ``xerox-cam-agent`` on Pi."""

    stream_state: CameraStreamState
    active_config: StreamConfig
    camera: DiscoveredCameraDevice | None = None
    cpu_percent: float | None = None
    cpu_temp_celsius: float | None = None
    pi_rtt_ms: float | None = None
    diagnostic: CameraDiagnostic | None = None


@dataclass(frozen=True, slots=True)
class CameraStatusSnapshot:
    """Aggregated camera state broadcast by ``xerox-gcs`` to browser operators."""

    agent_online: bool
    viewer_count: int
    operator_wants_stream: bool
    should_stream: bool
    desired_config: StreamConfig
    stream_state: CameraStreamState
    camera: DiscoveredCameraDevice | None = None
    cpu_percent: float | None = None
    cpu_temp_celsius: float | None = None
    pi_rtt_ms: float | None = None
    usb_warning: str | None = None
    diagnostic: CameraDiagnostic | None = None

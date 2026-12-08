"""GCS-side coordinator for on-demand Pi camera streaming and live quality tuning."""

import asyncio
import contextlib
from dataclasses import dataclass
from typing import Final

from real_time_cam.domain.camera_control import (
    CameraAgentReport,
    CameraStatusSnapshot,
    CameraStreamState,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.entities import StreamConfig

VIEWER_IDLE_GRACE_S: Final[float] = 3.0
MAX_QUEUE_BACKLOG: Final[int] = 16
DEMO_IDLE_CPU_PERCENT: Final[float] = 2.1
DEMO_LOW_RES_CPU_PERCENT: Final[float] = 18.4
DEMO_HIGH_RES_CPU_PERCENT: Final[float] = 36.8
DEMO_SOC_TEMP_CELSIUS: Final[float] = 48.6
DEMO_WIFI_RTT_MS: Final[float] = 6.4
DEMO_USB3_MBPS: Final[int] = 5000
HIGH_RES_WIDTH_THRESHOLD_PX: Final[int] = 1280


@dataclass(frozen=True, slots=True)
class AgentDesiredState:
    """Command pushed from ``xerox-gcs`` down to ``xerox-cam-agent`` on the Pi."""

    should_stream: bool
    config: StreamConfig


def _push_latest_nowait(queue: asyncio.Queue, item: object) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    with contextlib.suppress(asyncio.QueueFull):
        queue.put_nowait(item)


class CameraControlHub:
    """Coordinates browser viewer demand, stream quality, and the Pi agent."""

    def __init__(
        self,
        initial_config: StreamConfig | None = None,
        *,
        demo_mode: bool = False,
        idle_grace_s: float = VIEWER_IDLE_GRACE_S,
    ) -> None:
        """Initialize the camera control hub."""
        self._desired_config = initial_config or StreamConfig()
        self._demo_mode = demo_mode
        self._idle_grace_s = idle_grace_s
        self._operator_wants_stream: bool = True
        self._effective_has_viewers: bool = False
        self._viewer_queues: set[asyncio.Queue[CameraStatusSnapshot]] = set()
        self._agent_queue: asyncio.Queue[AgentDesiredState] | None = None
        self._last_report: CameraAgentReport | None = None
        self._grace_task: asyncio.Task[None] | None = None

    def get_snapshot(self) -> CameraStatusSnapshot:
        """Build the current camera control and health snapshot."""
        if self._demo_mode and self._agent_queue is None:
            return self._build_demo_snapshot()
        agent_online = self._agent_queue is not None
        should_stream = self.should_stream_now()
        report = self._last_report
        camera = report.camera if report is not None else None
        usb_warning = (
            camera.check_usb_bandwidth_warning(self._desired_config)
            if camera is not None
            else None
        )
        stream_state = (
            report.stream_state
            if agent_online and report is not None
            else (
                CameraStreamState.STANDBY
                if agent_online
                else CameraStreamState.AGENT_OFFLINE
            )
        )
        return CameraStatusSnapshot(
            agent_online=agent_online,
            viewer_count=len(self._viewer_queues),
            operator_wants_stream=self._operator_wants_stream,
            should_stream=should_stream,
            desired_config=self._desired_config,
            stream_state=stream_state,
            camera=camera,
            cpu_percent=report.cpu_percent if report is not None else None,
            cpu_temp_celsius=report.cpu_temp_celsius if report is not None else None,
            pi_rtt_ms=report.pi_rtt_ms if report is not None else None,
            usb_warning=usb_warning,
            diagnostic=report.diagnostic if report is not None else None,
        )

    def should_stream_now(self) -> bool:
        """Return ``True`` only when an operator wants video and a viewer is open."""
        has_viewers = bool(self._viewer_queues) or self._effective_has_viewers
        return self._operator_wants_stream and has_viewers

    def update_config(self, config: StreamConfig) -> CameraStatusSnapshot:
        """Apply a new validated ``StreamConfig`` and notify Pi agent + viewers."""
        self._desired_config = config
        self._operator_wants_stream = True
        self._notify_agent_and_viewers()
        return self.get_snapshot()

    def set_operator_demand(self, *, want_stream: bool) -> CameraStatusSnapshot:
        """Start or pause on-demand camera streaming from the operator UI."""
        self._operator_wants_stream = want_stream
        if want_stream and self._viewer_queues:
            self._effective_has_viewers = True
        self._notify_agent_and_viewers()
        return self.get_snapshot()

    def subscribe_viewer(self) -> asyncio.Queue[CameraStatusSnapshot]:
        """Register a browser viewer WebSocket and wake the Pi camera if enabled."""
        if self._grace_task is not None:
            self._grace_task.cancel()
            self._grace_task = None
        queue: asyncio.Queue[CameraStatusSnapshot] = asyncio.Queue(
            maxsize=MAX_QUEUE_BACKLOG
        )
        self._viewer_queues.add(queue)
        self._effective_has_viewers = True
        self._push_to_agent()
        snapshot = self.get_snapshot()
        _push_latest_nowait(queue, snapshot)
        self._broadcast_to_viewers(exclude=queue)
        return queue

    def unsubscribe_viewer(self, queue: asyncio.Queue[CameraStatusSnapshot]) -> None:
        """Unregister a browser viewer; pause Pi camera after short refresh grace."""
        self._viewer_queues.discard(queue)
        if self._viewer_queues:
            self._broadcast_to_viewers()
            return
        if self._idle_grace_s <= 0.0:
            self._effective_has_viewers = False
            self._notify_agent_and_viewers()
            return
        self._schedule_idle_grace()

    def attach_agent(self) -> asyncio.Queue[AgentDesiredState]:
        """Attach a connected Raspberry Pi ``xerox-cam-agent`` WebSocket."""
        cmd_queue: asyncio.Queue[AgentDesiredState] = asyncio.Queue(
            maxsize=MAX_QUEUE_BACKLOG
        )
        self._agent_queue = cmd_queue
        _push_latest_nowait(cmd_queue, self._current_agent_command())
        self._broadcast_to_viewers()
        return cmd_queue

    def detach_agent(self, cmd_queue: asyncio.Queue[AgentDesiredState]) -> None:
        """Detach a disconnected Raspberry Pi agent and update browser viewers."""
        if self._agent_queue is cmd_queue:
            self._agent_queue = None
            self._last_report = None
            self._broadcast_to_viewers()

    def ingest_agent_report(self, report: CameraAgentReport) -> None:
        """Store latest telemetry/diagnostic frame from the Pi camera agent."""
        self._last_report = report
        self._broadcast_to_viewers()

    def _schedule_idle_grace(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._effective_has_viewers = False
            return
        if self._grace_task is not None:
            self._grace_task.cancel()
        self._grace_task = loop.create_task(self._expire_viewer_grace())

    async def _expire_viewer_grace(self) -> None:
        await asyncio.sleep(self._idle_grace_s)
        if not self._viewer_queues:
            self._effective_has_viewers = False
            self._notify_agent_and_viewers()

    def _current_agent_command(self) -> AgentDesiredState:
        return AgentDesiredState(
            should_stream=self.should_stream_now(),
            config=self._desired_config,
        )

    def _notify_agent_and_viewers(self) -> None:
        self._push_to_agent()
        self._broadcast_to_viewers()

    def _push_to_agent(self) -> None:
        if self._agent_queue is not None:
            _push_latest_nowait(self._agent_queue, self._current_agent_command())

    def _broadcast_to_viewers(
        self, exclude: asyncio.Queue[CameraStatusSnapshot] | None = None
    ) -> None:
        snapshot = self.get_snapshot()
        for viewer_q in list(self._viewer_queues):
            if viewer_q is not exclude:
                _push_latest_nowait(viewer_q, snapshot)

    def _build_demo_snapshot(self) -> CameraStatusSnapshot:
        should_stream = self.should_stream_now()
        state = (
            CameraStreamState.STREAMING if should_stream else CameraStreamState.STANDBY
        )
        is_high = (
            self._desired_config.resolution.width_px >= HIGH_RES_WIDTH_THRESHOLD_PX
        )
        cpu_pct = (
            (DEMO_HIGH_RES_CPU_PERCENT if is_high else DEMO_LOW_RES_CPU_PERCENT)
            if should_stream
            else DEMO_IDLE_CPU_PERCENT
        )
        demo_cam = DiscoveredCameraDevice(
            device_path="/dev/video1",
            card_name="Arducam B0495 USB3 (DEMO)",
            usb_speed_mbps=DEMO_USB3_MBPS,
        )
        return CameraStatusSnapshot(
            agent_online=True,
            viewer_count=len(self._viewer_queues),
            operator_wants_stream=self._operator_wants_stream,
            should_stream=should_stream,
            desired_config=self._desired_config,
            stream_state=state,
            camera=demo_cam,
            cpu_percent=cpu_pct,
            cpu_temp_celsius=DEMO_SOC_TEMP_CELSIUS,
            pi_rtt_ms=DEMO_WIFI_RTT_MS,
            usb_warning=None,
            diagnostic=None,
        )

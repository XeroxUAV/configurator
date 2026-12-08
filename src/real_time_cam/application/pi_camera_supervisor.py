"""On-demand GStreamer process supervisor running on the Raspberry Pi."""

import asyncio
import contextlib
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from real_time_cam.domain.camera_control import (
    AUTO_CAMERA_DEVICE,
    CameraAgentReport,
    CameraDiagnostic,
    CameraStreamState,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.entities import RtspPublishEndpoint, StreamConfig
from real_time_cam.domain.ports import (
    AsyncProcessHandle,
    CpuTickSnapshot,
    PipelineBuilderPort,
    ProcessSpawner,
    SystemMetricsPort,
)
from real_time_cam.infrastructure.gstreamer.camera_diagnostics import (
    classify_gstreamer_output,
)
from real_time_cam.infrastructure.system.pi_metrics import compute_cpu_load_percent

STARTUP_CONFIRM_DELAY_S: Final[float] = 0.65
GRACEFUL_STOP_TIMEOUT_S: Final[float] = 1.5
CRASH_RETRY_DELAY_S: Final[float] = 3.0
MAX_LOG_TAIL_LINES: Final[int] = 25

CameraResolver = Callable[
    [str], tuple[DiscoveredCameraDevice | None, CameraDiagnostic | None]
]
RtspTcpProber = Callable[[RtspPublishEndpoint], CameraDiagnostic | None]
ReportCallback = Callable[[CameraAgentReport], None]


@dataclass(frozen=True, slots=True)
class SupervisorDeps:
    """Ports and probes injected into ``PiCameraSupervisor``."""

    pipeline_builder: PipelineBuilderPort
    spawner: ProcessSpawner
    metrics: SystemMetricsPort
    resolve_camera: CameraResolver
    probe_rtsp: RtspTcpProber


class PiCameraSupervisor:
    """Supervises on-demand ``gst-launch-1.0`` so idle Pi CPU stays near 0%."""

    def __init__(
        self,
        deps: SupervisorDeps,
        device_preference: str = AUTO_CAMERA_DEVICE,
        on_report: ReportCallback | None = None,
        retry_delay_s: float = CRASH_RETRY_DELAY_S,
    ) -> None:
        """Create an idle camera supervisor."""
        self._deps = deps
        self._device_pref = device_preference
        self._on_report = on_report
        self._retry_delay_s = retry_delay_s
        self._active_config = StreamConfig()
        self._should_stream = False
        self._state = CameraStreamState.STANDBY
        self._camera: DiscoveredCameraDevice | None = None
        self._diagnostic: CameraDiagnostic | None = None
        self._prev_cpu: CpuTickSnapshot | None = deps.metrics.read_cpu_snapshot()
        self._cpu_percent: float | None = None
        self._handle: AsyncProcessHandle | None = None
        self._runner_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()

    def sample_report(self) -> CameraAgentReport:
        """Refresh host CPU/temperature metrics and build an agent report."""
        cur_cpu = self._deps.metrics.read_cpu_snapshot()
        if self._prev_cpu is not None and cur_cpu is not None:
            self._cpu_percent = compute_cpu_load_percent(self._prev_cpu, cur_cpu)
        if cur_cpu is not None:
            self._prev_cpu = cur_cpu
        if self._camera is None:
            cam, _ = self._deps.resolve_camera(self._device_pref)
            self._camera = cam
        return CameraAgentReport(
            stream_state=self._state,
            active_config=self._active_config,
            camera=self._camera,
            cpu_percent=self._cpu_percent,
            cpu_temp_celsius=self._deps.metrics.read_cpu_temp_celsius(),
            diagnostic=self._diagnostic,
        )

    async def apply_desired_state(
        self,
        *,
        should_stream: bool,
        config: StreamConfig,
        endpoint: RtspPublishEndpoint,
    ) -> None:
        """Start, reconfigure, or stop ``gst-launch-1.0`` to match demand."""
        async with self._lock:
            if not should_stream:
                self._should_stream = False
                await self._stop_pipeline_locked()
                self._diagnostic = None
                self._set_state(CameraStreamState.STANDBY)
                return
            is_running = self._runner_task is not None and not self._runner_task.done()
            if is_running and config == self._active_config:
                return
            self._should_stream = False
            await self._stop_pipeline_locked()
            self._active_config = config
            self._should_stream = True
            self._runner_task = asyncio.create_task(
                self._supervise_loop(config, endpoint)
            )

    async def stop(self) -> None:
        """Unconditionally stop any active GStreamer process (0% idle CPU)."""
        async with self._lock:
            self._should_stream = False
            await self._stop_pipeline_locked()
            self._set_state(CameraStreamState.STANDBY)

    async def _stop_pipeline_locked(self) -> None:
        task = self._runner_task
        self._runner_task = None
        handle = self._handle
        if handle is not None and handle.returncode is None:
            self._set_state(CameraStreamState.STOPPING)
            await _terminate_process_cleanly(handle)
        self._handle = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _supervise_loop(
        self, config: StreamConfig, endpoint: RtspPublishEndpoint
    ) -> None:
        while self._should_stream:
            await self._run_single_attempt(config, endpoint)
            if not self._should_stream:
                return
            await asyncio.sleep(self._retry_delay_s)

    async def _run_single_attempt(
        self, config: StreamConfig, endpoint: RtspPublishEndpoint
    ) -> None:
        self._set_state(CameraStreamState.STARTING)
        camera, cam_err = await asyncio.to_thread(
            self._deps.resolve_camera, self._device_pref
        )
        if cam_err is not None or camera is None:
            self._diagnostic = cam_err
            self._set_state(CameraStreamState.ERROR)
            return
        self._camera = camera
        rtsp_err = await asyncio.to_thread(self._deps.probe_rtsp, endpoint)
        if rtsp_err is not None:
            self._diagnostic = rtsp_err
            self._set_state(CameraStreamState.ERROR)
            return
        await self._spawn_and_monitor(camera.device_path, config, endpoint)

    async def _spawn_and_monitor(
        self,
        device_path: str,
        config: StreamConfig,
        endpoint: RtspPublishEndpoint,
    ) -> None:
        cmd = self._deps.pipeline_builder.build_rtsp_command(
            config, device_path, endpoint
        )
        try:
            handle = await self._deps.spawner(cmd)
        except OSError as exc:
            self._diagnostic = classify_gstreamer_output((str(exc),), -1)
            self._set_state(CameraStreamState.ERROR)
            return
        self._handle = handle
        self._diagnostic = None
        tail: deque[str] = deque(maxlen=MAX_LOG_TAIL_LINES)
        promote_task = asyncio.create_task(self._promote_when_stable(handle))
        try:
            await _drain_output_lines(handle, tail)
            exit_code = await handle.wait_exit()
        finally:
            promote_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await promote_task
        if self._should_stream:
            self._diagnostic = classify_gstreamer_output(tuple(tail), exit_code)
            self._set_state(CameraStreamState.ERROR)

    async def _promote_when_stable(self, handle: AsyncProcessHandle) -> None:
        await asyncio.sleep(STARTUP_CONFIRM_DELAY_S)
        if self._should_stream and handle.returncode is None:
            self._diagnostic = None
            self._set_state(CameraStreamState.STREAMING)

    def _set_state(self, new_state: CameraStreamState) -> None:
        self._state = new_state
        if self._on_report is not None:
            self._on_report(self.sample_report())


async def _drain_output_lines(handle: AsyncProcessHandle, tail: deque[str]) -> None:
    while True:
        line = await handle.read_line()
        if line is None:
            return
        stripped = line.strip()
        if stripped:
            tail.append(stripped)


async def _terminate_process_cleanly(handle: AsyncProcessHandle) -> None:
    handle.send_sigint()
    try:
        await asyncio.wait_for(handle.wait_exit(), timeout=GRACEFUL_STOP_TIMEOUT_S)
    except TimeoutError:
        handle.kill_process()
        await handle.wait_exit()

"""Tests for on-demand CameraControlHub, PiCameraSupervisor, and Camera API/WS."""

import asyncio
from collections.abc import Sequence

from fastapi import status
from fastapi.testclient import TestClient

from real_time_cam.application.camera_hub import CameraControlHub
from real_time_cam.application.pi_camera_supervisor import (
    PiCameraSupervisor,
    SupervisorDeps,
)
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.camera_control import (
    CameraErrorCode,
    CameraStreamState,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.entities import RtspPublishEndpoint, StreamConfig
from real_time_cam.domain.ports import CpuTickSnapshot
from real_time_cam.infrastructure.encoders.registry import (
    create_default_encoder_registry,
)
from real_time_cam.infrastructure.gstreamer.pipeline_builder import GstPipelineBuilder
from real_time_cam.infrastructure.mavlink.fake_link import FakeVehicleLink
from real_time_cam.presentation.api.app import ApiDependencies, create_app

EXPECTED_RECONFIG_SPAWNS = 2
TARGET_HD_BITRATE_KBPS = 4000
FAKE_CLOCK_NOW_S = 50.0


class _FakeProcessHandle:
    def __init__(
        self, output_lines: tuple[str, ...] = (), exit_immediately: bool = False
    ) -> None:
        self._lines = list(output_lines)
        self._returncode: int | None = 1 if exit_immediately else None
        self._exit_event = asyncio.Event()
        if exit_immediately:
            self._exit_event.set()
        self.sigint_sent = False

    @property
    def returncode(self) -> int | None:
        return self._returncode

    async def read_line(self) -> str | None:
        if self._lines:
            return self._lines.pop(0)
        await self._exit_event.wait()
        return None

    async def wait_exit(self) -> int:
        await self._exit_event.wait()
        return self._returncode if self._returncode is not None else 0

    def send_sigint(self) -> None:
        self.sigint_sent = True
        self._returncode = 0
        self._exit_event.set()

    def kill_process(self) -> None:
        self._returncode = -9
        self._exit_event.set()


class _FakeMetrics:
    def read_cpu_snapshot(self) -> CpuTickSnapshot:
        return CpuTickSnapshot(total_ticks=1000, idle_ticks=800)

    def read_cpu_temp_celsius(self) -> float:
        return 46.5


def test_pi_camera_supervisor_starts_on_demand_and_stops_cleanly() -> None:
    """Verify supervisor runs 0 processes when idle and restarts on config change."""
    spawned: list[_FakeProcessHandle] = []
    builder = GstPipelineBuilder(create_default_encoder_registry())

    async def fake_spawner(_argv: Sequence[str]) -> _FakeProcessHandle:
        handle = _FakeProcessHandle()
        spawned.append(handle)
        return handle

    deps = SupervisorDeps(
        pipeline_builder=builder,
        spawner=fake_spawner,
        metrics=_FakeMetrics(),
        resolve_camera=lambda _pref: (
            DiscoveredCameraDevice("/dev/video1", "Arducam USB3", 5000),
            None,
        ),
        probe_rtsp=lambda _ep: None,
    )
    supervisor = PiCameraSupervisor(deps=deps, retry_delay_s=0.05)
    endpoint = RtspPublishEndpoint(host="laptop.local", port=8554)

    async def _scenario() -> None:
        assert supervisor.sample_report().stream_state == CameraStreamState.STANDBY
        assert len(spawned) == 0

        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(fps_hz=30), endpoint=endpoint
        )
        await asyncio.sleep(0.75)
        assert supervisor.sample_report().stream_state == CameraStreamState.STREAMING
        assert len(spawned) == 1

        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(fps_hz=15), endpoint=endpoint
        )
        await asyncio.sleep(0.1)
        assert spawned[0].sigint_sent is True
        assert len(spawned) == EXPECTED_RECONFIG_SPAWNS

        await supervisor.stop()
        assert spawned[1].sigint_sent is True
        assert supervisor.sample_report().stream_state == CameraStreamState.STANDBY

    asyncio.run(_scenario())


def test_pi_camera_supervisor_classifies_gstreamer_crash() -> None:
    """Verify crashed gst-launch-1.0 emits structured Persian diagnostic."""
    builder = GstPipelineBuilder(create_default_encoder_registry())

    async def crashing_spawner(_argv: Sequence[str]) -> _FakeProcessHandle:
        return _FakeProcessHandle(
            output_lines=(
                "ERROR: Device '/dev/video1' failed: Device or resource busy",
            ),
            exit_immediately=True,
        )

    deps = SupervisorDeps(
        pipeline_builder=builder,
        spawner=crashing_spawner,
        metrics=_FakeMetrics(),
        resolve_camera=lambda _pref: (
            DiscoveredCameraDevice("/dev/video1", "Arducam", 5000),
            None,
        ),
        probe_rtsp=lambda _ep: None,
    )
    supervisor = PiCameraSupervisor(deps=deps, retry_delay_s=5.0)
    endpoint = RtspPublishEndpoint(host="laptop.local", port=8554)

    async def _scenario() -> None:
        await supervisor.apply_desired_state(
            should_stream=True, config=StreamConfig(), endpoint=endpoint
        )
        await asyncio.sleep(0.1)
        report = supervisor.sample_report()
        assert report.stream_state == CameraStreamState.ERROR
        assert report.diagnostic is not None
        assert report.diagnostic.code == CameraErrorCode.CAMERA_BUSY
        await supervisor.stop()

    asyncio.run(_scenario())


def _build_camera_test_app(*, demo_mode: bool = False) -> TestClient:
    link = FakeVehicleLink()
    hub = CameraControlHub(demo_mode=demo_mode, idle_grace_s=0.0)
    app = create_app(
        ApiDependencies(
            link=link,
            monitor=VehicleMonitor(link=link, clock=lambda: FAKE_CLOCK_NOW_S),
            extra_allowed_origins=frozenset(),
            camera_hub=hub,
        )
    )
    return TestClient(app)


def test_camera_config_validation_and_demo_mode_standby() -> None:
    """Verify invalid FPS returns 422 and demo mode stays standby with 0 viewers."""
    with _build_camera_test_app(demo_mode=True) as client:
        snap = client.get("/api/camera/status").json()
        assert snap["agent_online"] is True
        assert snap["stream_state"] == "standby"

        bad_cfg = client.put(
            "/api/camera/config",
            json={
                "resolution": "960x600",
                "fps_hz": 999,
                "bitrate_kbps": 2000,
                "encoder_kind": "software_x264",
            },
        )
        assert bad_cfg.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_camera_ws_wakes_pi_agent_and_pauses_on_disconnect() -> None:
    """Verify /ws/camera wakes /ws/pi-agent on open and pauses on Disconnect."""
    with (
        _build_camera_test_app() as client,
        client.websocket_connect("/ws/pi-agent") as agent_ws,
    ):
        assert agent_ws.receive_json()["should_stream"] is False

        with client.websocket_connect("/ws/camera") as viewer_ws:
            assert viewer_ws.receive_json()["should_stream"] is True
            assert agent_ws.receive_json()["should_stream"] is True

            updated = client.put(
                "/api/camera/config",
                json={
                    "resolution": "1920x1200",
                    "fps_hz": 30,
                    "bitrate_kbps": TARGET_HD_BITRATE_KBPS,
                    "encoder_kind": "software_x264",
                    "rtsp_transport": "tcp",
                },
            )
            assert updated.status_code == status.HTTP_200_OK
            reconfig_cmd = agent_ws.receive_json()
            assert reconfig_cmd["config"]["bitrate_kbps"] == TARGET_HD_BITRATE_KBPS
            assert reconfig_cmd["config"]["rtsp_transport"] == "tcp"

            agent_ws.send_json(
                {
                    "stream_state": "streaming",
                    "config": reconfig_cmd["config"],
                    "device_path": "/dev/video1",
                    "camera_name": "Arducam B0495",
                    "usb_speed_mbps": 5000,
                    "cpu_percent": 31.5,
                    "cpu_temp_celsius": 49.0,
                    "echo_gcs_mono_ms": reconfig_cmd["gcs_mono_ms"],
                    "diagnostic": None,
                }
            )
            live_status = client.get("/api/camera/status").json()
            assert live_status["stream_state"] == "streaming"
            assert live_status["pi_rtt_ms"] is not None

            client.post("/api/camera/demand", json={"want_stream": False})
            assert agent_ws.receive_json()["should_stream"] is False

        assert agent_ws.receive_json()["should_stream"] is False

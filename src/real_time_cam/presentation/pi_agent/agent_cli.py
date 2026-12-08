"""Background Raspberry Pi camera agent: 0% idle CPU, instant on-demand RTSP."""

import argparse
import asyncio
import contextlib
from typing import Final

from websockets.asyncio.client import ClientConnection, connect

from real_time_cam.application.pi_camera_supervisor import (
    PiCameraSupervisor,
    SupervisorDeps,
)
from real_time_cam.domain.camera_control import (
    AUTO_CAMERA_DEVICE,
    DEFAULT_GCS_DISCOVERY_PORT,
    DEFAULT_GCS_HTTP_PORT,
    CameraAgentReport,
)
from real_time_cam.domain.constants import (
    DEFAULT_MEDIAMTX_RTSP_PORT,
    DEFAULT_STREAM_PATH,
)
from real_time_cam.domain.entities import RtspPublishEndpoint
from real_time_cam.infrastructure.encoders.registry import (
    create_default_encoder_registry,
)
from real_time_cam.infrastructure.gstreamer.camera_diagnostics import (
    probe_mediamtx_tcp,
    resolve_camera_device,
)
from real_time_cam.infrastructure.gstreamer.pipeline_builder import GstPipelineBuilder
from real_time_cam.infrastructure.gstreamer.subprocess_runner import (
    spawn_gst_subprocess,
)
from real_time_cam.infrastructure.network.lan_discovery import (
    DiscoveredGcsEndpoint,
    probe_gcs_via_udp_broadcast,
    read_host_from_mavlink_router_conf,
)
from real_time_cam.infrastructure.system.pi_metrics import LinuxSystemMetricsReader
from real_time_cam.presentation.api.camera_dto import (
    PiAgentCommandWireDto,
    build_agent_report_wire_dto,
    to_domain_stream_config,
)

AUTO_HOST_TOKEN: Final[str] = "auto"
RECONNECT_INTERVAL_S: Final[float] = 2.5
HEARTBEAT_REPORT_INTERVAL_S: Final[float] = 2.0


def build_agent_arg_parser() -> argparse.ArgumentParser:
    """Build CLI parser for ``xerox-cam-agent`` on the Raspberry Pi."""
    parser = argparse.ArgumentParser(
        description=(
            "Run the XeroxUAV on-demand camera agent (0% encoder CPU while idle; "
            "auto-starts GStreamer when the laptop GCS opens the video feed)."
        )
    )
    parser.add_argument(
        "--gcs-host",
        default=AUTO_HOST_TOKEN,
        help="Laptop IP/hostname, or 'auto' for automatic LAN discovery (default).",
    )
    parser.add_argument(
        "--gcs-port",
        type=int,
        default=DEFAULT_GCS_HTTP_PORT,
        help=f"Laptop xerox-gcs HTTP/WS port (default: {DEFAULT_GCS_HTTP_PORT}).",
    )
    parser.add_argument(
        "--mediamtx-host",
        default="",
        help="Optional MediaMTX host override (defaults to resolved --gcs-host).",
    )
    parser.add_argument(
        "--rtsp-port",
        type=int,
        default=DEFAULT_MEDIAMTX_RTSP_PORT,
        help=f"MediaMTX RTSP port (default: {DEFAULT_MEDIAMTX_RTSP_PORT}).",
    )
    parser.add_argument(
        "--stream-path",
        default=DEFAULT_STREAM_PATH,
        help=f"MediaMTX stream path (default: {DEFAULT_STREAM_PATH}).",
    )
    parser.add_argument(
        "--device",
        default=AUTO_CAMERA_DEVICE,
        help="V4L2 camera path or 'auto' to auto-detect Arducam USB capture node.",
    )
    parser.add_argument(
        "--discovery-port",
        type=int,
        default=DEFAULT_GCS_DISCOVERY_PORT,
        help=f"UDP LAN discovery port (default: {DEFAULT_GCS_DISCOVERY_PORT}).",
    )
    return parser


def resolve_gcs_target(args: argparse.Namespace) -> DiscoveredGcsEndpoint | None:
    """Resolve explicit ``--gcs-host`` or auto-discover ``xerox-gcs`` on the LAN."""
    raw_host = str(args.gcs_host).strip()
    if raw_host and raw_host.lower() != AUTO_HOST_TOKEN:
        return DiscoveredGcsEndpoint(
            host=raw_host,
            http_port=int(args.gcs_port),
            rtsp_port=int(args.rtsp_port),
        )
    found = probe_gcs_via_udp_broadcast(discovery_port=int(args.discovery_port))
    if found is not None:
        return found
    fallback_ip = read_host_from_mavlink_router_conf()
    if fallback_ip is not None:
        return DiscoveredGcsEndpoint(
            host=fallback_ip,
            http_port=int(args.gcs_port),
            rtsp_port=int(args.rtsp_port),
        )
    return None


def create_default_supervisor(
    device_pref: str,
    on_report: object = None,
) -> PiCameraSupervisor:
    """Wire production Linux/GStreamer adapters into ``PiCameraSupervisor``."""
    deps = SupervisorDeps(
        pipeline_builder=GstPipelineBuilder(create_default_encoder_registry()),
        spawner=spawn_gst_subprocess,
        metrics=LinuxSystemMetricsReader(),
        resolve_camera=resolve_camera_device,
        probe_rtsp=probe_mediamtx_tcp,
    )
    callback = on_report if callable(on_report) else None
    return PiCameraSupervisor(
        deps=deps,
        device_preference=device_pref,
        on_report=callback,  # ty: ignore[invalid-argument-type]
    )


async def _periodic_reporter(
    ws: ClientConnection,
    supervisor: PiCameraSupervisor,
    outbox: asyncio.Queue[CameraAgentReport],
) -> None:
    while True:
        try:
            report = await asyncio.wait_for(
                outbox.get(), timeout=HEARTBEAT_REPORT_INTERVAL_S
            )
        except TimeoutError:
            report = supervisor.sample_report()
        wire_json = build_agent_report_wire_dto(report).model_dump_json()
        await ws.send(wire_json)


async def _command_listener(
    ws: ClientConnection,
    supervisor: PiCameraSupervisor,
    endpoint: RtspPublishEndpoint,
) -> None:
    async for raw_msg in ws:
        text = raw_msg.decode("utf-8") if isinstance(raw_msg, bytes) else raw_msg
        cmd_dto = PiAgentCommandWireDto.model_validate_json(text)
        if cmd_dto.gcs_mono_ms is not None:
            pong_json = build_agent_report_wire_dto(
                supervisor.sample_report(), echo_gcs_mono_ms=cmd_dto.gcs_mono_ms
            ).model_dump_json()
            await ws.send(pong_json)
        config = to_domain_stream_config(cmd_dto.config)
        await supervisor.apply_desired_state(
            should_stream=cmd_dto.should_stream,
            config=config,
            endpoint=endpoint,
        )


async def _run_single_ws_session(
    target: DiscoveredGcsEndpoint,
    args: argparse.Namespace,
    supervisor: PiCameraSupervisor,
    outbox: asyncio.Queue[CameraAgentReport],
) -> None:
    ws_url = f"ws://{target.host}:{target.http_port}/ws/pi-agent"
    mediamtx_host = str(args.mediamtx_host).strip() or target.host
    endpoint = RtspPublishEndpoint(
        host=mediamtx_host,
        port=target.rtsp_port,
        stream_path=str(args.stream_path),
    )
    rtsp_url = endpoint.build_rtsp_url()
    print(f"[xerox-cam-agent] Connecting to {ws_url} (RTSP -> {rtsp_url})")
    async with connect(ws_url) as ws:
        print("[xerox-cam-agent] Connected to GCS — standing by (0% encoder CPU).")
        await ws.send(
            build_agent_report_wire_dto(supervisor.sample_report()).model_dump_json()
        )
        reporter_task = asyncio.create_task(_periodic_reporter(ws, supervisor, outbox))
        try:
            await _command_listener(ws, supervisor, endpoint)
        finally:
            reporter_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reporter_task
            await supervisor.stop()


async def run_agent_forever(args: argparse.Namespace) -> None:
    """Reconnect loop keeping Pi idle whenever GCS is unreachable or closed."""
    outbox: asyncio.Queue[CameraAgentReport] = asyncio.Queue(maxsize=32)

    def _enqueue_report(report: CameraAgentReport) -> None:
        if outbox.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                outbox.get_nowait()
        with contextlib.suppress(asyncio.QueueFull):
            outbox.put_nowait(report)

    supervisor = create_default_supervisor(str(args.device), on_report=_enqueue_report)
    try:
        while True:
            target = await asyncio.to_thread(resolve_gcs_target, args)
            if target is not None:
                with contextlib.suppress(OSError, Exception):
                    await _run_single_ws_session(target, args, supervisor, outbox)
            await supervisor.stop()
            await asyncio.sleep(RECONNECT_INTERVAL_S)
    finally:
        await supervisor.stop()


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for ``xerox-cam-agent``."""
    args = build_agent_arg_parser().parse_args(argv)
    try:
        asyncio.run(run_agent_forever(args))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

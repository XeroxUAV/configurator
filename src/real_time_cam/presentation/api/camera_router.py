"""FastAPI HTTP and WebSocket routes for on-demand Pi camera supervision."""

import asyncio
import contextlib
import time
from collections.abc import Callable
from typing import Final

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect, status
from pydantic import ValidationError

from real_time_cam.application.camera_hub import AgentDesiredState, CameraControlHub
from real_time_cam.domain.errors import DomainError
from real_time_cam.presentation.api.camera_dto import (
    CameraConfigDto,
    CameraDemandRequestDto,
    CameraStatusDto,
    PiAgentReportWireDto,
    build_agent_command_wire_dto,
    build_camera_status_dto,
    parse_agent_report_wire_dto,
    to_domain_stream_config,
)

OriginGuard = Callable[[Request], None]
OriginChecker = Callable[[str | None, str | None], bool]
DomainErrorRaiser = Callable[[DomainError], None]
AGENT_PING_INTERVAL_S: Final[float] = 2.0
MS_PER_SECOND: Final[float] = 1000.0
MAX_SANE_RTT_MS: Final[float] = 5000.0


async def _stream_camera_to_viewer(websocket: WebSocket, hub: CameraControlHub) -> None:
    queue = hub.subscribe_viewer()
    try:
        while True:
            snapshot = await queue.get()
            dto = build_camera_status_dto(snapshot)
            await websocket.send_text(dto.model_dump_json())
    except WebSocketDisconnect:
        return
    finally:
        hub.unsubscribe_viewer(queue)


async def _pump_commands_to_agent(
    websocket: WebSocket,
    cmd_queue: asyncio.Queue[AgentDesiredState],
    hub: CameraControlHub,
) -> None:
    while True:
        try:
            cmd = await asyncio.wait_for(cmd_queue.get(), timeout=AGENT_PING_INTERVAL_S)
        except TimeoutError:
            snap = hub.get_snapshot()
            cmd = AgentDesiredState(
                should_stream=snap.should_stream,
                config=snap.desired_config,
            )
        now_ms = time.monotonic() * MS_PER_SECOND
        wire_dto = build_agent_command_wire_dto(cmd, gcs_mono_ms=now_ms)
        await websocket.send_text(wire_dto.model_dump_json())


def _compute_rtt_ms(
    echo_mono_ms: float | None, prev_rtt_ms: float | None
) -> float | None:
    if echo_mono_ms is None:
        return prev_rtt_ms
    sample_ms = time.monotonic() * MS_PER_SECOND - echo_mono_ms
    if not (0.0 <= sample_ms <= MAX_SANE_RTT_MS):
        return prev_rtt_ms
    return round(sample_ms, 1)


async def _receive_reports_from_agent(
    websocket: WebSocket, hub: CameraControlHub
) -> None:
    last_rtt_ms: float | None = None
    while True:
        raw_text = await websocket.receive_text()
        with contextlib.suppress(ValidationError, DomainError):
            wire_dto = PiAgentReportWireDto.model_validate_json(raw_text)
            last_rtt_ms = _compute_rtt_ms(wire_dto.echo_gcs_mono_ms, last_rtt_ms)
            hub.ingest_agent_report(
                parse_agent_report_wire_dto(wire_dto, pi_rtt_ms=last_rtt_ms)
            )


async def _bridge_pi_agent_socket(websocket: WebSocket, hub: CameraControlHub) -> None:
    cmd_queue = hub.attach_agent()
    sender_task = asyncio.create_task(
        _pump_commands_to_agent(websocket, cmd_queue, hub)
    )
    try:
        await _receive_reports_from_agent(websocket, hub)
    except WebSocketDisconnect:
        return
    finally:
        sender_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sender_task
        hub.detach_agent(cmd_queue)


def build_camera_http_router(
    hub: CameraControlHub,
    enforce_origin: OriginGuard,
    raise_domain_error: DomainErrorRaiser,
) -> APIRouter:
    """Build HTTP endpoints for camera status, live quality tuning, and demand."""
    router = APIRouter()

    @router.get("/api/camera/status")
    async def get_camera_status() -> CameraStatusDto:
        return build_camera_status_dto(hub.get_snapshot())

    @router.put("/api/camera/config")
    async def put_camera_config(
        body: CameraConfigDto, request: Request
    ) -> CameraStatusDto:
        enforce_origin(request)
        try:
            config = to_domain_stream_config(body)
        except DomainError as exc:
            raise_domain_error(exc)
            raise
        return build_camera_status_dto(hub.update_config(config))

    @router.post("/api/camera/demand")
    async def post_camera_demand(
        body: CameraDemandRequestDto, request: Request
    ) -> CameraStatusDto:
        enforce_origin(request)
        snapshot = hub.set_operator_demand(want_stream=body.want_stream)
        return build_camera_status_dto(snapshot)

    return router


def build_camera_ws_router(
    hub: CameraControlHub,
    check_origin: OriginChecker,
) -> APIRouter:
    """Build WebSocket endpoints for browser viewers and the Pi camera agent."""
    router = APIRouter()

    @router.websocket("/ws/camera")
    async def stream_camera_status(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host")
        if not check_origin(origin, host):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        await websocket.accept()
        await _stream_camera_to_viewer(websocket, hub)

    @router.websocket("/ws/pi-agent")
    async def connect_pi_agent(websocket: WebSocket) -> None:
        await websocket.accept()
        await _bridge_pi_agent_socket(websocket, hub)

    return router

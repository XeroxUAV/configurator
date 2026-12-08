"""FastAPI HTTP and WebSocket routes for on-demand Pi camera supervision."""

import asyncio
import contextlib
from collections.abc import Callable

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
    websocket: WebSocket, cmd_queue: asyncio.Queue[AgentDesiredState]
) -> None:
    while True:
        cmd = await cmd_queue.get()
        wire_dto = build_agent_command_wire_dto(cmd)
        await websocket.send_text(wire_dto.model_dump_json())


async def _receive_reports_from_agent(
    websocket: WebSocket, hub: CameraControlHub
) -> None:
    while True:
        raw_text = await websocket.receive_text()
        with contextlib.suppress(ValidationError, DomainError):
            wire_dto = PiAgentReportWireDto.model_validate_json(raw_text)
            hub.ingest_agent_report(parse_agent_report_wire_dto(wire_dto))


async def _bridge_pi_agent_socket(websocket: WebSocket, hub: CameraControlHub) -> None:
    cmd_queue = hub.attach_agent()
    sender_task = asyncio.create_task(_pump_commands_to_agent(websocket, cmd_queue))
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

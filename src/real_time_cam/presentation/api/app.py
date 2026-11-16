"""FastAPI application factory for the XeroxUAV ground station backend."""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect, status
from fastapi.staticfiles import StaticFiles

from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.ports import VehicleLinkPort
from real_time_cam.presentation.api.dto import (
    HealthDto,
    TelemetryFrameDto,
    build_telemetry_frame_dto,
)

WEB_ROOT: Final[Path] = Path(__file__).resolve().parents[1] / "web"
HEALTH_STATUS_OK: Final[str] = "ok"
APP_TITLE: Final[str] = "XeroxUAV Ground Station"

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


@dataclass(frozen=True, slots=True)
class ApiDependencies:
    """Everything the HTTP layer needs, injected by the composition root.

    Attributes:
        link: Vehicle link started and stopped with the application.
        monitor: Telemetry source for the WebSocket endpoint.
        extra_allowed_origins: Origins accepted in addition to same-origin,
            e.g. ``http://localhost:5173`` for a separate dev server.
    """

    link: VehicleLinkPort
    monitor: VehicleMonitor
    extra_allowed_origins: frozenset[str]


def is_origin_allowed(
    origin: str | None, host: str | None, extra_allowed_origins: frozenset[str]
) -> bool:
    """Decide whether a WebSocket handshake may proceed.

    Browsers always send ``Origin`` on WebSocket handshakes, so a missing
    header means a non-browser client (a script or a test).

    Args:
        origin: Value of the ``Origin`` header, e.g. ``http://localhost:8080``.
        host: Value of the ``Host`` header, e.g. ``localhost:8080``.
        extra_allowed_origins: Explicitly trusted origins.

    Returns:
        ``True`` for non-browser clients, same-origin pages and trusted origins.
    """
    if origin is None or origin in extra_allowed_origins:
        return True
    return host is not None and urlsplit(origin).netloc == host


def _build_lifespan(dependencies: ApiDependencies) -> Lifespan:
    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        dependencies.link.start()
        monitor_task = asyncio.create_task(dependencies.monitor.run())
        try:
            yield
        finally:
            monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await monitor_task
            dependencies.link.stop()

    return lifespan


async def _stream_frames(websocket: WebSocket, monitor: VehicleMonitor) -> None:
    queue = monitor.subscribe()
    try:
        while True:
            frame_dto: TelemetryFrameDto = build_telemetry_frame_dto(await queue.get())
            await websocket.send_text(frame_dto.model_dump_json())
    except WebSocketDisconnect:
        return
    finally:
        monitor.unsubscribe(queue)


def _build_router(dependencies: ApiDependencies) -> APIRouter:
    router = APIRouter()

    @router.get("/api/health")
    async def get_health() -> HealthDto:
        frame = dependencies.monitor.build_frame()
        return HealthDto(status=HEALTH_STATUS_OK, link_state=frame.link_state)

    @router.websocket("/ws/telemetry")
    async def stream_telemetry(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host")
        if not is_origin_allowed(origin, host, dependencies.extra_allowed_origins):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        await websocket.accept()
        await _stream_frames(websocket, dependencies.monitor)

    return router


def create_app(dependencies: ApiDependencies) -> FastAPI:
    """Build the FastAPI app serving the API, the WebSocket and the web page.

    Args:
        dependencies: Link, monitor and origin policy to wire in.

    Returns:
        An app whose lifespan starts and stops the vehicle link.
    """
    app = FastAPI(title=APP_TITLE, lifespan=_build_lifespan(dependencies))
    app.include_router(_build_router(dependencies))
    app.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="web")
    return app

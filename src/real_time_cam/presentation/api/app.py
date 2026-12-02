"""FastAPI application factory for the XeroxUAV ground station backend."""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, Never
from urllib.parse import urlsplit

from fastapi import (
    APIRouter,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.staticfiles import StaticFiles

from real_time_cam.application.param_service import ParamService
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.errors import (
    DomainError,
    InvalidParamValueError,
    ParamWriteBlockedError,
    ParamWriteConflictError,
    ParamWriteTimeoutError,
    UnknownParamError,
    VehicleCommandRejectedError,
)
from real_time_cam.domain.params import ParamWriteCommand, RebootCommand
from real_time_cam.domain.ports import VehicleLinkPort
from real_time_cam.presentation.api.dto import (
    HealthDto,
    ParamCatalogResponseDto,
    ParamWriteRequestDto,
    ParamWriteResponseDto,
    RebootRequestDto,
    RebootResponseDto,
    TelemetryFrameDto,
    build_param_catalog_dto,
    build_param_write_response_dto,
    build_reboot_response_dto,
    build_telemetry_frame_dto,
)

WEB_ROOT: Final[Path] = Path(__file__).resolve().parents[1] / "web"
HEALTH_STATUS_OK: Final[str] = "ok"
APP_TITLE: Final[str] = "XeroxUAV Ground Station"

DOMAIN_ERROR_STATUS_CODES: Final[Mapping[type[DomainError], int]] = MappingProxyType(
    {
        UnknownParamError: status.HTTP_404_NOT_FOUND,
        InvalidParamValueError: status.HTTP_422_UNPROCESSABLE_CONTENT,
        ParamWriteBlockedError: status.HTTP_403_FORBIDDEN,
        ParamWriteConflictError: status.HTTP_409_CONFLICT,
        ParamWriteTimeoutError: status.HTTP_504_GATEWAY_TIMEOUT,
        VehicleCommandRejectedError: status.HTTP_409_CONFLICT,
    }
)

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


@dataclass(frozen=True, slots=True)
class ApiDependencies:
    """Everything the HTTP layer needs, injected by the composition root."""

    link: VehicleLinkPort
    monitor: VehicleMonitor
    extra_allowed_origins: frozenset[str]
    param_service: ParamService | None = None


def is_origin_allowed(
    origin: str | None, host: str | None, extra_allowed_origins: frozenset[str]
) -> bool:
    """Decide whether a browser request or WebSocket handshake may proceed."""
    if origin is None or origin in extra_allowed_origins:
        return True
    return host is not None and urlsplit(origin).netloc == host


def _enforce_http_origin(request: Request, allowed: frozenset[str]) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if not is_origin_allowed(origin, host, allowed):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="درخواست از مبدأ غیرمجاز مسدود شد.",
        )


def _require_param_service(service: ParamService | None) -> ParamService:
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="سرویس پارامترهای کنترلر پرواز پیکربندی نشده است.",
        )
    return service


def _raise_http_for_domain_error(exc: DomainError) -> Never:
    code = DOMAIN_ERROR_STATUS_CODES.get(type(exc), status.HTTP_400_BAD_REQUEST)
    raise HTTPException(status_code=code, detail=str(exc)) from exc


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


def _build_param_router(dependencies: ApiDependencies) -> APIRouter:
    router = APIRouter()

    @router.get("/api/params")
    async def get_params() -> ParamCatalogResponseDto:
        service = _require_param_service(dependencies.param_service)
        states = await asyncio.to_thread(service.list_parameters)
        frame = dependencies.monitor.build_frame()
        return build_param_catalog_dto(states, service.access_mode, frame)

    @router.post("/api/params/refresh")
    async def refresh_params(request: Request) -> ParamCatalogResponseDto:
        _enforce_http_origin(request, dependencies.extra_allowed_origins)
        service = _require_param_service(dependencies.param_service)
        states = await asyncio.to_thread(service.refresh_parameters)
        frame = dependencies.monitor.build_frame()
        return build_param_catalog_dto(states, service.access_mode, frame)

    @router.put("/api/params/{param_id}")
    async def put_param(
        param_id: str, body: ParamWriteRequestDto, request: Request
    ) -> ParamWriteResponseDto:
        _enforce_http_origin(request, dependencies.extra_allowed_origins)
        service = _require_param_service(dependencies.param_service)
        command = ParamWriteCommand(
            param_id=param_id,
            requested_value=body.value,
            has_confirmed_props_off=body.has_confirmed_props_off,
        )
        try:
            receipt = await asyncio.to_thread(service.write_parameter, command)
        except DomainError as exc:
            _raise_http_for_domain_error(exc)
        return build_param_write_response_dto(receipt)

    @router.post("/api/fc/reboot")
    async def reboot_fc(body: RebootRequestDto, request: Request) -> RebootResponseDto:
        _enforce_http_origin(request, dependencies.extra_allowed_origins)
        service = _require_param_service(dependencies.param_service)
        cmd = RebootCommand(has_confirmed_props_off=body.has_confirmed_props_off)
        try:
            receipt = await asyncio.to_thread(service.reboot_autopilot, cmd)
        except DomainError as exc:
            _raise_http_for_domain_error(exc)
        return build_reboot_response_dto(receipt)

    return router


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
    """Build the FastAPI app serving the API, the WebSocket and the web page."""
    app = FastAPI(title=APP_TITLE, lifespan=_build_lifespan(dependencies))
    app.include_router(_build_router(dependencies))
    app.include_router(_build_param_router(dependencies))
    app.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="web")
    return app

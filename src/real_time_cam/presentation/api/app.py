"""FastAPI application factory for the XeroxUAV ground station backend."""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Final, Never
from urllib.parse import urlsplit

from fastapi import (
    APIRouter,
    FastAPI,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.staticfiles import StaticFiles

<<<<<<< HEAD
from real_time_cam.application.camera_hub import CameraControlHub
from real_time_cam.application.fc_log_hub import FcLogHub
from real_time_cam.application.param_service import ParamService
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.camera_control import DEFAULT_GCS_HTTP_PORT
from real_time_cam.domain.errors import (
    DomainError,
    InvalidEndpointError,
    InvalidParamValueError,
    InvalidStreamConfigError,
=======
from real_time_cam.application.fc_log_hub import FcLogHub
from real_time_cam.application.param_service import ParamService
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.errors import (
    DomainError,
    InvalidParamValueError,
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
    ParamWriteBlockedError,
    ParamWriteConflictError,
    ParamWriteTimeoutError,
    UnknownParamError,
    VehicleCommandRejectedError,
)
from real_time_cam.domain.params import CompassResetCommand, ParamWriteCommand
from real_time_cam.domain.ports import VehicleLinkPort
<<<<<<< HEAD
from real_time_cam.infrastructure.network.lan_discovery import (
    start_gcs_discovery_responder,
)
from real_time_cam.presentation.api.camera_router import (
    build_camera_http_router,
    build_camera_ws_router,
)
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
from real_time_cam.presentation.api.dto import (
    CompassResetRequestDto,
    CompassResetResponseDto,
    FcLogHistoryDto,
    FcLogWsHistoryFrameDto,
    FcLogWsLiveFrameDto,
    FcSoftResetResponseDto,
    HealthDto,
    ParamCatalogResponseDto,
    ParamWriteRequestDto,
    ParamWriteResponseDto,
    TelemetryFrameDto,
    build_compass_reset_response_dto,
    build_fc_log_entry_dto,
    build_fc_log_history_dto,
    build_fc_soft_reset_response_dto,
    build_param_catalog_dto,
    build_param_write_response_dto,
    build_telemetry_frame_dto,
)

WEB_ROOT: Final[Path] = Path(__file__).resolve().parents[1] / "web"
HEALTH_STATUS_OK: Final[str] = "ok"
APP_TITLE: Final[str] = "XeroxUAV Ground Station"

DOMAIN_ERROR_STATUS_CODES: Final[Mapping[type[DomainError], int]] = MappingProxyType(
    {
        UnknownParamError: status.HTTP_404_NOT_FOUND,
        InvalidParamValueError: status.HTTP_422_UNPROCESSABLE_CONTENT,
<<<<<<< HEAD
        InvalidStreamConfigError: status.HTTP_422_UNPROCESSABLE_CONTENT,
        InvalidEndpointError: status.HTTP_422_UNPROCESSABLE_CONTENT,
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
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
    log_hub: FcLogHub = field(default_factory=FcLogHub)
<<<<<<< HEAD
    camera_hub: CameraControlHub = field(default_factory=CameraControlHub)
    enable_lan_discovery: bool = False
    http_port: int = DEFAULT_GCS_HTTP_PORT
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd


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
        dependencies.link.set_log_sink(dependencies.log_hub.publish)
        dependencies.link.start()
        monitor_task = asyncio.create_task(dependencies.monitor.run())
<<<<<<< HEAD
        discovery_transport = (
            await start_gcs_discovery_responder(http_port=dependencies.http_port)
            if dependencies.enable_lan_discovery
            else None
        )
        try:
            yield
        finally:
            if discovery_transport is not None:
                discovery_transport.close()
=======
        try:
            yield
        finally:
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
            monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await monitor_task
            dependencies.link.stop()
            dependencies.link.set_log_sink(None)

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


async def _stream_logs(websocket: WebSocket, log_hub: FcLogHub, after_seq: int) -> None:
    sub = log_hub.subscribe(after_seq=after_seq)
    try:
        history_dto = FcLogWsHistoryFrameDto(
            entries=tuple(build_fc_log_entry_dto(item) for item in sub.backlog)
        )
        await websocket.send_text(history_dto.model_dump_json())
        while True:
            entry = await sub.queue.get()
            live_dto = FcLogWsLiveFrameDto(entry=build_fc_log_entry_dto(entry))
            await websocket.send_text(live_dto.model_dump_json())
    except WebSocketDisconnect:
        return
    finally:
        log_hub.unsubscribe(sub)


def _build_log_router(dependencies: ApiDependencies) -> APIRouter:
    router = APIRouter()

    @router.get("/api/logs")
    async def get_logs(after_seq: int = 0) -> FcLogHistoryDto:
        entries, latest_seq = dependencies.log_hub.get_entries_after(after_seq)
        return build_fc_log_history_dto(entries, latest_seq)

    @router.delete("/api/logs")
    async def clear_logs(request: Request) -> FcLogHistoryDto:
        _enforce_http_origin(request, dependencies.extra_allowed_origins)
        dependencies.log_hub.clear()
        entries, latest_seq = dependencies.log_hub.get_entries_after(0)
        return build_fc_log_history_dto(entries, latest_seq)

    @router.websocket("/ws/logs")
    async def stream_fc_logs(websocket: WebSocket, after_seq: int = 0) -> None:
        origin = websocket.headers.get("origin")
        host = websocket.headers.get("host")
        if not is_origin_allowed(origin, host, dependencies.extra_allowed_origins):
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        await websocket.accept()
        await _stream_logs(websocket, dependencies.log_hub, max(0, after_seq))

    return router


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

    return router


def _build_fc_command_router(dependencies: ApiDependencies) -> APIRouter:
    router = APIRouter()

    @router.post("/api/fc/compass-reset")
    async def reset_compass(
        body: CompassResetRequestDto, request: Request
    ) -> CompassResetResponseDto:
        _enforce_http_origin(request, dependencies.extra_allowed_origins)
        service = _require_param_service(dependencies.param_service)
        cmd = CompassResetCommand(yaw_deg=body.yaw_deg)
        try:
            receipt = await asyncio.to_thread(service.reset_compass, cmd)
        except DomainError as exc:
            _raise_http_for_domain_error(exc)
        return build_compass_reset_response_dto(receipt)

    @router.post("/api/fc/soft-reset")
    async def soft_reset_fc(request: Request) -> FcSoftResetResponseDto:
        _enforce_http_origin(request, dependencies.extra_allowed_origins)
        service = _require_param_service(dependencies.param_service)
        try:
            receipt = await asyncio.to_thread(service.soft_reset_fc)
        except DomainError as exc:
            _raise_http_for_domain_error(exc)
        return build_fc_soft_reset_response_dto(receipt)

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

    @app.middleware("http")
    async def disable_browser_asset_cache(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = (
            "no-store, no-cache, must-revalidate, max-age=0"
        )
        return response

    app.include_router(_build_router(dependencies))
    app.include_router(_build_param_router(dependencies))
    app.include_router(_build_fc_command_router(dependencies))
    app.include_router(_build_log_router(dependencies))
<<<<<<< HEAD
    app.include_router(
        build_camera_http_router(
            hub=dependencies.camera_hub,
            enforce_origin=lambda req: _enforce_http_origin(
                req, dependencies.extra_allowed_origins
            ),
            raise_domain_error=_raise_http_for_domain_error,
        )
    )
    app.include_router(
        build_camera_ws_router(
            hub=dependencies.camera_hub,
            check_origin=lambda origin, host: is_origin_allowed(
                origin, host, dependencies.extra_allowed_origins
            ),
        )
    )
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
    app.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="web")
    return app

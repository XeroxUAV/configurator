"""Pydantic DTOs: the JSON contract between the backend and the browser."""

from typing import Final

from pydantic import BaseModel, ConfigDict

from real_time_cam.domain.fc_logs import FcLogEntry, FcLogSource
from real_time_cam.domain.params import (
    ParamCategory,
    ParamState,
    ParamWriteReceipt,
    RebootReceipt,
    WriteAccessMode,
)
from real_time_cam.domain.telemetry import LinkState, TelemetryFrame, VehicleSnapshot

TELEMETRY_SCHEMA_VERSION: Final[int] = 1


class VehicleDto(BaseModel):
    """Vehicle state in SI units; ``None`` means "not received yet"."""

    model_config = ConfigDict(frozen=True)

    is_armed: bool
    flight_mode_name: str
    battery_voltage_v: float | None
    battery_remaining_percent: int | None
    roll_rad: float | None
    pitch_rad: float | None
    yaw_rad: float | None
    latitude_deg: float | None
    longitude_deg: float | None
    relative_altitude_m: float | None
    ground_speed_mps: float | None


class TelemetryFrameDto(BaseModel):
    """One telemetry WebSocket message."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = TELEMETRY_SCHEMA_VERSION
    link_state: LinkState
    data_age_s: float | None
    packet_loss_percent: float
    vehicle: VehicleDto | None


class HealthDto(BaseModel):
    """Response body of ``GET /api/health``."""

    model_config = ConfigDict(frozen=True)

    status: str
    link_state: LinkState


class ParamChoiceDto(BaseModel):
    """Discrete dropdown choice for an enum-coded FC parameter."""

    model_config = ConfigDict(frozen=True)

    value: float
    label_fa: str


class ParamItemDto(BaseModel):
    """Metadata and newest known value of one allow-listed FC parameter."""

    model_config = ConfigDict(frozen=True)

    param_id: str
    category: ParamCategory
    title_fa: str
    description_fa: str
    unit: str
    min_value: float
    max_value: float
    step: float
    default_value: float
    choices: tuple[ParamChoiceDto, ...]
    current_value: float | None


class ParamCatalogResponseDto(BaseModel):
    """Response body of ``GET /api/params`` and ``POST /api/params/refresh``."""

    model_config = ConfigDict(frozen=True)

    access_mode: WriteAccessMode
    link_state: LinkState
    is_armed: bool | None
    parameters: tuple[ParamItemDto, ...]


class ParamWriteRequestDto(BaseModel):
    """Request body of ``PUT /api/params/{param_id}``."""

    model_config = ConfigDict(frozen=True)

    value: float
    has_confirmed_props_off: bool


class ParamWriteResponseDto(BaseModel):
    """Confirmed receipt returned after ``PUT /api/params/{param_id}``."""

    model_config = ConfigDict(frozen=True)

    param_id: str
    previous_value: float | None
    confirmed_value: float
    attempts_used: int


class RebootRequestDto(BaseModel):
    """Request body of ``POST /api/fc/reboot``."""

    model_config = ConfigDict(frozen=True)

    has_confirmed_props_off: bool


class RebootResponseDto(BaseModel):
    """Confirmed receipt returned after ``POST /api/fc/reboot``."""

    model_config = ConfigDict(frozen=True)

    ack_result_code: int
    message_fa: str


class FcLogEntryDto(BaseModel):
    """One sequenced, timestamped flight-controller log entry."""

    model_config = ConfigDict(frozen=True)

    seq: int
    timestamp_iso: str
    severity_code: int
    severity_label: str
    source: FcLogSource
    text: str


class FcLogHistoryDto(BaseModel):
    """Response body of ``GET /api/logs`` and ``DELETE /api/logs``."""

    model_config = ConfigDict(frozen=True)

    entries: tuple[FcLogEntryDto, ...]
    latest_seq: int


class FcLogWsHistoryFrameDto(BaseModel):
    """Initial WebSocket burst frame carrying buffered log entries."""

    model_config = ConfigDict(frozen=True)

    frame_type: str = "history"
    entries: tuple[FcLogEntryDto, ...]


class FcLogWsLiveFrameDto(BaseModel):
    """Real-time WebSocket push frame carrying one new FC log entry."""

    model_config = ConfigDict(frozen=True)

    frame_type: str = "entry"
    entry: FcLogEntryDto


def build_vehicle_dto(snapshot: VehicleSnapshot) -> VehicleDto:
    """Copy the browser-relevant fields of a snapshot into a DTO."""
    return VehicleDto(
        is_armed=snapshot.is_armed,
        flight_mode_name=snapshot.flight_mode_name,
        battery_voltage_v=snapshot.battery_voltage_v,
        battery_remaining_percent=snapshot.battery_remaining_percent,
        roll_rad=snapshot.roll_rad,
        pitch_rad=snapshot.pitch_rad,
        yaw_rad=snapshot.yaw_rad,
        latitude_deg=snapshot.latitude_deg,
        longitude_deg=snapshot.longitude_deg,
        relative_altitude_m=snapshot.relative_altitude_m,
        ground_speed_mps=snapshot.ground_speed_mps,
    )


def build_telemetry_frame_dto(frame: TelemetryFrame) -> TelemetryFrameDto:
    """Convert a domain telemetry frame into its JSON contract."""
    snapshot = frame.snapshot
    return TelemetryFrameDto(
        link_state=frame.link_state,
        data_age_s=frame.data_age_s,
        packet_loss_percent=frame.packet_loss_percent,
        vehicle=None if snapshot is None else build_vehicle_dto(snapshot),
    )


def build_param_item_dto(state: ParamState) -> ParamItemDto:
    """Convert one domain ``ParamState`` into a browser DTO."""
    spec = state.spec
    return ParamItemDto(
        param_id=spec.param_id,
        category=spec.category,
        title_fa=spec.title_fa,
        description_fa=spec.description_fa,
        unit=spec.unit,
        min_value=spec.min_value,
        max_value=spec.max_value,
        step=spec.step,
        default_value=spec.default_value,
        choices=tuple(
            ParamChoiceDto(value=choice.value, label_fa=choice.label_fa)
            for choice in spec.choices
        ),
        current_value=state.current_value,
    )


def build_param_catalog_dto(
    states: tuple[ParamState, ...],
    access_mode: WriteAccessMode,
    frame: TelemetryFrame,
) -> ParamCatalogResponseDto:
    """Bundle parameter states with live arming/link safety status."""
    is_armed = None if frame.snapshot is None else frame.snapshot.is_armed
    return ParamCatalogResponseDto(
        access_mode=access_mode,
        link_state=frame.link_state,
        is_armed=is_armed,
        parameters=tuple(build_param_item_dto(item) for item in states),
    )


def build_param_write_response_dto(
    receipt: ParamWriteReceipt,
) -> ParamWriteResponseDto:
    """Convert a confirmed domain write receipt into JSON response DTO."""
    return ParamWriteResponseDto(
        param_id=receipt.param_id,
        previous_value=receipt.previous_value,
        confirmed_value=receipt.confirmed_value,
        attempts_used=receipt.attempts_used,
    )


def build_reboot_response_dto(receipt: RebootReceipt) -> RebootResponseDto:
    """Convert a confirmed domain reboot receipt into JSON response DTO."""
    return RebootResponseDto(
        ack_result_code=receipt.ack_result_code,
        message_fa=receipt.message_fa,
    )


def build_fc_log_entry_dto(entry: FcLogEntry) -> FcLogEntryDto:
    """Convert one domain ``FcLogEntry`` into a browser JSON DTO."""
    return FcLogEntryDto(
        seq=entry.seq,
        timestamp_iso=entry.timestamp_iso,
        severity_code=int(entry.severity),
        severity_label=entry.severity.label,
        source=entry.source,
        text=entry.text,
    )


def build_fc_log_history_dto(
    entries: tuple[FcLogEntry, ...], latest_seq: int
) -> FcLogHistoryDto:
    """Convert buffered ``FcLogEntry`` items into ``FcLogHistoryDto``."""
    return FcLogHistoryDto(
        entries=tuple(build_fc_log_entry_dto(item) for item in entries),
        latest_seq=latest_seq,
    )

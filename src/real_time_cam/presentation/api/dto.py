"""Pydantic DTOs: the JSON contract between the backend and the browser."""

from typing import Final

from pydantic import BaseModel, ConfigDict

from real_time_cam.domain.fc_logs import FcLogEntry, FcLogSource
from real_time_cam.domain.params import (
    DEFAULT_COMPASS_YAW_DEG,
    CompassResetReceipt,
    FcSoftResetReceipt,
    ParamCategory,
    ParamState,
    ParamWriteReceipt,
    WriteAccessMode,
)
from real_time_cam.domain.telemetry import LinkState, TelemetryFrame, VehicleSnapshot

TELEMETRY_SCHEMA_VERSION: Final[int] = 1


class VehicleDto(BaseModel):
    """Vehicle state in SI/engineering units; ``None`` means not received yet."""

    model_config = ConfigDict(frozen=True)

    is_armed: bool
    flight_mode_name: str
    system_status_name: str | None = None
    battery_voltage_v: float | None
    battery_current_a: float | None = None
    battery_power_w: float | None = None
    battery_consumed_mah: int | None = None
    battery_remaining_percent: int | None
    cpu_load_percent: float | None = None
    roll_rad: float | None
    pitch_rad: float | None
    yaw_rad: float | None
    roll_speed_radps: float | None = None
    pitch_speed_radps: float | None = None
    yaw_speed_radps: float | None = None
    latitude_deg: float | None
    longitude_deg: float | None
    relative_altitude_m: float | None
    amsl_altitude_m: float | None = None
    ground_speed_mps: float | None
    airspeed_mps: float | None = None
    climb_rate_mps: float | None = None
    throttle_percent: int | None = None
    gps_fix_type: int | None = None
    gps_satellites: int | None = None
    gps_hdop: float | None = None
    home_distance_m: float | None = None
    wp_distance_m: float | None = None
    alt_error_m: float | None = None
    rc_rssi_percent: int | None = None
    vibe_x_mps2: float | None = None
    vibe_y_mps2: float | None = None
    vibe_z_mps2: float | None = None
    vibe_clipping_count: int | None = None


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


class CompassResetRequestDto(BaseModel):
    """Request body of ``POST /api/fc/compass-reset``."""

    model_config = ConfigDict(frozen=True)

    yaw_deg: float = DEFAULT_COMPASS_YAW_DEG


class CompassResetResponseDto(BaseModel):
    """Confirmed receipt returned after ``POST /api/fc/compass-reset``."""

    model_config = ConfigDict(frozen=True)

    ack_result_code: int
    yaw_deg: float
    message: str


class FcSoftResetResponseDto(BaseModel):
    """Confirmed receipt returned after ``POST /api/fc/soft-reset``."""

    model_config = ConfigDict(frozen=True)

    ack_result_code: int
    message: str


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
    voltage = snapshot.battery_voltage_v
    current = snapshot.battery_current_a
    power_w = voltage * current if voltage is not None and current is not None else None
    return VehicleDto(
        is_armed=snapshot.is_armed,
        flight_mode_name=snapshot.flight_mode_name,
        system_status_name=snapshot.system_status_name,
        battery_voltage_v=voltage,
        battery_current_a=current,
        battery_power_w=power_w,
        battery_consumed_mah=snapshot.battery_consumed_mah,
        battery_remaining_percent=snapshot.battery_remaining_percent,
        cpu_load_percent=snapshot.cpu_load_percent,
        roll_rad=snapshot.roll_rad,
        pitch_rad=snapshot.pitch_rad,
        yaw_rad=snapshot.yaw_rad,
        roll_speed_radps=snapshot.roll_speed_radps,
        pitch_speed_radps=snapshot.pitch_speed_radps,
        yaw_speed_radps=snapshot.yaw_speed_radps,
        latitude_deg=snapshot.latitude_deg,
        longitude_deg=snapshot.longitude_deg,
        relative_altitude_m=snapshot.relative_altitude_m,
        amsl_altitude_m=snapshot.amsl_altitude_m,
        ground_speed_mps=snapshot.ground_speed_mps,
        airspeed_mps=snapshot.airspeed_mps,
        climb_rate_mps=snapshot.climb_rate_mps,
        throttle_percent=snapshot.throttle_percent,
        gps_fix_type=snapshot.gps_fix_type,
        gps_satellites=snapshot.gps_satellites,
        gps_hdop=snapshot.gps_hdop,
        home_distance_m=snapshot.home_distance_m,
        wp_distance_m=snapshot.wp_distance_m,
        alt_error_m=snapshot.alt_error_m,
        rc_rssi_percent=snapshot.rc_rssi_percent,
        vibe_x_mps2=snapshot.vibe_x_mps2,
        vibe_y_mps2=snapshot.vibe_y_mps2,
        vibe_z_mps2=snapshot.vibe_z_mps2,
        vibe_clipping_count=snapshot.vibe_clipping_count,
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


def build_compass_reset_response_dto(
    receipt: CompassResetReceipt,
) -> CompassResetResponseDto:
    """Convert a confirmed domain compass reset receipt into JSON response DTO."""
    return CompassResetResponseDto(
        ack_result_code=receipt.ack_result_code,
        yaw_deg=receipt.yaw_deg,
        message=receipt.message,
    )


def build_fc_soft_reset_response_dto(
    receipt: FcSoftResetReceipt,
) -> FcSoftResetResponseDto:
    """Convert a confirmed domain FC soft-reset receipt into JSON response DTO."""
    return FcSoftResetResponseDto(
        ack_result_code=receipt.ack_result_code,
        message=receipt.message,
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

"""Application service enforcing guarded flight-controller parameter changes."""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.errors import (
    ParamWriteBlockedError,
    ParamWriteConflictError,
    ParamWriteTimeoutError,
    UnknownParamError,
    VehicleCommandRejectedError,
)
from real_time_cam.domain.params import (
    COMMAND_ACK_TIMEOUT_S,
    COMPASS_RESET_AUDIT_ACTION_ID,
    FALLBACK_WMM_LATITUDE_DEG,
    FALLBACK_WMM_LONGITUDE_DEG,
    MAV_CMD_FIXED_MAG_CAL_YAW_ID,
    MAV_CMD_PREFLIGHT_REBOOT_ID,
    MAV_RESULT_ACCEPTED_CODE,
    MAX_PARAM_WRITE_ATTEMPTS,
    PARAM_ACK_TIMEOUT_S,
    PARAM_REFRESH_WAIT_S,
    SOFT_RESET_AUDIT_ACTION_ID,
    CompassResetCommand,
    CompassResetReceipt,
    FcSoftResetReceipt,
    ParamAuditRecord,
    ParamSpec,
    ParamState,
    ParamWriteCommand,
    ParamWriteOutcome,
    ParamWriteReceipt,
    WriteAccessMode,
    normalize_compass_yaw_deg,
    validate_requested_value,
    values_match,
)
from real_time_cam.domain.ports import ParamAuditPort, ParamTransportPort
from real_time_cam.domain.telemetry import LinkState, VehicleSnapshot

PER_PARAM_REFRESH_SLICE_S: Final[float] = 0.12
MIN_VALID_COORD_DEG: Final[float] = 1e-4


def default_utc_iso_now() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def _resolve_wmm_coordinates(snapshot: VehicleSnapshot) -> tuple[float, float]:
    """Select live GNSS coordinates if valid, else fallback bench coordinates."""
    lat = snapshot.latitude_deg
    lon = snapshot.longitude_deg
    if (
        lat is not None
        and lon is not None
        and (abs(lat) > MIN_VALID_COORD_DEG or abs(lon) > MIN_VALID_COORD_DEG)
    ):
        return lat, lon
    return FALLBACK_WMM_LATITUDE_DEG, FALLBACK_WMM_LONGITUDE_DEG


@dataclass(frozen=True, slots=True)
class ParamServiceConfig:
    """Configuration and clocks injected into ``ParamService``."""

    catalog: tuple[ParamSpec, ...]
    access_mode: WriteAccessMode
    clock: Callable[[], float]
    utc_iso_clock: Callable[[], str] = default_utc_iso_now


class ParamService:
    """Coordinates allow-listed parameter reads, writes, and compass alignment."""

    def __init__(
        self,
        monitor: VehicleMonitor,
        transport: ParamTransportPort,
        audit: ParamAuditPort,
        config: ParamServiceConfig,
    ) -> None:
        """Create the parameter service."""
        self._monitor = monitor
        self._transport = transport
        self._audit = audit
        self._config = config
        self._specs_by_id: dict[str, ParamSpec] = {
            spec.param_id: spec for spec in config.catalog
        }
        self._write_lock = threading.Lock()

    @property
    def access_mode(self) -> WriteAccessMode:
        """Return whether guarded writes are enabled on this server instance."""
        return self._config.access_mode

    def list_parameters(self) -> tuple[ParamState, ...]:
        """Return all allow-listed parameters with newest cached FC values."""
        is_online = self._monitor.build_frame().link_state == LinkState.ONLINE
        states: list[ParamState] = []
        for spec in self._config.catalog:
            sample = self._transport.get_cached_param(spec.param_id)
            if sample is None and is_online:
                self._transport.request_param_read(spec.param_id)
            states.append(
                ParamState(
                    spec=spec,
                    current_value=sample.value if sample is not None else None,
                    updated_at_monotonic_s=(
                        sample.received_at_monotonic_s if sample is not None else None
                    ),
                )
            )
        return tuple(states)

    def refresh_parameters(self) -> tuple[ParamState, ...]:
        """Actively request every allow-listed parameter from the FC."""
        if self._monitor.build_frame().link_state != LinkState.ONLINE:
            return self.list_parameters()
        started_s = self._config.clock()
        for spec in self._config.catalog:
            self._transport.request_param_read(spec.param_id)
        slice_s = min(
            PER_PARAM_REFRESH_SLICE_S,
            PARAM_REFRESH_WAIT_S / max(1, len(self._config.catalog)),
        )
        for spec in self._config.catalog:
            self._transport.wait_for_param_value(spec.param_id, started_s, slice_s)
        return self.list_parameters()

    def write_parameter(self, command: ParamWriteCommand) -> ParamWriteReceipt:
        """Validate all safety gates, backup, write, confirm, and audit."""
        normalized_id = command.param_id.strip().upper()
        spec = self._lookup_spec(normalized_id)
        validated = validate_requested_value(spec, command.requested_value)
        self._enforce_param_safety_gates(spec.param_id, validated, command)
        if not self._write_lock.acquire(blocking=False):
            self._audit.append_record(
                ParamAuditRecord(
                    timestamp_iso=self._config.utc_iso_clock(),
                    param_id=spec.param_id,
                    previous_value=None,
                    requested_value=validated,
                    confirmed_value=None,
                    attempts_used=0,
                    outcome=ParamWriteOutcome.CONFLICT,
                    detail="Another parameter write is already in progress.",
                )
            )
            msg = "تغییر پارامتر دیگری در حال انجام است؛ چند لحظه صبر کنید."
            raise ParamWriteConflictError(msg)
        try:
            return self._execute_locked_write(spec.param_id, validated)
        finally:
            self._write_lock.release()

    def reset_compass(self, command: CompassResetCommand) -> CompassResetReceipt:
        """Send a single-shot disarmed compass yaw alignment command to the FC."""
        yaw_deg = normalize_compass_yaw_deg(command.yaw_deg)
        snapshot = self._require_disarmed_vehicle_for_compass(yaw_deg)
        if not self._write_lock.acquire(blocking=False):
            self._audit_compass(
                yaw_deg,
                None,
                ParamWriteOutcome.CONFLICT,
                "Another FC action is already in progress.",
            )
            msg = "Another flight-controller action is already in progress."
            raise ParamWriteConflictError(msg)
        try:
            return self._execute_locked_compass_reset(yaw_deg, snapshot)
        finally:
            self._write_lock.release()

    def soft_reset_fc(self) -> FcSoftResetReceipt:
        """Soft-reset a disarmed FC to silence ESC beacon and auto-rewake streams."""
        self._require_disarmed_vehicle_for_soft_reset()
        if not self._write_lock.acquire(blocking=False):
            self._audit_soft_reset(
                None,
                ParamWriteOutcome.CONFLICT,
                "Another FC action is already in progress.",
            )
            msg = "Another flight-controller action is already in progress."
            raise ParamWriteConflictError(msg)
        try:
            return self._execute_locked_soft_reset()
        finally:
            self._write_lock.release()

    def _lookup_spec(self, param_id: str) -> ParamSpec:
        spec = self._specs_by_id.get(param_id)
        if spec is None:
            msg = f"پارامتر '{param_id}' در فهرست مجاز ایستگاه زمینی نیست."
            raise UnknownParamError(msg)
        return spec

    def _enforce_param_safety_gates(
        self,
        param_id: str,
        validated: float,
        command: ParamWriteCommand,
    ) -> None:
        reason = self._check_param_block_reason(command)
        if reason is None:
            return
        self._audit.append_record(
            ParamAuditRecord(
                timestamp_iso=self._config.utc_iso_clock(),
                param_id=param_id,
                previous_value=None,
                requested_value=validated,
                confirmed_value=None,
                attempts_used=0,
                outcome=ParamWriteOutcome.BLOCKED,
                detail=reason,
            )
        )
        raise ParamWriteBlockedError(reason)

    def _check_param_block_reason(self, command: ParamWriteCommand) -> str | None:
        if self._config.access_mode != WriteAccessMode.GUARDED_WRITE:
            return (
                "سرور در حالت فقط‌خواندنی است؛ برای مجوز ویرایش با فلگ "
                "--enable-param-writes اجرا کنید."
            )
        if not command.has_confirmed_props_off:
            return "ابتدا باز بودن فیزیکی ملخ‌ها را در نوار ایمنی تأیید کنید."
        return self._check_vehicle_ready_reason()

    def _check_vehicle_ready_reason(self) -> str | None:
        frame = self._monitor.build_frame()
        if frame.link_state != LinkState.ONLINE or frame.snapshot is None:
            return "لینک تله‌متری با کنترلر پرواز برقرار یا تازه (ONLINE) نیست."
        if frame.snapshot.is_armed:
            return "موتورها مسلح (ARMED) هستند! تغییر پارامتر در حالت مسلح ممنوع است."
        return None

    def _require_disarmed_vehicle_for_compass(self, yaw_deg: float) -> VehicleSnapshot:
        frame = self._monitor.build_frame()
        if frame.link_state != LinkState.ONLINE or frame.snapshot is None:
            reason = "FC telemetry link is not ONLINE — cannot reset compass."
            self._audit_compass(yaw_deg, None, ParamWriteOutcome.BLOCKED, reason)
            raise ParamWriteBlockedError(reason)
        if frame.snapshot.is_armed:
            reason = "Motors are ARMED — compass reset is forbidden while armed."
            self._audit_compass(yaw_deg, None, ParamWriteOutcome.BLOCKED, reason)
            raise ParamWriteBlockedError(reason)
        return frame.snapshot

    def _require_disarmed_vehicle_for_soft_reset(self) -> None:
        frame = self._monitor.build_frame()
        if frame.link_state != LinkState.ONLINE or frame.snapshot is None:
            reason = "FC telemetry link is not ONLINE — cannot soft-reset FC."
            self._audit_soft_reset(None, ParamWriteOutcome.BLOCKED, reason)
            raise ParamWriteBlockedError(reason)
        if frame.snapshot.is_armed:
            reason = "Motors are ARMED — FC soft-reset is forbidden while armed."
            self._audit_soft_reset(None, ParamWriteOutcome.BLOCKED, reason)
            raise ParamWriteBlockedError(reason)

    def _execute_locked_write(
        self, param_id: str, validated: float
    ) -> ParamWriteReceipt:
        previous = self._read_previous_value(param_id)
        self._save_current_backup()
        confirmed, attempts = self._send_with_retries(param_id, validated)
        if confirmed is None:
            self._audit.append_record(
                ParamAuditRecord(
                    timestamp_iso=self._config.utc_iso_clock(),
                    param_id=param_id,
                    previous_value=previous,
                    requested_value=validated,
                    confirmed_value=None,
                    attempts_used=attempts,
                    outcome=ParamWriteOutcome.TIMEOUT,
                    detail=f"No matching PARAM_VALUE after {attempts} attempts.",
                )
            )
            msg = f"کنترلر پرواز تغییر {param_id} را پس از {attempts} تلاش تأیید نکرد."
            raise ParamWriteTimeoutError(msg)
        self._audit.append_record(
            ParamAuditRecord(
                timestamp_iso=self._config.utc_iso_clock(),
                param_id=param_id,
                previous_value=previous,
                requested_value=validated,
                confirmed_value=confirmed,
                attempts_used=attempts,
                outcome=ParamWriteOutcome.CONFIRMED,
                detail="Confirmed via PARAM_VALUE.",
            )
        )
        return ParamWriteReceipt(
            param_id=param_id,
            previous_value=previous,
            confirmed_value=confirmed,
            attempts_used=attempts,
        )

    def _read_previous_value(self, param_id: str) -> float | None:
        cached = self._transport.get_cached_param(param_id)
        if cached is not None:
            return cached.value
        asked_at_s = self._config.clock()
        self._transport.request_param_read(param_id)
        fetched = self._transport.wait_for_param_value(
            param_id, asked_at_s, PARAM_ACK_TIMEOUT_S
        )
        return fetched.value if fetched is not None else None

    def _save_current_backup(self) -> None:
        snapshot_pairs: list[tuple[str, float]] = []
        for spec in self._config.catalog:
            sample = self._transport.get_cached_param(spec.param_id)
            if sample is not None:
                snapshot_pairs.append((spec.param_id, sample.value))
        self._audit.save_backup(tuple(snapshot_pairs), self._config.utc_iso_clock())

    def _send_with_retries(
        self, param_id: str, requested_value: float
    ) -> tuple[float | None, int]:
        for attempt in range(1, MAX_PARAM_WRITE_ATTEMPTS + 1):
            sent_at_s = self._config.clock()
            self._transport.send_param_set(param_id, requested_value)
            sample = self._transport.wait_for_param_value(
                param_id, sent_at_s, PARAM_ACK_TIMEOUT_S
            )
            if sample is not None and values_match(sample.value, requested_value):
                return sample.value, attempt
        return None, MAX_PARAM_WRITE_ATTEMPTS

    def _execute_locked_compass_reset(
        self, yaw_deg: float, snapshot: VehicleSnapshot
    ) -> CompassResetReceipt:
        lat_deg, lon_deg = _resolve_wmm_coordinates(snapshot)
        sent_at_s = self._config.clock()
        self._transport.send_compass_reset(yaw_deg, lat_deg, lon_deg)
        ack = self._transport.wait_for_command_ack(
            MAV_CMD_FIXED_MAG_CAL_YAW_ID, sent_at_s, COMMAND_ACK_TIMEOUT_S
        )
        if ack is None:
            self._audit_compass(
                yaw_deg, None, ParamWriteOutcome.TIMEOUT, "No COMMAND_ACK."
            )
            msg = "Compass reset command sent, but no COMMAND_ACK arrived in time."
            raise ParamWriteTimeoutError(msg)
        if ack.result_code != MAV_RESULT_ACCEPTED_CODE:
            detail = f"COMMAND_ACK rejected with code={ack.result_code}."
            self._audit_compass(
                yaw_deg, float(ack.result_code), ParamWriteOutcome.REJECTED, detail
            )
            msg = f"FC rejected compass reset (MAV_RESULT={ack.result_code})."
            raise VehicleCommandRejectedError(msg)
        self._audit_compass(
            yaw_deg, 0.0, ParamWriteOutcome.CONFIRMED, "Compass reset accepted."
        )
        return CompassResetReceipt(
            ack_result_code=ack.result_code,
            yaw_deg=yaw_deg,
            message=f"Compass offsets aligned to {yaw_deg:.0f}° via WMM.",
        )

    def _audit_compass(
        self,
        yaw_deg: float,
        confirmed: float | None,
        outcome: ParamWriteOutcome,
        detail: str,
    ) -> None:
        self._audit.append_record(
            ParamAuditRecord(
                timestamp_iso=self._config.utc_iso_clock(),
                param_id=COMPASS_RESET_AUDIT_ACTION_ID,
                previous_value=None,
                requested_value=yaw_deg,
                confirmed_value=confirmed,
                attempts_used=1,
                outcome=outcome,
                detail=detail,
            )
        )

    def _execute_locked_soft_reset(self) -> FcSoftResetReceipt:
        sent_at_s = self._config.clock()
        self._transport.send_fc_soft_reset()
        ack = self._transport.wait_for_command_ack(
            MAV_CMD_PREFLIGHT_REBOOT_ID, sent_at_s, COMMAND_ACK_TIMEOUT_S
        )
        if ack is None:
            self._audit_soft_reset(None, ParamWriteOutcome.TIMEOUT, "No COMMAND_ACK.")
            msg = (
                "Soft-reset sent, but no COMMAND_ACK arrived "
                "(if FC is rebooting, streams will auto-resume in ~3 s)."
            )
            raise ParamWriteTimeoutError(msg)
        if ack.result_code != MAV_RESULT_ACCEPTED_CODE:
            detail = f"COMMAND_ACK rejected with code={ack.result_code}."
            self._audit_soft_reset(
                float(ack.result_code), ParamWriteOutcome.REJECTED, detail
            )
            msg = f"FC rejected soft-reset (MAV_RESULT={ack.result_code})."
            raise VehicleCommandRejectedError(msg)
        self._audit_soft_reset(0.0, ParamWriteOutcome.CONFIRMED, "Soft-reset accepted.")
        return FcSoftResetReceipt(
            ack_result_code=ack.result_code,
            message=(
                "FC soft-reset accepted — ESC beacon silenced; "
                "telemetry streams will auto-resume in ~3 s."
            ),
        )

    def _audit_soft_reset(
        self,
        confirmed: float | None,
        outcome: ParamWriteOutcome,
        detail: str,
    ) -> None:
        self._audit.append_record(
            ParamAuditRecord(
                timestamp_iso=self._config.utc_iso_clock(),
                param_id=SOFT_RESET_AUDIT_ACTION_ID,
                previous_value=None,
                requested_value=1.0,
                confirmed_value=confirmed,
                attempts_used=1,
                outcome=outcome,
                detail=detail,
            )
        )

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
    MAV_CMD_REBOOT_AUTOPILOT_ID,
    MAV_RESULT_ACCEPTED_CODE,
    MAX_PARAM_WRITE_ATTEMPTS,
    PARAM_ACK_TIMEOUT_S,
    PARAM_REFRESH_WAIT_S,
    REBOOT_AUDIT_ACTION_ID,
    ParamAuditRecord,
    ParamSpec,
    ParamState,
    ParamWriteCommand,
    ParamWriteOutcome,
    ParamWriteReceipt,
    RebootCommand,
    RebootReceipt,
    WriteAccessMode,
    validate_requested_value,
    values_match,
)
from real_time_cam.domain.ports import ParamAuditPort, ParamTransportPort
from real_time_cam.domain.telemetry import LinkState

PER_PARAM_REFRESH_SLICE_S: Final[float] = 0.12


def default_utc_iso_now() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class ParamServiceConfig:
    """Configuration and clocks injected into ``ParamService``."""

    catalog: tuple[ParamSpec, ...]
    access_mode: WriteAccessMode
    clock: Callable[[], float]
    utc_iso_clock: Callable[[], str] = default_utc_iso_now


class ParamService:
    """Coordinates allow-listed parameter reads and safety-gated writes."""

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
        self._enforce_safety_gates(spec.param_id, validated, command)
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

    def reboot_autopilot(self, command: RebootCommand) -> RebootReceipt:
        """Send a single guarded reboot command to a disarmed autopilot."""
        self._enforce_safety_gates(REBOOT_AUDIT_ACTION_ID, 1.0, command)
        if not self._write_lock.acquire(blocking=False):
            self._audit.append_record(
                ParamAuditRecord(
                    timestamp_iso=self._config.utc_iso_clock(),
                    param_id=REBOOT_AUDIT_ACTION_ID,
                    previous_value=None,
                    requested_value=1.0,
                    confirmed_value=None,
                    attempts_used=0,
                    outcome=ParamWriteOutcome.CONFLICT,
                    detail="Another FC action is already in progress.",
                )
            )
            msg = "عملیات دیگری روی کنترلر پرواز در جریان است؛ چند لحظه صبر کنید."
            raise ParamWriteConflictError(msg)
        try:
            return self._execute_locked_reboot()
        finally:
            self._write_lock.release()

    def _lookup_spec(self, param_id: str) -> ParamSpec:
        spec = self._specs_by_id.get(param_id)
        if spec is None:
            msg = f"پارامتر '{param_id}' در فهرست مجاز ایستگاه زمینی نیست."
            raise UnknownParamError(msg)
        return spec

    def _enforce_safety_gates(
        self,
        param_id: str,
        validated: float,
        command: ParamWriteCommand | RebootCommand,
    ) -> None:
        reason = self._check_block_reason(command)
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

    def _check_block_reason(
        self, command: ParamWriteCommand | RebootCommand
    ) -> str | None:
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

    def _execute_locked_reboot(self) -> RebootReceipt:
        sent_at_s = self._config.clock()
        self._transport.send_reboot_autopilot()
        ack = self._transport.wait_for_command_ack(
            MAV_CMD_REBOOT_AUTOPILOT_ID, sent_at_s, COMMAND_ACK_TIMEOUT_S
        )
        if ack is None:
            self._audit_reboot(None, ParamWriteOutcome.TIMEOUT, "No COMMAND_ACK.")
            msg = (
                "فرمان ریبوت ارسال شد اما تأییدیه COMMAND_ACK نرسید "
                "(اگر برد در حال ریست است چند ثانیه صبر کنید)."
            )
            raise ParamWriteTimeoutError(msg)
        if ack.result_code != MAV_RESULT_ACCEPTED_CODE:
            detail = f"COMMAND_ACK rejected with code={ack.result_code}."
            self._audit_reboot(
                float(ack.result_code), ParamWriteOutcome.REJECTED, detail
            )
            msg = f"کنترلر پرواز فرمان ریبوت را نپذیرفت (کد نتیجه: {ack.result_code})."
            raise VehicleCommandRejectedError(msg)
        self._audit_reboot(0.0, ParamWriteOutcome.CONFIRMED, "Reboot accepted.")
        return RebootReceipt(
            ack_result_code=ack.result_code,
            message_fa=(
                "فرمان ریبوت پذیرفته شد؛ کنترلر پرواز در حال راه‌اندازی مجدد است "
                "(بوق قطع می‌شود و تله‌متری چند ثانیه دیگر خودکار برمی‌گردد)."
            ),
        )

    def _audit_reboot(
        self, confirmed: float | None, outcome: ParamWriteOutcome, detail: str
    ) -> None:
        self._audit.append_record(
            ParamAuditRecord(
                timestamp_iso=self._config.utc_iso_clock(),
                param_id=REBOOT_AUDIT_ACTION_ID,
                previous_value=None,
                requested_value=1.0,
                confirmed_value=confirmed,
                attempts_used=1,
                outcome=outcome,
                detail=detail,
            )
        )

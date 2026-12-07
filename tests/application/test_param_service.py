"""Unit tests for the guarded ParamService, safety gates, and compass reset."""

import pytest

from real_time_cam.application.param_service import ParamService, ParamServiceConfig
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.errors import (
    InvalidParamValueError,
    ParamWriteBlockedError,
    ParamWriteConflictError,
    ParamWriteTimeoutError,
    UnknownParamError,
    VehicleCommandRejectedError,
)
from real_time_cam.domain.params import (
    FALLBACK_WMM_LATITUDE_DEG,
    FALLBACK_WMM_LONGITUDE_DEG,
    MAX_PARAM_WRITE_ATTEMPTS,
    CompassResetCommand,
    ParamCategory,
    ParamSpec,
    ParamWriteCommand,
    ParamWriteOutcome,
    WriteAccessMode,
)
from real_time_cam.domain.ports import CachedParamSample
from real_time_cam.domain.telemetry import VehicleSnapshot
from real_time_cam.infrastructure.audit.param_audit_log import InMemoryParamAuditLog
from real_time_cam.infrastructure.mavlink.fake_link import FakeVehicleLink

SAMPLE_CATALOG_COUNT: int = 2
SECOND_ATTEMPT: int = 2
LIVE_LAT_DEG: float = 35.75
LIVE_LON_DEG: float = 51.42
CUSTOM_YAW_DEG: float = 90.0


def _build_snapshot(
    *,
    is_armed: bool = False,
    t_s: float = 10.0,
    lat_deg: float | None = None,
    lon_deg: float | None = None,
) -> VehicleSnapshot:
    return VehicleSnapshot(
        is_armed=is_armed,
        flight_mode_name="LOITER",
        heartbeat_at_monotonic_s=t_s,
        received_at_monotonic_s=t_s,
        battery_voltage_v=16.2,
        battery_remaining_percent=85,
        roll_rad=0.0,
        pitch_rad=0.0,
        yaw_rad=0.0,
        latitude_deg=lat_deg,
        longitude_deg=lon_deg,
        relative_altitude_m=0.0,
        ground_speed_mps=0.0,
    )


def _sample_catalog() -> tuple[ParamSpec, ...]:
    return (
        ParamSpec(
            param_id="RTL_ALT",
            category=ParamCategory.RTL_AND_FENCE,
            title_fa="ارتفاع RTL",
            description_fa="ارتفاع بازگشت.",
            unit="cm",
            min_value=200.0,
            max_value=10000.0,
            step=50.0,
            default_value=1500.0,
        ),
        ParamSpec(
            param_id="ANGLE_MAX",
            category=ParamCategory.FLIGHT_MODES,
            title_fa="زاویه خم‌شدن",
            description_fa="سقف Roll/Pitch.",
            unit="cdeg",
            min_value=1000.0,
            max_value=6000.0,
            step=100.0,
            default_value=3000.0,
        ),
    )


def _build_harness(
    access_mode: WriteAccessMode = WriteAccessMode.GUARDED_WRITE,
) -> tuple[ParamService, FakeVehicleLink, InMemoryParamAuditLog]:
    now_s = 10.0
    link = FakeVehicleLink(clock=lambda: now_s)
    link.seed_param("RTL_ALT", 1500.0, now_s)
    link.seed_param("ANGLE_MAX", 3000.0, now_s)
    link.set_snapshot(_build_snapshot(is_armed=False, t_s=now_s))
    monitor = VehicleMonitor(link=link, clock=lambda: now_s)
    audit = InMemoryParamAuditLog()
    service = ParamService(
        monitor=monitor,
        transport=link,
        audit=audit,
        config=ParamServiceConfig(
            catalog=_sample_catalog(),
            access_mode=access_mode,
            clock=lambda: now_s,
            utc_iso_clock=lambda: "2026-11-14T12:00:00Z",
        ),
    )
    return service, link, audit


def test_list_and_refresh_parameters_return_current_values() -> None:
    service, link, _audit = _build_harness()
    states = service.list_parameters()
    assert len(states) == SAMPLE_CATALOG_COUNT
    assert states[0].current_value == pytest.approx(1500.0)

    refreshed = service.refresh_parameters()
    assert len(refreshed) == SAMPLE_CATALOG_COUNT
    assert "RTL_ALT" in link.read_requests


def test_write_succeeds_saves_backup_and_audits_when_all_gates_pass() -> None:
    service, _link, audit = _build_harness()
    receipt = service.write_parameter(
        ParamWriteCommand(
            param_id="rtl_alt",
            requested_value=2200.0,
            has_confirmed_props_off=True,
        )
    )
    assert receipt.param_id == "RTL_ALT"
    assert receipt.previous_value == pytest.approx(1500.0)
    assert receipt.confirmed_value == pytest.approx(2200.0)
    assert receipt.attempts_used == 1
    assert len(audit.backups) == 1
    assert dict(audit.backups[0][1])["RTL_ALT"] == pytest.approx(1500.0)
    assert audit.records[-1].outcome == ParamWriteOutcome.CONFIRMED


def test_write_blocked_in_read_only_mode() -> None:
    service, _link, audit = _build_harness(access_mode=WriteAccessMode.READ_ONLY)
    with pytest.raises(ParamWriteBlockedError, match="فقط‌خواندنی"):
        service.write_parameter(
            ParamWriteCommand("RTL_ALT", 2000.0, has_confirmed_props_off=True)
        )
    assert audit.records[-1].outcome == ParamWriteOutcome.BLOCKED


def test_write_blocked_without_props_off_confirmation() -> None:
    service, _link, audit = _build_harness()
    with pytest.raises(ParamWriteBlockedError, match="ملخ"):
        service.write_parameter(
            ParamWriteCommand("RTL_ALT", 2000.0, has_confirmed_props_off=False)
        )
    assert audit.records[-1].outcome == ParamWriteOutcome.BLOCKED


def test_write_blocked_when_vehicle_is_armed() -> None:
    service, link, audit = _build_harness()
    link.set_snapshot(_build_snapshot(is_armed=True, t_s=10.0))
    with pytest.raises(ParamWriteBlockedError, match="ARMED"):
        service.write_parameter(
            ParamWriteCommand("RTL_ALT", 2000.0, has_confirmed_props_off=True)
        )
    assert audit.records[-1].outcome == ParamWriteOutcome.BLOCKED
    assert link.set_requests == []


def test_write_blocked_when_link_is_disconnected() -> None:
    service, link, _audit = _build_harness()
    link.set_snapshot(None)
    with pytest.raises(ParamWriteBlockedError, match="ONLINE"):
        service.write_parameter(
            ParamWriteCommand("RTL_ALT", 2000.0, has_confirmed_props_off=True)
        )


def test_write_rejects_unknown_or_out_of_range_parameter() -> None:
    service, _link, _audit = _build_harness()
    with pytest.raises(UnknownParamError):
        service.write_parameter(
            ParamWriteCommand("MOT_THST_EXPO", 0.5, has_confirmed_props_off=True)
        )
    with pytest.raises(InvalidParamValueError):
        service.write_parameter(
            ParamWriteCommand("RTL_ALT", 50.0, has_confirmed_props_off=True)
        )


def test_write_conflict_when_another_write_holds_single_flight_lock() -> None:
    service, _link, audit = _build_harness()
    assert service._write_lock.acquire(blocking=False)
    try:
        with pytest.raises(ParamWriteConflictError):
            service.write_parameter(
                ParamWriteCommand("RTL_ALT", 2000.0, has_confirmed_props_off=True)
            )
    finally:
        service._write_lock.release()
    assert audit.records[-1].outcome == ParamWriteOutcome.CONFLICT


class _FlakyAckTransport(FakeVehicleLink):
    """Transport that drops PARAM_SET acks until ``succeed_on_attempt``."""

    def __init__(self, succeed_on_attempt: int | None) -> None:
        super().__init__(clock=lambda: 10.0)
        self.seed_param("RTL_ALT", 1500.0, 9.0)
        self._succeed_on_attempt = succeed_on_attempt
        self._attempt_count = 0

    def send_param_set(self, param_id: str, value: float) -> None:
        self._attempt_count += 1
        self.set_requests.append((param_id, value))
        if self._succeed_on_attempt == self._attempt_count:
            self._params[param_id] = CachedParamSample(value, 10.1)


def test_write_retries_once_and_confirms_on_second_attempt() -> None:
    link = _FlakyAckTransport(succeed_on_attempt=SECOND_ATTEMPT)
    link.set_snapshot(_build_snapshot(is_armed=False, t_s=10.0))
    monitor = VehicleMonitor(link=link, clock=lambda: 10.0)
    audit = InMemoryParamAuditLog()
    service = ParamService(
        monitor=monitor,
        transport=link,
        audit=audit,
        config=ParamServiceConfig(
            catalog=_sample_catalog(),
            access_mode=WriteAccessMode.GUARDED_WRITE,
            clock=lambda: 10.0,
        ),
    )
    receipt = service.write_parameter(
        ParamWriteCommand("RTL_ALT", 2500.0, has_confirmed_props_off=True)
    )
    assert receipt.attempts_used == SECOND_ATTEMPT
    assert receipt.confirmed_value == pytest.approx(2500.0)


def test_write_raises_timeout_after_max_attempts_without_ack() -> None:
    link = _FlakyAckTransport(succeed_on_attempt=None)
    link.set_snapshot(_build_snapshot(is_armed=False, t_s=10.0))
    monitor = VehicleMonitor(link=link, clock=lambda: 10.0)
    audit = InMemoryParamAuditLog()
    service = ParamService(
        monitor=monitor,
        transport=link,
        audit=audit,
        config=ParamServiceConfig(
            catalog=_sample_catalog(),
            access_mode=WriteAccessMode.GUARDED_WRITE,
            clock=lambda: 10.0,
        ),
    )
    with pytest.raises(ParamWriteTimeoutError):
        service.write_parameter(
            ParamWriteCommand("RTL_ALT", 2500.0, has_confirmed_props_off=True)
        )
    assert len(link.set_requests) == MAX_PARAM_WRITE_ATTEMPTS
    assert audit.records[-1].outcome == ParamWriteOutcome.TIMEOUT


def test_reset_compass_uses_fallback_wmm_coords_indoors_and_live_gps_outdoors() -> None:
    """Verify compass reset works even in read-only mode when disarmed + online."""
    service, link, audit = _build_harness(access_mode=WriteAccessMode.READ_ONLY)
    receipt = service.reset_compass(CompassResetCommand(yaw_deg=0.0))
    assert receipt.ack_result_code == 0
    assert link.compass_reset_requests[-1] == pytest.approx(
        (0.0, FALLBACK_WMM_LATITUDE_DEG, FALLBACK_WMM_LONGITUDE_DEG)
    )
    assert audit.records[-1].outcome == ParamWriteOutcome.CONFIRMED

    link.set_snapshot(
        _build_snapshot(
            is_armed=False, t_s=10.0, lat_deg=LIVE_LAT_DEG, lon_deg=LIVE_LON_DEG
        )
    )
    receipt2 = service.reset_compass(CompassResetCommand(yaw_deg=CUSTOM_YAW_DEG))
    assert receipt2.yaw_deg == pytest.approx(CUSTOM_YAW_DEG)
    assert link.compass_reset_requests[-1] == pytest.approx(
        (CUSTOM_YAW_DEG, LIVE_LAT_DEG, LIVE_LON_DEG)
    )


def test_reset_compass_blocked_when_armed_or_offline() -> None:
    service, link, _audit = _build_harness()
    link.set_snapshot(_build_snapshot(is_armed=True, t_s=10.0))
    with pytest.raises(ParamWriteBlockedError, match="ARMED"):
        service.reset_compass(CompassResetCommand())
    assert link.compass_reset_requests == []

    link.set_snapshot(None)
    with pytest.raises(ParamWriteBlockedError, match="ONLINE"):
        service.reset_compass(CompassResetCommand())


def test_reset_compass_never_retries_on_rejection_or_timeout() -> None:
    service, link, audit = _build_harness()
    link.next_compass_ack_result = 4  # MAV_RESULT_FAILED
    with pytest.raises(VehicleCommandRejectedError):
        service.reset_compass(CompassResetCommand())
    assert len(link.compass_reset_requests) == 1
    assert audit.records[-1].outcome == ParamWriteOutcome.REJECTED

    link.next_compass_ack_result = None
    with pytest.raises(ParamWriteTimeoutError):
        service.reset_compass(CompassResetCommand())
    assert len(link.compass_reset_requests) == SECOND_ATTEMPT


def test_soft_reset_fc_succeeds_when_disarmed_and_audits_action() -> None:
    service, link, audit = _build_harness(access_mode=WriteAccessMode.READ_ONLY)
    receipt = service.soft_reset_fc()
    assert receipt.ack_result_code == 0
    assert link.soft_reset_requests == 1
    assert audit.records[-1].outcome == ParamWriteOutcome.CONFIRMED


def test_soft_reset_fc_blocked_when_armed_offline_or_locked() -> None:
    service, link, audit = _build_harness()
    link.set_snapshot(_build_snapshot(is_armed=True, t_s=10.0))
    with pytest.raises(ParamWriteBlockedError, match="ARMED"):
        service.soft_reset_fc()
    assert link.soft_reset_requests == 0

    link.set_snapshot(None)
    with pytest.raises(ParamWriteBlockedError, match="ONLINE"):
        service.soft_reset_fc()

    link.set_snapshot(_build_snapshot(is_armed=False, t_s=10.0))
    assert service._write_lock.acquire(blocking=False)
    try:
        with pytest.raises(ParamWriteConflictError):
            service.soft_reset_fc()
    finally:
        service._write_lock.release()
    assert audit.records[-1].outcome == ParamWriteOutcome.CONFLICT


def test_soft_reset_fc_never_retries_on_rejection_or_timeout() -> None:
    service, link, audit = _build_harness()
    link.next_soft_reset_ack_result = 4
    with pytest.raises(VehicleCommandRejectedError):
        service.soft_reset_fc()
    assert link.soft_reset_requests == 1
    assert audit.records[-1].outcome == ParamWriteOutcome.REJECTED

    link.next_soft_reset_ack_result = None
    with pytest.raises(ParamWriteTimeoutError):
        service.soft_reset_fc()
    assert link.soft_reset_requests == SECOND_ATTEMPT

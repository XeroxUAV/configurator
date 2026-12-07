"""Tests for TOML catalog loading, audit/backup persistence, and MAVLink param I/O."""

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from pymavlink.dialects.v20 import ardupilotmega as mavlink

from real_time_cam.domain.errors import InvalidParamValueError
from real_time_cam.domain.params import ParamAuditRecord, ParamWriteOutcome
from real_time_cam.infrastructure.audit.param_audit_log import FileParamAuditLog
from real_time_cam.infrastructure.mavlink.param_metadata import load_param_catalog
from real_time_cam.infrastructure.mavlink.pymavlink_link import (
    PymavlinkLink,
    create_pymavlink_decoder,
)

MIN_EXPECTED_CATALOG_SIZE: int = 18
BUZZER_BITMASK_CHOICE_COUNT: int = 8
MOTOR_TERMINATE_ACTION_CODE: float = 5.0
TEST_LAT_DEG: float = 35.8012
TEST_LON_DEG: float = 51.3947


class _StubMavSender:
    def __init__(self) -> None:
        self.sent_messages: list[Any] = []

    def send(self, mavmsg: Any) -> None:
        self.sent_messages.append(mavmsg)


class _StubMavConnection:
    def __init__(self, incoming: list[Any]) -> None:
        self._incoming = list(incoming)
        self.mav = _StubMavSender()
        self.closed = False

    def recv_match(self, *, blocking: bool, timeout: float) -> Any | None:
        _ = (blocking, timeout)
        if self._incoming:
            return self._incoming.pop(0)
        return None

    def packet_loss(self) -> float:
        return 0.0

    def close(self) -> None:
        self.closed = True


def _stamp_fc(message: Any) -> Any:
    message._header.srcSystem = 1
    message._header.srcComponent = 1
    return message


def test_load_param_catalog_validates_all_production_entries() -> None:
    catalog = load_param_catalog()
    ids = {spec.param_id for spec in catalog}
    assert len(catalog) >= MIN_EXPECTED_CATALOG_SIZE
    expected = {
        "FLTMODE1",
        "ANGLE_MAX",
        "RTL_ALT",
        "BATT_FS_LOW_ACT",
        "NTF_BUZZ_TYPES",
        "NTF_BUZZ_VOLUME",
    }
    assert expected <= ids

    batt_fs = next(spec for spec in catalog if spec.param_id == "BATT_FS_LOW_ACT")
    choice_codes = {choice.value for choice in batt_fs.choices}
    assert MOTOR_TERMINATE_ACTION_CODE not in choice_codes

    buzz_types = next(spec for spec in catalog if spec.param_id == "NTF_BUZZ_TYPES")
    assert len(buzz_types.choices) == BUZZER_BITMASK_CHOICE_COUNT


def test_load_param_catalog_rejects_duplicate_param_ids(tmp_path: Path) -> None:
    bad_toml = tmp_path / "dup.toml"
    bad_toml.write_text(
        """
[[params]]
param_id = "RTL_ALT"
category = "rtl_and_fence"
title_fa = "الف"
description_fa = "الف"
unit = "cm"
min_value = 200.0
max_value = 5000.0
step = 50.0
default_value = 1500.0

[[params]]
param_id = "RTL_ALT"
category = "rtl_and_fence"
title_fa = "ب"
description_fa = "ب"
unit = "cm"
min_value = 200.0
max_value = 5000.0
step = 50.0
default_value = 1500.0
""",
        encoding="utf-8",
    )
    with pytest.raises(InvalidParamValueError, match="Duplicate"):
        load_param_catalog(bad_toml)


def test_file_param_audit_log_writes_backup_and_jsonl(tmp_path: Path) -> None:
    backup_path = tmp_path / "params" / "pre_write_backup.local.json"
    audit_path = tmp_path / "logs" / "param_writes.jsonl"
    audit = FileParamAuditLog(audit_path=audit_path, backup_path=backup_path)

    audit.save_backup((("RTL_ALT", 1500.0), ("ANGLE_MAX", 3000.0)), "2026-11-14T10:00Z")
    audit.append_record(
        ParamAuditRecord(
            timestamp_iso="2026-11-14T10:00:01Z",
            param_id="RTL_ALT",
            previous_value=1500.0,
            requested_value=2000.0,
            confirmed_value=2000.0,
            attempts_used=1,
            outcome=ParamWriteOutcome.CONFIRMED,
            detail="Confirmed via PARAM_VALUE.",
        )
    )

    saved_backup = json.loads(backup_path.read_text(encoding="utf-8"))
    assert saved_backup["parameters"]["RTL_ALT"] == pytest.approx(1500.0)

    lines = audit_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    parsed = json.loads(lines[0])
    assert parsed["param_id"] == "RTL_ALT"
    assert parsed["outcome"] == "confirmed"


def test_pymavlink_link_reads_sets_and_caches_param_value() -> None:
    heartbeat = _stamp_fc(
        mavlink.MAVLink_heartbeat_message(
            mavlink.MAV_TYPE_QUADROTOR,
            mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
            mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            5,
            mavlink.MAV_STATE_STANDBY,
            3,
        )
    )
    param_msg = _stamp_fc(
        mavlink.MAVLink_param_value_message(
            b"RTL_ALT\x00",
            1800.0,
            mavlink.MAV_PARAM_TYPE_REAL32,
            500,
            12,
        )
    )
    conn = _StubMavConnection([heartbeat, param_msg])
    now_s = 100.0
    link = PymavlinkLink(
        open_connection=lambda: conn,
        decoder=create_pymavlink_decoder(),
        clock=lambda: now_s,
    )
    link.start()
    try:
        sample = link.wait_for_param_value("RTL_ALT", 99.0, 1.0)
        assert sample is not None
        assert sample.value == pytest.approx(1800.0)

        link.request_param_read("ANGLE_MAX")
        link.send_param_set("RTL_ALT", 2200.0)
    finally:
        link.stop()

    param_reads = [
        m
        for m in conn.mav.sent_messages
        if isinstance(m, mavlink.MAVLink_param_request_read_message)
    ]
    param_sets = [
        m
        for m in conn.mav.sent_messages
        if isinstance(m, mavlink.MAVLink_param_set_message)
    ]
    assert len(param_reads) == 1
    assert param_reads[0].param_index == -1
    assert len(param_sets) == 1
    assert param_sets[0].param_value == pytest.approx(2200.0)
    assert param_sets[0].param_type == mavlink.MAV_PARAM_TYPE_REAL32


def test_pymavlink_link_sends_compass_reset_command_and_receives_ack() -> None:
    heartbeat = _stamp_fc(
        mavlink.MAVLink_heartbeat_message(
            mavlink.MAV_TYPE_QUADROTOR,
            mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
            mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            5,
            mavlink.MAV_STATE_STANDBY,
            3,
        )
    )
    ack_msg = _stamp_fc(
        mavlink.MAVLink_command_ack_message(
            mavlink.MAV_CMD_FIXED_MAG_CAL_YAW,
            mavlink.MAV_RESULT_ACCEPTED,
        )
    )
    conn = _StubMavConnection([heartbeat, ack_msg])
    link = PymavlinkLink(
        open_connection=lambda: conn,
        decoder=create_pymavlink_decoder(),
        clock=lambda: 50.0,
    )
    link.start()
    try:
        ack = link.wait_for_command_ack(mavlink.MAV_CMD_FIXED_MAG_CAL_YAW, 49.0, 1.0)
        assert ack is not None
        assert ack.result_code == mavlink.MAV_RESULT_ACCEPTED
        link.send_compass_reset(0.0, TEST_LAT_DEG, TEST_LON_DEG)
    finally:
        link.stop()

    compass_cmds = [
        m
        for m in conn.mav.sent_messages
        if isinstance(m, mavlink.MAVLink_command_long_message)
        and m.command == mavlink.MAV_CMD_FIXED_MAG_CAL_YAW
    ]
    assert len(compass_cmds) == 1
    assert compass_cmds[0].param1 == pytest.approx(0.0)
    assert compass_cmds[0].param2 == pytest.approx(0.0)
    assert compass_cmds[0].param3 == pytest.approx(TEST_LAT_DEG)
    assert compass_cmds[0].param4 == pytest.approx(TEST_LON_DEG)


def test_pymavlink_link_sends_fc_soft_reset_and_receives_ack() -> None:
    heartbeat = _stamp_fc(
        mavlink.MAVLink_heartbeat_message(
            mavlink.MAV_TYPE_QUADROTOR,
            mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
            mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED,
            5,
            mavlink.MAV_STATE_STANDBY,
            3,
        )
    )
    ack_msg = _stamp_fc(
        mavlink.MAVLink_command_ack_message(
            mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN,
            mavlink.MAV_RESULT_ACCEPTED,
        )
    )
    conn = _StubMavConnection([heartbeat, ack_msg])
    link = PymavlinkLink(
        open_connection=lambda: conn,
        decoder=create_pymavlink_decoder(),
        clock=lambda: 50.0,
    )
    link.start()
    try:
        ack = link.wait_for_command_ack(
            mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, 49.0, 1.0
        )
        assert ack is not None
        assert ack.result_code == mavlink.MAV_RESULT_ACCEPTED
        link.send_fc_soft_reset()
    finally:
        link.stop()

    reboot_cmds = [
        m
        for m in conn.mav.sent_messages
        if isinstance(m, mavlink.MAVLink_command_long_message)
        and m.command == mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN
    ]
    assert len(reboot_cmds) == 1
    assert reboot_cmds[0].param1 == pytest.approx(1.0)


def test_wait_for_param_value_returns_none_on_timeout_without_connection() -> None:
    done = threading.Event()

    def _never_open() -> _StubMavConnection:
        done.wait(timeout=0.02)
        return _StubMavConnection([])

    link = PymavlinkLink(
        open_connection=_never_open,
        decoder=create_pymavlink_decoder(),
        clock=lambda: 10.0,
    )
    assert link.wait_for_param_value("RTL_ALT", 10.0, 0.02) is None
    done.set()

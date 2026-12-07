"""HTTP integration tests for the FC parameter configurator and compass reset."""

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from real_time_cam.application.param_service import ParamService, ParamServiceConfig
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.params import WriteAccessMode
from real_time_cam.domain.telemetry import VehicleSnapshot
from real_time_cam.infrastructure.audit.param_audit_log import InMemoryParamAuditLog
from real_time_cam.infrastructure.mavlink.fake_link import FakeVehicleLink
from real_time_cam.infrastructure.mavlink.param_metadata import load_param_catalog
from real_time_cam.presentation.api.app import ApiDependencies, create_app
from real_time_cam.presentation.api.server_cli import (
    build_app_from_args,
    build_server_arg_parser,
)


def _online_disarmed_snapshot(*, is_armed: bool = False) -> VehicleSnapshot:
    return VehicleSnapshot(
        is_armed=is_armed,
        flight_mode_name="STABILIZE",
        heartbeat_at_monotonic_s=10.0,
        received_at_monotonic_s=10.0,
        battery_voltage_v=16.4,
        battery_remaining_percent=90,
        roll_rad=0.0,
        pitch_rad=0.0,
        yaw_rad=0.0,
        latitude_deg=None,
        longitude_deg=None,
        relative_altitude_m=0.0,
        ground_speed_mps=0.0,
    )


def _create_test_client(
    access_mode: WriteAccessMode = WriteAccessMode.GUARDED_WRITE,
    *,
    is_armed: bool = False,
) -> TestClient:
    catalog = load_param_catalog()
    link = FakeVehicleLink(clock=lambda: 10.0)
    link.seed_param("RTL_ALT", 1500.0, 10.0)
    link.seed_param("ANGLE_MAX", 3000.0, 10.0)
    link.set_snapshot(_online_disarmed_snapshot(is_armed=is_armed))
    monitor = VehicleMonitor(link=link, clock=lambda: 10.0)
    service = ParamService(
        monitor=monitor,
        transport=link,
        audit=InMemoryParamAuditLog(),
        config=ParamServiceConfig(
            catalog=catalog,
            access_mode=access_mode,
            clock=lambda: 10.0,
        ),
    )
    app = create_app(
        ApiDependencies(
            link=link,
            monitor=monitor,
            extra_allowed_origins=frozenset(),
            param_service=service,
        )
    )
    return TestClient(app)


def test_get_and_refresh_params_return_catalog_and_values() -> None:
    with _create_test_client() as client:
        resp = client.get("/api/params")
        assert resp.status_code == status.HTTP_200_OK
        body = resp.json()
        assert body["access_mode"] == "guarded_write"
        assert body["is_armed"] is False
        rtl = next(p for p in body["parameters"] if p["param_id"] == "RTL_ALT")
        assert rtl["current_value"] == pytest.approx(1500.0)

        refresh_resp = client.post("/api/params/refresh")
        assert refresh_resp.status_code == status.HTTP_200_OK


def test_put_param_updates_value_and_maps_domain_errors_to_http_codes() -> None:
    with _create_test_client() as client:
        ok_resp = client.put(
            "/api/params/RTL_ALT",
            json={"value": 2400.0, "has_confirmed_props_off": True},
        )
        assert ok_resp.status_code == status.HTTP_200_OK
        assert ok_resp.json()["confirmed_value"] == pytest.approx(2400.0)

        blocked_resp = client.put(
            "/api/params/RTL_ALT",
            json={"value": 2600.0, "has_confirmed_props_off": False},
        )
        assert blocked_resp.status_code == status.HTTP_403_FORBIDDEN

        unknown_resp = client.put(
            "/api/params/NON_EXISTENT",
            json={"value": 1.0, "has_confirmed_props_off": True},
        )
        assert unknown_resp.status_code == status.HTTP_404_NOT_FOUND

        invalid_resp = client.put(
            "/api/params/RTL_ALT",
            json={"value": 999999.0, "has_confirmed_props_off": True},
        )
        assert invalid_resp.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_put_param_rejects_foreign_browser_origin() -> None:
    with _create_test_client() as client:
        resp = client.put(
            "/api/params/RTL_ALT",
            headers={"Origin": "http://evil.example"},
            json={"value": 2000.0, "has_confirmed_props_off": True},
        )
        assert resp.status_code == status.HTTP_403_FORBIDDEN


def test_param_routes_return_503_when_service_not_configured() -> None:
    link = FakeVehicleLink(clock=lambda: 10.0)
    monitor = VehicleMonitor(link=link, clock=lambda: 10.0)
    app = create_app(
        ApiDependencies(link=link, monitor=monitor, extra_allowed_origins=frozenset())
    )
    with TestClient(app) as client:
        assert (
            client.get("/api/params").status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        )


def test_cli_demo_enables_guarded_writes_and_compass_reset() -> None:
    parser = build_server_arg_parser()
    demo_args = parser.parse_args(["--demo"])
    app = build_app_from_args(demo_args)
    with TestClient(app) as client:
        resp = client.get("/api/params")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.json()["access_mode"] == "guarded_write"

        compass_ok = client.post("/api/fc/compass-reset", json={"yaw_deg": 0.0})
        assert compass_ok.status_code == status.HTTP_200_OK
        assert compass_ok.json()["ack_result_code"] == 0
        assert compass_ok.json()["yaw_deg"] == pytest.approx(0.0)

        soft_reset_ok = client.post("/api/fc/soft-reset")
        assert soft_reset_ok.status_code == status.HTTP_200_OK
        assert soft_reset_ok.json()["ack_result_code"] == 0


def test_compass_reset_and_soft_reset_blocked_when_vehicle_armed() -> None:
    with _create_test_client(is_armed=True) as client:
        resp = client.post("/api/fc/compass-reset", json={"yaw_deg": 0.0})
        assert resp.status_code == status.HTTP_403_FORBIDDEN

        reset_resp = client.post("/api/fc/soft-reset")
        assert reset_resp.status_code == status.HTTP_403_FORBIDDEN


def test_static_root_disables_browser_cache_so_ui_updates_appear_immediately() -> None:
    with _create_test_client() as client:
        resp = client.get("/")
        assert resp.status_code == status.HTTP_200_OK
        assert "no-store" in resp.headers.get("cache-control", "")
        assert "Silence Buzzer" in resp.text
        assert "Reset Compass (0° N)" in resp.text
        assert "Reboot FC" not in resp.text

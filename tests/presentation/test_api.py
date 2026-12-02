"""Tests for the FastAPI app: health, telemetry WebSocket, origin policy, CLI."""

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.telemetry import LinkState, VehicleSnapshot
from real_time_cam.infrastructure.mavlink.fake_link import (
    DemoVehicleLink,
    FakeVehicleLink,
)
from real_time_cam.infrastructure.mavlink.pymavlink_link import PymavlinkLink
from real_time_cam.presentation.api import server_cli
from real_time_cam.presentation.api.app import (
    ApiDependencies,
    create_app,
    is_origin_allowed,
)
from real_time_cam.presentation.api.dto import TELEMETRY_SCHEMA_VERSION

NOW_S: float = 50.0
BATTERY_V: float = 15.2
TRUSTED_ORIGIN: str = "http://localhost:5173"
EVIL_ORIGIN: str = "http://evil.example"
CUSTOM_PORT: int = 9000
WS_POLICY_VIOLATION_CODE: int = 1008


def _make_client(link: FakeVehicleLink) -> TestClient:
    dependencies = ApiDependencies(
        link=link,
        monitor=VehicleMonitor(link=link, clock=lambda: NOW_S),
        extra_allowed_origins=frozenset({TRUSTED_ORIGIN}),
    )
    return TestClient(create_app(dependencies))


def _make_online_link() -> FakeVehicleLink:
    link = FakeVehicleLink()
    link.set_snapshot(
        VehicleSnapshot(
            is_armed=True,
            flight_mode_name="LOITER",
            heartbeat_at_monotonic_s=NOW_S,
            received_at_monotonic_s=NOW_S,
            battery_voltage_v=BATTERY_V,
        )
    )
    return link


def test_lifespan_starts_and_stops_link_and_health_reports_state() -> None:
    """Verify the link runs only while the app is alive and health is typed."""
    link = _make_online_link()

    with _make_client(link) as client:
        was_running = link.is_running
        response = client.get("/api/health")

    assert was_running
    assert not link.is_running
    assert response.json() == {"status": "ok", "link_state": "online"}


def test_websocket_streams_versioned_telemetry_frames() -> None:
    """Verify a same-origin client receives the documented JSON contract."""
    with (
        _make_client(_make_online_link()) as client,
        client.websocket_connect(
            "/ws/telemetry", headers={"origin": "http://testserver"}
        ) as websocket,
    ):
        frame = websocket.receive_json()

    assert frame["schema_version"] == TELEMETRY_SCHEMA_VERSION
    assert frame["link_state"] == LinkState.ONLINE
    assert frame["data_age_s"] == 0.0
    assert frame["vehicle"]["is_armed"] is True
    assert frame["vehicle"]["flight_mode_name"] == "LOITER"
    assert frame["vehicle"]["battery_voltage_v"] == BATTERY_V
    assert frame["vehicle"]["roll_rad"] is None


def test_websocket_sends_null_vehicle_before_first_heartbeat() -> None:
    """Verify a disconnected link still produces well-formed frames."""
    with (
        _make_client(FakeVehicleLink()) as client,
        client.websocket_connect("/ws/telemetry") as websocket,
    ):
        frame = websocket.receive_json()

    assert frame["link_state"] == LinkState.DISCONNECTED
    assert frame["vehicle"] is None


def test_websocket_rejects_foreign_browser_origin() -> None:
    """Verify a page from another site cannot read telemetry."""
    with (
        _make_client(_make_online_link()) as client,
        pytest.raises(WebSocketDisconnect) as rejection,
        client.websocket_connect("/ws/telemetry", headers={"origin": EVIL_ORIGIN}),
    ):
        pass

    assert rejection.value.code == WS_POLICY_VIOLATION_CODE


@pytest.mark.parametrize(
    ("origin", "host", "is_expected_allowed"),
    [
        (None, "localhost:8080", True),
        ("http://localhost:8080", "localhost:8080", True),
        (TRUSTED_ORIGIN, "localhost:8080", True),
        (EVIL_ORIGIN, "localhost:8080", False),
        ("http://localhost:8080", None, False),
    ],
)
def test_origin_policy(
    origin: str | None, host: str | None, is_expected_allowed: bool
) -> None:
    """Verify same-origin, trusted and non-browser clients pass; others fail."""
    allowed = frozenset({TRUSTED_ORIGIN})

    assert is_origin_allowed(origin, host, allowed) is is_expected_allowed


def test_static_web_page_is_served_at_root() -> None:
    """Verify the English operator page is served by the backend."""
    with _make_client(FakeVehicleLink()) as client:
        response = client.get("/")

    assert response.status_code == 200  # noqa: PLR2004
    assert 'dir="ltr"' in response.text


def test_cli_selects_demo_or_mavlink_link() -> None:
    """Verify --demo picks the synthetic link and the default picks pymavlink."""
    assert isinstance(server_cli.create_demo_link(), DemoVehicleLink)
    assert isinstance(
        server_cli.create_mavlink_link("udpin:127.0.0.1:14550"), PymavlinkLink
    )


def test_cli_main_serves_demo_app_on_requested_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify main() wires the app and passes host and port to uvicorn."""
    served: list[tuple[str, int]] = []

    def fake_run(app: object, host: str, port: int) -> None:
        with TestClient(app) as client:  # ty: ignore[invalid-argument-type]
            assert client.get("/api/health").json()["link_state"] == "online"
        served.append((host, port))

    monkeypatch.setattr(server_cli.uvicorn, "run", fake_run)

    server_cli.main(["--demo", "--port", str(CUSTOM_PORT)])

    assert served == [(server_cli.DEFAULT_BIND_HOST, CUSTOM_PORT)]

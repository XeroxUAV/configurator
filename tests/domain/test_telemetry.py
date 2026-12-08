"""Tests for the pure telemetry domain model and link-state rule."""

from dataclasses import FrozenInstanceError

import pytest

from real_time_cam.domain.telemetry import (
    HEARTBEAT_LOST_AFTER_S,
    HEARTBEAT_STALE_AFTER_S,
    LinkState,
    VehicleSnapshot,
    compute_horizontal_distance_m,
    compute_link_state,
)

FRESH_AGE_S: float = 0.2
ONE_DEG_LAT_APPROX_M: float = 111_195.0
DIST_TOLERANCE_M: float = 500.0


@pytest.mark.parametrize(
    ("heartbeat_age_s", "expected_state"),
    [
        (None, LinkState.DISCONNECTED),
        (FRESH_AGE_S, LinkState.ONLINE),
        (HEARTBEAT_STALE_AFTER_S, LinkState.STALE),
        (HEARTBEAT_LOST_AFTER_S, LinkState.DISCONNECTED),
    ],
)
def test_compute_link_state_follows_heartbeat_age(
    heartbeat_age_s: float | None, expected_state: LinkState
) -> None:
    """Verify each heartbeat-age band maps to its link state."""
    assert compute_link_state(heartbeat_age_s) is expected_state


def test_vehicle_snapshot_is_immutable_with_unknown_optional_fields() -> None:
    """Verify snapshots are frozen and optional telemetry defaults to None."""
    snapshot = VehicleSnapshot(
        is_armed=False,
        flight_mode_name="STABILIZE",
        heartbeat_at_monotonic_s=1.0,
        received_at_monotonic_s=1.0,
    )

    assert snapshot.battery_voltage_v is None
    assert snapshot.latitude_deg is None
    assert snapshot.vibe_x_mps2 is None
    with pytest.raises(FrozenInstanceError):
        snapshot.is_armed = True  # ty: ignore[invalid-assignment]


def test_compute_horizontal_distance_m_returns_zero_and_meridian_arc() -> None:
    """Verify Haversine distance is 0 at origin and ~111.2 km per latitude degree."""
    assert compute_horizontal_distance_m(35.8, 51.4, 35.8, 51.4) == pytest.approx(0.0)
    dist = compute_horizontal_distance_m(35.0, 51.0, 36.0, 51.0)
    assert dist == pytest.approx(ONE_DEG_LAT_APPROX_M, abs=DIST_TOLERANCE_M)

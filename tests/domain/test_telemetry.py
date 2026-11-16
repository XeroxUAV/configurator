"""Tests for the pure telemetry domain model and link-state rule."""

from dataclasses import FrozenInstanceError

import pytest

from real_time_cam.domain.telemetry import (
    HEARTBEAT_LOST_AFTER_S,
    HEARTBEAT_STALE_AFTER_S,
    LinkState,
    VehicleSnapshot,
    compute_link_state,
)

FRESH_AGE_S: float = 0.2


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
    with pytest.raises(FrozenInstanceError):
        snapshot.is_armed = True  # ty: ignore[invalid-assignment]

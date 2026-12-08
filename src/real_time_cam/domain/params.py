"""Pure domain entities and validation rules for guarded FC parameter tuning."""

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from real_time_cam.domain.errors import InvalidParamValueError

PARAM_ACK_TIMEOUT_S: Final[float] = 1.0
COMMAND_ACK_TIMEOUT_S: Final[float] = 1.5
PARAM_REFRESH_WAIT_S: Final[float] = 0.8
MAX_PARAM_WRITE_ATTEMPTS: Final[int] = 3
PARAM_FLOAT_TOLERANCE: Final[float] = 1e-3
PARAM_ID_MAX_LENGTH: Final[int] = 16
MAV_CMD_FIXED_MAG_CAL_YAW_ID: Final[int] = 42006
MAV_CMD_PREFLIGHT_REBOOT_ID: Final[int] = 246
MAV_RESULT_ACCEPTED_CODE: Final[int] = 0
COMPASS_RESET_AUDIT_ACTION_ID: Final[str] = "CMD:RESET_COMPASS"
SOFT_RESET_AUDIT_ACTION_ID: Final[str] = "CMD:SOFT_RESET_FC"
DEFAULT_COMPASS_YAW_DEG: Final[float] = 0.0
FULL_CIRCLE_DEG: Final[float] = 360.0
FALLBACK_WMM_LATITUDE_DEG: Final[float] = 35.8012
FALLBACK_WMM_LONGITUDE_DEG: Final[float] = 51.3947


class ParamCategory(StrEnum):
    """Logical groupings of allow-listed ArduCopter parameters."""

    FLIGHT_MODES = "flight_modes"
    NAVIGATION = "navigation"
    RTL_AND_FENCE = "rtl_and_fence"
    FAILSAFES = "failsafes"
    NOTIFICATIONS = "notifications"


class WriteAccessMode(StrEnum):
    """Server-level write permission policy."""

    READ_ONLY = "read_only"
    GUARDED_WRITE = "guarded_write"


class ParamWriteOutcome(StrEnum):
    """Terminal outcomes recorded in the parameter and command audit log."""

    CONFIRMED = "confirmed"
    BLOCKED = "blocked"
    TIMEOUT = "timeout"
    CONFLICT = "conflict"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class ParamChoice:
    """One allowed discrete enum option for an integer-coded FC parameter."""

    value: float
    label_fa: str


@dataclass(frozen=True, slots=True)
class ParamSpec:
    """Allow-list metadata and safe operating bounds for one FC parameter."""

    param_id: str
    category: ParamCategory
    title_fa: str
    description_fa: str
    unit: str
    min_value: float
    max_value: float
    step: float
    default_value: float
    choices: tuple[ParamChoice, ...] = ()

    def __post_init__(self) -> None:
        """Enforce MAVLink 16-char ID limit and ordered numeric bounds."""
        cleaned = self.param_id.strip()
        if not cleaned or len(cleaned) > PARAM_ID_MAX_LENGTH:
            msg = f"Invalid MAVLink param_id '{self.param_id}'."
            raise InvalidParamValueError(msg)
        if self.min_value > self.max_value or self.step <= 0.0:
            msg = f"Invalid bounds for '{self.param_id}'."
            raise InvalidParamValueError(msg)


@dataclass(frozen=True, slots=True)
class ParamState:
    """Allow-list metadata paired with the latest value reported by the FC."""

    spec: ParamSpec
    current_value: float | None
    updated_at_monotonic_s: float | None


@dataclass(frozen=True, slots=True)
class ParamWriteCommand:
    """Operator request to change one allow-listed parameter."""

    param_id: str
    requested_value: float
    has_confirmed_props_off: bool


@dataclass(frozen=True, slots=True)
class ParamWriteReceipt:
    """Confirmed result of a guarded parameter write."""

    param_id: str
    previous_value: float | None
    confirmed_value: float
    attempts_used: int


@dataclass(frozen=True, slots=True)
class CompassResetCommand:
    """Single-shot request to align/reset compass offsets to ``yaw_deg``."""

    yaw_deg: float = DEFAULT_COMPASS_YAW_DEG


@dataclass(frozen=True, slots=True)
class CompassResetReceipt:
    """Confirmed ``COMMAND_ACK`` result for a compass heading reset command."""

    ack_result_code: int
    yaw_deg: float
    message: str


@dataclass(frozen=True, slots=True)
class FcSoftResetReceipt:
    """Confirmed ``COMMAND_ACK`` result for a disarmed FC soft-reset command."""

    ack_result_code: int
    message: str


@dataclass(frozen=True, slots=True)
class ParamAuditRecord:
    """Immutable audit log entry written for every parameter write attempt."""

    timestamp_iso: str
    param_id: str
    previous_value: float | None
    requested_value: float
    confirmed_value: float | None
    attempts_used: int
    outcome: ParamWriteOutcome
    detail: str


def normalize_compass_yaw_deg(yaw_deg: float) -> float:
    """Validate and wrap a compass reference yaw into ``[0, 360)`` degrees."""
    if not math.isfinite(yaw_deg):
        msg = "Compass reference yaw must be a finite angle in degrees."
        raise InvalidParamValueError(msg)
    return float(yaw_deg % FULL_CIRCLE_DEG)


def values_match(first: float, second: float) -> bool:
    """Compare two IEEE-754 float32 MAVLink parameter values within tolerance."""
    return math.isclose(first, second, abs_tol=PARAM_FLOAT_TOLERANCE)


def validate_requested_value(spec: ParamSpec, candidate: float) -> float:
    """Validate finiteness, min/max bounds, and discrete choice membership."""
    if not math.isfinite(candidate):
        msg = f"Value for {spec.param_id} must be a finite number."
        raise InvalidParamValueError(msg)
    if candidate < spec.min_value - PARAM_FLOAT_TOLERANCE or (
        candidate > spec.max_value + PARAM_FLOAT_TOLERANCE
    ):
        msg = (
            f"{spec.param_id}={candidate} is outside safe range "
            f"[{spec.min_value}, {spec.max_value}] {spec.unit}."
        )
        raise InvalidParamValueError(msg)
    if spec.choices and not any(
        values_match(choice.value, candidate) for choice in spec.choices
    ):
        msg = f"{spec.param_id}={candidate} is not an allowed discrete option."
        raise InvalidParamValueError(msg)
    return float(candidate)

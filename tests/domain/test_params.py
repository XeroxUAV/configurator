"""Unit tests for flight-controller parameter domain entities and validation."""

import math

import pytest

from real_time_cam.domain.errors import InvalidParamValueError
from real_time_cam.domain.params import (
    ParamCategory,
    ParamChoice,
    ParamSpec,
    normalize_compass_yaw_deg,
    validate_requested_value,
    values_match,
)

WRAPPED_NEGATIVE_YAW_DEG: float = 270.0


def _sample_numeric_spec() -> ParamSpec:
    return ParamSpec(
        param_id="RTL_ALT",
        category=ParamCategory.RTL_AND_FENCE,
        title_fa="ارتفاع بازگشت به خانه",
        description_fa="ارتفاع ایمن برگشت.",
        unit="cm",
        min_value=200.0,
        max_value=10000.0,
        step=50.0,
        default_value=1500.0,
    )


def _sample_enum_spec() -> ParamSpec:
    return ParamSpec(
        param_id="BATT_FS_LOW_ACT",
        category=ParamCategory.FAILSAFES,
        title_fa="واکنش باتری کم",
        description_fa="اقدام ایمنی.",
        unit="code",
        min_value=0.0,
        max_value=3.0,
        step=1.0,
        default_value=2.0,
        choices=(
            ParamChoice(value=0.0, label_fa="هشدار"),
            ParamChoice(value=1.0, label_fa="فرود"),
            ParamChoice(value=2.0, label_fa="بازگشت به خانه"),
        ),
    )


def test_param_spec_rejects_inverted_bounds() -> None:
    with pytest.raises(InvalidParamValueError, match="Invalid bounds"):
        ParamSpec(
            param_id="BAD",
            category=ParamCategory.NAVIGATION,
            title_fa="بد",
            description_fa="بد",
            unit="cm",
            min_value=500.0,
            max_value=100.0,
            step=10.0,
            default_value=200.0,
        )


def test_param_spec_rejects_non_positive_step() -> None:
    with pytest.raises(InvalidParamValueError, match="Invalid bounds"):
        ParamSpec(
            param_id="BAD_STEP",
            category=ParamCategory.NAVIGATION,
            title_fa="بد",
            description_fa="بد",
            unit="cm",
            min_value=100.0,
            max_value=500.0,
            step=0.0,
            default_value=200.0,
        )


def test_validate_requested_value_accepts_in_range_number() -> None:
    spec = _sample_numeric_spec()
    assert validate_requested_value(spec, 2500.0) == pytest.approx(2500.0)


@pytest.mark.parametrize("bad_value", [100.0, 15000.0, math.nan, math.inf])
def test_validate_requested_value_rejects_out_of_bounds_or_non_finite(
    bad_value: float,
) -> None:
    spec = _sample_numeric_spec()
    with pytest.raises(InvalidParamValueError):
        validate_requested_value(spec, bad_value)


def test_validate_requested_value_enforces_discrete_enum_choices() -> None:
    spec = _sample_enum_spec()
    assert validate_requested_value(spec, 2.0) == pytest.approx(2.0)
    with pytest.raises(InvalidParamValueError):
        validate_requested_value(spec, 1.5)
    with pytest.raises(InvalidParamValueError):
        validate_requested_value(spec, 5.0)


def test_values_match_handles_float32_rounding() -> None:
    assert values_match(14.0, 14.00001)
    assert not values_match(14.0, 14.2)


def test_normalize_compass_yaw_wraps_and_rejects_nan() -> None:
    assert normalize_compass_yaw_deg(0.0) == pytest.approx(0.0)
    assert normalize_compass_yaw_deg(-90.0) == pytest.approx(WRAPPED_NEGATIVE_YAW_DEG)
    assert normalize_compass_yaw_deg(360.0) == pytest.approx(0.0)
    with pytest.raises(InvalidParamValueError):
        normalize_compass_yaw_deg(math.nan)

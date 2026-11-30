"""TOML loader for the allow-listed ArduCopter parameter catalog."""

import tomllib
from pathlib import Path
from typing import Any, Final

from real_time_cam.domain.errors import InvalidParamValueError
from real_time_cam.domain.params import ParamCategory, ParamChoice, ParamSpec

DEFAULT_TUNABLE_PARAMS_PATH: Final[Path] = (
    Path(__file__).resolve().parents[4] / "configs" / "tunable_params.toml"
)


def _parse_choice(entry: dict[str, Any]) -> ParamChoice:
    return ParamChoice(
        value=float(entry["value"]),
        label_fa=str(entry["label_fa"]),
    )


def _parse_spec(entry: dict[str, Any]) -> ParamSpec:
    raw_choices = entry.get("choices", [])
    choices = tuple(_parse_choice(item) for item in raw_choices)
    return ParamSpec(
        param_id=str(entry["param_id"]).strip().upper(),
        category=ParamCategory(str(entry["category"])),
        title_fa=str(entry["title_fa"]),
        description_fa=str(entry["description_fa"]),
        unit=str(entry["unit"]),
        min_value=float(entry["min_value"]),
        max_value=float(entry["max_value"]),
        step=float(entry["step"]),
        default_value=float(entry["default_value"]),
        choices=choices,
    )


def load_param_catalog(
    toml_path: Path = DEFAULT_TUNABLE_PARAMS_PATH,
) -> tuple[ParamSpec, ...]:
    """Load and validate the allow-listed parameter catalog from TOML.

    Args:
        toml_path: Path to ``tunable_params.toml``.

    Returns:
        Ordered tuple of unique ``ParamSpec`` items.

    Raises:
        InvalidParamValueError: If the catalog is empty or has duplicate IDs.
    """
    raw_doc = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    raw_entries = raw_doc.get("params", [])
    specs = tuple(_parse_spec(item) for item in raw_entries)
    if not specs:
        msg = f"Parameter catalog '{toml_path}' declared zero [[params]]."
        raise InvalidParamValueError(msg)
    seen_ids: set[str] = set()
    for spec in specs:
        if spec.param_id in seen_ids:
            msg = f"Duplicate param_id '{spec.param_id}' in '{toml_path}'."
            raise InvalidParamValueError(msg)
        seen_ids.add(spec.param_id)
    return specs

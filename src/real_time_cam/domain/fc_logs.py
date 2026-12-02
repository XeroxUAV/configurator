"""Pure domain types for real-time flight-controller status and event logs."""

from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Final

DEFAULT_LOG_RING_CAPACITY: Final[int] = 500
STATUSTEXT_CHUNK_SIZE: Final[int] = 50
MAX_PENDING_CHUNK_ASSEMBLIES: Final[int] = 8
MAX_CHUNKS_PER_MESSAGE: Final[int] = 6


class FcLogSeverity(IntEnum):
    """RFC-5424 / MAV_SEVERITY levels (lower integer = higher urgency)."""

    EMERGENCY = 0
    ALERT = 1
    CRITICAL = 2
    ERROR = 3
    WARNING = 4
    NOTICE = 5
    INFO = 6
    DEBUG = 7

    @property
    def label(self) -> str:
        """Return uppercase severity tag for UI and text exports."""
        return self.name


class FcLogSource(StrEnum):
    """Origin of a flight-controller log entry."""

    AUTOPILOT = "autopilot"
    TELEMETRY_EVENT = "event"


def severity_from_mavlink(raw_code: int) -> FcLogSeverity:
    """Convert raw ``MAV_SEVERITY`` integer into ``FcLogSeverity`` safely."""
    try:
        return FcLogSeverity(raw_code)
    except ValueError:
        return FcLogSeverity.INFO


@dataclass(frozen=True, slots=True)
class RawFcLogEvent:
    """Unsequenced log event emitted by a MAVLink link adapter."""

    severity: FcLogSeverity
    source: FcLogSource
    text: str


@dataclass(frozen=True, slots=True)
class FcLogEntry:
    """Sequenced, timestamped log entry stored in the hub ring buffer."""

    seq: int
    timestamp_iso: str
    severity: FcLogSeverity
    source: FcLogSource
    text: str

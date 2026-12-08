"""MAVLink v2 STATUSTEXT chunk reassembly and vehicle transition log helper."""

from collections import OrderedDict
from dataclasses import dataclass, field

from real_time_cam.domain.fc_logs import (
    MAX_CHUNKS_PER_MESSAGE,
    MAX_PENDING_CHUNK_ASSEMBLIES,
    STATUSTEXT_CHUNK_SIZE,
    FcLogSeverity,
    FcLogSource,
    RawFcLogEvent,
    severity_from_mavlink,
)
from real_time_cam.domain.telemetry import VehicleSnapshot


@dataclass(frozen=True, slots=True)
class _DecodedChunk:
    """One decoded 50-byte STATUSTEXT slice."""

    text: str
    is_final_slice: bool


@dataclass(slots=True)
class _PendingMultiChunk:
    """In-flight MAVLink v2 multi-part STATUSTEXT buffer."""

    severity: FcLogSeverity
    chunks: dict[int, str] = field(default_factory=dict)


def _decode_raw_text(raw_text: str | bytes) -> _DecodedChunk:
    """Decode raw 50-byte STATUSTEXT payload and detect terminal chunk."""
    if isinstance(raw_text, bytes):
        has_null = b"\x00" in raw_text
        decoded = raw_text.split(b"\x00", maxsplit=1)[0].decode(
            "utf-8", errors="replace"
        )
    else:
        has_null = "\x00" in raw_text
        decoded = raw_text.split("\x00", maxsplit=1)[0]
    is_final = has_null or len(decoded) < STATUSTEXT_CHUNK_SIZE
    return _DecodedChunk(text=decoded, is_final_slice=is_final)


class StatustextChunkAssembler:
    """Reassemble single-frame and MAVLink v2 chunked ``STATUSTEXT`` frames."""

    def __init__(self) -> None:
        """Create an empty bounded reassembly buffer."""
        self._pending: OrderedDict[int, _PendingMultiChunk] = OrderedDict()

    def feed(
        self,
        severity_code: int,
        raw_text: str | bytes,
        chunk_id: int = 0,
        chunk_seq: int = 0,
    ) -> RawFcLogEvent | None:
        """Process one ``STATUSTEXT`` frame and return complete log event if ready."""
        severity = severity_from_mavlink(severity_code)
        decoded = _decode_raw_text(raw_text)
        if chunk_id == 0:
            cleaned = decoded.text.strip()
            return (
                RawFcLogEvent(severity, FcLogSource.AUTOPILOT, cleaned)
                if cleaned
                else None
            )
        return self._append_chunk(severity, decoded, chunk_id, chunk_seq)

    def _append_chunk(
        self,
        severity: FcLogSeverity,
        decoded: _DecodedChunk,
        chunk_id: int,
        chunk_seq: int,
    ) -> RawFcLogEvent | None:
        state = self._get_or_create_pending(chunk_id, severity)
        state.chunks[chunk_seq] = decoded.text
        if not decoded.is_final_slice and len(state.chunks) < MAX_CHUNKS_PER_MESSAGE:
            return None
        self._pending.pop(chunk_id, None)
        full_text = "".join(state.chunks[seq] for seq in sorted(state.chunks)).strip()
        if not full_text:
            return None
        return RawFcLogEvent(state.severity, FcLogSource.AUTOPILOT, full_text)

    def _get_or_create_pending(
        self, chunk_id: int, severity: FcLogSeverity
    ) -> _PendingMultiChunk:
        existing = self._pending.get(chunk_id)
        if existing is not None:
            self._pending.move_to_end(chunk_id)
            return existing
        while len(self._pending) >= MAX_PENDING_CHUNK_ASSEMBLIES:
            self._pending.popitem(last=False)
        created = _PendingMultiChunk(severity=severity)
        self._pending[chunk_id] = created
        return created


class AutopilotTransitionTracker:
    """Emit concise log events when arming state or flight mode changes."""

    def __init__(self) -> None:
        """Initialize empty previous-state memory."""
        self._prev_armed: bool | None = None
        self._prev_mode: str | None = None

    def observe(self, snapshot: VehicleSnapshot) -> tuple[RawFcLogEvent, ...]:
        """Compare ``snapshot`` with prior state and return transition events."""
        if self._prev_armed is None or self._prev_mode is None:
            self._prev_armed = snapshot.is_armed
            self._prev_mode = snapshot.flight_mode_name
            arm_label = "ARMED" if snapshot.is_armed else "DISARMED"
            text = (
                f"HEARTBEAT link established — mode: {snapshot.flight_mode_name}, "
                f"motors: {arm_label}"
            )
            return (
                RawFcLogEvent(FcLogSeverity.INFO, FcLogSource.TELEMETRY_EVENT, text),
            )
        events: list[RawFcLogEvent] = []
        if snapshot.is_armed != self._prev_armed:
            self._prev_armed = snapshot.is_armed
            events.append(self._build_arm_event(snapshot))
        if snapshot.flight_mode_name != self._prev_mode:
            old_mode = self._prev_mode
            self._prev_mode = snapshot.flight_mode_name
            events.append(
                RawFcLogEvent(
                    FcLogSeverity.INFO,
                    FcLogSource.TELEMETRY_EVENT,
                    f"Flight mode changed: {old_mode} -> {snapshot.flight_mode_name}",
                )
            )
        return tuple(events)

    def _build_arm_event(self, snapshot: VehicleSnapshot) -> RawFcLogEvent:
        if snapshot.is_armed:
            return RawFcLogEvent(
                FcLogSeverity.WARNING,
                FcLogSource.TELEMETRY_EVENT,
                f"Motors ARMED (mode: {snapshot.flight_mode_name})",
            )
        return RawFcLogEvent(
            FcLogSeverity.NOTICE,
            FcLogSource.TELEMETRY_EVENT,
            "Motors DISARMED",
        )

"""MAVLink telemetry and guarded parameter transport backed by pymavlink."""

import contextlib
import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from typing import Final, Protocol

from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink

from real_time_cam.domain.fc_logs import (
    FcLogSeverity,
    FcLogSource,
    RawFcLogEvent,
)
from real_time_cam.domain.ports import (
    CachedParamSample,
    CommandAckSample,
    FcLogSink,
)
from real_time_cam.domain.telemetry import VehicleSnapshot
from real_time_cam.infrastructure.mavlink.statustext_assembler import (
    AutopilotTransitionTracker,
    StatustextChunkAssembler,
)
from real_time_cam.infrastructure.mavlink.telemetry_decoder import (
    MAV_AUTOPILOT_INVALID,
    MAV_TYPE_GCS,
    RawMessage,
    SourceAddress,
    TelemetryDecoder,
    is_autopilot_heartbeat,
)

DEFAULT_MAVLINK_URL: Final[str] = "udpin:0.0.0.0:14550"
MAVLINK_DIALECT: Final[str] = "ardupilotmega"

GCS_SOURCE_SYSTEM_ID: Final[int] = 255
GCS_SOURCE_COMPONENT_ID: Final[int] = 190
MAVLINK_V2_WIRE_VERSION: Final[int] = 3
PARAM_VALUE_MESSAGE_TYPE: Final[str] = "PARAM_VALUE"
COMMAND_ACK_MESSAGE_TYPE: Final[str] = "COMMAND_ACK"
STATUSTEXT_MESSAGE_TYPE: Final[str] = "STATUSTEXT"
PARAM_READ_BY_NAME_INDEX: Final[int] = -1
ALL_ENABLED_COMPASSES_MASK: Final[float] = 0.0
REBOOT_AUTOPILOT_PARAM1: Final[float] = 1.0

FAST_ATTITUDE_INTERVAL_US: Final[int] = 100_000
NAV_RATE_INTERVAL_US: Final[int] = 200_000
HEALTH_RATE_INTERVAL_US: Final[int] = 500_000
TARGET_STREAM_INTERVALS_US: Final[tuple[tuple[int, int], ...]] = (
    (mavlink.MAVLINK_MSG_ID_ATTITUDE, FAST_ATTITUDE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT, NAV_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_VFR_HUD, NAV_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_SYS_STATUS, HEALTH_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_BATTERY_STATUS, HEALTH_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_GPS_RAW_INT, HEALTH_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_VIBRATION, HEALTH_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_RC_CHANNELS, HEALTH_RATE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_NAV_CONTROLLER_OUTPUT, HEALTH_RATE_INTERVAL_US),
)
FALLBACK_STREAM_RATE_HZ: Final[int] = 4
STREAM_START_FLAG: Final[int] = 1

STREAM_SILENCE_THRESHOLD_S: Final[float] = 3.0
STREAM_REQUEST_COOLDOWN_S: Final[float] = 3.0

RECV_TIMEOUT_S: Final[float] = 0.5
THREAD_JOIN_TIMEOUT_S: Final[float] = 2.0
READER_THREAD_NAME: Final[str] = "mavlink-reader"

_logger = logging.getLogger(__name__)


class MavlinkSender(Protocol):
    """Minimal ``connection.mav`` slice used for outbound MAVLink frames."""

    def send(self, mavmsg: RawMessage) -> None:
        """Pack and transmit one MAVLink message on the underlying link."""
        ...


class MavlinkConnection(Protocol):
    """The slice of ``mavutil.mavfile`` this adapter depends on."""

    @property
    def mav(self) -> MavlinkSender:
        """Return the MAVLink encoder bound to this transport."""
        ...

    def recv_match(self, *, blocking: bool, timeout: float) -> RawMessage | None:
        """Wait up to ``timeout`` seconds for the next message."""
        ...

    def packet_loss(self) -> float:
        """Return lost packets in percent, derived from sequence numbers."""
        ...

    def close(self) -> None:
        """Release the underlying socket or serial port."""
        ...


ConnectionFactory = Callable[[], MavlinkConnection]


def _disable_windows_udp_connreset(connection: object) -> None:
    """Prevent Winsock WSAECONNRESET (10054) from killing UDP sockets on Windows."""
    raw_sock = getattr(connection, "port", None)
    ioctl_code = getattr(socket, "SIO_UDP_CONNRESET", None)
    ioctl_fn = getattr(raw_sock, "ioctl", None)
    if ioctl_code is not None and callable(ioctl_fn):
        with contextlib.suppress(OSError, ValueError):
            ioctl_fn(ioctl_code, False)


def open_mavlink_connection(url: str) -> MavlinkConnection:
    """Open a pymavlink v2 connection identified as a ground station (255/190)."""
    os.environ.setdefault("MAVLINK20", "1")
    conn = mavutil.mavlink_connection(
        url,
        dialect=MAVLINK_DIALECT,
        source_system=GCS_SOURCE_SYSTEM_ID,
        source_component=GCS_SOURCE_COMPONENT_ID,
    )
    _disable_windows_udp_connreset(conn)
    return conn


def create_pymavlink_decoder() -> TelemetryDecoder:
    """Create a decoder that names flight modes the way ArduPilot does."""
    return TelemetryDecoder(resolve_mode_name=mavutil.mode_string_v10)


def request_telemetry_streams(sender: MavlinkSender, target: SourceAddress) -> None:
    """Wake ArduPilot telemetry streams, ensuring 10 Hz ATTITUDE takes precedence."""
    system_id, component_id = target
    sender.send(
        mavlink.MAVLink_heartbeat_message(
            MAV_TYPE_GCS,
            MAV_AUTOPILOT_INVALID,
            0,
            0,
            mavlink.MAV_STATE_ACTIVE,
            MAVLINK_V2_WIRE_VERSION,
        )
    )
    sender.send(
        mavlink.MAVLink_request_data_stream_message(
            system_id,
            component_id,
            mavlink.MAV_DATA_STREAM_ALL,
            FALLBACK_STREAM_RATE_HZ,
            STREAM_START_FLAG,
        )
    )
    for message_id, interval_us in TARGET_STREAM_INTERVALS_US:
        sender.send(
            mavlink.MAVLink_command_long_message(
                system_id,
                component_id,
                mavlink.MAV_CMD_SET_MESSAGE_INTERVAL,
                0,
                float(message_id),
                float(interval_us),
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
            )
        )


def _normalize_param_id(raw_param_id: str | bytes) -> str:
    if isinstance(raw_param_id, bytes):
        raw_param_id = raw_param_id.decode("ascii", errors="ignore")
    return raw_param_id.rstrip("\x00").strip().upper()


class PymavlinkLink:
    """Vehicle link decoding telemetry and ``PARAM_VALUE`` on a dedicated thread."""

    def __init__(
        self,
        open_connection: ConnectionFactory,
        decoder: TelemetryDecoder,
        clock: Callable[[], float],
    ) -> None:
        """Create a stopped link."""
        self._open_connection = open_connection
        self._decoder = decoder
        self._clock = clock
        self._stop_event = threading.Event()
        self._send_lock = threading.Lock()
        self._param_cond = threading.Condition()
        self._params: dict[str, CachedParamSample] = {}
        self._command_acks: dict[int, CommandAckSample] = {}
        self._statustext = StatustextChunkAssembler()
        self._transitions = AutopilotTransitionTracker()
        self._log_sink: FcLogSink | None = None
        self._thread: threading.Thread | None = None
        self._connection: MavlinkConnection | None = None
        self._snapshot: VehicleSnapshot | None = None
        self._packet_loss_percent: float = 0.0
        self._last_stream_request_s: float | None = None

    def start(self) -> None:
        """Open the connection and start the reader thread (idempotent)."""
        if self._thread is not None:
            return
        connection = self._open_connection()
        self._connection = connection
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._read_until_stopped,
            args=(connection,),
            name=READER_THREAD_NAME,
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop the reader thread and close the connection (idempotent)."""
        if self._thread is None or self._connection is None:
            return
        self._stop_event.set()
        with self._param_cond:
            self._param_cond.notify_all()
        self._thread.join(timeout=THREAD_JOIN_TIMEOUT_S)
        self._connection.close()
        self._thread = None
        self._connection = None

    def get_latest_snapshot(self) -> VehicleSnapshot | None:
        """Return the newest vehicle state, or ``None`` before any heartbeat."""
        return self._snapshot

    def get_packet_loss_percent(self) -> float:
        """Return lost MAVLink packets in ``[0, 100]`` percent."""
        return self._packet_loss_percent

    def set_log_sink(self, sink: FcLogSink | None) -> None:
        """Attach or detach a real-time callback for decoded FC log events."""
        self._log_sink = sink

    def get_cached_param(self, param_id: str) -> CachedParamSample | None:
        """Return the newest cached ``PARAM_VALUE`` for ``param_id``."""
        with self._param_cond:
            return self._params.get(param_id)

    def request_param_read(self, param_id: str) -> None:
        """Send ``PARAM_REQUEST_READ`` by parameter name to the autopilot."""
        target = self._decoder.get_vehicle_address()
        connection = self._connection
        if target is None or connection is None:
            return
        msg = mavlink.MAVLink_param_request_read_message(
            target[0],
            target[1],
            param_id.encode("ascii"),
            PARAM_READ_BY_NAME_INDEX,
        )
        with self._send_lock:
            connection.mav.send(msg)

    def send_param_set(self, param_id: str, value: float) -> None:
        """Send ``PARAM_SET`` using ArduPilot C-float encoding."""
        target = self._decoder.get_vehicle_address()
        connection = self._connection
        if target is None or connection is None:
            return
        msg = mavlink.MAVLink_param_set_message(
            target[0],
            target[1],
            param_id.encode("ascii"),
            float(value),
            mavlink.MAV_PARAM_TYPE_REAL32,
        )
        with self._send_lock:
            connection.mav.send(msg)

    def wait_for_param_value(
        self,
        param_id: str,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CachedParamSample | None:
        """Wait on condition until a fresh ``PARAM_VALUE`` arrives or timeout."""
        deadline_wall_s = time.monotonic() + timeout_s
        with self._param_cond:
            while not self._stop_event.is_set():
                sample = self._params.get(param_id)
                if (
                    sample is not None
                    and sample.received_at_monotonic_s >= min_received_at_s
                ):
                    return sample
                remaining_s = deadline_wall_s - time.monotonic()
                if remaining_s <= 0.0:
                    return None
                self._param_cond.wait(timeout=remaining_s)
        return None

    def send_compass_reset(
        self,
        yaw_deg: float,
        latitude_deg: float,
        longitude_deg: float,
    ) -> None:
        """Send single-shot ``MAV_CMD_FIXED_MAG_CAL_YAW`` to align compass heading."""
        target = self._decoder.get_vehicle_address()
        connection = self._connection
        if target is None or connection is None:
            return
        with self._param_cond:
            self._command_acks.pop(mavlink.MAV_CMD_FIXED_MAG_CAL_YAW, None)
        msg = mavlink.MAVLink_command_long_message(
            target[0],
            target[1],
            mavlink.MAV_CMD_FIXED_MAG_CAL_YAW,
            0,
            float(yaw_deg),
            ALL_ENABLED_COMPASSES_MASK,
            float(latitude_deg),
            float(longitude_deg),
            0.0,
            0.0,
            0.0,
        )
        with self._send_lock:
            connection.mav.send(msg)

    def send_fc_soft_reset(self) -> None:
        """Send single-shot ``MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN`` (param1=1)."""
        target = self._decoder.get_vehicle_address()
        connection = self._connection
        if target is None or connection is None:
            return
        now_s = self._clock()
        with self._param_cond:
            self._command_acks.pop(mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN, None)
        msg = mavlink.MAVLink_command_long_message(
            target[0],
            target[1],
            mavlink.MAV_CMD_PREFLIGHT_REBOOT_SHUTDOWN,
            0,
            REBOOT_AUTOPILOT_PARAM1,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.0,
        )
        with self._send_lock:
            connection.mav.send(msg)
        self._decoder.notify_reboot_requested(now_s)
        self._last_stream_request_s = None

    def wait_for_command_ack(
        self,
        command_id: int,
        min_received_at_s: float,
        timeout_s: float,
    ) -> CommandAckSample | None:
        """Wait on condition until a fresh ``COMMAND_ACK`` arrives or timeout."""
        deadline_wall_s = time.monotonic() + timeout_s
        with self._param_cond:
            while not self._stop_event.is_set():
                ack = self._command_acks.get(command_id)
                if ack is not None and ack.received_at_monotonic_s >= min_received_at_s:
                    return ack
                remaining_s = deadline_wall_s - time.monotonic()
                if remaining_s <= 0.0:
                    return None
                self._param_cond.wait(timeout=remaining_s)
        return None

    def _read_until_stopped(self, connection: MavlinkConnection) -> None:
        try:
            while not self._stop_event.is_set():
                self._read_one_message(connection)
        except OSError:
            _logger.exception("MAVLink reader stopped after a socket error")

    def _read_one_message(self, connection: MavlinkConnection) -> None:
        try:
            message = connection.recv_match(blocking=True, timeout=RECV_TIMEOUT_S)
        except ConnectionResetError:
            return
        if message is None:
            return
        now_s = self._clock()
        self._decoder.decode(message, now_s)
        self._snapshot = self._decoder.get_snapshot()
        self._packet_loss_percent = connection.packet_loss()
        if self._decoder.consume_reboot_detected():
            self._handle_detected_reboot(connection, now_s)
        self._dispatch_message_side_effects(connection, message, now_s)

    def _handle_detected_reboot(
        self, connection: MavlinkConnection, now_s: float
    ) -> None:
        with self._param_cond:
            self._params.clear()
        self._emit_log(
            RawFcLogEvent(
                severity=FcLogSeverity.NOTICE,
                source=FcLogSource.TELEMETRY_EVENT,
                text="FC reboot detected — re-waking UART telemetry streams",
            )
        )
        target = self._decoder.get_vehicle_address()
        if target is not None:
            with self._send_lock:
                request_telemetry_streams(connection.mav, target)
            self._last_stream_request_s = now_s

    def _dispatch_message_side_effects(
        self, connection: MavlinkConnection, message: RawMessage, now_s: float
    ) -> None:
        msg_type = message.get_type()
        if msg_type == STATUSTEXT_MESSAGE_TYPE:
            self._record_statustext(message)
        elif msg_type == PARAM_VALUE_MESSAGE_TYPE:
            self._record_param_value(message, now_s)
        elif msg_type == COMMAND_ACK_MESSAGE_TYPE:
            self._record_command_ack(message, now_s)
        elif is_autopilot_heartbeat(message):
            self._handle_autopilot_heartbeat(connection, now_s)

    def _handle_autopilot_heartbeat(
        self, connection: MavlinkConnection, now_s: float
    ) -> None:
        self._maybe_request_streams(connection, now_s)
        snapshot = self._snapshot
        if snapshot is None:
            return
        for event in self._transitions.observe(snapshot):
            self._emit_log(event)

    def _record_statustext(self, message: RawMessage) -> None:
        if not self._is_accepted_log_source(message):
            return
        chunk_id = int(getattr(message, "id", 0) or 0)
        chunk_seq = int(getattr(message, "chunk_seq", 0) or 0)
        event = self._statustext.feed(
            int(message.severity), message.text, chunk_id, chunk_seq
        )
        if event is not None:
            self._emit_log(event)

    def _is_accepted_log_source(self, message: RawMessage) -> bool:
        source = (message.get_srcSystem(), message.get_srcComponent())
        target = self._decoder.get_vehicle_address()
        if target is not None:
            return source == target
        return (
            source[0] != GCS_SOURCE_SYSTEM_ID
            and source[1] == mavlink.MAV_COMP_ID_AUTOPILOT1
        )

    def _emit_log(self, event: RawFcLogEvent) -> None:
        sink = self._log_sink
        if sink is not None:
            sink(event)

    def _record_command_ack(self, message: RawMessage, now_s: float) -> None:
        source = (message.get_srcSystem(), message.get_srcComponent())
        if source != self._decoder.get_vehicle_address():
            return
        cmd_id = int(message.command)
        result_code = int(message.result)
        with self._param_cond:
            self._command_acks[cmd_id] = CommandAckSample(
                command_id=cmd_id,
                result_code=result_code,
                received_at_monotonic_s=now_s,
            )
            self._param_cond.notify_all()
        severity = (
            FcLogSeverity.NOTICE
            if result_code == mavlink.MAV_RESULT_ACCEPTED
            else FcLogSeverity.WARNING
        )
        self._emit_log(
            RawFcLogEvent(
                severity=severity,
                source=FcLogSource.TELEMETRY_EVENT,
                text=f"COMMAND_ACK command={cmd_id} result={result_code}",
            )
        )

    def _record_param_value(self, message: RawMessage, now_s: float) -> None:
        source = (message.get_srcSystem(), message.get_srcComponent())
        if source != self._decoder.get_vehicle_address():
            return
        param_id = _normalize_param_id(message.param_id)
        if not param_id:
            return
        with self._param_cond:
            self._params[param_id] = CachedParamSample(
                value=float(message.param_value),
                received_at_monotonic_s=now_s,
            )
            self._param_cond.notify_all()

    def _maybe_request_streams(
        self, connection: MavlinkConnection, now_s: float
    ) -> None:
        target = self._decoder.get_vehicle_address()
        if target is None or not self._should_request_streams(now_s):
            return
        with self._send_lock:
            request_telemetry_streams(connection.mav, target)
        self._last_stream_request_s = now_s

    def _should_request_streams(self, now_s: float) -> bool:
        if not self._decoder.needs_stream_wakeup(now_s, STREAM_SILENCE_THRESHOLD_S):
            return False
        if self._last_stream_request_s is None:
            return True
        return (now_s - self._last_stream_request_s) >= STREAM_REQUEST_COOLDOWN_S

"""MAVLink telemetry link backed by pymavlink and one reader thread.

Only telemetry subscription requests are ever sent (never parameter writes or
actuator/arming commands), waking ArduPilot hardware UART ports whose default
``SRx_*`` stream rates start at zero after each flight-controller power cycle.
"""

import logging
import threading
from collections.abc import Callable
from typing import Final, Protocol

from pymavlink import mavutil
from pymavlink.dialects.v20 import ardupilotmega as mavlink

from real_time_cam.domain.telemetry import VehicleSnapshot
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

SYS_STATUS_INTERVAL_US: Final[int] = 500_000
ATTITUDE_INTERVAL_US: Final[int] = 100_000
GLOBAL_POSITION_INTERVAL_US: Final[int] = 200_000
TARGET_STREAM_INTERVALS_US: Final[tuple[tuple[int, int], ...]] = (
    (mavlink.MAVLINK_MSG_ID_SYS_STATUS, SYS_STATUS_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_ATTITUDE, ATTITUDE_INTERVAL_US),
    (mavlink.MAVLINK_MSG_ID_GLOBAL_POSITION_INT, GLOBAL_POSITION_INTERVAL_US),
)
FALLBACK_STREAM_RATE_HZ: Final[int] = 4
STREAM_START_FLAG: Final[int] = 1

STREAM_SILENCE_THRESHOLD_S: Final[float] = 3.0
STREAM_REQUEST_COOLDOWN_S: Final[float] = 3.0

# Upper bound on how long stop() waits for the reader to notice the request.
RECV_TIMEOUT_S: Final[float] = 0.5
THREAD_JOIN_TIMEOUT_S: Final[float] = 2.0
READER_THREAD_NAME: Final[str] = "mavlink-reader"

_logger = logging.getLogger(__name__)


class MavlinkSender(Protocol):
    """Minimal ``connection.mav`` slice used to request telemetry streams."""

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


def open_mavlink_connection(url: str) -> MavlinkConnection:
    """Open a pymavlink connection identified as a ground station (255/190).

    Args:
        url: pymavlink device string, e.g. ``udpin:0.0.0.0:14550`` to listen
            for UDP datagrams on port 14550 of every network interface.

    Returns:
        An open connection that has not yet received any message.
    """
    return mavutil.mavlink_connection(
        url,
        dialect=MAVLINK_DIALECT,
        source_system=GCS_SOURCE_SYSTEM_ID,
        source_component=GCS_SOURCE_COMPONENT_ID,
    )


def create_pymavlink_decoder() -> TelemetryDecoder:
    """Create a decoder that names flight modes the way ArduPilot does."""
    return TelemetryDecoder(resolve_mode_name=mavutil.mode_string_v10)


def request_telemetry_streams(sender: MavlinkSender, target: SourceAddress) -> None:
    """Ask an ArduPilot UART to emit battery, attitude and position telemetry."""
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
    sender.send(
        mavlink.MAVLink_request_data_stream_message(
            system_id,
            component_id,
            mavlink.MAV_DATA_STREAM_ALL,
            FALLBACK_STREAM_RATE_HZ,
            STREAM_START_FLAG,
        )
    )


class PymavlinkLink:
    """Vehicle link that decodes incoming MAVLink on a dedicated thread."""

    def __init__(
        self,
        open_connection: ConnectionFactory,
        decoder: TelemetryDecoder,
        clock: Callable[[], float],
    ) -> None:
        """Create a stopped link.

        Args:
            open_connection: Opens the MAVLink connection when started.
            decoder: Converts raw messages into a snapshot.
            clock: Returns monotonic time in seconds.
        """
        self._open_connection = open_connection
        self._decoder = decoder
        self._clock = clock
        self._stop_event = threading.Event()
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

    def _read_until_stopped(self, connection: MavlinkConnection) -> None:
        try:
            while not self._stop_event.is_set():
                self._read_one_message(connection)
        except OSError:
            _logger.exception("MAVLink reader stopped after a socket error")

    def _read_one_message(self, connection: MavlinkConnection) -> None:
        message = connection.recv_match(blocking=True, timeout=RECV_TIMEOUT_S)
        if message is None:
            return
        now_s = self._clock()
        self._decoder.decode(message, now_s)
        self._snapshot = self._decoder.get_snapshot()
        self._packet_loss_percent = connection.packet_loss()
        if is_autopilot_heartbeat(message):
            self._maybe_request_streams(connection, now_s)

    def _maybe_request_streams(
        self, connection: MavlinkConnection, now_s: float
    ) -> None:
        target = self._decoder.get_vehicle_address()
        if target is None or not self._should_request_streams(now_s):
            return
        request_telemetry_streams(connection.mav, target)
        self._last_stream_request_s = now_s

    def _should_request_streams(self, now_s: float) -> bool:
        last_stream_s = self._decoder.get_last_stream_at_s()
        is_stream_silent = (
            last_stream_s is None
            or (now_s - last_stream_s) >= STREAM_SILENCE_THRESHOLD_S
        )
        if not is_stream_silent:
            return False
        if self._last_stream_request_s is None:
            return True
        return (now_s - self._last_stream_request_s) >= STREAM_REQUEST_COOLDOWN_S

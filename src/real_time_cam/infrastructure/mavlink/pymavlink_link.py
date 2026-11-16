"""Read-only MAVLink link backed by pymavlink and one reader thread.

The link never transmits: no heartbeat, no command, no parameter write.
"""

import logging
import threading
from collections.abc import Callable
from typing import Final, Protocol

from pymavlink import mavutil

from real_time_cam.domain.telemetry import VehicleSnapshot
from real_time_cam.infrastructure.mavlink.telemetry_decoder import (
    RawMessage,
    TelemetryDecoder,
)

DEFAULT_MAVLINK_URL: Final[str] = "udpin:0.0.0.0:14550"
MAVLINK_DIALECT: Final[str] = "ardupilotmega"

# Upper bound on how long stop() waits for the reader to notice the request.
RECV_TIMEOUT_S: Final[float] = 0.5
THREAD_JOIN_TIMEOUT_S: Final[float] = 2.0
READER_THREAD_NAME: Final[str] = "mavlink-reader"

_logger = logging.getLogger(__name__)


class MavlinkConnection(Protocol):
    """The slice of ``mavutil.mavfile`` this adapter depends on."""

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
    """Open a pymavlink connection.

    Args:
        url: pymavlink device string, e.g. ``udpin:0.0.0.0:14550`` to listen
            for UDP datagrams on port 14550 of every network interface.

    Returns:
        An open connection that has not yet received any message.
    """
    return mavutil.mavlink_connection(url, dialect=MAVLINK_DIALECT)


def create_pymavlink_decoder() -> TelemetryDecoder:
    """Create a decoder that names flight modes the way ArduPilot does."""
    return TelemetryDecoder(resolve_mode_name=mavutil.mode_string_v10)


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
        # Both values are immutable and swapped whole by the reader thread, so
        # other threads can read them without a lock.
        self._snapshot: VehicleSnapshot | None = None
        self._packet_loss_percent: float = 0.0

    def start(self) -> None:
        """Open the connection and start the reader thread (idempotent).

        Raises:
            OSError: If the port is already in use or cannot be opened.
        """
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
        # The blocking receive is the wait: it sleeps in the OS until a
        # datagram arrives, so no time.sleep is needed.
        message = connection.recv_match(blocking=True, timeout=RECV_TIMEOUT_S)
        if message is None:
            return
        self._decoder.decode(message, self._clock())
        self._snapshot = self._decoder.get_snapshot()
        self._packet_loss_percent = connection.packet_loss()

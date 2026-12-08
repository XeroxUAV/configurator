"""UDP LAN discovery so ``xerox-cam-agent`` finds ``xerox-gcs`` without SSH."""

import asyncio
import contextlib
import json
import re
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from real_time_cam.domain.camera_control import (
    DEFAULT_GCS_DISCOVERY_PORT,
    DEFAULT_GCS_HTTP_PORT,
    DISCOVERY_PROBE_MAGIC,
)
from real_time_cam.domain.constants import DEFAULT_MEDIAMTX_RTSP_PORT

BROADCAST_IPV4: Final[str] = "255.255.255.255"
DISCOVERY_TIMEOUT_S: Final[float] = 1.2
MAX_DISCOVERY_DATAGRAM_BYTES: Final[int] = 512
DEFAULT_MAVLINK_ROUTER_CONF: Final[Path] = Path("/etc/mavlink-router/main.conf")


@dataclass(frozen=True, slots=True)
class DiscoveredGcsEndpoint:
    """Resolved laptop IP and ports running ``xerox-gcs`` and ``MediaMTX``."""

    host: str
    http_port: int = DEFAULT_GCS_HTTP_PORT
    rtsp_port: int = DEFAULT_MEDIAMTX_RTSP_PORT


class _DiscoveryUdpProtocol(asyncio.DatagramProtocol):
    """Asyncio UDP responder replying to ``DISCOVERY_PROBE_MAGIC`` probes."""

    def __init__(self, payload_bytes: bytes) -> None:
        self._payload_bytes = payload_bytes
        self._transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        if isinstance(transport, asyncio.DatagramTransport):
            self._transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if data.strip() == DISCOVERY_PROBE_MAGIC and self._transport is not None:
            with contextlib.suppress(OSError):
                self._transport.sendto(self._payload_bytes, addr)


async def start_gcs_discovery_responder(
    http_port: int = DEFAULT_GCS_HTTP_PORT,
    rtsp_port: int = DEFAULT_MEDIAMTX_RTSP_PORT,
    discovery_port: int = DEFAULT_GCS_DISCOVERY_PORT,
) -> asyncio.BaseTransport | None:
    """Bind UDP discovery responder on the laptop; return ``None`` if port busy."""
    payload = json.dumps(
        {"service": "xerox-gcs", "http_port": http_port, "rtsp_port": rtsp_port}
    ).encode("utf-8")
    loop = asyncio.get_running_loop()
    try:
        transport, _ = await loop.create_datagram_endpoint(
            lambda: _DiscoveryUdpProtocol(payload),
            local_addr=("0.0.0.0", discovery_port),
        )
    except OSError:
        return None
    return transport


def probe_gcs_via_udp_broadcast(
    discovery_port: int = DEFAULT_GCS_DISCOVERY_PORT,
    timeout_s: float = DISCOVERY_TIMEOUT_S,
    target_host: str = BROADCAST_IPV4,
) -> DiscoveredGcsEndpoint | None:
    """Broadcast ``DISCOVERY_PROBE_MAGIC`` on LAN and parse the laptop's reply."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            if target_host == BROADCAST_IPV4:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(timeout_s)
            sock.sendto(DISCOVERY_PROBE_MAGIC, (target_host, discovery_port))
            raw_bytes, sender_addr = sock.recvfrom(MAX_DISCOVERY_DATAGRAM_BYTES)
    except OSError:
        return None
    return _parse_discovery_reply(raw_bytes, sender_addr[0])


def _parse_discovery_reply(
    raw_bytes: bytes, sender_ip: str
) -> DiscoveredGcsEndpoint | None:
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict) or parsed.get("service") != "xerox-gcs":
        return None
    http_port = int(parsed.get("http_port", DEFAULT_GCS_HTTP_PORT))
    rtsp_port = int(parsed.get("rtsp_port", DEFAULT_MEDIAMTX_RTSP_PORT))
    return DiscoveredGcsEndpoint(
        host=sender_ip, http_port=http_port, rtsp_port=rtsp_port
    )


def read_host_from_mavlink_router_conf(
    conf_path: Path = DEFAULT_MAVLINK_ROUTER_CONF,
) -> str | None:
    """Fallback: extract ``Address = <IP>`` from ``/etc/mavlink-router/main.conf``."""
    try:
        content = conf_path.read_text(encoding="utf-8")
    except OSError:
        return None
    for raw_line in content.splitlines():
        cleaned = raw_line.strip()
        if cleaned.startswith("#"):
            continue
        match = re.match(r"^Address\s*=\s*([^\s#]+)$", cleaned, re.IGNORECASE)
        if match:
            candidate = match.group(1).strip()
            if candidate and candidate != "192.0.2.10":
                return candidate
    return None

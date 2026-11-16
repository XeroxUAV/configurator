"""CLI entrypoint that runs the ground station backend with uvicorn."""

import argparse
import time
from typing import Final

import uvicorn
from fastapi import FastAPI

from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.ports import VehicleLinkPort
from real_time_cam.infrastructure.mavlink.fake_link import DemoVehicleLink
from real_time_cam.infrastructure.mavlink.pymavlink_link import (
    DEFAULT_MAVLINK_URL,
    PymavlinkLink,
    create_pymavlink_decoder,
    open_mavlink_connection,
)
from real_time_cam.presentation.api.app import ApiDependencies, create_app

# Loopback by default: the backend has no authentication yet.
DEFAULT_BIND_HOST: Final[str] = "127.0.0.1"
DEFAULT_HTTP_PORT: Final[int] = 8080


def build_server_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for the ground station backend."""
    parser = argparse.ArgumentParser(
        description="Serve the XeroxUAV web ground station (video + telemetry)."
    )
    parser.add_argument(
        "--mavlink",
        default=DEFAULT_MAVLINK_URL,
        help=f"pymavlink device string (default: {DEFAULT_MAVLINK_URL}).",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Serve synthetic telemetry; no flight controller needed.",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_BIND_HOST,
        help=f"HTTP bind address (default: {DEFAULT_BIND_HOST}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_HTTP_PORT,
        help=f"HTTP port (default: {DEFAULT_HTTP_PORT}).",
    )
    parser.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        help="Extra browser origin allowed to open the telemetry WebSocket.",
    )
    return parser


def create_demo_link() -> VehicleLinkPort:
    """Create a link that needs no hardware."""
    return DemoVehicleLink(clock=time.monotonic)


def create_mavlink_link(mavlink_url: str) -> VehicleLinkPort:
    """Create a read-only link listening on ``mavlink_url``."""
    return PymavlinkLink(
        open_connection=lambda: open_mavlink_connection(mavlink_url),
        decoder=create_pymavlink_decoder(),
        clock=time.monotonic,
    )


def build_app_from_args(args: argparse.Namespace) -> FastAPI:
    """Wire link, monitor and HTTP layer from parsed CLI arguments."""
    link = create_demo_link() if args.demo else create_mavlink_link(args.mavlink)
    dependencies = ApiDependencies(
        link=link,
        monitor=VehicleMonitor(link=link, clock=time.monotonic),
        extra_allowed_origins=frozenset(args.allow_origin),
    )
    return create_app(dependencies)


def main(argv: list[str] | None = None) -> None:
    """Parse arguments and serve until interrupted."""
    args = build_server_arg_parser().parse_args(argv)
    uvicorn.run(build_app_from_args(args), host=args.host, port=args.port)

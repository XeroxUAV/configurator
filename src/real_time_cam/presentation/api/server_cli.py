"""CLI entrypoint that runs the ground station backend with uvicorn."""

import argparse
import time
from typing import Final

import uvicorn
from fastapi import FastAPI

<<<<<<< HEAD
from real_time_cam.application.camera_hub import CameraControlHub
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
from real_time_cam.application.param_service import ParamService, ParamServiceConfig
from real_time_cam.application.vehicle_monitor import VehicleMonitor
from real_time_cam.domain.params import ParamSpec, WriteAccessMode
from real_time_cam.domain.ports import ParamTransportPort, VehicleLinkPort
from real_time_cam.infrastructure.audit.param_audit_log import FileParamAuditLog
from real_time_cam.infrastructure.mavlink.fake_link import DemoVehicleLink
from real_time_cam.infrastructure.mavlink.param_metadata import load_param_catalog
from real_time_cam.infrastructure.mavlink.pymavlink_link import (
    DEFAULT_MAVLINK_URL,
    PymavlinkLink,
    create_pymavlink_decoder,
    open_mavlink_connection,
)
from real_time_cam.presentation.api.app import ApiDependencies, create_app

<<<<<<< HEAD
DEFAULT_BIND_HOST: Final[str] = "0.0.0.0"
=======
DEFAULT_BIND_HOST: Final[str] = "127.0.0.1"
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
DEFAULT_HTTP_PORT: Final[int] = 8080


class VehicleAndParamLink(VehicleLinkPort, ParamTransportPort):
    """Combined protocol satisfied by both ``DemoVehicleLink`` and ``PymavlinkLink``."""


def build_server_arg_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for the ground station backend."""
    parser = argparse.ArgumentParser(
        description=(
            "Serve the XeroxUAV web ground station (video, telemetry, params)."
        )
    )
    parser.add_argument(
        "--mavlink",
        default=DEFAULT_MAVLINK_URL,
        help=f"pymavlink device string (default: {DEFAULT_MAVLINK_URL}).",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Serve synthetic telemetry and simulated FC parameters.",
    )
    parser.add_argument(
        "--enable-param-writes",
        action="store_true",
        help=(
            "Unlock guarded parameter writes on a real MAVLink link "
            "(still requires DISARMED FC and explicit props-off confirmation)."
        ),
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
        help="Extra browser origin allowed to access telemetry and parameter APIs.",
    )
    return parser


def create_demo_link(catalog: tuple[ParamSpec, ...] = ()) -> DemoVehicleLink:
    """Create a synthetic link pre-populated with ``catalog`` defaults."""
    return DemoVehicleLink(clock=time.monotonic, catalog=catalog)


def create_mavlink_link(mavlink_url: str) -> PymavlinkLink:
    """Create a MAVLink link listening on ``mavlink_url``."""
    return PymavlinkLink(
        open_connection=lambda: open_mavlink_connection(mavlink_url),
        decoder=create_pymavlink_decoder(),
        clock=time.monotonic,
    )


def _select_access_mode(args: argparse.Namespace) -> WriteAccessMode:
    if args.demo or args.enable_param_writes:
        return WriteAccessMode.GUARDED_WRITE
    return WriteAccessMode.READ_ONLY


def build_app_from_args(args: argparse.Namespace) -> FastAPI:
    """Wire link, monitor, guarded parameter service, and HTTP layer."""
    catalog = load_param_catalog()
    link: DemoVehicleLink | PymavlinkLink = (
        create_demo_link(catalog) if args.demo else create_mavlink_link(args.mavlink)
    )
    monitor = VehicleMonitor(link=link, clock=time.monotonic)
    param_service = ParamService(
        monitor=monitor,
        transport=link,
        audit=FileParamAuditLog(),
        config=ParamServiceConfig(
            catalog=catalog,
            access_mode=_select_access_mode(args),
            clock=time.monotonic,
        ),
    )
    dependencies = ApiDependencies(
        link=link,
        monitor=monitor,
        extra_allowed_origins=frozenset(args.allow_origin),
        param_service=param_service,
<<<<<<< HEAD
        camera_hub=CameraControlHub(demo_mode=bool(args.demo)),
        enable_lan_discovery=not bool(args.demo),
        http_port=int(args.port),
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
    )
    return create_app(dependencies)


def main(argv: list[str] | None = None) -> None:
    """Parse arguments and serve until interrupted."""
    args = build_server_arg_parser().parse_args(argv)
    uvicorn.run(build_app_from_args(args), host=args.host, port=args.port)

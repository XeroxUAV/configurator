"""CLI entrypoint to push Arducam B0495 H.264 stream over RTSP to MediaMTX."""

import argparse
import subprocess
import sys
from typing import Final

from real_time_cam.domain.camera_control import AUTO_CAMERA_DEVICE, CameraDiagnostic
from real_time_cam.domain.constants import (
    DEFAULT_BITRATE_KBPS,
    DEFAULT_CAMERA_DEVICE_PATH,
    DEFAULT_FPS_HZ,
    DEFAULT_MEDIAMTX_RTSP_PORT,
    DEFAULT_STREAM_PATH,
)
from real_time_cam.domain.entities import (
    DEFAULT_ENCODER_KIND,
    DEFAULT_RTSP_TRANSPORT,
    RESOLUTION_960X600,
    EncoderKind,
    RtspPublishEndpoint,
    RtspTransport,
    StreamConfig,
    parse_frame_resolution,
)
from real_time_cam.infrastructure.encoders.registry import (
    create_default_encoder_registry,
)
from real_time_cam.infrastructure.gstreamer.camera_diagnostics import (
    classify_gstreamer_output,
    list_uvc_capture_devices,
    resolve_camera_device,
)
from real_time_cam.infrastructure.gstreamer.pipeline_builder import (
    CameraSourceSpec,
    build_rtsp_push_command,
    format_command_for_shell,
)

SIGINT_EXIT_CODE: Final[int] = 0


def build_push_arg_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for streaming camera video to MediaMTX."""
    parser = argparse.ArgumentParser(
        description="Push Arducam YUY2 camera as H.264 RTSP stream to MediaMTX."
    )
    parser.add_argument(
        "--mediamtx-host",
        required=True,
        help="Laptop IP or hostname running MediaMTX (never hardcoded).",
    )
    parser.add_argument(
        "--rtsp-port",
        type=int,
        default=DEFAULT_MEDIAMTX_RTSP_PORT,
        help="MediaMTX RTSP port (default: 8554).",
    )
    parser.add_argument(
        "--stream-path",
        default=DEFAULT_STREAM_PATH,
        help="MediaMTX stream path name (default: cam).",
    )
    parser.add_argument(
        "--device",
        default=DEFAULT_CAMERA_DEVICE_PATH,
        help="V4L2 camera path or 'auto' for auto-detect (default: /dev/video1).",
    )
    parser.add_argument(
        "--resolution",
        default=RESOLUTION_960X600.get_label(),
        help="Camera resolution: 960x600 or 1920x1200 (default: 960x600).",
    )
    parser.add_argument(
        "--fps-hz",
        type=int,
        default=DEFAULT_FPS_HZ,
        help="Target frame rate in Hz (default: 30).",
    )
    parser.add_argument(
        "--bitrate-kbps",
        type=int,
        default=DEFAULT_BITRATE_KBPS,
        help="Target H.264 bitrate in kbps (default: 2000).",
    )
    parser.add_argument(
        "--encoder",
        type=EncoderKind,
        choices=list(EncoderKind),
        default=DEFAULT_ENCODER_KIND,
        help="Encoder strategy: software_x264 (default) or hardware_v4l2.",
    )
    parser.add_argument(
        "--rtsp-transport",
        type=RtspTransport,
        choices=list(RtspTransport),
        default=DEFAULT_RTSP_TRANSPORT,
        help="RTSP transport: udp (ultra-low latency default) or tcp.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the exact gst-launch-1.0 command without executing it.",
    )
    return parser


def _select_device_path(requested_device: str, *, dry_run: bool) -> str:
    if dry_run:
        return (
            DEFAULT_CAMERA_DEVICE_PATH
            if requested_device.lower() == AUTO_CAMERA_DEVICE
            else requested_device
        )
    if requested_device.lower() == AUTO_CAMERA_DEVICE:
        cam, _ = resolve_camera_device(AUTO_CAMERA_DEVICE)
        return cam.device_path if cam is not None else DEFAULT_CAMERA_DEVICE_PATH
    uvc_list = list_uvc_capture_devices()
    if uvc_list and all(item.device_path != requested_device for item in uvc_list):
        auto_cam, _ = resolve_camera_device(AUTO_CAMERA_DEVICE)
        if auto_cam is not None:
            print(
                f"[camera-auto-heal] '{requested_device}' is not the primary UVC "
                f"node; switching to {auto_cam.device_path} ({auto_cam.card_name}).",
                file=sys.stderr,
                flush=True,
            )
            return auto_cam.device_path
    return requested_device


def build_command_from_args(args: argparse.Namespace) -> tuple[str, ...]:
    """Validate CLI inputs through domain entities and build GStreamer argv."""
    config = StreamConfig(
        resolution=parse_frame_resolution(args.resolution),
        fps_hz=args.fps_hz,
        bitrate_kbps=args.bitrate_kbps,
        encoder_kind=args.encoder,
        rtsp_transport=args.rtsp_transport,
    )
    endpoint = RtspPublishEndpoint(
        host=args.mediamtx_host,
        port=args.rtsp_port,
        stream_path=args.stream_path,
    )
    device_path = _select_device_path(str(args.device), dry_run=bool(args.dry_run))
    source = CameraSourceSpec(config=config, device_path=device_path)
    return build_rtsp_push_command(
        source=source,
        endpoint=endpoint,
        registry=create_default_encoder_registry(),
    )


def _print_failure_diagnosis(diag: CameraDiagnostic) -> None:
    print(
        f"\n[CAMERA DIAGNOSTIC — {diag.code}]\n"
        f"  علت مشکل: {diag.title_fa}\n"
        f"  راه‌حل:    {diag.fix_fa}",
        file=sys.stderr,
        flush=True,
    )
    if diag.raw_detail:
        print(f"  جزئیات:    {diag.raw_detail}", file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    """CLI main entry point for ``xerox-cam-push``."""
    parser = build_push_arg_parser()
    parsed_args = parser.parse_args(argv)
    command_tokens = build_command_from_args(parsed_args)
    print(
        f"GStreamer pipeline:\n  {format_command_for_shell(command_tokens)}", flush=True
    )
    if parsed_args.dry_run:
        return 0
    try:
        completed = subprocess.run(
            command_tokens,
            check=False,
            stderr=subprocess.PIPE,
            text=True,
        )
    except KeyboardInterrupt:
        return SIGINT_EXIT_CODE
    if completed.returncode != 0:
        err_lines = tuple((completed.stderr or "").splitlines())
        if completed.stderr:
            print(completed.stderr, file=sys.stderr, flush=True)
        _print_failure_diagnosis(
            classify_gstreamer_output(err_lines, completed.returncode)
        )
    return completed.returncode


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

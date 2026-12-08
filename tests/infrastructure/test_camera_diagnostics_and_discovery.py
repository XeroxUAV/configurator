"""Unit tests for V4L2 camera auto-discovery, GStreamer diagnostics, and LAN probe."""

import asyncio
import socket
from pathlib import Path

import pytest

from real_time_cam.domain.camera_control import (
    AUTO_CAMERA_DEVICE,
    DEFAULT_GCS_HTTP_PORT,
    CameraErrorCode,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.constants import DEFAULT_MEDIAMTX_RTSP_PORT
from real_time_cam.domain.entities import (
    RESOLUTION_960X600,
    RESOLUTION_1920X1200,
    RtspPublishEndpoint,
    StreamConfig,
)
from real_time_cam.infrastructure.gstreamer.camera_diagnostics import (
    classify_gstreamer_output,
    list_uvc_capture_devices,
    probe_mediamtx_tcp,
    resolve_camera_device,
)
from real_time_cam.infrastructure.network.lan_discovery import (
    probe_gcs_via_udp_broadcast,
    read_host_from_mavlink_router_conf,
    start_gcs_discovery_responder,
)

USB3_SPEED_MBPS = 5000
USB2_SPEED_MBPS = 480


def _create_fake_sysfs_video_node(
    base_dir: Path,
    node_name: str,
    *,
    card_name: str,
    index: int = 0,
    usb_speed_mbps: int | None = None,
) -> None:
    sysfs_root = base_dir / "sysfs"
    dev_root = base_dir / "dev"
    node_dir = sysfs_root / node_name
    node_dir.mkdir(parents=True, exist_ok=True)
    dev_root.mkdir(parents=True, exist_ok=True)
    (node_dir / "name").write_text(card_name + "\n", encoding="utf-8")
    (node_dir / "index").write_text(f"{index}\n", encoding="utf-8")
    if usb_speed_mbps is not None:
        usb_bus_dir = base_dir / f"usb_{node_name}" / "1-1.2"
        iface_dir = usb_bus_dir / "1-1.2:1.0"
        iface_dir.mkdir(parents=True)
        (usb_bus_dir / "speed").write_text(f"{usb_speed_mbps}\n", encoding="utf-8")
        try:
            (node_dir / "device").symlink_to(iface_dir, target_is_directory=True)
        except OSError:
            fallback_dev_dir = node_dir / "device"
            fallback_dev_dir.mkdir(parents=True, exist_ok=True)
            (fallback_dev_dir / "speed").write_text(
                f"{usb_speed_mbps}\n", encoding="utf-8"
            )
    (dev_root / node_name).write_text("", encoding="utf-8")


def test_auto_discovery_skips_csi_codec_and_metadata_nodes(tmp_path: Path) -> None:
    """Verify sysfs scanner picks primary Arducam node and skips unicam/meta nodes."""
    sysfs = tmp_path / "sysfs"
    dev = tmp_path / "dev"

    _create_fake_sysfs_video_node(tmp_path, "video0", card_name="unicam-image", index=0)
    _create_fake_sysfs_video_node(
        tmp_path, "video10", card_name="bcm2835-codec-decode", index=0
    )
    _create_fake_sysfs_video_node(
        tmp_path,
        "video2",
        card_name="Arducam B0495 USB3: Arducam",
        index=0,
        usb_speed_mbps=USB3_SPEED_MBPS,
    )
    _create_fake_sysfs_video_node(
        tmp_path,
        "video3",
        card_name="Arducam B0495 USB3: Arducam",
        index=1,
        usb_speed_mbps=USB3_SPEED_MBPS,
    )

    devices = list_uvc_capture_devices(sysfs_root=sysfs, dev_root=dev)
    assert len(devices) == 1
    assert devices[0].device_path == str(dev / "video2")
    assert devices[0].usb_speed_mbps == USB3_SPEED_MBPS

    chosen, err = resolve_camera_device(
        AUTO_CAMERA_DEVICE, sysfs_root=sysfs, dev_root=dev
    )
    assert err is None
    assert chosen is not None
    assert chosen.device_path == str(dev / "video2")

    wrong_cam, wrong_err = resolve_camera_device(
        str(dev / "video3"), sysfs_root=sysfs, dev_root=dev
    )
    assert wrong_cam is None
    assert wrong_err is not None
    assert wrong_err.code == CameraErrorCode.WRONG_VIDEO_NODE


def test_usb2_bandwidth_warning_triggers_on_high_resolution_yuy2() -> None:
    """Verify USB 2.0 (480 Mbps) warns on 1920x1200@30 YUY2 raw throughput."""
    usb2_cam = DiscoveredCameraDevice(
        device_path="/dev/video1",
        card_name="Arducam B0495",
        usb_speed_mbps=USB2_SPEED_MBPS,
    )
    usb3_cam = DiscoveredCameraDevice(
        device_path="/dev/video1",
        card_name="Arducam B0495",
        usb_speed_mbps=USB3_SPEED_MBPS,
    )
    low_cfg = StreamConfig(resolution=RESOLUTION_960X600, fps_hz=30)
    high_cfg = StreamConfig(resolution=RESOLUTION_1920X1200, fps_hz=30)

    mild_warn = usb2_cam.check_usb_bandwidth_warning(low_cfg)
    assert mild_warn is not None
    assert "USB 2.0" in mild_warn

    severe_warn = usb2_cam.check_usb_bandwidth_warning(high_cfg)
    assert severe_warn is not None
    assert "1920x1200" in severe_warn
    assert usb3_cam.check_usb_bandwidth_warning(high_cfg) is None


@pytest.mark.parametrize(
    ("stderr_line", "expected_code"),
    [
        (
            "ERROR: Device '/dev/video1' failed: Device or resource busy",
            CameraErrorCode.CAMERA_BUSY,
        ),
        (
            "Failed to open /dev/video1: Permission denied",
            CameraErrorCode.PERMISSION_DENIED,
        ),
        (
            "Device '/dev/video2' is not a capture device",
            CameraErrorCode.WRONG_VIDEO_NODE,
        ),
        (
            "Cannot identify device '/dev/video9'.",
            CameraErrorCode.CAMERA_NOT_FOUND,
        ),
        (
            "Error: Timeout while waiting for server response",
            CameraErrorCode.RTSP_WIFI_TIMEOUT,
        ),
        (
            "Could not connect to server rtsp://10.0.0.5:8554/cam",
            CameraErrorCode.MEDIAMTX_UNREACHABLE,
        ),
        (
            "WARNING: erroneous pipeline: no element 'x264enc'",
            CameraErrorCode.MISSING_GST_ELEMENT,
        ),
        (
            "ERROR: from element v4l2h264enc0: not-negotiated",
            CameraErrorCode.ENCODER_FAILURE,
        ),
        ("Unexpected internal fault", CameraErrorCode.PIPELINE_CRASHED),
    ],
)
def test_classify_gstreamer_output_maps_all_failure_modes(
    stderr_line: str, expected_code: CameraErrorCode
) -> None:
    """Verify every real-world GStreamer failure maps to an actionable Persian fix."""
    diag = classify_gstreamer_output((stderr_line,), exit_code=1)
    assert diag.code == expected_code
    assert diag.title_fa
    assert diag.fix_fa


def test_probe_mediamtx_tcp_succeeds_on_open_socket_and_reports_refused() -> None:
    """Verify TCP pre-flight check distinguishes open vs closed RTSP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        open_port = srv.getsockname()[1]
        endpoint = RtspPublishEndpoint(host="127.0.0.1", port=open_port)
        assert probe_mediamtx_tcp(endpoint, timeout_s=0.5) is None

    closed_endpoint = RtspPublishEndpoint(host="127.0.0.1", port=open_port)
    diag = probe_mediamtx_tcp(closed_endpoint, timeout_s=0.5)
    assert diag is not None
    assert diag.code == CameraErrorCode.MEDIAMTX_UNREACHABLE


def test_udp_discovery_and_mavlink_router_fallback(tmp_path: Path) -> None:
    """Verify UDP discovery responder replies and mavlink-router conf parses IP."""
    conf_file = tmp_path / "main.conf"
    conf_file.write_text(
        "[UdpEndpoint gcs]\nMode = Normal\nAddress = 172.20.10.4\nPort = 14550\n",
        encoding="utf-8",
    )
    assert read_host_from_mavlink_router_conf(conf_file) == "172.20.10.4"

    async def _exercise_udp() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe_sock:
            probe_sock.bind(("127.0.0.1", 0))
            free_port = probe_sock.getsockname()[1]
        transport = await start_gcs_discovery_responder(
            http_port=DEFAULT_GCS_HTTP_PORT,
            rtsp_port=DEFAULT_MEDIAMTX_RTSP_PORT,
            discovery_port=free_port,
        )
        assert transport is not None
        try:
            found = await asyncio.to_thread(
                probe_gcs_via_udp_broadcast,
                discovery_port=free_port,
                timeout_s=0.5,
                target_host="127.0.0.1",
            )
            assert found is not None
            assert found.http_port == DEFAULT_GCS_HTTP_PORT
            assert found.rtsp_port == DEFAULT_MEDIAMTX_RTSP_PORT
        finally:
            transport.close()

    asyncio.run(_exercise_udp())

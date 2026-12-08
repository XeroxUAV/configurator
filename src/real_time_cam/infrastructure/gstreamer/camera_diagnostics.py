"""V4L2 camera auto-discovery, RTSP TCP pre-flight probes, and GStreamer diagnostics."""

import contextlib
import re
import socket
from pathlib import Path
from typing import Final

from real_time_cam.domain.camera_control import (
    AUTO_CAMERA_DEVICE,
    CameraDiagnostic,
    CameraErrorCode,
    DiscoveredCameraDevice,
)
from real_time_cam.domain.entities import RtspPublishEndpoint

DEFAULT_SYSFS_V4L_ROOT: Final[Path] = Path("/sys/class/video4linux")
DEFAULT_DEV_ROOT: Final[Path] = Path("/dev")
PRIMARY_CAPTURE_NODE_INDEX: Final[int] = 0
MAX_SYSFS_PARENT_HOPS: Final[int] = 6
TCP_PROBE_TIMEOUT_S: Final[float] = 1.5
MAX_RAW_ERROR_CHARS: Final[int] = 240

IGNORED_V4L2_DRIVER_KEYWORDS: Final[tuple[str, ...]] = (
    "unicam",
    "bcm2835-codec",
    "bcm2835-isp",
    "rpi-hevc",
    "pispbe",
)

GST_ERROR_RULES: Final[
    tuple[tuple[tuple[str, ...], CameraErrorCode, str, str], ...]
] = (
    (
        ("device or resource busy",),
        CameraErrorCode.CAMERA_BUSY,
        "دوربین توسط پروسه‌ی دیگری روی رزبری‌پای اشغال شده است.",
        "پروسه‌ی قبلی دوربین را ببندید: pkill -f gst-launch-1.0",
    ),
    (
        ("permission denied",),
        CameraErrorCode.PERMISSION_DENIED,
        "دسترسی سیستم‌عامل به فایل دوربین رد شد (Permission denied).",
        "کاربر رزبری‌پای را عضو گروه video کنید: sudo usermod -aG video $USER",
    ),
    (
        (
            "is not a capture device",
            "failed to allocate required memory",
            "buffer pool activation failed",
            "wrong width or height",
        ),
        CameraErrorCode.WRONG_VIDEO_NODE,
        "گره ویدیویی اشتباه (گره متادیتا یا دوربین CSI آنبورد) انتخاب شده است.",
        "گزینه‌ی --device auto را بگذارید تا گره اصلی Arducam خودکار انتخاب شود.",
    ),
    (
        (
            "cannot identify device",
            "no such file or directory",
            "could not open device",
            "device has been disconnected",
        ),
        CameraErrorCode.CAMERA_NOT_FOUND,
        "دوربین USB روی رزبری‌پای پیدا نشد یا کابل آن جدا شده است.",
        "اتصال کابل دوربین Arducam به پورت آبی USB 3.0 و خروجی lsusb را چک کنید.",
    ),
    (
        ("timeout while waiting for server response",),
        CameraErrorCode.RTSP_WIFI_TIMEOUT,
        "ارتباط RTSP با لپ‌تاپ تایم‌آوت شد (خوابیدن کارت وای‌فای یا تداخل شبکه).",
        "روی Pi بزنید: sudo iw dev wlan0 set power_save off و روی وای‌فای 5GHz بمانید.",
    ),
    (
        (
            "could not connect to server",
            "connection refused",
            "could not open resource for reading and writing",
        ),
        CameraErrorCode.MEDIAMTX_UNREACHABLE,
        "اتصال به سرور MediaMTX روی لپ‌تاپ (پورت 8554) برقرار نشد.",
        (
            "روشن بودن MediaMTX روی لپ‌تاپ و باز بودن TCP 8554 "
            "در فایروال ویندوز را چک کنید."
        ),
    ),
    (
        ("no element", "erroneous pipeline"),
        CameraErrorCode.MISSING_GST_ELEMENT,
        "یکی از پلاگین‌های GStreamer روی رزبری‌پای نصب نیست.",
        "روی Pi نصب کنید: sudo apt install gstreamer1.0-plugins-ugly gstreamer1.0-rtsp",
    ),
    (
        ("v4l2h264enc", "not-negotiated"),
        CameraErrorCode.ENCODER_FAILURE,
        "انکودر سخت‌افزاری کپس تصویر را نپذیرفت.",
        "نوع انکودر را در پنل تنظیمات کیفیت روی software_x264 بگذارید.",
    ),
)


def _video_sort_key(sysfs_dir: Path) -> int:
    match = re.search(r"(\d+)$", sysfs_dir.name)
    return int(match.group(1)) if match else 9999


def _read_sysfs_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _read_usb_speed_mbps(sysfs_video_dir: Path) -> int | None:
    device_link = sysfs_video_dir / "device"
    try:
        cursor = device_link.resolve()
    except OSError:
        return None
    for _ in range(MAX_SYSFS_PARENT_HOPS):
        speed_text = _read_sysfs_text(cursor / "speed")
        if speed_text is not None and speed_text.isdigit():
            return int(speed_text)
        if cursor.parent == cursor:
            break
        cursor = cursor.parent
    return None


def _is_valid_uvc_capture_entry(name_text: str, index_value: int) -> bool:
    if index_value != PRIMARY_CAPTURE_NODE_INDEX:
        return False
    lowered = name_text.lower()
    return not any(ignored in lowered for ignored in IGNORED_V4L2_DRIVER_KEYWORDS)


def list_uvc_capture_devices(
    sysfs_root: Path = DEFAULT_SYSFS_V4L_ROOT,
    dev_root: Path = DEFAULT_DEV_ROOT,
) -> tuple[DiscoveredCameraDevice, ...]:
    """Enumerate valid primary USB/UVC capture devices from Linux sysfs."""
    if not sysfs_root.is_dir():
        return ()
    found: list[DiscoveredCameraDevice] = []
    for entry in sorted(sysfs_root.glob("video*"), key=_video_sort_key):
        name_text = _read_sysfs_text(entry / "name") or ""
        raw_index = _read_sysfs_text(entry / "index")
        index_value = int(raw_index) if raw_index and raw_index.isdigit() else 0
        dev_node = dev_root / entry.name
        if not name_text or not dev_node.exists():
            continue
        if not _is_valid_uvc_capture_entry(name_text, index_value):
            continue
        found.append(
            DiscoveredCameraDevice(
                device_path=str(dev_node),
                card_name=name_text,
                usb_speed_mbps=_read_usb_speed_mbps(entry),
            )
        )
    return tuple(found)


def _select_preferred_camera(
    candidates: tuple[DiscoveredCameraDevice, ...],
) -> DiscoveredCameraDevice | None:
    for item in candidates:
        if "arducam" in item.card_name.lower():
            return item
    return candidates[0] if candidates else None


def resolve_camera_device(
    requested_device: str = AUTO_CAMERA_DEVICE,
    sysfs_root: Path = DEFAULT_SYSFS_V4L_ROOT,
    dev_root: Path = DEFAULT_DEV_ROOT,
) -> tuple[DiscoveredCameraDevice | None, CameraDiagnostic | None]:
    """Resolve ``auto`` or validate an explicit ``/dev/videoN`` capture device."""
    candidates = list_uvc_capture_devices(sysfs_root=sysfs_root, dev_root=dev_root)
    cleaned = requested_device.strip()
    if not cleaned or cleaned.lower() == AUTO_CAMERA_DEVICE:
        chosen = _select_preferred_camera(candidates)
        if chosen is not None:
            return chosen, None
        return None, CameraDiagnostic(
            code=CameraErrorCode.CAMERA_NOT_FOUND,
            title_fa="هیچ دوربین USB قابلی روی رزبری‌پای شناسایی نشد.",
            fix_fa=(
                "اتصال کابل دوربین Arducam به پورت آبی USB 3.0 و برق Pi را بررسی کنید."
            ),
        )
    for item in candidates:
        if item.device_path == cleaned:
            return item, None
    return _diagnose_explicit_device_mismatch(cleaned, candidates, sysfs_root)


def _diagnose_explicit_device_mismatch(
    requested_path: str,
    candidates: tuple[DiscoveredCameraDevice, ...],
    sysfs_root: Path,
) -> tuple[DiscoveredCameraDevice | None, CameraDiagnostic | None]:
    hint_node = _select_preferred_camera(candidates)
    hint_suffix = (
        f" (دوربین اصلی روی {hint_node.device_path} پیدا شد — --device auto بگذارید)"
        if hint_node is not None
        else ""
    )
    node_name = Path(requested_path).name
    sysfs_entry = sysfs_root / node_name
    if sysfs_root.is_dir() and sysfs_entry.is_dir():
        return None, CameraDiagnostic(
            code=CameraErrorCode.WRONG_VIDEO_NODE,
            title_fa=(
                f"گره {requested_path} گره تصویربرداری اصلی USB نیست.{hint_suffix}"
            ),
            fix_fa="پارامتر --device auto بدهید تا گره صحیح خودکار انتخاب شود.",
        )
    if not Path(requested_path).exists():
        return None, CameraDiagnostic(
            code=CameraErrorCode.CAMERA_NOT_FOUND,
            title_fa=f"فایل دستگاه {requested_path} وجود ندارد.{hint_suffix}",
            fix_fa="کابل USB دوربین را چک کنید یا --device auto بگذارید.",
        )
    return DiscoveredCameraDevice(device_path=requested_path, card_name=node_name), None


def probe_mediamtx_tcp(
    endpoint: RtspPublishEndpoint,
    timeout_s: float = TCP_PROBE_TIMEOUT_S,
) -> CameraDiagnostic | None:
    """Verify TCP reachability of MediaMTX RTSP listener before launching GStreamer."""
    target = f"{endpoint.host}:{endpoint.port}"
    try:
        with contextlib.closing(
            socket.create_connection((endpoint.host, endpoint.port), timeout=timeout_s)
        ):
            return None
    except ConnectionRefusedError:
        return CameraDiagnostic(
            code=CameraErrorCode.MEDIAMTX_UNREACHABLE,
            title_fa=f"برنامه MediaMTX روی لپ‌تاپ ({target}) روشن نیست.",
            fix_fa="در ترمینال لپ‌تاپ ابتدا MediaMTX را اجرا کنید (پورت 8554).",
            raw_detail="ConnectionRefusedError",
        )
    except OSError as exc:
        return CameraDiagnostic(
            code=CameraErrorCode.MEDIAMTX_UNREACHABLE,
            title_fa=f"پورت RTSP لپ‌تاپ ({target}) از روی شبکه در دسترس نیست.",
            fix_fa=(
                "باز بودن پورت TCP 8554 در فایروال ویندوز، صحت IP لپ‌تاپ "
                "و اتصال هر دو سیستم به یک وای‌فای 5GHz را بررسی کنید."
            ),
            raw_detail=str(exc)[:MAX_RAW_ERROR_CHARS],
        )


def classify_gstreamer_output(
    output_lines: tuple[str, ...],
    exit_code: int,
) -> CameraDiagnostic:
    """Translate raw GStreamer failure output into a clear Persian root-cause."""
    joined_lower = "\n".join(output_lines).lower()
    tail_excerpt = _extract_meaningful_tail(output_lines)
    for keywords, code, title_fa, fix_fa in GST_ERROR_RULES:
        if any(token in joined_lower for token in keywords):
            return CameraDiagnostic(
                code=code,
                title_fa=title_fa,
                fix_fa=fix_fa,
                raw_detail=tail_excerpt,
            )
    return CameraDiagnostic(
        code=CameraErrorCode.PIPELINE_CRASHED,
        title_fa=f"پایپ‌لاین ویدیویی GStreamer متوقف شد (کد خروج: {exit_code}).",
        fix_fa="پیام فنی زیر و اتصال دوربین و MediaMTX را بررسی کنید.",
        raw_detail=tail_excerpt,
    )


def _extract_meaningful_tail(output_lines: tuple[str, ...]) -> str:
    cleaned = [line.strip() for line in output_lines if line.strip()]
    for line in reversed(cleaned):
        if "error:" in line.lower() or "warn" in line.lower():
            return line[:MAX_RAW_ERROR_CHARS]
    return cleaned[-1][:MAX_RAW_ERROR_CHARS] if cleaned else ""

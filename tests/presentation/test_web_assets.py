"""Tests verifying local web assets, offline-only policy, and zero IPs."""

import re
from pathlib import Path

import pytest

WEB_ROOT: Path = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "real_time_cam"
    / "presentation"
    / "web"
)

EXPECTED_WEB_FILES: tuple[str, ...] = (
    "index.html",
    "styles/main.css",
    "js/constants.js",
    "js/whep-client.js",
    "js/ui-view.js",
    "js/rotation.js",
<<<<<<< HEAD
    "js/camera-control.js",
=======
>>>>>>> d4eeaededba28d48d307ee72405267c4c6fccfdd
    "js/app.js",
    "js/hud.js",
    "js/telemetry-client.js",
    "js/telemetry-view.js",
    "js/params-view.js",
    "js/fc-logs-client.js",
    "js/fc-logs-view.js",
)

EXTERNAL_URL_PATTERN: re.Pattern[str] = re.compile(r"https?://[a-zA-Z0-9]")
HARDCODED_LAN_IP_PATTERN: re.Pattern[str] = re.compile(
    r"\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b"
)


@pytest.mark.parametrize("relative_path", EXPECTED_WEB_FILES)
def test_web_asset_exists_and_has_no_cdn_or_hardcoded_lan_ip(
    relative_path: str,
) -> None:
    """Verify every web asset exists locally with zero CDN URLs or hardcoded IPs."""
    asset_path = WEB_ROOT / relative_path
    assert asset_path.is_file()

    content = asset_path.read_text(encoding="utf-8")
    assert len(content.strip()) > 0
    assert EXTERNAL_URL_PATTERN.search(content) is None
    assert HARDCODED_LAN_IP_PATTERN.search(content) is None


def test_index_html_declares_english_ltr_video_and_es_module_entry() -> None:
    """Verify index.html wires English LTR attributes, muted live video, and app.js."""
    html_text = (WEB_ROOT / "index.html").read_text(encoding="utf-8")

    assert 'lang="en"' in html_text
    assert 'dir="ltr"' in html_text
    assert 'id="live-video"' in html_text
    assert 'type="module" src="./js/app.js"' in html_text
    assert "Reboot FC" not in html_text
    assert 'id="tm-silence-buzzer-btn"' in html_text
    assert 'id="tm-compass-reset-btn"' in html_text
    assert 'id="tm-edit-btn"' in html_text


def test_index_html_declares_every_telemetry_element_wired_by_app_js() -> None:
    """Verify each element ID requested by app.js exists in index.html."""
    html_text = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
    app_js_text = (WEB_ROOT / "js" / "app.js").read_text(encoding="utf-8")

    required_ids = re.findall(r'requireElement\("([a-z0-9-]+)"\)', app_js_text)

    assert "telemetry-panel" in required_ids
    for element_id in required_ids:
        assert f'id="{element_id}"' in html_text

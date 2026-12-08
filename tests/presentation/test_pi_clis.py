"""Unit tests for Raspberry Pi benchmark and RTSP push CLI entrypoints."""

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from real_time_cam.domain.entities import EncoderBenchmarkResult, EncoderKind
from real_time_cam.infrastructure.network.lan_discovery import DiscoveredGcsEndpoint
from real_time_cam.presentation.pi_agent import agent_cli, benchmark_cli, push_cli


def test_push_cli_dry_run_prints_pipeline_without_spawning(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify --dry-run validates inputs and prints the shell command without exec."""
    exit_code = push_cli.main(
        [
            "--mediamtx-host",
            "192.168.50.10",
            "--resolution",
            "1920x1200",
            "--fps-hz",
            "30",
            "--bitrate-kbps",
            "3500",
            "--encoder",
            "software_x264",
            "--dry-run",
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "rtsp://192.168.50.10:8554/cam" in captured.out
    assert "width=1920,height=1200" in captured.out
    assert "bitrate=3500" in captured.out


def test_push_cli_invokes_subprocess_and_handles_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify push_cli delegates to subprocess.run and exits cleanly on Ctrl+C."""
    mock_run = MagicMock(
        return_value=subprocess.CompletedProcess(args=[], returncode=0)
    )
    monkeypatch.setattr(push_cli.subprocess, "run", mock_run)

    assert push_cli.main(["--mediamtx-host", "laptop.local"]) == 0
    mock_run.assert_called_once()

    monkeypatch.setattr(
        push_cli.subprocess,
        "run",
        MagicMock(side_effect=KeyboardInterrupt),
    )
    assert push_cli.main(["--mediamtx-host", "laptop.local"]) == 0


def test_benchmark_cli_writes_markdown_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify benchmark_cli runs matrix and writes Markdown report file."""
    fake_results = (
        EncoderBenchmarkResult(
            resolution_label="960x600",
            encoder_kind=EncoderKind.SOFTWARE_X264,
            is_stable=True,
            mean_cpu_percent=11.5,
            peak_temp_celsius=52.0,
            achieved_fps_hz=30.0,
            startup_latency_ms=420.0,
            note="OK",
        ),
    )

    async def fake_run_full_matrix(
        _self: object,
        options: object,
    ) -> tuple[EncoderBenchmarkResult, ...]:
        assert options is not None
        return fake_results

    monkeypatch.setattr(
        benchmark_cli.EncoderBenchmarkService,
        "run_full_matrix",
        fake_run_full_matrix,
    )
    report_path = tmp_path / "reports" / "pi4.md"
    exit_code = benchmark_cli.main(
        ["--device", "/dev/video1", "--duration-s", "1", "--output", str(report_path)]
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert report_path.exists()
    assert "960x600" in report_path.read_text(encoding="utf-8")
    assert "Recommended Default Encoder" in captured.out


def test_push_cli_prints_persian_diagnostic_on_gstreamer_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify non-zero gst-launch-1.0 exit prints root-cause Persian diagnostic."""
    mock_run = MagicMock(
        return_value=subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stderr="ERROR: Could not connect to server rtsp://laptop.local:8554/cam\n",
        )
    )
    monkeypatch.setattr(push_cli.subprocess, "run", mock_run)

    exit_code = push_cli.main(["--mediamtx-host", "laptop.local"])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "CAMERA DIAGNOSTIC" in captured.err
    assert "MediaMTX" in captured.err


def test_agent_cli_resolves_explicit_and_auto_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify agent_cli resolves explicit host, UDP broadcast, and fallback conf."""
    parser = agent_cli.build_agent_arg_parser()
    explicit_args = parser.parse_args(["--gcs-host", "10.0.0.42", "--gcs-port", "8080"])
    resolved = agent_cli.resolve_gcs_target(explicit_args)
    assert resolved == DiscoveredGcsEndpoint(
        host="10.0.0.42", http_port=8080, rtsp_port=8554
    )

    auto_args = parser.parse_args(["--gcs-host", "auto"])
    monkeypatch.setattr(
        agent_cli,
        "probe_gcs_via_udp_broadcast",
        lambda **_kw: None,
    )
    monkeypatch.setattr(
        agent_cli,
        "read_host_from_mavlink_router_conf",
        lambda: "172.20.10.2",
    )
    fallback = agent_cli.resolve_gcs_target(auto_args)
    assert fallback is not None
    assert fallback.host == "172.20.10.2"

    supervisor = agent_cli.create_default_supervisor("auto")
    assert supervisor.sample_report() is not None

    monkeypatch.setattr(
        agent_cli,
        "run_agent_forever",
        MagicMock(side_effect=KeyboardInterrupt),
    )
    assert agent_cli.main(["--gcs-host", "laptop.local"]) == 0

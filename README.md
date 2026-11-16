# XeroxUAV Real-Time Camera Configurator (`real-time-cam`)

Web-based, sub-second latency camera streaming and live configuration module for the **XeroxUAV** Ground Control Station (`Raspberry Pi 4` → `MediaMTX` → `Browser` via `WebRTC/WHEP`, controlled over `FastAPI` + `WebSocket`).

> **Safety First (The Golden Propeller Rule):** Propellers must remain physically **REMOVED** during all bench setup, software debugging, and laboratory testing.

## Documentation & Step-by-Step Persian Tutorial

- [Project Overview & Architecture (Persian)](docs/00-overview.md)
- [Step 00 — Repository Skeleton & Quality Toolchain (Persian)](docs/steps/00-repo-skeleton.md)
- [Step 01 — MediaMTX on the Laptop & First WebRTC Stream (Persian)](docs/steps/01-mediamtx-laptop.md)
- [Step 02 — Real Pi Camera, Encoder Benchmark & RTSP Push (Persian)](docs/steps/02-pi-camera-and-benchmark.md)
- [Step 03 — Custom WHEP Web Player & WebRTC Handshake (Persian)](docs/steps/03-own-whep-webpage.md)
- [Step 04 — Live FC Telemetry Panel over MAVLink (Persian)](docs/steps/04-mavlink-telemetry.md)

## Run the Ground Station

```bash
uv run xerox-gcs --demo                          # synthetic telemetry, no hardware
uv run xerox-gcs --mavlink udpin:0.0.0.0:14550   # real FC through mavlink-router
```

Then open `http://127.0.0.1:8080`. The backend is read-only: it never transmits MAVLink.

## Quick Developer Checks

```bash
uv sync
uv run ruff format --check .
uv run ruff check .
uv run ty check
uv run pytest
```

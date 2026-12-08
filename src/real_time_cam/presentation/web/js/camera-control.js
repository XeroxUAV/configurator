// @ts-check
/**
 * On-demand Raspberry Pi camera quality controller, live Pi-Agent health strip,
 * root-cause diagnostic banner, and automatic WHEP reconnect coordinator.
 */

const RECONNECT_DELAY_MS = 2000;
const STREAM_READY_SETTLE_MS = 250;

/** @type {Readonly<Record<string, { resolution: string, fps_hz: number, bitrate_kbps: number, encoder_kind: string, rtsp_transport: string }>>} */
const QUALITY_PRESETS = Object.freeze({
  eco: {
    resolution: "960x600",
    fps_hz: 15,
    bitrate_kbps: 900,
    encoder_kind: "software_x264",
    rtsp_transport: "udp",
  },
  balanced: {
    resolution: "960x600",
    fps_hz: 30,
    bitrate_kbps: 2000,
    encoder_kind: "software_x264",
    rtsp_transport: "udp",
  },
  hd: {
    resolution: "1920x1200",
    fps_hz: 30,
    bitrate_kbps: 4000,
    encoder_kind: "software_x264",
    rtsp_transport: "udp",
  },
});

/** @type {Readonly<Record<string, { label: string, badgeState: string }>>} */
const STREAM_STATE_META = Object.freeze({
  agent_offline: { label: "Pi Agent · Offline", badgeState: "idle" },
  standby: { label: "Pi Cam · Standby (0% enc)", badgeState: "idle" },
  starting: { label: "Pi Cam · Starting…", badgeState: "connecting" },
  streaming: { label: "Pi Cam · Streaming", badgeState: "live" },
  stopping: { label: "Pi Cam · Stopping…", badgeState: "connecting" },
  error: { label: "Pi Cam · Error", badgeState: "error" },
});

/**
 * Build the `/ws/camera` WebSocket URL from `window.location` without hardcoded hosts.
 *
 * @param {{ protocol: string, host: string }} pageLocation
 * @returns {string}
 */
export function buildCameraWsUrl(pageLocation) {
  const wsScheme = pageLocation.protocol === "https:" ? "wss:" : "ws:";
  return `${wsScheme}//${pageLocation.host}/ws/camera`;
}

/**
 * @typedef {Object} CameraDiagnosticPayload
 * @property {string} code
 * @property {string} title_fa
 * @property {string} fix_fa
 * @property {string} raw_detail
 *
 * @typedef {Object} CameraConfigPayload
 * @property {string} resolution
 * @property {number} fps_hz
 * @property {number} bitrate_kbps
 * @property {string} encoder_kind
 * @property {string} [rtsp_transport]
 *
 * @typedef {Object} CameraStatusPayload
 * @property {boolean} agent_online
 * @property {number} viewer_count
 * @property {boolean} operator_wants_stream
 * @property {boolean} should_stream
 * @property {string} stream_state
 * @property {CameraConfigPayload} config
 * @property {string | null} device_path
 * @property {string | null} camera_name
 * @property {number | null} usb_speed_mbps
 * @property {number | null} cpu_percent
 * @property {number | null} cpu_temp_celsius
 * @property {number | null} [pi_rtt_ms]
 * @property {string | null} usb_warning
 * @property {CameraDiagnosticPayload | null} diagnostic
 *
 * @typedef {Object} CameraControlElements
 * @property {HTMLButtonElement} qualityToggleBtnEl
 * @property {HTMLElement} qualityBtnSummaryEl
 * @property {HTMLElement} qualityPanelEl
 * @property {HTMLButtonElement} presetEcoBtnEl
 * @property {HTMLButtonElement} presetBalancedBtnEl
 * @property {HTMLButtonElement} presetHdBtnEl
 * @property {HTMLSelectElement} resolutionSelectEl
 * @property {HTMLSelectElement} fpsSelectEl
 * @property {HTMLInputElement} bitrateInputEl
 * @property {HTMLSelectElement} encoderSelectEl
 * @property {HTMLSelectElement} transportSelectEl
 * @property {HTMLButtonElement} applyBtnEl
 * @property {HTMLElement} agentBadgeEl
 * @property {HTMLElement} deviceLabelEl
 * @property {HTMLElement} piMetricsEl
 * @property {HTMLElement} diagnosticBoxEl
 * @property {HTMLElement} diagnosticTitleEl
 * @property {HTMLElement} diagnosticFixEl
 * @property {HTMLElement} diagnosticRawEl
 */

export class CameraQualityController {
  /**
   * @param {CameraControlElements} elements
   * @param {{ protocol: string, host: string }} pageLocation
   * @param {() => void} onStreamReady
   */
  constructor(elements, pageLocation, onStreamReady) {
    /** @private */
    this._el = elements;
    /** @private */
    this._wsUrl = buildCameraWsUrl(pageLocation);
    /** @private */
    this._onStreamReady = onStreamReady;
    /** @private @type {WebSocket | null} */
    this._socket = null;
    /** @private */
    this._stopped = false;
    /** @private @type {number | null} */
    this._reconnectTimer = null;
    /** @private @type {number | null} */
    this._settleTimer = null;
    /** @private */
    this._isEditorOpen = false;
    /** @private */
    this._isApplying = false;
    /** @private */
    this._lastStreamState = "agent_offline";
    /** @private */
    this._pendingQualityReconnect = false;
    /** @private */
    this._hasSyncedFormOnce = false;
    /** @private @type {number | null} */
    this._latestPiRttMs = null;
    /** @private */
    this._activeFpsHz = 30;

    this._bindDomEvents();
  }

  /**
   * Return latest measured Raspberry Pi <-> Laptop Wi-Fi RTT in ms, if available.
   *
   * @returns {number | null}
   */
  getLatestPiRttMs() {
    return this._latestPiRttMs;
  }

  /**
   * Return currently configured camera frame rate in Hz.
   *
   * @returns {number}
   */
  getActiveFpsHz() {
    return this._activeFpsHz;
  }

  /**
   * Open the `/ws/camera` control & health socket (registers this tab as an active viewer).
   */
  start() {
    this._stopped = false;
    this._openSocket();
  }

  /**
   * Close the `/ws/camera` socket cleanly on page unload.
   */
  stop() {
    this._stopped = true;
    if (this._reconnectTimer !== null) {
      globalThis.clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    if (this._settleTimer !== null) {
      globalThis.clearTimeout(this._settleTimer);
      this._settleTimer = null;
    }
    if (this._socket !== null) {
      this._socket.close();
      this._socket = null;
    }
  }

  /**
   * Notify backend whether the operator wants the Pi camera actively streaming.
   *
   * @param {boolean} wantStream
   * @returns {Promise<void>}
   */
  async setStreamDemand(wantStream) {
    try {
      const response = await globalThis.fetch("./api/camera/demand", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ want_stream: wantStream }),
      });
      if (response.ok) {
        /** @type {CameraStatusPayload} */
        const payload = await response.json();
        this._renderStatus(payload);
      }
    } catch {
      // Socket reconnect will resynchronize state automatically.
    }
  }

  /** @private */
  _bindDomEvents() {
    this._el.qualityToggleBtnEl.addEventListener("click", () => {
      this._isEditorOpen = !this._isEditorOpen;
      this._el.qualityPanelEl.hidden = !this._isEditorOpen;
      this._el.qualityToggleBtnEl.dataset.active = String(this._isEditorOpen);
      this._el.qualityToggleBtnEl.setAttribute(
        "aria-expanded",
        String(this._isEditorOpen),
      );
    });
    this._el.presetEcoBtnEl.addEventListener("click", () => {
      this._fillForm(QUALITY_PRESETS.eco);
      void this._submitConfig();
    });
    this._el.presetBalancedBtnEl.addEventListener("click", () => {
      this._fillForm(QUALITY_PRESETS.balanced);
      void this._submitConfig();
    });
    this._el.presetHdBtnEl.addEventListener("click", () => {
      this._fillForm(QUALITY_PRESETS.hd);
      void this._submitConfig();
    });
    this._el.applyBtnEl.addEventListener("click", () => {
      void this._submitConfig();
    });
  }

  /** @private */
  _openSocket() {
    if (this._stopped) {
      return;
    }
    const ws = new WebSocket(this._wsUrl);
    this._socket = ws;

    ws.addEventListener("message", (event) => {
      try {
        /** @type {CameraStatusPayload} */
        const payload = JSON.parse(String(event.data));
        this._renderStatus(payload);
      } catch {
        // Ignore malformed frames.
      }
    });

    ws.addEventListener("close", () => {
      if (this._socket === ws) {
        this._socket = null;
      }
      if (!this._stopped) {
        this._reconnectTimer = globalThis.setTimeout(() => {
          this._openSocket();
        }, RECONNECT_DELAY_MS);
      }
    });
  }

  /**
   * @private
   * @param {CameraConfigPayload} cfg
   */
  _fillForm(cfg) {
    this._el.resolutionSelectEl.value = cfg.resolution;
    this._el.fpsSelectEl.value = String(cfg.fps_hz);
    this._el.bitrateInputEl.value = String(cfg.bitrate_kbps);
    this._el.encoderSelectEl.value = cfg.encoder_kind;
    this._el.transportSelectEl.value = cfg.rtsp_transport ?? "udp";
  }

  /** @private */
  async _submitConfig() {
    if (this._isApplying) {
      return;
    }
    const bitrateKbps = Number(this._el.bitrateInputEl.value);
    const fpsHz = Number(this._el.fpsSelectEl.value);
    if (!Number.isFinite(bitrateKbps) || !Number.isFinite(fpsHz)) {
      return;
    }
    this._isApplying = true;
    this._pendingQualityReconnect = true;
    this._el.applyBtnEl.disabled = true;
    try {
      const response = await globalThis.fetch("./api/camera/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          resolution: this._el.resolutionSelectEl.value,
          fps_hz: fpsHz,
          bitrate_kbps: Math.round(bitrateKbps),
          encoder_kind: this._el.encoderSelectEl.value,
          rtsp_transport: this._el.transportSelectEl.value,
        }),
      });
      if (response.ok) {
        /** @type {CameraStatusPayload} */
        const payload = await response.json();
        this._hasSyncedFormOnce = true;
        this._renderStatus(payload);
      }
    } finally {
      this._isApplying = false;
      this._el.applyBtnEl.disabled = false;
    }
  }

  /**
   * @private
   * @param {CameraStatusPayload} status
   */
  _renderStatus(status) {
    this._latestPiRttMs =
      typeof status.pi_rtt_ms === "number" ? status.pi_rtt_ms : null;
    this._activeFpsHz = status.config.fps_hz || 30;

    const meta =
      STREAM_STATE_META[status.stream_state] ?? STREAM_STATE_META.agent_offline;
    this._el.agentBadgeEl.textContent = meta.label;
    this._el.agentBadgeEl.dataset.state = meta.badgeState;

    const shortRes = status.config.resolution.replace("x", "×");
    const protoTag = (status.config.rtsp_transport ?? "udp").toUpperCase();
    this._el.qualityBtnSummaryEl.textContent =
      `${shortRes} · ${status.config.fps_hz}fps · ${protoTag}`;

    if (!this._hasSyncedFormOnce && !this._isEditorOpen) {
      this._fillForm(status.config);
      this._hasSyncedFormOnce = true;
    }

    this._renderDeviceAndMetrics(status);
    this._renderDiagnosticBanner(status);
    this._checkAutoWhepTrigger(status);
  }

  /**
   * @private
   * @param {CameraStatusPayload} status
   */
  _renderDeviceAndMetrics(status) {
    if (status.device_path) {
      const usbTag = status.usb_speed_mbps
        ? ` · USB ${status.usb_speed_mbps >= 5000 ? "3.0" : "2.0"}`
        : "";
      const camLabel = status.camera_name
        ? `${status.device_path} (${status.camera_name}${usbTag})`
        : status.device_path;
      this._el.deviceLabelEl.textContent = camLabel;
    } else {
      this._el.deviceLabelEl.textContent = status.agent_online
        ? "Probing V4L2 camera…"
        : "Run xerox-cam-agent on Pi for zero-SSH auto video";
    }

    const cpuPart =
      status.cpu_percent !== null
        ? `Pi CPU ${status.cpu_percent.toFixed(1)}%`
        : "Pi CPU —";
    const tempPart =
      status.cpu_temp_celsius !== null
        ? `${status.cpu_temp_celsius.toFixed(1)}°C`
        : "—°C";
    const rttPart =
      this._latestPiRttMs !== null
        ? ` · Wi-Fi RTT ${this._latestPiRttMs.toFixed(0)} ms`
        : "";
    const ratePart = `${status.config.bitrate_kbps} kbps`;
    this._el.piMetricsEl.textContent = `${cpuPart} · ${tempPart}${rttPart} · ${ratePart}`;
  }

  /**
   * @private
   * @param {CameraStatusPayload} status
   */
  _renderDiagnosticBanner(status) {
    if (status.diagnostic) {
      this._el.diagnosticBoxEl.hidden = false;
      this._el.diagnosticBoxEl.dataset.tone = "error";
      this._el.diagnosticTitleEl.textContent = status.diagnostic.title_fa;
      this._el.diagnosticFixEl.textContent = status.diagnostic.fix_fa;
      this._el.diagnosticRawEl.textContent = status.diagnostic.raw_detail || "";
      this._el.diagnosticRawEl.hidden = !status.diagnostic.raw_detail;
      return;
    }
    if (status.usb_warning) {
      this._el.diagnosticBoxEl.hidden = false;
      this._el.diagnosticBoxEl.dataset.tone = "warning";
      this._el.diagnosticTitleEl.textContent = status.usb_warning;
      this._el.diagnosticFixEl.textContent =
        "پورت‌های آبی‌رنگ رزبری‌پای ۴، درگاه‌های پرسرعت USB 3.0 (5000 Mbps) هستند.";
      this._el.diagnosticRawEl.hidden = true;
      return;
    }
    this._el.diagnosticBoxEl.hidden = true;
  }

  /**
   * Automatically negotiate/re-negotiate WHEP once the Pi RTSP stream turns live.
   *
   * @private
   * @param {CameraStatusPayload} status
   */
  _checkAutoWhepTrigger(status) {
    const prev = this._lastStreamState;
    this._lastStreamState = status.stream_state;
    const becameStreaming =
      status.stream_state === "streaming" &&
      (prev !== "streaming" || this._pendingQualityReconnect);
    if (!becameStreaming || !status.operator_wants_stream) {
      return;
    }
    this._pendingQualityReconnect = false;
    if (this._settleTimer !== null) {
      globalThis.clearTimeout(this._settleTimer);
    }
    this._settleTimer = globalThis.setTimeout(() => {
      this._onStreamReady();
    }, STREAM_READY_SETTLE_MS);
  }
}

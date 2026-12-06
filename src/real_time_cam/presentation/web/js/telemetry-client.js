// @ts-check
/**
 * WebSocket client for the backend telemetry stream (`/ws/telemetry`).
 * Reconnects by itself with exponential backoff; knows nothing about the DOM.
 */

export const TELEMETRY_WS_PATH = "/ws/telemetry";
export const SUPPORTED_SCHEMA_VERSION = 1;
export const RECONNECT_INITIAL_DELAY_MS = 500;
export const RECONNECT_MAX_DELAY_MS = 5000;
const RECONNECT_BACKOFF_FACTOR = 2;

/**
 * @typedef {Object} VehicleDto
 * @property {boolean} is_armed
 * @property {string} flight_mode_name
 * @property {string | null} [system_status_name]
 * @property {number | null} battery_voltage_v
 * @property {number | null} [battery_current_a]
 * @property {number | null} [battery_power_w]
 * @property {number | null} [battery_consumed_mah]
 * @property {number | null} battery_remaining_percent
 * @property {number | null} [cpu_load_percent]
 * @property {number | null} roll_rad
 * @property {number | null} pitch_rad
 * @property {number | null} yaw_rad
 * @property {number | null} [roll_speed_radps]
 * @property {number | null} [pitch_speed_radps]
 * @property {number | null} [yaw_speed_radps]
 * @property {number | null} latitude_deg
 * @property {number | null} longitude_deg
 * @property {number | null} relative_altitude_m
 * @property {number | null} [amsl_altitude_m]
 * @property {number | null} ground_speed_mps
 * @property {number | null} [airspeed_mps]
 * @property {number | null} [climb_rate_mps]
 * @property {number | null} [throttle_percent]
 * @property {number | null} [gps_fix_type]
 * @property {number | null} [gps_satellites]
 * @property {number | null} [gps_hdop]
 * @property {number | null} [home_distance_m]
 * @property {number | null} [wp_distance_m]
 * @property {number | null} [alt_error_m]
 * @property {number | null} [rc_rssi_percent]
 * @property {number | null} [vibe_x_mps2]
 * @property {number | null} [vibe_y_mps2]
 * @property {number | null} [vibe_z_mps2]
 * @property {number | null} [vibe_clipping_count]
 */

/**
 * @typedef {Object} TelemetryFrame
 * @property {number} schema_version
 * @property {"disconnected" | "online" | "stale"} link_state
 * @property {number | null} data_age_s
 * @property {number} packet_loss_percent
 * @property {VehicleDto | null} vehicle
 */

/**
 * @typedef {Object} TelemetryClientOptions
 * @property {string} url Full `ws://` or `wss://` URL of the telemetry socket.
 * @property {(frame: TelemetryFrame) => void} onFrame
 * @property {() => void} onBackendDown Called whenever the socket is not open.
 * @property {(url: string) => WebSocket} [createSocket] Injectable for tests.
 */

/**
 * Build the telemetry WebSocket URL on the same host that served the page.
 *
 * @param {{ host: string, protocol: string }} pageLocation
 * @returns {string}
 */
export function buildTelemetryWsUrl(pageLocation) {
  const scheme = pageLocation.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${pageLocation.host}${TELEMETRY_WS_PATH}`;
}

/**
 * Compute the next reconnect delay, doubling up to the maximum.
 *
 * @param {number} currentDelayMs
 * @returns {number}
 */
export function computeNextReconnectDelayMs(currentDelayMs) {
  return Math.min(currentDelayMs * RECONNECT_BACKOFF_FACTOR, RECONNECT_MAX_DELAY_MS);
}

export class TelemetryClient {
  /**
   * @param {TelemetryClientOptions} options
   */
  constructor(options) {
    /** @private */
    this._options = options;
    /** @private */
    this._createSocket = options.createSocket ?? ((url) => new WebSocket(url));
    /** @private @type {WebSocket | null} */
    this._socket = null;
    /** @private */
    this._reconnectDelayMs = RECONNECT_INITIAL_DELAY_MS;
    /** @private @type {ReturnType<typeof setTimeout> | null} */
    this._reconnectTimer = null;
    /** @private */
    this._isStopped = true;
  }

  /** Open the socket and keep it open until `stop()` is called. */
  start() {
    this._isStopped = false;
    this._openSocket();
  }

  /** Close the socket and cancel any pending reconnect. */
  stop() {
    this._isStopped = true;
    if (this._reconnectTimer !== null) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    if (this._socket) {
      this._socket.close();
      this._socket = null;
    }
  }

  /** @private */
  _openSocket() {
    const socket = this._createSocket(this._options.url);
    this._socket = socket;
    socket.addEventListener("open", () => {
      this._reconnectDelayMs = RECONNECT_INITIAL_DELAY_MS;
    });
    socket.addEventListener("message", (event) => {
      this._handleMessage(String(event.data));
    });
    socket.addEventListener("close", () => {
      this._handleClose();
    });
  }

  /**
   * @private
   * @param {string} text
   */
  _handleMessage(text) {
    /** @type {TelemetryFrame} */
    const frame = JSON.parse(text);
    if (frame.schema_version !== SUPPORTED_SCHEMA_VERSION) {
      return;
    }
    this._options.onFrame(frame);
  }

  /** @private */
  _handleClose() {
    this._socket = null;
    this._options.onBackendDown();
    if (this._isStopped) {
      return;
    }
    // Backoff keeps a dead backend from being hammered ten times a second.
    this._reconnectTimer = setTimeout(() => {
      this._openSocket();
    }, this._reconnectDelayMs);
    this._reconnectDelayMs = computeNextReconnectDelayMs(this._reconnectDelayMs);
  }
}

// @ts-check
/**
 * Real-time WebSocket client for `/ws/logs` with sequence-aware resume.
 * Reconnects with exponential backoff and requests only entries newer than
 * `lastSeq` so transient Wi-Fi drops never duplicate or lose FC log lines.
 */

import {
  computeNextReconnectDelayMs,
  RECONNECT_INITIAL_DELAY_MS,
} from "./telemetry-client.js";

export const FC_LOGS_WS_PATH = "/ws/logs";

/**
 * @typedef {Object} FcLogItem
 * @property {number} seq
 * @property {string} timestamp_iso
 * @property {number} severity_code
 * @property {string} severity_label
 * @property {"autopilot" | "event"} source
 * @property {string} text
 *
 * @typedef {Object} FcLogsClientOptions
 * @property {{ host: string, protocol: string }} pageLocation
 * @property {(entries: FcLogItem[]) => void} onEntries
 * @property {(connected: boolean) => void} onConnectionChange
 */

/**
 * Build the `/ws/logs` WebSocket URL with `after_seq` cursor.
 *
 * @param {{ host: string, protocol: string }} pageLocation
 * @param {number} afterSeq
 * @returns {string}
 */
export function buildFcLogsWsUrl(pageLocation, afterSeq) {
  const scheme = pageLocation.protocol === "https:" ? "wss:" : "ws:";
  return `${scheme}//${pageLocation.host}${FC_LOGS_WS_PATH}?after_seq=${afterSeq}`;
}

export class FcLogsClient {
  /**
   * @param {FcLogsClientOptions} options
   */
  constructor(options) {
    /** @private */
    this._options = options;
    /** @private @type {WebSocket | null} */
    this._socket = null;
    /** @private */
    this._lastSeq = 0;
    /** @private */
    this._reconnectDelayMs = RECONNECT_INITIAL_DELAY_MS;
    /** @private @type {ReturnType<typeof setTimeout> | null} */
    this._reconnectTimer = null;
    /** @private */
    this._isStopped = true;
  }

  /** Start streaming real-time FC logs. */
  start() {
    this._isStopped = false;
    this._openSocket();
  }

  /** Close the WebSocket and cancel reconnect timers. */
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
    const url = buildFcLogsWsUrl(this._options.pageLocation, this._lastSeq);
    const socket = new WebSocket(url);
    this._socket = socket;

    socket.addEventListener("open", () => {
      this._reconnectDelayMs = RECONNECT_INITIAL_DELAY_MS;
      this._options.onConnectionChange(true);
    });

    socket.addEventListener("message", (event) => {
      this._handleFrame(String(event.data));
    });

    socket.addEventListener("close", () => {
      this._handleClose();
    });
  }

  /**
   * @private
   * @param {string} rawJson
   */
  _handleFrame(rawJson) {
    const payload = JSON.parse(rawJson);
    if (payload.frame_type === "history" && Array.isArray(payload.entries)) {
      this._deliverBatch(payload.entries);
    } else if (payload.frame_type === "entry" && payload.entry) {
      this._deliverBatch([payload.entry]);
    }
  }

  /**
   * @private
   * @param {FcLogItem[]} batch
   */
  _deliverBatch(batch) {
    if (batch.length === 0) {
      return;
    }
    for (const item of batch) {
      if (item.seq > this._lastSeq) {
        this._lastSeq = item.seq;
      }
    }
    this._options.onEntries(batch);
  }

  /** @private */
  _handleClose() {
    this._socket = null;
    this._options.onConnectionChange(false);
    if (this._isStopped) {
      return;
    }
    this._reconnectTimer = setTimeout(() => {
      this._openSocket();
    }, this._reconnectDelayMs);
    this._reconnectDelayMs = computeNextReconnectDelayMs(
      this._reconnectDelayMs,
    );
  }
}

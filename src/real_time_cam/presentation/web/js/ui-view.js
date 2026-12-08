// @ts-check
/**
 * DOM view adapter for the Ground-Control video viewport and live latency pill.
 * Keeps all HTML element mutations isolated from WebRTC protocol logic.
 */

import { PlayerState, STATE_LABELS } from "./constants.js";

const GOOD_LATENCY_MAX_MS = 85;
const WARN_LATENCY_MAX_MS = 165;
const EMA_PREV_WEIGHT = 0.65;
const EMA_NEW_WEIGHT = 0.35;
const CAPTURE_ENCODE_FRAME_FRACTION = 0.65;
const DEFAULT_FPS_FALLBACK = 30;

/**
 * @typedef {Object} PlayerDomElements
 * @property {HTMLVideoElement} videoEl
 * @property {HTMLElement} videoStageEl
 * @property {HTMLElement} stateBadgeEl
 * @property {HTMLElement} latencyPillEl
 * @property {HTMLElement} resolutionPillEl
 * @property {HTMLElement} statusBannerEl
 * @property {HTMLInputElement} whepUrlInputEl
 * @property {HTMLButtonElement} connectBtnEl
 * @property {HTMLButtonElement} disconnectBtnEl
 * @property {HTMLButtonElement} fullscreenBtnEl
 */

export class PlayerUiView {
  /**
   * @param {PlayerDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
    /** @private @type {number | null} */
    this._smoothedLatencyMs = null;
  }

  /**
   * Update state badge, status banner, and control button availability.
   *
   * @param {string} state
   * @param {string} message
   */
  renderState(state, message) {
    const label = STATE_LABELS[state] ?? STATE_LABELS[PlayerState.IDLE];
    this._el.stateBadgeEl.textContent = label;
    this._el.stateBadgeEl.dataset.state = state;

    this._el.statusBannerEl.textContent = message;
    this._el.statusBannerEl.dataset.state = state;

    const isConnecting = state === PlayerState.CONNECTING;
    const isActive = isConnecting || state === PlayerState.LIVE;
    this._el.connectBtnEl.disabled = isConnecting;
    this._el.disconnectBtnEl.disabled = !isActive;

    if (state !== PlayerState.LIVE) {
      this._el.resolutionPillEl.textContent = "0 × 0 px";
      this.resetLatency();
    }
  }

  /**
   * Reset the HUD latency badge to idle (`— ms`).
   */
  resetLatency() {
    this._smoothedLatencyMs = null;
    this._el.latencyPillEl.textContent = "— ms";
    this._el.latencyPillEl.dataset.tier = "idle";
    this._el.latencyPillEl.title =
      "Real-time video latency (measured when WebRTC stream is active)";
  }

  /**
   * Render live end-to-end latency estimate and detailed stage tooltip.
   *
   * @param {{ rxProcessingMs: number, jitterBufferMs: number, decodeMs: number, webrtcRttMs: number, fps: number } | null} sample
   * @param {number | null} piRttMs
   * @param {number} configuredFpsHz
   */
  renderLatency(sample, piRttMs, configuredFpsHz) {
    if (!sample) {
      this.resetLatency();
      return;
    }
    const effectiveFps =
      sample.fps > 1 ? sample.fps : configuredFpsHz || DEFAULT_FPS_FALLBACK;
    const sensorEncodeMs = (1000 / effectiveFps) * CAPTURE_ENCODE_FRAME_FRACTION;
    const oneWayNetMs =
      piRttMs !== null ? piRttMs * 0.5 : sample.webrtcRttMs * 0.5;
    const rawTotalMs = sensorEncodeMs + oneWayNetMs + sample.rxProcessingMs;

    this._smoothedLatencyMs =
      this._smoothedLatencyMs === null
        ? rawTotalMs
        : this._smoothedLatencyMs * EMA_PREV_WEIGHT +
          rawTotalMs * EMA_NEW_WEIGHT;

    const roundedMs = Math.max(1, Math.round(this._smoothedLatencyMs));
    const tier =
      roundedMs <= GOOD_LATENCY_MAX_MS
        ? "good"
        : roundedMs <= WARN_LATENCY_MAX_MS
          ? "warn"
          : "high";

    this._el.latencyPillEl.textContent = `${roundedMs} ms`;
    this._el.latencyPillEl.dataset.tier = tier;
    this._el.latencyPillEl.title =
      `Live E2E ~${roundedMs} ms · WebRTC Buf+Dec: ${sample.rxProcessingMs.toFixed(1)} ms ` +
      `(JB ${sample.jitterBufferMs.toFixed(1)} ms, Dec ${sample.decodeMs.toFixed(1)} ms) · ` +
      `Net: ${oneWayNetMs.toFixed(1)} ms · Cam+Enc: ~${Math.round(sensorEncodeMs)} ms`;
  }

  /**
   * Attach incoming MediaStream to `<video>` and start zero-lag playback.
   *
   * @param {MediaStream} mediaStream
   */
  attachStream(mediaStream) {
    const videoEl = this._el.videoEl;
    videoEl.srcObject = mediaStream;
    videoEl.muted = true;
    videoEl.playsInline = true;
    videoEl.disableRemotePlayback = true;
    videoEl.play().catch(() => {
      this.renderState(
        PlayerState.ERROR,
        "The browser blocked autoplay. Press Connect to start playback.",
      );
    });
  }

  /**
   * Detach current stream from `<video>` when disconnecting.
   */
  clearVideo() {
    this._el.videoEl.srcObject = null;
    this._el.resolutionPillEl.textContent = "0 × 0 px";
    this.resetLatency();
  }

  /**
   * Display decoded frame dimensions (`WIDTH×HEIGHT px`) once metadata arrives.
   */
  refreshDecodedResolution() {
    const widthPx = this._el.videoEl.videoWidth;
    const heightPx = this._el.videoEl.videoHeight;
    if (widthPx > 0 && heightPx > 0) {
      this._el.resolutionPillEl.textContent = `${widthPx}×${heightPx} px`;
    }
  }

  /**
   * Toggle browser fullscreen mode on the video stage container.
   *
   * @returns {Promise<void>}
   */
  async toggleFullscreen() {
    if (document.fullscreenElement) {
      await document.exitFullscreen();
      return;
    }
    await this._el.videoStageEl.requestFullscreen();
  }
}

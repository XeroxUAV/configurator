// @ts-check
/**
 * Minimal, standards-compliant WebRTC-HTTP Egress Protocol (WHEP) player client.
 * Applies zero-playout-delay hints to eliminate browser jitter-buffer lag and
 * samples real-time WebRTC inbound video latency via RTCPeerConnection.getStats().
 */

import {
  HTTP_STATUS_FORBIDDEN,
  HTTP_STATUS_NOT_FOUND,
  HTTP_STATUS_UNAUTHORIZED,
  ICE_GATHER_TIMEOUT_MS,
  PlayerState,
} from "./constants.js";

const STATS_POLL_INTERVAL_MS = 500;
const MS_PER_SECOND = 1000;

/**
 * @typedef {Object} WebRtcLatencySample
 * @property {number} rxProcessingMs - Packet arrival to decoded frame delay in ms.
 * @property {number} jitterBufferMs - Browser jitter buffer hold delay in ms.
 * @property {number} decodeMs - Browser H.264 decoder time per frame in ms.
 * @property {number} webrtcRttMs - WebRTC ICE candidate-pair RTT in ms.
 * @property {number} fps - Decoded frames per second.
 *
 * @typedef {Object} WhepClientCallbacks
 * @property {(state: string, message: string) => void} onStateChange
 * @property {(stream: MediaStream) => void} onMediaStream
 * @property {(sample: WebRtcLatencySample | null) => void} [onLatencyStats]
 */

export class WhepHandshakeError extends Error {
  /**
   * @param {string} message - Operator-facing explanation.
   * @param {number | null} [httpStatus=null] - HTTP status code if available.
   */
  constructor(message, httpStatus = null) {
    super(message);
    this.name = "WhepHandshakeError";
    this.httpStatus = httpStatus;
  }
}

/**
 * Pin Chromium/WebRTC video receiver to zero target jitter/playout buffering.
 *
 * @param {RTCRtpReceiver | undefined} receiver
 * @param {MediaStreamTrack | undefined} track
 */
export function applyZeroLatencyReceiverHints(receiver, track) {
  if (receiver) {
    try {
      const extReceiver = /** @type {any} */ (receiver);
      if ("playoutDelayHint" in extReceiver) {
        extReceiver.playoutDelayHint = 0;
      }
      if ("jitterBufferTarget" in extReceiver) {
        extReceiver.jitterBufferTarget = 0;
      }
    } catch {
      // Ignore on browsers that restrict receiver hint mutation.
    }
  }
  if (track && "contentHint" in track) {
    try {
      track.contentHint = "motion";
    } catch {
      // Ignore read-only track hints.
    }
  }
}

/**
 * Wait until local ICE host candidates are gathered (fast on offline LAN).
 *
 * @param {RTCPeerConnection} peerConnection
 * @param {number} timeoutMs
 * @returns {Promise<void>}
 */
export function waitForIceGatheringComplete(
  peerConnection,
  timeoutMs = ICE_GATHER_TIMEOUT_MS,
) {
  if (peerConnection.iceGatheringState === "complete") {
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const timerId = globalThis.setTimeout(() => {
      peerConnection.removeEventListener("icegatheringstatechange", checkState);
      resolve();
    }, timeoutMs);

    function checkState() {
      if (peerConnection.iceGatheringState !== "complete") {
        return;
      }
      globalThis.clearTimeout(timerId);
      peerConnection.removeEventListener("icegatheringstatechange", checkState);
      resolve();
    }

    peerConnection.addEventListener("icegatheringstatechange", checkState);
  });
}

/**
 * Map HTTP WHEP status codes to clear operator messages.
 *
 * @param {number} status
 * @returns {string}
 */
export function describeHttpFailureFa(status) {
  if (status === HTTP_STATUS_NOT_FOUND) {
    return "The media relay is reachable but nothing is publishing on /cam yet — check the Pi push script.";
  }
  if (status === HTTP_STATUS_UNAUTHORIZED || status === HTTP_STATUS_FORBIDDEN) {
    return "The media relay refused this session (authorization error).";
  }
  return `Unexpected response from the media relay (HTTP ${status}).`;
}

/**
 * Resolve optional relative `Location` header into an absolute WHEP session URL.
 *
 * @param {string} whepEndpointUrl
 * @param {string | null} locationHeader
 * @returns {string | null}
 */
function resolveSessionUrl(whepEndpointUrl, locationHeader) {
  if (!locationHeader) {
    return null;
  }
  try {
    return new URL(locationHeader, whepEndpointUrl).toString();
  } catch {
    return null;
  }
}

export class WhepPlayerClient {
  /**
   * @param {WhepClientCallbacks} callbacks
   */
  constructor(callbacks) {
    /** @private */
    this._callbacks = callbacks;
    /** @private @type {RTCPeerConnection | null} */
    this._peerConnection = null;
    /** @private @type {string | null} */
    this._sessionResourceUrl = null;
    /** @private @type {number | null} */
    this._statsTimerId = null;
    /**
     * @private
     * @type {{ framesDecoded: number, emittedCount: number, jbDelayS: number, decodeTimeS: number, procDelayS: number } | null}
     */
    this._prevCounters = null;
  }

  /**
   * Negotiate a new WHEP receive-only video session with MediaMTX.
   *
   * @param {string} whepEndpointUrl
   * @returns {Promise<void>}
   */
  async connect(whepEndpointUrl) {
    await this.disconnect(false);
    this._callbacks.onStateChange(
      PlayerState.CONNECTING,
      "Negotiating WebRTC session with the media relay…",
    );

    const peerConnection = new RTCPeerConnection({ iceServers: [] });
    this._peerConnection = peerConnection;
    this._bindPeerEvents(peerConnection);
    const transceiver = peerConnection.addTransceiver("video", {
      direction: "recvonly",
    });
    applyZeroLatencyReceiverHints(transceiver.receiver, undefined);

    try {
      const answerSdp = await this._exchangeSdpWithWhep(
        peerConnection,
        whepEndpointUrl,
      );
      await peerConnection.setRemoteDescription({
        type: "answer",
        sdp: answerSdp,
      });
    } catch (err) {
      await this.disconnect(false);
      const failureText =
        err instanceof WhepHandshakeError
          ? err.message
          : "Cannot reach the media relay. Verify it is running and that the WHEP endpoint is correct.";
      this._callbacks.onStateChange(PlayerState.ERROR, failureText);
    }
  }

  /**
   * Close active RTCPeerConnection and release server WHEP session if known.
   *
   * @param {boolean} [shouldEmitIdle=true]
   * @returns {Promise<void>}
   */
  async disconnect(shouldEmitIdle = true) {
    this._stopStatsLoop();
    const sessionUrl = this._sessionResourceUrl;
    this._sessionResourceUrl = null;

    if (this._peerConnection !== null) {
      this._peerConnection.close();
      this._peerConnection = null;
    }
    if (sessionUrl !== null) {
      try {
        await globalThis.fetch(sessionUrl, { method: "DELETE" });
      } catch {
        // Ignore network errors while tearing down an old session.
      }
    }
    if (shouldEmitIdle) {
      this._callbacks.onStateChange(PlayerState.IDLE, "Stream stopped by operator.");
    }
  }

  /**
   * @private
   * @param {RTCPeerConnection} peerConnection
   * @param {string} whepEndpointUrl
   * @returns {Promise<string>}
   */
  async _exchangeSdpWithWhep(peerConnection, whepEndpointUrl) {
    const offer = await peerConnection.createOffer();
    await peerConnection.setLocalDescription(offer);
    await waitForIceGatheringComplete(peerConnection);

    const localDesc = peerConnection.localDescription;
    if (!localDesc || !localDesc.sdp) {
      throw new WhepHandshakeError("The browser failed to build a local SDP offer.");
    }

    const response = await globalThis.fetch(whepEndpointUrl, {
      method: "POST",
      headers: { "Content-Type": "application/sdp" },
      body: localDesc.sdp,
    });
    if (!response.ok) {
      throw new WhepHandshakeError(
        describeHttpFailureFa(response.status),
        response.status,
      );
    }
    this._sessionResourceUrl = resolveSessionUrl(
      whepEndpointUrl,
      response.headers.get("Location"),
    );
    return response.text();
  }

  /**
   * @private
   * @param {RTCPeerConnection} peerConnection
   */
  _bindPeerEvents(peerConnection) {
    peerConnection.addEventListener("track", (event) => {
      applyZeroLatencyReceiverHints(event.receiver, event.track);
      const mediaStream =
        event.streams && event.streams[0]
          ? event.streams[0]
          : new MediaStream([event.track]);
      this._callbacks.onMediaStream(mediaStream);
    });

    peerConnection.addEventListener("connectionstatechange", () => {
      if (this._peerConnection !== peerConnection) {
        return;
      }
      const connState = peerConnection.connectionState;
      if (connState === "connected") {
        this._callbacks.onStateChange(
          PlayerState.LIVE,
          "Direct ultra-low-latency WebRTC link active.",
        );
        this._startStatsLoop(peerConnection);
        return;
      }
      if (connState === "failed" || connState === "disconnected") {
        this._stopStatsLoop();
        this._callbacks.onStateChange(
          PlayerState.ERROR,
          "Live link dropped. Check the LAN and the encoder on the aircraft.",
        );
      }
    });
  }

  /**
   * @private
   * @param {RTCPeerConnection} peerConnection
   */
  _startStatsLoop(peerConnection) {
    this._stopStatsLoop();
    this._statsTimerId = globalThis.setInterval(() => {
      if (this._peerConnection !== peerConnection) {
        return;
      }
      for (const receiver of peerConnection.getReceivers()) {
        if (receiver.track && receiver.track.kind === "video") {
          applyZeroLatencyReceiverHints(receiver, receiver.track);
        }
      }
      void this._sampleWebRtcLatency(peerConnection);
    }, STATS_POLL_INTERVAL_MS);
  }

  /** @private */
  _stopStatsLoop() {
    if (this._statsTimerId !== null) {
      globalThis.clearInterval(this._statsTimerId);
      this._statsTimerId = null;
    }
    this._prevCounters = null;
    if (this._callbacks.onLatencyStats) {
      this._callbacks.onLatencyStats(null);
    }
  }

  /**
   * @private
   * @param {RTCPeerConnection} peerConnection
   */
  async _sampleWebRtcLatency(peerConnection) {
    if (!this._callbacks.onLatencyStats) {
      return;
    }
    let statsReport;
    try {
      statsReport = await peerConnection.getStats();
    } catch {
      return;
    }
    /** @type {any} */
    let videoInbound = null;
    let webrtcRttMs = 0;

    statsReport.forEach((report) => {
      if (report.type === "inbound-rtp" && report.kind === "video") {
        videoInbound = report;
      } else if (
        report.type === "candidate-pair" &&
        report.state === "succeeded" &&
        (report.nominated || report.selected) &&
        typeof report.currentRoundTripTime === "number"
      ) {
        webrtcRttMs = report.currentRoundTripTime * MS_PER_SECOND;
      }
    });

    if (!videoInbound) {
      return;
    }
    const framesDecoded = Number(videoInbound.framesDecoded ?? 0);
    const emittedCount = Number(videoInbound.jitterBufferEmittedCount ?? 0);
    const jbDelayS = Number(videoInbound.jitterBufferDelay ?? 0);
    const decodeTimeS = Number(videoInbound.totalDecodeTime ?? 0);
    const procDelayS = Number(videoInbound.totalProcessingDelay ?? -1);
    const fps = Number(videoInbound.framesPerSecond ?? 0);

    const prev = this._prevCounters;
    this._prevCounters = {
      framesDecoded,
      emittedCount,
      jbDelayS,
      decodeTimeS,
      procDelayS,
    };
    if (!prev || framesDecoded <= prev.framesDecoded) {
      return;
    }
    const dFrames = framesDecoded - prev.framesDecoded;
    const dEmitted = Math.max(1, emittedCount - prev.emittedCount);
    const jitterBufferMs = Math.max(
      0,
      ((jbDelayS - prev.jbDelayS) / dEmitted) * MS_PER_SECOND,
    );
    const decodeMs = Math.max(
      0,
      ((decodeTimeS - prev.decodeTimeS) / dFrames) * MS_PER_SECOND,
    );
    const rxProcessingMs =
      procDelayS >= 0 && prev.procDelayS >= 0
        ? Math.max(0, ((procDelayS - prev.procDelayS) / dFrames) * MS_PER_SECOND)
        : jitterBufferMs + decodeMs;

    this._callbacks.onLatencyStats({
      rxProcessingMs,
      jitterBufferMs,
      decodeMs,
      webrtcRttMs,
      fps,
    });
  }
}

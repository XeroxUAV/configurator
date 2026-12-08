// @ts-check
/**
 * Minimal, standards-compliant WebRTC-HTTP Egress Protocol (WHEP) player client.
 * Handles SDP offer/answer negotiation, offline-LAN ICE gathering, and cleanup.
 */

import {
  HTTP_STATUS_FORBIDDEN,
  HTTP_STATUS_NOT_FOUND,
  HTTP_STATUS_UNAUTHORIZED,
  ICE_GATHER_TIMEOUT_MS,
  PlayerState,
} from "./constants.js";

/**
 * @typedef {Object} WhepClientCallbacks
 * @property {(state: string, message: string) => void} onStateChange
 * @property {(stream: MediaStream) => void} onMediaStream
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
 * Map HTTP WHEP status codes to clear Persian operator messages.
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
    peerConnection.addTransceiver("video", { direction: "recvonly" });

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
          "Direct WebRTC link established. Decoding the live feed.",
        );
        return;
      }
      if (connState === "failed" || connState === "disconnected") {
        this._callbacks.onStateChange(
          PlayerState.ERROR,
          "Live link dropped. Check the LAN and the encoder on the aircraft.",
        );
      }
    });
  }
}

// @ts-check
/**
 * Browser entrypoint wiring the video player and the telemetry panel.
 * The two are independent: either one keeps working when the other fails.
 */

import { buildDefaultWhepUrl, PlayerState } from "./constants.js";
import { buildTelemetryWsUrl, TelemetryClient } from "./telemetry-client.js";
import { TelemetryView } from "./telemetry-view.js";
import { VideoRotationController } from "./rotation.js";
import { PlayerUiView } from "./ui-view.js";
import { WhepPlayerClient } from "./whep-client.js";

/**
 * Look up a required DOM element by ID or throw a descriptive error.
 *
 * @template {HTMLElement} T
 * @param {string} id
 * @returns {T}
 */
function requireElement(id) {
  const element = /** @type {T | null} */ (document.getElementById(id));
  if (!element) {
    throw new Error(`Missing required DOM element: #${id}`);
  }
  return element;
}

function bootstrapPlayerApp() {
  /** @type {import("./ui-view.js").PlayerDomElements} */
  const elements = {
    videoEl: requireElement("live-video"),
    videoStageEl: requireElement("video-stage"),
    stateBadgeEl: requireElement("connection-badge"),
    resolutionPillEl: requireElement("resolution-pill"),
    statusBannerEl: requireElement("status-banner"),
    whepUrlInputEl: requireElement("whep-url-input"),
    connectBtnEl: requireElement("connect-btn"),
    disconnectBtnEl: requireElement("disconnect-btn"),
    rotateBtnEl: requireElement("rotate-btn"),
    fullscreenBtnEl: requireElement("fullscreen-btn"),
  };

  const view = new PlayerUiView(elements);
  const rotation = new VideoRotationController({
    videoEl: elements.videoEl,
    stageEl: elements.videoStageEl,
    buttonEl: elements.rotateBtnEl,
    labelFa: "چرخش تصویر",
  });
  const whepClient = new WhepPlayerClient({
    onStateChange: (state, messageFa) => view.renderState(state, messageFa),
    onMediaStream: (stream) => view.attachStream(stream),
  });

  elements.whepUrlInputEl.value = buildDefaultWhepUrl(window.location);
  view.renderState(PlayerState.IDLE, "آماده برقراری ارتباط با دوربین کوادکوپتر.");

  elements.videoEl.addEventListener("loadedmetadata", () => {
    view.refreshDecodedResolution();
    rotation.refresh();
  });
  elements.videoEl.addEventListener("resize", () => {
    view.refreshDecodedResolution();
    rotation.refresh();
  });
  window.addEventListener("resize", () => {
    rotation.refresh();
  });

  elements.connectBtnEl.addEventListener("click", () => {
    const targetUrl = elements.whepUrlInputEl.value.trim();
    if (!targetUrl) {
      view.renderState(PlayerState.ERROR, "لطفاً آدرس WHEP سرور را وارد کنید.");
      return;
    }
    void whepClient.connect(targetUrl);
  });

  elements.disconnectBtnEl.addEventListener("click", () => {
    view.clearVideo();
    void whepClient.disconnect(true);
  });

  elements.rotateBtnEl.addEventListener("click", () => {
    rotation.cycleRotation();
  });

  elements.fullscreenBtnEl.addEventListener("click", () => {
    void view.toggleFullscreen();
  });

  window.addEventListener("beforeunload", () => {
    void whepClient.disconnect(false);
  });

  void whepClient.connect(elements.whepUrlInputEl.value);
}

function bootstrapTelemetryPanel() {
  const view = new TelemetryView({
    panelEl: requireElement("telemetry-panel"),
    linkBadgeEl: requireElement("link-badge"),
    noteEl: requireElement("telemetry-note"),
    armedEl: requireElement("tm-armed"),
    modeEl: requireElement("tm-mode"),
    batteryVoltageEl: requireElement("tm-battery-voltage"),
    batteryRemainingEl: requireElement("tm-battery-remaining"),
    rollEl: requireElement("tm-roll"),
    pitchEl: requireElement("tm-pitch"),
    yawEl: requireElement("tm-yaw"),
    altitudeEl: requireElement("tm-altitude"),
    groundSpeedEl: requireElement("tm-ground-speed"),
    latitudeEl: requireElement("tm-latitude"),
    longitudeEl: requireElement("tm-longitude"),
    dataAgeEl: requireElement("tm-data-age"),
    packetLossEl: requireElement("tm-packet-loss"),
  });
  const telemetryClient = new TelemetryClient({
    url: buildTelemetryWsUrl(window.location),
    onFrame: (frame) => view.renderFrame(frame),
    onBackendDown: () => view.renderBackendDown(),
  });
  telemetryClient.start();

  window.addEventListener("beforeunload", () => {
    telemetryClient.stop();
  });
}

bootstrapPlayerApp();
bootstrapTelemetryPanel();

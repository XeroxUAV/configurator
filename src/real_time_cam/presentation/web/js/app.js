// @ts-check
/**
 * Browser entrypoint wiring the WHEP video player, 10 Hz telemetry HUD,
 * and the guarded Flight-Controller Parameter Configurator.
 */

import { buildDefaultWhepUrl, PlayerState } from "./constants.js";
import { ParamsConfiguratorView } from "./params-view.js";
import { VideoRotationController } from "./rotation.js";
import { buildTelemetryWsUrl, TelemetryClient } from "./telemetry-client.js";
import { TelemetryView } from "./telemetry-view.js";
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

/**
 * Wire topbar view-switching tabs without tearing down live streams.
 *
 * @param {ParamsConfiguratorView} paramsView
 */
function bootstrapViewTabs(paramsView) {
  const tabLiveBtn = requireElement("tab-live-btn");
  const tabParamsBtn = requireElement("tab-params-btn");
  const liveSection = requireElement("live-view-section");
  const paramsSection = requireElement("params-view-section");

  tabLiveBtn.addEventListener("click", () => {
    liveSection.hidden = false;
    paramsSection.hidden = true;
    tabLiveBtn.dataset.active = "true";
    tabParamsBtn.dataset.active = "false";
  });

  tabParamsBtn.addEventListener("click", () => {
    liveSection.hidden = true;
    paramsSection.hidden = false;
    tabLiveBtn.dataset.active = "false";
    tabParamsBtn.dataset.active = "true";
    void paramsView.loadCatalog();
  });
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
    fullscreenBtnEl: requireElement("fullscreen-btn"),
  };
  const rotateBtnEl = /** @type {HTMLButtonElement} */ (
    requireElement("rotate-btn")
  );

  const view = new PlayerUiView(elements);
  const rotation = new VideoRotationController({
    videoEl: elements.videoEl,
    stageEl: elements.videoStageEl,
    buttonEl: rotateBtnEl,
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

  rotateBtnEl.addEventListener("click", () => {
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

/**
 * @returns {ParamsConfiguratorView}
 */
function bootstrapParamsConfigurator() {
  const paramsView = new ParamsConfiguratorView({
    accessBadgeEl: requireElement("params-access-badge"),
    statusNoteEl: requireElement("params-status-note"),
    propsOffCheckboxEl: requireElement("props-off-checkbox"),
    refreshBtnEl: requireElement("refresh-params-btn"),
    rebootBtnEl: requireElement("reboot-fc-btn"),
    telemetryRebootBtnEl: requireElement("tm-reboot-btn"),
    telemetryNoteEl: requireElement("telemetry-note"),
    categoryTabsEl: requireElement("params-category-tabs"),
    gridEl: requireElement("params-grid"),
  });
  void paramsView.loadCatalog();
  return paramsView;
}

/**
 * @param {ParamsConfiguratorView} paramsView
 */
function bootstrapTelemetryPanel(paramsView) {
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
    onFrame: (frame) => {
      view.renderFrame(frame);
      paramsView.syncTelemetryFrame(frame);
    },
    onBackendDown: () => view.renderBackendDown(),
  });
  telemetryClient.start();

  window.addEventListener("beforeunload", () => {
    telemetryClient.stop();
  });
}

bootstrapPlayerApp();
const paramsConfigurator = bootstrapParamsConfigurator();
bootstrapViewTabs(paramsConfigurator);
bootstrapTelemetryPanel(paramsConfigurator);

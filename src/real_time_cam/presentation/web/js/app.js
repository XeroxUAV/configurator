// @ts-check
/**
 * Browser entrypoint wiring the WHEP video player, 10 Hz telemetry HUD,
 * guarded FC Parameter Configurator, and Real-Time FC Log Console.
 */

import { CameraQualityController } from "./camera-control.js";
import { buildDefaultWhepUrl, PlayerState } from "./constants.js";
import { FcLogsClient } from "./fc-logs-client.js";
import { FcLogsView } from "./fc-logs-view.js";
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
 * @param {FcLogsView} logsView
 */
function bootstrapViewTabs(paramsView, logsView) {
  const tabLiveBtn = requireElement("tab-live-btn");
  const tabParamsBtn = requireElement("tab-params-btn");
  const tabLogsBtn = requireElement("tab-logs-btn");
  const liveSection = requireElement("live-view-section");
  const paramsSection = requireElement("params-view-section");
  const logsSection = requireElement("logs-view-section");

  /**
   * @param {"live" | "params" | "logs"} target
   */
  const activate = (target) => {
    liveSection.hidden = target !== "live";
    paramsSection.hidden = target !== "params";
    logsSection.hidden = target !== "logs";
    tabLiveBtn.dataset.active = String(target === "live");
    tabParamsBtn.dataset.active = String(target === "params");
    tabLogsBtn.dataset.active = String(target === "logs");
    tabLiveBtn.setAttribute("aria-selected", String(target === "live"));
    tabParamsBtn.setAttribute("aria-selected", String(target === "params"));
    tabLogsBtn.setAttribute("aria-selected", String(target === "logs"));
    logsView.setTabVisible(target === "logs");
    if (target === "params") {
      void paramsView.loadCatalog();
    }
  };

  tabLiveBtn.addEventListener("click", () => activate("live"));
  tabParamsBtn.addEventListener("click", () => activate("params"));
  tabLogsBtn.addEventListener("click", () => activate("logs"));
}

function bootstrapPlayerApp() {
  /** @type {import("./ui-view.js").PlayerDomElements} */
  const elements = {
    videoEl: requireElement("live-video"),
    videoStageEl: requireElement("video-stage"),
    stateBadgeEl: requireElement("connection-badge"),
    latencyPillEl: requireElement("latency-pill"),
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
    valueEl: document.getElementById("rotate-value"),
    label: "Rotate operator view",
  });
  /** @type {CameraQualityController | null} */
  let cameraControllerRef = null;
  const whepClient = new WhepPlayerClient({
    onStateChange: (state, message) => {
      view.renderState(state, message);
      elements.videoStageEl.dataset.playerState = state;
    },
    onMediaStream: (stream) => view.attachStream(stream),
    onLatencyStats: (sample) => {
      const piRttMs = cameraControllerRef
        ? cameraControllerRef.getLatestPiRttMs()
        : null;
      const fpsHz = cameraControllerRef
        ? cameraControllerRef.getActiveFpsHz()
        : 30;
      view.renderLatency(sample, piRttMs, fpsHz);
    },
  });

  elements.whepUrlInputEl.value = buildDefaultWhepUrl(window.location);
  view.renderState(PlayerState.IDLE, "Standing by for the first media connection.");

  const cameraController = new CameraQualityController(
    {
      qualityToggleBtnEl: requireElement("cam-quality-btn"),
      qualityBtnSummaryEl: requireElement("cam-quality-summary"),
      qualityPanelEl: requireElement("cam-quality-panel"),
      presetEcoBtnEl: requireElement("cam-preset-eco-btn"),
      presetBalancedBtnEl: requireElement("cam-preset-balanced-btn"),
      presetHdBtnEl: requireElement("cam-preset-hd-btn"),
      resolutionSelectEl: requireElement("cam-res-select"),
      fpsSelectEl: requireElement("cam-fps-select"),
      bitrateInputEl: requireElement("cam-bitrate-input"),
      encoderSelectEl: requireElement("cam-encoder-select"),
      transportSelectEl: requireElement("cam-transport-select"),
      applyBtnEl: requireElement("cam-apply-btn"),
      agentBadgeEl: requireElement("cam-agent-badge"),
      deviceLabelEl: requireElement("cam-device-label"),
      piMetricsEl: requireElement("cam-pi-metrics"),
      diagnosticBoxEl: requireElement("cam-diagnostic-box"),
      diagnosticTitleEl: requireElement("cam-diag-title"),
      diagnosticFixEl: requireElement("cam-diag-fix"),
      diagnosticRawEl: requireElement("cam-diag-raw"),
    },
    window.location,
    () => {
      const targetUrl = elements.whepUrlInputEl.value.trim();
      if (targetUrl) {
        void whepClient.connect(targetUrl);
      }
    },
  );
  cameraControllerRef = cameraController;
  cameraController.start();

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
      view.renderState(
        PlayerState.ERROR,
        "Enter the WHEP endpoint of the media relay first.",
      );
      return;
    }
    void cameraController.setStreamDemand(true);
    void whepClient.connect(targetUrl);
  });

  elements.disconnectBtnEl.addEventListener("click", () => {
    view.clearVideo();
    void cameraController.setStreamDemand(false);
    void whepClient.disconnect(true);
  });

  rotateBtnEl.addEventListener("click", () => {
    rotation.cycleRotation();
  });

  elements.fullscreenBtnEl.addEventListener("click", () => {
    void view.toggleFullscreen();
  });

  window.addEventListener("beforeunload", () => {
    cameraController.stop();
    void whepClient.disconnect(false);
  });

  bootstrapMissionClock();

  void whepClient.connect(elements.whepUrlInputEl.value);
}

/**
 * Keep the top-bar clock in the operator's local time, once per second.
 */
function bootstrapMissionClock() {
  const clockEl = document.getElementById("mission-clock");
  if (!clockEl) {
    return;
  }
  const paint = () => {
    clockEl.textContent = new Date().toLocaleTimeString("en-GB", {
      hour12: false,
    });
  };
  paint();
  window.setInterval(paint, 1000);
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
    silenceBuzzerBtnEl: requireElement("tm-silence-buzzer-btn"),
    silenceBuzzerLabelEl: requireElement("tm-silence-buzzer-label"),
    paramsSilenceBuzzerBtnEl: requireElement("params-silence-buzzer-btn"),
    paramsSilenceBuzzerLabelEl: requireElement("params-silence-buzzer-label"),
    compassResetBtnEl: requireElement("tm-compass-reset-btn"),
    compassResetLabelEl: requireElement("tm-compass-reset-label"),
    paramsCompassResetBtnEl: requireElement("params-compass-reset-btn"),
    paramsCompassResetLabelEl: requireElement("params-compass-reset-label"),
    telemetryNoteEl: requireElement("telemetry-note"),
    categoryTabsEl: requireElement("params-category-tabs"),
    gridEl: requireElement("params-grid"),
  });
  void paramsView.loadCatalog();
  return paramsView;
}

/**
 * @returns {FcLogsView}
 */
function bootstrapFcLogsConsole() {
  const logsView = new FcLogsView({
    streamBadgeEl: requireElement("logs-stream-badge"),
    countLabelEl: requireElement("logs-count-label"),
    filterTabsEl: requireElement("logs-filter-tabs"),
    searchInputEl: requireElement("logs-search-input"),
    autoScrollBtnEl: requireElement("logs-autoscroll-btn"),
    exportBtnEl: requireElement("logs-export-btn"),
    clearBtnEl: requireElement("logs-clear-btn"),
    viewportEl: requireElement("logs-viewport"),
    emptyHintEl: requireElement("logs-empty-hint"),
    tabUnreadBadgeEl: requireElement("tab-logs-badge"),
    telemetryTickerEl: requireElement("tm-last-log"),
  });
  const logsClient = new FcLogsClient({
    pageLocation: window.location,
    onEntries: (entries) => logsView.ingestEntries(entries),
    onConnectionChange: (connected) => logsView.renderConnectionState(connected),
  });
  logsClient.start();

  window.addEventListener("beforeunload", () => {
    logsClient.stop();
  });
  return logsView;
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
    batteryVoltageEl: requireElement("tm-battery-voltage"),
    readoutsEl: requireElement("tm-readouts"),
    editBtnEl: requireElement("tm-edit-btn"),
    editBtnLabelEl: requireElement("tm-edit-btn-label"),
    editorPanelEl: requireElement("tm-editor-panel"),
    editorCountEl: requireElement("tm-editor-count"),
    editorGroupsEl: requireElement("tm-editor-groups"),
    presetDefaultBtnEl: requireElement("tm-preset-default-btn"),
    presetAllBtnEl: requireElement("tm-preset-all-btn"),
    presetMinimalBtnEl: requireElement("tm-preset-minimal-btn"),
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
const fcLogsConsole = bootstrapFcLogsConsole();
bootstrapViewTabs(paramsConfigurator, fcLogsConsole);
bootstrapTelemetryPanel(paramsConfigurator);

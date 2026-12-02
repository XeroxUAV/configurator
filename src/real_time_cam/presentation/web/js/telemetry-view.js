// @ts-check
/**
 * DOM view for the telemetry rail. Converts SI values to display units
 * (radians to degrees) and never touches the network.
 */

import {
  buildAttitudeLadder,
  buildRollMarks,
  HeadingTape,
  setAttitude,
  setBatteryArc,
  Tape,
} from "./hud.js";

const DEGREES_PER_RADIAN = 180 / Math.PI;
const FULL_CIRCLE_DEG = 360;

const ANGLE_DECIMALS = 1;
const VOLTAGE_DECIMALS = 2;
const ALTITUDE_DECIMALS = 1;
const SPEED_DECIMALS = 1;
const COORDINATE_DECIMALS = 6;
const AGE_DECIMALS = 2;
const LOSS_DECIMALS = 1;

/** Instrument ranges and scaling (absolute positions, then translated). */
const ALT_TAPE = Object.freeze({
  pxPerUnit: 3.2,
  step: 10,
  majorStep: 50,
  min: -50,
  max: 520,
  decimals: 0,
});
const SPEED_TAPE = Object.freeze({
  pxPerUnit: 6.4,
  step: 5,
  majorStep: 20,
  min: 0,
  max: 60,
  decimals: 0,
});
const HEADING_PX_PER_DEGREE = 2.6;
const ATTITUDE_RADIUS_PX = 86;

/** @type {Readonly<Record<string, string>>} */
export const LINK_LABELS = Object.freeze({
  online: "Linked",
  stale: "Stale",
  disconnected: "Offline",
});

/** @type {Readonly<Record<string, string>>} */
const LINK_NOTES = Object.freeze({
  online: "Live frames arriving from the flight controller.",
  stale: "Heartbeats are late — these numbers may be out of date.",
  disconnected: "No data from the flight controller. Values are the last seen.",
});

const BACKEND_DOWN_NOTE =
  "Ground-station backend unreachable. Retrying automatically…";

/** @type {Readonly<Record<number, string>>} */
const CARDINALS = Object.freeze({
  0: "N",
  45: "NE",
  90: "E",
  135: "SE",
  180: "S",
  225: "SW",
  270: "W",
  315: "NW",
});

/**
 * @typedef {Object} TelemetryDomElements
 * @property {HTMLElement} panelEl
 * @property {HTMLElement} linkBadgeEl
 * @property {HTMLElement} noteEl
 * @property {HTMLElement} armedEl
 * @property {HTMLElement} modeEl
 * @property {HTMLElement} batteryVoltageEl
 * @property {HTMLElement} batteryRemainingEl
 * @property {HTMLElement} rollEl
 * @property {HTMLElement} pitchEl
 * @property {HTMLElement} yawEl
 * @property {HTMLElement} altitudeEl
 * @property {HTMLElement} groundSpeedEl
 * @property {HTMLElement} latitudeEl
 * @property {HTMLElement} longitudeEl
 * @property {HTMLElement} dataAgeEl
 * @property {HTMLElement} packetLossEl
 */

/**
 * Format a possibly missing number with fixed decimals.
 *
 * @param {number | null} value
 * @param {number} decimals
 * @returns {string}
 */
export function formatNumber(value, decimals) {
  if (value === null || !Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(decimals);
}

/**
 * Convert an angle in radians to display degrees.
 *
 * @param {number | null} angleRad
 * @returns {number | null}
 */
export function toDegrees(angleRad) {
  return angleRad === null ? null : angleRad * DEGREES_PER_RADIAN;
}

/**
 * Convert yaw in `[-pi, pi]` radians to a compass heading in `[0, 360)` degrees.
 *
 * @param {number | null} yawRad
 * @returns {number | null}
 */
export function toHeadingDegrees(yawRad) {
  const yawDeg = toDegrees(yawRad);
  if (yawDeg === null) {
    return null;
  }
  return ((yawDeg % FULL_CIRCLE_DEG) + FULL_CIRCLE_DEG) % FULL_CIRCLE_DEG;
}

/**
 * Map a compass heading to an eight-point cardinal label.
 *
 * @param {number | null} headingDeg
 * @returns {string}
 */
export function toCardinal(headingDeg) {
  if (headingDeg === null) {
    return "—";
  }
  const index = Math.round(headingDeg / 45) % 8;
  return CARDINALS[index * 45] ?? "—";
}

export class TelemetryView {
  /**
   * @param {TelemetryDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
    const doc = document;

    const altTrack = doc.getElementById("alt-tape-track");
    const spdTrack = doc.getElementById("spd-tape-track");
    const headingTrack = doc.getElementById("heading-tape-track");

    /** @private @type {Map<string, HTMLElement>} */
    this._extra = new Map([
      ["battBig", /** @type {HTMLElement} */ (doc.getElementById("batt-percent-big"))],
      ["battArc", /** @type {HTMLElement} */ (doc.getElementById("batt-arc"))],
      ["hdgValue", /** @type {HTMLElement} */ (doc.getElementById("hdg-value"))],
      ["hdgCardinal", /** @type {HTMLElement} */ (doc.getElementById("hdg-cardinal"))],
      ["attRotor", /** @type {HTMLElement} */ (doc.getElementById("att-rotor"))],
      ["attPointer", /** @type {HTMLElement} */ (doc.getElementById("att-roll-pointer"))],
      ["attLadder", /** @type {HTMLElement} */ (doc.getElementById("att-ladder"))],
      ["attMarks", /** @type {HTMLElement} */ (doc.getElementById("att-roll-marks"))],
      ["stage", /** @type {HTMLElement} */ (doc.getElementById("video-stage"))],
    ]);

    buildAttitudeLadder(
      /** @type {SVGGElement | null} */ (this._extra.get("attLadder")),
    );
    buildRollMarks(
      /** @type {SVGGElement | null} */ (this._extra.get("attMarks")),
      ATTITUDE_RADIUS_PX,
    );

    /** @private */
    this._altTape = altTrack ? new Tape(altTrack, ALT_TAPE) : null;
    /** @private */
    this._spdTape = spdTrack ? new Tape(spdTrack, SPEED_TAPE) : null;
    /** @private */
    this._headingTape = headingTrack
      ? new HeadingTape(headingTrack, HEADING_PX_PER_DEGREE)
      : null;
  }

  /**
   * Render one telemetry frame.
   *
   * @param {import("./telemetry-client.js").TelemetryFrame} frame
   */
  renderFrame(frame) {
    this._renderLink(frame.link_state, LINK_NOTES[frame.link_state]);
    this._el.dataAgeEl.textContent = formatNumber(frame.data_age_s, AGE_DECIMALS);
    this._el.packetLossEl.textContent = formatNumber(
      frame.packet_loss_percent,
      LOSS_DECIMALS,
    );
    if (frame.vehicle) {
      this._renderVehicle(frame.vehicle);
    }
  }

  /** Show that the backend itself is unreachable (not just the vehicle). */
  renderBackendDown() {
    this._renderLink("disconnected", BACKEND_DOWN_NOTE);
  }

  /**
   * @private
   * @param {string} linkState
   * @param {string} note
   */
  _renderLink(linkState, note) {
    this._el.panelEl.dataset.linkState = linkState;
    this._el.linkBadgeEl.dataset.state = linkState;
    this._el.linkBadgeEl.textContent = LINK_LABELS[linkState] ?? linkState;
    this._el.noteEl.textContent = note;
  }

  /**
   * @private
   * @param {import("./telemetry-client.js").VehicleDto} vehicle
   */
  _renderVehicle(vehicle) {
    const el = this._el;
    const rollDeg = toDegrees(vehicle.roll_rad);
    const pitchDeg = toDegrees(vehicle.pitch_rad);
    const headingDeg = toHeadingDegrees(vehicle.yaw_rad);

    el.armedEl.textContent = vehicle.is_armed ? "ARMED" : "DISARMED";
    el.armedEl.dataset.tone = vehicle.is_armed ? "danger" : "safe";
    el.modeEl.textContent = vehicle.flight_mode_name;
    el.batteryVoltageEl.textContent = formatNumber(
      vehicle.battery_voltage_v,
      VOLTAGE_DECIMALS,
    );
    el.batteryRemainingEl.textContent = formatNumber(
      vehicle.battery_remaining_percent,
      0,
    );
    el.rollEl.textContent = formatNumber(rollDeg, ANGLE_DECIMALS);
    el.pitchEl.textContent = formatNumber(pitchDeg, ANGLE_DECIMALS);
    el.yawEl.textContent = formatNumber(headingDeg, ANGLE_DECIMALS);
    el.altitudeEl.textContent = formatNumber(
      vehicle.relative_altitude_m,
      ALTITUDE_DECIMALS,
    );
    el.groundSpeedEl.textContent = formatNumber(
      vehicle.ground_speed_mps,
      SPEED_DECIMALS,
    );
    el.latitudeEl.textContent = formatNumber(
      vehicle.latitude_deg,
      COORDINATE_DECIMALS,
    );
    el.longitudeEl.textContent = formatNumber(
      vehicle.longitude_deg,
      COORDINATE_DECIMALS,
    );

    this._renderInstruments(vehicle, rollDeg, pitchDeg, headingDeg);
  }

  /**
   * Drive the canvas-free instruments (tapes, horizon, battery arc).
   *
   * @private
   * @param {import("./telemetry-client.js").VehicleDto} vehicle
   * @param {number | null} rollDeg
   * @param {number | null} pitchDeg
   * @param {number | null} headingDeg
   */
  _renderInstruments(vehicle, rollDeg, pitchDeg, headingDeg) {
    this._altTape?.update(vehicle.relative_altitude_m);
    this._spdTape?.update(vehicle.ground_speed_mps);
    this._headingTape?.update(headingDeg);

    setAttitude(
      /** @type {SVGGElement | null} */ (this._extra.get("attRotor")),
      /** @type {SVGGElement | null} */ (this._extra.get("attPointer")),
      rollDeg,
      pitchDeg,
    );

    setBatteryArc(
      /** @type {SVGCircleElement | null} */ (this._extra.get("battArc")),
      vehicle.battery_remaining_percent,
    );

    const battBig = this._extra.get("battBig");
    if (battBig) {
      battBig.textContent = formatNumber(vehicle.battery_remaining_percent, 0);
    }
    const hdgValue = this._extra.get("hdgValue");
    if (hdgValue) {
      hdgValue.textContent =
        headingDeg === null ? "---" : String(Math.round(headingDeg)).padStart(3, "0");
    }
    const hdgCardinal = this._extra.get("hdgCardinal");
    if (hdgCardinal) {
      hdgCardinal.textContent = toCardinal(headingDeg);
    }
  }
}

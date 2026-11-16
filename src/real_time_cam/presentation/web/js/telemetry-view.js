// @ts-check
/**
 * DOM view for the telemetry panel. Converts SI values to display units
 * (radians to degrees) and never touches the network.
 */

const PLACEHOLDER = "—";
const DEGREES_PER_RADIAN = 180 / Math.PI;
const FULL_CIRCLE_DEG = 360;

const ANGLE_DECIMALS = 1;
const VOLTAGE_DECIMALS = 2;
const ALTITUDE_DECIMALS = 1;
const SPEED_DECIMALS = 1;
const COORDINATE_DECIMALS = 6;
const AGE_DECIMALS = 2;
const LOSS_DECIMALS = 1;

/** @type {Readonly<Record<string, string>>} */
export const LINK_LABELS_FA = Object.freeze({
  online: "متصل",
  stale: "کُند / ناپایدار",
  disconnected: "قطع",
});

/** @type {Readonly<Record<string, string>>} */
const LINK_NOTES_FA = Object.freeze({
  online: "داده‌ی زنده از کنترلر پرواز دریافت می‌شود.",
  stale: "چند heartbeat نرسیده؛ عددها ممکن است قدیمی باشند.",
  disconnected: "از کنترلر پرواز داده‌ای نمی‌رسد؛ عددها آخرین مقدارِ دیده‌شده‌اند.",
});

const BACKEND_DOWN_NOTE_FA =
  "بک‌اند تله‌متری در دسترس نیست؛ در حال تلاش دوباره...";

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
    return PLACEHOLDER;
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

export class TelemetryView {
  /**
   * @param {TelemetryDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
  }

  /**
   * Render one telemetry frame.
   *
   * @param {import("./telemetry-client.js").TelemetryFrame} frame
   */
  renderFrame(frame) {
    this._renderLink(frame.link_state, LINK_NOTES_FA[frame.link_state]);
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
    this._renderLink("disconnected", BACKEND_DOWN_NOTE_FA);
  }

  /**
   * @private
   * @param {string} linkState
   * @param {string} noteFa
   */
  _renderLink(linkState, noteFa) {
    this._el.panelEl.dataset.linkState = linkState;
    this._el.linkBadgeEl.dataset.state = linkState;
    this._el.linkBadgeEl.textContent = LINK_LABELS_FA[linkState];
    this._el.noteEl.textContent = noteFa;
  }

  /**
   * @private
   * @param {import("./telemetry-client.js").VehicleDto} vehicle
   */
  _renderVehicle(vehicle) {
    const el = this._el;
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
    el.rollEl.textContent = formatNumber(toDegrees(vehicle.roll_rad), ANGLE_DECIMALS);
    el.pitchEl.textContent = formatNumber(
      toDegrees(vehicle.pitch_rad),
      ANGLE_DECIMALS,
    );
    el.yawEl.textContent = formatNumber(
      toHeadingDegrees(vehicle.yaw_rad),
      ANGLE_DECIMALS,
    );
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
  }
}

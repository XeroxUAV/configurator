// @ts-check
/**
 * DOM view for the Flight Telemetry rail, HUD instruments, and customizable
 * readout grid. Converts SI values to operator units and never touches the network.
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
const STORAGE_KEY_VISIBLE_FIELDS = "xerox.telemetry.visibleFields.v1";

const ANGLE_DECIMALS = 1;
const RATE_DECIMALS = 1;
const VOLTAGE_DECIMALS = 2;
const CURRENT_DECIMALS = 2;
const POWER_DECIMALS = 1;
const ALTITUDE_DECIMALS = 1;
const SPEED_DECIMALS = 1;
const COORDINATE_DECIMALS = 6;
const HDOP_DECIMALS = 2;
const VIBE_DECIMALS = 1;
const LOAD_DECIMALS = 1;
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

/** @type {Readonly<Record<number, string>>} */
const GPS_FIX_LABELS = Object.freeze({
  0: "No GPS",
  1: "No Fix",
  2: "2D Fix",
  3: "3D Fix",
  4: "DGPS",
  5: "RTK Float",
  6: "RTK Fixed",
});

/**
 * @typedef {Object} TelemetryFieldGroup
 * @property {string} id
 * @property {string} title
 *
 * @typedef {Object} TelemetryFieldSpec
 * @property {string} key
 * @property {string} group
 * @property {string} label
 * @property {string} unit
 * @property {"number" | "text" | "coord"} [kind]
 * @property {boolean} [fullWidth]
 * @property {boolean} defaultVisible
 * @property {boolean} [minimalVisible]
 * @property {(frame: import("./telemetry-client.js").TelemetryFrame) => string} format
 */

/** @type {readonly TelemetryFieldGroup[]} */
export const TELEMETRY_FIELD_GROUPS = Object.freeze([
  { id: "core", title: "Core & Flight State" },
  { id: "attitude", title: "Attitude & Angular Rates" },
  { id: "kinematics", title: "Altitude & Velocity" },
  { id: "gnss", title: "GNSS & Navigation" },
  { id: "power", title: "Power & Battery" },
  { id: "health", title: "Health, IMU & Link" },
]);

/**
 * Format a possibly missing number with fixed decimals.
 *
 * @param {number | null | undefined} value
 * @param {number} decimals
 * @returns {string}
 */
export function formatNumber(value, decimals) {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return value.toFixed(decimals);
}

/**
 * Format a signed angle with explicit `+` / `-` sign for compact HUD display.
 *
 * @param {number | null} deg
 * @returns {string}
 */
function formatSignedAngle(deg) {
  if (deg === null || !Number.isFinite(deg)) {
    return "---";
  }
  const sign = deg >= 0 ? "+" : "";
  return `${sign}${deg.toFixed(ANGLE_DECIMALS)}°`;
}

/**
 * Convert an angle in radians to display degrees.
 *
 * @param {number | null | undefined} angleRad
 * @returns {number | null}
 */
export function toDegrees(angleRad) {
  return angleRad === null || angleRad === undefined
    ? null
    : angleRad * DEGREES_PER_RADIAN;
}

/**
 * Convert yaw in `[-pi, pi]` radians to a compass heading in `[0, 360)` degrees.
 *
 * @param {number | null | undefined} yawRad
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

/**
 * Map a MAVLink `GPS_FIX_TYPE` integer to a readable GNSS badge string.
 *
 * @param {number | null | undefined} fixType
 * @returns {string}
 */
export function formatGpsFix(fixType) {
  if (fixType === null || fixType === undefined || !Number.isFinite(fixType)) {
    return "—";
  }
  return GPS_FIX_LABELS[fixType] ?? `Fix ${fixType}`;
}

/** @type {readonly TelemetryFieldSpec[]} */
export const TELEMETRY_FIELDS = Object.freeze([
  {
    key: "mode",
    group: "core",
    label: "Flight mode",
    unit: "",
    kind: "text",
    fullWidth: true,
    defaultVisible: true,
    minimalVisible: true,
    format: (f) => f.vehicle?.flight_mode_name ?? "—",
  },
  {
    key: "system_status",
    group: "core",
    label: "System state",
    unit: "",
    kind: "text",
    defaultVisible: false,
    format: (f) => f.vehicle?.system_status_name ?? "—",
  },
  {
    key: "throttle",
    group: "core",
    label: "Throttle",
    unit: "%",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.throttle_percent, 0),
  },
  {
    key: "roll",
    group: "attitude",
    label: "Roll",
    unit: "deg",
    defaultVisible: true,
    minimalVisible: true,
    format: (f) => formatNumber(toDegrees(f.vehicle?.roll_rad), ANGLE_DECIMALS),
  },
  {
    key: "pitch",
    group: "attitude",
    label: "Pitch",
    unit: "deg",
    defaultVisible: true,
    minimalVisible: true,
    format: (f) => formatNumber(toDegrees(f.vehicle?.pitch_rad), ANGLE_DECIMALS),
  },
  {
    key: "yaw",
    group: "attitude",
    label: "Heading",
    unit: "deg",
    defaultVisible: true,
    minimalVisible: true,
    format: (f) =>
      formatNumber(toHeadingDegrees(f.vehicle?.yaw_rad), ANGLE_DECIMALS),
  },
  {
    key: "roll_rate",
    group: "attitude",
    label: "Roll rate",
    unit: "deg/s",
    defaultVisible: false,
    format: (f) =>
      formatNumber(toDegrees(f.vehicle?.roll_speed_radps), RATE_DECIMALS),
  },
  {
    key: "pitch_rate",
    group: "attitude",
    label: "Pitch rate",
    unit: "deg/s",
    defaultVisible: false,
    format: (f) =>
      formatNumber(toDegrees(f.vehicle?.pitch_speed_radps), RATE_DECIMALS),
  },
  {
    key: "yaw_rate",
    group: "attitude",
    label: "Yaw rate",
    unit: "deg/s",
    defaultVisible: false,
    format: (f) =>
      formatNumber(toDegrees(f.vehicle?.yaw_speed_radps), RATE_DECIMALS),
  },
  {
    key: "altitude",
    group: "kinematics",
    label: "Rel altitude",
    unit: "m",
    defaultVisible: true,
    minimalVisible: true,
    format: (f) =>
      formatNumber(f.vehicle?.relative_altitude_m, ALTITUDE_DECIMALS),
  },
  {
    key: "amsl_altitude",
    group: "kinematics",
    label: "AMSL altitude",
    unit: "m",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.amsl_altitude_m, ALTITUDE_DECIMALS),
  },
  {
    key: "ground_speed",
    group: "kinematics",
    label: "Ground speed",
    unit: "m/s",
    defaultVisible: true,
    minimalVisible: true,
    format: (f) => formatNumber(f.vehicle?.ground_speed_mps, SPEED_DECIMALS),
  },
  {
    key: "airspeed",
    group: "kinematics",
    label: "Airspeed",
    unit: "m/s",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.airspeed_mps, SPEED_DECIMALS),
  },
  {
    key: "climb_rate",
    group: "kinematics",
    label: "Climb rate",
    unit: "m/s",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.climb_rate_mps, SPEED_DECIMALS),
  },
  {
    key: "alt_error",
    group: "kinematics",
    label: "Alt error",
    unit: "m",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.alt_error_m, ALTITUDE_DECIMALS),
  },
  {
    key: "gps_fix",
    group: "gnss",
    label: "GPS fix",
    unit: "",
    kind: "text",
    defaultVisible: true,
    format: (f) => formatGpsFix(f.vehicle?.gps_fix_type),
  },
  {
    key: "gps_sats",
    group: "gnss",
    label: "Satellites",
    unit: "",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.gps_satellites, 0),
  },
  {
    key: "gps_hdop",
    group: "gnss",
    label: "GPS HDOP",
    unit: "",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.gps_hdop, HDOP_DECIMALS),
  },
  {
    key: "home_dist",
    group: "gnss",
    label: "Home dist",
    unit: "m",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.home_distance_m, ALTITUDE_DECIMALS),
  },
  {
    key: "wp_dist",
    group: "gnss",
    label: "WP dist",
    unit: "m",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.wp_distance_m, ALTITUDE_DECIMALS),
  },
  {
    key: "latitude",
    group: "gnss",
    label: "Latitude",
    unit: "",
    kind: "coord",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.latitude_deg, COORDINATE_DECIMALS),
  },
  {
    key: "longitude",
    group: "gnss",
    label: "Longitude",
    unit: "",
    kind: "coord",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.longitude_deg, COORDINATE_DECIMALS),
  },
  {
    key: "battery_remaining",
    group: "power",
    label: "Battery",
    unit: "%",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.battery_remaining_percent, 0),
  },
  {
    key: "battery_voltage",
    group: "power",
    label: "Voltage",
    unit: "V",
    defaultVisible: false,
    format: (f) =>
      formatNumber(f.vehicle?.battery_voltage_v, VOLTAGE_DECIMALS),
  },
  {
    key: "battery_current",
    group: "power",
    label: "Current",
    unit: "A",
    defaultVisible: true,
    format: (f) =>
      formatNumber(f.vehicle?.battery_current_a, CURRENT_DECIMALS),
  },
  {
    key: "battery_power",
    group: "power",
    label: "Power",
    unit: "W",
    defaultVisible: true,
    format: (f) => formatNumber(f.vehicle?.battery_power_w, POWER_DECIMALS),
  },
  {
    key: "battery_consumed",
    group: "power",
    label: "Consumed",
    unit: "mAh",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.battery_consumed_mah, 0),
  },
  {
    key: "cpu_load",
    group: "health",
    label: "FC CPU load",
    unit: "%",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.cpu_load_percent, LOAD_DECIMALS),
  },
  {
    key: "rc_rssi",
    group: "health",
    label: "RC RSSI",
    unit: "%",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.rc_rssi_percent, 0),
  },
  {
    key: "vibe_x",
    group: "health",
    label: "Vibe X",
    unit: "m/s²",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.vibe_x_mps2, VIBE_DECIMALS),
  },
  {
    key: "vibe_y",
    group: "health",
    label: "Vibe Y",
    unit: "m/s²",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.vibe_y_mps2, VIBE_DECIMALS),
  },
  {
    key: "vibe_z",
    group: "health",
    label: "Vibe Z",
    unit: "m/s²",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.vibe_z_mps2, VIBE_DECIMALS),
  },
  {
    key: "vibe_clips",
    group: "health",
    label: "IMU clips",
    unit: "",
    defaultVisible: false,
    format: (f) => formatNumber(f.vehicle?.vibe_clipping_count, 0),
  },
  {
    key: "data_age",
    group: "health",
    label: "Data age",
    unit: "s",
    defaultVisible: true,
    format: (f) => formatNumber(f.data_age_s, AGE_DECIMALS),
  },
  {
    key: "packet_loss",
    group: "health",
    label: "Packet loss",
    unit: "%",
    defaultVisible: true,
    format: (f) => formatNumber(f.packet_loss_percent, LOSS_DECIMALS),
  },
]);

const VALID_FIELD_KEYS = new Set(TELEMETRY_FIELDS.map((item) => item.key));

/**
 * Load persisted telemetry field selection, falling back to defaults.
 *
 * @returns {Set<string>}
 */
function loadVisibleFieldKeys() {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY_VISIBLE_FIELDS);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        const cleaned = parsed.filter(
          (k) => typeof k === "string" && VALID_FIELD_KEYS.has(k),
        );
        if (cleaned.length > 0) {
          return new Set(cleaned);
        }
      }
    }
  } catch {
    // Sandboxed iframes without storage access fall back to defaults.
  }
  return new Set(
    TELEMETRY_FIELDS.filter((f) => f.defaultVisible).map((f) => f.key),
  );
}

/**
 * Persist visible telemetry field keys to `localStorage` if available.
 *
 * @param {Set<string>} keys
 */
function saveVisibleFieldKeys(keys) {
  try {
    globalThis.localStorage?.setItem(
      STORAGE_KEY_VISIBLE_FIELDS,
      JSON.stringify([...keys]),
    );
  } catch {
    // Ignore storage quota or sandbox errors.
  }
}

/**
 * @typedef {Object} TelemetryDomElements
 * @property {HTMLElement} panelEl
 * @property {HTMLElement} linkBadgeEl
 * @property {HTMLElement} noteEl
 * @property {HTMLElement} armedEl
 * @property {HTMLElement} batteryVoltageEl
 * @property {HTMLElement} readoutsEl
 * @property {HTMLButtonElement} editBtnEl
 * @property {HTMLElement} editBtnLabelEl
 * @property {HTMLElement} editorPanelEl
 * @property {HTMLElement} editorCountEl
 * @property {HTMLElement} editorGroupsEl
 * @property {HTMLButtonElement} presetDefaultBtnEl
 * @property {HTMLButtonElement} presetAllBtnEl
 * @property {HTMLButtonElement} presetMinimalBtnEl
 */

export class TelemetryView {
  /**
   * @param {TelemetryDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
    /** @private */
    this._visibleKeys = loadVisibleFieldKeys();
    /** @private */
    this._isEditing = false;
    /** @private @type {import("./telemetry-client.js").TelemetryFrame | null} */
    this._lastFrame = null;
    /** @private @type {Map<string, { cellEl: HTMLElement, valueEl: HTMLElement }>} */
    this._cells = new Map();
    /** @private @type {Map<string, HTMLButtonElement>} */
    this._pickerButtons = new Map();

    const doc = document;
    const altTrack = doc.getElementById("alt-tape-track");
    const spdTrack = doc.getElementById("spd-tape-track");
    const headingTrack = doc.getElementById("heading-tape-track");

    /** @private @type {Map<string, Element | null>} */
    this._extra = new Map([
      ["battBig", doc.getElementById("batt-percent-big")],
      ["battArc", doc.getElementById("batt-arc")],
      ["hdgValue", doc.getElementById("hdg-value")],
      ["hdgCardinal", doc.getElementById("hdg-cardinal")],
      ["attRotor", doc.getElementById("att-rotor")],
      ["attPointer", doc.getElementById("att-roll-pointer")],
      ["attLadder", doc.getElementById("att-ladder")],
      ["attMarks", doc.getElementById("att-roll-marks")],
      ["attDigital", doc.getElementById("att-digital-readout")],
    ]);

    buildAttitudeLadder(
      /** @type {SVGGElement | null} */ (this._extra.get("attLadder")),
    );
    buildRollMarks(
      /** @type {SVGGElement | null} */ (this._extra.get("attMarks")),
      ATTITUDE_RADIUS_PX,
    );
    setAttitude(
      /** @type {SVGGElement | null} */ (this._extra.get("attRotor")),
      /** @type {SVGElement | null} */ (this._extra.get("attPointer")),
      null,
      null,
    );

    /** @private */
    this._altTape = altTrack ? new Tape(altTrack, ALT_TAPE) : null;
    /** @private */
    this._spdTape = spdTrack ? new Tape(spdTrack, SPEED_TAPE) : null;
    /** @private */
    this._headingTape = headingTrack
      ? new HeadingTape(headingTrack, HEADING_PX_PER_DEGREE)
      : null;

    this._buildReadoutCells();
    this._buildEditorPanel();
    this._bindEditorEvents();
    this._syncVisibility();
  }

  /**
   * Render one 10 Hz telemetry frame.
   *
   * @param {import("./telemetry-client.js").TelemetryFrame} frame
   */
  renderFrame(frame) {
    this._lastFrame = frame;
    this._renderLink(frame.link_state, LINK_NOTES[frame.link_state]);
    this._renderReadoutValues(frame);
    if (frame.vehicle) {
      this._renderVehicleSummaryAndHud(frame.vehicle);
    }
  }

  /** Show that the backend itself is unreachable (not just the vehicle). */
  renderBackendDown() {
    this._renderLink("disconnected", BACKEND_DOWN_NOTE);
  }

  /** @private */
  _buildReadoutCells() {
    const fragment = document.createDocumentFragment();
    for (const spec of TELEMETRY_FIELDS) {
      const cell = document.createElement("div");
      cell.className = spec.fullWidth ? "readout readout-mode" : "readout";
      cell.dataset.fieldKey = spec.key;

      const dt = document.createElement("dt");
      dt.textContent = spec.label;

      const dd = document.createElement("dd");
      const valSpan = document.createElement("span");
      valSpan.className =
        spec.kind === "text"
          ? "readout-value readout-text"
          : spec.kind === "coord"
            ? "readout-value readout-coord"
            : "readout-value";
      valSpan.textContent = "—";
      dd.appendChild(valSpan);

      if (spec.unit) {
        const unitSpan = document.createElement("span");
        unitSpan.className = "unit";
        unitSpan.textContent = spec.unit;
        dd.appendChild(unitSpan);
      }

      cell.append(dt, dd);
      fragment.appendChild(cell);
      this._cells.set(spec.key, { cellEl: cell, valueEl: valSpan });
    }
    this._el.readoutsEl.replaceChildren(fragment);
  }

  /** @private */
  _buildEditorPanel() {
    const fragment = document.createDocumentFragment();
    for (const group of TELEMETRY_FIELD_GROUPS) {
      const fieldsInGroup = TELEMETRY_FIELDS.filter(
        (item) => item.group === group.id,
      );
      const section = document.createElement("div");
      section.className = "tm-editor-group";

      const title = document.createElement("h3");
      title.className = "tm-editor-group-title";
      title.textContent = group.title;

      const list = document.createElement("div");
      list.className = "tm-editor-chips";

      for (const spec of fieldsInGroup) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "tm-field-chip";
        btn.dataset.fieldKey = spec.key;
        btn.setAttribute("aria-pressed", String(this._visibleKeys.has(spec.key)));

        const dot = document.createElement("span");
        dot.className = "tm-field-dot";
        dot.setAttribute("aria-hidden", "true");

        const label = document.createElement("span");
        label.textContent = spec.unit
          ? `${spec.label} (${spec.unit})`
          : spec.label;

        btn.append(dot, label);
        btn.addEventListener("click", () => {
          this._toggleField(spec.key);
        });
        list.appendChild(btn);
        this._pickerButtons.set(spec.key, btn);
      }

      section.append(title, list);
      fragment.appendChild(section);
    }
    this._el.editorGroupsEl.replaceChildren(fragment);
  }

  /** @private */
  _bindEditorEvents() {
    this._el.editBtnEl.addEventListener("click", () => {
      this._isEditing = !this._isEditing;
      this._el.editorPanelEl.hidden = !this._isEditing;
      this._el.editBtnEl.dataset.active = String(this._isEditing);
      this._el.editBtnEl.setAttribute("aria-expanded", String(this._isEditing));
      this._el.editBtnLabelEl.textContent = this._isEditing ? "Done" : "Edit";
    });

    this._el.presetDefaultBtnEl.addEventListener("click", () => {
      this._applyPreset(
        TELEMETRY_FIELDS.filter((f) => f.defaultVisible).map((f) => f.key),
      );
    });
    this._el.presetAllBtnEl.addEventListener("click", () => {
      this._applyPreset(TELEMETRY_FIELDS.map((f) => f.key));
    });
    this._el.presetMinimalBtnEl.addEventListener("click", () => {
      this._applyPreset(
        TELEMETRY_FIELDS.filter((f) => f.minimalVisible).map((f) => f.key),
      );
    });
  }

  /**
   * @private
   * @param {string} key
   */
  _toggleField(key) {
    if (this._visibleKeys.has(key)) {
      if (this._visibleKeys.size <= 1) {
        return;
      }
      this._visibleKeys.delete(key);
    } else {
      this._visibleKeys.add(key);
    }
    saveVisibleFieldKeys(this._visibleKeys);
    this._syncVisibility();
    if (this._lastFrame) {
      this._renderReadoutValues(this._lastFrame);
    }
  }

  /**
   * @private
   * @param {string[]} keys
   */
  _applyPreset(keys) {
    this._visibleKeys = new Set(keys);
    saveVisibleFieldKeys(this._visibleKeys);
    this._syncVisibility();
    if (this._lastFrame) {
      this._renderReadoutValues(this._lastFrame);
    }
  }

  /** @private */
  _syncVisibility() {
    for (const [key, entry] of this._cells) {
      entry.cellEl.hidden = !this._visibleKeys.has(key);
    }
    for (const [key, btn] of this._pickerButtons) {
      const selected = this._visibleKeys.has(key);
      btn.dataset.selected = String(selected);
      btn.setAttribute("aria-pressed", String(selected));
    }
    this._el.editorCountEl.textContent =
      `${this._visibleKeys.size} / ${TELEMETRY_FIELDS.length} visible`;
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
   * @param {import("./telemetry-client.js").TelemetryFrame} frame
   */
  _renderReadoutValues(frame) {
    for (const spec of TELEMETRY_FIELDS) {
      if (!this._visibleKeys.has(spec.key)) {
        continue;
      }
      const entry = this._cells.get(spec.key);
      if (entry) {
        entry.valueEl.textContent = spec.format(frame);
      }
    }
  }

  /**
   * @private
   * @param {import("./telemetry-client.js").VehicleDto} vehicle
   */
  _renderVehicleSummaryAndHud(vehicle) {
    const rollDeg = toDegrees(vehicle.roll_rad);
    const pitchDeg = toDegrees(vehicle.pitch_rad);
    const headingDeg = toHeadingDegrees(vehicle.yaw_rad);

    this._el.armedEl.textContent = vehicle.is_armed ? "ARMED" : "DISARMED";
    this._el.armedEl.dataset.tone = vehicle.is_armed ? "danger" : "safe";
    this._el.batteryVoltageEl.textContent = formatNumber(
      vehicle.battery_voltage_v,
      VOLTAGE_DECIMALS,
    );

    this._altTape?.update(vehicle.relative_altitude_m);
    this._spdTape?.update(vehicle.ground_speed_mps);
    this._headingTape?.update(headingDeg);

    setAttitude(
      /** @type {SVGGElement | null} */ (this._extra.get("attRotor")),
      /** @type {SVGElement | null} */ (this._extra.get("attPointer")),
      rollDeg,
      pitchDeg,
    );

    const attDigital = this._extra.get("attDigital");
    if (attDigital) {
      attDigital.textContent =
        `R ${formatSignedAngle(rollDeg)} · P ${formatSignedAngle(pitchDeg)}`;
    }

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
        headingDeg === null
          ? "---"
          : String(Math.round(headingDeg)).padStart(3, "0");
    }
    const hdgCardinal = this._extra.get("hdgCardinal");
    if (hdgCardinal) {
      hdgCardinal.textContent = toCardinal(headingDeg);
    }
  }
}

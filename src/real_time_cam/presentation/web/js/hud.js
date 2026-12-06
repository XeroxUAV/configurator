// @ts-check
/**
 * Heads-up-display instruments: scrolling altitude/speed tapes, the heading
 * ribbon, the artificial horizon (attitude indicator), and the battery arc.
 *
 * Pure SVG/DOM geometry with zero network access and zero external assets.
 */

/** Circumference of the battery arc (r = 46), used for the dash offset. */
const BATTERY_ARC_LENGTH = 2 * Math.PI * 46;

/** Battery tone thresholds in percent. */
const BATTERY_WARN_PERCENT = 40;
const BATTERY_DANGER_PERCENT = 20;

/** Pitch pixels per degree of pitch in the attitude indicator. */
const ATTITUDE_PX_PER_DEGREE = 1.9;
const MAX_DISPLAY_PITCH_DEG = 50;

/** Degrees of roll covered by the roll scale ticks. */
const ROLL_SCALE_TICKS_DEG = Object.freeze([
  -60, -45, -30, -20, -10, 0, 10, 20, 30, 45, 60,
]);
const ROLL_MAJOR_ANGLES_DEG = new Set([-60, -45, -30, 0, 30, 45, 60]);

/** Heading ribbon geometry. */
const HEADING_SPAN_DEG = 360;
const HEADING_COPIES = 3;
const HEADING_TICK_STEP_DEG = 5;
const HEADING_MAJOR_STEP_DEG = 30;

/**
 * Create an SVG element in the same XML namespace as an existing SVG parent.
 *
 * @param {SVGElement} parentEl
 * @param {string} tagName
 * @returns {SVGElement}
 */
function createSvgChild(parentEl, tagName) {
  const ns = parentEl.namespaceURI;
  if (!ns) {
    throw new Error("Expected an SVG element with a valid namespaceURI.");
  }
  return /** @type {SVGElement} */ (document.createElementNS(ns, tagName));
}

/**
 * @typedef {Object} TapeOptions
 * @property {number} pxPerUnit Vertical pixels per one unit of value.
 * @property {number} step Unit gap between minor ticks.
 * @property {number} majorStep Unit gap between labelled ticks.
 * @property {number} min Lowest value worth drawing.
 * @property {number} max Highest value worth drawing.
 * @property {number} [decimals] Decimal places on labels.
 */

/**
 * A vertically scrolling instrument tape (altitude, ground speed).
 * Ticks are laid out once in absolute position, then the track is translated.
 */
export class Tape {
  /**
   * @param {HTMLElement} trackEl
   * @param {TapeOptions} options
   */
  constructor(trackEl, options) {
    this._el = trackEl;
    this._options = options;
    this._buildTicks();
  }

  /** Lay out every tick once; values never change, only the offset does. */
  _buildTicks() {
    const { min, max, step, majorStep, pxPerUnit, decimals = 0 } = this._options;
    const fragment = document.createDocumentFragment();
    for (let value = min; value <= max + 1e-6; value += step) {
      const isMajor = Math.abs(value % majorStep) < 1e-6;
      const tick = document.createElement("span");
      tick.style.bottom = `${(value - min) * pxPerUnit}px`;
      tick.dataset.major = String(isMajor);
      tick.textContent = isMajor ? value.toFixed(decimals) : "";
      fragment.appendChild(tick);
    }
    this._el.replaceChildren(fragment);
  }

  /**
   * Scroll the tape so the current value sits on the fixed caret.
   *
   * @param {number | null} value
   */
  update(value) {
    if (value === null || !Number.isFinite(value)) {
      this._el.style.transform = "translateY(0px)";
      this._el.style.opacity = "0.35";
      return;
    }
    this._el.style.opacity = "1";
    const { min, max, pxPerUnit } = this._options;
    const parent = this._el.parentElement;
    const centerPx = parent ? parent.clientHeight / 2 : 0;
    const clamped = Math.min(Math.max(value, min), max);
    const offsetFromMinPx = (clamped - min) * pxPerUnit;
    this._el.style.transform = `translateY(${offsetFromMinPx - centerPx}px)`;
  }
}

/**
 * Horizontal compass ribbon that keeps the current heading under the caret.
 */
export class HeadingTape {
  /**
   * @param {HTMLElement} trackEl
   * @param {number} pxPerDegree
   */
  constructor(trackEl, pxPerDegree) {
    this._el = trackEl;
    this._pxPerDegree = pxPerDegree;
    this._buildTicks();
  }

  /** @private */
  _buildTicks() {
    const fragment = document.createDocumentFragment();
    for (let copy = 0; copy < HEADING_COPIES; copy += 1) {
      for (let deg = 0; deg < HEADING_SPAN_DEG; deg += HEADING_TICK_STEP_DEG) {
        const x = (copy * HEADING_SPAN_DEG + deg) * this._pxPerDegree;
        const tick = document.createElement("span");
        tick.style.left = `${x}px`;
        const isMajor = deg % HEADING_MAJOR_STEP_DEG === 0;
        tick.dataset.major = String(isMajor);
        fragment.appendChild(tick);
        if (isMajor) {
          const label = document.createElement("em");
          label.style.left = `${x}px`;
          label.textContent = cardinalLabel(deg);
          fragment.appendChild(label);
        }
      }
    }
    this._el.replaceChildren(fragment);
  }

  /**
   * @param {number | null} headingDeg Heading in `[0, 360)` degrees.
   */
  update(headingDeg) {
    if (headingDeg === null || !Number.isFinite(headingDeg)) {
      this._el.style.opacity = "0.35";
      return;
    }
    this._el.style.opacity = "1";
    const parent = this._el.parentElement;
    const centerPx = parent ? parent.clientWidth / 2 : 0;
    const wrapped = ((headingDeg % HEADING_SPAN_DEG) + HEADING_SPAN_DEG) % HEADING_SPAN_DEG;
    const middleOffsetPx = HEADING_SPAN_DEG * this._pxPerDegree;
    this._el.style.transform = `translateX(${
      centerPx - wrapped * this._pxPerDegree - middleOffsetPx
    }px)`;
  }
}

/**
 * Turn a heading into a short compass label (`N`, `NE`, `030`, …).
 *
 * @param {number} headingDeg
 * @returns {string}
 */
export function cardinalLabel(headingDeg) {
  const normalized = ((headingDeg % HEADING_SPAN_DEG) + HEADING_SPAN_DEG) % HEADING_SPAN_DEG;
  const cardinals = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  if (normalized % HEADING_MAJOR_STEP_DEG === 0) {
    return normalized % 45 === 0
      ? cardinals[normalized / 45]
      : String(normalized).padStart(3, "0");
  }
  return String(Math.round(normalized)).padStart(3, "0");
}

/**
 * Draw the pitch ladder rungs and degree numerals inside the attitude indicator.
 *
 * @param {SVGGElement | null} ladderEl
 */
export function buildAttitudeLadder(ladderEl) {
  if (!ladderEl) {
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const pitch of [-30, -20, -10, 10, 20, 30]) {
    const y = 100 - pitch * ATTITUDE_PX_PER_DEGREE;
    const isMajor = pitch % 20 === 0 || Math.abs(pitch) === 10;
    const halfWidth = Math.abs(pitch) >= 20 ? 24 : 15;
    const line = createSvgChild(ladderEl, "line");
    line.setAttribute("x1", String(100 - halfWidth));
    line.setAttribute("x2", String(100 + halfWidth));
    line.setAttribute("y1", String(y));
    line.setAttribute("y2", String(y));
    if (pitch < 0) {
      line.setAttribute("stroke-dasharray", "4 3");
    }
    fragment.appendChild(line);

    if (isMajor) {
      const label = createSvgChild(ladderEl, "text");
      label.setAttribute("x", String(100 + halfWidth + 4));
      label.setAttribute("y", String(y + 2.6));
      label.setAttribute("class", "att-ladder-label");
      label.textContent = String(Math.abs(pitch));
      fragment.appendChild(label);
    }
  }
  ladderEl.replaceChildren(fragment);
}

/**
 * Draw the bank-angle scale ticks around the bezel once.
 *
 * @param {SVGGElement | null} marksEl
 * @param {number} radius
 */
export function buildRollMarks(marksEl, radius) {
  if (!marksEl) {
    return;
  }
  const fragment = document.createDocumentFragment();
  for (const deg of ROLL_SCALE_TICKS_DEG) {
    const radians = ((deg - 90) * Math.PI) / 180;
    const outer = radius;
    const isMajor = ROLL_MAJOR_ANGLES_DEG.has(deg);
    const inner = outer - (isMajor ? 9 : 5);
    const line = createSvgChild(marksEl, "line");
    line.setAttribute("x1", String(100 + Math.cos(radians) * outer));
    line.setAttribute("y1", String(100 + Math.sin(radians) * outer));
    line.setAttribute("x2", String(100 + Math.cos(radians) * inner));
    line.setAttribute("y2", String(100 + Math.sin(radians) * inner));
    line.dataset.major = String(isMajor);
    fragment.appendChild(line);
  }
  marksEl.replaceChildren(fragment);
}

/**
 * Drive the artificial horizon using deterministic SVG user-space transforms.
 *
 * Using native SVG `transform="rotate(deg 100 100) translate(0 dy)"` avoids
 * WebKit/Chromium CSS `transform-box: view-box` bugs inside `<clipPath>`.
 *
 * @param {SVGGElement | null} rotorEl
 * @param {SVGElement | null} rollPointerEl
 * @param {number | null} rollDeg
 * @param {number | null} pitchDeg
 */
export function setAttitude(rotorEl, rollPointerEl, rollDeg, pitchDeg) {
  const hasSignal =
    rollDeg !== null &&
    pitchDeg !== null &&
    Number.isFinite(rollDeg) &&
    Number.isFinite(pitchDeg);
  const safeRoll = hasSignal ? /** @type {number} */ (rollDeg) : 0;
  const clampedPitch = hasSignal
    ? Math.max(
        -MAX_DISPLAY_PITCH_DEG,
        Math.min(MAX_DISPLAY_PITCH_DEG, /** @type {number} */ (pitchDeg)),
      )
    : 0;
  const pitchOffsetPx = clampedPitch * ATTITUDE_PX_PER_DEGREE;

  if (rotorEl) {
    rotorEl.setAttribute(
      "transform",
      `rotate(${(-safeRoll).toFixed(2)} 100 100) translate(0 ${pitchOffsetPx.toFixed(2)})`,
    );
    rotorEl.dataset.online = String(hasSignal);
  }
  if (rollPointerEl) {
    rollPointerEl.setAttribute(
      "transform",
      `rotate(${safeRoll.toFixed(2)} 100 100)`,
    );
    rollPointerEl.dataset.online = String(hasSignal);
  }
}

/**
 * Fill the battery arc and pick its warning tone.
 *
 * @param {SVGCircleElement | null} arcEl
 * @param {number | null} percent
 */
export function setBatteryArc(arcEl, percent) {
  if (!arcEl) {
    return;
  }
  const clamped = percent === null ? null : Math.min(Math.max(percent, 0), 100);
  const ratio = clamped === null ? 0 : clamped / 100;
  arcEl.style.strokeDashoffset = String(BATTERY_ARC_LENGTH * (1 - ratio));
  if (clamped === null) {
    delete arcEl.dataset.tone;
    return;
  }
  if (clamped <= BATTERY_DANGER_PERCENT) {
    arcEl.dataset.tone = "danger";
    return;
  }
  if (clamped <= BATTERY_WARN_PERCENT) {
    arcEl.dataset.tone = "warn";
    return;
  }
  delete arcEl.dataset.tone;
}

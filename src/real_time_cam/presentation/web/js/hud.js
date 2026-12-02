// @ts-check
/**
 * Heads-up-display instruments: scrolling altitude/speed tapes, the heading
 * ribbon, the attitude indicator and the battery arc.
 *
 * Everything here is pure SVG/DOM geometry with no network access, so the
 * station keeps working on an isolated lab LAN with zero external assets.
 */

const SVG_NS = "http://www.w3.org/2000/svg";

/** Circumference of the battery arc (r = 46), used for the dash offset. */
const BATTERY_ARC_LENGTH = 2 * Math.PI * 46;

/** Battery tone thresholds in percent. */
const BATTERY_WARN_PERCENT = 40;
const BATTERY_DANGER_PERCENT = 20;

/** Pitch pixels per degree of pitch in the attitude indicator. */
const ATTITUDE_PX_PER_DEGREE = 1.9;

/** Degrees of roll covered by the roll scale ticks. */
const ROLL_SCALE_HALF_RANGE_DEG = 60;
const ROLL_SCALE_STEP_DEG = 10;
const ROLL_MAJOR_STEP_DEG = 30;

/** Heading ribbon geometry. */
const HEADING_SPAN_DEG = 360;
const HEADING_COPIES = 3;
const HEADING_TICK_STEP_DEG = 5;
const HEADING_MAJOR_STEP_DEG = 30;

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
    this._heightPx = (max - min) * pxPerUnit;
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
    const { pxPerUnit } = this._options;
    const parent = this._el.parentElement;
    const centerPx = parent ? parent.clientHeight / 2 : 0;
    const clamped = Math.min(
      Math.max(value, this._options.min),
      this._options.max,
    );
    this._el.style.transform = `translateY(${centerPx - clamped * pxPerUnit}px)`;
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
 * Turn a heading into a short compass label (`N`, `NE`, `045`, …).
 *
 * @param {number} headingDeg
 * @returns {string}
 */
export function cardinalLabel(headingDeg) {
  const normalized = ((headingDeg % HEADING_SPAN_DEG) + HEADING_SPAN_DEG) % HEADING_SPAN_DEG;
  const cardinals = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  if (normalized % HEADING_MAJOR_STEP_DEG === 0) {
    return normalized % 45 === 0 ? cardinals[normalized / 45] : String(normalized).padStart(3, "0");
  }
  return String(Math.round(normalized)).padStart(3, "0");
}

/**
 * Draw the fixed pitch ladder inside the attitude indicator once.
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
    const halfWidth = pitch % 20 === 0 ? 26 : 16;
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("x1", String(100 - halfWidth));
    line.setAttribute("x2", String(100 + halfWidth));
    line.setAttribute("y1", String(y));
    line.setAttribute("y2", String(y));
    fragment.appendChild(line);
  }
  ladderEl.replaceChildren(fragment);
}

/**
 * Draw the roll scale ticks around the bezel once.
 *
 * @param {SVGGElement | null} marksEl
 * @param {number} radius
 */
export function buildRollMarks(marksEl, radius) {
  if (!marksEl) {
    return;
  }
  const fragment = document.createDocumentFragment();
  for (
    let deg = -ROLL_SCALE_HALF_RANGE_DEG;
    deg <= ROLL_SCALE_HALF_RANGE_DEG;
    deg += ROLL_SCALE_STEP_DEG
  ) {
    const radians = ((deg - 90) * Math.PI) / 180;
    const outer = radius;
    const isMajor = Math.abs(deg % ROLL_MAJOR_STEP_DEG) < 1e-6;
    const inner = outer - (isMajor ? 9 : 5);
    const line = document.createElementNS(SVG_NS, "line");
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
 * Roll the artificial horizon and shift it for the current pitch.
 *
 * @param {SVGGElement | null} rotorEl
 * @param {SVGGElement | null} rollPointerEl
 * @param {number | null} rollDeg
 * @param {number | null} pitchDeg
 */
export function setAttitude(rotorEl, rollPointerEl, rollDeg, pitchDeg) {
  const safeRoll = rollDeg ?? 0;
  const safePitch = pitchDeg ?? 0;
  if (rotorEl) {
    rotorEl.style.transform = `rotate(${-safeRoll}deg) translateY(${
      safePitch * ATTITUDE_PX_PER_DEGREE
    }px)`;
  }
  if (rollPointerEl) {
    rollPointerEl.style.transform = `rotate(${safeRoll}deg)`;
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

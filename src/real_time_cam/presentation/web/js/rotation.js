// @ts-check
/**
 * Browser-side video rotation for the operator viewport.
 * Rotates what the operator sees only; the encoded RTSP stream is untouched.
 */

/** Clockwise rotation steps in degrees. */
export const ROTATION_STEPS_DEG = Object.freeze([0, 90, 180, 270]);

/** Degrees in a half turn, used to detect portrait orientation. */
const HALF_TURN_DEG = 180;

/**
 * Return the next rotation in the clockwise cycle.
 *
 * @param {number} currentDeg Current rotation in degrees.
 * @returns {number} Next rotation in degrees.
 */
export function nextRotationDeg(currentDeg) {
  const index = ROTATION_STEPS_DEG.indexOf(currentDeg);
  const safeIndex = index === -1 ? 0 : index;
  return ROTATION_STEPS_DEG[(safeIndex + 1) % ROTATION_STEPS_DEG.length];
}

/**
 * Compute the extra scale keeping a rotated `object-fit: contain` video visible.
 *
 * @typedef {Object} RotationFitInput
 * @property {number} stageWidthPx Stage width in pixels.
 * @property {number} stageHeightPx Stage height in pixels.
 * @property {number} videoWidthPx Decoded video width in pixels.
 * @property {number} videoHeightPx Decoded video height in pixels.
 * @property {number} rotationDeg Rotation in degrees.
 *
 * @param {RotationFitInput} input
 * @returns {number} Scale multiplier (1 means no extra scaling).
 */
export function computeRotationScale(input) {
  const { stageWidthPx, stageHeightPx, videoWidthPx, videoHeightPx, rotationDeg } = input;
  if (stageWidthPx <= 0 || stageHeightPx <= 0 || videoWidthPx <= 0 || videoHeightPx <= 0) {
    return 1;
  }
  const isQuarterTurn = rotationDeg % HALF_TURN_DEG !== 0;
  const contentWidthPx = isQuarterTurn ? videoHeightPx : videoWidthPx;
  const contentHeightPx = isQuarterTurn ? videoWidthPx : videoHeightPx;
  const containScale = Math.min(stageWidthPx / videoWidthPx, stageHeightPx / videoHeightPx);
  const fitScale = Math.min(stageWidthPx / contentWidthPx, stageHeightPx / contentHeightPx);
  return fitScale / containScale;
}

/**
 * @typedef {Object} RotationDomElements
 * @property {HTMLVideoElement} videoEl
 * @property {HTMLElement} stageEl
 * @property {HTMLButtonElement} buttonEl
 * @property {HTMLElement | null} [valueEl] Optional element showing only the angle.
 * @property {string} label Button tooltip label.
 */

export class VideoRotationController {
  /**
   * @param {RotationDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
    this._rotationDeg = ROTATION_STEPS_DEG[0];
    this.refresh();
  }

  /** @returns {number} Current rotation in degrees. */
  get rotationDeg() {
    return this._rotationDeg;
  }

  /**
   * Advance to the next rotation step and repaint. Command, not query.
   */
  cycleRotation() {
    this._rotationDeg = nextRotationDeg(this._rotationDeg);
    this.refresh();
  }

  /**
   * Recompute transform after a resize, new stream, or rotation change.
   */
  refresh() {
    const scale = computeRotationScale({
      stageWidthPx: this._el.stageEl.clientWidth,
      stageHeightPx: this._el.stageEl.clientHeight,
      videoWidthPx: this._el.videoEl.videoWidth,
      videoHeightPx: this._el.videoEl.videoHeight,
      rotationDeg: this._rotationDeg,
    });
    this._el.videoEl.style.transform = `rotate(${this._rotationDeg}deg) scale(${scale})`;
    this._el.buttonEl.title = `${this._el.label} (${this._rotationDeg}°)`;
    if (this._el.valueEl) {
      this._el.valueEl.textContent = `${this._rotationDeg}°`;
      return;
    }
    this._el.buttonEl.textContent = `${this._el.label}: ${this._rotationDeg}°`;
  }
}

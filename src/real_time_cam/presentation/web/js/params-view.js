// @ts-check
/**
 * Guarded Flight-Controller Parameter Configurator view, live current-value
 * readout boxes, and single-shot disarmed Compass Reset controller.
 */

/** @type {Readonly<Record<string, string>>} */
export const CATEGORY_LABELS = Object.freeze({
  all: "All parameters",
  flight_modes: "Modes & pilot feel",
  navigation: "Navigation & loiter",
  rtl_and_fence: "Return & geofence",
  failsafes: "Battery & radio failsafes",
  notifications: "Buzzer & audio",
});

const CATEGORY_ORDER = Object.freeze([
  "all",
  "flight_modes",
  "navigation",
  "rtl_and_fence",
  "failsafes",
  "notifications",
]);

const ACCESS_MODE_GUARDED_WRITE = "guarded_write";
const LINK_STATE_ONLINE = "online";
const ACTION_CONFIRM_WINDOW_MS = 4000;
const POST_RESET_PARAM_RELOAD_MS = 3800;
const SILENCE_BUZZER_DEFAULT_LABEL = "Silence Buzzer · Soft-Reset";
const SILENCE_BUZZER_CONFIRM_LABEL = "Soft-reset FC? Click again";
const COMPASS_RESET_DEFAULT_LABEL = "Reset Compass (0° N)";
const COMPASS_RESET_CONFIRM_LABEL = "Nose facing North? Click again";
const FLOAT_MATCH_TOLERANCE = 1e-3;

/**
 * Format a numeric parameter value cleanly without float32 noise.
 *
 * @param {number | null} value
 * @param {number} step
 * @returns {string}
 */
export function formatParamNumber(value, step) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  const decimals = step < 1 ? 1 : 0;
  return value.toFixed(decimals);
}

/**
 * Resolve the human-readable option label for an enum-coded parameter value.
 *
 * @param {ParamCatalogItem} item
 * @param {number | null} value
 * @returns {string | null}
 */
function findChoiceLabel(item, value) {
  if (value === null || item.choices.length === 0) {
    return null;
  }
  const match = item.choices.find(
    (choice) => Math.abs(choice.value - value) <= FLOAT_MATCH_TOLERANCE,
  );
  return match ? match.label_fa : null;
}

/**
 * @typedef {Object} ParamChoiceItem
 * @property {number} value
 * @property {string} label_fa
 *
 * @typedef {Object} ParamCatalogItem
 * @property {string} param_id
 * @property {string} category
 * @property {string} title_fa
 * @property {string} description_fa
 * @property {string} unit
 * @property {number} min_value
 * @property {number} max_value
 * @property {number} step
 * @property {number} default_value
 * @property {ParamChoiceItem[]} choices
 * @property {number | null} current_value
 *
 * @typedef {Object} ParamCatalogPayload
 * @property {string} access_mode
 * @property {string} link_state
 * @property {boolean | null} is_armed
 * @property {ParamCatalogItem[]} parameters
 *
 * @typedef {Object} ParamsDomElements
 * @property {HTMLElement} accessBadgeEl
 * @property {HTMLElement} statusNoteEl
 * @property {HTMLInputElement} propsOffCheckboxEl
 * @property {HTMLButtonElement} refreshBtnEl
 * @property {HTMLButtonElement} silenceBuzzerBtnEl
 * @property {HTMLElement} silenceBuzzerLabelEl
 * @property {HTMLButtonElement} paramsSilenceBuzzerBtnEl
 * @property {HTMLElement} paramsSilenceBuzzerLabelEl
 * @property {HTMLButtonElement} compassResetBtnEl
 * @property {HTMLElement} compassResetLabelEl
 * @property {HTMLButtonElement} paramsCompassResetBtnEl
 * @property {HTMLElement} paramsCompassResetLabelEl
 * @property {HTMLElement} telemetryNoteEl
 * @property {HTMLElement} categoryTabsEl
 * @property {HTMLElement} gridEl
 */

export class ParamsConfiguratorView {
  /**
   * @param {ParamsDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
    /** @private @type {ParamCatalogItem[]} */
    this._items = [];
    /** @private */
    this._activeCategory = "all";
    /** @private */
    this._accessMode = "read_only";
    /** @private */
    this._linkState = "disconnected";
    /** @private @type {boolean | null} */
    this._isArmed = null;
    /** @private */
    this._isBusy = false;
    /** @private */
    this._isSilenceConfirming = false;
    /** @private @type {number | null} */
    this._silenceTimerId = null;
    /** @private */
    this._isCompassConfirming = false;
    /** @private @type {number | null} */
    this._compassTimerId = null;

    this._el.propsOffCheckboxEl.addEventListener("change", () => {
      this._refreshInterlockState();
    });
    this._el.refreshBtnEl.addEventListener("click", () => {
      void this.refreshFromFc();
    });
    this._el.silenceBuzzerBtnEl.addEventListener("click", () => {
      this._handleSilenceBuzzerClick();
    });
    this._el.paramsSilenceBuzzerBtnEl.addEventListener("click", () => {
      this._handleSilenceBuzzerClick();
    });
    this._el.compassResetBtnEl.addEventListener("click", () => {
      this._handleCompassResetClick();
    });
    this._el.paramsCompassResetBtnEl.addEventListener("click", () => {
      this._handleCompassResetClick();
    });
  }

  /**
   * Load initial parameter catalog from the backend.
   *
   * @returns {Promise<void>}
   */
  async loadCatalog() {
    try {
      const response = await fetch("./api/params");
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      /** @type {ParamCatalogPayload} */
      const payload = await response.json();
      this._applyCatalogPayload(payload);
    } catch {
      this._setNote(
        "Could not load the parameter catalog from the ground station.",
        "error",
      );
    }
  }

  /**
   * Actively request fresh PARAM_VALUE readings from the flight controller.
   *
   * @returns {Promise<void>}
   */
  async refreshFromFc() {
    if (this._isBusy) {
      return;
    }
    this._isBusy = true;
    this._refreshInterlockState();
    this._setNote("Reading live values from the flight controller…", "pending");
    try {
      const response = await fetch("./api/params/refresh", { method: "POST" });
      const data = await response.json();
      if (!response.ok) {
        this._setNote(data.detail ?? "Re-read failed.", "error");
        return;
      }
      this._applyCatalogPayload(data);
      this._setNote("Parameter values refreshed from the flight controller.", "ok");
    } catch {
      this._setNote("Lost the server connection while reading parameters.", "error");
    } finally {
      this._isBusy = false;
      this._refreshInterlockState();
    }
  }

  /**
   * Keep arming and link safety state synchronized with the live 10 Hz WebSocket.
   *
   * @param {{ link_state: string, vehicle: { is_armed: boolean } | null }} frame
   */
  syncTelemetryFrame(frame) {
    this._linkState = frame.link_state;
    this._isArmed = frame.vehicle ? Boolean(frame.vehicle.is_armed) : null;
    this._refreshInterlockState();
  }

  /**
   * @private
   * @param {ParamCatalogPayload} payload
   */
  _applyCatalogPayload(payload) {
    this._accessMode = payload.access_mode;
    this._linkState = payload.link_state;
    this._isArmed = payload.is_armed;
    this._items = payload.parameters;
    this._renderCategoryTabs();
    this._renderCards();
    this._refreshInterlockState();
  }

  /** @private */
  _canResetCompassNow() {
    if (this._isBusy) {
      return false;
    }
    return this._linkState === LINK_STATE_ONLINE && this._isArmed === false;
  }

  /** @private */
  _canWriteParamNow() {
    return (
      !this._isBusy &&
      this._accessMode === ACCESS_MODE_GUARDED_WRITE &&
      this._linkState === LINK_STATE_ONLINE &&
      this._isArmed === false &&
      this._el.propsOffCheckboxEl.checked
    );
  }

  /** @private */
  _refreshInterlockState() {
    this._el.refreshBtnEl.disabled = this._isBusy;
    const badge = this._el.accessBadgeEl;
    if (this._accessMode !== ACCESS_MODE_GUARDED_WRITE) {
      badge.textContent = "Read-only · needs --enable-param-writes";
      badge.dataset.state = "connecting";
    } else if (this._isArmed === true) {
      badge.textContent = "Interlock: motors are ARMED";
      badge.dataset.state = "error";
    } else if (this._linkState !== LINK_STATE_ONLINE) {
      badge.textContent = "Interlock: FC link down or stale";
      badge.dataset.state = "error";
    } else if (!this._el.propsOffCheckboxEl.checked) {
      badge.textContent = "Interlock: confirm propellers are off";
      badge.dataset.state = "idle";
    } else {
      badge.textContent = "Ready to write safely";
      badge.dataset.state = "live";
    }

    const canRunDisarmedAction = this._canResetCompassNow();
    if (!canRunDisarmedAction) {
      this._resetSilenceConfirm();
      this._resetCompassConfirm();
    }
    this._el.silenceBuzzerBtnEl.disabled = !canRunDisarmedAction;
    this._el.paramsSilenceBuzzerBtnEl.disabled = !canRunDisarmedAction;
    this._el.compassResetBtnEl.disabled = !canRunDisarmedAction;
    this._el.paramsCompassResetBtnEl.disabled = !canRunDisarmedAction;

    const canWrite = this._canWriteParamNow();
    const buttons = this._el.gridEl.querySelectorAll("button[data-param-save]");
    for (const btn of buttons) {
      /** @type {HTMLButtonElement} */ (btn).disabled = !canWrite;
    }
  }

  /** @private */
  _renderCategoryTabs() {
    this._el.categoryTabsEl.replaceChildren();
    for (const catKey of CATEGORY_ORDER) {
      const count =
        catKey === "all"
          ? this._items.length
          : this._items.filter((item) => item.category === catKey).length;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "category-tab";
      btn.dataset.active = String(this._activeCategory === catKey);
      btn.textContent = `${CATEGORY_LABELS[catKey]} (${count})`;
      btn.addEventListener("click", () => {
        this._activeCategory = catKey;
        this._renderCategoryTabs();
        this._renderCards();
        this._refreshInterlockState();
      });
      this._el.categoryTabsEl.appendChild(btn);
    }
  }

  /** @private */
  _renderCards() {
    this._el.gridEl.replaceChildren();
    const visible =
      this._activeCategory === "all"
        ? this._items
        : this._items.filter((item) => item.category === this._activeCategory);
    for (const item of visible) {
      this._el.gridEl.appendChild(this._buildCardElement(item));
    }
  }

  /**
   * @private
   * @param {ParamCatalogItem} item
   * @returns {HTMLElement}
   */
  _buildCardElement(item) {
    const card = document.createElement("article");
    card.className = "param-card";

    const head = document.createElement("div");
    head.className = "param-card-head";
    const idCode = document.createElement("code");
    idCode.className = "param-id-chip";
    idCode.textContent = item.param_id;
    const catSpan = document.createElement("span");
    catSpan.className = "param-category-tag";
    catSpan.textContent = CATEGORY_LABELS[item.category] ?? item.category;
    head.append(idCode, catSpan);

    const title = document.createElement("h3");
    title.className = "param-title";
    title.textContent = item.title_fa;

    const desc = document.createElement("p");
    desc.className = "param-desc";
    desc.textContent = item.description_fa;

    const currentBox = this._buildCurrentValueBox(item);

    const metaRow = document.createElement("div");
    metaRow.className = "param-meta-row";
    const rangeCode = document.createElement("code");
    const minText = formatParamNumber(item.min_value, item.step);
    const maxText = formatParamNumber(item.max_value, item.step);
    const defaultText = formatParamNumber(item.default_value, item.step);
    rangeCode.textContent = `[${minText} .. ${maxText}]`;
    const rangeSpan = document.createElement("span");
    rangeSpan.append("Safe range: ", rangeCode);
    const defSpan = document.createElement("span");
    defSpan.append(`Default: ${defaultText} ${item.unit}`);
    metaRow.append(rangeSpan, defSpan);

    const controlRow = document.createElement("div");
    controlRow.className = "param-control-row";
    const inputControl = this._buildValueControl(item);

    const syncDirtyFlag = () => {
      const candidate = Number(inputControl.value);
      const isModified =
        item.current_value !== null &&
        Number.isFinite(candidate) &&
        Math.abs(candidate - item.current_value) > FLOAT_MATCH_TOLERANCE;
      card.dataset.dirty = String(isModified);
    };
    inputControl.addEventListener("input", syncDirtyFlag);
    inputControl.addEventListener("change", syncDirtyFlag);

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-primary param-save-btn";
    saveBtn.dataset.paramSave = item.param_id;
    saveBtn.textContent = "Write to FC";

    const feedback = document.createElement("p");
    feedback.className = "param-feedback";

    saveBtn.addEventListener("click", () => {
      const numericVal = Number(inputControl.value);
      void this._submitWrite(item, numericVal, feedback, currentBox, card);
    });

    controlRow.append(inputControl, saveBtn);
    card.append(head, title, desc, currentBox, metaRow, controlRow, feedback);
    return card;
  }

  /**
   * Build the dedicated live-value box inside each parameter card.
   *
   * @private
   * @param {ParamCatalogItem} item
   * @returns {HTMLElement}
   */
  _buildCurrentValueBox(item) {
    const box = document.createElement("div");
    box.className = "param-current-box";
    box.dataset.known = String(item.current_value !== null);

    const info = document.createElement("div");
    info.className = "param-current-info";
    const kicker = document.createElement("span");
    kicker.className = "param-current-kicker";
    kicker.textContent = "Current on FC";

    const sub = document.createElement("span");
    sub.className = "param-current-choice";
    const choiceLabel = findChoiceLabel(item, item.current_value);
    sub.textContent =
      item.current_value === null
        ? "Awaiting FC read…"
        : (choiceLabel ?? "Live controller value");
    info.append(kicker, sub);

    const pill = document.createElement("div");
    pill.className = "param-current-pill";
    const valStrong = document.createElement("strong");
    valStrong.className = "param-current-val";
    valStrong.textContent = formatParamNumber(item.current_value, item.step);
    const unitSpan = document.createElement("span");
    unitSpan.className = "param-current-unit";
    unitSpan.textContent = item.unit;
    pill.append(valStrong, unitSpan);

    box.append(info, pill);
    return box;
  }

  /**
   * @private
   * @param {ParamCatalogItem} item
   * @returns {HTMLInputElement | HTMLSelectElement}
   */
  _buildValueControl(item) {
    const initialValue = item.current_value ?? item.default_value;
    if (item.choices.length > 0) {
      const select = document.createElement("select");
      select.className = "param-select";
      for (const choice of item.choices) {
        const opt = document.createElement("option");
        opt.value = String(choice.value);
        opt.textContent = choice.label_fa;
        if (Math.abs(choice.value - initialValue) < FLOAT_MATCH_TOLERANCE) {
          opt.selected = true;
        }
        select.appendChild(opt);
      }
      return select;
    }
    const input = document.createElement("input");
    input.type = "number";
    input.className = "param-input";
    input.min = String(item.min_value);
    input.max = String(item.max_value);
    input.step = String(item.step);
    input.value = formatParamNumber(initialValue, item.step);
    return input;
  }

  /**
   * @private
   * @param {ParamCatalogItem} item
   * @param {number} requestedValue
   * @param {HTMLElement} feedbackEl
   * @param {HTMLElement} currentBoxEl
   * @param {HTMLElement} cardEl
   */
  async _submitWrite(item, requestedValue, feedbackEl, currentBoxEl, cardEl) {
    if (!Number.isFinite(requestedValue)) {
      feedbackEl.dataset.tone = "error";
      feedbackEl.textContent = "Enter a valid number.";
      return;
    }
    this._isBusy = true;
    this._refreshInterlockState();
    feedbackEl.dataset.tone = "pending";
    feedbackEl.textContent =
      "Backing up, sending PARAM_SET and awaiting FC confirmation…";
    try {
      const response = await fetch(
        `./api/params/${encodeURIComponent(item.param_id)}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            value: requestedValue,
            has_confirmed_props_off: this._el.propsOffCheckboxEl.checked,
          }),
        },
      );
      const data = await response.json();
      if (!response.ok) {
        feedbackEl.dataset.tone = "error";
        feedbackEl.textContent = data.detail ?? "The parameter change was rejected.";
        return;
      }
      item.current_value = data.confirmed_value;
      const confirmedStr = formatParamNumber(data.confirmed_value, item.step);
      const prevStr = formatParamNumber(data.previous_value, item.step);
      currentBoxEl.dataset.known = "true";
      const valStrong = currentBoxEl.querySelector(".param-current-val");
      if (valStrong) {
        valStrong.textContent = confirmedStr;
      }
      const choiceSub = currentBoxEl.querySelector(".param-current-choice");
      if (choiceSub) {
        choiceSub.textContent =
          findChoiceLabel(item, data.confirmed_value) ?? "Live controller value";
      }
      cardEl.dataset.dirty = "false";
      feedbackEl.dataset.tone = "ok";
      feedbackEl.textContent =
        `Confirmed in ${data.attempts_used} attempt(s): ${prevStr} → ${confirmedStr} ${item.unit}`;
      this._setNote(
        `${item.param_id} set to ${confirmedStr} and recorded in the audit log.`,
        "ok",
      );
    } catch {
      feedbackEl.dataset.tone = "error";
      feedbackEl.textContent =
        "Network error while sending the parameter to the server.";
    } finally {
      this._isBusy = false;
      this._refreshInterlockState();
    }
  }

  /**
   * Two-step confirmation before soft-resetting the disarmed FC to silence ESC beacon.
   *
   * @private
   */
  _handleSilenceBuzzerClick() {
    this._resetCompassConfirm();
    if (this._isSilenceConfirming) {
      this._resetSilenceConfirm();
      void this._submitSilenceBuzzer();
      return;
    }
    this._resetSilenceConfirm();
    this._isSilenceConfirming = true;
    this._el.silenceBuzzerLabelEl.textContent = SILENCE_BUZZER_CONFIRM_LABEL;
    this._el.paramsSilenceBuzzerLabelEl.textContent = SILENCE_BUZZER_CONFIRM_LABEL;
    this._el.silenceBuzzerBtnEl.dataset.confirming = "true";
    this._el.paramsSilenceBuzzerBtnEl.dataset.confirming = "true";
    this._silenceTimerId = window.setTimeout(() => {
      this._resetSilenceConfirm();
    }, ACTION_CONFIRM_WINDOW_MS);
  }

  /** @private */
  _resetSilenceConfirm() {
    if (this._silenceTimerId !== null) {
      window.clearTimeout(this._silenceTimerId);
      this._silenceTimerId = null;
    }
    this._isSilenceConfirming = false;
    this._el.silenceBuzzerLabelEl.textContent = SILENCE_BUZZER_DEFAULT_LABEL;
    this._el.paramsSilenceBuzzerLabelEl.textContent = SILENCE_BUZZER_DEFAULT_LABEL;
    delete this._el.silenceBuzzerBtnEl.dataset.confirming;
    delete this._el.paramsSilenceBuzzerBtnEl.dataset.confirming;
  }

  /** @private */
  async _submitSilenceBuzzer() {
    this._isBusy = true;
    this._refreshInterlockState();
    const pendingMsg =
      "Sending FC soft-reset to silence ESC beacon (auto-waking telemetry)…";
    this._setNote(pendingMsg, "pending");
    this._el.telemetryNoteEl.dataset.tone = "pending";
    this._el.telemetryNoteEl.textContent = pendingMsg;
    try {
      const response = await fetch("./api/fc/soft-reset", { method: "POST" });
      const data = await response.json();
      if (!response.ok) {
        const errText = data.detail ?? "Soft-reset was rejected by the FC.";
        this._setNote(errText, "error");
        this._el.telemetryNoteEl.dataset.tone = "error";
        this._el.telemetryNoteEl.textContent = errText;
        return;
      }
      this._setNote(data.message, "ok");
      this._el.telemetryNoteEl.dataset.tone = "ok";
      this._el.telemetryNoteEl.textContent = data.message;
      window.setTimeout(() => {
        void this.loadCatalog();
      }, POST_RESET_PARAM_RELOAD_MS);
    } catch {
      const netErr = "Network error while sending the FC soft-reset command.";
      this._setNote(netErr, "error");
      this._el.telemetryNoteEl.dataset.tone = "error";
      this._el.telemetryNoteEl.textContent = netErr;
    } finally {
      this._isBusy = false;
      this._refreshInterlockState();
    }
  }

  /**
   * Two-step confirmation so an accidental click never overwrites compass offsets.
   *
   * @private
   */
  _handleCompassResetClick() {
    this._resetSilenceConfirm();
    if (this._isCompassConfirming) {
      this._resetCompassConfirm();
      void this._submitCompassReset();
      return;
    }
    this._resetCompassConfirm();
    this._isCompassConfirming = true;
    this._el.compassResetLabelEl.textContent = COMPASS_RESET_CONFIRM_LABEL;
    this._el.paramsCompassResetLabelEl.textContent = COMPASS_RESET_CONFIRM_LABEL;
    this._el.compassResetBtnEl.dataset.confirming = "true";
    this._el.paramsCompassResetBtnEl.dataset.confirming = "true";
    this._compassTimerId = window.setTimeout(() => {
      this._resetCompassConfirm();
    }, ACTION_CONFIRM_WINDOW_MS);
  }

  /** @private */
  _resetCompassConfirm() {
    if (this._compassTimerId !== null) {
      window.clearTimeout(this._compassTimerId);
      this._compassTimerId = null;
    }
    this._isCompassConfirming = false;
    this._el.compassResetLabelEl.textContent = COMPASS_RESET_DEFAULT_LABEL;
    this._el.paramsCompassResetLabelEl.textContent = COMPASS_RESET_DEFAULT_LABEL;
    delete this._el.compassResetBtnEl.dataset.confirming;
    delete this._el.paramsCompassResetBtnEl.dataset.confirming;
  }

  /** @private */
  async _submitCompassReset() {
    this._isBusy = true;
    this._refreshInterlockState();
    const pendingMsg = "Aligning compass offsets to 0° North via WMM…";
    this._setNote(pendingMsg, "pending");
    this._el.telemetryNoteEl.dataset.tone = "pending";
    this._el.telemetryNoteEl.textContent = pendingMsg;
    try {
      const response = await fetch("./api/fc/compass-reset", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ yaw_deg: 0 }),
      });
      const data = await response.json();
      if (!response.ok) {
        const errText = data.detail ?? "Compass reset was rejected by the FC.";
        this._setNote(errText, "error");
        this._el.telemetryNoteEl.dataset.tone = "error";
        this._el.telemetryNoteEl.textContent = errText;
        return;
      }
      this._setNote(data.message, "ok");
      this._el.telemetryNoteEl.dataset.tone = "ok";
      this._el.telemetryNoteEl.textContent = data.message;
    } catch {
      const netErr = "Network error while sending the compass reset command.";
      this._setNote(netErr, "error");
      this._el.telemetryNoteEl.dataset.tone = "error";
      this._el.telemetryNoteEl.textContent = netErr;
    } finally {
      this._isBusy = false;
      this._refreshInterlockState();
    }
  }

  /**
   * @private
   * @param {string} text
   * @param {string} tone
   */
  _setNote(text, tone) {
    this._el.statusNoteEl.textContent = text;
    this._el.statusNoteEl.dataset.tone = tone;
  }
}

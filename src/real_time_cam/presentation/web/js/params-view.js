// @ts-check
/**
 * Guarded Flight-Controller Parameter Configurator view and REST client.
 * Enforces UI-side safety interlocks mirroring the backend ParamService gates.
 */

/** @type {Readonly<Record<string, string>>} */
export const CATEGORY_LABELS = Object.freeze({
  all: "All parameters",
  flight_modes: "Modes & pilot feel",
  navigation: "Navigation & loiter",
  rtl_and_fence: "Return & geofence",
  failsafes: "Battery & radio failsafes",
});

const CATEGORY_ORDER = Object.freeze([
  "all",
  "flight_modes",
  "navigation",
  "rtl_and_fence",
  "failsafes",
]);

const ACCESS_MODE_GUARDED_WRITE = "guarded_write";
const LINK_STATE_ONLINE = "online";
const REBOOT_CONFIRM_WINDOW_MS = 4000;
const PARAMS_REBOOT_DEFAULT_LABEL = "Reboot FC (silence buzzer)";
const PARAMS_REBOOT_CONFIRM_LABEL = "Confirm FC reboot? Click again";
const TM_REBOOT_DEFAULT_LABEL = "Reboot FC (silence buzzer)";
const TM_REBOOT_CONFIRM_LABEL = "Props off? Click again to reboot";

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
 * @property {HTMLButtonElement} rebootBtnEl
 * @property {HTMLButtonElement} telemetryRebootBtnEl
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
    /** @private @type {"params" | "telemetry" | null} */
    this._rebootConfirmSource = null;
    /** @private @type {number | null} */
    this._rebootTimerId = null;

    this._el.propsOffCheckboxEl.addEventListener("change", () => {
      this._resetRebootConfirm();
      this._refreshInterlockState();
    });
    this._el.refreshBtnEl.addEventListener("click", () => {
      void this.refreshFromFc();
    });
    this._el.rebootBtnEl.addEventListener("click", () => {
      this._handleRebootClick("params");
    });
    this._el.telemetryRebootBtnEl.addEventListener("click", () => {
      this._handleRebootClick("telemetry");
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
      this._setNote("Could not load the parameter catalog from the ground station.", "error");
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
  _canVehicleAcceptCommand() {
    if (this._isBusy) {
      return false;
    }
    if (this._accessMode !== ACCESS_MODE_GUARDED_WRITE) {
      return false;
    }
    if (this._linkState !== LINK_STATE_ONLINE) {
      return false;
    }
    return this._isArmed === false;
  }

  /** @private */
  _canWriteNow() {
    return (
      this._canVehicleAcceptCommand() && this._el.propsOffCheckboxEl.checked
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

    const canWrite = this._canWriteNow();
    const canQuickReboot = this._canVehicleAcceptCommand();
    if (!canQuickReboot) {
      this._resetRebootConfirm();
    }
    this._el.rebootBtnEl.disabled = !canWrite;
    this._el.telemetryRebootBtnEl.disabled = !canQuickReboot;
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

    const metaRow = document.createElement("div");
    metaRow.className = "param-meta-row";
    const currentSpan = document.createElement("span");
    currentSpan.append("FC value: ");
    const currentStrong = document.createElement("strong");
    currentStrong.className = "param-current-val";
    currentStrong.textContent = formatParamNumber(item.current_value, item.step);
    currentSpan.append(currentStrong, ` ${item.unit}`);

    const rangeSpan = document.createElement("span");
    const rangeCode = document.createElement("code");
    const minText = formatParamNumber(item.min_value, item.step);
    const maxText = formatParamNumber(item.max_value, item.step);
    const defaultText = formatParamNumber(item.default_value, item.step);
    rangeCode.textContent = `[${minText} .. ${maxText}]`;
    rangeSpan.append("Range: ", rangeCode, ` (default ${defaultText})`);
    metaRow.append(currentSpan, rangeSpan);

    const controlRow = document.createElement("div");
    controlRow.className = "param-control-row";
    const inputControl = this._buildValueControl(item);

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-primary param-save-btn";
    saveBtn.dataset.paramSave = item.param_id;
    saveBtn.textContent = "Write to FC";

    const feedback = document.createElement("p");
    feedback.className = "param-feedback";

    saveBtn.addEventListener("click", () => {
      const numericVal = Number(inputControl.value);
      void this._submitWrite(item, numericVal, feedback, metaRow);
    });

    controlRow.append(inputControl, saveBtn);
    card.append(head, title, desc, metaRow, controlRow, feedback);
    return card;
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
        if (Math.abs(choice.value - initialValue) < 1e-3) {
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
   * @param {HTMLElement} metaRowEl
   */
  async _submitWrite(item, requestedValue, feedbackEl, metaRowEl) {
    if (!Number.isFinite(requestedValue)) {
      feedbackEl.dataset.tone = "error";
      feedbackEl.textContent = "Enter a valid number.";
      return;
    }
    this._isBusy = true;
    this._refreshInterlockState();
    feedbackEl.dataset.tone = "pending";
    feedbackEl.textContent = "Backing up, sending PARAM_SET and awaiting FC confirmation…";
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
      const valStrong = metaRowEl.querySelector(".param-current-val");
      if (valStrong) {
        valStrong.textContent = confirmedStr;
      }
      feedbackEl.dataset.tone = "ok";
      feedbackEl.textContent =
        `Confirmed in ${data.attempts_used} attempt(s): ${prevStr} → ${confirmedStr} ${item.unit}`;
      this._setNote(
        `${item.param_id} set to ${confirmedStr} and recorded in the audit log.`,
        "ok",
      );
    } catch {
      feedbackEl.dataset.tone = "error";
      feedbackEl.textContent = "Network error while sending the parameter to the server.";
    } finally {
      this._isBusy = false;
      this._refreshInterlockState();
    }
  }

  /**
   * Two-step guarded confirmation so a single accidental click never reboots FC.
   *
   * @private
   * @param {"params" | "telemetry"} source
   */
  _handleRebootClick(source) {
    if (this._rebootConfirmSource === source) {
      this._resetRebootConfirm();
      const confirmedPropsOff =
        source === "telemetry" ? true : this._el.propsOffCheckboxEl.checked;
      void this._submitReboot(confirmedPropsOff);
      return;
    }
    this._resetRebootConfirm();
    this._rebootConfirmSource = source;
    if (source === "params") {
      this._el.rebootBtnEl.textContent = PARAMS_REBOOT_CONFIRM_LABEL;
      this._el.rebootBtnEl.dataset.confirming = "true";
    } else {
      this._el.telemetryRebootBtnEl.textContent = TM_REBOOT_CONFIRM_LABEL;
      this._el.telemetryRebootBtnEl.dataset.confirming = "true";
    }
    this._rebootTimerId = window.setTimeout(() => {
      this._resetRebootConfirm();
    }, REBOOT_CONFIRM_WINDOW_MS);
  }

  /** @private */
  _resetRebootConfirm() {
    if (this._rebootTimerId !== null) {
      window.clearTimeout(this._rebootTimerId);
      this._rebootTimerId = null;
    }
    this._rebootConfirmSource = null;
    this._el.rebootBtnEl.textContent = PARAMS_REBOOT_DEFAULT_LABEL;
    delete this._el.rebootBtnEl.dataset.confirming;
    this._el.telemetryRebootBtnEl.textContent = TM_REBOOT_DEFAULT_LABEL;
    delete this._el.telemetryRebootBtnEl.dataset.confirming;
  }

  /**
   * @private
   * @param {boolean} hasConfirmedPropsOff
   */
  async _submitReboot(hasConfirmedPropsOff) {
    this._isBusy = true;
    this._refreshInterlockState();
    const pendingMsg = "Sending the single-step reboot command to the flight controller…";
    this._setNote(pendingMsg, "pending");
    this._el.telemetryNoteEl.textContent = pendingMsg;
    try {
      const response = await fetch("./api/fc/reboot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          has_confirmed_props_off: hasConfirmedPropsOff,
        }),
      });
      const data = await response.json();
      if (!response.ok) {
        const errText = data.detail ?? "The reboot command was rejected.";
        this._setNote(errText, "error");
        this._el.telemetryNoteEl.textContent = errText;
        return;
      }
      this._setNote(data.message_fa, "ok");
      this._el.telemetryNoteEl.textContent = data.message_fa;
    } catch {
      const netErr = "Network error while sending the reboot command.";
      this._setNote(netErr, "error");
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

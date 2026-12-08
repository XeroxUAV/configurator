// @ts-check
/**
 * High-throughput real-time Flight-Controller Log Console view.
 * Batches DOM insertions via requestAnimationFrame + DocumentFragment and caps
 * rendered row count so sustained MAVLink STATUSTEXT bursts remain 60 FPS smooth.
 */

const MAX_RETAINED_ENTRIES = 500;
const MAX_DOM_ROWS = 400;
const SCROLL_BOTTOM_SLACK_PX = 36;
const WARNING_SEVERITY_MAX = 4;

/** @type {Readonly<Record<string, { label: string, maxSeverity: number }>>} */
const SEVERITY_FILTERS = Object.freeze({
  all: { label: "All levels", maxSeverity: 7 },
  warning: { label: "Warning and above", maxSeverity: 4 },
  error: { label: "Error and above", maxSeverity: 3 },
});

/**
 * Map numeric RFC-5424 / MAV_SEVERITY code to visual tone.
 *
 * @param {number} code
 * @returns {"critical" | "warning" | "notice" | "info"}
 */
export function resolveSeverityTone(code) {
  if (code <= 3) {
    return "critical";
  }
  if (code === 4) {
    return "warning";
  }
  if (code === 5) {
    return "notice";
  }
  return "info";
}

/**
 * Format ISO timestamp into compact local `HH:MM:SS.mmm` string.
 *
 * @param {string} isoText
 * @returns {string}
 */
export function formatLogTime(isoText) {
  const parsed = new Date(isoText);
  if (Number.isNaN(parsed.getTime())) {
    return isoText;
  }
  const hh = String(parsed.getHours()).padStart(2, "0");
  const mm = String(parsed.getMinutes()).padStart(2, "0");
  const ss = String(parsed.getSeconds()).padStart(2, "0");
  const ms = String(parsed.getMilliseconds()).padStart(3, "0");
  return `${hh}:${mm}:${ss}.${ms}`;
}

/**
 * @typedef {import("./fc-logs-client.js").FcLogItem} FcLogItem
 *
 * @typedef {Object} FcLogsDomElements
 * @property {HTMLElement} streamBadgeEl
 * @property {HTMLElement} countLabelEl
 * @property {HTMLElement} filterTabsEl
 * @property {HTMLInputElement} searchInputEl
 * @property {HTMLButtonElement} autoScrollBtnEl
 * @property {HTMLButtonElement} exportBtnEl
 * @property {HTMLButtonElement} clearBtnEl
 * @property {HTMLElement} viewportEl
 * @property {HTMLElement} emptyHintEl
 * @property {HTMLElement} tabUnreadBadgeEl
 * @property {HTMLElement} telemetryTickerEl
 */

export class FcLogsView {
  /**
   * @param {FcLogsDomElements} elements
   */
  constructor(elements) {
    /** @private */
    this._el = elements;
    /** @private @type {FcLogItem[]} */
    this._entries = [];
    /** @private @type {FcLogItem[]} */
    this._pendingFlush = [];
    /** @private */
    this._rafScheduled = false;
    /** @private */
    this._activeFilter = "all";
    /** @private */
    this._searchQuery = "";
    /** @private */
    this._autoScroll = true;
    /** @private */
    this._isTabVisible = false;
    /** @private */
    this._unreadAlertCount = 0;

    this._renderFilterButtons();
    this._syncAutoScrollButton();
    this._bindEvents();
  }

  /**
   * Update WebSocket connection indicator badge.
   *
   * @param {boolean} connected
   */
  renderConnectionState(connected) {
    const badge = this._el.streamBadgeEl;
    badge.textContent = connected ? "Streaming live" : "Reconnecting…";
    badge.dataset.state = connected ? "live" : "connecting";
  }

  /**
   * Notify the view when the user opens or leaves the Logs tab.
   *
   * @param {boolean} visible
   */
  setTabVisible(visible) {
    this._isTabVisible = visible;
    if (visible) {
      this._unreadAlertCount = 0;
      this._syncUnreadBadge();
      if (this._autoScroll) {
        this._scrollToBottom();
      }
    }
  }

  /**
   * Ingest one or more sequenced log items without blocking the main thread.
   *
   * @param {FcLogItem[]} incoming
   */
  ingestEntries(incoming) {
    for (const item of incoming) {
      this._entries.push(item);
      this._pendingFlush.push(item);
      if (!this._isTabVisible && item.severity_code <= WARNING_SEVERITY_MAX) {
        this._unreadAlertCount += 1;
      }
    }
    if (this._entries.length > MAX_RETAINED_ENTRIES) {
      this._entries.splice(0, this._entries.length - MAX_RETAINED_ENTRIES);
    }
    const newest = incoming[incoming.length - 1];
    if (newest) {
      this._updateTelemetryTicker(newest);
    }
    this._syncUnreadBadge();
    this._scheduleFlush();
  }

  /** @private */
  _bindEvents() {
    this._el.searchInputEl.addEventListener("input", () => {
      this._searchQuery = this._el.searchInputEl.value.trim().toLowerCase();
      this._rebuildViewport();
    });

    this._el.autoScrollBtnEl.addEventListener("click", () => {
      this._autoScroll = !this._autoScroll;
      this._syncAutoScrollButton();
      if (this._autoScroll) {
        this._scrollToBottom();
      }
    });

    this._el.viewportEl.addEventListener("scroll", () => {
      const vp = this._el.viewportEl;
      const distFromBottom = vp.scrollHeight - vp.scrollTop - vp.clientHeight;
      const atBottom = distFromBottom <= SCROLL_BOTTOM_SLACK_PX;
      if (atBottom !== this._autoScroll) {
        this._autoScroll = atBottom;
        this._syncAutoScrollButton();
      }
    });

    this._el.exportBtnEl.addEventListener("click", () => {
      this._exportLogsFile();
    });

    this._el.clearBtnEl.addEventListener("click", () => {
      void this._clearLogs();
    });
  }

  /** @private */
  _scheduleFlush() {
    if (this._rafScheduled) {
      return;
    }
    this._rafScheduled = true;
    window.requestAnimationFrame(() => {
      this._rafScheduled = false;
      this._flushPendingRows();
    });
  }

  /** @private */
  _flushPendingRows() {
    if (this._pendingFlush.length === 0) {
      return;
    }
    const batch = this._pendingFlush.splice(0, this._pendingFlush.length);
    const fragment = document.createDocumentFragment();
    let addedCount = 0;
    for (const entry of batch) {
      if (this._matchesFilter(entry)) {
        fragment.appendChild(this._buildRowElement(entry));
        addedCount += 1;
      }
    }
    if (addedCount > 0) {
      this._el.viewportEl.appendChild(fragment);
      this._pruneDomRows();
      if (this._autoScroll) {
        this._scrollToBottom();
      }
    }
    this._refreshCountAndEmptyState();
  }

  /** @private */
  _rebuildViewport() {
    this._pendingFlush.length = 0;
    this._el.viewportEl.replaceChildren();
    const matched = this._entries.filter((item) => this._matchesFilter(item));
    const slice = matched.slice(-MAX_DOM_ROWS);
    const fragment = document.createDocumentFragment();
    for (const item of slice) {
      fragment.appendChild(this._buildRowElement(item));
    }
    this._el.viewportEl.appendChild(fragment);
    this._refreshCountAndEmptyState();
    if (this._autoScroll) {
      this._scrollToBottom();
    }
  }

  /**
   * @private
   * @param {FcLogItem} item
   * @returns {boolean}
   */
  _matchesFilter(item) {
    const rule = SEVERITY_FILTERS[this._activeFilter] ?? SEVERITY_FILTERS.all;
    if (item.severity_code > rule.maxSeverity) {
      return false;
    }
    if (!this._searchQuery) {
      return true;
    }
    return (
      item.text.toLowerCase().includes(this._searchQuery) ||
      item.severity_label.toLowerCase().includes(this._searchQuery)
    );
  }

  /**
   * @private
   * @param {FcLogItem} item
   * @returns {HTMLElement}
   */
  _buildRowElement(item) {
    const row = document.createElement("div");
    row.className = "fc-log-row";
    row.dataset.tone = resolveSeverityTone(item.severity_code);

    const timeSpan = document.createElement("span");
    timeSpan.className = "fc-log-time";
    timeSpan.textContent = formatLogTime(item.timestamp_iso);

    const sevSpan = document.createElement("span");
    sevSpan.className = "fc-log-sev";
    sevSpan.textContent = item.severity_label;

    const srcSpan = document.createElement("span");
    srcSpan.className = "fc-log-src";
    srcSpan.textContent = item.source === "autopilot" ? "FC" : "EVT";

    const msgSpan = document.createElement("span");
    msgSpan.className = "fc-log-msg";
    msgSpan.textContent = item.text;

    row.append(timeSpan, sevSpan, srcSpan, msgSpan);
    return row;
  }

  /** @private */
  _pruneDomRows() {
    const vp = this._el.viewportEl;
    while (vp.childElementCount > MAX_DOM_ROWS && vp.firstElementChild) {
      vp.removeChild(vp.firstElementChild);
    }
  }

  /** @private */
  _renderFilterButtons() {
    this._el.filterTabsEl.replaceChildren();
    for (const [key, cfg] of Object.entries(SEVERITY_FILTERS)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "category-tab";
      btn.dataset.active = String(this._activeFilter === key);
      btn.textContent = cfg.label;
      btn.addEventListener("click", () => {
        this._activeFilter = key;
        this._renderFilterButtons();
        this._rebuildViewport();
      });
      this._el.filterTabsEl.appendChild(btn);
    }
  }

  /** @private */
  _syncAutoScrollButton() {
    const btn = this._el.autoScrollBtnEl;
    btn.dataset.active = String(this._autoScroll);
    btn.textContent = this._autoScroll
      ? "Autoscroll: on"
      : "Autoscroll paused (jump to latest ↓)";
  }

  /** @private */
  _syncUnreadBadge() {
    const badge = this._el.tabUnreadBadgeEl;
    if (this._unreadAlertCount <= 0) {
      badge.hidden = true;
      badge.textContent = "0";
      badge.removeAttribute("aria-label");
      return;
    }
    badge.hidden = false;
    badge.textContent = String(this._unreadAlertCount);
    // Contextual announcement instead of a bare number (UX: live badge updates).
    badge.setAttribute(
      "aria-label",
      `${this._unreadAlertCount} new alert messages`,
    );
  }

  /**
   * @private
   * @param {FcLogItem} item
   */
  _updateTelemetryTicker(item) {
    this._el.telemetryTickerEl.dataset.tone = resolveSeverityTone(
      item.severity_code,
    );
    this._el.telemetryTickerEl.textContent = `[${item.severity_label}] ${item.text}`;
  }

  /** @private */
  _refreshCountAndEmptyState() {
    const shown = this._el.viewportEl.childElementCount;
    this._el.countLabelEl.textContent =
      `Showing ${shown} of ${this._entries.length} received messages`;
    this._el.emptyHintEl.hidden = shown > 0;
  }

  /** @private */
  _scrollToBottom() {
    this._el.viewportEl.scrollTop = this._el.viewportEl.scrollHeight;
  }

  /** @private */
  _exportLogsFile() {
    const lines = this._entries.map(
      (e) =>
        `${e.timestamp_iso}\t#${e.seq}\t[${e.severity_label}]\t(${e.source})\t${e.text}`,
    );
    const blob = new Blob([lines.join("\n") + "\n"], {
      type: "text/plain;charset=utf-8",
    });
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = `xerox-fc-logs-${Date.now()}.log`;
    link.click();
    URL.revokeObjectURL(objectUrl);
  }

  /** @private */
  async _clearLogs() {
    this._entries.length = 0;
    this._pendingFlush.length = 0;
    this._unreadAlertCount = 0;
    this._syncUnreadBadge();
    this._rebuildViewport();
    try {
      await fetch("./api/logs", { method: "DELETE" });
    } catch {
      // UI cleared locally even if backend is temporarily unreachable.
    }
  }
}

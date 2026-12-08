import { test } from "node:test";
import assert from "node:assert/strict";

test("學期切換失敗後可再次操作，HTTP 更新維持停用", async () => {
  class Element {
    constructor() {
      this.listeners = {}; this.dataset = {}; this.children = []; this.hidden = false;
      this.value = ""; this.classList = { add() {}, remove() {}, toggle() {} };
    }
    set innerHTML(value) { this._html = value; this.children = []; }
    get innerHTML() { return this._html; }
    appendChild(child) { this.children.push(child); }
    addEventListener(type, fn) { this.listeners[type] = fn; }
    querySelectorAll() { return []; }
    setAttribute() {}
    contains() { return false; }
  }
  const ids = ["status-chip", "refresh-btn", "semester-select", "keyword-input", "day-filter",
    "period-filter", "type-filter", "ge-filter", "program-track-filter", "program-grade-filter",
    "class-filter-dropdown", "class-filter-toggle", "class-filter-label", "class-filter-panel",
    "class-filter-search", "class-filter-options", "open-dept-filter", "clear-filters-btn",
    "results-count", "course-table-body", "empty-state", "stats-row", "schedule-container",
    "conflict-dialog", "conflict-body"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const old = Object.fromEntries(["document", "window", "ResizeObserver", "fetch", "localStorage"]
    .map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  const header = new Element(); header.offsetHeight = 40;
  globalThis.document = {
    getElementById: (id) => elements[id], createElement: () => new Element(),
    querySelector: () => header, querySelectorAll: () => [], addEventListener() {},
    documentElement: { style: { setProperty() {} } },
  };
  globalThis.window = { addEventListener() {}, prompt: () => "1142", confirm: () => true };
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.localStorage = { length: 0, getItem: () => null, setItem() {} };
  let fail = true;
  globalThis.fetch = async (url) => {
    if ((url.startsWith("/api/courses?semester=1142") || url === "/api/refresh") && fail) throw new Error("network");
    const body = url === "/api/semesters" ? { options: [{value: "1151", label: "1151"}, {value: "1142", label: "1142"}] } :
      url === "/api/status" ? { status: "ready", count: 0 } :
        url.startsWith("/api/courses?") ? { status: "ready", semester: new URL(url, "http://localhost").searchParams.get("semester"), courses: [] } : { started: false };
    return { ok: true, json: async () => body };
  };
  try {
    await import("../../frontend/js/app.js");
    await new Promise((resolve) => setImmediate(resolve));
    elements["semester-select"].value = "1142";
    await elements["semester-select"].listeners.change();
    assert.equal(elements["semester-select"].value, "1142");
    assert.match(elements["status-chip"].textContent, /課程資料載入失敗/);
    assert.equal(elements["refresh-btn"].listeners.click, undefined);
    fail = false;
    await elements["semester-select"].listeners.change();
    assert.match(elements["status-chip"].textContent, /已載入/);
  } finally {
    for (const [key, descriptor] of Object.entries(old)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
});

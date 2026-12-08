import { test } from "node:test";
import assert from "node:assert/strict";
import { courseKey } from "../../frontend/js/courseIdentity.js";

test("實際介面按學期與學制隔離課表收藏，切回保留且碰撞停用", async () => {
  class Element {
    constructor() {
      this.listeners = {}; this.dataset = {}; this.children = []; this.hidden = false;
      this.value = ""; this._html = "";
      this.classList = { add() {}, remove() {}, toggle() {} };
    }
    set innerHTML(value) { this._html = value; this.children = []; }
    get innerHTML() { return this._html; }
    appendChild(child) { this.children.push(child); return child; }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    querySelectorAll() { return []; }
    setAttribute() {}
    contains() { return false; }
    focus() {}
  }
  const ids = ["status-chip", "refresh-btn", "semester-select", "keyword-input", "day-filter",
    "period-filter", "type-filter", "ge-filter", "program-track-filter", "program-grade-filter",
    "class-filter-dropdown", "class-filter-toggle", "class-filter-label", "class-filter-panel",
    "class-filter-search", "class-filter-options", "open-dept-filter", "clear-filters-btn",
    "results-count", "course-table-body", "empty-state", "stats-row", "schedule-container",
    "conflict-dialog", "conflict-body", "legacy-course-notice", "course-identity-notice", "course-storage-notice"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const tabs = ["all", "night", "favorites"].map((view) => {
    const tab = new Element(); tab.dataset.view = view; return tab;
  });
  const header = new Element(); header.offsetHeight = 40;
  const values = new Map([["nutc.schedule.v1", '["OLD"]'], ["nutc.favorites.v1", '["OLD"]']]);
  let semester = "1121";
  const make = (division, name, day) => ({
    division, course_id: "A", course_name: name, class_name: "甲班", type: "必", credits: 3,
    program: {}, parsed: { sessions: [{ day, periods: [1], classroom: "A" }] }, raw: {},
  });
  const data = {
    "1121": [make("day", "日間", 1), make("night", "夜間", 2)],
    "1122": [make("day", "下學期", 1)],
    "1131": [make("day", "碰撞一", 1), make("day", "碰撞二", 2)],
  };
  const old = Object.fromEntries(["document", "window", "ResizeObserver", "fetch", "localStorage"]
    .map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  globalThis.document = {
    getElementById: (id) => elements[id],
    createElement: () => new Element(),
    querySelector: () => header,
    querySelectorAll: (selector) => selector === ".view-tab" ? tabs : [],
    addEventListener() {},
    documentElement: { style: { setProperty() {} } },
  };
  const windowListeners = {};
  globalThis.window = { addEventListener: (name, fn) => { windowListeners[name] = fn; },
    alert: (message) => { throw new Error(message); } };
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.localStorage = {
    get length() { return values.size; },
    key: (i) => [...values.keys()][i] ?? null,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  globalThis.fetch = async (url, options) => {
    if (url === "/api/semester") semester = JSON.parse(options.body).semester;
    const body = url === "/api/semesters" ? { current: semester, options: [] } :
      url === "/api/status" ? { status: "ready", semester, count: data[semester].length } :
      url === "/api/courses" ? { status: "ready", semester, courses: data[semester] } :
      { started: true };
    return { ok: true, json: async () => body };
  };
  const click = (action, key, selected) => elements["course-table-body"].listeners.click({
    target: { closest: () => ({ dataset: { action, id: key, selected: String(selected) } }) },
  });
  const switchTo = async (sem) => {
    elements["semester-select"].value = sem;
    await elements["semester-select"].listeners.change();
  };
  try {
    await import("../../frontend/js/app.js");
    await new Promise((resolve) => setImmediate(resolve));
    const day = courseKey({ ...data["1121"][0], semester: "1121" });
    const night = courseKey({ ...data["1121"][1], semester: "1121" });
    assert.equal(elements["legacy-course-notice"].hidden, false);
    click("toggle-schedule", day, true);
    click("toggle-schedule", night, true);
    click("toggle-favorite", night, true);
    assert.match(elements["stats-row"].innerHTML, /<span class="num">2<\/span>/);
    click("toggle-schedule", night, false);
    assert.match(elements["stats-row"].innerHTML, /<span class="num">1<\/span>/);
    click("toggle-schedule", night, true);
    // A stale "add" button must not remove an item another tab has already added.
    click("toggle-schedule", night, true);
    assert.match(elements["stats-row"].innerHTML, /<span class="num">2<\/span>/);
    click("toggle-favorite", night, true);
    tabs[2].listeners.click();
    assert.match(elements["course-table-body"].innerHTML, /夜間/);
    assert.doesNotMatch(elements["course-table-body"].innerHTML, /日間/);
    await switchTo("1122");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">0<\/span>/);
    assert.match(elements["empty-state"].textContent, /還沒有收藏/);
    click("toggle-schedule", courseKey({ ...data["1122"][0], semester: "1122" }), true);
    await switchTo("1121");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">2<\/span>/);
    assert.match(elements["course-table-body"].innerHTML, /夜間/);
    assert.equal(values.get("nutc.schedule.v3." + encodeURIComponent(day)), "1");
    assert.equal(values.get("nutc.schedule.v3." + encodeURIComponent(night)), "1");
    assert.equal(values.get("nutc.schedule.v3." + encodeURIComponent(
      courseKey({ ...data["1122"][0], semester: "1122" }))), "1");
    assert.equal(values.get("nutc.schedule.v1"), '["OLD"]');
    assert.equal(values.get("nutc.favorites.v1"), '["OLD"]');
    await switchTo("1131");
    assert.equal(elements["course-identity-notice"].hidden, false);
    click("toggle-favorite", courseKey({ ...data["1131"][0], semester: "1131" }), true);
    assert.equal(values.get("nutc.favorites.v3." + encodeURIComponent(night)), "1");
    assert.equal(values.has("nutc.favorites.v3." + encodeURIComponent(
      courseKey({ ...data["1131"][0], semester: "1131" }))), false);
    const external = "nutc.schedule.v3." + encodeURIComponent(night);
    values.set(external, "0");
    await switchTo("1121");
    windowListeners.storage({ key: external });
    assert.match(elements["stats-row"].innerHTML, /<span class="num">1<\/span>/);
  } finally {
    for (const [key, descriptor] of Object.entries(old)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
});

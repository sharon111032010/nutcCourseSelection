import { test } from "node:test";
import assert from "node:assert/strict";
import { courseKey } from "../../frontend/js/courseIdentity.js";

test("加入確認區分未知時間與已知衝堂，並重驗發布版本與跨分頁變更", async () => {
  class Element {
    constructor() {
      this.listeners = {}; this.dataset = {}; this.children = []; this.hidden = false;
      this.value = ""; this.innerHTML = "";
      this.classList = { add() {}, remove() {}, toggle() {} };
    }
    appendChild(child) { this.children.push(child); }
    addEventListener(name, fn) { this.listeners[name] = fn; }
    removeEventListener(name) { delete this.listeners[name]; }
    showModal() { this.open = true; }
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
    "conflict-dialog", "conflict-body", "course-identity-notice", "course-storage-notice"];
  const el = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const header = new Element();
  const values = new Map();
  const windowListeners = {};
  const alerts = [];
  const original = Object.fromEntries(["document", "window", "ResizeObserver", "fetch", "localStorage"]
    .map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  globalThis.document = {
    getElementById: (id) => el[id], createElement: () => new Element(),
    querySelector: () => header, querySelectorAll: () => [], addEventListener() {},
    documentElement: { style: { setProperty() {} } },
  };
  globalThis.window = { addEventListener: (name, fn) => { windowListeners[name] = fn; },
    alert: (text) => alerts.push(text) };
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.localStorage = {
    get length() { return values.size; }, key: (i) => [...values.keys()][i] ?? null,
    getItem: (key) => values.get(key) ?? null, setItem: (key, value) => values.set(key, value),
  };
  const make = (id, parsed) => ({
    semester: "1151", division: "day", course_id: id, course_name: id, class_name: id,
    credits: 2, type: "選", program: {}, raw: { time: "<raw>" }, parsed,
    identity_scheme: "snapshot-v4", snapshot_id: "snap", offering_id: id,
  });
  const time = (day, period) => ({ sessions: [{ day, periods: [period], classroom: "A" }],
    parse_error: false, no_schedule: false });
  const unknown = { sessions: [], parse_error: true, no_schedule: false };
  const rows = [make("A", time(1, 1)), make("B", time(1, 1)), make("U1", unknown),
    make("U2", unknown), make("N", time(2, 1)), make("F", { sessions: [], parse_error: false, no_schedule: true }),
    make("P", { ...time(1, 1), parse_error: true })];
  let version = 1;
  globalThis.fetch = async (url) => {
    const semester = new URL(url, "http://localhost").searchParams.get("semester") || "1151";
    const meta = { status: "ready", semester, publication_version: version, updated_at: "finish",
      published_kind: "v4", snapshot_id: "snap" };
    return { ok: true, json: async () => url === "/api/semesters"
      ? { options: ["1151", "1152"].map((value) => ({ value, label: value })) }
      : url.startsWith("/api/courses?") ? { ...meta, courses: semester === "1151" ? rows : [] } : meta };
  };
  const key = (id) => courseKey(rows.find((row) => row.course_id === id));
  const storageKey = (id) => "nutc.schedule.v4." + encodeURIComponent(key(id));
  const click = (id, selected = true) => el["course-table-body"].listeners.click({
    target: { closest: () => ({ dataset: { action: "toggle-schedule", id: key(id), selected: String(selected) } }) },
  });
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  const close = (value) => {
    const dialog = el["conflict-dialog"];
    dialog.open = false; dialog.returnValue = value; dialog.listeners.close();
  };
  const waitDialog = async () => { await tick(); assert.equal(el["conflict-dialog"].open, true); };
  try {
    await import("../../frontend/js/app.js");
    await tick();
    await click("A");
    await click("F"); // no_schedule alone has no warning
    assert.equal(values.get(storageKey("F")), "1");
    let pending = click("U1");
    await waitDialog();
    assert.match(el["conflict-body"].innerHTML, /新課.*U1.*無法判斷/);
    close("cancel"); await pending;
    assert.equal(values.has(storageKey("U1")), false);
    pending = click("U1"); await waitDialog(); close("add"); await pending;
    assert.match(el["schedule-container"].innerHTML, /原始時間：&lt;raw&gt;/);
    assert.match(el["stats-row"].innerHTML, /<span class="num">6<\/span>/);
    pending = click("N"); await waitDialog();
    assert.match(el["conflict-body"].innerHTML, /已選課程.*U1.*無法判斷/);
    assert.doesNotMatch(el["conflict-body"].innerHTML, /第1節衝堂/);
    close("cancel"); await pending;
    assert.equal(values.has(storageKey("N")), false);
    pending = click("U2"); await waitDialog();
    assert.match(el["conflict-body"].innerHTML, /新課.*U2/);
    assert.match(el["conflict-body"].innerHTML, /已選課程.*U1/);
    close("add"); await pending;
    pending = click("B"); await waitDialog();
    assert.match(el["conflict-body"].innerHTML, /星期一第1節衝堂/);
    assert.match(el["conflict-body"].innerHTML, /已選課程.*U1/);
    // Another tab removes one unknown while the dialog is open: reconfirm.
    values.set(storageKey("U2"), "0");
    windowListeners.storage({ key: storageKey("U2") });
    close("add"); await waitDialog();
    assert.match(el["conflict-body"].innerHTML, /課表已變更，請重新確認/);
    assert.doesNotMatch(el["conflict-body"].innerHTML, /已選課程.*U2/);
    close("cancel"); await pending;
    assert.equal(values.has(storageKey("B")), false);
    pending = click("P"); await waitDialog();
    assert.match(el["conflict-body"].innerHTML, /星期一第1節衝堂/);
    assert.match(el["conflict-body"].innerHTML, /新課.*P/);
    version = 2; close("add"); await pending;
    assert.equal(values.has(storageKey("P")), false);
    assert.match(alerts.at(-1), /快照已變更/);
    version = 1;
    pending = click("B"); await waitDialog();
    el["semester-select"].value = "1152";
    await el["semester-select"].listeners.change();
    close("add"); await pending;
    assert.equal(values.has(storageKey("B")), false);
    assert.match(alerts.at(-1), /無法確認/);
    el["semester-select"].value = "1151";
    await el["semester-select"].listeners.change();
    assert.match(el["schedule-container"].innerHTML, /U1/);
    await click("U1", false);
    assert.doesNotMatch(el["schedule-container"].innerHTML, /U1/);
    assert.match(el["stats-row"].innerHTML, /<span class="num">4<\/span>/);
  } finally {
    for (const [key, descriptor] of Object.entries(original)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
});

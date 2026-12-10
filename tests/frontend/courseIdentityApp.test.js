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
    "conflict-dialog", "conflict-body", "legacy-course-notice", "course-identity-notice", "course-storage-notice"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const tabs = ["all", "night", "favorites"].map((view) => {
    const tab = new Element(); tab.dataset.view = view; return tab;
  });
  const header = new Element(); header.offsetHeight = 40;
  const values = new Map([["nutc.schedule.v1", '["OLD"]'], ["nutc.favorites.v1", '["OLD"]']]);
  let semester = "1121";
  let holdCourse = null;
  let holdPublication = null;
  let statusFails = false;
  let publicationUnavailable = false;
  let publicationVersion = 1;
  let publicationOverride = {};
  const make = (division, name, day) => ({
    division, course_id: "A", course_name: name, class_name: "甲班", type: "必", credits: 3,
    program: {}, parsed: { sessions: [{ day, periods: [1], classroom: "A" }] }, raw: {},
  });
  const data = {
    "1121": [make("day", "日間", 1), make("night", "夜間", 2)],
    "1122": [make("day", "下學期", 1)],
    "1131": [make("day", "碰撞一", 1), make("day", "碰撞二", 2)],
    "1141": [
      { ...make("day", "快照單筆", 1), identity_scheme: "snapshot-v4", snapshot_id: "s1", offering_id: "0" },
      { ...make("night", "混合可選", 2), identity_scheme: "snapshot-v4", snapshot_id: "s1", offering_id: "1" },
      { ...make("night", "混合歧義", 3), identity_scheme: "snapshot-v4", snapshot_id: "s1",
        offering_id: "2", identity_ambiguous: true },
    ],
    "1151": [{ ...make("day", "缺少識別", 1), identity_scheme: "snapshot-v4", snapshot_id: "s3",
      offering_id: "0", identity_ambiguous: true, identity_reasons: ["MISSING_ID_OR_CONTEXT"] }],
  };
  for (const sem of ["1121", "1122", "1131"]) {
    data[sem] = data[sem].map((row, i) => ({
      ...row, identity_scheme: "snapshot-v4", snapshot_id: `s-${sem}`, offering_id: String(i),
    }));
  }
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
  const alerts = [];
  globalThis.window = { addEventListener: (name, fn) => { windowListeners[name] = fn; },
    alert: (message) => { alerts.push(message); } };
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.localStorage = {
    get length() { return values.size; },
    key: (i) => [...values.keys()][i] ?? null,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  globalThis.fetch = async (url, options) => {
    if (url.startsWith("/api/publication?") && statusFails) throw new Error("offline");
    if (url.startsWith("/api/courses?")) semester = new URL(url, "http://localhost").searchParams.get("semester");
    const requested = url.startsWith("/api/publication?") ?
      new URL(url, "http://localhost").searchParams.get("semester") : semester;
    if (url.startsWith("/api/publication?") && holdPublication) await holdPublication;
    if (url.startsWith("/api/publication?") && publicationUnavailable) {
      return { ok: false, status: 503, json: async () => ({ error: { code: "cache_unavailable" } }) };
    }
    if (url.startsWith("/api/courses?") && holdCourse && requested === "1122") await holdCourse;
    const snapshot = data[requested]?.[0]?.snapshot_id;
    const meta = { semester: requested, status: "ready", publication_version: publicationVersion, updated_at: "finish",
      published_kind: "v4", snapshot_id: snapshot };
    const body = url === "/api/semesters" ? { options: Object.keys(data).map((value) => ({ value, label: value })) } :
      url.startsWith("/api/publication?") ? { ...meta, ...publicationOverride } :
      url.startsWith("/api/courses?") ? { ...meta, courses: data[requested],
        ...(requested === "1151" ? { quality: { observations: 1, candidates: 1, selectable: 0,
          ambiguous: 1, missing_identifiers: 1, repeated_candidates: 0, conflict_incidents: 0 } } : {}) } :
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
    assert.match(elements["status-chip"].textContent, /更新時間未知/);
    const day = courseKey({ ...data["1121"][0], semester: "1121" });
    const night = courseKey({ ...data["1121"][1], semester: "1121" });
    await click("toggle-schedule", day, true);
    await click("toggle-schedule", night, true);
    await click("toggle-favorite", night, true);
    assert.match(elements["stats-row"].innerHTML, /<span class="num">2<\/span>/);
    await click("toggle-schedule", night, false);
    assert.match(elements["stats-row"].innerHTML, /<span class="num">1<\/span>/);
    await click("toggle-schedule", night, true);
    // A stale "add" button must not remove an item another tab has already added.
    await click("toggle-schedule", night, true);
    assert.match(elements["stats-row"].innerHTML, /<span class="num">2<\/span>/);
    await click("toggle-favorite", night, true);
    tabs[2].listeners.click();
    assert.match(elements["course-table-body"].innerHTML, /夜間/);
    assert.doesNotMatch(elements["course-table-body"].innerHTML, /日間/);
    await switchTo("1122");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">0<\/span>/);
    assert.match(elements["empty-state"].textContent, /還沒有收藏/);
    await click("toggle-schedule", courseKey({ ...data["1122"][0], semester: "1122" }), true);
    await switchTo("1121");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">2<\/span>/);
    assert.match(elements["course-table-body"].innerHTML, /夜間/);
    assert.equal(values.get("nutc.schedule.v4." + encodeURIComponent(day)), "1");
    assert.equal(values.get("nutc.schedule.v4." + encodeURIComponent(night)), "1");
    assert.equal(values.get("nutc.schedule.v4." + encodeURIComponent(
      courseKey({ ...data["1122"][0], semester: "1122" }))), "1");
    assert.equal(values.get("nutc.schedule.v1"), '["OLD"]');
    assert.equal(values.get("nutc.favorites.v1"), '["OLD"]');
    await switchTo("1131");
    assert.equal(elements["course-identity-notice"].hidden, false);
    await click("toggle-favorite", courseKey({ ...data["1131"][0], semester: "1131" }), true);
    assert.equal(values.get("nutc.favorites.v4." + encodeURIComponent(night)), "1");
    assert.equal(values.has("nutc.favorites.v4." + encodeURIComponent(
      courseKey({ ...data["1131"][0], semester: "1131" }))), false);
    const external = "nutc.schedule.v4." + encodeURIComponent(night);
    values.set(external, "0");
    await switchTo("1121");
    windowListeners.storage({ key: external });
    assert.match(elements["stats-row"].innerHTML, /<span class="num">1<\/span>/);
    // A migrated/unavailable check must never change existing selection data.
    publicationUnavailable = true;
    const beforeUnavailable = [...values];
    await click("toggle-favorite", day, true);
    assert.deepEqual([...values], beforeUnavailable);
    assert.match(alerts.at(-1), /無法確認/);
    publicationUnavailable = false;
    for (const changed of [{ semester: "1122" }, { publication_version: 2 },
      { published_kind: "v4", snapshot_id: "s-other" }, { updated_at: "other" },
      { updated_at: null }]) {
      publicationOverride = changed;
      await click("toggle-favorite", day, true);
      assert.deepEqual([...values], beforeUnavailable);
      assert.match(alerts.at(-1), /無法確認/);
    }
    publicationOverride = {};
    // Pre-v3 legacy pages can load, but their version zero cannot authorize writes.
    publicationVersion = 0;
    await switchTo("1121");
    await click("toggle-favorite", day, true);
    assert.deepEqual([...values], beforeUnavailable);
    assert.match(alerts.at(-1), /無法確認/);
    publicationVersion = 1;
    await switchTo("1121");
    // The first request belongs to the old page, even after switching back.
    let releasePublication;
    holdPublication = new Promise((resolve) => { releasePublication = resolve; });
    const pendingFavorite = click("toggle-favorite", day, true);
    await switchTo("1122");
    await switchTo("1121");
    holdPublication = null;
    releasePublication();
    await pendingFavorite;
    assert.equal(values.has("nutc.favorites.v4." + encodeURIComponent(day)), false);
    assert.match(alerts.at(-1), /無法確認/);
    // Conflict confirmation awaits user input: a new publication must fence the write.
    const conflicting = { ...make("day", "衝堂課", 1), course_id: "CONFLICT",
      identity_scheme: "snapshot-v4", snapshot_id: "s-1121", offering_id: "2" };
    data["1121"].push(conflicting);
    await switchTo("1121");
    const conflictKey = courseKey({ ...conflicting, semester: "1121" });
    const pendingConflict = click("toggle-schedule", conflictKey, true);
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(elements["conflict-dialog"].open, true);
    publicationVersion = 2;
    elements["conflict-dialog"].returnValue = "add";
    elements["conflict-dialog"].listeners.close();
    await pendingConflict;
    assert.equal(values.has("nutc.schedule.v4." + encodeURIComponent(conflictKey)), false);
    assert.match(alerts.at(-1), /快照已變更/);
    publicationVersion = 1;
    // Even if the user returns to the same semester, the older dialog is stale.
    const staleConflict = click("toggle-schedule", conflictKey, true);
    await new Promise((resolve) => setImmediate(resolve));
    await switchTo("1122");
    await switchTo("1121");
    elements["conflict-dialog"].returnValue = "add";
    elements["conflict-dialog"].listeners.close();
    await staleConflict;
    assert.equal(values.has("nutc.schedule.v4." + encodeURIComponent(conflictKey)), false);
    assert.match(alerts.at(-1), /無法確認/);
    let release;
    holdCourse = new Promise((resolve) => { release = resolve; });
    const oldLoad = switchTo("1122");
    await switchTo("1131");
    release();
    await oldLoad;
    assert.equal(elements["semester-select"].value, "1131");
    assert.equal(elements["course-identity-notice"].hidden, false);
    const legacy = JSON.stringify(["1141", "day", "A"]);
    values.set("nutc.schedule.v3." + encodeURIComponent(legacy), "1");
    await switchTo("1141");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">0<\/span>/);
    const snapshotKey = courseKey({ ...data["1141"][0], semester: "1141" });
    const mixedKey = courseKey({ ...data["1141"][1], semester: "1141" });
    await click("toggle-schedule", snapshotKey, true);
    await click("toggle-favorite", snapshotKey, true);
    await click("toggle-favorite", mixedKey, true);
    assert.equal(values.get("nutc.schedule.v4." + encodeURIComponent(snapshotKey)), "1");
    assert.equal(values.get("nutc.favorites.v4." + encodeURIComponent(snapshotKey)), "1");
    assert.equal(values.has("nutc.favorites.v4." + encodeURIComponent(mixedKey)), false);
    await switchTo("1141");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">1<\/span>/);
    statusFails = true;
    await click("toggle-favorite", snapshotKey, false);
    assert.match(alerts.at(-1), /無法確認/);
    assert.equal(values.get("nutc.favorites.v4." + encodeURIComponent(snapshotKey)), "1");
    statusFails = false;
    data["1141"][0].snapshot_id = "s2";
    await click("toggle-favorite", snapshotKey, false);
    assert.match(alerts.at(-1), /快照已變更/);
    assert.equal(values.get("nutc.favorites.v4." + encodeURIComponent(snapshotKey)), "1");
    await switchTo("1141");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">0<\/span>/);
    assert.equal(values.get("nutc.schedule.v3." + encodeURIComponent(legacy)), "1");
    assert.equal(values.get("nutc.schedule.v4." + encodeURIComponent(snapshotKey)), "1");
    data["1141"][0].snapshot_id = "s1";
    await switchTo("1141");
    assert.match(elements["stats-row"].innerHTML, /<span class="num">1<\/span>/);
    await switchTo("1151");
    assert.match(elements["course-identity-notice"].textContent, /整份快照.*停用/);
    assert.match(elements["course-identity-notice"].textContent, /缺識別 1 列/);
  } finally {
    for (const [key, descriptor] of Object.entries(old)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
});

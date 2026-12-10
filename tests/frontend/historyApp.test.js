import { test } from "node:test";
import assert from "node:assert/strict";

test("探索搜尋競態、切換統計與 localStorage 隔離", async () => {
  class Element {
    constructor() {
      this.listeners = {}; this.value = ""; this.innerHTML = ""; this.hidden = false;
      this.classList = { toggle() {} }; this.elements = [];
    }
    addEventListener(type, fn) { this.listeners[type] = fn; }
    setAttribute() {}
    contains() { return true; }
    querySelectorAll() { return []; }
    reset() {}
  }
  const ids = ["explore-tab", "overview-tab", "explore-panel", "overview-panel",
    "history-semester", "history-overview", "history-retry", "history-search-form",
    "history-query", "history-teacher", "history-min-semesters", "history-sort", "history-clear",
    "history-selected", "history-results", "history-pagination", "history-explore-retry",
    "history-explore-list", "history-detail-section", "history-detail", "history-back", "history-detail-reload",
    "semester-facets", "category-facets", "credits-facets", "status-facets"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  elements["history-semester"].value = "all";
  const oldDocument = globalThis.document;
  const oldFetch = globalThis.fetch;
  const oldFormData = globalThis.FormData;
  const oldWindow = globalThis.window;
  const oldStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const requests = [];
  globalThis.document = { getElementById: (id) => elements[id], activeElement: null };
  globalThis.window = { scrollY: 10, scrollTo() {} };
  globalThis.FormData = class {
    *[Symbol.iterator]() { yield ["q", elements["history-query"].value]; }
  };
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true, get() { throw new Error("Dashboard 不可存取 localStorage"); },
  });
  const result = (name) => ({ ok: true, json: async () => ({
    results: name ? [{ name, matching: {}, full_history: {} }] : [],
    pagination: { page: 1, total_groups: name ? 1 : 0, total_pages: name ? 1 : 0 },
    facets: {}, coverage: [], data_version: "version",
  }) });
  globalThis.fetch = (url) => {
    if (url === "/api/history/summary") return Promise.resolve({
      ok: true, json: async () => ({ semesters: [
        { semester: "1201", state: "present", offerings: 1 },
        { semester: "1202", state: "missing", offerings: null },
      ], scope: "通識", rule_version: "1" }),
    });
    if (!requests.length) {
      requests.push({ url });
      return Promise.resolve(result(""));
    }
    return new Promise((resolve) => requests.push({ url, resolve }));
  };
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  try {
    await import("../../frontend/js/history.js");
    await tick();
    assert.match(elements["history-semester"].innerHTML, /全部學期（2）/);
    assert.match(elements["history-semester"].innerHTML, /120 學年度上學期/);
    assert.match(elements["history-semester"].innerHTML, /120 學年度下學期/);
    assert.doesNotMatch(elements["history-semester"].innerHTML, /1121|1142/);
    elements["history-semester"].value = "1121";
    elements["history-semester"].listeners.change();
    elements["overview-tab"].listeners.click();
    elements["explore-tab"].listeners.click();
    assert.equal(requests.length, 1);
    const form = elements["history-search-form"];
    elements["history-query"].value = "舊";
    form.listeners.submit({ preventDefault() {} });
    elements["history-query"].value = "新";
    form.listeners.submit({ preventDefault() {} });
    requests[2].resolve(result("新課程"));
    await tick();
    requests[1].resolve(result("舊課程"));
    await tick();
    assert.match(elements["history-results"].innerHTML, /新課程/);
    assert.doesNotMatch(elements["history-results"].innerHTML, /舊課程/);
    assert.ok(elements["history-detail-section"].hidden);
    let focused = false;
    const button = { dataset: { resultIndex: "0" }, focus() { focused = true; } };
    const detail = elements["history-results"].listeners.click({
      target: { closest: () => button },
    });
    const detailParams = new URL(requests[3].url, "http://localhost").searchParams;
    assert.equal(detailParams.get("q"), "新");
    assert.equal(detailParams.get("name"), "新課程");
    assert.equal(detailParams.get("data_version"), "version");
    requests[3].resolve({ ok: true, json: async () => ({
      name: "新課程", summary: { semesters: [] },
      offerings: [{ course_id: "A", matches_filter: true }],
    }) });
    await detail;
    assert.match(elements["history-detail"].innerHTML, /符合篩選/);
    elements["history-back"].listeners.click();
    assert.equal(focused, true);
    assert.equal(elements["history-detail-section"].hidden, true);
    assert.equal(elements["history-query"].value, "新");
    const changed = elements["history-results"].listeners.click({
      target: { closest: () => button },
    });
    requests[4].resolve({ ok: false, json: async () => ({
      error: { code: "history_changed", message: "歷史資料已更新，請重新載入結果" },
    }) });
    await changed;
    assert.equal(elements["history-detail-reload"].hidden, false);
    assert.match(elements["history-detail"].innerHTML, /重新載入/);
    assert.doesNotMatch(elements["history-results"].innerHTML, /新課程/);
    elements["history-detail-reload"].listeners.click();
    assert.equal(new URL(requests[5].url, "http://localhost").searchParams.get("q"), "新");
    assert.equal(new URL(requests[5].url, "http://localhost").searchParams.has("data_version"), false);
    requests[5].resolve(result("更新課程"));
    await tick();
    assert.match(elements["history-results"].innerHTML, /更新課程/);
  } finally {
    globalThis.document = oldDocument;
    globalThis.fetch = oldFetch;
    globalThis.FormData = oldFormData;
    globalThis.window = oldWindow;
    if (oldStorage) Object.defineProperty(globalThis, "localStorage", oldStorage);
    else delete globalThis.localStorage;
  }
});

import { test } from "node:test";
import assert from "node:assert/strict";

test("Dashboard 切換學期不重新配對，搜尋競態不覆蓋結果且不存取 localStorage", async () => {
  class Element {
    constructor() { this.listeners = {}; this.value = ""; this.innerHTML = ""; this.hidden = false; }
    addEventListener(type, fn) { this.listeners[type] = fn; }
  }
  const ids = ["history-semester", "history-overview", "history-retry", "history-search-form",
    "history-query", "history-results", "history-detail-section", "history-detail"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  elements["history-semester"].value = "all";
  const oldDocument = globalThis.document;
  const oldFetch = globalThis.fetch;
  const oldStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const requests = [];
  globalThis.document = { getElementById: (id) => elements[id] };
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true, get() { throw new Error("Dashboard 不可存取 localStorage"); },
  });
  globalThis.fetch = (url) => {
    if (url === "/api/history/summary") return Promise.resolve({
      ok: true, json: async () => ({ semesters: [], scope: "通識", rule_version: "1" }),
    });
    return new Promise((resolve) => requests.push({ url, resolve }));
  };
  try {
    await import("../../frontend/js/history.js");
    await new Promise((resolve) => setImmediate(resolve));
    elements["history-semester"].value = "1121";
    elements["history-semester"].listeners.change();
    assert.equal(requests.length, 0);
    const form = elements["history-search-form"];
    elements["history-query"].value = "舊";
    const oldSearch = form.listeners.submit({ preventDefault() {} });
    elements["history-query"].value = "新";
    const newSearch = form.listeners.submit({ preventDefault() {} });
    const result = (name) => ({ ok: true, json: async () => ({ results: [{
      name, semesters: [], semester_count: 0, offering_count: 0,
      parent_status_counts: {}, parent_reasons: [], subject_variants: [],
    }] }) });
    requests[1].resolve(result("新課程"));
    await newSearch;
    requests[0].resolve(result("舊課程"));
    await oldSearch;
    assert.match(elements["history-results"].innerHTML, /新課程/);
    assert.doesNotMatch(elements["history-results"].innerHTML, /舊課程/);
    assert.ok(elements["history-detail-section"].hidden);
  } finally {
    globalThis.document = oldDocument;
    globalThis.fetch = oldFetch;
    if (oldStorage) Object.defineProperty(globalThis, "localStorage", oldStorage);
    else delete globalThis.localStorage;
  }
});

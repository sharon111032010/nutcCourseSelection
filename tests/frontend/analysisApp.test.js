import { test } from "node:test";
import assert from "node:assert/strict";

test("分析頁狀態、GET 重試、排行與外部文字跳脫", async () => {
  class Element {
    constructor() {
      this.hidden = false; this.textContent = ""; this.innerHTML = ""; this.listeners = {}; this.dataset = {};
      this.classList = { add() {}, remove() {}, toggle() {} };
    }
    addEventListener(type, fn) { this.listeners[type] = fn; }
    setAttribute() {}
  }
  const ids = ["analysis-state", "analysis-retry", "analysis-content", "analysis-semester",
    "analysis-updated", "analysis-count", "analysis-kpis", "analysis-quality", "ranking-description",
    "ranking-body", "analysis-heatmap", "analysis-types", "analysis-coverage", "analysis-categories"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const buttons = ["people", "occupancy"].map((value) => {
    const element = new Element(); element.dataset.ranking = value; return element;
  });
  const old = Object.fromEntries(["document", "fetch"].map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  const responses = [
    { status: "loading" }, { status: "ready", semester: "1151", courses: [] },
    { status: "error" },
    { status: "ready", semester: "1151", updated_at: null, courses: [{
      course_id: "A", course_name: '<img src=x onerror="alert(1)">', class_name: "<班>",
      teacher: "<script>", students: 20, capacity_max: 10, division: "day", type: "必",
      category: '<img src=x>', parsed: { sessions: [{ day: 2, periods: [1, 1] }] },
    }] },
  ];
  const requests = [];
  let resolveFirst;
  const firstResponse = new Promise((resolve) => { resolveFirst = resolve; });
  globalThis.document = { getElementById: (id) => elements[id], querySelectorAll: () => buttons };
  globalThis.fetch = async (url, options) => {
    if (url === "/api/semesters") return { ok: true, json: async () => ({ options: [{ value: "1151", label: "115(上)" }] }) };
    requests.push([url, options]);
    if (requests.length === 1) await firstResponse;
    return { ok: true, json: async () => responses.shift() };
  };
  const tick = () => new Promise((resolve) => setImmediate(resolve));
  try {
    await import("../../frontend/js/analysis.js");
    assert.match(elements["analysis-state"].textContent, /載入中/);
    assert.equal(elements["analysis-content"].hidden, true);
    resolveFirst();
    await tick();
    assert.match(elements["analysis-state"].textContent, /尚未就緒/);
    assert.equal(elements["analysis-content"].hidden, true);
    await elements["analysis-retry"].listeners.click();
    assert.match(elements["analysis-state"].textContent, /沒有課程資料/);
    await elements["analysis-retry"].listeners.click();
    assert.match(elements["analysis-state"].textContent, /快取發生錯誤/);
    await elements["analysis-retry"].listeners.click();
    assert.equal(elements["analysis-content"].hidden, false);
    assert.equal(elements["analysis-count"].textContent, "1");
    assert.match(elements["ranking-body"].innerHTML, /&lt;img/);
    assert.doesNotMatch(elements["ranking-body"].innerHTML, /<img|<script>/);
    assert.doesNotMatch(elements["analysis-categories"].innerHTML, /<img/);
    assert.match(elements["analysis-heatmap"].innerHTML, /data-day="2" data-period="1">1</);
    buttons[1].listeners.click();
    assert.match(elements["ranking-body"].innerHTML, /200\.0% 超額/);
    assert.ok(requests.every(([url, options]) => url === "/api/courses?semester=1151" && options === undefined));
  } finally {
    for (const [key, descriptor] of Object.entries(old)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
});

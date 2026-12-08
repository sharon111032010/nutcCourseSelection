import { test } from "node:test";
import assert from "node:assert/strict";

test("班級選項以安全 DOM 建立，保留多選及搜尋", async () => {
  class Element {
    constructor(tag = "div") {
      this.tagName = tag.toUpperCase();
      this.children = [];
      this.listeners = {};
      this.dataset = {};
      this.classList = {
        values: new Set(),
        add: (...names) => names.forEach((name) => this.classList.values.add(name)),
        remove: (...names) => names.forEach((name) => this.classList.values.delete(name)),
        toggle: (name, on) => on ? this.classList.values.add(name) : this.classList.values.delete(name),
        contains: (name) => this.classList.values.has(name),
      };
      this.value = "";
      this.hidden = false;
      this._html = "";
    }
    set innerHTML(value) {
      this._html = value;
      this.children = [];
      // The old implementation parses an input from an HTML string.
      if (this.tagName === "LABEL" && value.includes("<input")) this.children.push(new Element("input"));
    }
    get innerHTML() { return this._html; }
    appendChild(child) { this.children.push(child); return child; }
    addEventListener(type, fn) { this.listeners[type] = fn; }
    querySelector(selector) { return selector === "input" ? this.children.find((c) => c.tagName === "INPUT") : null; }
    querySelectorAll(selector) {
      if (selector === ".dropdown-option") return this.children;
      return [];
    }
    setAttribute() {}
    contains() { return false; }
    focus() {}
  }

  const ids = ["status-chip", "refresh-btn", "semester-select", "keyword-input", "day-filter",
    "period-filter", "type-filter", "ge-filter", "program-track-filter", "program-grade-filter",
    "class-filter-dropdown", "class-filter-toggle", "class-filter-label", "class-filter-panel",
    "class-filter-search", "class-filter-options", "open-dept-filter", "clear-filters-btn",
    "results-count", "course-table-body", "empty-state", "stats-row", "schedule-container",
    "conflict-dialog", "conflict-body"];
  const elements = Object.fromEntries(ids.map((id) => [id, new Element()]));
  const header = new Element();
  header.offsetHeight = 40;
  const hostile = '班級" autofocus onfocus="alert(1)"><img src=x onerror=alert(1)>';
  const courses = [hostile, "一般班"].map((class_name, i) => ({
    course_id: `C${i}`, course_name: "測試", class_name, division: "day",
    program: {}, parsed: { sessions: [], no_schedule: false }, raw: {},
  }));
  const old = Object.fromEntries(["document", "window", "ResizeObserver", "fetch", "localStorage"]
    .map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  const storage = new Map();
  globalThis.document = {
    getElementById: (id) => elements[id],
    createElement: (tag) => new Element(tag),
    querySelector: () => header,
    querySelectorAll: () => [],
    addEventListener() {},
    documentElement: { style: { setProperty() {} } },
  };
  globalThis.window = { addEventListener() {} };
  globalThis.ResizeObserver = class { observe() {} };
  globalThis.localStorage = {
    get length() { return storage.size; },
    key: (i) => [...storage.keys()][i] ?? null,
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, value),
  };
  globalThis.fetch = async (url) => ({ ok: true, json: async () =>
    url === "/api/semesters" ? { options: [{ value: "1151", label: "1151" }] } :
      url === "/api/status" ? { status: "ready", count: courses.length } :
        { semester: "1151", courses } });
  try {
    await import("../../frontend/js/app.js");
    await new Promise((resolve) => setImmediate(resolve));
    const rows = elements["class-filter-options"].children;
    assert.equal(rows.length, 2);
    const row = rows.find((item) => item.dataset.label === hostile);
    assert.ok(row);
    assert.equal(row.innerHTML, "", "不應把班級名稱作為 HTML 解析");
    assert.deepEqual(row.children.map((child) => child.tagName), ["INPUT", "SPAN"]);
    const [input, span] = row.children;
    assert.equal(input.type, "checkbox");
    assert.equal(input.value, hostile);
    assert.equal(span.textContent, hostile);
    assert.match(input.id, /^class-opt-\d+$/);
    assert.notEqual(input.id, rows.find((item) => item !== row).children[0].id);
    assert.deepEqual(Object.keys(input.dataset), []);
    assert.equal(input.onfocus, undefined);
    input.listeners.change({ stopPropagation() {} });
    assert.deepEqual(JSON.parse(storage.get("nutc.filters.v1")).classNames, [hostile]);
    rows.find((item) => item !== row).children[0].listeners.change({ stopPropagation() {} });
    assert.deepEqual(new Set(JSON.parse(storage.get("nutc.filters.v1")).classNames), new Set([hostile, "一般班"]));
    elements["class-filter-search"].value = "一般";
    elements["class-filter-search"].listeners.input();
    assert.equal(row.classList.contains("is-hidden"), true);
    assert.equal(rows.find((item) => item !== row).classList.contains("is-hidden"), false);
  } finally {
    for (const [key, descriptor] of Object.entries(old)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  }
});

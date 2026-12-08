import { test } from "node:test";
import assert from "node:assert/strict";
import { normalizeFilters } from "../../frontend/js/filter.js";
import { getFilters, saveFilters } from "../../frontend/js/storage.js";

test("篩選設定依欄位驗證並保留有效舊設定", () => {
  const { filters, valid } = normalizeFilters({
    keyword: 17, days: [1, "2"], periods: null, types: ["必", "其他"],
    classNames: "not-array", geDomains: ["人文"], programTracks: ["四技"],
    programGrades: [4], onlyOpenForOtherDepartments: "false", periodMode: "wrong",
  });
  assert.equal(valid, false);
  assert.equal(filters.keyword, "");
  assert.deepEqual(filters.days, []);
  assert.deepEqual(filters.periods, []);
  assert.deepEqual(filters.types, []);
  assert.deepEqual(filters.classNames, []);
  assert.deepEqual(filters.geDomains, ["人文"]);
  assert.deepEqual(filters.programGrades, [4]);
  assert.equal(filters.onlyOpenForOtherDepartments, false);
  assert.equal(filters.periodMode, "exact");
  assert.equal(normalizeFilters({ keyword: "test" }).valid, true);
  for (const value of [null, [], 2, "bad"]) assert.equal(normalizeFilters(value).valid, false);
});

test("損壞的 JSON 或 schema 絕不覆寫原始篩選資料", () => {
  const old = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  const values = new Map();
  globalThis.localStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  try {
    for (const raw of ['{broken', '{"days":"1"}', 'null', '[]']) {
      values.set("nutc.filters.v1", raw);
      assert.equal(saveFilters(normalizeFilters(getFilters()).filters), false);
      assert.equal(values.get("nutc.filters.v1"), raw);
    }
    values.set("nutc.filters.v1", '{"keyword":"舊設定"}');
    assert.equal(saveFilters({ ...normalizeFilters(getFilters()).filters, keyword: "新設定" }), true);
    assert.equal(JSON.parse(values.get("nutc.filters.v1")).keyword, "新設定");
  } finally {
    if (old) Object.defineProperty(globalThis, "localStorage", old);
    else delete globalThis.localStorage;
  }
});

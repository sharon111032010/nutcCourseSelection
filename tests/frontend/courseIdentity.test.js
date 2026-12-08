import { test } from "node:test";
import assert from "node:assert/strict";
import { courseKey, duplicateCourseKeys } from "../../frontend/js/courseIdentity.js";
import { getScheduleIds, setCourseSelection, getFavoriteIds,
  hasLegacyCourseData } from "../../frontend/js/storage.js";
import { findConflicts, computeStats, renderSchedule } from "../../frontend/js/schedule.js";
import { courseRowHtml } from "../../frontend/js/courseView.js";

const course = (semester, division, course_id, overrides = {}) => ({
  semester, division, course_id, course_name: "測試", class_name: "甲班", credits: 3,
  type: "必", parsed: { sessions: [{ day: 1, periods: [1], classroom: "A" }] }, ...overrides,
});

test("課程識別隔離學期、學制及特殊字元，並偵測同鍵碰撞", () => {
  const a = course("1121", "day", 'A,"B');
  const b = course("1122", "day", 'A,"B');
  const c = course("1121", "night", 'A,"B');
  assert.equal(new Set([a, b, c].map(courseKey)).size, 3);
  assert.equal(courseKey({ ...a }), courseKey(a));
  assert.equal(courseKey({ ...a, division: "" }), null);
  assert.deepEqual([...duplicateCourseKeys([a, b, c, { ...a }])], [courseKey(a)]);
});

test("v2 課表與收藏保留各學期；v1 及損壞資料不被覆寫", () => {
  const values = new Map([
    ["nutc.schedule.v1", '["OLD"]'],
    ["nutc.favorites.v1", '["FAV"]'],
  ]);
  const old = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  globalThis.localStorage = {
    get length() { return values.size; },
    key: (i) => [...values.keys()][i] ?? null,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  };
  try {
    const day = courseKey(course("1121", "day", "A"));
    const night = courseKey(course("1121", "night", "A"));
    const later = courseKey(course("1122", "day", "A"));
    assert.equal(hasLegacyCourseData(), true);
    assert.deepEqual(getScheduleIds(), []);
    for (const id of [day, night, later]) assert.equal(setCourseSelection("schedule", id, true), true);
    for (const id of [night, later]) assert.equal(setCourseSelection("favorites", id, true), true);
    assert.deepEqual(getScheduleIds(), [day, night, later]);
    assert.deepEqual(getFavoriteIds(), [night, later]);
    assert.equal(values.get("nutc.schedule.v1"), '["OLD"]');
    assert.equal(values.get("nutc.favorites.v1"), '["FAV"]');
    values.set("nutc.schedule.v2", "{broken");
    assert.deepEqual(getScheduleIds(), []);
    assert.equal(setCourseSelection("schedule", day, true), false);
    assert.equal(values.get("nutc.schedule.v2"), "{broken");
  } finally {
    if (old) Object.defineProperty(globalThis, "localStorage", old);
    else delete globalThis.localStorage;
  }
});

test("跨學制同碼仍會衝堂，按完整識別加入、移除及統計", () => {
  const day = course("1121", "day", "A");
  const night = course("1121", "night", "A", { type: "選", credits: 2 });
  assert.equal(findConflicts(day, [day]).length, 0);
  assert.equal(findConflicts(night, [day]).length, 1);
  assert.deepEqual(computeStats([day, night]),
    { count: 2, credits: 5, requiredCredits: 3, electiveCredits: 2 });
  assert.ok(courseRowHtml(night, false, false).includes(`data-id="${courseKey(night).replaceAll('"', "&quot;")}"`));
  const buttons = [];
  const container = {
    innerHTML: "",
    querySelectorAll() { return buttons; },
  };
  const removed = [];
  buttons.push({ dataset: { removeId: courseKey(night) }, addEventListener: (_, callback) => callback() });
  renderSchedule(container, [day, night], 1, (key) => removed.push(key));
  assert.deepEqual(removed, [courseKey(night)]);
});

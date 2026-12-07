// schedule.js 純邏輯測試：衝堂判斷與學分統計。

import { test } from "node:test";
import assert from "node:assert/strict";
import { findConflicts, computeStats } from "../../frontend/js/schedule.js";

function makeCourse(courseId, sessions) {
  return {
    course_id: courseId,
    course_name: `課程${courseId}`,
    credits: 3,
    type: "必",
    parsed: { sessions, no_schedule: sessions.length === 0 },
  };
}

test("同一天且節次重疊 -> 回報衝堂與重疊節次", () => {
  const existing = makeCourse("A", [{ day: 2, periods: [3, 4], classroom: "" }]);
  const incoming = makeCourse("B", [{ day: 2, periods: [4, 5], classroom: "" }]);

  const conflicts = findConflicts(incoming, [existing]);
  assert.equal(conflicts.length, 1);
  assert.equal(conflicts[0].course.course_id, "A");
  assert.equal(conflicts[0].day, 2);
  assert.deepEqual(conflicts[0].overlappingPeriods, [4]);
});

test("不同天或節次不重疊 -> 無衝堂", () => {
  const existing = makeCourse("A", [{ day: 2, periods: [3, 4], classroom: "" }]);
  assert.equal(findConflicts(makeCourse("B", [{ day: 3, periods: [3, 4], classroom: "" }]), [existing]).length, 0);
  assert.equal(findConflicts(makeCourse("B", [{ day: 2, periods: [5, 6], classroom: "" }]), [existing]).length, 0);
});

test("課程不跟自己的同一個 course_id 衝堂", () => {
  const course = makeCourse("A", [{ day: 2, periods: [3, 4], classroom: "" }]);
  assert.equal(findConflicts(course, [course]).length, 0);
});

test("多節次課程：任何一個 session 衝堂都會被找到", () => {
  const existing = makeCourse("A", [{ day: 2, periods: [7, 8], classroom: "" }]);
  const incoming = makeCourse("B", [
    { day: 1, periods: [1, 2], classroom: "" },
    { day: 2, periods: [8, 9], classroom: "" },
  ]);

  const conflicts = findConflicts(incoming, [existing]);
  assert.equal(conflicts.length, 1);
  assert.deepEqual(conflicts[0].overlappingPeriods, [8]);
});

test("無固定排課的課程不與任何課衝堂", () => {
  const existing = makeCourse("A", [{ day: 2, periods: [3, 4], classroom: "" }]);
  assert.equal(findConflicts(makeCourse("B", []), [existing]).length, 0);
});

test("computeStats 分開統計必修與選修學分", () => {
  const required = makeCourse("A", []);
  const elective = makeCourse("B", []);
  elective.type = "選";
  elective.credits = 2;

  const stats = computeStats([required, elective]);
  assert.deepEqual(stats, { count: 2, credits: 5, requiredCredits: 3, electiveCredits: 2 });
});

test("computeStats 空課表與缺學分", () => {
  assert.deepEqual(computeStats([]), { count: 0, credits: 0, requiredCredits: 0, electiveCredits: 0 });

  const noCredits = makeCourse("A", []);
  noCredits.credits = null;
  assert.equal(computeStats([noCredits]).credits, 0);
});

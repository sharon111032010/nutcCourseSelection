// schedule.js 純邏輯測試：衝堂判斷與學分統計。

import { test } from "node:test";
import assert from "node:assert/strict";
import { findConflicts, computeStats, renderSchedule } from "../../frontend/js/schedule.js";
import { courseKey } from "../../frontend/js/courseIdentity.js";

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

test("解析失敗課程獨立可見、可移除，部分節次仍在格子且文字安全跳脫", () => {
  const unknown = {
    ...makeCourse('X"<', []), semester: "1151", identity_scheme: "snapshot-v4",
    snapshot_id: "s", offering_id: "1", course_name: '<img src=x>', credits: 2,
    parsed: { sessions: [], parse_error: true, no_schedule: true },
    raw: { time: '<script>alert("x")</script>' },
  };
  const partial = { ...unknown, course_id: "P", offering_id: "2", course_name: "部分解析",
    parsed: { sessions: [{ day: 1, periods: [1], classroom: "教室" }], parse_error: true, no_schedule: false } };
  const flexible = { ...unknown, course_id: "F", offering_id: "3", course_name: "機動",
    parsed: { sessions: [], no_schedule: true, parse_error: false } };
  const buttons = [];
  const container = { innerHTML: "", querySelectorAll() { return buttons; } };
  const removed = [];
  buttons.push({ dataset: { removeId: courseKey(unknown) }, addEventListener(_, fn) { this.click = fn; } });
  renderSchedule(container, [unknown, partial, flexible], 2, (key) => removed.push(key));
  assert.match(container.innerHTML, /時間無法解析，無法判斷是否衝堂/);
  assert.match(container.innerHTML, /&lt;script&gt;alert\(&quot;x&quot;\)&lt;\/script&gt;/);
  assert.doesNotMatch(container.innerHTML, /<script>|<img/);
  assert.match(container.innerHTML, /cell-name">部分解析/);
  assert.match(container.innerHTML, /無固定排課時間/);
  assert.equal((container.innerHTML.match(/schedule-unknown/g) || []).length, 1);
  assert.equal((container.innerHTML.match(/原始時間：/g) || []).length, 2);
  buttons[0].click();
  assert.deepEqual(removed, [courseKey(unknown)]);
  assert.equal(computeStats([unknown, partial]).credits, 4);
  assert.equal(computeStats([partial]).credits, 2);
  assert.equal(findConflicts(partial, [{ ...partial, offering_id: "4" }]).length, 1);
});

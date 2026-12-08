import { test } from "node:test";
import assert from "node:assert/strict";
import { analyzeCourses } from "../../frontend/js/analysisStats.js";

const course = (overrides = {}) => ({
  course_id: "A", students: 10, capacity_max: 20, type: "必", category: null,
  parsed: { sessions: [{ day: 1, periods: [1, 2] }], parse_error: false, no_schedule: false },
  ...overrides,
});

test("排行嚴格驗證數字、保留超額與同分順序、限定前十筆", () => {
  const rows = [
    course({ course_id: "A", students: 30, capacity_max: 20 }),
    course({ course_id: "B", students: 30, capacity_max: 0 }),
    course({ course_id: "C", students: "100", capacity_max: 10 }),
    course({ course_id: "D", students: -1 }),
    course({ course_id: "E", students: 0, capacity_max: 5 }),
    course({ course_id: "F", students: 1.2 }),
    ...Array.from({ length: 12 }, (_, i) => course({ course_id: `X${i}`, students: 1 })),
  ];
  const result = analyzeCourses(rows);
  assert.deepEqual(result.rankings.people.slice(0, 2).map((r) => r.course.course_id), ["A", "B"]);
  assert.equal(result.rankings.people.length, 10);
  assert.equal(result.rankings.occupancy[0].value, 150);
  assert.equal(result.quality.overCapacity, 1);
  assert.equal(result.quality.invalidStudents, 3);
  assert.equal(result.quality.excludedOccupancy, 4);
  assert.ok(result.rankings.occupancy.every((r) => r.course.course_id !== "B"));
});

test("同一課程每格只計一次、部分解析保留有效格，品質按課程列計數", () => {
  const rows = [
    course({ parsed: { sessions: [
      { day: 1, periods: [1, 1, 14, -1] }, { day: 1, periods: [1] },
      { day: 7, periods: [3] }, { day: 8, periods: [2] },
    ], parse_error: true } }),
    course({ parsed: { sessions: [{ day: 1, periods: [1] }], parse_error: false } }),
    course({ parsed: { sessions: [], no_schedule: true, parse_error: false } }),
    course({ parsed: { sessions: [], no_schedule: false, parse_error: true } }),
    course({ parsed: null }),
  ];
  const result = analyzeCourses(rows);
  assert.equal(result.heatmap.cells.get("1:1"), 2);
  assert.equal(result.heatmap.cells.get("7:3"), 1);
  assert.equal(result.heatmap.maxPeriod, 14);
  assert.equal(result.quality.noSchedule, 1);
  assert.equal(result.quality.parseError, 2);
  assert.equal(result.quality.invalidSessions, 2);
});

test("修別包含未知；領域只計非空字串；空集合沒有虛構比例", () => {
  const result = analyzeCourses([
    course({ type: "必", category: "人文領域" }),
    course({ type: "選", category: " 人文領域 " }),
    course({ type: "?", category: "藝術領域" }),
    course({ type: null, category: "" }),
  ]);
  assert.deepEqual(result.structure.types, { required: 1, elective: 1, unknown: 2 });
  assert.equal(result.structure.marked, 3);
  assert.deepEqual(result.structure.categories, [{ name: "人文領域", count: 2 }, { name: "藝術領域", count: 1 }]);
  assert.equal(result.total, 4);
  assert.equal(analyzeCourses([]).heatmap.maxPeriod, 12);
  assert.equal(analyzeCourses([]).structure.marked, 0);
});

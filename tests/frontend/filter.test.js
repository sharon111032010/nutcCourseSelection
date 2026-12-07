// filter.js 純邏輯測試：node --test tests/frontend/filter.test.js

import { test } from "node:test";
import assert from "node:assert/strict";
import {
  applyFilters,
  defaultFilters,
  distinctClassNames,
  distinctGeDomains,
  distinctProgramGrades,
  distinctProgramTracks,
  maxPeriod,
} from "../../frontend/js/filter.js";

function makeCourse(overrides = {}) {
  return {
    course_id: "C1",
    course_name: "計算導論",
    class_name: "資工四1",
    teacher: "王小明",
    type: "必",
    category: null,
    division: "day",
    program: { track: "四技", grade: 4 },
    open_for_other_departments: false,
    parsed: {
      sessions: [{ day: 2, periods: [3, 4], classroom: "2703" }],
      parse_error: false,
      no_schedule: false,
    },
    ...overrides,
  };
}

function filtersWith(overrides) {
  return { ...defaultFilters(), ...overrides };
}

test("預設篩選條件不過濾任何課程", () => {
  const courses = [makeCourse(), makeCourse({ course_id: "C2" })];
  assert.equal(applyFilters(courses, defaultFilters()).length, 2);
});

test("關鍵字比對名稱、教師、課程代碼、開課班級", () => {
  const course = makeCourse();
  for (const keyword of ["導論", "王小明", "C1", "資工"]) {
    assert.equal(applyFilters([course], filtersWith({ keyword })).length, 1, `關鍵字 ${keyword} 應命中`);
  }
  assert.equal(applyFilters([course], filtersWith({ keyword: "不存在" })).length, 0);
});

test("關鍵字比對不分大小寫", () => {
  const course = makeCourse({ course_name: "Python Intro" });
  assert.equal(applyFilters([course], filtersWith({ keyword: "python" })).length, 1);
});

test("星期篩選：只留符合的課程", () => {
  const tue = makeCourse();
  const mon = makeCourse({ course_id: "C2", parsed: { sessions: [{ day: 1, periods: [1, 2], classroom: "" }] } });
  assert.deepEqual(applyFilters([tue, mon], filtersWith({ days: [2] })).map((c) => c.course_id), ["C1"]);
});

test("節次完整符合：課程節次必須是選取節次的子集", () => {
  const inside = makeCourse();
  const outside = makeCourse({
    course_id: "C2",
    parsed: { sessions: [{ day: 2, periods: [3, 4, 5], classroom: "" }] },
  });
  assert.equal(applyFilters([inside], filtersWith({ periods: [3, 4] })).length, 1);
  assert.equal(applyFilters([outside], filtersWith({ periods: [3, 4] })).length, 0);
});

test("節次有碰到即可：重疊就算符合", () => {
  const course = makeCourse({
    parsed: { sessions: [{ day: 2, periods: [4, 5], classroom: "" }] },
  });
  assert.equal(applyFilters([course], filtersWith({ periods: [3, 4], periodMode: "overlap" })).length, 1);
  assert.equal(applyFilters([course], filtersWith({ periods: [3, 4], periodMode: "exact" })).length, 0);
});

test("無固定排課的課程無法符合星期／節次條件", () => {
  const flexible = makeCourse({
    parsed: { sessions: [], parse_error: false, no_schedule: true },
  });
  assert.equal(applyFilters([flexible], filtersWith({ days: [2] })).length, 0);
  assert.equal(applyFilters([flexible], defaultFilters()).length, 1);
});

test("多節次課程：任何一個 session 符合即可", () => {
  const course = makeCourse({
    parsed: {
      sessions: [
        { day: 1, periods: [1, 2], classroom: "" },
        { day: 3, periods: [7, 8], classroom: "" },
      ],
    },
  });
  assert.equal(applyFilters([course], filtersWith({ days: [3] })).length, 1);
  assert.equal(applyFilters([course], filtersWith({ days: [5] })).length, 0);
});

test("修別、班級、通識領域、開放外系篩選", () => {
  const required = makeCourse();
  const elective = makeCourse({
    course_id: "C2",
    type: "選",
    class_name: "資工四2",
    category: "人文領域",
    open_for_other_departments: true,
  });

  assert.deepEqual(applyFilters([required, elective], filtersWith({ types: ["必"] })).map((c) => c.course_id), ["C1"]);
  assert.deepEqual(applyFilters([required, elective], filtersWith({ classNames: ["資工四2"] })).map((c) => c.course_id), ["C2"]);
  assert.deepEqual(applyFilters([required, elective], filtersWith({ geDomains: ["人文領域"] })).map((c) => c.course_id), ["C2"]);
  assert.deepEqual(
    applyFilters([required, elective], filtersWith({ onlyOpenForOtherDepartments: true })).map((c) => c.course_id),
    ["C2"]
  );
});

test("學制與年級篩選", () => {
  const tech4 = makeCourse();
  const grad = makeCourse({ course_id: "C2", program: { track: "碩士班", grade: 1 } });
  assert.deepEqual(applyFilters([tech4, grad], filtersWith({ programTracks: ["碩士班"] })).map((c) => c.course_id), ["C2"]);
  assert.deepEqual(applyFilters([tech4, grad], filtersWith({ programGrades: [4] })).map((c) => c.course_id), ["C1"]);
});

test("distinctClassNames 去重並排序", () => {
  const courses = [
    makeCourse({ class_name: "資工四2" }),
    makeCourse({ course_id: "C2", class_name: "資工四1" }),
    makeCourse({ course_id: "C3", class_name: "資工四1" }),
  ];
  assert.deepEqual(distinctClassNames(courses), ["資工四1", "資工四2"]);
});

test("distinctGeDomains 忽略空值並去重", () => {
  const courses = [
    makeCourse({ category: "人文領域" }),
    makeCourse({ course_id: "C2", category: null }),
    makeCourse({ course_id: "C3", category: "人文領域" }),
  ];
  assert.deepEqual(distinctGeDomains(courses), ["人文領域"]);
});

test("distinctProgramTracks 固定用預定義順序顯示", () => {
  const courses = [
    makeCourse({ program: { track: "博士班", grade: 1 } }),
    makeCourse({ course_id: "C2", program: { track: "五專", grade: 5 } }),
    makeCourse({ course_id: "C3", program: { track: null, grade: null } }),
  ];
  assert.deepEqual(distinctProgramTracks(courses), ["五專", "博士班"]);
});

test("distinctProgramGrades 由小到大並忽略空值", () => {
  const courses = [
    makeCourse({ program: { track: "四技", grade: 4 } }),
    makeCourse({ course_id: "C2", program: { track: "四技", grade: 1 } }),
    makeCourse({ course_id: "C3", program: { track: null, grade: null } }),
  ];
  assert.deepEqual(distinctProgramGrades(courses), [1, 4]);
});

test("maxPeriod 至少 12，並取所有 session 的最大節次", () => {
  assert.equal(maxPeriod([]), 12);
  assert.equal(maxPeriod([makeCourse()]), 12);
  const late = makeCourse({
    parsed: { sessions: [{ day: 5, periods: [9, 10, 11, 12, 13], classroom: "" }] },
  });
  assert.equal(maxPeriod([late]), 13);
});

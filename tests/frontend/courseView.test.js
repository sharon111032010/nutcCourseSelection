// courseView.js 測試：課程列 HTML 建構（含 XSS 跳脫）。

import { test } from "node:test";
import assert from "node:assert/strict";
import { periodsLabel, timeCellHtml, tagsHtml, courseRowHtml } from "../../frontend/js/courseView.js";
import { escapeHtml } from "../../frontend/js/utils.js";

function makeCourse(overrides = {}) {
  return {
    course_id: "C1",
    course_name: "計算導論",
    class_name: "資工四1",
    teacher: "王小明",
    type: "必",
    credits: 3,
    students: 50,
    capacity_max: 60,
    category: null,
    pe_activity: null,
    merged_note: null,
    remark: null,
    year_long: false,
    english_taught: false,
    open_for_other_departments: false,
    division: "day",
    group: "---",
    program: { track: null, grade: null },
    parsed: {
      sessions: [{ day: 2, periods: [3, 4], classroom: "2703" }],
      parse_error: false,
      no_schedule: false,
    },
    raw: { time: "星期二第３～４節 (2703)", subject_html: "計算導論" },
    ...overrides,
  };
}

test("periodsLabel：單節、連續節、不連續節", () => {
  assert.equal(periodsLabel([]), "");
  assert.equal(periodsLabel(null), "");
  assert.equal(periodsLabel([3]), "第3節");
  assert.equal(periodsLabel([3, 4, 5]), "第3–5節");
  assert.equal(periodsLabel([2, 4]), "第2、4節");
});

test("timeCellHtml：正常session顯示星期、節次、教室", () => {
  const html = timeCellHtml(makeCourse());
  assert.ok(html.includes("二"));
  assert.ok(html.includes("第3–4節"));
  assert.ok(html.includes("2703"));
});

test("timeCellHtml：機動排課顯示特別標籤", () => {
  const course = makeCourse({ parsed: { sessions: [], parse_error: false, no_schedule: true } });
  assert.ok(timeCellHtml(course).includes("機動排課"));
});

test("timeCellHtml：無session時退回原始時間字樣並跳脫HTML", () => {
  const course = makeCourse({
    parsed: { sessions: [], parse_error: true, no_schedule: false },
    raw: { time: '<img src=x onerror="alert(1)">', subject_html: "" },
  });
  const html = timeCellHtml(course);
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img"));
  assert.match(html, /時間無法解析，無法判斷是否衝堂/);
});

test("部分解析與雙旗標顯示警告而非機動排課", () => {
  const course = makeCourse({
    parsed: { sessions: [{ day: 2, periods: [3, 4], classroom: "A" }], parse_error: true, no_schedule: true },
    raw: { time: '<b>原始</b>' },
  });
  const html = timeCellHtml(course);
  assert.match(html, /無法判斷是否衝堂/);
  assert.match(html, /第3–4節/);
  assert.match(html, /&lt;b&gt;原始&lt;\/b&gt;/);
  assert.doesNotMatch(html, /機動排課/);
  assert.doesNotMatch(courseRowHtml(course, false, false), /is-unscheduled/);
});

test("tagsHtml：夜校、開放外系、領域、備註標籤", () => {
  const course = makeCourse({
    division: "night",
    open_for_other_departments: true,
    category: "人文領域",
    remark: "隨班附讀",
  });
  const html = tagsHtml(course);
  assert.ok(html.includes("夜校"));
  assert.ok(html.includes("開放外系"));
  assert.ok(html.includes("domain-humanities"));
  assert.ok(html.includes("隨班附讀"));
  assert.ok(!html.includes("領域")); // 領域後綴在標籤上被拿掉
});

test("tagsHtml：沒有標籤時顯示破折號", () => {
  assert.equal(tagsHtml(makeCourse()), "—");
});

test("courseRowHtml：所有文字欄位都經過HTML跳脫", () => {
  const course = makeCourse({
    course_name: '<script>alert("xss")</script>',
    teacher: "<b>王小明</b>",
    course_id: 'C"1',
  });
  const html = courseRowHtml(course, false, false);
  assert.ok(!html.includes("<script>"));
  assert.ok(!html.includes("<b>"));
  assert.ok(html.includes("&lt;script&gt;"));
  assert.ok(html.includes("&quot;"));
});

test("courseRowHtml：課表／收藏狀態反映在按鈕上", () => {
  const course = makeCourse();
  const plain = courseRowHtml(course, false, false);
  assert.ok(plain.includes("加入課表"));
  assert.ok(plain.includes("☆"));

  const added = courseRowHtml(course, true, true);
  assert.ok(added.includes("✓ 已加入"));
  assert.ok(added.includes("is-added"));
  assert.ok(added.includes("★"));
  assert.ok(added.includes("is-fav"));
});

test("courseRowHtml：學制徽章與選課人數", () => {
  const course = makeCourse({ program: { track: "四技", grade: 4 }, students: 50, capacity_max: 60 });
  const html = courseRowHtml(course, false, false);
  assert.ok(html.includes("四技"));
  assert.ok(html.includes("四年級"));
  assert.ok(html.includes("50/60"));
});

test("escapeHtml 處理 null/undefined 與特殊字元", () => {
  assert.equal(escapeHtml(null), "");
  assert.equal(escapeHtml(undefined), "");
  assert.equal(escapeHtml("a&b'c\"d<e>"), "a&amp;b&#39;c&quot;d&lt;e&gt;");
});

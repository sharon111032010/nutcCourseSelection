import { test } from "node:test";
import assert from "node:assert/strict";
import { overviewHtml, searchResultsHtml, detailHtml, timeHtml, statusLabel,
  messageHtml, createLatestRequest, exploreResultsHtml, facetOptionsHtml,
  activeFiltersHtml, paginationHtml } from "../../frontend/js/historyView.js";
import { fetchHistoryCourse } from "../../frontend/js/api.js";

const summary = {
  scope: "六學期通識", rule_version: "1", reviews_loaded: false,
  semesters: [
    { semester: "1121", state: "present", offerings: 10, divisions: { day: 8, night: 2 },
      categories: { 人文: 6, 來源未標示領域: 4 } },
    { semester: "1122", state: "present", offerings: 5, divisions: { day: 5 }, categories: { 人文: 5 } },
    { semester: "1131", state: "empty", offerings: 0, divisions: {}, categories: {} },
    ...["1132", "1141", "1142"].map((semester) => ({ semester, state: "missing", offerings: null })),
  ],
};

test("六學期統計、缺少快照、領域及單學期切換", () => {
  const all = overviewHtml(summary);
  assert.match(all, /offering 數<strong>15/);
  assert.match(all, /有資料學期<strong>2 \/ 6/);
  assert.match(all, /來源未標示領域/);
  assert.match(all, /缺少快照：1132、1141、1142/);
  assert.match(all, /width:50%/);
  const one = overviewHtml(summary, "1121");
  assert.match(one, /offering 數<strong>10/);
  assert.doesNotMatch(one, /1122/);
  assert.match(overviewHtml(summary, "1142"), /沒有快照/);
  assert.match(overviewHtml(summary, "1131"), /空快照/);
});

test("搜尋結果顯示逐筆四種狀態與安全的按鈕屬性", () => {
  const html = searchResultsHtml({ results: [{
    name: '<img src=x onerror="bad()">', semester_count: 2, semesters: ["1121", "1122"],
    offering_count: 4, parent_status_counts: { candidate: 1, confirmed: 1, conflict: 1, unknown: 1 },
    parent_reasons: ['"><script>'], subject_variants: ["手語"],
  }] });
  assert.match(html, /candidate 1／confirmed 1／conflict 1／unknown 1/);
  assert.match(html, /data-result-index="0"/);
  assert.doesNotMatch(html, /<img|<script>/);
  assert.match(html, /&lt;img/);
  assert.match(searchResultsHtml({ results: [] }), /找不到/);
});

test("四種身份與部分確認保持逐筆顯示", () => {
  const rows = ["candidate", "confirmed", "conflict", "unknown"].map((status, i) => ({
    semester: "1121", course_id: `C${i}`, division: "day", teacher: '<img src=x>',
    classes: [{ name: '" onclick="bad' }], parent_status: status,
    variant_status: "unknown", parent_reasons: ["原因"], variant_reasons: [], sessions: [],
    students_observed: 0,
  }));
  const html = detailHtml({ name: "<script>", summary, offerings: rows, reviews_loaded: true });
  for (const status of ["candidate", "confirmed", "conflict", "unknown"]) {
    assert.ok(html.includes(statusLabel(status)));
  }
  assert.match(html, /推定相同，尚未確認/);
  assert.match(html, /同名來源紀錄群，並非已確認/);
  assert.doesNotMatch(html, /<script>|<img/);
  assert.match(html, /&quot; onclick=&quot;bad/);
  assert.match(html, />0<\/td>/);
});

test("詳情保留完整歷史並逐筆標示篩選命中", () => {
  const html = detailHtml({ name: "測試", summary, offerings: [
    { semester: "1121", course_id: "A", matches_filter: true, classes: [{ name: "甲班" }, { name: "乙班" }] },
    { semester: "1122", course_id: "B", matches_filter: false, subject_variant: "子項" },
  ] });
  assert.match(html, /符合篩選/);
  assert.match(html, /未符合篩選/);
  assert.match(html, /甲班、乙班/);
  assert.match(html, /子項/);
  assert.match(html, /1121/);
  assert.match(html, /1122/);
  assert.doesNotMatch(detailHtml({ summary, offerings: [{ course_id: "A" }] }), /未符合篩選/);
});

test("詳情請求保留探索篩選，不修改既有參數", async () => {
  const oldFetch = globalThis.fetch;
  let requested;
  globalThis.fetch = async (url) => { requested = url; return { ok: true, json: async () => ({}) }; };
  try {
    const filters = new URLSearchParams([["semester", "1121"], ["semester", "1122"], ["teacher", "王"]]);
    await fetchHistoryCourse("心理學", filters);
    const params = new URL(requested, "http://localhost").searchParams;
    assert.equal(params.get("name"), "心理學");
    assert.deepEqual(params.getAll("semester"), ["1121", "1122"]);
    assert.equal(params.get("teacher"), "王");
    assert.equal(params.get("min_semesters"), "1");
    assert.equal(filters.has("name"), false);
    await fetchHistoryCourse("心理學");
    assert.equal(new URL(requested, "http://localhost").searchParams.has("min_semesters"), false);
  } finally {
    globalThis.fetch = oldFetch;
  }
});

test("顯示所有時段，解析失敗時保留安全的原始時間", () => {
  const html = timeHtml({
    sessions: [{ day: 1, periods: [1, 2], classroom: "A" },
      { day: 3, periods: [5], classroom: "B" }],
    time_parse_error: true, time_raw: '<img src=x onerror="bad()">',
  });
  assert.match(html, /星期一/);
  assert.match(html, /星期三/);
  assert.match(html, /時間未完整解析/);
  assert.doesNotMatch(html, /<img/);
  assert.match(timeHtml({ sessions: [], time_raw: "週五待定" }), /週五待定/);
});

test("空資料與 API 錯誤提示安全", () => {
  assert.match(detailHtml({ summary: { semesters: [] }, offerings: [] }), /沒有開課紀錄/);
  assert.match(messageHtml("<錯誤>", true), /history-error/);
  assert.match(messageHtml("<錯誤>", true), /&lt;錯誤&gt;/);
});

test("後發搜尋先完成時，舊回應不覆寫結果", async () => {
  const latest = createLatestRequest();
  let oldResolve, newResolve;
  let visible = "";
  const old = new Promise((resolve) => { oldResolve = resolve; });
  const newer = new Promise((resolve) => { newResolve = resolve; });
  const firstCurrent = latest.next();
  const first = old.then((x) => { if (firstCurrent()) visible = x; });
  const secondCurrent = latest.next();
  const second = newer.then((x) => { if (secondCurrent()) visible = x; });
  newResolve("新搜尋");
  await second;
  oldResolve("舊搜尋");
  await first;
  assert.equal(visible, "新搜尋");
  latest.invalidate();
  assert.equal(secondCurrent(), false);
});

test("探索結果區分命中與完整歷史，並跳脫來源值", () => {
  const html = exploreResultsHtml({ pagination: { total_groups: 1 }, matching_offering_count: 1,
    coverage: summary.semesters,
    results: [{ name: '<img src=x onerror="bad">', subject_variants: ["<子項>"],
      matching: { semesters: ["1121"], semester_count: 1, offering_count: 1,
        parent_status_counts: { confirmed: 1 } },
      full_history: { semester_count: 2, offering_count: 3,
        parent_status_counts: { confirmed: 1, candidate: 2 } } }] });
  assert.match(html, /符合條件：1 學期/);
  assert.match(html, /完整歷史：2 學期、3 筆/);
  assert.match(html, /完整 API 範圍（6 學期）/);
  assert.match(html, /candidate 2/);
  assert.doesNotMatch(html, /<img|<子項>/);
  assert.match(html, /&lt;img/);
  assert.match(exploreResultsHtml({ pagination: { total_groups: 0 }, results: [] }), /沒有符合/);
  assert.match(exploreResultsHtml({ coverage: [{ semester: "1151" }], pagination: { total_groups: 0 }, results: [] }),
    /完整 API 範圍（1 學期）/);
  assert.match(detailHtml({ summary: { semesters: [{ semester: "1151", state: "present" }] }, offerings: [] }),
    /API 回報的 1 學期中 1 學期有資料/);
});

test("動態篩選選項及選擇值安全呈現", () => {
  const params = new URLSearchParams([["category", '"><svg>'], ["credits_unknown", "1"]]);
  const options = [{ kind: "value", value: '"><svg>', group_count: 2 },
    { kind: "unmarked", value: null, group_count: 1 }];
  const html = facetOptionsHtml(options, "category", params);
  assert.doesNotMatch(html, /<svg>/);
  assert.match(html, /&quot;&gt;&lt;svg&gt;/);
  assert.match(html, /來源未標示領域/);
  assert.match(html, / checked/);
  assert.match(activeFiltersHtml(params), /學分未知/);
  assert.doesNotMatch(activeFiltersHtml(params), /<svg>/);
  assert.match(paginationHtml({ page: 1, total_pages: 1 }), /上一頁<\/button>.*下一頁<\/button>/);
  assert.equal((paginationHtml({ page: 1, total_pages: 1 }).match(/ disabled/g) || []).length, 2);
});

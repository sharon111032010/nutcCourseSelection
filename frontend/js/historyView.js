// Pure view helpers: all source text is escaped, and chart widths are validated numbers.
import { DAY_LABELS, escapeHtml } from "./utils.js";
import { periodsLabel } from "./courseView.js";

const STATUS_LABELS = {
  candidate: "candidate：推定相同，尚未確認",
  confirmed: "confirmed：人工確認",
  conflict: "conflict：資料有衝突",
  unknown: "unknown：證據不足",
};
const COVERAGE_LABELS = { present: "有資料", empty: "空快照", missing: "缺少快照" };
const DIVISION_LABELS = { day: "日間部", night: "進修部" };
const count = (value) => Number.isSafeInteger(value) && value >= 0 ? value : 0;
const text = (value, fallback = "—") => escapeHtml(value == null || value === "" ? fallback : value);

export function statusLabel(status) {
  return STATUS_LABELS[status] || "unknown：證據不足";
}

function bars(entries) {
  if (!entries.length) return '<p class="history-muted">沒有可顯示的資料。</p>';
  const max = Math.max(1, ...entries.map(([, n]) => count(n)));
  return `<div class="history-bars">${entries.map(([label, n]) => {
    const value = count(n);
    const width = Math.round(value / max * 100);
    return `<div class="history-bar-row"><span class="history-bar-label">${text(label)}</span>` +
      `<span class="history-bar-track" aria-hidden="true"><span class="history-bar-fill" style="display:block;width:${width}%"></span></span>` +
      `<span>${value}</span></div>`;
  }).join("")}</div>`;
}

function mergeCounts(semesters, key) {
  const totals = new Map();
  for (const sem of semesters) {
    if (sem.state === "missing") continue;
    for (const [label, n] of Object.entries(sem[key] || {})) {
      totals.set(label, (totals.get(label) || 0) + count(n));
    }
  }
  return [...totals].sort(([a], [b]) => a.localeCompare(b, "zh-Hant"));
}

export function overviewHtml(summary, selected = "all") {
  const all = Array.isArray(summary?.semesters) ? summary.semesters : [];
  const terms = selected === "all" ? all : all.filter((s) => s.semester === selected);
  const present = terms.filter((s) => s.state === "present");
  const available = terms.filter((s) => s.state !== "missing");
  const missing = terms.filter((s) => s.state === "missing");
  const total = available.reduce((sum, s) => sum + count(s.offerings), 0);
  const divisionCounts = new Map(mergeCounts(terms, "divisions"));
  const divisions = [["day", divisionCounts.get("day") || 0], ["night", divisionCounts.get("night") || 0],
    ...[...divisionCounts].filter(([name]) => name !== "day" && name !== "night")];
  const categories = mergeCounts(terms, "categories");
  const noData = available.length === 0;
  const coverage = terms.map((s) => `${text(s.semester)}：${text(COVERAGE_LABELS[s.state] || "未知")}`).join("；");
  const review = summary?.reviews_loaded ? "已載入人工確認資料" : "未載入人工確認資料";
  const cards = noData ? '<p class="history-warning">所選學期沒有快照，無法計算統計。</p>' :
    `<div class="history-cards"><div class="history-card">offering 數<strong>${total}</strong></div>` +
    `<div class="history-card">有資料學期<strong>${present.length} / ${terms.length}</strong></div>` +
    divisions.map(([name, n]) => `<div class="history-card">${text(DIVISION_LABELS[name] || name)}<strong>${n}</strong></div>`).join("") +
    `</div>`;
  const maxTerm = Math.max(1, ...available.map((s) => count(s.offerings)));
  const termBars = `<div class="history-bars">${terms.map((s) => {
    if (s.state === "missing") {
      return `<div class="history-bar-row"><span>${text(s.semester)}</span><span>缺少快照</span><span>—</span></div>`;
    }
    const n = count(s.offerings);
    const width = Math.round(n / maxTerm * 100);
    return `<div class="history-bar-row"><span>${text(s.semester)}</span>` +
      `<span class="history-bar-track" aria-hidden="true"><span class="history-bar-fill" style="display:block;width:${width}%"></span></span><span>${n}</span></div>`;
  }).join("")}</div>`;
  const categoryByTerm = available.map((s) =>
    `<h4>${text(s.semester)}（${text(COVERAGE_LABELS[s.state] || "未知")}）</h4>${bars(Object.entries(s.categories || {}))}`
  ).join("");
  return `<p>${text(summary?.scope)}</p><p>${text(review)}；配對規則版本 ${text(summary?.rule_version)}</p>` +
    `<p>快照覆蓋：${coverage || "—"}</p>` +
    (missing.length ? `<p class="history-warning">缺少快照：${missing.map((s) => text(s.semester)).join("、")}；未視為零開課。</p>` : "") +
    cards + `<h3>各學期 offering 數</h3>${termBars || '<p>沒有學期資料。</p>'}` +
    `<h3>所選範圍領域分布</h3>${bars(categories)}` +
    `<h3>各學期領域分布</h3>${categoryByTerm || '<p>沒有可用快照。</p>'}`;
}

export function searchResultsHtml(data) {
  const results = Array.isArray(data?.results) ? data.results : [];
  if (!results.length) return '<p>找不到符合的課程名稱。</p>';
  return `<p>找到 ${results.length} 個名稱群${data.truncated ? "（結果已達上限，請縮小查詢範圍）" : ""}。</p>` +
    `<ul class="history-result-list">${results.map((r, i) => {
      const counts = r.parent_status_counts || {};
      const labels = Object.keys(STATUS_LABELS).map((s) => `${text(s)} ${count(counts[s])}`).join("／");
      return `<li class="history-result"><button type="button" class="btn-ghost" data-result-index="${i}">${text(r.name)}</button>` +
        `<p>出現於 ${count(r.semester_count)} 學期：${text((r.semesters || []).join("、"))}；${count(r.offering_count)} 筆 offering</p>` +
        `<p>母課程逐筆狀態：${labels}</p>` +
        `<p>原因：${text((r.parent_reasons || []).join("、"), "無額外提示")}；子項：${text((r.subject_variants || []).join("、"), "來源未標示可辨識子項")}</p></li>`;
    }).join("")}</ul>`;
}

export function exploreResultsHtml(data) {
  const rows = Array.isArray(data?.results) ? data.results : [];
  const total = count(data?.pagination?.total_groups);
  const coverage = Array.isArray(data?.coverage) ? data.coverage : [];
  const missing = coverage.filter((c) => c.state === "missing");
  const intro = `<p>符合 ${total} 個名稱群、${count(data?.matching_offering_count)} 筆 offering。` +
    `同名群不等於已確認相同課程；詳情顯示完整 API 範圍（${coverage.length} 學期）。</p>` +
    `<p>${data?.reviews_loaded ? "已載入人工確認資料" : "未載入人工確認資料"}</p>` +
    (missing.length ? `<p class="history-warning">缺少快照：${missing.map((c) => text(c.semester)).join("、")}；未視為零開課。</p>` : "") +
    (count(data?.unnamed_offering_count) ? `<p class="history-warning">有 ${count(data.unnamed_offering_count)} 筆來源未標示課名，無法列入名稱群。</p>` : "");
  if (!rows.length) return intro + "<p>目前這一頁沒有符合的名稱群。</p>";
  const formatCounts = (counts) => Object.keys(STATUS_LABELS)
    .map((status) => `${text(status)} ${count(counts?.[status])}`).join("／");
  return intro + `<ul class="history-result-list">${rows.map((r, i) => {
    const matched = r.matching || {};
    const full = r.full_history || {};
    return `<li class="history-result"><button type="button" class="btn-ghost" data-result-index="${i}">${text(r.name)}</button>` +
      `<p>符合條件：${count(matched.semester_count)} 學期（${text((matched.semesters || []).join("、"))}）、${count(matched.offering_count)} 筆</p>` +
      `<p>符合狀態：${formatCounts(matched.parent_status_counts)}</p>` +
      `<p>完整歷史：${count(full.semester_count)} 學期、${count(full.offering_count)} 筆；${formatCounts(full.parent_status_counts)}</p>` +
      `<p>子項：${text((r.subject_variants || []).join("、"), "來源未標示可辨識子項")}</p></li>`;
  }).join("")}</ul>`;
}

export function facetOptionsHtml(options, field, params, coverage = []) {
  if (!Array.isArray(options) || !options.length) return '<span class="history-muted">無可用選項</span>';
  const coverageByTerm = Object.fromEntries(coverage.map((c) => [c.semester, c.state]));
  return options.map((option) => {
    const special = option.kind === "unmarked" || option.kind === "unknown";
    const name = special ? (field === "category" ? "category_unmarked" : "credits_unknown") : field;
    const value = special ? "1" : String(option.value);
    const selected = params.getAll(name).includes(value);
    let label = special ? (field === "category" ? "來源未標示領域" : "學分未知") : value;
    if (field === "parent_status") label = statusLabel(value);
    if (field === "credits" && !special) label = `${value} 學分`;
    if (field === "semester" && coverageByTerm[value] === "missing") label += "（缺少快照）";
    return `<label><input type="checkbox" name="${text(name)}" value="${text(value)}"${selected ? " checked" : ""} /> ` +
      `${text(label)}（${count(option.group_count)}）</label>`;
  }).join("");
}

export function activeFiltersHtml(params) {
  const labels = {
    q: "關鍵字", semester: "學期", division: "學制", category: "領域",
    category_unmarked: "來源未標示領域", teacher: "教師包含", credits: "學分",
    credits_unknown: "學分未知", parent_status: "母課程狀態", min_semesters: "最低學期數",
  };
  const parts = [];
  for (const [key, value] of params) {
    if (!labels[key] || !value || (key === "min_semesters" && value === "1")) continue;
    const display = key === "division" ? (DIVISION_LABELS[value] || value) : value;
    parts.push(key.endsWith("_unmarked") || key.endsWith("_unknown") ?
      text(labels[key]) : `${text(labels[key])}：${text(display)}`);
  }
  return `<p>已選條件：${parts.length ? parts.join("；") : "無（全部名稱群）"}</p>`;
}

export function paginationHtml(pagination) {
  const page = count(pagination?.page) || 1;
  const totalPages = count(pagination?.total_pages);
  return `<button type="button" class="btn-ghost" data-page-action="prev"${page <= 1 ? " disabled" : ""}>上一頁</button>` +
    `<span>第 ${totalPages ? page : 0} / ${totalPages} 頁</span>` +
    `<button type="button" class="btn-ghost" data-page-action="next"${!totalPages || page >= totalPages ? " disabled" : ""}>下一頁</button>`;
}

export function timeHtml(row) {
  const sessions = Array.isArray(row.sessions) ? row.sessions : [];
  const blocks = sessions.map((session) => {
    const day = DAY_LABELS[session.day] || "?";
    const periods = Array.isArray(session.periods) ? session.periods.filter(Number.isSafeInteger) : [];
    return `星期${text(day)} ${text(periodsLabel(periods), "節次未知")}（${text(session.classroom, "教室未標示")}）`;
  });
  let result = blocks.map((block) => `<div>${block}</div>`).join("");
  if (row.time_parse_error) {
    result += `<div class="history-warning">時間未完整解析；原始時間：${text(row.time_raw, "未提供")}</div>`;
  } else if (!sessions.length) {
    result += `<div>${row.time_no_schedule ? "機動排課／未標示時間" : text(row.time_raw, "時間未知")}</div>`;
  }
  return result;
}

function statusHtml(status, reasons) {
  return `<span class="history-status">${text(statusLabel(status))}</span>` +
    (Array.isArray(reasons) && reasons.length ? `<div>${reasons.map((r) => text(r)).join("、")}</div>` : "");
}

export function detailHtml(data) {
  const summary = data?.summary || {};
  const semesters = Array.isArray(summary.semesters) ? summary.semesters : [];
  const seen = semesters.filter((s) => s.state !== "missing" && count(s.offerings) > 0);
  const present = semesters.filter((s) => s.state === "present");
  const rows = Array.isArray(data?.offerings) ? data.offerings : [];
  const hasMatches = rows.some((r) => typeof r.matches_filter === "boolean");
  const coverage = semesters.map((s) => `${text(s.semester)}：${text(COVERAGE_LABELS[s.state] || "未知")}`).join("；");
  const table = rows.map((r) => {
    const classes = Array.isArray(r.classes) ? r.classes.map((c) => text(c.name)).join("、") : "";
    return `<tr>${hasMatches ? `<td>${r.matches_filter === true ? "符合篩選" : "未符合篩選"}</td>` : ""}` +
      `<td>${text(r.semester)}</td><td>${text(DIVISION_LABELS[r.division] || r.division)}</td>` +
      `<td>${text(r.course_id)}</td><td>${text(r.subject_variant, "來源未標示可辨識子項")}</td>` +
      `<td>${text(r.teacher)}</td><td>${classes || "—"}<br>組別：${text(r.group)}</td>` +
      `<td>${timeHtml(r)}</td><td>${text(r.students_observed)}</td>` +
      `<td>${statusHtml(r.parent_status, r.parent_reasons)}</td><td>${statusHtml(r.variant_status, r.variant_reasons)}</td></tr>`;
  }).join("");
  return `<h3>${text(data?.name)}</h3>` +
    `<p>同名來源紀錄群，並非已確認為同一門課。出現於 ${seen.length} 學期；API 回報的 ${semesters.length} 學期中 ${present.length} 學期有資料。</p>` +
    `<p>快照覆蓋：${coverage || "—"}</p>` +
    `<p>${data?.reviews_loaded ? "已載入人工確認資料" : "未載入人工確認資料"}。學生人數為觀察值，不應跨組別加總為不重複學生數。</p>` +
    (rows.length ? `<p class="table-hint">← 左右滑動查看完整開課紀錄 →</p>` +
      `<div class="history-table-wrap" role="region" aria-label="課程歷史開課紀錄，可左右捲動" tabindex="0"><table class="history-table"><thead><tr>` +
      `${hasMatches ? "<th>篩選命中</th>" : ""}<th>學期</th><th>學制</th><th>開課代碼</th><th>子項</th><th>教師</th><th>班級／組別</th>` +
      `<th>星期／節次／教室</th><th>人數觀察值</th><th>母課程狀態</th><th>子項狀態</th></tr></thead>` +
      `<tbody>${table}</tbody></table></div>` : "<p>沒有開課紀錄。</p>");
}

export function messageHtml(message, error = false) {
  return `<p class="${error ? "history-error" : "history-muted"}">${text(message)}</p>`;
}

// A request token prevents a slower, older response from overwriting newer state.
export function createLatestRequest() {
  let current = 0;
  return {
    next() { const token = ++current; return () => token === current; },
    invalidate() { current++; },
  };
}

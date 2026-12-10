import { fetchCourses, fetchSemesters } from "./api.js";
import { analyzeCourses } from "./analysisStats.js";
import { DAY_LABELS, escapeHtml } from "./utils.js";
import { updateProvenanceNotice } from "./provenanceNotice.js";

const el = {
  state: document.getElementById("analysis-state"),
  provenanceNotice: document.getElementById("source-provenance-notice"),
  retry: document.getElementById("analysis-retry"),
  content: document.getElementById("analysis-content"),
  semester: document.getElementById("analysis-semester"),
  semesterSelect: document.getElementById("analysis-semester-select"),
  homeLink: document.getElementById("analysis-home-link"),
  updated: document.getElementById("analysis-updated"),
  count: document.getElementById("analysis-count"),
  kpis: document.getElementById("analysis-kpis"),
  quality: document.getElementById("analysis-quality"),
  rankDescription: document.getElementById("ranking-description"),
  rankBody: document.getElementById("ranking-body"),
  heatmap: document.getElementById("analysis-heatmap"),
  types: document.getElementById("analysis-types"),
  coverage: document.getElementById("analysis-coverage"),
  categories: document.getElementById("analysis-categories"),
  rankButtons: document.querySelectorAll("[data-ranking]"),
};
const number = (n) => n.toLocaleString("zh-TW");
const validCount = (n) => Number.isSafeInteger(n) && n >= 0;
const text = (value) => escapeHtml(typeof value === "string" && value.trim() ? value : "—");
const percent = (n, total) => total ? `${(n / total * 100).toFixed(1)}%` : "—";
let stats = null;
let ranking = "people";
let requestId = 0;
let selectedSemester = new URLSearchParams(globalThis.window?.location?.search || "").get("semester") || "";

function rankHtml(entry, index) {
  const course = entry.course;
  const students = validCount(course.students) ? number(course.students) : "—";
  const capacity = validCount(course.capacity_max) ? number(course.capacity_max) : "—";
  const ratio = validCount(course.students) && validCount(course.capacity_max) && course.capacity_max > 0 ?
    `${(course.students / course.capacity_max * 100).toFixed(1)}%` : "—";
  const over = validCount(course.students) && validCount(course.capacity_max) &&
    course.capacity_max > 0 && course.students > course.capacity_max;
  const division = course.division === "day" ? "日間部" : course.division === "night" ? "進修部" : "未知部別";
  return `<tr><td>${index + 1}</td><td><span class="rank-course">${text(course.course_name)}</span>` +
    `<div class="rank-sub">${text(course.course_id)}</div></td><td>${text(course.teacher)}</td>` +
    `<td>${text(course.class_name)}<div class="rank-sub">${division}／${text(course.program?.track)}</div></td>` +
    `<td>${students}／${capacity}</td><td class="${over ? "over-capacity" : ""}">${ratio}${over ? " 超額" : ""}</td>` +
    `<td>${text(course.merged_note)}</td></tr>`;
}

function renderRanking() {
  const list = stats.rankings[ranking];
  el.rankDescription.textContent = ranking === "people" ?
    `已選人數前 10 筆；無效人數 ${number(stats.quality.invalidStudents)} 筆未列入。` :
    `已選人數 ÷ 正數名額上限；${number(stats.quality.excludedOccupancy)} 筆因人數或上限無效而排除。`;
  el.rankBody.innerHTML = list.length ? list.map(rankHtml).join("") :
    '<tr><td colspan="7">沒有符合排行條件的資料。</td></tr>';
  el.rankButtons.forEach((button) => {
    const active = button.dataset.ranking === ranking;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function heatmapHtml(heatmap) {
  // Avoid allocating an unbounded table for corrupt, enormous period numbers.
  if (heatmap.maxPeriod > 1000) return '<p class="analysis-muted">節次數值過大，無法安全顯示熱力圖，請檢查來源資料。</p>';
  let html = '<table class="heat-table"><thead><tr><th scope="col">節次</th>';
  for (let day = 1; day <= 7; day++) html += `<th scope="col">星期${DAY_LABELS[day]}</th>`;
  html += "</tr></thead><tbody>";
  for (let period = 1; period <= heatmap.maxPeriod; period++) {
    html += `<tr><th scope="row">第 ${period} 節</th>`;
    for (let day = 1; day <= 7; day++) {
      const value = heatmap.cells.get(`${day}:${period}`) || 0;
      const level = !value ? 0 : value / heatmap.maxCount <= 1 / 3 ? 1 : value / heatmap.maxCount <= 2 / 3 ? 2 : 3;
      html += `<td class="heat-${level}" data-day="${day}" data-period="${period}">${number(value)}</td>`;
    }
    html += "</tr>";
  }
  return html + "</tbody></table>";
}

function barsHtml(entries, denominator) {
  if (!entries.length) return '<p class="analysis-muted">沒有領域標記資料。</p>';
  return `<div class="structure-bars">${entries.map(({ name, count }) => {
    const width = denominator ? count / denominator * 100 : 0;
    return `<div class="structure-row"><span>${text(name)}</span>` +
      `<span class="structure-track" aria-hidden="true"><span class="structure-fill" style="display:block;width:${width}%"></span></span>` +
      `<strong class="structure-value">${number(count)} · ${percent(count, denominator)}</strong></div>`;
  }).join("")}</div>`;
}

function render(data) {
  stats = analyzeCourses(data.courses);
  el.semester.textContent = data.semester;
  const updated = typeof data.updated_at === "string" ? new Date(data.updated_at) : null;
  el.updated.textContent = updated && !Number.isNaN(updated.getTime()) ? updated.toLocaleString("zh-TW") : "未知";
  el.count.textContent = number(stats.total);
  const kpis = [["快取開課資料列", number(stats.total)], ["已標記通識領域", number(stats.structure.marked)],
    ["無固定時間", number(stats.quality.noSchedule)], ["正數名額超額", number(stats.quality.overCapacity)]];
  el.kpis.innerHTML = kpis.map(([label, value]) => `<div class="analysis-kpi">${label}<strong>${value}</strong>筆</div>`).join("");
  const q = stats.quality;
  const quality = [["無效已選人數", q.invalidStudents], ["使用率排除", q.excludedOccupancy],
    ["正數名額超額", q.overCapacity], ["無固定時間", q.noSchedule],
    ["時間解析不完整", q.parseError], ["無效時段資料", q.invalidSessions]];
  el.quality.innerHTML = quality.map(([label, value]) =>
    `<div class="quality-item">${label}<strong>${number(value)}</strong></div>`).join("");
  renderRanking();
  el.heatmap.innerHTML = heatmapHtml(stats.heatmap);
  const t = stats.structure.types;
  el.types.innerHTML = barsHtml([{ name: "必修", count: t.required }, { name: "選修", count: t.elective },
    { name: "未知／其他", count: t.unknown }], stats.total);
  el.coverage.textContent = `領域標記 ${number(stats.structure.marked)} / ${number(stats.total)} 筆（覆蓋率 ${percent(stats.structure.marked, stats.total)}）；領域比例以已標記資料為分母。`;
  el.categories.innerHTML = barsHtml(stats.structure.categories, stats.structure.marked);
}

async function load() {
  const id = ++requestId;
  const semester = selectedSemester;
  el.content.hidden = true;
  el.retry.hidden = true;
  el.state.classList.remove("is-error");
  el.state.textContent = "課程資料載入中…";
  updateProvenanceNotice(el.provenanceNotice, null);
  try {
    const data = await fetchCourses(semester);
    if (id !== requestId) return;
    updateProvenanceNotice(el.provenanceNotice, data);
    if (!data || typeof data !== "object") throw new Error("invalid response");
    if (data.status === "loading" || data.status === "empty") {
      el.state.textContent = "課程快取尚未就緒，請稍後重試讀取。";
      el.retry.hidden = false;
      return;
    }
    if (data.status === "error") {
      el.state.textContent = "課程快取發生錯誤，無法分析。";
      el.state.classList.add("is-error");
      el.retry.hidden = false;
      return;
    }
    if (data.status !== "ready" || data.semester !== semester ||
        !Array.isArray(data.courses)) throw new Error("invalid course response");
    if (!data.courses.length) {
      el.state.textContent = `目前快取學期 ${data.semester} 沒有課程資料，無法計算分析。`;
      el.retry.hidden = false;
      return;
    }
    render(data);
    el.state.textContent = "";
    el.content.hidden = false;
  } catch (err) {
    if (id !== requestId) return;
    el.state.textContent = err.code === "cache_not_found" ?
      `${semester} 尚無本地快取，請至課程規劃頁明確更新。` : "無法讀取課程資料，請稍後重試。";
    el.state.classList.add("is-error");
    el.retry.hidden = false;
    console.warn("無法讀取課程資料", err);
  }
}

el.rankButtons.forEach((button) => button.addEventListener("click", () => {
  if (!stats || !["people", "occupancy"].includes(button.dataset.ranking)) return;
  ranking = button.dataset.ranking;
  renderRanking();
}));
el.retry.addEventListener("click", load);

function syncSemesterUrl() {
  if (el.homeLink) el.homeLink.href = `/?${new URLSearchParams({ semester: selectedSemester })}`;
  if (globalThis.window?.location && window.history) {
    const url = new URL(window.location.href);
    url.searchParams.set("semester", selectedSemester);
    window.history.replaceState(null, "", url);
  }
}

if (el.semesterSelect) el.semesterSelect.addEventListener("change", () => {
  selectedSemester = el.semesterSelect.value;
  syncSemesterUrl();
  load();
});

async function initialize() {
  el.state.textContent = "課程資料載入中…";
  el.content.hidden = true;
  try {
    const { options } = await fetchSemesters();
    if (!options.some((o) => o.value === selectedSemester)) selectedSemester = options[0]?.value || "";
    const list = options;
    if (el.semesterSelect) {
      el.semesterSelect.innerHTML = list.map((o) =>
        `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</option>`).join("");
      el.semesterSelect.value = selectedSemester;
      el.semesterSelect.disabled = !selectedSemester;
    }
    if (!selectedSemester) {
      el.state.textContent = "目前尚無已發布的學期課程。";
      el.retry.hidden = true;
      return;
    }
    syncSemesterUrl();
    await load();
  } catch {
    el.state.textContent = "無法讀取本地學期清單，請稍後重試。";
    el.retry.hidden = false;
  }
}

initialize();

import { fetchHistorySummary, searchHistoryCourses, fetchHistoryCourse } from "./api.js";
import { overviewHtml, searchResultsHtml, detailHtml, messageHtml, createLatestRequest } from "./historyView.js";

const el = {
  semester: document.getElementById("history-semester"),
  overview: document.getElementById("history-overview"),
  retry: document.getElementById("history-retry"),
  form: document.getElementById("history-search-form"),
  query: document.getElementById("history-query"),
  results: document.getElementById("history-results"),
  detailSection: document.getElementById("history-detail-section"),
  detail: document.getElementById("history-detail"),
};
const state = { summary: null, results: [] };
const latestSummary = createLatestRequest();
const latestSearch = createLatestRequest();
const latestDetail = createLatestRequest();

async function loadSummary() {
  const current = latestSummary.next();
  el.overview.innerHTML = messageHtml("歷史資料載入中…");
  el.retry.hidden = true;
  try {
    const summary = await fetchHistorySummary();
    if (!current()) return;
    state.summary = summary;
    el.overview.innerHTML = overviewHtml(summary, el.semester.value);
  } catch (err) {
    if (!current()) return;
    state.summary = null;
    el.overview.innerHTML = messageHtml(err.message || "歷史資料載入失敗", true);
    el.retry.hidden = false;
  }
}

el.semester.addEventListener("change", () => {
  if (state.summary) el.overview.innerHTML = overviewHtml(state.summary, el.semester.value);
});
el.retry.addEventListener("click", loadSummary);
el.form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const query = el.query.value.trim();
  const current = latestSearch.next();
  latestDetail.invalidate();
  el.detailSection.hidden = true;
  state.results = [];
  if (!query) {
    el.results.innerHTML = messageHtml("請輸入課程名稱。", true);
    return;
  }
  el.results.innerHTML = messageHtml("搜尋中…");
  try {
    const data = await searchHistoryCourses(query);
    if (!current()) return;
    state.results = data.results || [];
    el.results.innerHTML = searchResultsHtml(data);
  } catch (err) {
    if (current()) el.results.innerHTML = messageHtml(err.message || "搜尋失敗", true);
  }
});

el.results.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-result-index]");
  if (!button || !el.results.contains(button)) return;
  const index = Number(button.dataset.resultIndex);
  if (!Number.isSafeInteger(index) || !state.results[index]) return;
  const current = latestDetail.next();
  el.detailSection.hidden = false;
  el.detail.innerHTML = messageHtml("課程歷史載入中…");
  try {
    const data = await fetchHistoryCourse(state.results[index].name);
    if (current()) el.detail.innerHTML = detailHtml(data);
  } catch (err) {
    if (current()) el.detail.innerHTML = messageHtml(err.message || "課程歷史載入失敗", true);
  }
});

loadSummary();

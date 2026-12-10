import { fetchHistorySummary, fetchHistoryExplore, fetchHistoryCourse } from "./api.js";
import { overviewHtml, exploreResultsHtml, facetOptionsHtml, activeFiltersHtml, paginationHtml,
  detailHtml, messageHtml, createLatestRequest } from "./historyView.js";
import { escapeHtml } from "./utils.js";
import { updateProvenanceNotice } from "./provenanceNotice.js";

const el = {
  provenanceNotice: document.getElementById("source-provenance-notice"),
  exploreTab: document.getElementById("explore-tab"),
  overviewTab: document.getElementById("overview-tab"),
  explorePanel: document.getElementById("explore-panel"),
  overviewPanel: document.getElementById("overview-panel"),
  semester: document.getElementById("history-semester"),
  overview: document.getElementById("history-overview"),
  retry: document.getElementById("history-retry"),
  form: document.getElementById("history-search-form"),
  query: document.getElementById("history-query"),
  teacher: document.getElementById("history-teacher"),
  minSemesters: document.getElementById("history-min-semesters"),
  sort: document.getElementById("history-sort"),
  clear: document.getElementById("history-clear"),
  selected: document.getElementById("history-selected"),
  results: document.getElementById("history-results"),
  pagination: document.getElementById("history-pagination"),
  exploreRetry: document.getElementById("history-explore-retry"),
  list: document.getElementById("history-explore-list"),
  detailSection: document.getElementById("history-detail-section"),
  detail: document.getElementById("history-detail"),
  back: document.getElementById("history-back"),
  detailReload: document.getElementById("history-detail-reload"),
  semesterFacets: document.getElementById("semester-facets"),
  categoryFacets: document.getElementById("category-facets"),
  creditsFacets: document.getElementById("credits-facets"),
  statusFacets: document.getElementById("status-facets"),
};
const state = { summary: null, results: [], params: new URLSearchParams(), page: 1,
  version: null, scrollY: 0, returnButton: null };
const latestSummary = createLatestRequest();
const latestSearch = createLatestRequest();
const latestDetail = createLatestRequest();

function showTab(tab) {
  const explore = tab === "explore";
  el.explorePanel.hidden = !explore;
  el.overviewPanel.hidden = explore;
  el.exploreTab.setAttribute("aria-pressed", String(explore));
  el.overviewTab.setAttribute("aria-pressed", String(!explore));
  el.exploreTab.classList.toggle("is-active", explore);
  el.overviewTab.classList.toggle("is-active", !explore);
}
el.exploreTab.addEventListener("click", () => showTab("explore"));
el.overviewTab.addEventListener("click", () => showTab("overview"));

async function loadSummary() {
  const current = latestSummary.next();
  el.overview.innerHTML = messageHtml("歷史資料載入中…");
  el.retry.hidden = true;
  updateProvenanceNotice(el.provenanceNotice, null);
  try {
    const summary = await fetchHistorySummary();
    if (!current()) return;
    updateProvenanceNotice(el.provenanceNotice, summary);
    state.summary = summary;
    const semesters = Array.isArray(summary?.semesters) ? summary.semesters : [];
    const selected = el.semester.value || "all";
    const allLabel = `全部學期（${semesters.length}）`;
    el.semester.innerHTML = `<option value="all">${escapeHtml(allLabel)}</option>` +
      semesters.map(({ semester }) => {
        const match = typeof semester === "string" && semester.match(/^(\d{2,3})([12])$/);
        const label = match ? `${match[1]} 學年度${match[2] === "1" ? "上" : "下"}學期` : semester;
        return `<option value="${escapeHtml(semester)}">${escapeHtml(label)}</option>`;
      }).join("");
    el.semester.value = semesters.some((item) => item.semester === selected) ? selected : "all";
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

function formParams() {
  const params = new URLSearchParams();
  for (const [key, value] of new FormData(el.form)) {
    if (typeof value === "string" && value.trim()) params.append(key, value.trim());
  }
  return params;
}

function renderFacets(data, params) {
  const focused = document.activeElement;
  const focusName = focused?.name;
  const focusValue = focused?.value;
  el.semesterFacets.innerHTML = facetOptionsHtml(data.facets?.semester, "semester", params, data.coverage);
  el.categoryFacets.innerHTML = facetOptionsHtml(data.facets?.category, "category", params);
  el.creditsFacets.innerHTML = facetOptionsHtml(data.facets?.credits, "credits", params);
  el.statusFacets.innerHTML = facetOptionsHtml(data.facets?.parent_status, "parent_status", params);
  const semesterCount = Array.isArray(data.coverage) ? data.coverage.length : 0;
  const minimum = params.get("min_semesters") || "1";
  el.minSemesters.innerHTML = Array.from({ length: Math.max(1, semesterCount) }, (_, i) =>
    `<option value="${i + 1}">至少 ${i + 1} 學期</option>`).join("");
  el.minSemesters.value = minimum;
  if (focusName && focusValue && focused?.type === "checkbox") {
    const replacement = [...el.form.elements].find((item) => item.name === focusName && item.value === focusValue);
    replacement?.focus({ preventScroll: true });
  }
}

async function loadExplore(page = 1, preserveVersion = false) {
  const current = latestSearch.next();
  latestDetail.invalidate();
  el.detailSection.hidden = true;
  el.detailReload.hidden = true;
  el.list.hidden = false;
  const params = preserveVersion ? new URLSearchParams(state.params) : formParams();
  params.set("page", String(page));
  params.set("page_size", "20");
  if (preserveVersion && state.version) params.set("data_version", state.version);
  el.selected.innerHTML = activeFiltersHtml(params);
  el.results.innerHTML = messageHtml("歷史課程載入中…");
  el.pagination.innerHTML = "";
  el.exploreRetry.hidden = true;
  updateProvenanceNotice(el.provenanceNotice, null);
  try {
    const data = await fetchHistoryExplore(params);
    if (!current()) return;
    updateProvenanceNotice(el.provenanceNotice, data);
    params.delete("page");
    params.delete("page_size");
    params.delete("data_version");
    state.params = params;
    state.page = data.pagination.page;
    state.version = data.data_version;
    state.results = data.results;
    renderFacets(data, params);
    el.selected.innerHTML = activeFiltersHtml(params);
    el.results.innerHTML = exploreResultsHtml(data);
    el.pagination.innerHTML = paginationHtml(data.pagination);
  } catch (err) {
    if (!current()) return;
    state.results = [];
    state.version = null;
    el.results.innerHTML = messageHtml(err.message || "歷史課程載入失敗", true);
    el.exploreRetry.hidden = false;
  }
}

el.form.addEventListener("submit", (event) => {
  event.preventDefault();
  loadExplore();
});
el.form.addEventListener("change", (event) => {
  if (event.target.type !== "search") loadExplore();
});
el.clear.addEventListener("click", () => {
  el.form.reset();
  for (const input of el.form.querySelectorAll('input[type="checkbox"]')) input.checked = false;
  el.query.value = "";
  el.teacher.value = "";
  el.minSemesters.value = "1";
  el.sort.value = "semesters";
  loadExplore();
});
el.exploreRetry.addEventListener("click", () => loadExplore());
el.pagination.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-page-action]");
  if (!button || button.disabled || !el.pagination.contains(button)) return;
  loadExplore(state.page + (button.dataset.pageAction === "next" ? 1 : -1), true);
});
el.results.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-result-index]");
  if (!button || !el.results.contains(button)) return;
  const index = Number(button.dataset.resultIndex);
  if (!Number.isSafeInteger(index) || !state.results[index]) return;
  const current = latestDetail.next();
  state.scrollY = window.scrollY;
  state.returnButton = button;
  el.list.hidden = true;
  el.detailSection.hidden = false;
  el.detail.innerHTML = messageHtml("課程歷史載入中…");
  el.detailReload.hidden = true;
  window.scrollTo(0, 0);
  try {
    const data = await fetchHistoryCourse(state.results[index].name, state.params, state.version);
    if (current()) el.detail.innerHTML = detailHtml(data);
  } catch (err) {
    if (current()) {
      el.detail.innerHTML = messageHtml(err.message || "課程歷史載入失敗", true);
      if (err.code === "history_changed") {
        state.results = [];
        state.version = null;
        el.results.innerHTML = messageHtml("歷史資料已更新，請重新載入結果", true);
        el.pagination.innerHTML = "";
        el.exploreRetry.hidden = false;
        el.detailReload.hidden = false;
      }
    }
  }
});
el.detailReload.addEventListener("click", () => loadExplore());
el.back.addEventListener("click", () => {
  latestDetail.invalidate();
  el.detailSection.hidden = true;
  el.list.hidden = false;
  state.returnButton?.focus({ preventScroll: true });
  window.scrollTo(0, state.scrollY);
});

loadSummary();
loadExplore();

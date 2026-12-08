// 串接所有模組：抓資料、畫篩選控制項、畫課程清單、畫我的課表、處理收藏與衝堂。

import { changeSemester, fetchCourses, fetchSemesters, fetchStatus, triggerRefresh } from "./api.js";
import {
  applyFilters,
  defaultFilters,
  distinctClassNames,
  distinctGeDomains,
  distinctProgramGrades,
  distinctProgramTracks,
  maxPeriod,
} from "./filter.js";
import { findConflicts, computeStats, renderSchedule } from "./schedule.js";
import { readCourseIds, setCourseSelection, affectsCourseStorage, getFilters, saveFilters,
  hasLegacyCourseData } from "./storage.js";
import { DAY_LABELS, GRADE_LABELS, escapeHtml } from "./utils.js";
import { courseRowHtml } from "./courseView.js";
import { courseKey, duplicateCourseKeys } from "./courseIdentity.js";

const RESULT_LIMIT = 300;

const state = {
  allCourses: [],
  semester: null,
  duplicateKeys: new Set(),
  maxPeriod: 12,
  filters: { ...defaultFilters(), ...(getFilters() || {}) },
  scheduleIds: new Set(),
  favoriteIds: new Set(),
  view: "all",
};

const el = {
  statusChip: document.getElementById("status-chip"),
  refreshBtn: document.getElementById("refresh-btn"),
  semesterSelect: document.getElementById("semester-select"),
  keywordInput: document.getElementById("keyword-input"),
  dayFilter: document.getElementById("day-filter"),
  periodFilter: document.getElementById("period-filter"),
  typeFilter: document.getElementById("type-filter"),
  geFilter: document.getElementById("ge-filter"),
  programTrackFilter: document.getElementById("program-track-filter"),
  programGradeFilter: document.getElementById("program-grade-filter"),
  classDropdown: document.getElementById("class-filter-dropdown"),
  classToggle: document.getElementById("class-filter-toggle"),
  classLabel: document.getElementById("class-filter-label"),
  classPanel: document.getElementById("class-filter-panel"),
  classSearch: document.getElementById("class-filter-search"),
  classOptions: document.getElementById("class-filter-options"),
  openDeptFilter: document.getElementById("open-dept-filter"),
  clearFiltersBtn: document.getElementById("clear-filters-btn"),
  resultsCount: document.getElementById("results-count"),
  viewTabs: document.querySelectorAll(".view-tab"),
  tableBody: document.getElementById("course-table-body"),
  emptyState: document.getElementById("empty-state"),
  statsRow: document.getElementById("stats-row"),
  scheduleContainer: document.getElementById("schedule-container"),
  conflictDialog: document.getElementById("conflict-dialog"),
  conflictBody: document.getElementById("conflict-body"),
  legacyNotice: document.getElementById("legacy-course-notice"),
  identityNotice: document.getElementById("course-identity-notice"),
  storageNotice: document.getElementById("course-storage-notice"),
};

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function persistFilters() {
  saveFilters(state.filters);
}

function reloadCourseStorage() {
  const schedule = readCourseIds("schedule");
  const favorites = readCourseIds("favorites");
  if (schedule.ok) state.scheduleIds = new Set(schedule.ids);
  if (favorites.ok) state.favoriteIds = new Set(favorites.ids);
  if (el.storageNotice) {
    el.storageNotice.hidden = schedule.ok && favorites.ok;
    el.storageNotice.textContent = el.storageNotice.hidden ? "" :
      "課表或收藏無法讀取；原始資料仍保留，請檢查瀏覽器儲存資料。";
  }
  return schedule.ok && favorites.ok;
}

// ---------- 資料載入與狀態顯示 ----------

function updateStatusChip(status) {
  el.statusChip.classList.remove("is-ready", "is-error");
  if (status.status === "ready") {
    const time = status.updated_at ? new Date(status.updated_at).toLocaleTimeString("zh-TW") : "";
    el.statusChip.textContent = `已載入 ${status.count.toLocaleString()} 門課 · ${time}`;
    el.statusChip.classList.add("is-ready");
  } else if (status.status === "error") {
    el.statusChip.textContent = status.error || "資料載入失敗";
    el.statusChip.classList.add("is-error");
  } else {
    el.statusChip.textContent = "資料載入中…（第一次抓取約需幾分鐘）";
  }
}

async function waitForReadyAndLoad() {
  let status = await fetchStatus();
  updateStatusChip(status);
  while (status.status === "loading" || status.status === "empty") {
    await sleep(3000);
    status = await fetchStatus();
    updateStatusChip(status);
  }
  if (status.status === "error") return;

  const data = await fetchCourses();
  if ((data.status && data.status !== "ready") || typeof data.semester !== "string" ||
      !data.semester || !Array.isArray(data.courses)) {
    updateStatusChip({ status: "error", error: "課程資料尚未就緒，請重新載入。" });
    return;
  }
  state.semester = data.semester;
  state.allCourses = data.courses.map((course) => ({ ...course, semester: data.semester }));
  state.duplicateKeys = duplicateCourseKeys(state.allCourses);
  if (el.identityNotice) {
    const unsafe = state.duplicateKeys.size || state.allCourses.some((course) => !courseKey(course));
    el.identityNotice.hidden = !unsafe;
    el.identityNotice.textContent = unsafe ? "部分課程識別重複或不完整，暫停這些課程的課表與收藏操作，避免誤認。" : "";
  }
  state.maxPeriod = maxPeriod(data.courses);
  buildFilterControls();
  renderResults();
  renderScheduleAndStats();
}

// ---------- 學期 ----------

async function loadSemesters() {
  try {
    const { current, options } = await fetchSemesters();
    el.semesterSelect.innerHTML = options
      .map((o) => `<option value="${escapeHtml(o.value)}">${escapeHtml(o.label)}</option>`)
      .join("");
    el.semesterSelect.value = current;
  } catch (err) {
    console.warn("無法載入學期清單", err);
  }
}

// ---------- 篩選控制項 ----------

function makePill(label, isActive, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "pill" + (isActive ? " is-active" : "");
  btn.textContent = label;
  btn.addEventListener("click", onClick);
  return btn;
}

function buildFilterControls() {
  // 星期
  el.dayFilter.innerHTML = "";
  for (let day = 1; day <= 7; day++) {
    const isActive = state.filters.days.includes(day);
    el.dayFilter.appendChild(
      makePill(`星期${DAY_LABELS[day]}`, isActive, () => {
        toggleArrayValue(state.filters.days, day);
        buildFilterControls();
        onFiltersChanged();
      })
    );
  }

  // 節次
  el.periodFilter.innerHTML = "";
  for (let p = 1; p <= state.maxPeriod; p++) {
    const isActive = state.filters.periods.includes(p);
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "period-cell" + (isActive ? " is-active" : "");
    cell.textContent = p;
    cell.addEventListener("click", () => {
      toggleArrayValue(state.filters.periods, p);
      buildFilterControls();
      onFiltersChanged();
    });
    el.periodFilter.appendChild(cell);
  }
  document.querySelectorAll('input[name="period-mode"]').forEach((radio) => {
    radio.checked = radio.value === state.filters.periodMode;
    radio.onchange = () => {
      state.filters.periodMode = radio.value;
      onFiltersChanged();
    };
  });

  // 修別
  el.typeFilter.innerHTML = "";
  for (const type of ["必", "選"]) {
    const isActive = state.filters.types.includes(type);
    el.typeFilter.appendChild(
      makePill(type === "必" ? "必修" : "選修", isActive, () => {
        toggleArrayValue(state.filters.types, type);
        buildFilterControls();
        onFiltersChanged();
      })
    );
  }

  // 博雅通識領域
  el.geFilter.innerHTML = "";
  for (const domain of distinctGeDomains(state.allCourses)) {
    const isActive = state.filters.geDomains.includes(domain);
    el.geFilter.appendChild(
      makePill(domain.replace("領域", ""), isActive, () => {
        toggleArrayValue(state.filters.geDomains, domain);
        buildFilterControls();
        onFiltersChanged();
      })
    );
  }

  // 學制
  el.programTrackFilter.innerHTML = "";
  for (const track of distinctProgramTracks(state.allCourses)) {
    const isActive = state.filters.programTracks.includes(track);
    el.programTrackFilter.appendChild(
      makePill(track, isActive, () => {
        toggleArrayValue(state.filters.programTracks, track);
        buildFilterControls();
        onFiltersChanged();
      })
    );
  }

  // 年級
  el.programGradeFilter.innerHTML = "";
  for (const grade of distinctProgramGrades(state.allCourses)) {
    const isActive = state.filters.programGrades.includes(grade);
    el.programGradeFilter.appendChild(
      makePill(`${GRADE_LABELS[grade] || grade}年級`, isActive, () => {
        toggleArrayValue(state.filters.programGrades, grade);
        buildFilterControls();
        onFiltersChanged();
      })
    );
  }

  // 開課班級（下拉 + 勾選，班級數量多，平鋪的 <select> 太佔畫面）
  el.classOptions.innerHTML = "";
  for (const [index, name] of distinctClassNames(state.allCourses).entries()) {
    const row = document.createElement("label");
    row.className = "dropdown-option";
    row.dataset.label = name;
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = `class-opt-${index}`;
    input.value = name;
    input.checked = state.filters.classNames.includes(name);
    const span = document.createElement("span");
    span.textContent = name;
    row.appendChild(input);
    row.appendChild(span);
    input.addEventListener("change", (e) => {
      toggleArrayValue(state.filters.classNames, name);
      updateClassFilterLabel();
      onFiltersChanged();
      e.stopPropagation();
    });
    el.classOptions.appendChild(row);
  }
  updateClassFilterLabel();

  el.openDeptFilter.checked = state.filters.onlyOpenForOtherDepartments;
  el.keywordInput.value = state.filters.keyword;
}

function filterClassOptions(query) {
  const kw = query.trim().toLowerCase();
  el.classOptions.querySelectorAll(".dropdown-option").forEach((row) => {
    const match = !kw || row.dataset.label.toLowerCase().includes(kw);
    row.classList.toggle("is-hidden", !match);
  });
}

function updateClassFilterLabel() {
  const n = state.filters.classNames.length;
  el.classLabel.textContent = n === 0 ? "全部班級" : n === 1 ? state.filters.classNames[0] : `已選 ${n} 個班級`;
}

function toggleArrayValue(arr, value) {
  const idx = arr.indexOf(value);
  if (idx === -1) arr.push(value);
  else arr.splice(idx, 1);
}

function onFiltersChanged() {
  persistFilters();
  renderResults();
}

// ---------- 課程清單渲染 ----------

function showEmpty(message) {
  el.tableBody.innerHTML = "";
  el.emptyState.hidden = false;
  el.emptyState.textContent = message;
}

function getScheduleCourses() {
  return state.allCourses.filter((c) => isUsableCourse(c) && state.scheduleIds.has(courseKey(c)));
}

function getFavoriteCourses() {
  return state.allCourses.filter((c) => isUsableCourse(c) && state.favoriteIds.has(courseKey(c)));
}

function isUsableCourse(course) {
  const key = courseKey(course);
  return Boolean(key) && !state.duplicateKeys.has(key);
}

function hasAnyFilterActive() {
  const f = state.filters;
  return Boolean(
    f.keyword.trim() ||
      f.days.length ||
      f.periods.length ||
      f.types.length ||
      f.classNames.length ||
      f.geDomains.length ||
      f.programTracks.length ||
      f.programGrades.length ||
      f.onlyOpenForOtherDepartments
  );
}

function renderResults() {
  let visible;

  if (state.view === "favorites") {
    visible = getFavoriteCourses();
    el.resultsCount.textContent = `收藏 ${visible.length} 門課`;
    if (visible.length === 0) {
      showEmpty("還沒有收藏的課程。在搜尋結果按「☆」就會加進這裡。");
      return;
    }
  } else {
    // 「搜尋結果」只看日間部，「夜校課程」只看夜校／進修部——兩份清單完全
    // 分開顯示，不會混在一起，日夜課程各自套用同一套篩選條件（關鍵字、
    // 星期、節次...）。
    const source =
      state.view === "night"
        ? state.allCourses.filter((c) => c.division === "night")
        : state.allCourses.filter((c) => c.division !== "night");

    if (!hasAnyFilterActive()) {
      el.resultsCount.textContent = "";
      showEmpty(`目前共有 ${source.length.toLocaleString()} 門課程，請先搜尋或套用篩選條件再顯示列表。`);
      return;
    }
    visible = applyFilters(source, state.filters);
    el.resultsCount.textContent = `找到 ${visible.length.toLocaleString()} 門課`;
    if (visible.length === 0) {
      showEmpty("沒有符合條件的課程，試試放寬篩選條件。");
      return;
    }
  }

  el.emptyState.hidden = true;
  const truncated = visible.length > RESULT_LIMIT;
  const rows = truncated ? visible.slice(0, RESULT_LIMIT) : visible;
  el.tableBody.innerHTML = rows
    .map((c) => courseRowHtml(c, state.scheduleIds.has(courseKey(c)),
      state.favoriteIds.has(courseKey(c)), !isUsableCourse(c)))
    .join("");
  if (truncated) {
    el.resultsCount.textContent += `（僅顯示前 ${RESULT_LIMIT} 筆，請縮小篩選範圍看到其餘課程）`;
  }
}

// ---------- 我的課表 / 學分統計 ----------

function renderScheduleAndStats() {
  const scheduleCourses = getScheduleCourses();
  const stats = computeStats(scheduleCourses);
  el.statsRow.innerHTML = `
    <div class="stat-chip"><span class="num">${stats.count}</span><span class="label">課程數</span></div>
    <div class="stat-chip"><span class="num">${stats.credits}</span><span class="label">總學分</span></div>
    <div class="stat-chip"><span class="num">${stats.requiredCredits}</span><span class="label">必修學分</span></div>
    <div class="stat-chip"><span class="num">${stats.electiveCredits}</span><span class="label">選修學分</span></div>
  `;
  renderSchedule(el.scheduleContainer, scheduleCourses, state.maxPeriod, handleRemoveFromSchedule);
}

function confirmConflict(conflicts) {
  el.conflictBody.innerHTML = conflicts
    .map(
      (c) =>
        `<div class="conflict-item">與「${escapeHtml(c.course.course_name)}」在星期${DAY_LABELS[c.day]}第${c.overlappingPeriods.join("、")}節衝堂</div>`
    )
    .join("");
  el.conflictDialog.showModal();
  return new Promise((resolve) => {
    const handleClose = () => {
      el.conflictDialog.removeEventListener("close", handleClose);
      resolve(el.conflictDialog.returnValue === "add");
    };
    el.conflictDialog.addEventListener("close", handleClose);
  });
}

async function handleToggleSchedule(key, selected) {
  if (typeof selected !== "boolean") return;
  if (!reloadCourseStorage()) return;
  if (!selected) {
    handleRemoveFromSchedule(key);
    return;
  }
  const course = state.allCourses.find((c) => courseKey(c) === key);
  if (!course || !isUsableCourse(course)) return;
  const conflicts = state.scheduleIds.has(key) ? [] : findConflicts(course, getScheduleCourses());
  if (conflicts.length > 0) {
    const proceed = await confirmConflict(conflicts);
    if (!proceed || !state.allCourses.includes(course) || !isUsableCourse(course)) return;
  }

  if (!setCourseSelection("schedule", key, true)) {
    window.alert("無法儲存課表；既有資料未覆寫，請檢查瀏覽器儲存空間或資料。");
    return;
  }
  reloadCourseStorage();
  renderResults();
  renderScheduleAndStats();
}

function handleRemoveFromSchedule(key) {
  const course = state.allCourses.find((c) => courseKey(c) === key);
  if (!course || !isUsableCourse(course)) return;
  if (!setCourseSelection("schedule", key, false)) {
    window.alert("無法儲存課表；既有資料未覆寫，請檢查瀏覽器儲存空間或資料。");
    return;
  }
  reloadCourseStorage();
  renderResults();
  renderScheduleAndStats();
}

function handleToggleFavorite(key, selected) {
  if (typeof selected !== "boolean") return;
  const course = state.allCourses.find((c) => courseKey(c) === key);
  if (!course || !isUsableCourse(course)) return;
  if (!reloadCourseStorage()) return;
  if (!setCourseSelection("favorites", key, selected)) {
    window.alert("無法儲存收藏；既有資料未覆寫，請檢查瀏覽器儲存空間或資料。");
    return;
  }
  reloadCourseStorage();
  renderResults();
}

// ---------- 事件綁定 ----------

function wireStaticEvents() {
  let keywordTimer = null;
  el.keywordInput.addEventListener("input", () => {
    clearTimeout(keywordTimer);
    keywordTimer = setTimeout(() => {
      state.filters.keyword = el.keywordInput.value;
      onFiltersChanged();
    }, 150);
  });

  el.classToggle.addEventListener("click", () => {
    const willOpen = el.classPanel.hidden;
    el.classPanel.hidden = !willOpen;
    el.classToggle.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) {
      el.classSearch.value = "";
      filterClassOptions("");
      el.classSearch.focus();
    }
  });

  el.classSearch.addEventListener("input", () => {
    filterClassOptions(el.classSearch.value);
  });

  document.addEventListener("click", (e) => {
    if (!el.classDropdown.contains(e.target)) {
      el.classPanel.hidden = true;
      el.classToggle.setAttribute("aria-expanded", "false");
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !el.classPanel.hidden) {
      el.classPanel.hidden = true;
      el.classToggle.setAttribute("aria-expanded", "false");
      el.classToggle.focus();
    }
  });

  el.semesterSelect.addEventListener("change", async () => {
    const sem = el.semesterSelect.value;
    el.semesterSelect.disabled = true;
    await changeSemester(sem);
    await waitForReadyAndLoad();
    el.semesterSelect.disabled = false;
  });

  el.openDeptFilter.addEventListener("change", () => {
    state.filters.onlyOpenForOtherDepartments = el.openDeptFilter.checked;
    onFiltersChanged();
  });

  el.clearFiltersBtn.addEventListener("click", () => {
    state.filters = defaultFilters();
    buildFilterControls();
    onFiltersChanged();
  });

  el.viewTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      state.view = tab.dataset.view;
      el.viewTabs.forEach((t) => t.classList.toggle("is-active", t === tab));
      renderResults();
    });
  });

  el.tableBody.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const { action, id, selected } = btn.dataset;
    if (selected !== "true" && selected !== "false") return;
    if (action === "toggle-schedule") handleToggleSchedule(id, selected === "true");
    else if (action === "toggle-favorite") handleToggleFavorite(id, selected === "true");
  });

  el.refreshBtn.addEventListener("click", async () => {
    el.refreshBtn.disabled = true;
    await triggerRefresh();
    await waitForReadyAndLoad();
    el.refreshBtn.disabled = false;
  });
}

// 側邊欄用 sticky 定位、top 值要等於 header 實際高度，不能寫死——header 的高度
// 會隨狀態列文字長度、換行而變化，寫死的 px 在捲動時會讓側欄被 header 蓋住一截。
function syncHeaderHeight() {
  const header = document.querySelector(".app-header");
  if (!header) return;
  document.documentElement.style.setProperty("--header-height", `${header.offsetHeight}px`);
}

window.addEventListener("resize", syncHeaderHeight);
new ResizeObserver(syncHeaderHeight).observe(document.querySelector(".app-header"));
syncHeaderHeight();

wireStaticEvents();
window.addEventListener("storage", (event) => {
  if (!affectsCourseStorage(event.key)) return;
  reloadCourseStorage();
  renderResults();
  renderScheduleAndStats();
});
reloadCourseStorage();
if (el.legacyNotice) el.legacyNotice.hidden = !hasLegacyCourseData();
loadSemesters();
waitForReadyAndLoad();

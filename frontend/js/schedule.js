// 課表邏輯：衝堂判斷、學分統計、課表格子渲染。跟課程卡片渲染完全分開。

import { DAY_LABELS, escapeHtml } from "./utils.js";
import { courseKey } from "./courseIdentity.js";

function sessionsOverlap(a, b) {
  if (a.day !== b.day) return false;
  return a.periods.some((p) => b.periods.includes(p));
}

// 找出把 course 加入 scheduleCourses 後，會跟哪些現有課程、在哪些節次衝堂。
export function findConflicts(course, scheduleCourses) {
  const conflicts = [];
  const newSessions = course.parsed?.sessions ?? [];
  for (const existing of scheduleCourses) {
    if (existing === course || (courseKey(course) && courseKey(existing) === courseKey(course))) continue;
    if (course.semester && existing.semester && course.semester !== existing.semester) continue;
    const existingSessions = existing.parsed?.sessions ?? [];
    for (const ns of newSessions) {
      for (const es of existingSessions) {
        if (sessionsOverlap(ns, es)) {
          conflicts.push({
            course: existing,
            day: ns.day,
            overlappingPeriods: ns.periods.filter((p) => es.periods.includes(p)),
          });
        }
      }
    }
  }
  return conflicts;
}

export function computeStats(scheduleCourses) {
  let credits = 0;
  let requiredCredits = 0;
  let electiveCredits = 0;
  for (const c of scheduleCourses) {
    const cr = c.credits || 0;
    credits += cr;
    if (c.type === "必") requiredCredits += cr;
    else electiveCredits += cr;
  }
  return { count: scheduleCourses.length, credits, requiredCredits, electiveCredits };
}

// 把每門課的每個節次展開成格子資料。刻意不用 rowspan 合併連續節次——
// 使用者可能在衝堂提示後選擇「仍然加入」，這時同一格會有兩門課；如果用
// rowspan 合併，後處理的課程會直接蓋掉前一門課的格子，使用者會以為那門課
// 不見了（但學分統計其實還算著它）。所以每個節次固定一列，一格有幾門課
// 就全部列出來，不會有任何一門課被悄悄蓋掉。
function buildGridCells(scheduleCourses) {
  const cells = {}; // key: "day-period" -> [{course, session}, ...]
  for (const course of scheduleCourses) {
    for (const session of course.parsed?.sessions ?? []) {
      for (const period of session.periods ?? []) {
        const key = `${session.day}-${period}`;
        (cells[key] ??= []).push({ course, session });
      }
    }
  }
  return cells;
}

// 渲染「我的課表」格子 + 無固定排課的課程列表。onRemove(courseId) 由呼叫端提供，
// 這樣 schedule.js 不需要知道外部 state 怎麼存。
export function renderSchedule(container, scheduleCourses, maxPeriod, onRemove) {
  const days = [1, 2, 3, 4, 5, 6];
  if (scheduleCourses.some((c) => c.parsed?.sessions?.some((s) => s.day === 7))) days.push(7);

  const cells = buildGridCells(scheduleCourses);

  let html = '<table class="schedule-grid"><thead><tr><th class="corner"></th>';
  for (const d of days) html += `<th>${DAY_LABELS[d]}</th>`;
  html += "</tr></thead><tbody>";

  for (let period = 1; period <= maxPeriod; period++) {
    html += `<tr><th class="period-label">${period}</th>`;
    for (const d of days) {
      const entries = cells[`${d}-${period}`] ?? [];
      if (entries.length === 0) {
        html += `<td class="schedule-cell"></td>`;
        continue;
      }
      const conflictCls = entries.length > 1 ? " has-conflict" : "";
      html += `<td class="schedule-cell is-filled${conflictCls}">`;
      if (entries.length > 1) html += '<span class="schedule-conflict-label">衝堂</span>';
      for (const { course, session } of entries) {
        html += `<div class="cell-entry">
          <span class="cell-name">${escapeHtml(course.course_name)}</span>
          <span class="cell-room">${escapeHtml(session.classroom || "")}</span>
          <button type="button" class="cell-remove" data-remove-id="${escapeHtml(courseKey(course))}" title="從課表移除">×</button>
        </div>`;
      }
      html += `</td>`;
    }
    html += "</tr>";
  }
  html += "</tbody></table>";

  const unknown = scheduleCourses.filter((c) => c.parsed?.parse_error === true);
  if (unknown.length > 0) {
    html += '<div class="unscheduled-list schedule-unknown"><p class="unscheduled-title">時間無法解析，無法判斷是否衝堂</p><ul>';
    for (const c of unknown) {
      html += `<li><span>${escapeHtml(c.course_name)}（${escapeHtml(c.course_id)}）<br>原始時間：${escapeHtml(c.raw?.time || "未提供")}</span>
        <button type="button" class="cell-remove" data-remove-id="${escapeHtml(courseKey(c))}" aria-label="從課表移除 ${escapeHtml(c.course_name)}（${escapeHtml(c.course_id)}）" title="從課表移除">×</button></li>`;
    }
    html += "</ul></div>";
  }

  const unscheduled = scheduleCourses.filter((c) => c.parsed?.no_schedule && c.parsed?.parse_error !== true);
  if (unscheduled.length > 0) {
    html += '<div class="unscheduled-list"><p class="unscheduled-title">無固定排課時間（機動排課 / 實習課程）</p><ul>';
    for (const c of unscheduled) {
      html += `<li>${escapeHtml(c.course_name)}（${escapeHtml(c.course_id)}）
        <button type="button" class="cell-remove" data-remove-id="${escapeHtml(courseKey(c))}" title="從課表移除">×</button></li>`;
    }
    html += "</ul></div>";
  }

  container.innerHTML = html;

  container.querySelectorAll("[data-remove-id]").forEach((btn) => {
    btn.addEventListener("click", () => onRemove(btn.dataset.removeId));
  });
}

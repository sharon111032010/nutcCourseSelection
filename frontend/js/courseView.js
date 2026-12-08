// 課程列表的 HTML 建構：把單門課轉成 HTML 字串的純函式，不讀外部 state——
// 是否已在課表／已收藏由呼叫端（app.js）以參數傳入，方便單獨測試。

import { DAY_LABELS, GRADE_LABELS, escapeHtml } from "./utils.js";
import { courseKey } from "./courseIdentity.js";

export function periodsLabel(periods) {
  if (!periods || periods.length === 0) return "";
  if (periods.length === 1) return `第${periods[0]}節`;
  const contiguous = periods.every((p, i) => i === 0 || p === periods[i - 1] + 1);
  return contiguous ? `第${periods[0]}–${periods[periods.length - 1]}節` : `第${periods.join("、")}節`;
}

export function timeCellHtml(course) {
  const parsed = course.parsed || {};
  if (parsed.no_schedule) return '<span class="time-empty">機動排課</span>';
  const sessions = parsed.sessions || [];
  if (sessions.length === 0) return `<span class="time-empty">${escapeHtml(course.raw?.time || "時間未知")}</span>`;
  return sessions
    .map(
      (s) =>
        `<div class="time-line"><span class="t-day">${DAY_LABELS[s.day] || "?"}</span>` +
        `<span class="t-period">${escapeHtml(periodsLabel(s.periods))}</span>` +
        `<span class="t-room">${escapeHtml(s.classroom || "—")}</span></div>`
    )
    .join("");
}

export function tagsHtml(course) {
  const tags = [];
  if (course.division === "night") tags.push('<span class="tag tag-plain">夜校</span>');
  if (course.open_for_other_departments) tags.push('<span class="tag tag-open">開放外系</span>');
  if (course.category) {
    const cls = {
      人文領域: "domain-humanities",
      社會科學領域: "domain-social",
      自然科學領域: "domain-science",
      藝術領域: "domain-arts",
      生活應用領域: "domain-life",
    }[course.category] || "domain-social";
    tags.push(`<span class="tag ${cls}"><i class="dot"></i>${escapeHtml(course.category.replace("領域", ""))}</span>`);
  }
  if (course.pe_activity) tags.push(`<span class="tag tag-plain">${escapeHtml(course.pe_activity)}</span>`);
  if (course.merged_note) tags.push(`<span class="tag">${escapeHtml(course.merged_note)}</span>`);
  if (course.year_long) tags.push('<span class="tag">學年</span>');
  if (course.english_taught) tags.push('<span class="tag">全英語</span>');
  if (course.remark) tags.push(`<span class="tag tag-warn">${escapeHtml(course.remark)}</span>`);
  return tags.join("") || "—";
}

export function courseRowHtml(course, inSchedule, isFavorite, ambiguous = false) {
  const typeCls = course.type === "必" ? "type-required" : "type-elective";
  const group = course.group && course.group !== "---" ? ` · 組${escapeHtml(course.group)}` : "";
  let cap = "—";
  if (course.students != null && course.capacity_max) cap = `${course.students}/${course.capacity_max}`;
  else if (course.students != null) cap = `${course.students}`;

  const track = course.program?.track;
  const grade = course.program?.grade;
  const programBadge = track
    ? ` · <span class="program-badge">${escapeHtml(track)}${grade ? GRADE_LABELS[grade] + "年級" : ""}</span>`
    : "";

  return `
    <tr class="row${course.parsed?.no_schedule ? " is-unscheduled" : ""}" data-course-id="${escapeHtml(course.course_id)}">
      <td><span class="type-badge ${typeCls}">${escapeHtml(course.type)}</span></td>
      <td>
        <div class="name-main">${escapeHtml(course.course_name)}</div>
        <div class="name-sub">${escapeHtml(course.course_id)} · ${escapeHtml(course.class_name)}${group}${programBadge}</div>
      </td>
      <td class="col-time">${timeCellHtml(course)}</td>
      <td class="col-credits">${course.credits}</td>
      <td class="col-teacher">${escapeHtml(course.teacher)}</td>
      <td class="col-cap">${cap}</td>
      <td class="col-tags">${tagsHtml(course)}</td>
      <td class="col-actions">
        <button type="button" class="btn-small${inSchedule ? " is-added" : ""}" data-action="toggle-schedule" data-id="${escapeHtml(courseKey(course))}" data-selected="${!inSchedule}"${ambiguous ? " disabled" : ""}>
          ${inSchedule ? "✓ 已加入" : "加入課表"}
        </button>
        <button type="button" class="btn-small${isFavorite ? " is-fav" : ""}" data-action="toggle-favorite" data-id="${escapeHtml(courseKey(course))}" data-selected="${!isFavorite}"${ambiguous ? " disabled" : ""}>
          ${isFavorite ? "★" : "☆"}
        </button>
      </td>
    </tr>`;
}

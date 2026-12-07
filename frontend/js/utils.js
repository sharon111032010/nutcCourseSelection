// 各模組共用的小工具：HTML 跳脫與星期／年級標籤對照。

export const DAY_LABELS = { 1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日" };
export const GRADE_LABELS = { 1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六" };

export function escapeHtml(str) {
  return String(str ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  }[ch]));
}

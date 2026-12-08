// 篩選邏輯，跟畫面渲染完全分離：這裡只處理「給一堆課程 + 篩選條件，回傳符合的課程」。

export function defaultFilters() {
  return {
    keyword: "",
    days: [], // 1~7，空陣列代表不篩星期
    periods: [], // 空陣列代表不篩節次
    periodMode: "exact", // "exact" 完整符合（課程節次必須是選取節次的子集）／"overlap" 有碰到即可
    types: [], // "必" / "選"，空陣列代表全部
    classNames: [], // 開課班級，空陣列代表全部
    geDomains: [], // 博雅通識領域，空陣列代表全部
    programTracks: [], // 學制（五專/二技/四技/碩士班/碩專班/博士班），空陣列代表全部
    programGrades: [], // 年級（1~6），空陣列代表全部
    onlyOpenForOtherDepartments: false,
  };
}

// Accept older partial settings, but never let malformed fields reach the UI.
export function normalizeFilters(value) {
  const filters = defaultFilters();
  if (value == null) return { filters, valid: false };
  if (typeof value !== "object" || Array.isArray(value)) return { filters, valid: false };
  let valid = true;
  const rules = {
    keyword: (v) => typeof v === "string",
    days: (v) => Array.isArray(v) && v.every((n) => Number.isSafeInteger(n) && n >= 1 && n <= 7),
    periods: (v) => Array.isArray(v) && v.every((n) => Number.isSafeInteger(n) && n > 0),
    periodMode: (v) => v === "exact" || v === "overlap",
    types: (v) => Array.isArray(v) && v.every((s) => s === "必" || s === "選"),
    classNames: (v) => Array.isArray(v) && v.every((s) => typeof s === "string"),
    geDomains: (v) => Array.isArray(v) && v.every((s) => typeof s === "string"),
    programTracks: (v) => Array.isArray(v) && v.every((s) => typeof s === "string"),
    programGrades: (v) => Array.isArray(v) && v.every((n) => Number.isSafeInteger(n) && n >= 1 && n <= 6),
    onlyOpenForOtherDepartments: (v) => typeof v === "boolean",
  };
  for (const [key, check] of Object.entries(rules)) {
    if (!Object.hasOwn(value, key)) continue;
    if (check(value[key])) filters[key] = Array.isArray(value[key]) ? [...value[key]] : value[key];
    else valid = false;
  }
  return { filters, valid };
}

function sessionMatchesDayPeriod(session, filters) {
  const dayOk = filters.days.length === 0 || filters.days.includes(session.day);
  if (!dayOk) return false;

  if (filters.periods.length === 0) return true;

  const periods = session.periods || [];
  if (filters.periodMode === "exact") {
    // 完整符合：課程佔用的節次，必須全部落在使用者選取的節次範圍內，
    // 不能「超出」使用者想要的時段（這就是跟學校網站「有碰到就列出」的差異）。
    return periods.length > 0 && periods.every((p) => filters.periods.includes(p));
  }
  // 有碰到即可：只要有任何一節重疊就算符合。
  return periods.some((p) => filters.periods.includes(p));
}

function matchesDayPeriod(course, filters) {
  if (filters.days.length === 0 && filters.periods.length === 0) return true;

  const sessions = course.parsed?.sessions ?? [];
  if (sessions.length === 0) return false; // 無固定排課的課程無法符合特定星期/節次條件

  return sessions.some((session) => sessionMatchesDayPeriod(session, filters));
}

function matchesKeyword(course, keyword) {
  const kw = keyword.trim().toLowerCase();
  if (!kw) return true;
  return [course.course_name, course.teacher, course.course_id, course.class_name]
    .filter(Boolean)
    .some((field) => field.toLowerCase().includes(kw));
}

export function applyFilters(courses, filters) {
  return courses.filter((course) => {
    if (!matchesKeyword(course, filters.keyword)) return false;
    if (!matchesDayPeriod(course, filters)) return false;
    if (filters.types.length > 0 && !filters.types.includes(course.type)) return false;
    if (filters.classNames.length > 0 && !filters.classNames.includes(course.class_name)) return false;
    if (filters.geDomains.length > 0 && !filters.geDomains.includes(course.category)) return false;
    if (filters.programTracks.length > 0 && !filters.programTracks.includes(course.program?.track)) return false;
    if (filters.programGrades.length > 0 && !filters.programGrades.includes(course.program?.grade)) return false;
    if (filters.onlyOpenForOtherDepartments && !course.open_for_other_departments) return false;
    return true;
  });
}

// --- 從目前資料推導篩選選項，避免寫死可能跟實際資料不符的清單 ---

export function distinctClassNames(courses) {
  return Array.from(new Set(courses.map((c) => c.class_name))).sort((a, b) =>
    a.localeCompare(b, "zh-Hant")
  );
}

export function distinctGeDomains(courses) {
  return Array.from(new Set(courses.map((c) => c.category).filter(Boolean)));
}

// 學制固定用這個順序顯示（由低年級到高年級、五專到研究所），比字母排序直覺。
const PROGRAM_TRACK_ORDER = ["五專", "二技", "四技", "碩專班", "碩士班", "博士班"];

export function distinctProgramTracks(courses) {
  const present = new Set(courses.map((c) => c.program?.track).filter(Boolean));
  return PROGRAM_TRACK_ORDER.filter((t) => present.has(t));
}

export function distinctProgramGrades(courses) {
  const present = new Set(courses.map((c) => c.program?.grade).filter((g) => g != null));
  return Array.from(present).sort((a, b) => a - b);
}

export function maxPeriod(courses) {
  let max = 12;
  for (const course of courses) {
    for (const session of course.parsed?.sessions ?? []) {
      for (const p of session.periods ?? []) {
        if (p > max) max = p;
      }
    }
  }
  return max;
}

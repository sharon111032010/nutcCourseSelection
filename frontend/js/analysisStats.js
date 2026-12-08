// Statistics over one /api/courses response. Counts are cached rows, not people.
const validCount = (value) => Number.isSafeInteger(value) && value >= 0;
const validPeriod = (value) => Number.isSafeInteger(value) && value > 0;
const validDay = (value) => Number.isSafeInteger(value) && value >= 1 && value <= 7;

export function analyzeCourses(courses) {
  const rows = Array.isArray(courses) ? courses : [];
  const people = [];
  const occupancy = [];
  const cells = new Map();
  const categories = new Map();
  const types = { required: 0, elective: 0, unknown: 0 };
  const quality = { invalidStudents: 0, excludedOccupancy: 0, overCapacity: 0,
    noSchedule: 0, parseError: 0, invalidSessions: 0 };
  let maxPeriod = 12;

  rows.forEach((row, index) => {
    const course = row && typeof row === "object" ? row : {};
    const studentsValid = validCount(course.students);
    const capacityValid = validCount(course.capacity_max) && course.capacity_max > 0;
    if (studentsValid) people.push({ course, index, value: course.students });
    else quality.invalidStudents++;
    if (studentsValid && capacityValid) {
      const value = course.students / course.capacity_max * 100;
      occupancy.push({ course, index, value });
      if (course.students > course.capacity_max) quality.overCapacity++;
    } else quality.excludedOccupancy++;

    if (course.type === "必") types.required++;
    else if (course.type === "選") types.elective++;
    else types.unknown++;
    if (typeof course.category === "string" && course.category.trim()) {
      const category = course.category.trim();
      categories.set(category, (categories.get(category) || 0) + 1);
    }

    const parsed = course.parsed;
    if (parsed?.no_schedule === true) quality.noSchedule++;
    if (parsed?.parse_error === true) quality.parseError++;
    let invalid = false;
    const seen = new Set();
    if (!parsed || !Array.isArray(parsed.sessions)) {
      invalid = true;
    } else {
      for (const session of parsed.sessions) {
        if (!session || !validDay(session.day) || !Array.isArray(session.periods) || !session.periods.length) {
          invalid = true;
          continue;
        }
        for (const period of session.periods) {
          if (!validPeriod(period)) {
            invalid = true;
            continue;
          }
          maxPeriod = Math.max(maxPeriod, period);
          seen.add(`${session.day}:${period}`);
        }
      }
      if (!parsed.sessions.length && parsed.no_schedule !== true && parsed.parse_error !== true) invalid = true;
    }
    if (invalid) quality.invalidSessions++;
    for (const key of seen) cells.set(key, (cells.get(key) || 0) + 1);
  });

  const sortRank = (a, b) => b.value - a.value || a.index - b.index;
  people.sort(sortRank);
  occupancy.sort(sortRank);
  const categoryRows = [...categories].map(([name, count]) => ({ name, count }))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, "zh-Hant"));
  let maxCount = 0;
  for (const value of cells.values()) maxCount = Math.max(maxCount, value);
  return {
    total: rows.length,
    rankings: { people: people.slice(0, 10), occupancy: occupancy.slice(0, 10) },
    quality,
    heatmap: { cells, maxPeriod, maxCount },
    structure: { types, categories: categoryRows,
      marked: categoryRows.reduce((sum, item) => sum + item.count, 0) },
  };
}

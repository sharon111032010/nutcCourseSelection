// JSON tuple encoding avoids delimiter collisions in source values.
export function courseKey(course) {
  const parts = [course?.semester, course?.division, course?.course_id];
  return parts.every((part) => typeof part === "string" && part.length > 0)
    ? JSON.stringify(parts) : null;
}

export function duplicateCourseKeys(courses) {
  const seen = new Set();
  const duplicates = new Set();
  for (const course of courses) {
    const key = courseKey(course);
    if (key && seen.has(key)) duplicates.add(key);
    else if (key) seen.add(key);
  }
  return duplicates;
}

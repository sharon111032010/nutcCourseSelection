// JSON tuple encoding avoids delimiter collisions in source values.
// Defensive source-tuple collision check, not a selectable identity.
export function sourceTuple(course) {
  const parts = [course?.semester, course?.division, course?.course_id];
  return parts.every((part) => typeof part === "string" && part.length > 0)
    ? JSON.stringify(parts) : null;
}

function candidateCourseKey(course) {
  if (course?.identity_scheme === "snapshot-v4") {
    const parts = [course.identity_scheme, course.semester, course.snapshot_id, course.offering_id];
    return parts[0] === "snapshot-v4" &&
      parts.every((part) => typeof part === "string" && part.length > 0)
      ? JSON.stringify(parts) : null;
  }
  return null;
}

export function courseKey(course) {
  return course?.identity_ambiguous ? null : candidateCourseKey(course);
}

export function duplicateCourseKeys(courses) {
  const seen = new Set(), sourceSeen = new Set();
  const duplicates = new Set();
  for (const course of courses) {
    const key = candidateCourseKey(course);
    if (key && seen.has(key)) duplicates.add(key);
    else if (key) seen.add(key);
    // Include ambiguous rows: a null selectable key must not hide a collision.
    const source = sourceTuple(course);
    if (source && sourceSeen.has(source)) duplicates.add(source);
    else if (source) sourceSeen.add(source);
  }
  return duplicates;
}

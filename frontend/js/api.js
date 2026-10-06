// 跟 Flask 後端溝通的唯一入口。其他模組不直接呼叫 fetch。

export async function fetchCourses() {
  const res = await fetch("/api/courses");
  if (!res.ok) throw new Error(`/api/courses 回應錯誤：${res.status}`);
  return res.json();
}

export async function fetchStatus() {
  const res = await fetch("/api/status");
  if (!res.ok) throw new Error(`/api/status 回應錯誤：${res.status}`);
  return res.json();
}

export async function triggerRefresh() {
  const res = await fetch("/api/refresh", { method: "POST" });
  if (!res.ok) throw new Error(`/api/refresh 回應錯誤：${res.status}`);
  return res.json();
}

export async function fetchSemesters() {
  const res = await fetch("/api/semesters");
  if (!res.ok) throw new Error(`/api/semesters 回應錯誤：${res.status}`);
  return res.json();
}

export async function changeSemester(semester) {
  const res = await fetch("/api/semester", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ semester }),
  });
  if (!res.ok) throw new Error(`/api/semester 回應錯誤：${res.status}`);
  return res.json();
}

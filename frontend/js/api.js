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

async function fetchHistory(path, params) {
  const query = params ? `?${new URLSearchParams(params)}` : "";
  const res = await fetch(`${path}${query}`);
  if (!res.ok) {
    let message = "歷史資料載入失敗，請稍後重試";
    let code = "";
    try {
      const body = await res.json();
      if (typeof body?.error?.message === "string") message = body.error.message;
      if (typeof body?.error?.code === "string") code = body.error.code;
    } catch {
      // Non-JSON errors still get a useful, generic message.
    }
    const error = new Error(message);
    error.code = code;
    throw error;
  }
  return res.json();
}

export function fetchHistorySummary() {
  return fetchHistory("/api/history/summary");
}

export function searchHistoryCourses(query) {
  return fetchHistory("/api/history/courses", { q: query });
}

export function fetchHistoryCourse(name, filters, version) {
  const params = new URLSearchParams(filters);
  if (filters !== undefined && !params.has("min_semesters")) params.set("min_semesters", "1");
  if (version) params.set("data_version", version);
  params.set("name", name);
  return fetchHistory("/api/history/course", params);
}

export function fetchHistoryExplore(params) {
  return fetchHistory("/api/history/explore", params);
}

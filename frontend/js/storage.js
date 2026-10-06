// localStorage 存取層。所有 key 都集中在這裡管理，壞掉的 JSON 直接當空值處理，
// 不讓單一壞資料擋住整個 App 啟動。

const KEYS = {
  schedule: "nutc.schedule.v1",
  favorites: "nutc.favorites.v1",
  filters: "nutc.filters.v1",
};

function readJSON(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null) return fallback;
    return JSON.parse(raw);
  } catch (err) {
    console.warn(`localStorage 讀取失敗 (${key})，改用預設值`, err);
    return fallback;
  }
}

function writeJSON(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (err) {
    console.warn(`localStorage 寫入失敗 (${key})`, err);
  }
}

// --- 我的課表：存課程代碼陣列 ---
export function getScheduleIds() {
  const value = readJSON(KEYS.schedule, []);
  return Array.isArray(value) ? value : [];
}

export function saveScheduleIds(ids) {
  writeJSON(KEYS.schedule, ids);
}

// --- 收藏：存課程代碼陣列 ---
export function getFavoriteIds() {
  const value = readJSON(KEYS.favorites, []);
  return Array.isArray(value) ? value : [];
}

export function saveFavoriteIds(ids) {
  writeJSON(KEYS.favorites, ids);
}

// --- 篩選條件 ---
export function getFilters() {
  return readJSON(KEYS.filters, null);
}

export function saveFilters(filters) {
  writeJSON(KEYS.filters, filters);
}

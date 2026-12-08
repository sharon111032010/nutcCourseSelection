// localStorage 存取層。舊版課表及收藏保持唯讀；每門課的新版覆寫各占一個 key。

const KEYS = {
  schedule: "nutc.schedule.v2",
  favorites: "nutc.favorites.v2",
  legacySchedule: "nutc.schedule.v1",
  legacyFavorites: "nutc.favorites.v1",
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
    return true;
  } catch (err) {
    console.warn(`localStorage 寫入失敗 (${key})`, err);
    return false;
  }
}

function validIdentity(key) {
  try {
    const parts = JSON.parse(key);
    return Array.isArray(parts) && parts.length === 3 &&
      parts.every((part) => typeof part === "string" && part.length > 0) &&
      JSON.stringify(parts) === key;
  } catch {
    return false;
  }
}

const PREFIXES = { schedule: "nutc.schedule.v3.", favorites: "nutc.favorites.v3." };

export function createCourseStorage(storage) {
  function read(kind) {
    try {
      if (!PREFIXES[kind]) return { ok: false };
      const raw = storage.getItem(KEYS[kind]);
      const base = raw === null ? [] : JSON.parse(raw);
      if (!Array.isArray(base) || !base.every((item) => typeof item === "string" && validIdentity(item))) {
        return { ok: false };
      }
      const ids = new Set(base);
      for (let i = 0; i < storage.length; i++) {
        const name = storage.key(i);
        if (!name?.startsWith(PREFIXES[kind])) continue;
        const key = decodeURIComponent(name.slice(PREFIXES[kind].length));
        const value = storage.getItem(name);
        if (!validIdentity(key) || (value !== "1" && value !== "0")) return { ok: false };
        if (value === "1") ids.add(key);
        else ids.delete(key);
      }
      return { ok: true, ids: [...ids] };
    } catch {
      return { ok: false };
    }
  }
  function set(kind, key, selected) {
    if (!PREFIXES[kind] || typeof key !== "string" || !validIdentity(key) ||
        typeof selected !== "boolean" || !read(kind).ok) return false;
    try {
      storage.setItem(PREFIXES[kind] + encodeURIComponent(key), selected ? "1" : "0");
      return true;
    } catch {
      return false;
    }
  }
  function affects(key) {
    return key === null || Object.values(PREFIXES).some((prefix) => key?.startsWith(prefix)) ||
      key === KEYS.schedule || key === KEYS.favorites;
  }
  return { read, set, affects };
}

function courseStorage() {
  try {
    return createCourseStorage(localStorage);
  } catch {
    return createCourseStorage(null);
  }
}

export function readCourseIds(kind) {
  return courseStorage().read(kind);
}

export function setCourseSelection(kind, key, selected) {
  return courseStorage().set(kind, key, selected);
}

export function affectsCourseStorage(key) {
  return courseStorage().affects(key);
}

export function hasLegacyCourseData() {
  try {
    return localStorage.getItem(KEYS.legacySchedule) !== null || localStorage.getItem(KEYS.legacyFavorites) !== null;
  } catch {
    return false;
  }
}

// --- 課表與收藏：存學期、學制、代碼組成的識別 ---
export function getScheduleIds() {
  return readCourseIds("schedule").ids ?? [];
}

// --- 收藏：存課程代碼陣列 ---
export function getFavoriteIds() {
  return readCourseIds("favorites").ids ?? [];
}

// --- 篩選條件 ---
export function getFilters() {
  return readJSON(KEYS.filters, null);
}

export function saveFilters(filters) {
  writeJSON(KEYS.filters, filters);
}

// localStorage 存取層。每門快照課程的覆寫各占一個 key。
import { normalizeFilters } from "./filter.js";

const KEYS = {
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
    return Array.isArray(parts) && parts.length === 4 &&
      parts[0] === "snapshot-v4" &&
      parts.every((part) => typeof part === "string" && part.length > 0) &&
      JSON.stringify(parts) === key;
  } catch {
    return false;
  }
}

const PREFIXES = { schedule: "nutc.schedule.v4.", favorites: "nutc.favorites.v4." };

export function createCourseStorage(storage) {
  function read(kind) {
    try {
      if (!PREFIXES[kind]) return { ok: false };
      const ids = new Set();
      const entries = new Map();
      for (let i = 0; i < storage.length; i++) {
        const name = storage.key(i);
        if (!name?.startsWith(PREFIXES[kind])) continue;
        const prefix = PREFIXES[kind];
        const key = decodeURIComponent(name.slice(prefix.length));
        const value = storage.getItem(name);
        if (!validIdentity(key) || (value !== "1" && value !== "0")) return { ok: false };
        const prior = entries.get(key);
        if (prior && prior.value !== value) return { ok: false };
        if (prior) prior.names.push(name);
        else entries.set(key, { value, names: [name] });
        if (value === "1") ids.add(key);
        else ids.delete(key);
      }
      return { ok: true, ids: [...ids], entries };
    } catch {
      return { ok: false };
    }
  }
  function set(kind, key, selected) {
    if (!PREFIXES[kind] || typeof key !== "string" || !validIdentity(key) || typeof selected !== "boolean") return false;
    try {
      const current = read(kind);
      if (!current.ok) return false;
      const name = PREFIXES[kind] + encodeURIComponent(key);
      const entry = current.entries.get(key);
      const value = selected ? "1" : "0";
      // Never create conflicting aliases or rewrite another spelling.
      if (entry?.names.some((existing) => existing !== name)) return entry.value === value;
      storage.setItem(name, value);
      return true;
    } catch {
      return false;
    }
  }
  function affects(key) {
    return key === null || Object.values(PREFIXES).some((prefix) => key?.startsWith(prefix));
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
  // Do not silently overwrite malformed or unreadable original settings.
  try {
    const raw = localStorage.getItem(KEYS.filters);
    if (raw !== null && !normalizeFilters(JSON.parse(raw)).valid) return false;
  } catch {
    return false;
  }
  return writeJSON(KEYS.filters, filters);
}

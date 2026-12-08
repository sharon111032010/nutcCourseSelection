import { test } from "node:test";
import assert from "node:assert/strict";
import { createCourseStorage } from "../../frontend/js/storage.js";
import { courseKey } from "../../frontend/js/courseIdentity.js";

function twoTabs(initial = []) {
  const values = new Map(initial);
  const tabs = [];
  function tab() {
    const listeners = [];
    const storage = {
      get length() { return values.size; },
      key: (i) => [...values.keys()][i] ?? null,
      getItem: (key) => values.get(key) ?? null,
      setItem(key, value) {
        const oldValue = values.get(key) ?? null;
        values.set(key, value);
        for (const other of tabs) if (other !== listeners) {
          for (const fn of other) fn({ key, oldValue, newValue: value });
        }
      },
    };
    const page = { storage, state: { schedule: [], favorites: [] } };
    const store = createCourseStorage(storage);
    page.reload = () => {
      for (const kind of ["schedule", "favorites"]) {
        const result = store.read(kind);
        assert.equal(result.ok, true);
        page.state[kind] = result.ids;
      }
    };
    page.set = (kind, key, selected) => store.set(kind, key, selected);
    page.onStorage = (fn) => listeners.push(fn);
    tabs.push(listeners);
    page.reload();
    return page;
  }
  return { tab, values };
}

const id = (semester, division, course_id) => courseKey({
  semester, identity_scheme: "snapshot-v4", snapshot_id: `s-${semester}`, offering_id: `${division}-${course_id}`,
});

test("獨立分頁各自持有舊狀態時，不同課程的增刪不互相覆寫", () => {
  const browser = twoTabs();
  const a = browser.tab(), b = browser.tab();
  const x = id("1121", "day", "X"), y = id("1121", "night", "X"), z = id("1122", "day", "Z");
  assert.deepEqual(a.state.schedule, []);
  assert.deepEqual(b.state.schedule, []);
  assert.equal(a.set("schedule", x, true), true);
  assert.equal(b.set("schedule", y, true), true);
  a.reload(); b.reload();
  assert.deepEqual(new Set(a.state.schedule), new Set([x, y]));
  assert.deepEqual(new Set(b.state.schedule), new Set([x, y]));
  assert.equal(a.set("schedule", x, false), true);
  assert.equal(b.set("schedule", z, true), true);
  assert.equal(a.set("favorites", x, true), true);
  a.reload(); b.reload();
  assert.deepEqual(new Set(a.state.schedule), new Set([y, z]));
  assert.deepEqual(new Set(b.state.schedule), new Set([y, z]));
  assert.deepEqual(a.state.favorites, [x]);
  assert.deepEqual(b.state.favorites, [x]);
  // Same item: last completed write wins, including an explicit tombstone.
  assert.equal(a.set("schedule", y, false), true);
  assert.equal(b.set("schedule", y, true), true);
  a.reload();
  assert.deepEqual(new Set(a.state.schedule), new Set([y, z]));
});

test("v1 和 v2 原樣保留且不讀取", () => {
  const x = id("1121", "day", "X"), y = id("1122", "night", "Y");
  const v2 = JSON.stringify([x, y]);
  const browser = twoTabs([["nutc.schedule.v1", '["old"]'], ["nutc.schedule.v2", v2],
    ["nutc.favorites.v2", JSON.stringify([y])]]);
  const a = browser.tab(), b = browser.tab();
  assert.deepEqual(a.state.schedule, []);
  assert.equal(a.set("schedule", x, false), true);
  b.reload();
  assert.deepEqual(b.state.schedule, []);
  assert.deepEqual(browser.tab().state.schedule, []);
  assert.equal(browser.values.get("nutc.schedule.v1"), '["old"]');
  assert.equal(browser.values.get("nutc.schedule.v2"), v2);
  assert.deepEqual(b.state.favorites, []);
});

test("損壞資料、讀取失敗及寫入失敗不覆寫原始資料", () => {
  const x = id("1121", "day", "X");
  const browser = twoTabs();
  const a = browser.tab();
  const corrupt = "nutc.schedule.v4." + encodeURIComponent(x);
  browser.values.set(corrupt, "{broken");
  assert.equal(createCourseStorage(a.storage).read("schedule").ok, false);
  assert.equal(a.set("schedule", x, true), false);
  assert.equal(browser.values.get(corrupt), "{broken");
  assert.equal(createCourseStorage({ get length() { throw new Error("unavailable"); } }).read("schedule").ok, false);
  browser.values.delete(corrupt);
  a.storage.setItem = () => { throw new Error("quota"); };
  assert.equal(a.set("schedule", x, true), false);
  assert.equal(browser.values.size, 0);
});

test("另一分頁的 storage 事件可重讀以同步獨立畫面狀態", () => {
  const browser = twoTabs();
  const a = browser.tab(), b = browser.tab();
  const x = id("1121", "day", "X");
  let updates = 0;
  b.onStorage((event) => {
    if (createCourseStorage(b.storage).affects(event.key)) {
      b.reload();
      updates++;
    }
  });
  assert.equal(a.set("schedule", x, true), true);
  assert.deepEqual(b.state.schedule, [x]);
  assert.equal(updates, 1);
  assert.deepEqual(a.state.schedule, []); // independently cached until the writer reloads
});

test("快照身份獨立保存，跨分頁同步但不跨快照或學期沿用", () => {
  const browser = twoTabs();
  const a = browser.tab(), b = browser.tab();
  const snap = (semester, snapshot_id) => courseKey({
    semester, identity_scheme: "snapshot-v4", snapshot_id, offering_id: "0",
  });
  const one = snap("1121", "s1"), two = snap("1121", "s2"), other = snap("1122", "s1");
  b.onStorage((event) => { if (createCourseStorage(b.storage).affects(event.key)) b.reload(); });
  assert.equal(a.set("schedule", one, true), true);
  assert.equal(a.set("favorites", one, true), true);
  assert.deepEqual(b.state.schedule, [one]);
  assert.deepEqual(b.state.favorites, [one]);
  assert(!b.state.schedule.includes(two));
  assert(!b.state.schedule.includes(other));
  assert.equal(browser.values.get("nutc.schedule.v4." + encodeURIComponent(one)), "1");
  assert.equal(b.set("schedule", one, false), true);
  assert.equal(browser.values.get("nutc.schedule.v4." + encodeURIComponent(one)), "0");
  assert.deepEqual(browser.tab().state.schedule, []);
});

test("不同 URI 編碼同一身份但值衝突時拒絕讀寫並保留原值", () => {
  const x = id("1121", "day", "X");
  const canonical = "nutc.schedule.v4." + encodeURIComponent(x);
  const alternative = "nutc.schedule.v4." + encodeURIComponent(x).replace("%5B", "%5b");
  const browser = twoTabs([[canonical, "1"], [alternative, "0"]]);
  const storage = {
    get length() { return browser.values.size; },
    key: (i) => [...browser.values.keys()][i] ?? null,
    getItem: (key) => browser.values.get(key) ?? null,
    setItem: (key, value) => browser.values.set(key, value),
  };
  const store = createCourseStorage(storage);
  assert.equal(store.read("schedule").ok, false);
  assert.equal(store.set("schedule", x, true), false);
  assert.equal(browser.values.get(canonical), "1");
  assert.equal(browser.values.get(alternative), "0");
});

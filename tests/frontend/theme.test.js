import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const source = readFileSync(new URL("../../frontend/js/theme.js", import.meta.url), "utf8");

function setup({ stored = null, dark = false, blocked = false } = {}) {
  const values = new Map(stored === null ? [] : [["nutc-ui-theme", stored]]);
  const handlers = {};
  const media = { matches: dark, addEventListener: (name, fn) => { handlers.media = fn; } };
  const buttons = ["system", "light", "dark"].map((choice) => ({
    dataset: { themeChoice: choice },
    setAttribute(name, value) { this[name] = value; },
    addEventListener(name, fn) { this[name] = fn; },
  }));
  const document = {
    documentElement: { dataset: {} },
    querySelectorAll: () => buttons,
    addEventListener: (name, fn) => { handlers[name] = fn; },
  };
  const window = {
    matchMedia: () => media,
    addEventListener: (name, fn) => { handlers[name] = fn; },
  };
  const localStorage = {
    getItem(key) { if (blocked) throw Error("blocked"); return values.get(key) ?? null; },
    setItem(key, value) { if (blocked) throw Error("blocked"); values.set(key, value); },
    removeItem(key) { if (blocked) throw Error("blocked"); values.delete(key); },
  };
  runInNewContext(source, { document, window, localStorage });
  return { document, media, buttons, handlers, values };
}

test("主題在首次繪製前套用，跟隨系統並支援明確選擇", () => {
  const { document, media, buttons, handlers, values } = setup({ dark: true });
  assert.equal(document.documentElement.dataset.theme, "dark");
  handlers.DOMContentLoaded();
  assert.equal(buttons[0]["aria-pressed"], "true");
  media.matches = false;
  handlers.media();
  assert.equal(document.documentElement.dataset.theme, "light");
  buttons[2].click();
  assert.equal(values.get("nutc-ui-theme"), "dark");
  assert.equal(document.documentElement.dataset.theme, "dark");
  handlers.media();
  assert.equal(document.documentElement.dataset.theme, "dark");
  buttons[0].click();
  assert.equal(values.has("nutc-ui-theme"), false);
  assert.equal(document.documentElement.dataset.theme, "light");
});

test("儲存主題、其他分頁更新和儲存遭封鎖都安全處理", () => {
  const { document, buttons, handlers } = setup({ stored: "light", dark: true });
  assert.equal(document.documentElement.dataset.theme, "light");
  handlers.DOMContentLoaded();
  handlers.storage({ key: "unrelated", newValue: "dark" });
  assert.equal(document.documentElement.dataset.theme, "light");
  handlers.storage({ key: "nutc-ui-theme", newValue: "dark" });
  assert.equal(buttons[2]["aria-pressed"], "true");
  handlers.storage({ key: null, newValue: null });
  assert.equal(buttons[0]["aria-pressed"], "true");
  const unavailable = setup({ blocked: true });
  unavailable.handlers.DOMContentLoaded();
  unavailable.buttons[2].click();
  assert.equal(unavailable.document.documentElement.dataset.theme, "dark");
});

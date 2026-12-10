import { test } from "node:test";
import assert from "node:assert/strict";
import { updateProvenanceNotice } from "../../frontend/js/provenanceNotice.js";

test("來源一致性提示只在指定 provenance 欄位同時成立時使用通過文案", () => {
  const element = { textContent: "" };
  const conservative = /未獨立驗證；不能確認已檢查全量一致性/;
  const nonRealtime = /非即時資料/;

  for (const response of [
    null,
    {},
    { provenance: { source_consistency: "passed" } },
    { provenance: { source_identity: "unverified" } },
    { provenance: { source_consistency: "failed", source_identity: "unverified" } },
    { provenance: { source_consistency: "passed", source_identity: "verified" } },
    { provenance: {}, metadata: { legacy_database: true, semester_count: 31 } },
  ]) {
    updateProvenanceNotice(element, response);
    assert.match(element.textContent, conservative);
    assert.match(element.textContent, nonRealtime);
    assert.doesNotMatch(element.textContent, /全量一致性已通過/);
  }

  updateProvenanceNotice(element, {
    provenance: { source_consistency: "passed", source_identity: "unverified" },
  });
  assert.match(element.textContent, /來源身分仍未獨立驗證；全量一致性已通過/);
  assert.match(element.textContent, nonRealtime);
});

test("來源提示不解析或插入 HTML", () => {
  let assigned = "";
  const element = {
    set textContent(value) { assigned = value; },
    get textContent() { return assigned; },
  };
  updateProvenanceNotice(element, {
    provenance: {
      source_consistency: '<img src=x onerror="run()">',
      source_identity: "unverified",
    },
  });
  assert.doesNotMatch(element.textContent, /<img|onerror/);
});

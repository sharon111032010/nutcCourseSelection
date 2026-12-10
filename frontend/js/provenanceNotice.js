const CONSERVATIVE_NOTICE =
  "來源身分未獨立驗證；不能確認已檢查全量一致性。資料為快取或歷史資料，非即時資料。";

export function updateProvenanceNotice(element, response) {
  if (!element) return;
  const provenance = response?.provenance;
  const verifiedConsistency = provenance?.source_consistency === "passed" &&
    provenance?.source_identity === "unverified";
  element.textContent = verifiedConsistency
    ? "來源身分仍未獨立驗證；全量一致性已通過。資料為快取或歷史資料，非即時資料。"
    : CONSERVATIVE_NOTICE;
}

# 逐頁簡報內容與講稿（可直接製作 PPTX）

版型建議 16:9；每頁主題只用一個明確結論，靜態圖與操作影片可由 [素材索引](report-assets.md) 對照。實際時間與報告人尚未確認，不編造姓名、分工或課堂指定時長；以下為可調整的口語建議。頁面數可依老師最後規範刪減，不以示例 APP／Android 說明擴充產品需求。

## 主報告

| 頁 | 標題與核心結論 | 要點及建議講稿 | 圖片／資料來源／必要限制 |
| --- | --- | --- | --- |
| 1 | **NUTC 選課規劃與歷年分析：本機真實資料 Demo**。從分散查詢到可檢視的全校來源列。 | 「今天展示既有選課規劃網站，串接 31 學期成功來源紀錄；分析與排課分開說明。」 | `screenshots/desktop/01b-filtered-results.png`（有真實結果；空白首頁總覽 `00-viewport.png` 只作介面證據）；資料來源：`charts/results.json`。31 學期為來源快照的 coverage，非持續即時更新。 |
| 2 | **痛點：選課查詢零散，難以比較時段、額度及課程結構。** | 「傳統逐筆查詢，必須自己整理，且當時的名額與人數不能代表最終錄取。」 | 提案文件《期中專題提案報告.docx》動機；以本輪真實首頁畫面示意，勿使用個資欄位。 |
| 3 | **提案三題已落地，但重定義了統計口徑。** | ①選上人數／正數名額的**觀察當下占用比例**；②星期×節次來源列數；③必選修與**已標示**通識領域分布。「不是搶課成功率；列數不等於不重複課程。」 | `charts/occupancy-ranking.png`、`charts/time-distribution.png`、`charts/course-structure.png`；CSV 是圖表來源，領域分母另見 `charts/structure.csv`。 |
| 4 | **資料範圍由成功快照證明，不以原始庫數字直接宣稱完成。** | 「從三份既有來源庫唯讀檢查成功快照，安全映射 job.id，複製到新展示 DB，再檢查完整關聯與逐學期筆數。」 | `docs/diagrams/import-flow.svg`＋`publication-flow.svg`；實際值由 `data/demo_release/demo-20261210-b/manifest.json` 和 `charts/semester-counts.csv` 產生。歷史失敗工作不計成功快照；舊 demo 1151 不重複算。 |
| 5 | **展示及收集權限分離，啟動與 GET 不觸發學校連線。** | 「瀏覽器、Flask、本機已發布快照與個人 localStorage，展示副本之外的正式 staged／published 隔離不變。」 | `docs/diagrams/components.svg`（可用 PNG）；`docs/system-architecture.md`。首次安裝套件可需網路，完成後展示可離線。 |
| 6 | **現場 Demo：找課、篩選、課表與衝堂。** | 依 [Demo runbook](demo-runbook.md) 走 1151 真實課：切學期→搜尋→班級／學制／必選修→收藏／課表→重載→衝堂。 | `media/segment-planner.mp4`、對應 GIF、`screenshots/desktop/01b-filtered-results.png`、`02-conflict-warning.png`。身分歧義課程不讓人誤選；localStorage 限同一瀏覽器。 |
| 7 | **歷年探索：同名是候選，不能宣稱課程實體相同。** | 切換學期、排序與分頁、查看歷年細節，說明 candidate、conflict、unknown、confirmed；無有效人工 review 不產生 confirmed。「coverage 必須以實際已發布快照為準。」 | `media/segment-history.mp4`、`screenshots/history/history-explore-results.png`、`history-cross-semester-detail-viewport.png`；歷年 API 的資料版本及 coverage。 |
| 8 | **占用排行：先確認可算的分母。** | 指出有選上人數且名額上限為正才列排行；0 或缺值排除，超過 100% 不等於成功概率。「合班需要另外考量，這張是來源觀察。」 | `charts/occupancy-ranking.png`／`charts/occupancy-ranking.csv`，旁附 `charts/results.json` 的 `occupancy.excluded`；資料時間以快照為準。 |
| 9 | **時段分析：把開課觀察映射到星期×節次。** | 解讀尖峰時段及替代課可能性；一筆的同一時格只記一次，沒有固定時間和解析不完整的來源列另計，不補成零。 | `charts/time-distribution.png`／`charts/time-distribution.csv`；`charts/results.json` 的 `times` 品質欄。 |
| 10 | **結構分析：兩種分母，不能混成整體通識比例。** | 必／選／未知以該學期全部來源列為分母；領域只以有標記來源列為分母。「領域未標示不代表零通識，也無法據此證明畢業需求。」 | `charts/course-structure.png`、`charts/general-education-fields.png`、`charts/structure.csv`。 |
| 11 | **驗收：以新環境、真實 DB、真實瀏覽器測到的結果為準。** | 呈現 pytest、Node、Playwright 真實網站、乾淨環境部署與各資料來源 sha256；「fixture 測試與真實展示驗收分開。」 | `docs/acceptance-report.md`、實際網站截圖及 `artifacts/final-report/20261210T080826Z-1bf52362/acceptance.json`；未驗證項目不得宣稱通過。 |
| 12 | **成果與限制：可 Demo，不把來源證據包裝成真實選課結果。** | 來源學期身分仍缺獨立證據（`source_identity=unverified`），分頁一致性檢查不等於學期身分認證；歧義比例也不是資料錯誤率。下一步為資料來源證據補強、性能優化與更長期的部署維護。 | `docs/results.md`、`charts/results.json`、完整備援影片。 |

## 備用頁

| 頁 | 核心結論、建議講稿 | 素材、出處與限制 |
| --- | --- | --- |
| B1 資料表／關聯 | 「每筆 observation 有原文和 provenance；offering_id 僅在快照內定位。來源 job.id 碰撞需映射。」 | `docs/diagrams/data-model.svg`／PNG；`docs/system-architecture.md`。 |
| B2 回切與更新 | 「展示版 publication 只在副本中由可信管理入口設定；正式來源庫未改。更新需授權，不能從網頁刷新。」 | `docs/diagrams/publication-flow.svg`、`data/demo_release/demo-20261210-b/manifest.json`。 |
| B3 身分與配對案例 | 「候選不能當作同課，歷年同名或 course_id 不能直接去重。」 | 歷年細節真實截圖／API；人工 review 指紋不自動沿用。 |
| B4 響應式與異常處理 | 「手機可搜尋、讀表格；無時間、解析異常、缺值均可辨識。」 | `screenshots/mobile/`、真實影片；手機版需注意橫向表格捲動提示。 |
| B5 重現方法 | 「從交付包取得程式與資料，驗證 sha256，再在新虛擬環境本機啟動。」 | `docs/deployment-from-zero.md`；只宣稱實測平台。 |

**所有畫面及數字在最終錄製後，以 `report-assets.md` 和素材 manifest 的實際相對檔名及 CSV／JSON 為準；不把此大綱當成唯一交付。**

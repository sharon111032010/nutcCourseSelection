# 成果素材總索引與重產

本輪所有正式圖片、原片、短 GIF／MP4、完整備援影片、CSV／JSON 與素材 manifest 集中在 **`artifacts/final-report/20261210T080826Z-1bf52362/`**。先前單一學期迭代目錄已註記 `PRELIMINARY_NOTICE.txt`；31 學期試錄 `20261210T033002Z-1d3e2f10` 的備援片只有 7.4 秒、另註記 `NOT_FINAL.txt`，兩者都不能當作本輪交付素材。
`artifacts/final-report/` 與 `data/` 均由 `.gitignore` 排除，交付必須使用下列獨立封存包與校驗檔；只取得 Git 程式碼並不等於取得影片或展示資料。

## 一手證據與來源

- 真實展示庫及稽核 manifest：`data/demo_release/demo-20261210-b/`，31 期／121,964 筆來源列，DB SHA-256 `78f34028a3ed13b66cbcc48eb6ebfba258ab4d2ae0e781d4bf8ad019670c5306`。資料包與程式／素材包分開。
- 提案原文：專案根目錄《期中專題提案報告.docx》，含原作者個人資料，**不打入對外展示／部署包**；下列投影片只轉述課題與已驗證結果，不引用姓名或學號。網頁截圖與操作片段由**本地真正 Flask 服務＋真實展示 DB＋瀏覽器互動**產生；沒有 API fixture、DOM 拼造或向學校連線。來源為學校公開頁面取得的既有資料，但仍需按原校方規範與課堂使用情境適當引用，不暗示校方背書。
- 可編輯架構 Mermaid 原始碼：`docs/diagrams/components.mmd`、`import-flow.mmd`、`publication-flow.mmd`、`data-model.mmd`；同檔名 `.svg`／`.png` 是本輪實際渲染的高解析圖。建議元件圖用於簡報第 5 頁、匯入／發布兩圖用於第 4 頁、資料模型用於備用 B1 頁；不靠網站 CDN。圖檔只描述本專案自身設計。
- 圖表／CSV／JSON 是 `report_tools/export_results.py` 唯讀重算**1151** 展示觀察列的獨立簡報素材；與站內三圖採相同欄位及分母，來源不是人工繪製數字。對應簡報第 3、8～10 頁。

## 正式素材檔案與建議頁碼

正式目錄為 `artifacts/final-report/20261210T080826Z-1bf52362/`；以其中 `manifest.json`、`acceptance.json` 的相對路徑、學期、DB hash、影片片長、尺寸與產生指令為準：

| 素材 | 用途及建議投影片 |
| --- | --- |
| `screenshots/desktop/00-viewport.png`、`01b-filtered-results.png`、`02-conflict-warning.png`、`03-my-schedule.png`：首頁、真實 D18706 必修篩選、衝堂及課表；`screenshots/history/history-explore-results.png`、`history-cross-semester-detail-viewport.png`：31 期探索與跨期詳情 | 第 1、6、7 頁 |
| `screenshots/desktop/04-analysis.png`、`05-history-overview.png`（全頁，投影片請裁取可讀區域） | 第 7～10 頁的補充頁面證據 |
| `screenshots/mobile/`：手機直式 | 備用 B4 |
| `media/segment-planner.{mp4,gif}` | 第 6 頁：搜尋／加減課表／收藏 |
| `media/segment-history.{mp4,gif}` | 第 7 頁：探索、條件及跨學期 |
| `media/segment-analysis.{mp4,gif}` | 第 8～10 頁：三項分析／條件 |
| `media/full-backup.mp4`、`original/` | 現場故障時播放整段操作；原始 WebM 可重轉檔 |
| `review-frames/`、`manual-review.md`、`playback-report.json` | 每段首、中、尾與 Chromium 全片播放品質檢視 |
| `charts/results.json`、`semester-counts.csv`、`occupancy-ranking.csv`、`time-distribution.csv`、`structure.csv` | 第 4、8～10 頁資料來源 |
| `charts/{occupancy-ranking,time-distribution,course-structure,general-education-fields}.{svg,png}` | 第 8～10 頁可直接放入 PPTX 的可縮放／高解析圖 |
| `packages/nutc-site.tar.gz`、`packages/nutc-demo-data.tar.gz`、`packages/SHA256SUMS`、`packages/verification-report.md` | 新機還原程式文件素材、展示 DB；最後封包的第三次還原紀錄與 SHA；指令見 [從零部署](deployment-from-zero.md) |

上表的 `packages/` 位於**原交付 run-id 目錄**，不會遞迴塞入 `nutc-site.tar.gz`；在新機請將兩包和 SHA256SUMS 放在同一個交付目錄，其餘相對素材路徑均以解壓後的 `artifacts/final-report/<run-id>/` 為起點。

## 重產方式

在**已安裝依賴**的專案根目錄，Python 命令全部經 uv 執行：

```bash
uv run --offline --no-sync python -B -m scripts.demo_release \
  --verify-existing data/demo_release/demo-20261210-b
uv run --offline --no-sync python -m report_tools.export_results \
  data/demo_release/demo-20261210-b/course_cache.db NEW_EMPTY_CHART_DIR 1151
uv run --offline --no-sync python tests/browser/real_data_acceptance.py \
  --db data/demo_release/demo-20261210-b/course_cache.db
```

第二個入口要求新目錄且需要 `rsvg-convert`，第一個不需要三份原始來源。第三個需要事先安裝 Playwright Chromium、ffmpeg 與 ffprobe；會**建立全新 run-id** 並且應在後端／前端穩定後重錄。圖表與影片 metadata、前中後影格、解碼及人工式檢視結果不可只憑檔案存在來判斷。

重繪 Mermaid 圖（網站展示不需要此步）：先安裝 Mermaid CLI，然後對各 `docs/diagrams/*.mmd` 用 `mmdc -i INPUT.mmd -o OUTPUT.svg`、同樣輸出 PNG 並指定 `--size 3000 -b white`；本輪渲染工具在隔離的暫存依賴目錄安裝，不增加網站前端依賴。

## 報告中應保持的限制

每個課程條目是來源列，不是唯一課程；來源學期尚無獨立身分證據。`source_consistency` 不是 `source_identity`；占用比例不是成功率、最終人數或需求。領域比率只以已標示領域列為分母，沒有固定排課／時間解析問題與零名額被分開標示。素材的截圖／影片應讓這些口徑與 `docs/results.md` 一致。

# 交付驗收報告

## 本輪環境與資料

- 程式版本：`pyproject.toml` 為 `0.1.0`；本輪保留原有未提交修改，Git HEAD `fa1d639bc353d800a95ebc96fff6eaa4397ee17a`；交付包保留當下實際修改檔案（不是只靠 HEAD 還原），資料 manifest 的 `working_tree_modified` 如實標示。
- 主機實測：Fedora Linux 45／核心 `7.3.8-300.fc45.x86_64`、uv `0.13.10`、Node `22.23.1`、ffmpeg `9.0.3`、rsvg-convert `2.63.4`。原開發樹的 Python 為 3.15.2；從零安裝時另用 Python `3.13.12` 的新 `.venv`；未測 macOS／Windows 不宣稱支援實測。
- 展示 DB：`data/demo_release/demo-20261210-b/course_cache.db`，SHA-256 `78f34028a3ed13b66cbcc48eb6ebfba258ab4d2ae0e781d4bf8ad019670c5306`；31 學期、121,964 筆來源觀察。快照 id、逐期 quality、來源映射及程式版本在 [資料 manifest](../data/demo_release/demo-20261210-b/manifest.json)；資料不納入 Git，只隨交付資料包提供。
- 正式網站素材：`artifacts/final-report/20261210T080826Z-1bf52362/`；本機真實測試 URL `http://127.0.0.1:35621`（動態測試埠；交付啟動網址仍是 `http://127.0.0.1:5050/`）。三段 MP4 25.76／24.80／16.20 秒（規劃／歷年／分析），均 1920×1080；對應 GIF 960×540，完整備援 MP4 108.60 秒、1920×1080。31 期瀏覽器 API／影片解碼已過，學校與外部 CDN HTTP 皆為 0；人工全片播放與正式解壓驗證另記於下方。
- 三份來源 DB SHA-256：歷史 `c908c1ccd48e33ab9e1131571f291434b42cbdaec118b5af5122111f0cb16783`、1142 `53ea297895fe62d3c2784e4f2f18f38ee050b9ecf38c09c99c4dc77fa3b999a6`、1151 `68678dc167a23cd10bd0fb798f79605577ff356200e9f75887e9d3043ee7b2fa`；整合前後一致。既有舊展示 DB 不納入整合。

## 需求→功能→測試→證據

| 驗收要求 | 功能／入口 | 實跑測試 | 交付證據 |
| --- | --- | --- | --- |
| 來源唯讀整合、job id 碰撞、保留原始觀察、31 期 | `scripts/demo_release.py`、`cache_publications` | 新展示庫 `--verify-existing`，SQLite integrity／FK／快照內容 hash；來源前後 sha256 | `data/demo_release/demo-20261210-b/manifest.json`、`charts/semester-counts.csv` |
| 無 HTTP 更新、首頁已發布學期、選課與隔離課表 | `backend.app`、`frontend/index.html` | 後端回歸＋真實瀏覽器桌面／手機 | `artifacts/final-report/` 正式 run 的瀏覽器 `manifest.json`、截圖與影片 |
| 歷年不是舊六期、跨學期配對不偽造確認 | `read_published_history`、`history_matching`、歷年頁 | 後端 31 期範圍與 409 版本回歸；真實歷年 API 31 期 summary/explore | 本文件下方新環境 API、正式影片與 `docs/results.md` |
| 三項提案分析與品質分母 | `analysisStats.js`、`report_tools/export_results.py` | 前端邏輯 67 項；獨立 SQLite CSV／JSON 對照真實 1151 來源列 | `charts/results.json`、四張 SVG／PNG、CSV |
| 新環境可部署且無外部 CDN | `NUTC_COURSE_DB`、本機 HTML/CSS/JS；可選 Gunicorn | 全新 `.venv`、Flask localhost、Gunicorn localhost；瀏覽器網域攔截 | [部署紀錄](deployment-from-zero.md)、真實驗收 manifest |
| 報告素材完整 | `tests/browser/real_data_acceptance.py`、圖表匯出工具、Mermaid | Playwright 真實網站錄影、ffmpeg 全流解碼、首中尾影格及人工式檢視 | 最終素材 `manual-review.md`、manifest 與 `report-assets.md` |
| 真實資料品質保護與跨期隔離 | 1151 D23476 解析不完整、D23006 無固定時間／身分歧義；1151 與 1001 課表／收藏各自快照 key | 真實瀏覽器操作四項 PASS；未將時間異常課程推入可靠課表，歧義列禁止誤選，跨學期不混用 localStorage | 正式 `manifest.json:real_course_quality_acceptance`，含範例課程與本機無外部請求紀錄 |

## 已完成的實際指令與結果

在專案根目錄：

```bash
uv run --offline --no-sync pytest -q
# 446 passed in 2.52s
node --test tests/frontend/*.test.js
# 67 passed；0 failed
uv run --offline --no-sync python -B -m scripts.demo_release \
  --verify-existing data/demo_release/demo-20261210-b
# snapshot_count=31, observation_count=121964, database_sha256=78f34028...
uv run --offline --no-sync python -m report_tools.export_results \
  data/demo_release/demo-20261210-b/course_cache.db /tmp/opencode/nutc-release-charts 1151
# 實測新輸出目錄 31 期、121964 筆；選定 1151 為 4339 筆。正式產物另外重產至交付包。
```

後端實際 Flask 測試客戶端 31 期總覽、搜尋／第 1、2 頁、詳情與 `data_version` 變更 409 已通過；第一次歷年總覽約 8.55 秒、載入後翻頁約 1.16／0.71 秒、詳情約 0.007 秒，峰值約 858 MiB（特定主機，不作跨環境承諾）。

## 全新暫存目錄／新虛擬環境部署紀錄

曾將實際程式、frontend、tests、docs、`pytest.ini`、`pyproject.toml` 與 `uv.lock` 搬入新建的 `/tmp/opencode/nutc-clean-rehearsal`，只另外提供**最終展示 DB 副本**，不提供三份原始來源；`uv sync --locked --python 3.13` 建立新 `.venv`（Python 3.13.12，20 個鎖定依賴）。`uv run --offline --no-sync python -B -m scripts.demo_release --verify-existing ...` 驗證 31／121,964／DB hash 通過；`uv run --offline --no-sync pytest -q` 446 passed、`node --test tests/frontend/*.test.js` 67 passed。

曾在首次練習打包漏放 `pytest.ini`，導致 `uv run pytest` 對 17 個模組的匯入報錯；補入原檔後全數通過。正式交付包需且會包含 `pytest.ini`，這個教訓已反映於資料包重建紀錄；不要把初次失敗誤報成通過。

本機 Flask 在 `127.0.0.1:5050` 實測 `/api/semesters` 31、`/api/courses?semester=1151` 4,339、`/api/history/summary` coverage 31／offering_count 121,964、首頁 HTTP 200。另在新 `.venv` 安裝 Gunicorn `23.0.0`，`--workers 1 --bind 127.0.0.1:5051 backend.app:app` 實測學期數 31、歷年探索 coverage 31、名稱群 6,140；兩服務測畢關閉。

同一新 `.venv` 另外安裝 Playwright `1.65.3` 及對應 Chromium（首次安裝實際下載瀏覽器），以真實本機網站進行 1440×810 與 390×844 桌面／手機三頁驗收：首頁 1151 4,339 筆、分析頁 4,339 筆、歷年頁可載，兩尺寸皆無 JS 例外／外部請求。失敗回饋另以**不存在的隔離 DB 路徑**啟動另一個測試程序：`/api/semesters`、`/api/courses?semester=1151`、`/api/history/summary` 均回 503；分析頁顯示「無法讀取本地學期清單，請稍後重試。」，沒有未處理 JS 例外。這不會修改正式或展示庫。

## 正式兩包首輪獨立還原

由 `report_tools.package_release` 將**實際工作樹**、`pytest.ini`、Mermaid 圖、四張獨立統計圖、正式影音及素材 manifest 封入程式／素材包；只有經 hash 比對的展示 DB、資料 manifest 進入獨立資料包。首輪候選兩包的 `SHA256SUMS` 均通過；在全新 `/tmp/opencode/nutc-final-package-rehearsal-a/nutc-course-demo` 解壓，核對站點含 `pytest.ini`、108.6 秒完整備援片且資料包含展示 DB；沒有提案個資文件、原始三庫、舊試錄或 `.venv`。`uv sync --locked --python 3.13` 新建 Python 3.13.12 的 `.venv` 並安裝 20 個鎖定依賴，`--verify-existing` 核對 31／121,964／DB SHA-256 通過，封包內 `pytest -q` **446 passed**、Node **67 passed**，README/docs 本機連結全有效。此首輪候選包並非最終交付，兩包 hash 只以最終 `packages/SHA256SUMS` 為準。

首輪封包另額外在其**全新 `.venv`**安裝隔離的 Playwright `1.65.3`（不修改專案 lock），以真實解壓網站和 DB 啟動 127.0.0.1 隨機埠：`/api/semesters` 回 31 選項、1151 `/api/courses` 回 4,339；Chromium 1920×1080 與 390×844 各走首頁、分析、歷年三頁，共 6 次頁面檢查，均可載資料、無頁面橫向溢出、無未處理 JS 例外或外站請求。起初自寫 smoke 探針誤將學期回應頂層字典長度當成學期數（因此 1 ≠ 31）；更正為 `len(response["options"])` 後上述六頁通過，並非產品 API 缺資料。素材方面 `playback-report.json` 證明 Chromium 播至 5 段 MP4 結束、三段 GIF 實際有動畫影格；主代理逐張檢查影格及手機／桌面／四張報告圖表，詳 `manual-review.md`。封包解壓後再次以 SHA-256 檢查 85 個報告證據檔、展示 DB 與素材 manifest 全部吻合。

將上述紀錄納入站點文件後，再次封包並在另一個全新 `/tmp/opencode/nutc-final-package-rehearsal-b/nutc-course-demo` 解壓：兩包 `SHA256SUMS` 通過，`uv sync --locked --python 3.13` 再建新 `.venv`，`--verify-existing` 31／121,964／相同 DB hash、pytest 446、Node 67、文件本機連結 **27 個全有效**、85 個素材檔和 DB hash 通過。此第二輪封包在其新 `.venv` 額外安裝 Playwright 後，再以實際 localhost 站點在桌面 1920×1080 和手機 390×844 跑首頁、分析、歷年共六頁，資料可載、沒有外站請求／JS 例外／頁面橫向溢出。由於寫入本段紀錄會改變程式包的文件 bytes，**最終封包的實際 SHA、第三次核對結果請查同目錄 `packages/verification-report.md`**，不要把先前候選 SHA 當最終值。

## 已驗證範圍與限制

31 期正式素材與兩輪真實兩包重裝及瀏覽器驗收已過；是否可稱**最後交付版 Demo ready**仍以 `packages/verification-report.md` 的最終 SHA 與再次還原驗證為準。已知不可消除的來源限制：獨立學期身分未獲權威證據，`source_identity=unverified`；觀察列可能重複，身分歧義不等於錯誤；占用不是搶課成功率。首次歷年載入峰值記憶體約 858 MiB，資源不足主機需預留空間並重新實測。沒有公開部署或對學校發 HTTP。

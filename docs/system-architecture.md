# 系統架構與資料契約

本專案是 Flask、SQLite、原生 HTML/CSS/JavaScript 的本機展示網站；前端資源由同一服務提供，不使用外部 CDN。圖檔與可編輯原始碼位於 [diagrams](diagrams/)；錄製與報告素材另見 [report-assets.md](report-assets.md)。

| 系統元件 | 責任 |
| --- | --- |
| `backend/app.py` | `/`、三頁靜態資源及課程、publication、學期、歷年 HTTP 端點；拒絕 HTTP 刷新及已廢止的學期切換寫入端點。 |
| `backend/services/course_service.py`、`backend/db.py` | 按指定學期唯讀已發布快照，檢查身分、來源列與關聯；收集功能保留在明確管理邊界之外。 |
| `backend/history_reader.py`、`history_matching.py`、`history_analysis.py` | 讀取歷史來源列、保守辨認同名候選／衝突／未知／經人工確認，計算歷年群組、coverage、facet 與分頁。 |
| `backend/init_db.py`、`backend/cache_admin.py` | 明確初始化 snapshot-v4；可信管理端逐快照檢視、發布與回切；展示資料準備只對全新副本操作。 |
| `frontend/js/api.js`、`app.js`、`history.js`、`analysis.js` | 同源 GET；首頁規劃、歷年探索與本學期分析分別顯示真實 API 輸出。 |
| 瀏覽器 `localStorage` | 自用篩選、課表與收藏；不是伺服器資料，換瀏覽器不會同步。 |

## 請求與資料流

首頁依 `/api/semesters` 選擇已發布學期，向 `/api/courses?semester=…` 取得整份快照；`/api/status` 和 `/api/publication` 提供狀態及版本。分析頁使用同一學期的 courses，前端計算已選人數／名額占用排行、星期×節次熱力圖、必選修和有標記領域比例；不能把占用比例稱為成功率。歷年頁由伺服器以唯讀交易讀取多學期發布紀錄，先配對候選再篩選、分頁，`data_version` 用於跨請求變更偵測。瀏覽器不能指定資料庫、覆寫 publication 或啟動收集。

![系統元件](diagrams/components.svg)

## 資料模型與生命週期

`cache_jobs` 保存收集工作；`cache_observations` 保存原始列、清理後欄位及 provenance；`cache_snapshots` 對應成功工作；`cache_offerings` 保存每筆快照候選與身分品質原因；`cache_offering_observations` 一對一連結來源觀察；`cache_publications` 指向學期正式可讀的快照並記版本，`cache_publication_log` 指向**當次使用的快照**追蹤操作，不是參照可變的目前 publication 指標。不同來源資料庫的數字 `job.id` 不具有跨庫唯一性，合併時須記錄映射，不得以課名、`course_id` 或 `ccid` 把來源列合併。`snapshot_id` 與 `offering_id` 維持快照內身分語意。未發布的 staged 快照不會因收集成功自行進入使用者學期清單。

![資料模型](diagrams/data-model.svg)

資料合併與發布拆成兩圖，避免縮到投影片後看不清：

![來源唯讀匯入](diagrams/import-flow.svg)

![展示副本發布及讀取](diagrams/publication-flow.svg)

正式收集器需可信管理操作並可能對學校連線；本輪 Demo 只讀既有三份成功資料，來源唯讀、輸出新的隔離 SQLite，且僅在新副本使用既有 publication 機制，**不改動原始、正式或舊展示庫的 publication**。網站啟動、重新整理、學期切換及查詢均不應向學校發請求。缺快照顯示未知／缺少，不記成零開課。

## 身分與品質

報告使用「觀察紀錄／來源列」而非不重複課程數。`source_identity=unverified` 是缺少獨立來源學期身分證據；`source_consistency=passed` 只代表收集當時的內部請求、欄位及分頁一致性檢查通過，兩者不能混同。`identity_ambiguous` 是候選識別風險，不是「錯誤率」；頁面保護不可安全選取的候選。時間原文、解析不完整與無固定排課時間保留不同狀態；缺值不補零。跨學期同名只能形成候選，領域／學分矛盾為衝突、資訊不足為未知；僅經有效人工來源指紋審核可標確認。舊通識 review 不得默認套用到 snapshot-v4 全校資料。

## 瀏覽器狀態與取捨

`frontend/js/storage.js` 對課表及收藏使用 `snapshot-v4`、學期、`snapshot_id`、`offering_id` 四元鍵（URL 編碼存放），並在 localStorage 讀取異常時拒絕覆寫；篩選設定以獨立 key 保存。不同學期與快照的項目隔離；來源不明的舊識別不自動遷移。伺服器不提供帳號同步；瀏覽器清除資料會失去個人課表。使用本機 SQLite 及原生前端降低 Demo 網路依賴，但完整 31 學期歷史分析需驗證大資料查詢耗時與快取失效行為。

# [WC&DA] 課程規劃網站 專案文件

## 專案簡介

這是一個國立臺中科技大學（NUTC）學生用的選課規劃工具。後端讀取已發布的本地課程快照，前端讓學生篩選課程、排課表、標記收藏，並自動偵測排課衝堂。

使用情境：NUTC 學生在選課期間用來快速篩選課程、排出不衝堂的課表。目前沒有帳號系統——課表、收藏、篩選條件存在瀏覽器的 localStorage，課程資料本身則是從學校網站爬下來，快取在伺服器端供所有使用者共用。

## 系統架構

```
瀏覽器 --指定學期 GET--> Flask API --唯讀--> 已發布 SQLite 快照
可信管理員 --本機 CLI（需另行批准）--> 學校來源 --> staged 快照 --> 明確發布
```

學期屬於每個頁面與請求，不是伺服器全域狀態。啟動、GET 與切換學期不會爬取；無快取時顯示缺少快取。

## 資料庫設計

三個 SQLite 檔案互相分離，`data/`（包括 SQLite sidecar）不進版控：

| 路徑 | 用途 |
| --- | --- |
| `data/course_cache.db` | 新課程系統：只有 snapshot-v4 |
| `data/courses.db` | 舊資料唯讀封存；992、1021、1142、1151 不供新 API 查詢 |
| `data/history_courses.db` | 獨立的歷史分析資料庫 |

新庫的 `cache_jobs`、`cache_observations`、`cache_snapshots`、`cache_offerings`、
`cache_offering_observations`、`cache_publications`、`cache_publication_log`、
`cache_recovery_log` 保存工作、來源、快照與稽核；`cache_schema` 識別結構。
不存在自動 migration：舊課程曾去重，缺少來源 observation，不能冒充已驗證 v4。

**只在目標不存在時明確初始化：**

```bash
python -m backend.init_db
```

預設建立 `data/course_cache.db`；可另指定不存在的新路徑。既有檔案一律拒絕，
不覆寫或升級。啟動與 GET 不建庫、不爬取。新庫初始沒有已發布學期：學期清單為空，
指定學期 courses/publication 為 404；未建庫或 schema 不符為 503。

### 本機快照管理與復原

管理 CLI 只供可信管理員，`DB` 必須為已初始化的新庫：

```bash
python -m backend.cache_admin --database DB list --semester 1151
python -m backend.cache_admin --database DB inspect --semester 1151 --snapshot SNAPSHOT_ID
python -m backend.cache_admin --database DB publish --semester 1151 --snapshot SNAPSHOT_ID --expected-version VERSION --actor OPERATOR --reason REASON --confirm
python -m backend.cache_admin --database DB rollback --semester 1151 --snapshot PREVIOUS_ID --expected-version VERSION --actor OPERATOR --reason REASON --confirm
python -m backend.cache_admin --database DB jobs
python -m backend.cache_admin --database DB terminate --job JOB_ID --actor OPERATOR --reason REASON --confirm-worker-stopped
```

`list` 的 published pointer 包含目前版本，首次發布之前為 0；亦可查詢
`/api/publication?semester=1151`。收集成功只形成 staged snapshot，不自動發布。
發布及回切重新驗證來源關聯與身份，遞增版本並紀錄操作人和原因；回切只指向既有 v4，
不刪除快照。碰撞或缺識別不會為發布而放寬；所有候選均歧義時拒絕發布。

`jobs` 可檢查 running 工作。終止前必須確認所有節點上的原 worker 都已停止，
提供真實操作人與原因並明確確認；不得僅因逾時解鎖。遲到 worker 無法提交，
但尚在記憶體中的 observation 無法恢復。

本機 `update` 會向學校發出真實請求，必須另行批准並提供 `--confirm-school-requests`；
HTTP 更新固定停用，啟動不會自動更新。正式開放前須另確認部署存取控制及來源使用規範。
課表／收藏僅使用 v4 快照識別，舊 key 保留但不讀取或映射。操作前檢查發布版本；
檢查與 localStorage 寫入不是原子交易，發布後應重新載入。

## API 端點

| 路由 | 方法 | 用途 |
| --- | --- | --- |
| `/` | GET | 回傳前端首頁 |
| `/api/courses?semester=1151` | GET | 回傳指定學期快取；不存在為 404 |
| `/api/status?semester=1151` | GET | 回傳指定學期快取統計 |
| `/api/publication?semester=1151` | GET | 輕量查詢已發布快照的版本 |
| `/api/refresh` | POST | 固定回傳 403；HTTP 更新停用 |
| `/api/updates/{job_id}` | GET | 查詢工作狀態 |
| `/api/semesters` | GET | 只列已發布學期，不連學校 |
| `/api/semester` | POST | 已停用，回傳 410 |

舊版無參數 courses/status GET 暫時固定使用 `config.SEMESTER` 並標記 deprecated。

## 本機執行方式

專案依賴由 `pyproject.toml` 定義、`uv.lock` 鎖定版本，用 [uv](https://docs.astral.sh/uv/) 管理：

1. 建立環境並安裝套件（含 dev 依賴）：`uv sync`
2. 在專案根目錄執行：`uv run python -m backend.app`
3. 開瀏覽器訪問 `http://127.0.0.1:5050`

伺服器預設在前景執行（`Ctrl+C` 結束）。若要背景執行：

```bash
uv run python -m backend.app > server.log 2>&1 &
```

驗證資料庫是否正常運作：

- 啟動與查詢不建立資料庫；資料庫不存在時 API 明確回報不可用。
- 重啟後查詢 `/api/status?semester=1151`，可讀取已發布快照；未發布為 404。

### 常見問題

- **啟動時出現 `Address already in use` / port 5050 is in use**：已經有舊的伺服器程序在跑。用 `lsof -nP -iTCP:5050 -sTCP:LISTEN` 找出佔用的 PID，確認是本專案的舊程序後再 `kill <PID>`，接著重新啟動。別忘了用新版程式碼啟動的伺服器才會套用最新的程式修改。
- **確認目前是哪個版本的程式碼在跑**：`ps -p <PID> -o lstart,command` 可以看程序的啟動時間，和 `git status` / `git log` 對照，確認是不是舊程序還沒重啟。

## 測試

開發相依（pytest）宣告在 `pyproject.toml` 的 `[dependency-groups].dev`，`uv sync` 預設會一併安裝。後端測試不會連學校網站、也不會動到 `data/courses.db`（用假爬蟲與暫態資料庫）：

```bash
uv sync                                    # 建立 .venv 並安裝依賴（含 dev）
uv run pytest                              # 後端：解析器、cleaner、SQLite 存讀、快取服務
node --test tests/frontend/*.test.js       # 前端純邏輯：篩選、衝堂、課程列渲染
```

## 通識歷史資料

歷史蒐集與網站現有快取完全分開，使用 `data/history_courses.db`，不讀寫
`data/courses.db`。在專案根目錄執行：

```bash
uv run python -m backend.history --semesters 1131 1132 --dry-run
uv run python -m backend.history --semesters 1121 1122 1131 1132 1141 1142
uv run python -m backend.history --summary
```

正式蒐集只允許上述六個學期；dry-run 不建立或寫入資料庫。CLI 在 stderr 顯示
進度，stdout 逐學期輸出 JSON 品質報告（包含 UTC 時間、耗時、HTTP 請求／成功／
錯誤次數、原始列、開課數、解析錯誤、缺值、學期驗證和 SQLite 寫入狀態）。
狀態 `complete` 表示來源資料列完整且學期驗證通過；`partial`、`validation_failed`、
`http_error` 與 `storage_error` 均非成功，程序回傳非零狀態。HTTP 失敗或
網站要求驗證時停止後續學期。時間、時數／學分或非空人數無法解析時保留原文，
另計入解析錯誤；`complete` 並不保證每個欄位均可用。

每次依序查詢日間與進修部 `stype=ge`，跨所有請求至少間隔兩秒；每次請求有
timeout，連線錯誤或 timeout 最多嘗試兩次，HTTP 錯誤和重新導向不重試。
依學校公布清單、各列表頁所載學期、以及各學制一筆課程詳細頁的學期交叉驗證；
核對表頭、分頁與網站宣告的總筆數。這是詳細頁**抽樣**，不是逐筆詳細頁驗證。
空結果、缺頁、來源格式異常或無法確認學期時，不會覆蓋已成功快照。

歷史資料庫的 `snapshots` 區分學期和快照鍵，`offerings` 儲存開課欄位及清理後
JSON，`classes` 與 `offering_classes` 保留多班關聯，`identities` 預留跨學期
課程概念但目前不自動配對；`history_runs` 記錄每次嘗試。開課原始 JSON 保留每個
來源列與列表網址。由於通識查詢列未提供班級代碼，目前班級關聯的 `code` 使用
班級名稱，不能視為學校正式班級代碼。同一學期預設 `current` 快照可安全重跑；
成功時在單一交易替換，失敗只追加執行紀錄。schema 可用不同快照鍵擴充保留多個
快照，但目前 CLI 不提供建立新快照鍵的選項；執行紀錄指向可被替換的快照，
不是逐次不可變版本。

## 通識歷史分析

分析不重新爬取，並以 SQLite 唯讀交易讀取 `data/history_courses.db`，不使用會建表的
`HistoryStore` 連線。預設分析六個指定學期的 `current` 快照，缺少與空快照分開呈現：

```bash
uv run python -m backend.history_analysis summary
uv run python -m backend.history_analysis frequency --course '心理學與自我成長'
uv run python -m backend.history_analysis offerings --course '本土語文/臺灣手語'
uv run python -m backend.history_analysis offerings --course '創意思考與方法' --format csv --output courses.csv
uv run python -m backend.history_analysis summary --format csv --output summary.csv
```

預設輸出 JSON 至 stdout；指定 `--format csv` 可輸出 CSV，需寫入檔案時使用
`--output`。輸出檔必須不存在，程式不覆寫來源資料庫或任何既有檔案。CSV 的複合
欄位為 JSON 字串；開啟來源不可信的 CSV 前應注意試算表公式風險。`summary` CSV
按學期、日／進修部及領域分組，每列是互斥的 offering 數；JSON 還包括覆蓋與狀態摘要。
可用 `--semesters 1131 1132`、`--snapshot-key current` 限定資料。

### 比對與計數口徑

母課程候選按標準化課名分組，以領域和學分檢查衝突；子項候選另按來源的
`pe_activity` 分組，分析輸出稱為 `subject_variant`。`pe_activity` 並不只用於體育，
例如也包含語文子項；無法辨識子項時是 unknown，並不推斷沒有子項。未標示領域
如實顯示為「來源未標示領域」，候選仍可產生但帶缺少證據的提示。教師、班級、
組別和日／進修部是可檢視的輔助證據，`course_id` 僅用來定位某學期的來源列，
絕不用來跨學期配對。

`candidate` 是同名且條件未衝突、跨兩個以上學期的**推定**，不是人工確認；
`conflict` 表示已知領域或學分矛盾，`unknown` 表示證據不足，`confirmed` 只來自
明確的人工作業。各狀態數按 **offering** 計，母課程與子項各算一套，不能相加。
`frequency` 分開列出候選和確認的母課程／子項，同一組多筆開課在一學期只計一次
學期數；`offerings` 提供教師、全部時間區段、組別、班級關聯及人數觀察值。
若只確認同一候選群的部分開課，該群的確認與剩餘候選可能同時出現，不可相加
當成總課程數；`candidate_groups_not_confirmed` 只是候選群組數，不是真實概念總數。
不加總各組別學生人數；人數不是不重複學生人數，也不能證明是當年的最終數字。

人工檢視來源並決定確認後，使用不同於資料庫的新 JSON 檔保存審核者、依據、
時間、來源列及指紋。例如以下命令中的身分與依據須由**實際審核者**填寫：

```bash
uv run python -m backend.history_analysis confirm \
  --course '本土語文/臺灣手語' --variant '臺灣手語' \
  --parent-identity native-language --variant-identity sign-language \
  --reviewer '實際審核者' --evidence '實際查核依據' --output review-sign.json
uv run python -m backend.history_analysis frequency --review review-sign.json
```

可重複使用 `--review` 載入多個確認檔。確認範圍須至少跨兩個學期且不含衝突；
只確認選取到的來源列，其他資料仍可使用候選統計。來源快照若變動，指紋不符會
拒絕沿用舊確認；載入確認檔時應選取涵蓋該檔全部來源列的學期。確認檔亦須納入
使用者自己的版本與備份管理，程式不會修改來源 SQLite。

這些資料僅涵蓋所選學期的通識查詢，不代表全校；資料反映抓取當時網站顯示的歷史
資料。每學制僅抽樣一筆詳細頁驗證學期，並非逐筆驗證。各類分析輸出都應保留這些限制。

### 歷年課程 Dashboard

從首頁點選「歷年分析」，或開啟 `/history.html`。總覽可以切換六學期或單一學期；
搜尋及課程歷史始終以六學期資料配對。缺少快照不視為零開課，同名紀錄群也不代表
已確認是相同課程。頁面不讀寫課表、收藏或篩選的 localStorage。

「探索課程」預設列出全部有名稱的來源紀錄群，支援關鍵字、學期、日間／進修、
領域、教師、學分、最低開課學期數和母課程配對狀態；不同欄位由同一筆 offering
同時符合，同欄多選為「或」。關鍵字比對課名、教師或當期開課代碼，代碼不作跨學期
身分識別。先對完整六學期配對，再篩選及按課名分組；命中摘要與完整歷史摘要分開。
開課學期數以篩選後不同學期計算，同一學期的多筆開課只算一次。

歷史 GET API 使用既有唯讀分析函式，不會觸發蒐集：

- `/api/history/summary`：六學期 coverage、offering、學制／領域分布及狀態摘要。
- `/api/history/courses?q=課名`：正規化名稱的包含搜尋，最多回傳 100 個名稱群。
- `/api/history/course?name=完整課名`：名稱群摘要、配對頻率與各筆開課資料。
- `/api/history/explore`：空查詢可瀏覽全部名稱群；先完整篩選再排序與分頁。

探索端點接受 `q`、可重複的 `semester`、`division`（`day`／`night`）、
可重複的 `category`、`category_unmarked=1`、`teacher`、可重複的 `credits`、
`credits_unknown=1`、可重複的 `parent_status`、`min_semesters`、`sort`、
`page`、`page_size` 與 `data_version`。排序為 `semesters`（預設）、`offerings`、
`recent` 或 `name`；預設每頁 20 群、最高 100 群。`results` 分別提供 `matching`
和 `full_history`；`pagination`、`matching_offering_count`、`coverage` 與
`facets` 說明結果範圍。facet 數字代表保留其他欄的篩選，將該欄既有選擇全部替換成
該單一選項後，重新套用最低學期數的名稱群數。同欄實際多選為「或」；選項數字不能
相加，也不代表在現有多選上新增勾選後的總數。

詳情端點可選擇帶入探索篩選條件；此時仍回傳完整名稱群，各筆 `matches_filter` 標示
offering 是否符合所有條件，且名稱群的命中學期數須達最低學期數。只傳 `name` 的
既有呼叫不包含此欄位。

首次探索回應包含 `data_version`；後續翻頁帶入該版本，若來源資料或確認檔內容已
變更會回 `409 history_changed`，應重新載入。詳情 API 也接受可選的 `data_version`，
並以相同方式檢查；未帶版本的舊呼叫仍可使用，但無法保證與先前探索結果版本相同。

查詢最多 100 字；錯誤回應格式為 `{"error":{"code":"...","message":"..."}}`。
這些 API 不接受資料庫、快照鍵或 review 路徑作為請求參數。單一請求以六學期的
`current` 快照完成唯讀交易及配對，不保證不同請求之間快照沒有被外部程序替換。

預設不載入人工確認資料。若已有可信任的 review JSON，可在啟動伺服器時設定
`NUTC_HISTORY_REVIEWS`，依作業系統路徑分隔符列出檔案（Linux 為冒號）：

```bash
NUTC_HISTORY_REVIEWS="review-one.json:review-two.json" uv run python -m backend.app
```

也可在伺服器程式中以 `app.config["HISTORY_REVIEW_PATHS"]` 設定路徑清單。
僅應指定可信任的本機檔案；review 不可透過瀏覽器上傳或指定。檔案無效、規則版本
不符或指紋過期時，歷史 API 會回報錯誤，不會悄悄忽略確認資料。Dashboard 不提供
人工審核介面。啟動原有網站仍會執行既有即時課程啟動流程：若沒有即時快照，可能
觸發即時爬取；這與歷史 API 的唯讀行為分開。

可用 Playwright 執行 `tests/browser/history_explore.py` 的桌面／手機驗證；腳本需要
目前的六學期歷史資料庫及可用的 Playwright Chromium。它使用本機測試服務，不呼叫
即時課程的啟動爬蟲，並將首頁即時 API 以固定資料替代；截圖預設寫至
`/tmp/opencode/nutc-history-explore`。其 135 群與 688 筆斷言針對目前快照，快照
更新後須重新核對預期值。

## 程式碼結構

- `backend/app.py`：Flask 路由，只負責把 HTTP 請求轉給 `course_service`。
- `backend/services/course_service.py`：`CourseCacheService` 類別——記憶體快取、背景刷新、從資料庫還原；建構子可注入資料庫與爬蟲工廠（測試用），模組底部的同名函式是預設 instance 的薄包裝。
- `backend/db.py`：`CourseStore` 類別，SQLite 快照與爬取歷史。
- `backend/crawler/`：`crawler.py`（HTTP＋節流）→ `parser.py`（HTML→原始欄位）→ `cleaner.py`（原始欄位→標準化資料），分層讓網站改版時只需改其中一層。
- `frontend/js/`：`api.js`（fetch 入口）、`utils.js`（共用小工具）、`courseView.js`（課程列 HTML）、`filter.js`（篩選邏輯）、`schedule.js`（課表／衝堂）、`storage.js`（localStorage）、`app.js`（狀態與事件接線）。

## 已知限制與設計取捨

- 資料庫只存課程快取，不存使用者的課表/收藏/篩選條件——這些仍然只存在瀏覽器 localStorage，換裝置或清瀏覽器資料就會不見。
- 從資料庫還原快取後，資料就是靜態的：不會自動在背景重新爬取，要等使用者手動按重新整理、切換學期，或伺服器再次重啟才會更新。
- 如果某次爬取「技術上成功但結果是空的」（例如網站當下全部班級都抓取失敗），資料庫會跟記憶體快取一樣直接覆蓋成空結果——這是刻意的選擇，維持兩邊行為一致，而不是防呆。
- 重啟永遠會還原寫死的預設學期（`config.SEMESTER`），即使前一次連線切換過別的學期也不會記住。

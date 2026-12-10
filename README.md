# [WC&DA] 課程規劃網站 專案文件

## 專案簡介

這是一個國立臺中科技大學（NUTC）學生用的選課規劃工具。後端讀取已發布的本地課程快照，前端讓學生篩選課程、排課表、標記收藏，並自動偵測排課衝堂。

使用情境：NUTC 學生在選課期間用來快速篩選課程、排出不衝堂的課表。目前沒有帳號系統——課表、收藏、篩選條件存在瀏覽器的 localStorage，課程資料本身則是從學校網站爬下來，快取在伺服器端供所有使用者共用。

## 本輪 31 學期 Demo 快速啟動

此輪使用**另外建立且已驗證**的展示副本 `data/demo_release/demo-20261210-b/course_cache.db`；不連學校，不改寫三份來源庫或正式庫。若在全新機器上，先依 [從零部署](docs/deployment-from-zero.md) 解壓兩份交付包，不能只取得 Git 程式碼而沒有展示 DB。

```bash
uv sync --locked --python 3.13
uv run --offline --no-sync python -B -m scripts.demo_release \
  --verify-existing data/demo_release/demo-20261210-b
NUTC_HISTORY_REVIEWS= NUTC_COURSE_DB=data/demo_release/demo-20261210-b/course_cache.db \
  uv run --offline --no-sync python -m backend.app
```

開啟 `http://127.0.0.1:5050/`（搜尋與課表）、`/history.html`（31 學期探索）或 `/analysis.html`（指定學期三項分析）。啟動、GET、重整及學期切換都**不會爬取**；手動 HTTP 更新固定拒絕。`uv sync` 首次安裝依賴可能需要套件網路；安裝後上述展示可以離線運作。

如需從三份**已授權且已存在**的來源 SQLite 另建展示副本：

```bash
uv run --offline --no-sync python -B -m scripts.demo_release NEW_UNIQUE_RUN_ID
```

新目錄不能已存在，工具不覆寫、不重複匯入；來源唯讀，完成後需將 `NUTC_COURSE_DB` 改指向該副本。完整校驗、還原與交付方式見部署文件。

### 文件索引

- [從零部署與離線還原](docs/deployment-from-zero.md)
- [從空資料庫逐步收集：範圍、排程與發布邊界](docs/collection-from-empty.md)
- [系統架構、快照資料模型與出版生命週期](docs/system-architecture.md)
- [成果與三項分析可重算統計](docs/results.md)
- [現場 Demo 操作與影片備援](docs/demo-runbook.md)
- [驗收紀錄、命令與證據](docs/acceptance-report.md)
- [逐頁 PPTX 內容與講稿](docs/presentation-outline.md)
- [報告素材、重產與交付包索引](docs/report-assets.md)

## 系統架構

```
瀏覽器 --指定學期 GET--> Flask API --唯讀--> 已發布 SQLite 快照
可信管理員 --本機 CLI（需另行批准）--> 學校來源 --> staged 快照 --> 明確發布
```

學期屬於每個頁面與請求，不是伺服器全域狀態。啟動、GET 與切換學期不會爬取；無快取時顯示缺少快取。

## 資料庫設計

主要來源與舊資料庫分開存放，`data/`（包括 SQLite sidecar）不進版控；Demo 另用新展示副本：

| 路徑 | 用途 |
| --- | --- |
| `data/course_cache.db` | 新課程系統：只有 snapshot-v4 |
| `data/courses.db` | 舊資料唯讀封存；992、1021、1142、1151 不供新 API 查詢 |
| `data/history_courses.db` | 舊通識六學期庫；不是本輪預設歷年 Dashboard 的資料來源 |
| `data/demo_release/demo-20261210-b/course_cache.db` | 已驗證 31 期展示副本；僅副本中的 publication 供本機 Demo 使用 |

新庫的 `cache_jobs`、`cache_observations`、`cache_snapshots`、`cache_offerings`、
`cache_offering_observations`、`cache_publications`、`cache_publication_log`、
`cache_recovery_log` 保存工作、來源、快照與稽核；`cache_schema` 識別結構。
不存在自動 migration：舊課程曾去重，缺少來源 observation，不能冒充已驗證 v4。

**只在目標不存在時明確初始化：**

```bash
uv run --offline --no-sync python -m backend.init_db
```

預設建立 `data/course_cache.db`；可另指定不存在的新路徑。既有檔案一律拒絕，
不覆寫或升級。啟動與 GET 不建庫、不爬取。新庫初始沒有已發布學期：學期清單為空，
指定學期 courses/publication 為 404；未建庫或 schema 不符為 503。

### 本機快照管理與復原

管理 CLI 只供可信管理員，`DB` 必須為已初始化的新庫：

```bash
uv run --offline --no-sync python -m backend.cache_admin --database DB list --semester 1151
uv run --offline --no-sync python -m backend.cache_admin --database DB inspect --semester 1151 --snapshot SNAPSHOT_ID
uv run --offline --no-sync python -m backend.cache_admin --database DB publish --semester 1151 --snapshot SNAPSHOT_ID --expected-version VERSION --actor OPERATOR --reason REASON --confirm
uv run --offline --no-sync python -m backend.cache_admin --database DB rollback --semester 1151 --snapshot PREVIOUS_ID --expected-version VERSION --actor OPERATOR --reason REASON --confirm
uv run --offline --no-sync python -m backend.cache_admin --database DB jobs
uv run --offline --no-sync python -m backend.cache_admin --database DB terminate --job JOB_ID --actor OPERATOR --reason REASON --confirm-worker-stopped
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

### 完整課程多學期批次

**獨立來源身分驗證仍未完成。** 未明確接受此限制時，`batch-execute` 遇到需要
收集的學期，仍會在建立 job 或發出 HTTP 前以 `pending_source_verification` 停止。
操作人可明確接受限制，改用逐頁來源一致性檢查收集；這不是獨立的學期認證。
2026-12-09 的真實來源樣本提供了結構線索，但列表沒有足以獨立證明結果學期的
權威欄位；下拉選單、請求回顯、課程代碼差異或 HTTP 200 都不是身分證明。

一致性模式檢查指定學期／學制的 JS 班級清單、查詢與分頁上下文、表頭、原始列解析、
總數與跨頁累計、重複頁，以及表單初始化和詳細頁連結中有無相矛盾的學期等。
跨班合開允許開課班級不同。任何檢查或收集錯誤均停止整批，不跳過完整性檢查。
報告 `source_identity: unverified`；只有實際完整收集且檢查成功的學期才標記
`source_consistency: passed`，失敗為 `failed`，未執行或跳過為 `not_checked`。
整批若含跳過項目，不能宣稱全部項目的一致性已通過；`failed` 也可能表示 HTTP、
預算或儲存錯誤導致檢查未完成，而非已證實來源矛盾。

#### 有限來源探測

`backend.source_probe` 只規劃或抽查來源身分證據，不執行完整課程收集、不開啟
SQLite，也不發布快照。以下 preflight 完全離線，不建立 HTTP session 或鎖檔；
`-B` 避免 Python 在執行時寫入 bytecode 快取：

```bash
uv run --offline --no-sync python -B -m backend.source_probe --help
uv run --offline --no-sync python -B -m backend.source_probe preflight
```

`execute` 才會連學校，**必須另行取得明確授權後**，確認所有其他收集程序（包含不使用
合作式鎖的程序）已停止，並提供 `--confirm-school-requests` 和
`--confirm-no-other-collectors`。本文件不是執行授權。固定順序為一次
`clsno_list.js`，接著 1151 日間、1151 進修、1142 日間、1142 進修各一個班級首頁；
每個 JS 陣列按合法班級代碼排序選第一個，缺失、重複或結構異常即停止，不換班、
不追分頁。全程一個共享預算，最多 5 次請求，請求開始相隔至少 2 秒，不重試、
不跟隨 redirect；HTTP 錯誤、timeout 或驗證挑戰即停止。沿用批次 transport 的
固定 User-Agent；若被 WAF 阻擋或拖延，不切換身分或繞過限制。

探測沿用同一把非等待合作鎖，其父目錄必須已存在、由執行者擁有且不可由其他人寫入；
無法確認或無法取得鎖時不發請求。鎖不涵蓋其他主機及未遵守鎖協定的爬蟲。
正式批次 allowlist 不包含 `/public/day/course_details.aspx`；第六次詳細頁探測需要
獨立批准與後續實作，本工具不提供該請求。

JSON 報告記錄請求狀態、讀取位元組數、完整讀取 body 的 SHA-256、最小摘錄及限制，
不自動保存完整 HTML、cookies 或敏感 headers；未讀完的 body 沒有完整 hash，錯誤
回應可能只讀取零個 body bytes。`passed` 表示該樣本的預定條件均獲充分證據、
`failed` 表示可信身分證據明確矛盾、`inconclusive` 表示證據不足或未完成；
confidence 不能推翻狀態。`execute` 的退出碼為 0（全部樣本 passed）、1（停止或
failed）、2（完整執行但 inconclusive）；JSON 才是詳細結果，均不解除來源閘門。
目前正式擷取器只報告已知的表單選項、列表表格、課程列的
開課班級、總數與分頁線索，這些都不能單獨證明實際結果學期、查詢班級及部別，
因此目前不能讓真實樣本達到 `passed`。選項、連結及 JS key 可能只反映請求或候選；
開課班級亦不一定等於查詢班級。

#### 選擇性封存原始來源回應

預設不保存 body。只有另獲真實學校請求及原始證據保存授權後，才可在 `execute`
加上 `--capture-dir data/source-probe-captures/<new-name>`；這不是執行授權：

```bash
# 僅示範參數；執行前仍須另行取得上述授權。
uv run --offline --no-sync python -B -m backend.source_probe execute \
  --confirm-school-requests --confirm-no-other-collectors \
  --capture-dir data/source-probe-captures/example
```

`data/source-probe-captures` 必須已存在且由執行者擁有、不可由其他人寫入；
`example` 必須是全新、不存在的單一安全名稱。路徑不接受跳脫或符號連結，
目錄與檔案權限分別為 `0700`、`0600`。建立或安全檢查失敗即停止，不發請求。
封存位於 Git 忽略的 `data/`，不要以強制加入或其他方式將檔案納入 Git。

程式不檢查檔案系統類型、掛載裝置或儲存是否位於本機，報告與 manifest 的
`filesystem` 為 `null`，不代表本機儲存已獲確認。操作人須自行確認整個儲存
堆疊與存取控制符合要求；遠端、分層或暫存儲存的風險不能由程式排除，
`tmpfs` 的資料重新啟動後可能遺失。

每次完整接收、未壓縮且不超過上限的 HTTP 200 body 時，在解碼及挑戰頁檢查前，
保存一次原始 bytes；因此解碼失敗或挑戰頁也可能被封存，但會停止後續請求。
非 200、超限或未完整讀取不會標成完整。依序使用 `01-clsno-list.js`、
`02-1151-day.html`、`03-1151-night.html`、`04-1142-day.html`、
`05-1142-night.html`；不會產生第六個詳細頁檔案。

`manifest.json` 逐筆記錄固定請求、狀態、檔名、實際位元組數及 SHA-256。
寫入 body 後會同步並重新讀取，比對檔案與 transport 的 bytes／hash，
再以暫存檔及原子替換更新 manifest。`capture_status: complete` **只表示封存
完整，不表示 `validation_status: passed`**；probe 本身不改變獨立身分驗證或
預設閘門。封存模式的 stdout 不輸出來源摘錄或
完整 body；不保存 Cookies、認證資訊或 response headers。

失敗、中斷或寫入錯誤時不重抓，先保留目錄，檢查 stdout 的停止原因及
`manifest.json`；可離線對各 `complete` 檔案執行 `sha256sum` 並核對檔案大小
與 manifest。檔案與 manifest 的更新不是跨檔案原子交易：孤兒 body、
不完整檔案或 `.manifest-*.tmp` 不能自行當成成功證據，也不要自動修復或覆寫。
磁碟故障、強制終止及突然斷電可能使最近資料或 manifest 更新遺失。
離線分析時不要連網或執行來源 JavaScript。

即使不保存 headers，**原始 body 仍可能包含個資、token 或其他敏感資料**。
操作者須限制存取、決定保存期限及安全處置；SHA-256 只能檢查一致性，
不能獨立證明來源真實或樣本具有普遍性。

2026-12-09 的原始列表與 JS 封存可供離線結構分析，但不能建立獨立來源身分證明；
樣本不代表其他班級、分頁或學期，更不代表已獲批次收集授權。接受限制的一致性模式
不需要更多 probe；實際收集及目標 DB 寫入仍須另行取得授權。

`--database` 是共用參數，必須放在子命令**之前**。以下預算只是參數格式範例，
不是建議的實際請求上限：

```bash
# 完全離線：不開 SQLite、不建立 HTTP session 或鎖檔、不連網。
uv run --offline --no-sync python -m backend.cache_admin --database TARGET_DB \
  batch-preflight --semesters 1121 1122 1131 --max-requests 1000

# 真實收集：須另行獲得學校請求及目標資料庫寫入授權，並接受身分驗證限制。
uv run --offline --no-sync python -m backend.cache_admin --database TARGET_DB \
  batch-execute --semesters 1121 1122 1131 --max-requests 1000 \
  --confirm-school-requests --accept-source-identity-limitations
```

Preflight 只檢查輸入並列出順序和限制；它**不驗證**資料庫是否存在、schema、
已成功學期或學校來源。Execute 不建庫、不覆寫，僅使用操作人明確準備的獨立
snapshot-v4 目標 DB。批次入口拒絕 `data/courses.db`、`data/history_courses.db`、
`data/course_cache.db`、`data/crawl_trials/1151-3YnmChAt/course_cache.db` 與
`data/demo_trials/1151-Y0waLzkm/course_cache.db`，並檢查既有符號連結及硬連結別名。
原始 1151 staged DB 不會自動複製、修改或與新 DB 合併；因此新 DB 裡沒有該快照時，
不會因另一個 DB 有 1151 就自動跳過。

#### 讀取逾時後繼續其他學期

`batch-schedule` 逐學期呼叫既有批次流程，必須同時確認學校請求與接受來源身分限制，
並指定每學期（最多 600）及全輪的請求預算。每個 `batch-<semester>.json` 在請求前
獨佔建立於既有的 `--report-dir`，不覆寫任何報告；若建立或寫入失敗即停止。
單一已記錄的 `read_timeout` 保留失敗 job 和部分 observations，等待至少 60 秒後
可進入下一學期；連續兩次讀取逾時即停止，成功收集會重置計數。既有成功快照會
跳過而不重抓，也不會重置逾時計數。其他 HTTP 錯誤、驗證挑戰、來源不一致、
資料庫錯誤及無法確認的狀態均立即停止；每次 HTTP 仍不重試。
學期間至少間隔 2 秒，總預算不足一個完整學期的上限時，以剩餘預算為該學期上限。
任一學期失敗時，即使後續學期成功，整輪退出碼仍為非零；stdout 的摘要與逐學期報告
應一併檢查。無法確定已發請求數時，摘要的總數與剩餘預算為 `null`，不可自動續跑。

例如未來另獲授權後從 1121 開始，排除已失敗的 1131、1122（以下不是執行授權）：

```bash
uv run --offline --no-sync python -B -m backend.cache_admin \
  --database data/batch_trials/history-backfill-1001-1141/course_cache.db \
  batch-schedule --semesters 1121 1112 1111 1102 1101 1092 1091 \
  1082 1081 1072 1071 1062 1061 1052 1051 1042 1041 1032 1031 \
  1022 1021 1012 1011 1002 1001 \
  --max-requests-per-semester 600 --max-total-requests 15000 \
  --report-dir data/batch_trials/history-backfill-1001-1141 \
  --confirm-school-requests --accept-source-identity-limitations
```

整批只使用一個 worker、共享請求預算與 monotonic 限速器，相鄰請求開始至少間隔
2 秒。僅允許學校 HTTPS 的班級 JS 與日間／進修課程列表路徑，驗證 query；
不重試、不跟隨 redirect、不採用環境 proxy／認證；連線及讀取均有 timeout，
每個回應 body 串流限制 4 MiB，拒絕壓縮回應。HTTP 錯誤、驗證挑戰、預算耗盡、
來源格式或資料庫錯誤均停止整批，不繞過限制。每次重新執行都需新的確認與預算。

同機上，批次和受支援的單學期 `update` / `start_update` 共用非等待鎖
`/tmp/opencode/nutc-course-selection-collector.lock`；其父目錄必須已存在且可信任。
鎖從批次開始持有到結束，單學期背景 worker 直到執行完才釋放；鎖檔存在不代表鎖正被
持有。此保證只涵蓋**同一可見鎖路徑、遵守相同鎖協定的受控程序**，不涵蓋不同主機、
容器、不同鎖路徑或舊版／其他爬蟲。執行期間不得刪除或替換鎖檔，也不得替換目標 DB
或其路徑；各次連線會重新檢查目標與 inode，但不作對抗惡意並行路徑替換的保證。
執行前仍須由操作人確認其他 worker 已停止。

對每個學期，執行時先完整檢查目標 DB 中所有成功 snapshot 的 job、observations、
offerings 與關聯；已有可驗證的 staged 或 published snapshot 即跳過、不建立 job、
不發該學期請求。損壞則停止，絕不悄悄重抓或修復。這是資料庫一致性檢查，不能
追溯證明舊快照的來源學期。收集成功只建立 staged snapshot，保留先前成功的其他
學期，不自動 publish／rollback。操作人應用 `list` / `inspect` 檢視來源與品質，
再另行批准並透過既有 `publish` 命令發布。

JSON 報告區分每學期 `succeeded`、`skipped`、`failed`、`not_started`，包含 job、
snapshot、時間、請求／班級／頁面／observation 與品質數；無法得知的數值為 `null`。
Observation 是來源列，不等同已確認的不同課程。異常停止、強制終止或 DB I/O
故障可能留下 running job 及遺失記憶體資料：先確認原 worker 在所有節點上真的停止，
再依上節 `jobs` / `terminate` 的人工稽核流程處理；不要只憑時間自動解鎖或續抓。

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

## 舊通識歷史資料（獨立 CLI；不作為本輪 31 學期 Demo）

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

## 舊通識歷史分析 CLI（不作為網站預設歷年資料）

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

### 歷年課程 Dashboard（本輪以已發布的 snapshot-v4 為預設）

從首頁點選「歷年分析」，或開啟 `/history.html`。總覽與搜尋、探索及詳情以目前已發布
的 snapshot-v4 學期範圍為準；本輪展示副本有 31 期。缺少快照不視為零開課，同名紀錄群也不代表
已確認是相同課程。頁面不讀寫課表、收藏或篩選的 localStorage。

「探索課程」預設列出全部有名稱的來源紀錄群，支援關鍵字、學期、日間／進修、
領域、教師、學分、最低開課學期數和母課程配對狀態；不同欄位由同一筆 offering
同時符合，同欄多選為「或」。關鍵字比對課名、教師或當期開課代碼，代碼不作跨學期
身分識別。先對當前已發布學期配對，再篩選及按課名分組；命中摘要與完整歷史摘要分開。
開課學期數以篩選後不同學期計算，同一學期的多筆開課只算一次。

歷史 GET API 使用既有唯讀分析函式，不會觸發蒐集：

- `/api/history/summary`：當前已發布學期的 coverage、來源列、學制／領域分布及狀態摘要。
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
這些 API 不接受資料庫、快照鍵或 review 路徑作為請求參數。網站預設以已發布的
snapshot-v4 範圍完成唯讀交易及配對；不同請求之間若資料變更，以 `data_version`
檢查防止繼續使用舊頁。獨立舊通識 CLI 保留其六學期 `current` 模式，兩者不混算。

預設不載入人工確認資料。若已有可信任的 review JSON，可在啟動伺服器時設定
`NUTC_HISTORY_REVIEWS`，依作業系統路徑分隔符列出檔案（Linux 為冒號）：

```bash
NUTC_HISTORY_REVIEWS="review-one.json:review-two.json" uv run python -m backend.app
```

也可在伺服器程式中以 `app.config["HISTORY_REVIEW_PATHS"]` 設定路徑清單。
僅應指定可信任的本機檔案；review 不可透過瀏覽器上傳或指定。檔案無效、規則版本
不符或指紋過期時，歷史 API 會回報錯誤，不會悄悄忽略確認資料。Dashboard 不提供
人工審核介面。啟動網站不會觸發即時爬取；如果沒有已發布的快照會回報缺少資料。

舊 `tests/browser/history_explore.py` 針對六學期通識 fixture／舊庫，不能替代正式展示
驗收。對本輪真實展示 DB 與網站請使用：

```bash
uv run --offline --no-sync python tests/browser/real_data_acceptance.py \
  --db data/demo_release/demo-20261210-b/course_cache.db
```

正式錄製需 Playwright Chromium 及 ffmpeg 預先安裝，詳見驗收與素材文件。

## 程式碼結構

- `backend/app.py`：Flask 路由，只負責把 HTTP 請求轉給 `course_service`。
- `backend/services/course_service.py`：`CourseCacheService` 類別，指定學期讀取已發布快照；收集只能透過另行批准的本機管理流程，網站啟動不爬取。建構子可注入資料庫與爬蟲工廠作測試。
- `backend/db.py`：`CourseStore` 類別，SQLite snapshot-v4／來源 observations／publication 與管理稽核；網站 GET 唯讀。
- `backend/history_reader.py`、`history_matching.py`、`history_analysis.py`：預設唯讀已發布學期、保守配對與歷年分析；舊六學期通識 CLI 為獨立模式。
- `backend/crawler/`：`crawler.py`（HTTP＋節流）→ `parser.py`（HTML→原始欄位）→ `cleaner.py`（原始欄位→標準化資料），分層讓網站改版時只需改其中一層。
- `frontend/js/`：`api.js`（fetch 入口）、`utils.js`（共用小工具）、`courseView.js`（課程列 HTML）、`filter.js`（篩選邏輯）、`schedule.js`（課表／衝堂）、`storage.js`（localStorage）、`app.js`（狀態與事件接線）。

## 已知限制與設計取捨

- 資料庫只存課程快取，不存使用者的課表/收藏/篩選條件——這些仍然只存在瀏覽器 localStorage，換裝置或清瀏覽器資料就會不見。
- 展示資料是靜態的已發布快照；重整、切換學期或重啟不會替資料更新。收集只在另外批准的管理端入口操作，成功收集先 staged、再經明確驗證及 publish；失敗或空資料不覆寫既有已發布快照。
- 課表與收藏依學期及快照 id 在瀏覽器中隔離；無參數舊課程 API 仍使用 `config.SEMESTER`，前端學期選擇與伺服器全域狀態無關。

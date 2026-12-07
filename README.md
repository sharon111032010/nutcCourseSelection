# [WC&DA] 課程規劃網站 專案文件

## 專案簡介

這是一個國立臺中科技大學（NUTC）學生用的選課規劃工具。後端即時爬取學校公開選課網站的課程資料，前端讓學生篩選課程、排課表、標記收藏，並自動偵測排課衝堂。

使用情境：NUTC 學生在選課期間用來快速篩選課程、排出不衝堂的課表。目前沒有帳號系統——課表、收藏、篩選條件存在瀏覽器的 localStorage，課程資料本身則是從學校網站爬下來，快取在伺服器端供所有使用者共用。

## 系統架構

```
瀏覽器前端 --HTTP請求--> Flask API --讀寫狀態--> 記憶體課程快取
                                                  |
                                   +--------------+--------------+
                                   |                             |
                                觸發／回填                     還原／寫入
                                   |                             |
                                   v                             v
                               背景爬蟲                     SQLite 資料庫
                                   |
                              即時爬取 HTTP 請求
                                   |
                                   v
                              學校選課網站
```

記憶體課程快取（`course_service`）是系統核心：Flask API 讀寫它來回應前端請求；它觸發背景爬蟲即時爬取學校選課網站；每次爬取成功也會寫入 SQLite 資料庫，伺服器重啟時可以從資料庫還原上次的快取。

## 資料庫設計

2026-10 新加入：課程快取改用 SQLite 持久化（`backend/db.py`，`CourseStore` 類別），檔案位於 `data/courses.db`，不進版控（`.gitignore` 挡掉整個 `data/`）。

| 資料表 | 用途 | 覆蓋策略 |
| --- | --- | --- |
| `courses(semester, course_id, data)` | 存每個學期「最新一次」爬到的課程資料，`data` 是整個課程 dict 的 JSON | 每次爬取成功就整批覆蓋該學期的資料 |
| `crawl_runs(id, semester, status, count, duplicate_skipped, parse_error_count, error, finished_at)` | 每一次爬取嘗試的歷史記錄（成功或失敗都會留一筆） | 永久保留，只新增不刪除，供之後跨學期比較、分析用 |

重啟伺服器時，`course_service.startup()` 會先嘗試從資料庫還原目前學期的最新快取，有的話馬上用，不用重新爬取；只有在完全沒存過任何資料時才會即時爬取一次。

## API 端點

| 路由 | 方法 | 用途 |
| --- | --- | --- |
| `/` | GET | 回傳前端首頁 |
| `/api/courses` | GET | 回傳目前快取的完整課程清單 |
| `/api/status` | GET | 回傳目前快取狀態（empty / loading / ready / error）、更新時間、課程數等 |
| `/api/refresh` | POST | 手動觸發重新爬取目前學期 |
| `/api/semesters` | GET | 回傳學期下拉選單選項 |
| `/api/semester` | POST | 切換到另一個學期並開始爬取 |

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

- 第一次執行會建立 `data/courses.db`，可用 `sqlite3 data/courses.db ".tables"` 確認 `courses` 與 `crawl_runs` 兩張表都存在。
- 重啟伺服器後呼叫 `curl localhost:5050/api/status`，應該馬上拿到上次的快取結果（`updated_at` 不會變），不用等重新爬取。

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

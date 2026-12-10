# 從零部署與離線展示重現（Linux 實測）

本文件的主要路徑是**本機課堂展示**：不需學校網路，不從學校重新收集資料，也不需要另設帳號服務。程式與展示資料分成兩包；從交付資料包復原時不需要原開發機的三份來源庫。此文件不授權收集或對外發布網站。

## 交付包與環境

取得 `nutc-site.tar.gz`、`nutc-demo-data.tar.gz`、`SHA256SUMS`（見 [素材與包索引](report-assets.md)），放在同一個新目錄，例如 `~/nutc-delivery/`。展示 DB 的快照 id、來源與目的 job 映射、逐學期筆數及 DB hash 在資料包內 `data/demo_release/demo-20261210-b/manifest.json`；原始來源庫及舊展示庫不在交付包中。

本輪主要驗證環境：Fedora Linux 45（核心 `7.3.8-300.fc45.x86_64`）、Python `3.13.12`（全新 uv 虛擬環境；原開發樹曾用 3.15.2）、uv `0.13.10`、Node `v22.23.1`、ffmpeg `9.0.3`、`rsvg-convert 2.63.4`；Python 請使用 `uv` 建立並執行專案虛擬環境。Node 僅供前端測試、Playwright/Chromium 僅供重錄和 E2E 測試；單純打開已部署網站不需要 Node 或 ffmpeg。錄製／圖表可選用 `ffmpeg`、`ffprobe`、`rsvg-convert` 與 Chromium；已封裝的網站靜態 HTML/CSS/JS 不載 CDN。

**首次安裝**可能需連套件來源下載 uv、Python 或鎖定 Python 依賴、Playwright 瀏覽器與選用 WSGI 工具；不是學校連線。安裝完成後，展示網站的資料及 JS/CSS 均可不連外運作；不可把資料取得當下的人數誤稱即時。

這次**新虛擬環境實測**的 Fedora 45 主機已有 uv、git、Node、ffmpeg 及 rsvg-convert；未假稱重新驗證過主機層的套件安裝。若是全新 Fedora 45 主機，先由系統管理員透過可信任套件來源安裝 `uv`、`git`（網站必備），以及 `nodejs`、`ffmpeg`、`librsvg2-tools`（測試／重錄圖表選用），例如以 `sudo dnf install uv git nodejs ffmpeg librsvg2-tools` 配置後執行 `uv --version; node --version; ffmpeg -version; rsvg-convert --version` 核對實際版本；套件來源與版本可能因主機不同而異，這一行是**未在全新 OS 上重跑的主機前置步驟**。再用 `uv python install 3.13.12`（首次可能下載）取得本輪實測的 Python，之後以下從新 `.venv` 開始的指令已實跑。只需啟動網站時可省略 Node／ffmpeg／rsvg-convert。

## 取得、驗證、安裝

在交付包所在目錄執行：

```bash
sha256sum -c SHA256SUMS
mkdir nutc-course-demo
tar -xzf nutc-site.tar.gz -C nutc-course-demo
tar -xzf nutc-demo-data.tar.gz -C nutc-course-demo
cd nutc-course-demo

# 此處才取得所需的鎖定套件；使用全新的 .venv，不修改 uv.lock。
uv sync --locked --python 3.13
uv run --offline --no-sync python -B -m scripts.demo_release \
  --verify-existing data/demo_release/demo-20261210-b
```

最後一行應輸出 `{"snapshot_count": 31, "observation_count": 121964, ...}`，DB SHA-256 為 `78f34028a3ed13b66cbcc48eb6ebfba258ab4d2ae0e781d4bf8ad019670c5306`；若不同，**不要啟動**，重新檢查來源包、解壓路徑與 manifest。不可把現有 SQLite 以重新執行初始化或收集器取代。第一次建置之後可用 `uv run --offline --no-sync` 避免套件解析連網。

## 啟動本機展示與驗證

在解壓後的專案根目錄：

```bash
NUTC_HISTORY_REVIEWS= NUTC_COURSE_DB=data/demo_release/demo-20261210-b/course_cache.db \
  uv run --offline --no-sync python -m backend.app
```

此為**本機互動展示用的 Flask 開發伺服器**，預設只綁定 `127.0.0.1:5050`，前景執行，按 `Ctrl+C` 停止。必要設定範例見 [demo.env.example](demo.env.example)；本文件用命令前綴環境變數示範，避免依賴 shell 中隱藏設定。由環境變數明確指定新展示副本；也可設為已驗證資料包的絕對路徑，**不要省略該設定**以免讀到其他資料庫。為避免殘留舊資料來源，不要在同一個 process 設定 `HISTORY_DB_PATH` 或人工 review 設定指向舊通識庫。`NUTC_COURSE_DB` 是伺服器可信設定，不由網頁查詢參數決定。

網站網址：

- 首頁：`http://127.0.0.1:5050/`
- 歷年探索：`http://127.0.0.1:5050/history.html`
- 本學期分析：`http://127.0.0.1:5050/analysis.html`
- 已發布學期：`http://127.0.0.1:5050/api/semesters`
- 真實課程：`http://127.0.0.1:5050/api/courses?semester=1151`
- 歷年總覽：`http://127.0.0.1:5050/api/history/summary`

首次請求 31 學期歷年資料需在記憶體計算跨學期候選；這不會向學校發請求。瀏覽器的課表與收藏存在自身 localStorage，不會寫到 DB；換瀏覽器或設定檔不會同步。

## 長期服務：與本機展示的差別

Flask 開發伺服器不是正式長期對外部署方案；若有**另行批准的**長期服務需求，可在新環境中使用 WSGI 伺服器，本輪只驗證 localhost：

```bash
# 首次安裝：額外工具不改 pyproject.toml／uv.lock。
uv pip install --python .venv gunicorn==23.0.0
NUTC_HISTORY_REVIEWS= NUTC_COURSE_DB=data/demo_release/demo-20261210-b/course_cache.db \
  uv run --offline --no-sync gunicorn --workers 1 --bind 127.0.0.1:5051 backend.app:app
```

檢查 `http://127.0.0.1:5051/api/semesters` 及 `.../api/history/summary`，按 `Ctrl+C` 停止。只在本機使用；對外可用的反向代理、TLS、資源使用配額、資料來源授權、檔案權限、訪問控制與備份策略仍需另行規劃／批准。31 學期歷年快取在每個 worker 的記憶體中，資源有限時先用一個 worker，**不要把多 worker 當免費效能改善**。以此方式啟動不執行 `backend.app` 的 `__main__` 分支，但其 startup 本來就不應觸發學校連線。

## 停止、重啟、更新與回復

- 停止：對前景服務按 `Ctrl+C`；重啟以同一 `NUTC_COURSE_DB=... uv run --offline --no-sync ...` 命令。若 5050 已占用，先辨明占用者，切勿任意終止非本程式。
- 更新展示：離線備妥並驗證新**獨立**展示包，將 `NUTC_COURSE_DB` 指到新 `course_cache.db`，停止舊程序並啟新程序；不要覆寫原目錄或對學校發 HTTP。不修改舊來源庫／原版 publication。
- 回復：停止服務，讓 `NUTC_COURSE_DB` 指回先前**仍在且 hash 通過**的展示包，重新啟動；不同快照的 localStorage 課表身分不混用。
- 備份：保存兩包、SHA256SUMS、展示 manifest 與原始收集資料的獨立受控備份。不要把大型 DB 強制納入 Git；CSV／截圖不取代完整資料包或來源紀錄。

## 常見問題與重錄工具

- `history_db_missing`／`cache_unavailable`：檢查啟動目錄、`NUTC_COURSE_DB` 及 `--verify-existing`；不要呼叫網頁更新。未發布的 staged 快照不可當成零資料。
- 5050 埠已占用：先停止自己啟動的舊服務；長期服務測試示例使用 5051。首次歷年總覽可耗數秒且需要較多 RAM，請等待載入而非重複刷新。
- 錄製工具可另外安裝：`uv pip install --python .venv playwright`，`uv run --no-sync python -m playwright install chromium`（首次下載），再使用 [驗收文件](acceptance-report.md) 的真實 DB 腳本。這些額外依賴不會偷偷加入站點 runtime 鎖檔；離線重錄前須先有已安裝瀏覽器與 ffmpeg。
- 圖表重產：`uv run --offline --no-sync python -m report_tools.export_results data/demo_release/demo-20261210-b/course_cache.db NEW_OUTPUT_DIR 1151`，需要 `rsvg-convert`；輸出目錄必須不存在。Mermaid 圖原始碼於 `docs/diagrams/*.mmd`，網站執行不需要渲染器。

"""Manual Playwright regression against the existing read-only history DB.

Run with the project's dependencies and Playwright available. This intentionally
does not invoke course_service.startup() and intercepts live-course endpoints.
"""
import hashlib
import os
import sys
import threading
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.app import app  # noqa: E402
from backend.services import course_service  # noqa: E402


def main():
    db = Path(app.config["HISTORY_DB_PATH"])
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    output = Path(os.environ.get("HISTORY_SCREENSHOT_DIR", "/tmp/opencode/nutc-history-explore"))
    output.mkdir(parents=True, exist_ok=True)
    course_service.refresh_async = lambda *a, **k: (_ for _ in ()).throw(AssertionError("爬蟲不可啟動"))
    course_service.get_semester_options = lambda: (_ for _ in ()).throw(AssertionError("不可連接學校"))
    server = make_server("127.0.0.1", 0, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    errors, blocked, failures = [], [], {"next_explore": ""}
    course = {
        "course_id": "T1", "course_name": "測試課程", "class_name": "測試班",
        "teacher": "測試教師", "type": "選", "credits": 2, "students": 10, "capacity_max": 40,
        "category": None, "pe_activity": None, "merged_note": None, "remark": None,
        "year_long": False, "english_taught": False, "open_for_other_departments": False,
        "division": "day", "group": "---", "program": {"track": None, "grade": None},
        "parsed": {"sessions": [{"day": 2, "periods": [3, 4], "classroom": "A"}],
                   "parse_error": False, "no_schedule": False},
        "raw": {"time": "星期二第3-4節", "subject_html": "測試課程"},
    }

    def route_request(route):
        url = urlparse(route.request.url)
        if f"{url.scheme}://{url.netloc}" != base:
            blocked.append(route.request.url)
            route.abort()
        elif url.path == "/api/history/explore" and failures["next_explore"]:
            failure = failures["next_explore"]
            failures["next_explore"] = ""
            if failure == "changed":
                route.fulfill(status=409, json={"error": {"code": "history_changed",
                                                          "message": "歷史資料已更新，請重新載入結果"}})
            else:
                route.fulfill(status=503, json={"error": {"code": "test", "message": "測試載入失敗"}})
        elif url.path == "/api/semesters":
            route.fulfill(json={"current": "1151", "options": [{"value": "1151", "label": "115(上)"}]})
        elif url.path == "/api/status":
            route.fulfill(json={"status": "ready", "semester": "1151", "updated_at": None, "count": 1})
        elif url.path == "/api/courses":
            route.fulfill(json={"status": "ready", "semester": "1151", "courses": [course], "count": 1})
        elif url.path.startswith("/api/") and not url.path.startswith("/api/history/"):
            blocked.append(url.path)
            route.abort()
        else:
            route.continue_()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for label, viewport in (("desktop", {"width": 1440, "height": 900}),
                                    ("mobile", {"width": 390, "height": 844})):
                context = browser.new_context(viewport=viewport)
                page = context.new_page()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.route("**/*", route_request)
                assert page.goto(base + "/history.html").status == 200
                expect(page.locator("#history-results")).to_contain_text("符合 135 個名稱群、688 筆")
                expect(page.locator("#overview-panel")).to_be_hidden()
                expect(page.locator("#history-pagination")).to_contain_text("第 1 / 7 頁")
                page.screenshot(path=str(output / f"{label}-explore.png"), full_page=True)
                all_names = []
                for number in range(1, 8):
                    expect(page.locator("#history-pagination")).to_contain_text(f"第 {number} / 7 頁")
                    all_names.extend(page.locator("#history-results button[data-result-index]").all_text_contents())
                    if number < 7:
                        page.get_by_role("button", name="下一頁").click()
                assert len(all_names) == len(set(all_names)) == 135

                page.get_by_role("button", name="清除全部").click()
                expect(page.locator("#history-pagination")).to_contain_text("第 1 / 7 頁")
                page.locator(".history-filter-details summary").click()
                semester = page.locator('input[name="semester"][value="1121"]')
                semester.focus()
                page.keyboard.press("Space")
                expect(page.locator("#history-selected")).to_contain_text("學期：1121")
                page.locator('input[name="division"][value="day"]').check()
                expect(page.locator("#history-selected")).to_contain_text("學制：日間部")
                expect(page.locator("#history-pagination")).to_contain_text("第 1 / 5 頁")
                page.get_by_role("button", name="下一頁").click()
                expect(page.locator("#history-pagination")).to_contain_text("第 2 / 5 頁")
                selected = page.locator("#history-results button[data-result-index]").first
                selected.scroll_into_view_if_needed()
                y_before = page.evaluate("window.scrollY")
                selected.click()
                expect(page.locator("#history-detail")).to_contain_text("同名來源紀錄群")
                expect(page.locator("#history-explore-list")).to_be_hidden()
                page.screenshot(path=str(output / f"{label}-detail.png"))
                page.get_by_role("button", name="返回搜尋結果").click()
                expect(page.locator("#history-pagination")).to_contain_text("第 2 / 5 頁")
                assert page.locator('input[name="semester"][value="1121"]').is_checked()
                assert page.locator('input[name="division"][value="day"]').is_checked()
                assert abs(page.evaluate("window.scrollY") - y_before) <= 3
                page.get_by_role("button", name="統計總覽").focus()
                page.keyboard.press("Enter")
                expect(page.locator("#history-overview")).to_contain_text("688")
                page.get_by_role("button", name="探索課程").click()
                expect(page.locator("#history-pagination")).to_contain_text("第 2 / 5 頁")
                page.get_by_role("button", name="清除全部").click()
                expect(page.locator("#history-results")).to_contain_text("符合 135 個名稱群")

                failures["next_explore"] = "changed"
                page.get_by_role("button", name="下一頁").click()
                expect(page.locator("#history-results")).to_contain_text("歷史資料已更新")
                page.get_by_role("button", name="重新載入結果").click()
                expect(page.locator("#history-pagination")).to_contain_text("第 1 / 7 頁")
                page.locator("#history-query").fill("完全不存在的課名")
                page.locator('#history-search-form button[type="submit"]').first.click()
                expect(page.locator("#history-results")).to_contain_text("沒有符合")
                failures["next_explore"] = "unavailable"
                page.locator("#history-query").fill("心理學與自我成長")
                page.locator('#history-search-form button[type="submit"]').first.click()
                expect(page.locator("#history-results")).to_contain_text("測試載入失敗")
                page.get_by_role("button", name="重新載入結果").click()
                expect(page.locator("#history-results")).to_contain_text("心理學與自我成長")
                page.get_by_role("button", name="心理學與自我成長").click()
                expect(page.locator("#history-detail")).to_contain_text("推定相同，尚未確認")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

                page.evaluate("""() => {
                    localStorage.setItem('nutc.schedule.v1', JSON.stringify(['T1']));
                    localStorage.setItem('nutc.favorites.v1', JSON.stringify(['T1']));
                }""")
                saved = page.evaluate("""() => [localStorage.getItem('nutc.schedule.v1'),
                                               localStorage.getItem('nutc.favorites.v1')]""")
                page.reload()
                expect(page.locator("#history-results")).to_contain_text("符合 135 個名稱群")
                assert page.evaluate("""() => [localStorage.getItem('nutc.schedule.v1'),
                                               localStorage.getItem('nutc.favorites.v1')]""") == saved
                page.get_by_role("link", name="返回課程規劃").click()
                expect(page.locator("#legacy-course-notice")).to_be_visible()
                expect(page.locator("#schedule-container")).not_to_contain_text("測試課程")
                page.get_by_role("button", name="我的收藏").click()
                expect(page.locator("#course-table-body")).not_to_contain_text("測試課程")
                page.get_by_role("button", name="搜尋結果").click()
                page.locator("#keyword-input").fill("測試課程")
                row = page.locator("#course-table-body tr").filter(has_text="測試課程")
                row.locator('[data-action="toggle-schedule"]').click()
                row.locator('[data-action="toggle-favorite"]').click()
                expect(page.locator("#schedule-container")).to_contain_text("測試課程")
                page.get_by_role("button", name="我的收藏").click()
                expect(page.locator("#course-table-body")).to_contain_text("測試課程")
                assert page.evaluate("""() => {
                    const id = JSON.stringify(['1151', 'day', 'T1']);
                    return ['schedule', 'favorites'].every(kind =>
                        localStorage.getItem(`nutc.${kind}.v3.${encodeURIComponent(id)}`) === '1');
                }""")
                assert page.evaluate("""() => [localStorage.getItem('nutc.schedule.v1'),
                                               localStorage.getItem('nutc.favorites.v1')]""") == saved
                print(f"{label}: 135 群翻頁、組合篩選、詳情返回、錯誤重試與原頁面檢查通過")
                context.close()
            browser.close()
        assert not errors, errors
        assert not blocked, blocked
    finally:
        server.shutdown()
        thread.join(timeout=5)
        after = hashlib.sha256(db.read_bytes()).hexdigest()
        assert before == after, "來源歷史資料庫已變動"
    print("來源資料庫 SHA-256 前後相同：", before)
    print("截圖：", output)


if __name__ == "__main__":
    main()

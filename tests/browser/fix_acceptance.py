"""Playwright FIX-01–05 acceptance with in-memory fixtures and no live network.

Run: uv run --with playwright python tests/browser/fix_acceptance.py
The history routes run the real analysis against synthetic in-memory rows;
course APIs and static responses are fulfilled by the browser route handler.
No server, crawler, source database, or persistent browser profile is used.
"""
import json
import mimetypes
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = (ROOT / "frontend").resolve()
sys.path.insert(0, str(ROOT))

import backend.app as history_app  # noqa: E402
from backend.history_matching import match  # noqa: E402
from backend.history_reader import DEFAULT_SEMESTERS  # noqa: E402

BASE = "http://nutc.test"
VERSION = "a" * 64
HOSTILE = '班級" autofocus onfocus="window.__injected=1"><img src=x onerror="window.__injected=1">'


def course(code, name, division, day, class_name="測試班"):
    return {
        "course_id": code, "course_name": name, "class_name": class_name,
        "division": division, "teacher": "測試教師", "type": "選", "credits": 2,
        "students": 10, "capacity_max": 40, "category": "人文",
        "pe_activity": None, "merged_note": None, "remark": None, "year_long": False,
        "english_taught": False, "open_for_other_departments": False, "group": "---",
        "program": {"track": None, "grade": None},
        "parsed": {"sessions": [{"day": day, "periods": [1], "classroom": "A"}],
                   "parse_error": False, "no_schedule": False},
        "raw": {"time": "測試時間", "subject_html": name},
    }


def history_fixture():
    rows = []
    for semester, code, name, division in [
        ("1121", "H1", "心理學", "day"),
        ("1122", "H2", "心理學", "night"),
        ("1121", "H3", "單期課", "day"),
    ]:
        rows.append({
            "semester": semester, "snapshot_key": "current", "course_id": code,
            "clean": course(code, name, division, 1), "raw": {},
            "classes": [{"division": division, "code": "C", "name": "測試班"}],
            "fetched_at": "test", "source_url": None,
            "validation_status": "verified", "parse_status": "ok",
        })
    coverage = []
    for semester in DEFAULT_SEMESTERS:
        count = sum(row["semester"] == semester for row in rows)
        coverage.append({"semester": semester, "snapshot_key": "current",
                         "state": "present" if count else "missing",
                         "offerings": count if count else None})
    data = {"coverage": coverage, "offerings": rows}
    annotated = match(rows)
    return data, annotated


def row(page, name):
    return page.locator("#course-table-body tr").filter(has_text=name)


def button(page, name, action):
    return row(page, name).locator(f'[data-action="{action}"]')


def no_overflow(page, label):
    dimensions = page.evaluate("""() => ({
        width: document.documentElement.scrollWidth, viewport: innerWidth
    })""")
    assert dimensions["width"] <= dimensions["viewport"], (label, dimensions)


def run_viewport(browser, label, viewport):
    semester = {"current": "1121"}
    courses = {
        "1121": [course("A", "日間甲", "day", 1),
                 course("A", "進修甲", "night", 2),
                 course("B", "日間乙", "day", 3, HOSTILE)],
        "1122": [course("A", "下學期甲", "day", 1)],
    }
    errors, blocked, detail_urls = [], [], []
    fail_detail = {"next": False}
    data, annotated = history_fixture()
    previous = history_app._history_data

    def fake_history(*, with_version=False):
        result = (data, annotated, False)
        return (*result, VERSION) if with_version else result

    history_app._history_data = fake_history
    client = history_app.app.test_client()
    context = browser.new_context(viewport=viewport, service_workers="block")

    def handle(route):
        request = route.request
        url = urlparse(request.url)
        path = url.path
        if f"{url.scheme}://{url.netloc}" != BASE:
            blocked.append(request.url)
            route.abort()
        elif path in ("/api/history/summary", "/api/history/explore", "/api/history/course") and request.method == "GET":
            if path == "/api/history/course":
                detail_urls.append(parse_qs(url.query))
                if fail_detail["next"]:
                    fail_detail["next"] = False
                    route.fulfill(status=409, json={"error": {"code": "history_changed",
                                  "message": "歷史資料已更新，請重新載入結果"}})
                    return
            response = client.get(path + ("?" + url.query if url.query else ""))
            route.fulfill(status=response.status_code, content_type="application/json",
                          body=response.get_data(as_text=True))
        elif path == "/api/semesters" and request.method == "GET":
            route.fulfill(json={"current": semester["current"], "options": [
                {"value": "1121", "label": "1121"}, {"value": "1122", "label": "1122"}]})
        elif path in ("/api/status", "/api/courses") and request.method == "GET":
            current = semester["current"]
            result = {"status": "ready", "semester": current, "updated_at": None,
                      "count": len(courses[current])}
            if path == "/api/courses":
                result["courses"] = courses[current]
            route.fulfill(json=result)
        elif path == "/api/semester" and request.method == "POST":
            current = json.loads(request.post_data)["semester"]
            if current not in courses:
                blocked.append(f"invalid semester: {current}")
                route.abort()
                return
            semester["current"] = current
            route.fulfill(json={"started": True})
        elif request.method == "GET" and not path.startswith("/api/"):
            target = (FRONTEND / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
            if not target.is_relative_to(FRONTEND) or not target.is_file():
                blocked.append(request.url)
                route.abort()
                return
            route.fulfill(path=str(target), content_type=mimetypes.guess_type(target)[0])
        else:
            blocked.append(f"{request.method} {request.url}")
            route.abort()

    context.route("**/*", handle)
    try:
        a = context.new_page()
        b = context.new_page()
        for page in (a, b):
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("dialog", lambda dialog: (errors.append("unexpected dialog: " + dialog.message), dialog.dismiss()))

        # Seed only the isolated origin. v2 identifies a course outside this fixture.
        a.goto(BASE + "/history.html")
        a.evaluate("""() => {
            localStorage.setItem('nutc.schedule.v1', '["A"]');
            localStorage.setItem('nutc.favorites.v1', '["A"]');
            const old = JSON.stringify([JSON.stringify(["1122", "night", "old"])]);
            localStorage.setItem('nutc.schedule.v2', old);
            localStorage.setItem('nutc.favorites.v2', old);
        }""")
        old = a.evaluate("""() => Object.fromEntries(
            ['nutc.schedule.v1', 'nutc.favorites.v1', 'nutc.schedule.v2', 'nutc.favorites.v2']
                .map(k => [k, localStorage.getItem(k)]))""")
        a.goto(BASE + "/")
        b.goto(BASE + "/")
        for page in (a, b):
            page.get_by_role("button", name="選修").click()
            expect(row(page, "日間甲")).to_be_visible()
            expect(page.locator("#legacy-course-notice")).to_be_visible()
            expect(button(page, "日間甲", "toggle-schedule")).to_have_attribute("data-selected", "true")
            expect(button(page, "日間甲", "toggle-favorite")).to_have_attribute("data-selected", "true")
            page.evaluate("window.storageEvents = []; window.addEventListener('storage', e => window.storageEvents.push(e.key))")

        # Hostile class is a text node and never creates an image or event attribute.
        a.locator("#class-filter-toggle").click()
        option = a.locator("#class-filter-options label").filter(has_text=HOSTILE)
        expect(option).to_have_count(1)
        assert option.locator("span").text_content() == HOSTILE
        assert option.locator("img").count() == 0
        assert option.locator("input").get_attribute("onfocus") is None
        assert a.evaluate("window.__injected === undefined")
        a.locator("#class-filter-toggle").click()
        no_overflow(a, f"{label} course page")

        # Both directions, both kinds, distinct identities and actual storage events.
        button(a, "日間甲", "toggle-schedule").click()
        expect(button(b, "日間甲", "toggle-schedule")).to_have_attribute("data-selected", "false")
        b.get_by_role("button", name="夜校課程").click()
        button(b, "進修甲", "toggle-schedule").click()
        a.get_by_role("button", name="夜校課程").click()
        expect(button(a, "進修甲", "toggle-schedule")).to_have_attribute("data-selected", "false")
        a.get_by_role("button", name="搜尋結果").click()
        b.get_by_role("button", name="搜尋結果").click()
        button(a, "日間甲", "toggle-favorite").click()
        expect(button(b, "日間甲", "toggle-favorite")).to_have_attribute("data-selected", "false")
        button(b, "日間乙", "toggle-favorite").click()
        expect(button(a, "日間乙", "toggle-favorite")).to_have_attribute("data-selected", "false")
        button(b, "日間甲", "toggle-schedule").click()
        expect(button(a, "日間甲", "toggle-schedule")).to_have_attribute("data-selected", "true")
        button(a, "日間甲", "toggle-favorite").click()
        expect(button(b, "日間甲", "toggle-favorite")).to_have_attribute("data-selected", "true")
        expect(button(b, "日間乙", "toggle-favorite")).to_have_attribute("data-selected", "false")
        for page in (a, b):
            assert page.evaluate("window.storageEvents.some(k => k && k.startsWith('nutc.schedule.v3.'))")
            assert page.evaluate("window.storageEvents.some(k => k && k.startsWith('nutc.favorites.v3.'))")

        a.locator("#semester-select").select_option("1122")
        expect(row(a, "下學期甲")).to_be_visible()
        expect(button(a, "下學期甲", "toggle-schedule")).to_have_attribute("data-selected", "true")
        button(a, "下學期甲", "toggle-schedule").click()
        button(a, "下學期甲", "toggle-favorite").click()
        assert a.evaluate("""() => {
            const k = (kind, sem, div, id) =>
                localStorage.getItem(`nutc.${kind}.v3.${encodeURIComponent(JSON.stringify([sem, div, id]))}`);
            return k('schedule', '1121', 'day', 'A') === '0' &&
                k('schedule', '1121', 'night', 'A') === '1' &&
                k('schedule', '1122', 'day', 'A') === '1' &&
                k('favorites', '1121', 'day', 'B') === '1' &&
                k('favorites', '1122', 'day', 'A') === '1';
        }""")
        a.locator("#semester-select").select_option("1121")
        a.get_by_role("button", name="夜校課程").click()
        expect(button(a, "進修甲", "toggle-schedule")).to_have_attribute("data-selected", "false")
        assert a.evaluate("(keys) => Object.fromEntries(Object.keys(keys).map(k => [k, localStorage.getItem(k)]))", old) == old
        print(f"{label}: FIX-01、FIX-02A 雙分頁／舊資料／跨學期學制通過")

        # Real history calculations on synthetic rows through Flask's in-process client.
        a.goto(BASE + "/history.html")
        expect(a.locator("#history-results")).to_contain_text("符合 2 個名稱群")
        a.locator("#history-query").fill("心理學")
        a.locator('#history-search-form button[type="submit"]').first.click()
        expect(a.locator("#history-results")).to_contain_text("符合 1 個名稱群")
        a.locator(".history-filter-details summary").click()
        a.locator("#history-min-semesters").select_option("2")
        expect(a.locator("#history-results")).to_contain_text("符合 1 個名稱群")
        facet = a.locator("#semester-facets label").filter(has=a.locator('input[value="1121"]'))
        expect(facet).to_contain_text("1121（0）")
        facet.locator("input").check()
        expect(a.locator("#history-results")).to_contain_text("符合 0 個名稱群")
        a.locator("#history-min-semesters").select_option("1")
        expect(a.locator("#history-results")).to_contain_text("符合 1 個名稱群")
        a.get_by_role("button", name="心理學").click()
        rows = a.locator("#history-detail tbody tr")
        expect(rows).to_have_count(2)
        expect(rows.filter(has_text="H1")).to_contain_text("符合篩選")
        expect(rows.filter(has_text="H2")).to_contain_text("未符合篩選")
        assert detail_urls[-1]["data_version"] == [VERSION]
        assert detail_urls[-1]["semester"] == ["1121"]
        no_overflow(a, f"{label} history detail")
        a.locator("#history-back").click()
        fail_detail["next"] = True
        a.get_by_role("button", name="心理學").click()
        expect(a.locator("#history-detail")).to_contain_text("歷史資料已更新")
        expect(a.locator("#history-results")).not_to_contain_text("心理學")
        a.locator("#history-detail-reload").click()
        expect(a.locator("#history-results")).to_contain_text("心理學")
        assert a.locator('input[name="semester"][value="1121"]').is_checked()
        assert a.locator("#history-query").input_value() == "心理學"
        no_overflow(a, f"{label} history explore")
        print(f"{label}: FIX-03 facet、FIX-04 詳情、FIX-05 409 重載通過")
        assert not errors, errors
        assert not blocked, blocked
        print(f"{label}: 無意外網路請求、JS 錯誤及頁面水平溢出")
    finally:
        context.close()
        history_app._history_data = previous


def main():
    failures = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for label, viewport in (("desktop", {"width": 1440, "height": 900}),
                                ("mobile", {"width": 390, "height": 844})):
            try:
                run_viewport(browser, label, viewport)
            except Exception as exc:
                failures.append((label, repr(exc)))
                print(f"{label}: FAILED: {exc}", file=sys.stderr)
        browser.close()
    if failures:
        raise AssertionError(failures)


if __name__ == "__main__":
    main()

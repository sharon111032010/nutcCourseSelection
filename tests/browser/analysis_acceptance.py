"""Offline dashboard acceptance and read-only snapshot reconciliation.

Run: uv run --with playwright python tests/browser/analysis_acceptance.py
All HTTP requests are intercepted; no server, crawler or history DB is opened.
"""
import collections
import mimetypes
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = (ROOT / "frontend").resolve()
SCREENSHOTS = Path("/tmp/opencode/nutc-analysis-screenshots")
BASE = "http://nutc.test"


def course(code, name, students, capacity, day, periods, **extra):
    return {
        "course_id": code, "course_name": name, "class_name": "測試班", "teacher": "測試教師",
        "students": students, "capacity_max": capacity, "division": "day", "type": "必",
        "category": None, "merged_note": None, "program": {"track": "四技", "grade": 4},
        "credits": 3, "raw": {"time": ""}, "group": "---",
        "parsed": {"sessions": [{"day": day, "periods": periods, "classroom": "A"}],
                   "parse_error": False, "no_schedule": False},
        **extra,
    }


FIXTURE = [
    course("A", "資料科學導論", 60, 50, 1, [1, 1, 2], category="人文領域", merged_note="另併其他班"),
    course("B", "數位生活", 40, 40, 1, [1, 3], type="選", category="生活應用領域"),
    course("C", "藝術與生活", 30, 60, 3, [5, 6], type="選", category="藝術領域"),
    course("D", "專題實作", 10, 0, 7, [14], type="其他"),
    course("E", "機動學習", None, 20, 2, [3], parsed={"sessions": [], "no_schedule": True, "parse_error": False}),
    course("F", '<img src=x onerror="window.injected=1">', 5, 10, 2, [4],
           parsed={"sessions": [{"day": 2, "periods": [4, -1]}], "no_schedule": False, "parse_error": True}),
]


def assert_no_overflow(page, label):
    dims = page.evaluate("() => [document.documentElement.scrollWidth, innerWidth]")
    assert dims[0] <= dims[1], (label, dims)


def snapshot():
    return FIXTURE, "2026-12-08T15:37:16+08:00"


def independently_calculate(rows):
    cells = collections.Counter()
    categories = collections.Counter()
    types = collections.Counter()
    quality = collections.Counter()
    max_period = 12
    ranked_people, ranked_occupancy = [], []

    def count(value):
        return type(value) is int and 0 <= value <= 9007199254740991

    for index, row in enumerate(rows):
        students, cap = row.get("students"), row.get("capacity_max")
        if count(students):
            ranked_people.append((students, index, row))
        else:
            quality["invalidStudents"] += 1
        if count(students) and count(cap) and cap > 0:
            ranked_occupancy.append((students / cap, index, row))
            if students > cap:
                quality["overCapacity"] += 1
        else:
            quality["excludedOccupancy"] += 1
        types[row.get("type") if row.get("type") in ("必", "選") else "未知／其他"] += 1
        category = row.get("category")
        if isinstance(category, str) and category.strip():
            categories[category.strip()] += 1
        parsed = row.get("parsed") or {}
        quality["noSchedule"] += parsed.get("no_schedule") is True
        quality["parseError"] += parsed.get("parse_error") is True
        seen = set()
        invalid = not isinstance(row.get("parsed"), dict) or not isinstance(parsed.get("sessions"), list)
        sessions = parsed.get("sessions") if isinstance(parsed.get("sessions"), list) else []
        if not sessions and parsed.get("no_schedule") is not True and parsed.get("parse_error") is not True:
            invalid = True
        for session in sessions:
            if not isinstance(session, dict) or not isinstance(session.get("periods"), list) or not session["periods"]:
                invalid = True
                continue
            day = session.get("day")
            if type(day) is not int or not 1 <= day <= 7:
                invalid = True
                continue
            for period in session.get("periods", []):
                if type(period) is int and 0 < period <= 9007199254740991:
                    seen.add((day, period))
                    max_period = max(max_period, period)
                else:
                    invalid = True
        quality["invalidSessions"] += invalid
        cells.update(seen)
    ranked_people.sort(key=lambda item: (-item[0], item[1]))
    ranked_occupancy.sort(key=lambda item: (-item[0], item[1]))
    return cells, categories, types, quality, max_period, ranked_people, ranked_occupancy


def run(browser):
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    real_rows, updated = snapshot()
    expected = independently_calculate(real_rows)
    for width, height in ((1440, 900), (1366, 768), (390, 844)):
        context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
        phase = {"value": "loading"}
        failures, blocked, api_calls = [], [], []
        page = context.new_page()
        page.on("pageerror", lambda error: failures.append(str(error)))

        def route_request(route):
            request = route.request
            url = urlparse(request.url)
            path = url.path
            if f"{url.scheme}://{url.netloc}" != BASE:
                blocked.append(request.url)
                return route.abort()
            if path == "/api/courses" and request.method == "GET":
                api_calls.append((path, phase["value"]))
                if phase["value"] == "loading":
                    return route.fulfill(json={"status": "loading"})
                if phase["value"] == "error":
                    return route.fulfill(status=503, json={"error": "fixture"})
                if phase["value"] == "snapshot":
                    return route.fulfill(json={"status": "ready", "semester": "1151",
                                               "updated_at": updated, "count": len(real_rows), "courses": real_rows})
                return route.fulfill(json={"status": "ready", "semester": "1151",
                                           "updated_at": "2026-12-08T15:37:16+08:00",
                                           "count": len(FIXTURE), "courses": FIXTURE})
            if path == "/api/status" and request.method == "GET":
                return route.fulfill(json={"status": "ready", "semester": "1151", "count": len(FIXTURE)})
            if path == "/api/semesters" and request.method == "GET":
                return route.fulfill(json={"current": "1151", "options": [{"value": "1151", "label": "1151"}]})
            if path == "/api/history/summary" and request.method == "GET":
                return route.fulfill(json={"semesters": [], "scope": "測試", "rule_version": "1"})
            if path == "/api/history/explore" and request.method == "GET":
                return route.fulfill(json={"results": [], "pagination": {"page": 1, "total_groups": 0, "total_pages": 0},
                                           "facets": {}, "coverage": [], "data_version": "fixture"})
            if request.method == "GET" and not path.startswith("/api/"):
                target = (FRONTEND / ("index.html" if path == "/" else path.lstrip("/"))).resolve()
                if target.is_relative_to(FRONTEND) and target.is_file():
                    return route.fulfill(path=str(target), content_type=mimetypes.guess_type(target)[0])
            blocked.append(f"{request.method} {request.url}")
            return route.abort()

        context.route("**/*", route_request)
        try:
            page.goto(BASE + "/analysis.html")
            expect(page.locator("#analysis-state")).to_contain_text("尚未就緒")
            expect(page.locator("#analysis-content")).to_be_hidden()
            phase["value"] = "error"
            page.locator("#analysis-retry").click()
            expect(page.locator("#analysis-state")).to_contain_text("無法讀取")
            phase["value"] = "fixture"
            page.locator("#analysis-retry").click()
            expect(page.locator("#analysis-count")).to_have_text("6")
            expect(page.locator("#analysis-semester")).to_have_text("1151")
            expect(page.locator("#ranking-body tr").first).to_contain_text("資料科學導論")
            expect(page.locator("#ranking-body")).to_contain_text("120.0% 超額")
            expect(page.locator('#analysis-heatmap [data-day="1"][data-period="1"]')).to_have_text("2")
            expect(page.locator('#analysis-heatmap [data-day="7"][data-period="14"]')).to_have_text("1")
            expect(page.locator("#analysis-quality")).to_contain_text("時間解析不完整")
            expect(page.locator("#analysis-quality")).to_contain_text("無效時段資料")
            expect(page.locator("#analysis-coverage")).to_contain_text("3 / 6")
            assert page.locator("#ranking-body img").count() == 0
            assert page.evaluate("window.injected === undefined")
            page.locator('[data-ranking="occupancy"]').click()
            expect(page.locator("#ranking-description")).to_contain_text("2 筆")
            expect(page.locator("#ranking-body tr").first).to_contain_text("資料科學導論")
            assert_no_overflow(page, f"{width} analysis")
            for theme in ("light", "dark"):
                page.locator(f'[data-theme-choice="{theme}"]').click()
                expect(page.locator("html")).to_have_attribute("data-theme", theme)
                page.screenshot(path=str(SCREENSHOTS / f"analysis-{width}x{height}-{theme}.png"), full_page=True)
            page.locator("#analysis-home-link").click()
            expect(page.locator("html")).to_have_attribute("data-theme", "dark")
            page.locator('[data-view="all"]').click()
            if not page.locator("#filters-details").evaluate("(node) => node.open"):
                page.locator("#filters-details summary").click()
            page.locator("#type-filter button").last.click()
            expect(page.locator("#course-table-body")).to_contain_text("數位生活")
            assert_no_overflow(page, f"{width} index")
            page.locator('a[href="history.html"]').click()
            expect(page.locator("html")).to_have_attribute("data-theme", "dark")
            expect(page.locator("#history-results")).to_contain_text("符合 0 個名稱群")
            page.locator("#overview-tab").click()
            expect(page.locator("#history-overview")).to_contain_text("測試")
            assert_no_overflow(page, f"{width} history")
            phase["value"] = "snapshot"
            page.locator('a[href="analysis.html"]').click()
            expect(page.locator("#analysis-count")).to_have_text(f"{len(real_rows):,}")
            cells, categories, types, quality, max_period, people, occupancy = expected
            assert page.locator("#analysis-heatmap tbody tr").count() == max_period
            for day in range(1, 8):
                for period in range(1, max_period + 1):
                    value = cells[(day, period)]
                    expect(page.locator(f'#analysis-heatmap [data-day="{day}"][data-period="{period}"]')).to_have_text(f"{value:,}")
            quality_text = page.locator("#analysis-quality").inner_text()
            for label, key in (("無效已選人數", "invalidStudents"), ("使用率排除", "excludedOccupancy"),
                               ("正數名額超額", "overCapacity"), ("無固定時間", "noSchedule"),
                               ("時間解析不完整", "parseError"), ("無效時段資料", "invalidSessions")):
                assert f"{label}\n{quality[key]:,}" in quality_text, (label, quality_text)
            for category, value in categories.items():
                expect(page.locator("#analysis-categories .structure-row").filter(has_text=category)).to_contain_text(str(value))
            for label, value in types.items():
                name = {"必": "必修", "選": "選修"}.get(label, label)
                expect(page.locator("#analysis-types .structure-row").filter(has_text=name)).to_contain_text(f"{value:,}")
            for mode, ranking in (("people", people), ("occupancy", occupancy)):
                page.locator(f'[data-ranking="{mode}"]').click()
                ranked_rows = page.locator("#ranking-body tr")
                assert ranked_rows.count() == min(10, len(ranking))
                for index, (_, _, course_data) in enumerate(ranking[:10]):
                    ranked_row = ranked_rows.nth(index)
                    expect(ranked_row.locator(".rank-sub").first).to_have_text(course_data["course_id"])
                    expect(ranked_row.locator("td").nth(4)).to_have_text(
                        f'{course_data["students"]:,}／{course_data["capacity_max"]:,}')
                    if course_data["capacity_max"] > 0:
                        displayed = ranked_row.locator("td").nth(5).inner_text().split("%")[0]
                        assert abs(float(displayed) - course_data["students"] / course_data["capacity_max"] * 100) <= 0.051
            for theme in ("light", "dark"):
                page.locator(f'[data-theme-choice="{theme}"]').click()
                page.screenshot(path=str(SCREENSHOTS / f"snapshot-1151-{width}x{height}-{theme}.png"), full_page=True)
            assert not failures, failures
            assert not blocked, blocked
            print(f"{width}x{height}: fixture/theme/navigation and 1151 snapshot reconciliation passed; "
                  f"rows={len(real_rows)}, cells={len(cells)}, categories={sum(categories.values())}")
        finally:
            context.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            run(browser)
        finally:
            browser.close()

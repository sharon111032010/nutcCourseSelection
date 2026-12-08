"""Recorded read-only 1151 demo acceptance; requires the isolated localhost runner."""
import collections
import json
import tempfile
import traceback
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:5051"
SNAPSHOT = "2262490272f54052b91b87ca11ca12f4"
OUTPUT = Path(tempfile.mkdtemp(prefix="nutc-schedule-demo-", dir="/tmp/opencode"))


def get_json(path):
    with urlopen(BASE + path, timeout=30) as response:
        return json.load(response)


def choose_conflicting(courses):
    counts = collections.Counter(c["course_id"] for c in courses)
    cells = {}
    for course in courses:
        parsed = course.get("parsed") or {}
        if (course["identity_ambiguous"] or counts[course["course_id"]] != 1 or
                parsed.get("parse_error") or parsed.get("no_schedule")):
            continue
        for session in parsed.get("sessions", []):
            for period in session.get("periods", []):
                cell = (session["day"], period)
                previous = cells.get(cell)
                if previous and previous["course_id"] != course["course_id"]:
                    return previous, course, cell
                cells[cell] = course
    raise AssertionError("未找到唯一且可選的已知衝堂課程")


def synthetic_acceptance(browser, results):
    def course(code, day, parse_error=False):
        return {"course_id": code, "course_name": "合成" + code, "class_name": code, "division": "day",
                "type": "選", "credits": 2, "program": {}, "raw": {"time": '<img src=x>'},
                "identity_scheme": "snapshot-v4", "snapshot_id": "fixture", "offering_id": code,
                "identity_ambiguous": False,
                "parsed": {"sessions": [{"day": day, "periods": [1], "classroom": "A"}],
                           "parse_error": parse_error, "no_schedule": False}}

    courses = [course("SYN-A", 1), course("SYN-B", 1), course("SYN-U", 2, True)]
    meta = {"status": "ready", "semester": "1151", "publication_version": 1,
            "published_kind": "v4", "snapshot_id": "fixture", "updated_at": "2026-01-01T00:00:00Z"}
    context = browser.new_context(viewport={"width": 1280, "height": 720}, service_workers="block")
    try:
        def route_request(route):
            req = route.request
            url = urlparse(req.url)
            if f"{url.scheme}://{url.netloc}" != BASE or req.method != "GET":
                results["blocked"].append(f"{req.method} {req.url}")
                return route.abort()
            if url.path == "/api/semesters":
                return route.fulfill(json={"options": [{"value": "1151", "label": "1151"}]})
            if url.path == "/api/courses":
                return route.fulfill(json={**meta, "count": len(courses), "courses": courses})
            if url.path == "/api/publication":
                return route.fulfill(json=meta)
            if url.path.startswith("/api/"):
                results["blocked"].append(f"{req.method} {req.url}")
                return route.abort()
            return route.continue_()

        context.route("**/*", route_request)
        a, b = context.new_page(), context.new_page()
        for page in (a, b):
            page.on("pageerror", lambda error: results["page_errors"].append(str(error)))
            page.on("console", lambda msg: results["console_errors"].append(msg.text) if msg.type == "error" else None)
            page.goto(BASE + "/?semester=1151")
            expect(page.locator("#status-chip")).to_contain_text("3")

        def add(page, code):
            page.locator("#keyword-input").fill(code)
            row = page.locator("#course-table-body tr").filter(has_text=code)
            expect(row).to_have_count(1)
            row.locator('[data-action="toggle-schedule"]').click()

        add(a, "SYN-A")
        expect(b.locator("#schedule-container")).to_contain_text("合成SYN-A")
        add(a, "SYN-U")
        expect(a.locator("#conflict-dialog")).to_contain_text("時間無法解析")
        a.locator("#conflict-dialog").get_by_role("button", name="仍然加入").click()
        expect(b.locator(".schedule-unknown")).to_contain_text("SYN-U")
        expect(a.locator(".schedule-grid")).to_contain_text("合成SYN-U")
        assert a.locator(".schedule-unknown img").count() == 0
        expect(a.locator(".schedule-unknown")).to_contain_text("<img src=x>")
        add(a, "SYN-B")
        expect(a.locator("#conflict-dialog")).to_contain_text("第1節衝堂")
        expect(a.locator("#conflict-dialog")).to_contain_text("已選課程「合成SYN-U」")
        results["checks"]["synthetic_known_overlap_and_unknown"] = "PASS"
        b.locator(".schedule-unknown").get_by_role("button", name="從課表移除 合成SYN-U（SYN-U）").click()
        expect(a.locator(".schedule-unknown")).to_have_count(0)
        a.locator("#conflict-dialog").get_by_role("button", name="仍然加入").click()
        expect(a.locator("#conflict-dialog")).to_contain_text("課表已變更，請重新確認")
        expect(a.locator("#conflict-dialog")).to_contain_text("第1節衝堂")
        expect(a.locator("#conflict-dialog")).not_to_contain_text("SYN-U")
        a.locator("#conflict-dialog").get_by_role("button", name="取消").click()
        expect(a.locator("#course-table-body tr").filter(has_text="SYN-B").locator(
            '[data-action="toggle-schedule"]')).to_have_attribute("data-selected", "true")
        results["checks"]["synthetic_cross_tab_reconfirmation_cancel"] = "PASS"
    finally:
        context.close()


def main():
    results = {"checks": {}, "console_errors": [], "page_errors": [], "blocked": [],
               "http_errors": [], "output": str(OUTPUT)}
    failure = None
    video = None
    trace = OUTPUT / "trace.zip"
    context = browser = playwright = None
    tracing = False
    try:
        data = get_json("/api/courses?semester=1151")
        pub = get_json("/api/publication?semester=1151")
        assert (data["semester"], data["snapshot_id"], data["publication_version"], data["count"]) == (
            "1151", SNAPSHOT, 1, 4339)
        assert pub["snapshot_id"] == SNAPSHOT and pub["publication_version"] == 1
        assert (data["quality"]["selectable"], data["quality"]["ambiguous"]) == (3390, 949)
        courses = data["courses"]
        selected = {c["course_id"]: c for c in courses if c["course_id"] in ("D23475", "D23476")}
        assert len(selected) == 2
        for c in selected.values():
            assert not c["identity_ambiguous"] and c["credits"] == 2
            assert c["parsed"]["parse_error"] and not c["parsed"]["no_schedule"] and not c["parsed"]["sessions"]
        a, b, overlap = choose_conflicting(courses)
        ambiguous = next(c for c in courses if c["identity_ambiguous"] and c["course_id"])
        results["samples"] = {"normal": [a["course_id"], b["course_id"]], "overlap": overlap,
                              "ambiguous": ambiguous["course_id"]}
        results["checks"]["demo_api"] = "PASS"

        def record_demo():
            nonlocal playwright, browser, context, tracing, video
            playwright = sync_playwright().start()
            browser = playwright.chromium.launch()
            context = browser.new_context(viewport={"width": 1280, "height": 720},
                record_video_dir=str(OUTPUT), record_video_size={"width": 1280, "height": 720},
                service_workers="block")
            context.tracing.start(screenshots=True, snapshots=True)
            tracing = True
            api_paths = {"/api/semesters", "/api/courses", "/api/publication",
                         "/api/history/summary", "/api/history/explore", "/api/history/course"}

            def route_request(route):
                req = route.request
                url = urlparse(req.url)
                allowed = (f"{url.scheme}://{url.netloc}" == BASE and req.method == "GET" and
                           (not url.path.startswith("/api/") or url.path in api_paths))
                if not allowed:
                    results["blocked"].append(f"{req.method} {req.url}")
                    return route.abort()
                return route.continue_()

            context.route("**/*", route_request)
            page = context.new_page()
            video = page.video
            page.on("console", lambda msg: results["console_errors"].append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda error: results["page_errors"].append(str(error)))
            page.on("response", lambda response: results["http_errors"].append(
                f"{response.status} {response.url}") if response.status >= 400 else None)

            def search(course, allow_multiple=False):
                tab = "夜校課程" if course["division"] == "night" else "搜尋結果"
                page.get_by_role("button", name=tab, exact=True).click()
                page.locator("#keyword-input").fill(course["course_id"])
                row = page.locator("#course-table-body tr").filter(has=page.locator(
                    f'[data-action="toggle-schedule"]')).filter(has_text=course["course_id"])
                if allow_multiple:
                    expect(row.first).to_be_visible()
                else:
                    expect(row).to_have_count(1)
                return row

            def add(course, warning=None):
                row = search(course)
                btn = row.locator('[data-action="toggle-schedule"]')
                expect(btn).to_be_enabled()
                btn.click()
                if warning:
                    dialog = page.locator("#conflict-dialog")
                    expect(dialog).to_be_visible()
                    expect(dialog).to_contain_text(warning)
                    page.wait_for_timeout(500)
                    dialog.get_by_role("button", name="仍然加入").click()
                expect(btn).to_have_attribute("data-selected", "false")

            def remove(code):
                item = page.locator(".schedule-unknown li").filter(has_text=code)
                expect(item).to_have_count(1)
                item.get_by_role("button", name=f"從課表移除 {selected[code]['course_name']}（{code}）").click()
                expect(item).to_have_count(0)

            page.goto(BASE + "/?semester=1151")
            expect(page.locator("#semester-select")).to_have_value("1151")
            expect(page.locator("#status-chip")).to_contain_text("4,339")
            results["checks"]["load_1151"] = "PASS"
            add(a)
            results["checks"]["search_filter_add_normal"] = "PASS"
            row = search(b)
            row.locator('[data-action="toggle-schedule"]').click()
            expect(page.locator("#conflict-dialog")).to_contain_text(f"第{overlap[1]}")
            expect(page.locator("#conflict-dialog")).to_contain_text("節衝堂")
            page.wait_for_timeout(500)
            page.locator("#conflict-dialog").get_by_role("button", name="取消").click()
            expect(row.locator('[data-action="toggle-schedule"]')).to_have_attribute("data-selected", "true")
            results["checks"]["known_conflict_cancel"] = "PASS"
            search(a).locator('[data-action="toggle-schedule"]').click()
            expect(page.locator("#stats-row .stat-chip").nth(0)).to_contain_text("0")

            for code in ("D23475", "D23476"):
                add(selected[code], "時間無法解析，無法判斷是否衝堂")
                expect(page.locator(".schedule-unknown")).to_contain_text(code)
            expect(page.locator("#stats-row .stat-chip").nth(1)).to_contain_text("4")
            results["checks"]["unknown_add_visible_4_credits"] = "PASS"
            page.reload()
            expect(page.locator(".schedule-unknown")).to_contain_text("D23475")
            expect(page.locator(".schedule-unknown")).to_contain_text("D23476")
            expect(page.locator("#stats-row .stat-chip").nth(1)).to_contain_text("4")
            results["checks"]["reload_persists"] = "PASS"
            remove("D23475")
            expect(page.locator("#stats-row .stat-chip").nth(1)).to_contain_text("2")
            remove("D23476")
            expect(page.locator("#stats-row .stat-chip").nth(1)).to_contain_text("0")
            results["checks"]["remove_and_stats"] = "PASS"

            row = search(ambiguous, allow_multiple=True).filter(has_text=ambiguous["class_name"])
            expect(row.first.locator('[data-action="toggle-schedule"]')).to_be_disabled()
            results["checks"]["ambiguous_disabled"] = "PASS"
            page.get_by_role("link", name="本學期分析").click()
            expect(page.locator("#analysis-semester")).to_have_text("1151")
            expect(page.locator("#analysis-count")).to_have_text("4,339")
            results["checks"]["semester_analysis"] = "PASS"
            page.goto(BASE + "/history.html")
            expect(page.locator("#history-results")).to_contain_text("符合", timeout=30000)
            results["checks"]["history_analysis"] = "PASS"
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            results["checks"]["desktop_overflow"] = "PASS"
            synthetic_acceptance(browser, results)
            assert not results["blocked"] and not results["page_errors"] and not results["console_errors"]
            assert not results["http_errors"]
        record_demo()
    except Exception:
        failure = traceback.format_exc()
        results["failure"] = failure
    finally:
        if context:
            try:
                if tracing:
                    context.tracing.stop(path=str(trace))
            except Exception:
                results["trace_error"] = traceback.format_exc()
            try:
                context.close()
                if video:
                    results["video"] = str(video.path())
            except Exception:
                results["video_error"] = traceback.format_exc()
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if playwright:
            playwright.stop()
        results["trace"] = str(trace) if trace.exists() else None
        (OUTPUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(results, ensure_ascii=False, indent=2))
    if failure or results.get("trace_error") or results.get("video_error"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

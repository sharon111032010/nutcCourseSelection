"""Recorded desktop/mobile acceptance against the repository's real SQLite data.

Run:
  uv run --with playwright python tests/browser/real_data_acceptance.py --db data/showcase.db
  # After Playwright is already available in the uv environment (offline):
  uv run --offline --no-sync python tests/browser/real_data_acceptance.py --db data/showcase.db

The script starts the real Flask app on an ephemeral localhost port, points its
course reader at the recorded SQLite cache, and makes no API or browser-storage
substitutions. Each viewport gets a fresh, ordinary browser context. Screenshots,
Playwright traces, original WebM recordings, and a manifest are written under
artifacts/final-report/<run-id>/.
"""
from __future__ import annotations

import hashlib
import argparse
import json
import os
import re
import shlex
import shutil
import sys
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import quote, urlparse

from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DEFAULT_DB = ROOT / "data/demo_trials/1151-Y0waLzkm/course_cache.db"


class DatasetNotReady(RuntimeError):
    pass


def browser_api():
    try:
        from playwright.sync_api import expect, sync_playwright
        return expect, sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright 不在目前 uv 環境；請先安裝，再以 uv run 啟動驗收") from exc


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("NUTC_REAL_COURSE_DB", DEFAULT_DB)),
                        help="真實展示 SQLite DB（含 course publications），預設讀取 NUTC_REAL_COURSE_DB")
    parser.add_argument("--expected-semesters", type=int, default=31,
                        help="期望完整學期數；正式展示預設且應為 31")
    parser.add_argument("--check-only", action="store_true",
                        help="只讀 SQLite 驗證 DB 範圍，不啟動網站或瀏覽器")
    return parser.parse_args(argv)


def published_semesters(db_path: Path) -> list[str]:
    if not db_path.is_file():
        raise DatasetNotReady(f"展示 DB 不存在：{db_path}")
    try:
        import sqlite3
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True) as db:
            db.execute("PRAGMA query_only = ON")
            return [row[0] for row in db.execute(
                "SELECT semester FROM cache_publications ORDER BY semester"
            )]
    except Exception as exc:
        raise DatasetNotReady(f"無法以唯讀方式讀取 cache_publications：{exc}") from exc


def require_semester_count(semesters: list[str], expected: int) -> None:
    if len(semesters) != expected:
        raise DatasetNotReady(
            f"展示 DB 目前有 {len(semesters)} 個已發布學期，要求 {expected} 個；"
            "拒絕產生正式驗收素材。"
        )
    if len(set(semesters)) != len(semesters) or any(not semester for semester in semesters):
        raise DatasetNotReady("展示 DB 的學期代碼有缺漏或重複。")


def command_line(argv: list[str]) -> str:
    return os.environ.get("NUTC_ACCEPTANCE_COMMAND") or shlex.join(
        ["uv", "run", "--offline", "--no-sync", "python",
         "tests/browser/real_data_acceptance.py", *argv])


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_worktree_snapshot() -> dict:
    status = subprocess.run(
        ["git", "status", "--short", "--untracked-files=all"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    entries = []
    for line in status:
        path_text = line[3:] if len(line) >= 4 else line
        item = {"status": line[:2].strip(), "path": path_text}
        path = ROOT / path_text
        if path.is_file() and not path.is_symlink():
            item["sha256"] = sha256(path)
        entries.append(item)
    return {"captured_at": datetime.now(timezone.utc).isoformat(),
            "status_porcelain": status, "entries": entries}


def get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=60) as response:
        return json.load(response)


def validate_api_coverage(base: str, db_semesters: list[str], expected: int,
                          target_semester: str) -> tuple[dict, dict]:
    semester_payload = get_json(base, "/api/semesters")
    options = semester_payload.get("options")
    api_semesters = [item.get("value") for item in options] if isinstance(options, list) else []
    if len(api_semesters) != len(db_semesters) or set(api_semesters) != set(db_semesters):
        raise AssertionError("GET /api/semesters 與唯讀 DB 發布學期不一致")
    require_semester_count(api_semesters, expected)

    course_snapshots = {}
    quality_examples: dict[str, dict | None] = {
        "parse_error": None, "no_schedule": None, "identity_ambiguous": None,
    }
    target_payload = None
    for semester in api_semesters:
        snapshot = get_json(base, f"/api/courses?semester={semester}")
        if (snapshot.get("status") != "ready" or snapshot.get("semester") != semester or
                not isinstance(snapshot.get("courses"), list) or
                len(snapshot["courses"]) != snapshot.get("count")):
            raise AssertionError(f"/api/courses 回應無效或筆數不符：{semester}")
        course_snapshots[semester] = {
            "count": snapshot["count"], "snapshot_id": snapshot.get("snapshot_id"),
            "publication_version": snapshot.get("publication_version"),
        }
        for kind, predicate in (
            ("parse_error", lambda course: (
                (course.get("parsed") or {}).get("parse_error") is True and
                (course.get("parsed") or {}).get("no_schedule") is not True)),
            ("no_schedule", lambda course: (
                (course.get("parsed") or {}).get("no_schedule") is True and
                (course.get("parsed") or {}).get("parse_error") is not True)),
            ("identity_ambiguous", lambda course: course.get("identity_ambiguous") is True),
        ):
            if quality_examples[kind] is None:
                candidate = quality_sample(snapshot["courses"], predicate)
                if candidate:
                    quality_examples[kind] = {
                        "semester": semester, "course": candidate, "count": snapshot["count"]}
        if semester == target_semester:
            target_payload = snapshot

    summary = get_json(base, "/api/history/summary")
    summary_terms = summary.get("semesters")
    summary_semesters = [item.get("semester") for item in summary_terms] if isinstance(summary_terms, list) else []
    if len(summary_semesters) != expected or set(summary_semesters) != set(api_semesters):
        raise AssertionError("GET /api/history/summary 未涵蓋完整 31 學期")
    explore = get_json(base, "/api/history/explore?min_semesters=1&page=1&page_size=1")
    coverage = explore.get("coverage")
    explore_semesters = [item.get("semester") for item in coverage] if isinstance(coverage, list) else []
    if len(explore_semesters) != expected or set(explore_semesters) != set(api_semesters):
        raise AssertionError("GET /api/history/explore 未涵蓋完整 31 學期")
    if target_payload is None:
        raise AssertionError(f"展示學期未出現在 API 清單：{target_semester}")
    return ({
        "semester_options": api_semesters,
        "course_snapshot_counts": course_snapshots,
        "real_course_quality_examples": quality_examples,
        "history_summary_semesters": summary_semesters,
        "history_explore_semesters": explore_semesters,
    }, target_payload)


def conflict_pair(courses: list[dict]) -> tuple[dict, dict, int, int]:
    code_counts: dict[tuple[str, str], int] = {}
    for course in courses:
        scope = (course.get("division"), course.get("course_id"))
        code_counts[scope] = code_counts.get(scope, 0) + 1

    occupied: dict[tuple[int, int], dict] = {}
    for course in courses:
        scope = (course.get("division"), course.get("course_id"))
        if (course.get("division") != "day" or code_counts.get(scope) != 1 or
                course.get("identity_ambiguous") is not False or
                not course.get("course_name") or not course.get("parsed") or
                course["parsed"].get("parse_error") or course["parsed"].get("no_schedule")):
            continue
        for session in course["parsed"].get("sessions", []):
            day = session.get("day")
            for period in session.get("periods", []):
                if type(day) is not int or type(period) is not int:
                    continue
                previous = occupied.get((day, period))
                if previous and previous["course_id"] != course["course_id"]:
                    return previous, course, day, period
                occupied[(day, period)] = course
    raise AssertionError("實際資料中找不到兩筆可識別且時間重疊的日間課程")


def quality_sample(courses: list[dict], predicate) -> dict | None:
    return next((course for course in courses if predicate(course)), None)


def selectable_quality_sample(courses: list[dict]) -> dict:
    counts: dict[tuple[str, str], int] = {}
    for course in courses:
        key = (course.get("division"), course.get("course_id"))
        counts[key] = counts.get(key, 0) + 1
    course = quality_sample(courses, lambda item: (
        item.get("division") in {"day", "night"} and
        isinstance(item.get("course_id"), str) and item["course_id"] and
        counts.get((item.get("division"), item.get("course_id"))) == 1 and
        item.get("identity_ambiguous") is False and
        item.get("identity_scheme") == "snapshot-v4" and
        item.get("snapshot_id") and item.get("offering_id") and
        not (item.get("parsed") or {}).get("parse_error") and
        not (item.get("parsed") or {}).get("no_schedule") and
        bool((item.get("parsed") or {}).get("sessions"))))
    if course is None:
        raise AssertionError("真實快照中找不到可用於隔離驗收的唯一正常課程")
    return course


def run_quality_acceptance(browser, base: str, semester: str, data: dict,
                           alternate_semester: str, alternate_data: dict,
                           quality_examples: dict, output: Path) -> dict:
    """Exercise real published rows and localStorage isolation outside recorded videos."""
    expect, _ = browser_api()
    courses = data["courses"]
    parse_error = quality_sample(courses, lambda course: (
        course.get("identity_ambiguous") is False and
        (course.get("parsed") or {}).get("parse_error") is True and
        (course.get("parsed") or {}).get("no_schedule") is not True and
        not (course.get("parsed") or {}).get("sessions")))
    no_schedule = quality_sample(courses, lambda course: (
        course.get("identity_ambiguous") is False and
        (course.get("parsed") or {}).get("no_schedule") is True and
        (course.get("parsed") or {}).get("parse_error") is not True))
    ambiguous = quality_sample(courses, lambda course: (
        course.get("identity_ambiguous") is True and course.get("course_id")))
    parsed_sample = quality_examples.get("parse_error") or (
        {"semester": semester, "course": parse_error} if parse_error else None)
    no_schedule_sample = quality_examples.get("no_schedule") or (
        {"semester": semester, "course": no_schedule} if no_schedule else None)
    ambiguous_sample = quality_examples.get("identity_ambiguous") or (
        {"semester": semester, "course": ambiguous} if ambiguous else None)
    samples = {
        "parse_error": parsed_sample,
        "no_schedule": no_schedule_sample,
        "identity_ambiguous": ambiguous_sample,
        "semester_a": selectable_quality_sample(courses),
        "semester_b": selectable_quality_sample(alternate_data["courses"]),
    }
    checks = {}
    context = browser.new_context(
        viewport={"width": 1920, "height": 1080}, service_workers="block")
    page = context.new_page()
    errors: list[str] = []
    http_errors: list[str] = []
    external_requests: list[str] = []

    def same_origin(route):
        url = urlparse(route.request.url)
        if f"{url.scheme}://{url.netloc}" != base:
            external_requests.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    context.route("**/*", same_origin)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda response: (
        http_errors.append(f"{response.status} {response.url}") if response.status >= 400 else None
    ))

    def select_sample(sample: dict):
        sample_semester = sample["semester"]
        if sample_semester != page.locator("#semester-select").input_value():
            page.locator("#semester-select").select_option(sample_semester)
            expect(page.locator("#semester-select")).to_have_value(sample_semester)
            expect(page.locator("#status-chip")).to_contain_text("已載入")
        return sample["course"]

    def find_rows(course: dict):
        page.get_by_role("button", name=(
            "夜校課程" if course["division"] == "night" else "搜尋結果"
        ), exact=True).click()
        page.locator("#keyword-input").fill(course["course_id"])
        rows = page.locator("#course-table-body tr").filter(
            has=page.locator('[data-action="toggle-schedule"]')
        ).filter(has_text=course["course_id"]).filter(has_text=course.get("course_name", ""))
        return rows

    def select_key(course: dict, course_semester: str) -> str:
        return json.dumps(
            ["snapshot-v4", course_semester, course["snapshot_id"], course["offering_id"]],
            ensure_ascii=False, separators=(",", ":"))

    try:
        page.goto(f"{base}/?semester={semester}", wait_until="networkidle")
        expect(page.locator("#status-chip")).to_contain_text(f'{data["count"]:,}')

        if parsed_sample:
            parse_error = select_sample(parsed_sample)
            rows = find_rows(parse_error)
            expect(rows.first).to_be_visible()
            row = rows.first
            expect(row.locator(".time-empty")).to_contain_text("時間無法解析")
            expect(row.locator(".time-empty")).to_contain_text(parse_error.get("raw", {}).get("time", ""))
            row.locator('[data-action="toggle-schedule"]').click()
            dialog = page.locator("#conflict-dialog")
            expect(dialog).to_be_visible()
            expect(dialog).to_contain_text("無法判斷是否衝堂")
            dialog.get_by_role("button", name="取消").click()
            checks["real_parse_error_unknown_time_guard"] = "PASS"
        else:
            checks["real_parse_error_unknown_time_guard"] = "NO_REAL_EXAMPLE"

        if no_schedule_sample:
            no_schedule = select_sample(no_schedule_sample)
            rows = find_rows(no_schedule)
            expect(rows.first).to_be_visible()
            row = rows.first
            expect(row.locator(".time-empty")).to_contain_text("機動排課")
            checks["real_no_fixed_schedule_rendered"] = "PASS"
        else:
            checks["real_no_fixed_schedule_rendered"] = "NO_REAL_EXAMPLE"

        if ambiguous_sample:
            ambiguous = select_sample(ambiguous_sample)
            rows = find_rows(ambiguous)
            protected_rows = rows.filter(has=page.locator(
                '[data-action="toggle-schedule"][disabled]'))
            if protected_rows.count() < 1:
                raise AssertionError(
                    f"identity_ambiguous 真實課程沒有 disabled 課表操作：{ambiguous['course_id']}")
            row = protected_rows.first
            button = row.locator('[data-action="toggle-schedule"]')
            expect(button).to_be_disabled()
            expect(button).to_have_attribute("title", re.compile(r".+"))
            checks["real_identity_ambiguous_schedule_protected"] = "PASS"
        else:
            checks["real_identity_ambiguous_schedule_protected"] = "NO_REAL_EXAMPLE"

        page.locator("#semester-select").select_option(semester)
        expect(page.locator("#semester-select")).to_have_value(semester)
        expect(page.locator("#status-chip")).to_contain_text(f'{data["count"]:,}')
        first, second = samples["semester_a"], samples["semester_b"]
        first_key = select_key(first, semester)
        second_key = select_key(second, alternate_semester)
        if first_key == second_key:
            raise AssertionError("跨學期隔離範例意外使用相同快照 identity")
        row = find_rows(first)
        expect(row).to_have_count(1)
        row = row.first
        row.locator('[data-action="toggle-schedule"]').click()
        expect(row.locator('[data-action="toggle-schedule"]')).to_have_attribute(
            "data-selected", "false")
        favorite_button = row.locator('[data-action="toggle-favorite"]')
        favorite_button.click()
        expect(favorite_button).to_have_attribute("data-selected", "false")
        first_storage_key = "nutc.schedule.v4." + quote(first_key, safe="~()*!.'-")
        first_favorite_key = "nutc.favorites.v4." + quote(first_key, safe="~()*!.'-")
        first_values = page.evaluate(
            "(keys) => keys.map((key) => localStorage.getItem(key))",
            [first_storage_key, first_favorite_key])
        if first_values != ["1", "1"]:
            raise AssertionError(f"第一學期課表／收藏未以 snapshot key 持久化：{first_values}")
        semester_select = page.locator("#semester-select")
        semester_select.select_option(alternate_semester)
        expect(semester_select).to_have_value(alternate_semester)
        expect(page.locator("#status-chip")).to_contain_text(f'{alternate_data["count"]:,}')
        expect(page.locator("#schedule-container")).not_to_contain_text(first["course_name"])
        row = find_rows(second)
        expect(row).to_have_count(1)
        row = row.first
        row.locator('[data-action="toggle-schedule"]').click()
        expect(row.locator('[data-action="toggle-schedule"]')).to_have_attribute(
            "data-selected", "false")
        favorite_button = row.locator('[data-action="toggle-favorite"]')
        favorite_button.click()
        expect(favorite_button).to_have_attribute("data-selected", "false")
        second_storage_key = "nutc.schedule.v4." + quote(second_key, safe="~()*!.'-")
        second_favorite_key = "nutc.favorites.v4." + quote(second_key, safe="~()*!.'-")
        values = page.evaluate(
            "(keys) => keys.map((key) => localStorage.getItem(key))",
            [first_storage_key, first_favorite_key, second_storage_key, second_favorite_key])
        if values != ["1", "1", "1", "1"]:
            raise AssertionError(f"學期快照課表 localStorage 未隔離持久化：{values}")
        semester_select.select_option(semester)
        expect(semester_select).to_have_value(semester)
        expect(page.locator("#schedule-container")).to_contain_text(first["course_name"])
        expect(page.locator("#schedule-container")).not_to_contain_text(second["course_name"])
        checks["real_cross_semester_snapshot_localstorage_isolation"] = "PASS"
        storage_isolation = {
            "result": "PASS",
            "entries": [
                {"semester": semester, "snapshot_id": first["snapshot_id"],
                 "offering_id": first["offering_id"], "schedule_key": first_storage_key,
                 "favorites_key": first_favorite_key, "stored_values": values[:2]},
                {"semester": alternate_semester, "snapshot_id": second["snapshot_id"],
                 "offering_id": second["offering_id"], "schedule_key": second_storage_key,
                 "favorites_key": second_favorite_key, "stored_values": values[2:]},
            ],
        }

        if errors or http_errors or external_requests:
            raise AssertionError(
                f"品質驗收瀏覽器錯誤：page={errors}, http={http_errors}, external={external_requests}")
    finally:
        context.close()

    def example(course):
        if course is None:
            return None
        return {
            "semester": course.get("semester"),
            "course_id": course.get("course_id"),
            "course_name": course.get("course_name"),
            "snapshot_id": course.get("snapshot_id"),
            "offering_id": course.get("offering_id"),
            "identity_ambiguous": course.get("identity_ambiguous"),
            "parsed": course.get("parsed"),
            "raw_time": (course.get("raw") or {}).get("time"),
        }

    examples = {
        key: ({
            "semester": value["semester"],
            "course": example(value["course"]),
        } if key in {"parse_error", "no_schedule", "identity_ambiguous"} and value else
            example(value) if value else None)
        for key, value in samples.items()
    }
    examples["semester_a"]["semester"] = semester
    examples["semester_b"]["semester"] = alternate_semester
    return {
        "mode": "real_browser_real_published_database_no_api_mock",
        "checks": checks,
        "localstorage_isolation": storage_isolation,
        "examples": examples,
        "errors": {"page": errors, "http": http_errors, "external_requests": external_requests},
    }


def run_viewport(browser, label: str, viewport: dict, base: str, data: dict,
                 chosen: tuple[dict, dict, int, int], output: Path, manifest: dict,
                 capture_video: bool = True) -> Path | None:
    expect, _ = browser_api()
    video_dir = output / "original" / "acceptance" / label
    screenshot_dir = output / "screenshots" / label
    video_dir.mkdir(parents=True, exist_ok=True)
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport=viewport,
        record_video_dir=str(video_dir) if capture_video else None,
        record_video_size=viewport if capture_video else None,
        service_workers="block",
    )
    context.tracing.start(screenshots=True, snapshots=True, sources=True)
    page = context.new_page()
    errors: list[str] = []
    http_errors: list[str] = []
    api_calls: list[str] = []
    external_requests: list[str] = []
    def same_origin(route):
        url = urlparse(route.request.url)
        if f"{url.scheme}://{url.netloc}" != base:
            external_requests.append(route.request.url)
            route.abort()
        else:
            route.continue_()
    context.route("**/*", same_origin)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda response: (
        http_errors.append(f"{response.status} {response.url}") if response.status >= 400 else None
    ))
    page.on("request", lambda request: api_calls.append(request.url)
            if "/api/" in request.url else None)
    trace_path = output / "traces" / f"{label}-trace.zip"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    checks: list[str] = []

    def choose_course(course: dict):
        tab = "夜校課程" if course["division"] == "night" else "搜尋結果"
        page.get_by_role("button", name=tab, exact=True).click()
        page.locator("#keyword-input").fill(course["course_id"])
        row = page.locator("#course-table-body tr").filter(
            has=page.locator('[data-action="toggle-schedule"]')
        ).filter(has_text=course["course_id"])
        expect(row).to_have_count(1)
        return row

    try:
        first, second, day, period = chosen
        page.goto(base + "/?semester=" + data["semester"], wait_until="networkidle")
        expect(page.locator("#status-chip")).to_contain_text(f'{data["count"]:,}')
        expect(page.locator("#semester-select")).to_have_value(data["semester"])
        assert page.locator("#status-chip").inner_text().find("裝置時區") >= 0
        semester_select = page.locator("#semester-select")
        semester_values = semester_select.locator("option").evaluate_all(
            "(items) => items.map((item) => item.value)")
        other_semester = next((value for value in semester_values if value != data["semester"]), None)
        if other_semester is None:
            raise AssertionError("首頁沒有其他真實學期可供切換")
        semester_select.select_option(other_semester)
        expect(semester_select).to_have_value(other_semester)
        other_count = manifest["api_coverage"]["course_snapshot_counts"][other_semester]["count"]
        expect(page.locator("#status-chip")).to_contain_text(f"{other_count:,}")
        semester_select.select_option(data["semester"])
        expect(semester_select).to_have_value(data["semester"])
        expect(page.locator("#status-chip")).to_contain_text(f'{data["count"]:,}')
        checks.append("home_semester_switch_and_restore")
        page.screenshot(path=str(screenshot_dir / "00-viewport.png"))
        page.screenshot(path=str(screenshot_dir / "01-course-search-full.png"), full_page=True)
        if label == "desktop":
            featured = selectable_quality_sample(data["courses"])
            search = page.locator("#keyword-input")
            search.fill(featured["course_id"])
            row = page.locator("#course-table-body tr").filter(
                has=page.locator('[data-action="toggle-schedule"]')
            ).filter(has_text=featured["course_id"])
            expect(row).to_have_count(1)
            type_label = "必修" if featured.get("type") == "必" else "選修"
            type_filter = page.locator("#type-filter button").filter(has_text=type_label)
            expect(type_filter).to_be_visible()
            type_filter.click()
            expect(row).to_be_visible()
            expect(row).to_contain_text(featured["course_name"])
            expect(type_filter).to_have_attribute("aria-pressed", "true")
            page.screenshot(path=str(screenshot_dir / "01b-filtered-results.png"))
            manifest.setdefault("screenshot_evidence", {}).setdefault("desktop_filtered_results", {
                "path": str((screenshot_dir / "01b-filtered-results.png").relative_to(output)),
                "dimensions": list(viewport.values()),
                "course_id": featured["course_id"],
                "course_name": featured["course_name"],
                "filter": {"type": type_label, "active": True},
            })
        checks.append("real_course_cache_loaded")

        first_row = choose_course(first)
        first_row.locator('[data-action="toggle-schedule"]').click()
        expect(first_row.locator('[data-action="toggle-schedule"]')).to_have_attribute("data-selected", "false")
        first_row.locator('[data-action="toggle-favorite"]').click()
        expect(first_row.locator('[data-action="toggle-favorite"]')).to_have_attribute("data-selected", "false")
        page.get_by_role("button", name="我的收藏").click()
        expect(page.locator("#course-table-body tr")).to_contain_text(first["course_name"])
        page.get_by_role("button", name="搜尋結果").click()
        checks.append("search_add_schedule_and_favorite")

        second_row = choose_course(second)
        second_row.locator('[data-action="toggle-schedule"]').click()
        dialog = page.locator("#conflict-dialog")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text(f"星期{'一二三四五六日'[day - 1]}第{period}")
        expect(dialog).to_contain_text("衝堂")
        page.screenshot(path=str(screenshot_dir / "02-conflict-warning.png"))
        dialog.get_by_role("button", name="仍然加入").click()
        expect(page.locator("#stats-row")).to_contain_text("2")
        page.screenshot(path=str(screenshot_dir / "03-my-schedule.png"), full_page=True)
        remove_button = page.locator("#schedule-container button[data-remove-id]").first
        expect(remove_button).to_be_visible()
        remove_button.click()
        expect(page.locator("#stats-row")).to_contain_text("1")
        checks.append("remove_course_from_schedule")
        page.screenshot(path=str(screenshot_dir / "03b-course-removed.png"), full_page=True)
        checks.append("real_schedule_conflict_confirmed")

        page.get_by_role("link", name="本學期分析").click()
        expect(page.locator("#analysis-semester")).to_have_text(data["semester"])
        expect(page.locator("#analysis-count")).to_have_text(f'{data["count"]:,}')
        expect(page.locator("#analysis-heatmap table")).to_be_visible()
        expect(page.locator("#analysis-types")).to_be_visible()
        expect(page.locator("#analysis-categories")).to_be_visible()
        page.screenshot(path=str(screenshot_dir / "04-analysis.png"), full_page=True)
        page.get_by_role("button", name="名額使用率").click()
        checks.append("analysis_competition_heatmap_and_structure")

        page.get_by_role("link", name="歷年分析").click()
        expect(page.locator("#history-results")).to_contain_text("符合")
        page.get_by_role("button", name="統計總覽").click()
        expect(page.locator("#history-overview")).to_contain_text("快照覆蓋")
        select = page.locator("#history-semester")
        expect(select.locator("option").first).to_contain_text("全部學期")
        term_count = select.locator("option").count() - 1
        if term_count != len(manifest["semesters"]):
            raise AssertionError(f"歷史頁 UI 僅顯示 {term_count} 學期")
        page.screenshot(path=str(screenshot_dir / "05-history-overview.png"), full_page=True)
        checks.append("real_history_search_and_api_coverage_overview")

        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), label
        checks.append("no_page_horizontal_overflow")
        assert not errors, errors
        assert not http_errors, http_errors
        assert not external_requests, external_requests
        manifest["viewports"][label] = {
            "viewport": viewport,
            "viewport_aspect_ratio": f'{viewport["width"]}:{viewport["height"]}',
            "history_term_options": term_count,
            "checks": checks,
            "api_calls": api_calls,
            "page_errors": errors,
            "http_errors": http_errors,
            "external_requests_blocked": external_requests,
            "screenshots": [str(path.relative_to(output)) for path in sorted(screenshot_dir.glob("*.png"))],
        }
        context.tracing.stop(path=str(trace_path))
        manifest["viewports"][label]["trace"] = str(trace_path.relative_to(output))
    finally:
        context.close()
    if not capture_video:
        return None
    video = next(iter(sorted(video_dir.glob("*.webm"))), None)
    if video is None:
        raise AssertionError(f"{label} 瀏覽器原片未產生")
    return video


def run_full_backup(browser, base: str, semester: str, first: dict, second: dict,
                    conflict: tuple[int, int], output: Path, manifest: dict) -> Path:
    """Record one paced, continuous desktop journey across planner/history/analysis."""
    expect, _ = browser_api()
    video_dir = output / "original" / "full-backup-recording"
    video_dir.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport={"width": 1920, "height": 1080},
        record_video_dir=str(video_dir),
        record_video_size={"width": 1920, "height": 1080},
        service_workers="block",
    )
    page = context.new_page()
    errors: list[str] = []
    http_errors: list[str] = []
    external_requests: list[str] = []
    api_calls: list[str] = []
    cursor_points: list[dict] = []
    started = time.monotonic()

    def same_origin(route):
        url = urlparse(route.request.url)
        if f"{url.scheme}://{url.netloc}" != base:
            external_requests.append(route.request.url)
            route.abort()
        else:
            route.continue_()

    context.route("**/*", same_origin)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda response: (
        http_errors.append(f"{response.status} {response.url}") if response.status >= 400 else None
    ))
    page.on("request", lambda request: api_calls.append(request.url)
            if "/api/" in request.url else None)
    video = page.video

    def pause(ms: int = 2200):
        page.wait_for_timeout(ms)

    def point_to(locator, ms: int = 800):
        locator.scroll_into_view_if_needed()
        box = locator.bounding_box()
        if not box:
            raise AssertionError(f"Full backup locator is not visible: {locator}")
        x = min(max(box["x"] + box["width"] / 2, 1), 1918)
        y = min(max(box["y"] + box["height"] / 2, 1), 1078)
        page.mouse.move(x, y, steps=22)
        cursor_points.append({"t": round(time.monotonic() - started, 3),
                              "x": round(x, 1), "y": round(y, 1)})
        pause(ms)

    def click(locator, ms: int = 1700):
        point_to(locator)
        locator.click()
        pause(ms)

    try:
        # 1. Start with loaded real data and demonstrate switching semester.
        page.goto(f"{base}/?semester={semester}", wait_until="networkidle")
        expect(page.locator("#status-chip")).to_contain_text("已載入")
        expect(page.locator("#semester-select")).to_have_value(semester)
        pause(3000)
        semester_select = page.locator("#semester-select")
        semester_values = semester_select.locator("option").evaluate_all(
            "(items) => items.map((item) => item.value)")
        other = max((value for value in semester_values if value != semester), key=int)
        point_to(semester_select)
        semester_select.select_option(other)
        expect(semester_select).to_have_value(other)
        expect(page.locator("#status-chip")).to_contain_text(
            f'{manifest["api_coverage"]["course_snapshot_counts"][other]["count"]:,}')
        pause(2600)
        semester_select.select_option(semester)
        expect(semester_select).to_have_value(semester)
        expect(page.locator("#status-chip")).to_contain_text(f'{data_count(manifest):,}')
        pause(3200)

        # 2. Search by sequential typing, add two actual courses, show conflict,
        # then remove one from the schedule using the product controls.
        search = page.locator("#keyword-input")
        point_to(search)
        search.click()
        search.press_sequentially(first["course_id"], delay=110)
        row = page.locator("#course-table-body tr").filter(has_text=first["course_id"])
        expect(row).to_have_count(1)
        pause(2600)
        schedule_button = row.locator('[data-action="toggle-schedule"]')
        click(schedule_button)
        expect(page.locator("#stats-row")).to_contain_text("1")
        pause(2800)

        search = page.locator("#keyword-input")
        point_to(search)
        search.click()
        search.press("Control+A")
        search.press_sequentially(second["course_id"], delay=110)
        row = page.locator("#course-table-body tr").filter(has_text=second["course_id"])
        expect(row).to_have_count(1)
        pause(2500)
        click(row.locator('[data-action="toggle-schedule"]'), 2300)
        dialog = page.locator("#conflict-dialog")
        expect(dialog).to_be_visible()
        expect(dialog).to_contain_text(f"星期{'一二三四五六日'[conflict[0] - 1]}第{conflict[1]}")
        page.screenshot(path=str(output / "screenshots/desktop/full-backup-conflict.png"))
        pause(3800)
        click(dialog.get_by_role("button", name="仍然加入"), 2400)
        expect(page.locator("#stats-row")).to_contain_text("2")
        pause(2800)
        remove = page.locator("#schedule-container button[data-remove-id]").first
        click(remove, 1800)
        expect(page.locator("#stats-row")).to_contain_text("1")
        pause(3200)

        # 3. Explore actual history with a multi-semester condition and open a
        # detail whose rows show multiple real semesters.
        click(page.get_by_role("link", name="歷年分析"), 3500)
        expect(page.locator("#history-results")).to_contain_text("符合")
        pause(3400)
        click(page.locator("summary").filter(has_text="篩選條件"))
        minimum = page.locator("#history-min-semesters")
        values = minimum.locator("option").evaluate_all(
            "(items) => items.map((item) => item.value)")
        if "2" not in values:
            raise AssertionError("完整備援歷年探索沒有至少 2 學期條件")
        point_to(minimum)
        minimum.select_option("2")
        expect(page.locator("#history-results")).to_contain_text("符合")
        pause(4200)
        candidates = page.locator("#history-results button[data-result-index]")
        chosen_name = None
        detail_terms: list[str] = []
        for index in range(min(candidates.count(), 8)):
            candidate = page.locator("#history-results button[data-result-index]").nth(index)
            chosen_name = candidate.inner_text()
            click(candidate, 1900)
            detail = page.locator("#history-detail")
            expect(detail.locator("table tbody tr").first).to_be_visible()
            detail_terms = list(dict.fromkeys(
                detail.locator("table tbody tr td:nth-child(2)").all_inner_texts()))
            if len(detail_terms) >= 2:
                break
            click(page.locator("#history-back"), 1100)
        if len(detail_terms) < 2:
            raise AssertionError(f"完整備援詳情沒有跨學期資料：{chosen_name} / {detail_terms}")
        page.screenshot(path=str(output / "screenshots/desktop/full-backup-history-detail.png"),
                        full_page=True)
        pause(4600)
        page.mouse.wheel(0, 620)
        pause(3000)
        page.mouse.wheel(0, 620)
        pause(3000)
        click(page.locator("#history-back"), 1800)
        click(page.get_by_role("button", name="統計總覽"), 2300)
        expect(page.locator("#history-overview")).to_contain_text("快照覆蓋")
        overview_semester = page.locator("#history-semester")
        point_to(overview_semester)
        overview_semester.select_option(other)
        expect(page.locator("#history-overview")).to_contain_text(other)
        pause(3200)

        # 4. Show analysis ranking, heatmap, structure, then change semester.
        click(page.get_by_role("link", name="本學期分析"), 3000)
        expect(page.locator("#analysis-semester")).to_have_text(semester)
        expect(page.locator("#analysis-count")).to_be_visible()
        pause(2500)
        click(page.get_by_role("button", name="名額使用率"), 2100)
        expect(page.locator("#ranking-description")).to_contain_text("正數名額上限")
        expect(page.locator(".ranking-table")).to_be_visible()
        pause(2500)
        page.mouse.wheel(0, 650)
        expect(page.locator("#analysis-heatmap table")).to_be_visible()
        pause(2500)
        page.mouse.wheel(0, 650)
        expect(page.locator("#analysis-types")).to_be_visible()
        expect(page.locator("#analysis-categories")).to_be_visible()
        pause(3000)
        page.mouse.wheel(0, -1400)
        pause(1500)
        analysis_select = page.locator("#analysis-semester-select")
        point_to(analysis_select)
        analysis_select.select_option(other)
        expect(page.locator("#analysis-semester")).to_have_text(other)
        expect(page.locator("#analysis-count")).to_be_visible()
        pause(3000)
        assert not errors, errors
        assert not http_errors, http_errors
        assert not external_requests, external_requests
        duration_before_close = time.monotonic() - started
        if duration_before_close < 60:
            pause(int((60 - duration_before_close + 5) * 1000))
    finally:
        context.close()

    recording = next(iter(sorted(video_dir.glob("*.webm"))), None)
    if recording is None:
        raise AssertionError("完整備援 WebM 未產生")
    if duration_before_close < 60 or duration_before_close > 120:
        raise AssertionError(f"完整備援需 60–120 秒；實際錄製時間 {duration_before_close:.1f} 秒")
    cursor_sidecar = recording.with_suffix(".cursor.json")
    cursor_sidecar.write_text(json.dumps(cursor_points, indent=2), encoding="utf-8")
    manifest["full_backup_flow"] = {
        "url": f"{base}/?semester={semester}",
        "steps": [
            "loaded course data and semester switch/restore",
            "sequential course search, add schedule, real conflict confirmation, remove course",
            f"history explore min_semesters=2, detail {chosen_name}, terms={detail_terms}",
            "history overview semester switch",
            "analysis ranking, heatmap, course structure, semester switch",
        ],
        "recorded_wall_duration_seconds": round(duration_before_close, 2),
        "cursor_track_file": str(cursor_sidecar.relative_to(output)),
        "cursor_control_points": len(cursor_points),
        "api_calls": api_calls,
        "page_errors": errors,
        "http_errors": http_errors,
        "external_requests_blocked": external_requests,
    }
    return recording


def data_count(manifest: dict) -> int:
    return manifest["api_coverage"]["course_snapshot_counts"][
        manifest["dataset"]["semester"]]["count"]


def run_feature_clip(browser, feature: str, base: str, semester: str,
                     first: dict, second: dict, conflict: tuple[int, int], output: Path,
                     manifest: dict) -> Path:
    expect, _ = browser_api()
    video_dir = output / "original" / "clips" / feature
    video_dir.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(
        viewport={"width": 1920, "height": 1080},
        record_video_dir=str(video_dir),
        record_video_size={"width": 1920, "height": 1080},
        service_workers="block",
    )
    page = context.new_page()
    errors: list[str] = []
    http_errors: list[str] = []
    api_calls: list[str] = []
    external_requests: list[str] = []
    def same_origin(route):
        url = urlparse(route.request.url)
        if f"{url.scheme}://{url.netloc}" != base:
            external_requests.append(route.request.url)
            route.abort()
        else:
            route.continue_()
    context.route("**/*", same_origin)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda response: (
        http_errors.append(f"{response.status} {response.url}") if response.status >= 400 else None
    ))
    page.on("request", lambda request: api_calls.append(request.url)
            if "/api/" in request.url else None)
    video = page.video
    cursor_started = time.monotonic()
    cursor_points: list[dict] = []

    def pause(milliseconds: int = 1000):
        page.wait_for_timeout(milliseconds)

    def approach(locator, *, pause_after: int = 800):
        locator.scroll_into_view_if_needed()
        box = locator.bounding_box()
        if box:
            x = min(max(box["x"] + box["width"] / 2, 1), 1918)
            y = min(max(box["y"] + box["height"] / 2, 1), 1078)
            page.mouse.move(x, y, steps=18)
            cursor_points.append({
                "t": round(time.monotonic() - cursor_started, 3),
                "x": round(x, 1),
                "y": round(y, 1),
            })
            pause(pause_after)

    def click_slowly(locator):
        approach(locator)
        locator.click()
        pause(900)

    def scroll_read(delta: int = 560):
        page.mouse.wheel(0, delta)
        pause(1000)

    try:
        if feature == "planner":
            page.goto(f"{base}/?semester={semester}", wait_until="networkidle")
            expect(page.locator("#status-chip")).to_contain_text("已載入")
            pause(1200)
            search = page.locator("#keyword-input")
            approach(search)
            search.click()
            search.press_sequentially(first["course_id"], delay=95)
            pause(1200)
            row = page.locator("#course-table-body tr").filter(has_text=first["course_id"])
            expect(row).to_have_count(1)
            schedule_button = row.locator('[data-action="toggle-schedule"]')
            click_slowly(schedule_button)
            scroll_read(260)
            favorite_button = row.locator('[data-action="toggle-favorite"]')
            click_slowly(favorite_button)
            click_slowly(page.get_by_role("button", name="我的收藏"))
            expect(page.locator("#course-table-body")).to_contain_text(first["course_name"])
            pause(1500)
            click_slowly(page.get_by_role("button", name="搜尋結果"))
            search = page.locator("#keyword-input")
            approach(search)
            search.click()
            search.press("Control+A")
            search.press_sequentially(second["course_id"], delay=95)
            pause(1200)
            row = page.locator("#course-table-body tr").filter(has_text=second["course_id"])
            expect(row).to_have_count(1)
            click_slowly(row.locator('[data-action="toggle-schedule"]'))
            dialog = page.locator("#conflict-dialog")
            expect(dialog).to_be_visible()
            expect(dialog).to_contain_text(f"第{conflict[1]}")
            pause(1800)
            click_slowly(dialog.get_by_role("button", name="仍然加入"))
            expect(page.locator("#stats-row")).to_contain_text("2")
            pause(1600)
        elif feature == "analysis":
            page.goto(f"{base}/analysis.html?semester={semester}", wait_until="networkidle")
            expect(page.locator("#analysis-semester")).to_have_text(semester)
            expect(page.locator("#analysis-count")).to_be_visible()
            pause(1300)
            click_slowly(page.get_by_role("button", name="名額使用率"))
            expect(page.locator("#ranking-description")).to_contain_text("正數名額上限")
            expect(page.locator(".ranking-table")).to_be_visible()
            scroll_read(650)
            expect(page.locator("#analysis-heatmap table")).to_be_visible()
            pause(1000)
            scroll_read(610)
            expect(page.locator("#analysis-types")).to_be_visible()
            expect(page.locator("#analysis-categories")).to_be_visible()
            manifest.setdefault("clips", {}).setdefault("analysis", {})[
                "visible_sections"] = ["ranking-table", "analysis-heatmap", "analysis-types",
                                       "analysis-categories"]
            pause(1400)
            scroll_read(-1200)
            selector = page.locator("#analysis-semester-select")
            options = selector.locator("option")
            values = options.evaluate_all("(items) => items.map((item) => item.value)")
            previous_semesters = [value for value in values if value != semester]
            if not previous_semesters:
                raise AssertionError("分析頁沒有可切換的其他真實學期")
            previous_semester = max(previous_semesters, key=int)
            click_slowly(selector)
            selector.select_option(previous_semester)
            expect(page.locator("#analysis-semester")).to_have_text(previous_semester)
            expect(page.locator("#analysis-count")).to_be_visible()
            pause(5000)
            manifest.setdefault("clips", {}).setdefault("analysis", {})[
                "semester_switch"] = {"from": semester, "to": previous_semester}
        elif feature == "history":
            page.goto(base + "/history.html", wait_until="networkidle")
            expect(page.locator("#history-results")).to_contain_text("符合")
            pause(1300)
            filters = page.locator("summary").filter(has_text="篩選條件")
            click_slowly(filters)
            min_semesters = page.locator("#history-min-semesters")
            min_values = min_semesters.locator("option").evaluate_all(
                "(items) => items.map((item) => item.value)")
            if "2" not in min_values:
                raise AssertionError("探索篩選未提供至少兩學期條件")
            approach(min_semesters)
            min_semesters.select_option("2")
            expect(page.locator("#history-results")).to_contain_text("符合")
            pause(1800)
            buttons = page.locator("#history-results button[data-result-index]")
            candidate_count = buttons.count()
            history_screenshot = output / "screenshots" / "history"
            history_screenshot.mkdir(parents=True, exist_ok=True)
            if candidate_count < 1:
                raise AssertionError("31 期歷年探索篩選後沒有真實候選結果")
            click_slowly(filters)
            buttons.first.scroll_into_view_if_needed()
            expect(buttons.first).to_be_visible()
            page.screenshot(path=str(history_screenshot / "history-explore-results.png"))
            manifest.setdefault("screenshot_evidence", {}).setdefault("history_explore_results", {
                "path": str((history_screenshot / "history-explore-results.png").relative_to(output)),
                "dimensions": [1920, 1080],
                "minimum_semesters_filter": 2,
                "visible_candidate_count": candidate_count,
                "semester_coverage": 31,
            })
            selected_name = None
            detail_semesters: list[str] = []
            for index in range(min(candidate_count, 8)):
                button = page.locator("#history-results button[data-result-index]").nth(index)
                selected_name = button.inner_text()
                click_slowly(button)
                detail = page.locator("#history-detail")
                expect(detail.locator("table tbody tr").first).to_be_visible()
                detail_semesters = list(dict.fromkeys(
                    detail.locator("table tbody tr td:nth-child(2)").all_inner_texts()))
                if len(detail_semesters) >= 2:
                    break
                click_slowly(page.locator("#history-back"))
            if len(detail_semesters) < 2:
                raise AssertionError(
                    f"歷史詳情未呈現跨學期開課：{selected_name!r} / {detail_semesters}")
            expect(page.locator("#history-detail")).to_contain_text(selected_name)
            pause(1700)
            page.screenshot(
                path=str(history_screenshot / "history-cross-semester-detail-viewport.png"))
            page.screenshot(path=str(history_screenshot / "history-cross-semester-detail.png"),
                            full_page=True)
            scroll_read(420)
            manifest.setdefault("clips", {}).setdefault("history", {})[
                "exploration_detail"] = {
                    "minimum_semesters_filter": 2,
                    "course_name": selected_name,
                    "detail_semesters": detail_semesters,
                }
            click_slowly(page.locator("#history-back"))
            overview = page.get_by_role("button", name="統計總覽")
            click_slowly(overview)
            expect(page.locator("#history-overview")).to_contain_text("快照覆蓋")
            expect(page.locator("#history-semester option").first).to_contain_text("全部學期")
            term_count = page.locator("#history-semester option").count() - 1
            if term_count != 31:
                raise AssertionError(f"歷史總覽僅有 {term_count} 個學期選項")
            select = page.locator("#history-semester")
            click_slowly(select)
            select.select_option(semester)
            expect(page.locator("#history-overview")).to_contain_text(semester)
            pause(1500)
        else:
            raise ValueError(f"Unknown clip: {feature}")
        assert not errors, errors
        assert not http_errors, http_errors
        assert not external_requests, external_requests
    finally:
        context.close()
    path = Path(video.path())
    if not path.is_file():
        raise AssertionError(f"{feature} 錄影未產生")
    cursor_sidecar = path.with_suffix(".cursor.json")
    cursor_sidecar.write_text(json.dumps(cursor_points, indent=2), encoding="utf-8")
    clip_manifest = manifest.setdefault("clips", {}).setdefault(feature, {})
    clip_manifest.update({
        "explanation": {
            "planner": "搜尋課程、加入收藏／課表並確認真實時間衝堂",
            "analysis": "切換名額使用率、瀏覽時段與課程結構並切換學期",
            "history": "設定跨學期探索條件、開啟多學期詳情並切換總覽學期",
        }[feature],
        "cursor": {
            "visible_overlay": True,
            "movement": "Playwright mouse.move(steps=18), interpolated in encoded video",
            "control_points": cursor_points,
            "track_file": str(cursor_sidecar.relative_to(output)),
        },
        "api_calls": api_calls,
        "page_errors": errors,
        "http_errors": http_errors,
        "external_requests_blocked": external_requests,
    })
    return path


def image_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as image:
        header = image.read(24)
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"不是有效 PNG：{path}")
    import struct
    return struct.unpack(">II", header[16:24])


def media_info(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-show_entries", "stream=width,height", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    metadata = json.loads(result.stdout)
    stream = next((s for s in metadata.get("streams", []) if "width" in s), {})
    duration = float(metadata["format"]["duration"])
    return {"duration_seconds": round(duration, 3),
            "width": stream.get("width"), "height": stream.get("height")}


def write_cursor_png(path: Path) -> None:
    """Write a tiny white/black pointer sprite without adding a runtime dependency."""
    import struct
    import zlib

    width, height = 28, 40
    outer = [(1, 1), (2, 30), (9, 23), (17, 38), (23, 35), (15, 20), (27, 19)]
    inner = [(4, 5), (5, 25), (10, 20), (18, 34), (20, 33), (12, 18), (23, 17)]

    def inside(x, y, polygon):
        hit = False
        previous = polygon[-1]
        for current in polygon:
            if ((current[1] > y) != (previous[1] > y) and
                    x < (previous[0] - current[0]) * (y - current[1]) /
                    (previous[1] - current[1]) + current[0]):
                hit = not hit
            previous = current
        return hit

    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            if inside(x + 0.5, y + 0.5, inner):
                row.extend((255, 255, 255, 255))
            elif inside(x + 0.5, y + 0.5, outer):
                row.extend((20, 30, 45, 255))
            else:
                row.extend((0, 0, 0, 0))
        rows.append(bytes(row))

    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload +
                struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff))

    path.write_bytes(
        b"\x89PNG\r\n\x1a\n" +
        chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
        chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")
    )


def cursor_position_expression(points: list[dict], axis: str, scale: float) -> str:
    points = sorted(points, key=lambda point: point["t"])
    if not points:
        points = [{"t": 0, "x": 30, "y": 30}]
    if points[0]["t"] > 0:
        points.insert(0, {"t": 0, "x": 30, "y": 30})
    values = [point[axis] * scale for point in points]
    expression = f"{values[-1]:.2f}"
    for index in range(len(points) - 1, 0, -1):
        previous, current = points[index - 1], points[index]
        start, end = float(previous["t"]), float(current["t"])
        left, right = values[index - 1], values[index]
        if end <= start:
            continue
        interpolation = f"{left:.2f}+({right-left:.2f})*(t-{start:.3f})/{end-start:.3f}"
        expression = f"if(lt(t\\,{end:.3f})\\,{interpolation}\\,{expression})"
    return expression


def export_review_media(recordings: dict[str, Path], output: Path) -> dict:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("需要 ffmpeg 與 ffprobe 以輸出影片並驗證播放")
    review_dir = output / "review-frames"
    review_dir.mkdir(parents=True, exist_ok=True)
    media_dir = output / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    cursor_image = media_dir / "cursor.png"
    write_cursor_png(cursor_image)
    outputs = {}
    commands = []
    for label, original in recordings.items():
        stem = "full-backup" if label == "full-backup" else f"segment-{label}"
        stable_original = output / "original" / f"{stem}.webm"
        shutil.copy2(original, stable_original)
        mp4_path = media_dir / f"{stem}.mp4"
        mp4_command = [ffmpeg, "-y", "-i", str(stable_original), "-vf",
                       "scale=1280:-2:flags=lanczos", "-c:v", "libx264",
                       "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(mp4_path)]
        cursor_track = None
        if label in {"full-backup", "planner", "analysis", "history"}:
            cursor_track_path = original.with_suffix(".cursor.json")
            cursor_track = json.loads(cursor_track_path.read_text(encoding="utf-8"))
            content_offset = 6.0 if label == "full-backup" else 1.5
            cursor_track = [
                {**point, "t": round(max(0, point["t"] - content_offset), 3)}
                for point in cursor_track if point["t"] >= content_offset
            ]
            x_expr = cursor_position_expression(cursor_track, "x", 1.0)
            y_expr = cursor_position_expression(cursor_track, "y", 1.0)
            mp4_command = [
                ffmpeg, "-y",
                *(["-ss", f"{content_offset:.3f}"] if content_offset else []),
                "-i", str(stable_original), "-loop", "1", "-i", str(cursor_image),
                "-filter_complex",
                f"[1:v]scale=28:40,format=rgba[c];[0:v][c]overlay="
                f"x='{x_expr}':y='{y_expr}':eval=frame:shortest=1[v]",
                "-map", "[v]", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(mp4_path),
            ]
        subprocess.run(mp4_command, capture_output=True, text=True, check=True)
        commands.append(shlex.join(mp4_command))
        gif_path = None
        gif_info = None
        if label in {"planner", "analysis", "history"}:
            gif_path = media_dir / f"{stem}.gif"
            gif_command = [ffmpeg, "-y", "-i", str(mp4_path), "-vf",
                           "fps=8,scale=960:-2:flags=lanczos,split[s0][s1];"
                           "[s0]palettegen[p];[s1][p]paletteuse", str(gif_path)]
            subprocess.run(gif_command, capture_output=True, text=True, check=True)
            commands.append(shlex.join(gif_command))
        # Decode the entire original and derivative streams as a playback smoke test.
        media_paths = [stable_original, mp4_path]
        if gif_path:
            media_paths.append(gif_path)
        for path in media_paths:
            subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "null", "-"],
                           capture_output=True, text=True, check=True)
        info = media_info(mp4_path)
        if label in {"full-backup", "planner", "analysis", "history"} and (
                info["width"], info["height"]) != (1920, 1080):
            raise AssertionError(
                f"{label} MP4 應維持 1920x1080，實際 {info['width']}x{info['height']}")
        if gif_path:
            gif_info = media_info(gif_path)
            if (gif_info["width"], gif_info["height"]) != (960, 540):
                raise AssertionError(f"{label} GIF 應為 960x540，實際 {gif_info}")
        if label == "full-backup" and not 60 <= info["duration_seconds"] <= 120:
            raise AssertionError(
                f"完整備援影片需 60–120 秒，實際 {info['duration_seconds']} 秒")
        if label in {"planner", "analysis", "history"} and not (
                15 <= info["duration_seconds"] <= 40):
            raise AssertionError(
                f"{label} 簡報片段需 15–40 秒，實際 {info['duration_seconds']} 秒")
        frame_paths = []
        for moment, seconds in (("start", 0), ("middle", info["duration_seconds"] / 2),
                                ("end", max(0, info["duration_seconds"] - 0.5))):
            frame = review_dir / f"{stem}-{moment}.png"
            command = [ffmpeg, "-y", "-ss", f"{seconds:.3f}", "-i", str(mp4_path),
                       "-frames:v", "1", "-vf", "scale=960:-2", str(frame)]
            subprocess.run(command, capture_output=True, text=True, check=True)
            commands.append(shlex.join(command))
            frame_paths.append(str(frame.relative_to(output)))
        outputs[label] = {
            "original": str(stable_original.relative_to(output)),
            "mp4": str(mp4_path.relative_to(output)),
            "gif": str(gif_path.relative_to(output)) if gif_path else None,
            "duration_seconds": info["duration_seconds"],
            "dimensions": [info["width"], info["height"]],
            "gif_dimensions": [gif_info["width"], gif_info["height"]] if gif_info else None,
            "content_start_trim_seconds": (
                6.0 if label == "full-backup" else
                1.5 if label in {"planner", "analysis", "history"} else None),
            "content_start_trim_reason": (
                "trim actual startup/cache-loading frames only; retain untouched source WebM"
                if label == "full-backup" else None),
            "recommended_duration_seconds": (
                "60–120" if label == "full-backup" else
                "15–40" if label in {"planner", "analysis", "history"} else None),
            "duration_recommendation_met": (
                60 <= info["duration_seconds"] <= 120 if label == "full-backup" else
                15 <= info["duration_seconds"] <= 40 if label in {"planner", "analysis", "history"} else None
            ),
            "duration_note": (
                None if label not in {"full-backup", "planner", "analysis", "history"} or
                (60 <= info["duration_seconds"] <= 120 if label == "full-backup" else
                 15 <= info["duration_seconds"] <= 40) else
                f"片長 {info['duration_seconds']} 秒超出此素材建議範圍"
            ),
            "gif_duration_seconds": gif_info["duration_seconds"] if gif_info else None,
            "purpose": (
                {"planner": "簡報片段：真實搜尋、收藏／排課與衝堂確認",
                 "analysis": "簡報片段：排行、時段分布、課程結構與跨學期切換",
                 "history": "簡報片段：跨學期條件探索與課程詳情"}[label]
                if label in {"planner", "analysis", "history"} else
                "完整備援／桌面與手機瀏覽器流程原片")
            ,
            "cursor_overlay": label in {"full-backup", "planner", "analysis", "history"},
            "cursor_control_points": len(cursor_track) if cursor_track is not None else 0,
            "decoded_all_frames": True,
            "review_frames_start_middle_end": frame_paths,
        }
    return {"items": outputs, "commands": commands}


def main(argv=None) -> None:
    args = parse_args(argv)
    course_db = args.db.resolve()
    semesters = published_semesters(course_db)
    require_semester_count(semesters, args.expected_semesters)
    if args.check_only:
        print(json.dumps({"db": str(course_db), "published_semesters": semesters,
                          "count": len(semesters), "ready": True}, ensure_ascii=False, indent=2))
        return
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    output = ROOT / "artifacts/final-report" / run_id
    output.mkdir(parents=True, exist_ok=False)
    initial_hash = sha256(course_db)
    (output / "charts").mkdir()
    (output / "screenshots" / "desktop").mkdir(parents=True)
    (output / "screenshots" / "mobile").mkdir(parents=True)
    (output / "original" / "acceptance").mkdir(parents=True)
    (output / "original" / "clips").mkdir(parents=True)
    manifest: dict = {
        "run_id": run_id,
        "supersedes_void_candidate_runs": [
            "20261210T033002Z-1d3e2f10",
            "20261210T073232Z-8b0525df",
        ],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "command": command_line(sys.argv[1:] if argv is None else argv),
        "arguments": sys.argv[1:] if argv is None else argv,
        "program": {
            "git_commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                         capture_output=True, text=True, check=False).stdout.strip() or None,
            "working_tree_at_run_start": git_worktree_snapshot(),
            "frontend_and_script_sha256": {},
        },
        "real_database": {"path": str(course_db), "sha256_before": initial_hash},
        "semesters": semesters,
        "viewports": {},
        "charts": {
            "directory": "charts/",
            "status": "reserved_for_report_tools",
            "producer": "report_tools/ (implemented by user)",
            "expected_outputs": [
                "competition.{csv,json,svg,png}",
                "time-distribution.{csv,json,svg,png}",
                "course-structure.{csv,json,svg,png}",
            ],
        },
        "manual_review": {
            "status": "pending",
            "notes_file": "manual-review.md",
            "checklist": [
                "人工播放完整備援影片及三個片段",
                "檢查每段首／中／尾影格、繁體中文字與手機／桌面截圖",
                "記錄檢視人、日期、結果及需修正項目",
            ],
        },
    }
    for source in (ROOT / "frontend/index.html", ROOT / "frontend/analysis.html",
                   ROOT / "frontend/history.html", ROOT / "frontend/js/app.js",
                   ROOT / "frontend/js/analysis.js", ROOT / "frontend/js/history.js",
                   Path(__file__).resolve()):
        manifest["program"]["frontend_and_script_sha256"][str(source.relative_to(ROOT))] = sha256(source)
    from backend import app as backend_app
    from backend.db import CourseStore
    from backend.services import course_service

    course_service._default_service._store = CourseStore(db_path=str(course_db))
    # Use this same real snapshot DB for the history API's published-snapshot reader.
    backend_app.app.config["HISTORY_DB_PATH"] = None
    course_service._default_service.startup()
    server = make_server("127.0.0.1", 0, backend_app.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        # The numerically newest published semester is the course-planning and
        # analysis example. All 31 terms are independently verified above.
        semester = max(semesters, key=int)
        manifest["api_coverage"], data = validate_api_coverage(
            base, semesters, args.expected_semesters, semester)
        alternate_semester = next(value for value in semesters if value != semester)
        alternate_data = get_json(base, f"/api/courses?semester={alternate_semester}")
        manifest["tested_base_url"] = base
        manifest["tested_urls"] = [
            base + "/", base + "/analysis.html", base + "/history.html",
            base + "/api/semesters", base + "/api/history/summary",
            base + "/api/history/explore",
        ]
        manifest["network_policy"] = {
            "external_requests_attempted": 0,
            "external_cdn_http_requests": 0,
            "school_http_requests": 0,
            "external_requests_blocked": 0,
            "verification": "all browser contexts route-block non-localhost origins and fail on any attempt",
        }
        publication = get_json(base, f"/api/publication?semester={semester}")
        assert data["status"] == "ready" and data["semester"] == semester
        assert data["snapshot_id"] == publication["snapshot_id"]
        assert data["publication_version"] == publication["publication_version"]
        assert len(data["courses"]) == data["count"] > 0
        pair = conflict_pair(data["courses"])
        manifest["dataset"] = {
            "semester": data["semester"],
            "snapshot_id": data["snapshot_id"],
            "publication_version": data["publication_version"],
            "course_rows": data["count"],
            "selectable_rows": data["quality"]["selectable"],
            "ambiguous_rows": data["quality"]["ambiguous"],
            "conflict_pair": [pair[0]["course_id"], pair[1]["course_id"]],
            "conflict_slot": {"day": pair[2], "period": pair[3]},
        }
        recordings: dict[str, Path] = {}
        _, sync_playwright = browser_api()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                manifest["real_course_quality_acceptance"] = run_quality_acceptance(
                    browser, base, semester, data, alternate_semester, alternate_data,
                    manifest["api_coverage"]["real_course_quality_examples"], output)
                run_viewport(
                    browser, "desktop", {"width": 1920, "height": 1080},
                    base, data, pair, output, manifest, capture_video=False)
                recordings["mobile-acceptance"] = run_viewport(
                    browser, "mobile", {"width": 390, "height": 844},
                    base, data, pair, output, manifest)
                recordings["full-backup"] = run_full_backup(
                    browser, base, semester, pair[0], pair[1],
                    (pair[2], pair[3]), output, manifest)
                for feature in ("planner", "analysis", "history"):
                    recordings[feature] = run_feature_clip(
                        browser, feature, base, semester, pair[0], pair[1],
                        (pair[2], pair[3]), output, manifest)
            finally:
                browser.close()
        manifest.setdefault("screenshots", {})
        for viewport in ("desktop", "mobile"):
            paths = sorted((output / "screenshots" / viewport).glob("*.png"))
            manifest["screenshots"][viewport] = [
                {"path": str(path.relative_to(output)), "dimensions": image_dimensions(path)}
                for path in paths
            ]
        history_paths = sorted((output / "screenshots" / "history").glob("*.png"))
        manifest["screenshots"]["history"] = [
            {"path": str(path.relative_to(output)), "dimensions": image_dimensions(path)}
            for path in history_paths
        ]
        manifest["media"] = export_review_media(recordings, output)
        manifest["media"]["ffmpeg_version"] = subprocess.run(
            ["ffmpeg", "-version"], capture_output=True, text=True, check=True
        ).stdout.splitlines()[0]
        review_text = [
            f"# 人工素材檢視：{run_id}", "",
            f"- DB: `{course_db}`",
            f"- 學期數：{len(semesters)}",
            "- 結果：待人工檢視；本腳本僅確認 API 流程、中文 UI 斷言及影片可完整解碼。",
            "",
            "## 檢視清單",
            "- [ ] 播放 `media/full-backup.mp4` 完整備援影片。",
            "- [ ] 播放 `media/segment-planner.mp4`、`segment-analysis.mp4`、`segment-history.mp4`。",
            "- [ ] 檢查 `review-frames/` 各片段首／中／尾影格。",
            "- [ ] 檢查繁體中文、桌面 16:9 與手機截圖，以及 charts/ 外部報告工具輸出。",
            "- [ ] 記錄檢視人、日期、播放器／裝置、結果與需修正項目。",
            "",
            "## 人工記錄",
            "- 檢視人：",
            "- 日期：",
            "- 播放器／裝置：",
            "- 結果：",
            "- 備註：",
            "",
        ]
        (output / "manual-review.md").write_text("\n".join(review_text), encoding="utf-8")
        manifest["artifact_files"] = [
            {
                "path": str(path.relative_to(output)),
                "size_bytes": path.stat().st_size,
                "sha256": sha256(path),
            }
            for path in sorted(output.rglob("*"))
            if path.is_file() and path.name != "manifest.json"
        ]
    except Exception as exc:
        manifest["failure"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        server.shutdown()
        thread.join(timeout=5)
        final_hash = sha256(course_db)
        manifest["real_database"]["sha256_after"] = final_hash
        manifest["database_unchanged"] = initial_hash == final_hash
        manifest["finished_at"] = datetime.now(timezone.utc).isoformat()
        (output / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    assert manifest["database_unchanged"], "Acceptance run modified the SQLite database"
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"Artifacts: {output}")


if __name__ == "__main__":
    try:
        main()
    except DatasetNotReady as exc:
        print(f"PRECHECK FAILED: {exc}", file=sys.stderr)
        raise SystemExit(2) from None

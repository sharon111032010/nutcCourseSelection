"""In-memory course cache, backed by a SQLite snapshot on disk.

The cache is populated by crawling the live public course site and kept
in process memory for serving; every successful crawl is also persisted
to backend/db.py so a restart can seed the cache from the last-known-good
snapshot instead of recrawling (see startup()). Call refresh_async() to
(re)populate it; get_state() reads the current in-memory snapshot. A lock
guards the in-memory state so a refresh running in its background thread
can't hand a reader a half-updated list.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from backend import config, db
from backend.crawler.cleaner import clean_course
from backend.crawler.crawler import NutcCrawler

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))

_lock = threading.Lock()
_state = {
    "status": "empty",  # empty | loading | ready | error
    "semester": config.SEMESTER,
    "source": config.course_list_url(config.SEMESTER),
    "updated_at": None,
    "count": 0,
    "courses": [],
    "duplicate_skipped": 0,
    "parse_error_count": 0,
    "error": None,
}

# Cached for the life of the process — the semester dropdown only changes
# when the school publishes a new term, not worth re-fetching every call.
_semester_options_cache = None


def get_state():
    """Returns a shallow copy of the current cache snapshot."""
    with _lock:
        return dict(_state)


def get_semester_options():
    """Returns the school's own semester dropdown options, scraped live
    (and cached for this process) so newly published semesters appear
    without a code change here."""
    global _semester_options_cache
    if _semester_options_cache is None:
        crawler = NutcCrawler(sem=_state["semester"])
        try:
            _semester_options_cache = crawler.fetch_semester_options()
        except Exception:
            logger.exception("無法取得學期清單")
            return []
    return _semester_options_cache


def _crawl_division(sem, division):
    """Crawls one division's full course list. Returns the raw rows, or
    None if this division couldn't be crawled at all (logged, not
    raised) — the caller skips a failed division rather than aborting
    the whole refresh, same philosophy as crawl_all() skipping a single
    failed class."""
    crawler = NutcCrawler(sem=sem, division=division)
    try:
        return crawler.crawl_all()
    except ValueError as exc:
        # Most commonly: a semester code that isn't in the school's own
        # clsno data yet (not published, or simply doesn't exist).
        logger.warning("division %s, semester %s unavailable: %s", division, sem, exc)
        return None
    except Exception:
        logger.exception("division %s 課程快取刷新失敗", division)
        return None


def _run_refresh(sem):
    logger.info("開始刷新 %s 學期課程快取...", sem)

    courses = []
    seen_ids = set()
    duplicate_count = 0
    parse_error_count = 0
    any_division_succeeded = False

    for division in config.DIVISIONS:
        raw_rows = _crawl_division(sem, division)
        if raw_rows is None:
            continue
        any_division_succeeded = True

        for raw in raw_rows:
            course = clean_course(raw, sem, division)
            course_id = course["course_id"]
            if course_id in seen_ids:
                duplicate_count += 1
                continue
            seen_ids.add(course_id)
            if course["parsed"]["parse_error"]:
                parse_error_count += 1
            courses.append(course)

    if not any_division_succeeded:
        error_msg = f"找不到 {sem} 學期的課程資料，可能尚未公布或學期代碼不正確。"
        with _lock:
            _state["status"] = "error"
            _state["error"] = error_msg
        _record_failed_run_safe(sem, error_msg)
        return

    updated_at = datetime.now(TAIPEI_TZ).isoformat()
    with _lock:
        _state.update(
            {
                "status": "ready",
                "semester": sem,
                "source": config.course_list_url(sem),
                "updated_at": updated_at,
                "count": len(courses),
                "courses": courses,
                "duplicate_skipped": duplicate_count,
                "parse_error_count": parse_error_count,
                "error": None,
            }
        )
    logger.info("課程快取刷新完成，共 %d 門課程", len(courses))

    try:
        db.save_snapshot(sem, courses, duplicate_count, parse_error_count, updated_at)
    except Exception:
        logger.exception("寫入課程快取資料庫時發生錯誤")


def _record_failed_run_safe(sem, error_msg):
    try:
        db.record_failed_run(sem, error_msg, datetime.now(TAIPEI_TZ).isoformat())
    except Exception:
        logger.exception("寫入爬取失敗記錄時發生錯誤")


def refresh_async(sem=None):
    """Starts a background crawl to repopulate the cache — for the
    currently active semester by default, or a different one to switch
    semesters. Returns False without starting a second crawl if one is
    already running. Clears the visible course list immediately so a
    semester switch never shows the old semester's courses tagged with
    the new semester label while the new crawl is still running."""
    with _lock:
        if _state["status"] == "loading":
            return False
        sem = sem or _state["semester"]
        _state["status"] = "loading"
        _state["semester"] = sem
        _state["source"] = config.course_list_url(sem)
        _state["courses"] = []
        _state["count"] = 0
        _state["duplicate_skipped"] = 0
        _state["parse_error_count"] = 0
        _state["error"] = None

    thread = threading.Thread(target=_run_refresh, args=(sem,), daemon=True)
    thread.start()
    return True


def startup():
    """Process-start entry point. Seeds the in-memory cache from the DB's
    last-known-good snapshot for the current semester if one exists (the
    restart case — serves immediately, no recrawl). Falls back to
    refresh_async() when nothing is cached yet (first-ever run). Does not
    start a background refresh after a successful DB seed — the cache
    stays as-is until a manual refresh, a semester switch, or the next
    restart."""
    with _lock:
        sem = _state["semester"]

    try:
        snapshot = db.load_latest_snapshot(sem)
    except Exception:
        logger.exception("讀取快取資料庫失敗，改為即時爬取")
        snapshot = None

    if snapshot is None:
        refresh_async()
        return

    with _lock:
        _state.update(
            {
                "status": "ready",
                "semester": sem,
                "source": config.course_list_url(sem),
                "error": None,
                **snapshot,
            }
        )
    logger.info(
        "已從資料庫還原 %s 學期快取，共 %d 門課程（%s）",
        sem,
        snapshot["count"],
        snapshot["updated_at"],
    )

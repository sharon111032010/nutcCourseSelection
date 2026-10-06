"""In-memory course cache.

The cache is populated by crawling the live public course site — the
result is held only in process memory, never written to disk. Call
refresh_async() to (re)populate it; get_state() reads the current
snapshot. A lock guards both so a refresh running in its background
thread can't hand a reader a half-updated list.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from backend import config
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


def _run_refresh(sem):
    logger.info("開始刷新 %s 學期課程快取...", sem)
    crawler = NutcCrawler(sem=sem)

    try:
        raw_rows = crawler.crawl_all()
    except ValueError as exc:
        # Most commonly: a semester code that isn't in the school's own
        # clsno data yet (not published, or simply doesn't exist).
        logger.warning("semester %s unavailable: %s", sem, exc)
        with _lock:
            _state["status"] = "error"
            _state["error"] = f"找不到 {sem} 學期的課程資料，可能尚未公布或學期代碼不正確。"
        return
    except Exception:
        logger.exception("課程快取刷新失敗")
        with _lock:
            _state["status"] = "error"
            _state["error"] = "爬取課程資料時發生錯誤，請查看伺服器日誌。"
        return

    courses = []
    seen_ids = set()
    duplicate_count = 0
    parse_error_count = 0

    for raw in raw_rows:
        course = clean_course(raw, sem)
        course_id = course["course_id"]
        if course_id in seen_ids:
            duplicate_count += 1
            continue
        seen_ids.add(course_id)
        if course["parsed"]["parse_error"]:
            parse_error_count += 1
        courses.append(course)

    with _lock:
        _state.update(
            {
                "status": "ready",
                "semester": sem,
                "source": config.course_list_url(sem),
                "updated_at": datetime.now(TAIPEI_TZ).isoformat(),
                "count": len(courses),
                "courses": courses,
                "duplicate_skipped": duplicate_count,
                "parse_error_count": parse_error_count,
                "error": None,
            }
        )
    logger.info("課程快取刷新完成，共 %d 門課程", len(courses))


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

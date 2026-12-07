"""In-memory course cache, backed by a SQLite snapshot on disk.

The cache is populated by crawling the live public course site and kept
in process memory for serving; every successful crawl is also persisted
via a backend.db.CourseStore so a restart can seed the cache from the
last-known-good snapshot instead of recrawling (see startup()). Call
refresh_async() to (re)populate it; get_state() reads the current
in-memory snapshot. A lock guards the in-memory state so a refresh
running in its background thread can't hand a reader a half-updated
list.

CourseCacheService takes the store and the crawler factory as
constructor arguments (defaulting to the real ones) so tests can drive
the whole refresh flow against a fake crawler and a temporary database.
The module-level functions at the bottom are thin wrappers around a
default instance, which is what backend/app.py uses.
"""

import logging
import threading
from datetime import datetime, timedelta, timezone

from backend import config
from backend.crawler.cleaner import clean_course
from backend.crawler.crawler import NutcCrawler
from backend.db import CourseStore

logger = logging.getLogger(__name__)

TAIPEI_TZ = timezone(timedelta(hours=8))


class CourseCacheService:
    def __init__(self, store=None, crawler_factory=None, semester=None):
        self._store = store if store is not None else CourseStore()
        self._crawler_factory = crawler_factory if crawler_factory is not None else NutcCrawler
        sem = semester or config.SEMESTER
        self._lock = threading.Lock()
        self._state = {
            "status": "empty",  # empty | loading | ready | error
            "semester": sem,
            "source": config.course_list_url(sem),
            "updated_at": None,
            "count": 0,
            "courses": [],
            "duplicate_skipped": 0,
            "parse_error_count": 0,
            "error": None,
        }
        # Cached for the life of the instance — the semester dropdown only
        # changes when the school publishes a new term, not worth
        # re-fetching every call.
        self._semester_options_cache = None

    def get_state(self):
        """Returns a shallow copy of the current cache snapshot."""
        with self._lock:
            return dict(self._state)

    def get_semester_options(self):
        """Returns the school's own semester dropdown options, scraped live
        (and cached for this instance) so newly published semesters appear
        without a code change here."""
        if self._semester_options_cache is None:
            crawler = self._crawler_factory(sem=self._current_semester())
            try:
                self._semester_options_cache = crawler.fetch_semester_options()
            except Exception:
                logger.exception("無法取得學期清單")
                return []
        return self._semester_options_cache

    def _current_semester(self):
        with self._lock:
            return self._state["semester"]

    def _crawl_division(self, sem, division):
        """Crawls one division's full course list. Returns the raw rows, or
        None if this division couldn't be crawled at all (logged, not
        raised) — the caller skips a failed division rather than aborting
        the whole refresh, same philosophy as crawl_all() skipping a single
        failed class."""
        crawler = self._crawler_factory(sem=sem, division=division)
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

    def _collect_courses(self, sem):
        """Crawls every division, cleans and dedupes the rows. Returns
        {"courses", "duplicate_skipped", "parse_error_count"}, or None if
        no division could be crawled at all (nothing usable to report)."""
        courses = []
        seen_ids = set()
        duplicate_count = 0
        parse_error_count = 0
        any_division_succeeded = False

        for division in config.DIVISIONS:
            raw_rows = self._crawl_division(sem, division)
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
            return None
        return {
            "courses": courses,
            "duplicate_skipped": duplicate_count,
            "parse_error_count": parse_error_count,
        }

    def _run_refresh(self, sem):
        logger.info("開始刷新 %s 學期課程快取...", sem)

        collected = self._collect_courses(sem)
        if collected is None:
            error_msg = f"找不到 {sem} 學期的課程資料，可能尚未公布或學期代碼不正確。"
            with self._lock:
                self._state["status"] = "error"
                self._state["error"] = error_msg
            self._record_failed_run_safe(sem, error_msg)
            return

        courses = collected["courses"]
        updated_at = datetime.now(TAIPEI_TZ).isoformat()
        with self._lock:
            self._state.update(
                {
                    "status": "ready",
                    "semester": sem,
                    "source": config.course_list_url(sem),
                    "updated_at": updated_at,
                    "count": len(courses),
                    "courses": courses,
                    "duplicate_skipped": collected["duplicate_skipped"],
                    "parse_error_count": collected["parse_error_count"],
                    "error": None,
                }
            )
        logger.info("課程快取刷新完成，共 %d 門課程", len(courses))

        try:
            self._store.save_snapshot(
                sem, courses, collected["duplicate_skipped"], collected["parse_error_count"], updated_at
            )
        except Exception:
            logger.exception("寫入課程快取資料庫時發生錯誤")

    def _record_failed_run_safe(self, sem, error_msg):
        try:
            self._store.record_failed_run(sem, error_msg, datetime.now(TAIPEI_TZ).isoformat())
        except Exception:
            logger.exception("寫入爬取失敗記錄時發生錯誤")

    def refresh_async(self, sem=None):
        """Starts a background crawl to repopulate the cache — for the
        currently active semester by default, or a different one to switch
        semesters. Returns False without starting a second crawl if one is
        already running. Clears the visible course list immediately so a
        semester switch never shows the old semester's courses tagged with
        the new semester label while the new crawl is still running."""
        with self._lock:
            if self._state["status"] == "loading":
                return False
            sem = sem or self._state["semester"]
            self._state["status"] = "loading"
            self._state["semester"] = sem
            self._state["source"] = config.course_list_url(sem)
            self._state["courses"] = []
            self._state["count"] = 0
            self._state["duplicate_skipped"] = 0
            self._state["parse_error_count"] = 0
            self._state["error"] = None

        thread = threading.Thread(target=self._run_refresh, args=(sem,), daemon=True)
        thread.start()
        return True

    def startup(self):
        """Process-start entry point. Seeds the in-memory cache from the
        store's last-known-good snapshot for the current semester if one
        exists (the restart case — serves immediately, no recrawl). Falls
        back to refresh_async() when nothing is cached yet (first-ever
        run). Does not start a background refresh after a successful DB
        seed — the cache stays as-is until a manual refresh, a semester
        switch, or the next restart."""
        sem = self._current_semester()

        try:
            snapshot = self._store.load_latest_snapshot(sem)
        except Exception:
            logger.exception("讀取快取資料庫失敗，改為即時爬取")
            snapshot = None

        if snapshot is None:
            self.refresh_async()
            return

        with self._lock:
            self._state.update(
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


_default_service = CourseCacheService()


def get_state():
    return _default_service.get_state()


def get_semester_options():
    return _default_service.get_semester_options()


def refresh_async(sem=None):
    return _default_service.refresh_async(sem)


def startup():
    _default_service.startup()

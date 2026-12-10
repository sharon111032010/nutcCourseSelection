"""Semester-scoped SQLite reads and explicitly requested fenced updates."""
import logging
import threading
from datetime import datetime, timezone

from backend import config
from backend.collector_lock import CollectorBusy, CollectorLock
from backend.course_observations import classify, diagnose
from backend.crawler.cleaner import clean_course
from backend.crawler.crawler import NutcCrawler
from backend.db import CourseStore

logger = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat()


class CourseCacheService:
    def __init__(self, store=None, crawler_factory=None):
        self._store = store if store is not None else CourseStore()
        self._crawler_factory = crawler_factory if crawler_factory is not None else NutcCrawler

    def snapshot(self, semester):
        return self._store.load_latest_snapshot(semester)

    def publication(self, semester):
        return self._store.load_publication(semester)

    def semesters(self):
        return self._store.list_semesters()

    def start_update(self, semester):
        lock = CollectorLock()
        try:
            lock.acquire()
        except CollectorBusy:
            return None
        try:
            job_id = self._store.start_job(semester, now())
            if job_id is None:
                lock.release()
                return None
            def run_locked():
                try:
                    self._run_update(job_id, semester)
                finally:
                    lock.release()
            try:
                threading.Thread(target=run_locked, daemon=True).start()
            except Exception as exc:
                self._store.finish_job(job_id, [], {}, now(), error=str(exc))
                raise
        except BaseException:
            lock.release()
            raise
        return job_id

    def job(self, job_id):
        return self._store.get_job(job_id)

    def _run_update(self, job_id, semester):
        observations = []
        report = {}
        def append_rows(rows, division):
            for item in rows:
                try:
                    clean = clean_course(item["raw"], semester, division)
                except Exception:
                    observations.append({"semester": semester, "raw": item["raw"],
                                         "clean": {"division": division},
                                         "provenance": item["provenance"]})
                    raise
                observations.append({"semester": semester, "raw": item["raw"], "clean": clean,
                                     "provenance": item["provenance"]})
        try:
            for division in config.DIVISIONS:
                crawler = self._crawler_factory(sem=semester, division=division)
                try:
                    rows = crawler.crawl_observations()
                except (Exception, KeyboardInterrupt):
                    append_rows(getattr(crawler, "observations", []), division)
                    raise
                if not rows:
                    raise ValueError(f"{division}: no validated rows")
                append_rows(rows, division)
            report = diagnose(observations)
            report["classification"] = classify(observations)
            self._store.finish_job(job_id, observations, report, now())
        except (Exception, KeyboardInterrupt) as exc:
            logger.exception("更新 %s 失敗", semester)
            try:
                if observations and not report:
                    report = diagnose(observations)
                    report["classification"] = classify(observations, complete=False)
                self._store.finish_job(job_id, observations, report, now(), error=str(exc) or type(exc).__name__)
            except Exception:
                # A failed write must never turn the job into a success.
                logger.exception("無法記錄更新失敗；工作需要人工檢查")
            if isinstance(exc, KeyboardInterrupt):
                raise

    def startup(self):
        """No network access and no schema changes at process startup."""


_default_service = CourseCacheService()


def startup():
    _default_service.startup()

"""SQLite persistence for the crawled course cache.

Stores the latest crawl snapshot per semester (so a restart can serve
last-known-good data immediately instead of recrawling) plus an
append-only log of every crawl attempt, successful or not (so history
across semesters survives for later comparison/analysis). This persists
crawled course data only — user schedule/favorites/filters stay in
browser localStorage (frontend/js/storage.js), untouched by this module.

CourseStore is instantiated with an explicit file path (defaulting to
DB_PATH) so tests can point it at a temporary database. Every method
opens and closes its own short-lived connection. There is only ever one
writer at a time (CourseCacheService.refresh_async refuses to start a
second crawl while one is already running) and the one read path
(load_latest_snapshot, via CourseCacheService.startup()) only runs once,
on the main thread, before any Flask request thread exists — so
per-call connections are the simple choice here, not just a defensive one.
"""

import json
import os
import sqlite3

from backend import config

DB_PATH = os.path.join(config.DATA_DIR, "courses.db")


class CourseStore:
    def __init__(self, db_path=None):
        self.db_path = DB_PATH if db_path is None else db_path

    def _connect(self):
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE IF NOT EXISTS courses ("
            "semester TEXT NOT NULL, course_id TEXT NOT NULL, data TEXT NOT NULL, "
            "PRIMARY KEY (semester, course_id))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS crawl_runs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, semester TEXT NOT NULL, "
            "status TEXT NOT NULL, count INTEGER NOT NULL, "
            "duplicate_skipped INTEGER NOT NULL, parse_error_count INTEGER NOT NULL, "
            "error TEXT, finished_at TEXT NOT NULL)"
        )
        return conn

    def save_snapshot(self, semester, courses, duplicate_skipped, parse_error_count, finished_at):
        """Overwrites the stored snapshot for `semester` with `courses` (the
        already-deduped list of clean_course() dicts) and appends a
        status='ready' crawl_runs row, in one transaction — so the two can
        never disagree about what the latest successful crawl produced."""
        conn = self._connect()
        try:
            with conn:
                conn.execute("DELETE FROM courses WHERE semester = ?", (semester,))
                conn.executemany(
                    "INSERT INTO courses (semester, course_id, data) VALUES (?, ?, ?)",
                    [(semester, c["course_id"], json.dumps(c, ensure_ascii=False)) for c in courses],
                )
                conn.execute(
                    "INSERT INTO crawl_runs "
                    "(semester, status, count, duplicate_skipped, parse_error_count, error, finished_at) "
                    "VALUES (?, 'ready', ?, ?, ?, NULL, ?)",
                    (semester, len(courses), duplicate_skipped, parse_error_count, finished_at),
                )
        finally:
            conn.close()

    def record_failed_run(self, semester, error, finished_at):
        """Appends a status='error' crawl_runs row only. Never touches the
        courses table, so a previously-good cached snapshot for `semester`
        survives a later failed re-crawl untouched."""
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO crawl_runs "
                    "(semester, status, count, duplicate_skipped, parse_error_count, error, finished_at) "
                    "VALUES (?, 'error', 0, 0, 0, ?, ?)",
                    (semester, error, finished_at),
                )
        finally:
            conn.close()

    def load_latest_snapshot(self, semester):
        """Returns {"courses", "count", "duplicate_skipped",
        "parse_error_count", "updated_at"} for the most recent successful
        crawl of `semester`, or None if there isn't one yet."""
        conn = self._connect()
        try:
            run = conn.execute(
                "SELECT count, duplicate_skipped, parse_error_count, finished_at "
                "FROM crawl_runs WHERE semester = ? AND status = 'ready' "
                "ORDER BY id DESC LIMIT 1",
                (semester,),
            ).fetchone()
            if run is None:
                return None
            rows = conn.execute("SELECT data FROM courses WHERE semester = ?", (semester,)).fetchall()
            return {
                "courses": [json.loads(r["data"]) for r in rows],
                "count": run["count"],
                "duplicate_skipped": run["duplicate_skipped"],
                "parse_error_count": run["parse_error_count"],
                "updated_at": run["finished_at"],
            }
        finally:
            conn.close()

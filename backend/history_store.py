"""Independent historical course storage.

The default snapshot key is ``current``: saving it again atomically replaces
that semester's contents, rather than accumulating duplicate offerings. Other
keys can be used for independently retained snapshots. Runs are append-only;
their snapshot reference identifies a mutable snapshot key, not its revision.

Only explicitly supplied identity keys are linked across semesters. A course
ID, name, or any other field is never used to infer an identity.
"""

import json
import os
import sqlite3

from backend import config

DB_PATH = os.path.join(config.DATA_DIR, "history_courses.db")


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class HistoryStore:
    def __init__(self, db_path=None):
        self.db_path = os.fspath(DB_PATH if db_path is None else db_path)
        if not self.db_path or self.db_path == ":memory:":
            raise ValueError("history database must be a separate file")
        real_path = os.path.realpath(self.db_path)
        forbidden = os.path.join(config.DATA_DIR, "courses.db")
        if (
            os.path.basename(self.db_path).lower() == "courses.db"
            or os.path.basename(real_path).lower() == "courses.db"
            or (
                os.path.exists(real_path)
                and os.path.exists(forbidden)
                and os.path.samefile(real_path, forbidden)
            )
        ):
            raise ValueError("courses.db cannot be used for history storage")

    def _connect(self):
        # Recheck paths because an existing path may have become a symlink.
        real_path = os.path.realpath(self.db_path)
        forbidden = os.path.join(config.DATA_DIR, "courses.db")
        if os.path.basename(real_path).lower() == "courses.db" or (
            os.path.exists(real_path)
            and os.path.exists(forbidden)
            and os.path.samefile(real_path, forbidden)
        ):
            raise ValueError("courses.db cannot be used for history storage")
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS identities (
                    identity_key TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY,
                    semester TEXT NOT NULL,
                    snapshot_key TEXT NOT NULL,
                    UNIQUE (semester, snapshot_key)
                );
                CREATE TABLE IF NOT EXISTS offerings (
                    id INTEGER PRIMARY KEY,
                    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
                    course_id TEXT NOT NULL,
                    identity_key TEXT REFERENCES identities(identity_key),
                    course_name TEXT,
                    teacher TEXT,
                    division TEXT,
                    course_type TEXT,
                    credits REAL,
                    hours REAL,
                    students INTEGER,
                    capacity_min INTEGER,
                    capacity_max INTEGER,
                    source_url TEXT,
                    fetched_at TEXT,
                    validation_status TEXT,
                    parse_status TEXT,
                    raw_json TEXT NOT NULL,
                    clean_json TEXT NOT NULL,
                    UNIQUE (snapshot_id, course_id),
                    UNIQUE (snapshot_id, id)
                );
                CREATE TABLE IF NOT EXISTS classes (
                    id INTEGER PRIMARY KEY,
                    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
                    division TEXT NOT NULL,
                    code TEXT NOT NULL,
                    name TEXT,
                    UNIQUE (snapshot_id, division, code),
                    UNIQUE (snapshot_id, id)
                );
                CREATE TABLE IF NOT EXISTS offering_classes (
                    snapshot_id INTEGER NOT NULL,
                    offering_id INTEGER NOT NULL,
                    class_id INTEGER NOT NULL,
                    PRIMARY KEY (offering_id, class_id),
                    FOREIGN KEY (snapshot_id, offering_id)
                        REFERENCES offerings(snapshot_id, id) ON DELETE CASCADE,
                    FOREIGN KEY (snapshot_id, class_id)
                        REFERENCES classes(snapshot_id, id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS history_runs (
                    id INTEGER PRIMARY KEY,
                    semester TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('ready', 'error')),
                    snapshot_id INTEGER REFERENCES snapshots(id),
                    started_at TEXT,
                    finished_at TEXT NOT NULL,
                    offering_count INTEGER NOT NULL,
                    validation_status TEXT,
                    parse_status TEXT,
                    source_url TEXT,
                    error TEXT,
                    details_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS history_runs_semester_idx
                    ON history_runs (semester, id);
                """
            )
            return conn
        except Exception:
            conn.close()
            raise

    def save_snapshot(
        self, semester, offerings, finished_at, *, snapshot_key="current",
        started_at=None, validation_status=None, parse_status=None,
        source_url=None, details=None,
    ):
        """Replace one semester/key snapshot and append a successful run.

        ``offerings`` is an iterable of dictionaries with ``raw`` and ``clean``
        dictionaries. ``clean["course_id"]`` is required and must be unique
        within this snapshot. Each may additionally have ``classes`` (a list
        of {division, code, name}), ``identity_key``, ``source_url``,
        ``fetched_at``, ``validation_status`` and ``parse_status``. Class
        division and code are required. URL defaults to clean.source_url.
        Times and statuses are caller-provided strings; nothing is inferred.

        Returns the run ID. An exception rolls back both the replacement and
        the run; the caller may separately record the failure.
        """
        if not semester or not snapshot_key or not finished_at:
            raise ValueError("semester, snapshot_key and finished_at are required")
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    "INSERT INTO snapshots (semester, snapshot_key) VALUES (?, ?) "
                    "ON CONFLICT (semester, snapshot_key) DO NOTHING",
                    (semester, snapshot_key),
                )
                snapshot_id = conn.execute(
                    "SELECT id FROM snapshots WHERE semester = ? AND snapshot_key = ?",
                    (semester, snapshot_key),
                ).fetchone()["id"]
                conn.execute("DELETE FROM offerings WHERE snapshot_id = ?", (snapshot_id,))
                conn.execute("DELETE FROM classes WHERE snapshot_id = ?", (snapshot_id,))
                count = 0
                for item in offerings:
                    raw, clean = item["raw"], item["clean"]
                    if not isinstance(raw, dict) or not isinstance(clean, dict):
                        raise ValueError("raw and clean must be dictionaries")
                    course_id = clean["course_id"]
                    if not isinstance(course_id, str) or not course_id:
                        raise ValueError("course_id must be a nonempty string")
                    identity = item.get("identity_key")
                    if identity is not None:
                        if not isinstance(identity, str) or not identity:
                            raise ValueError("identity_key must be a nonempty string or None")
                        conn.execute(
                            "INSERT INTO identities (identity_key) VALUES (?) "
                            "ON CONFLICT (identity_key) DO NOTHING", (identity,),
                        )
                    cursor = conn.execute(
                        """INSERT INTO offerings
                           (snapshot_id, course_id, identity_key, course_name,
                            teacher, division, course_type, credits, hours, students,
                            capacity_min, capacity_max, source_url, fetched_at,
                            validation_status, parse_status, raw_json, clean_json)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (snapshot_id, course_id, identity, clean.get("course_name"),
                         clean.get("teacher"), clean.get("division"), clean.get("type"),
                         clean.get("credits"), clean.get("hours"), clean.get("students"),
                         clean.get("capacity_min"), clean.get("capacity_max"),
                         item.get("source_url", clean.get("source_url")),
                         item.get("fetched_at"), item.get("validation_status"),
                         item.get("parse_status"), _json(raw), _json(clean)),
                    )
                    offering_id = cursor.lastrowid
                    for cls in item.get("classes", []):
                        division, code = cls["division"], cls["code"]
                        if not isinstance(division, str) or not division or not isinstance(code, str) or not code:
                            raise ValueError("class division and code must be nonempty strings")
                        name = cls.get("name")
                        conn.execute(
                            "INSERT INTO classes (snapshot_id, division, code, name) "
                            "VALUES (?, ?, ?, ?) ON CONFLICT (snapshot_id, division, code) DO NOTHING",
                            (snapshot_id, division, code, name),
                        )
                        row = conn.execute(
                            "SELECT id, name FROM classes WHERE snapshot_id = ? AND division = ? AND code = ?",
                            (snapshot_id, division, code),
                        ).fetchone()
                        if row["name"] != name:
                            raise ValueError("conflicting names for the same class")
                        conn.execute(
                            "INSERT INTO offering_classes (snapshot_id, offering_id, class_id) "
                            "VALUES (?, ?, ?) ON CONFLICT (offering_id, class_id) DO NOTHING",
                            (snapshot_id, offering_id, row["id"]),
                        )
                    count += 1
                cursor = conn.execute(
                    """INSERT INTO history_runs
                       (semester, status, snapshot_id, started_at, finished_at,
                        offering_count, validation_status, parse_status, source_url, details_json)
                       VALUES (?, 'ready', ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (semester, snapshot_id, started_at, finished_at, count,
                     validation_status, parse_status, source_url, _json(details or {})),
                )
                return cursor.lastrowid
        finally:
            conn.close()

    def record_failed_run(
        self, semester, error, finished_at, *, started_at=None,
        validation_status=None, parse_status=None, source_url=None, details=None,
    ):
        """Append an error run without changing any successful snapshot."""
        if not semester or not finished_at or not error:
            raise ValueError("semester, error and finished_at are required")
        conn = self._connect()
        try:
            with conn:
                cursor = conn.execute(
                    """INSERT INTO history_runs
                       (semester, status, started_at, finished_at, offering_count,
                        validation_status, parse_status, source_url, error, details_json)
                       VALUES (?, 'error', ?, ?, 0, ?, ?, ?, ?, ?)""",
                    (semester, started_at, finished_at, validation_status,
                     parse_status, source_url, str(error), _json(details or {})),
                )
                return cursor.lastrowid
        finally:
            conn.close()

    def load_snapshot(self, semester, snapshot_key="current"):
        """Return the saved offerings, or None if this semester/key is absent."""
        conn = self._connect()
        try:
            # One read transaction keeps offerings and classes consistent with
            # each other while a writer replaces the snapshot.
            conn.execute("BEGIN")
            snapshot = conn.execute(
                "SELECT id FROM snapshots WHERE semester = ? AND snapshot_key = ?",
                (semester, snapshot_key),
            ).fetchone()
            if snapshot is None:
                return None
            snapshot_id = snapshot["id"]
            rows = conn.execute(
                "SELECT * FROM offerings WHERE snapshot_id = ? ORDER BY course_id",
                (snapshot_id,),
            ).fetchall()
            result = []
            for row in rows:
                classes = conn.execute(
                    """SELECT c.division, c.code, c.name FROM classes c
                       JOIN offering_classes oc ON oc.class_id = c.id
                       WHERE oc.offering_id = ? ORDER BY c.division, c.code""",
                    (row["id"],),
                ).fetchall()
                result.append({
                    "raw": json.loads(row["raw_json"]),
                    "clean": json.loads(row["clean_json"]),
                    "classes": [dict(cls) for cls in classes],
                    "identity_key": row["identity_key"],
                    "source_url": row["source_url"],
                    "fetched_at": row["fetched_at"],
                    "validation_status": row["validation_status"],
                    "parse_status": row["parse_status"],
                })
            return result
        finally:
            conn.close()

"""Explicit creation and validation of a new, snapshot-only course cache."""
import argparse
import os
import sqlite3
from pathlib import Path

from backend import config

DEFAULT_PATH = Path(config.DATA_DIR) / "course_cache.db"
PROTECTED = (Path(config.DATA_DIR) / "courses.db", Path(config.DATA_DIR) / "history_courses.db")
SCHEMA_ID = "nutc-course-cache-snapshot-v4"
SCHEMA_VERSION = 1

SCHEMA = {
    "cache_schema": """CREATE TABLE cache_schema (
        identity TEXT NOT NULL, version INTEGER NOT NULL)""",
    "cache_jobs": """CREATE TABLE cache_jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, semester TEXT NOT NULL,
        status TEXT NOT NULL, error TEXT, report TEXT, started_at TEXT NOT NULL,
        finished_at TEXT, UNIQUE(id, semester))""",
    "cache_one_active_job": """CREATE UNIQUE INDEX cache_one_active_job
        ON cache_jobs(status) WHERE status='running'""",
    "cache_observations": """CREATE TABLE cache_observations (
        job_id INTEGER NOT NULL, observation_id INTEGER NOT NULL,
        semester TEXT NOT NULL, division TEXT NOT NULL, provenance TEXT NOT NULL,
        raw_json TEXT NOT NULL, clean_json TEXT NOT NULL,
        PRIMARY KEY(job_id, observation_id),
        FOREIGN KEY(job_id, semester) REFERENCES cache_jobs(id, semester))""",
    "cache_snapshots": """CREATE TABLE cache_snapshots (
        snapshot_id TEXT PRIMARY KEY, job_id INTEGER NOT NULL UNIQUE,
        semester TEXT NOT NULL, count INTEGER NOT NULL CHECK(count > 0),
        parse_error_count INTEGER NOT NULL CHECK(parse_error_count >= 0),
        finished_at TEXT NOT NULL, UNIQUE(semester, snapshot_id),
        FOREIGN KEY(job_id, semester) REFERENCES cache_jobs(id, semester))""",
    "cache_offerings": """CREATE TABLE cache_offerings (
        snapshot_id TEXT NOT NULL REFERENCES cache_snapshots(snapshot_id),
        offering_id TEXT NOT NULL, data TEXT NOT NULL, reasons TEXT NOT NULL,
        PRIMARY KEY(snapshot_id, offering_id))""",
    "cache_offering_observations": """CREATE TABLE cache_offering_observations (
        snapshot_id TEXT NOT NULL, offering_id TEXT NOT NULL,
        job_id INTEGER NOT NULL, observation_id INTEGER NOT NULL,
        PRIMARY KEY(snapshot_id, offering_id, job_id, observation_id),
        FOREIGN KEY(snapshot_id, offering_id) REFERENCES cache_offerings(snapshot_id, offering_id),
        FOREIGN KEY(job_id, observation_id) REFERENCES cache_observations(job_id, observation_id))""",
    "cache_publications": """CREATE TABLE cache_publications (
        semester TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL,
        version INTEGER NOT NULL CHECK(version > 0), updated_at TEXT NOT NULL,
        FOREIGN KEY(semester, snapshot_id) REFERENCES cache_snapshots(semester, snapshot_id))""",
    "cache_publication_log": """CREATE TABLE cache_publication_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, semester TEXT NOT NULL, snapshot_id TEXT NOT NULL,
        version INTEGER NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(semester, snapshot_id) REFERENCES cache_snapshots(semester, snapshot_id))""",
    "cache_recovery_log": """CREATE TABLE cache_recovery_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT, job_id INTEGER NOT NULL REFERENCES cache_jobs(id),
        actor TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL)""",
}


def safe_path(path):
    path = Path(path).resolve()
    for protected in PROTECTED:
        protected = protected.resolve()
        if path == protected or (path.exists() and protected.exists() and os.path.samefile(path, protected)):
            raise ValueError("protected database cannot be used as a course cache")
    return path


def validate_schema(conn):
    """Reject missing, changed, partial, or unrelated schema without upgrading it."""
    found = dict(conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE name IN (%s)" %
        ",".join("?" for _ in SCHEMA), tuple(SCHEMA)).fetchall())
    normalize = lambda sql: " ".join(sql.split()) if sql else None
    if any(normalize(found.get(name)) != normalize(sql) for name, sql in SCHEMA.items()):
        raise ValueError("invalid course cache schema")
    if [tuple(row) for row in conn.execute("SELECT identity, version FROM cache_schema")] != [(SCHEMA_ID, SCHEMA_VERSION)]:
        raise ValueError("unsupported course cache schema")


def initialize(path=DEFAULT_PATH):
    if os.path.lexists(path):
        raise FileExistsError(f"destination already exists: {path}")
    path = safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL also rejects existing symlinks; no existing file is ever opened for writing.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    created = os.fstat(fd)
    os.close(fd)
    try:
        conn = sqlite3.connect(path)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            for sql in SCHEMA.values():
                conn.execute(sql)
            conn.execute("INSERT INTO cache_schema VALUES (?,?)", (SCHEMA_ID, SCHEMA_VERSION))
            validate_schema(conn)
            conn.commit()
        finally:
            conn.close()
    except BaseException:
        # Only remove the file we created, never a replacement.
        try:
            current = path.stat()
            if (current.st_dev, current.st_ino) == (created.st_dev, created.st_ino):
                path.unlink()
        except FileNotFoundError:
            pass
        raise
    return path


def main():
    parser = argparse.ArgumentParser(description="Create a new empty course cache (never migrates)")
    parser.add_argument("database", nargs="?", default=str(DEFAULT_PATH))
    args = parser.parse_args()
    print(initialize(args.database))


if __name__ == "__main__":
    main()

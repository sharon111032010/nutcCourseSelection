"""Read historical snapshots without invoking the writable HistoryStore."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from backend.db import CourseStore
from backend.history_matching import fingerprint
from backend.history_store import DB_PATH

DEFAULT_SEMESTERS = ("1121", "1122", "1131", "1132", "1141", "1142")


def read_published_history(db_path):
    """Read all published v4 snapshots under one consistent read transaction."""
    store = CourseStore(db_path)
    conn = store._connect_readonly()
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        pointers = conn.execute(
            "SELECT * FROM cache_publications ORDER BY semester"
        ).fetchall()
        coverage, rows = [], []
        for pointer in pointers:
            store._validate_pointer(pointer)
            semester, snapshot_id = pointer["semester"], pointer["snapshot_id"]
            target = store._load_target(conn, semester, snapshot_id, verify=True)
            coverage.append({"semester": semester, "snapshot_key": snapshot_id,
                             "publication_version": pointer["version"],
                             "state": "present", "offerings": target["count"],
                             "provenance": store._provenance(conn, semester, snapshot_id)})
            observations = conn.execute(
                "SELECT o.observation_id,o.raw_json FROM cache_observations o "
                "JOIN cache_snapshots s ON s.job_id=o.job_id WHERE s.snapshot_id=? "
                "ORDER BY o.observation_id", (snapshot_id,)).fetchall()
            for course, observation in zip(target["courses"], observations):
                clean = {k: v for k, v in course.items() if k not in
                         ("identity_scheme", "snapshot_id", "offering_id",
                          "identity_reasons", "identity_ambiguous")}
                class_name = clean.get("class_name")
                classes = ([{"division": clean.get("division"), "code": None,
                             "name": class_name}] if class_name else [])
                row = {
                    "semester": semester, "snapshot_key": snapshot_id,
                    "course_id": clean.get("course_id") or "",
                    "offering_id": course["offering_id"], "clean": clean,
                    "raw": json.loads(observation["raw_json"]), "classes": classes,
                    "identity_ambiguous": course["identity_ambiguous"],
                    "identity_reasons": course["identity_reasons"],
                    "fetched_at": target["updated_at"], "source_url": clean.get("source_url"),
                    "validation_status": "source_identity_unverified",
                    "parse_status": "error" if clean.get("parsed", {}).get("parse_error") else "ok",
                }
                # Raw source JSON is needed for the evidence fingerprint, not
                # the public dashboard; discard it after hashing to bound memory.
                row["_source_fingerprint"] = fingerprint(row)
                del row["raw"]
                rows.append(row)
        return {"coverage": coverage, "offerings": rows,
                "scope": "已發布學期的來源課程觀察列，可能重複；來源學期未經獨立驗證，"
                         "非不重複課程或學生統計"}
    finally:
        conn.close()


def read_history(db_path=DB_PATH, semesters=DEFAULT_SEMESTERS, snapshot_key="current"):
    """Read all selected snapshots in one transaction; never create a database."""
    path = Path(db_path)
    if not path.is_file():
        raise ValueError(f"歷史資料庫不存在：{path}")
    semesters = list(semesters)
    if not semesters or len(set(semesters)) != len(semesters):
        raise ValueError("學期清單不可為空或包含重複學期")
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN")
        rows, coverage = [], []
        for semester in semesters:
            snapshot = conn.execute(
                "SELECT id FROM snapshots WHERE semester=? AND snapshot_key=?",
                (semester, snapshot_key),
            ).fetchone()
            if snapshot is None:
                coverage.append({"semester": semester, "snapshot_key": snapshot_key,
                                 "state": "missing", "offerings": None})
                continue
            entries = conn.execute(
                "SELECT * FROM offerings WHERE snapshot_id=? ORDER BY course_id",
                (snapshot["id"],),
            ).fetchall()
            coverage.append({"semester": semester, "snapshot_key": snapshot_key,
                             "state": "present" if entries else "empty",
                             "offerings": len(entries)})
            for entry in entries:
                clean = json.loads(entry["clean_json"])
                raw = json.loads(entry["raw_json"])
                if not isinstance(clean, dict) or not isinstance(raw, dict):
                    raise ValueError("歷史資料 JSON 格式異常")
                classes = [dict(x) for x in conn.execute(
                    "SELECT c.division,c.code,c.name FROM offering_classes oc "
                    "JOIN classes c ON c.id=oc.class_id AND c.snapshot_id=oc.snapshot_id "
                    "WHERE oc.snapshot_id=? AND oc.offering_id=? ORDER BY c.division,c.code",
                    (snapshot["id"], entry["id"]),
                )]
                rows.append({
                    "semester": semester, "snapshot_key": snapshot_key,
                    "course_id": entry["course_id"], "clean": clean, "raw": raw,
                    "classes": classes, "fetched_at": entry["fetched_at"],
                    "source_url": entry["source_url"],
                    "validation_status": entry["validation_status"],
                    "parse_status": entry["parse_status"],
                })
        return {"coverage": coverage, "offerings": rows}

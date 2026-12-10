"""SQLite persistence for semester-scoped course snapshots.

Reads use read-only connections and never initialize a database.
"""

import json
import sqlite3
import uuid

from backend.course_observations import classify
from backend.init_db import DEFAULT_PATH, safe_path, validate_schema

DB_PATH = str(DEFAULT_PATH)


class CourseStore:
    def __init__(self, db_path=None):
        self.db_path = DB_PATH if db_path is None else db_path

    def load_latest_snapshot(self, semester):
        """Returns {"courses", "count", "duplicate_skipped",
        "parse_error_count", "updated_at"} for the most recent successful
        crawl of `semester`, or None if there isn't one yet."""
        conn = self._connect_readonly()
        try:
            conn.execute("BEGIN")
            pointer = conn.execute("SELECT * FROM cache_publications WHERE semester=?", (semester,)).fetchone()
            if pointer is None:
                return None
            self._validate_pointer(pointer)
            result = self._load_target(conn, semester, pointer["snapshot_id"], verify=True)
            result["publication_version"] = pointer["version"]
            result["published_kind"] = "v4"
            result["provenance"] = self._provenance(conn, semester, pointer["snapshot_id"])
            return result
        finally:
            conn.close()

    def load_publication(self, semester):
        """Read the publication token without loading or classifying course contents."""
        conn = self._connect_readonly()
        try:
            conn.execute("BEGIN")
            pointer = conn.execute(
                "SELECT semester,snapshot_id,version,updated_at FROM cache_publications WHERE semester=?",
                (semester,)).fetchone()
            if pointer is None:
                return None
            snapshot_id, version = pointer["snapshot_id"], pointer["version"]
            self._validate_pointer(pointer)
            run = conn.execute(
                "SELECT s.finished_at FROM cache_snapshots s JOIN cache_jobs j ON j.id=s.job_id "
                "WHERE s.semester=? AND s.snapshot_id=? AND s.count>0 "
                "AND j.semester=s.semester AND j.status='succeeded'", (semester, snapshot_id)).fetchone()
            if run is None or not isinstance(run["finished_at"], str) or not run["finished_at"].strip():
                raise ValueError("published snapshot metadata invalid")
            return {"semester": semester, "publication_version": version, "published_kind": "v4",
                    "snapshot_id": snapshot_id, "updated_at": run["finished_at"],
                    "provenance": self._provenance(conn, semester, snapshot_id)}
        finally:
            conn.close()

    @staticmethod
    def _validate_pointer(pointer):
        if (type(pointer["version"]) is not int or pointer["version"] < 1 or
                not isinstance(pointer["snapshot_id"], str) or not pointer["snapshot_id"].strip() or
                not isinstance(pointer["updated_at"], str) or not pointer["updated_at"].strip()):
            raise ValueError("invalid publication pointer")

    @staticmethod
    def _provenance(conn, semester, snapshot_id):
        row = conn.execute(
            "SELECT j.id,j.report FROM cache_snapshots s JOIN cache_jobs j ON j.id=s.job_id "
            "WHERE s.semester=? AND s.snapshot_id=? AND j.semester=s.semester AND j.status='succeeded'",
            (semester, snapshot_id)).fetchone()
        if row is None:
            raise ValueError("snapshot job missing")
        try:
            report = json.loads(row["report"])
            evidence = report.get("auto_collection", {}) if isinstance(report, dict) else {}
        except (ValueError, TypeError):
            evidence = {}
        passed = isinstance(evidence, dict) and evidence == {
            "source_identity": "unverified", "source_consistency": "passed"}
        return {"source_identity": "unverified" if passed else "unknown",
                "source_consistency": "passed" if passed else "not_checked",
                "job_id": row["id"], "snapshot_id": snapshot_id}

    def _load_target(self, conn, semester, snapshot_id, *, verify=False):
        if not snapshot_id:
            raise ValueError("invalid snapshot target")
        snapshot = conn.execute(
            "SELECT s.* FROM cache_snapshots s "
            "JOIN cache_jobs j ON j.id=s.job_id "
            "WHERE s.semester=? AND s.snapshot_id=? "
            "AND j.semester=s.semester AND j.status='succeeded'",
            (semester, snapshot_id)).fetchone()
        if not snapshot:
            raise ValueError("committed snapshot not found")
        if (type(snapshot["count"]) is not int or snapshot["count"] < 1 or
                type(snapshot["parse_error_count"]) is not int or snapshot["parse_error_count"] < 0 or
                not isinstance(snapshot["finished_at"], str) or not snapshot["finished_at"].strip()):
            raise ValueError("invalid snapshot metadata")
        rows = conn.execute("SELECT offering_id,data,reasons FROM cache_offerings WHERE snapshot_id=? "
                            "ORDER BY CAST(offering_id AS INTEGER)", (snapshot_id,)).fetchall()
        if len(rows) != snapshot["count"] or not rows:
            raise ValueError("published snapshot is incomplete")
        courses = []
        for row in rows:
            course = json.loads(row["data"])
            reasons = json.loads(row["reasons"])
            if (course.get("identity_scheme") != "snapshot-v4" or
                    course.get("snapshot_id") != snapshot_id or course.get("offering_id") != row["offering_id"] or
                    course.get("identity_reasons") != reasons or course.get("identity_ambiguous") != bool(reasons)):
                raise ValueError("invalid published offering identity")
            courses.append(course)
        result = {"courses": courses, "count": len(courses), "snapshot_id": snapshot_id,
                  "updated_at": snapshot["finished_at"], "duplicate_skipped": 0,
                  "parse_error_count": snapshot["parse_error_count"]}
        if verify:
            observations = conn.execute(
                "SELECT o.*,l.offering_id FROM cache_observations o "
                "JOIN cache_offering_observations l ON l.job_id=o.job_id AND l.observation_id=o.observation_id "
                "WHERE o.job_id=? AND l.snapshot_id=? ORDER BY o.observation_id",
                (snapshot["job_id"], snapshot_id)).fetchall()
            count = conn.execute("SELECT count(*) FROM cache_observations WHERE job_id=?",
                                 (snapshot["job_id"],)).fetchone()[0]
            links = conn.execute("SELECT count(*) FROM cache_offering_observations WHERE snapshot_id=?",
                                 (snapshot_id,)).fetchone()[0]
            if len(observations) != len(rows) or count != len(rows) or links != len(rows):
                raise ValueError("snapshot observation links are incomplete")
            items = []
            for i, observation in enumerate(observations):
                if (observation["observation_id"] != i or observation["offering_id"] != str(i) or
                        observation["semester"] != semester):
                    raise ValueError("invalid observation links")
                clean = json.loads(observation["clean_json"])
                if observation["division"] != clean.get("division"):
                    raise ValueError("observation division differs")
                if {k: v for k, v in courses[i].items() if k not in
                    ("identity_scheme", "snapshot_id", "offering_id", "identity_reasons", "identity_ambiguous")} != clean:
                    raise ValueError("offering differs from source observation")
                items.append({"semester": observation["semester"], "clean": clean,
                              "raw": json.loads(observation["raw_json"]),
                              "provenance": json.loads(observation["provenance"])})
            classified = classify(items)
            if any(courses[i]["identity_reasons"] != candidate["reasons"]
                   for i, candidate in enumerate(classified["candidates"])):
                raise ValueError("snapshot classification differs from observations")
            reasons = [set(course["identity_reasons"]) for course in courses]
            result["quality"] = {
                "observations": len(items), "candidates": len(courses),
                "selectable": sum(not r for r in reasons), "ambiguous": sum(bool(r) for r in reasons),
                "missing_identifiers": sum(not isinstance(x["clean"].get("course_id"), str) or
                    not x["clean"]["course_id"].strip() or type(x["clean"].get("ccid")) is not int or
                    x["clean"]["ccid"] <= 0 for x in items),
                "repeated_candidates": sum("REPEATED_OBSERVATION_CANDIDATE" in r for r in reasons),
                "conflict_incidents": sum(any(label not in ("REPEATED_OBSERVATION_CANDIDATE",
                    "MISSING_ID_OR_CONTEXT", "POSSIBLE_MISSING_ID_COLLISION") for label in inc["labels"])
                    for inc in classified["incidents"]),
                "disabled_reason": (
                    "missing_source_identifiers_may_collide" if all(reasons) and any(
                        "POSSIBLE_MISSING_ID_COLLISION" in r or "MISSING_ID_OR_CONTEXT" in r for r in reasons)
                    else "all_candidates_ambiguous" if all(reasons) else None),
            }
        return result

    def inspect_snapshot(self, semester, snapshot_id):
        conn = self._connect_readonly()
        try:
            conn.execute("BEGIN")
            return self._load_target(conn, semester, snapshot_id, verify=True)
        finally:
            conn.close()

    def list_snapshots(self, semester):
        conn = self._connect_readonly()
        try:
            conn.execute("BEGIN")
            pointer = conn.execute("SELECT * FROM cache_publications WHERE semester=?", (semester,)).fetchone()
            snapshots = [dict(row) for row in conn.execute(
                "SELECT s.snapshot_id,s.job_id,s.finished_at,s.count FROM cache_snapshots s "
                "WHERE s.semester=? ORDER BY s.job_id", (semester,))]
            return {"published": dict(pointer) if pointer else None, "snapshots": snapshots}
        finally:
            conn.close()

    def verified_snapshots(self, semester):
        """Verify every candidate and its publication within one read transaction."""
        conn = self._connect_readonly()
        try:
            conn.execute("BEGIN")
            missing = conn.execute(
                "SELECT j.id FROM cache_jobs j LEFT JOIN cache_snapshots s ON s.job_id=j.id AND s.semester=j.semester "
                "WHERE j.semester=? AND j.status='succeeded' AND s.snapshot_id IS NULL",
                (semester,)).fetchone()
            if missing:
                raise ValueError("succeeded job has no snapshot")
            rows = conn.execute(
                "SELECT snapshot_id,job_id FROM cache_snapshots WHERE semester=? ORDER BY job_id",
                (semester,)).fetchall()
            result = []
            for row in rows:
                target = self._load_target(conn, semester, row["snapshot_id"], verify=True)
                result.append({**target, "job_id": row["job_id"]})
            pointer = conn.execute("SELECT * FROM cache_publications WHERE semester=?", (semester,)).fetchone()
            if pointer:
                self._validate_pointer(pointer)
                if pointer["snapshot_id"] not in {item["snapshot_id"] for item in result}:
                    raise ValueError("publication points to an invalid snapshot")
            return result
        finally:
            conn.close()

    def publish(self, semester, snapshot_id, expected_version, actor, reason, timestamp):
        if not all(isinstance(x, str) and x.strip() for x in (actor, reason, timestamp)):
            raise ValueError("actor, reason and time are required")
        conn = self._connect_write_existing()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM cache_jobs WHERE status='running'").fetchone():
                raise ValueError("update is running")
            pointer = conn.execute("SELECT * FROM cache_publications WHERE semester=?", (semester,)).fetchone()
            version = pointer["version"] if pointer else 0
            if type(expected_version) is not int or expected_version != version:
                raise ValueError("stale publication version")
            target = self._load_target(conn, semester, snapshot_id, verify=True)
            if not target["quality"]["selectable"]:
                raise ValueError("all candidates are ambiguous; publication refused")
            conn.execute("INSERT INTO cache_publications VALUES (?,?,?,?) "
                         "ON CONFLICT(semester) DO UPDATE SET snapshot_id=excluded.snapshot_id,"
                         "version=excluded.version,updated_at=excluded.updated_at",
                         (semester, snapshot_id, version + 1, timestamp))
            conn.execute("INSERT INTO cache_publication_log(semester,snapshot_id,version,actor,reason,created_at) "
                         "VALUES (?,?,?,?,?,?)", (semester, snapshot_id, version + 1, actor, reason, timestamp))
            conn.commit()
            return version + 1
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def running_jobs(self):
        conn = self._connect_readonly()
        try:
            return [dict(row) for row in conn.execute("SELECT j.*, "
                "(SELECT count(*) FROM cache_observations o WHERE o.job_id=j.id) AS saved_observations, "
                "(SELECT max(observation_id) FROM cache_observations o WHERE o.job_id=j.id) AS last_observation_id "
                "FROM cache_jobs j WHERE status='running' ORDER BY id")]
        finally:
            conn.close()

    def terminate_job(self, job_id, actor, reason, timestamp, confirmed=False):
        if confirmed is not True or not all(isinstance(x, str) and x.strip() for x in (actor, reason, timestamp)):
            raise ValueError("explicit confirmation, actor, reason and time are required")
        conn = self._connect_write_existing()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cursor = conn.execute("UPDATE cache_jobs SET status='terminated',error=?,finished_at=? "
                                  "WHERE id=? AND status='running'", (reason, timestamp, job_id))
            if cursor.rowcount != 1:
                raise ValueError("job is not running")
            conn.execute("INSERT INTO cache_recovery_log(job_id,actor,reason,created_at) VALUES (?,?,?,?)",
                         (job_id, actor, reason, timestamp))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _connect_readonly(self):
        return self._connect_existing("ro")

    def list_semesters(self):
        conn = self._connect_readonly()
        try:
            return [row[0] for row in conn.execute("SELECT semester FROM cache_publications ORDER BY semester DESC")]
        finally:
            conn.close()

    def _connect_write_existing(self):
        return self._connect_existing("rw")

    def _connect_existing(self, mode):
        conn = sqlite3.connect(safe_path(self.db_path).as_uri() + "?mode=" + mode, uri=True, timeout=10)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            validate_schema(conn)
            conn.row_factory = sqlite3.Row
            return conn
        except Exception:
            conn.close()
            raise

    def start_job(self, semester, started_at):
        conn = self._connect_write_existing()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM cache_jobs WHERE status='running'").fetchone():
                conn.rollback()
                return None
            cursor = conn.execute("INSERT INTO cache_jobs(semester,status,started_at) VALUES (?, 'running', ?)",
                                  (semester, started_at))
            conn.commit()
            return cursor.lastrowid
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def get_job(self, job_id):
        conn = self._connect_readonly()
        try:
            row = conn.execute("SELECT * FROM cache_jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def job_observation_statistics(self, job_id):
        conn = self._connect_readonly()
        try:
            rows = conn.execute("SELECT clean_json FROM cache_observations WHERE job_id=?",
                                (job_id,)).fetchall()
            return {"observations": len(rows), "parse_errors": sum(
                bool(json.loads(row["clean_json"]).get("parsed", {}).get("parse_error")) for row in rows)}
        finally:
            conn.close()

    def finish_job(self, job_id, observations, report, finished_at, error=None):
        """Fence publication and job completion within the same write transaction."""
        conn = self._connect_write_existing()
        try:
            conn.execute("BEGIN IMMEDIATE")
            job = conn.execute("SELECT * FROM cache_jobs WHERE id=? AND status='running'", (job_id,)).fetchone()
            if job is None:
                raise ValueError("stale update job")
            semester = job["semester"]
            conn.executemany(
                "INSERT INTO cache_observations VALUES (?,?,?,?,?,?,?)",
                [(job_id, i, semester, item["clean"]["division"],
                  json.dumps(item["provenance"], ensure_ascii=False),
                  json.dumps(item["raw"], ensure_ascii=False),
                  json.dumps(item["clean"], ensure_ascii=False)) for i, item in enumerate(observations)],
            )
            if error is None:
                if not observations or any(item.get("semester") != semester for item in observations):
                    raise ValueError("invalid snapshot observations")
                classification = classify(observations)
                snapshot_id = uuid.uuid4().hex
                parse_errors = sum(bool(item["clean"].get("parsed", {}).get("parse_error"))
                                   for item in observations)
                conn.execute("INSERT INTO cache_snapshots VALUES (?,?,?,?,?,?)",
                             (snapshot_id, job_id, semester, len(observations), parse_errors, finished_at))
                for candidate in classification["candidates"]:
                    i = candidate["observation_id"]
                    offering_id = str(i)
                    reasons = candidate["reasons"]
                    course = {**observations[i]["clean"], "identity_ambiguous": bool(reasons),
                              "identity_reasons": reasons, "identity_scheme": "snapshot-v4",
                              "snapshot_id": snapshot_id, "offering_id": offering_id}
                    conn.execute("INSERT INTO cache_offerings VALUES (?,?,?,?)",
                                 (snapshot_id, offering_id, json.dumps(course, ensure_ascii=False),
                                  json.dumps(reasons, ensure_ascii=False)))
                    conn.execute("INSERT INTO cache_offering_observations VALUES (?,?,?,?)",
                                 (snapshot_id, offering_id, job_id, i))
            conn.execute("UPDATE cache_jobs SET status=?,error=?,report=?,finished_at=? WHERE id=?",
                         ("failed" if error else "succeeded", error, json.dumps(report, ensure_ascii=False),
                          finished_at, job_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

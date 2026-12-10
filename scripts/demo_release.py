"""Build an isolated, offline snapshot-v4 demo release; never modify sources.

Run from the project root: uv run --offline --no-sync python -B -m scripts.demo_release RUN_ID
Verify without source databases: uv run --offline --no-sync python -B -m scripts.demo_release --verify-existing DIR
Each run requires a new single-component RUN_ID and is never overwritten.
"""
import argparse
import hashlib
import json
import re
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from backend.db import CourseStore
from backend.init_db import initialize, validate_schema

ROOT = Path(__file__).resolve().parent.parent
SOURCES = (
    (ROOT / "data/batch_trials/history-backfill-1001-1141/course_cache.db",
     tuple(f"{year}{term}" for year in range(100, 115) for term in (1, 2) if (year, term) <= (114, 1))),
    (ROOT / "data/batch_trials/1142-first/course_cache.db", ("1142",)),
    (ROOT / "data/crawl_trials/1151-3YnmChAt/course_cache.db", ("1151",)),
)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def checks(conn, schema="main"):
    if [tuple(row) for row in conn.execute(f"PRAGMA {schema}.integrity_check")] != [("ok",)]:
        raise ValueError(f"{schema}: integrity check failed")
    if conn.execute(f"PRAGMA {schema}.foreign_key_check").fetchone():
        raise ValueError(f"{schema}: foreign key check failed")


def assert_equal(conn, src, dst, args):
    # EXCEPT in both directions detects missing, added or altered source rows.
    if (conn.execute(f"SELECT * FROM ({src} EXCEPT {dst}) LIMIT 1", args).fetchone() or
            conn.execute(f"SELECT * FROM ({dst} EXCEPT {src}) LIMIT 1", args[::-1]).fetchone()):
        raise ValueError("source/destination content mismatch")


def snapshot_hash(conn, schema, snapshot, job):
    """Canonical content hash independent of the remapped database job ID."""
    digest = hashlib.sha256()
    queries = (
        ("job", "SELECT semester,status,error,report,started_at,finished_at "
                f"FROM {schema}.cache_jobs WHERE id=?", job),
        ("observations", "SELECT observation_id,semester,division,provenance,raw_json,clean_json "
                         f"FROM {schema}.cache_observations WHERE job_id=? ORDER BY observation_id", job),
        ("snapshot", "SELECT snapshot_id,semester,count,parse_error_count,finished_at "
                     f"FROM {schema}.cache_snapshots WHERE snapshot_id=?", snapshot),
        ("offerings", "SELECT snapshot_id,offering_id,data,reasons "
                      f"FROM {schema}.cache_offerings WHERE snapshot_id=? ORDER BY offering_id", snapshot),
        ("links", "SELECT snapshot_id,offering_id,observation_id "
                  f"FROM {schema}.cache_offering_observations WHERE snapshot_id=? "
                  "ORDER BY offering_id,observation_id", snapshot),
    )
    for label, query, parameter in queries:
        payload = json.dumps(label, ensure_ascii=False, separators=(",", ":")).encode()
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
        for row in conn.execute(query, (parameter,)):
            payload = json.dumps(list(row), ensure_ascii=False, separators=(",", ":")).encode()
            digest.update(len(payload).to_bytes(8, "big"))
            digest.update(payload)
    return digest.hexdigest()


def code_version():
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True,
                              text=True).stdout.strip()
    return {"git_head": git("rev-parse", "HEAD"),
            "working_tree_modified": bool(git("status", "--porcelain")),
            "entrypoint_sha256": sha256(Path(__file__))}


def verify_existing(run_dir):
    """Verify a release without the original source databases or any network."""
    run_dir = Path(run_dir)
    manifest_path = run_dir / "manifest.json"
    expected = (run_dir / "manifest.sha256").read_text(encoding="utf-8").strip()
    if expected != f"{sha256(manifest_path)}  manifest.json":
        raise ValueError("manifest hash mismatch")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("format") != "nutc-offline-demo-v1":
        raise ValueError("unsupported manifest format")
    db = run_dir / "course_cache.db"
    if manifest.get("database", {}).get("file") != db.name or sha256(db) != manifest["database"]["sha256"]:
        raise ValueError("database hash mismatch")
    if any(Path(str(db) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError("release has SQLite sidecar")
    mappings = manifest["snapshots"]
    if (len(mappings) != manifest["snapshot_count"] or
            len({m["semester"] for m in mappings}) != len(mappings) or
            len({m["snapshot_id"] for m in mappings}) != len(mappings)):
        raise ValueError("invalid manifest mappings")
    store = CourseStore(db)
    conn = store._connect_readonly()
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        checks(conn)
        published = {row["semester"]: row for row in conn.execute("SELECT * FROM cache_publications")}
        if set(published) != {m["semester"] for m in mappings}:
            raise ValueError("publication mapping mismatch")
        if conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] != len(mappings):
            raise ValueError("snapshot count mismatch")
        for item in mappings:
            sem, snapshot, job = item["semester"], item["snapshot_id"], item["job_id"]
            pointer = published[sem]
            store._validate_pointer(pointer)
            if pointer["snapshot_id"] != snapshot or pointer["version"] != item["publication_version"]:
                raise ValueError("publication pointer mismatch")
            target = store._load_target(conn, sem, snapshot, verify=True)
            if target["count"] != item["count"] or target["quality"] != item["quality"]:
                raise ValueError("snapshot quality mismatch")
            if snapshot_hash(conn, "main", snapshot, job) != item["source_snapshot_sha256"]:
                raise ValueError("snapshot content hash mismatch")
            if not conn.execute(
                "SELECT 1 FROM cache_publication_log WHERE semester=? AND snapshot_id=? AND version=?",
                (sem, snapshot, pointer["version"])).fetchone():
                raise ValueError("publication audit missing")
        if sum(m["count"] for m in mappings) != manifest["observation_count"]:
            raise ValueError("observation count mismatch")
    finally:
        conn.close()
    return {"snapshot_count": len(mappings), "observation_count": manifest["observation_count"],
            "database_sha256": manifest["database"]["sha256"]}


def build(run_dir, sources=SOURCES):
    run_dir = Path(run_dir)
    run_dir.mkdir(mode=0o700, parents=False, exist_ok=False)
    db = run_dir / "course_cache.db"
    initialize(db)
    mappings, source_manifest = [], []
    seen_terms, seen_snapshots = set(), set()
    for path, expected in sources:
        path = Path(path).resolve(strict=True)
        for suffix in ("-wal", "-shm", "-journal"):
            if Path(str(path) + suffix).exists():
                raise ValueError(f"source has SQLite sidecar; stop writers and inspect: {path}")
        before = sha256(path)
        source = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        try:
            checks(source)
            validate_schema(source)
            snapshots = source.execute(
                "SELECT s.semester,s.snapshot_id,s.job_id FROM cache_snapshots s "
                "JOIN cache_jobs j ON s.job_id=j.id AND s.semester=j.semester "
                "WHERE j.status='succeeded' ORDER BY s.semester").fetchall()
            if [r[0] for r in snapshots] != sorted(expected):
                raise ValueError(f"unexpected successful snapshot mapping: {path}")
            if source.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] != len(snapshots):
                raise ValueError("source contains an invalid snapshot")
            if source.execute("SELECT count(*) FROM cache_jobs WHERE status='succeeded'").fetchone()[0] != len(snapshots):
                raise ValueError("successful source job has no snapshot")
            for semester, snapshot, _ in snapshots:
                if semester in seen_terms or snapshot in seen_snapshots:
                    raise ValueError("duplicate semester or snapshot ID across sources")
                seen_terms.add(semester)
                seen_snapshots.add(snapshot)
        finally:
            source.close()
        conn = sqlite3.connect(db, uri=True)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("ATTACH DATABASE ? AS src", (path.as_uri() + "?mode=ro",))
            conn.execute("BEGIN")
            for semester, snapshot, old_job in snapshots:
                job = conn.execute(
                    "INSERT INTO cache_jobs(semester,status,error,report,started_at,finished_at) "
                    "SELECT semester,status,error,report,started_at,finished_at FROM src.cache_jobs WHERE id=?",
                    (old_job,)).lastrowid
                conn.execute("INSERT INTO cache_observations SELECT ?,observation_id,semester,division,"
                             "provenance,raw_json,clean_json FROM src.cache_observations WHERE job_id=?",
                             (job, old_job))
                conn.execute("INSERT INTO cache_snapshots SELECT snapshot_id,?,semester,count,parse_error_count,"
                             "finished_at FROM src.cache_snapshots WHERE snapshot_id=?", (job, snapshot))
                conn.execute("INSERT INTO cache_offerings SELECT * FROM src.cache_offerings WHERE snapshot_id=?",
                             (snapshot,))
                conn.execute("INSERT INTO cache_offering_observations SELECT snapshot_id,offering_id,?,"
                             "observation_id FROM src.cache_offering_observations WHERE snapshot_id=?",
                             (job, snapshot))
                for table, columns, source_key, target_key in (
                    ("cache_jobs", "semester,status,error,report,started_at,finished_at", old_job, job),
                    ("cache_observations", "observation_id,semester,division,provenance,raw_json,clean_json", old_job, job),
                    ("cache_snapshots", "snapshot_id,semester,count,parse_error_count,finished_at", snapshot, snapshot),
                    ("cache_offerings", "snapshot_id,offering_id,data,reasons", snapshot, snapshot),
                    ("cache_offering_observations", "snapshot_id,offering_id,observation_id", snapshot, snapshot),
                ):
                    key = "id" if table == "cache_jobs" else "job_id" if table == "cache_observations" else "snapshot_id"
                    assert_equal(conn, f"SELECT {columns} FROM src.{table} WHERE {key}=?",
                                 f"SELECT {columns} FROM main.{table} WHERE {key}=?",
                                 (source_key, target_key))
                source_hash = snapshot_hash(conn, "src", snapshot, old_job)
                if snapshot_hash(conn, "main", snapshot, job) != source_hash:
                    raise ValueError("snapshot hash mismatch after copy")
                mappings.append({"semester": semester, "snapshot_id": snapshot,
                                 "source_job_id": old_job, "job_id": job,
                                 "source": str(path.relative_to(ROOT)),
                                 "source_snapshot_sha256": source_hash})
            conn.commit()
        finally:
            conn.close()
        if sha256(path) != before:
            raise ValueError(f"source changed during copy: {path}")
        source_manifest.append({"path": str(path.relative_to(ROOT)), "sha256": before,
                                "snapshots": len(snapshots)})
    store = CourseStore(db)
    timestamp = datetime.now(timezone.utc).isoformat()
    for item in mappings:
        target = store.inspect_snapshot(item["semester"], item["snapshot_id"])
        item["count"] = target["count"]
        item["quality"] = target["quality"]
        item["publication_version"] = store.publish(
            item["semester"], item["snapshot_id"], 0, "offline-demo-release",
            "isolated offline demo; source semester identity unverified", timestamp)
    with sqlite3.connect(db) as conn:
        checks(conn)
        if conn.execute("SELECT count(*) FROM cache_publications").fetchone()[0] != len(mappings):
            raise ValueError("publication count mismatch")
    for item, (path, _) in zip(source_manifest, sources):
        if sha256(path) != item["sha256"] or any(
                Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError(f"source changed during release: {path}")
    manifest = {
        "format": "nutc-offline-demo-v1", "created_at": timestamp, "program": code_version(),
        "source_identity": "unverified", "sources": source_manifest,
        "snapshots": mappings, "snapshot_count": len(mappings),
        "observation_count": sum(item["count"] for item in mappings),
        "database": {"file": db.name, "sha256": sha256(db)},
        "limitations": ["Source identity is not independently verified.",
                        "Observations may be duplicates; they are not unique courses or students."],
    }
    manifest_path = run_dir / "manifest.json"
    with open(manifest_path, "x", encoding="utf-8") as out:
        json.dump(manifest, out, ensure_ascii=False, indent=2)
        out.write("\n")
    with open(run_dir / "manifest.sha256", "x", encoding="utf-8") as out:
        out.write(f"{sha256(manifest_path)}  manifest.json\n")
    verify_existing(run_dir)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", nargs="?", help="new safe directory name under data/demo_release")
    parser.add_argument("--verify-existing", metavar="DIR", help="verify a release offline without sources")
    args = parser.parse_args()
    if args.verify_existing:
        if args.run_id:
            parser.error("provide either RUN_ID or --verify-existing")
        print(json.dumps(verify_existing(args.verify_existing), ensure_ascii=False))
        return
    if not args.run_id:
        parser.error("RUN_ID or --verify-existing required")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.run_id):
        parser.error("invalid run ID")
    parent = ROOT / "data/demo_release"
    parent.mkdir(mode=0o700, exist_ok=True)
    result = build(parent / args.run_id)
    print(json.dumps({"directory": str(parent / args.run_id),
                      "snapshot_count": result["snapshot_count"],
                      "observation_count": result["observation_count"],
                      "database_sha256": result["database"]["sha256"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()

"""Offline publication and recovery safety tests."""
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.backend.cache_helpers import new_store, seed
from backend.db import CourseStore
from backend.app import app
from backend.services import course_service
from backend.services.course_service import CourseCacheService
from tests.backend.test_snapshot_identity import item


@pytest.fixture
def store(tmp_path):
    store = new_store(tmp_path / "cache.db")
    seed(store)
    seed(store, "1141", "OTHER", 2)
    return store


def stage(store, code, ccid):
    job = store.start_job("1151", "start")
    store.finish_job(job, [item(code, ccid)], {}, "finish")
    return store.list_snapshots("1151")["snapshots"][-1]["snapshot_id"]


def test_staging_publish_rollback_and_semester_isolation(store):
    a = stage(store, "A", 1)
    assert store.load_latest_snapshot("1151")["courses"][0]["course_id"] == "OLD"
    assert store.publish("1151", a, 1, "operator", "publish A", "t1") == 2
    b = stage(store, "B", 2)
    assert store.load_latest_snapshot("1151")["snapshot_id"] == a
    assert store.publish("1151", b, 2, "operator", "publish B", "t2") == 3
    assert CourseStore(store.db_path).load_latest_snapshot("1151")["snapshot_id"] == b
    store.publish("1151", a, 3, "operator", "restore A", "t3")
    assert store.load_latest_snapshot("1151")["snapshot_id"] == a
    old = store.list_snapshots("1151")["snapshots"][0]["snapshot_id"]
    store.publish("1151", old, 4, "operator", "restore old", "t4")
    assert store.load_latest_snapshot("1151")["courses"][0]["course_id"] == "OLD"
    assert store.load_latest_snapshot("1141")["courses"][0]["course_id"] == "OTHER"
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_publication_log").fetchone()[0] == 6
        assert conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] == 4


def test_concurrent_publish_and_running_fence(store):
    a = stage(store, "A", 1)
    job = store.start_job("1141", "start")
    with pytest.raises(ValueError, match="running"):
        store.publish("1151", a, 1, "operator", "test", "t")
    store.terminate_job(job, "operator", "worker stopped", "t", True)
    def publish():
        try:
            return store.publish("1151", a, 1, "operator", "test", "t")
        except ValueError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: publish(), range(2)))
    assert sorted(map(str, results)) == ["2", "stale publication version"]


def test_recovery_is_confirmed_audited_and_fenced(store):
    job = store.start_job("1151", "start")
    assert CourseStore(store.db_path).running_jobs()[0]["id"] == job
    with pytest.raises(ValueError):
        store.terminate_job(job, "operator", "worker stopped", "t")
    def terminate():
        try:
            store.terminate_job(job, "operator", "worker stopped", "t", True)
            return "ok"
        except ValueError:
            return "stale"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: terminate(), range(2))) == ["ok", "stale"]
    newer = store.start_job("1151", "new")
    with pytest.raises(ValueError, match="stale"):
        store.finish_job(job, [item()], {}, "late")
    assert store.get_job(newer)["status"] == "running"
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_recovery_log").fetchone()[0] == 1


def test_refuses_corruption_and_all_ambiguous(store):
    job = store.start_job("1151", "start")
    store.finish_job(job, [item(), item(clsno="C2")], {}, "finish")
    a = store.list_snapshots("1151")["snapshots"][-1]["snapshot_id"]
    assert store.inspect_snapshot("1151", a)["quality"]["ambiguous"] == 2
    with pytest.raises(ValueError, match="ambiguous"):
        store.publish("1151", a, 1, "operator", "test", "t")
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("DELETE FROM cache_offerings WHERE snapshot_id=?", (a,))
    with pytest.raises(ValueError, match="incomplete"):
        store.publish("1151", a, 1, "operator", "test", "t")
    assert store.load_latest_snapshot("1151")["courses"][0]["course_id"] == "OLD"


def test_two_processes_cannot_both_recover_same_job(store):
    job = store.start_job("1151", "start")
    command = [sys.executable, "-m", "backend.cache_admin", "--database", store.db_path,
               "terminate", "--job", str(job), "--actor", "tester", "--reason", "stopped",
               "--confirm-worker-stopped"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: subprocess.run(command, capture_output=True, text=True), range(2)))
    assert sorted(result.returncode for result in results) == [0, 1]
    assert store.get_job(job)["status"] == "terminated"


def test_cli_read_does_not_create_missing_database(tmp_path):
    path = tmp_path / "missing.db"
    result = subprocess.run([sys.executable, "-m", "backend.cache_admin", "--database", str(path),
                             "list", "--semester", "1151"], capture_output=True, text=True)
    assert result.returncode != 0
    assert not path.exists()


def assert_same_token(store, semester="1151"):
    full = store.load_latest_snapshot(semester)
    token = store.load_publication(semester)
    assert token == {key: (full.get(key) if key != "semester" else semester) for key in token}
    return token


def test_lightweight_tokens_stage_publish_and_rollback(store, monkeypatch):
    old = assert_same_token(store)
    assert old["published_kind"] == "v4" and old["publication_version"] == 1
    snapshot_id = stage(store, "A", 1)
    assert store.load_publication("1151") == old
    store.publish("1151", snapshot_id, 1, "tester", "publish", "publish-time")
    current = assert_same_token(store)
    assert current["publication_version"] == 2
    assert current["updated_at"] == "finish"
    assert current["snapshot_id"] == snapshot_id
    store.publish("1151", old["snapshot_id"], 2, "tester", "rollback", "rollback-time")
    restored = assert_same_token(store)
    assert restored == {**old, "publication_version": 3}
    monkeypatch.setattr("backend.db.classify", lambda *_: pytest.fail("classified"))
    monkeypatch.setattr(store, "load_latest_snapshot", lambda *_: pytest.fail("full snapshot loaded"))
    monkeypatch.setattr(store, "_load_target", lambda *_args, **_kwargs: pytest.fail("target loaded"))
    assert store.load_publication("1151") == restored


def test_publication_api_and_invalid_schema(tmp_path, store, monkeypatch):
    monkeypatch.setattr(course_service, "_default_service", CourseCacheService(store))
    client = app.test_client()
    for query in ("", "?semester=", "?semester=1159", "?semester=1151&semester=1141",
                  "?semester=1151&extra=1"):
        assert client.get("/api/publication" + query).status_code == 400
    assert client.get("/api/publication?semester=992").status_code == 404
    response = client.get("/api/publication?semester=1151")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    full = client.get("/api/courses?semester=1151").json
    status = client.get("/api/status?semester=1151").json
    for field in ("semester", "publication_version", "published_kind", "snapshot_id", "updated_at"):
        assert response.json[field] == full.get(field) == status.get(field)
    snapshot_id = stage(store, "A", 1)
    store.publish("1151", snapshot_id, 1, "tester", "publish", "publish-time")
    response = client.get("/api/publication?semester=1151")
    full = client.get("/api/courses?semester=1151").json
    status = client.get("/api/status?semester=1151").json
    for field in ("semester", "publication_version", "published_kind", "snapshot_id", "updated_at"):
        assert response.json[field] == full.get(field) == status.get(field)
    assert response.json["updated_at"] == "finish"
    legacy = CourseStore(str(tmp_path / "legacy.db"))
    with sqlite3.connect(legacy.db_path) as conn:
        conn.execute("CREATE TABLE courses (semester TEXT)")
    monkeypatch.setattr(course_service, "_default_service", CourseCacheService(legacy))
    assert client.get("/api/courses?semester=1151").status_code == 503
    assert client.get("/api/status?semester=1151").status_code == 503
    assert client.get("/api/publication?semester=1151").status_code == 503


def test_lightweight_endpoint_never_reads_payload_tables(store, monkeypatch):
    snapshot_id = stage(store, "A", 1)
    store.publish("1151", snapshot_id, 1, "tester", "publish", "t")
    original = store._connect_readonly

    def protected_connection():
        conn = original()
        def authorize(action, table, column, _database, _source):
            if action == sqlite3.SQLITE_READ and table in (
                    "courses", "cache_offerings", "cache_observations", "cache_offering_observations"):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        conn.set_authorizer(authorize)
        return conn

    monkeypatch.setattr(store, "_connect_readonly", protected_connection)
    monkeypatch.setattr(store, "load_latest_snapshot", lambda *_: pytest.fail("full snapshot loaded"))
    monkeypatch.setattr("backend.db.classify", lambda *_: pytest.fail("classified"))
    monkeypatch.setattr(course_service, "_default_service", CourseCacheService(store))
    response = app.test_client().get("/api/publication?semester=1151")
    assert response.status_code == 200
    assert response.json["snapshot_id"] == snapshot_id


@pytest.mark.parametrize("corruption", ["missing", "version", "snapshot", "job", "run", "schema"])
def test_publication_fails_closed_for_bad_metadata(store, monkeypatch, corruption):
    snapshot_id = stage(store, "A", 1)
    store.publish("1151", snapshot_id, 1, "tester", "publish", "t")
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("PRAGMA ignore_check_constraints=ON")
        if corruption == "missing":
            conn.execute("DELETE FROM cache_publications WHERE semester='1151'")
        elif corruption == "version":
            conn.execute("UPDATE cache_publications SET version=0 WHERE semester='1151'")
        elif corruption == "snapshot":
            conn.execute("UPDATE cache_publications SET snapshot_id='missing' WHERE semester='1151'")
        elif corruption == "job":
            conn.execute("UPDATE cache_jobs SET status='failed'")
        elif corruption == "run":
            conn.execute("UPDATE cache_snapshots SET semester='1141' WHERE snapshot_id=?", (snapshot_id,))
        else:
            conn.execute("UPDATE cache_schema SET version=999")
    monkeypatch.setattr(course_service, "_default_service", CourseCacheService(store))
    response = app.test_client().get("/api/publication?semester=1151")
    assert response.status_code == (404 if corruption == "missing" else 503)


def test_publication_read_and_concurrent_publish_never_mix(store, monkeypatch):
    snapshot_id = stage(store, "A", 1)
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
    entered, release = threading.Event(), threading.Event()
    original = store._connect_readonly

    def controlled_read():
        conn = original()
        def trace(sql):
            if "SELECT s.finished_at FROM cache_snapshots" in sql:
                entered.set()
                release.wait(5)
        conn.set_trace_callback(trace)
        return conn

    monkeypatch.setattr(store, "_connect_readonly", controlled_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(store.load_publication, "1151")
        assert entered.wait(5)
        store.publish("1151", snapshot_id, 1, "tester", "publish", "publish-time")
        release.set()
        old = future.result(timeout=10)
    assert old["publication_version"] == 1 and old["published_kind"] == "v4"
    monkeypatch.setattr(store, "_connect_readonly", original)
    new = store.load_publication("1151")
    assert (new["publication_version"], new["published_kind"], new["snapshot_id"], new["updated_at"]) == (
        2, "v4", snapshot_id, "finish")

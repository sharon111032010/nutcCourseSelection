"""Semester cache, fenced update and observation regression tests (offline)."""
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.app import app
from tests.backend.cache_helpers import new_store, seed
from backend.course_observations import diagnose
from backend.crawler.cleaner import clean_course
from backend.db import CourseStore
from backend.services import course_service
from backend.services.course_service import CourseCacheService
from tests.backend.helpers import make_raw_row


@pytest.fixture
def store(tmp_path):
    store = new_store(tmp_path / "courses.db")
    seed(store)
    seed(store, "1021", "OTHER", 2)
    return store


def observation(code, **changes):
    raw = make_raw_row(course_id=code)
    raw.update(changes)
    return {"raw": raw, "provenance": {"clsno": "C1", "class_name": "查詢班",
                                      "page": 1, "row": 1, "list_url": "fixture"}}


def wait(service, job_id):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = service.job(job_id)
        if job["status"] != "running":
            return job
        time.sleep(.01)
    pytest.fail("job stuck")


def test_startup_and_gets_are_readonly_and_semester_scoped(store, monkeypatch):
    def forbidden(**kwargs):
        pytest.fail("GET/startup must never crawl")
    service = CourseCacheService(store, forbidden)
    service.startup()
    monkeypatch.setattr(course_service, "_default_service", service)
    client = app.test_client()
    assert client.get("/api/courses?semester=1151").json["courses"][0]["course_id"] == "OLD"
    assert client.get("/api/courses?semester=1021").json["courses"][0]["course_id"] == "OTHER"
    assert client.get("/api/status?semester=992").status_code == 404
    assert client.get("/api/courses?semester=1159").status_code == 400
    assert client.get("/api/courses?semester=1151&semester=1021").status_code == 400
    assert client.get("/api/courses").headers["Deprecation"] == "true"
    assert {x["value"] for x in client.get("/api/semesters").json["options"]} == {"1151", "1021"}
    assert client.post("/api/semester", json={"semester": "1021"}).status_code == 410
    assert client.post("/api/refresh", json={}).status_code == 403


def test_simultaneous_requests_are_independent(store, monkeypatch):
    service = CourseCacheService(store, lambda **kwargs: pytest.fail("unexpected crawl"))
    monkeypatch.setattr(course_service, "_default_service", service)
    def get(semester):
        with app.test_client() as client:
            return client.get(f"/api/courses?semester={semester}").json
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(get, ["1151", "1021"] * 20))
    assert all(result["courses"][0]["course_id"] == ("OLD" if result["semester"] == "1151" else "OTHER")
               for result in results)


def test_missing_db_is_not_created(tmp_path, monkeypatch):
    path = tmp_path / "missing" / "courses.db"
    service = CourseCacheService(CourseStore(str(path)), lambda **_: pytest.fail("unexpected crawl"))
    monkeypatch.setattr(course_service, "_default_service", service)
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", str(path.parent / "history.db"))
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    course_service.startup()
    assert not path.parent.exists()
    client = app.test_client()
    for endpoint in ("/api/courses?semester=1151", "/api/status?semester=1151",
                     "/api/publication?semester=1151", "/api/semesters", "/api/updates/1",
                     "/api/history/summary", "/api/history/explore",
                     "/api/history/courses?q=test", "/api/history/course?name=test"):
        assert client.get(endpoint).status_code == 503
        assert not path.parent.exists()
    assert client.get("/").status_code == 200
    assert client.get("/index.html").status_code == 200
    assert not path.parent.exists()


def test_update_old_snapshot_readable_and_global_slot_fenced(store):
    gate = threading.Event()
    entered = threading.Event()
    class Crawler:
        def __init__(self, sem, division):
            self.division = division
        def crawl_observations(self):
            entered.set()
            assert gate.wait(5)
            return [observation(self.division, ccid=1 if self.division == "day" else 2)]
    service = CourseCacheService(store, Crawler)
    job = service.start_update("1151")
    assert entered.wait(5)
    assert service.snapshot("1151")["courses"][0]["course_id"] == "OLD"
    assert CourseCacheService(store, Crawler).start_update("1021") is None
    gate.set()
    assert wait(service, job)["status"] == "succeeded"
    assert service.snapshot("1151")["courses"][0]["course_id"] == "OLD"
    snapshot_id = store.list_snapshots("1151")["snapshots"][-1]["snapshot_id"]
    store.publish("1151", snapshot_id, 1, "tester", "test", "time")
    assert {x["course_id"] for x in service.snapshot("1151")["courses"]} == {"day", "night"}
    assert service.snapshot("1021")["courses"][0]["course_id"] == "OTHER"
    with pytest.raises(ValueError, match="stale"):
        store.finish_job(job, [], {}, "late")


def test_job_is_not_successful_before_sqlite_commit(store):
    entered, gate = threading.Event(), threading.Event()
    class BlockingStore(CourseStore):
        def finish_job(self, *args, **kwargs):
            if kwargs.get("error") is None:
                entered.set()
                assert gate.wait(5)
            return super().finish_job(*args, **kwargs)
    class Crawler:
        def __init__(self, sem, division):
            self.division = division
        def crawl_observations(self):
            return [observation(self.division, ccid=1 if self.division == "day" else 2)]
    service = CourseCacheService(BlockingStore(store.db_path), Crawler)
    job = service.start_update("1151")
    assert entered.wait(5)
    assert service.job(job)["status"] == "running"
    assert service.snapshot("1151")["courses"][0]["course_id"] == "OLD"
    gate.set()
    assert wait(service, job)["status"] == "succeeded"


@pytest.mark.parametrize("failed_division", ["day", "night"])
def test_partial_failure_keeps_snapshot(store, failed_division):
    class Crawler:
        def __init__(self, sem, division):
            self.division = division
        def crawl_observations(self):
            if self.division == failed_division:
                raise ValueError("partial class/page")
            return [observation(self.division, ccid=1 if self.division == "day" else 2)]
    service = CourseCacheService(store, Crawler)
    job = service.start_update("1151")
    assert wait(service, job)["status"] == "failed"
    assert service.snapshot("1151")["courses"][0]["course_id"] == "OLD"
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM cache_offerings").fetchone()[0] == 2


def test_collision_diagnostic_preserved_and_published_ambiguous(store):
    class Crawler:
        def __init__(self, sem, division):
            self.division = division
        def crawl_observations(self):
            return [observation("A", class_name=self.division)]
    service = CourseCacheService(store, Crawler)
    job = service.start_update("1151")
    result = wait(service, job)
    assert result["status"] == "succeeded"
    assert json.loads(result["report"])["course_id"][0]["ambiguous"]
    snapshot_id = store.list_snapshots("1151")["snapshots"][-1]["snapshot_id"]
    courses = store.inspect_snapshot("1151", snapshot_id)["courses"]
    assert len(courses) == 2
    assert all(course["identity_ambiguous"] for course in courses)
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_observations WHERE job_id=?", (job,)).fetchone()[0] == 2


def test_write_failure_rolls_back_and_cannot_report_success(store):
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("CREATE TRIGGER reject_new BEFORE INSERT ON cache_offerings BEGIN SELECT RAISE(ABORT,'disk failure'); END")
    class Crawler:
        def __init__(self, sem, division):
            self.division = division
        def crawl_observations(self):
            return [observation(self.division, ccid=1 if self.division == "day" else 2)]
    service = CourseCacheService(store, Crawler)
    job = service.start_update("1151")
    assert wait(service, job)["status"] == "failed"
    assert service.snapshot("1151")["courses"][0]["course_id"] == "OLD"
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM cache_offerings").fetchone()[0] == 2


def test_old_fenced_job_cannot_overwrite_new_job(store):
    first = store.start_job("1151", "t1")
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE cache_jobs SET status='failed' WHERE id=?", (first,))
    second = store.start_job("1151", "t2")
    def item(code):
        raw = make_raw_row(course_id=code)
        return {"semester": "1151", "raw": raw, "clean": clean_course(raw, "1151", "day"), "provenance": {}}
    store.finish_job(second, [item("NEW")], {}, "t3")
    with pytest.raises(ValueError, match="stale"):
        store.finish_job(first, [item("STALE")], {}, "t4")
    assert store.load_latest_snapshot("1151")["courses"][0]["course_id"] == "OLD"
    assert len(store.list_snapshots("1151")["snapshots"]) == 2


def test_partial_source_rows_are_retained(store):
    class Crawler:
        def __init__(self, sem, division):
            self.observations = [observation("partial")]
        def crawl_observations(self):
            raise ValueError("second page failed")
    service = CourseCacheService(store, Crawler)
    job = service.start_update("1151")
    assert wait(service, job)["status"] == "failed"
    with sqlite3.connect(store.db_path) as conn:
        raw, provenance = conn.execute("SELECT raw_json,provenance FROM cache_observations WHERE job_id=?",
                                       (job,)).fetchone()
    assert json.loads(raw)["course_id"] == "partial"
    assert json.loads(provenance)["clsno"] == "C1"


def test_candidate_collisions_class_group_ccid_and_identical():
    def item(division, cls, group, ccid):
        clean = {"division": division, "course_id": "A", "class_name": cls, "group": group, "ccid": ccid}
        return {"semester": "1151", "raw": dict(clean), "clean": clean}
    rows = [item("day", "甲", "1", 1), item("day", "乙", "2", 2),
            item("night", "甲", "1", 1), item("day", "甲", "1", 1)]
    report = diagnose(rows)
    assert report["course_id"][0]["count"] == 4
    assert report["division_course_id"][0]["ambiguous"]
    assert not report["class_group"][0]["ambiguous"]
    assert report["ccid"][0]["ambiguous"]

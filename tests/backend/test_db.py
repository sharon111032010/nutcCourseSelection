"""db.py 的測試：CourseStore 對暫態資料庫的存讀行為。"""

import json
import sqlite3

import pytest

from backend.db import CourseStore


@pytest.fixture
def store(tmp_path):
    return CourseStore(db_path=str(tmp_path / "courses.db"))


def sample_course(course_id):
    return {"course_id": course_id, "course_name": f"課程{course_id}", "credits": 3}


def test_load_latest_snapshot_empty_db_returns_none(store):
    assert store.load_latest_snapshot("1151") is None


def test_save_and_load_roundtrip(store):
    courses = [sample_course("C1"), sample_course("C2")]
    store.save_snapshot("1151", courses, duplicate_skipped=2, parse_error_count=1, finished_at="2026-12-01T10:00:00+08:00")

    snapshot = store.load_latest_snapshot("1151")
    assert snapshot is not None
    assert snapshot["courses"] == courses
    assert snapshot["count"] == 2
    assert snapshot["duplicate_skipped"] == 2
    assert snapshot["parse_error_count"] == 1
    assert snapshot["updated_at"] == "2026-12-01T10:00:00+08:00"


def test_save_snapshot_overwrites_previous(store):
    store.save_snapshot("1151", [sample_course("C1"), sample_course("C2")], 0, 0, "t1")
    store.save_snapshot("1151", [sample_course("C3")], 0, 0, "t2")

    snapshot = store.load_latest_snapshot("1151")
    assert [c["course_id"] for c in snapshot["courses"]] == ["C3"]
    assert snapshot["count"] == 1
    assert snapshot["updated_at"] == "t2"


def test_semesters_are_independent(store):
    store.save_snapshot("1151", [sample_course("C1")], 0, 0, "t1")
    store.save_snapshot("1152", [sample_course("C2"), sample_course("C3")], 0, 0, "t2")

    assert store.load_latest_snapshot("1151")["count"] == 1
    assert store.load_latest_snapshot("1152")["count"] == 2
    assert store.load_latest_snapshot("1149") is None


def test_failed_run_does_not_touch_snapshot(store):
    store.save_snapshot("1151", [sample_course("C1")], 0, 0, "t1")
    store.record_failed_run("1151", "網站掛了", "t2")

    # 失敗記錄不影響既有的 ready 快照
    snapshot = store.load_latest_snapshot("1151")
    assert snapshot["count"] == 1
    assert snapshot["updated_at"] == "t1"

    # 但 crawl_runs 歷史裡會多一筆 error
    conn = sqlite3.connect(store.db_path)
    try:
        runs = conn.execute(
            "SELECT status, count, error FROM crawl_runs ORDER BY id"
        ).fetchall()
    finally:
        conn.close()
    assert runs == [("ready", 1, None), ("error", 0, "網站掛了")]


def test_empty_snapshot_is_still_a_valid_save(tmp_path):
    # 刻意設計：「技術上成功但結果是空的」也會覆蓋舊資料（見 README 已知限制）
    store = CourseStore(db_path=str(tmp_path / "courses.db"))
    store.save_snapshot("1151", [sample_course("C1")], 0, 0, "t1")
    store.save_snapshot("1151", [], 0, 0, "t2")

    snapshot = store.load_latest_snapshot("1151")
    assert snapshot["courses"] == []
    assert snapshot["count"] == 0


def test_data_is_stored_as_json(store):
    store.save_snapshot("1151", [sample_course("C1")], 0, 0, "t1")
    conn = sqlite3.connect(store.db_path)
    try:
        (data,) = conn.execute("SELECT data FROM courses").fetchone()
    finally:
        conn.close()
    assert json.loads(data)["course_id"] == "C1"

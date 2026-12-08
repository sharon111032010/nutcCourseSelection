"""Tests for the independent historical course database."""

import json
import os
import sqlite3

import pytest

from backend.history_store import DB_PATH, HistoryStore


@pytest.fixture
def store(tmp_path):
    return HistoryStore(tmp_path / "history.db")


def offering(course_id="C1", classes=None, **extra):
    return {
        "raw": {"course_id": course_id, "subject_html": "資料庫", "time_raw": "星期一"},
        "clean": {
            "course_id": course_id,
            "course_name": "資料庫",
            "teacher": "陳老師",
            "credits": 3,
            "hours": 3,
            "type": "必修",
            "students": 50,
            "capacity_min": 10,
            "capacity_max": 60,
            "division": "day",
            "source_url": "https://example.test/course",
            "parsed": {"parse_error": False},
        },
        "classes": classes or [],
        **extra,
    }


def query(store, sql, params=()):
    with sqlite3.connect(store.db_path) as conn:
        return conn.execute(sql, params).fetchall()


def test_default_and_forbidden_course_database_paths(tmp_path):
    assert DB_PATH.endswith(os.path.join("data", "history_courses.db"))
    with pytest.raises(ValueError):
        HistoryStore(tmp_path / "courses.db")
    with pytest.raises(ValueError):
        HistoryStore(":memory:")
    target = tmp_path / "courses.db"
    target.write_text("not a history database")
    link = tmp_path / "history.db"
    link.symlink_to(target)
    with pytest.raises(ValueError):
        HistoryStore(link)
    assert target.read_text() == "not a history database"


def test_path_is_rechecked_before_open(tmp_path):
    target = tmp_path / "courses.db"
    target.write_text("safe")
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    path.symlink_to(target)
    with pytest.raises(ValueError):
        store.load_snapshot("1151")
    assert target.read_text() == "safe"


def test_round_trip_fields_and_many_to_many_classes(store):
    cls_a = {"division": "day", "code": "D01", "name": "資工一"}
    cls_b = {"division": "day", "code": "D02", "name": "資工二"}
    first = offering(
        classes=[cls_a, cls_b, cls_a], fetched_at="fetch",
        validation_status="valid", parse_status="partial",
    )
    second = offering("C2", classes=[cls_a], identity_key="explicit")
    run_id = store.save_snapshot(
        "1151", [first, second], "finish", started_at="start",
        validation_status="valid", parse_status="partial",
        source_url="https://example.test/list", details={"pages": 2},
    )
    rows = store.load_snapshot("1151")
    assert rows[0]["raw"] == first["raw"]
    assert rows[0]["clean"] == first["clean"]
    assert rows[0]["classes"] == [cls_a, cls_b]
    assert rows[0]["identity_key"] is None
    assert rows[0]["source_url"] == first["clean"]["source_url"]
    assert rows[0]["fetched_at"] == "fetch"
    assert rows[0]["validation_status"] == "valid"
    assert rows[0]["parse_status"] == "partial"
    assert rows[1]["identity_key"] == "explicit"
    assert query(store, "SELECT COUNT(*) FROM classes") == [(2,)]
    assert query(store, "SELECT COUNT(*) FROM offering_classes") == [(3,)]
    assert query(store, "SELECT credits, teacher, course_type FROM offerings WHERE course_id='C1'") == [
        (3, "陳老師", "必修")
    ]
    run = query(
        store, "SELECT id, status, started_at, finished_at, offering_count, "
        "validation_status, parse_status, source_url, details_json FROM history_runs",
    )[0]
    assert run[:-1] == (run_id, "ready", "start", "finish", 2, "valid", "partial", "https://example.test/list")
    assert json.loads(run[-1]) == {"pages": 2}


def test_rerun_is_idempotent_and_does_not_affect_other_semesters_or_keys(store):
    item = offering(classes=[{"division": "day", "code": "A", "name": "一班"}])
    store.save_snapshot("1151", [item], "t1")
    store.save_snapshot("1151", [item], "t2")
    store.save_snapshot("1152", [item], "t3")
    store.save_snapshot("1151", [offering("OLD")], "t4", snapshot_key="archived")
    assert query(store, "SELECT COUNT(*) FROM snapshots") == [(3,)]
    assert query(store, "SELECT COUNT(*) FROM offerings") == [(3,)]
    assert query(store, "SELECT COUNT(*) FROM offering_classes") == [(2,)]
    assert query(store, "SELECT COUNT(*) FROM history_runs") == [(4,)]
    store.save_snapshot("1151", [], "t5")
    assert store.load_snapshot("1151") == []
    assert store.load_snapshot("1152")[0]["clean"]["course_id"] == "C1"
    assert store.load_snapshot("1151", "archived")[0]["clean"]["course_id"] == "OLD"
    assert store.load_snapshot("unknown") is None


def test_failure_and_transaction_rollback_preserve_last_success(store):
    item = offering()
    store.save_snapshot("1151", [item], "t1")
    before = store.load_snapshot("1151")
    with pytest.raises(sqlite3.IntegrityError):
        store.save_snapshot("1151", [offering("C2"), offering("C2")], "t2")
    assert store.load_snapshot("1151") == before
    assert query(store, "SELECT status FROM history_runs") == [("ready",)]
    store.record_failed_run("1151", "network", "t3", details={"retry": 2})
    assert store.load_snapshot("1151") == before
    assert query(store, "SELECT status, error FROM history_runs ORDER BY id") == [
        ("ready", None), ("error", "network")
    ]


def test_bad_class_and_unserializable_data_roll_back_everything(store):
    store.save_snapshot("1151", [offering()], "t1")
    bad_class = offering(classes=[
        {"division": "day", "code": "A", "name": "甲"},
        {"division": "day", "code": "A", "name": "乙"},
    ])
    with pytest.raises(ValueError, match="conflicting"):
        store.save_snapshot("1151", [bad_class], "t2")
    bad_json = offering()
    bad_json["raw"]["invalid"] = object()
    with pytest.raises(TypeError):
        store.save_snapshot("1151", [bad_json], "t3")
    assert store.load_snapshot("1151")[0]["clean"]["course_id"] == "C1"
    assert query(store, "SELECT COUNT(*) FROM history_runs") == [(1,)]


def test_identity_is_never_inferred_and_foreign_keys_are_enforced(store):
    store.save_snapshot("1151", [offering()], "t1")
    store.save_snapshot("1152", [offering()], "t2")
    assert query(store, "SELECT identity_key FROM offerings ORDER BY id") == [(None,), (None,)]
    store.save_snapshot("1151", [offering(identity_key="linked")], "t3")
    store.save_snapshot("1152", [offering(identity_key="linked")], "t4")
    assert query(store, "SELECT identity_key FROM offerings") == [("linked",), ("linked",)]
    conn = store._connect()
    try:
        with pytest.raises(sqlite3.IntegrityError):
            with conn:
                conn.execute("UPDATE offerings SET identity_key='not-created'")
    finally:
        conn.close()

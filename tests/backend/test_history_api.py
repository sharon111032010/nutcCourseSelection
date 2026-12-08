import hashlib
import json
import sqlite3

import pytest

from backend.app import app
from backend.crawler.cleaner import clean_course
from backend.history_matching import match
from backend.history_reader import read_history
from backend.history_store import HistoryStore
from backend.services import course_service
from helpers import make_raw_row


def offering(code, name, *, variant=None, category="人文", credits=2, classes=("甲班",), teacher="老師"):
    raw = make_raw_row(course_id=code, subject_html=name, teacher=teacher, students_raw="10")
    clean = clean_course(raw, "1121", "day")
    clean.update(category=category, pe_activity=variant, credits=credits)
    return {
        "raw": {"source_rows": [{"data": raw}]}, "clean": clean,
        "classes": [{"division": "day", "code": c, "name": c} for c in classes],
        "fetched_at": "2026", "validation_status": "verified", "parse_status": "ok",
    }


@pytest.fixture
def history(tmp_path, monkeypatch):
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    store.save_snapshot("1121", [
        offering("A", "心理學", classes=("甲班", "乙班")),
        offering("B", "語文", variant="手語", category=None),
        offering("C", "語文", variant="閩南語", category=None),
        offering("D", "單期"),
        offering("E", "衝突", credits=2),
    ], "now")
    store.save_snapshot("1122", [
        offering("X", "心理學", teacher="另一位"),
        offering("Y", "語文", variant="手語", category=None),
        offering("Z", "語文", variant="閩南語", category=None),
        offering("F", "衝突", credits=3),
    ], "now")
    store.save_snapshot("1131", [], "now")
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", str(path))
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    monkeypatch.setattr(course_service.CourseCacheService, "start_update", lambda *a, **kw: pytest.fail("爬蟲不可啟動"))
    monkeypatch.setattr(course_service.CourseCacheService, "semesters", lambda *a: pytest.fail("不可讀取即時快取"))
    return path, app.test_client()


def test_summary_and_full_range_matching(history):
    path, client = history
    before = hashlib.sha256(path.read_bytes()).digest()
    summary = client.get("/api/history/summary").get_json()
    assert summary["offering_count"] == 9
    assert summary["class_link_count"] == 10
    assert summary["semesters"][0]["categories"]["來源未標示領域"] == 2
    assert [s["state"] for s in summary["semesters"]] == [
        "present", "present", "empty", "missing", "missing", "missing",
    ]
    assert summary["semesters"][2]["offerings"] == 0
    assert summary["semesters"][3]["offerings"] is None
    assert not summary["reviews_loaded"]
    course = client.get("/api/history/course", query_string={"name": "心理學"}).get_json()
    assert [r["parent_status"] for r in course["offerings"]] == ["candidate", "candidate"]
    assert course["summary"]["semesters"][0]["offerings"] == 1
    assert len(course["offerings"][0]["classes"]) == 2
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_search_normalization_conflict_unknown_and_variants(history):
    _, client = history
    response = client.get("/api/history/courses", query_string={"q": " 心理 "})
    assert response.status_code == 200
    assert response.json["results"][0]["name"] == "心理學"
    for q, status in [("衝突", "conflict"), ("單期", "unknown")]:
        results = client.get("/api/history/courses", query_string={"q": q}).json["results"]
        assert results[0]["parent_status_counts"][status] > 0
    detail = client.get("/api/history/course", query_string={"name": " 語文 "}).json
    variants = [r for r in detail["frequency"] if r["level"] == "variant"]
    assert {r["subject_variants"][0] for r in variants} == {"手語", "閩南語"}
    assert client.get("/api/history/courses?q=不存在").json["results"] == []


def test_partial_review_and_private_fields(history, tmp_path, monkeypatch):
    path, client = history
    data = read_history(path)
    rows = match(data["offerings"])
    row = next(r for r in rows if r["course_id"] == "A")
    review = {
        "rule_version": "1", "reviewer": "private", "evidence": "secret",
        "created_at": "now", "parent_identity": "psych",
        "entries": [{"semester": row["semester"], "snapshot_key": row["snapshot_key"],
                     "course_id": row["course_id"], "fingerprint": row["fingerprint"]}],
    }
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps(review), encoding="utf-8")
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", [str(review_path)])
    result = client.get("/api/history/course", query_string={"name": "心理學"})
    assert result.status_code == 200
    assert result.json["reviews_loaded"]
    assert {r["parent_status"] for r in result.json["offerings"]} == {"candidate", "confirmed"}
    assert "private" not in result.text and "secret" not in result.text
    assert "fingerprint" not in result.text and "reviews" not in result.json["offerings"][0]
    review["entries"][0]["fingerprint"] = "stale"
    review_path.write_text(json.dumps(review), encoding="utf-8")
    result = client.get("/api/history/summary")
    assert result.status_code == 500
    assert result.json["error"]["code"] == "history_review_invalid"
    assert str(tmp_path) not in result.text


def test_errors_and_no_database_creation(history, tmp_path, monkeypatch):
    _, client = history
    for path in ["/api/history/courses", "/api/history/courses?q=", "/api/history/courses?q=" + "x" * 101,
                 "/api/history/summary?db=other", "/api/history/course?name=A&review=file",
                 "/api/history/courses?q=a&q=b"]:
        result = client.get(path)
        assert result.status_code == 400
        assert result.json["error"]["code"] == "invalid_query"
    assert client.get("/api/history/course?name=不存在").status_code == 404
    missing = tmp_path / "absent.db"
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", str(missing))
    result = client.get("/api/history/summary")
    assert result.status_code == 503 and result.json["error"]["code"] == "history_db_missing"
    assert not missing.exists()
    bad = tmp_path / "bad.db"
    sqlite3.connect(bad).close()
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", str(bad))
    result = client.get("/api/history/summary")
    assert result.status_code == 500 and result.json["error"]["code"] == "history_data_invalid"
    assert str(tmp_path) not in result.text


def test_bad_json_and_review_settings(history, tmp_path, monkeypatch):
    path, client = history
    review = tmp_path / "bad-review.json"
    review.write_text("{not json", encoding="utf-8")
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", [str(review)])
    invalid_review = client.get("/api/history/summary")
    assert invalid_review.status_code == 500
    assert invalid_review.json["error"]["code"] == "history_review_invalid"
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", "not-a-list")
    assert client.get("/api/history/summary").json["error"]["code"] == "history_review_invalid"
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE offerings SET clean_json='broken' WHERE course_id='A'")
    result = client.get("/api/history/summary")
    assert result.status_code == 500 and result.json["error"]["code"] == "history_data_invalid"

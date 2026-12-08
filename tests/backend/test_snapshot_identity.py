"""Offline source classification and snapshot-scoped identity tests."""
import copy
import json
import sqlite3

import pytest

from tests.backend.cache_helpers import new_store, seed
from backend.course_observations import classify
from backend.crawler.cleaner import clean_course
from backend.crawler.crawler import NutcCrawler
from backend.db import CourseStore
from backend.services.course_service import CourseCacheService
from tests.backend.helpers import make_raw_row


def item(code="D1", ccid=1, division="day", clsno="C1", **changes):
    raw = make_raw_row(course_id=code, ccid=ccid, **changes)
    return {"semester": "1151", "raw": raw, "clean": clean_course(raw, "1151", division),
            "provenance": {"clsno": clsno, "class_name": "查詢班", "list_url": "fixture",
                           "page": 1, "row": 1}}


def labels(report, index):
    return set(report["candidates"][index]["reasons"])


def test_repeated_observation_is_not_confirmed_or_merged():
    one, two = item(), item(clsno="C2")
    result = classify([one, two])
    assert len(result["candidates"]) == 2
    assert labels(result, 0) == {"REPEATED_OBSERVATION_CANDIDATE"}
    assert labels(result, 1) == labels(result, 0)
    incident = result["incidents"][0]
    assert {x["clsno"] for x in incident["sources"]} == {"C1", "C2"}
    assert incident["fields"] == []


def test_multiple_collision_labels_fields_and_source_positions():
    rows = [item(), item("D1", 2, "night", "C2", class_name="乙", group="2"),
            item("D2", 1, "day", "C3", teacher="另一位")]
    result = classify(rows)
    assert {"CROSS_DIVISION", "SAME_COURSE_ID_DIFFERENT_CCID",
            "CLASS_OR_GROUP_CONFLICT", "SAME_CCID_DIFFERENT_CONTENT"} <= labels(result, 0)
    incidents = result["incidents"]
    assert any("raw.teacher" in x["fields"] for x in incidents)
    assert any("clean.group" in x["fields"] for x in incidents)
    assert any(source["observation_id"] == 2 and source["row"] == 1
               for incident in incidents for source in incident["sources"])


@pytest.mark.parametrize("part,field", [("clean", "ccid"), ("clean", "course_id"),
                                       ("provenance", "clsno"), ("provenance", "class_name"),
                                       ("provenance", "list_url"), ("provenance", "page"),
                                       ("provenance", "row")])
def test_missing_identity_or_context_is_ambiguous(part, field):
    row = item()
    row[part][field] = None
    result = classify([row], complete=False)
    assert labels(result, 0) == {"MISSING_ID_OR_CONTEXT", "INCOMPLETE_SOURCE"}
    assert result["incidents"][0]["fields"]


@pytest.mark.parametrize("field,value", [("ccid", None), ("ccid", "bad"),
                                         ("ccid", True), ("course_id", "  ")])
def test_missing_source_identifier_cannot_prove_other_singletons_safe(field, value):
    missing = item("D2", 2)
    missing["clean"][field] = value
    result = classify([item(), missing])
    assert "POSSIBLE_MISSING_ID_COLLISION" in labels(result, 0)
    assert "MISSING_ID_OR_CONTEXT" in labels(result, 1)


def test_real_observation_crawler_parser_preserves_query_and_row(monkeypatch):
    headings = ["序", "課程代碼", "開課班級", "課程", "組別", "上課時間/教室", "修別",
                "時數 / 學分", "選課人數", "上課教師", "人數限制", "開放外系", "執行"]
    cells = ["1", "D0001", "開課班", "課名", "---", "", "選", "2 / 2", "3", "教師",
             "10 ~ 50", "是", '<a onclick="course_detail(1)">詳細</a>']
    html = ('<select id="sem"><option value="1151">1151</option></select>'
            '<div class="list_info">共有 1 門課程</div>'
            '<script>var url="course_details.aspx?sem=1151";</script>'
            '<table class="grid_view"><tr>' + "".join(f"<th>{x}</th>" for x in headings) +
            "</tr><tr>" + "".join(f"<td>{x}</td>" for x in cells) + "</tr></table>")
    crawler = NutcCrawler(sem="1151", division="day")
    monkeypatch.setattr(crawler, "fetch_class_list", lambda: [("C1", "查詢甲"), ("C2", "查詢乙")])
    monkeypatch.setattr(crawler, "_get", lambda url: html)
    observations = crawler.crawl_observations()
    assert len(observations) == 2
    assert [x["provenance"]["clsno"] for x in observations] == ["C1", "C2"]
    assert all(x["provenance"]["row"] == 1 and x["raw"]["ccid"] == 1 for x in observations)
    assert observations[0]["raw"]["class_name"] == "開課班"
    assert observations[0]["provenance"]["class_name"] == "查詢甲"


def test_persisted_snapshot_ids_and_candidate_relations(tmp_path):
    store = new_store(tmp_path / "courses.db")

    def publish(rows):
        job = store.start_job("1151", "start")
        store.finish_job(job, rows, {}, "done")
        snapshot_id = store.list_snapshots("1151")["snapshots"][-1]["snapshot_id"]
        pointer = store.list_snapshots("1151")["published"]
        version = pointer["version"] if pointer else 0
        store.publish("1151", snapshot_id, version, "tester", "test", "done")
        return store.load_latest_snapshot("1151")

    one = item("D1", 1)
    repeated = item("D1", 1, clsno="C2")
    singleton = item("D2", 2, clsno="C3")
    first = publish([one, repeated, singleton])
    assert [x["identity_ambiguous"] for x in first["courses"]] == [True, True, False]
    assert first["courses"][2]["snapshot_id"] == first["snapshot_id"]
    assert first["courses"][2]["identity_scheme"] == "snapshot-v4"
    assert CourseStore(store.db_path).load_latest_snapshot("1151") == first
    second = publish([copy.deepcopy(one), copy.deepcopy(repeated), copy.deepcopy(singleton)])
    assert second["snapshot_id"] != first["snapshot_id"]
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM cache_offering_observations").fetchone()[0] == 6
        assert conn.execute("SELECT count(*) FROM cache_observations").fetchone()[0] == 6
        assert conn.execute("SELECT count(*) FROM cache_offerings WHERE snapshot_id=?",
                            (first["snapshot_id"],)).fetchone()[0] == 3


def test_failed_collection_preserves_old_snapshot_and_partial_observation(tmp_path):
    store = new_store(tmp_path / "courses.db")
    seed(store)

    class BrokenCrawler:
        def __init__(self, sem, division):
            self.observations = [{"raw": item()["raw"], "provenance": item()["provenance"]}]
        def crawl_observations(self):
            raise ValueError("incomplete source")

    service = CourseCacheService(store, BrokenCrawler)
    job = store.start_job("1151", "start")
    service._run_update(job, "1151")
    assert store.load_latest_snapshot("1151")["courses"][0]["course_id"] == "OLD"
    report = json.loads(store.get_job(job)["report"])
    assert "INCOMPLETE_SOURCE" in report["classification"]["candidates"][0]["reasons"]
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM cache_observations").fetchone()[0] == 2


def test_incomplete_published_snapshot_never_silently_falls_back(tmp_path):
    store = new_store(tmp_path / "courses.db")
    job = store.start_job("1151", "start")
    store.finish_job(job, [item()], {}, "done")
    snapshot_id = store.list_snapshots("1151")["snapshots"][0]["snapshot_id"]
    store.publish("1151", snapshot_id, 0, "tester", "test", "done")
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("DELETE FROM cache_offerings")
    with pytest.raises(ValueError, match="incomplete"):
        store.load_latest_snapshot("1151")


def test_snapshot_id_collision_rolls_back_without_reuse(tmp_path, monkeypatch):
    store = new_store(tmp_path / "courses.db")
    job = store.start_job("1151", "start")
    store.finish_job(job, [item()], {}, "done")
    snapshot_id = store.list_snapshots("1151")["snapshots"][0]["snapshot_id"]
    store.publish("1151", snapshot_id, 0, "tester", "test", "done")
    first = store.load_latest_snapshot("1151")
    monkeypatch.setattr("backend.db.uuid.uuid4", lambda: type("ID", (), {"hex": first["snapshot_id"]})())
    job = store.start_job("1151", "start2")
    with pytest.raises(sqlite3.IntegrityError):
        store.finish_job(job, [item("D2", 2)], {}, "done2")
    assert store.load_latest_snapshot("1151") == first
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT count(*) FROM cache_snapshots").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM cache_jobs WHERE status='succeeded'").fetchone()[0] == 1



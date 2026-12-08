import copy
import hashlib
import json
import sqlite3

import pytest

from backend import history_analysis as analysis
from backend.crawler.cleaner import clean_course
from backend.history_matching import match
from backend.history_reader import read_history
from backend.history_store import HistoryStore
from helpers import make_raw_row


def item(course_id, name, *, variant=None, category=None, teacher="甲", classes=("班一",), students="10"):
    raw = make_raw_row(course_id=course_id, subject_html=name, teacher=teacher, students_raw=students)
    clean = clean_course(raw, "1131", "day")
    clean.update(category=category, pe_activity=variant)
    return {"raw": {"source_rows": [{"data": raw, "list_url": "example"}]}, "clean": clean,
            "classes": [{"division": "day", "code": c, "name": c} for c in classes],
            "fetched_at": "2026", "validation_status": "verified", "parse_status": "ok"}


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "history.db"
    store = HistoryStore(path)
    store.save_snapshot("1131", [
        item("A", "心理學", category="人文", classes=("班一", "班二")),
        item("B", "本土語文", variant="臺灣手語"),
        item("C", "本土語文", variant="閩南語文"),
        item("D", "單期課程", category="人文"),
    ], "now")
    store.save_snapshot("1132", [
        item("X", "心理學", category="人文", teacher="乙"),
        item("Y", "本土語文", variant="臺灣手語"),
        item("Z", "本土語文", variant="閩南語文"),
        item("A", "不同課程", category="人文"),
    ], "now")
    return path


def load(path):
    data = read_history(path, ["1131", "1132", "1141"])
    return data, match(data["offerings"])


def test_read_only_and_separate_missing_snapshot(database):
    before = hashlib.sha256(database.read_bytes()).digest()
    data, rows = load(database)
    assert [x["state"] for x in data["coverage"]] == ["present", "present", "missing"]
    assert len(rows) == 8
    assert sum(len(r["classes"]) for r in rows) == 9
    assert hashlib.sha256(database.read_bytes()).digest() == before


def test_missing_database_not_created(tmp_path):
    path = tmp_path / "absent.db"
    with pytest.raises(ValueError, match="不存在"):
        read_history(path)
    assert not path.exists()


def test_schema_and_json_errors_are_not_silent(tmp_path):
    path = tmp_path / "empty.db"
    sqlite3.connect(path).close()
    with pytest.raises(sqlite3.Error):
        read_history(path)


def test_broken_json_is_rejected(database):
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE offerings SET clean_json='not json' WHERE course_id='A'")
    with pytest.raises(ValueError):
        read_history(database, ["1131"])


def test_empty_and_missing_are_distinct(tmp_path):
    path = tmp_path / "empty-history.db"
    HistoryStore(path).save_snapshot("1131", [], "now")
    data = read_history(path, ["1131", "1132"])
    assert [x["state"] for x in data["coverage"]] == ["empty", "missing"]
    stats = analysis.summary(data, [])
    assert stats["semesters"][0]["offerings"] == 0
    assert stats["semesters"][1]["offerings"] is None


def test_candidate_is_not_confirmed_and_course_id_not_matching(database):
    _, rows = load(database)
    psychology = [r for r in rows if r["normalized_name"] == "心理學"]
    assert [r["parent_status"] for r in psychology] == ["candidate", "candidate"]
    assert all(r["variant_status"] == "unknown" for r in psychology)
    reused = [r for r in rows if r["course_id"] == "A"]
    assert reused[0]["normalized_name"] != reused[1]["normalized_name"]
    assert reused[1]["parent_status"] == "unknown"


def test_distinct_variants_not_merged(database):
    _, rows = load(database)
    frequency = analysis.frequency(rows)
    variants = [x for x in frequency if x["level"] == "variant"]
    assert len(variants) == 2
    assert {x["subject_variants"][0] for x in variants} == {"臺灣手語", "閩南語文"}
    assert all(x["semester_count"] == 2 and x["status"] == "candidate" for x in variants)


def test_conflicting_credits_and_category_flagged(database):
    data, _ = load(database)
    rows = copy.deepcopy(data["offerings"])
    psychological = [r for r in rows if r["clean"]["course_name"] == "心理學"]
    psychological[0]["clean"]["credits"] = 4
    assert {r["parent_status"] for r in match(rows) if r["normalized_name"] == "心理學"} == {"conflict"}


def test_summary_granularity_and_unknown_category(database):
    data, rows = load(database)
    result = analysis.summary(data, rows)
    assert result["offering_count"] == 8
    assert result["class_link_count"] == 9
    assert result["semesters"][0]["categories"][analysis.UNMARKED] == 2
    assert result["semesters"][2]["offerings"] is None
    assert result["status_counts_offerings"]["parent"]["confirmed"] == 0


def test_frequency_semesters_do_not_count_groups_twice(database):
    _, rows = load(database)
    parent = next(x for x in analysis.frequency(rows) if x["level"] == "parent" and x["names"] == ["本土語文"])
    assert parent["semester_count"] == 2
    assert parent["offering_count"] == 4


def test_review_persists_outside_db_and_stale_is_rejected(database, tmp_path):
    data = read_history(database, ["1131", "1132"])
    rows = match(data["offerings"])
    review = analysis.prepare_review(rows, "本土語文", "臺灣手語", "native", "sign", "審核者", "已核對來源")
    path = tmp_path / "review.json"
    analysis.write_output(review, str(path), "json")
    result = match(data["offerings"], analysis.load_reviews([path]))
    confirmed = [r for r in result if r["parent_status"] == "confirmed"]
    assert len(confirmed) == 2
    assert {r["variant_identity"] for r in confirmed} == {"sign"}
    changed = copy.deepcopy(data["offerings"])
    next(r for r in changed if r["course_id"] == "B")["clean"]["teacher"] = "變更"
    with pytest.raises(ValueError, match="過期"):
        match(changed, [review])


def test_different_variants_cannot_share_variant_identity(database):
    data = read_history(database, ["1131", "1132"])
    rows = match(data["offerings"])
    first = analysis.prepare_review(rows, "本土語文", "臺灣手語", "native", "same", "甲", "核對")
    second = analysis.prepare_review(rows, "本土語文", "閩南語文", "native", "same", "甲", "核對")
    with pytest.raises(ValueError, match="不同"):
        match(data["offerings"], [first, second])


def test_parent_review_can_be_extended_with_variant_review(database):
    data = read_history(database, ["1131", "1132"])
    rows = match(data["offerings"])
    parent = analysis.prepare_review(rows, "本土語文", None, "native", None, "甲", "母課程依據")
    after_parent = match(data["offerings"], [parent])
    variant = analysis.prepare_review(after_parent, "本土語文", "臺灣手語", "native", "sign", "乙", "子項依據")
    result = match(data["offerings"], [parent, variant])
    sign = [r for r in result if r["variant_identity"] == "sign"]
    assert len(sign) == 2
    assert len(sign[0]["reviews"]) == 2


def test_confirm_requires_evidence_and_multiple_semesters(database):
    data, rows = load(database)
    with pytest.raises(ValueError):
        analysis.prepare_review(rows, "心理學", None, "id", None, "甲", "")
    with pytest.raises(ValueError, match="兩個學期"):
        analysis.prepare_review(rows, "單期課程", None, "id", None, "甲", "依據")


def test_output_never_overwrites_database(database):
    before = database.read_bytes()
    with pytest.raises(FileExistsError):
        analysis.write_output({"records": []}, database, "json")
    assert database.read_bytes() == before


def test_cli_json_csv_and_course_details(database, tmp_path, capsys):
    args = ["--db", str(database), "--semesters", "1131", "1132"]
    assert analysis.main(["offerings", *args, "--course", "心理學"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert len(result["records"]) == 2
    assert result["records"][0]["teacher"] == "甲"
    assert result["records"][1]["teacher"] == "乙"
    output = tmp_path / "summary.csv"
    assert analysis.main(["summary", *args, "--format", "csv", "--output", str(output)]) == 0
    assert "來源未標示領域" in output.read_text()
    assert analysis.main(["summary", *args, "--format", "csv", "--output", str(output)]) == 1


def test_cli_confirm_and_read_review(database, tmp_path, capsys):
    args = ["--db", str(database), "--semesters", "1131", "1132"]
    review = tmp_path / "review.json"
    before = database.read_bytes()
    assert analysis.main([
        "confirm", *args, "--course", "本土語文", "--variant", "臺灣手語",
        "--parent-identity", "native", "--variant-identity", "sign",
        "--reviewer", "審核者", "--evidence", "查核來源", "--output", str(review),
    ]) == 0
    assert analysis.main(["offerings", *args, "--review", str(review), "--course", "本土語文"]) == 0
    records = json.loads(capsys.readouterr().out)["records"]
    assert sum(r["variant_status"] == "confirmed" for r in records) == 2
    assert sum(r["variant_status"] == "candidate" for r in records) == 2
    assert database.read_bytes() == before

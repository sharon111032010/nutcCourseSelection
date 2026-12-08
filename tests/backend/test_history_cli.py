import copy
import sqlite3

import pytest

from backend import history
from backend.crawler.cleaner import clean_course
from backend.history_collector import CollectionError
from backend.history_store import HistoryStore
from helpers import make_raw_row


def make_item(class_name="通識三Ａ"):
    raw = make_raw_row(class_name=class_name)
    return {"raw": raw, "clean": clean_course(raw, "1131", "day"), "list_url": "https://example.test/list"}


def test_merged_classes_and_raw_rows_survive(tmp_path):
    rows = [make_item("通識三Ａ"), make_item("通識三Ｂ")]
    offerings = history.merge_offerings(rows, "2026-01-01")
    assert len(offerings) == 1
    assert [c["name"] for c in offerings[0]["classes"]] == ["通識三Ａ", "通識三Ｂ"]
    assert len(offerings[0]["raw"]["source_rows"]) == 2
    store = HistoryStore(tmp_path / "history.db")
    store.save_snapshot("1131", offerings, "2026-01-01")
    saved = store.load_snapshot("1131")
    assert len(saved[0]["classes"]) == 2
    assert len(saved[0]["raw"]["source_rows"]) == 2


def test_conflicting_duplicate_rejected():
    item = make_item()
    other = copy.deepcopy(item)
    other["clean"]["teacher"] = "其他教師"
    with pytest.raises(CollectionError, match="不一致"):
        history.merge_offerings([item, other], "now")


def test_incomplete_crawl_records_failure_and_keeps_previous(tmp_path, monkeypatch):
    store = HistoryStore(tmp_path / "history.db")
    old = history.merge_offerings([make_item()], "now")
    store.save_snapshot("1131", old, "before")

    class FakeCrawler:
        def __init__(self, *args, **kwargs):
            self.rows = [make_item()]
            self.verified_divisions = []
            self.requests = 1
            self.http_successes = 1
            self.http_errors = 0

        def collect(self, progress=None):
            raise CollectionError("partial", "缺頁")

    monkeypatch.setattr(history, "HistoryCrawler", FakeCrawler)
    report = history.collect_one("1131", object(), store=store)
    assert report["status"] == "partial"
    assert report["sqlite"] == "failure_recorded"
    saved = store.load_snapshot("1131")
    assert saved[0]["raw"] == old[0]["raw"]
    assert saved[0]["clean"] == old[0]["clean"]


def test_dry_run_does_not_write(monkeypatch):
    class FakeCrawler:
        def __init__(self, *args, **kwargs):
            self.rows = [make_item()]
            self.verified_divisions = ["day", "night"]
            self.requests = self.http_successes = 4
            self.http_errors = 0

        def collect(self, progress=None):
            return self.rows

    monkeypatch.setattr(history, "HistoryCrawler", FakeCrawler)
    report = history.collect_one("1131", object(), dry_run=True)
    assert report["status"] == "complete"
    assert report["sqlite"] == "dry_run"
    assert report["offerings"] == 1


def test_official_rejects_outside_scope():
    with pytest.raises(SystemExit):
        history.main(["--semesters", "1152"])


def test_summary_does_not_create_database(tmp_path, monkeypatch, capsys):
    path = tmp_path / "history.db"
    monkeypatch.setattr(history, "DB_PATH", str(path))
    history.summary()
    assert not path.exists()
    assert "尚無" in capsys.readouterr().out


def test_storage_failure_is_reported(monkeypatch):
    class FakeCrawler:
        rows = [make_item()]
        verified_divisions = ["day", "night"]
        requests = http_successes = 4
        http_errors = 0
        def __init__(self, *args, **kwargs):
            pass
        def collect(self, progress=None):
            return self.rows

    class BrokenStore:
        def save_snapshot(self, *args, **kwargs):
            raise sqlite3.OperationalError("disk failure")
        def record_failed_run(self, *args, **kwargs):
            raise sqlite3.OperationalError("disk failure")

    monkeypatch.setattr(history, "HistoryCrawler", FakeCrawler)
    report = history.collect_one("1131", object(), store=BrokenStore())
    assert report["status"] == "storage_error"
    assert report["sqlite"] == "failed"


def test_http_error_stops_later_semesters(monkeypatch):
    calls = []

    def fake_collect(semester, limiter, dry_run, store):
        calls.append(semester)
        return {"semester": semester, "status": "http_error"}

    monkeypatch.setattr(history, "collect_one", fake_collect)
    assert history.main(["--semesters", "1131", "1132", "--dry-run"]) == 1
    assert calls == ["1131"]

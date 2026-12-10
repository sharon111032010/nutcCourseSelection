import hashlib
import json
import sqlite3

import pytest

from backend.app import app
from backend.history_matching import match
from backend.history_reader import read_published_history
from backend.services.course_service import CourseCacheService
from backend.services import course_service
from scripts import demo_release
from tests.backend.cache_helpers import new_store, observation, stage


def test_release_copies_only_successes_and_publishes_without_changing_source(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_release, "ROOT", tmp_path)
    monkeypatch.setattr(demo_release, "code_version", lambda: {
        "git_head": "fixture", "working_tree_modified": True, "entrypoint_sha256": "fixture"})
    src = tmp_path / "source.db"
    store = new_store(src)
    first = stage(store, semester="1141", code="ONE", ccid=1)
    second = stage(store, semester="1142", code="TWO", ccid=2)
    failed = store.start_job("1131", "start")
    store.finish_job(failed, [], {}, "finish", error="failed")
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    run = tmp_path / "release"
    manifest = demo_release.build(run, [(src, ("1141", "1142"))])
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before
    assert manifest["snapshot_count"] == 2
    assert manifest["observation_count"] == 2
    assert {x["snapshot_id"] for x in manifest["snapshots"]} == {first, second}
    assert [x["publication_version"] for x in manifest["snapshots"]] == [1, 1]
    assert hashlib.sha256((run / "course_cache.db").read_bytes()).hexdigest() == manifest["database"]["sha256"]
    assert (run / "manifest.sha256").read_text().startswith(
        hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest())
    assert json.loads((run / "manifest.json").read_text()) == manifest
    assert all(len(item["source_snapshot_sha256"]) == 64 for item in manifest["snapshots"])
    src.rename(tmp_path / "source-not-available.db")
    assert demo_release.verify_existing(run)["snapshot_count"] == 2
    assert len(read_published_history(run / "course_cache.db")["offerings"]) == 2
    with pytest.raises(FileExistsError):
        demo_release.build(run, [(src, ("1141", "1142"))])
    manifest["snapshots"][0]["source_snapshot_sha256"] = "0" * 64
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run / "manifest.sha256").write_text(
        hashlib.sha256((run / "manifest.json").read_bytes()).hexdigest() + "  manifest.json\n")
    with pytest.raises(ValueError, match="snapshot content hash"):
        demo_release.verify_existing(run)
    (run / "manifest.json").write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="manifest hash"):
        demo_release.verify_existing(run)


def test_release_refuses_unexpected_mapping_and_source_sidecar(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_release, "ROOT", tmp_path)
    src = tmp_path / "source.db"
    store = new_store(src)
    stage(store, semester="1141")
    with pytest.raises(ValueError, match="unexpected successful"):
        demo_release.build(tmp_path / "wrong", [(src, ("1142",))])
    (tmp_path / "source.db-wal").touch()
    with pytest.raises(ValueError, match="sidecar"):
        demo_release.build(tmp_path / "sidecar", [(src, ("1141",))])


def test_v4_history_uses_observation_identity_and_live_publication(tmp_path, monkeypatch):
    store = new_store(tmp_path / "cache.db")
    terms = [f"11{year}{term}" for year in range(0, 4) for term in (1, 2)][:7]
    for semester in terms:
        rows = [observation(semester, "DUP", 1), observation(semester, "DUP", 1),
                observation(semester, "UNIQUE", 2)]
        snapshot = stage(store, semester=semester, rows=rows)
        store.publish(semester, snapshot, 0, "tester", "fixture", "now")
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", None)
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    monkeypatch.setattr(course_service, "_default_service", CourseCacheService(store))
    client = app.test_client()
    assert len(client.get("/api/semesters").json["options"]) == 7
    summary = client.get("/api/history/summary")
    assert summary.status_code == 200
    assert summary.json["offering_count"] == 21
    assert len(summary.json["semesters"]) == 7
    result = client.get("/api/history/explore?min_semesters=7&page_size=1")
    assert result.status_code == 200
    assert result.json["pagination"]["total_groups"] == 1
    version = result.json["data_version"]
    detail = client.get("/api/history/course", query_string={
        "name": "計算導論", "data_version": version, "semester": terms[0]})
    assert detail.status_code == 200
    assert len(detail.json["offerings"]) == 21
    assert len([r for r in detail.json["offerings"] if r["matches_filter"]]) == 3
    assert sum(r["identity_ambiguous"] for r in detail.json["offerings"]) == 14
    assert all("fingerprint" not in r for r in detail.json["offerings"])
    evidence_row = match(read_published_history(store.db_path)["offerings"])[0]
    review = {"rule_version": "1", "reviewer": "tester", "evidence": "reviewed",
              "created_at": "now", "parent_identity": "identity",
              "entries": [{"semester": evidence_row["semester"],
                           "snapshot_key": evidence_row["snapshot_key"],
                           "course_id": evidence_row["course_id"],
                           "offering_id": evidence_row["offering_id"],
                           "fingerprint": evidence_row["fingerprint"]}]}
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps(review), encoding="utf-8")
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", (review_path,))
    confirmed = client.get("/api/history/course?name=計算導論")
    assert confirmed.status_code == 200
    assert sum(row["parent_status"] == "confirmed" for row in confirmed.json["offerings"]) == 1
    review["entries"][0]["course_id"] = "WRONG"
    review_path.write_text(json.dumps(review), encoding="utf-8")
    assert client.get("/api/history/summary").json["error"]["code"] == "history_review_invalid"
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    replacement = stage(store, semester=terms[0], code="NEW", ccid=3)
    store.publish(terms[0], replacement, 1, "tester", "new publication", "later")
    assert client.get("/api/history/explore", query_string={"data_version": version}).status_code == 409
    assert client.get("/api/history/course", query_string={
        "name": "計算導論", "data_version": version}).status_code == 409
    rows = match(read_published_history(store.db_path)["offerings"])
    assert len(rows) == 19


def test_v4_cache_invalidates_and_revalidates_corrupted_data(tmp_path, monkeypatch):
    store = new_store(tmp_path / "cache.db")
    snapshot = stage(store, semester="1151")
    store.publish("1151", snapshot, 0, "tester", "fixture", "now")
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", None)
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    monkeypatch.setattr(course_service, "_default_service", CourseCacheService(store))
    client = app.test_client()
    assert client.get("/api/history/summary").status_code == 200
    # A database change is not allowed to reuse the cached classification.
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("UPDATE cache_offerings SET data='{}'")
    response = client.get("/api/history/summary")
    assert response.status_code == 500
    assert response.json["error"]["code"] == "history_data_invalid"

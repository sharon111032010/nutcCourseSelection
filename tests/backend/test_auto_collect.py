"""All source responses are synthetic; never contact the school."""
import json
import os
from urllib.parse import parse_qs, urlsplit

import pytest

from backend import config
from backend.auto_collect import candidates, run, settings
from backend.app import app
from backend.services import course_service
from tests.backend.cache_helpers import new_store as create_store, seed
from tests.backend.test_batch_collect import Clock, Response, Session, html
from backend.batch_collect import StrictTransport
from scripts.auto_collect import check_marker, main as cli_main


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")


def new_store(path):
    path = path.parent / "data" / "auto_collection" / path.name
    store = create_store(path)
    info = path.stat()
    path.with_name(path.name + ".auto-collect.json").write_text(
        json.dumps({"format": 1, "device": info.st_dev, "inode": info.st_ino}))
    return store


def js():
    return "\n".join(
        f'g_Clsno["{prefix}_{sem}"] = [["{prefix}1","班級"]];'
        for sem in ("1001", "1141", "1151") for prefix in ("D1", "D2"))


def handler(url):
    path = urlsplit(url).path
    if path.endswith(".js"):
        return Response(js())
    q = parse_qs(urlsplit(url).query)
    division = "day" if "/day/" in path else "night"
    page = html(q["sem"][0], division, q["clsno"][0])
    if division == "night":
        page = page.replace("course_detail(1)", "course_detail(2)")
    return Response(page)


def run_fake(store, path, handle=handler, budget=100):
    clock = Clock()
    session = Session(handle, clock)
    options = settings({"AUTO_COLLECT_MAX_REQUESTS": str(budget),
                        "AUTO_COLLECT_INTERVAL_SECONDS": "0"})
    transport = StrictTransport(budget, interval=0, client=session, clock=clock.now, sleep=clock.sleep)
    return run(store.db_path, path, options, confirmed=True, transport=transport), session


def events(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_config_cron_interval_and_budget():
    opts = settings({})
    assert (opts["cron"], opts["timezone"], opts["interval_seconds"], opts["max_requests"]) == (
        "0 3 * * 2", "Asia/Taipei", 2, 1000)
    assert opts["legacy_per_semester_limit"] == 600 and opts["per_semester_limit"] is None
    assert settings({"AUTO_COLLECT_INTERVAL_SECONDS": "0"})["interval_seconds"] == 0
    for value in ("-1", "nan", "inf", "abc"):
        with pytest.raises(ValueError):
            settings({"AUTO_COLLECT_INTERVAL_SECONDS": value})
    for value in ("0", "-1", "1.5", "nan"):
        with pytest.raises(ValueError):
            settings({"AUTO_COLLECT_MAX_REQUESTS": value})
    for value in ("0 3 * *", "60 3 * * 2", "0 3 * * 2;touch", "0 3 * * */0",
                  "*/100 3 * * 2", "0 3 */32 * 2", "0 3 5/2 * 2",
                  "0 3 1-3/4 * 2", "0 3 * * 2,,3"):
        with pytest.raises(ValueError):
            settings({"AUTO_COLLECT_CRON": value})


def test_candidate_selection_incomplete_max_and_validation():
    text = js() + '\ng_Clsno["D1_1161"] = [];'
    terms, latest, history, _ = candidates(text)
    assert latest == "1161" and terms == ["1001", "1141", "1151", "1161"]
    assert history == ["1001", "1141", "1151"]
    # Additional divisions present in the real school class-list JS are
    # validated but cannot move the supported day/night latest candidate.
    with_other_divisions = text + '\ng_Clsno["D3_1162"] = [["D31","其他班"]];\n' + \
        'g_Clsno["D4_1162"] = [];'
    assert candidates(with_other_divisions)[1:3] == ("1161", history)
    with pytest.raises(ValueError, match="duplicate"):
        candidates(text + '\ng_Clsno["D1_1161"] = [];')
    with pytest.raises(ValueError):
        candidates('g_Clsno["D1_1151"] = not_json;')


def test_candidates_ignore_comments_and_reject_ambiguous_statements():
    fake = 'g_Clsno["D1_9992"] = [];'
    text = 'var g_Clsno = {};\n' + js() + '\n// ' + fake + '\n/*\n' + fake + '\n*/'
    assert candidates(text)[1] == "1151"
    for extra in (f'var x = \'{fake}\';', f'`{fake}`;', f'if (true) {fake}',
                  fake + ' ' + fake, '/* unterminated', 'var g_Clsno = {};'):
        with pytest.raises(ValueError):
            candidates(js() + "\n" + extra)
    with pytest.raises(ValueError, match="duplicate"):
        candidates(js() + '\ng_Clsno["D1_1151"] = [];')


def test_zero_data_collect_publish_skip_and_api(tmp_path, monkeypatch):
    store = new_store(tmp_path / "empty.db")
    monkeypatch.setattr(course_service, "_default_service", course_service.CourseCacheService(store))
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", None)
    result, session = run_fake(store, tmp_path / "first.jsonl")
    assert result["status"] == "succeeded", result
    assert result["latest_candidate"] == "1151"
    assert [e["semester"] for e in result["entries"]] == ["1001", "1141"]
    assert all(e["status"] == "published" for e in result["entries"])
    assert all(call[1] == 0 for call in session.calls)
    assert store.list_snapshots("1151")["snapshots"] == []
    discovery = events(tmp_path / "first.jsonl")[1]
    assert discovery["latest_status"] == "discovered_not_collected"
    entry = result["entries"][0]
    assert json.loads(store.get_job(entry["job_id"])["report"])["auto_collection"] == {
        "source_identity": "unverified", "source_consistency": "passed"}
    client = app.test_client()
    for endpoint in ("/api/courses?semester=1001", "/api/status?semester=1001",
                     "/api/publication?semester=1001"):
        body = client.get(endpoint).json
        assert body["provenance"] == {"source_identity": "unverified", "source_consistency": "passed",
                                      "job_id": entry["job_id"], "snapshot_id": entry["snapshot_id"]}
    summary = client.get("/api/history/summary").json
    assert summary["semesters"][0]["provenance"]["source_consistency"] == "passed"
    result2, session2 = run_fake(store, tmp_path / "second.jsonl")
    assert len(session2.calls) == 1
    assert all(e["status"] == "skipped" and e["source_consistency"] == "not_checked"
               for e in result2["entries"])
    assert len(store.verified_snapshots("1001")) == 1


def test_legacy_job_is_not_credited(tmp_path, monkeypatch):
    store = new_store(tmp_path / "old.db")
    seed(store, "1141", "A", 1)
    monkeypatch.setattr(course_service, "_default_service", course_service.CourseCacheService(store))
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", None)
    client = app.test_client()
    for endpoint in ("/api/courses?semester=1141", "/api/publication?semester=1141"):
        assert client.get(endpoint).json["provenance"]["source_consistency"] == "not_checked"
    assert client.get("/api/history/summary").json["semesters"][0]["provenance"]["source_identity"] == "unknown"


def test_crawler_failure_stops_global_http_and_budget_stop(tmp_path):
    store = new_store(tmp_path / "local.db")
    def local(url):
        if "/day/" in url and "sem=1001" in url:
            return Response("bad page")
        return handler(url)
    result, session = run_fake(store, tmp_path / "local.jsonl", local)
    assert [(e["semester"], e["status"]) for e in result["entries"]] == [
        ("1001", "failed")], result
    assert result["stop_reason"] == "CrawlerError"
    assert not any("sem=1141" in call[0] for call in session.calls)
    for response, expected in ((Response(status=403), "http_error"), (Response("CAPTCHA"), "source_error")):
        target = new_store(tmp_path / (expected + ".db"))
        result, session = run_fake(target, tmp_path / (expected + ".jsonl"), lambda _: response)
        assert result["stop_reason"] == expected and len(session.calls) == 1
        assert result["entries"] == []
    target = new_store(tmp_path / "budget.db")
    result, session = run_fake(target, tmp_path / "budget.jsonl", budget=2)
    assert result["stop_reason"] == "budget_exhausted" and len(session.calls) == 2
    assert target.list_snapshots("1141")["snapshots"] == []


def test_empty_division_continues(tmp_path, monkeypatch):
    store = new_store(tmp_path / "empty-division.db")
    original = course_service.CourseCacheService._run_update
    # Simulate the service's explicit, locally empty outcome without network.
    def empty_first(service, job, sem):
        if sem == "1001":
            service._store.finish_job(job, [], {}, course_service.now(),
                                      error="day: no validated rows")
        else:
            original(service, job, sem)
    monkeypatch.setattr(course_service.CourseCacheService, "_run_update", empty_first)
    result, _ = run_fake(store, tmp_path / "empty-division.jsonl")
    assert [(e["semester"], e["status"]) for e in result["entries"]] == [
        ("1001", "failed"), ("1141", "published")]
    assert result["entries"][0]["failure_code"] == "empty_division"


def test_ambiguous_publication_stops_round(tmp_path, monkeypatch):
    store = new_store(tmp_path / "ambiguous.db")
    def refuse(*args, **kwargs):
        raise ValueError("all candidates are ambiguous; publication refused")
    monkeypatch.setattr("backend.auto_collect.AutoStore.publish", refuse)
    result, session = run_fake(store, tmp_path / "ambiguous.jsonl")
    assert result["stop_reason"] == "all_candidates_ambiguous"
    assert len(result["entries"]) == 1
    assert not any("sem=1141" in call[0] for call in session.calls)


def test_existing_snapshot_never_overwritten_or_published(tmp_path):
    store = new_store(tmp_path / "old.db")
    seed(store, "1001", "A", 1)
    result, _ = run_fake(store, tmp_path / "round.jsonl")
    assert result["entries"][0]["status"] == "skipped"
    assert len(store.verified_snapshots("1001")) == 1
    with pytest.raises(FileExistsError):
        run_fake(store, tmp_path / "round.jsonl")


def test_discovery_change_and_http_redirect_stop(tmp_path):
    store = new_store(tmp_path / "change.db")
    calls = 0
    def changing(url):
        nonlocal calls
        if urlsplit(url).path.endswith(".js"):
            calls += 1
            return Response(js() if calls == 1 else js() + '\ng_Clsno["D1_1161"] = [];')
        return handler(url)
    result, session = run_fake(store, tmp_path / "change.jsonl", changing)
    assert result["stop_reason"] == "discovery_changed"
    assert len(session.calls) == 2
    assert store.list_semesters() == []
    other = new_store(tmp_path / "redirect.db")
    result, session = run_fake(other, tmp_path / "redirect.jsonl",
                               lambda _: Response(status=302, headers={"Location": "https://example.com"}))
    assert result["stop_reason"] == "http_error" and len(session.calls) == 1


def test_lock_and_database_errors_stop_before_discovery(tmp_path, monkeypatch):
    store = new_store(tmp_path / "lock.db")
    def busy(_):
        raise RuntimeError("busy")
    with monkeypatch.context() as patch:
        patch.setattr("backend.auto_collect.CollectorLock.acquire", busy)
        result, session = run_fake(store, tmp_path / "lock.jsonl")
        assert result["status"] == "failed" and session.calls == []
    def bad_db(_):
        raise ValueError("bad database")
    with monkeypatch.context() as patch:
        patch.setattr("backend.auto_collect.validate_auto_target", bad_db)
        result, session = run_fake(store, tmp_path / "bad-db.jsonl")
        assert result["status"] == "failed" and session.calls == []


def test_limiter_obeys_custom_interval():
    clock = Clock()
    session = Session(handler, clock)
    transport = StrictTransport(2, client=session, clock=clock.now, sleep=clock.sleep, interval=0.5)
    transport.get(config.clsno_list_url())
    transport.get(config.clsno_list_url())
    assert [call[1] for call in session.calls] == [0, 0.5]
    for invalid in (-1, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            StrictTransport(1, interval=invalid)


def test_unpublished_existing_success_is_not_automatically_published(tmp_path):
    from tests.backend.cache_helpers import stage
    store = new_store(tmp_path / "staged.db")
    stage(store, "1001")
    result, _ = run_fake(store, tmp_path / "staged.jsonl")
    assert result["entries"][0]["status"] == "skipped"
    assert store.list_snapshots("1001")["published"] is None


def test_cli_init_refuses_existing_and_marker_tracks_inode(tmp_path, monkeypatch, capsys):
    import sys
    # The CLI normally restricts targets to the repository.
    monkeypatch.setattr("scripts.auto_collect.ROOT", tmp_path)
    path = tmp_path / "data" / "auto_collection" / "isolated.db"
    monkeypatch.setattr(sys, "argv", ["auto_collect", "init", "--database", str(path)])
    assert cli_main() == 0
    check_marker(path)
    assert cli_main() == 1
    marker_path = path.with_name("isolated.db.auto-collect.json")
    marker = json.loads(marker_path.read_text())
    marker["inode"] += 1
    marker_path.write_text(json.dumps(marker))
    with pytest.raises(ValueError):
        check_marker(path)
    capsys.readouterr()


def test_marker_rechecked_after_preflight_before_db_connection(tmp_path, monkeypatch):
    import backend.auto_collect as auto
    store = new_store(tmp_path / "replace.db")
    original = auto.validate_auto_target
    count = 0
    def replace_after_preflight(path):
        nonlocal count
        target = original(path)
        count += 1
        if count == 1:
            marker = auto.marker_path(target)
            marker.write_text('{"format": 1, "device": -1, "inode": -1}')
        return target
    monkeypatch.setattr(auto, "validate_auto_target", replace_after_preflight)
    result, session = run_fake(store, tmp_path / "replace.jsonl")
    assert result["status"] == "failed" and session.calls == []


@pytest.mark.parametrize("replacement", ["marker", "database"])
def test_replacement_during_discovery_stops_before_another_request(tmp_path, replacement):
    from backend.auto_collect import marker_path
    store = new_store(tmp_path / "during-discovery.db")
    from pathlib import Path
    path = Path(store.db_path)
    def replace(url):
        if urlsplit(url).path.endswith(".js"):
            if replacement == "marker":
                marker_path(path).write_text("{}")
            else:
                path.rename(path.with_name("original.db"))
                path.write_bytes(b"replacement")
        return handler(url)
    result, session = run_fake(store, tmp_path / "during-discovery.jsonl", replace)
    assert result["status"] == "failed"
    assert len(session.calls) == 1


@pytest.mark.parametrize("kind", ["db_symlink", "db_hardlink", "marker_symlink",
                                 "marker_hardlink", "directory_symlink"])
def test_isolation_links_rejected_before_http(tmp_path, kind):
    from backend.auto_collect import marker_path
    store = new_store(tmp_path / "links.db")
    path = store.db_path
    from pathlib import Path
    path = Path(path)
    marker = marker_path(path)
    if kind == "db_symlink":
        moved = path.with_name("moved.db")
        path.rename(moved)
        path.symlink_to(moved)
    elif kind == "db_hardlink":
        os.link(path, path.with_name("hard.db"))
    elif kind == "marker_symlink":
        moved = marker.with_name("moved-marker")
        marker.rename(moved)
        marker.symlink_to(moved)
    elif kind == "marker_hardlink":
        os.link(marker, marker.with_name("hard-marker"))
    else:
        directory = path.parent
        moved = directory.with_name("moved-directory")
        directory.rename(moved)
        directory.symlink_to(moved, target_is_directory=True)
    result, session = run_fake(store, tmp_path / (kind + ".jsonl"))
    assert result["status"] == "failed" and session.calls == []


@pytest.mark.parametrize("relative", ["courses.db", "history_courses.db", "course_cache.db",
                                      "demo_release/demo-20261210-b/course_cache.db"])
def test_protected_dbs_and_links_never_collect(tmp_path, monkeypatch, relative):
    from backend.auto_collect import validate_auto_target
    from scripts.auto_collect import auto_database
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr("scripts.auto_collect.ROOT", tmp_path)
    protected = tmp_path / "data" / relative
    protected.parent.mkdir(parents=True, exist_ok=True)
    protected.write_bytes(b"synthetic protected data")
    directory = tmp_path / "data" / "auto_collection"
    directory.mkdir(parents=True, exist_ok=True)
    hard = directory / "hard.db"
    os.link(protected, hard)
    symlink = directory / "symbolic.db"
    symlink.symlink_to(protected)
    with pytest.raises(ValueError):
        auto_database(str(protected))
    with pytest.raises(ValueError):
        auto_database(str(symlink))
    with pytest.raises(ValueError):
        validate_auto_target(protected)
    with pytest.raises(ValueError):
        validate_auto_target(symlink)
    with pytest.raises(ValueError):
        validate_auto_target(hard)
    clock = Clock()
    session = Session(handler, clock)
    transport = StrictTransport(10, client=session, clock=clock.now, sleep=clock.sleep)
    result = run(str(hard), tmp_path / "blocked.jsonl", settings({"AUTO_COLLECT_MAX_REQUESTS": "10"}),
                 confirmed=True, transport=transport)
    assert result["status"] == "failed"
    assert session.calls == []
    assert protected.read_bytes() == b"synthetic protected data"

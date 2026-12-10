"""Offline scheduling tests; every response and clock is synthetic."""
import json
import sqlite3

import pytest
import requests
from urllib3.exceptions import ReadTimeoutError

from backend import batch_collect, cache_admin
from tests.backend.cache_helpers import new_store, observation, stage
from tests.backend.test_batch_collect import Clock, Response, Session, source


def scheduler(tmp_path, monkeypatch, outcomes, *, semesters=("1141", "1142", "1151"),
              per=20, total=100):
    store = new_store(tmp_path / "test.db")
    clock = Clock()

    def handler(url):
        if url.endswith(".js"):
            return source(url)
        from urllib.parse import parse_qs, urlsplit
        sem = parse_qs(urlsplit(url).query)["sem"][0]
        return outcomes.get(sem, source)(url)

    session = Session(handler, clock)
    real_transport = batch_collect.StrictTransport
    monkeypatch.setattr(batch_collect, "StrictTransport", lambda budget:
                        real_transport(budget, client=session, clock=clock.now, sleep=clock.sleep))
    sleeps = []
    def sleep(seconds):
        sleeps.append(seconds)
        clock.sleep(seconds)
    result = batch_collect.schedule(store.db_path, semesters, per, total, tmp_path,
                                    confirmed=True, accept_source_identity_limitations=True, sleep=sleep)
    return result, session, sleeps, store


def timeout(_url):
    return requests.ReadTimeout("synthetic read timeout")


def test_single_timeout_continues_after_cooldown(tmp_path, monkeypatch):
    result, session, sleeps, store = scheduler(tmp_path, monkeypatch, {"1141": timeout})
    assert [e["status"] for e in result["semesters"]] == ["failed", "succeeded", "succeeded"]
    assert result["semesters"][0]["failure_code"] == "read_timeout"
    assert sleeps == [60.0, 2.0]
    assert session.calls[2][1] - session.calls[1][1] >= 60
    assert result["total_requests"] == len(session.calls) == 10
    assert store.get_job(result["semesters"][0]["job_id"])["status"] == "failed"
    assert not store.list_snapshots("1141")["snapshots"]
    assert store.list_snapshots("1142")["published"] is None
    assert json.loads((tmp_path / "batch-1141.json").read_text())["semesters"][0]["failure_code"] == "read_timeout"


def test_two_consecutive_timeouts_stop(tmp_path, monkeypatch):
    result, session, sleeps, _ = scheduler(tmp_path, monkeypatch, {"1141": timeout, "1142": timeout})
    assert result["stop_reason"] == "consecutive_read_timeouts"
    assert [e["status"] for e in result["semesters"]] == ["failed", "failed"]
    assert result["not_started"] == 1 and sleeps == [60.0]
    assert len(session.calls) == 4 and not (tmp_path / "batch-1151.json").exists()


def test_success_resets_timeout_streak(tmp_path, monkeypatch):
    result, _, sleeps, _ = scheduler(tmp_path, monkeypatch, {"1141": timeout, "1151": timeout})
    assert [e["status"] for e in result["semesters"]] == ["failed", "succeeded", "failed"]
    assert result["stop_reason"] is None
    assert sleeps == [60.0, 2.0]


@pytest.mark.parametrize("status", [403, 429])
def test_http_error_stops_immediately(tmp_path, monkeypatch, status):
    result, session, sleeps, _ = scheduler(tmp_path, monkeypatch, {"1141": lambda _: Response(status=status)})
    assert result["stop_reason"] == "http_error"
    assert len(session.calls) == 2 and sleeps == []
    assert result["not_started"] == 2


@pytest.mark.parametrize("outcome", [
    lambda _: Response("CAPTCHA"),
    lambda _: requests.ConnectTimeout("connect timeout"),
    lambda _: requests.ConnectionError("Read timed out but type is unknown"),
    lambda _: Response("<html>not a course list</html>"),
])
def test_non_read_timeout_errors_stop(tmp_path, monkeypatch, outcome):
    result, session, sleeps, _ = scheduler(tmp_path, monkeypatch, {"1141": outcome})
    assert result["failed"] == 1 and result["not_started"] == 2
    assert result["stop_reason"] != "read_timeout"
    assert len(session.calls) == 2 and not sleeps


def test_wrapped_stream_read_timeout_is_identified():
    class StreamingResponse(Response):
        def iter_content(self, chunk_size):
            raise requests.ConnectionError(ReadTimeoutError(None, None, "synthetic"))
            yield b""
    clock = Clock()
    session = Session(lambda _: StreamingResponse(), clock)
    transport = batch_collect.StrictTransport(1, client=session, clock=clock.now, sleep=clock.sleep)
    with pytest.raises(batch_collect.BatchError) as exc:
        transport.get("https://aisap.nutc.edu.tw/public/clsno_list.js")
    assert exc.value.code == "read_timeout" and len(session.calls) == 1


@pytest.mark.parametrize("per,total,expected", [(2, 100, 2), (20, 5, 5), (20, 4, 4)])
def test_request_budgets_cannot_be_exceeded(tmp_path, monkeypatch, per, total, expected):
    result, session, _, _ = scheduler(tmp_path, monkeypatch, {}, per=per, total=total)
    assert result["total_requests"] == len(session.calls) == expected
    assert result["total_requests"] <= total
    assert all(entry["http_requests"] <= per for entry in result["semesters"])
    assert result["stop_reason"] == "budget_exhausted"


def test_existing_report_is_not_overwritten(tmp_path, monkeypatch):
    report = tmp_path / "batch-1141.json"
    report.write_text("existing")
    result, session, _, _ = scheduler(tmp_path, monkeypatch, {})
    assert result["stop_reason"].startswith("report_or_execution_error")
    assert report.read_text() == "existing" and not session.calls


def test_report_write_error_stops_and_retains_request_count(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_collect.json, "dump",
                        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("report write failed")))
    result, session, sleeps, _ = scheduler(tmp_path, monkeypatch, {})
    assert result["stop_reason"].startswith("report_or_execution_error")
    assert result["total_requests"] == len(session.calls) == 4
    assert result["not_started"] == 2 and not sleeps
    assert not (tmp_path / "batch-1142.json").exists()


def test_existing_snapshot_is_skipped_without_mutating_database(tmp_path, monkeypatch):
    store = new_store(tmp_path / "existing.db")
    snapshot = stage(store, "1141")
    before = (tmp_path / "existing.db").read_bytes()
    monkeypatch.setattr(batch_collect.NoRedirectSession, "get", lambda *_a, **_k: pytest.fail("network request"))
    result = batch_collect.schedule(store.db_path, ["1141"], 20, 20, tmp_path, confirmed=True,
                                    accept_source_identity_limitations=True, sleep=lambda _: None)
    assert result["semesters"][0]["status"] == "skipped"
    assert result["semesters"][0]["snapshot_id"] == snapshot and result["total_requests"] == 0
    assert (tmp_path / "existing.db").read_bytes() == before
    assert store.list_snapshots("1141")["published"] is None


def test_storage_failure_cannot_be_skipped_as_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_collect.BatchStore, "finish_job",
                        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("synthetic disk error")))
    result, session, sleeps, store = scheduler(tmp_path, monkeypatch, {"1141": timeout})
    assert result["semesters"][0]["failure_code"] == "storage_error"
    assert result["not_started"] == 2 and not sleeps
    assert len(session.calls) == 2 and store.running_jobs()


def test_job_statistics_failure_stops_even_after_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_collect.BatchStore, "job_observation_statistics",
                        lambda *_: (_ for _ in ()).throw(OSError("synthetic disk error")))
    result, session, sleeps, _ = scheduler(tmp_path, monkeypatch, {"1141": timeout})
    assert result["semesters"][0]["failure_code"] == "storage_error"
    assert result["not_started"] == 2 and len(session.calls) == 2 and not sleeps


def test_existing_failed_jobs_and_snapshot_are_preserved(tmp_path, monkeypatch):
    store = new_store(tmp_path / "existing.db")
    snapshot = stage(store, "1141")
    for sem in ("1131", "1122"):
        job = store.start_job(sem, "start")
        store.finish_job(job, [observation(sem)] if sem == "1131" else [], {}, "finish", error="old timeout")
    with sqlite3.connect(store.db_path) as conn:
        before_jobs = conn.execute("SELECT * FROM cache_jobs ORDER BY id").fetchall()
        before_observations = conn.execute("SELECT * FROM cache_observations ORDER BY job_id,observation_id").fetchall()
    before_snapshot = store.inspect_snapshot("1141", snapshot)
    clock = Clock()
    session = Session(source, clock)
    transport = batch_collect.StrictTransport
    monkeypatch.setattr(batch_collect, "StrictTransport", lambda budget:
                        transport(budget, client=session, clock=clock.now, sleep=clock.sleep))
    result = batch_collect.schedule(store.db_path, ["1142"], 20, 20, tmp_path, confirmed=True,
                                    accept_source_identity_limitations=True, sleep=clock.sleep)
    assert result["overall_result"] == "succeeded"
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT * FROM cache_jobs WHERE id <= 3 ORDER BY id").fetchall() == before_jobs
        assert conn.execute("SELECT * FROM cache_observations WHERE job_id <= 3 ORDER BY job_id,observation_id").fetchall() == before_observations
        assert conn.execute("SELECT count(*) FROM cache_publications").fetchone()[0] == 0
    assert store.inspect_snapshot("1141", snapshot) == before_snapshot


def test_unknown_execution_failure_stops_without_claiming_request_count(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_collect, "execute", lambda *_a, **_kw:
                        (_ for _ in ()).throw(OSError("unknown execution state")))
    result = batch_collect.schedule("db", ["1141", "1142"], 20, 40, tmp_path, confirmed=True,
                                    accept_source_identity_limitations=True)
    assert result["unknown_semester"] == "1141" and result["not_started"] == 1
    assert result["total_requests"] is None and result["remaining_budget"] is None
    assert result["stop_reason"].startswith("report_or_execution_error")
    assert not (tmp_path / "batch-1142.json").exists()


def test_requires_both_confirmations_and_caps(tmp_path):
    for confirmed, accepted in [(False, False), (True, False), (False, True)]:
        with pytest.raises(ValueError):
            batch_collect.schedule("db", ["1121"], 600, 600, tmp_path,
                                   confirmed=confirmed, accept_source_identity_limitations=accepted)
    with pytest.raises(ValueError):
        batch_collect.schedule("db", ["1121"], 601, 600, tmp_path, confirmed=True,
                               accept_source_identity_limitations=True)
    assert not list(tmp_path.iterdir())


def test_cli_requires_both_confirmations(monkeypatch):
    import sys
    monkeypatch.setattr(sys, "argv", ["cache_admin", "--database", "db", "batch-schedule",
                                     "--semesters", "1121", "--max-requests-per-semester", "600",
                                     "--max-total-requests", "600", "--report-dir", "reports",
                                     "--confirm-school-requests"])
    with pytest.raises(SystemExit) as exc:
        cache_admin.main()
    assert exc.value.code == 2


def test_cli_wires_schedule_options(monkeypatch, capsys):
    import sys
    calls = []
    monkeypatch.setattr(batch_collect, "schedule",
                        lambda *args, **kwargs: calls.append((args, kwargs)) or {"overall_result": "succeeded"})
    monkeypatch.setattr(sys, "argv", ["cache_admin", "--database", "db", "batch-schedule",
                                     "--semesters", "1121", "1112", "--max-requests-per-semester", "600",
                                     "--max-total-requests", "1200", "--report-dir", "reports",
                                     "--confirm-school-requests", "--accept-source-identity-limitations"])
    assert cache_admin.main() == 0
    assert calls == [(("db", ["1121", "1112"], 600, 1200, "reports"),
                      {"confirmed": True, "accept_source_identity_limitations": True})]
    assert json.loads(capsys.readouterr().out)["overall_result"] == "succeeded"

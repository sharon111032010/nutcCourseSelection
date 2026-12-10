"""Batch collection tests with synthetic source evidence and no real network."""
import json
import os
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest
import requests
from bs4 import BeautifulSoup

from backend import cache_admin, config
from backend.batch_collect import (BatchError, BatchStore, CollectorLock, MAX_BODY, NoRedirectSession,
                                   StrictTransport, execute, plan, validate_target, validate_url)
from backend.services.course_service import CourseCacheService
from tests.backend.cache_helpers import new_store, stage


class Clock:
    def __init__(self):
        self.value = 0
    def now(self):
        return self.value
    def sleep(self, seconds):
        self.value += seconds


class Response:
    def __init__(self, body="", status=200, headers=None):
        self.body = body if isinstance(body, bytes) else body.encode()
        self.status_code, self.headers = status, headers or {}
        self.closed = False
    def __enter__(self):
        return self
    def __exit__(self, *_):
        self.closed = True
    def iter_content(self, chunk_size):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]


class Session:
    def __init__(self, handler, clock):
        self.handler, self.clock, self.calls = handler, clock, []
        self.closed = False
    def get(self, url, **kwargs):
        self.calls.append((url, self.clock.now(), kwargs))
        response = self.handler(url)
        if isinstance(response, BaseException):
            raise response
        return response
    def close(self):
        self.closed = True


class SyntheticEvidence:
    """Test-only invented evidence. It is not a claim about the real website."""
    def require_ready(self):
        pass
    def validate_assignment(self, text, sem, division, classes):
        assert classes
    def validate_page(self, html, sem, division, clsno):
        marker = BeautifulSoup(html, "html.parser").select_one("#fixture-evidence")
        if not marker or (marker.get("data-sem"), marker.get("data-division"), marker.get("data-class")) != (
                sem, division, clsno):
            raise CrawlerErrorForFixture("fixture result context does not match")


class CrawlerErrorForFixture(ValueError):
    pass


HEADINGS = ["序", "課程代碼", "開課班級", "課程", "組別", "上課時間/教室", "修別",
            "時數 / 學分", "選課人數", "上課教師", "人數限制", "開放外系", "執行"]


def html(sem, division, clsno, *, total=1, next_href="", evidence_sem=None):
    cells = ["1", f"{sem}{division}", "測試班", "課程", "---", "", "選", "2 / 2",
             "3", "教師", "10 ~ 50", "是", '<a onclick="course_detail(1)">詳細</a>']
    return (f'<div id="fixture-evidence" data-sem="{evidence_sem or sem}" '
            f'data-division="{division}" data-class="{clsno}"></div>'
            f'<select id="sem"><option value="{sem}">學期</option></select>'
            f'<script>course_details.aspx?sem={sem}</script>'
            f'<div class="list_info">共有 {total} 門課程</div>'
            '<table class="grid_view"><tr>' + "".join(f"<th>{x}</th>" for x in HEADINGS) +
            "</tr><tr>" + "".join(f"<td>{x}</td>" for x in cells) +
            f'</tr></table><div class="page">{next_href}</div>')


def source(url):
    path = urlsplit(url).path
    if path.endswith(".js"):
        return Response("\n".join(f'g_Clsno[\'{prefix}_{sem}\'] = [["{prefix}1","班級"]];'
                                  for sem in ("1141", "1142", "1151") for prefix in ("D1", "D2")))
    q = parse_qs(urlsplit(url).query)
    division = "day" if "/day/" in path else "night"
    return Response(html(q["sem"][0], division, q["clsno"][0]))


def setup_transport(handler=source, budget=100):
    clock = Clock()
    session = Session(handler, clock)
    return StrictTransport(budget, client=session, clock=clock.now, sleep=clock.sleep), session


def run_batch(store, semesters=("1141", "1142"), handler=source, budget=100):
    transport, session = setup_transport(handler, budget)
    result = execute(store.db_path, semesters, budget, confirmed=True,
                     transport=transport, evidence=SyntheticEvidence())
    return result, session


def test_preflight_no_io(monkeypatch, capsys):
    monkeypatch.setattr("builtins.open", lambda *_a, **_k: pytest.fail("file opened"))
    monkeypatch.setattr("sqlite3.connect", lambda *_a, **_k: pytest.fail("database opened"))
    monkeypatch.setattr(requests, "Session", lambda: pytest.fail("session created"))
    monkeypatch.setattr("backend.batch_collect.NoRedirectSession", lambda: pytest.fail("session created"))
    monkeypatch.setattr(CollectorLock, "acquire", lambda *_: pytest.fail("lock acquired"))
    monkeypatch.setattr(sys, "argv", ["cache_admin", "--database", "missing.db", "batch-preflight",
                                     "--semesters", "1141", "1142", "--max-requests", "100"])
    assert cache_admin.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert result["semesters"] == ["1141", "1142"]
    assert result["source_status"] == "not_verified"
    assert result["database_status"] == "not_checked"


@pytest.mark.parametrize("extra", [
    ["--semesters", "1142"], ["--max-requests", "20"], ["--database", "other.db"],
])
def test_cli_rejects_repeated_batch_options(monkeypatch, extra):
    monkeypatch.setattr(sys, "argv", ["cache_admin", "--database", "db", "batch-preflight",
                                     "--semesters", "1141", "--max-requests", "10"] + extra)
    with pytest.raises(SystemExit) as exc:
        cache_admin.main()
    assert exc.value.code == 2


def test_cli_execute_requires_all_authorization(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["cache_admin", "--database", "db", "batch-execute",
                                     "--semesters", "1141", "--max-requests", "10"])
    with pytest.raises(SystemExit) as exc:
        cache_admin.main()
    assert exc.value.code == 2


@pytest.mark.parametrize("semesters,budget", [
    ([], 1), (["1141", "1141"], 1), (["1143"], 1), (["1141"], 0),
    (["1141"], -1), (["1141"], True),
])
def test_bad_preflight_inputs(semesters, budget):
    with pytest.raises(ValueError):
        plan(semesters, budget, "db")


def test_execute_requires_confirmation_and_source_evidence(tmp_path):
    store = new_store(tmp_path / "batch.db")
    transport, session = setup_transport()
    with pytest.raises(ValueError, match="confirmation"):
        execute(store.db_path, ["1141"], 100, transport=transport)
    with pytest.raises(ValueError, match="confirmation"):
        execute(store.db_path, ["1141"], 100, transport=transport,
                accept_source_identity_limitations=True)
    result = execute(store.db_path, ["1141", "1142"], 100, confirmed=True, transport=transport)
    assert [e["status"] for e in result["semesters"]] == ["failed", "not_started"]
    assert result["semesters"][0]["failure_code"] == "pending_source_verification"
    assert result["source_identity"] == "unverified"
    assert result["source_consistency"] == "not_checked"
    assert store.running_jobs() == [] and store.list_snapshots("1141")["snapshots"] == []
    assert session.calls == []


def test_two_semesters_order_shared_limiter_and_no_publish(tmp_path):
    store = new_store(tmp_path / "batch.db")
    result, session = run_batch(store)
    assert [e["status"] for e in result["semesters"]] == ["succeeded", "succeeded"]
    assert result["total_requests"] == 8 and result["remaining_budget"] == 92
    assert [c[1] for c in session.calls] == list(range(0, 16, 2))
    assert all(c[2] == {"timeout": (5, 15), "allow_redirects": False, "stream": True}
               for c in session.calls)
    for entry in result["semesters"]:
        assert entry["http_requests"] == 4
        assert (entry["class_count"], entry["verified_classes"], entry["page_count"]) == (2, 2, 2)
        assert entry["observations"] == 2
        assert entry["selectable"] + entry["ambiguous"] == 2
        assert store.list_snapshots(entry["semester"])["published"] is None
    assert session.closed


def test_budget_exhaustion_stops_and_keeps_previous_snapshot(tmp_path):
    store = new_store(tmp_path / "batch.db")
    result, session = run_batch(store, ("1141", "1142", "1151"), budget=5)
    assert [e["status"] for e in result["semesters"]] == ["succeeded", "failed", "not_started"]
    assert len(session.calls) == 5 and result["remaining_budget"] == 0
    assert result["semesters"][1]["failure_code"] == "budget_exhausted"
    assert len(store.verified_snapshots("1141")) == 1
    assert store.list_snapshots("1142")["snapshots"] == []
    assert store.running_jobs() == []


@pytest.mark.parametrize("outcome", [
    Response(status=403), Response(status=429), Response(status=302),
    requests.Timeout("timeout"), requests.exceptions.SSLError("TLS"),
    Response(b"x" * (MAX_BODY + 1)), Response("CAPTCHA"),
    Response("請輸入驗證碼"), Response("access denied"),
    Response("ok", headers={"Content-Encoding": "gzip"}),
])
def test_http_failures_stop_without_retry(tmp_path, outcome):
    store = new_store(tmp_path / "batch.db")
    result, session = run_batch(store, handler=lambda _: outcome)
    assert len(session.calls) == 1
    assert [e["status"] for e in result["semesters"]] == ["failed", "not_started"]
    assert not store.running_jobs()
    assert not store.list_snapshots("1141")["snapshots"]


def test_stream_size_limit_and_misleading_length():
    transport, session = setup_transport(
        lambda _: Response(b"x" * (MAX_BODY + 1), headers={"Content-Length": "1"}))
    with pytest.raises(BatchError, match="4 MiB") as exc:
        transport.get(config.clsno_list_url())
    assert exc.value.code == "response_too_large"
    assert len(session.calls) == 1


def test_real_session_configuration_without_network(monkeypatch):
    class ConfigurableSession(Session):
        def __init__(self):
            super().__init__(source, Clock())
            self.headers = {}
            self.trust_env = True
            self.adapters = {}
        def mount(self, prefix, adapter):
            self.adapters[prefix] = adapter
    session = ConfigurableSession()
    monkeypatch.setattr("backend.batch_collect.NoRedirectSession", lambda: session)
    clock = Clock()
    transport = StrictTransport(1, clock=clock.now, sleep=clock.sleep)
    transport.get(config.clsno_list_url())
    assert session.trust_env is False
    assert session.headers["Accept-Encoding"] == "identity"
    assert session.headers["User-Agent"] == "nutcCourseSelection-batch/1.0"
    assert session.adapters["https://"].max_retries.total == 0
    transport.close()


def test_redirect_body_is_not_preloaded():
    class Raw:
        _original_response = None
        def __init__(self):
            self.reads = 0
            self.closed = False
        def read(self, *_args, **_kwargs):
            self.reads += 1
            raise AssertionError("redirect body must not be read")
        def close(self):
            self.closed = True
        def release_conn(self):
            pass
    class Adapter(requests.adapters.BaseAdapter):
        def __init__(self):
            self.raw = Raw()
            self.calls = 0
        def send(self, request, **_kwargs):
            self.calls += 1
            response = requests.Response()
            response.status_code = 302
            response.headers["Location"] = "https://evil.example/"
            response.raw = self.raw
            response.request = request
            response.url = request.url
            return response
        def close(self):
            pass
    session = NoRedirectSession()
    session.trust_env = False
    adapter = Adapter()
    session.mount("https://", adapter)
    clock = Clock()
    transport = StrictTransport(1, client=session, clock=clock.now, sleep=clock.sleep)
    with pytest.raises(BatchError, match="HTTP 302"):
        transport.get(config.clsno_list_url())
    assert adapter.calls == 1
    assert adapter.raw.reads == 0 and adapter.raw.closed
    transport.close()


@pytest.mark.parametrize("url", [
    "http://aisap.nutc.edu.tw/public/clsno_list.js",
    "https://evil.example/public/clsno_list.js",
    "https://user@aisap.nutc.edu.tw/public/clsno_list.js",
    "https://aisap.nutc.edu.tw:444/public/clsno_list.js",
    "https://aisap.nutc.edu.tw/public/day/course_details.aspx?sem=1141",
    "https://aisap.nutc.edu.tw/public/clsno_list.js?x=1",
    "https://aisap.nutc.edu.tw/public/day/course_list.aspx?sem=1141&clsno=A&sem=1142",
    "https://aisap.nutc.edu.tw/public/day/course_list.aspx?sem=1141&clsno=A%26x%3D1",
    "https://aisap.nutc.edu.tw/public/day/course_list.aspx?sem=1141&clsno=A&stype=ge",
    "https://aisap.nutc.edu.tw/public/day/course_list.aspx?sem=1141&clsno=A&_p=501",
])
def test_reject_invalid_url_without_request(url):
    transport, session = setup_transport()
    with pytest.raises(BatchError, match="URL rejected"):
        transport.get(url)
    assert session.calls == [] and transport.requests == 0


def test_wrong_semester_fallback_fails(tmp_path):
    store = new_store(tmp_path / "batch.db")
    def fallback(url):
        if urlsplit(url).path.endswith(".js"):
            return source(url)
        q = parse_qs(urlsplit(url).query)
        division = "day" if "/day/" in url else "night"
        return Response(html(q["sem"][0], division, q["clsno"][0], evidence_sem="1151"))
    result, _ = run_batch(store, handler=fallback)
    assert result["failed"] == 1 and result["not_started"] == 1
    assert "context does not match" in result["semesters"][0]["reason"]


@pytest.mark.parametrize("js", [
    "", "g_Clsno['D1_1142'] = [[\"A\",\"班\"]];",
    "g_Clsno['D1_1141'] = [];",
    "g_Clsno['D1_1141'] = [[\"A\",\"班\"],[\"A\",\"班\"]];",
    "g_Clsno['D1_1141'] = [[\"A&x=1\",\"班\"]];",
    "g_Clsno['D1_1141']; g_Clsno['D1_1142'] = [[\"A\",\"班\"]];",
    "g_Clsno['D1_1141'] = [[\"A\",\"班\"]]; g_Clsno['D1_1141'] = [[\"B\",\"班\"]];",
])
def test_invalid_class_assignments_stop(tmp_path, js):
    store = new_store(tmp_path / "batch.db")
    result, session = run_batch(store, handler=lambda _: Response(js))
    assert result["failed"] == 1 and len(session.calls) == 1


@pytest.mark.parametrize("bad_page", [
    lambda s, d, c: html(s, d, c, total=2),
    lambda s, d, c: html(s, d, c).replace('class="page"', 'class="missing"'),
    lambda s, d, c: html(s, d, c).replace("課程代碼", "異常欄位"),
    lambda s, d, c: html(s, d, c, next_href='<a href="?sem=1151&amp;clsno=A&amp;_p=2">下一頁</a>'),
])
def test_invalid_pagination_and_totals_fail(tmp_path, bad_page):
    store = new_store(tmp_path / "batch.db")
    def handler(url):
        if urlsplit(url).path.endswith(".js"):
            return source(url)
        q = parse_qs(urlsplit(url).query)
        return Response(bad_page(q["sem"][0], "day", q["clsno"][0]))
    result, _ = run_batch(store, handler=handler)
    assert result["failed"] == 1
    assert store.list_snapshots("1141")["snapshots"] == []


def test_missing_second_page_stops_after_first(tmp_path):
    store = new_store(tmp_path / "batch.db")
    def handler(url):
        if urlsplit(url).path.endswith(".js"):
            return source(url)
        q = parse_qs(urlsplit(url).query)
        if "_p" in q:
            return Response(status=404)
        sem, cls = q["sem"][0], q["clsno"][0]
        link = f'<a href="?sem={sem}&amp;clsno={cls}&amp;_p=2">下一頁</a>'
        return Response(html(sem, "day", cls, total=2, next_href=link))
    result, session = run_batch(store, handler=handler)
    assert result["failed"] == 1 and len(session.calls) == 3
    assert result["semesters"][0]["observations"] == 1
    assert store.list_snapshots("1141")["snapshots"] == []


def test_failure_in_night_retains_day_observations(tmp_path):
    store = new_store(tmp_path / "batch.db")
    def handler(url):
        if "/nig/" in url:
            return Response(status=429)
        return source(url)
    result, _ = run_batch(store, handler=handler)
    first = result["semesters"][0]
    assert first["status"] == "failed" and first["failure_code"] == "http_error"
    assert first["observations"] == 1 and first["verified_classes"] == 1
    assert store.list_snapshots("1141")["snapshots"] == []


def test_skip_staged_and_published_and_reject_damage(tmp_path):
    store = new_store(tmp_path / "batch.db")
    snapshot = stage(store, "1141")
    store.publish("1141", snapshot, 0, "tester", "test", "time")
    stage(store, "1142")
    result, session = run_batch(store)
    assert result["skipped"] == 2 and not session.calls
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("DELETE FROM cache_offerings WHERE snapshot_id=?", (snapshot,))
    result, session = run_batch(store)
    assert result["failed"] == 1 and result["not_started"] == 1
    assert session.calls == []


def test_running_job_and_recovery(tmp_path):
    store = new_store(tmp_path / "batch.db")
    job = store.start_job("1141", "started")
    transport, session = setup_transport()
    result = execute(store.db_path, ["1141"], 100, confirmed=True, transport=transport,
                     evidence=SyntheticEvidence())
    assert result["semesters"][0]["failure_code"] == "running_job"
    assert session.calls == []
    store.terminate_job(job, "operator", "worker confirmed stopped", "time", True)
    result, _ = run_batch(store, ("1141",))
    assert result["succeeded"] == 1


def test_keyboard_interrupt_marks_job_and_releases_lock(tmp_path):
    store = new_store(tmp_path / "batch.db")
    result, _ = run_batch(store, handler=lambda _: KeyboardInterrupt())
    assert result["failed"] == 1
    assert not store.running_jobs()
    assert store.get_job(result["semesters"][0]["job_id"])["status"] == "failed"
    with CollectorLock():
        pass


def test_lock_covers_batch_and_background_update_across_databases(tmp_path):
    first, second = new_store(tmp_path / "first.db"), new_store(tmp_path / "second.db")
    entered, release = threading.Event(), threading.Event()
    def blocked(url):
        entered.set()
        assert release.wait(5)
        return source(url)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run_batch, first, ("1141",), blocked)
        assert entered.wait(5)
        assert CourseCacheService(second).start_update("1142") is None
        blocked_result, blocked_session = run_batch(second, ("1142",))
        assert blocked_result["semesters"][0]["failure_code"] == "CollectorBusy"
        assert blocked_session.calls == []
        release.set()
        assert future.result(timeout=5)[0]["succeeded"] == 1
    assert second.running_jobs() == []


def test_lock_held_during_background_worker(tmp_path):
    store = new_store(tmp_path / "batch.db")
    entered, release = threading.Event(), threading.Event()
    class Blocked:
        def __init__(self, sem, division):
            pass
        def crawl_observations(self):
            entered.set()
            assert release.wait(5)
            raise ValueError("synthetic failure")
    job = CourseCacheService(store, Blocked).start_update("1141")
    assert entered.wait(5)
    with pytest.raises(RuntimeError, match="host lock"):
        with CollectorLock():
            pass
    release.set()
    # Wait for the thread's lock release, not just its database commit.
    import time
    deadline = time.monotonic() + 5
    while True:
        try:
            with CollectorLock():
                break
        except RuntimeError:
            assert time.monotonic() < deadline
            time.sleep(.01)
    assert store.get_job(job)["status"] == "failed"


def test_protected_paths_and_aliases(tmp_path, monkeypatch):
    protected = tmp_path / "protected.db"
    protected.write_bytes(b"protected")
    symbolic, hard = tmp_path / "symbolic.db", tmp_path / "hard.db"
    symbolic.symlink_to(protected)
    os.link(protected, hard)
    monkeypatch.setattr("backend.batch_collect.protected_paths", lambda: [protected])
    for path in (protected, symbolic, hard):
        with pytest.raises(ValueError, match="protected"):
            validate_target(path)
    assert protected.read_bytes() == b"protected"


def test_execute_rejects_protected_db_before_any_request(tmp_path, monkeypatch):
    store = new_store(tmp_path / "protected.db")
    monkeypatch.setattr("backend.batch_collect.protected_paths", lambda: [tmp_path / "protected.db"])
    transport, session = setup_transport()
    result = execute(store.db_path, ["1141"], 100, confirmed=True, transport=transport,
                     evidence=SyntheticEvidence())
    assert "protected" in result["semesters"][0]["reason"]
    assert not session.calls and store.running_jobs() == []


def test_target_replacement_rejected_on_subsequent_connection(tmp_path):
    path = tmp_path / "batch.db"
    new_store(path)
    store = BatchStore(validate_target(path))
    path.rename(tmp_path / "original.db")
    new_store(path)
    with pytest.raises(ValueError, match="replaced"):
        store.running_jobs()


def test_all_five_protected_locations_are_listed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    from backend.batch_collect import protected_paths
    assert {p.relative_to(tmp_path).as_posix() for p in protected_paths()} == {
        "courses.db", "history_courses.db", "course_cache.db",
        "crawl_trials/1151-3YnmChAt/course_cache.db",
        "demo_trials/1151-Y0waLzkm/course_cache.db",
    }


def test_host_lock_file_existence_is_not_a_busy_signal():
    with CollectorLock():
        pass
    with CollectorLock():
        pass


def test_lock_excludes_a_different_process(tmp_path, monkeypatch):
    lock_path = tmp_path / "process.lock"
    monkeypatch.setattr("backend.collector_lock.LOCK_PATH", lock_path)
    script = (
        "import sys; from pathlib import Path; import backend.collector_lock as m\n"
        "m.LOCK_PATH = Path(sys.argv[1])\n"
        "try:\n"
        "    with m.CollectorLock(): pass\n"
        "except m.CollectorBusy:\n"
        "    sys.exit(7)\n"
    )
    with CollectorLock():
        blocked = subprocess.run([sys.executable, "-c", script, str(lock_path)], check=False)
        assert blocked.returncode == 7
    available = subprocess.run([sys.executable, "-c", script, str(lock_path)], check=False)
    assert available.returncode == 0


def consistency_page(sem, division, clsno, start=0, count=1, total=1, next_href=""):
    """Synthetic markup shaped like the archived form, not source evidence."""
    prefix = config.DIVISIONS[division]["clsno_prefix"]
    rows = []
    for i in range(start, start + count):
        cells = [str(i), f"X{i}", "其他開課班", "課程", "---", "", "選", "2 / 2",
                 "3", "教師", "10 ~ 50", "是", f'<a onclick="course_detail({i + 1})">詳細</a>']
        rows.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>")
    return (
        f"""<script>$(':input[name="sem"]').val('{sem}');
        var sem = '{prefix}_' + optSem;
        url: './course_details.aspx?sem={sem}&ccid=' + ccid;</script>"""
        f'<select id="sem"><option value="{sem}">學期</option></select>'
        f'<div class="list_info">共有 <strong>{total}</strong> 門課程</div>'
        '<table class="grid_view"><tr>' + "".join(f"<th>{x}</th>" for x in HEADINGS) +
        "</tr>" + "".join(rows) + f'</table><div class="page">{next_href}</div>'
    )


def run_consistency(store, sem="1142", handler=None):
    transport, session = setup_transport(handler or consistency_source)
    result = execute(store.db_path, [sem], 100, confirmed=True,
                     accept_source_identity_limitations=True, transport=transport)
    return result, session


def consistency_source(url):
    if urlsplit(url).path.endswith(".js"):
        return source(url)
    query = parse_qs(urlsplit(url).query)
    division = "day" if "/day/" in url else "night"
    return Response(consistency_page(query["sem"][0], division, query["clsno"][0]))


@pytest.mark.parametrize("sem", ["1151", "1142"])
def test_accepted_consistency_collects_20_and_last_page_without_publishing(tmp_path, sem):
    store = new_store(tmp_path / "batch.db")
    def handler(url):
        if urlsplit(url).path.endswith(".js"):
            return source(url)
        q = parse_qs(urlsplit(url).query)
        division = "day" if "/day/" in url else "night"
        cls = q["clsno"][0]
        page = int(q.get("_p", ["1"])[0])
        if division == "day" and page == 1:
            link = f'<a href="?sem={sem}&amp;clsno={cls}&amp;_p=2">下一頁</a>'
            return Response(consistency_page(sem, division, cls, count=20, total=23, next_href=link))
        if division == "day":
            prev = f'<a href="?sem={sem}&amp;clsno={cls}&amp;_p=1">上一頁</a>'
            return Response(consistency_page(sem, division, cls, start=20, count=3, total=23, next_href=prev))
        return Response(consistency_page(sem, division, cls))
    result, session = run_consistency(store, sem, handler)
    entry = result["semesters"][0]
    assert result["overall_result"] == "succeeded"
    assert result["source_identity"] == entry["source_identity"] == "unverified"
    assert result["source_consistency"] == entry["source_consistency"] == "passed"
    assert (entry["observations"], entry["page_count"], len(session.calls)) == (24, 3, 5)
    assert store.list_snapshots(sem)["published"] is None
    assert len(store.list_snapshots(sem)["snapshots"]) == 1


@pytest.mark.parametrize("change,reason", [
    (lambda p: p.replace(".val('1142')", ".val('1151')"), "initialization"),
    (lambda p: p.replace("?sem=1142&ccid=", "?sem=1151&ccid="), "detail link"),
    (lambda p: p.replace("?sem=1142&ccid=", "?ccid=1&sem=1151&unused="), "detail link"),
    (lambda p: p.replace("var sem = 'D1_'", "var sem = 'D2_'"), "division"),
    (lambda p: p.replace('value="1142"', 'value="1151" selected'), "selected semester"),
    (lambda p: p.replace("課程代碼", "錯誤欄位"), "headings"),
    (lambda p: p.replace("<td>X0</td>", ""), "parsed completely"),
    (lambda p: p.replace("共有 <strong>1</strong>", "共有 <strong>2</strong>"), "incomplete"),
    (lambda p: p.replace('<div class="page">', '<div class="page"><a href="?sem=1151&clsno=D11&_p=2">2</a>'),
     "pagination context"),
])
def test_consistency_conflicts_stop_batch(tmp_path, change, reason):
    store = new_store(tmp_path / "batch.db")
    def handler(url):
        response = consistency_source(url)
        if "/day/" in url:
            return Response(change(response.body.decode()))
        return response
    result, session = run_consistency(store, handler=handler)
    assert result["overall_result"] == "failed"
    assert result["source_identity"] == "unverified"
    assert result["source_consistency"] == "failed"
    assert reason in result["semesters"][0]["reason"]
    assert len(session.calls) == 2
    assert store.list_snapshots("1142")["snapshots"] == []


@pytest.mark.parametrize("second", ["duplicate", "wrong_total", "missing"])
def test_consistency_pagination_failure(tmp_path, second):
    store = new_store(tmp_path / "batch.db")
    def handler(url):
        if urlsplit(url).path.endswith(".js"):
            return source(url)
        q = parse_qs(urlsplit(url).query)
        cls = q["clsno"][0]
        link = f'<a href="?sem=1142&amp;clsno={cls}&amp;_p=2">下一頁</a>'
        if "_p" not in q:
            return Response(consistency_page("1142", "day", cls, count=20, total=21, next_href=link))
        if second == "missing":
            return Response(status=404)
        return Response(consistency_page("1142", "day", cls, start=0 if second == "duplicate" else 20,
                                         count=20 if second == "duplicate" else 1,
                                         total=21 if second == "duplicate" else 22))
    result, session = run_consistency(store, handler=handler)
    assert result["source_consistency"] == "failed"
    assert len(session.calls) == 3
    assert not store.list_snapshots("1142")["snapshots"]


def test_consistency_missing_assignment_stops(tmp_path):
    store = new_store(tmp_path / "batch.db")
    result, session = run_consistency(store, handler=lambda _: Response("g_Clsno['D1_1151'] = [];"))
    assert result["source_consistency"] == "failed"
    assert "assignment missing" in result["semesters"][0]["reason"]
    assert len(session.calls) == 1


def test_consistency_failure_stops_following_semesters(tmp_path):
    store = new_store(tmp_path / "batch.db")
    transport, session = setup_transport(lambda _: Response("missing assignment"))
    result = execute(store.db_path, ["1142", "1151"], 100, confirmed=True,
                     accept_source_identity_limitations=True, transport=transport)
    assert [entry["status"] for entry in result["semesters"]] == ["failed", "not_started"]
    assert [entry["source_consistency"] for entry in result["semesters"]] == ["failed", "not_checked"]
    assert len(session.calls) == 1


def test_consistency_skipped_snapshot_is_not_claimed_verified(tmp_path):
    store = new_store(tmp_path / "batch.db")
    stage(store, "1142")
    result, session = run_consistency(store)
    assert result["semesters"][0]["status"] == "skipped"
    assert result["source_consistency"] == "not_checked"
    assert not session.calls


def test_consistency_rejects_class_not_in_assignment():
    from backend.batch_collect import BatchCrawler, SourceConsistency
    from backend.crawler.crawler import CrawlerError
    transport, session = setup_transport()
    crawler = BatchCrawler("1142", "day", transport, SourceConsistency(),
                           {"class_count": 0, "verified_classes": 0, "page_count": 0})
    crawler.fetch_class_list()
    with pytest.raises(CrawlerError, match="class assignment"):
        crawler._get(config.course_list_url("1142", clsno="UNKNOWN", division="day"))
    assert len(session.calls) == 1


def test_cli_passes_explicit_acceptance(monkeypatch, capsys):
    import backend.batch_collect as batch
    calls = []
    monkeypatch.setattr(batch, "execute", lambda *args, **kwargs: calls.append((args, kwargs)) or {})
    monkeypatch.setattr(sys, "argv", ["cache_admin", "--database", "db", "batch-execute",
                                     "--semesters", "1142", "--max-requests", "10",
                                     "--confirm-school-requests", "--accept-source-identity-limitations"])
    assert cache_admin.main() == 0
    assert calls[0][1] == {"confirmed": True, "accept_source_identity_limitations": True}

"""Synthetic-only probe tests. No real HTTP, source HTML or SQLite is used."""
import hashlib
import json
import os
import sqlite3
import stat
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from backend import batch_collect, config, source_capture, source_probe
from backend.batch_collect import BatchError, MAX_BODY, StrictTransport, validate_url


class Clock:
    def __init__(self):
        self.value = 0.0

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class Response:
    def __init__(self, body="", status=200, headers=None):
        self.body = body if isinstance(body, bytes) else body.encode("utf-8")
        self.status_code = status
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def iter_content(self, chunk_size):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]


class Session:
    def __init__(self, handler, clock):
        self.handler, self.clock, self.calls = handler, clock, []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, self.clock.now(), kwargs))
        result = self.handler(url)
        if isinstance(result, BaseException):
            raise result
        return result

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def block_nonfake_operations(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("unexpected real session, SQLite, batch or publication access")
    monkeypatch.setattr(batch_collect, "NoRedirectSession", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    monkeypatch.setattr(batch_collect, "execute", forbidden)
    monkeypatch.setattr(batch_collect.CourseStore, "publish", forbidden)
    monkeypatch.setattr(batch_collect.CourseCacheService, "_run_update", forbidden)


def js_for(assignments=None):
    if assignments is None:
        assignments = {f"{prefix}_{sem}": [["Z1", "後班"], ["A1", "前班"]]
                       for sem in ("1151", "1142") for prefix in ("D1", "D2")}
    return "\n".join(f"g_Clsno['{key}'] = {json.dumps(value, ensure_ascii=False)};"
                     for key, value in assignments.items())


def page(sem, division, cls="A1", name="前班", *, rows=1, selected=None):
    # All markers here are invented by this test, not evidence of real markup.
    return (f'<div id="synthetic-only" data-sem="{sem}" data-division="{division}" '
            f'data-code="{cls}" data-name="{name}"></div>'
            f'<select id="sem"><option value="{selected or sem}" selected>學期</option></select>'
            f'<script>course_details.aspx?sem={sem}</script>'
            f'<div class="list_info">共有 {rows} 門課程</div>'
            '<table class="grid_view"><tr><th>序</th><th>代碼</th><th>開課班級</th></tr>'
            + '<tr><td>1</td><td>C1</td><td>其他開課班</td></tr>' * rows +
            '</table><div class="page"></div>')


def source(url):
    if url.endswith(".js"):
        return Response(js_for())
    query = parse_qs(urlsplit(url).query)
    division = "night" if "/nig/" in url else "day"
    return Response(page(query["sem"][0], division, query["clsno"][0]))


def transport(handler=source):
    clock = Clock()
    session = Session(handler, clock)
    return StrictTransport(5, client=session, clock=clock.now, sleep=clock.sleep), session


class SyntheticExtractor:
    """Test-only model of reviewed evidence; never used by the actual CLI."""
    def extract(self, html, sample):
        soup = source_probe.BeautifulSoup(html, "html.parser")
        result = source_probe.SourceEvidenceExtractor().extract(html, sample)
        marker = soup.select_one("#synthetic-only")
        for category, attr, expected in (
            ("semester", "data-sem", sample["semester"]),
            ("division", "data-division", sample["division"]),
            ("class_code", "data-code", sample["class"]["code"]),
            ("class_name", "data-name", sample["class"]["name"]),
        ):
            observed = marker.get(attr)
            result.append({"category": category, "selector": "#synthetic-only",
                           "excerpt": observed, "observed": observed, "expected": expected,
                           "matches": observed == expected, "authoritative": True,
                           "request_echo_possible": False, "limitations": "invented fixture"})
        return result


def run(handler=source, extractor=None):
    tr, session = transport(handler)
    result = source_probe.execute(confirmed=True, no_other_collectors=True,
                                  transport=tr, extractor=extractor)
    return result, session


def test_preflight_no_session_sqlite_lock_or_file_io(monkeypatch, capsys):
    def forbidden(*_args, **_kwargs):
        pytest.fail("preflight performed I/O")
    monkeypatch.setattr(source_probe.CollectorLock, "acquire", forbidden)
    monkeypatch.setattr(source_probe, "StrictTransport", forbidden)
    monkeypatch.setattr("builtins.open", forbidden)
    monkeypatch.setattr("os.open", forbidden)
    assert source_probe.main(["preflight"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["network_requests"] == 0
    assert report["max_requests"] == 5 and report["database_access"] is False
    assert len(report["request_plan"]) == 5 and report["source_gate_status"] == source_probe.GATE


def test_confirmation_required_before_lock_or_network(monkeypatch):
    monkeypatch.setattr(source_probe.CollectorLock, "acquire", lambda *_: pytest.fail("lock acquired"))
    with pytest.raises(ValueError, match="both"):
        source_probe.execute(confirmed=True)
    with pytest.raises(SystemExit):
        source_probe.main(["execute", "--confirm-school-requests"])
    with pytest.raises(SystemExit):
        source_probe.main(["execute", "--confirm-school-requests",
                           "--confirm-no-other-collectors", "--url", "https://example.com"])


def test_fixed_order_selection_global_rate_and_response_metadata():
    result, session = run(extractor=SyntheticExtractor())
    assert result["total_requests"] == 5
    assert result["attempted_requests"] == [1, 2, 3, 4, 5]
    assert result["unattempted_requests"] == [] and result["stopped_reason"] is None
    assert [call[1] for call in session.calls] == [0, 2, 4, 6, 8]
    assert all(call[2] == {"timeout": (5, 15), "allow_redirects": False, "stream": True}
               for call in session.calls)
    assert session.calls[0][0] == config.clsno_list_url()
    assert [(parse_qs(urlsplit(url).query)["sem"][0],
             "night" if "/nig/" in url else "day",
             parse_qs(urlsplit(url).query)["clsno"][0])
            for url, *_ in session.calls[1:]] == [
                ("1151", "day", "A1"), ("1151", "night", "A1"),
                ("1142", "day", "A1"), ("1142", "night", "A1")]
    assert all(s["requested"]["class"] == {"code": "A1", "name": "前班"}
               for s in result["samples"])
    sample = result["samples"][0]
    body = page("1151", "day").encode()
    assert sample["response_status"] == 200 and sample["response_byte_count"] == len(body)
    assert sample["response_sha256"] == hashlib.sha256(body).hexdigest()
    assert sample["request_start_time"] and sample["source_verification"] == "passed"
    assert result["sample_level_summary"]["passed"] == 4
    assert result["source_gate_status"] == source_probe.GATE
    assert session.closed


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "bad_structure", "no_valid", "duplicate_code"])
def test_invalid_assignment_stops_after_js(mutation):
    assignments = {f"{prefix}_{sem}": [["A1", "班級"]]
                   for sem in ("1151", "1142") for prefix in ("D1", "D2")}
    if mutation == "missing":
        del assignments["D2_1142"]
    if mutation == "bad_structure":
        assignments["D2_1142"] = [["A1"]]
    if mutation == "no_valid":
        assignments["D2_1142"] = [["A&x=1", "班級"]]
    if mutation == "duplicate_code":
        assignments["D2_1142"] = [["A1", "甲"], ["A1", "乙"]]
    text = js_for(assignments)
    if mutation == "duplicate":
        text += "\ng_Clsno['D1_1151'] = [[\"A1\",\"班\"]];"
    result, session = run(lambda _: Response(text))
    assert len(session.calls) == 1 and result["total_requests"] == 1
    assert result["unattempted_requests"] == [2, 3, 4, 5]
    assert result["assignment_request"]["source_verification"] == "inconclusive"
    assert result["assignment_request"]["missing_evidence"]
    assert result["sample_level_summary"]["inconclusive"] == 4


def test_invalid_codes_filtered_then_first_valid_selected():
    assignments = {f"{prefix}_{sem}": [["!invalid", "無效"], ["Z9", "後"], ["B1", "前"]]
                   for sem in ("1151", "1142") for prefix in ("D1", "D2")}
    selected = source_probe.select_classes(js_for(assignments))
    assert all(item["code"] == "B1" and item["name"] == "前" for item in selected.values())


@pytest.mark.parametrize(("field", "bad"), [
    ("data-sem", "1142"), ("data-code", "OTHER"),
    ("data-name", "其他班"), ("data-division", "night"),
])
def test_reviewed_semester_class_division_conflict_stops(field, bad):
    def handler(url):
        response = source(url)
        if "/day/" in url:
            text = response.body.decode()
            expected = {"data-sem": "1151", "data-code": "A1",
                        "data-name": "前班", "data-division": "day"}[field]
            return Response(text.replace(f'{field}="{expected}"', f'{field}="{bad}"'))
        return response
    result, session = run(handler, SyntheticExtractor())
    assert len(session.calls) == 2 and result["unattempted_requests"] == [3, 4, 5]
    sample = result["samples"][0]
    assert sample["source_verification"] == "failed"
    assert any(e["decisive"] for e in sample["conflicting_evidence"])


def test_request_echo_and_invented_fixture_are_not_trusted():
    result, _ = run()
    assert result["source_verification"] == "inconclusive"
    assert result["sample_level_summary"] == {"passed": 0, "failed": 0, "inconclusive": 4}
    sample = result["samples"][0]
    assert "semester" in sample["missing_evidence"]
    assert "class_code" in sample["missing_evidence"] and "division" in sample["missing_evidence"]
    assert any(e["category"] == "semester" and e["request_echo_possible"]
               for e in sample["extracted_evidence"])
    assert all(e["selector"] != "#synthetic-only" for e in sample["extracted_evidence"])


def test_cli_inconclusive_is_not_a_success_exit(monkeypatch, capsys):
    result, _ = run()
    monkeypatch.setattr(source_probe, "execute", lambda **_kwargs: result)
    assert source_probe.main(["execute", "--confirm-school-requests",
                              "--confirm-no-other-collectors"]) == 2
    assert json.loads(capsys.readouterr().out)["source_verification"] == "inconclusive"


def test_selected_wrong_semester_is_inconclusive_not_independent_proof():
    def handler(url):
        response = source(url)
        if "/day/" in url:
            return Response(response.body.decode().replace('value="1151" selected',
                                                            'value="1142" selected'))
        return response
    result, _ = run(handler)
    first = result["samples"][0]
    assert first["source_verification"] == "inconclusive"
    assert {"category": "semester", "decisive": False} in first["conflicting_evidence"]


@pytest.mark.parametrize("body", ["<html>no recognised DOM</html>", page("1151", "day", rows=0)])
def test_missing_dom_or_empty_class_is_inconclusive(body):
    result, _ = run(lambda url: Response(js_for()) if url.endswith(".js") else Response(body))
    first = result["samples"][0]
    assert first["source_verification"] == "inconclusive"
    assert "nonempty_result_table" in first["missing_evidence"]


@pytest.mark.parametrize("outcome,expected", [
    (Response(status=403), 403), (Response(status=429), 429),
    (Response(status=302), 302), (requests.Timeout(), None),
    (requests.exceptions.SSLError(), None), (Response("CAPTCHA"), 200),
    (Response("驗證碼"), 200), (Response("browser challenge"), 200),
    (Response(b"x" * (MAX_BODY + 1)), 200),
])
def test_http_failure_immediately_stops_without_retry(outcome, expected):
    def handler(url):
        return Response(js_for()) if url.endswith(".js") else outcome
    result, session = run(handler)
    assert len(session.calls) == 2 and result["total_requests"] == 2
    assert result["samples"][0]["response_status"] == expected
    assert result["samples"][0]["source_verification"] == "inconclusive"
    assert result["unattempted_requests"] == [3, 4, 5]
    assert result["stopped_reason"]
    if isinstance(outcome, Response) and len(outcome.body) > MAX_BODY:
        assert result["samples"][0]["response_sha256"] is None


def test_transport_budget_blocks_sixth_request():
    tr, session = transport()
    for _ in range(5):
        tr.get(config.clsno_list_url())
    with pytest.raises(BatchError, match="budget"):
        tr.get(config.clsno_list_url())
    assert len(session.calls) == 5


def test_detail_endpoint_still_rejected():
    tr, session = transport()
    with pytest.raises(BatchError):
        tr.get(config.course_detail_url("1142", 123))
    with pytest.raises(BatchError):
        validate_url(config.course_detail_url("1142", 123))
    assert session.calls == []


@pytest.mark.parametrize("failure", ["missing_parent", "unsafe_parent", "busy"])
def test_lock_failure_has_zero_requests(monkeypatch, tmp_path, failure):
    if failure == "missing_parent":
        monkeypatch.setattr("backend.collector_lock.LOCK_PATH", tmp_path / "missing" / "lock")
    elif failure == "unsafe_parent":
        tmp_path.chmod(0o777)
    else:
        monkeypatch.setattr(source_probe.CollectorLock, "acquire",
                            lambda *_: (_ for _ in ()).throw(RuntimeError("busy")))
    result, session = run()
    assert session.calls == [] and result["total_requests"] == 0
    assert result["unattempted_requests"] == [1, 2, 3, 4, 5]
    assert result["stopped_reason"]


def test_fresh_fixed_budget_required():
    tr, session = transport()
    tr.max_requests = 6
    result = source_probe.execute(confirmed=True, no_other_collectors=True, transport=tr)
    assert session.calls == [] and "five-request" in result["stopped_reason"]


def test_pending_source_evidence_still_blocks():
    with pytest.raises(BatchError) as exc:
        batch_collect.PendingSourceEvidence().require_ready()
    assert exc.value.code == "pending_source_verification"


@pytest.fixture
def capture_root(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", str(tmp_path))
    parent = tmp_path / "data" / "source-probe-captures"
    parent.mkdir(parents=True)
    return parent


def capture_run(name="example", handler=source, extractor=None):
    tr, session = transport(handler)
    result = source_probe.execute(
        confirmed=True, no_other_collectors=True, transport=tr, extractor=extractor,
        capture_dir=f"data/source-probe-captures/{name}")
    return result, session


def manifest(parent, name="example"):
    return json.loads((parent / name / "manifest.json").read_text())


def test_capture_is_opt_in_and_preflight_rejects_option(capture_root, capsys):
    result, session = run()
    assert result["total_requests"] == len(session.calls) == 5
    assert list(capture_root.iterdir()) == []
    with pytest.raises(SystemExit):
        source_probe.main(["preflight", "--capture-dir", "data/source-probe-captures/no"])
    assert list(capture_root.iterdir()) == []
    capsys.readouterr()


def test_five_complete_original_bodies_hash_permissions_and_manifest(capture_root):
    result, session = capture_run()
    assert result["stopped_reason"] is None and len(session.calls) == 5
    directory = capture_root / "example"
    m = manifest(capture_root)
    assert m["schema_version"] == 1 and m["capture_created_at"]
    assert m["attempted_requests"] == [1, 2, 3, 4, 5] and m["total_requests"] == 5
    assert m["source_verification_gate"] == source_probe.GATE and m["stopped_reason"] is None
    assert m["filesystem"] is None and result["capture"]["filesystem"] is None
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert set(p.name for p in directory.iterdir()) == set(source_capture.FILENAMES) | {"manifest.json"}
    for row, (url, _, _) in zip(m["planned_requests"], session.calls):
        original = source(url).body
        path = directory / row["body_filename"]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert path.read_bytes() == original
        assert row["url"] == url and row["http_status"] == 200
        assert row["byte_count"] == len(original)
        assert row["sha256"] == hashlib.sha256(original).hexdigest()
        assert row["capture_status"] == "complete"
        assert row["validation_status"] != "passed"
    assert m["planned_requests"][0]["requested_semester"] is None
    assert m["planned_requests"][1]["requested_class"]["code"] == "A1"
    assert stat.S_IMODE((directory / "manifest.json").stat().st_mode) == 0o600
    manifest_text = json.dumps(m).lower()
    assert "cookie" not in manifest_text and "authorization" not in manifest_text
    assert "headers" not in manifest_text


@pytest.mark.parametrize("bad", [
    "data/source-probe-captures/../escape", "data/source-probe-captures/a/b",
    "data/source-probe-captures/.", "data/source-probe-captures/-unsafe",
    "elsewhere/test", "data/source-probe-captures/has space",
])
def test_bad_capture_paths_fail_before_http(capture_root, bad):
    tr, session = transport()
    result = source_probe.execute(confirmed=True, no_other_collectors=True,
                                  transport=tr, capture_dir=bad)
    assert not session.calls and "capture_failed" in result["stopped_reason"]


def test_existing_destination_and_symlinks_rejected(capture_root, tmp_path):
    (capture_root / "example").mkdir()
    sentinel = capture_root / "example" / "manifest.json"
    sentinel.write_text("existing data")
    result, session = capture_run()
    assert not session.calls and "capture_failed" in result["stopped_reason"]
    assert sentinel.read_text() == "existing data"
    (capture_root / "link").symlink_to(tmp_path, target_is_directory=True)
    result, session = capture_run("link")
    assert not session.calls and "capture_failed" in result["stopped_reason"]
    capture_root.rename(capture_root.parent / "real-parent")
    capture_root.symlink_to(capture_root.parent / "real-parent", target_is_directory=True)
    result, session = capture_run("another")
    assert not session.calls and "capture_failed" in result["stopped_reason"]


def test_unsafe_and_non_directory_parent_rejected(capture_root):
    capture_root.chmod(0o777)
    result, session = capture_run()
    assert not session.calls and "capture_failed" in result["stopped_reason"]
    capture_root.chmod(0o700)
    capture_root.rmdir()
    capture_root.write_text("not a directory")
    result, session = capture_run()
    assert not session.calls and "capture_failed" in result["stopped_reason"]


@pytest.mark.parametrize("fs_type", ["btrfs", "overlay"])
def test_capture_does_not_consult_mountinfo(capture_root, monkeypatch, fs_type):
    import builtins
    import io
    original = builtins.open
    device = capture_root.stat().st_dev
    line = (f"100 1 {os.major(device)}:{os.minor(device) + 1} / {capture_root} rw "
            f"- {fs_type} none rw\n")
    mountinfo_reads = []

    def fake_open(path, *args, **kwargs):
        if path == "/proc/self/mountinfo":
            mountinfo_reads.append(path)
            return io.StringIO(line)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fake_open)
    result, session = capture_run()
    assert result["stopped_reason"] is None and len(session.calls) == 5
    assert mountinfo_reads == []
    assert manifest(capture_root)["filesystem"] is None


@pytest.mark.parametrize("body", [b"\xff\xfe", b"<html>CAPTCHA challenge</html>"])
def test_decode_or_challenge_body_still_complete_but_inconclusive(capture_root, body):
    result, session = capture_run(handler=lambda url: Response(js_for()) if url.endswith(".js") else Response(body))
    assert len(session.calls) == 2 and result["stopped_reason"]
    row = manifest(capture_root)["planned_requests"][1]
    assert row["capture_status"] == "complete" and row["validation_status"] == "inconclusive"
    assert (capture_root / "example" / row["body_filename"]).read_bytes() == body
    assert row["sha256"] == hashlib.sha256(body).hexdigest()


def test_invalid_js_and_extractor_failure_preserve_complete_bodies(capture_root):
    result, session = capture_run("js", lambda _: Response("not valid assignments"))
    assert len(session.calls) == 1 and result["stopped_reason"]
    m = manifest(capture_root, "js")
    assert m["planned_requests"][0]["capture_status"] == "complete"
    assert m["planned_requests"][0]["validation_status"] == "inconclusive"

    class BrokenExtractor:
        def extract(self, *_args):
            raise ValueError("synthetic parser failure")

    result, session = capture_run("dom", extractor=BrokenExtractor())
    assert len(session.calls) == 2 and result["stopped_reason"]
    m = manifest(capture_root, "dom")
    assert m["planned_requests"][1]["capture_status"] == "complete"
    assert m["planned_requests"][1]["validation_status"] == "inconclusive"


class InterruptedResponse(Response):
    def iter_content(self, chunk_size):
        yield b"partial"
        raise requests.ConnectionError("synthetic interrupted stream")


@pytest.mark.parametrize("outcome", [
    Response(status=403), Response(b"x" * (MAX_BODY + 1)), InterruptedResponse(),
    Response(b"short", headers={"Content-Length": "99"}), KeyboardInterrupt(),
])
def test_failed_nth_request_preserves_prior_and_no_fake_body(capture_root, outcome):
    result, session = capture_run(handler=lambda url: Response(js_for()) if url.endswith(".js") else outcome)
    assert len(session.calls) == 2 and result["stopped_reason"]
    m = manifest(capture_root)
    assert m["attempted_requests"] == [1, 2]
    assert m["planned_requests"][0]["capture_status"] == "complete"
    assert m["planned_requests"][1]["capture_status"] == "failed"
    assert m["planned_requests"][1]["validation_status"] == "inconclusive"
    assert m["planned_requests"][1]["byte_count"] == result["samples"][0]["response_byte_count"]
    assert m["planned_requests"][1]["sha256"] is None
    assert m["planned_requests"][2]["capture_status"] == "not_started"
    assert (capture_root / "example" / source_capture.FILENAMES[0]).read_bytes() == js_for().encode()
    assert not (capture_root / "example" / source_capture.FILENAMES[1]).exists()
    assert not (capture_root / "example" / source_capture.FILENAMES[2]).exists()


def test_body_write_failure_stops_and_is_capture_failed(capture_root, monkeypatch):
    original = os.open

    def fail_second(path, *args, **kwargs):
        if path == source_capture.FILENAMES[1]:
            raise OSError("synthetic write failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(source_capture.os, "open", fail_second)
    result, session = capture_run()
    assert len(session.calls) == 2 and "capture_failed" in result["stopped_reason"]
    assert "body_write_failed" in result["stopped_reason"]
    m = manifest(capture_root)
    assert [row["capture_status"] for row in m["planned_requests"]] == [
        "complete", "failed", "not_started", "not_started", "not_started"]
    assert (capture_root / "example" / source_capture.FILENAMES[0]).exists()


def test_fsync_failure_stops_and_does_not_mark_body_complete(capture_root, monkeypatch):
    original = os.fsync
    regular = 0

    def fail_body(fd):
        nonlocal regular
        if stat.S_ISREG(os.fstat(fd).st_mode):
            regular += 1
            if regular == 3:  # initial manifest, pre-request manifest, first body
                raise OSError("synthetic fsync failure")
        return original(fd)

    monkeypatch.setattr(source_capture.os, "fsync", fail_body)
    result, session = capture_run()
    assert len(session.calls) == 1 and "capture_failed" in result["stopped_reason"]
    assert "fsync_failed (body)" in result["stopped_reason"]
    row = manifest(capture_root)["planned_requests"][0]
    assert row["capture_status"] == "failed" and row["validation_status"] == "inconclusive"
    assert "fsync_failed (body)" in row["error"]


def test_manifest_failure_preserves_previous_body_and_stops(capture_root, monkeypatch):
    original = os.replace
    failed = False

    def fail_once(src, dst, *args, **kwargs):
        nonlocal failed
        if not failed and src == ".manifest-000006.tmp":
            failed = True
            raise OSError("synthetic manifest failure")
        return original(src, dst, *args, **kwargs)

    monkeypatch.setattr(source_capture.os, "replace", fail_once)
    result, session = capture_run()
    assert len(session.calls) == 2 and "capture_failed" in result["stopped_reason"]
    assert "manifest_write_failed" in result["stopped_reason"]
    m = manifest(capture_root)
    assert m["planned_requests"][0]["capture_status"] == "complete"
    assert m["planned_requests"][1]["capture_status"] == "failed"
    assert "manifest_write_failed" in m["planned_requests"][1]["error"]
    assert (capture_root / "example" / source_capture.FILENAMES[0]).read_bytes() == js_for().encode()


def test_hash_mismatch_fails_without_marking_complete(capture_root, monkeypatch):
    original = source_capture.SourceCapture.receive

    def wrong_hash(self, entry, url, status, body, count, digest):
        return original(self, entry, url, status, body, count, "0" * 64)

    monkeypatch.setattr(source_capture.SourceCapture, "receive", wrong_hash)
    result, session = capture_run()
    assert len(session.calls) == 1 and "capture_failed" in result["stopped_reason"]
    row = manifest(capture_root)["planned_requests"][0]
    assert row["capture_status"] == "failed" and row["sha256"] is None
    assert (capture_root / "example" / source_capture.FILENAMES[0]).exists()


def test_callback_keyboard_interrupt_fails_closed(capture_root, monkeypatch):
    def interrupt(*_args):
        raise KeyboardInterrupt()

    monkeypatch.setattr(source_capture.SourceCapture, "receive", interrupt)
    result, session = capture_run()
    assert len(session.calls) == 1 and "capture_failed" in result["stopped_reason"]
    assert manifest(capture_root)["planned_requests"][0]["capture_status"] == "failed"


def test_default_probe_never_constructs_capture(monkeypatch):
    monkeypatch.setattr(source_probe, "SourceCapture",
                        lambda *_: pytest.fail("unexpected capture creation"))
    result, session = run()
    assert len(session.calls) == 5 and result["stopped_reason"] is None


def test_callback_failure_is_not_http_error_and_default_has_no_callback():
    tr, session = transport()
    assert tr.body_callback is None
    assert isinstance(tr.get(config.clsno_list_url()), str)
    assert len(session.calls) == 1
    tr, session = transport()
    tr.body_callback = lambda *_: (_ for _ in ()).throw(OSError("write"))
    with pytest.raises(BatchError) as exc:
        tr.get(config.clsno_list_url())
    assert exc.value.code == "capture_failed" and len(session.calls) == 1


def test_capture_cli_does_not_print_complete_body(capture_root, monkeypatch, capsys):
    tr, _ = transport()
    real_execute = source_probe.execute
    monkeypatch.setattr(source_probe, "execute", lambda **kwargs: real_execute(transport=tr, **kwargs))
    assert source_probe.main(["execute", "--confirm-school-requests", "--confirm-no-other-collectors",
                              "--capture-dir", "data/source-probe-captures/example"]) == 2
    out = capsys.readouterr().out
    assert js_for() not in out and page("1151", "day") not in out
    assert "extracted_evidence" not in out

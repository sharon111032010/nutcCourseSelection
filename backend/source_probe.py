"""Fixed, limited source-evidence probe; never collects or writes a database.

The production extractor intentionally cannot establish source identity until
real source markup and the meaning of its fields have been independently
reviewed. Test extractors are injectable only via the Python interface.
"""
import argparse
import json
import os
import re
import stat

from bs4 import BeautifulSoup

from backend import collector_lock, config
from backend.batch_collect import (CLASS_CODE, HOST, INTERVAL, MAX_BODY, TIMEOUT,
                                   BatchError, StrictTransport)
from backend.collector_lock import CollectorLock
from backend.source_capture import CaptureError, SourceCapture


SAMPLES = (("1151", "day"), ("1151", "night"), ("1142", "day"), ("1142", "night"))
MAX_REQUESTS = 5
GATE = "pending_source_verification"
LIMITATIONS = [
    "Only one first-page sample per semester and division; no pagination is followed.",
    "A sample result cannot establish other classes, pages or semesters.",
    "This probe does not authorize batch collection or change the source gate.",
]


def preflight():
    """Return the fixed plan without creating a session, lock or database."""
    return {
        "mode": "preflight",
        "network_requests": 0,
        "request_plan": [
            {"sequence": 1, "endpoint": config.clsno_list_url()},
            *[{"sequence": i, "semester": sem, "division": division,
               "endpoint": f"{config.BASE_URL}{config.DIVISIONS[division]['list_path']}"
                           f"?sem={sem}&clsno=<selected-class>"}
              for i, (sem, division) in enumerate(SAMPLES, 2)],
        ],
        "selection": "For each unique, valid assignment, sort valid class codes and choose the first; no replacement.",
        "max_requests": MAX_REQUESTS,
        "workers": 1,
        "minimum_interval_seconds": INTERVAL,
        "clock": "monotonic",
        "connect_timeout_seconds": TIMEOUT[0],
        "read_timeout_seconds": TIMEOUT[1],
        "max_response_bytes": MAX_BODY,
        "retries": 0,
        "redirects": False,
        "allowed_host": HOST,
        "detail_endpoint": "not authorized or implemented; separate approval required",
        "database_access": False,
        "source_gate_status": GATE,
        "pending_evidence": ["actual result semester", "queried class", "result division",
                             "table, total and pagination"],
        "limitations": LIMITATIONS,
    }


def select_classes(text):
    """Select all four classes before any list request; malformed data stops."""
    selected = {}
    for sem, division in SAMPLES:
        key = f"{config.DIVISIONS[division]['clsno_prefix']}_{sem}"
        pattern = re.compile(r"g_Clsno\s*\[\s*(['\"])" + re.escape(key) + r"\1\s*\]")
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise ValueError(f"{key}: assignment missing or duplicated")
        remainder = text[matches[0].end():]
        assignment = re.match(r"\s*=\s*", remainder)
        if not assignment:
            raise ValueError(f"{key}: invalid assignment")
        try:
            data, end = json.JSONDecoder().raw_decode(remainder[assignment.end():])
        except ValueError as exc:
            raise ValueError(f"{key}: invalid assignment JSON") from exc
        if not re.match(r"\s*;", remainder[assignment.end() + end:]) or not isinstance(data, list):
            raise ValueError(f"{key}: invalid assignment structure")
        valid = []
        for item in data:
            if (not isinstance(item, list) or len(item) != 2 or
                    not isinstance(item[0], str) or not isinstance(item[1], str) or
                    not item[1].strip() or len(item[1]) > 200):
                raise ValueError(f"{key}: invalid class entry")
            if CLASS_CODE.fullmatch(item[0]):
                valid.append((item[0], item[1].strip()))
        if not valid or len({code for code, _ in valid}) != len(valid):
            raise ValueError(f"{key}: no valid class or duplicate class code")
        code, name = sorted(valid)[0]
        selected[(sem, division)] = {"code": code, "name": name, "assignment": key}
    return selected


def _evidence(category, selector, excerpt, observed, expected=None, *, echo=True, limitation):
    return {
        "category": category, "selector": selector, "excerpt": str(excerpt)[:200],
        "observed": observed, "expected": expected,
        "matches": None if expected is None else observed == expected,
        "request_echo_possible": echo, "authoritative": False, "limitations": limitation,
    }


class SourceEvidenceExtractor:
    """Conservative known parser structures, not claims about real result identity."""

    def extract(self, html, sample):
        soup = BeautifulSoup(html, "html.parser")
        result = []
        selects = soup.select('select#sem, select[name="sem"]')
        if len(selects) == 1:
            options = selects[0].select("option[selected]")
            for option in options[:5]:
                value = option.get("value", "").strip()[:200]
                result.append(_evidence(
                    "semester", "select#sem or select[name=sem] > option[selected]",
                    f"value={value}; {option.get_text(' ', strip=True)[:100]}", value, sample["semester"],
                    limitation="Selected form value may only echo the request, not the result."))
        terms = sorted(set(re.findall(r"course_details\.aspx\?sem=(\d+)", html)))
        if terms:
            result.append(_evidence(
                "detail_link_semester", "HTML course_details.aspx?sem", ", ".join(terms)[:200],
                terms[:10], [sample["semester"]],
                limitation="A generated detail link may echo request parameters; no detail was fetched."))
        tables = soup.select("table.grid_view")
        if len(tables) == 1:
            rows = tables[0].find_all("tr")
            headings = [x.get_text(" ", strip=True) for x in rows[0].find_all(["th", "td"])] if rows else []
            result.append(_evidence(
                "table", "table.grid_view", " | ".join(headings)[:200],
                {"table_count": 1, "data_rows": max(0, len(rows) - 1)}, echo=False,
                limitation="Rows are first-page structure only, not proof of source identity or completeness."))
            class_names = sorted({cells[2].get_text(" ", strip=True)[:100]
                                  for row in rows[1:] if len(cells := row.find_all("td")) >= 3})
            if class_names:
                offering = _evidence(
                    "offering_class", "table.grid_view tr > td:nth-of-type(3)",
                    " | ".join(class_names[:5]), class_names[:5], sample["class"]["name"],
                    limitation="Offering classes may differ from the queried class, including shared courses.")
                offering["matches"] = None
                result.append(offering)
        for node in soup.select(".list_info")[:2]:
            text = node.get_text(" ", strip=True)
            match = re.search(r"共有\s*(\d+)\s*門課程", text)
            result.append(_evidence(
                "total", ".list_info", text, int(match.group(1)) if match else None, echo=False,
                limitation="A displayed total does not prove complete or correctly scoped results."))
        pages = soup.select("div.page")
        if pages:
            result.append(_evidence(
                "pagination", "div.page", " | ".join(p.get_text(" ", strip=True)[:100] for p in pages[:2]),
                {"controls": len(pages), "next_links": sum(
                    "下一頁" in a.get_text(" ", strip=True)
                    for p in pages for a in p.find_all("a"))}, echo=False,
                limitation="Only the first page was requested; links were not followed."))
        return result


def assess(evidence):
    """Only independently reviewed, non-echo identity evidence can be decisive."""
    required = ("semester", "class_code", "class_name", "division")
    decisive = [e for e in evidence if e.get("authoritative") is True
                and e.get("request_echo_possible") is False]
    conflicts = [{"category": e["category"], "decisive": e in decisive}
                 for e in evidence if e.get("matches") is False]
    decisive_conflicts = [e for e in conflicts if e["decisive"]]
    missing = [key for key in required if not any(
        e.get("category") == key and e.get("matches") is True for e in decisive)]
    nonempty = any(e.get("category") == "table" and
                   isinstance(e.get("observed"), dict) and
                   e["observed"].get("data_rows", 0) > 0 for e in evidence)
    if not nonempty:
        missing.append("nonempty_result_table")
    if decisive_conflicts:
        return "failed", missing, conflicts, "low", "A reviewed identity field conflicts with the request."
    if missing:
        return "inconclusive", missing, conflicts, "low", "Independent result identity or a nonempty table is missing."
    return "passed", [], conflicts, "high", "All predeclared sample identity fields and a nonempty table matched."


def _sample(sem, division, sequence):
    return {
        "requested": {"semester": sem, "division": division, "class": None},
        "http_sequence": sequence, "endpoint": None, "request_start_time": None,
        "response_status": None, "response_byte_count": None, "response_sha256": None,
        "attempted": False, "extracted_evidence": [],
        "missing_evidence": ["not evaluated"],
        "conflicting_evidence": [], "source_verification": "inconclusive",
        "confidence": "low", "confidence_reason": "Not attempted.", "limitations": list(LIMITATIONS),
    }


def _record(entry, metadata):
    entry.update(http_sequence=metadata["sequence"], request_start_time=metadata["started_at"],
                 response_status=metadata["status"], response_byte_count=metadata["bytes_read"],
                 response_sha256=metadata["sha256"], attempted=True,
                 confidence_reason="Request attempted; evidence not yet evaluated.")


def _trusted_lock_parent():
    """Do not create or substitute the existing cooperative lock directory."""
    info = os.lstat(collector_lock.LOCK_PATH.parent)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or
            info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
        raise ValueError("collector lock parent must be an owned, non-writable-by-others directory")


def execute(*, confirmed=False, no_other_collectors=False, transport=None, extractor=None,
            capture_dir=None):
    """Run the fixed probe only after explicit authorization and operator checks."""
    if confirmed is not True or no_other_collectors is not True:
        raise ValueError("school requests and absence of other collectors must both be confirmed")
    samples = [_sample(sem, division, i) for i, (sem, division) in enumerate(SAMPLES, 2)]
    js = _sample(None, None, 1)
    js["endpoint"] = config.clsno_list_url()
    report = {"mode": "execute", "assignment_request": js, "samples": samples,
              "attempted_requests": [], "unattempted_requests": [], "total_requests": 0,
              "stopped_reason": None, "sample_level_summary": {},
              "source_gate_status": GATE, "limitations": list(LIMITATIONS)}
    lock = CollectorLock()
    acquired = False
    capture = None
    current = None
    try:
        _trusted_lock_parent()
        lock.acquire()
        acquired = True
        transport = transport if transport is not None else StrictTransport(MAX_REQUESTS)
        if transport.max_requests != MAX_REQUESTS or transport.requests != 0:
            raise ValueError("probe requires a fresh transport with the fixed five-request budget")
        if capture_dir is not None:
            if transport.body_callback is not None:
                raise BatchError("capture_failed", "capture_failed: transport callback already configured")
            try:
                capture = SourceCapture(capture_dir, [js, *samples], GATE)
            except (Exception, KeyboardInterrupt) as exc:
                raise BatchError("capture_failed",
                                 f"capture_failed: {type(exc).__name__}: {exc}") from exc
            report["capture"] = {"directory": os.fspath(capture_dir),
                                 "filesystem": None}

            def receive(url, status, body, count, digest):
                try:
                    capture.receive(current, url, status, body, count, digest)
                except (Exception, KeyboardInterrupt) as exc:
                    detail = str(exc) if isinstance(exc, CaptureError) else type(exc).__name__
                    raise BatchError("capture_failed", f"capture_failed: {detail}") from exc

            transport.body_callback = receive
        extractor = extractor if extractor is not None else SourceEvidenceExtractor()

        def fetch(entry):
            nonlocal current
            current = entry
            if capture is not None:
                try:
                    capture.prepare(entry)
                except (Exception, KeyboardInterrupt) as exc:
                    detail = str(exc) if isinstance(exc, CaptureError) else type(exc).__name__
                    raise BatchError("capture_failed", f"capture_failed: {detail}") from exc
            error = None
            try:
                return transport.get(entry["endpoint"])
            except (Exception, KeyboardInterrupt) as exc:
                error = exc
                raise
            finally:
                if transport.last_response is not None and transport.last_response["sequence"] == entry["http_sequence"]:
                    _record(entry, transport.last_response)
                if capture is not None:
                    try:
                        capture.finish_request(entry, error)
                    except (Exception, KeyboardInterrupt) as exc:
                        detail = str(exc) if isinstance(exc, CaptureError) else type(exc).__name__
                        raise BatchError("capture_failed", f"capture_failed: {detail}") from exc

        text = fetch(js)
        try:
            selected = select_classes(text)
        except ValueError as exc:
            js["missing_evidence"] = [str(exc)]
            raise
        js["missing_evidence"] = []
        js["confidence_reason"] = "Assignments selected; JS alone does not verify list results."
        for entry, (sem, division) in zip(samples, SAMPLES):
            chosen = selected[(sem, division)]
            entry["requested"]["class"] = {"code": chosen["code"], "name": chosen["name"]}
            entry["endpoint"] = config.course_list_url(sem, clsno=chosen["code"], division=division)
            entry["extracted_evidence"].append(_evidence(
                "class_assignment", f"g_Clsno['{chosen['assignment']}']",
                f"{chosen['code']}: {chosen['name']}", entry["requested"]["class"],
                echo=False, limitation="JS options do not prove the list result class or division."))
        for entry in samples:
            html = fetch(entry)
            entry["extracted_evidence"].extend(extractor.extract(html, entry["requested"]))
            status, missing, conflicts, confidence, reason = assess(entry["extracted_evidence"])
            entry.update(source_verification=status, missing_evidence=missing,
                         conflicting_evidence=conflicts, confidence=confidence, confidence_reason=reason)
            if capture is not None:
                try:
                    capture.validated(entry, status)
                except (Exception, KeyboardInterrupt) as exc:
                    detail = str(exc) if isinstance(exc, CaptureError) else type(exc).__name__
                    raise BatchError("capture_failed", f"capture_failed: {detail}") from exc
            if status == "failed":
                raise ValueError("confirmed source identity conflict")
    except (Exception, KeyboardInterrupt) as exc:
        if capture_dir is not None and getattr(exc, "code", None) != "capture_failed":
            report["stopped_reason"] = f"{getattr(exc, 'code', type(exc).__name__)}: probe stopped"
        else:
            report["stopped_reason"] = f"{type(exc).__name__}: {exc}"
        if capture is not None and current is not None and current["attempted"]:
            row = capture.manifest["planned_requests"][current["http_sequence"] - 1]
            if row["validation_status"] == "not_evaluated":
                row["validation_status"] = "inconclusive"
            if row["error"] is None:
                row["error"] = f"{getattr(exc, 'code', type(exc).__name__)}: probe stopped"
    finally:
        if capture is not None:
            try:
                capture.finish(report["stopped_reason"])
            except (Exception, KeyboardInterrupt) as exc:
                detail = str(exc) if isinstance(exc, CaptureError) else type(exc).__name__
                report["stopped_reason"] = f"capture_failed: manifest finalization {detail}"
            finally:
                capture.close()
        if acquired:
            lock.release()
        if transport is not None:
            transport.close()
        entries = [js, *samples]
        report["attempted_requests"] = [e["http_sequence"] for e in entries if e["attempted"]]
        report["unattempted_requests"] = [e["http_sequence"] for e in entries if not e["attempted"]]
        report["total_requests"] = len(report["attempted_requests"])
        report["sample_level_summary"] = {
            status: sum(e["source_verification"] == status for e in samples)
            for status in ("passed", "failed", "inconclusive")}
        report["source_verification"] = (
            "failed" if report["sample_level_summary"]["failed"] else
            "inconclusive" if report["sample_level_summary"]["inconclusive"] else "passed")
        if capture_dir is not None and report["stopped_reason"] and report["source_verification"] == "passed":
            report["source_verification"] = "inconclusive"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description="Fixed, source-evidence-only 1151/1142 probe.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("preflight", help="show the fixed plan without network, SQLite or lock I/O")
    run = commands.add_parser("execute", help="make up to five explicitly authorized school requests")
    run.add_argument("--confirm-school-requests", action="store_true", required=True)
    run.add_argument("--confirm-no-other-collectors", action="store_true", required=True,
                     help="confirm other collectors, including non-cooperating ones, are stopped")
    run.add_argument("--capture-dir", help="opt in to raw response archive in data/source-probe-captures/<new-name>")
    args = parser.parse_args(argv)
    result = preflight() if args.command == "preflight" else execute(
        confirmed=args.confirm_school_requests, no_other_collectors=args.confirm_no_other_collectors,
        capture_dir=args.capture_dir)
    if args.command == "execute" and args.capture_dir is not None:
        # Do not print source-derived excerpts or arbitrary parser error messages.
        for entry in [result["assignment_request"], *result["samples"]]:
            entry.pop("extracted_evidence", None)
            entry.pop("missing_evidence", None)
            entry.pop("conflicting_evidence", None)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("stopped_reason") or result.get("source_verification") == "failed":
        return 1
    return 2 if result.get("source_verification") == "inconclusive" else 0


if __name__ == "__main__":
    raise SystemExit(main())

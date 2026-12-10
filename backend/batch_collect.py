"""Offline planning and conservative, serialized full-course batch collection."""
import hashlib
import json
import math
import os
import re
import time
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from urllib3.exceptions import ReadTimeoutError

from backend import config
from backend.collector_lock import CollectorLock
from backend.crawler.crawler import CrawlerError, NutcCrawler
from backend.crawler.parser import has_next_page
from backend.db import CourseStore
from backend.services.course_service import CourseCacheService, now

MAX_BODY = 4 * 1024 * 1024
TIMEOUT = (5, 15)
INTERVAL = 2.0
SEMESTER = re.compile(r"[0-9]{2,3}[12]\Z")
CLASS_CODE = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
HOST = "aisap.nutc.edu.tw"
PATHS = {"/public/day/course_list.aspx", "/public/nig/course_list.aspx"}


class BatchError(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def plan(semesters, max_requests, database):
    """Validate arguments only: no filesystem, database or HTTP access."""
    if not semesters or any(not SEMESTER.fullmatch(s) for s in semesters):
        raise ValueError("invalid semester list")
    if len(set(semesters)) != len(semesters):
        raise ValueError("duplicate semesters")
    if type(max_requests) is not int or max_requests < 1:
        raise ValueError("max-requests must be a positive integer")
    if not isinstance(database, str) or not database.strip():
        raise ValueError("target database is required")
    return {
        "database": database, "semesters": list(semesters), "max_requests": max_requests,
        "interval_seconds": INTERVAL, "connect_timeout_seconds": TIMEOUT[0],
        "read_timeout_seconds": TIMEOUT[1], "max_response_bytes": MAX_BODY,
        "workers": 1, "retries": 0, "redirects": False,
        "allowed_host": HOST, "allowed_paths": sorted(PATHS | {"/public/clsno_list.js"}),
        "database_status": "not_checked", "source_status": "not_verified",
        "network_requests": 0,
    }


def protected_paths():
    data = Path(config.DATA_DIR)
    return [data / "courses.db", data / "history_courses.db", data / "course_cache.db",
            data / "crawl_trials/1151-3YnmChAt/course_cache.db",
            data / "demo_trials/1151-Y0waLzkm/course_cache.db"]


def validate_target(database):
    target = Path(database).resolve(strict=True)
    if not target.is_file():
        raise ValueError("target database is not a file")
    for protected in protected_paths():
        if target == protected.resolve() or (protected.exists() and os.path.samefile(target, protected)):
            raise ValueError("protected database cannot be a batch target")
    return target


class BatchStore(CourseStore):
    """Recheck the authorized target before and after every DB connection."""
    def __init__(self, target):
        super().__init__(str(target))
        info = os.stat(target)
        self._identity = (info.st_dev, info.st_ino)

    def _check_target(self):
        target = validate_target(self.db_path)
        info = os.stat(target)
        if target != Path(self.db_path) or (info.st_dev, info.st_ino) != self._identity:
            raise ValueError("batch target was replaced")

    def _connect_existing(self, mode):
        self._check_target()
        conn = super()._connect_existing(mode)
        try:
            self._check_target()
            return conn
        except BaseException:
            conn.close()
            raise


def validate_url(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
        if (parsed.scheme != "https" or parsed.hostname != HOST or port not in (None, 443)
                or parsed.username is not None or parsed.password is not None or parsed.fragment):
            raise ValueError("unexpected origin")
        if parsed.path == "/public/clsno_list.js":
            if parsed.query:
                raise ValueError("unexpected class-list query")
            return {}
        if parsed.path not in PATHS:
            raise ValueError("unexpected path")
        pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
        query = dict(pairs)
        if len(query) != len(pairs) or set(query) not in ({"sem", "clsno"}, {"sem", "clsno", "_p"}):
            raise ValueError("unexpected or duplicate query parameters")
        if not SEMESTER.fullmatch(query["sem"]) or not CLASS_CODE.fullmatch(query["clsno"]):
            raise ValueError("invalid semester or class code")
        if "_p" in query and (not re.fullmatch(r"[1-9][0-9]*", query["_p"])
                              or not 2 <= int(query["_p"]) <= 500):
            raise ValueError("invalid page")
        return query
    except ValueError as exc:
        raise BatchError("invalid_url", f"URL rejected: {exc}") from exc


class NoRedirectSession(requests.Session):
    def resolve_redirects(self, *_args, **_kwargs):
        # Requests otherwise prepares Response.next even with redirects
        # disabled, consuming the entire 3xx body before our size guard.
        return iter(())


class StrictTransport:
    """One budget and monotonic limiter shared by every request in a batch."""
    def __init__(self, max_requests, *, client=None, clock=time.monotonic, sleep=time.sleep,
                 body_callback=None, interval=INTERVAL):
        if type(max_requests) is not int or max_requests < 1:
            raise ValueError("invalid request budget")
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval < 0:
            raise ValueError("interval must be non-negative and finite")
        self.max_requests = max_requests
        self.interval = interval
        self.requests = 0
        self.last_started = None
        self.last_response = None
        self._client = client
        self._clock = clock
        self._sleep = sleep
        self.body_callback = body_callback

    def _session(self):
        if self._client is None:
            session = NoRedirectSession()
            session.trust_env = False
            session.headers.update({"User-Agent": "nutcCourseSelection-batch/1.0",
                                    "Accept-Encoding": "identity"})
            session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
            self._client = session
        return self._client

    def get(self, url):
        validate_url(url)
        if self.requests >= self.max_requests:
            raise BatchError("budget_exhausted", "request budget exhausted")
        session = self._session()
        if self.last_started is not None:
            remaining = self.interval - (self._clock() - self.last_started)
            while remaining > 0:
                self._sleep(remaining)
                remaining = self.interval - (self._clock() - self.last_started)
        self.last_started = self._clock()
        self.requests += 1
        self.last_response = {
            "sequence": self.requests,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "started_monotonic": self.last_started,
            "status": None,
            "bytes_read": None,
            "sha256": None,
        }
        try:
            with session.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True) as response:
                self.last_response["status"] = response.status_code
                self.last_response["bytes_read"] = 0
                if response.status_code != 200:
                    raise BatchError("http_error", f"HTTP {response.status_code}")
                encoding = response.headers.get("Content-Encoding", "").strip().lower()
                if encoding not in ("", "identity"):
                    raise BatchError("source_error", "compressed response rejected")
                length = response.headers.get("Content-Length")
                if length is not None:
                    if not length.isdecimal():
                        raise BatchError("source_error", "invalid content length")
                    if int(length) > MAX_BODY:
                        raise BatchError("response_too_large", "response exceeds 4 MiB")
                body = bytearray()
                for chunk in response.iter_content(chunk_size=16384):
                    self.last_response["bytes_read"] += len(chunk)
                    if len(body) + len(chunk) > MAX_BODY:
                        raise BatchError("response_too_large", "response exceeds 4 MiB")
                    body.extend(chunk)
                if self.body_callback is not None and length is not None and len(body) != int(length):
                    raise BatchError("source_error", "response length does not match Content-Length")
                self.last_response["sha256"] = hashlib.sha256(body).hexdigest()
                if self.body_callback is not None:
                    try:
                        self.body_callback(url, response.status_code, bytes(body),
                                           self.last_response["bytes_read"],
                                           self.last_response["sha256"])
                    except BatchError as exc:
                        if exc.code == "capture_failed":
                            raise
                        raise BatchError("capture_failed",
                                         f"capture_failed: {type(exc).__name__}") from exc
                    except (Exception, KeyboardInterrupt) as exc:
                        raise BatchError("capture_failed",
                                         f"capture_failed: {type(exc).__name__}") from exc
                text = bytes(body).decode("utf-8", errors="strict")
                folded = text.casefold()
                if any(marker in folded for marker in ("captcha", "驗證碼", "access denied",
                                                        "系統發生錯誤", "challenge", "cf-chl",
                                                        "人機驗證", "機器人驗證")):
                    raise BatchError("source_error", "source error or verification challenge")
                return text
        except BatchError:
            raise
        except requests.ReadTimeout as exc:
            raise BatchError("read_timeout", f"{type(exc).__name__}: {exc}") from exc
        except requests.ConnectionError as exc:
            # Requests wraps a streaming urllib3 read timeout in ConnectionError.
            code = "read_timeout" if len(exc.args) == 1 and isinstance(exc.args[0], ReadTimeoutError) else "http_error"
            raise BatchError(code, f"{type(exc).__name__}: {exc}") from exc
        except (requests.RequestException, UnicodeError, OSError) as exc:
            raise BatchError("http_error", f"{type(exc).__name__}: {exc}") from exc

    def close(self):
        if self._client is not None:
            self._client.close()


class PendingSourceEvidence:
    def require_ready(self):
        raise BatchError("pending_source_verification",
                         "independent semester, class and division evidence is not verified")


class SourceConsistency:
    """Check response/request consistency, never independent source identity."""
    def require_ready(self):
        pass

    def validate_assignment(self, text, sem, division, classes):
        # BatchCrawler has already parsed and validated the exact assignment.
        pass

    def validate_page(self, html, sem, division, clsno):
        soup = BeautifulSoup(html, "html.parser")
        selected = [option.get("value", "").strip()
                    for select in soup.select('select#sem, select[name="sem"]')
                    for option in select.select("option[selected]")]
        if any(value != sem for value in selected):
            raise CrawlerError("selected semester differs")
        initial = re.findall(
            r"""\$\(\s*(['"]):input\[name=(['"])sem\2\]\1\s*\)\s*"""
            r"""\.val\(\s*(['"])(.*?)\3\s*\)""", html)
        if any(value != sem for _, _, _, value in initial):
            raise CrawlerError("form initialization semester differs")
        prefixes = re.findall(r"""var\s+sem\s*=\s*['"](D[12])_['"]\s*\+\s*optSem""", html)
        if any(value != config.DIVISIONS[division]["clsno_prefix"] for value in prefixes):
            raise CrawlerError("form division differs")
        details = re.findall(r"""course_details\.aspx\?([^'"\s<>]+)""", unescape(html), re.I)
        for query in details:
            pairs = parse_qsl(query, keep_blank_values=True)
            terms = [value for key, value in pairs if key.lower() == "sem"]
            if terms != [sem]:
                raise CrawlerError("detail link semester differs or missing")


class BatchCrawler(NutcCrawler):
    """Reuse crawl_observations with a strict, shared transport and evidence gate."""
    def __init__(self, sem, division, transport, evidence, metrics):
        # Do not construct the normal crawler's Session or change its defaults.
        self.sem, self.division = sem, division
        self.transport, self.evidence, self.metrics = transport, evidence, metrics
        self._current_class = None
        self._classes = set()

    def fetch_class_list(self):
        text = self.transport.get(config.clsno_list_url())
        key = f"{config.DIVISIONS[self.division]['clsno_prefix']}_{self.sem}"
        pattern = re.compile(r"g_Clsno\s*\[\s*(['\"])" + re.escape(key) + r"\1\s*\]")
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise CrawlerError("class assignment missing or duplicated")
        remainder = text[matches[0].end():]
        assignment = re.match(r"\s*=\s*", remainder)
        if not assignment:
            raise CrawlerError("invalid class assignment")
        try:
            data, end = json.JSONDecoder().raw_decode(remainder[assignment.end():])
        except ValueError as exc:
            raise CrawlerError("invalid class assignment JSON") from exc
        if not re.match(r"\s*;", remainder[assignment.end() + end:]) or not isinstance(data, list) or not data:
            raise CrawlerError("invalid or empty class assignment")
        classes = []
        for item in data:
            if (not isinstance(item, list) or len(item) != 2 or
                    not isinstance(item[0], str) or not CLASS_CODE.fullmatch(item[0]) or
                    not isinstance(item[1], str) or not item[1].strip()):
                raise CrawlerError("invalid class entry")
            classes.append((item[0], item[1]))
        if len({code for code, _ in classes}) != len(classes):
            raise CrawlerError("duplicate class code")
        self.evidence.validate_assignment(text, self.sem, self.division, classes)
        self._classes = {code for code, _ in classes}
        self.metrics["class_count"] += len(classes)
        return classes

    def _get(self, url):
        query = validate_url(url)
        if (urlsplit(url).path != config.DIVISIONS[self.division]["list_path"]
                or query.get("sem") != self.sem or query.get("clsno") not in self._classes):
            raise CrawlerError("request context differs from class assignment")
        if self._current_class != query["clsno"]:
            if self._current_class is not None:
                self.metrics["verified_classes"] += 1
            self._current_class = query["clsno"]
        html = self.transport.get(url)
        self.metrics["page_count"] += 1
        self.evidence.validate_page(html, self.sem, self.division, query["clsno"])
        soup = BeautifulSoup(html, "html.parser")
        controls = soup.select("div.page")
        if len(controls) != 1:
            raise CrawlerError("pagination controls missing or ambiguous")
        for link in controls[0].find_all("a"):
            href = link.get("href")
            if not href:
                raise CrawlerError("missing pagination URL")
            destination = urljoin(url, href)
            # Page one can be represented either without _p or by _p=1.
            parts = urlsplit(destination)
            pairs = parse_qsl(parts.query, keep_blank_values=True)
            if len({key for key, _ in pairs}) != len(pairs):
                raise CrawlerError("duplicate pagination parameter")
            if ("_p", "1") in pairs:
                destination = urlunsplit(parts._replace(query=urlencode(
                    [(k, v) for k, v in pairs if k != "_p"])))
            context = validate_url(destination)
            if (urlsplit(destination).path != config.DIVISIONS[self.division]["list_path"]
                    or context.get("sem") != self.sem or context.get("clsno") != query["clsno"]):
                raise CrawlerError("pagination context differs")
        links = [a for a in controls[0].find_all("a") if "下一頁" in a.get_text(strip=True)]
        if len(links) > 1:
            raise CrawlerError("ambiguous next page")
        if bool(links) != has_next_page(html):
            raise CrawlerError("unrecognized next page link")
        if links:
            href = links[0].get("href")
            if not href:
                raise CrawlerError("missing next page URL")
            following = urljoin(url, href)
            next_query = validate_url(following)
            expected = {**query, "_p": str(int(query.get("_p", "1")) + 1)}
            if urlsplit(following).path != urlsplit(url).path or next_query != expected:
                raise CrawlerError("next page context differs")
        return html

    def crawl_observations(self):
        try:
            rows = super().crawl_observations()
        except (Exception, KeyboardInterrupt) as exc:
            self.metrics["_failure_code"] = getattr(exc, "code", type(exc).__name__)
            raise
        if self._current_class is not None:
            self.metrics["verified_classes"] += 1
        return rows


def _entry(semester):
    return {"semester": semester, "status": "not_started", "job_id": None, "snapshot_id": None,
            "started_at": None, "finished_at": None, "http_requests": 0,
            "class_count": None, "verified_classes": None, "page_count": None,
            "observations": None, "selectable": None, "ambiguous": None,
            "parse_errors": None, "failure_code": None, "reason": None,
            "source_identity": "unverified", "source_consistency": "not_checked"}


def _batch_failure(entries, exc):
    entry = next((item for item in entries if item["status"] == "not_started"), None)
    if entry is not None:
        entry.update(status="failed", started_at=now(), finished_at=now(),
                     failure_code=getattr(exc, "code", type(exc).__name__),
                     reason=str(exc) or type(exc).__name__)


def execute(database, semesters, max_requests, *, confirmed=False, accept_source_identity_limitations=False,
            transport=None, evidence=None):
    """Execute one serialized batch. Injectable collaborators are for offline tests."""
    plan(semesters, max_requests, database)
    if confirmed is not True:
        raise ValueError("explicit school request confirmation required")
    entries = [_entry(s) for s in semesters]
    transport = transport if transport is not None else StrictTransport(max_requests)
    if transport.max_requests != max_requests:
        raise ValueError("transport budget differs from approved budget")
    consistency_mode = accept_source_identity_limitations is True and evidence is None
    evidence = evidence if evidence is not None else (
        SourceConsistency() if consistency_mode else PendingSourceEvidence())
    lock = CollectorLock()
    try:
        lock.acquire()
    except (Exception, KeyboardInterrupt) as exc:
        _batch_failure(entries, exc)
    else:
        try:
            target = validate_target(database)
            store = BatchStore(target)
            if store.running_jobs():
                raise BatchError("running_job", "a job is running; inspect and recover manually")
            for entry in entries:
                semester = entry["semester"]
                entry["started_at"] = now()
                before = transport.requests
                metrics = {"class_count": 0, "verified_classes": 0, "page_count": 0}
                try:
                    snapshots = store.verified_snapshots(semester)
                    if snapshots:
                        snap = snapshots[-1]
                        entry.update(status="skipped", job_id=snap["job_id"],
                                     snapshot_id=snap["snapshot_id"], observations=snap["count"],
                                     selectable=snap["quality"]["selectable"],
                                     ambiguous=snap["quality"]["ambiguous"],
                                     parse_errors=snap["parse_error_count"])
                    else:
                        # Fail before job creation or network until source evidence is established.
                        evidence.require_ready()
                        job = store.start_job(semester, now())
                        if job is None:
                            raise BatchError("running_job", "another update is running")
                        entry["job_id"] = job
                        factory = lambda sem, division: BatchCrawler(sem, division, transport, evidence, metrics)
                        CourseCacheService(store, factory)._run_update(job, semester)
                        job_result = store.get_job(job)
                        if not job_result or job_result["status"] != "succeeded":
                            reason = job_result["error"] if job_result else "job unavailable"
                            code = (metrics.get("_failure_code", "collection_failed")
                                    if job_result and job_result["status"] == "failed" else "storage_error")
                            raise BatchError(code,
                                             reason or "job did not succeed")
                        matches = [s for s in store.verified_snapshots(semester) if s["job_id"] == job]
                        if len(matches) != 1:
                            raise BatchError("storage_error", "new snapshot cannot be verified")
                        snap = matches[0]
                        entry.update(status="succeeded", snapshot_id=snap["snapshot_id"],
                                     observations=snap["count"], selectable=snap["quality"]["selectable"],
                                     ambiguous=snap["quality"]["ambiguous"],
                                     parse_errors=snap["parse_error_count"])
                        if consistency_mode:
                            entry["source_consistency"] = "passed"
                except (Exception, KeyboardInterrupt) as exc:
                    entry.update(status="failed", failure_code=getattr(exc, "code", type(exc).__name__),
                                 reason=str(exc) or type(exc).__name__)
                    if consistency_mode and entry["job_id"] is not None:
                        entry["source_consistency"] = "failed"
                    if isinstance(exc, KeyboardInterrupt):
                        break
                    break
                finally:
                    entry["finished_at"] = now()
                    entry["http_requests"] = transport.requests - before
                    if entry["job_id"] is not None and entry["status"] != "skipped":
                        entry.update({k: metrics[k] for k in ("class_count", "verified_classes", "page_count")})
                        if entry["status"] == "failed":
                            try:
                                entry.update(store.job_observation_statistics(entry["job_id"]))
                            except Exception as exc:
                                # An unknown storage state must never be treated as a skippable timeout.
                                entry.update(failure_code="storage_error",
                                             reason=f"job statistics unavailable: {type(exc).__name__}: {exc}")
        except (Exception, KeyboardInterrupt) as exc:
            _batch_failure(entries, exc)
        finally:
            lock.release()
    transport.close()
    counts = {status: sum(e["status"] == status for e in entries)
              for status in ("succeeded", "skipped", "failed", "not_started")}
    return {"requested_semesters": list(semesters), "semesters": entries, **counts,
            "total_requests": transport.requests, "remaining_budget": max_requests - transport.requests,
            "source_identity": "unverified",
            "source_consistency": ("failed" if any(e["source_consistency"] == "failed" for e in entries)
                                   else "passed" if all(e["source_consistency"] == "passed" for e in entries)
                                   else "not_checked"),
            "overall_result": "failed" if counts["failed"] or counts["not_started"] else "succeeded"}


def schedule(database, semesters, per_semester_requests, total_requests, report_dir, *,
             confirmed=False, accept_source_identity_limitations=False, sleep=time.sleep):
    """Run individual batches, continuing only after a recorded read timeout."""
    plan(semesters, per_semester_requests, database)
    if per_semester_requests > 600 or type(total_requests) is not int or total_requests < 1:
        raise ValueError("invalid per-semester or total request budget")
    if confirmed is not True or accept_source_identity_limitations is not True:
        raise ValueError("school requests and source identity limitations must both be accepted")
    entries = []
    used = 0
    consecutive_timeouts = 0
    stop_reason = None
    request_count_complete = True
    unknown_semester = None
    for sem in semesters:
        remaining = total_requests - used
        if remaining <= 0:
            stop_reason = "budget_exhausted"
            break
        budget = min(per_semester_requests, remaining)
        path = Path(report_dir) / f"batch-{sem}.json"
        execution_started = False
        result_received = False
        try:
            # Reserve the report before any request; never overwrite old records.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as report:
                execution_started = True
                result = execute(database, [sem], budget, confirmed=True,
                                 accept_source_identity_limitations=True)
                result_received = True
                entry = result["semesters"][0]
                entries.append(entry)
                used += result["total_requests"]
                json.dump(result, report, ensure_ascii=False, indent=2)
                report.write("\n")
        except (Exception, KeyboardInterrupt) as exc:
            request_count_complete = not execution_started or result_received
            if not request_count_complete:
                unknown_semester = sem
            stop_reason = f"report_or_execution_error: {type(exc).__name__}: {exc}"
            break
        if entry["status"] == "failed":
            if entry["failure_code"] != "read_timeout":
                stop_reason = entry["failure_code"] or "collection_failed"
                break
            consecutive_timeouts += 1
            if consecutive_timeouts >= 2:
                stop_reason = "consecutive_read_timeouts"
                break
        elif entry["status"] == "succeeded":
            consecutive_timeouts = 0
        elif entry["status"] != "skipped":
            stop_reason = "unexpected_status"
            break
        if sem != semesters[-1] and used < total_requests:
            sleep(60.0 if entry["status"] == "failed" else INTERVAL)
    counts = {status: sum(e["status"] == status for e in entries)
              for status in ("succeeded", "skipped", "failed")}
    return {"requested_semesters": list(semesters), "semesters": entries, **counts,
            "not_started": len(semesters) - len(entries) - int(unknown_semester is not None),
            "unknown_semester": unknown_semester,
            "total_requests": used if request_count_complete else None,
            "remaining_budget": total_requests - used if request_count_complete else None,
            "stop_reason": stop_reason,
            "overall_result": "failed" if stop_reason or counts["failed"] else "succeeded"}

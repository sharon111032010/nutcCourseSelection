"""Opt-in, serialized historical collection; independent source identity is unknown."""
import json
import math
import os
import re
import stat
from pathlib import Path

from backend import config
from backend.batch_collect import (BatchCrawler, BatchError, BatchStore, CLASS_CODE,
                                   SEMESTER, SourceConsistency, StrictTransport,
                                   validate_target)
from backend.collector_lock import CollectorLock
from backend.services.course_service import CourseCacheService, now


def settings(env):
    cron = env.get("AUTO_COLLECT_CRON", "0 3 * * 2")
    fields = cron.split()
    if len(fields) != 5:
        raise ValueError("cron must have five numeric fields")
    for field, (low, high) in zip(fields, ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))):
        for part in field.split(","):
            match = re.fullmatch(r"(\*|[0-9]+(?:-[0-9]+)?)(?:/([0-9]+))?", part)
            if not match or (match[2] is not None and int(match[2]) < 1):
                raise ValueError("invalid cron field")
            base = match[1]
            step = int(match[2]) if match[2] is not None else None
            if base != "*":
                bounds = [int(n) for n in base.split("-")]
                if any(n < low or n > high for n in bounds) or bounds != sorted(bounds):
                    raise ValueError("cron value out of range")
                if step is not None and len(bounds) != 2:
                    raise ValueError("cron step requires a wildcard or range")
                span = bounds[-1] - bounds[0] + 1
            else:
                span = high - low + 1
            if step is not None and step > span:
                raise ValueError("cron step out of range")
    try:
        interval = float(env.get("AUTO_COLLECT_INTERVAL_SECONDS", "2"))
    except ValueError as exc:
        raise ValueError("invalid interval") from exc
    if not math.isfinite(interval) or interval < 0:
        raise ValueError("interval must be non-negative and finite")
    raw = env.get("AUTO_COLLECT_MAX_REQUESTS", "1000")
    if not re.fullmatch(r"[0-9]+", raw) or int(raw) < 1:
        raise ValueError("max requests must be a positive integer")
    return {"cron": cron, "timezone": "Asia/Taipei", "interval_seconds": interval,
            "max_requests": int(raw), "workers": 1, "retries": 0,
            "redirects": False, "scheduler_enabled": False,
            "legacy_per_semester_limit": 600, "per_semester_limit": None}


def candidates(text):
    """Accept only standalone literal assignments and simple declarations."""
    cleaned = []
    i = 0
    quote = None
    while i < len(text):
        char = text[i]
        if quote:
            cleaned.append(char)
            if char == "\\":
                i += 1
                if i >= len(text):
                    raise ValueError("unterminated string")
                cleaned.append(text[i])
            elif char == quote:
                quote = None
            elif char in "\r\n":
                raise ValueError("unterminated string")
        elif char in "'\"":
            quote = char
            cleaned.append(char)
        elif char == "`":
            raise ValueError("template strings are unsupported")
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            cleaned.append("\n")
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end < 0:
                raise ValueError("unterminated comment")
            cleaned.append(" " + "\n" * text[i:end + 2].count("\n"))
            i = end + 2
            continue
        else:
            cleaned.append(char)
        i += 1
    if quote:
        raise ValueError("unterminated string")
    # The source also declares D3/D4; parse those strictly but only D1/D2
    # participate in the supported day/night semester decision.
    pattern = re.compile(r"""g_Clsno\s*\[\s*(['"])(D[1-4])_([0-9]{2,3}[12])\1\s*\]\s*=\s*""")
    found = {}
    declared = False
    for line in "".join(cleaned).splitlines():
        line = line.strip()
        if not line:
            continue
        if re.fullmatch(r"var\s+g_Clsno\s*=\s*(?:\{\}|\[\]|new\s+Array\(\))\s*;", line):
            if declared or found:
                raise ValueError("unexpected discovery declaration")
            declared = True
            continue
        match = pattern.match(line)
        if not match:
            raise ValueError("unsupported discovery statement")
        prefix, sem = match[2], match[3]
        key = (sem, prefix)
        if key in found:
            raise ValueError("duplicate candidate assignment")
        rest = line[match.end():]
        try:
            rows, end = json.JSONDecoder().raw_decode(rest)
        except ValueError as exc:
            raise ValueError("invalid candidate JSON") from exc
        if not re.fullmatch(r"\s*;\s*", rest[end:]) or not isinstance(rows, list):
            raise ValueError("invalid candidate assignment")
        if any(not isinstance(row, list) or len(row) != 2 or
               not isinstance(row[0], str) or not CLASS_CODE.fullmatch(row[0]) or
               not isinstance(row[1], str) or not row[1].strip() for row in rows):
            raise ValueError("invalid candidate class")
        if len({row[0] for row in rows}) != len(rows):
            raise ValueError("duplicate candidate class")
        found[key] = rows
    terms = sorted({sem for sem, prefix in found if prefix in ("D1", "D2")}, key=int)
    if not terms:
        raise ValueError("no candidate semesters")
    latest = terms[-1]
    historical = [sem for sem in terms if int(sem) >= 1001 and int(sem) < int(latest)
                  and found.get((sem, "D1")) and found.get((sem, "D2"))]
    return terms, latest, historical, found


class DiscoveryConsistency(SourceConsistency):
    def __init__(self, found):
        self.found = found

    def validate_assignment(self, text, sem, division, classes):
        _, _, _, current = candidates(text)
        # A change in the discovery file requires a new round, not a mixed snapshot.
        if current != self.found:
            raise BatchError("discovery_changed", "class-list discovery changed during round")
        prefix = config.DIVISIONS[division]["clsno_prefix"]
        if [list(item) for item in classes] != current.get((sem, prefix)):
            raise BatchError("discovery_changed", "class assignment changed")


def auto_database(database):
    directory = Path(os.path.abspath(Path(config.DATA_DIR) / "auto_collection"))
    original = Path(os.path.abspath(database))
    if directory.resolve() != directory:
        raise ValueError("auto-collection directory must not be symlinked")
    if original.parent != directory or original.resolve() != original or original.suffix != ".db":
        raise ValueError("database must be a direct .db file in data/auto_collection without symlinks")
    return original


def marker_path(database):
    return database.with_name(database.name + ".auto-collect.json")


def check_marker(database):
    database = auto_database(database)
    info = os.stat(database, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("auto-collection target must be a regular file without hard links")
    fd = os.open(marker_path(database), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        marker_info = os.fstat(stream.fileno())
        if not stat.S_ISREG(marker_info.st_mode) or marker_info.st_nlink != 1:
            raise ValueError("isolation marker must be a regular file without hard links")
        marker = json.load(stream)
    if marker != {"format": 1, "device": info.st_dev, "inode": info.st_ino}:
        raise ValueError("database is not the isolated cache created by auto_collect init")


def validate_auto_target(database):
    database = auto_database(database)
    check_marker(database)
    target = validate_target(database)
    protected = Path(config.DATA_DIR) / "demo_release/demo-20261210-b/course_cache.db"
    if target == protected.resolve() or (protected.exists() and os.path.samefile(target, protected)):
        raise ValueError("protected demo database cannot be an auto-collection target")
    if os.stat(target).st_nlink != 1:
        raise ValueError("auto-collection target must not have hard links")
    return target


class AutoStore(BatchStore):
    def _check_target(self):
        super()._check_target()
        validate_auto_target(self.db_path)

    def finish_job(self, job_id, observations, report, finished_at, error=None):
        report = {**report, "auto_collection": {
            "source_identity": "unverified",
            "source_consistency": "failed" if error else "passed",
        }}
        return super().finish_job(job_id, observations, report, finished_at, error=error)


def run(database, report_path, options, *, confirmed=False, transport=None):
    """One round. Report is append-only JSONL, reserved exclusively before requests."""
    if confirmed is not True:
        raise ValueError("explicit school request confirmation required")
    maximum = options["max_requests"]
    interval = options["interval_seconds"]
    if type(maximum) is not int or maximum < 1 or isinstance(interval, bool) or not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval < 0:
        raise ValueError("invalid transport configuration")
    if transport is None:
        transport = StrictTransport(maximum, interval=interval)
    if transport.max_requests != maximum or transport.requests != 0:
        raise ValueError("transport budget or initial count mismatch")
    fd = os.open(report_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    result = {"status": "failed", "source_identity": "unverified", "entries": [],
              "total_requests": None, "stop_reason": None}
    with os.fdopen(fd, "w", encoding="utf-8") as report:
        def record(event):
            report.write(json.dumps(event, ensure_ascii=False) + "\n")
            report.flush()
            os.fsync(report.fileno())

        try:
            record({"event": "start", "at": now(), "config": options,
                    "source_identity": "unverified"})
            with CollectorLock():
                store = AutoStore(validate_auto_target(database))
                store._check_target()
                if store.running_jobs():
                    raise BatchError("running_job", "running job requires manual recovery")
                text = transport.get(config.clsno_list_url())
                terms, latest, historical, found = candidates(text)
                result.update(candidates=terms, latest_candidate=latest, historical=historical)
                record({"event": "discovery", "candidates": terms, "latest_candidate": latest,
                        "latest_status": "discovered_not_collected", "historical": historical,
                        "source_identity": "unverified", "requests": transport.requests})
                evidence = DiscoveryConsistency(found)
                for sem in historical:
                    before = transport.requests
                    entry = {"semester": sem, "source_identity": "unverified",
                             "source_consistency": "not_checked"}
                    result["entries"].append(entry)
                    snapshots = store.verified_snapshots(sem)
                    if snapshots:
                        entry.update(status="skipped", reason="existing_successful_snapshot",
                                     job_id=snapshots[-1]["job_id"],
                                     snapshot_id=snapshots[-1]["snapshot_id"])
                    else:
                        job = store.start_job(sem, now())
                        if job is None:
                            raise BatchError("running_job", "another update is running")
                        entry["job_id"] = job
                        metrics = {"class_count": 0, "verified_classes": 0, "page_count": 0}
                        factory = lambda sem, division: BatchCrawler(sem, division, transport, evidence, metrics)
                        CourseCacheService(store, factory)._run_update(job, sem)
                        job_result = store.get_job(job)
                        if not job_result or job_result["status"] not in ("succeeded", "failed"):
                            raise BatchError("storage_error", "job outcome unavailable")
                        if job_result["status"] == "failed":
                            code = metrics.get("_failure_code", "storage_error")
                            if code == "storage_error" and job_result["error"] in (
                                    "day: no validated rows", "night: no validated rows"):
                                code = "empty_division"
                            entry.update(status="failed", source_consistency="failed",
                                         failure_code=code, reason=job_result["error"])
                            entry["http_requests"] = transport.requests - before
                            record({"event": "semester", **entry})
                            if code != "empty_division":
                                raise BatchError(code, job_result["error"] or code)
                            continue
                        matches = [s for s in store.verified_snapshots(sem) if s["job_id"] == job]
                        if len(matches) != 1:
                            raise BatchError("storage_error", "new snapshot cannot be verified")
                        snapshot = matches[0]
                        entry.update(status="collected", source_consistency="passed",
                                     snapshot_id=snapshot["snapshot_id"])
                        # Record the proof before the publication side effect.
                        entry["http_requests"] = transport.requests - before
                        record({"event": "semester_collected", **entry})
                        try:
                            version = store.publish(sem, snapshot["snapshot_id"], 0,
                                                    "auto_collect", "historical; source identity unverified", now())
                        except ValueError as exc:
                            if str(exc) != "all candidates are ambiguous; publication refused":
                                raise
                            entry.update(status="failed", failure_code="all_candidates_ambiguous",
                                         reason=str(exc))
                            record({"event": "semester", **entry})
                            raise BatchError("all_candidates_ambiguous", str(exc)) from exc
                        entry.update(status="published", publication_version=version)
                    entry["http_requests"] = transport.requests - before
                    record({"event": "semester", **entry})
                result["status"] = ("failed" if any(e["status"] == "failed" for e in result["entries"])
                                    else "succeeded")
        except (Exception, KeyboardInterrupt) as exc:
            result["stop_reason"] = getattr(exc, "code", type(exc).__name__)
            result["error"] = str(exc) or type(exc).__name__
        finally:
            result["total_requests"] = transport.requests
            result["remaining_budget"] = maximum - transport.requests
            try:
                record({"event": "finish", **result})
            finally:
                transport.close()
    return result

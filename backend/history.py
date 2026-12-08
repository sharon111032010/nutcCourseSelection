"""Collect verified, public general-education history into a separate database."""

import argparse
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from backend.history_collector import CollectionError, HistoryCrawler, RateLimit
from backend.history_store import DB_PATH, HistoryStore

AUTHORIZED_SEMESTERS = {"1121", "1122", "1131", "1132", "1141", "1142"}


def now():
    return datetime.now(timezone.utc).isoformat()


def parse_failed(row):
    clean, raw = row["clean"], row["raw"]
    return (clean["parsed"]["parse_error"] or clean["hours"] is None
            or clean["credits"] is None
            or (bool(raw["students_raw"]) and clean["students"] is None))


def merge_offerings(rows, fetched_at):
    """Preserve each observed row and its class; do not infer identities."""
    offerings = {}
    for row in rows:
        clean = row["clean"]
        course_id = clean["course_id"]
        cls = {"division": clean["division"], "code": clean["class_name"], "name": clean["class_name"]}
        existing = offerings.get(course_id)
        if existing is None:
            existing = {
                "raw": {"source_rows": []},
                "clean": clean,
                "classes": [],
                "source_url": clean["source_url"],
                "fetched_at": fetched_at,
                "validation_status": "verified",
                "parse_status": "error" if parse_failed(row) else "ok",
            }
            offerings[course_id] = existing
        else:
            first = existing["clean"]
            # A reused identifier with conflicting data is not safely deduplicable.
            for key in ("division", "ccid", "course_name", "teacher", "group", "type", "hours", "credits", "students", "parsed"):
                if first[key] != clean[key]:
                    raise CollectionError("partial", f"課程代碼 {course_id} 的 {key} 不一致，無法安全合併")
        if cls not in existing["classes"]:
            existing["classes"].append(cls)
        if parse_failed(row):
            existing["parse_status"] = "error"
        existing["raw"]["source_rows"].append({"data": row["raw"], "list_url": row["list_url"]})
    return list(offerings.values())


def _progress(division, page, count, total):
    print(f"  {division} 第 {page} 頁：{count}/{total}", file=sys.stderr, flush=True)


def collect_one(semester, limiter, dry_run=False, store=None):
    started = now()
    clock = time.monotonic()
    crawler = HistoryCrawler(semester, limiter=limiter)
    report = {"semester": semester, "started_at": started}
    status = "complete"
    error = None
    offerings = []
    try:
        rows = crawler.collect(progress=_progress)
        offerings = merge_offerings(rows, now())
    except CollectionError as exc:
        status, error = exc.status, str(exc)
    except Exception as exc:
        status, error = "partial", f"{type(exc).__name__}: {exc}"
    finished = now()
    report.update({
        "finished_at": finished,
        "duration_seconds": round(time.monotonic() - clock, 2),
        "http_requests": crawler.requests,
        "http_successes": crawler.http_successes,
        "http_errors": crawler.http_errors,
        "raw_rows": len(crawler.rows),
        "observed_course_ids": len({row["clean"]["course_id"] for row in crawler.rows}),
        "offerings": len(offerings) if status == "complete" else None,
        "parse_errors": sum(1 for row in crawler.rows if parse_failed(row)),
        "missing_students": sum(1 for row in crawler.rows if row["clean"]["students"] is None),
        "missing_teacher": sum(1 for row in crawler.rows if not row["clean"]["teacher"]),
        "no_schedule": sum(1 for row in crawler.rows if row["clean"]["parsed"]["no_schedule"]),
        "verified_divisions": crawler.verified_divisions,
        "semester_validation": "verified" if status == "complete" else "failed" if status == "validation_failed" else "incomplete",
        "status": status,
        "error": error,
        "sqlite": "dry_run" if dry_run else "not_written",
    })
    if not dry_run:
        try:
            if status == "complete":
                store.save_snapshot(semester, offerings, finished, started_at=started,
                                    validation_status="verified",
                                    parse_status="warnings" if report["parse_errors"] else "ok",
                                    details={**report, "sqlite": "written"})
                report["sqlite"] = "written"
            else:
                store.record_failed_run(semester, error, finished, started_at=started,
                                        validation_status=report["semester_validation"],
                                        parse_status="incomplete",
                                        details={**report, "sqlite": "failure_recorded"})
                report["sqlite"] = "failure_recorded"
        except Exception as exc:
            report["status"] = "storage_error"
            report["error"] = f"SQLite 寫入失敗：{type(exc).__name__}: {exc}"
            report["sqlite"] = "failed"
            try:
                store.record_failed_run(semester, report["error"], now(), started_at=started, details=report)
            except Exception:
                pass
    return report


def summary():
    if not os.path.exists(DB_PATH):
        print("尚無歷史資料庫。")
        return
    # Read only: summary must not create or update a database.
    uri = Path(DB_PATH).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        rows = conn.execute(
            "SELECT s.semester, s.snapshot_key, COUNT(o.id) FROM snapshots s "
            "LEFT JOIN offerings o ON o.snapshot_id=s.id "
            "GROUP BY s.id ORDER BY s.semester, s.snapshot_key"
        ).fetchall()
    for semester, key, count in rows:
        print(f"{semester}\t{key}\t{count}")
    if not rows:
        print("尚無成功快照。")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--semesters", nargs="+", help="學期代碼，例：1131 1132")
    parser.add_argument("--dry-run", action="store_true", help="驗證但不建立或寫入資料庫")
    parser.add_argument("--summary", action="store_true", help="列出已儲存學期與開課數")
    args = parser.parse_args(argv)
    if args.summary:
        if args.semesters or args.dry_run:
            parser.error("--summary 不能與其他選項併用")
        summary()
        return 0
    if not args.semesters:
        parser.error("請指定 --semesters 或 --summary")
    if len(set(args.semesters)) != len(args.semesters):
        parser.error("學期不可重複")
    if not args.dry_run and not set(args.semesters) <= AUTHORIZED_SEMESTERS:
        parser.error("正式蒐集只限 1121、1122、1131、1132、1141、1142")
    limiter = RateLimit()
    store = None if args.dry_run else HistoryStore()
    failed = False
    for semester in args.semesters:
        print(f"蒐集 {semester} ...", file=sys.stderr, flush=True)
        report = collect_one(semester, limiter, args.dry_run, store)
        print(json.dumps(report, ensure_ascii=False), flush=True)
        if report["status"] != "complete":
            failed = True
        # A website limitation or network failure stops the entire run.
        if report["status"] == "http_error":
            print("HTTP 失敗，停止後續學期請求。", file=sys.stderr)
            break
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Local cache administration. No command is invoked by the web application."""
import argparse
import json
import re
import sys

from backend.db import CourseStore
from backend.collector_lock import CollectorLock
from backend.services.course_service import CourseCacheService, now


def main():
    parser = argparse.ArgumentParser(description="Local snapshot administration (trusted operators only)")
    parser.add_argument("--database", required=True, help="existing cache database")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "inspect", "publish", "rollback", "update"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--semester", required=True)
        if name in ("inspect", "publish", "rollback"):
            cmd.add_argument("--snapshot", required=True)
        if name in ("publish", "rollback"):
            cmd.add_argument("--expected-version", type=int, required=True)
            cmd.add_argument("--actor", required=True)
            cmd.add_argument("--reason", required=True)
            cmd.add_argument("--confirm", action="store_true", required=True)
        if name == "update":
            cmd.add_argument("--confirm-school-requests", action="store_true", required=True)
    sub.add_parser("jobs")
    cmd = sub.add_parser("terminate")
    cmd.add_argument("--job", type=int, required=True)
    cmd.add_argument("--actor", required=True)
    cmd.add_argument("--reason", required=True)
    cmd.add_argument("--confirm-worker-stopped", action="store_true", required=True)
    for name in ("batch-preflight", "batch-execute"):
        cmd = sub.add_parser(name, help="offline plan" if name == "batch-preflight" else
                             "authorized collection (source verification pending)")
        cmd.add_argument("--semesters", nargs="+", required=True)
        cmd.add_argument("--max-requests", type=int, required=True)
        if name == "batch-execute":
            cmd.add_argument("--confirm-school-requests", action="store_true", required=True)
            cmd.add_argument("--accept-source-identity-limitations", action="store_true",
                             help="accept unverified independent source identity")
    cmd = sub.add_parser("batch-schedule", help="serial collection with limited read-timeout continuation")
    cmd.add_argument("--semesters", nargs="+", required=True)
    cmd.add_argument("--max-requests-per-semester", type=int, required=True)
    cmd.add_argument("--max-total-requests", type=int, required=True)
    cmd.add_argument("--report-dir", required=True)
    cmd.add_argument("--confirm-school-requests", action="store_true", required=True)
    cmd.add_argument("--accept-source-identity-limitations", action="store_true", required=True)
    args = parser.parse_args()
    if args.command in ("batch-preflight", "batch-execute", "batch-schedule"):
        arguments = [arg.split("=", 1)[0] for arg in sys.argv[1:] if arg.startswith("--")]
        for option in ("--database", "--semesters", "--max-requests", "--confirm-school-requests",
                       "--accept-source-identity-limitations", "--max-requests-per-semester",
                       "--max-total-requests", "--report-dir"):
            if arguments.count(option) > 1:
                parser.error(f"duplicate option: {option}")
    if hasattr(args, "semester") and not re.fullmatch(r"[0-9]{2,3}[12]", args.semester):
        parser.error("invalid semester")
    try:
        if args.command in ("batch-preflight", "batch-execute", "batch-schedule"):
            from backend.batch_collect import execute, plan, schedule
            if args.command == "batch-preflight":
                result = plan(args.semesters, args.max_requests, args.database)
            elif args.command == "batch-schedule":
                result = schedule(args.database, args.semesters, args.max_requests_per_semester,
                                  args.max_total_requests, args.report_dir,
                                  confirmed=args.confirm_school_requests,
                                  accept_source_identity_limitations=args.accept_source_identity_limitations)
            else:
                result = execute(args.database, args.semesters, args.max_requests,
                                 confirmed=args.confirm_school_requests,
                                 accept_source_identity_limitations=args.accept_source_identity_limitations)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 1 if result.get("overall_result") == "failed" else 0
        store = CourseStore(args.database)
        if args.command == "list":
            result = store.list_snapshots(args.semester)
        elif args.command == "inspect":
            result = store.inspect_snapshot(args.semester, args.snapshot)
        elif args.command in ("publish", "rollback"):
            version = store.publish(args.semester, args.snapshot, args.expected_version,
                                    args.actor, args.reason, now())
            result = {"publication_version": version}
        elif args.command == "jobs":
            result = store.running_jobs()
        elif args.command == "terminate":
            store.terminate_job(args.job, args.actor, args.reason, now(), args.confirm_worker_stopped)
            result = {"terminated": args.job}
        else:
            with CollectorLock():
                job = store.start_job(args.semester, now())
                if job is None:
                    raise ValueError("another update is running")
                CourseCacheService(store)._run_update(job, args.semester)
                result = store.get_job(job)
                if result["status"] != "succeeded":
                    raise ValueError(f"update did not succeed: {result}")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(f"administration failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("administration interrupted; inspect running jobs", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

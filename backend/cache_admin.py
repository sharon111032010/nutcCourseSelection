"""Local cache administration. No command is invoked by the web application."""
import argparse
import json
import re
import sys

from backend.db import CourseStore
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
    args = parser.parse_args()
    if hasattr(args, "semester") and not re.fullmatch(r"[0-9]{2,3}[12]", args.semester):
        parser.error("invalid semester")
    store = CourseStore(args.database)
    try:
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Manual entry points only; an external scheduler must invoke the one-shot command."""
import argparse
import json
import os
import uuid
from pathlib import Path

from backend.auto_collect import (auto_database, check_marker, marker_path, run,
                                  settings, validate_auto_target)
from backend.batch_collect import protected_paths
from backend.init_db import initialize


ROOT = Path(__file__).resolve().parents[1]


def local_path(value):
    path = Path(value).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError("path must be inside the repository")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("config", help="offline configuration and external cron template")
    init = sub.add_parser("init", help="create a new isolated empty cache; never overwrite")
    init.add_argument("--database", required=True)
    once = sub.add_parser("once", help="one explicitly authorized collection round")
    once.add_argument("--database", required=True)
    reports = once.add_mutually_exclusive_group(required=True)
    reports.add_argument("--report", help="new JSONL report path")
    reports.add_argument("--report-dir", help="existing directory for uniquely named round reports")
    once.add_argument("--confirm-school-requests", action="store_true", required=True)
    once.add_argument("--accept-source-identity-limitations", action="store_true", required=True)
    args = parser.parse_args()
    try:
        opts = settings(os.environ)
        if args.command == "config":
            result = {**opts, "legacy_per_semester_limit": 600,
                      "per_semester_limit": None,
                      "note": "round budget replaces the legacy per-semester limit; scheduler is not installed",
                      "cron_template": ("CRON_TZ=Asia/Taipei\n" + opts["cron"] +
                                        " cd <REPO> && <PYTHON> -m scripts.auto_collect once "
                                        "--database <NEW_CACHE> --report-dir <EXISTING_REPORT_DIR> "
                                        "--confirm-school-requests --accept-source-identity-limitations")}
        elif args.command == "init":
            path = auto_database(args.database)
            if path in {p.resolve() for p in protected_paths()}:
                raise ValueError("protected database cannot be a target")
            marker = marker_path(path)
            if os.path.lexists(marker):
                raise FileExistsError("isolation marker already exists")
            created = initialize(path)
            info = created.stat()
            fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"format": 1, "device": info.st_dev, "inode": info.st_ino}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            result = {"created": str(created), "isolation_marker": str(marker)}
        else:
            database = auto_database(args.database)
            report = (local_path(args.report) if args.report else
                      local_path(args.report_dir) / f"auto-{uuid.uuid4().hex}.jsonl")
            validate_auto_target(database)
            check_marker(database)
            result = run(str(database), str(report), opts, confirmed=args.confirm_school_requests)
            result["report"] = str(report)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("status") == "failed" else 0
    except (Exception, KeyboardInterrupt) as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

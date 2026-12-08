"""Synthetic source observations for isolated v4 cache tests."""
from backend.crawler.cleaner import clean_course
from backend.db import CourseStore
from backend.init_db import initialize
from tests.backend.helpers import make_raw_row


def observation(semester="1151", code="OLD", ccid=1, division="day"):
    raw = make_raw_row(course_id=code, ccid=ccid)
    return {"semester": semester, "raw": raw, "clean": clean_course(raw, semester, division),
            "provenance": {"clsno": "C1", "class_name": "查詢班", "list_url": "fixture",
                           "page": 1, "row": 1}}


def new_store(path):
    initialize(path)
    return CourseStore(str(path))


def stage(store, semester="1151", code="OLD", ccid=1, rows=None):
    job = store.start_job(semester, "start")
    store.finish_job(job, rows if rows is not None else [observation(semester, code, ccid)], {}, "finish")
    return store.list_snapshots(semester)["snapshots"][-1]["snapshot_id"]


def seed(store, semester="1151", code="OLD", ccid=1):
    snapshot = stage(store, semester, code, ccid)
    store.publish(semester, snapshot, 0, "tester", "fixture", "published")
    return snapshot

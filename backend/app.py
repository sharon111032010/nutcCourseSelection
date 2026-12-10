"""Flask API for semester-scoped SQLite course snapshots and history."""

import logging
import hashlib
import json
import os
import re
import sqlite3
import threading
from collections import defaultdict
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from backend import config, history_analysis
from backend.history_matching import match, normalize
from backend.history_reader import read_history, read_published_history
from backend.db import CourseStore
from backend.services import course_service

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config["HISTORY_DB_PATH"] = None
if os.environ.get("NUTC_COURSE_DB"):
    course_service._default_service = course_service.CourseCacheService(
        store=CourseStore(os.environ["NUTC_COURSE_DB"]))
# Only server configuration controls these trusted paths; never accept them over HTTP.
app.config["HISTORY_REVIEW_PATHS"] = tuple(
    p for p in os.environ.get("NUTC_HISTORY_REVIEWS", "").split(os.pathsep) if p
)

HISTORY_QUERY_LIMIT = 100
HISTORY_RESULT_LIMIT = 100
_history_cache_lock = threading.Lock()
_history_cache = None


class HistoryAPIError(Exception):
    def __init__(self, code, message, status):
        self.code, self.message, self.status = code, message, status


@app.errorhandler(HistoryAPIError)
def history_api_error(exc):
    return jsonify({"error": {"code": exc.code, "message": exc.message}}), exc.status


def history_endpoint(fn):
    @wraps(fn)
    def wrapped():
        try:
            return fn()
        except HistoryAPIError:
            raise
        except Exception:
            app.logger.exception("歷史 API 發生未預期錯誤")
            raise HistoryAPIError("history_data_invalid", "歷史資料處理失敗", 500) from None
    return wrapped


def _load_history_data(*, with_version=False):
    """Read all terms before matching, using only trusted server settings."""
    path = app.config["HISTORY_DB_PATH"]
    legacy = path is not None
    if not legacy:
        path = course_service._default_service._store.db_path
    if not Path(path).is_file():
        raise HistoryAPIError("history_db_missing", "歷史資料庫不存在", 503)
    try:
        data = read_history(path) if legacy else read_published_history(path)
    except sqlite3.OperationalError as exc:
        # Missing schema is a data error; a database that cannot be opened is unavailable.
        if "unable to open database file" in str(exc).lower() or "locked" in str(exc).lower():
            raise HistoryAPIError("history_db_unavailable", "歷史資料庫無法使用", 503) from exc
        raise HistoryAPIError("history_data_invalid", "歷史資料格式錯誤", 500) from exc
    except OSError as exc:
        raise HistoryAPIError("history_db_unavailable", "歷史資料庫無法使用", 503) from exc
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        raise HistoryAPIError("history_data_invalid", "歷史資料格式錯誤", 500) from exc

    try:
        paths = app.config["HISTORY_REVIEW_PATHS"]
        if not isinstance(paths, (tuple, list)):
            raise ValueError("invalid review settings")
        reviews, review_digest = history_analysis.load_reviews(paths, with_digest=True)
        rows = match(data["offerings"], reviews)
        del data["offerings"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise HistoryAPIError("history_review_invalid", "歷史資料或人工確認資料無效", 500) from exc
    if with_version:
        digest = hashlib.sha256()
        def update(value):
            encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":")).encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
        update([data, review_digest, history_analysis.RULE_VERSION])
        for r in rows:
            update([r["fingerprint"], r["fetched_at"], r["source_url"],
                    r["validation_status"], r["parse_status"], r.get("identity_ambiguous"),
                    r.get("identity_reasons"), r["parent_status"], r["variant_status"],
                    r["parent_identity"], r["variant_identity"],
                    r["parent_reasons"], r["variant_reasons"]])
        return data, rows, bool(paths), digest.hexdigest()
    return data, rows, bool(paths)


def _history_data(*, with_version=False):
    """Reuse verified v4 analysis while the local DB and review files are unchanged.

    Publication writes and SQLite sidecars are included in the signature. A
    lock prevents simultaneous first loads from multiplying peak memory.
    """
    if app.config["HISTORY_DB_PATH"] is not None:
        return _load_history_data(with_version=with_version)
    global _history_cache
    db = Path(course_service._default_service._store.db_path).resolve()
    reviews = app.config["HISTORY_REVIEW_PATHS"]
    if not isinstance(reviews, (tuple, list)) or any(
            not isinstance(path, (str, os.PathLike)) for path in reviews):
        return _load_history_data(with_version=with_version)

    def signature():
        def stat(path):
            try:
                s = os.stat(path)
                return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
            except FileNotFoundError:
                return None
        return (str(db), tuple(str(p) for p in reviews),
                tuple(stat(p) for p in (str(db), str(db) + "-wal", str(db) + "-shm",
                                        str(db) + "-journal", *reviews)))

    with _history_cache_lock:
        before = signature()
        if _history_cache is not None and _history_cache[0] == before:
            result = _history_cache[1]
        else:
            # Drop the old generation before constructing the new one.
            _history_cache = None
            result = _load_history_data(with_version=True)
            if signature() != before:
                raise HistoryAPIError("history_changed", "歷史資料已更新，請重新載入結果", 409)
            _history_cache = (before, result)
        return result if with_version else result[:3]


def _history_argument(name, *, allow_extra=False):
    if (not allow_extra and set(request.args) != {name}) or len(request.args.getlist(name)) != 1:
        raise HistoryAPIError("invalid_query", "請提供有效的查詢參數", 400)
    raw = request.args[name]
    value = normalize(raw)
    if not value or len(raw) > HISTORY_QUERY_LIMIT or len(value) > HISTORY_QUERY_LIMIT:
        raise HistoryAPIError("invalid_query", "查詢內容不可為空或超過 100 字", 400)
    return value


@app.get("/api/history/summary")
@history_endpoint
def get_history_summary():
    if request.args:
        raise HistoryAPIError("invalid_query", "此端點不接受查詢參數", 400)
    data, rows, reviews_loaded = _history_data()
    result = history_analysis.summary(data, rows)
    for semester in result["semesters"]:
        semester.setdefault("provenance", {"source_identity": "unknown",
                                           "source_consistency": "not_checked",
                                           "job_id": None,
                                           "snapshot_id": None})
    result["provenance"] = _history_provenance(data)
    result["reviews_loaded"] = reviews_loaded
    return jsonify(result)


def _history_provenance(data):
    """Never call mixed, missing, or legacy coverage a fully checked history."""
    coverage = data["coverage"]
    passed = bool(coverage) and all(
        item["state"] == "present" and
        item.get("provenance", {}).get("source_identity") == "unverified" and
        item.get("provenance", {}).get("source_consistency") == "passed"
        for item in coverage
    )
    return {"source_identity": "unverified" if passed else "unknown",
            "source_consistency": "passed" if passed else "not_checked"}


def _explore_arguments(*, detail=False):
    allowed = {"q", "semester", "division", "category", "category_unmarked", "teacher",
               "credits", "credits_unknown", "parent_status", "min_semesters", "sort",
               "page", "page_size", "data_version"}
    if detail:
        allowed = allowed | {"name"}
    repeated = {"semester", "category", "credits", "parent_status"}
    if set(request.args) - allowed or any(len(request.args.getlist(k)) != 1 for k in request.args if k not in repeated):
        raise HistoryAPIError("invalid_query", "查詢參數錯誤", 400)

    def value(key, default=""):
        raw = request.args.get(key, default)
        if len(raw) > HISTORY_QUERY_LIMIT:
            raise HistoryAPIError("invalid_query", "查詢內容不可超過 100 字", 400)
        result = normalize(raw)
        if len(result) > HISTORY_QUERY_LIMIT:
            raise HistoryAPIError("invalid_query", "查詢內容不可超過 100 字", 400)
        return result

    def values(key):
        raw = request.args.getlist(key)
        if len(raw) > 50 or any(not normalize(x) or len(x) > HISTORY_QUERY_LIMIT or
                                len(normalize(x)) > HISTORY_QUERY_LIMIT for x in raw):
            raise HistoryAPIError("invalid_query", "查詢條件無效", 400)
        return {normalize(x) for x in raw}

    def integer(key, default, low, high):
        raw = value(key, str(default))
        if not re.fullmatch(r"[0-9]{1,9}", raw) or not low <= int(raw) <= high:
            raise HistoryAPIError("invalid_query", "數值查詢條件無效", 400)
        return int(raw)

    def flag(key):
        raw = value(key, "0")
        if raw not in ("0", "1"):
            raise HistoryAPIError("invalid_query", "查詢條件無效", 400)
        return raw == "1"

    semesters = values("semester")
    statuses = values("parent_status")
    division = value("division")
    if any(not _valid_semester(sem) for sem in semesters) or not statuses <= {"candidate", "confirmed", "conflict", "unknown"}:
        raise HistoryAPIError("invalid_query", "學期或配對狀態無效", 400)
    if division not in ("", "all", "day", "night"):
        raise HistoryAPIError("invalid_query", "學制無效", 400)
    credits = values("credits")
    if any(not re.fullmatch(r"[0-9]{1,4}", c) or int(c) > 1000 for c in credits):
        raise HistoryAPIError("invalid_query", "學分無效", 400)
    sort = value("sort", "semesters")
    if sort not in ("semesters", "offerings", "recent", "name"):
        raise HistoryAPIError("invalid_query", "排序方式無效", 400)
    version = value("data_version")
    if version and not re.fullmatch(r"[a-f0-9]{64}", version):
        raise HistoryAPIError("invalid_query", "資料版本無效", 400)
    filters = {
        "q": value("q").casefold(), "semester": semesters,
        "division": "" if division == "all" else division,
        "category": {x.casefold() for x in values("category")},
        "category_unmarked": flag("category_unmarked"),
        "teacher": value("teacher").casefold(),
        "credits": {int(c) for c in credits}, "credits_unknown": flag("credits_unknown"),
        "parent_status": statuses, "min_semesters": integer("min_semesters", 1, 1, 1000),
    }
    return filters, sort, integer("page", 1, 1, 1_000_000), integer("page_size", 20, 1, 100), version


def _validate_history_filters(filters, data):
    semesters = {item["semester"] for item in data["coverage"]}
    if not filters["semester"] <= semesters or filters["min_semesters"] > max(1, len(semesters)):
        raise HistoryAPIError("invalid_query", "學期或最低學期數無效", 400)


@app.get("/api/history/explore")
@history_endpoint
def explore_history_courses():
    filters, sort, page, page_size, requested_version = _explore_arguments()
    data, rows, reviews_loaded, version = _history_data(with_version=True)
    _validate_history_filters(filters, data)
    if requested_version and requested_version != version:
        raise HistoryAPIError("history_changed", "歷史資料已更新，請重新載入結果", 409)
    result = history_analysis.explore(data, rows, filters, sort=sort, page=page, page_size=page_size)
    result.update({"reviews_loaded": reviews_loaded, "data_version": version,
                   "provenance": _history_provenance(data)})
    return jsonify(result)


@app.get("/api/history/courses")
@history_endpoint
def search_history_courses():
    query = _history_argument("q")
    data, rows, reviews_loaded = _history_data()
    groups = defaultdict(list)
    for row in rows:
        name = row["normalized_name"]
        if name and query.casefold() in name.casefold():
            groups[name].append(row)
    names = sorted(groups)
    results = []
    for name in names[:HISTORY_RESULT_LIMIT]:
        items = groups[name]
        stats = history_analysis.summary(data, items)
        semesters = [s["semester"] for s in stats["semesters"] if s["offerings"]]
        results.append({
            "name": name,
            "semesters": semesters,
            "semester_count": len(semesters),
            "offering_count": stats["offering_count"],
            "parent_status_counts": stats["status_counts_offerings"]["parent"],
            "parent_reasons": sorted({reason for row in items for reason in row["parent_reasons"]}),
            "subject_variants": sorted({row["subject_variant"] for row in items if row["subject_variant"]}),
        })
    return jsonify({"query": query, "results": results, "truncated": len(names) > HISTORY_RESULT_LIMIT,
                    "reviews_loaded": reviews_loaded, "provenance": _history_provenance(data)})


@app.get("/api/history/course")
@history_endpoint
def get_history_course():
    name = _history_argument("name", allow_extra=True)
    filters, _, _, _, requested_version = _explore_arguments(detail=True)
    include_matches = bool(set(request.args) - {"name", "data_version"})
    if requested_version:
        data, rows, reviews_loaded, version = _history_data(with_version=True)
        if requested_version != version:
            raise HistoryAPIError("history_changed", "歷史資料已更新，請重新載入結果", 409)
    else:
        data, rows, reviews_loaded = _history_data()
    _validate_history_filters(filters, data)
    selected = [row for row in rows if row["normalized_name"] == name]
    if not selected:
        raise HistoryAPIError("course_not_found", "找不到指定課名，請重新搜尋", 404)
    offerings = history_analysis.offering_details(selected)
    if include_matches:
        matched = [history_analysis.matches_offering(row, filters) for row in selected]
        qualifies = len({row["semester"] for row, is_match in zip(selected, matched) if is_match}) >= filters["min_semesters"]
        for item, is_match in zip(offerings, matched):
            item["matches_filter"] = bool(qualifies and is_match)
    for item in offerings:
        # Reviews and fingerprints are needed for validation, not public display.
        for key in ("reviews", "fingerprint", "source_url"):
            item.pop(key, None)
    return jsonify({
        "name": name,
        "summary": history_analysis.summary(data, selected),
        "frequency": history_analysis.frequency(selected),
        "offerings": offerings,
        "reviews_loaded": reviews_loaded,
        "provenance": _history_provenance(data),
    })


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/courses")
def get_courses():
    return _course_snapshot_response(include_courses=True)


@app.get("/api/status")
def get_status():
    return _course_snapshot_response(include_courses=False)


@app.get("/api/publication")
def get_publication():
    def error(code, message, status):
        response, status = _course_error(code, message, status)
        response.headers["Cache-Control"] = "no-store"
        return response, status

    values = request.args.getlist("semester")
    if set(request.args) != {"semester"} or len(values) != 1 or not _valid_semester(values[0]):
        return error("invalid_semester", "請提供一個有效學期代碼", 400)
    try:
        publication = course_service._default_service.publication(values[0])
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        app.logger.exception("讀取發布版本失敗")
        return error("cache_unavailable", "無法確認課程發布版本", 503)
    if publication is None:
        return error("cache_not_found", f"{values[0]} 尚無課程快取", 404)
    response = jsonify({"status": "ready", **publication})
    response.headers["Cache-Control"] = "no-store"
    return response


def _valid_semester(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{2,3}[12]", value) is not None


def _course_error(code, message, status):
    return jsonify({"error": {"code": code, "message": message}}), status


def _course_snapshot_response(*, include_courses):
    values = request.args.getlist("semester")
    if set(request.args) - {"semester"} or len(values) > 1:
        return _course_error("invalid_semester", "請提供一個有效學期代碼", 400)
    deprecated = not values
    def error(code, message, status):
        response, status = _course_error(code, message, status)
        response.headers["Cache-Control"] = "no-store"
        if deprecated:
            response.headers["Deprecation"] = "true"
        return response, status
    semester = values[0] if values else config.SEMESTER
    if not _valid_semester(semester):
        return error("invalid_semester", "請提供有效學期代碼", 400)
    try:
        snapshot = course_service._default_service.snapshot(semester)
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError):
        app.logger.exception("讀取課程快取失敗")
        return error("cache_unavailable", "課程快取無法讀取", 503)
    if snapshot is None:
        return error("cache_not_found", f"{semester} 尚無課程快取", 404)
    result = {"status": "ready", "semester": semester, "source": config.course_list_url(semester), **snapshot}
    if not include_courses:
        result.pop("courses")
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    if deprecated:
        response.headers["Deprecation"] = "true"
    return response


@app.post("/api/refresh")
def post_refresh():
    # Deliberately unavailable over HTTP. The local administrator CLI is the
    # only update entry point; a browser confirmation is not authorization.
    return _course_error("http_update_disabled", "HTTP 更新已停用；請聯絡管理員", 403)


@app.get("/api/updates/<int:job_id>")
def get_update(job_id):
    try:
        job = course_service._default_service.job(job_id)
    except (sqlite3.Error, OSError, ValueError):
        return _course_error("update_unavailable", "無法查詢更新", 503)
    if job is None:
        return _course_error("update_not_found", "找不到更新工作", 404)
    return jsonify(job)


@app.get("/api/semesters")
def get_semesters():
    try:
        semesters = course_service._default_service.semesters()
    except (sqlite3.Error, OSError, ValueError):
        return _course_error("cache_unavailable", "課程快取無法讀取", 503)
    return jsonify({"options": [{"value": sem, "label": f"{sem[:-1]}({'上' if sem[-1] == '1' else '下'})"}
                                for sem in semesters if _valid_semester(sem)]})


@app.post("/api/semester")
def post_semester():
    return _course_error("api_retired", "此 API 已停用；請在查詢中指定 semester", 410)


if __name__ == "__main__":
    # 5000 在 macOS 上常被系統的 AirPlay 接收器佔用，改用 5050 避開。
    course_service.startup()
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)

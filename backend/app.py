"""Flask API for the NUTC course planner.

Course data is crawled from the live public course site and cached in
memory for serving (backend/services/course_service.py), with every
successful crawl also persisted to a SQLite snapshot (backend/db.py) so
a restart can serve last-known-good data immediately instead of
recrawling. GET /api/courses returns whatever is cached right now plus a
status flag so the frontend can show a loading state.
"""

import logging
import os
import sqlite3
from collections import defaultdict
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from backend import history_analysis
from backend.history_matching import match, normalize
from backend.history_reader import read_history
from backend.history_store import DB_PATH as HISTORY_DB_PATH
from backend.services import course_service

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
app.config["HISTORY_DB_PATH"] = HISTORY_DB_PATH
# Only server configuration controls these trusted paths; never accept them over HTTP.
app.config["HISTORY_REVIEW_PATHS"] = tuple(
    p for p in os.environ.get("NUTC_HISTORY_REVIEWS", "").split(os.pathsep) if p
)

HISTORY_QUERY_LIMIT = 100
HISTORY_RESULT_LIMIT = 100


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


def _history_data():
    """Read all six terms before matching, using only trusted server settings."""
    path = app.config["HISTORY_DB_PATH"]
    if not Path(path).is_file():
        raise HistoryAPIError("history_db_missing", "歷史資料庫不存在", 503)
    try:
        data = read_history(path)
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
        reviews = history_analysis.load_reviews(paths)
        rows = match(data["offerings"], reviews)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise HistoryAPIError("history_review_invalid", "歷史資料或人工確認資料無效", 500) from exc
    return data, rows, bool(paths)


def _history_argument(name):
    if set(request.args) != {name} or len(request.args.getlist(name)) != 1:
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
    result["reviews_loaded"] = reviews_loaded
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
                    "reviews_loaded": reviews_loaded})


@app.get("/api/history/course")
@history_endpoint
def get_history_course():
    name = _history_argument("name")
    data, rows, reviews_loaded = _history_data()
    selected = [row for row in rows if row["normalized_name"] == name]
    if not selected:
        raise HistoryAPIError("course_not_found", "找不到指定課名，請重新搜尋", 404)
    offerings = history_analysis.offering_details(selected)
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
    })


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/courses")
def get_courses():
    state = course_service.get_state()
    return jsonify(
        {
            "status": state["status"],
            "semester": state["semester"],
            "source": state["source"],
            "updated_at": state["updated_at"],
            "count": state["count"],
            "courses": state["courses"],
        }
    )


@app.get("/api/status")
def get_status():
    state = course_service.get_state()
    return jsonify(
        {
            "status": state["status"],
            "semester": state["semester"],
            "updated_at": state["updated_at"],
            "count": state["count"],
            "duplicate_skipped": state["duplicate_skipped"],
            "parse_error_count": state["parse_error_count"],
            "error": state["error"],
        }
    )


@app.post("/api/refresh")
def post_refresh():
    started = course_service.refresh_async()
    return jsonify({"started": started, "status": course_service.get_state()["status"]})


@app.get("/api/semesters")
def get_semesters():
    return jsonify(
        {
            "current": course_service.get_state()["semester"],
            "options": course_service.get_semester_options(),
        }
    )


@app.post("/api/semester")
def post_semester():
    payload = request.get_json(silent=True) or {}
    sem = str(payload.get("semester", "")).strip()
    if not sem:
        return jsonify({"started": False, "error": "請提供 semester"}), 400
    started = course_service.refresh_async(sem=sem)
    return jsonify({"started": started, "status": course_service.get_state()["status"]})


if __name__ == "__main__":
    # 5000 在 macOS 上常被系統的 AirPlay 接收器佔用，改用 5050 避開。
    course_service.startup()
    app.run(host="127.0.0.1", port=5050, debug=False, threaded=True)

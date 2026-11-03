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

from flask import Flask, jsonify, request, send_from_directory

from backend.services import course_service

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")

app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")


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

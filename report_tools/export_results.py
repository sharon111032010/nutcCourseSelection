"""Recompute presentation statistics from an isolated published SQLite demo.

Run: uv run --offline --no-sync python -m report_tools.export_results DB NEW_OUTPUT_DIR 1151
No source or destination SQLite database is opened for writing.
"""

import argparse
import csv
import hashlib
import html
import json
import sqlite3
import subprocess
from collections import Counter
from pathlib import Path


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def write_csv(path, headers, rows):
    with path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        writer.writerows(rows)


def svg_text(x, y, value, size=32, color="#142e48", weight="normal"):
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}" font-family="Noto Sans CJK TC, sans-serif">'
            f'{html.escape(str(value))}</text>')


def svg_document(title, subtitle, body, height=900):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="{height}" '
            f'viewBox="0 0 1600 {height}"><rect width="1600" height="{height}" fill="#fff"/>'
            f'{svg_text(80, 88, title, 48, weight="bold")}'
            f'{svg_text(80, 140, subtitle, 26, "#526578")}{body}</svg>')


def bar_chart(title, subtitle, entries, labels, values, denominator):
    body = ""
    max_value = max(values, default=1) or 1
    for i, (entry, label, value) in enumerate(zip(entries, labels, values)):
        y = 208 + i * 60
        # Leave room for the value and denominator at the right edge of the slide.
        length = round(680 * value / max_value)
        percent = f"（{value / denominator * 100:.1f}%）" if denominator else ""
        body += svg_text(80, y, label, 23)
        body += f'<rect x="500" y="{y - 26}" width="{length}" height="31" rx="5" fill="#226a9b"/>'
        body += svg_text(520 + length, y, f"{value:,}{percent}", 23)
    return svg_document(title, subtitle, body, max(900, 240 + len(entries) * 60))


def export(database, output, semester):
    database = Path(database).resolve(strict=True)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    uri = database.as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("SQLite foreign key check failed")
        snapshots = [dict(row) for row in conn.execute(
            "SELECT s.semester,s.snapshot_id,s.count,s.finished_at,p.version "
            "FROM cache_snapshots s JOIN cache_publications p "
            "ON p.semester=s.semester AND p.snapshot_id=s.snapshot_id "
            "ORDER BY s.semester")]
        if semester not in {item["semester"] for item in snapshots}:
            raise ValueError(f"{semester} not published")
        counts = {}
        selected = []
        for row in conn.execute(
                "SELECT s.semester,o.data FROM cache_snapshots s "
                "JOIN cache_publications p ON p.semester=s.semester AND p.snapshot_id=s.snapshot_id "
                "JOIN cache_offerings o ON o.snapshot_id=s.snapshot_id ORDER BY s.semester,"
                "CAST(o.offering_id AS INTEGER)"):
            term = row["semester"]
            course = json.loads(row["data"])
            item = counts.setdefault(term, Counter())
            item["observations"] += 1
            item["ambiguous"] += course.get("identity_ambiguous") is True
            parsed = course.get("parsed") or {}
            item["time_parse_error"] += parsed.get("parse_error") is True
            item["no_schedule"] += parsed.get("no_schedule") is True
            if term == semester:
                selected.append(course)
        for entry in snapshots:
            if counts.get(entry["semester"], Counter())["observations"] != entry["count"]:
                raise ValueError(f"published snapshot count mismatch: {entry['semester']}")
        write_csv(output / "semester-counts.csv",
                  ["semester", "snapshot_id", "observations", "identity_ambiguous",
                   "time_parse_error", "no_schedule", "fetched_at", "publication_version"],
                  [(s["semester"], s["snapshot_id"], counts[s["semester"]]["observations"],
                    counts[s["semester"]]["ambiguous"], counts[s["semester"]]["time_parse_error"],
                    counts[s["semester"]]["no_schedule"], s["finished_at"], s["version"])
                   for s in snapshots])
    ranked = []
    invalid_students = excluded_occupancy = over_capacity = 0
    types, categories, cells = Counter(), Counter(), Counter()
    no_schedule = parse_error = 0
    for index, row in enumerate(selected):
        students, capacity = row.get("students"), row.get("capacity_max")
        valid_students = type(students) is int and 0 <= students <= (1 << 53) - 1
        valid_capacity = type(capacity) is int and 0 < capacity <= (1 << 53) - 1
        invalid_students += not valid_students
        excluded_occupancy += not (valid_students and valid_capacity)
        if valid_students and valid_capacity:
            over_capacity += students > capacity
            ranked.append((students / capacity, index, row))
        course_type = row.get("type")
        types[course_type if course_type in ("必", "選") else "未知／其他"] += 1
        category = row.get("category")
        if isinstance(category, str) and category.strip():
            categories[category.strip()] += 1
        parsed = row.get("parsed") or {}
        no_schedule += parsed.get("no_schedule") is True
        parse_error += parsed.get("parse_error") is True
        seen = set()
        for session in parsed.get("sessions") or []:
            day = session.get("day")
            if type(day) is not int or not 1 <= day <= 7:
                continue
            for period in session.get("periods") or []:
                if type(period) is int and 0 < period <= 1000:
                    seen.add((day, period))
        cells.update(seen)
    ranked.sort(key=lambda item: (-item[0], item[1]))
    top = ranked[:10]
    write_csv(output / "occupancy-ranking.csv",
              ["rank", "semester", "offering_id", "course_id", "course_name",
               "students_observed", "capacity_max", "occupancy_percent", "merged_note"],
              [(i, semester, row.get("offering_id"), row.get("course_id"), row.get("course_name"),
                row["students"], row["capacity_max"], f"{ratio * 100:.2f}",
                row.get("merged_note")) for i, (ratio, _, row) in enumerate(top, 1)])
    max_period = min(max((period for _, period in cells), default=12), 30)
    write_csv(output / "time-distribution.csv", ["weekday", "period", "observation_cells"],
              [(day, period, cells[day, period]) for period in range(1, max_period + 1)
               for day in range(1, 8)])
    marked = sum(categories.values())
    write_csv(output / "structure.csv", ["kind", "label", "observations", "denominator", "percent"],
              [("type", label, types[label], len(selected),
                f"{types[label] / len(selected) * 100:.2f}") for label in ("必", "選", "未知／其他")]
              + [("category", label, count, marked, f"{count / marked * 100:.2f}")
                 for label, count in categories.most_common()] if marked else
              [("type", label, types[label], len(selected),
                f"{types[label] / len(selected) * 100:.2f}") for label in ("必", "選", "未知／其他")])
    metrics = {
        "database_sha256": digest(database),
        "snapshot_count": len(snapshots),
        "observation_count": sum(s["count"] for s in snapshots),
        "selected_semester": semester, "selected_observations": len(selected),
        "semesters": [{**entry, **counts[entry["semester"]]} for entry in snapshots],
        "occupancy": {"valid_denominator": len(ranked), "invalid_students": invalid_students,
                      "excluded": excluded_occupancy, "over_capacity": over_capacity,
                      "ranking": [{"rank": i, "offering_id": row.get("offering_id"),
                                   "course_name": row.get("course_name"),
                                   "observed": row["students"], "capacity": row["capacity_max"],
                                   "ratio_percent": round(ratio * 100, 2)}
                                  for i, (ratio, _, row) in enumerate(top, 1)]},
        "times": {"no_schedule": no_schedule, "parse_error": parse_error,
                  "cells": [{"weekday": day, "period": period, "observations": count}
                            for (day, period), count in sorted(cells.items())]},
        "structure": {"types": dict(types), "categories": dict(categories),
                      "marked_denominator": marked, "all_denominator": len(selected)},
        "interpretation": "Each record is one observed source row, not a confirmed unique course. "
                          "Observed students / positive capacity is occupancy at capture, not "
                          "a course registration success probability or final enrollment.",
    }
    with (output / "results.json").open("x", encoding="utf-8") as file:
        json.dump(metrics, file, ensure_ascii=False, indent=2)
        file.write("\n")
    titles = [
        ("occupancy-ranking", "已選人數／正數名額占用排行",
         f"{semester}｜有效分母 {len(ranked):,}/{len(selected):,} 筆；非搶課成功率",
         [item[2] for item in top],
         [str(item[2].get("course_name") or "未具名")[:18] for item in top],
         [round(item[0] * 100, 1) for item in top], None),
        ("course-structure", "必選修課程結構",
         f"{semester}｜分母：全部 {len(selected):,} 筆來源觀察紀錄",
         list(types), list(types), [types[k] for k in types], len(selected)),
        ("general-education-fields", "已標示通識領域分布",
         f"{semester}｜分母：來源有領域標記 {marked:,} 筆；未標示不算零",
         [x[0] for x in categories.most_common()],
         [x[0][:18] for x in categories.most_common()],
         [x[1] for x in categories.most_common()], marked),
    ]
    for filename, title, subtitle, entries, labels, values, denominator in titles:
        if filename == "occupancy-ranking":
            body = ""
            high = max(values, default=1) or 1
            for i, (label, value) in enumerate(zip(labels, values)):
                y = 212 + i * 61
                width = round(880 * value / high)
                body += svg_text(80, y, f"{i + 1}. {label}", 25)
                body += f'<rect x="510" y="{y - 26}" width="{width}" height="31" rx="5" fill="#226a9b"/>'
                body += svg_text(530 + width, y, f"{value:,.1f}%", 24)
            body += svg_text(80, 865, "注意：合班或來源超額可超過 100%；未核對實際需求或最終選課結果。", 25, "#526578")
            vector = svg_document(title, subtitle, body)
        else:
            vector = bar_chart(title, subtitle, entries, labels, values, denominator)
        (output / f"{filename}.svg").write_text(vector, encoding="utf-8")
    weekdays = "一二三四五六日"
    body = ""
    max_cell = max(cells.values(), default=1)
    for day, label in enumerate(weekdays, 1):
        body += svg_text(235 + 178 * (day - 1), 205, f"星期{label}", 27)
    for period in range(1, max_period + 1):
        y = 218 + (period - 1) * 38
        body += svg_text(90, y + 26, f"第 {period} 節", 23)
        for day in range(1, 8):
            count = cells[day, period]
            color = "#dbeef6" if count == 0 else "#b6deee" if count * 3 <= max_cell else (
                "#63a9ce" if count * 3 <= max_cell * 2 else "#1f719f")
            x = 215 + (day - 1) * 178
            body += f'<rect x="{x}" y="{y}" width="161" height="34" fill="{color}" rx="3"/>'
            body += svg_text(x + 9, y + 25, f"{count:,}", 22, "#142e48")
    (output / "time-distribution.svg").write_text(svg_document(
        "星期 × 節次開課觀察分布",
        f"{semester}｜同筆同時格只算一次；無時間及無法解析資料另計",
        body, max(900, 260 + max_period * 38)), encoding="utf-8")
    for path in output.glob("*.svg"):
        subprocess.run(["rsvg-convert", "-w", "2400", "-o",
                        str(path.with_suffix(".png")), str(path)], check=True)
    print(json.dumps({"output": str(output), "semester": semester,
                      "snapshots": len(snapshots), "observations": metrics["observation_count"],
                      "database_sha256": metrics["database_sha256"]}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("output", help="new directory; refuses overwrite")
    parser.add_argument("semester", nargs="?", default="1151")
    args = parser.parse_args()
    export(args.database, args.output, args.semester)


if __name__ == "__main__":
    main()

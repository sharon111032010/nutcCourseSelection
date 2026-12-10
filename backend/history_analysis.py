"""Offline historical offering analysis; candidate matches are not identities."""

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from backend.history_matching import RULE_VERSION, match, normalize
from backend.history_reader import DEFAULT_SEMESTERS, read_history
from backend.history_store import DB_PATH

UNMARKED = "來源未標示領域"


def load_reviews(paths, *, with_digest=False):
    reviews = []
    digest = hashlib.sha256()
    for path in paths:
        with open(path, "rb") as source:
            content = source.read()
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
        value = json.loads(content.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"人工確認檔格式錯誤：{path}")
        reviews.append(value)
    return (reviews, digest.hexdigest()) if with_digest else reviews


def summary(data, rows):
    per_semester = []
    for coverage in data["coverage"]:
        sem = coverage["semester"]
        subset = [r for r in rows if r["semester"] == sem]
        item = dict(coverage)
        item["source_snapshot_offerings"] = item.pop("offerings")
        item["offerings"] = len(subset) if coverage["state"] != "missing" else None
        if coverage["state"] == "missing":
            item.update({"class_links": None, "divisions": None, "categories": None,
                         "missing_students": None})
        else:
            item.update({
                "class_links": sum(len(r["classes"]) for r in subset),
                "divisions": dict(sorted(Counter(r["clean"].get("division") or "未知" for r in subset).items())),
                "categories": dict(sorted(Counter(r["clean"].get("category") or UNMARKED for r in subset).items())),
                "missing_students": sum(r["clean"].get("students") is None for r in subset),
                "fetched_at_range": sorted({r["fetched_at"] for r in subset if r["fetched_at"]}),
                "validation_statuses": dict(Counter(r["validation_status"] or "未知" for r in subset)),
                "parse_statuses": dict(Counter(r["parse_status"] or "未知" for r in subset)),
            })
        per_semester.append(item)
    states = ("candidate", "conflict", "confirmed", "unknown")
    frequencies = frequency(rows)
    return {
        "semesters": per_semester,
        "status_counts_offerings": {
            level: {state: sum(r[f"{level}_status"] == state for r in rows) for state in states}
            for level in ("parent", "variant")
        },
        "offering_count": len(rows),
        "class_link_count": sum(len(r["classes"]) for r in rows),
        "identity_group_counts": {
            level: {
                "candidate_groups_not_confirmed": sum(
                    x["level"] == level and x["status"] == "candidate" for x in frequencies),
                "confirmed_identities": sum(
                    x["level"] == level and x["status"] == "confirmed" for x in frequencies),
            } for level in ("parent", "variant")
        },
        "scope": data.get("scope", "所選學期通識查詢資料；數值不是全校或不重複學生統計"),
        "rule_version": RULE_VERSION,
    }


def frequency(rows):
    groups = defaultdict(list)
    for row in rows:
        for level in ("parent", "variant"):
            status = row[f"{level}_status"]
            if status not in ("candidate", "confirmed"):
                continue
            identity = row[f"{level}_identity"]
            # Candidate grouping does not use a course_id and is explicitly tentative.
            key = identity if status == "confirmed" else (
                row["normalized_name"] if level == "parent" else
                (row["normalized_name"], row["subject_variant"])
            )
            groups[(level, status, key)].append(row)
    result = []
    for (level, status, key), items in groups.items():
        result.append({
            "level": level, "status": status, "identity": key if status == "confirmed" else None,
            "names": sorted({r["normalized_name"] for r in items}),
            "subject_variants": sorted({r["subject_variant"] for r in items if r["subject_variant"]}),
            "semesters": sorted({r["semester"] for r in items}),
            "semester_count": len({r["semester"] for r in items}),
            "offering_count": len(items),
            "class_link_count": sum(len(r["classes"]) for r in items),
            "reasons": sorted({reason for r in items for reason in r[f"{level}_reasons"]}),
        })
    return sorted(result, key=lambda x: (x["level"], x["status"], x["names"], x["subject_variants"]))


def offering_details(rows):
    result = []
    for row in rows:
        clean = row["clean"]
        result.append({
            "semester": row["semester"], "snapshot_key": row["snapshot_key"],
            "course_id": row["course_id"], "course_name": clean.get("course_name"),
            **({"offering_id": row["offering_id"],
                "identity_ambiguous": row["identity_ambiguous"],
                "identity_reasons": row["identity_reasons"]} if "offering_id" in row else {}),
            "subject_variant": row["subject_variant"], "category": clean.get("category") or UNMARKED,
            "credits": clean.get("credits"), "division": clean.get("division"),
            "classes": row["classes"], "group": clean.get("group"),
            "teacher": clean.get("teacher"), "sessions": clean.get("parsed", {}).get("sessions"),
            "time_raw": clean.get("raw", {}).get("time"), "students_observed": clean.get("students"),
            "time_parse_error": clean.get("parsed", {}).get("parse_error"),
            "time_no_schedule": clean.get("parsed", {}).get("no_schedule"),
            "parent_status": row["parent_status"], "parent_identity": row["parent_identity"],
            "parent_reasons": row["parent_reasons"], "variant_status": row["variant_status"],
            "variant_identity": row["variant_identity"], "variant_reasons": row["variant_reasons"],
            "fingerprint": row["fingerprint"], "source_url": row["source_url"],
            "fetched_at": row["fetched_at"], "validation_status": row["validation_status"],
            "parse_status": row["parse_status"], "reviews": row.get("reviews", []),
        })
    return result


def matches_offering(row, filters, omit=None):
    """Apply the common offering-level exploration filters."""
    def normalized(value):
        return normalize(value or "").casefold()

    clean = row["clean"]
    if filters["q"] and not any(filters["q"] in normalized(value) for value in (
        row["normalized_name"], clean.get("teacher"), row["course_id"],
    )):
        return False
    if omit != "semester" and filters["semester"] and row["semester"] not in filters["semester"]:
        return False
    if omit != "division" and filters["division"] and clean.get("division") != filters["division"]:
        return False
    category = clean.get("category")
    if omit != "category" and (filters["category"] or filters["category_unmarked"]):
        if not ((not category and filters["category_unmarked"]) or
                (category and normalized(category) in filters["category"])):
            return False
    if filters["teacher"] and filters["teacher"] not in normalized(clean.get("teacher")):
        return False
    credits = clean.get("credits")
    if omit != "credits" and (filters["credits"] or filters["credits_unknown"]):
        if not ((credits is None and filters["credits_unknown"]) or credits in filters["credits"]):
            return False
    if omit != "parent_status" and filters["parent_status"] and row["parent_status"] not in filters["parent_status"]:
        return False
    return True


def explore(data, rows, filters, *, sort="semesters", page=1, page_size=20):
    """Filter annotated offerings, then group; facets count distinct name groups."""
    states = ("candidate", "confirmed", "conflict", "unknown")

    def group(items):
        result = defaultdict(list)
        for row in items:
            if row["normalized_name"]:
                result[row["normalized_name"]].append(row)
        return {name: group_rows for name, group_rows in result.items()
                if len({row["semester"] for row in group_rows}) >= filters["min_semesters"]}

    full_groups = defaultdict(list)
    for row in rows:
        if row["normalized_name"]:
            full_groups[row["normalized_name"]].append(row)
    matched = group(row for row in rows if matches_offering(row, filters))

    def aggregate(items):
        stats = summary(data, items)
        semesters = [s["semester"] for s in stats["semesters"] if s["offerings"]]
        return {
            "semesters": semesters, "semester_count": len(semesters),
            "offering_count": stats["offering_count"],
            "parent_status_counts": stats["status_counts_offerings"]["parent"],
        }

    def sort_key(item):
        name, items = item
        semesters = {row["semester"] for row in items}
        tie = (name.casefold(), name)
        if sort == "offerings":
            return (-len(items), *tie)
        if sort == "recent":
            return (-int(max(semesters)), *tie)
        if sort == "name":
            return tie
        return (-len(semesters), *tie)

    ordered = sorted(matched.items(), key=sort_key)
    selected = ordered[(page - 1) * page_size:page * page_size]
    results = [{
        "name": name, "matching": aggregate(items),
        "full_history": aggregate(full_groups[name]),
        "subject_variants": sorted({r["subject_variant"] for r in full_groups[name] if r["subject_variant"]}),
    } for name, items in selected]

    def facet_counts(dimension, values, value_of):
        # Replace this dimension with the individual option, then apply the
        # group-level threshold. Other selections within the dimension are not
        # included, even though an actual multi-selection is OR.
        base = [row for row in rows if matches_offering(row, filters, omit=dimension)]
        result = []
        for kind, value in values:
            count = len(group(row for row in base if value_of(row) == (kind, value)))
            result.append({"kind": kind, "value": value, "group_count": count})
        return result

    categories = {}
    for label in sorted({normalize(r["clean"]["category"]) for r in rows if r["clean"].get("category")}):
        categories.setdefault(label.casefold(), label)
    credit_values = sorted({r["clean"]["credits"] for r in rows if r["clean"].get("credits") is not None})
    category_options = [("value", value) for value in categories.values()]
    if any(not r["clean"].get("category") for r in rows):
        category_options.append(("unmarked", None))
    credit_options = [("value", value) for value in credit_values]
    if any(r["clean"].get("credits") is None for r in rows):
        credit_options.append(("unknown", None))
    facets = {
        "semester": facet_counts("semester", [("value", c["semester"]) for c in data["coverage"]],
                                 lambda r: ("value", r["semester"])),
        "division": facet_counts("division", [("value", d) for d in ("day", "night")],
                                 lambda r: ("value", r["clean"].get("division"))),
        "category": facet_counts("category", category_options,
                                 lambda r: ("value", categories[normalize(r["clean"]["category"]).casefold()])
                                 if r["clean"].get("category")
                                 else ("unmarked", None)),
        "credits": facet_counts("credits", credit_options,
                                lambda r: ("value", r["clean"]["credits"]) if r["clean"].get("credits") is not None
                                else ("unknown", None)),
        "parent_status": facet_counts("parent_status", [("value", s) for s in states],
                                      lambda r: ("value", r["parent_status"])),
    }
    total = len(ordered)
    return {
        "results": results,
        "pagination": {"page": page, "page_size": page_size, "total_groups": total,
                       "total_pages": (total + page_size - 1) // page_size},
        "matching_offering_count": sum(len(items) for items in matched.values()),
        "unnamed_offering_count": sum(not r["normalized_name"] for r in rows),
        "facets": facets, "coverage": data["coverage"],
    }


def prepare_review(rows, name, variant, parent_identity, variant_identity, reviewer, evidence):
    if not all(normalize(x) for x in (name, parent_identity, reviewer, evidence)):
        raise ValueError("課名、母課程 identity、審核者與證據不可為空")
    if variant_identity and not variant:
        raise ValueError("確認子項 identity 時必須指定 --variant")
    selected = [r for r in rows if r["normalized_name"] == normalize(name)
                and (not variant or r["subject_variant"] == normalize(variant))]
    if not selected or len({r["semester"] for r in selected}) < 2:
        raise ValueError("確認範圍必須包含至少兩個學期的開課")
    if any(r["parent_status"] != "candidate" and not (
        r["parent_status"] == "confirmed" and r["parent_identity"] == parent_identity.strip()
    ) for r in selected):
        raise ValueError("母課程須為無衝突候選才能確認")
    if variant_identity and any(r["variant_status"] != "candidate" for r in selected):
        raise ValueError("子項須為無衝突候選才能確認")
    return {
        "rule_version": RULE_VERSION, "created_at": datetime.now(timezone.utc).isoformat(),
        "reviewer": reviewer.strip(), "evidence": evidence.strip(),
        "parent_identity": parent_identity.strip(),
        "variant_identity": variant_identity.strip() if variant_identity else None,
        "entries": [{"semester": r["semester"], "snapshot_key": r["snapshot_key"],
                     "course_id": r["course_id"], "fingerprint": r["fingerprint"],
                     **({"offering_id": r["offering_id"]} if "offering_id" in r else {})}
                    for r in selected],
    }


def write_output(value, output, fmt):
    """Exclusive creation avoids clobbering the database or any existing file."""
    if output:
        stream = open(output, "x", encoding="utf-8", newline="")
    else:
        stream = sys.stdout
    try:
        if fmt == "json":
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        else:
            records = value["records"]
            if records:
                writer = csv.DictWriter(stream, fieldnames=list(records[0]))
                writer.writeheader()
                for row in records:
                    writer.writerow({k: json.dumps(v, ensure_ascii=False, sort_keys=True)
                                     if isinstance(v, (dict, list)) else v
                                     for k, v in row.items()})
    finally:
        if output:
            stream.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("summary", "frequency", "offerings", "confirm"))
    parser.add_argument("--db", default=DB_PATH)
    parser.add_argument("--semesters", nargs="+", default=list(DEFAULT_SEMESTERS))
    parser.add_argument("--snapshot-key", default="current")
    parser.add_argument("--review", action="append", default=[], help="外部人工確認 JSON，可重複指定")
    parser.add_argument("--course", help="完整課名")
    parser.add_argument("--variant", help="完整子項名稱")
    parser.add_argument("--format", choices=("json", "csv"), default="json")
    parser.add_argument("--output", help="新檔案路徑；不可覆寫")
    parser.add_argument("--parent-identity", help="人工確認的母課程識別")
    parser.add_argument("--variant-identity", help="人工確認的子項識別")
    parser.add_argument("--reviewer", help="人工確認者")
    parser.add_argument("--evidence", help="人工確認依據")
    args = parser.parse_args(argv)
    try:
        data = read_history(args.db, args.semesters, args.snapshot_key)
        rows = match(data["offerings"], load_reviews(args.review))
        if args.action == "confirm":
            if not args.output or args.format != "json" or not args.course:
                parser.error("confirm 需要 --course 與新建的 JSON --output")
            if any(item["state"] != "present" for item in data["coverage"]):
                raise ValueError("學期缺失或空快照，不可建立確認檔")
            result = prepare_review(rows, args.course, args.variant, args.parent_identity,
                                    args.variant_identity, args.reviewer, args.evidence)
            write_output(result, args.output, "json")
            return 0
        selected = [r for r in rows if (not args.course or r["normalized_name"] == normalize(args.course))
                    and (not args.variant or r["subject_variant"] == normalize(args.variant))]
        stats = summary(data, selected)
        stats["filter"] = {"course": args.course, "variant": args.variant}
        # These values describe the query's matching rules, not confirmed identities.
        if args.action == "summary":
            result = stats
            records = []
            for sem in stats["semesters"]:
                counts = Counter((r["clean"].get("division") or "未知",
                                  r["clean"].get("category") or UNMARKED)
                                 for r in selected if r["semester"] == sem["semester"])
                for (division, category), count in sorted(counts.items()):
                    records.append({"semester": sem["semester"], "snapshot_key": sem["snapshot_key"],
                                    "state": sem["state"], "division": division,
                                    "category": category, "offerings": count})
                if not counts:
                    records.append({"semester": sem["semester"], "snapshot_key": sem["snapshot_key"],
                                    "state": sem["state"], "division": None, "category": None,
                                    "offerings": None if sem["state"] == "missing" else 0})
        else:
            records = frequency(selected) if args.action == "frequency" else offering_details(selected)
            result = {"summary": stats, "records": records}
        write_output({"records": records} if args.format == "csv" else result, args.output, args.format)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
        print(f"分析失敗：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

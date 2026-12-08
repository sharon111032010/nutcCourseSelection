"""Candidate-key diagnostics; none of these candidates asserts identity."""
import json
from collections import defaultdict
from copy import deepcopy

from backend.crawler.relation_claims import extract_relation_claims


def diagnose_relation_claims(observations):
    """Report claims and their observation-wide target status, without linking rows.

    ``conflicting`` means multiple distinct parsed targets; ``unresolved``
    means at least one claim could not be parsed; ``single_target`` means all
    claims parsed to the same target. None establishes a real relationship.
    Observations without claims produce no entries.
    """
    result = []
    for index, item in enumerate(observations):
        claims = extract_relation_claims(item.get("raw", {}))
        targets = {claim["declared_target_class"] for claim in claims
                   if claim["parse_status"] == "parsed"}
        if len(targets) > 1:
            target_status = "conflicting"
        elif any(claim["parse_status"] != "parsed" for claim in claims):
            target_status = "unresolved"
        else:
            target_status = "single_target"
        for claim in claims:
            result.append({"observation_id": index,
                           "provenance": deepcopy(item.get("provenance", {})),
                           "observation_target_status": target_status,
                           **claim})
    return result


def diagnose(observations):
    candidates = {
        "course_id": ("semester", "course_id"),
        "division_course_id": ("semester", "division", "course_id"),
        "class_group": ("semester", "division", "course_id", "class_name", "group"),
        "ccid": ("semester", "ccid"),
    }
    report = {}
    for name, fields in candidates.items():
        groups = defaultdict(list)
        for item in observations:
            clean = item["clean"]
            key = tuple(item.get(field) if field == "semester" else clean.get(field) for field in fields)
            groups[key].append(item)
        collisions = []
        for key, rows in groups.items():
            if len(rows) < 2:
                continue
            cleaned = {json.dumps(row["clean"], sort_keys=True, ensure_ascii=False) for row in rows}
            raw = {json.dumps(row["raw"], sort_keys=True, ensure_ascii=False) for row in rows}
            collisions.append({"key": key, "count": len(rows), "clean_variants": len(cleaned),
                               "raw_variants": len(raw), "ambiguous": len(cleaned) > 1 or len(raw) > 1})
        report[name] = collisions
    return report


def classify(observations, *, complete=True):
    """Classify source rows without asserting or merging offering identities.

    Each observation is a separate candidate. A repeated source row is only
    evidence of a possible duplicate, never a confirmed offering relationship.
    """
    reasons = [set() for _ in observations]
    incidents = []

    def valid_course_id(value):
        return isinstance(value, str) and bool(value.strip())

    def valid_ccid(value):
        return isinstance(value, int) and not isinstance(value, bool) and value > 0

    def position(index):
        item = observations[index]
        return {"observation_id": index, **item.get("provenance", {})}

    def incident(labels, indexes, fields=()):
        labels = sorted(set(labels))
        if not labels:
            return
        for index in indexes:
            reasons[index].update(labels)
        incidents.append({"labels": labels, "fields": sorted(fields),
                          "sources": [position(i) for i in indexes]})

    for index, item in enumerate(observations):
        clean, provenance = item.get("clean", {}), item.get("provenance", {})
        missing = []
        for field, value in (("semester", item.get("semester")),
                             ("division", clean.get("division")),
                             ("course_id", clean.get("course_id")),
                             ("ccid", clean.get("ccid")),
                             ("queried_clsno", provenance.get("clsno")),
                             ("queried_class_name", provenance.get("class_name")),
                             ("list_url", provenance.get("list_url")),
                             ("page", provenance.get("page")),
                             ("row", provenance.get("row"))):
            if (not value or (isinstance(value, str) and not value.strip()) or
                    (field == "division" and value not in ("day", "night")) or
                    (field == "course_id" and not valid_course_id(value)) or
                    (field == "ccid" and not valid_ccid(value)) or
                    (field in ("page", "row") and
                     (not isinstance(value, int) or isinstance(value, bool) or value < 1))):
                missing.append(field)
        if missing:
            incident(["MISSING_ID_OR_CONTEXT"], [index], missing)
        if not complete:
            incident(["INCOMPLETE_SOURCE"], [index])

    # An observation missing either source identifier could correspond to any
    # otherwise-singleton candidate. Do not infer that unrelated-looking rows
    # are safe when a collision cannot be ruled out across the snapshot.
    unknown_identity = [i for i, item in enumerate(observations)
                        if not valid_course_id(item.get("clean", {}).get("course_id")) or
                        not valid_ccid(item.get("clean", {}).get("ccid"))]
    if unknown_identity and len(observations) > 1:
        incident(["POSSIBLE_MISSING_ID_COLLISION"], list(range(len(observations))),
                 ["course_id", "ccid"])

    for key_field in ("ccid", "course_id"):
        groups = defaultdict(list)
        for index, item in enumerate(observations):
            value = item.get("clean", {}).get(key_field)
            if value:
                groups[(item.get("semester"), value)].append(index)
        for indexes in groups.values():
            if len(indexes) < 2:
                continue
            items = [observations[i] for i in indexes]
            fields = set()
            for part in ("raw", "clean"):
                keys = set().union(*(item.get(part, {}).keys() for item in items))
                for field in keys:
                    values = {json.dumps(item.get(part, {}).get(field), sort_keys=True,
                                         ensure_ascii=False) for item in items}
                    if len(values) > 1:
                        fields.add(f"{part}.{field}")
            labels = set()
            clean = [item.get("clean", {}) for item in items]
            if key_field == "ccid":
                if fields:
                    labels.add("SAME_CCID_DIFFERENT_CONTENT")
                else:
                    labels.add("REPEATED_OBSERVATION_CANDIDATE")
            if key_field == "course_id" and len({c.get("ccid") for c in clean}) > 1:
                labels.add("SAME_COURSE_ID_DIFFERENT_CCID")
            if len({c.get("division") for c in clean}) > 1:
                labels.add("CROSS_DIVISION")
            if any(len({c.get(field) for c in clean}) > 1 for field in ("class_name", "group")):
                labels.add("CLASS_OR_GROUP_CONFLICT")
            # A shared old tuple is unsafe even when ccid is missing or equal.
            if key_field == "course_id" and not labels:
                labels.add("SAME_CCID_DIFFERENT_CONTENT" if fields else
                           "REPEATED_OBSERVATION_CANDIDATE")
            incident(labels, indexes, fields)

    return {"incidents": incidents,
            "candidates": [{"observation_id": i, "reasons": sorted(value)}
                           for i, value in enumerate(reasons)]}

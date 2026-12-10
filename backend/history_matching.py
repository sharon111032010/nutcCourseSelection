"""Conservative, explainable parent/variant candidates and external reviews."""

import hashlib
import json
import unicodedata
from collections import defaultdict

RULE_VERSION = "1"


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").split())


def fingerprint(row):
    data = {key: row[key] for key in
            ("semester", "snapshot_key", "course_id", "clean", "raw", "classes")}
    if "offering_id" in row:
        data["offering_id"] = row["offering_id"]
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def locator(row):
    # This locates a row within its own snapshot, never a cross-term identity.
    return (row["semester"], row["snapshot_key"], row.get("offering_id", row["course_id"]))


def _classify(items):
    categories = {normalize(r["clean"].get("category")) for r in items}
    credits = {r["clean"].get("credits") for r in items}
    known_categories = categories - {""}
    known_credits = credits - {None}
    flags = []
    if len(known_categories) > 1 or len(known_credits) > 1:
        return "conflict", ["領域或學分不一致"]
    if "" in categories:
        flags.append("來源未標示領域")
    if None in credits:
        return "unknown", flags + ["學分未知"]
    if len({r["semester"] for r in items}) < 2:
        return "unknown", flags + ["僅見單一學期"]
    return "candidate", flags


def match(rows, reviews=()):
    """Return one annotated row per offering; candidate never means confirmed."""
    parent_groups, variant_groups = defaultdict(list), defaultdict(list)
    for row in rows:
        clean = row["clean"]
        name = normalize(clean.get("course_name"))
        variant = normalize(clean.get("pe_activity"))
        if name:
            parent_groups[name].append(row)
            if variant:
                variant_groups[(name, variant)].append(row)
    parent_results = {key: _classify(items) for key, items in parent_groups.items()}
    variant_results = {key: _classify(items) for key, items in variant_groups.items()}
    annotated = []
    for row in rows:
        clean = row["clean"]
        name, variant = normalize(clean.get("course_name")), normalize(clean.get("pe_activity"))
        parent_status, parent_reasons = parent_results[name] if name else ("unknown", ["課名未知"])
        variant_status, variant_reasons = (
            variant_results[(name, variant)] if name and variant
            else ("unknown", ["來源未標示可辨識子項"])
        )
        if variant and parent_status == "conflict":
            variant_status, variant_reasons = "conflict", ["母課程候選存在領域或學分衝突"]
        annotated.append({
            **{k: v for k, v in row.items() if k != "_source_fingerprint"},
            "normalized_name": name, "subject_variant": variant or None,
            "parent_status": parent_status, "parent_reasons": parent_reasons,
            "variant_status": variant_status, "variant_reasons": variant_reasons,
            "parent_identity": None, "variant_identity": None,
            "fingerprint": row["_source_fingerprint"] if "_source_fingerprint" in row else fingerprint(row),
        })
    apply_reviews(annotated, reviews)
    return annotated


def apply_reviews(rows, reviews):
    by_locator = {locator(row): row for row in rows}
    if len(by_locator) != len(rows):
        raise ValueError("來源快照中有重複開課識別")
    seen_parent, seen_variant = {}, {}
    identities = {}
    for review in reviews:
        if review.get("rule_version") != RULE_VERSION:
            raise ValueError("人工確認的規則版本不符")
        if not all(isinstance(review.get(k), str) and review[k].strip()
                   for k in ("reviewer", "evidence", "parent_identity", "created_at")):
            raise ValueError("人工確認缺少審核者、證據、時間或母課程識別")
        entries = review.get("entries")
        if not isinstance(entries, list) or not entries:
            raise ValueError("人工確認沒有開課紀錄")
        for item in entries:
            key = (item.get("semester"), item.get("snapshot_key"),
                   item.get("offering_id", item.get("course_id")))
            row = by_locator.get(key)
            if (row is None or item.get("course_id") != row["course_id"] or
                    item.get("fingerprint") != row["fingerprint"]):
                raise ValueError(f"人工確認已過期或開課不存在：{key}")
            if row["parent_status"] == "conflict":
                raise ValueError(f"衝突候選不能直接確認：{key}")
            parent, variant = review["parent_identity"], review.get("variant_identity")
            if variant and (not row["subject_variant"] or row["variant_status"] == "conflict"):
                raise ValueError(f"無法確認未知或衝突子項：{key}")
            if key in seen_parent and seen_parent[key] != parent:
                raise ValueError(f"母課程人工確認互相衝突：{key}")
            if variant and key in seen_variant and seen_variant[key] != variant:
                raise ValueError(f"子項人工確認互相衝突：{key}")
            seen_parent[key] = parent
            if variant:
                seen_variant[key] = variant
                variant_key = (parent, row["subject_variant"])
                previous_variant = identities.setdefault(variant, variant_key)
                if previous_variant != variant_key:
                    raise ValueError("不同母課程或不同子項不可使用相同子項 identity")
            row["parent_identity"] = parent
            row["parent_status"] = "confirmed"
            if variant:
                row["variant_identity"] = variant
                row["variant_status"] = "confirmed"
            row.setdefault("reviews", []).append({
                k: review.get(k) for k in
                ("reviewer", "evidence", "created_at", "parent_identity", "variant_identity")
            })

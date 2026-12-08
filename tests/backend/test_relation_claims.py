"""Offline relation-claim diagnostics; all HTML below is synthetic."""
import copy

import pytest

from backend.course_observations import classify, diagnose, diagnose_relation_claims
from backend.crawler.cleaner import clean_course
from backend.crawler.relation_claims import PARSER_VERSION, extract_relation_claims
from tests.backend.helpers import make_raw_row


def observation(*, clsno, query_class, **changes):
    raw = make_raw_row(**changes)
    return {
        "semester": "1151",
        "raw": raw,
        "clean": clean_course(raw, "1151", "day"),
        "provenance": {"clsno": clsno, "class_name": query_class,
                       "list_url": "synthetic", "page": 1, "row": 1},
    }


def test_no_claim():
    assert extract_relation_claims(make_raw_row()) == []
    assert diagnose_relation_claims([observation(clsno="A", query_class="甲")]) == []


@pytest.mark.parametrize("html", [
    "合併至 護理五甲",
    "<span>合併至&nbsp;<b>護理五甲</b></span>",
    "課名<br>（合併至&#32;護理五甲）",
    "課名 &amp; 備註 <em>(合併至 護理五甲)</em>",
])
def test_synthetic_html_recognizes_declared_target_without_changing_source(html):
    raw = make_raw_row(subject_html=html)
    before = copy.deepcopy(raw)
    claims = extract_relation_claims(raw)
    assert len(claims) == 1
    assert claims[0] == {
        "relation_type": "merged_into",
        "raw_text": html,
        "matched_text": claims[0]["matched_text"],
        "source_field": "subject_html",
        "declared_target_class": "護理五甲",
        "parse_status": "parsed",
        "parser_version": PARSER_VERSION,
    }
    assert raw == before


@pytest.mark.parametrize(("text", "relation", "status"), [
    ("<em>(另併資四1)</em>英文閱讀", "other_merge", "unresolved"),
    ("合併至", "merged_into", "unresolved"),
    ("合併至   ", "merged_into", "unresolved"),
    ("合併至 護理五甲、護理五乙", "merged_into", "ambiguous"),
    ("合併至 護理五甲／護理五乙", "merged_into", "ambiguous"),
    ("合併至 護理五甲（或護理五乙）", "merged_into", "ambiguous"),
    ("課名（合併至 護理五甲）或護理五乙", "merged_into", "ambiguous"),
    ("課名 (合併至 護理五甲) 或未知班級", "merged_into", "ambiguous"),
    ("課名（合併至 護理五甲）／護理五乙", "merged_into", "ambiguous"),
    ("合併至 護理五甲或護理五乙", "merged_into", "ambiguous"),
    ("合併至 護理五甲護理五乙", "merged_into", "unresolved"),
    ("合併至 護理五甲 合併至 護理五乙", "merged_into", "ambiguous"),
    ("合併至 ???", "merged_into", "unresolved"),
    ("合併至 護理五甲 額外文字", "merged_into", "unresolved"),
    ("合併到 護理五甲", "unknown_merge", "unresolved"),
    ("合併 護理五甲", "unknown_merge", "unresolved"),
])
def test_unresolved_and_ambiguous_forms(text, relation, status):
    claims = extract_relation_claims(make_raw_row(subject_html=text))
    assert claims
    assert all(claim["relation_type"] == relation for claim in claims)
    assert all(claim["parse_status"] == status for claim in claims)
    assert all(claim["declared_target_class"] is None for claim in claims)
    assert all(claim["raw_text"] == text for claim in claims)


@pytest.mark.parametrize(("subject", "parse_status", "target", "observation_status"), [
    ("課名（合併至 護理五甲）或護理五乙", "ambiguous", None, "unresolved"),
    ("課名（合併至 護理五甲）\n或護理五乙", "ambiguous", None, "unresolved"),
    ("課名（合併至 護理五甲）\r\n或護理五乙", "ambiguous", None, "unresolved"),
    ("課名（合併至 護理五甲）<br>或護理五乙", "ambiguous", None, "unresolved"),
    ("課名（合併至 護理五甲）<br>及護理五乙", "ambiguous", None, "unresolved"),
    ("課名（合併至 護理五甲）", "parsed", "護理五甲", "single_target"),
    ("課名（合併至 護理五甲）<br>備註", "parsed", "護理五甲", "single_target"),
])
def test_closing_bracket_continuations_preserve_observation(
        subject, parse_status, target, observation_status):
    row = observation(clsno="A", query_class="甲", subject_html=subject)
    before = copy.deepcopy(row)
    claims = extract_relation_claims(row["raw"])
    assert len(claims) == 1
    assert claims[0]["parse_status"] == parse_status
    assert claims[0]["declared_target_class"] == target
    assert claims[0]["raw_text"] == subject
    assert claims[0]["source_field"] == "subject_html"

    diagnosis = diagnose_relation_claims([row])
    assert len(diagnosis) == 1
    assert {key: diagnosis[0][key] for key in claims[0]} == claims[0]
    assert diagnosis[0]["observation_target_status"] == observation_status
    assert diagnosis[0]["provenance"] == before["provenance"]
    assert row == before
    diagnosis[0]["provenance"]["class_name"] = "changed"
    assert row == before


def test_other_parser_field_is_reported_without_guessing_a_code():
    raw = make_raw_row(teacher="合併至 護理五甲")
    claim = extract_relation_claims(raw)[0]
    assert claim["source_field"] == "teacher"
    assert claim["declared_target_class"] == "護理五甲"
    assert "class_code" not in claim


@pytest.mark.parametrize(("subject", "teacher", "status", "targets", "parse_statuses"), [
    ("合併至 護理五甲", "合併至 護理五乙", "conflicting",
     ["護理五甲", "護理五乙"], ["parsed", "parsed"]),
    ("合併至 護理五甲", "合併至 護理五甲", "single_target",
     ["護理五甲", "護理五甲"], ["parsed", "parsed"]),
    ("合併至 護理五甲", "合併至", "unresolved",
     ["護理五甲", None], ["parsed", "unresolved"]),
    ("合併至 護理五甲", "合併到 護理五乙", "unresolved",
     ["護理五甲", None], ["parsed", "unresolved"]),
    ("課名（合併至 護理五甲）或護理五乙", "教師甲", "unresolved",
     [None], ["ambiguous"]),
    ("合併至", "教師甲", "unresolved", [None], ["unresolved"]),
    ("合併到 護理五甲", "教師甲", "unresolved", [None], ["unresolved"]),
    ("課名（合併至 護理五甲）", "教師甲", "single_target",
     ["護理五甲"], ["parsed"]),
])
def test_observation_target_status_preserves_claims_and_source(
        subject, teacher, status, targets, parse_statuses):
    rows = [observation(clsno="A", query_class="甲",
                        subject_html=subject, teacher=teacher)]
    before = copy.deepcopy(rows)
    classification = classify(rows)
    claims = diagnose_relation_claims(rows)
    assert [claim["declared_target_class"] for claim in claims] == targets
    assert [claim["parse_status"] for claim in claims] == parse_statuses
    assert all(claim["observation_target_status"] == status for claim in claims)
    assert [claim["source_field"] for claim in claims] == (
        ["subject_html", "teacher"] if len(targets) == 2 else ["subject_html"])
    for claim in claims:
        assert claim["observation_id"] == 0
        assert claim["raw_text"] == rows[0]["raw"][claim["source_field"]]
        assert claim["provenance"] == rows[0]["provenance"]
    assert rows == before
    assert classify(rows) == classification
    claims[0]["provenance"]["class_name"] = "changed"
    assert rows == before


def test_target_conflicts_are_limited_to_each_observation():
    rows = [
        observation(clsno="A", query_class="甲", subject_html="合併至 護理五甲"),
        observation(clsno="B", query_class="乙", subject_html="合併至 護理五乙"),
    ]
    claims = diagnose_relation_claims(rows)
    assert [claim["observation_target_status"] for claim in claims] == [
        "single_target", "single_target"]


def test_conflict_remains_visible_with_an_additional_unresolved_claim():
    row = observation(clsno="A", query_class="甲",
                      subject_html="合併至 護理五甲",
                      time_raw="合併至", teacher="合併至 護理五乙")
    before = copy.deepcopy(row)
    claims = diagnose_relation_claims([row])
    assert [claim["parse_status"] for claim in claims] == [
        "parsed", "unresolved", "parsed"]
    assert [claim["observation_target_status"] for claim in claims] == [
        "conflicting", "conflicting", "conflicting"]
    assert row == before


def test_same_identifiers_without_claim_do_not_imply_relationship():
    rows = [
        observation(clsno="A", query_class="甲", course_id="D23006", ccid=23006,
                    class_name="護理五甲", teacher="教師甲"),
        observation(clsno="B", query_class="乙", course_id="D23006", ccid=23006,
                    class_name="護理五乙", teacher="教師乙"),
    ]
    before = copy.deepcopy(rows)
    classification = classify(rows)
    assert diagnose_relation_claims(rows) == []
    assert all(candidate["reasons"] for candidate in classification["candidates"])
    assert rows == before


def test_synthetic_nursing_example_is_a_claim_not_an_identity_decision():
    rows = [
        observation(clsno="A", query_class="護理五甲", course_id="D23006", ccid=23006,
                    class_name="護理五甲", subject_html="甲班課名", students_raw="40",
                    teacher="教師甲", time_raw=""),
        observation(clsno="B", query_class="護理五乙", course_id="D23006", ccid=23006,
                    class_name="護理五乙", subject_html="乙班課名<em>(合併至 護理五甲)</em>",
                    students_raw="35", teacher="教師乙", time_raw=""),
    ]
    before = copy.deepcopy(rows)
    classification_before = classify(rows)
    diagnosis_before = diagnose(rows)
    claims = diagnose_relation_claims(rows)
    assert len(claims) == 1
    assert claims[0]["observation_id"] == 1
    assert claims[0]["provenance"] == rows[1]["provenance"]
    assert claims[0]["declared_target_class"] == "護理五甲"
    assert claims[0]["parse_status"] == "parsed"
    assert claims[0]["raw_text"] == rows[1]["raw"]["subject_html"]
    assert all({"SAME_CCID_DIFFERENT_CONTENT", "CLASS_OR_GROUP_CONFLICT"}
               <= set(candidate["reasons"]) for candidate in classification_before["candidates"])
    assert sum(not candidate["reasons"] for candidate in classification_before["candidates"]) == 0
    assert classify(rows) == classification_before
    assert diagnose(rows) == diagnosis_before
    assert rows == before
    claims[0]["provenance"]["class_name"] = "changed"
    assert rows == before


def test_existing_repeat_and_missing_identifier_reasons_are_unchanged():
    first = observation(clsno="A", query_class="甲")
    repeated = observation(clsno="B", query_class="乙")
    missing = observation(clsno="C", query_class="丙", course_id="", ccid=None,
                          subject_html="合併至 護理五甲")
    rows = [first, repeated, missing]
    before = copy.deepcopy(rows)
    result = classify(rows)
    diagnose_relation_claims(rows)
    assert classify(rows) == result
    reasons = [set(candidate["reasons"]) for candidate in result["candidates"]]
    assert {"REPEATED_OBSERVATION_CANDIDATE", "POSSIBLE_MISSING_ID_COLLISION"} <= reasons[0]
    assert {"MISSING_ID_OR_CONTEXT", "POSSIBLE_MISSING_ID_COLLISION"} <= reasons[2]
    assert rows == before


def test_synthetic_forty_row_summary_remains_two_selectable():
    rows = []
    for i in range(19):
        for clsno, name in (("A", "護理五甲"), ("B", "護理五乙")):
            subject = "合成課程" + ("<em>(合併至 護理五甲)</em>" if clsno == "B" else "")
            rows.append(observation(clsno=clsno, query_class=name, course_id=f"D{i}",
                                    ccid=i + 1, class_name=name, subject_html=subject,
                                    students_raw="35" if clsno == "B" else "40"))
    rows += [
        observation(clsno="A", query_class="護理五甲", course_id="S1", ccid=100),
        observation(clsno="B", query_class="護理五乙", course_id="S2", ccid=101),
    ]
    before = copy.deepcopy(rows)
    classification = classify(rows)
    claims = diagnose_relation_claims(rows)
    assert len(claims) == 19
    assert all(claim["parse_status"] == "parsed" for claim in claims)
    assert sum(not candidate["reasons"] for candidate in classification["candidates"]) == 2
    assert sum(bool(candidate["reasons"]) for candidate in classification["candidates"]) == 38
    assert classify(rows) == classification
    assert rows == before

import hashlib
import json
import sqlite3

import pytest

from backend.app import app
from backend.history_matching import match
from backend.history_reader import read_history
from backend.history_store import HistoryStore
from backend.services import course_service
from test_history_api import offering


@pytest.fixture
def exploration(tmp_path, monkeypatch):
    path = tmp_path / "history.db"
    first = [
        offering("P100", "心理學", teacher="王老師", classes=("一班", "二班")),
        offering("P101", "心理學", teacher="王老師"),
        offering("L100", "語文", variant="手語", category=None, teacher="陳老師"),
        offering("U100", "未知學分", category=None, credits=None, teacher="王老師"),
        offering("C100", "衝突課", credits=2),
        offering("N100", "夜間", teacher="夜師"),
    ]
    first[-1]["clean"]["division"] = "night"
    first += [offering(f"F{i:03}", f"填充{i:03}", category="社會", teacher="甲老師")
              for i in range(130)]
    first[6 + 10]["clean"]["category"] = "ＣＡＴ"
    first[6 + 11]["clean"]["category"] = "cat"
    second = [
        offering("P200", "心理學", teacher="李老師"),
        offering("L200", "語文", variant="閩南語", category=None, teacher="陳老師"),
        offering("C200", "衝突課", credits=3),
    ]
    second[0]["clean"]["division"] = "night"
    store = HistoryStore(path)
    store.save_snapshot("1121", first, "now")
    store.save_snapshot("1122", second, "now")
    store.save_snapshot("1131", [], "now")
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", str(path))
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", ())
    monkeypatch.setattr(course_service.CourseCacheService, "start_update", lambda *a, **k: pytest.fail("不可爬取"))
    monkeypatch.setattr(course_service.CourseCacheService, "semesters", lambda *a: pytest.fail("不可讀取即時快取"))
    return path, app.test_client()


def get(client, **params):
    return client.get("/api/history/explore", query_string=params)


def names(response):
    assert response.status_code == 200, response.text
    return {r["name"] for r in response.json["results"]}


def test_empty_query_paginates_all_and_is_read_only(exploration):
    path, client = exploration
    before = hashlib.sha256(path.read_bytes()).digest()
    for sort in ("semesters", "offerings", "recent", "name"):
        gathered = []
        first = get(client, q="", sort=sort)
        assert first.status_code == 200
        assert first.json["pagination"]["total_groups"] == 135
        assert first.json["pagination"]["total_pages"] == 7
        version = first.json["data_version"]
        for page in range(1, 8):
            result = get(client, sort=sort, page=page, data_version=version)
            assert result.status_code == 200
            gathered.extend(r["name"] for r in result.json["results"])
        assert len(gathered) == len(set(gathered)) == 135
        assert get(client, sort=sort, page=8).json["results"] == []
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_same_offering_and_or_keyword_and_division(exploration):
    _, client = exploration
    both = names(get(client, semester=["1121", "1122"], category=["人文", "社會"], page_size=100))
    assert "心理學" in both and "填充000" in both
    assert "填充000" not in names(get(client, semester="1122", category=["人文", "社會"]))
    assert "心理學" not in names(get(client, semester="1121", teacher="李"))
    assert "心理學" in names(get(client, semester="1122", teacher="李", division="night"))
    assert "心理學" not in names(get(client, semester="1121", q="李"))
    for query in ("心理", "王老師", "ｐ１００"):
        assert "心理學" in names(get(client, q=query))
    assert names(get(client, q="P200", division="day")) == set()
    assert names(get(client, q="P200", division="night")) == {"心理學"}


def test_frequency_deduplicates_terms_and_preserves_full_matching(exploration):
    _, client = exploration
    assert "心理學" in names(get(client, q="心理", min_semesters=2))
    assert names(get(client, q="心理", semester="1121", min_semesters=2)) == set()
    result = get(client, q="心理", semester="1121").json["results"][0]
    assert result["matching"]["semester_count"] == 1
    assert result["matching"]["offering_count"] == 2
    assert result["matching"]["parent_status_counts"]["candidate"] == 2
    assert result["full_history"]["semester_count"] == 2
    assert result["full_history"]["offering_count"] == 3
    assert names(get(client, q="語文", min_semesters=2)) == {"語文"}
    assert names(get(client, q="心理", min_semesters=3)) == set()


def test_sort_uses_matched_counts_and_stable_name_tiebreaker(exploration):
    _, client = exploration
    offering_sorted = get(client, sort="offerings", page_size=100).json["results"]
    assert offering_sorted[0]["name"] == "心理學"
    assert offering_sorted[0]["matching"]["offering_count"] == 3
    frequency_sorted = get(client, sort="semesters", page_size=100).json["results"]
    frequencies = [r["matching"]["semester_count"] for r in frequency_sorted]
    assert frequencies == sorted(frequencies, reverse=True)
    recent_sorted = get(client, sort="recent", page_size=100).json["results"]
    latest = [max(r["matching"]["semesters"]) for r in recent_sorted]
    assert latest == sorted(latest, reverse=True)
    name_sorted = get(client, sort="name", page_size=100).json["results"]
    result_names = [r["name"] for r in name_sorted]
    assert result_names == sorted(result_names, key=lambda name: (name.casefold(), name))


def test_missing_values_status_and_disjunctive_facets(exploration):
    _, client = exploration
    assert names(get(client, q="未知學分", category_unmarked=1, credits_unknown=1,
                     parent_status="unknown")) == {"未知學分"}
    assert "未知學分" in names(get(client, q="未知學分", category=["人文"], category_unmarked=1,
                                  credits=[2], credits_unknown=1))
    assert names(get(client, q="衝突課", parent_status="conflict")) == {"衝突課"}
    result = get(client, q="心理", semester="1121", category="社會").json
    assert result["pagination"]["total_groups"] == 0
    facets = result["facets"]
    human = next(o for o in facets["category"] if o["value"] == "人文")
    assert human["group_count"] == 1
    assert all(o["group_count"] == 0 for o in facets["semester"])
    assert names(get(client, q="語文", category_unmarked=1)) == {"語文"}
    category_casefold = get(client, category="cat", page_size=100)
    assert names(category_casefold) == {"填充010", "填充011"}
    cats = [f for f in category_casefold.json["facets"]["category"] if f["value"] == "CAT"]
    assert len(cats) == 1 and cats[0]["group_count"] == 2
    assert set(get(client, q="語文").json["results"][0]["subject_variants"]) == {"手語", "閩南語"}
    frequency_facets = get(client, q="心理", min_semesters=2).json["facets"]["semester"]
    assert {f["value"]: f["group_count"] for f in frequency_facets}["1121"] == 0
    assert {f["value"]: f["group_count"] for f in frequency_facets}["1122"] == 0


@pytest.mark.parametrize("params", [
    {"q": "心理", "min_semesters": 1},
    {"q": "心理", "min_semesters": 2, "semester": ["1121", "1122"]},
    {"q": "心理", "min_semesters": 3},
    {"q": "語文", "category": ["人文", "社會"], "category_unmarked": 1,
     "min_semesters": 2, "parent_status": "candidate"},
    {"teacher": "王", "credits_unknown": 1, "parent_status": ["candidate", "unknown"]},
])
def test_facets_equal_replacing_that_dimension_with_one_option(exploration, params):
    _, client = exploration
    response = get(client, **params)
    assert response.status_code == 200
    dimensions = {
        "semester": ("semester",),
        "division": ("division",),
        "category": ("category", "category_unmarked"),
        "credits": ("credits", "credits_unknown"),
        "parent_status": ("parent_status",),
    }
    for dimension, keys in dimensions.items():
        for option in response.json["facets"][dimension]:
            replacement = {key: value for key, value in params.items() if key not in keys}
            if option["kind"] == "unmarked":
                replacement["category_unmarked"] = 1
            elif option["kind"] == "unknown":
                replacement["credits_unknown"] = 1
            else:
                replacement[dimension] = option["value"]
            result = get(client, **replacement)
            assert result.status_code == 200
            assert option["group_count"] == result.json["pagination"]["total_groups"], (
                dimension, option, replacement
            )


@pytest.mark.parametrize(("params", "expected"), [
    ({"semester": "1121", "division": "day"}, {"P100", "P101"}),
    ({"semester": ["1121", "1122"], "category": ["人文", "社會"],
      "parent_status": "candidate", "min_semesters": 2}, {"P100", "P101", "P200"}),
    ({"teacher": "李", "credits": 2}, {"P200"}),
    ({"semester": "1121", "min_semesters": 2}, set()),
    ({"parent_status": "unknown"}, set()),
])
def test_detail_marks_same_offerings_as_explore(exploration, params, expected):
    _, client = exploration
    response = client.get("/api/history/course", query_string={"name": "心理學", **params})
    assert response.status_code == 200
    offerings = response.json["offerings"]
    assert {row["course_id"] for row in offerings} == {"P100", "P101", "P200"}
    assert {row["course_id"] for row in offerings if row["matches_filter"]} == expected
    exploration_result = get(client, q="心理學", **params)
    assert exploration_result.json["matching_offering_count"] == len(expected)


def test_detail_without_filters_keeps_legacy_shape(exploration):
    _, client = exploration
    response = client.get("/api/history/course", query_string={"name": "心理學"})
    assert response.status_code == 200
    assert all("matches_filter" not in row for row in response.json["offerings"])


def test_detail_version_checks_snapshot_and_legacy_calls(exploration):
    path, client = exploration
    version = get(client, q="心理").json["data_version"]
    detail = client.get("/api/history/course", query_string={
        "name": "心理學", "data_version": version, "semester": "1121",
    })
    assert detail.status_code == 200
    assert {r["course_id"] for r in detail.json["offerings"] if r["matches_filter"]} == {"P100", "P101"}
    assert client.get("/api/history/course?name=心理學&data_version=invalid").status_code == 400
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE offerings SET fetched_at='changed' WHERE course_id='P100'")
    changed = client.get("/api/history/course", query_string={"name": "心理學", "data_version": version})
    assert changed.status_code == 409 and changed.json["error"]["code"] == "history_changed"
    assert client.get("/api/history/course?name=心理學").status_code == 200


def test_partial_review_and_data_version(exploration, tmp_path, monkeypatch):
    path, client = exploration
    data = read_history(path)
    row = next(r for r in match(data["offerings"]) if r["course_id"] == "P100")
    review = {
        "rule_version": "1", "reviewer": "隱私", "evidence": "不公開", "created_at": "now",
        "parent_identity": "id",
        "entries": [{"semester": row["semester"], "snapshot_key": row["snapshot_key"],
                     "course_id": row["course_id"], "fingerprint": row["fingerprint"]}],
    }
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setitem(app.config, "HISTORY_REVIEW_PATHS", [str(review_path)])
    first = get(client, q="心理")
    assert first.json["reviews_loaded"]
    counts = first.json["results"][0]["full_history"]["parent_status_counts"]
    assert counts["confirmed"] == 1 and counts["candidate"] == 2
    assert "隱私" not in first.text and "不公開" not in first.text
    selected = get(client, q="心理", parent_status="confirmed").json["results"][0]
    assert selected["matching"]["offering_count"] == 1
    assert selected["full_history"]["offering_count"] == 3
    detail = client.get("/api/history/course",
                        query_string={"name": "心理學", "parent_status": "confirmed"}).json
    assert {r["course_id"] for r in detail["offerings"] if r["matches_filter"]} == {"P100"}
    assert {r["parent_status"] for r in detail["offerings"]} == {"candidate", "confirmed"}
    version = first.json["data_version"]
    review_path.write_text(review_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert get(client, q="心理", data_version=version).status_code == 409
    stale_detail = client.get("/api/history/course",
                              query_string={"name": "心理學", "data_version": version})
    assert stale_detail.status_code == 409
    assert stale_detail.json["error"]["code"] == "history_changed"
    assert "隱私" not in stale_detail.text and "不公開" not in stale_detail.text
    assert str(tmp_path) not in stale_detail.text
    version = get(client).json["data_version"]
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE offerings SET fetched_at='changed' WHERE course_id='F000'")
    changed = get(client, data_version=version)
    assert changed.status_code == 409 and changed.json["error"]["code"] == "history_changed"


def test_missing_database_returns_existing_error_without_creation(exploration, tmp_path, monkeypatch):
    _, client = exploration
    missing = tmp_path / "missing.db"
    monkeypatch.setitem(app.config, "HISTORY_DB_PATH", str(missing))
    response = get(client)
    assert response.status_code == 503
    assert response.json["error"]["code"] == "history_db_missing"
    assert not missing.exists()


@pytest.mark.parametrize("query", [
    "page=0", "page_size=101", "sort=unsafe", "division=invalid", "semester=9999",
    "parent_status=wrong", "credits=-1", "credits_unknown=yes", "min_semesters=7",
    "q=x&q=y", "db=/tmp/file", "data_version=wrong", "category=",
])
def test_invalid_parameters(exploration, query):
    _, client = exploration
    response = client.get("/api/history/explore?" + query)
    assert response.status_code == 400
    assert response.json["error"]["code"] == "invalid_query"

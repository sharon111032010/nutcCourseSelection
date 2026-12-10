"""History-wide provenance must only claim checks passed for complete coverage."""

import importlib

import pytest

from backend.app import _history_provenance


def coverage(semester, status="passed", identity="unverified", state="present"):
    return {"semester": semester, "state": state,
            "provenance": {"source_identity": identity, "source_consistency": status}}


@pytest.mark.parametrize("entries,passed", [
    ([coverage("1001"), coverage("1002")], True),
    ([coverage("1001"), coverage("1002", status="not_checked")], False),
    ([coverage("1001"), coverage("1002", identity="unknown")], False),
    ([coverage("1001"), coverage("1002", state="missing")], False),
    ([coverage("1001"), {"semester": "1002", "state": "present"}], False),
    ([], False),
])
def test_history_provenance_requires_all_published_terms_to_pass(entries, passed):
    result = _history_provenance({"coverage": entries})
    assert result == {"source_identity": "unverified" if passed else "unknown",
                      "source_consistency": "passed" if passed else "not_checked"}


def test_summary_exposes_aggregate_provenance_to_the_history_page(monkeypatch):
    module = importlib.import_module("backend.app")
    data = {"coverage": [
        {**coverage("1001"), "offerings": 1},
        {**coverage("1002"), "offerings": 1},
    ]}
    monkeypatch.setattr(module, "_history_data", lambda **_kwargs: (data, [], False))
    response = module.app.test_client().get("/api/history/summary")
    assert response.status_code == 200
    assert response.json["provenance"]["source_consistency"] == "passed"
    assert all(item["provenance"]["source_consistency"] == "passed"
               for item in response.json["semesters"])

    data["coverage"][1]["provenance"]["source_consistency"] = "not_checked"
    response = module.app.test_client().get("/api/history/summary")
    assert response.status_code == 200
    assert response.json["provenance"]["source_consistency"] == "not_checked"

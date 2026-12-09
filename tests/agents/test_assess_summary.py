import json

import pytest

from agents.assess_summary import summarize_attempt

RECORD = {"error_code": "review_not_passed", "rounds": [
    {"round": 1, "grounding_issues": ["claims[0]: x"], "analyst": {"text": "secret"}},
    {"round": 2, "grounding_issues": [], "review_issues": ["summary: x"],
     "review_codes": {"categories": ["summary"], "rejected_metric_ids": [], "summary_phrase": True, "rejected_checks": []}},
    {"round": 3, "reviewer_error": "reviewer_unavailable", "grounding_issues": []},
]}


def test_summary_keeps_counts_and_codes_only():
    s = summarize_attempt(RECORD, passed=False)
    assert s["outcome"] == "review_not_passed"
    assert s["rounds"][0] == {"round": 1, "grounding": 1, "review": [], "rejected_metric_ids": [],
                              "summary_phrase": False, "rejected_checks": [], "contract": 0}
    assert s["rounds"][1]["review"] == ["summary"] and s["rounds"][1]["summary_phrase"] is True
    assert s["rounds"][2]["error"] == "reviewer_unavailable"
    assert "secret" not in json.dumps(s) and "summary: x" not in json.dumps(s)


@pytest.mark.parametrize("record, outcome", [(None, "unknown"), ("x", "unknown"),
                                             ({"error": "agents_disabled"}, "agents_disabled")])
def test_summary_tolerates_missing_record(record, outcome):
    assert summarize_attempt(record, passed=False) == {"outcome": outcome, "rounds": []}


def test_passed_attempt():
    assert summarize_attempt({"rounds": []}, passed=True)["outcome"] == "passed"


def test_permanent_round_error_is_marked():
    record = {"error_code": "reviewer_unavailable", "error_kind": "permanent", "rounds": []}
    assert summarize_attempt(record, passed=False) == {"outcome": "reviewer_unavailable", "rounds": [], "permanent": True}
    for other in ({**record, "error_kind": "transient"}, {"error_code": "analyst_unavailable", "rounds": []},
                  {"error_code": "review_not_passed", "error_kind": "permanent", "rounds": []}):
        assert "permanent" not in summarize_attempt(other, passed=False)


def test_malformed_values_fall_back_to_zero_and_empty():
    record = {"error_code": "contract_invalid", "rounds": [
        "junk",
        {"round": "2", "grounding_issues": None, "contract_issues": ["loc: msg"], "analyst_error": "oops: detail",
         "review_codes": {"categories": ["summary", "free text"], "rejected_metric_ids": ["PG:ok", "not an id", 3],
                          "summary_phrase": "yes", "rejected_checks": [0, "1", True]}},
    ]}
    s = summarize_attempt(record, passed=False)
    assert s == {"outcome": "contract_invalid", "rounds": [
        {"round": 0, "grounding": 0, "review": ["summary"], "rejected_metric_ids": ["PG:ok"],
         "summary_phrase": False, "rejected_checks": [0], "contract": 1, "error": "analyst_unavailable"},
    ]}
    assert summarize_attempt({"error_code": "Traceback: secret", "rounds": "x"}, passed=False) == {
        "outcome": "unknown", "rounds": []}
    assert summarize_attempt({"error_code": ["review_not_passed"]}, passed=False) == {"outcome": "unknown", "rounds": []}

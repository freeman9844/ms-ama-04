from agents.assess_summary import AGENTS_DISABLED, ERROR_CODES, summarize_attempt
from agents.underwriting import REVIEW_CATEGORIES as AGENT_CATEGORIES
from agents.underwriting import ROUND_ERROR_CODES
from opsmetrics.assess import ERRORS, OUTCOMES, REVIEW_CATEGORIES, assess_diagnostics, clean_attempts


def _doc(steps, attempts=None, reached=True):
    return {"steps": [{"step": "assess", "outcome": o, "agent": True} for o in steps],
            "timeline": [{"status": "awaiting_officer", "at": "2026-12-08T00:00:00+00:00"}] if reached else [],
            **({"assessment_attempts": attempts} if attempts is not None else {})}


def ROUND(**kw):
    return {"round": 1, "grounding": 0, "review": [], "rejected_metric_ids": [], "summary_phrase": False,
            "rejected_checks": [], "contract": 0, **kw}


def test_review_categories_match_agents():
    assert REVIEW_CATEGORIES == AGENT_CATEGORIES


def test_outcomes_and_errors_match_agents():
    # activity_failed는 오케스트레이터가 활동 예외에 붙인다.
    assert OUTCOMES == ERROR_CODES | {"passed", AGENTS_DISABLED, "unknown", "activity_failed"}
    rounds = [{"round": 1, "analyst_error": "x"}, {"round": 2, "reviewer_error": "x"}]
    emitted = [r["error"] for r in summarize_attempt({"rounds": rounds}, passed=False)["rounds"]]
    assert tuple(emitted) == ERRORS == ROUND_ERROR_CODES


def test_rates_come_from_steps_even_without_attempts():
    d = assess_diagnostics([_doc(["ok"]), _doc(["failed", "ok"]), _doc(["failed", "failed"], reached=False), {"steps": []}])
    assert (d["applications"], d["first_pass"], d["reached_officer"], d["recorded"]) == (3, 1, 2, 0)
    assert d["first_pass_rate"] == 1 / 3 and d["reach_rate"] == 2 / 3
    assert d["problem_rounds"] == 0 and d["fix"] == []


def test_empty_docs_have_no_rates():
    d = assess_diagnostics([])
    assert (d["applications"], d["first_pass_rate"], d["reach_rate"], d["shares"]) == (0, None, None, {})


def test_category_shares_and_fix_rule():
    attempts = [{"attempt": 1, "outcome": "review_not_passed", "rounds": [
        ROUND(review=["claims"], rejected_metric_ids=["M:dscr"]),
        ROUND(review=["claims", "language"], rejected_metric_ids=["M:dscr"]),
        ROUND(grounding=2), ROUND(review=["summary"]), ROUND(review=["claims"]), ROUND()]}]
    d = assess_diagnostics([_doc(["failed"], attempts)])
    assert d["problem_rounds"] == 5 and d["categories"]["claims"] == 3
    assert d["fix"] == ["claims", "grounding", "summary", "language"]   # 0.6, 그다음 0.2 동률은 CATEGORIES 순서
    assert d["top_metric_ids"] == [["M:dscr", 2]] and d["outcomes"] == {"review_not_passed": 1}


def test_fix_falls_back_to_largest_category_and_counts_errors():
    rounds = [ROUND(error="reviewer_unavailable"), ROUND(error="reviewer_unavailable"),
              ROUND(error="analyst_unavailable"), ROUND(contract=1), ROUND(grounding=1),
              *(ROUND(review=[c]) for c in AGENT_CATEGORIES)]
    attempts = [{"attempt": 1, "outcome": "reviewer_unavailable", "rounds": rounds},
                {"attempt": 2, "outcome": "activity_failed", "rounds": []}]
    d = assess_diagnostics([_doc(["failed", "failed"], attempts, reached=False), _doc([], [])])
    assert d["problem_rounds"] == 11 and d["categories"]["reviewer_unavailable"] == 2 and d["recorded"] == 1
    assert max(d["shares"].values()) < 0.20
    assert d["fix"] == ["reviewer_unavailable"]
    assert d["outcomes"] == {"reviewer_unavailable": 1, "activity_failed": 1}


def test_unhashable_codes_do_not_crash():
    attempts = [{"attempt": 1, "outcome": ["x"], "rounds": [ROUND(review=[["claims"], {"a": 1}], error={"e": 1})]},
                {"attempt": 2, "outcome": {"o": 1}, "rounds": []}]
    assert [a["outcome"] for a in clean_attempts(attempts)] == ["unknown", "unknown"]
    assert clean_attempts(attempts)[0]["rounds"][0]["review"] == []
    d = assess_diagnostics([_doc(["failed"], attempts)])
    assert d["outcomes"] == {"unknown": 2} and d["problem_rounds"] == 0
def test_permanent_flag_survives_projection_only_when_true():
    attempts = [{"attempt": 1, "outcome": "analyst_unavailable", "rounds": [], "permanent": True},
                {"attempt": 2, "outcome": "analyst_unavailable", "rounds": [], "permanent": "yes"}]
    assert [a.get("permanent") for a in clean_attempts(attempts)] == [True, None]

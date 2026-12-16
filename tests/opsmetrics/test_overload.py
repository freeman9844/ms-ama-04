from journey.orchestration import _TRANSIENT

from opsmetrics.overload import TRANSIENT, overload_verdict


def _doc(i, attempts, *, reached):
    timeline = [{"status": "awaiting_officer", "at": "2026-12-20T01:05:00+00:00"}] if reached else []
    return {"application_id": f"load-1-{i:02d}", "status": "awaiting_officer" if reached else "failed",
            "timeline": timeline, "assessment_attempts": attempts}


def _a(n, outcome, **extra):
    return {"attempt": n, "outcome": outcome, "rounds": [], **extra}


def test_transient_matches_orchestration():
    assert TRANSIENT == _TRANSIENT


def test_overload_verdict_splits_failures():
    docs = [
        _doc(1, [_a(1, "analyst_unavailable"), _a(2, "activity_failed"), _a(3, "analyst_unavailable")], reached=False),
        _doc(2, [_a(1, "review_not_passed"), _a(2, "review_not_passed")], reached=False),
        _doc(3, [_a(1, "analyst_unavailable", permanent=True)], reached=False),
        _doc(4, [_a(1, "analyst_unavailable"), _a(2, "passed")], reached=True),
        _doc(5, [_a(1, "passed")], reached=True),
    ]
    v = overload_verdict(docs, submitted=6)  # 6번째 신청은 문서가 없다(미도달)
    assert v["submitted"] == 6 and v["reached"] == 2
    assert v["transient_failed"] == 1
    assert v["content_failed"] == {"review_not_passed": 1, "analyst_unavailable": 1}
    assert v["unreached"] == 1
    assert v["retried"] == 3  # 1번 신청 2회 + 4번 신청 1회(마지막 일시 장애 뒤에는 시도가 없다)
    assert v["recovered"] == 1
    assert v["passed"] is False


def test_overload_verdict_passes_with_only_content_failures():
    docs = [_doc(1, [_a(1, "analyst_unavailable"), _a(2, "passed")], reached=True),
            _doc(2, [_a(1, "review_not_passed")], reached=False)]
    v = overload_verdict(docs, submitted=2)
    assert v["passed"] is True and v["content_failed"] == {"review_not_passed": 1} and v["recovered"] == 1


def test_overload_verdict_counts_unreached_without_attempts():
    v = overload_verdict([_doc(1, [], reached=False)], submitted=1)
    assert v["unreached"] == 1 and v["passed"] is False

from console.system_quality import Quality, QualityInputs, quality_rows


def test_classifier_and_reviewer():
    apps = [{"classification": {"metrics": {"fallback_items": 1, "unique_descriptions": 5, "cache_hits": 1}}},
            {"classification": {"error": "Timeout: x"}},
            {"review": {"passed": True, "rounds": 1}, "has_run": True, "has_assessment": True, "flags": []},
            {"review": {"passed": True, "rounds": 3}, "has_run": True, "has_assessment": True, "flags": []},
            {"has_run": True, "has_assessment": False, "flags": ["assessment_unavailable", "review_not_passed"]}]
    q = quality_rows(QualityInputs(apps=apps))
    assert (q["txn-classifier"].total, q["txn-classifier"].adopted, q["txn-classifier"].extra) == (1, 0, 25.0)
    assert (q["underwriting-reviewer"].total, q["underwriting-reviewer"].adopted, q["underwriting-reviewer"].extra) == (3, 1, 2.0)
    assert (q["underwriting-analyst"].total, q["underwriting-analyst"].adopted, q["underwriting-analyst"].extra) == (3, 2, 1)


def test_classifier_recovery_and_unresolved():
    outage = {"unique_descriptions": 1, "cache_hits": 0, "decision_errors": 1, "fallback_items": 1,
              "fallback_errors": 1, "fallback_resolved": 0, "unresolved": 1}
    recovery = {**outage, "fallback_errors": 0, "fallback_resolved": 1, "unresolved": 0}
    failed = quality_rows(QualityInputs(apps=[{"classification": {"metrics": outage}}] * 10))["txn-classifier"]
    recovered = quality_rows(QualityInputs(apps=[{"classification": {"metrics": recovery}}] * 10))["txn-classifier"]
    assert (failed.total, failed.adopted, failed.rate) == (10, 0, 0)
    assert recovered.rate == 100
    assert dict(failed.details)["Execution success"] == 100
    assert dict(failed.details)["Fallback recovery"] == 0
    assert dict(recovered.details)["Fallback recovery"] == 100


def test_classifier_missing_denominators():
    apps = [{"classification": {"metrics": m}} for m in (
        {"unique_descriptions": 0, "unresolved": 0, "fallback_items": 0, "fallback_resolved": 0},
        {"unique_descriptions": 5, "unresolved": None, "fallback_items": 1},
        {"unresolved": 0, "fallback_resolved": 1},
        {"unique_descriptions": 1, "unresolved": False},
    )]
    empty = quality_rows(QualityInputs(apps=apps))["txn-classifier"]
    assert empty.total == 0 and empty.rate is None
    assert dict(empty.details)["Fallback recovery"] is None
    assert dict(empty.details)["Unique descriptions resolved"] is None
    assert dict(empty.details)["Unique descriptions unresolved"] is None
    assert dict(empty.details)["Execution success"] == 100
    assert dict(quality_rows(QualityInputs())["txn-classifier"].details)["Execution success"] is None


def test_classifier_weights_details_by_items_with_matching_counts():
    apps = [
        {"classification": {"metrics": {"unique_descriptions": 6, "unresolved": 2, "cache_hits": 1,
                                        "fallback_items": 3, "fallback_resolved": 1}}},
        {"classification": {"metrics": {"unique_descriptions": 2, "unresolved": 0, "cache_hits": 1,
                                        "fallback_items": 1, "fallback_resolved": 1}}},
        {"classification": {"metrics": {"unique_descriptions": 2, "cache_hits": 0, "fallback_items": 2}}},
        {"classification": {"error": "Timeout"}},
        {"classification": None},
    ]
    q = quality_rows(QualityInputs(apps=apps))["txn-classifier"]
    assert (q.total, q.adopted, q.extra) == (3, 1, 75)
    assert dict(q.details) == {"Execution success": 75, "Unique descriptions resolved": 75,
                               "Unique descriptions unresolved": 25, "Fallback recovery": 50}


def test_analyst_denominator_excludes_applications_without_a_run():
    apps = [{"has_run": True, "has_assessment": True, "flags": []},
            {"has_run": False, "has_assessment": False, "flags": []},
            {"has_run": False, "has_assessment": False, "flags": ["assessment_unavailable"]}]
    q = quality_rows(QualityInputs(apps=apps))["underwriting-analyst"]
    assert (q.total, q.adopted, q.extra) == (2, 1, 1)


def test_early_warning_excludes_stored():
    lines = [{"agent": "agent", "kind": "call", "stage": "high", "base_stage": "medium"},
             {"agent": "fallback", "kind": "call", "stage": "medium", "base_stage": "medium"},
             {"agent": "stored", "kind": "call"}, {"agent": None, "kind": "hold"}]
    q = quality_rows(QualityInputs(ew_lines=lines))["early-warning-investigator"]
    assert (q.total, q.adopted, q.extra) == (2, 1, 50.0)


def test_console_agents_from_log_counts():
    q = quality_rows(QualityInputs(chat_results={"ok": 8, "verification_failed": 2}, translate_results={"ok": 3},
                                   pretranslate_failures=4))
    assert (q["officer-assistant"].rate, q["officer-assistant"].extra) == (80.0, 20.0)
    assert (q["console-translator"].total, q["console-translator"].extra) == (3, 4)


def test_collections_and_sources():
    q = quality_rows(QualityInputs(
        proposals=[{"by": "agent", "mode": "auto"}, {"by": "fallback", "mode": "manual"}, {"mode": "auto"}],
        notice_sources=["agent", "fallback", None], reply_sources=["agent", None]))
    assert (q["collections-agent"].total, q["collections-agent"].adopted, q["collections-agent"].extra) == (2, 1, 50.0)
    assert (q["consent-notice-agent"].total, q["consent-notice-agent"].adopted, q["consent-notice-agent"].extra) == (2, 1, None)
    assert (q["grievance-reply-agent"].total, q["grievance-reply-agent"].rate) == (1, 100.0)


def test_missing_fields_are_skipped():
    inputs = QualityInputs(apps=[{}, {"classification": None, "review": None, "flags": None},
                                 {"classification": {"metrics": None}, "review": {"passed": None, "rounds": None}}],
                           ew_lines=[{}], proposals=[{}], notice_sources=[None], reply_sources=[None])
    q = quality_rows(inputs)
    assert q["txn-classifier"].total == 0 and q["txn-classifier"].extra is None
    assert q["underwriting-reviewer"].total == 1 and q["underwriting-reviewer"].extra is None
    rest = {k: v for k, v in q.items() if k not in ("txn-classifier", "underwriting-reviewer")}
    assert all(v.total == 0 and v.rate is None for v in rest.values())
    assert "data-assembly" not in q


def test_rate_is_none_without_total():
    assert Quality(0, 0, "x", None).rate is None
    assert Quality(4, 3, "x", None).rate == 75.0

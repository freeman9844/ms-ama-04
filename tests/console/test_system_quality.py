from console.system_quality import Quality, QualityInputs, quality_rows


def test_classifier_and_reviewer():
    apps = [{"classification": {"metrics": {"fallback_items": 1, "unique_descriptions": 5, "cache_hits": 1}}},
            {"classification": {"error": "Timeout: x"}},
            {"review": {"passed": True, "rounds": 1}, "has_run": True, "has_assessment": True, "flags": []},
            {"review": {"passed": True, "rounds": 3}, "has_run": True, "has_assessment": True, "flags": []},
            {"has_run": True, "has_assessment": False, "flags": ["assessment_unavailable", "review_not_passed"]}]
    q = quality_rows(QualityInputs(apps=apps))
    assert (q["txn-classifier"].total, q["txn-classifier"].adopted, q["txn-classifier"].extra) == (2, 1, 25.0)
    assert (q["underwriting-reviewer"].total, q["underwriting-reviewer"].adopted, q["underwriting-reviewer"].extra) == (3, 1, 2.0)
    assert (q["underwriting-analyst"].total, q["underwriting-analyst"].adopted, q["underwriting-analyst"].extra) == (3, 2, 1)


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
    assert q["txn-classifier"].total == 1 and q["txn-classifier"].extra is None
    assert q["underwriting-reviewer"].total == 1 and q["underwriting-reviewer"].extra is None
    rest = {k: v for k, v in q.items() if k not in ("txn-classifier", "underwriting-reviewer")}
    assert all(v.total == 0 and v.rate is None for v in rest.values())
    assert "data-assembly" not in q


def test_rate_is_none_without_total():
    assert Quality(0, 0, "x", None).rate is None
    assert Quality(4, 3, "x", None).rate == 75.0

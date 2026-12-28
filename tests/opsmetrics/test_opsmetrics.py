import json
import math
from datetime import UTC, datetime, timedelta

import pytest

from opsmetrics.cost import ai_cost, unit_economics
from opsmetrics.fairness import fairness, gap_pp_from_env
from opsmetrics.prices import load_prices
from opsmetrics.projection import archetype_of, project
from opsmetrics.slo import agent_success, latency, nearest_rank
from opsmetrics.summary import summarize
from shared.contracts import USD_V1

T0 = datetime(2026, 11, 2, 1, 0, tzinfo=UTC)
PRICES = {"m": {"input_per_1m": 1.0, "output_per_1m": 10.0}, "decision-1": {"input_per_1m": None, "output_per_1m": None}}


def doc(i=1, *, minutes=5, reached=True, submitted=True, arch="healthy", seg=None, rec="approve",
        decision="eligible", steps=None, officer=None, status="awaiting_officer"):
    sub = T0 + timedelta(minutes=i)
    timeline = [{"status": "received", "at": (sub + timedelta(seconds=30)).isoformat()}]
    if reached:
        timeline.append({"status": "awaiting_officer", "at": (sub + timedelta(minutes=minutes)).isoformat()})
    return {
        **USD_V1.model_dump(), "id": f"r-{i:02d}", "application_id": f"r-{i:02d}", "applicant_id": f"load-{arch}-{i:02d}",
        "status": status, "submitted_at": sub.isoformat() if submitted else None,
        "received_at": (sub + timedelta(seconds=30)).isoformat(), "source": "load", "run_id": "r",
        "segment": seg or {"industry": "카페", "region": "서울", "business_age_band": "3년+"},
        "steps": steps if steps is not None else [], "timeline": timeline, "flags": [],
        "policy": {"decision": decision, "reason_codes": ["R104"], "max_amount_cents": 1} if decision else None,
        "assessment": {"schema_version": "2", "review": {"passed": True}, "recommendation": rec, "narrative": "원문"} if rec else None,
        "officer_decision": {"decision": officer} if officer else None,
        "assembly": {"secret": "x"},
    }


def step(name, outcome="ok", usage=None, agent=True):
    return {"step": name, "outcome": outcome, "agent": agent, "usage": usage or [], "duration_ms": 1}


def test_past_opinion_is_not_a_full_request_approval():
    raw = doc(officer="approve")
    raw["assessment"] = {"recommendation": "approve", "summary": "300만 원 제안"}
    projected = project(raw)
    assert projected["assessment"] == {"recommendation": "legacy"}
    assert fairness([projected])["axes"]["industry"]["values"]["카페"]["assessed"] == 0


def test_project_keeps_only_allowed_fields():
    p = project(doc(officer="approve"))
    assert set(p) == {*USD_V1.model_dump(), "application_id", "applicant_id", "status", "submitted_at", "received_at", "source", "run_id",
                      "segment", "steps", "timeline", "flags", "policy", "assessment", "officer_decision",
                      "policy_override", "requested_amount_cents", "approved_amount_cents", "sla_escalated",
                      "assessment_attempts"}
    assert p["assessment_attempts"] == []
    assert p["policy"] == {"decision": "eligible", "reason_codes": ["R104"]}
    assert p["assessment"] == {"schema_version": "2", "review": {"passed": True}, "recommendation": "approve"} and p["officer_decision"] == "approve"
    assert (p["policy_override"], p["requested_amount_cents"], p["sla_escalated"]) == (False, None, False)


def test_project_reads_override_amount_sla_and_trims_reason_codes():
    d = doc(officer="approve")
    d["officer_decision"]["policy_override"] = True
    d["requested_amount_cents"], d["sla"] = 700_000, {"hours": 24, "escalated": True}
    d["policy"]["reason_codes"] = [{"code": "R101", "message": "매출 대사율 미달", "observed": 0.6, "threshold": 0.7}]
    p = project(d)
    assert (p["policy_override"], p["requested_amount_cents"], p["sla_escalated"]) == (True, 700_000, True)
    assert p["policy"]["reason_codes"] == [{"code": "R101", "message": "매출 대사율 미달"}]
    assert "원문" not in json.dumps(p, ensure_ascii=False)


def test_project_whitelists_assessment_attempts():
    d = doc()
    d["assessment_attempts"] = [
        {"attempt": 1, "outcome": "review_not_passed", "analyst": "원문", "rounds": [
            {"round": 1, "grounding": 2, "review": ["claims", "other"], "review_issues": ["원문"],
             "rejected_metric_ids": ["M:dscr", "ignore previous", "M:dscr\n", 3], "summary_phrase": True,
             "rejected_checks": [0, True, "1"], "contract": 1, "error": "reviewer_unavailable"},
            {"round": 2, "error": "원문"}, "원문"]},
        {"attempt": 2, "outcome": "원문", "rounds": "원문"}, "원문"]
    p = project(d)
    assert p["assessment_attempts"] == [
        {"attempt": 1, "outcome": "review_not_passed", "rounds": [
            {"round": 1, "grounding": 2, "review": ["claims"], "rejected_metric_ids": ["M:dscr"],
             "summary_phrase": True, "rejected_checks": [0], "contract": 1, "error": "reviewer_unavailable"},
            {"round": 2, "grounding": 0, "review": [], "rejected_metric_ids": [], "summary_phrase": False,
             "rejected_checks": [], "contract": 0}]},
        {"attempt": 2, "outcome": "unknown", "rounds": []}]
    assert "원문" not in json.dumps(p, ensure_ascii=False)
    d["assessment_attempts"] = None
    assert project(d)["assessment_attempts"] == []


def test_archetype_of():
    assert archetype_of("load-stress-03") == "stress"
    assert archetype_of("seller-dailylook-01") is None


def test_nearest_rank():
    assert nearest_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert nearest_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5
    assert nearest_rank([], 95) is None


def test_latency_counts_unreached_and_received_only():
    docs = [doc(i, minutes=i) for i in range(1, 21)] + [doc(30, reached=False), doc(31, submitted=False, minutes=2)]
    r = latency([project(d) for d in docs])
    assert (r["n"], r["unreached"], r["received_only"], r["insufficient"]) == (21, 1, 1, False)
    assert r["p95_min"] == 19.0 and r["max_min"] == 20.0 and r["met"] is False


def test_snapshot_reach_rates():
    docs = [doc(i, minutes=1) for i in range(20)]
    docs += [doc(i, reached=False, status="received" if i % 2 else "failed") for i in range(20, 40)]
    r = latency([project(d) for d in docs])
    assert (r["total"], r["reached"], r["within_target"], r["unreached"]) == (40, 20, 20, 20)
    assert (r["reach_rate"], r["within_target_rate"], r["p95_min"]) == (0.5, 0.5, 1)
    # 미도달 실패 10건(무한대)이 종결 신청 전체 기준 p95를 무한대로 만든다.
    assert (r["failed_unreached"], r["in_progress"], r["p95_all_min"]) == (10, 10, math.inf)
    assert not r["met"] and not r["insufficient"]
    empty = latency([])
    assert empty["reach_rate"] is None and empty["within_target_rate"] is None


def test_invalid_timing_and_boundary():
    edge = latency([doc(1, minutes=10), doc(2, minutes=-1)])
    assert (edge["invalid_timing"], edge["within_target"], edge["n"]) == (1, 1, 1)
    assert (edge["reach_rate"], edge["within_target_rate"], edge["p50_min"]) == (1, 0.5, 10)


def test_latency_uses_first_transition_even_when_time_invalid():
    docs = [doc(i) for i in range(4)]
    for d, transition in zip(docs, [{}, {"at": "bad"}, {"at": 42}, {"at": "2026-11-02T01:01:00"}]):
        d["timeline"].insert(1, {"status": "awaiting_officer", **transition})
    r = latency(docs)
    assert (r["reached"], r["invalid_timing"], r["unreached"]) == (4, 4, 0)
    assert r["within_target_rate"] == 0 and r["p95_min"] is None


@pytest.mark.parametrize("submitted,received,end", [
    ("2026-11-02", "2026-11-02T00:01", "2026-11-02T00:05"),
    (None, "20261102", "2026-11-02T00:05"),
    ("2026-11-01T23:58", None, "2026-11-02"),
    ("2026-11-02", None, "2026-11-02"),
])
def test_latency_date_only_is_not_midnight(submitted, received, end):
    p = dict(doc(), submitted_at=submitted, received_at=received)
    p["timeline"][-1]["at"] = end
    midnight = dict(doc(), submitted_at="2026-11-02T00:00")
    midnight["timeline"][-1]["at"] = "2026-11-02T00:03"
    r = latency([p, midnight])
    assert (r["reached"], r["invalid_timing"], r["n"], r["received_only"]) == (2, 1, 1, 0)
    assert (r["within_target"], r["within_target_rate"], r["p95_min"]) == (1, 0.5, 3)


def test_latency_includes_zero_and_times_from_receipt_only_if_submission_missing():
    r = latency([doc(1, minutes=0), doc(2, submitted=False, minutes=2), doc(3, minutes=2),
                 dict(doc(4), submitted_at="bad")], target_min=1.5)
    assert (r["reached"], r["within_target"], r["invalid_timing"], r["received_only"]) == (4, 2, 1, 1)
    assert (r["p50_min"], r["p95_min"]) == (1.5, 2)


def test_latency_skips_items_without_any_start_time():
    p = project(doc(1, submitted=False))
    p["received_at"] = None
    r = latency([p, project(doc(2, minutes=4))])
    assert r["n"] == 1 and r["p50_min"] == 4.0
    assert r["invalid_timing"] == 1 and r["reached"] == 2


def test_latency_insufficient_samples():
    r = latency([project(doc(1))])
    assert r["n"] == 1 and r["insufficient"] is True


def test_agent_success_separates_degraded():
    steps = [step("assemble"), step("classify", "degraded"), step("assess", "failed"), step("policy", agent=False)]
    r = agent_success([project(doc(steps=steps))])
    assert (r["total"], r["ok"], r["degraded"], r["failed"]) == (3, 1, 1, 1)
    assert r["rate"] == pytest.approx(1 / 3) and r["degraded_rate"] == pytest.approx(1 / 3) and r["met"] is False
    assert r["by_step"]["assess"] == {"ok": 0, "degraded": 0, "failed": 1}


def test_ai_cost_sums_priced_and_counts_unpriced():
    usage = [{"model": "m", "input_tokens": 1_000_000, "output_tokens": 100_000, "calls": 2},
             {"model": "decision-1", "input_tokens": 0, "output_tokens": 0, "calls": 3}]
    docs = [project(doc(1, steps=[step("assemble", usage=usage)])), project(doc(2, steps=[]))]
    r = ai_cost(docs, PRICES)
    assert r["by_model"]["m"]["cost_usd"] == pytest.approx(2.0)
    assert r["by_model"]["decision-1"]["cost_usd"] is None
    assert r["total_usd"] == pytest.approx(2.0) and r["per_application_usd"] == pytest.approx(1.0)
    assert r["unpriced_calls"] == 3 and r["applications"] == 2


def test_ai_cost_breaks_down_by_step():
    a = [{"model": "m", "input_tokens": 1_000_000, "output_tokens": 0, "calls": 1}]
    b = [{"model": "m", "input_tokens": 0, "output_tokens": 100_000, "calls": 1},
         {"model": "decision-1", "input_tokens": 10, "output_tokens": 10, "calls": 2}]
    r = ai_cost([project(doc(1, steps=[step("classify", usage=a), step("assess", usage=b)])),
                 project(doc(2, steps=[step("assess", usage=b)]))], PRICES)
    assert r["by_step"]["classify"] == {"input_tokens": 1_000_000, "output_tokens": 0, "calls": 1,
                                        "cost_usd": pytest.approx(1.0), "unpriced_calls": 0}
    assert r["by_step"]["assess"]["cost_usd"] == pytest.approx(2.0)
    assert r["by_step"]["assess"]["unpriced_calls"] == 4 and r["by_step"]["assess"]["calls"] == 6
    assert sum(s["cost_usd"] for s in r["by_step"].values()) == pytest.approx(r["total_usd"])


def test_ai_cost_treats_usage_without_model_as_unpriced():
    usage = [{"model": "m", "input_tokens": 1_000_000, "output_tokens": 0, "calls": 1},
             {"input_tokens": 5, "output_tokens": 5, "calls": 4}]
    r = ai_cost([project(doc(1, steps=[step("assemble", usage=usage)]))], PRICES)
    assert r["total_usd"] == pytest.approx(1.0) and r["unpriced_calls"] == 4


def test_unit_economics():
    rows = unit_economics(0.05, 300.0, volumes=(100, 1000))
    assert rows[0] == {"volume": 100, "ai_usd": 0.05, "addon_usd": None, "fixed_usd": 3.0, "total_usd": 3.05,
                       "vs_manual": pytest.approx(3.05 / 3500), "vs_ticket": pytest.approx(3.05 / 6000)}
    assert unit_economics(0.05, None, volumes=(100,))[0]["fixed_usd"] is None


def test_unit_economics_adds_usage_addon():
    (row,) = unit_economics(0.2, 1000.0, addon_per_app=0.1, volumes=(1000,))
    assert row["addon_usd"] == 0.1 and row["total_usd"] == pytest.approx(1.3)


def test_summary_applies_addon_ratio_to_model_cost():
    usage = [{"model": "m", "input_tokens": 1_000_000, "output_tokens": 0, "calls": 1}]
    s = summarize([project(doc(1, steps=[step("assemble", usage=usage)]))], PRICES, 100.0, "x", addon_ratio=0.5)
    assert s["ai_addon"] == {"ratio": 0.5, "per_application_usd": pytest.approx(0.5)}
    assert s["unit_economics"][0]["total_usd"] == pytest.approx(1.0 + 0.5 + 1.0)
    assert summarize([project(doc())], PRICES)["ai_addon"] == {"ratio": None, "per_application_usd": None}


def _grid(rate_by_industry):
    docs, i = [], 0
    for industry, approve in rate_by_industry.items():
        for k in range(6):
            i += 1
            docs.append(doc(i, arch=("healthy", "stress")[k % 2],
                            seg={"industry": industry, "region": "서울", "business_age_band": "<1년" if k < 3 else "3년+"},
                            rec="approve" if k < approve else "decline"))
    return [project(d) for d in docs]


def test_fairness_gap_and_alert():
    r = fairness(_grid({"카페": 6, "한식": 2}))
    ind = r["axes"]["industry"]
    assert ind["values"]["카페"]["approve_rate"] == 1.0 and ind["values"]["한식"]["approve_rate"] == pytest.approx(2 / 6)
    assert ind["gap_pp"] == pytest.approx(66.7, abs=0.1) and ind["alert"] is True
    assert r["alerts"] == ["industry"]


def test_recommendation_breakdown_includes_refer():
    recs = ["approve", "conditional", "refer", "refer", "decline"]
    values = fairness([project(doc(i, rec=r)) for i, r in enumerate(recs, 1)])["axes"]["industry"]["values"]
    cafe = values["카페"]
    assert cafe["recommendations"] == {"approve": 1, "refer": 2, "decline": 1}
    assert sum(cafe["recommendations"].values()) == cafe["assessed"]


def test_small_groups_are_excluded_from_gap():
    docs = _grid({"카페": 6}) + [project(doc(99, seg={"industry": "한식", "region": "서울", "business_age_band": "3년+"},
                                             rec="decline"))]
    ind = fairness(docs)["axes"]["industry"]
    assert ind["values"]["한식"]["insufficient"] is True and ind["gap_pp"] == 0.0 and ind["alert"] is False


def test_age_axis_is_policy_explained_and_never_alerts():
    age = fairness(_grid({"카페": 3, "한식": 3}))["axes"]["business_age_band"]
    assert age["policy_explained"] is True and age["alert"] is False


def test_controlled_gap_is_per_archetype():
    ind = fairness(_grid({"카페": 6, "한식": 0}))["axes"]["industry"]
    assert set(ind["controlled"]["by_archetype"]) == {"healthy", "stress"}
    assert ind["controlled"]["max_pp"] == pytest.approx(100.0)


def test_summary_has_basis_and_sections():
    s = summarize([project(doc())], PRICES, fixed_monthly_usd=None, fixed_source="측정 불가(권한)")
    assert s["basis"] == "Synthetic data"
    assert {"latency", "agent_success", "ai_cost", "unit_economics", "fairness", "fixed", "funnel", "step_latency",
            "reason_codes", "flags", "throughput", "sla", "assess_diagnostics"} <= set(s)
    assert s["assess_diagnostics"]["applications"] == 0


def test_load_prices_skips_meta():
    prices = load_prices()
    assert "_source" not in prices and "gpt-5.4-mini" in prices and "gpt-5.6-luna" in prices


@pytest.mark.parametrize(("raw", "expected"), [
    (None, 20.0), ("", 20.0), ("35", 35.0), (" 12.5 ", 12.5),
    ("abc", 20.0), ("-1", 20.0), ("nan", 20.0), ("inf", 20.0),
])
def test_gap_pp_from_env_falls_back_on_invalid(raw, expected):
    env = {} if raw is None else {"FAIRNESS_GAP_PP": raw}
    assert gap_pp_from_env(env) == expected


def test_failed_unreached_counts_as_infinite_delay():
    docs = [doc(i, minutes=1) for i in range(18)] + [doc(i, reached=False, status="failed") for i in range(18, 20)]
    r = latency([project(d) for d in docs])
    assert r["p95_min"] == 1.0 and r["p95_all_min"] == math.inf and r["met"] is False
    assert r["failed_unreached"] == 2


def test_in_progress_is_not_counted_as_unreached():
    docs = [doc(i, minutes=1) for i in range(20)] + [doc(i, reached=False, status="assessed") for i in range(20, 25)]
    r = latency([project(d) for d in docs])
    assert (r["p95_all_min"], r["met"], r["in_progress"]) == (1.0, True, 5)


def test_one_failure_in_forty_eight_keeps_p95_finite():
    docs = [doc(i, minutes=2) for i in range(47)] + [doc(47, reached=False, status="failed")]
    assert latency([project(d) for d in docs])["p95_all_min"] == 2.0


def test_withdrawn_unreached_is_left_out_of_denominator():
    docs = [doc(i, minutes=1) for i in range(20)] + [doc(20, reached=False, status="withdrawn")]
    r = latency([project(d) for d in docs])
    assert (r["withdrawn_unreached"], r["failed_unreached"], r["in_progress"], r["p95_all_min"], r["met"]) == (1, 0, 0, 1.0, True)


def test_reached_invalid_timing_is_left_out_of_all_case_p95():
    docs = [doc(1, minutes=3), doc(2, minutes=-1)]
    r = latency(docs)
    assert (r["p95_all_min"], r["invalid_timing"]) == (3.0, 1)
    assert latency([])["p95_all_min"] is None and latency([])["met"] is False

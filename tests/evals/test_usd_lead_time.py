from datetime import date, timedelta

import pytest

from evals import usd_lead_time as lt
from evals.usd_scenes import case_at
from mockapis import postloan

AS_OF = date(2026, 11, 24)


def test_slump_path_alerts_before_first_missed_installment():
    p = lt.run_path("seller-dailylook-01", postloan.FlowScenario.SALES_SLUMP, 1001, weeks=26)
    assert p.first_miss == date(2027, 2, 22)
    assert p.alerts["watch"] < p.alerts["medium"] < p.alerts["high"] < p.first_miss
    assert p.lead("watch") > p.lead("medium") > p.lead("high") > 0


def test_stable_path_has_no_missed_installment_or_alert():
    p = lt.run_path("seller-mangwon-02", postloan.FlowScenario.STABLE, 1001, weeks=26)
    assert p.first_miss is None and p.alerts == {"watch": None, "medium": None, "high": None}
    assert p.lead("watch") is None


def test_summary_counts_late_alert_as_missed_detection():
    d = date(2027, 3, 1)
    paths = [
        lt.PathResult("a", "sales_slump", 1, d, {"watch": date(2027, 1, 1), "medium": d, "high": None}),
        lt.PathResult("b", "stable", 1, None, {"watch": date(2027, 1, 1), "medium": None, "high": None}),
        lt.PathResult("c", "stable", 1, None, {"watch": None, "medium": None, "high": None}),
    ]
    s = lt.summarize(paths)
    expected = {"detected_before_miss": 1, "alerted_without_miss": 1, "precision": 0.5,
                "mean_lead_days": 59, "false_alarm_rate": 0.5}
    assert s["levels"]["watch"].items() >= expected.items()
    assert s["levels"]["medium"]["detected_before_miss"] == 0 and s["levels"]["medium"]["recall"] == 0.0


def test_default_horizon_is_unchanged_and_shorter_horizon_is_rejected():
    case = case_at("seller-mangwon-02", AS_OF)
    kw = {"loan_id": "l", "amount_cents": 500_000, "installment_cents": 84_000}
    base = postloan.generate_usd_postloan(case, AS_OF, 1001, **kw)
    same = postloan.generate_usd_postloan(case, AS_OF, 1001, days=postloan.POSTLOAN_DAYS, **kw)
    assert base == same
    with pytest.raises(ValueError):
        postloan.generate_usd_postloan(case, AS_OF, 1001, days=30, **kw)


def test_short_horizon_ignores_misses_after_its_window():
    p8 = lt.run_path("seller-dailylook-01", postloan.FlowScenario.SALES_SLUMP, 1001, weeks=8)
    p26 = lt.run_path("seller-dailylook-01", postloan.FlowScenario.SALES_SLUMP, 1001, weeks=26)
    assert p8.first_miss is None and p26.first_miss == date(2027, 2, 22)


def test_onset_shift_delays_the_shock():
    case = case_at("seller-mangwon-02", AS_OF)
    kw = {"loan_id": "l", "amount_cents": 500_000, "installment_cents": 84_000,
          "scenario": postloan.FlowScenario.COST_SURGE}
    flow = postloan.generate_usd_postloan(case, AS_OF, 1001, onset_shift=28, **kw)
    shock = flow.start + timedelta(days=postloan.USD_ONSET_DAY + 28)
    paid = [s for s in flow.pg_settlements if s.settled_on >= flow.start]
    assert all(s.deduction_cents == 0 for s in paid if s.settled_on < shock)
    assert all(s.deduction_cents > 0 for s in paid if s.settled_on >= shock and s.gross_cents)
    with pytest.raises(ValueError):
        postloan.generate_usd_postloan(case, AS_OF, 1001, onset_shift=-1, **kw)


def test_backtest_only_scenarios_lead_to_alerted_misses():
    for seller, scenario in (("seller-dailylook-01", postloan.FlowScenario.SALES_DECLINE),
                             ("seller-kitchen-12", postloan.FlowScenario.PAYOUT_FREEZE)):
        p = lt.run_path(seller, scenario, 1001, weeks=26)
        assert p.first_miss and p.lead("watch") > 0, scenario


def test_live_lead_restarts_after_the_alert_clears():
    start, miss = date(2027, 1, 4), date(2027, 3, 1)
    stages = ["watch", "resolved", "normal", "watch", "medium", "medium", "high", "high", "high"]
    lines = [{"week": w, "stage": s} for w, s in enumerate(stages, 1)]
    live = lt._live_alerts(lines, start, miss)
    assert live["watch"] == start + timedelta(days=27) and live["high"] == start + timedelta(days=48)
    assert lt._live_alerts(lines, start, None) == {"watch": None, "medium": None, "high": None}


def test_summary_splits_no_miss_alerts_into_shock_and_benign():
    d, a = date(2027, 3, 1), date(2027, 1, 1)
    watch = {"watch": a, "medium": None, "high": None}
    paths = [
        lt.PathResult("a", "sales_slump", 1, d, watch, live={"watch": a}),
        lt.PathResult("b", "settlement_hold", 1, None, watch, final_stage="resolved"),
        lt.PathResult("c", "cost_surge", 1, None, watch, final_stage="watch"),
        lt.PathResult("d", "stable", 1, None, watch),
        lt.PathResult("e", "market_blip", 1, None, {"watch": None, "medium": None, "high": None}),
    ]
    w = lt.summarize(paths)["levels"]["watch"]
    expected = {"precision": 0.25, "shock_share": 0.75, "stress_no_miss": 2, "stress_recovered": 1,
                "benign_alerts": 1, "benign_false_alarm_rate": 0.5, "live_mean_lead_days": 59}
    assert w.items() >= expected.items()

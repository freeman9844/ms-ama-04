from datetime import date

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

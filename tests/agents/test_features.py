import math
from datetime import date, timedelta

import pytest

from agents.classify import Category, classify
from agents.features import EXPENSE_GROUPS, FLAG_HIGH_COST_LENDER, compute_usd_underwriting, data_end, monthly_installment
from agents.marketplace import store_summary
from agents.pg_ledger import (
    USD_PG_FEATURES,
    _trend_pp,
    features_of,
    usd_features_of,
    usd_ledger_summary,
    weekly_reconciliation,
)
from mockapis.demo import build_usd_cases
from policy.engine import evaluate
from policy.rules import rules_for_version
from shared.contracts import USD_V1, StorePenalty, UsdCashFlowFeatures, UsdTransaction
from shared.usd_source import UsdMarketplace, UsdSettlement, UsdStorePlatform

AS_OF = date(2026, 11, 2)
AMOUNT = 500_000
TENOR = 6
RULES = "usd-v2"


@pytest.fixture(scope="module")
def cases():
    return build_usd_cases(AS_OF)


def _underwrite(cases, applicant_id, transactions=None, pg=True, marketplace=False, as_of=AS_OF, **kw):
    case = cases[applicant_id]
    return compute_usd_underwriting(
        f"app-{applicant_id}",
        case.profile,
        case.transactions if transactions is None else transactions,
        case.tax_filings,
        as_of=as_of,
        requested_amount_cents=AMOUNT,
        requested_tenor_months=TENOR,
        pg_settlements=case.pg_settlements if pg else None,
        marketplace=case.marketplace if marketplace else None,
        **kw,
    )


def _mkt_names(uw):
    return [k for k in uw.marketplace if k.startswith("mkt_")]


@pytest.mark.parametrize(
    ("applicant_id", "months", "inflow", "dscr", "buffer", "vol", "match"),
    [
        ("seller-dailylook-01", 12, 2_143_966, 7.449, 28.7, 0.172, 1.0),
        ("seller-mangwon-02", 12, 1_325_577, 4.415, 28.8, 0.211, 1.0),
        ("seller-glowlab-03", 12, 1_582_489, 4.191, 25.8, 0.228, 1.0),
        ("seller-knitroom-04", 4, 1_090_337, 3.828, 29.1, 0.069, 1.0),
        ("seller-candle-05", 12, 816_101, 3.149, 29.2, 0.101, 1.0),
    ],
)
def test_features_match_calibration(cases, applicant_id, months, inflow, dscr, buffer, vol, match):
    f = _underwrite(cases, applicant_id).features
    assert f.application_id == f"app-{applicant_id}"
    assert (f.months_of_history, f.avg_monthly_inflow_cents) == (months, inflow)
    assert (f.dscr, f.cash_buffer_days, f.revenue_volatility, f.tax_bank_match_ratio) == (dscr, buffer, vol, match)
    assert (f.requested_amount_cents, f.requested_tenor_months) == (AMOUNT, TENOR)
    assert f.industry == cases[applicant_id].profile.industry


@pytest.mark.parametrize(
    ("applicant_id", "decision", "codes"),
    [
        ("seller-dailylook-01", "eligible", []),
        ("seller-mangwon-02", "eligible", []),
        ("seller-glowlab-03", "refer", ["R105", "R106"]),
        ("seller-knitroom-04", "ineligible", ["R001", "R104", "R107"]),
        ("seller-candle-05", "refer", ["R107"]),
    ],
)
def test_policy_outcomes_for_demo_applicants(cases, applicant_id, decision, codes):
    d = evaluate(_underwrite(cases, applicant_id).features, rules_for_version(RULES))
    assert d.decision.value == decision
    assert [r.code for r in d.reason_codes] == codes
    if decision != "ineligible":
        assert (d.max_amount_cents, d.rate_band) == (AMOUNT, "A")


def test_signals_explain_dscr(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    s = uw.signals
    assert s["avg_monthly_noi_cents"] == 635_300
    assert s["avg_monthly_debt_service_cents"] == 0
    assert s["new_installment_cents"] == 85_289
    assert s["avg_monthly_owner_draw_cents"] == 686_966
    assert s["classification_rules"] == "classify-v1"
    assert uw.features.dscr == round(s["avg_monthly_noi_cents"] / s["new_installment_cents"], 3)


def test_high_cost_lender_flag_only_for_stressed_case(cases):
    assert FLAG_HIGH_COST_LENDER in _underwrite(cases, "seller-glowlab-03").flags
    assert _underwrite(cases, "seller-dailylook-01").flags == []


def test_empty_history_yields_zero_features_and_knockout(cases):
    f = _underwrite(cases, "seller-dailylook-01", transactions=()).features
    assert (f.months_of_history, f.avg_monthly_inflow_cents) == (0, 0)
    assert (f.dscr, f.cash_buffer_days, f.revenue_volatility, f.tax_bank_match_ratio) == (0.0, 0.0, 0.0, 0.0)
    d = evaluate(f, rules_for_version(RULES))
    assert d.decision.value == "ineligible" and "R001" in [r.code for r in d.reason_codes]


def test_monthly_installment_annuity_in_whole_cents():
    assert monthly_installment(AMOUNT, TENOR) == 85_289
    assert type(monthly_installment(AMOUNT, TENOR)) is int


def _unclassified_out(cases, applicant_id):
    return [t.txn_id for t in cases[applicant_id].transactions if classify(t) is Category.UNCLASSIFIED_OUT]


def test_no_overrides_keeps_calibration_and_reports_zero(cases):
    uw = _underwrite(cases, "seller-dailylook-01", overrides={})
    assert uw.features == _underwrite(cases, "seller-dailylook-01").features
    assert uw.signals["semantic_overrides"] == 0
    assert uw.signals["dscr_rules_only"] == uw.features.dscr


def test_monthly_series_matches_features(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    assert len(uw.monthly) == 12
    assert [r["month"] for r in uw.monthly] == sorted(r["month"] for r in uw.monthly)
    assert uw.monthly[0]["month"] == "2025-11" and uw.monthly[-1]["month"] == "2026-10"
    assert set(uw.monthly[0]) == {"month", "revenue_cents", "operating_out_cents", "debt_service_cents", "owner_draw_cents"}
    assert sum(r["revenue_cents"] for r in uw.monthly) // 12 == uw.features.avg_monthly_inflow_cents
    glow = _underwrite(cases, "seller-glowlab-03")
    assert int(sum(r["debt_service_cents"] for r in glow.monthly) / 12) == glow.signals["avg_monthly_debt_service_cents"] > 0
    assert all(r["operating_out_cents"] > 0 and r["owner_draw_cents"] >= 0 for r in uw.monthly)


def test_debt_overrides_never_improve_dscr_or_buffer(cases):
    base = _underwrite(cases, "seller-dailylook-01")
    ids = _unclassified_out(cases, "seller-dailylook-01")
    uw = _underwrite(cases, "seller-dailylook-01", overrides=dict.fromkeys(ids, Category.LOAN_REPAYMENT))
    assert uw.signals["semantic_overrides"] == len(ids) > 0
    assert uw.signals["avg_monthly_debt_service_cents"] > base.signals["avg_monthly_debt_service_cents"]
    assert uw.features.dscr <= base.features.dscr
    assert uw.features.cash_buffer_days <= base.features.cash_buffer_days
    assert uw.signals["dscr_rules_only"] == base.features.dscr
    assert uw.features.dscr == min(base.features.dscr, uw.signals["dscr_semantic"])
    assert uw.features.model_dump(exclude={"dscr", "cash_buffer_days"}) == base.features.model_dump(
        exclude={"dscr", "cash_buffer_days"}
    )


def test_high_cost_override_raises_flag(cases):
    ids = _unclassified_out(cases, "seller-dailylook-01")[:1]
    uw = _underwrite(cases, "seller-dailylook-01", overrides=dict.fromkeys(ids, Category.HIGH_COST_LENDER))
    assert FLAG_HIGH_COST_LENDER in uw.flags
    assert uw.signals["high_cost_lender_count"] == 1


def test_overrides_only_apply_to_unclassified_transactions(cases):
    revenue_id = next(
        t.txn_id for t in cases["seller-dailylook-01"].transactions if classify(t) is Category.REVENUE
    )
    uw = _underwrite(cases, "seller-dailylook-01",
                     overrides={revenue_id: Category.LOAN_REPAYMENT, "unknown": Category.LOAN_REPAYMENT})
    assert uw.signals["semantic_overrides"] == 0
    assert uw.features == _underwrite(cases, "seller-dailylook-01").features


def _expenses(uw):
    return {e["group"]: e["monthly_avg_cents"] for e in uw.expense_breakdown}


def _complete(txns):
    return [t for t in txns if (t.booked_on.year, t.booked_on.month) < (AS_OF.year, AS_OF.month)]


def test_expense_breakdown_groups_sum_to_average_outflow(cases):
    case = cases["seller-dailylook-01"]
    uw = _underwrite(cases, "seller-dailylook-01")
    assert [(e["group"], e["label"]) for e in uw.expense_breakdown] == [
        (g, g.replace("_", " ").title()) for g, _ in EXPENSE_GROUPS]
    outflow = -sum(t.amount_cents for t in _complete(case.transactions) if t.amount_cents < 0) / uw.features.months_of_history
    assert abs(sum(_expenses(uw).values()) - outflow) <= len(EXPENSE_GROUPS)


def test_expense_monthly_splits_each_complete_month_into_groups(cases):
    case = cases["seller-dailylook-01"]
    uw = _underwrite(cases, "seller-dailylook-01")
    groups = [f"{g}_cents" for g, _ in EXPENSE_GROUPS]
    assert [r["month"] for r in uw.expense_monthly] == [m["month"] for m in uw.monthly]
    for row in uw.expense_monthly:
        out = -sum(t.amount_cents for t in case.transactions
                   if t.amount_cents < 0 and t.booked_on.strftime("%Y-%m") == row["month"])
        assert set(row) == {"month", *groups} and sum(row[g] for g in groups) == out
    n = len(uw.expense_monthly)
    assert {g: round(sum(r[f"{g}_cents"] for r in uw.expense_monthly) / n) for g, _ in EXPENSE_GROUPS} == _expenses(uw)


def test_semantic_labels_move_unclassified_into_groups(cases):
    case = cases["seller-dailylook-01"]
    rules_only = _expenses(_underwrite(cases, "seller-dailylook-01"))
    assert rules_only["unclassified"] > 0 and rules_only["supplier"] == 0
    labels = {t: "supplier" for t in _unclassified_out(cases, "seller-dailylook-01")}
    labels |= {t.txn_id: "supplier" for t in case.transactions if classify(t) is Category.PAYROLL}  # 규칙이 우선
    labelled = _expenses(_underwrite(cases, "seller-dailylook-01", semantic_labels=labels))
    assert labelled["unclassified"] == 0
    assert labelled["supplier"] == rules_only["unclassified"]
    assert labelled["payroll"] == rules_only["payroll"] > 0
    assert sum(labelled.values()) == pytest.approx(sum(rules_only.values()), abs=len(EXPENSE_GROUPS))


def test_revenue_trend_lower_for_stressed_and_none_for_short_history(cases):
    healthy = _underwrite(cases, "seller-dailylook-01").features.revenue_trend_ratio
    stressed = _underwrite(cases, "seller-glowlab-03").features.revenue_trend_ratio
    assert healthy is not None and stressed is not None and stressed < 0.8 <= healthy
    recent = [t for t in cases["seller-dailylook-01"].transactions if t.booked_on >= AS_OF - timedelta(days=100)]
    assert _underwrite(cases, "seller-dailylook-01", transactions=recent).features.revenue_trend_ratio is None


def test_high_cost_lender_count_matches_signal(cases):
    uw = _underwrite(cases, "seller-glowlab-03")
    assert uw.features.high_cost_lender_count == uw.signals["high_cost_lender_count"] > 0
    assert _underwrite(cases, "seller-dailylook-01").features.high_cost_lender_count == 0


def test_pg_features_and_ledger_detail(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    assert uw.pg_ledger["available"] is True
    assert uw.features.pg_reconciliation_ratio == uw.pg_ledger["pg_reconciliation_ratio"] > 0.9
    assert uw.features.pg_top_platform_share == uw.pg_ledger["pg_top_platform_share"]
    assert uw.features.pg_cash_conversion_days == uw.pg_ledger["pg_cash_conversion_days"]
    assert uw.signals["pg_hhi"] == uw.pg_ledger["pg_hhi"]


def test_pg_features_none_without_settlements(cases):
    uw = _underwrite(cases, "seller-dailylook-01", pg=False)
    assert uw.features.pg_reconciliation_ratio is None and uw.features.pg_top_platform_share is None
    assert uw.pg_ledger["available"] is False and "pg_hhi" not in uw.signals


def test_compute_underwriting_sets_mkt_features(cases):
    uw = _underwrite(cases, "seller-dailylook-01", marketplace=True)
    assert uw.marketplace["available"] is True and "mkt_pending_settlement_cents" in _mkt_names(uw)
    assert len(_mkt_names(uw)) == 7
    for name in _mkt_names(uw):
        assert getattr(uw.features, name) == uw.marketplace[name]
    assert uw.features.mkt_rating is not None and uw.features.mkt_tenure_months is not None


def test_future_store_opening_gives_zero_tenure_and_valid_features(cases):
    store = cases["seller-dailylook-01"].marketplace
    future = store.model_copy(update={"platforms": tuple(
        p.model_copy(update={"opened_on": AS_OF + timedelta(days=60)}) for p in store.platforms)})
    case = cases["seller-dailylook-01"]
    uw = compute_usd_underwriting(
        "app-future", case.profile, case.transactions, case.tax_filings, as_of=AS_OF,
        requested_amount_cents=AMOUNT, requested_tenor_months=TENOR, marketplace=future)
    assert uw.features.mkt_tenure_months == 0
    UsdCashFlowFeatures.model_validate(uw.features.model_dump())


def test_compute_underwriting_without_marketplace_keeps_none(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    assert uw.marketplace == {"available": False}
    names = [k for k in UsdCashFlowFeatures.model_fields if k.startswith("mkt_")]
    assert len(names) == 7 and all(getattr(uw.features, name) is None for name in names)


def test_data_end_is_next_business_day_after_last_transaction(cases):
    txns = cases["seller-dailylook-01"].transactions
    assert max(t.booked_on for t in txns) == date(2026, 10, 30)  # 금요일
    assert data_end(txns, date(2026, 11, 1)) == date(2026, 11, 1)  # 주말 기준일은 그대로
    assert data_end(txns, date(2026, 11, 30)) == date(2026, 11, 2)
    assert data_end([], date(2026, 11, 30)) == date(2026, 11, 30)


@pytest.mark.parametrize("applicant_id", ["seller-dailylook-01", "seller-candle-05", "seller-glowlab-03",
                                          "seller-mugshop-21"])
def test_trend_and_pg_ledger_do_not_drift_when_data_is_stale(cases, applicant_id):
    fresh = _underwrite(cases, applicant_id)
    assert fresh.features.revenue_trend_ratio is not None and fresh.pg_ledger["available"]
    for days in (14, 30):
        stale = _underwrite(cases, applicant_id, as_of=AS_OF + timedelta(days=days))
        assert stale.features.revenue_trend_ratio == fresh.features.revenue_trend_ratio
        assert stale.pg_ledger == fresh.pg_ledger


def test_pg_signals_mirror_ledger(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    assert uw.signals["pg_unmatched_count"] == uw.pg_ledger["unmatched_count"]
    for k in ("pg_cash_conversion_days", "pg_offset_rate_trend_pp", "pg_advance_share", "pg_advance_suspected_count"):
        assert (k in uw.signals) == (uw.pg_ledger[k] is not None)
        if k in uw.signals:
            assert uw.signals[k] == uw.pg_ledger[k]


def test_demo_sellers_advance_detection(cases):
    advance = {"seller-mugshop-21", "seller-vitamin-27"}
    for applicant_id in cases:
        pg = _underwrite(cases, applicant_id).pg_ledger
        if applicant_id in advance:
            assert pg["pg_advance_suspected_count"] >= 1 and pg["pg_advance_share"] >= 0.8
        elif pg.get("available"):
            assert pg["pg_advance_suspected_count"] == 0, applicant_id


def test_rejects_non_usd_sources(cases):
    case = cases["seller-dailylook-01"]
    with pytest.raises(ValueError, match="USD"):
        compute_usd_underwriting("app", case.profile, [object()], case.tax_filings, as_of=AS_OF,
                                 requested_amount_cents=AMOUNT, requested_tenor_months=TENOR)


# --- 정산 원장 대사(pg_ledger) ---
LEDGER_AS_OF = date(2026, 11, 1)
_USD = USD_V1.model_dump()


def _s(day, platform, gross, fee=0, ded=0):
    return UsdSettlement(**_USD, settled_on=day, platform_code=platform, gross_cents=gross, fee_cents=fee,
                         deduction_cents=ded, net_cents=gross - fee - ded)


def _t(day, amount, desc, platform=None, code="PG_SETTLE", i=[0]):
    i[0] += 1
    return UsdTransaction(**_USD, txn_id=f"t{i[0]}", booked_on=day, platform_code=platform, amount_cents=amount,
                          balance_after_cents=0, description=desc, txn_type_code=code)


def _ledger(settlements, transactions):
    return usd_ledger_summary(settlements, transactions, LEDGER_AS_OF)


def test_usd_features_of_adds_three_keys_to_shared_pair():
    summary = {"available": True, "pg_reconciliation_ratio": 1.0, "pg_top_platform_share": .5,
               "pg_cash_conversion_days": 6.4, "pg_advance_suspected_count": 0, "pg_offset_rate_trend_pp": 1.2}
    assert set(usd_features_of(summary)) == set(features_of(summary)) | set(USD_PG_FEATURES)
    assert set(features_of(summary)) == {"pg_reconciliation_ratio", "pg_top_platform_share"}


def test_ledger_matches_within_three_business_days_and_reports_unpaid():
    s = [_s(date(2026, 10, 13), "coupang", 1000, 100, 20), _s(date(2026, 10, 14), "coupang", 2000, 200),
         _s(date(2026, 10, 15), "naver_smart_store", 500, 30)]
    t = [_t(date(2026, 10, 15), 880, "Coupang payout"),            # +2영업일 → 짝
         _t(date(2026, 10, 20), 1800, "Coupang payout"),           # +4영업일 → 미매칭
         _t(date(2026, 10, 15), 470, "Settlement", platform="naver_smart_store")]
    r = _ledger(s, t)
    assert r["available"] and r["settlement_count"] == 3 and r["currency"] == "USD"
    assert r["pg_reconciliation_ratio"] == round((880 + 470) / (880 + 1800 + 470), 3)
    assert r["unmatched_count"] == 1 and r["unmatched"][0]["net_cents"] == 1800
    coupang = next(p for p in r["platforms"] if p["platform"] == "coupang")
    assert coupang["unpaid_cents"] == 1800 and r["platforms"][0]["platform"] == "coupang"


def test_weekly_reconciliation_counts_only_judgeable_payouts():
    lo, hi = date(2026, 10, 12), date(2026, 10, 23)
    deposit = _t(date(2026, 10, 14), 1000, "Naver payout", platform="naver_smart_store")
    payouts = [_s(date(2026, 10, 12), "naver_smart_store", 1000), _s(date(2026, 10, 13), "naver_smart_store", 2000),
               _s(date(2026, 10, 22), "coupang", 500)]  # match window still open at hi
    assert weekly_reconciliation(payouts, [deposit], lo, hi) == (round(1 - 2000 / 3000, 3), 2000)
    assert weekly_reconciliation((), [deposit], lo, hi) == (None, 0)


def test_ledger_same_amount_same_day_matches_once():
    s = [_s(date(2026, 10, 13), "coupang", 1000), _s(date(2026, 10, 13), "coupang", 1000)]
    r = _ledger(s, [_t(date(2026, 10, 13), 1000, "Coupang payout")])
    assert r["pg_reconciliation_ratio"] == 0.5 and r["unmatched_count"] == 1


def test_ledger_excludes_recent_settlements():
    s = [_s(date(2026, 10, 13), "coupang", 1000), _s(date(2026, 10, 29), "coupang", 5000)]  # 10/29 + 3영업일 ≥ 기준일
    r = _ledger(s, [_t(date(2026, 10, 13), 1000, "Coupang payout")])
    assert r["settlement_count"] == 1 and r["pg_reconciliation_ratio"] == 1.0


def test_ledger_concentration_take_rate_trend_and_features():
    s = [_s(date(2026, m, 10), "coupang", 1000, 100, 10 * (m - 4)) for m in range(5, 11)]
    s += [_s(date(2026, m, 10), "naver_smart_store", 1000, 60) for m in range(5, 11)]
    r = _ledger(s, [_t(x.settled_on, x.net_cents, "Payout", platform=x.platform_code) for x in s])
    assert r["pg_top_platform_share"] == 0.5 and r["pg_hhi"] == 0.5
    assert [m["month"] for m in r["monthly_take_rate"]] == ["2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]
    assert r["pg_take_rate_trend_pp"] == 1.5  # 최근 3개월 (10.0+10.5+11.0)/3 − 이전 3개월 (8.5+9.0+9.5)/3 = 1.5%p
    assert features_of(r) == {"pg_reconciliation_ratio": 1.0, "pg_top_platform_share": 0.5}
    may = r["monthly_take_rate"][0]
    assert (may["fee_rate"], may["offset_rate"], may["rate"]) == (0.08, 0.005, 0.085)
    assert r["pg_offset_rate_trend_pp"] == 1.5  # 상계 0.5~3.0%: (2.0+2.5+3.0)/3 − (0.5+1.0+1.5)/3


def test_take_rate_trend_is_three_month_means_not_first_vs_last():
    s = [_s(date(2026, m, 10), "coupang", 1000, 50 if m == 10 else 10) for m in range(5, 11)]  # 1%×5, 마지막 달 5%
    r = _ledger(s, [_t(x.settled_on, x.net_cents, "Coupang payout") for x in s])
    assert r["pg_take_rate_trend_pp"] == 1.33  # (1+1+5)/3 − (1+1+1)/3; 첫·끝 달 차이 4.00pp와 다르다


def test_trend_pp_normalises_negative_zero():
    """부동소수 오차로 차이가 0 근처 아주 작은 음수가 되면 round()가 -0.0을 돌려줄 수 있다; 0.0으로 정규화해야 한다."""
    result = _trend_pp([0.1, 0.2, 0.30000000000000004, 0.1, 0.2, 0.3])
    assert result == 0.0 and math.copysign(1.0, result) == 1.0


def test_ledger_unavailable_without_settlements():
    assert _ledger([], [])["available"] is False
    assert features_of({"available": False}) == {"pg_reconciliation_ratio": None, "pg_top_platform_share": None}


def test_advance_pairs_unmatched_settlement_with_earlier_partial_deposit():
    r = _ledger([_s(date(2026, 10, 13), "coupang", 1000)],
                [_t(date(2026, 10, 7), 850, "Hangyeol advance", code="TRANSFER_IN")])
    assert r["pg_advance_suspected_count"] == 1 and r["pg_advance_share"] == 1.0
    assert r["unmatched"][0]["advance"] == {"booked_on": "2026-10-07", "amount_cents": 850, "lead_days": 6}


@pytest.mark.parametrize("day, amount, desc", [
    (date(2026, 10, 2), 850, "Advance"),           # 11일 전 → 창 밖
    (date(2026, 10, 14), 850, "Advance"),          # 정산일 뒤
    (date(2026, 10, 7), 960, "Advance"),           # 0.96
    (date(2026, 10, 7), 740, "Advance"),           # 0.74
    (date(2026, 10, 7), 850, "Coupang payout"),    # 플랫폼 입금
])
def test_advance_rejects_out_of_window_ratio_or_platform(day, amount, desc):
    r = _ledger([_s(date(2026, 10, 13), "coupang", 1000)], [_t(day, amount, desc, code="TRANSFER_IN")])
    assert r["pg_advance_suspected_count"] == 0 and r["unmatched"][0]["advance"] is None


def test_advance_deposit_used_once():
    s = [_s(date(2026, 10, 13), "coupang", 1000), _s(date(2026, 10, 13), "coupang", 1000)]
    r = _ledger(s, [_t(date(2026, 10, 8), 850, "Advance", code="TRANSFER_IN")])
    assert r["pg_advance_suspected_count"] == 1 and r["pg_advance_share"] == 0.5


def test_advance_share_is_amount_weighted_not_count():
    """pg_advance_share는 짝지어진 미매칭 실지급액 ÷ 전체 미매칭 실지급액이다(건수 비율이 아니다)."""
    s = [_s(date(2026, 10, 10), "coupang", 1000), _s(date(2026, 10, 13), "coupang", 3000)]
    r = _ledger(s, [_t(date(2026, 10, 5), 850, "Advance", code="TRANSFER_IN")])  # 850/1000만 비율 안
    assert r["pg_advance_suspected_count"] == 1
    assert r["pg_advance_share"] == 0.25  # 1000 / (1000 + 3000), 건수 비율 0.5가 아니다


def test_advance_share_none_without_unmatched():
    r = _ledger([_s(date(2026, 10, 13), "coupang", 1000)], [_t(date(2026, 10, 13), 1000, "Coupang payout")])
    assert r["pg_advance_suspected_count"] == 0 and r["pg_advance_share"] is None


def test_cash_conversion_days_are_gross_weighted():
    r = _ledger([_s(date(2026, 10, 13), "coupang", 600), _s(date(2026, 10, 13), "naver_smart_store", 400)], [])
    assert r["pg_cash_conversion_days"] == 19.6  # 0.6×28 + 0.4×7
    assert {p["platform"]: p["lag_days"] for p in r["platforms"]} == {"coupang": 28, "naver_smart_store": 7}


# --- 마켓 셀러 지표(marketplace) ---
MKT_AS_OF = date(2026, 11, 17)


def _platform(**kw) -> UsdStorePlatform:
    base = {
        "platform_code": "naver_smart_store", "opened_on": date(2024, 1, 10), "rating": 4.5, "review_count": 100,
        "orders_90d": 300, "gross_90d_cents": 1_000_000, "cancel_90d_cents": 20_000, "return_90d_cents": 30_000,
        "seller_grade": "Power", "pending_settlement_cents": 100_000, "assigned_pending_cents": 0,
    }
    return UsdStorePlatform(**_USD, **{**base, **kw})


def _store(*platforms: UsdStorePlatform, penalties: tuple[StorePenalty, ...] = ()) -> UsdMarketplace:
    return UsdMarketplace(**_USD, as_of=MKT_AS_OF, platforms=platforms, penalties=penalties)


def _mkt(store):
    return store_summary(store, MKT_AS_OF)


def test_store_platform_rows_carry_orders_grade_and_assigned_advance():
    store = _store(_platform(platform_code="coupang", orders_90d=250, seller_grade="Gold", assigned_pending_cents=85_000),
                   _platform(platform_code="ebay", orders_90d=90, seller_grade="Silver", pending_settlement_cents=40_000))
    summary = _mkt(store)
    assert [(p["orders_90d"], p["seller_grade"], p["assigned_pending_cents"]) for p in summary["platforms"]] == [
        (250, "Gold", 85_000), (90, "Silver", 0)]
    assert summary["mkt_pending_settlement_cents"] == 140_000 - 85_000


def test_store_platform_rows_carry_late_shipment_rate_only_when_reported():
    summary = _mkt(_store(_platform(orders_90d=200, late_shipment_orders_90d=5),
                          _platform(platform_code="qoo10", orders_90d=0, late_shipment_orders_90d=0),
                          _platform(platform_code="ebay")))
    assert [p["late_shipment_rate_90d"] for p in summary["platforms"]] == [0.025, None, None]


def test_store_weighted_rating():
    summary = _mkt(_store(_platform(rating=4.0, review_count=100), _platform(platform_code="coupang", rating=5.0, review_count=300)))
    assert summary["mkt_rating"] == 4.75 and summary["mkt_review_count"] == 400


def test_store_rating_falls_back_to_simple_average_without_reviews():
    store = _store(_platform(rating=4.0, review_count=0), _platform(platform_code="coupang", rating=5.0, review_count=0))
    assert _mkt(store)["mkt_rating"] == 4.5


def test_store_rates_are_pooled_over_platforms():
    store = _store(_platform(), _platform(platform_code="coupang", gross_90d_cents=3_000_000, cancel_90d_cents=0,
                                          return_90d_cents=0))
    summary = _mkt(store)
    assert summary["mkt_return_rate_90d"] == 0.0075 and summary["mkt_cancel_rate_90d"] == 0.005


def test_store_missing_platform_is_not_counted_as_zero_rated_or_zero_return():
    a = _platform(review_count=100, rating=4.0, gross_90d_cents=100_000, return_90d_cents=20_000)
    b = _platform(platform_code="coupang", review_count=300, rating=5.0, gross_90d_cents=300_000, return_90d_cents=0)
    full, partial = _mkt(_store(a, b)), _mkt(_store(a))
    assert (full["mkt_return_rate_90d"], full["mkt_rating"]) == (.05, 4.75)
    assert (partial["mkt_return_rate_90d"], partial["mkt_rating"]) == (.2, 4.0)


def test_store_zero_gross_rates_are_none():
    summary = _mkt(_store(_platform(gross_90d_cents=0, cancel_90d_cents=0, return_90d_cents=0)))
    assert summary["available"] is True
    assert summary["mkt_return_rate_90d"] is None and summary["mkt_cancel_rate_90d"] is None
    assert summary["platforms"][0]["return_rate_90d"] is None


def test_store_tenure_floors_partial_month_and_uses_earliest_platform():
    assert _mkt(_store(_platform(opened_on=date(2024, 11, 18))))["mkt_tenure_months"] == 23
    assert _mkt(_store(_platform(opened_on=date(2024, 11, 17))))["mkt_tenure_months"] == 24
    store = _store(_platform(opened_on=date(2025, 5, 1)), _platform(platform_code="coupang", opened_on=date(2023, 11, 17)))
    assert _mkt(store)["mkt_tenure_months"] == 36


def test_store_warning_is_not_suspension():
    store = _store(_platform(), penalties=(StorePenalty(platform="coupang", occurred_on=date(2026, 10, 1), kind="warning"),))
    assert _mkt(store)["mkt_days_since_suspension"] is None


def test_store_latest_suspension_up_to_as_of():
    penalties = (
        StorePenalty(platform="coupang", occurred_on=date(2026, 1, 1), kind="suspension"),
        StorePenalty(platform="coupang", occurred_on=date(2026, 11, 7), kind="suspension"),
        StorePenalty(platform="coupang", occurred_on=date(2026, 12, 1), kind="suspension"),
        StorePenalty(platform="coupang", occurred_on=date(2026, 11, 10), kind="warning"),
    )
    summary = _mkt(_store(_platform(), penalties=penalties))
    assert summary["mkt_days_since_suspension"] == 10
    assert [p["kind"] for p in summary["penalties"]].count("suspension") == 3


def test_store_pending_net_of_assigned_floor_zero():
    store = _store(_platform(pending_settlement_cents=100_000, assigned_pending_cents=40_000),
                   _platform(platform_code="coupang", pending_settlement_cents=50_000, assigned_pending_cents=50_000))
    assert _mkt(store)["mkt_pending_settlement_cents"] == 60_000
    full = _store(_platform(pending_settlement_cents=50_000, assigned_pending_cents=50_000))
    assert _mkt(full)["mkt_pending_settlement_cents"] == 0


def test_store_platform_rows_carry_per_platform_fields():
    row = _mkt(_store(_platform()))["platforms"][0]
    assert row["opened_on"] == "2024-01-10" and row["return_rate_90d"] == 0.03 and row["cancel_rate_90d"] == 0.02
    assert row["assigned_pending_cents"] == 0 and row["seller_grade"] == "Power"


def test_store_unavailable_without_platforms():
    assert _mkt(None) == _mkt(_store()) == {"available": False}

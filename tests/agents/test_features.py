from datetime import date, timedelta

import pytest

from agents.classify import Category, classify
from agents.features import EXPENSE_GROUPS, FLAG_HIGH_COST_LENDER, compute_underwriting, data_end, monthly_installment
from mockapis.demo import build_demo_cases
from mockapis.synth import TxnCategory
from policy.engine import evaluate
from policy.rules import DEFAULT_RULES_PATH, load_rules
from shared.contracts import MKT_FEATURES, CashFlowFeatures

AS_OF = date(2026, 11, 2)
AMOUNT = 3_300_000
TENOR = 12
# KRW 합성 카테고리 → 분류 라벨(예전 KRW 평가 데이터셋의 정답표). 평가가 USD로 옮겨 여기에만 남긴다.
TRUTH_LABEL: dict[TxnCategory, str | None] = {
    TxnCategory.SUPPLIER: "supplier",
    TxnCategory.PAYROLL: "payroll",
    TxnCategory.RENT: "rent",
    TxnCategory.OWNER_TRANSFER: "owner_transfer",
    TxnCategory.LOAN_REPAYMENT: "loan_repayment",
    TxnCategory.HIGH_COST_LENDER: "high_cost_lender",
    TxnCategory.TAX: "tax_or_insurance",
    TxnCategory.SOCIAL_INSURANCE: "tax_or_insurance",
    TxnCategory.SHIPPING: "supplier",
    TxnCategory.ADVERTISING: "other_operating",
    TxnCategory.CARD_PAYMENT: "other_operating",
    TxnCategory.SOLUTION_FEE: "other_operating",
    TxnCategory.REVENUE: None,
    TxnCategory.LOAN_PROCEEDS: None,
}


@pytest.fixture(scope="module")
def cases():
    return build_demo_cases(AS_OF)


def _underwrite(cases, applicant_id, transactions=None, pg=True, marketplace=False):
    case = cases[applicant_id]
    return compute_underwriting(
        f"app-{applicant_id}",
        case.profile,
        case.transactions if transactions is None else transactions,
        case.tax_filings,
        as_of=AS_OF,
        requested_amount_krw=AMOUNT,
        requested_tenor_months=TENOR,
        pg_settlements=case.pg_settlements if pg else None,
        marketplace=case.marketplace if marketplace else None,
    )


@pytest.mark.parametrize(
    ("applicant_id", "months", "inflow", "dscr", "buffer", "vol", "match"),
    [
        ("seller-dailylook-01", 12, 27_282_150, 4.074, 23.3, 0.128, 0.972),
        ("seller-mangwon-02", 12, 24_372_970, 4.349, 33.2, 0.072, 0.6),
        ("seller-glowlab-03", 12, 24_570_277, 2.998, 38.4, 0.181, 0.972),
        ("seller-knitroom-04", 4, 9_885_958, 3.267, 27.6, 0.067, 0.0),
        ("seller-candle-05", 12, 15_960_547, 4.681, 49.7, 0.119, 0.976),
    ],
)
def test_features_match_calibration(cases, applicant_id, months, inflow, dscr, buffer, vol, match):
    f = _underwrite(cases, applicant_id).features
    assert f.application_id == f"app-{applicant_id}"
    assert (f.months_of_history, f.avg_monthly_inflow_krw) == (months, inflow)
    assert (f.dscr, f.cash_buffer_days, f.revenue_volatility, f.tax_bank_match_ratio) == (dscr, buffer, vol, match)
    assert (f.requested_amount_krw, f.requested_tenor_months) == (AMOUNT, TENOR)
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
    d = evaluate(_underwrite(cases, applicant_id).features, load_rules(DEFAULT_RULES_PATH))
    assert d.decision.value == decision
    assert [r.code for r in d.reason_codes] == codes
    if decision != "ineligible":
        assert (d.max_amount_krw, d.rate_band) == (AMOUNT, "A")


def test_signals_explain_dscr(cases):
    s = _underwrite(cases, "seller-dailylook-01").signals
    assert s["avg_monthly_noi_krw"] == 2_653_409
    assert s["avg_monthly_debt_service_krw"] == 364_204
    assert s["new_installment_krw"] == 287_061
    assert s["avg_monthly_owner_draw_krw"] == 1_900_000
    assert s["classification_rules"] == "classify-v1"


def test_high_cost_lender_flag_only_for_stressed_case(cases):
    assert FLAG_HIGH_COST_LENDER in _underwrite(cases, "seller-glowlab-03").flags
    assert _underwrite(cases, "seller-dailylook-01").flags == []


def test_empty_history_yields_zero_features_and_knockout(cases):
    uw = _underwrite(cases, "seller-dailylook-01", transactions=())
    f = uw.features
    assert (f.months_of_history, f.avg_monthly_inflow_krw) == (0, 0)
    assert (f.dscr, f.cash_buffer_days, f.revenue_volatility, f.tax_bank_match_ratio) == (0.0, 0.0, 0.0, 0.0)
    d = evaluate(f, load_rules(DEFAULT_RULES_PATH))
    assert d.decision.value == "ineligible" and "R001" in [r.code for r in d.reason_codes]


def test_monthly_installment_annuity():
    assert int(monthly_installment(AMOUNT, TENOR)) == 287_061


def _unclassified_out(cases, applicant_id):
    return [t.txn_id for t in cases[applicant_id].transactions if classify(t) is Category.UNCLASSIFIED_OUT]


def _with_overrides(cases, applicant_id, overrides):
    case = cases[applicant_id]
    return compute_underwriting(
        f"app-{applicant_id}",
        case.profile,
        case.transactions,
        case.tax_filings,
        as_of=AS_OF,
        requested_amount_krw=AMOUNT,
        requested_tenor_months=TENOR,
        overrides=overrides,
        pg_settlements=case.pg_settlements,
    )


def test_no_overrides_keeps_calibration_and_reports_zero(cases):
    uw = _with_overrides(cases, "seller-dailylook-01", {})
    assert uw.features == _underwrite(cases, "seller-dailylook-01").features
    assert uw.signals["semantic_overrides"] == 0
    assert uw.signals["dscr_rules_only"] == uw.features.dscr


def test_monthly_series_matches_features(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    assert len(uw.monthly) == 12
    assert [r["month"] for r in uw.monthly] == sorted(r["month"] for r in uw.monthly)
    assert uw.monthly[0]["month"] == "2025-11" and uw.monthly[-1]["month"] == "2026-10"
    assert int(sum(r["revenue"] for r in uw.monthly) / 12) == uw.features.avg_monthly_inflow_krw
    assert int(sum(r["debt_service"] for r in uw.monthly) / 12) == uw.signals["avg_monthly_debt_service_krw"]
    assert all(r["operating_out"] > 0 and r["owner_draw"] >= 0 for r in uw.monthly)


def test_debt_overrides_never_improve_dscr_or_buffer(cases):
    base = _underwrite(cases, "seller-dailylook-01")
    ids = _unclassified_out(cases, "seller-dailylook-01")
    uw = _with_overrides(cases, "seller-dailylook-01", dict.fromkeys(ids, Category.LOAN_REPAYMENT))
    assert uw.signals["semantic_overrides"] == len(ids) > 0
    assert uw.signals["avg_monthly_debt_service_krw"] > base.signals["avg_monthly_debt_service_krw"]
    assert uw.features.dscr <= base.features.dscr
    assert uw.features.cash_buffer_days <= base.features.cash_buffer_days
    assert uw.signals["dscr_rules_only"] == base.features.dscr
    assert uw.features.dscr == min(base.features.dscr, uw.signals["dscr_semantic"])
    assert uw.features.model_dump(exclude={"dscr", "cash_buffer_days"}) == base.features.model_dump(
        exclude={"dscr", "cash_buffer_days"}
    )


def test_high_cost_override_raises_flag(cases):
    ids = _unclassified_out(cases, "seller-dailylook-01")[:1]
    uw = _with_overrides(cases, "seller-dailylook-01", dict.fromkeys(ids, Category.HIGH_COST_LENDER))
    assert FLAG_HIGH_COST_LENDER in uw.flags
    assert uw.signals["high_cost_lender_count"] == 1


def test_overrides_only_apply_to_unclassified_transactions(cases):
    revenue_id = next(
        t.txn_id for t in cases["seller-dailylook-01"].transactions if classify(t) is Category.REVENUE
    )
    uw = _with_overrides(cases, "seller-dailylook-01", {revenue_id: Category.LOAN_REPAYMENT, "unknown": Category.LOAN_REPAYMENT})
    assert uw.signals["semantic_overrides"] == 0
    assert uw.features == _underwrite(cases, "seller-dailylook-01").features


def _expenses(uw):
    return {e["group"]: e["monthly_avg_krw"] for e in uw.expense_breakdown}


def test_expense_breakdown_groups_sum_to_average_outflow(cases):
    case = cases["seller-dailylook-01"]
    uw = _underwrite(cases, "seller-dailylook-01")
    assert [(e["group"], e["label"]) for e in uw.expense_breakdown] == list(EXPENSE_GROUPS)
    complete = [t for t in case.transactions if (t.booked_on.year, t.booked_on.month) < (AS_OF.year, AS_OF.month)]
    outflow = -sum(t.amount_krw for t in complete if t.amount_krw < 0) / uw.features.months_of_history
    assert abs(sum(_expenses(uw).values()) - outflow) <= len(EXPENSE_GROUPS)


def test_expense_monthly_splits_each_complete_month_into_groups(cases):
    case = cases["seller-dailylook-01"]
    uw = _underwrite(cases, "seller-dailylook-01")
    groups = [g for g, _ in EXPENSE_GROUPS]
    assert [r["month"] for r in uw.expense_monthly] == [m["month"] for m in uw.monthly]
    for row in uw.expense_monthly:
        out = -sum(t.amount_krw for t in case.transactions
                   if t.amount_krw < 0 and t.booked_on.strftime("%Y-%m") == row["month"])
        assert set(row) == {"month", *groups} and sum(row[g] for g in groups) == out
    n = len(uw.expense_monthly)
    assert {g: round(sum(r[g] for r in uw.expense_monthly) / n) for g in groups} == _expenses(uw)


def test_semantic_labels_move_unclassified_into_groups(cases):
    case = cases["seller-dailylook-01"]
    rules_only = _expenses(_underwrite(cases, "seller-dailylook-01"))
    assert rules_only["unclassified"] > 0 and rules_only["supplier"] == rules_only["other_operating"] == 0
    labels = {t: label for t, c in case.labels.items() if (label := TRUTH_LABEL[c])}
    labels |= {t.txn_id: "supplier" for t in case.transactions if classify(t) is Category.RENT}  # 규칙이 우선
    labelled = _expenses(compute_underwriting(
        "app", case.profile, case.transactions, case.tax_filings, as_of=AS_OF,
        requested_amount_krw=AMOUNT, requested_tenor_months=TENOR, semantic_labels=labels,
    ))
    assert labelled["unclassified"] == 0
    assert labelled["supplier"] > labelled["other_operating"] > 0
    assert labelled["tax_insurance"] > rules_only["tax_insurance"]  # 국민연금·고용산재
    assert labelled["rent"] == rules_only["rent"] > 0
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
    assert uw.signals["pg_hhi"] == uw.pg_ledger["pg_hhi"]


def test_pg_features_none_without_settlements(cases):
    uw = _underwrite(cases, "seller-dailylook-01", pg=False)
    assert uw.features.pg_reconciliation_ratio is None and uw.features.pg_top_platform_share is None
    assert uw.pg_ledger == {"available": False} and "pg_hhi" not in uw.signals


def test_compute_underwriting_sets_mkt_features(cases):
    uw = _underwrite(cases, "seller-dailylook-01", marketplace=True)
    assert uw.marketplace["available"] is True
    for name in MKT_FEATURES:
        assert getattr(uw.features, name) == uw.marketplace[name]
    assert uw.features.mkt_rating is not None and uw.features.mkt_tenure_months is not None


def test_future_store_opening_gives_zero_tenure_and_valid_features(cases):
    store = cases["seller-dailylook-01"].marketplace
    future = store.model_copy(update={"platforms": tuple(
        p.model_copy(update={"opened_on": AS_OF + timedelta(days=60)}) for p in store.platforms)})
    case = cases["seller-dailylook-01"]
    uw = compute_underwriting(
        "app-future", case.profile, case.transactions, case.tax_filings, as_of=AS_OF,
        requested_amount_krw=AMOUNT, requested_tenor_months=TENOR, marketplace=future)
    assert uw.features.mkt_tenure_months == 0
    CashFlowFeatures.model_validate(uw.features.model_dump())


def test_compute_underwriting_without_marketplace_keeps_none(cases):
    uw = _underwrite(cases, "seller-dailylook-01")
    assert uw.marketplace == {"available": False}
    assert all(getattr(uw.features, name) is None for name in MKT_FEATURES)


def test_data_end_is_next_business_day_after_last_transaction(cases):
    txns = cases["seller-dailylook-01"].transactions
    assert max(t.booked_on for t in txns) == date(2026, 10, 30)  # 금요일
    assert data_end(txns, date(2026, 11, 1)) == date(2026, 11, 1)  # 주말 기준일은 그대로
    assert data_end(txns, date(2026, 11, 30)) == date(2026, 11, 2)
    assert data_end([], date(2026, 11, 30)) == date(2026, 11, 30)


@pytest.mark.parametrize("applicant_id", ["seller-dailylook-01", "seller-candle-05", "seller-glowlab-03",
                                          "seller-mugshop-21"])
def test_trend_and_pg_ledger_do_not_drift_when_data_is_stale(cases, applicant_id):
    case = cases[applicant_id]

    def at(as_of):
        return compute_underwriting(f"app-{applicant_id}", case.profile, case.transactions, case.tax_filings,
                                    as_of=as_of, requested_amount_krw=AMOUNT, requested_tenor_months=TENOR,
                                    pg_settlements=case.pg_settlements)

    fresh = at(AS_OF)
    assert fresh.features.revenue_trend_ratio is not None and fresh.pg_ledger["available"]
    for days in (14, 30):
        stale = at(AS_OF + timedelta(days=days))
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
    for applicant_id in cases:
        pg = _underwrite(cases, applicant_id).pg_ledger
        if applicant_id == "seller-mugshop-21":
            assert pg["pg_advance_suspected_count"] >= 1 and pg["pg_advance_share"] >= 0.8
        elif pg.get("available"):
            assert pg["pg_advance_suspected_count"] == 0, applicant_id
